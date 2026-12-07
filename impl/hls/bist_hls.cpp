// HLS built-in self-test of one smoke case: the HLS top of the scenario (hls/src/scen_<x>.cpp) on the stimulus of
// the case, every output word compared with the expected one and folded into a CRC-32, as the RTL BIST designs of
// impl/bist/cases do. One translation unit: the case header first (it fixes the compile-time sizes of the
// scenario), then the scenario's source.
//
//   g++ ... -DBIST_CASE='"cases/A_serial.h"' impl/hls/bist_hls.cpp impl/hls/tb_bist_hls.cpp   (impl/hls/run_csim.py)
//   Vitis HLS: top bist_hls_top, source impl/hls/bist_hls.cpp           (impl/versal/hls/run_hls.tcl)
//
// Interface: ap_ctrl_hs block handshake (ap_start, ap_done, ap_idle, ap_ready) and five ap_vld outputs, so that a
// small RTL controller (impl/versal/hls/hls_bist_ctrl.v) starts it after reset and latches the result: no processor
// and no AXI master is needed to run it.
#ifndef BIST_CASE
#error "compile with -DBIST_CASE=\"cases/<case>.h\" (impl/hls/cases)"
#endif
#include BIST_CASE

#if defined(BIST_SCEN_A)
#include "../../hls/src/scen_a.cpp"
#elif defined(BIST_SCEN_B)
#include "../../hls/src/scen_b.cpp"
#elif defined(BIST_SCEN_C)
#include "../../hls/src/scen_c.cpp"
#elif defined(BIST_SCEN_DE)
#include "../../hls/src/scen_de.cpp"
#elif defined(BIST_SCEN_F)
#include "../../hls/src/scen_f.cpp"
#else
#error "the case header names no scenario"
#endif

#include "bist_hls.h"

// CRC-32 (reflected polynomial 0xEDB88320) of one 32-bit word, bit 0 first: zlib.crc32 of the word's 4 bytes.
static unsigned crc32_step(unsigned c, unsigned d) {
#pragma HLS INLINE
    for (int i = 0; i < 32; i++) {
#pragma HLS UNROLL
        const unsigned b = (c ^ (d >> i)) & 1u;
        c = (c >> 1) ^ (b ? 0xEDB88320u : 0u);
    }
    return c;
}

// Every output word is counted; from BIST_CHECK_FROM on (the last pass of A, D and E) it is compared with the
// expected word and folded into the CRC.
struct Checker {
    unsigned nout, nchk, nbad, first_bad, crc;
    void reset() {
        nout = 0;
        nchk = 0;
        nbad = 0;
        first_bad = 0xFFFFFFFFu;
        crc = 0xFFFFFFFFu;
    }
    void word(unsigned w) {
#pragma HLS INLINE
        if (nout >= BIST_CHECK_FROM && nchk < BIST_NCHK) {
            if (w != BIST_EXPECT[nchk]) {
                if (nbad == 0) first_bad = nchk;
                nbad++;
            }
            crc = crc32_step(crc, w);
            nchk++;
        }
        nout++;
    }
};

static unsigned lo16(long long v) { return (unsigned)(v & 0xFFFF); }

