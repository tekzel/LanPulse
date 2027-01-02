# Native Windows Client for LanPulse — Design Specification

- **Date:** 2027-01-02
- **Status:** Draft (pending user approval)
- **Target Repository:** `tekzel/LanPulse` (`windows/` subdirectory)
- **Current LanPulse Version:** `0.5.7` (Protocol v1)

---

## 1. Intent & Why

LanPulse is currently Linux-only (`systemd-logind`, D-Bus, `/proc`, `/sys/class/net`, PySide6/PyQt5). Mixed-OS home LANs need Windows PCs to participate as first-class managed **Client** peers alongside Linux servers (e.g., KDE Plasma / Altair) and Linux clients (e.g., Ruby) — without requiring Python, Qt, WSL, or third-party runtimes on Windows.

A Windows machine running this client should be indistinguishable from a Linux `--client` peer on the LanPulse server dashboard: reporting live 3-state power transitions (`Awake`, `Sleeping Soon`, `Asleep`, `Hibernating`, `Rebooting`, `Off`), accepting authenticated remote `suspend` / `hibernate` / `reboot` / `poweroff` / `cancel_power`, exposing Wake-on-LAN readiness and remote-access services (SSH/SFTP, SMB, RDP, VNC), reporting pending Windows Updates and Reboot Required badges (`[UPD]` / `[RBT]`), and giving the local Windows user the exact same dark-themed system tray companion, status card, password-seeded pairing settings, self-updater, and urgent **Cancel Sleep** alert.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
1. **Zero-dependency native Windows binary (`lanpulse.exe`):** Static native executable built for both `windows/amd64` and `windows/arm64` with no Python, Qt, VC++ redistributable, or WebView2 runtime prerequisites.
2. **Full Linux `--client` feature parity:**
   - Background Windows Service (`LanPulseAgent`) running under `LocalSystem` at boot (before user login and across lock screens).
   - User-session System Tray Companion with identical dark slate `#0f172a` + cyan `#38bdf8` pulse icon (plus `#f59e0b` amber dot during `sleeping_soon`), compact dark-themed Status Window, Settings dialog, urgent **Cancel Sleep** popup + Windows notification, and one-click self-updater.
   - 100% wire-protocol interoperability with Linux LanPulse v1 (`UDP :47555`, `TCP :47557`, HMAC-SHA256, PBKDF2-HMAC-SHA256 password pairing).
   - OS telemetry: stable peer ID, wired-first NIC/IP/MAC + `all_macs` + `all_ips`, WoL readiness, OS pretty name, uptime, listening TCP services (`22`, `445`, `3389`, `5900`), cached Windows Update counts, and Windows Reboot Required status.
3. **Streamlined installation & host setup:** Elevated setup (`windows/install.ps1` one-liner + built-in `lanpulse.exe install` / `uninstall`) configuring the service, Private/Domain Windows Firewall rules, tray autostart, pairing password, and optional WoL (including Windows Fast Startup warning/disable), OpenSSH Server, RDP, and SMB setup.
4. **Automated CI/CD & version sync:** GitHub Actions workflow testing, cross-compiling, and publishing `amd64`/`arm64` binaries + `SHA256SUMS.txt` on `v*` tags, with `scripts/bump-version.sh` keeping Linux and Windows versions synchronized.

### Non-Goals
- **Server / Controller mode on Windows:** This client implements LanPulse's `--client` role only. Full multi-peer LAN dashboard, ARP scanning, device identification, and sending Wake-on-LAN / remote power commands to *other* PCs are out of scope.
- **KDE Plasma widget or Linux client changes:** Existing Linux client/server behavior and protocol remain untouched.
- **Code signing (EV/OV Authenticode certificate):** GitHub Release binaries are integrity-verified via `SHA256SUMS.txt`; Authenticode signing is out of scope unless certificates are added later.

### Anti-Goals (Failure Modes to Avoid)
- **Silent HMAC mismatch with Linux:** Any difference in JSON key sorting, ASCII escaping (e.g., `·` in `updates_summary`), HTML escaping (`<>&`), float formatting, or PBKDF2 parameters that causes a Windows client to show `[UNPD]` or reject valid Linux server commands.
- **Stalling or forcing data loss on Reboot/Shutdown:** Remote `reboot` and `poweroff` MUST be strictly graceful (never force-kill unsaved user apps).
- **Opening LanPulse ports on Public Wi-Fi:** Firewall rules must never allow `UDP 47555`, `TCP 47557`, or `ICMPv4-In` on the Windows `Public` network profile.
- **UDP port hijacking / broken multi-process socket sharing:** Never bind `UDP :47555` simultaneously in both the service and the tray process on Windows.
- **Slow or focus-breaking tray startup:** Tray must start minimized silently on login and only pop up the Status window on explicit user click or an incoming `sleeping_soon` countdown (when enabled).

---

## 3. Constraints

