"""The RTL path of the BIST design of every core (hardware/rtl, configured as in hardware/tb) up to the synthesis
checkpoint, on this machine: Icarus Verilog and Yosys.

    python hardware/impl/flow_cpu.py                  # every case of hardware/impl/bist/cases.json
    python hardware/impl/flow_cpu.py A_notch D_self_tuning --jobs 2
    python hardware/impl/flow_cpu.py --no-gate        # skip the gate-level simulations
    python hardware/impl/flow_cpu.py --resynth        # step 3 again; step 4 only if the netlist changed

Per case, in order (each step must pass before the next one runs):
  1. rtl     the BIST design at RTL (hardware/impl/sim/tb_bist.v): done, pass, CRC, transactions, cycles
  2. board   the ULX3S board top at RTL (hardware/impl/sim/tb_ulx3s.v): the LEDs and the BIST registers when the
             test ends, and the status line its UART sends
  3. synth   Yosys synth_ecp5 -nobram of the board top: the synthesis checkpoint (JSON netlist, gzip) that the
             place-and-route of the ECP5 bitstream starts from (hardware/impl/ecp5/netlists/<case>.json.gz),
             the cell statistics, and the Verilog netlist written from that checkpoint (NETLIST_V)
  4. gate    the Verilog netlist of step 3 with the ECP5 cell models (Yosys cells_sim.v,
             hardware/impl/sim/ecp5_mult18x18d_sim.v) in the same board testbench: the LEDs and the BIST registers
             when the test ends, which must equal those of step 2 down to the clock cycle (the UART line is not
             awaited: at gate level its 200 000 cycles would take hours)
Results go to hardware/impl/records/flow_cpu.json and hardware/impl/records/logs/<case>/.
Memories are kept out of block RAM (-nobram): the ROMs of the BIST designs become LUT logic and the RAMs LUT RAM,
whose cell models Yosys ships, so the netlist that is simulated at gate level is the netlist that becomes the
bitstream (the DSP multipliers have the model of hardware/impl/sim/ecp5_mult18x18d_sim.v).
"""
import argparse
import concurrent.futures as cf
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
IMPL = REPO / "hardware" / "impl"
BUILD = REPO / "build" / "hardware_impl"
REC = IMPL / "records"
CASES_DIR = REC / "flow_cpu_cases"                # one result file per case, merged into flow_cpu.json
NETS = IMPL / "ecp5" / "netlists"
# AF_TOOLS: the folder of iverilog, vvp and yosys when they are not on PATH (e.g. <oss-cad-suite>/bin)
TOOLS = Path(os.environ["AF_TOOLS"]) if os.environ.get("AF_TOOLS") else None
IV_FLAGS = ["-g2012", "-Wall", "-Wno-timescale"]
# Step 3 writes the Verilog netlist that step 4 simulates from the checkpoint, with the nets wider than the 32-bit
# BIST registers split into single bits: Icarus Verilog keeps a net that has a driver per bit as one vector and
# passes all of it on at every bit change, so a wide adder-tree input made the simulation cost seconds per cycle.
NETLIST_V = "read_json {js}; splitnets s:33:1048576; write_verilog -noattr {vn}"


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


def yosys_share():
    r = subprocess.run(["yosys-config", "--datdir"], capture_output=True, text=True, env=env())
    return Path(r.stdout.strip())


def rtl_sources():
    return sorted(str(p.relative_to(REPO)) for p in (REPO / "hardware" / "rtl").glob("*.v"))


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(cmd, log, timeout=24 * 3600):
    t0 = time.time()
    r = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, env=env(), timeout=timeout)
    Path(log).write_text(clean("$ " + " ".join(cmd) + "\n" + r.stdout + r.stderr))
    return r, time.time() - t0


BIST_RE = re.compile(r"BIST (\S+)\s+(PASS|FAIL) crc=(\w+) exp=(\w+) words=(\d+)/(\d+) bad=(\d+) first_bad=(\S+) "
                     r"cycles=(\d+) timeout=(\d)")
UART_RE = re.compile(r"UART BIST (\S+)\s+(PASS|FAIL|TOUT) crc=(\w+) exp=(\w+) n=(\w+) bad=(\w+) cyc=(\w+)")
LED_RE = re.compile(r"LED ([01]{8}) .* at (\d+) ns")
STATUS_RE = re.compile(r"STATUS crc=(\w+) words=(\d+) bad=(\d+) cycles=(\d+)")


