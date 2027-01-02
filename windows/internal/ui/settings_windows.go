//go:build windows

package ui

import (
	"fmt"
	"strings"
	"sync"
	"syscall"
	"unsafe"

	"github.com/tekzel/LanPulse/windows/internal/config"
	"github.com/tekzel/LanPulse/windows/internal/protocol"
	"github.com/tekzel/LanPulse/windows/internal/version"
	"golang.org/x/sys/windows"
)

const (
	setTabGeneral     = 3001
	setTabPairing     = 3002
	setTabNotify      = 3003
	setChkAutostart   = 3010
	setChkAutoUpdate  = 3011
	setBtnCheckNow    = 3012
	setEditPassword   = 3020
	setBtnShowPw      = 3021
	setBtnDerive      = 3022
	setBtnDeriveApply = 3023
	setEditSecret     = 3024
	setBtnShowKey     = 3025
	setBtnGenKey      = 3026
	setBtnCopyKey     = 3027
	setBtnApplyKey    = 3028
	setChkNotify      = 3030
	setChkSleepToast  = 3031
	setChkSleepPopup  = 3032
	setBtnSave        = 3090
	setBtnCancel      = 3091

	wmSetApplyDone = wmApp + 50
)

var (
	settingsClassOnce sync.Once
	settingsClassName = utf16Ptr("LanPulseSettingsDialog")
	activeSettingsDlg *settingsDialog
)

func settingsClassWndProc(hwnd windows.Handle, msg uint32, wParam, lParam uintptr) uintptr {
	if activeSettingsDlg != nil {
		return activeSettingsDlg.wndProc(hwnd, msg, wParam, lParam)
	}
	ret, _, _ := procDefWindowProcW.Call(uintptr(hwnd), uintptr(msg), wParam, lParam)
	return ret
}

func registerSettingsClass() {
	settingsClassOnce.Do(func() {
		cursor, _, _ := procLoadCursorW.Call(0, idcArrow)
		wc := wndClassExW{
			Size:       uint32(unsafe.Sizeof(wndClassExW{})),
			WndProc:    syscall.NewCallback(settingsClassWndProc),
			Instance:   getModuleHandle(),
			Cursor:     windows.Handle(cursor),
			Background: 0, // painted dynamically via WM_PAINT
			ClassName:  settingsClassName,
		}
		_, _, _ = procRegisterClassExW.Call(uintptr(unsafe.Pointer(&wc)))
	})
}

type settingsDialog struct {
	app           *trayApp
	hwnd          windows.Handle
	dpi           int32
	activeTab     int // 0=General, 1=Pairing, 2=Notifications
	bgBrush       windows.Handle
	cardBrush     windows.Handle
	inputBrush    windows.Handle
	fontBody      windows.Handle
	fontBold      windows.Handle
	fontSmall     windows.Handle
	showPw        bool
	showKey       bool
	pairingStatus string

	applyMu   sync.Mutex
	applyBusy bool
	applyErr  error

	btnTabGen, btnTabPair, btnTabNotif windows.Handle
	chkAutostart, chkAutoUpdate        windows.Handle
	btnCheckNow                        windows.Handle
	editPw, btnShowPw                  windows.Handle
	btnDerive, btnDeriveApply          windows.Handle
	editKey, btnShowKey                windows.Handle
	btnGenKey, btnCopyKey, btnApplyKey windows.Handle
	chkNotify, chkSleepToast           windows.Handle
	chkSleepPopup                      windows.Handle
	btnSave, btnCancel                 windows.Handle

	closed bool
}

