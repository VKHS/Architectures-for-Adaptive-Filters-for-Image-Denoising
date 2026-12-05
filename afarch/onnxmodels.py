"""Bit-exact ONNX models of the six scenarios: the datapaths of the RTL and HLS tops as dataflow graphs.

Every model takes the 16-bit Q12 codes a top receives and returns the words the top writes, plus probes of its
internal signals. afarch.scenarios is the reference: the Verilog and HLS C++ tops equal it word for word, and so do
these graphs (experiments/onnx_export.py checks every example configuration, sim/test_onnx.py a quick subset). All
arithmetic is int64 with the fixed-point rules of afarch.fxp written as ONNX operators:

    a >>> k            Asr: (a - Mod(a, 2^k)) / 2^k, the floor division a two's complement right shift performs
    sat_n(v)           Clip(v, -2^(n-1), 2^(n-1) - 1)
    ROM                Gather from a constant table (cosine table of A, log and exp tables, Gaussian taps of C)
    register           a state variable of a Scan or a Loop
    FIFO of depth D    a (D, L) state: Gather its oldest row, Concat the new row behind the others
    multiplexer        Where
    adder tree         ReduceSum

The hardware blocks are ONNX functions in the domain afarch.hw (WeightView, Fir, ErrorSat, Gate, PlaneWaveRefs,
HighBandRow, WindowTaps, ...), so a graph viewer shows the module hierarchy of the RTL. The sample recursion of the
LMS loop is a Scan over the pixels of a row, inside a Loop over the rows, inside a Loop over the passes:

    exact LMS    (lms_serial, lms_folded)       Scan state: the accumulators A
    delayed LMS  (lms_df, lms_systolic)         Scan state: A and the FIFO of the D pending update products
    block LMS    (lms_rowblock, lms_da)         no Scan: the weights are frozen inside a row, so the row is one
                                                vector operation and its summed update is applied at its end

The bias canceller of B restarts on every row, so its model runs all rows at once and scans the columns.

    MODELS                 name -> (builder, keyword arguments, scenario, description)
    build(name)            the Model object (afarch.onnxio) of one model
    build_all(folder)      writes the twelve .onnx files
    feeds(name, ...)       the input dictionary of a model for a configuration of afarch.scenarios
    Runner(folder)         onnxruntime sessions, one per model
"""
from pathlib import Path

import numpy as np

from .engines import Gate
from .fxp import Arith
from .onnxio import Model, HW_DOMAIN as HW
from .scenarios import log_luts
from . import frontends as fe

AR = Arith()
WD, FD, WW, FW = AR.WD, AR.FD, AR.WW, AR.FW
RND = AR.RND
BIG = 1 << 62

AUTHOR = "Abdolvahab Khalili Sadaghiani"
ORCID = "https://orcid.org/0000-0003-4870-2768"
AFFILIATION = "Department of Electrical Engineering, Linköping University, Linköping, Sweden"
REPOSITORY = "https://github.com/VKHS/Architectures-for-Adaptive-Filters-for-Image-Denoising"
VERSION = "1.1.0"
FIXED_POINT = ("data x, d, y, e: Q12 in 16 bits (signed, range [-8, 8)); weight view w = sat24(A >>> V): Q20 in "
               "24 bits; accumulators A: exact sums of the update products e x (24 fraction bits), at most 48 bits; "
               "V = 2 FD - FW + S = 4 + S, so the step mu = 2^-S is a bit slice; y = sat16((2^19 + sum_k w_k x_k) "
               ">>> 20) (round half up); e = sat16(d - y)")


def _meta(scenario, cls, tops, model, engines, verified, **extra):
    m = dict(author=AUTHOR, orcid=ORCID, affiliation=AFFILIATION, license="MIT", repository=REPOSITORY,
             version=VERSION, scenario=scenario, algorithmic_class=cls, hardware_tops=tops, python_model=model,
             engines=engines, fixed_point=FIXED_POINT, verification=verified,
             documentation=f"{REPOSITORY}/blob/main/docs/08-onnx-and-hdf5.md")
    m.update(extra)
    return m


# ===================================================================================================== context
class _Ctx:
    """One model under construction: its constants live in the main graph and are read from every body."""

    def __init__(self, name, doc, meta):
        self.m = Model(name, doc=doc, metadata=meta, producer="afarch.onnxio", producer_version=VERSION)
        self.g = self.m.graph
        self.made = set()

    def c(self, value, name, doc="", dtype=None):
        return self.g.const(value, name, doc, dtype)

    def i64(self, v, name, doc=""):
        return self.g.const(np.int64(v), name, doc)

    def vec(self, v, name, doc=""):
        return self.g.const(np.asarray(v, np.int64), name, doc)

    def hw(self, name):
        if name not in self.made:
            self.made.add(name)
            _FUNCTIONS[name](self)
        return name

    def call(self, g, block, *inputs, out=None, n_out=1, doc=""):
        return g.op(self.hw(block), *inputs, domain=HW, out=out or block.lower(), n_out=n_out, doc=doc)


def _shape_at(g, ctx, value, k, out):
    return g.op("Gather", g.op("Shape", value, out=out + "_shape"), ctx.i64(k, f"I{k}"), axis=0, out=out)


def _zeros(g, ctx, dims, out, dtype=np.int64):
    """ConstantOfShape of a list of int64 scalars."""
    shp = g.op("Concat", *[g.op("Unsqueeze", d, ctx.vec([0], "AX0"), out=f"{out}_d{k}") for k, d in enumerate(dims)],
               axis=0, out=out + "_shape")
    return g.op("ConstantOfShape", shp, value=np.zeros(1, dtype), out=out)


RANK = {"A": [None], "Q": [None, None], "s": [], "src": [None, None], "Bacc": [None]}


def _shp(t, default):
    """Shape of a (name, value, elem[, shape]) or (name, elem[, shape]) tuple: Scan and Loop bodies must declare
    the rank of every output for onnxruntime."""
    n = t[0]
    if len(t) == 4 or (len(t) == 3 and not isinstance(t[1], str)):
        return t[-1] if isinstance(t[-1], list) else RANK.get(n, default)
    return RANK.get(n, default)


def _loop(ctx, g, M, carried, build, name, doc, scans, scan_shape=None):
    """Loop of M iterations. carried: [(base name, initial value, elem[, shape])]; build(body, i, values) returns
    (new values, scan values); scans: [(base name, elem[, shape of one iteration])]. Returns (final carried
    values, stacked scans)."""
    b = g.subgraph(name, doc)
    it = b.input(name + "_iter", "int64", [])
    cin = b.input(name + "_cond", "bool", [])
    vin = [b.input(f"{t[0]}_in", t[2], _shp(t, [None])) for t in carried]
    vout, sout = build(b, it, vin)
    b.output(b.op("Identity", cin, out=name + "_cond_out"), "bool", [])
    for t, v in zip(carried, vout):
        b.output(b.op("Identity", v, out=f"{t[0]}_out"), t[2], _shp(t, [None]))
    for t, v in zip(scans, sout):
        shape = t[2] if len(t) == 3 else (scan_shape if scan_shape is not None else [None])
        b.output(b.op("Identity", v, out=f"{t[0]}_row"), t[1], shape)
    outs = g.op("Loop", M, "", *[t[1] for t in carried], body=b, n_out=len(carried) + len(scans),
                out=[f"{t[0]}_{name}" for t in carried] + [f"{t[0]}_{name}_all" for t in scans],
                name=name, doc=doc)
    outs = outs if isinstance(outs, list) else [outs]
    return outs[:len(carried)], outs[len(carried):]


def _scan(ctx, g, states, xs, build, name, doc, ys):
    """Scan over the first axis of xs. states: [(base, initial, elem[, shape])]; xs: [(base, sequence, elem[, shape
    of one slice])]; build(body, states, slices) returns (new states, per-step outputs); ys: [(base, elem[, shape])],
    scalars by default."""
    b = g.subgraph(name, doc)
    sin = [b.input(f"{t[0]}_s", t[2], _shp(t, [None])) for t in states]
    xin = [b.input(f"{t[0]}_t", t[2], t[3] if len(t) == 4 else ([None] if t[0] == "x" else [])) for t in xs]
    sout, yout = build(b, sin, xin)
    for t, v in zip(states, sout):
        b.output(b.op("Identity", v, out=f"{t[0]}_next"), t[2], _shp(t, [None]))
    for t, v in zip(ys, yout):
        b.output(b.op("Identity", v, out=f"{t[0]}_t_out"), t[1], t[2] if len(t) == 3 else [])
    outs = g.op("Scan", *[t[1] for t in states], *[t[1] for t in xs], body=b, num_scan_inputs=len(xs),
                n_out=len(states) + len(ys), out=[f"{t[0]}_{name}" for t in states] + [f"{t[0]}_seq" for t in ys],
                name=name, doc=doc)
    outs = outs if isinstance(outs, list) else [outs]
    return outs[:len(states)], outs[len(states):]


# =================================================================================================== functions
def _fn_asr(ctx):
    f = ctx.m.function("Asr", ["x", "k"], doc="Arithmetic shift right x >>> k = floor(x / 2^k), what a two's "
                       "complement right shift does (the hardware drops the k low bits). 2^k = BitShift(1, k); "
                       "x - Mod(x, 2^k) is a multiple of 2^k, so the Div is exact.")
    x, k = f.args
    p = f.op("Cast", f.op("BitShift", f.const(np.uint64(1), "one"), f.op("Cast", k, to=13, out="k_u"),
                          direction="LEFT", out="pow_u"), to=7, out="pow2k")
    f.output(f.op("Div", f.op("Sub", x, f.op("Mod", x, p, fmod=0, out="low_bits"), out="x_floor"), p, out="y"))


