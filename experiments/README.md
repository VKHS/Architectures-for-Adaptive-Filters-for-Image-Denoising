# experiments/: every result and figure

[Repository](../README.md) · [results](../results/README.md) · [figures](../figures/README.md)

Every number and figure of the chapters comes from one of these scripts, run on the bit-accurate models of
[`afarch`](../afarch/README.md), which the Verilog, the HLS C++ and the ONNX models reproduce word for word.
[`scripts/run_all.sh`](../scripts/run_all.sh) runs them in order.

| script | what it computes | outputs | time |
|---|---|---|---|
| [`examples.py`](examples.py) | the 18 application examples: corrupted scene, floating-point algorithm, baselines, every hardware configuration | [`results/examples.csv`](../results/examples.csv), `figures/examples/example_<X>_<k>.png`, `examples_<X>.png`, `overview.png` | about 15 min |
| [`examples_hw.py`](examples_hw.py) | the same configurations through the HLS C++ tops and the ONNX models (whole frames) and the Verilog tops (frames, strips, tiles), compared word for word with the models | [`results/examples_hw.csv`](../results/examples_hw.csv) | minutes (HLS, ONNX), about an hour (RTL) |
| [`example_defs.py`](example_defs.py) | the definitions shared by the two: scenes, floating-point algorithms, configurations, and `run(example, scene, config, impl)` for `impl` = model, rtl, hls or onnx | | |
| [`onnx_export.py`](onnx_export.py) | builds the twelve ONNX models, their catalogue and the drawings of their graphs (graphviz, from the files) | [`onnx/*.onnx`](../onnx/README.md), [`results/onnx_models.csv`](../results/onnx_models.csv), [`results/onnx_catalogue.json`](../results/onnx_catalogue.json), `figures/onnx/*.png` | a few min |
| [`h5_bundles.py`](h5_bundles.py) | the HDF5 bundles: smoke cases with the words of every implementation, the examples' input words, digests, scores, probes, RTL words and the inputs that re-run each key configuration; `--check` reads them back and re-runs the ONNX models (about 90 s), `--figure` draws the layout | [`h5/*.h5`](../h5/README.md), `figures/h5/layout.png` | about 25 min of RTL once, then minutes |
| [`datapath_tours.py`](datapath_tours.py) | one tour per scenario: the datapath with probes, the frames and one row at the probes, the weights, kernels, spectra or gate behind them, read from the bundles | `figures/examples/tour_<X>.png`, [`results/tours.json`](../results/tours.json) | seconds |
| [`engine_timing.py`](engine_timing.py) | the six engines on the RTL: accepted and written cycles, initiation interval, latency, the first sample that sees an update | [`h5/engines_timing.h5`](../h5/README.md), `figures/examples/engine_timing.png` | seconds |
| [`onnx_studies.py`](onnx_studies.py) | PSNR maps over the step exponent and the adaptation delay from the delayed ONNX models, with the DLMS stability bound | [`results/onnx_stability_map.csv`](../results/onnx_stability_map.csv), `figures/examples/onnx_stability_map.png` | about 8 min |
| [`verification_matrix.py`](verification_matrix.py) | every example configuration and smoke case against every implementation | `figures/examples/verification_matrix.png` | seconds |
| [`algorithms.py`](algorithms.py) | one illustrated figure per scenario: transfer functions, poles, learning curves, kernels, spectra, Wiener bounds, detection maps, residuals | `figures/algorithms/algorithm_<X>.png`, [`results/algorithms.json`](../results/algorithms.json) | about 8 min |
| [`delay_sweep.py`](delay_sweep.py) | DLMS against the adaptation delay, with the exact bound and the worst tile | [`results/delay_sweep.csv`](../results/delay_sweep.csv), `figures/results/delay_sweep.png` | a few min |
| [`rowblock_wordlength.py`](rowblock_wordlength.py) | block LMS against the step and the row bound; weight register against accumulator | [`results/rowblock_step.csv`](../results/rowblock_step.csv), [`wordlength.csv`](../results/wordlength.csv), [`wordlength_a.csv`](../results/wordlength_a.csv), `figures/results/rowblock_wordlength.png` | a few min |
| [`design_space.py`](design_space.py) | cycles per pixel against multipliers for every engine and the clock each video format needs | [`results/design_space.csv`](../results/design_space.csv), `figures/results/design_space.png` | seconds |
| [`diagrams.py`](diagrams.py) | the block diagrams of the engines, the front ends, the tops, the verification, the HLS structure and the RTL-to-ONNX mapping | `figures/diagrams/*.png` | seconds |
| [`common.py`](common.py) | paths, csv helpers, figure saving | | |

```bash
python experiments/examples.py              # every example, then the figures
python experiments/examples.py A.2 C        # some examples, or a whole scenario; the rest of the csv is kept
python experiments/examples.py --plot       # figures only
python experiments/examples_hw.py --no-rtl  # the examples through the HLS C++ tops and the ONNX models
python experiments/examples_hw.py D         # one scenario through all three
python experiments/examples_hw.py --only onnx
python experiments/onnx_export.py           # the ONNX models and their graphs
python experiments/h5_bundles.py --rtl      # once: one RTL run per example, cached in build/h5cache
python experiments/h5_bundles.py            # the bundles, then their check
python experiments/datapath_tours.py C      # one tour
python experiments/algorithms.py A E        # some algorithm figures
python experiments/diagrams.py verification hls_structure
```

The image archive behind the example figures (`results/examples_images.npz`, about 60 MB) is not kept under
version control; `examples.py --plot` recomputes it when it is missing.
