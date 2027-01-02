package netinfo

import (
	"sort"
	"strings"
)

const (
	stypeDiskTree = 0x00000000
	stypeSpecial  = 0x80000000
	stypeTypeMask = 0x0FFFFFFF
)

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
