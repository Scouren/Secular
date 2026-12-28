"""Placement on real SKY130 devices: NMOS tiles, a p-tap strip and the upstream
inverter, placed only by relations between their drawn geometry.

    cell = lib.layout(Placed("symmetry-vertical"))     # RELATIONS[case] places, cell.solve() solves
    pins, ref = cell_pins(cell), placed_reference(cell, pdk)

Every instance but the first is `.free()`; the relations are `cell.require`d
on the devices' drawn diffusion (`part(u)`) or drawn extent (`u.left`, ...),
so the solver, not coordinates, places them. Terminals are not routed unless
the technique needs it (the port case): every s/d strip and gate contact is
its own pin `<device>_sd<k>` / `<device>_g<k>`, the NMOS bulk is `VSS` on a
contacted p-tap and the PMOS bulk `VNW` on an n-tap in their well, each placed
after the solve beside the first such device (`_bulk_tap`), and the
reference lists one transistor per finger, so LVS checks every device, its W
and L and that no two placed blocks touch electrically. The predicates are
measured on the flattened shapes of the placed instances.
"""
from fractions import Fraction as F

from rla import Bundle, InOut, Io, Lin, Point, Port, Rect, Shape, block, flatten, layout, mid, nm, region, um, vec
from rla.route import N
from rla.sky130 import (LEFT, LI_LINE, LI_SPACE, M1_LINE, M1_SPACE, RIGHT, SKY130, NmosTile, NtapTile, PmosTile,
                        PtapTile)

from inverter.sky130 import Inverter
from real_common import (CLEAN, MCON, NFET, PFET, bound, check, device_centres, drawn, find, mirror_check, mos,
                         reference, stack)

N1 = NmosTile(1 * um, 1, RIGHT)        # one finger; its gate contact makes it asymmetric
N2 = NmosTile(1 * um, 2, RIGHT)        # two fingers, gate contact in the middle: self-symmetric
NA = NmosTile(2 * um, 2, RIGHT)
MASK = lambda r: r["layer"] not in ("rla.keepout", "prBoundary")


# ---------------------------------------------------------------- the block

@block(io=Io())
class Placed:
    """The devices of one atlas placement case, placed by that case's `RELATIONS`."""
    case: str


@block(io=Io(a1=InOut, a2=InOut))
class Pair:
    """Two one-finger NMOS in a row: the sub-block of hierarchical-group."""
    gap: object = 600 * nm


@layout(Pair, SKY130)
def pair_layout(self: Pair, cell):
    a1 = tile(cell, "a1", N1, free=False)
    a2 = tile(cell, "a2", N1)
    cell.require(part(a2).left == part(a1).right + self.gap, a2.bottom == a1.bottom)
    cell.solve()
    return Bundle(a1=a1.io, a2=a2.io)


@layout(Placed, SKY130)
def placed_layout(self: Placed, cell):
    out = RELATIONS[self.case](cell)
    devices, pins = out if isinstance(out, tuple) else (out, {})
    if cell.unsolved():
        cell.solve()
    # name -> (block, io in the top frame); a tuple path reaches into a sub-block's bundle
    rows = []
    for name, (blk, at) in devices.items():
        path = at if isinstance(at, tuple) else (at,)
        io = path[0].io
        for k in path[1:]:
            io = io[k]
        rows.append((name, blk, io))
    for kind in (NmosTile, PmosTile):
        first = next((at for blk, at in devices.values() if isinstance(blk, kind)), None)
        if first is not None:
            rows.append(_bulk_tap(cell, kind, first[0] if isinstance(first, tuple) else first))
    return Bundle(), {"devices": rows, "pins": pins}


def _clear(cell, box: Rect, but, margin=500) -> bool:
    """`box` grown by `margin` touches no instance but those in `but` and no drawn shape (the prBoundary and
    a met5 pad, which a tap may sit under, aside)."""
    g = Rect(box.l - margin, box.b - margin, box.r + margin, box.t + margin)
    boxes = [u.bbox for u in cell.insts if all(u is not b for b in but)] + [s.bbox for s in cell.shapes
                                                            if s.layer not in ("prBoundary", "met5")]
    return not any(b.l < g.r and g.l < b.r and b.b < g.t and g.b < b.t for b in boxes)


