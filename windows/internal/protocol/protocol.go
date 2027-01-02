package protocol

import (
	"bytes"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math"
	"net"
	"strings"
	"sync"
	"time"

	"github.com/tekzel/LanPulse/windows/internal/version"
)

// SignMessage returns a shallow copy of payload with protocol metadata (v, ts, nonce)
// and an HMAC-SHA256 hex digest in "sig" when secret is non-empty.
func SignMessage(payload map[string]any, secret string) (map[string]any, error) {
	msg := make(map[string]any, len(payload)+4)
	for k, v := range payload {
		msg[k] = v
	}
	if _, ok := msg["v"]; !ok {
		msg["v"] = version.ProtocolVersion
	}
	if _, ok := msg["ts"]; !ok {
		msg["ts"] = time.Now().Unix()
	}
	if _, ok := msg["nonce"]; !ok {
		rawNonce := make([]byte, 8)
		if _, err := rand.Read(rawNonce); err != nil {
			return nil, err
		}
		msg["nonce"] = hex.EncodeToString(rawNonce)
	}
	if secret != "" {
		canon, err := CanonicalJSON(msg)
		if err != nil {
			return nil, err
		}
		mac := hmac.New(sha256.New, []byte(secret))
		mac.Write(canon)
		msg["sig"] = hex.EncodeToString(mac.Sum(nil))
	}
	return msg, nil
}

// VerifySignature checks the HMAC-SHA256 signature on payload using constant-time comparison.
func VerifySignature(payload map[string]any, secret string) bool {
	if secret == "" || payload == nil {
		return false
	}
	sig, ok := payload["sig"].(string)
	if !ok || sig == "" {
		return false
	}
	canon, err := CanonicalJSON(payload)
	if err != nil {
		return false
	}
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write(canon)
	expected := hex.EncodeToString(mac.Sum(nil))
	return hmac.Equal([]byte(sig), []byte(expected))
}

// NonceCache is a thread-safe replay-protection cache with TTL pruning.
type NonceCache struct {
	ttl  float64
	seen map[string]float64
	mu   sync.Mutex
}

// NewNonceCache constructs a NonceCache with the specified TTL duration.
func NewNonceCache(ttl time.Duration) *NonceCache {
	if ttl <= 0 {
		ttl = time.Duration(version.NonceTTLSec) * time.Second
	}
	return &NonceCache{
		ttl:  ttl.Seconds(),
		seen: make(map[string]float64),
	}
}

// CheckAndAdd returns true if nonce has at least 8 chars and has not been seen within TTL.
func (c *NonceCache) CheckAndAdd(nonce string, now float64) bool {
	if len(nonce) < 8 {
		return false
	}
	if now == 0 {
		now = float64(time.Now().UnixNano()) / 1e9
	}
	c.mu.Lock()
	defer c.mu.Unlock()

	cutoff := now - c.ttl
	for k, ts := range c.seen {
		if ts < cutoff {
			delete(c.seen, k)
		}
	}
	if _, exists := c.seen[nonce]; exists {
		return false
	}
	c.seen[nonce] = now
	return true
}

func asInt(v any) (int64, bool) {
	switch n := v.(type) {
	case int:
		return int64(n), true
	case int64:
		return n, true
	case float64:
		if math.Trunc(n) == n {
			return int64(n), true
		}
		return 0, false
	case json.Number:
		i, err := n.Int64()
		if err == nil {
			return i, true
		}
		return 0, false
	default:
		return 0, false
	}
}

func asFloat(v any) (float64, bool) {
	switch n := v.(type) {
	case int:
		return float64(n), true
	case int64:
		return float64(n), true
	case float64:
		return n, true
	case PythonFloat:
		return float64(n), true
	case json.Number:
		f, err := n.Float64()
		if err == nil {
			return f, true
		}
		return 0, false
	default:
		return 0, false
	}
}

