"""Prüft die Windows-Installation ohne Eingriffe in die Systemkonfiguration."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import wave

import aufnahmeverwaltung as aufnahmen


WURZEL = Path(__file__).resolve().parents[1]


class Offlinepaket(unittest.TestCase):
    def test_native_installation(self):
        for datei in ("installer.iss", "windows-offline-installer.nsi"):
            text = (WURZEL / datei).read_text("utf-8-sig").lower()
            self.assertIn("windows-live", text)
            self.assertIn("ffmpeg", text)
            self.assertIn("-requirebundledgnuradio", text)
            self.assertNotIn("wsleinrichten", text)
            self.assertNotIn("wsl_pruefen", text)
        for datei in ("sdr_gui.py", "scripts/windows_postinstall.ps1", "setup.ps1", "install.ps1"):
            text = (WURZEL / datei).read_text("utf-8-sig").lower()
            self.assertNotIn("wsl.exe", text)
            self.assertNotIn("ensure_osmocom_tetra.ps1", text)

    @unittest.skipUnless(sys.platform == "win32" and
                         (WURZEL / "installer_payload/ffmpeg/ffmpeg.exe").is_file(),
                         "Windows-Bauumgebung mit FFmpeg erforderlich")
    def test_mp3_ohne_suchpfad(self):
        basis = WURZEL / "installer_payload"
        with tempfile.TemporaryDirectory() as ordner, mock.patch.dict(os.environ, PATH=""), \
                mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "executable", str(basis / "tetra-decode.exe")):
            pfad = Path(ordner) / "Prüfung.wav"
            with wave.open(str(pfad), "wb") as ton:
                ton.setparams((1, 2, 8000, 0, "NONE", ""))
                ton.writeframes(bytes(16000))
            aufnahmen.exportieren(pfad)
            mp3 = pfad.with_suffix(".mp3")
            self.assertGreater(mp3.stat().st_size, 0)
            subprocess.run([aufnahmen.ffmpeg_pfad(), "-v", "error", "-i", str(mp3),
                            "-f", "null", "-"], check=True, timeout=30,
                           creationflags=subprocess.CREATE_NO_WINDOW)


# © 2026 Erik Schauer, do1ffe@darc.de
