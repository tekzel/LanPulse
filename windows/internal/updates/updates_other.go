//go:build !windows

package updates

import "time"

func IsRebootRequired() bool {
	return false
}

func ProbePendingUpdates() Status {
	return Status{CheckedAt: time.Now()}
}
