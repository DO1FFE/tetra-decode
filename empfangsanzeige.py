"""Anzeigen für den Direktempfang. Alle Messzeiten sind monoton."""

import sys
from collections import deque
from statistics import median

from PyQt5 import QtCore, QtGui, QtWidgets
from übersetzungen import aktuelle_sprache


# Reihenfolge bestimmt die Hauptfarbe bei gleichzeitigen Meldungen.
NUTZUNG = {
    "sprache": ("Sprache", "Voice", "#00765f", "#62e2bc"),
    "daten": ("Daten", "Data", "#155dab", "#79bdff"),
    "ruf": ("Ruf", "Call", "#7942ae", "#d0a6ff"),
    "verkehr": ("Verkehr", "Traffic", "#966000", "#ffcb68"),
    "steuerung": ("Steuerung", "Control", "#a13e51", "#ffa5b4"),
    "netz": ("Netz", "Network", "#006e80", "#65d9eb"),
}


def nutzungsname(art):
    return wort(*NUTZUNG[art][:2])


def wort(deutsch, englisch):
    return englisch if aktuelle_sprache() == "en" else deutsch


def system_dunkel():
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as schlüssel:
                return winreg.QueryValueEx(schlüssel, "AppsUseLightTheme")[0] == 0
        except OSError:
            pass
    return QtWidgets.QApplication.palette().window().color().lightness() < 128


class Tabellenwert(QtWidgets.QTableWidgetItem):
    def __lt__(self, anderes):
        if self.column() in (0, 2, 3):
            rolle = QtCore.Qt.UserRole if self.column() == 0 else QtCore.Qt.UserRole + 20
            try:
                return int(self.data(rolle)) < int(anderes.data(rolle))
            except (ValueError, TypeError):
                pass
        return super().__lt__(anderes)


