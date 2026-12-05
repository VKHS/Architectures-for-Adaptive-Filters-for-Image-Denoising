"""Datapath tours: the datapath of every scenario with numbered probe points, and the signals at those points, read
from the HDF5 bundles (h5/): what the ONNX models, equal word for word to the RTL and HLS tops, compute inside.

    python experiments/datapath_tours.py          # all six (needs h5/*.h5 from experiments/h5_bundles.py)
    python experiments/datapath_tours.py C E      # some

One figure per scenario, figures/examples/tour_<X>.png: the top as a block diagram with numbered probes (top); the
frames at the probes in the display crop of the key example (middle); one row of every probe signal, the row of the
bundle's trace/ group, and the quantity that explains the scenario (bottom): the amplitudes the notch weights
estimate (A), the three update rules on one row (B), the frequency the 128-tap line enhancer tracks row by row (C),
the gate at work (D), the learned kernel and its spectrum (E), the two references and their weights (F).
"""
import sys

import numpy as np
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

from common import REPO, save
from afarch import h5io, onnxmodels as om, frontends as fe
from afarch.engines import adaptation_delay
from afarch.fxp import Arith
from afarch.plotstyle import BLUE, ORANGE, AQUA, MAGENTA, VIOLET, RED, INK, INK2, MUTED, clean_axes, show_image

H5 = REPO / "h5"
NUM = {}                                    # the numbers the chapters quote, written to results/tours.json
PC = [BLUE, ORANGE, AQUA, MAGENTA, VIOLET, RED]
CIRC = "①②③④⑤⑥"
FILL = {"io": ("#f4f3f0", "#a9a79f"), "front": ("#d1efe3", "#0e8a5f"), "engine": ("#cde2fb", BLUE),
        "gate": ("#fbe0d4", ORANGE), "rom": ("#fff4d6", "#b07d00"), "reg": ("#ffffff", INK),
        "mux": ("#fff8e6", "#c99700"), "op": ("#ffffff", INK2)}
Q = 4096.0
FILES = {"A": "A_notch.h5", "B": "B_bias.h5", "C": "C_canceller.h5", "D": "D_blindspot_gated.h5",
         "E": "E_line_enhancer_2d.h5", "F": "F_reference_sensor.h5"}


# ================================================================================================ drawing
class Strip:
    """A block diagram in an axes, data coordinates [0, 100] x [0, 12]."""

    def __init__(self, ax):
        ax.set_xlim(0, 100)
        ax.set_ylim(0, 12)
        ax.axis("off")
        self.ax = ax

    def box(self, x, y, w, h, text, kind="engine", fs=8.3):
        f, e = FILL[kind]
        self.ax.add_patch(FancyBboxPatch((x - w / 2, y - h / 2), w, h, boxstyle="round,pad=0,rounding_size=0.45",
                                         fc=f, ec=e, lw=1.25, zorder=3))
        self.ax.text(x, y, text, ha="center", va="center", fontsize=fs, color=INK, zorder=4, linespacing=1.2)
        return dict(l=(x - w / 2, y), r=(x + w / 2, y), t=(x, y + h / 2), b=(x, y - h / 2), c=(x, y))

    def wire(self, pts, color=INK2, lw=1.3, ls="-", head=True, label=None, lpos=0.5, fs=7.2, ldy=0.35):
        xs, ys = zip(*pts)
        self.ax.plot(xs[:-1], ys[:-1], color=color, lw=lw, ls=ls, zorder=2) if len(pts) > 2 else None
        self.ax.annotate("", xy=pts[-1], xytext=pts[-2],
                         arrowprops=dict(arrowstyle="-|>" if head else "-", color=color, lw=lw, ls=ls,
                                         mutation_scale=9, shrinkA=0, shrinkB=0), zorder=2)
        if len(pts) > 2:
            for a, b in zip(pts[:-2], pts[1:-1]):
                self.ax.plot([a[0], b[0]], [a[1], b[1]], color=color, lw=lw, ls=ls, zorder=2)
        if label:
            a, b = pts[0], pts[1]
            if a[0] == b[0]:                                        # vertical: the label beside the wire
                self.ax.text(a[0] + 1.1, a[1] + lpos * (b[1] - a[1]), label, ha="left", va="center", fontsize=fs,
                             color=INK2, zorder=5)
            else:
                self.ax.text(a[0] + lpos * (b[0] - a[0]), a[1] + lpos * (b[1] - a[1]) + ldy, label, ha="center",
                             va="bottom", fontsize=fs, color=INK2, zorder=5)

    def probe(self, x, y, k):
        self.ax.plot(x, y, "o", ms=14, mfc=PC[k - 1], mec="white", mew=1.3, zorder=7)
        self.ax.text(x, y - 0.05, str(k), ha="center", va="center", fontsize=8, color="white", fontweight="bold",
                     zorder=8)

    def note(self, x, y, s, fs=7.5, color=INK2, ha="left"):
        self.ax.text(x, y, s, fontsize=fs, color=color, ha=ha, va="center", zorder=6, linespacing=1.25)


def frame(ax, img, k, title, vmin=0.0, vmax=1.0, cmap="gray"):
    show_image(ax, img, None, vmin=vmin, vmax=vmax, cmap=cmap)
    ax.set_title(f"{CIRC[k - 1]} {title}" if k else title, fontsize=9, color=PC[k - 1] if k else INK, pad=3)


