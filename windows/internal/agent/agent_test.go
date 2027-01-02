package agent

import (
	"bufio"
	"encoding/json"
	"fmt"
	"net"
	"path/filepath"
	"sync"
	"testing"
	"time"

	"github.com/tekzel/LanPulse/windows/internal/config"
	"github.com/tekzel/LanPulse/windows/internal/netinfo"
	"github.com/tekzel/LanPulse/windows/internal/protocol"
	"github.com/tekzel/LanPulse/windows/internal/updates"
	"github.com/tekzel/LanPulse/windows/internal/version"
)

type fakeHostProvider struct {
	info netinfo.HostInfo
}

func (f *fakeHostProvider) GetLocalHostInfo(agentPort int) netinfo.HostInfo {
	out := f.info
	out.AgentPort = agentPort
	return out
}

func (f *fakeHostProvider) GetBroadcastAddresses() []string {
	return f.info.BroadcastAddrs
}

type fakePowerBackend struct {
	mu      sync.Mutex
	actions []string
	ch      chan string
}

func newFakePowerBackend() *fakePowerBackend {
	return &fakePowerBackend{ch: make(chan string, 10)}
}

func (f *fakePowerBackend) Execute(action string) error {
	f.mu.Lock()
	f.actions = append(f.actions, action)
	f.mu.Unlock()
	f.ch <- action
	return nil
}

func testHostProvider() *fakeHostProvider {
	return &fakeHostProvider{
		info: netinfo.HostInfo{
			ID:               "0123456789abcdef",
			Name:             "WIN-GAMING",
			IP:               "192.168.1.42",
			MAC:              "aa:bb:cc:dd:ee:ff",
			AllMACs:          []string{"aa:bb:cc:dd:ee:ff"},
			AllIPs:           []string{"192.168.1.42"},
			IsWired:          true,
			WoLEnabled:       true,
			OS:               "Windows 11 Pro (24H2)",
			UptimeSec:        3600,
			Services:         []string{"rdp", "smb"},
			BroadcastAddrs:   []string{"127.0.0.1"},
			UpdatesAvailable: 2,
			UpdatesSummary:   "2 pending updates (Windows Update) · Reboot required",
			RebootRequired:   true,
		},
	}
}

func sendTCPJSON(t *testing.T, port int, payload map[string]any) map[string]any {
	t.Helper()
	conn, err := net.DialTimeout("tcp", fmt.Sprintf("127.0.0.1:%d", port), 2*time.Second)
	if err != nil {
		t.Fatalf("dial TCP failed: %v", err)
	}
	defer conn.Close()
	_ = conn.SetDeadline(time.Now().Add(2 * time.Second))

	wire, err := protocol.MarshalWireJSON(payload)
	if err != nil {
		t.Fatalf("MarshalWireJSON: %v", err)
	}
	if _, err := conn.Write(append(wire, '\n')); err != nil {
		t.Fatalf("write failed: %v", err)
	}
	line, err := bufio.NewReader(conn).ReadString('\n')
	if err != nil {
		t.Fatalf("read failed: %v", err)
	}
	var resp map[string]any
	if err := json.Unmarshal([]byte(line), &resp); err != nil {
		t.Fatalf("unmarshal response: %v (raw=%q)", err, line)
	}
	return resp
}

