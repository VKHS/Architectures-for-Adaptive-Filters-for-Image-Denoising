// HLS built-in self-test of one core: the HLS C++ core of hardware/impl/hls/cores.h on the golden
// transactions of hardware/vectors, every output compared with the expected one and folded into a CRC-32 as the
// words {prediction, data} and {flag, error}, as the RTL BIST designs of hardware/impl/bist do.
//
//   g++ ... hardware/impl/hls/cases/bist_<case>.cpp hardware/impl/hls/cases/tb_<case>.cpp   (run_csim.py)
//   Vitis HLS: top bist_hls_top, source hardware/impl/hls/cases/bist_<case>.cpp          (versal/hls/run_hls.tcl)
//
// Interface: ap_ctrl_hs and five ap_vld outputs, like the HLS BIST designs of impl/hls, so the same
// controller and register file (hardware/impl/versal/hls/versal_bist_hls.v) run it on the Versal.
#ifndef BIST_CASE
#error "compile with -DBIST_CASE=\"cases/<case>.h\" (or one of the files of hardware/impl/hls/cases)"
#endif
#include BIST_CASE
#include "cores.h"
#include "bist_hls.h"

static unsigned crc32_step(unsigned c, unsigned d) {
#pragma HLS INLINE
    for (int i = 0; i < 32; i++) {
#pragma HLS UNROLL
        const unsigned b = (c ^ (d >> i)) & 1u;
        c = (c >> 1) ^ (b ? 0xEDB88320u : 0u);
    }
    return c;
}

void bist_hls_top(unsigned* crc, unsigned* nchk, unsigned* nbad, unsigned* first_bad, bool* pass) {
#pragma HLS INTERFACE mode=ap_ctrl_hs port=return
#pragma HLS INTERFACE mode=ap_vld port=crc
#pragma HLS INTERFACE mode=ap_vld port=nchk
#pragma HLS INTERFACE mode=ap_vld port=nbad
#pragma HLS INTERFACE mode=ap_vld port=first_bad
#pragma HLS INTERFACE mode=ap_vld port=pass
#if defined(BIST_CORE_A)
    afcore::CoreA core;
#elif defined(BIST_CORE_B)
    afcore::CoreB core;
#elif defined(BIST_CORE_C)
    afcore::CoreC core;
#elif defined(BIST_CORE_D)
    afcore::CoreD core;
#elif defined(BIST_CORE_E)
    afcore::CoreE core;
#elif defined(BIST_CORE_F)
    afcore::CoreF core;
#endif
    core.init();
    unsigned c = 0xFFFFFFFFu, nb = 0, fb = 0xFFFFFFFFu;
    for (int n = 0; n < BIST_NTX; n++) {
        const short* v = BIST_IN[n];          // d target prev slow adapt gate row threshold
        int16_t refs[BIST_REFS_WORDS];
        for (int k = 0; k < BIST_REFS_WORDS; k++) refs[k] = BIST_REFS[n][k];
        (void)refs;                           // B and C take no references
#if defined(BIST_CORE_A)
        const afcore::Result r = core.step(v[0], refs, v[4] != 0);
#elif defined(BIST_CORE_B)
        const afcore::Result r = core.step(v[0], v[2], v[3], v[4] != 0, v[6] != 0);
#elif defined(BIST_CORE_C)
        const afcore::Result r = core.step(v[0], v[1], v[4] != 0, v[6] != 0);
#elif defined(BIST_CORE_D)
        const afcore::Result r = core.step(v[0], refs, v[4] != 0, v[5] != 0, (uint16_t)v[7]);
#elif defined(BIST_CORE_E)
        const afcore::Result r = core.step(v[0], refs, v[4] != 0);
#elif defined(BIST_CORE_F)
        const afcore::Result r = core.step(v[0], refs, v[4] != 0);
#endif
        const unsigned w0 = (unsigned)(uint16_t)r.data | ((unsigned)(uint16_t)r.pred << 16);
        const unsigned w1 = ((unsigned)r.err & 0x1FFFFu) | ((r.flag ? 1u : 0u) << 17);
        c = crc32_step(crc32_step(c, w0), w1);
        const bool ok = r.data == BIST_EXPECT[n][0] && r.pred == BIST_EXPECT[n][1] && r.err == BIST_EXPECT[n][2] &&
                        (r.flag ? 1 : 0) == BIST_EXPECT[n][3];
        if (!ok) {
            if (nb == 0) fb = n;
            nb++;
        }
    }
    *crc = ~c;
    *nchk = BIST_NTX;
    *nbad = nb;
    *first_bad = fb;
    *pass = (nb == 0) && ((~c) == BIST_EXP_CRC);
}
