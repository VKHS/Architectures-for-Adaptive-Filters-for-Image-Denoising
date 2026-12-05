"""Design-space maps computed with the ONNX models: PSNR over the step exponent S and the adaptation delay D.

    python experiments/onnx_studies.py            # compute (about 8 minutes) and plot
    python experiments/onnx_studies.py --plot     # plot from results/onnx_stability_map.csv

The delayed-LMS models take S and D as inputs, so one model file sweeps the whole plane (D = 0 runs the exact-LMS
model). Three examples: A.2 (three plane waves, 6 taps, the display crop), C.1 (drifting stripes, 128 taps, rows
100-227) and E.2 (two-tone lattice, 9 x 9 window, 80 taps). Overlaid: the mean-stability bound of delayed LMS on the
largest eigenmode of the tap correlation, mu lambda_max < 2 sin(pi / (2 (2D + 1))), i.e. S > log2(lambda_max /
bound(D)), and the operating points of the examples: lms_serial (D = 0), lms_df (D = ceil(log2 L) + 3) and
lms_systolic (D = L + 3) at the step of experiments/example_defs.py. A cell whose weight view saturated (24 bits)
or whose accumulators left the 48-bit range of the hardware is marked diverged: there the hardware would wrap and
the map shows no PSNR.
"""
import sys
import time

import numpy as np

from common import REPO, write_csv, read_csv, save
from example_defs import c_steps, de_steps, c_tap_rows
from afarch import scenes, reference as ref, frontends as fe, onnxmodels as om
from afarch.cost import dlms_mu_bound
from afarch.engines import adaptation_delay
from afarch.fxp import Arith
from afarch.plotstyle import BLUE, ORANGE, AQUA, INK, INK2, MUTED, clean_axes, panel_label
from scipy.ndimage import gaussian_filter1d

WMAX = (1 << 23) - 1
AMAX = 1 << 47


def cases():
    """(name, scene part, kind, fixed parameters, S of the example, L, lambda_max, D grid, S grid)."""
    out = []
    s = scenes.camera_periodic()
    rr, cc = slice(60, 316), slice(140, 396)
    part = dict(clean=s["clean"][rr, cc], noisy=s["noisy"][rr, cc], freqs=s["freqs"])
    X = fe.plane_wave_taps(part["noisy"].shape, part["freqs"]) / 4096.0
    lam = float(np.linalg.eigvalsh(X.T @ X / len(X)).max())
    out.append(("A.2", part, "a", dict(passes=2, freqs=part["freqs"]), 12, 6, lam,
                [0, 1, 2, 4, 6, 9, 16, 32, 64, 128, 256], list(range(0, 17))))
    s = scenes.scene_c()
    S_c, _ = c_steps(s["noisy"])
    rr = slice(100, 228)
    part = dict(clean=s["clean"][rr], noisy=s["noisy"][rr])
    zc = part["noisy"] - part["noisy"].mean(axis=1, keepdims=True)
    hi = zc - gaussian_filter1d(zc, 4.0, axis=1, mode="reflect")
    Xc = np.concatenate([x for x in c_tap_rows(hi)])
    lam = float(np.linalg.eigvalsh(Xc.T @ Xc / len(Xc)).max())
    out.append(("C.1", part, "c", dict(L=128, delay=8), S_c, 128, lam,
                [0, 1, 2, 4, 10, 16, 32, 64, 131, 256], list(range(S_c - 8, S_c + 5))))
    s = scenes.lattice()
    S_e, _ = de_steps(s["noisy"], 4)
    z = s["noisy"] - s["noisy"].mean()
    Xe = fe.window_taps(z, 4, 0)
    lam = float(np.linalg.eigvalsh(Xe.T @ Xe / len(Xe)).max())
    out.append(("E.2", dict(clean=s["clean"], noisy=s["noisy"]), "de", dict(R=4, H=0, passes=2), S_e, 80, lam,
                [0, 1, 2, 4, 10, 16, 32, 64, 83, 128, 256], list(range(S_e - 8, S_e + 5))))
    return out