- **Protocol compatibility:** Must conform strictly to LanPulse `PROTOCOL_VERSION = 1` (`lanpulse/protocol.py`, `lanpulse/agent.py`, `lanpulse/config.py`, `lanpulse/monitor.py`).
- **Build environment:** Must cross-compile cleanly on Linux (`GOOS=windows GOARCH=amd64|arm64 CGO_ENABLED=0`) and run full unit + Go↔Python interop tests in both Linux CI and Windows CI runners.
- **Supported OS:** Windows 10 (1809+) and Windows 11 (`amd64` and `arm64`), Home / Pro / Enterprise editions (gracefully handling lack of native RDP server on Windows Home).
- **Delivery:** Feature branch + Pull Request on `tekzel/LanPulse`, with Windows one-liner pointing to `https://raw.githubusercontent.com/tekzel/LanPulse/main/windows/install.ps1`.

---

## 4. Approaches Considered

### 4.1 Implementation Language & Toolchain
| Option | Trade-offs | Verdict |
|--------|------------|---------|
| **Go (`CGO_ENABLED=0`, `golang.org/x/sys/windows`)** | Single static `.exe` (~6–9 MB), zero runtime deps, instant cross-compilation from Linux to `windows/amd64` & `windows/arm64`, mature `windows/svc` service support, easy pure-Go Win32 syscall bindings and fast GitHub Actions builds. | **Picked** — cleanest zero-dep cross-compilation and lowest maintenance burden inside a Linux-first repo. |
| **Rust (`windows-rs`)** | Smallest binary (~3–5 MB) and strong Win32 bindings, but slower compile times, steeper cross-compilation setup from Linux (requires mingw/xwin or Windows-only builds), and heavier Win32 GUI boilerplate. | Dropped |
| **C# / .NET 8 NativeAOT or single-file** | First-class WinForms/WPF and WUA COM ergonomics, but requires Windows runners for GUI builds, produces much larger self-contained binaries (~40–70 MB) or requires .NET Desktop Runtime. | Dropped |

### 4.2 Process & Binary Topology
| Option | Trade-offs | Verdict |
|--------|------------|---------|
| **Single unified `lanpulse.exe`** | One binary to distribute, verify, install, and self-update; runs as `--service` under `LocalSystem` and `--tray` in the user session, plus CLI subcommands (`install`, `uninstall`, `apply-key`, `self-update`). | **Picked** — simplest distribution and atomic self-update. |
| **Two binaries (`lanpulse-agent.exe` + `lanpulse-tray.exe`)** | Cleaner separation of console vs GUI subsystems, but doubles release assets, checksums, installer steps, and self-update surface area. | Dropped |

*(Subsystem note: Compiling `lanpulse.exe` with `-H=windowsgui` prevents a flashing console window when launched as the tray or service; CLI subcommands attach to the parent console via `AttachConsole(ATTACH_PARENT_PROCESS)` when invoked from a terminal so stdout/stderr still work cleanly in PowerShell/CMD.)*

### 4.3 GUI Rendering
| Option | Trade-offs | Verdict |
|--------|------------|---------|
| **Pure native Win32 dark-themed UI** | Zero external runtime dependencies, <15 MB RAM, instant startup for urgent 15s Cancel Sleep popups, DPI-aware custom painting (`#0f172a`/`#1e293b`/`#38bdf8`/`#f59e0b`) + DWM dark title bar (`DWMWA_USE_IMMERSIVE_DARK_MODE`). | **Picked** — guarantees zero runtime failures and instant visual response. |
| **Embedded WebView2** | Rich HTML/CSS styling, but depends on Edge WebView2 Runtime and adds ~40–60 MB RAM overhead + slower cold popup latency. | Dropped |
| **Minimal standard Windows dialogs** | Smallest code footprint, but loses visual parity with LanPulse's dark slate Client Companion window. | Dropped |

---

## 5. Detailed Design