def _bulk_tap(cell, kind, u):
    """The bulk's contacted tap, placed after the solve beside the first device `u` of `kind`.
    NMOS: a PtapTile(1, 1) 1 µm below u (else above, left, right: the first spot clear of
    everything); PMOS: an NtapTile(1, 1) whose well (its bbox) abuts u's left (else right) edge,
    level with it, so it overlaps u's well (50 nm past u's bbox); the tap sits 345 nm from u's
    diffusion. Returns the (name, block, io) row the pins and reference read."""
    blk = PtapTile(1, 1) if kind is NmosTile else NtapTile(1, 1)
    t = cell.generate(blk, "bulk.p" if kind is NmosTile else "bulk.n")
    tb, b = t.bbox, u.bbox
    w, h = tb.r - tb.l, tb.t - tb.b
    cx, cy = (b.l + b.r - w) // 2, (b.b + b.t - h) // 2
    spots = ([(cx, b.b - 1000 - h), (cx, b.t + 1000), (b.l - 1000 - w, cy), (b.r + 1000, cy)] if kind is NmosTile
             else [(b.l - w, cy), (b.r, cy)])
    for x, y in spots:
        x, y = x - x % SKY130.grid, y - y % SKY130.grid
        if _clear(cell, Rect(x, y, x + w, y + h), (t,) if kind is NmosTile else (t, u)):
            t.translate((x - tb.l) * nm, (y - tb.b) * nm)
            return (t.name, blk, t.io)
    raise ValueError(f"no clear spot for the {kind.__name__} bulk tap by {u.name}")


def tile(cell, name, blk, orient="R0", free=True):
    """An instance of `blk` in `orient`, free (solver-placed) unless it is the anchor."""
    u = cell.instance(cell.lib.layout(blk), name).orient(orient)
    return u.free() if free else u


def part(u, layer="diff") -> Port:
    """The drawn `layer` of instance `u` as a box of `Lin`s that carry its free translation."""
    r = bound([Rect(*q["box"]) for q in flatten(u.cell) if q["layer"] == layer]).transformed(u.t)
    x = {u.vx: 1} if u.vx is not None else {}
    y = {u.vy: 1} if u.vy is not None else {}
    return Port((Lin("x", "pos", x, r.l), Lin("y", "pos", y, r.b), Lin("x", "pos", x, r.r),
                 Lin("y", "pos", y, r.t)), layer)


# -------------------------------------------------------- pins and reference

def _fingers(name, blk, io):
    """(terminal nets, pin shapes, device rows) of one placed block."""
    if isinstance(blk, NmosTile):
        g = lambda k: (k + (blk.gate_dir == LEFT)) // 2          # mos.rs:439-442 gate contact of finger k
        pins = {**{f"{name}_sd{k}": s for k, s in enumerate(io.sd)}, **{f"{name}_g{k}": s for k, s in enumerate(io.g)}}
        devs = [(NFET, (f"{name}_sd{k + 1}", f"{name}_g{g(k)}", f"{name}_sd{k}", "VSS"),
                 dict(w=float(blk.w.dbu) / 1000, l=float(blk.l.dbu) / 1000, nf=1), 1) for k in range(blk.nf)]
        return pins, [], devs     # bulk: VSS, pinned on the case's p-tap (`_bulk_tap`), not on the p-well
    if isinstance(blk, PmosTile):   # bulk: VNW, pinned on the n-tap in the merged well (`_bulk_tap`)
        g = lambda k: (k + (blk.gate_dir == LEFT)) // 2
        pins = {**{f"{name}_sd{k}": s for k, s in enumerate(io.sd)}, **{f"{name}_g{k}": s for k, s in enumerate(io.g)}}
        devs = [(PFET, (f"{name}_sd{k + 1}", f"{name}_g{g(k)}", f"{name}_sd{k}", "VNW"),
                 dict(w=float(blk.w.dbu) / 1000, l=float(blk.l.dbu) / 1000, nf=1), 1) for k in range(blk.nf)]
        return pins, [], devs
    if isinstance(blk, PtapTile):
        return {}, [io.vnb], []
    if isinstance(blk, NtapTile):
        return {"VNW": io.vpb}, [], []
    if isinstance(blk, Inverter):
        w = lambda x: mos(float(x.dbu) / 1000)
        pins = {f"{name}_vdd": io.vdd, f"{name}_in": io.din, f"{name}_out": io.dout}
        return pins, [io.vss], [(NFET, (f"{name}_out", f"{name}_in", "VSS", "VSS"), w(blk.nw), 1),
                                (PFET, (f"{name}_out", f"{name}_in", f"{name}_vdd", f"{name}_vdd"), w(blk.pw), 1)]
    raise TypeError(f"{name}: no pins for {type(blk).__name__}")


def cell_pins(cell) -> dict:
    """Pin name -> shapes: every device terminal, VSS on the bulks and taps, the case's overrides."""
    pins, vss = {}, []
    for name, blk, io in cell.data["devices"]:
        p, v, _ = _fingers(name, blk, io)
        pins.update({k: [s] for k, s in p.items()})
        vss += v
    pins.update({k: [s] for k, s in cell.data["pins"].items()})
    return {**pins, "VSS": vss}


def placed_reference(cell, pdk):
    devs = [d for name, blk, io in cell.data["devices"] for d in _fingers(name, blk, io)[2]]
    return reference(pdk, sorted(cell_pins(cell)), devs)


def build(case):
    def b(lib, pdk):
        cell = lib.layout(Placed(case))
        return cell, placed_reference(cell, pdk), cell_pins(cell)
    return b


# -------------------------------------------------------------- measurement

def extent(cell, *path, layer=None) -> Rect:
    return bound([r for l, r in drawn(cell, *path, layer=layer) if layer or l not in ("outline", "prBoundary")])


