"""Zeitlicher Ausgleich für 8-kHz-Mono-PCM mit 16 Bit je Abtastwert."""

from collections import deque
import threading
import time


class Audiomessung:
    """Nur Zeitabstände erfassen. Ein Abstand allein belegt keinen Sprachverlust."""

    def __init__(self):
        self.sperre = threading.Lock()
        self.wsl = False
        self.folgen = {}
        self.ereignisse = deque(maxlen=120)
        self.anzahl = {}

    def _merken(self, quelle, vorher, dauer):
        self.anzahl[quelle] = self.anzahl.get(quelle, 0) + 1
        self.ereignisse.append((time.monotonic(), time.strftime("%H:%M:%S"), quelle, vorher, dauer))

    def status(self, text):
        if not text.startswith("TAKT "):
            return False
        teile = text.split()
        with self.sperre:
            if teile == ["TAKT", "BEREIT"]:
                self.wsl = True
            elif (len(teile) == 4 and teile[1] in ("UDP", "CODEC")
                  and all(t.isdecimal() and len(t) <= 12 for t in teile[2:])):
                self.wsl = True
                self._merken(teile[1], int(teile[2]), int(teile[3]))
        return True

    def eingang(self, quelle, jetzt):
        with self.sperre:
            start, ende = self.folgen.get(quelle, (jetzt, jetzt))
            if jetzt - ende > .5:
                self._merken(quelle, round((ende-start)*1000), round((jetzt-ende)*1000))
                start = jetzt
            self.folgen[quelle] = start, jetzt

    def stand(self):
        with self.sperre:
            return self.wsl, dict(self.anzahl), list(self.ereignisse)


