"""GDSII beyond flat rows: read a stream's structures, import one as a Cell, and
write a top cell with labels and verbatim sub-structures.

    lib = gds.read(path_or_bytes, top="sky130_fd_pr__cap_vpp_04p4x04p6_m1m2m3_shieldl1")
    cell = gds.cell(lib, top, SKY130)         # flattened; cell.texts, cell.skipped
    data = gds.write(rows, SKY130, "top", texts=[...], structures=lib["structures"], srefs=[...])

`read` is the core's `gds_read` (structures reachable from `top`, file order).
`cell` flattens one structure into rla shapes on the tech's layers; layers the
tech does not name are left out and listed in `cell.skipped` (layer -> count).
`cell.texts` holds the structure's text records, flattened, as plain dicts.
With `keep=True`, `cell.gds` holds the read structures, so a writer (rla.verify)
places the cell as an sref of the PDK's own structure instead of its shapes.
"""
from __future__ import annotations

import json
import os

from . import Cell, Path, Polygon, Rect, Shape, Transform, UnitError, Unsupported, _call, _impl

__all__ = ["read", "cell", "write", "orient_of"]

_ORIENTS = {(False, 0): "R0", (False, 90): "R90", (False, 180): "R180", (False, 270): "R270",
            (True, 0): "MX", (True, 90): "MXR90", (True, 180): "MY", (True, 270): "MYR90"}
_REFLECT = {o: k for k, o in _ORIENTS.items()}


def read(src, top: str | None = None) -> dict:
    """The structures of a stream (bytes or a path), as `_core.gds_read` returns them."""
    if not isinstance(src, (bytes, bytearray)):
        with open(os.fspath(src), "rb") as f:
            src = f.read()
    return json.loads(_call(_impl.gds_read, bytes(src), json.dumps({"top": top})))


def orient_of(ref: dict) -> str:
    """The D4 orientation of an sref/aref (GDS: reflect about x, then rotate)."""
    key = (ref["mirror"], ref["angle"] % 360)
    if ref["mag"] != 1 or key not in _ORIENTS:
        raise Unsupported(f"Unsupported: reference to {ref['cell']} with angle {ref['angle']}, "
                          f"mag {ref['mag']}: only quarter turns at mag 1")
    return _ORIENTS[key]


def ref_of(cell_name: str, t: Transform) -> dict:
    """An sref placing `cell_name` with `t`."""
    mirror, angle = _REFLECT[t.orient]
    return {"cell": cell_name, "x": t.dx, "y": t.dy, "mirror": mirror, "angle": float(angle), "mag": 1.0}


def cell(lib: dict, name: str, tech, *, keep: bool = False) -> Cell:
    """Structure `name` of `lib`, flattened into a Cell named `name`. `keep`: writers pass the
    cell through as its read structures (`cell.gds`; its shapes are tagged `gds_cell`)."""
    structs = {s["name"]: s for s in lib["structures"]}
    by_gds = {tuple(v): k for k, v in tech.layers.items()}
    out = Cell(name, tech)
    out.texts, out.skipped, out.gds = [], {}, lib["structures"] if keep else None
    tags = {"gds_cell": name} if keep else {}

    def walk(s: dict, t: Transform, depth: int):
        if depth > 64:
            raise Unsupported(f"Unsupported: {name} is nested deeper than 64")
        for b in s["boundaries"]:
            pts = [t.apply(x, y) for x, y in b["points"]]
            put(b, _rect(pts) or Polygon(pts[:-1] if pts[0] == pts[-1] else pts))
        for p in s["paths"]:
            if p["pathtype"] != 2:
                raise Unsupported(f"Unsupported: path type {p['pathtype']} in {s['name']} (rla paths are type 2)")
            put(p, Path([t.apply(x, y) for x, y in p["points"]], p["width"]))
        for x in s["texts"]:
            px, py = t.apply(x["x"], x["y"])
            out.texts.append({**x, "x": px, "y": py})
        for r in s["srefs"]:
            walk(structs[r["cell"]], Transform(orient_of(r), r["x"], r["y"]).then(t), depth + 1)
        for r in s["arefs"]:
            (x0, y0), (cx, cy), (rx, ry) = r["points"]
            steps = [cx - x0, cy - y0, rx - x0, ry - y0]
            if r["cols"] < 1 or r["rows"] < 1 or any(v % n for v, n in zip(steps, [r["cols"]] * 2 + [r["rows"]] * 2)):
                raise Unsupported(f"Unsupported: aref of {r['cell']} in {s['name']} is not a whole-DBU grid")
            (ux, uy), (vx, vy) = (steps[0] // r["cols"], steps[1] // r["cols"]), (steps[2] // r["rows"], steps[3] // r["rows"])
            for i in range(r["cols"]):
                for j in range(r["rows"]):
                    at = Transform(orient_of(r), x0 + i * ux + j * vx, y0 + i * uy + j * vy)
                    walk(structs[r["cell"]], at.then(t), depth + 1)

    def put(e: dict, geom):
        layer = by_gds.get((e["layer"], e["datatype"]))
        if layer is None:
            key = f"{e['layer']}/{e['datatype']}"
            out.skipped[key] = out.skipped.get(key, 0) + 1
            return
        out.draw(Shape(layer, geom, **tags))

    walk(structs[name], Transform(), 0)
    return out


def _rect(pts) -> Rect | None:
    """The rectangle a closed 5-point axis-parallel boundary is, else None."""
    if len(pts) != 5 or pts[0] != pts[-1]:
        return None
    xs, ys = {p[0] for p in pts}, {p[1] for p in pts}
    if len(xs) != 2 or len(ys) != 2 or any(a[0] != b[0] and a[1] != b[1] for a, b in zip(pts, pts[1:])):
        return None
    return Rect(min(xs), min(ys), max(xs), max(ys))


def write(rows: list[dict], tech, top: str, *, texts=(), structures=(), srefs=()) -> bytes:
    """GDSII bytes: flat `rows` (layers through `tech.layers`), `texts` and `srefs` in `top`;
    `structures` (gds_read's format) written before it, verbatim."""
    shapes = []
    for r in rows:
        if r["layer"] not in tech.layers:
            raise UnitError(f"layer {r['layer']} is not in {tech.name}")
        s = {"gds": list(tech.layers[r["layer"]]), "kind": r["kind"]}
        s.update({k: r[k] for k in ("box", "points", "width") if k in r})
        shapes.append(s)
    req = {"lib": tech.name, "cell": top, "user_per_dbu": 1e-3, "meters_per_dbu": 1e-9, "shapes": shapes}
    for k, v in (("texts", texts), ("structures", structures), ("srefs", srefs)):
        if v:
            req[k] = list(v)
    return _call(_impl.gds, json.dumps(req))