def _fn_shl(ctx):
    f = ctx.m.function("Shl", ["x", "k"], doc="Shift left x << k = x 2^k (exact; wiring in hardware).")
    x, k = f.args
    p = f.op("Cast", f.op("BitShift", f.const(np.uint64(1), "one"), f.op("Cast", k, to=13, out="k_u"),
                          direction="LEFT", out="pow_u"), to=7, out="pow2k")
    f.output(f.op("Mul", x, p, out="y"))


def _fn_sat(bits):
    def make(ctx):
        f = ctx.m.function(f"Sat{bits}", ["x"], doc=f"Signed saturation to {bits} bits: "
                           f"clip(x, -2^{bits - 1}, 2^{bits - 1} - 1) (the saturation logic after an adder).")
        f.output(f.op("Clip", f.args[0], f.const(np.int64(-(1 << (bits - 1))), "lo"),
                      f.const(np.int64((1 << (bits - 1)) - 1), "hi"), out="y"))
    return make


def _fn_weight_view(ctx):
    ctx.hw("Asr"), ctx.hw("Sat24")
    f = ctx.m.function("WeightView", ["A", "V"], doc="Weight view w = sat24(A >>> V): the accumulator A holds the "
                       "exact sum of the update products (24 fraction bits, scaled by mu = 2^-S); the slice V = 2 FD - "
                       "FW + S makes it a Q20 weight. The step size costs no hardware and no update stalls.")
    A, V = f.args
    f.output(f.op("Sat24", f.op("Asr", A, V, domain=HW, out="A_sh"), domain=HW, out="w"))


def _fn_fir(ctx):
    ctx.hw("Asr"), ctx.hw("Sat16")
    f = ctx.m.function("Fir", ["w", "x"], doc="Filter output y = sat16((2^19 + sum_k w_k x_k) >>> 20): the L "
                       "multipliers, the adder tree (or DSP cascade) whose accumulator is preloaded with the rounding "
                       "constant, then the round-half-up slice and saturation. Sums over the last axis, so x may be "
                       "one tap vector (L) or a whole row of them (W, L).")
    w, x = f.args
    acc = f.op("ReduceSum", f.op("Mul", w, x, out="products"), f.const(np.array([-1], np.int64), "last"),
               keepdims=0, out="acc")
    acc = f.op("Add", acc, f.const(np.int64(RND), "RND"), out="acc_rnd")
    f.output(f.op("Sat16", f.op("Asr", acc, f.const(np.int64(FW), "FW"), domain=HW, out="acc_sh"), domain=HW,
                  out="y"))


def _fn_error(ctx):
    ctx.hw("Sat16")
    f = ctx.m.function("ErrorSat", ["d", "y"], doc="Error unit e = sat16(d - y) (also p - y for the outputs that "
                       "subtract a prediction from a pass-through sample).")
    d, y = f.args
    f.output(f.op("Sat16", f.op("Sub", d, y, out="diff"), domain=HW, out="e"))


def _fn_gate(ctx):
    ctx.hw("Asr")
    g = Gate(AR)
    f = ctx.m.function("Gate", ["e", "s"], doc=(
        "Robust error gate of the gated self-tuning filter (rtl/common/lms_err_unit.v). A sample is flagged when "
        f"|e| > max((s >>> {g.frac}) << {g.ks}, {g.tmin}); s, a running scale of the clean errors with {g.frac} "
        f"extra fraction bits, follows s <- s + ((|e| + |e| >>> 1) << {g.frac} - s) >>> {g.rate} on the samples that "
        "are not flagged (1.5 |e| ~ 1.4826 |e|, the MAD-to-sigma factor; rate 2^-7 ~ 0.01)."))
    e, s = f.args
    thr = f.op("Max", f.op("Mul", f.op("Asr", s, f.const(np.int64(g.frac), "FRAC"), domain=HW, out="s_int"),
                           f.const(np.int64(1 << g.ks), "KS_GAIN"), out="s_k"),
               f.const(np.int64(g.tmin), "TMIN"), out="threshold")
    ae = f.op("Abs", e, out="abs_e")
    flag = f.op("Greater", ae, thr, out="flag")
    target = f.op("Mul", f.op("Add", ae, f.op("Asr", ae, f.const(np.int64(1), "ONE"), domain=HW, out="half_e"),
                              out="e_x1p5"), f.const(np.int64(1 << g.frac), "FRAC_GAIN"), out="target")
    s_upd = f.op("Add", s, f.op("Asr", f.op("Sub", target, s, out="ds"), f.const(np.int64(g.rate), "RATE"),
                                domain=HW, out="ds_rate"), out="s_upd")
    f.output(flag)
    f.output(f.op("Where", flag, s, s_upd, out="s_next"))
    f.output(thr)


def _fn_reflect(ctx):
    f = ctx.m.function("Reflect", ["i", "n"], doc="Whole-sample reflection of an index into [0, n - 1] "
                       "(x[-1] = x[1], x[n] = x[n - 2]): the V and Lambda read patterns of the row-buffer address "
                       "generators at the borders (afarch.frontends.refl).")
    i, n = f.args
    a = f.op("Abs", i, out="mirror_low")
    nm1 = f.op("Sub", n, f.const(np.int64(1), "one"), out="n_minus_1")
    f.output(f.op("Where", f.op("Greater", a, nm1, out="past_end"),
                  f.op("Sub", f.op("Add", nm1, nm1, out="two_nm1"), a, out="mirror_high"), a, out="r"))


def _fn_plane_wave(ctx):
    NA, PB = 10, 32
    f = ctx.m.function("PlaneWaveRefs", ["H", "W", "U", "V"], doc=(
        "Reference generator of A (rtl/scenarios/scen_a_top.v): harmonic k has the phase th = i U_k + j V_k "
        f"(mod 2^{PB}) at pixel (i, j), produced in raster order by two phase accumulators per harmonic (no "
        f"multiplier); the phase is rounded to {NA} bits and read from a {1 << NA}-entry cosine ROM, and sin th = "
        f"cos(th - pi/2) is the same table {1 << (NA - 2)} entries back. Output (H, W, 2K) = [cos th_1, sin th_1, "
        "cos th_2, ...]."))
    H, W, U, V = f.args
    tab = f.const(fe.cos_table(NA), "cos_rom", doc=f"{1 << NA} x Q12 cosine table (one RAMB18)")
    i = f.op("Unsqueeze", f.op("Range", f.const(np.int64(0), "zero"), H, f.const(np.int64(1), "one"), out="rows"),
             f.const(np.array([1, 2], np.int64), "ax12"), out="i")
    j = f.op("Unsqueeze", f.op("Range", f.const(np.int64(0), "zero"), W, f.const(np.int64(1), "one"), out="cols"),
             f.const(np.array([0, 2], np.int64), "ax02"), out="j")
    u = f.op("Unsqueeze", U, f.const(np.array([0, 1], np.int64), "ax01"), out="u")
    v = f.op("Unsqueeze", V, f.const(np.array([0, 1], np.int64), "ax01"), out="v")
    mod = f.const(np.int64(1 << PB), "TWO_PB")
    th = f.op("Mod", f.op("Add", f.op("Mul", i, u, out="iu"), f.op("Mul", j, v, out="jv"), out="phase_sum"), mod,
              fmod=0, out="theta")
    a = f.op("Div", f.op("Mod", f.op("Add", th, f.const(np.int64(1 << (PB - NA - 1)), "HALF"), out="th_rnd"), mod,
                         fmod=0, out="th_wrap"), f.const(np.int64(1 << (PB - NA)), "ADDR_LSB"), out="rom_addr")
    cos = f.op("Gather", tab, a, axis=0, out="cos_th")
    sin = f.op("Gather", tab, f.op("Mod", f.op("Sub", a, f.const(np.int64(1 << (NA - 2)), "QUARTER"),
                                               out="addr_q"), f.const(np.int64(1 << NA), "ROM_SIZE"), fmod=0,
                                   out="sin_addr"), axis=0, out="sin_th")
    pair = f.op("Concat", f.op("Unsqueeze", cos, f.const(np.array([-1], np.int64), "axm1"), out="cos_e"),
                f.op("Unsqueeze", sin, f.const(np.array([-1], np.int64), "axm1"), out="sin_e"), axis=-1, out="pairs")
    shp = f.op("Concat", f.op("Unsqueeze", H, f.const(np.array([0], np.int64), "ax0"), out="H1"),
               f.op("Unsqueeze", W, f.const(np.array([0], np.int64), "ax0"), out="W1"),
               f.const(np.array([-1], np.int64), "m1"), axis=0, out="tap_shape")
    f.output(f.op("Reshape", pair, shp, out="refs"))


def _fn_highband(ctx):
    ctx.hw("Asr"), ctx.hw("Sat16")
    kern = fe.gauss_kernel(4.0, 16, 16)
    f = ctx.m.function("HighBandRow", ["z", "pad_idx", "win_idx"], doc=(
        "High band of one row h = sat16(z - lowpass(z)) (C's front end): a symmetric 33-tap Gaussian (sigma 4, Q16 "
        "coefficients that sum to 2^16 exactly; the RTL folds the symmetric pairs with a pre-adder) over the "
        "reflect-padded row, rounded half up: lp = (sum_m g_m z[refl(j + m)] + 2^15) >>> 16."))
    z, pad_idx, win_idx = f.args
    padded = f.op("Gather", z, pad_idx, axis=0, out="padded")
    win = f.op("Gather", padded, win_idx, axis=0, out="windows")
    acc = f.op("ReduceSum", f.op("Mul", win, f.const(kern, "gauss_q16"), out="prod"),
               f.const(np.array([-1], np.int64), "last"), keepdims=0, out="acc")
    lp = f.op("Asr", f.op("Add", acc, f.const(np.int64(1 << 15), "RND16"), out="acc_rnd"),
              f.const(np.int64(16), "GF"), domain=HW, out="lowpass")
    f.output(f.op("Sat16", f.op("Sub", z, lp, out="hb"), domain=HW, out="h"))


