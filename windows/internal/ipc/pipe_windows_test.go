//go:build windows

package ipc

import (
	"context"
	"fmt"
	"os"
	"testing"
	"time"

	"github.com/tekzel/LanPulse/windows/internal/agent"
	"github.com/tekzel/LanPulse/windows/internal/power"
	"github.com/tekzel/LanPulse/windows/internal/protocol"
	"github.com/tekzel/LanPulse/windows/internal/updates"
)

func TestWindowsNamedPipeRoundTripAndShutdown(t *testing.T) {
	pipeName := fmt.Sprintf(`\\.\pipe\LanPulseClientTest-%d-%d`, os.Getpid(), time.Now().UnixNano())
	secret := "win-pipe-secret"
	ag := agent.New(agent.Options{
		SecretOverride: &secret,
		HostProvider:   stubHost{},
		PowerBackend:   &power.DryRunBackend{},
		UpdatesCache:   updates.NewCache(func() updates.Status { return updates.Status{} }, func() bool { return false }, time.Hour),
		DisableUDP:     true,
		DisableTCP:     true,
	})

	srv := NewServerWithName(ag, pipeName)
	if err := srv.Start(); err != nil {
		t.Fatalf("Named Pipe server Start failed: %v", err)
	}
	defer srv.Stop()

	client := NewClient(pipeName)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	snaps := make(chan agent.Snapshot, 8)
	go func() {
		_ = client.Subscribe(ctx, func(s agent.Snapshot) {
			snaps <- s
		}, nil)
	}()

	select {
	case s := <-snaps:
		if s.State != "awake" || s.Name != "WIN-IPC" {
			t.Fatalf("unexpected initial Named Pipe snapshot: %+v", s)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("timed out waiting for initial Named Pipe snapshot")
	}

	// Trigger sleeping_soon and confirm push arrives over real Windows Named Pipe
	suspReq, _ := protocol.SignMessage(map[string]any{
		"action":    "suspend",
		"delay_sec": 20,
		"requester": "Altair",
	}, secret)
	rawSusp, _ := protocol.MarshalWireJSON(suspReq)
	ag.HandlePowerRequest(string(rawSusp))

	select {
	case s := <-snaps:
		if s.State != "sleeping_soon" || s.Requester != "Altair" {
			t.Fatalf("unexpected sleeping_soon Named Pipe push: %+v", s)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("timed out waiting for sleeping_soon push")
	}

	// Cancel via SendCommand over a second concurrent Named Pipe connection
	resp, err := client.SendCommand("cancel_sleep")
	if err != nil || !resp.OK {
		t.Fatalf("SendCommand(cancel_sleep) failed: resp=%+v err=%v", resp, err)
	}

	select {
	case s := <-snaps:
		if s.State != "awake" {
			t.Fatalf("expected awake push after cancel_sleep, got %+v", s)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("timed out waiting for awake push")
	}
}
