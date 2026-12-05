"""Regression of the ONNX models (onnx/*.onnx) against the bit-accurate models (afarch.scenarios).

    python sim/test_onnx.py              # every model, every engine class, small crops (about 20 s)
    python sim/test_onnx.py --rebuild    # also rebuild the models and check the committed files are those bytes

Each case runs one ONNX model in onnxruntime on a small crop of a corrupted scene and compares every output word
with the model of afarch: A (exact and delayed, linear and log domain), B (the three update rules), C (exact,
delayed with its pre-roll, block; L = 16 and 128), D/E (exact and delayed with and without the gate, block; three
window shapes) and F (dark-frame OB, online OB, reference channel). The full-frame checks of the application
examples are experiments/examples_hw.py --only onnx. Writes results/onnx_tests.json on a full run.
"""
import json
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from afarch import onnxmodels as om, scenarios as sc, scenes                                          # noqa: E402
from afarch.fxp import Arith                                                                         # noqa: E402


def cases():
    s = scenes.scene_a()
    img = s["noisy"][100:140, 50:114]
    for engine in ("serial", "df", "systolic"):
        for logd in (False, True):
            yield f"A_{engine}_{'log' if logd else 'lin'}", "a", engine, dict(img=img, freqs=s["freqs"], S=12,
                                                                               passes=2, log=logd)
    sb = scenes.scene_b()
    for mode, S, sk in (("lms", 6, 0), ("sign", 4, 6), ("gated", 4, 0)):
        yield f"B_{mode}", "b", "bias", dict(img=sb["noisy"][:40, :64], S=S, mode=mode, sk=sk)
    scn = scenes.scene_c()
    for (h, w, L) in ((24, 64, 16), (12, 80, 128)):
        for engine in ("serial", "folded", "df", "systolic", "rowblock", "da"):
            S = 9 if engine in ("rowblock", "da") else 14
            yield f"C_{engine}_L{L}", "c", engine, dict(img=scn["noisy"][100:100 + h, 60:60 + w], S=S, L=L)
    sd = scenes.scene_d()
    img = sd["noisy"][150:182, 180:228]
    for engine in ("serial", "folded", "df", "systolic", "rowblock", "da"):
        for (R, H, gated, passes) in ((2, 0, True, 3), (2, 0, False, 2), (3, 1, False, 2), (5, 0, False, 1)):
            if gated and engine in ("rowblock", "da"):
                continue
            S = 10 if engine in ("rowblock", "da") else 12
            yield f"DE_{engine}_R{R}H{H}{'_gated' if gated else ''}", "de", engine, dict(img=img, S=S, R=R, H=H,
                                                                                         gated=gated, passes=passes)
    s2 = scenes.scene_f()
    sl = (slice(0, 40), slice(0, 64))
    base = dict(img=s2["noisy"][sl], ob=s2["ob"][sl[0]], dark=s2["dark"][sl], dark_ob=s2["dark_ob"][sl[0]],
                ref=s2["ref"][sl], dark_ref=s2["dark_ref"][sl])
    yield "F_ob_dark_frame", "f_ob", "serial", dict(base, S=1)
    yield "F_ob_online", "f_online", "serial", dict(base, S=-3)
    yield "F_reference_channel", "f_channel", "serial", dict(base, S=9)


