# LanPulse Native Windows Graphical Installer (Inno Setup) — Design

**Date:** 2027-01-02
**Branch:** `feat/windows-native-client`
**Size:** Small change (builds on existing `lanpulse.exe` native setup subcommands)

## Intent & Why
Replace manual PowerShell copy/paste installation with a familiar double-click Windows graphical Setup wizard (`LanPulse-Setup-<version>-amd64.exe` and `LanPulse-Setup-<version>-arm64.exe`) so users can install, upgrade, and uninstall LanPulse on Windows like any native Windows desktop application.

## Approaches Considered
1. **Inno Setup `.exe` Wizard (Selected):** Pre-installed (`iscc`) on GitHub Actions `windows-latest`, produces compact single-file LZMA2 installers (~2.5 MB), handles automatic UAC elevation, native Windows **Settings → Installed Apps** uninstall registration, custom wizard pages (masked pairing password), and automatic non-elevated tray launch (`runasoriginaluser`).
2. **WiX Toolset `.msi` (Not Selected):** Best suited for enterprise GPO/Intune deployments (explicitly not needed), with heavier custom-action plumbing for masked pairing input and non-elevated post-install UI launch.

## Goals, Non-Goals & Anti-Goals
- **Goals:**
  - Double-click Setup wizard for `windows/amd64` and `windows/arm64` built automatically in GitHub Actions and attached to CI artifacts and GitHub Releases alongside `SHA256SUMS.txt`.
  - Clean in-place upgrades: stop existing `LanPulseAgent` service and running `lanpulse.exe` tray processes before replacing `C:\Program Files\LanPulse\lanpulse.exe`, preserving existing `C:\ProgramData\LanPulse\secret.key` unless a new pairing password is entered.
  - Reuse `lanpulse.exe install`, `lanpulse.exe apply-key`, and `lanpulse.exe uninstall` as the single source of truth for Windows Service registration, Private/Domain firewall rules, PBKDF2 key derivation, and `secret.key` NTFS ACLs.
  - Custom LanPulse `.ico` icon generated deterministically from the existing `ui.RenderTrayIconRGBA` pulse artwork for the Setup `.exe` and Installed Apps entry.
  - Optional wizard checkboxes for Wake-on-LAN, Disable Fast Startup, and Remote Access Services (OpenSSH Server, RDP on Windows Pro/Enterprise, and SMB File Sharing on Private & Domain networks).
  - Clean uninstallation via Windows **Settings → Installed Apps** with an optional prompt to remove or keep `C:\ProgramData\LanPulse` (pairing key and logs).
  - Non-elevated post-install launch of the LanPulse tray companion (`runasoriginaluser`).
- **Non-Goals:**
  - Enterprise MSI / Group Policy / Intune packaging.
  - Authenticode code signing (remains unsigned like `lanpulse.exe`).
- **Anti-Goals:**
  - Passing pairing passwords or secrets on any process command line (argv).
  - Duplicating PBKDF2, firewall, or SCM logic in Pascal Script.
  - Launching the tray app elevated as Administrator.

## Design Summary (Calls Made)
- **Installer Script, Extras Helper & Icon:**
  - `windows/installer/lanpulse.iss` compiled with Inno Setup 6 (`iscc`) in `.github/workflows/windows-client.yml` for both `amd64` and `arm64`, parameterized by `/DMyAppVersion=<version>`, `/DMyArch=<arch>`, and `/DMyBinaryPath=<path>`.
  - `windows/installer/configure-extras.ps1` bundled into `{tmp}` (`Flags: dontcopy` / `deleteafterinstall`) handles the optional WoL, OpenSSH Server, RDP (Pro/Enterprise), and SMB File Sharing setup using locale-independent Windows Firewall groups (`@FirewallAPI.dll,-28502`, `@FirewallAPI.dll,-28752`) and Private/Domain-only scoping; syntax-validated in CI.
  - `windows/cmd/genicon/main.go` generates a multi-resolution Windows `.ico` (`16, 32, 48, 256 px`, PNG-compressed ICO frames) from `ui.RenderTrayIconRGBA(size, false)` during CI build so no binary icon drifts from the app's tray icon.
