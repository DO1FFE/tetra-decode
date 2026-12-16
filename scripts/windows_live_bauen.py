#!/usr/bin/env python3
"""Windows-Liveempfänger mit MinGW und libosmocore 1.7.0 unter Debian bauen."""

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def ändern(datei, alt, neu):
    text = datei.read_bytes().decode("latin1").replace("\r\n", "\n")
    if text.count(alt) != 1:
        raise ValueError(f"Unbekannter Quellstand in {datei.name}: {alt[:40]}")
    datei.write_bytes(text.replace(alt, neu).encode("latin1"))


def synchronisation(src):
    phy = src / "phy"
    ändern(phy / "tetra_burst_sync.h", "enum rx_state state;",
           "enum rx_state state; unsigned int fehlfolge, vorlauf, phase;")
    sync = phy / "tetra_burst_sync.c"
    text = sync.read_text()
    sync.write_text(text[:text.index("static void make_bitbuf_space")])
    with (phy / "tetra_burst.c").open("a", encoding="utf8") as datei:
        datei.write("\n" + Path(__file__).with_name("windows_zeittakt.c").read_text("utf8"))


def zuweisung(src, mac):
    # RM(30,14) ist systematisch. Nur eindeutig korrigierbare Fehler zulassen.
    rm = src / "lower_mac/tetra_rm3014.c"
    ändern(rm, 'printf("rm_30_14_rows[%u] = 0x%08x\\n", i, val);', "")
    with rm.open("a", encoding="utf8") as datei:
        datei.write("""
static uint32_t masken[65536];
static unsigned syndrom(uint32_t wort) {
    return (wort ^ tetra_rm3014_compute(wort >> 16)) & 65535;
}
static void merken(uint32_t fehler) {
    unsigned s = syndrom(fehler);
    masken[s] = masken[s] ? UINT32_MAX : fehler;
}
int zuordnung(uint8_t *bits) {
    static int bereit;
    if (!bereit) {
        tetra_rm3014_init();
        for (int i=0; i<30; ++i) {
            uint32_t a = 1u << i;
            merken(a);
            for (int j=0; j<i; ++j) {
                uint32_t b = a | (1u << j);
                merken(b);
                for (int k=0; k<j; ++k) merken(b | (1u << k));
            }
        }
        bereit = 1;
    }
    uint32_t wort = 0;
    for (int i=0; i<30; ++i) wort = (wort << 1) | bits[i];
    unsigned s = syndrom(wort);
    if (s && (!masken[s] || masken[s] == UINT32_MAX)) return 0;
    wort ^= masken[s];
    for (int i=0; i<14; ++i) bits[i] = (wort >> (29-i)) & 1;
    return 1;
}
""")
    ändern(mac, "/* FIXME: RM3014-decode */", """
        extern int zuordnung(uint8_t *);
        tms->cur_burst.is_traffic = 0;
        tms->cur_burst.blk1_stolen = tms->cur_burst.blk2_stolen = false;
        if (!zuordnung(type4)) goto out;""")
    # Die Freigabe gilt nur innerhalb desselben synchronen Aufrufs.
    ändern(mac, "void tp_sap_udata_ind(", "__thread int sync_geprueft;\nvoid tp_sap_udata_ind(")
    ändern(mac, 'printf("TMB-SAP SYNC CC', """
        if (!tup->crc_ok) goto out;
        sync_geprueft = 1;
        printf("TMB-SAP SYNC CRC=1 CC""")
    ändern(src / "phy/tetra_burst.c", "tp_sap_udata_ind(TPSAP_T_SB1,", """
        extern __thread int sync_geprueft;
        sync_geprueft = 0;
        tp_sap_udata_ind(TPSAP_T_SB1,""")
    ändern(src / "phy/tetra_burst.c", "SB_BLK1_BITS, priv);",
           "SB_BLK1_BITS, priv);\n        if (!sync_geprueft) break;")
    # Ohne eine gültige erste Hälfte ist die Belegung der zweiten unbekannt.
    ändern(mac, "/* Set whether BLK1", """
    if (type == TPSAP_T_NDB && blk_num == BLK_1 && !tup->crc_ok)
        tms->cur_burst.blk2_stolen = true;
    /* Set whether BLK1""")


