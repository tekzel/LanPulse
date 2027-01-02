# LanPulse

Peer-to-peer Linux network status monitor, Wake-on-LAN sender, and HMAC-authenticated remote power controller with a **Qt System Tray App** and an optional **KDE Plasma 6 Panel Widget**.

Zero external `pip` dependencies — built strictly with Python 3 stdlib, `PySide6`/`PyQt5`, `dbus`, and `GLib`.

## Features

- **True 3-State Detection (`Awake` / `Asleep` / `Off`, plus `Sleeping Soon`, `Waking…`, `Rebooting…`, `Offline`):**
  Headless `lanpulse-agent` holds a `systemd-logind` delay inhibitor lock and broadcasts signed UDP announcements right before suspending or shutting down.
- **One-Click Wake-on-LAN:** Sends 102-byte magic packets over subnet + global broadcast (`UDP :9`).
- **Immediate Remote Sleep with Configurable Cancellable Delay (default `15s`):**
  Clicking **Sleep** immediately starts a countdown (`Sleeping in 15s…`), alerts the target machine, and shows a **Cancel Sleep** button on both machines. **Reboot** and **Shutdown** always require confirmation.
- **HMAC-SHA256 Security:** All remote power RPCs (`suspend`, `reboot`, `poweroff`, `cancel_power`) require a valid pre-shared cluster secret, ±30s timestamp window, and replay-protected nonce.
- **Auto-Discovery & Device Identification (Zero `sudo`):** Discovers LanPulse peers (`UDP :47555` `DISCOVER`) and unmanaged LAN devices via ARP + optional `/24` sweep. Automatically identifies unmanaged devices using default-gateway detection, system IEEE OUI vendor lookup (`/usr/share/ieee-data/oui.txt` + private/randomized MAC detection), pure-Python NetBIOS (`UDP :137`), mDNS (`avahi-resolve`), reverse DNS, and fast TCP port/HTTP/SSH banner probes — with a **Device Details** dialog, **Open Web UI**, and **Hide / Restore** support.
- **Desktop Notifications:** Alerts on wake, sleep, shutdown, unexpected offline, and urgent remote sleep countdown warnings.
- **Quick Launch:** One-click **SSH terminal**, **Shared Folder** (`sftp://` / `smb://`), **RDP**, and **VNC**.
- **Deployment Roles:**
  - `--server` (**Altair**): installs `lanpulse-agent` + full Qt System Tray/Dashboard + **KDE Plasma 6 Desktop Widget** (no duplicate system tray widget)
  - `--client` (**Ruby** & other PCs): installs `lanpulse-agent` + minimal **Client Companion** tray app (shows only this PC's status, pairing, WoL, and urgent **Cancel Sleep** alert)
- **Password-Seeded Pairing:** Enter the same pairing password on every PC (in **Settings → Pairing & Security** or during install with `--password`) to deterministically derive an identical 256-bit cluster key via PBKDF2-HMAC-SHA256 — no copying or pasting long keys. Only the derived key is stored on disk; the plaintext password is never saved.

## Quick Start (One-Line Installer)

Interactive wizard (asks for Client vs Server, WoL, autostart, and pairing password):

```bash
curl -sL tekzel.github.io/lp | bash
```

*(Alias: `curl -sL tekzel.github.io/lanpulse | bash`)*

Or pass flags directly:

```bash
# Server (Altair)
curl -sL tekzel.github.io/lp | bash -s -- --server --autostart --enable-wol --password "<YOUR_PAIRING_PASSWORD>"

# Client (Ruby / other PCs)
curl -sL tekzel.github.io/lp | bash -s -- --client --autostart --enable-wol --password "<YOUR_PAIRING_PASSWORD>"
```

## Manual Install from Source

### 1. On the Server PC (Altair — Full Tray/Dashboard + Plasma 6 Desktop Widget + Agent)

```bash
./install.sh --server --autostart --enable-wol --password "<YOUR_PAIRING_PASSWORD>"
```

*(Omit `--password` to be prompted interactively.)*  
To add the desktop widget on Altair: **Right-click your desktop → Add Widgets… → search `LanPulse`**.

### 2. On Each Client PC (Ruby, etc. — Client Companion Tray + Agent Only)

```bash
./install.sh --client --autostart --enable-wol --password "<YOUR_PAIRING_PASSWORD>"
```

During client installation, LanPulse automatically checks whether **SSH / Files (SFTP, port 22)**, **Samba (SMB, port 445)**, and **RDP (port 3389)** are installed and active, and prompts to install/enable any missing servers (`krdp` on KDE Plasma 6, `gnome-remote-desktop` on GNOME, or `xrdp` on Linux Mint/X11).

Non-interactive flags: `--install-ssh`, `--install-samba` (alias `--install-smb`), `--install-rdp`, `--install-all-services`, or `--skip-services`.

To run this check standalone on an already-installed client PC:

```bash
~/.local/share/lanpulse-src/scripts/setup-client-services.sh
```

You can also pair or change the password anytime in **Settings → Pairing & Security** (click **Derive & Apply to Local Agent…**).

## Ports Used

| Port | Scope | Purpose |
|------|-------|---------|
| `47555/udp` | LAN Broadcast | Peer heartbeats, `STATE_CHANGE`, `DISCOVER` probes |
| `47557/tcp` | LAN | HMAC-SHA256 authenticated power commands |
| `9/udp` | Outbound Broadcast | Standard Wake-on-LAN magic packets |
| `127.0.0.1:47556/tcp` | Localhost only | JSON API connecting Qt Tray App & Plasma 6 Widget |

## Running Manually

```bash
python3 main.py                   # Open dashboard + tray icon
python3 main.py --minimized       # Start minimized to system tray
python3 main.py --headless        # Run monitor + localhost API only (no Qt GUI)
python3 main.py --version         # Print version (e.g. LanPulse 0.1.0)
python3 main.py --check-update    # Check GitHub for a newer version
python3 main.py --no-update-check # Skip automatic startup update check
```

## Versioning & Updates

LanPulse uses **Semantic Versioning (`MAJOR.MINOR.PATCH`)** starting at **`v0.1.0`**.

- **Automatic Update Check (same as `TekSetup`):** On startup (and every 6 hours while running), LanPulse checks `raw.githubusercontent.com/tekzel/LanPulse/main/lanpulse/__init__.py` for a newer `__version__` (zero API rate limits). Set `LANPULSE_NO_UPDATE_CHECK=1` or uncheck automatic checks in **Settings → General & Power** to disable.
- **One-Click Self-Update:** When a newer version is available, LanPulse prompts in the dashboard/tray (and shows an update banner in the Plasma 6 widget). Accepting performs a safe fast-forward `git` update from `origin/main`, refreshes installed Plasma widget / desktop launcher files, offers to restart `lanpulse-agent.service` if active, and restarts LanPulse.
- **Bumping the Version:**
  ```bash
  ./scripts/bump-version.sh 0.2.0 --tag
  git push origin main && git push origin v0.2.0
  ```

## Windows Client (Native `.exe`)

LanPulse includes a zero-dependency native Windows client (`windows/`, written in pure Go for `amd64` and `arm64`) with full Linux `--client` parity:

- **Background Windows Service (`LanPulseAgent`):** Runs at boot (including at the Windows lock/login screen), broadcasts signed UDP `:47555` heartbeats & pre-sleep/pre-shutdown announcements, handles HMAC-SHA256 TCP `:47557` power commands (cancellable remote Sleep, Hibernate, and strictly graceful Reboot/Shutdown), reports cached Windows Update & Reboot Required status (`[UPD]` / `[RBT]`), and advertises SSH/RDP/SMB/VNC services (gating SMB on real non-admin shares + firewall).
- **Dark-Themed Native System Tray Companion:** Same `#0f172a` / `#38bdf8` pulse tray icon (with amber countdown dot), Status window, urgent **Cancel Sleep** popup + Windows notification, password-seeded pairing Settings dialog, and one-click SHA-256 verified self-updater from GitHub Releases.
- **Scoped Windows Firewall Rules:** Opens `UDP 47555`, `TCP 47557`, and `ICMPv4-In` (ping fallback) strictly on **Private & Domain** network profiles (never Public Wi-Fi).

### Graphical Windows Installer (Recommended)

Download **`LanPulse-Setup-<version>-amd64.exe`** (or `arm64` for ARM Windows PCs) from [GitHub Releases](https://github.com/tekzel/LanPulse/releases) and double-click to install:

- Handles UAC elevation, in-place upgrades, `LanPulseAgent` service registration, Private/Domain firewall rules, Start Menu shortcut, and **Windows Settings → Installed Apps** uninstallation automatically.
- Includes optional wizard checkboxes for **Start on login**, **Wake-on-LAN**, **Disable Windows Fast Startup**, **OpenSSH Server**, **Remote Desktop (Pro/Enterprise)**, **SMB File Sharing**, and an optional masked **Pairing Password** screen.
- Launches the system tray companion automatically in your normal user session when finished.

### Optional PowerShell CLI Install

For scripted or headless deployments:

```powershell
irm https://raw.githubusercontent.com/tekzel/LanPulse/main/windows/install.ps1 | iex
```

Non-interactive example with flags:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/tekzel/LanPulse/main/windows/install.ps1))) `
  -Password "<YOUR_PAIRING_PASSWORD>" -Autostart -EnableWoL -DisableFastStartup -InstallSSH
```

Uninstall (or use **Windows Settings → Installed Apps** if installed via Setup `.exe`):

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/tekzel/LanPulse/main/windows/install.ps1))) -Uninstall
```

### Building the Windows Binary from Source (Linux or Windows)

```bash
cd windows
CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build -trimpath -ldflags "-H=windowsgui -s -w" -o lanpulse-windows-amd64.exe ./cmd/lanpulse
CGO_ENABLED=0 GOOS=windows GOARCH=arm64 go build -trimpath -ldflags "-H=windowsgui -s -w" -o lanpulse-windows-arm64.exe ./cmd/lanpulse
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
cd windows && go test ./... -v && cd ..
python3 windows/scripts/interop_test.py
```
