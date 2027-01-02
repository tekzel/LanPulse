#!/usr/bin/env python3
"""Cross-language Go <-> Python interoperability test for LanPulse v1 wire protocol."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WIN_DIR = REPO_ROOT / "windows"
sys.path.insert(0, str(REPO_ROOT))

from lanpulse.config import AppConfig, PeerStore, derive_secret_from_password
from lanpulse.monitor import LanPulseMonitor
from lanpulse.protocol import canonical_json, send_power_command, sign_message, verify_signature

GO_HELPER_SRC = r"""package main

import (
	"encoding/json"
	"fmt"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/tekzel/LanPulse/windows/internal/agent"
	"github.com/tekzel/LanPulse/windows/internal/netinfo"
	"github.com/tekzel/LanPulse/windows/internal/power"
	"github.com/tekzel/LanPulse/windows/internal/protocol"
	"github.com/tekzel/LanPulse/windows/internal/updates"
)

type staticHost struct {
	info netinfo.HostInfo
}

func (s *staticHost) GetLocalHostInfo(port int) netinfo.HostInfo {
	out := s.info
	out.AgentPort = port
	return out
}

func (s *staticHost) GetBroadcastAddresses() []string {
	return s.info.BroadcastAddrs
}

func main() {
	if len(os.Args) < 2 {
		os.Exit(2)
	}
	switch os.Args[1] {
	case "derive":
		pw := os.Args[2]
		key, err := protocol.DeriveSecretFromPassword(pw)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		fmt.Print(key)
	case "canon-sign":
		secret := os.Args[2]
		payload := map[string]any{
			"v":                 1,
			"type":              "STATE_CHANGE",
			"id":                "win123456789abcd",
			"name":              "WIN-TEST",
			"ip":                "192.168.1.99",
			"mac":               "aa:bb:cc:dd:ee:ff",
			"all_macs":          []string{"aa:bb:cc:dd:ee:ff"},
			"all_ips":           []string{"192.168.1.99"},
			"wol_enabled":       true,
			"os":                "Windows 11 Pro (24H2)",
			"uptime_sec":        4200,
			"services":          []string{"rdp", "smb"},
			"state":             "sleeping_soon",
			"agent_port":        47557,
			"updates_available": 3,
			"updates_summary":   "3 pending updates (Windows Update) · Reboot required",
			"reboot_required":   true,
			"html_probe":        "a<b>c&d",
			"countdown_until":   protocol.Float(1735800123),
			"requester":         "Altair",
			"ts":                int64(1735800000),
			"nonce":             "0123456789abcdef",
		}
		canon, err := protocol.CanonicalJSON(payload)
		if err != nil {
			panic(err)
		}
		signed, err := protocol.SignMessage(payload, secret)
		if err != nil {
			panic(err)
		}
		wire, err := protocol.MarshalWireJSON(signed)
		if err != nil {
			panic(err)
		}
		out := map[string]string{
			"canonical": string(canon),
			"wire":      string(wire),
			"sig":       signed["sig"].(string),
		}
		_ = json.NewEncoder(os.Stdout).Encode(out)
	case "serve":
		secret := os.Args[2]
		udpPort := 0
		fmt.Sscanf(os.Args[3], "%d", &udpPort)
		host := &staticHost{
			info: netinfo.HostInfo{
				ID:               "win123456789abcd",
				Name:             "WIN-TEST",
				IP:               "127.0.0.1",
				MAC:              "aa:bb:cc:dd:ee:ff",
				AllMACs:          []string{"aa:bb:cc:dd:ee:ff"},
				AllIPs:           []string{"127.0.0.1"},
				IsWired:          true,
				WoLEnabled:       true,
				OS:               "Windows 11 Pro (24H2)",
				UptimeSec:        900,
				Services:         []string{"rdp", "smb"},
				BroadcastAddrs:   []string{"127.0.0.1"},
				UpdatesAvailable: 2,
				UpdatesSummary:   "2 pending updates (Windows Update) · Reboot required",
				RebootRequired:   true,
			},
		}
		updCache := updates.NewCache(func() updates.Status {
			return updates.Status{
				UpdatesAvailable: 2,
				UpdatesSummary:   "2 pending updates (Windows Update) · Reboot required",
				RebootRequired:   true,
			}
		}, func() bool { return true }, time.Hour)
		ag := agent.New(agent.Options{
			SecretOverride:    &secret,
			UDPPort:           udpPort,
			TCPPort:           0,
			BindIP:            "127.0.0.1",
			HeartbeatInterval: time.Hour,
			BroadcastAddrs:    []string{"127.0.0.1"},
			HostProvider:      host,
			PowerBackend:      &power.DryRunBackend{},
			UpdatesCache:      updCache,
			DisableUDP:        true,
		})
		if err := ag.Start(); err != nil {
			panic(err)
		}
		defer ag.Stop()
		// Emit initial HEARTBEAT to Python's UDP listener port
		ag.BroadcastState("HEARTBEAT", "awake", 1, 0, nil)
		fmt.Printf("READY %d %s\n", ag.ActualTCPPort(), ag.PeerID())
		sigCh := make(chan os.Signal, 1)
		signal.Notify(sigCh, syscall.SIGINT, syscall.SIGTERM)
		<-sigCh
	}
}
"""


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="lanpulse-interop-") as tmp:
        helper_dir = WIN_DIR / ".interop_tmp"
        helper_dir.mkdir(exist_ok=True)
        helper_go = helper_dir / "main.go"
        helper_bin = Path(tmp) / "interop-helper"
        try:
            helper_go.write_text(GO_HELPER_SRC, encoding="utf-8")
            subprocess.run(
                ["go", "build", "-o", str(helper_bin), "./.interop_tmp"],
                cwd=str(WIN_DIR),
                check=True,
            )
        finally:
            if helper_go.exists():
                helper_go.unlink()
            try:
                helper_dir.rmdir()
            except OSError:
                pass

        # 1. PBKDF2 parity
        for pw in ("LanPulse-Test-Password!", "  padded password \n", "pässwörd-⚡-日本語", "x" * 128):
            py_key = derive_secret_from_password(pw)
            go_key = subprocess.check_output([str(helper_bin), "derive", pw], text=True)
            assert go_key == py_key, f"PBKDF2 mismatch for {pw!r}: go={go_key!r} py={py_key!r}"
        print("[PASS] PBKDF2-HMAC-SHA256 parity across ASCII, whitespace, Unicode, and long passwords")

        # 2. CanonicalJSON + HMAC-SHA256 parity (non-ASCII ·, <>&, float countdown_until)
        secret = derive_secret_from_password("Shared-Home-LAN-Key")
        res = json.loads(subprocess.check_output([str(helper_bin), "canon-sign", secret], text=True))
        go_wire = json.loads(res["wire"])
        py_canon = canonical_json(go_wire).decode("utf-8")
        assert res["canonical"] == py_canon, (
            f"CanonicalJSON mismatch:\nGO: {res['canonical']}\nPY: {py_canon}"
        )
        assert verify_signature(go_wire, secret), "Python failed to verify Go HMAC signature!"
        py_signed = sign_message(
            {k: v for k, v in go_wire.items() if k != "sig"},
            secret,
        )
        assert py_signed["sig"] == res["sig"], f"HMAC digest mismatch: go={res['sig']} py={py_signed['sig']}"
        print("[PASS] CanonicalJSON & HMAC-SHA256 byte-for-byte parity (non-ASCII, HTML chars, floats)")

        # 3. Live Go Agent <-> Python send_power_command & LanPulseMonitor.handle_packet
        udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp_sock.bind(("127.0.0.1", 0))
        udp_port = udp_sock.getsockname()[1]
        udp_sock.settimeout(3.0)

        proc = subprocess.Popen(
            [str(helper_bin), "serve", secret, str(udp_port)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            ready = proc.stdout.readline().strip()
            assert ready.startswith("READY "), f"Unexpected helper output: {ready!r}"
            _, tcp_port_str, peer_id = ready.split()
            tcp_port = int(tcp_port_str)

            # Receive Go HEARTBEAT and feed into real Linux LanPulseMonitor
            pkt, _ = udp_sock.recvfrom(8192)
            hb = json.loads(pkt.decode("utf-8"))
            assert verify_signature(hb, secret), "Linux verify_signature failed on Go HEARTBEAT"

            cfg = AppConfig(cluster_secret=secret)
            store = PeerStore(path=Path(tmp) / "peers.json")
            monitor = LanPulseMonitor(cfg, store=store, start_network=False)
            assert monitor.handle_packet(hb, source_ip="127.0.0.1"), "Monitor rejected Go HEARTBEAT"
            peer = monitor.get_peer(peer_id)
            assert peer is not None, "Monitor did not register Windows peer"
            assert peer["managed"] is True and peer["paired"] is True, f"Peer not paired: {peer}"
            assert peer["state"] == "awake"
            assert peer["os_name"] == "Windows 11 Pro (24H2)"
            assert peer["updates_available"] == 2 and peer["reboot_required"] is True
            assert peer["services"] == ["rdp", "smb"]

            # Python -> Go TCP RPC: status
            r_status = send_power_command("127.0.0.1", tcp_port, peer_id, "status", secret)
            assert r_status.get("ok") is True and r_status.get("state") == "awake", r_status

            # Python -> Go TCP RPC: suspend (20s delay) -> Go broadcasts sleeping_soon -> Monitor ingests
            r_susp = send_power_command(
                "127.0.0.1", tcp_port, peer_id, "suspend", secret, delay_sec=20, requester="Altair"
            )
            assert r_susp.get("ok") is True and r_susp.get("state") == "sleeping_soon", r_susp

            pkt2, _ = udp_sock.recvfrom(8192)
            sc = json.loads(pkt2.decode("utf-8"))
            assert verify_signature(sc, secret), "Linux failed verifying Go STATE_CHANGE sleeping_soon"
            assert monitor.handle_packet(sc, source_ip="127.0.0.1")
            peer = monitor.get_peer(peer_id)
            assert peer["state"] == "sleeping_soon" and peer["requester"] == "Altair", peer

            # Python -> Go TCP RPC: cancel_power
            r_cancel = send_power_command("127.0.0.1", tcp_port, peer_id, "cancel_power", secret)
            assert r_cancel.get("ok") is True and r_cancel.get("cancelled") is True, r_cancel

            # Python -> Go TCP RPC: wrong secret rejected
            r_bad = send_power_command("127.0.0.1", tcp_port, peer_id, "reboot", "wrong-secret")
            assert r_bad.get("ok") is False, r_bad

            # Python -> Go TCP RPC: reboot (dry-run)
            r_reboot = send_power_command("127.0.0.1", tcp_port, peer_id, "reboot", secret)
            assert r_reboot.get("ok") is True, r_reboot

            print("[PASS] Live Go Agent <-> Python send_power_command & LanPulseMonitor interop")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
            udp_sock.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