func openSettingsDialog(app *trayApp) {
	registerSettingsClass()

	dlg := &settingsDialog{
		app:           app,
		dpi:           app.win.dpi,
		activeTab:     0,
		pairingStatus: fmt.Sprintf("Service key file: %s", app.opts.SecretPath),
	}
	dlg.bgBrush = createSolidBrush(colBg)
	dlg.cardBrush = createSolidBrush(colCard)
	dlg.inputBrush = createSolidBrush(colInputBg)
	dlg.fontBody = createSegoeFont(9, false, dlg.dpi)
	dlg.fontBold = createSegoeFont(9, true, dlg.dpi)
	dlg.fontSmall = createSegoeFont(8, false, dlg.dpi)

	activeSettingsDlg = dlg
	defer func() {
		activeSettingsDlg = nil
		_, _, _ = procDeleteObject.Call(uintptr(dlg.bgBrush))
		_, _, _ = procDeleteObject.Call(uintptr(dlg.cardBrush))
		_, _, _ = procDeleteObject.Call(uintptr(dlg.inputBrush))
		_, _, _ = procDeleteObject.Call(uintptr(dlg.fontBody))
		_, _, _ = procDeleteObject.Call(uintptr(dlg.fontBold))
		_, _, _ = procDeleteObject.Call(uintptr(dlg.fontSmall))
	}()

	w := scaleDPI(520, dlg.dpi)
	h := scaleDPI(420, dlg.dpi)
	hwndRaw, _, _ := procCreateWindowExW.Call(
		wsExDlgModalFrame,
		uintptr(unsafe.Pointer(settingsClassName)),
		uintptr(unsafe.Pointer(utf16Ptr("LanPulse Settings"))),
		wsOverlapped|wsCaption|wsSysMenu|wsClipChildren,
		100, 100, uintptr(w), uintptr(h),
		uintptr(app.win.hwnd), 0, uintptr(getModuleHandle()), 0,
	)
	if hwndRaw == 0 {
		return
	}
	dlg.hwnd = windows.Handle(hwndRaw)
	enableDarkTitleBar(dlg.hwnd)
	centerWindow(dlg.hwnd, w, h)

	dlg.buildControls()
	dlg.switchTab(0)

	_, _, _ = procEnableWindow.Call(uintptr(app.win.hwnd), 0)
	_, _, _ = procShowWindow.Call(uintptr(dlg.hwnd), swShowNormal)
	_, _, _ = procUpdateWindow.Call(uintptr(dlg.hwnd))

	var m msgStruct
	for !dlg.closed {
		r, _, _ := procGetMessageW.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(r) == 0 {
			// Propagate WM_QUIT to outer app message loop instead of swallowing it.
			_, _, _ = procDestroyWindow.Call(uintptr(dlg.hwnd))
			_, _, _ = procPostQuitMessage.Call(m.WParam)
			break
		}
		if int32(r) < 0 {
			break
		}
		handled, _, _ := procIsDialogMessageW.Call(uintptr(dlg.hwnd), uintptr(unsafe.Pointer(&m)))
		if handled == 0 {
			_, _, _ = procTranslateMessage.Call(uintptr(unsafe.Pointer(&m)))
			_, _, _ = procDispatchMessageW.Call(uintptr(unsafe.Pointer(&m)))
		}
	}

	_, _, _ = procEnableWindow.Call(uintptr(app.win.hwnd), 1)
	_, _, _ = procSetForegroundWindow.Call(uintptr(app.win.hwnd))
}

func (d *settingsDialog) s(px int32) int32 { return scaleDPI(px, d.dpi) }

func (d *settingsDialog) makeBtn(id uintptr, label string, x, y, w, h int32) windows.Handle {
	hw, _, _ := procCreateWindowExW.Call(
		0, uintptr(unsafe.Pointer(utf16Ptr("BUTTON"))), uintptr(unsafe.Pointer(utf16Ptr(label))),
		wsChild|wsVisible|wsTabStop|bsOwnerDraw,
		uintptr(d.s(x)), uintptr(d.s(y)), uintptr(d.s(w)), uintptr(d.s(h)),
		uintptr(d.hwnd), id, uintptr(getModuleHandle()), 0,
	)
	return windows.Handle(hw)
}

func (d *settingsDialog) makeCheck(id uintptr, label string, x, y, w, h int32, checked bool) windows.Handle {
	hw, _, _ := procCreateWindowExW.Call(
		0, uintptr(unsafe.Pointer(utf16Ptr("BUTTON"))), uintptr(unsafe.Pointer(utf16Ptr(label))),
		wsChild|wsVisible|wsTabStop|bsAutoCheckBox,
		uintptr(d.s(x)), uintptr(d.s(y)), uintptr(d.s(w)), uintptr(d.s(h)),
		uintptr(d.hwnd), id, uintptr(getModuleHandle()), 0,
	)
	_, _, _ = procSendMessageW.Call(hw, wmSetFont, uintptr(d.fontBody), 1)
	if checked {
		_, _, _ = procSendMessageW.Call(hw, bmSetCheck, bstChecked, 0)
	}
	return windows.Handle(hw)
}