def _fn_offsets(ctx):
    f = ctx.m.function("BlindSpotOffsets", ["R", "HOLE"], doc=(
        "Tap offsets (a, b) of the blind-spot window, row-major over [-R, R]^2 without the central (2 HOLE + 1)^2 "
        "block (afarch.frontends.tap_offsets): L = (2R + 1)^2 - (2 HOLE + 1)^2 taps."))
    R, HOLE = f.args
    k = f.op("Add", f.op("Add", R, R, out="two_r"), f.const(np.int64(1), "one"), out="k")
    t = f.op("Range", f.op("Neg", R, out="minus_r"), f.op("Add", R, f.const(np.int64(1), "one"), out="r_plus_1"),
             f.const(np.int64(1), "one"), out="offs")
    kk = f.op("Concat", f.op("Unsqueeze", k, f.const(np.array([0], np.int64), "ax0"), out="k1"),
              f.op("Unsqueeze", k, f.const(np.array([0], np.int64), "ax0"), out="k2"), axis=0, out="kk")
    a2 = f.op("Expand", f.op("Unsqueeze", t, f.const(np.array([1], np.int64), "ax1"), out="tcol"), kk, out="a_grid")
    b2 = f.op("Expand", f.op("Unsqueeze", t, f.const(np.array([0], np.int64), "ax0"), out="trow"), kk, out="b_grid")
    a1 = f.op("Reshape", a2, f.const(np.array([-1], np.int64), "flat"), out="a_flat")
    b1 = f.op("Reshape", b2, f.const(np.array([-1], np.int64), "flat"), out="b_flat")
    keep = f.op("Greater", f.op("Max", f.op("Abs", a1, out="abs_a"), f.op("Abs", b1, out="abs_b"), out="cheb"),
                HOLE, out="outside_hole")
    f.output(f.op("Compress", a1, keep, axis=0, out="a"))
    f.output(f.op("Compress", b1, keep, axis=0, out="b"))


def _fn_window(ctx):
    ctx.hw("Reflect")
    f = ctx.m.function("WindowTaps", ["src", "r", "a", "colT"], doc=(
        "Tap matrix of one row of the blind-spot window (rtl/scenarios/window_gen.v): X[j, t] = src[refl(r + a_t), "
        "refl(j + b_t)]. The 2R + 1 row buffers deliver the rows r + a_t (Gather), the column read pattern colT[t, j] "
        "= refl(j + b_t) is fixed for the frame (GatherElements). Output (W, L)."))
    src, r, a, colT = f.args
    H = f.op("Gather", f.op("Shape", src, out="src_shape"), f.const(np.int64(0), "zero"), axis=0, out="H")
    rows = f.op("Gather", src, f.op("Reflect", f.op("Add", a, r, out="row_idx"), H, domain=HW, out="row_refl"),
                axis=0, out="tap_rows")
    f.output(f.op("Transpose", f.op("GatherElements", rows, colT, axis=1, out="taps_t"), perm=[1, 0], out="X"))


def _fn_obmean(ctx):
    ctx.hw("Asr")
    f = ctx.m.function("ObMean", ["ob", "log2n"], doc="Row reference of F: the sum of the n = 2^log2n optical-black "
                       "pixels of each row, >>> log2n (an accumulator and a wire shift).")
    ob, k = f.args
    f.output(f.op("Asr", f.op("ReduceSum", ob, f.const(np.array([1], np.int64), "ax1"), keepdims=0, out="ob_sum"), k,
                  domain=HW, out="x_ob"))


def _fn_log(ctx):
    lg, _, _, _ = log_luts(0.02)
    f = ctx.m.function("LogRom", ["c"], doc="Log ROM of A's multiplicative wrapper: ln(c / 2^12 + 0.02) in Q12, "
                       "addressed by the input code clipped to [0, 8191] (8192 entries, two RAMB36).")
    c = f.args[0]
    f.output(f.op("Gather", f.const(lg, "log_rom"), f.op("Clip", c, f.const(np.int64(0), "lo"),
                                                         f.const(np.int64(len(lg) - 1), "hi"), out="addr"),
                  axis=0, out="v"))


def _fn_exp(ctx):
    ctx.hw("Asr")
    _, ex, VMIN, VSTEP = log_luts(0.02)
    f = ctx.m.function("ExpRom", ["v"], doc=f"Exp ROM of A's multiplicative wrapper: exp(v) - 0.02 in Q12, "
                       f"addressed by (v - ({VMIN})) >>> {VSTEP} clipped to [0, 8191].")
    v = f.args[0]
    addr = f.op("Clip", f.op("Asr", f.op("Sub", v, f.const(np.int64(VMIN), "VMIN"), out="v_rel"),
                             f.const(np.int64(VSTEP), "VSTEP"), domain=HW, out="v_idx"),
                f.const(np.int64(0), "lo"), f.const(np.int64(len(ex) - 1), "hi"), out="addr")
    f.output(f.op("Gather", f.const(ex, "exp_rom"), addr, axis=0, out="c"))


_FUNCTIONS = {"Asr": _fn_asr, "Shl": _fn_shl, "Sat16": _fn_sat(16), "Sat24": _fn_sat(24),
              "WeightView": _fn_weight_view, "Fir": _fn_fir, "ErrorSat": _fn_error, "Gate": _fn_gate,
              "Reflect": _fn_reflect, "PlaneWaveRefs": _fn_plane_wave, "HighBandRow": _fn_highband,
              "BlindSpotOffsets": _fn_offsets, "WindowTaps": _fn_window, "ObMean": _fn_obmean, "LogRom": _fn_log,
              "ExpRom": _fn_exp}


# ================================================================================================= engine step
def _step(ctx, b, Vsh, A, x, d, *, out="e", p=None, Q=None, valid=None, s=None, gated=None, adapt=None):
    """One sample of an exact or delayed LMS engine inside a Scan body.

    Returns dict with the new accumulators A (and FIFO Q, gate scale s) and the per-sample outputs o, y, e, flag."""
    w = ctx.call(b, "WeightView", A, Vsh, out="w", doc="weight view w = sat24(A >>> V)")
    y = ctx.call(b, "Fir", w, x, out="y", doc="filter output y = sat16((2^19 + sum w x) >>> 20)")
    e = ctx.call(b, "ErrorSat", d, y, out="e", doc="error e = sat16(d - y)")
    r = dict(y=y, e=e)
    en = adapt
    if s is not None:
        flag, s_gate, thr = ctx.call(b, "Gate", e, s, out=["flag_raw", "s_gate", "gate_thr"], n_out=3,
                                     doc="robust gate: flag the impulses, track the scale of the clean errors")
        r["thr"] = thr
        if gated is not None:
            flag = b.op("And", gated, flag, out="flag", doc="the gate acts only in the gated mode (D)")
        ok = b.op("Not", flag, out="clean", doc="adapt on the samples that are not flagged")
        en = ok if en is None else b.op("And", en, ok, out="adapt")
        r["flag"] = flag
        r["s"] = s_gate if valid is None else b.op("Where", valid, s_gate, s, out="s_valid")
    if valid is not None:
        en = valid if en is None else b.op("And", en, valid, out="adapt_valid")
    if out == "e":
        r["o"] = e
    elif out == "y":
        r["o"] = y
    elif out == "p-y":
        r["o"] = ctx.call(b, "ErrorSat", p, y, out="p_minus_y", doc="output p - y: pixel minus the prediction")
    elif out == "gated":
        sel = b.op("Where", r["flag"], y, p, out="gated_out", doc="flagged: the prediction replaces the pixel")
        r["o"] = sel if gated is None else b.op("Where", gated, sel, y, out="out_sel")
    g = b.op("Mul", e, x, out="g", doc="update product g = e x (24 fraction bits): the multiplier ahead of the "
             "accumulator")
    if en is not None:
        g = b.op("Where", en, g, ctx.i64(0, "ZERO"), out="g_en", doc="update enable")
    if Q is None:
        r["A"] = b.op("Add", A, g, out="A_upd", doc="accumulator update A <- A + g (the DSP P register)")
    else:
        oldest = b.op("Gather", Q, ctx.i64(0, "I0"), axis=0, out="g_oldest",
                      doc="the update product of step n - D leaves the FIFO now")
        r["A"] = b.op("Add", A, oldest, out="A_upd", doc="delayed update A <- A + g(n - D)")
        rest = b.op("Slice", Q, ctx.vec([1], "ONE1"), ctx.vec([BIG], "END1"), ctx.vec([0], "AX0"), out="fifo_rest")
        r["Q"] = b.op("Concat", rest, b.op("Unsqueeze", g, ctx.vec([0], "AX0"), out="g_row"), axis=0,
                      out="fifo_next", doc="FIFO of the D pending update products (the pipeline registers)")
    return r


def _block_row(ctx, b, Vsh, A, X, d, *, out="y", p=None):
    """A row of a block-LMS engine: frozen weights, vector filter, summed update applied at the row's end."""
    w = ctx.call(b, "WeightView", A, Vsh, out="w_row", doc="weights of the row (frozen inside the block)")
    y = ctx.call(b, "Fir", w, X, out="y_row_v", doc="every pixel of the row with the same weights")
    e = ctx.call(b, "ErrorSat", d, y, out="e_row_v")
    o = {"e": e, "y": y}.get(out) or ctx.call(b, "ErrorSat", p, y, out="p_minus_y_row")
    G = b.op("ReduceSum", b.op("Mul", b.op("Unsqueeze", e, ctx.vec([1], "AX1"), out="e_col"), X, out="eX"),
             ctx.vec([0], "AX0"), keepdims=0, out="G", doc="block gradient G = sum_j e_j x_j (the row accumulators)")
    return dict(o=o, y=y, e=e, A=b.op("Add", A, G, out="A_block", doc="commit A <- A + G at the end of the row"))


