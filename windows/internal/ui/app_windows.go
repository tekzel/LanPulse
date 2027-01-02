//go:build windows

package ui

import (
	"context"
	"fmt"
	"runtime"
	"sync"
	"time"
	"unsafe"

	"github.com/tekzel/LanPulse/windows/internal/agent"
	"github.com/tekzel/LanPulse/windows/internal/config"
	"github.com/tekzel/LanPulse/windows/internal/ipc"
	"github.com/tekzel/LanPulse/windows/internal/netinfo"
	"github.com/tekzel/LanPulse/windows/internal/updates"
	"github.com/tekzel/LanPulse/windows/internal/updater"
	"github.com/tekzel/LanPulse/windows/internal/version"
	"golang.org/x/sys/windows"
)

const (
	trayMutexName = `Local\LanPulseClientTray`

	wmAppSnapUpdate      = wmApp + 1
	wmAppUpdateCheckDone = wmApp + 2
	wmAppStatusMsg       = wmApp + 3

	timerIDCountdown     = 1
	timerIDStartupUpdate = 2
	timerIDPeriodicUpd   = 3

	hwndBroadcast = 0xFFFF
)

func registerMsg(name string) uint32 {
	r, _, _ := procRegisterWindowMessageW.Call(uintptr(unsafe.Pointer(utf16Ptr(name))))
	return uint32(r)
}

// SignalExistingInstanceShow asks any running LanPulse tray instance in this session to raise its Status window.
func SignalExistingInstanceShow() bool {
	msg := registerMsg("LanPulseShowWindow")
	if msg == 0 {
		return false
	}
	_, _, _ = procPostMessageW.Call(hwndBroadcast, uintptr(msg), 0, 0)
	return true
}

// SignalExistingInstanceQuit asks any running LanPulse tray instance to exit cleanly (for self-update/uninstall).
func SignalExistingInstanceQuit() bool {
	msg := registerMsg("LanPulseQuitApp")
	if msg == 0 {
		return false
	}
	_, _, _ = procPostMessageW.Call(hwndBroadcast, uintptr(msg), 0, 0)
	return true
}

type updateCheckEvent struct {
	result updater.CheckResult
	manual bool
}

type trayApp struct {
	opts              RunOptions
	cfg               config.Config
	ipcClient         *ipc.Client
	win               *statusWindow
	tray              *trayController
	mutexHandle       windows.Handle
	msgShowWindow     uint32
	msgQuitApp        uint32
	msgTaskbarCreated uint32
	modalOpen         bool
	quitting          bool

	ctx    context.Context
	cancel context.CancelFunc

	mu             sync.RWMutex
	snap           agent.Snapshot
	prevState      string
	pendingUpdate  *updater.UpdateInfo
	updCheckActive bool
	lastUpdEvent   *updateCheckEvent
	lastStatusMsg  string
}

