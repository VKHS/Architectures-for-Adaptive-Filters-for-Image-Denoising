# impl/: the smoke cases as built-in self-tests, on an ECP5 board and on a Versal VE2302

[Repository](../README.md) · [Chapter 9](../docs/09-implementation.md) · [Results tables](RESULTS.md)

The 17 smoke cases of [`smoke/smoke.py`](../smoke/README.md), each as a **BIST design**: the case's stimulus and
the words of the bit-accurate model in on-chip ROM, the scenario top of [`rtl/scenarios`](../rtl/README.md) or
of [`hls/src`](../hls/README.md), and a checker that compares every output word and folds it into a CRC-32. The
**RTL flow** takes the designs to bitstreams for a ULX3S board (Lattice ECP5) and to device images for a Versal
VE2302; the **HLS flow** takes the HLS C++ version through Vitis HLS to the same Versal block design.
[Chapter 9](../docs/09-implementation.md) explains every step with its figures; [`RESULTS.md`](RESULTS.md)
tabulates every record ([`report.py`](report.py)).

| path | what |
|---|---|
| [`bist/gen_bist.py`](bist/gen_bist.py) | writes `bist/cases/bist_<case>.v`, `hls/cases/`, `versal/cases/` and the manifest `bist/cases.json` |
| [`flow_cpu.py`](flow_cpu.py) | per case: 1 RTL, 2 board top with its UART line, 3 Yosys synthesis checkpoint, 4 gate-level simulation of it |
| [`sim/`](sim) | testbenches (BIST, board top, Versal wrappers), the MULT18X18D model, the HLS stand-in, `waveform.py` |
| [`ecp5/`](ecp5) | the board top, the UART, the pins, `pnr.sh`, `collect.py`, the checkpoints (`netlists/`), the bitstreams (`bitstreams/`) |
| [`hls/`](hls) | `bist_hls.cpp`, `tb_bist_hls.cpp`, `run_csim.py`, the cases |
| [`versal/`](versal) | the wrappers and the register file, the Vivado and Vitis HLS scripts, `run.sh`, `read_status.tcl`, `collect.py`, `check_wrappers.py` |
| [`records/`](records) | `flow_cpu.json` (and one file per case), `hls_csim.json`, `versal_wrappers.json`, `waveforms/`, `logs/<case>/` |

```bash
python impl/bist/gen_bist.py                  # the BIST designs and the manifest
python impl/flow_cpu.py                       # steps 1 to 4 for every case (AF_TOOLS: folder of iverilog and yosys)
python impl/hls/run_csim.py --ap-types <dir>  # the HLS BIST designs in C simulation, ap_int and int64
python impl/versal/check_wrappers.py          # the Versal wrappers over AXI4-Lite, in Icarus Verilog
python impl/sim/waveform.py                   # the waveforms of chapter 9
python impl/report.py                         # RESULTS.md
bash impl/ecp5/pnr.sh C_df                    # place, route and pack one checkpoint (nextpnr-ecp5, ecppack)
bash impl/versal/run.sh all                   # with Vivado and Vitis HLS: projects, checkpoints, device images
```

The bitstreams are built by the workflow [`bitstreams.yml`](../.github/workflows/bitstreams.yml), which commits
them to [`ecp5/bitstreams`](ecp5/bitstreams) with their manifest; the BIST designs at RTL, the HLS C simulations
and the wrapper checks run on every push (job `bist` of [`ci.yml`](../.github/workflows/ci.yml)). The
transaction-level cores of [`hardware/`](../hardware/README.md) have the same flows in
[`hardware/impl`](../hardware/impl/README.md).