def gate_x(cell, *path) -> F:
    """Mean x of the device's channels (poly ∩ diff)."""
    u, t = find(cell, path)
    xs = [x for x, _ in device_centres(u, t=t)]
    return sum(xs) / len(xs)


def _key(rows):
    return sorted((l, r.l, r.b, r.r, r.t) for l, r in rows)


def gap(p: Rect, q: Rect, axis="x") -> int:
    """Clearance from `p` to `q` (q right of / above p)."""
    return q.l - p.r if axis == "x" else q.b - p.t


# ------------------------------------------------------------------- cases

def edge_anchor_alignment(cell):
    a = tile(cell, "a", NA, free=False)
    b, c = tile(cell, "b", N1), tile(cell, "c", N2)
    cell.require(part(b).left == part(a).right + 1 * um, part(b).bottom == part(a).bottom,
                 part(c).bottom == part(a).top + 2 * um, part(c).left == part(a).left)
    return {"a": (NA, a), "b": (N1, b), "c": (N2, c)}


def edge_anchor_alignment_predicates(cell):
    a, b, c = (extent(cell, n, layer="diff") for n in "abc")
    return [check("B's diffusion 1 µm right of A's", 1000, gap(a, b)),
            check("C's diffusion 2 µm above A's", 2000, gap(a, c, "y")),
            check("A and B diffusion bottoms aligned", a.b, b.b),
            check("A and C diffusion left edges aligned", a.l, c.l)]


N4 = NmosTile(1 * um, 4, RIGHT)


def center_corner_alignment(cell):
    a = tile(cell, "a", N4, free=False)
    b, c = tile(cell, "b", N2), tile(cell, "c", N1)
    cell.require(part(b).cx == part(a).cx, part(b).bottom == part(a).top + 2 * um,
                 part(c).ll == part(a).ur + vec(800 * nm, 2 * um))
    return {"a": (N4, a), "b": (N2, b), "c": (N1, c)}


def center_corner_alignment_predicates(cell):
    a, c = extent(cell, "a", layer="diff"), extent(cell, "c", layer="diff")
    return [check("A and B gate centroids on one vertical line", gate_x(cell, "a"), gate_x(cell, "b"),
                  "mean channel x, nm"),
            check("C's diffusion corner at A's upper-right + (0.8, 2) µm", [800, 2000], [c.l - a.r, c.b - a.t])]


def ordered_aligned_row(cell):
    blks = {"a": N2, "b": NmosTile(2 * um, 1, RIGHT), "c": NmosTile(1500 * nm, 1, RIGHT)}
    a = tile(cell, "a", blks["a"], free=False)
    b, c = tile(cell, "b", blks["b"]), tile(cell, "c", blks["c"])
    g = cell.free("gap", "x", disp=True)       # one gap shared by both steps: equal gaps
    cell.require(part(b).left == part(a).right + g, part(c).left == part(b).right + g,
                 g >= 600 * nm, g <= 1 * um, part(b).bottom == part(a).bottom, part(c).bottom == part(a).bottom)
    return {"a": (blks["a"], a), "b": (blks["b"], b), "c": (blks["c"], c)}


def ordered_aligned_row_predicates(cell):
    a, b, c = (extent(cell, n, layer="diff") for n in "abc")
    return [check("order A < B < C", True, a.r < b.l and b.r < c.l),
            check("equal gaps A-B, B-C", True, gap(a, b) == gap(b, c) >= 600, f"{gap(a, b)}, {gap(b, c)} nm"),
            check("diffusion bottoms aligned", [a.b, a.b], [b.b, c.b])]


def symmetry_vertical(cell):
    axis = tile(cell, "axis", N2, free=False)
    a, b = tile(cell, "a", N1), tile(cell, "b", N1, "MY")
    c, d = tile(cell, "c", N1), tile(cell, "d", N1, "MY")
    x = part(axis).cx
    cell.require(part(a).right + 800 * nm == part(axis).left, part(a).bottom == part(axis).bottom,
                 mid(part(a).cx, part(b).cx) == x, part(b).bottom == part(a).bottom,
                 part(c).bottom == part(a).top + 2 * um, part(c).cx == part(a).cx,
                 mid(part(c).cx, part(d).cx) == x, part(d).bottom == part(c).bottom)
    return {k: (N2 if k == "axis" else N1, u) for k, u in zip(("axis", "a", "b", "c", "d"), (axis, a, b, c, d))}


def symmetry_vertical_predicates(cell):
    x = gate_x(cell, "axis")
    return [mirror_check(cell, ("a",), ("b",), x=x), mirror_check(cell, ("c",), ("d",), x=x),
            mirror_check(cell, ("axis",), ("axis",), x=x, what="axis (self-symmetric)")]


