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
    PANEL_CLEANUP_MARKER,
    _refresh_local_installs,
    apply_self_update,
    check_for_update,
    check_for_update_detailed,
    cleanup_panel_widgets_once,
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

    def test_widget_metadata_and_compact_layout(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        meta_path = repo_root / "plasmoid" / "org.tekzel.lanpulse.widget" / "metadata.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertNotEqual(meta["KPlugin"].get("EnabledByDefault"), True)

        compact_path = (
            repo_root
            / "plasmoid"
            / "org.tekzel.lanpulse.widget"
            / "contents"
            / "ui"
            / "CompactRepresentation.qml"
        )
        qml = compact_path.read_text(encoding="utf-8")
        self.assertIn("Layout.minimumWidth", qml)
        self.assertIn("Layout.preferredWidth", qml)

        peer_row_path = (
            repo_root
            / "plasmoid"
            / "org.tekzel.lanpulse.widget"
            / "contents"
            / "ui"
            / "PeerRow.qml"
        )
        peer_row_qml = peer_row_path.read_text(encoding="utf-8")
        self.assertIn('labelText: "UNPD"', peer_row_qml)
        self.assertIn('fillColor: "#38bdf8"', peer_row_qml)

    def test_refresh_local_installs_prefers_upgrade_with_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            widget_dir = root / "plasmoid" / lanpulse.WIDGET_ID
            widget_dir.mkdir(parents=True)

            # Case 1: --upgrade succeeds -> no --remove / --install and no plasmashell restart
            calls: list[list[str]] = []
            logs: list[str] = []

            def fake_run_ok(cmd, **kwargs):  # noqa: ANN001, ANN003
                calls.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with (
                mock.patch.dict(os.environ, {"DISPLAY": ":0"}, clear=False),
                mock.patch(
                    "lanpulse.updater.shutil.which",
                    side_effect=lambda name: f"/usr/bin/{name}" if name in ("kpackagetool6", "systemctl", "plasmashell") else None,
                ),
                mock.patch("lanpulse.updater.subprocess.run", side_effect=fake_run_ok),
                mock.patch("lanpulse.updater.subprocess.Popen") as mock_popen,
                mock.patch("lanpulse.updater.cleanup_panel_widgets_once") as mock_cleanup,
            ):
                _refresh_local_installs(str(root), logs.append)

            self.assertTrue(any("--upgrade" in c for c in calls))
            self.assertFalse(any("--remove" in c for c in calls))
            self.assertFalse(any("--install" in c for c in calls))
            self.assertFalse(any("plasma-plasmashell.service" in " ".join(c) for c in calls))
            mock_popen.assert_not_called()
            mock_cleanup.assert_called_once()
            self.assertTrue(any("next login or manual Plasma shell reload" in ln for ln in logs))

            # Case 2: --upgrade fails -> falls back to --remove then --install
            calls_fb: list[list[str]] = []

            def fake_run_fallback(cmd, **kwargs):  # noqa: ANN001, ANN003
                calls_fb.append(list(cmd))
                rc = 1 if "--upgrade" in cmd else 0
                return subprocess.CompletedProcess(cmd, rc, stdout="", stderr="")

            with (
                mock.patch("lanpulse.updater.shutil.which", side_effect=lambda name: f"/usr/bin/{name}" if name == "kpackagetool6" else None),
                mock.patch("lanpulse.updater.subprocess.run", side_effect=fake_run_fallback),
                mock.patch("lanpulse.updater.cleanup_panel_widgets_once") as mock_cleanup_fb,
            ):
                _refresh_local_installs(str(root), lambda _m: None)

            self.assertTrue(any("--upgrade" in c for c in calls_fb))
            self.assertTrue(any("--remove" in c for c in calls_fb))
            self.assertTrue(any("--install" in c for c in calls_fb))
            mock_cleanup_fb.assert_called_once()

            # Case 3: plasmoid_changed=False -> skips kpackagetool6 completely
            calls_skip: list[list[str]] = []

            def fake_run_skip(cmd, **kwargs):  # noqa: ANN001, ANN003
                calls_skip.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with (
                mock.patch("lanpulse.updater.shutil.which", side_effect=lambda name: f"/usr/bin/{name}" if name in ("kpackagetool6", "systemctl") else None),
                mock.patch("lanpulse.updater.subprocess.run", side_effect=fake_run_skip),
                mock.patch("lanpulse.updater.cleanup_panel_widgets_once") as mock_cleanup_skip,
            ):
                _refresh_local_installs(str(root), lambda _m: None, plasmoid_changed=False)

            self.assertFalse(any("kpackagetool6" in c[0] for c in calls_skip))
            mock_cleanup_skip.assert_not_called()

    def test_cleanup_panel_widgets_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_path = Path(tmp)
            ran_cmds: list[list[str]] = []

            def fake_run(cmd, **kwargs):  # noqa: ANN001, ANN003
                ran_cmds.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            env = {"DISPLAY": ":0", "QT_QPA_PLATFORM": "xcb"}
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("lanpulse.updater._find_dbus_cli", return_value=("qdbus", "/usr/bin/qdbus6")),
                mock.patch("lanpulse.updater.subprocess.run", side_effect=fake_run),
            ):
                first = cleanup_panel_widgets_once(data_dir_path=data_path, wait_sec=0.0)
                second = cleanup_panel_widgets_once(data_dir_path=data_path, wait_sec=0.0)

            self.assertTrue(first)
            self.assertFalse(second)
            self.assertEqual(len(ran_cmds), 1)
            js_arg = ran_cmds[0][-1]
            self.assertIn("panels()", js_arg)
            self.assertNotIn("desktops()", js_arg)
            self.assertIn(lanpulse.WIDGET_ID, js_arg)
            self.assertTrue((data_path / PANEL_CLEANUP_MARKER).is_file())


if __name__ == "__main__":
    unittest.main()