def run_cell(R, name, part, kind, fixed, S, D):
    ar = Arith(S=S)
    q = ar.code
    eng = "serial" if D == 0 else "df"
    model = om.model_for(kind, eng)
    if kind == "a":
        off = int(q(ar.real(q(part["noisy"])).mean()))
        f = om.feeds("a", q(part["noisy"]), engine=eng, S=S, off=off, D=D, **fixed)
        o = R.run(model, f)
        img = ar.real(o["image"])
    elif kind == "c":
        f = om.feeds("c", q(part["noisy"]), engine=eng, S=S, D=D, **fixed)
        o = R.run(model, f)
        img = ar.real(o["out"])
    else:
        f = om.feeds("de", q(part["noisy"]), engine=eng, S=S, off=int(q(part["noisy"].mean())), D=D, **fixed)
        o = R.run(model, f)
        img = ar.real(o["out"])
    w = o["weights_rows"]
    A = [v for k, v in o.items() if k == "accumulators" or k.startswith("A_")]
    diverged = bool(np.abs(w).max() >= WMAX or (A and np.abs(A[0]).max() >= AMAX))
    return ref.psnr(part["clean"], img), diverged


def compute(only=None):
    R = om.Runner(REPO / "onnx")
    rows = [r for r in read_csv("onnx_stability_map.csv") if only and r["example"] not in only] \
        if only and (REPO / "results" / "onnx_stability_map.csv").exists() else []
    for name, part, kind, fixed, S_ex, L, lam, Ds, Ss in cases():
        if only and name not in only:
            continue
        t0 = time.time()
        noisy = ref.psnr(part["clean"], part["noisy"])
        for D in Ds:
            for S in Ss:
                p, dv = run_cell(R, name, part, kind, fixed, S, D)
                rows.append(dict(example=name, D=D, S=S, psnr=round(p, 3), diverged=dv, S_example=S_ex, L=L,
                                 lambda_max=round(lam, 6), bound=round(dlms_mu_bound(D), 6),
                                 S_crit=round(float(np.log2(lam / dlms_mu_bound(D))), 3), psnr_noisy=round(noisy, 3)))
        print(f"{name}: {len(Ds) * len(Ss)} runs, {time.time() - t0:.0f} s, lambda_max {lam:.4f}", flush=True)
        order = ["A.2", "C.1", "E.2"]
        rows.sort(key=lambda r: (order.index(r["example"]), int(r["D"]), int(r["S"])))
        write_csv("onnx_stability_map.csv", rows)


