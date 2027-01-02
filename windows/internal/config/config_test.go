package config

import (
	"os"
	"path/filepath"
	"testing"
)

func TestConfigDefaultsAndClamping(t *testing.T) {
	missing := filepath.Join(t.TempDir(), "does-not-exist.json")
	cfg := Load(missing)

	if !cfg.Autostart {
		t.Fatal("expected default Autostart to be true")
	}
	if !cfg.NotifyEnabled || !cfg.NotifyOnSleepWarning || !cfg.PopupOnSleepWarning {
		t.Fatalf("expected notification defaults true, got %+v", cfg)
	}
	if !cfg.CheckUpdatesEnabled || cfg.UpdateCheckIntervalHours != 6 {
		t.Fatalf("unexpected update defaults: %+v", cfg)
	}

	cfg.UpdateCheckIntervalHours = 0
	cfg.Clamp()
	if cfg.UpdateCheckIntervalHours != 1 {
		t.Fatalf("expected clamped min 1, got %d", cfg.UpdateCheckIntervalHours)
	}

	cfg.UpdateCheckIntervalHours = 999
	cfg.Clamp()
	if cfg.UpdateCheckIntervalHours != 168 {
		t.Fatalf("expected clamped max 168, got %d", cfg.UpdateCheckIntervalHours)
	}
}

func TestConfigRoundTripAtomic(t *testing.T) {
	path := filepath.Join(t.TempDir(), "sub", "config.json")
	want := DefaultConfig()
	want.Autostart = false
	want.PopupOnSleepWarning = false
	want.UpdateCheckIntervalHours = 12
	want.SkippedVersion = "0.6.0"

	if err := Save(path, want); err != nil {
		t.Fatalf("Save error: %v", err)
	}
	got := Load(path)
	if got != want {
		t.Fatalf("Load mismatch:\n got: %+v\nwant: %+v", got, want)
	}
}

func TestShouldExitOnAutostart(t *testing.T) {
	optOut := DefaultConfig()
	optOut.Autostart = false

	optIn := DefaultConfig()
	optIn.Autostart = true

	if !ShouldExitOnAutostart(true, optOut) {
		t.Fatal("expected --autostart with Autostart=false to exit silently")
	}
	if ShouldExitOnAutostart(true, optIn) {
		t.Fatal("expected --autostart with Autostart=true to continue running")
	}
	if ShouldExitOnAutostart(false, optOut) {
		t.Fatal("expected manual launch (autostartFlag=false) to continue even when Autostart=false")
	}
}

func TestSecretFileReadWrite(t *testing.T) {
	dir := t.TempDir()
	secretPath := filepath.Join(dir, "LanPulse", "secret.key")

	if got := ReadSecretFile(secretPath); got != "" {
		t.Fatalf("expected empty secret for missing file, got %q", got)
	}

	if err := WriteSecretFile(secretPath, "  my-derived-key-123 \r\n"); err != nil {
		t.Fatalf("WriteSecretFile error: %v", err)
	}
	if got := ReadSecretFile(secretPath); got != "my-derived-key-123" {
		t.Fatalf("ReadSecretFile = %q, want %q", got, "my-derived-key-123")
	}

	// Ensure no leftover temp files
	entries, err := os.ReadDir(filepath.Dir(secretPath))
	if err != nil {
		t.Fatalf("ReadDir error: %v", err)
	}
	if len(entries) != 1 || entries[0].Name() != "secret.key" {
		t.Fatalf("unexpected files in secret dir: %+v", entries)
	}
}
