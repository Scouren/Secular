"""Shared by every `examples/<category>/real.py`: real SKY130 unit arrays, their
straps and wires, guard rings, reference netlists, the sign-off tools, and the
technique predicates measured on the devices.

    units = unit_array(cell, NmosTile(1*um, 1, RIGHT), ["ABBA"], gap=UNIT_GAP, centroid=True)
    m1 = strap_mos(cell, units, {"A": ("ga", "da"), "B": ("gb", "db")})
    cell.solve()
    ...
    centres(cell, GATE)        # label -> exact gate centres, from the drawn shapes

A unit is an instance named `unit.<label>.<row>.<col>`; the predicates find
the units by that name and measure what was drawn in them (the poly∩diff
channel of a MOS unit, the capm plate of a MIM unit), never a proxy.
Connectivity is `rla.connect`, which reads a MOS channel, a polyres body and
a via3 on capm as Magic does.
"""
from __future__ import annotations

import functools
import re
import tempfile
from fractions import Fraction as F

from rla import Point, Polygon, Rect, Shape, Span, Transform, affine, connect, flatten, nm, region, vec
from rla import verify as V
from rla.kit import (LI_ENCL, LICON, LICON_ENCL, MCON, NW_ENCL, NWELL_DEPTH, ORDER, P_IN_NWELL, PDIFF_NWELL,  # noqa: F401
                     SDM, SPEC, TAP_W, UNIT, UNIT_GAP, V1, V2, V3, WIDTH, G, _jumper, cuts, label, m1_tracks, site,
                     reference, stack, strap, strap_mos, tap_ring, unit_array, vss_tap, wire)  # re-exported to the examples
from rla.route import E, S, ViaSpec
from rla.sky130 import LI_END, M1_LINE, M1_SPACE, SKY130, PtapTile, ViaStack, cut

NFET, PFET = "sky130_fd_pr__nfet_01v8", "sky130_fd_pr__pfet_01v8"
MIM, RES = "sky130_fd_pr__cap_mim_m3_1", "sky130_fd_pr__res_xhigh_po"
GATE = ("poly", "diff")           # a MOS unit's device area: its channel
CLEAN = {"drc": "clean", "lvs": "match"}


# ------------------------------------------------------------------ MIM

def lane_gap(rows) -> tuple:
    """`unit_array` gap for `route_plates`: per column one met2 lane per row at a 0.7 µm pitch
    past 0.4 µm clearance (0.8 µm + 0.7 µm per extra row), never under the 1.2 µm bottom-plate
    spacing (capm.2b, which drc(fast) does not check); 1.2 µm row gap."""
    return (max(1200, 800 + 700 * (len(rows) - 1)) * nm, 1200 * nm)


