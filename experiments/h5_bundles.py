"""HDF5 bundles of the six scenarios (h5/): test vectors, the outputs of four implementations, internal probes.

    python experiments/h5_bundles.py --rtl        # run one RTL configuration of every example (build/h5cache)
    python experiments/h5_bundles.py              # build h5/*.h5 (ONNX, HLS and smoke runs; RTL from the cache)
    python experiments/h5_bundles.py --check      # read every bundle back, re-run the ONNX models on the stored
                                                  # inputs and compare the digests (what the CI does)
    python experiments/h5_bundles.py --tree D     # print the layout of one bundle

One file per scenario (A_notch.h5, B_bias.h5, C_canceller.h5, D_blindspot_gated.h5, E_line_enhancer_2d.h5,
F_reference_sensor.h5), every group and dataset described by its attributes:

    /                          title, scenario, author, orcid, affiliation, license, repository, version, layout,
                               fixed_point, implementations, onnx_models, hardware_tops, python_model, digest rule
    /smoke/<case>              a smoke-test case of smoke/smoke.py (a small crop, all four implementations)
        inputs/<name>          the input words and parameters of its ONNX model (Q12 codes as int16)
        golden                 the output words of the bit-accurate model (afarch)
        rtl  hls  onnx         the output words of the Verilog top (Icarus), the HLS C++ top (g++), the ONNX model
        probes/<name>          every probe output of the ONNX model
    /examples/<id>             an application example of experiments/example_defs.py (512 x 512 frames)
        inputs/noisy           the frame the tops receive (Q12 codes, full frame), with ob / dark / ref ... for F
        inputs/clean_crop      the clean image in the display crop (Q12 codes); scores are attributes
        configs/<label>        attributes of every configuration: class, engine, parameters, ONNX model, SHA-256 of
                               its full-frame output words, PSNR and SSIM, and the records of results/examples_hw.csv
        key/                   the configuration of the example figure: output and probes in the display crop, one
                               full row of every signal (trace/), weight trajectories, final weights, kernel, and
                               the SHA-256 of its full-frame words
        key/onnx_inputs/<name> the scalar and vector inputs of its ONNX model (onnx_inputs_2: the second top of F.1);
                               the frames are inputs/<name>, pixels being inputs/noisy (for F.1's second top, the
                               output of the first), so the key configuration re-runs from the bundle alone
        rtl/                   the output words of one configuration on its RTL region, with the model's words
        hls                    attributes: the HLS C++ top on the full frame (SHA-256, equal to the model's)

The digest of a configuration is sha256(words.astype("<i2").tobytes()), words being the top's output words in raster
order with the columns the top writes (B: output, bias; D/E: pixel, gate flag; F.1's chain: both tops in series):
an implementation is word-for-word right when its digest equals the stored one.
"""
import hashlib
import sys
import time

import numpy as np

from common import REPO, read_csv
from example_defs import build as build_examples, run, run_onnx, onnx_outputs, onnx_words, score
from examples_hw import subscene, region
from afarch import h5io, hdl, onnxmodels as om
from afarch.fxp import Arith
from afarch.onnxmodels import AUTHOR, ORCID, AFFILIATION, REPOSITORY, VERSION, FIXED_POINT

sys.path.insert(0, str(REPO / "smoke"))
import smoke  # noqa: E402

H5DIR = REPO / "h5"
CACHE = hdl.BUILD / "h5cache"
FILES = {"A": "A_notch.h5", "B": "B_bias.h5", "C": "C_canceller.h5", "D": "D_blindspot_gated.h5",
         "E": "E_line_enhancer_2d.h5", "F": "F_reference_sensor.h5"}
TITLES = {"A": "adaptive notch with synthetic references", "B": "bias (drift) canceller",
          "C": "periodic interference without a reference", "D": "self-tuning blind-spot predictor",
          "E": "two-dimensional adaptive line enhancer", "F": "reference-sensor canceller"}
TOPS = {"A": "rtl/scenarios/scen_a_top.v; hls/src/scen_a.cpp", "B": "rtl/scenarios/scen_b_top.v; hls/src/scen_b.cpp",
        "C": "rtl/scenarios/scen_c_top.v; hls/src/scen_c.cpp", "D": "rtl/scenarios/scen_de_top.v; hls/src/scen_de.cpp",
        "E": "rtl/scenarios/scen_de_top.v; hls/src/scen_de.cpp", "F": "rtl/scenarios/scen_f_top.v; hls/src/scen_f.cpp"}
