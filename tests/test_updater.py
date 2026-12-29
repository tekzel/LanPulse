"""Unit and integration tests for LanPulse SemVer versioning and TekSetup-style updater."""

import http.server
import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import lanpulse
from lanpulse.updater import (
    apply_self_update,
    check_for_update,
    check_for_update_detailed,
    extract_version_from_source,
    is_newer_version,
    parse_version,
)


def _git(cwd: Path, *args: str) -> str:
    env = dict(os.environ)
    env.setdefault("GIT_AUTHOR_NAME", "Test")
    env.setdefault("GIT_AUTHOR_EMAIL", "test@example.com")
    env.setdefault("GIT_COMMITTER_NAME", "Test")
    env.setdefault("GIT_COMMITTER_EMAIL", "test@example.com")
    res = subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return res.stdout.strip()


class TestUpdater(unittest.TestCase):
    def test_version_parsing_and_comparison(self) -> None:
        self.assertEqual(parse_version("0.1.0"), (0, 1, 0))
        self.assertEqual(parse_version("v1.12.3-rc1"), (1, 12, 3))
        self.assertTrue(is_newer_version("0.2.0", "0.1.0"))
        self.assertTrue(is_newer_version("0.10.0", "0.2.0"))
        self.assertTrue(is_newer_version("v1.0.0", "0.9.9"))
        self.assertFalse(is_newer_version("0.1.0", "0.1.0"))
        self.assertFalse(is_newer_version("0.0.9", "0.1.0"))

    def test_extract_version_and_manifest_parity(self) -> None:
        sample = 'APP_NAME = "LanPulse"\n__version__ = "0.2.5"\n'
        self.assertEqual(extract_version_from_source(sample), "0.2.5")
        self.assertIsNone(extract_version_from_source("no version here"))

        repo_root = Path(__file__).resolve().parent.parent
        meta_path = repo_root / "plasmoid" / "org.tekzel.lanpulse.widget" / "metadata.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(lanpulse.__version__, lanpulse.VERSION)
        self.assertEqual(meta["KPlugin"]["Version"], lanpulse.__version__)

    def test_check_for_update_http_and_env(self) -> None:
        payload = {'body': '__version__ = "0.2.0"\n'}

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_GET(self):  # noqa: N802
                data = payload["body"].encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{port}/__init__.py"
            info = check_for_update(current_version="0.1.0", remote_url=url, respect_env=False)
            self.assertIsNotNone(info)
            self.assertEqual(info.latest, "0.2.0")
            self.assertEqual(info.current, "0.1.0")

            payload["body"] = '__version__ = "0.1.0"\n'
            res_same = check_for_update_detailed(
                current_version="0.1.0", remote_url=url, respect_env=False
            )
            self.assertEqual(res_same.status, "up_to_date")
            self.assertIsNone(res_same.info)

            with mock.patch.dict(os.environ, {"LANPULSE_NO_UPDATE_CHECK": "1"}):
                res_dis = check_for_update_detailed(
                    current_version="0.1.0", remote_url=url, respect_env=True
                )
                self.assertEqual(res_dis.status, "disabled")
        finally:
            server.shutdown()
            server.server_close()

        res_off = check_for_update_detailed(
            current_version="0.1.0",
            remote_url="http://127.0.0.1:1/unreachable",
            timeout=0.5,
            respect_env=False,
        )
        self.assertEqual(res_off.status, "offline")

    def test_apply_self_update_dirty_and_fast_forward(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bare = root / "origin.git"
            work = root / "work"
            clone = root / "clone"

            bare.mkdir()
            _git(bare, "init", "--bare", "-b", "main")
            _git(root, "clone", str(bare), str(work))
            (work / "lanpulse").mkdir(parents=True)
            (work / "lanpulse" / "__init__.py").write_text('__version__ = "0.1.0"\n', encoding="utf-8")
            _git(work, "add", ".")
            _git(work, "commit", "-m", "v0.1.0")
            _git(work, "push", "-u", "origin", "main")

            _git(root, "clone", str(bare), str(clone))

            # Dirty checkout must be refused
            (clone / "dirty.txt").write_text("wip", encoding="utf-8")
            ok_dirty, msg_dirty, _ = apply_self_update(
                repo_root=str(clone), refresh_installs=False
            )
            self.assertFalse(ok_dirty)
            self.assertIn("Uncommitted", msg_dirty)
            (clone / "dirty.txt").unlink()

            # Push v0.2.0 to origin
            (work / "lanpulse" / "__init__.py").write_text('__version__ = "0.2.0"\n', encoding="utf-8")
            _git(work, "add", ".")
            _git(work, "commit", "-m", "v0.2.0")
            _git(work, "push", "origin", "main")

            logs: list[str] = []
            ok, msg, restart_needed = apply_self_update(
                log_cb=logs.append,
                repo_root=str(clone),
                refresh_installs=False,
            )
            self.assertTrue(ok, msg)
            self.assertIn("v0.2.0", msg)
            self.assertFalse(restart_needed)
            self.assertIn('__version__ = "0.2.0"', (clone / "lanpulse" / "__init__.py").read_text())


if __name__ == "__main__":
    unittest.main()
