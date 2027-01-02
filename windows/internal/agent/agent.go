package agent

import (
	"bufio"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/tekzel/LanPulse/windows/internal/config"
	"github.com/tekzel/LanPulse/windows/internal/netinfo"
	"github.com/tekzel/LanPulse/windows/internal/power"
	"github.com/tekzel/LanPulse/windows/internal/protocol"
	"github.com/tekzel/LanPulse/windows/internal/updates"
	"github.com/tekzel/LanPulse/windows/internal/version"
)

// Snapshot is the live client status pushed to the tray UI over IPC.
type Snapshot struct {
	ID               string   `json:"id"`
	Name             string   `json:"name"`
	IP               string   `json:"ip"`
	MAC              string   `json:"mac"`
	OS               string   `json:"os"`
	State            string   `json:"state"`
	CountdownUntil   float64  `json:"countdown_until"`
	Requester        string   `json:"requester"`
	Paired           bool     `json:"paired"`
	WoLEnabled       bool     `json:"wol_enabled"`
	Services         []string `json:"services"`
	UpdatesAvailable int      `json:"updates_available"`
	UpdatesSummary   string   `json:"updates_summary"`
	RebootRequired   bool     `json:"reboot_required"`
	ServiceActive    bool     `json:"service_active"`
}

// Options configures a LanPulse Windows Agent instance.
type Options struct {
	SecretFile        string
	SecretOverride    *string
	UDPPort           int
	TCPPort           int
	BindIP            string
	HeartbeatInterval time.Duration
	BroadcastAddrs    []string
	HostProvider      netinfo.Provider
	PowerBackend      power.Backend
	UpdatesCache      *updates.Cache
	DisableUDP        bool
	DisableTCP        bool
}

// Agent broadcasts signed UDP heartbeats/state transitions and serves HMAC-authenticated TCP power RPCs.
type Agent struct {
	secretFile        string
	secretOverride    *string
	secretMu          sync.RWMutex
	secret            string
	udpPort           int
	tcpPort           int
	bindIP            string
	heartbeatInterval time.Duration
	broadcastAddrs    []string
	hostProvider      netinfo.Provider
	powerBackend      power.Backend
	updatesCache      *updates.Cache
	disableUDP        bool
	disableTCP        bool

	nonceCache *protocol.NonceCache

	infoMu        sync.RWMutex
	hostInfo      netinfo.HostInfo
	actualTCPPort int

	powerMu            sync.Mutex
	pendingGen         uint64
	pendingTimer       *time.Timer
	pendingAction      string
	pendingUntil       float64
	pendingRequester   string
	lastRequestedAct   string
	lastRequestedAt    time.Time

	listenersMu sync.RWMutex
	listeners   []func(Snapshot)

	stopOnce      sync.Once
	stopCh        chan struct{}
	wakeupCh      chan struct{}
	reloadAnnMu   sync.Mutex
	reloadAnn     bool
	tcpListener   net.Listener
	udpConn       *net.UDPConn
	wg            sync.WaitGroup
}

