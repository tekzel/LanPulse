"""End-to-end loopback tests for LanPulseAgent TCP RPC and LocalAPIServer."""

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from lanpulse.agent import LanPulseAgent
from lanpulse.config import AppConfig, PeerStore
from lanpulse.local_api import LocalAPIServer
from lanpulse.monitor import LanPulseMonitor
from lanpulse.protocol import send_power_command, sign_message


class TestAgentAndLocalAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.secret = "loopback-secret-key"
        self.executed_actions: list[str] = []
        self.agent = LanPulseAgent(
            secret_override=self.secret,
            udp_port=0,  # disable UDP socket for isolated loopback test
            tcp_port=0,  # ephemeral port
            bind_ip="127.0.0.1",
            use_logind=False,
            dry_run_power=True,
            power_callback=lambda action: self.executed_actions.append(action),
        )
        self.agent.start_background()

        self.tmpdir = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(cluster_secret=self.secret, sleep_delay_sec=15, show_self_in_list=True)
        self.mon = LanPulseMonitor(
            self.cfg,
            store=PeerStore(Path(self.tmpdir.name) / "peers.json"),
            start_network=False,
            ping_fn=lambda _ip: False,
            wol_fn=lambda _mac, _addrs: 3,
            broadcast_addrs_fn=lambda: ["127.0.0.1"],
            arp_fn=lambda: [],
        )
        # Register the loopback agent as a peer in monitor
        self.mon.handle_packet(
            sign_message(
                {
                    "type": "HEARTBEAT",
                    "id": self.agent.peer_id,
                    "name": "agent-host",
                    "ip": "127.0.0.1",
                    "mac": "aa:bb:cc:dd:ee:99",
                    "agent_port": self.agent.actual_tcp_port,
                    "state": "awake",
                    "ts": int(time.time()),
                },
                self.secret,
            )
        )
        self.ui_shown = threading.Event()
        self.api = LocalAPIServer(self.mon, port=0, on_show_ui=lambda: self.ui_shown.set())
        self.api.start()

    def tearDown(self) -> None:
        self.api.stop()
        self.agent.stop()
        self.tmpdir.cleanup()

    def _get(self, path: str):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.api.actual_port}{path}", timeout=3) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def _post(self, path: str, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.api.actual_port}{path}",
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=4) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_agent_rejects_wrong_secret_and_wrong_target(self) -> None:
        resp_bad = send_power_command(
            "127.0.0.1",
            self.agent.actual_tcp_port,
            target_id=self.agent.peer_id,
            action="suspend",
            secret="wrong-key",
        )
        self.assertFalse(resp_bad["ok"])

        resp_target = send_power_command(
            "127.0.0.1",
            self.agent.actual_tcp_port,
            target_id="other-machine",
            action="suspend",
            secret=self.secret,
        )
        self.assertFalse(resp_target["ok"])
        self.assertEqual(self.executed_actions, [])

    def test_agent_delayed_sleep_and_cancel(self) -> None:
        resp = send_power_command(
            "127.0.0.1",
            self.agent.actual_tcp_port,
            target_id=self.agent.peer_id,
            action="suspend",
            secret=self.secret,
            delay_sec=2,
            requester="altair",
        )
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["state"], "sleeping_soon")

        st = send_power_command(
            "127.0.0.1",
            self.agent.actual_tcp_port,
            target_id=self.agent.peer_id,
            action="status",
            secret=self.secret,
        )
        self.assertTrue(st["ok"])
        self.assertEqual(st["state"], "sleeping_soon")

        cancel = send_power_command(
            "127.0.0.1",
            self.agent.actual_tcp_port,
            target_id=self.agent.peer_id,
            action="cancel_power",
            secret=self.secret,
        )
        self.assertTrue(cancel["ok"])
        self.assertTrue(cancel["cancelled"])
        time.sleep(0.3)
        self.assertEqual(self.executed_actions, [])

    def test_agent_short_suspend_executes(self) -> None:
        resp = send_power_command(
            "127.0.0.1",
            self.agent.actual_tcp_port,
            target_id=self.agent.peer_id,
            action="suspend",
            secret=self.secret,
            delay_sec=0,
        )
        self.assertTrue(resp["ok"])
        time.sleep(0.4)
        self.assertEqual(self.executed_actions, ["suspend"])

    def test_local_api_endpoints_and_ui_show(self) -> None:
        code, health = self._get("/api/health")
        self.assertEqual(code, 200)
        self.assertTrue(health["ok"])
        self.assertEqual(health["sleep_delay_sec"], 15)

        code, peers_resp = self._get("/api/peers")
        self.assertEqual(code, 200)
        self.assertGreaterEqual(len(peers_resp["peers"]), 1)

        code, show_resp = self._post("/api/ui/show", {})
        self.assertEqual(code, 200)
        self.assertTrue(show_resp["ok"])
        self.assertTrue(self.ui_shown.is_set())

        code, sleep_resp = self._post(
            f"/api/peers/{self.agent.peer_id}/power",
            {"action": "suspend", "delay_sec": 5},
        )
        self.assertEqual(code, 200)
        self.assertEqual(sleep_resp["state"], "sleeping_soon")

        code, cancel_resp = self._post(
            f"/api/peers/{self.agent.peer_id}/power",
            {"action": "cancel_power"},
        )
        self.assertEqual(code, 200)
        self.assertTrue(cancel_resp["cancelled"])

        code, wake_resp = self._post(f"/api/peers/{self.agent.peer_id}/wake", {})
        self.assertEqual(code, 200)
        self.assertTrue(wake_resp["ok"])

        code, pin_resp = self._post(f"/api/peers/{self.agent.peer_id}/pin", {"pinned": True})
        self.assertEqual(code, 200)
        self.assertTrue(pin_resp["ok"])
        self.assertEqual(self.mon.get_peer(self.agent.peer_id)["device_group"], "pinned")

        code, unpin_resp = self._post(f"/api/peers/{self.agent.peer_id}/pin", {"pinned": False})
        self.assertEqual(code, 200)
        self.assertTrue(unpin_resp["ok"])
        self.assertEqual(self.mon.get_peer(self.agent.peer_id)["device_group"], "managed")

        # Removing self is refused (404); removing another peer succeeds (200)
        code, rem_self = self._post(f"/api/peers/{self.mon.self_id}/remove", {})
        self.assertEqual(code, 404)
        self.assertFalse(rem_self["ok"])
        other = self.mon.add_manual_peer("stale-box", "10.0.0.99", "aa:bb:cc:dd:ee:77")
        code, rem_resp = self._post(f"/api/peers/{other['id']}/remove", {})
        self.assertEqual(code, 200)
        self.assertTrue(rem_resp["ok"])
        self.assertIsNone(self.mon.get_peer(other["id"]))

    def test_logind_loop_attaches_glib_mainloop(self) -> None:
        try:
            import dbus  # noqa: F401
            from dbus.mainloop.glib import DBusGMainLoop  # noqa: F401
            from gi.repository import GLib  # noqa: F401
        except ImportError:
            self.skipTest("dbus/GLib bindings not installed")

        errors: list[Exception] = []
        agent = LanPulseAgent(
            secret_override=self.secret,
            udp_port=0,
            tcp_port=0,
            bind_ip="127.0.0.1",
            use_logind=True,
            dry_run_power=False,
        )

        def runner() -> None:
            try:
                agent._run_logind_loop()
            except Exception as exc:
                errors.append(exc)

        t = threading.Thread(target=runner, daemon=True)
        t.start()
        time.sleep(0.4)
        agent.stop()
        t.join(timeout=2.0)

        self.assertEqual(errors, [], f"logind loop raised: {errors}")

    def test_reload_secret_wakes_heartbeat_immediately(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            secret_path = Path(tmp) / "secret.key"
            secret_path.write_text("old-secret\n", encoding="utf-8")

            agent = LanPulseAgent(
                secret_file=str(secret_path),
                udp_port=47555,
                tcp_port=0,
                heartbeat_interval=30.0,
                bind_ip="127.0.0.1",
                use_logind=False,
                dry_run_power=True,
                broadcast_addrs=["127.0.0.1"],
            )
            calls: list[tuple[str, str, int, str]] = []
            initial_sent = threading.Event()
            reload_sent = threading.Event()

            def fake_broadcast(msg_type: str, state: str, repeats: int = 1, **_kwargs) -> None:
                calls.append((msg_type, state, repeats, agent.get_secret()))
                if len(calls) == 1:
                    initial_sent.set()
                elif len(calls) >= 2:
                    reload_sent.set()

            with mock.patch.object(agent, "broadcast_state", side_effect=fake_broadcast):
                hb_thread = threading.Thread(target=agent._heartbeat_loop, daemon=True)
                hb_thread.start()
                try:
                    self.assertTrue(initial_sent.wait(timeout=1.5))
                    secret_path.write_text("new-secret\n", encoding="utf-8")
                    reloaded = agent.reload_secret()
                    self.assertEqual(reloaded, "new-secret")
                    self.assertTrue(reload_sent.wait(timeout=1.5))
                finally:
                    agent.stop()
                    hb_thread.join(timeout=1.5)

            self.assertGreaterEqual(len(calls), 2)
            self.assertEqual(calls[0][3], "old-secret")
            self.assertEqual(calls[1][0], "HEARTBEAT")
            self.assertEqual(calls[1][2], 2)
            self.assertEqual(calls[1][3], "new-secret")


if __name__ == "__main__":
    unittest.main()