def layout(title, sub, ncol=5):
    fig = plt.figure(figsize=(16.5, 10.8))
    gs = fig.add_gridspec(3, ncol, height_ratios=[0.56, 1.22, 1.12], hspace=0.26, wspace=0.2, top=0.925,
                          bottom=0.058, left=0.04, right=0.985)
    fig.suptitle(title, fontsize=13, y=0.985, fontweight="bold", color=INK)
    fig.text(0.5, 0.953, sub, ha="center", fontsize=9, color=INK2)
    return fig, gs


def bundle(X):
    return h5io.read(H5 / FILES[X])


class Ex:
    """The key example of a bundle: crops, traces and probes in real units."""

    def __init__(self, b, eid):
        self.b, self.g = b, f"/examples/{eid}"
        a = b.attrs[self.g]
        self.attrs = a
        self.rr = slice(*[int(v) for v in a["crop_rows"]])
        self.cc = slice(*[int(v) for v in a["crop_cols"]])
        self.row = int(a["trace_row"])
        self.key = b.attrs[f"{self.g}/key"]

    def inp(self, nm, crop=True):
        v = self.b[f"{self.g}/inputs/{nm}"]
        return v[self.rr, self.cc] if crop and np.ndim(v) == 2 and v.shape[0] > 300 else v

    def probe(self, nm):
        return self.b[f"{self.g}/key/probes/{nm}"]

    def trace(self, nm):
        return self.b[f"{self.g}/key/trace/{nm}"]

    def has(self, path):
        return f"{self.g}/key/{path}" in self.b.data


def trace_axes(ax, ex, title, lim=None):
    c0, c1 = ex.cc.start, ex.cc.stop
    if lim:
        c1 = min(c1, c0 + lim)
    ax.set_xlim(c0, c1)
    ax.set_title(title, loc="left", fontsize=9)
    ax.set_xlabel("pixel j")
    clean_axes(ax)
    return np.arange(len(ex.trace("noisy")))


