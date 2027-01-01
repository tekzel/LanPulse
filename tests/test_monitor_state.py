"""Unit tests for LanPulseMonitor 3-state machine, countdowns, persistence, and notifications."""

import ipaddress
import tempfile
import unittest
from pathlib import Path

from lanpulse.config import AppConfig, PeerStore
from lanpulse.monitor import LanPulseMonitor, PeerRecord, classify_peer_group
from lanpulse.protocol import sign_message

_TEST_SUBNET = ipaddress.IPv4Network("10.0.0.0/24")
_NEW_SUBNET = ipaddress.IPv4Network("192.168.86.0/24")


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
            local_subnets_fn=lambda: [_TEST_SUBNET],
            sweep_subnets_fn=lambda: [_TEST_SUBNET],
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

    def test_paired_transition_emits_peers_changed_immediately(self) -> None:
        changed = [0]
        self.mon.add_peers_changed_listener(lambda: changed.__setitem__(0, changed[0] + 1))

        unsigned_hb = {
            "type": "HEARTBEAT",
            "id": "aqua1",
            "name": "aqua",
            "ip": "10.0.0.55",
            "mac": "aa:bb:cc:dd:ee:55",
            "os": "Linux Mint 27",
            "wol_enabled": True,
            "state": "awake",
            "ts": int(self.clock.now),
        }
        self.assertTrue(self.mon.handle_packet(unsigned_hb))
        p_unpaired = self.mon.get_peer("aqua1")
        self.assertIsNotNone(p_unpaired)
        self.assertTrue(p_unpaired["managed"])
        self.assertFalse(p_unpaired["paired"])
        self.assertEqual(p_unpaired["state"], "awake")

        before_count = changed[0]
        signed_hb = sign_message(dict(unsigned_hb), self.secret)
        self.assertTrue(self.mon.handle_packet(signed_hb))
        p_paired = self.mon.get_peer("aqua1")
        self.assertTrue(p_paired["paired"])
        self.assertEqual(p_paired["state"], "awake")
        self.assertEqual(changed[0], before_count + 1)

    def test_persistence_roundtrip(self) -> None:
        self.mon.handle_packet(self._hb())
        self.mon.update_peer("altair1", {"alias": "Main PC", "pinned": True})
        mon2 = LanPulseMonitor(
            self.cfg,
            store=self.store,
            start_network=False,
            clock_fn=self.clock,
            local_subnets_fn=lambda: [_TEST_SUBNET],
            sweep_subnets_fn=lambda: [_TEST_SUBNET],
        )
        p = mon2.get_peer("altair1")
        self.assertIsNotNone(p)
        self.assertEqual(p["display_name"], "Main PC")
        self.assertTrue(p["pinned"])

    def test_device_group_classification(self) -> None:
        self.assertEqual(classify_peer_group(PeerRecord(id="m1", name="altair", managed=True)), "managed")
        self.assertEqual(
            classify_peer_group(PeerRecord(id="i1", name="192.168.86.10", ip="192.168.86.10", services=["ssh"])),
            "identified",
        )
        self.assertEqual(
            classify_peer_group(PeerRecord(id="i2", name="192.168.86.11", ip="192.168.86.11", web_url="http://192.168.86.11")),
            "identified",
        )
        self.assertEqual(
            classify_peer_group(PeerRecord(id="i3", name="SUNRISE", ip="192.168.86.20", device_type="NAS / Storage")),
            "identified",
        )
        self.assertEqual(
            classify_peer_group(PeerRecord(id="i4", name="192.168.86.21", ip="192.168.86.21", alias="Office Plug")),
            "identified",
        )
        self.assertEqual(
            classify_peer_group(PeerRecord(id="i5", name="192.168.86.22", ip="192.168.86.22", pinned=True)),
            "pinned",
        )
        self.assertEqual(
            classify_peer_group(PeerRecord(id="i5m", name="altair", managed=True, pinned=True)),
            "pinned",
        )
        self.assertEqual(
            classify_peer_group(PeerRecord(id="i6", name="192.168.86.23", ip="192.168.86.23", mdns_name="printer.local")),
            "identified",
        )
        # Verify set_peer_pinned() promotes an unmanaged device ahead of managed peers
        self.mon.handle_packet(self._hb())
        nas = self.mon.add_manual_peer("NAS", "10.0.0.101", "24:5e:be:41:ad:9f")
        self.assertEqual(self.mon.list_peers()[0]["id"], "altair1")
        self.assertTrue(self.mon.set_peer_pinned(nas["id"], True))
        peers_after_pin = self.mon.list_peers()
        self.assertEqual(peers_after_pin[0]["id"], nas["id"])
        self.assertEqual(peers_after_pin[0]["device_group"], "pinned")
        self.assertTrue(self.mon.set_peer_pinned(nas["id"], False))
        self.assertEqual(self.mon.get_peer(nas["id"])["device_group"], "identified")
        self.assertEqual(
            classify_peer_group(PeerRecord(id="u1", name="192.168.86.30", ip="192.168.86.30")),
            "unidentified",
        )
        self.assertEqual(
            classify_peer_group(
                PeerRecord(
                    id="u2",
                    name="192.168.86.31",
                    ip="192.168.86.31",
                    vendor="Espressif Inc.",
                    device_type="Unknown Device",
                )
            ),
            "unidentified",
        )
        self.assertEqual(
            classify_peer_group(
                PeerRecord(
                    id="u3",
                    name="Phone / Tablet",
                    ip="192.168.86.32",
                    vendor="Private / Randomized MAC",
                    device_type="Phone / Tablet",
                    randomized_mac=True,
                )
            ),
            "unidentified",
        )

    def test_out_of_subnet_unmanaged_purged_managed_and_pinned_preserved(self) -> None:
        self.store.save(
            [
                {
                    "id": "managed-old",
                    "name": "altair",
                    "ip": "10.0.0.42",
                    "mac": "b4:2e:99:33:aa:f6",
                    "managed": True,
                    "state": "asleep",
                },
                {
                    "id": "pinned-old",
                    "name": "Pinned NAS",
                    "ip": "10.0.0.101",
                    "mac": "24:5e:be:41:ad:9f",
                    "managed": False,
                    "pinned": True,
                    "state": "offline",
                },
                {
                    "id": "stale-old",
                    "name": "10.0.0.155",
                    "ip": "10.0.0.155",
                    "mac": "aa:bb:cc:dd:ee:55",
                    "managed": False,
                    "pinned": False,
                    "state": "offline",
                },
            ]
        )
        mon_new = LanPulseMonitor(
            self.cfg,
            store=self.store,
            start_network=False,
            clock_fn=self.clock,
            local_subnets_fn=lambda: [_NEW_SUBNET],
            sweep_subnets_fn=lambda: [_NEW_SUBNET],
        )
        self.assertIsNotNone(mon_new.get_peer("managed-old"))
        self.assertIsNotNone(mon_new.get_peer("pinned-old"))
        self.assertIsNone(mon_new.get_peer("stale-old"))

    def test_in_subnet_unmanaged_purged_after_failures_and_sweep(self) -> None:
        pings: dict[str, bool] = {"10.0.0.70": False, "10.0.0.71": False}
        arps: list[dict[str, str]] = [
            {"ip": "10.0.0.71", "mac": "aa:bb:cc:00:00:71", "state": "REACHABLE"},
        ]
        mon = LanPulseMonitor(
            self.cfg,
            store=PeerStore(Path(self.tmpdir.name) / "purge_peers.json"),
            start_network=False,
            ping_fn=lambda ip: pings.get(ip, False),
            clock_fn=self.clock,
            broadcast_addrs_fn=lambda: ["10.0.0.255"],
            arp_fn=lambda: arps,
            local_subnets_fn=lambda: [_TEST_SUBNET],
            sweep_subnets_fn=lambda: [_TEST_SUBNET],
        )
        p = mon.add_manual_peer("old-box", "10.0.0.70", "aa:bb:cc:00:00:70")
        pid = p["id"]
        with mon._lock:
            mon._peers[pid].state = "awake"
            mon._peers[pid].last_ping_at = self.clock.now - 20

        # 1st failed ping -> still awake
        mon.tick()
        self.assertEqual(mon.get_peer(pid)["state"], "awake")
        # 2nd failed ping -> offline
        self.clock.advance(20.0)
        mon.tick()
        self.assertEqual(mon.get_peer(pid)["state"], "offline")
        # 3rd failed ping -> purged
        self.clock.advance(20.0)
        mon.tick()
        self.assertIsNone(mon.get_peer(pid))

        # Offline unmanaged peer purged immediately on sweep when unresponsive,
        # while ping-blocking REACHABLE ARP peer is retained
        p2 = mon.add_manual_peer("dead-box", "10.0.0.72", "aa:bb:cc:00:00:72")
        p3 = mon.add_manual_peer("stealth-box", "10.0.0.71", "aa:bb:cc:00:00:71")
        with mon._lock:
            mon._peers[p2["id"]].state = "offline"
            mon._peers[p3["id"]].state = "awake"
        mon.trigger_discovery(sweep_subnet=True)
        self.assertIsNone(mon.get_peer(p2["id"]))
        self.assertIsNotNone(mon.get_peer(p3["id"]))

    def test_same_mac_ip_migration_and_alt_ips_replace(self) -> None:
        store = PeerStore(Path(self.tmpdir.name) / "migrate.json")
        store.save(
            [
                {
                    "id": "arp-245ebe41ad9f",
                    "name": "SUNRISE",
                    "alias": "Home NAS",
                    "ip": "10.0.0.101",
                    "mac": "24:5e:be:41:ad:9f",
                    "alt_ips": ["10.0.0.102"],
                    "managed": False,
                    "state": "awake",
                    "web_url": "http://10.0.0.101:8080",
                }
            ]
        )
        mon = LanPulseMonitor(
            self.cfg,
            store=store,
            start_network=False,
            ping_fn=lambda ip: ip == "192.168.86.40",
            clock_fn=self.clock,
            broadcast_addrs_fn=lambda: ["192.168.86.255"],
            arp_fn=lambda: [
                {"ip": "192.168.86.40", "mac": "24:5e:be:41:ad:9f", "state": "REACHABLE"}
            ],
            local_subnets_fn=lambda: [_NEW_SUBNET],
            sweep_subnets_fn=lambda: [_NEW_SUBNET],
        )
        # Note: startup pruned old 10.0.0.101 unmanaged peer; verify live migration during discovery
        with mon._lock:
            from lanpulse.monitor import PeerRecord as PR

            mon._peers["arp-245ebe41ad9f"] = PR(
                id="arp-245ebe41ad9f",
                name="10.0.0.101",
                alias="Home NAS",
                ip="10.0.0.101",
                mac="24:5e:be:41:ad:9f",
                alt_ips=["10.0.0.102"],
                managed=False,
                state="awake",
                web_url="http://10.0.0.101:8080",
            )
        # Run trigger_discovery with identify mocked to avoid real network sockets
        from unittest import mock

        with mock.patch.object(mon, "identify_peer", return_value={"ok": True}):
            res = mon.trigger_discovery(sweep_subnet=True)
        self.assertEqual(res["migrated"], 1)
        nas = mon.get_peer("arp-245ebe41ad9f")
        self.assertIsNotNone(nas)
        self.assertEqual(nas["ip"], "192.168.86.40")
        self.assertEqual(nas["alias"], "Home NAS")
        self.assertEqual(nas["alt_ips"], [])
        self.assertEqual(nas["web_url"], "")
        self.assertIsNone(mon.get_peer("ip-192-168-86-40"))

        # Managed peer all_ips replaces stale alt_ips instead of appending forever
        mon.handle_packet(
            self._hb(extra={"ip": "10.0.0.50", "all_ips": ["10.0.0.50", "10.0.0.51"]})
        )
        self.assertEqual(mon.get_peer("altair1")["alt_ips"], ["10.0.0.51"])
        mon.handle_packet(
            self._hb(extra={"ip": "192.168.86.50", "all_ips": ["192.168.86.50"]})
        )
        self.assertEqual(mon.get_peer("altair1")["alt_ips"], [])

    def test_reformatted_managed_peer_same_mac_collapses_stale_entry(self) -> None:
        with self.mon._lock:
            self.mon._peers["old-aqua"] = PeerRecord(
                id="old-aqua",
                name="mint-old",
                ip="192.168.86.44",
                mac="aa:bb:cc:dd:ee:44",
                managed=True,
                pinned=True,
                state="offline",
                last_seen=1000.0,
            )
        hb_new = sign_message(
            {
                "type": "HEARTBEAT",
                "id": "new-aqua",
                "name": "aqua",
                "ip": "192.168.86.44",
                "mac": "aa:bb:cc:dd:ee:44",
                "os": "Linux Mint 27",
                "state": "awake",
                "ts": int(self.clock.now),
            },
            self.secret,
        )
        self.assertTrue(self.mon.handle_packet(hb_new))
        self.assertIsNone(self.mon.get_peer("old-aqua"))
        new_aqua = self.mon.get_peer("new-aqua")
        self.assertIsNotNone(new_aqua)
        self.assertEqual(new_aqua["name"], "aqua")
        self.assertTrue(new_aqua["pinned"])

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
