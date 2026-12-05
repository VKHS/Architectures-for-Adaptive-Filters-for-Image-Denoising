# onnx/: the scenario datapaths as bit-exact ONNX models

[Repository](../README.md) · [Chapter 8](../docs/08-onnx-and-hdf5.md)

Twelve ONNX models, one per scenario and algorithmic class. Each takes the 16-bit Q12 codes that a scenario top
receives and returns the words that the top writes, **word for word** equal to the bit-accurate model, the Verilog
top and the HLS C++ top, plus probes of the internal signals. The arithmetic is `int64` with the fixed-point rules
of [`afarch/fxp.py`](../afarch/fxp.py) written as integer operators; the hardware blocks are ONNX functions of the
domain `afarch.hw`; the sample recursion of the LMS loop is a `Scan` over the pixels inside a `Loop` over the rows
inside a `Loop` over the passes. IR version 8, opset 18.

<p align="center"><img src="../figures/onnx/engine_classes.png" width="100%"></p>

| model | scenario | class | engines it reproduces | nodes (with bodies and functions) | size |
|---|---|---|---|---|---|
| [`A_notch_exact.onnx`](A_notch_exact.onnx) | A notch on plane waves | exact LMS | `lms_serial`, `lms_folded` | 116 | 148 KiB |
| [`A_notch_delayed.onnx`](A_notch_delayed.onnx) | A | delayed LMS, FIFO of depth `D` | `lms_df`, `lms_systolic` | 127 | 150 KiB |
| [`B_bias.onnx`](B_bias.onnx) | B bias canceller | one weight on 1, three update rules | `scen_b_top` | 39 | 5 KiB |
| [`C_canceller_exact.onnx`](C_canceller_exact.onnx) | C line enhancer on the high band | exact LMS | `lms_serial`, `lms_folded` | 86 | 10 KiB |
| [`C_canceller_delayed.onnx`](C_canceller_delayed.onnx) | C | delayed LMS, with the pre-roll | `lms_df`, `lms_systolic` | 118 | 12 KiB |
| [`C_canceller_block.onnx`](C_canceller_block.onnx) | C | block LMS (rows) | `lms_rowblock`, `lms_da` | 87 | 10 KiB |
| [`DE_blindspot_exact.onnx`](DE_blindspot_exact.onnx) | D, E blind-spot predictor | exact LMS, optional gate | `lms_serial`, `lms_folded` | 160 | 16 KiB |
| [`DE_blindspot_delayed.onnx`](DE_blindspot_delayed.onnx) | D, E | delayed LMS, optional gate | `lms_df`, `lms_systolic` | 171 | 17 KiB |
| [`DE_blindspot_block.onnx`](DE_blindspot_block.onnx) | D, E | block LMS (rows) | `lms_rowblock`, `lms_da` | 129 | 13 KiB |
| [`F_ob_dark_frame.onnx`](F_ob_dark_frame.onnx) | F optical black | one tap, trained on a dark frame | `scen_f_top`, modes 1, 0 | 59 | 8 KiB |
| [`F_ob_online.onnx`](F_ob_online.onnx) | F optical black | one tap, online, leave-one-out | `scen_f_top`, mode 2 | 64 | 8 KiB |
| [`F_reference_channel.onnx`](F_reference_channel.onnx) | F reference channel | one tap, trained on a dark frame | `scen_f_top`, XSEL = 1 | 44 | 6 KiB |

A's models are larger because they carry the 8192-entry log and exp ROMs.

## Inputs and outputs

