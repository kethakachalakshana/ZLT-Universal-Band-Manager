[Setup]
AppId={{8F3B9C12-4D7A-4E2B-9A15-6C2E8F1D3A77}
AppName=ZLT Universal Band Manager
AppVersion=2.0
AppPublisher=Kethaka Chalakshana
DefaultDirName={autopf}\ZLT Band Manager
DefaultGroupName=ZLT Band Manager
DisableDirPage=no
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=installer_output
OutputBaseFilename=ZLT_Band_Manager_v2_Setup
SetupIconFile=app.ico
UninstallDisplayIcon={app}\ZLT_Band_Manager_v2.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Files]
Source: "dist\ZLT_Band_Manager_v2.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\ZLT Band Manager"; Filename: "{app}\ZLT_Band_Manager_v2.exe"
Name: "{autodesktop}\ZLT Band Manager"; Filename: "{app}\ZLT_Band_Manager_v2.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ZLT_Band_Manager_v2.exe"; Description: "Launch ZLT Universal Band Manager"; Flags: nowait postinstall skipifsilent