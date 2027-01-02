//go:build !windows

package updater

import "errors"

func RunElevatedSelfUpdate(stagedPath, targetPath string) error {
	return ApplyStagedBinary(stagedPath, targetPath, nil, nil)
}

func LaunchElevatedSelfUpdate(_, _, _ string) error {
	return errors.New("elevated self-update is only supported on Windows")
}
