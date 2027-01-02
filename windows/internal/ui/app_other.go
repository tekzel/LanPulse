//go:build !windows

package ui

import "errors"

func RunTrayApp(_ RunOptions) error {
	return errors.New("Windows tray UI is only supported on Windows")
}

func SignalExistingInstanceShow() bool {
	return false
}

func SignalExistingInstanceQuit() bool {
	return false
}
