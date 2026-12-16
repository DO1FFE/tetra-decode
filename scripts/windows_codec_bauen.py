"""Windows-Versuch mit lokal vorbereiteten ETSI-Quellen, ohne Download oder Installation."""

import argparse
from pathlib import Path
import subprocess
import tempfile


def bauen(quelle, ziel, compiler):
    ziel.mkdir(parents=True, exist_ok=True)
    varianten = [
        ("c", "/* Parse arguments", "while( 1 )", "fin=stdin; fout=stdout;",
         ["cdec_tet.c", "sub_cd.c"]),
        ("s", "/* Passed arguments", "/* Initialization of decoder",
         "f_serial=stdin; f_syn=stdout;",
         ["sdec_tet.c", "sub_sc_d.c", "sub_dsp.c", "fbas_tet.c", "fexp_tet.c", "fmat_tet.c"]),
    ]
    with tempfile.TemporaryDirectory() as ordner:
        for kürzel, anfang, ende, zuordnung, module in varianten:
            text = (quelle / f"{kürzel}decoder.c").read_bytes().decode("latin1")
            # Das letzte unbenutzte Wort transportiert Teilrahmen und Kanalwechsel.
            if kürzel == "c":
                lesen = (quelle / "sub_cd.c").read_bytes()
                stelle = b"ptr_block = block+1;"
                if lesen.count(stelle) != 1 or text.count("if( fwrite( &bfi1,") != 1:
                    raise ValueError("Unbekannte Kanaldecoder-Version")
                # Diagnoseausgaben dürfen den binären Kanal nicht verschieben.
                lesen = lesen.replace(b'printf("Input soft bit', b'fprintf(stderr, "Input soft bit')
                modul = Path(ordner) / "kanal.c"
                modul.write_bytes(lesen.replace(stelle, b"""
                extern Word16 Frame_stealing;
                extern int neuer_kanal;
                int flags = (block[689] & 0xfffc) == 0x5440 ? block[689] & 3 : 0;
                Frame_stealing = flags & 1;
                neuer_kanal = flags & 2;
                ptr_block = block+1;"""))
                module = ["cdec_tet.c", modul]
                text = "int neuer_kanal;\n" + text.replace("if( fwrite( &bfi1,", """
                if (Frame_stealing)
                    for (int j=0; j<137; ++j) Reordered_array[j] = 0;
                bfi1 |= neuer_kanal;
                if( fwrite( &bfi1,""")
            else:
                stelle = "Bits2prm_Tetra(serial, parm);"
                if text.count(stelle) != 1:
                    raise ValueError("Unbekannte Sprachdecoder-Version")
                text = text.replace(stelle, """
                if (serial[0] & 2) {
                    Init_Decod_Tetra();
                    serial[0] &= 1;
                }
                Bits2prm_Tetra(serial, parm);""")
            start = text.index(anfang)
            grenze = text.index(ende, start)
            if text[start:grenze].count("fopen(") != 2:
                raise ValueError("Unbekannte Dateiverarbeitung im Decoder")
            # Ausschließlich temporäre Kopien an die Binärpipes anpassen.
            kopie = Path(ordner) / f"{kürzel}win.c"
            kopie.write_bytes((
                "#include <io.h>\n#include <fcntl.h>\n" + text[:start] + zuordnung +
                "\n_setmode(_fileno(stdin), _O_BINARY);\n"
                "_setmode(_fileno(stdout), _O_BINARY);\n"
                "setvbuf(stdout, NULL, _IONBF, 0);\n" + text[grenze:]
            ).encode("latin1"))
            subprocess.run([compiler, "-I.", "-O2", "-fwrapv", "-static", "-s",
                            "-o", ziel.resolve() / f"{kürzel}win.exe", kopie,
                            *module, "tetra_op.c"], cwd=quelle, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("quelle", type=Path, help="Vorbereitetes c-code-Verzeichnis")
    parser.add_argument("ziel", type=Path, help="Separates Ausgabeverzeichnis für Testprogramme")
    parser.add_argument("--compiler", default="x86_64-w64-mingw32-gcc")
    argumente = parser.parse_args()
    bauen(argumente.quelle, argumente.ziel, argumente.compiler)


# © 2026 Erik Schauer, do1ffe@darc.de