def bauen(kern, ziel, basis):
    projekt = Path(__file__).resolve().parents[1]
    src = basis / "src"
    shutil.copytree(projekt / "third_party/osmo-tetra/src", src)
    shutil.copytree("/usr/include/osmocom/core", basis / "osmocom/core")
    (basis / "config.h").write_text("#define HAVE_CTYPE_H 1\n")
    (basis / "osmocom/core/talloc.h").write_text("""
#pragma once
#include <stdarg.h>
#include <stdlib.h>
#include <stdio.h>
#define talloc_zero(ctx,t) ((t*)calloc(1,sizeof(t)))
#define talloc_zero_array(ctx,t,n) ((t*)calloc((n),sizeof(t)))
#define talloc_realloc(ctx,p,t,n) ((t*)realloc((p),(n)*sizeof(t)))
#define talloc_free free
#define talloc_strdup(ctx,s) strdup(s)
#define talloc_size(ctx,n) malloc(n)
#define talloc_named_const(ctx,n,s) malloc(n)
#define talloc_set_name_const(ctx,s) ((void)0)
static inline char *talloc_vasprintf(void *ctx, const char *fmt, va_list args) {
    char *text = NULL;
    va_list kopie;
    va_copy(kopie, args);
    int n = vsnprintf(NULL, 0, fmt, kopie);
    va_end(kopie);
    if (n >= 0 && (text = malloc((size_t)n+1)))
        vsnprintf(text, (size_t)n+1, fmt, args);
    return text;
}
""")
    for name in ("bits.c", "conv.c", "utils.c"):
        shutil.copy(kern / "src" / name, src)
    # Die portable Viterbi-Implementierung verwenden.
    ändern(src / "conv.c", "if ((code->N <= 4) && ((code->K == 5) || (code->K == 7)))\n\t\treturn osmo_conv_decode_acc(code, input, output);", "")
    rx = src / "tetra-rx.c"
    text = rx.read_text()
    ändern(rx, text[text.index("while ((opt"):text.index("while (1)")], """
    fd = 0;
    _setmode(fd, _O_BINARY);
    _setmode(1, _O_BINARY);
    setvbuf(stdout, NULL, _IONBF, 0);
    """)
    synchronisation(src)
    mac = src / "lower_mac/tetra_lower_mac.c"
    zuweisung(src, mac)
    ändern(mac, "#include <linux/limits.h>", "#include <limits.h>")
    text = mac.read_text()
    ändern(mac, text[text.index("/* If this is a traffic channel"):text.index("if (tbp->interleave_a)")], r"""
    int teil = type == TPSAP_T_NDB && blk_num == BLK_2 &&
               tms->cur_burst.blk1_stolen && !tms->cur_burst.blk2_stolen;
    if (tms->cur_burst.is_traffic && (type == TPSAP_T_SCH_F || teil)) {
        extern unsigned long long rahmennummer;
        if (!tcd->scramb_init || tcd->time.tn < 1 || tcd->time.tn > 4) goto out;
        char zeile[433];
        int n = teil ? 216 : 432;
        for (int i = 0; i < n; i++)
            zeile[i] = type4[i] ? '1' : '0';
        zeile[n] = 0;
        printf("\nTD-RAHMEN %llu %u %u %s\n", rahmennummer,
               (unsigned)tcd->time.tn, (unsigned)tms->cur_burst.is_traffic, zeile);
        fflush(stdout);
        goto out;
    }
    """)
    oben = src / "tetra_upper_mac.c"
    text = oben.read_text()
    ändern(oben, text[text.index("gsmtap_msg = tetra_gsmtap_makemsg"):text.index("tetra_gsmtap_sendmsg(gsmtap_msg);")+len("tetra_gsmtap_sendmsg(gsmtap_msg);")], "")
    (src / "windows.c").write_text("""
#include <osmocom/core/msgb.h>
int tun_alloc(char *dev) { return -1; }
void osmo_panic(const char *fmt, ...) { abort(); }
struct msgb *msgb_alloc(uint16_t size, const char *name) {
    struct msgb *m = calloc(1,sizeof(*m)+size);
    if (!m) abort();
    m->data_len = size;
    m->head = m->tail = m->data = m->_data;
    return m;
}
""")
    module = re.findall(r"([\w/]+)\.o\b", "\n".join(
        z for z in (src / "Makefile").read_text().splitlines() if z.startswith("libosmo-")))
    dateien = [m + ".c" for m in module if m not in ("tetra_gsmtap", "tuntap")]
    ziel.mkdir(exist_ok=True, parents=True)
    subprocess.run(["x86_64-w64-mingw32-gcc", "-O2", "-static", "-s", "-I.", "-I..",
                    "-include", "fcntl.h", "-include", "io.h", "-ffunction-sections",
                    "-Wl,--gc-sections", "-o", ziel.resolve() / "tetra-live.exe",
                    "tetra-rx.c", "windows.c", "conv.c", "bits.c", "utils.c", *dateien],
                   cwd=src, check=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as ordner:
        bauen(Path(sys.argv[1]), Path(sys.argv[2]), Path(ordner))

# © 2026 Erik Schauer, do1ffe@darc.de
