[Setup]
AppId=Zenolify.ServerByte
AppMutex=Global\ServerByte-Installed-v1
AppName=ServerByte
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}.0
VersionInfoProductVersion={#AppVersion}
DefaultDirName={commonpf64}\ServerByte
UsePreviousAppDir=no
DefaultGroupName=ServerByte
UsePreviousTasks=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=ServerByte-{#AppVersion}-Windows
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no
UninstallDisplayIcon={app}\ServerByte.exe

[Tasks]
Name: "desktopapp"; Description: "ServerByte"; GroupDescription: "Desktop shortcuts for all users"; Flags: unchecked
Name: "desktopsetup"; Description: "ServerByte Setup"; GroupDescription: "Desktop shortcuts for all users"; Flags: unchecked
Name: "bootservice"; Description: "Monitor this PC at boot (read-only local dashboard)"; Flags: unchecked

[Files]
Source: "{#BundleDir}\ServerByte.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#BundleDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{autodesktop}\ServerByte"; Filename: "{app}\ServerByte.exe"; WorkingDir: "{app}"; Tasks: desktopapp; Check: ShouldWriteShortcut('{autodesktop}\ServerByte.lnk')
Name: "{autodesktop}\ServerByte Setup"; Filename: "{app}\ServerByte.exe"; Parameters: "--setup"; WorkingDir: "{app}"; Tasks: desktopsetup; Check: ShouldWriteShortcut('{autodesktop}\ServerByte Setup.lnk')
Name: "{group}\ServerByte"; Filename: "{app}\ServerByte.exe"; WorkingDir: "{app}"; Check: ShouldWriteShortcut('{group}\ServerByte.lnk')
Name: "{group}\ServerByte Setup"; Filename: "{app}\ServerByte.exe"; Parameters: "--setup"; WorkingDir: "{app}"; Check: ShouldWriteShortcut('{group}\ServerByte Setup.lnk')

Name: "{group}\ServerByte Boot Monitor"; Filename: "{app}\ServerByte.exe"; Parameters: "--service-dashboard"; Tasks: bootservice; Check: ShouldWriteBootShortcut

[Run]
Filename: "{app}\ServerByte.exe"; Parameters: "--after-upgrade"; WorkingDir: "{app}"; Description: "Open ServerByte"; Flags: postinstall nowait skipifsilent runasoriginaluser unchecked; Check: CanOfferLaunch

[Code]
const
  UninstallKey = 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Zenolify.ServerByte_is1';
  ServiceName = 'ServerByte';
  ServiceKey = 'SYSTEM\CurrentControlSet\Services\ServerByte';
  ServiceStopped = 1;
  ServiceStopPending = 3;
  ServiceRunning = 4;
  ServiceStartDisabled = 4;

type
  TServiceStatus = record
    ServiceType: Cardinal;
    CurrentState: Cardinal;
    AcceptedControls: Cardinal;
    Win32ExitCode: Cardinal;
    ServiceSpecificExitCode: Cardinal;
    CheckPoint: Cardinal;
    WaitHint: Cardinal;
  end;

var
  TasksPageVisited: Boolean;
  MaintenancePage: TInputOptionWizardPage;
  CanRepair: Boolean;
  Repairing: Boolean;
  RestoreRunningService: Boolean;

function OpenSCManager(Machine, Database: Longint; Access: Cardinal): THandle;
  external 'OpenSCManagerW@advapi32.dll stdcall';
function OpenService(Manager: THandle; Name: string; Access: Cardinal): THandle;
  external 'OpenServiceW@advapi32.dll stdcall';
function CloseServiceHandle(Handle: THandle): Boolean;
  external 'CloseServiceHandle@advapi32.dll stdcall';
function QueryServiceStatus(Handle: THandle; var Status: TServiceStatus): Boolean;
  external 'QueryServiceStatus@advapi32.dll stdcall';
function ControlService(Handle: THandle; Control: Cardinal; var Status: TServiceStatus): Boolean;
  external 'ControlService@advapi32.dll stdcall';
function GetFileAttributes(Name: string): Cardinal;
  external 'GetFileAttributesW@kernel32.dll stdcall';

function ServiceImage: string;
begin
  Result := '"' + ExpandConstant('{app}\ServerByte.exe') + '" --windows-service';
end;

function ServiceExists: Boolean;
var
  Image, Account: string;
begin
  Result := RegKeyExists(HKLM, ServiceKey);
  if Result then
    if not RegQueryStringValue(HKLM, ServiceKey, 'ImagePath', Image) or
       not RegQueryStringValue(HKLM, ServiceKey, 'ObjectName', Account) or
       (CompareText(Image, ServiceImage) <> 0) or
       (CompareText(Account, 'NT AUTHORITY\LocalService') <> 0) then
      RaiseException('A different service already uses the name ServerByte.');
end;

function ReadServiceState(var State: Cardinal): Boolean;
var
  Manager, Service: THandle;
  Status: TServiceStatus;
begin
  Result := False;
  Manager := OpenSCManager(0, 0, 1);
  if Manager = 0 then
    Exit;
  try
    Service := OpenService(Manager, ServiceName, 4);
    if Service = 0 then
      Exit;
    try
      Result := QueryServiceStatus(Service, Status);
      if Result then
        State := Status.CurrentState;
    finally
      CloseServiceHandle(Service);
    end;
  finally
    CloseServiceHandle(Manager);
  end;
end;

function WaitForService(DesiredState: Cardinal; RequestStop: Boolean): Boolean;
var
  Manager, Service: THandle;
  Status: TServiceStatus;
  Attempt: Integer;
begin
  Result := False;
  Manager := OpenSCManager(0, 0, 1);
  if Manager = 0 then
    Exit;
  try
    Service := OpenService(Manager, ServiceName, $24);
    if Service = 0 then
      Exit;
    try
      for Attempt := 1 to 100 do begin
        if not QueryServiceStatus(Service, Status) then
          Exit;
        if Status.CurrentState = DesiredState then begin
          Result := True;
          Exit;
        end;
        if RequestStop and ((Status.AcceptedControls and 1) <> 0) then begin
          if not ControlService(Service, 1, Status) then
            Exit;
          RequestStop := False;
        end;
        if (DesiredState = ServiceRunning) and (Status.CurrentState = ServiceStopped) then
          Exit;
        Sleep(250);
      end;
    finally
      CloseServiceHandle(Service);
    end;
  finally
    CloseServiceHandle(Manager);
  end;
end;

function RunAdmin(FileName, Arguments: string): Boolean;
var
  ExitCode: Integer;
begin
  ExitCode := 0;
  Result := Exec(ExpandConstant('{sys}\') + FileName, Arguments,
                 ExpandConstant('{sys}'), SW_HIDE, ewWaitUntilTerminated, ExitCode);
  Result := Result and (ExitCode = 0);
  if not Result then
    Log(FileName + ' failed with code ' + IntToStr(ExitCode));
end;

function IsSafeDirectory(Path: string): Boolean;
var
  Flags: Cardinal;
begin
  Flags := GetFileAttributes(Path);
  Result := (Flags = $FFFFFFFF) or (((Flags and $10) <> 0) and ((Flags and $400) = 0));
end;

function HasExplicitTaskChoices: Boolean;
var
  Index: Integer;
  Argument: string;
begin
  Result := True;
  for Index := 1 to ParamCount do begin
    Argument := Uppercase(ParamStr(Index));
    if (Pos('/TASKS=', Argument) = 1) or
       (Pos('/MERGETASKS=', Argument) = 1) or
       (Pos('/LOADINF=', Argument) = 1) then
      Exit;
  end;
  Result := False;
end;

procedure InitializeWizard;
var
  InstalledVersion, InstalledLocation: string;
begin
  CanRepair :=
    not WizardSilent and not HasExplicitTaskChoices and
    RegQueryStringValue(HKLM, UninstallKey, 'DisplayVersion', InstalledVersion) and
    (InstalledVersion = '{#AppVersion}') and
    RegQueryStringValue(HKLM, UninstallKey, 'InstallLocation', InstalledLocation) and
    (CompareText(RemoveBackslashUnlessRoot(InstalledLocation),
                 ExpandConstant('{commonpf64}\ServerByte')) = 0);
  MaintenancePage := CreateInputOptionPage(wpSelectDir, 'ServerByte maintenance',
    'ServerByte {#AppVersion} is already installed.',
    'Choose what to do with this installation.', True, False);
  MaintenancePage.Add('Change installation options');
  MaintenancePage.Add('Repair program files');
  MaintenancePage.SelectedValueIndex := 0;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  if CurPageID = MaintenancePage.ID then
    Repairing := CanRepair and (MaintenancePage.SelectedValueIndex = 1);
  Result := True;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := ((PageID = MaintenancePage.ID) and not CanRepair) or
    ((PageID = wpSelectTasks) and Repairing);
end;

function CanOfferLaunch: Boolean;
begin
  Result := not Repairing;
end;

function ShouldWriteShortcut(Path: string): Boolean;
begin
  Result := not Repairing or not FileExists(ExpandConstant(Path));
end;

function ShouldWriteBootShortcut: Boolean;
begin
  Result := not Repairing or
    (ServiceExists and ShouldWriteShortcut('{group}\ServerByte Boot Monitor.lnk'));
end;

procedure CurPageChanged(CurPageID: Integer);
var
  SelectedTasks: string;
begin
  if (CurPageID = wpSelectTasks) and not TasksPageVisited then begin
    TasksPageVisited := True;
    if not WizardSilent and not HasExplicitTaskChoices and
       not RegKeyExists(HKLM, UninstallKey) and
       not FileExists(ExpandConstant('{app}\ServerByte.exe')) then begin
      SelectedTasks := WizardSelectedTasks(False);
      if SelectedTasks <> '' then
        SelectedTasks := SelectedTasks + ',';
      WizardSelectTasks(SelectedTasks + 'desktopapp');
    end;
  end;

  if (CurPageID = wpReady) and Repairing then begin
    WizardForm.NextButton.Caption := '&Repair';
    WizardForm.ReadyMemo.Visible := True;
    WizardForm.ReadyMemo.Text := 'Repair ServerByte {#AppVersion}' + #13#10 +
      ExpandConstant('{app}') + #13#10 + #13#10 +
      'Setup will replace packaged files and restore missing selected shortcuts.' + #13#10 +
      'If the boot monitor is running, Setup will pause it during file replacement.';
  end;

  if CurPageID = wpInstalling then begin
    if Repairing then
      WizardForm.PageDescriptionLabel.Caption := 'Replacing ServerByte program files and restoring missing shortcuts.'
    else
      WizardForm.PageDescriptionLabel.Caption := 'Copying ServerByte program files and creating shortcuts.';
  end;

  if (CurPageID = wpFinished) and not WizardForm.YesRadio.Visible then begin
    if Repairing then
      WizardForm.FinishedLabel.Caption :=
        'ServerByte {#AppVersion} was repaired in ' + ExpandConstant('{app}') + '.' + #13#10 + #13#10 +
        'Open ServerByte from the Windows Start menu.'
    else
      WizardForm.FinishedLabel.Caption :=
        'ServerByte is installed in ' + ExpandConstant('{app}') + '.' + #13#10 + #13#10 +
        'You can open ServerByte now, or find it later in the Windows Start menu. ' +
        'To reopen the setup wizard, choose ServerByte Setup in Start.';
  end;
end;

function PrepareRepairService: string;
var
  State, StartMode: Cardinal;
begin
  Result := '';
  if not ServiceExists then
    Exit;
  if not ReadServiceState(State) or ((State <> ServiceStopped) and (State <> ServiceRunning)) then begin
    Result := 'Setup could not confirm the ServerByte boot monitor is running or stopped. ' +
      'Check ServerByte Boot Monitor in Windows Services and try the repair again.';
    Exit;
  end;
  if State = ServiceRunning then begin
    if not RegQueryDWordValue(HKLM, ServiceKey, 'Start', StartMode) or (StartMode >= ServiceStartDisabled) then begin
      Result := 'Setup cannot pause a boot monitor that Windows might refuse to restart. ' +
        'Stop ServerByte Boot Monitor in Windows Services and then retry the repair.';
      Exit;
    end;
    RestoreRunningService := True;
    Log('Pausing the running ServerByte boot monitor before repair.');
    WizardForm.PreparingLabel.Caption := 'Pausing the ServerByte boot monitor...';
    WizardForm.PreparingLabel.Update;
    if not WaitForService(ServiceStopped, True) then
      Result := 'Setup could not stop the ServerByte boot monitor. ' +
        'Check ServerByte Boot Monitor in Windows Services and try the repair again.';
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  WizardForm.PreparingLabel.Caption := 'Checking the ServerByte installation location...';
  WizardForm.PreparingLabel.Update;
  if CompareText(ExpandConstant('{app}'), ExpandConstant('{commonpf64}\ServerByte')) <> 0 then begin
    Result := 'ServerByte must be installed in its protected Program Files location.';
    Exit;
  end;
  if not IsSafeDirectory(ExpandConstant('{app}')) or
     not IsSafeDirectory(ExpandConstant('{app}\_internal')) or
     not IsSafeDirectory(ExpandConstant('{app}\service-data')) then begin
    Result := 'Setup found a redirected or invalid directory under Program Files\ServerByte. ' +
      'Ask an administrator to check the installation path before retrying.';
    Exit;
  end;
  if Repairing then
    Result := PrepareRepairService
  else if ServiceExists and not WaitForService(ServiceStopped, True) then
    Result := 'Could not stop the ServerByte service. Check its state and try again.';
end;

procedure ConfigureBootService;
var
  Data, QuotedImage: string;
  Created: Boolean;
begin
  if not WizardIsTaskSelected('bootservice') then begin
    if ServiceExists and not RunAdmin('sc.exe', 'delete ' + ServiceName) then
      RaiseException('Could not remove the ServerByte boot service.');
    Exit;
  end;

  Data := ExpandConstant('{app}\service-data');
  if not IsSafeDirectory(Data) or not ForceDirectories(Data) then
    RaiseException('Could not create the ServerByte service data directory.');

  Created := False;
  try
    if not ServiceExists then begin
      QuotedImage := '"\"' + ExpandConstant('{app}\ServerByte.exe') + '\" --windows-service"';
      if not RunAdmin('sc.exe', 'create ' + ServiceName + ' binPath= ' + QuotedImage +
          ' start= demand obj= "NT AUTHORITY\LocalService" DisplayName= "ServerByte Boot Monitor"') then
        RaiseException('Could not create the ServerByte boot service.');
      Created := True;
    end;
    if not RunAdmin('sc.exe', 'sidtype ' + ServiceName + ' restricted') then
      RaiseException('Could not set the ServerByte service identity.');
    if not RunAdmin('sc.exe', 'privs ' + ServiceName + ' SeChangeNotifyPrivilege') then
      RaiseException('Could not limit the ServerByte service privileges.');
    if not RunAdmin('icacls.exe', '"' + Data + '" /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" ' +
          '"*S-1-5-32-544:(OI)(CI)F" "NT SERVICE\ServerByte:(OI)(CI)M" /L') then
      RaiseException('Could not protect the ServerByte service data directory.');
    if not RunAdmin('sc.exe', 'start ' + ServiceName) then
      RaiseException('Could not start the ServerByte boot service. Check the Windows System event log.');
    if not WaitForService(ServiceRunning, False) then
      RaiseException('The ServerByte boot service did not become ready. Check the Windows System event log.');
    if not RunAdmin('sc.exe', 'config ' + ServiceName + ' start= auto') then
      RaiseException('Could not enable automatic start for the ServerByte boot service.');
  except
    if Created then begin
      WaitForService(ServiceStopped, True);
      RunAdmin('sc.exe', 'delete ' + ServiceName);
    end;
    RaiseException(GetExceptionMessage);
  end;
end;

function RestoreRepairService: Boolean;
var
  State: Cardinal;
begin
  Result := not RestoreRunningService;
  if Result then
    Exit;
  if not ReadServiceState(State) then
    Exit;
  if State = ServiceStopped then
    RunAdmin('sc.exe', 'start ' + ServiceName)
  else if State = ServiceStopPending then begin
    if WaitForService(ServiceStopped, False) then
      RunAdmin('sc.exe', 'start ' + ServiceName);
  end;
  Result := WaitForService(ServiceRunning, False);
  RestoreRunningService := not Result;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then begin
    if Repairing then begin
      if RestoreRunningService then begin
        WizardForm.StatusLabel.Caption := 'Restarting the ServerByte boot monitor...';
        WizardForm.StatusLabel.Update;
        if not RestoreRepairService then
          RaiseException('Setup could not restart the ServerByte boot monitor after repair. ' +
            'Check ServerByte Boot Monitor in Windows Services and review Windows Logs > System in Event Viewer.');
      end;
    end else begin
      WizardForm.StatusLabel.Caption := 'Applying the ServerByte boot monitor selection...';
      WizardForm.StatusLabel.Update;
      ConfigureBootService;
    end;
  end;
end;

procedure DeinitializeSetup;
begin
  if RestoreRunningService and not RestoreRepairService then begin
    Log('Could not restore the previously running ServerByte boot monitor before Setup exited.');
    SuppressibleMsgBox('Setup could not restore the previously running ServerByte boot monitor. ' +
      'Check ServerByte Boot Monitor in Windows Services and review Windows Logs > System in Event Viewer.',
      mbError, MB_OK, IDOK);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    if ServiceExists then
      if not WaitForService(ServiceStopped, True) or not RunAdmin('sc.exe', 'delete ' + ServiceName) then
        RaiseException('Could not remove the ServerByte boot service. Check its state and try again.');
end;
