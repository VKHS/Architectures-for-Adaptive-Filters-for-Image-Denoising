"""C simulation of the HLS BIST designs on this machine (g++), twice per case: an optimized build (-O2, the types
of the RTL: 16-bit words, 64-bit accumulator) and a build with the undefined-behaviour sanitizer (-O1
-fsanitize=undefined, any finding stops the run), which shows that no signed overflow, out-of-range shift or other
undefined operation occurs on the golden transactions, so the C simulation and the RTL that Vitis HLS generates
compute the same words.

    python hardware/impl/hls/run_csim.py                 # every case of hardware/impl/bist/cases.json
    python hardware/impl/hls/run_csim.py A_notch E_line_enhancer

Each run compiles hardware/impl/hls/cases/bist_<case>.cpp (hardware/impl/hls/bist_hls.cpp for the case, with the
core of hardware/impl/hls/cores.h) and hardware/impl/hls/cases/tb_<case>.cpp, the same two files Vitis HLS takes
(hardware/impl/versal/hls/run_hls.tcl), and runs the testbench: the BIST top runs the core on the golden
transactions of hardware/vectors and checks every output and the CRC-32. Results:
hardware/impl/records/hls_csim.json and hardware/impl/records/logs/<case>/hls_{o2,ubsan}.log.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
IMPL = REPO / "hardware" / "impl"
REC = IMPL / "records"
BUILD = REPO / "build" / "hardware_impl" / "hls"
MODES = {
    "o2": ["-O2"],
    "ubsan": ["-O1", "-g", "-fsanitize=undefined", "-fno-sanitize-recover=all"],
}


def clean(text):
    return text.replace(str(REPO) + "/", "").replace(str(REPO), ".")


def run_case(name, mode):
    exe = BUILD / f"bist_{name}_{mode}"
    cases = IMPL / "hls" / "cases"
    cmd = ["g++", "-std=c++14", *MODES[mode], "-Wall", "-Wextra", "-Wno-unknown-pragmas",
           str(cases / f"bist_{name}.cpp"), str(cases / f"tb_{name}.cpp"), "-o", str(exe)]
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True)
    tc = time.time() - t0
    log = REC / "logs" / name / f"hls_{mode}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    if r.returncode:
        log.write_text(clean("$ " + " ".join(cmd) + "\n" + r.stderr))
        return dict(ok=False, error="compile", log=str(log.relative_to(REPO)))
    t0 = time.time()
    rr = subprocess.run([str(exe)], capture_output=True, text=True, timeout=3600)
    tr = time.time() - t0
    log.write_text(clean("$ " + " ".join(cmd) + "\n" + r.stderr + "$ " + exe.name + "\n" + rr.stdout + rr.stderr))
    line = rr.stdout.strip().splitlines()[-1] if rr.stdout.strip() else ""
    parts = dict(p.split("=", 1) for p in line.split() if "=" in p)
    return dict(ok=rr.returncode == 0 and " PASS " in line and not rr.stderr.strip() and not r.stderr.strip(),
                line=line, crc=parts.get("crc"), compile_seconds=round(tc, 1), run_seconds=round(tr, 3))


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", nargs="*")
    a = ap.parse_args(argv)
    BUILD.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((IMPL / "bist" / "cases.json").read_text())["cases"]
    todo = [c for c in manifest if not a.cases or c["name"] in a.cases]
    gpp = subprocess.run(["g++", "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    path = REC / "hls_csim.json"
    old = {c["name"]: c for c in json.loads(path.read_text())["cases"]} if path.exists() else {}
    for c in todo:
        res = dict(name=c["name"], expected_crc32=c["expected_crc32"], transactions=c["transactions"])
        for mode in MODES:
            res[mode] = run_case(c["name"], mode)
        res["ok"] = all(res[m]["ok"] and res[m].get("crc") == c["expected_crc32"] for m in MODES)
        old[c["name"]] = res
        print(f"{c['name']:16s} " + "  ".join(f"{m} {'PASS' if res[m]['ok'] else 'FAIL'}" for m in MODES), flush=True)
    out = [old[c["name"]] for c in manifest if c["name"] in old]
    allok = all(r["ok"] for r in out)
    path.write_text(json.dumps(dict(
        description="C simulation of the HLS BIST designs (hardware/impl/hls/bist_hls.cpp with the cores of "
                    "hardware/impl/hls/cores.h): every output of every golden transaction and the CRC-32 against "
                    "the expected words of hardware/vectors; o2 = optimized build, ubsan = undefined-behaviour "
                    "sanitizer, any finding fails the run",
        compiler=gpp, modes={m: " ".join(f) for m, f in MODES.items()}, all_pass=allok, cases=out), indent=1))
    print("ALL PASS" if allok else "NOT ALL PASS", "- wrote", path.relative_to(REPO))
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