MODELS = {"A": ["A_notch_exact", "A_notch_delayed"], "B": ["B_bias"],
          "C": ["C_canceller_exact", "C_canceller_delayed", "C_canceller_block"],
          "D": ["DE_blindspot_exact", "DE_blindspot_delayed", "DE_blindspot_block"],
          "E": ["DE_blindspot_exact", "DE_blindspot_delayed", "DE_blindspot_block"],
          "F": ["F_ob_dark_frame", "F_ob_online", "F_reference_channel"]}
PYMODEL = {"A": "afarch.scenarios.scenario_a", "B": "afarch.scenarios.scenario_b", "C": "afarch.scenarios.scenario_c",
           "D": "afarch.scenarios.scenario_de", "E": "afarch.scenarios.scenario_de",
           "F": "afarch.scenarios.scenario_f_row / scenario_f_online / scenario_f_channel"}
# RTL regions of the bundles: the region of results/examples_hw.csv, smaller for the slow 120- and 80-tap tiles
RTL_REGION = {"E.1": (slice(160, 208), slice(160, 208)), "E.2": (slice(48, 112), slice(48, 112))}
DIGEST_RULE = ("sha256(words.astype('<i2').tobytes()); words = the output words of the top in raster order, with the "
               "columns the top writes (B: output, bias; D/E: pixel, gate flag; F.1: the OB top then the channel top)")


def digest(words):
    return hashlib.sha256(np.ascontiguousarray(np.asarray(words, np.int64).astype("<i2")).tobytes()).hexdigest()


PROBE_MAX = 256


def probe_crop(crop, H, W, n=PROBE_MAX):
    """The display crop of an example, cut to its central n x n part when larger (keeps the bundles small)."""
    out = []
    for sl, size in zip(crop, (H, W)):
        a, b, _ = sl.indices(size)
        if b - a > n:
            a = a + (b - a - n) // 2
            b = a + n
        out.append(slice(a, b))
    return tuple(out)


def key_config(e):
    return [c for c in e.configs if c.key][0]


def rtl_config(e):
    """The configuration whose RTL output goes into the bundle: the key one if it runs through the RTL, else the
    fastest configuration marked rtl in example_defs."""
    rtl = [c for c in e.configs if c.rtl]
    if not rtl:
        return None
    k = [c for c in rtl if c.key]
    if k:
        return k[0]
    order = {"serial": 0, "folded": 1, "df": 2, "systolic": 3}
    return min(rtl, key=lambda c: order.get(c.kw.get("engine", ""), 9))


def slug(label):
    return label.split(" (")[0].replace(", ", "_").replace(" + ", "_").replace(" ", "_")


# ===================================================================================================== RTL stage
def stage_rtl(sel):
    CACHE.mkdir(parents=True, exist_ok=True)
    exs = build_examples()
    for eid in sel:
        e = exs[eid]
        c = rtl_config(e)
        out = CACHE / f"{eid.replace('.', '_')}_rtl.npz"
        if c is None or out.exists():
            continue
        s = e.scene()
        rows, cols = RTL_REGION.get(eid, (e.rtl_rows, e.rtl_cols))
        part = s if (rows, cols) == (slice(None), slice(None)) else subscene(s, rows, cols)
        t0 = time.time()
        _, raw_r = run(e, part, c, "rtl")
        t1 = time.time()
        _, raw_m = run(e, part, c, "model")
        H, W = s["clean"].shape
        r0, r1, _ = rows.indices(H)
        c0, c1, _ = cols.indices(W)
        np.savez(out, rtl=np.asarray(raw_r, np.int64), model=np.asarray(raw_m, np.int64), label=c.label,
                 rows=(r0, r1), cols=(c0, c1), seconds=t1 - t0, region=region(e, rows, cols, H, W))
        print(f"{eid} {c.label}: RTL {t1 - t0:.0f} s, equal to the model: "
              f"{np.array_equal(np.asarray(raw_r, np.int64), np.asarray(raw_m, np.int64))}", flush=True)


# ================================================================================================= smoke cases
def smoke_runs(case, runner):
    """golden / rtl / hls / onnx words and the ONNX probes of a smoke case (RTL and HLS cached)."""
    out = CACHE / f"smoke_{case['name']}.npz"
    if out.exists():
        z = np.load(out)
        rtl, hls = z["rtl"], z["hls"]
    else:
        rtl = np.asarray(case["run"]("rtl"), np.int64) if hdl.have_iverilog() else np.zeros(0, np.int64)
        hls = np.asarray(case["run"]("hls"), np.int64)
        CACHE.mkdir(parents=True, exist_ok=True)
        np.savez(out, rtl=rtl, hls=hls)
    o = runner.run(case["onnx_model"], case["onnx_feeds"])
    return rtl, hls, o


