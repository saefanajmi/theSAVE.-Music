; ---------------------------------------------------------------------------
;  theSAVE. Music : skrip installer (Inno Setup 6.7 atau lebih baru)
;  Publisher : Saef Media Publication
;  Dikompilasi oleh build_windows.bat:
;     ISCC.exe /DAppVersion=0.1.0 /DAppVersionNumeric=0.1.0.0 installer\theSAVE.iss
;  Syarat: folder ..\dist\theSAVE (hasil PyInstaller) dan ..\assets\theSAVE.ico sudah ada.
; ---------------------------------------------------------------------------
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef AppVersionNumeric
  #define AppVersionNumeric "0.0.0.0"
#endif
#define AppName      "theSAVE"
#define AppPublisher "Saef Media Publication"
#define AppExeName   "theSAVE.exe"

[Setup]
; ID tetap: jangan diubah agar pembaruan berikutnya menimpa instalasi lama (bukan menginstal ganda).
AppId={{C2BAD395-892D-4594-A2B0-1AD0F919EB88}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppCopyright=Copyright (C) {#GetDateTimeString('yyyy', '', '')} {#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExeName}
SetupIconFile=..\assets\theSAVE.ico
OutputDir=..\release
OutputBaseFilename=theSAVE-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
; Tampilan gelap senada aplikasi (butuh Inno Setup 6.7+).
WizardStyle=modern dark hidebevels
WizardSizePercent=120
WizardBackColor=#0c0c0f
WizardImageFile=images\wizard_side.png
WizardSmallImageFile=images\wizard_logo.png
WizardImageBackColor=#101014
WizardSmallImageBackColor=#0c0c0f
DisableWelcomePage=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Pengguna memilih: untuk dirinya saja (tanpa admin) atau untuk semua pengguna.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersionNumeric}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} Setup
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersionNumeric}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
#if FileExists(CompilerPath + "Languages\Indonesian.isl")
Name: "indonesian"; MessagesFile: "compiler:Languages\Indonesian.isl"
#endif

[Messages]
english.WelcomeLabel1=Welcome to theSAVE. Music
english.WelcomeLabel2=Your music library, your sound.%n%nSetup will install [name/ver] on your computer.
#if FileExists(CompilerPath + "Languages\Indonesian.isl")
indonesian.WelcomeLabel1=Selamat datang di theSAVE. Music
indonesian.WelcomeLabel2=Pustaka musik Anda, suara Anda.%n%n[name/ver] akan dipasang di komputer Anda.
#endif

[Tasks]
; Shortcut desktop dicentang secara bawaan; pengguna bisa mematikannya di wizard.
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
Source: "..\dist\theSAVE\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Code]
// Data pengguna (pustaka, cache sampul, log) ada di profil pengguna dan TIDAK ikut terhapus otomatis.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{%USERPROFILE}\.thesave_studio');
    if DirExists(DataDir) then
      if MsgBox('Hapus juga data pengguna (pustaka musik, cache sampul, log)?' + #13#10 + #13#10 + DataDir,
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
