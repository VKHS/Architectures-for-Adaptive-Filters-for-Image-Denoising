# sim/: bit-exact regressions of the RTL and the ONNX models

[Repository](../README.md) · [RTL](../rtl/README.md) · [testbenches](../tb/README.md) · [verification](../docs/05-verification.md)

| script | what it runs | cases | output |
|---|---|---|---|
| [`test_engines.py`](test_engines.py) | the six engines through [`tb/tb_engine.v`](../tb/tb_engine.v) on random, hostile step streams (rows of random length, drain bursts, idle cycles, pre-roll shifts, full-scale and saturating inputs, outliers for the gate, adaptation switched off); then the handshake engines back to back, to measure their initiation interval | 24 + 8 | [`results/rtl_engine_tests.json`](../results/rtl_engine_tests.json) |
| [`test_scenarios.py`](test_scenarios.py) | the complete scenario tops and the median baseline on image crops, several passes, every engine | 32 | [`results/rtl_scenario_tests.json`](../results/rtl_scenario_tests.json) |
| [`test_onnx.py`](test_onnx.py) | the twelve ONNX models of [`onnx/`](../onnx/README.md) in onnxruntime on small crops: every engine class, gated and plain, three window shapes, $L=16$ and 128, the modes of B and F; `--rebuild` also checks that rebuilding the models gives the committed bytes | 46 | [`results/onnx_tests.json`](../results/onnx_tests.json) |

```bash
python sim/test_engines.py              # all, a few seconds
python sim/test_engines.py df da        # some engines
python sim/test_scenarios.py            # all, about a minute
python sim/test_scenarios.py de c       # some groups: a, b, c, de, f, median
python sim/test_onnx.py --rebuild       # the ONNX models, a few seconds (needs onnxruntime)
```

Every output word must equal the model's (`np.array_equal`). The case tables are in
[5.1](../docs/05-verification.md#51-engines) and [5.2](../docs/05-verification.md#52-scenario-tops). The smoke
test of [`smoke/`](../smoke/README.md) adds the HLS C++ to the same kind of check, scenario by scenario.