def symmetry_horizontal(cell):
    axis = tile(cell, "axis", PtapTile(6, 1), free=False)
    a, b = tile(cell, "a", N2), tile(cell, "b", N2, "MX")
    tap = part(axis, "tap")
    cell.require(part(a).bottom == tap.top + 1500 * nm, part(a).cx == tap.cx,
                 mid(part(a).cy, part(b).cy) == tap.cy, part(b).cx == part(a).cx)
    return {"axis": (PtapTile(6, 1), axis), "a": (N2, a), "b": (N2, b)}


def symmetry_horizontal_predicates(cell):
    t = extent(cell, "axis", layer="tap")
    y = F(t.b + t.t, 2)
    return [mirror_check(cell, ("a",), ("b",), y=y),
            mirror_check(cell, ("axis",), ("axis",), y=y, what="tap strip (self-symmetric)")]


def orientation_matching(cell):
    a = tile(cell, "a", N1, free=False)
    b = tile(cell, "b", N1)
    cell.require(part(b).left == part(a).right + 600 * nm, part(b).bottom == part(a).bottom)
    return {"a": (N1, a), "b": (N1, b)}


def orientation_matching_predicates(cell):
    ua, ta = find(cell, ("a",))
    ub, tb = find(cell, ("b",))
    dx = tb.dx - ta.dx
    moved = [(l, Rect(r.l + dx, r.b, r.r + dx, r.t)) for l, r in drawn(cell, "a")]
    return [check("same template (one generated cell)", True, ua.cell is ub.cell),
            check("same orientation", ta.orient, tb.orient),
            check("B is A translated (every shape)", True, _key(moved) == _key(drawn(cell, "b")), f"dx = {dx} nm")]


NOISY = NmosTile(2 * um, 4, RIGHT)


def proximity_and_separation(cell):
    a = tile(cell, "a", N1, free=False)
    b, noise = tile(cell, "b", N1), tile(cell, "noise", NOISY)
    cell.require(part(b).left >= part(a).right + 600 * nm, part(b).cx - part(a).cx <= 2 * um,
                 part(b).bottom == part(a).bottom,
                 part(noise).left >= part(b).right + 5 * um, part(noise).bottom == part(a).bottom)
    return {"a": (N1, a), "b": (N1, b), "noise": (NOISY, noise)}


def proximity_and_separation_predicates(cell):
    a, b, n = (extent(cell, k, layer="diff") for k in ("a", "b", "noise"))
    d = gate_x(cell, "b") - gate_x(cell, "a")
    return [check("matched pair: gate distance <= 2 µm", True, 0 < d <= 2000, f"{d} nm"),
            check("matched pair: diffusion gap >= 0.6 µm", True, gap(a, b) >= 600, f"{gap(a, b)} nm"),
            check("noisy device >= 5 µm from the pair", True, gap(b, n) >= 5000, f"{gap(b, n)} nm")]


def hierarchical_group(cell):
    left = tile(cell, "left", Pair(), free=False)
    axis, right = tile(cell, "axis", N2), tile(cell, "right", Pair(), "MY")
    cell.require(axis.left == left.right + 500 * nm, part(axis).bottom == part(left).bottom,
                 mid(left.cx, right.cx) == part(axis).cx, right.bottom == left.bottom)
    return {"a1": (N1, (left, "a1")), "a2": (N1, (left, "a2")), "axis": (N2, axis),
            "b1": (N1, (right, "a2")), "b2": (N1, (right, "a1"))}


def hierarchical_group_predicates(cell):
    x = gate_x(cell, "axis")
    devs = [u.name for u in find(cell, ("left",))[0].cell.insts]
    return [check("left group holds two devices", ["a1", "a2"], devs),
            mirror_check(cell, ("left",), ("right",), x=x, what="right group"),
            mirror_check(cell, ("left", "a1"), ("right", "a1"), x=x, what="b2"),
            mirror_check(cell, ("left", "a2"), ("right", "a2"), x=x, what="b1")]


def boundary_aspect_ratio(cell):
    bnd = cell.rect("boundary", 7 * um, 7 * um, layer="prBoundary")
    us = {}
    for j, row in enumerate(("AB", "BA")):
        for i, label in enumerate(row):
            us[f"{label}{j}"] = tile(cell, f"{label}{j}", N4)
    (a0, b0), (b1, a1) = (us["A0"], us["B0"]), (us["B1"], us["A1"])
    cell.require(b0.left == a0.right + 600 * nm, b0.bottom == a0.bottom,
                 b1.left == a0.left, b1.top + 300 * nm == a0.bottom, a1.left == b0.left, a1.bottom == b1.bottom)
    m = 500 * nm
    cell.require(mid(a0.left, b0.right) == bnd.cx, mid(b1.bottom, a0.top) == bnd.cy,
                 *(c for u in us.values() for c in (u.left >= bnd.left + m, u.bottom >= bnd.bottom + m,
                                                     u.right <= bnd.right - m, u.top <= bnd.top - m)))
    return {k: (N4, u) for k, u in us.items()}