# ===================================================================================================== A
def tour_a():
    b = bundle("A")
    ex = Ex(b, "A.2")
    L = ex.probe("weights_rows").shape[-1]
    D = adaptation_delay("df", L)
    fig, gs = layout("Datapath tour, scenario A: the adaptive notch on plane-wave references (example A.2, lms_df)",
                     f"three plane waves on a photograph (L = {L} references); every signal is an output of "
                     f"A_notch_delayed.onnx (D = {D}), equal word for word to scen_a_top.v and scen_a.cpp")
    st = Strip(fig.add_subplot(gs[0, :]))
    pin = st.box(5, 8.2, 7, 2.2, "pixel\nQ12", "io")
    sub = st.box(17, 8.2, 6, 2.2, "- off", "op")
    pa = st.box(14, 2.8, 15, 2.6, "phase accumulators\ni U_k + j V_k  (mod 2^32)", "front")
    rom = st.box(33, 2.8, 12, 2.6, "cosine ROM\n1024 x Q12, 2 ports", "rom")
    eng = st.box(54, 2.8, 17, 3.0, f"engine  lms_df\nWeightView, Fir, adder tree\nupdate delayed D = {D}", "engine")
    err = st.box(54, 8.2, 13, 2.4, "ErrorSat\ne = d - y", "engine")
    add = st.box(73, 8.2, 6, 2.2, "+ off", "op")
    out = st.box(90, 8.2, 9, 2.2, "output\nQ12", "io")
    st.wire([pin["r"], sub["l"]])
    st.wire([sub["r"], err["l"]], label="d", lpos=0.2)
    st.wire([pa["r"], rom["l"]], label="10-bit phase")
    st.wire([rom["r"], eng["l"]], label="2K refs", lpos=0.32)
    st.wire([eng["t"], err["b"]], label="y", lpos=0.4, ldy=0.0)
    st.wire([err["r"], add["l"]], label="e")
    st.wire([add["r"], out["l"]])
    st.wire([(60.5, 8.2), (66, 8.2), (66, 4.6), (62.5, 4.6)], color=MUTED, ls="--")
    st.note(66.6, 5.4, "e back to the update\ng = e x, applied D samples later", color=MUTED)
    st.probe(23.5, 8.2, 1), st.probe(44.0, 2.8, 2), st.probe(54, 5.6, 3), st.probe(81.5, 8.2, 4)
    clean = ex.inp("clean_crop") / Q
    frame(fig.add_subplot(gs[1, 0]), ex.inp("noisy") / Q, 1, "input pixels")
    frame(fig.add_subplot(gs[1, 1]), ex.probe("references_crop")[..., 0] / Q, 2, "reference cos th_1", -1, 1)
    frame(fig.add_subplot(gs[1, 2]), ex.probe("prediction_crop") / Q, 3, "prediction y (interference)", -0.2, 0.2)
    frame(fig.add_subplot(gs[1, 3]), b[f"{ex.g}/key/out_crop"] / Q, 4, "output e + off")
    frame(fig.add_subplot(gs[1, 4]), clean, 0, "clean image (reference)")
    ax = fig.add_subplot(gs[2, 0:3])
    j = trace_axes(ax, ex, f"row {ex.row}: input, output and clean (top); prediction and true interference (bottom)")
    ax.plot(j, ex.trace("noisy") / Q, color=PC[0], lw=1.2, label="1 input")
    ax.plot(j, ex.trace("out") / Q, color=PC[3], lw=1.4, label="4 output")
    ax.plot(j, ex.trace("clean") / Q, color=INK, lw=0.9, ls=":", label="clean")
    true_i = (ex.trace("noisy") - ex.trace("clean")) / Q
    off = np.median(ex.trace("noisy") / Q) - 0.75
    ax.plot(j, true_i + off, color=MUTED, lw=2.2, alpha=0.6, label="true interference")
    ax.plot(j, ex.trace("prediction") / Q + off, color=PC[2], lw=1.1, label="3 prediction y")
    ax.set_ylabel("value")
    ax.legend(ncol=5, loc="upper left", fontsize=7.5)
    # weights: amplitude of every harmonic over rows and passes, against the least-squares truth
    ax2 = fig.add_subplot(gs[2, 3:5])
    wr = ex.probe("weights_rows") / float(1 << 20)                 # (passes, H, 2K)
    P, Hh, L = wr.shape
    amp = np.sqrt(wr[..., 0::2] ** 2 + wr[..., 1::2] ** 2).reshape(P * Hh, L // 2)
    noisy = b[f"{ex.g}/inputs/noisy"] / Q
    freqs = b[f"{ex.g}/inputs/freqs"]
    Xr = fe.plane_wave_taps(noisy.shape, [tuple(f) for f in freqs]) / Q
    from afarch import scenes
    s = scenes.camera_periodic()
    wt = np.linalg.lstsq(Xr, (s["noisy"] - s["clean"]).ravel(), rcond=None)[0]
    at = np.sqrt(wt[0::2] ** 2 + wt[1::2] ** 2)
    x = np.arange(P * Hh)
    for k in range(L // 2):
        ax2.plot(x, amp[:, k], color=[BLUE, ORANGE, AQUA][k % 3], lw=1.6,
                 label=f"harmonic {k + 1}: (u, v) = ({freqs[k][0]:.3f}, {freqs[k][1]:.3f})")
        ax2.axhline(at[k], color=[BLUE, ORANGE, AQUA][k % 3], lw=0.9, ls="--")
    for p in range(1, P):
        ax2.axvline(p * Hh, color=MUTED, lw=0.8, ls=":")
        ax2.text(p * Hh + 4, ax2.get_ylim()[1] * 0.02 + at.max() * 1.15, f"pass {p + 1}", fontsize=7.5, color=MUTED)
    ax2.set_xlim(0, P * Hh)
    ax2.set_ylim(0, at.max() * 1.35)
    NUM["A"] = dict(example="A.2", amplitude_estimated=[round(float(v), 4) for v in amp[-1]],
                    amplitude_least_squares=[round(float(v), 4) for v in at], passes=int(P))
    ax2.set_title("weights at every row end: amplitude sqrt(w_cos^2 + w_sin^2) of each harmonic; dashed: the "
                  "least-squares truth", loc="left", fontsize=8.5)
    ax2.set_xlabel("row (passes in sequence)")
    ax2.legend(fontsize=7.2, loc="lower right")
    clean_axes(ax2)
    save(fig, "examples", "tour_A.png")


# ===================================================================================================== B
def tour_b():
    b = bundle("B")
    ex = Ex(b, "B.1")
    fig, gs = layout("Datapath tour, scenario B: the bias canceller (example B.1, gated update)",
                     "line offsets and drift of a probe-microscopy scan; every signal is an output of B_bias.onnx, "
                     "equal word for word to scen_b_top.v and scen_b.cpp")
    st = Strip(fig.add_subplot(gs[0, :]))
    pin = st.box(6, 8.2, 8, 2.2, "pixel d\nQ12", "io")
    err = st.box(30, 8.2, 13, 2.4, "ErrorSat\ne = d - b", "engine")
    out = st.box(90, 8.2, 9, 2.2, "output e", "io")
    mux = st.box(52, 3.0, 17, 3.5, "update  (MODE)\n0  e   1  sgn(e) << SK\n2  e if |e| < TAU", "mux")
    acc = st.box(30, 3.0, 12, 2.6, "Bacc register\nFD + S fraction bits", "reg")
    shf = st.box(12, 3.0, 9, 2.4, "b = sat16\n(Bacc >>> S)", "op")
    st.wire([pin["r"], err["l"]], label="d")
    st.wire([err["r"], out["l"]], label="e", lpos=0.3)
    st.wire([(45, 8.2), (45, 5.8), (52, 5.8), mux["t"]], color=MUTED)
    st.wire([mux["l"], acc["r"]], label="+ step", lpos=0.5)
    st.wire([acc["l"], shf["r"]])
    st.wire([shf["t"], (12, 6.0), (24, 6.0), (24, 7.1), (24.5, 7.1)], label=None)
    st.note(64, 3.0, "row start: Bacc = d(0) << S\none register in the loop: II = 1", color=MUTED)
    st.probe(15, 8.2, 1), st.probe(12, 6.0, 2), st.probe(70, 8.2, 3)
    frame(fig.add_subplot(gs[1, 0]), ex.inp("noisy") / Q, 1, "input pixels d", -0.1, 1.0)
    frame(fig.add_subplot(gs[1, 1]), ex.probe("bias_crop") / Q, 2, "bias track b (the weight)", -0.1, 0.9)
    frame(fig.add_subplot(gs[1, 2]), b[f"{ex.g}/key/out_crop"] / Q, 3, "output e = d - b", -0.35, 0.65)
    frame(fig.add_subplot(gs[1, 3]), ex.inp("bias_truth_crop") / Q, 0, "true offset and wander", -0.15, 0.25)
    frame(fig.add_subplot(gs[1, 4]), ex.inp("clean_crop") / Q, 0, "clean scan (reference)", 0, 1.0)
    ax = fig.add_subplot(gs[2, 0:3])
    j = trace_axes(ax, ex, f"row {ex.row}: input, bias track and output (gated update, the key configuration)")
    ax.plot(j, ex.trace("noisy") / Q, color=PC[0], lw=1.2, label="1 input d")
    ax.plot(j, ex.trace("bias") / Q, color=PC[1], lw=1.8, label="2 bias b")
    ax.plot(j, ex.trace("out") / Q, color=PC[2], lw=1.1, label="3 output e")
    ax.axhline(0, color=MUTED, lw=0.6)
    ax.set_ylabel("value")
    ax.legend(ncol=3, loc="upper left", fontsize=7.5)
    # the three update rules on the same row, through the ONNX model
    ax2 = fig.add_subplot(gs[2, 3:5])
    R = om.Runner(REPO / "onnx")
    noisy = b[f"{ex.g}/inputs/noisy"]
    r0 = ex.row - ex.rr.start
    truth = 0.3 + ex.inp("bias_truth_crop")[r0] / Q                 # background of the scan (0.3) + bias
    bg = ex.inp("clean_crop")[r0] / Q < 0.31
    NUM["B"] = dict(example="B.1", row=ex.row, columns=[ex.cc.start, ex.cc.stop], rms_background_tracking={})
    for mode, S, sk, col, lab in (("lms", 6, 0, BLUE, "LMS, mu = 2^-6"), ("sign", 4, 6, ORANGE, "sign-error, SK = 6"),
                                  ("gated", 4, 0, AQUA, "gated, TAU = 0.08")):
        o = R.run("B_bias", om.feeds("b", noisy, S=S, mode=mode, sk=sk, TAU=328))
        ax2.plot(o["bias"][ex.row] / Q, color=col, lw=1.6, label=lab)
        dev = o["bias"][ex.row, ex.cc] / Q - truth
        NUM["B"]["rms_background_tracking"][mode] = round(float(np.sqrt(np.mean(dev[bg] ** 2))), 4)
    ax2.plot(noisy[ex.row] / Q, color=INK, lw=0.7, alpha=0.45, label="input d")
    ax2.set_xlim(0, noisy.shape[1])
    ax2.set_title(f"row {ex.row}: the bias b of the three update rules (B_bias.onnx, input MODE)", loc="left",
                  fontsize=9)
    ax2.set_xlabel("pixel j")
    ax2.legend(fontsize=7.5, loc="upper left", ncol=2)
    clean_axes(ax2)
    save(fig, "examples", "tour_B.png")


# ===================================================================================================== C
def tour_c():
    b = bundle("C")
    ex = Ex(b, "C.1")
    fig, gs = layout("Datapath tour, scenario C: the canceller without a reference (example C.1, lms_systolic)",
                     "vibration stripes whose frequency drifts from 0.08 to 0.12 cycles/pixel; every signal is an output "
                     "of C_canceller_delayed.onnx (D = 131), equal word for word to scen_c_top.v and scen_c.cpp")
    st = Strip(fig.add_subplot(gs[0, :]))
    pin = st.box(5, 8.2, 7, 2.2, "pixel p\nQ12", "io")
    lp = st.box(19, 3.0, 13, 3.5, "Gaussian low-pass\n33 taps, sigma 4\n(pre-adder pairs)", "front")
    hb = st.box(19, 8.2, 7, 2.2, "p - lp", "op")
    tdl = st.box(37, 3.0, 14, 3.5, "delay 8 + tapped\ndelay line, L = 128\n(reflected history)", "front")
    eng = st.box(58, 3.0, 17, 3.5, "engine  lms_systolic\n128 cells, II = 1\nupdate delayed D = 131", "engine")
    err = st.box(58, 8.2, 12, 2.4, "ErrorSat\ne = h - y", "engine")
    pmy = st.box(77, 8.2, 11, 2.4, "ErrorSat\np - y", "engine")
    out = st.box(93, 8.2, 8, 2.2, "output", "io")
    st.wire([pin["r"], hb["l"]])
    st.wire([(10, 8.2), (10, 3.0), lp["l"]])
    st.wire([lp["t"], hb["b"]])
    st.wire([hb["r"], err["l"]], label="h", lpos=0.15)
    st.wire([(28, 8.2), (28, 5.6), (37, 5.6), tdl["t"]])
    st.wire([tdl["r"], eng["l"]], label="128 taps", lpos=0.45)
    st.wire([eng["t"], err["b"]], label="y", ldy=0.0, lpos=0.35)
    st.wire([(66.5, 3.0), (77, 3.0), pmy["b"]], label="y", lpos=0.6)
    st.wire([(10, 8.2), (10, 10.6), (77, 10.6), pmy["t"]], color=MUTED)
    st.wire([pmy["r"], out["l"]])
    st.note(44, 10.2, "pixel p (pass-through)", color=MUTED)
    st.probe(25, 8.2, 1), st.probe(58, 5.6, 2), st.probe(85.5, 8.2, 3), st.probe(64.5, 8.2, 4)
    frame(fig.add_subplot(gs[1, 0]), ex.inp("noisy") / Q, 0, "input pixels p")
    frame(fig.add_subplot(gs[1, 1]), ex.probe("highband_crop") / Q, 1, "high band h", -0.3, 0.3)
    frame(fig.add_subplot(gs[1, 2]), ex.probe("prediction_crop") / Q, 2, "prediction y (stripes)", -0.15, 0.15)
    frame(fig.add_subplot(gs[1, 3]), b[f"{ex.g}/key/out_crop"] / Q, 3, "output p - y")
    frame(fig.add_subplot(gs[1, 4]), ex.probe("error_crop") / Q, 4, "error e = h - y (the texture)", -0.3, 0.3)
    ax = fig.add_subplot(gs[2, 0:2])
    j = trace_axes(ax, ex, f"row {ex.row}: high band, prediction and error (first 160 pixels of the crop)", lim=160)
    ax.plot(j, ex.trace("highband") / Q, color=PC[0], lw=1.2, label="1 high band h")
    ax.plot(j, ex.trace("prediction") / Q, color=PC[1], lw=1.6, label="2 prediction y")
    ax.plot(j, ex.trace("error") / Q, color=PC[3], lw=0.9, label="4 error e")
    ax.set_ylabel("value")
    ax.legend(ncol=3, loc="upper left", fontsize=7.5)
    wr = ex.probe("weights_rows") / float(1 << 20)                 # (H, 128)
    ax2 = fig.add_subplot(gs[2, 2])
    lim = np.abs(wr).max()
    ax2.imshow(wr, aspect="auto", cmap="RdBu_r", vmin=-lim, vmax=lim, interpolation="nearest")
    ax2.set_title("weights at every row end\n(taps k = 0 .. 127, delay 8 + k)", loc="left", fontsize=8.5)
    ax2.set_xlabel("tap k")
    ax2.set_ylabel("row")
    ax3 = fig.add_subplot(gs[2, 3:5])
    nf = 4096
    F = np.abs(np.fft.rfft(wr, nf, axis=1))
    f = np.arange(F.shape[1]) / nf
    band = (f > 0.02) & (f < 0.45)
    fpk = f[band][np.argmax(F[:, band], axis=1)]
    rows = np.arange(wr.shape[0])
    ax3.plot(rows, 0.08 + 0.04 * rows / wr.shape[0], color=INK, lw=2.4, alpha=0.35, label="stripe frequency of "
             "the scene")
    ax3.plot(rows, fpk, color=PC[1], lw=1.2, label="peak of |W(f)| of the row's 128 weights")
    ftrue = 0.08 + 0.04 * rows / wr.shape[0]
    NUM["C"] = dict(example="C.1", rows=int(wr.shape[0]),
                    mean_abs_frequency_error=round(float(np.mean(np.abs(fpk[32:] - ftrue[32:]))), 5),
                    max_abs_frequency_error=round(float(np.max(np.abs(fpk[32:] - ftrue[32:]))), 5),
                    mean_frequency_error=round(float(np.mean(fpk[32:] - ftrue[32:])), 5))
    ax3.set_xlim(0, wr.shape[0])
    ax3.set_ylim(0.06, 0.14)
    ax3.set_xlabel("row")
    ax3.set_ylabel("cycles per pixel")
    ax3.set_title("the line enhancer tracks the drifting frequency: peak of the weights' frequency response, row by "
                  "row", loc="left", fontsize=8.5)
    ax3.legend(fontsize=7.5, loc="upper left")
    clean_axes(ax3)
    save(fig, "examples", "tour_C.png")


# ===================================================================================================== D
def tour_d():
    b = bundle("D")
    ex = Ex(b, "D.1")
    fig, gs = layout("Datapath tour, scenario D: the self-tuning blind-spot predictor with the gate (example D.1, "
                     "lms_df)", "10 % impulses and dead pixels on fine texture; every signal is an output of "
                     "DE_blindspot_delayed.onnx (gated, D = 8), equal word for word to scen_de_top.v and scen_de.cpp")
    st = Strip(fig.add_subplot(gs[0, :]))
    src = st.box(5, 3.0, 7, 2.4, "frame\n(pass k)", "io")
    win = st.box(19, 3.0, 13, 3.5, "window generator\n5 x 5, blind spot\n4 row buffers", "front")
    eng = st.box(39, 3.0, 15, 3.5, "engine  lms_df\n24 taps, II = 1\nupdate delayed D = 8", "engine")
    err = st.box(39, 8.2, 12, 2.4, "ErrorSat\ne = d - y", "engine")
    gate = st.box(59, 8.2, 15, 2.6, "Gate\n|e| > max(4 s, t_min)", "gate")
    mux = st.box(78, 3.0, 11, 2.6, "mux\nflag ? y : pixel", "mux")
    out = st.box(93, 3.0, 8, 2.2, "output", "io")
    pix = st.box(19, 8.2, 9, 2.2, "pixel d\n(centred)", "io")
    st.wire([src["r"], win["l"]])
    st.wire([win["r"], eng["l"]], label="24 taps", lpos=0.45)
    st.wire([eng["t"], err["b"]], label="y", ldy=0.0, lpos=0.35)
    st.wire([pix["r"], err["l"]], label="d")
    st.wire([err["r"], gate["l"]], label="e")
    st.wire([(66.5, 8.2), (78, 8.2), mux["t"]], label="flag", lpos=0.5)
    st.wire([(46.5, 3.0), (72.5, 3.0)], label="y", lpos=0.5)
    st.wire([mux["r"], out["l"]])
    st.wire([(59, 6.9), (59, 5.2), (46.5, 5.2)], color=MUTED, ls="--")
    st.note(50, 5.8, "flag freezes the update", color=MUTED)
    st.wire([(93, 1.9), (93, 0.4), (5, 0.4), src["b"]], color=MUTED, ls="--")
    st.note(60, 0.95, "the next pass reads its window from this output", color=MUTED, ha="center")
    st.probe(27, 8.2, 1), st.probe(39, 5.6, 2), st.probe(51.5, 8.2, 3), st.probe(70.5, 8.2, 4),
    st.probe(87, 3.0, 5)
    frame(fig.add_subplot(gs[1, 0]), ex.inp("noisy") / Q, 1, "input pixels")
    frame(fig.add_subplot(gs[1, 1]), ex.probe("prediction_crop") / Q + np.median(ex.inp("noisy") / Q), 2,
          "prediction y (+ offset)")
    frame(fig.add_subplot(gs[1, 2]), ex.probe("flags_crop").astype(float), 4, "gate flags (last pass)", 0, 1,
          cmap="Greys")
    frame(fig.add_subplot(gs[1, 3]), b[f"{ex.g}/key/out_crop"] / Q, 5, "output")
    frame(fig.add_subplot(gs[1, 4]), ex.inp("clean_crop") / Q, 0, "clean texture (reference)")
    ax = fig.add_subplot(gs[2, 0:3])
    j = trace_axes(ax, ex, f"row {ex.row}: |e| against the gate threshold; flagged samples marked", lim=160)
    e = np.abs(ex.trace("error")) / Q
    thr = ex.trace("gate_threshold") / Q
    fl = ex.trace("flags").astype(bool)
    ax.plot(j, e, color=PC[2], lw=1.0, label="3 |e|")
    ax.plot(j, thr, color=PC[3], lw=1.8, label="gate threshold max((s >>> 8) << 2, t_min)")
    ax.plot(j[fl], e[fl], "o", ms=4.5, mfc="white", mec=RED, mew=1.2, label="4 flagged: y replaces the pixel")
    ax.set_ylabel("|e|")
    ax.legend(ncol=3, loc="upper left", fontsize=7.5)
    ax2 = fig.add_subplot(gs[2, 3])
    k = ex.probe("kernel") / float(1 << 20)
    n = k.shape[0]
    lim = np.abs(k).max()
    ax2.imshow(k, cmap="RdBu_r", vmin=-lim, vmax=lim)
    for a in range(n):
        for c in range(n):
            ax2.text(c, a, "blind" if (a == n // 2 and c == n // 2) else f"{k[a, c]:.3f}", ha="center", va="center",
                     fontsize=7, color="white" if abs(k[a, c]) > 0.55 * lim else INK)
    ax2.set_xticks([])
    ax2.set_yticks([])
    ax2.set_title("final weights in the 5 x 5 window", loc="left", fontsize=8.5)
    ax3 = fig.add_subplot(gs[2, 4])
    corr = ex.inp("corrupted") if f"{ex.g}/inputs/corrupted" in b.data else None
    flags_crop = ex.probe("flags_crop").astype(bool)
    if corr is not None:
        cr = corr                                                   # inp() returns the display crop
        big = cr & (np.abs(ex.inp("noisy") - ex.inp("clean_crop")) > 0.1 * Q)
        rates = [np.logical_and(flags_crop, big).sum() / max(big.sum(), 1),
                 np.logical_and(flags_crop, cr).sum() / max(cr.sum(), 1),
                 np.logical_and(flags_crop, ~cr).sum() / max((~cr).sum(), 1)]
        NUM["D"] = dict(example="D.1", crop_rows=[ex.rr.start, ex.rr.stop], crop_cols=[ex.cc.start, ex.cc.stop],
                        impulses=int(cr.sum()), impulses_off_by_more_than_0_1=int(big.sum()),
                        detection_off_by_more_than_0_1=round(float(rates[0]), 4), detection_all=round(float(rates[1]), 4),
                        false_alarm=round(float(rates[2]), 5),
                        kernel_sum=round(float(np.sum(ex.probe("kernel")) / (1 << 20)), 4))
        x = np.arange(3)
        ax3.bar(x, rates, color=[AQUA, BLUE, ORANGE], width=0.62)
        ax3.set_xticks(x, ["impulses\noff by > 0.1", "all\nimpulses", "clean\npixels"], fontsize=7.5)
        for xi, v in zip(x, rates):
            ax3.text(xi, v + 0.02, f"{100 * v:.1f} %" if v >= 0.01 else f"{100 * v:.2f} %", ha="center",
                     va="bottom", fontsize=8)
        ax3.set_ylim(0, 1.1)
        ax3.set_ylabel("flagged in the last pass")
        ax3.set_title("the gate in the crop", loc="left", fontsize=8.5)
        clean_axes(ax3)
    else:
        ax3.axis("off")
    save(fig, "examples", "tour_D.png")


# ===================================================================================================== E
def tour_e():
    b = bundle("E")
    ex = Ex(b, "E.1")
    fig, gs = layout("Datapath tour, scenario E: the two-dimensional line enhancer (example E.1, lms_df, 11 x 11 "
                     "window)", "periodic texture under heavy noise; every signal is an output of "
                     "DE_blindspot_delayed.onnx (D = 10), equal word for word to scen_de_top.v and scen_de.cpp")
    st = Strip(fig.add_subplot(gs[0, :]))
    src = st.box(6, 3.0, 8, 2.4, "frame\nQ12 - mean", "io")
    win = st.box(24, 3.0, 15, 3.5, "window generator\n11 x 11, blind spot 1 x 1\n10 row buffers", "front")
    eng = st.box(48, 3.0, 17, 3.5, "engine  lms_df\n120 taps, II = 1\nupdate delayed D = 10", "engine")
    err = st.box(48, 8.2, 12, 2.4, "ErrorSat\ne = d - y", "engine")
    pix = st.box(24, 8.2, 9, 2.2, "pixel d", "io")
    out = st.box(84, 3.0, 9, 2.2, "output y\n+ mean", "io")
    st.wire([src["r"], win["l"]])
    st.wire([win["r"], eng["l"]], label="120 taps", lpos=0.45)
    st.wire([eng["t"], err["b"]], label="y", ldy=0.0, lpos=0.35)
    st.wire([pix["r"], err["l"]], label="d")
    st.wire([eng["r"], out["l"]], label="y", lpos=0.4)
    st.wire([(54, 8.2), (62, 8.2), (62, 4.4), (56.5, 4.4)], color=MUTED, ls="--")
    st.note(63, 6.2, "e back to the update: the filter minimises\nE[e^2] = E[(x - y)^2] + sigma^2, and the blind "
            "spot\nkeeps the pixel's own noise out of y", color=MUTED)
    st.probe(14, 3.0, 1), st.probe(72, 3.0, 2), st.probe(54.2, 8.2, 3)
    mean = float(np.mean(b[f"{ex.g}/inputs/noisy"] / Q))
    frame(fig.add_subplot(gs[1, 0]), ex.inp("noisy") / Q, 1, "input pixels")
    frame(fig.add_subplot(gs[1, 1]), b[f"{ex.g}/key/out_crop"] / Q, 2, "output y + mean")
    frame(fig.add_subplot(gs[1, 2]), ex.probe("error_crop") / Q, 3, "error e = d - y (mostly noise)", -0.4, 0.4)
    frame(fig.add_subplot(gs[1, 3]), ex.inp("clean_crop") / Q, 0, "clean texture (reference)")
    resid = b[f"{ex.g}/key/out_crop"] / Q - ex.inp("clean_crop") / Q
    nz = ex.inp("noisy") / Q - ex.inp("clean_crop") / Q
    kk = ex.probe("kernel") / float(1 << 20)
    NUM["E"] = dict(example="E.1", psnr_crop_noisy=round(float(10 * np.log10(1 / np.mean(nz ** 2))), 2),
                    psnr_crop_output=round(float(10 * np.log10(1 / np.mean(resid ** 2))), 2),
                    kernel_sum=round(float(kk.sum()), 4), kernel_centre=float(kk[kk.shape[0] // 2, kk.shape[1] // 2]))
    frame(fig.add_subplot(gs[1, 4]), resid, 0, "output - clean", -0.2, 0.2)
    ax = fig.add_subplot(gs[2, 0:2])
    j = trace_axes(ax, ex, f"row {ex.row}: input, output and clean (first 120 pixels of the crop)", lim=120)
    ax.plot(j, ex.trace("noisy") / Q, color=PC[0], lw=0.9, alpha=0.8, label="1 input")
    ax.plot(j, ex.trace("out") / Q, color=PC[1], lw=1.6, label="2 output")
    ax.plot(j, ex.trace("clean") / Q, color=INK, lw=1.0, ls=":", label="clean")
    ax.set_ylabel("value")
    ax.legend(ncol=3, loc="upper left", fontsize=7.5)
    k = ex.probe("kernel") / float(1 << 20)
    n = k.shape[0]
    ax2 = fig.add_subplot(gs[2, 2])
    lim = np.abs(k).max()
    ax2.imshow(k, cmap="RdBu_r", vmin=-lim, vmax=lim, interpolation="nearest")
    ax2.add_patch(plt.Rectangle((n // 2 - 0.5, n // 2 - 0.5), 1, 1, fill=False, ec=INK, lw=1.2, hatch="xxx"))
    ax2.set_xticks([])
    ax2.set_yticks([])
    ax2.set_title("final weights, 11 x 11\n(hatched: the blind spot)", loc="left", fontsize=8.5)
    ax3 = fig.add_subplot(gs[2, 3])
    Fk = np.fft.fftshift(np.abs(np.fft.fft2(k, (64, 64))))
    ax3.imshow(Fk, cmap="Blues", extent=(-0.5, 0.5, 0.5, -0.5))
    ax3.set_title("|K(f)| of the kernel", loc="left", fontsize=8.5)
    ax3.set_xlabel("v (cycles/pixel)")
    ax3.set_ylabel("u (cycles/row)")
    ax4 = fig.add_subplot(gs[2, 4])
    cl = b[f"{ex.g}/inputs/clean_crop"] / Q
    Fc = np.fft.fftshift(np.abs(np.fft.fft2(cl - cl.mean(), (64, 64))))
    ax4.imshow(np.log1p(Fc), cmap="Blues", extent=(-0.5, 0.5, 0.5, -0.5))
    ax4.set_title("log |X(f)| of the clean texture", loc="left", fontsize=8.5)
    ax4.set_xlabel("v (cycles/pixel)")
    save(fig, "examples", "tour_E.png")


# ===================================================================================================== F
def tour_f():
    b = bundle("F")
    ex = Ex(b, "F.1")
    fig, gs = layout("Datapath tour, scenario F: two reference-sensor cancellers in series (example F.1)",
                     "row banding (optical-black reference) and readout telegraph noise (reference output) on a faint "
                     "field; every signal is an output of F_ob_dark_frame.onnx then F_reference_channel.onnx")
    st = Strip(fig.add_subplot(gs[0, :]))
    pin = st.box(5, 8.2, 7, 2.2, "pixel\nQ12", "io")
    ob = st.box(6, 3.0, 9, 2.4, "16 OB\ncolumns", "io")
    om_ = st.box(21, 3.0, 11, 2.6, "ObMean\nsum >>> 4", "front")
    w1 = st.box(37, 3.0, 13, 3.5, "x w_OB\n(trained on a dark\nframe, then frozen)", "engine")
    s1 = st.box(37, 8.2, 11, 2.4, "ErrorSat\npixel - w x_ob", "engine")
    rf = st.box(52, 3.0, 9, 2.4, "reference\noutput", "io")
    w2 = st.box(67, 3.0, 13, 3.5, "x w_ch\n(trained on a dark\nframe, then frozen)", "engine")
    s2 = st.box(67, 8.2, 11, 2.4, "ErrorSat\n- w ref", "engine")
    out = st.box(91, 8.2, 8, 2.2, "output", "io")
    st.wire([pin["r"], s1["l"]])
    st.wire([ob["r"], om_["l"]])
    st.wire([om_["r"], w1["l"]], label="x_ob", lpos=0.8)
    st.wire([w1["t"], s1["b"]], label="correction", ldy=0.0, lpos=0.4)
    st.wire([s1["r"], s2["l"]], label="after OB", lpos=0.28)
    st.wire([rf["r"], w2["l"]], label="ref")
    st.wire([w2["t"], s2["b"]], label="prediction", ldy=0.0, lpos=0.4)
    st.wire([s2["r"], out["l"]])
    st.note(76, 4.0, "top 1: scen_f_top, XSEL = 0 (OB)\ntop 2: scen_f_top, XSEL = 1 (channel)", color=MUTED)
    st.probe(27.4, 3.0, 1), st.probe(52.5, 8.2, 2), st.probe(67, 5.6, 3), st.probe(82, 8.2, 4)
    frame(fig.add_subplot(gs[1, 0]), ex.inp("noisy") / Q, 0, "input pixels", 0, 0.5)
    frame(fig.add_subplot(gs[1, 1]), ex.probe("after_ob_crop") / Q, 2, "after the OB canceller", 0, 0.5)
    frame(fig.add_subplot(gs[1, 2]), ex.probe("prediction_crop") / Q, 3, "channel prediction (telegraph)",
          -0.06, 0.06)
    frame(fig.add_subplot(gs[1, 3]), b[f"{ex.g}/key/out_crop"] / Q, 4, "output", 0, 0.5)
    frame(fig.add_subplot(gs[1, 4]), ex.inp("clean_crop") / Q, 0, "clean field (reference)", 0, 0.5)
    ax = fig.add_subplot(gs[2, 0:2])
    corr = ex.probe("ob_top_correction") / Q
    band = b[f"{ex.g}/inputs/banding_truth"] / Q
    rows = np.arange(len(band))
    ax.plot(rows, band, color=INK, lw=2.2, alpha=0.35, label="true row banding")
    ax.plot(rows, corr, color=PC[0], lw=1.0, label="1 correction w_OB x_ob of every row")
    ax.set_xlim(ex.rr.start, ex.rr.stop)
    ax.set_xlabel("row")
    ax.set_ylabel("value")
    ax.set_title("the OB reference: correction against the true banding, rows of the crop", loc="left", fontsize=9)
    ax.legend(fontsize=7.5, loc="upper left")
    clean_axes(ax)
    ax2 = fig.add_subplot(gs[2, 2:4])
    j = trace_axes(ax2, ex, f"row {ex.row}: telegraph noise and the channel's prediction (120 pixels)", lim=120)
    tel = b[f"{ex.g}/inputs/telegraph_truth_crop"][ex.row - ex.rr.start] / Q
    jj = np.arange(ex.cc.start, ex.cc.stop)
    ax2.plot(jj, tel, color=INK, lw=2.2, alpha=0.35, label="true telegraph noise")
    ax2.plot(j, ex.trace("prediction") / Q, color=PC[2], lw=1.1, label="3 prediction w_ch ref")
    ax2.set_ylabel("value")
    ax2.legend(fontsize=7.5, loc="upper left")
    ax3 = fig.add_subplot(gs[2, 4])
    wtr = ex.probe("ob_top_weights_rows") / float(1 << 20)          # (passes, H)
    ax3.plot(np.arange(wtr.size), wtr.ravel(), color=PC[0], lw=1.4, label="w_OB during training")
    wq = 0.03 ** 2 / (0.03 ** 2 + (0.01 / 4) ** 2)
    ax3.axhline(wq, color=PC[0], ls="--", lw=0.9, label=f"Wiener {wq:.3f}")
    S2 = int(b.attrs[f"{ex.g}/configs/OB_channel"]["param_Sc"])
    A2 = int(ex.probe("accumulators")[0])
    w2v = (A2 >> (4 + S2)) / float(1 << 20)
    wc = 0.8 * 0.03 ** 2 / (0.64 * 0.03 ** 2 + 0.01 ** 2)
    ax3.axhline(w2v, color=PC[2], lw=1.4, label=f"w_ch trained {w2v:.3f}")
    ax3.axhline(wc, color=PC[2], ls="--", lw=0.9, label=f"Wiener {wc:.3f}")
    after = ex.probe("after_ob_crop") / Q - ex.inp("clean_crop") / Q
    before = ex.inp("noisy") / Q - ex.inp("clean_crop") / Q
    NUM["F"] = dict(example="F.1", w_ob_trained=round(float(wtr.ravel()[-1]), 4), w_ob_wiener=round(wq, 4),
                    w_ch_trained=round(float(w2v), 4), w_ch_wiener=round(wc, 4),
                    banding_rms_before=round(float(np.std(before.mean(axis=1))), 5),
                    banding_rms_after_ob=round(float(np.std(after.mean(axis=1))), 5))
    ax3.set_xlabel("training step (row ends, 3 passes)")
    ax3.set_title("the two weights", loc="left", fontsize=8.5)
    ax3.legend(fontsize=7, loc="lower right")
    clean_axes(ax3)
    save(fig, "examples", "tour_F.png")


TOURS = {"A": tour_a, "B": tour_b, "C": tour_c, "D": tour_d, "E": tour_e, "F": tour_f}

if __name__ == "__main__":
    import json
    sel = [a.upper() for a in sys.argv[1:]] or list(TOURS)
    out = REPO / "results" / "tours.json"
    if out.exists():
        NUM.update(json.loads(out.read_text()))
    for X in sel:
        TOURS[X]()
    out.write_text(json.dumps(dict(sorted(NUM.items())), indent=1))
    print("wrote results/tours.json")
