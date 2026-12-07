// The six cores of hardware/rtl in HLS C++, in the configurations of their testbenches (hardware/tb): one
// transaction per call, the state (weights, bias, history) in the object, the arithmetic of hardware/rtl/lms_serial.v
// and scenario_b_bias.v word for word:
//
//   acc  = sum w[k] x[k]                      64-bit, Q24
//   pred = sat16(acc >> 12)                   (0 when bypassed)
//   err  = target - pred                      17 bits
//   mode 0: data = sat16(primary - pred)      1: data = pred        2: data = |err| > threshold ? pred : primary
//   w[k] = sat16(w[k] + ((err x[k]) >> (12 + MU_SHIFT)))   when adapting, not bypassed and not flagged
//
// The types are those of the RTL: 16-bit words, a 64-bit accumulator; HLS synthesizes them at these widths.
#pragma once
#include <stdint.h>

namespace afcore {

static inline int16_t sat16(int64_t v) {
#pragma HLS INLINE
    return v > 32767 ? (int16_t)32767 : (v < -32768 ? (int16_t)-32768 : (int16_t)v);
}

struct Result {
    int16_t data;
    int16_t pred;
    int32_t err;        // 17 significant bits
    bool flag;
};

// hardware/rtl/lms_serial.v
template <int TAPS, int MU_SHIFT>
struct Lms {
    int16_t w[TAPS];
    void init(int16_t w0) {
        for (int k = 0; k < TAPS; k++) w[k] = w0;
    }
    Result step(int16_t primary, int16_t target, const int16_t x[TAPS], bool adapt, bool bypass, int mode,
                uint16_t threshold) {
        int64_t acc = 0;
        for (int k = 0; k < TAPS; k++) acc += (int64_t)w[k] * x[k];
        const int16_t pred = bypass ? (int16_t)0 : sat16(acc >> 12);
        const int32_t err = (int32_t)target - pred;
        const uint32_t aerr = (uint32_t)(err < 0 ? -err : err);
        const bool flagged = (mode == 2) && (aerr > threshold);
        Result r;
        r.pred = pred;
        r.err = err;
        r.flag = flagged && !bypass;
        if (bypass) r.data = primary;
        else if (mode == 1) r.data = pred;
        else if (mode == 2) r.data = flagged ? pred : primary;
        else r.data = sat16((int64_t)primary - pred);
        if (adapt && !bypass && !flagged)
            for (int k = 0; k < TAPS; k++) w[k] = sat16((int64_t)w[k] + (((int64_t)err * x[k]) >> (12 + MU_SHIFT)));
        return r;
    }
};

// A: the notch, K = 1 (cos, sin), mu = 2^-3
struct CoreA {
    Lms<2, 3> lms;
    void init() { lms.init(0); }
    Result step(int16_t d, const int16_t refs[2], bool adapt) { return lms.step(d, d, refs, adapt, false, 0, 0); }
};

// B: hardware/rtl/scenario_b_bias.v, the sign-error bias estimator, step 2^(12 - 6) = 64
struct CoreB {
    int16_t bias;
    void init() { bias = 0; }
    Result step(int16_t d, int16_t prev, int16_t slow, bool estimate, bool row_start) {
        const int64_t b = row_start ? 0 : bias;
        const int64_t e = (int64_t)d - prev - b;
        Result r;
        r.err = 0;
        if (estimate) {
            bias = sat16(b + (e > 0 ? 64 : (e < 0 ? -64 : 0)));
            r.pred = bias;
            r.data = d;
            r.flag = false;
        } else {
            bias = sat16(b);
            r.pred = bias;
            r.data = sat16((int64_t)d - b + slow);
            r.flag = true;
        }
        return r;
    }
};

// C: hardware/rtl/scenario_c_periodic.v, 4 taps behind a delay of 2 on the high band, row-local warm-up
struct CoreC {
    Lms<4, 3> lms;
    int16_t hist[5];
    int fill;
    void init() {
        lms.init(0);
        for (int i = 0; i < 5; i++) hist[i] = 0;
        fill = 0;
    }
    Result step(int16_t d, int16_t highband, bool adapt, bool row_start) {
        const bool bypass = row_start || fill < 5;
        int16_t x[4];
        for (int t = 0; t < 4; t++) x[t] = hist[1 + t];
        const Result r = lms.step(d, highband, x, adapt, bypass, 0, 0);
        if (row_start) {
            for (int i = 1; i < 5; i++) hist[i] = 0;
            fill = 1;
        } else {
            for (int i = 4; i > 0; i--) hist[i] = hist[i - 1];
            if (fill < 5) fill++;
        }
        hist[0] = highband;
        return r;
    }
};

// the taps of a (2R+1) x (2R+1) window outside the (2H+1) x (2H+1) hole, raster order (hardware/rtl/window_taps.v)
template <int R, int H, int TAPS>
static void window_taps(const int16_t win[(2 * R + 1) * (2 * R + 1)], int16_t x[TAPS]) {
    int t = 0;
    for (int j = 0; j < (2 * R + 1) * (2 * R + 1); j++) {
        const int a = j / (2 * R + 1) - R, b = j % (2 * R + 1) - R;
        if (a < -H || a > H || b < -H || b > H) x[t++] = win[j];
    }
}

// D: the self-tuning 5 x 5 predictor, 24 taps, start weight 170, mu = 2^-5, gated (mode 2) or not (mode 1)
struct CoreD {
    Lms<24, 5> lms;
    void init() { lms.init(170); }
    Result step(int16_t d, const int16_t win[25], bool adapt, bool gate, uint16_t threshold) {
        int16_t x[24];
        window_taps<2, 0, 24>(win, x);
        return lms.step(d, d, x, adapt, false, gate ? 2 : 1, threshold);
    }
};

// E: the 9 x 9 line enhancer with a 5 x 5 hole, 56 taps, mu = 2^-5, prediction out (mode 1)
struct CoreE {
    Lms<56, 5> lms;
    void init() { lms.init(0); }
    Result step(int16_t d, const int16_t win[81], bool adapt) {
        int16_t x[56];
        window_taps<4, 2, 56>(win, x);
        return lms.step(d, d, x, adapt, false, 1, 0);
    }
};

// F: the reference-sensor canceller, one tap, mu = 2^-3
struct CoreF {
    Lms<1, 3> lms;
    void init() { lms.init(0); }
    Result step(int16_t d, const int16_t ref[1], bool adapt) { return lms.step(d, d, ref, adapt, false, 0, 0); }
};

}  // namespace afcore