def boundary_aspect_ratio_predicates(cell):
    bnd = cell["boundary"].bbox
    quad = bound([extent(cell, k) for k in ("A0", "B0", "B1", "A1")])
    margin = min(quad.l - bnd.l, quad.b - bnd.b, bnd.r - quad.r, bnd.t - quad.t)
    ratio = F(quad.r - quad.l, quad.t - quad.b)
    return [check("every drawn shape of the quad >= 0.5 µm inside the boundary", True, margin >= 500, f"{margin} nm"),
            check("quad aspect ratio (w/h) in [1, 2]", True, 1 <= ratio <= 2, f"{float(ratio):.3f}")]


INV = Inverter(nw=1200 * nm, pw=2400 * nm)


def boundary_port_location(cell):
    bnd = cell.rect("boundary", 6 * um, 12 * um, layer="prBoundary")
    port = cell.rect("port", 600 * nm, 600 * nm, at=bnd.anchor("top"), own="top", layer="met2", net="inv_out")
    inv = tile(cell, "inv", INV)
    out = inv.ports.dout
    cell.require(out.cx == bnd.cx, inv.bottom == bnd.bottom + 1 * um)
    at = Point(out.cx, out.top - 300 * nm)
    cell.via("out.mcon", at=at, lo="li1", hi="met1", spec=MCON, size=MCON.cut)
    stack(cell, "out.via1", at)
    cell.route("out.m2", at=at, legs=[N(port.bottom)], layer="met2", width=300 * nm, net="inv_out")
    return {"inv": (INV, inv)}, {"inv_out": port}


def boundary_port_location_predicates(cell):
    bnd = cell["boundary"].bbox
    port = cell["port"].bbox
    return [check("port's top edge on the boundary's top edge", bnd.t, port.t),
            check("port centred on the boundary", F(bnd.l + bnd.r, 2), F(port.l + port.r, 2)),
            check("port inside the boundary", True, bnd.l <= port.l and port.r <= bnd.r and bnd.b <= port.b)]


def nonoverlap_disjunction(cell):
    a = tile(cell, "a", NA, free=False)
    b = tile(cell, "b", N1)
    s = 300 * nm
    cell.either(b.left >= a.right + s, a.left >= b.right + s, b.bottom >= a.top + s, a.bottom >= b.top + s)
    cell.require(b.bottom == a.bottom, b.left <= a.right + 2 * um)
    return {"a": (NA, a), "b": (N1, b)}


def nonoverlap_disjunction_predicates(cell):
    a, b = extent(cell, "a"), extent(cell, "b")
    chosen = ["A left of B", "B left of A", "A below B", "B below A"][cell.eithers[0].chosen]
    sep = max(b.l - a.r, a.l - b.r, b.b - a.t, a.b - b.t)
    return [check("A and B apart by >= 0.3 µm on one side (drawn extents)", True, sep >= 300, f"{sep} nm"),
            check("witness: the first feasible order", "A left of B", chosen)]


LI_PITCH, M1_PITCH = LI_LINE + LI_SPACE, M1_LINE + M1_SPACE


def grid_legalization(cell):
    a = tile(cell, "a", N1, free=False)
    b = tile(cell, "b", N2)
    cell.require(part(b).left - part(a).left == 4 * LI_PITCH * nm, part(b).bottom - part(a).bottom == M1_PITCH * nm)
    return {"a": (N1, a), "b": (N2, b)}


