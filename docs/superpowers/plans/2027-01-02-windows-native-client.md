# Native Windows Client for LanPulse Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a zero-dependency native Windows client (`lanpulse.exe`) in pure Go under `windows/` inside `tekzel/LanPulse` with full Linux `--client` parity: background Windows Service, dark-themed native Win32 system tray companion, byte-for-byte wire compatibility with Linux LanPulse v1, one-click GitHub Releases self-updater, PowerShell one-liner installer, and GitHub Actions CI/release builds for `windows/amd64` and `windows/arm64`.

**Architecture:** Single unified Go executable (`CGO_ENABLED=0`, `-H=windowsgui`) running as the `LanPulseAgent` Windows Service (`--service`, `LocalSystem`) to own `UDP :47555`, `TCP :47557`, power hooks (`SERVICE_CONTROL_POWEREVENT` + `SERVICE_CONTROL_PRESHUTDOWN`), and telemetry, while streaming real-time status and accepting `cancel_sleep` over a local-only Named Pipe (`\\.\pipe\LanPulseClient`) to user-session tray instances (`--tray`). Platform-specific Win32 syscalls are isolated behind clean Go interfaces and `*_windows.go` / `*_other.go` build-tagged files so core protocol, agent, updater, config, icon, and Go↔Python interop tests run natively on Linux as well as Windows.

**Tech Stack:** Go 1.24+ (`CGO_ENABLED=0`, stdlib `crypto/pbkdf2`, `crypto/hmac`, `crypto/sha256`), `golang.org/x/sys/windows` (SCM service, Registry, NTFS ACLs, Win32 APIs), `github.com/go-ole/go-ole` (offline WUA COM search & Windows Firewall COM query), PowerShell 5.1+/7 (`windows/install.ps1`), GitHub Actions (`ubuntu-latest` + `windows-latest`), Python 3 stdlib (existing `lanpulse` interop verification).

**Spec:** `docs/superpowers/specs/2027-01-02-windows-native-client-design.md`

## Global Constraints

- Pure Go with `CGO_ENABLED=0`; must cross-compile cleanly on Linux for both `GOOS=windows GOARCH=amd64` and `GOOS=windows GOARCH=arm64` with `-ldflags "-H=windowsgui -s -w"`.
- Zero external runtime prerequisites on Windows 10 (1809+) and Windows 11 (no Python, Qt, VC++ redistributable, or WebView2).
- Exact LanPulse Protocol v1 compatibility: `PROTOCOL_VERSION = 1`, `UDP_PORT = 47555`, `AGENT_TCP_PORT = 47557`, `HEARTBEAT_INTERVAL = 15s`, `TIMESTAMP_SKEW = 30s`, `NONCE_TTL = 60s`.
- Exact PBKDF2-HMAC-SHA256 derivation: `password.TrimSpace()`, salt `"LanPulse-Cluster-Key-v1"`, `200000` iterations, `32` bytes, URL-safe base64 without `=` padding.
- Exact Python `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=True)` canonicalization for HMAC-SHA256 signing/verification (no HTML escaping of `<>&`, lowercase `\uXXXX` escaping for non-ASCII).
- Strictly graceful `reboot` and `poweroff` (`InitiateSystemShutdownExW` with `bForceAppsClosed = FALSE`).
- Windows Firewall inbound rules (`UDP 47555`, `TCP 47557`, `ICMPv4-In` Echo Request type 8) MUST be scoped strictly to `Profile = Private, Domain` (never `Public`).
- `C:\ProgramData\LanPulse\secret.key` ACL grants `SYSTEM: Full`, `Administrators: Full`, `BUILTIN\Users: Read`; modifying the key requires UAC elevation and never passes the raw key in command-line arguments.
- Tray autostart is machine-wide (`HKLM\Software\Microsoft\Windows\CurrentVersion\Run\LanPulse` with `--tray --minimized --autostart`) with a per-user `autostart` opt-out in `%APPDATA%\LanPulse\config.json` (default `true`).
- Existing Linux `python3 -m unittest discover -s tests -v` suite must continue passing with zero regressions.

## Review Focus

1. **Non-ASCII / HTML chars & float `countdown_until` HMAC parity:** Envelopes containing `·` (`\u00b7` in `updates_summary`), `<>&`, or whole-number float timestamps must produce byte-identical `CanonicalJSON` and HMAC-SHA256 digests between Go and Python (`Task 1`, `Task 4`).
2. **Replay, clock skew, target mismatch, and empty secret rejection:** TCP power RPCs with stale timestamps (>30s), replayed nonces, mismatched `target_id`, or unconfigured secrets must be rejected deterministically without scheduling power actions (`Task 1`, `Task 4`).
3. **Windows default port 445 false-positive `"smb"` advertisement:** When TCP `445` is listening but only hidden/admin shares (`C$`, `ADMIN$`, `IPC$`) exist or SMB firewall rule is disabled, `"smb"` must NOT be advertised in `services` (`Task 3`).
4. **GitHub Releases 404 / missing asset / SHA-256 mismatch in self-updater:** Missing releases or corrupted downloads must fail safely without corrupting `lanpulse.exe` or nagging with unhandled errors, and failed swaps must roll back to `.old` (`Task 6`).
5. **Per-user opt-out under machine-wide `--autostart`:** When Windows launches `lanpulse.exe --tray --minimized --autostart` via `HKLM\...\Run`, a user who set `autostart: false` in `%APPDATA%\LanPulse\config.json` must have the process exit silently with code 0 without creating a tray icon (`Task 2`, `Task 8`).

---

## File Structure Map

- `windows/go.mod`, `windows/go.sum` — Go module (`github.com/tekzel/LanPulse/windows`) with `golang.org/x/sys` and `github.com/go-ole/go-ole`.
- `windows/internal/version/version.go` — Current semantic version (`0.5.7`), protocol constants, repo URL, and default port constants.
- `windows/internal/protocol/` — `canonical.go`, `pbkdf2.go`, `protocol.go`, `protocol_test.go`.
- `windows/internal/config/` — `config.go`, `secret_windows.go`, `secret_other.go`, `config_test.go`.
- `windows/internal/netinfo/` — `netinfo.go`, `smb_filter.go`, `netinfo_windows.go`, `netinfo_other.go`, `netinfo_test.go`.
- `windows/internal/updates/` — `updates.go`, `updates_windows.go`, `updates_other.go`, `updates_test.go`.
- `windows/internal/power/` — `power.go`, `power_windows.go`, `power_other.go`.
- `windows/internal/agent/` — `agent.go`, `agent_test.go`.
- `windows/internal/ipc/` — `protocol.go`, `pipe_windows.go`, `pipe_other.go`, `ipc_test.go`.
- `windows/internal/service/` — `service_windows.go`, `service_other.go`.
- `windows/internal/updater/` — `updater.go`, `swap_windows.go`, `swap_other.go`, `updater_test.go`.
- `windows/internal/ui/` — `icon.go`, `icon_test.go`, `theme_windows.go`, `tray_windows.go`, `window_windows.go`, `settings_windows.go`, `update_dialog_windows.go`, `app_windows.go`, `app_other.go`.
- `windows/internal/setup/` — `setup.go`, `install_windows.go`, `install_other.go`, `setup_test.go`.
- `windows/cmd/lanpulse/` — `main.go`, `console_windows.go`, `console_other.go`, `main_test.go`.
- `windows/scripts/interop_test.py` — Automated Go ↔ Python wire protocol, PBKDF2, and live RPC/UDP interoperability test.
- `windows/install.ps1` — PowerShell one-liner installer and host setup wizard (WoL + Fast Startup, SSH, RDP, SMB, Firewall, Service, Tray).
- `scripts/bump-version.sh` — Updated to also bump `windows/internal/version/version.go`.
- `.github/workflows/windows-client.yml` — CI test + Go↔Python interop + Windows `amd64`/`arm64` build & Release uploader.
- `README.md` — Updated with Windows Client installation and feature documentation.

---