def route_plates(cell, units: dict[str, list], *, top: str = "top", lane=300 * nm, lane_pitch=700 * nm,
                 bus=400 * nm, bus_pitch=800 * nm, clear=400 * nm) -> tuple:
    """A common top plate and one bottom-plate net per label for a MIM unit array.

    Top plate: a met4 strap through each row's plate centres and one down the
    first column. Bottom plates: a via2 stack into each unit's met3 tab, then
    a met2 lane E into the column gap and S past the array (row r's lane
    nearest the tab is the lowest row's, so no jog crosses a lane), and a met1
    bus per label below the array with a via1 stack where a lane meets its own
    bus. Returns (top met4 Route, {label: met1 bus Route})."""
    every = sorted((u for us in units.values() for u in us), key=site)
    rows = sorted({site(u)[0] for u in every})
    by_row = {r: [u for u in every if site(u)[0] == r] for r in rows}
    for r, us in by_row.items():
        if len(us) > 1:
            cell.route(f"{top}.row{r}", at=us[0].ports.p.center, legs=[E(us[-1].ports.p.cx)],
                       layer="met4", width=1000 * nm, net=top)
    first = [us[0] for us in by_row.values()]
    spine = cell.route(f"{top}.m4", at=first[0].ports.p.center, legs=[S(first[-1].ports.p.cy)],
                       layer="met4", width=1000 * nm, net=top)
    floor = by_row[rows[-1]][0].ports.n.bottom
    labels = sorted(units)
    bus_y = {l: floor - clear - lane - bus_pitch * k for k, l in enumerate(labels)}
    lanes: dict[str, list] = {l: [] for l in labels}
    for u in sorted(every, key=lambda u: (site(u)[1], -site(u)[0])):  # lanes left to right
        r, n = rows.index(site(u)[0]), u.ports.n
        x = n.right + clear + lane_pitch * (len(rows) - 1 - r)
        stack(cell, f"v2.{u.name}", n.center, "met2", "met3")
        cell.route(f"lane.{u.name}", at=n.center, legs=[E(x), S(bus_y[label(u)])], layer="met2", width=lane,
                   net=f"b{label(u)}")
        stack(cell, f"v1.{u.name}", Point(x, bus_y[label(u)]))
        lanes[label(u)].append(x)
    buses = {}
    for l, xs in lanes.items():
        buses[l] = cell.route(f"b{l}.m1", at=Point(xs[0], bus_y[l]), legs=[E(xs[-1]) if len(xs) > 1 else E(bus)],
                              layer="met1", width=bus, net=f"b{l}")
    return spine, buses


# ------------------------------------------------------------ reference

def mos(w: float = 1.0, nf: int = 1) -> dict:
    """Reference parameters of a SKY130 1.8 V MOS: w (µm, all fingers), l = 0.15 µm, nf."""
    return dict(w=w, l=0.15, nf=nf)


def pair_reference(pdk, rows, *, bulk="b", dev=NFET, w=1.0, extra=()):
    """A common-source pair on ("da", "db", "ga", "gb", "s", bulk, *extra): one device per unit
    of `rows`, A on (da, ga), B on (db, gb), a dummy D with every terminal on s."""
    n = "".join(rows).count
    return reference(pdk, ("da", "db", "ga", "gb", "s", bulk, *extra), [
        (dev, ("da", "ga", "s", bulk), mos(w), n("A")),
        (dev, ("db", "gb", "s", bulk), mos(w), n("B")),
        (dev, ("s", "s", "s", bulk), mos(w), n("D"))])


def pins_only(*ports: str) -> str:
    """A reference with ports and no devices: Netgen compares the pin lists."""
    return f".subckt top {' '.join(ports)}\n.ends top\n"


# ---------------------------------------------------------------- tools

@functools.cache
def sky130a():
    """SpiceRack's sky130A (devices, models, reference netlists), or None: geometric predicates only."""
    try:
        import sprack
        return sprack.PDK("sky130A")
    except Exception:  # noqa: BLE001 - any missing piece of the PDK
        return None


@functools.cache
def sky130a_layout():
    """LayoutRack's sky130A (decks and rc files, what `rla.verify` takes; its Netgen deck
    present), or None."""
    try:
        import layoutrack
        p = layoutrack.pdk("sky130A")
        p.deck("lvs", "netgen")
        return p
    except Exception:  # noqa: BLE001 - any missing piece of the PDK
        return None


def with_tools():
    """LayoutRack's sky130A, for `rla.verify` jobs, when SpiceRack's sky130A is there for the
    references and Magic and Netgen are on PATH; else None."""
    p = sky130a_layout()
    return p if p is not None and sky130a() is not None and V.available() else None


def scratch(tag: str) -> str:
    return tempfile.mkdtemp(prefix=f"rla-real-{tag}-")


def run(*jobs) -> dict:
    """Run `rla.verify` jobs in order; the last one's results."""
    for j in jobs:
        V.run(j)
    return V.results(jobs[-1])