func (d *settingsDialog) makeEdit(id uintptr, x, y, w, h int32, masked bool, initial string) windows.Handle {
	style := uintptr(wsChild | wsVisible | wsTabStop | wsBorder | esAutoHScroll)
	if masked {
		style |= esPassword
	}
	hw, _, _ := procCreateWindowExW.Call(
		0, uintptr(unsafe.Pointer(utf16Ptr("EDIT"))), uintptr(unsafe.Pointer(utf16Ptr(initial))),
		style,
		uintptr(d.s(x)), uintptr(d.s(y)), uintptr(d.s(w)), uintptr(d.s(h)),
		uintptr(d.hwnd), id, uintptr(getModuleHandle()), 0,
	)
	_, _, _ = procSendMessageW.Call(hw, wmSetFont, uintptr(d.fontBody), 1)
	return windows.Handle(hw)
}

func (d *settingsDialog) buildControls() {
	cfg := d.app.cfg

	d.btnTabGen = d.makeBtn(setTabGeneral, "General & Updates", 16, 12, 148, 30)
	d.btnTabPair = d.makeBtn(setTabPairing, "Pairing & Security", 172, 12, 152, 30)
	d.btnTabNotif = d.makeBtn(setTabNotify, "Notifications", 332, 12, 120, 30)

	d.chkAutostart = d.makeCheck(setChkAutostart, "Start LanPulse minimized on login (this user)", 24, 68, 440, 24, cfg.Autostart)
	d.chkAutoUpdate = d.makeCheck(setChkAutoUpdate, "Automatically check GitHub Releases for updates", 24, 102, 440, 24, cfg.CheckUpdatesEnabled)
	d.btnCheckNow = d.makeBtn(setBtnCheckNow, "Check Now", 140, 146, 110, 28)

	d.editPw = d.makeEdit(setEditPassword, 24, 106, 370, 26, true, "")
	d.btnShowPw = d.makeBtn(setBtnShowPw, "Show", 402, 105, 76, 28)
	d.btnDerive = d.makeBtn(setBtnDerive, "Derive Key", 24, 140, 100, 28)
	d.btnDeriveApply = d.makeBtn(setBtnDeriveApply, "Derive & Apply to Service…", 132, 140, 196, 28)

	currentKey := config.ReadSecretFile(d.app.opts.SecretPath)
	d.editKey = d.makeEdit(setEditSecret, 24, 212, 370, 26, true, currentKey)
	d.btnShowKey = d.makeBtn(setBtnShowKey, "Show", 402, 211, 76, 28)
	d.btnGenKey = d.makeBtn(setBtnGenKey, "Generate Random Key", 24, 246, 156, 28)
	d.btnCopyKey = d.makeBtn(setBtnCopyKey, "Copy Key", 188, 246, 92, 28)
	d.btnApplyKey = d.makeBtn(setBtnApplyKey, "Apply to Service…", 288, 246, 140, 28)

	d.chkNotify = d.makeCheck(setChkNotify, "Enable Windows tray notifications", 24, 68, 440, 24, cfg.NotifyEnabled)
	d.chkSleepToast = d.makeCheck(setChkSleepToast, "Urgent notification when remote Sleep countdown starts", 24, 102, 440, 24, cfg.NotifyOnSleepWarning)
	d.chkSleepPopup = d.makeCheck(setChkSleepPopup, "Pop up Client Status window with Cancel Sleep banner", 24, 136, 440, 24, cfg.PopupOnSleepWarning)

	d.btnSave = d.makeBtn(setBtnSave, "Save", 312, 338, 86, 30)
	d.btnCancel = d.makeBtn(setBtnCancel, "Cancel", 406, 338, 86, 30)
}

func showControls(show bool, handles ...windows.Handle) {
	cmd := uintptr(swHide)
	if show {
		cmd = swShowNormal
	}
	for _, h := range handles {
		_, _, _ = procShowWindow.Call(uintptr(h), cmd)
	}
}

