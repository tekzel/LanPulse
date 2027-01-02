package netinfo

import (
	"sort"
	"strconv"
	"strings"
)

const (
	stypeDiskTree = 0x00000000
	stypeSpecial  = 0x80000000
	stypeTypeMask = 0x0FFFFFFF

	fwProtoTCP = 6
	fwProtoAny = 256
)

// FirewallRuleInfo is a platform-independent projection of a Windows Firewall rule for SMB evaluation.
type FirewallRuleInfo struct {
	Enabled         bool
	DirectionIn     bool
	Allow           bool // true = Allow, false = Block
	Profiles        int
	Protocol        int
	LocalPorts      string
	ApplicationName string
	ServiceName     string
}

// IsNonAdminDiskShare reports whether a Windows NetShareEnum entry represents
// a user-accessible file share (STYPE_DISKTREE, non-special, and not ending in '$').
func IsNonAdminDiskShare(name string, shareType uint32) bool {
	trimmed := strings.TrimSpace(name)
	if trimmed == "" {
		return false
	}
	if strings.HasSuffix(trimmed, "$") {
		return false
	}
	if (shareType & stypeSpecial) != 0 {
		return false
	}
	return (shareType & stypeTypeMask) == stypeDiskTree
}

// FilterServices maps locally listening TCP ports to LanPulse service identifiers.
// Port 445 ("smb") is strictly gated on both having a non-admin file share AND
// inbound SMB allowed in Windows Firewall on Private/Domain profiles.
func FilterServices(listeningPorts []uint16, hasNonAdminSMBShare bool, smbFirewallAllowed bool) []string {
	found := make(map[string]bool)
	for _, port := range listeningPorts {
		switch port {
		case 22:
			found["ssh"] = true
			found["sftp"] = true
		case 445:
			if hasNonAdminSMBShare && smbFirewallAllowed {
				found["smb"] = true
			}
		case 3389:
			found["rdp"] = true
		case 5900:
			found["vnc"] = true
		}
	}
	out := make([]string, 0, len(found))
	for svc := range found {
		out = append(out, svc)
	}
	sort.Strings(out)
	return out
}

func ruleAppliesToSMB(r FirewallRuleInfo, lanProfiles int) bool {
	if !r.Enabled || !r.DirectionIn {
		return false
	}
	if (r.Profiles & lanProfiles) == 0 {
		return false
	}
	if r.Protocol != fwProtoTCP && r.Protocol != fwProtoAny {
		return false
	}
	app := strings.TrimSpace(r.ApplicationName)
	if app != "" && !strings.EqualFold(app, "system") {
		return false
	}
	svc := strings.TrimSpace(r.ServiceName)
	if svc != "" && !strings.EqualFold(svc, "lanmanserver") && svc != "*" {
		return false
	}
	return portListMatches(r.LocalPorts, 445)
}

// EvaluateSMBFirewallRules determines whether inbound SMB (TCP 445 for System/LanmanServer)
// is allowed on lanProfiles, ensuring explicit Block rules take precedence over Allow rules
// and unrelated per-application wildcard rules are ignored.
func EvaluateSMBFirewallRules(rules []FirewallRuleInfo, lanProfiles int) bool {
	if lanProfiles == 0 {
		return false
	}
	hasAllow := false
	for _, r := range rules {
		if !ruleAppliesToSMB(r, lanProfiles) {
			continue
		}
		if !r.Allow {
			return false
		}
		hasAllow = true
	}
	return hasAllow
}

func portListMatches(spec string, target int) bool {
	s := strings.TrimSpace(spec)
	if s == "*" {
		return true
	}
	for _, token := range strings.Split(s, ",") {
		t := strings.TrimSpace(token)
		if t == "" {
			continue
		}
		if strings.Contains(t, "-") {
			parts := strings.SplitN(t, "-", 2)
			lo, err1 := strconv.Atoi(strings.TrimSpace(parts[0]))
			hi, err2 := strconv.Atoi(strings.TrimSpace(parts[1]))
			if err1 == nil && err2 == nil && target >= lo && target <= hi {
				return true
			}
			continue
		}
		if p, err := strconv.Atoi(t); err == nil && p == target {
			return true
		}
	}
	return false
}

// EvaluateWoLRegistry evaluates NIC PnPCapabilities and Wake-on-Magic-Packet property value.
// PnPCapabilities bit 0x10 ("Allow this device to wake the computer" disabled) always disables WoL,
// even when bit 0x100 (magic-packet-only) remains set (0x110).
func EvaluateWoLRegistry(hasPnP bool, pnp uint64, magicVal string) bool {
	if hasPnP && (pnp&0x10) != 0 {
		return false
	}
	v := strings.TrimSpace(strings.ToLower(magicVal))
	switch v {
	case "1", "enabled", "true":
		return true
	case "0", "disabled", "false":
		return false
	}
	return hasPnP && (pnp&0x100) != 0
}