### Task 1: Go Module, Version Constants, and Protocol / PBKDF2 / CanonicalJSON

**Files:**
- Create: `windows/go.mod`
- Create: `windows/internal/version/version.go`
- Create: `windows/internal/protocol/canonical.go`
- Create: `windows/internal/protocol/pbkdf2.go`
- Create: `windows/internal/protocol/protocol.go`
- Test: `windows/internal/protocol/protocol_test.go`

**Interfaces:**
- Consumes: Go 1.24 stdlib (`crypto/pbkdf2`, `crypto/hmac`, `crypto/sha256`, `encoding/base64`, `encoding/hex`, `encoding/json`, `net`, `sync`, `time`).
- Produces:
  - `version.Version` (`"0.5.7"`), `version.AppName` (`"LanPulse"`), `version.RepoOwner` (`"tekzel"`), `version.RepoName` (`"LanPulse"`), `version.RepoURL`, `version.ProtocolVersion` (`1`), `version.UDPPort` (`47555`), `version.AgentTCPPort` (`47557`), `version.HeartbeatIntervalSec` (`15`), `version.TimestampSkewSec` (`30.0`), `version.NonceTTLSec` (`60.0`)
  - `protocol.CanonicalJSON(payload map[string]any) ([]byte, error)`
  - `protocol.DeriveSecretFromPassword(password string) (string, error)`
  - `protocol.GenerateSecret() (string, error)`
  - `protocol.SignMessage(payload map[string]any, secret string) (map[string]any, error)`
  - `protocol.VerifySignature(payload map[string]any, secret string) bool`
  - `protocol.VerifyMessage(payload map[string]any, secret string, cache *NonceCache, maxSkew float64, now float64) (bool, string)`
  - `protocol.NewNonceCache(ttl time.Duration) *NonceCache` with `(*NonceCache).CheckAndAdd(nonce string, now float64) bool`
  - `protocol.NormalizeMAC(mac string) (string, error)`
  - `protocol.BroadcastUDPJSON(payload map[string]any, udpPort int, addrs []string, repeats int, delay time.Duration) int`
  - `protocol.Float(v float64) PythonFloat` (explicit float type that always emits `.0` when integral so `countdown_until` matches Python `json.dumps` float formatting)

- [ ] **Step 1: Initialize `windows/go.mod` and `windows/internal/version/version.go`**

Create `windows/go.mod` (`module github.com/tekzel/LanPulse/windows`, `go 1.24`) and `windows/internal/version/version.go` defining `Version = "0.5.7"` and all LanPulse v1 protocol constants matching `lanpulse/__init__.py`.

- [ ] **Step 2: Write failing tests in `windows/internal/protocol/protocol_test.go`**

