"""Englische Anzeige der Bedienelemente und zusammengesetzten Decodertexte."""

import re
from übersetzungen import aktuelle_sprache, anzeigetext


_TEXTE = {
    "Zeile auswählen oder doppelklicken, um die Details zu öffnen.": "Select or double-click a line to view details.",
    "Audiodetails": "Audio details",
    "Details": "Details",
    "Aufnahme starten oder abschließen. MP3 wird nach dem Abschluss erstellt.": "Start or finish recording. MP3 is created after recording ends.",
    "Sprache · Vollrahmen / Teilrahmen / ausgelassen": "Voice · full frames / half frames / skipped",
    "350 Zeitschlitze · erkannt / verpasst / korrigiert / neu synchronisiert": "350 slots · detected / missed / realigned / resynchronized",
    "Lieferpausen über 500 ms · einschließlich möglicher Funkpausen": "Delivery gaps over 500 ms · includes possible radio pauses",
    "Längste digitale Stille": "Longest digital silence",
    "Keine WSL-Messwerte verfügbar": "No WSL measurements available",
    "UDP → CODEC → WINDOWS → PCM im Wiedergabepuffer": "UDP → CODEC → WINDOWS → PCM in playback buffer",
    "Rückkehr · Messpunkt · vorherige Lieferphase (ms) · Abstand (ms)": "Resumption · Stage · Previous delivery period (ms) · Gap (ms)",
    "Gefilterter Kanal · 256 Messpunkte": "Filtered channel · 256 samples",
    "Warte auf Kanaldaten des Kanalfilters": "Waiting for channel filter data",
    "Kein laufender Empfang": "Reception stopped",
    "Kanalspektrum": "Channel spectrum",
    "Frequenz derzeit nicht wählbar": "Frequency currently unavailable",
    "Ohne PCM": "No PCM",
    "Wiederauffüllen": "Refilling",
    "Nr. · PCM-Abstand · Ohne PCM · Warteziel · Pufferziel (ms)": "No. · PCM interval · No PCM · Wait target · Buffer target (ms)",
    "Erweitert": "Advanced",
    "TETRA · Direktempfang": "TETRA · Direct reception",
    "Stick starten": "Start SDR",
    "Stick bereit": "SDR ready",
    "Bereich": "Frequency range",
    "Einzelfrequenz": "Single frequency",
    "Frequenz manuell eingeben": "Enter frequency manually",
    "Gespeicherten Netzinhaber auswählen. Starten aktiviert die gesamte Frequenz.": "Select a saved network operator. Start receives all traffic on that frequency.",
    "Bitte zuerst den SDR-Stick starten.": "Start the SDR first.",
    "Zuteilungsinhaber laut Bundesnetzagentur · 03.12.2026 · Keine Aussage zum einzelnen Nutzer": "Licence holder according to the German Federal Network Agency · 3 Dec 2026 · Does not identify individual users",
    "QPSK-Schätzung nach DSD-neo. Höhere SNR und kleinere EVM sind besser. Median der letzten Sekunde. Die CRC-Prüfungen stehen in der Diagnose.": "QPSK estimate based on DSD-neo. Higher SNR and lower EVM are better. Median over the last second. See Diagnostics for CRC checks.",
    "Kanalpegel · 6 dB je S-Stufe · ab S9 in dB. Ohne Abgleich gilt S9 = −40 dBFS.": "Channel level · 6 dB per S-unit · dB above S9. Uncalibrated S9 = −40 dBFS.",
    "S9-Referenz für den aktuellen Kanal und die feste Verstärkung einstellen": "Set the S9 reference for the current channel and fixed gain",
    "S9 automatisch messen…": "Measure S9 automatically…",
    "Manuell einstellen oder zurücksetzen…": "Set manually or reset…",
    "Automatische Tuner-Verstärkung. Beim Umschalten pausiert der Empfang kurz. Nach dem Ausschalten gilt wieder die vorherige Stufe.": "Automatic tuner gain. Switching briefly pauses reception. Turning it off restores the previous gain.",
    "Tuner-Verstärkung": "Tuner gain",
    "Manuelle Stufe statt Profilwert. Beim Umschalten pausiert der Empfang kurz. Zu viel Verstärkung kann den Empfang verschlechtern.": "Override the profile gain. Switching briefly pauses reception. Excessive gain may impair reception.",
    "Spitze = höchster digitaler Audiopegel im letzten Messintervall. Maximalpegel = höchster Wert seit Beginn des Kanalempfangs.": "Peak is the highest digital audio level in the last measurement interval. Maximum is the highest level since tuning to this channel.",
    "Pufferziel 240–440 ms. PCM-Abstand misst die Zeit zwischen Datenlieferungen bei geschätzten Aussetzern. Abrufverzug misst verspätete Audioabrufe. Treiberunterläufe meldet PortAudio separat.": "Target buffer 240–440 ms. PCM interval measures the time between deliveries at estimated dropouts. Callback delay measures late audio requests. PortAudio reports driver underruns separately.",
    "Absender und Zieladresse des Rufaufbaus. Das Ziel kann eine Gruppe sein. Eine Zuordnung zum Ton ist nicht gesichert.": "Call setup source and destination. The destination may be a group. The link to the audio is unconfirmed.",
    "Letzte zehn Rufaufbauten dieser Sitzung, neuester zuerst": "Last ten calls in this session, newest first",
    "Kennung oder Typ suchen": "Search by ID or type",
    "Fertig": "Done",
    "Auswahl aufheben": "Clear selection",
    "Frequenz": "Frequency", "Typ": "Type", "Kennung": "ID", "Netzinhaber": "Network operator",
    "Noch keine Kennung empfangen": "No IDs received yet",
    "Meldungen · nur im Arbeitsspeicher": "Messages · in memory only",
    "Alle Meldungen anzeigen": "Show all messages",
    "Rohdaten anzeigen": "Show raw data",
    "Ein Stick empfängt einen Kanal zur Zeit. Beim Wechsel entstehen Empfangslücken.": "One SDR receives one channel at a time. Switching causes brief gaps in reception.",
    "Noch keine Ausgabe auf diesem Kanal": "No audio output on this channel yet",
    "Kein Audio": "No audio",
    "Prüfe Stick und Audioausgabe …": "Checking SDR and audio output …",
    "Kein Empfang. Stick, Treiber und Belegung prüfen.": "No reception. Check the SDR and driver and whether the device is in use.",
    "Messung abgebrochen · Empfang unterbrochen": "Measurement cancelled · Reception interrupted",
    "Messung abgebrochen": "Measurement cancelled",
    "S9 automatisch messen": "Measure S9 automatically",
    "Messung abbrechen": "Cancel measurement",
    "Abgleich abgebrochen · Empfang oder Einstellung geändert": "Calibration cancelled · Reception or settings changed",
    "Abgleich abgebrochen · Pegel außerhalb des Messbereichs": "Calibration cancelled · Level out of range",
    "Pegel schwankt um mehr als 2 dB · Abgleich unverändert": "Level varies by more than 2 dB · Calibration unchanged",
    "S9-Abgleich": "S9 calibration",
    "Auswahl gilt auf allen Frequenzen. Audio ohne Kennung bleibt stumm.": "Selection applies to all frequencies. Audio without an ID stays muted.",
    "Unverschlüsseltes Audio automatisch": "Automatically play unencrypted audio",
    "Warte auf passende Meldungen …": "Waiting for matching messages …",
    "Suche nach TETRA-Kanälen …": "Searching for TETRA channels …",
    "Warte auf unverschlüsseltes Audio": "Waiting for unencrypted audio",
    "Sprachdecoder fehlt": "Voice decoder unavailable",
    "Kein Kanal bestätigt. Neue Suche in 10 Sekunden.": "No channels confirmed. Scanning again in 10 seconds.",
    "Audioausgang nicht verfügbar": "Audio output unavailable",
    "Verschlüsselungshinweis · vorsorglich stumm": "Encryption indication · Muted as a precaution",
    "Markierte Meldungsarten werden nur im Protokoll ausgeblendet.": "Selected message types are hidden only in the log.",
    "Filter aktiv · Keine sichtbaren Meldungen.": "Filter active · No visible messages.",
    "Hier erscheinen Steuerdaten und Textmeldungen.": "Signalling and text messages appear here.",
    "Warte auf weitere Audiodaten": "Waiting for more audio",
    "Kennungsfilter · stumm": "ID filter · Muted",
    "Audio stumm": "Audio muted",
    "Decoder beendet. Stick und Decoderinstallation prüfen.": "Decoder stopped. Check the SDR and decoder installation.",
    "Empfang gestoppt · Doppelklick auf eine Kennung übernimmt die Frequenz.": "Reception stopped · Double-click an ID to select its frequency.",
    "SDS-Nachrichten": "SDS messages",
    "Nur Textnachrichten": "Text messages only",
    "Verlauf löschen": "Clear history",
    "Noch keine SDS-Nachrichten": "No SDS messages yet",
    "Noch keine lesbaren Textnachrichten": "No readable text messages yet",
    "Bis zu 1.500 Einträge je Ansicht · nur im Arbeitsspeicher": "Up to 1,500 entries per view · in memory only",
    "Netzmeldungen an alle Geräte": "Network messages to all devices",
    "Empfangsbestätigungen": "Acknowledgements",
    "Funkressourcen ohne vollständige Daten": "Radio resources with incomplete data",
    "Rufsteuerung und Sprechfreigaben": "Call control and transmit grants",
    "Kurzdaten ohne lesbaren Text": "Short data without readable text",
    "Textnachrichten": "Text messages", "Sonstige Meldungen": "Other messages",
    "Kein aktueller Rufaufbau": "No current call setup",
}

