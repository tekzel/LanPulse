//go:build windows

package ui

import (
	"syscall"
	"unsafe"

	"golang.org/x/sys/windows"
)

var (
	modUser32                       = windows.NewLazySystemDLL("user32.dll")
	modGdi32                        = windows.NewLazySystemDLL("gdi32.dll")
	modShell32                      = windows.NewLazySystemDLL("shell32.dll")
	modDwmapi                       = windows.NewLazySystemDLL("dwmapi.dll")
	modKernel32                     = windows.NewLazySystemDLL("kernel32.dll")

	procRegisterClassExW            = modUser32.NewProc("RegisterClassExW")
	procCreateWindowExW             = modUser32.NewProc("CreateWindowExW")
	procDefWindowProcW              = modUser32.NewProc("DefWindowProcW")
	procDestroyWindow               = modUser32.NewProc("DestroyWindow")
	procShowWindow                  = modUser32.NewProc("ShowWindow")
	procUpdateWindow                = modUser32.NewProc("UpdateWindow")
	procSetForegroundWindow         = modUser32.NewProc("SetForegroundWindow")
	procSetWindowPos                = modUser32.NewProc("SetWindowPos")
	procIsWindowVisible             = modUser32.NewProc("IsWindowVisible")
	procIsIconic                    = modUser32.NewProc("IsIconic")
	procGetMessageW                 = modUser32.NewProc("GetMessageW")
	procTranslateMessage            = modUser32.NewProc("TranslateMessage")
	procDispatchMessageW            = modUser32.NewProc("DispatchMessageW")
	procPostQuitMessage             = modUser32.NewProc("PostQuitMessage")
	procPostMessageW                = modUser32.NewProc("PostMessageW")
	procSendMessageW                = modUser32.NewProc("SendMessageW")
	procRegisterWindowMessageW      = modUser32.NewProc("RegisterWindowMessageW")
	procSetTimer                    = modUser32.NewProc("SetTimer")
	procKillTimer                   = modUser32.NewProc("KillTimer")
	procBeginPaint                  = modUser32.NewProc("BeginPaint")
	procEndPaint                    = modUser32.NewProc("EndPaint")
	procInvalidateRect              = modUser32.NewProc("InvalidateRect")
	procFillRect                    = modUser32.NewProc("FillRect")
	procDrawTextW                   = modUser32.NewProc("DrawTextW")
	procGetClientRect               = modUser32.NewProc("GetClientRect")
	procGetWindowRect               = modUser32.NewProc("GetWindowRect")
	procMoveWindow                  = modUser32.NewProc("MoveWindow")
	procSetWindowTextW              = modUser32.NewProc("SetWindowTextW")
	procGetWindowTextLengthW        = modUser32.NewProc("GetWindowTextLengthW")
	procGetWindowTextW              = modUser32.NewProc("GetWindowTextW")
	procEnableWindow                = modUser32.NewProc("EnableWindow")
	procCreatePopupMenu             = modUser32.NewProc("CreatePopupMenu")
	procAppendMenuW                 = modUser32.NewProc("AppendMenuW")
	procDestroyMenu                 = modUser32.NewProc("DestroyMenu")
	procTrackPopupMenu              = modUser32.NewProc("TrackPopupMenu")
	procGetCursorPos                = modUser32.NewProc("GetCursorPos")
	procLoadCursorW                 = modUser32.NewProc("LoadCursorW")
	procCreateIconIndirect          = modUser32.NewProc("CreateIconIndirect")
	procDestroyIcon                 = modUser32.NewProc("DestroyIcon")
	procMessageBoxW                 = modUser32.NewProc("MessageBoxW")
	procGetDpiForWindow             = modUser32.NewProc("GetDpiForWindow")
	procSetProcessDpiAwarenessCtx   = modUser32.NewProc("SetProcessDpiAwarenessContext")
	procOpenClipboard               = modUser32.NewProc("OpenClipboard")
	procEmptyClipboard              = modUser32.NewProc("EmptyClipboard")
	procSetClipboardData            = modUser32.NewProc("SetClipboardData")
	procCloseClipboard              = modUser32.NewProc("CloseClipboard")
	procGetSystemMetrics            = modUser32.NewProc("GetSystemMetrics")
	procIsDialogMessageW            = modUser32.NewProc("IsDialogMessageW")

	procCreateSolidBrush            = modGdi32.NewProc("CreateSolidBrush")
	procCreatePen                   = modGdi32.NewProc("CreatePen")
	procCreateFontW                 = modGdi32.NewProc("CreateFontW")
	procSelectObject                = modGdi32.NewProc("SelectObject")
	procDeleteObject                = modGdi32.NewProc("DeleteObject")
	procSetBkMode                   = modGdi32.NewProc("SetBkMode")
	procSetBkColor                  = modGdi32.NewProc("SetBkColor")
	procSetTextColor                = modGdi32.NewProc("SetTextColor")
	procRoundRect                   = modGdi32.NewProc("RoundRect")
	procEllipse                     = modGdi32.NewProc("Ellipse")
	procCreateDIBSection            = modGdi32.NewProc("CreateDIBSection")
	procCreateBitmap                = modGdi32.NewProc("CreateBitmap")

	procShellNotifyIconW            = modShell32.NewProc("Shell_NotifyIconW")
	procDwmSetWindowAttribute       = modDwmapi.NewProc("DwmSetWindowAttribute")

	procGetModuleHandleW            = modKernel32.NewProc("GetModuleHandleW")
	procGlobalAlloc                 = modKernel32.NewProc("GlobalAlloc")
	procGlobalLock                  = modKernel32.NewProc("GlobalLock")
	procGlobalUnlock                = modKernel32.NewProc("GlobalUnlock")
)