def _view_shift(ctx, S):
    return ctx.g.op("Add", S, ctx.i64(2 * FD - FW, "VIEW_BASE"), out="V_shift",
                    doc="V = 2 FD - FW + S: the bit slice that makes mu = 2^-S")


def _fifo0(ctx, g, D, L):
    return _zeros(g, ctx, [D, L], "fifo0")


def _finish(ctx, g, A, Q):
    """Engine.finish(): apply every pending update product (the end of a long drain) and empty the FIFO."""
    A2 = g.op("Add", A, g.op("ReduceSum", Q, ctx.vec([0], "AX0"), keepdims=0, out="fifo_sum"), out="A_flushed",
              doc="end of pass: the pending updates are applied")
    return A2, g.op("Mul", Q, ctx.i64(0, "ZERO"), out="fifo_empty")


def _cast(g, v, to, out):
    return g.op("Cast", v, to={"int16": 5, "int32": 6, "int64": 7, "bool": 9}[to], out=out)


# ======================================================================================================== A
def build_a(cls):
    dl = cls == "dlms"
    name = "A_notch_delayed" if dl else "A_notch_exact"
    eng = "lms_df (ENGINE=2, D = tree + 3) and lms_systolic (ENGINE=3, D = L + 3)" if dl else \
        "lms_serial (ENGINE=0) and lms_folded (ENGINE=1, any number of lanes P)"
    doc = (
        f"Scenario A, adaptive notch on synthetic plane-wave references ({'delayed' if dl else 'exact'} LMS). "
        "Harmonic k of the interference is the plane wave cos(2 pi (u_k i + v_k j) + phi_k); its references cos and "
        "sin come from a raster phase accumulator and a cosine ROM, the engine predicts the interference from them "
        "and its error is the cleaned pixel. With two references per harmonic the loop is Glover's notch: H(z) = "
        "(z^2 - 2 z cos w0 + 1) / (z^2 - (2 - mu C^2) z cos w0 + 1 - mu C^2), bandwidth about mu C^2 / (2 pi) "
        "cycles per sample. Optional log/exp ROMs make multiplicative bands additive. Graph: PlaneWaveRefs -> Loop "
        "(passes) -> Loop (rows) -> Scan (pixels: WeightView, Fir, ErrorSat, update" +
        (", FIFO of depth D" if dl else "") + ") -> output + off -> ExpRom.")
    ctx = _Ctx(name, doc, _meta("A: adaptive notch, plane-wave references", "delayed LMS" if dl else "exact LMS",
                                "rtl/scenarios/scen_a_top.v; hls/src/scen_a.cpp", "afarch.scenarios.scenario_a", eng,
                                "word-for-word equal to afarch.scenarios.scenario_a, hence to the RTL and HLS tops; "
                                "results/onnx_models.csv lists the checked examples"))
    g = ctx.g
    pix = g.input("pixels", "int16", ["H", "W"], doc="Q12 codes of the frame in raster order")
    U = g.input("U", "int64", ["K"], doc="row phase increment of each harmonic, round(u_k 2^32) mod 2^32")
    V = g.input("V", "int64", ["K"], doc="pixel phase increment of each harmonic, round(v_k 2^32) mod 2^32")
    off = g.input("off", "int64", [], doc="offset removed before the notch and added back after it (in the log "
                  "domain, a log code); the examples use the frame mean")
    S = g.input("S", "int64", [], doc="step exponent, mu = 2^-S")
    passes = g.input("passes", "int64", [], doc="passes over the frame; the weights carry over between passes")
    logd = g.input("log_domain", "bool", [], doc="true: log ROM before the notch and exp ROM after it")
    D = g.input("D", "int64", [], doc="adaptation delay in samples (5 for lms_df and 7 for lms_systolic with two "
                "harmonics)") if dl else None
    p64 = _cast(g, pix, "int64", "pix64")
    xin = g.op("Where", logd, ctx.call(g, "LogRom", p64, out="log_codes", doc="log ROM"), p64, out="notch_in")
    H = _shape_at(g, ctx, p64, 0, "H")
    W = _shape_at(g, ctx, p64, 1, "W")
    Vsh = _view_shift(ctx, S)
    X = ctx.call(g, "PlaneWaveRefs", H, W, U, V, out="refs", doc="references (H, W, 2K) from the phase "
                 "accumulators and the cosine ROM")
    z = g.op("Sub", xin, off, out="z", doc="centred pixel d = pixel - off")
    L = g.op("Mul", _shape_at(g, ctx, U, 0, "K"), ctx.i64(2, "TWO"), out="L")
    A0 = _zeros(g, ctx, [L], "A0")
    carried = [("A", A0, "int64")] + ([("Q", _fifo0(ctx, g, D, L), "int64")] if dl else [])

    def pass_body(pb, it, vals):
        def row_body(rb, r, rv):
            Xr = rb.op("Gather", X, r, axis=0, out="X_r", doc="the row's reference vectors (W, 2K)")
            zr = rb.op("Gather", z, r, axis=0, out="z_r")

            def pix_body(sb, st, xs):
                q = _step(ctx, sb, Vsh, st[0], xs[0], xs[1], out="e", Q=st[1] if dl else None)
                return [q["A"]] + ([q["Q"]] if dl else []), [q["o"], q["y"]]
            sts, ys = _scan(ctx, rb, [("A", rv[0], "int64")] + ([("Q", rv[1], "int64")] if dl else []),
                            [("x", Xr, "int64"), ("d", zr, "int64")], pix_body, "pixels",
                            "one sample per clock: the LMS loop (exact)" if not dl else
                            "one sample per clock: the LMS loop with the update delayed by D samples", [("e", "int64"),
                                                                                                     ("y", "int64")])
            w = ctx.call(rb, "WeightView", sts[0], Vsh, out="w_end", doc="weights at the end of the row")
            return sts, ys + [w]
        fin, scans = _loop(ctx, pb, H, [("A", vals[0], "int64")] + ([("Q", vals[1], "int64")] if dl else []),
                           row_body, "rows", "raster scan: one row after the other, the weights carry over",
                           [("e", "int64"), ("y", "int64"), ("w", "int64")])
        if dl:
            fin = list(_finish(ctx, pb, fin[0], fin[1]))
        return fin, scans
    fin, scans = _loop(ctx, g, passes, carried, pass_body, "passes", "passes over the frame",
                       [("e", "int64"), ("y", "int64"), ("w", "int64")], scan_shape=[None, None])
    last = g.op("Sub", passes, ctx.i64(1, "ONE"), out="last_pass")
    e_last = g.op("Gather", scans[0], last, axis=0, out="e_last")
    out = ctx.call(g, "Sat16", g.op("Add", e_last, off, out="e_off"), out="notch_out64", doc="output e + off")
    img = g.op("Where", logd, ctx.call(g, "ExpRom", out, out="exp_codes", doc="exp ROM"), out, out="image64")
    g.output(_cast(g, out, "int16", "notch_out"), "int16", ["H", "W"], doc="output words of the top (last pass)")
    g.output(_cast(g, img, "int16", "image"), "int16", ["H", "W"], doc="cleaned frame (after the exp ROM in the "
             "log domain)")
    g.output(_cast(g, g.op("Gather", scans[1], last, axis=0, out="y_last"), "int16", "prediction"), "int16",
             ["H", "W"], doc="probe: predicted interference y (last pass)")
    g.output(_cast(g, scans[2], "int32", "weights_rows"), "int32", ["passes", "H", "L"],
             doc="probe: Q20 weight view at the end of every row, every pass")
    g.output(fin[0], "int64", ["L"], name="accumulators", doc="accumulators after the last pass")
    g.output(_cast(g, X, "int16", "references"), "int16", ["H", "W", "L"],
             doc="probe: the 2K references [cos th_1, sin th_1, ...] of every pixel (Q12)")
    return ctx.m


