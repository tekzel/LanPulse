package config

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
)

// Config holds per-user preferences for the Windows LanPulse Client tray app.
type Config struct {
	Autostart                bool   `json:"autostart"`
	NotifyEnabled            bool   `json:"notify_enabled"`
	NotifyOnSleepWarning     bool   `json:"notify_on_sleep_warning"`
	PopupOnSleepWarning      bool   `json:"popup_on_sleep_warning"`
	CheckUpdatesEnabled      bool   `json:"check_updates_enabled"`
	UpdateCheckIntervalHours int    `json:"update_check_interval_hours"`
	SkippedVersion           string `json:"skipped_version"`
}

// DefaultConfig returns the default per-user configuration matching Linux LanPulse defaults.
func DefaultConfig() Config {
	return Config{
		Autostart:                true,
		NotifyEnabled:            true,
		NotifyOnSleepWarning:     true,
		PopupOnSleepWarning:      true,
		CheckUpdatesEnabled:      true,
		UpdateCheckIntervalHours: 6,
		SkippedVersion:           "",
	}
}

// Clamp bounds numeric settings to valid ranges.
func (c *Config) Clamp() {
	if c.UpdateCheckIntervalHours < 1 {
		c.UpdateCheckIntervalHours = 1
	} else if c.UpdateCheckIntervalHours > 168 {
		c.UpdateCheckIntervalHours = 168
	}
}

// Load reads Config from path, returning DefaultConfig on missing or invalid JSON.
func Load(path string) Config {
	cfg := DefaultConfig()
	if strings.TrimSpace(path) == "" {
		path = DefaultConfigPath()
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		return cfg
	}
	if err := json.Unmarshal(raw, &cfg); err != nil {
		return DefaultConfig()
	}
	cfg.Clamp()
	return cfg
}

// Save atomically persists Config as indented JSON to path.
func Save(path string, cfg Config) error {
	if strings.TrimSpace(path) == "" {
		path = DefaultConfigPath()
	}
	cfg.Clamp()
	data, err := json.MarshalIndent(cfg, "", "  ")
	if err != nil {
		return err
	}
	data = append(data, '\n')
	return atomicWriteFile(path, data, 0o600)
}

// ShouldExitOnAutostart reports whether a tray instance launched with --autostart
// (via machine-wide HKLM\...\Run) should exit silently because this user opted out.
func ShouldExitOnAutostart(autostartFlag bool, cfg Config) bool {
	return autostartFlag && !cfg.Autostart
}

// ReadSecretFile reads and trims the cluster secret from path, returning "" if unreadable.
func ReadSecretFile(path string) string {
	if strings.TrimSpace(path) == "" {
		path = DefaultSecretPath()
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(raw))
}

func atomicWriteFile(path string, data []byte, mode os.FileMode) error {
	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(dir, "."+filepath.Base(path)+".tmp-*")
	if err != nil {
		return err
	}
	tmpName := tmp.Name()
	cleanup := true
	defer func() {
		if cleanup {
			_ = os.Remove(tmpName)
		}
	}()

	if _, err := tmp.Write(data); err != nil {
		_ = tmp.Close()
		return err
	}
	if err := tmp.Sync(); err != nil {
		_ = tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	_ = os.Chmod(tmpName, mode)
	if err := atomicReplace(tmpName, path); err != nil {
		return err
	}
	cleanup = false
	return nil
}