class Audiopuffer:
    START_MS = 240
    RAMPE = 40  # 5 ms bei 8 kHz

    def __init__(self, reserve_ms=0):
        self.sperre = threading.Lock()
        self.daten = bytearray()
        self.mindestziel = min(440, self.START_MS + max(0, reserve_ms))
        self.ziel = self.mindestziel
        self.wartebytes = 0
        self.messung = Audiomessung()
        self.nullbytes = self.längste_nullfolge = 0
        self.pausen = self.letzte_pause = 0
        self.lücken = deque(maxlen=30)
        self.mitschnitt = None
        self.beginn = self.letzter_eingang = None
        self.spielt = self.leer = False
        self.letzte_lücke = self.längste_lücke = 0
        self.offene_stille = self.fehlende_bytes = 0
        self.wiederauffüllen = False
        self.nachlauf_ms = 0
        self.letzter_aussetzer = None
        self.ton_am_ende = False
        self.unterläufe = self.treiber = self.überläufe = 0
        self.ausgegeben = self.stabil = 0
        self.eingang = self.spitze = self.maximum = 0
        self.letzter_wert = self.ausblenden = self.einblenden = 0
        self.letzter_abruf = None
        self.abrufdauer = self.verspätung = 0

    def _anheben(self):
        self.ziel = min(440, self.ziel + 80)
        self.stabil = 0

    def einfügen(self, daten):
        if not daten:
            return
        spitze = max(map(abs, memoryview(daten)[:len(daten) & ~1].cast("h")), default=0)
        with self.sperre:
            jetzt = time.monotonic()
            self.messung.eingang("PCM", jetzt)
            if self.letzter_eingang is not None and jetzt - self.letzter_eingang > .5:
                self.pausen += 1
                self.letzte_pause = round((jetzt - self.letzter_eingang) * 1000)
                self.nullbytes = 0
            self.nullbytes = 0 if spitze else self.nullbytes + len(daten)
            self.längste_nullfolge = max(self.längste_nullfolge, self.nullbytes)
            if self.mitschnitt is not None:
                self.mitschnitt.extend(daten)
            self.eingang += len(daten)
            self.spitze = max(self.spitze, spitze)
            self.maximum = max(self.maximum, spitze)
            if self.leer:
                # Erst die schnelle Rückkehr von PCM spricht für eine Lücke.
                # Längere Funkpausen zählen nicht als Wiedergabefehler.
                abstand = jetzt - self.letzter_eingang
                if self.ton_am_ende and abstand <= 0.5:
                    self.letzte_lücke = round(abstand * 1000)
                    self.längste_lücke = max(self.längste_lücke, self.letzte_lücke)
                    self.unterläufe += 1
                    self.fehlende_bytes += self.offene_stille
                    # Nach kurzer Unterbrechung nur einen Windows-Block warten.
                    # Die bereits ausgegebene Stille vom Zeitbudget abziehen.
                    if self.letzter_aussetzer is not None and jetzt - self.letzter_aussetzer < 4:
                        # Wiederholte Lücken innerhalb eines Rufs zusammen abfedern.
                        self.nachlauf_ms = min(160, max(0, self.START_MS - self.offene_stille // 16))
                    else:
                        grenze = 40 if self.letzte_lücke <= 200 else 80
                        self.nachlauf_ms = min(grenze, max(0, 120 - self.offene_stille // 16))
                    self.lücken.append((self.unterläufe, self.letzte_lücke, self.offene_stille // 16,
                                        self.nachlauf_ms, self.ziel))
                    self.letzter_aussetzer = jetzt
                    self.wiederauffüllen = True
                    self._anheben()
                    # Auf volle 20-ms-Ausgabeblöcke samt einem Reserveblock aufrunden.
                    reserve = ((self.letzte_lücke + 19) // 20 + 1) * 20
                    self.ziel = max(self.ziel, min(440, reserve))
                elif abstand > 0.5:
                    self.letzter_aussetzer = None
                self.leer = False
                self.offene_stille = 0
                self.ton_am_ende = False
            if not self.daten:
                self.beginn = jetzt
            self.letzter_eingang = jetzt
            self.daten.extend(daten)
            if len(self.daten) > 16000:
                # Bei Rückstau zur Live-Ausgabe zurückkehren, Wortgrenzen erhalten.
                überschuss = (len(self.daten) - self.ziel * 16) & ~1
                del self.daten[:überschuss]
                self.überläufe += 1
                self.stabil = 0

    def aufnahmedaten(self, weiter):
        # Nur den Speicher tauschen. Dateioperationen erfolgen außerhalb der Sperre.
        with self.sperre:
            bisher = self.mitschnitt
            self.mitschnitt = bytearray() if weiter else None
            return bisher

    def diagnose(self):
        with self.sperre:
            return ((self.fehlende_bytes - self.wartebytes) // 16, self.wartebytes // 16,
                    list(self.lücken))

    def pauseninfo(self):
        with self.sperre:
            return self.pausen, self.letzte_pause, self.längste_nullfolge // 16

    def pegel(self):
        """Nur die Spitzen seit der letzten Anzeige zusammenfassen."""
        with self.sperre:
            werte = self.eingang, self.letzter_eingang, self.spitze, self.maximum
            self.spitze = 0
            return werte

    def wiedergabe(self, anzahl, treiberfehler=False):
        """Nur der Ausgabethread glättet Übergänge zur eingefügten Stille."""
        vorher = self.ausgegeben
        block = self.abholen(anzahl, treiberfehler)
        echt = (self.ausgegeben - vorher) // 2
        if not anzahl:
            return block
        if echt == anzahl and not self.einblenden:
            self.letzter_wert = memoryview(block).cast("h")[-1]
            self.ausblenden = self.RAMPE
            return block
        if not echt and not self.ausblenden:
            return block
        ausgabe = bytearray(block)
        werte = memoryview(ausgabe).cast("h")
        for i in range(min(echt, self.einblenden)):
            self.einblenden -= 1
            werte[i] = round(werte[i] * (self.RAMPE - self.einblenden) / self.RAMPE)
        if echt:
            self.letzter_wert = werte[echt - 1]
            self.ausblenden = self.RAMPE
        if echt < anzahl:
            self.einblenden = self.RAMPE
            for i in range(echt, min(anzahl, echt + self.ausblenden)):
                self.ausblenden -= 1
                werte[i] = round(self.letzter_wert * self.ausblenden / self.RAMPE)
        return bytes(ausgabe)

    def abholen(self, anzahl, treiberfehler=False):
        bedarf = 2 * anzahl
        with self.sperre:
            jetzt = time.monotonic()
            if self.letzter_abruf is not None and self.spielt:
                verzug = round((jetzt - self.letzter_abruf) * 1000 - self.abrufdauer)
                self.verspätung = max(self.verspätung, verzug)
            self.letzter_abruf = jetzt
            self.abrufdauer = anzahl / 8
            if treiberfehler and (self.spielt or self.daten):
                self.treiber += 1
            if not self.spielt and self.daten:
                vergangen = jetzt - self.beginn
                if self.wiederauffüllen:
                    # Nach ausreichender Nachlieferung sofort fortsetzen.
                    self.spielt = (vergangen >= self.nachlauf_ms / 1000 or
                                   len(self.daten) >= max(180, self.nachlauf_ms + 60) * 16)
                else:
                    # Der erste Schub kann schon den gesamten Zielpuffer füllen.
                    # Bis zum nächsten Schub braucht es trotzdem Zeitreserve.
                    # Ab dem doppelten Ziel bleibt der bisherige Rückstauschutz.
                    self.spielt = (vergangen >= self.ziel / 1000 or
                                   len(self.daten) >= 2 * self.ziel * 16)
            if not self.spielt:
                if self.leer and self.ton_am_ende:
                    self.offene_stille += bedarf
                elif self.wiederauffüllen:
                    self.wartebytes += bedarf
                    self.fehlende_bytes += bedarf
                return bytes(bedarf)
            self.wiederauffüllen = False
            länge = min(bedarf, len(self.daten) & ~1)
            block = bytes(self.daten[:länge])
            del self.daten[:länge]
            self.ausgegeben += länge
            if länge:
                self.ton_am_ende = bool(block.strip(b"\0"))
                if self.ton_am_ende:
                    self.stabil += länge
            if self.stabil >= 320000:  # 20 Sekunden tatsächlich ausgegebener Ton
                self.ziel = max(self.mindestziel, self.ziel - 20)
                self.stabil = 0
            if länge < bedarf:
                self.spielt = False
                self.leer = True
                self.offene_stille = bedarf - länge
            return block.ljust(bedarf, b"\0")

    def anzeige(self):
        with self.sperre:
            zustand = "Vorlauf" if self.daten and not self.spielt else (
                "Wiedergabe" if self.spielt else "Bereit")
            return (f"Audioqualität · {zustand} · Puffer {len(self.daten)//16}/{self.ziel} ms (Ist/Ziel) · "
                    f"Aussetzer (geschätzt) {self.unterläufe} · Treiberunterläufe {self.treiber} · "
                    f"Überläufe {self.überläufe} · Abrufverzug max. {self.verspätung} ms" +
                    (f" · PCM-Abstand (zuletzt/max.) {self.letzte_lücke}/{self.längste_lücke} ms"
                     f" · Eingefügte Stille {self.fehlende_bytes // 16} ms"
                     if self.unterläufe else "") +
                    (f" · PCM-Pausen über 500 ms {self.pausen} · Letzte Pause {self.letzte_pause} ms"
                     if self.pausen else ""), self.ausgegeben)


# © 2026 Erik Schauer, do1ffe@darc.de
