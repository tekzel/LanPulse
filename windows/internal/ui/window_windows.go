//go:build windows

package ui

import (
	"fmt"
	"syscall"
	"unsafe"

	"github.com/tekzel/LanPulse/windows/internal/agent"
	"github.com/tekzel/LanPulse/windows/internal/updater"
	"github.com/tekzel/LanPulse/windows/internal/version"
	"golang.org/x/sys/windows"
)

const (
	btnIDSettings    = 2001
	btnIDUpdate      = 2002
	btnIDCancelSleep = 2003
)

type statusWindow struct {
	app           *trayApp
	hwnd          windows.Handle
	dpi           int32
	btnSettings   windows.Handle
	btnUpdate     windows.Handle
	btnCancel     windows.Handle
	fontTitle     windows.Handle
	fontHost      windows.Handle
	fontBody      windows.Handle
	fontBodyBold  windows.Handle
	fontSmall     windows.Handle
	fontPill      windows.Handle
	bgBrush       windows.Handle
	statusMessage string
}

func newStatusWindow(app *trayApp) (*statusWindow, error) {
	sw := &statusWindow{
		app:           app,
		dpi:           96,
		statusMessage: fmt.Sprintf("%s Client v%s ready", version.AppName, version.Version),
	}

	hInst := getModuleHandle()
	className := utf16Ptr("LanPulseClientStatusWindow")
	cursor, _, _ := procLoadCursorW.Call(0, idcArrow)
	appIcon := createHIconFromRGBA(64, false)
	sw.bgBrush = createSolidBrush(colBg)

	wc := wndClassExW{
		Size:       uint32(unsafe.Sizeof(wndClassExW{})),
		WndProc:    syscall.NewCallback(sw.wndProc),
		Instance:   hInst,
		Icon:       appIcon,
		IconSm:     appIcon,
		Cursor:     windows.Handle(cursor),
		Background: sw.bgBrush,
		ClassName:  className,
	}
	_, _, _ = procRegisterClassExW.Call(uintptr(unsafe.Pointer(&wc)))

	title := fmt.Sprintf("%s Client v%s", version.AppName, version.Version)
	style := uintptr(wsOverlapped | wsCaption | wsSysMenu | wsMinimizeBox | wsClipChildren)
	hwndRaw, _, lastErr := procCreateWindowExW.Call(
		wsExAppWindow,
		uintptr(unsafe.Pointer(className)),
		uintptr(unsafe.Pointer(utf16Ptr(title))),
		style,
		100, 100, 480, 430,
		0, 0, uintptr(hInst), 0,
	)
	if hwndRaw == 0 {
		return nil, fmt.Errorf("CreateWindowExW status window failed: %w", lastErr)
	}
	sw.hwnd = windows.Handle(hwndRaw)
	enableDarkTitleBar(sw.hwnd)

	sw.dpi = getDPI(sw.hwnd)
	sw.fontTitle = createSegoeFont(14, true, sw.dpi)
	sw.fontHost = createSegoeFont(12, true, sw.dpi)
	sw.fontBody = createSegoeFont(9, false, sw.dpi)
	sw.fontBodyBold = createSegoeFont(9, true, sw.dpi)
	sw.fontSmall = createSegoeFont(8, false, sw.dpi)
	sw.fontPill = createSegoeFont(8, true, sw.dpi)

	w := scaleDPI(480, sw.dpi)
	h := scaleDPI(435, sw.dpi)
	centerWindow(sw.hwnd, w, h)

	sw.btnSettings = sw.createOwnerBtn(btnIDSettings, "Settings")
	sw.btnUpdate = sw.createOwnerBtn(btnIDUpdate, "Update available")
	sw.btnCancel = sw.createOwnerBtn(btnIDCancelSleep, "Cancel Sleep")
	_, _, _ = procShowWindow.Call(uintptr(sw.btnUpdate), swHide)
	_, _, _ = procShowWindow.Call(uintptr(sw.btnCancel), swHide)

	sw.layoutControls()
	return sw, nil
}

