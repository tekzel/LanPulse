#!/usr/bin/env bash
set -euo pipefail

# Detect and optionally install/enable remote-access servers on LanPulse client PCs:
#   - SSH / Files (SFTP) via openssh-server (port 22)
#   - Samba (SMB) file sharing via samba/smbd (port 445)
#   - RDP via krdp (KDE Plasma 6), gnome-remote-desktop (GNOME), or xrdp (Mint/X11) (port 3389)

INSTALL_SSH=0
INSTALL_SAMBA=0
INSTALL_RDP=0
RDP_USER_ARG=""
RDP_PASSWORD_ARG=""
SKIP_SERVICES=0
CHECK_ONLY=0
DRY_RUN=0
APT_UPDATED=0
CHANGED=0
ENABLED_SSH=0
ENABLED_SAMBA=0
ENABLED_RDP=0

usage() {
    cat <<EOF
Usage: $0 [OPTIONS]

Detect whether SSH (SFTP/Files), Samba (SMB), and RDP servers are installed and
active on this client PC, and optionally install/enable missing services.

Options:
  --install-ssh            Install/enable openssh-server without prompting
  --install-samba, --install-smb
                           Install/enable Samba (smbd) without prompting
  --install-rdp            Install/enable RDP server without prompting
  --install-all-services   Install/enable SSH, Samba, and RDP without prompting
  --rdp-user <USER>        Username for non-PAM KRDP servers (e.g. Plasma 6.6.x)
  --rdp-password <PW>      Password for non-PAM KRDP servers (e.g. Plasma 6.6.x)
  --skip-services          Skip all checks and prompts and exit 0
  --check-only             Print detected service status without making changes
  --dry-run                Show commands that would run without making changes
  -h, --help               Show this help
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --install-ssh)
            INSTALL_SSH=1
            shift
            ;;
        --install-samba|--install-smb)
            INSTALL_SAMBA=1
            shift
            ;;
        --install-rdp)
            INSTALL_RDP=1
            shift
            ;;
        --install-all-services)
            INSTALL_SSH=1
            INSTALL_SAMBA=1
            INSTALL_RDP=1
            shift
            ;;
        --rdp-user)
            RDP_USER_ARG="${2:-}"
            shift 2
            ;;
        --rdp-user=*)
            RDP_USER_ARG="${1#*=}"
            shift
            ;;
        --rdp-password)
            RDP_PASSWORD_ARG="${2:-}"
            shift 2
            ;;
        --rdp-password=*)
            RDP_PASSWORD_ARG="${1#*=}"
            shift
            ;;
        --skip-services)
            SKIP_SERVICES=1
            shift
            ;;
        --check-only)
            CHECK_ONLY=1
            shift
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

if [ "$SKIP_SERVICES" -eq 1 ]; then
    exit 0
fi

TARGET_USER="${SUDO_USER:-${USER:-$(id -un)}}"
TARGET_HOME="$(getent passwd "$TARGET_USER" 2>/dev/null | cut -d: -f6 || true)"
if [ -z "$TARGET_HOME" ]; then
    TARGET_HOME="${HOME:-/root}"
fi
TARGET_UID="$(id -u "$TARGET_USER" 2>/dev/null || id -u)"

run_root() {
    if [ "$DRY_RUN" -eq 1 ]; then
        echo "  [dry-run] sudo $*"
        return 0
    fi
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    else
        sudo "$@"
    fi
}

run_as_target_user() {
    if [ "$DRY_RUN" -eq 1 ]; then
        echo "  [dry-run] (as $TARGET_USER) $*"
        return 0
    fi
    if [ "$(id -u)" -eq 0 ] && [ "$TARGET_USER" != "root" ]; then
        sudo -u "$TARGET_USER" env \
            HOME="$TARGET_HOME" \
            XDG_RUNTIME_DIR="/run/user/$TARGET_UID" \
            "$@"
    else
        "$@"
    fi
}

ask_yes_no() {
    local prompt="$1"
    local reply=""
    if [ ! -r /dev/tty ]; then
        return 1
    fi
    read -r -p "$prompt [Y/n]: " reply < /dev/tty || return 1
    if [ -z "$reply" ] || [[ "$reply" =~ ^[Yy]$ ]]; then
        return 0
    fi
    return 1
}

