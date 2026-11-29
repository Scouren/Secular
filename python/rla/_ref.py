"""Reference implementation of the native `_core` contract, in plain Python.

This file is the specification of `src/host/pyext.zig`: same functions, same
JSON in, same JSON (or bytes) out, same error codes. Tests run both and
compare (differential test). `rla` itself only ever calls `_core`.

Errors are raised as `ValueError("Code: message")`; `rla` maps the code to an
`rla.Error` subclass.

ponytail: exact Fractions and O(V*E) Bellman-Ford; the Zig twin is the fast one.
"""
from __future__ import annotations

import json
import math
import struct
from fractions import Fraction as F

# ---------------------------------------------------------------- registry
# Handles index a module table; a freed slot is never reused (v0).

_registries: list[dict | None] = []


def registry_new() -> int:
    _registries.append({})
    return len(_registries) - 1


def registry_free(h: int) -> None:
    _table(h)
    _registries[h] = None


def _table(h: int) -> dict:
    if not 0 <= h < len(_registries) or _registries[h] is None:
        raise ValueError(f"StaleHandle: registry {h}")
    return _registries[h]


def register(h: int, req: str) -> None:
    r = json.loads(req)
    key = (r["block"], r["view"], r["schema"])
    t = _table(h)
    if key in t:
        raise ValueError(f"DuplicateRegistration: {json.dumps(list(key))} already implemented by {t[key]['impl']}")
    t[key] = {"impl": r["impl"], "version": int(r["version"])}


def resolve(h: int, req: str) -> str:
    r = json.loads(req)
    key = (r["block"], r["view"], r["schema"])
    t = _table(h)
    if key in t:
        return json.dumps(t[key])
    candidates = sorted([list(k) for k in t if k[0] == key[0]])
    raise ValueError(f"MissingImplementation: {json.dumps({'want': list(key), 'candidates': candidates})}")


# ------------------------------------------------------------------- solve
# Rows: sum(coef * var) + const  (== | >=)  0, integer coefficients, DBU.
# Optional `either`: [{id, alts: [[row, ...], ...]}, ...] and `tries` (default
# 256). Alternatives are tried in declaration order (mixed radix, the last
# group fastest); the first satisfied one wins and `chosen` holds its index
# per group. All tried and none satisfied: the first attempt's status with
# the union of every attempt's core. `tries` attempts made and some left:
# `exhausted`, core = every alternative row.

def solve(req: str) -> str:
    r = json.loads(req)
    n = len(r["vars"])
    for row in r["rows"]:
        _check_row(row, n)
    groups = [g["alts"] for g in r.get("either", [])]
    for g, alts in zip(r.get("either", []), groups):
        if not alts:
            raise ValueError(f"BadRow: either {g['id']} has no alternatives")
        for alt in alts:
            for row in alt:
                _check_row(row, n)
    tries = r.get("tries", 256)
    if tries < 1:
        raise ValueError(f"BadRow: tries {tries} < 1")
    choice = [0] * len(groups)
    first, core = None, set()
    for _ in range(tries):
        out = json.loads(_attempt(r["rows"] + [row for alts, c in zip(groups, choice) for row in alts[c]], n))
        if out["status"] == "satisfied":
            out["chosen"] = list(choice)
            return json.dumps(out)
        first = first or out
        core |= set(out["core"])
        i = len(choice) - 1
        while i >= 0:
            choice[i] += 1
            if choice[i] < len(groups[i]):
                break
            choice[i] = 0
            i -= 1
        if i < 0:
            return _out(first["status"], n, core=core)
    return _out("exhausted", n, core={row["id"] for alts in groups for alt in alts for row in alt})


def _check_row(row, n):
    for v, c in row["terms"]:
        if not 0 <= v < n:
            raise ValueError(f"BadRow: {row['id']} names variable {v} of {n}")
    if row["kind"] not in ("eq", "ge"):
        raise ValueError(f"BadRow: {row['id']} kind {row['kind']}")