func TestAgentPowerRPCStatusSuspendCancel(t *testing.T) {
	secret := "super-secret-cluster-key"
	pwr := newFakePowerBackend()
	updCache := updates.NewCache(func() updates.Status { return updates.Status{} }, func() bool { return false }, time.Hour)

	ag := New(Options{
		SecretOverride:    &secret,
		UDPPort:           0,
		TCPPort:           0,
		BindIP:            "127.0.0.1",
		HeartbeatInterval: time.Hour,
		HostProvider:      testHostProvider(),
		PowerBackend:      pwr,
		UpdatesCache:      updCache,
	})

	stateChanges := make(chan Snapshot, 8)
	ag.OnChange(func(s Snapshot) {
		stateChanges <- s
	})

	if err := ag.Start(); err != nil {
		t.Fatalf("Start failed: %v", err)
	}
	defer ag.Stop()

	// 1. status
	reqStatus, _ := protocol.SignMessage(map[string]any{"action": "status", "target_id": ag.PeerID()}, secret)
	resp := sendTCPJSON(t, ag.ActualTCPPort(), reqStatus)
	if resp["ok"] != true || resp["state"] != "awake" {
		t.Fatalf("unexpected status resp: %+v", resp)
	}

	// 2. suspend with 15s delay
	reqSusp, _ := protocol.SignMessage(map[string]any{
		"action":    "suspend",
		"target_id": ag.PeerID(),
		"delay_sec": 15,
		"requester": "Altair",
	}, secret)
	resp = sendTCPJSON(t, ag.ActualTCPPort(), reqSusp)
	if resp["ok"] != true || resp["state"] != "sleeping_soon" {
		t.Fatalf("unexpected suspend resp: %+v", resp)
	}

	select {
	case snap := <-stateChanges:
		if snap.State != "sleeping_soon" || snap.Requester != "Altair" || snap.CountdownUntil <= 0 {
			t.Fatalf("unexpected OnChange sleeping_soon snapshot: %+v", snap)
		}
	case <-time.After(time.Second):
		t.Fatal("timed out waiting for sleeping_soon OnChange")
	}

	// 3. cancel_power
	reqCancel, _ := protocol.SignMessage(map[string]any{"action": "cancel_power", "target_id": ag.PeerID()}, secret)
	resp = sendTCPJSON(t, ag.ActualTCPPort(), reqCancel)
	if resp["ok"] != true || resp["cancelled"] != true || resp["state"] != "awake" {
		t.Fatalf("unexpected cancel resp: %+v", resp)
	}

	select {
	case snap := <-stateChanges:
		if snap.State != "awake" {
			t.Fatalf("expected awake after cancel, got %+v", snap)
		}
	case <-time.After(time.Second):
		t.Fatal("timed out waiting for awake OnChange")
	}

	select {
	case act := <-pwr.ch:
		t.Fatalf("cancelled sleep must not execute power action, got %q", act)
	case <-time.After(100 * time.Millisecond):
	}
}

func TestAgentPowerRPCRejections(t *testing.T) {
	secret := "valid-secret"
	pwr := newFakePowerBackend()
	ag := New(Options{
		SecretOverride:    &secret,
		UDPPort:           0,
		TCPPort:           0,
		BindIP:            "127.0.0.1",
		HeartbeatInterval: time.Hour,
		HostProvider:      testHostProvider(),
		PowerBackend:      pwr,
	})

	// Invalid JSON
	if r := ag.HandlePowerRequest("{broken"); r["ok"] != false {
		t.Fatalf("expected invalid JSON rejection: %+v", r)
	}

	// Wrong signature
	badSig, _ := protocol.SignMessage(map[string]any{"action": "reboot"}, "wrong-secret")
	rawBadSig, _ := protocol.MarshalWireJSON(badSig)
	if r := ag.HandlePowerRequest(string(rawBadSig)); r["ok"] != false || r["error"] != "invalid signature" {
		t.Fatalf("expected invalid signature rejection: %+v", r)
	}

	// Expired timestamp (>30s)
	oldMsg, _ := protocol.SignMessage(map[string]any{"action": "reboot", "ts": time.Now().Unix() - 120}, secret)
	rawOld, _ := protocol.MarshalWireJSON(oldMsg)
	if r := ag.HandlePowerRequest(string(rawOld)); r["ok"] != false || r["error"] != "timestamp expired" {
		t.Fatalf("expected timestamp expired rejection: %+v", r)
	}

	// Replayed nonce
	okMsg, _ := protocol.SignMessage(map[string]any{"action": "status"}, secret)
	rawOk, _ := protocol.MarshalWireJSON(okMsg)
	if r := ag.HandlePowerRequest(string(rawOk)); r["ok"] != true {
		t.Fatalf("expected first request ok, got %+v", r)
	}
	if r := ag.HandlePowerRequest(string(rawOk)); r["ok"] != false || r["error"] != "replayed nonce" {
		t.Fatalf("expected replayed nonce rejection: %+v", r)
	}

	// target_id mismatch
	mismatch, _ := protocol.SignMessage(map[string]any{"action": "reboot", "target_id": "other-peer"}, secret)
	rawMis, _ := protocol.MarshalWireJSON(mismatch)
	if r := ag.HandlePowerRequest(string(rawMis)); r["ok"] != false || r["error"] != "target_id mismatch" {
		t.Fatalf("expected target_id mismatch: %+v", r)
	}

	// Unknown action
	unk, _ := protocol.SignMessage(map[string]any{"action": "self_destruct"}, secret)
	rawUnk, _ := protocol.MarshalWireJSON(unk)
	if r := ag.HandlePowerRequest(string(rawUnk)); r["ok"] != false {
		t.Fatalf("expected unknown action rejection: %+v", r)
	}

	// Empty secret configured on agent
	empty := ""
	agEmpty := New(Options{SecretOverride: &empty, HostProvider: testHostProvider(), PowerBackend: pwr})
	if r := agEmpty.HandlePowerRequest(string(rawOk)); r["ok"] != false {
		t.Fatalf("expected unconfigured secret rejection: %+v", r)
	}
}

