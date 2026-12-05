"""A small writer and reader for ONNX models that needs nothing but numpy.

An ONNX file is one protocol-buffer message, ModelProto (onnx/onnx.proto). This module writes the messages a model
needs (tensors, value infos, attributes, nodes, graphs, functions, the model) straight in the protobuf wire format,
so the scenario models of afarch.onnxmodels can be rebuilt wherever numpy is installed; running them takes
onnxruntime. The files are plain ONNX: IR version 8, default-domain opset 18, and model-local functions in the
domain "afarch.hw". The CI job onnx-hdf5 loads every committed model with the onnx package and runs
onnx.checker.check_model(model, full_check=True) on it.

Builder
    m = Model("bias", doc="...", metadata={"scenario": "B"})
    g = m.graph
    d = g.input("pixels", "int64", ["H", "W"], doc="Q12 codes")
    y = g.op("Clip", d, g.const(np.int64(-32768), "WD_MIN"), g.const(np.int64(32767), "WD_MAX"), out="y")
    g.output(y, "int64", ["H", "W"])
    m.save("bias.onnx")

    Function bodies (Model.function) take Constant nodes instead of initializers; subgraphs (Graph.subgraph, for
    the body of Scan and Loop) share the value names of the whole model, which ONNX requires to be unique.

Reader
    load(path) returns the model as nested dicts (metadata, opsets, graph with nodes, attributes, initializers as
    numpy arrays, value infos, functions): enough to draw a graph, count operators or read the metadata without the
    onnx package (experiments/onnx_export.py renders the figures of onnx/README.md from it).
"""
import re
import struct
from pathlib import Path

import numpy as np

ELEM = {"float32": 1, "uint8": 2, "int8": 3, "uint16": 4, "int16": 5, "int32": 6, "int64": 7, "bool": 9,
        "float16": 10, "float64": 11, "uint32": 12, "uint64": 13}
ELEM_NAME = {v: k for k, v in ELEM.items()}
HW_DOMAIN = "afarch.hw"
OPSET = 18
IR_VERSION = 8


# =========================================================================================== wire format
def _varint(n):
    n = int(n) & 0xFFFFFFFFFFFFFFFF          # int64 / int32 negatives are sent as their 64-bit two's complement
    out = bytearray()
    while n > 0x7F:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def _f_int(f, v):
    return _varint(f << 3) + _varint(v)


def _f_len(f, b):
    return _varint(f << 3 | 2) + _varint(len(b)) + b


def _f_str(f, s):
    return _f_len(f, s.encode("utf-8"))


def _f_float(f, v):
    return _varint(f << 3 | 5) + struct.pack("<f", float(v))


# =============================================================================================== messages
def tensor_proto(arr, name="", doc=""):
    """TensorProto: dims (1), data_type (2), name (8), doc_string (12), raw_data (9, little endian)."""
    a = np.asarray(arr)
    if a.dtype.name not in ELEM:
        raise TypeError(f"no ONNX type for {a.dtype}")
    b = b"".join(_f_int(1, d) for d in a.shape) + _f_int(2, ELEM[a.dtype.name])
    if name:
        b += _f_str(8, name)
    if doc:
        b += _f_str(12, doc)
    return b + _f_len(9, np.ascontiguousarray(a, a.dtype.newbyteorder("<")).tobytes())


def type_proto(elem, shape):
    """TypeProto.tensor_type (1): elem_type (1) and an optional TensorShapeProto (2) of Dimension (1) messages
    (dim_value 1, dim_param 2; an empty Dimension is an unknown size). shape=None leaves the rank unknown."""
    t = _f_int(1, ELEM[elem])
    if shape is not None:
        dims = b""
        for d in shape:
            if d is None:
                dims += _f_len(1, b"")
            elif isinstance(d, str):
                dims += _f_len(1, _f_str(2, d))
            else:
                dims += _f_len(1, _f_int(1, int(d)))
        t += _f_len(2, dims)
    return _f_len(1, t)


def value_info_proto(name, elem, shape=None, doc=""):
    b = _f_str(1, name) + _f_len(2, type_proto(elem, shape))
    return b + (_f_str(3, doc) if doc else b"")


