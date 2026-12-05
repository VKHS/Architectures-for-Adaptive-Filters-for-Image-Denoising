"""Timing and update visibility of the six engines, measured on the RTL (Icarus Verilog).

    python experiments/engine_timing.py            # simulate, check against the models, write h5 + figure
    python experiments/engine_timing.py --figure   # the figure from h5/engines_timing.h5 only

Every engine (L = 4 taps; P = 2 lanes for lms_folded) streams the same 40 samples, two blocks of 20, through
tb/tb_engine.v twice: as they are, and with an impulse of +1.5 added to the desired value of sample n0 = 8. The
testbench logs the clock cycle of every accepted sample and of every output. The two output streams agree up to
the first sample whose prediction sees the update that the impulse caused:

    exact LMS (lms_serial, lms_folded)        n0 + 1
    delayed LMS (lms_df, lms_systolic)        n0 + 1 + D,  D = ceil(log2 L) + 3 = 5 and L + 3 = 7
    block LMS (lms_rowblock, lms_da)          the first sample of the next block (20)

which is the algorithmic class of each architecture, read off the hardware itself. The bit-accurate models
(afarch.engines) must produce the same words in both runs. Writes h5/engines_timing.h5 (steps, inputs, accept and
output cycles, outputs of both runs, RTL and model) and figures/examples/engine_timing.png.
"""
import sys

import numpy as np

from common import REPO, save
from afarch import hdl, h5io
from afarch.engines import adaptation_delay, commit_delay, tree_levels
from afarch.fxp import Arith
from afarch.onnxmodels import AUTHOR, ORCID, AFFILIATION, REPOSITORY, VERSION
from afarch.plotstyle import BLUE, ORANGE, AQUA, RED, MUTED, INK2, clean_axes

sys.path.insert(0, str(REPO / "sim"))
from test_engines import ENGINE_ID, PIPELINED, model_outputs, expected_ii      # noqa: E402

ENGINES = ["serial", "folded", "df", "systolic", "rowblock", "da"]
CLASS = {"serial": "exact LMS", "folded": "exact LMS", "df": "delayed LMS", "systolic": "delayed LMS",
         "rowblock": "block LMS", "da": "block LMS"}
L, P, S, N, BLOCK, N0, KICK = 4, 2, 4, 40, 20, 8, 1.5
H5 = REPO / "h5" / "engines_timing.h5"


def steps_for(engine, ar, X, d):
    """Step stream of tb/tb_engine.v: samples, and for the pipelined engines the drains the scenario tops insert
    after a block (lms_rowblock: commit delay + 1) and at the end."""
    D = adaptation_delay(engine, L) if engine in ("df", "systolic") else 0
    Dc = commit_delay(engine, L)
    st = []
    for n in range(N):
        last = int((n + 1) % BLOCK == 0)
        st.append(dict(v=1, s=0, dr=0, a=1, last=last, d=int(d[n]), p=int(d[n]), x=X[n], xin=X[n]))
        if engine == "rowblock" and last:
            st += [dict(v=0, s=0, dr=1, a=0, last=0, d=0, p=0, x=np.zeros(L, np.int64), xin=np.zeros(L, np.int64))
                   for _ in range(Dc + 1)]
    if engine in PIPELINED:
        st += [dict(v=0, s=0, dr=1, a=0, last=0, d=0, p=0, x=np.zeros(L, np.int64), xin=np.zeros(L, np.int64))
               for _ in range(max(D, Dc) + L + 8)]
    return st


def simulate(engine, tag, steps, ar):
    stim = hdl.BUILD / f"timing_{tag}.stim"
    log = hdl.BUILD / f"timing_{tag}.log"
    hdl.BUILD.mkdir(exist_ok=True)
    hdl.write_steps(stim, [(s["v"], s["s"], s["dr"], s["a"], s["last"], s["d"], s["p"], s["xin"]) for s in steps],
                    ar.WD)
    params = dict(ENGINE=ENGINE_ID[engine], L=L, P=P, S=S, STIM=str(stim), LOG=str(log), TAIL=8 * L + 200)
    hdl.simulate("tb_engine", REPO / "tb" / "tb_engine.v", params, tag=f"timing_{tag}")
    return hdl.read_log(log)


