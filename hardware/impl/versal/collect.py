"""Gathers the results of hardware/impl/versal/run.sh into hardware/impl/records/versal_rtl.json and
hardware/impl/records/versal_hls.json:
per case the timing (worst setup and hold slack), the resources after implementation, the device image and its
SHA-256, the post-synthesis functional simulation (RTL flow), and the C simulation, synthesis estimates and C/RTL
co-simulation of Vitis HLS (HLS flow). Cases without a build folder are left out.

    python hardware/impl/versal/collect.py
"""
import hashlib
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
REC = REPO / "hardware" / "impl" / "records"
BUILD = REPO / "build" / "versal"
ROWS = {"CLB LUTs": "luts", "CLB Registers": "registers", "DSP Slices": "dsp", "DSPs": "dsp", "Block RAM Tile": "bram",
        "URAM": "uram", "CARRY8": "carry8", "LOOKAHEAD8": "lookahead8"}


def summary(path):
    out = {}
    if path.exists():
        for ln in path.read_text().splitlines():
            if "=" in ln:
                k, v = (s.strip() for s in ln.split("=", 1))
                out[k] = v
    return out


def utilization(path):
    """The used count of the main resource rows of a report_utilization table."""
    out = {}
    if not path.exists():
        return out
    for ln in path.read_text().splitlines():
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0] in ROWS and ROWS[cells[0]] not in out:
            try:
                out[ROWS[cells[0]]] = float(cells[1]) if "." in cells[1] else int(cells[1])
            except ValueError:
                pass
    return out


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def bist_line(path, prefix):
    if not path.exists():
        return None
    lines = [ln.strip() for ln in path.read_text().splitlines() if ln.strip().startswith(prefix)]
    return lines[-1] if lines else None


def hls_reports(hls):
    """Vitis HLS: C simulation line, latency and resources of csynth.xml, co-simulation verdict."""
    out = {}
    sol = hls / "sol"
    xml = sol / "syn" / "report" / "csynth.xml"
    if xml.exists():
        t = xml.read_text()
        for tag in ("Best-caseLatency", "Worst-caseLatency", "EstimatedClockPeriod", "BRAM_18K", "DSP", "FF", "LUT",
                    "URAM"):
            m = re.search(rf"<{tag}>([^<]+)</{tag}>", t)
            if m:
                out[tag] = m.group(1)
    cos = sol / "sim" / "report"
    rpt = sorted(cos.glob("*cosim.rpt")) if cos.exists() else []
    if rpt:
        txt = rpt[0].read_text()
        out["cosim"] = "Pass" if re.search(r"\|\s*Verilog\s*\|\s*Pass", txt) else "see " + str(rpt[0].relative_to(REPO))
    return out


def main():
    manifest = json.loads((REPO / "hardware" / "impl" / "bist" / "cases.json").read_text())["cases"]
    for flow in ("rtl", "hls"):
        rows = []
        for c in manifest:
            n = c["name"]
            d = BUILD / flow / n / ("vivado" if flow == "hls" else "")
            if not d.exists():
                continue
            s = summary(d / "summary.txt")
            row = dict(name=n, expected_crc32=c["expected_crc32"], **s,
                       utilization=utilization(d / "utilization_impl.rpt"),
                       pdi_sha256=sha(d / f"{n}.pdi"))
            if flow == "rtl":
                row["funcsim"] = bist_line(d / "funcsim" / "xsim.log", "BIST ")
                row["funcsim_pass"] = bool(row["funcsim"] and " PASS " in row["funcsim"]
                                           and f"crc={c['expected_crc32']}" in row["funcsim"])
            else:
                hls = BUILD / "hls" / n / "hls"
                row["hls"] = hls_reports(hls)
                row["hls_csim"] = bist_line(BUILD / "hls" / f"{n}.hls.log", "HLS BIST")
            rows.append(row)
        if rows:
            out = REC / f"versal_{flow}.json"
            out.write_text(json.dumps(dict(description=f"Versal {flow.upper()} flow of the BIST designs "
                                           "(hardware/impl/versal/run.sh), gathered by hardware/impl/versal/collect.py",
                                           cases=rows), indent=1))
            print("wrote", out.relative_to(REPO), f"({len(rows)} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
