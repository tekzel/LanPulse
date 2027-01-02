//go:build windows

package netinfo

import (
	"fmt"
	"net"
	"os"
	"runtime"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"

	"github.com/go-ole/go-ole"
	"github.com/go-ole/go-ole/oleutil"
	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

var (
	modKernel32             = windows.NewLazySystemDLL("kernel32.dll")
	procGetTickCount64      = modKernel32.NewProc("GetTickCount64")
	modIphlpapi             = windows.NewLazySystemDLL("iphlpapi.dll")
	procGetExtendedTcpTable = modIphlpapi.NewProc("GetExtendedTcpTable")
	modNetapi32             = windows.NewLazySystemDLL("netapi32.dll")
	procNetShareEnum        = modNetapi32.NewProc("NetShareEnum")
	procNetApiBufferFree    = modNetapi32.NewProc("NetApiBufferFree")

	smbFWCacheMu    sync.Mutex
	smbFWCacheVal   bool
	smbFWCacheUntil time.Time
)

const (
	ifTypeEthernetCSMACD   = 6
	ifTypeIEEE80211        = 71
	ifOperStatusUp         = 1
	tcpTableOwnerPIDListen = 3
	mibTCPStateListen      = 2
	smbFWCacheTTL          = 60 * time.Second
)

func getShortHostname() string {
	h, err := os.Hostname()
	if err != nil || strings.TrimSpace(h) == "" {
		return "windows-pc"
	}
	return strings.Split(h, ".")[0]
}

func getMachineID(hostname, primaryMAC string) string {
	k, err := registry.OpenKey(registry.LOCAL_MACHINE, `SOFTWARE\Microsoft\Cryptography`, registry.QUERY_VALUE)
	if err == nil {
		defer k.Close()
		if guid, _, err := k.GetStringValue("MachineGuid"); err == nil {
			guid = strings.TrimSpace(guid)
			if guid != "" {
				return hashPeerID(guid)
			}
		}
	}
	return hashPeerID(hostname + ":" + primaryMAC)
}

func getOSPrettyName() string {
	k, err := registry.OpenKey(registry.LOCAL_MACHINE, `SOFTWARE\Microsoft\Windows NT\CurrentVersion`, registry.QUERY_VALUE)
	if err != nil {
		return "Windows"
	}
	defer k.Close()
	product, _, _ := k.GetStringValue("ProductName")
	build, _, _ := k.GetStringValue("CurrentBuildNumber")
	displayVer, _, _ := k.GetStringValue("DisplayVersion")
	if displayVer == "" {
		displayVer, _, _ = k.GetStringValue("ReleaseId")
	}
	return FormatWindowsOSName(product, build, displayVer)
}

func getUptimeSeconds() int64 {
	r1, _, _ := procGetTickCount64.Call()
	return int64(uint64(r1) / 1000)
}

func formatMACBytes(addr []byte) string {
	if len(addr) < 6 {
		return ""
	}
	allZero := true
	for i := 0; i < 6; i++ {
		if addr[i] != 0 {
			allZero = false
			break
		}
	}
	if allZero {
		return ""
	}
	return fmt.Sprintf("%02x:%02x:%02x:%02x:%02x:%02x", addr[0], addr[1], addr[2], addr[3], addr[4], addr[5])
}

func clampedPhysicalAddr(aa *windows.IpAdapterAddresses) []byte {
	n := int(aa.PhysicalAddressLength)
	if n > len(aa.PhysicalAddress) {
		n = len(aa.PhysicalAddress)
	}
	if n < 0 {
		n = 0
	}
	return aa.PhysicalAddress[:n]
}

func getAllAdaptersRaw() ([]*windows.IpAdapterAddresses, []byte) {
	size := uint32(16384)
	for attempt := 0; attempt < 3; attempt++ {
		buf := make([]byte, size)
		aa := (*windows.IpAdapterAddresses)(unsafe.Pointer(&buf[0]))
		err := windows.GetAdaptersAddresses(
			windows.AF_INET,
			windows.GAA_FLAG_INCLUDE_PREFIX,
			0,
			aa,
			&size,
		)
		if err == nil {
			var list []*windows.IpAdapterAddresses
			for cur := aa; cur != nil; cur = cur.Next {
				list = append(list, cur)
			}
			return list, buf
		}
		if err != windows.ERROR_BUFFER_OVERFLOW {
			return nil, nil
		}
	}
	return nil, nil
}

func getNetworkInterfaces() []NetInterface {
	adapters, keepAlive := getAllAdaptersRaw()
	defer runtime.KeepAlive(keepAlive)

	var out []NetInterface
	for _, aa := range adapters {
		if aa.OperStatus != ifOperStatusUp {
			continue
		}
		name := windows.UTF16PtrToString(aa.FriendlyName)
		desc := windows.UTF16PtrToString(aa.Description)
		adapterGUID := windows.BytePtrToString(aa.AdapterName)
		mac := formatMACBytes(clampedPhysicalAddr(aa))
		isVirtual := IsVirtualAdapter(name, desc)
		isWired := aa.IfType == ifTypeEthernetCSMACD && !isVirtual
		wolReady := false
		if isWired {
			wolReady = checkAdapterWoLReady(adapterGUID)
		}

		for ua := aa.FirstUnicastAddress; ua != nil; ua = ua.Next {
			sa := ua.Address.Sockaddr
			if sa == nil {
				continue
			}
			raw := (*syscall.RawSockaddrAny)(unsafe.Pointer(sa))
			if raw.Addr.Family != windows.AF_INET {
				continue
			}
			sin := (*syscall.RawSockaddrInet4)(unsafe.Pointer(sa))
			ip := net.IPv4(sin.Addr[0], sin.Addr[1], sin.Addr[2], sin.Addr[3])
			if ip.IsLoopback() || ip.IsLinkLocalUnicast() {
				continue
			}
			prefixLen := int(ua.OnLinkPrefixLength)
			if prefixLen <= 0 || prefixLen > 32 {
				prefixLen = 24
			}
			out = append(out, NetInterface{
				Name:        name,
				Description: desc,
				IP:          ip.String(),
				PrefixLen:   prefixLen,
				Broadcast:   ipv4Broadcast(ip, prefixLen),
				MAC:         mac,
				IsWired:     isWired,
				IsVirtual:   isVirtual,
				WoLEnabled:  wolReady,
			})
		}
	}
	sortInterfaces(out)
	return out
}

func getAllPhysicalMACs(activeIfaces []NetInterface) []string {
	adapters, keepAlive := getAllAdaptersRaw()
	defer runtime.KeepAlive(keepAlive)

	var wired, wireless []string
	seen := make(map[string]bool)

	for _, aa := range adapters {
		name := windows.UTF16PtrToString(aa.FriendlyName)
		desc := windows.UTF16PtrToString(aa.Description)
		if IsVirtualAdapter(name, desc) {
			continue
		}
		if aa.IfType != ifTypeEthernetCSMACD && aa.IfType != ifTypeIEEE80211 {
			continue
		}
		mac := formatMACBytes(clampedPhysicalAddr(aa))
		if mac == "" || seen[mac] {
			continue
		}
		seen[mac] = true
		if aa.IfType == ifTypeEthernetCSMACD {
			wired = append(wired, mac)
		} else {
			wireless = append(wireless, mac)
		}
	}

	for _, iface := range activeIfaces {
		if iface.IsVirtual || iface.MAC == "" || seen[iface.MAC] {
			continue
		}
		seen[iface.MAC] = true
		if iface.IsWired {
			wired = append(wired, iface.MAC)
		} else {
			wireless = append(wireless, iface.MAC)
		}
	}

	return append(wired, wireless...)
}

// checkAdapterWoLReady inspects the NIC's network class registry key for Wake-on-Magic-Packet settings.
func checkAdapterWoLReady(netCfgInstanceID string) bool {
	targetGUID := strings.ToLower(strings.TrimSpace(netCfgInstanceID))
	if targetGUID == "" {
		return false
	}
	const classPath = `SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}`
	root, err := registry.OpenKey(registry.LOCAL_MACHINE, classPath, registry.ENUMERATE_SUB_KEYS)
	if err != nil {
		return false
	}
	defer root.Close()

	subkeys, err := root.ReadSubKeyNames(-1)
	if err != nil {
		return false
	}
	for _, sub := range subkeys {
		k, err := registry.OpenKey(root, sub, registry.QUERY_VALUE)
		if err != nil {
			continue
		}
		id, _, err := k.GetStringValue("NetCfgInstanceId")
		if err != nil || strings.ToLower(strings.TrimSpace(id)) != targetGUID {
			_ = k.Close()
			continue
		}
		defer k.Close()

		pnp, _, pnpErr := k.GetIntegerValue("PnPCapabilities")
		magicVal := ""
		for _, prop := range []string{"*WakeOnMagicPacket", "WakeOnMagicPacket", "EnableWakeOnLan", "WakeOnLAN"} {
			if val, _, err := k.GetStringValue(prop); err == nil {
				magicVal = val
				break
			}
			if ival, _, err := k.GetIntegerValue(prop); err == nil {
				if ival != 0 {
					magicVal = "1"
				} else {
					magicVal = "0"
				}
				break
			}
		}
		return EvaluateWoLRegistry(pnpErr == nil, pnp, magicVal)
	}
	return false
}

type mibTCPRowOwnerPID struct {
	State      uint32
	LocalAddr  uint32
	LocalPort  uint32
	RemoteAddr uint32
	RemotePort uint32
	OwningPid  uint32
}

type mibTCP6RowOwnerPID struct {
	LocalAddr     [16]byte
	LocalScopeId  uint32
	LocalPort     uint32
	RemoteAddr    [16]byte
	RemoteScopeId uint32
	RemotePort    uint32
	State         uint32
	OwningPid     uint32
}

func ntohs(p uint32) uint16 {
	return uint16((p&0xff)<<8 | (p&0xff00)>>8)
}

func getListeningTCPPorts() []uint16 {
	var ports []uint16
	ports = append(ports, queryTCPListeners(windows.AF_INET)...)
	ports = append(ports, queryTCPListeners(windows.AF_INET6)...)
	return ports
}

func queryTCPListeners(family uint32) []uint16 {
	var size uint32
	r1, _, _ := procGetExtendedTcpTable.Call(
		0,
		uintptr(unsafe.Pointer(&size)),
		0,
		uintptr(family),
		uintptr(tcpTableOwnerPIDListen),
		0,
	)
	if r1 != uintptr(windows.ERROR_INSUFFICIENT_BUFFER) && r1 != 0 {
		return nil
	}
	if size < 4 {
		return nil
	}
	buf := make([]byte, size+1024)
	bufSize := uint32(len(buf))
	r1, _, _ = procGetExtendedTcpTable.Call(
		uintptr(unsafe.Pointer(&buf[0])),
		uintptr(unsafe.Pointer(&bufSize)),
		0,
		uintptr(family),
		uintptr(tcpTableOwnerPIDListen),
		0,
	)
	if r1 != 0 {
		return nil
	}

	numEntries := *(*uint32)(unsafe.Pointer(&buf[0]))
	var ports []uint16
	if family == windows.AF_INET {
		rowSize := unsafe.Sizeof(mibTCPRowOwnerPID{})
		for i := uint32(0); i < numEntries; i++ {
			off := 4 + uintptr(i)*rowSize
			if off+rowSize > uintptr(len(buf)) {
				break
			}
			row := (*mibTCPRowOwnerPID)(unsafe.Pointer(&buf[off]))
			if row.State == mibTCPStateListen {
				ports = append(ports, ntohs(row.LocalPort))
			}
		}
	} else {
		rowSize := unsafe.Sizeof(mibTCP6RowOwnerPID{})
		for i := uint32(0); i < numEntries; i++ {
			off := 4 + uintptr(i)*rowSize
			if off+rowSize > uintptr(len(buf)) {
				break
			}
			row := (*mibTCP6RowOwnerPID)(unsafe.Pointer(&buf[off]))
			if row.State == mibTCPStateListen {
				ports = append(ports, ntohs(row.LocalPort))
			}
		}
	}
	return ports
}

type shareInfo1 struct {
	Name   *uint16
	Type   uint32
	Remark *uint16
}

func hasNonAdminSMBShare() bool {
	var bufPtr unsafe.Pointer
	var entriesRead uint32
	var totalEntries uint32
	var resumeHandle uint32

	r1, _, _ := procNetShareEnum.Call(
		0, // local server
		1, // level 1 (SHARE_INFO_1)
		uintptr(unsafe.Pointer(&bufPtr)),
		0xFFFFFFFF, // MAX_PREFERRED_LENGTH
		uintptr(unsafe.Pointer(&entriesRead)),
		uintptr(unsafe.Pointer(&totalEntries)),
		uintptr(unsafe.Pointer(&resumeHandle)),
	)
	if bufPtr != nil {
		defer procNetApiBufferFree.Call(uintptr(bufPtr))
	}
	if r1 != 0 && r1 != uintptr(windows.ERROR_MORE_DATA) {
		return false
	}

	entries := unsafe.Slice((*shareInfo1)(bufPtr), entriesRead)
	for i := range entries {
		if entries[i].Name == nil {
			continue
		}
		name := windows.UTF16PtrToString(entries[i].Name)
		if IsNonAdminDiskShare(name, entries[i].Type) {
			return true
		}
	}
	return false
}

// isSMBFirewallAllowedCached caches the Windows Firewall COM evaluation for 60s
// so hot-path heartbeats and power-event broadcasts stay fast and leak-free.
func isSMBFirewallAllowedCached() bool {
	now := time.Now()
	smbFWCacheMu.Lock()
	if now.Before(smbFWCacheUntil) {
		val := smbFWCacheVal
		smbFWCacheMu.Unlock()
		return val
	}
	smbFWCacheMu.Unlock()

	val := isSMBFirewallAllowed()

	smbFWCacheMu.Lock()
	smbFWCacheVal = val
	smbFWCacheUntil = time.Now().Add(smbFWCacheTTL)
	smbFWCacheMu.Unlock()
	return val
}

// isSMBFirewallAllowed queries Windows Firewall COM policy (HNetCfg.FwPolicy2)
// with proper COM VARIANT cleanup and System/LanmanServer + Block-rule evaluation.
func isSMBFirewallAllowed() bool {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()

	err := ole.CoInitializeEx(0, ole.COINIT_MULTITHREADED)
	if err == nil {
		defer ole.CoUninitialize()
	} else if oleErr, ok := err.(*ole.OleError); ok && oleErr.Code() == 1 {
		// S_FALSE (1) still increments COM init refcount and must be paired with CoUninitialize
		defer ole.CoUninitialize()
	} else if oleErr, ok := err.(*ole.OleError); !ok || oleErr.Code() != 0x80010106 {
		return false
	}

	unk, err := oleutil.CreateObject("HNetCfg.FwPolicy2")
	if err != nil || unk == nil {
		return false
	}
	defer unk.Release()

	policy, err := unk.QueryInterface(ole.IID_IDispatch)
	if err != nil || policy == nil {
		return false
	}
	defer policy.Release()

	const (
		profileDomain  = 1
		profilePrivate = 2
		actionAllow    = 1
		dirIn          = 1
	)

	profVar, err := oleutil.GetProperty(policy, "CurrentProfileTypes")
	if err != nil || profVar == nil {
		return false
	}
	activeProfiles := int(profVar.Val)
	_ = profVar.Clear()

	lanProfiles := activeProfiles & (profileDomain | profilePrivate)
	if lanProfiles == 0 {
		return false
	}

	for _, prof := range []int{profilePrivate, profileDomain} {
		if (lanProfiles & prof) == 0 {
			continue
		}
		enabledVar, err := oleutil.GetProperty(policy, "FirewallEnabled", prof)
		if err == nil && enabledVar != nil {
			isEnabled := enabledVar.Val != 0
			_ = enabledVar.Clear()
			if !isEnabled {
				return true
			}
		}
	}

	rulesVar, err := oleutil.GetProperty(policy, "Rules")
	if err != nil || rulesVar == nil {
		return false
	}
	defer rulesVar.Clear()

	rulesDisp := rulesVar.ToIDispatch()
	if rulesDisp == nil {
		return false
	}

	var rules []FirewallRuleInfo
	_ = oleutil.ForEach(rulesDisp, func(v *ole.VARIANT) error {
		defer v.Clear()
		rule := v.ToIDispatch()
		if rule == nil {
			return nil
		}

		enVar, err := oleutil.GetProperty(rule, "Enabled")
		if err != nil || enVar == nil {
			return nil
		}
		en := enVar.Val != 0
		_ = enVar.Clear()
		if !en {
			return nil
		}

		dirVar, err := oleutil.GetProperty(rule, "Direction")
		if err != nil || dirVar == nil {
			return nil
		}
		dir := int(dirVar.Val)
		_ = dirVar.Clear()
		if dir != dirIn {
			return nil
		}

		rpVar, err := oleutil.GetProperty(rule, "Profiles")
		if err != nil || rpVar == nil {
			return nil
		}
		rp := int(rpVar.Val)
		_ = rpVar.Clear()
		if (rp & lanProfiles) == 0 {
			return nil
		}

		protoVar, err := oleutil.GetProperty(rule, "Protocol")
		if err != nil || protoVar == nil {
			return nil
		}
		proto := int(protoVar.Val)
		_ = protoVar.Clear()
		if proto != fwProtoTCP && proto != fwProtoAny {
			return nil
		}

		lpVar, err := oleutil.GetProperty(rule, "LocalPorts")
		if err != nil || lpVar == nil {
			return nil
		}
		lp := lpVar.ToString()
		_ = lpVar.Clear()
		if !portListMatches(lp, 445) {
			return nil
		}

		actVar, err := oleutil.GetProperty(rule, "Action")
		if err != nil || actVar == nil {
			return nil
		}
		act := int(actVar.Val)
		_ = actVar.Clear()

		var appName, svcName string
		if appVar, err := oleutil.GetProperty(rule, "ApplicationName"); err == nil && appVar != nil {
			appName = appVar.ToString()
			_ = appVar.Clear()
		}
		if svcVar, err := oleutil.GetProperty(rule, "ServiceName"); err == nil && svcVar != nil {
			svcName = svcVar.ToString()
			_ = svcVar.Clear()
		}

		rules = append(rules, FirewallRuleInfo{
			Enabled:         true,
			DirectionIn:     true,
			Allow:           act == actionAllow,
			Profiles:        rp,
			Protocol:        proto,
			LocalPorts:      lp,
			ApplicationName: appName,
			ServiceName:     svcName,
		})
		return nil
	})
	return EvaluateSMBFirewallRules(rules, lanProfiles)
}

func detectLocalServices() []string {
	ports := getListeningTCPPorts()
	has445 := false
	for _, p := range ports {
		if p == 445 {
			has445 = true
			break
		}
	}
	smbShare := false
	smbFW := false
	if has445 {
		smbShare = hasNonAdminSMBShare()
		if smbShare {
			smbFW = isSMBFirewallAllowedCached()
		}
	}
	return FilterServices(ports, smbShare, smbFW)
}
