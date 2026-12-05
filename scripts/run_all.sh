#!/usr/bin/env bash
# Regenerate every result and figure of the repository, in dependency order.
#
#   bash scripts/run_all.sh            # everything (tests, synthesis, experiments, figures)
#   bash scripts/run_all.sh --no-syn   # skip the Yosys runs (keeps results/synth_*.csv)
#
# Needs Python with requirements.txt (onnxruntime and h5py included), Icarus Verilog (iverilog, vvp), g++,
# graphviz (dot, for the ONNX graph figures) and, for synthesis, Yosys on the PATH. The examples through the Verilog
# tops (experiments/examples_hw.py without --no-rtl) take about an hour and the RTL runs of the HDF5 bundles
# (experiments/h5_bundles.py --rtl) about 25 minutes; neither is part of this script (the bundles reuse the cache).
set -euo pipefail
cd "$(dirname "$0")/.."

step() { printf '\n== %s\n' "$*"; }

step "ONNX models (onnx/*.onnx, their catalogue and graph figures)"
python experiments/onnx_export.py

step "RTL and ONNX against the models"
python sim/test_engines.py
python sim/test_scenarios.py
python sim/test_onnx.py --rebuild

step "Smoke tests: every scenario, RTL, HLS C++ and ONNX"
python smoke/smoke.py

if [[ "${1:-}" != "--no-syn" ]]; then
    step "Yosys synthesis (results/synth_engines.csv, results/synth_tops.csv)"
    python syn/synth_engines.py
    python syn/synth_tops.py
fi

step "Experiments"
python experiments/delay_sweep.py          # DLMS against the delay (figures/results/delay_sweep.png)
python experiments/rowblock_wordlength.py  # block LMS against the step, weight word length
python experiments/examples.py             # the 18 application examples
python experiments/examples_hw.py --no-rtl # the examples through the HLS C++ tops and the ONNX models
python experiments/engine_timing.py        # the six engines on the RTL: timing and update delay
python experiments/onnx_studies.py         # PSNR over the step and the delay, from the ONNX models
python experiments/algorithms.py           # the algorithm figures of the six scenarios
python experiments/design_space.py         # cycles per pixel against multipliers (reads the synthesis csv)

step "HDF5 bundles (h5/*.h5) and the figures built on them"
python experiments/h5_bundles.py           # needs the RTL cache of experiments/h5_bundles.py --rtl
python experiments/h5_bundles.py --figure
python experiments/datapath_tours.py
python experiments/verification_matrix.py

step "Block diagrams"
python experiments/diagrams.py