// RunTrayApp starts the single-instance Windows system tray companion and dark-themed Status Window.
func RunTrayApp(opts RunOptions) error {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()

	enablePerMonitorDPI()

	if opts.ConfigPath == "" {
		opts.ConfigPath = config.DefaultConfigPath()
	}
	if opts.SecretPath == "" {
		opts.SecretPath = config.DefaultSecretPath()
	}
	if opts.PipeName == "" {
		opts.PipeName = ipc.PipeName
	}

	// Single-instance check via session-local Mutex
	mutexNamePtr, _ := windows.UTF16PtrFromString(trayMutexName)
	mutexHandle, err := windows.CreateMutex(nil, false, mutexNamePtr)
	if err == windows.ERROR_ALREADY_EXISTS {
		if mutexHandle != 0 {
			_ = windows.CloseHandle(mutexHandle)
		}
		if !opts.Minimized {
			SignalExistingInstanceShow()
		}
		return nil
	}

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	// Seed initial fallback snapshot from local telemetry in case service is still starting
	localInfo := netinfo.NewSystemProvider(updates.NewDefaultCache()).GetLocalHostInfo(version.AgentTCPPort)
	initialSnap := agent.Snapshot{
		ID:            localInfo.ID,
		Name:          localInfo.Name,
		IP:            localInfo.IP,
		MAC:           localInfo.MAC,
		OS:            localInfo.OS,
		State:         "awake",
		Paired:        config.ReadSecretFile(opts.SecretPath) != "",
		WoLEnabled:    localInfo.WoLEnabled,
		Services:      localInfo.Services,
		ServiceActive: false,
	}

	app := &trayApp{
		opts:              opts,
		cfg:               config.Load(opts.ConfigPath),
		ipcClient:         ipc.NewClient(opts.PipeName),
		mutexHandle:       mutexHandle,
		msgShowWindow:     registerMsg("LanPulseShowWindow"),
		msgQuitApp:        registerMsg("LanPulseQuitApp"),
		msgTaskbarCreated: registerMsg("TaskbarCreated"),
		ctx:               ctx,
		cancel:            cancel,
		snap:              initialSnap,
		prevState:         "awake",
	}
	defer app.releaseSingleInstance()

	win, err := newStatusWindow(app)
	if err != nil {
		return err
	}
	app.win = win

	app.tray = newTrayController(win.hwnd)
	app.tray.add(fmt.Sprintf("%s Client v%s", version.AppName, version.Version))
	defer app.tray.remove()

	app.tray.update(initialSnap)
	app.win.refresh(initialSnap, nil)

	if !opts.Minimized {
		app.win.showAndFocus(false)
	}

	// Start 1-second countdown/refresh timer
	_, _, _ = procSetTimer.Call(uintptr(win.hwnd), timerIDCountdown, 1000, 0)
	defer procKillTimer.Call(uintptr(win.hwnd), timerIDCountdown)

	if app.cfg.CheckUpdatesEnabled && !opts.NoUpdateCheck {
		_, _, _ = procSetTimer.Call(uintptr(win.hwnd), timerIDStartupUpdate, 1500, 0)
		intervalMs := uintptr(app.cfg.UpdateCheckIntervalHours) * 3600 * 1000
		_, _, _ = procSetTimer.Call(uintptr(win.hwnd), timerIDPeriodicUpd, intervalMs, 0)
		defer procKillTimer.Call(uintptr(win.hwnd), timerIDPeriodicUpd)
	}

	// Background IPC subscription loop with automatic reconnect
	go app.ipcLoop()

	var m msgStruct
	for {
		r, _, _ := procGetMessageW.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(r) <= 0 {
			break
		}
		_, _, _ = procTranslateMessage.Call(uintptr(unsafe.Pointer(&m)))
		_, _, _ = procDispatchMessageW.Call(uintptr(unsafe.Pointer(&m)))
	}
	return nil
}

func (a *trayApp) currentSnapshot() agent.Snapshot {
	a.mu.RLock()
	defer a.mu.RUnlock()
	return a.snap
}

func (a *trayApp) currentPendingUpdate() *updater.UpdateInfo {
	a.mu.RLock()
	defer a.mu.RUnlock()
	if a.pendingUpdate == nil {
		return nil
	}
	cp := *a.pendingUpdate
	return &cp
}

func (a *trayApp) ipcLoop() {
	backoff := 500 * time.Millisecond
	for {
		select {
		case <-a.ctx.Done():
			return
		default:
		}

		err := a.ipcClient.Subscribe(
			a.ctx,
			func(s agent.Snapshot) {
				backoff = 500 * time.Millisecond
				a.mu.Lock()
				a.snap = s
				a.mu.Unlock()
				_, _, _ = procPostMessageW.Call(uintptr(a.win.hwnd), wmAppSnapUpdate, 0, 0)
			},
			func() {
				a.mu.Lock()
				a.snap.ServiceActive = false
				a.mu.Unlock()
				_, _, _ = procPostMessageW.Call(uintptr(a.win.hwnd), wmAppSnapUpdate, 0, 0)
			},
		)
		if a.ctx.Err() != nil {
			return
		}
		_ = err
		select {
		case <-a.ctx.Done():
			return
		case <-time.After(backoff):
			if backoff < 5*time.Second {
				backoff *= 2
			}
		}
	}
}

func (a *trayApp) handleSnapshotEvent() {
	a.mu.Lock()
	snap := a.snap
	oldState := a.prevState
	a.prevState = snap.State
	a.mu.Unlock()

	a.tray.update(snap)
	a.win.refresh(snap, a.currentPendingUpdate())

	if snap.State == "sleeping_soon" && oldState != "sleeping_soon" {
		rem := remainingCountdown(snap.CountdownUntil)
		if a.cfg.NotifyEnabled && a.cfg.NotifyOnSleepWarning {
			a.tray.notify(
				"LanPulse — Sleep Countdown",
				fmt.Sprintf("Remote sleep requested. Sleeping in %ds. Click to open and cancel.", rem),
				true,
			)
		}
		if a.cfg.PopupOnSleepWarning {
			a.win.showAndFocus(true)
		}
	}
}

