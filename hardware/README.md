# Fixed-point Verilog adaptive image-filtering architecture

[Repository](../README.md) · [Algorithms (companion repository)](https://github.com/VKHS/Adaptive-Filters-for-Image-Denoising) · [Software implementation atlas](https://github.com/VKHS/Adaptive-Filters-for-Image-Denoising/blob/main/docs/implementation_atlas.md) · [Integration](docs/integration.md) · [Verification](docs/verification.md) · [Implementation flows](impl/README.md)

This hardware layer implements the six adaptive configurations as synthesizable, vendor-neutral Verilog-2005 processing cores. It is deliberately a **transaction-level fixed-point RTL architecture**, not a claim of sensor integration or software bit equivalence; [section 5](#5-implementation-bist-designs-ecp5-bitstreams-versal-rtl-and-hls-flows) takes the cores to an ECP5 board and to a Versal VE2302. A common serial LMS engine serves A, C, D, E and F; B uses a dedicated constant-reference sign-error estimator. The Python and MATLAB algorithms these cores implement are in the companion repository [Adaptive Filters for Image Denoising](https://github.com/VKHS/Adaptive-Filters-for-Image-Denoising). Next to the streaming, image-level architectures of [`rtl/`](../rtl/README.md) and [`hls/`](../hls/README.md) (six engines, the front ends, 25 architectures), these are six **transaction-level** cores: one sample per transaction, every regressor latched, one serial LMS engine.

![Shared datapath and controller](figures/shared_lms.svg)

## 1. Architecture inventory

| Scenario | RTL top | Default taps / state | Output | Image-specific front end |
|---|---|---:|---|---|
| [A — notch](docs/A_notch.md) | [scenario_a_notch.v](rtl/scenario_a_notch.v) | 2 per frequency | residual | spatial phase accumulator + quadrature LUT |
| [B — drift](docs/B_bias.md) | [scenario_b_bias.v](rtl/scenario_b_bias.v) | 1 bias | corrected row | estimate/replay, previous row and slow-offset buffer |
| [C — reference-free](docs/C_periodic.md) | [scenario_c_periodic.v](rtl/scenario_c_periodic.v) | 128 taps, delay 8 | raw minus high-band prediction | row Gaussian high-band FIR + internal delay line |
| [D — self-tuning](docs/D_self_tuning.md) | [scenario_d_self_tuning.v](rtl/scenario_d_self_tuning.v) | 24 taps, 5 × 5 | predicted or gated | window stream, centre mask, optional robust threshold |
| [E — enhancer](docs/E_line_enhancer.md) | [scenario_e_line_enhancer.v](rtl/scenario_e_line_enhancer.v) | 48 taps, 7 × 7 (configurable hole) | predicted image | window stream + compile-time hole |
| [F — reference](docs/F_reference.md) | [scenario_f_reference.v](rtl/scenario_f_reference.v) | 1 default | residual | optical-black mean or aligned reference taps |

## 2. Arithmetic and scheduling

Let signed integer code X represent X / 2^F, with W=16 and F=12 by default. The representable interval is [−8, 7.999755859375]. Inputs, coefficients, predictions and outputs saturate to W bits where indicated; the signed error is W+1 bits. Inputs must already fit the signed format; external quantisation must clip before packing.

For a vector of L codes x and weights w:

```text
acc  = sum(w[k] * x[k])                 # signed 64-bit accumulation at 2F
pred = sat_W(acc >>> F)                # floor toward -infinity
err  = target - pred                   # exact signed W+1
dw[k]= (err * x[k]) >>> (F + MU_SHIFT) # mu = 2^(-MU_SHIFT)
w[k] = sat_W(w[k] + dw[k])
```

There is **no implicit per-sample normalisation** or floating-point operation. The power-of-two step is a design parameter; software's variance-normalised step can be approximated by a suitably chosen shift after calibration. Arithmetic shift gives a small negative rounding bias; the reference model deliberately reproduces it. For tested W=16, L≤128 the accumulator has ample headroom. Supported parameter assumptions: 8≤W≤24, 1≤FRAC<W-1, TAPS≥1, nonnegative MU_SHIFT with FRAC+MU_SHIFT<63, and 0≤H<R for spatial windows. For B require MU_SHIFT≤FRAC. For nondefault dimensions verify accumulator bounds; the accumulator is not itself saturating.

The shared [lms_serial](rtl/lms_serial.v) traverses taps twice: a dot-product phase, a decision phase, and (when enabled) a coefficient-update phase. It preserves the exact sequential weight dependency between pixels. Its arithmetic uses one dot-product multiplier expression and one gradient multiplier expression, not L parallel multipliers. Actual resource mapping is synthesis-tool dependent. A transaction is accepted only when idle; all regressors and metadata are latched. The result is valid after L+1 cycles without adaptation, or 2L+1 with adaptation. With ready continuously high, acceptance-to-acceptance intervals are L+3 and 2L+3 cycles respectively. B uses a one-entry elastic register and can accept consecutive samples with no downstream stall.

The serial architecture deliberately favours resource reuse over high pixel throughput. Illustrative theoretical throughput at 100 MHz (not measured or a timing claim):

| Core | L | Adapted II | Ideal MSamples/s |
|---|---:|---:|---:|
| A (one harmonic) | 2 | 7 | 14.29 |
| B | scalar | 1 | 100 |
| C | 128 | 259 | 0.386 |
| D | 24 | 51 | 1.96 |
| E | 48 | 99 | 1.01 |
| F | 1 | 5 | 20.0 |

The table excludes front-end latency, stalls, frame passes and memory transfer. For frozen F, II is 4 cycles at L=1. A 512 × 512 frame at 30 FPS needs 7.86 MSamples/s before multiple passes; the serial C/D/E configurations would not meet that example rate at 100 MHz. To scale up, use P MAC lanes, coefficient banking, a pipelined reduction tree and carefully scheduled updates. Independent image tiles with independent coefficient banks change the adaptation policy; do not claim sample-exact equivalence without verification.

## 3. Supplementary hardware

- [phase_raster](rtl/phase_raster.v) and [quadrature_lut_q12](rtl/quadrature_lut_q12.v): coarse sinusoidal references; the phase accumulator carries the row and column increments.
- [gaussian_highband_q12](rtl/gaussian_highband_q12.v): 33-tap, symmetric sigma=4 Gaussian approximation with exactly unity DC coefficient sum. Input window is supplied by an aligned row-buffer controller.
- [window_stream_valid](rtl/window_stream_valid.v): parameterised raster-to-square-window front end with line stores, centre coordinates and backpressure. Produces interior windows only.
- [window_taps](rtl/window_taps.v): elaboration-time tap extraction, including larger holes.
- [robust_threshold](rtl/robust_threshold.v): shift-based approximation of the gated robust-scale controller.
- [ob_mean_pow2](rtl/ob_mean_pow2.v): power-of-two optical-black reference mean.

## 4. Smoke test and generic synthesis

From repository root, on Ubuntu:

```bash
sudo apt-get update
sudo apt-get install -y iverilog yosys
python3 hardware/model/fixed_model.py
bash hardware/run_smoke.sh
bash hardware/run_synth.sh
```

Run only scenario C with `bash hardware/run_smoke.sh c`. The runner compiles all RTL sources and the selected testbench with Icarus Verilog, fails on any mismatch, and removes temporary simulator outputs. The generic synthesis runner elaborates all six default tops, converts processes, optimises and structurally checks the netlists. It does not place or route for a specific FPGA.

[Golden vector format](vectors/README.md) · [Reference-model smoke record](results/reference_smoke.json) · [Verification details](docs/verification.md)

**Evidence status:** all six integer-reference stimulus streams (938 transactions) and their scenario-specific convergence assertions were executed when this hardware layer was created. The HDL simulation and Yosys checks are separately runnable; see the GitHub Actions results for actual RTL execution status. Section 5 adds the ECP5 synthesis, gate-level simulation, place-and-route timing and bitstreams of the six cores; power, board measurements and camera PSNR are not reported.

## 5. Implementation: BIST designs, ECP5 bitstreams, Versal RTL and HLS flows

[`impl/`](impl/README.md) wraps each core, in the configuration of its testbench, in a **built-in self-test design** that replays its golden transactions from on-chip ROM, checks the four outputs of every transaction under back-pressure and folds them into a CRC-32, and reports `done`, `pass`, the CRC and the cycle count. The same module runs at RTL, as the synthesized ECP5 netlist (cycle for cycle the same), on a ULX3S board (LEDs and a UART line), and on a Versal VE2302 behind AXI4-Lite registers; an HLS C++ version of the cores ([`impl/hls/cores.h`](impl/hls/cores.h)) runs in the same BIST for the HLS flow.

![The RTL and HLS flows with their checkpoints](figures/impl/flows.png)

![Verification evidence of the six cores](figures/impl/evidence.png)

| core | transactions | RTL cycles | ECP5 logic cells | Fmax after routing (25 MHz constraint) |
|---|---:|---:|---:|---:|
| A_notch | 104 | 1,128 | 2,478 (3.0 %) | 58.4 MHz |
| B_bias | 56 | 336 | 1,884 (2.3 %) | 68.9 MHz |
| C_periodic | 384 | 5,721 | 2,828 (3.4 %) | 53.3 MHz |
| D_self_tuning | 40 | 2,008 | 2,530 (3.0 %) | 43.8 MHz |
| E_line_enhancer | 144 | 16,241 | 3,320 (4.0 %) | 41.2 MHz |
| F_reference | 210 | 1,873 | 2,593 (3.1 %) | 54.2 MHz |

Logic cells and frequencies are those of nextpnr-ecp5 for the whole BIST design on the LFE5U-85F (core, ROMs, checker, UART), from [`impl/ecp5/bitstreams/manifest.json`](impl/ecp5/bitstreams/manifest.json); every other value, and the SHA-256 of every checkpoint and bitstream, is in [`impl/RESULTS.md`](impl/RESULTS.md). The Vivado and Vitis HLS flows for the Versal are scripted ([`impl/versal/run.sh`](impl/versal/run.sh)); their wrappers are simulated over AXI4-Lite in Icarus Verilog.