def write_smoke(w, X, runner):
    for case in smoke.CASES[X]():
        g = f"/smoke/{case['name']}"
        rtl, hls, o = smoke_runs(case, runner)
        words = case["onnx_words"](o)
        golden = np.asarray(case["golden"], np.int64)
        og = np.asarray(case.get("onnx_golden", golden), np.int64)
        res = dict(rtl=bool(rtl.size and np.array_equal(rtl.reshape(golden.shape), golden)),
                   hls=bool(np.array_equal(hls.reshape(golden.shape), golden)),
                   onnx=bool(np.array_equal(np.asarray(words, np.int64).reshape(og.shape), og)))
        w.group(g, description=case["what"], engine=case["engine"], onnx_model=case["onnx_model"],
                output_words=int(len(golden)), rtl_equals_model=res["rtl"], hls_equals_model=res["hls"],
                onnx_equals_model=res["onnx"], digest_golden=digest(golden),
                note="F: the RTL and HLS words cover every frame of the sequence; the ONNX model returns the "
                     "corrected (last) frame" if X == "F" else None)
        for k, v in case["onnx_feeds"].items():
            w.dataset(f"{g}/inputs/{k}", v, units="Q12 codes" if np.asarray(v).ndim >= 1 else "parameter")
        w.dataset(f"{g}/golden", golden.astype(np.int16), doc="output words of the bit-accurate model")
        if rtl.size:
            w.dataset(f"{g}/rtl", rtl.reshape(golden.shape).astype(np.int16), doc="output words of the Verilog top")
        w.dataset(f"{g}/hls", hls.reshape(golden.shape).astype(np.int16), doc="output words of the HLS C++ top")
        w.dataset(f"{g}/onnx", np.asarray(words, np.int64).astype(np.int16), doc="output words of the ONNX model")
        for k, v in o.items():
            w.dataset(f"{g}/probes/{k}", v, doc=f"ONNX output {k}")
        print(f"  smoke {case['name']:16s} rtl {res['rtl']} hls {res['hls']} onnx {res['onnx']}", flush=True)


# ===================================================================================================== examples
SKIP_2D = {"notch_out", "image", "out"}