def _attempt(rows, n) -> str:
    eqs, ges = [], []
    for row in rows:
        terms = {}
        for v, c in row["terms"]:
            terms[v] = terms.get(v, 0) + F(c)
        terms = {v: c for v, c in terms.items() if c}
        (eqs if row["kind"] == "eq" else ges).append((terms, F(row["const"]), {row["id"]}))

    # Equalities: exact elimination; pivot = lowest-index variable.
    pivots: dict[int, tuple[dict, F, set]] = {}  # var -> (terms over free vars, const, provenance); var = terms + const
    for terms, const, prov in eqs:
        terms, const, prov = _substitute(terms, const, prov, pivots)
        if not terms:
            if const != 0:
                return _out("infeasible", n, core=prov)
            continue
        p = min(terms)
        cp = terms.pop(p)
        expr = {v: -c / cp for v, c in terms.items()}
        k = -const / cp
        for q, (t, c, pv) in list(pivots.items()):
            if p in t:
                a = t.pop(p)
                for v, cv in expr.items():
                    t[v] = t.get(v, 0) + a * cv
                    if t[v] == 0:
                        del t[v]
                pivots[q] = (t, c + a * k, pv | prov)
        pivots[p] = (expr, k, prov)

    # Inequalities over free variables: difference form only.
    zero = n
    edges = []  # (u, v, w, ids): x_v >= x_u + w
    for terms, const, prov in ges:
        terms, const, prov = _substitute(terms, const, prov, pivots)
        if not terms:
            if const < 0:
                return _out("infeasible", n, core=prov)
            continue
        if len(terms) == 1:
            (v, k), = terms.items()
            if k > 0:
                edges.append((zero, v, math.ceil(-const / k), prov))
            else:
                edges.append((v, zero, -math.floor(const / -k), prov))
            continue
        if len(terms) != 2:
            return _out("unsupported", n, core=prov)
        (i, ki), (j, kj) = sorted(terms.items())
        if ki == -kj:
            if ki > 0:
                edges.append((j, i, math.ceil(-const / ki), prov))
            else:
                edges.append((i, j, math.ceil(-const / kj), prov))
            continue
        return _out("unsupported", n, core=prov)

    x = [0] * (n + 1)
    pred = [None] * (n + 1)
    for it in range(n + 2):
        changed = None
        for u, v, w, prov in edges:
            if x[u] + w > x[v]:
                x[v] = x[u] + w
                pred[v] = (u, prov)
                changed = v
        if changed is None:
            break
        if it == n + 1:
            return _out("infeasible", n, core=_cycle(pred, changed, n + 1))
    shift = x[zero]
    vals: list[F] = [F(v - shift) for v in x[:n]]
    for p, (t, c, prov) in pivots.items():
        vals[p] = c + sum(cv * vals[v] for v, cv in t.items())
    off = set()
    for p, (t, c, prov) in pivots.items():
        if vals[p].denominator != 1:
            off |= prov
    if off:
        return _out("off_grid", n, core=off)
    ints = [int(v) for v in vals]
    for row in rows:
        s = sum(c * ints[v] for v, c in row["terms"]) + row["const"]
        if (row["kind"] == "eq" and s != 0) or (row["kind"] == "ge" and s < 0):
            return _out("violated", n, core={row["id"]})
    used = {v for row in rows for v, c in row["terms"] if c}
    return _out("satisfied", n, values=ints, free=[v for v in range(n) if v not in used])


def _substitute(terms, const, prov, pivots):
    terms = dict(terms)
    for p in [v for v in terms if v in pivots]:
        a = terms.pop(p)
        t, c, pv = pivots[p]
        for v, cv in t.items():
            terms[v] = terms.get(v, 0) + a * cv
            if terms[v] == 0:
                del terms[v]
        const += a * c
        prov = prov | pv
    return terms, const, prov


def _cycle(pred, start, count):
    v = start
    for _ in range(count):
        v = pred[v][0]
    ids, u = set(), v
    while True:
        p, prov = pred[u]
        ids |= prov
        u = p
        if u == v:
            return ids


def _out(status, n, *, values=None, core=(), free=()):
    return json.dumps({"status": status, "values": values if values is not None else [0] * n,
                       "core": sorted(core), "free": list(free), "chosen": []})


