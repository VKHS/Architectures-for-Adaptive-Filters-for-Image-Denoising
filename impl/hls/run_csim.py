"""C simulation of the HLS BIST designs on this machine (g++), twice per case: with every signal an ap_int of its
exact width (the types Vitis HLS synthesizes; needs the ap_int headers) and with 64-bit integers.

    python impl/hls/run_csim.py --ap-types /path/to/include      # the folder with ap_int.h (Vitis HLS's include
                                                                  # folder, or HLS_arbitrary_Precision_Types/include)
    python impl/hls/run_csim.py                                   # 64-bit integers only

Each run compiles impl/hls/cases/bist_<case>.cpp (impl/hls/bist_hls.cpp for the case, the scenario's HLS source
included) and impl/hls/cases/tb_<case>.cpp, the same two files Vitis HLS takes, and runs the testbench: the BIST top
calls the HLS top on the stimulus of the case and checks every output word and the CRC-32. Results:
impl/records/hls_csim.json and impl/records/logs/<case>/hls_*.log.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
REC = REPO / "impl" / "records"
BUILD = REPO / "build" / "impl" / "hls"


def clean(text, ap_types):
    """A log with the paths of this checkout made relative and the ap_int folder written <ap_types>."""
    if ap_types:
        text = text.replace(str(Path(ap_types).resolve()), "<ap_types>").replace(str(ap_types), "<ap_types>")
    return text.replace(str(REPO) + "/", "").replace(str(REPO), ".")


def run_case(name, ap_types):
    exe = BUILD / f"bist_{name}_{'ap' if ap_types else 'i64'}"
    cmd = ["g++", "-std=c++14", "-O2", "-Wall", "-Wno-unknown-pragmas", "-Wno-unused-label",
           f"-I{REPO / 'hls' / 'include'}", f"-I{REPO / 'hls' / 'csim'}"]
    if ap_types:
        cmd += ["-DAFHLS_AP_TYPES", "-isystem", str(ap_types), "-Wno-uninitialized", "-Wno-maybe-uninitialized"]
    cases = REPO / "impl" / "hls" / "cases"
    cmd += [str(cases / f"bist_{name}.cpp"), str(cases / f"tb_{name}.cpp"), "-o", str(exe)]
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True)
    tc = time.time() - t0
    log = REC / "logs" / name / f"hls_{'ap' if ap_types else 'i64'}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    if r.returncode:
        log.write_text(clean("$ " + " ".join(cmd) + "\n" + r.stderr, ap_types))
        return dict(ok=False, error="compile", log=str(log.relative_to(REPO)))
    t0 = time.time()
    rr = subprocess.run([str(exe)], capture_output=True, text=True, timeout=3600)
    tr = time.time() - t0
    log.write_text(clean("$ " + " ".join(cmd) + "\n" + r.stderr + "$ " + str(exe.name) + "\n" + rr.stdout + rr.stderr,
                         ap_types))
    line = rr.stdout.strip().splitlines()[-1] if rr.stdout.strip() else ""
    parts = dict(p.split("=", 1) for p in line.split() if "=" in p)
    return dict(ok=rr.returncode == 0 and " PASS " in line, line=line, crc=parts.get("crc"),
                compile_seconds=round(tc, 1), run_seconds=round(tr, 3))


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", nargs="*")
    ap.add_argument("--ap-types", default=None)
    a = ap.parse_args(argv)
    BUILD.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((REPO / "impl" / "bist" / "cases.json").read_text())["cases"]
    todo = [c for c in manifest if not a.cases or c["name"] in a.cases]
    gpp = subprocess.run(["g++", "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    out = []
    for c in todo:
        res = dict(name=c["name"], expected_crc32=c["expected_crc32"])
        if a.ap_types:
            res["ap_int"] = run_case(c["name"], a.ap_types)
        res["int64"] = run_case(c["name"], None)
        res["ok"] = all(v["ok"] and v.get("crc") == c["expected_crc32"] for k, v in res.items()
                        if k in ("ap_int", "int64"))
        out.append(res)
        print(f"{c['name']:16s} " + "  ".join(f"{k} {'PASS' if res[k]['ok'] else 'FAIL'}" for k in ("ap_int", "int64")
                                               if k in res), flush=True)
    allok = all(r["ok"] for r in out)
    (REC / "hls_csim.json").write_text(json.dumps(dict(
        description="C simulation of the HLS BIST designs (impl/hls/bist_hls.cpp around hls/src): every output word "
                    "and the CRC-32 against the bit-accurate model",
        compiler=gpp, ap_types="exact-width ap_int: ap_int.h of the HLS arbitrary-precision types (the headers of "
                               "Vitis HLS, also published as HLS_arbitrary_Precision_Types)" if a.ap_types else None,
        all_pass=allok, cases=out), indent=1))
    print("ALL PASS" if allok else "NOT ALL PASS", "- wrote impl/records/hls_csim.json")
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
