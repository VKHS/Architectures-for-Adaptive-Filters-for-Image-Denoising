"""The Versal wrappers of every case in simulation, on this machine (Icarus Verilog): the block that the block design
of the RTL flow instantiates (impl/versal/rtl/versal_bist_rtl.v: the case's BIST design behind the AXI4-Lite
register file) and the controller and register file of the HLS flow (impl/versal/hls/versal_bist_hls.v) around a
stand-in for the RTL Vitis HLS generates (impl/sim/mock_bist_hls_top.v). The testbench impl/sim/tb_versal_axil.v
plays the processor: it polls STATUS, reads all sixteen registers, writes CONTROL and reads them again.

    python impl/versal/check_wrappers.py            # every case
    python impl/versal/check_wrappers.py C_df F_channel

Checked per run (two runs per wrapper, the second after the write to CONTROL): ID, VERSION (flow field 0 for RTL,
1 for HLS), STATUS done and pass without timeout, CRC = EXP_CRC = the case's expected CRC, NCHK = EXP_N = the
checked words, NBAD = 0, FIRST_BAD = none, the case name, and for the RTL wrapper the clock cycles of the BIST
design equal to those of its RTL run in impl/flow_cpu.py. Writes impl/records/versal_wrappers.json and the logs
impl/records/logs/<case>/versal_{rtl,hls}_axil.log. Vivado and Vitis HLS do the rest of these flows
(impl/versal/run.sh).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
IMPL = REPO / "impl"
REC = IMPL / "records"
BUILD = REPO / "build" / "versal_wrappers"
# AF_TOOLS: the folder of iverilog, vvp and yosys when they are not on PATH (e.g. <oss-cad-suite>/bin)
TOOLS = Path(os.environ["AF_TOOLS"]) if os.environ.get("AF_TOOLS") else None
AXI_RE = re.compile(r"AXI run (\d): ID=(\w+) VERSION=(\w+) STATUS=(\w+) \(done (\d) pass (\d) timeout (\d)\) "
                    r"CRC=(\w+) EXP_CRC=(\w+) NCHK=(\d+) EXP_N=(\d+) NBAD=(\d+) FIRST_BAD=(\w+) CYCLES=(\d+) "
                    r"CLK_MHZ=(\d+) NAME=(.*)$", re.M)


def env():
    e = dict(os.environ)
    if TOOLS:
        e["PATH"] = f"{TOOLS}:{e['PATH']}"
    return e


def clean(text):
    """A log with the paths of this checkout made relative and the tools' folder written <tools>."""
    text = text.replace(str(REPO) + "/", "").replace(str(REPO), ".")
    yosys = shutil.which("yosys", path=env()["PATH"])
    if yosys:
        text = text.replace(str(Path(yosys).resolve().parents[1]), "<tools>")
    return text


def rtl_sources():
    out = []
    for d in ("common", "engines", "scenarios"):
        out += sorted(str(p.relative_to(REPO)) for p in (REPO / "rtl" / d).glob("*.v"))
    return out


def run(cmd, log):
    r = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, env=env())
    Path(log).write_text(clean("$ " + " ".join(cmd) + "\n" + r.stdout + r.stderr))
    return r


def parse(text, case, flow, rtl_cycles):
    runs = []
    for m in AXI_RE.finditer(text):
        g = m.groups()
        r = dict(run=int(g[0]), id=g[1], version=g[2], status=g[3], done=int(g[4]), passed=int(g[5]),
                 timeout=int(g[6]), crc=g[7], exp_crc=g[8], nchk=int(g[9]), exp_n=int(g[10]), nbad=int(g[11]),
                 first_bad=g[12], cycles=int(g[13]), clk_mhz=int(g[14]), name=g[15].strip())
        r["ok"] = (r["id"] == "42495354" and r["version"] == f"0001000{flow}" and r["done"] == 1 and r["passed"] == 1
                   and r["timeout"] == 0 and r["crc"] == r["exp_crc"] == case["expected_crc32"]
                   and r["nchk"] == r["exp_n"] == case["checked_words"] and r["nbad"] == 0
                   and r["first_bad"] == "ffffffff" and r["name"] == case["name"])
        if flow == 0 and rtl_cycles is not None:
            r["ok"] = r["ok"] and r["cycles"] == rtl_cycles
        runs.append(r)
    ok = len(runs) == 2 and all(r["ok"] for r in runs) and runs[0]["cycles"] == runs[1]["cycles"]
    return dict(ok=ok, runs=runs)