func (d *settingsDialog) switchTab(tab int) {
	d.activeTab = tab
	showControls(tab == 0, d.chkAutostart, d.chkAutoUpdate, d.btnCheckNow)
	showControls(tab == 1, d.editPw, d.btnShowPw, d.btnDerive, d.btnDeriveApply, d.editKey, d.btnShowKey, d.btnGenKey, d.btnCopyKey, d.btnApplyKey)
	showControls(tab == 2, d.chkNotify, d.chkSleepToast, d.chkSleepPopup)
	_, _, _ = procInvalidateRect.Call(uintptr(d.hwnd), 0, 1)
}

func (d *settingsDialog) isChecked(h windows.Handle) bool {
	v, _, _ := procSendMessageW.Call(uintptr(h), bmGetCheck, 0, 0)
	return v == bstChecked
}

func (d *settingsDialog) saveAndClose() {
	cfg := d.app.cfg
	cfg.Autostart = d.isChecked(d.chkAutostart)
	cfg.CheckUpdatesEnabled = d.isChecked(d.chkAutoUpdate)
	cfg.NotifyEnabled = d.isChecked(d.chkNotify)
	cfg.NotifyOnSleepWarning = d.isChecked(d.chkSleepToast)
	cfg.PopupOnSleepWarning = d.isChecked(d.chkSleepPopup)
	cfg.Clamp()
	if err := config.Save(d.app.opts.ConfigPath, cfg); err != nil {
		showMessageBox(d.hwnd, "LanPulse Settings", fmt.Sprintf("Failed to save settings: %v", err), mbOK|mbIconError)
		return
	}
	d.app.cfg = cfg
	d.app.win.setStatusMessage("Settings saved.")
	d.closed = true
	_, _, _ = procDestroyWindow.Call(uintptr(d.hwnd))
}

func (d *settingsDialog) applyKeyToService(key string) {
	d.applyMu.Lock()
	if d.applyBusy {
		d.applyMu.Unlock()
		return
	}
	d.applyMu.Unlock()

	cleaned := strings.TrimSpace(key)
	if cleaned == "" {
		showMessageBox(d.hwnd, "LanPulse Pairing", "Cluster key cannot be empty.", mbOK|mbIconWarning)
		return
	}
	if d.app.opts.ApplyKeyElevated == nil {
		showMessageBox(d.hwnd, "LanPulse Pairing", "Key elevation helper is not configured.", mbOK|mbIconError)
		return
	}

	d.applyMu.Lock()
	d.applyBusy = true
	d.applyErr = nil
	d.applyMu.Unlock()

	d.pairingStatus = "Waiting for administrator approval…"
	_, _, _ = procEnableWindow.Call(uintptr(d.btnApplyKey), 0)
	_, _, _ = procEnableWindow.Call(uintptr(d.btnDeriveApply), 0)
	_, _, _ = procInvalidateRect.Call(uintptr(d.hwnd), 0, 1)

	hwnd := d.hwnd
	go func() {
		err := d.app.opts.ApplyKeyElevated(cleaned)
		d.applyMu.Lock()
		d.applyErr = err
		d.applyBusy = false
		d.applyMu.Unlock()
		_, _, _ = procPostMessageW.Call(uintptr(hwnd), wmSetApplyDone, 0, 0)
	}()
}

