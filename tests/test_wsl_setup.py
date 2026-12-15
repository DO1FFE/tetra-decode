"""WSL-Prüfung mit simulierten Registry-Zugriffen, ohne Installation."""

import os
import subprocess
import sys
import unittest
from pathlib import Path


@unittest.skipUnless(sys.platform == "win32", "Windows PowerShell erforderlich")
class WslPrüfung(unittest.TestCase):
    def prüfe(self, ersatz, erwartet, powershell="powershell.exe"):
        ordner = Path(__file__).resolve().parents[1]
        befehl = ersatz + "\n& .\\scripts\\wsl_pruefen.ps1\nexit $LASTEXITCODE"
        lauf = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
             "Bypass", "-Command", befehl],
            cwd=ordner, capture_output=True, timeout=30,
        )
        self.assertEqual(lauf.returncode, erwartet, (lauf.stdout, lauf.stderr))

    def test_keine_registrierung(self):
        self.prüfe("function Test-Path { $false }", 10)

    def test_nativer_wsl_pfad(self):
        windows = Path(os.environ["SystemRoot"])
        for ordner, ziel in (("System32", "System32"), ("SysWOW64", "Sysnative")):
            with self.subTest(prozess=ordner):
                shell = windows / ordner / "WindowsPowerShell/v1.0/powershell.exe"
                if not shell.exists():
                    self.skipTest(f"{ordner} fehlt")
                # Vor dem Prozessstart abbrechen, damit der Test keine Distribution startet.
                self.prüfe(r"""
                    function Test-Path {
                        if ($args[0] -like 'HKCU:*') { return $true }
                        if ($args[0] -ne "$env:SystemRoot\ZIEL\wsl.exe") { exit 99 }
                        return $false
                    }
                    function Get-ChildItem {
                        $eintrag = New-Object PSObject
                        Add-Member -InputObject $eintrag -MemberType ScriptMethod -Name GetValue -Value { 'Debian' }
                        $eintrag
                    }
                """.replace("ZIEL", ziel), 30, shell)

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
