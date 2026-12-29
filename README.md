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
- **Auto-Discovery:** Discovers both LanPulse peers (`UDP :47555` `DISCOVER`) and unmanaged LAN devices via ARP + optional `/24` sweep.
- **Desktop Notifications:** Alerts on wake, sleep, shutdown, unexpected offline, and urgent remote sleep countdown warnings.
- **Quick Launch:** One-click **SSH terminal**, **Shared Folder** (`sftp://` / `smb://`), **RDP**, and **VNC**.
- **Deployment Roles:**
  - `--server` (**Altair**): installs `lanpulse-agent` + Qt System Tray App + **KDE Plasma 6 Panel Widget**
  - `--client` (**Ruby** & other PCs): installs `lanpulse-agent` + Qt System Tray App only (no widget)

## Quick Install

### 1. On the Server PC (Altair — Tray + Plasma 6 Widget + Agent)

```bash
./install.sh --server --autostart --enable-wol
```

This prints your generated **Cluster Key**. Right-click your Plasma 6 panel → **Add Widgets…** → search **LanPulse**.

### 2. On Each Client PC (Ruby, etc. — Tray + Agent Only)

```bash
./install.sh --client --autostart --enable-wol --secret "<CLUSTER_KEY_FROM_ALTAIR>"
```

Log out/in once so your user picks up membership in the `lanpulse` group (allowing it to read `/etc/lanpulse/secret.key`), or paste the key in **Settings → Pairing & Security**.

## Ports Used

| Port | Scope | Purpose |
|------|-------|---------|
| `47555/udp` | LAN Broadcast | Peer heartbeats, `STATE_CHANGE`, `DISCOVER` probes |
| `47557/tcp` | LAN | HMAC-SHA256 authenticated power commands |
| `9/udp` | Outbound Broadcast | Standard Wake-on-LAN magic packets |
| `127.0.0.1:47556/tcp` | Localhost only | JSON API connecting Qt Tray App & Plasma 6 Widget |

## Running Manually

```bash
python3 main.py              # Open dashboard + tray icon
python3 main.py --minimized  # Start minimized to system tray
python3 main.py --headless   # Run monitor + localhost API only (no Qt GUI)
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