void bist_hls_top(unsigned* crc, unsigned* nchk, unsigned* nbad, unsigned* first_bad, bool* pass) {
#pragma HLS INTERFACE mode=ap_ctrl_hs port=return
#pragma HLS INTERFACE mode=ap_vld port=crc
#pragma HLS INTERFACE mode=ap_vld port=nchk
#pragma HLS INTERFACE mode=ap_vld port=nbad
#pragma HLS INTERFACE mode=ap_vld port=first_bad
#pragma HLS INTERFACE mode=ap_vld port=pass
    Checker ck;
    ck.reset();

#if defined(BIST_SCEN_A)
    // tb_scen_a: the frame BIST_PASSES times, the weights carried over
    phase_t U[A_K], V[A_K];
    for (int k = 0; k < A_K; k++) {
        U[k] = phase_t(BIST_U[k]);
        V[k] = phase_t(BIST_V[k]);
    }
    hls::stream<pix_t> in("bist_in"), out("bist_out");
#pragma HLS STREAM variable=in depth=BIST_NSTIM
#pragma HLS STREAM variable=out depth=BIST_NSTIM
    for (int p = 0; p < BIST_PASSES; p++) {
        for (int n = 0; n < BIST_NSTIM; n++) in.write(pix_t(BIST_STIM[n]));
        scen_a_top(in, out, pix_t(BIST_OFF), U, V, p == 0);
        for (int n = 0; n < BIST_NSTIM; n++) ck.word(lo16(afhls::ll(out.read())));
    }

#elif defined(BIST_SCEN_B)
    // tb_scen_b: one frame, two output streams (e and the bias b)
    hls::stream<pix_t> in("bist_in"), out("bist_out"), bias("bist_bias");
#pragma HLS STREAM variable=in depth=BIST_NSTIM
#pragma HLS STREAM variable=out depth=BIST_NSTIM
#pragma HLS STREAM variable=bias depth=BIST_NSTIM
    for (int n = 0; n < BIST_NSTIM; n++) in.write(pix_t(BIST_STIM[n]));
    scen_b_top(in, out, bias);
    for (int n = 0; n < BIST_NSTIM; n++) {
        const unsigned e = lo16(afhls::ll(out.read()));
        const unsigned b = lo16(afhls::ll(bias.read()));
        ck.word(e | (b << 16));
    }

#elif defined(BIST_SCEN_C)
    // tb_scen_c: one frame
    hls::stream<pix_t> in("bist_in"), out("bist_out");
#pragma HLS STREAM variable=in depth=BIST_NSTIM
#pragma HLS STREAM variable=out depth=BIST_NSTIM
    for (int n = 0; n < BIST_NSTIM; n++) in.write(pix_t(BIST_STIM[n]));
    scen_c_top(in, out, true);
    for (int n = 0; n < BIST_NSTIM; n++) ck.word(lo16(afhls::ll(out.read())));

#elif defined(BIST_SCEN_DE)
    // tb_scen_de: the frame BIST_PASSES times; a gated later pass takes its taps from the previous output
    pix_t prev[BIST_NSTIM];
    for (int n = 0; n < BIST_NSTIM; n++) prev[n] = pix_t(BIST_STIM[n]);
    hls::stream<pix_t> tap_in("bist_tap"), d_in("bist_d"), pix_out("bist_out");
    hls::stream<bool> flag_out("bist_flag");
#pragma HLS STREAM variable=tap_in depth=BIST_NSTIM
#pragma HLS STREAM variable=d_in depth=BIST_NSTIM
#pragma HLS STREAM variable=pix_out depth=BIST_NSTIM
#pragma HLS STREAM variable=flag_out depth=BIST_NSTIM
    for (int p = 0; p < BIST_PASSES; p++) {
        for (int n = 0; n < BIST_NSTIM; n++) {
            tap_in.write((DE_GATED && p > 0) ? prev[n] : pix_t(BIST_STIM[n]));
            d_in.write(pix_t(BIST_STIM[n]));
        }
        scen_de_top(tap_in, d_in, pix_out, flag_out, pix_t(BIST_OFF), (long long)BIST_A0_WQ, p == 0);
        for (int n = 0; n < BIST_NSTIM; n++) {
            const pix_t v = pix_out.read();
            const bool f = flag_out.read();
            prev[n] = v;
            ck.word(lo16(afhls::ll(v)) | ((f ? 1u : 0u) << 16));
        }
    }

#elif defined(BIST_SCEN_F)
    // tb_scen_f: n frames; per frame the mode, then per row NOB optical-black codes, W pixels [, W references]
    const int NOB = 1 << F_LOGNOB;
    hls::stream<pix_t> in("bist_in"), ref("bist_ref"), out("bist_out");
#pragma HLS STREAM variable=in depth=BIST_F_ROWS_DEPTH
#pragma HLS STREAM variable=ref depth=BIST_F_ROWS_DEPTH
#pragma HLS STREAM variable=out depth=BIST_F_ROWS_DEPTH
    int pos = 0;
    const int nf = (int)BIST_STIM[pos++];
    for (int f = 0; f < nf; f++) {
        const int mode = (int)BIST_STIM[pos++];
        for (int i = 0; i < F_H; i++) {
            for (int k = 0; k < NOB; k++) in.write(pix_t(BIST_STIM[pos++]));
            for (int j = 0; j < F_W; j++) in.write(pix_t(BIST_STIM[pos++]));
            if (F_XSEL)
                for (int j = 0; j < F_W; j++) ref.write(pix_t(BIST_STIM[pos++]));
        }
        scen_f_top(in, ref, out, mode, f == 0);
        for (int n = 0; n < F_W * F_H; n++) ck.word(lo16(afhls::ll(out.read())));
    }
#endif

    *crc = ~ck.crc;
    *nchk = ck.nchk;
    *nbad = ck.nbad;
    *first_bad = ck.first_bad;
    *pass = (ck.nbad == 0) && (ck.nchk == BIST_NCHK) && ((~ck.crc) == BIST_EXP_CRC) && (ck.nout == BIST_TOTAL);
}