def drc(cell, pdk, *, style: str = "drc(fast)", pins=None) -> tuple[dict, str]:
    """Magic DRC of `cell` in deck `style` (rla.verify.drc_job): (results, Magic's log)."""
    job = V.drc_job(cell, pdk, scratch("drc"), top="top", pins=pins, style=style)
    out = run(job)
    with open(job.outputs[-1], encoding="utf-8") as f:
        return out, f.read()


def lvs_report(cell, ref) -> str:
    """Netgen's report for `cell` against `ref` (rla.verify.lvs_job), to read why it mismatches."""
    extract, compare = V.lvs_job(cell, ref, with_tools(), scratch("lvs"), top="top")
    V.run(extract)
    V.run(compare)
    with open(compare.outputs[0], encoding="utf-8") as f:
        return f.read()


def property_errors(report: str) -> dict[str, list[tuple[float, float]]]:
    """property -> [(layout, reference)] from Netgen's property-error lines."""
    out: dict[str, list] = {}
    for m in re.finditer(r"^ (\w+) circuit1: ([\d.e+-]+)\s+circuit2: ([\d.e+-]+)", report, re.M):
        out.setdefault(m.group(1), []).append((float(m.group(2)), float(m.group(3))))
    return out


# ------------------------------------------------------------- geometry

def rects(rows, layer: str) -> list[Rect]:
    """The rectangles of `rows` (or of a cell, flattened) on `layer`."""
    rows = flatten(rows) if hasattr(rows, "insts") else rows
    return [Rect(*r["box"]) for r in rows if r["layer"] == layer and r["kind"] == "rect"]


def bound(boxes) -> Rect:
    """The bounding box of `boxes` (Rects)."""
    return Rect(min(b.l for b in boxes), min(b.b for b in boxes), max(b.r for b in boxes), max(b.t for b in boxes))


def overlap(a: Rect, b: Rect) -> Rect | None:
    """`a` ∩ `b` when it has area, else None."""
    l, b_, r, t = max(a.l, b.l), max(a.b, b.b), min(a.r, b.r), min(a.t, b.t)
    return Rect(l, b_, r, t) if l < r and b_ < t else None


def centre(r: Rect) -> tuple[F, F]:
    return F(r.l + r.r, 2), F(r.b + r.t, 2)


def device_centres(u, layers=GATE, t=None) -> list[tuple[F, F]]:
    """Exact centres of instance `u`'s device areas, the overlaps of one rectangle from each of
    `layers` (MOS: GATE, its channels; MIM: ("capm",), its plate), through transform `t`
    (default: `u`'s own, into the cell that holds it)."""
    rows = flatten(u.cell)
    pieces = rects(rows, layers[0])
    for layer in layers[1:]:
        pieces = [o for a in pieces for b in rects(rows, layer) if (o := overlap(a, b))]
    t = t or u.transformation
    return [t.apply(*centre(p)) for p in pieces]


def find(cell, path):
    """The instance at `path` (names, top down) and its transform to the top frame."""
    t, c = Transform(), cell
    for name in path:
        u = next(i for i in c.insts if i.name == name)
        t, c = u.transformation.then(t), u.cell
    return u, t


def drawn(cell, *path, layer=None) -> list[tuple[str, Rect]]:
    """The (layer, box) rows of the instance at `path`, in the top frame, as drawn."""
    u, t = find(cell, path)
    return [(q["layer"], Rect(*q["box"]).transformed(t)) for q in flatten(u.cell)
            if q["kind"] == "rect" and (layer is None or q["layer"] == layer)]


# ----------------------------------------------------------- predicates

def check(name: str, expected, actual, detail: str = "") -> dict:
    return {"name": name, "expected": expected, "actual": actual, "passed": expected == actual, "detail": detail}


def centres(cell, layers) -> dict[str, list[tuple[F, F]]]:
    """label -> exact centre of each unit's device area in the top frame (`device_centres`,
    averaged over a unit's pieces)."""
    out: dict[str, list] = {}
    for u in cell.insts:
        if not u.name.startswith(UNIT + "."):
            continue
        pts = device_centres(u, layers)
        if not pts:
            raise ValueError(f"{u.name}: no {'∩'.join(layers)} area")
        out.setdefault(label(u), []).append((sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts)))
    return out