def parse_board(text, case, uart=False):
    """The board testbench's report: LEDs at done, the BIST registers, and (uart) the status line."""
    l, s, u = LED_RE.search(text), STATUS_RE.search(text), UART_RE.search(text)
    if not (l and s):
        return dict(ok=False, error=text[-400:])
    leds = l.group(1)                          # led[7] .. led[0]
    done, passed, fail = leds[7] == "1", leds[6] == "1", leds[5] == "1"
    out = dict(leds=leds, done_ns=int(l.group(2)), crc=s.group(1).lower(), words=int(s.group(2)), bad=int(s.group(3)),
               cycles=int(s.group(4)))
    out["ok"] = (done and passed and not fail and out["crc"] == case["expected_crc32"] and out["bad"] == 0
                 and out["words"] == case["transactions"])
    if uart:
        out["uart_line"] = u.group(0)[5:] if u else None
        out["ok"] = out["ok"] and bool(u) and u.group(2) == "PASS" and u.group(3).lower() == case["expected_crc32"]
    return out


def gate_nets(netlist, out):
    """gate_nets.vh: the board testbench's probes of the BIST registers under the names Yosys kept in the netlist
    (a net with several names keeps one of them: the register's own, or the name of the UART input it drives)."""
    decl = r"^\s*wire\s+(?:signed\s+)?(?:\[\d+:\d+\]\s+)?(\\\S+|\w+)\s*;"
    names = set(re.findall(decl, netlist.read_text(), re.M))
    lines = ["// Written by flow_cpu.py: the BIST registers under the names Yosys kept in this netlist"]
    for sig, cands in (("crc", (("\\u_bist.crc_r", "~"), ("\\u_bist.crc", ""), ("\\u_uart.crc", ""), ("crc", ""))),
                       ("nchk", (("\\u_bist.nchk", ""), ("\\u_uart.nchk", ""), ("nchk", ""))),
                       ("nbad", (("\\u_bist.nbad", ""), ("\\u_uart.nbad", ""), ("nbad", ""))),
                       ("cycles", (("\\u_bist.cycles", ""), ("\\u_uart.cycles", ""), ("cycles", "")))):
        found = [(n, inv) for n, inv in cands if n in names]
        if not found:
            raise RuntimeError(f"no net for {sig} in {netlist}")
        n, inv = found[0]
        lines.append(f"wire [31:0] {sig} = {inv}dut.{n}{' ' if n.startswith(chr(92)) else ''};")
    out.write_text("\n".join(lines) + "\n")
    return {s: ln.split("= ")[1].rstrip(";").strip() for s, ln in zip(("crc", "nchk", "nbad", "cycles"), lines[1:])}


def flow(case, cid, gate=True, resynth=False):
    res = _resynth(case, cid) if resynth else _flow(case, cid, gate)
    CASES_DIR.mkdir(parents=True, exist_ok=True)
    (CASES_DIR / f"{case['name']}.json").write_text(json.dumps(res, indent=1))
    return res


def _flow(case, cid, gate=True):
    name = case["name"]
    logs = REC / "logs" / name
    logs.mkdir(parents=True, exist_ok=True)
    work = BUILD / name
    work.mkdir(parents=True, exist_ok=True)
    bist = f"hardware/impl/bist/bist_{name}.v"
    res = dict(name=name, case_id=cid, steps={})

    # 1. the BIST design at RTL
    exe = str(work / "tb_bist.vvp")
    r, t1 = run(["iverilog", *IV_FLAGS, "-s", "tb_bist", f"-DBIST=bist_{name}", "-o", exe, *rtl_sources(), bist,
                 "hardware/impl/sim/tb_bist.v"], logs / "rtl_compile.log")
    if r.returncode or "warning" in r.stderr.lower():
        res["steps"]["rtl"] = dict(ok=False, error="compile", log=str((logs / "rtl_compile.log").relative_to(REPO)))
        return res
    r, t2 = run(["vvp", "-n", exe], logs / "rtl_sim.log")
    m = BIST_RE.search(r.stdout)
    res["steps"]["rtl"] = dict(ok=bool(m and m.group(2) == "PASS"), seconds=round(t1 + t2, 2),
                               line=m.group(0) if m else r.stdout[-300:],
                               crc=m.group(3) if m else None, cycles=int(m.group(9)) if m else None)
    if not res["steps"]["rtl"]["ok"]:
        return res

    # 2. the board top at RTL
    exe = str(work / "tb_ulx3s_rtl.vvp")
    board = ["hardware/impl/ecp5/uart_status.v", "hardware/impl/ecp5/ulx3s_bist.v"]
    r, t1 = run(["iverilog", *IV_FLAGS, "-s", "tb_ulx3s", f"-DBIST=bist_{name}", f"-DCASE_ID={cid}", "-o", exe,
                 *rtl_sources(), bist, *board, "hardware/impl/sim/tb_ulx3s.v"], logs / "board_compile.log")
    r, t2 = run(["vvp", "-n", exe, "+uart"], logs / "board_rtl.log")
    res["steps"]["board"] = dict(parse_board(r.stdout, case, uart=True), seconds=round(t1 + t2, 2))
    if not res["steps"]["board"]["ok"]:
        return res

    # 3. synthesis checkpoint for the ECP5 (LFE5U-85F)
    res["steps"]["synth"] = _synth(name, cid, bist, board, work, logs)
    if not res["steps"]["synth"]["ok"]:
        return res

    # 4. the synthesized netlist at gate level, in the board testbench
    if gate:
        res["steps"]["gate"] = _gate(case, work, logs, res["steps"]["board"])
    return res