install_packages() {
    if [ "$DRY_RUN" -eq 1 ]; then
        echo "  [dry-run] install packages: $*"
        return 0
    fi
    if command -v apt-get >/dev/null 2>&1; then
        if [ "$APT_UPDATED" -eq 0 ]; then
            run_root apt-get update
            APT_UPDATED=1
        fi
        run_root env DEBIAN_FRONTEND=noninteractive apt-get install -y "$@"
    elif command -v dnf >/dev/null 2>&1; then
        run_root dnf install -y "$@"
    elif command -v pacman >/dev/null 2>&1; then
        run_root pacman -S --noconfirm --needed "$@"
    elif command -v zypper >/dev/null 2>&1; then
        run_root zypper --non-interactive install "$@"
    else
        echo "Warning: No supported package manager found. Please install manually: $*" >&2
        return 1
    fi
}

port_is_listening() {
    local port="$1"
    if command -v ss >/dev/null 2>&1; then
        if ss -tlnH "sport = :$port" 2>/dev/null | grep -q .; then
            return 0
        fi
    fi
    python3 - "$port" <<'PYEOF'
import sys
target = int(sys.argv[1])
for path in ("/proc/net/tcp", "/proc/net/tcp6"):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            next(fh, None)
            for line in fh:
                parts = line.split()
                if len(parts) >= 4 and parts[3] == "0A" and ":" in parts[1]:
                    if int(parts[1].rsplit(":", 1)[1], 16) == target:
                        sys.exit(0)
    except OSError:
        continue
sys.exit(1)
PYEOF
}

unit_exists() {
    local unit="$1"
    if ! command -v systemctl >/dev/null 2>&1; then
        return 1
    fi
    systemctl list-unit-files "$unit" --no-legend 2>/dev/null | grep -q "^${unit} "
}

detect_local_subnet() {
    local subnet=""
    if command -v ip >/dev/null 2>&1; then
        subnet="$(ip -o -4 route show scope link 2>/dev/null | awk '!/docker|br-|virbr|veth/ {print $1; exit}' || true)"
    fi
    if [ -n "$subnet" ]; then
        printf '%s' "$subnet"
    else
        printf '192.168.0.0/16'
    fi
}

check_ssh_status() {
    if port_is_listening 22; then
        echo "active"
        return
    fi
    if command -v systemctl >/dev/null 2>&1; then
        if systemctl is-active --quiet ssh 2>/dev/null \
            || systemctl is-active --quiet sshd 2>/dev/null \
            || systemctl is-active --quiet ssh.socket 2>/dev/null; then
            echo "active"
            return
        fi
    fi
    if command -v sshd >/dev/null 2>&1 || [ -x /usr/sbin/sshd ]; then
        echo "installed"
    else
        echo "missing"
    fi
}

check_samba_status() {
    if port_is_listening 445; then
        echo "active"
        return
    fi
    if command -v systemctl >/dev/null 2>&1; then
        if systemctl is-active --quiet smbd 2>/dev/null \
            || systemctl is-active --quiet smb 2>/dev/null; then
            echo "active"
            return
        fi
    fi
    if command -v smbd >/dev/null 2>&1 || [ -x /usr/sbin/smbd ]; then
        echo "installed"
    else
        echo "missing"
    fi
}

detect_rdp_backend() {
    if command -v krdpserver >/dev/null 2>&1; then
        echo "krdp"
        return
    fi
    if command -v plasmashell >/dev/null 2>&1 \
        && plasmashell --version 2>/dev/null | grep -qE 'plasmashell 6\.'; then
        echo "krdp"
        return
    fi
    if echo "${XDG_CURRENT_DESKTOP:-}" | grep -qi "KDE" \
        && command -v kpackagetool6 >/dev/null 2>&1; then
        echo "krdp"
        return
    fi
    if command -v grdctl >/dev/null 2>&1 \
        || command -v gnome-shell >/dev/null 2>&1 \
        || echo "${XDG_CURRENT_DESKTOP:-}" | grep -qi "GNOME"; then
        echo "gnome"
        return
    fi
    echo "xrdp"
}