def check(case, rtl_cycles):
    name = case["name"]
    work = BUILD / name
    work.mkdir(parents=True, exist_ok=True)
    logs = REC / "logs" / name
    logs.mkdir(parents=True, exist_ok=True)
    # af_build.vh as impl/versal/common/af_versal.tcl writes it, with the paths of this checkout
    (work / "af_build.vh").write_text(
        "// Written by impl/versal/check_wrappers.py: the configuration of this simulation\n"
        f"`include \"{IMPL / 'versal' / 'cases' / (name + '.vh')}\"\n"
        f"`define AF_COS_FILE \"{REPO / 'rtl' / 'scenarios' / 'cos1024_q12.hex'}\"\n"
        "`define AF_CLK_MHZ 100\n")
    out = dict(name=name)
    flags = ["-g2005", "-Wall", "-Wno-timescale", "-Wno-implicit-dimensions", "-I", str(work), "-I",
             str(REPO / "rtl" / "common")]
    common = ["impl/versal/common/axil_status.v", "impl/sim/tb_versal_axil.v"]
    exe = str(work / "rtl.vvp")
    r = run(["iverilog", *flags, "-s", "tb_versal_axil", "-DWRAPPER=versal_bist_rtl", "-o", exe, *rtl_sources(),
             f"impl/bist/cases/bist_{name}.v", "impl/versal/rtl/versal_bist_rtl.v", *common],
            logs / "versal_rtl_compile.log")
    r = run(["vvp", "-n", exe], logs / "versal_rtl_axil.log") if not r.returncode else r
    out["rtl"] = parse(r.stdout, case, 0, rtl_cycles)
    exe = str(work / "hls.vvp")
    r = run(["iverilog", *flags, "-s", "tb_versal_axil", "-DWRAPPER=versal_bist_hls", "-o", exe,
             "impl/versal/hls/versal_bist_hls.v", "impl/sim/mock_bist_hls_top.v", *common],
            logs / "versal_hls_compile.log")
    r = run(["vvp", "-n", exe], logs / "versal_hls_axil.log") if not r.returncode else r
    out["hls_controller"] = parse(r.stdout, case, 1, None)
    return out


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", nargs="*")
    a = ap.parse_args(argv)
    manifest = json.loads((IMPL / "bist" / "cases.json").read_text())["cases"]
    cpu = {}
    for p in (REC / "flow_cpu_cases").glob("*.json"):
        d = json.loads(p.read_text())
        cpu[d["name"]] = d["steps"].get("rtl", {}).get("cycles")
    path = REC / "versal_wrappers.json"
    old = {c["name"]: c for c in json.loads(path.read_text())["cases"]} if path.exists() else {}
    for case in manifest:
        if a.cases and case["name"] not in a.cases:
            continue
        res = check(case, cpu.get(case["name"]))
        old[case["name"]] = res
        print(f"{case['name']:16s} rtl wrapper {'ok' if res['rtl']['ok'] else 'FAILED'}  "
              f"hls controller {'ok' if res['hls_controller']['ok'] else 'FAILED'}", flush=True)
    cases = [old[c["name"]] for c in manifest if c["name"] in old]
    allok = all(c["rtl"]["ok"] and c["hls_controller"]["ok"] for c in cases)
    path.write_text(json.dumps(dict(
        description="the Versal wrappers in Icarus Verilog: impl/versal/rtl/versal_bist_rtl.v with the case's BIST "
                    "design, and impl/versal/hls/versal_bist_hls.v with the stand-in impl/sim/mock_bist_hls_top.v "
                    "(its cycles are the stand-in's latency, not those of the HLS design); two runs each, the "
                    "second started by a write to CONTROL, every register read over AXI4-Lite",
        all_pass=allok, cases=cases), indent=1))
    print(f"{'ALL PASS' if allok else 'NOT ALL PASS'}; wrote {path.relative_to(REPO)}")
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
