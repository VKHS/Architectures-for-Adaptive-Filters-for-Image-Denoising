"""The ONNX models of the scenarios: build them, describe them, draw them.

    python experiments/onnx_export.py              # build onnx/*.onnx, write the catalogue and the figures
    python experiments/onnx_export.py --figures    # the figures only (from the files in onnx/)

Writes onnx/*.onnx (afarch.onnxmodels), results/onnx_models.csv (one row per model: size, nodes, functions, inputs,
outputs and what it reproduced word for word: example configurations from results/examples_hw.csv, smoke cases from
results/smoke.json), results/onnx_catalogue.json (every input and output with type, shape and description, the
metadata and the operator counts) and the figures of onnx/README.md, drawn with graphviz from the files themselves:
figures/onnx/graph_<model>.png (the main graph and every nested Loop / Scan body) and figures/onnx/functions.png
(the hardware blocks, the functions of the domain afarch.hw). The word-for-word checks themselves are
experiments/examples_hw.py --only onnx (every example configuration, full frames) and smoke/smoke.py.
"""
import json
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import numpy as np

from common import REPO, RESULTS, FIG, write_csv, read_csv, save_palette
from afarch import onnxio, onnxmodels as om
from afarch.plotstyle import BLUE, ORANGE, AQUA, VIOLET, INK, INK2, MUTED

ONNX = REPO / "onnx"
OUT = FIG / "onnx"
ENGINE_FN = {"WeightView", "Fir", "ErrorSat"}
FRONT_FN = {"PlaneWaveRefs", "HighBandRow", "WindowTaps", "BlindSpotOffsets", "Reflect", "ObMean"}
ROM_FN = {"LogRom", "ExpRom"}
HELPER_FN = {"Asr", "Shl", "Sat16", "Sat24"}
MOVE = {"Gather", "GatherElements", "Concat", "Slice", "Unsqueeze", "Squeeze", "Reshape", "Transpose", "Expand",
        "Shape", "Range", "ConstantOfShape", "Compress", "ScatterElements", "Cast", "Constant"}
LOGIC = {"Where", "Equal", "Greater", "Less", "Not", "And", "Or"}
CONTROL = {"Loop", "Scan", "If"}
STYLE = {  # category -> fill, border
    "engine": ("#cde2fb", BLUE), "gate": ("#fbe0d4", ORANGE), "front": ("#d1efe3", "#0e8a5f"),
    "rom": ("#fff4d6", "#b07d00"), "helper": ("#eef4fd", "#5b8fd6"), "control": ("#e6e1fb", VIOLET),
    "move": ("#f4f3f0", "#a9a79f"), "arith": ("#ffffff", INK2), "logic": ("#fff8e6", "#c99700"),
    "in": ("#e9f6ef", "#0e8a5f"), "out": ("#fdebe3", ORANGE), "outer": ("#ffffff", MUTED), "table": ("#fff4d6", "#b07d00")}


def category(n):
    op = n["op_type"]
    if n["domain"] == onnxio.HW_DOMAIN:
        if op in ENGINE_FN:
            return "engine"
        if op == "Gate":
            return "gate"
        if op in FRONT_FN:
            return "front"
        if op in ROM_FN:
            return "rom"
        return "helper"
    if op in CONTROL:
        return "control"
    if op in MOVE:
        return "move"
    if op in LOGIC:
        return "logic"
    return "arith"


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _short(name, n=18):
    return name if len(name) <= n else name[:n - 1] + "~"


