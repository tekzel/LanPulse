package power

import "fmt"

// Backend executes local OS power transitions (suspend, hibernate, reboot, poweroff).
type Backend interface {
	Execute(action string) error
}

// DryRunBackend logs or records actions without executing OS power calls.
type DryRunBackend struct {
	LogFn func(msg string)
}

func (d *DryRunBackend) Execute(action string) error {
	switch action {
	case "suspend", "hibernate", "reboot", "poweroff":
		if d.LogFn != nil {
			d.LogFn(fmt.Sprintf("[dry-run] would execute power action: %s", action))
		}
		return nil
	default:
		return fmt.Errorf("unsupported power action: %s", action)
	}
}
