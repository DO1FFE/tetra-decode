"""Lesbare TETRA-Meldungen nach ETSI EN 300 392-2, Abschnitte 14 und 29."""

import re
import time
from collections import deque


_NETZ = ("Neue Funkzelle", "Vorbereitung fehlgeschlagen", "Netzinformation",
         "Erweiterte Netzinformation", "Wiederherstellung bestätigt",
         "Wiederherstellung fehlgeschlagen", "Antwort auf Kanalanfrage")
_RUF = ("Rufsignalisierung", "Ruf wird aufgebaut", "Verbindung hergestellt",
        "Verbindung bestätigt", "Verbindung getrennt", "Rufinformation",
        "Ruf beendet", "Eingehender Ruf", "Statusmeldung", "Senden beendet",
        "Senden fortsetzen", "Sprechfreigabe", "Auf Sprechfreigabe warten",
        "Senden unterbrochen", "Ruf wiederherstellen", "Kurznachricht", "Zusatzdienst")
_GSM = ("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ"
        " !\"#¤%&'()*+,-./0123456789:;<=>?"
        "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§"
        "¿abcdefghijklmnopqrstuvwxyzäöñüà")
_ERWEITERT = {10: "\n", 20: "^", 40: "{", 41: "}", 47: "\\", 60: "[",
              61: "~", 62: "]", 64: "|", 101: "€"}