def write_example(w, e, runner, scores, hwrec):
    g = f"/examples/{e.id}"
    s = e.scene()
    H, W = s["clean"].shape
    q = Arith().code
    rr, cc = probe_crop(e.crop, H, W)
    kc = key_config(e)
    trow = (rr.start + rr.stop) // 2
    w.group(g, title=e.title, scene=(e.scene.__doc__ or "").strip().replace("\n    ", " "), frame=f"{W} x {H}",
            crop_rows=[rr.start, rr.stop], crop_cols=[cc.start, cc.stop], key_configuration=kc.label,
            trace_row=int(trow), psnr_noisy=scores.get(("noisy", e.id)), ssim_noisy=scores.get(("noisy_ssim", e.id)))
    # ------------------------------------------------------------------------------------------------- inputs
    w.dataset(f"{g}/inputs/noisy", q(s["noisy"]).astype(np.int16), units="Q12 codes",
              doc="the frame the tops receive, raster order")
    w.dataset(f"{g}/inputs/clean_crop", q(s["clean"])[rr, cc].astype(np.int16), units="Q12 codes",
              doc="the clean image in the display crop")
    for k in ("ob", "dark", "dark_ob", "ref", "dark_ref"):
        if k in s:
            w.dataset(f"{g}/inputs/{k}", q(s[k]).astype(np.int16), units="Q12 codes")
    if "freqs" in s:
        w.dataset(f"{g}/inputs/freqs", np.asarray(s["freqs"], float), units="cycles per row, cycles per pixel",
                  doc="(u_k, v_k) of every harmonic")
    if "corrupted" in s:
        w.dataset(f"{g}/inputs/corrupted", np.asarray(s["corrupted"], bool), doc="pixels hit by an impulse")
    if "bias" in s:
        b = np.broadcast_to(s["bias"], (H, W)) if np.ndim(s["bias"]) == 2 else s["bias"]
        w.dataset(f"{g}/inputs/bias_truth_crop", q(b)[rr, cc].astype(np.int16), units="Q12 codes",
                  doc="the true offset and wander, display crop")
    if "banding" in s:
        w.dataset(f"{g}/inputs/banding_truth", q(s["banding"]).astype(np.int16), units="Q12 codes",
                  doc="the true row banding")
    if "telegraph" in s:
        w.dataset(f"{g}/inputs/telegraph_truth_crop", q(s["telegraph"])[rr, cc].astype(np.int16), units="Q12 codes")
    # ------------------------------------------------------------------------------------------------ configs
    raws = {}
    for c in e.configs:
        img, raw = run_onnx(e, s, c)
        raws[c.label] = raw
        p, ss = score(e, s["clean"], img)
        rec = {r["impl"]: r for r in hwrec if r["example"] == e.id and r["config"] == c.label}
        attrs = dict(label=c.label, algorithmic_class=c.cls, kind=c.kind, key=bool(c.key),
                     onnx_model=" + ".join(st[0] for st in onnx_outputs_names(c)),
                     output_words=int(len(raw)), sha256=digest(raw), psnr=round(p, 3), ssim=round(ss, 4))
        for k, v in c.kw.items():
            attrs[f"param_{k}"] = v if not isinstance(v, bool) else bool(v)
        for impl, tag in (("HLS C++", "hls"), ("RTL", "rtl"), ("ONNX Runtime", "onnx")):
            if impl in rec:
                attrs[f"{tag}_equals_model"] = rec[impl]["match"] == "True"
                attrs[f"{tag}_region"] = rec[impl]["region"]
                attrs[f"{tag}_words"] = int(rec[impl]["words"])
        w.group(f"{g}/configs/{slug(c.label)}", **attrs)
    # ---------------------------------------------------------------------------------------------------- key
    st = onnx_outputs(s, kc)
    o = st[-1][2]
    k = f"{g}/key"
    w.group(k, label=kc.label, algorithmic_class=kc.cls, onnx_model=" + ".join(x[0] for x in st),
            trace_row=int(trow), sha256=digest(raws[kc.label]), output_words=int(len(raws[kc.label])),
            description="the configuration of the example figure: ONNX outputs (equal to the model's) in the display "
            "crop, one full row of every signal (trace/), weight trajectories; onnx_inputs/ re-runs it")
    for i, (name, f, _) in enumerate(st):
        sub = f"{k}/onnx_inputs" + ("" if i == 0 else f"_{i + 1}")
        frames = ["pixels = " + ("inputs/noisy" if i == 0 else "the output 'out' of the first model")]
        frames += [f"{n} = inputs/{n}" for n, v in f.items() if n != "pixels" and np.ndim(v) >= 2]
        w.group(sub, onnx_model=name, frames="; ".join(frames),
                description="the scalar and vector inputs of the model; the frames are datasets of inputs/")
        for n, v in f.items():
            if n != "pixels" and np.ndim(v) < 2:
                w.dataset(f"{sub}/{n}", np.asarray(v), doc=f"input {n} of {name}.onnx")
    main = o["image"] if kc.kind == "a" else o["out"]
    w.dataset(f"{k}/out_crop", main[rr, cc].astype(np.int16), units="Q12 codes", doc="output in the display crop")
    w.dataset(f"{k}/trace/noisy", q(s["noisy"])[trow].astype(np.int16), units="Q12 codes")
    w.dataset(f"{k}/trace/clean", q(s["clean"])[trow].astype(np.int16), units="Q12 codes")
    w.dataset(f"{k}/trace/out", main[trow].astype(np.int16), units="Q12 codes")
    if kc.kind == "f_ob_channel":
        w.dataset(f"{k}/trace/after_ob", st[0][2]["out"][trow].astype(np.int16), units="Q12 codes",
                  doc="after the first (OB) top")
        w.dataset(f"{k}/probes/after_ob_crop", st[0][2]["out"][rr, cc].astype(np.int16), units="Q12 codes",
                  doc="after the first (OB) top, display crop")
        for nm, v in st[0][2].items():
            if np.ndim(v) <= 2 and np.shape(v) != (H, W):
                w.dataset(f"{k}/probes/ob_top_{nm}", v, doc=f"ONNX output {nm} of the OB top")
    for nm, v in o.items():
        v = np.asarray(v)
        if nm in SKIP_2D:
            continue
        if v.ndim == 2 and v.shape == (H, W):
            w.dataset(f"{k}/probes/{nm}_crop", v[rr, cc], doc=f"ONNX output {nm}, display crop")
            w.dataset(f"{k}/trace/{nm}", v[trow], doc=f"ONNX output {nm}, row {trow}")
        elif v.ndim == 3 and v.shape[:2] == (H, W):
            w.dataset(f"{k}/probes/{nm}_crop", v[rr, cc], doc=f"ONNX output {nm}, display crop")
            w.dataset(f"{k}/trace/{nm}", v[trow], doc=f"ONNX output {nm}, row {trow}")
        else:
            w.dataset(f"{k}/probes/{nm}", v, doc=f"ONNX output {nm}")
    # ---------------------------------------------------------------------------------------------- RTL / HLS
    cache = CACHE / f"{e.id.replace('.', '_')}_rtl.npz"
    if cache.exists():
        z = np.load(cache)
        (r0, r1), (c0, c1) = z["rows"], z["cols"]
        hh, ww = r1 - r0, c1 - c0
        rw, mw = z["rtl"], z["model"]
        w.group(f"{g}/rtl", configuration=str(z["label"]), region=str(z["region"]), rows=[int(r0), int(r1)],
                cols=[int(c0), int(c1)], simulator="Icarus Verilog", seconds=round(float(z["seconds"]), 1),
                rtl_equals_model=bool(np.array_equal(rw, mw)), rtl_sha256=digest(rw), model_sha256=digest(mw),
                output_words=int(len(rw)),
                description="output words of the Verilog top on the region (last pass for A and D/E); small regions "
                            "are stored whole, large ones as SHA-256 digests and their part in the display crop")
        if len(rw) <= 65536:
            w.dataset(f"{g}/rtl/words", rw.astype(np.int16), doc="RTL output words of the region, raster order")
        else:
            last = rw[-hh * ww:]                          # F.1: the second top of the chain
            grid = last.reshape((hh, ww) + last.shape[1:])
            a0, a1 = max(rr.start, r0), min(rr.stop, r1)
            b0, b1 = max(cc.start, c0), min(cc.stop, c1)
            w.dataset(f"{g}/rtl/words_crop", grid[a0 - r0:a1 - r0, b0 - c0:b1 - c0].astype(np.int16),
                      doc=f"RTL output words, rows {a0}-{a1 - 1}, columns {b0}-{b1 - 1}")
            w.attrs(f"{g}/rtl", crop_rows=[int(a0), int(a1)], crop_cols=[int(b0), int(b1)])
    hls_cache = CACHE / f"{e.id.replace('.', '_')}_hls.npz"
    if hls_cache.exists():
        hraw = np.load(hls_cache)["hls"]
    else:
        _, hraw = run(e, s, kc, "hls")
        np.savez(hls_cache, hls=np.asarray(hraw, np.int64))
    w.attrs(g, hls_configuration=kc.label, hls_sha256=digest(hraw),
            hls_equals_model=bool(np.array_equal(np.asarray(hraw, np.int64), raws[kc.label])))
    print(f"  example {e.id}: {len(e.configs)} configuration{'s' if len(e.configs) != 1 else ''}, key {kc.label}", flush=True)


