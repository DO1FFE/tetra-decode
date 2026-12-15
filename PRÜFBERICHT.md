# Deutsch/Englisch – Alpha vom 23. September 2026

Diese Fassung ist eine **Alpha-Version**. Fehler und unvollständige Funktionen
sind weiterhin möglich. Sie wurde lokal erstellt und als
[GitHub-Vorabversion veröffentlicht](https://github.com/DO1FFE/tetra-decode/releases/tag/alpha-2026.09.23-de-en).

Veröffentlichter Commit: `5bfea20c9d1dc970b013d1d375490a32e2887726`.
Release-Tag: `alpha-2026.09.23-de-en`, ausdrücklich als Pre-release markiert.
Alle vier Release-Dateien wurden mit den von GitHub berechneten SHA256-Werten
abgeglichen. Die Release-Seite und die Prüfsummendatei sind ohne Anmeldung
erreichbar. Der persönliche Antwortentwurf wurde nicht versendet.

## Grundlage und Ergebnis

Grundlage ist `DO1FFE/tetra-decode`, Branch `main`, Commit
`24729947f31ceb01c2c3543a13fdaf9d876d8b40`. Das ältere ZIP aus den Downloads
wurde nach dem Vergleich durch diesen neueren Quellstand ersetzt.

Die bisherige Oberfläche war deutsch. Die neue Fassung ergänzt eine gespeicherte
Sprachwahl unter **Einstellungen → Sprache / Settings → Language**. Ein Wechsel
ändert Beschriftungen und eigene Statusmeldungen direkt. Benutzereingaben,
empfangene Rohdaten und interne Decoderzustände bleiben erhalten.

Ohne gespeicherte Sprachwahl gilt Deutsch auf deutschen Systemen, sonst Englisch.
`--language de|en` beziehungsweise `--sprache de|en` haben Vorrang.
Fenstertitel, Anwendungskopf, Installer und Dokumentation kennzeichnen die Alpha.
Der Copyright-Footer erweitert sich nach 2026 automatisch zum Jahresbereich.

## Dateien

- [Vollständiger Alpha-Installer](dist-installer/TETRA-Decode-Windows-Alpha-DE-EN-Setup.exe), 698.419.464 Byte.
- [SHA256-Prüfsumme](dist-installer/TETRA-Decode-Windows-Alpha-DE-EN-Setup.exe.sha256).
- [Portable Anwendung](dist/tetra-decode.exe), 69.904.035 Byte; externe SDR-/Decoderkomponenten werden zusätzlich benötigt.
- [Englische Anleitung](README.en.md).
- [Antwortentwurf an José](Antwort-an-José.md); nicht versendet.

Installer-SHA256:

```text
ca4e3cb6b514d471a24bc37902a87e7c92cb479db40ebf321178a32fefe69052
```

## Durchgeführte Prüfungen

- 20 automatisierte Tests erfolgreich. Abgedeckt sind Sprachpriorität,
  Formularbeschriftungen, Diagramme, Warnungen, Konfigurationsrundreise,
  laufende Scanner-/Decoderobjekte, Kalibrierungsabschluss sowie unveränderte
  Rohdaten und deren Tooltips. Die Tests verwenden isolierte Profile und
  sperren Hardwarestarts, Installationen und Netzwerkzugriffe.
- Sichtprüfung der acht Registerkarten in beiden Sprachen. Dabei gefundene
  unübersetzte Formularlabels und eine abgeschnittene Diagrammachse wurden korrigiert.
- Windows-EXE mit PyInstaller erfolgreich gebaut und tatsächlich gestartet.
  Englische Alpha-Oberfläche und direkter Wechsel auf Deutsch geprüft.
  Gespeicherter Sprachcode im getrennten Testprofil nach dem Schließen bestätigt;
  keine Ausnahme im Crashprotokoll.
- Vollständigen Installer mit Inno Setup 7.1.0 und numerischer Buildversion
  `2026.9.23.0` erfolgreich gebaut. Radioconda-Nutzlast gegen die veröffentlichte
  SHA256-Prüfsumme geprüft; Installer-Prüfsumme nach dem Build erneut berechnet.
- PowerShell-Syntax, Python-Kompilierung, Paketabhängigkeiten und `git diff --check`
  erfolgreich geprüft. Englische CLI-Hilfe ohne Empfangsstart geprüft.

Tests erneut ausführen:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
```

Ein vollständiger Installationsdurchlauf auf einem frisch eingerichteten Windows,
Funkempfang, TETRA-Dekodierung und reale Audioausgabe wurden nicht geprüft.
Externe Werkzeuge und Hilfsskripte können weiterhin ihre ursprüngliche Sprache
verwenden. Ältere Downloads enthalten diese Änderungen nicht.

## Nachprüfung zur Rückfrage: Sprachauswahl und RTL-TCP

Stand: 23. September 2026. Lesende Prüfung des veröffentlichten Alpha-Quellstands;
keine neue Empfangsfunktion implementiert.

### Sprachauswahl und Download

Der zugesandte Screenshot zeigt keine Sprachauswahl und keinen Alpha-Zusatz
im Fenstertitel. Er passt damit zur älteren Oberfläche. Eine genaue Versionsnummer
lässt sich daraus nicht ermitteln. Die Alpha definiert den Fenstertitel in
`sdr_gui.py:923–924` und die Sprachwahl rechts unmittelbar nach „Design“ in
`sdr_gui.py:4727–4740`.

Die GitHub-Veröffentlichung `alpha-2026.09.23-de-en` ist öffentlich und weiterhin
als Vorabversion markiert. Alle vier Dateien sind hochgeladen. Der direkte
Installer-Download wurde erneut mit HTTP 200 und einer Größe von 698.419.464 Byte
bestätigt. Der aktualisierte englische Antwortentwurf enthält beide Links,
die genaue Position der Sprachwahl und den Alpha-Hinweis.

### RTL-TCP: derzeit nicht unterstützt

Die Anwendung besitzt keinen RTL-TCP-Client und keine Einstellung für die
Adresse oder den Port eines solchen Empfängers. Die vorhandenen RTL-SDR-Pfade
verwenden lokale Geräte:

| Bereich | Beleg im Quellcode |
| --- | --- |
| Geräteerkennung | `sdr_gui.py:989–1025`: `rtl_test -t` |
| Frequenzscan | `sdr_gui.py:2387–2397`, `2562–2573`: `rtl_power` |
| IQ-Aufnahme und Kalibrierung | `sdr_gui.py:1168–1189`: `rtl_sdr`, optional lokaler Geräteindex `-d` |
| TETRA-Decodereingang | `sdr_gui.py:3439–3451`: `rtl_sdr`, 2.000.000 Samples/s |
| Analoger Audiopfad | `sdr_gui.py:2954–2967`: `rtl_fm` |

Die mitgelieferte `rtl_tcp.exe` ist ein Server, der IQ-Daten eines angeschlossenen
Empfängers über TCP bereitstellt. Ihre Anwesenheit ergänzt keinen Netzwerkeingang
in der GUI. Das bestätigt auch die
[Osmocom-Dokumentation zu rtl_tcp](https://github.com/osmocom/rtl-sdr/blob/master/debian/rtl_tcp.1).
Die Hilfetexte der gebündelten Werkzeuge wurden ohne Empfangsstart geprüft.

### Einschätzung einer Erweiterung

RTL-TCP ist technisch machbar. Erforderlich wären eine auswählbare Netzwerkquelle
mit gespeicherter Adresse und Port, ein Client für IQ-Daten und Steuerbefehle
(Frequenz, Abtastrate, Verstärkung und PPM) sowie die Einbindung in Scan,
Kalibrierung und Decoder. Insbesondere der bisher über `rtl_power` laufende Scan
benötigt einen geeigneten alternativen Datenpfad. Analoge Audiowiedergabe müsste
ebenfalls angepasst oder für die Netzwerkquelle ausdrücklich begrenzt werden.

Die Verbindung müsste zentral verwaltet werden, damit gleichzeitige Funktionen
nicht konkurrierend auf denselben Empfänger zugreifen. Abbruch, Zeitüberschreitungen,
Verbindungsabbrüche, Wiederverbindung und das Verwerfen alter IQ-Daten nach einem
Frequenzwechsel müssten geprüft werden. Ein Protokolltest mit einem simulierten
Server und anschließend ein End-to-End-Test mit echter Hardware wären nötig.

Diese Einschätzung beruht auf Quellcode, Werkzeug-Hilfetexten und dem
[Osmocom-Serverquellcode](https://github.com/osmocom/rtl-sdr/blob/master/src/rtl_tcp.c).
Ein praktischer RTL-TCP-Verbindungstest wurde nicht durchgeführt; eine passende
Eingangsfunktion ist in dieser Alpha nicht vorhanden.

© 2026 Erik Schauer, do1ffe@darc.de
