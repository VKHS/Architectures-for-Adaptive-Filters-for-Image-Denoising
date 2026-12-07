# hardware/impl: the six cores as built-in self-tests, on an ECP5 board and on a Versal VE2302

[hardware/](../README.md) · [Results tables](RESULTS.md) · [Verification](../docs/verification.md) ·
[Repository](../../README.md) · [Chapter 9](../../docs/09-implementation.md)

This folder takes the six cores of [`../rtl`](../rtl), in the configurations of their testbenches
([`../tb`](../tb)), from simulation to devices, twice: as **RTL**, and as **HLS C++** with the same
arithmetic. Each core is wrapped in a **built-in self-test (BIST) design** that replays the golden transactions of
[`../vectors`](../vectors) from on-chip ROM and checks every output, so the same module that passes in simulation
reports its own result on the hardware: on the LEDs and the UART of a ULX3S board (Lattice ECP5), and in AXI4-Lite
registers on a Versal VE2302.

<p align="center"><img src="../figures/impl/flows.png" width="100%"></p>

What has been run, and where:

| step | tool | where | record |
|---|---|---|---|
| BIST designs at RTL, board top at RTL with its UART line | Icarus Verilog 12 | locally | [`records/flow_cpu.json`](records/flow_cpu.json), [`records/logs`](records/logs) |
| synthesis for the ECP5, the checkpoints | Yosys 0.71 `synth_ecp5` | locally | [`ecp5/netlists`](ecp5/netlists), SHA-256 in the record |
| gate-level simulation of every checkpoint | Icarus Verilog + ECP5 cell models | locally | `gate` in [`records/flow_cpu.json`](records/flow_cpu.json) |
| HLS C simulation, optimized and with the UB sanitizer | g++ 13 | locally | [`records/hls_csim.json`](records/hls_csim.json) |
| Versal wrappers over AXI4-Lite | Icarus Verilog | locally | [`records/versal_wrappers.json`](records/versal_wrappers.json) |
| place and route, bitstreams, round trip | nextpnr-ecp5, Project Trellis | GitHub Actions ([`hardware-bitstreams.yml`](../../.github/workflows/hardware-bitstreams.yml)) | [`ecp5/bitstreams/manifest.json`](ecp5/bitstreams/manifest.json) |
| Vivado projects, device images; Vitis HLS synthesis and co-simulation | Vivado, Vitis HLS | scripted: [`versal/run.sh`](versal/run.sh) | `records/versal_rtl.json`, `records/versal_hls.json` once run |

Every number on these pages is in a record; [`RESULTS.md`](RESULTS.md) tabulates all of them
([`report.py`](report.py)). The BIST designs, the HLS C simulations and the Versal wrappers also run on every push
(job `bist` of [`hardware.yml`](../../.github/workflows/hardware.yml)).

<p align="center"><img src="../figures/impl/evidence.png" width="100%"></p>

## 1. The BIST designs

[`gen_bist.py`](gen_bist.py) writes, per core, `bist/bist_<case>.v` from the golden vectors and the parameters of
the core's testbench:

| case | core | configuration (as in `hardware/tb`) | transactions |
|---|---|---|---:|
| A_notch | [`scenario_a_notch`](../rtl/scenario_a_notch.v) | 2 taps (cos, sin), $\mu=2^{-3}$ | 104 |
| B_bias | [`scenario_b_bias`](../rtl/scenario_b_bias.v) | sign-error bias estimator, step $2^{-6}$ | 56 |
| C_periodic | [`scenario_c_periodic`](../rtl/scenario_c_periodic.v) | 4 taps, delay 2, $\mu=2^{-3}$ | 384 |
| D_self_tuning | [`scenario_d_self_tuning`](../rtl/scenario_d_self_tuning.v) | 5 × 5 window, 24 taps, start weight 170, $\mu=2^{-5}$ | 40 |
| E_line_enhancer | [`scenario_e_line_enhancer`](../rtl/scenario_e_line_enhancer.v) | 9 × 9 window, 5 × 5 hole, 56 taps, $\mu=2^{-5}$ | 144 |
| F_reference | [`scenario_f_reference`](../rtl/scenario_f_reference.v) | 1 tap, $\mu=2^{-3}$ | 210 |

<p align="center"><img src="../figures/impl/bist_architecture.png" width="100%"></p>