check_rdp_status() {
    local backend="$1"
    if port_is_listening 3389; then
        echo "active"
        return
    fi
    if command -v systemctl >/dev/null 2>&1; then
        if systemctl is-active --quiet xrdp 2>/dev/null; then
            echo "active"
            return
        fi
        if [ -d "/run/user/$TARGET_UID" ]; then
            if run_as_target_user systemctl --user is-active --quiet app-org.kde.krdpserver.service 2>/dev/null \
                || run_as_target_user systemctl --user is-active --quiet gnome-remote-desktop.service 2>/dev/null; then
                echo "active"
                return
            fi
        fi
    fi
    case "$backend" in
        krdp)
            if command -v krdpserver >/dev/null 2>&1; then echo "installed"; else echo "missing"; fi
            ;;
        gnome)
            if command -v grdctl >/dev/null 2>&1; then echo "installed"; else echo "missing"; fi
            ;;
        *)
            if command -v xrdp >/dev/null 2>&1 || [ -x /usr/sbin/xrdp ]; then echo "installed"; else echo "missing"; fi
            ;;
    esac
}

setup_ssh() {
    local status="$1"
    if [ "$status" = "missing" ]; then
        if command -v pacman >/dev/null 2>&1 && ! command -v apt-get >/dev/null 2>&1; then
            install_packages openssh
        else
            install_packages openssh-server
        fi
    fi
    if command -v systemctl >/dev/null 2>&1; then
        if unit_exists ssh.service; then
            run_root systemctl enable --now ssh.service
        elif unit_exists ssh.socket; then
            run_root systemctl enable --now ssh.socket
        elif unit_exists sshd.service; then
            run_root systemctl enable --now sshd.service
        else
            run_root systemctl enable --now ssh.service 2>/dev/null \
                || run_root systemctl enable --now ssh.socket 2>/dev/null \
                || run_root systemctl enable --now sshd.service
        fi
    fi
    ENABLED_SSH=1
    CHANGED=1
    echo "  ✓ SSH / Files (SFTP) enabled (port 22)."
}

setup_samba() {
    local status="$1"
    if [ "$status" = "missing" ]; then
        install_packages samba
    fi
    if getent group sambashare >/dev/null 2>&1 && [ "$TARGET_USER" != "root" ]; then
        run_root usermod -aG sambashare "$TARGET_USER" || true
    fi
    if command -v systemctl >/dev/null 2>&1; then
        if unit_exists smbd.service; then
            run_root systemctl enable --now smbd.service
        elif unit_exists smb.service; then
            run_root systemctl enable --now smb.service
        else
            run_root systemctl enable --now smbd.service 2>/dev/null \
                || run_root systemctl enable --now smb.service
        fi
        if unit_exists nmbd.service; then
            run_root systemctl enable --now nmbd.service || true
        elif unit_exists nmb.service; then
            run_root systemctl enable --now nmb.service || true
        fi
    fi
    if [ "$DRY_RUN" -eq 0 ] && command -v pdbedit >/dev/null 2>&1 && command -v smbpasswd >/dev/null 2>&1; then
        if ! run_root pdbedit -L 2>/dev/null | grep -q "^${TARGET_USER}:"; then
            if [ -r /dev/tty ]; then
                if ask_yes_no "  Set a Samba password for user '$TARGET_USER' so other PCs can authenticate to shares?"; then
                    run_root smbpasswd -a "$TARGET_USER" < /dev/tty || true
                    run_root smbpasswd -e "$TARGET_USER" || true
                else
                    echo "  Note: Run 'sudo smbpasswd -a $TARGET_USER' later to set a Samba password."
                fi
            else
                echo "  Note: Run 'sudo smbpasswd -a $TARGET_USER' to set a Samba login password."
            fi
        fi
    fi
    ENABLED_SAMBA=1
    CHANGED=1
    echo "  ✓ Samba (SMB) file sharing enabled (port 445)."
}

krdp_supports_pam() {
    if [ -f /usr/share/config.kcfg/krdpserversettings.kcfg ] \
        && grep -q "SystemUserEnabled" /usr/share/config.kcfg/krdpserversettings.kcfg 2>/dev/null; then
        return 0
    fi
    if command -v krdpserver >/dev/null 2>&1 && command -v strings >/dev/null 2>&1; then
        if strings "$(command -v krdpserver)" 2>/dev/null | grep -q "usePAMAuthentication"; then
            return 0
        fi
    fi
    return 1
}