func (d *settingsDialog) paint(hdc windows.Handle) {
	var cr rect
	_, _, _ = procGetClientRect.Call(uintptr(d.hwnd), uintptr(unsafe.Pointer(&cr)))
	_, _, _ = procFillRect.Call(uintptr(hdc), uintptr(unsafe.Pointer(&cr)), uintptr(d.bgBrush))

	rPanel := rect{Left: d.s(14), Top: d.s(50), Right: cr.Right - d.s(14), Bottom: d.s(326)}
	fillRoundedCard(hdc, rPanel, d.s(10), colCard, colBorder)

	switch d.activeTab {
	case 0:
		rVer := rect{Left: d.s(24), Top: d.s(150), Right: d.s(136), Bottom: d.s(174)}
		drawText(hdc, fmt.Sprintf("Version: v%s", version.Version), &rVer, colSubtext, d.fontBold, dtLeft|dtVCenter|dtSingleLine)
		rHint := rect{Left: d.s(24), Top: d.s(194), Right: rPanel.Right - d.s(16), Bottom: d.s(260)}
		drawText(hdc, "Unchecking login autostart opts out your Windows user account without affecting other users or the background LanPulseAgent service.", &rHint, colMuted, d.fontSmall, dtLeft|dtWordBreak)

	case 1:
		rIntro := rect{Left: d.s(24), Top: d.s(58), Right: rPanel.Right - d.s(16), Bottom: d.s(86)}
		drawText(hdc, "Enter the same Pairing Password used on your Linux LanPulse server to derive the identical 256-bit cluster key.", &rIntro, colSubtext, d.fontSmall, dtLeft|dtWordBreak)
		rPwLbl := rect{Left: d.s(24), Top: d.s(88), Right: d.s(300), Bottom: d.s(104)}
		drawText(hdc, "Pairing Password (never saved to disk):", &rPwLbl, colText, d.fontBold, dtLeft|dtVCenter|dtSingleLine)
		rKeyLbl := rect{Left: d.s(24), Top: d.s(190), Right: d.s(300), Bottom: d.s(208)}
		drawText(hdc, "Derived / Raw Cluster Key:", &rKeyLbl, colText, d.fontBold, dtLeft|dtVCenter|dtSingleLine)
		rStat := rect{Left: d.s(24), Top: d.s(290), Right: rPanel.Right - d.s(16), Bottom: d.s(318)}
		drawText(hdc, d.pairingStatus, &rStat, colSubtext, d.fontSmall, dtLeft|dtVCenter|dtSingleLine|dtEndEllipsis)

	case 2:
		rNote := rect{Left: d.s(24), Top: d.s(182), Right: rPanel.Right - d.s(16), Bottom: d.s(240)}
		drawText(hdc, "When remote Sleep countdown starts, LanPulse can display a Windows tray notification and bring the Client Status window to the foreground with a Cancel Sleep button.", &rNote, colMuted, d.fontSmall, dtLeft|dtWordBreak)
	}
}

