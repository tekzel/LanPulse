//go:build windows

package updater

import (
	"fmt"
	"strings"
	"time"
	"unsafe"

	"github.com/tekzel/LanPulse/windows/internal/service"
	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/svc"
	"golang.org/x/sys/windows/svc/mgr"
)

var (
	modShell32          = windows.NewLazySystemDLL("shell32.dll")
	procShellExecuteExW = modShell32.NewProc("ShellExecuteExW")
)

const (
	seeMaskNoCloseProcess = 0x00000040
	swHide                = 0
)

type shellExecuteInfoW struct {
	Size         uint32
	Mask         uint32
	Hwnd         windows.Handle
	Verb         *uint16
	File         *uint16
	Parameters   *uint16
	Directory    *uint16
	Show         int32
	InstApp      windows.Handle
	IDList       uintptr
	Class        *uint16
	HkeyClass    windows.Handle
	HotKey       uint32
	IconOrMon    windows.Handle
	Process      windows.Handle
}

// RunElevatedSelfUpdate stops LanPulseAgent (if installed), swaps targetPath with stagedPath, and restarts the service.
func RunElevatedSelfUpdate(stagedPath, targetPath string) error {
	wasInstalled := false

	stopFn := func() error {
		m, err := mgr.Connect()
		if err != nil {
			return err
		}
		defer m.Disconnect()

		s, err := m.OpenService(service.ServiceName)
		if err != nil {
			// Service not installed (portable mode): skip stop/start
			return nil
		}
		defer s.Close()
		wasInstalled = true

		st, err := s.Query()
		if err == nil && st.State == svc.Stopped {
			return nil
		}
		_, _ = s.Control(svc.Stop)

		deadline := time.Now().Add(15 * time.Second)
		for time.Now().Before(deadline) {
			st, err = s.Query()
			if err == nil && st.State == svc.Stopped {
				return nil
			}
			time.Sleep(250 * time.Millisecond)
		}
		return fmt.Errorf("timed out waiting for %s to stop", service.ServiceName)
	}

	startFn := func() error {
		if !wasInstalled {
			return nil
		}
		m, err := mgr.Connect()
		if err != nil {
			return err
		}
		defer m.Disconnect()

		s, err := m.OpenService(service.ServiceName)
		if err != nil {
			return err
		}
		defer s.Close()
		return s.Start()
	}

	// Retry swap briefly in case the old tray process is still releasing its file handle
	var lastErr error
	for attempt := 0; attempt < 5; attempt++ {
		if err := ApplyStagedBinary(stagedPath, targetPath, stopFn, startFn); err == nil {
			return nil
		} else {
			lastErr = err
			time.Sleep(500 * time.Millisecond)
		}
	}
	return lastErr
}

// LaunchElevatedSelfUpdate runs an elevated child "lanpulse.exe self-update --source ... --target ..."
// via UAC and waits for it to exit so the caller (original non-elevated tray) can relaunch the new tray un-elevated.
func LaunchElevatedSelfUpdate(exePath, stagedPath, targetPath string) error {
	verb, _ := windows.UTF16PtrFromString("runas")
	file, _ := windows.UTF16PtrFromString(exePath)
	paramsStr := fmt.Sprintf(`self-update --source "%s" --target "%s"`,
		strings.ReplaceAll(stagedPath, `"`, `\"`),
		strings.ReplaceAll(targetPath, `"`, `\"`),
	)
	params, _ := windows.UTF16PtrFromString(paramsStr)

	sei := shellExecuteInfoW{
		Size:       uint32(unsafe.Sizeof(shellExecuteInfoW{})),
		Mask:       seeMaskNoCloseProcess,
		Verb:       verb,
		File:       file,
		Parameters: params,
		Show:       swHide,
	}

	r1, _, lastErr := procShellExecuteExW.Call(uintptr(unsafe.Pointer(&sei)))
	if r1 == 0 {
		return fmt.Errorf("UAC elevation cancelled or failed: %w", lastErr)
	}
	if sei.Process == 0 {
		return nil
	}
	defer windows.CloseHandle(sei.Process)

	_, _ = windows.WaitForSingleObject(sei.Process, windows.INFINITE)
	var exitCode uint32
	if err := windows.GetExitCodeProcess(sei.Process, &exitCode); err != nil {
		return err
	}
	if exitCode != 0 {
		return fmt.Errorf("elevated update helper exited with code %d", exitCode)
	}
	return nil
}
