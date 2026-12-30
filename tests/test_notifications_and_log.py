"""Tests for pinned-only notifications and persistent Activity EventLog."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from lanpulse.config import AppConfig, PeerStore
from lanpulse.event_log import EventLog, format_transition
from lanpulse.monitor import LanPulseMonitor, PeerRecord
from lanpulse.qt_compat import QtWidgets
from lanpulse.ui.tray import LanPulseTray


class TestConfigAndEventLog(unittest.TestCase):
    def test_notify_pinned_only_default_and_roundtrip(self) -> None:
        self.assertTrue(AppConfig().notify_pinned_only)
        self.assertTrue(AppConfig.from_dict({}).notify_pinned_only)
        cfg = AppConfig.from_dict({"notify_pinned_only": False})
        self.assertFalse(cfg.notify_pinned_only)
        reloaded = AppConfig.from_dict(cfg.to_dict())
        self.assertFalse(reloaded.notify_pinned_only)

    def test_event_log_format_filter_rotation_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "events.log"
            ev = EventLog(path=log_path, max_entries=3)

            p_host = PeerRecord(id="p1", name="altair", ip="192.168.86.10", pinned=True)
            line1 = format_transition(p_host, "awake", "offline", timestamp=1700000000.0)
            self.assertIn("altair (192.168.86.10) [pinned]", line1)
            self.assertIn("Awake -> Offline", line1)

            p_ip_only = PeerRecord(id="p2", name="192.168.86.203", ip="192.168.86.203", pinned=False)
            line2 = format_transition(p_ip_only, "awake", "offline", timestamp=1700000001.0)
            self.assertIn("192.168.86.203", line2)
            self.assertNotIn("(192.168.86.203)", line2)
            self.assertNotIn("[pinned]", line2)

            ev.record_transition(p_host, "awake", "asleep", timestamp=1.0)
            ev.record_transition(p_ip_only, "awake", "offline", timestamp=2.0)
            ev.record_transition(p_host, "asleep", "awake", timestamp=3.0)
            ev.record_transition(p_ip_only, "offline", "awake", timestamp=4.0)

            recent = ev.read_recent(limit=10, newest_first=True)
            self.assertEqual(len(recent), 3)
            self.assertIn("192.168.86.203  Offline -> Awake", recent[0])
            self.assertIn("altair (192.168.86.10) [pinned]  Asleep -> Awake", recent[1])
            self.assertIn("192.168.86.203  Awake -> Offline", recent[2])

            pinned_only = ev.read_recent(limit=10, pinned_only=True, newest_first=True)
            self.assertEqual(len(pinned_only), 1)
            self.assertIn("altair (192.168.86.10) [pinned]", pinned_only[0])

            ev.clear()
            self.assertEqual(ev.read_recent(), [])

    def test_monitor_logs_both_pinned_and_unpinned_transitions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = PeerStore(path=Path(tmp) / "peers.json")
            cfg = AppConfig(notify_pinned_only=True)
            monitor = LanPulseMonitor(cfg, store=store, start_network=False)
            self.assertEqual(monitor.event_log.path, Path(tmp) / "events.log")

            pinned = PeerRecord(id="p1", name="rig", ip="192.168.86.50", pinned=True, state="awake")
            unpinned = PeerRecord(id="p2", name="192.168.86.203", ip="192.168.86.203", pinned=False, state="awake")
            monitor._emit_transition(pinned, "awake", "asleep")
            monitor._emit_transition(unpinned, "awake", "offline")

            entries = monitor.event_log.read_recent(newest_first=False)
            self.assertEqual(len(entries), 2)
            self.assertIn("rig (192.168.86.50) [pinned]  Awake -> Asleep", entries[0])
            self.assertIn("192.168.86.203  Awake -> Offline", entries[1])


class TestPinnedOnlyNotifications(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._store = PeerStore(path=Path(self._tmp.name) / "peers.json")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_tray(self, notify_pinned_only: bool = True) -> tuple[LanPulseTray, list[tuple[str, str, bool]]]:
        cfg = AppConfig(
            notify_enabled=True,
            notify_pinned_only=notify_pinned_only,
            notify_on_awake=True,
            notify_on_asleep=True,
            notify_on_off=True,
            notify_on_offline=True,
            notify_on_sleep_warning=True,
        )
        monitor = LanPulseMonitor(cfg, store=self._store, start_network=False)
        tray = LanPulseTray(monitor)
        sent: list[tuple[str, str, bool]] = []
        mock.patch.object(
            tray,
            "_send_notification",
            side_effect=lambda title, body, urgent=False: sent.append((title, body, urgent)),
        ).start()
        self.addCleanup(mock.patch.stopall)
        return tray, sent

    def test_unpinned_suppressed_when_pinned_only_enabled(self) -> None:
        tray, sent = self._make_tray(notify_pinned_only=True)
        unpinned = PeerRecord(
            id="u1",
            name="192.168.86.203",
            ip="192.168.86.203",
            pinned=False,
            countdown_until=time.time() + 15,
        )
        for old_s, new_s in (
            ("awake", "offline"),
            ("awake", "asleep"),
            ("offline", "awake"),
            ("awake", "off"),
            ("awake", "sleeping_soon"),
        ):
            tray.notify_transition(unpinned, old_s, new_s)
        self.assertEqual(sent, [])

    def test_pinned_and_urgent_self_sleep_notify(self) -> None:
        tray, sent = self._make_tray(notify_pinned_only=True)
        pinned = PeerRecord(
            id="p1",
            name="workstation",
            ip="192.168.86.11",
            pinned=True,
            countdown_until=time.time() + 15,
        )
        tray.notify_transition(pinned, "awake", "offline")
        tray.notify_transition(pinned, "awake", "asleep")
        tray.notify_transition(pinned, "asleep", "awake")
        tray.notify_transition(pinned, "awake", "off")
        tray.notify_transition(pinned, "awake", "sleeping_soon")
        self.assertEqual(len(sent), 5)

        # Muted pinned peer must stay silent
        muted = PeerRecord(id="p2", name="quiet", ip="192.168.86.12", pinned=True, muted=True)
        tray.notify_transition(muted, "awake", "offline")
        self.assertEqual(len(sent), 5)

        # Urgent local sleep warning must fire even when not pinned
        me = PeerRecord(
            id="self",
            name="altair",
            is_self=True,
            pinned=False,
            countdown_until=time.time() + 15,
        )
        tray.notify_transition(me, "awake", "sleeping_soon")
        self.assertEqual(len(sent), 6)
        self.assertTrue(sent[-1][2])
        self.assertIn("Sleep Countdown", sent[-1][0])

    def test_unpinned_notifies_when_pinned_only_disabled(self) -> None:
        tray, sent = self._make_tray(notify_pinned_only=False)
        unpinned = PeerRecord(id="u1", name="192.168.86.203", ip="192.168.86.203", pinned=False)
        tray.notify_transition(unpinned, "awake", "offline")
        self.assertEqual(len(sent), 1)
        self.assertIn("192.168.86.203", sent[0][1])


if __name__ == "__main__":
    unittest.main()
