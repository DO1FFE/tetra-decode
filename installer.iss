; Inno-Setup-Skript für das komplette TETRA-Decode-Windows-Paket.

#define AppName "TETRA Decode"
#ifndef AppVersion
#define Versionsdatei FileOpen("VERSION")
#define AppVersion FileRead(Versionsdatei)
#expr FileClose(Versionsdatei)
#endif
#define AppPublisher "Erik Schauer"
#define AppExeName "tetra-decode.exe"
#define Erstellungsjahr "2026"
#define AktuellesJahr GetDateTimeString('yyyy')
#if AktuellesJahr == Erstellungsjahr
#define CopyrightJahre Erstellungsjahr
#else
#define CopyrightJahre Erstellungsjahr + " - " + AktuellesJahr
#endif
#define AppExeSource "dist\tetra-decode.exe"

[Setup]
AppId={{C5E7D93E-9C2B-4B47-9A3B-54E7CBEF9B1B}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} - Alpha
AppPublisher={#AppPublisher}
AppCopyright=© {#CopyrightJahre} Erik Schauer, do1ffe@darc.de
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=dist-installer
OutputBaseFilename=TETRA-Decode-Windows-Alpha-DE-EN-Setup
Compression=zip/5
SolidCompression=yes
WizardStyle=modern
SetupIconFile=tetra-decode.ico
UninstallDisplayIcon={app}\tetra-funkmast.ico
WizardSmallImageFile=setup-bilder\kopf.bmp
WizardImageFile=setup-bilder\seite.bmp
WizardImageStretch=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
ChangesEnvironment=yes
CloseApplications=yes
RestartApplications=no
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} Windows-Komplettpaket - Alpha
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}
VersionInfoVersion={#AppVersion}
VersionInfoCopyright=© {#CopyrightJahre} Erik Schauer, do1ffe@darc.de
ShowLanguageDialog=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Messages]
BeveledLabel=© {#CopyrightJahre} Erik Schauer, do1ffe@darc.de

[CustomMessages]
english.Desktopsymbol=Create a desktop shortcut
german.Desktopsymbol=Desktop-Verknüpfung erstellen
english.WeitereSymbole=Additional shortcuts:
german.WeitereSymbole=Zusätzliche Symbole:
english.ZadigTreiber=Zadig (RTL-SDR driver)
german.ZadigTreiber=Zadig (RTL-SDR Treiber)
english.LaufzeitEinrichten=Setting up bundled runtime components...
german.LaufzeitEinrichten=Gebündelte Laufzeitkomponenten werden eingerichtet...
english.NachinstallationStartfehler=Windows post-installation could not be started.
german.NachinstallationStartfehler=Die Windows-Nachinstallation konnte nicht gestartet werden.
english.NachinstallationFehler=Windows post-installation finished with errors. See %ProgramData%\tetra-decode\windows-postinstall.log for details.
german.NachinstallationFehler=Die Windows-Nachinstallation wurde mit Fehlern beendet. Details stehen in %ProgramData%\tetra-decode\windows-postinstall.log.

[Tasks]
Name: "desktopicon"; Description: "{cm:Desktopsymbol}"; GroupDescription: "{cm:WeitereSymbole}"; Flags: checkedonce

[Files]
Source: "tetra-decode.ico"; DestDir: "{app}"; DestName: "tetra-funkmast.ico"; Flags: ignoreversion
Source: "{#AppExeSource}"; DestDir: "{app}"; DestName: "{#AppExeName}"; Flags: ignoreversion
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "README.en.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "scripts\windows_postinstall.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "scripts\ensure_gnuradio_windows.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "scripts\signalqualitaet.py"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "third_party\osmo-tetra\*"; DestDir: "{app}\third_party\osmo-tetra"; Excludes: ".git,.git\*,__pycache__\*,*.pyc"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "installer_payload\windows-live\tetra-live.exe"; DestDir: "{app}\windows-live"; Flags: ignoreversion
Source: "installer_payload\windows-live\cwin.exe"; DestDir: "{app}\windows-live"; Flags: ignoreversion
Source: "installer_payload\windows-live\swin.exe"; DestDir: "{app}\windows-live"; Flags: ignoreversion
Source: "installer_payload\ffmpeg\LICENSE"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion
Source: "installer_payload\ffmpeg\README.txt"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion
Source: "installer_payload\ffmpeg\avcodec-63.dll"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion
Source: "installer_payload\ffmpeg\avdevice-63.dll"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion
Source: "installer_payload\ffmpeg\avfilter-12.dll"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion
Source: "installer_payload\ffmpeg\avformat-63.dll"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion
Source: "installer_payload\ffmpeg\avutil-61.dll"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion
Source: "installer_payload\ffmpeg\ffmpeg.exe"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion
Source: "installer_payload\ffmpeg\swresample-7.dll"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion
Source: "installer_payload\ffmpeg\swscale-10.dll"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion
Source: "installer_payload\wsl-audio-backend\licenses\*"; DestDir: "{app}\licenses\decoder"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "installer_payload\rtl-sdr\x64\*"; DestDir: "{commonappdata}\tetra-decode\rtl-sdr\x64"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "installer_payload\osmocom-tetra\*"; DestDir: "{commonappdata}\tetra-decode\osmocom-tetra"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "installer_payload\zadig\zadig.exe"; DestDir: "{commonappdata}\tetra-decode\zadig"; Flags: ignoreversion
Source: "installer_payload\gnuradio\radioconda-*-Windows-x86_64.exe"; DestDir: "{commonappdata}\tetra-decode\gnuradio"; Flags: ignoreversion nocompression
Source: "installer_payload\gnuradio\radioconda-*-Windows-x86_64.exe.sha256"; DestDir: "{commonappdata}\tetra-decode\gnuradio"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\tetra-funkmast.ico"; AppUserModelID: "ErikSchauer.TETRADecode"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\tetra-funkmast.ico"; AppUserModelID: "ErikSchauer.TETRADecode"; Tasks: desktopicon
Name: "{autoprograms}\{cm:ZadigTreiber}"; Filename: "{commonappdata}\tetra-decode\zadig\zadig.exe"

[Registry]
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{commonappdata}\tetra-decode\rtl-sdr\x64"; Check: NeedsAddPath(ExpandConstant('{commonappdata}\tetra-decode\rtl-sdr\x64')); Flags: preservestringtype
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{commonappdata}\tetra-decode\osmocom-tetra"; Check: NeedsAddPath(ExpandConstant('{commonappdata}\tetra-decode\osmocom-tetra')); Flags: preservestringtype
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{commonappdata}\tetra-decode\zadig"; Check: NeedsAddPath(ExpandConstant('{commonappdata}\tetra-decode\zadig')); Flags: preservestringtype

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Code]
function PostInstallParameters(): string;
begin
  Result := '-NoProfile -ExecutionPolicy Bypass -File "' +
    ExpandConstant('{app}\scripts\windows_postinstall.ps1') +
    '" -InstallGnuRadio -RequireBundledGnuRadio';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then begin
    WizardForm.StatusLabel.Caption := CustomMessage('LaufzeitEinrichten');
    if not Exec('powershell.exe', PostInstallParameters(), '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then begin
      RaiseException(CustomMessage('NachinstallationStartfehler'));
    end;
    if ResultCode <> 0 then begin
      RaiseException(CustomMessage('NachinstallationFehler'));
    end;
  end;
end;

function NeedsAddPath(Path: string): Boolean;
var
  CurrentPath: string;
begin
  if not RegQueryStringValue(
    HKLM,
    'SYSTEM\CurrentControlSet\Control\Session Manager\Environment',
    'Path',
    CurrentPath
  ) then begin
    CurrentPath := '';
  end;

  Result := Pos(';' + Uppercase(Path) + ';', ';' + Uppercase(CurrentPath) + ';') = 0;
end;

// © 2026 Erik Schauer, do1ffe@darc.de