// New constructs a configured Agent ready to Start().
func New(opts Options) *Agent {
	secretFile := opts.SecretFile
	if strings.TrimSpace(secretFile) == "" {
		secretFile = config.DefaultSecretPath()
	}
	var initialSecret string
	if opts.SecretOverride != nil {
		initialSecret = strings.TrimSpace(*opts.SecretOverride)
	} else {
		initialSecret = config.ReadSecretFile(secretFile)
	}

	updCache := opts.UpdatesCache
	if updCache == nil {
		updCache = updates.NewDefaultCache()
	}
	hostProv := opts.HostProvider
	if hostProv == nil {
		hostProv = netinfo.NewSystemProvider(updCache)
	}
	pwr := opts.PowerBackend
	if pwr == nil {
		pwr = power.NewSystemBackend(false)
	}

	bindIP := opts.BindIP
	if bindIP == "" {
		bindIP = "0.0.0.0"
	}
	hb := opts.HeartbeatInterval
	if hb <= 0 {
		hb = time.Duration(version.HeartbeatIntervalSec) * time.Second
	}

	a := &Agent{
		secretFile:        secretFile,
		secretOverride:    opts.SecretOverride,
		secret:            initialSecret,
		udpPort:           opts.UDPPort,
		tcpPort:           opts.TCPPort,
		bindIP:            bindIP,
		heartbeatInterval: hb,
		broadcastAddrs:    opts.BroadcastAddrs,
		hostProvider:      hostProv,
		powerBackend:      pwr,
		updatesCache:      updCache,
		disableUDP:        opts.DisableUDP,
		disableTCP:        opts.DisableTCP,
		nonceCache:        protocol.NewNonceCache(time.Duration(version.NonceTTLSec) * time.Second),
		actualTCPPort:     opts.TCPPort,
		stopCh:            make(chan struct{}),
		wakeupCh:          make(chan struct{}, 1),
	}
	a.hostInfo = hostProv.GetLocalHostInfo(opts.TCPPort)
	return a
}

// PeerID returns this host's stable 16-hex-char peer identifier.
func (a *Agent) PeerID() string {
	a.infoMu.RLock()
	defer a.infoMu.RUnlock()
	return a.hostInfo.ID
}

// ActualTCPPort returns the bound TCP port (useful when configured with TCPPort=0 in tests).
func (a *Agent) ActualTCPPort() int {
	a.infoMu.RLock()
	defer a.infoMu.RUnlock()
	return a.actualTCPPort
}

// GetSecret returns the currently loaded cluster secret.
func (a *Agent) GetSecret() string {
	a.secretMu.RLock()
	defer a.secretMu.RUnlock()
	return a.secret
}

// ReloadSecret re-reads the secret file and optionally triggers an immediate heartbeat broadcast.
func (a *Agent) ReloadSecret(announce bool) string {
	a.secretMu.Lock()
	if a.secretOverride != nil {
		s := a.secret
		a.secretMu.Unlock()
		return s
	}
	a.secret = config.ReadSecretFile(a.secretFile)
	s := a.secret
	a.secretMu.Unlock()

	if announce {
		a.reloadAnnMu.Lock()
		a.reloadAnn = true
		a.reloadAnnMu.Unlock()
		select {
		case a.wakeupCh <- struct{}{}:
		default:
		}
	}
	a.notifyListeners()
	return s
}

// OnChange registers a callback invoked whenever agent state or pairing changes.
func (a *Agent) OnChange(fn func(Snapshot)) {
	if fn == nil {
		return
	}
	a.listenersMu.Lock()
	a.listeners = append(a.listeners, fn)
	a.listenersMu.Unlock()
}

func (a *Agent) notifyListeners() {
	snap := a.Snapshot()
	a.listenersMu.RLock()
	cbs := make([]func(Snapshot), len(a.listeners))
	copy(cbs, a.listeners)
	a.listenersMu.RUnlock()

	for _, cb := range cbs {
		cb(snap)
	}
}

// LastRequestedPowerAction returns the most recent power action scheduled via RPC and when.
func (a *Agent) LastRequestedPowerAction() (string, time.Time) {
	a.powerMu.Lock()
	defer a.powerMu.Unlock()
	return a.lastRequestedAct, a.lastRequestedAt
}

func (a *Agent) currentStateAndExtra() (string, map[string]any) {
	now := float64(time.Now().UnixNano()) / 1e9
	a.powerMu.Lock()
	defer a.powerMu.Unlock()
	if a.pendingAction == "suspend" && a.pendingUntil > now {
		return "sleeping_soon", map[string]any{
			"countdown_until": protocol.Float(a.pendingUntil),
			"requester":       a.pendingRequester,
		}
	}
	return "awake", nil
}