### 5.1 Repository Layout
```text
windows/
  go.mod
  go.sum
  cmd/lanpulse/
    main.go                    # CLI/mode dispatcher (--service, --tray, install, uninstall, apply-key, self-update, status, --version, --check-update)
    console_windows.go         # AttachConsole(ATTACH_PARENT_PROCESS) for CLI subcommands under -H=windowsgui
    console_other.go
  internal/
    version/version.go         # Single source of truth for Windows Version string (updated by scripts/bump-version.sh)
    protocol/
      canonical.go             # Python-exact json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=True)
      protocol.go              # HMAC-SHA256 sign/verify, NonceCache (60s TTL), timestamp skew (±30s), MAC normalization
      pbkdf2.go                # PBKDF2-HMAC-SHA256 (salt="LanPulse-Cluster-Key-v1", iter=200000, dkLen=32, RawURLEncoding)
    config/
      config.go                # User config (%APPDATA%\LanPulse\config.json), atomic writes, secret file paths & ACL helpers
    netinfo/
      netinfo.go               # Platform-independent types & helpers
      netinfo_windows.go       # MachineGuid peer ID, GetAdaptersAddresses (wired-first, MAC/IP/broadcast), GetExtendedTcpTable, OS pretty name, GetTickCount64, WoL readiness
      netinfo_other.go         # Stubs for cross-platform unit testing on Linux
    updates/
      updates.go               # Non-blocking 30-min cache + summary formatter matching Linux format_updates_summary()
      updates_windows.go       # Registry reboot-required checks + offline/cached WUA COM scan (via ole/PowerShell-free COM or safe helper)
      updates_other.go
    power/
      power.go                 # PowerBackend interface
      power_windows.go         # SetSuspendState (Sleep/Hibernate), InitiateSystemShutdownExW (strictly graceful Reboot/Shutdown), SeShutdownPrivilege enablement
      power_other.go
    agent/
      agent.go                 # UDP :47555 broadcaster & DISCOVER responder, TCP :47557 HMAC RPC server, sleep countdown timer, state transitions
    ipc/
      protocol.go              # JSON-lines IPC messages (Snapshot, Event, CancelSleep, ReloadSecret, Ping)
      pipe_windows.go          # Named Pipe \\.\pipe\LanPulseClient server (in service) & client (in tray) with SDDL allowing Interactive/Authenticated Users
      pipe_other.go
    service/
      service_windows.go       # Windows Service (LanPulseAgent) via golang.org/x/sys/windows/svc: SERVICE_CONTROL_PRESHUTDOWN + SERVICE_CONTROL_POWEREVENT hooks
      service_other.go
    updater/
      updater.go               # GitHub Releases API check, SemVer comparison, asset download, SHA256SUMS.txt verification, elevated swap orchestration
    ui/
      icon.go                  # Programmatic 32x32 / 64x64 RGBA + HICON generator matching Linux build_tray_icon() (#0f172a, #38bdf8 pulse, #f59e0b amber dot)
      tray_windows.go          # Shell_NotifyIconW tray icon, dynamic tooltip, context menu, balloon/toast notifications
      window_windows.go        # Dark-themed DPI-aware Win32 Client Status window (state pill, host details, amber Sleep Countdown banner + Cancel Sleep button)
      settings_windows.go      # Dark-themed tabbed Settings dialog (General & Updates, Pairing & Security, Notifications) + UAC elevation for Apply Key
      update_dialog_windows.go # Update Available / progress dialog with "Update Now", "Skip Version", "Later"
      theme_windows.go         # DWM dark title bar, dark brushes/fonts/controls helpers, DPI scaling
    setup/
      install_windows.go       # Native install/uninstall/apply-key/self-update helpers (SCM service create/start/stop/delete, Registry Run key, secret.key ACLs, Firewall rules)
  install.ps1                  # PowerShell one-liner installer (downloads right arch from Releases, runs elevated setup, optional WoL + Fast Startup + SSH/RDP/SMB)
  scripts/
    interop_test.py            # Automated Go <-> Python HMAC, CanonicalJSON, and PBKDF2 cross-verification script
```

### 5.2 Wire Protocol Compatibility (Byte-for-Byte Parity)
- **Ports & Constants:** Identical to `lanpulse/__init__.py`:
  - `PROTOCOL_VERSION = 1`, `UDP_PORT = 47555`, `AGENT_TCP_PORT = 47557`
  - `HEARTBEAT_INTERVAL = 15s`, `TIMESTAMP_SKEW = 30s`, `NONCE_TTL = 60s`
- **PBKDF2 Password Derivation:**
  - Trim leading/trailing whitespace from password (matching Python `password.strip()`).
  - `PBKDF2(SHA256, utf8(cleaned), salt="LanPulse-Cluster-Key-v1", iterations=200000, dkLen=32)`.
  - Base64 URL-safe encode with no `=` padding (`base64.RawURLEncoding.EncodeToString`).
