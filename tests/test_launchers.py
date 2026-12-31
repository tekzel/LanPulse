"""Unit tests for SSH -X forwarding and Remmina RDP profile generation/reuse."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lanpulse.config import AppConfig
from lanpulse.launchers import (
    _SSH_HOLD_SCRIPT,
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
            spawn.assert_called_once_with(
                ["konsole", "-e", "sh", "-c", _SSH_HOLD_SCRIPT, "lanpulse-ssh", "-X", "10.0.0.193"]
            )

    def test_launch_ssh_custom_flags_and_user(self) -> None:
        cfg = AppConfig(default_ssh_user="michael", ssh_extra_args="-X -C")
        peer = {"id": "ruby1", "name": "ruby", "ip": "10.0.0.193"}
        with mock.patch("lanpulse.launchers.detect_terminal", return_value="gnome-terminal"), mock.patch(
            "lanpulse.launchers._spawn", return_value=(True, "ok")
        ) as spawn:
            ok, _ = launch_ssh(peer, cfg)
            self.assertTrue(ok)
            spawn.assert_called_once_with(
                [
                    "gnome-terminal",
                    "--",
                    "sh",
                    "-c",
                    _SSH_HOLD_SCRIPT,
                    "lanpulse-ssh",
                    "-X",
                    "-C",
                    "michael@10.0.0.193",
                ]
            )

    def test_launch_ssh_xfce_terminal_uses_dash_x(self) -> None:
        cfg = AppConfig()
        peer = {"id": "aqua1", "name": "aqua", "ip": "192.168.86.44"}
        with mock.patch(
            "lanpulse.launchers.detect_terminal", return_value="xfce4-terminal"
        ), mock.patch("lanpulse.launchers._spawn", return_value=(True, "ok")) as spawn:
            ok, _ = launch_ssh(peer, cfg)
            self.assertTrue(ok)
            spawn.assert_called_once_with(
                [
                    "xfce4-terminal",
                    "-x",
                    "sh",
                    "-c",
                    _SSH_HOLD_SCRIPT,
                    "lanpulse-ssh",
                    "-X",
                    "192.168.86.44",
                ]
            )

    def test_find_and_reuse_saved_remmina_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rem_dir = Path(tmp)
            # Generated lanpulse_*.remmina profiles must be skipped when searching for saved profiles
            generated = rem_dir / "lanpulse_ruby1.remmina"
            generated.write_text(
                "[remmina]\nprotocol=RDP\nserver=10.0.0.193\ncolordepth=65\n",
                encoding="utf-8",
            )
            # Unrelated VNC profile should be ignored
            (rem_dir / "vnc.remmina").write_text(
                "[remmina]\nprotocol=VNC\nserver=10.0.0.193\n", encoding="utf-8"
            )
            self.assertIsNone(_find_saved_remmina_profile("10.0.0.193", "ruby", "RDP", [rem_dir]))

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
            cfg = AppConfig(rdp_cmd="remmina", default_ssh_user="michael")
            self.assertEqual(cfg.remmina_colordepth, 63)
            peer = {"id": "c23d", "name": "ruby", "display_name": "Ruby", "ip": "10.0.0.193"}
            path = _write_generated_remmina_profile(peer, cfg, profile_dir=Path(tmp))
            self.assertTrue(path.name.startswith("lanpulse_"))
            text = path.read_text(encoding="utf-8")
            self.assertIn("protocol=RDP", text)
            self.assertIn("server=10.0.0.193", text)
            self.assertIn("username=michael", text)
            self.assertIn("domain=\n", text)
            self.assertIn("password=\n", text)
            self.assertIn("security=\n", text)
            self.assertIn("colordepth=63", text)
            self.assertIn("quality=9\n", text)
            self.assertIn("resolution_mode=2", text)
            self.assertIn("window_width=1280", text)
            self.assertIn("window_height=800", text)
            self.assertIn("window_maximize=0", text)
            self.assertIn("dynamic_resolution_update=1", text)
            self.assertIn("disableclipboard=0", text)
            self.assertIn("cert_ignore=1", text)
            self.assertIn("ignore-tls-errors=1", text)

    def test_find_saved_remmina_profile_matches_dot_local_and_cleans_stale_generated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rem_dir = Path(tmp)
            saved = rem_dir / "group_rdp_ruby---rdp_ruby-local.remmina"
            saved.write_text(
                "[remmina]\nname=Ruby - RDP\nprotocol=RDP\nserver=ruby.local\ncolordepth=63\nquality=9\n",
                encoding="utf-8",
            )
            stale = rem_dir / "lanpulse_ruby1.remmina"
            stale.write_text(
                "[remmina]\nname=ruby\nprotocol=RDP\nserver=10.0.0.193\ncolordepth=32\n",
                encoding="utf-8",
            )
            peer = {"id": "ruby1", "name": "ruby", "ip": "10.0.0.193"}
            found = _find_saved_remmina_profile(
                "10.0.0.193", "ruby", "RDP", [rem_dir], peer=peer
            )
            self.assertEqual(found, saved)

            cfg = AppConfig()
            with mock.patch(
                "lanpulse.launchers.detect_rdp_client", return_value="flatpak:org.remmina.Remmina"
            ), mock.patch(
                "lanpulse.launchers._remmina_search_dirs", return_value=[rem_dir]
            ), mock.patch(
                "lanpulse.launchers._generated_remmina_profile_path", return_value=stale
            ), mock.patch(
                "lanpulse.launchers._spawn", return_value=(True, "ok")
            ) as spawn:
                ok, _ = launch_rdp(peer, cfg)
                self.assertTrue(ok)
                spawn.assert_called_once_with(
                    ["flatpak", "run", "org.remmina.Remmina", "-c", str(saved)]
                )
                self.assertFalse(stale.exists())

    def test_find_saved_remmina_profile_priority_and_alt_ips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rem_dir = Path(tmp)
            by_name = rem_dir / "a_name.remmina"
            by_name.write_text(
                "[remmina]\nname=Emerald - RDP\nprotocol=RDP\nserver=other-host\n",
                encoding="utf-8",
            )
            peer = {"id": "e1", "name": "emerald", "ip": "10.0.0.150", "alt_ips": ["10.0.0.151"]}
            self.assertEqual(
                _find_saved_remmina_profile("10.0.0.150", "emerald", "RDP", [rem_dir], peer=peer),
                by_name,
            )

            by_host = rem_dir / "z_host.remmina"
            by_host.write_text(
                "[remmina]\nname=Workstation\nprotocol=RDP\nserver=emerald.local\n",
                encoding="utf-8",
            )
            self.assertEqual(
                _find_saved_remmina_profile("10.0.0.150", "emerald", "RDP", [rem_dir], peer=peer),
                by_host,
            )

            by_ip = rem_dir / "z_ip.remmina"
            by_ip.write_text(
                "[remmina]\nname=Fallback\nprotocol=RDP\nserver=10.0.0.151:3389\n",
                encoding="utf-8",
            )
            self.assertEqual(
                _find_saved_remmina_profile("10.0.0.150", "emerald", "RDP", [rem_dir], peer=peer),
                by_ip,
            )

    def test_launch_rdp_flatpak_remmina(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_profile = Path(tmp) / "lanpulse_ruby1.remmina"
            cfg = AppConfig()
            peer = {"id": "ruby1", "name": "ruby", "ip": "10.0.0.193"}
            with mock.patch(
                "lanpulse.launchers.detect_rdp_client", return_value="flatpak:org.remmina.Remmina"
            ), mock.patch(
                "lanpulse.launchers._find_saved_remmina_profile", return_value=None
            ), mock.patch(
                "lanpulse.launchers._write_generated_remmina_profile", return_value=fake_profile
            ) as gen_mock, mock.patch(
                "lanpulse.launchers._spawn", return_value=(True, "ok")
            ) as spawn:
                ok, _ = launch_rdp(peer, cfg)
                self.assertTrue(ok)
                gen_mock.assert_called_once_with(peer, cfg, is_flatpak=True)
                spawn.assert_called_once_with(
                    ["flatpak", "run", "org.remmina.Remmina", "-c", str(fake_profile)]
                )

    def test_launch_files_prefers_smb_when_no_sftp(self) -> None:
        cfg = AppConfig()
        with mock.patch("lanpulse.launchers.detect_file_manager", return_value="dolphin"), mock.patch(
            "lanpulse.launchers._spawn", return_value=(True, "ok")
        ) as spawn:
            launch_files({"ip": "10.0.0.101", "services": ["smb"]}, cfg)
            spawn.assert_called_with(["dolphin", "smb://10.0.0.101/"])
            launch_files({"ip": "10.0.0.193", "services": ["ssh", "sftp", "smb"]}, cfg)
            spawn.assert_called_with(["dolphin", "sftp://10.0.0.193/"])


if __name__ == "__main__":
    unittest.main()
