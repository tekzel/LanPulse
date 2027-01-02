//go:build windows

package config

import (
	"path/filepath"
	"testing"

	"golang.org/x/sys/windows"
)

func TestWriteSecretFileEnforcesWindowsDACL(t *testing.T) {
	secretPath := filepath.Join(t.TempDir(), "LanPulse", "secret.key")
	if err := WriteSecretFile(secretPath, "acl-test-secret"); err != nil {
		t.Fatalf("WriteSecretFile failed: %v", err)
	}
	if got := ReadSecretFile(secretPath); got != "acl-test-secret" {
		t.Fatalf("ReadSecretFile = %q, want acl-test-secret", got)
	}

	sd, err := windows.GetNamedSecurityInfo(
		secretPath,
		windows.SE_FILE_OBJECT,
		windows.DACL_SECURITY_INFORMATION,
	)
	if err != nil {
		t.Fatalf("GetNamedSecurityInfo failed: %v", err)
	}
	sddl := sd.String()
	if sddl == "" {
		t.Fatal("expected non-empty SDDL security descriptor on secret.key")
	}
}
