"""HDF5 files of the repository (h5/): a writer and a reader with two backends.

The bundles in h5/ hold, for every scenario, the input frames, the configurations, the output words of the four
implementations (bit-accurate model, ONNX model, HLS C++ top, Verilog top), probes of the internal signals, the
scores and the verification records. They are written through h5py when it is installed, otherwise through the
HDF5 C library itself (libhdf5 1.10 or later, called with ctypes). Both write standard HDF5 files in the format
HDF5 1.8 reads (superblock 0, symbol-table groups), so h5py, MATLAB (h5info, h5read, h5readatt), HDFView and h5dump
all read them.

    with Writer("h5/A_notch.h5") as w:
        w.attrs("/", title="...", author="...")
        w.dataset("/A.1/input/noisy", codes, units="Q12 codes")    # intermediate groups are created
        w.group("/A.1/configs/serial", engine="lms_serial", S=12)
    b = read("h5/A_notch.h5")          # Bundle: b.data[path] -> numpy array, b.attrs[path] -> dict
    b["/A.1/input/noisy"], b.attrs["/A.1"]["title"]

Conventions: strings are variable-length UTF-8 (h5py returns str); booleans are the enum (FALSE = 0, TRUE = 1) that
h5py maps to numpy bool; arrays above 16 KiB are chunked and compressed (shuffle + deflate 4); no object timestamps
are stored, so the same content gives the same file.
"""
import ctypes
import ctypes.util
from pathlib import Path

import numpy as np

COMPRESS_ABOVE = 16 * 1024
CHUNK_BYTES = 256 * 1024


