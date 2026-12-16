"""Vier unabhängige Empfangspuffer und eine gemeinsame Lautsprecherausgabe."""

import os
import re
import threading
import time
import numpy as np
from audiopuffer import Audiopuffer
from aufnahmeverwaltung import Sprachaufnahme, ffmpeg_pfad


class Platzverlauf:
    """Je Frequenz nur den letzten Zeitpunkt pro Nutzungsart im RAM behalten."""

    def __init__(self):
        self.sperre = threading.Lock()
        self.zeiten = [{} for _ in range(4)]
        self.platz = None

    def neuer_empfang(self):
        # Bei Rückkehr keine Aktivität des vorigen Durchlaufs als aktuell zeigen.
        self.platz = None
        with self.sperre:
            self.zeiten = [dict.fromkeys(zeiten, float("-inf")) for zeiten in self.zeiten]

    def merke(self, i, art):
        with self.sperre:
            self.zeiten[i] = {**self.zeiten[i], art: time.monotonic()}

    def erfassen(self, text):
        if text.startswith("TD-RAHMEN "):
            self.platz = None
            treffer = re.fullmatch(r"TD-RAHMEN \d{1,20} ([1-4]) (\d{1,2}) (?:[01]{216}|[01]{432})", text)
            if treffer and 4 <= int(treffer[2]) <= 63:
                self.merke(int(treffer[1])-1, "verkehr")
            return
        if text.startswith("TMV-UNITDATA.ind"):
            self.platz = None
            kopf = re.match(r"TMV-UNITDATA\.ind \d+/\d+/([1-4])/\d+ (\S+) CRC=1 (\S+)", text)
            if not kopf:
                return
            i = int(kopf[1])-1
            if kopf[2] in ("BSCH", "BNCH") or kopf[3] in ("BROADCAST", "SYNC"):
                self.merke(i, "netz")
            elif kopf[2] in ("SCH/F", "SCH/HD", "SCH/HU", "STCH"):
                self.platz = i
            return
        if text.startswith(("CRC COMP:", "TMB-SAP", "TD-TAKT")) or "CRC=0" in text:
            self.platz = None
        i = self.platz
        if i is None:
            return
        if "Addr=Null PDU" in text:
            self.platz = None
        elif "D-SDS DATA" in text or "D-STATUS" in text or "TL-SDU(SNDCP)" in text:
            self.merke(i, "daten")
        elif "TL-SDU(CMCE)" in text and re.search(r"D-(ALERT|CALL|CONNECT|DISCONNECT|RELEASE|SETUP|TX)\b", text):
            self.merke(i, "ruf")
        elif "TL-SDU(" in text or ("RESOURCE Encr=" in text and "Addr=" in text):
            self.merke(i, "steuerung")

    def stand(self, jetzt, empfängt):
        ergebnis = []
        for zeiten in self.zeiten:
            arten = sorted(zeiten, key=zeiten.get, reverse=True)
            aktuell = [a for a in arten if empfängt and 0 <= jetzt-zeiten[a] < .8]
            ergebnis.append((arten, aktuell))
        return ergebnis


class Vierkanalton:
    def __init__(self, reserve=0):
        self.puffer = [Audiopuffer(reserve) for _ in range(4)]
        self.zeiten = [-100.] * 4
        self.kennungen = [None] * 4
        self.nutzung = [None] * 4
        self.gesperrt = [False] * 4
        self.pegel = [0] * 4
        self.wahl = 0  # Automatik, TS 1 bis 4, alle
        self.regler = (100,) * 4
        self.priorität = ()
        self.aktiv = ()
        self.dateien = ()
        self.modus = ""
        self.ordner = os.path.expanduser("~/TetraVoice")

    def aufnehmen(self, modus, regeln):
        if modus != self.modus:
            self.beenden()
            if modus:
                if not ffmpeg_pfad():
                    raise OSError("FFmpeg fehlt")
                self.dateien = tuple(Sprachaufnahme(self.ordner, regeln, f"voice_TS{i+1}")
                                     for i in range(4))
                self.modus = modus
        for i, ziel in enumerate(self.dateien):
            ziel.aktualisieren(ende=self.gesperrt[i])

    def beenden(self):
        alt, self.dateien = self.dateien, ()
        self.modus = ""
        for ziel in alt:
            try:
                ziel.aktualisieren(ende=True)
            except OSError as fehler:
                from aufnahmeverwaltung import melden
                melden(f"MP3 · {fehler}")

    def sperren(self, i):
        self.gesperrt[i] = True
        self.pegel[i] = 0

    def eingang(self, i, daten, nutzung, kennung):
        if self.gesperrt[i]:
            return
        self.zeiten[i] = time.monotonic()
        self.kennungen[i] = kennung
        self.nutzung[i] = nutzung
        ziele = self.dateien
        if ziele:
            ziele[i].einfügen(daten, (i+1, nutzung))
        self.puffer[i].einfügen(daten)

    def wiedergabe(self, anzahl, fehler=False):
        # Auch nicht hörbare Kanäle fortlaufend entleeren, damit nichts nachläuft.
        blöcke = [np.frombuffer(p.wiedergabe(anzahl, fehler), dtype=np.int16)
                  for p in self.puffer]
        regler = self.regler
        wahl = self.wahl
        rang = {k: i for i, k in enumerate(self.priorität)}
        hörbar = [i for i in range(4) if not self.gesperrt[i] and regler[i]
                  and wahl in (0, i+1, 5) and blöcke[i].any()]
        if not wahl and hörbar:
            hörbar = [min(hörbar, key=lambda i: (rang.get(self.kennungen[i], len(rang)),
                                                  i not in self.aktiv, i))]
        self.aktiv = tuple(hörbar)
        if not hörbar:
            return bytes(2 * anzahl)
        summe = np.zeros(anzahl, dtype=np.float32)
        for i in hörbar:
            summe += blöcke[i] * (regler[i] / 100)
        return np.rint(summe / len(hörbar)).clip(-32768, 32767).astype(np.int16).tobytes()