def measure():
    ar = Arith(S=S)
    rng = np.random.default_rng(31)
    X = np.round(rng.standard_normal((N, L)) * 0.35 * (1 << ar.FD)).astype(np.int64)
    wtrue = np.array([0.5, -0.3, 0.2, 0.1])
    d = ar.code(X / (1 << ar.FD) @ wtrue + 0.02 * rng.standard_normal(N))
    dk = d.copy()
    dk[N0] = int(ar.code(ar.real(d[N0]) + KICK))
    res = {}
    for eng in ENGINES:
        r = {}
        for tag, dd in (("base", d), ("kick", dk)):
            st = steps_for(eng, ar, X, dd)
            acc, outs = simulate(eng, f"{eng}_{tag}", st, ar)
            mod = model_outputs(eng, ar, st, L, "e", False, 0)
            r[tag] = dict(acc=acc, out_cycle=outs[:, 0], o=outs[:, 1], y=outs[:, 2], e=outs[:, 3],
                          match=bool(np.array_equal(outs[:, 1:], mod)), model_y=mod[:, 1],
                          valid=np.array([s["v"] for s in st], np.int8), drain=np.array([s["dr"] for s in st],
                                                                                         np.int8),
                          last=np.array([s["last"] for s in st], np.int8))
        dy = r["kick"]["y"] - r["base"]["y"]
        after = np.nonzero(dy[N0 + 1:])[0]
        first = int(N0 + 1 + after[0]) if len(after) else -1
        D = adaptation_delay(eng, L) if CLASS[eng] == "delayed LMS" else 0
        expect = {"exact LMS": N0 + 1, "delayed LMS": N0 + 1 + D, "block LMS": BLOCK}[CLASS[eng]]
        lat = r["base"]["out_cycle"] - r["base"]["acc"]
        ii = np.diff(r["base"]["acc"][:BLOCK])
        res[eng] = dict(r=r, dy=dy, first=first, expect=expect, D=D, Dc=commit_delay(eng, L),
                        ii=int(np.median(ii)), ii_formula=expected_ii(eng, L, P), latency=int(np.median(lat)))
        print(f"{eng:9s} {CLASS[eng]:12s} II {res[eng]['ii']:3d} (formula {res[eng]['ii_formula']:3d})  latency "
              f"{res[eng]['latency']:3d}  update of sample {N0} first seen at sample {first} (expected {expect})  "
              f"RTL = model: {r['base']['match'] and r['kick']['match']}", flush=True)
    return dict(X=X, d=d, dk=dk, res=res)


def write_h5(m):
    with h5io.Writer(H5) as w:
        w.attrs("/", title="Timing and update visibility of the six LMS engines, measured on the RTL",
                author=AUTHOR, orcid=ORCID, affiliation=AFFILIATION, license="MIT", repository=REPOSITORY,
                version=VERSION, generator="experiments/engine_timing.py", testbench="tb/tb_engine.v",
                description=(
                    f"Every engine streams the same {N} samples (L = {L} taps, two blocks of {BLOCK}, step mu = "
                    f"2^-{S}) twice: base, and kick with +{KICK} added to the desired value of sample {N0}. "
                    "accept_cycle and out_cycle are the clock cycles the testbench logged; y, e are the RTL output "
                    "words (Q12); model_y the bit-accurate model's. dy = y(kick) - y(base) is zero up to the first "
                    "sample whose prediction sees the update made at sample n0."),
                L=L, P=P, S=S, samples=N, block=BLOCK, n0=N0, kick=KICK)
        w.dataset("/inputs/x", m["X"].astype(np.int16), units="Q12 codes", doc="tap vectors, one row per sample")
        w.dataset("/inputs/d_base", m["d"].astype(np.int16), units="Q12 codes", doc="desired values")
        w.dataset("/inputs/d_kick", m["dk"].astype(np.int16), units="Q12 codes",
                  doc=f"desired values with the impulse at sample {N0}")
        for eng, q in m["res"].items():
            g = f"/engines/{eng}"
            w.group(g, module=f"rtl/engines/lms_{eng}.v", ENGINE=ENGINE_ID[eng], algorithmic_class=CLASS[eng],
                    adaptation_delay_D=q["D"], commit_delay_Dc=q["Dc"], initiation_interval=q["ii"],
                    initiation_interval_formula=q["ii_formula"], latency_cycles=q["latency"],
                    first_sample_seeing_update=q["first"], expected_first_sample=q["expect"],
                    rtl_equals_model=bool(q["r"]["base"]["match"] and q["r"]["kick"]["match"]),
                    tree_levels=tree_levels(L))
            for tag in ("base", "kick"):
                r = q["r"][tag]
                w.dataset(f"{g}/{tag}/accept_cycle", r["acc"].astype(np.int32), units="clock cycles")
                w.dataset(f"{g}/{tag}/out_cycle", r["out_cycle"].astype(np.int32), units="clock cycles")
                w.dataset(f"{g}/{tag}/y", r["y"].astype(np.int16), units="Q12 codes", doc="RTL prediction")
                w.dataset(f"{g}/{tag}/e", r["e"].astype(np.int16), units="Q12 codes", doc="RTL error")
                w.dataset(f"{g}/{tag}/model_y", r["model_y"].astype(np.int16), units="Q12 codes")
                w.dataset(f"{g}/{tag}/step_valid", r["valid"].astype(bool))
                w.dataset(f"{g}/{tag}/step_drain", r["drain"].astype(bool))
                w.dataset(f"{g}/{tag}/step_last", r["last"].astype(bool))
            w.dataset(f"{g}/dy", q["dy"].astype(np.int16), units="Q12 codes", doc="y(kick) - y(base)")
    print("wrote", H5.relative_to(REPO))