def plot():
    import matplotlib.pyplot as plt
    from matplotlib.colors import Normalize
    rows = read_csv("onnx_stability_map.csv")
    exs = list(dict.fromkeys(r["example"] for r in rows))
    titles = {"A.2": "A.2  notch, 3 plane waves, L = 6", "C.1": "C.1  line enhancer, drifting stripes, L = 128",
              "E.2": "E.2  blind-spot predictor, lattice, L = 80"}
    fig = plt.figure(figsize=(15.5, 9.6))
    gs = fig.add_gridspec(2, len(exs), height_ratios=[1.35, 1.0], hspace=0.38, wspace=0.28, top=0.9, bottom=0.07,
                          left=0.05, right=0.98)
    for k, ex in enumerate(exs):
        rr = [r for r in rows if r["example"] == ex]
        Ds = sorted({int(r["D"]) for r in rr})
        Ss = sorted({int(r["S"]) for r in rr})
        L = int(rr[0]["L"])
        S_ex = int(rr[0]["S_example"])
        noisy = float(rr[0]["psnr_noisy"])
        P = np.full((len(Ss), len(Ds)), np.nan)
        dv = np.zeros_like(P, bool)
        for r in rr:
            i, j = Ss.index(int(r["S"])), Ds.index(int(r["D"]))
            P[i, j] = float(r["psnr"])
            dv[i, j] = r["diverged"] == "True"
        Pm = np.where(dv, np.nan, P)
        best = np.nanmax(Pm)
        ax = fig.add_subplot(gs[0, k])
        im = ax.imshow(Pm, origin="lower", aspect="auto", cmap="Blues", norm=Normalize(noisy, best),
                       extent=(-0.5, len(Ds) - 0.5, Ss[0] - 0.5, Ss[-1] + 0.5))
        for i, S in enumerate(Ss):
            for j in range(len(Ds)):
                if dv[i, j]:
                    ax.add_patch(plt.Rectangle((j - 0.5, S - 0.5), 1, 1, facecolor="#e6e5e0", edgecolor="#b5b3ab",
                                               hatch="////", lw=0.0))
        crit = [np.log2(float(rr[0]["lambda_max"]) / (2 * np.sin(np.pi / (2 * (2 * D + 1))))) for D in Ds]
        ax.plot(range(len(Ds)), crit, color=ORANGE, lw=1.8, ls="--", label="stability bound S > log2(lambda/b(D))")
        pts = [("serial", 0), ("df", adaptation_delay("df", L)), ("systolic", adaptation_delay("systolic", L))]
        for m, (lab, D) in enumerate(pts):
            j = int(np.argmin([abs(d - D) for d in Ds]))
            ax.plot(j, S_ex, marker="*", ms=13, color="#ffffff", mec=INK, mew=1.0, zorder=5)
            ax.annotate(f"lms_{lab}\nD = {D}", (j, S_ex), xytext=(5, 8 if m != 2 else -24),
                        textcoords="offset points", fontsize=7.5, color=INK, zorder=6,
                        bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.75))
        ax.set_xticks(range(len(Ds)), [str(d) for d in Ds], fontsize=7.5)
        ax.set_xlabel("adaptation delay D (samples)")
        ax.set_ylabel("step exponent S  (mu = 2^-S)")
        ax.set_ylim(Ss[0] - 0.5, Ss[-1] + 0.5)
        ax.set_title(titles.get(ex, ex), loc="left", fontsize=10)
        cb = fig.colorbar(im, ax=ax, fraction=0.045, pad=0.02)
        cb.set_label("PSNR (dB)", fontsize=8)
        cb.ax.tick_params(labelsize=7.5)
        if k == 0:
            ax.legend(loc="lower right", fontsize=7.5, frameon=True, facecolor="white", edgecolor="none")
        panel_label(ax, "abc"[k])
        ax2 = fig.add_subplot(gs[1, k])
        cols = {0: BLUE, adaptation_delay("df", L): AQUA, adaptation_delay("systolic", L): ORANGE}
        for D, col in cols.items():
            j = int(np.argmin([abs(d - D) for d in Ds]))
            y = np.where(dv[:, j], np.nan, P[:, j])
            ax2.plot(Ss, y, color=col, marker="o", ms=3.5, lw=1.8,
                     label=f"D = {Ds[j]}" + (" (exact)" if Ds[j] == 0 else ""))
        ax2.axhline(noisy, color=MUTED, lw=1.0, ls=":")
        ax2.text(Ss[0], noisy, " corrupted", fontsize=7.5, color=MUTED, va="bottom")
        ax2.axvline(S_ex, color=INK2, lw=0.8, ls="--")
        lo = np.nanmin(np.where(dv, np.nan, P))
        ax2.text(S_ex, lo, f" S of the example = {S_ex}", fontsize=7.5, color=INK2, va="bottom")
        ax2.set_xlabel("step exponent S")
        ax2.set_ylabel("PSNR (dB)")
        ax2.legend(fontsize=7.5, loc="lower center")
        clean_axes(ax2)
        panel_label(ax2, "def"[k])
    fig.suptitle("Design-space maps from the ONNX models: PSNR over the step size and the adaptation delay "
                 "(delayed-LMS model; D = 0 is the exact model)", fontsize=12, y=0.985)
    fig.text(0.5, 0.945, "hatched: the weight view saturated or the accumulators left the 48-bit range (diverged);  "
             "dashed orange: mean-stability bound of delayed LMS on lambda_max of the taps;  stars: the engines at "
             "the step of the example", ha="center", fontsize=8.5, color=INK2)
    save(fig, "examples", "onnx_stability_map.png")


if __name__ == "__main__":
    sel = [a.upper() for a in sys.argv[1:] if not a.startswith("--")]
    if "--plot" not in sys.argv:
        compute(sel or None)
    plot()
