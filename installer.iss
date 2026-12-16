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
#ifexist "dist\tetra-decode.exe"
#define AppExeSource "dist\tetra-decode.exe"
#else
#ifexist "dist\sdr_gui.exe"
#define AppExeSource "dist\sdr_gui.exe"
#else
#define AppExeSource "tetra-decode.exe"
#endif
#endif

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
Compression=lzma2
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
german.WslReparatur=Eine Linux-Distribution ist registriert, aber der Starttest ist fehlgeschlagen. Falls WSL deaktiviert ist, kann Windows es jetzt ohne weitere Distribution einrichten. Dies benötigt eventuell Internet und einen Neustart. WSL-Einrichtung versuchen?
english.WslReparatur=A Linux distribution is registered but the startup check failed. If WSL is disabled, Windows can set it up without adding another distribution. Internet access and a restart may be required. Try setting up WSL?
german.WslHinweis=Starte Windows bei Bedarf neu und prüfe die vorhandene Standarddistribution mit „wsl“. Falls der Start weiterhin scheitert, prüfe „wsl --status“ und die Linux-Einrichtung.
english.WslHinweis=Restart Windows if needed and check your existing default distribution with “wsl”. If startup still fails, check “wsl --status” and your Linux setup.
german.WslPruefung=Linux-Umgebung für die Audioausgabe wird geprüft …
english.WslPruefung=Checking the Linux environment for audio playback …
german.WslFrage=Für die Audioausgabe fehlt eine eingerichtete Linux-Distribution. Jetzt Debian herunterladen und bei Bedarf das Windows-Subsystem für Linux (WSL) aktivieren?%n%nDafür sind Internetzugang und eventuell Administratorrechte sowie ein Neustart erforderlich. Bei „Nein“ wird TETRA Decode ohne WSL-Einrichtung installiert.
english.WslFrage=Audio playback needs a configured Linux distribution. Download Debian and enable Windows Subsystem for Linux (WSL) if needed?%n%nThis requires internet access and may require administrator privileges and a restart. Choose No to finish installing TETRA Decode without setting up WSL.
german.WslFertig=Die Einrichtung wurde angestoßen. Starte Windows bei Bedarf neu. Öffne anschließend Debian im Startmenü und richte dein Linux-Benutzerkonto ein. Starte danach TETRA Decode erneut.
english.WslFertig=Setup has been initiated. Restart Windows if required. Then open Debian from the Start menu and create your Linux user account. Restart TETRA Decode afterwards.
german.WslFehler=WSL konnte nicht automatisch eingerichtet werden. Prüfe Windows Update und führe in einer PowerShell mit Administratorrechten „wsl --install -d Debian“ aus. Die Programminstallation wird fortgesetzt.
english.WslFehler=Automatic WSL setup failed. Check Windows Update and run “wsl --install -d Debian” in an administrator PowerShell. Application setup will continue.
german.WslPrueffehler=Die Linux-Umgebung konnte nicht bestätigt werden. Prüfe mit „wsl -l -v“ die Standarddistribution und starte sie einmal mit „wsl“. Für Audio werden Bash und wslpath benötigt. Es wurde keine zusätzliche Distribution installiert.
english.WslPrueffehler=Could not verify the Linux environment. Check the default distribution with “wsl -l -v” and launch it once with “wsl”. Audio requires Bash and wslpath. No additional distribution was installed.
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
Source: "requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "setup.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "install.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "scripts\*"; DestDir: "{app}\scripts"; Excludes: "__pycache__\*,*.pyc"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "patches\*"; DestDir: "{app}\patches"; Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "third_party\osmo-tetra\*"; DestDir: "{app}\third_party\osmo-tetra"; Excludes: ".git,.git\*,__pycache__\*,*.pyc"; Flags: ignoreversion recursesubdirs createallsubdirs
#if FileExists("installer_payload\windows-live\tetra-live.exe")
#define WindowsLive
Source: "installer_payload\windows-live\tetra-live.exe"; DestDir: "{app}\windows-live"; Flags: ignoreversion
Source: "installer_payload\windows-live\cwin.exe"; DestDir: "{app}\windows-live"; Flags: ignoreversion
Source: "installer_payload\windows-live\swin.exe"; DestDir: "{app}\windows-live"; Flags: ignoreversion
#else
Source: "installer_payload\wsl-audio-backend\tools\*"; DestDir: "{app}\tools"; Flags: ignoreversion recursesubdirs createallsubdirs
#endif
Source: "installer_payload\wsl-audio-backend\README.txt"; DestDir: "{app}\licenses\wsl-audio-backend"; Flags: ignoreversion
Source: "installer_payload\wsl-audio-backend\licenses\*"; DestDir: "{app}\licenses\wsl-audio-backend"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "installer_payload\rtl-sdr\x64\*"; DestDir: "{commonappdata}\tetra-decode\rtl-sdr\x64"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "installer_payload\osmocom-tetra\*"; DestDir: "{commonappdata}\tetra-decode\osmocom-tetra"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "installer_payload\zadig\zadig.exe"; DestDir: "{commonappdata}\tetra-decode\zadig"; Flags: ignoreversion
Source: "installer_payload\gnuradio\*"; DestDir: "{commonappdata}\tetra-decode\gnuradio"; Flags: ignoreversion recursesubdirs createallsubdirs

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
procedure WslEinrichten();
var
  Ergebnis: Integer;
  Parameter: String;
