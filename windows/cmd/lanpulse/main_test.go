package main

import (
	"bytes"
	"path/filepath"
	"strings"
	"testing"

	"github.com/tekzel/LanPulse/windows/internal/config"
	"github.com/tekzel/LanPulse/windows/internal/version"
)

func TestCLIVersionFlag(t *testing.T) {
	var out bytes.Buffer
	code := runCLI([]string{"--version"}, &out, &out, cliDeps{})
	if code != 0 {
		t.Fatalf("expected exit 0, got %d (out=%q)", code, out.String())
	}
	want := version.AppName + " " + version.Version
	if strings.TrimSpace(out.String()) != want {
		t.Fatalf("--version output = %q, want %q", strings.TrimSpace(out.String()), want)
	}
}

func TestCLIAutostartOptOut(t *testing.T) {
	cfgPath := filepath.Join(t.TempDir(), "config.json")
	cfg := config.DefaultConfig()
	cfg.Autostart = false
	if err := config.Save(cfgPath, cfg); err != nil {
		t.Fatalf("Save config: %v", err)
	}

	trayLaunched := false
	var out bytes.Buffer
	code := runCLI(
		[]string{"--tray", "--minimized", "--autostart", "--config", cfgPath},
		&out,
		&out,
		cliDeps{
			runTray: func(_ bool, _ bool, _ string) error {
				trayLaunched = true
				return nil
			},
		},
	)
	if code != 0 {
		t.Fatalf("expected exit 0 on autostart opt-out, got %d", code)
	}
	if trayLaunched {
		t.Fatal("tray must NOT launch when --autostart is passed and user opted out")
	}

	// Manual launch without --autostart MUST still launch tray
	code = runCLI(
		[]string{"--tray", "--config", cfgPath},
		&out,
		&out,
		cliDeps{
			runTray: func(_ bool, _ bool, _ string) error {
				trayLaunched = true
				return nil
			},
		},
	)
	if code != 0 || !trayLaunched {
		t.Fatalf("expected manual launch to start tray, code=%d launched=%v", code, trayLaunched)
	}
}

func TestCLIApplyKeyPasswordFile(t *testing.T) {
	dir := t.TempDir()
	pwFile := filepath.Join(dir, "pw.tmp")
	secretPath := filepath.Join(dir, "secret.key")
	if err := config.WriteSecretFile(pwFile, "test-pass"); err != nil {
		t.Fatalf("write pw file: %v", err)
	}

	var out bytes.Buffer
	code := runCLI(
		[]string{"apply-key", "--password-file", pwFile, "--delete-file", "--secret-file", secretPath},
		&out,
		&out,
		cliDeps{},
	)
	if code != 0 {
		t.Fatalf("apply-key --password-file failed with code %d: %s", code, out.String())
	}
	got := config.ReadSecretFile(secretPath)
	want := "UDLSf53qUQq_PKxTpRl4aD59-9zAcBCWRAB2Z7t1AKM"
	if got != want {
		t.Fatalf("derived secret = %q, want %q", got, want)
	}
}