// Snapshot builds the current host & state snapshot for IPC consumers (tray UI).
func (a *Agent) Snapshot() Snapshot {
	a.infoMu.RLock()
	port := a.actualTCPPort
	a.infoMu.RUnlock()

	info := a.hostProvider.GetLocalHostInfo(port)
	a.infoMu.Lock()
	a.hostInfo = info
	a.infoMu.Unlock()

	now := float64(time.Now().UnixNano()) / 1e9
	a.powerMu.Lock()
	state := "awake"
	countdownUntil := 0.0
	requester := ""
	if a.pendingAction == "suspend" && a.pendingUntil > now {
		state = "sleeping_soon"
		countdownUntil = a.pendingUntil
		requester = a.pendingRequester
	}
	a.powerMu.Unlock()

	services := info.Services
	if services == nil {
		services = []string{}
	}

	return Snapshot{
		ID:               info.ID,
		Name:             info.Name,
		IP:               info.IP,
		MAC:              info.MAC,
		OS:               info.OS,
		State:            state,
		CountdownUntil:   countdownUntil,
		Requester:        requester,
		Paired:           a.GetSecret() != "",
		WoLEnabled:       info.WoLEnabled,
		Services:         services,
		UpdatesAvailable: info.UpdatesAvailable,
		UpdatesSummary:   info.UpdatesSummary,
		RebootRequired:   info.RebootRequired,
		ServiceActive:    true,
	}
}

func (a *Agent) buildEnvelope(msgType, state string, extra map[string]any) (map[string]any, error) {
	a.infoMu.RLock()
	port := a.actualTCPPort
	a.infoMu.RUnlock()

	info := a.hostProvider.GetLocalHostInfo(port)
	a.infoMu.Lock()
	a.hostInfo = info
	a.infoMu.Unlock()

	allMACs := info.AllMACs
	if allMACs == nil {
		allMACs = []string{}
	}
	allIPs := info.AllIPs
	if allIPs == nil {
		allIPs = []string{}
	}
	services := info.Services
	if services == nil {
		services = []string{}
	}

	payload := map[string]any{
		"v":                 version.ProtocolVersion,
		"type":              msgType,
		"id":                info.ID,
		"name":              info.Name,
		"ip":                info.IP,
		"mac":               info.MAC,
		"all_macs":          allMACs,
		"all_ips":           allIPs,
		"wol_enabled":       info.WoLEnabled,
		"os":                info.OS,
		"uptime_sec":        info.UptimeSec,
		"services":          services,
		"state":             state,
		"agent_port":        port,
		"updates_available": info.UpdatesAvailable,
		"updates_summary":   info.UpdatesSummary,
		"reboot_required":   info.RebootRequired,
	}
	for k, v := range extra {
		payload[k] = v
	}
	return protocol.SignMessage(payload, a.GetSecret())
}

// BroadcastState signs and broadcasts a HEARTBEAT or STATE_CHANGE envelope over UDP.
func (a *Agent) BroadcastState(msgType, state string, repeats int, delay time.Duration, extra map[string]any) {
	if a.udpPort <= 0 {
		return
	}
	env, err := a.buildEnvelope(msgType, state, extra)
	if err != nil {
		log.Printf("LanPulse agent: failed building envelope: %v", err)
		return
	}
	addrs := a.broadcastAddrs
	if addrs == nil {
		addrs = a.hostProvider.GetBroadcastAddresses()
	}
	protocol.BroadcastUDPJSON(env, a.udpPort, addrs, repeats, delay)
}

// TriggerHeartbeat wakes the heartbeat loop (or broadcasts immediately if called directly).
func (a *Agent) TriggerHeartbeat() {
	state, extra := a.currentStateAndExtra()
	a.BroadcastState("HEARTBEAT", state, 1, 40*time.Millisecond, extra)
}

