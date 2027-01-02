package ipc

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"strings"
	"sync"

	"github.com/tekzel/LanPulse/windows/internal/agent"
)

const PipeName = `\\.\pipe\LanPulseClient`

// Request is a JSON-line message sent from the tray/CLI to the LanPulseAgent service.
type Request struct {
	Cmd string `json:"cmd"`
}

// Response is a JSON-line message sent from the LanPulseAgent service to IPC clients.
type Response struct {
	Type     string          `json:"type"`
	OK       bool            `json:"ok"`
	Error    string          `json:"error,omitempty"`
	Snapshot *agent.Snapshot `json:"snapshot,omitempty"`
}

type subscriber struct {
	conn   io.ReadWriteCloser
	sendCh chan Response
	done   chan struct{}
	once   sync.Once
}

func newSubscriber(conn io.ReadWriteCloser) *subscriber {
	s := &subscriber{
		conn:   conn,
		sendCh: make(chan Response, 16),
		done:   make(chan struct{}),
	}
	go s.writeLoop()
	return s
}

func (s *subscriber) writeLoop() {
	defer func() {
		_ = s.conn.Close()
	}()
	for {
		select {
		case <-s.done:
			return
		case resp := <-s.sendCh:
			raw, err := json.Marshal(resp)
			if err != nil {
				continue
			}
			raw = append(raw, '\n')
			if _, err := s.conn.Write(raw); err != nil {
				s.close()
				return
			}
		}
	}
}

// enqueue delivers resp without ever blocking the caller (drops stale queued snapshot if buffer is full).
func (s *subscriber) enqueue(resp Response) {
	select {
	case <-s.done:
		return
	default:
	}
	select {
	case s.sendCh <- resp:
	default:
		// Drop one oldest queued message and try once more so slow/frozen sessions never stall the service.
		select {
		case <-s.sendCh:
		default:
		}
		select {
		case s.sendCh <- resp:
		default:
		}
	}
}

func (s *subscriber) close() {
	s.once.Do(func() {
		close(s.done)
		_ = s.conn.Close()
	})
}

// Hub manages concurrent IPC clients and broadcasts Agent snapshots to all subscribers.
type Hub struct {
	ag   *agent.Agent
	mu   sync.Mutex
	subs map[*subscriber]struct{}
}

// NewHub creates a Hub wired to receive state changes from ag.
func NewHub(ag *agent.Agent) *Hub {
	h := &Hub{
		ag:   ag,
		subs: make(map[*subscriber]struct{}),
	}
	if ag != nil {
		ag.OnChange(func(snap agent.Snapshot) {
			h.BroadcastSnapshot(snap)
		})
	}
	return h
}

// BroadcastSnapshot pushes a live snapshot to every subscribed IPC client without blocking.
func (h *Hub) BroadcastSnapshot(snap agent.Snapshot) {
	sCopy := snap
	msg := Response{
		Type:     "snapshot",
		OK:       true,
		Snapshot: &sCopy,
	}
	h.mu.Lock()
	targets := make([]*subscriber, 0, len(h.subs))
	for sub := range h.subs {
		targets = append(targets, sub)
	}
	h.mu.Unlock()

	for _, sub := range targets {
		sub.enqueue(msg)
	}
}

func (h *Hub) addSub(sub *subscriber) {
	h.mu.Lock()
	h.subs[sub] = struct{}{}
	h.mu.Unlock()
}

func (h *Hub) removeSub(sub *subscriber) {
	h.mu.Lock()
	delete(h.subs, sub)
	h.mu.Unlock()
}

// Close closes all active subscriber connections.
func (h *Hub) Close() {
	h.mu.Lock()
	targets := make([]*subscriber, 0, len(h.subs))
	for sub := range h.subs {
		targets = append(targets, sub)
	}
	h.subs = make(map[*subscriber]struct{})
	h.mu.Unlock()

	for _, sub := range targets {
		sub.close()
	}
}

