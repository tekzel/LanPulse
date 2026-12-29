"""Unit tests for LanPulseMonitor 3-state machine, countdowns, persistence, and notifications."""

import tempfile
import unittest
from pathlib import Path

from lanpulse.config import AppConfig, PeerStore
from lanpulse.monitor import LanPulseMonitor
from lanpulse.protocol import sign_message


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestMonitorStateMachine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.store = PeerStore(Path(self.tmpdir.name) / "peers.json")
        self.clock = FakeClock(2000.0)
        self.secret = "test-cluster-secret"
        self.cfg = AppConfig(
            cluster_secret=self.secret,
            sleep_delay_sec=15,
            poll_interval_sec=10,
            show_self_in_list=False,
        )
        self.ping_map: dict[str, bool] = {"10.0.0.50": True}
        self.wol_calls: list[str] = []
        self.power_calls: list[dict] = []
        self.transitions: list[tuple[str, str, str]] = []

        self.mon = LanPulseMonitor(
            self.cfg,
            store=self.store,
            start_network=False,
            ping_fn=lambda ip: self.ping_map.get(ip, False),
            wol_fn=lambda mac, addrs: (self.wol_calls.append(mac) or 3),
            power_fn=self._fake_power,
            clock_fn=self.clock,
            broadcast_addrs_fn=lambda: ["10.0.0.255"],
            arp_fn=lambda: [],
        )
        self.mon.add_state_transition_listener(
            lambda peer, old_s, new_s: self.transitions.append((peer.id, old_s, new_s))
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _fake_power(self, **kwargs):
        self.power_calls.append(kwargs)
        action = kwargs["action"]
        if action == "suspend" and kwargs.get("delay_sec", 0) > 0:
            return {
                "ok": True,
                "action": "suspend",
                "state": "sleeping_soon",
                "delay_sec": kwargs["delay_sec"],
                "countdown_until": self.clock.now + kwargs["delay_sec"],
            }
        return {"ok": True, "action": action}

    def _hb(self, pid: str = "altair1", state: str = "awake", msg_type: str = "HEARTBEAT", extra=None):
        payload = {
            "type": msg_type,
            "id": pid,
            "name": "altair",
            "ip": "10.0.0.50",
            "mac": "aa:bb:cc:dd:ee:01",
            "os": "KDE neon 24.04",
            "wol_enabled": True,
            "state": state,
            "ts": int(self.clock.now),
        }
        if extra:
            payload.update(extra)
        return sign_message(payload, self.secret)

    def test_sleep_delay_and_cancel_flow(self) -> None:
        self.mon.handle_packet(self._hb())
        p = self.mon.get_peer("altair1")
        self.assertEqual(p["state"], "awake")
        self.assertTrue(p["paired"])

        # Sleep acts immediately with default 15s delay
        res = self.mon.sleep_peer("altair1")
        self.assertTrue(res["ok"])
        self.assertEqual(self.power_calls[-1]["delay_sec"], 15)
        self.assertEqual(self.mon.get_peer("altair1")["state"], "sleeping_soon")

        # Cancel restores awake
        res_cancel = self.mon.cancel_peer_power("altair1")
        self.assertTrue(res_cancel["ok"])
        self.assertEqual(self.mon.get_peer("altair1")["state"], "awake")

    def test_sleeping_soon_expires_to_asleep_then_wakes(self) -> None:
        self.mon.handle_packet(self._hb())
        self.mon.handle_packet(
            self._hb(
                state="sleeping_soon",
                msg_type="STATE_CHANGE",
                extra={"countdown_until": self.clock.now + 15.0},
            )
        )
        self.assertEqual(self.mon.get_peer("altair1")["state"], "sleeping_soon")

        # Timer + grace expires and ping fails -> asleep
        self.ping_map["10.0.0.50"] = False
        self.clock.advance(25.0)
        self.mon.tick()
        self.assertEqual(self.mon.get_peer("altair1")["state"], "asleep")

        # Wake sends magic packet and transitions to waking
        res = self.mon.wake_peer("altair1")
        self.assertTrue(res["ok"])
        self.assertEqual(self.wol_calls, ["aa:bb:cc:dd:ee:01"])
        self.assertEqual(self.mon.get_peer("altair1")["state"], "waking")

        # Waking timeout restores prior state 'asleep'
        self.clock.advance(65.0)
        self.mon.tick()
        self.assertEqual(self.mon.get_peer("altair1")["state"], "asleep")

        # Wake again, then host responds to ping -> awake
        self.mon.wake_peer("altair1")
        self.ping_map["10.0.0.50"] = True
        self.clock.advance(3.0)
        self.mon.tick()
        self.assertEqual(self.mon.get_peer("altair1")["state"], "awake")

    def test_aborted_sleep_recovers_after_grace(self) -> None:
        self.mon.handle_packet(self._hb())
        self.mon.handle_packet(self._hb(state="asleep", msg_type="STATE_CHANGE"))
        self.assertEqual(self.mon.get_peer("altair1")["state"], "asleep")

        # During 8s grace window, ping doesn't flip it back prematurely
        self.ping_map["10.0.0.50"] = True
        self.clock.advance(3.0)
        self.mon.tick()
        self.assertEqual(self.mon.get_peer("altair1")["state"], "asleep")

        # After grace window + poll interval, ping OK recovers to awake
        self.clock.advance(10.0)
        self.mon.tick()
        self.assertEqual(self.mon.get_peer("altair1")["state"], "awake")

    def test_off_and_rebooting_and_offline(self) -> None:
        self.mon.handle_packet(self._hb())
        self.mon.handle_packet(self._hb(state="off", msg_type="STATE_CHANGE"))
        self.assertEqual(self.mon.get_peer("altair1")["state"], "off")

        self.mon.handle_packet(self._hb(state="rebooting", msg_type="STATE_CHANGE"))
        self.assertEqual(self.mon.get_peer("altair1")["state"], "rebooting")
        self.clock.advance(125.0)
        self.mon.tick()
        self.assertEqual(self.mon.get_peer("altair1")["state"], "offline")

        # Heartbeat back to awake, then silence + 2 failed pings -> offline
        self.mon.handle_packet(self._hb())
        self.assertEqual(self.mon.get_peer("altair1")["state"], "awake")
        self.ping_map["10.0.0.50"] = False
        self.clock.advance(50.0)
        self.mon.tick()
        self.assertEqual(self.mon.get_peer("altair1")["state"], "awake")
        self.clock.advance(5.0)
        self.mon.tick()
        self.assertEqual(self.mon.get_peer("altair1")["state"], "offline")

    def test_invalid_signature_state_change_ignored_for_paired_peer(self) -> None:
        self.mon.handle_packet(self._hb())
        forged = {
            "type": "STATE_CHANGE",
            "id": "altair1",
            "name": "altair",
            "ip": "10.0.0.50",
            "state": "off",
        }
        accepted = self.mon.handle_packet(forged)
        self.assertFalse(accepted)
        self.assertEqual(self.mon.get_peer("altair1")["state"], "awake")

    def test_persistence_roundtrip(self) -> None:
        self.mon.handle_packet(self._hb())
        self.mon.update_peer("altair1", {"alias": "Main PC", "pinned": True})
        mon2 = LanPulseMonitor(
            self.cfg,
            store=self.store,
            start_network=False,
            clock_fn=self.clock,
        )
        p = mon2.get_peer("altair1")
        self.assertIsNotNone(p)
        self.assertEqual(p["display_name"], "Main PC")
        self.assertTrue(p["pinned"])

    def test_client_mode_tracks_only_self(self) -> None:
        client_cfg = AppConfig(role="client", cluster_secret=self.secret, sleep_delay_sec=15)
        cmon = LanPulseMonitor(
            client_cfg,
            store=PeerStore(Path(self.tmpdir.name) / "client_peers.json"),
            start_network=False,
            clock_fn=self.clock,
            arp_fn=lambda: [{"ip": "10.0.0.42", "mac": "b4:2e:99:33:aa:f6", "state": "REACHABLE"}],
        )
        # Other peer heartbeats and ARP imports are ignored in client mode
        self.assertFalse(cmon.handle_packet(self._hb(pid="other-pc")))
        disc = cmon.trigger_discovery(sweep_subnet=False)
        self.assertEqual(disc["imported_arp"], 0)
        self.assertEqual([p["id"] for p in cmon.list_peers()], [cmon.self_id])

        # Own agent sleeping_soon countdown still updates properly
        own_msg = self._hb(
            pid=cmon.self_id,
            state="sleeping_soon",
            msg_type="STATE_CHANGE",
            extra={"countdown_until": self.clock.now + 15.0, "requester": "Altair"},
        )
        self.assertTrue(cmon.handle_packet(own_msg))
        me = cmon.get_peer(cmon.self_id)
        self.assertEqual(me["state"], "sleeping_soon")
        self.assertEqual(me["requester"], "Altair")


if __name__ == "__main__":
    unittest.main()