// Win32 COLORREF uses 0x00BBGGRR byte order.
func rgb(r, g, b byte) uint32 {
	return uint32(r) | uint32(g)<<8 | uint32(b)<<16
}

// LanPulse dark slate theme palette matching lanpulse/ui/client_window.py.
var (
	colBg         = rgb(0x0f, 0x17, 0x2a) // #0f172a
	colCard       = rgb(0x1e, 0x29, 0x3b) // #1e293b
	colBorder     = rgb(0x33, 0x41, 0x55) // #334155
	colStatusBar  = rgb(0x0b, 0x11, 0x20) // #0b1120
	colText       = rgb(0xf8, 0xfa, 0xfc) // #f8fafc
	colSubtext    = rgb(0x94, 0xa3, 0xb8) // #94a3b8
	colMuted      = rgb(0x64, 0x74, 0x8b) // #64748b
	colCyan       = rgb(0x38, 0xbd, 0xf8) // #38bdf8
	colGreen      = rgb(0x22, 0xc5, 0x5e) // #22c55e
	colAmber      = rgb(0xf5, 0x9e, 0x0b) // #f59e0b
	colIndigo     = rgb(0x81, 0x8c, 0xf8) // #818cf8
	colRed        = rgb(0xef, 0x44, 0x44) // #ef4444
	colBannerBg   = rgb(0x45, 0x1a, 0x03) // #451a03
	colBannerText = rgb(0xfd, 0xe6, 0x8a) // #fde68a
	colBlue       = rgb(0x25, 0x63, 0xeb) // #2563eb
	colBlueHover  = rgb(0x3b, 0x82, 0xf6) // #3b82f6
	colInputBg    = rgb(0x0f, 0x17, 0x2a) // #0f172a
)

