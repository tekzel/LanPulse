package ipc

import (
	"bufio"
	"encoding/json"
	"net"
	"testing"
	"time"

	"github.com/tekzel/LanPulse/windows/internal/agent"
	"github.com/tekzel/LanPulse/windows/internal/netinfo"
	"github.com/tekzel/LanPulse/windows/internal/power"
	"github.com/tekzel/LanPulse/windows/internal/protocol"
	"github.com/tekzel/LanPulse/windows/internal/updates"
)

type stubHost struct{}

func (stubHost) GetLocalHostInfo(port int) netinfo.HostInfo {
	return netinfo.HostInfo{
		ID:         "1122334455667788",
		Name:       "WIN-IPC",
		IP:         "192.168.1.50",
		MAC:        "11:22:33:44:55:66",
		OS:         "Windows 11 Pro",
		WoLEnabled: true,
		Services:   []string{"rdp"},
		AgentPort:  port,
	}
}
func (stubHost) GetBroadcastAddresses() []string { return []string{"127.0.0.1"} }

func TestIPCHubSubscribeCancelAndFanOut(t *testing.T) {
	secret := "ipc-secret"
	ag := agent.New(agent.Options{
		SecretOverride:    &secret,
		HostProvider:      stubHost{},
		PowerBackend:      &power.DryRunBackend{},
		UpdatesCache:      updates.NewCache(func() updates.Status { return updates.Status{} }, func() bool { return false }, time.Hour),
		DisableUDP:        true,
		DisableTCP:        true,
	})

	hub := NewHub(ag)
	defer hub.Close()

	// Connect two concurrent subscribers (simulating multi-user / RDP sessions)
	s1, c1 := net.Pipe()
	s2, c2 := net.Pipe()
	defer c1.Close()
	defer c2.Close()

	go hub.HandleConn(s1)
	go hub.HandleConn(s2)

	r1 := bufio.NewReader(c1)
	r2 := bufio.NewReader(c2)

	writeReq := func(c net.Conn, cmd string) {
		b, _ := json.Marshal(Request{Cmd: cmd})
		_, _ = c.Write(append(b, '\n'))
	}
	readResp := func(r *bufio.Reader) Response {
		t.Helper()
		line, err := r.ReadString('\n')
		if err != nil {
			t.Fatalf("read IPC response failed: %v", err)
		}
		var resp Response
		if err := json.Unmarshal([]byte(line), &resp); err != nil {
			t.Fatalf("unmarshal IPC response failed: %v (raw=%q)", err, line)
		}
		return resp
	}

	writeReq(c1, "subscribe")
	writeReq(c2, "subscribe")

	snap1 := readResp(r1)
	snap2 := readResp(r2)
	if snap1.Type != "snapshot" || snap1.Snapshot == nil || snap1.Snapshot.State != "awake" {
		t.Fatalf("unexpected initial snapshot 1: %+v", snap1)
	}
	if snap2.Type != "snapshot" || snap2.Snapshot == nil || snap2.Snapshot.Name != "WIN-IPC" {
		t.Fatalf("unexpected initial snapshot 2: %+v", snap2)
	}

	// Trigger sleeping_soon on agent -> both subscribers receive immediate push
	suspReq, _ := protocol.SignMessage(map[string]any{
		"action":    "suspend",
		"delay_sec": 20,
		"requester": "Altair",
	}, secret)
	rawSusp, _ := protocol.MarshalWireJSON(suspReq)
	ag.HandlePowerRequest(string(rawSusp))

	push1 := readResp(r1)
	push2 := readResp(r2)
	if push1.Type != "snapshot" || push1.Snapshot.State != "sleeping_soon" || push1.Snapshot.Requester != "Altair" {
		t.Fatalf("client 1 did not receive sleeping_soon push: %+v", push1)
	}
	if push2.Type != "snapshot" || push2.Snapshot.State != "sleeping_soon" {
		t.Fatalf("client 2 did not receive sleeping_soon push: %+v", push2)
	}

	// Client 1 sends cancel_sleep over IPC -> agent cancels without UAC and pushes awake
	writeReq(c1, "cancel_sleep")
	gotCancelAck := false
	gotAwake := false
	for i := 0; i < 2; i++ {
		msg := readResp(r1)
		if msg.Type == "ack" && msg.OK {
			gotCancelAck = true
		}
		if msg.Type == "snapshot" && msg.Snapshot != nil && msg.Snapshot.State == "awake" {
			gotAwake = true
		}
	}
	if !gotCancelAck || !gotAwake {
		t.Fatalf("expected cancel ack and awake push, got ack=%v awake=%v", gotCancelAck, gotAwake)
	}

	// Unknown command returns error response
	writeReq(c2, "bogus_cmd")
	for {
		msg := readResp(r2)
		if msg.Type == "snapshot" {
			continue // skip awake broadcast from cancel
		}
		if msg.Type != "error" || msg.OK {
			t.Fatalf("expected error response for unknown cmd, got %+v", msg)
		}
		break
	}
}
