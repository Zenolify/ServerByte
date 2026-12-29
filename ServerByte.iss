[Setup]
AppId=Zenolify.ServerByte
AppName=ServerByte
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\ServerByte
DefaultGroupName=ServerByte
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputBaseFilename=ServerByte-{#AppVersion}-Windows
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no
UninstallDisplayIcon={app}\ServerByte.exe

[Files]
Source: "{#BundleDir}\ServerByte.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#BundleDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{group}\ServerByte"; Filename: "{app}\ServerByte.exe"; WorkingDir: "{app}"
Name: "{group}\ServerByte Setup"; Filename: "{app}\ServerByte.exe"; Parameters: "--setup"; WorkingDir: "{app}"
