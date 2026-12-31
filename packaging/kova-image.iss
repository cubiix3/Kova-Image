; Per-user installer. Build it with scripts\installer.ps1.
#ifndef StageDir
  #error StageDir is not defined. Use scripts\installer.ps1.
#endif
#ifndef AppVersion
  #error AppVersion is not defined. Use scripts\installer.ps1.
#endif

#define AppName "Kova Image"
#define RepositoryUrl "https://github.com/cubiix3/Kova-Image"

[Setup]
; Never change the AppId: a new value would install a second copy beside the old one.
AppId={{6E2F5A17-4D3B-4A9E-9C2B-0F7A1D8C5E34}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Kova Contributors
AppPublisherURL={#RepositoryUrl}
AppSupportURL={#RepositoryUrl}/issues
AppUpdatesURL={#RepositoryUrl}/releases
VersionInfoVersion={#AppVersion}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\kova-image.exe
LicenseFile={#StageDir}\LICENSE
OutputBaseFilename=Kova-Image-{#AppVersion}-x64-setup
SetupIconFile={#SourcePath}\..\assets\kova.ico
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
german.Associations=In "Öffnen mit" anbieten (Windows behält deine bisherigen Standard-Apps)
english.Associations=Offer in "Open with" (Windows keeps your current default apps)
german.Thumbnails=Vorschaubilder im Explorer für weitere Formate (WebP, AVIF, HEIC, SVG, RAW, TGA, DDS ...)
english.Thumbnails=Explorer thumbnails for more formats (WebP, AVIF, HEIC, SVG, RAW, TGA, DDS ...)

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
Name: "associations"; Description: "{cm:Associations}"; Flags: unchecked
Name: "thumbnails"; Description: "{cm:Thumbnails}"

[InstallDelete]
; Files of version 0.x that the current layout no longer uses.
Type: files; Name: "{app}\*.dll"
Type: files; Name: "{app}\Cargo.lock"
Type: files; Name: "{app}\RUNNING.txt"
Type: files; Name: "{app}\SECURITY.md"
Type: filesandordirs; Name: "{app}\codecs"
Type: filesandordirs; Name: "{app}\assets"
Type: filesandordirs; Name: "{app}\docs"
Type: filesandordirs; Name: "{app}\decoder-sources"
Type: filesandordirs; Name: "{app}\third-party-licenses"

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Excludes: "kova_thumbnails.dll,\codecs\*"; Flags: ignoreversion recursesubdirs
; Explorer can hold these for a while after the last thumbnail.
Source: "{#StageDir}\kova_thumbnails.dll"; DestDir: "{app}"; Flags: ignoreversion restartreplace uninsrestartdelete
Source: "{#StageDir}\codecs\*"; DestDir: "{app}\codecs"; Flags: ignoreversion restartreplace uninsrestartdelete

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\kova-image.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\kova-image.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\kova-image.exe"; Parameters: "--register-file-associations"; Flags: runhidden; Tasks: associations
Filename: "{app}\kova-image.exe"; Parameters: "--register-thumbnails"; Flags: runhidden; Tasks: thumbnails
Filename: "{app}\kova-image.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\kova-image.exe"; Parameters: "--unregister-thumbnails"; RunOnceId: "KovaImageThumbnails"; Flags: runhidden
Filename: "{app}\kova-image.exe"; Parameters: "--unregister-menu"; RunOnceId: "KovaImageMenu"; Flags: runhidden
Filename: "{app}\kova-image.exe"; Parameters: "--unregister-file-associations"; RunOnceId: "KovaImageAssociations"; Flags: runhidden

[UninstallDelete]
Type: dirifempty; Name: "{app}\codecs"
Type: dirifempty; Name: "{app}"