// CancelPendingPower cancels any pending sleep countdown and notifies peers & IPC subscribers.
func (a *Agent) CancelPendingPower() map[string]any {
	a.powerMu.Lock()
	wasPending := a.pendingTimer != nil
	a.pendingGen++
	if a.pendingTimer != nil {
		a.pendingTimer.Stop()
		a.pendingTimer = nil
	}
	a.pendingAction = ""
	a.pendingUntil = 0
	a.pendingRequester = ""
	a.powerMu.Unlock()

	if wasPending {
		a.BroadcastState("HEARTBEAT", "awake", 3, 40*time.Millisecond, nil)
		a.notifyListeners()
	}
	return map[string]any{
		"ok":        true,
		"cancelled": wasPending,
		"state":     "awake",
	}
}

func (a *Agent) schedulePowerAction(action string, delaySec int, requester string) map[string]any {
	now := float64(time.Now().UnixNano()) / 1e9
	var resp map[string]any
	var targetTime float64

	a.powerMu.Lock()
	a.pendingGen++
	gen := a.pendingGen
	if a.pendingTimer != nil {
		a.pendingTimer.Stop()
		a.pendingTimer = nil
	}
	a.pendingAction = action
	a.lastRequestedAct = action
	a.lastRequestedAt = time.Now()

	if action == "suspend" && delaySec > 0 {
		targetTime = now + float64(delaySec)
		a.pendingUntil = targetTime
		a.pendingRequester = requester
		a.pendingTimer = time.AfterFunc(time.Duration(delaySec)*time.Second, func() {
			a.executeScheduledPower(action, gen)
		})
		resp = map[string]any{
			"ok":              true,
			"action":          action,
			"state":           "sleeping_soon",
			"delay_sec":       delaySec,
			"countdown_until": protocol.Float(targetTime),
		}
	} else {
		a.pendingUntil = now + 0.15
		a.pendingRequester = requester
		a.pendingTimer = time.AfterFunc(150*time.Millisecond, func() {
			a.executeScheduledPower(action, gen)
		})
		resp = map[string]any{
			"ok":        true,
			"action":    action,
			"delay_sec": 0,
		}
	}
	a.powerMu.Unlock()

	switch {
	case action == "suspend" && delaySec > 0:
		a.BroadcastState("STATE_CHANGE", "sleeping_soon", 3, 40*time.Millisecond, map[string]any{
			"countdown_until": protocol.Float(targetTime),
			"requester":       requester,
		})
		a.notifyListeners()
	case action == "suspend":
		a.BroadcastState("STATE_CHANGE", "asleep", 3, 40*time.Millisecond, nil)
	case action == "hibernate":
		a.BroadcastState("STATE_CHANGE", "hibernating", 3, 40*time.Millisecond, nil)
	case action == "reboot":
		a.BroadcastState("STATE_CHANGE", "rebooting", 3, 40*time.Millisecond, nil)
	case action == "poweroff":
		a.BroadcastState("STATE_CHANGE", "off", 3, 40*time.Millisecond, nil)
	}
	return resp
}

func (a *Agent) executeScheduledPower(action string, gen uint64) {
	a.powerMu.Lock()
	if a.pendingGen != gen {
		a.powerMu.Unlock()
		return
	}
	a.pendingTimer = nil
	a.pendingAction = ""
	a.pendingUntil = 0
	a.pendingRequester = ""
	a.powerMu.Unlock()

	switch action {
	case "suspend":
		a.BroadcastState("STATE_CHANGE", "asleep", 3, 40*time.Millisecond, nil)
	case "hibernate":
		a.BroadcastState("STATE_CHANGE", "hibernating", 3, 40*time.Millisecond, nil)
	case "reboot":
		a.BroadcastState("STATE_CHANGE", "rebooting", 3, 40*time.Millisecond, nil)
	case "poweroff":
		a.BroadcastState("STATE_CHANGE", "off", 3, 40*time.Millisecond, nil)
	}
	a.notifyListeners()

	if err := a.powerBackend.Execute(action); err != nil {
		log.Printf("LanPulse agent: power action %s failed: %v", action, err)
		// If Windows gracefully aborted reboot/shutdown, re-announce awake
		a.BroadcastState("HEARTBEAT", "awake", 2, 40*time.Millisecond, nil)
		a.notifyListeners()
	}
}

