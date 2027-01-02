//go:build windows

package updates

import (
	"runtime"
	"time"

	"github.com/go-ole/go-ole"
	"github.com/go-ole/go-ole/oleutil"
	"golang.org/x/sys/windows/registry"
)

var rebootRegistryKeys = []string{
	`SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending`,
	`SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootInProgress`,
	`SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired`,
}

// IsRebootRequired checks authoritative Windows Update / CBS reboot-pending registry keys.
// Deliberately omits PendingFileRenameOperations to avoid false positives from normal app installs.
func IsRebootRequired() bool {
	for _, subkey := range rebootRegistryKeys {
		k, err := registry.OpenKey(registry.LOCAL_MACHINE, subkey, registry.QUERY_VALUE)
		if err == nil {
			_ = k.Close()
			return true
		}
	}
	return false
}

// ProbePendingUpdates runs an offline/cached Windows Update Agent (WUA) COM search
// and combines it with the Windows reboot-required registry check.
func ProbePendingUpdates() Status {
	rbt := IsRebootRequired()
	wuaCount := probeWindowsUpdateOfflineCount()

	var counts []SourceCount
	if wuaCount > 0 {
		counts = append(counts, SourceCount{Label: "Windows Update", Count: wuaCount})
	}
	return Status{
		UpdatesAvailable: wuaCount,
		UpdatesSummary:   FormatSummary(counts, rbt),
		RebootRequired:   rbt,
		CheckedAt:        time.Now(),
	}
}

func probeWindowsUpdateOfflineCount() int {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()

	if err := ole.CoInitializeEx(0, ole.COINIT_MULTITHREADED); err != nil {
		// S_FALSE (1) or RPC_E_CHANGED_MODE means COM is already initialized on this thread.
		oleErr, ok := err.(*ole.OleError)
		if !ok || (oleErr.Code() != 1 && oleErr.Code() != 0x80010106) {
			return 0
		}
	} else {
		defer ole.CoUninitialize()
	}

	unknown, err := oleutil.CreateObject("Microsoft.Update.Session")
	if err != nil || unknown == nil {
		return 0
	}
	defer unknown.Release()

	session, err := unknown.QueryInterface(ole.IID_IDispatch)
	if err != nil || session == nil {
		return 0
	}
	defer session.Release()

	searcherVar, err := oleutil.CallMethod(session, "CreateUpdateSearcher")
	if err != nil || searcherVar == nil {
		return 0
	}
	defer searcherVar.Clear()

	searcher := searcherVar.ToIDispatch()
	if searcher == nil {
		return 0
	}

	// Offline/cached scan only: never hits remote Microsoft Update servers.
	_, _ = oleutil.PutProperty(searcher, "Online", false)

	resultVar, err := oleutil.CallMethod(searcher, "Search", "IsInstalled=0 and IsHidden=0 and Type='Software'")
	if err != nil || resultVar == nil {
		return 0
	}
	defer resultVar.Clear()

	resultDisp := resultVar.ToIDispatch()
	if resultDisp == nil {
		return 0
	}

	updatesVar, err := oleutil.GetProperty(resultDisp, "Updates")
	if err != nil || updatesVar == nil {
		return 0
	}
	defer updatesVar.Clear()

	updatesDisp := updatesVar.ToIDispatch()
	if updatesDisp == nil {
		return 0
	}

	countVar, err := oleutil.GetProperty(updatesDisp, "Count")
	if err != nil || countVar == nil {
		return 0
	}
	defer countVar.Clear()

	cnt := int(countVar.Val)
	if cnt < 0 {
		return 0
	}
	return cnt
}
