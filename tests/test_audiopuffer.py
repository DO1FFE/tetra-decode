import unittest
from unittest.mock import patch

from audiopuffer import Audiopuffer


class AudiopufferTests(unittest.TestCase):
    def setUp(self):
        self.p = Audiopuffer()
        self.block = b"\x01\x02" * 160
        zeit = patch("audiopuffer.time.monotonic", return_value=0)
        self.uhr = zeit.start()
        self.addCleanup(zeit.stop)

    def test_lange_pause_und_digitale_stille(self):
        for i in range(7):
            self.uhr.return_value = i / 2
            self.p.einfügen(self.block)
        self.uhr.return_value = 4.5
        self.p.einfügen(bytes(320))
        self.uhr.return_value = 4.52
        self.p.einfügen(bytes(320))
        self.assertEqual(self.p.pauseninfo(), (1, 1500, 40))
        self.assertEqual(self.p.unterläufe, 0)
        self.assertEqual(self.p.messung.stand()[2][0][-3:], ("PCM", 3000, 1500))

    def test_messpunkte_und_begrenzter_verlauf(self):
        m = self.p.messung
        self.assertFalse(m.status("Fehler"))
        m.status("TAKT UDP x 1000")
        self.assertFalse(m.stand()[0])
        m.status("TAKT BEREIT")
        self.assertTrue(m.stand()[0])
        for i in range(125):
            m.status("TAKT UDP 2940 1060")
        m.status("TAKT CODEC 2941 1059")
        _, anzahl, daten = m.stand()
        self.assertEqual(anzahl, {"UDP": 125, "CODEC": 1})
        self.assertEqual(len(daten), 120)
        self.assertEqual(daten[-1][-3:], ("CODEC", 2941, 1059))

    def test_vorlauf_und_kurze_meldung(self):
        self.p.einfügen(self.block)
        self.assertEqual(self.p.abholen(160), bytes(320))
        self.uhr.return_value = .241
        self.assertEqual(self.p.abholen(320), self.block + bytes(320))
        self.assertEqual(self.p.ausgegeben, 320)
        self.uhr.return_value = 3
        self.p.einfügen(self.block)
        self.assertEqual(self.p.unterläufe, 0)

    def test_lücke_und_treiber(self):
        self.p.einfügen(self.block * 12)
        self.uhr.return_value = .15
        self.assertEqual(self.p.abholen(160), bytes(320))
        self.uhr.return_value = .24
        self.assertEqual(self.p.abholen(1920), self.block * 12)
        self.p.abholen(160)
        self.uhr.return_value = .29
        self.p.einfügen(self.block)
        self.assertEqual((self.p.unterläufe, self.p.ziel), (1, 320))
        self.assertIn("290/290 ms", self.p.anzeige()[0])
        self.assertEqual(self.p.fehlende_bytes, 320)
        self.p.abholen(160)
        self.assertEqual(self.p.fehlende_bytes, 640)
        for _ in range(6):
            self.p.abholen(160, True)
        self.assertEqual((self.p.treiber, self.p.ziel), (6, 320))

    def test_sanfte_lücke_über_blockgrenzen(self):
        wert = (16000).to_bytes(2, "little")
        self.p.einfügen(wert * 320)
        self.uhr.return_value = .25
        self.assertEqual(self.p.wiedergabe(320), wert * 320)
        pause = self.p.wiedergabe(16) + self.p.wiedergabe(304)
        self.assertEqual(list(memoryview(pause).cast("h")[:41]),
                         list(range(15600, -1, -400)) + [0])
        self.uhr.return_value = .34
        self.p.einfügen(wert * 320)
        self.uhr.return_value = .49
        neu = self.p.wiedergabe(320)
        self.assertEqual(list(memoryview(neu).cast("h")[:40]), list(range(400, 16001, 400)))
        self.assertEqual(self.p.ausgegeben, 1280)
        self.assertEqual(self.p.unterläufe, 1)

    def test_teilblock_und_negativer_pegel(self):
        self.p.einfügen(b"\x00\x80" * 160)
        self.uhr.return_value = .25
        block = memoryview(self.p.wiedergabe(320)).cast("h")
        self.assertEqual((block[159], block[199], block[-1]), (-32768, 0, 0))
        self.assertTrue(-32768 < block[160] < 0)
        self.assertEqual(self.p.pegel()[2:], (32768, 32768))
        self.assertEqual(self.p.pegel()[2:], (0, 32768))

    def test_abrufverzug_ohne_decoderlücke(self):
        self.p.einfügen(self.block * 12)
        self.uhr.return_value = .25
        self.p.wiedergabe(320)
        self.uhr.return_value = .31
        self.p.wiedergabe(320, True)
        self.assertEqual((self.p.verspätung, self.p.treiber, self.p.unterläufe), (20, 1, 0))
        self.assertEqual(self.p.ziel, 240)

    def test_wiederanlauf_mit_begrenzter_wartezeit(self):
        self.p.ziel = 320
        self.p.einfügen(self.block * 16)
        self.uhr.return_value = .32
        self.assertEqual(self.p.abholen(2560), self.block * 16)
        self.p.abholen(160)
        self.uhr.return_value = .38
        self.p.einfügen(self.block * 3)
        self.assertEqual(self.p.abholen(160), bytes(320))
        self.uhr.return_value = .44
        self.p.einfügen(self.block * 3)
        self.assertEqual(self.p.abholen(160), bytes(320))
        self.assertEqual(self.p.ziel, 400)
        self.uhr.return_value = .53
        self.assertEqual(self.p.abholen(960), self.block * 6)
        self.p.abholen(160)
        self.uhr.return_value = 2
        self.p.einfügen(self.block * 6)
        self.uhr.return_value = 2.15
        self.assertEqual(self.p.abholen(160), bytes(320))
        self.uhr.return_value = 2.41
        self.assertEqual(self.p.abholen(960), self.block * 6)
        self.assertEqual(self.p.unterläufe, 1)

    def test_424_ms_eingangsabstand(self):
        self.p.einfügen(self.block * 8)
        for i in range(21):
            self.uhr.return_value = i * .02
            self.p.abholen(160)
        self.uhr.return_value = .424
        self.p.einfügen(self.block * 3)
        for i in range(22, 30):
            self.uhr.return_value = i * .02
            if self.p.abholen(160) == self.block:
                break
        self.assertEqual(self.p.letzte_lücke, 424)
        self.assertEqual(self.p.ziel, 440)
        self.assertEqual(self.p.ausgegeben, 9 * 320)
        self.assertLessEqual(self.p.fehlende_bytes // 16, 180)

    def test_wiederholte_lieferpausen(self):
        # Erst 240 ms, dann 120 ms und nach weiteren 180 ms der Rest.
        eingänge = {0: 12, 15: 6, 24: 18, 30: 12}
        ausgabe = bytearray()
        for schritt in range(90):
            self.uhr.return_value = schritt * .02
            if schritt in eingänge:
                self.p.einfügen(self.block * eingänge[schritt])
            ausgabe.extend(self.p.abholen(160))
        self.assertEqual(self.p.unterläufe, 0)
        self.assertIn(self.block * 48, ausgabe)
        self.assertEqual(self.p.fehlende_bytes, 0)
        self.assertEqual(self.p.ausgegeben, len(self.block) * 48)

    def test_digitale_stille_verändert_keinen_vorlauf(self):
        for i in range(60):
            self.uhr.return_value = i * .35
            self.p.einfügen(bytes(3200))
            self.uhr.return_value += .25
            self.p.abholen(1600)
            self.p.abholen(160)
        self.assertEqual((self.p.unterläufe, self.p.ziel), (0, 240))

    def test_überlauf(self):
        self.p.einfügen(bytes(16000) + self.block * 12)
        self.uhr.return_value = .24
        self.assertEqual(self.p.überläufe, 1)
        self.assertEqual(self.p.abholen(1920), self.block * 12)

    def test_schwankende_anlieferung(self):
        self._anlieferung(4)

    def test_direktempfang_mit_reserve(self):
        for abstand, vorher, nachher in ((164, 100, 0), (311, 180, 140), (462, 340, 260)):
            for reserve, erwartet in ((0, vorher), (80, nachher)):
                p = Audiopuffer(reserve)
                eingänge = [(0, 12), (400, 3), (400 + abstand, 3)]
                for ms in range(0, 1600, 40):
                    while eingänge and eingänge[0][0] <= ms:
                        zeit, anzahl = eingänge.pop(0)
                        self.uhr.return_value = zeit / 1000
                        p.einfügen(self.block * anzahl)
                    self.uhr.return_value = ms / 1000
                    p.abholen(320)
                leer, warten, lücken = p.diagnose()
                self.assertEqual(leer + warten, erwartet)
                self.assertEqual(p.ausgegeben, len(self.block) * 18)
                self.assertEqual(len(lücken), int(erwartet > 0))
                if abstand == 164 and not reserve:
                    self.assertEqual((leer, warten), (60, 40))

    def test_windows_schübe_und_lücken(self):
        for abstand, menge, stille in ((113, 3, 0), (166, 3, 100), (166, 9, 60),
                                        (311, 3, 180), (445, 9, 340)):
            with self.subTest(abstand=abstand, menge=menge):
                puffer = Audiopuffer()
                eingänge = [(0, 12), (400, 3), (400 + abstand, menge)]
                ausgabe = bytearray()
                for ms in range(0, 1600, 40):
                    while eingänge and eingänge[0][0] <= ms:
                        zeit, anzahl = eingänge.pop(0)
                        self.uhr.return_value = zeit / 1000
                        puffer.einfügen(self.block * anzahl)
                    self.uhr.return_value = ms / 1000
                    ausgabe.extend(puffer.abholen(320))
                self.assertEqual(puffer.fehlende_bytes, stille * 16)
                self.assertEqual(ausgabe.replace(b"\0", b""), self.block * (15 + menge))
                self.assertEqual(puffer.unterläufe, int(stille > 0))

    def test_wiederholte_aussetzer_und_neuer_ruf(self):
        self.p.einfügen(self.block * 3)
        self.uhr.return_value = .24
        self.p.abholen(640)
        self.uhr.return_value = .32
        self.p.einfügen(self.block * 3)
        self.assertEqual(self.p.ziel, 340)  # 320 ms Abstand plus 20 ms Reserve
        self.uhr.return_value = .41
        self.assertEqual(self.p.abholen(640), self.block * 3 + bytes(320))
        self.uhr.return_value = .49
        self.p.einfügen(self.block * 3)
        self.assertEqual(self.p.nachlauf_ms, 160)
        self.assertEqual(self.p.ziel, 420)
        self.uhr.return_value = .66
        self.p.abholen(640)
        self.uhr.return_value = 2
        self.p.einfügen(self.block * 3)
        self.assertIsNone(self.p.letzter_aussetzer)
        self.assertEqual(self.p.unterläufe, 2)

    def test_verzögerung_um_180_ms(self):
        self._anlieferung(9)

    def _anlieferung(self, verzögerung):
        daten = [bytes([i % 251]) * 960 for i in range(400)]
        ausgabe = bytearray()
        i = 0
        for schritt in range(1230):
            self.uhr.return_value = schritt * .02
            while i < len(daten) and i * 3 + (verzögerung if i % 17 == 10 else 0) <= schritt:
                self.p.einfügen(daten[i])
                i += 1
            vorher = self.p.ausgegeben
            block = self.p.abholen(160)
            ausgabe.extend(block[:self.p.ausgegeben-vorher])
        self.assertEqual(ausgabe, b"".join(daten))
        self.assertEqual(self.p.ziel, 240)
        self.assertEqual(self.p.unterläufe, 0)


# © 2026 Erik Schauer, do1ffe@darc.de