func (a *trayApp) handleTimer(id uintptr) {
	switch id {
	case timerIDCountdown:
		snap := a.currentSnapshot()
		if snap.State == "sleeping_soon" || a.win.isVisible() {
			a.tray.update(snap)
			a.win.refresh(snap, a.currentPendingUpdate())
		}
	case timerIDStartupUpdate:
		_, _, _ = procKillTimer.Call(uintptr(a.win.hwnd), timerIDStartupUpdate)
		a.checkForUpdates(false)
	case timerIDPeriodicUpd:
		if a.cfg.CheckUpdatesEnabled {
			a.checkForUpdates(false)
		}
	}
}

func (a *trayApp) cancelSleep() {
	go func() {
		resp, err := a.ipcClient.SendCommand("cancel_sleep")
		msg := "Sleep cancelled."
		if err != nil {
			msg = fmt.Sprintf("Cancel failed: %v", err)
		} else if !resp.OK {
			msg = fmt.Sprintf("Cancel failed: %s", resp.Error)
		}
		a.postStatusMessage(msg)
	}()
}

func (a *trayApp) postStatusMessage(msg string) {
	a.mu.Lock()
	a.lastStatusMsg = msg
	a.mu.Unlock()
	_, _, _ = procPostMessageW.Call(uintptr(a.win.hwnd), wmAppStatusMsg, 0, 0)
}

func (a *trayApp) handleStatusMessageEvent() {
	a.mu.Lock()
	msg := a.lastStatusMsg
	a.mu.Unlock()
	a.win.setStatusMessage(msg)
}

func (a *trayApp) checkForUpdates(manual bool) {
	a.mu.Lock()
	if a.updCheckActive {
		a.mu.Unlock()
		return
	}
	a.updCheckActive = true
	a.mu.Unlock()

	if manual {
		a.win.setStatusMessage("Checking GitHub Releases for updates…")
	}

	go func() {
		res := updater.CheckForUpdate(a.ctx, nil, updater.CheckOptions{
			CurrentVersion: version.Version,
			RespectEnv:     !manual,
		})
		a.mu.Lock()
		a.updCheckActive = false
		a.lastUpdEvent = &updateCheckEvent{result: res, manual: manual}
		a.mu.Unlock()
		_, _, _ = procPostMessageW.Call(uintptr(a.win.hwnd), wmAppUpdateCheckDone, 0, 0)
	}()
}

func (a *trayApp) handleUpdateCheckEvent() {
	a.mu.Lock()
	ev := a.lastUpdEvent
	a.lastUpdEvent = nil
	a.mu.Unlock()
	if ev == nil {
		return
	}

	if ev.result.Status == "update_available" && ev.result.Info != nil {
		info := *ev.result.Info
		a.mu.Lock()
		a.pendingUpdate = &info
		a.mu.Unlock()

		a.win.setStatusMessage(ev.result.Message)
		a.win.refresh(a.currentSnapshot(), &info)

		if !ev.manual && info.Latest == a.cfg.SkippedVersion {
			return
		}
		if ev.manual || a.win.isVisible() {
			a.openUpdateDialog()
		} else if a.cfg.NotifyEnabled {
			a.tray.notify(
				"LanPulse Update Available",
				fmt.Sprintf("LanPulse v%s is available (current: v%s). Open LanPulse to update.", info.Latest, info.Current),
				false,
			)
		}
		return
	}

	if ev.manual {
		a.win.setStatusMessage(ev.result.Message)
		showMessageBox(a.win.hwnd, "LanPulse Updates", ev.result.Message, mbOK|mbIconInformation)
	}
}

func (a *trayApp) openSettings() {
	if a.modalOpen {
		return
	}
	a.modalOpen = true
	openSettingsDialog(a)
	a.modalOpen = false
	snap := a.currentSnapshot()
	if !snap.ServiceActive {
		a.mu.Lock()
		a.snap.Paired = config.ReadSecretFile(a.opts.SecretPath) != ""
		snap = a.snap
		a.mu.Unlock()
	}
	a.tray.update(snap)
	a.win.refresh(snap, a.currentPendingUpdate())
}

func (a *trayApp) openUpdateDialog() {
	if a.modalOpen {
		return
	}
	info := a.currentPendingUpdate()
	if info == nil {
		a.checkForUpdates(true)
		return
	}
	a.modalOpen = true
	a.win.showAndFocus(false)
	openUpdateDialog(a, *info)
	a.modalOpen = false
}

func (a *trayApp) releaseSingleInstance() {
	if a.tray != nil {
		a.tray.remove()
	}
	if a.mutexHandle != 0 {
		_ = windows.CloseHandle(a.mutexHandle)
		a.mutexHandle = 0
	}
}

func (a *trayApp) quit() {
	a.quitting = true
	a.cancel()
	a.releaseSingleInstance()
	_, _, _ = procDestroyWindow.Call(uintptr(a.win.hwnd))
}