write_krdp_auth_dropin() {
    local rdp_user="$1"
    local rdp_pass="$2"
    local env_file="$TARGET_HOME/.config/krdpserver.env"
    local dropin_dir="$TARGET_HOME/.config/systemd/user/app-org.kde.krdpserver.service.d"
    local dropin_file="$dropin_dir/lanpulse-auth.conf"

    if [ "$DRY_RUN" -eq 1 ]; then
        echo "  [dry-run] write $env_file (0600) and $dropin_file (0600) for user $rdp_user"
        return 0
    fi

    run_as_target_user mkdir -p "$TARGET_HOME/.config" "$dropin_dir"
    KRDP_U="$rdp_user" KRDP_P="$rdp_pass" run_as_target_user python3 - "$env_file" <<'PYEOF'
import os, sys, tempfile
from pathlib import Path

env_path = Path(sys.argv[1])
def _esc(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"').replace("$", "$$")

content = f'KRDP_USER="{_esc(os.environ["KRDP_U"])}"\nKRDP_PASSWORD="{_esc(os.environ["KRDP_P"])}"\n'
fd, tmp = tempfile.mkstemp(prefix=".krdpserver.env.", dir=str(env_path.parent))
try:
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.chmod(tmp, 0o600)
    os.replace(tmp, env_path)
except Exception:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise
PYEOF

    run_as_target_user bash -c "umask 077 && cat > '$dropin_file' <<'DROPEOF'
[Service]
EnvironmentFile=%h/.config/krdpserver.env
ExecStart=
ExecStart=/usr/bin/krdpserver -u \${KRDP_USER} -p \${KRDP_PASSWORD}
DROPEOF"
    run_as_target_user chmod 600 "$dropin_file" "$env_file"
}

setup_rdp_krdp() {
    local status="$1"
    if [ "$status" = "missing" ]; then
        install_packages krdp
    fi

    local cert_dir="$TARGET_HOME/.local/share/krdpserver"
    local cert_file="$cert_dir/krdp.crt"
    local key_file="$cert_dir/krdp.key"
    local cfg_file="$TARGET_HOME/.config/krdpserverrc"
    local dropin_file="$TARGET_HOME/.config/systemd/user/app-org.kde.krdpserver.service.d/lanpulse-auth.conf"
    local pam_ok=0
    if krdp_supports_pam; then
        pam_ok=1
    fi

    if [ "$DRY_RUN" -eq 1 ]; then
        echo "  [dry-run] ensure TLS cert/key in $cert_dir and config in $cfg_file (pam_ok=$pam_ok)"
    else
        run_as_target_user mkdir -p "$cert_dir" "$TARGET_HOME/.config"
        if [ ! -f "$cert_file" ] || [ ! -f "$key_file" ]; then
            if command -v openssl >/dev/null 2>&1; then
                run_as_target_user openssl req -x509 -newkey rsa:2048 \
                    -keyout "$key_file" -out "$cert_file" \
                    -days 3650 -nodes -subj "/CN=$(hostname)" >/dev/null 2>&1
                run_as_target_user chmod 600 "$key_file"
            else
                echo "  Note: openssl not found; krdpserver will generate a temporary cert on start."
            fi
        fi
        if [ ! -f "$cfg_file" ]; then
            if [ "$pam_ok" -eq 1 ]; then
                run_as_target_user bash -c "umask 077 && cat > '$cfg_file' <<'CFGEOF'
[General]
Autostart=true
Certificate=$cert_file
CertificateKey=$key_file
ExclusiveMode=true
Quality=95
SystemUserEnabled=true
CFGEOF"
            else
                run_as_target_user bash -c "umask 077 && cat > '$cfg_file' <<'CFGEOF'
[General]
Autostart=true
Certificate=$cert_file
CertificateKey=$key_file
ExclusiveMode=true
Quality=95
CFGEOF"
            fi
        fi
    fi

    local restarted_for_auth=0
    if [ "$pam_ok" -eq 0 ]; then
        local has_kcm_users=0
        if [ -f "$cfg_file" ] && grep -qE '^Users=.+' "$cfg_file" 2>/dev/null; then
            has_kcm_users=1
        fi
        if [ -n "$RDP_PASSWORD_ARG" ]; then
            local rdp_user="${RDP_USER_ARG:-$TARGET_USER}"
            write_krdp_auth_dropin "$rdp_user" "$RDP_PASSWORD_ARG"
            restarted_for_auth=1
        elif [ "$has_kcm_users" -eq 0 ] && [ ! -f "$dropin_file" ]; then
            local rdp_user="${RDP_USER_ARG:-$TARGET_USER}"
            if [ -r /dev/tty ] && ask_yes_no "  KRDP on this Plasma version requires an explicit RDP login password. Set an RDP password for user '$rdp_user' now?"; then
                local pw1="" pw2=""
                read -rs -p "  Enter KRDP password for '$rdp_user': " pw1 < /dev/tty || true
                echo ""
                read -rs -p "  Confirm KRDP password: " pw2 < /dev/tty || true
                echo ""
                if [ -n "$pw1" ] && [ "$pw1" = "$pw2" ]; then
                    write_krdp_auth_dropin "$rdp_user" "$pw1"
                    restarted_for_auth=1
                else
                    echo "  ⚠ Skipped KRDP password setup (empty or mismatched passwords)."
                fi
            else
                echo "  ⚠ Note: This KRDP version does not support PAM system-user login."
                echo "          Open System Settings -> Remote Desktop to add an RDP user & password"
                echo "          (or run setup-client-services.sh --install-rdp interactively)."
            fi
        fi
    fi

    if command -v systemctl >/dev/null 2>&1; then
        run_as_target_user systemctl --user daemon-reload 2>/dev/null || true
        run_as_target_user systemctl --user enable app-org.kde.krdpserver.service 2>/dev/null || true
        if pgrep -u "$TARGET_USER" -x plasmashell >/dev/null 2>&1; then
            if [ "$restarted_for_auth" -eq 1 ]; then
                run_as_target_user systemctl --user restart app-org.kde.krdpserver.service 2>/dev/null || true
            else
                run_as_target_user systemctl --user start app-org.kde.krdpserver.service 2>/dev/null || true
            fi
        else
            echo "  Note: KRDP is enabled and will start automatically on next Plasma 6 login"
            echo "        (also configurable in System Settings -> Remote Desktop)."
        fi
    fi
    ENABLED_RDP=1
    CHANGED=1
    echo "  ✓ RDP (KDE KRDP) enabled (port 3389)."
}

setup_rdp_gnome() {
    local status="$1"
    if [ "$status" = "missing" ]; then
        install_packages gnome-remote-desktop
    fi
    if command -v grdctl >/dev/null 2>&1; then
        run_as_target_user grdctl rdp enable 2>/dev/null || true
    fi
    if command -v systemctl >/dev/null 2>&1; then
        run_as_target_user systemctl --user enable --now gnome-remote-desktop.service 2>/dev/null || true
    fi
    echo "  Note: If installing over SSH (locked keyring), finish setting RDP credentials in"
    echo "        GNOME Settings -> System -> Remote Desktop."
    ENABLED_RDP=1
    CHANGED=1
    echo "  ✓ RDP (gnome-remote-desktop) enabled (port 3389)."
}

setup_rdp_xrdp() {
    local status="$1"
    if [ "$status" = "missing" ]; then
        local pkgs=(xrdp)
        if command -v apt-cache >/dev/null 2>&1 && apt-cache show xorgxrdp >/dev/null 2>&1; then
            pkgs+=(xorgxrdp)
        fi
        install_packages "${pkgs[@]}"
    fi
    if getent group ssl-cert >/dev/null 2>&1; then
        run_root usermod -aG ssl-cert xrdp || true
    fi
    if command -v systemctl >/dev/null 2>&1; then
        run_root systemctl enable --now xrdp
    fi
    echo "  Note: On X11 desktops (e.g. Linux Mint Cinnamon), log out of any local session"
    echo "        for the same user before connecting via RDP if you see a blank screen."
    ENABLED_RDP=1
    CHANGED=1
    echo "  ✓ RDP (xrdp) enabled (port 3389)."
}

print_firewall_hints() {
    local subnet
    subnet="$(detect_local_subnet)"
    if command -v ufw >/dev/null 2>&1 && run_root ufw status 2>/dev/null | grep -qi "Status: active"; then
        echo ""
        echo "UFW firewall is active! Allow newly enabled services on $subnet with:"
        [ "$ENABLED_SSH" -eq 1 ] && echo "  sudo ufw allow from $subnet to any port 22 proto tcp"
        [ "$ENABLED_SAMBA" -eq 1 ] && echo "  sudo ufw allow from $subnet to any app Samba"
        [ "$ENABLED_RDP" -eq 1 ] && echo "  sudo ufw allow from $subnet to any port 3389 proto tcp"
    fi
    if command -v firewall-cmd >/dev/null 2>&1 && run_root firewall-cmd --state >/dev/null 2>&1; then
        local svcs=()
        [ "$ENABLED_SSH" -eq 1 ] && svcs+=(--add-service=ssh)
        [ "$ENABLED_SAMBA" -eq 1 ] && svcs+=(--add-service=samba)
        [ "$ENABLED_RDP" -eq 1 ] && svcs+=(--add-service=rdp)
        if [ "${#svcs[@]}" -gt 0 ]; then
            echo ""
            echo "firewalld is active! Allow newly enabled services with:"
            echo "  sudo firewall-cmd --permanent ${svcs[*]} && sudo firewall-cmd --reload"
        fi
    fi
}

echo ""
echo "Checking client remote-access services..."

SSH_STATUS="$(check_ssh_status)"
SAMBA_STATUS="$(check_samba_status)"
RDP_BACKEND="$(detect_rdp_backend)"
RDP_STATUS="$(check_rdp_status "$RDP_BACKEND")"

echo "  SSH / Files (SFTP, port 22): $SSH_STATUS"
echo "  Samba (SMB, port 445):       $SAMBA_STATUS"
echo "  RDP ($RDP_BACKEND, port 3389): $RDP_STATUS"

if [ "$CHECK_ONLY" -eq 1 ]; then
    exit 0
fi

# SSH / Files (SFTP)
if [ "$SSH_STATUS" = "active" ]; then
    echo "  ✓ SSH / Files (SFTP): already active (port 22)"
elif [ "$INSTALL_SSH" -eq 1 ]; then
    setup_ssh "$SSH_STATUS"
elif [ "$SSH_STATUS" = "installed" ]; then
    if ask_yes_no "  SSH server is installed but inactive. Enable and start SSH / Files (SFTP)?"; then
        setup_ssh "$SSH_STATUS"
    fi
else
    if ask_yes_no "  SSH server is not installed. Install and enable openssh-server (for SSH & Files)?"; then
        setup_ssh "$SSH_STATUS"
    fi
fi

# Samba (SMB)
if [ "$SAMBA_STATUS" = "active" ]; then
    echo "  ✓ Samba (SMB): already active (port 445)"
elif [ "$INSTALL_SAMBA" -eq 1 ]; then
    setup_samba "$SAMBA_STATUS"
elif [ "$SAMBA_STATUS" = "installed" ]; then
    if ask_yes_no "  Samba is installed but inactive. Enable and start Samba (SMB file sharing)?"; then
        setup_samba "$SAMBA_STATUS"
    fi
else
    if ask_yes_no "  Samba is not installed. Install and enable Samba (SMB file sharing)?"; then
        setup_samba "$SAMBA_STATUS"
    fi
fi

# RDP
if [ "$RDP_STATUS" = "active" ]; then
    if [ "$RDP_BACKEND" = "krdp" ] && [ "$INSTALL_RDP" -eq 1 ] && ! krdp_supports_pam; then
        _kcfg="$TARGET_HOME/.config/krdpserverrc"
        _kdrop="$TARGET_HOME/.config/systemd/user/app-org.kde.krdpserver.service.d/lanpulse-auth.conf"
        if { [ -n "$RDP_PASSWORD_ARG" ]; } || {
            [ ! -f "$_kdrop" ] && ! { [ -f "$_kcfg" ] && grep -qE '^Users=.+' "$_kcfg" 2>/dev/null; }
        }; then
            echo "  ⚠ KRDP is active but lacks PAM auth and has no configured RDP user."
            setup_rdp_krdp "installed"
        else
            echo "  ✓ RDP: already active (port 3389)"
        fi
    else
        echo "  ✓ RDP: already active (port 3389)"
    fi
elif [ "$INSTALL_RDP" -eq 1 ] || (
    [ "$RDP_STATUS" = "installed" ] && ask_yes_no "  RDP ($RDP_BACKEND) is installed but inactive. Enable and start RDP?"
) || (
    [ "$RDP_STATUS" = "missing" ] && ask_yes_no "  RDP server is not installed. Install and enable $RDP_BACKEND for Remote Desktop?"
); then
    case "$RDP_BACKEND" in
        krdp)  setup_rdp_krdp "$RDP_STATUS" ;;
        gnome) setup_rdp_gnome "$RDP_STATUS" ;;
        *)     setup_rdp_xrdp "$RDP_STATUS" ;;
    esac
fi

if [ "$CHANGED" -eq 1 ]; then
    if [ "$DRY_RUN" -eq 0 ]; then
        print_firewall_hints
        if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet lanpulse-agent.service 2>/dev/null; then
            echo "  Refreshing lanpulse-agent.service so new services are advertised immediately..."
            run_root systemctl restart lanpulse-agent.service || true
        fi
    else
        echo "  [dry-run] complete — no changes were made."
    fi
fi
