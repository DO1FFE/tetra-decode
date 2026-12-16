# Windows-Installationspaket

Diese deutsch-englische Fassung ist eine **Alpha-Version**.

Das Windows-Komplettpaket wird mit Inno Setup gebaut. Das deutsch-englische Alpha-Paket wird als `dist-installer/TETRA-Decode-Windows-Alpha-DE-EN-Setup.exe` bereitgestellt.

## Nativer Windows-Liveempfang

Installation und Empfang unter Windows funktionieren ohne WSL und Internetzugang. Das Programm nutzt die mitgelieferten Decoder und FFmpeg. Das Setup prüft die erforderlichen GNU-Radio-Module und installiert bei Bedarf das gebündelte Radioconda. Die Zuordnung von WinUSB zum richtigen Stick erfolgt bei Bedarf manuell mit Zadig.

Der lokale Testbau verwendet unter Debian MinGW-w64 für x86-64, die Paketheader von libosmocore-dev 1.7.0 und den entpackten Quelltext von libosmocore 1.7.0. Der Codec-Bau erwartet die bereits für das Projekt vorbereiteten ETSI-Quellen. Beide Skripte arbeiten mit temporären Kopien.

```sh
python3 scripts/windows_live_bauen.py .build/libosmocore-1.7.0 installer_payload/windows-live
python3 scripts/windows_codec_bauen.py .build/TETRA-Pruefung/codec/c-code installer_payload/windows-live
```

Der Windows-Empfänger hält den Zeittakt über bis zu 50 fehlende Bursts und sucht parallel nach den Trainingsfolgen. Die Verfahren orientieren sich an [TETRA-Kit](https://github.com/sct-wavelab/tetra-kit) und der [Phasenkorrektur von DSD-neo](https://github.com/arancormonk/dsd-neo/blob/main/include/dsd-neo/dsp/tetra_training.h). Der Code in `scripts/windows_zeittakt.c` wird beim Bauen in die temporäre Kopie eingebunden.

Für die Sprachwiedergabe werden Zeitschlitz und Nutzungskennung zusammen ausgewählt. Bei einem geteilten Rahmen muss der erste Signalisierungsblock eine gültige Prüfsumme haben. Ist der zweite Block für Sprache verfügbar, verarbeitet der Kanaldecoder diese 216 Bit und markiert die erste Hälfte als fehlend. Die Freigabe erfolgt nach erkannter unverschlüsselter Signalisierung.

Die drei Windows-Programme und die GUI müssen gemeinsam aktualisiert werden. Das letzte Füllwort der internen Kanalpipe kennzeichnet Teilrahmen und Kanalwechsel. Die Diagnose zählt je 350 Zeitschlitze erkannte und verpasste Bursts, Zeitkorrekturen und die Rückkehr zur Synchronisationssuche. Eine Zeitkorrektur kann auch bei einem erfolgreich erkannten Burst auftreten. Vor der Weitergabe sind die Rechte für die neu gebauten Programme zu prüfen.

## Sprache

Der Inno-Setup-Installer bietet beim Start **Deutsch** und **English** an.
Auch die Desktop-Verknüpfungsoption und die eigenen Fehlermeldungen des
Installers werden in der gewählten Sprache angezeigt. Die englische
[Benutzerdokumentation](README.en.md) wird mit installiert.

Die Anwendung hat eine eigene Sprachwahl neben **Erweitert**
beziehungsweise **Advanced**. Sie speichert die Auswahl.
Ohne gespeicherte Auswahl entscheidet die Systemsprache (Deutsch bei
deutscher Systemsprache, sonst Englisch). Für einen englischen Start ist
auch `tetra-decode.exe --language en` möglich. Die Installer-Sprachauswahl
überschreibt die Anwendungseinstellung nicht. Externe Programme und die
Protokolle der vorhandenen PowerShell-Hilfsskripte werden nicht übersetzt.

Die Sprachänderung setzt einen Neubau der EXE und des Installers voraus.
Die folgende Beschreibung des alternativen NSIS-Installers betrifft einen
separaten Buildweg; dessen Installationsoberfläche wird dadurch nicht
übersetzt.

## Enthaltene Komponenten

- `tetra-decode.exe`: per PyInstaller gebaute GUI mit den Python-Abhängigkeiten aus `requirements.txt`.
- RTL-SDR-Werkzeuge: `rtl_sdr.exe`, `rtl_fm.exe`, `rtl_power.exe`, `rtl_test.exe` und benötigte Laufzeitbibliotheken.
- Osmocom-TETRA: `tetra-rx.exe`, `float_to_bits.exe`, MSYS2-Laufzeitbibliotheken und das offizielle `simdemod3.py` aus `third_party/osmo-tetra`.
- Nativer Empfang mit `tetra-live.exe`, `cwin.exe`, `swin.exe` und `signalqualitaet.py`.
- FFmpeg 9.0.2 (Gyan Shared) mit den zugehörigen DLLs, Lizenz und Hinweisen. Der Paketbau prüft alle Dateien anhand von `scripts/ffmpeg.sha256`.
- Zadig: Treiberwerkzeug für WinUSB/libusb-Geräte.
- GNU Radio/Radioconda: wird als großer Installer-Payload eingebettet und während der Installation lokal installiert. Dadurch ist kein winget-, Chocolatey- oder Internet-Zugriff auf dem Zielsystem nötig.

## Build auf Windows

```powershell
Set-ExecutionPolicy Bypass -Scope Process -Force
git submodule update --init --recursive
.\scripts\build_windows_installer.ps1
```

Das Skript lädt Radioconda/GNU Radio automatisch in `installer_payload\gnuradio`, prüft vor dem Build die gesamte Nutzlast, baut `dist\tetra-decode.exe`, ruft den Inno-Setup-Compiler auf und schreibt zusätzlich `dist-installer\TETRA-Decode-Windows-Alpha-DE-EN-Setup.exe.sha256`.

Für einen Release-Build kannst du das Paket lokal oder auf einem Windows-Builder mit `.\scripts\build_windows_installer.ps1` erzeugen und den Installer anschließend als GitHub-Release-Artefakt hochladen.

## Offline-Installer lokal unter Linux bauen

Falls kein Windows/Inno-Setup-Compiler verfügbar ist, kann ein vollständiger NSIS-Offline-Installer auch unter Linux gebaut werden:

```bash
sudo apt-get install nsis
./scripts/build_windows_offline_nsis.sh
```

Das Ergebnis liegt unter `dist-installer/TETRA-Decode-Windows-Offline-Setup.exe` und enthält die App, RTL-SDR, Zadig, Osmocom-TETRA, Radioconda/GNU Radio und die nativen Decoder und FFmpeg. Die vorgefertigten Windows-Dateien müssen bereits im Paketverzeichnis liegen.

Im Installer gibt es eine Komponenten-Seite. `Desktop-Verknüpfung erstellen`
ist dort standardmäßig aktiviert und kann bei Bedarf abgewählt werden.

---

© 2026 Erik Schauer, do1ffe@darc.de