- **Python-Compatible `CanonicalJSON`:**
  - Exclude `"sig"` key.
  - Recursively sort object keys lexicographically by Unicode code point.
  - Compact separators (`,` and `:`, no whitespace).
  - Escape all non-ASCII runes (`r >= 0x80`) as lowercase `\uXXXX` (and UTF-16 surrogate pairs for `r > 0xFFFF`), matching Python's `json.dumps(..., ensure_ascii=True)`.
  - Do **not** HTML-escape `<`, `>`, `&` (unlike Go's default `json.Marshal`).
  - Serialize whole-number floats consistently with Python when a value is typed as float (e.g., `countdown_until` as `float64` with explicit `.0` when integral, or matching Python's `repr`/`json.dumps` float behavior); integers (`v`, `ts`, `uptime_sec`, `agent_port`, `updates_available`, `delay_sec`) serialize as integers.
- **UDP Envelope (`HEARTBEAT` / `STATE_CHANGE`):**
  ```json
  {
    "v": 1,
    "type": "HEARTBEAT",
    "id": "<16-hex-char SHA256(MachineGuid)>",
    "name": "<short computer hostname>",
    "ip": "<primary IPv4>",
    "mac": "<primary lowercase colon MAC>",
    "all_macs": ["aa:bb:cc:dd:ee:ff"],
    "all_ips": ["192.168.1.42"],
    "wol_enabled": true,
    "os": "Windows 11 Pro",
    "uptime_sec": 12345,
    "services": ["rdp", "smb", "ssh", "sftp"],
    "state": "awake",
    "agent_port": 47557,
    "updates_available": 2,
    "updates_summary": "2 pending updates (Windows Update)",
    "reboot_required": false,
    "ts": 1735800000,
    "nonce": "<16-hex-char random>",
    "sig": "<64-hex-char HMAC-SHA256>"
  }
  ```
  - During `sleeping_soon`, include `"countdown_until"` (Unix epoch float seconds) and `"requester"` (string).
  - Responds to UDP `{"type": "DISCOVER"}` with an immediate `HEARTBEAT` carrying the current state (`awake` or `sleeping_soon`).
  - Broadcasts to all active subnet broadcast addresses plus `255.255.255.255`.
- **TCP Power RPC (`:47557`, newline-delimited JSON):**
  - Requires configured non-empty secret, valid `v == 1`, valid HMAC-SHA256, `|now - ts| <= 30s`, fresh nonce (`len >= 8`, 60s TTL), and optional `target_id == self.peer_id`.
  - Actions:
    - `status`: returns `{"ok": true, "id": ..., "state": ..., ...extra}`.
    - `cancel_power`: cancels pending timer, broadcasts `HEARTBEAT` `awake` (3x), returns `{"ok": true, "cancelled": bool, "state": "awake"}`.
    - `suspend`: clamps `delay_sec` to `[0, 300]`. If `delay_sec > 0`, schedules timer, pushes IPC event to tray, broadcasts `STATE_CHANGE` `sleeping_soon` (3x), returns `{"ok": true, "action": "suspend", "state": "sleeping_soon", "delay_sec": N, "countdown_until": T}`. If `delay_sec == 0`, schedules 150ms execution and broadcasts `asleep` (3x).
    - `hibernate`: schedules 150ms execution, broadcasts `STATE_CHANGE` `hibernating` (3x).
    - `reboot`: schedules 150ms execution, broadcasts `STATE_CHANGE` `rebooting` (3x).
    - `poweroff`: schedules 150ms execution, broadcasts `STATE_CHANGE` `off` (3x).

### 5.3 Windows Service, Power Hooks & Graceful Power Execution
- **Service Identity:** Name `LanPulseAgent`, Display Name `LanPulse Client Agent`, Start Type `Automatic`, Recovery action: restart on failure after 5s/15s/60s.
- **Accepted Service Controls:**
  - `svc.AcceptStop | svc.AcceptShutdown | svc.AcceptPreShutdown | svc.AcceptPowerEvent`
  - **`SERVICE_CONTROL_POWEREVENT`:**
    - `PBT_APMSUSPEND` (`0x0004`): immediately broadcast `STATE_CHANGE` `"asleep"` (3 repeats, 40ms spacing).
    - `PBT_APMRESUMEAUTOMATIC` (`0x0012`) / `PBT_APMRESUMESUSPEND` (`0x0007`): spawn goroutine sleeping 1.5s (for NIC DHCP/link up), then broadcast `HEARTBEAT` `"awake"` (2 repeats, 100ms spacing).
  - **`SERVICE_CONTROL_PRESHUTDOWN` (`0x000F`):** (Runs *before* network services tear down, analogous to `systemd-logind` delay inhibitor):
    - Broadcast `STATE_CHANGE` `"off"` (3 repeats, 40ms spacing) — or `"rebooting"` if an internal LanPulse `reboot` action was just triggered — then cleanly stop the service.
- **Graceful Power Execution (`power_windows.go`):**
  - Enable `SeShutdownPrivilege` on the service process token before executing power calls.
  - **`suspend`:** `PowrProf.dll!SetSuspendState(bHibernate=0, bForce=0, bWakeupEventsDisabled=0)`.
  - **`hibernate`:** `PowrProf.dll!SetSuspendState(bHibernate=1, bForce=0, bWakeupEventsDisabled=0)`.
  - **`reboot`:** `Advapi32.dll!InitiateSystemShutdownExW(nil, "LanPulse remote reboot", 0, bForceAppsClosed=FALSE, bRebootAfterShutdown=TRUE, SHTDN_REASON_MAJOR_OTHER|SHTDN_REASON_MINOR_OTHER|SHTDN_REASON_FLAG_PLANNED)`.
  - **`poweroff`:** Same call with `bRebootAfterShutdown=FALSE` and `bForceAppsClosed=FALSE`.
  - Because `bForceAppsClosed=FALSE` is strictly enforced, Windows will abort shutdown/reboot if a logged-in user has blocking unsaved documents. If the call fails or Windows aborts, the service continues running and subsequent heartbeats report `awake` again.

### 5.4 Host Telemetry & Pending Windows Updates
- **Peer ID:** Read `HKLM\SOFTWARE\Microsoft\Cryptography\MachineGuid`; SHA-256 hex truncated to 16 chars (fallback: `SHA256(hostname + ":" + primary_mac)[:16]`).
- **Network Interfaces (`GetAdaptersAddresses`):**
  - Collect operational (`IfOperStatusUp`) non-loopback IPv4 interfaces.
  - Classify wired Ethernet (`IF_TYPE_ETHERNET_CSMACD`, excluding known virtual/VPN/Hyper-V/WSL/Docker/Tailscale/WireGuard/Bluetooth descriptions) ahead of Wi-Fi (`IF_TYPE_IEEE80211`) and virtual adapters.
  - Compute subnet broadcast per interface (`ip | ^mask`); collect all physical MACs (`all_macs`, wired first) and active IPv4s (`all_ips`).
- **Wake-on-LAN Readiness (`wol_enabled`):**
  - Inspect primary wired NIC registry power-management / PnP capabilities (`PnPCapabilities` bit `0x10` / Wake-on-Magic-Packet NIC registry properties like `*WakeOnMagicPacket` / `WakeOnMagicPacket` == `"1"`) and report `wol_enabled: true` only when the primary interface is wired Ethernet with magic-packet wake enabled.
- **OS Pretty Name:** Read `HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion` (`ProductName`, `CurrentBuildNumber`, `DisplayVersion`); adjust `"Windows 10 ..."` to `"Windows 11 ..."` when `CurrentBuildNumber >= 22000` (matching Windows' well-known registry quirk), e.g., `"Windows 11 Pro (24H2)"` or `"Windows 11 Pro"`.
- **Uptime:** `kernel32!GetTickCount64() / 1000`.
- **Listening Services:** Query `iphlpapi!GetExtendedTcpTable` for both IPv4 (`AF_INET`) and IPv6 (`AF_INET6`) listeners (`MIB_TCP_STATE_LISTEN`):
  - `22` → `ssh`, `sftp`; `3389` → `rdp`; `5900` → `vnc` (sorted unique list).
  - **`445` → `smb` (gated):** Because Windows' `LanmanServer` listens on port 445 out of the box even when sharing is disabled, only advertise `"smb"` when port `445` is listening **and** the host has at least one non-admin disk share (`NetShareEnum` level 1, `STYPE_DISKTREE`, excluding special/admin shares ending in `$` like `C$`, `ADMIN$`, `IPC$`) **and** inbound SMB (port `445/TCP`) is allowed in Windows Firewall on Private or Domain profiles (queried via `HNetCfg.FwPolicy2` / netsh fallback).
- **Pending Windows Updates & Reboot Required (`updates_windows.go`):**
  - **Reboot Required (instant registry check on every heartbeat/get):** Check existence of authoritative Windows update reboot keys:
    1. `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending`
    2. `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootInProgress`
    3. `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired`
    *(Deliberately omits `PendingFileRenameOperations`, which frequently contains benign transient temp-file cleanups from normal installers and would cause false `[RBT]` badges.)*
  - **Pending Windows Updates (cached every 30 min, non-blocking background goroutine):**
    - Run an **offline/cached** Windows Update Agent (WUA) COM search (`Microsoft.Update.Session` → `CreateUpdateSearcher()` with `Online = false`, query `"IsInstalled=0 and IsHidden=0 and Type='Software'"`). Offline mode queries the local Windows Update cache instantaneously without waking external servers or burning bandwidth.
    - Format summary identically to Linux (`lanpulse/updates.py`): e.g. `"3 pending updates (Windows Update)"`, appending `" · Reboot required"` when `reboot_required` is true, or `"Reboot required to finish applying updates"` when count is 0 and reboot is pending.
    - Respect `LANPULSE_DISABLE_UPDATE_PROBE=1` env var just like Linux.

### 5.5 Secret Storage, Permissions & IPC
- **Secret file:** `C:\ProgramData\LanPulse\secret.key` (UTF-8 trimmed key, single line).
  - **NTFS ACL:** `SYSTEM: Full Control`, `Administrators: Full Control`, `BUILTIN\Users: Read & Execute / Read` (write denied to non-admins; inheritance disabled).
  - Mirrors Linux `/etc/lanpulse/secret.key` (`root:lanpulse 0640`): Settings dialog can display and copy the current key without UAC, while modifying/applying a key runs `lanpulse.exe apply-key --stdin` elevated via `ShellExecuteW("runas", ...)` (passing key via temp file with owner-only ACL or anonymous pipe / stdin, never exposed in public process command-line arguments!).
- **User configuration:** `%APPDATA%\LanPulse\config.json` (atomic temp-file + `MoveFileExW(MOVEFILE_REPLACE_EXISTING)`):
  - Fields: `autostart`, `notify_enabled`, `notify_on_sleep_warning`, `popup_on_sleep_warning`, `check_updates_enabled`, `update_check_interval_hours` (default `6`), `skipped_version`.
- **Named Pipe IPC (`\\.\pipe\LanPulseClient`):**
  - Created by `LanPulseAgent` service with SDDL granting read/write to `SYSTEM`, `Administrators`, and `Authenticated Users` (local only, `PIPE_REJECT_REMOTE_CLIENTS`).
  - Supports multiple concurrent tray clients (e.g., fast user switching / RDP sessions).
  - **Messages (newline-delimited JSON):**
    - Tray → Service: `{"cmd": "subscribe"}`, `{"cmd": "cancel_sleep"}`, `{"cmd": "reload_secret"}`, `{"cmd": "trigger_heartbeat"}`.
    - Service → Tray: `{"type": "snapshot", ...}` (pushed immediately on connect and on every state/metadata/countdown change: `id`, `name`, `ip`, `mac`, `os`, `state`, `countdown_until`, `requester`, `paired`, `wol_enabled`, `services`, `updates_available`, `updates_summary`, `reboot_required`, `service_active: true`).
  - Tray automatically reconnects with backoff if the service restarts (e.g., during self-update) and displays `System agent: Not running` (red) when the pipe is unreachable.
- **Single-instance Tray Enforcement:** Named Win32 Mutex `Local\LanPulseClientTray` + registered window message so launching `lanpulse.exe` while already running brings the existing Status window to the foreground instead of spawning a second tray icon.

### 5.6 Native Win32 Dark UI & System Tray
Matches `lanpulse/ui/client_window.py` and `lanpulse/ui/tray.py` visually and functionally:
- **Color Palette:**
  - Background `#0f172a`, Card `#1e293b`, Card border `#334155`, Status bar `#0b1120`
  - Primary text `#f8fafc`, Secondary label `#94a3b8`, Muted note `#64748b`
  - Accent cyan `#38bdf8`, Update button blue `#2563eb` / `#3b82f6`
  - State colors: Awake `#22c55e`, Sleeping Soon `#f59e0b`, Asleep/Hibernating `#818cf8`, Off/Error `#ef4444`
  - Urgent Sleep Banner: fill `#451a03`, border `#f59e0b`, text `#fde68a`, Cancel button `#f59e0b` with dark `#0f172a` bold label
- **Tray Icon & Menu (`Shell_NotifyIconW`):**
  - Programmatically rendered 32×32/64×64 rounded slate square with cyan pulse waveform; adds amber `#f59e0b` badge dot when `state == "sleeping_soon"`.
  - Dynamic tooltip: `"LanPulse Client — <Name>: Awake (Paired)"` or `"LanPulse Client — <Name>: Sleeping in 12s! Click to cancel."`.
  - Left-click / double-click opens & focuses the Status Window.
  - Right-click context menu:
    1. `<Name>  [<State>]` (disabled header)
    2. `Cancel Sleep (Ns)` (shown only during `sleeping_soon`)
    3. Separator
    4. `Client Status`
    5. Separator
    6. `Update to vX.Y.Z…` (when update available) OR `Check for Updates`
    7. `Settings…`
    8. `Quit LanPulse`
- **Status Window (`460×380` logical px, DPI-scaled):**
  - Header: `LanPulse Client` + `vX.Y.Z · Client companion mode` + optional blue `Update to vX.Y.Z` button + `Settings` button.
  - Conditional amber **Sleep Countdown Banner** (`Remote sleep requested by <requester> — suspending in Ns.` + prominent `Cancel Sleep` button).
  - Status card: colored status dot + hostname + state pill badge, plus key-value rows for `IP address`, `Ethernet MAC`, `OS`, `System agent` (`Active (LanPulseAgent)` / `Not running`), `Pairing` (`Paired (cluster key loaded)` / `Unpaired`), `Wake-on-LAN` (`Ready (magic packet enabled)` / `Check BIOS/NIC Wake-on-LAN settings`), and `Updates` (shown when updates or reboot pending).
  - Explanatory footer note + status bar (`LanPulse Client vX.Y.Z ready`).
  - Closing the window hides to tray (does not exit); `Quit LanPulse` from tray exits the tray app while leaving the `LanPulseAgent` background service running.
- **Urgent Sleep Countdown Alert:**
  - When IPC transitions `state` into `sleeping_soon`:
    - If `notify_enabled && notify_on_sleep_warning`: show Windows tray balloon/toast notification (`NIIF_WARNING`, `"LanPulse — Sleep Countdown"`, `"Remote sleep requested. Sleeping in Ns. Click to open and cancel."`).
    - If `popup_on_sleep_warning` (default `true`): immediately restore, raise, and bring the Status Window to the foreground (`SetForegroundWindow` / temporary `HWND_TOPMOST` flash) displaying the live 1-second countdown and `Cancel Sleep` button.
- **Settings Dialog (3 Tabs):**
  1. **General & Updates:** Start minimized on login (per-user `autostart` setting in `%APPDATA%\LanPulse\config.json`, default `true`, honored when Windows launches `lanpulse.exe --tray --minimized --autostart` via machine-wide `HKLM\...\Run` so no UAC is needed to toggle), Automatically check GitHub for updates, current version label + `Check Now` button.
  2. **Pairing & Security:**
     - *Pair with Password (Recommended):* Password box (masked + `Show` toggle), `Derive Key`, `Derive & Apply to Service…` (UAC).
     - *Derived / Raw Cluster Key:* Key box (masked + `Show` toggle, preloaded from `C:\ProgramData\LanPulse\secret.key`), `Generate Random Key`, `Copy Key`, `Apply to Service…` (UAC).
     - Status line showing secret path (`C:\ProgramData\LanPulse\secret.key`) and sync state.
  3. **Notifications:** Enable desktop notifications, Urgent notification when remote Sleep countdown starts, Pop up Status window on Sleep countdown.

### 5.7 Self-Updater (GitHub Releases)
- **Check Schedule:** 1.5s after tray startup (unless `--no-update-check` or `LANPULSE_NO_UPDATE_CHECK=1` or disabled in Settings) and every 6 hours (`update_check_interval_hours`), plus manual `Check for Updates`.
- **Discovery:** Queries `https://api.github.com/repos/tekzel/LanPulse/releases/latest` (with `User-Agent: LanPulse-Windows/<ver>`), parses `tag_name` (SemVer), and locates:
  - Binary asset: `lanpulse-windows-amd64.exe` or `lanpulse-windows-arm64.exe` (matching `runtime.GOARCH`).
  - Checksums asset: `SHA256SUMS.txt`.
  - Gracefully treats missing release / 404 / missing Windows asset as `"up_to_date"` or informative offline message without nagging.
- **Apply Flow (`Update Now`):**
  1. Downloads binary + `SHA256SUMS.txt` into `%TEMP%\LanPulse-update-<ver>\`.
  2. Verifies SHA-256 hash strictly matches `SHA256SUMS.txt` (aborts on mismatch or missing entry).
  3. Launches elevated `lanpulse.exe self-update --source <staged.exe> --target "C:\Program Files\LanPulse\lanpulse.exe" --relaunch-tray` via UAC (`ShellExecuteW("runas")`).
  4. Elevated helper:
     - Signals existing tray instance(s) to exit cleanly.
     - Stops `LanPulseAgent` service (waiting up to 15s for `SERVICE_STOPPED`).
     - Moves old `lanpulse.exe` → `lanpulse.exe.old` and copies/moves staged binary into place (with automatic rollback to `.old` if swap or service start fails).
     - Starts `LanPulseAgent` service.
     - Relaunches non-elevated tray app (or returns exit code `0` to the updater process which spawns the new `lanpulse.exe --tray --minimized` in the original user session before exiting — **preferred**, so the relaunched tray never runs accidentally elevated!).

### 5.8 Installer & Windows Host Setup (`windows/install.ps1` + `lanpulse.exe install`)
- **One-liner:**
  ```powershell
  irm https://raw.githubusercontent.com/tekzel/LanPulse/main/windows/install.ps1 | iex
  ```
- **Supported Parameters (interactive wizard when omitted, non-interactive when flags passed):**
  - `-Password <string>` / `-Secret <string>`
  - `-Autostart` (default enabled in wizard)
  - `-EnableWoL` / `-DisableFastStartup`
  - `-InstallSSH`, `-EnableRDP`, `-EnableSMB`, `-InstallAllServices`, `-SkipServices`
  - `-BinaryPath <local .exe>` (for offline/local testing without downloading from Releases)
  - `-Uninstall`
- **Installation Steps:**
  1. Self-elevate to Administrator if not already elevated.
  2. Detect architecture (`amd64` / `arm64`) and download matching `lanpulse-windows-<arch>.exe` + `SHA256SUMS.txt` from the latest GitHub Release (verifying SHA-256), or use `-BinaryPath`.
  3. Install binary to `C:\Program Files\LanPulse\lanpulse.exe`.
  4. Create `C:\ProgramData\LanPulse\secret.key` (from `-Password` via PBKDF2, `-Secret`, interactive prompt, or random key) with strict ACLs (`SYSTEM:F`, `Administrators:F`, `Users:R`).
  5. Run `lanpulse.exe install`:
     - Register/update and start `LanPulseAgent` Windows Service (`Automatic` start, failure recovery).
     - Create idempotent Windows Firewall inbound rules scoped strictly to `Profile = Private, Domain`:
       - `LanPulse Agent Discovery (UDP-In)` (`47555/UDP`)
       - `LanPulse Agent Power RPC (TCP-In)` (`47557/TCP`)
       - `LanPulse Agent Ping (ICMPv4-In)` (ICMPv4 Echo Request type 8, so the Linux server's wake/reboot/timeout ping fallbacks work cleanly on default Windows hosts)
     - Add All-Users Start Menu shortcut (`%ProgramData%\Microsoft\Windows\Start Menu\Programs\LanPulse Client.lnk`) + machine-wide autostart (`HKLM\Software\Microsoft\Windows\CurrentVersion\Run\LanPulse` → `"C:\Program Files\LanPulse\lanpulse.exe" --tray --minimized --autostart`). When launched with `--autostart`, the tray checks the current user's `%APPDATA%\LanPulse\config.json` (`autostart`, default `true`) and exits silently if that user opted out.
  6. **Optional Wake-on-LAN & Fast Startup:**
     - Enable NIC magic-packet wake on active wired Ethernet adapter(s) (`Set-NetAdapterPowerManagement` / `Enable-NetAdapterPowerManagement` / `Set-NetAdapterAdvancedProperty` Wake on Magic Packet).
     - Check `HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Power\HiberbootEnabled`: if `1`, warn clearly that Windows Fast Startup blocks Wake-on-LAN after Shutdown, and prompt (or apply with `-DisableFastStartup`) to set `HiberbootEnabled = 0`.
  7. **Optional Remote-Access Services (mirroring Linux `setup-client-services.sh`):**
     - **SSH / SFTP (port 22):** Check `sshd` service; offer to install & enable Windows OpenSSH Server capability (`OpenSSH.Server~~~~0.0.1.0`), set `Automatic` startup, start `sshd`, and ensure firewall rule.
     - **RDP (port 3389):** Check Windows edition (`Win32_OperatingSystem` / `EditionID`). On Home editions, report cleanly that native Windows RDP Server requires Windows Pro/Enterprise and skip without error. On Pro/Enterprise, check `fDenyTSConnections` and offer to enable Remote Desktop + Windows Firewall `Remote Desktop` group.
     - **SMB File Sharing (port 445):** Check `LanmanServer` + File and Printer Sharing firewall group; offer to enable on `Private` profile.
  8. Launch tray companion (`lanpulse.exe --tray --minimized`) in the non-elevated user session (via Explorer shell token / scheduled one-shot task or direct launch if already user context).
- **Uninstaller (`lanpulse.exe uninstall` / `install.ps1 -Uninstall`):** Stops tray & service, deletes `LanPulseAgent` service, removes all three LanPulse firewall rules (`UDP 47555`, `TCP 47557`, `ICMPv4-In`), removes `HKLM\...\Run\LanPulse` & All-Users Start Menu shortcut, and removes `C:\Program Files\LanPulse` (optionally preserving or purging `C:\ProgramData\LanPulse\secret.key` with `--purge`).

### 5.9 CI/CD & Version Synchronization
- **`scripts/bump-version.sh`:** Update to also bump `windows/internal/version/version.go` (`const Version = "X.Y.Z"`) and stage it in `--tag` commits alongside `lanpulse/__init__.py` and `plasmoid/.../metadata.json`.
- **GitHub Actions (`.github/workflows/windows-client.yml`):**
  - Triggers on `push` / `pull_request` touching `windows/**` or `lanpulse/protocol.py` or `lanpulse/config.py`, plus `push` on tags `v*` and `workflow_dispatch`.
  - **Linux job:** runs existing Python `unittest` suite, runs `go test ./...` for platform-independent Go packages (`protocol`, `config`, `updates`, `agent`, `updater`), runs `windows/scripts/interop_test.py` verifying live Go ↔ Python PBKDF2, CanonicalJSON, HMAC-SHA256, and TCP power RPC interop, and cross-compiles `GOOS=windows GOARCH=amd64` and `GOARCH=arm64`.
  - **Windows job (`windows-latest`):** runs `go test ./...` natively on Windows (exercising Win32 netinfo, registry, Named Pipe IPC, icon generation, and power/service unit tests), validates `windows/install.ps1` syntax via PowerShell parser, builds `lanpulse-windows-amd64.exe` and `lanpulse-windows-arm64.exe` with `-ldflags "-H=windowsgui -s -w -X ..."`, and generates `SHA256SUMS.txt`.
  - **Release job (on `v*` tags):** uploads `lanpulse-windows-amd64.exe`, `lanpulse-windows-arm64.exe`, and `SHA256SUMS.txt` to the GitHub Release (creating the release if not present).

---

## 6. What's Left to the Builder

- Exact Win32 control IDs, custom `WM_PAINT` layout math, and scroll/DPI helper internals in `internal/ui/`.
- Exact Go dependency versions (`golang.org/x/sys`, `golang.org/x/crypto` for PBKDF2, and `github.com/go-ole/go-ole` or direct Win32 `ole32`/`oleaut32` COM dispatch for WUA offline scan — keeping `CGO_ENABLED=0` strictly intact).
- Internal unit-test harnesses, mock implementations for `PowerBackend` / `NetInfo` / `UpdateProbe` / `HTTPClient`, and helper test fixtures.
- Exact SDDL string construction and error-logging format in Windows Event Log / `%ProgramData%\LanPulse\agent.log` (with log rotation so the log stays bounded).

---

## 7. Verification Plan

1. **Cross-Language Wire Interop (`windows/scripts/interop_test.py`):**
   - Verify identical PBKDF2 output between Python `derive_secret_from_password()` and Go for ASCII, Unicode, whitespace-padded, and long passwords.
   - Verify identical `CanonicalJSON` bytes and HMAC-SHA256 signatures for envelopes containing non-ASCII characters (`·`), HTML chars (`<>&`), booleans, arrays, integers, and float `countdown_until`.
   - Spin up the real Go agent (with dry-run power backend) on loopback and send real Python `send_power_command()` RPCs (`status`, `suspend` with delay, `cancel_power`, `reboot`, `poweroff`, invalid signature, expired timestamp, replayed nonce) and verify Python `LanPulseMonitor.handle_packet()` accepts and parses Go's signed UDP envelopes.
2. **Go Unit Tests:** `go test -v ./...` covering protocol, nonce replay, PBKDF2, agent state machine & timers, IPC JSON framing, updater SemVer/SHA-256 verification, and updates summary formatting.
3. **Cross-Compilation Verification:** Confirm `CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build` and `GOARCH=arm64 go build` succeed cleanly with zero warnings/errors on Linux.
4. **Existing Linux Suite:** Run `python3 -m unittest discover -s tests -v` to confirm zero regressions in Linux LanPulse.