// Common Win32 constants
const (
	wsOverlapped       = 0x00000000
	wsCaption          = 0x00C00000
	wsSysMenu          = 0x00080000
	wsMinimizeBox      = 0x00020000
	wsVisible          = 0x10000000
	wsChild            = 0x40000000
	wsTabStop          = 0x00010000
	wsBorder           = 0x00800000
	wsClipChildren     = 0x02000000
	wsExAppWindow      = 0x00040000
	wsExDlgModalFrame  = 0x00000001

	bsPushButton       = 0x00000000
	bsAutoCheckBox     = 0x00000003
	bsOwnerDraw        = 0x0000000B
	esAutoHScroll      = 0x0080
	esPassword         = 0x0020

	wmDestroy          = 0x0002
	wmSize             = 0x0005
	wmPaint            = 0x000F
	wmClose            = 0x0010
	wmEraseBkgnd       = 0x0014
	wmShowWindow       = 0x0018
	wmSetFont          = 0x0030
	wmDrawItem         = 0x002B
	wmCommand          = 0x0111
	wmTimer            = 0x0113
	wmCtlColorEdit     = 0x0133
	wmCtlColorBtn      = 0x0135
	wmCtlColorStatic   = 0x0138
	wmApp              = 0x8000

	emSetPasswordChar  = 0x00CC
	bmGetCheck         = 0x00F0
	bmSetCheck         = 0x00F1
	bstChecked         = 1
	bstUnchecked       = 0

	swHide             = 0
	swShowNormal       = 1
	swRestore          = 9

	hwndTopmost        = ^uintptr(0) // -1
	hwndNoTopmost      = ^uintptr(1) // -2
	swpNoSize          = 0x0001
	swpNoMove          = 0x0002
	swpShowWindow      = 0x0040

	idcArrow           = 32512
	smCxScreen         = 0
	smCyScreen         = 1

	transparentBkMode  = 1
	opaqueBkMode       = 2
	dtLeft             = 0x0000
	dtCenter           = 0x0001
	dtRight            = 0x0002
	dtVCenter          = 0x0004
	dtWordBreak        = 0x0010
	dtSingleLine       = 0x0020
	dtEndEllipsis      = 0x8000

	psSolid            = 0
	dwmwaDarkMode      = 20
	cfUnicodeText      = 13
	gmemMoveable       = 0x0002
	mbOK               = 0x00000000
	mbIconInformation  = 0x00000040
	mbIconWarning      = 0x00000030
	mbIconError        = 0x00000010

	mfString           = 0x00000000
	mfGrayed           = 0x00000001
	mfDisabled         = 0x00000002
	mfSeparator        = 0x00000800
	tpmRightButton     = 0x0002
	tpmBottomAlign     = 0x0020
	tpmLeftAlign       = 0x0000
)

type wndClassExW struct {
	Size       uint32
	Style      uint32
	WndProc    uintptr
	ClsExtra   int32
	WndExtra   int32
	Instance   windows.Handle
	Icon       windows.Handle
	Cursor     windows.Handle
	Background windows.Handle
	MenuName   *uint16
	ClassName  *uint16
	IconSm     windows.Handle
}

type point struct {
	X int32
	Y int32
}

type rect struct {
	Left   int32
	Top    int32
	Right  int32
	Bottom int32
}

type msgStruct struct {
	Hwnd    windows.Handle
	Message uint32
	WParam  uintptr
	LParam  uintptr
	Time    uint32
	Pt      point
}

type paintStruct struct {
	Hdc        windows.Handle
	Erase      int32
	RcPaint    rect
	Restore    int32
	IncUpdate  int32
	RgbReserve [32]byte
}

type drawItemStruct struct {
	CtlType    uint32
	CtlID      uint32
	ItemID     uint32
	ItemAction uint32
	ItemState  uint32
	HwndItem   windows.Handle
	Hdc        windows.Handle
	RcItem     rect
	ItemData   uintptr
}

type bitmapInfoHeader struct {
	Size          uint32
	Width         int32
	Height        int32
	Planes        uint16
	BitCount      uint16
	Compression   uint32
	SizeImage     uint32
	XPelsPerMeter int32
	YPelsPerMeter int32
	ClrUsed       uint32
	ClrImportant  uint32
}

type iconInfo struct {
	Icon     int32
	XHotspot uint32
	YHotspot uint32
	Mask     windows.Handle
	Color    windows.Handle
}

func utf16Ptr(s string) *uint16 {
	p, _ := windows.UTF16PtrFromString(s)
	return p
}

func getModuleHandle() windows.Handle {
	h, _, _ := procGetModuleHandleW.Call(0)
	return windows.Handle(h)
}

func enablePerMonitorDPI() {
	// DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (HANDLE)-4
	if procSetProcessDpiAwarenessCtx.Find() == nil {
		_, _, _ = procSetProcessDpiAwarenessCtx.Call(^uintptr(3))
	}
}

func enableDarkTitleBar(hwnd windows.Handle) {
	if procDwmSetWindowAttribute.Find() != nil {
		return
	}
	var dark int32 = 1
	_, _, _ = procDwmSetWindowAttribute.Call(
		uintptr(hwnd),
		dwmwaDarkMode,
		uintptr(unsafe.Pointer(&dark)),
		unsafe.Sizeof(dark),
	)
}

func getDPI(hwnd windows.Handle) int32 {
	if procGetDpiForWindow.Find() == nil && hwnd != 0 {
		dpi, _, _ := procGetDpiForWindow.Call(uintptr(hwnd))
		if dpi >= 72 && dpi <= 480 {
			return int32(dpi)
		}
	}
	return 96
}