func (sw *statusWindow) createOwnerBtn(id uintptr, label string) windows.Handle {
	h, _, _ := procCreateWindowExW.Call(
		0,
		uintptr(unsafe.Pointer(utf16Ptr("BUTTON"))),
		uintptr(unsafe.Pointer(utf16Ptr(label))),
		wsChild|wsVisible|bsOwnerDraw,
		0, 0, 90, 28,
		uintptr(sw.hwnd),
		id,
		uintptr(getModuleHandle()),
		0,
	)
	return windows.Handle(h)
}

func (sw *statusWindow) layoutControls() {
	var cr rect
	_, _, _ = procGetClientRect.Call(uintptr(sw.hwnd), uintptr(unsafe.Pointer(&cr)))
	cw := cr.Right - cr.Left
	pad := scaleDPI(16, sw.dpi)
	btnH := scaleDPI(30, sw.dpi)
	setW := scaleDPI(78, sw.dpi)
	updW := scaleDPI(128, sw.dpi)

	_, _, _ = procMoveWindow.Call(uintptr(sw.btnSettings), uintptr(cw-pad-setW), uintptr(scaleDPI(16, sw.dpi)), uintptr(setW), uintptr(btnH), 1)
	_, _, _ = procMoveWindow.Call(uintptr(sw.btnUpdate), uintptr(cw-pad-setW-scaleDPI(8, sw.dpi)-updW), uintptr(scaleDPI(16, sw.dpi)), uintptr(updW), uintptr(btnH), 1)

	cancelW := scaleDPI(108, sw.dpi)
	_, _, _ = procMoveWindow.Call(uintptr(sw.btnCancel), uintptr(cw-pad-scaleDPI(10, sw.dpi)-cancelW), uintptr(scaleDPI(74, sw.dpi)), uintptr(cancelW), uintptr(scaleDPI(30, sw.dpi)), 1)
}

func (sw *statusWindow) setStatusMessage(msg string) {
	sw.statusMessage = msg
	sw.repaint()
}

func (sw *statusWindow) refresh(snap agent.Snapshot, pendingUpdate *updater.UpdateInfo) {
	if pendingUpdate != nil {
		setControlText(sw.btnUpdate, fmt.Sprintf("Update to v%s", pendingUpdate.Latest))
		_, _, _ = procShowWindow.Call(uintptr(sw.btnUpdate), swShowNormal)
	} else {
		_, _, _ = procShowWindow.Call(uintptr(sw.btnUpdate), swHide)
	}

	if snap.State == "sleeping_soon" {
		_, _, _ = procShowWindow.Call(uintptr(sw.btnCancel), swShowNormal)
	} else {
		_, _, _ = procShowWindow.Call(uintptr(sw.btnCancel), swHide)
	}

	sw.layoutControls()
	sw.repaint()
}

func (sw *statusWindow) repaint() {
	_, _, _ = procInvalidateRect.Call(uintptr(sw.hwnd), 0, 1)
}

func (sw *statusWindow) showAndFocus(urgent bool) {
	iconic, _, _ := procIsIconic.Call(uintptr(sw.hwnd))
	if iconic != 0 {
		_, _, _ = procShowWindow.Call(uintptr(sw.hwnd), swRestore)
	} else {
		_, _, _ = procShowWindow.Call(uintptr(sw.hwnd), swShowNormal)
	}
	if urgent {
		_, _, _ = procSetWindowPos.Call(uintptr(sw.hwnd), hwndTopmost, 0, 0, 0, 0, swpNoMove|swpNoSize|swpShowWindow)
		_, _, _ = procSetWindowPos.Call(uintptr(sw.hwnd), hwndNoTopmost, 0, 0, 0, 0, swpNoMove|swpNoSize|swpShowWindow)
	}
	_, _, _ = procSetForegroundWindow.Call(uintptr(sw.hwnd))
	sw.repaint()
}

func (sw *statusWindow) isVisible() bool {
	v, _, _ := procIsWindowVisible.Call(uintptr(sw.hwnd))
	return v != 0
}