Include tests covering:
- `TestDeriveSecretFromPasswordParity`: pin exact known output matching `python3 -c 'from lanpulse.config import derive_secret_from_password; print(derive_secret_from_password("test-pass"))'` for ASCII, padded whitespace `"  test-pass \n"`, and Unicode `"pässwörd-⚡"`, plus error on empty/whitespace-only input.
- `TestCanonicalJSONMatchesPython` (Review Focus #1): assert exact bytes for nested/flat maps containing `"sig"` (must be excluded), `"updates_summary": "2 pending updates (Windows Update) · Reboot required"` (must encode `·` as `\u00b7`), HTML chars `"a<b>c&d"` (must NOT be escaped), booleans, arrays, ints, and `protocol.Float(1735800000)` (must encode as `1735800000.0`).
- `TestSignVerifyAndReplayProtection` (Review Focus #2): valid sign/verify roundtrip, tampered field fails, wrong secret fails, missing/empty secret fails, version != 1 fails, timestamp skew >30s fails, replayed nonce fails, nonce < 8 chars fails, expired nonce after TTL is pruned and accepted again.
- `TestNormalizeMAC`: accepts `AA-BB-CC-DD-EE-FF`, `aabbccddeeff`, `aa:bb:cc:dd:ee:ff` → `"aa:bb:cc:dd:ee:ff"`; rejects invalid lengths/chars.

- [ ] **Step 3: Run tests to verify they fail**

Run: `go test ./internal/protocol/... -v` (in `windows/`)
Expected: FAIL (undefined symbols / missing files).

- [ ] **Step 4: Implement `canonical.go`, `pbkdf2.go`, and `protocol.go`**

- `canonical.go`: Recursive canonical JSON encoder sorting map keys lexicographically, writing compact `,` and `:`, escaping control chars, `"`/`\`, and every rune `>= 0x80` as lowercase `\uXXXX` (with UTF-16 surrogate pairs for runes `> 0xFFFF`), without escaping `<`, `>`, `&`. Support `PythonFloat` (formats integral floats with `.0`, fractional floats via `strconv.FormatFloat(v, 'g', -1, 64)` ensuring decimal/exponent matching Python), `json.Number`, ints, bools, strings, slices, maps, and `nil`.
- `pbkdf2.go`: Uses Go 1.24 stdlib `crypto/pbkdf2.Key(sha256.New, cleaned, []byte("LanPulse-Cluster-Key-v1"), 200000, 32)` + `base64.RawURLEncoding.EncodeToString`. `GenerateSecret()` generates 32 `crypto/rand` bytes encoded with `base64.RawURLEncoding` (matching Python `secrets.token_urlsafe(32)` without padding—note Python `token_urlsafe(32)` has 43 chars, no `=` because 32*8/6 = 42.66 -> 43 chars + 1 `=` stripped or kept; `base64.RawURLEncoding` produces 43 URL-safe chars).
- `protocol.go`: `SignMessage`, `VerifySignature` (constant-time `hmac.Equal`), `NonceCache`, `VerifyMessage`, `NormalizeMAC`, `BroadcastUDPJSON` (deduplicates target list, always appends `255.255.255.255`, sends `repeats` times with `delay`).

- [ ] **Step 5: Run tests and verify cross-compile**

Run: `go test ./internal/protocol/... -v && CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go vet ./internal/protocol/... ./internal/version/...` (in `windows/`)
Expected: PASS and exit 0.

- [ ] **Step 6: Commit**

```bash
git checkout -b feat/windows-native-client
git add docs/superpowers/specs/2027-01-02-windows-native-client-design.md docs/superpowers/plans/2027-01-02-windows-native-client.md windows/go.mod windows/internal/version windows/internal/protocol
git commit -m "feat(windows): add Go module, version constants, and LanPulse v1 protocol"
```

---

### Task 2: User Config, Secret Storage, and Windows NTFS ACL Helpers

**Files:**
- Create: `windows/internal/config/config.go`
- Create: `windows/internal/config/secret_windows.go`
- Create: `windows/internal/config/secret_other.go`
- Test: `windows/internal/config/config_test.go`

**Interfaces:**
- Consumes: `golang.org/x/sys/windows` (in `secret_windows.go` only).
- Produces:
  - `config.Config` struct: `Autostart bool` (default `true`), `NotifyEnabled bool` (default `true`), `NotifyOnSleepWarning bool` (default `true`), `PopupOnSleepWarning bool` (default `true`), `CheckUpdatesEnabled bool` (default `true`), `UpdateCheckIntervalHours int` (default `6`, clamped `1..168`), `SkippedVersion string`.
  - `config.DefaultConfig() Config`
  - `config.DefaultConfigPath() string` (`%APPDATA%\LanPulse\config.json` on Windows)
  - `config.DefaultSecretPath() string` (`C:\ProgramData\LanPulse\secret.key` on Windows)
  - `config.DefaultInstallDir() string` (`C:\Program Files\LanPulse` on Windows)
  - `config.Load(path string) Config` (returns defaults if missing/corrupt; applies `Clamp()`)
  - `config.Save(path string, cfg Config) error` (atomic temp file + rename)
  - `config.ReadSecretFile(path string) string` (returns trimmed content or `""` on error)
  - `config.WriteSecretFile(path string, secret string) error` (atomic write + applies NTFS ACL `SYSTEM:F`, `Administrators:F`, `BUILTIN\Users:R`, protected inheritance on Windows; `0640` on non-Windows)
  - `config.ShouldExitOnAutostart(autostartFlag bool, cfg Config) bool`

- [ ] **Step 1: Add `golang.org/x/sys` to `windows/go.mod` and write failing tests in `windows/internal/config/config_test.go`**

Test cases:
- `TestConfigDefaultsAndClamping`: missing file returns `DefaultConfig()` (`Autostart: true`, `PopupOnSleepWarning: true`, `UpdateCheckIntervalHours: 6`); out-of-range interval `0` and `999` clamp to `1` and `168`.
- `TestConfigRoundTripAtomic`: `Save` then `Load` preserves all fields including `Autostart: false`, `SkippedVersion: "0.6.0"`.
- `TestShouldExitOnAutostart` (Review Focus #5): `(autostartFlag=true, Autostart=false) -> true`; `(autostartFlag=true, Autostart=true) -> false`; `(autostartFlag=false, Autostart=false) -> false` (manual launch always opens even if autostart is disabled).
- `TestSecretFileReadWrite`: `WriteSecretFile` trims whitespace/newlines, writes atomically, `ReadSecretFile` reads back exact key; missing file returns `""`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `go test ./internal/config/... -v` (in `windows/`)
Expected: FAIL.

- [ ] **Step 3: Implement `config.go`, `secret_windows.go`, and `secret_other.go`**

- `secret_windows.go`: Uses `windows.SecurityDescriptorFromString("D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FR;;;BU)")` + `windows.SetNamedSecurityInfo` with `DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION` on both the parent `C:\ProgramData\LanPulse` directory (with OI/CI for `SY`/`BA` and read for `BU`) and `secret.key`. Uses `windows.MoveFileEx(..., MOVEFILE_REPLACE_EXISTING|MOVEFILE_WRITE_THROUGH)` for atomic replacement.
- `secret_other.go`: POSIX `os.Chmod(0640)` + `os.Rename` for Linux tests.

- [ ] **Step 4: Run tests and verify Windows cross-compile**

Run: `go test ./internal/config/... -v && CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build ./internal/config/... && CGO_ENABLED=0 GOOS=windows GOARCH=arm64 go build ./internal/config/...` (in `windows/`)
Expected: PASS and clean cross-compile for both arches.

- [ ] **Step 5: Commit**

```bash
git add windows/go.mod windows/go.sum windows/internal/config
git commit -m "feat(windows): add user config, secret storage, and NTFS ACL helpers"
```

---

### Task 3: Host Telemetry, Network Inspection, SMB Gating, and Pending Windows Updates

**Files:**
- Create: `windows/internal/netinfo/netinfo.go`
- Create: `windows/internal/netinfo/smb_filter.go`
- Create: `windows/internal/netinfo/netinfo_windows.go`
- Create: `windows/internal/netinfo/netinfo_other.go`
- Test: `windows/internal/netinfo/netinfo_test.go`
- Create: `windows/internal/updates/updates.go`
- Create: `windows/internal/updates/updates_windows.go`
- Create: `windows/internal/updates/updates_other.go`
- Test: `windows/internal/updates/updates_test.go`

**Interfaces:**
- Consumes: `golang.org/x/sys/windows`, `golang.org/x/sys/windows/registry`, `github.com/go-ole/go-ole`, `internal/protocol.NormalizeMAC`.
- Produces:
  - `netinfo.NetInterface` (`Name`, `Description`, `IP`, `PrefixLen`, `Broadcast`, `MAC`, `IsWired`, `WoLEnabled bool`)
  - `netinfo.HostInfo` (`ID`, `Name`, `IP`, `MAC`, `AllMACs`, `AllIPs`, `Interface`, `IsWired`, `WoLEnabled`, `OS`, `UptimeSec`, `Services`, `AgentPort`, `BroadcastAddrs`, `UpdatesAvailable`, `UpdatesSummary`, `RebootRequired`)
  - `netinfo.Provider` interface (`GetLocalHostInfo(agentPort int) HostInfo`, `GetBroadcastAddresses() []string`)
  - `netinfo.NewSystemProvider(updCache *updates.Cache) Provider`
  - `netinfo.FilterServices(listeningPorts []uint16, hasNonAdminSMBShare bool, smbFirewallAllowed bool) []string`
  - `netinfo.FormatWindowsOSName(productName, currentBuild, displayVersion string) string`
  - `netinfo.IsVirtualAdapter(name, description string) bool`
  - `updates.Status` (`UpdatesAvailable int`, `UpdatesSummary string`, `RebootRequired bool`, `CheckedAt time.Time`)
  - `updates.FormatSummary(counts []updates.SourceCount, rebootRequired bool) string`
  - `updates.NewCache(probeFn func() Status, rebootFn func() bool, ttl time.Duration) *Cache`
  - `(*updates.Cache).Get(triggerRefresh bool, onUpdated func(Status)) Status`

- [ ] **Step 1: Add `github.com/go-ole/go-ole` to `windows/go.mod` and write failing tests**

In `windows/internal/netinfo/netinfo_test.go`:
- `TestFilterServicesSMBGating` (Review Focus #3):
  - ports `[22, 445, 3389]`, `hasNonAdminSMBShare=false, smbFirewallAllowed=true` → `["rdp", "sftp", "ssh"]` (NO `"smb"`).
  - ports `[445]`, `hasNonAdminSMBShare=true, smbFirewallAllowed=false` → `[]` (NO `"smb"`).
  - ports `[445, 5900]`, `hasNonAdminSMBShare=true, smbFirewallAllowed=true` → `["smb", "vnc"]`.
- `TestIsNonAdminDiskShare`: `"C$"` (false), `"ADMIN$"` (false), `"IPC$"` (false), `"print$"` (false), `"SharedDocs"` with `STYPE_DISKTREE` (true), `"LaserJet"` with `STYPE_PRINTQ` (false).
- `TestFormatWindowsOSName`: `("Windows 10 Pro", "22631", "23H2")` → `"Windows 11 Pro (23H2)"`; `("Windows 10 Home", "19045", "22H2")` → `"Windows 10 Home (22H2)"`.
- `TestIsVirtualAdapter`: detects `"Hyper-V Virtual Ethernet"`, `"vEthernet (WSL)"`, `"Tailscale Tunnel"`, `"WireGuard Tunnel"`, `"Bluetooth Device"`, `"DockerNAT"` as virtual; `"Intel(R) Ethernet Connection I219-V"` as physical.

In `windows/internal/updates/updates_test.go`:
- `TestFormatSummaryMatchesLinux`:
  - `1` update + no reboot → `"1 pending update (Windows Update)"`
  - `3` updates + reboot → `"3 pending updates (Windows Update) · Reboot required"`
  - `0` updates + reboot → `"Reboot required to finish applying updates"`
  - `0` updates + no reboot → `""`
- `TestCacheNonBlockingAndLiveReboot`: initial `Get(true, cb)` returns immediately and invokes `cb` asynchronously; flipping `rebootFn()` immediately updates `RebootRequired` and appends/removes `" · Reboot required"` without waiting for TTL; `LANPULSE_DISABLE_UPDATE_PROBE=1` disables probing.

- [ ] **Step 2: Run tests to verify they fail**

Run: `go test ./internal/netinfo/... ./internal/updates/... -v` (in `windows/`)
Expected: FAIL.

- [ ] **Step 3: Implement `netinfo` and `updates` packages (cross-platform + Windows)**

- `netinfo_windows.go`:
  - `MachineGuid` from `HKLM\SOFTWARE\Microsoft\Cryptography` → SHA-256 hex `[:16]`.
  - `windows.GetAdaptersAddresses(AF_INET, GAA_FLAG_INCLUDE_PREFIX)` to enumerate active non-loopback IPv4 adapters, sort wired physical Ethernet first, compute subnet broadcasts, collect `all_macs` and `all_ips`.
  - NIC WoL readiness: look up matching adapter subkey under `HKLM\SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}` by `NetCfgInstanceId` (`AdapterName`) and inspect `*WakeOnMagicPacket` / `WakeOnMagicPacket` (`"1"`) and `PnPCapabilities` (bit `0x10` not disabling wake).
  - `iphlpapi!GetExtendedTcpTable` for `AF_INET` and `AF_INET6` (`TCP_TABLE_OWNER_PID_LISTENER` / `MIB_TCP_STATE_LISTEN`) to gather listening ports.
  - `netapi32!NetShareEnum` (level 1) checking for any non-special `STYPE_DISKTREE` share not ending in `$`.
  - Windows Firewall SMB-In check via `go-ole` (`HNetCfg.FwPolicy2`) checking active Private/Domain profiles allow inbound TCP 445 (checking enabled allow rules matching local port 445 / File and Printer Sharing SMB-In, or default inbound allow), returning `false` conservatively on error.
  - `kernel32!GetTickCount64() / 1000` for uptime.
- `updates_windows.go`:
  - Instant reboot check: existence of `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending`, `Component Based Servicing\RebootInProgress`, or `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired`.
  - Background offline WUA COM scan (`ole.CoInitializeEx(0, COINIT_MULTITHREADED)` on dedicated OS thread via `runtime.LockOSThread()`, `Microsoft.Update.Session` → `CreateUpdateSearcher()` → `PutProperty("Online", false)` → `Search("IsInstalled=0 and IsHidden=0 and Type='Software'")` → `Updates.Count`). Gracefully returns `0` if WUA service is unavailable.

- [ ] **Step 4: Run tests and verify Windows cross-compile**

Run: `go test ./internal/netinfo/... ./internal/updates/... -v && CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build ./internal/netinfo/... ./internal/updates/... && CGO_ENABLED=0 GOOS=windows GOARCH=arm64 go build ./internal/netinfo/... ./internal/updates/...` (in `windows/`)
Expected: PASS and clean cross-compile.

- [ ] **Step 5: Commit**

```bash
git add windows/go.mod windows/go.sum windows/internal/netinfo windows/internal/updates
git commit -m "feat(windows): add host telemetry, SMB firewall gating, and WUA update detector"
```

---

### Task 4: Power Backend, Core Agent Engine, and Go↔Python Interop Verification

**Files:**
- Create: `windows/internal/power/power.go`
- Create: `windows/internal/power/power_windows.go`
- Create: `windows/internal/power/power_other.go`
- Create: `windows/internal/agent/agent.go`
- Test: `windows/internal/agent/agent_test.go`
- Create: `windows/scripts/interop_test.py`

**Interfaces:**
- Consumes: `internal/version`, `internal/protocol`, `internal/config`, `internal/netinfo`, `internal/updates`.
- Produces:
  - `power.Backend` interface: `Execute(action string) error` (`"suspend"`, `"hibernate"`, `"reboot"`, `"poweroff"`)
  - `power.NewSystemBackend(dryRun bool) Backend`
  - `agent.Snapshot` struct: JSON-serializable state snapshot (`ID`, `Name`, `IP`, `MAC`, `OS`, `State`, `CountdownUntil`, `Requester`, `Paired`, `WoLEnabled`, `Services`, `UpdatesAvailable`, `UpdatesSummary`, `RebootRequired`, `ServiceActive`)
  - `agent.Options` struct (`SecretFile`, `SecretOverride`, `UDPPort`, `TCPPort`, `BindIP`, `HeartbeatInterval`, `BroadcastAddrs`, `HostProvider`, `PowerBackend`, `UpdatesCache`)
  - `agent.New(opts Options) *Agent`
  - `(*Agent).Start() error`, `(*Agent).Stop()`, `(*Agent).ActualTCPPort() int`, `(*Agent).PeerID() string`
  - `(*Agent).HandlePowerRequest(rawLine string) map[string]any`
  - `(*Agent).CancelPendingPower() map[string]any`
  - `(*Agent).ReloadSecret(announce bool) string`
  - `(*Agent).BroadcastState(msgType, state string, repeats int, delay time.Duration, extra map[string]any)`
  - `(*Agent).Snapshot() Snapshot`
  - `(*Agent).OnChange(fn func(Snapshot))`
  - `(*Agent).LastRequestedPowerAction() (action string, at time.Time)` (used by `SERVICE_CONTROL_PRESHUTDOWN` to distinguish `"rebooting"` vs `"off"`)

- [ ] **Step 1: Write failing unit tests in `windows/internal/agent/agent_test.go`**

Test cases:
- `TestAgentPowerRPCStatusSuspendCancel`: signed `status` returns `awake`; signed `suspend` with `delay_sec=15` transitions to `sleeping_soon`, fires `OnChange` listener with `requester` & `countdown_until`, broadcasts UDP `STATE_CHANGE`; signed `cancel_power` cancels timer, returns `cancelled: true`, fires `OnChange` back to `awake`, and never invokes `PowerBackend.Execute`.
- `TestAgentPowerRPCRejections` (Review Focus #2): invalid JSON, empty secret, bad signature, expired timestamp (>30s), replayed nonce, mismatched `target_id`, unknown action all return `ok: false`.
- `TestAgentPowerRPCImmediateActions`: `suspend` with `delay_sec=0`, `hibernate`, `reboot`, `poweroff` invoke `PowerBackend.Execute` with exact action name and update `LastRequestedPowerAction()`.
- `TestAgentUDPHeartbeatAndDiscover`: responds to UDP `{"type":"DISCOVER"}` with a valid HMAC-signed `HEARTBEAT` containing all required fields (`v`, `type`, `id`, `name`, `ip`, `mac`, `all_macs`, `all_ips`, `wol_enabled`, `os`, `uptime_sec`, `services`, `state`, `agent_port`, `updates_available`, `updates_summary`, `reboot_required`, `ts`, `nonce`, `sig`).
- `TestAgentReloadSecret`: updating secret file + calling `ReloadSecret(true)` immediately accepts RPCs signed with the new secret and rejects the old secret.

- [ ] **Step 2: Run agent tests to verify they fail**

Run: `go test ./internal/agent/... -v` (in `windows/`)
Expected: FAIL.

- [ ] **Step 3: Implement `power` and `agent` packages**

- `power_windows.go`: Enables `SeShutdownPrivilege` via `OpenProcessToken` + `LookupPrivilegeValueW("SeShutdownPrivilege")` + `AdjustTokenPrivileges`. Executes:
  - `"suspend"` → `powrprof.dll!SetSuspendState(0, 0, 0)`
  - `"hibernate"` → `powrprof.dll!SetSuspendState(1, 0, 0)`
  - `"reboot"` → `advapi32.dll!InitiateSystemShutdownExW(nil, "LanPulse remote reboot", 0, 0 /* bForceAppsClosed=FALSE */, 1 /* bReboot=TRUE */, SHTDN_REASON_MAJOR_OTHER|SHTDN_REASON_MINOR_OTHER|SHTDN_REASON_FLAG_PLANNED)`
  - `"poweroff"` → same with `bForceAppsClosed=0`, `bReboot=0`.
- `agent.go`: Mirrors `lanpulse/agent.py` state machine, TCP `:47557` line-delimited RPC server (`max 16384 bytes`, 3s read timeout), UDP `:47555` `DISCOVER` listener + periodic heartbeat loop + initial async updates probe triggering heartbeat when updates/reboot detected.

- [ ] **Step 4: Write `windows/scripts/interop_test.py` and run Go + Go↔Python interop tests**

`windows/scripts/interop_test.py` compiles a tiny Go test helper (or invokes `go test -run TestInterop` / a test CLI binary) and directly imports Linux `lanpulse.config.derive_secret_from_password`, `lanpulse.protocol.canonical_json`, `lanpulse.protocol.verify_signature`, `lanpulse.protocol.send_power_command`, and `lanpulse.monitor.LanPulseMonitor` to verify:
1. PBKDF2 parity across ASCII, whitespace-padded, Unicode, and long passwords.
2. `CanonicalJSON` + HMAC-SHA256 byte parity including `·` (`\u00b7`), `<>&`, and float `countdown_until` (Review Focus #1).
3. Live TCP RPC from Python `send_power_command()` to the live Go `Agent` (`status`, `suspend` delay=20, `cancel_power`, `reboot` dry-run, invalid secret rejection, replay rejection).
4. Python `LanPulseMonitor.handle_packet()` ingesting a signed Go `HEARTBEAT` and `STATE_CHANGE` (`sleeping_soon`) and marking the Windows peer `managed=True, paired=True, state="awake" -> "sleeping_soon"` with `updates_available` and `reboot_required` parsed accurately.

Run: `go test ./internal/power/... ./internal/agent/... -v && python3 windows/scripts/interop_test.py && CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build ./internal/power/... ./internal/agent/...`
Expected: All Go tests and Python↔Go interop assertions PASS.

- [ ] **Step 5: Commit**

```bash
git add windows/internal/power windows/internal/agent windows/scripts/interop_test.py
git commit -m "feat(windows): add graceful power backend, agent engine, and Python wire interop tests"
```

---

### Task 5: Local Named Pipe IPC and Windows Service Runner

**Files:**
- Create: `windows/internal/ipc/protocol.go`
- Create: `windows/internal/ipc/pipe_windows.go`
- Create: `windows/internal/ipc/pipe_other.go`
- Test: `windows/internal/ipc/ipc_test.go`
- Create: `windows/internal/service/service_windows.go`
- Create: `windows/internal/service/service_other.go`

**Interfaces:**
- Consumes: `internal/agent`, `golang.org/x/sys/windows`, `golang.org/x/sys/windows/svc`.
- Produces:
  - `ipc.PipeName` (`\\.\pipe\LanPulseClient`)
  - `ipc.Request` (`Cmd string` — `"subscribe"`, `"cancel_sleep"`, `"reload_secret"`, `"trigger_heartbeat"`, `"ping"`)
  - `ipc.Response` (`Type string` — `"snapshot"`, `"ack"`, `"error"`, `OK bool`, `Error string`, `Snapshot *agent.Snapshot`)
  - `ipc.Server`: `NewServer(ag *agent.Agent) *Server`, `(*Server).Start() error`, `(*Server).Stop()`, `(*Server).BroadcastSnapshot(s agent.Snapshot)`
  - `ipc.Client`: `NewClient(pipeName string) *Client`, `(*Client).Subscribe(ctx context.Context, onSnap func(agent.Snapshot), onDisconnect func()) error`, `(*Client).SendCommand(cmd string) (Response, error)`
  - `service.ServiceName` (`"LanPulseAgent"`), `service.DisplayName` (`"LanPulse Client Agent"`)
  - `service.Run(secretFile string) error`
  - `service.IsWindowsService() (bool, error)`

- [ ] **Step 1: Write failing tests in `windows/internal/ipc/ipc_test.go`**

Test JSON-lines framing, multi-client fan-out hub, command dispatch (`subscribe`, `cancel_sleep`, `reload_secret`, `ping`, unknown cmd → `error`) over an in-memory/net.Pipe transport (runs on Linux AND Windows).

- [ ] **Step 2: Run IPC tests to verify they fail**

Run: `go test ./internal/ipc/... -v` (in `windows/`)
Expected: FAIL.

- [ ] **Step 3: Implement `ipc` and `service` packages**

- `ipc/protocol.go`: Shared `Hub` handling connection lifecycle, JSON-line encoding/decoding, `Agent` command routing (`cancel_sleep` → `ag.CancelPendingPower()`, `reload_secret` → `ag.ReloadSecret(true)`, `trigger_heartbeat` → immediate `HEARTBEAT`), and snapshot broadcast to all subscribed clients.
- `ipc/pipe_windows.go`: Creates `\\.\pipe\LanPulseClient` using `CreateNamedPipeW` with `PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED`, `PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS`, `PIPE_UNLIMITED_INSTANCES`, and SDDL `D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;AU)` (allowing `SYSTEM`, `Administrators`, and local `Authenticated Users`). Client connects via `CreateFileW` + `WaitNamedPipeW`.
- `service/service_windows.go`: Implements `svc.Handler` using `golang.org/x/sys/windows/svc`:
  - Reports `svc.StartPending` → starts `Agent` + `ipc.Server` → reports `svc.Running` accepting `svc.AcceptStop | svc.AcceptShutdown | svc.AcceptPreShutdown | svc.AcceptPowerEvent`.
  - On `svc.PowerEvent`:
    - `PBT_APMSUSPEND` (`0x0004`): immediately `ag.BroadcastState("STATE_CHANGE", "asleep", 3, 40*time.Millisecond, nil)`.
    - `PBT_APMRESUMEAUTOMATIC` (`0x0012`) / `PBT_APMRESUMESUSPEND` (`0x0007`): spawns goroutine sleeping 1.5s then `ag.BroadcastState("HEARTBEAT", "awake", 2, 100*time.Millisecond, nil)`.
  - On `svc.PreShutdown` / `svc.Shutdown`: checks `ag.LastRequestedPowerAction()` (if `"reboot"` within last 15s, broadcasts `"rebooting"`, else `"off"`), 3 repeats @ 40ms, then stops `ipc.Server` and `Agent`.
  - Writes rotating service logs to `C:\ProgramData\LanPulse\agent.log` (capped at 2 MB with 1 backup).

- [ ] **Step 4: Run tests and verify Windows cross-compile**

Run: `go test ./internal/ipc/... -v && CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build ./internal/ipc/... ./internal/service/... && CGO_ENABLED=0 GOOS=windows GOARCH=arm64 go build ./internal/ipc/... ./internal/service/...` (in `windows/`)
Expected: PASS and clean cross-compile.

- [ ] **Step 5: Commit**

```bash
git add windows/internal/ipc windows/internal/service
git commit -m "feat(windows): add Named Pipe IPC hub and LanPulseAgent Windows Service"
```

---

### Task 6: GitHub Releases Self-Updater & Atomic Binary Swap

**Files:**
- Create: `windows/internal/updater/updater.go`
- Create: `windows/internal/updater/swap_windows.go`
- Create: `windows/internal/updater/swap_other.go`
- Test: `windows/internal/updater/updater_test.go`

**Interfaces:**
- Consumes: `internal/version`, `net/http`, `crypto/sha256`, `golang.org/x/sys/windows/svc/mgr` (in `swap_windows.go`).
- Produces:
  - `updater.UpdateInfo` (`Current`, `Latest`, `ReleaseURL`, `AssetName`, `AssetURL`, `ChecksumsURL`)
  - `updater.CheckResult` (`Status string` — `"update_available"`, `"up_to_date"`, `"offline"`, `"disabled"`; `Info *UpdateInfo`; `Message string`)
  - `updater.ParseVersion(v string) []int`, `updater.IsNewerVersion(remote, local string) bool`
  - `updater.AssetNameForArch(goarch string) string` (`lanpulse-windows-amd64.exe` / `lanpulse-windows-arm64.exe`)
  - `updater.ParseSHA256Sums(content string) map[string]string`
  - `updater.CheckForUpdate(ctx context.Context, client *http.Client, opts CheckOptions) CheckResult`
  - `updater.DownloadAndVerify(ctx context.Context, client *http.Client, info UpdateInfo, destDir string, onProgress func(downloaded, total int64)) (stagedPath string, err error)`
  - `updater.ApplyStagedBinary(stagedPath, targetPath string, stopService, startService func() error) error` (atomic swap to `.old` with automatic rollback on copy or service-start failure)
  - `updater.RunElevatedSelfUpdate(stagedPath, targetPath string) error`

- [ ] **Step 1: Write failing tests in `windows/internal/updater/updater_test.go`**

Test cases (including Review Focus #4):
- `TestSemVerComparison`: `"v0.5.8" > "0.5.7"`, `"0.6.0" > "0.5.9"`, `"0.5.7" == "v0.5.7"`, `"0.5.7-rc1"` handling.
- `TestCheckForUpdateScenarios`: using `httptest.Server`:
  - Newer release with matching `lanpulse-windows-amd64.exe` + `SHA256SUMS.txt` → `status="update_available"`.
  - Release exists with newer tag but NO Windows `.exe` asset yet → `status="up_to_date"` (graceful, no error/nag).
  - HTTP 404 (no releases published yet) → `status="up_to_date"` with informative message.
  - `LANPULSE_NO_UPDATE_CHECK=1` with `RespectEnv=true` → `status="disabled"`; `RespectEnv=false` (manual check) still checks.
- `TestDownloadAndVerifyChecksum`: valid SHA-256 passes and returns staged file path; tampered binary bytes or missing checksum entry fails and removes corrupt staged file.
- `TestApplyStagedBinaryAndRollback`: successful swap replaces target and removes `.old`; simulated `startService` failure automatically rolls back target to previous binary contents and restarts service.

- [ ] **Step 2: Run tests to verify they fail**

Run: `go test ./internal/updater/... -v` (in `windows/`)
Expected: FAIL.

- [ ] **Step 3: Implement `updater.go`, `swap_windows.go`, and `swap_other.go`**

- `updater.go`: Implements SemVer parsing, GitHub Releases API JSON decoding, `SHA256SUMS.txt` verification, streaming download with progress callback, and rollback-safe `ApplyStagedBinary`.
- `swap_windows.go`: Connects to Windows SCM (`mgr.Connect`), stops `LanPulseAgent` (polling up to 15s for `svc.Stopped`), runs `ApplyStagedBinary`, starts `LanPulseAgent` again, and handles UAC elevation helper `LaunchElevatedSelfUpdate` (`ShellExecuteExW` with `"runas"` + `SEE_MASK_NOCLOSEPROCESS` + `WaitForSingleObject` so the original non-elevated tray process cleanly relaunches the new non-elevated `lanpulse.exe --tray --minimized` upon exit code 0).

- [ ] **Step 4: Run tests and verify Windows cross-compile**

Run: `go test ./internal/updater/... -v && CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build ./internal/updater/... && CGO_ENABLED=0 GOOS=windows GOARCH=arm64 go build ./internal/updater/...` (in `windows/`)
Expected: PASS and clean cross-compile.

- [ ] **Step 5: Commit**

```bash
git add windows/internal/updater
git commit -m "feat(windows): add GitHub Releases updater with SHA-256 verification and rollback"
```

---

### Task 7: Native Win32 Dark UI, Programmatic Icon, System Tray, and Dialogs

**Files:**
- Create: `windows/internal/ui/icon.go`
- Test: `windows/internal/ui/icon_test.go`
- Create: `windows/internal/ui/theme_windows.go`
- Create: `windows/internal/ui/tray_windows.go`
- Create: `windows/internal/ui/window_windows.go`
- Create: `windows/internal/ui/settings_windows.go`
- Create: `windows/internal/ui/update_dialog_windows.go`
- Create: `windows/internal/ui/app_windows.go`
- Create: `windows/internal/ui/app_other.go`

**Interfaces:**
- Consumes: `internal/version`, `internal/config`, `internal/protocol`, `internal/agent`, `internal/ipc`, `internal/updater`, `golang.org/x/sys/windows`.
- Produces:
  - `ui.RenderTrayIconRGBA(size int, sleepingSoon bool) []byte` (pure-Go anti-aliased RGBA generator matching `lanpulse/ui/tray.py:build_tray_icon`: `#0f172a` rounded slate rect, `#38bdf8` border & pulse waveform, `#f59e0b` amber dot when `sleepingSoon=true`)
  - `ui.RunOptions` (`Minimized bool`, `NoUpdateCheck bool`, `ConfigPath string`, `SecretPath string`, `PipeName string`, `ApplyKeyElevated func(secret string) error`, `RunElevatedUpdate func(stagedPath string) error`)
  - `ui.RunTrayApp(opts RunOptions) error`
  - `ui.SignalExistingInstanceShow() bool` / `ui.SignalExistingInstanceQuit() bool` (Win32 registered window messages for single-instance focus and clean shutdown before self-update/uninstall)

