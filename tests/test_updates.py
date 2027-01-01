"""Unit and offscreen UI tests for OS pending updates and reboot-required UPD/RBT badges."""

import ipaddress
import os
import tempfile
import threading
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from lanpulse.config import AppConfig, PeerStore
from lanpulse.monitor import LanPulseMonitor
from lanpulse.protocol import sign_message
from lanpulse.updates import (
    PendingUpdatesCache,
    PendingUpdatesStatus,
    format_updates_summary,
    parse_apt_simulate_output,
    parse_dnf_check_update_output,
    parse_flatpak_updates_output,
    parse_zypper_lu_output,
)

try:
    from lanpulse.qt_compat import QtWidgets
    from lanpulse.ui.peer_card import PeerCard

    HAS_QT = True
except Exception:
    HAS_QT = False

_TEST_SUBNET = ipaddress.IPv4Network("192.168.86.0/24")


class TestUpdatesModule(unittest.TestCase):
    def test_parsers_and_summary_formatting(self) -> None:
        apt_out = (
            "Reading package lists...\n"
            "Building dependency tree...\n"
            "Inst openssl [3.0.13-0ubuntu3.4] (3.0.13-0ubuntu3.5 Ubuntu:24.04/noble)\n"
            "Inst libcurl4t64 [8.5.0-2ubuntu10.4] (8.5.0-2ubuntu10.5 Ubuntu:24.04/noble)\n"
            "Conf openssl (3.0.13-0ubuntu3.5)\n"
        )
        self.assertEqual(parse_apt_simulate_output(apt_out), 2)
        self.assertEqual(parse_apt_simulate_output("0 upgraded, 0 newly installed.\n"), 0)

        fp_out = "org.mozilla.firefox\norg.remmina.Remmina\norg.mozilla.firefox\n\n"
        self.assertEqual(parse_flatpak_updates_output(fp_out), 2)

        dnf_out = (
            "Obsoleting Packages\n"
            "Security: kernel-6.8.1\n"
            "bash.x86_64    5.2.26-3.fc40    updates\n"
            "curl.x86_64    8.6.0-8.fc40     updates\n"
        )
        self.assertEqual(parse_dnf_check_update_output(dnf_out, 100), 2)
        self.assertEqual(parse_dnf_check_update_output(dnf_out, 0), 0)

        zyp_out = (
            "S | Repository | Name | Current Version | Available Version | Arch\n"
            "v | Main | curl | 8.0 | 8.1 | x86_64\n"
            "v  Main  bash  5.1  5.2  x86_64\n"
        )
        self.assertEqual(parse_zypper_lu_output(zyp_out), 2)

        self.assertEqual(format_updates_summary([]), "")
        self.assertEqual(format_updates_summary([("APT", 1)]), "1 pending update (APT)")
        self.assertEqual(format_updates_summary([("APT", 5)]), "5 pending updates (APT)")
        self.assertEqual(
            format_updates_summary([("APT", 10), ("Flatpak", 2)]),
            "12 pending updates (10 APT, 2 Flatpak)",
        )
        self.assertEqual(
            format_updates_summary([("APT", 3)], reboot_required=True),
            "3 pending updates (APT) · Reboot required",
        )
        self.assertEqual(
            format_updates_summary([], reboot_required=True),
            "Reboot required to finish applying updates",
        )

    def test_cache_ttl_mtime_and_callback(self) -> None:
        from unittest import mock

        with mock.patch.dict(os.environ, {"LANPULSE_DISABLE_UPDATE_PROBE": "0"}):
            self._run_cache_ttl_mtime_and_callback()

    def _run_cache_ttl_mtime_and_callback(self) -> None:
        now_box = [1000.0]
        sig_box = [(1.0,)]
        rbt_box = [False]
        probe_results = [
            PendingUpdatesStatus(
                updates_available=4,
                updates_summary="4 pending updates (APT)",
                reboot_required=False,
                checked_at=1000.0,
            ),
            PendingUpdatesStatus(
                updates_available=0,
                updates_summary="",
                reboot_required=True,
                checked_at=1010.0,
            ),
        ]
        calls = [0]
        done = threading.Event()
        updates_seen: list[PendingUpdatesStatus] = []

        def fake_probe() -> PendingUpdatesStatus:
            idx = min(calls[0], len(probe_results) - 1)
            calls[0] += 1
            return probe_results[idx]

        def on_upd(st: PendingUpdatesStatus) -> None:
            updates_seen.append(st)
            done.set()

        cache = PendingUpdatesCache(
            probe_fn=fake_probe,
            sig_fn=lambda: sig_box[0],
            clock_fn=lambda: now_box[0],
            ttl_sec=1800.0,
            reboot_exists_fn=lambda: rbt_box[0],
        )

        # Initial call returns empty immediately and triggers background refresh
        first = cache.get(trigger_refresh=True, on_updated=on_upd)
        self.assertEqual(first.updates_available, 0)
        self.assertTrue(done.wait(timeout=2.0))
        self.assertEqual(calls[0], 1)
        self.assertEqual(updates_seen[-1].updates_available, 4)

        # Subsequent call within TTL & same mtime uses cache without re-probing
        now_box[0] = 1050.0
        cached = cache.get(trigger_refresh=True)
        self.assertEqual(cached.updates_available, 4)
        self.assertEqual(calls[0], 1)

        # mtime signature change triggers background re-probe -> clears updates, sets reboot
        done.clear()
        sig_box[0] = (2.0,)
        rbt_box[0] = True
        st = cache.get(trigger_refresh=True, on_updated=on_upd)
        self.assertTrue(st.reboot_required)
        self.assertTrue(done.wait(timeout=2.0))
        self.assertEqual(calls[0], 2)
        self.assertEqual(updates_seen[-1].updates_available, 0)
        self.assertTrue(updates_seen[-1].reboot_required)

    def test_monitor_propagates_and_persists_update_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = PeerStore(Path(tmp) / "peers.json")
            secret = "upd-test-secret"
            cfg = AppConfig(role="server", cluster_secret=secret, show_self_in_list=False)
            mon = LanPulseMonitor(
                cfg,
                store=store,
                start_network=False,
                local_subnets_fn=lambda: [_TEST_SUBNET],
                sweep_subnets_fn=lambda: [_TEST_SUBNET],
            )
            changed_events = [0]
            mon.add_peers_changed_listener(lambda: changed_events.__setitem__(0, changed_events[0] + 1))

            hb = sign_message(
                {
                    "type": "HEARTBEAT",
                    "id": "ruby-1",
                    "name": "ruby",
                    "ip": "192.168.86.36",
                    "mac": "48:4d:7e:f3:a9:1e",
                    "state": "awake",
                    "updates_available": 7,
                    "updates_summary": "7 pending updates (5 APT, 2 Flatpak)",
                    "reboot_required": True,
                },
                secret,
            )
            self.assertTrue(mon.handle_packet(hb))
            ruby = mon.get_peer("ruby-1")
            self.assertEqual(ruby["updates_available"], 7)
            self.assertEqual(ruby["updates_summary"], "7 pending updates (5 APT, 2 Flatpak)")
            self.assertTrue(ruby["reboot_required"])
            self.assertGreaterEqual(changed_events[0], 1)

            # Persistence roundtrip preserves update status while sleeping
            mon._persist_now()
            mon2 = LanPulseMonitor(
                cfg,
                store=store,
                start_network=False,
                local_subnets_fn=lambda: [_TEST_SUBNET],
                sweep_subnets_fn=lambda: [_TEST_SUBNET],
            )
            ruby2 = mon2.get_peer("ruby-1")
            self.assertEqual(ruby2["updates_available"], 7)
            self.assertTrue(ruby2["reboot_required"])

            # Subsequent heartbeat with 0 updates & no reboot clears both flags
            hb_clear = sign_message(
                {
                    "type": "HEARTBEAT",
                    "id": "ruby-1",
                    "name": "ruby",
                    "ip": "192.168.86.36",
                    "mac": "48:4d:7e:f3:a9:1e",
                    "state": "awake",
                    "updates_available": 0,
                    "updates_summary": "",
                    "reboot_required": False,
                },
                secret,
            )
            mon.handle_packet(hb_clear)
            ruby_clean = mon.get_peer("ruby-1")
            self.assertEqual(ruby_clean["updates_available"], 0)
            self.assertFalse(ruby_clean["reboot_required"])

    @unittest.skipUnless(HAS_QT, "QtWidgets not available")
    def test_peercard_flag_badges_visibility_tooltips_and_paint(self) -> None:
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        peer = {
            "id": "ruby-1",
            "name": "ruby",
            "display_name": "ruby",
            "ip": "192.168.86.36",
            "mac": "48:4d:7e:f3:a9:1e",
            "managed": True,
            "paired": True,
            "state": "awake",
            "updates_available": 0,
            "updates_summary": "",
            "reboot_required": False,
        }
        card = PeerCard(peer)
        card.show()
        app.processEvents()
        self.assertFalse(card.unpd_flag.isVisible())
        self.assertFalse(card.upd_flag.isVisible())
        self.assertFalse(card.rbt_flag.isVisible())

        # Unpaired managed peer shows blue UNPD flag with tooltip and paints cleanly
        peer["managed"] = True
        peer["paired"] = False
        card.update_peer(peer)
        app.processEvents()
        self.assertTrue(card.unpd_flag.isVisible())
        self.assertIn("pairing", card.unpd_flag.toolTip().lower())
        self.assertFalse(card.unpd_flag.grab().isNull())

        # Unmanaged peer does NOT show UNPD flag
        peer["managed"] = False
        peer["paired"] = False
        card.update_peer(peer)
        app.processEvents()
        self.assertFalse(card.unpd_flag.isVisible())

        # Restore managed + paired for UPD/RBT assertions
        peer["managed"] = True
        peer["paired"] = True

        # Both flags visible with tooltips and paint cleanly
        peer["updates_available"] = 5
        peer["updates_summary"] = "5 pending updates (APT) · Reboot required"
        peer["reboot_required"] = True
        card.update_peer(peer)
        app.processEvents()
        self.assertTrue(card.upd_flag.isVisible())
        self.assertTrue(card.rbt_flag.isVisible())
        self.assertEqual(card.upd_flag.toolTip(), "5 pending updates (APT) · Reboot required")
        self.assertIn("reboot", card.rbt_flag.toolTip().lower())
        self.assertFalse(card.upd_flag.grab().isNull())
        self.assertFalse(card.rbt_flag.grab().isNull())

        # Reboot-only state
        peer["updates_available"] = 0
        peer["updates_summary"] = "Reboot required to finish applying updates"
        peer["reboot_required"] = True
        card.update_peer(peer)
        app.processEvents()
        self.assertFalse(card.upd_flag.isVisible())
        self.assertTrue(card.rbt_flag.isVisible())

        card.close()
        card.deleteLater()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