# ======================================================================================================== B
def build_b():
    doc = ("Scenario B, bias (drift) canceller: one weight on the constant reference x = 1, so the multiplier "
           "disappears and the weight is the bias b itself. Bacc has FD + S fraction bits, b = sat16(Bacc >>> S), "
           "e = sat16(d - b) is the output. mode 0 LMS: Bacc += e (a first-order high-pass (z - 1)/(z - (1 - mu))); "
           "mode 1 sign-error: Bacc += sgn(e) << SK (a running median, slew 2^(SK - S) codes per pixel); mode 2 "
           "gated: Bacc += e only when |e| < TAU (adapts on the background). The first pixel of every row loads b = "
           "d, so the rows are independent: the graph runs all rows at once and scans the columns (the RTL streams "
           "the same arithmetic one row after the other).")
    ctx = _Ctx("B_bias", doc, _meta("B: bias canceller", "one-weight LMS on x = 1",
                                    "rtl/scenarios/scen_b_top.v; hls/src/scen_b.cpp", "afarch.scenarios.bias_run",
                                    "scen_b_top (II = 1, one register in the loop)",
                                    "word-for-word equal to afarch.scenarios.scenario_b, hence to the RTL and HLS "
                                    "tops; results/onnx_models.csv lists the checked examples"))
    g = ctx.g
    pix = g.input("pixels", "int16", ["H", "W"], doc="Q12 codes")
    S = g.input("S", "int64", [], doc="step exponent: b = Bacc >>> S, mu = 2^-S")
    mode = g.input("mode", "int64", [], doc="0 LMS, 1 sign-error, 2 gated")
    SK = g.input("SK", "int64", [], doc="sign-error step shift: b moves 2^(SK - S) codes per pixel")
    TAU = g.input("TAU", "int64", [], doc="gate threshold of mode 2 in Q12 codes (0.08 -> 328)")
    d = _cast(g, pix, "int64", "d")
    dT = g.op("Transpose", d, perm=[1, 0], out="columns", doc="columns as the scan axis (rows in parallel)")
    B0 = ctx.call(g, "Shl", g.op("Gather", d, ctx.i64(0, "I0"), axis=1, out="first_pixel"), S, out="Bacc0",
                  doc="row start: b = d(0)")

    def col_body(sb, st, xs):
        Bacc, dj = st[0], xs[0]
        b = ctx.call(sb, "Sat16", ctx.call(sb, "Asr", Bacc, S, out="bacc_sh"), out="b", doc="bias b = sat16(Bacc >>> S)")
        e = ctx.call(sb, "ErrorSat", dj, b, out="e", doc="output e = sat16(d - b)")
        s_lms = e
        s_sign = ctx.call(sb, "Shl", sb.op("Sign", e, out="sgn_e"), SK, out="step_sign", doc="sign-error step")
        s_gate = sb.op("Where", sb.op("Less", sb.op("Abs", e, out="abs_e"), TAU, out="background"), e,
                       ctx.i64(0, "ZERO"), out="step_gated", doc="gated step")
        step = sb.op("Where", sb.op("Equal", mode, ctx.i64(0, "M0"), out="is_lms"), s_lms,
                     sb.op("Where", sb.op("Equal", mode, ctx.i64(1, "M1"), out="is_sign"), s_sign, s_gate,
                           out="step_sg"), out="step", doc="MODE multiplexer")
        return [sb.op("Add", Bacc, step, out="Bacc_upd", doc="Bacc <- Bacc + step")], [e, b]
    _, ys = _scan(ctx, g, [("Bacc", B0, "int64")], [("dcol", dT, "int64", [None])], col_body, "columns",
                  "one column of every row per step: the bias loop Bacc -> b -> e -> Bacc (one register, II = 1)",
                  [("e", "int64", [None]), ("b", "int64", [None])])
    g.output(_cast(g, g.op("Transpose", ys[0], perm=[1, 0], out="e_hw"), "int16", "out"), "int16", ["H", "W"],
             doc="output e = d - b")
    g.output(_cast(g, g.op("Transpose", ys[1], perm=[1, 0], out="b_hw"), "int16", "bias"), "int16", ["H", "W"],
             doc="bias track b (second output stream of the top)")
    return ctx.m


# ======================================================================================================== C
def build_c(cls):
    names = {"lms": "C_canceller_exact", "dlms": "C_canceller_delayed", "block": "C_canceller_block"}
    engs = {"lms": "lms_serial (ENGINE=0), lms_folded (ENGINE=1)",
            "dlms": "lms_df (ENGINE=2, D = tree + 3 = 10 for L = 128) and lms_systolic (ENGINE=3, D = L + 3 = 131)",
            "block": "lms_rowblock (ENGINE=4) and lms_da (ENGINE=5): row blocks"}
    label = {"lms": "exact LMS", "dlms": "delayed LMS", "block": "block LMS"}[cls]
    doc = (
        f"Scenario C, canceller without a reference ({label}). The interference is narrow-band along the rows, the "
        "image is not: the front end takes the high band h = z - Gaussian(z) of every row, and the engine predicts "
        "h(j) from the delayed history x_k(j) = h(refl(j - delay - k)), k = 0 .. L - 1 (an adaptive line "
        "enhancer). The delay decorrelates the image texture, the periodic interference stays predictable; the "
        "output is the pixel minus the prediction, p - y. Graph: per row HighBandRow -> tapped delay line (Gather) "
        "-> " + ("Scan (pixels, after L - 1 pre-roll steps of the pipeline)" if cls == "dlms" else
                 "Scan (pixels)" if cls == "lms" else "one vector filter per row and the row's summed update") +
        " -> p - y.")
    ctx = _Ctx(names[cls], doc, _meta("C: canceller without a reference (adaptive line enhancer)", label,
                                      "rtl/scenarios/scen_c_top.v; hls/src/scen_c.cpp", "afarch.scenarios.scenario_c",
                                      engs[cls], "word-for-word equal to afarch.scenarios.scenario_c, hence to the "
                                      "RTL and HLS tops; results/onnx_models.csv lists the checked examples"))
    g = ctx.g
    pix = g.input("pixels", "int16", ["H", "W"], doc="Q12 codes")
    S = g.input("S", "int64", [], doc="step exponent, mu = 2^-S")
    L = g.input("L", "int64", [], doc="taps of the delay line (128 in the RTL examples)")
    delay = g.input("delay", "int64", [], doc="decorrelation delay in pixels (8)")
    D = g.input("D", "int64", [], doc="adaptation delay (10 for lms_df, 131 for lms_systolic at L = 128)") \
        if cls == "dlms" else None
    p64 = _cast(g, pix, "int64", "pix64")
    H = _shape_at(g, ctx, p64, 0, "H")
    W = _shape_at(g, ctx, p64, 1, "W")
    Vsh = _view_shift(ctx, S)
    one, zero = ctx.i64(1, "ONE"), ctx.i64(0, "ZERO")
    half = ctx.i64(16, "HALF_TAPS")
    pad_idx = ctx.call(g, "Reflect", g.op("Range", g.op("Neg", half, out="m16"), g.op("Add", W, half, out="w16"), one,
                                          out="pad_pos"), W, out="pad_idx", doc="reflected border of the row")
    win_idx = g.op("Add", g.op("Unsqueeze", g.op("Range", zero, W, one, out="jj"), ctx.vec([1], "AX1"), out="j_col"),
                   g.op("Unsqueeze", g.op("Range", zero, ctx.i64(33, "TAPS33"), one, out="mm"), ctx.vec([0], "AX0"),
                        out="m_row"), out="win_idx")
    kk = g.op("Unsqueeze", g.op("Range", zero, L, one, out="kk"), ctx.vec([0], "AX0"), out="k_row")
    tdl = ctx.call(g, "Reflect", g.op("Sub", g.op("Sub", g.op("Unsqueeze", g.op("Range", zero, W, one, out="jt"),
                                                              ctx.vec([1], "AX1"), out="jt_col"), delay, out="j_d"),
                                      kk, out="j_d_k"), W, out="tdl_idx",
                   doc="tapped delay line: x_k(j) = h(refl(j - delay - k)) (the reflected history)")
    A0 = _zeros(g, ctx, [L], "A0")
    pipe = cls == "dlms"
    if pipe:
        pre = g.op("Sub", L, one, out="preroll", doc="L - 1 pre-roll steps fill the pipelined delay line")
        Xpre = _zeros(g, ctx, [pre, L], "X_preroll")
        dpre = _zeros(g, ctx, [pre], "d_preroll")
        vpre = _zeros(g, ctx, [pre], "v_preroll", np.bool_)
        vrow = g.op("ConstantOfShape", g.op("Unsqueeze", W, ctx.vec([0], "AX0"), out="w_1d"),
                    value=np.ones(1, np.bool_), out="v_row")
        valid = g.op("Concat", vpre, vrow, axis=0, out="valid", doc="valid flags of the row's steps")
    carried = [("A", A0, "int64")] + ([("Q", _fifo0(ctx, g, D, L), "int64")] if pipe else [])

    def row_body(rb, r, rv):
        zr = rb.op("Gather", p64, r, axis=0, out="z_r")
        h = ctx.call(rb, "HighBandRow", zr, pad_idx, win_idx, out="h_r", doc="high band of the row")
        X = rb.op("Gather", h, tdl, axis=0, out="X_r", doc="tap vectors of the row (W, L)")
        if cls == "block":
            q = _block_row(ctx, rb, Vsh, rv[0], X, h, out="p-y", p=zr)
            A = q["A"]
            o, y, e = q["o"], q["y"], q["e"]
            sts = [A]
        else:
            if pipe:
                Xs = rb.op("Concat", Xpre, X, axis=0, out="X_steps")
                ds = rb.op("Concat", dpre, h, axis=0, out="d_steps")
                ps = rb.op("Concat", dpre, zr, axis=0, out="p_steps")
                xs = [("x", Xs, "int64"), ("d", ds, "int64"), ("p", ps, "int64"), ("v", valid, "bool")]
            else:
                xs = [("x", X, "int64"), ("d", h, "int64"), ("p", zr, "int64")]

            def pix_body(sb, st, xv):
                q = _step(ctx, sb, Vsh, st[0], xv[0], xv[1], out="p-y", p=xv[2], Q=st[1] if pipe else None,
                          valid=xv[3] if pipe else None)
                return [q["A"]] + ([q["Q"]] if pipe else []), [q["o"], q["y"], q["e"]]
            sts, ys = _scan(ctx, rb, [("A", rv[0], "int64")] + ([("Q", rv[1], "int64")] if pipe else []), xs,
                            pix_body, "pixels", "the row's samples through the engine", [("o", "int64"),
                                                                                       ("y", "int64"),
                                                                                       ("e", "int64")])
            if pipe:
                ys = [rb.op("Slice", v, rb.op("Unsqueeze", pre, ctx.vec([0], "AX0"), out=f"pre1_{k}"),
                            ctx.vec([BIG], "END1"), ctx.vec([0], "AX0"), out=f"valid_{k}") for k, v in enumerate(ys)]
            o, y, e = ys
        w = ctx.call(rb, "WeightView", sts[0], Vsh, out="w_end", doc="weights at the end of the row")
        return sts, [o, h, y, e, w]
    fin, scans = _loop(ctx, g, H, carried, row_body, "rows", "one row after the other; the weights carry over",
                       [("o", "int64"), ("h", "int64"), ("y", "int64"), ("e", "int64"), ("w", "int64")])
    g.output(_cast(g, scans[0], "int16", "out"), "int16", ["H", "W"], doc="output p - y")
    g.output(_cast(g, scans[1], "int16", "highband"), "int16", ["H", "W"], doc="probe: high band h (desired)")
    g.output(_cast(g, scans[2], "int16", "prediction"), "int16", ["H", "W"], doc="probe: prediction y")
    g.output(_cast(g, scans[3], "int16", "error"), "int16", ["H", "W"], doc="probe: error e = h - y")
    g.output(_cast(g, scans[4], "int32", "weights_rows"), "int32", ["H", "L"], doc="probe: Q20 weights at every "
             "row end")
    g.output(fin[0], "int64", ["L"], name="accumulators", doc="final accumulators")
    return ctx.m


