package updates

import (
	"fmt"
	"os"
	"strings"
	"sync"
	"time"
)

const DefaultCacheTTL = 30 * time.Minute

// SourceCount tracks pending updates from a named update source (e.g. "Windows Update").
type SourceCount struct {
	Label string
	Count int
}

// Status holds the cached OS update count, summary, and reboot-required flag.
type Status struct {
	UpdatesAvailable int
	UpdatesSummary   string
	RebootRequired   bool
	CheckedAt        time.Time
}

// FormatSummary builds a human-readable summary identical to Linux lanpulse/updates.py.
func FormatSummary(counts []SourceCount, rebootRequired bool) string {
	nonzero := make([]SourceCount, 0, len(counts))
	total := 0
	for _, c := range counts {
		if c.Count > 0 {
			nonzero = append(nonzero, c)
			total += c.Count
		}
	}
	if total > 0 {
		noun := "updates"
		if total == 1 {
			noun = "update"
		}
		var breakdown string
		if len(nonzero) == 1 {
			breakdown = nonzero[0].Label
		} else {
			parts := make([]string, 0, len(nonzero))
			for _, c := range nonzero {
				parts = append(parts, fmt.Sprintf("%d %s", c.Count, c.Label))
			}
			breakdown = strings.Join(parts, ", ")
		}
		summary := fmt.Sprintf("%d pending %s (%s)", total, noun, breakdown)
		if rebootRequired {
			summary += " · Reboot required"
		}
		return summary
	}
	if rebootRequired {
		return "Reboot required to finish applying updates"
	}
	return ""
}

// Cache is a thread-safe non-blocking cache for pending OS updates and reboot-required state.
type Cache struct {
	probeFn  func() Status
	rebootFn func() bool
	ttl      time.Duration

	mu          sync.Mutex
	status      Status
	hasChecked  bool
	lastChecked time.Time
	refreshing  bool
}

// NewCache creates a Cache with custom probe and live reboot-check functions.
func NewCache(probeFn func() Status, rebootFn func() bool, ttl time.Duration) *Cache {
	if probeFn == nil {
		probeFn = ProbePendingUpdates
	}
	if rebootFn == nil {
		rebootFn = IsRebootRequired
	}
	if ttl <= 0 {
		ttl = DefaultCacheTTL
	}
	return &Cache{
		probeFn:  probeFn,
		rebootFn: rebootFn,
		ttl:      ttl,
	}
}

// NewDefaultCache creates a Cache backed by the OS-specific update & reboot probes.
func NewDefaultCache() *Cache {
	return NewCache(ProbePendingUpdates, IsRebootRequired, DefaultCacheTTL)
}

func isProbeDisabledByEnv() bool {
	v := strings.ToLower(strings.TrimSpace(os.Getenv("LANPULSE_DISABLE_UPDATE_PROBE")))
	return v == "1" || v == "true" || v == "yes"
}

// Get returns the cached status immediately and triggers an async refresh if stale.
func (c *Cache) Get(triggerRefresh bool, onUpdated func(Status)) Status {
	if isProbeDisabledByEnv() {
		c.mu.Lock()
		st := c.status
		c.mu.Unlock()
		return st
	}

	now := time.Now()
	c.mu.Lock()
	current := c.status

	if c.hasChecked {
		liveRbt := c.rebootFn()
		if liveRbt != current.RebootRequired {
			summary := current.UpdatesSummary
			if !liveRbt {
				summary = strings.ReplaceAll(summary, " · Reboot required", "")
				if current.UpdatesAvailable == 0 {
					summary = ""
				}
			} else {
				if current.UpdatesAvailable > 0 && !strings.Contains(summary, "Reboot required") {
					summary = summary + " · Reboot required"
				} else if summary == "" {
					summary = "Reboot required to finish applying updates"
				}
			}
			current.RebootRequired = liveRbt
			current.UpdatesSummary = summary
			c.status = current
		}
	}

	needRefresh := !c.hasChecked || now.Sub(c.lastChecked) >= c.ttl
	startWorker := needRefresh && triggerRefresh && !c.refreshing
	if startWorker {
		c.refreshing = true
	}
	c.mu.Unlock()

	if startWorker {
		go func() {
			newStatus := c.probeFn()
			c.mu.Lock()
			old := c.status
			changed := old.UpdatesAvailable != newStatus.UpdatesAvailable ||
				old.UpdatesSummary != newStatus.UpdatesSummary ||
				old.RebootRequired != newStatus.RebootRequired
			c.status = newStatus
			c.hasChecked = true
			c.lastChecked = time.Now()
			c.refreshing = false
			c.mu.Unlock()

			if changed && onUpdated != nil {
				onUpdated(newStatus)
			}
		}()
	}

	return current
}
