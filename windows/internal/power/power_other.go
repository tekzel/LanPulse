//go:build !windows

package power

// NewSystemBackend returns a DryRunBackend on non-Windows hosts.
func NewSystemBackend(_ bool) Backend {
	return &DryRunBackend{}
}