def run_case(R, kind, engine, p):
    ar = Arith(S=max(p["S"], 0) if kind == "b" else p["S"])
    q = ar.code
    if kind == "a":
        lg, ex, VMIN, VSTEP = sc.log_luts(0.02)
        codes = q(p["img"])
        cin = lg[np.clip(codes, 0, len(lg) - 1)] if p["log"] else codes
        off = int(ar.code(ar.real(cin).mean()))
        ref = ar.code(sc.scenario_a(ar.real(cin), p["freqs"], S=p["S"], engine=engine, passes=p["passes"],
                                    offset=off))
        o = R.run(om.model_for("a", engine), om.feeds("a", codes, engine=engine, freqs=p["freqs"], off=off, S=p["S"],
                                                      passes=p["passes"], log_domain=p["log"]))
        ok = np.array_equal(o["notch_out"], ref)
        if p["log"]:
            ok &= np.array_equal(o["image"], ex[np.clip((ref - VMIN) >> VSTEP, 0, len(ex) - 1)])
        return ok
    if kind == "b":
        out, track = sc.scenario_b(p["img"], S=p["S"], mode=p["mode"], sk=p["sk"], tau=0.08)
        o = R.run("B_bias", om.feeds("b", q(p["img"]), S=p["S"], mode=p["mode"], sk=p["sk"], TAU=328))
        return np.array_equal(o["out"], q(out)) and np.array_equal(o["bias"], q(track))
    if kind == "c":
        ref = q(sc.scenario_c(p["img"], S=p["S"], L=p["L"], delay=8, engine=engine))
        o = R.run(om.model_for("c", engine), om.feeds("c", q(p["img"]), engine=engine, S=p["S"], L=p["L"], delay=8))
        return np.array_equal(o["out"], ref)
    if kind == "de":
        img, gated = p["img"], p["gated"]
        off = int(q(np.median(img) if gated else img.mean()))
        r = sc.scenario_de(img, S=p["S"], R=p["R"], H=p["H"], engine=engine, passes=p["passes"], gated=gated,
                           offset=ar.real(off))
        o_ref, fl_ref = r if gated else (r, np.zeros(img.shape, bool))
        o = R.run(om.model_for("de", engine), om.feeds("de", q(img), engine=engine, S=p["S"], R=p["R"], H=p["H"],
                                                       passes=p["passes"], off=off, gated=gated))
        return np.array_equal(o["out"], q(o_ref)) and np.array_equal(o["flags"], fl_ref)
    if kind == "f_ob":
        out, _ = sc.scenario_f_row(p["img"], p["ob"], p["dark"], p["dark_ob"], S=p["S"])
        o = R.run("F_ob_dark_frame", om.feeds("f_ob", q(p["img"]), ob=q(p["ob"]), dark=q(p["dark"]),
                                              dark_ob=q(p["dark_ob"]), S=p["S"]))
        return np.array_equal(o["out"], q(out))
    if kind == "f_online":
        out, _ = sc.scenario_f_online(p["img"], p["ob"], S=p["S"])
        o = R.run("F_ob_online", om.feeds("f_online", q(p["img"]), ob=q(p["ob"]), S=p["S"]))
        return np.array_equal(o["out"], q(out))
    out, _ = sc.scenario_f_channel(p["img"], p["ref"], p["dark"], p["dark_ref"], S=p["S"])
    o = R.run("F_reference_channel", om.feeds("f_channel", q(p["img"]), ref=q(p["ref"]), dark=q(p["dark"]),
                                              dark_ref=q(p["dark_ref"]), S=p["S"]))
    return np.array_equal(o["out"], q(out))


def rebuild_check():
    """The builder is deterministic: rebuilding must give the committed bytes."""
    bad = []
    with tempfile.TemporaryDirectory() as td:
        om.build_all(td)
        for name in om.MODELS:
            if (Path(td) / f"{name}.onnx").read_bytes() != (REPO / "onnx" / f"{name}.onnx").read_bytes():
                bad.append(name)
    print("rebuilt models equal the committed files" if not bad else f"rebuilt models differ: {bad}")
    return not bad


def main(argv):
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        print("onnxruntime not found: pip install onnxruntime")
        return 2
    R = om.Runner(REPO / "onnx")
    res, allok, t0 = [], True, time.time()
    for name, kind, engine, p in cases():
        ok = bool(run_case(R, kind, engine, p))
        allok &= ok
        res.append(dict(case=name, model=om.model_for(kind, engine) if kind != "b" else "B_bias", match=ok))
        print(f"{'PASS' if ok else 'FAIL'}  {name:28s} {res[-1]['model']}", flush=True)
    if "--rebuild" in argv:
        allok &= rebuild_check()
    print(f"{'ALL PASS' if allok else 'FAILURES'}  ({len(res)} cases, {time.time() - t0:.0f} s)")
    (REPO / "results" / "onnx_tests.json").write_text(json.dumps(dict(cases=res, all_pass=allok), indent=1))
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
