package setup

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestFirewallRuleDefinitions(t *testing.T) {
	rules := DefaultFirewallRules()
	if len(rules) != 3 {
		t.Fatalf("expected exactly 3 firewall rules (UDP 47555, TCP 47557, ICMPv4-In), got %d", len(rules))
	}

	var hasUDP, hasTCP, hasICMP bool
	for _, r := range rules {
		prof := strings.ToLower(r.Profiles)
		if prof != "private,domain" {
			t.Fatalf("rule %q has profile %q, must be strictly 'private,domain'", r.Name, r.Profiles)
		}
		if strings.Contains(prof, "public") || strings.Contains(prof, "any") {
			t.Fatalf("rule %q must never allow public/any profile", r.Name)
		}
		switch r.Protocol {
		case "UDP":
			if r.LocalPort == "47555" {
				hasUDP = true
			}
		case "TCP":
			if r.LocalPort == "47557" {
				hasTCP = true
			}
		case "icmpv4:8,any":
			hasICMP = true
		}
	}

	if !hasUDP || !hasTCP || !hasICMP {
		t.Fatalf("missing required firewall rules: udp=%v tcp=%v icmp=%v", hasUDP, hasTCP, hasICMP)
	}
}

func TestReadAndCleanupKeyFile(t *testing.T) {
	tmp := filepath.Join(t.TempDir(), "secret.tmp")
	if err := os.WriteFile(tmp, []byte("  super-secret-value \r\n"), 0o600); err != nil {
		t.Fatalf("WriteFile: %v", err)
	}

	val, err := ReadKeyFile(tmp, true)
	if err != nil {
		t.Fatalf("ReadKeyFile: %v", err)
	}
	if val != "super-secret-value" {
		t.Fatalf("ReadKeyFile = %q, want %q", val, "super-secret-value")
	}
	if _, err := os.Stat(tmp); !os.IsNotExist(err) {
		t.Fatalf("expected temp file deleted when deleteAfter=true, stat err=%v", err)
	}
}

func TestServiceStartNameUsesLocalSystemDefault(t *testing.T) {
	// Win32 CreateServiceW requires lpServiceStartName=NULL ("") for LocalSystem.
	// Passing the literal string "LocalSystem" fails with ERROR_INVALID_SERVICE_ACCOUNT (1057).
	if ServiceStartNameForLocalSystem != "" {
		t.Fatalf("ServiceStartNameForLocalSystem = %q, must be empty string (NULL for LocalSystem)", ServiceStartNameForLocalSystem)
	}
}

func TestReadKeyFileStripsUTF8BOM(t *testing.T) {
	tmp := filepath.Join(t.TempDir(), "bom-pw.tmp")
	raw := append([]byte{0xEF, 0xBB, 0xBF}, []byte("pässwörd-123\r\n")...)
	if err := os.WriteFile(tmp, raw, 0o600); err != nil {
		t.Fatalf("WriteFile: %v", err)
	}

	val, err := ReadKeyFile(tmp, true)
	if err != nil {
		t.Fatalf("ReadKeyFile: %v", err)
	}
	if val != "pässwörd-123" {
		t.Fatalf("ReadKeyFile = %q, want %q", val, "pässwörd-123")
	}
}

