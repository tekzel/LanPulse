"""Unit tests for SSH -X forwarding and Remmina RDP profile generation/reuse."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lanpulse.config import AppConfig
from lanpulse.launchers import (
    _find_saved_remmina_profile,
    _write_generated_remmina_profile,
    launch_files,
    launch_rdp,
    launch_ssh,
)


class TestLaunchers(unittest.TestCase):
    def test_launch_ssh_defaults_to_dash_X(self) -> None:
        cfg = AppConfig()
        peer = {"id": "ruby1", "name": "ruby", "ip": "10.0.0.193"}
        with mock.patch("lanpulse.launchers.detect_terminal", return_value="konsole"), mock.patch(
            "lanpulse.launchers._spawn", return_value=(True, "ok")
        ) as spawn:
            ok, _ = launch_ssh(peer, cfg)
            self.assertTrue(ok)
            spawn.assert_called_once_with(["konsole", "-e", "ssh", "-X", "10.0.0.193"])

    def test_launch_ssh_custom_flags_and_user(self) -> None:
        cfg = AppConfig(default_ssh_user="michael", ssh_extra_args="-X -C")
        peer = {"id": "ruby1", "name": "ruby", "ip": "10.0.0.193"}
        with mock.patch("lanpulse.launchers.detect_terminal", return_value="gnome-terminal"), mock.patch(
            "lanpulse.launchers._spawn", return_value=(True, "ok")
        ) as spawn:
            ok, _ = launch_ssh(peer, cfg)
            self.assertTrue(ok)
            spawn.assert_called_once_with(
                ["gnome-terminal", "--", "ssh", "-X", "-C", "michael@10.0.0.193"]
            )

    def test_find_and_reuse_saved_remmina_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rem_dir = Path(tmp)
            # Unrelated VNC profile should be ignored
            (rem_dir / "vnc.remmina").write_text(
                "[remmina]\nprotocol=VNC\nserver=10.0.0.193\n", encoding="utf-8"
            )
            saved = rem_dir / "ruby_rdp.remmina"
            saved.write_text(
                "[remmina]\nprotocol=RDP\nserver=10.0.0.193:3389\ncolordepth=64\n",
                encoding="utf-8",
            )
            found = _find_saved_remmina_profile("10.0.0.193", "ruby", "RDP", [rem_dir])
            self.assertEqual(found, saved)

            cfg = AppConfig(rdp_cmd="remmina")
            peer = {"id": "ruby1", "name": "ruby", "ip": "10.0.0.193"}
            with mock.patch(
                "lanpulse.launchers._remmina_search_dirs", return_value=[rem_dir]
            ), mock.patch("lanpulse.launchers._spawn", return_value=(True, "ok")) as spawn:
                ok, _ = launch_rdp(peer, cfg)
                self.assertTrue(ok)
                spawn.assert_called_once_with(["remmina", "-c", str(saved)])

    def test_generate_remmina_profile_when_none_saved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(rdp_cmd="remmina", default_ssh_user="michael", remmina_colordepth=65)
            peer = {"id": "c23d", "name": "ruby", "display_name": "Ruby", "ip": "10.0.0.193"}
            path = _write_generated_remmina_profile(peer, cfg, cache_dir=Path(tmp))
            text = path.read_text(encoding="utf-8")
            self.assertIn("protocol=RDP", text)
            self.assertIn("server=10.0.0.193", text)
            self.assertIn("username=michael", text)
            self.assertIn("colordepth=65", text)
            self.assertIn("dynamic_resolution_update=1", text)
            self.assertIn("disableclipboard=0", text)
            self.assertIn("cert_ignore=1", text)

    def test_launch_files_prefers_smb_when_no_sftp(self) -> None:
        cfg = AppConfig()
        with mock.patch("lanpulse.launchers.detect_file_manager", return_value="dolphin"), mock.patch(
            "lanpulse.launchers._spawn", return_value=(True, "ok")
        ) as spawn:
            launch_files({"ip": "10.0.0.101", "services": ["smb"]}, cfg)
            spawn.assert_called_with(["dolphin", "smb://10.0.0.101"])
            launch_files({"ip": "10.0.0.193", "services": ["ssh", "sftp", "smb"]}, cfg)
            spawn.assert_called_with(["dolphin", "sftp://10.0.0.193"])


if __name__ == "__main__":
    unittest.main()