def to_dot(graph, rankdir="LR", outer_inits=None):
    """DOT text of one graph level: inputs, nodes (Identity removed), large constant tables, outer-scope values and
    outputs. Body graphs of Loop and Scan are drawn as single nodes here and separately as their own level."""
    inits = graph["initializers"]
    outer_inits = outer_inits if outer_inits is not None else {}
    alias = {}
    nodes = []
    for n in graph["nodes"]:
        if n["op_type"] == "Identity":
            alias[n["outputs"][0]] = n["inputs"][0]
        else:
            nodes.append(n)

    def res(t):
        while t in alias:
            t = alias[t]
        return t
    prod = {}
    for k, n in enumerate(nodes):
        for j, o in enumerate(n["outputs"]):
            prod[o] = (f"n{k}", j, len(n["outputs"]))
    L = [f'digraph G {{ rankdir={rankdir}; bgcolor="white"; pad=0.15; nodesep=0.16; ranksep=0.30; '
         'node [fontname="DejaVu Sans", fontsize=10, penwidth=1.1, margin="0.10,0.05"]; '
         'edge [fontname="DejaVu Sans", fontsize=7.5, color="#6f6d66", arrowsize=0.6, penwidth=0.9];']
    gin = {vi["name"] for vi in graph["inputs"]}
    for vi in graph["inputs"]:
        f, b = STYLE["in"]
        shp = "x".join("?" if d is None else str(d) for d in (vi["shape"] or [])) or "scalar"
        sub = (f'<BR/><FONT POINT-SIZE="7.5" COLOR="#52514e">{_esc(vi["elem"])} [{_esc(shp)}]</FONT>'
               if vi["elem"] else "")
        L.append(f'"in_{vi["name"]}" [shape=box, style="rounded,filled", fillcolor="{f}", color="{b}", '
                 f'label=<<B>{_esc(vi["name"])}</B>{sub}>];')
    used_tables, outer = set(), set()
    for k, n in enumerate(nodes):
        cat = category(n)
        f, b = STYLE[cat]
        op = n["op_type"]
        outs = ", ".join(_short(o) for o in n["outputs"])
        if cat == "control":
            body = n["attrs"].get("body")
            sub = sum(1 for x in body["nodes"] if x["op_type"] != "Identity") if body else 0
            lab = (f'<<B>{op} &quot;{_esc(n["name"])}&quot;</B><BR/><FONT POINT-SIZE="7.5">body: {sub} nodes'
                   f'</FONT><BR/><FONT POINT-SIZE="7" COLOR="#52514e">{_esc(outs)}</FONT>>')
            L.append(f'n{k} [shape=box3d, style="filled", fillcolor="{f}", color="{b}", label={lab}];')
        else:
            size = 10 if cat in ("engine", "gate", "front", "rom") else 8.5
            shape = "box" if cat in ("engine", "gate", "front", "rom", "helper") else "box"
            style = "rounded,filled,bold" if cat in ("engine", "gate", "front", "rom") else "rounded,filled"
            L.append(f'n{k} [shape={shape}, style="{style}", fillcolor="{f}", color="{b}", '
                     f'label=<<FONT POINT-SIZE="{size}"><B>{_esc(op)}</B></FONT><BR/><FONT POINT-SIZE="7" '
                     f'COLOR="#52514e">{_esc(outs)}</FONT>>];')
        for t in n["inputs"]:
            if not t:
                continue
            t2 = res(t)
            if t2 in prod:
                src, j, nout = prod[t2]
                lab = f' [label="{_esc(_short(t2, 14))}"]' if nout > 1 else ""
                L.append(f"{src} -> n{k}{lab};")
            elif t2 in gin:
                L.append(f'"in_{t2}" -> n{k};')
            elif t2 in inits or t2 in outer_inits:
                arr = inits.get(t2, outer_inits.get(t2) if isinstance(outer_inits, dict) else None)
                if arr is not None and np.size(arr) > 16:
                    used_tables.add(t2)
                    L.append(f'"tab_{t2}" -> n{k};')
            else:
                outer.add(t2)
                L.append(f'"outer_{t2}" -> n{k} [style=dashed];')
    for t in used_tables:
        f, b = STYLE["table"]
        a = inits[t] if t in inits else outer_inits[t]
        L.append(f'"tab_{t}" [shape=cylinder, style="filled", fillcolor="{f}", color="{b}", label=<<B>{_esc(t)}</B>'
                 f'<BR/><FONT POINT-SIZE="7.5">{a.dtype} [{"x".join(map(str, a.shape))}]</FONT>>];')
    for t in sorted(outer):
        L.append(f'"outer_{t}" [shape=box, style="rounded,dashed", color="{MUTED}", fontcolor="{INK2}", '
                 f'label=<<FONT POINT-SIZE="8">&#8593; {_esc(_short(t, 16))}</FONT>>];')
    for vi in graph["outputs"]:
        f, b = STYLE["out"]
        t = res(vi["name"])
        sub = f'<BR/><FONT POINT-SIZE="7.5" COLOR="#52514e">{_esc(vi["elem"])}</FONT>' if vi["elem"] else ""
        L.append(f'"out_{vi["name"]}" [shape=box, style="rounded,filled", fillcolor="{f}", color="{b}", '
                 f'label=<<B>{_esc(vi["name"])}</B>{sub}>];')
        if t in prod:
            src, j, nout = prod[t]
            L.append(f'{src} -> "out_{vi["name"]}";')
        elif t in gin:
            L.append(f'"in_{t}" -> "out_{vi["name"]}";')
        else:
            L.append(f'"outer_{t}" -> "out_{vi["name"]}" [style=dashed];')
            if t not in outer:
                L.append(f'"outer_{t}" [shape=box, style="rounded,dashed", color="{MUTED}", label=<<FONT '
                         f'POINT-SIZE="8">&#8593; {_esc(_short(t, 16))}</FONT>>];')
    L.append("}")
    return "\n".join(L)


