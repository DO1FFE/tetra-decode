"""Sprachwahl und laufende Oberfläche ohne SDR-Hardware prüfen.

Aufruf: python -m unittest discover -s tests -v
Alle Benutzerdateien entstehen in einem temporären Profil. Externe Programme,
Installationen, Audiogeräte und Telegram sind während der GUI-Tests gesperrt.
"""

from contextlib import ExitStack, redirect_stderr
import importlib
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import übersetzungen as texte


class SprachwahlTests(unittest.TestCase):
    def tearDown(self):
        texte.sprache_festlegen("de")

    def test_systemsprache_und_internationaler_standard(self):
        for systemsprache, erwartet in (
            ("de_DE", "de"), ("de-DE", "de"), ("de_AT", "de"),
            ("de_CH", "de"), ("DE_de.UTF-8", "de"), ("en_GB", "en"),
            ("en_US", "en"), ("pt_PT", "en"), ("fr_FR", "en"), ("", "en"),
        ):
            with self.subTest(systemsprache=systemsprache):
                self.assertEqual(
                    texte.startsprache(argumente=[], systemsprache=systemsprache),
                    erwartet,
                )

    def test_gespeicherte_wahl_hat_vorrang_vor_systemsprache(self):
        for gespeichert, systemsprache in (("en", "de_DE"), ("de", "pt_PT")):
            with self.subTest(gespeichert=gespeichert):
                self.assertEqual(
                    texte.startsprache(gespeichert, [], systemsprache), gespeichert
                )

    def test_ungültige_altkonfiguration_verwendet_systemsprache(self):
        for gespeichert in (None, "", "pt", "EN", 23):
            with self.subTest(gespeichert=gespeichert):
                self.assertEqual(texte.startsprache(gespeichert, [], "de_DE"), "de")
                self.assertEqual(texte.startsprache(gespeichert, [], "pt_PT"), "en")

    def test_cli_alias_und_gleichheitszeichen_haben_höchste_priorität(self):
        for option in ("--language", "--sprache"):
            for sprache in ("de", "en"):
                for argumente in ([option, sprache], [f"{option}={sprache}"]):
                    with self.subTest(argumente=argumente):
                        self.assertEqual(
                            texte.startsprache(
                                "en" if sprache == "de" else "de",
                                ["--cli", *argumente, "--ppm", "7"], "pt_PT",
                            ),
                            sprache,
                        )

    def test_cli_fehler_werden_nicht_still_ignoriert(self):
        for argumente in (["--language", "pt"], ["--sprache"], ["--language="]):
            with self.subTest(argumente=argumente), redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit) as fehler:
                    texte.startsprache("de", argumente, "pt_PT")
                self.assertEqual(fehler.exception.code, 2)

    def test_explizite_argumente_verhindern_zugriff_auf_testprogramm_argumente(self):
        with mock.patch.object(sys, "argv", ["programm", "--language", "en"]):
            self.assertEqual(texte.startsprache(None, [], "de_DE"), "de")
            self.assertEqual(texte.startsprache(None, None, "de_DE"), "en")

    def test_sprachwechsel_und_unbekannte_rohdaten(self):
        rohtext = "TESTSTATION ÄÖÜß {unbekannt}: 395.625 MHz"
        texte.sprache_festlegen("en")
        self.assertEqual(texte.aktuelle_sprache(), "en")
        self.assertEqual(texte.übersetzen("Einstellungen"), "Settings")
        self.assertEqual(texte.übersetzen(rohtext), rohtext)
        texte.sprache_festlegen("de")
        self.assertEqual(texte.übersetzen("Einstellungen"), "Einstellungen")
        with self.assertRaises(ValueError):
            texte.sprache_festlegen("pt")
        self.assertEqual(texte.aktuelle_sprache(), "de")

    def test_platzhalter_formatierung_und_gerätedaten_bleiben_erhalten(self):
        texte.sprache_festlegen("en")
        self.assertEqual(
            texte.übersetzen("Frequenz: {wert0:.3f} MHz", wert0=395.625),
            "Frequency: 395.625 MHz",
        )
        gerät = "Einstellungen {RTL-SDR} ÄÖÜß"
        self.assertEqual(
            texte.übersetzen("Konnte {wert0} nicht ausführen: {wert1}",
                             wert0=gerät, wert1="Fehler {Code}"),
            f"Could not run {gerät}: Fehler {{Code}}",
        )

    def test_copyright_im_erstellungsjahr_und_folgejahr(self):
        self.assertEqual(texte.copyright_text(2026), "© 2026 Erik Schauer, do1ffe@darc.de")
        self.assertEqual(texte.copyright_text(2027), "© 2026 - 2027 Erik Schauer, do1ffe@darc.de")