func (sw *statusWindow) paint(hdc windows.Handle) {
	var cr rect
	_, _, _ = procGetClientRect.Call(uintptr(sw.hwnd), uintptr(unsafe.Pointer(&cr)))
	_, _, _ = procFillRect.Call(uintptr(hdc), uintptr(unsafe.Pointer(&cr)), uintptr(sw.bgBrush))

	snap := sw.app.currentSnapshot()
	pad := scaleDPI(16, sw.dpi)
	cw := cr.Right - cr.Left
	ch := cr.Bottom - cr.Top

	// Header
	rTitle := rect{Left: pad, Top: scaleDPI(12, sw.dpi), Right: cw - scaleDPI(220, sw.dpi), Bottom: scaleDPI(38, sw.dpi)}
	drawText(hdc, fmt.Sprintf("%s Client", version.AppName), &rTitle, colText, sw.fontTitle, dtLeft|dtVCenter|dtSingleLine)

	rSub := rect{Left: pad, Top: scaleDPI(38, sw.dpi), Right: cw - scaleDPI(220, sw.dpi), Bottom: scaleDPI(56, sw.dpi)}
	drawText(hdc, fmt.Sprintf("v%s · Client companion mode", version.Version), &rSub, colSubtext, sw.fontSmall, dtLeft|dtVCenter|dtSingleLine)

	y := scaleDPI(64, sw.dpi)

	// Conditional amber Sleep Countdown banner
	if snap.State == "sleeping_soon" {
		bannerH := scaleDPI(50, sw.dpi)
		rBanner := rect{Left: pad, Top: y, Right: cw - pad, Bottom: y + bannerH}
		fillRoundedCard(hdc, rBanner, scaleDPI(10, sw.dpi), colBannerBg, colAmber)

		rem := remainingCountdown(snap.CountdownUntil)
		req := snap.Requester
		if req == "" {
			req = "server"
		}
		bannerText := fmt.Sprintf("Remote sleep requested by %s — suspending in %ds.", req, rem)
		rText := rect{
			Left:   rBanner.Left + scaleDPI(12, sw.dpi),
			Top:    rBanner.Top + scaleDPI(6, sw.dpi),
			Right:  rBanner.Right - scaleDPI(126, sw.dpi),
			Bottom: rBanner.Bottom - scaleDPI(6, sw.dpi),
		}
		drawText(hdc, bannerText, &rText, colBannerText, sw.fontBodyBold, dtLeft|dtVCenter|dtWordBreak)
		y += bannerH + scaleDPI(12, sw.dpi)
	}

	// Status card
	hasUpdatesRow := snap.UpdatesAvailable > 0 || snap.RebootRequired
	rowCount := int32(6)
	if hasUpdatesRow {
		rowCount = 7
	}
	rowH := scaleDPI(24, sw.dpi)
	cardH := scaleDPI(54, sw.dpi) + rowCount*rowH + scaleDPI(14, sw.dpi)
	rCard := rect{Left: pad, Top: y, Right: cw - pad, Bottom: y + cardH}
	fillRoundedCard(hdc, rCard, scaleDPI(12, sw.dpi), colCard, colBorder)

	// Card top row: colored dot + hostname + state pill
	stCol := stateColor(snap.State)
	dotSz := scaleDPI(12, sw.dpi)
	dotX := rCard.Left + scaleDPI(14, sw.dpi)
	dotY := rCard.Top + scaleDPI(18, sw.dpi)
	dotBr := createSolidBrush(stCol)
	dotPen := createPen(1, stCol)
	oldBr, _, _ := procSelectObject.Call(uintptr(hdc), uintptr(dotBr))
	oldPen, _, _ := procSelectObject.Call(uintptr(hdc), uintptr(dotPen))
	_, _, _ = procEllipse.Call(uintptr(hdc), uintptr(dotX), uintptr(dotY), uintptr(dotX+dotSz), uintptr(dotY+dotSz))
	_, _, _ = procSelectObject.Call(uintptr(hdc), oldBr)
	_, _, _ = procSelectObject.Call(uintptr(hdc), oldPen)
	_, _, _ = procDeleteObject.Call(uintptr(dotBr))
	_, _, _ = procDeleteObject.Call(uintptr(dotPen))

	hostName := snap.Name
	if hostName == "" {
		hostName = "this PC"
	}
	pillText := stateLabel(snap.State)
	if snap.State == "sleeping_soon" {
		pillText = fmt.Sprintf("Sleeping in %ds", remainingCountdown(snap.CountdownUntil))
	}
	pillW := scaleDPI(116, sw.dpi)
	pillH := scaleDPI(22, sw.dpi)
	rPill := rect{
		Left:   rCard.Right - scaleDPI(14, sw.dpi) - pillW,
		Top:    rCard.Top + scaleDPI(13, sw.dpi),
		Right:  rCard.Right - scaleDPI(14, sw.dpi),
		Bottom: rCard.Top + scaleDPI(13, sw.dpi) + pillH,
	}
	fillRoundedCard(hdc, rPill, scaleDPI(10, sw.dpi), colBg, stCol)
	drawText(hdc, pillText, &rPill, stCol, sw.fontPill, dtCenter|dtVCenter|dtSingleLine)

	rHost := rect{
		Left:   dotX + dotSz + scaleDPI(10, sw.dpi),
		Top:    rCard.Top + scaleDPI(11, sw.dpi),
		Right:  rPill.Left - scaleDPI(8, sw.dpi),
		Bottom: rCard.Top + scaleDPI(38, sw.dpi),
	}
	drawText(hdc, hostName, &rHost, colText, sw.fontHost, dtLeft|dtVCenter|dtSingleLine|dtEndEllipsis)

	// Key-value rows inside card
	type kvRow struct {
		key   string
		val   string
		color uint32
	}
	ipVal := nonEmpty(snap.IP, "—")
	macVal := nonEmpty(snap.MAC, "—")
	osVal := nonEmpty(snap.OS, "Windows")

	agentTxt, agentCol := "Not running", colRed
	if snap.ServiceActive {
		agentTxt, agentCol = "Active (LanPulseAgent)", colGreen
	}
	pairTxt, pairCol := "Unpaired (enter password in Settings)", colAmber
	if snap.Paired {
		pairTxt, pairCol = "Paired (cluster key loaded)", colGreen
	}
	wolTxt, wolCol := "Check BIOS/NIC Wake-on-LAN settings", colAmber
	if snap.WoLEnabled {
		wolTxt, wolCol = "Ready (magic packet enabled)", colGreen
	}

	rows := []kvRow{
		{"IP address:", ipVal, colText},
		{"Ethernet MAC:", macVal, colText},
		{"OS:", osVal, colText},
		{"System agent:", agentTxt, agentCol},
		{"Pairing:", pairTxt, pairCol},
		{"Wake-on-LAN:", wolTxt, wolCol},
	}
	if hasUpdatesRow {
		updTxt := snap.UpdatesSummary
		if updTxt == "" {
			updTxt = "Pending Windows updates"
		}
		rows = append(rows, kvRow{"Updates:", updTxt, colCyan})
	}

	labelW := scaleDPI(112, sw.dpi)
	ry := rCard.Top + scaleDPI(48, sw.dpi)
	for _, row := range rows {
		rKey := rect{Left: rCard.Left + scaleDPI(14, sw.dpi), Top: ry, Right: rCard.Left + scaleDPI(14, sw.dpi) + labelW, Bottom: ry + rowH}
		rVal := rect{Left: rKey.Right + scaleDPI(6, sw.dpi), Top: ry, Right: rCard.Right - scaleDPI(14, sw.dpi), Bottom: ry + rowH}
		drawText(hdc, row.key, &rKey, colSubtext, sw.fontBody, dtLeft|dtVCenter|dtSingleLine)
		drawText(hdc, row.val, &rVal, row.color, sw.fontBody, dtLeft|dtVCenter|dtSingleLine|dtEndEllipsis)
		ry += rowH
	}

	// Footer explanatory note
	statusBarH := scaleDPI(26, sw.dpi)
	rNote := rect{
		Left:   pad,
		Top:    rCard.Bottom + scaleDPI(10, sw.dpi),
		Right:  cw - pad,
		Bottom: ch - statusBarH - scaleDPI(6, sw.dpi),
	}
	if rNote.Bottom > rNote.Top+scaleDPI(16, sw.dpi) {
		drawText(
			hdc,
			"This PC is in Client mode — it reports its power state to your LanPulse server and alerts you before remote sleep so you can cancel if needed.",
			&rNote,
			colMuted,
			sw.fontSmall,
			dtLeft|dtWordBreak,
		)
	}

	// Status bar
	rBar := rect{Left: 0, Top: ch - statusBarH, Right: cw, Bottom: ch}
	barBr := createSolidBrush(colStatusBar)
	_, _, _ = procFillRect.Call(uintptr(hdc), uintptr(unsafe.Pointer(&rBar)), uintptr(barBr))
	_, _, _ = procDeleteObject.Call(uintptr(barBr))
	rBarText := rect{Left: pad, Top: rBar.Top, Right: cw - pad, Bottom: rBar.Bottom}
	drawText(hdc, sw.statusMessage, &rBarText, colSubtext, sw.fontSmall, dtLeft|dtVCenter|dtSingleLine|dtEndEllipsis)
}

