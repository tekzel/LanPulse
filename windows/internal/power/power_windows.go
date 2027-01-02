//go:build windows

package power

import (
	"fmt"
	"unsafe"

	"golang.org/x/sys/windows"
)

var (
	modPowrProf                   = windows.NewLazySystemDLL("powrprof.dll")
	procSetSuspendState           = modPowrProf.NewProc("SetSuspendState")
	modAdvapi32                   = windows.NewLazySystemDLL("advapi32.dll")
	procInitiateSystemShutdownExW = modAdvapi32.NewProc("InitiateSystemShutdownExW")
)

const (
	shtdnReasonMajorOther   = 0x00000000
	shtdnReasonMinorOther   = 0x00000000
	shtdnReasonFlagPlanned  = 0x80000000
	lanPulseShutdownReason  = shtdnReasonMajorOther | shtdnReasonMinorOther | shtdnReasonFlagPlanned
)

type windowsBackend struct{}

// NewSystemBackend returns a Windows power backend (or DryRunBackend if dryRun is true).
func NewSystemBackend(dryRun bool) Backend {
	if dryRun {
		return &DryRunBackend{}
	}
	return &windowsBackend{}
}

func enableShutdownPrivilege() error {
	var token windows.Token
	err := windows.OpenProcessToken(
		windows.CurrentProcess(),
		windows.TOKEN_ADJUST_PRIVILEGES|windows.TOKEN_QUERY,
		&token,
	)
	if err != nil {
		return fmt.Errorf("OpenProcessToken: %w", err)
	}
	defer token.Close()

	var luid windows.LUID
	privName, err := windows.UTF16PtrFromString("SeShutdownPrivilege")
	if err != nil {
		return err
	}
	if err := windows.LookupPrivilegeValue(nil, privName, &luid); err != nil {
		return fmt.Errorf("LookupPrivilegeValue: %w", err)
	}

	tp := windows.Tokenprivileges{
		PrivilegeCount: 1,
		Privileges: [1]windows.LUIDAndAttributes{
			{
				Luid:       luid,
				Attributes: windows.SE_PRIVILEGE_ENABLED,
			},
		},
	}
	if err := windows.AdjustTokenPrivileges(token, false, &tp, 0, nil, nil); err != nil {
		return fmt.Errorf("AdjustTokenPrivileges: %w", err)
	}
	return nil
}

// Execute runs the requested Windows power transition.
// Reboot and poweroff are strictly graceful (bForceAppsClosed = FALSE) so Windows
// can abort if a user has unsaved documents open.
func (w *windowsBackend) Execute(action string) error {
	if err := enableShutdownPrivilege(); err != nil {
		return err
	}

	switch action {
	case "suspend":
		// SetSuspendState(bHibernate=FALSE, bForce=FALSE, bWakeupEventsDisabled=FALSE)
		r1, _, lastErr := procSetSuspendState.Call(0, 0, 0)
		if r1 == 0 {
			return fmt.Errorf("SetSuspendState(sleep) failed: %w", lastErr)
		}
		return nil

	case "hibernate":
		// SetSuspendState(bHibernate=TRUE, bForce=FALSE, bWakeupEventsDisabled=FALSE)
		r1, _, lastErr := procSetSuspendState.Call(1, 0, 0)
		if r1 == 0 {
			return fmt.Errorf("SetSuspendState(hibernate) failed: %w", lastErr)
		}
		return nil

	case "reboot":
		msg, _ := windows.UTF16PtrFromString("LanPulse remote reboot requested")
		r1, _, lastErr := procInitiateSystemShutdownExW.Call(
			0,                                // lpMachineName (local)
			uintptr(unsafe.Pointer(msg)),     // lpMessage
			0,                                // dwTimeout
			0,                                // bForceAppsClosed = FALSE (strictly graceful)
			1,                                // bRebootAfterShutdown = TRUE
			uintptr(lanPulseShutdownReason),  // dwReason
		)
		if r1 == 0 {
			return fmt.Errorf("InitiateSystemShutdownExW(reboot) failed: %w", lastErr)
		}
		return nil

	case "poweroff":
		msg, _ := windows.UTF16PtrFromString("LanPulse remote shutdown requested")
		r1, _, lastErr := procInitiateSystemShutdownExW.Call(
			0,                                // lpMachineName (local)
			uintptr(unsafe.Pointer(msg)),     // lpMessage
			0,                                // dwTimeout
			0,                                // bForceAppsClosed = FALSE (strictly graceful)
			0,                                // bRebootAfterShutdown = FALSE
			uintptr(lanPulseShutdownReason),  // dwReason
		)
		if r1 == 0 {
			return fmt.Errorf("InitiateSystemShutdownExW(poweroff) failed: %w", lastErr)
		}
		return nil

	default:
		return fmt.Errorf("unsupported power action: %s", action)
	}
}