def _synth(name, cid, bist, board, work, logs):
    """Step 3: Yosys synth_ecp5 of the board top; the source attributes go (library cells included), so the
    checkpoint holds no path of the machine that wrote it."""
    NETS.mkdir(parents=True, exist_ok=True)
    js, vn, stat = work / "ulx3s_bist.json", work / "netlist.v", logs / "synth_stat.txt"
    script = (f"read_verilog -DBIST=bist_{name} -DCASE_ID={cid} {' '.join(rtl_sources())} {bist} "
              f"{' '.join(board)}; hierarchy -check -top ulx3s_bist; synth_ecp5 -top ulx3s_bist -nobram; "
              f"setattr -unset src =*; setattr -mod -unset src =*; opt_clean -purge; "
              f"tee -o {stat} stat; write_json {js}; design -reset; " + NETLIST_V.format(js=js, vn=vn))
    r, t = run(["yosys", "-q", "-l", str(work / "yosys.log"), "-p", script], logs / "synth.log")
    if r.returncode or not js.exists():
        return dict(ok=False, error=r.stderr[-1000:])
    gz = NETS / f"{name}.json.gz"
    with open(js, "rb") as fi, open(gz, "wb") as fz:
        with gzip.GzipFile(filename="", mode="wb", fileobj=fz, mtime=0, compresslevel=9) as fo:
            shutil.copyfileobj(fi, fo)
    cells = {}
    for ln in stat.read_text().splitlines():
        mm = re.match(r"\s+(\d+)\s+(\S+)$", ln)
        if mm and not mm.group(2).startswith("$"):
            cells[mm.group(2)] = int(mm.group(1))
    warns = [ln for ln in (work / "yosys.log").read_text().splitlines() if ln.startswith("Warning")]
    (logs / "synth_warnings.txt").write_text(clean("\n".join(warns) + ("\n" if warns else "")))
    return dict(ok=True, seconds=round(t, 1), cells=cells, warnings=len(warns), checkpoint=str(gz.relative_to(REPO)),
                checkpoint_sha256=sha256(gz), netlist_json_sha256=sha256(js), netlist_bytes=js.stat().st_size,
                netlist_v_sha256=sha256(vn),
                netlist_v=NETLIST_V.format(js="<checkpoint>", vn="netlist.v"))


def _gate(case, work, logs, board_step):
    """Step 4: the netlist of step 3 (work/netlist.v) with the ECP5 cell models in the board testbench."""
    vn = work / "netlist.v"
    share = yosys_share()
    exe = str(work / "tb_ulx3s_gate.vvp")
    probes = gate_nets(vn, work / "gate_nets.vh")
    r, t1 = run(["iverilog", "-g2005", "-Wno-timescale", "-Wno-implicit-dimensions", "-Wno-portbind", "-DGATE",
                 "-I", str(share / "ecp5"), "-I", str(work), "-s", "tb_ulx3s", "-o", exe, str(vn),
                 str(share / "ecp5" / "cells_sim.v"), "hardware/impl/sim/ecp5_mult18x18d_sim.v",
                 "hardware/impl/sim/tb_ulx3s.v"], logs / "gate_compile.log")
    r, t2 = run(["vvp", "-n", exe, "+maxms=60"], logs / "gate_sim.log")
    g = parse_board(r.stdout, case)
    b = board_step
    g["same_as_rtl"] = all(g.get(k) == b.get(k) for k in ("leds", "done_ns", "crc", "words", "bad", "cycles"))
    g["probes"] = probes
    g["ok"] = g["ok"] and g["same_as_rtl"]
    return dict(g, seconds=round(t1 + t2, 1), netlist_v_sha256=sha256(vn))