// HandleConn serves one IPC connection until EOF or error.
func (h *Hub) HandleConn(conn io.ReadWriteCloser) {
	sub := newSubscriber(conn)
	defer func() {
		h.removeSub(sub)
		sub.close()
	}()

	scanner := bufio.NewScanner(io.LimitReader(conn, 1024*1024))
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if line == "" {
			continue
		}
		var req Request
		if err := json.Unmarshal([]byte(line), &req); err != nil {
			sub.enqueue(Response{Type: "error", OK: false, Error: "invalid JSON"})
			continue
		}
		switch strings.ToLower(strings.TrimSpace(req.Cmd)) {
		case "subscribe":
			h.addSub(sub)
			snap := h.ag.Snapshot()
			sub.enqueue(Response{Type: "snapshot", OK: true, Snapshot: &snap})
		case "status":
			snap := h.ag.Snapshot()
			sub.enqueue(Response{Type: "snapshot", OK: true, Snapshot: &snap})
		case "cancel_sleep":
			res := h.ag.CancelPendingPower()
			ok, _ := res["ok"].(bool)
			sub.enqueue(Response{Type: "ack", OK: ok})
		case "reload_secret":
			h.ag.ReloadSecret(true)
			sub.enqueue(Response{Type: "ack", OK: true})
		case "trigger_heartbeat":
			h.ag.TriggerHeartbeat()
			sub.enqueue(Response{Type: "ack", OK: true})
		case "ping":
			sub.enqueue(Response{Type: "ack", OK: true})
		default:
			sub.enqueue(Response{
				Type:  "error",
				OK:    false,
				Error: fmt.Sprintf("unknown command: %s", req.Cmd),
			})
		}
	}
}

// Client talks to the LanPulseAgent service over the local IPC transport.
type Client struct {
	pipeName string
}

// NewClient creates an IPC Client targeting pipeName (defaults to PipeName).
func NewClient(pipeName string) *Client {
	if strings.TrimSpace(pipeName) == "" {
		pipeName = PipeName
	}
	return &Client{pipeName: pipeName}
}

// SendCommand opens a short-lived IPC connection, sends a single command, and returns its Response.
func (c *Client) SendCommand(cmd string) (Response, error) {
	conn, err := dialPipe(c.pipeName)
	if err != nil {
		return Response{}, err
	}
	defer conn.Close()

	raw, err := json.Marshal(Request{Cmd: cmd})
	if err != nil {
		return Response{}, err
	}
	if _, err := conn.Write(append(raw, '\n')); err != nil {
		return Response{}, err
	}
	line, err := bufio.NewReader(conn).ReadString('\n')
	if err != nil {
		return Response{}, err
	}
	var resp Response
	if err := json.Unmarshal([]byte(line), &resp); err != nil {
		return Response{}, err
	}
	return resp, nil
}

// Subscribe streams live Snapshot pushes until ctx is cancelled or the pipe disconnects.
func (c *Client) Subscribe(ctx context.Context, onSnap func(agent.Snapshot), onDisconnect func()) error {
	conn, err := dialPipe(c.pipeName)
	if err != nil {
		return err
	}
	done := make(chan struct{})
	go func() {
		select {
		case <-ctx.Done():
			_ = conn.Close()
		case <-done:
		}
	}()
	defer func() {
		close(done)
		_ = conn.Close()
		if onDisconnect != nil {
			onDisconnect()
		}
	}()

	raw, _ := json.Marshal(Request{Cmd: "subscribe"})
	if _, err := conn.Write(append(raw, '\n')); err != nil {
		return err
	}

	reader := bufio.NewReader(conn)
	for {
		line, err := reader.ReadString('\n')
		if err != nil {
			if ctx.Err() != nil {
				return ctx.Err()
			}
			if errors.Is(err, io.EOF) {
				return nil
			}
			return err
		}
		var resp Response
		if err := json.Unmarshal([]byte(line), &resp); err != nil {
			continue
		}
		if resp.Type == "snapshot" && resp.Snapshot != nil && onSnap != nil {
			onSnap(*resp.Snapshot)
		}
	}
}
