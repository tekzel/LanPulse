//go:build windows

package ui

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"sync"
	"syscall"
	"unsafe"

	"github.com/tekzel/LanPulse/windows/internal/config"
	"github.com/tekzel/LanPulse/windows/internal/updater"
	"golang.org/x/sys/windows"
)

const (
	updBtnInstall = 3501
	updBtnSkip    = 3502
	updBtnLater   = 3503

	wmUpdProgress = wmApp + 40
	wmUpdFinished = wmApp + 41
)

var (
	updateClassOnce sync.Once
	updateClassName = utf16Ptr("LanPulseUpdateDialog")
	activeUpdateDlg *updateDialog
)

func updateClassWndProc(hwnd windows.Handle, msg uint32, wParam, lParam uintptr) uintptr {
	if activeUpdateDlg != nil {
		return activeUpdateDlg.wndProc(hwnd, msg, wParam, lParam)
	}
	ret, _, _ := procDefWindowProcW.Call(uintptr(hwnd), uintptr(msg), wParam, lParam)
	return ret
}

func registerUpdateClass() {
	updateClassOnce.Do(func() {
		cursor, _, _ := procLoadCursorW.Call(0, idcArrow)
		wc := wndClassExW{
			Size:       uint32(unsafe.Sizeof(wndClassExW{})),
			WndProc:    syscall.NewCallback(updateClassWndProc),
			Instance:   getModuleHandle(),
			Cursor:     windows.Handle(cursor),
			Background: 0, // painted dynamically in WM_PAINT
			ClassName:  updateClassName,
		}
		_, _, _ = procRegisterClassExW.Call(uintptr(unsafe.Pointer(&wc)))
	})
}

type updateDialog struct {
	app        *trayApp
	info       updater.UpdateInfo
	hwnd       windows.Handle
	dpi        int32
	bgBrush    windows.Handle
	fontTitle  windows.Handle
	fontBody   windows.Handle
	fontBold   windows.Handle
	btnInstall windows.Handle
	btnSkip    windows.Handle
	btnLater   windows.Handle
	mu         sync.Mutex
	statusLine string
	busy       bool
	errMsg     string
	succeeded  bool
	closed     bool
}