def onnx_outputs_names(c):
    from afarch.onnxmodels import model_for
    if c.kind == "f_ob_channel":
        return [("F_ob_dark_frame",), ("F_reference_channel",)]
    return [(model_for(c.kind, c.kw.get("engine")),)]


def load_scores():
    out = {}
    for r in read_csv("examples.csv"):
        if r["method"] == "corrupted":
            out[("noisy", r["example"])] = float(r["psnr"])
            out[("noisy_ssim", r["example"])] = float(r["ssim"])
    return out


def stage_build(scen):
    CACHE.mkdir(parents=True, exist_ok=True)
    runner = om.Runner(REPO / "onnx")
    exs = build_examples()
    scores = load_scores()
    hwrec = read_csv("examples_hw.csv")
    for X in scen:
        path = H5DIR / FILES[X]
        t0 = time.time()
        print(f"{path.name}", flush=True)
        with h5io.Writer(path) as w:
            w.attrs("/", title=f"Scenario {X}: {TITLES[X]}: test vectors, the outputs of four implementations and "
                    "internal probes", scenario=X, author=AUTHOR, orcid=ORCID, affiliation=AFFILIATION,
                    license="MIT", repository=REPOSITORY, version=VERSION, generator="experiments/h5_bundles.py",
                    implementations=["bit-accurate model (afarch)", "ONNX model (onnx/, onnxruntime)",
                                     "HLS C++ top (hls/, g++ C simulation)", "Verilog top (rtl/, Icarus Verilog)"],
                    onnx_models=MODELS[X], hardware_tops=TOPS[X], python_model=PYMODEL[X], fixed_point=FIXED_POINT,
                    digest_rule=DIGEST_RULE, layout=__doc__.split("\n\n")[1].strip(),
                    documentation=f"{REPOSITORY}/blob/main/docs/08-onnx-and-hdf5.md")
            write_smoke(w, X, runner)
            for eid in [k for k in exs if k[0] == X]:
                write_example(w, exs[eid], runner, scores, hwrec)
        print(f"wrote h5/{path.name} ({path.stat().st_size / 1e6:.2f} MB, {w.backend}, {time.time() - t0:.0f} s)",
              flush=True)


