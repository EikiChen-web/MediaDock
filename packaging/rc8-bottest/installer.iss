#ifndef Payload
  #error Payload required
#endif
#ifndef Output
  #error Output required
#endif
[Setup]
AppId={{5F857FD6-A3CD-4A18-B228-101E043CB7A8}
AppName=MediaDock RC8 BOT TEST BUILD
AppVersion=0.3.0-beta2
AppVerName=MediaDock 0.3.0-beta2 RC8 - Pre-release / Testing
AppPublisher=MediaDock contributors
DefaultDirName={localappdata}\Programs\MediaDock-RC8-BOTTEST
DefaultGroupName=MediaDock RC8 BOT TEST BUILD
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
AppMutex=Global\MediaDock.RC8.BOTTEST.Run-{code:GetUserScope}
OutputDir={#Output}
OutputBaseFilename=MediaDock-0.3.0-beta2-RC8-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\MediaDock.exe
SetupLogging=yes
CloseApplications=no
RestartApplications=no
DisableDirPage=no
LicenseFile={#Payload}\licenses\MediaDock-LICENSE.txt
InfoBeforeFile={#Payload}\INSTALLER-NOTICE.txt
SetupMutex=Global\MediaDock.RC8.BOTTEST.Setup-{code:GetUserScope}
[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked
[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\MediaDock RC8 BOT TEST BUILD"; Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\Launch-MediaDock.ps1"""; WorkingDir: "{app}"; IconFilename: "{app}\MediaDock.exe"
Name: "{group}\Uninstall MediaDock RC8 BOT TEST BUILD"; Filename: "{uninstallexe}"
Name: "{autodesktop}\MediaDock RC8 BOT TEST BUILD"; Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\Launch-MediaDock.ps1"""; WorkingDir: "{app}"; IconFilename: "{app}\MediaDock.exe"; Tasks: desktopicon
[Code]
function CreateMutex(lpMutexAttributes: Integer; bInitialOwner: Boolean; lpName: String): THandle;
external 'CreateMutexW@kernel32.dll stdcall';
function ReleaseMutex(hMutex: THandle): Boolean;
external 'ReleaseMutex@kernel32.dll stdcall';
function CloseHandle(hObject: THandle): Boolean;
external 'CloseHandle@kernel32.dll stdcall';
var Gate: THandle;
function GetUserScope(Param: String): String;
begin
  Result := Lowercase(ExpandConstant('{localappdata}'));
  StringChangeEx(Result, '\', '_', True);
  StringChangeEx(Result, ':', '_', True);
  StringChangeEx(Result, ',', '_', True);
end;
function OwnProcessesActive(): Boolean;
var Locator, Service, Items, Item: Variant; I: Integer; Path, Root: String;
begin
  Result := False;
  Root := Lowercase(AddBackslash(ExpandConstant('{app}')));
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\CIMV2');
    Items := Service.ExecQuery('SELECT ExecutablePath FROM Win32_Process WHERE Name="MediaDock.exe" OR Name="BtEngineHost.exe" OR Name="aria2c.exe"');
    for I := 0 to Items.Count - 1 do begin
      Item := Items.ItemIndex(I);
      if not VarIsNull(Item.ExecutablePath) then begin
        Path := Item.ExecutablePath;
        Path := Lowercase(Path);
        if Pos(Root, Path) = 1 then Result := True;
      end;
    end;
  except
    Result := True; { Fail closed if the owned executable paths cannot be audited. }
  end;
end;
function AcquireGate(): Boolean;
begin
  Gate := CreateMutex(0, True, 'Global\MediaDock.RC8.BOTTEST.Install-' + GetUserScope(''));
  Result := (Gate <> 0) and (DLLGetLastError <> 183);
  if not Result then begin
    if Gate <> 0 then CloseHandle(Gate);
    Gate := 0;
    MsgBox('Another installation, uninstall or launch is active. Close it normally and retry.', mbError, MB_OK);
  end;
end;
function InitializeSetup(): Boolean;
begin Result := AcquireGate(); end;
function PrepareToInstall(var NeedsRestart: Boolean): String;
var Inventory: AnsiString;
begin
  Result := '';
  if OwnProcessesActive() then begin Result := 'This installation has active processes. Close normally before installing.'; exit; end;
  if DirExists(ExpandConstant('{app}')) then begin
    if not LoadStringFromFile(ExpandConstant('{app}\rc8-input-inventory.json'), Inventory) or
       (Pos('MediaDock-RC8-BOTTEST', Inventory) = 0) then
      Result := 'Existing unrelated directory refused. Select a new empty installation directory.';
  end;
end;
procedure DeinitializeSetup();
begin if Gate <> 0 then begin ReleaseMutex(Gate); CloseHandle(Gate); end; end;
function InitializeUninstall(): Boolean;
begin
  Result := AcquireGate();
  if Result and OwnProcessesActive() then begin
    MsgBox('This installation has active processes. Close normally before uninstalling.', mbError, MB_OK);
    Result := False;
  end;
end;
procedure DeinitializeUninstall();
begin if Gate <> 0 then begin ReleaseMutex(Gate); CloseHandle(Gate); end; end;