def _chunks(shape, itemsize):
    """Chunk shape: whole trailing dimensions, the first one cut so a chunk holds about CHUNK_BYTES."""
    if not shape:
        return None
    row = int(np.prod(shape[1:], dtype=np.int64)) * itemsize if len(shape) > 1 else itemsize
    n0 = max(1, min(shape[0], CHUNK_BYTES // max(row, 1)))
    return (n0,) + tuple(shape[1:])


def _as_array(v):
    """Attribute or dataset value -> numpy array (strings as an object array of str)."""
    if isinstance(v, (str, bytes)):
        return np.array(v if isinstance(v, str) else v.decode(), dtype=object)
    a = np.asarray(v)
    if a.dtype.kind in "UO":
        return np.array([str(x) for x in a.ravel()], dtype=object).reshape(a.shape)
    if a.dtype.kind == "b":
        return a.astype(np.bool_)
    if a.dtype.kind == "i" and a.dtype.itemsize < 8 and np.ndim(v) == 0 and isinstance(v, int):
        return a.astype(np.int64)
    return a


# ================================================================================================ libhdf5
class _C:
    """The few HDF5 C functions the writer and reader need (HDF5 >= 1.10, where hid_t is 64-bit)."""

    def __init__(self):
        lib = None
        names = [ctypes.util.find_library("hdf5_serial"), ctypes.util.find_library("hdf5"),
                 "libhdf5_serial.so.103", "libhdf5.so.103", "libhdf5.so.200", "libhdf5.so.310", "libhdf5.so",
                 "libhdf5.dylib", "hdf5.dll"]
        for nm in names:
            if not nm:
                continue
            try:
                lib = ctypes.CDLL(nm)
                break
            except OSError:
                pass
        if lib is None:
            raise ImportError("neither h5py nor the HDF5 C library (libhdf5) is installed")
        lib.H5open()
        v = [ctypes.c_uint() for _ in range(3)]
        lib.H5get_libversion(*[ctypes.byref(x) for x in v])
        self.version = tuple(x.value for x in v)
        if self.version[:2] < (1, 10):
            raise ImportError(f"libhdf5 {self.version} is older than 1.10")
        H, S, I, U, Vp = ctypes.c_int64, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p
        P = ctypes.POINTER(ctypes.c_uint64)

        def f(name, res, *args):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = res, list(args)
            return fn
        self.Fcreate, self.Fopen, self.Fclose = f("H5Fcreate", H, S, U, H, H), f("H5Fopen", H, S, U, H), \
            f("H5Fclose", I, H)
        self.Gcreate, self.Gclose = f("H5Gcreate2", H, H, S, H, H, H), f("H5Gclose", I, H)
        self.Screate, self.Screate_simple, self.Sclose = f("H5Screate", H, I), f("H5Screate_simple", H, I, P, P), \
            f("H5Sclose", I, H)
        self.Sndims, self.Sdims = f("H5Sget_simple_extent_ndims", I, H), f("H5Sget_simple_extent_dims", I, H, P, P)
        self.Pcreate, self.Pclose = f("H5Pcreate", H, H), f("H5Pclose", I, H)
        self.Pset_chunk, self.Pset_deflate = f("H5Pset_chunk", I, H, I, P), f("H5Pset_deflate", I, H, U)
        self.Pset_shuffle, self.Pset_track = f("H5Pset_shuffle", I, H), f("H5Pset_obj_track_times", I, H, I)
        self.Pset_inter = f("H5Pset_create_intermediate_group", I, H, U)
        self.Dcreate, self.Dopen = f("H5Dcreate2", H, H, S, H, H, H, H, H), f("H5Dopen2", H, H, S, H)
        self.Dwrite, self.Dread = f("H5Dwrite", I, H, H, H, H, H, Vp), f("H5Dread", I, H, H, H, H, H, Vp)
        self.Dspace, self.Dtype, self.Dclose = f("H5Dget_space", H, H), f("H5Dget_type", H, H), f("H5Dclose", I, H)
        self.Acreate, self.Aopen = f("H5Acreate2", H, H, S, H, H, H, H), f("H5Aopen", H, H, S, H)
        self.Awrite, self.Aread = f("H5Awrite", I, H, H, Vp), f("H5Aread", I, H, H, Vp)
        self.Aspace, self.Atype, self.Aclose = f("H5Aget_space", H, H), f("H5Aget_type", H, H), f("H5Aclose", I, H)
        self.Aexists, self.Adelete = f("H5Aexists", I, H, S), f("H5Adelete", I, H, S)
        self.Tcopy, self.Tclose = f("H5Tcopy", H, H), f("H5Tclose", I, H)
        self.Tset_size, self.Tset_cset = f("H5Tset_size", I, H, ctypes.c_size_t), f("H5Tset_cset", I, H, I)
        self.Tenum_create, self.Tenum_insert = f("H5Tenum_create", H, H), f("H5Tenum_insert", I, H, S, Vp)
        self.Tclass, self.Tsize, self.Tsign = f("H5Tget_class", I, H), f("H5Tget_size", ctypes.c_size_t, H), \
            f("H5Tget_sign", I, H)
        self.Tis_vlstr = f("H5Tis_variable_str", I, H)
        self.Oopen, self.Oclose, self.Itype = f("H5Oopen", H, H, S, H), f("H5Oclose", I, H), f("H5Iget_type", I, H)
        self.Lexists = f("H5Lexists", I, H, S, H)
        self.Dvlen_reclaim = f("H5Dvlen_reclaim", I, H, H, H, Vp)
        self.cb_link = ctypes.CFUNCTYPE(I, H, S, Vp, Vp)
        self.cb_attr = ctypes.CFUNCTYPE(I, H, S, Vp, Vp)
        lit = getattr(lib, "H5Literate2", None) or lib.H5Literate
        lit.restype, lit.argtypes = I, [H, I, I, P, self.cb_link, Vp]
        self.Literate = lit
        self.Aiterate = f("H5Aiterate2", I, H, I, I, P, self.cb_attr, Vp)
        g = lambda n: H.in_dll(lib, n).value  # noqa: E731
        self.T = {np.dtype(k): g(v) for k, v in {
            "int8": "H5T_STD_I8LE_g", "int16": "H5T_STD_I16LE_g", "int32": "H5T_STD_I32LE_g",
            "int64": "H5T_STD_I64LE_g", "uint8": "H5T_STD_U8LE_g", "uint16": "H5T_STD_U16LE_g",
            "uint32": "H5T_STD_U32LE_g", "uint64": "H5T_STD_U64LE_g", "float32": "H5T_IEEE_F32LE_g",
            "float64": "H5T_IEEE_F64LE_g"}.items()}
        self.C_S1 = g("H5T_C_S1_g")
        self.P_DCREATE, self.P_LCREATE, self.P_GCREATE = g("H5P_CLS_DATASET_CREATE_ID_g"), \
            g("H5P_CLS_LINK_CREATE_ID_g"), g("H5P_CLS_GROUP_CREATE_ID_g")

    # ---------------------------------------------------------------------------------------------- types
    def vlstr(self):
        t = self.Tcopy(self.C_S1)
        self.Tset_size(t, ctypes.c_size_t(-1).value)          # H5T_VARIABLE
        self.Tset_cset(t, 1)                                  # H5T_CSET_UTF8
        return t

    def booltype(self):
        t = self.Tenum_create(self.T[np.dtype("int8")])
        for name, val in ((b"FALSE", 0), (b"TRUE", 1)):
            v = ctypes.c_int8(val)
            self.Tenum_insert(t, name, ctypes.byref(v))
        return t

    def filetype(self, a):
        """(HDF5 type id, owned?, buffer) for a numpy array prepared by _as_array."""
        if a.dtype == object:
            enc = [s.encode("utf-8") for s in a.ravel()]
            buf = (ctypes.c_char_p * max(len(enc), 1))(*enc)
            return self.vlstr(), True, buf
        if a.dtype == np.bool_:
            return self.booltype(), True, np.ascontiguousarray(a.astype(np.int8))
        return self.T[a.dtype], False, np.ascontiguousarray(a, a.dtype.newbyteorder("<"))

    def space(self, shape):
        if not shape:
            return self.Screate(0)                            # H5S_SCALAR
        dims = (ctypes.c_uint64 * len(shape))(*shape)
        return self.Screate_simple(len(shape), dims, None)


def _ptr(buf):
    return ctypes.cast(buf, ctypes.c_void_p) if not isinstance(buf, np.ndarray) else buf.ctypes.data_as(ctypes.c_void_p)


class _LibWriter:
    def __init__(self, path):
        self.c = _C()
        self.f = self.c.Fcreate(str(path).encode(), 2, 0, 0)    # H5F_ACC_TRUNC, default property lists
        if self.f < 0:
            raise OSError(f"cannot create {path}")
        self.lcpl = self.c.Pcreate(self.c.P_LCREATE)
        self.c.Pset_inter(self.lcpl, 1)
        self.gcpl = self.c.Pcreate(self.c.P_GCREATE)
        self.c.Pset_track(self.gcpl, 0)

    def _exists(self, path):
        if path == "/":
            return True
        parts, cur = path.strip("/").split("/"), ""
        for p in parts:
            cur += "/" + p
            if self.c.Lexists(self.f, cur.encode(), 0) <= 0:
                return False
        return True

    def group(self, path):
        if not self._exists(path):
            g = self.c.Gcreate(self.f, path.encode(), self.lcpl, self.gcpl, 0)
            if g < 0:
                raise OSError(f"cannot create group {path}")
            self.c.Gclose(g)

    def dataset(self, path, a):
        c = self.c
        t, own, buf = c.filetype(a)
        sp = c.space(a.shape)
        dcpl = c.Pcreate(c.P_DCREATE)
        c.Pset_track(dcpl, 0)
        nbytes = a.size * (16 if a.dtype == object else a.dtype.itemsize)
        if a.ndim and nbytes > COMPRESS_ABOVE and a.dtype != object:
            ch = _chunks(a.shape, a.dtype.itemsize)
            c.Pset_chunk(dcpl, a.ndim, (ctypes.c_uint64 * a.ndim)(*ch))
            c.Pset_shuffle(dcpl)
            c.Pset_deflate(dcpl, 4)
        d = c.Dcreate(self.f, path.encode(), t, sp, self.lcpl, dcpl, 0)
        if d < 0:
            raise OSError(f"cannot create dataset {path}")
        if a.size and c.Dwrite(d, t, 0, 0, 0, _ptr(buf)) < 0:
            raise OSError(f"cannot write {path}")
        c.Dclose(d), c.Pclose(dcpl), c.Sclose(sp)
        if own:
            c.Tclose(t)

    def attr(self, path, name, a):
        c = self.c
        o = c.Oopen(self.f, path.encode(), 0)
        if c.Aexists(o, name.encode()) > 0:
            c.Adelete(o, name.encode())
        t, own, buf = c.filetype(a)
        sp = c.space(a.shape)
        h = c.Acreate(o, name.encode(), t, sp, 0, 0)
        if h < 0 or c.Awrite(h, t, _ptr(buf)) < 0:
            raise OSError(f"cannot write attribute {name} of {path}")
        c.Aclose(h), c.Sclose(sp), c.Oclose(o)
        if own:
            c.Tclose(t)

    def close(self):
        self.c.Pclose(self.lcpl), self.c.Pclose(self.gcpl)
        self.c.Fclose(self.f)


class _LibReader:
    """Read a whole file through libhdf5: every dataset and attribute, by path."""

    def __init__(self, path):
        self.c = _C()
        self.path = path

    def _read(self, obj, is_attr):
        c = self.c
        sp = c.Aspace(obj) if is_attr else c.Dspace(obj)
        t = c.Atype(obj) if is_attr else c.Dtype(obj)
        nd = c.Sndims(sp)
        dims = (ctypes.c_uint64 * max(nd, 1))()
        c.Sdims(sp, dims, None)
        shape = tuple(int(dims[k]) for k in range(nd))
        n = int(np.prod(shape, dtype=np.int64)) if shape else 1
        cls, size = c.Tclass(t), c.Tsize(t)
        rd = (lambda mt, p: c.Aread(obj, mt, p)) if is_attr else (lambda mt, p: c.Dread(obj, mt, 0, 0, 0, p))
        if cls == 3:                                          # H5T_STRING
            if c.Tis_vlstr(t) > 0:
                mt = c.vlstr()
                buf = (ctypes.c_char_p * max(n, 1))()
                rd(mt, ctypes.cast(buf, ctypes.c_void_p))
                vals = [(buf[k] or b"").decode("utf-8") for k in range(n)]
                c.Dvlen_reclaim(mt, sp, 0, ctypes.cast(buf, ctypes.c_void_p))
                c.Tclose(mt)
            else:
                raw = ctypes.create_string_buffer(n * size)
                rd(t, ctypes.cast(raw, ctypes.c_void_p))
                vals = [raw.raw[k * size:(k + 1) * size].split(b"\0")[0].decode("utf-8") for k in range(n)]
            out = vals[0] if not shape else np.array(vals, dtype=object).reshape(shape)
        elif cls == 8:                                        # H5T_ENUM: the bool type
            a = np.empty(n, np.int8)
            mt = c.booltype()
            rd(mt, _ptr(a))
            c.Tclose(mt)
            out = a.astype(bool).reshape(shape) if shape else bool(a[0])
        else:
            if cls == 0:
                dt = np.dtype(f"{'i' if c.Tsign(t) == 1 else 'u'}{size}")
            elif cls == 1:
                dt = np.dtype(f"f{size}")
            else:
                raise TypeError(f"HDF5 class {cls} is not read here")
            a = np.empty(n, dt)
            rd(c.T[dt], _ptr(a))
            out = a.reshape(shape) if shape else a[0]
        c.Sclose(sp), c.Tclose(t)
        return out

    def _attrs(self, obj):
        names = []
        cb = self.c.cb_attr(lambda loc, name, info, data: names.append(name.decode()) or 0)
        self.c.Aiterate(obj, 0, 0, None, cb, None)
        out = {}
        for nm in names:
            a = self.c.Aopen(obj, nm.encode(), 0)
            out[nm] = self._read(a, True)
            self.c.Aclose(a)
        return out

    def read(self):
        c = self.c
        f = c.Fopen(str(self.path).encode(), 0, 0)
        if f < 0:
            raise OSError(f"cannot open {self.path}")
        data, attrs = {}, {}

        def walk(path):
            o = c.Oopen(f, path.encode(), 0)
            attrs[path] = self._attrs(o)
            kind = c.Itype(o)
            if kind == 5:                                     # H5I_DATASET
                data[path] = self._read(o, False)
            elif kind == 2:                                   # H5I_GROUP
                names = []
                cb = c.cb_link(lambda g, name, info, d: names.append(name.decode()) or 0)
                c.Literate(o, 0, 0, None, cb, None)
                for nm in names:
                    walk(("" if path == "/" else path) + "/" + nm)
            c.Oclose(o)
        walk("/")
        c.Fclose(f)
        return data, attrs


# =================================================================================================== h5py
class _H5pyWriter:
    def __init__(self, path, h5py):
        self.h5py = h5py
        self.f = h5py.File(path, "w")

    def group(self, path):
        h5py = self.h5py
        cur = self.f
        for p in path.strip("/").split("/"):
            if not p:
                continue
            if p not in cur:
                gcpl = h5py.h5p.create(h5py.h5p.GROUP_CREATE)
                gcpl.set_obj_track_times(False)
                h5py.h5g.create(cur.id, p.encode(), gcpl=gcpl)
            cur = cur[p]

    def _value(self, a):
        if a.dtype == object:
            return np.array(a, dtype=self.h5py.string_dtype()) if a.shape else str(a[()])
        return a

    def dataset(self, path, a):
        parent = path.rsplit("/", 1)[0] or "/"
        self.group(parent)
        nbytes = a.size * (16 if a.dtype == object else a.dtype.itemsize)
        kw = dict(track_times=False)
        if a.ndim and nbytes > COMPRESS_ABOVE and a.dtype != object:
            kw.update(chunks=_chunks(a.shape, a.dtype.itemsize), compression="gzip", compression_opts=4, shuffle=True)
        self.f.create_dataset(path, data=self._value(a), **kw)

    def attr(self, path, name, a):
        self.f[path].attrs[name] = self._value(a)

    def close(self):
        self.f.close()


def _h5py():
    try:
        import h5py
        return h5py
    except ImportError:
        return None


# ================================================================================================= public
class Writer:
    """Write groups, datasets and attributes by absolute path. backend: None (h5py if installed, else libhdf5),
    "h5py" or "libhdf5"."""

    def __init__(self, path, backend=None):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        h5py = _h5py() if backend in (None, "h5py") else None
        if backend == "h5py" and h5py is None:
            raise ImportError("h5py is not installed")
        self.backend = "h5py" if h5py is not None else "libhdf5"
        self.w = _H5pyWriter(path, h5py) if h5py is not None else _LibWriter(path)

    def group(self, path, **attrs):
        self.w.group(path)
        self.attrs(path, **attrs)
        return path

    def dataset(self, path, data, **attrs):
        self.w.dataset(path, _as_array(data))
        self.attrs(path, **attrs)
        return path

    def attrs(self, path, **attrs):
        for k, v in attrs.items():
            if v is not None:
                self.w.attr(path, k, _as_array(v))

    def close(self):
        self.w.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Bundle:
    """A whole HDF5 file in memory: data[path] -> array (or str / scalar), attrs[path] -> dict."""

    def __init__(self, data, attrs, backend):
        self.data, self.attrs, self.backend = data, attrs, backend

    def __getitem__(self, path):
        return self.data[path]

    def __contains__(self, path):
        return path in self.data or path in self.attrs

    def groups(self, prefix="/"):
        """Immediate child groups of prefix."""
        pre = prefix.rstrip("/") + "/"
        out = set()
        for p in list(self.attrs):
            if p.startswith(pre) and p != pre.rstrip("/") and p not in self.data:
                rest = p[len(pre):]
                if rest and "/" not in rest:
                    out.add(rest)
        return sorted(out)

    def tree(self, max_attrs=3):
        """Text listing of the file (groups, datasets with shape and type, a few attributes)."""
        lines = []
        for p in sorted(self.attrs):
            depth = p.count("/") - (1 if p != "/" else 0)
            name = p.rsplit("/", 1)[-1]
            if p == "/":
                lines.append("/")
            elif p in self.data:
                v = self.data[p]
                desc = f"{np.shape(v)} {getattr(v, 'dtype', type(v).__name__)}"
                lines.append("  " * depth + f"{name}  [{desc}]")
            else:
                lines.append("  " * depth + f"{name}/")
            depth = max(depth, 0)
            for k, v in list(self.attrs[p].items())[:max_attrs]:
                lines.append("  " * depth + f"    @{k} = {str(v)[:70]}")
        return "\n".join(lines)


def read(path, backend=None):
    """Read every dataset and attribute of an HDF5 file (h5py if installed, else libhdf5)."""
    h5py = _h5py() if backend in (None, "h5py") else None
    if h5py is None:
        data, attrs = _LibReader(path).read()
        return Bundle(data, attrs, "libhdf5")
    data, attrs = {}, {}

    def conv(v):
        if isinstance(v, bytes):
            return v.decode("utf-8")
        if isinstance(v, np.ndarray) and v.dtype.kind in "OS":
            return np.array([x.decode("utf-8") if isinstance(x, bytes) else str(x) for x in v.ravel()],
                            dtype=object).reshape(v.shape)
        return v

    with h5py.File(path, "r") as f:
        attrs["/"] = {k: conv(v) for k, v in f.attrs.items()}

        def visit(name, obj):
            p = "/" + name
            attrs[p] = {k: conv(v) for k, v in obj.attrs.items()}
            if isinstance(obj, h5py.Dataset):
                data[p] = conv(obj[()])
        f.visititems(visit)
    return Bundle(data, attrs, "h5py")
