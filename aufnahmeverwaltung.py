"""Abgeschlossene Monoaufnahmen prüfen, optional exportieren und begrenzen."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import logging
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import queue

_protokoll = logging.getLogger("tetra.aufnahmeverwaltung")
_arbeit = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Aufnahme")
_meldungen = deque(maxlen=150)
_sperre = threading.Lock()
_name = re.compile(r"(?:rec|voice(?:_TS[1-4])?)_TD_\d{8}_\d{6}_\d{6}\.(?:wav|mp3)")


def geprüfte_regeln(daten):
    """Ungültige Profilwerte dürfen keine Löschung aktivieren."""
    if not isinstance(daten, dict):
        return {}
    regeln = {k: daten.get(k) is True for k in ("stille", "auto_mp3")}
    for k, maximum in (("tage", 36500), ("mb", 1000000), ("mindestdauer", 3600)):
        wert = daten.get(k)
        regeln[k] = wert if type(wert) is int and 0 <= wert <= maximum else 0
    return regeln


def melden(text):
    with _sperre:
        _meldungen.append(datetime.now().strftime("%H:%M:%S ") + text)
    _protokoll.info("%s", text)


def verlauf():
    with _sperre:
        return list(_meldungen)


def begrenzen(ordner, tage, megabyte, geschützt=()):
    """Nur abgeschlossene Dateien unseres Namensschemas, je Aufnahmeordner."""
    if not (tage or megabyte):
        return
    dateien = []
    for pfad in ordner.iterdir():
        if not _name.fullmatch(pfad.name) or pfad.is_symlink() or not pfad.is_file():
            continue
        daten = pfad.stat()
        dateien.append((daten.st_mtime, pfad, daten.st_size))
    gesamt = sum(größe for _, _, größe in dateien)
    for zeit, pfad, größe in sorted(dateien):
        if pfad in geschützt:
            continue
        if ((tage and zeit < time.time() - tage * 86400)
                or (megabyte and gesamt > megabyte * 1024**2)):
            pfad.unlink()
            gesamt -= größe
            melden("Limit · " + pfad.name)


def ffmpeg_pfad():
    """Die installierte Ausgabe nutzt bevorzugt ihr eigenes FFmpeg."""
    import sys
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        programm = Path(sys.executable).parent / "ffmpeg" / "ffmpeg.exe"
        if programm.is_file():
            return str(programm)
    return shutil.which("ffmpeg")


class Aufnahme:
    """PCM über eine Pipe direkt kodieren. Kein Dateizugriff im Audiothread."""

    def __init__(self, ordner, art, rate, regeln):
        self.programm = ffmpeg_pfad()
        if not self.programm:
            raise OSError("FFmpeg fehlt")
        self.regeln = geprüfte_regeln(regeln)
        self.rate = rate
        self.signal = False
        self.anzahl = 0
        self.ziel = Path(ordner) / datetime.now().strftime(art + "_TD_%Y%m%d_%H%M%S_%f.mp3")
        self.roh = self.ziel.with_suffix(".teil.mp3")
        self.wartend = queue.Queue(maxsize=256)
        self.ende = threading.Event()
        self.fehler = None
        self.faden = threading.Thread(target=self._kodieren, daemon=True, name="MP3-" + art)
        self.faden.start()

    def writeframes(self, daten):
        if self.fehler or self.ende.is_set():
            raise OSError(self.fehler or "MP3-Aufnahme beendet")
        if not daten:
            return
        try:
            self.wartend.put_nowait(bytes(daten))
        except queue.Full:
            self.fehler = "MP3-Puffer voll"
            self.close()
            raise OSError(self.fehler)
        self.anzahl += len(daten) // 2
        self.signal = self.signal or bool(daten.strip(b"\0"))

    def _kodieren(self):
        try:
            with subprocess.Popen([self.programm, "-nostdin", "-loglevel", "error", "-n",
                    "-f", "s16le", "-ar", str(self.rate), "-ac", "1", "-i", "pipe:0",
                    "-codec:a", "libmp3lame", "-q:a", "4", str(self.roh)],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as prozess:
                while not self.ende.is_set() or not self.wartend.empty():
                    try:
                        daten = self.wartend.get(timeout=.1)
                    except queue.Empty:
                        continue
                    prozess.stdin.write(daten)
                prozess.stdin.close()
                if prozess.wait():
                    raise OSError("FFmpeg konnte MP3 nicht schreiben")
        except OSError as fehler:
            self.fehler = str(fehler)
            melden(f"Fehler · {self.ziel.name} · {fehler}")

    def close(self):
        if self.ende.is_set():
            return
        self.ende.set()
        return _arbeit.submit(self._abschließen)

    def _abschließen(self):
        self.faden.join()
        try:
            dauer = self.anzahl / self.rate
            r = self.regeln
            if (self.fehler or not self.anzahl or (r.get("stille") and not self.signal)
                    or dauer < r.get("mindestdauer", 0)):
                self.roh.unlink(missing_ok=True)
                return
            if not self.roh.stat().st_size or self.ziel.exists():
                raise OSError("MP3-Ausgabe leer oder Ziel belegt")
            self.roh.rename(self.ziel)
            melden(f"MP3 · {self.ziel.name} · {dauer:.2f} s")
            begrenzen(self.ziel.parent, r.get("tage", 0), r.get("mb", 0), (self.ziel,))
        except OSError as fehler:
            melden(f"Fehler · {self.ziel.name} · {fehler}")


class Sprachaufnahme:
    """Ein Direktempfang. Nur der GUI-Takt schreibt auf die Platte."""

    def __init__(self, ordner, regeln, art="voice"):
        self.art = art
        self.ordner = Path(ordner)
        self.regeln = dict(regeln, stille=True)
        self.sperre = threading.Lock()
        self.offen = True
        self.blöcke = deque(maxlen=500)
        self.aufnahme = None
        self.zuletzt = None
        self.überlauf = False

    def einfügen(self, daten, kanal):
        with self.sperre:
            if self.offen and daten:
                if len(self.blöcke) == self.blöcke.maxlen:
                    self.überlauf = True
                self.blöcke.append((time.monotonic(), kanal, daten))

    def _beenden(self):
        datei, self.aufnahme = self.aufnahme, None
        if datei:
            datei.close()

    def aktualisieren(self, ende=False):
        with self.sperre:
            if ende:
                self.offen = False
            daten, self.blöcke = self.blöcke, deque(maxlen=500)
            überlauf, self.überlauf = self.überlauf, False
        if überlauf:
            melden("Auto-MP3 · Puffer voll, Aufnahme geteilt")
            self._beenden()
        for zeit, kanal, block in daten:
            if self.aufnahme and (zeit - self.zuletzt >= 2 or kanal != self.kanal):
                self._beenden()
            if not self.aufnahme:
                if not block.strip(b"\0"):
                    continue
                self.ordner.mkdir(parents=True, exist_ok=True)
                self.aufnahme = Aufnahme(self.ordner, self.art, 8000, self.regeln)
                self.kanal = kanal
            self.zuletzt = zeit
            try:
                self.aufnahme.writeframes(block)
            except OSError:
                self._beenden()
                raise
        if ende or (self.aufnahme and time.monotonic() - self.zuletzt >= 2):
            self._beenden()


# © 2026 Erik Schauer, do1ffe@darc.de
