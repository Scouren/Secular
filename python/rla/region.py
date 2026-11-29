"""Manhattan regions (ADR-5): boolean ops and square-corner offsets over shapes.

    ring = region.subtract(region.offset([block], 2 * um), region.offset([block], 1 * um))
    region.draw(cell, "guard", ring, layer="tap", net="VSS")
    region.area([a, b])                      # union area, DBU^2: overlap counts once

Pure functions over Shapes, Rects, Polygons or Paths (or flat rows); they
return Shapes. rla's `Polygon` has one ring (upstream), so a result piece
with holes comes back as its rectangles, which is also what GDS needs; a
piece without holes is one Polygon (a Rect when it is a rectangle).
`native(...)` gives the core's own answer: polygons with holes (outer rings
counter-clockwise, holes clockwise), exact area, and rectangles.

ponytail: rectilinear only; a 45-degree edge raises Unsupported (upgrade
path: trapezoid slabs in src/region.zig; RF spirals use paths, not regions).
"""
from __future__ import annotations

import json

from . import Path, Polygon, Rect, Shape, _call, _impl, _len

__all__ = ["union", "intersect", "subtract", "xor", "offset", "area", "draw", "native"]


def union(a, b=(), *, layer=None, net=None) -> list[Shape]:
    return _op("union", a, b, layer, net)


def intersect(a, b, *, layer=None, net=None) -> list[Shape]:
    return _op("intersection", a, b, layer, net)


def subtract(a, b, *, layer=None, net=None) -> list[Shape]:
    return _op("difference", a, b, layer, net)


def xor(a, b, *, layer=None, net=None) -> list[Shape]:
    return _op("xor", a, b, layer, net)


def offset(a, d, *, layer=None, net=None) -> list[Shape]:
    """Grow (`d > 0`) or shrink (`d < 0`) the union of `a`, square corners (Magic grow/shrink)."""
    return _shapes(native("offset", a, d=_len(d).int()), _layer(a, layer), net)


def area(a) -> int:
    """The exact area of the union of `a`, DBU^2."""
    return native("union", a)["area"]


def draw(cell, name: str, shapes, *, layer=None, net=None) -> list[Shape]:
    """Draw `shapes` into `cell` as `name.0`, `name.1`, ... (on `layer`/`net` when given)."""
    out = []
    for i, s in enumerate(shapes):
        out.append(cell.draw(Shape(layer or s.layer, s.geom, net=net if net is not None else s.net, name=f"{name}.{i}")))
    return out


def native(op: str, a, b=(), *, d: int = 0) -> dict:
    """The core's `region` call: `{polygons, area, rects}` (plain data, DBU)."""
    req = {"op": op, "a": _rows(a), "b": _rows(b), "d": d, "fracture": True}
    return json.loads(_call(_impl.region, json.dumps(req)))


# ---- private ----

def _rows(shapes) -> list[dict]:
    out = []
    for s in shapes:
        if isinstance(s, dict):
            out.append(s)
        elif isinstance(s, Shape):
            out.append(s.row())
        elif isinstance(s, (Rect, Polygon, Path)):
            out.append(Shape("", s).row())
        else:
            raise TypeError(f"expected a Shape, Rect, Polygon, Path or row, got {type(s).__name__}")
    return out


def _layer(a, layer):
    if layer is not None:
        return layer
    return next((s.layer for s in a if isinstance(s, Shape)), next((s["layer"] for s in a if isinstance(s, dict)), ""))


def _op(op, a, b, layer, net):
    return _shapes(native(op, a, b), _layer(a, layer), net)


def _shapes(out: dict, layer: str, net) -> list[Shape]:
    shapes = []
    for poly in out["polygons"]:
        outer = poly[0]
        if len(poly) == 1:
            xs, ys = [p[0] for p in outer], [p[1] for p in outer]
            g = Rect(min(xs), min(ys), max(xs), max(ys)) if len(outer) == 4 else Polygon(outer)
            shapes.append(Shape(layer, g, net=net))
            continue
        for l, b, r, t in out["rects"]:
            px, py = 2 * l + 1, 2 * b + 1  # doubled, half a DBU inside: odd, so never on an edge's level
            if _inside(outer, px, py) and not any(_inside(h, px, py) for h in poly[1:]):
                shapes.append(Shape(layer, Rect(l, b, r, t), net=net))
    return shapes


def _inside(ring, px, py) -> bool:
    n = 0
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
        if x0 == x1 and 2 * x0 > px and 2 * min(y0, y1) < py < 2 * max(y0, y1):
            n += 1
    return n % 2 == 1