def attribute_proto(name, v):
    """AttributeProto: name (1), type (20) and one of f (2), i (3), s (4), t (5), g (6), floats (7), ints (8),
    strings (9), graphs (11)."""
    b = _f_str(1, name)
    if isinstance(v, Graph):
        return b + _f_int(20, 5) + _f_len(6, v.proto())
    if isinstance(v, (bool, int, np.integer)):
        return b + _f_int(20, 2) + _f_int(3, int(v))
    if isinstance(v, (float, np.floating)):
        return b + _f_int(20, 1) + _f_float(2, v)
    if isinstance(v, str):
        return b + _f_int(20, 3) + _f_len(4, v.encode("utf-8"))
    if isinstance(v, np.ndarray):
        return b + _f_int(20, 4) + _f_len(5, tensor_proto(v))
    if isinstance(v, (list, tuple)) and v:
        if all(isinstance(x, (int, np.integer)) and not isinstance(x, bool) for x in v):
            return b + _f_int(20, 7) + b"".join(_f_int(8, int(x)) for x in v)
        if all(isinstance(x, (float, np.floating)) for x in v):
            return b + _f_int(20, 6) + b"".join(_f_float(7, x) for x in v)
        if all(isinstance(x, str) for x in v):
            return b + _f_int(20, 8) + b"".join(_f_len(9, x.encode("utf-8")) for x in v)
        if all(isinstance(x, Graph) for x in v):
            return b + _f_int(20, 10) + b"".join(_f_len(11, x.proto()) for x in v)
    raise TypeError(f"attribute {name}: unsupported value {v!r}")


def node_proto(op, inputs, outputs, name="", domain="", attrs=None, doc=""):
    """NodeProto: input (1), output (2), name (3), op_type (4), attribute (5), doc_string (6), domain (7)."""
    b = b"".join(_f_str(1, i) for i in inputs) + b"".join(_f_str(2, o) for o in outputs)
    if name:
        b += _f_str(3, name)
    b += _f_str(4, op)
    for k, v in (attrs or {}).items():
        b += _f_len(5, attribute_proto(k, v))
    if doc:
        b += _f_str(6, doc)
    if domain:
        b += _f_str(7, domain)
    return b


def opset_proto(domain, version):
    return _f_str(1, domain) + _f_int(2, version)


def entry_proto(key, value):
    return _f_str(1, key) + _f_str(2, value)


# ================================================================================================ builder
class Namer:
    """Unique names within one scope (a model's graphs share one; every function has its own)."""

    def __init__(self):
        self.used = set()

    def __call__(self, base):
        base = re.sub(r"[^A-Za-z0-9_]", "_", base) or "t"
        if base[0].isdigit():
            base = "t" + base
        name, k = base, 1
        while name in self.used:
            k += 1
            name = f"{base}_{k}"
        self.used.add(name)
        return name


class Graph:
    """A graph under construction (the main graph, a Scan or Loop body, or a function body)."""

    def __init__(self, name, doc="", namer=None, nodenamer=None, function=False):
        self.name, self.doc, self.function = name, doc, function
        self.namer = namer or Namer()
        self.nodenamer = nodenamer or Namer()
        self.nodes, self.inits, self.inputs, self.outputs, self.vinfo = [], [], [], [], []
        self.in_names, self.out_names = [], []
        self._consts = {}

    # ------------------------------------------------------------------------------------------ values
    def input(self, name, elem="int64", shape=None, doc=""):
        n = self.namer(name)
        self.in_names.append(n)
        if not self.function:
            self.inputs.append(value_info_proto(n, elem, shape, doc))
        return n

    def const(self, value, name="c", doc="", dtype=None):
        """A constant: an initializer, or a Constant node inside a function. Equal constants of the same base name
        are created once."""
        a = np.asarray(value, dtype=dtype)
        key = (name, a.dtype.str, a.shape, a.tobytes())
        if key in self._consts:
            return self._consts[key]
        n = self.namer(name)
        if self.function:
            self.nodes.append(node_proto("Constant", [], [n], self.nodenamer("const_" + name), "",
                                         {"value": a}, doc))
        else:
            self.inits.append(tensor_proto(a, n, doc))
        self._consts[key] = n
        return n

    def i64(self, v, name="c", doc=""):
        return self.const(np.int64(v), name, doc)

    def op(self, op_type, *inputs, out=None, n_out=1, name=None, doc="", domain="", **attrs):
        """Add a node; returns its output name (or the list of names for n_out > 1)."""
        if out is None:
            out = op_type.lower()
        if isinstance(out, str):
            out = [out] if n_out == 1 else [f"{out}{k}" for k in range(n_out)]
        outs = [self.namer(o) for o in out]
        nname = self.nodenamer(name or outs[0])
        self.nodes.append(node_proto(op_type, ["" if i is None else i for i in inputs], outs, nname, domain,
                                     attrs, doc))
        return outs[0] if len(outs) == 1 else outs

    def output(self, value, elem="int64", shape=None, name=None, doc=""):
        """Declare value as a graph output (renamed through an Identity node when a name is given)."""
        if name is not None and name != value:
            value = self.op("Identity", value, out=name, name=name)
        self.out_names.append(value)
        if not self.function:
            self.outputs.append(value_info_proto(value, elem, shape, doc))
        return value

    def info(self, value, elem="int64", shape=None, doc=""):
        """Type, shape and description of an intermediate value (shown by graph viewers)."""
        self.vinfo.append(value_info_proto(value, elem, shape, doc))

    def subgraph(self, name, doc=""):
        """A body graph for Scan / Loop: it shares the model's value names and may read outer values."""
        return Graph(name, doc, self.namer, self.nodenamer)

    # ------------------------------------------------------------------------------------------ proto
    def proto(self):
        b = b"".join(_f_len(1, n) for n in self.nodes) + _f_str(2, self.name)
        b += b"".join(_f_len(5, t) for t in self.inits)
        if self.doc:
            b += _f_str(10, self.doc)
        b += b"".join(_f_len(11, v) for v in self.inputs) + b"".join(_f_len(12, v) for v in self.outputs)
        return b + b"".join(_f_len(13, v) for v in self.vinfo)


