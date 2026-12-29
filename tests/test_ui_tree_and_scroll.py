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


if __name__ == "__main__":
    unittest.main()