func parseDelaySec(val any) int {
	switch v := val.(type) {
	case int:
		return clampDelay(v)
	case int64:
		return clampDelay(int(v))
	case float64:
		return clampDelay(int(v))
	case json.Number:
		if i, err := v.Int64(); err == nil {
			return clampDelay(int(i))
		}
		if f, err := v.Float64(); err == nil {
			return clampDelay(int(f))
		}
	case string:
		if i, err := strconv.Atoi(strings.TrimSpace(v)); err == nil {
			return clampDelay(i)
		}
	}
	return 0
}

func clampDelay(d int) int {
	if d < 0 {
		return 0
	}
	if d > 300 {
		return 300
	}
	return d
}

// HandlePowerRequest authenticates and executes a single line-delimited TCP power RPC request.
func (a *Agent) HandlePowerRequest(rawLine string) map[string]any {
	payload, err := protocol.DecodeJSONMap([]byte(rawLine))
	if err != nil {
		return map[string]any{"ok": false, "error": "invalid JSON"}
	}

	secret := a.GetSecret()
	if secret == "" {
		return map[string]any{"ok": false, "error": "agent has no cluster secret configured"}
	}

	ok, reason := protocol.VerifyMessage(payload, secret, a.nonceCache, version.TimestampSkewSec, 0)
	if !ok {
		log.Printf("LanPulse agent: rejected power command: %s", reason)
		return map[string]any{"ok": false, "error": reason}
	}

	if targetID, _ := payload["target_id"].(string); targetID != "" && targetID != a.PeerID() {
		return map[string]any{"ok": false, "error": "target_id mismatch"}
	}

	action := strings.ToLower(strings.TrimSpace(fmt.Sprint(payload["action"])))
	switch action {
	case "status":
		state, extra := a.currentStateAndExtra()
		resp := map[string]any{
			"ok":    true,
			"id":    a.PeerID(),
			"state": state,
		}
		for k, v := range extra {
			resp[k] = v
		}
		return resp
	case "cancel_power":
		return a.CancelPendingPower()
	case "suspend":
		delaySec := parseDelaySec(payload["delay_sec"])
		requester, _ := payload["requester"].(string)
		return a.schedulePowerAction("suspend", delaySec, requester)
	case "hibernate", "reboot", "poweroff":
		requester, _ := payload["requester"].(string)
		return a.schedulePowerAction(action, 0, requester)
	default:
		return map[string]any{"ok": false, "error": fmt.Sprintf("unknown action: %s", action)}
	}
}

// Start launches the TCP power RPC server, UDP DISCOVER responder, and periodic heartbeat loop.
func (a *Agent) Start() error {
	if !a.disableTCP {
		ln, err := net.Listen("tcp4", fmt.Sprintf("%s:%d", a.bindIP, a.tcpPort))
		if err != nil {
			return fmt.Errorf("listen TCP %s:%d: %w", a.bindIP, a.tcpPort, err)
		}
		a.tcpListener = ln
		if addr, ok := ln.Addr().(*net.TCPAddr); ok {
			a.infoMu.Lock()
			a.actualTCPPort = addr.Port
			a.infoMu.Unlock()
		}
		a.wg.Add(1)
		go a.tcpAcceptLoop(ln)
	}

	if !a.disableUDP && a.udpPort > 0 {
		conn, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4zero, Port: a.udpPort})
		if err != nil {
			log.Printf("LanPulse agent: warning: could not bind UDP :%d for DISCOVER: %v", a.udpPort, err)
		} else {
			a.udpConn = conn
			a.wg.Add(1)
			go a.udpDiscoverLoop(conn)
		}

		a.wg.Add(1)
		go a.heartbeatLoop()
	}

	return nil
}

