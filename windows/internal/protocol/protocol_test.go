package protocol

import (
	"testing"
	"time"

	"github.com/tekzel/LanPulse/windows/internal/version"
)

func TestDeriveSecretFromPasswordParity(t *testing.T) {
	cases := []struct {
		name     string
		password string
		want     string
	}{
		{
			name:     "ascii",
			password: "test-pass",
			want:     "UDLSf53qUQq_PKxTpRl4aD59-9zAcBCWRAB2Z7t1AKM",
		},
		{
			name:     "whitespace padded",
			password: "  test-pass \n",
			want:     "UDLSf53qUQq_PKxTpRl4aD59-9zAcBCWRAB2Z7t1AKM",
		},
		{
			name:     "unicode and emoji",
			password: "pässwörd-⚡",
			want:     "YHoU6XU-gAPE-nsi88xDqKnSDyG971xpJoUtJdjSzEU",
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got, err := DeriveSecretFromPassword(tc.password)
			if err != nil {
				t.Fatalf("unexpected error: %v", err)
			}
			if got != tc.want {
				t.Fatalf("DeriveSecretFromPassword(%q) = %q, want %q", tc.password, got, tc.want)
			}
		})
	}

	for _, empty := range []string{"", "   ", "\t\n"} {
		if _, err := DeriveSecretFromPassword(empty); err == nil {
			t.Fatalf("expected error for empty password %q", empty)
		}
	}
}

func TestGenerateSecret(t *testing.T) {
	s1, err := GenerateSecret()
	if err != nil {
		t.Fatalf("GenerateSecret error: %v", err)
	}
	s2, err := GenerateSecret()
	if err != nil {
		t.Fatalf("GenerateSecret error: %v", err)
	}
	if len(s1) != 43 {
		t.Fatalf("expected 43 URL-safe chars for 32 bytes, got %d (%q)", len(s1), s1)
	}
	if s1 == s2 {
		t.Fatal("expected unique random secrets")
	}
}

func TestCanonicalJSONMatchesPython(t *testing.T) {
	payload := map[string]any{
		"sig":             "should-be-excluded",
		"updates_summary": "2 pending updates (Windows Update) · Reboot required",
		"html":            "a<b>c&d",
		"emoji":           "🚀",
		"countdown_until": Float(1735800000),
		"v":               1,
		"reboot_required": false,
		"services":        []string{"rdp", "smb"},
	}

	got, err := CanonicalJSON(payload)
	if err != nil {
		t.Fatalf("CanonicalJSON error: %v", err)
	}

	want := `{"countdown_until":1735800000.0,"emoji":"\ud83d\ude80","html":"a<b>c&d","reboot_required":false,"services":["rdp","smb"],"updates_summary":"2 pending updates (Windows Update) \u00b7 Reboot required","v":1}`
	if string(got) != want {
		t.Fatalf("CanonicalJSON mismatch:\n got: %s\nwant: %s", string(got), want)
	}
}

func TestSignVerifyAndReplayProtection(t *testing.T) {
	secret := "test-cluster-secret-key"
	now := float64(1735800000)

	msg, err := SignMessage(map[string]any{
		"action":    "suspend",
		"delay_sec": 15,
		"ts":        int64(now),
	}, secret)
	if err != nil {
		t.Fatalf("SignMessage error: %v", err)
	}
	if msg["v"] != version.ProtocolVersion {
		t.Fatalf("expected protocol version %d, got %v", version.ProtocolVersion, msg["v"])
	}
	if !VerifySignature(msg, secret) {
		t.Fatal("expected valid signature")
	}
	if VerifySignature(msg, "wrong-secret") {
		t.Fatal("expected wrong secret to fail")
	}
	if VerifySignature(msg, "") {
		t.Fatal("expected empty secret to fail")
	}

	tampered := map[string]any{}
	for k, v := range msg {
		tampered[k] = v
	}
	tampered["delay_sec"] = 0
	if VerifySignature(tampered, secret) {
		t.Fatal("expected tampered payload to fail")
	}

	cache := NewNonceCache(60 * time.Second)
	ok, reason := VerifyMessage(msg, secret, cache, 30.0, now+5)
	if !ok {
		t.Fatalf("expected valid message, got rejected: %s", reason)
	}

	// Replayed nonce must fail
	ok, reason = VerifyMessage(msg, secret, cache, 30.0, now+10)
	if ok || reason != "replayed nonce" {
		t.Fatalf("expected replayed nonce rejection, got ok=%v reason=%q", ok, reason)
	}

	// After TTL elapses, nonce is pruned and accepted when timestamp matches
	ok, _ = VerifyMessage(msg, secret, cache, 100.0, now+70)
	if !ok {
		t.Fatal("expected pruned nonce to succeed after TTL")
	}

	// Expired timestamp (>30s skew) must fail
	ok, reason = VerifyMessage(msg, secret, nil, 30.0, now+31)
	if ok || reason != "timestamp expired" {
		t.Fatalf("expected timestamp expired, got ok=%v reason=%q", ok, reason)
	}

	// Unsupported protocol version must fail
	badVer, _ := SignMessage(map[string]any{"v": 99, "ts": int64(now)}, secret)
	ok, reason = VerifyMessage(badVer, secret, nil, 30.0, now)
	if ok || reason != "unsupported protocol version" {
		t.Fatalf("expected unsupported protocol version, got ok=%v reason=%q", ok, reason)
	}

	// Short nonce (<8 chars) must fail
	shortNonce, _ := SignMessage(map[string]any{"ts": int64(now), "nonce": "abc"}, secret)
	ok, reason = VerifyMessage(shortNonce, secret, cache, 30.0, now)
	if ok || reason != "replayed nonce" {
		t.Fatalf("expected short nonce rejection, got ok=%v reason=%q", ok, reason)
	}
}

func TestNormalizeMAC(t *testing.T) {
	valid := []string{"AA-BB-CC-DD-EE-FF", "aabbccddeeff", "aa:bb:cc:dd:ee:ff", "AA:bb:CC:dd:EE:ff"}
	for _, in := range valid {
		got, err := NormalizeMAC(in)
		if err != nil {
			t.Fatalf("NormalizeMAC(%q) unexpected error: %v", in, err)
		}
		if got != "aa:bb:cc:dd:ee:ff" {
			t.Fatalf("NormalizeMAC(%q) = %q, want aa:bb:cc:dd:ee:ff", in, got)
		}
	}
	for _, bad := range []string{"", "12345", "zz:bb:cc:dd:ee:ff", "aa:bb:cc:dd:ee:ff:00"} {
		if _, err := NormalizeMAC(bad); err == nil {
			t.Fatalf("NormalizeMAC(%q) expected error", bad)
		}
	}
}
