; Lyrelight installer (Inno Setup). Built by release.ps1:
;   ISCC.exe /DAppVersion=1.2.0 installer\Lyrelight.iss
; Installs per-user by default (no admin prompt) into %LOCALAPPDATA%\Programs\Lyrelight, so the
; in-app updater can replace it silently. "Install for all users" is offered as an option.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppName "Lyrelight"
#define AppExe "Lyrelight.exe"
#define SrcDir "..\dist\Lyrelight"

[Setup]
AppId={{8E3B6D2A-5C1F-4B7E-9A2D-3F6C1E8B4A90}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Lyrelight
AppComments=Fast video player with frame-accurate scrubbing, any-percentage speed and a mini editor
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
DisableReadyPage=no
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
UsePreviousPrivileges=yes
OutputDir=..\releases
OutputBaseFilename=Lyrelight-Setup-{#AppVersion}
SetupIconFile=..\assets\egplayer.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
ChangesAssociations=yes
CloseApplications=force
CloseApplicationsFilter=*.exe,*.dll,*.pyd
; Explorer may have the thumbnail DLL loaded; it must never be closed for that. Each version's DLL has its
; own file name instead, so a loaded one is simply left behind and deleted by a later update.
CloseApplicationsFilterExcludes=EGThumbs*.dll
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "openwith"; Description: "Add Lyrelight to the ""Open with"" menu for video and audio files"; GroupDescription: "Windows integration:"
; opt-in. Windows protects existing defaults, so the app guides the user through confirming those.
Name: "makedefault"; Description: "Make Lyrelight the default video player (Windows asks you to confirm)"; GroupDescription: "Windows integration:"; Flags: unchecked
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; drop the previous version's Python runtime so stale modules never mix with the new ones
Type: filesandordirs; Name: "{app}\_internal"
; earlier thumbnail DLLs (one still loaded by Explorer stays until a later update)
Type: files; Name: "{app}\shell\EGThumbs-*.dll"
; until 1.4 it was called EG Player
Type: files; Name: "{autoprograms}\EG Player.lnk"
Type: files; Name: "{autodesktop}\EG Player.lnk"

[Files]
Source: "{#SrcDir}\*"; DestDir: "{app}"; Excludes: "\shell\*"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SrcDir}\shell\EGThumbs-{#AppVersion}.dll"; DestDir: "{app}\shell"; Flags: onlyifdoesntexist

; taskbar pins and other programs' shortcuts that still start it under its first name keep working
Source: "{#SrcDir}\{#AppExe}"; DestDir: "{app}"; DestName: "EGPlayer.exe"; Flags: ignoreversion; Check: HadOldExe

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "Play and edit videos"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
#include "assoc.iss"
; "Start Lyrelight when you sign in to Windows" (Settings, General) writes these for the user; they go with the app
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "Lyrelight"; Flags: uninsdeletevalue dontcreatekey
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"; ValueType: none; ValueName: "Lyrelight"; Flags: uninsdeletevalue dontcreatekey

[Run]
Filename: "{app}\{#AppExe}"; Parameters: "--make-default"; Description: "Open {#AppName} and make it the default video player"; Flags: nowait postinstall skipifsilent; Tasks: makedefault
; also runs after silent updates, so the app comes back by itself (without repeating the step above)
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall; Check: LaunchNormally

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\EGPlayer\cache"
; the media browser's list of videos
Type: files; Name: "{localappdata}\EGPlayer\library.json"
; where videos were stopped, and the downloaded speech models (captions that were made stay)
Type: files; Name: "{localappdata}\EGPlayer\positions.json"
Type: files; Name: "{localappdata}\EGPlayer\queue.json"
Type: files; Name: "{localappdata}\EGPlayer\lists.json"
Type: files; Name: "{localappdata}\EGPlayer\segments.json"
Type: filesandordirs; Name: "{localappdata}\EGPlayer\models"
Type: filesandordirs; Name: "{app}\shell"

[Code]
function HadOldExe: Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\EGPlayer.exe'));
end;

function HadOldEntry: Boolean;
begin
  Result := RegKeyExists(HKA, 'Software\Classes\Applications\EGPlayer.exe');
end;

function LaunchNormally: Boolean;
begin
  Result := WizardSilent or not WizardIsTaskSelected('makedefault');
end;