func TestAgentPowerRPCImmediateActions(t *testing.T) {
	secret := "immediate-secret"
	for _, action := range []string{"suspend", "hibernate", "reboot", "poweroff"} {
		t.Run(action, func(t *testing.T) {
			pwr := newFakePowerBackend()
			ag := New(Options{
				SecretOverride:    &secret,
				UDPPort:           0,
				TCPPort:           0,
				BindIP:            "127.0.0.1",
				HeartbeatInterval: time.Hour,
				HostProvider:      testHostProvider(),
				PowerBackend:      pwr,
			})
			msg, _ := protocol.SignMessage(map[string]any{"action": action, "delay_sec": 0}, secret)
			raw, _ := protocol.MarshalWireJSON(msg)
			resp := ag.HandlePowerRequest(string(raw))
			if resp["ok"] != true {
				t.Fatalf("action %s rejected: %+v", action, resp)
			}
			select {
			case got := <-pwr.ch:
				if got != action {
					t.Fatalf("executed action = %q, want %q", got, action)
				}
			case <-time.After(time.Second):
				t.Fatalf("timed out waiting for %s execution", action)
			}
			lastAct, lastAt := ag.LastRequestedPowerAction()
			if lastAct != action || time.Since(lastAt) > 2*time.Second {
				t.Fatalf("LastRequestedPowerAction = (%q, %v), want %q", lastAct, lastAt, action)
			}
		})
	}
}

func TestAgentUDPHeartbeatAndDiscover(t *testing.T) {
	secret := "udp-test-secret"
	// Pick an ephemeral UDP port on 127.0.0.1 for listener test
	probeConn, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1), Port: 0})
	if err != nil {
		t.Fatalf("listen UDP: %v", err)
	}
	rxPort := probeConn.LocalAddr().(*net.UDPAddr).Port

	ag := New(Options{
		SecretOverride:    &secret,
		UDPPort:           rxPort,
		TCPPort:           0,
		BindIP:            "127.0.0.1",
		HeartbeatInterval: time.Hour,
		BroadcastAddrs:    []string{"127.0.0.1"},
		HostProvider:      testHostProvider(),
		PowerBackend:      newFakePowerBackend(),
	})

	// Directly broadcast a heartbeat to rxPort and verify every field + HMAC signature
	ag.BroadcastState("HEARTBEAT", "awake", 1, 0, nil)

	_ = probeConn.SetReadDeadline(time.Now().Add(2 * time.Second))
	buf := make([]byte, 8192)
	n, _, err := probeConn.ReadFromUDP(buf)
	_ = probeConn.Close()
	if err != nil {
		t.Fatalf("ReadFromUDP failed: %v", err)
	}

	parsed, err := protocol.DecodeJSONMap(buf[:n])
	if err != nil {
		t.Fatalf("DecodeJSONMap failed: %v", err)
	}
	if !protocol.VerifySignature(parsed, secret) {
		t.Fatalf("UDP heartbeat failed HMAC verification: %s", string(buf[:n]))
	}
	if parsed["type"] != "HEARTBEAT" || parsed["id"] != "0123456789abcdef" || parsed["state"] != "awake" {
		t.Fatalf("unexpected envelope fields: %+v", parsed)
	}
	if parsed["v"].(json.Number).String() != fmt.Sprintf("%d", version.ProtocolVersion) {
		t.Fatalf("unexpected protocol version: %v", parsed["v"])
	}
	if parsed["updates_summary"] != "2 pending updates (Windows Update) · Reboot required" {
		t.Fatalf("unexpected updates_summary: %v", parsed["updates_summary"])
	}
}

