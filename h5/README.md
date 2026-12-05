# h5/: test vectors, the words of every implementation and the internal signals, as HDF5

[Repository](../README.md) · [Chapter 8](../docs/08-onnx-and-hdf5.md#88-the-hdf5-bundles)

One bundle per scenario keeps what is needed to check an implementation of it without running the others: the test
vectors, the output words of the four implementations (the bit-accurate model in `afarch`, the ONNX model, the HLS
C++ top and the Verilog top), the internal signals of the datapath, and the inputs that re-run the key configuration
of every example. [`experiments/h5_bundles.py`](../experiments/h5_bundles.py) writes them, and every group and
dataset describes itself in its attributes (`doc` or `description`, units, the generator).

<p align="center"><img src="../figures/h5/layout.png" width="100%"></p>

| file | scenario | smoke cases | examples (key configuration) | RTL in the bundle | size |
|---|---|---|---|---|---|
| [`A_notch.h5`](A_notch.h5) | [A](../docs/scenarios/A.md#73-the-bundle), adaptive notch | `A_serial`, `A_df` | A.1 (`serial, log domain`), A.2 (`df`), A.3 (`serial`) | the key configuration, whole frames | 2.6 MB |
| [`B_bias.h5`](B_bias.h5) | [B](../docs/scenarios/B.md#73-the-bundle), bias canceller | `B_lms`, `B_sign`, `B_gated` | B.1, B.2, B.3 (`bias engine, gated`) | the key configuration, whole frames | 2.2 MB |
| [`C_canceller.h5`](C_canceller.h5) | [C](../docs/scenarios/C.md#73-the-bundle), canceller without a reference | `C_folded`, `C_df`, `C_rowblock` | C.1, C.2, C.3 (`systolic`) | `lms_folded`, strips of 16 rows | 2.8 MB |
| [`D_blindspot_gated.h5`](D_blindspot_gated.h5) | [D](../docs/scenarios/D.md#73-the-bundle), blind-spot predictor with the gate | `D_gated_serial`, `D_gated_df`, `D_systolic` | D.1 (`df, gated`), D.2 (`serial`), D.3 (`serial, gated`) | the key configuration, tiles of $128\times128$ | 2.4 MB |
| [`E_line_enhancer_2d.h5`](E_line_enhancer_2d.h5) | [E](../docs/scenarios/E.md#73-the-bundle), two-dimensional line enhancer | `E_systolic`, `E_rowblock`, `E_da` | E.1 (`df`), E.2 (`df`), E.3 (`df, blind spot 3 x 3`) | `lms_folded` or `lms_df`, tiles of $48\times48$ to $96\times96$ | 2.2 MB |
| [`F_reference_sensor.h5`](F_reference_sensor.h5) | [F](../docs/scenarios/F.md#73-the-bundle), reference-sensor canceller | `F_ob_cal`, `F_online`, `F_channel` | F.1 (`OB + channel`), F.2 (`OB, dark frame`), F.3 (`reference channel, dark frame`) | the key configuration, whole frames | 3.9 MB |
| [`engines_timing.h5`](engines_timing.h5) | the six engines on the RTL ([8.9.2](../docs/08-onnx-and-hdf5.md#892-the-engines-on-the-rtl-timing-and-the-update-delay)) | | | [`tb/tb_engine.v`](../tb/tb_engine.v), 40 samples twice | 0.08 MB |

## What a scenario bundle holds

```text
/                              @title @scenario @author @orcid @affiliation @license @version @layout
|                              @implementations @onnx_models @hardware_tops @python_model @fixed_point @digest_rule
+-- smoke/<case>/              @description @engine @onnx_model @output_words @digest_golden
|   |                          @rtl_equals_model @hls_equals_model @onnx_equals_model
|   +-- inputs/<name>          the inputs of the ONNX model: Q12 codes (int16), parameters (int64), switches (bool)
|   +-- golden rtl hls onnx    the output words of the model, the Verilog top, the HLS C++ top and the ONNX model
|   +-- probes/<name>          every output of the ONNX model
+-- examples/<id>/             @title @scene @frame @crop_rows @crop_cols @key_configuration @trace_row
    |                          @psnr_noisy @ssim_noisy @hls_configuration @hls_sha256 @hls_equals_model
    +-- inputs/noisy           the 512 x 512 frame the tops receive (Q12), with ob, dark, dark_ob, ref, dark_ref for F
    +-- inputs/clean_crop      the clean image in the display crop, and the truths: freqs (A), bias_truth_crop (B),
    |                          corrupted (D), banding_truth and telegraph_truth_crop (F)
    +-- configs/<label>        @label @algorithmic_class @param_* @onnx_model @output_words @sha256 @psnr @ssim
    |                          @hls_equals_model @rtl_equals_model @onnx_equals_model, regions and word counts
    +-- key/                   @label @onnx_model @trace_row @sha256: the configuration of the example figure
    |   +-- out_crop           its output in the display crop
    |   +-- probes/<name>      every probe: frames in the display crop, weights at every row end, accumulators,
    |   |                      kernel; for F.1 also the first top's probes (ob_top_*) and the frame between the tops
    |   +-- trace/<name>       one full row of every signal (the row @trace_row)
    |   +-- onnx_inputs/       the scalar and vector inputs of its ONNX model (onnx_inputs_2: F.1's second top);
    |                          @onnx_model @frames: pixels = inputs/noisy, every other frame = inputs/<name>
    +-- rtl/                   @configuration @region @rows @cols @simulator @seconds @rtl_equals_model
                               @rtl_sha256 @model_sha256; words (small regions) or words_crop (whole frames)
```

`python experiments/h5_bundles.py --tree D` prints a bundle in full: datasets with shape and type, and attributes.
Pixels are Q12 codes ($v=\text{code}/2^{12}$), weights Q20 ($w=\text{code}/2^{20}$), accumulators the raw 48-bit
words in `int64`; strings are UTF-8, booleans the enum (FALSE, TRUE) that h5py reads as `bool`.

## The digest rule

A configuration's words are checked through their SHA-256 digest, so a bundle needs no full output frame per
configuration:

```python
hashlib.sha256(words.astype("<i2").tobytes()).hexdigest()
```

`words` are the output words of the top in raster order, with the columns that the top writes: the pixel for A, C and
F; the output and the bias for B; the pixel and the gate flag for D and E; for F.1, the words of the OB top followed
by those of the channel top. An implementation is word-for-word right when its digest equals the stored `sha256`.

## Reading a bundle

With h5py:

```python
import h5py
with h5py.File("h5/C_canceller.h5", "r") as f:
    g = f["examples/C.1"]
    noisy = g["inputs/noisy"][()]                    # (512, 512) int16, Q12 codes
    print(dict(g["configs/systolic"].attrs))         # parameters, digest, PSNR, SSIM, verdicts
    w = g["key/probes/weights_rows"][()] / 2**20     # the 128 weights at every row end
```

Without h5py, [`afarch/h5io.py`](../afarch/h5io.py) reads the whole file through the HDF5 C library (and uses h5py
when it is there):

```python
from afarch import h5io
b = h5io.read("h5/C_canceller.h5")
noisy = b["/examples/C.1/inputs/noisy"]
cfg = b.attrs["/examples/C.1/configs/systolic"]
print(b.groups("/examples"), cfg["psnr"], cfg["sha256"])
```

In MATLAB the arrays come back transposed (HDF5 stores them row-major):

```matlab
f = 'h5/C_canceller.h5';
h5disp(f, '/examples/C.1', 'min');
noisy = h5read(f, '/examples/C.1/inputs/noisy')';           % 512 x 512 int16, Q12 codes
psnr  = h5readatt(f, '/examples/C.1/configs/systolic', 'psnr');
w     = double(h5read(f, '/examples/C.1/key/probes/weights_rows')') / 2^20;
```

## Re-running the key configuration

The inputs in `key/onnx_inputs/` and the frames in `inputs/` are all a key configuration needs. For D.1 (pixel and
gate flag, `lms_df` with the gate):

```python
import hashlib, numpy as np, onnxruntime as ort
from afarch import h5io
b = h5io.read("h5/D_blindspot_gated.h5")
g = "/examples/D.1"
pre = g + "/key/onnx_inputs/"
feeds = {p[len(pre):]: np.asarray(v) for p, v in b.data.items() if p.startswith(pre)}
feeds["pixels"] = b[g + "/inputs/noisy"]
model = b.attrs[pre[:-1]]["onnx_model"]                   # DE_blindspot_delayed
s = ort.InferenceSession(f"onnx/{model}.onnx")
out = dict(zip([o.name for o in s.get_outputs()], s.run(None, feeds)))
words = np.stack([out["out"].ravel(), out["flags"].ravel()], 1)
print(hashlib.sha256(words.astype("<i2").tobytes()).hexdigest() == b.attrs[g + "/key"]["sha256"])   # True
```

`python experiments/h5_bundles.py --check` does this for the key configuration of all 18 examples (F.1 through both
models), re-runs the 17 smoke cases from their stored inputs, and checks every stored verdict and digest.

## engines_timing.h5

[`experiments/engine_timing.py`](../experiments/engine_timing.py) streams the same 40 samples ($L=4$, two blocks of
20, $\mu=2^{-4}$) through every engine in [`tb/tb_engine.v`](../tb/tb_engine.v), once as they are (`base`) and once
with an impulse of 1.5 added to the desired value of sample 8 (`kick`):

| path | contents |
|---|---|
| `/inputs/x`, `/inputs/d_base`, `/inputs/d_kick` | the taps and the two desired streams |
| `/engines/<engine>` | @module @algorithmic_class @adaptation_delay_D @commit_delay_Dc @initiation_interval (measured) @initiation_interval_formula @latency_cycles @first_sample_seeing_update @expected_first_sample @rtl_equals_model |
| `/engines/<engine>/base`, `.../kick` | `accept_cycle` and `out_cycle` of every sample, `y` and `e` of the RTL, `model_y` of the bit-accurate model, the stream controls `step_valid`, `step_last`, `step_drain` |
| `/engines/<engine>/dy` | $y_{\text{kick}}-y_{\text{base}}$: zero up to the first sample whose prediction sees the update of sample 8 |

## Building and checking

```bash
python experiments/h5_bundles.py --rtl      # one RTL run per example, cached in build/h5cache (about 25 minutes)
python experiments/h5_bundles.py            # the six bundles: smoke runs, HLS runs, ONNX models; then a check
python experiments/h5_bundles.py --check    # read back, re-run the ONNX models, compare the digests (the CI job)
python experiments/h5_bundles.py --figure   # figures/h5/layout.png, drawn from D_blindspot_gated.h5
python experiments/engine_timing.py         # engines_timing.h5 and figures/examples/engine_timing.png
```

The writer is deterministic (no time stamps): a rebuild with the same HDF5 library gives the same bytes.
