"""QPSK-Konstellationsmessung nach DSD-neo, eigenständig mit NumPy umgesetzt.

Referenz arancormonk/dsd-neo a828d7ab, rtl_view_rings.cpp und snr_bias.cpp.
Die Schätzung nach dem Differenzbildner ist keine kalibrierte HF-Messung.
"""

import math
import runpy
import sys

import numpy as np


def auswerten(symbole):
    werte = np.asarray(symbole[-4096:], dtype=np.complex128)
    if len(werte) <= 64 or not np.isfinite(werte).all():
        return None
    achsen = np.abs(np.column_stack((werte.real, werte.imag)))
    mitte = achsen.mean(axis=0)
    if mitte.min() <= 1e-9:
        return None
    # Getrennte I/Q-Amplituden und gleich lange Achsen vergleichen.
    verhältnisse = []
    for ideal in (mitte, np.full(2, mitte.mean())):
        fehler = np.square(achsen - ideal).sum()
        leistung = len(werte) * np.dot(ideal, ideal)
        if fehler > 0 and leistung > 1e-9:
            verhältnisse.append(leistung / fehler if fehler > 1e-12 else 1e12)
    if not verhältnisse:
        return None
    verhältnis = max(verhältnisse)
    # TETRA mit RRC-Filter, 9 kHz äquivalente Rauschbandbreite, 18 kBd.
    korrektur = 1.92 + 10 * math.log10(9000 / 18000)
    return 10 * math.log10(verhältnis) - korrektur, 100 / math.sqrt(verhältnis)


def starten(pfad):
    from gnuradio import gr

    demodulator = runpy.run_path(pfad)

    class Messung(gr.sync_block):
        def __init__(self):
            super().__init__(name="Signalqualität", in_sig=[np.complex64], out_sig=None)
            self.rest = np.empty(0, dtype=np.complex64)

        def work(self, eingang, ausgang):
            daten = np.concatenate((self.rest, eingang[0]))
            while len(daten) >= 4096:
                ergebnis = auswerten(daten[:4096])
                if ergebnis:
                    print("QUALITAET %.3f %.3f" % ergebnis, file=sys.stderr, flush=True)
                daten = daten[4096:]
            self.rest = daten.copy()
            return len(eingang[0])

    def aufbauen():
        kette = demodulator["simdemod3"]()
        kette.messung = Messung()
        kette.connect(kette.digital_diff_phasor_cc_0, kette.messung)
        return kette

    demodulator["main"](top_block_cls=aufbauen)


if __name__ == "__main__":
    starten(sys.argv[1])

# © 2026 Erik Schauer, do1ffe@darc.de
