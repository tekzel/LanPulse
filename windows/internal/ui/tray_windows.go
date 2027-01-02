//go:build windows

package ui

import (
	"fmt"
	"math"
	"time"
	"unsafe"

	"github.com/tekzel/LanPulse/windows/internal/agent"
	"github.com/tekzel/LanPulse/windows/internal/updater"
	"golang.org/x/sys/windows"
)

const (
	wmTrayIcon = wmApp + 10

	nimAdd        = 0x00000000
	nimModify     = 0x00000001
	nimDelete     = 0x00000002
	nimSetVersion = 0x00000004

	nifMessage = 0x00000001
	nifIcon    = 0x00000002
	nifTip     = 0x00000004
	nifInfo    = 0x00000010

	niifInfo    = 0x00000001
	niifWarning = 0x00000002

	wmLButtonUp     = 0x0202
	wmLButtonDblClk = 0x0203
	wmRButtonUp     = 0x0205
	wmContextMenu   = 0x007B

	menuIDHeader      = 4001
	menuIDCancelSleep = 4002
	menuIDOpenStatus  = 4003
	menuIDUpdate      = 4004
	menuIDCheckUpdate = 4005
	menuIDSettings    = 4006
	menuIDQuit        = 4007
)

type notifyIconDataW struct {
	CbSize           uint32
	Hwnd             windows.Handle
	UID              uint32
	UFlags           uint32
	UCallbackMessage uint32
	HIcon            windows.Handle
	SzTip            [128]uint16
	DwState          uint32
	DwStateMask      uint32
	SzInfo           [256]uint16
	UVersion         uint32
	SzInfoTitle      [64]uint16
	DwInfoFlags      uint32
	GuidItem         windows.GUID
	HBalloonIcon     windows.Handle
}

type trayController struct {
	hwnd         windows.Handle
	normalIcon   windows.Handle
	urgentIcon   windows.Handle
	added        bool
	showingAlert bool
}

func newTrayController(hwnd windows.Handle) *trayController {
	return &trayController{
		hwnd:       hwnd,
		normalIcon: createHIconFromRGBA(32, false),
		urgentIcon: createHIconFromRGBA(32, true),
	}
}

func (t *trayController) add(tooltip string) {
	var nid notifyIconDataW
	nid.CbSize = uint32(unsafe.Sizeof(nid))
	nid.Hwnd = t.hwnd
	nid.UID = 1
	nid.UFlags = nifMessage | nifIcon | nifTip
	nid.UCallbackMessage = wmTrayIcon
	nid.HIcon = t.normalIcon
	copyUTF16(nid.SzTip[:], tooltip)
	_, _, _ = procShellNotifyIconW.Call(nimAdd, uintptr(unsafe.Pointer(&nid)))
	t.added = true
}

func (t *trayController) update(snap agent.Snapshot) {
	if !t.added {
		return
	}
	hasSoon := snap.State == "sleeping_soon"
	icon := t.normalIcon
	if hasSoon {
		icon = t.urgentIcon
	}
	t.showingAlert = hasSoon

	name := snap.Name
	if name == "" {
		name = "this PC"
	}
	var tip string
	if hasSoon {
		rem := remainingCountdown(snap.CountdownUntil)
		tip = fmt.Sprintf("LanPulse Client — %s: Sleeping in %ds! Click to cancel.", name, rem)
	} else {
		pairLbl := "Unpaired"
		if snap.Paired {
			pairLbl = "Paired"
		}
		tip = fmt.Sprintf("LanPulse Client — %s: %s (%s)", name, stateLabel(snap.State), pairLbl)
	}

	var nid notifyIconDataW
	nid.CbSize = uint32(unsafe.Sizeof(nid))
	nid.Hwnd = t.hwnd
	nid.UID = 1
	nid.UFlags = nifIcon | nifTip
	nid.HIcon = icon
	copyUTF16(nid.SzTip[:], tip)
	_, _, _ = procShellNotifyIconW.Call(nimModify, uintptr(unsafe.Pointer(&nid)))
}