func (sw *statusWindow) wndProc(hwnd windows.Handle, msg uint32, wParam, lParam uintptr) uintptr {
	switch msg {
	case sw.app.msgShowWindow:
		sw.showAndFocus(false)
		return 0

	case sw.app.msgQuitApp:
		sw.app.quit()
		return 0

	case sw.app.msgTaskbarCreated:
		if sw.app.msgTaskbarCreated != 0 && sw.app.tray != nil {
			sw.app.tray.added = false
			sw.app.tray.add(fmt.Sprintf("%s Client v%s", version.AppName, version.Version))
			sw.app.tray.update(sw.app.currentSnapshot())
		}
		return 0

	case wmAppSnapUpdate:
		sw.app.handleSnapshotEvent()
		return 0

	case wmAppUpdateCheckDone:
		sw.app.handleUpdateCheckEvent()
		return 0

	case wmAppStatusMsg:
		sw.app.handleStatusMessageEvent()
		return 0

	case wmTimer:
		sw.app.handleTimer(wParam)
		return 0

	case wmTrayIcon:
		const ninBalloonUserClick = 0x0405
		switch uint32(lParam & 0xFFFF) {
		case wmLButtonUp, wmLButtonDblClk, ninBalloonUserClick:
			sw.showAndFocus(false)
		case wmRButtonUp, wmContextMenu:
			sw.app.tray.showMenu(sw.app.currentSnapshot(), sw.app.currentPendingUpdate())
		}
		return 0

	case wmSize:
		sw.layoutControls()
		return 0

	case wmPaint:
		var ps paintStruct
		hdc, _, _ := procBeginPaint.Call(uintptr(hwnd), uintptr(unsafe.Pointer(&ps)))
		if hdc != 0 {
			sw.paint(windows.Handle(hdc))
			_, _, _ = procEndPaint.Call(uintptr(hwnd), uintptr(unsafe.Pointer(&ps)))
		}
		return 0

	case wmDrawItem:
		dis := (*drawItemStruct)(unsafe.Pointer(lParam))
		if dis != nil {
			switch dis.CtlID {
			case btnIDSettings:
				drawOwnerButton(dis, "Settings", colCard, colBorder, colText, sw.fontBody, sw.dpi)
			case btnIDUpdate:
				drawOwnerButton(dis, getControlText(sw.btnUpdate), colBlue, colBlueHover, colText, sw.fontBodyBold, sw.dpi)
			case btnIDCancelSleep:
				drawOwnerButton(dis, "Cancel Sleep", colAmber, colAmber, colBg, sw.fontBodyBold, sw.dpi)
			}
			return 1
		}

	case wmCommand:
		id := uint32(wParam & 0xFFFF)
		switch id {
		case btnIDSettings, menuIDSettings:
			sw.app.openSettings()
		case btnIDUpdate, menuIDUpdate:
			sw.app.openUpdateDialog()
		case menuIDCheckUpdate:
			sw.app.checkForUpdates(true)
		case btnIDCancelSleep, menuIDCancelSleep:
			sw.app.cancelSleep()
		case menuIDOpenStatus:
			sw.showAndFocus(false)
		case menuIDQuit:
			sw.app.quit()
		}
		return 0

	case wmClose:
		if !sw.app.quitting {
			_, _, _ = procShowWindow.Call(uintptr(hwnd), swHide)
			return 0
		}
		_, _, _ = procDestroyWindow.Call(uintptr(hwnd))
		return 0

	case wmDestroy:
		_, _, _ = procPostQuitMessage.Call(0)
		return 0
	}

	ret, _, _ := procDefWindowProcW.Call(uintptr(hwnd), uintptr(msg), wParam, lParam)
	return ret
}

func nonEmpty(s, fallback string) string {
	if s == "" {
		return fallback
	}
	return s
}
