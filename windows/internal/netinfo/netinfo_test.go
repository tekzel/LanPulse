package netinfo

import (
	"reflect"
	"testing"
)

func TestFilterServicesSMBGating(t *testing.T) {
	// Port 445 listening with only hidden admin shares must NOT advertise smb
	got := FilterServices([]uint16{22, 445, 3389}, false, true)
	want := []string{"rdp", "sftp", "ssh"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("FilterServices(no shares) = %v, want %v", got, want)
	}

	// Port 445 listening with non-admin share but Firewall blocking SMB must NOT advertise smb
	got = FilterServices([]uint16{445}, true, false)
	if len(got) != 0 {
		t.Fatalf("FilterServices(firewall blocked) = %v, want empty", got)
	}

	// Port 445 listening with non-admin share AND Firewall allowing SMB advertises smb
	got = FilterServices([]uint16{445, 5900, 445}, true, true)
	want = []string{"smb", "vnc"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("FilterServices(smb ready) = %v, want %v", got, want)
	}
}

func TestIsNonAdminDiskShare(t *testing.T) {
	const (
		stypeDiskTree = 0x00000000
		stypePrintQ   = 0x00000001
		stypeIPC      = 0x00000003
		stypeSpecial  = 0x80000000
	)
	cases := []struct {
		name  string
		stype uint32
		want  bool
	}{
		{"C$", stypeDiskTree | stypeSpecial, false},
		{"ADMIN$", stypeDiskTree | stypeSpecial, false},
		{"IPC$", stypeIPC | stypeSpecial, false},
		{"print$", stypeDiskTree, false},
		{"LaserJet", stypePrintQ, false},
		{"SharedDocs", stypeDiskTree, true},
		{"Media", stypeDiskTree, true},
		{"", stypeDiskTree, false},
	}
	for _, tc := range cases {
		if got := IsNonAdminDiskShare(tc.name, tc.stype); got != tc.want {
			t.Errorf("IsNonAdminDiskShare(%q, 0x%x) = %v, want %v", tc.name, tc.stype, got, tc.want)
		}
	}
}

func TestFormatWindowsOSName(t *testing.T) {
	cases := []struct {
		product, build, display, want string
	}{
		{"Windows 10 Pro", "22631", "23H2", "Windows 11 Pro (23H2)"},
		{"Windows 10 Home", "26100", "24H2", "Windows 11 Home (24H2)"},
		{"Windows 10 Pro", "19045", "22H2", "Windows 10 Pro (22H2)"},
		{"Windows 11 Enterprise", "22621", "", "Windows 11 Enterprise"},
		{"", "", "", "Windows"},
	}
	for _, tc := range cases {
		if got := FormatWindowsOSName(tc.product, tc.build, tc.display); got != tc.want {
			t.Errorf("FormatWindowsOSName(%q,%q,%q) = %q, want %q", tc.product, tc.build, tc.display, got, tc.want)
		}
	}
}

func TestIsVirtualAdapter(t *testing.T) {
	virtuals := [][2]string{
		{"vEthernet (WSL)", "Hyper-V Virtual Ethernet Adapter"},
		{"Tailscale", "Tailscale Tunnel"},
		{"wg0", "WireGuard Tunnel"},
		{"Bluetooth Network Connection", "Bluetooth Device (Personal Area Network)"},
		{"DockerNAT", "Docker NAT Adapter"},
		{"VMware Network Adapter VMnet8", "VMware Virtual Ethernet Adapter"},
	}
	for _, pair := range virtuals {
		if !IsVirtualAdapter(pair[0], pair[1]) {
			t.Errorf("expected virtual adapter for (%q, %q)", pair[0], pair[1])
		}
	}
	if IsVirtualAdapter("Ethernet", "Intel(R) Ethernet Connection (17) I219-V") {
		t.Error("expected physical Intel Ethernet adapter to be non-virtual")
	}
}

func TestSortInterfacesThreeTierPriority(t *testing.T) {
	ifaces := []NetInterface{
		{Name: "DockerNAT", IP: "172.17.0.1", IsWired: false, IsVirtual: true},
		{Name: "Tailscale", IP: "100.64.0.1", IsWired: false, IsVirtual: true},
		{Name: "Wi-Fi", IP: "192.168.1.55", IsWired: false, IsVirtual: false},
	}
	sortInterfaces(ifaces)
	if ifaces[0].Name != "Wi-Fi" {
		t.Fatalf("expected physical Wi-Fi ahead of virtual adapters, got %q (%+v)", ifaces[0].Name, ifaces)
	}

	ifaces = append(ifaces, NetInterface{Name: "Ethernet 2", IP: "192.168.1.10", IsWired: true, IsVirtual: false})
	sortInterfaces(ifaces)
	if ifaces[0].Name != "Ethernet 2" || ifaces[1].Name != "Wi-Fi" {
		t.Fatalf("expected wired > wifi > virtual, got %+v", ifaces)
	}
}

func TestEvaluateSMBFirewallRules(t *testing.T) {
	// Unrelated app rule with LocalPorts="*" MUST NOT count as SMB allowed (C2)
	chromeRule := FirewallRuleInfo{
		Enabled: true, DirectionIn: true, Allow: true,
		Profiles: 2, Protocol: 6, LocalPorts: "*",
		ApplicationName: `C:\Program Files\Google\Chrome\Application\chrome.exe`,
	}
	if EvaluateSMBFirewallRules([]FirewallRuleInfo{chromeRule}, 2) {
		t.Fatal("unrelated app rule with LocalPorts=* must NOT match SMB")
	}

	// Genuine System/LanmanServer port 445 Allow rule MUST match
	smbAllow := FirewallRuleInfo{
		Enabled: true, DirectionIn: true, Allow: true,
		Profiles: 2, Protocol: 6, LocalPorts: "445",
		ApplicationName: "System",
		ServiceName:     "LanmanServer",
	}
	if !EvaluateSMBFirewallRules([]FirewallRuleInfo{chromeRule, smbAllow}, 2) {
		t.Fatal("expected System/LanmanServer TCP 445 allow rule to match SMB")
	}

	// Explicit Block rule overrides Allow rule
	smbBlock := FirewallRuleInfo{
		Enabled: true, DirectionIn: true, Allow: false,
		Profiles: 2, Protocol: 6, LocalPorts: "445",
	}
	if EvaluateSMBFirewallRules([]FirewallRuleInfo{smbAllow, smbBlock}, 2) {
		t.Fatal("explicit inbound block rule on port 445 must override allow rule")
	}
}

func TestEvaluateWoLRegistry(t *testing.T) {
	// PnPCapabilities 0x110 (wake disabled bit 0x10 set alongside magic-only 0x100) MUST return false (I8)
	if EvaluateWoLRegistry(true, 0x110, "1") {
		t.Fatal("expected PnPCapabilities=0x110 to disable WoL even if *WakeOnMagicPacket=1")
	}
	// PnPCapabilities 0x100 (magic packet only, wake enabled) with *WakeOnMagicPacket=1 -> true
	if !EvaluateWoLRegistry(true, 0x100, "1") {
		t.Fatal("expected PnPCapabilities=0x100 with *WakeOnMagicPacket=1 to report WoL enabled")
	}
	// No PnPCapabilities + *WakeOnMagicPacket=0 -> false
	if EvaluateWoLRegistry(false, 0, "0") {
		t.Fatal("expected *WakeOnMagicPacket=0 to report WoL disabled")
	}
}
