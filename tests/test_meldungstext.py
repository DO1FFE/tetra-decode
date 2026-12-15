import unittest

from unittest.mock import patch
from meldungstext import Rufanzeige, Telegrammfolgen, meldungstext


def rahmen(bits):
    return f"RESOURCE Encr=0 len_field=28 l1_len=222 l2_len={len(bits)} Addr=SSI(16777215): {bits}"


def sds(daten):
    bits = "0010" + "010" + "01111" + "01" + f"{42:024b}" + "11"
    return rahmen(bits + f"{len(daten)*8:011b}" + "".join(f"{byte:08b}" for byte in daten))


class Meldungen(unittest.TestCase):
    def test_letzte_zehn_rufe(self):
        anzeige = Rufanzeige()
        for ruf in range(12):
            bits = f"{ruf:014b}" + "0"*21 + "100101" + f"{567:024b}" + "0"
            for _ in range(4):
                anzeige.erfassen(7, bits, ("SSI", "123"))
        self.assertEqual(len(anzeige.verlauf), 10)
        self.assertIn("Ruf 11 · Absender SSI 567 → Empfänger SSI 123", anzeige.verlauf[0])
        self.assertIn("Ruf 2 ·", anzeige.verlauf[-1])
        anzeige.erfassen(6, bits)
        anzeige.erfassen(7, bits, ("SSI", "123"))
        self.assertIn("Ruf 11 ·", anzeige.verlauf[1])

    def test_fehlende_rufadressen(self):
        anzeige = Rufanzeige()
        zeile = rahmen("001001000111" + f"{8:014b}" + "0"*22)
        meldungstext(zeile.replace("SSI(16777215)", "SSI(321)"), rufanzeige=anzeige)
        self.assertEqual(anzeige.text(), "Ruf 8 · Absender unbekannt → Empfänger SSI 321")
        meldungstext(zeile.replace("SSI(16777215)", "SMI(123)"), rufanzeige=anzeige)
        self.assertEqual(anzeige.text(), "Ruf 8 · Absender unbekannt → Empfänger unbekannt")

    def test_sprechfreigabe(self):
        anzeige = Rufanzeige()
        def melden(typ, ruf, daten):
            zeile = rahmen("0010010" + f"{typ:05b}{ruf:014b}" + daten)
            return meldungstext(zeile, rufanzeige=anzeige)
        adresse = "101" + f"{123456:024b}" + "0"
        melden(7, 42, "0"*21 + "100" + adresse)
        self.assertIn("Absender SSI 123456", anzeige.text())
        self.assertIn("Empfänger alle Geräte", anzeige.text())
        vorher = anzeige.text()
        self.assertIn("Sprechfreigabe für SSI 888", melden(11, 42, "1100010101" + f"{888:024b}" + "0"))
        self.assertEqual(anzeige.text(), vorher)
        melden(13, 43, "11000" + "11" + "000001" + adresse)
        self.assertEqual(anzeige.text(), vorher)
        melden(7, 43, "0"*21 + "100" + adresse)
        self.assertEqual(len(anzeige.text().splitlines()), 2)
        melden(9, 42, "00")
        self.assertIn("Ruf 43", anzeige.text())
        melden(6, 43, "0000000")
        self.assertNotIn("123456", anzeige.text())
        for ungültig in ("01000", "10000", "11010"):
            melden(11, 42, ungültig + "10" + adresse)
            self.assertNotIn("123456", anzeige.text())

    @patch("meldungstext.time.monotonic")
    def test_sprechergrenzen(self, uhr):
        uhr.return_value = 10
        anzeige = Rufanzeige()
        zeile = rahmen("001001000111" + f"{3:014b}" + "0"*21 + "100101" + f"{567:024b}" + "0")
        for fehler in (zeile[:-2], zeile.replace("Encr=0", "Encr=1"), "CRC=0 " + zeile):
            meldungstext(fehler, rufanzeige=anzeige)
            self.assertFalse(anzeige.rufe)
        meldungstext(zeile, rufanzeige=anzeige)
        self.assertIn("SSI 567", anzeige.text())
        uhr.return_value = 15
        self.assertEqual(anzeige.text(), "Kein aktueller Rufaufbau")

    @patch("meldungstext.time.monotonic")
    def test_zeitvergleich(self, uhr):
        folgen = Telegrammfolgen()
        kurz = sds(bytes.fromhex("40 45 05 00 20 02"))
        lang = sds(bytes.fromhex("40 45 0D 00 10 9E 00 00 00 00 00 00 00 30"))
        uhr.return_value = 10
        meldungstext(kurz, folgen, 1)
        uhr.return_value = 13
        self.assertIn("alle null", meldungstext(lang))
        self.assertIn("höchstens 3 s", meldungstext(lang, folgen, 1))
        self.assertNotIn("höchstens", meldungstext(lang, folgen, 2))
        self.assertNotIn("höchstens", meldungstext(lang.replace("16777215", "123"), folgen, 1))
        self.assertNotIn("höchstens", meldungstext(lang.replace(f"{42:024b}", f"{43:024b}"), folgen, 1))
        uhr.return_value = 13.01
        self.assertNotIn("höchstens", meldungstext(lang, folgen, 1))
        self.assertNotIn("alle null", meldungstext(lang[:-9] + "1" + lang[-8:]))

    @patch("meldungstext.time.monotonic")
    def test_feldvergleich(self, uhr):
        folgen = Telegrammfolgen()
        start = sds(bytes.fromhex("40 45 0D 00 10 8A 7A 27 00 7A 27 00 00 32"))
        ende = sds(bytes.fromhex("40 45 0D 00 10 94 7A 27 00 00 7C 02 06 34"))
        uhr.return_value = 0
        meldungstext(start.replace("Encr=0", "Encr=1"), folgen, 1)
        self.assertNotIn("wie bei", meldungstext(ende, folgen, 1))
        self.assertIn("identisch", meldungstext(start, folgen, 1))
        uhr.return_value = 15
        self.assertIn("wie bei 8A", meldungstext(ende, folgen, 1))
        self.assertNotIn("wie bei", meldungstext(ende.replace("01111010", "01111011"), folgen, 1))
        uhr.return_value = 16
        self.assertNotIn("wie bei", meldungstext(ende, folgen, 1))
        self.assertFalse(folgen.verlauf)

    def test_telegrammfelder(self):
        for hexwerte, erwartet in (
            ("45 05 00 20 FF", "mögliche Folge-Nr. 255"),
            ("44 05 00 20 00", "Kopf 44"),
            ("45 0D 00 10 9E 00 00 00 00 00 00 00 99", "mögliche Folge-Nr. 153"),
            ("45 0D 00 10 AA 81 00 00 00 19 00 03 12", "Byte 5: AA"),
            ("45 0C 00 08 AA 81 01 00 00 19 00 03", "Daten 81 01 00 00 19 00 03"),
            ("4B 0C 00 08 AA 81 0B 00 00 00 00 00", "Daten 81 0B 00 00 00 00 00"),
            ("45 05 00 20", "Abweichende Länge"),
            ("45 06 00 20 12", "Abweichende Länge"),
            ("45 05 00 21 55", "40 Bit Nutzdaten · Hex"),
        ):
            with self.subTest(hexwerte=hexwerte):
                zeile = sds(bytes.fromhex("40 " + hexwerte))
                text = meldungstext(zeile)
                self.assertIn(erwartet, text)
                self.assertIn("Hex " + hexwerte, text)
                if erwartet.startswith(("Daten ", "Abweichende", "40 Bit")):
                    self.assertNotIn("Folge-Nr.", text)
                self.assertNotIn(hexwerte, meldungstext(zeile.replace("Encr=0", "Encr=1")))

    def test_sds_mit_restbits(self):
        for länge, kennung, typ, kurzbericht in (
            (84, 10, 0, True), (81, 10, 0, False),
            (84, 10, 1, False), (84, 42, 0, False),
        ):
            daten = f"{kennung:08b}{typ:02b}".ljust(länge, "0")
            bits = "0000000100111101" + f"{42:024b}11{länge:011b}" + daten
            text = meldungstext(rahmen(bits))
            self.assertIn(f"Protokoll {kennung} ·", text)
            self.assertEqual("LIP-Kurzpositionsbericht" in text, kurzbericht)
            self.assertNotIn("LIP", meldungstext(rahmen(bits[:-1])))

    def test_anwendungsspezifischer_transport(self):
        for anzahl in (6, 12):
            zeile = sds(bytes.fromhex("C0 00 2A") + bytes(anzahl))
            self.assertIn(f"SDS-TRANSFER · Referenz 42 · {anzahl * 8} Bit Nutzdaten", meldungstext(zeile))
            self.assertNotIn("Referenz", meldungstext(zeile.replace("Encr=0", "Encr=1")))
        for kopf in ("C0", "C0 00", "C0 10 2A", "C0 01 2A"):
            self.assertNotIn("Bit Nutzdaten", meldungstext(sds(bytes.fromhex(kopf))))

    def test_protokoll_64(self):
        zeile = sds(b"@" + "Grüße".encode())
        self.assertIn("möglicher Text „Grüße“", meldungstext(zeile))
        self.assertNotIn("Grüße", meldungstext(zeile.replace("Encr=0", "Encr=1")))
        self.assertIn("32 Bit Nutzdaten · Hex 00 FF 41 42", meldungstext(sds(bytes.fromhex("40 00 FF 41 42"))))
        self.assertIn("0 Bit Nutzdaten", meldungstext(sds(b"@")))
        bits = "0000000100111101" + f"{42:024b}" + "11" + f"{48:011b}" + "01000000" + "0"*40
        self.assertEqual(len(bits), 101)
        self.assertIn("40 Bit Nutzdaten", meldungstext(rahmen(bits)))
        self.assertIn("Restbits 101", meldungstext(rahmen(bits[:42] + f"{51:011b}" + bits[53:] + "101")))

    def test_netz(self):
        zeile = rahmen("0010101010" + "0" * 169)
        self.assertEqual(meldungstext(zeile), "Netzinformation an alle Geräte · 179 Bit")
        self.assertIn("unvollständig", meldungstext(zeile[:-1]))

    def test_zeichen(self):
        for daten in (bytes([2, 1]) + "Grüße".encode("latin1"),
                      bytes([130, 0, 7, 26]) + "Grüße".encode("utf-16-be"),
                      bytes([137, 0, 3, 129, 0, 0, 0]) + "Grüße".encode("latin1")):
            self.assertIn("„Grüße“", meldungstext(sds(daten)))

    def test_gsm(self):
        self.assertIn("hello", meldungstext(sds(bytes.fromhex("02 00 E8 32 9B FD 06"))))

    def test_unbekannt_und_unvollständig(self):
        for daten in (b"\x05\x01Test", b"\x82\x10\x02\x01Test", b"\x02\x1aT"):
            self.assertIn("kein lesbarer Text", meldungstext(sds(daten)))
        zeile = sds(b"\x02\x01Test")
        self.assertNotIn("Test", meldungstext(zeile.replace("Encr=0", "Encr=1")))
        for ende in range(len(zeile)):
            self.assertNotIn("„Test“", meldungstext(zeile[:ende]))


# © 2026 Erik Schauer, do1ffe@darc.de