func scaleDPI(px int32, dpi int32) int32 {
	return (px*dpi + 48) / 96
}

func createSegoeFont(ptSize int32, bold bool, dpi int32) windows.Handle {
	height := -(ptSize * dpi) / 72
	weight := uintptr(400)
	if bold {
		weight = 700
	}
	h, _, _ := procCreateFontW.Call(
		uintptr(height),
		0, 0, 0,
		weight,
		0, 0, 0,
		1, // DEFAULT_CHARSET
		0, 0,
		5, // CLEARTYPE_QUALITY
		0,
		uintptr(unsafe.Pointer(utf16Ptr("Segoe UI"))),
	)
	return windows.Handle(h)
}

func createSolidBrush(color uint32) windows.Handle {
	h, _, _ := procCreateSolidBrush.Call(uintptr(color))
	return windows.Handle(h)
}

func createPen(width int32, color uint32) windows.Handle {
	h, _, _ := procCreatePen.Call(psSolid, uintptr(width), uintptr(color))
	return windows.Handle(h)
}

func drawText(hdc windows.Handle, text string, r *rect, color uint32, font windows.Handle, flags uintptr) {
	var oldFont uintptr
	if font != 0 {
		oldFont, _, _ = procSelectObject.Call(uintptr(hdc), uintptr(font))
	}
	_, _, _ = procSetBkMode.Call(uintptr(hdc), transparentBkMode)
	_, _, _ = procSetTextColor.Call(uintptr(hdc), uintptr(color))
	u16, _ := windows.UTF16FromString(text)
	if len(u16) > 0 {
		_, _, _ = procDrawTextW.Call(
			uintptr(hdc),
			uintptr(unsafe.Pointer(&u16[0])),
			uintptr(len(u16)-1),
			uintptr(unsafe.Pointer(r)),
			flags,
		)
	}
	if oldFont != 0 {
		_, _, _ = procSelectObject.Call(uintptr(hdc), oldFont)
	}
}

func fillRoundedCard(hdc windows.Handle, r rect, radius int32, fillColor, borderColor uint32) {
	br := createSolidBrush(fillColor)
	pen := createPen(1, borderColor)
	oldBr, _, _ := procSelectObject.Call(uintptr(hdc), uintptr(br))
	oldPen, _, _ := procSelectObject.Call(uintptr(hdc), uintptr(pen))
	_, _, _ = procRoundRect.Call(
		uintptr(hdc),
		uintptr(r.Left), uintptr(r.Top), uintptr(r.Right), uintptr(r.Bottom),
		uintptr(radius), uintptr(radius),
	)
	_, _, _ = procSelectObject.Call(uintptr(hdc), oldBr)
	_, _, _ = procSelectObject.Call(uintptr(hdc), oldPen)
	_, _, _ = procDeleteObject.Call(uintptr(br))
	_, _, _ = procDeleteObject.Call(uintptr(pen))
}

func drawOwnerButton(dis *drawItemStruct, label string, bg, border, fg uint32, font windows.Handle, dpi int32) {
	fillRoundedCard(dis.Hdc, dis.RcItem, scaleDPI(8, dpi), bg, border)
	r := dis.RcItem
	drawText(dis.Hdc, label, &r, fg, font, dtCenter|dtVCenter|dtSingleLine)
}

func getControlText(hwnd windows.Handle) string {
	n, _, _ := procGetWindowTextLengthW.Call(uintptr(hwnd))
	if n == 0 {
		return ""
	}
	buf := make([]uint16, n+1)
	_, _, _ = procGetWindowTextW.Call(uintptr(hwnd), uintptr(unsafe.Pointer(&buf[0])), uintptr(len(buf)))
	return windows.UTF16ToString(buf)
}

func setControlText(hwnd windows.Handle, s string) {
	_, _, _ = procSetWindowTextW.Call(uintptr(hwnd), uintptr(unsafe.Pointer(utf16Ptr(s))))
}