- **Wizard Flow:**
  1. Welcome & Install Location (default `C:\Program Files\LanPulse`, `ArchitecturesInstallIn64BitMode=x64compatible` / `arm64`).
  2. **Select Additional Tasks:**
     - *Startup & Power:*
       - `Start LanPulse tray automatically on Windows login` (checked by default)
       - `Enable Wake-on-LAN on wired Ethernet adapters` (checked by default; non-fatal no-op on Wi-Fi-only PCs)
       - `Disable Windows Fast Startup (recommended for Wake-on-LAN)` (checked by default; sets `HiberbootEnabled = 0` in `[Registry]`)
     - *Optional Remote Access Services (Private & Domain networks):*
       - `Install and enable Windows OpenSSH Server (SSH & SFTP, port 22)` (unchecked by default)
       - `Enable Windows Remote Desktop (RDP, port 3389)` (unchecked by default; automatically hidden on Windows Home editions via `EditionID` check)
       - `Enable Windows SMB File Sharing (port 445)` (unchecked by default)
  3. **Optional Pairing Password Page:**
     - Two masked password inputs (`Pairing Password` + `Confirm Password`), clearly labeled optional: leave blank to keep an existing key or pair later in LanPulse Settings.
     - Validates match before proceeding.
     - If provided, writes password to a temp file in `{tmp}` (unique name) and invokes `lanpulse.exe apply-key --password-file "<tmp>" --delete-file` so the password never appears in command-line arguments and is deleted immediately after derivation.
  4. **Install Execution:**
     - `PrepareToInstall` stops `LanPulseAgent` (waiting up to 15s for `STOPPED`) and terminates any running `lanpulse.exe` tray process so file replacement succeeds cleanly on upgrades.
     - Copies `lanpulse.exe` to `{app}\lanpulse.exe` (and `lanpulse.ico` for the Installed Apps icon).
     - Runs `{app}\lanpulse.exe install --exe-path "{app}\lanpulse.exe"` (adding `--no-autostart` if the login task was unchecked) and fails the install cleanly if exit code != 0.
     - If any optional extra task (`wol`, `ssh`, `rdp`, `smb`) was checked, runs `{tmp}\configure-extras.ps1` hidden with the matching switches (non-fatal with warning log if an optional OS feature fails, so the core LanPulse client install still succeeds).
     - Registers standard Windows Uninstall entry in **Settings → Installed Apps** (with `UninstallDisplayIcon={app}\lanpulse.ico`).
  5. **Finish Page:**
     - Checked-by-default `"Launch LanPulse Client"` (`Flags: nowait postinstall skipifsilent runasoriginaluser`) starts `{app}\lanpulse.exe --tray` in the desktop user's normal non-elevated session.
- **Uninstall Flow:**
  - Prompts (when not silent) whether to also remove saved pairing key & logs (`C:\ProgramData\LanPulse`).
  - Runs `{app}\lanpulse.exe uninstall` (with `--purge` if confirmed), stopping the tray and service and removing `LanPulseAgent`, firewall rules, `HKLM\...\Run`, and Start Menu shortcut, before Inno Setup deletes `{app}` and the Installed Apps entry.
- **CI, Releases & Self-Updater Compatibility:**
  - Keep raw `lanpulse-windows-amd64.exe` and `lanpulse-windows-arm64.exe` in CI artifacts and GitHub Releases so the in-app self-updater continues to work unchanged.
  - Add `LanPulse-Setup-<version>-amd64.exe` and `LanPulse-Setup-<version>-arm64.exe` to CI artifacts, GitHub Release uploads, and `SHA256SUMS.txt`.
  - Update `README.md` Windows section to lead with the Setup `.exe` installer and list `install.ps1` as an optional CLI alternative.
