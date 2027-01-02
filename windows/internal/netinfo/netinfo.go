package netinfo

import (
	"crypto/sha256"
	"encoding/hex"
	"net"
	"sort"
	"strconv"
	"strings"

	"github.com/tekzel/LanPulse/windows/internal/updates"
)

// NetInterface describes a local IPv4 network adapter.
type NetInterface struct {
	Name        string
	Description string
	IP          string
	PrefixLen   int
	Broadcast   string
	MAC         string
	IsWired     bool
	IsVirtual   bool
	WoLEnabled  bool
}

// HostInfo is the local host telemetry snapshot included in LanPulse heartbeats.
type HostInfo struct {
	ID               string
	Name             string
	IP               string
	MAC              string
	AllMACs          []string
	AllIPs           []string
	Interface        string
	IsWired          bool
	WoLEnabled       bool
	OS               string
	UptimeSec        int64
	Services         []string
	AgentPort        int
	BroadcastAddrs   []string
	UpdatesAvailable int
	UpdatesSummary   string
	RebootRequired   bool
}

// Provider supplies local host metadata and broadcast addresses.
type Provider interface {
	GetLocalHostInfo(agentPort int) HostInfo
	GetBroadcastAddresses() []string
}

type systemProvider struct {
	updCache *updates.Cache
}

// NewSystemProvider creates a Provider backed by live OS queries and an updates Cache.
func NewSystemProvider(updCache *updates.Cache) Provider {
	if updCache == nil {
		updCache = updates.NewDefaultCache()
	}
	return &systemProvider{updCache: updCache}
}

func (p *systemProvider) GetLocalHostInfo(agentPort int) HostInfo {
	ifaces := getNetworkInterfaces()
	var primary *NetInterface
	if len(ifaces) > 0 {
		primary = &ifaces[0]
	}

	allMACs := getAllPhysicalMACs(ifaces)
	if primary != nil && primary.MAC != "" {
		found := false
		for _, m := range allMACs {
			if m == primary.MAC {
				found = true
				break
			}
		}
		if !found {
			allMACs = append([]string{primary.MAC}, allMACs...)
		}
	}
	if allMACs == nil {
		allMACs = []string{}
	}

	allIPs := make([]string, 0, len(ifaces))
	seenIP := make(map[string]bool)
	for _, iface := range ifaces {
		if iface.IP != "" && !seenIP[iface.IP] {
			seenIP[iface.IP] = true
			allIPs = append(allIPs, iface.IP)
		}
	}

	primaryIP := "127.0.0.1"
	primaryMAC := ""
	primaryName := ""
	isWired := false
	wolEnabled := false
	if primary != nil {
		primaryIP = primary.IP
		primaryMAC = primary.MAC
		primaryName = primary.Name
		isWired = primary.IsWired
		wolEnabled = primary.IsWired && primary.WoLEnabled
	}

	hostname := getShortHostname()
	machineID := getMachineID(hostname, primaryMAC)
	upd := p.updCache.Get(false, nil)
	services := detectLocalServices()
	if services == nil {
		services = []string{}
	}

	return HostInfo{
		ID:               machineID,
		Name:             hostname,
		IP:               primaryIP,
		MAC:              primaryMAC,
		AllMACs:          allMACs,
		AllIPs:           allIPs,
		Interface:        primaryName,
		IsWired:          isWired,
		WoLEnabled:       wolEnabled,
		OS:               getOSPrettyName(),
		UptimeSec:        getUptimeSeconds(),
		Services:         services,
		AgentPort:        agentPort,
		BroadcastAddrs:   collectBroadcasts(ifaces),
		UpdatesAvailable: upd.UpdatesAvailable,
		UpdatesSummary:   upd.UpdatesSummary,
		RebootRequired:   upd.RebootRequired,
	}
}

func (p *systemProvider) GetBroadcastAddresses() []string {
	return collectBroadcasts(getNetworkInterfaces())
}

func collectBroadcasts(ifaces []NetInterface) []string {
	addrs := make([]string, 0, len(ifaces)+1)
	seen := make(map[string]bool)
	for _, iface := range ifaces {
		if iface.Broadcast != "" && !seen[iface.Broadcast] {
			seen[iface.Broadcast] = true
			addrs = append(addrs, iface.Broadcast)
		}
	}
	if !seen["255.255.255.255"] {
		addrs = append(addrs, "255.255.255.255")
	}
	return addrs
}

func hashPeerID(raw string) string {
	sum := sha256.Sum256([]byte(raw))
	return hex.EncodeToString(sum[:])[:16]
}

func ipv4Broadcast(ip net.IP, prefixLen int) string {
	ip4 := ip.To4()
	if ip4 == nil || prefixLen < 0 || prefixLen > 32 {
		return "255.255.255.255"
	}
	mask := net.CIDRMask(prefixLen, 32)
	bcast := make(net.IP, 4)
	for i := 0; i < 4; i++ {
		bcast[i] = ip4[i] | ^mask[i]
	}
	return bcast.String()
}

// FormatWindowsOSName formats Windows registry version fields into a clean OS display name,
// correcting Windows 11's well-known "Windows 10 ..." ProductName registry string for build >= 22000.
func FormatWindowsOSName(productName, currentBuild, displayVersion string) string {
	name := strings.TrimSpace(productName)
	if name == "" {
		return "Windows"
	}
	if buildNum, err := strconv.Atoi(strings.TrimSpace(currentBuild)); err == nil && buildNum >= 22000 {
		if strings.HasPrefix(name, "Windows 10 ") {
			name = "Windows 11 " + strings.TrimPrefix(name, "Windows 10 ")
		} else if name == "Windows 10" {
			name = "Windows 11"
		}
	}
	if dv := strings.TrimSpace(displayVersion); dv != "" {
		return name + " (" + dv + ")"
	}
	return name
}

var virtualKeywords = []string{
	"hyper-v",
	"vethernet",
	"wsl",
	"docker",
	"vmware",
	"virtualbox",
	"vbox",
	"tailscale",
	"wireguard",
	"zerotier",
	"openvpn",
	"tap-windows",
	"wintun",
	"bluetooth",
	"loopback",
	"teredo",
	"isatap",
	"npcap",
	"km-test",
	"virtual",
}

// IsVirtualAdapter returns true if adapter name or description matches known virtual/VPN/Bluetooth NICs.
func IsVirtualAdapter(name, description string) bool {
	combined := strings.ToLower(name + " " + description)
	for _, kw := range virtualKeywords {
		if strings.Contains(combined, kw) {
			return true
		}
	}
	return false
}

func interfaceTier(iface NetInterface) int {
	if iface.IsWired && !iface.IsVirtual {
		return 0
	}
	if !iface.IsVirtual {
		return 1
	}
	return 2
}

func sortInterfaces(ifaces []NetInterface) {
	sort.SliceStable(ifaces, func(i, j int) bool {
		ti, tj := interfaceTier(ifaces[i]), interfaceTier(ifaces[j])
		if ti != tj {
			return ti < tj
		}
		return ifaces[i].Name < ifaces[j].Name
	})
}
