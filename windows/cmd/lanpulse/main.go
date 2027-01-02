package main

import (
	"context"
	"flag"
	"fmt"
	"io"
	"os"
	"strings"

	"github.com/tekzel/LanPulse/windows/internal/config"
	"github.com/tekzel/LanPulse/windows/internal/ipc"
	"github.com/tekzel/LanPulse/windows/internal/protocol"
	"github.com/tekzel/LanPulse/windows/internal/service"
	"github.com/tekzel/LanPulse/windows/internal/setup"
	"github.com/tekzel/LanPulse/windows/internal/ui"
	"github.com/tekzel/LanPulse/windows/internal/updater"
	"github.com/tekzel/LanPulse/windows/internal/version"
)

type cliDeps struct {
	runTray    func(minimized, noUpdateCheck bool, cfgPath string) error
	runService func(secretFile string) error
}

func main() {
	// If started directly by Windows Service Control Manager, run service immediately.
	if isSvc, err := service.IsWindowsService(); err == nil && isSvc {
		if err := service.Run(config.DefaultSecretPath()); err != nil {
			os.Exit(1)
		}
		os.Exit(0)
	}

	args := os.Args[1:]
	if isCLISubcommand(args) {
		attachParentConsole()
	}

	code := runCLI(args, os.Stdout, os.Stderr, cliDeps{})
	os.Exit(code)
}

func isCLISubcommand(args []string) bool {
	if len(args) == 0 {
		return false
	}
	switch args[0] {
	case "install", "uninstall", "apply-key", "self-update", "status",
		"--version", "-v", "--check-update", "--help", "-h":
		return true
	default:
		return false
	}
}

func runCLI(args []string, stdout, stderr io.Writer, deps cliDeps) int {
	if len(args) > 0 {
		switch args[0] {
		case "install":
			return cmdInstall(args[1:], stdout, stderr)
		case "uninstall":
			return cmdUninstall(args[1:], stdout, stderr)
		case "apply-key":
			return cmdApplyKey(args[1:], stdout, stderr)
		case "self-update":
			return cmdSelfUpdate(args[1:], stdout, stderr)
		case "status":
			return cmdStatus(stdout, stderr)
		}
	}

	fs := flag.NewFlagSet("lanpulse", flag.ContinueOnError)
	fs.SetOutput(stderr)
	showVersion := fs.Bool("version", false, "Print LanPulse version and exit")
	runSvc := fs.Bool("service", false, "Run as Windows background service")
	runTray := fs.Bool("tray", false, "Run as system tray companion (default)")
	minimized := fs.Bool("minimized", false, "Start minimized to system tray")
	autostart := fs.Bool("autostart", false, "Launched via machine-wide login Run entry (honors per-user opt-out)")
	checkUpdate := fs.Bool("check-update", false, "Check GitHub Releases for a newer Windows version and exit")
	noUpdateCheck := fs.Bool("no-update-check", false, "Disable startup update check")
	cfgPath := fs.String("config", config.DefaultConfigPath(), "Path to user config.json")
	secretFile := fs.String("secret-file", config.DefaultSecretPath(), "Path to cluster secret.key")

	if err := fs.Parse(args); err != nil {
		if err == flag.ErrHelp {
			return 0
		}
		return 2
	}

	if *showVersion {
		fmt.Fprintf(stdout, "%s %s\n", version.AppName, version.Version)
		return 0
	}

	if *checkUpdate {
		res := updater.CheckForUpdate(context.Background(), nil, updater.CheckOptions{
			CurrentVersion: version.Version,
			RespectEnv:     false,
		})
		fmt.Fprintln(stdout, res.Message)
		if res.Status == "offline" {
			return 1
		}
		return 0
	}

	if *runSvc {
		fn := deps.runService
		if fn == nil {
			fn = service.Run
		}
		if err := fn(*secretFile); err != nil {
			fmt.Fprintf(stderr, "Service error: %v\n", err)
			return 1
		}
		return 0
	}

	_ = *runTray // default mode when not --service
	cfg := config.Load(*cfgPath)
	if config.ShouldExitOnAutostart(*autostart, cfg) {
		return 0
	}

	trayFn := deps.runTray
	if trayFn == nil {
		trayFn = func(min, noUpd bool, cPath string) error {
			exePath, _ := os.Executable()
			return ui.RunTrayApp(ui.RunOptions{
				Minimized:     min,
				NoUpdateCheck: noUpd,
				ConfigPath:    cPath,
				SecretPath:    *secretFile,
				PipeName:      ipc.PipeName,
				ApplyKeyElevated: func(secret string) error {
					return setup.ApplyKeyElevated(exePath, secret)
				},
				RunElevatedUpdate: func(stagedPath string) error {
					return updater.LaunchElevatedSelfUpdate(exePath, stagedPath, exePath)
				},
			})
		}
	}

	if err := trayFn(*minimized, *noUpdateCheck, *cfgPath); err != nil {
		fmt.Fprintf(stderr, "LanPulse tray error: %v\n", err)
		return 1
	}
	return 0
}

