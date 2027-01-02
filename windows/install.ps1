<#
.SYNOPSIS
    LanPulse Native Windows Client Installer & Host Setup Wizard.

.DESCRIPTION
    Installs or uninstalls the native LanPulse Windows Client (lanpulse.exe):
      - Downloads the matching amd64/arm64 binary from GitHub Releases and verifies SHA-256
      - Installs the LanPulseAgent Windows Service (boot-time / lock-screen ready)
      - Configures Private & Domain Windows Firewall rules (UDP 47555, TCP 47557, ICMPv4-In)
      - Registers machine-wide tray autostart (with per-user opt-out in Settings)
      - Derives or writes C:\ProgramData\LanPulse\secret.key with locked NTFS ACLs
      - Optionally configures Wake-on-LAN (+ warns/offers to disable Windows Fast Startup)
      - Optionally enables OpenSSH Server (22), Remote Desktop (3389, Pro/Enterprise), and SMB (445)

.EXAMPLE
    irm https://raw.githubusercontent.com/tekzel/LanPulse/main/windows/install.ps1 | iex

.EXAMPLE
    & ([scriptblock]::Create((irm https://raw.githubusercontent.com/tekzel/LanPulse/main/windows/install.ps1))) -Password "my-lan-pass" -EnableWoL -DisableFastStartup -InstallSSH
#>
[CmdletBinding()]
param(
    [string]$Password = "",
    [string]$Secret = "",
    [switch]$Autostart,
    [switch]$NoAutostart,
    [switch]$EnableWoL,
    [switch]$DisableFastStartup,
    [switch]$InstallSSH,
    [switch]$EnableRDP,
    [switch]$EnableSMB,
    [switch]$InstallAllServices,
    [switch]$SkipServices,
    [string]$BinaryPath = "",
    [string]$PasswordFile = "",
    [string]$SecretFile = "",
    [switch]$Uninstall,
    [switch]$Purge
)

$ErrorActionPreference = "Stop"

# Ensure TLS 1.2 is enabled on Windows 10 1809 / PowerShell 5.1 defaults for GitHub API/Downloads
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch { }

$RepoOwner    = "tekzel"
$RepoName     = "LanPulse"
$ReleaseAPI   = "https://api.github.com/repos/$RepoOwner/$RepoName/releases/latest"
$ScriptRawURL = "https://raw.githubusercontent.com/$RepoOwner/$RepoName/main/windows/install.ps1"
$InstallDir   = Join-Path $env:ProgramFiles "LanPulse"
$InstallExe   = Join-Path $InstallDir "lanpulse.exe"
$SecretPath   = Join-Path $env:ProgramData "LanPulse\secret.key"

function Test-IsAdmin {
    $identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Write-OwnerTempSecret {
    param([string]$Value)
    $tmp = Join-Path $env:TEMP ("lanpulse-sec-" + [Guid]::NewGuid().ToString("N") + ".tmp")
    [System.IO.File]::WriteAllText($tmp, $Value, [System.Text.UTF8Encoding]::new($false))
    try {
        $acl = Get-Acl $tmp
        $acl.SetAccessRuleProtection($true, $false)
        $acl.Access | ForEach-Object { $acl.RemoveAccessRule($_) | Out-Null }
        $meSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
        $adminsSid = New-Object System.Security.Principal.SecurityIdentifier("S-1-5-32-544")
        $systemSid = New-Object System.Security.Principal.SecurityIdentifier("S-1-5-18")
        $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($meSid, "FullControl", "Allow")))
        $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($adminsSid, "FullControl", "Allow")))
        $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($systemSid, "FullControl", "Allow")))
        Set-Acl -Path $tmp -AclObject $acl
    } catch { }
    return $tmp
}

