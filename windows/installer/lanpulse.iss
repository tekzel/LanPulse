; LanPulse Native Windows Client — Inno Setup 6 Installer Script
; Compiled automatically in GitHub Actions with:
;   iscc /DMyAppVersion=0.5.7 /DMyArch=amd64 /DMyBinaryPath=..\dist\lanpulse-windows-amd64.exe /DMyIconPath=..\dist\lanpulse.ico /DMyOutputDir=..\dist lanpulse.iss

#ifndef MyAppVersion
  #define MyAppVersion "0.5.7"
#endif

#ifndef MyArch
  #define MyArch "amd64"
#endif

#ifndef MyBinaryPath
  #define MyBinaryPath "..\dist\lanpulse-windows-" + MyArch + ".exe"
#endif

#ifndef MyIconPath
  #define MyIconPath "..\dist\lanpulse.ico"
#endif

#ifndef MyOutputDir
  #define MyOutputDir "..\dist"
#endif

#if MyArch == "arm64"
  #define MyInnoArch "arm64"
#else
  #if VER >= 0x06030000
    #define MyInnoArch "x64compatible"
  #else
    #define MyInnoArch "x64"
  #endif
#endif

[Setup]
AppId={{8E7B4E62-5D4A-4A56-9F63-8C4D5E1B2A10}
AppName=LanPulse Client
AppVersion={#MyAppVersion}
AppVerName=LanPulse Client {#MyAppVersion}
AppPublisher=LanPulse
AppPublisherURL=https://github.com/tekzel/LanPulse
AppSupportURL=https://github.com/tekzel/LanPulse/issues
AppUpdatesURL=https://github.com/tekzel/LanPulse/releases
DefaultDirName={autopf}\LanPulse
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed={#MyInnoArch}
ArchitecturesInstallIn64BitMode={#MyInnoArch}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile={#MyIconPath}
UninstallDisplayIcon={app}\lanpulse.ico
UninstallDisplayName=LanPulse Client
OutputDir={#MyOutputDir}
OutputBaseFilename=LanPulse-Setup-{#MyAppVersion}-{#MyArch}
CloseApplications=yes
RestartApplications=no
MinVersion=10.0

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "autostart"; Description: "Start LanPulse tray automatically on Windows login"; GroupDescription: "Startup && Power:"
Name: "wol"; Description: "Enable Wake-on-LAN on wired Ethernet adapters"; GroupDescription: "Startup && Power:"
Name: "faststartup"; Description: "Disable Windows Fast Startup (recommended for Wake-on-LAN)"; GroupDescription: "Startup && Power:"
Name: "ssh"; Description: "Install and enable Windows OpenSSH Server (SSH && SFTP, port 22)"; GroupDescription: "Optional Remote Access Services (Private && Domain networks):"; Flags: unchecked
Name: "rdp"; Description: "Enable Windows Remote Desktop (RDP, port 3389)"; GroupDescription: "Optional Remote Access Services (Private && Domain networks):"; Flags: unchecked; Check: not IsWindowsHomeEdition
Name: "smb"; Description: "Enable Windows SMB File Sharing firewall rules (port 445)"; GroupDescription: "Optional Remote Access Services (Private && Domain networks):"; Flags: unchecked

[Files]
Source: "{#MyBinaryPath}"; DestDir: "{app}"; DestName: "lanpulse.exe"; Flags: ignoreversion
Source: "{#MyIconPath}"; DestDir: "{app}"; DestName: "lanpulse.ico"; Flags: ignoreversion
Source: "configure-extras.ps1"; DestDir: "{tmp}"; Flags: deleteafterinstall

[Registry]
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Power"; ValueType: dword; ValueName: "HiberbootEnabled"; ValueData: "0"; Tasks: faststartup

[Run]
Filename: "{app}\lanpulse.exe"; Parameters: "--tray"; Description: "Launch LanPulse Client"; Flags: nowait postinstall skipifsilent runasoriginaluser

[Code]
var
  PairingPage: TInputQueryWizardPage;

function IsWindowsHomeEdition: Boolean;
var
  Edition: string;
begin
  Result := False;
  if RegQueryStringValue(HKEY_LOCAL_MACHINE, 'SOFTWARE\Microsoft\Windows NT\CurrentVersion', 'EditionID', Edition) then
  begin
    Result := Pos('CORE', Uppercase(Edition)) = 1;
  end;
end;

procedure InitializeWizard;
begin
  PairingPage := CreateInputQueryPage(
    wpSelectTasks,
    'LanPulse Pairing Password (Optional)',
    'Pair this Windows PC with your LanPulse Linux server.',
    'Enter the same Pairing Password used on your LanPulse server, or leave both fields blank to keep an existing key or pair later in LanPulse Settings.'
  );
  PairingPage.Add('Pairing Password:', True);
  PairingPage.Add('Confirm Password:', True);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = PairingPage.ID then
  begin
    if PairingPage.Values[0] <> PairingPage.Values[1] then
    begin
      MsgBox('Pairing passwords do not match. Please re-enter them or leave both fields blank.', mbError, MB_OK);
      Result := False;
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): string;
var
  ResultCode: Integer;
begin
  Result := '';
  { Stop any running LanPulseAgent service and tray companion before replacing lanpulse.exe }
  Exec(
    ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -NonInteractive -WindowStyle Hidden -Command "Stop-Service -Name LanPulseAgent -Force -ErrorAction SilentlyContinue; Get-Process -Name lanpulse -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 400"',
    '',
    SW_HIDE,
    ewWaitUntilTerminated,
    ResultCode
  );
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM lanpulse.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(250);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  PasswordVal: string;
  PwLines: TArrayOfString;
  TmpPwFile: string;
  InstallArgs: string;
  ExtraArgs: string;
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    { 1. Optional Pairing Password via temporary file (never passed on command line) }
    PasswordVal := Trim(PairingPage.Values[0]);
    if PasswordVal <> '' then
    begin
      WizardForm.StatusLabel.Caption := 'Deriving and saving LanPulse cluster key...';
      TmpPwFile := ExpandConstant('{tmp}\lanpulse-pairing-pw.tmp');
      SetArrayLength(PwLines, 1);
      PwLines[0] := PasswordVal;
      if SaveStringsToUTF8File(TmpPwFile, PwLines, False) then
      begin
        try
          if (not Exec(
            ExpandConstant('{app}\lanpulse.exe'),
            'apply-key --password-file "' + TmpPwFile + '" --delete-file',
            '',
            SW_HIDE,
            ewWaitUntilTerminated,
            ResultCode
          )) or (ResultCode <> 0) then
          begin
            SuppressibleMsgBox(
              'Warning: Could not apply the pairing password (exit code ' + IntToStr(ResultCode) + '). You can still pair later in LanPulse Settings.',
              mbError,
              MB_OK,
              IDOK
            );
          end;
        finally
          DeleteFile(TmpPwFile);
        end;
      end;
    end;

    { 2. Install & start LanPulseAgent service, Private/Domain firewall rules, Start Menu shortcut, and autostart }
    WizardForm.StatusLabel.Caption := 'Installing LanPulseAgent Windows Service and firewall rules...';
    InstallArgs := 'install --exe-path "' + ExpandConstant('{app}\lanpulse.exe') + '"';
    if not WizardIsTaskSelected('autostart') then
      InstallArgs := InstallArgs + ' --no-autostart';

    if (not Exec(
      ExpandConstant('{app}\lanpulse.exe'),
      InstallArgs,
      '',
      SW_HIDE,
      ewWaitUntilTerminated,
      ResultCode
    )) or (ResultCode <> 0) then
    begin
      SuppressibleMsgBox(
        'LanPulseAgent Windows Service installation failed (exit code ' + IntToStr(ResultCode) + '). Check C:\ProgramData\LanPulse\agent.log for details.',
        mbError,
        MB_OK,
        IDOK
      );
    end;

    { 3. Optional Wake-on-LAN & Remote Access Services }
    ExtraArgs := '';
    if WizardIsTaskSelected('wol') then
      ExtraArgs := ExtraArgs + ' -EnableWoL';
    if WizardIsTaskSelected('ssh') then
      ExtraArgs := ExtraArgs + ' -InstallSSH';
    if WizardIsTaskSelected('rdp') then
      ExtraArgs := ExtraArgs + ' -EnableRDP';
    if WizardIsTaskSelected('smb') then
      ExtraArgs := ExtraArgs + ' -EnableSMB';

    if ExtraArgs <> '' then
    begin
      WizardForm.StatusLabel.Caption := 'Configuring selected Wake-on-LAN and remote-access options...';
      Exec(
        ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
        '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + ExpandConstant('{tmp}\configure-extras.ps1') + '"' + ExtraArgs,
        '',
        SW_HIDE,
        ewWaitUntilTerminated,
        ResultCode
      );
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  UninstallArgs: string;
  ResultCode: Integer;
begin
  if CurUninstallStep = usUninstall then
  begin
    UninstallArgs := 'uninstall';
    if not UninstallSilent then
    begin
      if MsgBox(
        'Do you also want to remove your saved LanPulse pairing key and logs in C:\ProgramData\LanPulse?',
        mbConfirmation,
        MB_YESNO or MB_DEFBUTTON2
      ) = IDYES then
      begin
        UninstallArgs := 'uninstall --purge';
      end;
    end;

    Exec(
      ExpandConstant('{app}\lanpulse.exe'),
      UninstallArgs,
      '',
      SW_HIDE,
      ewWaitUntilTerminated,
      ResultCode
    );
    Sleep(300);
  end;
end;
