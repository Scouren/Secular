"""Resistor networks on real SKY130 xhigh_po units: `PrecisionResistorCell(0.35 µm, 4 µm, "vert")`
per unit, units in one row, every connection a met1 track across a row of heads (li1) with a
cuts-only mcon on each head it joins.

    cell = lib.layout(DIVIDER)   # Divider(("ABBA",), wires); wires: (net, ((column, "t" | "b"), ...))

A unit's top head is its `p` port (SpiceRack r0), its bottom head `n` (r1); the body terminal
(`sub`, the substrate) is pin `b` on a p-tap's li1 west of the row (`body_tap`). The predicates trace the drawn metal (rla.connect)
from every head to its net, and measure units on their polyres body markers.
"""
from dataclasses import dataclass
from fractions import Fraction as F

from rla import Bundle, InOut, Io, Length, Point, Rect, Span, block, connect, flatten, layout, nm, region, um
from rla.route import E, S, W
from rla.sky130 import M1_LINE, M1_SPACE, SKY130, XPC_GROW, PrecisionResistorCell, PtapTile, SerpentineResistorCell, rule

from real_common import (CLEAN, MCON, bound, centres, check, component_nets, count_check, drawn, moments_check,
                         nets_of, reference, resistor, site, stack,
                         strap, unit_array)

BODY = ("polyres",)           # a unit's device area: its polyres marker
GAP = (250 * nm, 0 * nm)      # urpm tiles abut at the rpm 0.4 µm poly spacing; 250 nm more for li.3 between heads
JUMP = 1000 * nm              # a net on both head rows joins on met2 this far past the last column


@dataclass(frozen=True)
class ResRow:
    """Units in one row (`rows`: labels) and their head wiring: `wires` holds (net, ((column, end), ...)),
    end "t" (top head) or "b" (bottom head). The block's io names the nets that are pins, plus `b`.
    `lengths` gives some labels their own body length ((label, length), ...); others are `l`."""
    rows: tuple
    wires: tuple
    w: Length = 350 * nm
    l: Length = 4 * um
    lengths: tuple = ()


