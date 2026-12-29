#define MyAppName "Audiotext"
#define MyAppVersion "1.3.1"
#define MyAppPublisher "Mikhail Zuev"
#define MyAppExeName "Audiotext.exe"

[Setup]
AppId={{CBFF29AC-D13D-49A3-80FD-581B87B974CF}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\release
OutputBaseFilename=Audiotext_Setup_{#MyAppVersion}
SetupIconFile=..\resources\Audiotext.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
LicenseFile=..\LICENSE
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
ChangesAssociations=no
VersionInfoVersion={#MyAppVersion}.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=Установщик Audiotext
VersionInfoCopyright=© 2026 Mikhail Zuev

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Дополнительные значки:"; Flags: unchecked

[Files]
Source: "..\dist\Audiotext\Audiotext.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\Audiotext\LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\Audiotext\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\Audiotext\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\dist\Audiotext\runtime\cuda\*.dll"; DestDir: "{app}\runtime\cuda"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\dist\Audiotext\runtime\cuda\README.txt"; DestDir: "{app}\runtime\cuda"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\dist\Audiotext\runtime\cuda\runtime-manifest.json"; DestDir: "{app}\runtime\cuda"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\dist\Audiotext\runtime\licenses\*.txt"; DestDir: "{app}\runtime\licenses"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Запустить {#MyAppName}"; Flags: nowait postinstall skipifsilent