// DecodeJSONMap decodes raw JSON bytes into map[string]any preserving exact number formatting via json.Number.
func DecodeJSONMap(raw []byte) (map[string]any, error) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var out map[string]any
	if err := dec.Decode(&out); err != nil {
		return nil, err
	}
	if out == nil {
		return nil, fmt.Errorf("expected JSON object")
	}
	return out, nil
}

// VerifyMessage validates protocol version, HMAC signature, timestamp skew, and optional nonce uniqueness.
func VerifyMessage(
	payload map[string]any,
	secret string,
	cache *NonceCache,
	maxSkew float64,
	now float64,
) (bool, string) {
	if payload == nil {
		return false, "invalid payload"
	}
	vInt, ok := asInt(payload["v"])
	if !ok || vInt != version.ProtocolVersion {
		return false, "unsupported protocol version"
	}
	if !VerifySignature(payload, secret) {
		return false, "invalid signature"
	}
	ts, ok := asFloat(payload["ts"])
	if !ok {
		return false, "missing timestamp"
	}
	if now == 0 {
		now = float64(time.Now().UnixNano()) / 1e9
	}
	if maxSkew <= 0 {
		maxSkew = version.TimestampSkewSec
	}
	if math.Abs(now-ts) > maxSkew {
		return false, "timestamp expired"
	}
	if cache != nil {
		nonce, _ := payload["nonce"].(string)
		if !cache.CheckAndAdd(nonce, now) {
			return false, "replayed nonce"
		}
	}
	return true, "ok"
}

// NormalizeMAC normalizes a MAC address string to lowercase colon-separated format (aa:bb:cc:dd:ee:ff).
func NormalizeMAC(mac string) (string, error) {
	var hexBuf strings.Builder
	hexBuf.Grow(12)
	for _, r := range mac {
		if (r >= '0' && r <= '9') || (r >= 'a' && r <= 'f') || (r >= 'A' && r <= 'F') {
			hexBuf.WriteRune(r)
		}
	}
	cleaned := strings.ToLower(hexBuf.String())
	if len(cleaned) != 12 {
		return "", fmt.Errorf("invalid MAC address: %q", mac)
	}
	return fmt.Sprintf(
		"%s:%s:%s:%s:%s:%s",
		cleaned[0:2], cleaned[2:4], cleaned[4:6],
		cleaned[6:8], cleaned[8:10], cleaned[10:12],
	), nil
}

// BroadcastUDPJSON broadcasts a JSON envelope over UDP to all specified broadcast addresses plus 255.255.255.255.
func BroadcastUDPJSON(
	payload map[string]any,
	udpPort int,
	broadcastAddrs []string,
	repeats int,
	delay time.Duration,
) int {
	if udpPort <= 0 {
		return 0
	}
	data, err := MarshalWireJSON(payload)
	if err != nil {
		return 0
	}

	targets := make([]string, 0, len(broadcastAddrs)+1)
	seen := make(map[string]bool, len(broadcastAddrs)+1)
	for _, addr := range broadcastAddrs {
		addr = strings.TrimSpace(addr)
		if addr != "" && !seen[addr] {
			seen[addr] = true
			targets = append(targets, addr)
		}
	}
	if !seen["255.255.255.255"] {
		targets = append(targets, "255.255.255.255")
	}

	if repeats < 1 {
		repeats = 1
	}

	conn, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4zero, Port: 0})
	if err != nil {
		return 0
	}
	defer conn.Close()

	sent := 0
	for i := 0; i < repeats; i++ {
		for _, target := range targets {
			ip := net.ParseIP(target)
			if ip == nil {
				continue
			}
			if _, err := conn.WriteToUDP(data, &net.UDPAddr{IP: ip, Port: udpPort}); err == nil {
				sent++
			}
		}
		if i+1 < repeats && delay > 0 {
			time.Sleep(delay)
		}
	}
	return sent
}