func openUpdateDialog(app *trayApp, info updater.UpdateInfo) {
	registerUpdateClass()

	dlg := &updateDialog{
		app:        app,
		info:       info,
		dpi:        app.win.dpi,
		statusLine: fmt.Sprintf("Ready to download %s and verify SHA-256 checksum.", info.AssetName),
	}
	dlg.bgBrush = createSolidBrush(colBg)
	dlg.fontTitle = createSegoeFont(12, true, dlg.dpi)
	dlg.fontBody = createSegoeFont(9, false, dlg.dpi)
	dlg.fontBold = createSegoeFont(9, true, dlg.dpi)

	activeUpdateDlg = dlg
	defer func() {
		activeUpdateDlg = nil
		_, _, _ = procDeleteObject.Call(uintptr(dlg.bgBrush))
		_, _, _ = procDeleteObject.Call(uintptr(dlg.fontTitle))
		_, _, _ = procDeleteObject.Call(uintptr(dlg.fontBody))
		_, _, _ = procDeleteObject.Call(uintptr(dlg.fontBold))
	}()

	hInst := getModuleHandle()
	w := scaleDPI(460, dlg.dpi)
	h := scaleDPI(240, dlg.dpi)
	hwndRaw, _, _ := procCreateWindowExW.Call(
		wsExDlgModalFrame,
		uintptr(unsafe.Pointer(updateClassName)),
		uintptr(unsafe.Pointer(utf16Ptr("LanPulse Update Available"))),
		wsOverlapped|wsCaption|wsSysMenu|wsClipChildren,
		100, 100, uintptr(w), uintptr(h),
		uintptr(app.win.hwnd), 0, uintptr(hInst), 0,
	)
	if hwndRaw == 0 {
		return
	}
	dlg.hwnd = windows.Handle(hwndRaw)
	enableDarkTitleBar(dlg.hwnd)
	centerWindow(dlg.hwnd, w, h)

	mkBtn := func(id uintptr, label string, x, y, bw, bh int32) windows.Handle {
		hw, _, _ := procCreateWindowExW.Call(
			0, uintptr(unsafe.Pointer(utf16Ptr("BUTTON"))), uintptr(unsafe.Pointer(utf16Ptr(label))),
			wsChild|wsVisible|wsTabStop|bsOwnerDraw,
			uintptr(scaleDPI(x, dlg.dpi)), uintptr(scaleDPI(y, dlg.dpi)),
			uintptr(scaleDPI(bw, dlg.dpi)), uintptr(scaleDPI(bh, dlg.dpi)),
			uintptr(dlg.hwnd), id, uintptr(hInst), 0,
		)
		return windows.Handle(hw)
	}
	dlg.btnInstall = mkBtn(updBtnInstall, "Update Now", 20, 152, 120, 30)
	dlg.btnSkip = mkBtn(updBtnSkip, "Skip Version", 148, 152, 120, 30)
	dlg.btnLater = mkBtn(updBtnLater, "Later", 342, 152, 90, 30)

	_, _, _ = procEnableWindow.Call(uintptr(app.win.hwnd), 0)
	_, _, _ = procShowWindow.Call(uintptr(dlg.hwnd), swShowNormal)
	_, _, _ = procUpdateWindow.Call(uintptr(dlg.hwnd))

	var m msgStruct
	for !dlg.closed {
		r, _, _ := procGetMessageW.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(r) == 0 {
			_, _, _ = procDestroyWindow.Call(uintptr(dlg.hwnd))
			_, _, _ = procPostQuitMessage.Call(m.WParam)
			break
		}
		if int32(r) < 0 {
			break
		}
		_, _, _ = procTranslateMessage.Call(uintptr(unsafe.Pointer(&m)))
		_, _, _ = procDispatchMessageW.Call(uintptr(unsafe.Pointer(&m)))
	}

	_, _, _ = procEnableWindow.Call(uintptr(app.win.hwnd), 1)
	_, _, _ = procSetForegroundWindow.Call(uintptr(app.win.hwnd))

	if dlg.succeeded {
		// Release single-instance mutex and remove old tray icon BEFORE spawning the updated
		// non-elevated tray process so the new instance never hits ERROR_ALREADY_EXISTS (C3).
		app.releaseSingleInstance()
		if exePath, err := os.Executable(); err == nil {
			cmd := exec.Command(exePath, "--tray", "--minimized")
			_ = cmd.Start()
		}
		app.quit()
	}
}

func (d *updateDialog) setProgress(line string) {
	d.mu.Lock()
	d.statusLine = line
	d.mu.Unlock()
	_, _, _ = procPostMessageW.Call(uintptr(d.hwnd), wmUpdProgress, 0, 0)
}

func (d *updateDialog) startInstall() {
	if d.busy {
		return
	}
	d.busy = true
	_, _, _ = procEnableWindow.Call(uintptr(d.btnInstall), 0)
	_, _, _ = procEnableWindow.Call(uintptr(d.btnSkip), 0)
	d.setProgress("Downloading update and verifying SHA-256…")

	go func() {
		stageDir := filepath.Join(os.TempDir(), fmt.Sprintf("LanPulse-update-%s", d.info.Latest))
		staged, err := updater.DownloadAndVerify(context.Background(), nil, d.info, stageDir, func(dl, total int64) {
			if total > 0 {
				pct := int((dl * 100) / total)
				d.setProgress(fmt.Sprintf("Downloading %s… %d%%", d.info.AssetName, pct))
			}
		})
		if err != nil {
			d.mu.Lock()
			d.errMsg = fmt.Sprintf("Download/verification failed: %v", err)
			d.mu.Unlock()
			_, _, _ = procPostMessageW.Call(uintptr(d.hwnd), wmUpdFinished, 0, 0)
			return
		}

		d.setProgress("Checksum verified. Waiting for administrator approval…")
		if d.app.opts.RunElevatedUpdate == nil {
			d.mu.Lock()
			d.errMsg = "Self-update helper is not configured."
			d.mu.Unlock()
			_, _, _ = procPostMessageW.Call(uintptr(d.hwnd), wmUpdFinished, 0, 0)
			return
		}
		if err := d.app.opts.RunElevatedUpdate(staged); err != nil {
			d.mu.Lock()
			d.errMsg = fmt.Sprintf("Update failed: %v", err)
			d.mu.Unlock()
			_, _, _ = procPostMessageW.Call(uintptr(d.hwnd), wmUpdFinished, 0, 0)
			return
		}

		d.mu.Lock()
		d.succeeded = true
		d.mu.Unlock()
		_, _, _ = procPostMessageW.Call(uintptr(d.hwnd), wmUpdFinished, 1, 0)
	}()
}

