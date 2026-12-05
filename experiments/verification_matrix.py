"""Every configuration of every example and every smoke case, against every implementation: one matrix.

    python experiments/verification_matrix.py

Reads results/examples_hw.csv (experiments/examples_hw.py: the HLS C++ tops and the ONNX models on the whole frame,
the Verilog tops on the frame, a strip or a tile) and results/smoke.json (smoke/smoke.py: RTL, HLS and ONNX on 17
small cases). A cell is filled when that implementation ran the configuration and wrote the same words as the
bit-accurate model; the number is the count of output words compared. Writes figures/examples/verification_matrix.png.
"""
import json

import numpy as np
import matplotlib.pyplot as plt

from common import RESULTS, save, read_csv
from afarch.plotstyle import BLUE, ORANGE, AQUA, VIOLET, RED, INK, INK2, MUTED

IMPLS = [("HLS C++", "HLS C++\n(g++, full frame)", AQUA), ("RTL", "RTL\n(Icarus Verilog)", ORANGE),
         ("ONNX Runtime", "ONNX\n(onnxruntime, full frame)", VIOLET)]


def fmt(n):
    n = int(n)
    return f"{n / 1e6:.2f} M" if n >= 1e6 else (f"{n / 1e3:.0f} k" if n >= 1e3 else str(n))


def table(ax, rows, title):
    """rows: [(label, group, {impl: (match, words, region)})]."""
    n = len(rows)
    ax.set_xlim(-0.02, 1 + len(IMPLS))
    ax.set_ylim(n + 0.2, -1.6)
    ax.axis("off")
    for k, (_, lab, col) in enumerate(IMPLS):
        ax.text(1.5 + k, -0.85, lab, ha="center", va="center", fontsize=7.6, color=col, fontweight="bold",
                linespacing=1.15)
    last = None
    for i, (label, group, cells) in enumerate(rows):
        if group != last:
            ax.axhline(i - 0.5, color=MUTED, lw=0.7, xmin=0.0, xmax=1.0)
            ax.text(0.0, i - 0.08, group, fontsize=7.6, fontweight="bold", color=INK, va="top")
            last = group
        ax.text(0.16, i + 0.02, label, fontsize=6.9, color=INK2, va="center")
        for k, (impl, _, col) in enumerate(IMPLS):
            x = 1.08 + k
            if impl in cells:
                ok, words, region = cells[impl]
                fc = col if ok else RED
                ax.add_patch(plt.Rectangle((x, i - 0.4), 0.84, 0.8, facecolor=fc, alpha=0.22 if ok else 0.9,
                                           edgecolor=fc, lw=0.8))
                ax.text(x + 0.42, i + 0.02, ("= " if ok else "x ") + fmt(words), ha="center", va="center",
                        fontsize=6.6, color=INK)
            else:
                ax.text(x + 0.42, i + 0.02, "-", ha="center", va="center", fontsize=7, color=MUTED)
    ax.set_title(title, loc="left", fontsize=9.5, color=INK)


def main():
    hw = read_csv("examples_hw.csv")
    order, cells = [], {}
    for r in hw:
        key = (r["example"], r["config"])
        if key not in cells:
            order.append(key)
            cells[key] = {}
        cells[key][r["impl"]] = (r["match"] == "True", int(r["words"]), r["region"])
    rows = [(cfg, ex, cells[(ex, cfg)]) for ex, cfg in order]
    sm = json.loads((RESULTS / "smoke.json").read_text())["cases"]
    srows = []
    for c in sm:
        cl = {}
        for impl, tag in (("HLS C++", "hls"), ("RTL", "rtl"), ("ONNX Runtime", "onnx")):
            if c.get(tag) in ("PASS", "FAIL"):
                cl[impl] = (c[tag] == "PASS", c["pixels"], "")
        srows.append((c["case"], c["scenario"], cl))
    half = [r for r in rows if r[1][0] in "ABC"], [r for r in rows if r[1][0] in "DEF"]
    fig = plt.figure(figsize=(17.5, 13.2))
    gs = fig.add_gridspec(1, 3, wspace=0.06, left=0.01, right=0.99, top=0.9, bottom=0.02)
    table(fig.add_subplot(gs[0, 0]), half[0], "examples A-C: configuration, output words compared")
    table(fig.add_subplot(gs[0, 1]), half[1], "examples D-F")
    table(fig.add_subplot(gs[0, 2]), srows, "smoke cases (smoke/smoke.py), by scenario: output words compared")
    tot = {impl: sum(c[impl][1] for c in cells.values() if impl in c and c[impl][0]) for impl, _, _ in IMPLS}
    runs = {impl: sum(1 for c in cells.values() if impl in c) for impl, _, _ in IMPLS}
    bad = sum(1 for c in cells.values() for v in c.values() if not v[0]) + \
        sum(1 for r in srows for v in r[2].values() if not v[0])
    fig.suptitle("Four implementations, one answer: every configuration of the 18 examples and every smoke case, "
                 "word for word against the bit-accurate model", fontsize=13, y=0.985, fontweight="bold")
    fig.text(0.5, 0.947, "  |  ".join(f"{impl}: {runs[impl]} configurations, {fmt(tot[impl])} words equal"
                                      for impl, _, _ in IMPLS) + f"  |  mismatches: {bad}",
             ha="center", fontsize=9.5, color=INK2)
    fig.text(0.5, 0.928, "filled cell: the implementation ran the configuration and wrote the same words as the "
             "model (the number: output words compared; the RTL runs C on a 16-row strip and D, E on a tile); "
             "-: not run", ha="center", fontsize=8.5, color=MUTED)
    save(fig, "examples", "verification_matrix.png")


if __name__ == "__main__":
    main()
