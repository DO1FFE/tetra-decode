"""Atomare Profilablage und benutzergebundener Schutz für Telegram."""
import base64
import ctypes
import json
import logging
import math
import os
import tempfile
from pathlib import Path
from uuid import uuid4


def _windows_schutz(daten, entschlüsseln=False):
    class Datenblock(ctypes.Structure):
        _fields_ = [("länge", ctypes.c_uint32), ("daten", ctypes.c_void_p)]

    puffer = ctypes.create_string_buffer(daten)
    eingang = Datenblock(len(daten), ctypes.addressof(puffer))
    ausgang = Datenblock()
    bibliothek = ctypes.windll.crypt32
    funktion = bibliothek.CryptUnprotectData if entschlüsseln else bibliothek.CryptProtectData
    if not funktion(ctypes.byref(eingang), None, None, None, None, 1, ctypes.byref(ausgang)):
        raise OSError("Windows-Datenschutz nicht verfügbar")
    try:
        return ctypes.string_at(ausgang.daten, ausgang.länge)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(ausgang.daten))


def lesen(pfad):
    werte = json.loads(Path(pfad).read_text(encoding="utf-8-sig"))
    if not isinstance(werte, dict):
        raise ValueError("Ungültiges Profil")
    for feld in ("ppm", "ui_profile_version", "scheduler_interval", "audio_agc_level",
                 "calibration_search_khz", "tetra_max_candidates", "monitor_cycle_delay_sec"):
        if feld in werte:
            zahl = int(werte[feld])
            if not -(2**31) <= zahl < 2**31:
                raise ValueError(feld)
            werte[feld] = zahl
    if not math.isfinite(float(werte.get("calibration_ref_mhz", 99.2))):
        raise ValueError("calibration_ref_mhz")
    for feld in ("telegram_token", "telegram_chat"):
        if feld in werte and not isinstance(werte[feld], str):
            raise ValueError(feld)
    if isinstance(werte.get("talkgroups"), dict):
        for gruppe in werte["talkgroups"].values():
            if isinstance(gruppe, dict):
                int(gruppe.get("count", 0))
    return werte


def laden(pfad):
    werte = lesen(pfad)
    if werte.get("telegram_dpapi"):
        daten = base64.b64decode(werte["telegram_dpapi"], validate=True)
        werte["telegram_token"] = _windows_schutz(daten, True).decode()
        del werte["telegram_dpapi"]
    elif werte.get("telegram_schlüssel"):
        import keyring
        token = keyring.get_password("tetra-decode", werte["telegram_schlüssel"])
        if token is None:
            raise ValueError("Schlüsselbund nicht verfügbar")
        werte["telegram_token"] = token
    return werte


def speichern(pfad, werte):
    ziel = Path(pfad)
    profil = dict(werte)
    token = profil.pop("telegram_token", "").strip()
    bisher = profil.pop("telegram_schlüssel", None)
    neu = None
    if os.name == "nt" and token:
        profil["telegram_dpapi"] = base64.b64encode(_windows_schutz(token.encode())).decode()
    elif token:
        import keyring
        if bisher and keyring.get_password("tetra-decode", bisher) == token:
            profil["telegram_schlüssel"] = bisher
        else:
            neu = uuid4().hex
            profil["telegram_schlüssel"] = neu
    inhalt = json.dumps(profil, ensure_ascii=False, indent=2, allow_nan=False)
    temporär = None
    aufräumen = None
    try:
        with tempfile.NamedTemporaryFile(dir=ziel.parent, delete=False) as datei:
            temporär = Path(datei.name)
            datei.write(inhalt.encode("utf-8"))
            datei.flush()
            os.fsync(datei.fileno())
        if neu:
            keyring.set_password("tetra-decode", neu, token)
            aufräumen = neu
        os.replace(temporär, ziel)
        temporär = None
        aufräumen = bisher if bisher != profil.get("telegram_schlüssel") else None
        if os.name != "nt":
            werte["telegram_schlüssel"] = profil.get("telegram_schlüssel")
    finally:
        if temporär:
            temporär.unlink(missing_ok=True)
        if aufräumen:
            try:
                import keyring
                keyring.delete_password("tetra-decode", aufräumen)
            except Exception:
                logging.getLogger("tetra").warning("Veralteter Schlüssel konnte nicht entfernt werden.")


# © 2026 Erik Schauer, do1ffe@darc.de
