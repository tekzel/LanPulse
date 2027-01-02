//go:build windows

package netinfo

import (
	"testing"
	"time"

	"github.com/tekzel/LanPulse/windows/internal/updates"
)

func TestWindowsSystemProviderSmoke(t *testing.T) {
	upd := updates.NewCache(func() updates.Status { return updates.Status{} }, func() bool { return false }, time.Hour)
	prov := NewSystemProvider(upd)
	info := prov.GetLocalHostInfo(47557)
	if len(info.ID) != 16 {
		t.Fatalf("expected 16-hex-char peer ID, got %q", info.ID)
	}
	if info.Name == "" || info.OS == "" {
		t.Fatalf("expected non-empty hostname and OS, got name=%q os=%q", info.Name, info.OS)
	}
	if len(info.BroadcastAddrs) == 0 {
		t.Fatal("expected at least 255.255.255.255 in BroadcastAddrs")
	}
}
