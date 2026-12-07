"""The manifest of the ECP5 bitstreams: per case the utilisation and the maximum frequency nextpnr reports, the
SHA-256 of the bitstream, of the routed configuration (uncompressed; the repository keeps it gzip-compressed) and
of the synthesis checkpoint it was built from (which must equal the SHA-256 hardware/impl/flow_cpu.py recorded when it
wrote and simulated that checkpoint), and the round trip of the bitstream: ecpunpack, then ecppack again, must give
back the same bitstream, byte for byte.

    python hardware/impl/ecp5/collect.py <folder of pnr.sh outputs> [tools.json]     # writes <folder>/manifest.json
"""
import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
IMPL = REPO / "hardware" / "impl"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest() if Path(path).exists() else None


def main(argv):
    folder = Path(argv[0])
    tools = json.loads(Path(argv[1]).read_text()) if len(argv) > 1 and Path(argv[1]).exists() else {}
    flow = json.loads((IMPL / "records" / "flow_cpu.json").read_text())
    synth = {c["name"]: c["steps"].get("synth", {}) for c in flow["cases"]}
    cases = json.loads((IMPL / "bist" / "cases.json").read_text())["cases"]
    rows = []
    for i, c in enumerate(cases):
        n = c["name"]
        rep = folder / f"{n}.report.json"
        if not rep.exists():
            continue
        r = json.loads(rep.read_text())
        util = {k: dict(used=v.get("used"), available=v.get("available")) for k, v in r.get("utilization", {}).items()
                if v.get("used")}
        fmax = {k: dict(achieved_mhz=round(v.get("achieved", 0), 2), constraint_mhz=round(v.get("constraint", 0), 2))
                for k, v in r.get("fmax", {}).items()}
        rt = folder / f"{n}.roundtrip"
        rows.append(dict(
            name=n, case_id=i + 1, led_case=(i + 1) % 16, bitstream=f"{n}.bit", routed_config=f"{n}.config.gz",
            report=f"{n}.report.json", nextpnr_log=f"{n}.nextpnr.log.gz",
            bitstream_bytes=(folder / f"{n}.bit").stat().st_size, bitstream_sha256=sha(folder / f"{n}.bit"),
            routed_config_sha256=sha(folder / f"{n}.config"), checkpoint=f"hardware/impl/ecp5/netlists/{n}.json.gz",
            checkpoint_sha256=sha(IMPL / "ecp5" / "netlists" / f"{n}.json.gz"),
            checkpoint_sha256_at_synthesis=synth.get(n, {}).get("checkpoint_sha256"),
            roundtrip_identical=(rt.read_text().strip() == "same") if rt.exists() else None,
            fmax=fmax,
            timing_met=all(v["achieved_mhz"] >= v["constraint_mhz"] for v in fmax.values()) if fmax else None,
            utilization=util, expected_crc32=c["expected_crc32"], transactions=c["transactions"]))
    man = dict(description="ECP5 bitstreams of the BIST designs for the ULX3S (LFE5U-85F-6BG381C): nextpnr-ecp5 and "
                           "ecppack on the synthesis checkpoints of hardware/impl/ecp5/netlists "
                           "(hardware/impl/ecp5/pnr.sh)",
               device="LFE5U-85F", package="CABGA381", speed=6, board="ULX3S", clock_mhz=25, tools=tools, cases=rows)
    (folder / "manifest.json").write_text(json.dumps(man, indent=1))
    # a checkpoint whose synthesis record is not in the repository yet is listed with checkpoint_sha256_at_synthesis
    # null; every recorded one must be the checkpoint placed
    ok = all(r["timing_met"] and r["roundtrip_identical"] is not False and
             r["checkpoint_sha256_at_synthesis"] in (None, r["checkpoint_sha256"]) for r in rows)
    unrec = [r["name"] for r in rows if r["checkpoint_sha256_at_synthesis"] is None]
    print(f"{len(rows)} bitstreams; timing met, round trips identical and checkpoints unchanged: {ok}"
          + (f"; no synthesis record yet: {', '.join(unrec)}" if unrec else ""))
    return 0 if ok and rows else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