The ROM holds, for every transaction, the inputs (primary, target, previous row, slow offset, the adapt, gate and
row-start bits, the threshold, the packed references) and the four expected outputs (data, prediction, the 17-bit
error, the flag). A controller plays the protocol of the testbenches: it presents the transaction, waits for the
result (at most 512 cycles), compares the four outputs, then holds `out_ready` low for $(n \bmod 3)+1$ cycles,
during which the result must not change and no new input may be accepted, and acknowledges. Every result enters a
CRC-32 (reflected polynomial `0xEDB88320`, the CRC of `zlib.crc32`) as the words `{prediction, data}` and
`{flag, error}`. `pass` requires every transaction right, all of them checked, and the expected CRC; the ports
(`done`, `pass`, `timeout`, `crc`, `nchk`, `nbad`, `first_bad`, `cycles`, `exp_crc`, `exp_n`, `name`) are the
result.

<p align="center"><img src="../figures/impl/bist_waveforms.png" width="100%"></p>

The waveforms come from the VCD of [`sim/tb_bist.v`](sim/tb_bist.v)
([`sim/waveform.py`](sim/waveform.py), values per cycle in [`records/waveforms`](records/waveforms)). A
transaction takes about two clocks per tap: [`lms_serial`](../rtl/lms_serial.v) makes a filter pass and an update
pass, one multiply-accumulate per clock each.

## 2. The RTL flow to the ECP5 (ULX3S)

```bash
python3 hardware/impl/flow_cpu.py            # 1 RTL, 2 board top, 3 synthesis checkpoint, 4 gate level
python3 hardware/impl/sim/waveform.py        # the waveforms of the figure
bash hardware/impl/ecp5/pnr.sh A_notch       # 5-6 place, route and pack one checkpoint (nextpnr-ecp5, ecppack)
```

1. **RTL**: [`sim/tb_bist.v`](sim/tb_bist.v) runs the BIST design and prints its result.
2. **Board top**: [`ecp5/ulx3s_bist.v`](ecp5/ulx3s_bist.v) adds a power-on reset, a restart on FIRE1, the LEDs and
   [`ecp5/uart_status.v`](ecp5/uart_status.v), which sends the result at 115200 baud;
   [`sim/tb_ulx3s.v`](sim/tb_ulx3s.v) decodes the line.
3. **Synthesis**: Yosys `synth_ecp5 -nobram` of the board top. The JSON netlist, gzip-compressed, is the
   **synthesis checkpoint** ([`ecp5/netlists/<case>.json.gz`](ecp5/netlists)); its SHA-256 is recorded. ROMs stay
   in LUTs (no block RAM), so every cell of the netlist has a simulation model.
4. **Gate level**: the synthesized netlist with the ECP5 cell models of Yosys and
   [`sim/ecp5_mult18x18d_sim.v`](sim/ecp5_mult18x18d_sim.v), in the board testbench. It must give the LEDs, the
   CRC, the transaction count and the cycle of `done` of step 2, to the clock cycle.
5. **Place and route** (GitHub Actions): `nextpnr-ecp5 --85k --package CABGA381 --speed 6` with the 25 MHz clock
   of [`ecp5/ulx3s_v20.lpf`](ecp5/ulx3s_v20.lpf) as the constraint; the routed design (`.config`, the
   **route checkpoint**) and the report.
6. **Bitstream**: `ecppack --compress`; then `ecpunpack` and `ecppack` again must give the same bytes.

<p align="center"><img src="../figures/impl/board_ulx3s.png" width="100%"></p>

On the board: `openFPGALoader -b ulx3s hardware/impl/ecp5/bitstreams/<case>.bit`. The test runs at power-up and on
every press of FIRE1; LED 0 is `done`, LED 1 `pass`, LED 2 `fail`, LED 3 a heartbeat, LEDs 7..4 the case number
(1 to 6, the order of the table above). A terminal on the board's USB serial port at 115200 baud shows the line
of the simulation, e.g.

```text
BIST A_notch          PASS crc=3F720093 exp=3F720093 n=00000068 bad=00000000 cyc=00000468
```

<p align="center"><img src="../figures/impl/ecp5_resources.png" width="100%"></p>

## 3. The HLS flow

[`hls/cores.h`](hls/cores.h) writes the six cores in C++ with the types of the RTL (16-bit words, a 64-bit
accumulator) and the arithmetic of [`lms_serial.v`](../rtl/lms_serial.v) and
[`scenario_b_bias.v`](../rtl/scenario_b_bias.v); [`hls/bist_hls.cpp`](hls/bist_hls.cpp) is the BIST around them
(top `bist_hls_top`, block handshake `ap_ctrl_hs`, five `ap_vld` outputs), with the transactions of
[`hls/cases/<case>.h`](hls/cases). One file per case, `hls/cases/bist_<case>.cpp`, is the design for g++ and for
Vitis HLS; `hls/cases/tb_<case>.cpp` is the testbench of both.