| model | inputs | outputs |
|---|---|---|
| `A_notch_*` | `pixels` int16 [H, W], `U`, `V` int64 [K] (phase increments, round(u 2^32)), `off`, `S`, `passes` int64, `log_domain` bool, (`D` int64) | `notch_out`, `image`, `prediction` int16 [H, W], `weights_rows` int32 [passes, H, 2K], `accumulators` int64 [2K], `references` int16 [H, W, 2K] |
| `B_bias` | `pixels`, `S`, `mode` (0 LMS, 1 sign-error, 2 gated), `SK`, `TAU` | `out`, `bias` int16 [H, W] |
| `C_canceller_*` | `pixels`, `S`, `L`, `delay`, (`D`) | `out`, `highband`, `prediction`, `error` int16 [H, W], `weights_rows` int32 [H, L], `accumulators` |
| `DE_blindspot_*` | `pixels`, `S`, `R`, `HOLE`, `passes`, `off`, `gated` bool (not in the block model), (`D`) | `out` int16, `flags` bool, `prediction`, `error` int16, `gate_threshold` int32 [H, W], `weights_rows` int32 [passes, H, L], `accumulators`, `kernel` int32 [2R+1, 2R+1] |
| `F_ob_dark_frame` | `pixels`, `ob` [H, N], `dark`, `dark_ob`, `S`, `passes`, `log2n` | `out`, `correction` [H], `ob_mean` [H], `weights_rows` [passes, H], `accumulators` |
| `F_ob_online` | `pixels`, `ob`, `S`, `log2n` | `out`, `weights_rows` [H], `ob_mean`, `correction`, `accumulators` |
| `F_reference_channel` | `pixels`, `ref`, `dark`, `dark_ref`, `S` | `out`, `prediction` [H, W], `accumulators` |

Weights are Q20 (divide by $2^{20}$), pixels and probes Q12 (divide by 4096). Every input, output and node carries a
description, and every model carries metadata: author, ORCID, affiliation, license, scenario, algorithmic class,
the RTL and HLS tops it reproduces, the Python model, the fixed-point formats.

## Running

```python
import numpy as np, onnxruntime as ort
s = ort.InferenceSession("onnx/DE_blindspot_delayed.onnx")
i64 = lambda v: np.array(v, np.int64)
feeds = {"pixels": codes.astype(np.int16), "S": i64(9), "R": i64(4), "HOLE": i64(0), "passes": i64(2),
         "off": i64(int(codes.mean())), "gated": np.array(False), "D": i64(83)}      # lms_systolic, L = 80
out = dict(zip([o.name for o in s.get_outputs()], s.run(None, feeds)))
```

or, with the repository on the path, `afarch.onnxmodels.feeds()` builds the inputs of any configuration of
`afarch.scenarios` and `Runner` keeps the sessions ([chapter 8.6](../docs/08-onnx-and-hdf5.md#86-running-and-inspecting-a-model)).
Netron opens the files; a double click on a function node shows its body.

## Graphs

Drawn from the files by [`experiments/onnx_export.py`](../experiments/onnx_export.py): the main graph and every
nested body of each model, and the function library.

| | | |
|---|---|---|
| [A exact](../figures/onnx/graph_A_notch_exact.png) | [A delayed](../figures/onnx/graph_A_notch_delayed.png) | [B](../figures/onnx/graph_B_bias.png) |
| [C exact](../figures/onnx/graph_C_canceller_exact.png) | [C delayed](../figures/onnx/graph_C_canceller_delayed.png) | [C block](../figures/onnx/graph_C_canceller_block.png) |
| [D/E exact](../figures/onnx/graph_DE_blindspot_exact.png) | [D/E delayed](../figures/onnx/graph_DE_blindspot_delayed.png) | [D/E block](../figures/onnx/graph_DE_blindspot_block.png) |
| [F dark frame](../figures/onnx/graph_F_ob_dark_frame.png) | [F online](../figures/onnx/graph_F_ob_online.png) | [F channel](../figures/onnx/graph_F_reference_channel.png) |

<p align="center"><img src="../figures/onnx/functions.png" width="100%"></p>

## Building and checking

```bash
python experiments/onnx_export.py               # rebuild the twelve files, results/onnx_catalogue.json, the figures
python sim/test_onnx.py --rebuild               # 46 small cases, and the rebuilt files equal these bytes
python experiments/examples_hw.py --only onnx   # the 67 configurations of the 18 examples, whole frames
python smoke/smoke.py                           # the 17 smoke cases, next to the RTL and the HLS C++
```

The files are written by [`afarch/onnxio.py`](../afarch/onnxio.py), which needs numpy only; the builders are in
[`afarch/onnxmodels.py`](../afarch/onnxmodels.py). [`results/onnx_models.csv`](../results/onnx_models.csv) lists what
each model reproduced: 67 example configurations, 16.92 million words, and the 17 smoke cases, all equal to the model.
