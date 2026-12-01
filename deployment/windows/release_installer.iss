; Build through build_release.ps1 with an explicitly supplied payload and launcher.
#ifndef PayloadDir
  #error PayloadDir must be supplied
#endif
#ifndef LauncherDir
  #error LauncherDir must be supplied
#endif
#ifndef ReleaseVersion
  #error ReleaseVersion must be supplied
#endif
[Setup]
AppId=EYRES-AI-{#ReleaseVersion}
AppName=EYRES AI Inspection Platform
AppVersion={#ReleaseVersion}
DefaultDirName={localappdata}\Programs\EYRES\{#ReleaseVersion}
DefaultGroupName=EYRES AI
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
UsePreviousAppDir=no
RestartApplications=no
CloseApplications=yes
OutputBaseFilename=EYRES_Setup_{#ReleaseVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\EYRES.exe
[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#LauncherDir}\EYRES.exe"; DestDir: "{app}"; Flags: ignoreversion
[Icons]
Name: "{autoprograms}\EYRES AI {#ReleaseVersion}"; Filename: "{app}\EYRES.exe"; WorkingDir: "{app}"
; No silent installation of Python, MongoDB, drivers, SDKs or .env.
; No automatic launch or runtime-data deletion on uninstall.
