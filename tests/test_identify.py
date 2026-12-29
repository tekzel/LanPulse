"""Unit tests for non-root device identification, hidden peers, and pairing reload."""

import ipaddress
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TEST_SUBNET = ipaddress.IPv4Network("10.0.0.0/24")

from lanpulse.config import AppConfig, PeerStore
from lanpulse.identify import (
    IdentificationResult,
    classify_device,
    extract_http_title,
    is_randomized_mac,
    lookup_mac_vendor,
    parse_http_response,
    parse_netbios_response,
    probe_ports_and_banners,
)
from lanpulse.monitor import LanPulseMonitor


class TestIdentify(unittest.TestCase):
    def test_randomized_mac_detection(self) -> None:
        self.assertTrue(is_randomized_mac("ca:88:87:bc:45:2e"))
        self.assertTrue(is_randomized_mac("02:11:22:33:44:55"))
        self.assertFalse(is_randomized_mac("48:4d:7e:f3:a9:1e"))
        self.assertFalse(is_randomized_mac("24:5e:be:41:ad:9f"))

    def test_lookup_mac_vendor_oui_file_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            oui_file = Path(tmp) / "oui.txt"
            oui_file.write_text(
                "24-5E-BE   (hex)\t\tQNAP Systems, Inc.\n"
                "AA-BB-CC   (hex)\t\tTest Vendor Corp.\n",
                encoding="utf-8",
            )
            self.assertEqual(
                lookup_mac_vendor("aa:bb:cc:11:22:33", oui_paths=(str(oui_file),)),
                "Test Vendor Corp.",
            )
            self.assertEqual(
                lookup_mac_vendor("ca:88:87:bc:45:2e", oui_paths=(str(oui_file),)),
                "Private / Randomized MAC",
            )
            # Built-in fallback still works even when OUI file doesn't list it
            self.assertEqual(
                lookup_mac_vendor("b8:27:eb:00:00:01", oui_paths=(str(oui_file),)),
                "Raspberry Pi Foundation",
            )

    def test_extract_http_title(self) -> None:
        html = "<html><head>\n<TITLE>QNAP &amp; Home NAS</title></head><body></body></html>"
        self.assertEqual(extract_http_title(html), "QNAP & Home NAS")
        self.assertEqual(extract_http_title("<html><body>No title</body></html>"), "")
        self.assertEqual(extract_http_title("<title>403 Forbidden</title>"), "")
        self.assertEqual(extract_http_title("<title>404 Not Found</title>"), "")

    def test_parse_netbios_response(self) -> None:
        # Variant 1: qdcount=1 (compressed answer name pointer)
        header = struct.pack("!HHHHHH", 0x1337, 0x8400, 1, 1, 0, 0)
        qname = b"\x20" + b"CK" + (b"AA" * 15) + b"\x00"
        question = qname + struct.pack("!HH", 0x0021, 0x0001)
        answer_head = b"\xc0\x0c" + struct.pack("!HHIH", 0x0021, 0x0001, 0, 37)
        num_names = bytes([2])
        entry1 = b"OFFICE-NAS     " + bytes([0x20]) + struct.pack("!H", 0x0400)
        entry2 = b"WORKGROUP      " + bytes([0x00]) + struct.pack("!H", 0x8400)
        pkt = header + question + answer_head + num_names + entry1 + entry2
        host, wg = parse_netbios_response(pkt)
        self.assertEqual(host, "OFFICE-NAS")
        self.assertEqual(wg, "WORKGROUP")

        # Variant 2: qdcount=0 (matches real Samba / QNAP NBSTAT responses)
        header0 = struct.pack("!HHHHHH", 0x1337, 0x8400, 0, 1, 0, 0)
        ans0 = qname + struct.pack("!HHIH", 0x0021, 0x0001, 0, 37) + num_names
        entry_nas = b"SUNRISE        " + bytes([0x00]) + struct.pack("!H", 0x0400)
        pkt0 = header0 + ans0 + entry_nas + entry2
        host0, wg0 = parse_netbios_response(pkt0)
        self.assertEqual(host0, "SUNRISE")
        self.assertEqual(wg0, "WORKGROUP")

    def test_classify_device_profiles(self) -> None:
        t, n = classify_device(ip="10.0.0.1", is_gateway=True)
        self.assertEqual(t, "Router / Gateway")
        self.assertIn("Router", n)

        t, n = classify_device(
            ip="10.0.0.101",
            vendor="QNAP Systems, Inc.",
            open_ports=[80, 443, 445, 8080],
            http_title="HomeNAS QTS",
        )
        self.assertEqual(t, "NAS / Storage")
        self.assertEqual(n, "HomeNAS QTS")

        t, n = classify_device(
            ip="10.0.0.106",
            vendor="Private / Randomized MAC",
            randomized_mac=True,
        )
        self.assertEqual(t, "Phone / Tablet")

        t, _ = classify_device(ip="10.0.0.55", open_ports=[631, 9100])
        self.assertEqual(t, "Printer")

        t, _ = classify_device(
            ip="10.0.0.88",
            open_ports=[445, 3389],
            netbios_name="GAMING-PC",
        )
        self.assertEqual(t, "Windows PC")

    def test_monitor_identify_and_hide_and_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = PeerStore(Path(tmp) / "peers.json")
            cfg = AppConfig(role="server", cluster_secret="old-key", show_self_in_list=False)
            mon = LanPulseMonitor(
                cfg,
                store=store,
                start_network=False,
                local_subnets_fn=lambda: [_TEST_SUBNET],
                sweep_subnets_fn=lambda: [_TEST_SUBNET],
            )
            peer = mon.add_manual_peer("10.0.0.101", "10.0.0.101", "24:5e:be:41:ad:9f")
            pid = peer["id"]

            def fake_identify(ip, mac="", gateway_ip=None):
                return IdentificationResult(
                    ip=ip,
                    mac=mac,
                    vendor="QNAP Systems, Inc.",
                    device_type="NAS / Storage",
                    suggested_name="HomeNAS",
                    open_ports=[22, 80, 445],
                    http_title="QNAP QTS",
                    web_url="http://10.0.0.101",
                    identified_at=1234.0,
                )

            res = mon.identify_peer(pid, identify_fn=fake_identify)
            self.assertTrue(res["ok"])
            updated = mon.get_peer(pid)
            self.assertEqual(updated["name"], "HomeNAS")
            self.assertEqual(updated["device_type"], "NAS / Storage")
            self.assertEqual(updated["vendor"], "QNAP Systems, Inc.")
            self.assertIn("web", updated["services"])
            self.assertIn("ssh", updated["services"])

            # Hide peer excludes it from default list_peers() and counts in summary['hidden']
            self.assertTrue(mon.set_peer_hidden(pid, True))
            self.assertEqual(len(mon.list_peers()), 0)
            self.assertEqual(len(mon.list_peers(include_hidden=True)), 1)
            self.assertEqual(mon.get_summary()["hidden"], 1)

            # Changing secret resets non-self paired flag
            cfg2 = AppConfig(role="server", cluster_secret="new-key", show_self_in_list=False)
            mon.reload_config(cfg2)
            self.assertEqual(mon.effective_secret(), "new-key")

    def test_wired_wireless_deduplication_and_service_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = PeerStore(Path(tmp) / "peers.json")
            cfg = AppConfig(role="server", cluster_secret="secret-k", show_self_in_list=False)
            mon = LanPulseMonitor(
                cfg,
                store=store,
                start_network=False,
                arp_fn=lambda: [
                    {"ip": "10.0.0.137", "mac": "40:d1:33:0b:81:4b", "state": "REACHABLE"},
                    {"ip": "10.0.0.106", "mac": "ca:88:87:bc:45:2e", "state": "REACHABLE"},
                ],
                local_subnets_fn=lambda: [_TEST_SUBNET],
                sweep_subnets_fn=lambda: [_TEST_SUBNET],
            )
            # Pre-existing unmanaged wireless ARP entry for Ruby
            mon.add_manual_peer("10.0.0.137", "10.0.0.137", "40:d1:33:0b:81:4b")
            self.assertEqual(len(mon.list_peers()), 1)

            # Ruby sends wired HEARTBEAT advertising both wired & wireless MACs
            from lanpulse.protocol import sign_message

            hb = sign_message(
                {
                    "type": "HEARTBEAT",
                    "id": "ruby-id",
                    "name": "ruby",
                    "ip": "10.0.0.193",
                    "mac": "48:4d:7e:f3:a9:1e",
                    "all_macs": ["48:4d:7e:f3:a9:1e", "40:d1:33:0b:81:4b"],
                    "all_ips": ["10.0.0.193", "10.0.0.137"],
                    "services": ["ssh", "sftp", "smb", "rdp"],
                    "state": "awake",
                },
                "secret-k",
            )
            mon.handle_packet(hb)

            peers = mon.list_peers()
            self.assertEqual(len(peers), 1)
            ruby = peers[0]
            self.assertEqual(ruby["id"], "ruby-id")
            self.assertEqual(ruby["ip"], "10.0.0.193")
            self.assertEqual(ruby["mac"], "48:4d:7e:f3:a9:1e")
            self.assertIn("40:d1:33:0b:81:4b", ruby["alt_macs"])

            # Subsequent ARP discovery must NOT re-import Ruby's wireless entry
            mon.trigger_discovery(sweep_subnet=False)
            ids = [p["id"] for p in mon.list_peers()]
            self.assertIn("ruby-id", ids)
            self.assertNotIn("arp-40d1330b814b", ids)

            # Identifying a phone with no open ports yields empty services
            phone = mon.get_peer("arp-ca8887bc452e")
            self.assertIsNotNone(phone)
            mon.identify_peer(
                phone["id"],
                identify_fn=lambda ip, mac="", gateway_ip=None: IdentificationResult(
                    ip=ip,
                    mac=mac,
                    vendor="Private / Randomized MAC",
                    randomized_mac=True,
                    device_type="Phone / Tablet",
                    suggested_name="Phone / Tablet",
                    open_ports=[],
                    identified_at=2000.0,
                ),
            )
            self.assertEqual(mon.get_peer(phone["id"])["services"], [])

    def test_sweep_imports_stale_or_missing_arp_responding_host(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = PeerStore(Path(tmp) / "peers.json")
            cfg = AppConfig(role="server", show_self_in_list=False)
            mon = LanPulseMonitor(
                cfg,
                store=store,
                start_network=False,
                ping_fn=lambda ip: ip in ("10.0.0.101", "10.0.0.120"),
                arp_fn=lambda: [
                    # Stale ARP entry for NAS that DID respond to ping
                    {"ip": "10.0.0.101", "mac": "24:5e:be:41:ad:9f", "state": "STALE"},
                    # Stale ARP entry that did NOT respond to ping must be ignored
                    {"ip": "10.0.0.199", "mac": "aa:bb:cc:11:22:33", "state": "STALE"},
                ],
                local_subnets_fn=lambda: [_TEST_SUBNET],
                sweep_subnets_fn=lambda: [_TEST_SUBNET],
            )
            res = mon.trigger_discovery(sweep_subnet=True)
            self.assertTrue(res["ok"])
            self.assertGreaterEqual(res["responded_count"], 2)

            nas = mon.get_peer("arp-245ebe41ad9f")
            self.assertIsNotNone(nas)
            self.assertEqual(nas["state"], "awake")
            self.assertEqual(nas["ip"], "10.0.0.101")

            # Unresponsive STALE ARP entry must NOT be imported
            self.assertIsNone(mon.get_peer("arp-aabbcc112233"))

            # Ping-responding host missing from ARP still gets imported as awake
            fallback = mon.get_peer("ip-10-0-0-120")
            self.assertIsNotNone(fallback)
            self.assertEqual(fallback["state"], "awake")

    def test_parse_http_response_filters_403_404_401_and_accepts_200_302(self) -> None:
        r403 = parse_http_response(
            "HTTP/1.1 403 Forbidden\r\nServer: Apache\r\n\r\n<html><title>403 Forbidden</title></html>"
        )
        self.assertEqual(r403["status"], 403)
        self.assertFalse(r403["is_valid_web"])
        self.assertEqual(r403["http_title"], "")

        r404 = parse_http_response("HTTP/1.1 404 Not Found\r\n\r\n")
        self.assertFalse(r404["is_valid_web"])

        r401 = parse_http_response("HTTP/1.1 401 Unauthorized\r\n\r\n<title>401 Unauthorized</title>")
        self.assertFalse(r401["is_valid_web"])

        r200_err_title = parse_http_response("HTTP/1.1 200 OK\r\n\r\n<html><title>Access Denied</title></html>")
        self.assertFalse(r200_err_title["is_valid_web"])

        r200_empty = parse_http_response("HTTP/1.1 200 OK\r\n\r\n   ")
        self.assertFalse(r200_empty["is_valid_web"])

        r200_ok = parse_http_response(
            "HTTP/1.1 200 OK\r\nServer: nginx\r\n\r\n<html><title>Home NAS</title></html>"
        )
        self.assertTrue(r200_ok["is_valid_web"])
        self.assertEqual(r200_ok["http_title"], "Home NAS")
        self.assertEqual(r200_ok["http_server"], "nginx")

        r302 = parse_http_response("HTTP/1.1 302 Found\r\nLocation: /login\r\n\r\n")
        self.assertTrue(r302["is_valid_web"])
        self.assertEqual(r302["location"], "/login")

    def test_probe_ports_skips_403_port80_and_picks_8080_or_suppresses_when_all_404(self) -> None:
        def fake_nas(ip, port, timeout):
            if port == 80:
                return port, True, {"http_server": "Apache"}
            if port == 8080:
                return port, True, {"web_valid": "1"}
            if port == 443:
                return port, True, {"web_valid": "1"}
            if port == 5000:
                return port, True, {}
            return port, False, {}

        with mock.patch("lanpulse.identify._probe_single_port", side_effect=fake_nas):
            info = probe_ports_and_banners("10.0.0.101")
            self.assertEqual(info["web_url"], "http://10.0.0.101:8080")
            self.assertEqual(info["open_ports"], [80, 443, 5000, 8080])

        def fake_cast(ip, port, timeout):
            if port in (8008, 8443):
                return port, True, {}
            return port, False, {}

        with mock.patch("lanpulse.identify._probe_single_port", side_effect=fake_cast):
            info = probe_ports_and_banners("10.0.0.116")
            self.assertEqual(info["web_url"], "")
            self.assertEqual(info["open_ports"], [8008, 8443])

    def test_probe_ports_retries_core_ports_sequentially_after_empty_pass(self) -> None:
        calls: list[tuple[int, float]] = []

        def fake_flaky(ip, port, timeout):
            calls.append((port, timeout))
            # First pass (initial timeout 0.8) fails every port; sequential retry succeeds
            if timeout < 1.0:
                return port, False, {}
            if port in (22, 445):
                return port, True, {}
            if port == 8080:
                return port, True, {"web_valid": "1"}
            return port, False, {}

        with mock.patch("lanpulse.identify._probe_single_port", side_effect=fake_flaky):
            info = probe_ports_and_banners("10.0.0.101", timeout=0.8)
            self.assertEqual(info["open_ports"], [22, 445, 8080])
            self.assertEqual(info["web_url"], "http://10.0.0.101:8080")
            self.assertTrue(any(t >= 1.2 for _, t in calls))

    def test_background_identify_preserves_services_on_transient_empty_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = PeerStore(Path(tmp) / "peers.json")
            cfg = AppConfig(role="server", show_self_in_list=False)
            mon = LanPulseMonitor(
                cfg,
                store=store,
                start_network=False,
                local_subnets_fn=lambda: [_TEST_SUBNET],
                sweep_subnets_fn=lambda: [_TEST_SUBNET],
            )
            peer = mon.add_manual_peer("SUNRISE", "10.0.0.101", "24:5e:be:41:ad:9f")
            pid = peer["id"]

            good_res = IdentificationResult(
                ip="10.0.0.101",
                mac="24:5e:be:41:ad:9f",
                vendor="QNAP Systems, Inc.",
                device_type="NAS / Storage",
                suggested_name="SUNRISE",
                open_ports=[22, 445, 8080],
                web_url="http://10.0.0.101:8080",
                identified_at=100.0,
            )
            mon.identify_peer(pid, identify_fn=lambda *a, **kw: good_res)
            self.assertEqual(mon.get_peer(pid)["services"], ["sftp", "smb", "ssh", "web"])
            mon._session_identified.clear()

            empty_res = IdentificationResult(
                ip="10.0.0.101",
                mac="24:5e:be:41:ad:9f",
                vendor="QNAP Systems, Inc.",
                device_type="NAS / Storage",
                suggested_name="SUNRISE",
                open_ports=[],
                web_url="",
                identified_at=200.0,
            )
            mon.identify_peer(
                pid, identify_fn=lambda *a, **kw: empty_res, preserve_existing_on_empty=True
            )
            after_bg = mon.get_peer(pid)
            self.assertEqual(after_bg["open_ports"], [22, 445, 8080])
            self.assertEqual(after_bg["services"], ["sftp", "smb", "ssh", "web"])
            self.assertEqual(after_bg["web_url"], "http://10.0.0.101:8080")
            self.assertNotIn(pid, mon._session_identified)

            # Explicit non-preserving identify updates normally
            mon.identify_peer(
                pid, identify_fn=lambda *a, **kw: empty_res, preserve_existing_on_empty=False
            )
            after_explicit = mon.get_peer(pid)
            self.assertEqual(after_explicit["open_ports"], [])
            self.assertEqual(after_explicit["services"], [])
            self.assertEqual(after_explicit["web_url"], "")


if __name__ == "__main__":
    unittest.main()
