import os
import sys
import subprocess
import threading
import shutil
import argparse
from collections import deque
from audiopuffer import Audiomessung, Audiopuffer
from direktsprache import direkttext
import logging
import math
from logging.handlers import TimedRotatingFileHandler
from datetime import datetime
import importlib
import re
import json
from meldungstext import MELDUNGSARTEN, Rufanzeige, Telegrammfolgen, meldungsart, meldungstext
from netzinhaber import NETZINHABER
import csv
from empfangsanzeige import NUTZUNG, nutzungsname, Empfangsleiste, Tabellenwert, system_dunkel, wort
from zeitschlitze import Vierkanalton, ZeitschlitzDecoder, Platzverlauf
from aufnahmeverwaltung import ffmpeg_pfad, Aufnahme, Sprachaufnahme, geprüfte_regeln, verlauf
import time
import tempfile
import einstellungen
import pkgutil
import ctypes.util
import shlex
import glob
import faulthandler
import traceback
from übersetzungen import (
    aktuelle_sprache, anzeigetext, copyright_text, sprache_festlegen,
    startsprache, übersetzen, übersetzungsquelle,
)


def _gespeicherte_startsprache():
    try:
        with open(os.path.expanduser("~/.tetra_gui_config.json"), encoding="utf-8") as datei:
            return json.load(datei).get("language")
    except (OSError, ValueError, AttributeError):
        return None


sprache_festlegen(startsprache(_gespeicherte_startsprache()))

try:
    import requests
except Exception:
    requests = None

try:
    import numpy as np
except Exception:
    pip_verfuegbar = pkgutil.find_loader("pip") is not None
    if pip_verfuegbar:
        hinweis = (
            "Fehlendes Python-Modul 'numpy'. Bitte installiere es, z. B. mit "
            "'python3 -m pip install numpy'."
        )
    else:
        hinweis = (
            "Fehlendes Python-Modul 'numpy' und 'pip' ist nicht verfügbar. "
            "Installiere zuerst pip (z. B. 'python3 -m ensurepip --upgrade' "
            "oder 'sudo apt-get install python3-pip') und danach "
            "'python3 -m pip install numpy'."
        )
    print(anzeigetext(hinweis), file=sys.stderr)
    raise SystemExit(1)
if sys.platform.startswith("linux"):
    libgl = ctypes.util.find_library("GL")
    if libgl is None:
        print(
            anzeigetext("Fehlende Systembibliothek 'libGL.so.1'. Bitte installiere "
            "'libgl1' (z. B. 'sudo apt-get install libgl1') und starte "
            "das Programm erneut."),
            file=sys.stderr,
        )
        raise SystemExit(1)

from PyQt5 import QtWidgets, QtCore, QtGui
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator
import pyaudio


def _anzeigetext_setzen(widget, text, übersetzbar=True):
    """Bewahrt den Originalstatus getrennt von der sichtbaren Sprache."""
    widget._sprachtext = str(text)
    widget._sprachtext_übersetzbar = übersetzbar
    widget.setText(anzeigetext(text) if übersetzbar else str(text))


def _hinweis_setzen(widget, text):
    widget._sprachhinweis = str(text)
    widget.setToolTip(anzeigetext(text))


def _widget_quelltext(widget):
    return getattr(widget, "_sprachtext", widget.text())


def _tabellen_quelltext(item):
    if item is None:
        return ""
    quelle = item.data(QtCore.Qt.UserRole + 20)
    return str(quelle) if quelle is not None else item.text()


if getattr(sys, "frozen", False):
    PROJECT_ROOT = os.path.dirname(os.path.abspath(sys.executable))
else:
    PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))


def _resource_roots():
    """Liefert mögliche Wurzeln für gebündelte und portable Ressourcen."""
    roots = [PROJECT_ROOT]
    if getattr(sys, "frozen", False):
        roots.extend([os.path.dirname(PROJECT_ROOT), os.getcwd()])
    if sys.platform.startswith("win"):
        program_data = os.environ.get("ProgramData")
        if program_data:
            roots.append(os.path.join(program_data, "tetra-decode"))

    unique_roots = []
    seen = set()
    for root in roots:
        if not root:
            continue
        normalized = os.path.normcase(os.path.abspath(root))
        if normalized in seen:
            continue
        seen.add(normalized)
        unique_roots.append(root)
    return unique_roots


TOOL_BASENAMES = {
    "receiver1",
    "tetra-rx",
    "rtl_power",
    "rtl_fm",
    "rtl_sdr",
    "rtl_test",
    "demod_float",
    "float_to_bits",
}


def _tool_filenames():
    if sys.platform.startswith("win"):
        suffixes = (".exe", ".cmd", ".bat")
        return {name + suffix for name in TOOL_BASENAMES for suffix in suffixes}
    return set(TOOL_BASENAMES)


def _prepend_tool_paths():
    """Macht lokale und Setup-Toolverzeichnisse fuer subprocess/shutil.which sichtbar."""
    roots = []
    for root in _resource_roots():
        roots.extend([
            os.path.join(root, "tools"),
            os.path.join(root, "bin"),
            os.path.join(root, "installer_payload"),
            root,
        ])

    def _tool_dir_priority(path: str) -> int:
        lowered = path.lower()
        if "x64" in lowered or "64" in lowered:
            return 0
        if "x86" in lowered or "32" in lowered:
            return 2
        return 1

    tool_files = _tool_filenames()
    current_paths = [path for path in os.environ.get("PATH", "").split(os.pathsep) if path]
    discovered = []
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        root_discovered = []
        for directory, _dirnames, filenames in os.walk(root):
            available = {name.lower() for name in filenames}
            if not tool_files.intersection(available):
                continue
            normalized = os.path.normcase(os.path.abspath(directory))
            if normalized in discovered or normalized in root_discovered:
                continue
            root_discovered.append(normalized)
        discovered.extend(sorted(root_discovered, key=_tool_dir_priority))

    if discovered:
        promoted = set(discovered)
        remaining = [
            path for path in current_paths
            if os.path.normcase(os.path.abspath(path)) not in promoted
        ]
        os.environ["PATH"] = os.pathsep.join(discovered + remaining)


_prepend_tool_paths()


def _official_demod_script():
    for root in _resource_roots():
        script = os.path.join(
            root,
            "third_party",
            "osmo-tetra",
            "src",
            "demod",
            "simdemod3.py",
        )
        if os.path.exists(script):
            return script
    return None


_GNURADIO_PYTHON_CACHE = None

_LIVE_IQ_BLOCK = 65536  # 16,384 ms bei 2 MS/s und zwei Bytes je IQ-Paar
_RTL_U8_TO_COMPLEX64_SCRIPT = r"""
import sys
import os
import numpy as np

mode = os.environ.get("TETRA_IQ_MODE", "normal").strip().lower()
blockgröße = int(os.environ.get("TETRA_IQ_BLOCK", "262144"))

while True:
    chunk = sys.stdin.buffer.read(blockgröße)
    if not chunk:
        break
    if len(chunk) % 2:
        chunk = chunk[:-1]
    if not chunk:
        continue
    iq = np.frombuffer(chunk, dtype=np.uint8).astype(np.float32)
    iq = (iq - 127.5) / 128.0
    i_samples = iq[0::2]
    q_samples = iq[1::2]
    if mode == "conjugate":
        complex_iq = i_samples - 1j * q_samples
    elif mode == "swap":
        complex_iq = q_samples + 1j * i_samples
    elif mode == "swap_conjugate":
        complex_iq = q_samples - 1j * i_samples
    else:
        complex_iq = i_samples + 1j * q_samples
    sys.stdout.buffer.write(complex_iq.astype(np.complex64).tobytes())
    sys.stdout.buffer.flush()
"""

_TETRA_CHANNELIZER_SCRIPT = r"""
import os
import sys
import numpy as np
from gnuradio import gr, blocks, filter
from gnuradio.filter import firdes

sample_rate = float(os.environ.get("TETRA_SAMPLE_RATE", "2000000"))
first_decim = int(os.environ.get("TETRA_FIRST_DECIM", "32"))
out_rate = float(os.environ.get("TETRA_OUT_RATE", "36000"))
low_pass = float(os.environ.get("TETRA_LOW_PASS", "12500"))
transition = float(os.environ.get("TETRA_TRANSITION", "2500"))
xlate_hz = float(os.environ.get("TETRA_XLATE_HZ", "0"))


class Kanalpegel(gr.sync_block):
    def __init__(self):
        gr.sync_block.__init__(self, name="Kanalpegel", in_sig=[np.complex64], out_sig=None)
        self.anzahl = 0
        self.summe = 0.0
        self.fenster = np.hanning(256)
        self.rest = np.empty(0, dtype=np.complex64)

    def work(self, eingang, ausgang):
        werte = eingang[0]
        if os.environ.get("TETRA_SPEKTRUM") == "1":
            self.rest = np.concatenate((self.rest, werte[-256:]))[-256:]
        self.summe += float(np.vdot(werte, werte).real)
        self.anzahl += len(werte)
        if self.anzahl >= out_rate / 5:
            pegel = 10 * np.log10(max(self.summe / self.anzahl, 1e-12))
            print(f"PEGEL {pegel:.2f}", file=sys.stderr, flush=True)
            if len(self.rest) == 256:
                fft = np.fft.fftshift(np.fft.fft(self.rest * self.fenster))
                db = 20 * np.log10(np.maximum(abs(fft) / self.fenster.sum(), 1e-7))
                print("FFT", int(out_rate), *np.rint(db).astype(int).tolist(), file=sys.stderr, flush=True)
            self.anzahl = 0
            self.summe = 0.0
        return len(werte)


class tetra_channelizer(gr.top_block):
    def __init__(self):
        gr.top_block.__init__(self, "tetra-channelizer", catch_exceptions=True)
        source = blocks.file_descriptor_source(gr.sizeof_gr_complex, 0, False)
        taps = firdes.low_pass(1.0, sample_rate, low_pass, transition)
        xlate = filter.freq_xlating_fir_filter_ccc(
            first_decim,
            taps,
            xlate_hz,
            sample_rate,
        )
        if_rate = sample_rate / first_decim
        resampler = filter.mmse_resampler_cc(0, float(if_rate / out_rate))
        sink = blocks.file_descriptor_sink(gr.sizeof_gr_complex, 1)
        self.connect(source, xlate, resampler, sink)
        if os.environ.get("TETRA_PEGEL") == "1":
            self.messung = Kanalpegel()
            self.connect(resampler, self.messung)


tb = tetra_channelizer()
tb.start()
tb.wait()
"""


def _hidden_subprocess_kwargs():
    """Verhindert sichtbare Konsolenfenster bei Hilfsprogrammen unter Windows."""
    if not sys.platform.startswith("win"):
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0
    return {
        "startupinfo": startupinfo,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }


def _gnuradio_python_candidates():
    candidates = [] if getattr(sys, "frozen", False) else [sys.executable]
    for name in ("python3", "python"):
        executable = shutil.which(name)
        if executable:
            candidates.append(executable)

    if sys.platform.startswith("win"):
        env_roots = [
            os.environ.get("RADIOCONDA_ROOT"),
            os.environ.get("CONDA_PREFIX"),
        ]
        static_roots = [
            os.path.join(os.environ.get("USERPROFILE", ""), "radioconda"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "radioconda"),
            os.path.join(os.environ.get("ProgramFiles", ""), "radioconda"),
            os.path.join(os.environ.get("ProgramFiles(x86)", ""), "radioconda"),
            os.path.join(os.environ.get("ProgramData", ""), "radioconda"),
        ]
        candidates.extend(
            os.path.join(root, "python.exe")
            for root in env_roots + static_roots
            if root
        )
        for root in (
            os.environ.get("ProgramFiles"),
            os.environ.get("ProgramFiles(x86)"),
            os.environ.get("ProgramData"),
        ):
            if not root:
                continue
            candidates.extend(glob.glob(os.path.join(root, "GNU Radio*", "bin", "python.exe")))
            candidates.extend(glob.glob(os.path.join(root, "GNURadio*", "bin", "python.exe")))

    unique = []
    seen = set()
    for candidate in candidates:
        if not candidate or not os.path.exists(candidate):
            continue
        normalized = os.path.normcase(os.path.abspath(candidate))
        if normalized in seen:
            continue
        seen.add(normalized)
        unique.append(os.path.abspath(candidate))
    return unique


def _gnuradio_env_for(executable: str):
    env = os.environ.copy()
    if not sys.platform.startswith("win"):
        return env
    root = os.path.dirname(os.path.abspath(executable))
    path_dirs = [
        root,
        os.path.join(root, "Library", "bin"),
        os.path.join(root, "Scripts"),
        os.path.join(root, "bin"),
    ]
    if os.path.basename(root).lower() == "bin":
        parent = os.path.dirname(root)
        path_dirs.extend([
            parent,
            os.path.join(parent, "Library", "bin"),
            os.path.join(parent, "Scripts"),
        ])
    existing = [path for path in env.get("PATH", "").split(os.pathsep) if path]
    promoted = []
    for path in path_dirs:
        if path and os.path.isdir(path) and path not in promoted:
            promoted.append(path)
    env["PATH"] = os.pathsep.join(promoted + existing)
    return env


def _promote_gnuradio_runtime(executable: str):
    env = _gnuradio_env_for(executable)
    os.environ["PATH"] = env.get("PATH", os.environ.get("PATH", ""))


def _find_gnuradio_python():
    global _GNURADIO_PYTHON_CACHE
    if _GNURADIO_PYTHON_CACHE is not None:
        return _GNURADIO_PYTHON_CACHE or None

    for executable in _gnuradio_python_candidates():
        try:
            result = subprocess.run(
                [executable, "-c", "import gnuradio"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
                env=_gnuradio_env_for(executable),
                **_hidden_subprocess_kwargs(),
            )
        except Exception:
            continue
        if result.returncode == 0:
            _promote_gnuradio_runtime(executable)
            _GNURADIO_PYTHON_CACHE = executable
            return executable

    _GNURADIO_PYTHON_CACHE = ""
    return None


def _official_osmo_decoder_available():
    return bool(
        shutil.which("rtl_sdr")
        and shutil.which("tetra-rx")
        and _official_demod_script()
        and _find_gnuradio_python()
    )


def _native_osmo_tools_available():
    return bool(shutil.which("tetra-rx") and shutil.which("float_to_bits"))


def _legacy_osmo_decoder_available():
    return bool(
        shutil.which("receiver1")
        and shutil.which("tetra-rx")
        and any(shutil.which(cmd) for cmd in ("demod_float", "float_to_bits"))
    )


_TETRA_RX_AUDIO_CACHE = None


def _tetra_rx_supports_audio():
    global _TETRA_RX_AUDIO_CACHE
    if _TETRA_RX_AUDIO_CACHE is not None:
        return _TETRA_RX_AUDIO_CACHE
    executable = shutil.which("tetra-rx")
    if not executable:
        _TETRA_RX_AUDIO_CACHE = False
        return False
    try:
        result = subprocess.run(
            [executable, "-h"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
            check=False,
            **_hidden_subprocess_kwargs(),
        )
    except Exception:
        _TETRA_RX_AUDIO_CACHE = False
        return False
    output = result.stdout or ""
    _TETRA_RX_AUDIO_CACHE = bool(re.search(r"(^|\s)-a(\s|,|$)", output))
    return _TETRA_RX_AUDIO_CACHE


def _legacy_audio_decoder_available():
    return _legacy_osmo_decoder_available() and _tetra_rx_supports_audio()


TETRA_DEFAULT_RANGES = [
    ("380-385 MHz (BOS Unterband)", 380e6, 385e6),
    ("390-395 MHz (BOS Oberband/Basis)", 390e6, 395e6),
    ("406,1-410 MHz (BOS DMO)", 406.1e6, 410e6),
    ("410-420 MHz (Bündelfunk Unterband)", 410e6, 420e6),
    ("420-430 MHz (Bündelfunk Oberband/Basis)", 420e6, 430e6),
    ("430-440 MHz (Amateurfunk 70 cm)", 430e6, 440e6),
    ("440-443 MHz (Bündelfunk Unterband)", 440e6, 443e6),
    ("445-448 MHz (Bündelfunk Oberband/Basis)", 445e6, 448e6),
]
TETRA_ALL_RANGES_LABEL = "Alle Bereiche"
TETRA_SCAN_BIN_HZ = 12_500
TETRA_CHANNEL_RASTER_HZ = 12_500


class RtlSdrStreamError(RuntimeError):
    """Signalisiert, dass RTL-SDR zwar startet, aber keine IQ-Daten liefert."""


def _terminate_process_list(procs):
    for proc in procs:
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
    for proc in procs:
        if not proc:
            continue
        try:
            proc.wait(timeout=1)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _kurzer_prozessfehler(stderr_data) -> str:
    if not stderr_data:
        return ""
    if isinstance(stderr_data, bytes):
        text = stderr_data.decode("utf-8", errors="replace")
    else:
        text = str(stderr_data)
    zeilen = [zeile.strip() for zeile in text.splitlines() if zeile.strip()]
    if not zeilen:
        return ""
    return " Details: " + " | ".join(zeilen[-5:])


def _tetra_line_indicates_encryption(line: str) -> bool:
    # Auch ein Netzdienst oder eine fremde Ressource kann die Sperre auslösen.
    werte = re.findall(r"\b(?:Encr=|Air encryption:\s*)(\d+)\b", line, re.I)
    if any(int(wert) for wert in werte):
        return True
    line = re.sub(r"\bNOT ENCRYPTED\b", "", line, flags=re.I)
    return bool(re.search(r"\b(?:ENCRYPTED|CIPHER)\b", line, re.IGNORECASE))


def _tetra_line_indicates_clear_audio(line: str) -> bool:
    if "CRC=0" in line or _tetra_line_indicates_encryption(line):
        return False
    encr = re.search(r"\bEncr=(\d+)\b", line, re.IGNORECASE)
    if encr:
        return int(encr.group(1)) == 0
    air = re.search(r"\bAir encryption:\s*(\d+)\b", line, re.IGNORECASE)
    if air:
        return int(air.group(1)) == 0
    return False


def _classify_tetra_lines(lines, bits_size=0):
    crc_ok = 0
    unit_ok = 0
    sysinfo = 0
    resource = 0
    encrypted = False
    clear_audio = False
    voice_service = False
    talkgroups = set()

    for line in lines:
        if re.search(r"CRC COMP:\s*0x[0-9A-Fa-f]+\s+OK\b", line):
            crc_ok += 1
        if re.search(r"\bTMV-UNITDATA\.ind\b.*\bCRC=1\b", line):
            unit_ok += 1
        if "BNCH SYSINFO" in line or "SYSINFO PDU" in line:
            sysinfo += 1
        if "RESOURCE" in line:
            resource += 1
        if _tetra_line_indicates_encryption(line):
            encrypted = True
        if _tetra_line_indicates_clear_audio(line):
            clear_audio = True
        if re.search(r"\bVoice service:\s*1\b", line, re.IGNORECASE):
            voice_service = True
        talkgroups.update(extract_talkgroup_ids(line))

    confirmed = bool(crc_ok or unit_ok or sysinfo)
    if confirmed:
        details = []
        if crc_ok:
            details.append(f"CRC OK: {crc_ok}")
        if unit_ok:
            details.append(f"MAC OK: {unit_ok}")
        if sysinfo:
            details.append(f"SYSINFO: {sysinfo}")
        if resource:
            details.append(f"RESOURCE: {resource}")
        if talkgroups:
            details.append("Sprechgruppen/Adressen: " + ", ".join(sorted(talkgroups)[:8]))
        if encrypted:
            audio_status = "verschlüsselt"
        elif clear_audio and (voice_service or resource):
            if TetraAudioBackend.available() or _legacy_audio_decoder_available():
                audio_status = "unverschlüsselt"
            else:
                audio_status = "unverschlüsselt, Backend fehlt"
        elif clear_audio:
            audio_status = "unverschlüsselt"
        elif voice_service:
            audio_status = "Audio möglich"
        else:
            audio_status = "keine Audioframes"
        return {
            "confirmed": True,
            "status": "bestätigt",
            "details": "; ".join(details) or "gültige TETRA-Bursts",
            "audio": audio_status,
            "talkgroups": sorted(talkgroups),
        }

    if lines:
        return {
            "confirmed": False,
            "status": "unklar",
            "details": "Dekoder-Ausgabe ohne gültige CRC",
            "audio": "-",
            "talkgroups": sorted(talkgroups),
        }

    if bits_size and bits_size < 4096:
        details = f"zu wenige Demodulationsbits ({bits_size} Byte)"
    else:
        details = "keine gültigen TETRA-Bursts"
    return {
        "confirmed": False,
        "status": "kein TETRA",
        "details": details,
        "audio": "-",
        "talkgroups": [],
    }


def _decoder_line_type(line: str):
    if line.startswith("Audiohinweis:"):
        return "Audio"
    if re.search(r"CRC COMP:\s*0x[0-9A-Fa-f]+\s+OK\b", line):
        return "CRC OK"
    if "CRC COMP:" in line:
        return "CRC"
    if "BNCH SYSINFO" in line or "SYSINFO PDU" in line:
        return "Netzinfo"
    if "ACCESS-ASSIGN" in line:
        return "Zugriff"
    if "RESOURCE" in line:
        return "Ressource"
    if re.search(r"\bTMV-UNITDATA\.ind\b", line):
        return "MAC"
    if "D-SDS" in line or "U-SDS" in line or re.search(r"\bSDS\b", line):
        return "SDS"
    if re.search(r"\bMM\b|LOCATION|AUTHENTICATION|ATTACH|DETACH", line, re.I):
        return "Mobilität"
    if re.search(r"\bCM\b|CALL|CONNECT|DISCONNECT", line, re.I):
        return "Rufsteuerung"
    if re.search(r"\b(?:ENCRYPTED|Encr=[1-9]|CIPHER)\b", line, re.I):
        return "Verschlüsselung"
    if "Keine gültigen TETRA-Bursts" in line or "Zu wenige Demodulationsbits" in line:
        return "Status"
    return "Rohdaten"


class Empfangsqualität:
    """Nur echte CRC16-Prüfungen zählen, keine abgeleiteten MAC-Meldungen."""

    muster = re.compile(r"\bCRC COMP:\s*0x[0-9a-fA-F]{4}\s+(OK|WRONG)\b")

    def __init__(self):
        self.symbole = deque(maxlen=256)
        self.blöcke = deque(maxlen=4096)
        self.sperre = threading.Lock()

    def symbolwerte(self, zeile):
        treffer = re.fullmatch(rb"QUALITAET (-?\d+\.\d+) (\d+\.\d+)", zeile.strip())
        if treffer:
            snr, evm = map(float, treffer.groups())
            if math.isfinite(snr) and math.isfinite(evm):
                with self.sperre:
                    self.symbole.append((time.monotonic(), snr, evm))

    def signalanzeige(self):
        werte = self.signal()
        return "Signalqualität · " + (werte or "keine aktuellen Messwerte")

    def signal(self, verlauf=False):
        with self.sperre:
            jetzt = time.monotonic()
            if not self.symbole or jetzt - self.symbole[-1][0] > 1.5:
                return ""
            werte = [(s, e) for t, s, e in self.symbole if jetzt - t < (30 if verlauf else 1)]
        if not werte:
            return ""
        snr, evm = zip(*werte)
        if verlauf:
            return (f"SNR min / max · {min(snr):.1f} / {max(snr):.1f} dB · "
                    f"EVM min / max · {min(evm):.1f} / {max(evm):.1f} % · ≤ 30 s").replace(".", ",")
        return f"SNR ≈ {np.median(snr):.1f} dB · EVM {np.median(evm):.1f} %".replace(".", ",")

    def erfassen(self, zeile):
        if "CRC COMP:" not in zeile:
            return
        treffer = self.muster.search(zeile)
        if treffer:
            with self.sperre:
                self.blöcke.append((time.monotonic(), treffer[1] == "OK"))

    def anzeige(self):
        with self.sperre:
            grenze = time.monotonic() - 5
            while self.blöcke and self.blöcke[0][0] <= grenze:
                self.blöcke.popleft()
            anzahl = len(self.blöcke)
            gültig = sum(ok for _, ok in self.blöcke)
        # CRC-Prüfungen erscheinen ausschließlich im Diagnosebericht.
        if not anzahl:
            return "Empfangsqualität · keine CRC-Prüfungen in 5 s"
        quote = f"{100 * gültig / anzahl:.1f}".replace(".", ",")
        return f"Empfangsqualität · {quote} % · CRC OK {gültig}/{anzahl} · 5 s"


def _decoder_line_for_ui(line: str) -> bool:
    text = line.strip()
    if "MCC" in text and "MNC" in text:
        return True
    if not text:
        return False
    if text.startswith("Audioausgabe:"):
        return True
    if text.startswith("Audiohinweis:"):
        return True
    if text.startswith(("Keine ", "Zu wenige ", "Windows-TETRA-", "Nutze ")):
        return True
    if "BNCH SYSINFO" in text or "SYSINFO PDU" in text:
        return True
    if re.search(
        r"^(?:Advanced link|Air encryption|Voice service|SNDCP data|Circuit data):",
        text,
    ):
        return True
    if "ACCESS-ASSIGN PDU" in text and "Traffic" in text:
        return True
    if "RESOURCE" in text and "Addr=Null" not in text:
        return True
    if re.search(
        r"\b(?:D-|U-|SDS|LOCATION|AUTHENTICATION|ATTACH|DETACH|CALL|CONNECT|DISCONNECT)\b",
        text,
        re.I,
    ):
        return True
    if extract_talkgroup_ids(text):
        return True
    return False


def geprüfte_decoderzeilen(zeilen):
    """Ältere Decoder geben Prüfsumme, SB1 und Netzkennung getrennt aus."""
    crc = sb1 = False
    for zeile in zeilen:
        text = zeile.strip()
        bestätigt = sb1
        sb1 = crc and bool(re.fullmatch(r"SB1\s+\S+\s+type1: [01]{60}", text))
        crc = text == "CRC COMP: 0x1d0f OK"
        if text.startswith("TMB-SAP SYNC"):
            if bestätigt and "CRC=" not in text:
                zeile = zeile.replace("TMB-SAP SYNC", "TMB-SAP SYNC CRC=1", 1)
            if not netzkennung(zeile):
                continue
        yield zeile


def _wichtige_decoder_zeilen(lines, limit: int = 120):
    wichtige = []
    for line in lines:
        if _decoder_line_for_ui(line):
            wichtige.append(line)
            if len(wichtige) >= limit:
                break
    return wichtige


def _audio_hinweis_aus_tetra_zeilen(lines, bits_size=0):
    info = _classify_tetra_lines(lines, bits_size)
    audio = str(info.get("audio", ""))
    if audio in ("unverschlüsselt, Backend fehlt", "unverschlüsselt", "Audio möglich"):
        if TetraAudioBackend.available() or _legacy_audio_decoder_available():
            return (
                "Audiohinweis: unverschlüsselte TETRA-Sprache ist signalisiert; "
                "das Audio-Backend kann PCM ausgeben."
            )
        return (
            "Audiohinweis: unverschlüsselte TETRA-Sprache ist signalisiert, "
            "aber die aktuelle Windows-Pipeline liefert kein PCM-Audio."
        )
    if audio == "verschlüsselt":
        return "Audiohinweis: Verschlüsselungshinweis, Audioausgabe bleibt vorsorglich aus."
    return ""


def _extract_sysinfo(line: str):
    match = re.search(
        r"BNCH SYSINFO\s+\(DL\s+(\d+)\s+Hz,\s+UL\s+(\d+)\s+Hz\),"
        r"\s+service_details\s+0x([0-9A-Fa-f]+)\s+(.*)",
        line,
    )
    if not match:
        return None
    rest = match.group(4).strip()
    info = {
        "dl_hz": int(match.group(1)),
        "ul_hz": int(match.group(2)),
        "service_details": "0x" + match.group(3).lower(),
    }
    cck = re.search(r"CCK ID\s+(\d+)", rest)
    hyperframe = re.search(r"Hyperframe\s+(\d+)", rest)
    if cck:
        info["cck_id"] = cck.group(1)
    if hyperframe:
        info["hyperframe"] = hyperframe.group(1)
    return info


LOG_DIR = os.path.expanduser("~")
CONFIG_FILE = os.path.expanduser("~/.tetra_gui_config.json")
CRASH_LOG_FILE = os.path.join(LOG_DIR, "tetra_crash.log")
logger = logging.getLogger("tetra")
handler = TimedRotatingFileHandler(
    os.path.join(LOG_DIR, "tetra.log"), when="midnight", backupCount=7, encoding="utf-8"
)
handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
logger.setLevel(logging.INFO)
logger.addHandler(handler)
_CRASH_LOG_HANDLE = None


def _install_crash_logging():
    """Schreibt Python- und native Fehlerspuren in eine kompakte Crash-Datei."""
    global _CRASH_LOG_HANDLE
    if _CRASH_LOG_HANDLE is not None:
        return

    try:
        _CRASH_LOG_HANDLE = open(CRASH_LOG_FILE, "a", encoding="utf-8", buffering=1)
        _CRASH_LOG_HANDLE.write(
            f"\n--- Start {datetime.now().isoformat(timespec='seconds')} ---\n"
        )
        faulthandler.enable(file=_CRASH_LOG_HANDLE, all_threads=True)
    except Exception:
        _CRASH_LOG_HANDLE = None
        return

    original_excepthook = sys.excepthook

    def logge_ausnahme(exc_type, exc_value, exc_traceback):
        logger.exception(
            "Unbehandelte Ausnahme",
            exc_info=(exc_type, exc_value, exc_traceback),
        )
        try:
            _CRASH_LOG_HANDLE.write(
                f"\nUnbehandelte Ausnahme {datetime.now().isoformat(timespec='seconds')}\n"
            )
            traceback.print_exception(
                exc_type,
                exc_value,
                exc_traceback,
                file=_CRASH_LOG_HANDLE,
            )
        except Exception:
            pass
        original_excepthook(exc_type, exc_value, exc_traceback)

    sys.excepthook = logge_ausnahme

    if hasattr(threading, "excepthook"):
        original_threading_excepthook = threading.excepthook

        def logge_thread_ausnahme(args):
            logge_ausnahme(args.exc_type, args.exc_value, args.exc_traceback)
            original_threading_excepthook(args)

        threading.excepthook = logge_thread_ausnahme

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION"), encoding="ascii") as versionsdatei:
    PROGRAMMVERSION = versionsdatei.read().strip()

ERSTELLUNGSJAHR = 2026
APP_NAME = "TETRA Decode Alpha"
APP_WINDOW_TITLE = "TETRA Decode Alpha - SDR-Scanner"
APP_SUBTITLE = "RTL-SDR TETRA-Suche, Sprechgruppen und Live-Audio"


def _copyright_text():
    aktuelles_jahr = datetime.now().year
    jahre = (
        str(ERSTELLUNGSJAHR)
        if aktuelles_jahr <= ERSTELLUNGSJAHR
        else f"{ERSTELLUNGSJAHR} - {aktuelles_jahr}"
    )
    return f"© {jahre} Erik Schauer, do1ffe@darc.de"


def _create_app_logo_pixmap(size: int = 48):
    """Funkmast und Spektrum auch für kleine Windows-Symbole zeichnen."""
    bild = QtGui.QPixmap(size, size)
    bild.fill(QtCore.Qt.transparent)
    stift = QtGui.QPainter(bild)
    stift.setRenderHint(QtGui.QPainter.Antialiasing)
    stift.scale(size / 100, size / 100)
    farbe = QtGui.QColor
    punkt = QtCore.QPointF
    grund = QtGui.QLinearGradient(15, 0, 80, 100)
    grund.setColorAt(0, farbe("#13509a"))
    grund.setColorAt(1, farbe("#061735"))
    stift.setPen(QtCore.Qt.NoPen)
    stift.setBrush(grund)
    stift.drawRoundedRect(QtCore.QRectF(0, 0, 100, 100), 22, 22)
    stift.setBrush(QtCore.Qt.NoBrush)
    klein = size < 24

    def linie(ton, breite):
        stift.setPen(QtGui.QPen(farbe(ton), breite, QtCore.Qt.SolidLine,
                               QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))

    def zug(*punkte):
        stift.drawPolyline(QtGui.QPolygonF([punkt(x, y) for x, y in punkte]))

    linie("#50f9e3", 8 if klein else 5.5)
    for radius in ((28,) if klein else (18, 30)):
        kreis = QtCore.QRectF(50 - radius, 34 - radius, 2 * radius, 2 * radius)
        for winkel in (-44, 136):
            stift.drawArc(kreis, winkel * 16, 88 * 16)

    linie("#ffffff", 8 if klein else 6)
    zug((35, 83), (50, 36), (65, 83))
    if not klein:
        linie("#ffffff", 4)
        zug((41, 66), (63, 81))
        zug((59, 66), (37, 81))
    stift.setPen(QtCore.Qt.NoPen)
    stift.setBrush(farbe("#ffffff"))
    stift.drawEllipse(punkt(50, 34), 8 if klein else 7, 8 if klein else 7)

    linie("#50f9e3", 7 if klein else 5)
    if klein:
        zug((9, 81), (20, 64), (28, 83), (72, 83), (80, 64), (91, 81))
    else:
        zug((8, 83), (14, 83), (19, 71), (23, 80), (29, 61), (34, 83),
            (66, 83), (71, 61), (77, 80), (81, 71), (86, 83), (92, 83))
    stift.end()
    return bild


def _create_app_icon():
    icon = QtGui.QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256):
        icon.addPixmap(_create_app_logo_pixmap(size))
    return icon


def list_sdr_devices():
    """Gibt eine Liste erkannter RTL-SDR-Geräte zurück."""
    devices = []
    try:
        out = subprocess.check_output(
            ["rtl_test", "-t"],
            text=True,
            stderr=subprocess.STDOUT,
            timeout=5,
            **_hidden_subprocess_kwargs(),
        )
        for line in out.splitlines():
            match = re.match(r"^\s*(\d+):\s*(.+)$", line)
            if match:
                index = int(match.group(1))
                name = match.group(2).strip()
                devices.append((name, index))
    except Exception:
        pass
    if not devices:
        try:
            out = subprocess.check_output(
                ["lsusb"],
                text=True,
                timeout=5,
                **_hidden_subprocess_kwargs(),
            )
            for line in out.splitlines():
                if "RTL" in line or "Realtek" in line:
                    label = line.strip()
                    match = re.match(r"^Bus\s+\d+\s+Device\s+\d+:\s*(.+)$", label)
                    if match:
                        label = match.group(1).strip()
                    devices.append((label, None))
        except Exception:
            pass
    return devices or [("RTL-SDR", 0)]


def extract_talkgroup_ids(line: str, *, nur_gruppen=False):
    muster = re.compile(
        r"\b(?:TGID|TG|GSSI|talkgroup|group)\s*[:=]?\s*(0x[0-9A-Fa-f]+|\d+)\b",
        re.IGNORECASE,
    )
    ids = []
    for match in muster.finditer(line):
        raw = match.group(1)
        try:
            value = int(raw, 0)
            ids.append(str(value))
        except ValueError:
            ids.append(raw)
    if nur_gruppen:
        return list(dict.fromkeys(ids))
    addr_muster = re.compile(
        r"\bAddr=(?:SSI|SMI|USSI|SSI\s+\+\s+Event\s+Label|"
        r"SMI\s+\+\s+Event\s+Label|SSI\s+\+\s+Usage\s+Marker)\("
        r"(0x[0-9A-Fa-f]+|\d+)",
        re.IGNORECASE,
    )
    for match in addr_muster.finditer(line):
        raw = match.group(1)
        try:
            value = int(raw, 0)
            text = str(value)
        except ValueError:
            text = raw
        if text not in ids:
            ids.append(text)
    return list(dict.fromkeys(ids))


_ladefehler = set()


def load_config():
    _ladefehler.discard(CONFIG_FILE)
    try:
        return einstellungen.laden(CONFIG_FILE)
    except FileNotFoundError:
        if not os.path.exists(CONFIG_FILE):
            return {}
    except Exception as fehler:
        logger.error("Profil nicht lesbar (%s)", type(fehler).__name__)
    _ladefehler.add(CONFIG_FILE)
    return {}


def save_config(cfg: dict):
    if CONFIG_FILE in _ladefehler:
        logger.error("Nicht lesbares Profil bleibt unverändert.")
        return False
    try:
        einstellungen.speichern(CONFIG_FILE, cfg)
        return True
    except Exception as fehler:
        logger.error("Profil konnte nicht gespeichert werden (%s)", type(fehler).__name__)
        return False


_MAX_GAIN_CACHE = None


def _normalize_gain_setting(value):
    if value is None:
        return "max"
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().lower()
    if text in ("max", "maximum"):
        return "max"
    try:
        return float(text)
    except ValueError:
        return "max"


def _parse_gain_argument(parser: argparse.ArgumentParser, value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        parser.error(anzeigetext("Der Gain-Wert darf nicht leer sein."))
    lowered = text.lower()
    if lowered in ("max", "maximum"):
        return "max"
    try:
        return float(text)
    except ValueError:
        parser.error(anzeigetext("Der Gain-Wert muss eine Zahl in dB oder 'max' sein."))


def _parse_gain_values_from_rtl_test(output: str):
    # Weder die Anzahl der Stufen noch die Abtastrate sind Verstärkungswerte.
    treffer = re.search(r"gain values[^:\n]*:\s*([-+.\d\s]+)", output, re.I)
    if not treffer:
        return []
    return sorted({float(wert) for wert in re.findall(r"-?\d+(?:\.\d+)?", treffer[1])})


def _ermittle_max_gain():
    global _MAX_GAIN_CACHE
    if _MAX_GAIN_CACHE is not None:
        return _MAX_GAIN_CACHE
    fallback_gain = 49.6
    try:
        out = subprocess.check_output(
            ["rtl_test", "-t"],
            text=True,
            stderr=subprocess.STDOUT,
            timeout=5,
            **_hidden_subprocess_kwargs(),
        )
    except Exception:
        _MAX_GAIN_CACHE = fallback_gain
        return _MAX_GAIN_CACHE
    parsed_gains = _parse_gain_values_from_rtl_test(out)
    _MAX_GAIN_CACHE = max(parsed_gains) if parsed_gains else fallback_gain
    return _MAX_GAIN_CACHE


def _resolve_gain_value(setting):
    normalized = _normalize_gain_setting(setting)
    if normalized == "max":
        return _ermittle_max_gain()
    return float(normalized)


def _available_gain_values(index=0):
    try:
        out = subprocess.check_output(
            ["rtl_test", "-d", str(index), "-t"],
            text=True,
            stderr=subprocess.STDOUT,
            timeout=5,
            **_hidden_subprocess_kwargs(),
        )
    except Exception:
        return []
    return _parse_gain_values_from_rtl_test(out)


def _capture_rtl_sdr_iq(
    frequency_hz: float,
    sample_rate: int,
    seconds: float,
    ppm: int,
    gain,
    device_id=None,
    stop_event: threading.Event | None = None,
    proc_callback=None,
):
    samples = max(16_384, int(sample_rate * seconds))
    cmd = [
        "rtl_sdr",
        "-p", str(int(ppm)),
        "-g", str(_resolve_gain_value(gain)),
        "-f", str(int(frequency_hz)),
        "-s", str(int(sample_rate)),
        "-n", str(samples),
    ]
    if device_id is not None:
        cmd.extend(["-d", str(device_id)])
    cmd.append("-")
    proc = None
    timeout_seconds = max(3.0, float(seconds) + 3.0)
    deadline = time.time() + timeout_seconds
    raw = b""
    stderr_data = b""
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **_hidden_subprocess_kwargs(),
        )
        if proc_callback:
            proc_callback(proc)

        while True:
            if stop_event is not None and not stop_event.is_set():
                _terminate_process_list([proc])
                raise RuntimeError("rtl_sdr-Aufnahme abgebrochen.")
            remaining = max(0.05, min(0.25, deadline - time.time()))
            try:
                raw, stderr_data = proc.communicate(timeout=remaining)
                break
            except subprocess.TimeoutExpired as exc:
                if time.time() >= deadline:
                    _terminate_process_list([proc])
                    try:
                        raw, stderr_data = proc.communicate(timeout=1)
                    except Exception:
                        raw = exc.output or b""
                        stderr_data = exc.stderr or b""
                    raise RtlSdrStreamError(
                        "rtl_sdr liefert keine IQ-Daten "
                        f"(Timeout nach {timeout_seconds:.1f} Sekunden)."
                        + _kurzer_prozessfehler(stderr_data)
                    )
    except RtlSdrStreamError:
        raise
    except Exception as exc:
        if proc and proc.poll() is None:
            _terminate_process_list([proc])
        raise RuntimeError(f"rtl_sdr-Aufnahme fehlgeschlagen: {exc}") from exc
    if len(raw) < 4096:
        raise RtlSdrStreamError(
            f"rtl_sdr lieferte zu wenige IQ-Daten ({len(raw)} Byte)."
            + _kurzer_prozessfehler(stderr_data)
        )
    return raw


def _estimate_reference_peak(
    reference_hz: float,
    ppm: int,
    gain,
    device_id=None,
    sample_rate: int = 1_024_000,
    seconds: float = 1.0,
    tune_offset_hz: float = 50_000.0,
    search_span_hz: float = 100_000.0,
    stop_event: threading.Event | None = None,
    proc_callback=None,
):
    tune_hz = reference_hz - tune_offset_hz
    raw = _capture_rtl_sdr_iq(
        tune_hz,
        sample_rate,
        seconds,
        ppm,
        gain,
        device_id=device_id,
        stop_event=stop_event,
        proc_callback=proc_callback,
    )
    iq_u8 = np.frombuffer(raw, dtype=np.uint8)
    if iq_u8.size % 2:
        iq_u8 = iq_u8[:-1]
    clipped = float(np.mean((iq_u8 <= 1) | (iq_u8 >= 254)))
    iq = iq_u8.astype(np.float32)
    complex_iq = (iq[0::2] - 127.5) + 1j * (iq[1::2] - 127.5)
    if complex_iq.size < 16_384:
        raise RuntimeError("Zu wenige IQ-Samples für FFT-Auswertung.")

    fft_len = min(131_072, 1 << int(np.floor(np.log2(complex_iq.size))))
    fft_len = max(16_384, fft_len)
    chunk_count = max(1, min(24, complex_iq.size // fft_len))
    window = np.hanning(fft_len).astype(np.float32)
    power_linear = None
    for index in range(chunk_count):
        samples = complex_iq[index * fft_len:(index + 1) * fft_len]
        samples = samples - np.mean(samples)
        spectrum = np.fft.fftshift(np.fft.fft(samples * window))
        chunk_power = np.abs(spectrum) ** 2
        power_linear = chunk_power if power_linear is None else power_linear + chunk_power
    power_linear = power_linear / max(1, chunk_count)
    power_db = 10.0 * np.log10(power_linear + 1e-12)
    freqs = np.fft.fftshift(np.fft.fftfreq(fft_len, d=1.0 / sample_rate))

    span = max(5_000.0, float(search_span_hz))
    mask = np.abs(freqs - tune_offset_hz) <= span
    if not np.any(mask):
        mask = np.ones_like(freqs, dtype=bool)

    masked_power = power_db[mask]
    masked_freqs = freqs[mask]
    peak_index = int(np.argmax(masked_power))
    peak_db = float(masked_power[peak_index])
    noise_db = float(np.median(masked_power))
    if span >= 120_000.0:
        candidate_half_span = min(35_000.0, span / 3.0)
        channel_half_width = min(95_000.0, span * 0.55)
        offsets = np.linspace(8_000.0, channel_half_width, 80)
        candidates = np.linspace(
            tune_offset_hz - candidate_half_span,
            tune_offset_hz + candidate_half_span,
            701,
        )
        best_center = float(masked_freqs[peak_index])
        best_score = None
        for center in candidates:
            left = np.interp(center - offsets, freqs, power_db)
            right = np.interp(center + offsets, freqs, power_db)
            energy = np.mean(np.interp(center + np.linspace(-channel_half_width, channel_half_width, 100), freqs, power_db))
            asymmetry = float(np.mean(np.abs(left - right)))
            score = asymmetry - 0.02 * energy
            if best_score is None or score < best_score:
                best_score = score
                best_center = float(center)
        peak_offset_hz = best_center
    else:
        peak_offset_hz = float(masked_freqs[peak_index])
    snr_db = peak_db - noise_db
    residual_hz = peak_offset_hz - tune_offset_hz
    ppm_delta = -residual_hz / reference_hz * 1_000_000.0
    return {
        "reference_hz": float(reference_hz),
        "tune_hz": float(tune_hz),
        "expected_offset_hz": float(tune_offset_hz),
        "peak_offset_hz": peak_offset_hz,
        "residual_hz": float(residual_hz),
        "ppm_delta": float(ppm_delta),
        "peak_db": peak_db,
        "noise_db": noise_db,
        "snr_db": float(snr_db),
        "clipped": clipped,
        "samples": int(fft_len * chunk_count),
    }


def _qt_xcb_verfuegbar() -> bool:
    if not sys.platform.startswith("linux"):
        return True

    qt_platform = os.environ.get("QT_QPA_PLATFORM", "").strip()
    if qt_platform and qt_platform != "xcb":
        return True

    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return False

    fehlende_libs = [
        lib for lib in ("xcb", "xkbcommon-x11") if ctypes.util.find_library(lib) is None
    ]
    if fehlende_libs:
        return False

    plugin_pfade = []
    env_pfade = [pfad for pfad in os.environ.get("QT_PLUGIN_PATH", "").split(os.pathsep) if pfad]
    plugin_pfade.extend(env_pfade)
    plugin_pfade.append(QtCore.QLibraryInfo.location(QtCore.QLibraryInfo.PluginsPath))

    for basis in filter(None, plugin_pfade):
        plattform_dir = os.path.join(basis, "platforms")
        if not os.path.isdir(plattform_dir):
            continue
        try:
            for datei in os.listdir(plattform_dir):
                if datei.startswith("libqxcb.so"):
                    return True
        except OSError:
            continue
    return False


def _parse_frequenzbereich(parser: argparse.ArgumentParser, werte):
    if werte is None:
        return None
    start_mhz, end_mhz = werte
    if start_mhz <= 0 or end_mhz <= 0 or end_mhz <= start_mhz:
        parser.error(anzeigetext("Der Frequenzbereich muss zwei positive Werte in MHz (Start < Ende) enthalten."))
    return start_mhz, end_mhz


def _resolve_device(geraete, name, index):
    if index is not None:
        for label, device_id in geraete:
            if device_id == index:
                return label, index
    if name:
        for label, device_id in geraete:
            if label == name:
                return label, device_id
    if geraete:
        return geraete[0]
    return "RTL-SDR", None


def _starte_cli_modus(fehlermeldung: str) -> None:
    config = load_config()
    parser = argparse.ArgumentParser(
        prog="tetra-decode",
        description=anzeigetext("TETRA-Decoder im CLI-Modus"),
    )
    parser.add_argument(
        "--geraet-name", "--device-name",
        help=anzeigetext("Name des SDR-Geräts (wie in der Geräte-Liste angezeigt)."),
    )
    parser.add_argument(
        "--geraet-index", "--device-index",
        type=int,
        help=anzeigetext("Index des SDR-Geräts (z. B. 0)."),
    )
    parser.add_argument(
        "--ppm",
        type=int,
        help=anzeigetext("PPM-Korrektur für den SDR-Empfänger."),
    )
    parser.add_argument(
        "--gain",
        help=anzeigetext("Gain in dB oder 'max' für den höchsten verfügbaren Gain-Wert."),
    )
    parser.add_argument(
        "--frequenzbereich", "--frequency-range",
        nargs=2,
        type=float,
        metavar=("START_MHZ", "ENDE_MHZ"),
        help=anzeigetext("Frequenzbereich in MHz (z. B. 380 430)."),
    )
    parser.add_argument(
        "--filter-regex",
        help=anzeigetext("Regex-Filter f\u00fcr die Ausgabe im CLI-Modus."),
    )
    parser.add_argument(
        "--talkgroup",
        action="append",
        help=anzeigetext("Sprechgruppen-ID f\u00fcr die Anzeige (mehrfach nutzbar)."),
    )
    parser.add_argument(
        "--talkgroups-file",
        help=anzeigetext("Datei mit Sprechgruppen-IDs (eine pro Zeile oder kommagetrennt)."),
    )
    parser.add_argument(
        "--export-csv",
        metavar="PFAD",
        help=anzeigetext("CSV-Export der erkannten Zellen in die angegebene Datei."),
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help=anzeigetext("Gibt beim Beenden eine kurze Statistik aus."),
    )
    auto_group = parser.add_mutually_exclusive_group()
    auto_group.add_argument(
        "--auto-dekodierung", "--auto-decode",
        dest="auto_dekodierung",
        action="store_true",
        help=anzeigetext("Automatische Dekodierung nach der Frequenzauswahl aktivieren."),
    )
    auto_group.add_argument(
        "--kein-auto-dekodierung", "--no-auto-decode",
        dest="auto_dekodierung",
        action="store_false",
        help=anzeigetext("Automatische Dekodierung deaktivieren."),
    )
    audio_group = parser.add_mutually_exclusive_group()
    audio_group.add_argument(
        "--audio-wiedergabe", "--play-audio",
        dest="audio_wiedergabe",
        action="store_true",
        help=anzeigetext("Dekodiertes Audio wiedergeben."),
    )
    audio_group.add_argument(
        "--kein-audio-wiedergabe", "--no-play-audio",
        dest="audio_wiedergabe",
        action="store_false",
        help=anzeigetext("Audio-Wiedergabe deaktivieren."),
    )
    record_group = parser.add_mutually_exclusive_group()
    record_group.add_argument(
        "--audio-record",
        dest="audio_record",
        action="store_true",
        help=anzeigetext("Dekodiertes Audio als MP3 speichern (setzt Audio-Wiedergabe voraus)."),
    )
    record_group.add_argument(
        "--kein-audio-record", "--no-audio-record",
        dest="audio_record",
        action="store_false",
        help=anzeigetext("Audio-Aufnahme deaktivieren."),
    )
    parser.set_defaults(auto_dekodierung=None, audio_wiedergabe=None, audio_record=None)

    parser.add_argument("--language", "--sprache", choices=("de", "en"), help=anzeigetext("Sprache wählen (de oder en)."))
    args = parser.parse_args()
    print(anzeigetext(fehlermeldung), file=sys.stderr)
    print(anzeigetext("Starte das Programm im Kommandozeilenmodus."), file=sys.stderr)
    print(anzeigetext("\n=== TETRA-Decoder (CLI-Modus) ==="))
    print(anzeigetext("Hinweis: Für die grafische Oberfläche müssen X11/Qt-xcb verfügbar sein."))
    print(anzeigetext("\nGefundene SDR-Geräte:"))
    geraete = list_sdr_devices()
    for name, index in geraete:
        if index is None:
            print(anzeigetext(f"- {name}"))
        else:
            print(anzeigetext(f"- {name} (Index {index})"))
    print(anzeigetext("\nBeende den CLI-Modus mit Strg+C."))

    override_config = False

    ppm = config.get("ppm", 0)
    if args.ppm is not None:
        ppm = args.ppm
        config["ppm"] = ppm
        override_config = True

    gain_setting = _normalize_gain_setting(config.get("gain", "max"))
    if args.gain is not None:
        gain_setting = _parse_gain_argument(parser, args.gain)
        config["gain"] = gain_setting
        override_config = True

    frequenzbereich = _parse_frequenzbereich(parser, args.frequenzbereich)
    if frequenzbereich is None:
        start_mhz = config.get("cli_freq_start_mhz")
        end_mhz = config.get("cli_freq_end_mhz")
        if start_mhz is not None and end_mhz is not None:
            frequenzbereich = (float(start_mhz), float(end_mhz))
        else:
            frequenzbereich = (380.0, 430.0)
    else:
        config["cli_freq_start_mhz"] = frequenzbereich[0]
        config["cli_freq_end_mhz"] = frequenzbereich[1]
        override_config = True

    auto_dekodierung = config.get("cli_auto_decode", True)
    if args.auto_dekodierung is not None:
        auto_dekodierung = args.auto_dekodierung
        config["cli_auto_decode"] = auto_dekodierung
        override_config = True

    audio_wiedergabe = config.get("cli_play_audio", False)
    if args.audio_wiedergabe is not None:
        audio_wiedergabe = args.audio_wiedergabe
        config["cli_play_audio"] = audio_wiedergabe
        override_config = True

    audio_record = config.get("cli_record_audio", False)
    if args.audio_record is not None:
        audio_record = args.audio_record
        config["cli_record_audio"] = audio_record
        override_config = True

    filter_regex = config.get("cli_filter_regex", "")
    if args.filter_regex is not None:
        filter_regex = args.filter_regex
        config["cli_filter_regex"] = filter_regex
        override_config = True

    selected_talkgroups = set()
    gespeicherte_talkgroups = config.get("selected_talkgroups", [])
    if isinstance(gespeicherte_talkgroups, list):
        selected_talkgroups.update(str(tg_id) for tg_id in gespeicherte_talkgroups)

    def _parse_talkgroup_tokens(tokens):
        ids = set()
        for token in filter(None, tokens):
            token = str(token).strip()
            if not token:
                continue
            found = extract_talkgroup_ids(token)
            if found:
                ids.update(found)
            else:
                for part in re.split(r"[,\s]+", token):
                    part = part.strip()
                    if part:
                        ids.add(part)
        return ids

    if args.talkgroup:
        selected_talkgroups = _parse_talkgroup_tokens(args.talkgroup)
        config["selected_talkgroups"] = sorted(selected_talkgroups)
        override_config = True

    if args.talkgroups_file:
        file_ids = set()
        try:
            with open(args.talkgroups_file, "r") as fh:
                for line in fh:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    file_ids.update(_parse_talkgroup_tokens([line]))
        except OSError as exc:
            print(anzeigetext(f"Warnung: Konnte Sprechgruppen-Datei nicht lesen: {exc}"), file=sys.stderr)
        else:
            selected_talkgroups = file_ids
            config["selected_talkgroups"] = sorted(selected_talkgroups)
            override_config = True

    device_name = args.geraet_name if args.geraet_name is not None else config.get("cli_device_name")
    device_id = args.geraet_index if args.geraet_index is not None else config.get("cli_device_id")
    if isinstance(device_id, str) and device_id.strip().isdigit():
        device_id = int(device_id)
    if args.geraet_name is not None:
        config["cli_device_name"] = device_name
        override_config = True
    if args.geraet_index is not None:
        config["cli_device_id"] = device_id
        override_config = True

    device_name, device_id = _resolve_device(geraete, device_name, device_id)

    if override_config and not save_config(config):
        print(anzeigetext("Speichern fehlgeschlagen. Bitte Profil, Schreibrechte und Schlüsselbund prüfen."), file=sys.stderr)

    app = QtCore.QCoreApplication([])

    class CLIRunner(QtCore.QObject):
        def __init__(
            self,
            device_name: str,
            device_id: int | None,
            ppm: int,
            gain_setting,
            freq_range_mhz: tuple[float, float],
            auto_decode: bool,
            play_audio: bool,
            record_audio: bool,
            filter_regex: str,
            selected_talkgroups: set[str],
            export_csv_path: str | None,
            stats_enabled: bool,
        ):
            super().__init__()
            self._device_name = device_name
            self._device_id = device_id
            self._scanner = SDRScanner(
                device=device_name,
                ppm=ppm,
                gain=gain_setting,
                parent=self,
            )
            self._decoder = TetraDecoder(ppm=ppm, parent=self)
            self._decoder.device_id = device_id
            self._decoder.gain = gain_setting
            self._scanner.device_id = device_id
            self._current_frequency = None
            self._last_peak = None
            self._last_spectrum = None
            self._freq_range_mhz = freq_range_mhz
            self._auto_decode = auto_decode
            self._play_audio = play_audio
            self._record_audio = record_audio
            self._filter_regex = filter_regex
            self.selected_talkgroups = selected_talkgroups
            self._export_csv_path = export_csv_path
            self._stats_enabled = stats_enabled
            self.cells = {}
            self.packet_counts = {}
            self.talkgroups = {}
            self._manual_lock = False
            self._stdin_thread = None
            self._dec_audio_player = None
            if self._play_audio:
                self._dec_audio_player = DecodedAudioPlayer(parent=self)
                self._dec_audio_player.regeln = config.get("aufnahmeverwaltung", {})
                self._decoder.audio.connect(self._dec_audio_player.process)

            self._scanner.spectrum_ready.connect(self._handle_spectrum)
            self._scanner.frequency_selected.connect(self._handle_frequency)
            self._scanner.scanfehler.connect(lambda text: print(anzeigetext(text), file=sys.stderr))
            self._decoder.output.connect(self._handle_decoder_output)
            self._decoder.meldung.connect(lambda text: print(anzeigetext(text), flush=True))
            self._decoder.finished.connect(self._decoder_finished)

        def start(self):
            start_hz = self._freq_range_mhz[0] * 1e6
            end_hz = self._freq_range_mhz[1] * 1e6
            self._scanner.start(start_hz, end_hz)
            self._start_cli_input_thread()

        def stop(self):
            self._scanner.stop()
            self._decoder.stop()
            if self._dec_audio_player:
                self._dec_audio_player.stop()

        def finalize(self):
            if self._export_csv_path:
                self.export_cells_csv(self._export_csv_path)
            if self._stats_enabled:
                self.print_stats()

        @QtCore.pyqtSlot(np.ndarray, np.ndarray)
        def _handle_spectrum(self, freqs, powers):
            if freqs is None or powers is None or len(freqs) == 0 or len(powers) == 0:
                return
            self._last_spectrum = (np.array(freqs, copy=True), np.array(powers, copy=True))
            max_idx = int(np.argmax(powers))
            freq = float(freqs[max_idx])
            power = float(powers[max_idx])
            self._last_peak = (freq, power)
            print(
                anzeigetext(f"Frequenz {freq/1e6:.3f} MHz, Leistung {power:.1f} dB"),
                flush=True,
            )

        @QtCore.pyqtSlot(float)
        def _handle_frequency(self, freq):
            if self.sender() is self._scanner and not self._scanner._running.is_set():
                return
            if self._manual_lock:
                print(
                    anzeigetext(f"Automatische Frequenz ignoriert (Manuell aktiv): {freq/1e6:.3f} MHz"),
                    flush=True,
                )
                return
            if self._current_frequency and abs(freq - self._current_frequency) < 1:
                return
            self._set_frequency_and_process(freq, source="scan")

        def _set_frequency_and_process(self, freq: float, source: str = "manual"):
            self._current_frequency = freq
            if source == "manual":
                print(anzeigetext(f"Manuell ausgewählt: {freq/1e6:.3f} MHz"), flush=True)
            else:
                print(anzeigetext(f"Gewählte Frequenz: {freq/1e6:.3f} MHz"), flush=True)
            if not self._auto_decode:
                print(
                    anzeigetext(f"Frequenz {freq/1e6:.3f} MHz erkannt (Auto-Dekodierung aus)."),
                    flush=True,
                )
                return
            print(anzeigetext(f"Starte Dekoder auf {freq/1e6:.3f} MHz"), flush=True)
            self._scanner.stop()
            self._decoder.stop()
            if self._dec_audio_player:
                self._dec_audio_player.start(record=self._record_audio)
            self._decoder.start(freq)

        @QtCore.pyqtSlot(str)
        def _handle_decoder_output(self, line: str):
            if not self._line_matches_selected_talkgroup(line):
                return
            if self._filter_regex:
                try:
                    if not re.search(self._filter_regex, line):
                        return
                except re.error:
                    pass
            print(line, flush=True)
            self.parse_cell_info(line)
            self.parse_packet_type(line)
            self.parse_talkgroups(line)
            for tg_id in extract_talkgroup_ids(line):
                print(anzeigetext(f"Talkgroup {tg_id} empfangen"), flush=True)

        def _line_matches_selected_talkgroup(self, line: str) -> bool:
            if not self.selected_talkgroups:
                return True
            ids = extract_talkgroup_ids(line)
            if not ids:
                return False
            return any(tg_id in self.selected_talkgroups for tg_id in ids)

        @QtCore.pyqtSlot()
        def _decoder_finished(self):
            print(anzeigetext("Dekoder gestoppt."), flush=True)
            if self._dec_audio_player:
                self._dec_audio_player.stop()

        def _set_manual_lock(self, enabled: bool):
            self._manual_lock = enabled
            status = "Manuell" if enabled else "Automatisch"
            print(anzeigetext(f"Modus gewechselt: {status}"), flush=True)

        def _start_cli_input_thread(self):
            if self._stdin_thread and self._stdin_thread.is_alive():
                return
            self._stdin_thread = threading.Thread(
                target=self._cli_input_loop,
                daemon=True,
            )
            self._stdin_thread.start()

        def _cli_input_loop(self):
            while True:
                try:
                    line = sys.stdin.readline()
                except Exception:
                    break
                if not line:
                    break
                cmd = line.strip()
                if not cmd:
                    continue
                QtCore.QMetaObject.invokeMethod(
                    self,
                    "_handle_cli_command",
                    QtCore.Qt.QueuedConnection,
                    QtCore.Q_ARG(str, cmd),
                )

        @QtCore.pyqtSlot(str)
        def _handle_cli_command(self, command: str):
            try:
                parts = shlex.split(command)
            except ValueError as exc:
                print(anzeigetext(f"Ungültige Eingabe: {exc}"), flush=True)
                return
            if not parts:
                return
            cmd = parts[0].lower()
            if cmd == "lock":
                self._set_manual_lock(True)
                return
            if cmd == "unlock":
                self._set_manual_lock(False)
                return
            if cmd == "freq":
                if len(parts) < 2:
                    print(anzeigetext("Bitte eine Frequenz in MHz angeben: freq <MHz>"), flush=True)
                    return
                try:
                    mhz = float(parts[1])
                except ValueError:
                    print(anzeigetext("Ungültige Frequenz. Beispiel: freq 395.625"), flush=True)
                    return
                self._set_manual_lock(True)
                self._set_frequency_and_process(mhz * 1e6, source="manual")
                return
            if cmd == "save-png":
                png_dir = None
                rest = parts[1:]
                for idx, arg in enumerate(rest):
                    if arg.startswith("--png-dir="):
                        png_dir = arg.split("=", 1)[1] or None
                        continue
                    if arg == "--png-dir":
                        if idx + 1 >= len(rest):
                            print(anzeigetext("Bitte Verzeichnis nach --png-dir angeben."), flush=True)
                            return
                        png_dir = rest[idx + 1]
                self.save_spectrum_png(png_dir)
                return
            print(
                anzeigetext("Unbekannter Befehl. Verfügbar: lock, unlock, freq <MHz>, save-png [--png-dir <Pfad>]"),
                flush=True,
            )

        def save_spectrum_png(self, png_dir: str | None = None):
            if not self._last_spectrum:
                print(anzeigetext("Kein Spektrum zum Speichern vorhanden."), flush=True)
                return
            freqs, powers = self._last_spectrum
            ziel = png_dir or os.path.expanduser("~/TetraScans")
            os.makedirs(ziel, exist_ok=True)
            fname = datetime.now().strftime("scan_%Y%m%d_%H%M%S.png")
            fig = Figure(figsize=(8, 4))
            ax = fig.add_subplot(1, 1, 1)
            ax.plot(freqs / 1e6, powers, linewidth=1.0)
            ax.set_xlabel(anzeigetext("Frequenz (MHz)"))
            ax.set_ylabel(anzeigetext("Leistung (dB)"))
            ax.set_title(anzeigetext("Spektrum"))
            ax.grid(True, linestyle="--", alpha=0.4)
            fig.tight_layout()
            fig.savefig(os.path.join(ziel, fname))
            print(anzeigetext(f"Spektrum gespeichert: {os.path.join(ziel, fname)}"), flush=True)

        def export_cells_csv(self, path: str):
            try:
                with open(path, "w") as fh:
                    fh.write("Zelle,LAC,MCC,MNC,Frequenz\n")
                    for cell in self.cells.values():
                        fh.write(
                            f"{cell.get('cell','')},{cell.get('lac','')},"
                            f"{cell.get('mcc','')},{cell.get('mnc','')},{cell.get('freq','')}\n"
                        )
            except OSError as exc:
                print(anzeigetext(f"Konnte CSV nicht schreiben: {exc}"), file=sys.stderr, flush=True)
            else:
                print(anzeigetext(f"CSV-Export abgeschlossen: {path}"), flush=True)

        def print_stats(self):
            print(anzeigetext("\nStatistik (CLI):"), flush=True)
            print(anzeigetext(f"- Zellen erkannt: {len(self.cells)}"), flush=True)
            if self.packet_counts:
                paket_teile = ", ".join(
                    f"{typ}: {anzahl}"
                    for typ, anzahl in sorted(self.packet_counts.items())
                )
                print(anzeigetext(f"- Pakettypen: {paket_teile}"), flush=True)
            else:
                print(anzeigetext("- Pakettypen: keine"), flush=True)
            if self.talkgroups:
                print(anzeigetext(f"- Sprechgruppen: {len(self.talkgroups)}"), flush=True)
                haeufig = sorted(
                    self.talkgroups.items(),
                    key=lambda item: item[1].get("count", 0),
                    reverse=True,
                )[:5]
                if haeufig:
                    info = ", ".join(
                        f"{tg_id} ({werte.get('count', 0)})"
                        for tg_id, werte in haeufig
                    )
                    print(anzeigetext(f"  Top 5: {info}"), flush=True)
            else:
                print(anzeigetext("- Sprechgruppen: keine"), flush=True)

        def parse_cell_info(self, line: str):
            m = re.search(
                r"Cell\s*ID[:=]\s*(\w+).*LAC[:=]\s*(\w+).*MCC[:=]\s*(\d+).*MNC[:=]\s*(\d+)",
                line,
                re.I,
            )
            if not m:
                return
            freq_text = ""
            if self._current_frequency is not None:
                freq_text = f"{self._current_frequency/1e6:.3f}"
            cell = {
                "cell": m.group(1),
                "lac": m.group(2),
                "mcc": m.group(3),
                "mnc": m.group(4),
                "freq": freq_text,
            }
            self.cells[cell["cell"]] = cell

        def parse_packet_type(self, line: str):
            types = ["SDS", "MM", "CM"]
            for t in types:
                if t in line:
                    self.packet_counts[t] = self.packet_counts.get(t, 0) + 1
                    break

        def parse_talkgroups(self, line: str):
            ids = extract_talkgroup_ids(line)
            if not ids:
                return
            now = datetime.now()
            for tg_id in ids:
                info = self.talkgroups.get(tg_id, {"count": 0, "last_seen": now})
                info["count"] = info.get("count", 0) + 1
                info["last_seen"] = now
                self.talkgroups[tg_id] = info

    if device_id is None:
        device_text = "ohne Index"
    else:
        device_text = f"Index {device_id}"
    print(
        anzeigetext("CLI-Start mit Gerät "
        f"{device_text} ({device_name}), "
        f"PPM {ppm}, "
        f"Frequenzbereich {frequenzbereich[0]:.1f}-{frequenzbereich[1]:.1f} MHz, "
        f"Gain {_resolve_gain_value(gain_setting):.1f} dB, "
        f"Auto-Dekodierung {'an' if auto_dekodierung else 'aus'}, "
        f"Audio {'an' if audio_wiedergabe else 'aus'}"
        + (", Aufnahme an" if audio_record else "")),
        flush=True,
    )

    runner = CLIRunner(
        device_name,
        device_id,
        ppm,
        gain_setting,
        frequenzbereich,
        auto_dekodierung,
        audio_wiedergabe,
        audio_record,
        filter_regex,
        selected_talkgroups,
        args.export_csv,
        args.stats,
    )
    runner.start()
    try:
        while True:
            app.processEvents()
            time.sleep(0.1)
    except KeyboardInterrupt:
        print(anzeigetext("\nCLI-Modus beendet."))
        runner.stop()
        runner.finalize()


class SetupWorker(QtCore.QThread):
    """Prüft externe Werkzeuge und Python-Module und installiert sie."""

    log = QtCore.pyqtSignal(str)
    finished = QtCore.pyqtSignal()

    REQUIRED_CMDS = {
        "rtl_power": "rtl-sdr",
        "rtl_fm": "rtl-sdr",
        "rtl_sdr": "rtl-sdr",
        "rtl_test": "rtl-sdr",
    }
    DEMOD_ALTERNATIVES = ("demod_float", "float_to_bits")
    DEMOD_PKG = "osmocom-tetra"

    PY_MODULES = ["pyaudio", "numpy", "matplotlib", "PyQt5", "requests"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._install_script_ran = False

    @classmethod
    def detect_missing_requirements(cls):
        """Gibt ein Tupel mit fehlenden Befehlen, Modulen und optionalen Werkzeugen zurück."""
        missing_cmds = [cmd for cmd in cls.REQUIRED_CMDS if not shutil.which(cmd)]
        if not (
            _official_osmo_decoder_available()
            or _legacy_osmo_decoder_available()
            or _native_osmo_tools_available()
        ):
            missing_cmds.append("osmocom-tetra decoder")
        missing_mods = [mod for mod in cls.PY_MODULES if not cls._has_module(mod)]
        missing_optional = []

        if sys.platform.startswith("win") and shutil.which("choco") and not shutil.which("zadig"):
            missing_optional.append("zadig")

        return missing_cmds, missing_mods, missing_optional

    @staticmethod
    def decoder_notice():
        if _official_osmo_decoder_available() or _legacy_osmo_decoder_available():
            return None
        if _native_osmo_tools_available():
            return (
                "Osmocom-TETRA-Binaries gefunden. Fuer Live-Demodulation wird "
                "zusaetzlich GNU Radio Python benoetigt."
            )
        return None

    @staticmethod
    def _has_module(name: str) -> bool:
        try:
            importlib.import_module(name)
            return True
        except Exception:
            return False

    def run(self):
        for cmd, pkg in self.REQUIRED_CMDS.items():
            if shutil.which(cmd):
                continue
            if self._run_install_script() and shutil.which(cmd):
                continue
            if sys.platform.startswith("linux"):
                self.log.emit(f"Installiere {cmd} über apt ({pkg})")
                self._run_cmd(["sudo", "apt-get", "install", "-y", pkg])
            elif sys.platform.startswith("win"):
                if pkg in ("rtl-sdr", "osmocom-tetra"):
                    if self._run_install_script() and shutil.which(cmd):
                        continue
                    self.log.emit(f"{cmd} fehlt - bitte {pkg} manuell installieren")
                elif shutil.which("choco"):
                    self.log.emit(f"Installiere {cmd} über choco ({pkg})")
                    self._run_cmd(["choco", "install", "-y", pkg])
                else:
                    self.log.emit(f"{cmd} fehlt - bitte {pkg} manuell installieren")
            else:
                self.log.emit(f"{cmd} fehlt - bitte {pkg} manuell installieren")

        if not (_official_osmo_decoder_available() or _legacy_osmo_decoder_available()):
            if _native_osmo_tools_available():
                self.log.emit(
                    "Osmocom-TETRA-Binaries gefunden. Fuer Live-Demodulation wird "
                    "zusaetzlich GNU Radio Python benoetigt."
                )
            elif self._run_install_script() and (
                _official_osmo_decoder_available() or _legacy_osmo_decoder_available()
            ):
                pass
            elif sys.platform.startswith("linux"):
                self.log.emit(
                    "osmocom-tetra Decoder fehlt. Bitte install.sh ausfuehren "
                    "oder GNU Radio, tetra-rx und float_to_bits installieren."
                )
            elif sys.platform.startswith("win"):
                self.log.emit(
                    "osmocom-tetra Decoder fehlt. Der Windows-Installer bringt "
                    "tetra-rx/float_to_bits mit; fuer Live-Demodulation wird "
                    "zusaetzlich GNU Radio Python benoetigt."
                )
            else:
                self.log.emit("osmocom-tetra Decoder fehlt - bitte manuell installieren.")

        for mod in self.PY_MODULES:
            if self._has_module(mod):
                continue
            # Im Offline-Paket ist sys.executable die Anwendung selbst.
            if getattr(sys, "frozen", False):
                self.log.emit(f"Python-Modul {mod} fehlt. Bitte den Offline-Installer erneut ausführen.")
                continue
            if self._run_install_script() and self._has_module(mod):
                continue
            self.log.emit(f"Installiere Python-Modul {mod}")
            self._run_cmd([sys.executable, "-m", "pip", "install", mod])

        if sys.platform.startswith("win") and shutil.which("choco") and not shutil.which("zadig"):
            if self._run_install_script() and shutil.which("zadig"):
                pass
            else:
                self.log.emit("Installiere Zadig über choco")
                self._run_cmd(["choco", "install", "-y", "zadig"])

        setup_file = os.path.expanduser("~/.tetra_setup_done")
        try:
            with open(setup_file, "w"):
                pass
        except Exception:
            pass
        self.finished.emit()

    def _run_cmd(self, cmd):
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                **_hidden_subprocess_kwargs(),
            )
            for line in proc.stdout:
                self.log.emit(line.rstrip())
            proc.wait()
        except Exception as exc:
            self.log.emit(f"Konnte {' '.join(cmd)} nicht ausführen: {exc}")

    def _run_install_script(self) -> bool:
        if self._install_script_ran:
            return False

        if sys.platform.startswith("linux"):
            script = os.path.join(PROJECT_ROOT, "install.sh")
            if not os.path.exists(script):
                return False
            self._install_script_ran = True
            self.log.emit("Starte install.sh, um fehlende Abhängigkeiten zu installieren...")
            self._run_cmd([script])
            return True

        if sys.platform.startswith("win"):
            script = os.path.join(PROJECT_ROOT, "install.ps1")
            if not os.path.exists(script):
                return False
            try:
                is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
            except Exception:
                is_admin = False
            if not is_admin:
                self.log.emit(
                    "install.ps1 benoetigt Administratorrechte. Starte die App "
                    "als Administrator oder nutze den Windows-Installer erneut."
                )
                return False
            self._install_script_ran = True
            self.log.emit("Starte install.ps1, um fehlende Abhängigkeiten zu installieren...")
            self._run_cmd([
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                script,
            ])
            return True

        return False



class CalibrationWorker(QtCore.QThread):
    """Berechnet PPM und RF-Gain anhand eines bekannten Referenzsignals."""

    log = QtCore.pyqtSignal(str)
    error = QtCore.pyqtSignal(str)
    ppm_ready = QtCore.pyqtSignal(dict)
    gain_ready = QtCore.pyqtSignal(dict)

    def __init__(
        self,
        mode: str,
        reference_hz: float,
        search_span_hz: float,
        device_id=None,
        ppm: int = 0,
        gain="max",
        parent=None,
    ):
        super().__init__(parent)
        self.mode = mode
        self.reference_hz = reference_hz
        self.search_span_hz = search_span_hz
        self.device_id = device_id
        self.ppm = ppm
        self.gain = gain
        self._running = threading.Event()
        self._procs = []
        self._proc_lock = threading.RLock()
        self._stream_error = None

    def stop(self):
        self._running.clear()
        self._terminate_processes()

    def _add_proc(self, proc):
        with self._proc_lock:
            self._procs.append(proc)

    def _terminate_processes(self):
        with self._proc_lock:
            procs = list(self._procs)
            self._procs = []
        _terminate_process_list(procs)

    def run(self):
        self._running.set()
        self._stream_error = None
        try:
            if not shutil.which("rtl_sdr"):
                self.error.emit("rtl_sdr nicht gefunden; Kalibrierung nicht möglich.")
                return

            gain_for_ppm = self.gain
            if self.mode in ("gain", "both"):
                try:
                    gain_result = self._auto_gain()
                except Exception as exc:
                    self.log.emit(f"RF-Gain-Automatik fehlgeschlagen: {exc}")
                    gain_result = None
                if gain_result and self._running.is_set():
                    gain_for_ppm = gain_result["gain"]
                    self.gain_ready.emit(gain_result)

            if self.mode in ("ppm", "both") and self._running.is_set():
                if self._stream_error:
                    self.log.emit(
                        "PPM-Kalibrierung übersprungen, weil der RTL-SDR keine "
                        "IQ-Daten liefert."
                    )
                    return
                try:
                    self._auto_ppm(gain_for_ppm)
                except RtlSdrStreamError as exc:
                    if self._running.is_set():
                        self._stream_error = str(exc)
                        self.error.emit(self._rtl_stream_error_text(exc))
                except Exception as exc:
                    if self._running.is_set():
                        self.error.emit(f"PPM-Kalibrierung fehlgeschlagen: {exc}")
        finally:
            self._running.clear()
            self._terminate_processes()

    def _auto_ppm(self, gain):
        self.log.emit(
            f"PPM-Kalibrierung auf {self.reference_hz/1e6:.4f} MHz startet..."
        )
        result = _estimate_reference_peak(
            self.reference_hz,
            self.ppm,
            gain,
            device_id=self.device_id,
            seconds=3.0,
            tune_offset_hz=self._tune_offset_hz(),
            search_span_hz=self.search_span_hz,
            stop_event=self._running,
            proc_callback=self._add_proc,
        )
        if not self._running.is_set():
            return
        exact_ppm = self.ppm + result["ppm_delta"]
        result["old_ppm"] = int(self.ppm)
        result["new_ppm_exact"] = float(exact_ppm)
        result["new_ppm"] = int(round(exact_ppm))
        result["gain"] = float(_resolve_gain_value(gain))
        if result["snr_db"] < 8.0:
            result["warning"] = "Referenzsignal schwach; Ergebnis prüfen."
        self.ppm_ready.emit(result)

    def _auto_gain(self):
        gains = _available_gain_values()
        if not gains:
            gains = [0.0, 10.0, 20.0, 30.0, 40.0, _ermittle_max_gain()]
        gains = sorted(set(float(gain) for gain in gains))
        if len(gains) > 9:
            indices = np.linspace(0, len(gains) - 1, 9).round().astype(int)
            gains = [gains[int(index)] for index in indices]

        self.log.emit(
            f"RF-Gain-Automatik auf {self.reference_hz/1e6:.4f} MHz testet bis zu "
            f"{len(gains)} Stufen..."
        )
        best = None
        measurements = []
        for gain in gains:
            if not self._running.is_set():
                break
            try:
                result = _estimate_reference_peak(
                    self.reference_hz,
                    self.ppm,
                    gain,
                    device_id=self.device_id,
                    seconds=0.55,
                    tune_offset_hz=self._tune_offset_hz(),
                    search_span_hz=self.search_span_hz,
                    stop_event=self._running,
                    proc_callback=self._add_proc,
                )
            except RtlSdrStreamError as exc:
                self._stream_error = str(exc)
                self.error.emit(self._rtl_stream_error_text(exc))
                return None
            except Exception as exc:
                self.log.emit(f"Gain {gain:.1f} dB konnte nicht gemessen werden: {exc}")
                continue
            score = result["snr_db"] - result["clipped"] * 1000.0
            result.update({"gain": float(gain), "score": float(score)})
            measurements.append(result)
            self.log.emit(
                f"Gain {gain:.1f} dB: SNR {result['snr_db']:.1f} dB, "
                f"Clipping {result['clipped']*100:.2f}%"
            )
            if best is None or score > best["score"]:
                best = result

        if best is None:
            self.log.emit("RF-Gain-Automatik fand keine brauchbare Messung.")
            return None

        return {
            "gain": float(best["gain"]),
            "snr_db": float(best["snr_db"]),
            "clipped": float(best["clipped"]),
            "score": float(best["score"]),
            "measurements": len(measurements),
            "reference_hz": float(self.reference_hz),
        }

    def _tune_offset_hz(self):
        return min(250_000.0, max(50_000.0, float(self.search_span_hz) * 1.5))

    @staticmethod
    def _rtl_stream_error_text(exc):
        return (
            "RTL-SDR liefert keine IQ-Daten. Kalibrierung abgebrochen. "
            "Bitte Stick kurz abziehen/einstecken, USB-Port wechseln und mit Zadig "
            "WinUSB für Bulk-In Interface 0 prüfen. "
            f"Technik: {exc}"
        )


def _leistungswerte(zeile):
    """Ungültige Felder überspringen, ohne nachfolgende Frequenzen zu verschieben."""
    felder = zeile.strip().split(",")
    if len(felder) < 7:
        return []
    try:
        start, ende, schritt = map(float, felder[2:5])
    except ValueError:
        return []
    if not (0 <= start < ende and schritt > 0 and math.isfinite(ende)
            and math.isfinite(schritt)):
        return []
    werte = []
    for index, feld in enumerate(felder[6:]):
        try:
            pegel = float(feld)
        except ValueError:
            # Auch Windows-Ausgaben wie -nan(ind) belegen einen Rasterplatz.
            continue
        frequenz = start + index * schritt
        if math.isfinite(pegel) and math.isfinite(frequenz):
            werte.append((frequenz, pegel))
    return werte


def _spektrumbefehl(start, ende, schritt, ppm, verstärkung, gerät):
    befehl = ["rtl_power", "-p", str(ppm)]
    # rtl_power wählt die Automatik ohne -g, rtl_sdr mit -g 0.
    if verstärkung != 0:
        befehl.extend(["-g", str(verstärkung)])
    befehl.extend(["-f", f"{round(start)}:{round(ende)}:{int(schritt)}", "-i", "1"])
    if sys.platform == "win32":
        # Der Windows-Build erzeugt bei der Mittelung häufig -nan(ind).
        befehl.append("-P")
    if gerät is not None:
        befehl.extend(["-d", str(gerät)])
    return befehl + ["-"]


class Spektrumlauf:
    """Fasst die Teilbänder einer rtl_power-Messung in Frequenzreihenfolge zusammen."""

    def __init__(self, ende):
        self.ende = ende
        self.punkte = {}
        self.letzter_start = None

    def ergänzen(self, zeile):
        felder = zeile.split(",", 5)
        if len(felder) < 6:
            return
        try:
            start, ende, schritt = map(float, felder[2:5])
        except ValueError:
            return
        if not (0 <= start < ende and 0 < schritt and math.isfinite(ende + schritt)):
            return
        if self.letzter_start is not None and start <= self.letzter_start:
            self.punkte.clear()
        self.letzter_start = start
        for frequenz, pegel in _leistungswerte(zeile):
            # Die Schrittweite ist in der CSV gerundet. Benachbarte Bänder
            # teilen sich den Randpunkt, der daher nur einmal erscheinen darf.
            if abs(frequenz - ende) < schritt / 2:
                frequenz = ende
            if frequenz <= self.ende:
                self.punkte[frequenz] = max(pegel, self.punkte.get(frequenz, -math.inf))
        if ende + schritt / 2 >= self.ende and self.punkte:
            daten = np.asarray(sorted(self.punkte.items())).T
            self.punkte.clear()
            self.letzter_start = None
            return daten


class SDRScanner(QtCore.QObject):
    """Scannt einen Frequenzbereich mit rtl_power und sendet Spektrumsdaten."""

    spectrum_ready = QtCore.pyqtSignal(np.ndarray, np.ndarray)
    frequency_selected = QtCore.pyqtSignal(float)
    scanfehler = QtCore.pyqtSignal(str)

    def __init__(self, device: str, ppm: int = 0, gain=None, parent=None):
        super().__init__(parent)
        self.device = device
        self.device_id = None
        self.ppm = ppm
        self.gain = gain
        self._thread = None
        self._running = threading.Event()
        self._process = None

    def start(self, f_start=380e6, f_end=430e6, bin_size=10e3):
        """Startet den Scan mit rtl_power."""
        if self._thread and self._thread.is_alive():
            return
        self._running.set()
        self._thread = threading.Thread(target=self._scan,
                                         args=(f_start, f_end, bin_size),
                                         daemon=True)
        self._thread.start()

    def stop(self):
        self._running.clear()
        prozess = self._process
        if prozess:
            _terminate_process_list([prozess])
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=1)
            if not thread.is_alive():
                self._thread = None

    def _scan(self, f_start, f_end, bin_size):
        prozess = None
        meldung = "Spektrum beendet. Bitte SDR-Gerät und rtl_power prüfen."
        try:
            befehl = _spektrumbefehl(f_start, f_end, bin_size, self.ppm,
                                      _resolve_gain_value(self.gain), self.device_id)
            if not self._running.is_set():
                return
            prozess = subprocess.Popen(
                befehl, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, errors="replace", **_hidden_subprocess_kwargs()
            )
            self._process = prozess
            lauf = Spektrumlauf(f_end)
            while self._running.is_set():
                zeile = prozess.stdout.readline()
                if not zeile or not self._running.is_set():
                    break
                messung = lauf.ergänzen(zeile)
                if messung is None:
                    continue
                frequenzen, pegel = messung
                self.spectrum_ready.emit(frequenzen, pegel)
                self.frequency_selected.emit(float(frequenzen[np.argmax(pegel)]))
        except OSError:
            logger.exception("Fehler beim Spektrumscan")
        finally:
            if prozess:
                _terminate_process_list([prozess])
                prozess.stdout.close()
            self._process = None
            unerwartet = self._running.is_set()
            self._running.clear()
            if unerwartet:
                logger.warning(meldung)
                self.scanfehler.emit(meldung)


class TetraSignalSearchWorker(QtCore.QThread):
    """Sucht Träger im TETRA-Raster und validiert sie mit tetra-rx."""

    log = QtCore.pyqtSignal(str)
    candidate = QtCore.pyqtSignal(dict)

    def __init__(
        self,
        ranges,
        device_id=None,
        ppm: int = 0,
        gain="max",
        scan_seconds: int = 5,
        probe_seconds: int = 6,
        max_candidates: int | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.ranges = list(ranges)
        self.device_id = device_id
        self.ppm = ppm
        self.gain = gain
        self.scan_seconds = scan_seconds
        self.probe_seconds = probe_seconds
        self.max_candidates = max_candidates
        self._running = threading.Event()
        self._procs = []
        self._proc_lock = threading.RLock()

    def stop(self):
        self._running.clear()
        self._terminate_processes()

    def _add_proc(self, proc):
        with self._proc_lock:
            self._procs.append(proc)

    def _terminate_processes(self):
        with self._proc_lock:
            procs = list(self._procs)
            self._procs = []
        _terminate_process_list(procs)

    def run(self):
        self._running.set()
        try:
            if not shutil.which("rtl_power"):
                self.log.emit("rtl_power nicht gefunden; Signalsuche nicht möglich.")
                return
            if not self._windows_native_probe_available():
                self.log.emit(
                    "Hinweis: TETRA-Prüfung braucht rtl_sdr, tetra-rx, "
                    "GNU Radio Python und simdemod3.py."
                )

            candidates = {}
            for label, start_hz, end_hz in self.ranges:
                if not self._running.is_set():
                    break
                self.log.emit(f"Scanne {label} nach TETRA-Kandidaten...")
                spectrum = self._scan_range(start_hz, end_hz)
                if not spectrum:
                    self.log.emit(f"{label}: keine Spektrumsdaten empfangen.")
                    continue
                range_candidates = self._find_candidates(spectrum, label)
                self.log.emit(
                    f"{label}: {len(range_candidates)} Kandidaten aus Pegeldaten."
                )
                for entry in range_candidates:
                    key = int(round(entry["frequency_hz"] / TETRA_CHANNEL_RASTER_HZ))
                    current = candidates.get(key)
                    if current is None or entry["power"] > current["power"]:
                        candidates[key] = entry

            ordered = sorted(
                candidates.values(),
                key=lambda item: item["power"],
                reverse=True,
            )
            if self.max_candidates and self.max_candidates > 0:
                ordered = ordered[: self.max_candidates]
            if not ordered:
                self.log.emit("Keine auffälligen TETRA-Kandidaten gefunden.")
                return

            for index, entry in enumerate(ordered, start=1):
                if not self._running.is_set():
                    break
                frequency = entry["frequency_hz"]
                entry = dict(entry)
                entry.update({
                    "status": "möglich",
                    "details": (
                        f"Pegel {entry['delta']:+.1f} dB über Median; "
                        "Dekoderprüfung startet"
                    ),
                    "audio": "-",
                    "lines": [],
                })
                self.candidate.emit(entry)
                self.log.emit(
                    f"Prüfe Kandidat {index}/{len(ordered)}: "
                    f"{frequency/1e6:.4f} MHz"
                )
                probe = self._probe_frequency_sweep(frequency)
                entry.update(probe)
                self.candidate.emit(entry)
        finally:
            self._running.clear()
            self._terminate_processes()

    def _scan_range(self, start_hz: float, end_hz: float):
        cmd = _spektrumbefehl(start_hz, end_hz, TETRA_SCAN_BIN_HZ, self.ppm,
                              _resolve_gain_value(self.gain), self.device_id)
        samples = []
        proc = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True, errors="replace",
                **_hidden_subprocess_kwargs(),
            )
            self._add_proc(proc)
            if not self._running.is_set():
                return []
            # Eine blockierte Pipe darf den Ablauf der Messzeit nicht verhindern.
            try:
                ausgabe, _ = proc.communicate(timeout=max(1, self.scan_seconds))
            except subprocess.TimeoutExpired:
                _terminate_process_list([proc])
                ausgabe, _ = proc.communicate()
            for zeile in ausgabe.splitlines(keepends=True):
                if not zeile.endswith(("\n", "\r")):
                    continue
                if not self._running.is_set():
                    break
                samples.extend(self._parse_rtl_power_line(zeile))
        except OSError as exc:
            self.log.emit(f"rtl_power-Scan fehlgeschlagen: {exc}")
        finally:
            self._terminate_processes()
        return samples

    _parse_rtl_power_line = staticmethod(_leistungswerte)

    def _find_candidates(self, spectrum, label: str):
        buckets = {}
        for freq, power in spectrum:
            key = int(round(freq / TETRA_CHANNEL_RASTER_HZ))
            current = buckets.get(key)
            if current is None or power > current:
                buckets[key] = power
        if not buckets:
            return []

        powers = np.array(list(buckets.values()), dtype=float)
        median = float(np.median(powers))
        p75 = float(np.percentile(powers, 75))
        threshold = max(median + 4.0, p75 + 1.5)

        raw = []
        for key, power in buckets.items():
            freq = key * TETRA_CHANNEL_RASTER_HZ
            if power >= threshold:
                raw.append((freq, power, power - median))
        if len(raw) < 3:
            top = sorted(
                (
                    (key * TETRA_CHANNEL_RASTER_HZ, power, power - median)
                    for key, power in buckets.items()
                ),
                key=lambda item: item[1],
                reverse=True,
            )[:6]
            seen_freqs = {freq for freq, _power, _delta in raw}
            raw.extend(item for item in top if item[0] not in seen_freqs)

        clusters = []
        for freq, power, delta in sorted(raw, key=lambda item: item[0]):
            if not clusters or freq - clusters[-1][-1][0] > 25_000:
                clusters.append([])
            clusters[-1].append((freq, power, delta))

        clustered = []
        for cluster in clusters:
            weights = np.array(
                [max(0.1, power - median) for _freq, power, _delta in cluster],
                dtype=float,
            )
            freqs = np.array([freq for freq, _power, _delta in cluster], dtype=float)
            center = float(np.average(freqs, weights=weights))
            center = round(center / TETRA_CHANNEL_RASTER_HZ) * TETRA_CHANNEL_RASTER_HZ
            best_power = max(power for _freq, power, _delta in cluster)
            best_delta = max(delta for _freq, _power, delta in cluster)
            clustered.append((center, best_power, best_delta))

        selected = []
        for freq, power, delta in sorted(clustered, key=lambda item: item[1], reverse=True):
            if any(abs(freq - item["frequency_hz"]) < 37_500 for item in selected):
                continue
            selected.append({
                "frequency_hz": float(freq),
                "frequency_mhz": freq / 1e6,
                "power": float(power),
                "delta": float(delta),
                "range": label,
            })
        return selected

    def _windows_native_probe_available(self):
        return bool(
            sys.platform.startswith("win")
            and _official_demod_script()
            and _find_gnuradio_python()
            and shutil.which("rtl_sdr")
            and shutil.which("tetra-rx")
        )

    def _rtl_sdr_probe_cmd(self, frequency: float, seconds: float | None = None):
        probe_seconds = max(1.0, float(seconds if seconds is not None else self.probe_seconds))
        cmd = [
            "rtl_sdr",
            "-p", str(self.ppm),
            "-g", str(_resolve_gain_value(self.gain)),
            "-f", str(int(frequency)),
            "-s", "2000000",
            "-n", str(int(2_000_000 * probe_seconds)),
        ]
        if self.device_id is not None:
            cmd.extend(["-d", str(self.device_id)])
        cmd.append("-")
        return cmd

    def _probe_frequency_sweep(self, frequency: float):
        quick_seconds = max(3.0, min(float(self.probe_seconds), 4.0))
        attempts = [
            (frequency, "normal", 0.0, quick_seconds),
            (frequency, "normal", -4_500.0, quick_seconds),
            (frequency, "normal", 4_500.0, quick_seconds),
            (frequency - 12_500, "normal", 0.0, quick_seconds),
            (frequency + 12_500, "normal", 0.0, quick_seconds),
            (frequency, "conjugate", 0.0, quick_seconds),
        ]
        best = None
        attempt_texts = []
        for probe_frequency, iq_mode, xlate_hz, seconds in attempts:
            if not self._running.is_set():
                break
            result = self._probe_frequency(
                probe_frequency,
                iq_mode=iq_mode,
                xlate_hz=xlate_hz,
                probe_seconds=seconds,
            )
            attempt_texts.append(
                f"{probe_frequency/1e6:.4f} MHz/{iq_mode}/{xlate_hz:+.0f} Hz: "
                f"{result.get('status')}"
            )
            result["probe_frequency_hz"] = probe_frequency
            result["iq_mode"] = iq_mode
            result["xlate_hz"] = xlate_hz
            if result.get("confirmed"):
                result["details"] = (
                    f"{result.get('details', '')}; Prüfmitte "
                    f"{probe_frequency/1e6:.4f} MHz, IQ {iq_mode}, "
                    f"Kanalversatz {xlate_hz:+.0f} Hz"
                )
                return result
            if result.get("status") in ("Fehler", "nicht geprüft", "abgebrochen"):
                return result
            if best is None or result.get("bits_size", 0) > best.get("bits_size", 0):
                best = result

        if best is None:
            return {
                "status": "abgebrochen",
                "details": "Signalsuche wurde gestoppt",
                "audio": "-",
                "lines": [],
                "bits_size": 0,
            }
        best = dict(best)
        best["details"] = (
            f"{best.get('details', 'keine gültigen TETRA-Bursts')}; "
            "geprüft: " + " | ".join(attempt_texts)
        )
        return best

    def _probe_frequency(
        self,
        frequency: float,
        iq_mode: str = "normal",
        xlate_hz: float = 0.0,
        probe_seconds: float | None = None,
    ):
        if not self._windows_native_probe_available():
            return {
                "status": "nicht geprüft",
                "details": "Dekoderkette für die Prüfung nicht vollständig gefunden",
                "audio": "-",
                "lines": [],
                "bits_size": 0,
            }

        demod_script = _official_demod_script()
        gnuradio_python = _find_gnuradio_python()
        bits_path = None
        lines = []
        bits_size = 0
        try:
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".bits")
            bits_path = tmp.name
            tmp.close()

            with open(bits_path, "wb") as bits_out:
                conv_env = _gnuradio_env_for(gnuradio_python)
                conv_env["TETRA_IQ_MODE"] = iq_mode
                channelizer_env = _gnuradio_env_for(gnuradio_python)
                channelizer_env.update({
                    "TETRA_XLATE_HZ": str(float(xlate_hz)),
                    "TETRA_LOW_PASS": "12500",
                    "TETRA_TRANSITION": "2500",
                    "TETRA_OUT_RATE": "36000",
                })
                p1 = subprocess.Popen(
                    self._rtl_sdr_probe_cmd(frequency, seconds=probe_seconds),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    **_hidden_subprocess_kwargs(),
                )
                self._add_proc(p1)
                pconv = subprocess.Popen(
                    [gnuradio_python, "-u", "-c", _RTL_U8_TO_COMPLEX64_SCRIPT],
                    stdin=p1.stdout,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env=conv_env,
                    **_hidden_subprocess_kwargs(),
                )
                self._add_proc(pconv)
                if p1.stdout:
                    p1.stdout.close()
                pchan = subprocess.Popen(
                    [gnuradio_python, "-u", "-c", _TETRA_CHANNELIZER_SCRIPT],
                    stdin=pconv.stdout,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env=channelizer_env,
                    **_hidden_subprocess_kwargs(),
                )
                self._add_proc(pchan)
                if pconv.stdout:
                    pconv.stdout.close()
                p2 = subprocess.Popen(
                    [gnuradio_python, demod_script],
                    stdin=pchan.stdout,
                    stdout=bits_out,
                    stderr=subprocess.DEVNULL,
                    env=_gnuradio_env_for(gnuradio_python),
                    **_hidden_subprocess_kwargs(),
                )
                self._add_proc(p2)
                if pchan.stdout:
                    pchan.stdout.close()

                active_seconds = max(1.0, float(probe_seconds or self.probe_seconds))
                deadline = time.time() + max(5, active_seconds + 5)
                while self._running.is_set() and time.time() < deadline:
                    if p2.poll() is not None:
                        break
                    time.sleep(0.1)
                self._terminate_processes()

            if not self._running.is_set():
                return {
                    "status": "abgebrochen",
                    "details": "Signalsuche wurde gestoppt",
                    "audio": "-",
                    "lines": [],
                    "bits_size": bits_size,
                }

            bits_size = os.path.getsize(bits_path)
            if bits_size == 0:
                return {
                    "confirmed": False,
                    "status": "Fehler",
                    "details": (
                        "keine IQ-/Demodulationsdaten; RTL-SDR vermutlich belegt "
                        "oder Treiberzugriff blockiert"
                    ),
                    "audio": "-",
                    "lines": [],
                    "bits_size": bits_size,
                }
            if bits_size >= 4096:
                p3 = subprocess.Popen(
                    ["tetra-rx", bits_path],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    **_hidden_subprocess_kwargs(),
                )
                self._add_proc(p3)
                try:
                    out, _ = p3.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    self._terminate_processes()
                    out = ""
                lines = [
                    line.strip()
                    for line in geprüfte_decoderzeilen(out.splitlines())
                    if line.strip() and line.strip() != "EOF"
                ][:300]
                self._terminate_processes()

            result = _classify_tetra_lines(lines, bits_size)
            result["lines"] = lines
            result["bits_size"] = bits_size
            return result
        except Exception as exc:
            self._terminate_processes()
            return {
                "status": "Fehler",
                "details": f"Prüfung fehlgeschlagen: {exc}",
                "audio": "-",
                "lines": lines,
                "bits_size": bits_size,
            }
        finally:
            if bits_path:
                try:
                    os.remove(bits_path)
                except OSError:
                    pass


class AudioPlayer(QtCore.QObject):
    """Empfängt Audio von rtl_fm und spielt es über PyAudio ab."""

    def __init__(self, device: str, ppm: int = 0, gain=None, parent=None):
        super().__init__(parent)
        self.device = device
        self.device_id = None
        self.ppm = ppm
        self.gain = gain
        self._process = None
        self._stream = None
        self._audio_thread = None
        self._stop_requested = threading.Event()
        self._state_lock = threading.RLock()
        self._pa = None
        self.agc_level = 10000
        self.activity_threshold = 1000
        self.record_file = None
        self.record_last = 0
        self.record_enabled = False

    def start(self, frequency):
        self.stop()
        with self._state_lock:
            alter_thread = self._audio_thread
        if alter_thread and alter_thread.is_alive():
            logger.warning(
                "Audiowiedergabe wird nicht neu gestartet, weil der alte Thread "
                "noch beendet wird."
            )
            return
        self._stop_requested.clear()
        gain_value = _resolve_gain_value(self.gain)
        cmd = [
            "rtl_fm",
            "-p", str(self.ppm),
            "-g", str(gain_value),
            "-f", str(int(frequency)),
            "-s", "48000",
            "-"
        ]
        if self.device_id is not None:
            cmd.extend(["-d", str(self.device_id)])
        try:
            process = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL,
                                       **_hidden_subprocess_kwargs())
        except (FileNotFoundError, OSError) as exc:
            logger.warning("rtl_fm konnte nicht gestartet werden: %s", exc)
            return

        try:
            if self._pa is None:
                self._pa = pyaudio.PyAudio()
            stream = self._pa.open(format=pyaudio.paInt16,
                                   channels=1,
                                   rate=48000,
                                   output=True,
                                   frames_per_buffer=1024)
        except Exception as exc:
            logger.warning("Audiowiedergabe konnte nicht gestartet werden: %s", exc)
            process.terminate()
            try:
                process.wait(timeout=1)
            except Exception:
                pass
            return

        thread = threading.Thread(target=self._play,
                                  args=(process, stream),
                                  daemon=True)
        with self._state_lock:
            self._process = process
            self._stream = stream
            self._audio_thread = thread
        thread.start()

    def stop(self):
        self._stop_requested.set()
        with self._state_lock:
            process = self._process
            thread = self._audio_thread

        if process and process.poll() is None:
            process.terminate()

        if thread and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=2)

        with self._state_lock:
            if self._process is process:
                self._process = None
            if self._audio_thread is thread and (not thread or not thread.is_alive()):
                self._audio_thread = None

        if not thread or not thread.is_alive():
            self._close_recording()

    def _play(self, process, stream):
        if not process or not process.stdout:
            return
        try:
            while not self._stop_requested.is_set():
                data = process.stdout.read(2048)
                if not data:
                    break
                try:
                    audio = np.frombuffer(data, dtype=np.int16)
                except ValueError:
                    continue
                if audio.size == 0:
                    continue
                # AGC anwenden
                level = np.max(np.abs(audio))
                if level > 0:
                    gain = self.agc_level / level
                    audio = (audio * gain).astype(np.int16)
                hat_aktivitaet = np.max(np.abs(audio)) > self.activity_threshold
                if hat_aktivitaet:
                    parent = self.parent()
                    if parent is not None:
                        QtCore.QMetaObject.invokeMethod(
                            parent, "notify_activity", QtCore.Qt.QueuedConnection
                        )
                    if self.record_enabled:
                        self._start_recording()
                self._write_recording(audio)
                stream.write(audio.tobytes())
        except Exception as exc:
            if not self._stop_requested.is_set():
                logger.warning("Audiowiedergabe wurde beendet: %s", exc)
        finally:
            self._stop_requested.set()
            self._close_stream(stream)
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=1)
            except Exception:
                pass
            self._close_recording()
            with self._state_lock:
                if self._process is process:
                    self._process = None
                if self._stream is stream:
                    self._stream = None
                if self._audio_thread is threading.current_thread():
                    self._audio_thread = None

    def _close_stream(self, stream):
        try:
            if stream.is_active():
                stream.stop_stream()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass

    def _close_recording(self):
        if self.record_file:
            try:
                self.record_file.close()
            finally:
                self.record_file = None

    def _start_recording(self):
        if self.record_file:
            self.record_last = time.time()
            return
        path = os.path.expanduser("~/TetraRecordings")
        os.makedirs(path, exist_ok=True)
        self.record_file = Aufnahme(path, "rec", 48000, getattr(self, "regeln", {}))
        self.record_last = time.time()

    def _write_recording(self, audio):
        if self.record_file:
            self.record_file.writeframes(audio.tobytes())
            if time.time() - self.record_last > 2:
                self.record_file.close()
                self.record_file = None


class LEDIndicator(QtWidgets.QFrame):
    """Einfaches LED-Anzeige-Widget mit Farbe."""

    def __init__(self, size=20, parent=None):
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self.set_color("green")

    def set_color(self, color: str):
        self.setStyleSheet(
            f"background-color: {color}; border-radius: {self._size // 2}px;"
        )


class SortierbarerTabellenEintrag(QtWidgets.QTableWidgetItem):
    """Tabelleneintrag, der numerische UserRole-Werte korrekt sortiert."""

    def __lt__(self, other):
        links = self.data(QtCore.Qt.UserRole)
        rechts = other.data(QtCore.Qt.UserRole) if other is not None else None
        if links is not None and rechts is not None:
            try:
                return float(links) < float(rechts)
            except (TypeError, ValueError):
                pass
        return super().__lt__(other)


class DecodedAudioPlayer(QtCore.QObject):
    """Spielt dekodierte TETRA-Audioframes über PyAudio ab."""
    BLOCK_MS = 40 if sys.platform == "win32" else 20

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pa = None
        self._stream = None
        self.record = False
        self._wav = None
        self.puffer = Audiopuffer()
        self.lautstärke = 100

    def _ausgabepegel(self, block):
        """Nur die Kopie für den Lautsprecher ändern."""
        prozent = self.lautstärke
        if prozent == 100:
            return block
        if not prozent:
            return bytes(len(block))
        werte = np.frombuffer(block, dtype=np.int16)
        return np.rint(werte * (prozent / 100)).astype(np.int16).tobytes()

    def start(self, record: bool = False, mischer=None):
        try:
            self.stop()
            self.record = record
            if self._pa is None:
                self._pa = pyaudio.PyAudio()
            self.puffer = mischer.puffer[0] if mischer else Audiopuffer(getattr(self, "reserve_ms", 0))
            puffer = mischer or self.puffer

            def ausgeben(eingang, anzahl, zeit, status):
                # PortAudio ruft diese Funktion im eigenen Audiothread auf.
                block = puffer.wiedergabe(anzahl, status & pyaudio.paOutputUnderflow)
                return self._ausgabepegel(block), pyaudio.paContinue

            self._stream = self._pa.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=8000,
                output=True,
                frames_per_buffer=8 * self.BLOCK_MS,
                stream_callback=ausgeben,
            )
            if record:
                self.aufnahme_starten()
            return True
        except Exception as exc:
            logger.warning("Dekodierte Audiowiedergabe konnte nicht starten: %s", exc)
            self.stop()
            return False

    def aufnahme_starten(self):
        if self._wav is None:
            path = os.path.expanduser("~/TetraVoice")
            os.makedirs(path, exist_ok=True)
            self._wav = Aufnahme(path, "voice", 8000, getattr(self, "regeln", {}))
            self.puffer.aufnahmedaten(True)

    def aufnahme_sichern(self, ende=False):
        if self._wav is None:
            return
        daten = self.puffer.aufnahmedaten(not ende)
        try:
            if daten:
                self._wav.writeframes(daten)
        finally:
            if ende:
                datei, self._wav = self._wav, None
                datei.close()

    def stop(self):
        if self._stream:
            try:
                self._stream.stop_stream()
            except Exception:
                pass
            try:
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._wav:
            try:
                self.aufnahme_sichern(ende=True)
            except Exception:
                logger.exception("MP3-Abschluss fehlgeschlagen")

    def process(self, data: bytes):
        if not self._stream:
            return False
        try:
            self.puffer.einfügen(data)
            if self._wav:
                self.aufnahme_sichern()
            return True
        except Exception as exc:
            logger.warning("Dekodierte Audiowiedergabe wurde gestoppt: %s", exc)
            self.stop()
            return False


class TetraAudioBackend:
    """Verwaltet die native Codec-Kette und liefert PCM ohne dauerhafte Dateien."""

    def __init__(self, output_callback, audio_callback, audio_mode: str = "safe"):
        self.output_callback = output_callback
        self.audio_callback = audio_callback
        self.audio_mode = audio_mode or "safe"
        self.messung = Audiomessung()
        self.port = 42100 + (os.getpid() % 1000)
        self._proc = None
        self._running = threading.Event()
        self._muted = self.audio_mode != "always"
        self._status = ""
        self._threads = []
        self._lock = threading.RLock()

    @staticmethod
    def available():
        return bool(_windows_live_ordner())

    def stop(self):
        self._running.clear()
        proc = self._proc
        self._proc = None
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        for thread in self._threads:
            if thread.is_alive() and threading.current_thread() is not thread:
                thread.join(timeout=0.5)
        self._threads = []

    def set_clear_audio(self):
        if self.audio_mode == "off":
            return
        with self._lock:
            war_stumm = self._muted
            self._muted = False
        if war_stumm:
            self.output_callback("Audioausgabe: Wiedergabe freigegeben, warte auf Audiodaten.")

    def set_encrypted(self):
        if self.audio_mode == "always":
            return
        with self._lock:
            war_aktiv = not self._muted
            self._muted = True
            self.sprachzeit = float("-inf")
        if war_aktiv:
            self.output_callback("Audioausgabe: Verschlüsselungshinweis, PCM vorsorglich stumm.")

    def _read_pcm(self):
        proc = self._proc
        if not proc or not proc.stdout:
            return
        while self._running.is_set():
            try:
                data = proc.stdout.read(320)
            except Exception:
                break
            if not data:
                if proc.poll() is not None:
                    break
                time.sleep(0.02)
                continue
            self.messung.eingang("WINDOWS", time.monotonic())
            with self._lock:
                stumm = self._muted
            if not stumm:
                self.audio_callback(data)


def _windows_live_ordner():
    """Nur eigene Programmverzeichnisse für die zusammengehörigen Decoder verwenden."""
    if sys.platform != "win32":
        return None
    basis = PROJECT_ROOT if getattr(sys, "frozen", False) else os.path.join(PROJECT_ROOT, "installer_payload")
    ordner = os.path.join(basis, "windows-live")
    if all(os.path.isfile(os.path.join(ordner, name))
           for name in ("tetra-live.exe", "cwin.exe", "swin.exe")):
        return ordner
    return None


class WindowsLiveAudio(TetraAudioBackend):
    """Gemeinsamer Status- und Rahmenstrom, zwei Windows-Pipes für den Sprachcodec."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ordner = _windows_live_ordner()
        self.audio_mode = "off" if self.audio_mode == "off" else "safe"
        self.kanal = None
        self._muted = True
        self.stoppsperre = threading.Lock()
        self.sprachkanal = None
        self.fester_platz = False
        self.ausgabemarker = deque()
        self.letzter_burst = None
        self.vollrahmen = self.teilrahmen = self.fremdrahmen = 0
        self.taktwerte = None
        self.taktzeit = -100
        self.sprachzeit = float("-inf")
        self.doppelabstände = self.dreifachabstände = 0
        self.platzzeiten = [-100] * 4

    def tetra_rx_command(self):
        return [os.path.join(self.ordner, "tetra-live.exe")]

    def start(self):
        try:
            self.kanal = subprocess.Popen(
                [os.path.join(self.ordner, "cwin.exe")], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                **_hidden_subprocess_kwargs())
            self._proc = subprocess.Popen(
                [os.path.join(self.ordner, "swin.exe")], stdin=self.kanal.stdout,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **_hidden_subprocess_kwargs())
            self.kanal.stdout.close()
            self._running.set()
            self._threads = [threading.Thread(target=self._read_pcm, daemon=True)]
            self._threads[0].start()
            return True
        except OSError as fehler:
            self.stop()
            self.output_callback(f"Windows-Sprachdecoder konnte nicht starten · {fehler}")
            return False

    def rahmen(self, text):
        if text.startswith("TD-TAKT "):
            if re.fullmatch(r"TD-TAKT \d{1,3} \d{1,3} \d{1,3} \d{1,3}", text):
                self.taktwerte = tuple(map(int, text.split()[1:]))
                self.taktzeit = time.monotonic()
            return True
        if not text.startswith("TD-RAHMEN "):
            return False
        treffer = re.fullmatch(r"TD-RAHMEN (\d{1,20}) ([1-4]) (\d{1,2}) ([01]{216}|[01]{432})", text)
        if not treffer:
            return True
        nummer, schlitz, nutzung = map(int, treffer.groups()[:3])
        if not 4 <= nutzung <= 63:
            return True
        self.platzzeiten[schlitz-1] = time.monotonic()
        bits = treffer[4]
        with self._lock:
            if self._muted or not self._running.is_set():
                return True
            # Bei parallelen Gesprächen bleibt ein Sprachdecoder auf einem Kanal.
            # Zwei fehlende Wiederholungen einschließlich Steuerrahmen tolerieren.
            abstand = nummer - self.letzter_burst if self.letzter_burst is not None else None
            wechsel = self.sprachkanal != (schlitz, nutzung)
            if abstand is not None and (abstand <= 0 or (wechsel and not self.fester_platz and abstand <= 12)):
                self.fremdrahmen += 1
                return True
            neu = abstand is not None and (wechsel or abstand > 12)
            self.sprachkanal = (schlitz, nutzung)
            if self.fester_platz:
                # Der Windows-Codec liefert je Rahmen drei 20-ms-Blöcke.
                self.ausgabemarker.extend([nutzung] * 3)
            # Ein doppelter Abstand kann auch durch den Steuerrahmen entstehen.
            if not wechsel:
                self.doppelabstände += int(abstand == 8)
                self.dreifachabstände += int(abstand == 12)
            self.sprachzeit = time.monotonic()
            self.letzter_burst = nummer
            kanal = self.kanal
        self.messung.eingang("FUNK", time.monotonic())
        # ETSI-Eingabe mit sechs Kennwörtern und 432 vorzeichenbehafteten Werten.
        import struct
        block = [0] * 690
        for i in range(6):
            block[115 * i] = 0x6B21 + i
        teil = len(bits) == 216
        if teil:
            self.teilrahmen += 1
        else:
            self.vollrahmen += 1
        # Erste Hälfte mit Signalisierung bleibt leer. Der Codec setzt dafür BFI.
        block[689] = 0x5440 | int(teil) | (int(neu) << 1)
        for i, bit in enumerate(bits, start=216 if teil else 0):
            block[1 + i + i // 114] = -127 if bit == "1" else 127
        if kanal.stdin.write(struct.pack("<690h", *block)) != 1380:
            raise OSError("Unvollständiger Sprachrahmen")
        return True

    def stop(self):
        with self.stoppsperre:
            self._running.clear()
            kanal, self.kanal = self.kanal, None
            sprache = self._proc
            super().stop()
            if kanal:
                if kanal.poll() is None:
                    kanal.kill()
                kanal.wait(timeout=2)
                kanal.stdin.close()
                kanal.stdout.close()
            if sprache:
                sprache.stdout.close()


class TetraDecoder(QtCore.QObject):
    """Startet osmocom-tetra-Werkzeuge und liefert dekodierte Ausgabe."""

    output = QtCore.pyqtSignal(str)
    meldung = QtCore.pyqtSignal(str)
    audio = QtCore.pyqtSignal(bytes)
    encrypted = QtCore.pyqtSignal()
    pegel = QtCore.pyqtSignal(float)
    kanalspektrum = QtCore.pyqtSignal(int, object)
    spektrum_aktiv = False
    finished = QtCore.pyqtSignal()

    def __init__(self, ppm: int = 0, parent=None):
        super().__init__(parent)
        self.empfangsqualität = Empfangsqualität()
        self.mischer = None
        self.platzverlauf = None
        self.direktton = False
        self.direktpuffer = None
        self.audiomessung = Audiomessung()
        self.ppm = ppm
        self.gain = "max"
        self.device_id = None
        self._thread = None
        self._running = threading.Event()
        self._procs = []
        self._audio_thread = None
        self._audio_path = None
        self._audio_mode = None
        self._live_audio_backend = None
        self.audio_requested = False
        self.requested_audio_mode = "safe"
        self.tune_frequency_hz = None
        self.iq_mode = "normal"
        self.xlate_hz = 0.0

    def audio_output_supported(self):
        return TetraAudioBackend.available() or _legacy_audio_decoder_available()

    def start(self, frequency: float):
        """Startet die Dekodierkette für die angegebene Frequenz."""
        if self._thread and self._thread.is_alive():
            return
        self._running.set()
        self._thread = threading.Thread(target=self._run, args=(frequency,), daemon=True)
        self._thread.start()

    def stop(self):
        """Stoppt die Dekodierung und beendet Kindprozesse."""
        self._running.clear()
        if self._live_audio_backend:
            self._live_audio_backend.stop()
            self._live_audio_backend = None
        self._terminate_processes()
        if (
            self._audio_thread
            and self._audio_thread.is_alive()
            and threading.current_thread() is not self._audio_thread
        ):
            self._audio_thread.join(timeout=1)
        if (
            self._thread
            and self._thread.is_alive()
            and threading.current_thread() is not self._thread
        ):
            self._thread.join(timeout=1)
        self._thread = None
        self._audio_thread = None
        self._cleanup_audio_file()

    def _cleanup_audio_file(self):
        if self._audio_path:
            try:
                os.remove(self._audio_path)
            except OSError:
                pass
            self._audio_path = None
            self._audio_mode = None

    def _terminate_processes(self):
        for proc in self._procs:
            if proc and proc.poll() is None:
                proc.terminate()
        for proc in self._procs:
            if not proc:
                continue
            try:
                proc.wait(timeout=1)
            except Exception:
                pass
        self._procs = []

    def _rtl_sdr_cmd(self, frequency: float, *, live_audio=False):
        tune_frequency = self.tune_frequency_hz or frequency
        cmd = [
            "rtl_sdr",
            "-p", str(self.ppm),
            "-g", str(_resolve_gain_value(self.gain)),
            "-f", str(int(tune_frequency)),
            "-s", "2000000",
        ]
        if live_audio:
            cmd.extend(["-b", str(_LIVE_IQ_BLOCK)])
        if self.device_id is not None:
            cmd.extend(["-d", str(self.device_id)])
        cmd.append("-")
        return cmd

    def _windows_native_batch_available(self):
        return bool(
            sys.platform.startswith("win")
            and _official_demod_script()
            and _find_gnuradio_python()
            and shutil.which("rtl_sdr")
            and shutil.which("tetra-rx")
        )

    def _windows_audio_pipeline_available(self):
        return bool(
            sys.platform.startswith("win")
            and _official_demod_script()
            and _find_gnuradio_python()
            and shutil.which("rtl_sdr")
            and TetraAudioBackend.available()
        )

    def _qualität_lesen(self, demodulator):
        with demodulator.stderr as strom:
            for zeile in strom:
                if self._running.is_set():
                    self.empfangsqualität.symbolwerte(zeile)

    def _pegel_lesen(self, kanal):
        with kanal.stderr as strom:
            for zeile in strom:
                if self._running.is_set() and re.fullmatch(rb"PEGEL -?\d+\.\d+", zeile.strip()):
                    self.pegel.emit(float(zeile.split()[1]))
                elif self._running.is_set() and zeile.startswith(b"FFT "):
                    try:
                        _, rate, *werte = zeile.split()
                        if len(werte) == 256 and 0 < int(rate) <= 2000000:
                            self.kanalspektrum.emit(int(rate), np.array(werte, dtype=float))
                    except ValueError:
                        continue

    def _kanalfilter(self, python, quelle, umgebung):
        kanal = subprocess.Popen(
            [python, "-u", "-c", _TETRA_CHANNELIZER_SCRIPT],
            stdin=quelle, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**umgebung, "TETRA_PEGEL": "1", "TETRA_SPEKTRUM": str(int(self.spektrum_aktiv))}, **_hidden_subprocess_kwargs())
        self._procs.append(kanal)
        threading.Thread(target=self._pegel_lesen, args=(kanal,), daemon=True).start()
        return kanal

    def _pcm_weitergeben(self, daten):
        # Der Codec-Thread befüllt den Puffer unabhängig vom Qt-Ereignisstrom.
        # Beim Kanalwechsel gehört ein bereits gelesener Verweis nur zum alten Stream.
        if self.direktton:
            puffer = self.direktpuffer
            if puffer is None:
                return
            puffer.einfügen(daten)
            ziel = getattr(self, "auto_mp3", None)
            if ziel is not None and puffer is self.direktpuffer:
                quelle = self._live_audio_backend
                if isinstance(quelle, WindowsLiveAudio):
                    with quelle._lock:
                        if (quelle.audio_mode == "safe" and quelle._running.is_set()
                                and not quelle._muted and quelle.sprachkanal is not None
                                and 0 <= time.monotonic() - quelle.sprachzeit <= .25):
                            ziel.einfügen(daten, quelle.sprachkanal)
            return
        self.audio.emit(daten)

    def _run_windows_audio_pipeline(self, frequency: float):
        demod_script = _official_demod_script()
        gnuradio_python = _find_gnuradio_python()
        modus = "safe" if self.audio_requested else "off"
        if self.direktton:
            backend = ZeitschlitzDecoder(WindowsLiveAudio, self.meldung.emit,
                                         lambda: self.mischer, modus)
            backend.verlauf = self.platzverlauf
        else:
            backend = WindowsLiveAudio(self.meldung.emit, self._pcm_weitergeben, modus)
            backend.messung = self.audiomessung
        if not demod_script or not gnuradio_python or not backend.start():
            self.meldung.emit("Audioausgabe: Live-Backend konnte nicht gestartet werden.")
            return

        self._live_audio_backend = backend
        tetra_rx_cmd = backend.tetra_rx_command()
        if not tetra_rx_cmd:
            self.meldung.emit("Audioausgabe: Windows-Decoder für Audio fehlt.")
            backend.stop()
            self._live_audio_backend = None
            return

        self.meldung.emit(
            "Windows-Liveempfang · Kanalfilter → Demodulation → Funkdecoder → Sprachcodec"
        )
        try:
            conv_env = _gnuradio_env_for(gnuradio_python)
            conv_env["TETRA_IQ_MODE"] = str(self.iq_mode or "normal")
            conv_env["TETRA_IQ_BLOCK"] = str(_LIVE_IQ_BLOCK)
            channelizer_env = _gnuradio_env_for(gnuradio_python)
            channelizer_env.update({
                "TETRA_XLATE_HZ": str(float(self.xlate_hz or 0.0)),
                "TETRA_LOW_PASS": "12500",
                "TETRA_TRANSITION": "2500",
                "TETRA_OUT_RATE": "36000",
            })
            p1 = subprocess.Popen(
                self._rtl_sdr_cmd(frequency, live_audio=True),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **_hidden_subprocess_kwargs(),
            )
            self._procs.append(p1)
            pconv = subprocess.Popen(
                [gnuradio_python, "-u", "-c", _RTL_U8_TO_COMPLEX64_SCRIPT],
                stdin=p1.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=conv_env,
                **_hidden_subprocess_kwargs(),
            )
            self._procs.append(pconv)
            if p1.stdout:
                p1.stdout.close()
            pchan = self._kanalfilter(gnuradio_python, pconv.stdout, channelizer_env)
            if pconv.stdout:
                pconv.stdout.close()
            analyse = os.path.join(PROJECT_ROOT, "scripts", "signalqualitaet.py")
            p2 = subprocess.Popen(
                [gnuradio_python, analyse, demod_script],
                stdin=pchan.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=_gnuradio_env_for(gnuradio_python),
                **_hidden_subprocess_kwargs(),
            )
            self._procs.append(p2)
            threading.Thread(target=self._qualität_lesen, args=(p2,), daemon=True).start()
            if pchan.stdout:
                pchan.stdout.close()
            p3 = subprocess.Popen(
                tetra_rx_cmd,
                stdin=p2.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                **_hidden_subprocess_kwargs(),
            )
            self._procs.append(p3)
            if p2.stdout:
                p2.stdout.close()

            if p3.stdout:
                gesperrt = False
                for line in geprüfte_decoderzeilen(p3.stdout):
                    if not self._running.is_set():
                        break
                    txt = line.strip()
                    if not txt or txt == "EOF":
                        continue
                    if self.platzverlauf:
                        self.platzverlauf.erfassen(txt)
                    if backend.rahmen(txt):
                        continue
                    self.empfangsqualität.erfassen(txt)
                    schutz = _tetra_line_indicates_encryption(txt)
                    if isinstance(backend, ZeitschlitzDecoder) and backend.ressourcen(txt, schutz):
                        continue
                    if schutz:
                        gesperrt = True
                        backend.set_encrypted()
                        if not isinstance(backend, ZeitschlitzDecoder):
                            self.encrypted.emit()
                    elif isinstance(backend, ZeitschlitzDecoder) and gesperrt and txt.startswith("TMB-SAP SYNC") and "CRC=1" in txt and re.search(r"\bAir encryption:\s*0\b",txt,re.I):
                        backend.netzschutz = False
                        gesperrt = False
                    elif not gesperrt and re.search(r"\bAir encryption:\s*0\b", txt, re.I) and "CRC=0" not in txt:
                        backend.set_clear_audio()
                    if _decoder_line_for_ui(txt):
                        self.output.emit(txt)

                    if any(proc.poll() is not None for proc in (p1, pconv, pchan, p2)):
                        break
        except Exception as exc:
            self.meldung.emit(f"Audiofähige TETRA-Dekodierung fehlgeschlagen: {exc}")
        finally:
            backend.stop()
            self._live_audio_backend = None

    def _official_pipeline(self, frequency: float):
        demod_script = _official_demod_script()
        if sys.platform.startswith("win"):
            return None

        gnuradio_python = _find_gnuradio_python()
        if (
            not demod_script
            or not gnuradio_python
            or not shutil.which("rtl_sdr")
            or not shutil.which("tetra-rx")
        ):
            return None

        return [
            self._rtl_sdr_cmd(frequency),
            [gnuradio_python, demod_script],
            ["tetra-rx", "/dev/stdin"],
        ]

    def _run_windows_native_batches(self, frequency: float):
        demod_script = _official_demod_script()
        gnuradio_python = _find_gnuradio_python()
        if not demod_script or not gnuradio_python:
            self.meldung.emit("GNU Radio/simdemod3.py nicht verfügbar")
            return

        self.meldung.emit(
            "Nutze Windows-kompatible Osmocom-TETRA Pipeline "
            "(rtl_sdr -> u8/complex64-Konverter -> 25-kHz-Kanalfilter -> "
            "simdemod3.py -> tetra-rx)."
        )
        self.meldung.emit(
            "Audioausgabe: mit der aktuellen Windows-Osmocom-Pipeline nicht verfügbar; "
            "Steuerdaten, Netzinfos und Sprechgruppen/Adressen werden dekodiert."
        )
        batch_seconds = 8
        max_ui_lines = 45
        max_blocks = 3
        block_count = 0
        letzter_audio_hinweis = None
        while self._running.is_set() and block_count < max_blocks:
            block_count += 1
            bits_path = None
            try:
                tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".bits")
                bits_path = tmp.name
                tmp.close()

                with open(bits_path, "wb") as bits_out:
                    conv_env = _gnuradio_env_for(gnuradio_python)
                    conv_env["TETRA_IQ_MODE"] = str(self.iq_mode or "normal")
                    channelizer_env = _gnuradio_env_for(gnuradio_python)
                    channelizer_env.update({
                        "TETRA_XLATE_HZ": str(float(self.xlate_hz or 0.0)),
                        "TETRA_LOW_PASS": "12500",
                        "TETRA_TRANSITION": "2500",
                        "TETRA_OUT_RATE": "36000",
                    })
                    p1 = subprocess.Popen(
                        self._rtl_sdr_cmd(frequency),
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        **_hidden_subprocess_kwargs(),
                    )
                    self._procs.append(p1)
                    pconv = subprocess.Popen(
                        [gnuradio_python, "-u", "-c", _RTL_U8_TO_COMPLEX64_SCRIPT],
                        stdin=p1.stdout,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        env=conv_env,
                        **_hidden_subprocess_kwargs(),
                    )
                    self._procs.append(pconv)
                    if p1.stdout:
                        p1.stdout.close()
                    pchan = self._kanalfilter(gnuradio_python, pconv.stdout, channelizer_env)
                    if pconv.stdout:
                        pconv.stdout.close()
                    p2 = subprocess.Popen(
                        [gnuradio_python, demod_script],
                        stdin=pchan.stdout,
                        stdout=bits_out,
                        stderr=subprocess.DEVNULL,
                        **_hidden_subprocess_kwargs(),
                    )
                    self._procs.append(p2)
                    if pchan.stdout:
                        pchan.stdout.close()

                    deadline = time.time() + batch_seconds
                    while self._running.is_set() and time.time() < deadline:
                        if any(proc.poll() is not None for proc in (p1, pconv, pchan, p2)):
                            break
                        time.sleep(0.1)

                    self._terminate_processes()

                if not self._running.is_set():
                    break
                bits_size = os.path.getsize(bits_path)
                if bits_size < 4096:
                    self.meldung.emit(
                        f"Zu wenige Demodulationsbits empfangen ({bits_size} Byte)."
                    )
                    continue

                p3 = subprocess.Popen(
                    ["tetra-rx", bits_path],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    **_hidden_subprocess_kwargs(),
                )
                self._procs.append(p3)
                try:
                    out, _ = p3.communicate(timeout=max(8, batch_seconds + 5))
                except subprocess.TimeoutExpired:
                    self.meldung.emit(
                        "Decoderblock wurde begrenzt, damit die Oberfläche bedienbar bleibt."
                    )
                    self._terminate_processes()
                    try:
                        out, _ = p3.communicate(timeout=2)
                    except Exception:
                        out = ""
                finally:
                    self._terminate_processes()

                lines = [
                    line.strip()
                    for line in geprüfte_decoderzeilen((out or "").splitlines())
                    if line.strip() and line.strip() != "EOF"
                ]
                dekodiert = bool(lines)
                if any(_tetra_line_indicates_encryption(line) for line in lines):
                    self.encrypted.emit()

                audio_hinweis = _audio_hinweis_aus_tetra_zeilen(lines, bits_size)
                if audio_hinweis and audio_hinweis != letzter_audio_hinweis:
                    self.meldung.emit(audio_hinweis)
                    letzter_audio_hinweis = audio_hinweis

                for zeile in lines:
                    self.empfangsqualität.erfassen(zeile)
                sichtbare_zeilen = _wichtige_decoder_zeilen(lines, limit=max_ui_lines)
                for txt in sichtbare_zeilen:
                    if not self._running.is_set():
                        break
                    self.output.emit(txt)
                if dekodiert and not sichtbare_zeilen:
                    self.meldung.emit(
                        "TETRA-Daten empfangen; Rohdaten ohne neue Netz-, "
                        "Sprechgruppen- oder Audioinfos wurden ausgeblendet."
                    )
                elif len(sichtbare_zeilen) >= max_ui_lines:
                    self.meldung.emit(
                        "Weitere Decoderzeilen in diesem Block wurden ausgeblendet, "
                        "damit die Oberfläche reaktionsfähig bleibt."
                    )
                if not dekodiert:
                    self.meldung.emit(
                        "Keine gültigen TETRA-Bursts in diesem Zeitfenster dekodiert."
                    )
            except Exception as exc:
                self.meldung.emit(f"Windows-TETRA-Dekodierung fehlgeschlagen: {exc}")
                self._terminate_processes()
            finally:
                if bits_path:
                    try:
                        os.remove(bits_path)
                    except OSError:
                        pass
        if self._running.is_set():
            self.meldung.emit(
                "Windows-Dekodierlauf beendet; weitere Blöcke können bei Bedarf "
                "erneut gestartet werden."
            )

    def _legacy_pipeline(self, frequency: float, audio_enabled: bool):
        receiver_cmd = ["receiver1", "-f", str(int(frequency)), "-p", str(self.ppm)]
        if self.device_id is not None:
            receiver_cmd.extend(["-d", str(self.device_id)])

        if shutil.which("demod_float"):
            demod_cmd = ["demod_float"]
        elif shutil.which("float_to_bits"):
            demod_cmd = ["float_to_bits"]
        else:
            demod_cmd = ["demod_float"]

        return [
            receiver_cmd,
            demod_cmd,
            ["tetra-rx"] + (["-a", self._audio_path] if audio_enabled else []),
        ]

    def _ensure_audio_output(self):
        if not sys.platform.startswith("win") and hasattr(os, "mkfifo"):
            self._audio_path = os.path.join(
                tempfile.gettempdir(), f"tetra_audio_fifo_{os.getpid()}"
            )
            if os.path.exists(self._audio_path):
                os.remove(self._audio_path)
            os.mkfifo(self._audio_path)
            self._audio_mode = "fifo"
        else:
            tmp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".raw")
            self._audio_path = tmp_file.name
            tmp_file.close()
            self._audio_mode = "file"
        self.meldung.emit(
            f"Audioausgabe aktiviert ({self._audio_mode}), Pfad: {self._audio_path}"
        )

    def _run(self, frequency: float):
        self._procs = []
        self._audio_thread = None
        p3 = None
        try:
            if (self.audio_requested or _windows_live_ordner()) and self._windows_audio_pipeline_available():
                self._run_windows_audio_pipeline(frequency)
                return

            if self._windows_native_batch_available():
                self._run_windows_native_batches(frequency)
                return

            cmds = self._official_pipeline(frequency)
            audio_enabled = False
            if cmds:
                self.meldung.emit(
                    "Nutze offizielle Osmocom-TETRA Pipeline "
                    "(rtl_sdr -> simdemod3.py -> tetra-rx)."
                )
            else:
                audio_enabled = _legacy_audio_decoder_available()
                if audio_enabled:
                    self._ensure_audio_output()
                else:
                    self.meldung.emit(
                        "Audioausgabe: nicht verfügbar, weil kein audiofähiger "
                        "Legacy-Decoder gefunden wurde."
                    )
                cmds = self._legacy_pipeline(frequency, audio_enabled)

            # Prüfen, ob alle Befehle vor dem Start vorhanden sind
            for cmd in cmds:
                if not shutil.which(cmd[0]):
                    self.meldung.emit(f"{cmd[0]} nicht im PATH gefunden")
                    self._running.clear()
                    self.finished.emit()
                    return
            p1 = subprocess.Popen(
                cmds[0],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **_hidden_subprocess_kwargs(),
            )
            self._procs.append(p1)
            p2 = subprocess.Popen(
                cmds[1],
                stdin=p1.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **_hidden_subprocess_kwargs(),
            )
            self._procs.append(p2)
            p1.stdout.close()
            p3 = subprocess.Popen(
                cmds[2],
                stdin=p2.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                **_hidden_subprocess_kwargs(),
            )
            p2.stdout.close()
            self._procs.append(p3)
            if audio_enabled:
                self._audio_thread = threading.Thread(target=self._read_audio, daemon=True)
                self._audio_thread.start()

            if p3 and p3.stdout:
                for line in geprüfte_decoderzeilen(p3.stdout):
                    if not self._running.is_set():
                        break
                    txt = line.rstrip()
                    self.empfangsqualität.erfassen(txt)
                    self.output.emit(txt)
                    if _tetra_line_indicates_encryption(txt):
                        self.encrypted.emit()
        except Exception as exc:
            self.meldung.emit(f"Decoder konnte nicht gestartet werden: {exc}")
        finally:
            self._running.clear()
            if self._live_audio_backend:
                self._live_audio_backend.stop()
                self._live_audio_backend = None
            self._terminate_processes()
            if (
                self._audio_thread
                and self._audio_thread.is_alive()
                and threading.current_thread() is not self._audio_thread
            ):
                self._audio_thread.join(timeout=1)
            self._audio_thread = None
            self._cleanup_audio_file()
            self.finished.emit()

    def _read_audio(self):
        try:
            while self._running.is_set():
                try:
                    if self._audio_mode == "fifo":
                        with open(self._audio_path, "rb", buffering=0) as fh:
                            while self._running.is_set():
                                data = fh.read(320)
                                if not data:
                                    time.sleep(0.05)
                                    break
                                self._pcm_weitergeben(data)
                    elif self._audio_mode == "file":
                        with open(self._audio_path, "rb", buffering=0) as fh:
                            pos = 0
                            while self._running.is_set():
                                try:
                                    size = os.path.getsize(self._audio_path)
                                except OSError:
                                    time.sleep(0.05)
                                    continue
                                if size - pos < 320:
                                    time.sleep(0.05)
                                    continue
                                fh.seek(pos)
                                data = fh.read(320)
                                pos = fh.tell()
                                if data:
                                    self._pcm_weitergeben(data)
                                else:
                                    time.sleep(0.05)
                    else:
                        time.sleep(0.05)
                except Exception:
                    time.sleep(0.05)
        finally:
            self._cleanup_audio_file()


def _zahl(wert, stellen):
    text = f"{wert:.{stellen}f}"
    return text.replace(".", ",") if aktuelle_sprache() == "de" else text


def _messwert(frequenz, pegel):
    return f"{_zahl(frequenz / 1e6, 4)} MHz    ·    {_zahl(pegel, 1)} dB"


def _diagrammfarben(achse, dunkel):
    grund, schrift, linie = (("#19232d", "#e7f0f8", "#4dcada") if dunkel
                             else ("#ffffff", "#23384b", "#0869ae"))
    achse.figure.set_facecolor(grund)
    achse.set_facecolor(grund)
    achse.tick_params(colors=schrift, labelsize=9)
    achse.xaxis.label.set_color(schrift)
    achse.yaxis.label.set_color(schrift)
    for rand in achse.spines.values():
        rand.set_color(schrift)
        rand.set_alpha(.22)
    achse.set_axisbelow(True)
    achse.grid(True, color=schrift, alpha=.12)
    return linie


class SpectrumCanvas(FigureCanvas):
    """Frequenzen bleiben intern in Hz, die Achse zeigt MHz ohne Exponenten."""

    def __init__(self, parent=None):
        self.fig = Figure(figsize=(6, 4), constrained_layout=True)
        super().__init__(self.fig)
        self.setMinimumHeight(210)
        self.gitter = self.fig.add_gridspec(2, 1, height_ratios=(3, 2))
        self.ax = self.fig.add_subplot(self.gitter[0])
        self.fall = self.fig.add_subplot(self.gitter[1], sharex=self.ax)
        self.bild = self.fall.imshow([[0]], aspect="auto", origin="lower",
                                    interpolation="nearest", cmap="inferno")
        self.markierung = self.ax.axvline(0, color="#e07228", ls="--", visible=False)
        self.optionen = {}
        self.messungen = 0
        self.messprotokoll = deque(maxlen=150)
        self.raster = np.array([])
        self.zeilen = deque(maxlen=90)
        self.mpl_connect("button_press_event", self._maus)
        self.mpl_connect("scroll_event", self._maus)
        self.ax.xaxis.set_major_locator(MaxNLocator(nbins=7, steps=[1, 2, 2.5, 5, 10], min_n_ticks=3))
        self.ax.xaxis.set_major_formatter(FuncFormatter(self._skala))
        self.ax.yaxis.set_major_formatter(FuncFormatter(lambda y, _: _zahl(y, 1)))
        self.ax.margins(x=.015, y=.24)
        self.line, = self.ax.plot([], [], lw=1.2)
        self.spitze, = self.ax.plot([], [], "o", color="#e07228", ms=5)
        self.wert = self.ax.annotate("", (0, 0), xytext=(0, 9), textcoords="offset points",
                                     color="white", fontsize=9, weight="bold",
                                     bbox=dict(boxstyle="round,pad=.35", fc="#105886", ec="none"))
        self.leer = self.ax.text(.5, .5, "", transform=self.ax.transAxes,
                                 ha="center", va="center", color="#73869b")
        self.update_spectrum([], [])

    def _skala(self, wert, _):
        breite = self.ax.get_xlim()[1] - self.ax.get_xlim()[0]
        stellen = max(1, min(6, math.ceil(math.log10(7e6 / max(breite, 1)))))
        return _zahl(wert / 1e6, stellen)

    def design(self, dunkel):
        _diagrammfarben(self.fall, dunkel)
        self.fall.grid(False)
        self.line.set_color(_diagrammfarben(self.ax, dunkel))
        self.draw_idle()

    markiert = QtCore.pyqtSignal(int)
    abstimmen = QtCore.pyqtSignal(int)
    merken = QtCore.pyqtSignal(int)

    def _maus(self, ereignis):
        if ereignis.inaxes not in (self.ax, self.fall) or ereignis.xdata is None or not len(self.raster):
            return
        x = ereignis.xdata
        if ereignis.name == "scroll_event":
            links, rechts = self.ax.get_xlim()
            faktor = .75 if ereignis.step > 0 else 1.33
            if (rechts - links) * faktor >= np.ptp(self.raster):
                self.zoom = None
            elif (rechts - links) * faktor >= 1:
                self.zoom = (x + (links-x)*faktor, x + (rechts-x)*faktor)
            self.zeichnen()
            return
        if ereignis.button == 2:
            self.zoom = None
            self.zeichnen()
            return
        if ereignis.button not in (1, 3):
            return
        index = int(np.argmin(abs(self.raster - x)))
        if ereignis.key in ("control", "ctrl") or QtWidgets.QApplication.keyboardModifiers() & QtCore.Qt.ControlModifier:
            start = max(0, index - 4)
            index = start + int(np.argmax(self.rohdaten[start:index + 5]))
        hz = round(float(self.raster[index]))
        if ereignis.button == 3:
            self.merken.emit(hz)
        elif ereignis.dblclick:
            self.abstimmen.emit(hz)
        else:
            self.markiert.emit(hz)

    def update_spectrum(self, freqs, powers):
        x, y = np.asarray(freqs, dtype=float), np.asarray(powers, dtype=float)
        gültig = np.isfinite(x) & np.isfinite(y)
        x, y = x[gültig], y[gültig]
        if not len(x) or not np.array_equal(x, self.raster):
            self.zeilen.clear()
            self.zoom = None
            self.grenzen = None
            self.geglättet = y.copy()
            self.markierung.set_visible(False)
        else:
            self.geglättet += .32 * (y - self.geglättet)
        self.raster, self.rohdaten = x, y
        if len(x):
            # Pro Bildspalte den höchsten Messwert behalten, Lücken leer lassen.
            breite = 1
            if len(x) > 1:
                schritt = max(1, np.median(np.diff(x)))
                breite = min(1600, max(len(x), round(np.ptp(x) / schritt) + 1))
            index = np.rint((x - x[0]) * (breite - 1) / max(1, np.ptp(x))).astype(int)
            zeile = np.full(breite, -np.inf, dtype=np.float32)
            np.maximum.at(zeile, index, y)
            zeile[~np.isfinite(zeile)] = np.nan
            self.zeilen.append(zeile)
            self.messungen += 1
            self.messprotokoll.append(
                f"{datetime.now():%H:%M:%S} · #{self.messungen} · {len(x)} · "
                f"{x[np.argmax(y)] / 1e6:.6f} MHz · {y.max():.2f} dB")
        self.zeichnen()

    def zeichnen(self):
        freqs = self.raster
        powers = self.geglättet if self.optionen.get("glätten") else self.rohdaten
        sichtbar = self.optionen.get("wasserfall", True) and len(freqs) > 1
        self.fall.set_visible(sichtbar)
        self.ax.set_subplotspec(self.gitter[0] if sichtbar else self.gitter[:])
        self.ax.tick_params(labelbottom=not sichtbar)
        self.fall.set_xlabel(anzeigetext("Frequenz [MHz]"))
        self.fall.set_ylabel(anzeigetext("Läufe"))
        self.ax.set_xlabel("" if sichtbar else anzeigetext("Frequenz [MHz]"))
        self.ax.set_ylabel(anzeigetext("Pegel [dB]"))
        self.leer.set_text(anzeigetext("Noch keine Messung"))
        aktiv = len(freqs) > 0
        self.leer.set_visible(not aktiv)
        self.wert.set_visible(aktiv)
        self.ax.xaxis.set_visible(aktiv)
        self.ax.yaxis.set_visible(aktiv)
        self.line.set_data(freqs, powers)
        self.spitze.set_data([], [])
        if aktiv:
            index = int(np.argmax(powers))
            x, y = freqs[index], powers[index]
            self.spitze.set_data([x], [y])
            self.wert.xy = (x, y)
            self.wert.set_text(_messwert(x, y))
            anteil = (x - freqs[0]) / max(freqs[-1] - freqs[0], 1)
            self.wert.set_ha("left" if anteil < .33 else "right" if anteil > .67 else "center")
            tief, hoch = np.percentile(powers, [10, 98])
            tiefe = tief - 4
            höhe = max(hoch + 5, y + 3, tief + 8)
            if self.optionen.get("automatik", True) or self.grenzen is None:
                self.grenzen = (tiefe, höhe + (höhe - tiefe) * .23)
            self.ax.set_ylim(*self.grenzen)
            rand = max(1, (freqs[-1] - freqs[0]) * .015)
            self.ax.set_xlim(*(self.zoom or (freqs[0]-rand, freqs[-1]+rand)))
            if sichtbar:
                self.bild.set_data(np.asarray(self.zeilen))
                self.bild.set_extent((freqs[0], freqs[-1], -len(self.zeilen), 0))
                self.bild.set_clim(*self.grenzen)
                self.fall.set_ylim(-len(self.zeilen), 0)
        self.draw_idle()


class Datentabelle(QtWidgets.QTableWidget):
    def paintEvent(self, ereignis):
        super().paintEvent(ereignis)
        if not self.rowCount():
            stift = QtGui.QPainter(self.viewport())
            stift.setPen(self.palette().color(QtGui.QPalette.PlaceholderText))
            stift.drawText(self.viewport().rect(), QtCore.Qt.AlignCenter,
                           anzeigetext("Noch keine Einträge"))
            stift.end()


class Registerseite(QtWidgets.QScrollArea):
    """Ordnet zusammengehörige Bediengruppen je nach verfügbarem Platz an."""

    def __init__(self, inhalt, gruppen):
        super().__init__()
        self.gruppen = gruppen
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setWidgetResizable(True)
        self.setWidget(inhalt)

    def resizeEvent(self, ereignis):
        super().resizeEvent(ereignis)
        self.anordnen()

    def anordnen(self):
        for leiste in self.gruppen:
            breite = sum(leiste.itemAt(i).sizeHint().width() for i in range(leiste.count()))
            schmal = self.viewport().width() < breite + 56
            leiste.setDirection(QtWidgets.QBoxLayout.TopToBottom if schmal
                                else QtWidgets.QBoxLayout.LeftToRight)


class Stickprüfung(QtCore.QThread):
    """Prüft echten Empfang und gibt den Stick anschließend wieder frei."""

    def __init__(self, index, parent):
        super().__init__(parent)
        self.index = index
        self.bereit = False
        self.ton = False
        self.stufen = []

    def run(self):
        try:
            # Unter Windows beendet rtl_sdr volle USB-Blöcke nicht immer von selbst.
            proben = 120000
            prüfung = subprocess.run(
                ["rtl_sdr", "-d", str(self.index), "-f", "425387500",
                 "-s", "2000000", "-n", str(proben), "-"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=8, **_hidden_subprocess_kwargs())
            self.bereit = prüfung.returncode == 0 and len(prüfung.stdout) >= 2 * proben
            if self.bereit:
                self.stufen = [wert for wert in _available_gain_values(self.index) if wert > 0]
                self.ton = TetraAudioBackend.available()
        except (OSError, subprocess.SubprocessError):
            self.bereit = False


def netzkennung(zeile):
    """Osmocom liefert die Kennungen im SYNC als Bitfolge und Dezimalwert."""
    if not zeile.strip().startswith("TMB-SAP SYNC ") or re.findall(r"\bCRC=(\S+)", zeile) != ["1"]:
        return None
    paar = re.search(r"\bMCC\s+([01]{10})\((\d{1,4})\)\s+MNC\s+([01]{14})\((\d{1,5})\)", zeile)
    if paar:
        werte = int(paar[2]), int(paar[4])
        if werte == (int(paar[1], 2), int(paar[3], 2)):
            return werte
    return None


def empfangskennungen(zeile):
    if "CRC=0" in zeile or _tetra_line_indicates_encryption(zeile):
        return set()
    werte = set()
    if "MCC" in zeile and "MNC" in zeile and re.search(r"MCC\s+[01]{10}\(", zeile):
        netz = netzkennung(zeile)
        return {("MCC", str(netz[0])), ("MNC", str(netz[1]))} if netz else set()
    for art, roh in re.findall(
        r"\b(GSSI|TGID|TG|talkgroup|group\s+SSI|ISSI|SSI|USSI|SMI|MCC|MNC|LAC|Cell\s*ID)"
        r"(?:\s*\+\s*(?:Event Label|Usage Marker))?[\s:=(]+(0x[0-9a-f]+|\d+)\b", zeile, re.I
    ):
        wert = int(roh, 16 if roh.lower().startswith("0x") else 10)
        if not 0 <= wert <= 0xffffff:
            continue
        art = art.upper()
        # Binärdarstellungen der Netzkennung nicht als weitere Dezimalwerte zählen.
        if (art == "MNC" and wert > 16383) or (art == "MCC" and wert > 1023):
            continue
        if art.startswith("CELL"):
            art = "Zelle"
        if art.startswith(("TG", "GROUP", "TALKGROUP")):
            art = "GSSI"
        if wert == 0xffffff and art in ("SSI", "GSSI"):
            art = "Rundruf"
        werte.add((art, str(wert)))
    return werte


class SMeter(QtWidgets.QProgressBar):
    """Kanalpegel mit sechs Dezibel je S-Stufe und Überbereich in dB."""

    def __init__(self):
        super().__init__()
        self.setRange(-120, 0)
        self.setTextVisible(False)
        self.setMinimumWidth(170)
        self.setFixedHeight(self.fontMetrics().height() + 26)
        self.setAccessibleName("S-Meter")
        self.abstand = None

    def messen(self, wert, referenz=-40.0):
        self.abstand = None if wert is None else wert - referenz
        self.setValue(self.minimum() if wert is None else max(self.minimum(), min(0, round(wert))))
        self.update()
        if wert is None:
            return "—"
        if self.abstand < -48:
            return "< S1"
        if self.abstand <= 0:
            return f"S{9 + self.abstand / 6:.1f}".replace(".", ",").removesuffix(",0")
        return f"S9 +{self.abstand:.0f} dB" if self.abstand >= 0.5 else "S9"

    def paintEvent(self, ereignis):
        stift = QtGui.QPainter(self)
        dunkel = self.palette().window().color().lightness() < 128
        normal = QtGui.QColor("#43d6b8" if dunkel else "#087d75")
        hoch = QtGui.QColor("#ff907c" if dunkel else "#bd4226")
        leer = QtGui.QColor("#435267" if dunkel else "#d7e2eb")
        links = self.fontMetrics().horizontalAdvance("+40") // 2 + 2
        breite = self.width() - 2 * links
        def punkt(db):
            return links + round((db + 54) * breite / 94)

        y = self.fontMetrics().height() + 8
        stift.fillRect(links, y, breite, 12, leer)
        if self.abstand is not None:
            ende = punkt(max(-54, min(40, self.abstand)))
            stift.fillRect(links, y, min(ende, punkt(0)) - links, 12, normal)
            if ende > punkt(0):
                stift.fillRect(punkt(0), y, ende - punkt(0), 12, hoch)
        marken = list(range(-48, 1, 6)) + [10, 20, 30, 40]
        for db in marken:
            x = punkt(db)
            stift.setPen(hoch if db > 0 else self.palette().windowText().color())
            stift.drawLine(x, y - 5, x, y - 2)
            if breite < 370 and db not in (-48, -24, 0, 20, 40):
                continue
            text = f"+{db}" if db > 0 else f"{9 + db // 6}"
            stift.drawText(x - 24, 0, 48, y - 6, QtCore.Qt.AlignCenter, text)


def _direkt_setzen(feld, text):
    feld._direktquelle = text
    feld.setText(direkttext(text))


class SDSFenster(QtWidgets.QDialog):
    """Getrennte Verläufe für alle Kurzdaten und lesbare Nachrichten."""

    def __init__(self, eltern, leiste):
        super().__init__(eltern)
        self.verläufe = [deque(maxlen=1500), deque(maxlen=1500)]
        self.hinweise = ("Noch keine SDS-Nachrichten", "Noch keine lesbaren Textnachrichten")
        self.resize(820, 460)
        self.knopf = QtWidgets.QPushButton("SDS-Nachrichten")
        leiste.addWidget(self.knopf)
        self.knopf.clicked.connect(self.anzeigen)
        rahmen = QtWidgets.QVBoxLayout(self)
        kopf = QtWidgets.QHBoxLayout()
        rahmen.addLayout(kopf)
        self.nur_text = QtWidgets.QCheckBox("Nur Textnachrichten")
        kopf.addWidget(self.nur_text)
        kopf.addStretch()
        löschen = QtWidgets.QPushButton("Verlauf löschen")
        kopf.addWidget(löschen)
        löschen.clicked.connect(self.leeren)
        self.ansichten = QtWidgets.QStackedWidget()
        rahmen.addWidget(self.ansichten)
        for hinweis in self.hinweise:
            feld = QtWidgets.QPlainTextEdit()
            feld.setReadOnly(True)
            feld.setMaximumBlockCount(1500)
            feld.setPlaceholderText(hinweis)
            self.ansichten.addWidget(feld)
        self.nur_text.toggled.connect(lambda aktiv: self.ansichten.setCurrentIndex(int(aktiv)))
        rahmen.addWidget(QtWidgets.QLabel("Bis zu 1.500 Einträge je Ansicht · nur im Arbeitsspeicher"))

        self.beschriftungen = [(feld, feld.text()) for feld in (self.knopf, self.nur_text, löschen,
                               rahmen.itemAt(2).widget())]
        self.übersetzen()

    def übersetzen(self):
        self.setWindowTitle(direkttext("SDS-Nachrichten"))
        for feld, text in self.beschriftungen:
            feld.setText(direkttext(text))
        for nummer, verlauf in enumerate(self.verläufe):
            feld = self.ansichten.widget(nummer)
            feld.setPlaceholderText(direkttext(self.hinweise[nummer]))
            feld.setPlainText("\n".join(map(direkttext, verlauf)))
            feld.verticalScrollBar().setValue(feld.verticalScrollBar().maximum())

    def anzeigen(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def leeren(self):
        for nummer in range(self.ansichten.count()):
            self.verläufe[nummer].clear()
            self.ansichten.widget(nummer).clear()

    def aufnehmen(self, kopf, text):
        if text.startswith(("Kurzdaten von SSI ", "Kurznachricht von SSI ")):
            for nummer in range(2 if text.startswith("Kurznachricht von SSI ") else 1):
                self.verläufe[nummer].append(kopf + text)
                self.ansichten.widget(nummer).appendPlainText(direkttext(kopf + text))


class Statuszeile(QtWidgets.QLabel):
    """Reserviert auch nach einem Textwechsel Platz für alle umgebrochenen Zeilen."""

    def __init__(self):
        super().__init__()
        self.setWordWrap(True)
        self.setTextFormat(QtCore.Qt.PlainText)

    def _höhe_anpassen(self):
        if self.isVisible() and self.width() > 0:
            self.setMinimumHeight(max(0, self.heightForWidth(self.width())))

    def setText(self, text):
        super().setText(text)
        self._höhe_anpassen()

    def resizeEvent(self, ereignis):
        super().resizeEvent(ereignis)
        self._höhe_anpassen()

    def showEvent(self, ereignis):
        super().showEvent(ereignis)
        self._höhe_anpassen()


class Kennungstabelle(QtWidgets.QTableWidget):
    """Verteilt die sichtbare Höhe auf ganze Zeilen."""

    def __init__(self):
        super().__init__(0, 6)
        self.zeilenhöhe = self.fontMetrics().height() + 8

    def resizeEvent(self, ereignis):
        super().resizeEvent(ereignis)
        kopf = self.verticalHeader()
        basis = max(self.zeilenhöhe, kopf.minimumSectionSize(), self.fontMetrics().height() + 6)
        rand = self.horizontalHeader().height() + 2 * self.frameWidth()
        self.setMinimumHeight(rand + 2 * basis)
        platz = self.viewport().height()
        anzahl = max(2, platz // basis)
        höhe = max(basis, platz // anzahl)
        if kopf.defaultSectionSize() != höhe:
            kopf.setDefaultSectionSize(höhe)


class ZeitschlitzDialog(QtWidgets.QDialog):
    """Das Fragezeichen öffnet die Hilfe ohne zweiten Klick auf ein Feld."""

    hilferuf = QtCore.pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.hilferuf.connect(self.hilfe_zeigen, QtCore.Qt.QueuedConnection)
        self.setWindowFlag(QtCore.Qt.WindowContextHelpButtonHint, True)
        self.hilfe = None
        QtWidgets.QShortcut(QtGui.QKeySequence("F1"), self, activated=self.hilfe_zeigen)

    def nativeEvent(self, art, nachricht):
        if sys.platform == "win32" and bytes(art) == b"windows_generic_MSG":
            from ctypes.wintypes import MSG
            msg = MSG.from_address(int(nachricht))
            # WM_SYSCOMMAND mit SC_CONTEXTHELP aus der Windows-Titelleiste.
            if msg.message == 0x0112 and (msg.wParam & 0xFFF0) == 0xF180:
                self.hilferuf.emit()
                return True, 0
        return super().nativeEvent(art, nachricht)

    def event(self, ereignis):
        if ereignis.type() == QtCore.QEvent.EnterWhatsThisMode:
            self.hilferuf.emit()
            return True
        return super().event(ereignis)

    def hilfe_zeigen(self):
        if not self.isVisible():
            return
        if QtWidgets.QWhatsThis.inWhatsThisMode():
            QtWidgets.QWhatsThis.leaveWhatsThisMode()
        if self.hilfe is None:
            self.hilfe = QtWidgets.QDialog(self)
            self.hilfe.setWindowTitle(wort("Hilfe · Zeitschlitze", "Help · Time slots"))
            self.hilfe.setWindowFlag(QtCore.Qt.WindowContextHelpButtonHint, False)
            layout = QtWidgets.QVBoxLayout(self.hilfe)
            text = QtWidgets.QTextBrowser()
            layout.addWidget(text)
            self.hilfe.resize(480, 400)
            tasten = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
            tasten.rejected.connect(self.hilfe.close)
            layout.addWidget(tasten)
            text.setHtml(wort(
                "<b>Wiedergabe</b><br>Automatisch wählt einen aktiven, hörbaren Zeitschlitz. "
                "TS 1 bis TS 4 legt einen einzelnen fest. „Alle mischen“ spielt mehrere gleichzeitig ab."
                "<p><b>Priorität bei Automatik</b><br>Gib bevorzugte SSI mit Komma getrennt ein, "
                "zum Beispiel 123, 456. Die erste hat Vorrang, wenn sie zugeordnet werden kann.</p>"
                "<p><b>Anzeigen</b><br>► markiert die Auswahl für die Wiedergabe. Der Balken zeigt "
                "den Eingangspegel. Ein Strich bedeutet keine aktuelle Sprache. Gesperrte "
                "Zeitschlitze werden weder wiedergegeben noch aufgenommen.</p>"
                "<p><b>Nutzung seit Programmstart</b><br>Volle Punkte markieren die letzten 0,8 Sekunden. "
                "Verkehr bezeichnet Nutzrahmen, Sprache zusätzlich ausgegebenes Decoder-Audio. "
                "Daten umfasst SDS und Status, Ruf die Rufsignalisierung, Netz die Synchronisation und "
                "Systeminfos. Steuerung umfasst Ressourcenzuweisungen und Verwaltung. "
                "Die Historie bleibt pro Frequenz bis zum Programmende erhalten.</p>"
                "<b>Aufnahme</b><br>Bei aktiver Aufnahme erhält jeder freigegebene Zeitschlitz "
                "eine eigene MP3 mit 100 % Eingangspegel. Auch „Stumm“ und 0 % ändern daran nichts.",
                "<b>Playback</b><br>Automatic selects one active, audible slot. Select TS 1 to TS 4 "
                "to listen to one slot or Mix all to hear several at once."
                "<p><b>Automatic priority</b><br>Enter preferred SSIs separated by commas, "
                "for example 123, 456. The first takes priority when it can be matched.</p>"
                "<p><b>Indicators</b><br>► marks the playback selection. The bar shows input level. "
                "A dash means no current voice activity. Blocked slots are neither played nor recorded.</p>"
                "<p><b>Usage since launch</b><br>Solid dots mark the last 0.8 seconds. Traffic indicates "
                "traffic frames, Voice also indicates decoded audio. Data includes SDS and status. "
                "Call marks call signalling, Network sync and system information, Control resource "
                "assignments and management. History is kept per frequency until exit.</p>"
                "<b>Recording</b><br>Recording saves a separate MP3 for each permitted slot at "
                "100% input level, even when muted or set to 0%."))
        self.hilfe.show()
        self.hilfe.raise_()
        self.hilfe.activateWindow()


class Schnellstart(QtWidgets.QWidget):
    def __init__(self, fenster):
        super().__init__(fenster)
        self.fenster = fenster
        self.aktiv = False
        self.prüfung = self.suche = self.dekoder = None
        self.spieler = DecodedAudioPlayer(self)
        self.kanalmessung = Audiomessung()
        self.mischer = None
        self.auto_mp3 = None
        self.spieler.regeln = fenster.aufnahmeoptionen
        self.spieler.reserve_ms = 80 if self.spieler.BLOCK_MS == 40 else 0
        self.daten = {}
        self.zeilen = {}
        self.geändert = {}
        self.netze = {}
        self.netzverzeichnis = {}
        self.empfangsprofile = {}
        self.funddatei = os.path.expanduser("~/TetraScans/Bereichssuche.json")
        self.bereichsdaten = {}
        self.funde_geändert = False
        self.einzeln = False
        self.netztreffer = {}
        self.auswahl = set()
        self.ablage = ""
        self.wechsel = QtCore.QTimer(self)
        self.wechsel.setSingleShot(True)
        self.wechsel.timeout.connect(self._weiter)
        self.takt = QtCore.QTimer(self)
        self.takt.timeout.connect(self._anzeigen)
        self.takt.start(500)
        rahmen = QtWidgets.QVBoxLayout(self)
        rahmen.setSpacing(5)
        rahmen.setContentsMargins(8, 2, 8, 4)
        leiste = QtWidgets.QHBoxLayout()
        self.stick = QtWidgets.QPushButton("Stick starten")
        self.modus = QtWidgets.QComboBox()
        self.modus.addItems(["Bereich", "Einzelfrequenz"])
        self.modus.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
        self.modus.setMinimumContentsLength(12)
        self.wahl = QtWidgets.QStackedWidget()
        self.bereich = QtWidgets.QComboBox()
        for name, unten, oben in TETRA_DEFAULT_RANGES:
            self.bereich.addItem(anzeigetext(name), (name, unten, oben))
            if unten == 420e6:
                self.bereich.setCurrentIndex(self.bereich.count()-1)
        self.frequenz = QtWidgets.QDoubleSpinBox()
        self.frequenz.setLocale(QtCore.QLocale("de_DE"))
        self.frequenz.setDecimals(6)
        self.frequenz.setRange(24, 1766)
        self.frequenz.setSingleStep(.0125)
        self.frequenz.setValue(425.3875)
        self.frequenz.setSuffix(" MHz")
        self.frequenz.setMinimumWidth(self.frequenz.fontMetrics().horizontalAdvance("1.766,000000 MHz") + 50)
        self.wahl.addWidget(self.bereich)
        einzelwahl = QtWidgets.QWidget()
        zeile = QtWidgets.QHBoxLayout(einzelwahl)
        zeile.setContentsMargins(0, 0, 0, 0)
        self.unternehmen = QtWidgets.QComboBox()
        self.unternehmen.addItem("Frequenz manuell eingeben")
        self.unternehmen.setMinimumContentsLength(8)
        self.unternehmen.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.unternehmen.setToolTip("Gespeicherten Netzinhaber auswählen. Starten aktiviert die gesamte Frequenz.")
        self.unternehmen.currentIndexChanged.connect(self._unternehmen_aktivieren)
        self.frequenz.valueChanged.connect(self._manuelle_frequenz)
        zeile.addWidget(self.unternehmen, 1)
        zeile.addWidget(self.frequenz)
        self.wahl.addWidget(einzelwahl)
        self.modus.currentIndexChanged.connect(self.wahl.setCurrentIndex)
        self.knopf = QtWidgets.QPushButton("Starten")
        self.knopf.setProperty("klasse", "primaer")
        for feld in (self.stick, self.modus, self.wahl, self.knopf):
            leiste.addWidget(feld, int(feld is self.wahl))
        rahmen.addLayout(leiste)
        self.stick.clicked.connect(self._stick_testen)
        self.knopf.clicked.connect(self._umschalten)
        self.status = QtWidgets.QLabel("Bitte zuerst den SDR-Stick starten.")
        self.status.setWordWrap(True)
        werkzeuge = QtWidgets.QHBoxLayout()
        werkzeuge.addWidget(self.status, 1)
        self.diagramm = self.kanaldaten = self.spektrumzeit = None
        self.aufnahme = QtWidgets.QPushButton()
        self.aufnahme.setCheckable(True)
        self.aufnahme.setStyleSheet("QPushButton {font-weight:600;} QPushButton:checked {background:#ad253c;color:white;border:1px solid #ad253c;}")
        self.aufnahme.setToolTip("MP3-Aufnahme aller freigegebenen Zeitschlitze mit unverändertem Pegel.")
        self.aufnahme.toggled.connect(self._aufnahme_schalten)
        self.auto_status = QtWidgets.QLabel()
        self.auto_status.hide()
        werkzeuge.addWidget(self.auto_status)
        werkzeuge.addWidget(self.aufnahme)
        for titel, aktion in (("Aufnahmen", fenster._aufnahmeregeln), ("Favoriten", self._favoriten),
                              ("Kanalspektrum", self._spektrum), ("Diagnose", fenster._diagnose)):
            taste = QtWidgets.QPushButton(titel)
            taste.clicked.connect(aktion)
            werkzeuge.addWidget(taste)
        rahmen.addLayout(werkzeuge)
        self.netzinfo = QtWidgets.QLabel()
        self.netzinfo.setWordWrap(True)
        self.netzinfo.setToolTip("Zuteilungsinhaber laut Bundesnetzagentur · 03.12.2026 · Keine Aussage zum einzelnen Nutzer")
        netzleiste = QtWidgets.QHBoxLayout()
        netzleiste.addWidget(self.netzinfo, 1)
        self.empfangsanzeige = QtWidgets.QLabel()
        self.empfangsanzeige.setWordWrap(True)
        self.empfangsanzeige.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.empfangsanzeige.setToolTip(
            "QPSK-Schätzung nach DSD-neo. Höhere SNR und kleinere EVM sind besser. "
            "Median der letzten Sekunde. Die CRC-Prüfungen stehen in der Diagnose.")
        netzleiste.addWidget(self.empfangsanzeige, 1)
        rahmen.addLayout(netzleiste)
        self.instrumente = Empfangsleiste(self)
        self.instrumente.dunkel = fenster.dunkel
        self.instrumente.größe(False)
        rahmen.addWidget(self.instrumente)
        messleiste = QtWidgets.QHBoxLayout()
        self.s_wert = QtWidgets.QLabel()
        self.s_wert.setMinimumWidth(self.fontMetrics().horizontalAdvance("S9 +120 dB  "))
        messleiste.addWidget(self.s_wert)
        self.balken = SMeter()
        self.balken.setToolTip("Kanalpegel · 6 dB je S-Stufe · ab S9 in dB. Ohne Abgleich gilt S9 = −40 dBFS.")
        messleiste.addWidget(self.balken, 1)
        self.pegelwert = QtWidgets.QLabel()
        self.pegelwert.setMinimumWidth(self.fontMetrics().horizontalAdvance("−100,0 dBFS  "))
        messleiste.addWidget(self.pegelwert)
        self.abgleich = QtWidgets.QPushButton("S9…")
        self.abgleich.setToolTip("S9-Referenz für den aktuellen Kanal und die feste Verstärkung einstellen")
        self.messreihe = None
        menü = QtWidgets.QMenu(self.abgleich)
        self.automatik = menü.addAction("S9 automatisch messen…", self._automatisch_messen)
        self.manuell = menü.addAction("Manuell einstellen oder zurücksetzen…", self._abgleichen)
        self.abgleich.setMenu(menü)
        self.abgleich.setMinimumWidth(self.abgleich.fontMetrics().horizontalAdvance("S9…") + 54)
        self.messhinweis = QtWidgets.QLabel()
        self.messhinweis.setWordWrap(True)
        self.messhinweis.hide()
        messleiste.addWidget(self.abgleich)
        self.tuner_agc = QtWidgets.QCheckBox("AGC")
        self.tuner_agc.setToolTip("Automatische Tuner-Verstärkung. Beim Umschalten pausiert der Empfang kurz. "
                                  "Nach dem Ausschalten gilt wieder die vorherige Stufe.")
        self.tuner_agc.setChecked(fenster.config.get("tuner_agc") is True)
        messleiste.addWidget(self.tuner_agc)
        self.verstärker = QtWidgets.QCheckBox("Tuner-Verstärkung")
        self.verstärker.setToolTip("Manuelle Stufe statt Profilwert. Beim Umschalten pausiert der Empfang kurz. "
                                   "Zu viel Verstärkung kann den Empfang verschlechtern.")
        messleiste.addWidget(self.verstärker)
        self.stufenwahl = QtWidgets.QComboBox()
        self.stufenwahl.setMinimumContentsLength(8)
        messleiste.addWidget(self.stufenwahl)
        rahmen.addLayout(messleiste)
        rahmen.addWidget(self.messhinweis)
        self.verstärker.toggled.connect(self._gain_wechsel)
        self.tuner_agc.toggled.connect(self._gain_wechsel)
        self.stufenwahl.activated.connect(self._gain_wechsel)
        karte = QtWidgets.QFrame()
        karte.setObjectName("statusCard")
        block = QtWidgets.QVBoxLayout(karte)
        block.setSizeConstraint(QtWidgets.QLayout.SetMinAndMaxSize)
        block.setSpacing(2)
        block.setContentsMargins(8, 4, 8, 4)
        karte.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Maximum)
        self.audio = Statuszeile()
        self.audio.setObjectName("statusValue")
        self.audio.setToolTip("Spitze = höchster digitaler Audiopegel im letzten Messintervall. "
                              "Maximalpegel = höchster Wert seit Beginn des Kanalempfangs.")
        self.kanal = Statuszeile()
        tonleiste = QtWidgets.QHBoxLayout()
        tonleiste.addWidget(self.audio, 1)
        self.stummschalter = QtWidgets.QPushButton()
        self.stummschalter.setCheckable(True)
        self.stummschalter.setChecked(fenster.config.get("direkt_stumm") is True)
        self.stummschalter.setStyleSheet("QPushButton:checked {background:#ad253c;color:white;}")
        self.lautstärke = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.lautstärke.setRange(0, 100)
        self.lautstärke.setMinimumWidth(84)
        self.lautstärke.setMaximumWidth(145)
        wert = fenster.config.get("direkt_lautstärke", 100)
        self.lautstärke.setValue(wert if type(wert) is int and 0 <= wert <= 100 else 100)
        self.lautstärkewert = QtWidgets.QLabel()
        self.lautstärkewert.setMinimumWidth(self.lautstärkewert.fontMetrics().horizontalAdvance("100 %") + 12)
        self.stummschalter.toggled.connect(self._lautsprecher)
        self.lautstärke.valueChanged.connect(self._lautsprecher)
        self.platzverläufe = {}
        self.platzverlauf = Platzverlauf()
        self.platzdialog = None
        self.platztaste = QtWidgets.QPushButton("TS 1–4")
        self.platztaste.clicked.connect(self._platzdialog)
        tonleiste.addWidget(self.platztaste)
        tonleiste.addWidget(self.stummschalter)
        tonleiste.addWidget(self.lautstärke)
        tonleiste.addWidget(self.lautstärkewert)
        self.technik = QtWidgets.QToolButton()
        self.technik.setText("Audiodetails")
        self.technik.setAutoRaise(True)
        self.technik.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.technik.setCheckable(True)
        tonleiste.addWidget(self.technik)
        block.addLayout(tonleiste)
        self.bilanz = Statuszeile()
        block.addWidget(self.bilanz)
        self.tonqualität = Statuszeile()
        self.tonqualität.setToolTip("Pufferziel 240–440 ms. PCM-Abstand misst die Zeit zwischen "
                                   "Datenlieferungen bei geschätzten Aussetzern. Abrufverzug misst "
                                   "verspätete Audioabrufe. Treiberunterläufe meldet PortAudio separat.")
        block.addWidget(self.tonqualität)
        block.addWidget(self.kanal)
        self.technik.toggled.connect(self._details_zeigen)
        self.technik.setChecked(True)
        self.sprecher = Statuszeile()
        self.sprecher.setStyleSheet("font-weight: 600;")
        self.sprecher.setToolTip("Absender und Zieladresse des Rufaufbaus. Das Ziel kann eine Gruppe sein. "
                                "Eine Zuordnung zum Ton ist nicht gesichert.")
        rufzeile = QtWidgets.QHBoxLayout()
        rufzeile.addWidget(self.sprecher, 1)
        self.rufliste = QtWidgets.QPushButton()
        self.rufliste.setToolTip("Letzte zehn Rufaufbauten dieser Sitzung, neuester zuerst")
        menü_rufe = QtWidgets.QMenu(self.rufliste)
        self.rufeinträge = [menü_rufe.addAction("") for _ in range(10)]
        self.rufliste.setMenu(menü_rufe)
        rufzeile.addWidget(self.rufliste)
        block.insertLayout(1, rufzeile)
        for feld in (self.audio, self.sprecher, self.bilanz, self.tonqualität, self.kanal):
            feld.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Maximum)
        rahmen.addWidget(karte)
        filterleiste = QtWidgets.QHBoxLayout()
        self.kennungen = {}
        self.meldungen = deque(maxlen=1500)
        self.verlauf = deque(maxlen=1500)
        self.filterknopf = QtWidgets.QPushButton()
        menü = QtWidgets.QMenu(self.filterknopf)
        feld = QtWidgets.QWidget()
        inhalt = QtWidgets.QVBoxLayout(feld)
        self.suchtext = QtWidgets.QLineEdit()
        self.suchtext.setPlaceholderText("Kennung oder Typ suchen")
        self.suchtext.setClearButtonEnabled(True)
        inhalt.addWidget(self.suchtext)
        self.liste = QtWidgets.QListWidget()
        self.liste.setMinimumSize(265, 190)
        self.liste.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        inhalt.addWidget(self.liste)
        fertig = QtWidgets.QPushButton("Fertig")
        fertig.clicked.connect(menü.close)
        inhalt.addWidget(fertig)
        aktion = QtWidgets.QWidgetAction(menü)
        aktion.setDefaultWidget(feld)
        menü.addAction(aktion)
        self.filterknopf.setMenu(menü)
        self.suchtext.textChanged.connect(self._suchen)
        self.liste.itemChanged.connect(self._filtern)
        filterleiste.addWidget(self.filterknopf)
        self.tabellensuche = QtWidgets.QLineEdit()
        self.tabellensuche.setClearButtonEnabled(True)
        self.tabellensuche.setMinimumWidth(140)
        self.tabellensuche.setMaximumWidth(260)
        self.tabellensuche.textChanged.connect(self._tabellensuche)
        filterleiste.addWidget(self.tabellensuche)
        self.filterinfo = QtWidgets.QLabel()
        self.filterinfo.setWordWrap(True)
        filterleiste.addWidget(self.filterinfo, 1)
        self.alle = QtWidgets.QPushButton("Auswahl aufheben")
        self.alle.clicked.connect(self._alle)
        filterleiste.addWidget(self.alle)
        rahmen.addLayout(filterleiste)
        self.tabelle = Kennungstabelle()
        self.spalten = ["Frequenz", "Typ", "Kennung", "Meldungen", "Zuletzt", "Netzinhaber"]
        self.tabelle.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.tabelle.verticalHeader().hide()
        self.tabelle.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerItem)
        self.tabelle.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.tabelle.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.tabelle.setAlternatingRowColors(True)
        self.tabelle.horizontalHeader().setSortIndicator(-1, QtCore.Qt.AscendingOrder)
        self.tabelle.setSortingEnabled(True)
        self.tabelle.horizontalHeader().sortIndicatorChanged.connect(self._tabellensuche)
        self.frisch = {}
        self.tabelle.cellDoubleClicked.connect(self._kanalwahl)
        self._filterinfo()
        rahmen.addWidget(self.tabelle, 3)
        self.letzte = QtWidgets.QLabel("Noch keine Kennung empfangen")
        self.letzte.setWordWrap(True)
        rahmen.addWidget(self.letzte)
        kopfzeile = QtWidgets.QHBoxLayout()
        hinweis = QtWidgets.QLabel("Meldungen · nur im Arbeitsspeicher")
        hinweis.setWordWrap(True)
        kopfzeile.addWidget(hinweis, 1)
        self.ausblenden = QtWidgets.QPushButton()
        menü = QtWidgets.QMenu(self.ausblenden)
        self.ausblenden.setMenu(menü)
        self.meldungsfilter = {}
        gespeichert = fenster.config.get("ausgeblendete_meldungen", [])
        for art, titel in MELDUNGSARTEN.items():
            aktion = menü.addAction(titel)
            aktion.setCheckable(True)
            aktion.setChecked(isinstance(gespeichert, list) and art in gespeichert)
            aktion.toggled.connect(self._filter_aktualisieren)
            self.meldungsfilter[art] = aktion
        menü.addSeparator()
        self.alles_zeigen = menü.addAction("Alle Meldungen anzeigen")
        self.alles_zeigen.triggered.connect(self._alle_meldungen)
        kopfzeile.addWidget(self.ausblenden)
        self.sds_fenster = SDSFenster(self, kopfzeile)
        self.rohdaten = QtWidgets.QCheckBox("Rohdaten anzeigen")
        self.rohdaten.toggled.connect(self._ansicht_wechseln)
        kopfzeile.addWidget(self.rohdaten)
        self.mehr = QtWidgets.QToolButton()
        self.mehr.setText("Details")
        self.mehr.setAutoRaise(True)
        self.mehr.setToolTip("Zeile auswählen oder doppelklicken, um die Details zu öffnen.")
        self.mehr.setCheckable(True)
        self.mehr.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.mehr.setArrowType(QtCore.Qt.RightArrow)
        kopfzeile.addWidget(self.mehr)
        rahmen.addLayout(kopfzeile)
        self.protokoll = QtWidgets.QPlainTextEdit()
        self.protokoll.setReadOnly(True)
        self.protokoll.setMaximumBlockCount(1500)
        self._filter_aktualisieren()
        self.protokoll.setMinimumHeight(3 * self.fontMetrics().height() + 10)
        rahmen.addWidget(self.protokoll, 2)
        self.detailfeld = QtWidgets.QPlainTextEdit()
        self.detailfeld.setReadOnly(True)
        self.detailfeld.setFixedHeight(self.fontMetrics().height()*4+12)
        self.detailfeld.hide()
        rahmen.addWidget(self.detailfeld)
        self.mehr.toggled.connect(self._detail_umschalten)
        self.protokoll.cursorPositionChanged.connect(self._detailtext)
        self.protokoll.viewport().installEventFilter(self)
        self.datei = QtWidgets.QLabel("Ein Stick empfängt einen Kanal zur Zeit. Beim Wechsel entstehen Empfangslücken.")
        self.datei.setWordWrap(True)
        rahmen.addWidget(self.datei)
        self._zurücksetzen()
        self._bedienung()
        self._funde_laden()

        self.sprachfelder = []
        self.sprachhinweise = []
        for feld in self.findChildren(QtWidgets.QWidget) + self.findChildren(QtWidgets.QAction):
            if isinstance(feld, (QtWidgets.QLabel, QtWidgets.QAbstractButton, QtWidgets.QAction)):
                if not hasattr(feld, "_direktquelle"):
                    feld._direktquelle = feld.text()
                self.sprachfelder.append(feld)
            if isinstance(feld, QtWidgets.QWidget) and feld.toolTip() and feld is not self.ausblenden:
                self.sprachhinweise.append((feld, feld.toolTip()))
        self.übersetzen()

    def übersetzen(self):
        if self.diagramm:
            self._diagrammtexte()
        for feld in self.sprachfelder:
            feld.setText(direkttext(feld._direktquelle))
        for feld, text in self.sprachhinweise:
            feld.setToolTip(direkttext(text))
        self.sds_fenster.übersetzen()
        self._lautsprecher()
        self.platztaste.setToolTip(wort("Zeitschlitze und Prioritäten", "Time slots and priorities"))
        if self.platzdialog:
            sichtbar = self.platzdialog.isVisible()
            self.platzdialog.close()
            self.platzdialog.deleteLater()
            self.platzdialog = None
            if sichtbar:
                self._platzdialog()
        self.tabellensuche.setPlaceholderText(wort("Tabelle filtern", "Filter table"))
        self._aufnahme_text()
        self.instrumente.update()
        self._details_zeigen(self.technik.isChecked())
        if self.fenster.config.get("kompakt"):
            self.technik.setText("Audio")
        self.suchtext.setPlaceholderText(direkttext("Kennung oder Typ suchen"))
        self.frequenz.setLocale(QtCore.QLocale("en_US" if aktuelle_sprache() == "en" else "de_DE"))
        for auswahl in (self.modus, self.bereich, self.unternehmen, self.stufenwahl):
            with QtCore.QSignalBlocker(auswahl):
                for i in range(auswahl.count()):
                    if auswahl is self.modus:
                        text = ("Bereich", "Einzelfrequenz")[i]
                    elif auswahl is self.bereich:
                        text = auswahl.itemData(i)[0]
                    elif auswahl is self.stufenwahl:
                        text = f"{auswahl.itemData(i):.1f} dB".replace(".", ",")
                    else:
                        text = auswahl.itemData(i, QtCore.Qt.UserRole + 20) if i else "Frequenz manuell eingeben"
                        if i:
                            auswahl.setItemData(i, direkttext(text), QtCore.Qt.ToolTipRole)
                    auswahl.setItemText(i, direkttext(text))
        with QtCore.QSignalBlocker(self.liste):
            for (art, wert), feld in self.kennungen.items():
                feld.setText(f"{direkttext(art)}  {wert}")
        self._suchen(self.suchtext.text())
        self.tabelle.setHorizontalHeaderLabels([direkttext(text) for text in self.spalten])
        self.tabelle.setSortingEnabled(False)
        for zeile in range(self.tabelle.rowCount()):
            for spalte in (0, 1, 5):
                feld = self.tabelle.item(zeile, spalte)
                if feld is not None:
                    feld.setText(direkttext(feld.data(QtCore.Qt.UserRole + 20)))
                    if spalte == 5:
                        feld.setToolTip(feld.text())
        self.tabelle.setSortingEnabled(True)
        self._tabellensuche()
        self._filter_aktualisieren()

    def _funde_laden(self):
        try:
            with open(self.funddatei, encoding="utf-8") as datei:
                bestand = json.load(datei)
            kanäle = {}
            for hz, netze, profil in bestand["kanäle"]:
                if type(hz) is not int or not 24e6 <= hz <= 1766e6 or not isinstance(profil, dict):
                    raise ValueError
                if not 24e6 <= profil.get("probe_frequency_hz", hz) <= 1766e6 or not abs(profil.get("xlate_hz", 0)) <= 2e6:
                    raise ValueError
                if profil.get("iq_mode", "normal") not in ("normal", "conjugate", "swap", "swap_conjugate"):
                    raise ValueError
                paare = {(land, nummer) for land, nummer in netze}
                if any(type(a) is not int or type(b) is not int or not (0 < a <= 1023 and 0 < b <= 16383)
                       for a, b in paare):
                    raise ValueError
                kanäle[hz] = paare, profil
            daten = {}
            for hz, art, wert, anzahl, zeit in bestand["kennungen"]:
                if hz not in kanäle or not all(isinstance(x, str) for x in (art, wert, zeit)):
                    raise ValueError
                if type(anzahl) is not int or anzahl < 1:
                    raise ValueError
                daten[hz, art, wert] = anzahl, zeit
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            _direkt_setzen(self.datei, "Gespeicherte Bereichssuche nicht lesbar · " + self.funddatei)
            self.funddatei = None
            return
        # Alte Einzelkanalsitzungen ergänzten das Verzeichnis auch bei CRC-Fehlern.
        # Nur bei eindeutiger Übereinstimmung mit der Bereichssuche bereinigen.
        bereinigt = False
        for hz, (paare, profil) in kanäle.items():
            if len(paare) > 1:
                belege = {(art, wert) for frequenz, art, wert in daten
                          if frequenz == hz and art in ("MCC", "MNC")}
                eindeutig = {paar for paar in paare if belege == {
                    ("MCC", str(paar[0])), ("MNC", str(paar[1]))}}
                if len(eindeutig) == 1:
                    if not bereinigt:
                        try:
                            sicherung = str(self.funddatei) + datetime.now().strftime(".%Y%m%d%H%M%S%f.bak")
                            shutil.copy2(self.funddatei, sicherung)
                            bereinigt = True
                        except OSError:
                            pass
                    if bereinigt:
                        paare = eindeutig
            for paar in paare or {None}:
                self._netz_merken(hz, paar, profil)
        self.funde_geändert = bereinigt
        self.bereichsdaten.update(daten)
        self.daten.update(daten)
        self.geändert.update(dict.fromkeys(daten))
        for hz, art, wert in daten:
            self._merken(art, wert)
        self._anzeigen()
        _direkt_setzen(self.datei, f"Gespeicherte Bereichssuche · {len(kanäle)} Frequenzen · {self.funddatei}")

    def _funde_speichern(self):
        if not self.funde_geändert or not self.funddatei:
            return
        bestand = {
            "kanäle": [[hz, sorted(netze), self.empfangsprofile.get(hz, {})]
                       for hz, netze in self.netzverzeichnis.items()],
            "kennungen": [[*schlüssel, *werte] for schlüssel, werte in self.bereichsdaten.items()],
        }
        try:
            os.makedirs(os.path.dirname(self.funddatei), exist_ok=True)
            with open(self.funddatei + ".tmp", "w", encoding="utf-8") as datei:
                json.dump(bestand, datei, ensure_ascii=False, allow_nan=False)
            os.replace(self.funddatei + ".tmp", self.funddatei)
            self.funde_geändert = False
        except (OSError, ValueError, TypeError):
            _direkt_setzen(self.datei, "Bereichssuche konnte nicht gespeichert werden · " + self.funddatei)

    def _rufliste_aktualisieren(self):
        einträge = tuple(self.rufanzeige.verlauf)
        if einträge == self.letzte_rufe:
            return
        self.letzte_rufe = einträge
        _direkt_setzen(self.rufliste, f"Letzte Rufe ({len(einträge)}/10)")
        self.rufliste.setEnabled(bool(einträge))
        for i, eintrag in enumerate(self.rufeinträge):
            _direkt_setzen(eintrag, einträge[i] if i < len(einträge) else "")
            eintrag.setVisible(i < len(einträge))

    def _zurücksetzen(self):
        self.instrumente.leeren()
        self.rufanzeige = Rufanzeige()
        self.letzte_rufe = None
        self._rufliste_aktualisieren()
        _direkt_setzen(self.sprecher, self.rufanzeige.text())
        self.telegrammfolgen = Telegrammfolgen()
        self.messhinweis.hide()
        self.netzinfo.clear()
        self.netzinfo.hide()
        self.empfangsanzeige.hide()
        self._pegel_leeren()
        self.aktuell = {}
        self.tonbytes = self.maximum = 0
        _direkt_setzen(self.bilanz, "Noch keine Ausgabe auf diesem Kanal")
        _direkt_setzen(self.tonqualität, f"Audio bereit · Vorpuffer {Audiopuffer.START_MS + self.spieler.reserve_ms} ms · {DecodedAudioPlayer.BLOCK_MS} ms je Block")
        self.tonzeit = 0
        self.tonstatus = "Kein Audio"
        _direkt_setzen(self.audio, self.tonstatus)
        _direkt_setzen(self.kanal, "Kanalaktivität · —")

    def _bedienung(self):
        bereit = self.prüfung is not None and self.prüfung.bereit
        belegt = self.aktiv or self.suche is not None or bool(self.prüfung and self.prüfung.isRunning())
        self.stick.setEnabled(not belegt)
        self._gain_bedienung()
        self.fenster.erweitert.setEnabled(not belegt)
        _direkt_setzen(self.knopf, "Stopp" if self.aktiv else "Starten")
        self.knopf.setEnabled(self.aktiv or (bereit and not belegt))
        for feld in (self.modus, self.wahl):
            feld.setEnabled(bereit and not belegt)

    def _stick_testen(self):
        _direkt_setzen(self.status, "Prüfe Stick und Audioausgabe …")
        self.index = self.fenster._current_device_info()[1] or 0
        if self.prüfung:
            self.prüfung.deleteLater()
        self.prüfung = Stickprüfung(self.index, self)
        self.prüfung.finished.connect(self._bereit)
        self.prüfung.start()
        self._bedienung()

    def _bereit(self):
        self._stufen_laden()
        if self.prüfung.bereit:
            _direkt_setzen(self.stick, "Stick bereit")
            _direkt_setzen(self.status, f"SDR {self.index} · Bereich oder Einzelfrequenz wählen.")
        else:
            _direkt_setzen(self.stick, "Stick starten")
            _direkt_setzen(self.status, "Kein Empfang. Stick, Treiber und Belegung prüfen.")
        self._bedienung()

    def _stufen_laden(self):
        self.profil_gain = _resolve_gain_value(self.fenster.config.get("gain", "max"))
        stufen = self.prüfung.stufen
        self.stufenwahl.clear()
        with QtCore.QSignalBlocker(self.verstärker):
            self.verstärker.setChecked(False)
        for wert in stufen:
            self.stufenwahl.addItem(direkttext(f"{wert:.1f} dB".replace(".", ",")), wert)
        if stufen:
            ziel = min(stufen, key=lambda wert: abs(wert - self.profil_gain - 8))
            self.stufenwahl.setCurrentIndex(stufen.index(ziel))

    def _tunerwert(self):
        if self.tuner_agc.isChecked():
            return 0.0
        return self.stufenwahl.currentData() if self.verstärker.isChecked() else self.profil_gain

    def _gain_bedienung(self):
        bereit = bool(self.prüfung and self.prüfung.bereit and not self.prüfung.isRunning()
                      and self.suche is None)
        self.tuner_agc.setEnabled(bereit)
        möglich = bereit and not self.tuner_agc.isChecked() and self.stufenwahl.count() > 0
        self.verstärker.setEnabled(möglich)
        manuell = self.verstärker.isChecked()
        self.stufenwahl.setEnabled(möglich and manuell)
        if self.tuner_agc.isChecked():
            _direkt_setzen(self.verstärker, "Tuner automatisch")
            return
        if hasattr(self, "profil_gain"):
            wert = self.stufenwahl.currentData() if manuell else self.profil_gain
            text = "Tuner manuell" if manuell else "Tuner · Profil"
            stufe = f"{wert:.1f} dB".replace(".", ",") if wert else "Auto"
            _direkt_setzen(self.verstärker, f"{text} ({stufe})")

    def _gain_wechsel(self):
        self.fenster.config["tuner_agc"] = self.tuner_agc.isChecked()
        self._gain_bedienung()
        if not self.aktiv or self.suche:
            return
        wert = self._tunerwert()
        if wert == self.gain:
            return
        self.gain = wert
        if self.dekoder:
            self.wechsel.stop()
            self.warteschlange.insert(0, self.eintrag)
            self._weiter()

    def _pegel_leeren(self):
        if self.messreihe is not None:
            self._messende("Messung abgebrochen · Empfang unterbrochen")
        self.pegelzeit = None
        self.balken.messen(None)
        _direkt_setzen(self.s_wert, "S-Meter\n—")
        _direkt_setzen(self.pegelwert, "— dBFS")
        self.abgleich.setEnabled(False)

    def _messprofil(self):
        if not self.gain or self.tuner_agc.isChecked() or not hasattr(self, "hz"):
            return None
        return f"{self.index}:{self.hz}:{self.gain:.1f}"

    def _automatisch_messen(self):
        if self.messreihe is not None:
            self._messende("Messung abgebrochen")
            return
        profil = self._messprofil()
        if not profil or self.pegelzeit is None:
            return
        norm = -93 if self.hz > 30000000 else -73
        antwort = QtWidgets.QMessageBox.question(
            self, direkttext("S9 automatisch messen"),
            übersetzen("Liegt ein konstantes Referenzsignal mit {norm} dBm direkt am Stick an?\n"
                       "{kanal} · Verstärkung {wert:.1f} dB\n\n"
                       "Nur mit bekannter Eingangsleistung starten. Normaler Funkempfang ist ungeeignet. "
                       "Bei stabilem Pegel ersetzen 25 Messwerte den bisherigen Abgleich.",
                       norm=norm, kanal=direkttext(self.sendertext), wert=self.gain),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
        if (antwort == QtWidgets.QMessageBox.Yes and profil == self._messprofil()
                and self.aktiv and self.pegelzeit is not None):
            self.messreihe = (profil, [])
            self.manuell.setEnabled(False)
            _direkt_setzen(self.automatik, "Messung abbrechen")
            _direkt_setzen(self.messhinweis, "S9-Abgleich läuft · 0/25")
            self.messhinweis.show()

    def _messende(self, meldung):
        self.messreihe = None
        self.manuell.setEnabled(True)
        _direkt_setzen(self.automatik, "S9 automatisch messen…")
        _direkt_setzen(self.messhinweis, meldung)

    def _messpunkt(self, profil, wert):
        ziel, werte = self.messreihe
        if ziel != profil or time.monotonic() - self.pegelzeit > 1.5:
            self._messende("Abgleich abgebrochen · Empfang oder Einstellung geändert")
            return
        if not -120 < wert < -3:
            self._messende("Abgleich abgebrochen · Pegel außerhalb des Messbereichs")
            return
        werte.append(wert)
        _direkt_setzen(self.messhinweis, f"S9-Abgleich läuft · {len(werte)}/25")
        if len(werte) == 25:
            if max(werte) - min(werte) > 2:
                self._messende("Pegel schwankt um mehr als 2 dB · Abgleich unverändert")
                return
            referenz = round(sorted(werte)[12], 1)
            self.fenster.config.setdefault("s9_referenzen", {})[profil] = referenz
            self._messende(f"S9 abgeglichen · {self.sendertext} · {self.gain:.1f} dB · {referenz:.1f} dBFS".replace(".", ","))

    def _abgleichen(self):
        profil = self._messprofil()
        if not profil or self.pegelzeit is None:
            return
        werte = self.fenster.config.setdefault("s9_referenzen", {})
        norm = -93 if self.hz > 30000000 else -73
        eingabe, ok = QtWidgets.QInputDialog.getDouble(
            self, direkttext("S9-Abgleich"),
            übersetzen("{kanal} · Tuner {wert:.1f} dB\n"
                       "Gemessenen Kanalpegel bei {norm} dBm am Eingang in dBFS eintragen.\n"
                       "Nur mit bekanntem Referenzsignal abgleichen. 0 setzt den Wert zurück.",
                       kanal=direkttext(self.sendertext), wert=self.gain, norm=norm),
            float(werte.get(profil, -40)), -120, 0, 1)
        if ok:
            self.messhinweis.hide()
            if eingabe == 0:
                werte.pop(profil, None)
            else:
                werte[profil] = eingabe

    def _pegel(self, wert):
        if self.sender() is not self.dekoder or not self.aktiv:
            return
        profil = self._messprofil()
        if self.messreihe is not None:
            self._messpunkt(profil, wert)
        if not math.isfinite(wert):
            return
        self.pegelzeit = time.monotonic()
        referenz = self.fenster.config.get("s9_referenzen", {}).get(profil)
        abgeglichen = isinstance(referenz, (float, int)) and -120 <= referenz < 0
        anzeige = self.balken.messen(wert, referenz if abgeglichen else -40.0)
        _direkt_setzen(self.s_wert, ("S-Meter" if abgeglichen else "S relativ") + "\n" + anzeige)
        self.abgleich.setEnabled(bool(profil))
        _direkt_setzen(self.pegelwert, f"{wert:.1f} dBFS".replace(".", ","))

    def _unternehmen_aktivieren(self, index):
        hz = self.unternehmen.itemData(index)
        if hz is not None:
            with QtCore.QSignalBlocker(self.frequenz):
                self.frequenz.setValue(hz / 1e6)

    def _manuelle_frequenz(self, wert):
        self.unternehmen.setCurrentIndex(0)

    def _netz_merken(self, hz, netz, quelle):
        self.funde_geändert = True
        if quelle:
            self.empfangsprofile[hz] = {
                feld: quelle[feld] for feld in ("probe_frequency_hz", "xlate_hz", "iq_mode")
                if feld in quelle
            }
        netze = self.netzverzeichnis.setdefault(hz, set())
        if netz in netze or (netz is None and self.unternehmen.findData(hz) >= 0):
            return
        if netz is not None:
            netze.add(netz)
        gewählt = self.unternehmen.currentData()
        with QtCore.QSignalBlocker(self.unternehmen):
            self.unternehmen.removeItem(self.unternehmen.findData(hz))
            namen = " / ".join(sorted(
                f"{NETZINHABER.get((land, nummer), 'Inhaber unbekannt')} ({land}/{nummer})"
                for land, nummer in netze))
            text = (namen or "Netzkennung unbekannt") + f" · {hz / 1e6:.4f} MHz".replace(".", ",")
            position = 1
            while position < self.unternehmen.count() and self.unternehmen.itemText(position).casefold() < text.casefold():
                position += 1
            self.unternehmen.insertItem(position, direkttext(text), hz)
            self.unternehmen.setItemData(position, text, QtCore.Qt.UserRole + 20)
            self.unternehmen.setItemData(position, direkttext(text), QtCore.Qt.ToolTipRole)
            self.unternehmen.setCurrentIndex(self.unternehmen.findData(gewählt) if gewählt else 0)

    def _kanalwahl(self, zeile, spalte):
        if self.modus.isEnabled():
            self.modus.setCurrentIndex(1)
            hz = self.tabelle.item(zeile, 0).data(QtCore.Qt.UserRole)
            self.frequenz.setValue(hz / 1e6)
            self.unternehmen.setCurrentIndex(max(0, self.unternehmen.findData(hz)))

    def _suchen(self, text):
        for feld in self.kennungen.values():
            feld.setHidden(text.strip().casefold() not in feld.text().casefold())

    def _merken(self, art, wert):
        if (art, wert) in self.kennungen:
            return
        feld = QtWidgets.QListWidgetItem(f"{direkttext(art)}  {wert}")
        feld.setData(QtCore.Qt.UserRole, (art, wert))
        feld.setCheckState(QtCore.Qt.Unchecked)
        self.kennungen[art, wert] = feld
        self.liste.addItem(feld)
        feld.setHidden(self.suchtext.text().strip().casefold() not in feld.text().casefold())
        self._filtertitel()

    def _alle(self):
        with QtCore.QSignalBlocker(self.liste):
            for feld in self.kennungen.values():
                feld.setCheckState(QtCore.Qt.Unchecked)
        self.suchtext.clear()
        self.auswahl.clear()
        self._filterinfo()

    def _filtern(self, feld):
        schlüssel = tuple(feld.data(QtCore.Qt.UserRole))
        if feld.checkState() == QtCore.Qt.Checked:
            self.auswahl.add(schlüssel)
        else:
            self.auswahl.discard(schlüssel)
        self._filterinfo()

    def _filtertitel(self):
        anzahl = len(self.kennungen)
        _direkt_setzen(self.filterknopf, f"Kennungen · {len(self.auswahl)} von {anzahl}" if self.auswahl else f"Alle Kennungen ({anzahl})")

    def _filterinfo(self):
        self._filtertitel()
        self.alle.setEnabled(bool(self.auswahl))
        _direkt_setzen(self.filterinfo,
            "Auswahl gilt auf allen Frequenzen. Audio ohne Kennung bleibt stumm."
            if self.auswahl else "Unverschlüsseltes Audio automatisch"
        )
        self.aktuell = {}
        self.tonzeit = 0
        if self.auswahl:
            if self.dekoder is not None:
                self.dekoder.direktpuffer = None
            self._automatische_aufnahme(ende=True)
            self.spieler.stop()
            self.rufanzeige.rufe.clear()
        elif self.dekoder is not None and self.dekoder.direktton and not self.spieler._stream:
            self._ton_starten(self.dekoder)
        if hasattr(self, "letzte"):
            _direkt_setzen(self.letzte, "Warte auf passende Meldungen …")

    def _umschalten(self):
        if self.aktiv:
            self.stoppen()
            return
        self.aktiv = True
        self._bedienung()
        self.ppm = self.fenster.ppm_spin.value()
        self.profil_gain = _resolve_gain_value(self.fenster.config.get("gain", "max"))
        self.gain = self._tunerwert()
        self._gain_bedienung()
        self.einzeln = self.modus.currentIndex() == 1
        self.daten.clear()
        self.geändert.clear()
        self.netze.clear()
        self.netztreffer.clear()
        self.zeilen.clear()
        self.frisch.clear()
        self.tabelle.setRowCount(0)
        self.protokoll.clear()
        self.detailfeld.clear()
        self.sds_fenster.leeren()
        self.verlauf.clear()
        self.meldungen.clear()
        _direkt_setzen(self.letzte, "Noch keine Kennung empfangen")
        self.ablage = os.path.expanduser(datetime.now().strftime("~/TetraScans/Empfang_%Y%m%d_%H%M%S_%f.csv"))
        _direkt_setzen(self.datei, "Lokale Übersicht · " + self.ablage)
        self.warteschlange = []
        self.bestätigt = set()
        if self.einzeln:
            hz = self.unternehmen.currentData()
            self.warteschlange.append({"frequency_hz": hz or round(self.frequenz.value()*1e6),
                                       **self.empfangsprofile.get(hz, {})})
        self._weiter()

    def _weiter(self):
        if not self.aktiv:
            return
        self._trennen()
        if not self.warteschlange:
            self.bestätigt.clear()
            _direkt_setzen(self.status, "Suche nach TETRA-Kanälen …")
            self.suche = TetraSignalSearchWorker(
                ranges=[self.bereich.currentData()], device_id=self.index, ppm=self.ppm,
                gain=self.gain, scan_seconds=5, probe_seconds=4, max_candidates=None, parent=self)
            self.suche.log.connect(self._fortschritt)
            self.suche.candidate.connect(self._kandidat)
            self.suche.finished.connect(self._suchende)
            self._gain_bedienung()
            self.suche.start()
            return
        eintrag = self.warteschlange.pop(0)
        self.eintrag = eintrag
        self.hz = round(eintrag["frequency_hz"])
        _direkt_setzen(self.netzinfo, "Netzkennung · " + self._netztext(self.hz))
        self.netzinfo.show()
        _direkt_setzen(self.empfangsanzeige, "Signalqualität · warte auf Symbole")
        self.empfangsanzeige.show()
        self.sendertext = f"{self.hz/1e6:.4f} MHz".replace(".", ",")
        _direkt_setzen(self.status, "Empfang · " + self.sendertext + (
            " · Einzelfrequenz" if self.einzeln else f" · {len(self.bestätigt)} Kanäle · Wechsel nach 30 Sekunden"))
        d = self.dekoder = TetraDecoder(ppm=self.ppm, parent=self)
        self._platzfrequenz(self.hz)
        d.platzverlauf = self.platzverlauf
        d.device_id = self.index
        d.gain = self.gain
        d.tune_frequency_hz = eintrag.get("probe_frequency_hz", self.hz)
        d.xlate_hz = eintrag.get("xlate_hz", 0)
        d.iq_mode = eintrag.get("iq_mode", "normal")
        d.audio_requested = self.prüfung.ton
        d.requested_audio_mode = "safe"
        d.direktton = bool(d.audio_requested)
        self.tonstatus = "Warte auf unverschlüsseltes Audio" if d.audio_requested else "Sprachdecoder fehlt"
        if d.direktton and not self.auswahl:
            self._ton_starten(d)
        d.output.connect(self._daten)
        self.kanalmessung = d.audiomessung
        d.spektrum_aktiv = True
        d.kanalspektrum.connect(self._kanalspektrum)
        d.pegel.connect(self._pegel)
        d.audio.connect(self._ton)
        d.encrypted.connect(self._stumm)
        d.finished.connect(self._ende)
        d.start(self.hz)
        if not self.einzeln:
            self.wechsel.start(30000)

    def _fortschritt(self, text):
        if self.aktiv:
            _direkt_setzen(self.status, text)

    def _kandidat(self, info):
        if self.aktiv and info.get("confirmed"):
            _, unten, oben = self.bereich.currentData()
            hz = info.get("probe_frequency_hz", info["frequency_hz"])
            if unten <= hz <= oben and hz not in self.bestätigt:
                self.bestätigt.add(hz)
                self.warteschlange.append(info)
                self._netz_merken(round(info["frequency_hz"]), None, info)
                for zeile in info.get("lines", []):
                    self._sammeln(round(info["frequency_hz"]), zeile, False, info)

    def _suchende(self):
        self.suche.deleteLater()
        self.suche = None
        self._bedienung()
        if self.aktiv:
            if self.warteschlange:
                self._weiter()
            else:
                _direkt_setzen(self.status, "Kein Kanal bestätigt. Neue Suche in 10 Sekunden.")
                self.wechsel.start(10000)

    def _daten(self, zeile):
        if self.sender() is self.dekoder and self.aktiv:
            self._sammeln(self.hz, zeile, True)

    def _netztext(self, hz):
        netze = (self.netze if self.ablage else self.netzverzeichnis).get(hz, set())
        if not netze:
            return "Noch unbekannt"
        return " / ".join(f"{land}/{netz} · {NETZINHABER.get((land, netz), 'Inhaber unbekannt')}"
                          for land, netz in sorted(netze))

    def _sammeln(self, hz, zeile, live, profil=None):
        if "CRC=0" in zeile or _tetra_line_indicates_encryption(zeile):
            return
        if "TMB-SAP SYNC" in zeile:
            netz = netzkennung(zeile)
            if not netz or not all(netz):
                return
            stimmen = self.netztreffer.setdefault(hz, deque(maxlen=32))
            stimmen.append(netz)
            treffer = stimmen.count(netz)
            if treffer < 3 or 2 * treffer <= len(stimmen) or self.netze.get(hz) == {netz}:
                return
            self.netze[hz] = {netz}
            self.netzverzeichnis.pop(hz, None)
            gültig = {("MCC", str(netz[0])), ("MNC", str(netz[1]))}
            for bestand in (self.daten, self.bereichsdaten):
                for schlüssel in list(bestand):
                    if (schlüssel[0] == hz and schlüssel[1] in ("MCC", "MNC")
                            and schlüssel[1:] not in gültig):
                        del bestand[schlüssel]
                        self.geändert.pop(schlüssel, None)
            if self.zeilen.keys() - self.daten.keys():
                self.tabelle.setRowCount(0)
                self.zeilen.clear()
                self.frisch.clear()
                self.geändert = dict.fromkeys(self.daten)
            self._netz_merken(hz, netz, profil or getattr(self, "eintrag", None))
            if live:
                _direkt_setzen(self.netzinfo, "Netzkennung · " + self._netztext(hz))
            for eintrag in self.daten:
                if eintrag[0] == hz:
                    self.geändert[eintrag] = None
            zeile = f"MCC {netz[0]} MNC {netz[1]}"
            kennungen = gültig
        else:
            kennungen = {(art, wert) for art, wert in empfangskennungen(zeile)
                         if art not in ("MCC", "MNC")}
        for art, wert in sorted(kennungen):
            self._merken(art, wert)
        if self.auswahl:
            kennungen &= self.auswahl
            if not kennungen:
                return
        zeit = datetime.now().strftime("%H:%M:%S")
        typ = _decoder_line_type(zeile)
        if kennungen or typ in ("SDS", "Mobilität", "Rufsteuerung") or "Traffic" in zeile:
            frequenz = f"{hz/1e6:.4f}".replace(".", ",")
            kopf = f"{zeit}  ·  {frequenz} MHz  ·  "
            anzeige = self.rufanzeige if live and not self.auswahl else None
            text = meldungstext(zeile, self.telegrammfolgen, hz, anzeige)
            if "RESOURCE" in zeile and "CRC=0" not in zeile:
                self.sds_fenster.aufnehmen(kopf, text)
            if anzeige:
                self._rufliste_aktualisieren()
            self.meldungen.append((kopf, typ, meldungsart(text, typ), text, zeile.strip()))
        for art, wert in sorted(kennungen):
            schlüssel = hz, art, wert
            anzahl = self.daten.get(schlüssel, (0, ""))[0]
            self.daten[schlüssel] = anzahl + 1, zeit
            if not self.einzeln:
                self.netzverzeichnis.setdefault(hz, set())
                bisher = self.bereichsdaten.get(schlüssel, (0, ""))[0]
                self.bereichsdaten[schlüssel] = bisher + 1, zeit
                self.funde_geändert = True
            self.geändert.pop(schlüssel, None)
            self.geändert[schlüssel] = None
            self.frisch[schlüssel] = time.monotonic()
            if live:
                self.aktuell[art] = wert, time.monotonic()

    def _platzdialog(self):
        if self.platzdialog:
            self.platzdialog.show()
            self.platzdialog.raise_()
            return
        d = self.platzdialog = ZeitschlitzDialog(self)
        d.setWindowTitle(wort("Zeitschlitze und Prioritäten", "Time slots and priorities"))
        g = QtWidgets.QGridLayout(d)
        g.addWidget(QtWidgets.QLabel(wort("Wiedergabe", "Playback")), 0, 0, 1, 2)
        self.platzwahl = QtWidgets.QComboBox()
        self.platzwahl.addItems([wort("Automatisch", "Automatic"), "TS 1", "TS 2", "TS 3", "TS 4",
                                 wort("Alle mischen", "Mix all")])
        wahl, pegel, stumm, kennungen = self._platzprofil()
        self.platzwahl.setCurrentIndex(wahl)
        g.addWidget(self.platzwahl, 0, 2, 1, 4)
        self.vorrang = QtWidgets.QLineEdit(kennungen)
        self.vorrang.setPlaceholderText(wort("SSI in Reihenfolge, mit Komma trennen",
                                              "SSI in priority order, comma separated"))
        self.vorrang.setMaxLength(256)
        g.addWidget(QtWidgets.QLabel(wort("Priorität bei Automatik", "Automatic priority")), 1, 0, 1, 2)
        g.addWidget(self.vorrang, 1, 2, 1, 4)
        self.historientitel = QtWidgets.QLabel()
        self.historientitel.setStyleSheet("font-weight: 600")
        g.addWidget(self.historientitel, 6, 0, 1, 6)
        self.historie = []
        self.platzfelder = []
        for i in range(4):
            status = QtWidgets.QLabel()
            status.setMinimumWidth(195)
            balken = QtWidgets.QProgressBar()
            balken.setRange(0, 100)
            balken.setTextVisible(False)
            balken.setFixedWidth(85)
            taste = QtWidgets.QCheckBox(wort("Stumm", "Mute"))
            taste.setChecked(stumm[i])
            laut = QtWidgets.QSlider(QtCore.Qt.Horizontal)
            laut.setRange(0, 100)
            laut.setValue(pegel[i])
            laut.setMinimumWidth(115)
            laut.setAccessibleName(f"TS {i+1} " + wort("Lautstärke", "Volume"))
            wert = QtWidgets.QLabel(f"{pegel[i]} %")
            self.platzfelder.append((status, balken, taste, laut, wert))
            zeile = QtWidgets.QLabel()
            zeile.setTextFormat(QtCore.Qt.RichText)
            self.historie.append(zeile)
            g.addWidget(QtWidgets.QLabel(f"TS {i+1}"), 7+i, 0)
            g.addWidget(zeile, 7+i, 1, 1, 5)
            for j, feld in enumerate((QtWidgets.QLabel(f"TS {i+1}"), status, balken, taste, laut, wert)):
                g.addWidget(feld, i+2, j)
            laut.valueChanged.connect(self._platzwerte)
            taste.toggled.connect(self._platzwerte)
        self.platzwahl.currentIndexChanged.connect(self._platzwerte)
        self.vorrang.textChanged.connect(self._platzwerte)
        hinweis = QtWidgets.QLabel(wort(
            "Die Auswahl gilt nur für die Wiedergabe. Bei aktiver Aufnahme wird jeder freigegebene Zeitschlitz separat mit 100 % Eingangspegel als MP3 gespeichert, auch wenn er stumm ist.",
            "Selection affects playback only. Recording saves each permitted slot to a separate MP3 at 100% input level, even when muted."))
        hinweis.setWordWrap(True)
        legende = QtWidgets.QLabel(wort(
            "● Jetzt aktiv (0,8 s)     ○ Früher aktiv     ► Zur Wiedergabe ausgewählt",
            "● Active now (0.8 s)     ○ Previously active     ► Selected for playback"))
        g.addWidget(legende, 11, 0, 1, 6)
        g.addWidget(hinweis, 12, 0, 1, 6)
        self._platzstatus()
        d.show()

    def _platzprofil(self):
        profil = self.fenster.config.get("zeitschlitze")
        if not isinstance(profil, dict):
            profil = {}
        def liste(name, standard, gültig):
            werte = profil.get(name)
            if isinstance(werte, list) and len(werte) == 4 and all(map(gültig, werte)):
                return werte
            return [standard] * 4
        wahl = profil.get("wahl")
        return (wahl if type(wahl) is int and 0 <= wahl <= 5 else 0,
                liste("pegel", 100, lambda x: type(x) is int and 0 <= x <= 100),
                liste("stumm", False, lambda x: type(x) is bool),
                str(profil.get("priorität", ""))[:256])

    def _platzwerte(self, *_):
        for _, _, _, laut, wert in self.platzfelder:
            wert.setText(f"{laut.value()} %")
        self.fenster.config["zeitschlitze"] = {
            "wahl": self.platzwahl.currentIndex(), "priorität": self.vorrang.text(),
            "pegel": [z[3].value() for z in self.platzfelder],
            "stumm": [z[2].isChecked() for z in self.platzfelder]}
        self._mischung()

    def _mischung(self):
        if self.mischer:
            wahl, pegel, stumm, text = self._platzprofil()
            self.mischer.wahl = wahl
            self.mischer.regler = tuple(0 if s else p for p, s in zip(pegel, stumm))
            self.mischer.priorität = tuple(dict.fromkeys(int(k) for k in re.split(r"[,;\s]+", text)
                                            if re.fullmatch(r"[0-9]{1,8}", k) and 0 < int(k) < 16777215))

    def _platzfrequenz(self, hz):
        self.platzverlauf = self.platzverläufe.setdefault(hz, Platzverlauf())
        self.platzverlauf.neuer_empfang()

    def _platzstand(self):
        return self.platzverlauf.stand(time.monotonic(), self.aktiv and self.dekoder is not None)

    def _platzstatus(self):
        if not self.platzdialog:
            return
        m = self.mischer
        backend = getattr(self.dekoder, "_live_audio_backend", None)
        sperren = getattr(backend, "gesperrt", [False] * 4)
        frequenz = getattr(self, "hz", 0)
        titel = wort("Nutzung seit Programmstart", "Usage since launch")
        if frequenz:
            titel += " · " + self.frequenz.locale().toString(frequenz/1e6, "f", 4) + " MHz"
        self.historientitel.setText(titel)
        for i, (bisher, live) in enumerate(self._platzstand()):
            felder = []
            for art, daten in NUTZUNG.items():
                if art not in bisher:
                    continue
                farbe = daten[3 if self.fenster.dunkel else 2]
                name = nutzungsname(art)
                inhalt = f"<b>● {name}</b>" if art in live else f"○ {name}"
                felder.append(f'<span style="color:{farbe}">{inhalt}</span>')
            self.historie[i].setText(" &nbsp; ".join(felder) or wort("Noch keine Aktivität", "No activity yet"))
        for i, (status, balken, *_) in enumerate(self.platzfelder):
            text = "—"
            if sperren[i] or (m and m.gesperrt[i]):
                text = wort("Verschlüsselung · gesperrt", "Encryption · blocked")
            elif m and time.monotonic() - m.zeiten[i] < .8:
                text = wort("Sprache", "Voice")
                if m.kennungen[i]:
                    text += f" · SSI {m.kennungen[i]}"
                if i in m.aktiv:
                    text = "► " + text
                if m.dateien and m.dateien[i].aufnahme:
                    text += " · MP3"
            status.setText(text)
            balken.setValue(round(m.pegel[i] * 100 / 32768) if m else 0)

    def _lautsprecher(self, *_):
        stumm = self.stummschalter.isChecked()
        wert = self.lautstärke.value()
        self.spieler.lautstärke = 0 if stumm else wert
        self.fenster.config.update(direkt_stumm=stumm, direkt_lautstärke=wert)
        self.stummschalter.setText(wort("Stumm", "Mute"))
        self.stummschalter.setToolTip(wort("Nur Wiedergabe stummschalten. Aufnahmen laufen weiter.",
                                          "Mute playback only. Recording continues."))
        name = wort("Lautstärke", "Volume")
        self.lautstärke.setAccessibleName(name)
        self.lautstärke.setToolTip(f"{name} · {wert} %")
        self.lautstärkewert.setText(f"{wert} %")

    def _automatische_aufnahme(self, ende=False):
        dekoder = self.dekoder
        if self.mischer:
            if ende:
                if dekoder is not None:
                    dekoder.mischer = None
                alt, self.mischer = self.mischer, None
                alt.beenden()
                return
            modus = "manuell" if self.aufnahme.isChecked() else (
                "auto" if self.spieler.regeln.get("auto_mp3") is True else "")
            try:
                self.mischer.aufnehmen(modus, self.spieler.regeln)
            except OSError as fehler:
                self.spieler.regeln["auto_mp3"] = False
                self.mischer.beenden()
                self.aufnahme.setChecked(False)
                self.fenster.statusBar().showMessage(str(fehler), 15000)
            return
        erlaubt = (not ende and self.spieler.regeln.get("auto_mp3") is True
                   and not self.aufnahme.isChecked() and not self.auswahl
                   and dekoder is not None and dekoder.direktpuffer is self.spieler.puffer
                   and self.spieler._stream)
        if not erlaubt and dekoder is not None:
            dekoder.auto_mp3 = None
        if erlaubt and self.auto_mp3 is None and ffmpeg_pfad():
            self.auto_mp3 = Sprachaufnahme(os.path.expanduser("~/TetraVoice"), self.spieler.regeln)
            dekoder.auto_mp3 = self.auto_mp3
        if self.auto_mp3 is not None:
            try:
                self.auto_mp3.aktualisieren(ende=not erlaubt)
            except OSError as fehler:
                self.spieler.regeln["auto_mp3"] = False
                if dekoder is not None:
                    dekoder.auto_mp3 = None
                self.auto_mp3 = None
                self.fenster.statusBar().showMessage(f"Auto-MP3 · {fehler}", 15000)
            if not erlaubt:
                self.auto_mp3 = None

    def _aufnahme_schalten(self, aktiv):
        if self.mischer:
            self._automatische_aufnahme()
            self._aufnahme_text()
            return
        self._automatische_aufnahme(ende=aktiv)
        try:
            if aktiv and self.spieler._stream and not self.auswahl:
                self.spieler.aufnahme_starten()
            elif not aktiv:
                self.spieler.aufnahme_sichern(ende=True)
        except OSError as fehler:
            self.aufnahme.setChecked(False)
            self.fenster.statusBar().showMessage(str(fehler), 10000)

        self._aufnahme_text()

    def _details_zeigen(self, sichtbar):
        self.technik.setArrowType(QtCore.Qt.DownArrow if sichtbar else QtCore.Qt.RightArrow)
        for feld in (self.bilanz, self.tonqualität, self.kanal):
            feld.setVisible(sichtbar)

    def kompaktmodus(self, aktiv):
        self.fenster.config["kompakt"] = aktiv
        self.instrumente.größe(aktiv)
        self.layout().setSpacing(2 if aktiv else 5)
        self.layout().setContentsMargins(4 if aktiv else 8, 2, 4 if aktiv else 8, 4)
        self.technik.setChecked(not aktiv)
        self.technik.setText("Audio" if aktiv else direkttext("Audiodetails"))
        for feld in (self.datei, self.letzte, self.filterinfo):
            feld.setVisible(not aktiv)
        self.protokoll.setMinimumHeight((2 if aktiv else 3)*self.fontMetrics().height()+10)
        self.audio.setObjectName("statusDetail" if aktiv else "statusValue")
        self.audio.style().unpolish(self.audio)
        self.audio.style().polish(self.audio)
        self.audio.updateGeometry()

    def _aufnahme_text(self):
        aktiv = self.aufnahme.isChecked()
        aufnahme = self.spieler._wav
        spuren = [a.aufnahme for a in self.mischer.dateien if a.aufnahme] if self.mischer else []
        if spuren:
            aufnahme = max(spuren, key=lambda a: a.anzahl)
        formatname = "MP3"
        if aktiv and aufnahme:
            sekunden = int(aufnahme.anzahl / aufnahme.rate)
            text = f"●  {formatname}  {sekunden//60:02d}:{sekunden%60:02d}"
        elif aktiv:
            text = "●  " + wort("Wartet", "Waiting") + " · " + formatname
        else:
            text = "○  " + wort("Aufnehmen", "Record") + " · " + formatname
        self.auto_status.setVisible(not aktiv and self.spieler.regeln.get("auto_mp3") is True)
        läuft = spuren or (self.auto_mp3 and self.auto_mp3.aufnahme)
        self.auto_status.setText(("●" if läuft else "○") + " Auto-MP3")
        self.auto_status.setToolTip(wort("Automatik unter „Aufnahmen“ ändern",
                                         "Change automatic recording under Recordings"))
        if self.aufnahme.text() != text:
            self.aufnahme.setText(text)
        # Auch vor dem ersten Zeichnen genügend Platz für die aktive Schrift reservieren.
        schrift = QtGui.QFont(self.aufnahme.font())
        schrift.setBold(True)
        metrik = QtGui.QFontMetrics(schrift)
        breite = max(metrik.horizontalAdvance(s) for s in (
            text, "●  MP3  88:88", "●  " + wort("Wartet", "Waiting") + " · MP3",
            "○  " + wort("Aufnehmen", "Record") + " · MP3"))
        self.aufnahme.setMinimumWidth(breite + 28)

    def _tabellensuche(self, *_):
        begriff = self.tabellensuche.text().strip().casefold()
        for reihe in range(self.tabelle.rowCount()):
            verborgen = bool(begriff) and not any(
                feld and begriff in feld.text().casefold()
                for feld in (self.tabelle.item(reihe, i) for i in range(6)))
            if self.tabelle.isRowHidden(reihe) != verborgen:
                self.tabelle.setRowHidden(reihe, verborgen)

    def _aktivität(self, jetzt):
        for schlüssel, zeit in list(self.frisch.items()):
            aktiv = jetzt-zeit < 3
            if not aktiv:
                del self.frisch[schlüssel]
            feld = self.zeilen.get(schlüssel)
            if feld is not None:
                farbe = QtGui.QColor("#144d50" if self.instrumente.dunkel else "#c9f4e9")
                wert = self.tabelle.item(feld.row(), 2)
                hintergrund = QtGui.QBrush(farbe) if aktiv else QtGui.QBrush()
                if wert.background() != hintergrund:
                    wert.setBackground(hintergrund)

    def eventFilter(self, objekt, ereignis):
        if ereignis.type() == QtCore.QEvent.MouseButtonDblClick and objekt is self.protokoll.viewport():
            self.protokoll.setTextCursor(self.protokoll.cursorForPosition(ereignis.pos()))
            self.mehr.setChecked(True)
            return True
        return super().eventFilter(objekt, ereignis)

    def _detail_umschalten(self, offen):
        self.mehr.setArrowType(QtCore.Qt.DownArrow if offen else QtCore.Qt.RightArrow)
        self.detailfeld.setVisible(offen)
        if not offen:
            self.protokoll.moveCursor(QtGui.QTextCursor.End)
        self._detailtext()

    def _detailtext(self):
        if not hasattr(self, "detailfeld"):
            return
        daten = self.protokoll.textCursor().block().userData()
        if not self.mehr.isChecked() or daten is None:
            self.detailfeld.clear()
            return
        kopf, typ, art, text, roh = daten.eintrag
        inhalt = (direkttext(kopf) + direkttext(typ) + " · " +
                  direkttext(MELDUNGSARTEN.get(art, art)) + "\n" + direkttext(text) +
                  ("\n" + roh if self.rohdaten.isChecked() and roh != text else ""))
        if self.detailfeld.toPlainText() != inhalt:
            self.detailfeld.setPlainText(inhalt)

    def _protokoll_schreiben(self, einträge, neu=False):
        auswahl = self.protokoll.textCursor().block()
        daten = auswahl.userData()
        merken = daten.eintrag if daten is not None and self.mehr.isChecked() else None
        if neu:
            self.protokoll.clear()
        farben = (("#68dcd3", "#9bc5ff", "#d9abff", "#ffcb7c") if self.instrumente.dunkel
                  else ("#00685f", "#14599e", "#70359e", "#984800"))
        cursor = QtGui.QTextCursor(self.protokoll.document())
        cursor.movePosition(QtGui.QTextCursor.End)
        cursor.beginEditBlock()
        for eintrag in einträge:
            kopf, typ, art, text, roh = eintrag
            if art in self.verborgen:
                continue
            if not self.protokoll.document().isEmpty():
                cursor.insertBlock()
            index = {"text": 0, "kurzdaten": 0, "ruf": 1, "quittung": 2, "verkehr": 3}.get(art)
            if index is None:
                index = {"SDS": 0, "Rufsteuerung": 1, "Mobilität": 2, "CRC": 3}.get(typ)
            formatierung = QtGui.QTextCharFormat()
            if index is not None:
                formatierung.setForeground(QtGui.QColor(farben[index]))
            zeile = self._sichtbarer_text([eintrag])
            cursor.insertText(zeile.replace("\n", "  "), formatierung)
            daten = QtGui.QTextBlockUserData()
            daten.eintrag = eintrag
            cursor.block().setUserData(daten)
            if neu and eintrag is merken:
                auswahl = cursor.block()
        cursor.endEditBlock()
        if merken is not None and auswahl.isValid() and auswahl.userData() is not None and auswahl.userData().eintrag is merken:
            if self.protokoll.textCursor().block() != auswahl:
                self.protokoll.setTextCursor(QtGui.QTextCursor(auswahl))
        elif self.mehr.isChecked():
            self.protokoll.moveCursor(QtGui.QTextCursor.End)
        self._detailtext()

    def _direktwahl(self, hz):
        if self.suche or not 24000000 <= hz <= 1766000000:
            self.fenster.statusBar().showMessage(direkttext("Frequenz derzeit nicht wählbar"), 5000)
            return
        # Ein Kanalwechsel beendet nur den alten Decoder, nicht die Sitzung.
        self.modus.setCurrentIndex(1)
        self.unternehmen.setCurrentIndex(0)
        self.frequenz.setValue(hz / 1e6)
        self.unternehmen.setCurrentIndex(max(0, self.unternehmen.findData(hz)))
        if self.aktiv:
            self.wechsel.stop()
            self.einzeln = True
            self.warteschlange = [{"frequency_hz": hz, **self.empfangsprofile.get(hz, {})}]
            self._weiter()

    def _favoriten(self):
        hz = getattr(self, "hz", None) if self.aktiv else None
        if not hz and self.modus.currentIndex() == 1:
            hz = round(self.frequenz.value() * 1e6)
        self.fenster._favoritenmenü(self.sender(), hz, self._direktwahl)

    def _spektrum(self):
        if self.diagramm is None:
            self.diagramm = QtWidgets.QDialog(self)
            self.diagramm.resize(760, 500)
            layout = QtWidgets.QVBoxLayout(self.diagramm)
            leiste = QtWidgets.QHBoxLayout()
            layout.addLayout(leiste)
            self.kurve = SpectrumCanvas()
            if not isinstance(self.fenster.config.get("kanalanzeige"), dict):
                self.fenster.config["kanalanzeige"] = {}
            self.kurve.optionen = self.fenster.config["kanalanzeige"]
            self.spektrumhinweis = QtWidgets.QLabel()
            layout.addWidget(self.spektrumhinweis)
            self.kanalfelder = {}
            for k, titel, standard in (("automatik", "Autopegel", True), ("glätten", "Glätten", True),
                                       ("wasserfall", "Wasserfall", True)):
                feld = QtWidgets.QCheckBox(anzeigetext(titel))
                feld.setChecked(bool(self.kurve.optionen.get(k, standard)))
                feld.toggled.connect(lambda aktiv, key=k: self._kanaloption(key, aktiv))
                self.kanalfelder[titel] = feld
                leiste.addWidget(feld)
            self.punkt = QtWidgets.QLabel()
            leiste.addWidget(self.punkt, 1)
            layout.addWidget(self.kurve)
            self.kurve.markiert.connect(self._punkt)
            self.kurve.abstimmen.connect(self._direktwahl)
            self.kurve.merken.connect(self.fenster._merken)
            self.kurve.setToolTip(self.fenster.canvas.toolTip())
            layout.addWidget(QtWidgets.QLabel(copyright_text()))
        self._diagrammtexte()
        if self.kanaldaten is not None:
            self.kurve.update_spectrum(*self.kanaldaten)
            self.kanaldaten = None
        self.kurve.design(self.fenster.dunkel)
        self.diagramm.show()
        self.diagramm.raise_()

    def _spektrum_leeren(self):
        self.kanaldaten = self.spektrumzeit = None
        if self.diagramm:
            self.kurve.update_spectrum([], [])
            self.punkt.clear()
            self._spektrumhinweis()

    def _spektrumhinweis(self):
        text = "Gefilterter Kanal · 256 Messpunkte" if self.spektrumzeit is not None else (
            "Warte auf Kanaldaten des Kanalfilters" if self.aktiv else "Kein laufender Empfang")
        self.spektrumhinweis.setText(direkttext(text))

    def _diagrammtexte(self):
        self._spektrumhinweis()
        self.diagramm.setWindowTitle(direkttext("Kanalspektrum"))
        for titel, feld in self.kanalfelder.items():
            feld.setText(anzeigetext(titel))
        self.kurve.setToolTip(self.fenster.canvas.toolTip())
        self.kurve.zeichnen()

    def _kanaloption(self, key, aktiv):
        self.kurve.optionen[key] = aktiv
        self.kurve.zeichnen()

    def _punkt(self, hz):
        self.punkt.setText(f"{_zahl(hz / 1e6, 6)} MHz")
        self.kurve.markierung.set_xdata([hz, hz])
        self.kurve.markierung.set_visible(True)
        self.kurve.draw_idle()

    def _kanalspektrum(self, rate, werte):
        if self.sender() is not self.dekoder or not self.aktiv or not np.isfinite(werte).all():
            return
        self.spektrumzeit = time.monotonic()
        x = self.hz + np.fft.fftshift(np.fft.fftfreq(len(werte), 1 / rate))
        if self.diagramm and self.diagramm.isVisible():
            self._spektrumhinweis()
            self.kurve.update_spectrum(x, werte)
        else:
            self.kanaldaten = x, werte

    def audiobericht(self):
        puffer = self.spieler.puffer
        leer, warten, lücken = puffer.diagnose()
        zeilen = [direkttext(puffer.anzeige()[0]),
                  f"{direkttext('Ohne PCM')} · {leer} ms",
                  f"{direkttext('Wiederauffüllen')} · {warten} ms"]
        if lücken:
            zeilen.append(direkttext("Nr. · PCM-Abstand · Ohne PCM · Warteziel · Pufferziel (ms)"))
            zeilen.extend(" · ".join(map(str, eintrag)) for eintrag in lücken)
        _, _, eingänge = self.kanalmessung.stand()
        _, _, ausgänge = puffer.messung.stand()
        zeilen.extend(["", direkttext("Lieferpausen über 500 ms · einschließlich möglicher Funkpausen"),
                       direkttext("Längste digitale Stille") + f" · {puffer.pauseninfo()[2]} ms"])
        zeilen.append(direkttext("FUNK → WINDOWS → PCM im Wiedergabepuffer"))
        zeilen.append(direkttext("Rückkehr · Messpunkt · vorherige Lieferphase (ms) · Abstand (ms)"))
        # Die beiden Leser für Status und Audio laufen unabhängig voneinander.
        for _, zeit, ort, phase, pause in sorted(eingänge + ausgänge):
            zeilen.append(f"{zeit} · {ort} · {phase} · {pause}")
        return zeilen

    def _ton_starten(self, dekoder):
        mischer = Vierkanalton(self.spieler.reserve_ms) if _windows_live_ordner() else None
        if not self.spieler.start(record=False, mischer=mischer):
            dekoder.direktton = False
            self.tonstatus = "Audioausgang nicht verfügbar"
            return
        self.mischer = dekoder.mischer = mischer
        self._mischung()
        dekoder.direktpuffer = self.spieler.puffer
        self._aufnahme_schalten(self.aufnahme.isChecked())
        self.tonbytes = self.maximum = 0

    def _stumm(self):
        if self.sender() is self.dekoder:
            self.dekoder.direktpuffer = None
            self._automatische_aufnahme(ende=True)
            self.rufanzeige.rufe.clear()
            self.spieler.stop()
            self.tonzeit = 0
            self.tonstatus = "Verschlüsselungshinweis · vorsorglich stumm"

    def _ton(self, daten):
        if self.auswahl or self.sender() is not self.dekoder or not self.aktiv or not daten:
            return
        if not self.spieler._stream and not self.spieler.start(record=False):
            self.tonstatus = "Audioausgang nicht verfügbar"
            return
        if self.aufnahme.isChecked() and not self.spieler._wav:
            self._aufnahme_schalten(True)
        self.spieler.process(daten)

    def _alle_meldungen(self):
        for aktion in self.meldungsfilter.values():
            with QtCore.QSignalBlocker(aktion):
                aktion.setChecked(False)
        self._filter_aktualisieren()

    def _filter_aktualisieren(self):
        self.verborgen = {art for art, aktion in self.meldungsfilter.items() if aktion.isChecked()}
        self.fenster.config["ausgeblendete_meldungen"] = sorted(self.verborgen)
        anzahl = len(self.verborgen)
        _direkt_setzen(self.ausblenden, f"Ausblenden ({anzahl})" if anzahl else "Ausblenden")
        self.ausblenden.setToolTip(direkttext("\n".join(MELDUNGSARTEN[art] for art in sorted(self.verborgen))
                                   or "Markierte Meldungsarten werden nur im Protokoll ausgeblendet."))
        self.alles_zeigen.setEnabled(bool(anzahl))
        self.protokoll.setPlaceholderText(direkttext("Filter aktiv · Keine sichtbaren Meldungen."
                                          if anzahl else "Hier erscheinen Steuerdaten und Textmeldungen."))
        self._ansicht_wechseln()

    def _sichtbarer_text(self, einträge):
        roh = self.rohdaten.isChecked()
        zeilen = []
        for kopf, typ, art, text, daten in einträge:
            if art in self.verborgen:
                continue
            inhalt = text if text == daten else direkttext(text)
            if roh:
                inhalt = direkttext(typ) + "  ·  " + daten
            zeilen.append(direkttext(kopf) + inhalt)
        return "\n".join(zeilen)

    def _ansicht_wechseln(self):
        self._protokoll_schreiben(self.verlauf, True)
        if not self.mehr.isChecked():
            self.protokoll.moveCursor(QtGui.QTextCursor.End)

    def _anzeigen(self):
        self._automatische_aufnahme()
        jetzt = time.monotonic()
        if self.aktiv and self.dekoder is not None:
            _direkt_setzen(self.empfangsanzeige, self.dekoder.empfangsqualität.signalanzeige())
        if self.spektrumzeit is not None and jetzt - self.spektrumzeit > 1.5:
            self._spektrum_leeren()
        if self.pegelzeit is not None and jetzt - self.pegelzeit > 1.5:
            self._pegel_leeren()
        spitze = 0
        if self.spieler._stream:
            if self.spieler._wav:
                try:
                    self.spieler.aufnahme_sichern()
                except OSError as fehler:
                    self.aufnahme.setChecked(False)
                    self.fenster.statusBar().showMessage(str(fehler), 10000)
            if self.mischer:
                m = self.mischer
                werte = [p.pegel() for p in m.puffer]
                m.pegel = [w[2] for w in werte]
                menge = sum(w[0] for w in werte)
                zeit = max((w[1] for w in werte if w[1] is not None), default=None)
                spitze = max(m.pegel)
                maximum = max(w[3] for w in werte)
                index = m.aktiv[0] if m.aktiv else max(range(4), key=m.zeiten.__getitem__)
                self.spieler.puffer = m.puffer[index]
                empf = getattr(self.dekoder, "_live_audio_backend", None)
                if isinstance(empf, ZeitschlitzDecoder):
                    self.kanalmessung = empf.kanäle[index].messung
            else:
                menge, zeit, spitze, maximum = self.spieler.puffer.pegel()
            if zeit is not None and menge != self.tonbytes:
                self.tonbytes, self.tonzeit, self.maximum = menge, zeit, maximum
                self.letzter_ton = time.strftime("%H:%M:%S", time.localtime(time.time() - (jetzt - zeit)))
                art = "Audio" if spitze else "Digitale Stille"
                self.tontext = f"{art} · {self.letzter_ton} · 8 kHz mono · Spitze {spitze / 32768:.1%}"
                self.tonstatus = "Warte auf weitere Audiodaten"
        self._platzstatus()
        decoder = self.dekoder if self.aktiv else None
        self.instrumente.messen(jetzt, getattr(decoder, "empfangsqualität", None),
                                getattr(decoder, "_live_audio_backend", None), spitze, self._platzstand())
        self._aufnahme_text()
        if not self.geändert:
            self._aktivität(jetzt)
        ton = self.tontext if self.tonzeit and jetzt-self.tonzeit < 1 else self.tonstatus
        _direkt_setzen(self.audio, "Kennungsfilter · stumm" if self.auswahl else ton)
        _direkt_setzen(self.sprecher, self.rufanzeige.text())
        if self.spieler._stream and self.tonbytes:
            qualität, ausgegeben = self.spieler.puffer.anzeige()
            _direkt_setzen(self.tonqualität, (f"TS {index+1} · " if self.mischer else "") + qualität)
            _direkt_setzen(self.bilanz, f"Ausgegeben {ausgegeben/16000:.2f} s   ·   Maximalpegel {self.maximum/32768:.1%}   ·   Zuletzt {self.letzter_ton}")
        elif not self.spieler._stream:
            _direkt_setzen(self.tonqualität, f"Audio bereit · Vorpuffer {Audiopuffer.START_MS + self.spieler.reserve_ms} ms · {DecodedAudioPlayer.BLOCK_MS} ms je Block" if not self.auswahl else "Audio stumm")
        aktiv = [f"{art} {wert}" for art, (wert, zeit) in self.aktuell.items() if jetzt-zeit < 3]
        _direkt_setzen(self.kanal, "Kanalaktivität · " + ("   ·   ".join(aktiv) or "—"))
        if self.meldungen:
            self.verlauf.extend(self.meldungen)
            self._protokoll_schreiben(self.meldungen)
            self.meldungen.clear()
            leiste = self.protokoll.verticalScrollBar()
            if not self.mehr.isChecked() and not self.protokoll.textCursor().hasSelection():
                self.protokoll.moveCursor(QtGui.QTextCursor.End)
                leiste.setValue(leiste.maximum())
        self._funde_speichern()
        if not self.geändert:
            return
        self.tabelle.setSortingEnabled(False)
        for schlüssel in self.geändert:
            hz, art, wert = schlüssel
            anker = self.zeilen.get(schlüssel)
            reihe = anker.row() if anker is not None else self.tabelle.rowCount()
            if reihe == self.tabelle.rowCount():
                self.tabelle.insertRow(reihe)
            for spalte, inhalt in enumerate((f"{hz/1e6:.4f} MHz".replace(".", ","), art, wert, *self.daten[schlüssel], self._netztext(hz))):
                feld = Tabellenwert(direkttext(inhalt))
                feld.setData(QtCore.Qt.UserRole + 20, str(inhalt))
                if spalte == 5:
                    feld.setToolTip(feld.text())
                feld.setData(QtCore.Qt.UserRole, hz)
                self.tabelle.setItem(reihe, spalte, feld)
            self.zeilen[schlüssel] = self.tabelle.item(reihe, 0)
        self.tabelle.setSortingEnabled(True)
        if self.tabellensuche.text():
            self._tabellensuche()
        self._aktivität(jetzt)
        self.tabelle.doItemsLayout()
        if self.tabelle.horizontalHeader().sortIndicatorSection() < 0 and not self.tabellensuche.text():
            self.tabelle.scrollToItem(self.zeilen[schlüssel], QtWidgets.QAbstractItemView.EnsureVisible)
        anzahl, zeit = self.daten[schlüssel]
        _direkt_setzen(self.letzte, f"Zuletzt · {zeit} · {hz/1e6:.4f} MHz · {art} {wert} · {anzahl} Meldungen".replace(".", ","))
        self.geändert.clear()
        if not self.ablage:
            return
        try:
            os.makedirs(os.path.dirname(self.ablage), exist_ok=True)
            with open(self.ablage+".tmp", "w", encoding="utf-8-sig", newline="") as datei:
                ausgabe = csv.writer(datei, delimiter=";")
                ausgabe.writerow(["Frequenz (Hz)", "Typ", "Kennung", "Meldungen", "Zuletzt", "Netzinhaber"])
                for schlüssel, werte in self.daten.items():
                    ausgabe.writerow((*schlüssel, *werte, self._netztext(schlüssel[0])))
            os.replace(self.ablage+".tmp", self.ablage)
        except OSError:
            _direkt_setzen(self.datei, "Speichern fehlgeschlagen · " + self.ablage)

    def _ende(self):
        if self.sender() is self.dekoder:
            self.stoppen()
            _direkt_setzen(self.status, "Decoder beendet. Stick und Decoderinstallation prüfen.")

    def _trennen(self):
        self._automatische_aufnahme(ende=True)
        self._spektrum_leeren()
        if self.dekoder:
            alt, self.dekoder = self.dekoder, None
            alt.direktpuffer = None
            alt.stop()
            alt.deleteLater()
        self.spieler.stop()
        self._zurücksetzen()

    def stoppen(self):
        self.aktiv = False
        self.wechsel.stop()
        if self.suche:
            self.suche.stop()
        self._trennen()
        self.aufnahme.setChecked(False)
        self._anzeigen()
        _direkt_setzen(self.status, "Empfang gestoppt · Doppelklick auf eine Kennung übernimmt die Frequenz.")
        self._bedienung()



class MainWindow(QtWidgets.QMainWindow):
    """Hauptfenster der Anwendung."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{anzeigetext(APP_WINDOW_TITLE)} · {PROGRAMMVERSION}")
        fläche = self.screen().availableGeometry()
        self.resize(min(1240, int(fläche.width() * 0.94)), min(840, int(fläche.height() * 0.9)))
        self.app_icon = _create_app_icon()
        self.setWindowIcon(self.app_icon)
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.setWindowIcon(self.app_icon)

        # Widgets, die in mehreren Tabs verwendet werden
        self.start_btn = QtWidgets.QPushButton(
            QtWidgets.QApplication.style().standardIcon(QtWidgets.QStyle.SP_MediaPlay),
            "Starten",
        )
        self.stop_btn = QtWidgets.QPushButton(
            QtWidgets.QApplication.style().standardIcon(QtWidgets.QStyle.SP_MediaStop),
            "Stopp",
        )
        self.freq_label = QtWidgets.QLabel("Frequenz: k. A.")

        self.canvas = SpectrumCanvas()
        if sys.platform == "win32":
            _hinweis_setzen(self.canvas, "Windows: Spitzenpegel je Messintervall (rtl_power -P).")
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setLineWrapMode(QtWidgets.QPlainTextEdit.WidgetWidth)
        self.log.setWordWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.freq_list = QtWidgets.QListWidget()

        self.activity_led = LEDIndicator()

        self.device_box = QtWidgets.QComboBox()
        self.refresh_devices()

        self.freq_range_box = QtWidgets.QComboBox()
        self.freq_range_box.addItem(TETRA_ALL_RANGES_LABEL, None)
        for label, start_hz, end_hz in TETRA_DEFAULT_RANGES:
            self.freq_range_box.addItem(label, (start_hz, end_hz))
        self.freq_range_box.setMinimumContentsLength(28)

        self.agc_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.agc_slider.setRange(5000, 20000)
        self.agc_slider.setValue(10000)
        self.agc_value = QtWidgets.QLabel(str(self.agc_slider.value()))

        # Konfiguration muss während der Tab-Erstellung verfügbar sein
        self.config = {
            "theme": "system",
            "telegram_token": "",
            "telegram_chat": "",
            "scheduler_interval": 15,
            "scheduler_enabled": False,
            "ppm": 0,
            "gain": "max",
            "audio_agc_level": 10000,
            "freq_range_label": "",
            "talkgroups": {},
            "selected_talkgroups": [],
            "talkgroup_filter_enabled": False,
            "calibration_ref_mhz": 99.2,
            "calibration_search_khz": 180,
            "calibrate_on_start": True,
            "tetra_probe_all_candidates": True,
            "tetra_max_candidates": 0,
            "audio_mode": "safe",
            "record_audio": False,
            "log_decoder_lines": False,
            "monitor_cycle_delay_sec": 5,
            "ui_profile_version": 3,
        }
        self.config.update(load_config())
        self.canvas.optionen = self.config.setdefault("spektrumanzeige", {})
        if not isinstance(self.canvas.optionen, dict):
            self.canvas.optionen = self.config["spektrumanzeige"] = {}
        self.aufnahmeoptionen = geprüfte_regeln(self.config.get("aufnahmeverwaltung"))
        self.config["aufnahmeverwaltung"] = self.aufnahmeoptionen
        self.favoriten = self.config.setdefault("frequenzfavoriten", {})
        if not self._gültige_favoriten(self.favoriten):
            self.favoriten = self.config["frequenzfavoriten"] = {}
        self.auswahl_hz = None
        sprache_festlegen(startsprache(self.config.get("language")))
        self.config["language"] = aktuelle_sprache()
        profil_version = int(self.config.get("ui_profile_version", 0) or 0)
        if profil_version < 2:
            self.config["calibrate_on_start"] = True
            self.config["ui_profile_version"] = 2
        if profil_version < 3:
            self.config["record_audio"] = False
            self.config["log_decoder_lines"] = False
            self.config["ui_profile_version"] = 3
        if abs(float(self.config.get("calibration_ref_mhz", 99.2)) - 421.0375) < 0.0001:
            self.config["calibration_ref_mhz"] = 99.2
        if int(self.config.get("calibration_search_khz", 180)) == 100:
            self.config["calibration_search_khz"] = 180
        self.config["gain"] = _normalize_gain_setting(self.config.get("gain", "max"))
        self.agc_slider.setValue(int(self.config.get("audio_agc_level", 10000)))
        gespeicherter_bereich = str(self.config.get("freq_range_label", ""))
        if gespeicherter_bereich:
            index = self.freq_range_box.findText(gespeicherter_bereich)
            if index >= 0:
                self.freq_range_box.setCurrentIndex(index)

        self.manual_lock = False
        self.tetra_signal_search = None
        self._signal_search_rows = {}
        self._overview_signal_rows = {}
        self.calibration_worker = None
        self._calibration_failed = False
        self._closing = False
        self.monitoring_active = False
        self.monitor_timer = QtCore.QTimer(self)
        self.monitor_timer.setSingleShot(True)
        self.monitor_timer.timeout.connect(self._run_monitoring_cycle)

        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self._build_modern_tabs()

        central = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(central)
        lay.setContentsMargins(10, 10, 10, 6)
        lay.setSpacing(6)
        lay.addWidget(self.tabs)
        self.footer_label = QtWidgets.QLabel(_copyright_text())
        self.footer_label.setObjectName("footerLabel")
        self.footer_label.setAlignment(QtCore.Qt.AlignRight)
        lay.addWidget(self.footer_label)
        self.setCentralWidget(central)
        self._sprachtexte_erfassen()
        self._oberfläche_übersetzen()

        self.scanner = SDRScanner(
            device=self.device_box.currentText(),
            ppm=self.config.get("ppm", 0),
            gain=self.config.get("gain", "max"),
            parent=self,
        )
        self.player = AudioPlayer(
            device=self.device_box.currentText(),
            ppm=self.config.get("ppm", 0),
            gain=self.config.get("gain", "max"),
            parent=self,
        )
        self.decoder = TetraDecoder(ppm=self.config.get("ppm", 0), parent=self)
        self.dec_audio_player = DecodedAudioPlayer(parent=self)
        self.player.regeln = self.dec_audio_player.regeln = self.aufnahmeoptionen
        self._encrypted_notice_shown = False

        self.startkalibrierung = QtCore.QTimer(self)
        self.startkalibrierung.setSingleShot(True)
        self.startkalibrierung.timeout.connect(self._start_calibration_on_start)
        self.phasenwechsel = QtCore.QTimer(self)
        self.phasenwechsel.setSingleShot(True)
        self.phasenwechsel.timeout.connect(self._run_decode_phase)
        self.zyklusende = QtCore.QTimer(self)
        self.zyklusende.setSingleShot(True)
        self.zyklusende.timeout.connect(self._zyklus_beenden)
        self.scheduler_timer = QtCore.QTimer(self)
        self.scheduler_timer.timeout.connect(self.run_scheduled_cycle)

        self.update_scheduler()

        self.agc_slider.valueChanged.connect(self._update_agc)
        self.ppm_spin.valueChanged.connect(self._update_ppm)
        self.freq_range_box.currentIndexChanged.connect(self._on_freq_range_change)
        self.rf_gain_spin.valueChanged.connect(self._update_rf_gain)
        self.rf_gain_max_cb.toggled.connect(self._toggle_rf_gain_max)
        self.ref_freq_spin.valueChanged.connect(
            lambda value: self.config.__setitem__("calibration_ref_mhz", float(value))
        )
        self.cal_span_spin.valueChanged.connect(
            lambda value: self.config.__setitem__("calibration_search_khz", int(value))
        )
        self.calibrate_on_start_cb.toggled.connect(
            lambda checked: self.config.__setitem__("calibrate_on_start", bool(checked))
        )
        self.ppm_cal_btn.clicked.connect(lambda: self.start_calibration("ppm"))
        self.gain_cal_btn.clicked.connect(lambda: self.start_calibration("gain"))
        self.full_cal_btn.clicked.connect(lambda: self.start_calibration("both"))
        self.probe_all_candidates_cb.toggled.connect(self._on_probe_all_candidates_change)
        self.max_candidates_spin.valueChanged.connect(
            lambda value: self.config.__setitem__("tetra_max_candidates", int(value))
        )
        self.start_btn.clicked.connect(self.start)
        self.stop_btn.clicked.connect(self.stop)
        self.freq_list.itemDoubleClicked.connect(self._select_frequency_from_list)
        self.scanner.spectrum_ready.connect(self._update_scan_results)
        self.scanner.frequency_selected.connect(self.update_frequency)
        self.scanner.scanfehler.connect(self._scanfehler)

        self.decoder.output.connect(self._append_tetra)
        self.decoder.meldung.connect(self._append_decoder_meldung)
        self.decoder.finished.connect(self._decoder_finished)
        self.decoder.audio.connect(self.dec_audio_player.process)
        self.decoder.encrypted.connect(self._encrypted_signal)

        self.tetra_start_btn.clicked.connect(self.start_decoding)
        self.tetra_stop_btn.clicked.connect(self.stop_decoding)
        self.tetra_search_btn.clicked.connect(self.start_tetra_signal_search)
        self.tetra_search_stop_btn.clicked.connect(self.stop_tetra_signal_search)
        self.decode_selected_signal_btn.clicked.connect(self.decode_selected_signal_candidate)
        self.signal_search_table.itemDoubleClicked.connect(
            self._decode_signal_candidate_from_item
        )
        self.overview_channel_table.itemDoubleClicked.connect(
            self._decode_signal_candidate_from_item
        )
        self.overview_monitor_btn.toggled.connect(self._toggle_monitoring)
        self.overview_search_btn.clicked.connect(self.start_tetra_signal_search)
        self.overview_stop_search_btn.clicked.connect(self.stop_tetra_signal_search)
        self.overview_decode_btn.clicked.connect(self.decode_selected_signal_candidate)
        self.overview_calibrate_btn.clicked.connect(lambda: self.start_calibration("both"))
        self.overview_start_scan_btn.clicked.connect(self.start)
        self.overview_stop_btn.clicked.connect(self.stop)
        self.audio_mode_combo.currentIndexChanged.connect(self._on_audio_mode_change)
        self.play_audio_cb.toggled.connect(self._toggle_dec_audio)
        self.record_audio_cb.toggled.connect(
            lambda checked: self.config.__setitem__("record_audio", bool(checked))
        )
        self.log_decoder_lines_cb.toggled.connect(
            lambda checked: self.config.__setitem__("log_decoder_lines", bool(checked))
        )

        self.theme_combo.currentIndexChanged.connect(self._on_theme_change)
        self.scheduler_enable_cb.toggled.connect(self.update_scheduler)
        self.scheduler_interval_spin.valueChanged.connect(self.update_scheduler)
        self.export_cells_btn.clicked.connect(self.export_cells_csv)
        self.token_edit.textChanged.connect(lambda t: self.config.__setitem__("telegram_token", t))
        self.chat_edit.textChanged.connect(lambda t: self.config.__setitem__("telegram_chat", t))
        self.talkgroup_select_all_btn.clicked.connect(
            lambda: self._set_all_talkgroup_selection(True)
        )
        self.talkgroup_select_none_btn.clicked.connect(
            lambda: self._set_all_talkgroup_selection(False)
        )
        self.talkgroup_filter_cb.toggled.connect(self._on_talkgroup_filter_change)

        self._update_ppm(self.ppm_spin.value())
        self._apply_gain_setting(self.config.get("gain", "max"))
        self._update_agc(self.agc_slider.value())
        self.apply_theme(self.config.get("theme", "system"))
        self.designuhr = QtCore.QTimer(self)
        self.designuhr.timeout.connect(self._system_design)
        self.designuhr.start(3000)
        self._refresh_dashboard_status()

        self.freq_history = deque(maxlen=10)
        self.scan_results = {}
        self.current_frequency = None
        self.current_tune_frequency = None
        self.current_xlate_hz = 0.0
        self.current_iq_mode = "normal"
        self.cells = {}
        self.packet_counts = {}
        self.talkgroups = {}
        self.decoder_data = deque(maxlen=1000)
        self.network_infos = {}
        self.selected_talkgroups = set()
        self._load_talkgroups_from_config()
        self._load_selected_talkgroups_from_config()
        self._update_talkgroups_table()
        self._refresh_dashboard_status()

        self.talkgroup_table.itemChanged.connect(self._handle_talkgroup_selection_change)

        if CONFIG_FILE in _ladefehler:
            QtWidgets.QMessageBox.warning(self, "TETRA Decode", anzeigetext(
                "Profil nicht lesbar. Änderungen werden bis zum Neustart nicht gespeichert."
            ))
        self.setup_worker = None
        missing_cmds, missing_mods, missing_optional = SetupWorker.detect_missing_requirements()
        decoder_notice = SetupWorker.decoder_notice()
        if decoder_notice:
            self.log.appendPlainText(anzeigetext(decoder_notice))
        if missing_cmds or missing_mods or missing_optional:
            self.log.appendPlainText(anzeigetext("Starte automatische Pr\u00fcfung der Zusatzprogramme..."))
            if missing_cmds:
                self.log.appendPlainText(
                    anzeigetext("Fehlende Programme: " + ", ".join(sorted(missing_cmds)))
                )
            if missing_mods:
                self.log.appendPlainText(
                    anzeigetext("Fehlende Python-Module: " + ", ".join(sorted(missing_mods)))
                )
            if missing_optional:
                self.log.appendPlainText(
                    anzeigetext("Fehlende Zusatzwerkzeuge: " + ", ".join(sorted(missing_optional)))
                )

            self.setup_worker = SetupWorker()
            self.setup_worker.log.connect(lambda text: self.log.appendPlainText(anzeigetext(text)))
            self.setup_worker.log.connect(logger.info)
            self.setup_worker.finished.connect(
                lambda: self.log.appendPlainText(anzeigetext("Setup abgeschlossen"))
            )
            self.setup_worker.start()
        else:
            if decoder_notice:
                self.log.appendPlainText(anzeigetext("Alle installierten Basiswerkzeuge wurden gefunden."))
            else:
                self.log.appendPlainText(
                    anzeigetext("Alle ben\u00f6tigten Zusatzprogramme wurden bereits gefunden.")
                )

        if self.config.get("calibrate_on_start", False):
            self.startkalibrierung.start(1500)

    def schnellstart_einrichten(self):
        self.erweitert = QtWidgets.QCheckBox("Erweitert")
        self.schnell = Schnellstart(self)
        layout = self.centralWidget().layout()
        kopf = QtWidgets.QHBoxLayout()
        self.direkttitel = QtWidgets.QLabel()
        self.direkttitel.setObjectName("appTitle")
        kopf.addWidget(self.direkttitel)
        kopf.addStretch()
        self.sprachwahl_oben = QtWidgets.QComboBox()
        for i in range(self.sprachwahl.count()):
            self.sprachwahl_oben.addItem(self.sprachwahl.itemText(i), self.sprachwahl.itemData(i))
        self.sprachwahl_oben.setCurrentIndex(self.sprachwahl.currentIndex())
        self.sprachwahl_oben.currentIndexChanged.connect(self.sprachwahl.setCurrentIndex)
        self.design_oben = QtWidgets.QComboBox()
        breite = self.design_oben.fontMetrics().horizontalAdvance("System")
        self.design_oben.setMinimumWidth(breite + 60)
        self.design_oben.view().setMinimumWidth(breite + 100)
        self.design_oben.addItems(["System", "Hell", "Dunkel"])
        self.design_oben.setCurrentIndex(self.theme_combo.currentIndex())
        self.design_oben.currentIndexChanged.connect(self.theme_combo.setCurrentIndex)
        self.theme_combo.currentIndexChanged.connect(self.design_oben.setCurrentIndex)
        kopf.addWidget(self.design_oben)
        self.kompakt = QtWidgets.QCheckBox()
        self.kompakt.toggled.connect(self.schnell.kompaktmodus)
        self.kompakt.setChecked(bool(self.config.get("kompakt", False)))
        kopf.addWidget(self.kompakt)
        kopf.addWidget(self.sprachwahl_oben)
        kopf.addWidget(self.erweitert)
        layout.insertLayout(0, kopf)
        self._kopf_übersetzen()
        layout.insertWidget(1, self.schnell)
        self.tabs.hide()
        self.startkalibrierung.stop()
        self.erweitert.toggled.connect(self._ansicht)

    def _kopf_übersetzen(self):
        self.direkttitel.setText(direkttext("TETRA · Direktempfang"))
        self.erweitert.setText(direkttext("Erweitert"))
        self.kompakt.setText(wort("Kompakt", "Compact"))
        self.design_oben.setAccessibleName(wort("Design", "Theme"))
        for i, name in enumerate(("System", "Hell", "Dunkel")):
            self.design_oben.setItemText(i, anzeigetext(name))
        self.sprachwahl_oben.setAccessibleName(anzeigetext("Sprache:").rstrip(":"))
        self.sprachwahl_oben.setToolTip(self.sprachwahl.toolTip())
        with QtCore.QSignalBlocker(self.sprachwahl_oben):
            self.sprachwahl_oben.setCurrentIndex(self.sprachwahl.currentIndex())

    def _ansicht(self, erweitert):
        if not erweitert:
            self.stop(wait=True)
        self.tabs.setVisible(erweitert)
        self.direkttitel.setVisible(not erweitert)
        self.schnell.setVisible(not erweitert)
        self.kompakt.setVisible(not erweitert)
        if erweitert and self.schnell.diagramm:
            self.schnell.diagramm.hide()

    def _sprachtexte_erfassen(self):
        """Erfasst ausschließlich Beschriftungen; Eingaben und Empfangsdaten bleiben Daten."""
        self._sprachwidgets = self.findChildren(QtWidgets.QWidget)
        for widget in self._sprachwidgets:
            if isinstance(widget, (QtWidgets.QLabel, QtWidgets.QAbstractButton)):
                if not hasattr(widget, "_sprachtext"):
                    widget._sprachtext = widget.text()
                    widget._sprachtext_übersetzbar = widget is not getattr(self, "dashboard_device_value", None)
            if widget.toolTip() and not hasattr(widget, "_sprachhinweis"):
                widget._sprachhinweis = widget.toolTip()
        self._tabtexte = [self.tabs.tabText(index) for index in range(self.tabs.count())]
        self._kombotexte = {}
        for name in ("freq_range_box", "theme_combo", "audio_mode_combo"):
            widget = getattr(self, name, None)
            if widget is not None:
                self._kombotexte[name] = [widget.itemText(index) for index in range(widget.count())]
        self._tabellenköpfe = []
        for tabelle in self.findChildren(QtWidgets.QTableWidget):
            texte = [tabelle.horizontalHeaderItem(index).text() if tabelle.horizontalHeaderItem(index) else "" for index in range(tabelle.columnCount())]
            self._tabellenköpfe.append((tabelle, texte))

    def _frequenzbereich_quelltext(self):
        index = self.freq_range_box.currentIndex()
        texte = getattr(self, "_kombotexte", {}).get("freq_range_box", [])
        if 0 <= index < len(texte):
            return texte[index]
        return übersetzungsquelle(self.freq_range_box.currentText())

    def _oberfläche_übersetzen(self):
        """Ändert Beschriftungen am bestehenden Fenster, ohne Signale auszulösen."""
        self.setWindowTitle(f"{anzeigetext(APP_WINDOW_TITLE)} · {PROGRAMMVERSION}")
        for widget in self._sprachwidgets:
            if hasattr(widget, "_sprachtext") and widget._sprachtext_übersetzbar:
                widget.setText(anzeigetext(widget._sprachtext))
            if hasattr(widget, "_sprachhinweis"):
                widget.setToolTip(anzeigetext(widget._sprachhinweis))
        for index, text in enumerate(self._tabtexte):
            self.tabs.setTabText(index, anzeigetext(text))
            self.tabs.widget(index).anordnen()
        for name, texte in self._kombotexte.items():
            widget = getattr(self, name)
            sperre = QtCore.QSignalBlocker(widget)
            for index, text in enumerate(texte):
                widget.setItemText(index, anzeigetext(text))
            del sperre
        for tabelle, texte in self._tabellenköpfe:
            sperre = QtCore.QSignalBlocker(tabelle)
            tabelle.setHorizontalHeaderLabels([anzeigetext(text) for text in texte])
            for zeile in range(tabelle.rowCount()):
                for spalte in range(tabelle.columnCount()):
                    item = tabelle.item(zeile, spalte)
                    if item is None or item.data(QtCore.Qt.UserRole + 20) is None:
                        continue
                    text = anzeigetext(item.data(QtCore.Qt.UserRole + 20))
                    limit = item.data(QtCore.Qt.UserRole + 21)
                    item.setText(self._tabellentext(text, limit) if limit else text)
                    item.setToolTip(text if limit and len(text) > limit else "")
            del sperre
        self.filter_edit.setPlaceholderText(anzeigetext("Regex-Filter"))
        self.canvas.zeichnen()
        self._frequenzliste_anzeigen()
        if getattr(self, "current_frequency", None):
            self._frequenz_anzeigen(self.current_frequency)
        self.stats_ax.set_xlabel(anzeigetext("Pakettyp"))
        self.stats_ax.set_ylabel(anzeigetext("Anzahl"))
        self.stats_canvas.draw_idle()
        self.footer_label.setText(copyright_text())
        self.sds_fenster.übersetzen()
        if hasattr(self, "schnell"):
            self._kopf_übersetzen()
            self.schnell.übersetzen()

    def _sprache_wechseln(self, index):
        sprache = self.sprachwahl.itemData(index)
        if sprache not in ("de", "en"):
            return
        sprache_festlegen(sprache)
        self.config["language"] = sprache
        self._oberfläche_übersetzen()
        self._refresh_dashboard_status()
        self._profil_speichern()

    def _build_modern_tabs(self):
        """Erstellt die moderne Hauptoberfläche."""

        gruppen = {}

        def gruppieren(seite, leiste, trennung):
            paar = QtWidgets.QHBoxLayout()
            for anzahl in (trennung, leiste.count() - trennung):
                teil = QtWidgets.QHBoxLayout()
                for _ in range(anzahl):
                    element = leiste.takeAt(0)
                    if element.widget() is not None:
                        teil.addWidget(element.widget())
                    else:
                        teil.addItem(element)
                paar.addLayout(teil)
            gruppen.setdefault(seite, []).append(paar)
            seite.layout().addLayout(paar)

        def standard_layout(widget):
            layout = QtWidgets.QVBoxLayout(widget)
            layout.setContentsMargins(16, 16, 16, 16)
            layout.setSpacing(12)
            return layout

        def statuskarte(titel, wert, detail=""):
            rahmen = QtWidgets.QFrame()
            rahmen.setObjectName("statusCard")
            rahmen.setFrameShape(QtWidgets.QFrame.StyledPanel)
            layout = QtWidgets.QVBoxLayout(rahmen)
            layout.setContentsMargins(12, 8, 12, 8)
            layout.setSpacing(4)
            titel_label = QtWidgets.QLabel(titel)
            titel_label.setObjectName("statusTitle")
            wert_label = QtWidgets.QLabel(wert)
            wert_label.setObjectName("statusValue")
            wert_label.setWordWrap(True)
            detail_label = QtWidgets.QLabel(detail)
            detail_label.setObjectName("statusDetail")
            detail_label.setWordWrap(True)
            layout.addWidget(titel_label)
            layout.addWidget(wert_label)
            layout.addWidget(detail_label)
            return rahmen, wert_label, detail_label

        def richte_tabelle_ein(tabelle, stretch_spalte=None):
            tabelle.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
            tabelle.setAlternatingRowColors(True)
            tabelle.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
            tabelle.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
            tabelle.verticalHeader().setVisible(False)
            tabelle.setShowGrid(False)
            tabelle.setWordWrap(True)
            tabelle.verticalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
            tabelle.horizontalHeader().setHighlightSections(False)
            if stretch_spalte is not None:
                for spalte in range(tabelle.columnCount()):
                    modus = (
                        QtWidgets.QHeaderView.Stretch
                        if spalte == stretch_spalte
                        else QtWidgets.QHeaderView.ResizeToContents
                    )
                    tabelle.horizontalHeader().setSectionResizeMode(spalte, modus)

        def aktionsknopf(text, icon=None, primaer=False):
            knopf = QtWidgets.QPushButton(text)
            if icon is not None:
                knopf.setIcon(QtWidgets.QApplication.style().standardIcon(icon))
            if primaer:
                knopf.setProperty("klasse", "primaer")
            return knopf

        tab_overview = QtWidgets.QWidget()
        overview_layout = standard_layout(tab_overview)
        kopf = QtWidgets.QHBoxLayout()
        logo = QtWidgets.QLabel()
        logo.setPixmap(_create_app_logo_pixmap(44))
        logo.setFixedSize(48, 48)
        logo.setAlignment(QtCore.Qt.AlignCenter)
        kopf.addWidget(logo)
        titel_block = QtWidgets.QVBoxLayout()
        titel = QtWidgets.QLabel(APP_NAME)
        titel.setObjectName("appTitle")
        untertitel = QtWidgets.QLabel(APP_SUBTITLE)
        untertitel.setWordWrap(True)
        untertitel.setObjectName("appSubtitle")
        titel_block.addWidget(titel)
        titel_block.addWidget(untertitel)
        kopf.addLayout(titel_block)
        kopf.addStretch()
        self.overview_monitor_btn = aktionsknopf(
            "Überwachung starten",
            QtWidgets.QStyle.SP_MediaPlay,
            primaer=True,
        )
        self.overview_monitor_btn.setCheckable(True)
        kopf.addWidget(self.overview_monitor_btn)
        overview_layout.addLayout(kopf)

        status_grid = QtWidgets.QGridLayout()
        status_grid.setSpacing(10)
        (
            geraet_card,
            self.dashboard_device_value,
            self.dashboard_device_detail,
        ) = statuskarte("SDR-Gerät", "wird geprüft", "")
        (
            kal_card,
            self.dashboard_calibration_value,
            self.dashboard_calibration_detail,
        ) = statuskarte("Kalibrierung", "bereit", "PPM und RF-Gain")
        (
            scan_card,
            self.dashboard_scan_value,
            self.dashboard_scan_detail,
        ) = statuskarte("Überwachung", "gestoppt", "alle aktivierten Bereiche")
        (
            tetra_card,
            self.dashboard_tetra_value,
            self.dashboard_tetra_detail,
        ) = statuskarte("TETRA", "0 bestätigt", "keine aktive Frequenz")
        (
            audio_card,
            self.dashboard_audio_value,
            self.dashboard_audio_detail,
        ) = statuskarte("Audio", "wartet", "Modus: automatisch")
        (
            tg_card,
            self.dashboard_talkgroup_value,
            self.dashboard_talkgroup_detail,
        ) = statuskarte("Sprechgruppen", "0", "keine Aktivität")
        status_grid.addWidget(geraet_card, 0, 0)
        status_grid.addWidget(kal_card, 0, 1)
        status_grid.addWidget(scan_card, 0, 2)
        status_grid.addWidget(tetra_card, 1, 0)
        status_grid.addWidget(audio_card, 1, 1)
        status_grid.addWidget(tg_card, 1, 2)
        overview_layout.addLayout(status_grid)

        actions = QtWidgets.QHBoxLayout()
        self.overview_calibrate_btn = aktionsknopf("Kalibrieren", QtWidgets.QStyle.SP_BrowserReload)
        self.overview_search_btn = aktionsknopf("Einmal suchen", QtWidgets.QStyle.SP_FileDialogContentsView)
        self.overview_stop_search_btn = aktionsknopf("Suche stoppen", QtWidgets.QStyle.SP_MediaStop)
        self.overview_decode_btn = aktionsknopf("Auswahl dekodieren", QtWidgets.QStyle.SP_MediaPlay)
        self.overview_start_scan_btn = aktionsknopf("Spektrum starten", QtWidgets.QStyle.SP_MediaPlay)
        self.overview_stop_btn = aktionsknopf("Alles stoppen", QtWidgets.QStyle.SP_MediaStop)
        self.overview_stop_search_btn.setEnabled(False)
        actions.addWidget(self.overview_calibrate_btn)
        actions.addWidget(self.overview_search_btn)
        actions.addWidget(self.overview_stop_search_btn)
        actions.addWidget(self.overview_decode_btn)
        actions.addStretch()
        actions.addWidget(self.overview_start_scan_btn)
        actions.addWidget(self.overview_stop_btn)
        gruppieren(tab_overview, actions, 3)

        self.overview_channel_table = Datentabelle(0, 5)
        self.overview_channel_table.setHorizontalHeaderLabels(
            ["Frequenz", "Status", "Pegel", "Audio", "Letzte Sichtung"]
        )
        richte_tabelle_ein(self.overview_channel_table, stretch_spalte=1)
        self._markiere_frequenzsortierung(self.overview_channel_table)
        overview_layout.addWidget(self.overview_channel_table, 1)

        tab_channels = QtWidgets.QWidget()
        channel_layout = standard_layout(tab_channels)
        kanal_toolbar = QtWidgets.QHBoxLayout()
        self.tetra_start_btn = aktionsknopf(
            "Dekodierung starten",
            QtWidgets.QStyle.SP_MediaPlay,
        )
        self.tetra_start_btn.setEnabled(False)
        self.tetra_stop_btn = aktionsknopf("Stopp", QtWidgets.QStyle.SP_MediaStop)
        self.tetra_stop_btn.setEnabled(False)
        self.tetra_auto_cb = QtWidgets.QCheckBox("Automatisch nach Scan")
        self.tetra_search_btn = aktionsknopf("TETRA-Signale suchen", QtWidgets.QStyle.SP_FileDialogContentsView)
        self.tetra_search_stop_btn = aktionsknopf("Suche stoppen", QtWidgets.QStyle.SP_MediaStop)
        self.tetra_search_stop_btn.setEnabled(False)
        self.decode_selected_signal_btn = aktionsknopf(
            "Ausgewählte Frequenz dekodieren",
            QtWidgets.QStyle.SP_MediaPlay,
        )
        kanal_toolbar.addWidget(self.tetra_start_btn)
        kanal_toolbar.addWidget(self.tetra_stop_btn)
        kanal_toolbar.addWidget(self.tetra_auto_cb)
        kanal_toolbar.addStretch()
        kanal_toolbar.addWidget(self.tetra_search_btn)
        kanal_toolbar.addWidget(self.tetra_search_stop_btn)
        kanal_toolbar.addWidget(self.decode_selected_signal_btn)
        gruppieren(tab_channels, kanal_toolbar, 4)

        suchoptionen_layout = QtWidgets.QHBoxLayout()
        suchoptionen_layout.addWidget(QtWidgets.QLabel("Bereich:"))
        suchoptionen_layout.addWidget(self.freq_range_box, 1)
        self.probe_all_candidates_cb = QtWidgets.QCheckBox("Alle gefundenen Kandidaten prüfen")
        self.probe_all_candidates_cb.setChecked(
            bool(self.config.get("tetra_probe_all_candidates", True))
        )
        self.max_candidates_spin = QtWidgets.QSpinBox()
        self.max_candidates_spin.setRange(1, 500)
        self.max_candidates_spin.setValue(
            max(1, int(self.config.get("tetra_max_candidates", 10) or 10))
        )
        self.max_candidates_spin.setEnabled(not self.probe_all_candidates_cb.isChecked())
        suchoptionen_layout.addWidget(self.probe_all_candidates_cb)
        suchoptionen_layout.addWidget(QtWidgets.QLabel("Max. Kandidaten:"))
        suchoptionen_layout.addWidget(self.max_candidates_spin)
        suchoptionen_layout.addStretch()
        gruppieren(tab_channels, suchoptionen_layout, 2)

        self.signal_search_table = Datentabelle(0, 5)
        self.signal_search_table.setHorizontalHeaderLabels(
            ["Frequenz", "Pegel", "Status", "Details", "Audio"]
        )
        richte_tabelle_ein(self.signal_search_table, stretch_spalte=3)
        self._markiere_frequenzsortierung(self.signal_search_table)
        channel_layout.addWidget(self.signal_search_table, 2)
        self.filter_edit = QtWidgets.QLineEdit()
        self.filter_edit.setPlaceholderText("Regex-Filter")
        filterzeile = QtWidgets.QHBoxLayout()
        filterzeile.addWidget(self.filter_edit, 1)
        self.sds_fenster = SDSFenster(self, filterzeile)
        channel_layout.addLayout(filterzeile)
        self.tetra_output = QtWidgets.QPlainTextEdit()
        self.tetra_output.setReadOnly(True)
        self.tetra_output.setLineWrapMode(QtWidgets.QPlainTextEdit.WidgetWidth)
        self.tetra_output.setWordWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.tetra_output.setMaximumBlockCount(2000)
        for protokoll in (self.log, self.tetra_output):
            leiste = protokoll.verticalScrollBar()
            leiste.rangeChanged.connect(lambda minimum, maximum, balken=leiste: balken.setValue(maximum))
        channel_layout.addWidget(self.tetra_output, 1)

        tab_talkgroups = QtWidgets.QWidget()
        talk_layout = standard_layout(tab_talkgroups)
        auswahl_layout = QtWidgets.QHBoxLayout()
        self.talkgroup_filter_cb = QtWidgets.QCheckBox("Nur ausgewählte anzeigen")
        self.talkgroup_filter_cb.setChecked(
            bool(self.config.get("talkgroup_filter_enabled", False))
        )
        self.talkgroup_select_all_btn = aktionsknopf("Alle auswählen")
        self.talkgroup_select_none_btn = aktionsknopf("Auswahl löschen")
        auswahl_layout.addWidget(self.talkgroup_filter_cb)
        auswahl_layout.addStretch()
        auswahl_layout.addWidget(self.talkgroup_select_all_btn)
        auswahl_layout.addWidget(self.talkgroup_select_none_btn)
        gruppieren(tab_talkgroups, auswahl_layout, 2)
        self.talkgroup_table = Datentabelle(0, 6)
        self.talkgroup_table.setHorizontalHeaderLabels(
            ["Auswahl", "ID", "Frequenz", "Treffer", "Letzte Aktivität", "Zuordnung"]
        )
        richte_tabelle_ein(self.talkgroup_table, stretch_spalte=4)
        self.talkgroup_table.horizontalHeader().setMinimumSectionSize(108)
        talk_layout.addWidget(self.talkgroup_table)

        tab_audio_data = QtWidgets.QWidget()
        audio_data_layout = standard_layout(tab_audio_data)
        audio_bar = QtWidgets.QHBoxLayout()
        audio_bar.addWidget(QtWidgets.QLabel("Aktivität:"))
        audio_bar.addWidget(self.activity_led)
        audio_bar.addSpacing(16)
        audio_bar.addWidget(QtWidgets.QLabel("Audio-Modus:"))
        self.audio_mode_combo = QtWidgets.QComboBox()
        self.audio_mode_combo.addItem("Nur unverschlüsselt", "safe")
        self.audio_mode_combo.addItem("Immer versuchen", "always")
        self.audio_mode_combo.addItem("Aus", "off")
        audio_mode = str(self.config.get("audio_mode", "safe"))
        audio_index = self.audio_mode_combo.findData(audio_mode)
        self.audio_mode_combo.setCurrentIndex(audio_index if audio_index >= 0 else 0)
        audio_bar.addWidget(self.audio_mode_combo)
        self.play_audio_cb = QtWidgets.QCheckBox("Decoder-Audio")
        _hinweis_setzen(self.play_audio_cb, "Aktiviert Audio aus der internen TETRA-Decoder-Kette.")
        self.play_audio_cb.setChecked(self.audio_mode_combo.currentData() != "off")
        audio_bar.addWidget(self.play_audio_cb)
        self.record_audio_cb = QtWidgets.QCheckBox("MP3 speichern")
        _hinweis_setzen(self.record_audio_cb, "Schreibt nur dann MP3-Dateien, wenn dieser Haken bewusst gesetzt ist.")
        self.record_audio_cb.setChecked(bool(self.config.get("record_audio", False)))
        audio_bar.addWidget(self.record_audio_cb)
        audio_bar.addStretch()
        self.audio_status_label = QtWidgets.QLabel("Audio-Status: wartet")
        self.audio_status_label.setObjectName("audioStatus")
        self.audio_status_label.setWordWrap(True)
        self.audio_status_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        audio_bar.addWidget(self.audio_status_label)
        gruppieren(tab_audio_data, audio_bar, 5)

        self.decoder_data_table = Datentabelle(0, 4)
        self.decoder_data_table.setHorizontalHeaderLabels(
            ["Zeit", "Frequenz", "Typ", "Inhalt"]
        )
        richte_tabelle_ein(self.decoder_data_table, stretch_spalte=3)
        audio_data_layout.addWidget(self.decoder_data_table)

        tab_network = QtWidgets.QWidget()
        network_layout = standard_layout(tab_network)
        network_split = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        zellen_widget = QtWidgets.QWidget()
        zellen_layout = QtWidgets.QVBoxLayout(zellen_widget)
        zellen_layout.setContentsMargins(0, 0, 0, 0)
        self.cell_table = Datentabelle(0, 5)
        self.cell_table.setHorizontalHeaderLabels(
            ["Zell-ID", "LAC", "MCC", "MNC", "Frequenz"]
        )
        richte_tabelle_ein(self.cell_table, stretch_spalte=4)
        zellen_layout.addWidget(self.cell_table)
        self.export_cells_btn = aktionsknopf("CSV-Export", QtWidgets.QStyle.SP_DialogSaveButton)
        zellen_layout.addWidget(self.export_cells_btn, alignment=QtCore.Qt.AlignRight)
        stats_widget = QtWidgets.QWidget()
        stats_layout = QtWidgets.QVBoxLayout(stats_widget)
        stats_layout.setContentsMargins(0, 0, 0, 0)
        self.stats_canvas = FigureCanvas(Figure(figsize=(4, 3), constrained_layout=True))
        self.stats_ax = self.stats_canvas.figure.add_subplot(111)
        stats_layout.addWidget(self.stats_canvas)
        network_split.addWidget(zellen_widget)
        network_split.addWidget(stats_widget)
        network_split.setSizes([260, 220])
        network_layout.addWidget(network_split)

        tab_spectrum = QtWidgets.QWidget()
        spectrum_layout = standard_layout(tab_spectrum)
        ctl_layout = QtWidgets.QHBoxLayout()
        ctl_layout.addWidget(self.start_btn)
        ctl_layout.addWidget(self.stop_btn)
        ctl_layout.addWidget(self.freq_label)
        ctl_layout.addStretch()
        self.save_png_btn = aktionsknopf("PNG speichern", QtWidgets.QStyle.SP_DialogSaveButton)
        ctl_layout.addWidget(self.save_png_btn)
        self.manual_lock_btn = aktionsknopf("Modus: Automatisch")
        self.manual_lock_btn.setCheckable(True)
        ctl_layout.addWidget(self.manual_lock_btn)
        gruppieren(tab_spectrum, ctl_layout, 4)
        werkzeuge = QtWidgets.QHBoxLayout()
        for schlüssel, titel, standard in (("automatik", "Autopegel", True),
                                           ("glätten", "Glätten", False),
                                           ("wasserfall", "Wasserfall", True)):
            feld = QtWidgets.QCheckBox(titel)
            feld.setChecked(bool(self.canvas.optionen.get(schlüssel, standard)))
            feld.toggled.connect(lambda aktiv, k=schlüssel: self._anzeigeoption(k, aktiv))
            werkzeuge.addWidget(feld)
        werkzeuge.addStretch()
        for titel, aktion in (("Favoriten", self._favoriten),
                              ("Aufnahmen", self._aufnahmeregeln),
                              ("Diagnose", self._diagnose)):
            knopf = aktionsknopf(titel)
            knopf.clicked.connect(aktion)
            werkzeuge.addWidget(knopf)
        gruppieren(tab_spectrum, werkzeuge, 4)
        self.canvas.setToolTip("Klick markiert · Strg sucht Spitze · Doppelklick übernimmt · Rechtsklick speichert · Mausrad zoomt · Mittelklick setzt zurück")
        self.canvas.markiert.connect(self._markieren)
        self.canvas.abstimmen.connect(self._abstimmen)
        self.canvas.merken.connect(self._merken)
        spectrum_layout.addWidget(self.canvas, 2)
        spectrum_layout.addWidget(QtWidgets.QLabel("Stärkste Messpunkte im aktuellen Spektrum"))
        self.freq_list.setAlternatingRowColors(True)
        self.freq_list.setUniformItemSizes(True)
        self.save_png_btn.setEnabled(False)
        spectrum_layout.addWidget(self.freq_list, 1)
        self.save_png_btn.clicked.connect(self.save_spectrum_png)
        self.manual_lock_btn.toggled.connect(self._toggle_manual_lock)

        tab_settings = QtWidgets.QWidget()
        settings_layout = standard_layout(tab_settings)
        settings_split = QtWidgets.QHBoxLayout()
        links = QtWidgets.QWidget()
        rechts = QtWidgets.QWidget()
        f_links = QtWidgets.QFormLayout(links)
        f_links.setLabelAlignment(QtCore.Qt.AlignRight)
        f_rechts = QtWidgets.QFormLayout(rechts)
        f_rechts.setLabelAlignment(QtCore.Qt.AlignRight)
        dev_layout = QtWidgets.QHBoxLayout()
        dev_layout.addWidget(self.device_box)
        refresh = aktionsknopf("Neu suchen", QtWidgets.QStyle.SP_BrowserReload)
        refresh.clicked.connect(self.refresh_devices)
        dev_layout.addWidget(refresh)
        f_links.addRow("Gerät:", dev_layout)
        self.ppm_spin = QtWidgets.QSpinBox()
        self.ppm_spin.setRange(-100, 100)
        self.ppm_spin.setValue(self.config.get("ppm", 0))
        f_links.addRow("PPM:", self.ppm_spin)

        self.ref_freq_spin = QtWidgets.QDoubleSpinBox()
        self.ref_freq_spin.setRange(24.0, 1800.0)
        self.ref_freq_spin.setDecimals(4)
        self.ref_freq_spin.setSingleStep(0.0125)
        self.ref_freq_spin.setValue(float(self.config.get("calibration_ref_mhz", 99.2)))
        self.ref_freq_spin.setSuffix(" MHz")
        f_links.addRow("Referenzfrequenz:", self.ref_freq_spin)

        self.cal_span_spin = QtWidgets.QSpinBox()
        self.cal_span_spin.setRange(5, 500)
        self.cal_span_spin.setValue(int(self.config.get("calibration_search_khz", 180)))
        self.cal_span_spin.setSuffix(" kHz")
        f_links.addRow("Suchbreite ±:", self.cal_span_spin)

        kal_layout = QtWidgets.QHBoxLayout()
        self.ppm_cal_btn = aktionsknopf("PPM berechnen")
        self.gain_cal_btn = aktionsknopf("RF-Gain automatisch")
        self.full_cal_btn = aktionsknopf("Start-Kalibrierung", QtWidgets.QStyle.SP_BrowserReload)
        kal_layout.addWidget(self.ppm_cal_btn)
        kal_layout.addWidget(self.gain_cal_btn)
        kal_layout.addWidget(self.full_cal_btn)
        f_links.addRow("Kalibrierung:", kal_layout)

        self.calibrate_on_start_cb = QtWidgets.QCheckBox("beim Programmstart")
        self.calibrate_on_start_cb.setChecked(
            bool(self.config.get("calibrate_on_start", True))
        )
        self.calibration_status_label = QtWidgets.QLabel(
            "Referenz: WDR 2 Essen 99,200 MHz"
        )
        self.calibration_status_label.setWordWrap(True)
        self.calibration_status_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        start_cal_layout = QtWidgets.QHBoxLayout()
        start_cal_layout.addWidget(self.calibrate_on_start_cb)
        start_cal_layout.addWidget(self.calibration_status_label)
        f_links.addRow("Auto-Kalibrierung:", start_cal_layout)

        rf_gain_layout = QtWidgets.QHBoxLayout()
        self.rf_gain_spin = QtWidgets.QDoubleSpinBox()
        self.rf_gain_spin.setRange(0.0, 60.0)
        self.rf_gain_spin.setDecimals(1)
        self.rf_gain_spin.setSingleStep(0.5)
        self.rf_gain_spin.setSuffix(" dB")
        self.rf_gain_max_cb = QtWidgets.QCheckBox("max")
        gain_setting = _normalize_gain_setting(self.config.get("gain", "max"))
        self.rf_gain_max_cb.setChecked(gain_setting == "max")
        self.rf_gain_spin.setEnabled(gain_setting != "max")
        self.rf_gain_spin.setValue(_resolve_gain_value(gain_setting))
        rf_gain_layout.addWidget(self.rf_gain_spin)
        rf_gain_layout.addWidget(self.rf_gain_max_cb)
        f_rechts.addRow("RF-Gain:", rf_gain_layout)

        agc_layout = QtWidgets.QHBoxLayout()
        agc_layout.addWidget(self.agc_slider)
        agc_layout.addWidget(self.agc_value)
        f_rechts.addRow("Audio-AGC-Ziel:", agc_layout)

        self.log_decoder_lines_cb = QtWidgets.QCheckBox(
            "vollständige Decoderzeilen in tetra.log schreiben"
        )
        self.log_decoder_lines_cb.setChecked(
            bool(self.config.get("log_decoder_lines", False))
        )
        f_rechts.addRow("Datei-Logging:", self.log_decoder_lines_cb)

        self.theme_combo = QtWidgets.QComboBox()
        self.theme_combo.addItem("System", "system")
        self.theme_combo.addItem("Hell", "light")
        self.theme_combo.addItem("Dunkel", "dark")
        theme_value = self.config.get("theme", "system")
        theme_index = max(0, self.theme_combo.findData(theme_value))
        self.theme_combo.setCurrentIndex(theme_index)
        f_rechts.addRow("Design:", self.theme_combo)
        self.sprachwahl = QtWidgets.QComboBox()
        self.sprachwahl.addItem("Deutsch", "de")
        self.sprachwahl.addItem("English", "en")
        self.sprachwahl.setCurrentIndex(self.sprachwahl.findData(aktuelle_sprache()))
        self.sprachwahl.setToolTip("Sprache sofort ändern; laufende Scans und Dekodierungen bleiben erhalten.")
        self.sprachwahl.currentIndexChanged.connect(self._sprache_wechseln)
        f_rechts.addRow("Sprache:", self.sprachwahl)

        self.scheduler_enable_cb = QtWidgets.QCheckBox("Scheduler aktiv")
        self.scheduler_enable_cb.setChecked(self.config.get("scheduler_enabled", False))
        self.scheduler_interval_spin = QtWidgets.QSpinBox()
        self.scheduler_interval_spin.setRange(1, 1440)
        self.scheduler_interval_spin.setValue(self.config.get("scheduler_interval", 15))
        sch_lay = QtWidgets.QHBoxLayout()
        sch_lay.addWidget(self.scheduler_enable_cb)
        sch_lay.addWidget(QtWidgets.QLabel("Intervall (min):"))
        sch_lay.addWidget(self.scheduler_interval_spin)
        f_rechts.addRow("Scheduler:", sch_lay)

        self.token_edit = QtWidgets.QLineEdit(self.config.get("telegram_token", ""))
        self.token_edit.setEchoMode(QtWidgets.QLineEdit.Password)
        self.chat_edit = QtWidgets.QLineEdit(self.config.get("telegram_chat", ""))
        f_rechts.addRow("Telegram Token:", self.token_edit)
        f_rechts.addRow("Chat-ID:", self.chat_edit)
        settings_split.addWidget(links)
        settings_split.addWidget(rechts)
        for formular in (f_links, f_rechts):
            formular.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
            formular.setVerticalSpacing(10)
        gruppen[tab_settings] = [settings_split]
        settings_layout.addLayout(settings_split)
        settings_layout.addStretch()

        tab_log = QtWidgets.QWidget()
        log_layout = standard_layout(tab_log)
        self.log.setMaximumBlockCount(5000)
        log_layout.addWidget(self.log)

        def register(seite, titel):
            self.tabs.addTab(Registerseite(seite, gruppen.get(seite, [])), titel)

        register(tab_overview, "Übersicht")
        register(tab_channels, "Kanäle")
        register(tab_talkgroups, "Sprechgruppen")
        register(tab_audio_data, "Audio && Daten")
        register(tab_network, "Netz")
        register(tab_spectrum, "Spektrum")
        register(tab_settings, "Einstellungen")
        register(tab_log, "Log")

    def refresh_devices(self):
        """Füllt die Geräteauswahl mit erkannten SDR-Geräten."""
        self.device_box.clear()
        for label, device_id in list_sdr_devices():
            self.device_box.addItem(label, device_id)
        self._refresh_dashboard_status()

    def _audio_mode(self):
        if not hasattr(self, "audio_mode_combo"):
            return str(self.config.get("audio_mode", "safe"))
        return str(self.audio_mode_combo.currentData() or "safe")

    def _audio_mode_text(self):
        modus = self._audio_mode()
        if modus == "always":
            return "immer versuchen"
        if modus == "off":
            return "aus"
        return "nur unverschlüsselt"

    def _on_audio_mode_change(self, _index: int):
        modus = self._audio_mode()
        self.config["audio_mode"] = modus
        if hasattr(self, "play_audio_cb"):
            aktiv = modus != "off"
            if self.play_audio_cb.isChecked() != aktiv:
                self.play_audio_cb.blockSignals(True)
                self.play_audio_cb.setChecked(aktiv)
                self.play_audio_cb.blockSignals(False)
        self._refresh_dashboard_status()

    def _set_audio_mode(self, modus: str):
        if not hasattr(self, "audio_mode_combo"):
            self.config["audio_mode"] = modus
            return
        index = self.audio_mode_combo.findData(modus)
        if index < 0:
            index = 0
        self.audio_mode_combo.setCurrentIndex(index)

    def _markiere_frequenzsortierung(self, tabelle):
        header = tabelle.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(0, QtCore.Qt.AscendingOrder)

    def _append_plain_text(self, feld, text: str, übersetzbar=True):
        if feld is None:
            return
        leiste = feld.verticalScrollBar()
        feld.appendPlainText(anzeigetext(text) if übersetzbar else str(text))
        leiste.setValue(leiste.maximum())

    def _ausgewaehlte_tetra_bereiche(self):
        daten = self.freq_range_box.currentData()
        if isinstance(daten, (tuple, list)) and len(daten) == 2:
            return [(self._frequenzbereich_quelltext(), float(daten[0]), float(daten[1]))]
        return list(TETRA_DEFAULT_RANGES)

    def _bereichs_text(self):
        bereiche = self._ausgewaehlte_tetra_bereiche()
        if len(bereiche) == 1:
            return bereiche[0][0]
        return TETRA_ALL_RANGES_LABEL

    def _tabellentext(self, text, limit: int = 180):
        text = str(text)
        if len(text) <= limit:
            return text
        return text[: max(0, limit - 3)].rstrip() + "..."

    def _tabellen_item(self, text, limit: int | None = None, übersetzbar=False):
        quelle = str(text)
        volltext = anzeigetext(quelle) if übersetzbar else quelle
        anzeige = self._tabellentext(volltext, limit) if limit else volltext
        item = SortierbarerTabellenEintrag(anzeige)
        if übersetzbar:
            item.setData(QtCore.Qt.UserRole + 20, quelle)
            item.setData(QtCore.Qt.UserRole + 21, limit)
        if anzeige != volltext:
            item.setToolTip(volltext)
        return item

    def _frequenzzeile(self, tabelle, freq: float):
        key = int(round(freq))
        for row in range(tabelle.rowCount()):
            item = tabelle.item(row, 0)
            if not item:
                continue
            wert = item.data(QtCore.Qt.UserRole)
            if wert is None:
                continue
            try:
                if int(round(float(wert))) == key:
                    return row
            except (TypeError, ValueError):
                continue
        return None

    def _sortiere_frequenztabelle(self, tabelle, zeilen_map=None):
        tabelle.setSortingEnabled(True)
        tabelle.sortItems(0, QtCore.Qt.AscendingOrder)
        tabelle.setSortingEnabled(False)
        self._markiere_frequenzsortierung(tabelle)
        if zeilen_map is not None:
            zeilen_map.clear()
            for row in range(tabelle.rowCount()):
                item = tabelle.item(row, 0)
                if not item:
                    continue
                freq = item.data(QtCore.Qt.UserRole)
                if freq is not None:
                    zeilen_map[int(round(float(freq)))] = row

    def _scroll_zeile_sichtbar(self, tabelle, row: int, immer: bool = False):
        if row is None or row < 0:
            return
        item = tabelle.item(row, 0)
        if not item:
            return
        leiste = tabelle.verticalScrollBar()
        folgen = leiste.value() >= leiste.maximum() - 2
        if immer or folgen:
            tabelle.scrollToItem(item, QtWidgets.QAbstractItemView.EnsureVisible)

    def _refresh_dashboard_status(self):
        if not hasattr(self, "dashboard_device_value"):
            return
        name, device_id = self._current_device_info()
        if name:
            _anzeigetext_setzen(self.dashboard_device_value, name, übersetzbar=False)
            detail = f"Index {device_id}" if device_id is not None else "ohne festen Index"
            _anzeigetext_setzen(self.dashboard_device_detail, detail)
        else:
            _anzeigetext_setzen(self.dashboard_device_value, "kein Gerät")
            _anzeigetext_setzen(self.dashboard_device_detail, "RTL-SDR nicht erkannt")

        ppm_text = f"PPM {self.config.get('ppm', 0)}"
        gain_text = _normalize_gain_setting(self.config.get("gain", "max"))
        if gain_text == "max":
            gain_text = "Gain max"
        else:
            gain_text = f"Gain {float(gain_text):.1f} dB"
        _anzeigetext_setzen(self.dashboard_calibration_value, ppm_text)
        _anzeigetext_setzen(self.dashboard_calibration_detail, gain_text)

        suche_laeuft = bool(
            self.tetra_signal_search and self.tetra_signal_search.isRunning()
        )
        if self.monitoring_active:
            scan_text = "läuft dauerhaft"
        elif suche_laeuft:
            scan_text = "Suche läuft"
        elif hasattr(self, "scanner") and self.scanner._running.is_set():
            scan_text = "Spektrum läuft"
        else:
            scan_text = "gestoppt"
        _anzeigetext_setzen(self.dashboard_scan_value, scan_text)
        _anzeigetext_setzen(self.dashboard_scan_detail, self._bereichs_text())

        bestaetigt = 0
        if hasattr(self, "overview_channel_table"):
            for row in range(self.overview_channel_table.rowCount()):
                status_item = self.overview_channel_table.item(row, 1)
                if status_item and _tabellen_quelltext(status_item) == "bestätigt":
                    bestaetigt += 1
        _anzeigetext_setzen(self.dashboard_tetra_value, f"{bestaetigt} bestätigt")
        if hasattr(self, "current_frequency") and self.current_frequency is not None:
            _anzeigetext_setzen(self.dashboard_tetra_detail, _zahl(self.current_frequency / 1e6, 4) + " MHz")
        else:
            _anzeigetext_setzen(self.dashboard_tetra_detail, "keine aktive Frequenz")

        status = _widget_quelltext(self.audio_status_label).replace("Audio-Status:", "").strip()
        _anzeigetext_setzen(self.dashboard_audio_value, status or "wartet")
        _anzeigetext_setzen(self.dashboard_audio_detail, f"Modus: {self._audio_mode_text()}")

        talkgroups = getattr(self, "talkgroups", {})
        selected_talkgroups = getattr(self, "selected_talkgroups", set())
        gruppenzahl = sum(bool(info.get("gruppe")) for info in talkgroups.values())
        _anzeigetext_setzen(self.dashboard_talkgroup_value, str(gruppenzahl))
        if selected_talkgroups:
            _anzeigetext_setzen(self.dashboard_talkgroup_detail, f"{len(selected_talkgroups)} ausgewählt")
        else:
            _anzeigetext_setzen(self.dashboard_talkgroup_detail, "alle anzeigen")

    def _upsert_overview_candidate(self, info: dict):
        if not hasattr(self, "overview_channel_table"):
            return
        freq = float(info.get("frequency_hz") or 0)
        if freq <= 0:
            return
        key = int(round(freq))
        row = self._frequenzzeile(self.overview_channel_table, freq)
        if row is None:
            row = self.overview_channel_table.rowCount()
            self.overview_channel_table.insertRow(row)

        status = str(info.get("status", ""))
        werte = [
            f"{freq/1e6:.4f} MHz",
            status,
            f"{float(info.get('power', 0.0)):.1f} dB",
            str(info.get("audio", "")),
            datetime.now().strftime("%H:%M:%S"),
        ]
        farbe = None
        if status == "bestätigt":
            farbe = QtGui.QColor("#d9f7df")
        elif status in ("unklar", "möglich"):
            farbe = QtGui.QColor("#fff4c4")
        elif status in ("Fehler", "kein TETRA"):
            farbe = QtGui.QColor("#f8d7da")
        self.overview_channel_table.setSortingEnabled(False)
        for spalte, wert in enumerate(werte):
            item = self._tabellen_item(wert, limit=90, übersetzbar=spalte in (1, 3))
            if spalte == 0:
                item.setData(QtCore.Qt.UserRole, freq)
                item.setData(
                    QtCore.Qt.UserRole + 1,
                    float(info.get("probe_frequency_hz") or freq),
                )
                item.setData(QtCore.Qt.UserRole + 2, float(info.get("xlate_hz") or 0.0))
                item.setData(QtCore.Qt.UserRole + 3, str(info.get("iq_mode") or "normal"))
            elif spalte == 2:
                item.setData(QtCore.Qt.UserRole, float(info.get("power", 0.0)))
            if farbe is not None:
                item.setBackground(farbe)
                item.setForeground(QtGui.QColor("#172937"))
            self.overview_channel_table.setItem(row, spalte, item)
        self._sortiere_frequenztabelle(self.overview_channel_table, self._overview_signal_rows)
        row = self._overview_signal_rows.get(key, row)
        self._scroll_zeile_sichtbar(self.overview_channel_table, row)
        self._refresh_dashboard_status()

    def _toggle_monitoring(self, enabled: bool):
        if enabled:
            self.start_monitoring()
        else:
            self.stop_monitoring()

    def start_monitoring(self):
        self._phasen_abbrechen()
        if self.monitoring_active:
            return
        self.monitoring_active = True
        _anzeigetext_setzen(self.overview_monitor_btn, "Überwachung stoppen")
        self.log.appendPlainText(anzeigetext("Dauerhafte TETRA-Überwachung gestartet."))
        self._refresh_dashboard_status()
        self._run_monitoring_cycle()

    def stop_monitoring(self):
        if not self.monitoring_active and not self.monitor_timer.isActive():
            return
        self.monitoring_active = False
        self.monitor_timer.stop()
        if hasattr(self, "overview_monitor_btn"):
            self.overview_monitor_btn.blockSignals(True)
            self.overview_monitor_btn.setChecked(False)
            _anzeigetext_setzen(self.overview_monitor_btn, "Überwachung starten")
            self.overview_monitor_btn.blockSignals(False)
        self.stop_tetra_signal_search(wait=False)
        self.log.appendPlainText(anzeigetext("Dauerhafte TETRA-Überwachung gestoppt."))
        self._refresh_dashboard_status()

    def _run_monitoring_cycle(self):
        if not self.monitoring_active:
            return
        if self._closing:
            return
        if self.calibration_worker and self.calibration_worker.isRunning():
            self.monitor_timer.start(2000)
            return
        if self.tetra_signal_search and self.tetra_signal_search.isRunning():
            return
        self.start_tetra_signal_search()

    def _current_device_info(self):
        name = self.device_box.currentText()
        device_id = self.device_box.currentData()
        if isinstance(device_id, str) and device_id.strip().isdigit():
            device_id = int(device_id)
        if isinstance(device_id, int):
            return name, device_id
        return name, None

    def _update_agc(self, value):
        """Aktualisiert den AGC-Pegel aus dem Schieberegler."""
        _anzeigetext_setzen(self.agc_value, str(value))
        self.player.agc_level = value
        self.config["audio_agc_level"] = int(value)

    def _update_ppm(self, value: int):
        """Aktualisiert die PPM-Korrektur für alle SDR-Befehle."""
        self.config["ppm"] = value
        self.scanner.ppm = value
        self.player.ppm = value
        self.decoder.ppm = value
        self._refresh_dashboard_status()

    def _on_freq_range_change(self, _index: int):
        self.config["freq_range_label"] = self._frequenzbereich_quelltext()
        self._refresh_dashboard_status()

    def _on_probe_all_candidates_change(self, enabled: bool):
        self.max_candidates_spin.setEnabled(not enabled)
        self.config["tetra_probe_all_candidates"] = bool(enabled)
        self.config["tetra_max_candidates"] = int(self.max_candidates_spin.value())

    def _apply_gain_setting(self, setting):
        gain_setting = _normalize_gain_setting(setting)
        self.config["gain"] = gain_setting
        if hasattr(self, "scanner"):
            self.scanner.gain = gain_setting
        if hasattr(self, "player"):
            self.player.gain = gain_setting
        if hasattr(self, "decoder"):
            self.decoder.gain = gain_setting
        self._refresh_dashboard_status()

    def _update_rf_gain(self, value: float):
        if self.rf_gain_max_cb.isChecked():
            return
        self._apply_gain_setting(float(value))

    def _toggle_rf_gain_max(self, enabled: bool):
        self.rf_gain_spin.setEnabled(not enabled)
        if enabled:
            self._apply_gain_setting("max")
        else:
            self._apply_gain_setting(float(self.rf_gain_spin.value()))

    def _start_calibration_on_start(self):
        if self._closing:
            return
        self.start_calibration("both")

    def start_calibration(self, mode: str = "both"):
        """Startet PPM- und/oder RF-Gain-Kalibrierung auf der Referenzfrequenz."""
        if self._closing:
            return
        if self.calibration_worker and self.calibration_worker.isRunning():
            self.log.appendPlainText(anzeigetext("Kalibrierung läuft bereits."))
            return
        self._phasen_abbrechen()
        self.scanner.stop()
        self.player.stop()
        self.stop_decoding()
        name, device_id = self._current_device_info()
        reference_hz = float(self.ref_freq_spin.value()) * 1e6
        search_span_hz = float(self.cal_span_spin.value()) * 1e3
        self._calibration_failed = False
        _anzeigetext_setzen(self.calibration_status_label, "Kalibrierung läuft...")
        self._refresh_dashboard_status()
        self.log.appendPlainText(
            anzeigetext(f"Kalibrierung mit Gerät {name} auf {reference_hz/1e6:.4f} MHz.")
        )
        worker = CalibrationWorker(
            mode=mode,
            reference_hz=reference_hz,
            search_span_hz=search_span_hz,
            device_id=device_id,
            ppm=int(self.ppm_spin.value()),
            gain=self.config.get("gain", "max"),
            parent=self,
        )
        worker.log.connect(self.log.appendPlainText)
        worker.log.connect(logger.info)
        worker.error.connect(self._calibration_error)
        worker.ppm_ready.connect(self._apply_ppm_calibration)
        worker.gain_ready.connect(self._apply_gain_calibration)
        worker.finished.connect(self._calibration_finished)
        self.calibration_worker = worker
        worker.start()

    def stop_calibration(self, wait=False):
        worker = self.calibration_worker
        if not worker or not worker.isRunning():
            return
        worker.stop()
        if wait and not worker.wait(1200):
            self.log.appendPlainText(anzeigetext("Warte auf laufende Aufgaben …"))
            return False
        return True

    @QtCore.pyqtSlot(str)
    def _calibration_error(self, text: str):
        if self._closing:
            return
        self._calibration_failed = True
        _anzeigetext_setzen(self.calibration_status_label, text)
        self.log.appendPlainText(anzeigetext(text))
        logger.info(text)
        self._refresh_dashboard_status()

    @QtCore.pyqtSlot(dict)
    def _apply_ppm_calibration(self, result: dict):
        if self._closing:
            return
        new_ppm = int(result.get("new_ppm", self.ppm_spin.value()))
        ppm_delta = float(result.get("ppm_delta", new_ppm - self.ppm_spin.value()))
        if abs(ppm_delta) > 25.0 or abs(new_ppm) > 50:
            text = (
                f"PPM-Kalibrierung verworfen: Ergebnis {new_ppm} ppm "
                f"(Änderung {ppm_delta:+.1f} ppm) ist für die WFM-Referenz "
                "unplausibel. Aktueller PPM-Wert bleibt erhalten."
            )
            _anzeigetext_setzen(self.calibration_status_label, text)
            self.log.appendPlainText(anzeigetext(text))
            self._refresh_dashboard_status()
            return
        self.ppm_spin.setValue(new_ppm)
        warnung = f" ({result['warning']})" if result.get("warning") else ""
        text = (
            f"PPM {result['old_ppm']} -> {new_ppm} "
            f"(Restfehler {result['residual_hz']:+.1f} Hz, "
            f"SNR {result['snr_db']:.1f} dB){warnung}"
        )
        _anzeigetext_setzen(self.calibration_status_label, text)
        self.log.appendPlainText(anzeigetext(text))
        self._refresh_dashboard_status()

    @QtCore.pyqtSlot(dict)
    def _apply_gain_calibration(self, result: dict):
        if self._closing:
            return
        gain = float(result.get("gain", _resolve_gain_value(self.config.get("gain", "max"))))
        self.rf_gain_max_cb.blockSignals(True)
        self.rf_gain_max_cb.setChecked(False)
        self.rf_gain_max_cb.blockSignals(False)
        self.rf_gain_spin.setEnabled(True)
        self.rf_gain_spin.blockSignals(True)
        self.rf_gain_spin.setValue(gain)
        self.rf_gain_spin.blockSignals(False)
        self._apply_gain_setting(gain)
        text = (
            f"RF-Gain automatisch: {gain:.1f} dB "
            f"(SNR {result.get('snr_db', 0.0):.1f} dB, "
            f"Clipping {result.get('clipped', 0.0)*100:.2f}%)"
        )
        _anzeigetext_setzen(self.calibration_status_label, text)
        self.log.appendPlainText(anzeigetext(text))
        self._refresh_dashboard_status()

    @QtCore.pyqtSlot()
    def _calibration_finished(self):
        if self.sender() is not None and self.sender() is not self.calibration_worker:
            return
        if self._closing:
            self.calibration_worker = None
            return
        if self._calibration_failed:
            self.calibration_worker = None
            self._refresh_dashboard_status()
            return
        if _widget_quelltext(self.calibration_status_label) == "Kalibrierung läuft...":
            _anzeigetext_setzen(self.calibration_status_label, "Kalibrierung beendet.")
        self.calibration_worker = None
        self._refresh_dashboard_status()

    @QtCore.pyqtSlot(np.ndarray, np.ndarray)
    def _update_scan_results(self, freqs, powers):
        """Aggregiert Scan-Peaks und aktualisiert die Frequenzliste."""
        if freqs is None or powers is None or len(freqs) == 0 or len(powers) == 0:
            return

        if self.sender() is self.scanner and not self.scanner._running.is_set():
            return
        self.canvas.update_spectrum(freqs, powers)
        # Lücken im Raster ändern die Identität eines Messpunkts nicht.
        for freq, power in zip(freqs, powers):
            idx = round(float(freq))
            current = self.scan_results.get(idx)
            if current is None or power > current["power"]:
                self.scan_results[idx] = {"freq": freq, "power": power}

        if len(self.scan_results) > 200:
            top_items = sorted(
                self.scan_results.items(),
                key=lambda item: item[1]["power"],
                reverse=True,
            )[:200]
            self.scan_results = dict(top_items)

        self._frequenzliste_anzeigen()

    def _frequenzliste_anzeigen(self):
        frequenzen, pegel = self.canvas.line.get_data()
        self.save_png_btn.setEnabled(bool(len(frequenzen)))
        vorher = self.freq_list.currentItem()
        auswahl = vorher.data(QtCore.Qt.UserRole) if vorher is not None else None
        position = self.freq_list.verticalScrollBar().value()
        self.freq_list.clear()
        for index in np.argsort(-np.asarray(pegel), kind="stable")[:20]:
            freq = float(frequenzen[index])
            item = QtWidgets.QListWidgetItem(_messwert(freq, pegel[index]))
            item.setData(QtCore.Qt.UserRole, freq)
            self.freq_list.addItem(item)
            if freq == auswahl:
                self.freq_list.setCurrentItem(item)
        self.freq_list.verticalScrollBar().setValue(position)

    def _frequenz_anzeigen(self, freq):
        self.freq_label.setText(anzeigetext("Frequenz") + f"  {_zahl(freq / 1e6, 4)} MHz")

    @QtCore.pyqtSlot(str)
    def _scanfehler(self, text):
        self.canvas.messprotokoll.append(f"{datetime.now():%H:%M:%S} · " + anzeigetext("Scanfehler"))
        self._phasen_abbrechen()
        self.log.appendPlainText(anzeigetext(text))
        self.statusBar().showMessage(anzeigetext(text), 10000)
        self._refresh_dashboard_status()

    @QtCore.pyqtSlot(float)
    def update_frequency(self, freq):
        """Neue Frequenzauswahl verarbeiten."""
        if self.sender() is self.scanner and not self.scanner._running.is_set():
            return
        if self.manual_lock:
            self.log.appendPlainText(
                anzeigetext(f"Automatische Frequenz ignoriert (Manuell aktiv): {freq/1e6:.3f} MHz")
            )
            self.freq_history.appendleft(freq / 1e6)
            return
        self._set_frequency_and_process(freq, source="scan")

    @QtCore.pyqtSlot(QtWidgets.QListWidgetItem)
    def _anzeigeoption(self, schlüssel, aktiv):
        self.canvas.optionen[schlüssel] = aktiv
        self.canvas.zeichnen()

    def _markieren(self, hz):
        self.auswahl_hz = hz
        self.canvas.markierung.set_xdata([hz, hz])
        self.canvas.markierung.set_visible(True)
        self.canvas.draw_idle()
        self.statusBar().showMessage(anzeigetext("Auswahl") + f" · {_zahl(hz / 1e6, 6)} MHz", 6000)

    def _abstimmen(self, hz):
        self._markieren(hz)
        self._set_manual_lock(True)
        self._set_frequency_and_process(hz, source="manual")

    def _merken(self, hz):
        name, ok = QtWidgets.QInputDialog.getText(
            self, anzeigetext("Favoriten"), f"{_zahl(hz / 1e6, 6)} MHz",
            text=self.favoriten.get(str(hz), ""))
        if ok and name.strip():
            self.favoriten[str(hz)] = name.strip()[:80]
            self._profil_speichern()

    @staticmethod
    def _gültige_favoriten(daten):
        return isinstance(daten, dict) and all(
            isinstance(k, str) and k.isascii() and k.isdecimal() and len(k) <= 10
            and 0 < int(k) <= 2147483647 and str(int(k)) == k
            and isinstance(v, str) and v.isprintable() and 0 < len(v.strip()) <= 80
            for k, v in daten.items())

    def _favoritendatei(self, laden):
        dialog = QtWidgets.QFileDialog
        wählen = dialog.getOpenFileName if laden else dialog.getSaveFileName
        pfad, _ = wählen(self, anzeigetext("Favoriten"), "Favoriten.json", "JSON (*.json)")
        if not pfad:
            return
        try:
            if laden:
                with open(pfad, encoding="utf-8-sig") as datei:
                    daten = json.load(datei)
                if not self._gültige_favoriten(daten):
                    raise ValueError(anzeigetext("Ungültige Favoriten"))
                for hz, name in daten.items():
                    self.favoriten.setdefault(hz, name)
                self._profil_speichern()
            else:
                with open(pfad, "w", encoding="utf-8") as datei:
                    json.dump(self.favoriten, datei, ensure_ascii=False, indent=2)
        except (ValueError, OSError) as fehler:
            QtWidgets.QMessageBox.warning(self, anzeigetext("Favoriten"), str(fehler))

    def _favoriten(self):
        self._favoritenmenü(self.sender(), self.auswahl_hz or self.current_frequency, self._abstimmen)

    def _favoritenmenü(self, knopf, hz, übernehmen):
        menü = QtWidgets.QMenu(self)
        speichern = menü.addAction(anzeigetext("Auswahl speichern") +
                                  (f" · {_zahl(hz / 1e6, 6)} MHz" if hz else ""))
        speichern.setEnabled(bool(hz))
        menü.addAction(anzeigetext("JSON importieren"), lambda: self._favoritendatei(True))
        menü.addAction(anzeigetext("JSON exportieren"), lambda: self._favoritendatei(False))
        menü.addSeparator()
        for zahl, name in sorted(self.favoriten.items(), key=lambda paar: int(paar[0])):
            eintrag = menü.addMenu(f"{name.replace('&', '&&')} · {_zahl(int(zahl) / 1e6, 6)} MHz")
            eintrag.addAction(anzeigetext("Übernehmen"), lambda z=zahl: übernehmen(int(z)))
            eintrag.addAction(anzeigetext("Umbenennen"), lambda z=zahl: self._merken(int(z)))
            def entfernen(z=zahl):
                self.favoriten.pop(z, None)
                self._profil_speichern()
            eintrag.addAction(anzeigetext("Entfernen"), entfernen)
        if menü.exec_(knopf.mapToGlobal(knopf.rect().bottomLeft())) == speichern:
            self._merken(round(hz))
        menü.deleteLater()

    def _aufnahmeregeln(self):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(anzeigetext("Aufnahmen"))
        formular = QtWidgets.QFormLayout(dialog)
        felder = {}
        for k, titel in (("stille", "Digitale Stille verwerfen"),
                         ("auto_mp3", "Auto-MP3 bei unverschlüsselter Sprache (Direktempfang)")):
            feld = QtWidgets.QCheckBox(anzeigetext(titel))
            feld.setChecked(self.aufnahmeoptionen.get(k, False))
            formular.addRow(feld)
            felder[k] = feld
        if not ffmpeg_pfad():
            felder["auto_mp3"].setChecked(False)
            felder["auto_mp3"].setEnabled(False)
            formular.addRow(QtWidgets.QLabel(anzeigetext("FFmpeg fehlt")))
        for k, titel, maximum in (("mindestdauer", "Mindestdauer (s)", 3600),
                                   ("tage", "Höchstalter (Tage)", 36500),
                                   ("mb", "Speicher je Ordner (MiB)", 1000000)):
            feld = QtWidgets.QSpinBox()
            feld.setRange(0, maximum)
            feld.setValue(self.aufnahmeoptionen.get(k, 0))
            feld.setSpecialValueText(anzeigetext("Aus"))
            formular.addRow(anzeigetext(titel), feld)
            felder[k] = feld
        hinweis = QtWidgets.QLabel(anzeigetext("Aktive Grenzen löschen ältere TD-Aufnahmen nach Aufnahmeende dauerhaft. Die neueste bleibt erhalten."))
        hinweis.setWordWrap(True)
        formular.addRow(hinweis)
        tasten = QtWidgets.QDialogButtonBox
        knöpfe = tasten(tasten.Ok | tasten.Cancel)
        knöpfe.accepted.connect(dialog.accept)
        knöpfe.rejected.connect(dialog.reject)
        formular.addRow(knöpfe)
        if dialog.exec_():
            self.aufnahmeoptionen.update({k: f.isChecked() if isinstance(f, QtWidgets.QCheckBox)
                                         else f.value() for k, f in felder.items()})
            if hasattr(self, "schnell"):
                self.schnell._automatische_aufnahme()
                self.schnell._aufnahme_text()
            self._profil_speichern()
        dialog.deleteLater()

    def _diagnosetext(self):
        direkt = hasattr(self, "schnell") and not self.erweitert.isChecked()
        c = getattr(self.schnell, "kurve", None) if direkt else self.canvas
        zeilen = [datetime.now().isoformat(timespec="seconds"),
                  f"FFmpeg · {bool(shutil.which('ffmpeg'))}"]
        if direkt:
            if self.schnell.dekoder is not None:
                empfänger = self.schnell.dekoder._live_audio_backend
                if isinstance(empfänger, ZeitschlitzDecoder):
                    for i, kanal in enumerate(empfänger.kanäle):
                        zeilen.append(f"TS {i+1} · " + direkttext("Sprache · Vollrahmen / Teilrahmen / ausgelassen")
                                      + f" · {kanal.vollrahmen} / {kanal.teilrahmen} / {kanal.fremdrahmen}"
                                      + f" · Δ8/12 {kanal.doppelabstände}/{kanal.dreifachabstände}")
                        if self.schnell.mischer:
                            zeilen.append(direkttext(self.schnell.mischer.puffer[i].anzeige()[0]))
                    if empfänger.taktwerte:
                        zeilen.append(direkttext("350 Zeitschlitze · erkannt / verpasst / korrigiert / neu synchronisiert")
                                      + " · " + " / ".join(map(str, empfänger.taktwerte)))
                    if empfänger.taktverlauf:
                        zeilen.append(wort(
                            "Sync-Verlauf · Ende · Treffer / Lücken / Korrekturen / Neustarts · neue Aussetzer TS 1–4",
                            "Sync history · end · hits / misses / corrections / restarts · new dropouts TS 1–4"))
                        for zeit, werte, aussetzer in empfänger.taktverlauf:
                            zeilen.append(zeit + " · " + " / ".join(map(str, werte)) + " · "
                                          + (" / ".join(map(str, aussetzer)) if aussetzer else "—"))
                if isinstance(empfänger, WindowsLiveAudio):
                    zeilen.append(direkttext("Sprache · Vollrahmen / Teilrahmen / ausgelassen") +
                                  f" · {empfänger.vollrahmen} / {empfänger.teilrahmen} / {empfänger.fremdrahmen}")
                    zeilen.append(wort("Abstände im selben Sprachkanal · 8 / 12 Zeitschlitze",
                                        "Same voice channel intervals · 8 / 12 slots")
                                  + f" · {empfänger.doppelabstände} / {empfänger.dreifachabstände}")
                    if empfänger.taktwerte:
                        zeilen.append(direkttext("350 Zeitschlitze · erkannt / verpasst / korrigiert / neu synchronisiert")
                                      + " · " + " / ".join(map(str, empfänger.taktwerte)))
                qualität = self.schnell.dekoder.empfangsqualität
                zeilen.append(direkttext(qualität.signalanzeige()))
                zeilen.append(direkttext(qualität.anzeige()))
                if verlauf_signal := qualität.signal(verlauf=True):
                    zeilen.extend([verlauf_signal, direkttext("QPSK-Schätzung nach DSD-neo · kleinere EVM ist besser")])
            zeilen.extend(self.schnell.audiobericht())
        if c is None:
            return "\n".join(zeilen + ["", anzeigetext("Aufnahmen")] + verlauf())
        zeilen += [
                  f"{anzeigetext('Läufe')} · {c.messungen}",
                  f"{anzeigetext('Messpunkte')} · {len(c.raster)}"]
        if len(c.raster):
            zeilen.extend([f"{c.raster[0]/1e6:.6f} – {c.raster[-1]/1e6:.6f} MHz",
                           f"Min / Median / Max · {min(c.rohdaten):.2f} / "
                           f"{np.median(c.rohdaten):.2f} / {max(c.rohdaten):.2f} dB"])
        return "\n".join(zeilen + ["", anzeigetext("Messverlauf")] + list(c.messprotokoll)
                         + ["", anzeigetext("Aufnahmen")] + verlauf())

    def _diagnose(self):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(anzeigetext("Diagnose"))
        layout = QtWidgets.QVBoxLayout(dialog)
        ausgabe = QtWidgets.QPlainTextEdit(self._diagnosetext())
        ausgabe.setReadOnly(True)
        layout.addWidget(ausgabe)
        erneuern = QtWidgets.QPushButton(anzeigetext("Aktualisieren"))
        erneuern.clicked.connect(lambda: ausgabe.setPlainText(self._diagnosetext()))
        layout.addWidget(erneuern)
        speichern = QtWidgets.QPushButton(anzeigetext("Diagnose speichern"))
        layout.addWidget(speichern)
        def export():
            ziel, _ = QtWidgets.QFileDialog.getSaveFileName(dialog, dialog.windowTitle(),
                                                            "TETRA-Diagnose.txt", "Text (*.txt)")
            if ziel:
                try:
                    with open(ziel, "w", encoding="utf-8") as datei:
                        datei.write(ausgabe.toPlainText() + "\n")
                except OSError as fehler:
                    QtWidgets.QMessageBox.warning(dialog, dialog.windowTitle(), str(fehler))
        speichern.clicked.connect(export)
        dialog.resize(600, 400)
        dialog.exec_()
        dialog.deleteLater()

    def _select_frequency_from_list(self, item):
        """Frequenz aus der Liste ausw\u00e4hlen und manuell tunen."""
        freq = item.data(QtCore.Qt.UserRole)
        if not freq:
            return
        self._set_manual_lock(True)
        self._set_frequency_and_process(freq, source="manual")

    def _set_frequency_and_process(self, freq, source="manual"):
        """Gemeinsamer Einstieg zum Setzen der Frequenz und Starten des Players."""
        self._frequenz_anzeigen(freq)
        if source == "manual":
            self.log.appendPlainText(anzeigetext(f"Manuell ausgew\u00e4hlt: {freq/1e6:.3f} MHz"))
        else:
            self.log.appendPlainText(anzeigetext(f"Gew\u00e4hlte Frequenz: {freq/1e6:.3f} MHz"))
        self.freq_history.appendleft(freq / 1e6)
        self.current_frequency = freq
        self.current_tune_frequency = freq
        self.current_xlate_hz = 0.0
        self.current_iq_mode = "normal"
        # Beim Spektrum belegt rtl_power den Stick exklusiv.
        if source == "manual":
            self._phasen_abbrechen()
            self.scanner.stop()
            if not self.tetra_auto_cb.isChecked():
                self.player.start(freq)
        self.tetra_start_btn.setEnabled(True)
        if self.tetra_auto_cb.isChecked() and not self.phasenwechsel.isActive():
            self.start_decoding()
        self._refresh_dashboard_status()

    def _set_manual_lock(self, enabled: bool):
        self.manual_lock = enabled
        if self.manual_lock_btn.isChecked() != enabled:
            self.manual_lock_btn.blockSignals(True)
            self.manual_lock_btn.setChecked(enabled)
            self.manual_lock_btn.blockSignals(False)
        status = "Manuell" if enabled else "Automatisch"
        _anzeigetext_setzen(self.manual_lock_btn, f"Modus: {status}")
        self.log.appendPlainText(anzeigetext(f"Modus gewechselt: {status}"))

    def _toggle_manual_lock(self, enabled: bool):
        self._set_manual_lock(enabled)

    @QtCore.pyqtSlot()
    def notify_activity(self):
        """Visuelle Anzeige, wenn Aktivität erkannt wird."""
        self.activity_led.set_color("red")
        QtCore.QTimer.singleShot(500, lambda: self.activity_led.set_color("green"))

    def start_decoding(self):
        """Startet die TETRA-Dekodierkette."""
        if self.current_frequency is None:
            return
        self._phasen_abbrechen()
        name, device_id = self._current_device_info()
        if self.stop_calibration(wait=True) is False:
            return False
        if self.stop_tetra_signal_search(wait=True) is False:
            return False
        self._update_ppm(self.ppm_spin.value())
        self.decoder.device_id = device_id
        self.decoder.gain = _normalize_gain_setting(self.config.get("gain", "max"))
        self.decoder.tune_frequency_hz = self.current_tune_frequency or self.current_frequency
        self.decoder.xlate_hz = float(self.current_xlate_hz or 0.0)
        self.decoder.iq_mode = str(self.current_iq_mode or "normal")
        self.scanner.stop()
        self.player.stop()
        self.tetra_start_btn.setEnabled(False)
        self.tetra_stop_btn.setEnabled(True)
        self.tetra_output.clear()
        self.sds_fenster.leeren()
        self._encrypted_notice_shown = False
        rec = self.record_audio_cb.isChecked()
        audio_mode = self._audio_mode()
        audio_requested = audio_mode != "off" and self.play_audio_cb.isChecked()
        self.decoder.audio_requested = bool(audio_requested)
        self.decoder.requested_audio_mode = audio_mode
        if audio_requested and self.decoder.audio_output_supported():
            if self.dec_audio_player.start(record=rec):
                if audio_mode == "always":
                    _anzeigetext_setzen(self.audio_status_label, "Audio-Status: Wiedergabe aktiv")
                else:
                    _anzeigetext_setzen(self.audio_status_label, "Audio-Status: wartet auf unverschlüsselte Sprache")
            else:
                _anzeigetext_setzen(self.audio_status_label, "Audio-Status: Audiogerät nicht verfügbar")
        elif audio_requested:
            _anzeigetext_setzen(self.audio_status_label, "Audio-Status: keine audiofähige Decoder-Kette verfügbar")
            self._append_plain_text(
                self.tetra_output,
                "Audioausgabe ist nur bei unverschlüsselter Sprache und "
                "audiofähiger Decoder-Kette möglich."
            )
        else:
            _anzeigetext_setzen(self.audio_status_label, "Audio-Status: ausgeschaltet")
        self._refresh_dashboard_status()
        if device_id is None:
            device_text = "ohne Index"
        else:
            device_text = f"Index {device_id}"
        self._append_plain_text(
            self.log,
            f"Dekodierung gestartet mit Gerät {device_text} ({name}) "
            f"bei {self.current_frequency/1e6:.3f} MHz "
            f"(Tuning {self.decoder.tune_frequency_hz/1e6:.4f} MHz, "
            f"Kanalversatz {self.decoder.xlate_hz:+.0f} Hz, IQ {self.decoder.iq_mode})"
        )
        self.decoder.start(self.current_frequency)

    def stop_decoding(self):
        """Stoppt die TETRA-Dekodierung."""
        self.decoder.stop()
        self.dec_audio_player.stop()
        _anzeigetext_setzen(self.audio_status_label, "Audio-Status: gestoppt")
        self._refresh_dashboard_status()

    def start_tetra_signal_search(self):
        """Sucht echte TETRA-Signale und prüft Kandidaten mit dem Dekoder."""
        self._phasen_abbrechen()
        if self.tetra_signal_search and self.tetra_signal_search.isRunning():
            return

        name, device_id = self._current_device_info()
        if self.stop_calibration(wait=True) is False:
            return False
        self.stop_decoding()
        self.scanner.stop()
        self.player.stop()
        self._update_ppm(self.ppm_spin.value())
        gain_setting = _normalize_gain_setting(self.config.get("gain", "max"))
        self.config["gain"] = gain_setting

        ranges = self._ausgewaehlte_tetra_bereiche()
        range_text = self._bereichs_text()

        if self.probe_all_candidates_cb.isChecked():
            max_candidates = None
            limit_text = "alle gefundenen Kandidaten"
        else:
            max_candidates = int(self.max_candidates_spin.value())
            limit_text = f"maximal {max_candidates} Kandidaten"

        self.signal_search_table.setRowCount(0)
        self._signal_search_rows = {}
        self._set_signal_search_buttons(True)
        self._append_plain_text(
            self.log,
            f"TETRA-Signalsuche gestartet mit Gerät {name}, PPM {self.ppm_spin.value()}, "
            f"Gain {_resolve_gain_value(gain_setting):.1f} dB, Bereich {range_text}, "
            f"{limit_text}."
        )
        self._append_plain_text(self.tetra_output, "TETRA-Signalsuche gestartet.")

        worker = TetraSignalSearchWorker(
            ranges=ranges,
            device_id=device_id,
            ppm=self.ppm_spin.value(),
            gain=gain_setting,
            scan_seconds=5,
            probe_seconds=6,
            max_candidates=max_candidates,
            parent=self,
        )
        worker.log.connect(self._append_signal_search_log)
        worker.candidate.connect(self._upsert_signal_candidate)
        worker.finished.connect(self._tetra_signal_search_finished)
        self.tetra_signal_search = worker
        worker.start()

    def stop_tetra_signal_search(self, wait=False):
        """Stoppt die laufende TETRA-Signalsuche."""
        worker = self.tetra_signal_search
        if not worker or not worker.isRunning():
            return
        worker.stop()
        if wait and not worker.wait(1200):
            self.log.appendPlainText(anzeigetext("Warte auf laufende Aufgaben …"))
            return False
        self._set_signal_search_buttons(False)
        return True

    def _set_signal_search_buttons(self, running: bool):
        self.tetra_search_btn.setEnabled(not running)
        self.tetra_search_stop_btn.setEnabled(running)
        if hasattr(self, "overview_search_btn"):
            self.overview_search_btn.setEnabled(not running)
        if hasattr(self, "overview_stop_search_btn"):
            self.overview_stop_search_btn.setEnabled(running)
        self._refresh_dashboard_status()

    @QtCore.pyqtSlot(str)
    def _append_signal_search_log(self, text: str):
        self._append_plain_text(self.log, text)
        self._append_plain_text(self.tetra_output, f"[Signalsuche] {text}")
        logger.info(text)

    @QtCore.pyqtSlot(dict)
    def _upsert_signal_candidate(self, info: dict):
        self._upsert_overview_candidate(info)
        freq = float(info.get("frequency_hz") or 0)
        if freq <= 0:
            return
        key = int(round(freq))
        row = self._frequenzzeile(self.signal_search_table, freq)
        if row is None:
            row = self.signal_search_table.rowCount()
            self.signal_search_table.insertRow(row)

        status = str(info.get("status", ""))
        values = [
            f"{freq/1e6:.4f} MHz",
            f"{float(info.get('power', 0.0)):.1f} dB",
            status,
            str(info.get("details", "")),
            str(info.get("audio", "")),
        ]
        self.signal_search_table.setSortingEnabled(False)
        for column, value in enumerate(values):
            limit = 180 if column == 3 else 80
            item = self._tabellen_item(value, limit=limit, übersetzbar=column in (2, 3, 4))
            if column == 0:
                item.setData(QtCore.Qt.UserRole, freq)
                item.setData(
                    QtCore.Qt.UserRole + 1,
                    float(info.get("probe_frequency_hz") or freq),
                )
                item.setData(QtCore.Qt.UserRole + 2, float(info.get("xlate_hz") or 0.0))
                item.setData(QtCore.Qt.UserRole + 3, str(info.get("iq_mode") or "normal"))
            elif column == 1:
                item.setData(QtCore.Qt.UserRole, float(info.get("power", 0.0)))
            if status == "bestätigt":
                item.setBackground(QtGui.QColor("#c8f7c5"))
            elif status in ("unklar", "möglich"):
                item.setBackground(QtGui.QColor("#fff4bf"))
            elif status in ("Fehler", "kein TETRA"):
                item.setBackground(QtGui.QColor("#f5d0d0"))
            if item.background().style() != QtCore.Qt.NoBrush:
                item.setForeground(QtGui.QColor("#172937"))
            self.signal_search_table.setItem(row, column, item)
        self._sortiere_frequenztabelle(self.signal_search_table, self._signal_search_rows)
        row = self._signal_search_rows.get(key, row)

        lines = info.get("lines") or []
        if lines and status in ("bestätigt", "unklar"):
            angezeigte_zeilen = 0
            for line in lines[:300]:
                if _decoder_line_for_ui(line) and angezeigte_zeilen < 80:
                    self._append_plain_text(
                        self.tetra_output,
                        f"[{freq/1e6:.4f} MHz] {line}",
                        übersetzbar=False,
                    )
                    self._append_decoder_data(line)
                    angezeigte_zeilen += 1
                if status == "bestätigt":
                    self.current_frequency = freq
                    self.parse_cell_info(line)
                    self.parse_network_info(line)
                    self.parse_packet_type(line)
                    self.parse_talkgroups(line)
            if status == "bestätigt":
                self._frequenz_anzeigen(freq)
                self.current_tune_frequency = float(info.get("probe_frequency_hz") or freq)
                self.current_xlate_hz = float(info.get("xlate_hz") or 0.0)
                self.current_iq_mode = str(info.get("iq_mode") or "normal")
                self.tetra_start_btn.setEnabled(True)
                self.signal_search_table.selectRow(row)
                self._scroll_zeile_sichtbar(self.signal_search_table, row, immer=True)
                self._append_plain_text(
                    self.log,
                    f"TETRA-Signal bestätigt auf {freq/1e6:.4f} MHz."
                )
        else:
            self._scroll_zeile_sichtbar(self.signal_search_table, row)
        self._refresh_dashboard_status()

    @QtCore.pyqtSlot()
    def _tetra_signal_search_finished(self):
        if self.sender() is not None and self.sender() is not self.tetra_signal_search:
            return
        self._set_signal_search_buttons(False)
        self._append_plain_text(self.log, "TETRA-Signalsuche beendet.")
        self._append_plain_text(self.tetra_output, "TETRA-Signalsuche beendet.")
        self.tetra_signal_search = None
        if self.monitoring_active:
            delay_ms = int(self.config.get("monitor_cycle_delay_sec", 5)) * 1000
            self.monitor_timer.start(max(1000, delay_ms))
        self._refresh_dashboard_status()

    def _selected_signal_candidate(self):
        kandidaten = [(self.signal_search_table, 2)]
        if hasattr(self, "overview_channel_table"):
            kandidaten.append((self.overview_channel_table, 1))

        tabelle = None
        status_spalte = 2
        row = -1
        for tab, spalte in kandidaten:
            auswahl = tab.selectionModel().selectedRows() if tab.selectionModel() else []
            if auswahl:
                tabelle = tab
                status_spalte = spalte
                row = auswahl[0].row()
                break
        if row < 0:
            for tab, spalte in kandidaten:
                if tab.currentRow() >= 0:
                    tabelle = tab
                    status_spalte = spalte
                    row = tab.currentRow()
                    break
        if row < 0:
            return None
        freq_item = tabelle.item(row, 0)
        status_item = tabelle.item(row, status_spalte)
        if not freq_item:
            return None
        freq = freq_item.data(QtCore.Qt.UserRole)
        if not freq:
            try:
                freq = float(freq_item.text().split()[0].replace(",", ".")) * 1e6
            except (ValueError, IndexError):
                return None
        probe_frequency = freq_item.data(QtCore.Qt.UserRole + 1) or freq
        xlate_hz = freq_item.data(QtCore.Qt.UserRole + 2) or 0.0
        iq_mode = freq_item.data(QtCore.Qt.UserRole + 3) or "normal"
        status = _tabellen_quelltext(status_item)
        return {
            "frequency": float(freq),
            "probe_frequency": float(probe_frequency),
            "xlate_hz": float(xlate_hz),
            "iq_mode": str(iq_mode),
            "status": status,
        }

    @QtCore.pyqtSlot(QtWidgets.QTableWidgetItem)
    def _decode_signal_candidate_from_item(self, item):
        if hasattr(self, "overview_channel_table") and item.tableWidget() is self.overview_channel_table:
            self.signal_search_table.clearSelection()
            self.signal_search_table.setCurrentCell(-1, -1)
        elif item.tableWidget() is self.signal_search_table and hasattr(self, "overview_channel_table"):
            self.overview_channel_table.clearSelection()
            self.overview_channel_table.setCurrentCell(-1, -1)
        self.decode_selected_signal_candidate()

    def decode_selected_signal_candidate(self):
        """Übernimmt die markierte Suchfrequenz und startet die TETRA-Dekodierung."""
        selected = self._selected_signal_candidate()
        if not selected:
            self.log.appendPlainText(anzeigetext("Bitte zuerst eine Frequenz aus der Signalsuche markieren."))
            return
        freq = selected["frequency"]
        status = selected["status"]
        self.stop_monitoring()
        if self.stop_tetra_signal_search(wait=True) is False:
            return False
        self._set_manual_lock(True)
        self._frequenz_anzeigen(freq)
        self.freq_history.appendleft(freq / 1e6)
        self.current_frequency = freq
        self.current_tune_frequency = selected["probe_frequency"]
        self.current_xlate_hz = selected["xlate_hz"]
        self.current_iq_mode = selected["iq_mode"]
        self.tetra_start_btn.setEnabled(True)
        if status != "bestätigt":
            self.log.appendPlainText(
                anzeigetext(f"Frequenz {freq/1e6:.4f} MHz ist nicht bestätigt ({status}); "
                "Dekodierung wird trotzdem gestartet.")
            )
        else:
            self.log.appendPlainText(
                anzeigetext(f"Bestätigte TETRA-Frequenz übernommen: {freq/1e6:.4f} MHz "
                f"(Tuning {self.current_tune_frequency/1e6:.4f} MHz, "
                f"Kanalversatz {self.current_xlate_hz:+.0f} Hz, "
                f"IQ {self.current_iq_mode}).")
            )
        self._refresh_dashboard_status()
        self.start_decoding()

    def _toggle_dec_audio(self, enabled: bool):
        if enabled and self._audio_mode() == "off":
            self._set_audio_mode("safe")
        elif not enabled and self._audio_mode() != "off":
            self._set_audio_mode("off")
        if enabled and self.decoder._running.is_set():
            self.dec_audio_player.start(record=self.record_audio_cb.isChecked())
        else:
            self.dec_audio_player.stop()
        self._refresh_dashboard_status()

    def _encrypted_signal(self):
        self.dec_audio_player.stop()
        _anzeigetext_setzen(self.audio_status_label, "Audio-Status: Verschlüsselungshinweis · vorsorglich stumm")
        _hinweis_setzen(self.audio_status_label, "Der Hinweis kann das Netz oder einzelne Ressourcen betreffen. Audio bleibt vorsorglich stumm.")
        if not self._encrypted_notice_shown:
            self._encrypted_notice_shown = True
            self._append_plain_text(
                self.log,
                "Verschlüsselungshinweis, Audioausgabe bleibt vorsorglich aus.",
            )
        self._refresh_dashboard_status()

    @QtCore.pyqtSlot(str)
    def _append_decoder_meldung(self, line: str):
        self._append_tetra(line, eigene_meldung=True)

    def _append_tetra(self, line: str, eigene_meldung=False):
        if not self._line_matches_selected_talkgroup(line):
            return
        flt = self.filter_edit.text()
        if flt:
            try:
                if not re.search(flt, line):
                    return
            except re.error:
                pass
        if "RESOURCE" in line and "CRC=0" not in line and "Encr=0" in line:
            self.sds_fenster.aufnehmen(datetime.now().strftime("%H:%M:%S  ·  "), meldungstext(line))
        vollstaendig = bool(self.config.get("log_decoder_lines", False))
        sichtbar = vollstaendig or _decoder_line_for_ui(line)
        if sichtbar:
            self._append_plain_text(self.tetra_output, line, übersetzbar=eigene_meldung)
        if vollstaendig:
            logger.info(line)
        if sichtbar:
            self._append_decoder_data(line)
        if line.startswith("Audioausgabe:"):
            _anzeigetext_setzen(self.audio_status_label, f"Audio-Status: {line.split(':', 1)[1].strip()}")
            self._refresh_dashboard_status()
        if line.startswith("Audiohinweis:"):
            _anzeigetext_setzen(self.audio_status_label, f"Audio-Status: {line.split(':', 1)[1].strip()}")
            self._refresh_dashboard_status()
        self.parse_cell_info(line)
        self.parse_network_info(line)
        self.parse_packet_type(line)
        self.parse_talkgroups(line)

    def _decoder_finished(self):
        self.tetra_start_btn.setEnabled(True)
        self.tetra_stop_btn.setEnabled(False)
        self.dec_audio_player.stop()
        _anzeigetext_setzen(self.audio_status_label, "Audio-Status: Dekoder gestoppt")
        self._refresh_dashboard_status()

    def start(self):
        self._phasen_abbrechen()
        if self.stop_calibration(wait=True) is False:
            return False
        if self.stop_tetra_signal_search(wait=True) is False:
            return False
        name, device_id = self._current_device_info()
        self.scanner.device = name
        self.player.device = name
        self.scanner.device_id = device_id
        self.player.device_id = device_id
        gain_setting = _normalize_gain_setting(self.config.get("gain", "max"))
        self.config["gain"] = gain_setting
        self.scanner.gain = gain_setting
        self.player.gain = gain_setting
        self.decoder.gain = gain_setting
        self.decoder.device_id = device_id
        self._update_ppm(self.ppm_spin.value())
        bereiche = self._ausgewaehlte_tetra_bereiche()
        f_start = min(start for _label, start, _end in bereiche)
        f_end = max(end for _label, _start, end in bereiche)
        if device_id is None:
            device_text = "ohne Index"
        else:
            device_text = f"Index {device_id}"
        self.log.appendPlainText(
            anzeigetext(f"Scan gestartet mit Gerät {device_text} ({name}) "
            f"({self._bereichs_text()}, {f_start/1e6:.0f}-{f_end/1e6:.0f} MHz)")
        )
        self.scanner.stop()
        self.player.stop()
        self.stop_decoding()
        self.auswahl_hz = None
        self.canvas.update_spectrum([], [])
        self.scan_results.clear()
        self._frequenzliste_anzeigen()
        if not self.manual_lock:
            self.current_frequency = None
            self.tetra_start_btn.setEnabled(False)
            _anzeigetext_setzen(self.freq_label, "Frequenz: k. A.")
        self.scanner.start(f_start, f_end)
        self._refresh_dashboard_status()

    def stop(self, wait=False, *, zeitplan_behalten=False):
        self.startkalibrierung.stop()
        self._phasen_abbrechen()
        if not zeitplan_behalten and not self._closing:
            self.scheduler_enable_cb.setChecked(False)
        self.log.appendPlainText(anzeigetext("Stoppe"))
        self.stop_monitoring()
        self.stop_calibration(wait=wait)
        self.stop_tetra_signal_search(wait=wait)
        self.scanner.stop()
        self.player.stop()
        self.stop_decoding()
        self._refresh_dashboard_status()

    def closeEvent(self, event):
        if hasattr(self, "schnell"):
            self.schnell.stoppen()
            if any(w and w.isRunning() for w in (self.schnell.suche, self.schnell.prüfung)):
                event.ignore()
                self.setEnabled(False)
                QtCore.QTimer.singleShot(250, self.close)
                return
        if not self._closing:
            self._closing = True
            self.scheduler_timer.stop()
            self.stop()
        if any(arbeiter and arbeiter.isRunning() for arbeiter in (
            self.setup_worker, self.calibration_worker, self.tetra_signal_search
        )):
            event.ignore()
            self.setEnabled(False)
            self.statusBar().showMessage(anzeigetext("Warte auf laufende Aufgaben …"))
            QtCore.QTimer.singleShot(250, self.close)
            return
        self._store_current_settings()
        self._persist_talkgroups_to_config()
        self._persist_selected_talkgroups_to_config()
        self._profil_speichern()
        super().closeEvent(event)

    # ----- Hilfsmethoden -----
    def _profil_speichern(self):
        if not save_config(self.config):
            QtWidgets.QMessageBox.warning(self, "TETRA Decode", anzeigetext(
                "Speichern fehlgeschlagen. Bitte Profil, Schreibrechte und Schlüsselbund prüfen."
            ))

    def _store_current_settings(self):
        self.config["ppm"] = int(self.ppm_spin.value())
        self.config["audio_agc_level"] = int(self.agc_slider.value())
        self.config["freq_range_label"] = self._frequenzbereich_quelltext()
        self.config["calibration_ref_mhz"] = float(self.ref_freq_spin.value())
        self.config["calibration_search_khz"] = int(self.cal_span_spin.value())
        self.config["calibrate_on_start"] = bool(self.calibrate_on_start_cb.isChecked())
        self.config["audio_mode"] = self._audio_mode()
        self.config["record_audio"] = bool(self.record_audio_cb.isChecked())
        self.config["log_decoder_lines"] = bool(self.log_decoder_lines_cb.isChecked())
        self.config["ui_profile_version"] = 3
        self.config["tetra_probe_all_candidates"] = bool(
            self.probe_all_candidates_cb.isChecked()
        )
        self.config["tetra_max_candidates"] = int(self.max_candidates_spin.value())
        if self.rf_gain_max_cb.isChecked():
            self.config["gain"] = "max"
        else:
            self.config["gain"] = float(self.rf_gain_spin.value())

    def _grundstil(self):
        return """
        QMainWindow, QWidget {
            background: #f5f7fa;
            color: #17202a;
            font-size: 10.5pt;
        }
        QLabel { background: transparent; }
        QCheckBox { spacing: 7px; }
        QCheckBox::indicator, QTableView::indicator {
            width: 14px; height: 14px; border-radius: 3px;
            border: 1px solid #71869b; background: white;
        }
        QCheckBox::indicator:checked, QTableView::indicator:checked {
            background: #1265ae; border: 1px solid #084d8d;
        }
        QCheckBox::indicator:disabled { border-color: #b7c2cf; }
        QCheckBox::indicator:disabled:checked { background: #8299ae; }
        QListWidget {
            color: #172937; background: white; alternate-background-color: #eff5fa;
            border: 1px solid #d5dfe9; border-radius: 5px;
        }
        QListWidget::item { padding: 4px 9px; }
        QListWidget::item:selected { background: #145c9d; color: white; }
        QTabWidget::pane {
            border: 1px solid #ccd5df;
            background: #ffffff;
            top: -1px;
        }
        QTabBar::tab {
            background: #e8edf2;
            color: #243447;
            border: 1px solid #ccd5df;
            padding: 8px 10px;
            margin-right: 2px;
            min-width: 56px;
        }
        QTabBar::tab:selected {
            background: #ffffff;
            border-bottom: 3px solid #0b5cad;
            color: #0b5cad;
        }
        QLabel#appTitle {
            font-size: 18pt;
            font-weight: 700;
            color: #0f2437;
        }
        QLabel#appSubtitle {
            color: #607080;
            font-size: 10pt;
        }
        QFrame#statusCard {
            background: #ffffff;
            border: 1px solid #d9e1ea;
            border-radius: 8px;
        }
        QLabel#statusTitle {
            color: #607080;
            font-size: 9pt;
        }
        QLabel#statusValue {
            color: #102030;
            font-size: 14pt;
            font-weight: 700;
        }
        QLabel#statusDetail {
            color: #607080;
            font-size: 9pt;
        }
        QPushButton {
            background: #ffffff;
            border: 1px solid #b7c2cf;
            border-radius: 6px;
            padding: 6px 8px;
        }
        QPushButton:hover {
            border-color: #3c7dc4;
            background: #f2f7fd;
        }
        QPushButton:focus, QLineEdit:focus, QComboBox:focus {
            border: 1px solid #1265ae;
        }
        QPushButton:pressed {
            background: #dceafa;
        }
        QPushButton:disabled {
            color: #8b98a8;
            background: #edf1f5;
        }
        QPushButton[klasse="primaer"] {
            color: #ffffff;
            background: #0b5cad;
            border-color: #0b5cad;
            font-weight: 700;
        }
        QPushButton[klasse="primaer"]:checked {
            background: #b73d2f;
            border-color: #b73d2f;
        }
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {
            background: #ffffff;
            border: 1px solid #c5cfda;
            border-radius: 5px;
            padding: 5px;
        }
        QTableWidget {
            background: #ffffff;
            alternate-background-color: #f7f9fb;
            border: 1px solid #d3dce6;
            selection-background-color: #cfe5ff;
            selection-color: #102030;
        }
        QHeaderView::section {
            background: #edf2f7;
            border: 0;
            border-right: 1px solid #d3dce6;
            border-bottom: 1px solid #d3dce6;
            padding: 7px;
            font-weight: 700;
        }
        QLabel#audioStatus {
            color: #0b5cad;
            font-weight: 700;
        }
        QLabel#footerLabel {
            color: #7a8795;
            font-size: 8.5pt;
        }
        """

    def _system_design(self):
        if self.config.get("theme") == "system" and system_dunkel() != self.dunkel:
            self.apply_theme("system")

    def apply_theme(self, theme: str):
        wahl = theme
        if theme == "system":
            theme = "dark" if system_dunkel() else "light"
        self.dunkel = theme == "dark"
        # Ein Layout für beide Designs. Nur Farben wechseln.
        stil = self._grundstil()
        if self.dunkel:
            stil += """
                QWidget { background: #19232d; color: #e4ecf4; }
                QLabel { background: transparent; }
                QLabel#appTitle, QLabel#statusValue { color: #f3f6fa; }
                QLabel#appSubtitle, QLabel#statusDetail, QLabel#statusTitle,
                QLabel#footerLabel { color: #b7c9dc; }
                QLabel#audioStatus { color: #62b9ff; }
                QFrame#statusCard { background: #233446; border-color: #405469; }
                QFrame#statusCard QLabel { background: transparent; }
                QListWidget, QTableWidget, QTabWidget::pane, QLineEdit, QComboBox,
                QSpinBox, QDoubleSpinBox, QPlainTextEdit, QAbstractItemView {
                    color: #e4ecf4; background: #19232d; border-color: #536981;
                    alternate-background-color: #223141;
                    selection-background-color: #32678f; selection-color: white;
                }
                QPushButton, QHeaderView::section, QTabBar::tab {
                    background: #455364; color: #f3f6fa; border-color: #536981;
                }
                QPushButton:hover, QTabBar::tab:selected {
                    background: #32678f; color: white; border-color: #62b9ff;
                }
                QPushButton:pressed { background: #284869; }
                QPushButton:disabled { background: #303e4d; color: #b4c6d9; }
                QComboBox:disabled, QDoubleSpinBox:disabled, QDoubleSpinBox QLineEdit:disabled,
                QCheckBox:disabled { color: #b4c6d9; }
                QPushButton[klasse="primaer"] { background: #1468ac; color: white; }
                QPushButton[klasse="primaer"]:checked { background: #ac372e; }
                QCheckBox::indicator:unchecked, QTableView::indicator:unchecked {
                    background: #19232d; border-color: #9fafbf;
                }
                QCheckBox::indicator:checked, QTableView::indicator:checked {
                    background: #36c7bc; border-color: #62b9ff;
                }
            """
        self.setStyleSheet(stil)
        self.config["theme"] = wahl
        if hasattr(self, "schnell"):
            self.schnell.instrumente.dunkel = self.dunkel
            self.schnell.instrumente.update()
            self.schnell._aktivität(time.monotonic())
            self.schnell._ansicht_wechseln()
            if getattr(self.schnell, "kurve", None):
                self.schnell.kurve.design(self.dunkel)
        self.canvas.design(theme == "dark")
        _diagrammfarben(self.stats_ax, theme == "dark")
        self.stats_canvas.draw_idle()
        for index in range(self.tabs.count()):
            self.tabs.widget(index).anordnen()

    def _on_theme_change(self, index: int):
        theme_value = self.theme_combo.itemData(index) or "light"
        self.apply_theme(theme_value)

    def save_spectrum_png(self):
        path = os.path.expanduser("~/TetraScans")
        os.makedirs(path, exist_ok=True)
        fname = datetime.now().strftime("scan_%Y%m%d_%H%M%S.png")
        self.canvas.fig.savefig(os.path.join(path, fname))
        self.log.appendPlainText(anzeigetext(f"Spektrum gespeichert: {fname}"))

    def _phasen_abbrechen(self):
        self.phasenwechsel.stop()
        self.zyklusende.stop()

    def run_scheduled_cycle(self):
        if self._closing or not self.scheduler_timer.isActive() or self.monitoring_active:
            return
        if self.phasenwechsel.isActive() or self.zyklusende.isActive():
            return
        if self.start() is not False:
            self.phasenwechsel.start(5000)

    def _run_decode_phase(self):
        if self._closing or not self.scheduler_timer.isActive():
            return
        self.scanner.stop()
        if self.current_frequency:
            self.start_decoding()
        self.zyklusende.start(min(60000, self.scheduler_timer.interval() - 5500))

    def _zyklus_beenden(self):
        self.stop(zeitplan_behalten=True)

    def send_telegram(self, text: str):
        token = self.token_edit.text().strip()
        chat = self.chat_edit.text().strip()
        if not token or not chat or not requests:
            return
        threading.Thread(
            target=self._telegram_senden,
            args=(f"https://api.telegram.org/bot{token}/sendMessage",),
            kwargs={"data": {"chat_id": chat, "text": text}},
            daemon=True,
        ).start()

    @staticmethod
    def _telegram_senden(url, data):
        try:
            requests.post(url, data=data, timeout=(3, 8), allow_redirects=False).raise_for_status()
        except requests.RequestException:
            logger.warning("Telegram-Versand fehlgeschlagen.")

    def _append_decoder_data(self, line: str):
        if not hasattr(self, "decoder_data_table"):
            return
        zeit = datetime.now().strftime("%H:%M:%S")
        freq_text = ""
        if self.current_frequency is not None:
            freq_text = f"{self.current_frequency/1e6:.4f} MHz"
        typ = _decoder_line_type(line)
        self.decoder_data.append({
            "zeit": zeit,
            "freq": freq_text,
            "typ": typ,
            "line": line,
        })
        row = self.decoder_data_table.rowCount()
        self.decoder_data_table.insertRow(row)
        werte = [zeit, freq_text, typ, line]
        for column, value in enumerate(werte):
            item = self._tabellen_item(value, limit=220 if column == 3 else 80)
            if typ in ("CRC OK", "Netzinfo"):
                item.setBackground(QtGui.QColor("#c8f7c5"))
            elif typ in ("Verschlüsselung", "Status"):
                item.setBackground(QtGui.QColor("#fff4bf"))
            if item.background().style() != QtCore.Qt.NoBrush:
                item.setForeground(QtGui.QColor("#172937"))
            self.decoder_data_table.setItem(row, column, item)
        if self.decoder_data_table.rowCount() > self.decoder_data.maxlen:
            self.decoder_data_table.removeRow(0)
        self.decoder_data_table.scrollToBottom()

    def parse_network_info(self, line: str):
        info = _extract_sysinfo(line)
        if not info:
            return
        freq_text = ""
        if self.current_frequency is not None:
            freq_text = f"{self.current_frequency/1e6:.4f} MHz"
        key = info.get("dl_hz", freq_text)
        self.network_infos[key] = info
        details = (
            f"DL {info['dl_hz']/1e6:.4f} MHz, "
            f"UL {info['ul_hz']/1e6:.4f} MHz, "
            f"Service {info['service_details']}"
        )
        if info.get("cck_id"):
            details += f", CCK ID {info['cck_id']}"
        if info.get("hyperframe"):
            details += f", Hyperframe {info['hyperframe']}"
        self.log.appendPlainText(anzeigetext(f"TETRA-Netzinfo: {details}"))

    def update_cells(self, cell):
        cid = cell.get("cell")
        if not cid:
            return
        self.cells[cid] = cell
        self.cell_table.setRowCount(len(self.cells))
        for row, info in enumerate(self.cells.values()):
            self.cell_table.setItem(row, 0, QtWidgets.QTableWidgetItem(str(info.get("cell", ""))))
            self.cell_table.setItem(row, 1, QtWidgets.QTableWidgetItem(str(info.get("lac", ""))))
            self.cell_table.setItem(row, 2, QtWidgets.QTableWidgetItem(str(info.get("mcc", ""))))
            self.cell_table.setItem(row, 3, QtWidgets.QTableWidgetItem(str(info.get("mnc", ""))))
            self.cell_table.setItem(row, 4, QtWidgets.QTableWidgetItem(str(info.get("freq", ""))))

    def update_stats(self):
        self.stats_ax.clear()
        types = list(self.packet_counts.keys())
        vals = [self.packet_counts[t] for t in types]
        self.stats_ax.bar(types, vals)
        self.stats_ax.set_xlabel(anzeigetext("Pakettyp"))
        self.stats_ax.set_ylabel(anzeigetext("Anzahl"))
        _diagrammfarben(self.stats_ax, self.dunkel)
        self.stats_canvas.draw_idle()

    def export_cells_csv(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            anzeigetext("CSV speichern"),
            "cells.csv",
            anzeigetext("CSV-Dateien (*.csv)"),
        )
        if not path:
            return
        with open(path, "w") as fh:
            fh.write("Zelle,LAC,MCC,MNC,Frequenz\n")
            for c in self.cells.values():
                fh.write(
                    f"{c.get('cell','')},{c.get('lac','')},"
                    f"{c.get('mcc','')},{c.get('mnc','')},{c.get('freq','')}\n"
                )

    def update_scheduler(self):
        enabled = self.scheduler_enable_cb.isChecked()
        interval = self.scheduler_interval_spin.value()
        self.config["scheduler_enabled"] = enabled
        self.config["scheduler_interval"] = interval
        if enabled:
            self.scheduler_timer.start(interval * 60 * 1000)
        else:
            self.scheduler_timer.stop()
            if self.phasenwechsel.isActive() or self.zyklusende.isActive():
                self._zyklus_beenden()

    def parse_cell_info(self, line: str):
        m = re.search(r"Cell\s*ID[:=]\s*(\w+).*LAC[:=]\s*(\w+).*MCC[:=]\s*(\d+).*MNC[:=]\s*(\d+)", line, re.I)
        if not m:
            return
        cell = {
            "cell": m.group(1),
            "lac": m.group(2),
            "mcc": m.group(3),
            "mnc": m.group(4),
            "freq": f"{self.current_frequency/1e6:.3f}"
        }
        self.update_cells(cell)

    def parse_packet_type(self, line: str):
        types = ["SDS", "MM", "CM"]
        for t in types:
            if t in line:
                self.packet_counts[t] = self.packet_counts.get(t, 0) + 1
                self.update_stats()
                self.send_telegram(
                    f"TETRA-Aktivit\u00e4t auf {self.current_frequency/1e6:.4f} MHz: {t} empfangen"
                )
                break

    def parse_talkgroups(self, line: str):
        ids = self._extract_talkgroup_ids(line)
        if not ids:
            return
        now = datetime.now()
        gruppen = set(extract_talkgroup_ids(line, nur_gruppen=True))
        for tg_id in ids:
            info = self.talkgroups.get(tg_id, {"count": 0, "last_seen": now})
            info["gruppe"] = bool(info.get("gruppe") or tg_id in gruppen)
            info["count"] = info.get("count", 0) + 1
            info["last_seen"] = now
            if self.current_frequency is not None:
                info["freq"] = f"{self.current_frequency/1e6:.4f} MHz"
            self.talkgroups[tg_id] = info
        self._update_talkgroups_table()
        self._refresh_dashboard_status()

    def _extract_talkgroup_ids(self, line: str):
        return extract_talkgroup_ids(line)

    def _update_talkgroups_table(self):
        if not hasattr(self, "talkgroup_table"):
            return
        sortiert = sorted(
            self.talkgroups.items(),
            key=lambda item: item[1].get("last_seen") or datetime.min,
            reverse=True,
        )
        self.talkgroup_table.blockSignals(True)
        self.talkgroup_table.setRowCount(len(sortiert))
        for row, (tg_id, info) in enumerate(sortiert):
            count = info.get("count", 0)
            last_seen = info.get("last_seen")
            last_text = last_seen.strftime("%Y-%m-%d %H:%M:%S") if last_seen else ""
            freq_text = str(info.get("freq", ""))
            auswahl_item = QtWidgets.QTableWidgetItem("")
            auswahl_item.setFlags(
                auswahl_item.flags() | QtCore.Qt.ItemIsUserCheckable
            )
            auswahl_item.setCheckState(
                QtCore.Qt.Checked
                if str(tg_id) in self.selected_talkgroups
                else QtCore.Qt.Unchecked
            )
            self.talkgroup_table.setItem(row, 0, auswahl_item)
            self.talkgroup_table.setItem(row, 1, QtWidgets.QTableWidgetItem(str(tg_id)))
            self.talkgroup_table.setItem(row, 2, QtWidgets.QTableWidgetItem(freq_text))
            self.talkgroup_table.setItem(row, 3, QtWidgets.QTableWidgetItem(str(count)))
            self.talkgroup_table.setItem(row, 4, QtWidgets.QTableWidgetItem(last_text))
            art = "Sprechgruppe" if info.get("gruppe") else "Adresse" if "gruppe" in info else "Unbekannt"
            self.talkgroup_table.setItem(row, 5, self._tabellen_item(art, übersetzbar=True))
        self.talkgroup_table.blockSignals(False)

    def _handle_talkgroup_selection_change(self, item: QtWidgets.QTableWidgetItem):
        if item.column() != 0:
            return
        tg_item = self.talkgroup_table.item(item.row(), 1)
        if not tg_item:
            return
        tg_id = str(tg_item.text()).strip()
        if not tg_id:
            return
        if item.checkState() == QtCore.Qt.Checked:
            self.selected_talkgroups.add(tg_id)
        else:
            self.selected_talkgroups.discard(tg_id)
        self._persist_selected_talkgroups_to_config()
        self._refresh_dashboard_status()

    def _set_all_talkgroup_selection(self, selected: bool):
        ids = {str(tg_id) for tg_id in self.talkgroups.keys()}
        if selected:
            self.selected_talkgroups = ids
        else:
            self.selected_talkgroups = set()
        self._persist_selected_talkgroups_to_config()
        self._update_talkgroups_table()
        self._refresh_dashboard_status()

    def _on_talkgroup_filter_change(self, enabled: bool):
        self.config["talkgroup_filter_enabled"] = bool(enabled)
        status = "aktiv" if enabled else "aus"
        self.log.appendPlainText(anzeigetext(f"Sprechgruppen-Filter {status}."))
        self._refresh_dashboard_status()

    def _line_matches_selected_talkgroup(self, line: str) -> bool:
        filter_enabled = (
            hasattr(self, "talkgroup_filter_cb")
            and self.talkgroup_filter_cb.isChecked()
        )
        if not filter_enabled or not self.selected_talkgroups:
            return True
        ids = self._extract_talkgroup_ids(line)
        if not ids:
            return True
        return any(tg_id in self.selected_talkgroups for tg_id in ids)

    def _load_talkgroups_from_config(self):
        gespeicherte = self.config.get("talkgroups", {})
        if not isinstance(gespeicherte, dict):
            return
        for tg_id, info in gespeicherte.items():
            if not isinstance(info, dict):
                continue
            last_seen = info.get("last_seen")
            parsed_last = None
            if isinstance(last_seen, str):
                try:
                    parsed_last = datetime.fromisoformat(last_seen)
                except ValueError:
                    parsed_last = None
            self.talkgroups[str(tg_id)] = {
                "count": int(info.get("count", 0)),
                "last_seen": parsed_last,
                **({"gruppe": info["gruppe"]} if isinstance(info.get("gruppe"), bool) else {}),
                "freq": str(info.get("freq", "")),
            }

    def _load_selected_talkgroups_from_config(self):
        gespeicherte = self.config.get("selected_talkgroups", [])
        if isinstance(gespeicherte, list):
            self.selected_talkgroups = {str(tg_id) for tg_id in gespeicherte}
        else:
            self.selected_talkgroups = set()

    def _persist_talkgroups_to_config(self):
        gespeicherte = {}
        for tg_id, info in self.talkgroups.items():
            last_seen = info.get("last_seen")
            gespeicherte[str(tg_id)] = {
                "count": int(info.get("count", 0)),
                "last_seen": last_seen.isoformat() if last_seen else "",
                **({"gruppe": info["gruppe"]} if "gruppe" in info else {}),
                "freq": str(info.get("freq", "")),
            }
        self.config["talkgroups"] = gespeicherte

    def _persist_selected_talkgroups_to_config(self):
        self.config["selected_talkgroups"] = sorted(self.selected_talkgroups)


if __name__ == "__main__":
    cli_parser = argparse.ArgumentParser(add_help=False)
    cli_parser.add_argument("--cli", action="store_true")
    cli_args, rest_args = cli_parser.parse_known_args()
    if cli_args.cli:
        sys.argv = [sys.argv[0]] + rest_args
        _starte_cli_modus("CLI-Modus wurde per --cli angefordert.")
        raise SystemExit(0)

    _install_crash_logging()

    if sys.platform == "win32":
        # Dieselbe Windows-Kennung wie in den installierten Verknüpfungen verwenden.
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ErikSchauer.TETRADecode")

    if not _qt_xcb_verfuegbar():
        _starte_cli_modus(
            "Qt-Plugin 'xcb' nicht gefunden. Bitte installiere die fehlenden "
            "System-Pakete für X11/Qt-xcb (z. B. libxcb, libxkbcommon-x11) oder "
            "starte das Programm in einer Umgebung mit grafischer Oberfläche. "
            "Alternativ kannst du 'QT_QPA_PLATFORM=offscreen' setzen, wenn eine "
            "headless Ausführung gewünscht ist."
        )
        raise SystemExit(0)

    try:
        sprachparser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        sprachparser.add_argument("--language", "--sprache", choices=("de", "en"))
        _, qt_argumente = sprachparser.parse_known_args()
        QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling)
        QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps)
        app = QtWidgets.QApplication([sys.argv[0]] + qt_argumente)
    except Exception as exc:
        _starte_cli_modus(
            "Qt konnte nicht gestartet werden. Bitte prüfe, ob die X11/Qt-xcb "
            "System-Pakete installiert sind oder ob du dich in einer headless "
            "Umgebung befindest. Fehlerdetails: "
            f"{exc}"
        )
        raise SystemExit(0)
    app.setApplicationVersion(PROGRAMMVERSION)
    app.setStyle("Fusion")
    w = MainWindow()
    w.schnellstart_einrichten()
    w.show()
    sys.exit(app.exec_())

# © 2026 Erik Schauer, do1ffe@darc.de