# ====================================================================================================== D / E
def build_de(cls):
    names = {"lms": "DE_blindspot_exact", "dlms": "DE_blindspot_delayed", "block": "DE_blindspot_block"}
    engs = {"lms": "lms_serial (ENGINE=0), lms_folded (ENGINE=1)",
            "dlms": "lms_df (ENGINE=2, D = tree + 3) and lms_systolic (ENGINE=3, D = L + 3)",
            "block": "lms_rowblock (ENGINE=4) and lms_da (ENGINE=5): row blocks"}
    label = {"lms": "exact LMS", "dlms": "delayed LMS", "block": "block LMS"}[cls]
    gate = cls != "block"
    doc = (
        f"Scenarios D and E, self-tuning blind-spot predictor ({label}). The engine predicts the centre pixel from "
        "its (2R + 1)^2 window with the central (2 HOLE + 1)^2 block left out (the blind spot), so it cannot copy "
        "the pixel or its noise: with white noise E[e^2] = E[(x - y)^2] + sigma^2, and minimising the error the "
        "filter sees minimises the error against the clean image. E outputs the prediction y; D (gated) flags the "
        "samples whose error exceeds a robust threshold, freezes the update on them and replaces only them by y, "
        "and in every later pass reads its window from the previous pass's output. Graph: BlindSpotOffsets -> "
        "Loop (passes) -> Loop (rows: WindowTaps) -> " +
        ("Scan (pixels: WeightView, Fir, ErrorSat, Gate, update" + (", FIFO" if cls == "dlms" else "") + ")"
         if gate else "row-wide filter and the row's summed update") + ".")
    ctx = _Ctx(names[cls], doc, _meta("D/E: self-tuning blind-spot predictor (D gated, E plain)", label,
                                      "rtl/scenarios/scen_de_top.v; hls/src/scen_de.cpp",
                                      "afarch.scenarios.scenario_de", engs[cls],
                                      "word-for-word equal to afarch.scenarios.scenario_de, hence to the RTL and HLS "
                                      "tops; results/onnx_models.csv lists the checked examples"))
    g = ctx.g
    pix = g.input("pixels", "int16", ["H", "W"], doc="Q12 codes")
    S = g.input("S", "int64", [], doc="step exponent, mu = 2^-S")
    R = g.input("R", "int64", [], doc="window radius: (2R + 1)^2 window")
    HOLE = g.input("HOLE", "int64", [], doc="blind-spot radius: the central (2 HOLE + 1)^2 block is left out")
    passes = g.input("passes", "int64", [], doc="passes over the frame")
    off = g.input("off", "int64", [], doc="offset (Q12): frame median for D, frame mean for E")
    gated = g.input("gated", "bool", [], doc="true: D (robust gate, output replaces flagged pixels only, start "
                    "weights 1/L, later passes read the previous output); false: E") if gate else None
    D = g.input("D", "int64", [], doc="adaptation delay (tree + 3 for lms_df, L + 3 for lms_systolic)") \
        if cls == "dlms" else None
    p64 = _cast(g, pix, "int64", "pix64")
    H = _shape_at(g, ctx, p64, 0, "H")
    W = _shape_at(g, ctx, p64, 1, "W")
    Vsh = _view_shift(ctx, S)
    z = g.op("Sub", p64, off, out="z", doc="centred pixels d = pixel - off")
    a, bcol = ctx.call(g, "BlindSpotOffsets", R, HOLE, out=["tap_a", "tap_b"], n_out=2,
                       doc="window offsets of the L taps")
    L = _shape_at(g, ctx, a, 0, "L")
    one, zero = ctx.i64(1, "ONE"), ctx.i64(0, "ZERO")
    colT = g.op("Transpose", ctx.call(g, "Reflect", g.op("Add", g.op("Unsqueeze", g.op("Range", zero, W, one, out="jw"),
                                                                     ctx.vec([1], "AX1"), out="j_col"),
                                                         g.op("Unsqueeze", bcol, ctx.vec([0], "AX0"), out="b_row"),
                                                         out="col_pos"), W, out="col_idx"),
                perm=[1, 0], out="col_idx_t", doc="column read pattern refl(j + b_t), fixed for the frame")
    zeroA = _zeros(g, ctx, [L], "A_zero")
    if gate:
        wq = g.op("Div", g.op("Add", ctx.i64(1 << (FW + 1), "TWO_POW_21"), L, out="num"),
                  g.op("Mul", L, ctx.i64(2, "TWO"), out="two_l"), out="w_uniform",
                  doc="round(2^20 / L): the Q20 weight 1/L")
        A0 = g.op("Where", gated, ctx.call(g, "Shl", g.op("Add", zeroA, wq, out="wq_vec"), Vsh, out="A_uniform"),
                  zeroA, out="A0", doc="D starts from the average of the window (weights 1/L); E from zero")
        s0 = ctx.i64(Gate(AR).s0, "GATE_S0", doc="start value of the gate scale: 0.05 with 8 extra fraction bits")
    else:
        A0 = zeroA
    carried = [("A", A0, "int64")] + ([("Q", _fifo0(ctx, g, D, L), "int64")] if cls == "dlms" else []) + \
        ([("s", s0, "int64")] if gate else []) + [("src", z, "int64")]

    def pass_body(pb, it, vals):
        src = vals[-1]
        rows_carried = [("A", vals[0], "int64")] + ([("Q", vals[1], "int64")] if cls == "dlms" else []) + \
            ([("s", vals[-2], "int64")] if gate else [])

        def row_body(rb, r, rv):
            X = ctx.call(rb, "WindowTaps", src, r, a, colT, out="X_r", doc="window taps of the row (W, L)")
            dr = rb.op("Gather", z, r, axis=0, out="d_r")
            if cls == "block":
                q = _block_row(ctx, rb, Vsh, rv[0], X, dr, out="y")
                sts = [q["A"]]
                ys = [q["o"], q["y"], q["e"],
                      rb.op("ConstantOfShape", rb.op("Shape", dr, out="d_shape"), value=np.zeros(1, np.bool_),
                            out="no_flags"),
                      rb.op("ConstantOfShape", rb.op("Shape", dr, out="d_shape2"), value=np.zeros(1, np.int64),
                            out="no_thr")]
            else:
                def pix_body(sb, st, xv):
                    q = _step(ctx, sb, Vsh, st[0], xv[0], xv[1], out="gated", p=xv[1],
                              Q=st[1] if cls == "dlms" else None, s=st[-1], gated=gated)
                    return [q["A"]] + ([q["Q"]] if cls == "dlms" else []) + [q["s"]], \
                        [q["o"], q["y"], q["e"], q["flag"], q["thr"]]
                sts, ys = _scan(ctx, rb, [("A", rv[0], "int64")] +
                                ([("Q", rv[1], "int64")] if cls == "dlms" else []) + [("s", rv[-1], "int64")],
                                [("x", X, "int64"), ("d", dr, "int64")], pix_body, "pixels",
                                "the row's samples through the engine and the error unit",
                                [("o", "int64"), ("y", "int64"), ("e", "int64"), ("flag", "bool"),
                                 ("thr", "int64")])
            w = ctx.call(rb, "WeightView", sts[0], Vsh, out="w_end", doc="weights at the end of the row")
            return sts, ys + [w]
        fin, scans = _loop(ctx, pb, H, rows_carried, row_body, "rows", "one row after the other",
                           [("o", "int64"), ("y", "int64"), ("e", "int64"), ("flag", "bool"), ("thr", "int64"),
                            ("w", "int64")])
        A = fin[0]
        if cls == "dlms":
            A, Q = _finish(ctx, pb, fin[0], fin[1])
        nxt = [A] + ([Q] if cls == "dlms" else []) + ([fin[-1]] if gate else [])
        src2 = pb.op("Where", gated, scans[0], src, out="src_next",
                     doc="D: the next pass reads the cleaned frame") if gate else src
        return nxt + [src2], scans
    fin, scans = _loop(ctx, g, passes, carried, pass_body, "passes", "passes over the frame",
                       [("o", "int64"), ("y", "int64"), ("e", "int64"), ("flag", "bool"), ("thr", "int64"),
                        ("w", "int64")], scan_shape=[None, None])
    last = g.op("Sub", passes, one, out="last_pass")
    pick = lambda v, n: g.op("Gather", v, last, axis=0, out=n)  # noqa: E731
    out = ctx.call(g, "Sat16", g.op("Add", pick(scans[0], "o_last"), off, out="o_off"), out="out64",
                   doc="output + off")
    g.output(_cast(g, out, "int16", "out"), "int16", ["H", "W"], doc="cleaned frame (last pass)")
    g.output(pick(scans[3], "flags"), "bool", ["H", "W"], doc="gate flags of the last pass (D)")
    g.output(_cast(g, pick(scans[1], "y_last"), "int16", "prediction"), "int16", ["H", "W"],
             doc="probe: prediction y (last pass, centred)")
    g.output(_cast(g, pick(scans[2], "e_last"), "int16", "error"), "int16", ["H", "W"],
             doc="probe: error e = d - y (last pass)")
    g.output(_cast(g, pick(scans[4], "thr_last"), "int32", "gate_threshold"), "int32", ["H", "W"],
             doc="probe: gate threshold max((s >>> 8) << 2, t_min) at every sample of the last pass (D; 0 in the "
                 "block model)")
    g.output(_cast(g, scans[5], "int32", "weights_rows"), "int32", ["passes", "H", "L"],
             doc="probe: Q20 weights at every row end, every pass")
    g.output(fin[0], "int64", ["L"], name="accumulators", doc="accumulators after the last pass")
    k = g.op("Add", g.op("Add", R, R, out="R2"), one, out="k_win")
    flat = g.op("Add", g.op("Mul", g.op("Add", a, R, out="a_r"), k, out="a_k"), g.op("Add", bcol, R, out="b_r"),
                out="tap_flat")
    kernel = g.op("ScatterElements", _zeros(g, ctx, [g.op("Mul", k, k, out="kk2")], "kern0"), flat,
                  ctx.call(g, "WeightView", fin[0], Vsh, out="w_final"), axis=0, out="kernel_flat")
    g.output(_cast(g, g.op("Reshape", kernel, g.op("Concat", g.op("Unsqueeze", k, ctx.vec([0], "AX0"), out="k1"),
                                                   g.op("Unsqueeze", k, ctx.vec([0], "AX0"), out="k2"), axis=0,
                                                   out="kshape"), out="kernel64"), "int32", "kernel"),
             "int32", ["k", "k"], doc="probe: final Q20 weights placed in the window (0 in the blind spot)")
    return ctx.m