class Empfangsleiste(QtWidgets.QWidget):
    def __init__(self, eltern):
        super().__init__(eltern)
        self.dunkel = False
        self.kompakt = False
        self.leeren()

    def leeren(self):
        self.punkte = deque(maxlen=150)
        self.jetzt = 0
        self.stufe = None
        self.takt = None
        self.plätze = (False,) * 4
        self.nutzung = None
        self.spitze = 0
        self.update()

    def größe(self, kompakt):
        self.kompakt = kompakt
        self.setFixedHeight(self.fontMetrics().height() * (2 if kompakt else 3) + 10)

    def messen(self, jetzt, qualität, backend, spitze, nutzung=None):
        self.nutzung = nutzung
        self.jetzt = jetzt
        self.spitze = min(1, max(0, spitze / 32768))
        self.stufe = None
        if qualität is not None and hasattr(qualität, "symbole"):
            with qualität.sperre:
                werte = [(s, e) for t, s, e in qualität.symbole if 0 <= jetzt-t < 1]
            if werte:
                snr, evm = map(median, zip(*werte))
                self.stufe = 2 if snr >= 17 and evm <= 16 else 1 if snr >= 12 and evm <= 25 else 0
                self.punkte.append((jetzt, snr))
        while self.punkte and jetzt - self.punkte[0][0] > 60:
            self.punkte.popleft()
        self.takt = getattr(backend, "taktwerte", None) if jetzt - getattr(backend, "taktzeit", -100) < 8 else None
        self.plätze = tuple(jetzt - t < 0.8 for t in getattr(backend, "platzzeiten", [-100]*4))
        self.setToolTip(wort(
            "SNR der letzten 60 Sekunden (0–30 dB). Richtwerte für gut ab 17 dB und bis 16 % EVM, mittel ab 12 dB und bis 25 %. Sync zeigt erkannte Zeitschlitze im letzten Messfenster. Farbige Striche zeigen die bisherige Nutzung seit Programmstart. Ausgefüllte Felder markieren die letzten 0,8 Sekunden. Details unter TS 1–4.",
            "SNR over 60 seconds (0–30 dB). Good from 17 dB up to 16% EVM, fair from 12 dB up to 25%. Sync shows detected slots in the last window. Slots Colored bars show usage since launch. Filled slots indicate the last 0.8 seconds. See TS 1–4 for details."))
        self.update()

    def paintEvent(self, ereignis):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        f = QtGui.QColor
        text, grau, grund, rand, grün, gelb, rot, blau = map(f, (
            ("#edf5ff", "#b2c7dc", "#1b2b3d", "#394e63", "#54debf", "#ffcb68", "#ff9186", "#78bcff")
            if self.dunkel else
            ("#122b44", "#425d78", "#ffffff", "#dce6ef", "#007669", "#936000", "#b83329", "#1266af")))
        h = self.height()
        z = self.fontMetrics().height()
        def kasten(x, y, b, höhe, farbe):
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(farbe)
            p.drawRoundedRect(QtCore.QRectF(x, y, b, höhe), 4, 4)
        def schrift(x, y, b, inhalt, farbe, fett=False):
            font = self.font()
            font.setBold(fett)
            p.setFont(font)
            p.setPen(farbe)
            p.drawText(QtCore.QRect(x, y, b, z+2), QtCore.Qt.AlignCenter,
                       p.fontMetrics().elidedText(inhalt, QtCore.Qt.ElideRight, max(1,b)))
        kasten(0, 0, self.width(), h, grund)
        grenzen = [int(self.width()*v) for v in (0, .34, .55, .81, 1)]
        for x in grenzen[1:-1]:
            p.fillRect(x, 6, 1, h-12, rand)
        x, y, a, ende = grenzen[1:]
        farbe = grau if self.stufe is None else (rot, gelb, grün)[self.stufe]
        urteil = "—" if self.stufe is None else (wort("Schwach","Weak"), wort("Mittel","Fair"), wort("Gut","Good"))[self.stufe]
        breite = min(x//2, 115)
        schrift(0, 3, breite, "SNR · 60 s", grau)
        schrift(0, h-z-6, breite, urteil, farbe, True)
        for wert in (10, 20):
            p.fillRect(breite, int(h-6-wert*(h-12)/30), x-breite-9, 1, rand)
        vorher = None
        p.setPen(QtGui.QPen(farbe, 2))
        for t, snr in self.punkte:
            punkt = QtCore.QPointF(x-10-(self.jetzt-t)*(x-breite-10)/60,
                                   h-6-min(30,max(0,snr))*(h-12)/30)
            if vorher and t-vorher[0] < 1.6:
                p.drawLine(vorher[1], punkt)
            else:
                p.drawPoint(punkt)
            vorher = t, punkt
        sync, farbe = "—", grau
        if self.takt:
            ok, fehlt, _, neu = self.takt
            gesamt = ok + fehlt
            if gesamt:
                anteil = f"{100 * ok / gesamt:.1f} %"
                sync = f"{ok} / {gesamt} · {anteil}"
                if p.fontMetrics().horizontalAdvance(sync) + 22 > y-x:
                    sync = anteil
            farbe = rot if neu or not ok else grün if fehlt <= 3 else gelb
        schrift(x, 3, y-x, "Sync", grau)
        schrift(x, h-z-6, y-x, sync, farbe, True)
        schrift(y, 3, a-y, wort("Zeitschlitze", "Time slots"), grau)
        b = (a-y-16)//4
        for i, aktiv in enumerate(self.plätze):
            links = y+8+i*b
            farbe = blau
            if self.nutzung:
                bisher, live = self.nutzung[i]
                aktiv = bool(live)
                for art in NUTZUNG:
                    if art in live:
                        farbe = f(NUTZUNG[art][3 if self.dunkel else 2])
                        break
                arten = [art for art in NUTZUNG if art in bisher]
                for j, art in enumerate(arten):
                    breite = (b-5)//len(arten)
                    p.fillRect(links+1+j*breite, h-3, breite-1, 3,
                               f(NUTZUNG[art][3 if self.dunkel else 2]))
            kasten(links, h-z-6, b-3, z+2, farbe if aktiv else rand)
            schrift(links, h-z-6, b-3, ("● " if aktiv else "") + str(i+1),
                    grund if aktiv else text, True)
        schrift(a, 3, ende-a, f"Audio · {self.spitze:.0%}", text)
        b = max(1, (ende-a-20)//18)
        for i in range(18):
            farbe = grün if i < 13 else gelb if i < 17 else rot
            p.fillRect(a+10+i*b, h-z-2, max(1,b-2), z-5, farbe if self.spitze*18 > i else rand)
        p.end()


# © 2026 Erik Schauer, do1ffe@darc.de
