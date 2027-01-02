#Requires -Version 5.1
<#
.SYNOPSIS
    Optional Windows feature setup helper invoked by the LanPulse Inno Setup installer.

.DESCRIPTION
    Configures selected optional Wake-on-LAN and remote-access services (OpenSSH Server,
    Windows Remote Desktop on Pro/Enterprise, and SMB File Sharing on Private & Domain
    networks). Logs all actions and non-fatal warnings to C:\ProgramData\LanPulse\installer-extras.log.
#>
[CmdletBinding()]
param(
    [switch]$EnableWoL,
    [switch]$InstallSSH,
    [switch]$EnableRDP,
    [switch]$EnableSMB
)

$ErrorActionPreference = "Continue"

$LogDir = Join-Path $env:ProgramData "LanPulse"
$LogFile = Join-Path $LogDir "installer-extras.log"
New-Item -ItemType Directory -Path $LogDir -Force -ErrorAction SilentlyContinue | Out-Null

function Write-ExtraLog {
    param([string]$Message)
    $stamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    Add-Content -Path $LogFile -Value "[$stamp] $Message" -ErrorAction SilentlyContinue
}

Write-ExtraLog "Starting optional Windows setup (WoL=$EnableWoL, SSH=$InstallSSH, RDP=$EnableRDP, SMB=$EnableSMB)"

if ($EnableWoL) {
    Write-ExtraLog "Configuring Wake-on-LAN on active wired Ethernet adapters..."
    $adapters = Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object {
        $_.Status -eq "Up" -and $_.MediaType -match "802\.3" -and $_.InterfaceDescription -notmatch "Wi-Fi|Wireless|Bluetooth|Virtual|Hyper-V|WSL|Tailscale|WireGuard"
    }
    if (-not $adapters) {
        Write-ExtraLog "No active wired Ethernet adapter found; skipping NIC WoL setup."
    } else {
        foreach ($nic in $adapters) {
            Write-ExtraLog "Enabling Wake on Magic Packet on '$($nic.Name)' ($($nic.InterfaceDescription))"
            try {
                Enable-NetAdapterPowerManagement -Name $nic.Name -WakeOnMagicPacket -ErrorAction SilentlyContinue | Out-Null
                Set-NetAdapterPowerManagement -Name $nic.Name -WakeOnMagicPacket Enabled -ErrorAction SilentlyContinue | Out-Null
            } catch {
                Write-ExtraLog "WARN: NetAdapterPowerManagement on '$($nic.Name)': $_"
            }
            foreach ($prop in @("*WakeOnMagicPacket", "WakeOnMagicPacket")) {
                try {
                    $adv = Get-NetAdapterAdvancedProperty -Name $nic.Name -RegistryKeyword $prop -ErrorAction SilentlyContinue
                    if ($adv) {
                        Set-NetAdapterAdvancedProperty -Name $nic.Name -RegistryKeyword $prop -RegistryValue 1 -ErrorAction SilentlyContinue | Out-Null
                    }
                } catch {
                    Write-ExtraLog "WARN: AdvancedProperty $prop on '$($nic.Name)': $_"
                }
            }
        }
    }
}

if ($InstallSSH) {
    Write-ExtraLog "Checking/installing Windows OpenSSH Server (port 22)..."
    try {
        $sshd = Get-Service -Name "sshd" -ErrorAction SilentlyContinue
        if (-not $sshd) {
            Add-WindowsCapability -Online -Name "OpenSSH.Server~~~~0.0.1.0" -ErrorAction Stop | Out-Null
        }
        Set-Service -Name "sshd" -StartupType Automatic -ErrorAction Stop
        Start-Service -Name "sshd" -ErrorAction Stop
        $sshRule = Get-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -ErrorAction SilentlyContinue
        if ($sshRule) {
            $sshRule | Set-NetFirewallRule -Profile Private,Domain -Enabled True -ErrorAction SilentlyContinue | Out-Null
        } else {
            New-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -DisplayName "OpenSSH SSH Server (sshd)" `
                -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 `
                -Profile Private,Domain -ErrorAction SilentlyContinue | Out-Null
        }
        Write-ExtraLog "OpenSSH Server enabled on Private & Domain networks."
    } catch {
        Write-ExtraLog "WARN: Could not enable OpenSSH Server: $_"
    }
}

if ($EnableRDP) {
    $edition = (Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion" -Name "EditionID" -ErrorAction SilentlyContinue).EditionID
    if ($edition -match "^Core") {
        Write-ExtraLog "INFO: Windows Home edition ($edition) does not include native RDP Server; skipping RDP."
    } else {
        Write-ExtraLog "Enabling Windows Remote Desktop (RDP, port 3389) on Private & Domain networks..."
        try {
            $tsKey = "HKLM:\System\CurrentControlSet\Control\Terminal Server"
            Set-ItemProperty -Path $tsKey -Name "fDenyTSConnections" -Value 0 -Type DWord -ErrorAction Stop
            $rdpRules = Get-NetFirewallRule -Group "@FirewallAPI.dll,-28752" -ErrorAction SilentlyContinue
            if (-not $rdpRules) {
                $rdpRules = Get-NetFirewallRule -Name "RemoteDesktop-UserMode-In-TCP" -ErrorAction SilentlyContinue
            }
            if ($rdpRules) {
                $rdpRules | Set-NetFirewallRule -Profile Private,Domain -Enabled True -ErrorAction SilentlyContinue | Out-Null
            }
            Start-Service -Name "TermService" -ErrorAction SilentlyContinue
            Write-ExtraLog "Remote Desktop enabled on Private & Domain networks."
        } catch {
            Write-ExtraLog "WARN: Could not enable Remote Desktop: $_"
        }
    }
}

if ($EnableSMB) {
    Write-ExtraLog "Enabling Windows SMB File Sharing firewall rules (port 445) on Private & Domain networks..."
    try {
        $lanman = Get-Service -Name "LanmanServer" -ErrorAction SilentlyContinue
        if ($lanman) {
            Set-Service -Name "LanmanServer" -StartupType Automatic -ErrorAction SilentlyContinue
            if ($lanman.Status -ne "Running") {
                Start-Service -Name "LanmanServer" -ErrorAction SilentlyContinue
            }
        }
        $smbRules = Get-NetFirewallRule -Name "FPS-SMB-In-TCP" -ErrorAction SilentlyContinue
        if (-not $smbRules) {
            $smbRules = Get-NetFirewallRule -Group "@FirewallAPI.dll,-28502" -ErrorAction SilentlyContinue |
                Where-Object { $_.Direction -eq "Inbound" }
        }
        if ($smbRules) {
            $smbRules | Set-NetFirewallRule -Profile Private,Domain -Enabled True -ErrorAction SilentlyContinue | Out-Null
        }
        Write-ExtraLog "SMB File Sharing firewall rules enabled on Private & Domain networks."
    } catch {
        Write-ExtraLog "WARN: Could not enable SMB File Sharing rules: $_"
    }
}

Write-ExtraLog "Optional Windows setup finished."
exit 0
