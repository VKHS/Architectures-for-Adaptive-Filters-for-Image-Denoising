"""Waveforms of BIST runs for the figures: runs impl/sim/tb_bist.v with a VCD dump (top-level signals of the BIST
design), reads the signals the figures show and writes them, as value changes per clock cycle, to
impl/records/waveforms/<case>.json: the first cycles after reset (the handshake at the input, the idle cycles,
the first outputs), the last cycles before done, and the count of checked words over the whole run.

    python impl/sim/waveform.py                     # the cases of the figures: one per stimulus style
    python impl/sim/waveform.py C_df --head 260 --tail 60
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
IMPL = REPO / "impl"
OUT = IMPL / "records" / "waveforms"
BUILD = REPO / "build" / "impl" / "waves"
TOOLS = Path(os.environ["AF_TOOLS"]) if os.environ.get("AF_TOOLS") else None
CASES = ("C_df", "D_gated_df", "F_online")          # an IMG, a DE and a STEP stimulus player
SIGNALS = ("rst", "in_valid", "in_ready", "coin", "fire", "out_valid", "chk", "nchk", "nout", "k", "p", "st",
           "done", "pass", "nbad", "crc_r")
PERIOD_PS = 10000                                     # the 100 MHz clock of tb_bist.v, in the VCD's 1 ps unit


def env():
    e = dict(os.environ)
    if TOOLS:
        e["PATH"] = f"{TOOLS}:{e['PATH']}"
    return e


def rtl_sources():
    out = []
    for d in ("common", "engines", "scenarios"):
        out += sorted(str(p.relative_to(REPO)) for p in (REPO / "rtl" / d).glob("*.v"))
    return out


def read_vcd(path, wanted):
    """Value changes of the wanted signals of the BIST scope: {name: [(time_ps, int or None), ...]}."""
    ids, width, scope, t = {}, {}, [], 0
    changes = {w: [] for w in wanted}
    with open(path) as f:
        for ln in f:
            ln = ln.strip()
            if ln.startswith("$scope"):
                scope.append(ln.split()[2])
            elif ln.startswith("$upscope"):
                scope.pop()
            elif ln.startswith("$var") and len(scope) == 2:          # tb_bist.dut
                parts = ln.split()
                name = parts[4]
                if name in wanted:
                    ids.setdefault(parts[3], []).append(name)
                    width[name] = int(parts[2])
            elif ln.startswith("#"):
                t = int(ln[1:])
            elif ln and ln[0] in "01xzXZ" and ln[1:] in ids:
                for n in ids[ln[1:]]:
                    changes[n].append((t, int(ln[0]) if ln[0] in "01" else None))
            elif ln.startswith("b") and len(ln[1:].split()) == 2:     # (an empty string parameter has no value)
                v, code = ln[1:].split()
                if code in ids:
                    val = None if re.search("[xzXZ]", v) else int(v, 2)
                    for n in ids[code]:
                        changes[n].append((t, val))
    return changes, width


def at_cycles(changes, t0, cycles):
    """The value of a signal at the rising edge of each clock cycle (sampled just before the edge)."""
    out, i, v = [], 0, None
    for c in range(cycles):
        t = t0 + c * PERIOD_PS
        while i < len(changes) and changes[i][0] < t:
            v = changes[i][1]
            i += 1
        out.append(v)
    return out


def wave(name, head, tail):
    BUILD.mkdir(parents=True, exist_ok=True)
    exe, vcd = BUILD / f"{name}.vvp", BUILD / f"{name}.vcd"
    subprocess.run(["iverilog", "-g2005", "-Wno-timescale", "-Wno-implicit-dimensions", "-I", "rtl/common", "-s",
                    "tb_bist", f"-DBIST=bist_{name}", "-o", str(exe), *rtl_sources(), f"impl/bist/cases/bist_{name}.v",
                    "impl/sim/tb_bist.v"], cwd=REPO, check=True, env=env())
    r = subprocess.run(["vvp", "-n", str(exe), f"+vcd={vcd}"], cwd=REPO, capture_output=True, text=True, env=env(),
                       check=True)
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("BIST ")][0]
    ch, width = read_vcd(vcd, SIGNALS)
    # the first rising edge after reset falls: rst goes low on a falling edge (tb_bist.v), so 5 ns later
    t_rel = [t for t, v in ch["rst"] if v == 0][0] + PERIOD_PS // 2
    t_done = [t for t, v in ch["done"] if v == 1][0]
    n_cyc = (t_done - t_rel) // PERIOD_PS + 1
    sig = [s for s in SIGNALS if s != "rst" and ch[s]]
    if head is None:                                  # up to 60 cycles past the first output word
        t_out = [t for t, v in ch["out_valid"] if v == 1 and t > t_rel][0]
        head = min((t_out - t_rel) // PERIOD_PS + 60, 400)
    head_w = {s: at_cycles(ch[s], t_rel - 4 * PERIOD_PS, head + 4) for s in sig + ["rst"]}
    t_tail = t_rel + max(n_cyc - tail, 0) * PERIOD_PS
    tail_w = {s: at_cycles(ch[s], t_tail, tail + 6) for s in sig}
    # output words and checked words against the cycle, at every change
    steps = {s: [((t - t_rel) // PERIOD_PS, v) for t, v in ch[s] if t >= t_rel] for s in ("nout", "nchk")}
    out = dict(name=name, result=line, cycles_to_done=n_cyc, signals=sig, widths={s: width.get(s) for s in sig},
               head=dict(first_cycle=-4, values=head_w), tail=dict(first_cycle=max(n_cyc - tail, 0), values=tail_w),
               nout_steps=steps["nout"], nchk_steps=steps["nchk"])
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(out, separators=(",", ":")))
    vcd.unlink()
    print(f"{name:16s} {n_cyc} cycles  wrote {(OUT / (name + '.json')).relative_to(REPO)}")


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", nargs="*")
    ap.add_argument("--head", type=int, default=None, help="cycles after reset (default: to 60 past the first output)")
    ap.add_argument("--tail", type=int, default=48)
    a = ap.parse_args(argv)
    for c in a.cases or CASES:
        wave(c, a.head, a.tail)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
