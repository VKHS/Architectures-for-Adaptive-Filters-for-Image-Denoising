# 9. From simulation to devices: BIST designs, ECP5 bitstreams, Versal RTL and HLS flows

[Contents](../README.md#contents) · previous: [8. ONNX models and HDF5 bundles](08-onnx-and-hdf5.md) · next:
[References](references.md)

The chapters before this one check every architecture **in simulation**, word for word against the bit-accurate
models. This chapter takes the 17 smoke cases ([`smoke/smoke.py`](../smoke/README.md)) to devices, along two
routes: the **RTL flow** (the Verilog of [`rtl/`](../rtl)) and the **HLS flow** (the C++ of [`hls/`](../hls)), to a
Lattice ECP5 on a ULX3S board and to an AMD Versal VE2302. Each case becomes a **built-in self-test (BIST)
design**: the stimulus and the expected words of the case sit in on-chip ROM, and the design checks its own output,
so the module that passes in simulation reports the same verdict, the same CRC-32 and the same cycle count on the
hardware. Everything lives in [`impl/`](../impl/README.md); every number below is in a record of
[`impl/records`](../impl/records) or in the manifest of [`impl/ecp5/bitstreams`](../impl/ecp5/bitstreams), and
[`impl/RESULTS.md`](../impl/RESULTS.md) tabulates all of them.

<p align="center"><img src="../figures/impl/flows.png" width="100%"></p>

| step | tool | run | record |
|---|---|---|---|
| BIST designs at RTL; board top at RTL with its UART line | Icarus Verilog 12 | locally | [`flow_cpu.json`](../impl/records/flow_cpu.json), [`logs/`](../impl/records/logs) |
| synthesis for the ECP5: the checkpoints | Yosys 0.71 `synth_ecp5` | locally | [`impl/ecp5/netlists`](../impl/ecp5/netlists), SHA-256 in the record |
| gate-level simulation of every checkpoint | Icarus Verilog, ECP5 cell models | locally | `gate` in [`flow_cpu.json`](../impl/records/flow_cpu.json) |
| HLS C simulation: exact-width `ap_int` and 64-bit integers | g++ 13 | locally | [`hls_csim.json`](../impl/records/hls_csim.json) |
| the Versal wrappers over AXI4-Lite | Icarus Verilog | locally | [`versal_wrappers.json`](../impl/records/versal_wrappers.json) |
| place and route, bitstreams, round trip | nextpnr-ecp5, Project Trellis | GitHub Actions ([`bitstreams.yml`](../.github/workflows/bitstreams.yml)) | [`manifest.json`](../impl/ecp5/bitstreams/manifest.json) |
| Vivado projects and device images; Vitis HLS synthesis and co-simulation | Vivado, Vitis HLS | scripted ([`impl/versal/run.sh`](../impl/versal/run.sh)) | `versal_rtl.json`, `versal_hls.json` once run |

The BIST designs at RTL, the HLS C simulations and the wrapper checks also run on every push (job `bist` of
[`ci.yml`](../.github/workflows/ci.yml)).

<p align="center"><img src="../figures/impl/evidence.png" width="100%"></p>

## 9.1 The BIST design

[`impl/bist/gen_bist.py`](../impl/bist/gen_bist.py) runs every smoke case once through
[`afarch/hwrun.py`](../afarch/hwrun.py), captures the stimulus that the case's testbench would get and the words
the bit-accurate model returns, and writes one Verilog module per case,
[`impl/bist/cases/bist_<case>.v`](../impl/bist/cases), with the same ports for every case. The manifest
[`impl/bist/cases.json`](../impl/bist/cases.json) lists, per case, the scenario top, the engine, the parameters,
the stimulus and the checked words and the expected CRC-32.

<p align="center"><img src="../figures/impl/bist_architecture.png" width="100%"></p>

- **Stimulus player.** A ROM holds the stimulus, read one cycle ahead of its use so that it maps to a synchronous
  memory. A 16-bit LFSR ($x^{16}+x^{14}+x^{13}+x^{11}+1$, seed `0xACE1`) withholds the input on about one cycle in
  ten, so the scenario top sees idle cycles as in the regression testbenches; a sample stays on the bus while
  `in_ready` is low. Three players cover the six scenarios: **IMG** (A, C) streams the frame pass after pass,
  **DE** (D, E) waits for every output of a pass before the next one and, for a gated later pass, takes the taps
  from the previous pass's output (a RAM, `prevbuf`), and **STEP** (B, F) plays steps
  `{mode, flush, pixel, reference}`, a flush being a one-cycle pulse and 80 quiet cycles.
- **Checker.** Every output word is formed as in the smoke test (the pixel; bias and pixel for B; flag and pixel
  for D and E), compared with the expected word, read from a second ROM one cycle ahead, and folded into a CRC-32
  (reflected polynomial `0xEDB88320`, the CRC of `zlib.crc32` over the words as little-endian 32-bit integers).
  Only the last pass is checked for the multi-pass cases, where the earlier passes are the learning. `done` rises
  with the last output word of the run; `pass` requires no wrong word, the expected number of checked words, the
  expected CRC and no word after the last one. A watchdog ends the run with `timeout` after $2^{20}$ cycles without
  an input or an output.

<p align="center"><img src="../figures/impl/bist_waveforms.png" width="100%"></p>

The waveforms come from the VCD of [`impl/sim/tb_bist.v`](../impl/sim/tb_bist.v), read by
[`impl/sim/waveform.py`](../impl/sim/waveform.py) into [`impl/records/waveforms`](../impl/records/waveforms). In
C_df the scenario top takes a row into one of its two row buffers; with both full (128 pixels in), `in_ready`
falls until the first row has been through the high-band phase and the canceller, whose first output word comes
204 cycles after reset. D_gated_df shows the first of the three passes of the DE player, F_online the STEP player
with one output word per step.

## 9.2 The RTL flow to the ECP5

```bash
python impl/flow_cpu.py                  # 1 RTL, 2 board top, 3 synthesis checkpoint, 4 gate level; impl/records
bash impl/ecp5/pnr.sh C_df               # 5-6 place, route and pack one checkpoint (nextpnr-ecp5, ecppack)
python impl/report.py                    # impl/RESULTS.md
```

1. **RTL.** [`impl/sim/tb_bist.v`](../impl/sim/tb_bist.v) releases reset, waits for `done` and prints the result:
   `BIST C_df PASS crc=e9006fc3 exp=e9006fc3 words=384/384 bad=0 first_bad=none cycles=1224 timeout=0`.
2. **Board top.** [`impl/ecp5/ulx3s_bist.v`](../impl/ecp5/ulx3s_bist.v) adds a power-on reset of $2^8$ cycles, a
   restart on FIRE1, the LEDs and [`impl/ecp5/uart_status.v`](../impl/ecp5/uart_status.v), which sends the result
   at 115200 baud when the test ends and every 0.67 s after that. [`impl/sim/tb_ulx3s.v`](../impl/sim/tb_ulx3s.v)
   decodes the line.
3. **Synthesis checkpoint.** Yosys `synth_ecp5 -nobram` of the board top; the JSON netlist, gzip-compressed, is
   [`impl/ecp5/netlists/<case>.json.gz`](../impl/ecp5/netlists), and its SHA-256 is recorded. The ROMs and RAMs
   stay out of block RAM, so every cell of the netlist has a simulation model, and the source attributes are
   removed, so the checkpoint is the same file on every machine.
4. **Gate level.** The Verilog netlist written from the checkpoint of step 3 (Yosys `read_json`,
   `write_verilog`), with the ECP5 cell models of Yosys and
   [`impl/sim/ecp5_mult18x18d_sim.v`](../impl/sim/ecp5_mult18x18d_sim.v) (the 18 × 18 multiplier, which Yosys
   ships without a model), runs in the board testbench and must give the LEDs, the CRC, the word count and the clock
   cycle of `done` of step 2. The nets wider than 32 bits are split into single bits (`splitnets`): Icarus Verilog
   keeps a net with one driver per bit as one vector and passes the whole vector on at every bit change, which
   made the 1920-bit adder-tree input of E_rowblock cost seconds per clock cycle. The record keeps the SHA-256 of
   the simulated netlist next to that of the checkpoint.
5. **Place and route** (GitHub Actions). `nextpnr-ecp5 --85k --package CABGA381 --speed 6` with the 25 MHz clock of
   [`impl/ecp5/ulx3s_v20.lpf`](../impl/ecp5/ulx3s_v20.lpf) as the constraint; the routed design (`<case>.config`,
   the route checkpoint) and the report.
6. **Bitstream.** `ecppack --compress`; `ecpunpack` and `ecppack` again must return the same bytes, and the
   checkpoint placed must be the checkpoint simulated (the same SHA-256). The workflow commits the bitstreams, the
   routed configurations and the logs (gzip), the reports and [`manifest.json`](../impl/ecp5/bitstreams/manifest.json)
   to [`impl/ecp5/bitstreams`](../impl/ecp5/bitstreams).

<p align="center"><img src="../figures/impl/board_ulx3s.png" width="100%"></p>

On the board: `openFPGALoader -b ulx3s impl/ecp5/bitstreams/<case>.bit`. LED 0 is `done`, LED 1 `pass`, LED 2
`fail`, LED 3 a heartbeat and LEDs 7..4 the case number (its position in `cases.json` modulo 16); a terminal on
the board's USB serial port at 115200 baud shows the status line of step 2. FIRE1 runs the test again.

<p align="center"><img src="../figures/impl/ecp5_resources.png" width="100%"></p>

The cell counts are those of the checkpoints: the stimulus and the expected words are in LUT ROM, so the BIST adds
LUTs in proportion to the words of the case; the multipliers and the LUT RAM are those of the architecture
([chapter 3](03-engines.md)). The maximum frequencies are nextpnr's estimates after routing; the designs run at the
25 MHz of the board.

## 9.3 The HLS flow

[`impl/hls/bist_hls.cpp`](../impl/hls/bist_hls.cpp) is the same BIST around the scenario's HLS top of
[`hls/src`](../hls/src): a function `bist_hls_top` with the block handshake `ap_ctrl_hs` and five `ap_vld` outputs
(`crc`, `nchk`, `nbad`, `first_bad`, `pass`), which drives the HLS top as the testbenches of [`hls/tb`](../hls/tb)
do and checks every word. The stimulus and the expected words of a case are in
[`impl/hls/cases/<case>.h`](../impl/hls/cases); `impl/hls/cases/bist_<case>.cpp` and `tb_<case>.cpp` are the
design and the testbench, one file each, for g++ and for Vitis HLS.

```bash
python impl/hls/run_csim.py --ap-types <folder of ap_int.h>   # ap_int of exact widths, and 64-bit integers
```

The `ap_int` build gives every signal the width Vitis HLS synthesizes; both builds pass every case with the CRC of
the RTL. On a machine with Vitis HLS, [`impl/versal/hls/run_hls.tcl`](../impl/versal/hls/run_hls.tcl) runs the C
simulation, the C synthesis (10 ns clock), the C/RTL co-simulation and the IP export of a case.

## 9.4 The Versal VE2302 designs

<p align="center"><img src="../figures/impl/versal_block_designs.png" width="100%"></p>

One block design ([`impl/versal/common/af_versal.tcl`](../impl/versal/common/af_versal.tcl)): the CIPS with one PL
clock (`pl0_ref_clk`, 100 MHz), one PL reset and the LPD master port; a processor system reset; a SmartConnect;
and the BIST module as a module reference, with its registers at `0x8000_0000`. In the RTL flow the module
([`versal_bist_rtl.v`](../impl/versal/rtl/versal_bist_rtl.v)) holds the case's BIST design, the same module as on
the ULX3S; in the HLS flow ([`versal_bist_hls.v`](../impl/versal/hls/versal_bist_hls.v)) it holds the RTL that
Vitis HLS generates and a controller that starts it and latches its outputs. Both report through the register file
[`axil_status.v`](../impl/versal/common/axil_status.v); a write of 1 to CONTROL runs the test again.

```bash
bash impl/versal/run.sh all              # Vivado and Vitis HLS: projects, checkpoints, reports, device images
python impl/versal/collect.py            # impl/records/versal_rtl.json, versal_hls.json
xsdb impl/versal/read_status.tcl build/versal/rtl/C_df/C_df.pdi
python impl/versal/check_wrappers.py     # without Vivado: both wrappers in Icarus Verilog
```

Per case the builds write `post_synth.dcp` and `post_route.dcp` (the Vivado checkpoints), the utilization,
timing, clock, power, DRC and methodology reports, `summary.txt` (worst setup and hold slack) and the device image
`<case>.pdi`; the RTL flow also synthesizes the BIST module out of context and simulates its functional netlist in
xsim with [`impl/sim/tb_bist.v`](../impl/sim/tb_bist.v). The default part is `xcve2302-sfva784-1LP-e-S`;
`AF_BOARD=<board_part>` starts the CIPS from the board's preset (DDR, MIO, boot). Without Vivado,
[`check_wrappers.py`](../impl/versal/check_wrappers.py) runs both wrappers as the processor sees them
([`impl/sim/tb_versal_axil.v`](../impl/sim/tb_versal_axil.v)): it polls STATUS, reads all sixteen registers,
restarts the test and reads them again. The RTL wrapper runs the real BIST design and must give the CRC and the
cycle count of step 1; the HLS controller runs with a stand-in for the generated RTL
([`impl/sim/mock_bist_hls_top.v`](../impl/sim/mock_bist_hls_top.v)), which checks the controller and the
registers but no arithmetic: the arithmetic of the HLS code is checked by the C simulation and, on a machine with
Vitis HLS, by the co-simulation.

## 9.5 The transaction-level cores of hardware/

[`hardware/`](../hardware/README.md) holds the six transaction-level cores that map the algorithms of the
companion repository one to one: one serial LMS engine for A, C, D, E and F and a sign-error bias estimator for B,
one sample per transaction with every regressor latched. [`hardware/impl`](../hardware/impl/README.md) takes them
through the same flows: a BIST design per core, replaying the golden transactions of
[`hardware/vectors`](../hardware/vectors) with back-pressure on the result; the board top, the synthesis
checkpoints and the gate-level simulation; the ECP5 bitstreams
([`hardware-bitstreams.yml`](../.github/workflows/hardware-bitstreams.yml)); an HLS C++ version of the cores
([`hardware/impl/hls/cores.h`](../hardware/impl/hls/cores.h)), checked in C simulation with and without the
undefined-behaviour sanitizer; and the same Versal block design. Its records and tables are in
[`hardware/impl/RESULTS.md`](../hardware/impl/RESULTS.md).

<p align="center"><img src="../hardware/figures/impl/evidence.png" width="100%"></p>

## 9.6 What this does and does not show

- Every BIST design passes at RTL and on the board top, with the status line its UART sends, and the netlist of
  its synthesis checkpoint gives, at gate level, the LEDs, the CRC, the word count and the clock cycle of `done`
  of the RTL run; [`impl/RESULTS.md`](../impl/RESULTS.md) lists the runs case by case.
- Every checkpoint is placed, routed and packed into a bitstream by the workflow, which checks the round trip of
  the bitstream and that the checkpoint placed is the checkpoint simulated; the manifest gives the timing of each
  against the 25 MHz clock of the board.
- The HLS C++ passes the same checks in C simulation, with the exact widths of synthesis.
- The Versal wrappers and their register file work as the processor sees them.
- Not shown here: a measurement on a board (the bitstreams are ready for one), the Vivado and Vitis HLS builds
  (the scripts write their records into `impl/records` through `collect.py`, and
  [`report.py`](../impl/report.py) adds them to `RESULTS.md`), and power. The ECP5 frequencies are nextpnr's
  timing estimates.
