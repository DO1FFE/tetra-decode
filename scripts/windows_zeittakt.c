/* Windows-Empfang mit Zeittakt über fehlende Bursts hinweg (TETRA-Kit)
 * und gemeinsamer Phasenkorrektur von Training und Daten (DSD-neo).
 * Eigene Implementierung für die Trainingsfolgen aus tetra_burst.c.
 */
#include <phy/tetra_burst_sync.h>
#include <tetra_tdma.h>
#include <tetra_common.h>
#include <string.h>

enum { LAENGE = 510, RAND = 254, HALTEDAUER = 50 };
unsigned long long rahmennummer;

/* Indizes sind die empfangenen Bitpaare in binärer Reihenfolge. */
static const uint8_t korrektur[4][4] = {
    {0, 1, 2, 3}, {2, 0, 3, 1}, {3, 2, 1, 0}, {1, 3, 0, 2}
};

static int passt(const uint8_t *daten, const uint8_t *muster, int n, int phase, int toleranz)
{
    for (int i = 0; i < n; i += 2) {
        int wert = korrektur[phase][(daten[i] << 1) | daten[i+1]];
        toleranz -= (wert >> 1) != muster[i];
        toleranz -= (wert & 1) != muster[i+1];
        if (toleranz < 0) return 0;
    }
    return 1;
}

static int erkenne(const uint8_t *daten, int phase, int suche, int rand)
{
    if (passt(daten+214, y_bits, sizeof(y_bits), phase, suche ? 1 : 2))
        return TETRA_TRAIN_SYNC;
    if (suche) return -1;
    if (passt(daten+244, n_bits, sizeof(n_bits), phase, rand ? 0 : 1))
        return TETRA_TRAIN_NORM_1;
    if (passt(daten+244, p_bits, sizeof(p_bits), phase, rand ? 0 : 1))
        return TETRA_TRAIN_NORM_2;
    return -1;
}

int tetra_burst_sync_in(struct tetra_rx_state *rx, uint8_t *bits, unsigned int len)
{
    if (len > sizeof(rx->bitbuf) - rx->bits_in_buf) return -1;
    for (unsigned i = 0; i < len; ++i) rx->bitbuf[rx->bits_in_buf++] = bits[i] & 1;
    static unsigned empfangen, luecken, versetzt, neustarts;
    int pos = rx->vorlauf;
    int ende = rx->bits_in_buf;
    while (pos + LAENGE <= ende) {
        int suche = rx->state != RX_S_LOCKED;
        int art = -1, phase = rx->phase, start = pos;
        static const int versatz[] = {0, -2, 2, -4, 4};
        for (int k = 0; k < (suche ? 1 : 5) && art < 0; ++k) {
            start = pos + versatz[k];
            if (start < 0) continue;
            for (int p = 0; p < 4; ++p) {
                phase = (rx->phase + p) % 4;
                art = erkenne(rx->bitbuf + start, phase, suche, k || p);
                if (art >= 0) break;
            }
        }
        if (art < 0 && suche) {
            pos += 2;
            continue;
        }
        /* Bei einem größeren Sprung die alte Zeitbasis behalten, während
         * parallel nach einem eindeutigen SYNC oder zwei passenden Bursts
         * gesucht wird. Eine einzelne zufällige Bitfolge verstellt nichts. */
        if (art < 0) {
            if (ende - pos < 2 * LAENGE + RAND) break;
            for (int delta = 6; delta <= RAND && art < 0; delta += 2) {
                for (int vorzeichen = -1; vorzeichen <= 1 && art < 0; vorzeichen += 2) {
                    start = pos + vorzeichen * delta;
                    if (start < 0) continue;
                    for (int p = 0; p < 4; ++p) {
                        phase = (rx->phase + p) % 4;
                        int kandidat = erkenne(rx->bitbuf + start, phase, 0, 1);
                        if (kandidat < 0) continue;
                        if (kandidat == TETRA_TRAIN_SYNC ||
                            erkenne(rx->bitbuf + start + LAENGE, phase, 0, 1) >= 0) {
                            art = kandidat;
                            break;
                        }
                    }
                }
            }
        }
        if (art >= 0 && start + LAENGE > ende) break;
        if (rahmennummer && rahmennummer % 350 == 0) {
            printf("\nTD-TAKT %u %u %u %u\n", empfangen, luecken, versetzt, neustarts);
            empfangen = luecken = versetzt = neustarts = 0;
        }
        ++rahmennummer;
        tetra_tdma_time_add_tn(&t_phy_state.time, 1);
        if (art < 0) {
            /* Einen beschädigten Burst auslassen, die vier Zeitschlitze weiterzählen. */
            ++luecken;
            if (++rx->fehlfolge >= HALTEDAUER) {
                ++neustarts;
                rx->state = RX_S_UNLOCKED;
                pos += 2;
            } else pos += LAENGE;
            continue;
        }
        ++empfangen;
        if (!suche && start != pos) ++versetzt;
        rx->fehlfolge = 0;
        rx->phase = phase;
        rx->state = RX_S_LOCKED;
        uint8_t block[LAENGE];
        for (int j = 0; j < LAENGE; j += 2) {
            int paar = (rx->bitbuf[start+j] << 1) | rx->bitbuf[start+j+1];
            int wert = korrektur[phase][paar];
            block[j] = wert >> 1;
            block[j+1] = wert & 1;
        }
        tetra_burst_rx_cb(block, LAENGE, art, rx->burst_cb_priv);
        pos = start + LAENGE;
    }
    int verbraucht = pos > RAND ? pos - RAND : 0;
    rx->vorlauf = pos - verbraucht;
    rx->bits_in_buf -= verbraucht;
    memmove(rx->bitbuf, rx->bitbuf + verbraucht, rx->bits_in_buf);
    return len;
}

/* © 2026 Erik Schauer, do1ffe@darc.de */