func (d *settingsDialog) wndProc(hwnd windows.Handle, msg uint32, wParam, lParam uintptr) uintptr {
	switch msg {
	case wmEraseBkgnd:
		return 1

	case wmPaint:
		var ps paintStruct
		hdc, _, _ := procBeginPaint.Call(uintptr(hwnd), uintptr(unsafe.Pointer(&ps)))
		if hdc != 0 {
			d.paint(windows.Handle(hdc))
			_, _, _ = procEndPaint.Call(uintptr(hwnd), uintptr(unsafe.Pointer(&ps)))
		}
		return 0

	case wmSetApplyDone:
		_, _, _ = procEnableWindow.Call(uintptr(d.btnApplyKey), 1)
		_, _, _ = procEnableWindow.Call(uintptr(d.btnDeriveApply), 1)
		d.applyMu.Lock()
		err := d.applyErr
		d.applyMu.Unlock()
		if err != nil {
			d.pairingStatus = "Key update failed or cancelled."
			_, _, _ = procInvalidateRect.Call(uintptr(hwnd), 0, 1)
			showMessageBox(hwnd, "LanPulse Pairing", fmt.Sprintf("Could not apply key to LanPulseAgent service:\n%v", err), mbOK|mbIconError)
		} else {
			d.pairingStatus = "Key applied to LanPulseAgent service and reloaded."
			d.app.win.setStatusMessage("Pairing key updated on LanPulseAgent.")
			_, _, _ = procInvalidateRect.Call(uintptr(hwnd), 0, 1)
		}
		return 0

	case wmCtlColorStatic, wmCtlColorBtn:
		_, _, _ = procSetTextColor.Call(wParam, uintptr(colText))
		_, _, _ = procSetBkColor.Call(wParam, uintptr(colCard))
		return uintptr(d.cardBrush)

	case wmCtlColorEdit:
		_, _, _ = procSetTextColor.Call(wParam, uintptr(colText))
		_, _, _ = procSetBkColor.Call(wParam, uintptr(colInputBg))
		return uintptr(d.inputBrush)

	case wmDrawItem:
		dis := (*drawItemStruct)(unsafe.Pointer(lParam))
		if dis != nil {
			bg, border, fg := colCard, colBorder, colText
			font := d.fontBody
			switch dis.CtlID {
			case setTabGeneral:
				if d.activeTab == 0 {
					bg, border, font = colBlue, colBlueHover, d.fontBold
				}
			case setTabPairing:
				if d.activeTab == 1 {
					bg, border, font = colBlue, colBlueHover, d.fontBold
				}
			case setTabNotify:
				if d.activeTab == 2 {
					bg, border, font = colBlue, colBlueHover, d.fontBold
				}
			case setBtnSave, setBtnDeriveApply, setBtnApplyKey:
				bg, border, font = colBlue, colBlueHover, d.fontBold
			}
			drawOwnerButton(dis, getControlText(dis.HwndItem), bg, border, fg, font, d.dpi)
			return 1
		}

	case wmCommand:
		if (wParam >> 16) != 0 {
			return 0
		}
		id := uint32(wParam & 0xFFFF)
		switch id {
		case setTabGeneral:
			d.switchTab(0)
		case setTabPairing:
			d.switchTab(1)
		case setTabNotify:
			d.switchTab(2)
		case setBtnCheckNow:
			d.app.checkForUpdates(true)
		case setBtnShowPw:
			d.showPw = !d.showPw
			var ch uintptr = '*'
			if d.showPw {
				ch = 0
				setControlText(d.btnShowPw, "Hide")
			} else {
				setControlText(d.btnShowPw, "Show")
			}
			_, _, _ = procSendMessageW.Call(uintptr(d.editPw), emSetPasswordChar, ch, 0)
			_, _, _ = procInvalidateRect.Call(uintptr(d.editPw), 0, 1)
		case setBtnShowKey:
			d.showKey = !d.showKey
			var ch uintptr = '*'
			if d.showKey {
				ch = 0
				setControlText(d.btnShowKey, "Hide")
			} else {
				setControlText(d.btnShowKey, "Show")
			}
			_, _, _ = procSendMessageW.Call(uintptr(d.editKey), emSetPasswordChar, ch, 0)
			_, _, _ = procInvalidateRect.Call(uintptr(d.editKey), 0, 1)
		case setBtnDerive:
			key, err := protocol.DeriveSecretFromPassword(getControlText(d.editPw))
			if err != nil {
				showMessageBox(d.hwnd, "LanPulse Pairing", err.Error(), mbOK|mbIconWarning)
				return 0
			}
			setControlText(d.editKey, key)
			d.pairingStatus = "Derived 256-bit key. Click 'Apply to Service…' to activate."
			_, _, _ = procInvalidateRect.Call(uintptr(d.hwnd), 0, 1)
		case setBtnDeriveApply:
			key, err := protocol.DeriveSecretFromPassword(getControlText(d.editPw))
			if err != nil {
				showMessageBox(d.hwnd, "LanPulse Pairing", err.Error(), mbOK|mbIconWarning)
				return 0
			}
			setControlText(d.editKey, key)
			d.applyKeyToService(key)
		case setBtnGenKey:
			if key, err := protocol.GenerateSecret(); err == nil {
				setControlText(d.editKey, key)
				d.pairingStatus = "Generated random key. Click 'Apply to Service…' to activate."
				_, _, _ = procInvalidateRect.Call(uintptr(d.hwnd), 0, 1)
			}
		case setBtnCopyKey:
			key := strings.TrimSpace(getControlText(d.editKey))
			if key == "" {
				showMessageBox(d.hwnd, "LanPulse Pairing", "No cluster key to copy.", mbOK|mbIconWarning)
				return 0
			}
			if setClipboardText(d.hwnd, key) {
				d.pairingStatus = "Cluster key copied to clipboard."
				_, _, _ = procInvalidateRect.Call(uintptr(d.hwnd), 0, 1)
			}
		case setBtnApplyKey:
			d.applyKeyToService(getControlText(d.editKey))
		case setBtnSave:
			d.saveAndClose()
		case setBtnCancel:
			d.closed = true
			_, _, _ = procDestroyWindow.Call(uintptr(d.hwnd))
		}
		return 0

	case wmClose:
		d.applyMu.Lock()
		busy := d.applyBusy
		d.applyMu.Unlock()
		if !busy {
			d.closed = true
			_, _, _ = procDestroyWindow.Call(uintptr(hwnd))
		}
		return 0
	}

	ret, _, _ := procDefWindowProcW.Call(uintptr(hwnd), uintptr(msg), wParam, lParam)
	return ret
}