- [ ] **Step 1: Write failing cross-platform icon tests in `windows/internal/ui/icon_test.go`**

Test cases:
- `TestRenderTrayIconRGBA`: renders 64×64 RGBA buffer (16384 bytes), verifies transparent corners, `#0f172a` interior slate pixels, `#38bdf8` cyan pulse pixels along the waveform, and `#f59e0b` amber badge pixels present ONLY when `sleepingSoon=true`.

- [ ] **Step 2: Run icon test to verify it fails**

Run: `go test ./internal/ui/... -v` (in `windows/`)
Expected: FAIL.

- [ ] **Step 3: Implement `icon.go` and Win32 dark-themed GUI modules (`*_windows.go`)**

- `icon.go`: Pure-Go supersampled SDF renderer for rounded rect, polyline pulse waveform `(12,34)->(22,34)->(28,18)->(36,46)->(42,34)->(52,34)` scaled to `size`, and optional amber badge circle at `(51,13)` r=`9`, outputting premultiplied/straight BGRA/RGBA for `CreateDIBSection` + `CreateIconIndirect`.
- `theme_windows.go`: Exact LanPulse color constants (`#0f172a`, `#1e293b`, `#334155`, `#0b1120`, `#f8fafc`, `#94a3b8`, `#64748b`, `#38bdf8`, `#22c55e`, `#f59e0b`, `#818cf8`, `#ef4444`, `#451a03`, `#fde68a`, `#2563eb`), `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)`, `DwmSetWindowAttribute(DWMWA_USE_IMMERSIVE_DARK_MODE=20, 1)`, Segoe UI scaled font creation, dark `WM_CTLCOLOR*` brush helpers, and custom rounded-button / rounded-card GDI paint helpers.
- `tray_windows.go`: `Shell_NotifyIconW` (`NIM_ADD`/`NIM_MODIFY`/`NIM_DELETE`, `NOTIFYICON_VERSION_4`), dynamic HICON swap on `sleeping_soon`, dynamic tooltip, context menu matching `lanpulse/ui/tray.py:_refresh_client_menu` (host header, conditional `Cancel Sleep (Ns)`, `Client Status`, `Check for Updates` / `Update to vX.Y.Z…`, `Settings…`, `Quit LanPulse`), and Windows balloon/toast notifications (`NIF_INFO`, `NIIF_WARNING` / `NIIF_INFO`).
- `window_windows.go`: DPI-aware `460×380` dark-themed Status Window matching `lanpulse/ui/client_window.py`: header (`LanPulse Client`, `vX.Y.Z · Client companion mode`, conditional blue `Update to vX.Y.Z` button, `Settings` button), conditional amber Sleep Countdown Banner + `Cancel Sleep` button, Status Card (dot, hostname, state pill, IP, Ethernet MAC, OS, System agent `Active (LanPulseAgent)` / `Not running`, Pairing `Paired` / `Unpaired`, Wake-on-LAN readiness, conditional Updates row), footer note, status bar. Close hides to tray; `RaiseUrgent()` restores & flashes topmost during `sleeping_soon`.
- `settings_windows.go`: 3-tab dark-themed Settings dialog:
  1. *General & Updates*: Start minimized on login (`autostart` in `%APPDATA%\LanPulse\config.json`), Auto check GitHub for updates, Current version + `Check Now`.
  2. *Pairing & Security*: Pairing Password (masked + Show toggle, `Derive Key`, `Derive & Apply to Service…`), Derived/Raw Cluster Key (masked + Show toggle, preloaded from `C:\ProgramData\LanPulse\secret.key`, `Generate Random Key`, `Copy Key`, `Apply to Service…`), agent key path & status indicator. Applying elevates via `ApplyKeyElevated` (temp file with owner-only ACL + UAC `runas` `lanpulse.exe apply-key --file ...`, never exposing key in argv!).
  3. *Notifications*: Enable desktop notifications, Urgent notification on remote Sleep countdown, Pop up Status window on Sleep countdown.