```bash
python3 hardware/impl/hls/run_csim.py        # g++ -O2, and g++ with -fsanitize=undefined
```

The sanitizer build shows that no signed overflow, out-of-range shift or other undefined operation occurs on the
golden transactions, so the C simulation and the RTL Vitis HLS generates compute the same words. On a machine
with Vitis HLS, [`versal/hls/run_hls.tcl`](versal/hls/run_hls.tcl) runs the C simulation, the C synthesis, the
C/RTL co-simulation and the IP export of a case.

## 4. The Versal VE2302 designs

<p align="center"><img src="../figures/impl/versal_block_designs.png" width="100%"></p>

One block design ([`versal/common/af_versal.tcl`](versal/common/af_versal.tcl)): the CIPS with one PL clock
(`pl0_ref_clk`, 100 MHz), one PL reset and the LPD master port, a processor system reset, a SmartConnect, and the
BIST module as a module reference with its registers at `0x8000_0000`. The RTL flow's module
([`versal/rtl/versal_bist_rtl.v`](versal/rtl/versal_bist_rtl.v)) holds the case's BIST design; the HLS flow's
([`versal/hls/versal_bist_hls.v`](versal/hls/versal_bist_hls.v)) holds the RTL Vitis HLS generates and a
controller that starts it and latches its outputs. Both share the register file
[`versal/common/axil_status.v`](versal/common/axil_status.v) (ID, VERSION, CONTROL, STATUS, CRC, EXP_CRC, NCHK,
EXP_N, NBAD, FIRST_BAD, CYCLES, CLK_MHZ, NAME); a write of 1 to CONTROL runs the test again.

```bash
bash hardware/impl/versal/run.sh all         # Vivado (and Vitis HLS): projects, checkpoints, reports, PDIs
python3 hardware/impl/versal/collect.py      # records/versal_rtl.json, records/versal_hls.json
xsdb hardware/impl/versal/read_status.tcl build/versal/rtl/C_periodic/C_periodic.pdi
python3 hardware/impl/versal/check_wrappers.py   # without Vivado: the wrappers in Icarus Verilog
```

The builds write, per case, `post_synth.dcp` and `post_route.dcp` (the Vivado checkpoints), the utilization,
timing, clock, power, DRC and methodology reports, the device image `<case>.pdi`, and for the RTL flow the
post-synthesis functional netlist of the BIST module, simulated in xsim with [`sim/tb_bist.v`](sim/tb_bist.v). The
default part is `xcve2302-sfva784-1LP-e-S`; `AF_BOARD=<board_part>` starts the CIPS from the board's preset. Without
Vivado, [`versal/check_wrappers.py`](versal/check_wrappers.py) runs both wrappers in Icarus Verilog as the processor
sees them ([`sim/tb_versal_axil.v`](sim/tb_versal_axil.v)): the RTL wrapper with the real BIST design, the HLS
controller with a stand-in for the generated RTL ([`sim/mock_bist_hls_top.v`](sim/mock_bist_hls_top.v)).

## 5. Files

| path | what |
|---|---|
| [`gen_bist.py`](gen_bist.py) | writes `bist/`, `hls/cases/`, `versal/cases/` and `bist/cases.json` |
| [`bist/`](bist) | the six BIST designs and their manifest (`cases.json`: transactions, expected CRC-32, files) |
| [`sim/`](sim) | testbenches (BIST, board top, Versal wrappers), the MULT18X18D model, the HLS stand-in, `waveform.py` |
| [`ecp5/`](ecp5) | board top, UART, pins, `pnr.sh`, `collect.py`, the checkpoints (`netlists/`) and the bitstreams (`bitstreams/`) |
| [`hls/`](hls) | `cores.h`, `bist_hls.cpp`, `tb_bist_hls.cpp`, `run_csim.py`, the cases |
| [`versal/`](versal) | the wrappers, the register file, the Tcl flows, `run.sh`, `read_status.tcl`, `collect.py`, `check_wrappers.py` |
| [`records/`](records) | every result: `flow_cpu.json` (and one file per case), `hls_csim.json`, `versal_wrappers.json`, `waveforms/`, `logs/` |
| [`flow_cpu.py`](flow_cpu.py), [`report.py`](report.py), [`figures.py`](figures.py) | the flow of steps 1 to 4, [`RESULTS.md`](RESULTS.md), the figures of `hardware/figures/impl` |