def moments(pts, origin, order: int) -> dict[tuple[int, int], F]:
    """Normalised moments (mean of dx^i dy^j, i + j <= order) about `origin` (the atlas's)."""
    x0, y0 = origin
    return {(i, j): sum((x - x0) ** i * (y - y0) ** j for x, y in pts) / len(pts)
            for i in range(order + 1) for j in range(order + 1 - i)}


def count_check(cell, layers, expected: dict) -> dict:
    got = {k: len(v) for k, v in sorted(centres(cell, layers).items())}
    return check("unit counts", expected, got)


def moments_check(cell, layers, labels, order: int, expected: bool) -> dict:
    """Do `labels` have equal normalised moments through `order`, about the centre of all unit
    centres? Measured on the drawn device areas."""
    c = centres(cell, layers)
    return points_moments_check({l: c[l] for l in labels}, order, expected)


def points_moments_check(pts: dict[str, list], order: int, expected: bool) -> dict:
    """`moments_check` on label -> exact points."""
    every = [p for ps in pts.values() for p in ps]
    xs, ys = [x for x, _ in every], [y for _, y in every]
    origin = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    m = {l: moments(ps, origin, order) for l, ps in pts.items()}
    first = next(iter(m.values()))
    top = {l: {f"{i}{j}": str(v) for (i, j), v in mm.items() if i + j == order} for l, mm in m.items()}
    what = "first" if order == 1 else "second" if order == 2 else f"order-{order}"
    return check(f"{what} moments equal ({', '.join(pts)})", expected, all(v == first for v in m.values()),
                 f"nm^{order}: {top}")


def alternation_check(cell, layers) -> dict:
    """Along each row of drawn device centres (left to right), no two neighbours share a
    label, dummies (D) aside (the atlas's `alternation`)."""
    rows: dict = {}
    for l, pts in centres(cell, layers).items():
        for x, y in pts:
            rows.setdefault(y, []).append((x, l))
    seqs = ["".join(l for _, l in sorted(r) if l != "D") for _, r in sorted(rows.items(), reverse=True)]
    ok = all(a != b for q in seqs for a, b in zip(q, q[1:]))
    return check("labels alternate along x in every row", True, ok, f"rows top to bottom: {seqs}")


def border_check(cell, layers, dummy: str = "D") -> dict:
    """Every site on the outer ring of the drawn unit grid holds a `dummy` unit, and no
    `dummy` is inside it (the atlas's `array_border`)."""
    pts = {p: l for l, ps in centres(cell, layers).items() for p in ps}
    xs, ys = sorted({x for x, _ in pts}), sorted({y for _, y in pts})
    ring = [(x, y) for x in xs for y in ys if x in (xs[0], xs[-1]) or y in (ys[0], ys[-1])]
    edge = {pts.get(p, "(empty)") for p in ring}
    inside = sum(l == dummy for l in pts.values()) - len(ring)
    return check(f"dummy border complete, no {dummy} inside", True, edge == {dummy} and inside == 0,
                 f"{len(ring)} border sites of a {len(xs)}×{len(ys)} grid hold {sorted(edge)}; "
                 f"{inside} {dummy} inside")


def mirror_check(cell, a, b, *, x=None, y=None, what="") -> dict:
    """Is everything drawn in instance `b` (a path, top down) the mirror image of everything
    drawn in `a`, about the vertical line at `x` or the horizontal line at `y` (2x, 2y whole)?"""
    def key(rows):
        return sorted((l, r.l, r.b, r.r, r.t) for l, r in rows)
    ra, rb = drawn(cell, *a), drawn(cell, *b)
    if x is not None:
        image = [(l, Rect(int(2 * x - r.r), r.b, int(2 * x - r.l), r.t)) for l, r in ra]
    else:
        image = [(l, Rect(r.l, int(2 * y - r.t), r.r, int(2 * y - r.b))) for l, r in ra]
    return check(f"{what or b[-1]} is the mirror image of {a[-1]}", True, key(image) == key(rb),
                 f"{len(rb)} shapes, axis {'x' if x is not None else 'y'} = {x if x is not None else y} nm")