- `update_dialog_windows.go`: Dark-themed modal dialog showing current vs latest version, download/verify progress, `Update Now` (downloads, verifies SHA-256, invokes `RunElevatedUpdate`, relaunches non-elevated tray and exits), `Skip This Version`, and `Later`.
- `app_windows.go`: Single-instance Mutex (`Local\LanPulseClientTray`), registered `LanPulseShowWindow` / `LanPulseQuitApp` messages, IPC background reconnect loop posting updates to Win32 message loop (`PostMessageW`), 1-second countdown timer, periodic update check timer (1.5s startup + `UpdateCheckIntervalHours`), transition handler triggering notification + popup on `sleeping_soon`.

- [ ] **Step 4: Run icon tests and verify Windows `amd64` + `arm64` cross-compile**

Run: `go test ./internal/ui/... -v && CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build ./internal/ui/... && CGO_ENABLED=0 GOOS=windows GOARCH=arm64 go build ./internal/ui/...` (in `windows/`)
Expected: PASS and clean cross-compile for both architectures.

- [ ] **Step 5: Commit**

```bash
git add windows/internal/ui
git commit -m "feat(windows): add dark-themed native Win32 UI, tray icon, and dialogs"
```

---

### Task 8: Native Setup Subcommands & Unified `lanpulse.exe` Entrypoint