# ======================================================================================================== F
def _f_ctx(name, label, doc, model):
    return _Ctx(name, doc, _meta("F: reference-sensor canceller", label, "rtl/scenarios/scen_f_top.v; "
                                 "hls/src/scen_f.cpp", model, "scen_f_top with lms_serial (L = 1)",
                                 f"word-for-word equal to {model}, hence to the RTL and HLS tops; "
                                 "results/onnx_models.csv lists the checked examples"))


def build_f_ob():
    doc = ("Scenario F with optical-black columns, trained on a dark frame (scen_f_top modes 1 then 0). The row "
           "reference x = (sum of the row's 2^log2n OB pixels) >>> log2n sees the row banding and no scene; one "
           "weight w is trained on dark frames (desired = the dark pixel, Wiener weight w_OB = sigma_c^2 / "
           "(sigma_c^2 + sigma'^2 / N)), then frozen: out = pixel - sat16((2^19 + w x) >>> 20). Graph: ObMean -> "
           "Loop (passes) -> Loop (rows) -> Scan (pixels: one-tap LMS) -> frozen correction of the frame.")
    ctx = _f_ctx("F_ob_dark_frame", "exact LMS, one tap (trained, then frozen)", doc,
                 "afarch.scenarios.scenario_f_row")
    g = ctx.g
    pix = g.input("pixels", "int16", ["H", "W"], doc="scene frame, Q12")
    ob = g.input("ob", "int16", ["H", "N"], doc="optical-black columns of the scene frame")
    dark = g.input("dark", "int16", ["H", "W"], doc="dark frame (training)")
    dark_ob = g.input("dark_ob", "int16", ["H", "N"], doc="optical-black columns of the dark frame")
    S = g.input("S", "int64", [], doc="step exponent")
    passes = g.input("passes", "int64", [], doc="training passes over the dark frame (3)")
    log2n = g.input("log2n", "int64", [], doc="log2 of the number of OB columns (4)")
    Vsh = _view_shift(ctx, S)
    xo = ctx.call(g, "ObMean", _cast(g, dark_ob, "int64", "dark_ob64"), log2n, out="x_dark", doc="OB row means")
    xs = ctx.call(g, "ObMean", _cast(g, ob, "int64", "ob64"), log2n, out="x_scene", doc="OB row means")
    dk = _cast(g, dark, "int64", "dark64")
    H = _shape_at(g, ctx, dk, 0, "H")
    A0 = ctx.vec([0], "A0")

    def pass_body(pb, it, vals):
        def row_body(rb, r, rv):
            x = rb.op("Unsqueeze", rb.op("Gather", xo, r, axis=0, out="x_r0"), ctx.vec([0], "AX0"), out="x_r",
                      doc="the row's reference register")

            def pix_body(sb, st, xv):
                q = _step(ctx, sb, Vsh, st[0], x, xv[0], out="e")
                return [q["A"]], [q["e"]]
            sts, _ = _scan(ctx, rb, [("A", rv[0], "int64")], [("d", rb.op("Gather", dk, r, axis=0, out="dk_r"),
                                                                  "int64")], pix_body, "pixels",
                           "training: d = dark pixel, x = OB mean of the row", [("e", "int64")])
            return sts, [ctx.call(rb, "WeightView", sts[0], Vsh, out="w_end")]
        return _loop(ctx, pb, H, [("A", vals[0], "int64")], row_body, "rows", "rows of the dark frame",
                     [("w", "int64")])
    fin, scans = _loop(ctx, g, passes, [("A", A0, "int64")], pass_body, "passes", "training passes",
                       [("w", "int64")], scan_shape=[None, None])
    w = ctx.call(g, "WeightView", fin[0], Vsh, out="w_frozen", doc="trained weight (frozen)")
    y = ctx.call(g, "Fir", w, g.op("Unsqueeze", xs, ctx.vec([1], "AX1"), out="x_col"), out="corr",
                 doc="row correction w x_ob")
    out = ctx.call(g, "ErrorSat", _cast(g, pix, "int64", "pix64"), g.op("Unsqueeze", y, ctx.vec([1], "AX1"),
                                                                        out="corr_col"), out="out64",
                   doc="out = pixel - correction")
    g.output(_cast(g, out, "int16", "out"), "int16", ["H", "W"], doc="corrected frame")
    g.output(_cast(g, y, "int16", "correction"), "int16", ["H"], doc="probe: correction of every row")
    g.output(_cast(g, xs, "int16", "ob_mean"), "int16", ["H"], doc="probe: OB reference of every row")
    g.output(_cast(g, g.op("Squeeze", scans[0], ctx.vec([2], "AX2"), out="w_tr"), "int32", "weights_rows"), "int32",
             ["passes", "H"], doc="probe: Q20 weight during training, at every row end")
    g.output(fin[0], "int64", [1], name="accumulators", doc="trained accumulator")
    return ctx.m


def build_f_online():
    doc = ("Scenario F with optical-black columns, online (scen_f_top mode 2): during the OB readout of every row "
           "the weight adapts on each OB pixel ob_k with the leave-one-out reference x_k = (sum - ob_k) / (N - 1) "
           "(the reciprocal is a Q12 constant), so the reference never contains the pixel's own noise; then the "
           "row's scene pixels are corrected with the frozen weight and the full OB mean. No dark frame; starts from "
           "w = 0. Graph: Loop (rows) -> Scan (OB pixels: one-tap LMS) -> row correction.")
    ctx = _f_ctx("F_ob_online", "exact LMS, one tap (online, leave-one-out)", doc, "afarch.scenarios.scenario_f_online")
    g = ctx.g
    pix = g.input("pixels", "int16", ["H", "W"], doc="scene frame, Q12")
    ob = g.input("ob", "int16", ["H", "N"], doc="optical-black columns (N = 2^log2n)")
    S = g.input("S", "int64", [], doc="step exponent (negative values: mu > 1 is allowed for this one-tap loop)")
    log2n = g.input("log2n", "int64", [], doc="log2 of the number of OB columns")
    Vsh = _view_shift(ctx, S)
    p64 = _cast(g, pix, "int64", "pix64")
    ob64 = _cast(g, ob, "int64", "ob64")
    H = _shape_at(g, ctx, p64, 0, "H")
    n = ctx.call(g, "Shl", ctx.i64(1, "ONE"), log2n, out="n_ob")
    nm1 = g.op("Sub", n, ctx.i64(1, "ONE"), out="n_minus_1")
    inv = g.op("Div", g.op("Add", ctx.i64(1 << FD, "Q12_ONE"), g.op("Div", nm1, ctx.i64(2, "TWO"), out="half_n"),
                           out="inv_num"), nm1, out="inv_n1", doc="round(2^12 / (N - 1)): the leave-one-out scale")

    def row_body(rb, r, rv):
        obr = rb.op("Gather", ob64, r, axis=0, out="ob_r")
        ssum = rb.op("ReduceSum", obr, ctx.vec([0], "AX0"), keepdims=0, out="ob_sum")
        xl = ctx.call(rb, "Asr", rb.op("Mul", rb.op("Sub", ssum, obr, out="loo_sum"), inv, out="loo_scaled"),
                      ctx.i64(FD, "FD"), out="x_loo", doc="leave-one-out references")

        def ob_body(sb, st, xv):
            q = _step(ctx, sb, Vsh, st[0], xv[0], xv[1], out="e")
            return [q["A"]], [q["e"]]
        sts, _ = _scan(ctx, rb, [("A", rv[0], "int64")], [("x", rb.op("Unsqueeze", xl, ctx.vec([1], "AX1"),
                                                                     out="x_loo_col"), "int64"), ("d", obr, "int64")],
                       ob_body, "ob_pixels", "adapt on the OB pixels of the row", [("e", "int64")])
        xf = ctx.call(rb, "Asr", ssum, log2n, out="x_full", doc="OB mean of the row")
        w = ctx.call(rb, "WeightView", sts[0], Vsh, out="w_row", doc="frozen for the scene pixels")
        y = ctx.call(rb, "Fir", w, rb.op("Unsqueeze", xf, ctx.vec([0], "AX0"), out="x_full_1"), out="corr_r")
        o = ctx.call(rb, "ErrorSat", rb.op("Gather", p64, r, axis=0, out="p_r"), y, out="o_r")
        return sts, [o, rb.op("Squeeze", w, ctx.vec([0], "AX0"), out="w_s"), xf, y]
    fin, scans = _loop(ctx, g, H, [("A", ctx.vec([0], "A0"), "int64")], row_body, "rows",
                       "OB readout then scene pixels, row after row",
                       [("o", "int64", [None]), ("w", "int64", []), ("x", "int64", []), ("c", "int64", [])])
    g.output(_cast(g, scans[0], "int16", "out"), "int16", ["H", "W"], doc="corrected frame")
    g.output(_cast(g, scans[1], "int32", "weights_rows"), "int32", ["H"], doc="probe: Q20 weight used on every row")
    g.output(_cast(g, scans[2], "int16", "ob_mean"), "int16", ["H"], doc="probe: OB reference of every row")
    g.output(_cast(g, scans[3], "int16", "correction"), "int16", ["H"], doc="probe: correction of every row")
    g.output(fin[0], "int64", [1], name="accumulators", doc="final accumulator")
    return ctx.m