# Nur von der Anwendung erzeugte Bestandteile übersetzen.
_BAUSTEINE = {
    "Signalqualität": "Signal quality", "warte auf Symbole": "waiting for symbols",
    "keine aktuellen Messwerte": "no recent measurements",
    "QPSK-Schätzung nach DSD-neo · kleinere EVM ist besser": "QPSK estimate based on DSD-neo · lower EVM is better",
    "FUNK → WINDOWS → PCM im Wiedergabepuffer": "RADIO → WINDOWS → PCM in playback buffer",
    "PCM-Pausen über 500 ms": "PCM gaps over 500 ms", "Letzte Pause": "Last gap",
    "Gespeicherte Bereichssuche nicht lesbar": "Cannot read saved range scan",
    "Gespeicherte Bereichssuche": "Saved range scan", "Frequenzen": "frequencies",
    "Bereichssuche konnte nicht gespeichert werden": "Could not save range scan",
    "Lokale Übersicht": "Local summary", "Speichern fehlgeschlagen": "Save failed",
    "Bereich oder Einzelfrequenz wählen.": "Select a range or a single frequency.",
    "Letzte Rufe": "Recent calls", "Kanalaktivität": "Channel activity",
    "Tuner automatisch": "Automatic tuner gain", "Tuner manuell": "Manual tuner gain",
    "Tuner · Profil": "Tuner · Profile", "S relativ": "Relative S", "S-Meter": "S-meter",
    "S9-Abgleich läuft": "Calibrating S9", "S9 abgeglichen": "S9 calibrated",
    "Alle Kennungen": "All IDs", "Kennungen": "IDs",
    "Rohdaten": "Raw data", "Netzinfo": "Network information", "Zugriff": "Access",
    "Ressource": "Resource", "Verschlüsselung": "Encryption",
    "Netzkennung unbekannt": "Unknown network ID", "Netzkennung": "Network ID",
    "Noch unbekannt": "Not yet known", "Inhaber unbekannt": "Unknown operator",
    "Empfangsqualität": "Reception quality", "warte auf CRC-Prüfungen": "waiting for CRC checks",
    "keine CRC-Prüfungen in 5 s": "no CRC checks in 5 s", "Empfang": "Receiving",
    "Einzelfrequenz": "Single frequency", "Kanäle": "channels",
    "Wechsel nach 30 Sekunden": "switching after 30 seconds",
    "Ausblenden": "Hide", "Digitale Stille": "Digital silence", "Spitze": "Peak",
    "Ausgegeben": "Played", "Maximalpegel": "Maximum level", "Zuletzt": "Last seen",
    "Audio bereit": "Audio ready", "Vorpuffer": "Prebuffer", "je Block": "per block",
    "Audioqualität": "Audio quality", "Bereit": "Ready", "Vorlauf": "Buffering",
    "Wiedergabe": "Playing", "Puffer": "Buffer", "Ist/Ziel": "current/target",
    "Aussetzer (geschätzt)": "Estimated dropouts", "Treiberunterläufe": "Driver underruns",
    "Überläufe": "Overruns", "Abrufverzug max.": "Max. callback delay",
    "PCM-Abstand (zuletzt/max.)": "PCM interval (last/max.)", "Eingefügte Stille": "Inserted silence",
    "Meldungen": "Messages", "Rundruf": "Broadcast", "Ruf": "Call",
    "Absender": "Sender", "Empfänger": "Recipient", "unbekannt": "unknown",
    "Neue Funkzelle": "New cell", "Vorbereitung fehlgeschlagen": "Preparation failed",
    "Netzinformation": "Network information", "Erweiterte Netzinformation": "Extended network information",
    "Wiederherstellung bestätigt": "Recovery confirmed", "Wiederherstellung fehlgeschlagen": "Recovery failed",
    "Antwort auf Kanalanfrage": "Channel request response", "Rufsignalisierung": "Call signalling",
    "Ruf wird aufgebaut": "Setting up call", "Verbindung hergestellt": "Connected",
    "Verbindung bestätigt": "Connection confirmed", "Verbindung getrennt": "Disconnected",
    "Rufinformation": "Call information", "Ruf beendet": "Call ended", "Eingehender Ruf": "Incoming call",
    "Statusmeldung": "Status message", "Senden beendet": "Transmission ended",
    "Senden fortsetzen": "Resume transmission", "Sprechfreigabe": "Transmit grant",
    "Auf Sprechfreigabe warten": "Waiting for transmit grant", "Senden unterbrochen": "Transmission interrupted",
    "Ruf wiederherstellen": "Restore call", "Kurznachricht": "Short message", "Zusatzdienst": "Supplementary service",
    "Anrufer": "Caller", "Sprechfreigabe für": "Transmit grant for", "alle Geräte": "all devices",
    "Empfangsbestätigung": "Acknowledgement", "Datenblock ohne Inhalt": "Empty data block",
    "Netzsteuerung": "Network control", "Rufsteuerung": "Call control", "Mobilität": "Mobility",
    "Anmeldung oder Mobilitätsverwaltung": "Registration or mobility management",
    "Paketdaten": "Packet data", "Netzverwaltung": "Network management", "Testdaten": "Test data",
    "Steuerdaten": "Control data", "Verkehrskanal belegt": "Traffic channel busy",
    "Verschlüsselungsstatus nicht offen": "Encryption status not clear",
    "Beginn einer mehrteiligen Meldung": "Start of multipart message", "Funkressource": "Radio resource",
    "Datenblock fehlt oder ist unvollständig": "Missing or incomplete data block",
    "Unvollständiger Datenblock": "Incomplete data block", "Steuer- oder Teildaten": "Control or partial data",
    "Kurzdaten von SSI": "Short data from SSI", "Kurznachricht von SSI": "Short message from SSI",
    "Kurznachricht mit unbekanntem Adressformat": "Short message with unknown address format",
    "Unvollständige Kurznachricht": "Incomplete short message", "Längenangabe fehlt": "Missing length",
    "unvollständig": "incomplete", "Bit Anwendungsdaten": "bits of application data",
    "Bit Nutzdaten": "payload bits", "Bit": "bits", "Protokoll": "Protocol",
    "kein lesbarer Text": "no readable text", "möglicher Text": "possible text",
    "LIP-Kurzpositionsbericht": "LIP short location report", "anwendungsspezifisch": "application-specific",
    "Referenz": "Reference", "Restbits": "Remaining bits", "Kopf": "Header", "Variante": "Variant",
    "Abweichende Länge": "Unexpected length", "Format unbestätigt": "Unconfirmed format",
    "Bytes 6–12 alle null": "Bytes 6–12 all zero", "Bytes 6–8 und 9–11 identisch": "Bytes 6–8 and 9–11 identical",
    "Daten": "Data", "mögliche Folge-Nr.": "possible sequence number",
    "00 20 am selben Ziel vor höchstens 3 s": "00 20 at the same destination within the last 3 s",
    "Bytes 6–8 wie bei 8A am selben Ziel innerhalb von 15 s": "Bytes 6–8 match 8A at the same destination within 15 s",
}