**Files:**
- Create: `windows/internal/setup/setup.go`
- Create: `windows/internal/setup/install_windows.go`
- Create: `windows/internal/setup/install_other.go`
- Test: `windows/internal/setup/setup_test.go`
- Create: `windows/cmd/lanpulse/main.go`
- Create: `windows/cmd/lanpulse/console_windows.go`
- Create: `windows/cmd/lanpulse/console_other.go`
- Test: `windows/cmd/lanpulse/main_test.go`

**Interfaces:**
- Consumes: `internal/version`, `internal/config`, `internal/protocol`, `internal/ipc`, `internal/service`, `internal/updater`, `internal/ui`.
- Produces:
  - `setup.FirewallRules` definitions (`LanPulse Agent Discovery (UDP-In)` `47555/UDP`, `LanPulse Agent Power RPC (TCP-In)` `47557/TCP`, `LanPulse Agent Ping (ICMPv4-In)` `ICMPv4:8`, all strictly `Profile = Private, Domain`)
  - `setup.Install(opts InstallOptions) error` (installs/updates `LanPulseAgent` service with 5s/15s/60s failure recovery, creates idempotent Private/Domain firewall rules, creates All-Users Start Menu shortcut, registers machine-wide `HKLM\Software\Microsoft\Windows\CurrentVersion\Run\LanPulse` → `"<exe>" --tray --minimized --autostart`, starts service)
  - `setup.Uninstall(purge bool) error` (signals tray quit, stops & deletes `LanPulseAgent`, removes all 3 firewall rules, removes `HKLM\...\Run\LanPulse` & All-Users Start Menu shortcut, optionally deletes `C:\ProgramData\LanPulse`)
  - `setup.ApplyKey(secret string, secretPath string) error` (writes `secret.key` with NTFS ACLs + sends `reload_secret` over Named Pipe so service reloads and broadcasts immediately)
  - `setup.ApplyKeyElevated(exePath, secret string) error` (writes key to owner-only temp file, invokes UAC `runas` `lanpulse.exe apply-key --file <tmp> --delete-file`, waits for exit)
  - CLI modes in `cmd/lanpulse/main.go`:
    - Default / `--tray` (with `--minimized`, `--autostart`, `--no-update-check`)
    - `--service` (or auto-detected when launched by Windows SCM via `service.IsWindowsService()`)
    - `install [--exe-path ...] [--no-autostart] [--password ...] [--secret ...]`
    - `uninstall [--purge]`
    - `apply-key [--file <path> | --password-file <path> | --stdin] [--delete-file]`
    - `self-update --source <staged> --target <exe>`
    - `status`
    - `--version`, `--check-update`

