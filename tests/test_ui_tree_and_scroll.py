"""Headless Qt tests for MainWindow 3-branch collapsible tree view and scroll retention."""

import ipaddress
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from lanpulse.config import AppConfig, PeerStore
from lanpulse.monitor import LanPulseMonitor, PeerRecord

try:
    from lanpulse.qt_compat import QtCore, QtWidgets
    from lanpulse.ui.main_window import MainWindow

    HAS_QT = True
except Exception:
    HAS_QT = False

_TEST_SUBNET = ipaddress.IPv4Network("192.168.86.0/24")


@unittest.skipUnless(HAS_QT, "QtWidgets not available")
class TestUITreeAndScroll(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _process_events(self, rounds: int = 4) -> None:
        for _ in range(rounds):
            self.app.processEvents()

    def test_tree_defaults_scroll_retention_and_promotion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = PeerStore(Path(tmp) / "peers.json")
            cfg = AppConfig(
                role="server",
                cluster_secret="test-secret",
                show_self_in_list=False,
                check_updates_enabled=False,
            )
            mon = LanPulseMonitor(
                cfg,
                store=store,
                start_network=False,
                local_subnets_fn=lambda: [_TEST_SUBNET],
                sweep_subnets_fn=lambda: [_TEST_SUBNET],
            )
            with mon._lock:
                # 1 managed peer
                mon._peers["altair"] = PeerRecord(
                    id="altair",
                    name="Altair",
                    ip="192.168.86.10",
                    mac="b4:2e:99:33:aa:f6",
                    managed=True,
                    paired=True,
                    state="awake",
                )
                # 6 identified peers
                for idx in range(6):
                    pid = f"id-{idx}"
                    mon._peers[pid] = PeerRecord(
                        id=pid,
                        name=f"NAS-{idx}",
                        ip=f"192.168.86.{20 + idx}",
                        mac=f"24:5e:be:41:ad:{idx:02x}",
                        device_type="NAS / Storage",
                        services=["ssh", "sftp", "web"],
                        web_url=f"http://192.168.86.{20 + idx}:8080",
                        state="awake",
                    )
                # 6 unidentified peers
                for idx in range(6):
                    pid = f"unk-{idx}"
                    mon._peers[pid] = PeerRecord(
                        id=pid,
                        name=f"192.168.86.{50 + idx}",
                        ip=f"192.168.86.{50 + idx}",
                        mac=f"ca:88:87:bc:45:{idx:02x}",
                        randomized_mac=True,
                        device_type="Phone / Tablet",
                        state="awake",
                    )

            win = MainWindow(mon, enable_tray=False, skip_update_check=True)
            win.resize(760, 420)
            win.show()
            self._process_events()

            try:
                # Default expand states (pinned is auto-hidden when empty)
                self.assertTrue(win._branches["pinned"].is_expanded())
                self.assertFalse(win._branches["pinned"].isVisible())
                self.assertTrue(win._branches["managed"].is_expanded())
                self.assertFalse(win._branches["identified"].is_expanded())
                self.assertFalse(win._branches["unidentified"].is_expanded())

                self.assertEqual(win._branches["pinned"].card_ids, [])
                self.assertEqual(win._branches["managed"].card_ids, ["altair"])
                self.assertEqual(len(win._branches["identified"].card_ids), 6)
                self.assertEqual(len(win._branches["unidentified"].card_ids), 6)

                # Expand identified & unidentified, scroll down partway
                win._branches["identified"].set_expanded(True)
                win._branches["unidentified"].set_expanded(True)
                self._process_events()

                vbar = win.scroll_area.verticalScrollBar()
                self.assertGreater(vbar.maximum(), 100)
                target_scroll = min(220, vbar.maximum())
                vbar.setValue(target_scroll)
                self._process_events()
                self.assertEqual(vbar.value(), target_scroll)

                # Repeated unchanged refreshes keep scroll & expansion intact
                win.refresh_peers()
                self._process_events()
                self.assertEqual(vbar.value(), target_scroll)
                self.assertTrue(win._branches["identified"].is_expanded())
                self.assertTrue(win._branches["unidentified"].is_expanded())

                # Updating a peer state (non-structural) keeps scroll & expansion intact
                with mon._lock:
                    mon._peers["id-2"].state = "offline"
                win.refresh_peers()
                self._process_events()
                self.assertEqual(vbar.value(), target_scroll)
                self.assertTrue(win._branches["identified"].is_expanded())
                self.assertTrue(win._branches["unidentified"].is_expanded())

                # Giving an unidentified peer an alias promotes it to identified
                mon.update_peer("unk-0", {"alias": "Living Room Sensor"})
                win.refresh_peers()
                self._process_events()
                self.assertIn("unk-0", win._branches["identified"].card_ids)
                self.assertNotIn("unk-0", win._branches["unidentified"].card_ids)
                self.assertEqual(vbar.value(), target_scroll)

                # One-click pinning moves device to top Pinned Devices branch (auto-visible & expanded)
                win._cards["id-0"].pin_toggled.emit("id-0", True)
                self._process_events()
                self.assertTrue(win._branches["pinned"].isVisible())
                self.assertTrue(win._branches["pinned"].is_expanded())
                self.assertEqual(win._branches["pinned"].card_ids, ["id-0"])
                self.assertNotIn("id-0", win._branches["identified"].card_ids)
                self.assertEqual(vbar.value(), target_scroll)

                # Unpinning moves device back and hides empty Pinned section
                win._cards["id-0"].pin_toggled.emit("id-0", False)
                self._process_events()
                self.assertFalse(win._branches["pinned"].isVisible())
                self.assertEqual(win._branches["pinned"].card_ids, [])
                self.assertIn("id-0", win._branches["identified"].card_ids)
                self.assertEqual(vbar.value(), target_scroll)
            finally:
                win.close()
                win.deleteLater()
                self._process_events()

    def test_settings_save_offers_local_agent_key_sync(self) -> None:
        from unittest import mock
        from lanpulse.config import derive_secret_from_password
        from lanpulse.ui.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "repo"
            helper = repo_dir / "scripts" / "lanpulse-set-key.sh"
            helper.parent.mkdir(parents=True)
            helper.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

            secret_file = Path(tmp) / "secret.key"
            secret_file.write_text("old-agent-key\n", encoding="utf-8")

            cfg_file = Path(tmp) / "config.json"
            cfg = AppConfig(cluster_secret="old-agent-key", secret_file=str(secret_file))

            # 1. Entering a new pairing password prompts to apply to local agent on Save
            dlg = SettingsDialog(cfg, repo_dir)
            dlg.password_edit.setText("new-pair-pw")
            expected_key = derive_secret_from_password("new-pair-pw")
            yes_btn = (
                QtWidgets.QMessageBox.StandardButton.Yes
                if hasattr(QtWidgets.QMessageBox, "StandardButton")
                else QtWidgets.QMessageBox.Yes
            )
            with mock.patch.object(cfg.__class__, "save"), mock.patch(
                "lanpulse.ui.settings_dialog.sync_autostart_entry"
            ), mock.patch.object(
                QtWidgets.QMessageBox, "question", return_value=yes_btn
            ) as q_mock, mock.patch.object(
                dlg, "_apply_to_local_agent", return_value=True
            ) as apply_mock:
                dlg._on_save()
                q_mock.assert_called_once()
                apply_mock.assert_called_once_with(key_override=expected_key)
            dlg.close()
            dlg.deleteLater()

            # 2. When secret_file already matches saved key, no prompt is shown
            secret_file.write_text(f"{expected_key}\n", encoding="utf-8")
            cfg_synced = AppConfig(cluster_secret=expected_key, secret_file=str(secret_file))
            dlg2 = SettingsDialog(cfg_synced, repo_dir)
            with mock.patch.object(cfg_synced.__class__, "save"), mock.patch(
                "lanpulse.ui.settings_dialog.sync_autostart_entry"
            ), mock.patch.object(
                QtWidgets.QMessageBox, "question", return_value=yes_btn
            ) as q_mock2:
                dlg2._on_save()
                q_mock2.assert_not_called()
            dlg2.close()
            dlg2.deleteLater()
            self._process_events()
            _ = cfg_file


if __name__ == "__main__":
    unittest.main()
