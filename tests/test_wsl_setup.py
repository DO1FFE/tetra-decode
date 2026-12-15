"""WSL-Prüfung mit simulierten Registry-Zugriffen, ohne Installation."""

import subprocess
import sys
import unittest
from pathlib import Path


@unittest.skipUnless(sys.platform == "win32", "Windows PowerShell erforderlich")
class WslPrüfung(unittest.TestCase):
    def prüfe(self, ersatz, erwartet):
        ordner = Path(__file__).resolve().parents[1]
        befehl = ersatz + "\n& .\\scripts\\wsl_pruefen.ps1\nexit $LASTEXITCODE"
        lauf = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
             "Bypass", "-Command", befehl],
            cwd=ordner, capture_output=True, timeout=30,
        )
        self.assertEqual(lauf.returncode, erwartet, (lauf.stdout, lauf.stderr))

    def test_keine_registrierung(self):
        self.prüfe("function Test-Path { $false }", 10)

    def test_leere_registrierung(self):
        self.prüfe("function Test-Path { $true }\nfunction Get-ChildItem {}", 10)

    def test_lesefehler_keine_installation(self):
        self.prüfe("function Test-Path { throw 'Lesefehler' }", 20)

    def test_vorhandenes_linux_ohne_wsl_exe(self):
        self.prüfe(r"""
            function Test-Path { $args[0] -like 'HKCU:*' }
            function Get-ChildItem {
                $eintrag = New-Object PSObject
                Add-Member -InputObject $eintrag -MemberType ScriptMethod -Name GetValue -Value { 'Debian' }
                $eintrag
            }
        """, 30)


# © 2026 Erik Schauer, do1ffe@darc.de
