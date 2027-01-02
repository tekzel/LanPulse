package updates

import (
	"sync/atomic"
	"testing"
	"time"
)

func TestFormatSummaryMatchesLinux(t *testing.T) {
	cases := []struct {
		counts []SourceCount
		reboot bool
		want   string
	}{
		{[]SourceCount{{Label: "Windows Update", Count: 1}}, false, "1 pending update (Windows Update)"},
		{[]SourceCount{{Label: "Windows Update", Count: 3}}, true, "3 pending updates (Windows Update) · Reboot required"},
		{nil, true, "Reboot required to finish applying updates"},
		{nil, false, ""},
		{[]SourceCount{{Label: "Windows Update", Count: 2}, {Label: "Drivers", Count: 1}}, false, "3 pending updates (2 Windows Update, 1 Drivers)"},
	}
	for _, tc := range cases {
		if got := FormatSummary(tc.counts, tc.reboot); got != tc.want {
			t.Errorf("FormatSummary(%+v, %v) = %q, want %q", tc.counts, tc.reboot, got, tc.want)
		}
	}
}

func TestCacheNonBlockingAndLiveReboot(t *testing.T) {
	var rebootFlag atomic.Bool
	doneCh := make(chan Status, 1)

	probeFn := func() Status {
		time.Sleep(15 * time.Millisecond)
		rbt := rebootFlag.Load()
		return Status{
			UpdatesAvailable: 2,
			UpdatesSummary:   FormatSummary([]SourceCount{{Label: "Windows Update", Count: 2}}, rbt),
			RebootRequired:   rbt,
			CheckedAt:        time.Now(),
		}
	}

	cache := NewCache(probeFn, rebootFlag.Load, 30*time.Minute)

	// Initial call is non-blocking and triggers async refresh
	initial := cache.Get(true, func(st Status) {
		doneCh <- st
	})
	if initial.UpdatesAvailable != 0 {
		t.Fatalf("expected immediate empty initial status, got %+v", initial)
	}

	select {
	case st := <-doneCh:
		if st.UpdatesAvailable != 2 || st.RebootRequired {
			t.Fatalf("unexpected refreshed status: %+v", st)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("timed out waiting for async update probe callback")
	}

	// Flipping rebootFlag updates immediately on next Get without waiting for TTL
	rebootFlag.Store(true)
	live := cache.Get(false, nil)
	if !live.RebootRequired || live.UpdatesSummary != "2 pending updates (Windows Update) · Reboot required" {
		t.Fatalf("expected live reboot update, got %+v", live)
	}

	rebootFlag.Store(false)
	live2 := cache.Get(false, nil)
	if live2.RebootRequired || live2.UpdatesSummary != "2 pending updates (Windows Update)" {
		t.Fatalf("expected reboot cleared, got %+v", live2)
	}
}

func TestCacheRespectsDisableEnv(t *testing.T) {
	t.Setenv("LANPULSE_DISABLE_UPDATE_PROBE", "1")
	called := false
	cache := NewCache(func() Status {
		called = true
		return Status{UpdatesAvailable: 5}
	}, func() bool { return true }, time.Minute)

	st := cache.Get(true, nil)
	time.Sleep(20 * time.Millisecond)
	if called || st.UpdatesAvailable != 0 || st.RebootRequired {
		t.Fatalf("expected probe disabled via env, called=%v st=%+v", called, st)
	}
}

func TestCacheLiveRebootBeforeInitialProbe(t *testing.T) {
	cache := NewCache(func() Status {
		time.Sleep(50 * time.Millisecond)
		return Status{RebootRequired: true, UpdatesSummary: "Reboot required to finish applying updates"}
	}, func() bool { return true }, time.Hour)

	// Even before async probe finishes, Get(false, nil) must reflect live RebootRequired
	st := cache.Get(false, nil)
	if !st.RebootRequired || st.UpdatesSummary == "" {
		t.Fatalf("expected immediate live reboot status before initial probe, got %+v", st)
	}
}
