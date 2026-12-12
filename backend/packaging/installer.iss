; Inno Setup script for the IRIS Windows installer.
; Built by CI after PyInstaller:  iscc /DAppVersion=0.1.0 packaging\installer.iss
; Installs per user (no admin prompt) with a Start menu shortcut and an optional desktop one.

#ifndef AppVersion
  #define AppVersion "0.0.0-dev"
#endif

[Setup]
AppId={{6C1F4B8E-2B7D-4E2A-9D3B-1A7E5C0F9A21}
AppName=IRIS
AppVersion={#AppVersion}
AppPublisher=tft-iris
DefaultDirName={localappdata}\Programs\IRIS
DefaultGroupName=IRIS
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=IRIS-Setup-{#AppVersion}
SetupIconFile=iris.ico
UninstallDisplayIcon={app}\IRIS.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; Close a running IRIS before replacing its files (used by in-app updates).
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\IRIS\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\IRIS"; Filename: "{app}\IRIS.exe"
Name: "{userdesktop}\IRIS"; Filename: "{app}\IRIS.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\IRIS.exe"; Description: "Launch IRIS"; Flags: nowait postinstall skipifsilent
; In-app updates run the installer with /SILENT /RELAUNCH: start IRIS again afterwards.
Filename: "{app}\IRIS.exe"; Flags: nowait; Check: ShouldRelaunch

[Code]
function ShouldRelaunch: Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/RELAUNCH') = 0 then
      Result := True;
end;