# ===================================================================================================== checks
def stage_check(scen, rerun=True):
    """Read every bundle back: the four implementations agree on every smoke case, the stored digests match the
    stored words, and (rerun) the ONNX models reproduce the golden words and the key digests from the inputs."""
    runner = om.Runner(REPO / "onnx") if rerun else None
    allok = True
    for X in scen:
        b = h5io.read(H5DIR / FILES[X])
        ok = True
        for case in b.groups("/smoke"):
            g = f"/smoke/{case}"
            gold = b[f"{g}/golden"]
            a = b.attrs[g]
            ok &= digest(gold) == a["digest_golden"]
            ok &= bool(a["hls_equals_model"]) and bool(a["onnx_equals_model"]) and np.array_equal(b[f"{g}/hls"], gold)
            if f"{g}/rtl" in b.data:
                ok &= np.array_equal(b[f"{g}/rtl"], gold) and bool(a["rtl_equals_model"])
            if rerun:
                pre = f"{g}/inputs/"
                feeds = {p[len(pre):]: np.asarray(v) for p, v in b.data.items() if p.startswith(pre)}
                o = runner.run(str(a["onnx_model"]), feeds)
                ok &= np.array_equal(_words(str(a["onnx_model"]), o), b[f"{g}/onnx"].astype(np.int64))
        for ex in b.groups("/examples"):
            g = f"/examples/{ex}"
            for cfg in b.groups(f"{g}/configs"):
                a = b.attrs[f"{g}/configs/{cfg}"]
                for tag in ("hls", "rtl", "onnx"):
                    if f"{tag}_equals_model" in a:
                        ok &= bool(a[f"{tag}_equals_model"])
            if f"{g}/rtl" in b.attrs and "rtl_sha256" in b.attrs[f"{g}/rtl"]:
                a = b.attrs[f"{g}/rtl"]
                ok &= bool(a["rtl_equals_model"]) and a["rtl_sha256"] == a["model_sha256"]
                if f"{g}/rtl/words" in b.data:
                    ok &= digest(b[f"{g}/rtl/words"]) == a["rtl_sha256"]
            ok &= bool(b.attrs[g]["hls_equals_model"])
            if rerun:
                same = digest(key_words(b, g, runner)) == b.attrs[f"{g}/key"]["sha256"]
                ok &= same and b.attrs[f"{g}/key"]["sha256"] == b.attrs[g]["hls_sha256"]
                print(f"  {ex}: key configuration re-run from the bundle, digest {'equal' if same else 'DIFFERENT'}",
                      flush=True)
        print(f"{FILES[X]:24s} {'OK' if ok else 'FAILED'}  ({b.backend})", flush=True)
        allok &= ok
    print("ALL BUNDLES OK" if allok else "BUNDLE CHECK FAILED")
    return 0 if allok else 1


def key_words(b, g, runner):
    """The full-frame output words of the key configuration of example g, from the bundle alone: the inputs of
    key/onnx_inputs (and onnx_inputs_2), the frames of inputs/, through the ONNX model(s)."""
    words, prev = [], None
    for sub in ("onnx_inputs", "onnx_inputs_2"):
        p = f"{g}/key/{sub}"
        if p not in b.attrs:
            break
        name = str(b.attrs[p]["onnx_model"])
        pre = p + "/"
        f = {q[len(pre):]: np.asarray(v) for q, v in b.data.items() if q.startswith(pre)}
        for i in runner.session(name).get_inputs():
            if i.name not in f:
                f[i.name] = prev if (i.name == "pixels" and prev is not None) else \
                    np.asarray(b[f"{g}/inputs/{'noisy' if i.name == 'pixels' else i.name}"])
        o = runner.run(name, f)
        words.append(_words(name, o))
        prev = o.get("out")
    return np.concatenate(words)