def _gsm_text(daten):
    paket = int.from_bytes(daten, "little")
    zeichen = []
    erweitert = False
    for index in range(len(daten) * 8 // 7):
        nummer = (paket >> (7 * index)) & 127
        if erweitert:
            if nummer not in _ERWEITERT:
                return ""
            zeichen.append(_ERWEITERT[nummer])
            erweitert = False
        elif nummer == 27:
            erweitert = True
        else:
            zeichen.append(_GSM[nummer])
    return "" if erweitert else "".join(zeichen).rstrip("\r")


def _text(daten):
    if len(daten) < 3 or daten[0] not in (2, 9, 130, 137):
        return ""
    transport = daten[0] >= 128
    if transport:
        # Nur SDS-TRANSFER ohne optionale Weiterleitungsadresse.
        if len(daten) < 5 or daten[1] & 0xF1:
            return ""
        daten = daten[3:]
    else:
        daten = daten[1:]
    if daten[0] & 128 and not transport:
        return ""
    kodierung = daten[0] & 127
    inhalt = daten[4:] if daten[0] & 128 else daten[1:]
    try:
        if kodierung == 0:
            text = _gsm_text(inhalt)
        elif 1 <= kodierung <= 13:
            nummer = kodierung if kodierung <= 10 else kodierung + 2
            text = inhalt.decode(f"iso8859_{nummer}")
        elif kodierung == 26:
            text = inhalt.decode("utf-16-be")
        else:
            return ""
    except UnicodeError:
        return ""
    text = " ".join(text.split())
    return text if text.isprintable() else ""


class Telegrammfolgen:
    """Kurzer Verlauf pro Empfangssitzung, ausschließlich für Zeitvergleiche."""

    def __init__(self):
        self.verlauf = deque(maxlen=512)

    def prüfen(self, schlüssel, daten):
        jetzt = time.monotonic()
        while self.verlauf and jetzt - self.verlauf[0][0] > 15:
            self.verlauf.popleft()
        if daten[3] == 0x08 or (daten[3] == 0x10 and daten[4] not in (0x8A, 0x94, 0x9E)):
            return ""
        typ = daten[3] if daten[3] == 0x20 else daten[4]
        if typ in (0x20, 0x8A):
            self.verlauf.append((jetzt, schlüssel, typ, daten[5:8]))
            return ""
        for zeit, partner, vorher, feld in reversed(self.verlauf):
            if partner != schlüssel:
                continue
            if typ == 0x9E and vorher == 0x20 and jetzt - zeit <= 3:
                return "00 20 am selben Ziel vor höchstens 3 s"
            if typ == 0x94 and vorher == 0x8A and feld == daten[5:8]:
                return "Bytes 6–8 wie bei 8A am selben Ziel innerhalb von 15 s"
        return ""


def _telegrammfelder(daten, vergleich=None):
    """Beobachtete Varianten, keine verbindliche Herstellerdefinition."""
    if len(daten) < 4 or daten[0] not in (0x44, 0x45, 0x4B) or daten[2] != 0:
        return ""
    variante = daten[3]
    erwartet = {0x20: 5, 0x10: 13, 0x08: 12}.get(variante)
    if erwartet is None:
        return ""
    if daten[1] != len(daten) or len(daten) != erwartet:
        return "Abweichende Länge · Format unbestätigt"
    felder = [f"Kopf {daten[0]:02X}", f"{len(daten)} Byte", f"Variante 00 {variante:02X}"]
    if variante != 0x20:
        felder.append(f"Byte 5: {daten[4]:02X}")
        ende = -1 if variante == 0x10 else len(daten)
        def hexwert(block):
            return block.hex(" ").upper()

        if variante == 0x10 and daten[4] == 0x9E and not any(daten[5:12]):
            felder.append("Bytes 6–12 alle null")
        elif variante == 0x10 and daten[4] == 0x8A and daten[5:8] == daten[8:11]:
            felder.append(f"Bytes 6–8 und 9–11 identisch ({hexwert(daten[5:8])}) · Byte 12: {daten[11]:02X}")
        elif variante == 0x10 and daten[4] in (0x8A, 0x94):
            felder.append(f"Bytes 6–8: {hexwert(daten[5:8])} · Bytes 9–12: {hexwert(daten[8:12])}")
        else:
            felder.append(f"Daten {hexwert(daten[5:ende])}")
    if vergleich:
        hinweis = vergleich(daten)
        if hinweis:
            felder.append(hinweis)
    if variante in (0x10, 0x20):
        felder.append(f"mögliche Folge-Nr. {daten[-1]} (0x{daten[-1]:02X})")
    return " · ".join(felder)


def _protokoll_64(bits, vergleich=None):
    """Anwendungsspezifisch nach ETSI EN 300 392-2, Tabelle 439."""
    titel = f"Protokoll 64 · {len(bits)} Bit Nutzdaten"
    if not bits:
        return titel
    anzahl, rest = divmod(len(bits), 8)
    daten = bytes(int(bits[i:i+8], 2) for i in range(0, anzahl * 8, 8))
    if not rest:
        felder = _telegrammfelder(daten, vergleich)
        if felder:
            return f"{titel} · {felder} · Hex {daten.hex(' ').upper()}"
        try:
            text = daten.decode("utf-8")
        except UnicodeDecodeError:
            pass
        else:
            if text.isprintable() and sum(z.isalpha() for z in text) >= 4:
                return f"{titel} · möglicher Text „{text}“"
    ausgabe = f"Hex {daten.hex(' ').upper()}" if daten else ""
    if rest:
        ausgabe += (" · " if daten else "") + f"Restbits {bits[-rest:]}"
    return f"{titel} · {ausgabe}"


def _kurznachricht(bits, vergleich=None):
    # D-SDS-DATA, nach dem Protokoll- und Meldungstyp.
    if len(bits) < 2 or bits[:2] not in ("01", "10"):
        return "Kurznachricht mit unbekanntem Adressformat"
    position = 26 if bits[:2] == "01" else 50
    if len(bits) < position + 2:
        return "Unvollständige Kurznachricht"
    absender = int(bits[2:26], 2)
    art = int(bits[position:position + 2], 2)
    titel = f"Kurzdaten von SSI {absender}"
    if art != 3:
        return f"{titel} · {16 << art} Bit Anwendungsdaten"
    if len(bits) < position + 13:
        return f"{titel} · Längenangabe fehlt"
    länge = int(bits[position + 2:position + 13], 2)
    nutzdaten = bits[position + 13:position + 13 + länge]
    if len(nutzdaten) != länge:
        return f"{titel} · unvollständig"
    if nutzdaten.startswith("01000000"):
        def abgleichen(daten):
            return vergleich(bits[:position], daten) if vergleich else ""
        return f"{titel} · {_protokoll_64(nutzdaten[8:], abgleichen)}"
    if länge < 8:
        return f"{titel} · {länge} Bit Anwendungsdaten"
    protokoll = int(nutzdaten[:8], 2)
    if protokoll == 10 and länge == 84 and nutzdaten[8:10] == "00":
        return f"{titel} · Protokoll 10 · LIP-Kurzpositionsbericht · 84 Bit Anwendungsdaten"
    if protokoll == 192:
        kopf = f"{titel} · Protokoll 192 · anwendungsspezifisch"
        if länge >= 24 and nutzdaten[8:12] == "0000":
            referenz = int(nutzdaten[16:24], 2)
            kopf += f" · SDS-TRANSFER · Referenz {referenz}"
            if nutzdaten[15] == "0":
                return f"{kopf} · {länge - 24} Bit Nutzdaten"
        return f"{kopf} · {länge} Bit Anwendungsdaten"
    if länge % 8:
        return f"{titel} · Protokoll {protokoll} · {länge} Bit Anwendungsdaten"
    daten = int(nutzdaten, 2).to_bytes(länge // 8, "big")
    text = _text(daten)
    if text:
        return f"Kurznachricht von SSI {absender} · „{text}“"
    return f"{titel} · Protokoll {daten[0]} · kein lesbarer Text"


def _teilnehmer(bits, aufbau):
    """Optionale Teilnehmeradresse aus D-SETUP oder D-TX GRANTED/INTERRUPT."""
    pos = 35 if aufbau else 19
    if bits[pos:pos+1] != "1":
        return None
    pos += 1
    for länge in ((6, 24) if aufbau else (6,)):
        if pos >= len(bits):
            return None
        pos += 1 + (länge if bits[pos] == "1" else 0)
    if bits[pos:pos+1] != "1":
        return None
    art = bits[pos+1:pos+3]
    pos += 3
    if art not in ("01", "10") or len(bits) < pos + (48 if art == "10" else 24):
        return None
    ssi = int(bits[pos:pos+24], 2)
    return ssi if 0 < ssi < 16777215 else None


class Rufanzeige:
    """Aktuelle Rufsignalisierung eines Kanals. PCM enthält keine Ruf-ID."""

    def __init__(self):
        self.rufe = {}
        self.verlauf = deque(maxlen=10)

    def _bereinigen(self, jetzt):
        for ruf, (zeit, _, _) in list(self.rufe.items()):
            if jetzt - zeit >= 5:
                del self.rufe[ruf]

    def erfassen(self, typ, bits, ziel=None):
        if len(bits) < 14 or typ not in (4, 6, 7, 9, 11, 13):
            return ""
        ruf = int(bits[:14], 2)
        if typ in (4, 6, 9):
            self.rufe.pop(ruf, None)
            return ""
        jetzt = time.monotonic()
        self._bereinigen(jetzt)
        aufbau = typ == 7
        if not aufbau and (bits[14:16] not in ("00", "11") or bits[17:19] != "00"):
            self.rufe.pop(ruf, None)
            return ""
        ssi = _teilnehmer(bits, aufbau)
        rolle = "Anrufer" if aufbau else "Sprechfreigabe für"
        if aufbau:
            empfänger = "unbekannt"
            if ziel and ziel[0] == "SSI" and 0 < int(ziel[1]) <= 16777215:
                empfänger = "alle Geräte" if int(ziel[1]) == 16777215 else f"SSI {ziel[1]}"
            vorher = self.rufe.get(ruf)
            if vorher is None or vorher[1:] != (ssi, empfänger):
                quelle = f"SSI {ssi}" if ssi else "unbekannt"
                self.verlauf.appendleft(
                    f"{time.strftime('%H:%M:%S')} · Ruf {ruf} · Absender {quelle} → Empfänger {empfänger}")
            self.rufe[ruf] = (jetzt, ssi, empfänger)
        elif ruf in self.rufe:
            # Eine Sprechfreigabe ändert den ursprünglichen Rufabsender nicht.
            _, absender, empfänger = self.rufe[ruf]
            self.rufe[ruf] = (jetzt, absender, empfänger)
        return f" · {rolle} SSI {ssi} · Ruf {ruf}" if ssi else ""

    def text(self):
        self._bereinigen(time.monotonic())
        if not self.rufe:
            return "Kein aktueller Rufaufbau"
        zeilen = []
        for ruf, (_, ssi, ziel) in sorted(self.rufe.items()):
            quelle = f"SSI {ssi}" if ssi else "unbekannt"
            zeilen.append(f"Ruf {ruf} · Absender {quelle} → Empfänger {ziel}")
        return "\n".join(zeilen)


def _inhalt(bits, vergleich=None, rufanzeige=None, ziel=None):
    if len(bits) < 4:
        return "Unvollständiger Datenblock"
    rahmen = int(bits[:4], 2)
    if rahmen > 7:
        return "Steuer- oder Teildaten"
    beginn = (6, 5, 4, 5)[rahmen % 4]
    daten = bits[beginn:-32] if rahmen >= 4 else bits[beginn:]
    if len(daten) < 3:
        return "Empfangsbestätigung" if rahmen % 4 == 3 else "Datenblock ohne Inhalt"
    if daten.startswith("101") and len(daten) >= 6:
        typ = int(daten[3:6], 2)
        return _NETZ[typ] if typ < len(_NETZ) else "Netzsteuerung"
    if daten.startswith("010") and len(daten) >= 8:
        typ = int(daten[3:8], 2)
        if typ == 15:
            return _kurznachricht(daten[8:], vergleich)
        if rufanzeige and typ < len(_RUF):
            return _RUF[typ] + rufanzeige.erfassen(typ, daten[8:], ziel)
        return _RUF[typ] if typ < len(_RUF) else "Rufsteuerung"
    return {"001": "Anmeldung oder Mobilitätsverwaltung", "100": "Paketdaten",
            "110": "Netzverwaltung", "111": "Testdaten"}.get(daten[:3], "Steuerdaten")


def meldungstext(zeile, folgen=None, frequenz=None, rufanzeige=None):
    if "RESOURCE" not in zeile:
        if "ACCESS-ASSIGN" in zeile and "Traffic" in zeile:
            return "Verkehrskanal belegt"
        return re.sub(r"[01]{32,}", "…", zeile.strip())
    ziel = re.search(r"Addr=(SSI|USSI|SMI)(?:\s*\+[^()]*)?\((\d+)", zeile)
    adressat = ""
    if ziel:
        art, wert = ziel.groups()
        adressat = " an alle Geräte" if (art, wert) == ("SSI", "16777215") else f" an {art} {wert}"
    if not re.search(r"\bEncr=0\b", zeile):
        return "Verschlüsselungsstatus nicht offen" + adressat
    länge = re.search(r"\bl2_len=(\d{1,5})\b", zeile)
    block = re.search(r":\s*([01]+)\s*$", zeile)
    if "len_field=-1" in zeile:
        return "Beginn einer mehrteiligen Meldung" + adressat
    if not länge or not block or len(block[1]) != int(länge[1]):
        return "Funkressource" + adressat + " · Datenblock fehlt oder ist unvollständig"
    def vergleichen(quelle, daten):
        return folgen.prüfen((frequenz, ziel.groups(), quelle), daten)

    vergleich = vergleichen if folgen and ziel and frequenz is not None else None
    return _inhalt(block[1], vergleich, rufanzeige if "CRC=0" not in zeile else None,
                   ziel.groups() if ziel else None) + adressat + f" · {länge[1]} Bit"


MELDUNGSARTEN = {
    "netz": "Netzmeldungen an alle Geräte",
    "quittung": "Empfangsbestätigungen",
    "verkehr": "Verkehrskanal belegt",
    "ressource": "Funkressourcen ohne vollständige Daten",
    "ruf": "Rufsteuerung und Sprechfreigaben",
    "kurzdaten": "Kurzdaten ohne lesbaren Text",
    "text": "Textnachrichten",
    "sonstige": "Sonstige Meldungen",
}


def meldungsart(text, typ):
    """Nur den Meldungskopf prüfen, damit Nachrichtentexte keinen Filter auslösen."""
    if text.startswith(("Netzinformation an alle Geräte ·", "Erweiterte Netzinformation an alle Geräte ·")):
        return "netz"
    if text.startswith("Empfangsbestätigung"):
        return "quittung"
    if text == "Verkehrskanal belegt":
        return "verkehr"
    if text.startswith("Funkressource"):
        return "ressource"
    if text.startswith(("Kurzdaten", "Unvollständige Kurznachricht", "Kurznachricht mit")):
        return "kurzdaten"
    if text.startswith("Kurznachricht von") or typ == "SDS":
        return "text"
    if typ == "Rufsteuerung" or text.startswith(_RUF):
        return "ruf"
    return "sonstige"


# © 2026 Erik Schauer, do1ffe@darc.de