function Invoke-SelfElevate {
    Write-Host "Administrator privileges are required. Requesting UAC elevation..." -ForegroundColor Cyan
    $scriptPath = $PSCommandPath
    $tempFiles = @()
    if ([string]::IsNullOrWhiteSpace($scriptPath) -or -not (Test-Path $scriptPath)) {
        $tempScript = Join-Path $env:TEMP ("lanpulse-install-" + [Guid]::NewGuid().ToString("N") + ".ps1")
        $selfDef = $MyInvocation.MyCommand.Definition
        if (-not [string]::IsNullOrWhiteSpace($selfDef) -and $selfDef -match "LanPulse Native Windows Client") {
            [System.IO.File]::WriteAllText($tempScript, $selfDef, [System.Text.UTF8Encoding]::new($false))
        } else {
            Invoke-WebRequest -UseBasicParsing -Uri $ScriptRawURL -OutFile $tempScript
        }
        $scriptPath = $tempScript
        $tempFiles += $tempScript
    }

    $argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$scriptPath`"")
    if ($Password) {
        $pf = Write-OwnerTempSecret -Value $Password
        $tempFiles += $pf
        $argList += @("-PasswordFile", "`"$pf`"")
    } elseif ($PasswordFile) {
        $argList += @("-PasswordFile", "`"$PasswordFile`"")
    }
    if ($Secret) {
        $sf = Write-OwnerTempSecret -Value $Secret
        $tempFiles += $sf
        $argList += @("-SecretFile", "`"$sf`"")
    } elseif ($SecretFile) {
        $argList += @("-SecretFile", "`"$SecretFile`"")
    }
    if ($Autostart)           { $argList += "-Autostart" }
    if ($NoAutostart)         { $argList += "-NoAutostart" }
    if ($EnableWoL)           { $argList += "-EnableWoL" }
    if ($DisableFastStartup)  { $argList += "-DisableFastStartup" }
    if ($InstallSSH)          { $argList += "-InstallSSH" }
    if ($EnableRDP)           { $argList += "-EnableRDP" }
    if ($EnableSMB)           { $argList += "-EnableSMB" }
    if ($InstallAllServices)  { $argList += "-InstallAllServices" }
    if ($SkipServices)        { $argList += "-SkipServices" }
    if ($BinaryPath)          { $argList += @("-BinaryPath", "`"$BinaryPath`"") }
    if ($Uninstall)           { $argList += "-Uninstall" }
    if ($Purge)               { $argList += "-Purge" }

    try {
        $proc = Start-Process -FilePath "powershell.exe" -ArgumentList $argList -Verb RunAs -PassThru -Wait
        $code = $proc.ExitCode
    } finally {
        foreach ($tf in $tempFiles) {
            if ($tf -and (Test-Path $tf)) {
                Remove-Item -Force -ErrorAction SilentlyContinue $tf
            }
        }
    }
    exit $code
}

function Prompt-YesNo {
    param(
        [string]$Question,
        [bool]$DefaultYes = $true
    )
    $hint = if ($DefaultYes) { "[Y/n]" } else { "[y/N]" }
    $ans = Read-Host "$Question $hint"
    if ([string]::IsNullOrWhiteSpace($ans)) { return $DefaultYes }
    return ($ans.Trim().ToLower() -in @("y", "yes"))
}

function Get-TargetArch {
    try {
        $arch = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString().ToLower()
        if ($arch -eq "arm64") { return "arm64" }
    } catch { }
    if ($env:PROCESSOR_ARCHITECTURE -match "ARM64") { return "arm64" }
    return "amd64"
}

function Download-VerifiedBinary {
    param(
        [string]$Arch,
        [string]$DestPath
    )
    $assetName = "lanpulse-windows-$Arch.exe"
    Write-Host "Fetching latest LanPulse Windows release metadata ($assetName)..." -ForegroundColor Cyan

    $headers = @{
        "User-Agent" = "LanPulse-Windows-Installer"
        "Accept"     = "application/vnd.github+json"
    }
    $release = Invoke-RestMethod -Uri $ReleaseAPI -Headers $headers
    $binAsset = $release.assets | Where-Object { $_.name -eq $assetName } | Select-Object -First 1
    $sumAsset = $release.assets | Where-Object { $_.name -eq "SHA256SUMS.txt" } | Select-Object -First 1

    if (-not $binAsset -or -not $sumAsset) {
        throw "Latest GitHub Release ($($release.tag_name)) does not include $assetName and SHA256SUMS.txt. Pass -BinaryPath <local.exe> to install a local build."
    }

    $tmpDir = Join-Path $env:TEMP ("lanpulse-dl-" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $tmpDir -Force | Out-Null
    try {
        $tmpBin = Join-Path $tmpDir $assetName
        $tmpSum = Join-Path $tmpDir "SHA256SUMS.txt"

        Write-Host "Downloading $($release.tag_name) ($assetName)..." -ForegroundColor Cyan
        Invoke-WebRequest -UseBasicParsing -Uri $binAsset.browser_download_url -OutFile $tmpBin
        Invoke-WebRequest -UseBasicParsing -Uri $sumAsset.browser_download_url -OutFile $tmpSum

        $expectedHash = ""
        foreach ($line in (Get-Content -Path $tmpSum)) {
            $trimmed = $line.Trim()
            if (-not $trimmed -or $trimmed.StartsWith("#")) { continue }
            $parts = $trimmed -split '\s+'
            if ($parts.Length -ge 2) {
                $fname = Split-Path -Leaf ($parts[1].TrimStart('*'))
                if ($fname -eq $assetName) {
                    $expectedHash = $parts[0].ToLower()
                    break
                }
            }
        }
        if (-not $expectedHash) {
            throw "SHA256SUMS.txt did not contain a checksum for $assetName"
        }

        $actualHash = (Get-FileHash -Path $tmpBin -Algorithm SHA256).Hash.ToLower()
        if ($actualHash -ne $expectedHash) {
            throw "SHA-256 verification failed! Expected $expectedHash, got $actualHash"
        }
        Write-Host "SHA-256 verified ($($actualHash.Substring(0, 12))...)." -ForegroundColor Green

        New-Item -ItemType Directory -Path (Split-Path -Parent $DestPath) -Force | Out-Null
        Copy-Item -Path $tmpBin -Destination $DestPath -Force
    } finally {
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $tmpDir
    }
}

function Invoke-LanPulseCLI {
    param([string[]]$ArgsList)
    # lanpulse.exe uses the Windows GUI subsystem (-H=windowsgui), so PowerShell's '&' operator
    # returns immediately without waiting or capturing its real exit code. Start-Process -Wait waits properly.
    $outTmp = Join-Path $env:TEMP ("lanpulse-out-" + [Guid]::NewGuid().ToString("N") + ".txt")
    $errTmp = Join-Path $env:TEMP ("lanpulse-err-" + [Guid]::NewGuid().ToString("N") + ".txt")
    $quoted = ($ArgsList | ForEach-Object {
        if ($_ -match '\s|"') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
    }) -join ' '
    try {
        $proc = Start-Process -FilePath $InstallExe -ArgumentList $quoted -Wait -PassThru `
            -RedirectStandardOutput $outTmp -RedirectStandardError $errTmp -WindowStyle Hidden
        if (Test-Path $outTmp) {
            $outText = (Get-Content -Path $outTmp -Raw -ErrorAction SilentlyContinue)
            if (-not [string]::IsNullOrWhiteSpace($outText)) { Write-Host $outText.TrimEnd() }
        }
        $errText = ""
        if (Test-Path $errTmp) {
            $errText = (Get-Content -Path $errTmp -Raw -ErrorAction SilentlyContinue)
            if (-not [string]::IsNullOrWhiteSpace($errText)) { Write-Host $errText.TrimEnd() -ForegroundColor Yellow }
        }
        if ($proc.ExitCode -ne 0) {
            $detail = if (-not [string]::IsNullOrWhiteSpace($errText)) { ": $($errText.Trim())" } else { "" }
            throw "lanpulse.exe $($ArgsList[0]) failed with exit code $($proc.ExitCode)$detail"
        }
    } finally {
        Remove-Item -Force -ErrorAction SilentlyContinue $outTmp, $errTmp
    }
}

function Invoke-ApplyKey {
    param([string[]]$ArgsList)
    Invoke-LanPulseCLI (@("apply-key") + $ArgsList)
}

function Enable-EthernetWoL {
    Write-Host "`nConfiguring Wake-on-LAN on wired Ethernet adapters..." -ForegroundColor Cyan
    $adapters = Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object {
        $_.Status -eq "Up" -and $_.MediaType -match "802\.3" -and $_.InterfaceDescription -notmatch "Wi-Fi|Wireless|Bluetooth|Virtual|Hyper-V|WSL|Tailscale|WireGuard"
    }
    if (-not $adapters) {
        Write-Host "  No active wired Ethernet adapter found. Skipping NIC WoL configuration." -ForegroundColor Yellow
        return
    }
    foreach ($nic in $adapters) {
        Write-Host "  Enabling Wake on Magic Packet on '$($nic.Name)' ($($nic.InterfaceDescription))..."
        try {
            Enable-NetAdapterPowerManagement -Name $nic.Name -WakeOnMagicPacket -ErrorAction SilentlyContinue | Out-Null
            Set-NetAdapterPowerManagement -Name $nic.Name -WakeOnMagicPacket Enabled -ErrorAction SilentlyContinue | Out-Null
        } catch { }
        foreach ($prop in @("*WakeOnMagicPacket", "WakeOnMagicPacket")) {
            try {
                $adv = Get-NetAdapterAdvancedProperty -Name $nic.Name -RegistryKeyword $prop -ErrorAction SilentlyContinue
                if ($adv) {
                    Set-NetAdapterAdvancedProperty -Name $nic.Name -RegistryKeyword $prop -RegistryValue 1 -ErrorAction SilentlyContinue | Out-Null
                }
            } catch { }
        }
    }
}

function Configure-FastStartup {
    param([bool]$Interactive)
    $powerKey = "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power"
    $hiberboot = 0
    try {
        $hiberboot = (Get-ItemProperty -Path $powerKey -Name "HiberbootEnabled" -ErrorAction SilentlyContinue).HiberbootEnabled
    } catch { }

    if ($hiberboot -eq 1) {
        Write-Host ""
        Write-Host "  WARNING: Windows Fast Startup is currently ENABLED (HiberbootEnabled = 1)." -ForegroundColor Yellow
        Write-Host "  Fast Startup uses hybrid hibernation on Shutdown, which prevents Wake-on-LAN on many PCs." -ForegroundColor Yellow
        $doDisable = $DisableFastStartup.IsPresent
        if (-not $doDisable -and $Interactive) {
            $doDisable = Prompt-YesNo "  Disable Windows Fast Startup so Wake-on-LAN works reliably after Shutdown?" $true
        }
        if ($doDisable) {
            Set-ItemProperty -Path $powerKey -Name "HiberbootEnabled" -Value 0 -Type DWord
            Write-Host "  Windows Fast Startup disabled (HiberbootEnabled = 0)." -ForegroundColor Green
        }
    } else {
        Write-Host "  Windows Fast Startup is already disabled." -ForegroundColor Green
    }
}

function Setup-RemoteServices {
    param([bool]$Interactive)
    Write-Host "`nChecking remote-access services (SSH, RDP, SMB)..." -ForegroundColor Cyan

    # 1. OpenSSH Server (port 22)
    $sshd = Get-Service -Name "sshd" -ErrorAction SilentlyContinue
    if ($sshd -and $sshd.Status -eq "Running") {
        Write-Host "  [OK] OpenSSH Server (port 22) is already running." -ForegroundColor Green
    } else {
        $wantSSH = $InstallSSH.IsPresent -or $InstallAllServices.IsPresent
        if (-not $wantSSH -and $Interactive) {
            $wantSSH = Prompt-YesNo "  Install and enable Windows OpenSSH Server (SSH & SFTP on port 22)?" $false
        }
        if ($wantSSH) {
            Write-Host "  Installing/enabling OpenSSH Server..."
            try {
                Add-WindowsCapability -Online -Name "OpenSSH.Server~~~~0.0.1.0" -ErrorAction Stop | Out-Null
                Set-Service -Name "sshd" -StartupType Automatic
                Start-Service -Name "sshd"
                New-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -DisplayName "OpenSSH SSH Server (sshd)" `
                    -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 `
                    -Profile Private,Domain -ErrorAction SilentlyContinue | Out-Null
                Write-Host "  [OK] OpenSSH Server enabled." -ForegroundColor Green
            } catch {
                Write-Host "  [WARN] Could not install OpenSSH Server: $_" -ForegroundColor Yellow
            }
        }
    }

    # 2. Remote Desktop (RDP, port 3389) — gracefully handle Windows Home editions & localized Windows
    $edition = (Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion" -Name "EditionID" -ErrorAction SilentlyContinue).EditionID
    if ($edition -match "^Core") {
        Write-Host "  [INFO] Windows Home edition ($edition) detected — native Windows RDP Server requires Pro/Enterprise (skipping RDP)." -ForegroundColor DarkYellow
    } else {
        $tsKey = "HKLM:\System\CurrentControlSet\Control\Terminal Server"
        $deny = (Get-ItemProperty -Path $tsKey -Name "fDenyTSConnections" -ErrorAction SilentlyContinue).fDenyTSConnections
        if ($deny -eq 0) {
            Write-Host "  [OK] Remote Desktop (RDP, port 3389) is already enabled." -ForegroundColor Green
        } else {
            $wantRDP = $EnableRDP.IsPresent -or $InstallAllServices.IsPresent
            if (-not $wantRDP -and $Interactive) {
                $wantRDP = Prompt-YesNo "  Enable Windows Remote Desktop (RDP on port 3389, Private/Domain networks)?" $false
            }
            if ($wantRDP) {
                Set-ItemProperty -Path $tsKey -Name "fDenyTSConnections" -Value 0 -Type DWord
                $rdpRules = Get-NetFirewallRule -Group "@FirewallAPI.dll,-28752" -ErrorAction SilentlyContinue
                if (-not $rdpRules) {
                    $rdpRules = Get-NetFirewallRule -Name "RemoteDesktop-UserMode-In-TCP" -ErrorAction SilentlyContinue
                }
                if ($rdpRules) {
                    $rdpRules | Set-NetFirewallRule -Profile Private,Domain -Enabled True -ErrorAction SilentlyContinue | Out-Null
                }
                Write-Host "  [OK] Remote Desktop enabled (Private & Domain networks)." -ForegroundColor Green
            }
        }
    }

    # 3. SMB File Sharing (port 445) — locale-independent group + valid Set-NetFirewallRule pipeline
    $wantSMB = $EnableSMB.IsPresent -or $InstallAllServices.IsPresent
    if (-not $wantSMB -and $Interactive) {
        $wantSMB = Prompt-YesNo "  Enable File & Printer Sharing (SMB) firewall rules on Private networks?" $false
    }
    if ($wantSMB) {
        $smbRules = Get-NetFirewallRule -Name "FPS-SMB-In-TCP" -ErrorAction SilentlyContinue
        if (-not $smbRules) {
            $smbRules = Get-NetFirewallRule -Group "@FirewallAPI.dll,-28502" -ErrorAction SilentlyContinue |
                Where-Object { $_.Direction -eq "Inbound" }
        }
        if ($smbRules) {
            $smbRules | Set-NetFirewallRule -Profile Private -Enabled True -ErrorAction SilentlyContinue | Out-Null
        }
        Write-Host "  [OK] File & Printer Sharing enabled on Private networks." -ForegroundColor Green
        Write-Host "  Note: LanPulse advertises 'smb' once at least one non-admin shared folder exists." -ForegroundColor DarkGray
    }
}

function Start-TrayInUserSession {
    param([string]$ExePath)
    try {
        $taskName = "LanPulseLaunchTrayOnce"
        $loggedOnUser = (Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction SilentlyContinue).UserName
        if ($loggedOnUser) {
            $action = New-ScheduledTaskAction -Execute $ExePath -Argument "--tray --minimized"
            $principal = New-ScheduledTaskPrincipal -UserId $loggedOnUser -LogonType Interactive -RunLevel Limited
            Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Force | Out-Null
            Start-ScheduledTask -TaskName $taskName
            Start-Sleep -Milliseconds 600
            Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
            return
        }
    } catch { }
    Start-Process -FilePath $ExePath -ArgumentList "--tray", "--minimized" -ErrorAction SilentlyContinue
}

# --- Main ---

if (-not (Test-IsAdmin)) {
    Invoke-SelfElevate
}

if ($Uninstall) {
    Write-Host "Uninstalling LanPulse Windows Client..." -ForegroundColor Cyan
    if (Test-Path $InstallExe) {
        $uArgs = @("uninstall")
        if ($Purge) { $uArgs += "--purge" }
        Invoke-LanPulseCLI $uArgs
    }
    Start-Sleep -Milliseconds 500
    if (Test-Path $InstallDir) {
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $InstallDir
    }
    Write-Host "LanPulse Windows Client uninstalled." -ForegroundColor Green
    exit 0
}

$NonInteractive = [bool](
    $Password -or $PasswordFile -or $Secret -or $SecretFile -or $Autostart -or $NoAutostart -or
    $EnableWoL -or $DisableFastStartup -or $InstallSSH -or $EnableRDP -or $EnableSMB -or
    $InstallAllServices -or $SkipServices
)

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  LanPulse Native Windows Client Setup" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan

# Stop existing service/tray cleanly if upgrading in-place
$existingSvc = Get-Service -Name "LanPulseAgent" -ErrorAction SilentlyContinue
if ($existingSvc -and $existingSvc.Status -ne "Stopped") {
    Write-Host "Stopping existing LanPulseAgent service for upgrade..."
    Stop-Service -Name "LanPulseAgent" -Force -ErrorAction SilentlyContinue
}
Get-Process -Name "lanpulse" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300

# 1. Place lanpulse.exe in C:\Program Files\LanPulse\
if ($BinaryPath) {
    if (-not (Test-Path $BinaryPath)) {
        throw "Specified -BinaryPath does not exist: $BinaryPath"
    }
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    Copy-Item -Path $BinaryPath -Destination $InstallExe -Force
    Write-Host "Installed local binary to $InstallExe" -ForegroundColor Green
} else {
    $arch = Get-TargetArch
    Download-VerifiedBinary -Arch $arch -DestPath $InstallExe
}

# 2. Configure Pairing Secret (delegating PBKDF2 to lanpulse.exe so crypto is never duplicated)
if ($PasswordFile -and (Test-Path $PasswordFile)) {
    Invoke-ApplyKey @("--password-file", $PasswordFile, "--delete-file")
} elseif ($Password) {
    $tmpPw = Write-OwnerTempSecret -Value $Password
    Invoke-ApplyKey @("--password-file", $tmpPw, "--delete-file")
} elseif ($SecretFile -and (Test-Path $SecretFile)) {
    Invoke-ApplyKey @("--file", $SecretFile, "--delete-file")
} elseif ($Secret) {
    $tmpSec = Write-OwnerTempSecret -Value $Secret
    Invoke-ApplyKey @("--file", $tmpSec, "--delete-file")
} elseif (-not (Test-Path $SecretPath) -and -not $NonInteractive) {
    Write-Host ""
    $secPw1 = Read-Host -AsSecureString "Enter your LanPulse Pairing Password (leave blank to pair later in Settings)"
    $bstr1 = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secPw1)
    try { $plain1 = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr1) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr1) }

    if ($plain1) {
        $secPw2 = Read-Host -AsSecureString "Confirm Pairing Password"
        $bstr2 = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secPw2)
        try { $plain2 = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr2) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr2) }
        if ($plain1 -ne $plain2) {
            throw "Pairing passwords did not match."
        }
        $tmpPw = Write-OwnerTempSecret -Value $plain1
        Invoke-ApplyKey @("--password-file", $tmpPw, "--delete-file")
        Write-Host "Derived 256-bit cluster key and saved with restricted NTFS ACLs." -ForegroundColor Green
    }
}