_MUSTER = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(_BAUSTEINE, key=len, reverse=True))) + r")(?!\w)")


def direkttext(text):
    """Übersetzt Anzeigeelemente, ohne eingebettete Nachrichten oder Pfade zu ändern."""
    text = str(text)
    if aktuelle_sprache() == "de":
        return text
    if text in _TEXTE:
        return _TEXTE[text]
    if "\n" in text:
        return "\n".join(direkttext(zeile) for zeile in text.split("\n"))
    if "„" in text and "“" in text:
        davor, _, rest = text.partition("„")
        inhalt, _, danach = rest.rpartition("“")
        return direkttext(davor) + "“" + inhalt + "”" + direkttext(danach)
    pfad = re.search(r" · (?=(?:[A-Za-z]:[\\/]|/))", text)
    if pfad:
        return direkttext(text[:pfad.start()]) + text[pfad.start():]
    if text.startswith("Kennungen · "):
        text = text.replace(" von ", " of ")
    text = re.sub(r" an (?=alle Geräte|(?:SSI|USSI|SMI) \d)", " to ", text)
    englisch = _MUSTER.sub(lambda fund: _BAUSTEINE[fund[0]], text)
    englisch = re.sub(r"(?<=\d),(?=\d)", ".", englisch)
    return englisch if englisch != text else anzeigetext(text)


# © 2026 Erik Schauer, do1ffe@darc.de
