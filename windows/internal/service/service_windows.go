//go:build windows

package service

import (
	"log"
	"os"
	"path/filepath"
	"time"

	"github.com/tekzel/LanPulse/windows/internal/agent"
	"github.com/tekzel/LanPulse/windows/internal/config"
	"github.com/tekzel/LanPulse/windows/internal/ipc"
	"github.com/tekzel/LanPulse/windows/internal/netinfo"
	"github.com/tekzel/LanPulse/windows/internal/power"
	"github.com/tekzel/LanPulse/windows/internal/updates"
	"github.com/tekzel/LanPulse/windows/internal/version"
	"golang.org/x/sys/windows/svc"
)

const (
	ServiceName = "LanPulseAgent"
	DisplayName = "LanPulse Client Agent"
	Description = "Broadcasts LAN power state and handles HMAC-authenticated remote power commands for LanPulse."

	pbtAPMSuspend        = 0x0004
	pbtAPMResumeSuspend  = 0x0007
	pbtAPMResumeAuto     = 0x0012
	maxLogFileSizeBytes  = 2 * 1024 * 1024
)

// IsWindowsService reports whether the process is running under the Windows Service Control Manager.
func IsWindowsService() (bool, error) {
	return svc.IsWindowsService()
}

type lanPulseService struct {
	secretFile string
}

func (s *lanPulseService) Execute(_ []string, r <-chan svc.ChangeRequest, changes chan<- svc.Status) (bool, uint32) {
	// Per Microsoft SCM docs, specify AcceptPreShutdown instead of combining with AcceptShutdown.
	const acceptedControls = svc.AcceptStop | svc.AcceptPreShutdown | svc.AcceptPowerEvent

	changes <- svc.Status{State: svc.StartPending, WaitHint: 5000}

	logFile := setupRotatingLog(config.DefaultLogPath())
	if logFile != nil {
		defer logFile.Close()
	}

	updCache := updates.NewDefaultCache()
	hostProv := netinfo.NewSystemProvider(updCache)
	pwr := power.NewSystemBackend(false)

	ag := agent.New(agent.Options{
		SecretFile:        s.secretFile,
		UDPPort:           version.UDPPort,
		TCPPort:           version.AgentTCPPort,
		HeartbeatInterval: time.Duration(version.HeartbeatIntervalSec) * time.Second,
		HostProvider:      hostProv,
		PowerBackend:      pwr,
		UpdatesCache:      updCache,
	})

	if err := ag.Start(); err != nil {
		log.Printf("LanPulse service failed starting agent: %v", err)
		return false, 1
	}

	pipeSrv := ipc.NewServer(ag)
	if err := pipeSrv.Start(); err != nil {
		log.Printf("LanPulse service warning: IPC pipe start failed: %v", err)
	}

	log.Printf("LanPulseAgent v%s started (peer_id=%s, tcp=%d, udp=%d)",
		version.Version, ag.PeerID(), ag.ActualTCPPort(), version.UDPPort)
	changes <- svc.Status{State: svc.Running, Accepts: acceptedControls}

loop:
	for req := range r {
		switch req.Cmd {
		case svc.Interrogate:
			changes <- req.CurrentStatus

		case svc.PowerEvent:
			switch req.EventType {
			case pbtAPMSuspend:
				log.Printf("PowerEvent PBT_APMSUSPEND -> broadcasting asleep")
				ag.BroadcastState("STATE_CHANGE", "asleep", 3, 40*time.Millisecond, nil)
			case pbtAPMResumeAuto, pbtAPMResumeSuspend:
				log.Printf("PowerEvent resume (0x%x) -> scheduling awake announcement", req.EventType)
				go func() {
					time.Sleep(1500 * time.Millisecond)
					ag.BroadcastState("HEARTBEAT", "awake", 2, 100*time.Millisecond, nil)
					pipeSrv.BroadcastSnapshot(ag.Snapshot())
				}()
			}

		case svc.PreShutdown, svc.Shutdown:
			state := "off"
			if lastAct, at := ag.LastRequestedPowerAction(); lastAct == "reboot" && time.Since(at) <= 15*time.Second {
				state = "rebooting"
			}
			log.Printf("Service control %v -> broadcasting %s", req.Cmd, state)
			changes <- svc.Status{State: svc.StopPending, WaitHint: 3000}
			ag.BroadcastState("STATE_CHANGE", state, 3, 40*time.Millisecond, nil)
			break loop

		case svc.Stop:
			log.Printf("Service stop requested")
			changes <- svc.Status{State: svc.StopPending, WaitHint: 3000}
			break loop
		}
	}

	pipeSrv.Stop()
	ag.Stop()
	log.Printf("LanPulseAgent stopped cleanly")
	return false, 0
}

// Run starts the Windows Service dispatcher loop.
func Run(secretFile string) error {
	if secretFile == "" {
		secretFile = config.DefaultSecretPath()
	}
	return svc.Run(ServiceName, &lanPulseService{secretFile: secretFile})
}

func setupRotatingLog(path string) *os.File {
	_ = os.MkdirAll(filepath.Dir(path), 0o750)
	if info, err := os.Stat(path); err == nil && info.Size() >= maxLogFileSizeBytes {
		_ = os.Remove(path + ".1")
		_ = os.Rename(path, path+".1")
	}
	f, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o640)
	if err != nil {
		return nil
	}
	log.SetOutput(f)
	log.SetFlags(log.LstdFlags | log.Lmicroseconds)
	return f
}