def build_f_channel():
    doc = ("Scenario F with a reference channel (scen_f_top, XSEL = 1): one tap on the concurrent sample of a "
           "reference output that sees the readout noise but no scene (telegraph noise, pickup). Trained on a dark "
           "frame (desired = dark pixel, x = dark reference), then frozen: out = pixel - sat16((2^19 + w ref) >>> "
           "20). Graph: Scan (dark pixels: one-tap LMS) -> frozen correction of the frame.")
    ctx = _f_ctx("F_reference_channel", "exact LMS, one tap (trained, then frozen)", doc,
                 "afarch.scenarios.scenario_f_channel")
    g = ctx.g
    pix = g.input("pixels", "int16", ["H", "W"], doc="scene frame, Q12")
    ref = g.input("ref", "int16", ["H", "W"], doc="reference output, concurrent with the pixels")
    dark = g.input("dark", "int16", ["H", "W"], doc="dark frame (training)")
    dark_ref = g.input("dark_ref", "int16", ["H", "W"], doc="reference output during the dark frame")
    S = g.input("S", "int64", [], doc="step exponent")
    Vsh = _view_shift(ctx, S)
    flat = ctx.vec([-1], "FLAT")
    dref = g.op("Reshape", _cast(g, dark_ref, "int64", "dref64"), ctx.vec([-1, 1], "COL"), out="dref_steps")
    dk = g.op("Reshape", _cast(g, dark, "int64", "dk64"), flat, out="dark_steps")

    def pix_body(sb, st, xv):
        q = _step(ctx, sb, Vsh, st[0], xv[0], xv[1], out="e")
        return [q["A"]], [q["e"]]
    sts, _ = _scan(ctx, g, [("A", ctx.vec([0], "A0"), "int64")], [("x", dref, "int64"), ("d", dk, "int64")],
                   pix_body, "dark_pixels", "training over the dark frame in raster order", [("e", "int64")])
    w = ctx.call(g, "WeightView", sts[0], Vsh, out="w_frozen")
    y = ctx.call(g, "Fir", w, g.op("Unsqueeze", _cast(g, ref, "int64", "ref64"), ctx.vec([2], "AX2"), out="ref_t"),
                 out="pred", doc="prediction of the readout noise")
    out = ctx.call(g, "ErrorSat", _cast(g, pix, "int64", "pix64"), y, out="out64")
    g.output(_cast(g, out, "int16", "out"), "int16", ["H", "W"], doc="corrected frame")
    g.output(_cast(g, y, "int16", "prediction"), "int16", ["H", "W"], doc="probe: predicted readout noise")
    g.output(sts[0], "int64", [1], name="accumulators", doc="trained accumulator")
    return ctx.m


# ================================================================================================== catalogue
MODELS = {
    "A_notch_exact": (build_a, dict(cls="lms"), "A", "notch on plane-wave references, exact LMS"),
    "A_notch_delayed": (build_a, dict(cls="dlms"), "A", "notch on plane-wave references, delayed LMS (FIFO depth D)"),
    "B_bias": (build_b, {}, "B", "bias canceller, LMS / sign-error / gated"),
    "C_canceller_exact": (build_c, dict(cls="lms"), "C", "line enhancer on the high band, exact LMS"),
    "C_canceller_delayed": (build_c, dict(cls="dlms"), "C", "line enhancer on the high band, delayed LMS"),
    "C_canceller_block": (build_c, dict(cls="block"), "C", "line enhancer on the high band, row-block LMS"),
    "DE_blindspot_exact": (build_de, dict(cls="lms"), "D/E", "blind-spot predictor, exact LMS, optional gate"),
    "DE_blindspot_delayed": (build_de, dict(cls="dlms"), "D/E", "blind-spot predictor, delayed LMS, optional gate"),
    "DE_blindspot_block": (build_de, dict(cls="block"), "D/E", "blind-spot predictor, row-block LMS"),
    "F_ob_dark_frame": (build_f_ob, {}, "F", "optical-black reference, trained on a dark frame"),
    "F_ob_online": (build_f_online, {}, "F", "optical-black reference, online leave-one-out adaptation"),
    "F_reference_channel": (build_f_channel, {}, "F", "reference output channel, trained on a dark frame"),
}


def build(name):
    fn, kw, _, _ = MODELS[name]
    return fn(**kw)


def build_all(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    return {name: build(name).save(folder / f"{name}.onnx") for name in MODELS}


# ===================================================================================================== running
ENGINE_MODEL = {"serial": "exact", "folded": "exact", "df": "delayed", "systolic": "delayed", "rowblock": "block",
                "da": "block"}


def model_for(kind, engine=None):
    """Model name for a scenario kind (a, b, c, de, f_ob, f_online, f_channel) and an engine."""
    if kind == "a":
        return f"A_notch_{ENGINE_MODEL[engine]}"
    if kind == "b":
        return "B_bias"
    if kind == "c":
        return f"C_canceller_{ENGINE_MODEL[engine]}"
    if kind == "de":
        return f"DE_blindspot_{ENGINE_MODEL[engine]}"
    return {"f_ob": "F_ob_dark_frame", "f_online": "F_ob_online", "f_channel": "F_reference_channel"}[kind]


def delay_of(engine, L):
    from .engines import adaptation_delay
    return adaptation_delay(engine, L)


def _i64(v):
    return np.array(v, np.int64)


def feeds(kind, codes, *, engine="serial", **kw):
    """Input dictionary of the model of a scenario kind for Q12 codes and the parameters of afarch.scenarios."""
    c16 = lambda v: np.asarray(v, np.int64).astype(np.int16)  # noqa: E731
    if kind == "a":
        U, V = fe.phase_increments(kw["freqs"])
        f = dict(pixels=c16(codes), U=_i64(U), V=_i64(V), off=_i64(kw["off"]), S=_i64(kw["S"]),
                 passes=_i64(kw["passes"]), log_domain=np.array(bool(kw.get("log_domain", False))))
        if ENGINE_MODEL[engine] == "delayed":
            f["D"] = _i64(kw.get("D", delay_of(engine, 2 * len(kw["freqs"]))))
        return f
    if kind == "b":
        return dict(pixels=c16(codes), S=_i64(kw["S"]), mode=_i64({"lms": 0, "sign": 1, "gated": 2}[kw["mode"]]),
                    SK=_i64(kw.get("sk", 0)), TAU=_i64(kw.get("TAU", 0)))
    if kind == "c":
        L = kw.get("L", 128)
        f = dict(pixels=c16(codes), S=_i64(kw["S"]), L=_i64(L), delay=_i64(kw.get("delay", 8)))
        if ENGINE_MODEL[engine] == "delayed":
            f["D"] = _i64(kw.get("D", delay_of(engine, L)))
        return f
    if kind == "de":
        L = len(fe.tap_offsets(kw["R"], kw.get("H", 0)))
        f = dict(pixels=c16(codes), S=_i64(kw["S"]), R=_i64(kw["R"]), HOLE=_i64(kw.get("H", 0)),
                 passes=_i64(kw["passes"]), off=_i64(kw["off"]))
        if ENGINE_MODEL[engine] != "block":
            f["gated"] = np.array(bool(kw.get("gated", False)))
        elif kw.get("gated"):
            raise ValueError("the block model has no gate")
        if ENGINE_MODEL[engine] == "delayed":
            f["D"] = _i64(kw.get("D", delay_of(engine, L)))
        return f
    if kind == "f_ob":
        return dict(pixels=c16(codes), ob=c16(kw["ob"]), dark=c16(kw["dark"]), dark_ob=c16(kw["dark_ob"]),
                    S=_i64(kw["S"]), passes=_i64(kw.get("passes", 3)), log2n=_i64(kw.get("log2n", 4)))
    if kind == "f_online":
        return dict(pixels=c16(codes), ob=c16(kw["ob"]), S=_i64(kw["S"]), log2n=_i64(kw.get("log2n", 4)))
    if kind == "f_channel":
        return dict(pixels=c16(codes), ref=c16(kw["ref"]), dark=c16(kw["dark"]), dark_ref=c16(kw["dark_ref"]),
                    S=_i64(kw["S"]))
    raise ValueError(kind)


class Runner:
    """onnxruntime sessions of the models in a folder (built on first use when a file is missing)."""

    def __init__(self, folder, threads=None):
        self.folder = Path(folder)
        self.sessions = {}
        self.threads = threads

    def session(self, name):
        if name not in self.sessions:
            import onnxruntime as ort
            path = self.folder / f"{name}.onnx"
            if not path.exists():
                build(name).save(path)
            so = ort.SessionOptions()
            if self.threads:
                so.intra_op_num_threads = self.threads
            self.sessions[name] = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
        return self.sessions[name]

    def run(self, name, feed):
        s = self.session(name)
        return dict(zip([o.name for o in s.get_outputs()], s.run(None, feed)))
