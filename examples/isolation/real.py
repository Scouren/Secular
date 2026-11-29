"""Isolation on real SKY130: guard rings, wells, tap coverage, thermal placement and die-boundary rings.

    cell = lib.layout(GuardedPair())   # the matching/real.py DABBAD pair (Hastings-sized), ring around it

The ring predicates are measured on the drawn tap (rla.region) and through
the licon cuts (rla.connect); LVS sees the ring as the transistors' bulk.
"""
import re
import shutil
import tempfile

from rla import (Bundle, In, InOut, Io, Length, Point, Polygon, mid, Rect, Shape, Span, block, flatten, layout, nm,
                 region, um, vec)
from rla import verify as V
from rla.sky130 import RIGHT, SKY130, IsoNmosTile, NmosTile, PmosTile, PtapTile, seal_ring

from matched import even_straps, mosp, pair_l, pair_ref, practice_checks
from real_common import (CLEAN, GATE, LICON, LICON_ENCL, LI_ENCL, NFET, NWELL_DEPTH, P_IN_NWELL, PDIFF_NWELL, PFET, SDM,
                         TAP_W, UNIT_GAP as GAP, bound, centres, check, component_nets, cuts, drc, joined_check, mos,
                         pins_only, rects, reference, ring_checks, scratch, strap_mos, tap_ring, unit_array, with_tools)


PAIR_ROWS = ("DABBAD",)
PAIR_L = pair_l(2, 1000)       # 2.9 µm: 5.8 µm² of gate per device (Hastings Table 13.4, minimal class)
PAIR_NETS = {"A": ("ga", "da"), "B": ("gb", "db"), "D": ("s", "s")}


@block(io=Io(da=InOut, db=InOut, ga=In, gb=In, s=InOut, VSS=InOut))
class GuardedPair:
    """A common-centroid NMOS pair (A, B, dummies D) in a p-tap ring; the ring is the bulk, VSS."""
    rows: tuple = PAIR_ROWS
    clearance: Length = 500 * nm   # array bbox (nsdm) to the tap ring
    w: Length = 1 * um
    l: Length = PAIR_L


@layout(GuardedPair, SKY130)
def guarded_pair_layout(self: GuardedPair, cell):
    m1 = _matched_pair(cell, self.rows, self.w, self.l)
    ring = tap_ring(cell, "guard", cell.bbox, clearance=self.clearance, net="VSS")
    return Bundle(**{n: r.shape for n, r in m1.items()}, VSS=ring.S.member)


def _matched_pair(cell, rows, w, l) -> dict:
    """The matching pair as Hastings §13.3 sizes it (examples/matched.py): unit NMOS of length `l`
    on `rows`, end dummies on s, every met1 strap run across the row. Solved; net -> Route."""
    units = unit_array(cell, NmosTile(w, 1, RIGHT, l), list(rows), gap=GAP, centroid=True)
    m1 = strap_mos(cell, units, {k: PAIR_NETS[k] for k in units})
    cell.solve()
    even_straps(cell)
    return m1


def _pair_rows(bulk):
    l, n = PAIR_L.int() / 1000, "".join(PAIR_ROWS).count
    return [(NFET, ("da", "ga", "s", bulk), mosp(1.0, l), n("A")), (NFET, ("db", "gb", "s", bulk), mosp(1.0, l), n("B")),
            (NFET, ("s", "s", "s", bulk), mosp(1.0, l), n("D"))]


def guard_ring(lib, pdk):
    return lib.layout(GuardedPair()), pair_ref(pdk, PAIR_ROWS, 1.0, PAIR_L.int() / 1000, bulk="VSS"), None


def guard_ring_predicates(cell):
    return (ring_checks(cell, "guard", [u for u in cell.insts if u.name.startswith("unit.")])
            + practice_checks(cell, "AB"))


# --------------------------------------------------------------- shared

def _bulk_tap(cell, inst, gap=1 * um):
    """A PtapTile(1, 2) `gap` left of `inst`, bottoms aligned: its li1 is the bulk pin (the
    substrate is pinned on a contacted tap, never on a well shape)."""
    tap = cell.generate(PtapTile(1, 2), f"bulk.{inst.name}").align("to_the_left", inst, -gap)
    return tap.align("bottom", inst, 0).io.vnb


def _mos_pins(inst, d, g, s) -> dict:
    """A one-finger tile's li1 ports by net: sd[0] the source, sd[1] the drain, g[0] the gate."""
    io = inst.io
    return {s: io.sd[0], d: io.sd[1], g: io.g[0]}


# ---------------------------------------------------- double guard ring

@block(io=Io(da=InOut, db=InOut, ga=In, gb=In, s=InOut, VSS=InOut, NW=InOut))
class DoubleGuardedPair:
    """The guard-ring pair in a p-tap ring (VSS, the bulk) inside an n-tap ring in an n-well (NW)."""
    inner: Length = 500 * nm    # array bbox to the p-tap ring
    outer: Length = 600 * nm    # p-tap ring to the n-tap ring: n-well 215 inside it, 385 from the p-tap (diff/tap.11: 130)


@layout(DoubleGuardedPair, SKY130)
def double_guarded_pair_layout(self: DoubleGuardedPair, cell):
    m1 = _matched_pair(cell, PAIR_ROWS, 1 * um, PAIR_L)
    core = cell.bbox
    inner = tap_ring(cell, "guard", core, clearance=self.inner, net="VSS")
    outer = tap_ring(cell, "outer", core.expand(self.inner + TAP_W * nm), clearance=self.outer, net="NW", n=True)
    return Bundle(**{n: r.shape for n, r in m1.items()}, VSS=inner.S.member, NW=outer.S.member)


