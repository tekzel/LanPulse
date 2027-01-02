# LanPulse Windows Inno Setup Installer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (Native execution selected by user).

**Goal:** Build double-click Inno Setup `.exe` installers (`amd64` and `arm64`) for the LanPulse Windows Client with optional Pairing Password, Wake-on-LAN / Fast Startup, and SSH/RDP/SMB setup, compiled automatically in GitHub Actions.

**Architecture:** Delegate all core installation, service management, firewall rules, and PBKDF2 secret handling to the existing `lanpulse.exe` CLI subcommands (`install`, `apply-key`, `uninstall`). Bundle a small `configure-extras.ps1` helper for optional WoL/SSH/RDP/SMB tasks and generate `lanpulse.ico` deterministically from `ui.RenderTrayIconRGBA`.

**Tech Stack:** Go 1.24, Inno Setup 6 (`iscc` on GitHub Actions `windows-latest`), PowerShell, GitHub Actions.

**Spec:** `docs/superpowers/specs/2027-01-02-windows-inno-installer-design.md`

## Global Constraints
- Pairing passwords must never be passed on process command lines (argv); use temporary file + `--delete-file`.
- Keep raw `lanpulse-windows-{amd64,arm64}.exe` + `SHA256SUMS.txt` in CI artifacts and Releases for in-app self-updater compatibility.
- Keep firewall rules strictly scoped to `Private,Domain` profiles and locale-independent Windows Firewall groups (`@FirewallAPI.dll,-28502`, `@FirewallAPI.dll,-28752`).
- Launch the post-install tray unelevated (`runasoriginaluser`) and stop `LanPulseAgent` + running `lanpulse.exe` before upgrading files.
- Never modify Linux LanPulse runtime files.

## Review Focus
- Upgrading over a running `LanPulseAgent` + tray without file-in-use errors.
- Leaving Pairing Password blank on upgrade preserves existing `C:\ProgramData\LanPulse\secret.key`.
- Entering mismatched passwords on the Pairing page blocks advancing with a clear message.
- Windows Home editions hide/skip native RDP gracefully without failing installation.
- Uninstalling prompts whether to keep or purge `C:\ProgramData\LanPulse` and removes service, firewall rules, and autostart cleanly.

---

### Task 1: Deterministic `.ico` Generator (`windows/cmd/genicon`)
**Files:**
- Create: `windows/cmd/genicon/main.go`
- Create: `windows/cmd/genicon/main_test.go`

- [ ] Write unit test verifying `EncodeICO` produces a valid 4-frame ICO header (16, 32, 48 DIB + 256 PNG) with valid offsets and non-zero pixel data.
- [ ] Implement `EncodeICO(sizes []int) ([]byte, error)` and CLI `-out <path>` using `ui.RenderTrayIconRGBA`.
- [ ] Run `go test ./cmd/genicon -v`.

### Task 2: Inno Setup Script & Extras Helper (`windows/installer/`)
**Files:**
- Create: `windows/installer/lanpulse.iss`
- Create: `windows/installer/configure-extras.ps1`

- [ ] Implement `windows/installer/configure-extras.ps1` supporting `-EnableWoL`, `-InstallSSH`, `-EnableRDP`, `-EnableSMB` using Private/Domain scoping and locale-independent firewall groups.
- [ ] Implement `windows/installer/lanpulse.iss` with UAC elevation, `PrepareToInstall` service/tray stop, Startup/Power + Remote Access tasks (hiding RDP on Windows Home), optional masked Pairing Password page using `{tmp}` file + `--delete-file`, `lanpulse.exe install`, optional `configure-extras.ps1` run, `runasoriginaluser` tray launch, and uninstall prompt (`--purge` option).

### Task 3: CI Workflow, Release Assets & README
**Files:**
- Modify: `.github/workflows/windows-client.yml`
- Modify: `README.md`

- [ ] Validate `windows/installer/configure-extras.ps1` syntax in `windows-test-and-build`.
- [ ] Generate `windows/dist/lanpulse.ico`, compile `LanPulse-Setup-<version>-amd64.exe` and `LanPulse-Setup-<version>-arm64.exe` via `iscc`, include them in `SHA256SUMS.txt`, upload artifacts, and attach to GitHub Releases.
- [ ] Update `README.md` Windows section to recommend the Setup `.exe` installer while documenting `install.ps1` as an optional CLI method.
- [ ] Run local Go tests + interop tests + cross-compile, push, and confirm `windows-latest` CI compiles both Setup `.exe` installers cleanly.
