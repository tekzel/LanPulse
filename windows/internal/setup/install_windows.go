//go:build windows

package setup

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"time"
	"unsafe"

	"github.com/go-ole/go-ole"
	"github.com/go-ole/go-ole/oleutil"
	"github.com/tekzel/LanPulse/windows/internal/config"
	"github.com/tekzel/LanPulse/windows/internal/service"
	"github.com/tekzel/LanPulse/windows/internal/ui"
	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
	"golang.org/x/sys/windows/svc"
	"golang.org/x/sys/windows/svc/mgr"
)

const (
	hklmRunKeyPath    = `SOFTWARE\Microsoft\Windows\CurrentVersion\Run`
	hklmRunValueName  = "LanPulse"
	shortcutFileName  = "LanPulse Client.lnk"
	seeMaskNoClosePro = 0x00000040
)

var (
	modShell32          = windows.NewLazySystemDLL("shell32.dll")
	procShellExecuteExW = modShell32.NewProc("ShellExecuteExW")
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

// Install registers and starts LanPulseAgent service, configures Private/Domain firewall rules,
// adds the All-Users Start Menu shortcut, and configures machine-wide HKLM\...\Run autostart.
func Install(opts InstallOptions) error {
	exePath := strings.TrimSpace(opts.ExePath)
	if exePath == "" {
		var err error
		exePath, err = os.Executable()
		if err != nil {
			return fmt.Errorf("resolve executable path: %w", err)
		}
	}
	exePath, _ = filepath.Abs(exePath)

	if opts.Secret != "" {
		if err := ApplyKey(opts.Secret, opts.SecretPath); err != nil {
			return fmt.Errorf("write cluster secret: %w", err)
		}
	}

	if err := installOrUpdateService(exePath); err != nil {
		return fmt.Errorf("install Windows Service: %w", err)
	}

	if err := ensureFirewallRules(); err != nil {
		return fmt.Errorf("configure Windows Firewall: %w", err)
	}

	if err := createAllUsersShortcut(exePath); err != nil {
		// Non-fatal if Start Menu shortcut creation fails
		fmt.Fprintf(os.Stderr, "Warning: could not create Start Menu shortcut: %v\n", err)
	}

	if err := setMachineAutostart(exePath, !opts.NoAutostart); err != nil {
		return fmt.Errorf("configure HKLM Run autostart: %w", err)
	}

	return nil
}

// Uninstall stops tray & service, deletes LanPulseAgent, removes all 3 firewall rules,
// removes HKLM\...\Run and Start Menu shortcut, and optionally purges C:\ProgramData\LanPulse.
func Uninstall(purge bool) error {
	ui.SignalExistingInstanceQuit()
	time.Sleep(300 * time.Millisecond)

	if err := removeService(); err != nil {
		return err
	}
	removeFirewallRules()
	_ = setMachineAutostart("", false)
	_ = os.Remove(allUsersShortcutPath())

	if purge {
		_ = os.RemoveAll(config.DefaultProgramDataDir())
	}
	return nil
}

// ApplyKeyElevated writes secret to an owner-only temp file and runs UAC-elevated
// "lanpulse.exe apply-key --file <tmp> --delete-file" without putting the key in argv.
func ApplyKeyElevated(exePath string, secret string) error {
	if strings.TrimSpace(exePath) == "" {
		var err error
		exePath, err = os.Executable()
		if err != nil {
			return err
		}
	}
	tmpFile, err := config.WriteOwnerOnlyTempFile("lanpulse-key", strings.TrimSpace(secret))
	if err != nil {
		return err
	}
	defer os.Remove(tmpFile)

	verb, _ := windows.UTF16PtrFromString("runas")
	file, _ := windows.UTF16PtrFromString(exePath)
	params, _ := windows.UTF16PtrFromString(fmt.Sprintf(`apply-key --file "%s" --delete-file`, tmpFile))

	sei := shellExecuteInfoW{
		Size:       uint32(unsafe.Sizeof(shellExecuteInfoW{})),
		Mask:       seeMaskNoClosePro,
		Verb:       verb,
		File:       file,
		Parameters: params,
		Show:       0,
	}
	r1, _, lastErr := procShellExecuteExW.Call(uintptr(unsafe.Pointer(&sei)))
	if r1 == 0 {
		return fmt.Errorf("administrator approval cancelled or failed: %w", lastErr)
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
		return fmt.Errorf("apply-key exited with code %d", exitCode)
	}
	return nil
}

func installOrUpdateService(exePath string) error {
	m, err := mgr.Connect()
	if err != nil {
		return err
	}
	defer m.Disconnect()

	svcCfg := mgr.Config{
		ServiceType:      windows.SERVICE_WIN32_OWN_PROCESS,
		StartType:        mgr.StartAutomatic,
		ErrorControl:     mgr.ErrorNormal,
		BinaryPathName:   fmt.Sprintf(`"%s" --service`, exePath),
		DisplayName:      service.DisplayName,
		Description:      service.Description,
		ServiceStartName: ServiceStartNameForLocalSystem,
	}

	s, err := m.OpenService(service.ServiceName)
	if err == nil {
		defer s.Close()
		stopServiceWait(s, 15*time.Second)
		if err := s.UpdateConfig(svcCfg); err != nil {
			return fmt.Errorf("UpdateConfig: %w", err)
		}
	} else {
		s, err = m.CreateService(service.ServiceName, exePath, svcCfg, "--service")
		if err != nil {
			return fmt.Errorf("CreateService: %w", err)
		}
		defer s.Close()
	}

	// Configure failure recovery: restart after 5s, 15s, 60s
	recovery := []mgr.RecoveryAction{
		{Type: mgr.ServiceRestart, Delay: 5 * time.Second},
		{Type: mgr.ServiceRestart, Delay: 15 * time.Second},
		{Type: mgr.ServiceRestart, Delay: 60 * time.Second},
	}
	_ = s.SetRecoveryActions(recovery, 86400)

	if err := s.Start(); err != nil {
		return fmt.Errorf("start %s: %w", service.ServiceName, err)
	}
	deadline := time.Now().Add(10 * time.Second)
	for time.Now().Before(deadline) {
		st, err := s.Query()
		if err == nil {
			if st.State == svc.Running {
				return nil
			}
			if st.State == svc.Stopped {
				return fmt.Errorf("%s stopped unexpectedly during startup (check %s)", service.ServiceName, config.DefaultLogPath())
			}
		}
		time.Sleep(250 * time.Millisecond)
	}
	return fmt.Errorf("timed out waiting for %s to enter Running state", service.ServiceName)
}

func removeService() error {
	m, err := mgr.Connect()
	if err != nil {
		return err
	}
	defer m.Disconnect()

	s, err := m.OpenService(service.ServiceName)
	if err != nil {
		return nil // already absent
	}
	defer s.Close()

	stopServiceWait(s, 15*time.Second)
	return s.Delete()
}

func stopServiceWait(s *mgr.Service, timeout time.Duration) {
	st, err := s.Query()
	if err == nil && st.State == svc.Stopped {
		return
	}
	_, _ = s.Control(svc.Stop)
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		st, err = s.Query()
		if err == nil && st.State == svc.Stopped {
			return
		}
		time.Sleep(250 * time.Millisecond)
	}
}