def figure():
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    b = h5io.read(H5)
    n0 = int(b.attrs["/"]["n0"])
    block = int(b.attrs["/"]["block"])
    fig = plt.figure(figsize=(13.2, 12.6))
    gs = fig.add_gridspec(len(ENGINES), 2, width_ratios=[1.55, 1.0], hspace=0.6, wspace=0.16, top=0.925,
                          bottom=0.05, left=0.06, right=0.985)
    cyc = lambda v: f"{v} cycle" + ("" if int(v) == 1 else "s")  # noqa: E731
    ccls = {"exact LMS": BLUE, "delayed LMS": ORANGE, "block LMS": AQUA}
    for k, eng in enumerate(ENGINES):
        g = f"/engines/{eng}"
        at = b.attrs[g]
        acc, oc = b[f"{g}/base/accept_cycle"], b[f"{g}/base/out_cycle"]
        dy = b[f"{g}/dy"].astype(int)
        first = int(at["first_sample_seeing_update"])
        cls = str(at["algorithmic_class"])
        ax = fig.add_subplot(gs[k, 0])
        nshow = min(len(acc), 24)
        c0 = acc[0]
        for n in range(nshow):
            col = RED if n == n0 else (ccls[cls] if n == first else "0.72")
            ax.add_patch(Rectangle((acc[n] - c0, n - 0.36), max(oc[n] - acc[n], 0.6), 0.72, facecolor=col,
                                   edgecolor="none", alpha=0.95 if col != "0.72" else 0.8))
            ax.plot(acc[n] - c0, n, "|", color="k", ms=6, mew=1.2)
        ax.set_xlim(-1, (oc[nshow - 1] - c0) * 1.02 + 2)
        ax.set_ylim(nshow - 0.5, -0.8)
        ax.set_ylabel("sample")
        if k == len(ENGINES) - 1:
            ax.set_xlabel("clock cycle (from the first accepted sample)")
        ax.set_title(f"lms_{eng}  |  {cls}  |  II = {cyc(at['initiation_interval'])}, latency "
                     f"{cyc(at['latency_cycles'])}" + (f", D = {at['adaptation_delay_D']}" if at['adaptation_delay_D']
                                                       else ""), loc="left", fontsize=9.5)
        clean_axes(ax, grid_y=False, grid_x=True)
        ax2 = fig.add_subplot(gs[k, 1])
        n = np.arange(len(dy))
        ax2.axvspan(n0 - 0.5, n0 + 0.5, color=RED, alpha=0.18, lw=0)
        if cls == "block LMS":
            ax2.axvline(block - 0.5, color="0.4", lw=0.8, ls="--")
            ax2.text(block - 0.1, 0.04, "block end", transform=ax2.get_xaxis_transform(), fontsize=7.5,
                     color=MUTED, va="bottom")
        ml, sl, bl = ax2.stem(n, dy / 4096.0, basefmt=" ")
        plt.setp(ml, ms=3.2, color=ccls[cls])
        plt.setp(sl, lw=1.0, color=ccls[cls])
        ax2.axhline(0, color="0.5", lw=0.6)
        if first >= 0:
            ax2.annotate(f"first seen at sample {first}" + (f" = n0 + 1 + D" if cls == "delayed LMS" else
                                                            " = n0 + 1" if cls == "exact LMS" else " (next block)"),
                         xy=(first, dy[first] / 4096.0), xytext=(0.98, 0.84), textcoords="axes fraction",
                         ha="right", fontsize=8, arrowprops=dict(arrowstyle="->", color="0.25", lw=0.8))
        ax2.set_xlim(-0.8, len(dy) - 0.2)
        ax2.set_ylabel(r"$\Delta y$")
        clean_axes(ax2)
        if k == len(ENGINES) - 1:
            ax2.set_xlabel("sample n")
        ax2.set_title(f"y(kick) - y(base), impulse at n0 = {n0}", loc="left", fontsize=9.5)
    fig.suptitle("The six engines on the RTL (Icarus Verilog): when each sample is accepted and written (left), and "
                 "the first sample whose prediction sees the update of sample 8 (right)", fontsize=11.5, y=0.99)
    fig.text(0.5, 0.958, "bar: from the clock cycle a sample is accepted (tick) to the cycle its output is written;  "
             "red: the sample with the impulse in d;  coloured: the first sample that sees its update.  "
             "L = 4 taps, two blocks of 20 samples, mu = 2^-4", ha="center", fontsize=8.5, color=INK2)
    save(fig, "examples", "engine_timing.png")


def main(argv):
    if "--figure" not in argv:
        if not hdl.have_iverilog():
            print("iverilog not found")
            return 2
        m = measure()
        ok = all(q["r"]["base"]["match"] and q["r"]["kick"]["match"] and q["first"] == q["expect"]
                 for q in m["res"].values())
        write_h5(m)
        print("ALL AS EXPECTED" if ok else "UNEXPECTED")
    figure()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