def _words(model, o):
    if model.startswith("A_"):
        return o["notch_out"].ravel().astype(np.int64)
    if model == "B_bias":
        return np.stack([o["out"].ravel(), o["bias"].ravel()], 1).astype(np.int64)
    if model.startswith("DE_"):
        return np.stack([o["out"].ravel(), o["flags"].ravel()], 1).astype(np.int64)
    return o["out"].ravel().astype(np.int64)


# ===================================================================================================== figure
def _cell(s, n=58):
    s = str(s)
    s = s if len(s) <= n else s[:n - 1] + "~"
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _table(b, path, title, color, max_rows=14, attrs=6, show=None):
    """An HTML-like graphviz table: a group, its datasets (shape, type) and some of its attributes."""
    pre = path.rstrip("/") + "/"
    ds = sorted(p for p in b.data if p.startswith(pre) and "/" not in p[len(pre):])
    rows = [f'<TR><TD COLSPAN="3" BGCOLOR="{color}" ALIGN="LEFT"><B>{_cell(title)}</B></TD></TR>']
    for p in ds[:max_rows]:
        v = b.data[p]
        shp = "x".join(map(str, np.shape(v))) or "scalar"
        dt = getattr(v, "dtype", type(v).__name__)
        dt = "str" if str(dt) == "object" else dt
        rows.append(f'<TR><TD ALIGN="LEFT">{_cell(p[len(pre):], 26)}</TD><TD ALIGN="LEFT">{shp}</TD>'
                    f'<TD ALIGN="LEFT"><FONT COLOR="#52514e">{dt}</FONT></TD></TR>')
    if len(ds) > max_rows:
        rows.append(f'<TR><TD COLSPAN="3" ALIGN="LEFT"><I>+ {len(ds) - max_rows} more datasets</I></TD></TR>')
    keys = list(b.attrs.get(path, {}))
    keys = [k for k in (show or keys) if k in b.attrs.get(path, {})][:attrs]
    for k in keys:
        rows.append(f'<TR><TD COLSPAN="3" ALIGN="LEFT"><FONT COLOR="#6250d6">@{_cell(k, 22)}</FONT> = '
                    f'<FONT COLOR="#52514e">{_cell(b.attrs[path][k], 46)}</FONT></TD></TR>')
    return ('<<TABLE BORDER="1" CELLBORDER="0" CELLSPACING="0" CELLPADDING="3" COLOR="#a9a79f">' + "".join(rows) +
            "</TABLE>>")