def render(dot, path):
    r = subprocess.run(["dot", "-Tpng", "-Gdpi=150", "-o", str(path)], input=dot, text=True, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr)
    return path


def levels(graph, title, out):
    """The graph and its nested bodies, depth first: [(title, graph)]."""
    out.append((title, graph))
    for n in graph["nodes"]:
        body = n["attrs"].get("body")
        if isinstance(body, dict):
            levels(body, f'body of {n["op_type"]} "{n["name"]}"', out)
    return out


def scopes(graph):
    """Initializers visible in every level: the main graph's (the models keep all constants there)."""
    return dict(graph["initializers"])


def figure_model(name):
    import matplotlib.pyplot as plt
    from PIL import Image
    m = onnxio.load(ONNX / f"{name}.onnx")
    lv = levels(m["graph"], "main graph", [])
    root = scopes(m["graph"])
    imgs = []
    with tempfile.TemporaryDirectory() as td:
        for k, (title, g) in enumerate(lv):
            p = render(to_dot(g, "TB" if k == 0 else "LR", root if k else None), Path(td) / f"l{k}.png")
            imgs.append(np.asarray(Image.open(p).convert("RGB")))
    W = 15.5
    dpi_in = 150.0                                       # graphviz pixels per inch
    sizes = []
    for im in imgs:                                      # inches, at most the width of the figure
        w, h = im.shape[1] / dpi_in, im.shape[0] / dpi_in
        f = min(1.0, (W - 0.3) / w)
        sizes.append((w * f, h * f))
    fig_h = sum(h for _, h in sizes) + 0.6 * len(imgs) + 1.8
    fig = plt.figure(figsize=(W, fig_h))
    y = 1.0 - 0.95 / fig_h
    fig.text(0.01, 1.0 - 0.25 / fig_h, f"{name}.onnx", fontsize=13, fontweight="bold", color=INK, va="top")
    fig.text(0.01, 1.0 - 0.62 / fig_h, textwrap.shorten(m["doc"], 230), fontsize=8.5, color=INK2, va="top")
    for k, ((title, g), im, (w, h)) in enumerate(zip(lv, imgs, sizes)):
        ax = fig.add_axes([0.01, y - (h + 0.35) / fig_h, w / W, h / fig_h])
        ax.imshow(im, interpolation="lanczos")
        ax.set_axis_off()
        lab = f"({chr(97 + k)}) {title}"
        nn = sum(1 for x in g["nodes"] if x["op_type"] != "Identity")
        fig.text(0.01, y - 0.05 / fig_h, f"{lab}  -  {nn} nodes", fontsize=10, color=INK, fontweight="bold", va="top")
        y -= (h + 0.6) / fig_h
    # legend
    items = [("graph input", "in"), ("graph output", "out"), ("engine block", "engine"), ("gate", "gate"),
             ("front end", "front"), ("ROM / table", "rom"), ("arithmetic helper", "helper"), ("Loop / Scan", "control"),
             ("arithmetic op", "arith"), ("select / compare", "logic"), ("data movement", "move")]
    for row, part in enumerate((items[:6], items[6:])):
        x = 0.01
        yy = (0.86 - 0.3 * row) / fig_h
        for lab, cat in part:
            f, b = STYLE[cat]
            fig.patches.append(plt.Rectangle((x, yy - 0.09 / fig_h), 0.011, 0.18 / fig_h, transform=fig.transFigure,
                                             facecolor=f, edgecolor=b, lw=1.0))
            fig.text(x + 0.015, yy, lab, fontsize=8, color=INK2, va="center")
            x += 0.015 + 0.0058 * len(lab) + 0.03
    fig.text(0.01, 0.25 / fig_h, "dashed box with an arrow: a value the body reads from the enclosing graph;  "
             "cylinder: a constant table;  box3d: a Loop or Scan, whose body is the next panel", fontsize=8,
             color=MUTED, va="center")
    OUT.mkdir(parents=True, exist_ok=True)
    save_palette(fig, OUT / f"graph_{name}.png", dpi=150)
    plt.close(fig)
    print("wrote", f"figures/onnx/graph_{name}.png", flush=True)