func (t *trayController) notify(title, body string, urgent bool) {
	if !t.added {
		return
	}
	var nid notifyIconDataW
	nid.CbSize = uint32(unsafe.Sizeof(nid))
	nid.Hwnd = t.hwnd
	nid.UID = 1
	nid.UFlags = nifInfo
	copyUTF16(nid.SzInfoTitle[:], title)
	copyUTF16(nid.SzInfo[:], body)
	if urgent {
		nid.DwInfoFlags = niifWarning
	} else {
		nid.DwInfoFlags = niifInfo
	}
	_, _, _ = procShellNotifyIconW.Call(nimModify, uintptr(unsafe.Pointer(&nid)))
}

func (t *trayController) showMenu(snap agent.Snapshot, pendingUpdate *updater.UpdateInfo) {
	hMenu, _, _ := procCreatePopupMenu.Call()
	if hMenu == 0 {
		return
	}
	defer procDestroyMenu.Call(hMenu)

	name := snap.Name
	if name == "" {
		name = "this PC"
	}
	hasSoon := snap.State == "sleeping_soon"
	stLbl := stateLabel(snap.State)
	rem := 0
	if hasSoon {
		rem = remainingCountdown(snap.CountdownUntil)
		stLbl = fmt.Sprintf("Sleeping in %ds", rem)
	}

	appendMenuItem(hMenu, mfString|mfGrayed|mfDisabled, menuIDHeader, fmt.Sprintf("%s  [%s]", name, stLbl))
	if hasSoon {
		appendMenuItem(hMenu, mfString, menuIDCancelSleep, fmt.Sprintf("Cancel Sleep (%ds)", rem))
	}
	appendMenuItem(hMenu, mfSeparator, 0, "")
	appendMenuItem(hMenu, mfString, menuIDOpenStatus, "Client Status")
	appendMenuItem(hMenu, mfSeparator, 0, "")
	if pendingUpdate != nil {
		appendMenuItem(hMenu, mfString, menuIDUpdate, fmt.Sprintf("Update to v%s…", pendingUpdate.Latest))
	} else {
		appendMenuItem(hMenu, mfString, menuIDCheckUpdate, "Check for Updates")
	}
	appendMenuItem(hMenu, mfString, menuIDSettings, "Settings…")
	appendMenuItem(hMenu, mfString, menuIDQuit, "Quit LanPulse")

	var pt point
	_, _, _ = procGetCursorPos.Call(uintptr(unsafe.Pointer(&pt)))
	_, _, _ = procSetForegroundWindow.Call(uintptr(t.hwnd))
	_, _, _ = procTrackPopupMenu.Call(
		hMenu,
		tpmLeftAlign|tpmBottomAlign|tpmRightButton,
		uintptr(pt.X),
		uintptr(pt.Y),
		0,
		uintptr(t.hwnd),
		0,
	)
}

func (t *trayController) remove() {
	if t.added {
		var nid notifyIconDataW
		nid.CbSize = uint32(unsafe.Sizeof(nid))
		nid.Hwnd = t.hwnd
		nid.UID = 1
		_, _, _ = procShellNotifyIconW.Call(nimDelete, uintptr(unsafe.Pointer(&nid)))
		t.added = false
	}
	if t.normalIcon != 0 {
		_, _, _ = procDestroyIcon.Call(uintptr(t.normalIcon))
		t.normalIcon = 0
	}
	if t.urgentIcon != 0 {
		_, _, _ = procDestroyIcon.Call(uintptr(t.urgentIcon))
		t.urgentIcon = 0
	}
}

func appendMenuItem(hMenu uintptr, flags uintptr, id uintptr, label string) {
	if flags == mfSeparator {
		_, _, _ = procAppendMenuW.Call(hMenu, mfSeparator, 0, 0)
		return
	}
	_, _, _ = procAppendMenuW.Call(hMenu, flags, id, uintptr(unsafe.Pointer(utf16Ptr(label))))
}

func copyUTF16(dst []uint16, s string) {
	u16, err := windows.UTF16FromString(s)
	if err != nil {
		return
	}
	n := len(u16)
	if n > len(dst) {
		n = len(dst)
	}
	copy(dst[:n], u16[:n])
	if len(dst) > 0 {
		dst[len(dst)-1] = 0
	}
}

func remainingCountdown(countdownUntil float64) int {
	if countdownUntil <= 0 {
		return 0
	}
	rem := int(math.Round(countdownUntil - float64(time.Now().UnixNano())/1e9))
	if rem < 0 {
		return 0
	}
	return rem
}