class OberflächeTests(unittest.TestCase):
    def test_direktspektrum_mit_testton(self):
        from io import BytesIO
        from types import SimpleNamespace
        w = self._neues_fenster()
        w.schnellstart_einrichten()
        s = w.schnell
        s.takt.stop()
        s.aktiv = True
        s.hz = 420000000
        d = s.dekoder = self.gui.TetraDecoder()
        d.kanalspektrum.connect(s._kanalspektrum)
        d._running.set()
        np = self.gui.np
        # Nur den Messblock aus dem eingebetteten eigenen GNU-Radio-Skript ausführen.
        quelle = self.gui._TETRA_CHANNELIZER_SCRIPT
        teil = quelle[quelle.index("class Kanalpegel"):quelle.index("class tetra_channelizer")]
        class Block:
            def __init__(self, **optionen):
                pass
        raum = dict(os=os, sys=sys, np=np, out_rate=36000, gr=SimpleNamespace(sync_block=Block))
        exec(teil, raum)
        ausgabe = StringIO()
        with redirect_stderr(ausgabe), mock.patch.dict(os.environ, {"TETRA_SPEKTRUM": "1"}):
            signal = np.exp(2j * np.pi * np.arange(7424) * 8 / 256)
            raum["Kanalpegel"]().work([signal], [])
        d._pegel_lesen(SimpleNamespace(stderr=BytesIO(ausgabe.getvalue().encode())))
        s._spektrum()
        self.assertEqual(s.kurve.wert.xy[0], s.hz + 1125)
        d.kanalspektrum.emit(36000, np.zeros(256))
        self.assertEqual(len(s.kurve.zeilen), 2)
        self.assertIn("Ohne PCM", w._diagnosetext())
        w.sprachwahl_oben.setCurrentIndex(1)
        self.assertEqual(s.diagramm.windowTitle(), "Channel spectrum")
        with mock.patch.object(s, "_weiter") as wechsel:
            s.kurve.abstimmen.emit(421012500)
            wechsel.assert_called_once()
            self.assertEqual(s.warteschlange[0]["frequency_hz"], 421012500)
        d._running.clear()
        s.dekoder = None
        s.aktiv = False
        s.stoppen()
        self.assertEqual(len(s.kurve.raster), 0)
        self.assertEqual(s.spektrumhinweis.text(), "Reception stopped")
        s.diagramm.close()

    def test_instrumente_und_zeitablauf(self):
        fenster = self._neues_fenster()
        fenster.schnellstart_einrichten()
        leiste = fenster.schnell.instrumente
        messung = self.gui.Empfangsqualität()
        messung.symbole.append((10, 18, 14))
        backend = self.gui.WindowsLiveAudio(lambda _: None, lambda _: None)
        with mock.patch.object(self.gui.time, "monotonic", return_value=10):
            backend.rahmen("TD-TAKT 348 2 4 0")
            backend.rahmen("TD-RAHMEN 5 2 6 " + "1"*216)
            backend.rahmen("TD-RAHMEN 6 4 7 " + "1"*432)
        leiste.messen(10, messung, backend, 16384)
        self.assertEqual(leiste.plätze, (False, True, False, True))
        self.assertEqual(leiste.stufe, 2)
        self.assertEqual(leiste.spitze, .5)
        self.assertEqual(leiste.takt, (348, 2, 4, 0))
        leiste.messen(20, messung, backend, 0)
        self.assertFalse(any(leiste.plätze))
        self.assertIsNone(leiste.stufe)
        self.assertIsNone(leiste.takt)
        self.assertEqual(len(leiste.punkte), 1)
        leiste.messen(71, messung, backend, 0)
        self.assertFalse(leiste.punkte)

    def test_sortierung_und_tabellensuche(self):
        fenster = self._neues_fenster()
        fenster.schnellstart_einrichten()
        s = fenster.schnell
        for nummer in (200, 30, 101):
            s._sammeln(420000000, f"SSI={nummer}", True)
        s._anzeigen()
        s.tabelle.sortItems(2, self.gui.QtCore.Qt.AscendingOrder)
        self.assertEqual(s.tabelle.item(0, 2).text(), "30")
        s.tabellensuche.setText("101")
        s._sammeln(420000000, "SSI=101", True)
        s._sammeln(420000000, "SSI=15", True)
        s._anzeigen()
        sichtbar = [i for i in range(4) if not s.tabelle.isRowHidden(i)]
        self.assertEqual(sichtbar, [2])
        self.assertEqual(s.tabelle.item(2, 3).text(), "2")
        s.tabelle.sortItems(2, self.gui.QtCore.Qt.DescendingOrder)
        self.assertFalse(s.tabelle.isRowHidden(1))
        s.tabellensuche.clear()
        self.assertFalse(s.auswahl)
        self.assertTrue(all(not s.tabelle.isRowHidden(i) for i in range(4)))
        s._aktivität(self.gui.time.monotonic()+4)
        self.assertFalse(s.frisch)

    def test_gleiche_maße_beim_designwechsel(self):
        f = self._neues_fenster()
        f.schnellstart_einrichten()
        s = f.schnell
        s.modus.setCurrentIndex(1)
        f.resize(1242, 806)
        f.show()
        maße = []
        for index in (2, 1):
            f.design_oben.setCurrentIndex(index)
            self.anwendung.processEvents()
            maße.append([(feld.size(), feld.font().pointSizeF()) for feld in
                         (f.design_oben, s.frequenz, s.abgleich, s.aufnahme)])
        self.assertEqual(*maße)

    def test_details_aufnahme_und_kompaktmodus(self):
        fenster = self._neues_fenster()
        fenster.schnellstart_einrichten()
        s = fenster.schnell
        s._sammeln(420000000, "D-SDS DATA", True)
        s._anzeigen()
        s.mehr.setChecked(True)
        self.assertIn("D-SDS DATA", s.detailfeld.toPlainText())
        s._sammeln(420000000, "D-LOCATION UPDATE ACCEPT", True)
        s._anzeigen()
        self.assertIn("D-SDS DATA", s.detailfeld.toPlainText())
        s.rohdaten.setChecked(True)
        self.assertIn("D-SDS DATA", s.detailfeld.toPlainText())
        s.mehr.setChecked(False)
        s.mehr.setChecked(True)
        self.assertIn("D-LOCATION", s.detailfeld.toPlainText())
        s.aufnahme.setChecked(True)
        self.assertIn("Wartet", s.aufnahme.text())
        s.aufnahme.setChecked(False)
        fenster.kompakt.setChecked(True)
        self.assertTrue(s.tonqualität.isHidden())
        s.technik.setChecked(True)
        self.assertFalse(s.tonqualität.isHidden())
        for index in (2, 1, 0):
            fenster.design_oben.setCurrentIndex(index)
            self.assertEqual(fenster.theme_combo.currentIndex(), index)
            self.assertEqual(fenster.config["theme"], ("system", "light", "dark")[index])
        with mock.patch.object(self.gui, "system_dunkel", return_value=True):
            fenster._system_design()
            self.assertTrue(s.instrumente.dunkel)
        fenster.sprachwahl_oben.setCurrentIndex(1)
        self.assertEqual(fenster.kompakt.text(), "Compact")
        self.assertIn("Record", s.aufnahme.text())

    def test_offline_paket_startet_sich_nicht_als_pip(self):
        prüfung = self.gui.SetupWorker()
        self.assertNotIn("qdarkstyle", prüfung.PY_MODULES)
        with ExitStack() as rahmen:
            rahmen.enter_context(mock.patch.object(self.gui.sys, "frozen", True, create=True))
            rahmen.enter_context(mock.patch.object(self.gui.shutil, "which", return_value="vorhanden"))
            rahmen.enter_context(mock.patch.object(self.gui, "_official_osmo_decoder_available", return_value=True))
            rahmen.enter_context(mock.patch.object(prüfung, "_has_module", return_value=False))
            starten = rahmen.enter_context(mock.patch.object(prüfung, "_run_cmd"))
            skript = rahmen.enter_context(mock.patch.object(prüfung, "_run_install_script"))
            rahmen.enter_context(mock.patch("builtins.open", mock.mock_open()))
            prüfung.run()
            starten.assert_not_called()
            skript.assert_not_called()

    def test_lautsprecher_und_aufnahme(self):
        import struct
        f = self._neues_fenster()
        f.schnellstart_einrichten()
        s = f.schnell
        p = s.spieler
        block = struct.pack("<hh", -32000, 16000)
        s.stummschalter.setChecked(False)
        s.lautstärke.setValue(50)
        self.assertEqual(p._ausgabepegel(block), struct.pack("<hh", -16000, 8000))
        s.stummschalter.click()
        self.assertEqual(p._ausgabepegel(block), bytes(4))
        s.lautstärke.setValue(25)
        self.assertEqual(p._ausgabepegel(block), bytes(4))
        self.assertTrue(f.config["direkt_stumm"])
        s.stummschalter.click()
        self.assertEqual(p._ausgabepegel(block), struct.pack("<hh", -8000, 4000))
        s.lautstärke.setValue(100)
        self.assertEqual(p._ausgabepegel(block), block)
        s.lautstärke.setValue(0)
        self.assertEqual(p._ausgabepegel(block), bytes(4))

    def test_direktaufnahme_ohne_doppeltes_pcm(self):
        w = self._neues_fenster()
        w.schnellstart_einrichten()
        s = w.schnell
        spieler = s.spieler
        s.stummschalter.setChecked(True)
        spieler._stream = mock.Mock()
        with mock.patch.object(self.gui, "Aufnahme") as datei:
            spieler.puffer.einfügen(b"vorher")
            s.aufnahme.setChecked(True)
            spieler.puffer.einfügen(b"eins")
            datei.return_value.anzahl = 61*8000
            datei.return_value.rate = 8000
            s._anzeigen()
            self.assertIn("01:01", s.aufnahme.text())
            spieler.puffer.einfügen(b"zwei")
            s.aufnahme.setChecked(False)
            spieler.puffer.einfügen(b"danach")
            s._anzeigen()
            self.assertEqual(datei.return_value.writeframes.call_args_list,
                             [mock.call(b"eins"), mock.call(b"zwei")])
            datei.return_value.close.assert_called_once()
        spieler._stream = None

    def test_lange_audioanzeige_bei_parallelen_rufen(self):
        fenster = self._neues_fenster()
        fenster.schnellstart_einrichten()
        s = fenster.schnell
        s.takt.stop()
        s.tabelle.setRowCount(100)
        s.netzinfo.setText("262/257")
        s.netzinfo.show()
        s.empfangsanzeige.setText("CRC OK 113/138")
        s.empfangsanzeige.show()
        fenster.show()
        puffer = self.gui.Audiopuffer()
        puffer.unterläufe, puffer.treiber = 25, 14
        puffer.letzte_lücke, puffer.längste_lücke = 346, 459
        puffer.fehlende_bytes = 4780 * 16
        for breite, höhe in ((1242, 818), (1024, 768), (1242, 818)):
            fenster.resize(breite, höhe)
            for index in (1, 0):
                fenster.sprachwahl_oben.setCurrentIndex(index)
                self.gui._direkt_setzen(s.tonqualität, puffer.anzeige()[0])
                self.gui._direkt_setzen(s.sprecher, "\n".join(
                    f"Ruf {nr} · Absender SSI 1234567 → Empfänger SSI 7654321" for nr in (1, 2)))
                s.kanal.setText("SSI 1234567")
                for _ in range(3):
                    self.anwendung.processEvents()
                for feld in (s.sprecher, s.tonqualität, s.kanal):
                    self.assertGreaterEqual(feld.height(), feld.heightForWidth(feld.width()))
                self.assertLess(s.tonqualität.geometry().bottom(), s.kanal.y())
                self.assertGreaterEqual(s.tabelle.viewport().height(), 2 * s.tabelle.rowHeight(0))
                self.assertLess(s.tabelle.viewport().height() % s.tabelle.rowHeight(0),
                                s.tabelle.viewport().height() // s.tabelle.rowHeight(0))

    def test_version_in_beiden_sprachen_und_ansichten(self):
        fenster = self._neues_fenster()
        fenster.schnellstart_einrichten()
        version = (Path(self.gui.__file__).parent / "VERSION").read_text("ascii").strip()
        self.assertRegex(version, r"^\d+\.\d+\.\d+\.\d+$")
        for index, name in ((1, "SDR Scanner"), (0, "SDR-Scanner")):
            fenster.sprachwahl_oben.setCurrentIndex(index)
            for erweitert in (True, False):
                fenster.erweitert.setChecked(erweitert)
                self.assertIn(name, fenster.windowTitle())
                self.assertTrue(fenster.windowTitle().endswith(version))

    def test_englischer_start_mit_kopfzeile(self):
        with mock.patch.object(sys, "argv", ["programm", "--language", "en"]):
            fenster = self._neues_fenster()
            fenster.schnellstart_einrichten()
        fenster.resize(1024, 768)
        fenster.show()
        self.anwendung.processEvents()
        s = fenster.schnell
        self.assertEqual(fenster.sprachwahl_oben.currentData(), "en")
        self.assertEqual(s.stick.text(), "Start SDR")
        self.assertEqual(s.status.text(), "Start the SDR first.")
        self.assertEqual(s.sds_fenster.knopf.text(), "SDS messages")
        self.assertIn("downlink", s.bereich.currentText())
        self.assertIn("Prebuffer", s.tonqualität.text())
        self.assertIn("Callback delay", s.tonqualität.toolTip())
        self.assertLess(fenster.sprachwahl_oben.geometry().right(), fenster.erweitert.x())
        self.assertGreater(fenster.sprachwahl_oben.x(), fenster.width() // 2)
        fenster.erweitert.setChecked(True)
        self.assertTrue(fenster.sprachwahl_oben.isVisible())
        fenster.sprachwahl_oben.setCurrentIndex(0)
        self.assertEqual(s.stick.text(), "Stick starten")
        self.assertEqual(s.sds_fenster.knopf.text(), "SDS-Nachrichten")

    def test_sprache_im_direktempfang(self):
        fenster = self._neues_fenster()
        fenster.schnellstart_einrichten()
        s = fenster.schnell
        s.ablage = str(self.profil / "Sprache.csv")
        s.aktiv = True
        s.frequenz.setValue(421.0375)
        s.modus.setCurrentIndex(1)
        bits = "001001000111" + f"{3:014b}" + "0"*21 + "100101" + f"{567:024b}" + "0"
        s._sammeln(421037500, f"RESOURCE Encr=0 l2_len={len(bits)} Addr=SSI(123): {bits}", True)
        s._anzeigen()
        vorher = s.sprecher.text()
        for dialog in (s.sds_fenster, fenster.sds_fenster):
            dialog.aufnehmen("12:00 · ", "Kurznachricht von SSI 567 · „Ruf an alle Geräte 1,2“")
        fenster.sprachwahl_oben.setCurrentIndex(1)
        self.assertEqual(fenster.sprachwahl.currentData(), "en")
        self.assertEqual(fenster.erweitert.text(), "Advanced")
        self.assertEqual(s.modus.currentText(), "Single frequency")
        self.assertEqual(s.frequenz.value(), 421.0375)
        self.assertEqual(s.tabelle.horizontalHeaderItem(5).text(), "Network operator")
        self.assertIn("Sender SSI 567 → Recipient SSI 123", s.sprecher.text())
        self.assertIn("Incoming call", s.protokoll.toPlainText())
        s.rohdaten.setChecked(True)
        self.assertIn("Resource  ·  RESOURCE Encr=0", s.protokoll.toPlainText())
        self.assertIn(bits, s.protokoll.toPlainText())
        s.rohdaten.setChecked(False)
        self.assertIn("Recipient SSI 123", s.rufeinträge[0].text())
        self.assertEqual(s.meldungsfilter["netz"].text(), "Network messages to all devices")
        self.assertIn("421.0375", s.tabelle.item(0, 0).text())
        for dialog in (s.sds_fenster, fenster.sds_fenster):
            self.assertEqual(dialog.windowTitle(), "SDS messages")
            self.assertIn("Short message from SSI 567 · “Ruf an alle Geräte 1,2”",
                          dialog.ansichten.widget(1).toPlainText())
        s._fortschritt("Empfang · 421,0375 MHz · Einzelfrequenz")
        self.assertEqual(s.status.text(), "Receiving · 421.0375 MHz · Single frequency")
        fenster.sprachwahl.setCurrentIndex(0)
        self.assertEqual(fenster.sprachwahl_oben.currentData(), "de")
        self.assertEqual(s.sprecher.text(), vorher)
        self.assertIn("Eingehender Ruf", s.protokoll.toPlainText())
        self.assertTrue(s.aktiv)
        s.stoppen()

    def test_rufanzeige_im_direktempfang(self):
        fenster = self._neues_fenster()
        fenster.schnellstart_einrichten()
        s = fenster.schnell
        s.ablage = str(self.profil / "Ruf.csv")
        s.aktiv = True
        bits = "001001000111" + f"{3:014b}" + "0"*21 + "100101" + f"{567:024b}" + "0"
        s._sammeln(421037500, f"RESOURCE Encr=0 l2_len={len(bits)} Addr=SSI(123): {bits}", True)
        s._anzeigen()
        self.assertIn("Absender SSI 567", s.sprecher.text())
        self.assertIn("Empfänger SSI 123", s.sprecher.text())
        self.assertTrue(s.rufliste.isEnabled())
        self.assertIn("Absender SSI 567 → Empfänger SSI 123", s.rufeinträge[0].text())
        self.assertEqual(sum(a.isVisible() for a in s.rufeinträge), 1)
        s._zurücksetzen()
        self.assertFalse(s.rufliste.isEnabled())
        self.assertFalse(any(a.text() for a in s.rufeinträge))
        self.assertNotIn("567", s.sprecher.text())
        s.stoppen()

    def test_audio_ohne_ereignisschleife(self):
        import threading
        dekoder = self.gui.TetraDecoder()
        dekoder.direktton = True
        puffer = dekoder.direktpuffer = self.gui.Audiopuffer()
        daten = b"\x00\x01" * 480
        empfangen = []
        dekoder.audio.connect(empfangen.append, self.gui.QtCore.Qt.QueuedConnection)
        def liefern():
            for _ in range(4):
                dekoder._pcm_weitergeben(daten)
        arbeit = threading.Thread(target=liefern)
        arbeit.start()
        arbeit.join(2)
        self.assertFalse(arbeit.is_alive())
        self.assertEqual(empfangen, [])
        with mock.patch("audiopuffer.time.monotonic", return_value=puffer.beginn + .25):
            self.assertEqual(puffer.abholen(1920), daten * 4)
        dekoder.direktpuffer = None
        liefern()
        self.anwendung.processEvents()
        self.assertEqual(empfangen, [])
        self.assertEqual(puffer.pegel()[2:], (256, 256))
        dekoder.direktton = False
        liefern()
        self.anwendung.processEvents()
        self.assertEqual(empfangen, [daten] * 4)
        self.assertFalse(puffer.daten)

    def test_empfangsqualität(self):
        messung = self.gui.Empfangsqualität()
        with mock.patch.object(self.gui.time, "monotonic", return_value=0) as uhr:
            messung.erfassen("TMV-UNITDATA.ind CRC=1")
            messung.erfassen("CRC COMP: 0x0000 UNKNOWN")
            self.assertIn("keine CRC", messung.anzeige())
            messung.erfassen("CRC COMP: 0x1d0f OK")
            self.assertIn("100,0 %", messung.anzeige())
            uhr.return_value = 1
            messung.erfassen("CRC COMP: 0xABCD WRONG")
            self.assertIn("50,0 % · CRC OK 1/2", messung.anzeige())
            uhr.return_value = 5
            self.assertIn("0,0 % · CRC OK 0/1", messung.anzeige())
            uhr.return_value = 6
            self.assertIn("keine CRC", messung.anzeige())

    def test_signalqualitaet_ersetzt_crc_und_veraltet(self):
        messung = self.gui.Empfangsqualität()
        with mock.patch.object(self.gui.time, "monotonic", return_value=0) as uhr:
            messung.erfassen("CRC COMP: 0x1d0f OK")
            messung.symbolwerte(b"QUALITAET nan 0")
            self.assertIn("keine aktuellen Messwerte", messung.signalanzeige())
            messung.symbolwerte(b"QUALITAET 20.000 11.000\r\n")
            messung.symbolwerte(b"QUALITAET 16.000 15.000")
            self.assertEqual(messung.signalanzeige(), "Signalqualität · SNR ≈ 18,0 dB · EVM 13,0 %")
            self.assertIn("16,0 / 20,0", messung.signal(verlauf=True))
            uhr.return_value = 2
            self.assertIn("keine aktuellen Messwerte", messung.signalanzeige())
            self.assertIn("CRC OK 1/1", messung.anzeige())

    def test_signalqualitaet_konstellation(self):
        from scripts.signalqualitaet import auswerten
        import numpy as np
        self.assertIsNone(auswerten(np.zeros(4096)))
        self.assertIsNone(auswerten(np.ones(64) * (1 + 1j)))
        symbole = np.tile([1+1j, 1-1j, -1-1j, -1+1j], 1024)
        fehler = np.tile([.1, -.1], 2048)
        snr, evm = auswerten(symbole * (1 + fehler))
        self.assertAlmostEqual(evm, 10)
        self.assertAlmostEqual(snr, 21.09029996)
        schlechter, grösser = auswerten(symbole * (1 + 2 * fehler))
        self.assertLess(schlechter, snr)
        self.assertGreater(grösser, evm)

    def test_auto_mp3_freigabe_und_abstände(self):
        d = self.gui.TetraDecoder()
        d.direktton = True
        d.direktpuffer = mock.Mock()
        d.auto_mp3 = mock.Mock()
        b = d._live_audio_backend = self.gui.WindowsLiveAudio(lambda _: None, lambda _: None)
        b.kanal = mock.Mock()
        b.kanal.stdin.write.return_value = 1380
        b._running.set()
        b.set_clear_audio()
        ton = b"\1\2" * 160
        d._pcm_weitergeben(ton)
        d.auto_mp3.einfügen.assert_not_called()
        for nummer in (4, 8, 16, 28):
            b.rahmen(f"TD-RAHMEN {nummer} 1 5 " + "10" * 216)
        self.assertEqual((b.doppelabstände, b.dreifachabstände), (1, 1))
        d._pcm_weitergeben(ton)
        b.sprachzeit -= 1
        d._pcm_weitergeben(ton)
        b.set_encrypted()
        d._pcm_weitergeben(ton)
        d.direktpuffer = None
        d._pcm_weitergeben(ton)
        d.auto_mp3.einfügen.assert_called_once_with(ton, (1, 5))

    def test_vier_decoder_und_verschlüsselung(self):
        ton = self.gui.Vierkanalton()
        gruppe = self.gui.ZeitschlitzDecoder(self.gui.WindowsLiveAudio, lambda _: None, lambda: ton, "safe")
        for kanal in gruppe.kanäle:
            kanal.kanal = mock.Mock()
            kanal.kanal.stdin.write.return_value = 1380
            kanal._running.set()
        gruppe.set_clear_audio()
        gruppe.ressourcen("RESOURCE Encr=0 Addr=SSI + Usage Marker(123/U6)", False)
        for i in range(4):
            gruppe.rahmen(f"TD-RAHMEN {i+1} {i+1} {i+4} " + "10"*216)
            gruppe.kanäle[i].audio_callback(bytes(320))
        self.assertEqual([k.vollrahmen for k in gruppe.kanäle], [1]*4)
        self.assertEqual(ton.kennungen, [None, None, 123, None])
        self.assertTrue(gruppe.ressourcen("RESOURCE Encr=1 Addr=SSI + Usage Marker(123/U6)", True))
        gruppe.set_clear_audio()
        for kanal in gruppe.kanäle:
            kanal.audio_callback(bytes(320))
        self.assertEqual([p.eingang for p in ton.puffer], [640, 640, 320, 640])
        gruppe.set_encrypted()
        self.assertTrue(all(ton.gesperrt))

    def test_zeitschlitzhilfe(self):
        f = self._neues_fenster()
        f.schnellstart_einrichten()
        f.schnell.platztaste.click()
        d = f.schnell.platzdialog
        qt = self.gui.QtCore
        self.anwendung.sendEvent(d, qt.QEvent(qt.QEvent.EnterWhatsThisMode))
        self.anwendung.processEvents()
        self.assertTrue(d.hilfe.isVisible())
        self.assertIn("100 %", d.hilfe.findChild(self.gui.QtWidgets.QTextBrowser).toPlainText())
        d.hilfe.accept()
        self.assertTrue(d.isVisible())
        d.close()

    def test_historie_je_frequenz(self):
        f = self._neues_fenster()
        f.schnellstart_einrichten()
        s = f.schnell
        s._platzfrequenz(420000000)
        s.platzverlauf.merke(1, "daten")
        s._platzfrequenz(421000000)
        self.assertFalse(any(s.platzverlauf.zeiten))
        s.platzverlauf.merke(2, "netz")
        s._platzfrequenz(420000000)
        s.platztaste.click()
        self.assertIn("○ Daten", s.historie[1].text())
        self.assertNotIn("Netz", s.historie[2].text())
        self.assertFalse(any(aktuell for _, aktuell in s.platzverlauf.stand(self.gui.time.monotonic(), True)))
        s.platzdialog.close()

    def test_syncverlauf_und_audio(self):
        m = self.gui.Vierkanalton()
        d = self.gui.ZeitschlitzDecoder(self.gui.WindowsLiveAudio, lambda _: None, lambda: m, "safe")
        for _ in range(12):
            d.rahmen("TD-TAKT 350 0 0 0")
        m.puffer[3].unterläufe = 2
        d.rahmen("TD-TAKT 328 22 5 0")
        d.rahmen("TD-TAKT ungültig")
        self.assertEqual(len(d.taktverlauf), 12)
        self.assertEqual(d.taktverlauf[-1][1:], ((328, 22, 5, 0), (0, 0, 0, 2)))
        d.rahmen("TD-TAKT 350 0 0 0")
        self.assertEqual(d.taktverlauf[-1][2], (0, 0, 0, 0))

    def test_aufnahmeknopf_breite(self):
        f = self._neues_fenster()
        f.schnellstart_einrichten()
        f.resize(1242, 806)
        f.show()
        s = f.schnell
        for design in (1, 2):
            f.design_oben.setCurrentIndex(design)
            for sprache in (0, 1):
                f.sprachwahl_oben.setCurrentIndex(sprache)
                for aktiv in (False, True):
                    s.aufnahme.setChecked(aktiv)
                    self.anwendung.processEvents()
                    self.assertGreaterEqual(s.aufnahme.width(),
                        s.aufnahme.fontMetrics().horizontalAdvance(s.aufnahme.text()) + 20)

    def test_platzdialog(self):
        f = self._neues_fenster()
        f.schnellstart_einrichten()
        s = f.schnell
        s.mischer = self.gui.Vierkanalton()
        s.platztaste.click()
        s.platzwahl.setCurrentIndex(5)
        s.vorrang.setText("123, 456, 123")
        s.platzfelder[1][2].click()
        s.platzfelder[2][3].setValue(33)
        self.assertEqual(s.mischer.wahl, 5)
        self.assertEqual(s.mischer.priorität, (123, 456))
        self.assertEqual(s.mischer.regler, (100, 0, 33, 100))
        s.platzdialog.close()

    def test_windows_rahmen_nur_bei_freigabe(self):
        import struct
        backend = self.gui.WindowsLiveAudio(lambda text: None, lambda daten: None)
        backend.kanal = mock.Mock()
        backend.kanal.stdin.write.return_value = 1380
        backend._running.set()
        rahmen = "TD-RAHMEN 4 1 5 " + "10" * 216
        self.assertTrue(backend.rahmen(rahmen))
        backend.kanal.stdin.write.assert_not_called()
        backend.set_clear_audio()
        backend.rahmen(rahmen[:-1])
        backend.rahmen(rahmen)
        backend.set_encrypted()
        backend.rahmen(rahmen.replace("4 1", "8 1"))
        backend.kanal.stdin.write.assert_called_once()
        block = struct.unpack("<690h", backend.kanal.stdin.write.call_args.args[0])
        self.assertEqual(block[::115], tuple(range(0x6B21, 0x6B27)))
        self.assertEqual(block[1:3], (-127, 127))

    def test_zeitschlitz_teilrahmen_und_wechsel(self):
        import struct
        backend = self.gui.WindowsLiveAudio(lambda text: None, lambda daten: None)
        backend.kanal = mock.Mock()
        backend.kanal.stdin.write.return_value = 1380
        backend._running.set()
        backend.set_clear_audio()
        for nummer, schlitz, nutzung, länge in (
            (1, 1, 6, 432), (2, 2, 6, 432), (3, 3, 8, 432),
            (5, 1, 6, 216), (5, 1, 6, 432), (9, 1, 7, 432),
            (13, 1, 6, 432), (14, 2, 6, 216), (26, 2, 8, 432),
            (27, 0, 7, 432), (28, 4, 3, 432), (29, 1, 5, 215),
        ):
            backend.rahmen(f"TD-RAHMEN {nummer} {schlitz} {nutzung} " + "1" * länge)
        blöcke = [struct.unpack("<690h", r.args[0]) for r in backend.kanal.stdin.write.call_args_list]
        self.assertEqual([b[-1] for b in blöcke], [0x5440, 0x5441, 0x5440, 0x5442])
        werte = [blöcke[1][1 + i + i // 114] for i in range(432)]
        self.assertEqual(werte, [0] * 216 + [-127] * 216)
        self.assertEqual((backend.vollrahmen, backend.teilrahmen, backend.fremdrahmen), (3, 1, 5))
        self.assertEqual(backend.sprachkanal, (2, 8))
        self.assertTrue(backend.rahmen("TD-TAKT 340 10 3 0"))
        self.assertEqual(backend.taktwerte, (340, 10, 3, 0))
        backend.rahmen("TD-TAKT ungültig")
        self.assertEqual(backend.taktwerte, (340, 10, 3, 0))

    def test_live_blockgröße(self):
        dekoder = self.gui.TetraDecoder()
        self.assertNotIn("-b", dekoder._rtl_sdr_cmd(421037500))
        befehl = dekoder._rtl_sdr_cmd(421037500, live_audio=True)
        self.assertEqual(befehl[befehl.index("-b") + 1], "65536")
        self.assertEqual(befehl[-1], "-")

    @classmethod
    def setUpClass(cls):
        cls.umgebung = ExitStack()
        cls.addClassCleanup(cls.umgebung.close)
        cls.profil = Path(cls.umgebung.enter_context(tempfile.TemporaryDirectory()))
        cls.umgebung.enter_context(mock.patch.dict(os.environ, {
            "HOME": str(cls.profil), "USERPROFILE": str(cls.profil),
            "QT_QPA_PLATFORM": "offscreen", "MPLCONFIGDIR": str(cls.profil / "matplotlib"),
        }))
        cls.umgebung.enter_context(mock.patch.object(sys, "argv", ["sprachtests"]))
        cls.gui = importlib.import_module("sdr_gui")
        cls.anwendung = cls.gui.QtWidgets.QApplication.instance()
        if cls.anwendung is None:
            cls.anwendung = cls.gui.QtWidgets.QApplication(["sprachtests"])
        cls.anwendung.setQuitOnLastWindowClosed(False)
        cls.umgebung.enter_context(mock.patch.object(cls.gui, "CONFIG_FILE", str(cls.profil / "konfiguration.json")))
        cls.addClassCleanup(cls._protokoll_schließen)

    @classmethod
    def _protokoll_schließen(cls):
        # Windows kann temporäre Dateien nur nach dem Schließen des Handlers löschen.
        for protokoll in list(cls.gui.logger.handlers):
            dateiname = getattr(protokoll, "baseFilename", "")
            if dateiname and Path(dateiname).is_relative_to(cls.profil):
                cls.gui.logger.removeHandler(protokoll)
                protokoll.close()

    def setUp(self):
        self.sperren = ExitStack()
        (self.profil / "TetraScans" / "Bereichssuche.json").unlink(missing_ok=True)
        self.addCleanup(self.sperren.close)
        self.addCleanup(texte.sprache_festlegen, "de")
        texte.sprache_festlegen("de")
        self.fenster = []
        self.addCleanup(self._fenster_schließen)
        self.gui.save_config({
            "language": "de", "ui_profile_version": 3,
            "calibrate_on_start": False, "scheduler_enabled": False,
        })
        for name in ("Popen", "run", "check_call", "check_output"):
            self.sperren.enter_context(mock.patch.object(
                self.gui.subprocess, name,
                side_effect=AssertionError("Externe Programme sind im Sprachtest gesperrt."),
            ))
        self.sperren.enter_context(mock.patch.object(
            self.gui.pyaudio, "PyAudio", side_effect=AssertionError("Audiogeräte sind gesperrt.")
        ))
        self.sperren.enter_context(mock.patch.object(
            self.gui.SetupWorker, "detect_missing_requirements", return_value=([], [], [])
        ))
        self.sperren.enter_context(mock.patch.object(self.gui.SetupWorker, "decoder_notice", return_value=None))
        for klasse in (
            self.gui.SetupWorker, self.gui.CalibrationWorker, self.gui.TetraSignalSearchWorker,
            self.gui.SDRScanner, self.gui.TetraDecoder, self.gui.AudioPlayer,
            self.gui.DecodedAudioPlayer,
        ):
            self.sperren.enter_context(mock.patch.object(
                klasse, "start", side_effect=AssertionError("Worker und Hardwarestarts sind gesperrt.")
            ))
        for name in (
            "_official_osmo_decoder_available", "_native_osmo_tools_available",
            "_legacy_osmo_decoder_available", "_legacy_audio_decoder_available",
        ):
            self.sperren.enter_context(mock.patch.object(self.gui, name, return_value=False))
        self.sperren.enter_context(mock.patch.object(self.gui, "_available_gain_values", return_value=[0.0, 14.4, 49.6]))
        self.sperren.enter_context(mock.patch.object(
            self.gui, "list_sdr_devices", return_value=[("Testgerät ÄÖÜß", 0), ("Einstellungen", 1)]
        ))
        self.sperren.enter_context(mock.patch.object(self.gui.QtCore.QTimer, "singleShot", return_value=None))
        self.sperren.enter_context(mock.patch.object(
            self.gui.MainWindow, "send_telegram", side_effect=AssertionError("Telegram ist gesperrt.")
        ))
        if self.gui.requests is not None:
            self.sperren.enter_context(mock.patch.object(
                self.gui.requests.sessions.Session, "request",
                side_effect=AssertionError("Netzwerkzugriffe sind gesperrt."),
            ))

    def _fenster_schließen(self):
        for fenster in reversed(self.fenster):
            fenster.close()
            fenster.deleteLater()
        self.anwendung.processEvents()

    def _neues_fenster(self):
        fenster = self.gui.MainWindow()
        self.fenster.append(fenster)
        self.anwendung.processEvents()
        return fenster

    def test_sds_fenster(self):
        from test_meldungstext import sds
        haupt = self._neues_fenster()
        dialog = haupt.sds_fenster
        nachricht = sds(bytes([2, 1]) + "Grüße".encode("latin1"))
        haupt._append_tetra(nachricht)
        dialog.knopf.click()
        self.assertTrue(dialog.isVisible())
        self.assertIn("Grüße", dialog.ansichten.currentWidget().toPlainText())
        dialog.close()
        haupt._append_tetra(sds(bytes([99, 1, 2])))
        haupt._append_tetra("CRC=0 " + nachricht)
        haupt._append_tetra(nachricht.replace("Encr=0", "Encr=1"))
        dialog.knopf.click()
        self.assertEqual(dialog.ansichten.currentWidget().blockCount(), 2)
        dialog.nur_text.click()
        self.assertEqual(dialog.ansichten.currentWidget().blockCount(), 1)
        dialog.leeren()
        self.assertFalse(dialog.ansichten.currentWidget().toPlainText())

    def test_sds_empfangsformate(self):
        from test_meldungstext import rahmen
        haupt = self._neues_fenster()
        dialog = haupt.sds_fenster
        for länge, kopf, erwartet in (
            (81, "03", "Protokoll 3 · 81 Bit"),
            (84, "0A 00", "LIP-Kurzpositionsbericht"),
            (120, "C0 00 FF", "Referenz 255 · 96 Bit Nutzdaten"),
            (72, "C0 00 00", "Referenz 0 · 48 Bit Nutzdaten"),
        ):
            daten = "".join(f"{wert:08b}" for wert in bytes.fromhex(kopf))
            bits = "00011" + "01001111" + "01" + f"{42:024b}11{länge:011b}"
            zeile = rahmen(bits + daten.ljust(länge, "0") + "0")
            haupt._append_tetra(zeile)
            self.assertIn(erwartet, dialog.ansichten.widget(0).toPlainText())
            haupt._append_tetra("CRC=0 " + zeile)
            haupt._append_tetra(zeile.replace("Encr=0", "Encr=1"))
        self.assertEqual(dialog.ansichten.widget(0).blockCount(), 4)
        self.assertFalse(dialog.ansichten.widget(1).toPlainText())

    def test_schnellstart_kennungen(self):
        lesen = self.gui.empfangskennungen
        self.assertEqual(lesen("RESOURCE Encr=0 Addr=SSI(16777215)"), {("Rundruf", "16777215")})
        self.assertEqual(lesen("GSSI=04001105 ISSI=02001082"), {("GSSI", "4001105"), ("ISSI", "2001082")})
        self.assertFalse(lesen("CRC=0 SSI=123"))
        self.assertFalse(lesen("RESOURCE Encr=1 Addr=SSI(123)"))
        self.assertEqual(lesen("MCC 262 MNC 108"), {("MCC", "262"), ("MNC", "108")})
        self.assertFalse(lesen("MNC 1101100"))

    def test_schnellstart_ablage_und_wechsel(self):
        fenster = self._neues_fenster()
        fenster.schnellstart_einrichten()
        s = fenster.schnell
        self.assertFalse(s.knopf.isEnabled())
        with tempfile.TemporaryDirectory() as ordner:
            s.ablage = str(Path(ordner) / "Test.csv")
            for hz in (425387500, 425387500, 428387500):
                s._sammeln(hz, "RESOURCE Encr=0 Addr=SSI(123)", True)
            s._anzeigen()
            self.assertEqual(s.tabelle.rowCount(), 2)
            self.assertIn("425387500;SSI;123;2;", Path(s.ablage).read_text(encoding="utf-8-sig"))
            self.assertIn("Funkressource an SSI 123", s.protokoll.toPlainText())
            s.rohdaten.click()
            self.assertIn("RESOURCE Encr=0", s.protokoll.toPlainText())
            s.rohdaten.click()
            self.assertNotIn("RESOURCE Encr=0", s.protokoll.toPlainText())
            self.assertIn("SSI 123", s.kanal.text())
            s.stoppen()
            self.assertNotIn("123", s.kanal.text())
            self.assertEqual(s.tabelle.rowCount(), 2)

    def test_verschlüsselungshinweise(self):
        sperre = self.gui._tetra_line_indicates_encryption
        frei = self.gui._tetra_line_indicates_clear_audio
        self.assertFalse(sperre("NOT ENCRYPTED"))
        self.assertFalse(frei("NOT ENCRYPTED"))
        self.assertFalse(frei("CRC=0 RESOURCE Encr=0"))
        for zeile in ("Air encryption: 1", "RESOURCE Encr=1", "Encr=0 ChanAlloc=ENCRYPTED",
                      "Air encryption: 0 Encr=2", "CRC=0 Encr=1"):
            self.assertTrue(sperre(zeile))
            self.assertFalse(frei(zeile))

    def test_netzinhaber_je_frequenz(self):
        fenster = self._neues_fenster()
        fenster.schnellstart_einrichten()
        s = fenster.schnell
        hz = 421037500
        zeile = f"TMB-SAP SYNC CRC=1 MCC {262:010b}(262) MNC {257:014b}(257)"
        self.assertEqual(self.gui.empfangskennungen(zeile), {("MCC", "262"), ("MNC", "257")})
        self.assertIsNone(self.gui.netzkennung(zeile.replace("(257)", "(108)")))
        alt = zeile.replace(" CRC=1", "")
        self.assertIsNone(self.gui.netzkennung(alt))
        self.assertIsNone(self.gui.netzkennung(zeile.replace("CRC=1", "CRC=10")))
        block = ["CRC COMP: 0x1d0f OK", "SB1 01/18/4/000 type1: " + "0"*60]
        geprüft = self.gui.geprüfte_decoderzeilen
        self.assertEqual(list(geprüft(block + [alt, alt])), block + [zeile])
        self.assertEqual(list(geprüft(["CRC COMP: 0x1234 WRONG", alt])), ["CRC COMP: 0x1234 WRONG"])
        with tempfile.TemporaryDirectory() as ordner:
            s.ablage = str(Path(ordner) / "Netz.csv")
            s._sammeln(hz, "SSI=123", True)
            s._sammeln(hz, "CRC=0 " + zeile, True)
            s._sammeln(hz, zeile, True)
            s._sammeln(hz, zeile, True)
            s._anzeigen()
            self.assertNotIn("Rheinbahn", s._netztext(hz))
            self.assertEqual(s.unternehmen.count(), 1)
            s._sammeln(hz, zeile, True)
            s._anzeigen()
            self.assertIn("Rheinbahn AG", s.tabelle.item(0, 5).text())
            self.assertNotIn("Rheinbahn", s._netztext(425387500))
            self.assertIn("262/257", Path(s.ablage).read_text(encoding="utf-8-sig"))
            fremd = zeile.replace(f"{262:010b}(262)", f"{240:010b}(240)")
            for _ in range(3):
                s._sammeln(hz, fremd, True)
            self.assertEqual(s.netze[hz], {(262, 257)})
            s._sammeln(hz, fremd, True)
            s._anzeigen()
            self.assertEqual(s.netzverzeichnis[hz], {(240, 257)})
            self.assertNotIn((hz, "MCC", "262"), s.daten)
            for _ in range(2):
                s._sammeln(hz, zeile, True)
            s.modus.setCurrentIndex(1)
            s.unternehmen.setCurrentIndex(1)
            self.assertEqual(s.frequenz.value(), 421.0375)
            s._netz_merken(hz, (262, 9999), {"xlate_hz": 12500})
            s._netz_merken(425387500, (262, 257), None)
            self.assertEqual(s.unternehmen.count(), 3)
            self.assertEqual(s.unternehmen.currentData(), hz)
            self.assertIn("Rheinbahn AG", s.unternehmen.currentText())
            self.assertIn("Inhaber unbekannt", s.unternehmen.currentText())
            with mock.patch.object(s, "_weiter"):
                s._umschalten()
                self.assertEqual(s.warteschlange, [{"frequency_hz": hz, "xlate_hz": 12500}])
                self.assertEqual(s.unternehmen.currentData(), hz)
                self.assertFalse(s.netze)
                s.aktiv = False
            s.frequenz.setValue(422)
            self.assertEqual(s.unternehmen.currentIndex(), 0)

    def test_bereichssuche_nach_neustart(self):
        def öffnen():
            fenster = self._neues_fenster()
            fenster.schnellstart_einrichten()
            return fenster.schnell

        s = öffnen()
        hz = 421037500
        s.aktiv = True
        s.bestätigt = set()
        s.warteschlange = []
        zeile = f"TMB-SAP SYNC CRC=1 MCC {262:010b}(262) MNC {257:014b}(257)"
        s._kandidat({"confirmed": True, "frequency_hz": hz, "iq_mode": "conjugate",
                     "lines": [zeile] * 3 + ["SSI=123"]})
        s._kandidat({"confirmed": True, "frequency_hz": hz + 25000})
        s.stoppen()
        s.einzeln = True
        s._sammeln(hz, "SSI=123", True)
        s.stoppen()
        pfad = Path(s.funddatei)
        alt = json.loads(pfad.read_text("utf8"))
        for frequenz, paare, profil in alt["kanäle"]:
            if frequenz == hz:
                paare.append([240, 257])
        pfad.write_text(json.dumps(alt), "utf8")
        neu = öffnen()
        self.assertEqual(neu.netzverzeichnis[hz], {(262, 257)})
        self.assertTrue(any(json.loads(p.read_text("utf8")) == alt
                            for p in pfad.parent.glob(pfad.name + ".*.bak")))
        self.assertEqual(neu.unternehmen.count(), 3)
        neu.unternehmen.setCurrentIndex(neu.unternehmen.findData(hz))
        self.assertIn("Rheinbahn AG", neu.unternehmen.currentText())
        self.assertEqual(neu.frequenz.value(), 421.0375)
        self.assertEqual(neu.empfangsprofile[hz]["iq_mode"], "conjugate")
        self.assertEqual(neu.daten[hz, "SSI", "123"][0], 1)
        self.assertEqual(neu.tabelle.rowCount(), 3)
        self.assertFalse(neu.aktiv)
        self.assertFalse(neu.netze)

    def test_s_meter_skala(self):
        skala = self.gui.SMeter()
        for wert, erwartet in ((None, "—"), (-90, "< S1"), (-88, "S1"), (-64, "S5"),
                               (-43, "S8,5"), (-40, "S9"), (-20, "S9 +20 dB"), (0, "S9 +40 dB")):
            self.assertEqual(skala.messen(wert), erwartet)
        self.assertEqual(skala.messen(-32, -32), "S9")
        for breite in (170, 350, 720):
            skala.resize(breite, skala.height())
            self.assertFalse(skala.grab().isNull())

    def test_tunerstufen_und_pegel(self):
        stufen = self.gui._parse_gain_values_from_rtl_test(
            "Supported gain values (4): 0.0 32.8 40.2 49.6\nSampling at 2000000 S/s.")
        self.assertEqual(stufen, [0, 32.8, 40.2, 49.6])
        fenster = self._neues_fenster()
        fenster.config["gain"] = 32.8
        fenster.schnellstart_einrichten()
        s = fenster.schnell
        s.prüfung = mock.Mock(bereit=True, stufen=stufen[1:])
        s.index = 0
        s.prüfung.isRunning.return_value = False
        s._bereit()
        self.assertFalse(s.stufenwahl.isEnabled())
        self.assertEqual(s.stufenwahl.currentData(), 40.2)
        s.aktiv = True
        s.gain = 32.8
        s.hz = 425387500
        s.sendertext = "425,3875 MHz"
        s.dekoder = self.gui.TetraDecoder()
        s.dekoder.pegel.connect(s._pegel)
        s.dekoder.pegel.emit(-36.25)
        self.assertEqual(s.balken.value(), -36)
        self.assertIn("dBFS", s.pegelwert.text())
        self.assertIn("relativ", s.s_wert.text())
        with mock.patch.object(self.gui.QtWidgets.QInputDialog, "getDouble", return_value=(-36.2, True)):
            s.manuell.trigger()
        dialog = self.gui.QtWidgets.QMessageBox
        profil = s._messprofil()
        referenzen = fenster.config["s9_referenzen"]
        with mock.patch.object(dialog, "question", return_value=dialog.Yes):
            s.automatik.trigger()
            for wert in [-38.0] * 24 + [-34.0]:
                s.dekoder.pegel.emit(wert)
            self.assertEqual(referenzen[profil], -36.2)
            self.assertIsNone(s.messreihe)
            s.automatik.trigger()
            s.hz += 12500
            s.dekoder.pegel.emit(-38)
            self.assertIsNone(s.messreihe)
            s.hz -= 12500
            s.automatik.trigger()
            for wert in [-36.5] * 12 + [-36.3] * 12:
                s.dekoder.pegel.emit(wert)
            self.assertEqual(referenzen[profil], -36.2)
            s.dekoder.pegel.emit(-36.4)
            self.assertEqual(referenzen[profil], -36.4)
            self.assertTrue(s.manuell.isEnabled())
            self.assertEqual(s.s_wert.text(), "S-Meter\nS9")
            s.automatik.trigger()
            s.automatik.trigger()
            self.assertIsNone(s.messreihe)
            for wert in [-1.0, float("nan"), -120.0]:
                s.automatik.trigger()
                s.dekoder.pegel.emit(wert)
                self.assertIsNone(s.messreihe)
            s.automatik.trigger()
            s.pegelzeit -= 3
            s.dekoder.pegel.emit(-37)
            self.assertIsNone(s.messreihe)
            self.assertEqual(referenzen[profil], -36.4)
        with mock.patch.object(dialog, "question", return_value=dialog.No):
            s.automatik.trigger()
            self.assertIsNone(s.messreihe)
        s.dekoder.pegel.emit(-36.2)
        self.assertEqual(s.s_wert.text(), "S-Meter\nS9")
        s.hz += 12500
        s.dekoder.pegel.emit(-36.2)
        self.assertIn("relativ", s.s_wert.text())
        s.hz -= 12500
        s.pegelzeit -= 3
        s._anzeigen()
        self.assertEqual(s.pegelwert.text(), "— dBFS")
        s.eintrag = {"frequency_hz": 425387500}
        s.warteschlange = []
        with mock.patch.object(s, "_weiter") as wechsel:
            s.verstärker.click()
            self.assertEqual(s.gain, 40.2)
            self.assertTrue(s.stufenwahl.isEnabled())
            self.assertEqual(s.warteschlange.pop(), s.eintrag)
            s.tuner_agc.click()
            self.assertTrue(fenster.config["tuner_agc"])
            s.dekoder.pegel.emit(-36.2)
            self.assertFalse(s.abgleich.isEnabled())
            self.assertIn("relativ", s.s_wert.text())
            self.assertEqual(s.gain, 0)
            self.assertFalse(s.stufenwahl.isEnabled())
            self.assertFalse(s.verstärker.isEnabled())
            self.assertEqual(s.warteschlange.pop(), s.eintrag)
            s.dekoder.gain = s.gain
            befehl = s.dekoder._rtl_sdr_cmd(425387500)
            self.assertEqual(float(befehl[befehl.index("-g") + 1]), 0)
            self.assertNotIn("-g", self.gui._spektrumbefehl(420e6, 430e6, 12500, 0, s.gain, 0))
            s.tuner_agc.click()
            self.assertFalse(fenster.config["tuner_agc"])
            self.assertEqual(s.gain, 40.2)
            self.assertTrue(s.stufenwahl.isEnabled())
            s.verstärker.click()
            self.assertEqual(s.gain, 32.8)
            self.assertEqual(wechsel.call_count, 4)
        s.stoppen()

    def test_ausblenden_nur_im_protokoll(self):
        fenster = self._neues_fenster()
        fenster.schnellstart_einrichten()
        s = fenster.schnell
        hz = 421037500
        netz = "RESOURCE Encr=0 l2_len=10 Addr=SSI(16777215): 0010101010"
        quittung = "RESOURCE Encr=0 l2_len=5 Addr=SSI(123): 00110"
        with tempfile.TemporaryDirectory() as ordner:
            s.ablage = str(Path(ordner) / "Test.csv")
            for zeile in (netz, quittung, netz.replace("16777215", "123")):
                s._sammeln(hz, zeile, True)
            s._anzeigen()
            self.assertIn("an alle Geräte", s.protokoll.toPlainText())
            s.meldungsfilter["netz"].trigger()
            self.assertNotIn("an alle Geräte", s.protokoll.toPlainText())
            self.assertIn("Netzinformation an SSI 123", s.protokoll.toPlainText())
            self.assertIn("Empfangsbestätigung", s.protokoll.toPlainText())
            s.rohdaten.click()
            vorher = s.protokoll.toPlainText()
            self.assertNotIn("16777215", vorher)
            s._sammeln(hz, netz, True)
            s._anzeigen()
            self.assertEqual(vorher, s.protokoll.toPlainText())
            self.assertEqual(s.daten[hz, "Rundruf", "16777215"][0], 2)
            self.assertFalse(s.auswahl)
            s.meldungsfilter["quittung"].trigger()
            self.assertNotIn("00110", s.protokoll.toPlainText())
            self.assertEqual(fenster.config["ausgeblendete_meldungen"], ["netz", "quittung"])
            s.alles_zeigen.trigger()
            self.assertEqual(s.protokoll.toPlainText().count("16777215"), 2)
            self.assertFalse(s.verborgen)

    def test_kennungsfilter_und_audio(self):
        fenster = self._neues_fenster()
        fenster.schnellstart_einrichten()
        s = fenster.schnell
        qt = self.gui.QtCore.Qt
        hz = 425387500
        with tempfile.TemporaryDirectory() as ordner:
            s.ablage = str(Path(ordner) / "Test.csv")
            for nummer in [12, 123, 1234]:
                s._sammeln(hz, f"SSI={nummer}", True)
            s._anzeigen()
            s.tabelle.selectRow(0)
            self.assertFalse(s.auswahl)
            s.aktiv = True
            with mock.patch.object(s.spieler, "start", return_value=True), mock.patch.object(
                    s.spieler, "process", return_value=True) as ausgabe:
                s._ton(b"\x00\x01")
                ausgabe.assert_called_once()
                for reihe in (0, 1):
                    s.liste.item(reihe).setCheckState(qt.Checked)
                self.assertEqual(len(s.auswahl), 2)
                s._ton(b"\x00\x01")
                ausgabe.assert_called_once()
                for nummer in [12, 123, 1234]:
                    s._sammeln(hz, f"SSI={nummer}", True)
                s._sammeln(hz+10000, "SSI=12", True)
                s._sammeln(hz, "GSSI=12", True)
                s._anzeigen()
                self.assertEqual([x[0] for x in s.daten.values()], [2, 2, 1, 1])
                self.assertEqual(s.liste.count(), 4)
                self.assertEqual(s.tabelle.columnCount(), 6)
                s.suchtext.setText("1234")
                self.assertTrue(s.liste.item(0).isHidden())
                self.assertFalse(s.liste.item(2).isHidden())
                s._sammeln(hz, "D-SDS SSI=12 Text=Grüße", True)
                s._sammeln(hz, "D-SDS SSI=1234 Text=Anderes", True)
                s._sammeln(hz, "D-SDS Encr=1 SSI=12 Text=Gesperrt", True)
                s._anzeigen()
                protokoll = s.protokoll.toPlainText()
                self.assertIn("Grüße", protokoll)
                self.assertNotIn("Anderes", protokoll)
                self.assertNotIn("Gesperrt", protokoll)
                self.assertNotIn("Grüße", Path(s.ablage).read_text(encoding="utf-8-sig"))
                s.alle.click()
                self.assertFalse(s.auswahl)
                s._ton(b"\x00\x01")
                self.assertEqual(ausgabe.call_count, 2)
                s.stoppen()

    def test_protokolle_folgen_letzter_meldung(self):
        fenster = self._neues_fenster()
        fenster.schnellstart_einrichten()
        fenster.resize(1242, 807)
        fenster.show()
        self.anwendung.processEvents()
        s = fenster.schnell
        with tempfile.TemporaryDirectory() as ordner:
            s.ablage = str(Path(ordner) / "Protokoll.csv")
            for nummer in range(1, 150):
                s._sammeln(425387500, f"SSI={nummer}", True)
            s._anzeigen()
            self.anwendung.processEvents()
            self.assertIn("SSI 149", s.letzte.text())
            for zeile in (147, 148):
                self.assertTrue(s.tabelle.viewport().rect().contains(
                    s.tabelle.visualItemRect(s.tabelle.item(zeile, 0))))
            s._sammeln(425387500, "SSI=1", True)
            s._anzeigen()
            self.assertIn("SSI 1 · 2 Meldungen", s.letzte.text())
            self.assertEqual(s.tabelle.verticalScrollBar().value(), 0)
        fenster.erweitert.setChecked(True)
        fenster.tabs.setCurrentIndex(7)
        self.anwendung.processEvents()
        fenster.log.appendPlainText("Zeile\n" * 250)
        leiste = fenster.log.verticalScrollBar()
        leiste.setValue(0)
        fenster._append_plain_text(fenster.log, "Ende")
        self.assertGreater(leiste.maximum(), 0)
        self.assertEqual(leiste.value(), leiste.maximum())

    def _sprache_wechseln(self, fenster, sprache):
        index = fenster.sprachwahl.findData(sprache)
        self.assertGreaterEqual(index, 0, "Die Sprachwahl muss stabile Sprachcodes enthalten.")
        fenster.sprachwahl.setCurrentIndex(index)
        self.anwendung.processEvents()
        self.assertEqual(texte.aktuelle_sprache(), sprache)

    def test_beschriftungen_tabellen_achsen_und_footer(self):
        fenster = self._neues_fenster()
        self.assertEqual(fenster.tabs.tabText(0), "Übersicht")
        self.assertEqual(fenster.canvas.ax.get_xlabel(), "Frequenz [MHz]")
        self._sprache_wechseln(fenster, "en")
        self.assertEqual(fenster.tabs.tabText(0), "Overview")
        self.assertEqual(fenster.tabs.tabText(6), "Settings")
        self.assertEqual(fenster.start_btn.text(), "Start")
        self.assertEqual(fenster.overview_monitor_btn.text(), "Start monitoring")
        self.assertEqual(fenster.overview_channel_table.horizontalHeaderItem(0).text(), "Frequency")
        self.assertEqual(fenster.talkgroup_table.horizontalHeaderItem(3).text(), "Hits")
        self.assertEqual(fenster.decoder_data_table.horizontalHeaderItem(3).text(), "Content")
        self.assertEqual(fenster.canvas.ax.get_xlabel(), "Frequency [MHz]")
        self.assertEqual(fenster.canvas.ax.get_ylabel(), "Level [dB]")
        self.assertIn("Erik Schauer, do1ffe@darc.de", fenster.footer_label.text())
        self.assertIn("©", fenster.footer_label.text())
        self._sprache_wechseln(fenster, "de")
        self.assertEqual(fenster.tabs.tabText(0), "Übersicht")
        self.assertEqual(fenster.start_btn.text(), "Starten")
        self.assertEqual(fenster.canvas.ax.get_xlabel(), "Frequenz [MHz]")

    def test_benutzereingaben_auswahl_und_aktive_objekte_bleiben_erhalten(self):
        fenster = self._neues_fenster()
        fenster.filter_edit.setText("Überwachung starten")
        fenster.token_edit.setText("Einstellungen")
        fenster.chat_edit.setText("-123456789")
        fenster.ppm_spin.setValue(17)
        fenster.device_box.setCurrentIndex(1)
        fenster.freq_range_box.setCurrentIndex(1)
        fenster.audio_mode_combo.setCurrentIndex(fenster.audio_mode_combo.findData("always"))
        fenster.tabs.setCurrentIndex(2)
        fenster.tetra_output.setPlainText("Decoder-Rohdaten: Einstellungen ÄÖÜß")
        fenster.scanner._running.set()
        fenster.decoder._running.set()
        objekte = (fenster.scanner, fenster.decoder, fenster.player, fenster.dec_audio_player,
                   fenster.tabs, fenster.filter_edit, fenster.canvas)
        bereich = fenster.freq_range_box.currentData()
        with ExitStack() as laufende_objekte:
            stopps = [laufende_objekte.enter_context(mock.patch.object(objekt, "stop"))
                      for objekt in objekte[:4]]
            for sprache in ("en", "de", "en"):
                self._sprache_wechseln(fenster, sprache)
                self.assertEqual(fenster.filter_edit.text(), "Überwachung starten")
                self.assertEqual(fenster.token_edit.text(), "Einstellungen")
                self.assertEqual(fenster.chat_edit.text(), "-123456789")
                self.assertEqual(fenster.ppm_spin.value(), 17)
                self.assertEqual(fenster.device_box.currentText(), "Einstellungen")
                self.assertEqual(fenster.device_box.currentData(), 1)
                self.assertEqual(fenster.dashboard_device_value.text(), "Einstellungen")
                self.assertEqual(fenster.freq_range_box.currentData(), bereich)
                self.assertEqual(fenster.audio_mode_combo.currentData(), "always")
                self.assertEqual(fenster.tabs.currentIndex(), 2)
                self.assertEqual(fenster.tetra_output.toPlainText(), "Decoder-Rohdaten: Einstellungen ÄÖÜß")
                self.assertEqual(objekte, (fenster.scanner, fenster.decoder, fenster.player,
                                          fenster.dec_audio_player, fenster.tabs,
                                          fenster.filter_edit, fenster.canvas))
                self.assertTrue(fenster.scanner._running.is_set())
                self.assertTrue(fenster.decoder._running.is_set())
            for stopp in stopps:
                stopp.assert_not_called()

    def test_sprachwahl_und_frequenzbereich_überleben_neustart(self):
        fenster = self._neues_fenster()
        fenster.freq_range_box.setCurrentIndex(2)
        bereich = fenster.freq_range_box.currentData()
        fenster.ppm_spin.setValue(-12)
        self._sprache_wechseln(fenster, "en")
        fenster.close()
        gespeichert = json.loads(Path(self.gui.CONFIG_FILE).read_text(encoding="utf-8"))
        self.assertEqual(gespeichert["language"], "en")
        texte.sprache_festlegen("de")
        neu = self._neues_fenster()
        self.assertEqual(neu.sprachwahl.currentData(), "en")
        self.assertEqual(neu.tabs.tabText(0), "Overview")
        self.assertEqual(neu.freq_range_box.currentData(), bereich)
        self.assertEqual(neu.ppm_spin.value(), -12)

    def test_verschlüsselungswarnung_bleibt_beim_wechsel_wirksam(self):
        fenster = self._neues_fenster()
        fenster._encrypted_signal()
        protokoll = fenster.log.toPlainText()
        self.assertTrue(fenster._encrypted_notice_shown)
        self.assertIn("Verschlüsselungshinweis", fenster.audio_status_label.text())
        self._sprache_wechseln(fenster, "en")
        self.assertIn("encryption indication", fenster.audio_status_label.text().lower())
        self.assertIn("encrypt", fenster.audio_status_label.toolTip().lower())
        self.assertTrue(fenster._encrypted_notice_shown)
        self.assertEqual(fenster.log.toPlainText(), protokoll)
        fenster._encrypted_signal()
        self.assertEqual(fenster.log.toPlainText(), protokoll)
        self._sprache_wechseln(fenster, "de")
        self.assertIn("Verschlüsselungshinweis", fenster.audio_status_label.text())

    def test_bestätigte_kandidaten_behalten_status_frequenz_und_zählung(self):
        fenster = self._neues_fenster()
        fenster._upsert_overview_candidate({
            "frequency_hz": 395625000, "probe_frequency_hz": 395626000,
            "xlate_hz": -1000, "iq_mode": "normal", "power": -27.5,
            "status": "bestätigt", "audio": "verschlüsselt",
        })
        fenster.overview_channel_table.selectRow(0)
        for sprache, status in (("en", "confirmed"), ("de", "bestätigt"), ("en", "confirmed")):
            with self.subTest(sprache=sprache):
                self._sprache_wechseln(fenster, sprache)
                self.assertEqual(fenster.overview_channel_table.rowCount(), 1)
                self.assertEqual(fenster.overview_channel_table.item(0, 1).text(), status)
                self.assertEqual(fenster.dashboard_tetra_value.text(), f"1 {status}")
                kandidat = fenster._selected_signal_candidate()
                self.assertIsNotNone(kandidat)
                self.assertEqual(kandidat["frequency"], 395625000)
                self.assertEqual(kandidat["probe_frequency"], 395626000)
                self.assertEqual(kandidat["xlate_hz"], -1000)
                self.assertEqual(kandidat["status"], "bestätigt")

    def test_kalibrierungsabschluss_nach_sprachwechsel(self):
        fenster = self._neues_fenster()
        # Der normale Startpfad setzt den Status; der Worker bleibt ohne Hardwarestart.
        with mock.patch.object(self.gui.CalibrationWorker, "start", return_value=None):
            fenster.start_calibration("ppm")
        self.assertEqual(fenster.calibration_status_label.text(), "Kalibrierung läuft...")
        self._sprache_wechseln(fenster, "en")
        self.assertNotIn("Kalibrierung", fenster.calibration_status_label.text())
        fenster._calibration_finished()
        self.assertIn("finished", fenster.calibration_status_label.text().lower())
        self.assertNotIn("running", fenster.calibration_status_label.text().lower())
        self._sprache_wechseln(fenster, "de")
        self.assertEqual(fenster.calibration_status_label.text(), "Kalibrierung beendet.")

    def test_audiohinweise_aktualisieren_englischen_status(self):
        fenster = self._neues_fenster()
        self._sprache_wechseln(fenster, "en")
        fenster._append_tetra("Audioausgabe: TETRA-Audio-Backend fehlt.")
        self.assertIn("missing", fenster.audio_status_label.text().lower())
        self.assertNotIn("fehlt", fenster.dashboard_audio_value.text())
        fenster._append_tetra("Audiohinweis: TETRA-Sprache ist verschlüsselt; Audioausgabe bleibt aus.")
        self.assertIn("encrypted", fenster.audio_status_label.text().lower())
        self.assertIn("encrypted", fenster.dashboard_audio_value.text().lower())

    def test_gui_cli_sprache_hat_vorrang_vor_gespeicherter_wahl(self):
        with mock.patch.object(sys, "argv", ["sprachtests", "--language", "en"]):
            fenster = self._neues_fenster()
        self.assertEqual(fenster.sprachwahl.currentData(), "en")
        self.assertEqual(fenster.tabs.tabText(0), "Overview")

    def test_automatische_formularbeschriftungen_wechseln_in_beide_sprachen(self):
        fenster = self._neues_fenster()

        def beschriftung_für(widget):
            # Keine Label-Wrapper vor dem Wechsel festhalten: Das würde einen
            # Fehler bei der Lebensdauer automatisch erzeugter Qt-Labels verdecken.
            for formular in fenster.findChildren(self.gui.QtWidgets.QFormLayout):
                for zeile in range(formular.rowCount()):
                    feld = formular.itemAt(zeile, self.gui.QtWidgets.QFormLayout.FieldRole)
                    if feld is None:
                        continue
                    if feld.widget() is widget:
                        return formular.labelForField(widget).text()
                    if feld.layout() is not None and feld.layout().indexOf(widget) >= 0:
                        return formular.labelForField(feld.layout()).text()
            self.fail("Für das Einstellungsfeld wurde keine Formularbeschriftung gefunden.")

        beschriftungen = (
            (fenster.device_box, "Gerät:", "Device:"),
            (fenster.ppm_spin, "PPM:", "PPM:"),
            (fenster.ref_freq_spin, "Referenzfrequenz:", "Reference frequency:"),
            (fenster.cal_span_spin, "Suchbreite ±:", "Search span ±:"),
            (fenster.theme_combo, "Design:", "Theme:"),
            (fenster.sprachwahl, "Sprache:", "Language:"),
        )
        for sprache in ("en", "de", "en"):
            self._sprache_wechseln(fenster, sprache)
            for widget, deutsch, englisch in beschriftungen:
                with self.subTest(sprache=sprache, beschriftung=deutsch):
                    self.assertEqual(beschriftung_für(widget), englisch if sprache == "en" else deutsch)

    def test_decoder_rohdaten_bleiben_trotz_treffendem_übersetzungstext_unverändert(self):
        fenster = self._neues_fenster()
        fenster.log_decoder_lines_cb.setChecked(True)
        self._sprache_wechseln(fenster, "en")
        fenster._append_tetra("Fehler")
        self.assertEqual(fenster.tetra_output.toPlainText(), "Fehler")
        self.assertEqual(fenster.decoder_data_table.item(0, 3).text(), "Fehler")
        self._sprache_wechseln(fenster, "de")
        self._sprache_wechseln(fenster, "en")
        self.assertEqual(fenster.tetra_output.toPlainText(), "Fehler")
        self.assertEqual(fenster.decoder_data_table.item(0, 3).text(), "Fehler")

    def test_tooltip_gekürzter_rohdaten_wird_nicht_übersetzt(self):
        fenster = self._neues_fenster()
        self._sprache_wechseln(fenster, "en")
        rohtext = "Prüfung fehlgeschlagen: Bitte unverändert lassen ÄÖÜß"
        eintrag = fenster._tabellen_item(rohtext, limit=12, übersetzbar=False)
        fenster.decoder_data_table.setRowCount(1)
        fenster.decoder_data_table.setItem(0, 3, eintrag)
        for sprache in ("en", "de", "en"):
            self._sprache_wechseln(fenster, sprache)
            self.assertLessEqual(len(eintrag.text()), 12)
            self.assertTrue(eintrag.text().startswith("Prüfung"))
            self.assertEqual(eintrag.toolTip(), rohtext)


    def test_teilbänder_und_gemeinsamer_randpunkt(self):
        lauf = self.gui.Spektrumlauf(430000000)
        self.assertIsNone(lauf.ergänzen("a,b,420000000,425000000,2500000,1,-20,-10,-15"))
        f, p = lauf.ergänzen("a,b,425000000,430000000,2500000,1,-25,-30,-24")
        self.assertEqual(list(f / 1e6), [420, 422.5, 425, 427.5, 430])
        self.assertEqual(list(p), [-20, -10, -15, -30, -24])

    def test_spektrumanzeige_und_maus(self):
        from types import SimpleNamespace
        w = self._neues_fenster()
        c = w.canvas
        x = [420000000, 421000000, 422000000]
        c.update_spectrum(x, [-50, -20, -40])
        c.draw()
        self.assertTrue(c.fall.get_visible())
        grenzen = c.ax.get_ylim()
        w._anzeigeoption("automatik", False)
        w._anzeigeoption("glätten", True)
        c.update_spectrum(x, [-40, -30, -10])
        self.assertEqual(grenzen, c.ax.get_ylim())
        self.assertEqual(c.rohdaten[-1], -10)
        self.assertLess(c.line.get_ydata()[-1], -10)
        klick = SimpleNamespace(inaxes=c.fall, name="button_press_event", button=1,
                                key="control", xdata=x[1], dblclick=False)
        c._maus(klick)
        self.assertEqual(w.auswahl_hz, x[2])
        klick.dblclick = True
        with mock.patch.object(w, "_set_frequency_and_process") as übernehmen:
            c._maus(klick)
            übernehmen.assert_called_once_with(x[2], source="manual")
        klick.name = "scroll_event"
        klick.step = 1
        c._maus(klick)
        self.assertLess(c.ax.get_xlim()[1] - c.ax.get_xlim()[0], 2000000)
        self._sprache_wechseln(w, "en")
        self.assertEqual(len(c.zeilen), 2)
        c.update_spectrum([x[1]], [-20])
        self.assertEqual(len(c.zeilen), 1)
        self.assertIsNone(c.zoom)
        self.assertFalse(c.fall.get_visible())

    def test_aufnahmedialog_und_diagnoseexport(self):
        w = self._neues_fenster()
        qt = self.gui.QtWidgets
        def einstellen(dialog):
            dialog.findChildren(qt.QSpinBox)[0].setValue(3)
            return qt.QDialog.Accepted
        with mock.patch.object(qt.QDialog, "exec_", einstellen):
            w._aufnahmeregeln()
        self.assertEqual(self.gui.load_config()["aufnahmeverwaltung"]["mindestdauer"], 3)
        self.assertEqual(w.dec_audio_player.regeln["mindestdauer"], 3)
        ziel = self.profil / "Diagnose.txt"
        def speichern(dialog):
            for knopf in dialog.findChildren(qt.QPushButton):
                knopf.click()
            return qt.QDialog.Accepted
        with mock.patch.object(qt.QDialog, "exec_", speichern), mock.patch.object(
                qt.QFileDialog, "getSaveFileName", return_value=(str(ziel), "")):
            w._diagnose()
        self.assertIn("Messverlauf", ziel.read_text("utf-8"))

    def test_favoriten_und_diagnose(self):
        w = self._neues_fenster()
        with mock.patch.object(self.gui.QtWidgets.QInputDialog, "getText", return_value=("Prüfung", True)):
            w._merken(422012500)
        self.assertEqual(self.gui.load_config()["frequenzfavoriten"]["422012500"], "Prüfung")
        datei = self.profil / "Favoriten.json"
        dialog = self.gui.QtWidgets.QFileDialog
        with mock.patch.object(dialog, "getSaveFileName", return_value=(str(datei), "")):
            w._favoritendatei(False)
        w.favoriten.clear()
        with mock.patch.object(dialog, "getOpenFileName", return_value=(str(datei), "")):
            w._favoritendatei(True)
        self.assertEqual(w.favoriten, {"422012500": "Prüfung"})
        self.assertFalse(w._gültige_favoriten({"falsch": "Name"}))
        w.config["telegram_token"] = "Geheimwert"
        w.canvas.update_spectrum([422012500], [-35])
        self.assertIn("422.012500", w._diagnosetext())
        self.assertNotIn("Geheimwert", w._diagnosetext())
        w.config["telegram_token"] = ""

    def test_spitzenwert_und_dezimalkomma(self):
        w = self._neues_fenster()
        self.assertFalse(w.save_png_btn.isEnabled())
        w._update_scan_results(self.gui.np.array([421e6, 425.5e6]), self.gui.np.array([-42., -24.8]))
        self.assertTrue(w.save_png_btn.isEnabled())
        self.assertIn("425,5000 MHz", w.freq_list.item(0).text())
        self.assertEqual(w.canvas.wert.get_text(), w.freq_list.item(0).text())
        self.assertNotIn(" - -", w.freq_list.item(0).text())
        self._sprache_wechseln(w, "en")
        self.assertIn("425.5000 MHz", w.freq_list.item(0).text())
        w._update_scan_results(self.gui.np.array([422e6]), self.gui.np.array([-53.]))
        self.assertEqual(w.freq_list.count(), 1)
        self.assertIn("422.0000 MHz", w.canvas.wert.get_text())

    def test_adressen_sind_nicht_automatisch_gruppen(self):
        w = self._neues_fenster()
        w.parse_talkgroups("Addr=SSI(12345)")
        self.assertEqual(w.talkgroup_table.item(0, 5).text(), "Adresse")
        w.parse_talkgroups("GSSI=12345")
        self.assertEqual(w.talkgroup_table.item(0, 5).text(), "Sprechgruppe")
        self._sprache_wechseln(w, "en")
        self.assertEqual(w.talkgroup_table.item(0, 5).text(), "Talkgroup")

    def test_windows_messreihe_mit_zwei_ausfällen(self):
        felder = ["-41.25"] * 257
        felder[1] = "-nan(ind)"
        felder[153] = " -nan(ind)"
        zeile = "Datum, Zeit, 98000000, 100000000, 7812.50, 32," + ",".join(felder)
        daten = self.gui.TetraSignalSearchWorker._parse_rtl_power_line(zeile)
        self.assertEqual(len(daten), 255)
        self.assertEqual(daten[1], (98015625, -41.25))
        self.assertEqual(daten[-1], (100000000, -41.25))

    def test_leere_felder_und_unendliche_pegel(self):
        daten = self.gui._leistungswerte("a,b,100,200,5,4,,NaN,-inf,inf,kaputt,-3.5,,0,")
        self.assertEqual(daten, [(125, -3.5), (135, 0)])

    def test_unbrauchbare_messungen(self):
        for kopf in ("", "a,b,NaN,200,5", "a,b,100,200,0", "a,b,100,200,inf",
                     "a,b,100,200,-5", "a,b,300,200,1", "a,b,100,defekt,1"):
            with self.subTest(kopf=kopf):
                self.assertEqual(self.gui._leistungswerte(kopf + ",4,-1"), [])
        self.assertEqual(self.gui._leistungswerte("a,b,10,20,1,1,-nan(ind),-inf,"), [])

    def test_rasterlücke_ändert_keinen_listeneintrag(self):
        fenster = self._neues_fenster()
        feld = self.gui.np.array
        fenster._update_scan_results(feld([100, 120]), feld([-20, -40]))
        fenster._update_scan_results(feld([100, 110, 120]), feld([-30, -10, -15]))
        self.assertEqual(fenster.freq_list.count(), 3)
        self.assertEqual(fenster.scan_results[100]["power"], -20)
        self.assertEqual(fenster.scan_results[120]["power"], -15)

    def test_scanner_überspringt_leere_zeile_und_wählt_echten_peak(self):
        scanner = self.gui.SDRScanner("Test", gain=28)
        spitzen = []
        scanner.frequency_selected.connect(spitzen.append)
        prozess = mock.Mock()
        prozess.stdout = StringIO("a,b,100,200,5,4,NaN\na,b,100,200,5,4,-40,-nan(ind),-15\n")
        scanner._running.set()
        with mock.patch.object(self.gui.subprocess, "Popen", return_value=prozess), \
                self.assertLogs("tetra", level="WARNING"):
            scanner._scan(100, 200, 5)
        self.assertEqual(spitzen, [110])
        self.assertFalse(scanner._running.is_set())
        self.assertTrue(prozess.stdout.closed)

    def test_kein_zufallsspektrum_bei_gerätefehler(self):
        scanner = self.gui.SDRScanner("Test", gain=28)
        meldungen = []
        scanner.scanfehler.connect(meldungen.append)
        scanner._running.set()
        with mock.patch.object(self.gui.subprocess, "Popen", side_effect=FileNotFoundError), \
                self.assertLogs("tetra", level="ERROR"):
            scanner._scan(100, 200, 5)
        self.assertEqual(len(meldungen), 1)
        self.assertFalse(scanner._running.is_set())

    def test_frequenzgrenzen_und_geräteauswahl(self):
        befehl = self.gui._spektrumbefehl(98125000, 99450000, 12500, 0, 28, 1)
        self.assertIn("98125000:99450000:12500", befehl)
        self.assertEqual(befehl[-3:], ["-d", "1", "-"])
        self.assertEqual("-P" in befehl, sys.platform == "win32")

    def test_suche_übernimmt_vollständige_zeilen_nach_zeitlimit(self):
        suche = self.gui.TetraSignalSearchWorker([], gain=28)
        suche._running.set()
        prozess = mock.Mock()
        prozess.communicate.side_effect = [
            self.gui.subprocess.TimeoutExpired("rtl_power", 1),
            ("a,b,100,200,5,4,-1,-nan(ind),-2\na,b,100,200,5,4,-3", None),
        ]
        with mock.patch.object(self.gui.subprocess, "Popen", return_value=prozess):
            self.assertEqual(suche._scan_range(100, 200), [(100, -1), (110, -2)])
        self.assertFalse(suche._procs)

    def test_stopp_verhindert_späteren_neustart(self):
        fenster = self._neues_fenster()
        fenster.scheduler_enable_cb.setChecked(True)
        fenster.startkalibrierung.start(1500)
        with mock.patch.object(fenster, "start"), mock.patch.object(fenster, "start_decoding") as starten:
            fenster.current_frequency = 100000000
            fenster.run_scheduled_cycle()
            self.assertTrue(fenster.phasenwechsel.isActive())
            fenster.overview_stop_btn.click()
            for timer in (fenster.phasenwechsel, fenster.zyklusende, fenster.scheduler_timer,
                          fenster.startkalibrierung):
                self.assertFalse(timer.isActive())
            fenster._run_decode_phase()
            starten.assert_not_called()

    def test_zeitplan_bleibt_nach_regulärem_ende_aktiv(self):
        fenster = self._neues_fenster()
        fenster.scheduler_enable_cb.setChecked(True)
        with mock.patch.object(fenster, "start") as starten:
            fenster.run_scheduled_cycle()
            fenster.run_scheduled_cycle()
            starten.assert_called_once()
            fenster.phasenwechsel.stop()
            fenster._run_decode_phase()
            self.assertTrue(fenster.zyklusende.isActive())
            fenster._zyklus_beenden()
            self.assertFalse(fenster.zyklusende.isActive())
            self.assertTrue(fenster.scheduler_timer.isActive())

    def test_fenstergröße_und_tokenfeld(self):
        fenster = self._neues_fenster()
        self.assertEqual(fenster.token_edit.echoMode(), self.gui.QtWidgets.QLineEdit.Password)
        fenster.show()
        for design in ("dark", "light"):
            fenster.apply_theme(design)
            for sprache in ("en", "de"):
                self._sprache_wechseln(fenster, sprache)
                fenster.resize(800, 600)
                for index in range(fenster.tabs.count()):
                    fenster.tabs.setCurrentIndex(index)
                    self.anwendung.processEvents()
                    self.assertLessEqual(fenster.width(), 800)
                    self.assertLessEqual(fenster.height(), 600)
                    self.assertTrue(fenster.tabs.currentWidget().widget().isVisible())

    @unittest.skipUnless(os.name == "nt", "Windows-Datenschutz")
    def test_token_verschlüsselt_und_löschbar(self):
        pfad = Path(self.gui.CONFIG_FILE)
        token = "Testwert-äöüß-12345"
        pfad.write_text(json.dumps({"telegram_token": token}), encoding="utf-8")
        self.assertTrue(self.gui.save_config(self.gui.load_config()))
        self.assertNotIn("Testwert", pfad.read_text(encoding="utf-8"))
        self.assertEqual(self.gui.load_config()["telegram_token"], token)
        self.assertTrue(self.gui.save_config({"telegram_token": ""}))
        self.assertNotIn("telegram_dpapi", self.gui.load_config())

    def test_defektes_profil_bleibt_erhalten(self):
        with mock.patch.object(self.gui, "CONFIG_FILE", str(self.profil / "defekt.json")):
            pfad = Path(self.gui.CONFIG_FILE)
            pfad.write_bytes(b"{")
            with self.assertLogs("tetra", level="ERROR"):
                self.assertEqual(self.gui.load_config(), {})
                self.assertFalse(self.gui.save_config({}))
            self.assertEqual(pfad.read_bytes(), b"{")

    def test_schreibfehler_erhält_vorheriges_profil(self):
        pfad = Path(self.gui.CONFIG_FILE)
        vorher = pfad.read_bytes()
        with mock.patch.object(os, "replace", side_effect=PermissionError), self.assertLogs("tetra"):
            self.assertFalse(self.gui.save_config({"language": "en"}))
        self.assertEqual(pfad.read_bytes(), vorher)

    def test_verzögertes_beenden_ohne_erzwungenen_abbruch(self):
        fenster = self._neues_fenster()
        arbeiter = mock.Mock()
        arbeiter.isRunning.return_value = True
        arbeiter.wait.return_value = False
        fenster.calibration_worker = arbeiter
        self.assertFalse(fenster.stop_calibration(wait=True))
        arbeiter.terminate.assert_not_called()
        with mock.patch.object(self.gui.QtCore.QTimer, "singleShot") as verzögerung:
            ereignis = self.gui.QtGui.QCloseEvent()
            fenster.closeEvent(ereignis)
            self.assertFalse(ereignis.isAccepted())
            verzögerung.assert_called_once_with(250, fenster.close)
        arbeiter.isRunning.return_value = False
        self.assertTrue(fenster.close())

    def test_schlüsselbund_bei_fehlgeschlagenem_profilwechsel(self):
        profil = Path(self.gui.CONFIG_FILE)
        vorher = profil.read_bytes()
        schlüsselbund = mock.Mock()
        schlüsselbund.get_password.return_value = "bisher"
        werte = {"telegram_schlüssel": "alt", "telegram_token": "neu"}
        modul = self.gui.einstellungen
        with mock.patch.dict(sys.modules, {"keyring": schlüsselbund}), \
                mock.patch.object(modul, "os", wraps=os) as system:
            system.name = "posix"
            system.replace.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                modul.speichern(profil, werte)
        kennung = schlüsselbund.set_password.call_args.args[1]
        self.assertNotEqual(kennung, "alt")
        schlüsselbund.delete_password.assert_called_once_with("tetra-decode", kennung)
        self.assertEqual(profil.read_bytes(), vorher)
        self.assertEqual(werte["telegram_schlüssel"], "alt")

    def test_scheduler_deaktivieren_stoppt_aktiven_zyklus(self):
        fenster = self._neues_fenster()
        fenster.scheduler_enable_cb.setChecked(True)
        with mock.patch.object(fenster, "start"):
            fenster.run_scheduled_cycle()
            fenster.scheduler_enable_cb.setChecked(False)
            self.assertFalse(fenster.phasenwechsel.isActive())
            self.assertFalse(fenster.scheduler_timer.isActive())

    def test_telegram_mit_zeitlimit_ohne_token_im_fehlerprotokoll(self):
        with mock.patch.object(self.gui.requests, "post",
                               side_effect=self.gui.requests.Timeout("geheim")) as senden:
            with self.assertLogs("tetra") as protokoll:
                self.gui.MainWindow._telegram_senden("geheim", {})
            self.assertEqual(senden.call_args.kwargs["timeout"], (3, 8))
            self.assertNotIn("geheim", str(protokoll.output))


if __name__ == "__main__":
    unittest.main()

# © 2026 Erik Schauer, do1ffe@darc.de