func cmdInstall(args []string, stdout, stderr io.Writer) int {
	fs := flag.NewFlagSet("install", flag.ContinueOnError)
	fs.SetOutput(stderr)
	exePath := fs.String("exe-path", "", "Path to installed lanpulse.exe (defaults to current executable)")
	secretPath := fs.String("secret-file", config.DefaultSecretPath(), "Path to cluster secret.key")
	secret := fs.String("secret", "", "Raw cluster secret to write")
	password := fs.String("password", "", "Pairing password to derive into cluster key")
	noAutostart := fs.Bool("no-autostart", false, "Do not register HKLM machine-wide tray autostart")
	if err := fs.Parse(args); err != nil {
		return 2
	}

	effectiveSecret := strings.TrimSpace(*secret)
	if strings.TrimSpace(*password) != "" {
		derived, err := protocol.DeriveSecretFromPassword(*password)
		if err != nil {
			fmt.Fprintf(stderr, "Error deriving key: %v\n", err)
			return 1
		}
		effectiveSecret = derived
	}

	if err := setup.Install(setup.InstallOptions{
		ExePath:     *exePath,
		SecretPath:  *secretPath,
		Secret:      effectiveSecret,
		NoAutostart: *noAutostart,
	}); err != nil {
		fmt.Fprintf(stderr, "Install failed: %v\n", err)
		return 1
	}
	fmt.Fprintln(stdout, "LanPulse Windows client installed and LanPulseAgent service started.")
	return 0
}

func cmdUninstall(args []string, stdout, stderr io.Writer) int {
	fs := flag.NewFlagSet("uninstall", flag.ContinueOnError)
	fs.SetOutput(stderr)
	purge := fs.Bool("purge", false, "Also remove C:\\ProgramData\\LanPulse (secret.key and logs)")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	if err := setup.Uninstall(*purge); err != nil {
		fmt.Fprintf(stderr, "Uninstall failed: %v\n", err)
		return 1
	}
	fmt.Fprintln(stdout, "LanPulse Windows client uninstalled.")
	return 0
}

func cmdApplyKey(args []string, stdout, stderr io.Writer) int {
	fs := flag.NewFlagSet("apply-key", flag.ContinueOnError)
	fs.SetOutput(stderr)
	keyFile := fs.String("file", "", "Read raw cluster secret from file")
	pwFile := fs.String("password-file", "", "Read pairing password from file and derive 256-bit cluster key")
	useStdin := fs.Bool("stdin", false, "Read raw cluster secret from stdin")
	deleteFile := fs.Bool("delete-file", false, "Delete the input file immediately after reading")
	secretPath := fs.String("secret-file", config.DefaultSecretPath(), "Target secret.key path")
	if err := fs.Parse(args); err != nil {
		return 2
	}

	var secret string
	switch {
	case *pwFile != "":
		pw, err := setup.ReadKeyFile(*pwFile, *deleteFile)
		if err != nil {
			fmt.Fprintf(stderr, "Failed reading password file: %v\n", err)
			return 1
		}
		derived, err := protocol.DeriveSecretFromPassword(pw)
		if err != nil {
			fmt.Fprintf(stderr, "Failed deriving key: %v\n", err)
			return 1
		}
		secret = derived
	case *keyFile != "":
		val, err := setup.ReadKeyFile(*keyFile, *deleteFile)
		if err != nil {
			fmt.Fprintf(stderr, "Failed reading key file: %v\n", err)
			return 1
		}
		secret = val
	case *useStdin:
		raw, err := io.ReadAll(io.LimitReader(os.Stdin, 4096))
		if err != nil {
			fmt.Fprintf(stderr, "Failed reading stdin: %v\n", err)
			return 1
		}
		secret = strings.TrimSpace(string(raw))
	default:
		fmt.Fprintln(stderr, "Usage: lanpulse apply-key (--file <path> | --password-file <path> | --stdin) [--delete-file]")
		return 2
	}

	if err := setup.ApplyKey(secret, *secretPath); err != nil {
		fmt.Fprintf(stderr, "Failed applying cluster key: %v\n", err)
		return 1
	}
	fmt.Fprintln(stdout, "Cluster key saved and LanPulseAgent notified.")
	return 0
}

func cmdSelfUpdate(args []string, stdout, stderr io.Writer) int {
	fs := flag.NewFlagSet("self-update", flag.ContinueOnError)
	fs.SetOutput(stderr)
	source := fs.String("source", "", "Path to verified staged .exe binary")
	target := fs.String("target", "", "Path to installed lanpulse.exe to replace")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	if strings.TrimSpace(*source) == "" || strings.TrimSpace(*target) == "" {
		fmt.Fprintln(stderr, "Usage: lanpulse self-update --source <staged.exe> --target <installed.exe>")
		return 2
	}
	if err := updater.RunElevatedSelfUpdate(*source, *target); err != nil {
		fmt.Fprintf(stderr, "Self-update failed: %v\n", err)
		return 1
	}
	fmt.Fprintln(stdout, "LanPulse updated and LanPulseAgent restarted.")
	return 0
}

func cmdStatus(stdout, stderr io.Writer) int {
	client := ipc.NewClient(ipc.PipeName)
	resp, err := client.SendCommand("status")
	if err != nil || !resp.OK || resp.Snapshot == nil {
		fmt.Fprintf(stderr, "LanPulseAgent service is not reachable: %v\n", err)
		return 1
	}
	s := resp.Snapshot
	fmt.Fprintf(stdout, "Host:    %s (%s)\n", s.Name, s.ID)
	fmt.Fprintf(stdout, "State:   %s\n", s.State)
	fmt.Fprintf(stdout, "IP/MAC:  %s / %s\n", s.IP, s.MAC)
	fmt.Fprintf(stdout, "OS:      %s\n", s.OS)
	fmt.Fprintf(stdout, "Paired:  %v\n", s.Paired)
	fmt.Fprintf(stdout, "WoL:     %v\n", s.WoLEnabled)
	fmt.Fprintf(stdout, "Services:%v\n", s.Services)
	if s.UpdatesSummary != "" {
		fmt.Fprintf(stdout, "Updates: %s\n", s.UpdatesSummary)
	}
	return 0
}
