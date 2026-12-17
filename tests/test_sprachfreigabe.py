# Freigaben nach einem Verschlüsselungshinweis prüfen.
import threading
import unittest
from unittest.mock import Mock

from zeitschlitze import ZeitschlitzDecoder


class Freigabetests(unittest.TestCase):
    def test_bestätigte_freigabe(self):
        def fabrik(*args):
            return Mock(_lock=threading.Lock(), ausgabemarker=[63],
                        platzzeiten=[0]*4, sprachkanal=None)

        decoder = ZeitschlitzDecoder(fabrik, None, lambda: None, "safe")
        decoder._hinweis = Mock()
        self.assertTrue(decoder.rahmen("TD-TAKT 1 2 3 4"))

        def prüfen(marker, frei):
            decoder.rahmen(f"TD-RAHMEN 120 4 {marker} " + "1"*432)
            self.assertEqual(decoder.gesperrt, [True, True, True, not frei])

        def zuweisen(crc=1, art=0):
            decoder.ressourcen(f"TMV-UNITDATA.ind CRC={crc}", False)
            decoder.ressourcen(
                f"RESOURCE Encr={art} Addr=SSI + Usage Marker(123/U63)", bool(art))

        decoder.set_encrypted()
        zuweisen(crc=0)
        prüfen(63, False)
        zuweisen()
        decoder.freigaben[63] -= 12
        prüfen(63, False)
        zuweisen()
        prüfen(63, True)
        prüfen(62, False)
        zuweisen()
        prüfen(63, True)
        zuweisen(art=1)
        prüfen(63, False)
        zuweisen()
        prüfen(63, True)
        decoder.set_encrypted()
        prüfen(63, False)


# © 2026 Erik Schauer, do1ffe@darc.de