func TestAgentReloadSecret(t *testing.T) {
	dir := t.TempDir()
	secretFile := filepath.Join(dir, "secret.key")
	if err := config.WriteSecretFile(secretFile, "secret-one"); err != nil {
		t.Fatalf("WriteSecretFile: %v", err)
	}

	ag := New(Options{
		SecretFile:   secretFile,
		HostProvider: testHostProvider(),
		PowerBackend: newFakePowerBackend(),
	})

	msg1, _ := protocol.SignMessage(map[string]any{"action": "status"}, "secret-one")
	raw1, _ := protocol.MarshalWireJSON(msg1)
	if r := ag.HandlePowerRequest(string(raw1)); r["ok"] != true {
		t.Fatalf("expected secret-one ok, got %+v", r)
	}

	if err := config.WriteSecretFile(secretFile, "secret-two"); err != nil {
		t.Fatalf("WriteSecretFile 2: %v", err)
	}
	ag.ReloadSecret(false)

	msg1b, _ := protocol.SignMessage(map[string]any{"action": "status"}, "secret-one")
	raw1b, _ := protocol.MarshalWireJSON(msg1b)
	if r := ag.HandlePowerRequest(string(raw1b)); r["ok"] != false {
		t.Fatalf("expected old secret-one rejected after reload, got %+v", r)
	}

	msg2, _ := protocol.SignMessage(map[string]any{"action": "status"}, "secret-two")
	raw2, _ := protocol.MarshalWireJSON(msg2)
	if r := ag.HandlePowerRequest(string(raw2)); r["ok"] != true {
		t.Fatalf("expected new secret-two accepted after reload, got %+v", r)
	}
}

func TestAgentUpdatesCacheRefreshesOnHeartbeatTick(t *testing.T) {
	var probeCalls int
	var mu sync.Mutex
	updCache := updates.NewCache(func() updates.Status {
		mu.Lock()
		probeCalls++
		n := probeCalls
		mu.Unlock()
		return updates.Status{UpdatesAvailable: n}
	}, func() bool { return false }, 25*time.Millisecond)

	secret := "tick-secret"
	ag := New(Options{
		SecretOverride:    &secret,
		UDPPort:           47999,
		TCPPort:           0,
		BindIP:            "127.0.0.1",
		HeartbeatInterval: 40 * time.Millisecond,
		BroadcastAddrs:    []string{"127.0.0.1"},
		HostProvider:      testHostProvider(),
		PowerBackend:      newFakePowerBackend(),
		UpdatesCache:      updCache,
		DisableTCP:        true,
	})
	if err := ag.Start(); err != nil {
		t.Fatalf("Start: %v", err)
	}
	defer ag.Stop()

	time.Sleep(160 * time.Millisecond)
	mu.Lock()
	calls := probeCalls
	mu.Unlock()
	if calls < 2 {
		t.Fatalf("expected updatesCache to refresh on heartbeat ticks after TTL, got %d probe call(s)", calls)
	}
}

func TestAgentCancelPendingPowerStaleGeneration(t *testing.T) {
	secret := "gen-secret"
	pwr := newFakePowerBackend()
	ag := New(Options{
		SecretOverride: &secret,
		HostProvider:   testHostProvider(),
		PowerBackend:   pwr,
		DisableUDP:     true,
		DisableTCP:     true,
	})

	// Schedule delayed suspend, record current generation, cancel it, then simulate a late-firing timer callback
	ag.schedulePowerAction("suspend", 30, "Altair")
	ag.powerMu.Lock()
	staleGen := ag.pendingGen
	ag.powerMu.Unlock()

	ag.CancelPendingPower()
	ag.executeScheduledPower("suspend", staleGen)

	select {
	case act := <-pwr.ch:
		t.Fatalf("stale generation callback must NOT execute power action %q after cancel", act)
	case <-time.After(50 * time.Millisecond):
	}
}