func ensureFirewallRules() error {
	for _, rule := range DefaultFirewallRules() {
		// Delete any existing rule with same name for idempotency
		_ = exec.Command("netsh", "advfirewall", "firewall", "delete", "rule", "name="+rule.Name).Run()

		args := []string{
			"advfirewall", "firewall", "add", "rule",
			"name=" + rule.Name,
			"dir=in",
			"action=allow",
			"protocol=" + rule.Protocol,
			"profile=" + rule.Profiles,
			"enable=yes",
		}
		if rule.LocalPort != "" {
			args = append(args, "localport="+rule.LocalPort)
		}
		if out, err := exec.Command("netsh", args...).CombinedOutput(); err != nil {
			return fmt.Errorf("netsh add rule %q failed: %v (%s)", rule.Name, err, strings.TrimSpace(string(out)))
		}
	}
	return nil
}

func removeFirewallRules() {
	for _, rule := range DefaultFirewallRules() {
		_ = exec.Command("netsh", "advfirewall", "firewall", "delete", "rule", "name="+rule.Name).Run()
	}
}

func setMachineAutostart(exePath string, enable bool) error {
	k, _, err := registry.CreateKey(registry.LOCAL_MACHINE, hklmRunKeyPath, registry.SET_VALUE)
	if err != nil {
		return err
	}
	defer k.Close()

	if !enable {
		err := k.DeleteValue(hklmRunValueName)
		if err == registry.ErrNotExist {
			return nil
		}
		return err
	}
	cmdLine := fmt.Sprintf(`"%s" --tray --minimized --autostart`, exePath)
	return k.SetStringValue(hklmRunValueName, cmdLine)
}

func allUsersShortcutPath() string {
	pd := strings.TrimSpace(os.Getenv("ProgramData"))
	if pd == "" {
		pd = `C:\ProgramData`
	}
	return filepath.Join(pd, "Microsoft", "Windows", "Start Menu", "Programs", shortcutFileName)
}

func createAllUsersShortcut(exePath string) error {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()

	err := ole.CoInitializeEx(0, ole.COINIT_APARTMENTTHREADED)
	if err == nil {
		defer ole.CoUninitialize()
	} else if oleErr, ok := err.(*ole.OleError); ok && oleErr.Code() == 1 {
		defer ole.CoUninitialize()
	} else if oleErr, ok := err.(*ole.OleError); !ok || oleErr.Code() != 0x80010106 {
		return err
	}

	unk, err := oleutil.CreateObject("WScript.Shell")
	if err != nil || unk == nil {
		return err
	}
	defer unk.Release()

	shell, err := unk.QueryInterface(ole.IID_IDispatch)
	if err != nil || shell == nil {
		return err
	}
	defer shell.Release()

	lnkPath := allUsersShortcutPath()
	_ = os.MkdirAll(filepath.Dir(lnkPath), 0o755)
	scVar, err := oleutil.CallMethod(shell, "CreateShortcut", lnkPath)
	if err != nil || scVar == nil {
		return err
	}
	defer scVar.Clear()

	sc := scVar.ToIDispatch()
	if sc == nil {
		return fmt.Errorf("CreateShortcut returned nil dispatch")
	}
	_, _ = oleutil.PutProperty(sc, "TargetPath", exePath)
	_, _ = oleutil.PutProperty(sc, "Arguments", "--tray")
	_, _ = oleutil.PutProperty(sc, "WorkingDirectory", filepath.Dir(exePath))
	_, _ = oleutil.PutProperty(sc, "Description", "LanPulse Client Status & Wake-on-LAN Companion")
	icoPath := filepath.Join(filepath.Dir(exePath), "lanpulse.ico")
	if _, err := os.Stat(icoPath); err == nil {
		_, _ = oleutil.PutProperty(sc, "IconLocation", icoPath+",0")
	}
	_, err = oleutil.CallMethod(sc, "Save")
	return err
}