- [ ] **Step 1: Write failing tests in `windows/internal/setup/setup_test.go` and `windows/cmd/lanpulse/main_test.go`**

Test cases:
- `TestFirewallRuleDefinitions`: verifies all 3 rules (`UDP 47555`, `TCP 47557`, `ICMPv4:8`) exist and strictly specify `private,domain` (never `public` or `any`).
- `TestApplyKeyFromFileDeletesTempFile`: verifies `ReadAndCleanupKeyFile` trims key and deletes temp file even when requested.
- `TestCLIAutostartOptOut` (Review Focus #5): verifies `parseArgs` + `config.ShouldExitOnAutostart(true, Config{Autostart: false})` exits cleanly with code `0` without launching tray UI.
- `TestCLIVersionFlag`: verifies `--version` outputs `LanPulse 0.5.7`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `go test ./internal/setup/... ./cmd/lanpulse/... -v` (in `windows/`)
Expected: FAIL.

- [ ] **Step 3: Implement `setup` and `cmd/lanpulse` packages**

- `install_windows.go`: Uses `golang.org/x/sys/windows/svc/mgr` for service create/update/recovery/start/stop/delete; `golang.org/x/sys/windows/registry` for `HKLM\Software\Microsoft\Windows\CurrentVersion\Run\LanPulse`; `netsh advfirewall firewall` idempotent delete+add for the 3 rules strictly scoped to `profile=private,domain`; COM `WScript.Shell` (via `go-ole`) for All-Users Start Menu `.lnk`.
- `console_windows.go`: For CLI subcommands (`install`, `uninstall`, `apply-key`, `self-update`, `status`, `--version`, `--check-update`, `--help`), calls `kernel32!AttachConsole(ATTACH_PARENT_PROCESS)` and reopens `CONOUT$`/`CONIN$` so output prints cleanly in PowerShell/CMD despite `-H=windowsgui`.
- `main.go`: Dispatches SCM auto-detection (`service.IsWindowsService()`), `--service`, CLI subcommands, and default tray mode (checking `ShouldExitOnAutostart` first).

- [ ] **Step 4: Run all Go tests and build full Windows `amd64` and `arm64` binaries**

Run:
```bash
cd /home/antigravity/LanPulse/windows
go test ./... -v
CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build -ldflags "-H=windowsgui -s -w" -o /tmp/lanpulse-windows-amd64.exe ./cmd/lanpulse
CGO_ENABLED=0 GOOS=windows GOARCH=arm64 go build -ldflags "-H=windowsgui -s -w" -o /tmp/lanpulse-windows-arm64.exe ./cmd/lanpulse
ls -lh /tmp/lanpulse-windows-*.exe
```
Expected: All unit tests PASS and both standalone Windows `.exe` binaries build cleanly!

- [ ] **Step 5: Commit**

```bash
git add windows/internal/setup windows/cmd/lanpulse
git commit -m "feat(windows): add native setup subcommands and unified lanpulse.exe entrypoint"
```

---

### Task 9: PowerShell One-Liner Installer (`windows/install.ps1`)

**Files:**
- Create: `windows/install.ps1`

**Interfaces:**
- Consumes: GitHub Releases (`lanpulse-windows-amd64.exe`, `lanpulse-windows-arm64.exe`, `SHA256SUMS.txt`), `lanpulse.exe install` / `uninstall` / `apply-key`.
- Produces: Single-command Windows installer (`irm https://raw.githubusercontent.com/tekzel/LanPulse/main/windows/install.ps1 | iex`) supporting interactive wizard and non-interactive flags (`-Password`, `-Secret`, `-Autostart`, `-NoAutostart`, `-EnableWoL`, `-DisableFastStartup`, `-InstallSSH`, `-EnableRDP`, `-EnableSMB`, `-InstallAllServices`, `-SkipServices`, `-BinaryPath`, `-Uninstall`, `-Purge`).

- [ ] **Step 1: Write `windows/install.ps1`**

Implement clean, idiomatic PowerShell 5.1+ compatible script:
1. Parameter block supporting `irm ... | iex` (detects piped execution vs script invocation) and all documented flags.
2. Self-elevation check (`WindowsPrincipal.IsInRole(Administrator)`); re-launches elevated with arguments preserved (for `irm | iex`, saves script to temp file before elevating so it works seamlessly).
3. `-Uninstall` path: calls `"$InstallDir\lanpulse.exe" uninstall` (with `--purge` if `-Purge`), removes `C:\Program Files\LanPulse`, and exits cleanly.
4. Architecture detection (`PROCESSOR_ARCHITECTURE` / `RuntimeInformation.OSArchitecture` → `amd64` or `arm64`), download from GitHub Releases `releases/latest` + strict `Get-FileHash -Algorithm SHA256` verification against `SHA256SUMS.txt` (or copy from `-BinaryPath`).
5. Copy to `C:\Program Files\LanPulse\lanpulse.exe` (stopping running tray/service first if upgrading in-place).
6. Pairing password / secret setup: interactive masked `Read-Host -AsSecureString` confirmation (if neither `-Password` nor `-Secret` nor existing `secret.key`), writes via `lanpulse.exe apply-key --password-file <owner-only-temp> --delete-file` (or `--file` for raw `-Secret`), delegating PBKDF2 derivation directly to `lanpulse.exe` so PowerShell never duplicates crypto.
7. Run `lanpulse.exe install` (service + 3 Private/Domain firewall rules + All-Users Start Menu + `HKLM\...\Run`).
8. Optional Wake-on-LAN & Fast Startup:
   - Prompt (or apply with `-EnableWoL`) to enable magic-packet WoL on active physical Ethernet adapters (`Enable-NetAdapterPowerManagement` / `Set-NetAdapterPowerManagement -WakeOnMagicPacket Enabled` / `Set-NetAdapterAdvancedProperty`).
   - Check `HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power` `HiberbootEnabled`: if `1`, print clear warning that Windows Fast Startup prevents Wake-on-LAN after Shutdown and prompt (or apply with `-DisableFastStartup`) to set `HiberbootEnabled = 0`.
9. Optional Remote-Access Services (unless `-SkipServices`):
   - **SSH / SFTP (22):** check `sshd` service; offer to install `OpenSSH.Server~~~~0.0.1.0`, set `Automatic`, start `sshd`, ensure firewall rule.
   - **RDP (3389):** check `EditionID` (`HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion`); if Home (`Core*`), display clear message that Windows Home does not include native RDP Server and skip cleanly; on Pro/Enterprise, check `fDenyTSConnections` and offer to enable RDP + Private/Domain Firewall rule.
   - **SMB (445):** check `LanmanServer` + Private File & Printer Sharing firewall rules + non-admin shares; offer to enable File & Printer Sharing on `Private` profile and explain sharing a folder so LanPulse advertises `"smb"`.
10. Launch tray non-elevated in the interactive user session (via `explorer.exe` / scheduled task / `runas /trustlevel:0x20000` fallback) and print completion summary.

- [ ] **Step 2: Validate `windows/install.ps1` syntax and ensure `apply-key --password-file` is tested**

Run: Check script structure/braces/quotes and run `go test ./internal/setup/... ./cmd/lanpulse/... -v` (and if `pwsh` is installed, run `[System.Management.Automation.Language.Parser]::ParseFile(...)`; otherwise validate in GitHub Actions `windows-latest` job).

- [ ] **Step 3: Commit**

```bash
git add windows/install.ps1 windows/cmd/lanpulse windows/internal/setup
git commit -m "feat(windows): add PowerShell one-liner installer with WoL, Fast Startup, and service setup"
```

---

### Task 10: Version Sync, GitHub Actions CI/Release Workflow, README Docs, and Full Verification

**Files:**
- Modify: `scripts/bump-version.sh:18-60`
- Create: `.github/workflows/windows-client.yml`
- Modify: `README.md`

**Interfaces:**
- Consumes: `windows/internal/version/version.go`, `windows/scripts/interop_test.py`, `windows/install.ps1`.
- Produces: Synchronized version bumping across Linux + Plasma + Windows, automated CI & GitHub Release asset publishing (`lanpulse-windows-amd64.exe`, `lanpulse-windows-arm64.exe`, `SHA256SUMS.txt`), and Windows setup documentation in `README.md`.

- [ ] **Step 1: Update `scripts/bump-version.sh`**

Extend the inline Python script in `scripts/bump-version.sh` to also update `const Version = "X.Y.Z"` in `windows/internal/version/version.go` and include `windows/internal/version/version.go` in the `git add` command when `--tag` is used.

- [ ] **Step 2: Create `.github/workflows/windows-client.yml`**

Define 3 jobs:
1. `linux-test-and-interop` (`ubuntu-latest`):
   - `python3 -m unittest discover -s tests -v`
   - `cd windows && go test ./... -v`
   - `python3 windows/scripts/interop_test.py`
   - Cross-compile check for `GOOS=windows GOARCH=amd64` and `GOARCH=arm64` with `CGO_ENABLED=0` and `-ldflags "-H=windowsgui -s -w"`.
2. `windows-test-and-build` (`windows-latest`):
   - `cd windows && go test ./... -v`
   - Validate `windows/install.ps1` syntax via `[System.Management.Automation.Language.Parser]::ParseFile(...)`.
   - Build `dist/lanpulse-windows-amd64.exe` and `dist/lanpulse-windows-arm64.exe` (injecting tag version if tagged), generate `dist/SHA256SUMS.txt`, upload workflow artifacts.
3. `release` (`ubuntu-latest`, `needs: [linux-test-and-interop, windows-test-and-build]`, `if: startsWith(github.ref, 'refs/tags/v')`, `permissions: contents: write`):
   - Downloads `dist/` artifacts and uploads `lanpulse-windows-amd64.exe`, `lanpulse-windows-arm64.exe`, and `SHA256SUMS.txt` to the GitHub Release using `gh release upload --clobber` (creating the release with `--generate-notes` if it does not exist yet).

- [ ] **Step 3: Update `README.md`**

Add a clear **Windows Client (Native `.exe`)** section documenting:
- One-line PowerShell installer (`irm https://raw.githubusercontent.com/tekzel/LanPulse/main/windows/install.ps1 | iex`) and non-interactive flags (`-Password`, `-EnableWoL`, `-DisableFastStartup`, `-InstallSSH`, `-EnableRDP`, `-EnableSMB`, `-SkipServices`).
- Native Windows features (`LanPulseAgent` background service, dark-themed Win32 system tray companion, graceful Reboot/Shutdown, Wake-on-LAN & Fast Startup guidance, Private/Domain firewall rules including ICMPv4 ping, Windows Update & Reboot Required reporting, and one-click GitHub Releases self-update).
- Building from source (`cd windows && CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build -ldflags "-H=windowsgui -s -w" -o lanpulse.exe ./cmd/lanpulse`).

- [ ] **Step 4: Run complete verification suite**

Run:
```bash
cd /home/antigravity/LanPulse
python3 -m unittest discover -s tests -v
cd /home/antigravity/LanPulse/windows
go test ./... -v
CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build -ldflags "-H=windowsgui -s -w" -o /tmp/lanpulse-windows-amd64.exe ./cmd/lanpulse
CGO_ENABLED=0 GOOS=windows GOARCH=arm64 go build -ldflags "-H=windowsgui -s -w" -o /tmp/lanpulse-windows-arm64.exe ./cmd/lanpulse
cd /home/antigravity/LanPulse
python3 windows/scripts/interop_test.py
```
Expected: Every test, interop check, and Windows `amd64`/`arm64` build passes with exit code 0!

- [ ] **Step 5: Commit**

```bash
git add scripts/bump-version.sh .github/workflows/windows-client.yml README.md
git commit -m "chore(windows): add version sync, GitHub Actions release workflow, and README docs"
```
