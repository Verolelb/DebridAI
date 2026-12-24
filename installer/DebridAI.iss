; Inno Setup script for DebridAI (Windows installer).
; Build with ..\Build_Installer.bat (needs Inno Setup 6: https://jrsoftware.org/isinfo.php).
; Output: ..\dist_installer\DebridAI-Setup-<version>.exe

#define MyAppName "DebridAI"
#define MyAppVersion "1.0.52"
#define MyAppPublisher "DebridAI"
#define MyAppURL "https://github.com/Verolelb/DebridAI"
#define MyAppExeName "DebridAI.exe"

[Setup]
AppId={{8F0E6B0E-4D6A-4C3B-9E36-2C9D3F6B7A11}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={autopf}\DebridAI
DefaultGroupName=DebridAI
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist_installer
OutputBaseFilename=DebridAI-Setup-{#MyAppVersion}
SetupIconFile=..\studio\assets\debridai.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; Inno Setup 6.7+ active RedirectionGuard par defaut et le transmet a
; l'application lancee a la fin de l'installation. Ce blocage des jonctions
; NTFS (error 448) empeche uv d'installer le moteur Qwen3-TTS et le Python
; du moteur de demarrer.
#if Ver >= EncodeVer(6, 7, 0)
RedirectionGuard=no
#endif
LicenseFile=..\LICENSE
VersionInfoVersion=1.0.52.0
VersionInfoDescription=DebridAI Setup
VersionInfoProductName=DebridAI
VersionInfoProductVersion=1.0.52

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"; InfoBeforeFile: "before_en.txt"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"; InfoBeforeFile: "before_fr.txt"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"; InfoBeforeFile: "before_es.txt"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\DebridAI-Portable-{#MyAppVersion}.exe"; DestDir: "{app}"; DestName: "DebridAI.exe"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\studio\assets\debridai.png"; DestDir: "{app}\studio\assets"; Flags: ignoreversion
Source: "..\models\README.md"; DestDir: "{app}\models"; Flags: ignoreversion
Source: "..\llama-prism\README.md"; DestDir: "{app}\llama-prism"; Flags: ignoreversion

[Dirs]
Name: "{app}\studio\data"
Name: "{app}\models"
Name: "{app}\llama-prism"

[Icons]
Name: "{autoprograms}\DebridAI"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Comment: "DebridAI - local LLM chat and coding agent"
Name: "{autoprograms}\DebridAI - Models folder"; Filename: "{app}\models"; Comment: "Put your .gguf models here"
Name: "{autoprograms}\DebridAI - llama-server folder"; Filename: "{app}\llama-prism"; Comment: "Put llama-server.exe and its DLLs here"
Name: "{autodesktop}\DebridAI"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon; Comment: "DebridAI - local LLM chat and coding agent"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,DebridAI}"; Flags: nowait postinstall skipifsilent runasoriginaluser

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  { L'exe est un lanceur PyInstaller avec un processus enfant : le mecanisme
    standard ne l'arrete pas toujours. On ferme l'application nous-memes :
    fermeture propre, puis forcage si un processus reste apres quelques secondes. }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM DebridAI.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(4000);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM DebridAI.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(500);
  Result := '';
end;