# 3. Install Windows Service, Private/Domain Firewall Rules (UDP 47555, TCP 47557, ICMPv4-In), Shortcuts & Autostart
$installArgs = @("install", "--exe-path", $InstallExe)
if ($NoAutostart) {
    $installArgs += "--no-autostart"
} elseif (-not $Autostart -and -not $NonInteractive) {
    if (-not (Prompt-YesNo "Start LanPulse tray automatically on Windows login (all users, with per-user opt-out)?" $true)) {
        $installArgs += "--no-autostart"
    }
}
Invoke-LanPulseCLI $installArgs

# 4. Wake-on-LAN & Fast Startup
$doWoL = $EnableWoL.IsPresent
if (-not $doWoL -and -not $NonInteractive) {
    $doWoL = Prompt-YesNo "Enable Wake-on-LAN on active wired Ethernet adapter(s)?" $true
}
if ($doWoL) {
    Enable-EthernetWoL
}
if ($doWoL -or $DisableFastStartup.IsPresent) {
    Configure-FastStartup -Interactive (-not $NonInteractive)
}

# 5. Optional Remote-Access Services (SSH, RDP, SMB)
if (-not $SkipServices) {
    Setup-RemoteServices -Interactive (-not $NonInteractive)
}

# 6. Launch tray companion in interactive non-elevated session
Start-TrayInUserSession -ExePath $InstallExe

Write-Host ""
Write-Host "========================================" -ForegroundColor Green
Write-Host "  LanPulse Windows Client is running!" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host "  Binary:   $InstallExe"
Write-Host "  Service:  LanPulseAgent (Automatic)"
Write-Host "  Key File: $SecretPath"
Write-Host "  Firewall: UDP 47555, TCP 47557, ICMPv4-In (Private & Domain profiles only)"
Write-Host ""
