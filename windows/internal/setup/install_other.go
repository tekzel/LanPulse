//go:build !windows

package setup

import "errors"

func Install(_ InstallOptions) error {
	return errors.New("native Windows install is only supported on Windows")
}

func Uninstall(_ bool) error {
	return errors.New("native Windows uninstall is only supported on Windows")
}

func ApplyKeyElevated(_, _ string) error {
	return errors.New("elevated key apply is only supported on Windows")
}
