//go:build !windows

package service

import "errors"

const (
	ServiceName = "LanPulseAgent"
	DisplayName = "LanPulse Client Agent"
	Description = "Broadcasts LAN power state and handles HMAC-authenticated remote power commands for LanPulse."
)

func IsWindowsService() (bool, error) {
	return false, nil
}

func Run(_ string) error {
	return errors.New("Windows Service mode is only supported on Windows")
}
