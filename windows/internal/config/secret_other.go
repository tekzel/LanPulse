//go:build !windows

package config

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
)

func DefaultConfigPath() string {
	home, _ := os.UserHomeDir()
	return filepath.Join(home, ".config", "lanpulse", "windows-client.json")
}

func DefaultProgramDataDir() string {
	return "/etc/lanpulse"
}

func DefaultSecretPath() string {
	return filepath.Join(DefaultProgramDataDir(), "secret.key")
}

func DefaultLogPath() string {
	return filepath.Join(os.TempDir(), "lanpulse-agent.log")
}

func DefaultInstallDir() string {
	return "/opt/lanpulse"
}

func WriteSecretFile(path string, secret string) error {
	cleaned := strings.TrimSpace(secret)
	if cleaned == "" {
		return errors.New("cluster secret cannot be empty")
	}
	if strings.TrimSpace(path) == "" {
		path = DefaultSecretPath()
	}
	return atomicWriteFile(path, []byte(cleaned+"\n"), 0o640)
}

func WriteOwnerOnlyTempFile(prefix string, content string) (string, error) {
	f, err := os.CreateTemp("", prefix+"-*.tmp")
	if err != nil {
		return "", err
	}
	name := f.Name()
	_ = os.Chmod(name, 0o600)
	if _, err := f.WriteString(content); err != nil {
		_ = f.Close()
		_ = os.Remove(name)
		return "", err
	}
	if err := f.Close(); err != nil {
		_ = os.Remove(name)
		return "", err
	}
	return name, nil
}

func atomicReplace(src, dst string) error {
	return os.Rename(src, dst)
}
