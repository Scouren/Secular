"""Connectivity and basic ERC (ADR-4, ADR-6): nets, shorts, opens, floating gates.

    out = connect.extract(cell)              # SKY130 layer connections by default
    out["shorts"], out["opens"], out["floating"]
    out["components"][k]                     # {"shapes": [names], "nets": [labels]}

Every shape conducts, ports included: a cell's bundle (its ports) joins the
rows as `port.<name>` shapes labelled with the port name, so a conductor
that exists only as a port still connects (upstream counted only elements).
Contact is exact: overlap or edge/corner touch (`touch=False`: overlap with
area only), per the layer connections `[a, b, via | None]`.

`shorts`, `floating`: indices into `components`; `opens`: net names that
label two or more components; `nets`: label -> component indices.

Devices are read as Magic's extraction reads them (`devices`): a MOS channel
(poly over diff) splits its diffusion into separate source and drain pieces,
poly under polyres is the resistor body between its heads, not a conductor,
and a via3 inside capm is `mimcc`, the MIM top plate's contact (capm to
met4), not a met3-met4 via. A split row's pieces are named `<name>#<k>`.

ponytail: SKY130 connections are the explicit drawing-layer list below
(temporary). `rules/sky130A.json` "connects" holds Magic's connect section
over Magic types (stacked contacts implicit in `*m1`, `allfets`, ...); turning
it into drawing-layer rows needs its cif input rules, so it is not read here.
"""
from __future__ import annotations

import json

from . import Cell, Shape, _call, _impl, flatten, region

__all__ = ["SKY130", "SPLITS", "devices", "extract", "rows_of"]

# Drawing layers of rla.sky130 that conduct where they touch. Temporary: until the
# rule table maps Magic's connect section onto drawing layers.
SKY130: list[list] = [
    ["poly", "li1", "licon1"], ["diff", "li1", "licon1"], ["tap", "li1", "licon1"],
    ["li1", "met1", "mcon"], ["met1", "met2", "via"], ["met2", "met3", "via2"],
    ["met3", "met4", "via3"], ["met4", "met5", "via4"], ["tap", "nwell", None],
    ["capm", "met4", "mimcc"],
]

#: (conductor, device layer): where the device layer covers the conductor, that part is the
#: device, not a conductor: a MOS channel splits diffusion, a polyres body splits its poly.
SPLITS = [("diff", "poly"), ("poly", "polyres")]


def extract(cell_or_rows, connects=None, *, touch: bool = True, gates=("poly",)) -> dict:
    """Connected components of the layout and their nets (see the module doc)."""
    req = {"shapes": devices(rows_of(cell_or_rows)), "connects": SKY130 if connects is None else connects,
           "touch": touch, "gates": list(gates)}
    return json.loads(_call(_impl.connect, json.dumps(req)))


def devices(rows: list[dict]) -> list[dict]:
    """`rows` with SKY130's devices as the extractor reads them (module doc): each conductor
    row a `SPLITS` device layer covers is replaced by its pieces outside it, and a via3
    inside a capm rectangle is on layer `mimcc`."""
    for conductor, device in SPLITS:
        cutters = [r for r in rows if r["layer"] == device]
        out = []
        for r in rows:
            over = [c for c in cutters if _overlap(_bbox(r), _bbox(c))] if r["layer"] == conductor else []
            if not over:
                out.append(r)
                continue
            for k, piece in enumerate(region.subtract([r], over)):
                out.append({**piece.row(), "name": f"{r['name']}#{k}", "net": r.get("net")})
        rows = out
    caps = [_bbox(r) for r in rows if r["layer"] == "capm"]
    return [{**r, "layer": "mimcc"} if r["layer"] == "via3" and any(_within(_bbox(r), c) for c in caps) else r
            for r in rows]


def rows_of(cell_or_rows) -> list[dict]:
    """Flat rows of a cell plus its ports (`port.<name>`, labelled), or rows as given."""
    if not isinstance(cell_or_rows, Cell):
        return list(cell_or_rows)
    rows = flatten(cell_or_rows)
    for name, v in cell_or_rows.bundle.items():
        for i, s in enumerate([v] if isinstance(v, Shape) else v if isinstance(v, (list, tuple)) else []):
            if isinstance(s, Shape):
                r = s.row()
                r.update(name=f"port.{name}" if isinstance(v, Shape) else f"port.{name}_{i}", net=s.net or name)
                rows.append(r)
    return rows


# ---- private ----

def _bbox(r: dict) -> list:
    if "box" in r:
        return r["box"]
    h = -(-r.get("width", 0) // 2)   # a path's half width, rounded up: a bound, not the outline
    xs, ys = [p[0] for p in r["points"]], [p[1] for p in r["points"]]
    return [min(xs) - h, min(ys) - h, max(xs) + h, max(ys) + h]


def _overlap(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _within(a, b) -> bool:
    return b[0] <= a[0] and a[2] <= b[2] and b[1] <= a[1] and a[3] <= b[3]