begin
  if WizardSilent then Exit;
  WizardForm.StatusLabel.Caption := CustomMessage('WslPruefung');
  Parameter := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
    ExpandConstant('{app}\scripts\wsl_pruefen.ps1') + '"';
  if not ExecAsOriginalUser(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    Parameter, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Ergebnis) then
    Ergebnis := 20;
  Log(Format('WSL-Prüfung: %d', [Ergebnis]));
  if Ergebnis = 0 then Exit;
  if Ergebnis = 30 then begin
    if MsgBox(CustomMessage('WslReparatur'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then begin
      if not Exec(ExpandConstant('{sys}\wsl.exe'), '--install --no-distribution',
        ExpandConstant('{sys}'), SW_SHOW, ewWaitUntilTerminated, Ergebnis) then
        Ergebnis := -1;
      Log(Format('WSL-Aktivierung: %d', [Ergebnis]));
      if (Ergebnis = 0) or (Ergebnis = 3010) then
        MsgBox(CustomMessage('WslHinweis'), mbInformation, MB_OK)
      else
        MsgBox(CustomMessage('WslPrueffehler'), mbInformation, MB_OK);
    end;
    Exit;
  end;
  if Ergebnis <> 10 then begin
    MsgBox(CustomMessage('WslPrueffehler'), mbInformation, MB_OK);
    Exit;
  end;
  if MsgBox(CustomMessage('WslFrage'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) <> IDYES then
    Exit;
  { Der ursprüngliche Benutzer kann über einen 32-Bit-Hilfsprozess gestartet werden. }
  Parameter := '-NoProfile -NonInteractive -Command "' +
    '$wsl = if ([Environment]::Is64BitProcess) { ''{0}\System32\wsl.exe'' } else { ''{0}\Sysnative\wsl.exe'' }; ' +
    '& $wsl --install -d Debian --no-launch; if ($null -eq $LASTEXITCODE) { exit 1 }; exit $LASTEXITCODE"';
  StringChangeEx(Parameter, '{0}', ExpandConstant('{win}'), True);
  if not ExecAsOriginalUser(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Parameter,
    ExpandConstant('{app}'), SW_SHOW, ewWaitUntilTerminated, Ergebnis) then begin
    Log(Format('Startfehler der WSL-Einrichtung: %d', [Ergebnis]));
    Ergebnis := -1;
  end;
  Log(Format('WSL-Installation: %d', [Ergebnis]));
  if (Ergebnis = 0) or (Ergebnis = 3010) then
    MsgBox(CustomMessage('WslFertig'), mbInformation, MB_OK)
  else
    MsgBox(CustomMessage('WslFehler'), mbError, MB_OK);
end;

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
#ifndef WindowsLive
    WslEinrichten();
#endif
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
