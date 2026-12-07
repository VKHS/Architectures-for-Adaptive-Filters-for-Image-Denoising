# 8. ONNX models and HDF5 bundles

[Contents](../README.md#contents) · previous: [7. Choosing an architecture](07-choosing.md) · next: [9. From simulation to devices](09-implementation.md)

The Verilog and the HLS C++ implement the datapaths of the six scenarios; this chapter adds two artifacts built on
them. **Twelve ONNX models** ([`onnx/`](../onnx/README.md)) express the same datapaths as dataflow graphs that any
ONNX runtime executes, and they reproduce the bit-accurate models **word for word** on every configuration of the
eighteen examples. **Six HDF5 bundles** ([`h5/`](../h5/README.md)) keep, for every scenario, the input words, the
golden output words, the words that the RTL, the HLS C++ and the ONNX models wrote, the internal signals of the
datapath and the scores. Four new examples are built on them: a tour of every datapath, the engines' timing measured
on the RTL, one verification matrix for all four implementations, and design-space maps over the step size and the
adaptation delay.

<p align="center"><img src="../figures/diagrams/onnx_mapping.png" width="100%"></p>

## 8.1 Why a dataflow graph of the hardware

A scenario top is a datapath that a raster stream drives one pixel per step. Written as an ONNX graph it becomes:

- **executable anywhere**: onnxruntime runs it on a CPU at a few microseconds per sample (A.1, a 512 x 512 frame in
  three passes, takes 4 to 6 s; the 67 example configurations, 16.9 million output words, take under five minutes in
  all);
- **viewable as a block diagram**: a graph viewer such as Netron draws it, and the hardware blocks are ONNX functions
  that open like the modules of the RTL;
- **configurable at run time**: the step exponent $S$, the adaptation delay $D$, the number of taps $L$, the window
  radius $R$ and the blind spot, the passes, the offsets and the update mode are inputs, so one file per algorithmic
  class covers every configuration of a scenario (`DE_blindspot_delayed.onnx` is `lms_df` and `lms_systolic`, gated
  or not, for any window);
- **observable**: the probes, the internal signals of the datapath (prediction, error, gate flags and threshold,
  weights at every row end, the learned kernel), are outputs next to the words of the top.

The graph is a model of *what* the hardware computes, not of *when*: the initiation interval and the latency belong
to the engines ([chapter 3](03-engines.md)) and are measured on the RTL in [8.9.2](#892-the-engines-on-the-rtl-timing-and-the-update-delay).

## 8.2 Fixed-point arithmetic in integer operators

Every value is an `int64` tensor; the rules of [`afarch/fxp.py`](../afarch/fxp.py) ([chapter 2](02-fixed-point.md))
become integer operators:

| hardware | rule | ONNX |
|---|---|---|
| arithmetic shift | $a \ggg k=\lfloor a/2^k\rfloor$ | `Asr(a, k)`: $2^k$ = `BitShift(1, k)` on `uint64`; $(a-\mathrm{Mod}(a,2^k))/2^k$ |
| saturation | $\mathrm{sat}_n(v)$ | `Clip(v, -2^(n-1), 2^(n-1)-1)`: `Sat16`, `Sat24` |
| weight view | $w=\mathrm{sat}_{24}(A\ggg V)$, $V=2F_D-F_W+S$ | `WeightView(A, V)` |
| filter output | $y=\mathrm{sat}_{16}((2^{19}+\sum_k w_kx_k)\ggg 20)$ | `Fir(w, x)` = `Mul`, `ReduceSum`, `Add`, `Asr`, `Sat16` |
| error | $e=\mathrm{sat}_{16}(d-y)$ | `ErrorSat(d, y)` |
| ROM | table lookup | `Gather(table, address)` |
| multiplexer | select | `Where` |

The shift needs care. A two's complement right shift floors, $-7\ggg2=-2$, but the integer `Div` of onnxruntime
truncates toward zero, $-7/4=-1$. `Mod` with `fmod = 0` takes the sign of the divisor, so $a-\mathrm{Mod}(a,2^k)$ is
the largest multiple of $2^k$ not above $a$ and the division that follows is exact, whatever the runtime's rounding.

`int64` has the headroom: a weight view is below $2^{23}$ and a sample below $2^{15}$ in magnitude, so a product is
below $2^{38}$ and a filter sum over $L\le128$ taps below $2^{45}$; an update product $e\,x$ is below $2^{30}$; the
accumulators stay inside the 48 bits of the hardware wherever the loop is stable (the Python models assert it).
Outside the stable region the hardware would wrap at 48 bits and the graph would not; the design-space maps of
[8.9.4](#894-design-space-maps-from-the-onnx-models) mark those cells.

## 8.3 One graph per algorithmic class

Every model is a loop nest that streams the frame as the top does: a `Loop` over the passes, a `Loop` over the rows,
and inside it the samples of the row. The three classes of [chapter 1](01-foundations.md) differ in the state that
the inner loop carries, and nothing else:

<p align="center"><img src="../figures/onnx/engine_classes.png" width="100%"></p>

- **Exact LMS** (`lms_serial`, `lms_folded`). A `Scan` over the pixels carries the accumulators $A$; its body is the
  engine of one sample: `WeightView`, `Fir`, `ErrorSat`, the update product $g=e\,x$ and $A\leftarrow A+g$. The update
  of sample $n$ is in the weights of sample $n+1$.
- **Delayed LMS** (`lms_df`, `lms_systolic`). The `Scan` carries $A$ and a FIFO $Q$ of the $D$ pending update
  products, the pipeline registers of the update path: $A\leftarrow A+Q[0]$, $Q\leftarrow[Q[1{:}],\,g]$. The model of
  [`afarch/engines.py`](../afarch/engines.py) appends the product of step $n$ to a queue and applies the oldest one
  once the queue holds more than $D$; a FIFO of depth $D$ that starts at zero applies at step $n$ the product of step
  $n-D$, and zero for $n<D$, which is the same sequence. The end of a pass ($A\leftarrow A+\sum Q$, $Q\leftarrow0$) is
  the model's `finish()`. C's pipelined engines need $L-1$ pre-roll steps per row to fill the delay line: they enter
  the `Scan` with `valid = false`, push a zero product and pop one, exactly as the model's empty steps do.
- **Block LMS** (`lms_rowblock`, `lms_da`). The weights are frozen inside a row. `lms_rowblock` commits the row's
  summed update $\lceil\log_2L\rceil+4$ steps after its last sample, inside the drain the top inserts; `lms_da`
  commits on the next step; both before the next row's first sample. So the row is one vector operation, `Fir(w, X)`
  with $X$ the $W\times L$ tap matrix of the row, and its update $G=e^{\mathsf T}X$ is added to $A$ at the end of the
  row body: no `Scan` at all.

The bias canceller of B restarts on every row ($b=d(0)$), so its rows are independent: `B_bias.onnx` runs all rows
at once and scans the columns, $W$ steps instead of $HW$, on the arithmetic the RTL streams row after row.

## 8.4 The hardware blocks as functions

The blocks of the RTL are ONNX functions of the domain `afarch.hw`; a model contains the ones it uses, and functions
call functions (`Fir` calls `Asr` and `Sat16`):

<p align="center"><img src="../figures/onnx/functions.png" width="100%"></p>

| function | block | used by |
|---|---|---|
| `Asr`, `Shl`, `Sat16`, `Sat24` | shifts and saturation | every model |
| `WeightView`, `Fir`, `ErrorSat` | the engine of one sample (or one row) | every model |
| `Gate` | the robust gate of [`lms_err_unit.v`](../rtl/common/lms_err_unit.v): flag, scale update, threshold | D/E (exact, delayed) |
| `PlaneWaveRefs` | phase accumulators and the cosine ROM of A | A |
| `LogRom`, `ExpRom` | the multiplicative wrapper of A (2.3 of [A](scenarios/A.md)) | A |
| `HighBandRow` | the 33-tap Gaussian two-band split of C | C |
| `Reflect` | the V and Lambda address patterns at the borders | C, D/E |
| `BlindSpotOffsets`, `WindowTaps` | the tap list and the window generator of D/E | D/E |
| `ObMean` | the optical-black row reference of F | F |

## 8.5 The twelve models

| model | scenario | class | engines | run-time inputs | probes |
|---|---|---|---|---|---|
| [`A_notch_exact`](../figures/onnx/graph_A_notch_exact.png) | A | exact | `lms_serial`, `lms_folded` | pixels, U, V, off, S, passes, log_domain | prediction, weights_rows, accumulators, references |
| [`A_notch_delayed`](../figures/onnx/graph_A_notch_delayed.png) | A | delayed | `lms_df`, `lms_systolic` | the same and D | as above |
| [`B_bias`](../figures/onnx/graph_B_bias.png) | B | one weight on 1 | `scen_b_top` | pixels, S, mode, SK, TAU | the bias track |
| [`C_canceller_exact`](../figures/onnx/graph_C_canceller_exact.png) | C | exact | `lms_serial`, `lms_folded` | pixels, S, L, delay | highband, prediction, error, weights_rows, accumulators |
| [`C_canceller_delayed`](../figures/onnx/graph_C_canceller_delayed.png) | C | delayed | `lms_df`, `lms_systolic` | the same and D | as above |
| [`C_canceller_block`](../figures/onnx/graph_C_canceller_block.png) | C | block | `lms_rowblock`, `lms_da` | pixels, S, L, delay | as above |
| [`DE_blindspot_exact`](../figures/onnx/graph_DE_blindspot_exact.png) | D, E | exact | `lms_serial`, `lms_folded` | pixels, S, R, HOLE, passes, off, gated | flags, prediction, error, gate_threshold, weights_rows, accumulators, kernel |
| [`DE_blindspot_delayed`](../figures/onnx/graph_DE_blindspot_delayed.png) | D, E | delayed | `lms_df`, `lms_systolic` | the same and D | as above |
| [`DE_blindspot_block`](../figures/onnx/graph_DE_blindspot_block.png) | D, E | block | `lms_rowblock`, `lms_da` | pixels, S, R, HOLE, passes, off | as above (no gate) |
| [`F_ob_dark_frame`](../figures/onnx/graph_F_ob_dark_frame.png) | F | exact, trained then frozen | `scen_f_top`, modes 1 then 0 | pixels, ob, dark, dark_ob, S, passes, log2n | correction, ob_mean, weights_rows, accumulators |
| [`F_ob_online`](../figures/onnx/graph_F_ob_online.png) | F | exact, online | `scen_f_top`, mode 2 | pixels, ob, S, log2n | correction, ob_mean, weights_rows, accumulators |
| [`F_reference_channel`](../figures/onnx/graph_F_reference_channel.png) | F | exact, trained then frozen | `scen_f_top`, XSEL = 1 | pixels, ref, dark, dark_ref, S | prediction, accumulators |

Pixels are 16-bit Q12 codes (`int16`), parameters `int64` scalars, switches `bool`; the outputs are the words of the
top (`int16`, flags `bool`) and the probes (`int16`, weights `int32` in Q20, accumulators `int64`). Every model
carries its documentation: a doc string on the graph, on every input and output and on every node, and metadata
(author, ORCID, affiliation, license, scenario, class, the RTL and HLS tops, the Python model, the fixed-point
formats). Each linked figure shows the main graph and every nested body, drawn from the file:

<p align="center"><img src="../figures/onnx/graph_C_canceller_delayed.png" width="100%"></p>

## 8.6 Running and inspecting a model

onnxruntime alone is enough; this runs the delayed canceller of C ($L=128$, $D=131$ as `lms_systolic`) on a frame:

```python
import numpy as np, onnxruntime as ort
s = ort.InferenceSession("onnx/C_canceller_delayed.onnx")
codes = np.round(img * 4096).astype(np.int16)              # Q12 codes of an image in [0, 1]
i64 = lambda v: np.array(v, np.int64)
out = dict(zip([o.name for o in s.get_outputs()],
               s.run(None, {"pixels": codes, "S": i64(7), "L": i64(128), "delay": i64(8), "D": i64(131)})))
clean = out["out"] / 4096.0                                # the words of scen_c_top.v, as an image
w = out["weights_rows"] / 2.0**20                          # the 128 weights at the end of every row
```

With the repository on the path, [`afarch.onnxmodels`](../afarch/onnxmodels.py) builds the input dictionary of any
configuration of [`afarch.scenarios`](../afarch/scenarios.py) and keeps one session per model:

```python
from afarch import onnxmodels as om
R = om.Runner("onnx")
o = R.run(om.model_for("de", "systolic"),
          om.feeds("de", codes, engine="systolic", S=9, R=4, H=0, passes=2, off=int(codes.mean())))
```

Netron (or any ONNX viewer) opens the files; double-click a function node to see its body.

## 8.7 How the models are built and checked

[`afarch/onnxio.py`](../afarch/onnxio.py) writes ONNX protocol buffers directly, with numpy only, so the models
rebuild anywhere ([`experiments/onnx_export.py`](../experiments/onnx_export.py)); the writer is deterministic, and
[`sim/test_onnx.py --rebuild`](../sim/README.md) checks that rebuilding gives the committed bytes. The files are IR
version 8 with opset 18 and model-local functions; the CI loads every one with the `onnx` package and runs
`onnx.checker.check_model(full_check=True)` on it. Word for word:

| check | what runs | result |
|---|---|---|
| [`experiments/examples_hw.py --only onnx`](../experiments/examples_hw.py) | the 67 configurations of the 18 examples, whole frames | 16.92 million words, all equal to the model |
| [`smoke/smoke.py`](../smoke/README.md) | the 17 smoke cases, next to the RTL and the HLS C++ | all pass |
| [`sim/test_onnx.py`](../sim/test_onnx.py) | 46 small cases: every model, every engine, gated and plain, three window shapes, $L=16$ and $128$ | all pass |

## 8.8 The HDF5 bundles

One file per scenario, written by [`experiments/h5_bundles.py`](../experiments/h5_bundles.py):

<p align="center"><img src="../figures/h5/layout.png" width="100%"></p>

- `/smoke/<case>`: the smoke cases of the scenario, complete: the input words of the ONNX model (`inputs/`), the
  golden words of the model, the words of the RTL, the HLS C++ and the ONNX model, every probe, and the verdicts;
- `/examples/<id>`: the three examples: the full-frame input words (with the optical-black columns, dark frames and
  reference channel of F), the clean image in the display crop; for every configuration its parameters, the
  SHA-256 digest of its full-frame output words, PSNR, SSIM and the records of the HLS, RTL and ONNX runs; for the key
  configuration the output and every probe in the display crop, one full row of every signal (`key/trace/`), the
  weight trajectories, the learned kernel, the digest of its words and the inputs of its ONNX model
  (`key/onnx_inputs/`), with which it re-runs from the bundle alone; and the output words of one configuration
  through the RTL on its region (`rtl/`).

The digest makes any implementation checkable without storing every output frame:
`sha256(words.astype("<i2").tobytes())`, the words in raster order with the columns the top writes (B: output and
bias; D/E: pixel and gate flag; F.1: the words of the OB top, then those of the channel top). Strings are UTF-8 attributes, booleans the enum that h5py reads as `bool`. The
writer, [`afarch/h5io.py`](../afarch/h5io.py), uses h5py when it is installed and the HDF5 C library through ctypes
otherwise; the files in [`h5/`](../h5/README.md) were written by HDF5 1.10.10 in the format HDF5 1.8 reads, so h5py,
MATLAB (`h5info`, `h5read`, `h5readatt`), HDFView and h5dump open them, and a rebuild with the same library gives
the same bytes. `python experiments/h5_bundles.py --check` reads every bundle back, checks the verdicts and the
digests, and re-runs the ONNX models on the stored inputs: the 17 smoke cases, and the key configuration of each of
the 18 examples on its whole frame, whose words must give the stored digest. The bundles, their layout and how to
read them from Python and MATLAB: [`h5/README.md`](../h5/README.md).

## 8.9 Examples built on the models and the bundles

### 8.9.1 Datapath tours

One figure per scenario: the top as a block diagram with numbered probes, the frames at the probes, one row of every
signal and the quantity that explains the scenario, all read from the bundle (the ONNX outputs of the key
configuration, equal to the RTL and HLS words).

<table>
<tr>
<td width="50%"><a href="scenarios/A.md#7-the-onnx-model-the-hdf5-bundle-and-a-tour-of-the-datapath"><img src="../figures/examples/tour_A.png"></a><br><sub><b>A</b>: the weights learn the amplitudes of the three plane waves.</sub></td>
<td width="50%"><a href="scenarios/B.md#7-the-onnx-model-the-hdf5-bundle-and-a-tour-of-the-datapath"><img src="../figures/examples/tour_B.png"></a><br><sub><b>B</b>: the three update rules on one row.</sub></td>
</tr>
<tr>
<td><a href="scenarios/C.md#7-the-onnx-model-the-hdf5-bundle-and-a-tour-of-the-datapath"><img src="../figures/examples/tour_C.png"></a><br><sub><b>C</b>: 128 weights tracking a drifting frequency, row by row.</sub></td>
<td><a href="scenarios/D.md#7-the-onnx-model-the-hdf5-bundle-and-a-tour-of-the-datapath"><img src="../figures/examples/tour_D.png"></a><br><sub><b>D</b>: the gate threshold, the flags and the learned kernel.</sub></td>
</tr>
<tr>
<td><a href="scenarios/E.md#7-the-onnx-model-the-hdf5-bundle-and-a-tour-of-the-datapath"><img src="../figures/examples/tour_E.png"></a><br><sub><b>E</b>: an 11 x 11 kernel whose response keeps the band of the texture.</sub></td>
<td><a href="scenarios/F.md#7-the-onnx-model-the-hdf5-bundle-and-a-tour-of-the-datapath"><img src="../figures/examples/tour_F.png"></a><br><sub><b>F</b>: two references, two weights near their Wiener values.</sub></td>
</tr>
</table>

### 8.9.2 The engines on the RTL: timing and the update delay

[`experiments/engine_timing.py`](../experiments/engine_timing.py) streams the same 40 samples ($L=4$, two blocks of
20) through each engine in [`tb/tb_engine.v`](../tb/tb_engine.v) twice, the second time with an impulse added to the
desired value of sample 8, and logs the clock cycle of every accepted sample and every output
([`h5/engines_timing.h5`](../h5/README.md)). The two output streams agree up to the first sample whose prediction sees
the update of sample 8: that sample is the algorithmic class of the architecture, read off the hardware.

<p align="center"><img src="../figures/examples/engine_timing.png" width="100%"></p>

| engine | class | II (cycles) | latency (cycles) | update of sample 8 first seen at | as derived |
|---|---|---|---|---|---|
| `lms_serial` | exact | 11 | 7 | 9 | $n_0+1$ |
| `lms_folded` ($P=2$) | exact | 8 | 8 | 9 | $n_0+1$ |
| `lms_df` | delayed, $D=5$ | 1 | 4 | 14 | $n_0+1+D$ |
| `lms_systolic` | delayed, $D=7$ | 1 | 6 | 16 | $n_0+1+D$ |
| `lms_rowblock` | block | 1 | 4 | 20 | next block |
| `lms_da` | block | 19 | 19 | 20 | next block |

The initiation intervals equal the formulas of [chapter 3](03-engines.md), and the bit-accurate models give the same
words in both runs.

### 8.9.3 Four implementations, one answer

<p align="center"><img src="../figures/examples/verification_matrix.png" width="100%"></p>

Every configuration of the 18 examples through the HLS C++ (67, whole frames), the RTL (33: whole frames, strips,
tiles) and the ONNX models (67, whole frames), and the 17 smoke cases through all three: no mismatch
([`experiments/verification_matrix.py`](../experiments/verification_matrix.py)).

### 8.9.4 Design-space maps from the ONNX models

The delayed models take $S$ and $D$ as inputs, so one file sweeps the plane
([`experiments/onnx_studies.py`](../experiments/onnx_studies.py), [`results/onnx_stability_map.csv`](../results/onnx_stability_map.csv)).
Each map covers a part of its example: A.2 in its display crop, C.1 on rows 100 to 227 and E.2 on the whole frame,
so the PSNR values are those of these parts:

<p align="center"><img src="../figures/examples/onnx_stability_map.png" width="100%"></p>

Hatched cells are those where the weights reached the limit of the 24-bit view or of the 48-bit accumulator. From
$D=16$ up, the edge of that region rises by one step of $S$ for every doubling of $D$, as the mean-stability bound of
delayed LMS does ($\mu\lambda_{\max}<2\sin\frac{\pi}{2(2D+1)}\approx\frac{\pi}{2D}$,
[1.3](01-foundations.md#13-delaying-the-update-dlms), evaluated with the largest eigenvalue of the taps), and stays
within one step of it in all three examples, although the bound assumes a stationary input and the maps are images in
fixed point. At small delays the edge lies one to three steps above the bound: such steps are inside the
mean-stability region, but the weights already reach the limits of the arithmetic.

At the steps of the examples the delays cost little: A.2 ($S=12$, crop) 44.40, 44.39 and 44.38 dB for $D=0$, 6 (`lms_df`)
and 9 (`lms_systolic`); C.1 ($S=7$, rows 100 to 227) 32.12, 32.02 and 31.91 dB for $D=0$, 10 and 131; E.2 ($S=9$) 25.34, 25.34 and
25.31 dB for $D=0$, 10 and 83. The largest cost, 0.21 dB, is the 131-sample delay of the systolic 128-tap canceller.

## 8.10 Running it

```bash
pip install onnxruntime h5py                    # h5py is optional: afarch/h5io.py falls back on libhdf5
python experiments/onnx_export.py               # build onnx/*.onnx, the catalogue and figures/onnx/
python sim/test_onnx.py --rebuild               # 46 cases + the committed bytes
python experiments/examples_hw.py --only onnx   # the 67 example configurations through the ONNX models
python smoke/smoke.py                           # RTL, HLS and ONNX on the 17 smoke cases
python experiments/h5_bundles.py --rtl          # one RTL run per example (cached; about 25 minutes)
python experiments/h5_bundles.py                # build h5/*.h5 and check them
python experiments/datapath_tours.py            # the six tours, from the bundles
python experiments/engine_timing.py             # the engines on the RTL
python experiments/onnx_studies.py              # the design-space maps (about 8 minutes)
python experiments/verification_matrix.py       # the matrix
```
