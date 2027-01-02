package setup

import (
	"fmt"
	"os"
	"strings"

	"github.com/tekzel/LanPulse/windows/internal/config"
	"github.com/tekzel/LanPulse/windows/internal/ipc"
)

// ServiceStartNameForLocalSystem must be empty ("") so Win32 CreateServiceW receives
// lpServiceStartName=NULL, which creates the service under LocalSystem.
const ServiceStartNameForLocalSystem = ""

// FirewallRule describes an inbound Windows Firewall rule created by LanPulse setup.
type FirewallRule struct {
	Name        string
	Protocol    string
	LocalPort   string
	Profiles    string
	Description string
}

// InstallOptions controls native LanPulse Windows installation.
type InstallOptions struct {
	ExePath     string
	SecretPath  string
	Secret      string
	NoAutostart bool
}

// DefaultFirewallRules returns the three Private/Domain inbound rules required by LanPulse.
func DefaultFirewallRules() []FirewallRule {
	return []FirewallRule{
		{
			Name:        "LanPulse Agent Discovery (UDP-In)",
			Protocol:    "UDP",
			LocalPort:   "47555",
			Profiles:    "private,domain",
			Description: "Allow LanPulse peer discovery and state heartbeats on Private/Domain LANs.",
		},
		{
			Name:        "LanPulse Agent Power RPC (TCP-In)",
			Protocol:    "TCP",
			LocalPort:   "47557",
			Profiles:    "private,domain",
			Description: "Allow HMAC-authenticated LanPulse remote power commands on Private/Domain LANs.",
		},
		{
			Name:        "LanPulse Agent Ping (ICMPv4-In)",
			Protocol:    "icmpv4:8,any",
			LocalPort:   "",
			Profiles:    "private,domain",
			Description: "Allow LAN ICMPv4 ping fallback checks from the LanPulse server on Private/Domain LANs.",
		},
	}
}

// ReadKeyFile reads a trimmed secret/password from path and optionally deletes the temp file.
func ReadKeyFile(path string, deleteAfter bool) (string, error) {
	if deleteAfter {
		defer os.Remove(path)
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		return "", err
	}
	val := strings.TrimSpace(strings.TrimPrefix(string(raw), "\ufeff"))
	if val == "" {
		return "", fmt.Errorf("key file %s is empty", path)
	}
	return val, nil
}

// ApplyKey writes secret to secretPath (with Windows NTFS ACLs) and notifies a running LanPulseAgent service to reload.
func ApplyKey(secret string, secretPath string) error {
	if strings.TrimSpace(secretPath) == "" {
		secretPath = config.DefaultSecretPath()
	}
	if err := config.WriteSecretFile(secretPath, secret); err != nil {
		return err
	}
	// Best-effort notify running service via local Named Pipe so it immediately reloads and re-announces
	client := ipc.NewClient(ipc.PipeName)
	_, _ = client.SendCommand("reload_secret")
	return nil
}