def double_guard_ring(lib, pdk):
    ref = reference(pdk, ("da", "db", "ga", "gb", "s", "VSS", "NW"), _pair_rows("VSS"))
    return lib.layout(DoubleGuardedPair()), ref, None


def double_guard_ring_predicates(cell):
    units = [u for u in cell.insts if u.name.startswith("unit.")]
    taps = [s for s in cell.shapes if s.name.startswith("outer.tap.")]
    wells = [s for s in cell.shapes if s.name.startswith("outer.nwell.")]
    short = region.area(region.subtract(region.offset(taps, 180 * nm), wells))
    return (ring_checks(cell, "guard", units) + ring_checks(cell, "outer", units)
            + [check("n-tap ring inside its n-well by diff/tap.10 (180 nm)", 0, short, "tap + 180 nm outside the n-well, nm²")]
            + practice_checks(cell, "AB"))


# --------------------------------------------------------- contour ring

def contour_ring(cell, name: str, core: list, *, clearance: int, net: str) -> list[Shape]:
    """A contacted p-tap ring following the outline of `core` (Rects) `clearance` out,
    rla.region offsets with square corners (Magic's grow): tap TAP_W wide, psdm SDM
    past it each side, li1 over the licons; licons along every straight side, held
    clear of the corners. Returns the li1 shapes."""
    def band(lo, width, layer, n):
        shapes = region.subtract(region.offset(core, (lo + width) * nm), region.offset(core, lo * nm))
        return region.draw(cell, f"{name}.{n}", shapes, layer=layer, net=net)
    band(clearance, TAP_W, "tap", "tap")
    band(clearance - SDM, TAP_W + 2 * SDM, "psdm", "psdm")
    li = band(clearance + LICON_ENCL - LI_ENCL, LICON + 2 * LI_ENCL, "li1", "li")
    centre = region.native("offset", core, d=clearance + TAP_W // 2)["polygons"][0][0]
    margin, pitch, h, g = TAP_W // 2 + LICON + LICON // 2, 2 * LICON, LICON // 2, SKY130.grid
    k = 0
    for (x0, y0), (x1, y1) in zip(centre, centre[1:] + centre[:1]):
        span = abs(x1 - x0) + abs(y1 - y0) - 2 * margin
        if span < LICON:
            continue
        n = (span - LICON) // pitch + 1
        first = margin + h + (span - LICON - (n - 1) * pitch) // 2 // g * g
        sx, sy = (x1 > x0) - (x1 < x0), (y1 > y0) - (y1 < y0)
        for i in range(n):
            cx, cy = x0 + sx * (first + i * pitch), y0 + sy * (first + i * pitch)
            cell.draw(Shape("licon1", Rect(cx - h, cy - h, cx + h, cy + h), net=net, name=f"{name}.licon{k}"))
            k += 1
    return li


@block(io=Io(da=InOut, ga=In, sa=InOut, db=InOut, gb=In, s=InOut, VSS=InOut))
class LPair:
    """An L-shaped group: a tall NMOS A (w = 4 µm) left of a row of three 1 µm units of B,
    bottoms aligned, inside a p-tap ring that follows the L (VSS, the bulk)."""
    clearance: int = 500       # nm, devices' outline (tile bboxes) to the ring


@layout(LPair, SKY130)
def l_pair_layout(self: LPair, cell):
    units = unit_array(cell, NmosTile(1 * um, 1, RIGHT), ["BBB"], gap=GAP)
    a = cell.generate(NmosTile(4 * um, 1, RIGHT), "dev.A").free()
    b0 = units["B"][0]
    cell.require(a.right + GAP[0] == b0.left, a.bottom == b0.bottom)
    m1 = strap_mos(cell, units, {"B": ("gb", "db")})
    cell.solve()
    core = [i.bbox for i in cell.insts]
    li = contour_ring(cell, "contour", core, clearance=self.clearance, net="VSS")
    return Bundle(**{n: r.shape for n, r in m1.items()}, **_mos_pins(a, "da", "ga", "sa"), VSS=li[0])


def contour_ring_l_shape(lib, pdk):
    ref = reference(pdk, ("da", "ga", "sa", "db", "gb", "s", "VSS"), [(NFET, ("da", "ga", "sa", "VSS"), mos(4.0), 1),
                                                                      (NFET, ("db", "gb", "s", "VSS"), mos(), 3)])
    return lib.layout(LPair()), ref, None


def contour_ring_l_shape_predicates(cell):
    c, w = LPair().clearance, TAP_W
    core = [i.bbox for i in cell.insts]
    tap = [s for s in cell.shapes if s.name.startswith("contour.tap.")]
    box = bound(core)
    foot, foot_box = region.area(region.offset(core, (c + w) * nm)), region.area([box.expand((c + w) * nm)])
    tap_box = foot_box - region.area([box.expand(c * nm)])
    return [*ring_checks(cell, "contour", cell.insts),
            check("footprint (ring and what it encloses) below the bbox ring's", True, foot < foot_box,
                  f"{foot / 1e6:.3f} µm² vs {foot_box / 1e6:.3f} µm²"),
            check("tap area equals the bbox ring's (same perimeter: the saving is the enclosed notch)", True,
                  region.area(tap) == tap_box, f"{region.area(tap) / 1e6:.3f} µm² vs {tap_box / 1e6:.3f} µm²")]


# ---------------------------------------------------------- deep n-well

@block(io=Io(d=InOut, g=In, s=InOut, b=InOut, w=InOut, VSS=InOut))
class IsolatedNmos:
    """An NMOS in an isolated p-well (IsoNmosTile: deep n-well, n-well ring with its tap `w`),
    and a substrate p-tap (VSS) beside it; `b` is the isolated p-well."""
    gap: Length = 1 * um        # substrate tap to the n-well ring


@layout(IsolatedNmos, SKY130)
def isolated_nmos_layout(self: IsolatedNmos, cell):
    iso = cell.generate(IsoNmosTile(1 * um, 1, RIGHT), "dev.iso")
    tap = cell.generate(PtapTile(1, 2), "subtap").align("to_the_left", iso, -self.gap).align("bottom", iso, 2400 * nm)
    io = iso.io
    return Bundle(**_mos_pins(iso, "d", "g", "s"), b=io.b, w=io.w, VSS=tap.io.vnb)


def deep_nwell_isolation(lib, pdk):
    ref = reference(pdk, ("d", "g", "s", "b", "w", "VSS"), [(NFET, ("d", "g", "s", "b"), mos(), 1)])
    return lib.layout(IsolatedNmos()), ref, None


def deep_nwell_isolation_predicates(cell):
    rows = flatten(cell)
    on = lambda layer: [r for r in rows if r["layer"] == layer]
    dnw, nw, diff = on("dnwell"), on("nwell"), on("diff")
    iso = region.subtract(dnw, nw)
    ring = region.native("union", nw)["polygons"]
    closed = len(ring) == 1 and len(ring[0]) == 2
    held = region.area(region.subtract(diff, [Polygon(ring[0][1])])) if closed else None
    band = region.subtract(region.offset(dnw, 400 * nm), region.offset(dnw, -1030 * nm))
    subtap = [r for r in on("tap") if r["name"].startswith("subtap/")]
    return [check("NMOS diffusion inside the isolated p-well (deep n-well minus n-well)", 0,
                  region.area(region.subtract(diff, iso)), "diffusion outside, nm²"),
            check("n-well ring closed around the device", (True, 0), (closed, held)),
            check("n-well covers the deep n-well edge, 400 nm out and 1030 nm in (nwell.5a/7)", 0,
                  region.area(region.subtract(band, nw)), "uncovered, nm²"),
            check("substrate p-tap outside the deep n-well and its ring", 0,
                  region.area(region.intersect(subtap, region.offset(dnw, 400 * nm))), "overlap, nm²")]


# --------------------------------------------------- substrate tap coverage

LU_REACH = 15000                # LU.2: n-diffusion within 15 µm of a p-tap contact (Magic grows the cut square)


@block(io=Io(d=InOut, g=In, s=InOut, VSS=InOut))
class TappedRow:
    """A 24-finger NMOS switch as one row of 1 µm units, p-taps (VSS, the bulk) at both ends
    and, with `middle`, in the empty site at the centre of the row."""
    middle: bool = True
    units: int = 24


@layout(TappedRow, SKY130)
def tapped_row_layout(self: TappedRow, cell):
    half = "A" * (self.units // 2)
    units = unit_array(cell, NmosTile(1 * um, 1, RIGHT), [half + "." + half], gap=GAP)
    m1 = strap_mos(cell, units, {"A": ("g", "d")})
    cell.solve()
    row = sorted(units["A"], key=lambda u: u.bbox.l)
    sites = [("left", row[0], "to_the_left", -GAP[0]), ("right", row[-1], "to_the_right", GAP[0])]
    taps = [cell.generate(PtapTile(1, 4), f"tap.{k}").align(mode, u, off).align("cy", u) for k, u, mode, off in sites]
    if self.middle:
        a, b = row[len(row) // 2 - 1].bbox, row[len(row) // 2].bbox
        t = cell.generate(PtapTile(1, 4), "tap.middle").align("cy", row[0])
        t.align("left", a, ((b.l - a.r - (t.bbox.r - t.bbox.l)) // 2 + (a.r - a.l)) * nm)
        taps.append(t)
    return Bundle(**{n: r.shape for n, r in m1.items()}, VSS=[t.io.vnb for t in taps])


def substrate_tap_coverage(lib, pdk):
    cell = lib.layout(TappedRow())
    pins = {"d": [cell.bundle.d], "g": [cell.bundle.g], "s": [cell.bundle.s], "VSS": list(cell.bundle.VSS)}
    return cell, reference(pdk, ("d", "g", "s", "VSS"), [(NFET, ("d", "g", "s", "VSS"), mos(), 24)]), pins


def _uncovered(cell) -> int:
    """n-diffusion area farther than LU_REACH (square, as Magic grows) from every p-tap licon."""
    rows = flatten(cell)
    taps = [r for r in rows if r["layer"] == "tap"]
    cuts = region.intersect([r for r in rows if r["layer"] == "licon1"], taps)
    ndiff = [r for r in rows if r["layer"] == "diff"]
    return region.area(region.subtract(ndiff, region.offset(cuts, LU_REACH * nm)))


def substrate_tap_coverage_predicates(cell):
    from rla import Library
    bare = Library(SKY130).layout(TappedRow(middle=False))
    out = [check("every n-diffusion within 15 µm of a p-tap licon (LU.2, measured)", 0, _uncovered(cell), "nm² outside"),
           check("without the middle tap: n-diffusion out of reach (expected)", True, _uncovered(bare) > 0,
                 f"{_uncovered(bare)} nm² outside")]
    if (pdk := with_tools()) is None:
        return out
    for label, c, want in (("with the middle tap", cell, 0), ("without it", bare, None)):
        full, _ = drc(c, pdk, style="drc(full)", pins={"VSS": list(c.bundle.VSS)})
        got = full["by_rule"].get("LU.2", 0)
        out.append(check(f"Magic drc(full) LU.2 markers, {label}", True, got == 0 if want == 0 else got > 0,
                         f"{got} LU.2; all: {full['by_rule']}"))
    return out


# ------------------------------------------------------------- thermal

@block(io=Io(da=InOut, ga=In, sa=InOut, db=InOut, gb=In, sb=InOut, dh=InOut, gh=In, sh=InOut, b=InOut))
class HotPair:
    """A matched NMOS pair A, B (w = 1 µm) and a hot output NMOS H (w = 10 µm) on the same
    substrate. "symmetric": A and B either side of H, equally far; "apart": A and B side by
    side, H `distance` (diffusion edge to edge) away."""
    mode: str = "symmetric"
    distance: Length = 10 * um


@layout(HotPair, SKY130)
def hot_pair_layout(self: HotPair, cell):
    tile = NmosTile(1 * um, 1, RIGHT, HOT_PAIR_L)
    h = cell.generate(NmosTile(10 * um, 1, RIGHT), "unit.H.0.1")
    a, b = (cell.generate(tile, f"unit.{k}.0.{i}").free() for k, i in (("A", 0), ("B", 2)))
    cell.require(a.cy == h.cy, b.cy == h.cy)
    if self.mode == "symmetric":
        cell.require(a.right + 2 * um == h.left, mid(a.cx, b.cx) == h.cx)
    else:
        # the tiles' diffusion is 130 nm inside their bbox on each side
        cell.require(b.left == a.right + GAP[0], h.left == b.right + self.distance - 260 * nm)
    cell.solve()
    return Bundle(**_mos_pins(a, "da", "ga", "sa"), **_mos_pins(b, "db", "gb", "sb"), **_mos_pins(h, "dh", "gh", "sh"),
                  b=_bulk_tap(cell, a))


HOT_PAIR_L = pair_l(1, 1000)   # 5.8 µm: one 1 µm finger per device, 5.8 µm² of gate (Hastings Table 13.4)


def _hot_ref(pdk):
    return reference(pdk, ("da", "ga", "sa", "db", "gb", "sb", "dh", "gh", "sh", "b"), [
        (NFET, ("da", "ga", "sa", "b"), mosp(1.0, HOT_PAIR_L.int() / 1000), 1),
        (NFET, ("db", "gb", "sb", "b"), mosp(1.0, HOT_PAIR_L.int() / 1000), 1),
        (NFET, ("dh", "gh", "sh", "b"), mos(10.0), 1)])


def thermal_matching_proxy(lib, pdk):
    return lib.layout(HotPair("symmetric")), _hot_ref(pdk), None


def thermal_matching_proxy_predicates(cell):
    c = centres(cell, GATE)
    (ax, ay), (bx, by), (hx, hy) = c["A"][0], c["B"][0], c["H"][0]
    da, db = (ax - hx) ** 2 + (ay - hy) ** 2, (bx - hx) ** 2 + (by - hy) ** 2
    return [check("A and B channels equally far from H's channel", True, da == db,
                  f"{float(da) ** .5:.0f} nm vs {float(db) ** .5:.0f} nm"),
            check("A and B mirror images about H's channel x, level with each other", True, ax + bx == 2 * hx and ay == by)]


def thermal_isolation(lib, pdk):
    return lib.layout(HotPair("apart")), _hot_ref(pdk), None


def _diff_of(cell, label):
    u = next(i for i in cell.insts if i.name.startswith(f"unit.{label}."))
    return [r.transformed(u.transformation) for r in rects(u.cell, "diff")]


def thermal_isolation_predicates(cell):
    hot = _diff_of(cell, "H")[0]
    pair = [r for k in "AB" for r in _diff_of(cell, k)]
    gap = min(hot.l - p.r for p in pair)
    return [check("pair diffusion to the hot device's, ≥ 10 µm", True, gap >= 10_000, f"{gap} nm"),
            check("hot device to one side of the pair (no pair device nearer the aggressor)", True,
                  all(p.r <= hot.l for p in pair))]


# --------------------------------------------------------------- pads

PAD, PAD_GAP, MARGIN = 40 * um, 20 * um, 10 * um


@block(io=Io(**{f"{s}{i}": InOut for s in "NS" for i in range(4)}))
class PadRow:
    """Four met5 pads along the north and four along the south edge of a die (prBoundary),
    each `MARGIN` inside its edge, placed from the die's corners. No IO cells or pad opening:
    the placement structure only."""
    die_w: Length = 240 * um
    die_h: Length = 200 * um


@layout(PadRow, SKY130)
def pad_row_layout(self: PadRow, cell):
    die = cell.rect("die", self.die_w, self.die_h, layer="prBoundary")
    north = cell.array("north", ["PPPP"], unit=(PAD, PAD), gap=(PAD_GAP, 0 * nm), at=die.ul + vec(MARGIN, -MARGIN - PAD),
                       layer="met5")
    south = cell.array("south", ["PPPP"], unit=(PAD, PAD), gap=(PAD_GAP, 0 * nm), at=die.ll + vec(MARGIN, MARGIN),
                       layer="met5")
    return Bundle(**{f"N{i}": s for i, s in enumerate(north.leaves())}, **{f"S{i}": s for i, s in enumerate(south.leaves())})


def pad_ring(lib, pdk):
    return lib.layout(PadRow()), pins_only(*(f"{s}{i}" for s in "NS" for i in range(4))), None


def pad_ring_predicates(cell):
    die = next(s.bbox for s in cell.shapes if s.layer == "prBoundary")
    pads = {k: v.bbox for k, v in cell.bundle.items()}
    north = [pads[f"N{i}"] for i in range(4)]
    south = [pads[f"S{i}"] for i in range(4)]
    m = MARGIN.int()
    gaps = {b.l - a.r for row in (north, south) for a, b in zip(row, row[1:])}
    return [check("north pads MARGIN below the die's top edge", [m] * 4, [die.t - p.t for p in north]),
            check("south pads MARGIN above the die's bottom edge", [m] * 4, [p.b - die.b for p in south]),
            check("first pads MARGIN from the die's left edge", [m, m], [north[0].l - die.l, south[0].l - die.l]),
            check("one pad pitch (gap ≥ met5.2)", True, len(gaps) == 1 and min(gaps) >= 1600, f"gaps {sorted(gaps)} nm")]


# ------------------------------------------------------------ seal ring

CHIP = 50 * um                 # the chip area the ring encloses (the generator's width and height)
CHIP_AT = 6 * um               # the generator puts the chip area at (6 µm, 6 µm) from the ring's outer corner


@block(io=Io(da=InOut, db=InOut, ga=In, gb=In, s=InOut, VSS=InOut))
class SealedChip:
    """The PDK's seal ring (`seal_ring_generator`) around a CHIP × CHIP chip area (a prBoundary
    at the generator's documented offset) holding the guard-ring pair as its core."""
    workdir: str = ""


@layout(SealedChip, SKY130)
def sealed_chip_layout(self: SealedChip, cell):
    cell.instance(seal_ring(CHIP, CHIP, self.workdir), "seal")
    chip = cell.rect("chip", CHIP, CHIP, at=cell.origin + vec(CHIP_AT, CHIP_AT), layer="prBoundary")
    core = cell.generate(GuardedPair(), "core").align("left", chip, 20 * um).align("bottom", chip, 20 * um)
    return core.io


def seal_ring_case(lib, pdk):
    if not shutil.which("magic"):
        import unittest
        raise unittest.SkipTest("the seal ring is generated by the PDK's seal_ring_generator, which runs Magic")
    cell = lib.layout(SealedChip(tempfile.mkdtemp(prefix="rla-seal-")))
    return cell, guard_ring(lib, pdk)[1], None


def seal_ring_predicates(cell):
    """On the ring's imported mask shapes (its diffusion, at the corners; the generator's other
    layers are not sky130A drawing layers) and the core's bbox."""
    chip = cell["chip"].bbox
    ring = cell["seal"]
    core = cell["core"].bbox
    boxes = [Rect(*r["box"]) if r["kind"] == "rect" else Polygon(r["points"]).bbox() for r in flatten(ring.cell)]
    over = lambda a: [b for b in boxes if b.l < a.r and b.r > a.l and b.b < a.t and b.t > a.b]
    outer = ring.bbox
    sides = {"W": chip.l - outer.l, "S": chip.b - outer.b, "E": outer.r - chip.r, "N": outer.t - chip.t}
    held = chip.l <= core.l and core.r <= chip.r and chip.b <= core.b and core.t <= chip.t
    return [check("the core inside the chip area", True, held),
            check("no seal-ring shape over the core (bounding boxes)", 0, len(over(core)), f"{len(boxes)} ring shapes"),
            check("the ring's 45° corners reach into the chip area's corners", True, len(over(chip)) > 0,
                  f"{len(over(chip))} ring shapes over the chip area"),
            check("ring outer edge equally far outside the chip area on all four sides", True,
                  len(set(sides.values())) == 1 and min(sides.values()) > 0, f"nm: {sides}")]


# ------------------------------------------------- injector ring, own returns

@block(io=Io(dn=InOut, clk=In, VSSD=InOut, VSUB=InOut, dq=InOut, gq=In, sq=InOut, VSS_Q=InOut, VDDA=InOut))
class RingedInjector:
    """A switching NMOS (the injector: w = 2 µm, nf = 4, source on the digital return VSSD) in a
    contacted p-tap ring on its own return VSUB (the injector's bulk), and the victim NMOS in an
    isolated p-well (IsoNmosTile) `gap` to the right: its p-well tap on the quiet return VSS_Q,
    its n-well ring on VDDA. `shared`: the wrong way, one met1 strap ties VSS_Q to the ring."""
    shared: bool = False
    gap: Length = 3 * um        # injector ring's outer implant edge to the victim's tile


@layout(RingedInjector, SKY130)
def ringed_injector_layout(self: RingedInjector, cell):
    units = {"N": [cell.generate(NmosTile(2 * um, 4, RIGHT), "unit.N.0.0")]}
    m1 = strap_mos(cell, units, {"N": ("clk", "dn")}, source="VSSD")
    cell.solve()
    ring = tap_ring(cell, "inj", cell.bbox, clearance=500 * nm, net="VSUB")
    vic = cell.generate(IsoNmosTile(1 * um, 1, RIGHT), "victim").align("to_the_right", cell.bbox, self.gap)
    vic.align("bottom", ring.S.member, 0)
    q = vic.io
    if self.shared:
        e, b = ring.E.member, q.b
        for k, x in enumerate((e.cx, b.cx)):
            cuts(cell, f"shared.{k}", Point(x, b.cy), "li1", "met1", net="VSUB")
        h = 160 * nm
        cell.box("shared.m1", Span(e.cx - h, b.cx + h), Span(b.cy - h, b.cy + h), layer="met1", net="VSUB")
    return Bundle(**{n: r.shape for n, r in m1.items()}, VSUB=ring.S.member,
                  **_mos_pins(vic, "dq", "gq", "sq"), VSS_Q=q.b, VDDA=q.w)


INJ_PORTS = ("dn", "clk", "VSSD", "VSUB", "dq", "gq", "sq", "VSS_Q", "VDDA")


def _injector_ref(pdk):
    return reference(pdk, INJ_PORTS, [(NFET, ("dn", "clk", "VSSD", "VSUB"), mos(8.0, 4), 1),
                                      (NFET, ("dq", "gq", "sq", "VSS_Q"), mos(), 1)])


def injector_ring_separate_returns(lib, pdk):
    return lib.layout(RingedInjector()), _injector_ref(pdk), None


def injector_ring_shared_return(lib, pdk):
    return lib.layout(RingedInjector(shared=True)), _injector_ref(pdk), None


def _diffs_of(cell, prefix):
    return [r for r in flatten(cell) if r["layer"] == "diff" and r["name"].startswith(prefix)]


def _bare_taps_merge(pdk) -> list[str]:
    """Two PtapTile(1, 2) 10 µm apart on bare substrate, labelled A and B: the ports of Magic's
    extracted netlist. One: Magic makes the bare p-substrate one node (`equiv "B" "A"` in the
    .ext), so Netgen cannot match a reference with A and B apart."""
    from rla import Library
    work = scratch("bare-taps")
    V.verify(Library(SKY130).layout(TwoBareTaps()), pins_only("A", "B"), pdk, work, top="top")
    with open(f"{work}/layout.spice", encoding="utf-8") as f:
        return re.search(r"^\.subckt top(.*)$", f.read(), re.M).group(1).split()


@block(io=Io(A=InOut, B=InOut))
class TwoBareTaps:
    """Two p-taps on bare substrate, 10 µm apart, each its own pin."""


@layout(TwoBareTaps, SKY130)
def two_bare_taps_layout(self: TwoBareTaps, cell):
    a = cell.generate(PtapTile(1, 2), "a")
    b = cell.generate(PtapTile(1, 2), "b").align("to_the_right", a, 10 * um)
    return Bundle(A=a.io.vnb, B=b.io.vnb)


def _injector_checks(cell, shared: bool) -> list[dict]:
    tap = [s for s in cell.shapes if s.name.startswith("inj.tap.")]
    union = region.native("union", tap)["polygons"]
    closed = len(union) == 1 and len(union[0]) == 2
    hole = [Polygon(union[0][1])] if closed else []
    inj, vic = _diffs_of(cell, "unit.N."), _diffs_of(cell, "victim/")
    rows = flatten(cell)
    iso = region.subtract([r for r in rows if r["layer"] == "dnwell"], [r for r in rows if r["layer"] == "nwell"])
    li = [s for s in cell.shapes if s.name.startswith("inj.li.")]
    ring_nets = component_nets(cell, tap + li)
    out = [check("injector ring closed: one tap polygon with one hole", True, closed),
           check("the ring holds the injector, not the victim", (0, 0),
                 (region.area(region.subtract(inj, hole)), region.area(region.intersect(vic, hole)) if hole else None),
                 "nm²: injector diffusion outside the hole, victim diffusion inside it"),
           check("victim diffusion in the isolated p-well (deep n-well minus n-well)", 0,
                 region.area(region.subtract(vic, iso)), "nm² outside"),
           check("injector ring and the quiet return VSS_Q are separate conductors (rla.connect)", not shared,
                 ring_nets == ["VSUB"], f"ring component nets {ring_nets}")]
    if (pdk := with_tools()) is not None and not shared:
        ports = _bare_taps_merge(pdk)
        out.append(check("two p-taps on bare substrate extract as one port (why the victim needs the isolated "
                         "p-well)", 1, len(ports), f"extracted ports {ports}"))
    return out


def injector_ring_separate_returns_predicates(cell):
    return _injector_checks(cell, False)


def injector_ring_shared_return_predicates(cell):
    return _injector_checks(cell, True)


# ----------------------------------------------------- hole-collecting ring

HC_W, HC_NF = 2 * um, 2


@block(io=Io(IO=InOut, G=In, VDD=InOut, VSS=InOut))
class HoleCollected:
    """A pad-driving PMOS (drain IO, gate G, source VDD; its n-well tied to the source by butted
    n-taps at both source ends) encircled by a P+ diffusion ring on VSS inside the same n-well:
    the CMOS hole-collecting guard ring, `ring` wide."""
    ring: Length = NWELL_DEPTH * nm
    clearance: Length = 400 * nm


@layout(HoleCollected, SKY130)
def hole_collected_layout(self: HoleCollected, cell):
    units = unit_array(cell, PmosTile(HC_W, HC_NF, RIGHT, butt="source"), ["P"], gap=(0 * nm, 0 * nm))
    m1 = strap_mos(cell, units, {"P": ("G", "IO")}, source="VDD")
    cell.solve()
    mine = [units["P"][0].bbox] + [s.bbox for s in cell.shapes if s.name.startswith(("VDD.", "IO.", "G."))]
    ring = tap_ring(cell, "hcgr", bound(mine), clearance=self.clearance, net="VSS", width=self.ring, kind=P_IN_NWELL)
    return Bundle(IO=m1["IO"].shape, G=m1["G"].shape, VDD=m1["VDD"].shape, VSS=ring.S.member)


def hole_collecting_ring(lib, pdk):
    ref = reference(pdk, ("IO", "G", "VDD", "VSS"), [(PFET, ("IO", "G", "VDD", "VDD"), mos(HC_W.int() / 1000 * HC_NF, HC_NF), 1)])
    return lib.layout(HoleCollected()), ref, None


def hole_collecting_ring_predicates(cell):
    u = cell["unit.P.0.0"]
    ring = [s for s in cell.shapes if s.name.startswith("hcgr.tap.") and s.layer == "diff"]
    psdm = [s for s in cell.shapes if s.name.startswith("hcgr.psdm.")]
    wells = [r for r in flatten(cell) if r["layer"] == "nwell"]
    out_of_well = region.area(region.subtract(region.offset(ring, PDIFF_NWELL * nm), wells))
    width = min(min(s.bbox.r - s.bbox.l, s.bbox.t - s.bbox.b) for s in ring)
    return (ring_checks(cell, "hcgr", [u])
            + [check("the ring is P+ diffusion (diff in psdm), inside the n-well by diff/tap.8 (180 nm)", (0, 0),
                     (region.area(region.subtract(ring, psdm)), out_of_well), "nm² outside psdm, nm² of ring + 180 nm outside the n-well"),
               check(f"ring at least the n-well depth ({NWELL_DEPTH} nm) wide (Hastings: ideally)", True, width >= NWELL_DEPTH,
                     f"{width} nm"),
               joined_check(cell, "PMOS bulk (butted n-taps) on its source, VDD", [u.io.b, *u.io.sd[0::2]]),
               joined_check(cell, "ring and PMOS source separate (ring on ground, not the well's VDD)",
                            [u.io.sd[0], ring[0]], expected=False)])


REAL = {
    "guard-ring": {
        "title": "NMOS pair in a p-tap guard ring",
        "about": "The common-centroid-1d pair as Hastings 3e §13.3 sizes it (DABBAD, L = 2.9 µm for 5.8 µm² of "
                 "gate per device, Table 13.4 minimal class; end dummies, rule 12; straps across the row, rule 17) "
                 "inside a contacted p-tap ring 0.5 µm outside the array (Hastings §14.2, Charbon et al. §8.5): tap "
                 "one licon plus licon.7 each side wide, psdm around it, a licon row along every side and li1 over "
                 "them, labelled VSS. The ring is the transistors' bulk in LVS, pinned on the tap's li1.",
        "build": guard_ring,
        "show": ("GuardedPair", "guarded_pair_layout", "guard_ring"),
        "expect": CLEAN,
        "predicates": guard_ring_predicates,
    },
    "double-guard-ring": {
        "title": "NMOS pair in a p-tap ring inside an n-tap ring",
        "about": "Hastings 3e §5.4.2 Fig 5.29 and §14.2: the guard-ring pair (DABBAD, L = 2.9 µm, Table 13.4) in "
                 "its p-tap ring (VSS, the bulk), and 0.6 µm outside it a contacted n-tap ring in an 840 nm n-well "
                 "ring, net NW. LVS sees two nets: the rings are not shorted through the substrate (the n-well ring "
                 "is its own node).",
        "build": double_guard_ring,
        "show": ("DoubleGuardedPair", "double_guarded_pair_layout", "double_guard_ring"),
        "expect": CLEAN,
        "predicates": double_guard_ring_predicates,
    },
    "contour-ring-l-shape": {
        "title": "p-tap ring following an L-shaped device group",
        "about": "A tall NMOS (w = 4 µm) beside a row of three 1 µm units, bottoms aligned by the solver: an L. "
                 "The p-tap ring is rla.region's square-corner offset of the tile outlines (0.5 µm out, one "
                 "licon plus licon.7 wide), with psdm and li1 bands and licons along each straight side, clear of "
                 "the corners. Measured: the footprint is below the bbox ring's; the tap area is the same, since "
                 "a monotone L has its bbox's perimeter.",
        "build": contour_ring_l_shape,
        "show": ("LPair", "l_pair_layout", "contour_ring", "contour_ring_l_shape"),
        "expect": CLEAN,
        "predicates": contour_ring_l_shape_predicates,
    },
    "deep-nwell-isolation": {
        "title": "NMOS in an isolated p-well (deep n-well)",
        "about": "IsoNmosTile(w = 1 µm): the NMOS in a p-well isolated by deep n-well and an n-well ring over "
                 "its edge (nwell.5a/7), the ring's n-tap is net w; a substrate p-tap (VSS) 1 µm to the left. "
                 "LVS sees the isolated p-well b and the substrate VSS as two nets. IsoNmosTile's own p-tap in "
                 "the isolated p-well (LU.2.1) is b.",
        "build": deep_nwell_isolation,
        "show": ("IsolatedNmos", "isolated_nmos_layout", "deep_nwell_isolation"),
        "expect": CLEAN,
        "predicates": deep_nwell_isolation_predicates,
    },
    "substrate-tap-coverage": {
        "title": "NMOS row with p-taps for latch-up reach",
        "about": "A 24-finger NMOS switch as one row of 1 µm units, contacted p-taps at both ends and in an empty "
                 "site at the centre. Fast DRC and LVS are clean. LU.2 (n-diffusion within 15 µm of a p-tap "
                 "contact) is only in the deck's drc(full) style: it is measured on the drawn cuts and diffusion, "
                 "and run in drc(full), with and without the middle tap (without it, the centre units are out of "
                 "reach and LU.2 fires).",
        "build": substrate_tap_coverage,
        "show": ("TappedRow", "tapped_row_layout", "substrate_tap_coverage"),
        "expect": CLEAN,
        "predicates": substrate_tap_coverage_predicates,
    },
    "thermal-matching-proxy": {
        "title": "Matched pair symmetric about a hot output device",
        "about": "Hastings 3e Figs 8.13 and 8.21 (matched devices on the heat source's axis of symmetry): a 10 µm "
                 "output NMOS H between matched NMOS A and B (w = 1 µm, L = 5.8 µm for 5.8 µm² of gate, Table "
                 "13.4); the solver puts A and B at mirror positions about H. Measured on the drawn channels: A and "
                 "B equally far from H's channel. Equal distance is a proxy for equal temperature, not a thermal "
                 "simulation. The substrate (b) is pinned on a contacted p-tap left of A.",
        "build": thermal_matching_proxy,
        "show": ("HotPair", "hot_pair_layout", "thermal_matching_proxy"),
        "expect": CLEAN,
        "predicates": thermal_matching_proxy_predicates,
    },
    "thermal-isolation": {
        "title": "Matched pair kept away from a hot output device",
        "about": "Hastings 3e Figs 10.28–10.29 and Lampaert et al. §4.12.4 (keep matched devices away from power "
                 "devices): the same three NMOS with A and B side by side and the 10 µm output device H required 10 µm "
                 "(diffusion edge to edge) to their right. Measured on the drawn diffusions.",
        "build": thermal_isolation,
        "show": ("HotPair", "hot_pair_layout", "thermal_isolation"),
        "expect": CLEAN,
        "predicates": thermal_isolation_predicates,
    },
    "pad-ring": {
        "title": "met5 pads placed from the die boundary",
        "about": "Eight 40 µm met5 pads, four along the north and four along the south edge of a 240 × 200 µm "
                 "die (prBoundary), each 10 µm inside its edge, placed from the die's corners. No IO cells and "
                 "no pad opening: the open kit's IO cells are outside this example. LVS: eight distinct pins.",
        "build": pad_ring,
        "show": ("PadRow", "pad_row_layout", "pad_ring"),
        "expect": CLEAN,
        "predicates": pad_ring_predicates,
    },
    "seal-ring": {
        "title": "PDK seal ring around a chip area",
        "about": "The PDK's seal_ring_generator run for a 50 × 50 µm chip area (rla.sky130.seal_ring), kept as "
                 "the generator's GDS; the chip area is a prBoundary at the generator's 6 µm offset. Magic checks "
                 "the generator's abstract view (the ring's mask geometry is outside the sky130A Magic deck). "
                 "The ring's 45° corners reach into the chip area's corners, so the core keeps clear of them. "
                 "The core is the guard-ring pair; LVS checks it (Netgen flattens the ring's empty black box). "
                 "Building it runs Magic.",
        "build": seal_ring_case,
        "show": ("SealedChip", "sealed_chip_layout", "seal_ring_case"),
        "expect": CLEAN,
        "predicates": seal_ring_predicates,
    },
    "injector-ring-separate-returns": {
        "title": "Ring the injector; each ground on its own return",
        "about": "Hastings 3e §14.1, Figs 14.3 and 14.40, and Charbon et al., Substrate Noise, §8.5–8.6 and §8.8 (Figs "
                 "8.15–8.17, 8.26): the noise source gets the guard ring, and the ring, the source and the "
                 "sensitive device each return on their own pin. A switching NMOS (w = 2 µm, nf = 4, source on "
                 "VSSD) sits in a contacted p-tap ring on VSUB, its bulk; the victim NMOS is in an isolated p-well "
                 "(IsoNmosTile: deep n-well, n-well ring on VDDA) 3 µm to the right, its p-well tap on VSS_Q. LVS "
                 "keeps all three returns apart. The victim must be in the isolated p-well: two p-taps on bare "
                 "substrate are one LVS node (checked: Magic writes `equiv` for them at 10 and 50 µm), so "
                 "\"separately grounded\" rings on bare substrate only look separate. No substrate network is "
                 "extracted, so the isolation itself is not claimed in dB.",
        "build": injector_ring_separate_returns,
        "show": ("RingedInjector", "ringed_injector_layout", "injector_ring_separate_returns"),
        "expect": CLEAN,
        "predicates": injector_ring_separate_returns_predicates,
    },
    "injector-ring-shared-return": {
        "title": "Counterexample: the ring shares the quiet return",
        "about": "The wrong way in Charbon et al., §8.6, and Hastings 3e §14.1: the same layout as "
                 "injector-ring-separate-returns with one met1 strap from the injector ring to the victim's p-well "
                 "tap, so the noise the ring collects returns on the victim's quiet ground. DRC is clean; Netgen "
                 "finds VSUB and VSS_Q merged into one net against the reference with separate returns.",
        "build": injector_ring_shared_return,
        "show": ("RingedInjector", "ringed_injector_layout", "injector_ring_shared_return"),
        "expect": {"drc": "clean", "lvs": {"mismatch": "the strap merges VSUB and VSS_Q"}},
        "predicates": injector_ring_shared_return_predicates,
    },
    "hole-collecting-ring": {
        "title": "Hole-collecting guard ring round a pad PMOS",
        "about": "Hastings 3e §14.2.4 Fig 14.13 (and §5.4.4): pure CMOS cannot block holes, but a ring of PMoat round "
                 "the injector inside the n-well collects them; tie it to ground to deepen its depletion and make it "
                 "about as wide as the well is deep. A PmosTile(w = 2 µm, nf = 2) output device (drain IO, source "
                 "VDD, its n-well tied to the source by butted n-taps, the MosTile `butt` option) inside a 1.1 µm "
                 "P+ diffusion ring on VSS (tap_ring kind = p_in_nwell: diff in psdm, since a p-tap in n-well is "
                 "illegal, diff/tap.11), all in one n-well 180 nm past the ring. 1.1 µm is the n-well depth in the "
                 "SkyWater PDK's junction-depth table (rules/assumptions, Table 3b). Magic extracts the ring as a "
                 "plain P+ node, so LVS checks the PMOS and that the ring is a separate VSS; collection efficiency "
                 "needs a device simulator and is not claimed.",
        "build": hole_collecting_ring,
        "show": ("HoleCollected", "hole_collected_layout", "hole_collecting_ring"),
        "expect": CLEAN,
        "predicates": hole_collecting_ring_predicates,
    },
}