def _resynth(case, cid):
    """Step 3 again on a case that has a record (--resynth): the gate-level result of step 4 is kept when the new
    synthesis gives the netlist that step 4 simulated (the same SHA-256 of the Verilog netlist), else step 4 runs
    again on the new netlist."""
    name = case["name"]
    old = json.loads((CASES_DIR / f"{name}.json").read_text())
    work, logs = BUILD / name, REC / "logs" / name
    work.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    vn = work / "netlist.v"
    simulated = old["steps"].get("gate", {}).get("netlist_v_sha256") or (sha256(vn) if vn.exists() else None)
    board = ["hardware/impl/ecp5/uart_status.v", "hardware/impl/ecp5/ulx3s_bist.v"]
    old["steps"]["synth"] = _synth(name, cid, f"hardware/impl/bist/bist_{name}.v", board, work, logs)
    if not old["steps"]["synth"]["ok"]:
        old["steps"].pop("gate", None)
        return old
    if "gate" in old["steps"] and old["steps"]["synth"]["netlist_v_sha256"] == simulated:
        old["steps"]["gate"]["netlist_v_sha256"] = simulated
    elif "board" in old["steps"]:
        old["steps"]["gate"] = _gate(case, work, logs, old["steps"]["board"])
    return old


def versions():
    out = {}
    for tool, cmd in (("yosys", ["yosys", "-V"]), ("iverilog", ["iverilog", "-V"])):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, env=env())
            out[tool] = (r.stdout or r.stderr).splitlines()[0].strip()
        except FileNotFoundError:
            out[tool] = None
    return out


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", nargs="*")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--no-gate", action="store_true")
    ap.add_argument("--merge", action="store_true", help="only merge the per-case results into flow_cpu.json")
    ap.add_argument("--resynth", action="store_true",
                    help="step 3 again on recorded cases; step 4 again only if the netlist changed")
    a = ap.parse_args(argv)
    manifest = json.loads((IMPL / "bist" / "cases.json").read_text())["cases"]
    ids = {c["name"]: i + 1 for i, c in enumerate(manifest)}
    todo = [c for c in manifest if not a.cases or c["name"] in a.cases]
    out_path = REC / "flow_cpu.json"
    t0 = time.time()
    if not a.merge:
        with cf.ProcessPoolExecutor(max_workers=a.jobs) as ex:
            futs = {ex.submit(flow, c, ids[c["name"]] % 16, not a.no_gate, a.resynth): c["name"] for c in todo}
            for f in cf.as_completed(futs):
                r = f.result()
                s = r["steps"]
                print(f"{r['name']:16s} " + "  ".join(f"{k} {'ok' if v.get('ok') else 'FAILED'}" for k, v in s.items()),
                      flush=True)
    results = {p.stem: json.loads(p.read_text()) for p in CASES_DIR.glob("*.json")}
    order = [c["name"] for c in manifest if c["name"] in results]
    # every step that ran passed, and every case has the steps up to the synthesis checkpoint
    allok = all(all(v.get("ok") for v in results[n]["steps"].values()) and
                all(k in results[n]["steps"] for k in ("rtl", "board", "synth")) for n in order)
    gate = [n for n in order if "gate" in results[n]["steps"]]
    tools = versions()                         # a tool not found here keeps the version of the last record
    if out_path.exists():
        last = json.loads(out_path.read_text()).get("tools", {})
        tools = {k: v or last.get(k) for k, v in tools.items()}
    out_path.write_text(json.dumps(dict(
        description="the RTL path of the BIST designs on this machine: RTL simulation, board-top simulation, Yosys "
                    "synthesis for the ECP5 (synthesis checkpoint) and gate-level simulation of that netlist",
        tools=tools, device="LFE5U-85F (ULX3S), synth_ecp5 -nobram", all_pass=allok,
        cases_recorded=len(order), cases_in_manifest=len(manifest),
        gate_level=dict(run=len(gate), not_run=[n for n in order if n not in gate]),
        cases=[results[n] for n in order]), indent=1))
    print(f"{'ALL PASS' if allok else 'NOT ALL PASS'} ({len(order)} of {len(manifest)} cases, gate level for "
          f"{len(gate)}) in {time.time() - t0:.0f} s; wrote {out_path.relative_to(REPO)}")
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