// Stop shuts down listeners, timers, and background loops cleanly.
func (a *Agent) Stop() {
	a.stopOnce.Do(func() {
		close(a.stopCh)
		a.powerMu.Lock()
		a.pendingGen++
		if a.pendingTimer != nil {
			a.pendingTimer.Stop()
			a.pendingTimer = nil
		}
		a.powerMu.Unlock()
		if a.tcpListener != nil {
			_ = a.tcpListener.Close()
		}
		if a.udpConn != nil {
			_ = a.udpConn.Close()
		}
		a.wg.Wait()
	})
}

func (a *Agent) tcpAcceptLoop(ln net.Listener) {
	defer a.wg.Done()
	for {
		conn, err := ln.Accept()
		if err != nil {
			select {
			case <-a.stopCh:
				return
			default:
				continue
			}
		}
		go a.handleTCPClient(conn)
	}
}

func (a *Agent) handleTCPClient(conn net.Conn) {
	defer conn.Close()
	_ = conn.SetDeadline(time.Now().Add(3 * time.Second))
	reader := bufio.NewReader(io.LimitReader(conn, 16384))
	line, err := reader.ReadString('\n')
	if err != nil && len(line) == 0 {
		return
	}
	resp := a.HandlePowerRequest(strings.TrimSpace(line))
	wire, err := protocol.MarshalWireJSON(resp)
	if err != nil {
		wire = []byte(`{"ok":false,"error":"marshal error"}`)
	}
	_, _ = conn.Write(append(wire, '\n'))
}

func (a *Agent) udpDiscoverLoop(conn *net.UDPConn) {
	defer a.wg.Done()
	buf := make([]byte, 8192)
	for {
		_ = conn.SetReadDeadline(time.Now().Add(500 * time.Millisecond))
		n, _, err := conn.ReadFromUDP(buf)
		if err != nil {
			select {
			case <-a.stopCh:
				return
			default:
				continue
			}
		}
		var msg map[string]any
		if err := json.Unmarshal(buf[:n], &msg); err != nil {
			continue
		}
		if msg["type"] == "DISCOVER" {
			state, extra := a.currentStateAndExtra()
			a.BroadcastState("HEARTBEAT", state, 1, 40*time.Millisecond, extra)
		}
	}
}

func (a *Agent) heartbeatLoop() {
	defer a.wg.Done()

	onUpdatesChanged := func(st updates.Status) {
		select {
		case <-a.stopCh:
			return
		default:
		}
		state, extra := a.currentStateAndExtra()
		a.BroadcastState("HEARTBEAT", state, 1, 40*time.Millisecond, extra)
		a.notifyListeners()
	}

	a.updatesCache.Get(true, onUpdatesChanged)

	state, extra := a.currentStateAndExtra()
	a.BroadcastState("HEARTBEAT", state, 1, 40*time.Millisecond, extra)

	ticker := time.NewTicker(a.heartbeatInterval)
	defer ticker.Stop()

	for {
		select {
		case <-a.stopCh:
			return
		case <-a.wakeupCh:
			a.reloadAnnMu.Lock()
			repeats := 1
			delay := 40 * time.Millisecond
			if a.reloadAnn {
				repeats = 2
				delay = 50 * time.Millisecond
				a.reloadAnn = false
			}
			a.reloadAnnMu.Unlock()
			st, ex := a.currentStateAndExtra()
			a.BroadcastState("HEARTBEAT", st, repeats, delay, ex)
		case <-ticker.C:
			a.updatesCache.Get(true, onUpdatesChanged)
			st, ex := a.currentStateAndExtra()
			a.BroadcastState("HEARTBEAT", st, 1, 40*time.Millisecond, ex)
		}
	}
}