class Function(Graph):
    """A model-local function: a reusable hardware block (module) called as a node of op_type name."""

    def __init__(self, name, inputs, doc="", domain=HW_DOMAIN, opset=OPSET):
        super().__init__(name, doc, function=True)
        self.domain, self.opset = domain, opset
        self.args = [self.input(i) for i in inputs]

    def proto(self):
        b = _f_str(1, self.name) + b"".join(_f_str(4, i) for i in self.in_names)
        b += b"".join(_f_str(5, o) for o in self.out_names) + b"".join(_f_len(7, n) for n in self.nodes)
        if self.doc:
            b += _f_str(8, self.doc)
        b += _f_len(9, opset_proto("", self.opset)) + _f_len(9, opset_proto(HW_DOMAIN, 1))  # bodies call blocks too
        return b + _f_str(10, self.domain)


class Model:
    """An ONNX model: the main graph, its functions, opsets and metadata."""

    def __init__(self, name, doc="", metadata=None, producer="", producer_version="", domain="", version=1,
                 opset=OPSET, ir=IR_VERSION):
        self.graph = Graph(name)
        self.doc, self.metadata = doc, dict(metadata or {})
        self.producer, self.producer_version, self.domain, self.version = producer, producer_version, domain, version
        self.opset, self.ir = opset, ir
        self.functions = {}

    def function(self, name, inputs, doc=""):
        f = Function(name, inputs, doc, opset=self.opset)
        self.functions[name] = f
        return f

    def serialize(self):
        b = _f_int(1, self.ir)
        if self.producer:
            b += _f_str(2, self.producer)
        if self.producer_version:
            b += _f_str(3, self.producer_version)
        if self.domain:
            b += _f_str(4, self.domain)
        b += _f_int(5, self.version)
        if self.doc:
            b += _f_str(6, self.doc)
        b += _f_len(7, self.graph.proto()) + _f_len(8, opset_proto("", self.opset))
        if self.functions:
            b += _f_len(8, opset_proto(HW_DOMAIN, 1))
        b += b"".join(_f_len(14, entry_proto(k, str(v))) for k, v in self.metadata.items())
        return b + b"".join(_f_len(25, f.proto()) for f in self.functions.values())

    def save(self, path):
        data = self.serialize()
        Path(path).write_bytes(data)
        return len(data)


# ================================================================================================= reader
def _rd_varint(buf, i):
    shift = n = 0
    while True:
        c = buf[i]
        i += 1
        n |= (c & 0x7F) << shift
        if c < 0x80:
            return n, i
        shift += 7


def _parse(buf):
    """Generic parse: {field number: [values]}; varints as int, length-delimited as bytes, fixed as bytes."""
    out, i, n = {}, 0, len(buf)
    while i < n:
        key, i = _rd_varint(buf, i)
        f, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _rd_varint(buf, i)
        elif wt == 2:
            ln, i = _rd_varint(buf, i)
            v, i = bytes(buf[i:i + ln]), i + ln
        elif wt == 1:
            v, i = bytes(buf[i:i + 8]), i + 8
        elif wt == 5:
            v, i = bytes(buf[i:i + 4]), i + 4
        else:
            raise ValueError(f"wire type {wt}")
        out.setdefault(f, []).append(v)
    return out


def _s64(v):
    return v - (1 << 64) if v >= (1 << 63) else v


def _ints(vals):
    """A repeated int64 field, packed or not."""
    out = []
    for v in vals:
        if isinstance(v, bytes):
            i = 0
            while i < len(v):
                x, i = _rd_varint(v, i)
                out.append(_s64(x))
        else:
            out.append(_s64(v))
    return out


def _str(p, f, default=""):
    return p[f][0].decode("utf-8") if f in p else default