func setClipboardText(hwnd windows.Handle, text string) bool {
	u16, err := windows.UTF16FromString(text)
	if err != nil {
		return false
	}
	r, _, _ := procOpenClipboard.Call(uintptr(hwnd))
	if r == 0 {
		return false
	}
	defer procCloseClipboard.Call()
	_, _, _ = procEmptyClipboard.Call()

	byteLen := uintptr(len(u16) * 2)
	hMem, _, _ := procGlobalAlloc.Call(gmemMoveable, byteLen)
	if hMem == 0 {
		return false
	}
	ptr, _, _ := procGlobalLock.Call(hMem)
	if ptr == 0 {
		return false
	}
	dst := unsafe.Slice((*uint16)(unsafe.Pointer(ptr)), len(u16))
	copy(dst, u16)
	_, _, _ = procGlobalUnlock.Call(hMem)

	res, _, _ := procSetClipboardData.Call(cfUnicodeText, hMem)
	return res != 0
}

func showMessageBox(hwnd windows.Handle, title, body string, flags uintptr) {
	_, _, _ = procMessageBoxW.Call(
		uintptr(hwnd),
		uintptr(unsafe.Pointer(utf16Ptr(body))),
		uintptr(unsafe.Pointer(utf16Ptr(title))),
		flags,
	)
}

func createHIconFromRGBA(size int, sleepingSoon bool) windows.Handle {
	rgba := RenderTrayIconRGBA(size, sleepingSoon)
	bih := bitmapInfoHeader{
		Size:        uint32(unsafe.Sizeof(bitmapInfoHeader{})),
		Width:       int32(size),
		Height:      -int32(size), // top-down DIB
		Planes:      1,
		BitCount:    32,
		Compression: 0, // BI_RGB
	}
	var bits unsafe.Pointer
	hColor, _, _ := procCreateDIBSection.Call(
		0,
		uintptr(unsafe.Pointer(&bih)),
		0,
		uintptr(unsafe.Pointer(&bits)),
		0,
		0,
	)
	if hColor == 0 || bits == nil {
		return 0
	}
	defer procDeleteObject.Call(hColor)

	// Convert RGBA -> BGRA for Windows 32bpp DIB
	dst := unsafe.Slice((*byte)(bits), size*size*4)
	for i := 0; i < len(rgba); i += 4 {
		dst[i+0] = rgba[i+2] // B
		dst[i+1] = rgba[i+1] // G
		dst[i+2] = rgba[i+0] // R
		dst[i+3] = rgba[i+3] // A
	}

	// Empty monochrome mask bitmap (alpha channel in hColor handles transparency)
	maskRowBytes := ((size + 31) / 32) * 4
	maskBits := make([]byte, maskRowBytes*size)
	hMask, _, _ := procCreateBitmap.Call(
		uintptr(size),
		uintptr(size),
		1,
		1,
		uintptr(unsafe.Pointer(&maskBits[0])),
	)
	if hMask == 0 {
		return 0
	}
	defer procDeleteObject.Call(hMask)

	ii := iconInfo{
		Icon:  1,
		Mask:  windows.Handle(hMask),
		Color: windows.Handle(hColor),
	}
	hIcon, _, _ := procCreateIconIndirect.Call(uintptr(unsafe.Pointer(&ii)))
	return windows.Handle(hIcon)
}

func stateColor(state string) uint32 {
	switch state {
	case "awake":
		return colGreen
	case "sleeping_soon":
		return colAmber
	case "asleep", "hibernating":
		return colIndigo
	case "waking", "rebooting":
		return colCyan
	case "off", "offline":
		return colRed
	default:
		return colGreen
	}
}

func stateLabel(state string) string {
	switch state {
	case "awake":
		return "Awake"
	case "sleeping_soon":
		return "Sleeping Soon"
	case "asleep":
		return "Asleep"
	case "hibernating":
		return "Hibernating"
	case "waking":
		return "Waking…"
	case "rebooting":
		return "Rebooting…"
	case "off":
		return "Off"
	case "offline":
		return "Offline"
	default:
		return state
	}
}

func centerWindow(hwnd windows.Handle, w, h int32) {
	sw, _, _ := procGetSystemMetrics.Call(smCxScreen)
	sh, _, _ := procGetSystemMetrics.Call(smCyScreen)
	x := (int32(sw) - w) / 2
	y := (int32(sh) - h) / 2
	if x < 0 {
		x = 0
	}
	if y < 0 {
		y = 0
	}
	_, _, _ = procMoveWindow.Call(uintptr(hwnd), uintptr(x), uintptr(y), uintptr(w), uintptr(h), 1)
}

// Keep syscall referenced for syscall.NewCallback in sibling windows files
var _ = syscall.NewCallback