def components(cell_or_rows):
    """(rows, rla.connect result, shape name -> component index) over the flat rows plus ports."""
    rows = connect.rows_of(cell_or_rows)
    out = connect.extract(rows)
    of = {n: k for k, c in enumerate(out["components"]) for n in c["shapes"]}
    return rows, out, of


def component_of(rows, of, s) -> int | None:
    """The component holding the drawn row identical to Shape `s` (layer and geometry)."""
    want = s.row()
    keys = ("kind", "box", "points", "width")
    for r in rows:
        if r["layer"] == s.layer and all(r.get(k) == want.get(k) for k in keys):
            return of.get(r["name"])
    return None


def joined_check(cell, name: str, shapes: list, expected: bool = True) -> dict:
    """Are all `shapes` (device ports in the top frame) one component (rla.connect)?"""
    rows, _, of = components(cell)
    got = [component_of(rows, of, s) for s in shapes]
    return check(name, expected, None not in got and len(set(got)) == 1, f"components {got}")


def nets_of(cell, names) -> dict[str, list[str]]:
    """Shape name -> the nets (labels) of the component holding it, [] for none."""
    _, out, of = components(cell)
    return {n: out["components"][of[n]]["nets"] if n in of else [] for n in names}


def component_nets(cell, shapes) -> list[str]:
    """Nets of the components holding any of `shapes` (Shapes or names), '(split)' added
    unless that is exactly one component."""
    names = {s if isinstance(s, str) else s.name for s in shapes}
    _, out, of = components(cell)
    ks = {of[n] for n in names if n in of}
    nets = sorted({n for k in ks for n in out["components"][k]["nets"]})
    return nets if len(ks) == 1 else nets + ["(split)"]


def ring_checks(cell, ring, devices: list) -> list[dict]:
    """A guard ring on real geometry: its tap is one closed polygon with one hole (rla.region),
    every device's diffusion lies in that hole, and the ring is one component carrying only
    `ring`'s net (rla.connect, through the licon cuts and every wire tied to it)."""
    tap = [s for s in cell.shapes if s.name.startswith(ring + ".tap.")]
    union = region.native("union", tap)["polygons"]
    closed = len(union) == 1 and len(union[0]) == 2
    diffs = [r for r in flatten(cell) if r["layer"] == "diff" and not r["name"].startswith(ring + ".")]  # a P+ ring's own
    outside = region.area(region.subtract(diffs, [Polygon(union[0][1])])) if closed else None
    li = [s for s in cell.shapes if s.name.startswith(ring + ".li.")]
    return [check("ring closed: one tap polygon with one hole", True, closed),
            check(f"devices inside the ring ({len(devices)} units)", 0, outside, "diffusion area outside the hole, nm²"),
            check("ring is one component on one net", [tap[0].net], component_nets(cell, tap + li))]


# --------------------------------------------------------------- expect

def meets(expect: dict, drc: dict, lvs: dict) -> bool:
    """Do `rla.verify` results meet an entry's `expect`? DRC "clean" is no
    marker; {"fails": ids} is exactly those rule ids failing. LVS "match" is a
    unique match; {"mismatch": why} is no match."""
    want_drc, want_lvs = expect["drc"], expect["lvs"]
    drc_ok = drc["count"] == 0 if want_drc == "clean" else drc["count"] > 0 and set(drc["by_rule"]) == set(want_drc["fails"])
    lvs_ok = lvs["match"] if want_lvs == "match" else not lvs["match"]
    return drc_ok and lvs_ok