def grid_legalization_predicates(cell):
    rows = flatten(cell)
    off = [c for r in rows for c in r["box"] if c % SKY130.grid]
    sd = [r for n in "ab" for l, r in drawn(cell, n, layer="li1") if r.t - r.b > 1000]   # s/d strips
    return [check("every drawn edge on the 5 nm grid", [], off),
            check("all s/d strips on one li1 track grid (430 nm)", 1, len({(r.l + r.r) // 2 % LI_PITCH for r in sd}),
                  f"{len(sd)} strips"),
            check("all s/d strips on one met1 track grid (540 nm)", 1, len({r.b % M1_PITCH for r in sd}))]


def keepout_region(cell):
    sens = tile(cell, "sensitive", N2, free=False)
    ko = cell.rect("keepout", 3 * um, 4 * um, at=sens.anchor("right") + vec(500 * nm, 0), own="left",
                   layer="rla.keepout")
    aggr = tile(cell, "aggressor", NOISY)
    cell.require(aggr.left >= ko.right + 500 * nm, aggr.left <= ko.right + 1 * um, aggr.cy == sens.cy)
    return {"sensitive": (N2, sens), "aggressor": (NOISY, aggr)}


def keepout_region_predicates(cell):
    ko = cell["keepout"].bbox
    s, a = extent(cell, "sensitive"), extent(cell, "aggressor")
    inside = [r["layer"] for r in flatten(cell) if MASK(r) and r["box"][0] < ko.r and ko.l < r["box"][2]
              and r["box"][1] < ko.t and ko.b < r["box"][3]]
    return [check("sensitive, keep-out, aggressor apart by >= 0.5 µm", True,
                  gap(s, ko) >= 500 and gap(ko, a) >= 500, f"{gap(s, ko)}, {gap(ko, a)} nm"),
            check("no mask shape inside the keep-out", [], inside)]


def compact_versus_channel(cell):
    a = tile(cell, "a", N2, free=False)
    ch = cell.rect("channel", 3 * M1_PITCH * nm + M1_SPACE * nm, (a.bbox.t - a.bbox.b) * nm, at=a.lr, layer="rla.keepout")
    b = tile(cell, "b", N2)
    cell.require(b.left == ch.right, b.bottom == a.bottom)
    return {"a": (N2, a), "b": (N2, b)}


def compact_versus_channel_predicates(cell):
    ch = cell["channel"].bbox
    a, b = extent(cell, "a"), extent(cell, "b")
    free = [r["layer"] for r in flatten(cell) if MASK(r) and r["box"][0] < ch.r and ch.l < r["box"][2]]
    tracks = (ch.r - ch.l - M1_SPACE) // M1_PITCH
    return [check("channel holds three met1 tracks (400/140 nm)", 3, tracks, f"{ch.r - ch.l} nm wide"),
            check("A-B gap is the channel", ch.r - ch.l, gap(a, b)),
            check("channel free of mask shapes", [], free)]



# ------------------------------------------------- symmetry island, one axis

# Matched sizes from Hastings 3e Tab 13.4 rule 2 (input pair: W·L >= 5.8 µm², minimal class) and
# Tab 13.5 rule 3 (mirror: L >= 8.1 µm, quoted for the 1.8 V NMOS; used for the PMOS load too).
IN_PAIR = NmosTile(2 * um, 1, RIGHT, 3 * um)
LOAD = PmosTile(2 * um, 1, RIGHT, 8100 * nm)
TAIL = NmosTile(2 * um, 2, RIGHT, 1 * um)          # two fingers, gate contact central: self-symmetric
ISLAND = 500                                       # nm: devices whose extents come within 2 x this abut


def five_t(shift):
    """The 5T OTA's devices as one symmetry group: tail M5 on the axis, input pair M1/M2 and load
    pair M3/M4 (R0 left, MY right) mirrored about the tail's diffusion centre, stacked close (the
    island). `shift`: the load pair is mirrored about its own axis, that far off the common one."""
    def place(cell):
        m5 = tile(cell, "m5", TAIL, free=False)
        m1, m2 = tile(cell, "m1", IN_PAIR), tile(cell, "m2", IN_PAIR, "MY")
        m3, m4 = tile(cell, "m3", LOAD), tile(cell, "m4", LOAD, "MY")
        x = part(m5).cx
        cell.require(part(m1).right + 300 * nm == x, mid(part(m1).cx, part(m2).cx) == x,
                     part(m1).bottom == part(m5).top + 2 * um, part(m2).bottom == part(m1).bottom,
                     part(m3).right + 150 * nm == x + shift, mid(part(m3).cx, part(m4).cx) == x + shift,
                     part(m3).bottom == part(m1).top + 2500 * nm, part(m4).bottom == part(m3).bottom)
        return {"m1": (IN_PAIR, m1), "m2": (IN_PAIR, m2), "m3": (LOAD, m3), "m4": (LOAD, m4), "m5": (TAIL, m5)}
    return place


symmetry_island_5t = five_t(0 * nm)
split_axis_counterexample = five_t(LI_PITCH * nm)


def _expect(q, expected):
    return {**q, "expected": expected, "passed": q["actual"] == expected}


def five_t_predicates(one_axis):
    def predicates(cell):
        x = gate_x(cell, "m5")
        names = ("m1", "m2", "m3", "m4", "m5")
        grown = region.offset([Shape("diff", extent(cell, n)) for n in names], ISLAND * nm)
        islands = len(region.native("union", grown)["polygons"])
        return [mirror_check(cell, ("m1",), ("m2",), x=x, what="input pair M2"),
                _expect(mirror_check(cell, ("m3",), ("m4",), x=x, what="load pair M4"), one_axis),
                mirror_check(cell, ("m5",), ("m5",), x=x, what="tail M5 (self-symmetric)"),
                check(f"one symmetry island: extents within {2 * ISLAND} nm form one region (rla.region)", 1, islands),
                check("each pair from one generated cell (same W, L, fingers)", [True, True],
                      [find(cell, (a,))[0].cell is find(cell, (b,))[0].cell for a, b in (("m1", "m2"), ("m3", "m4"))])]
    return predicates


symmetry_island_5t_predicates = five_t_predicates(True)
split_axis_counterexample_predicates = five_t_predicates(False)


# ------------------------------------------------------------ pad keep-out

PAD = 60 * um
PAD_CLEAR = 10 * um                 # this example's keep-out from the pad's met5 edge (illustrative)


def pad_pair(under):
    """A 60 µm met5 bond pad and a matched NMOS pair (R0, R0) level with its centre: `PAD_CLEAR`
    right of the pad's edge, or (`under`) with A straddling that edge."""
    def place(cell):
        pad = cell.rect("pad", PAD, PAD, layer="met5", net="pad")
        a, b = tile(cell, "a", N1), tile(cell, "b", N1)
        cell.require(part(a).cx == pad.right if under else part(a).left == pad.right + PAD_CLEAR,
                     part(a).cy == pad.cy, part(b).left == part(a).right + 600 * nm, part(b).bottom == part(a).bottom)
        return {"a": (N1, a), "b": (N1, b)}, {"pad": pad}
    return place


pad_keepout = pad_pair(False)
pad_edge_counterexample = pad_pair(True)


def pad_predicates(clear):
    def predicates(cell):
        pad = cell["pad"].bbox
        pair = bound([extent(cell, n) for n in ("a", "b")])
        diff = bound([extent(cell, n, layer="diff") for n in ("a", "b")])
        cross = [e for e, v in (("left", pad.l), ("right", pad.r)) if pair.l < v < pair.r] + \
                [e for e, v in (("bottom", pad.b), ("top", pad.t)) if pair.b < v < pair.t]
        return [check("no met5 pad edge across the matched pair", clear, not cross, f"edges across: {cross}"),
                check(f"pair's diffusion >= {PAD_CLEAR.int() // 1000} µm clear of the pad", clear,
                      gap(pad, diff) >= PAD_CLEAR.int(), f"{gap(pad, diff)} nm"),
                check("pair in one orientation", True, find(cell, ("a",))[1].orient == find(cell, ("b",))[1].orient)]
    return predicates


pad_keepout_predicates = pad_predicates(True)
pad_edge_counterexample_predicates = pad_predicates(False)

RELATIONS = {
    "edge-anchor-alignment": edge_anchor_alignment,
    "center-corner-alignment": center_corner_alignment,
    "ordered-aligned-row": ordered_aligned_row,
    "symmetry-vertical": symmetry_vertical,
    "symmetry-horizontal": symmetry_horizontal,
    "orientation-matching": orientation_matching,
    "proximity-and-separation": proximity_and_separation,
    "hierarchical-group": hierarchical_group,
    "boundary-aspect-ratio": boundary_aspect_ratio,
    "boundary-port-location": boundary_port_location,
    "nonoverlap-disjunction": nonoverlap_disjunction,
    "grid-legalization": grid_legalization,
    "keepout-region": keepout_region,
    "compact-versus-channel": compact_versus_channel,
    "symmetry-island-5t": symmetry_island_5t,
    "split-axis-counterexample": split_axis_counterexample,
    "pad-keepout": pad_keepout,
    "pad-edge-counterexample": pad_edge_counterexample,
}

ABOUT = {
    "edge-anchor-alignment": ("NMOS placed from a neighbour's edges",
        "A is NmosTile(2 µm, nf=2). B (one finger) is required 1 µm right of A's diffusion with bottoms aligned; "
        "C (two fingers) 2 µm above A's diffusion, left edges aligned. B and C are free instances placed by the solver."),
    "center-corner-alignment": ("NMOS on centre and corner anchors",
        "B (nf=2) is centred over A (nf=4) by its diffusion centre, 2 µm above; C's diffusion lower-left corner is "
        "A's upper-right corner plus (0.8, 2) µm. The predicate measures the gate (channel) centroids."),
    "ordered-aligned-row": ("NMOS row with one shared gap",
        "Three NMOS of different widths (1, 2, 1.5 µm) in a fixed order, bottoms aligned; both steps use one free "
        "gap variable (0.6-1 µm), so the gaps are equal by construction and the solver picks the value."),
    "symmetry-vertical": ("NMOS pairs mirrored about a symmetric tail",
        "The axis is a two-finger NMOS whose gate contact is central, so it is its own mirror image. A and C are "
        "one-finger NMOS left of it; B and D are the same tile in MY, required to mirror them about the axis's "
        "diffusion centre. Measured: every drawn shape of B (D) is the reflection of A (C)."),
    "symmetry-horizontal": ("NMOS mirrored about a p-tap strip",
        "A PtapTile(6, 1) strip ties the substrate to VSS; NMOS A (nf=2) sits 1.5 µm above the tap and B, the "
        "same tile in MX, is required to mirror it about the tap's centre line."),
    "orientation-matching": ("Two NMOS from one template, one orientation",
        "Two instances of the same generated NmosTile cell, both R0, B 0.6 µm right of A: B's geometry is A's "
        "translated. (A mirrored partner would share a diffusion but break orientation matching.)"),
    "proximity-and-separation": ("Matched NMOS pair kept away from a noisy NMOS",
        "B is required within 2 µm (gate to gate) and at least 0.6 µm (diffusion) from A; the large NMOS "
        "(2 µm, nf=4) is required at least 5 µm past B. Inequalities only: the solver picks the positions."),
    "hierarchical-group": ("Two NMOS sub-blocks mirrored about a tail",
        "Pair is its own block (two one-finger NMOS, placed relationally inside it). The top places the axis NMOS "
        "0.5 µm from the left Pair's bounding box and a second Pair in MY mirrored about the axis: the group is "
        "placed by its bbox, not its members, and its members (a1-b2, a2-b1) come out mirrored."),
    "boundary-aspect-ratio": ("Cross-quad of NMOS inside an envelope",
        "Four NmosTile(1 µm, nf=4) units AB/BA, required on one pitch, centred in a 7 × 7 µm prBoundary and at "
        "least 0.5 µm inside it. The aspect ratio is measured, not required: rla rows are one axis each. The units "
        "are not strapped; each finger is its own device and pin."),
    "boundary-port-location": ("Inverter output pinned to the envelope's top centre",
        "The upstream inverter (nw 1.2 µm, pw 2.4 µm) is placed so its output strip is under the top-centre of a "
        "6 × 12 µm prBoundary; a met2 port sits on that boundary edge and a met2 wire runs from an mcon/via1 on "
        "the output strip to it. LVS sees inv_out only on the port, so the port is the output."),
    "nonoverlap-disjunction": ("Non-overlap as a disjunction of four orders",
        "B (one finger) must clear A (nf=2) by 0.3 µm on one of four sides (`cell.either`); with bottoms aligned "
        "the solver keeps the first feasible order, B right of A."),
    "grid-legalization": ("NMOS offset on the track pitches",
        "B is required 4 li1 track pitches (4 × 430 nm) right of A and one met1 track pitch (540 nm) up, so the "
        "s/d strips of both devices share one li1 and one met1 track grid; solved positions are 5 nm grid units."),
    "keepout-region": ("Keep-out between a sensitive pair and an aggressor",
        "A 3 × 4 µm keep-out (rla.keepout, not a mask layer) is drawn 0.5 µm right of a two-finger NMOS; the "
        "aggressor NMOS (2 µm, nf=4) is required 0.5-1 µm past it, centred on the same line."),
    "compact-versus-channel": ("Reserved routing channel between two NMOS",
        "Between two two-finger NMOS a keep-out channel three met1 tracks wide (3 × 540 + 140 nm) is reserved and "
        "B is required to start where it ends; the channel costs that width times the row height in area."),
    "symmetry-island-5t": ("5T OTA devices as one symmetry island on one axis",
        "Balasa-Graeb §2.2.2 Def 2.1 Figs 2.5-2.6 (symmetry island) and §3.2.2.2 Figs 3.13-3.15 (one axis across "
        "blocks); Lampaert-Gielen-Sansen §4.12.2. Tail M5 (nf = 2, gate contact central, so self-symmetric) on the "
        "axis; input pair M1/M2 (W·L = 6 µm², Hastings 3e Table 13.4 rule 2) and PMOS load pair M3/M4 (L = 8.1 µm, "
        "Table 13.5 rule 3) each R0 left and MY right, required mirrored about the tail's diffusion centre and "
        "stacked within 1 µm, the load wells merged. Unrouted: every terminal is a pin."),
    "split-axis-counterexample": ("5T OTA with the load pair on its own axis (wrong way)",
        "symmetry-island-5t with the load pair mirrored about its own axis one li1 pitch (430 nm) right of the "
        "common one, as per-block symmetry gives. DRC and LVS say what they do there and each pair is still "
        "symmetric, but the stages no longer share an axis, which Balasa-Graeb §3.2.2.2 requires for a fully symmetric "
        "signal path. Expected negative: the load mirror about the common axis fails."),
    "pad-keepout": ("Matched pair kept clear of a bond pad",
        "Hastings 3e §15.3.3 Figs 15.12-15.14: no matched device under a bond pad or across a met5 edge, where "
        "bonding stress is high. A 60 µm met5 pad (no opening layer in the open kit) and an NMOS pair, both R0, "
        "0.6 µm apart, required 10 µm right of the pad's edge and level with its centre (the 10 µm is this "
        "example's choice)."),
    "pad-edge-counterexample": ("Matched pair across a bond pad's edge (wrong way)",
        "pad-keepout with A centred on the pad's right edge: DRC and LVS are clean, but one device sits under "
        "met5 and the other beside it, in different stress. Expected negative: the edge-crossing and "
        "clearance predicates fail."),
}

SHOW = {"symmetry-island-5t": "five_t", "split-axis-counterexample": "five_t",
        "pad-keepout": "pad_pair", "pad-edge-counterexample": "pad_pair"}

#: Real circuits for atlas cases of this category (scripts/render_real.py, the site, tests/test_real_circuits.py).
REAL = {cid: {"title": ABOUT[cid][0], "about": ABOUT[cid][1], "build": build(cid),
              "show": ("Placed", "placed_layout", SHOW.get(cid, fn.__name__)),
              # The 5T devices are unrouted, with no n-tap for the load: LU.3 (P-diffusion to N-tap).
              "expect": {"drc": {"fails": ["LU.3"]}, "lvs": "match"} if SHOW.get(cid) == "five_t" else CLEAN,
              "predicates": globals()[cid.replace("-", "_") + "_predicates"]}
        for cid, fn in RELATIONS.items()}
