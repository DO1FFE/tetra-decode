"""Parallele Testtöne ohne SDR, Lautsprecher oder private Empfangsdaten."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import numpy as np

from aufnahmeverwaltung import _arbeit
from zeitschlitze import Vierkanalton, Platzverlauf
from unittest.mock import patch


class Verlaufstests(unittest.TestCase):
    def test_nutzung_und_ablauf(self):
        v = Platzverlauf()
        with patch("zeitschlitze.time.monotonic", return_value=10):
            for text in ("TMV-UNITDATA.ind 01/18/1/000 BSCH CRC=1 SYNC",
                         "TMV-UNITDATA.ind 01/01/2/000 SCH/F CRC=1 RESOURCE",
                         "RESOURCE Encr=0 Addr=SSI(42)", "TL-SDU(CMCE): ... D-SDS DATA",
                         "TMV-UNITDATA.ind 01/02/3/000 SCH/HD CRC=1 RESOURCE",
                         "TL-SDU(CMCE): ... D-SETUP", "TD-RAHMEN 24 4 6 " + "10"*216):
                v.erfassen(text)
            v.merke(3, "sprache")
        stand = v.stand(10.5, True)
        self.assertEqual([set(jetzt) for _, jetzt in stand],
                         [{"netz"}, {"daten", "steuerung"}, {"ruf"}, {"verkehr", "sprache"}])
        for zeit, empfang in ((10.2, False), (11, True)):
            self.assertTrue(all(bisher and not jetzt for bisher, jetzt in v.stand(zeit, empfang)))

    def test_kein_falscher_bezug(self):
        v = Platzverlauf()
        for text in ("TMV-UNITDATA.ind 01/02/1/000 AACH CRC=1 ACCESS-ASSIGN",
                     "TMV-UNITDATA.ind 01/02/1/000 SCH/F CRC=1 RESOURCE",
                     "RESOURCE Encr=0 Addr=Null PDU()", "TL-SDU(CMCE): D-STATUS",
                     "TMV-UNITDATA.ind 01/02/2/000 SCH/F CRC=0 RESOURCE",
                     "TL-SDU(CMCE): D-SDS DATA", "TD-RAHMEN 3 3 6 101"):
            v.erfassen(text)
        self.assertFalse(any(v.zeiten))


class Mischtests(unittest.TestCase):
    def test_wahl_und_priorität(self):
        m = Vierkanalton()
        for i, puffer in enumerate(m.puffer):
            puffer.wiedergabe = Mock(return_value=np.full(80, (i+1)*1000, dtype=np.int16).tobytes())
        m.kennungen = [100, 200, 300, 400]

        def prüfen(wert):
            ton = np.frombuffer(m.wiedergabe(80), dtype=np.int16)
            self.assertTrue(np.all(ton == wert), ton[0])

        prüfen(1000)
        m.priorität = (300, 400)
        prüfen(3000)
        m.regler = (100, 50, 0, 100)
        prüfen(4000)
        m.wahl = 2
        prüfen(1000)
        m.wahl = 3
        prüfen(0)
        m.wahl = 5
        prüfen(2000)
        m.sperren(3)
        prüfen(1000)
        self.assertEqual([p.wiedergabe.call_count for p in m.puffer], [7]*4)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg fehlt")
    def test_vier_mp3_mit_originalpegel(self):
        with tempfile.TemporaryDirectory() as ordner:
            m = Vierkanalton()
            m.ordner = ordner
            t = np.arange(8000)/8000
            signale = [(12000*np.sin(2*np.pi*f*t)).astype("<i2").tobytes()
                       for f in (300, 500, 700, 900)]
            for modus, regler in [("manuell", (0, 1, 50, 100)), ("auto", (100, 100, 100, 100))]:
                m.wahl = 1
                m.regler = regler
                m.aufnehmen(modus, {})
                for n in range(0, 16000, 320):
                    for i in range(4):
                        m.eingang(i, signale[i][n:n+320], i+4, None)
                    m.wiedergabe(160)
                m.aufnehmen(modus, {})
                self.assertFalse(list(Path(ordner).glob("*.wav*")))
                m.beenden()
                _arbeit.submit(lambda: None).result(30)
            self.assertEqual(len(list(Path(ordner).iterdir())), 8)
            for i, hz in enumerate((300, 500, 700, 900)):
                dateien = list(Path(ordner).glob(f"voice_TS{i+1}_TD_*.mp3"))
                self.assertEqual(len(dateien), 2)
                self.assertEqual(dateien[0].read_bytes(), dateien[1].read_bytes())
                pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(dateien[0]),
                                               "-f", "s16le", "-"], timeout=10)
                signal = np.frombuffer(pcm, dtype="<i2")
                self.assertEqual(len(signal), 8000)
                self.assertEqual(np.abs(np.fft.rfft(signal)).argmax(), hz)


# © 2026 Erik Schauer, do1ffe@darc.de