def _tracks(port) -> list:
    """met1 track centres over an li1 head, bottom up."""
    pitch = M1_LINE + M1_SPACE
    n = int((port.height.value - M1_LINE) // pitch) + 1
    return [port.bottom + (M1_LINE // 2 + k * pitch) * nm for k in range(n)]


def _place_row(self: ResRow, cell) -> list:
    """The units left to right. One length: `unit_array`. Several (`lengths`): one tile per
    length, centres on one horizontal line at the unit pitch, so a longer unit's heads move out
    by the same amount at both ends and every body keeps the row's axis (H Fig 8.18)."""
    if not self.lengths:
        units = unit_array(cell, PrecisionResistorCell(self.w, self.l, "vert"), list(self.rows), gap=GAP)
        return sorted((u for us in units.values() for u in us), key=lambda u: site(u)[1])
    ls = dict(self.lengths)
    tile = {k: cell.lib.layout(PrecisionResistorCell(self.w, ls.get(k, self.l), "vert")) for k in set(self.rows[0])}
    widths = {t.bbox.r - t.bbox.l for t in tile.values()}
    assert len(widths) == 1, widths
    pitch = widths.pop() * nm + GAP[0]
    row = []
    for i, k in enumerate(self.rows[0]):
        u = cell.instance(tile[k], f"unit.{k}.0.{i}")
        if row:
            cell.require(Point(u.free().cx, u.cy) == Point(row[0].cx + pitch * i, row[0].cy))
        row.append(u)
    return row


def body_tap(cell, u):
    """A PtapTile(1, 1) 2 µm west of unit `u`, level with its body: the body terminal `b` (the
    substrate under the xhigh_po) is pinned on this tap's li1, never on a well shape."""
    tap = cell.generate(PtapTile(1, 1), "btap").free()
    cell.require(Point(tap.cx, tap.cy) == Point(u.ports.p.cx - 2 * um, u.ports.n.top + 1 * um))
    return tap


def wire_row(self: ResRow, cell) -> tuple[list, dict, dict, object]:
    """Units placed and their heads wired: (units left to right, (net, end) -> met1 Route,
    net -> x of its met2 jump past the row, for a net on both head rows, the body tap).
    Not solved yet."""
    row = _place_row(self, cell)
    tap = body_tap(cell, row[0])
    head = {"t": lambda u: u.ports.p, "b": lambda u: u.ports.n}
    both = [n for n, at in self.wires if {e for _, e in at} == {"t", "b"}]
    jump = {n: row[-1].ports.p.cx + JUMP * (k + 1) for k, n in enumerate(both)}
    routes, ys = {}, {}
    for end in "tb":
        tracks, free_after = _tracks(head[end](row[0])), []   # free_after[k]: last column track k is used to
        for net, cols in sorted(((n, sorted(c for c, e in at if e == end)) for n, at in self.wires),
                                key=lambda nc: nc[1][:1]):
            if not cols:
                continue
            k = next((i for i, c in enumerate(free_after) if c < cols[0]), len(free_after))
            if k == len(tracks):
                raise ValueError(f"{net}: the {end} heads have {len(tracks)} met1 tracks, all taken")
            free_after[k:k + 1] = [len(row) if net in jump else cols[-1]]
            ys[net, end] = tracks[k]
            routes[net, end] = strap(cell, f"{net}.{end}", [head[end](row[c]) for c in cols], tracks[k], net=net,
                                     to=jump.get(net))
    for net, x in jump.items():   # a net on both head rows: met2 down past the row, via1 at both tracks
        for end in "tb":
            stack(cell, f"{net}.v1{end}", Point(x, ys[net, end]))
        cell.route(f"{net}.m2", at=Point(x, ys[net, "t"]), legs=[S(ys[net, "b"])], layer="met2", width=300 * nm,
                   net=net)
    return row, routes, jump, tap


def _bundle(self, tap, routes, **extra):
    pins = [n for n in type(self).__rla_io__ if n != "b" and n not in extra]
    return Bundle(b=tap.io.vnb, **extra, **{n: next(r.shape for (m, _), r in routes.items() if m == n) for n in pins})


def res_row_layout(self: ResRow, cell):
    _, routes, _, tap = wire_row(self, cell)
    cell.solve()
    return _bundle(self, tap, routes)


def res_reference(blk: ResRow, pdk):
    """One xhrpoly unit per column, (top-head net, bottom-head net, b), pins as the block's io."""
    ends = {(c, e): n for n, at in blk.wires for c, e in at}
    ls = dict(blk.lengths)
    return reference(pdk, tuple(type(blk).__rla_io__), [
        resistor((ends[c, "t"], ends[c, "b"], "b"), blk.w.int() / 1000, ls.get(k, blk.l).int() / 1000)
        for c, k in enumerate(blk.rows[0])])


@block(io=Io(hi=InOut, mid=InOut, lo=InOut, dum=InOut, b=InOut))
class Divider(ResRow):
    """A divide-by-two: hi -> A -> A -> mid -> B -> B -> lo, end dummies D on `dum`."""


@block(io=Io(hi=InOut, mid=InOut, lo=InOut, b=InOut))
class BareDivider(ResRow):
    """The divide-by-two without end dummies."""


@block(io=Io(r0=InOut, r1=InOut, b=InOut))
class Single(ResRow):
    """One resistor (or a chain) between r0 and r1."""


@block(io=Io(ain=InOut, aout=InOut, bin=InOut, bout=InOut, dum=InOut, b=InOut))
class SeriesRatio(ResRow):
    """Two resistors from series units, R_A on (ain, aout) and R_B on (bin, bout), end dummies on `dum`."""


@block(io=Io(t0=InOut, t1=InOut, t2=InOut, t3=InOut, t4=InOut, dum=InOut, b=InOut))
class TapString(ResRow):
    """A resistor string t0 .. t4, every tap a pin, end dummies on `dum`."""


@block(io=Io(N0=InOut, N3=InOut, VREF=InOut, dum=InOut, b=InOut))
class Ladder(ResRow):
    """An R-2R ladder: series units N0-N1-N2-N3, a two-unit shunt from each of N0..N2 to VREF; end dummies."""


for _t in (Divider, BareDivider, Single, SeriesRatio, TapString, Ladder):
    layout(_t, SKY130)(res_row_layout)


def dummied(wires: tuple, n: int) -> tuple:
    """`wires` of n active columns moved one column right, plus end dummies in columns 0 and n + 1
    with both heads on `dum` (connected dummies, H Fig 8.3B)."""
    return tuple((net, tuple((c + 1, e) for c, e in at)) for net, at in wires) + (
        ("dum", ((0, "t"), (0, "b"), (n + 1, "t"), (n + 1, "b"))),)


def chains(pattern: str, ends: dict[str, tuple[str, str]]) -> tuple:
    """Series wiring of each label in `ends`: its units in column order, joined at alternate heads
    (the first entered at its top head), from net ends[label][0] to ends[label][1] through
    internal nets x<label>1, x<label>2, ..."""
    out = []
    for k, (first, last) in ends.items():
        cols = [i for i, c in enumerate(pattern) if c == k]
        nets = [first] + [f"x{k}{i}" for i in range(1, len(cols))] + [last]
        for j, net in enumerate(nets):
            at = ((cols[j - 1], "tb"[j % 2]),) if j else ()           # the head unit j - 1 leaves by
            at += ((cols[j], "tb"[j % 2]),) if j < len(cols) else ()  # the head unit j enters by
            out.append((net, at))
    return tuple(out)


# ----------------------------------------------------- Faraday shield

OVERHANG = 3 * um        # shield past the outer units' centres (H §8.2.10 Fig 8.30: the overhang takes the fringe)


@block(io=Io(hi=InOut, mid=InOut, lo=InOut, dum=InOut, agg=InOut, b=InOut))
class ShieldedDivider(ResRow):
    """A dummied divider with a met2 lead `agg` across the bodies: over a met1 Faraday shield on
    `dum` (`shield`) or straight over the bare bodies."""
    shield: bool = True


@layout(ShieldedDivider, SKY130)
def shielded_divider_layout(self: ShieldedDivider, cell):
    row, routes, jump, tap = wire_row(self, cell)
    top, bot, h = row[0].ports.p, row[0].ports.n, rule("met1.3a") * nm
    lo, hi = bot.top + h, top.bottom - h      # clear of every head track (met1.3a: the shield is wide metal)
    y, left = lo + (hi - lo).value // 10 * 5 * nm, row[0].ports.p.cx - OVERHANG   # mid-way, on the grid
    if self.shield:
        cell.box("shield", Span(left, row[-1].ports.p.cx + OVERHANG), Span(lo, hi), layer="met1", net="dum")
        stack(cell, "shield.v1", Point(jump["dum"], y))       # onto dum's met2 jump: shield and dummies tied
    agg = cell.route("agg.m2", at=Point(left - 2 * um, y), legs=[E(jump["dum"] - 600 * nm)], layer="met2",
                     width=400 * nm, net="agg")
    cell.solve()
    return _bundle(self, tap, routes, agg=agg.shape)


# ------------------------------------------------------------ predicates

def heads(cell) -> dict[tuple[int, str], str]:
    """(column, end) -> the net its head reaches through the drawn metal (nets of one component
    joined by '+', so a short shows; rla.connect reads each polyres body as the resistor)."""
    units = [u for u in cell.insts if u.name.startswith("unit.")]
    name = {(site(u)[1], end): f"{u.name}/{u.cell.bundle[port].name}" for u in units for end, port in (("t", "p"), ("b", "n"))}
    nets = nets_of(cell, name.values())
    return {k: "+".join(nets[n]) for k, n in name.items()}


def wiring_check(cell, blk: ResRow) -> dict:
    """Every head is on the net the wiring names, traced through the drawn met1/mcon/via."""
    want = {(c, e): n for n, at in blk.wires for c, e in at}
    return check("every head on its net (rla.connect)", sorted(want.items()), sorted(heads(cell).items()))


def bodies(cell) -> dict[str, list[tuple[int, int]]]:
    """label -> (w, l) of each unit's body: the polyres marker less Magic's xpc grow at both ends."""
    out: dict = {}
    for u in cell.insts:
        if u.name.startswith("unit."):
            r = next(Rect(*x["box"]) for x in flatten(u.cell) if x["layer"] == "polyres")
            w, l = sorted((r.r - r.l, r.t - r.b))
            out.setdefault(u.name.split(".")[1], []).append((w, l - 2 * XPC_GROW))
    return out


def units_check(cell, w=350, l=4000) -> dict:
    got = {k: sorted(set(v)) for k, v in bodies(cell).items()}
    return check(f"every unit's body is {w} × {l} nm", {k: [(w, l)] for k in got}, got,
                 "polyres marker less 2 × 60 nm (Magic's xpc grows 60 nm into it); LVS compares w, l too")


def degree_check(cell, net: str, n: int) -> dict:
    got = sum(v == net for v in heads(cell).values())
    return check(f"{net} joins {n} head{'s' * (n != 1)}", n, got)


def end_dummies_check(cell, expected: bool = True) -> dict:
    """H §8.2.3, Figs 8.3-8.4 (rule R9): a dummy unit (D) at both ends of the row, none inside,
    every body centre on one pitch, so each end unit sees the array's spacing on both sides."""
    xs = sorted((x, k) for k, pts in centres(cell, BODY).items() for x, _ in pts)
    seq = "".join(k for _, k in xs)
    steps = sorted({int(b - a) for (a, _), (b, _) in zip(xs, xs[1:])})
    ok = seq[0] == seq[-1] == "D" and "D" not in seq[1:-1] and len(steps) == 1
    return check("a dummy at both ends, at the unit pitch", expected, ok, f"row {seq}, pitch {steps} nm")


def body_rects(cell) -> dict[str, list]:
    """unit name -> its body between the heads in the top frame: the polyres marker less the
    unit's own li1 heads (which reach 145 nm into it, and carry the head's own met1 track)."""
    out = {}
    for u in cell.insts:
        if u.name.startswith("unit."):
            heads_ = [r for _, r in drawn(cell, u.name, layer="li1")]
            out[u.name] = region.subtract([r for _, r in drawn(cell, u.name, layer="polyres")], heads_)
    return out


def cover(cell, layers, names=None) -> dict[str, int]:
    """unit name -> area of the drawn `layers` (shape `names` only, when given) over its body, nm²."""
    over = [r for r in flatten(cell) if r["layer"] in layers and (names is None or r["name"] in names)]
    return {n: region.area(region.intersect(over, b)) if over else 0 for n, b in body_rects(cell).items()}


def folded_out_check(cell) -> dict:
    """H §8.2.6 Fig 8.12B (rules R20-R21): no metal over any body between its heads; jumpers run
    over the heads only."""
    got = cover(cell, ("met1", "met2", "met3", "met4"))
    return check("no metal over any resistor body (jumpers folded out)", 0, max(got.values()),
                 f"largest metal-over-body area {max(got.values())} nm² of {len(got)} bodies, between the heads' li1")


def directions(cell, start: str) -> list[int]:
    """The series chain from net `start`, unit by unit through the drawn heads: +1 for a unit the
    current enters at its top head, -1 for one it enters at its bottom head."""
    h = heads(cell)
    seen, out, net = set(), [], start
    for _ in range(len(h)):
        nxt = [(c, e) for (c, e), v in sorted(h.items()) if v == net and c not in seen]
        if not nxt:
            break
        c, e = nxt[0]
        seen.add(c)
        out.append(1 if e == "t" else -1)
        net = h[c, "b" if e == "t" else "t"]
    return out


def thermo_check(cell, start: str, expected: bool = True) -> dict:
    """H §8.2.11 eq 8.34, Fig 8.22: a head-to-head temperature difference gives each segment a
    thermoelectric EMF S·ΔT in its direction of traversal; they cancel only for an even count
    traversed half each way (Σ direction = 0)."""
    d = directions(cell, start)
    return check("thermoelectric EMFs cancel: Σ signed traversal = 0", expected, sum(d) == 0 and len(d) % 2 == 0,
                 f"traversal from {start} (+1 top head first): {d}, Σ = {sum(d)}")


# ----------------------------------------------------------------- cases

MATCHED_W = 690 * nm   # the PDK's 0.69 µm bin, twice the 0.35 µm minimum (H §8.3.1 R4: matched R wider than minimum)


def _build(lib, pdk, blk):
    return lib.layout(blk), res_reference(blk, pdk), None


ABBA = (("hi", ((0, "t"),)), ("a", ((0, "b"), (3, "b"))), ("mid", ((3, "t"), (1, "t"))), ("bx", ((1, "b"), (2, "b"))),
        ("lo", ((2, "t"),)))
DIVIDER = Divider(("DABBAD",), dummied(ABBA, 4), w=MATCHED_W)


def resistor_common_centroid(lib, pdk):
    return _build(lib, pdk, DIVIDER)


def resistor_common_centroid_predicates(cell):
    return [count_check(cell, BODY, {"A": 2, "B": 2, "D": 2}), moments_check(cell, BODY, ["A", "B"], 1, True),
            wiring_check(cell, DIVIDER), units_check(cell, 690), end_dummies_check(cell), folded_out_check(cell)]


BARE = BareDivider(("ABBA",), ABBA, w=MATCHED_W)


def resistor_no_end_dummies(lib, pdk):
    return _build(lib, pdk, BARE)


def resistor_no_end_dummies_predicates(cell):
    return [count_check(cell, BODY, {"A": 2, "B": 2}), moments_check(cell, BODY, ["A", "B"], 1, True),
            wiring_check(cell, BARE), end_dummies_check(cell, expected=False)]


STRAIGHT = Single(("R",), (("r0", ((0, "t"),)), ("r1", ((0, "b"),))))


def resistor_straight(lib, pdk):
    return _build(lib, pdk, STRAIGHT)


def resistor_straight_predicates(cell):
    u = next(i for i in cell.insts if i.name.startswith("unit."))
    rows = flatten(u.cell)
    poly = next(Rect(*x["box"]) for x in rows if x["layer"] == "poly")
    slots = sorted((Rect(*x["box"]) for x in rows if x["layer"] == "licon1"), key=lambda r: r.b)
    axis = {(s.l + s.r) / 2 for s in slots} | {(poly.l + poly.r) / 2}
    return [units_check(cell),
            check("both head contacts on the strip's centre line", 1, len(axis),
                  f"x centres {sorted(axis)} nm; contacts at y {[(s.b, s.t) for s in slots]}"),
            wiring_check(cell, STRAIGHT)]


SERPENTINE = Single(("RRRR",), (("r0", ((0, "t"),)), ("x1", ((0, "b"), (1, "b"))), ("x2", ((1, "t"), (2, "t"))),
                                ("x3", ((2, "b"), (3, "b"))), ("r1", ((3, "t"),))))


def resistor_serpentine(lib, pdk):
    return _build(lib, pdk, SERPENTINE)


def resistor_serpentine_predicates(cell):
    total = sum(l for us in bodies(cell).values() for _, l in us)
    h = heads(cell)
    ends = sorted(e for (_, e), n in h.items() if n in ("r0", "r1"))
    return [units_check(cell), wiring_check(cell, SERPENTINE),
            check("series body length = 4 × unit, nm", 4 * 4000, total, "R = 4 × R_unit (equal w)"),
            *(degree_check(cell, n, 2) for n in ("x1", "x2", "x3")),
            thermo_check(cell, "r0"),
            check("both terminals on one head row (H Fig 8.23B: contacts close together)", ["t", "t"], ends)]


ADDITIVE = Single(("RRRR",), (("r0", ((0, "t"),)), ("x1", ((0, "b"), (1, "t"))), ("x2", ((1, "b"), (2, "t"))),
                              ("x3", ((2, "b"), (3, "t"))), ("r1", ((3, "b"),))))


def resistor_thermoelectric_additive(lib, pdk):
    return _build(lib, pdk, ADDITIVE)


def resistor_thermoelectric_additive_predicates(cell):
    total = sum(l for us in bodies(cell).values() for _, l in us)
    return [units_check(cell), wiring_check(cell, ADDITIVE),
            check("series body length = 4 × unit, nm", 4 * 4000, total, "the same R as the serpentine"),
            thermo_check(cell, "r0", expected=False)]


SERIES_RATIO = SeriesRatio(("DABAD",), dummied((
    ("ain", ((0, "t"),)), ("x", ((0, "b"), (2, "b"))), ("aout", ((2, "t"),)), ("bin", ((1, "t"),)),
    ("bout", ((1, "b"),))), 3), w=MATCHED_W)


def resistor_series_ratio(lib, pdk):
    return _build(lib, pdk, SERIES_RATIO)


def resistor_series_ratio_predicates(cell):
    return [count_check(cell, BODY, {"A": 2, "B": 1, "D": 2}), moments_check(cell, BODY, ["A", "B"], 1, True),
            units_check(cell, 690), wiring_check(cell, SERIES_RATIO), end_dummies_check(cell),
            degree_check(cell, "x", 2), degree_check(cell, "bin", 1), degree_check(cell, "bout", 1)]


STRING = TapString(("DRRRRD",), dummied((
    ("t0", ((0, "t"),)), ("t1", ((0, "b"), (1, "b"))), ("t2", ((1, "t"), (2, "t"))), ("t3", ((2, "b"), (3, "b"))),
    ("t4", ((3, "t"),))), 4), w=MATCHED_W)


def resistor_string(lib, pdk):
    return _build(lib, pdk, STRING)


def resistor_string_predicates(cell):
    return [count_check(cell, BODY, {"R": 4, "D": 2}), units_check(cell, 690), wiring_check(cell, STRING),
            end_dummies_check(cell),
            degree_check(cell, "t0", 1), degree_check(cell, "t2", 2), degree_check(cell, "t4", 1)]


# Columns 1..9: shunt N0-X0, X0-VREF, series N0-N1, shunt N1-X1, X1-VREF, series N1-N2, shunt N2-X2, X2-VREF,
# series N2-N3; columns 0 and 10 are the end dummies.
LADDER = Ladder(("DHHSHHSHHSD",), dummied((
    ("N0", ((0, "t"), (2, "t"))), ("X0", ((0, "b"), (1, "b"))), ("N1", ((2, "b"), (3, "b"), (5, "b"))),
    ("X1", ((3, "t"), (4, "t"))), ("N2", ((5, "t"), (6, "t"), (8, "t"))), ("X2", ((6, "b"), (7, "b"))),
    ("N3", ((8, "b"),)), ("VREF", ((1, "t"), (4, "b"), (7, "t")))), 9), w=MATCHED_W)


def r2r_ladder(lib, pdk):
    return _build(lib, pdk, LADDER)


def r2r_ladder_predicates(cell):
    h = heads(cell)
    edges = sorted(tuple(sorted((h[c, "t"], h[c, "b"]))) for c in range(1, 10))
    want = sorted([("N0", "N1"), ("N1", "N2"), ("N2", "N3")] + [tuple(sorted((f"N{i}", f"X{i}"))) for i in range(3)]
                  + [tuple(sorted((f"X{i}", "VREF"))) for i in range(3)])
    return [count_check(cell, BODY, {"S": 3, "H": 6, "D": 2}), units_check(cell, 690), wiring_check(cell, LADDER),
            check("resistor edges (head nets of each unit)", want, edges, "3 series R, three 2R shunts to VREF"),
            end_dummies_check(cell), degree_check(cell, "VREF", 3)]


# Faraday shield: the dummied divider on 10 µm units, so the lead runs well inside the shield.
SHIELDED = ShieldedDivider(("DABBAD",), dummied(ABBA, 4), w=MATCHED_W, l=10 * um)


def resistor_faraday_shield(lib, pdk):
    return _build(lib, pdk, SHIELDED)


def resistor_unshielded_crossing(lib, pdk):
    return _build(lib, pdk, ShieldedDivider(("DABBAD",), dummied(ABBA, 4), w=MATCHED_W, l=10 * um, shield=False))


def crossing_check(cell, expected: bool = True) -> dict:
    """The lead crosses a body only where the shield lies between them (H §8.2.10)."""
    rows = flatten(cell)
    agg = [r for r in rows if r["name"] == "agg.m2"]
    shield = [r for r in rows if r["name"] == "shield"]
    bare = {n: region.area(region.subtract(region.intersect(agg, b), shield)) for n, b in body_rects(cell).items()}
    crossed = sum(region.area(region.intersect(agg, b)) > 0 for b in body_rects(cell).values())
    return check("the lead crosses no body without the shield between them", expected, max(bare.values()) == 0,
                 f"lead over {crossed} bodies; largest unshielded lead-over-body area {max(bare.values())} nm²")


def resistor_faraday_shield_predicates(cell):
    rows = flatten(cell)
    shield = Rect(*next(r["box"] for r in rows if r["name"] == "shield"))
    lead = cell.bundle["agg"].bbox
    body = body_rects(cell)
    outer = bound([s.geom for b in body.values() for s in b])
    got = cover(cell, ("met1",), {"shield"})
    frac = {n: F(got[n], region.area(b)) for n, b in body.items()}
    past = min(outer.l - shield.l, shield.r - outer.r)
    inside = min(lead.b - shield.b, shield.t - lead.t)
    return [wiring_check(cell, SHIELDED), units_check(cell, 690, 10000), end_dummies_check(cell),
            crossing_check(cell),
            check("every body under the same shield area", 1, len(set(got.values())),
                  f"cover {min(frac.values()) * 100:.1f} % of each body between its heads (the rest: the met1.3a "
                  "clearance to the head tracks)"),
            check("shield ≥ 2 µm past the outer bodies; lead ≥ 2 µm inside the shield's edges", True,
                  past >= 2000 and inside >= 2000, f"shield past bodies {past} nm, lead to shield edge {inside} nm"),
            check("shield tied with the dummies (dum)", ["dum"], component_nets(cell, ["shield"]))]


def resistor_unshielded_crossing_predicates(cell):
    return [end_dummies_check(cell), crossing_check(cell, expected=False)]


# Non-integer ratio 200 k : 146 k (H Fig 8.19's pair): N_A = 11, N_B = round(11 × 146/200) = 8 segments
# (eq 8.28), each resistor its own segment length so the segment resistances agree to 0.4 %.
NONINT_PATTERN = "ABABABAABABAABABABA"   # palindromic: A and B centred on the middle unit
NONINT = SeriesRatio(("D" + NONINT_PATTERN + "D",),
                     dummied(chains(NONINT_PATTERN, {"A": ("ain", "aout"), "B": ("bin", "bout")}), 19),
                     w=MATCHED_W, l=8 * um, lengths=(("B", 8030 * nm),))


def resistor_noninteger_ratio(lib, pdk):
    return _build(lib, pdk, NONINT)


def resistor_noninteger_ratio_predicates(cell):
    sq = {k: sum(F(l, w) for w, l in us) for k, us in bodies(cell).items()}
    n = {k: len(us) for k, us in bodies(cell).items()}
    s = abs(1 - n["B"] * sq["A"] / (n["A"] * sq["B"]))
    seg = {na: round(F(na * 146, 200)) for na in range(1, 12)}       # eq 8.28's N_B for each N_A
    best = min((na for na in seg if seg[na]), key=lambda na: abs(1 - F(seg[na] * 200, na * 146)))
    return [count_check(cell, BODY, {"A": 11, "B": 8, "D": 2}), wiring_check(cell, NONINT), end_dummies_check(cell),
            moments_check(cell, BODY, ["A", "B"], 1, True),
            check("drawn body squares R_A : R_B = 200 : 146", F(200, 146), sq["A"] / sq["B"],
                  f"A {n['A']} × 8.00 µm, B {n['B']} × 8.03 µm, w 0.69 µm"),
            check("N_B = round(N_A · R_B / R_A) (H eq 8.28)", round(F(n["A"] * 146, 200)), n["B"]),
            check("head sensitivity S = |1 − N_B·R_A / (N_A·R_B)| least at N_A = 11 (N_A ≤ 11)", 11, best,
                  f"S = {float(s) * 100:.3f} %: the ratio's fractional error per head resistance, in segment "
                  f"resistances (H eqs 8.27, App D)"),
            check("both ends of a longer unit moved out equally (one axis, H Fig 8.18)", 1,
                  len({r.t + r.b for _, r in (drawn(cell, u.name, layer="polyres")[0] for u in cell.insts
                                              if u.name.startswith("unit."))}), "body centres on one horizontal line")]


# ----------------------------------------------------------------- Kelvin

@block(io=Io(fhi=InOut, shi=InOut, flo=InOut, slo=InOut, b=InOut))
class Kelvin:
    """One resistor with separate force (f*) and sense (s*) leads: on each head the force lead leaves
    west on its own met1 track and the sense lead east on another; they meet only in the head (li1)."""
    w: Length = 350 * nm
    l: Length = 4 * um
    lead: Length = 3 * um


@layout(Kelvin, SKY130)
def kelvin_layout(self: Kelvin, cell):
    u = cell.instance(cell.lib.layout(PrecisionResistorCell(self.w, self.l, "vert")), "unit.R.0.0")
    out = {}
    for (force, sense), port in ((("fhi", "shi"), u.ports.p), (("flo", "slo"), u.ports.n)):
        ys = _tracks(port)
        for name, y, leg in ((force, ys[0], W(port.cx - self.lead)), (sense, ys[-1], E(port.cx + self.lead))):
            cell.via(f"{name}.mcon", at=Point(port.cx, y), lo="li1", hi="met1", spec=MCON, size=MCON.cut)
            out[name] = cell.route(f"{name}.m1", at=Point(port.cx, y), legs=[leg], layer="met1",
                                   width=M1_LINE * nm, net=name)
    tap = body_tap(cell, u)
    cell.solve()
    return Bundle(b=tap.io.vnb, **{n: r.shape for n, r in out.items()})


def kelvin_sense(lib, pdk):
    """Force and sense are one node per terminal with two leads, so each terminal is one LVS pin
    labelled on both leads (Netgen reads four pins on two nodes as shorted pins, not as Kelvin)."""
    cell = lib.layout(Kelvin())
    io = cell.bundle
    pins = {"hi": [io.fhi, io.shi], "lo": [io.flo, io.slo], "b": [io.b]}
    return cell, reference(pdk, ("hi", "lo", "b"), [resistor(("hi", "lo", "b"), 0.35, 4.0)]), pins


def kelvin_sense_predicates(cell):
    leads = ["fhi.m1", "shi.m1", "flo.m1", "slo.m1"]
    metal = [c for c in connect.extract(cell, [x for x in connect.SKY130 if x[2] != "mcon"])["components"]
             if set(leads) & set(c["shapes"])]
    full = nets_of(cell, leads)
    return [check("force and sense leads share no metal (mcon cut away)", 4, len(metal),
                  "components holding the four met1 leads, without li1-met1 contacts"),
            check("each force/sense pair meets in its head", [["fhi", "shi"], ["fhi", "shi"], ["flo", "slo"],
                                                               ["flo", "slo"]], [sorted(full[n]) for n in leads])]


REAL = {
    "resistor-common-centroid": {
        "title": "ABBA divide-by-two from xhigh_po units, end dummies",
        "about": "Four PrecisionResistorCell(0.69 µm, 4 µm) units (xhigh_po, vertical, li1 heads) in one row, ABBA "
                 "between end dummies (DABBAD): hi → A → A → mid → B → B → lo, so R_A = R_B and mid = hi/2. Units are "
                 "0.69 µm wide, twice the 0.35 µm minimum (H §8.3.1 R4). End dummies D at the unit pitch, same body, "
                 "both heads on `dum` (tie it to the analog ground), as Hastings §8.2.3 Figs 8.3B-8.4 and rule R9 ask "
                 "for matched resistors: the outer units of an array otherwise etch narrower. Every connection is a "
                 "met1 track across a row of heads with a cuts-only mcon on each head it joins; tracks are shared "
                 "where nets do not overlap, and no metal crosses a body (folded-out jumpers, H §8.2.6 Fig 8.12B). The"
                 " body terminal b is pinned on a p-tap west of the row (the substrate).",
        "build": resistor_common_centroid,
        "show": ("Divider", "dummied", "res_row_layout", "resistor_common_centroid"),
        "expect": CLEAN,
        "predicates": resistor_common_centroid_predicates,
    },
    "resistor-no-end-dummies": {
        "title": "ABBA divider without end dummies (expected negative)",
        "about": "The resistor-common-centroid divider without its end dummies: four PrecisionResistorCell(0.69 µm, 4 "
                 "µm) units, ABBA. DRC and LVS are clean and the centroids coincide, but the outer A units face open "
                 "field on one side and etch narrower than the inner B units (H §8.2.3 Fig 8.4, rule R9): the dummy "
                 "check fails, the case's point.",
        "build": resistor_no_end_dummies,
        "show": ("BareDivider", "res_row_layout", "resistor_no_end_dummies"),
        "expect": CLEAN,
        "predicates": resistor_no_end_dummies_predicates,
    },
    "resistor-straight": {
        "title": "One xhigh_po resistor",
        "about": "One PrecisionResistorCell(0.35 µm, 4 µm) unit (xhigh_po, vertical, li1 heads), its heads (slotted "
                 "licon under li1) strapped to met1 pins r0 and r1. Magic extracts w and l, which LVS compares with w "
                 "= 0.35, l = 4; the predicate measures the polyres body and the head contacts' alignment on the "
                 "strip.",
        "build": resistor_straight,
        "show": ("Single", "res_row_layout", "resistor_straight"),
        "expect": {"drc": {"fails": ["rpm.1"]}, "lvs": "match"},
        "predicates": resistor_straight_predicates,
    },
    "resistor-serpentine": {
        "title": "Four-unit serpentine resistor",
        "about": "Four PrecisionResistorCell(0.35 µm, 4 µm) units (xhigh_po, vertical, li1 heads) joined at alternate "
                 "heads (bottom, top, bottom) into one series chain r0 → r1: the serpentine is unit strips plus metal "
                 "turns, not a bent poly path, so every unit extracts as the same w × l. Netgen merges series units (l"
                 " adds), so LVS checks the 16 µm total; the unit count is the predicates'. The current crosses two "
                 "units top to bottom and two bottom to top, so the head thermoelectric EMFs cancel (H §8.2.7 eq "
                 "8.34, Fig 8.22B), and both terminals sit on the top head row, close together (Fig 8.23B). Every "
                 "connection is a met1 track across a row of heads with a cuts-only mcon on each head it joins; tracks"
                 " are shared where nets do not overlap.",
        "build": resistor_serpentine,
        "show": ("Single", "res_row_layout", "resistor_serpentine", "directions"),
        "expect": CLEAN,
        "predicates": resistor_serpentine_predicates,
    },
    "resistor-thermoelectric-additive": {
        "title": "Series units wired so thermoelectric EMFs add (expected negative)",
        "about": "The resistor-serpentine units (four PrecisionResistorCell(0.35 µm, 4 µm), same R) wired as Hastings "
                 "Fig 8.22A: every unit is entered at its top head, each bottom head returning to the next top head on"
                 " a met2 jump past the row. A temperature difference between the head rows gives each unit an EMF "
                 "S·ΔT (eq 8.34) in the same direction, so they add four times instead of cancelling. DRC and LVS are "
                 "clean (the same netlist as the serpentine); the signed-traversal check fails, the case's point.",
        "build": resistor_thermoelectric_additive,
        "show": ("Single", "res_row_layout", "resistor_thermoelectric_additive", "directions"),
        "expect": CLEAN,
        "predicates": resistor_thermoelectric_additive_predicates,
    },
    "resistor-series-ratio": {
        "title": "2:1 from three identical units, ABA, end dummies",
        "about": "Three PrecisionResistorCell(0.69 µm, 4 µm) units (xhigh_po, vertical, li1 heads), ABA between end "
                 "dummies: the two A units in series through net x (R_A = 2R), B alone (R_B = R); A and B share a "
                 "centroid. Ratios come from identical units, never a scaled strip (H §8.3.1 R2, R5). Netgen merges "
                 "series units, so LVS would also pass one 8 µm strip for A: the 2-unit chain is the predicates' (unit"
                 " count, x joins exactly two heads). Units are 0.69 µm wide, twice the 0.35 µm minimum (H §8.3.1 R4)."
                 " End dummies D at the unit pitch, same body, both heads on `dum` (tie it to the analog ground): H "
                 "§8.2.3 Figs 8.3B-8.4, rule R9. Every connection is a met1 track across a row of heads with a "
                 "cuts-only mcon on each head it joins; tracks are shared where nets do not overlap.",
        "build": resistor_series_ratio,
        "show": ("SeriesRatio", "dummied", "res_row_layout", "resistor_series_ratio"),
        "expect": CLEAN,
        "predicates": resistor_series_ratio_predicates,
    },
    "resistor-string": {
        "title": "Four-unit resistor string with taps, end dummies",
        "about": "Four PrecisionResistorCell(0.69 µm, 4 µm) units (xhigh_po, vertical, li1 heads) in series between "
                 "end dummies, every node a pin: t0 → t1 → t2 → t3 → t4. The taps are ratios of the string, so it is "
                 "laid out as a matched array. Units are 0.69 µm wide, twice the 0.35 µm minimum (H §8.3.1 R4). End "
                 "dummies D at the unit pitch, same body, both heads on `dum` (tie it to the analog ground): H §8.2.3 "
                 "Figs 8.3B-8.4, rule R9. Every connection is a met1 track across a row of heads with a cuts-only mcon"
                 " on each head it joins; tracks are shared where nets do not overlap.",
        "build": resistor_string,
        "show": ("TapString", "dummied", "res_row_layout", "resistor_string"),
        "expect": CLEAN,
        "predicates": resistor_string_predicates,
    },
    "r2r-ladder": {
        "title": "R-2R ladder from nine identical units, end dummies",
        "about": "Nine PrecisionResistorCell(0.69 µm, 4 µm) units (xhigh_po, vertical, li1 heads) in one row between "
                 "end dummies, the atlas ladder: series R from N0 to N1 to N2 to N3 and a 2R shunt (two units through "
                 "X0..X2) from each of N0..N2 to VREF. VREF and dum land on both head rows, so their met1 tracks run "
                 "past the row and join on met2. Units are 0.69 µm wide, twice the 0.35 µm minimum (H §8.3.1 R4). End "
                 "dummies D at the unit pitch, same body, both heads on `dum` (tie it to the analog ground): H §8.2.3 "
                 "Figs 8.3B-8.4, rule R9. Every connection is a met1 track across a row of heads with a cuts-only mcon"
                 " on each head it joins; tracks are shared where nets do not overlap.",
        "build": r2r_ladder,
        "show": ("Ladder", "dummied", "res_row_layout", "r2r_ladder"),
        "expect": CLEAN,
        "predicates": r2r_ladder_predicates,
    },
    "resistor-faraday-shield": {
        "title": "Faraday shield between a resistor array and a crossing lead",
        "about": "The dummied ABBA divider on PrecisionResistorCell(0.69 µm, 10 µm) units under a met1 shield that "
                 "covers every body between the head tracks and runs 3 µm past the outer heads; a met2 lead agg "
                 "crosses all six bodies over it, at least 2 µm inside the shield's edges. Shield and dummies are one "
                 "net, dum, through a via1 onto dum's met2 jump (Hastings §8.2.9 Fig 8.30: shield and dummies to the "
                 "reference node; the overhang intercepts the lead's fringe field; rules R20-R21). Hastings splits the"
                 " shield per segment when the poly is very high-sheet or the array spans several volts; a common "
                 "shield is the Fig 8.30 form. The unshielded body length is the part under each unit's own head li1 "
                 "and in the shield's 0.28 µm wide-metal clearance (met1.3a) to the head tracks, the same for every "
                 "unit.",
        "build": resistor_faraday_shield,
        "show": ("ShieldedDivider", "shielded_divider_layout", "wire_row", "resistor_faraday_shield"),
        "expect": CLEAN,
        "predicates": resistor_faraday_shield_predicates,
    },
    "resistor-unshielded-crossing": {
        "title": "A lead across a resistor array without a shield (expected negative)",
        "about": "resistor-faraday-shield without the shield: the met2 lead agg runs straight over the six "
                 "PrecisionResistorCell(0.69 µm, 10 µm) bodies. DRC and LVS are clean, but the lead modulates and "
                 "couples into every segment it crosses (H §8.2.9; rule R21: no leads over matched resistors unless a"
                 " shield lies between): the crossing check fails, the case's point.",
        "build": resistor_unshielded_crossing,
        "show": ("ShieldedDivider", "shielded_divider_layout", "resistor_unshielded_crossing"),
        "expect": CLEAN,
        "predicates": resistor_unshielded_crossing_predicates,
    },
    "resistor-noninteger-ratio": {
        "title": "Non-integer ratio 200 k : 146 k from per-resistor segment lengths",
        "about": "Hastings' non-integer pair (§8.2.7, Figs 8.18-8.19): R_A : R_B = 200 : 146 from N_A = 11 and N_B = "
                 "round(11 · 146/200) = 8 series segments (eq 8.28), A segments PrecisionResistorCell(0.69 µm, 8 µm) "
                 "and B segments 8.03 µm, so both resistors' segments differ by 0.4 % and the heads' resistance, which"
                 " does not scale with length, moves the ratio by only S = 0.37 % of a head-to-segment ratio (eqs "
                 "8.27-8.28, App D; the least S for N_A ≤ 11). Each B unit is centred on the row's axis, both heads "
                 "moved out 15 nm (Fig 8.18); the coded layers (urpm, psdm, npc) of neighbours merge, so no embedded "
                 "dummies are needed. The interdigitation ABABABAABABAABABABA is a palindrome, so the centroids "
                 "coincide; end dummies on dum (Fig 8.3B). Each chain joins alternate heads on met1 tracks; LVS checks"
                 " the summed l per resistor (88 µm, 64.24 µm), the predicates the units.",
        "build": resistor_noninteger_ratio,
        "show": ("SeriesRatio", "chains", "dummied", "_place_row", "resistor_noninteger_ratio"),
        "expect": {"drc": {"fails": ["rpm.1"]}, "lvs": "match"},
        "predicates": resistor_noninteger_ratio_predicates,
    },
    "kelvin-sense": {
        "title": "Four-terminal Kelvin resistor",
        "about": "One xhigh_po resistor (0.35 µm × 4 µm). On each head the force lead (fhi, flo) leaves west on the "
                 "lowest met1 track and the sense lead (shi, slo) east on the highest, each through its own mcon: the "
                 "leads share no metal and meet only in the head's li1, so no force current flows in a sense lead. In "
                 "LVS each terminal is one pin (hi, lo) labelled on both of its leads: they are one node, and Netgen "
                 "reads four pins on two nodes as shorted pins.",
        "build": kelvin_sense,
        "show": ("Kelvin", "kelvin_layout", "kelvin_sense"),
        "expect": {"drc": {"fails": ["rpm.1"]}, "lvs": "match"},
        "predicates": kelvin_sense_predicates,
    },
}


# ------------------------------------------------------ bent serpentine
# Hastings 3e §6.2 Fig 6.3A eq 6.9: a serpentine with square turns; each corner adds about
# 0.56 square (eq 6.10: 0.5587), "a corner counts half a square" in practice. Fig 8.7B: equal
# turn spacing.

BENT = SerpentineResistorCell(350 * nm, 10 * um, 3, 350 * nm)   # turn spacing = width, as Fig 6.3B assumes
CORNER = 0.5587          # squares per square corner, Hastings eq 6.10


@block(io=Io(r0=InOut, r1=InOut, b=InOut))
class BentResistor:
    """One bent xhigh_po (SerpentineResistorCell) between r0 and r1; its body terminal b on a p-tap's li1."""
    r: SerpentineResistorCell = BENT


@layout(BentResistor, SKY130)
def bent_resistor_layout(self: BentResistor, cell):
    r = cell.generate(self.r, "unit.R.0.0")
    tap = cell.generate(PtapTile(1, 1), "btap").free()
    cell.require(Point(tap.cx, tap.cy) == Point(r.left - 2 * um, r.ports.p.cy))
    cell.solve()
    return Bundle(r0=r.io.p, r1=r.io.n, b=tap.io.vnb)


def resistor_bent_serpentine(lib, pdk):
    blk = BentResistor()
    ref = reference(pdk, ("r0", "r1", "b"), [resistor(("r0", "r1", "b"), blk.r.width.int() / 1000, blk.r.magic_l() / 1000)])
    return lib.layout(blk), ref, None


def resistor_bent_serpentine_predicates(cell):
    r = BENT
    w, length, space, links = r.width.int(), r.length.int(), r.space.int(), r.legs - 1
    legs = sorted((b for _, b in drawn(cell, "unit.R.0.0", layer="poly") if b.t - b.b == w and b.r - b.l >= length),
                  key=lambda b: b.b)
    gaps = [b.b - a.t for a, b in zip(legs, legs[1:])]
    body = [b for _, b in drawn(cell, "unit.R.0.0", layer="polyres")]
    hastings = (r.legs * length + links * space) / w + 2 * links * CORNER
    magic = r.magic_l() / w
    return [check("equal turn spacing between the legs (Fig 8.7B)", [space] * links, gaps, "nm, drawn poly legs"),
            check("one body: the polyres pieces form one polygon", 1, len(region.native("union", body)["polygons"])),
            check("Magic's squares (corner = 1/2, the l LVS compares) within 1 % of Hastings eq 6.9 (corner 0.5587)",
                  True, abs(magic - hastings) / hastings < 0.01,
                  f"Magic l = {r.magic_l()} nm = {magic:.3f} □; eq 6.9: {hastings:.3f} □ ({2 * links} corners)")]


REAL["resistor-bent-serpentine"] = {
    "title": "Bent serpentine xhigh_po",
    "about": "Hastings 3e §6.2 Fig 6.3A and eq 6.9: one xhigh_po body (SerpentineResistorCell, 0.35 µm wide) "
             "folded into three 10 µm legs joined by two square turns, turn spacing equal to the width (as Fig 6.3B "
             "assumes) and equal throughout (Fig 8.7B); slotted heads at both ends as PrecisionResistorCell; body "
             "terminal on a p-tap. Magic extracts one res_xhigh_po of w = 0.35 µm and l = legs + per turn its spacing "
             "and two corner squares at half a square each, Hastings' \"a corner counts half a square\"; LVS "
             "compares that l, and the predicate puts it within 1 % of eq 6.9 with 0.5587 squares per corner.",
    "build": resistor_bent_serpentine,
    "show": ("BentResistor", "bent_resistor_layout", "resistor_bent_serpentine"),
    "expect": {"drc": {"fails": ["rpm.1"]}, "lvs": "match"},
    "predicates": resistor_bent_serpentine_predicates,
}
