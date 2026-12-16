"""Audio und Dateigrenzen ohne Empfangsgerät prüfen."""

from pathlib import Path
import os
import shutil
import tempfile
import unittest
from unittest import mock
import subprocess

from aufnahmeverwaltung import Aufnahme, Sprachaufnahme, geprüfte_regeln, begrenzen, verlauf


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg fehlt")
class AufnahmeTests(unittest.TestCase):
    def setUp(self):
        profil = tempfile.TemporaryDirectory()
        self.addCleanup(profil.cleanup)
        self.ordner = Path(profil.name)

    def schreiben(self, daten, rate=8000, **regeln):
        aufnahme = Aufnahme(self.ordner, "voice", rate, regeln)
        aufnahme.writeframes(daten)
        aufnahme.close().result(timeout=30)
        return aufnahme.ziel

    def test_stille_und_mindestdauer(self):
        self.assertTrue(self.schreiben(bytes(16000)).exists())
        self.assertFalse(self.schreiben(bytes(16000), stille=True).exists())
        self.assertFalse(self.schreiben(b"\1\0", mindestdauer=1).exists())
        for rate in (8000, 48000):
            ziel = self.schreiben(b"\1\0" * rate, rate, stille=True, mindestdauer=1)
            self.assertEqual(ziel.suffix, ".mp3")
            ton = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(ziel), "-f", "s16le", "-"])
            self.assertEqual(len(ton), 2 * rate)

    def test_ungültige_grenzen_löschen_nichts(self):
        alt = self.schreiben(bytes(160))
        neu = self.schreiben(bytes(160), tage=-1, mb=-1, stille="false", mindestdauer=True)
        self.assertTrue(alt.exists() and neu.exists())

    def test_alter_platz_und_fremddateien(self):
        alt = self.schreiben(bytes(160))
        fremd = self.ordner / "voice_20260101_180000.wav"
        fremd.write_bytes(b"test")
        for datei in (alt, fremd):
            os.utime(datei, (1000000000, 1000000000))
        begrenzen(self.ordner, 1, 0)
        self.assertFalse(alt.exists())
        self.assertTrue(fremd.exists())
        groß = self.schreiben(bytes(160))
        groß.write_bytes(bytes(1100000))
        neu = self.schreiben(bytes(160), mb=1)
        self.assertFalse(groß.exists())
        self.assertTrue(neu.exists())

    def test_ohne_ffmpeg_keine_wav(self):
        with mock.patch("aufnahmeverwaltung.ffmpeg_pfad", return_value=None):
            with self.assertRaises(OSError):
                self.schreiben(bytes(16000))
        self.assertFalse(list(self.ordner.iterdir()))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg fehlt")
    def test_automatische_mp3(self):
        from aufnahmeverwaltung import _arbeit
        self.assertFalse(geprüfte_regeln({"auto_mp3": "ja"})["auto_mp3"])
        auto = Sprachaufnahme(self.ordner, {})
        with mock.patch("aufnahmeverwaltung.time.monotonic", return_value=1) as zeit:
            auto.einfügen(bytes(320), (1, 5))
            auto.aktualisieren()
            self.assertIsNone(auto.aufnahme)
            for t, platz in [(1, 1), (1.1, 1), (3.2, 1), (3.3, 2)]:
                zeit.return_value = t
                auto.einfügen(b"\1\2" * 800, (platz, 5))
            auto.aktualisieren()
            self.assertIsNotNone(auto.aufnahme)
            zeit.return_value = 5.4
            auto.aktualisieren()
            self.assertIsNone(auto.aufnahme)
            auto.aktualisieren(ende=True)
            auto.einfügen(b"\1\2", (2, 5))
            self.assertFalse(auto.blöcke)
        _arbeit.submit(lambda: None).result(timeout=15)
        self.assertEqual(len(list(self.ordner.iterdir())), 3)
        self.assertEqual(len([p for p in self.ordner.glob("*.mp3") if p.stat().st_size > 100]), 3)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg fehlt")
    def test_echter_export(self):
        for rate in (8000, 48000):
            ziel = self.schreiben(b"\1\0" * rate, rate, mp3=True)
            self.assertTrue(ziel.exists())
            self.assertGreater(ziel.with_suffix(".mp3").stat().st_size, 100)
            self.assertFalse(list(self.ordner.glob("*.teil*")))


# © 2026 Erik Schauer, do1ffe@darc.de