func (d *updateDialog) paint(hdc windows.Handle) {
	var cr rect
	_, _, _ = procGetClientRect.Call(uintptr(d.hwnd), uintptr(unsafe.Pointer(&cr)))
	_, _, _ = procFillRect.Call(uintptr(hdc), uintptr(unsafe.Pointer(&cr)), uintptr(d.bgBrush))

	pad := scaleDPI(20, d.dpi)
	rHead := rect{Left: pad, Top: scaleDPI(16, d.dpi), Right: cr.Right - pad, Bottom: scaleDPI(44, d.dpi)}
	drawText(hdc, fmt.Sprintf("LanPulse v%s is available", d.info.Latest), &rHead, colText, d.fontTitle, dtLeft|dtVCenter|dtSingleLine)

	rVer := rect{Left: pad, Top: scaleDPI(48, d.dpi), Right: cr.Right - pad, Bottom: scaleDPI(72, d.dpi)}
	drawText(hdc, fmt.Sprintf("Current version: v%s  →  Latest release: v%s", d.info.Current, d.info.Latest), &rVer, colSubtext, d.fontBody, dtLeft|dtVCenter|dtSingleLine)

	d.mu.Lock()
	line := d.statusLine
	d.mu.Unlock()
	rCard := rect{Left: pad, Top: scaleDPI(82, d.dpi), Right: cr.Right - pad, Bottom: scaleDPI(134, d.dpi)}
	fillRoundedCard(hdc, rCard, scaleDPI(8, d.dpi), colCard, colBorder)
	rLine := rect{Left: rCard.Left + scaleDPI(10, d.dpi), Top: rCard.Top + scaleDPI(6, d.dpi), Right: rCard.Right - scaleDPI(10, d.dpi), Bottom: rCard.Bottom - scaleDPI(6, d.dpi)}
	drawText(hdc, line, &rLine, colCyan, d.fontBody, dtLeft|dtVCenter|dtWordBreak)
}

func (d *updateDialog) wndProc(hwnd windows.Handle, msg uint32, wParam, lParam uintptr) uintptr {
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

	case wmUpdProgress:
		_, _, _ = procInvalidateRect.Call(uintptr(hwnd), 0, 1)
		return 0

	case wmUpdFinished:
		d.busy = false
		if wParam == 1 {
			d.closed = true
			_, _, _ = procDestroyWindow.Call(uintptr(hwnd))
			return 0
		}
		d.mu.Lock()
		errText := d.errMsg
		d.mu.Unlock()
		_, _, _ = procEnableWindow.Call(uintptr(d.btnInstall), 1)
		_, _, _ = procEnableWindow.Call(uintptr(d.btnSkip), 1)
		d.setProgress(errText)
		showMessageBox(d.hwnd, "LanPulse Update", errText, mbOK|mbIconError)
		return 0

	case wmDrawItem:
		dis := (*drawItemStruct)(unsafe.Pointer(lParam))
		if dis != nil {
			bg, border, font := colCard, colBorder, d.fontBody
			if dis.CtlID == updBtnInstall {
				bg, border, font = colBlue, colBlueHover, d.fontBold
			}
			drawOwnerButton(dis, getControlText(dis.HwndItem), bg, border, colText, font, d.dpi)
			return 1
		}

	case wmCommand:
		if (wParam >> 16) != 0 {
			return 0
		}
		switch uint32(wParam & 0xFFFF) {
		case updBtnInstall:
			d.startInstall()
		case updBtnSkip:
			d.app.cfg.SkippedVersion = d.info.Latest
			_ = config.Save(d.app.opts.ConfigPath, d.app.cfg)
			d.app.win.setStatusMessage(fmt.Sprintf("Skipped update prompt for v%s.", d.info.Latest))
			d.closed = true
			_, _, _ = procDestroyWindow.Call(uintptr(hwnd))
		case updBtnLater:
			d.closed = true
			_, _, _ = procDestroyWindow.Call(uintptr(hwnd))
		}
		return 0

	case wmClose:
		if !d.busy {
			d.closed = true
			_, _, _ = procDestroyWindow.Call(uintptr(hwnd))
		}
		return 0
	}

	ret, _, _ := procDefWindowProcW.Call(uintptr(hwnd), uintptr(msg), wParam, lParam)
	return ret
}
