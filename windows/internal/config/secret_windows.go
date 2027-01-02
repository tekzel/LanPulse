//go:build windows

package config

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"golang.org/x/sys/windows"
)

// DefaultConfigPath returns %APPDATA%\LanPulse\config.json.
func DefaultConfigPath() string {
	if appData := strings.TrimSpace(os.Getenv("APPDATA")); appData != "" {
		return filepath.Join(appData, "LanPulse", "config.json")
	}
	home, _ := os.UserHomeDir()
	return filepath.Join(home, "AppData", "Roaming", "LanPulse", "config.json")
}

// DefaultProgramDataDir returns C:\ProgramData\LanPulse (or %ProgramData%\LanPulse).
func DefaultProgramDataDir() string {
	if pd := strings.TrimSpace(os.Getenv("ProgramData")); pd != "" {
		return filepath.Join(pd, "LanPulse")
	}
	return `C:\ProgramData\LanPulse`
}

// DefaultSecretPath returns C:\ProgramData\LanPulse\secret.key.
func DefaultSecretPath() string {
	return filepath.Join(DefaultProgramDataDir(), "secret.key")
}

// DefaultLogPath returns C:\ProgramData\LanPulse\agent.log.
func DefaultLogPath() string {
	return filepath.Join(DefaultProgramDataDir(), "agent.log")
}

// DefaultInstallDir returns C:\Program Files\LanPulse.
func DefaultInstallDir() string {
	if pf := strings.TrimSpace(os.Getenv("ProgramFiles")); pf != "" {
		return filepath.Join(pf, "LanPulse")
	}
	return `C:\Program Files\LanPulse`
}

// WriteSecretFile atomically writes secret to path and enforces Windows NTFS ACLs:
// SYSTEM: Full Control, Administrators: Full Control, BUILTIN\Users: Read.
func WriteSecretFile(path string, secret string) error {
	cleaned := strings.TrimSpace(secret)
	if cleaned == "" {
		return errors.New("cluster secret cannot be empty")
	}
	if strings.TrimSpace(path) == "" {
		path = DefaultSecretPath()
	}
	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return err
	}
	// Protect parent directory: SYSTEM/Admins full (inherited), Users read/list
	_ = applySDDL(dir, "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FR;;;BU)")

	if err := atomicWriteFile(path, []byte(cleaned+"\n"), 0o640); err != nil {
		return err
	}
	if err := applySDDL(path, "D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FR;;;BU)"); err != nil {
		return fmt.Errorf("failed setting secret ACL on %s: %w", path, err)
	}
	return nil
}

// WriteOwnerOnlyTempFile writes secret/password to a temp file locked strictly to the current user + SYSTEM/Admins.
func WriteOwnerOnlyTempFile(prefix string, content string) (string, error) {
	f, err := os.CreateTemp("", prefix+"-*.tmp")
	if err != nil {
		return "", err
	}
	name := f.Name()
	if _, err := f.WriteString(content); err != nil {
		_ = f.Close()
		_ = os.Remove(name)
		return "", err
	}
	if err := f.Close(); err != nil {
		_ = os.Remove(name)
		return "", err
	}
	// Owner + SYSTEM + Administrators full control; no other users
	_ = applySDDL(name, "D:P(A;;FA;;;OW)(A;;FA;;;SY)(A;;FA;;;BA)")
	return name, nil
}

func applySDDL(path string, sddl string) error {
	sd, err := windows.SecurityDescriptorFromString(sddl)
	if err != nil {
		return err
	}
	dacl, _, err := sd.DACL()
	if err != nil {
		return err
	}
	return windows.SetNamedSecurityInfo(
		path,
		windows.SE_FILE_OBJECT,
		windows.DACL_SECURITY_INFORMATION|windows.PROTECTED_DACL_SECURITY_INFORMATION,
		nil,
		nil,
		dacl,
		nil,
	)
}

func atomicReplace(src, dst string) error {
	srcPtr, err := windows.UTF16PtrFromString(src)
	if err != nil {
		return err
	}
	dstPtr, err := windows.UTF16PtrFromString(dst)
	if err != nil {
		return err
	}
	return windows.MoveFileEx(srcPtr, dstPtr, windows.MOVEFILE_REPLACE_EXISTING|windows.MOVEFILE_WRITE_THROUGH)
}