# ----------------------------------------------------------------- flatten
# D4 orientation matrices (a, b, c, d): (x, y) -> (a x + b y, c x + d y).
ORIENT = {
    "R0": (1, 0, 0, 1), "R90": (0, -1, 1, 0), "R180": (-1, 0, 0, -1), "R270": (0, 1, -1, 0),
    "MX": (1, 0, 0, -1), "MY": (-1, 0, 0, 1), "MXR90": (0, 1, 1, 0), "MYR90": (0, -1, -1, 0),
}


def flatten(req: str) -> str:
    r = json.loads(req)
    cells = r["cells"]
    out: list[dict] = []
    _flat(cells, r["top"], (1, 0, 0, 1, 0, 0), "", out, 0)
    return json.dumps({"shapes": out})


def _flat(cells, name, t, prefix, out, depth):
    if depth > 64:
        raise ValueError(f"TooDeep: {prefix}")
    if name not in cells:
        raise ValueError(f"UnknownCell: {name}")
    cell = cells[name]
    for s in cell.get("shapes", []):
        o = dict(s)
        o["name"] = prefix + s["name"]
        if s["kind"] == "rect":
            l, b, rr, tt = s["box"]
            pts = [_ap(t, l, b), _ap(t, rr, tt)]
            o["box"] = [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
        else:
            o["points"] = [list(_ap(t, x, y)) for x, y in s["points"]]
        out.append(o)
    for inst in cell.get("insts", []):
        a, b, c, d = ORIENT[inst["orient"]]
        ta, tb, tc, td, tx, ty = t
        child = (ta * a + tb * c, ta * b + tb * d, tc * a + td * c, tc * b + td * d,
                 ta * inst["dx"] + tb * inst["dy"] + tx, tc * inst["dx"] + td * inst["dy"] + ty)
        _flat(cells, inst["cell"], child, prefix + inst["name"] + "/", out, depth + 1)


def _ap(t, x, y):
    a, b, c, d, tx, ty = t
    return (a * x + b * y + tx, c * x + d * y + ty)


# --------------------------------------------------------------------- gds
# GDSII stream: the top structure `cell` holds flat `shapes`, then `texts`
# ({text, layer, datatype, x, y}) and `srefs`; `structures` (gds_read's
# format: boundaries, paths, texts, srefs, arefs) are written before it,
# element for element. Dates fixed so the output is deterministic.

def gds(req: str) -> bytes:
    r = json.loads(req)
    out = bytearray()
    date = struct.pack(">12h", 2026, 1, 1, 0, 0, 0, 2026, 1, 1, 0, 0, 0)
    out += _rec(0x0002, struct.pack(">h", 600))
    out += _rec(0x0102, date)
    out += _rec(0x0206, _str(r["lib"]))
    out += _rec(0x0305, _real8(r["user_per_dbu"]) + _real8(r["meters_per_dbu"]))
    for st in r.get("structures", []):
        out += _rec(0x0502, date) + _rec(0x0606, _str(st["name"]))
        for b in st["boundaries"]:
            out += _rec(0x0800, b"") + _layer(b, 0x0E02) + _xy(b["points"]) + _rec(0x1100, b"")
        for p in st["paths"]:
            out += _rec(0x0900, b"") + _layer(p, 0x0E02) + _rec(0x2102, struct.pack(">h", p["pathtype"]))
            out += _rec(0x0F03, struct.pack(">i", p["width"]))
            if p["pathtype"] == 4:
                out += _rec(0x3003, struct.pack(">i", p["ext"][0])) + _rec(0x3103, struct.pack(">i", p["ext"][1]))
            out += _xy(p["points"]) + _rec(0x1100, b"")
        out += _texts(st["texts"]) + _refs(st["srefs"], False) + _refs(st["arefs"], True)
        out += _rec(0x0700, b"")
    out += _rec(0x0502, date)
    out += _rec(0x0606, _str(r["cell"]))
    for s in r["shapes"]:
        layer, dtype = s["gds"]
        if s["kind"] == "path":
            out += _rec(0x0900, b"")
            out += _rec(0x0D02, struct.pack(">h", layer)) + _rec(0x0E02, struct.pack(">h", dtype))
            out += _rec(0x2102, struct.pack(">h", 2))
            out += _rec(0x0F03, struct.pack(">i", s["width"]))
            pts = s["points"]
        else:
            out += _rec(0x0800, b"")
            out += _rec(0x0D02, struct.pack(">h", layer)) + _rec(0x0E02, struct.pack(">h", dtype))
            if s["kind"] == "rect":
                l, b, rr, t = s["box"]
                pts = [[l, b], [rr, b], [rr, t], [l, t], [l, b]]
            else:
                pts = list(s["points"])
                if pts[0] != pts[-1]:
                    pts.append(pts[0])
        out += _xy(pts)
        out += _rec(0x1100, b"")
    out += _texts(r.get("texts", [])) + _refs(r.get("srefs", []), False)
    out += _rec(0x0700, b"")
    out += _rec(0x0400, b"")
    return bytes(out)


def _layer(e: dict, dtype_tag: int) -> bytes:
    return _rec(0x0D02, struct.pack(">h", e["layer"])) + _rec(dtype_tag, struct.pack(">h", e["datatype"]))


def _xy(pts) -> bytes:
    return _rec(0x1003, b"".join(struct.pack(">ii", x, y) for x, y in pts))


def _texts(texts) -> bytes:
    """TEXT, LAYER, TEXTTYPE, XY, STRING, ENDEL each."""
    return b"".join(_rec(0x0C00, b"") + _layer(t, 0x1602) + _xy([[t["x"], t["y"]]]) + _rec(0x1906, _str(t["text"]))
                    + _rec(0x1100, b"") for t in texts)


def _refs(refs, aref: bool) -> bytes:
    """SREF|AREF, SNAME, [STRANS, [MAG], [ANGLE]], [COLROW], XY, ENDEL each."""
    out = b""
    for f in refs:
        out += _rec(0x0B00 if aref else 0x0A00, b"") + _rec(0x1206, _str(f["cell"]))
        if f["mirror"] or f["mag"] != 1 or f["angle"] != 0:
            out += _rec(0x1A01, struct.pack(">H", 0x8000 if f["mirror"] else 0))
            if f["mag"] != 1:
                out += _rec(0x1B05, _real8(f["mag"]))
            if f["angle"] != 0:
                out += _rec(0x1C05, _real8(f["angle"]))
        if aref:
            out += _rec(0x1302, struct.pack(">hh", f["cols"], f["rows"])) + _xy(f["points"])
        else:
            out += _xy([[f["x"], f["y"]]])
        out += _rec(0x1100, b"")
    return out


def _rec(tag: int, data: bytes) -> bytes:
    return struct.pack(">HH", len(data) + 4, tag) + data


def _str(s: str) -> bytes:
    b = s.encode("ascii")
    return b + b"\0" if len(b) % 2 else b


def _real8(v: float) -> bytes:
    """GDSII 8-byte real: sign, excess-64 base-16 exponent, 56-bit mantissa."""
    if v == 0:
        return bytes(8)
    sign = 0x80 if v < 0 else 0
    v = abs(v)
    e = 0
    while v >= 1:
        v /= 16
        e += 1
    while v < 1 / 16:
        v *= 16
        e -= 1
    m = int(round(v * (1 << 56)))
    if m == 1 << 56:
        m >>= 4
        e += 1
    return bytes([sign | (e + 64)]) + m.to_bytes(7, "big")


# ---------------------------------------------------------------- gds_read
# GDSII stream -> JSON {lib, user_per_dbu, meters_per_dbu, structures: [{name,
# boundaries, paths, texts, srefs, arefs}]}; request {"top": name | null}: the
# structures reachable from `top` (all when null), in file order. Records that
# carry no geometry (properties, presentation, library tables) are skipped. A
# record type outside the stream format is `Unsupported` at once; NODE, BOX,
# round-ended paths (type 1) and absolute STRANS are `Unsupported` only in a
# structure that is returned. A malformed stream is `BadGds`.

_ELEMENTS = {0x08: "boundary", 0x09: "path", 0x0A: "sref", 0x0B: "aref", 0x0C: "text", 0x15: "node", 0x2D: "box"}
_SKIPPED = {0x00, 0x01, 0x17, 0x1F, 0x20, 0x22, 0x23, 0x26, 0x2A, 0x2B, 0x2C, 0x2E, 0x2F,
            0x32, 0x33, 0x34, 0x36, 0x37, 0x38, 0x39, 0x3A, 0x3B}
# field record -> (key, payload bytes, struct format); None bytes: XY (8 per point), strings.
_FIELDS = {0x0D: ("layer", 2, ">h"), 0x0E: ("datatype", 2, ">h"), 0x16: ("datatype", 2, ">h"),
           0x21: ("pathtype", 2, ">h"), 0x1A: ("strans", 2, ">H"), 0x0F: ("width", 4, ">i"),
           0x30: ("bgnextn", 4, ">i"), 0x31: ("endextn", 4, ">i"), 0x13: ("colrow", 4, ">hh"),
           0x1B: ("mag", 8, None), 0x1C: ("angle", 8, None), 0x10: ("xy", None, None),
           0x12: ("sname", None, None), 0x19: ("string", None, None)}
_NEEDS = {"boundary": ("layer", "datatype", "xy"), "path": ("layer", "datatype", "xy"),
          "text": ("layer", "datatype", "xy", "string"), "sref": ("sname", "xy"),
          "aref": ("sname", "colrow", "xy"), "node": (), "box": ()}
_POINTS = {"text": 1, "sref": 1, "aref": 3}


def gds_read(data: bytes, req: str) -> str:
    top = json.loads(req).get("top")
    lib, units, order, structs = "", (0.0, 0.0), [], {}
    cur, el, at = None, None, 0
    while True:
        if at + 4 > len(data):
            raise ValueError(f"BadGds: no ENDLIB (stream ends at byte {at})" if at == len(data)
                             else f"BadGds: truncated record at byte {at}")
        n, rt = struct.unpack_from(">HB", data, at)
        if n < 4 or n % 2:
            raise ValueError(f"BadGds: record length {n} at byte {at}")
        if at + n > len(data):
            raise ValueError(f"BadGds: truncated record at byte {at}")
        body = data[at + 4:at + n]
        if rt == 0x04:
            if cur is not None:
                raise ValueError(f"BadGds: ENDLIB inside a structure at byte {at}")
            break
        if rt in _SKIPPED:
            pass
        elif rt == 0x02:
            lib = _gds_str(body, at)
        elif rt == 0x03:
            if len(body) != 16:
                raise ValueError(f"BadGds: record 0x03 of {len(body)} bytes at byte {at}")
            units = (_real8_value(body[:8]), _real8_value(body[8:]))
        elif rt == 0x05:
            if cur is not None:
                raise ValueError(f"BadGds: BGNSTR inside a structure at byte {at}")
            cur = {"name": "", "boundaries": [], "paths": [], "texts": [], "srefs": [], "arefs": [], "_bad": None}
        elif rt == 0x06:
            if cur is None or el is not None:
                raise ValueError(f"BadGds: STRNAME outside a structure header at byte {at}")
            cur["name"] = _gds_str(body, at)
        elif rt == 0x07:
            if cur is None or el is not None:
                raise ValueError(f"BadGds: ENDSTR outside a structure at byte {at}")
            if cur["name"] in structs:
                raise ValueError(f"BadGds: structure {cur['name']} defined twice")
            structs[cur["name"]] = cur
            order.append(cur["name"])
            cur = None
        elif rt in _ELEMENTS:
            if cur is None:
                raise ValueError(f"BadGds: element outside a structure at byte {at}")
            if el is not None:
                raise ValueError(f"BadGds: element inside another at byte {at}")
            el = {"kind": _ELEMENTS[rt], "at": at}
        elif rt in _FIELDS:
            if el is None:
                raise ValueError(f"BadGds: record 0x{rt:02x} outside an element at byte {at}")
            key, size, fmt = _FIELDS[rt]
            if (size is not None and len(body) != size) or (rt == 0x10 and (not body or len(body) % 8)):
                raise ValueError(f"BadGds: record 0x{rt:02x} of {len(body)} bytes at byte {at}")
            if rt == 0x10:
                el[key] = [list(p) for p in struct.iter_unpack(">ii", body)]
            elif fmt is None and size == 8:
                el[key] = _real8_value(body)
            elif fmt is None:
                el[key] = _gds_str(body, at)
            else:
                v = struct.unpack(fmt, body)
                el[key] = list(v) if len(v) > 1 else v[0]
        elif rt == 0x11:
            if el is None:
                raise ValueError(f"BadGds: ENDEL outside an element at byte {at}")
            _gds_element(cur, el)
            el = None
        else:
            raise ValueError(f"Unsupported: record type 0x{rt:02x} at byte {at}")
        at += n
    return _gds_out(lib, units, order, structs, top)


def _gds_str(body: bytes, at: int) -> str:
    s = body.rstrip(b"\0")
    if any(c >= 0x80 for c in s):
        raise ValueError(f"BadGds: non-ASCII string at byte {at}")
    return s.decode("ascii")


def _real8_value(b: bytes) -> float:
    m = int.from_bytes(b[1:8], "big")
    v = math.ldexp(float(m), 4 * ((b[0] & 0x7F) - 64) - 56)
    return -v if b[0] & 0x80 else v


def _gds_element(cur: dict, el: dict) -> None:
    kind = el["kind"]
    for key in _NEEDS[kind]:
        if key not in el:
            name = {"layer": "LAYER", "datatype": "TEXTTYPE" if kind == "text" else "DATATYPE", "xy": "XY",
                    "sname": "SNAME", "colrow": "COLROW", "string": "STRING"}[key]
            raise ValueError(f"BadGds: {kind} at byte {el['at']} lacks {name}")
    if kind in _POINTS and len(el["xy"]) != _POINTS[kind]:
        raise ValueError(f"BadGds: {kind} at byte {el['at']} has {len(el['xy'])} points")
    bad = None
    if kind in ("node", "box"):
        bad = kind.upper()
    elif kind == "path" and el.get("pathtype", 0) not in (0, 2, 4):
        bad = f"path type {el['pathtype']}"
    elif kind in ("sref", "aref") and el.get("strans", 0) & 0x0006:
        bad = "absolute magnification or angle"
    if bad is not None:
        cur["_bad"] = cur["_bad"] or bad
        return
    if kind == "boundary":
        cur["boundaries"].append({"layer": el["layer"], "datatype": el["datatype"], "points": el["xy"]})
    elif kind == "path":
        cur["paths"].append({"layer": el["layer"], "datatype": el["datatype"], "pathtype": el.get("pathtype", 0),
                             "width": el.get("width", 0), "ext": [el.get("bgnextn", 0), el.get("endextn", 0)],
                             "points": el["xy"]})
    elif kind == "text":
        (x, y), = el["xy"]
        cur["texts"].append({"text": el["string"], "layer": el["layer"], "datatype": el["datatype"], "x": x, "y": y})
    else:
        ref = {"cell": el["sname"], "mirror": bool(el.get("strans", 0) & 0x8000), "angle": el.get("angle", 0.0),
               "mag": el.get("mag", 1.0)}
        if kind == "sref":
            ref["x"], ref["y"] = el["xy"][0]
            cur["srefs"].append(ref)
        else:
            ref["cols"], ref["rows"] = el["colrow"]
            ref["points"] = el["xy"]
            cur["arefs"].append(ref)


def _gds_out(lib, units, order, structs, top) -> str:
    if top is None:
        keep = set(order)
    else:
        if top not in structs:
            raise ValueError(f"UnknownCell: {top}")
        keep, todo = set(), [top]
        while todo:  # each structure is pushed once: bounded by the structure count
            name = todo.pop()
            if name in keep or name not in structs:
                continue
            keep.add(name)
            todo += [r["cell"] for r in structs[name]["srefs"] + structs[name]["arefs"]]
    out = []
    for name in order:
        if name not in keep:
            continue
        s = structs[name]
        if s["_bad"] is not None:
            raise ValueError(f"Unsupported: {s['_bad']} in {name}")
        for r in s["srefs"] + s["arefs"]:
            if r["cell"] not in structs:
                raise ValueError(f"UnknownCell: {r['cell']} (referenced from {name})")
        out.append({k: v for k, v in s.items() if k != "_bad"})
    return json.dumps({"lib": lib, "user_per_dbu": units[0], "meters_per_dbu": units[1], "structures": out})


# ---------------------------------------------- region, connect, check
# Specified in `rla._ref_geometry` (ADR-4, ADR-5; plan 12 section 4).
from rla._ref_geometry import check, connect, region  # noqa: E402,F401
