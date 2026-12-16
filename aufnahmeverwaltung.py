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
import wave

_protokoll = logging.getLogger("tetra.aufnahmeverwaltung")
_arbeit = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Aufnahme")
_meldungen = deque(maxlen=150)
_sperre = threading.Lock()
_name = re.compile(r"(?:rec|voice)_TD_\d{8}_\d{6}_\d{6}\.(?:wav|mp3)")


def geprüfte_regeln(daten):
    """Ungültige Profilwerte dürfen keine Löschung aktivieren."""
    if not isinstance(daten, dict):
        return {}
    regeln = {k: daten.get(k) is True for k in ("stille", "mp3", "auto_mp3")}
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


def exportieren(pfad):
    programm = ffmpeg_pfad()
    if not programm:
        raise OSError("FFmpeg fehlt")
    ziel = pfad.with_suffix(".mp3")
    zwischen = pfad.with_suffix(".teil.mp3")
    try:
        subprocess.run([programm, "-nostdin", "-loglevel", "error", "-n", "-i", str(pfad),
                        "-codec:a", "libmp3lame", "-q:a", "4", str(zwischen)],
                       check=True, timeout=600, stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not zwischen.stat().st_size or ziel.exists():
            raise OSError("MP3-Ausgabe leer oder Ziel belegt")
        zwischen.rename(ziel)
        melden("MP3 · " + ziel.name)
    finally:
        zwischen.unlink(missing_ok=True)


class Aufnahme:
    def __init__(self, ordner, art, rate, regeln, *, nur_mp3=False):
        self.nur_mp3 = nur_mp3
        self.regeln = geprüfte_regeln(regeln)
        self.rate = rate
        self.signal = False
        self.ziel = Path(ordner) / datetime.now().strftime(art + "_TD_%Y%m%d_%H%M%S_%f.wav")
        self.roh = self.ziel.with_suffix(".wav.teil")
        self.datei = wave.open(str(self.roh), "wb")
        self.datei.setparams((1, 2, rate, 0, "NONE", "NONE"))

    def writeframes(self, daten):
        self.datei.writeframes(daten)
        if not self.signal:
            self.signal = bool(daten.strip(b"\0"))

    def close(self):
        if self.datei is None:
            return
        dauer = self.datei.getnframes() / self.rate
        self.datei.close()
        self.datei = None
        return _arbeit.submit(self._abschließen, dauer)

    def _abschließen(self, dauer):
        try:
            r = self.regeln
            if (r.get("stille") and not self.signal) or dauer < r.get("mindestdauer", 0):
                self.roh.unlink()
                melden(f"Verworfen · {self.ziel.name} · {dauer:.2f} s")
                return
            self.roh.rename(self.ziel)
            melden(f"WAV · {self.ziel.name} · {dauer:.2f} s")
            if r.get("mp3"):
                exportieren(self.ziel)
                if self.nur_mp3:
                    self.ziel.unlink()
            begrenzen(self.ziel.parent, r.get("tage", 0), r.get("mb", 0),
                      (self.ziel, self.ziel.with_suffix(".mp3")))
        except (OSError, subprocess.SubprocessError) as fehler:
            melden(f"Fehler · {self.ziel.name} · {fehler}")
            _protokoll.exception("Aufnahme konnte nicht abgeschlossen werden")


class Sprachaufnahme:
    """Ein Direktempfang. Nur der GUI-Takt schreibt auf die Platte."""

    def __init__(self, ordner, regeln):
        self.ordner = Path(ordner)
        self.regeln = dict(regeln, mp3=True, stille=True)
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
                self.aufnahme = Aufnahme(self.ordner, "voice", 8000, self.regeln, nur_mp3=True)
                self.kanal = kanal
            self.zuletzt = zeit
            self.aufnahme.writeframes(block)
        if ende or (self.aufnahme and time.monotonic() - self.zuletzt >= 2):
            self._beenden()


# © 2026 Erik Schauer, do1ffe@darc.de