def figure_functions():
    import matplotlib.pyplot as plt
    from PIL import Image
    funcs = {}
    for name in om.MODELS:
        for f in onnxio.load(ONNX / f"{name}.onnx")["functions"]:
            funcs.setdefault(f["name"], f)
    order = ["Asr", "Shl", "Sat16", "Sat24", "WeightView", "Fir", "ErrorSat", "Gate", "Reflect", "PlaneWaveRefs",
             "HighBandRow", "BlindSpotOffsets", "WindowTaps", "ObMean", "LogRom", "ExpRom"]
    order = [o for o in order if o in funcs]
    imgs = []
    with tempfile.TemporaryDirectory() as td:
        for nm in order:
            f = funcs[nm]
            g = dict(nodes=[n for n in f["nodes"] if n["op_type"] != "Constant"], initializers={},
                     inputs=[dict(name=i, elem="", shape=None) for i in f["inputs"]],
                     outputs=[dict(name=o, elem="", shape=None) for o in f["outputs"]], name=nm, doc="")
            consts = {o for n in f["nodes"] if n["op_type"] == "Constant" for o in n["outputs"]}
            dot = to_dot(g, "TB", outer_inits=consts).replace('[shape=box, style="rounded,dashed"', '[shape=plain, style="invis"')
            imgs.append(np.asarray(Image.open(render(dot, Path(td) / f"{nm}.png")).convert("RGB")))
    ncol = 4
    nrow = -(-len(order) // ncol)
    fig = plt.figure(figsize=(16, 6.0 * nrow))
    gs = fig.add_gridspec(nrow, ncol, hspace=0.5, wspace=0.12, top=0.955, bottom=0.05, left=0.015, right=0.985)
    fw, fh = fig.get_size_inches()
    for k, im in enumerate(imgs):                        # natural size (150 px per inch), shrunk only to fit
        nm = order[k]
        ax = fig.add_subplot(gs[k // ncol, k % ncol])
        bb = ax.get_position()
        cw, ch = bb.width * fw * 150, bb.height * fh * 150
        h, w = im.shape[:2]
        f = min(1.0, cw / w, ch / h)
        x0 = (cw - w * f) / 2
        ax.imshow(im, extent=(x0, x0 + w * f, h * f, 0), interpolation="lanczos")
        ax.set_xlim(0, cw)
        ax.set_ylim(ch, 0)
        ax.set_axis_off()
        cat = category(dict(op_type=nm, domain=onnxio.HW_DOMAIN))
        ax.set_title(nm, fontsize=11, fontweight="bold", color=STYLE[cat][1], loc="left")
        ax.text(0.0, -0.02, textwrap.fill(funcs[nm]["doc"], 56), transform=ax.transAxes, fontsize=7.2,
                color=INK2, va="top", ha="left")
    fig.suptitle("The hardware blocks as ONNX functions (domain afarch.hw): inputs green, outputs orange; scalar "
                 "constants (Constant nodes) are left out", fontsize=12, y=0.99)
    OUT.mkdir(parents=True, exist_ok=True)
    save_palette(fig, OUT / "functions.png", dpi=140)
    plt.close(fig)
    print("wrote figures/onnx/functions.png", flush=True)


def find_body(graph, name):
    """The body graph of the Loop / Scan node of that name (depth first)."""
    for n in graph["nodes"]:
        body = n["attrs"].get("body")
        if isinstance(body, dict):
            if n["name"] == name:
                return body
            b = find_body(body, name)
            if b is not None:
                return b
    return None


def figure_classes():
    """The three algorithmic classes as ONNX bodies (scenario C): the Scan body of the exact and the delayed model,
    and the row body of the block model, side by side."""
    import matplotlib.pyplot as plt
    from PIL import Image
    panels = [("C_canceller_exact", "pixels", "exact LMS  (lms_serial, lms_folded)",
               "Scan over the pixels; state: the accumulators A.\nThe update of sample n is in the weights of n + 1."),
              ("C_canceller_delayed", "pixels", "delayed LMS  (lms_df, lms_systolic)",
               "Scan over the pixels; state: A and the FIFO Q of the D pending update\nproducts (the pipeline "
               "registers). A += Q[0]; Q <- [Q[1:], g]: n's update lands at n + D + 1."),
              ("C_canceller_block", "rows", "block LMS  (lms_rowblock, lms_da)",
               "No Scan: the weights are frozen inside a row, so the row is one vector\nfilter (W x L) and its "
               "summed update G = e^T X is committed at the row end.")]
    imgs = []
    with tempfile.TemporaryDirectory() as td:
        for k, (model, body, _, _) in enumerate(panels):
            m = onnxio.load(ONNX / f"{model}.onnx")
            b = find_body(m["graph"], body)
            imgs.append(np.asarray(Image.open(render(to_dot(b, "TB", scopes(m["graph"])),
                                                     Path(td) / f"c{k}.png")).convert("RGB")))
    fig = plt.figure(figsize=(16, 9.6))
    gs = fig.add_gridspec(1, 3, wspace=0.06, left=0.01, right=0.99, top=0.83, bottom=0.03)
    fw, fh = fig.get_size_inches()
    colors = [BLUE, ORANGE, AQUA]
    for k, ((model, body, title, sub), im) in enumerate(zip(panels, imgs)):
        ax = fig.add_subplot(gs[0, k])
        bb = ax.get_position()
        cw, ch = bb.width * fw * 150, bb.height * fh * 150
        h, w = im.shape[:2]
        f = min(1.0, cw / w, ch / h)
        x0 = (cw - w * f) / 2
        ax.imshow(im, extent=(x0, x0 + w * f, h * f, 0), interpolation="lanczos")
        ax.set_xlim(0, cw)
        ax.set_ylim(ch, 0)
        ax.set_axis_off()
        fig.text(bb.x0 + 0.005, 0.925, title, fontsize=12, fontweight="bold", color=colors[k])
        fig.text(bb.x0 + 0.005, 0.905, textwrap.fill(sub.replace("\n", " "), 72), fontsize=8.5, color=INK2,
                 va="top", linespacing=1.35)
        fig.text(bb.x0 + 0.005, 0.838, f"{model}.onnx, body of {'Scan' if body == 'pixels' else 'Loop'} "
                 f"\"{body}\"", fontsize=8, color=MUTED, va="top")
    fig.suptitle("The three algorithmic classes in ONNX (scenario C, the same front end): what changes is the state "
                 "the loop carries", fontsize=13, y=0.99)
    OUT.mkdir(parents=True, exist_ok=True)
    save_palette(fig, OUT / "engine_classes.png", dpi=150)
    plt.close(fig)
    print("wrote figures/onnx/engine_classes.png", flush=True)


# ===================================================================================================== catalogue
def catalogue():
    hw = [r for r in read_csv("examples_hw.csv") if r["impl"] == "ONNX Runtime"] \
        if (RESULTS / "examples_hw.csv").exists() else []
    smoke = json.loads((RESULTS / "smoke.json").read_text())["cases"] if (RESULTS / "smoke.json").exists() else []
    sys.path.insert(0, str(REPO / "experiments"))
    from example_defs import build
    exs = build()
    cfg_model = {}
    for e in exs.values():
        for c in e.configs:
            names = ["F_ob_dark_frame", "F_reference_channel"] if c.kind == "f_ob_channel" else \
                [om.model_for(c.kind, c.kw.get("engine"))]
            cfg_model[(e.id, c.label)] = names
    smoke_model = {}
    sys.path.insert(0, str(REPO / "smoke"))
    import smoke as sm
    for X, fn in sm.CASES.items():
        for c in fn():
            smoke_model[c["name"]] = c["onnx_model"]
    rows, cat = [], {}
    for name, (_, _, scen, desc) in om.MODELS.items():
        p = ONNX / f"{name}.onnx"
        m = onnxio.load(p)
        counts = onnxio.op_counts(m)
        lv = levels(m["graph"], "main", [])
        mine = [r for r in hw if name in cfg_model.get((r["example"], r["config"]), [])]
        sm_cases = [c for c in smoke if smoke_model.get(c["case"]) == name]
        rows.append(dict(model=name, scenario=scen, description=desc, bytes=p.stat().st_size,
                         inputs=" ".join(v["name"] for v in m["graph"]["inputs"]),
                         outputs=" ".join(v["name"] for v in m["graph"]["outputs"]),
                         functions=" ".join(f["name"] for f in m["functions"]),
                         nodes_main=sum(1 for n in m["graph"]["nodes"] if n["op_type"] != "Identity"),
                         nodes_all=sum(v for k, v in counts.items() if k != "Identity"), levels=len(lv),
                         example_configs=len(mine), example_words=sum(int(r["words"]) for r in mine),
                         examples_match=all(r["match"] == "True" for r in mine) if mine else "",
                         smoke_cases=len(sm_cases),
                         smoke_pass=all(c.get("onnx") == "PASS" for c in sm_cases) if sm_cases else ""))
        cat[name] = dict(scenario=scen, description=desc, file=f"onnx/{name}.onnx", bytes=p.stat().st_size,
                         ir_version=m["ir_version"], opset_import=m["opset_import"], producer=m["producer_name"],
                         doc=m["doc"], metadata=m["metadata"], inputs=m["graph"]["inputs"],
                         outputs=m["graph"]["outputs"], functions=[f["name"] for f in m["functions"]],
                         operator_counts=counts, nested_levels=[t for t, _ in lv])
    write_csv("onnx_models.csv", rows)
    (RESULTS / "onnx_catalogue.json").write_text(json.dumps(cat, indent=1, default=str))
    print("wrote results/onnx_catalogue.json")


def main(argv):
    if "--figures" not in argv:
        sizes = om.build_all(ONNX)
        for k, v in sizes.items():
            print(f"onnx/{k}.onnx  {v / 1024:.1f} KiB")
        catalogue()
    sel = [a for a in argv if not a.startswith("--")] or list(om.MODELS)
    for name in sel:
        figure_model(name)
    if not [a for a in argv if not a.startswith("--")]:
        figure_functions()
        figure_classes()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