class ZeitschlitzDecoder:
    """Ein Codec-Paar pro Zeitschlitz, ein gemeinsamer Demodulator."""

    def __init__(self, fabrik, ausgabe, empfang, modus):
        self.zuordnung = {}
        self.gesperrte_marker = set()
        self.gesperrt = [False] * 4
        self.kanäle = [fabrik(ausgabe, lambda daten, i=i: self._pcm(i, daten), modus)
                       for i in range(4)]
        for kanal in self.kanäle:
            kanal.fester_platz = True
        self.verlauf = None
        self.empfang = empfang
        self.taktwerte = None
        self.taktzeit = -100
        self.taktverlauf = ()
        self.letzter_mischer = None
        self.letzte_aussetzer = (0,) * 4
        self.platzzeiten = [-100.] * 4

    def start(self):
        for kanal in self.kanäle:
            if not kanal.start():
                self.stop()
                return False
        return True

    def stop(self):
        for kanal in self.kanäle:
            kanal.stop()

    def tetra_rx_command(self):
        return self.kanäle[0].tetra_rx_command()

    def set_clear_audio(self):
        for i, kanal in enumerate(self.kanäle):
            if not self.gesperrt[i]:
                kanal.set_clear_audio()

    def _sperren(self, i):
        self.gesperrt[i] = True
        self.kanäle[i].set_encrypted()
        ton = self.empfang()
        if ton:
            ton.sperren(i)

    def set_encrypted(self):
        for i in range(4):
            self._sperren(i)

    def ressourcen(self, text, verschlüsselt):
        # Nur eine explizite SSI/Usage-Zuordnung verwenden, nie die letzte beliebige SSI.
        treffer = re.search(r"RESOURCE Encr=(\d+)\b.*?Addr=SSI \+ Usage Marker\((\d+)/U(\d+)\)", text)
        if not treffer or "CRC=0" in text:
            return False
        art, ssi, marker = map(int, treffer.groups())
        if not (4 <= marker <= 63 and 0 < ssi < 16777215):
            return False
        if verschlüsselt:
            if not art or text.count("RESOURCE ") != 1 or "Air encryption:" in text:
                return False
            self.gesperrte_marker.add(marker)
            for i, kanal in enumerate(self.kanäle):
                if kanal.sprachkanal == (i+1, marker):
                    self._sperren(i)
            return True
        self.zuordnung[marker] = (ssi, time.monotonic())
        return False

    def _pcm(self, i, daten):
        kanal = self.kanäle[i]
        ton = self.empfang()
        with kanal._lock:
            if not kanal.ausgabemarker:
                return
            marker = kanal.ausgabemarker.popleft()
            if (not ton or self.gesperrt[i] or kanal._muted or kanal.audio_mode != "safe"
                    or not kanal._running.is_set() or not kanal.sprachkanal):
                return
            if marker in self.gesperrte_marker:
                return
            ssi, zeit = self.zuordnung.get(marker, (None, -100))
            if self.verlauf and daten.strip(b"\0"):
                self.verlauf.merke(i, "sprache")
            ton.eingang(i, daten, marker, ssi if time.monotonic()-zeit < 10 else None)

    def rahmen(self, text):
        if text.startswith("TD-TAKT "):
            kanal = self.kanäle[0]
            if not re.fullmatch(r"TD-TAKT \d{1,3} \d{1,3} \d{1,3} \d{1,3}", text):
                return True
            kanal.rahmen(text)
            self.taktwerte, self.taktzeit = kanal.taktwerte, kanal.taktzeit
            m = self.empfang()
            differenz = ()
            if m:
                stand = tuple(p.unterläufe for p in m.puffer)
                if self.letzter_mischer is m or not self.taktverlauf:
                    differenz = tuple(a-b for a, b in zip(stand, self.letzte_aussetzer))
                self.letzte_aussetzer = stand
            self.letzter_mischer = m
            eintrag = (time.strftime("%H:%M:%S"), self.taktwerte, differenz)
            self.taktverlauf = (*self.taktverlauf[-11:], eintrag)
            return True
        if not text.startswith("TD-RAHMEN "):
            return False
        treffer = re.fullmatch(r"TD-RAHMEN \d{1,20} ([1-4]) (\d{1,2}) (?:[01]{216}|[01]{432})", text)
        if treffer:
            i = int(treffer[1])-1
            if int(treffer[2]) in self.gesperrte_marker:
                self._sperren(i)
            kanal = self.kanäle[i]
            kanal.rahmen(text)
            self.platzzeiten[i] = kanal.platzzeiten[i]
        return True


# © 2026 Erik Schauer, do1ffe@darc.de
