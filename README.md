# TETRA Decode

[Windows-Download und Anleitung](https://tetra.do1ffe.de/) · Stick starten, Einzelfrequenz oder Bereich wählen und auf **Starten** klicken. Nur für den berechtigten Empfang verwenden.

[English documentation](README.en.md)

Diese deutsch-englische Fassung ist eine **Alpha-Version**.

Dieses Repository enthält eine einfache PyQt5-Anwendung, die demonstriert, wie man mit einem SDR (z.B. RTL-SDR, HackRF, LimeSDR) im Bereich von 380 bis 430 MHz nach Signalen sucht. Die stärkste Frequenz wird automatisch ausgewählt und über externe Werkzeuge wie `rtl_power` und `rtl_fm` zu Audio demoduliert. Außerdem sind die osmocom-tetra-Programme (`receiver1`, `demod_float` oder `float_to_bits`, `tetra-rx`) eingebunden, um unverschlüsselte TETRA-Kontrollkanäle zu dekodieren.

Die grafische Oberfläche zeigt ein Echtzeit-Spektrum, bietet Start- und Stopp-Steuerung und gibt den empfangenen Ton über PyAudio wieder.

Zusätzliche Funktionen umfassen einen Scheduler für automatische Scan- und Dekodierzyklen, eine Anzeige von Zell-Informationen mit CSV-Export, einfache Paketstatistiken, Telegram-Benachrichtigungen bei Aktivität, Audioaufnahmen und Spektrum-Screenshots. In den Einstellungen kann zwischen einem hellen und einem dunklen Design gewählt werden.

## Werkzeuge im Direktempfang

Oben stehen die Designs **System**, **Hell** und **Dunkel** zur Wahl. **Kompakt** schafft mehr Platz für Kennungen und Meldungen. Mit **Audiodetails** bzw. **Audio** lassen sich die technischen Werte einblenden.

Die Kurve zeigt 60 Sekunden SNR. Die farbige Bewertung ist ein Richtwert für die Signalqualität. **Sync** zählt erkannte Zeitschlitze im letzten Messfenster. Die Felder 1 bis 4 markieren kürzlich erkannte Sprachrahmen. Grau bedeutet, dass in den letzten 0,8 Sekunden keine Sprache beobachtet wurde. Datenverkehr kann trotzdem stattfinden. Der Audiopegel zeigt die digitale Spitze im letzten Messintervall.

Klicke zum Sortieren auf einen Spaltenkopf. **Tabelle filtern** durchsucht alle Spalten, ohne die Audioauswahl zu ändern. Frische Kennungen sind drei Sekunden lang markiert. Ein Doppelklick auf eine Meldung öffnet **Details**. Mit **Rohdaten anzeigen** siehst du zusätzlich die ursprüngliche Decoderzeile.

**Kanalspektrum** öffnet ein eigenes Fenster mit Autopegel, Glättung und Wasserfall. Der GNU-Radio-Kanalfilter liefert 256 Messpunkte um die Empfangsfrequenz. Dafür muss der Stick den Kanal nicht verlassen. Ohne Messdaten bleibt das Diagramm leer. Ein Doppelklick oder die Übernahme eines Favoriten wechselt zur Einzelfrequenz und unterbricht einen laufenden Empfang kurz. Die Liste der Kennungen bleibt erhalten.

Unter **Aufnahmen → Auto-MP3 bei unverschlüsselter Sprache (Direktempfang)** lässt sich die standardmäßig ausgeschaltete Automatik aktivieren. Sie benötigt FFmpeg und speichert freigegebene Sprachdaten in **TetraVoice** im Benutzerordner. Nach zwei Sekunden ohne Sprachdaten, bei Kanalwechsel oder Stopp endet die Datei. FFmpeg schreibt direkt in eine temporäre MP3-Datei. Es gibt keine WAV-Zwischendatei und bei Fehlern keine WAV-Ersatzaufnahme. Manuelle Aufnahmen haben Vorrang. Mindestdauer und Speichergrenzen gelten auch hier.

**TS 1–4** öffnet im Windows-Direktempfang den Mischer für alle vier Zeitschlitze derselben Frequenz. Wähle Automatik, einen festen Zeitschlitz oder „Alle mischen“. Gib bevorzugte SSI durch Kommas getrennt ein, höchste Priorität zuerst. Nur explizite Zuordnungen zur Nutzungskennung aus den letzten zehn Sekunden zählen. Ohne Treffer bevorzugt die Automatik den laufenden hörbaren Kanal. Der Pfeil zeigt die Auswahl vor dem Hauptregler. Bei uneindeutigen Verschlüsselungshinweisen bleibt die gesamte Ausgabe vorsorglich gesperrt.

Jeder freigegebene Sprachkanal erhält bei aktiver Aufnahme eine eigene MP3-Datei mit TS-Nummer. Wiedergabeauswahl, Stummschalter und alle Lautstärkeregler wirken ausschließlich auf den Lautsprecher. Die Aufzeichnung nutzt immer den unveränderten Decoderpegel (100 %), auch bei 0 % Wiedergabe.

**Aufnehmen** schaltet die Aufnahme des freigegebenen Decoder-Audios ein und aus. Beim Empfangsstopp wird der Haken zurückgesetzt. **Aufnahmen** öffnet die gemeinsamen Dateiregeln einschließlich MP3. **Favoriten** nutzt dieselben Einträge wie der erweiterte Modus.

**Signalqualität** zeigt beim Windows-Liveempfang den geschätzten Signal-Rausch-Abstand (SNR) und die relative Abweichung der Symbole von ihrer idealen Lage (EVM). Höhere SNR und kleinere EVM sind günstiger. Die Anzeige verwendet den Median der letzten Sekunde. Die Schätzung folgt dem [QPSK-Verfahren von DSD-neo](https://github.com/arancormonk/dsd-neo/blob/a828d7abdd56cb041d795c9312cebd6b811aebe2/src/io/radio/rtl_view_rings.cpp) mit [TETRA-Bandbreitenkorrektur](https://github.com/arancormonk/dsd-neo/blob/a828d7abdd56cb041d795c9312cebd6b811aebe2/src/dsp/snr_bias.cpp). Auch Rauschen kann Messwerte liefern. Die Diagnose zeigt zusätzlich die CRC-Prüfungen erkannter Blöcke und die Extremwerte der letzten 30 Sekunden.

**Diagnose** trennt die geschätzte Stille beim Leerlaufen des Puffers von der Wartezeit beim Wiederauffüllen. Die letzten 30 erkannten Lücken des Audiopuffers erscheinen mit Lieferabstand und Pufferziel. Die CRC-Anzeige bezieht sich nur auf das angegebene Zeitfenster. Der Windows-Direktempfang mit 40-ms-Blöcken startet mit 320 ms statt 240 ms Vorlauf.

## Spektrum, Favoriten und Aufnahmen

Unter **Erweitert → Spektrum** markiert ein Klick einen Messpunkt. Strg + Klick wählt die stärkste Spitze in der Nähe. Ein Doppelklick übernimmt die Frequenz und beendet den Scan. Das Mausrad zoomt, die mittlere Maustaste setzt den Ausschnitt zurück. Mit Rechtsklick speicherst du einen Favoriten. **Favoriten** verwaltet Namen und importiert oder exportiert JSON-Dateien. Beim Import bleiben vorhandene Namen erhalten.

**Autopegel** passt die vertikale Skala und die Wasserfallfarben an. Ausschalten hält den Bereich fest. **Glätten** beeinflusst nur die Kurve. Der Wasserfall zeigt bis zu 90 Läufe, die neuesten oben. **Diagnose** zeigt Rohwertstatistik und jeweils bis zu 150 Mess- und Aufnahmeereignisse und kann sie als Text speichern.

**Aufnahmen** legt die Regeln für künftig gestartete MP3-Aufnahmen fest. Mit **Aufnehmen** startest und beendest du die Aufnahme. Der rote Knopf zeigt das Format und die Dauer der aufgenommenen Audiodaten. „Wartet“ bedeutet, dass die Aufnahme vorgemerkt ist. Nach Abschluss wird die MP3-Datei umbenannt. Alle Filter und Grenzen sind zunächst aus. Digitale Stille bedeutet ausschließlich Nullwerte. Eine Mindestdauer verwirft auch kürzere Aufnahmen mit Ton. Der Windows-Offline-Installer enthält FFmpeg mit libmp3lame für die MP3-Aufnahme.

Aktivierte Alters- und Speichergrenzen löschen nach Aufnahmeende ältere Dateien mit dem neuen Namensschema `voice_TS1_TD_` bis `voice_TS4_TD_`, `voice_TD_` oder `rec_TD_` dauerhaft. WAV und MP3 zählen zusammen je Ordner. Die aktuelle Aufnahme bleibt auch bei Überschreitung erhalten. Frühere Dateinamen bleiben unberührt.

## Sprache: Deutsch und Englisch

Oben rechts neben **Erweitert** kannst du zwischen **Deutsch** und
**English** wechseln. Die Auswahl wird in `~/.tetra_gui_config.json`
gespeichert. Ohne gespeicherte Auswahl startet die Oberfläche bei deutscher
Systemsprache auf Deutsch, ansonsten auf Englisch.

Die Sprache lässt sich auch beim Start festlegen:

```powershell
.\tetra-decode.exe --language en
.\tetra-decode.exe --sprache de
```

Beim Start aus dem Quellcode gilt entsprechend
`python sdr_gui.py --language en`. Der Inno-Setup-Installer
`TETRA-Decode-Windows-Alpha-DE-EN-Setup.exe` bietet ebenfalls Deutsch und Englisch an.
Die Sprache des Installers und die gespeicherte Sprache der Anwendung werden
getrennt gewählt. Ausgaben externer Decoder und Installationsskripte behalten
ihre ursprüngliche Sprache.

Diese Sprachunterstützung gehört zum aktuellen Quellstand und zu daraus neu
gebauten Paketen; ältere EXE-Dateien werden durch eine Quellcodeänderung nicht
aktualisiert.

## Programm starten

Das Programm startest du mit:

```bash
python sdr_gui.py
python sdr_gui.py --cli
```

Externe SDR-Werkzeuge sowie die osmocom-tetra-Binärdateien müssen installiert und im Systempfad verfügbar sein.
Die offiziellen Osmocom-TETRA-Quellen sind als Submodule unter
`third_party/osmo-tetra` eingebunden; `scripts/ensure_osmocom_tetra.sh` baut
daraus lokale Tools.

Dieses Repository bindet die offiziellen Osmocom-TETRA-Quellen zusätzlich als
Git-Submodule unter `third_party/osmo-tetra` ein. Nach dem Klonen mit
Submodulen kannst du die lokalen Decoder-Werkzeuge aus der Quelle bauen:

```bash
git submodule update --init --recursive
./scripts/ensure_osmocom_tetra.sh
```

Unter Windows enthält der Offline-Installer die nativen Decoder und ihre Laufzeitbibliotheken. Installation und Betrieb benötigen kein WSL.

Eine portable Windows-EXE liegt im Repo als `tetra-decode.exe`. Sie enthält die
Python-GUI-Abhängigkeiten. SDR-/Osmocom-Tools werden vom Windows-Installer als
Payload eingerichtet.

### Windows-Komplettpaket

Der komplette Windows-Installer liegt unter `dist-installer` und installiert
die App, RTL-SDR, Zadig, die gebündelten nativen Osmocom-TETRA-Binaries
(`tetra-rx.exe`, `float_to_bits.exe`), Radioconda/GNU Radio und das
native Windows-Audio-Backend sowie FFmpeg mit MP3-Unterstützung. Am Zielrechner ist kein Internetzugriff erforderlich.
Details zum reproduzierbaren Windows-Build stehen in `WINDOWS_INSTALLER.md`.

## Funktionen

- **Frequenzscan** – `rtl_power` durchsucht einen wählbaren Bereich und wählt automatisch das stärkste Signal aus.
- **Live-Spektrum** – das Spektrum wird während des Scans kontinuierlich dargestellt.
- **Audio-Demodulation** – `rtl_fm` demoduliert die gewählte Frequenz und PyAudio spielt den Ton ab. Eine anpassbare AGC hält die Lautstärke stabil.
- **TETRA-Dekodierung** – `receiver1`, `demod_float` oder `float_to_bits` sowie `tetra-rx` dekodieren unverschlüsselte Kontrollkanäle. Die Ausgabe erscheint in einem eigenen Tab und kann per Regex gefiltert werden.
- **Sprechgruppen** – erkannte Sprechgruppen-IDs werden gezählt, mit Zeitstempel gespeichert und lassen sich gezielt auswählen, sodass nur relevante Gruppen in der Ausgabe erscheinen.
- **Automatische Dekodierung nach Scan** – auf Wunsch startet die TETRA-Dekodierung direkt nach einem Scanvorgang.
- **Aktivitätserkennung** – Pegelüberwachung signalisiert Aktivität und kann optional Telegram-Benachrichtigungen senden. Erkanntes wird als MP3 aufgezeichnet.
- **Zell-Informationen** – Dekodierte Cell-IDs, LAC, MCC/MNC und die genutzte Frequenz werden in einer Tabelle gespeichert und lassen sich als CSV exportieren.
- **Paketstatistiken** – Ein Balkendiagramm zeigt die empfangenen TETRA-Pakettypen.
- **Scheduler** – Automatische Scan- und Dekodierzyklen laufen periodisch mit konfigurierbarem Intervall.
- **Spektrum-Screenshots** – Das aktuell angezeigte Spektrum kann als PNG gespeichert werden.
- **Manueller Frequenzmodus** – die automatische Frequenzwahl kann gesperrt werden, um eine fixe Frequenz beizubehalten.
- **Designauswahl** – Zwischen hellem und dunklem Modus umschalten.
- **Konfiguration und Gerätauswahl** – Erkannte SDR-Geräte und die meisten Einstellungen werden in `~/.tetra_gui_config.json` abgelegt.
- **Setup-Assistent** – Prüft benötigte Tools und Python-Module und installiert sie bei Bedarf.
- **PPM-Korrektur** – Einstellbarer PPM-Wert für RTL-SDR wird an alle SDR-Werkzeuge übergeben.

## Einrichtung

Unter Linux installierst du alle benötigten Pakete bequem über `setup.sh`. Das Skript erkennt automatisch gängige Paketmanager (APT, DNF, Pacman, Zypper), installiert die benötigten Bibliotheken und baut die osmocom-tetra-Werkzeuge bei Bedarf direkt aus den Quellen:

```bash
./setup.sh
```

Falls du einzelne Komponenten später nachrüsten musst, führt `install.sh` eine kompakte Prüfung aus und installiert fehlende RTL-SDR- oder osmocom-tetra-Werkzeuge sowie die Python-Abhängigkeiten automatisch nach:

```bash
./install.sh
```

### Hinweis zu Python-Abhängigkeiten (PEP 668)

Einige Distributionen blockieren systemweite `pip install`-Aufrufe (Fehler: `externally-managed-environment`). Verwende deshalb entweder die Installationsskripte (`setup.sh`/`install.sh`) oder eine virtuelle Umgebung:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### Hinweis zu PyAudio (Linux)

Wenn die Installation von `pyaudio` mit der Fehlermeldung `portaudio.h: No such file or directory` abbricht, fehlen die PortAudio-Entwicklungsheaders. Installiere sie je nach Distribution (z. B. `portaudio19-dev` unter APT bzw. `portaudio-devel` unter DNF/Zypper oder `portaudio` unter Pacman) und starte danach `install.sh` erneut.

### Hinweis zu PyQt5 (Linux)

Falls beim Start die Meldung `ImportError: libgthread-2.0.so.0: cannot open shared object file` erscheint, fehlt die GLib-Laufzeitbibliothek. Installiere sie über den Paketmanager (z. B. `libglib2.0-0` unter APT, `glib2` unter DNF/Zypper/Pacman) und starte das Programm danach erneut.

Unter Windows nutzt du bevorzugt den Offline-Installer aus dem GitHub-Release.
Er bringt die Anwendung, RTL-SDR, Zadig, Osmocom-TETRA und Radioconda/GNU Radio
mit und richtet die benötigten Pfade automatisch ein. `setup.ps1` und
`install.ps1` bleiben nur als Entwickler-/Fallback-Skripte im Repository.

### PowerShell-Fehler wegen Ausführungsrichtlinie

Wenn PowerShell meldet, dass das Skript nicht digital signiert ist, kannst du es für die aktuelle Sitzung freigeben oder die Dateien entsperren:

```powershell
Set-ExecutionPolicy Bypass -Scope Process -Force
Unblock-File -Path .\setup.ps1, .\install.ps1
.\setup.ps1
```

Alternativ kannst du das Skript direkt mit einer temporären Richtlinie starten:

```powershell
PowerShell -ExecutionPolicy Bypass -File .\setup.ps1
```
---

# TETRA Decode (Deutsch)

Dieses Repository enthält eine einfache PyQt5-Anwendung, die demonstriert, wie man mit einem SDR (z.B. RTL-SDR, HackRF, LimeSDR) zwischen 380 und 430 MHz scannt. Die stärkste Frequenz wird automatisch ausgewählt und über externe Kommandozeilenwerkzeuge wie `rtl_power` und `rtl_fm` zu Audio demoduliert. Außerdem integriert sie die osmocom-tetra-Werkzeuge (`receiver1`, `demod_float` oder `float_to_bits`, `tetra-rx`), um unverschlüsselte TETRA-Kontrollinformationen zu dekodieren.

Die grafische Oberfläche zeigt ein Echtzeit-Spektrum, bietet Start-/Stopp-Steuerung und spielt empfangenes Audio über PyAudio ab.

Zusätzliche Funktionen umfassen einen Scheduler für automatische Scan-/Dekodierzyklen, eine Anzeige von Zellinformationen mit CSV-Export, einfache Paketstatistiken, Telegram-Benachrichtigungen bei Aktivität, Audioaufnahmen und Spektrum-Screenshots. In den Einstellungen kann ein helles oder dunkles Design ausgewählt werden.

Das Programm startest du mit:

```bash
python sdr_gui.py
python sdr_gui.py --cli
```

Externe SDR-Werkzeuge sowie die osmocom-tetra-Binärdateien müssen installiert und im Systempfad verfügbar sein.

## Einrichtung

Unter Linux kannst du `setup.sh` ausführen. Das Hilfsskript erkennt gängige Paketmanager (APT, DNF, Pacman, Zypper), installiert alle benötigten Entwicklungs-Header und baut bei Bedarf die osmocom-tetra-Suite aus den Quellen, bevor es die Python-Abhängigkeiten installiert:

```bash
./setup.sh
```

Unter Windows nutzt du bevorzugt den Offline-Installer aus dem GitHub-Release.
Er installiert alle benötigten Zusatzkomponenten lokal mit, damit die Anwendung
direkt nach der Installation startbereit ist. `setup.ps1` und `install.ps1`
bleiben nur als Entwickler-/Fallback-Skripte erhalten.

Für Live-Audio nutzt Windows die mitgelieferten Programme `tetra-live.exe`, `cwin.exe` und `swin.exe`. Bei einem Verschlüsselungshinweis bleibt die Wiedergabe vorsorglich stumm.

## Funktionen

- **Frequenzscan** – nutzt `rtl_power`, um einen wählbaren Bereich abzusuchen. Das stärkste Signal wird automatisch für die weitere Verarbeitung ausgewählt.
- **Echtzeit-Spektrum** – das Spektrum wird während des Scans kontinuierlich dargestellt.
- **Audio-Demodulation** – `rtl_fm` demoduliert die gewählte Frequenz, PyAudio spielt das Audio ab. Eine anpassbare AGC hält die Lautstärke stabil.
- **TETRA-Dekodierung** – integriert `receiver1`, `demod_float` oder `float_to_bits` sowie `tetra-rx`, um Kontrollkanäle, Netzinfos und Sprechgruppen zu dekodieren. Mit gebautem Audio-Backend werden unverschlüsselte Sprach-Bursts live als PCM wiedergegeben.
- **Aktivitätserkennung** – Audio-Pegelüberwachung zeigt Aktivität an und kann optional Telegram-Benachrichtigungen senden. Erkannte Aktivität wird als MP3 aufgezeichnet.
- **Zellinformationen** – dekodierte Cell-IDs, LAC, MCC/MNC und die genutzte Frequenz werden in einer Tabelle gespeichert und können als CSV exportiert werden.
- **Paketstatistiken** – zeigt ein Balkendiagramm der empfangenen TETRA-Pakettypen.
- **Scheduler** – automatische Scan- und Dekodierzyklen laufen periodisch mit konfigurierbarem Intervall.
- **Spektrum-Snapshots** – speichert das aktuell angezeigte Spektrum als PNG-Datei.
- **Designauswahl** – Wechsel zwischen hellem und dunklem Modus.
- **Konfiguration und Gerätauswahl** – erkannte SDR-Geräte und die meisten Einstellungen werden in `~/.tetra_gui_config.json` gespeichert.
- **Setup-Assistent** – prüft benötigte Tools und Python-Module und installiert sie bei Bedarf.
- **PPM-Korrektur** – einstellbarer RTL-SDR-PPM-Wert, der an alle SDR-Befehle übergeben wird.

## Windows-EXE

Eine vorgebaute portable EXE liegt als `tetra-decode.exe` im Repo. Um sie neu
zu bauen, kannst du [PyInstaller](https://www.pyinstaller.org/) verwenden.
Installiere zunächst Python 3 zusammen mit den Abhängigkeiten:

```bash
pip install -r requirements.txt
pip install pyinstaller
```

Anschließend erzeugt folgender Befehl eine portable EXE-Datei:

```bash
pyinstaller --onefile --windowed --icon tetra-decode.ico --add-data "VERSION:." --name tetra-decode sdr_gui.py
```

Die Datei `tetra-decode.exe` findest du danach im Ordner `dist`.

---

© 2026 Erik Schauer, do1ffe@darc.de