def decode_tensor(b):
    p = _parse(b)
    dims = _ints(p.get(1, []))
    dt = np.dtype(ELEM_NAME[p[2][0]]).newbyteorder("<")
    if 9 in p:
        a = np.frombuffer(p[9][0], dt).reshape(dims)
    elif 7 in p:
        a = np.array(_ints(p[7]), np.int64).reshape(dims)
    elif 5 in p:
        a = np.array(_ints(p[5]), np.int32).astype(dt).reshape(dims)
    elif 4 in p:
        a = np.frombuffer(b"".join(p[4]), "<f4").reshape(dims)
    else:
        a = np.zeros(dims, dt)
    return dict(name=_str(p, 8), doc=_str(p, 12), array=a.astype(dt.newbyteorder("=")))


def decode_value_info(b):
    p = _parse(b)
    elem, shape = None, None
    if 2 in p:
        tp = _parse(p[2][0])
        if 1 in tp:
            tt = _parse(tp[1][0])
            elem = ELEM_NAME.get(tt.get(1, [0])[0])
            if 2 in tt:
                shape = []
                for d in _parse(tt[2][0]).get(1, []):
                    dp = _parse(d)
                    shape.append(_s64(dp[1][0]) if 1 in dp else (_str(dp, 2) if 2 in dp else None))
    return dict(name=_str(p, 1), elem=elem, shape=shape, doc=_str(p, 3))


def decode_attribute(b):
    p = _parse(b)
    t = p.get(20, [0])[0]
    name = _str(p, 1)
    if t == 1:
        v = struct.unpack("<f", p[2][0])[0]
    elif t == 2:
        v = _s64(p[3][0])
    elif t == 3:
        v = p[4][0].decode("utf-8")
    elif t == 4:
        v = decode_tensor(p[5][0])["array"]
    elif t == 5:
        v = decode_graph(p[6][0])
    elif t == 6:
        v = [struct.unpack("<f", x)[0] for x in p.get(7, [])]
    elif t == 7:
        v = _ints(p.get(8, []))
    elif t == 8:
        v = [x.decode("utf-8") for x in p.get(9, [])]
    elif t == 10:
        v = [decode_graph(x) for x in p.get(11, [])]
    else:
        v = None
    return name, v


def decode_node(b):
    p = _parse(b)
    return dict(inputs=[x.decode() for x in p.get(1, [])], outputs=[x.decode() for x in p.get(2, [])],
                name=_str(p, 3), op_type=_str(p, 4), domain=_str(p, 7), doc=_str(p, 6),
                attrs=dict(decode_attribute(a) for a in p.get(5, [])))


def decode_graph(b):
    p = _parse(b)
    inits = [decode_tensor(t) for t in p.get(5, [])]
    return dict(name=_str(p, 2), doc=_str(p, 10), nodes=[decode_node(n) for n in p.get(1, [])],
                initializers={t["name"]: t["array"] for t in inits}, init_docs={t["name"]: t["doc"] for t in inits},
                inputs=[decode_value_info(v) for v in p.get(11, [])],
                outputs=[decode_value_info(v) for v in p.get(12, [])],
                value_info=[decode_value_info(v) for v in p.get(13, [])])


def decode_function(b):
    p = _parse(b)
    return dict(name=_str(p, 1), domain=_str(p, 10), doc=_str(p, 8), inputs=[x.decode() for x in p.get(4, [])],
                outputs=[x.decode() for x in p.get(5, [])], nodes=[decode_node(n) for n in p.get(7, [])],
                opset_import={_str(q, 1): _s64(q[2][0]) for q in map(_parse, p.get(9, []))})


def decode_model(b):
    p = _parse(b)
    return dict(ir_version=p[1][0], producer_name=_str(p, 2), producer_version=_str(p, 3), domain=_str(p, 4),
                model_version=p.get(5, [0])[0], doc=_str(p, 6), graph=decode_graph(p[7][0]),
                opset_import={_str(q, 1): _s64(q[2][0]) for q in map(_parse, p.get(8, []))},
                metadata={_str(q, 1): _str(q, 2) for q in map(_parse, p.get(14, []))},
                functions=[decode_function(f) for f in p.get(25, [])])


def load(path):
    return decode_model(Path(path).read_bytes())


def op_counts(model):
    """Operator counts of a decoded model: main graph, nested bodies and function bodies (each body once)."""
    counts = {}

    def walk(nodes):
        for n in nodes:
            key = n["op_type"] if not n["domain"] else f'{n["domain"]}.{n["op_type"]}'
            counts[key] = counts.get(key, 0) + 1
            for v in n["attrs"].values():
                if isinstance(v, dict) and "nodes" in v:
                    walk(v["nodes"])
    walk(model["graph"]["nodes"])
    for f in model["functions"]:
        walk(f["nodes"])
    return counts