def figure_layout(X="D"):
    """The layout of one bundle, drawn from the file (graphviz)."""
    import subprocess
    import tempfile
    import matplotlib.pyplot as plt
    from PIL import Image
    from common import FIG, save_palette
    path = H5DIR / FILES[X]
    b = h5io.read(path)
    root = b.attrs["/"]
    G = ['digraph H { rankdir=LR; bgcolor="white"; pad=0.2; nodesep=0.18; ranksep=0.5; '
         'node [shape=plaintext, fontname="DejaVu Sans", fontsize=9]; edge [color="#8a8880", arrowsize=0.6];']
    G.append(f'root [label={_table(b, "/", path.name + "  (root group)", "#fff4d6", attrs=9, show=["title", "scenario", "author", "orcid", "license", "version", "onnx_models", "hardware_tops", "digest_rule"])}];')
    G.append(f'smoke [label={_table(b, "/smoke", "/smoke   (" + str(len(b.groups("/smoke"))) + " cases)", "#e9f6ef")}];')
    G.append(f'examples [label={_table(b, "/examples", "/examples   (" + str(len(b.groups("/examples"))) + " examples)", "#e9f6ef")}];')
    G += ["root -> smoke;", "root -> examples;"]
    case = b.groups("/smoke")[0]
    cg = f"/smoke/{case}"
    G.append(f'case [label={_table(b, cg, cg, "#e8f1fc", attrs=7, show=["description", "engine", "onnx_model", "output_words", "rtl_equals_model", "hls_equals_model", "onnx_equals_model"])}];')
    G.append(f'cin [label={_table(b, cg + "/inputs", cg + "/inputs", "#f4f3f0")}];')
    G.append(f'cpr [label={_table(b, cg + "/probes", cg + "/probes", "#f4f3f0")}];')
    G += ["smoke -> case;", "case -> cin;", "case -> cpr;"]
    more = len(b.groups("/smoke")) - 1
    if more:
        G.append(f'smore [label=<<I>+ {more} more cases, the same layout</I>>, fontcolor="#898781"];')
        G.append("smoke -> smore [style=dashed];")
    ex = b.groups("/examples")[0]
    eg = f"/examples/{ex}"
    G.append(f'ex [label={_table(b, eg, eg, "#e8f1fc", attrs=8, show=["title", "frame", "crop_rows", "crop_cols", "key_configuration", "trace_row", "psnr_noisy", "hls_sha256"])}];')
    G.append(f'ein [label={_table(b, eg + "/inputs", eg + "/inputs", "#f4f3f0")}];')
    cfgs = b.groups(eg + "/configs")
    keyc = [c for c in cfgs if b.attrs[f"{eg}/configs/{c}"].get("key")] or cfgs
    c0 = f"{eg}/configs/{keyc[0]}"
    G.append(f'cfg [label={_table(b, c0, c0 + "   (one of " + str(len(cfgs)) + ")", "#f4f3f0", attrs=14, show=["label", "algorithmic_class", "onnx_model", "param_S", "param_engine", "param_R", "output_words", "sha256", "psnr", "ssim", "hls_equals_model", "onnx_equals_model", "rtl_equals_model", "rtl_region"])}];')
    G.append(f'key [label={_table(b, eg + "/key", eg + "/key", "#f4f3f0", attrs=4, show=["label", "onnx_model", "trace_row", "sha256"])}];')
    G.append(f'kpr [label={_table(b, eg + "/key/probes", eg + "/key/probes", "#f4f3f0")}];')
    G.append(f'ktr [label={_table(b, eg + "/key/trace", eg + "/key/trace", "#f4f3f0")}];')
    G.append(f'kin [label={_table(b, eg + "/key/onnx_inputs", eg + "/key/onnx_inputs", "#f4f3f0", attrs=2, show=["onnx_model", "frames"])}];')
    G += ["examples -> ex;", "ex -> ein;", "ex -> cfg;", "ex -> key;", "key -> kpr;", "key -> ktr;", "key -> kin;"]
    if eg + "/rtl" in b.attrs:
        G.append(f'rtl [label={_table(b, eg + "/rtl", eg + "/rtl", "#fdebe3", attrs=7, show=["configuration", "region", "simulator", "seconds", "rtl_equals_model", "rtl_sha256", "model_sha256"])}];')
        G.append("ex -> rtl;")
    more = len(b.groups("/examples")) - 1
    if more:
        G.append(f'emore [label=<<I>+ {more} more examples, the same layout</I>>, fontcolor="#898781"];')
        G.append("examples -> emore [style=dashed];")
    G.append("}")
    with tempfile.TemporaryDirectory() as td:
        png = f"{td}/layout.png"
        r = subprocess.run(["dot", "-Tpng", "-Gdpi=140", "-o", png], input="\n".join(G), text=True,
                           capture_output=True)
        if r.returncode:
            raise RuntimeError(r.stderr)
        im = np.asarray(Image.open(png).convert("RGB"))
    h, w = im.shape[:2]
    fig = plt.figure(figsize=(w / 140, h / 140 + 0.9))
    ax = fig.add_axes([0, 0, 1, h / 140 / (h / 140 + 0.9)])
    ax.imshow(im, interpolation="lanczos")
    ax.set_axis_off()
    fig.text(0.01, 1 - 0.25 / (h / 140 + 0.9), f"Layout of an HDF5 bundle, drawn from h5/{path.name}: groups, "
             f"datasets (shape, type) and attributes (@)", fontsize=13, fontweight="bold", va="top")
    out = FIG / "h5"
    out.mkdir(parents=True, exist_ok=True)
    save_palette(fig, out / "layout.png", dpi=140)
    plt.close(fig)
    print("wrote figures/h5/layout.png")


def main(argv):
    scen = [a.upper() for a in argv if not a.startswith("--")] or list(FILES)
    if "--rtl" in argv:
        exs = [k for k in build_examples() if k[0] in scen]
        stage_rtl(exs)
        return 0
    if "--check" in argv:
        return stage_check(scen, rerun="--no-rerun" not in argv)
    if "--figure" in argv:
        figure_layout(scen[0] if len(scen) == 1 else "D")
        return 0
    if "--tree" in argv:
        for X in scen:
            print(h5io.read(H5DIR / FILES[X]).tree())
        return 0
    stage_build(scen)
    return stage_check(scen, rerun=False)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
