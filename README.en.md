# TETRA Decode

[Windows download](https://tetra.do1ffe.de/) · Choose English next to Advanced. Start the SDR, choose a single frequency or scan range and click Start. Only receive transmissions you are authorized to access.

[Deutsche Dokumentation](README.md)

This German/English edition is an **alpha version**.

TETRA Decode is a Python/PyQt5 application for SDR frequency scans and TETRA
monitoring. It provides a spectrum display, decoder output, cell information,
talkgroup selection, packet statistics, scheduled scans and audio controls.
Reception depends on the connected SDR, its driver, the available signal and
the external decoder components.

## Direct reception tools

**Channel spectrum** opens a window with auto level, smoothing and waterfall. The GNU Radio channel filter supplies 256 samples around the tuned frequency without interrupting reception. Without samples the graph stays blank. Double-clicking or applying a favourite switches to single-frequency mode and briefly interrupts reception while keeping the identifier list.

Enable **Recordings → Auto MP3 for clear speech (direct reception)** to save approved voice audio in **TetraVoice** under your home folder. This option is off by default and requires FFmpeg. Files close after two seconds without voice data, on channel changes or when reception stops. FFmpeg writes directly to a temporary MP3 file. There is no WAV intermediate or fallback. Manual recording takes priority. Minimum duration and storage limits apply.

**TS 1–4** opens the four-slot mixer for one frequency in Windows direct reception. Choose automatic selection, a fixed slot or Mix all. Enter preferred SSIs separated by commas, highest priority first. Automatic selection uses explicit usage marker assignments from the last ten seconds and otherwise prefers the current audible slot. Ambiguous encryption indications block all slots as a precaution.

Recording saves separate MP3 files for all permitted voice slots at the original decoder level (100%), even if muted, deselected or set to zero volume.

**Record** toggles recording of permitted decoder audio and resets when reception stops. **Recordings** opens shared file rules including MP3. **Favourites** shares entries with advanced mode.

**Signal quality** shows estimated SNR and error vector magnitude (EVM) during Windows live reception. Higher SNR and lower EVM are better. The display uses the last second’s median, based on the [DSD-neo QPSK estimator](https://github.com/arancormonk/dsd-neo/blob/a828d7abdd56cb041d795c9312cebd6b811aebe2/src/io/radio/rtl_view_rings.cpp) with TETRA bandwidth correction. Noise alone may produce readings. Diagnostics includes the last 30 seconds’ ranges and CRC results for detected blocks.

**Diagnostics** separates estimated silence due to an empty buffer from time spent refilling it. The last 30 detected gaps include delivery intervals and buffer targets. CRC statistics cover only the displayed time window. On Windows, direct reception with 40 ms blocks starts with a 320 ms prebuffer instead of 240 ms.

## Spectrum, favourites and recordings

Under **Advanced → Spectrum**, click to select a sample, Ctrl-click for a nearby peak and double-click to tune and end scanning. Scroll to zoom and middle-click to reset. Right-click to save a favourite. **Favourites** supports renaming, removal and JSON import/export. Imports preserve existing names.

**Auto level** adjusts the vertical scale and waterfall colours. Disable it to freeze the range. **Smooth** affects only the curve. The waterfall shows up to 90 sweeps, newest at the top. **Diagnostics** displays raw statistics and up to 150 sweep and recording events each, with text export.

**Recordings** sets rules for new MP3 recordings. Use **Record** to start and finish a recording. The button shows the format and the duration of recorded audio. Waiting means the recorder is armed. The temporary MP3 file is renamed on completion. Filters and limits are off by default. Digital silence means all samples are zero. Minimum duration also discards short recordings containing audio. The Windows offline installer includes FFmpeg with libmp3lame for MP3 export.

Age and storage limits permanently delete older files using the new `voice_TS1_TD_` through `voice_TS4_TD_`, `voice_TD_` or `rec_TD_` naming scheme when a recording finishes. WAV and MP3 count together per folder. The latest recording is kept even if it exceeds the limit. Legacy filenames are left untouched.

## Select English

Open **Einstellungen → Sprache** and select **English**. In English, these
controls are labelled **Settings → Language**. The application saves your
selection in `~/.tetra_gui_config.json` (`%USERPROFILE%\.tetra_gui_config.json`
on Windows).

Without a saved choice, the interface uses German on a system with German as
its language and English on other systems. You can also choose the language
when starting the application:

```powershell
.\tetra-decode.exe --language en
.\tetra-decode.exe --language de
```

`--sprache` is the German alias for `--language`.

The language support described here is part of the current source code and
new packages built from it. Older executables do not gain English support
until they are replaced with a new build. External decoder output and helper
installation scripts may still use their original language.

Choose **System**, **Light** or **Dark** in the header. **Compact** frees up space for smaller displays. Expand **Audio details** for buffer diagnostics. The 60-second SNR graph and quality rating are indicative. Sync counts detected slots in the last window. Slots 1–4 show voice frames observed in the last 0.8 seconds. Grey slots may still carry data. The audio meter shows digital peak level.

Click a column header to sort. **Filter table** searches all columns without changing audio selection. Active IDs are highlighted for three seconds. Double-click a message to open **Details**.

## Windows package

The alpha Inno Setup package is named `TETRA-Decode-Windows-Alpha-DE-EN-Setup.exe`. Select
**English** in its language dialog, then follow the installation steps. The
desktop shortcut is optional. The installer language and the application's
saved language are separate settings.

The complete package includes the application, RTL-SDR tools, Zadig,
Osmocom-TETRA components, GNU Radio/Radioconda and the native Windows audio backend and FFmpeg. Installation and runtime work offline without WSL.
Installation requires administrator rights. The portable `tetra-decode.exe`
contains the Python GUI dependencies but requires the external SDR and
decoder tools separately.

Connect your receiver and make sure its driver is configured before starting
a scan. In **Settings**, select the receiver and check its tuning settings.
Then use the scan and decoder controls for your intended frequency range.
TETRA voice playback requires an audio backend and an unencrypted voice
channel. The native Windows build runs without WSL. An English interface does not change decoder
or hardware support.

If the installer reports a post-installation error, consult
`%ProgramData%\tetra-decode\windows-postinstall.log`.

## Run from source

Install Python and the packages listed in `requirements.txt` in a virtual
environment. For example, in Windows PowerShell from the repository folder:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe sdr_gui.py --language en
```

The RTL-SDR and Osmocom-TETRA tools are separate from the Python packages.
The native Windows demodulation pipeline also uses GNU Radio. For source
builds of Osmocom-TETRA, initialize the submodule first:

```powershell
git submodule update --init --recursive
```

`setup.ps1` and `install.ps1` are developer/fallback installation helpers.
On Linux, `setup.sh` and `install.sh` provide dependency setup. Review the
[German setup notes](README.md#einrichtung) for platform-specific details.

## Build the Windows installer

Use `scripts/build_windows_installer.ps1` to prepare the payload and build a
new executable and Inno Setup package. The complete build instructions and
component list are in [WINDOWS_INSTALLER.md](WINDOWS_INSTALLER.md).

---

© 2026 Erik Schauer, do1ffe@darc.de
