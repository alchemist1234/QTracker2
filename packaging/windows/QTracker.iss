; Inno Setup 6 script for QTracker (per-user by default, optional all-users install)
; CI and scripts/build_windows.ps1 pass /DAppVersion=<qtracker.__version__>; the
; fallback below must match qtracker/__init__.py (guarded by tests).
#ifndef AppVersion
  #define AppVersion "3.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\windows\QTracker-" + AppVersion
#endif

[Setup]
AppId={{7F0C1A8E-4C2B-4F5B-9B6D-3A2B1C0D9E8F}
AppName=QTracker
AppVersion={#AppVersion}
AppVerName=QTracker {#AppVersion}
AppPublisher=QTracker
AppPublisherURL=https://github.com/makecindy/cindy
DefaultDirName={autopf}\QTracker
DefaultGroupName=QTracker
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist\windows
OutputBaseFilename=QTracker-Setup-{#AppVersion}
SetupIconFile=..\..\resources\favicon.ico
LicenseFile=..\..\THIRD_PARTY_NOTICES.md
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
VersionInfoVersion={#AppVersion}.0
VersionInfoCompany=QTracker
VersionInfoProductName=QTracker
VersionInfoProductVersion={#AppVersion}
; Optional signing: define SignTool in Inno Setup IDE/CI when certificate is available
; SignTool=signtool sign /fd sha256 /tr http://timestamp.digicert.com /td sha256 $f

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "*.pdb"
Source: "..\..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\docs\user-guide.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\docs\user-guide.en.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\docs\formats.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\packaging\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion

[Icons]
Name: "{group}\QTracker"; Filename: "{app}\QTracker.exe"
Name: "{autodesktop}\QTracker"; Filename: "{app}\QTracker.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\QTracker.exe"; Description: "{cm:LaunchProgram,QTracker}"; Flags: nowait postinstall skipifsilent

[Registry]
; .qtrk project file association (current user; installer upgrade overwrites same keys)
Root: HKCU; Subkey: "Software\Classes\.qtrk"; ValueType: string; ValueName: ""; ValueData: "QTracker.Project"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\QTracker.Project"; ValueType: string; ValueName: ""; ValueData: "QTracker Project"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\QTracker.Project\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\QTracker.exe,0"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\QTracker.Project\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\QTracker.exe"" ""%1"""; Flags: uninsdeletekey
; "Open with" candidate for common videos / projects without hijacking defaults
Root: HKCU; Subkey: "Software\Classes\Applications\QTracker.exe\SupportedTypes"; ValueType: string; ValueName: ".qtrk"; ValueData: ""; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Applications\QTracker.exe\SupportedTypes"; ValueType: string; ValueName: ".mp4"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\Applications\QTracker.exe\SupportedTypes"; ValueType: string; ValueName: ".avi"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\Applications\QTracker.exe\SupportedTypes"; ValueType: string; ValueName: ".mov"; ValueData: ""

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
; User configuration in %APPDATA%/%LOCALAPPDATA% is intentionally preserved on uninstall.
