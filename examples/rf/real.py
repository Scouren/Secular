"""RF metal structures on real SKY130: spiral windings, transformers, a coplanar line and a
patterned ground shield, on the thick top metals with via bridges.

    cell = lib.layout(SquareSpiral())          # met5 winding, met4 underpass

SKY130's open kit has no inductor model, so nothing here claims an L, Q, k or Z0. What is
checked is what the tools can see: Magic DRC, and Netgen LVS of the metal alone. A winding is
one net labelled at both of its ends with the same name, so an open winding puts the label on
two nodes (`rla.verify`'s `opens`) and a short between windings puts two names on one node
(a pin mismatch). Dimensions are in µm, widths 2 µm (met5.1 is 1.6 µm), conductor pitch 4 µm.
"""
from rla import Bundle, InOut, Io, Path, Polygon, Rect, Shape, block, layout, nm, region, um, vec
from rla.sky130 import SKY130

from real_common import CLEAN, check, component_nets, pins_only

W = 2000                       # conductor width, nm
H = W // 2
VIAS = {                       # cut layer -> (cut, space, metal enclosure), nm (cut("VIA4") etc. plus surround rules)
    "via4": (800, 800, 310),   # via4.4 border 190 + met5.3 - via4.4 120
    "via3": (200, 200, 100),   # border 60 + via3.5 - via3.4 30
    "via2": (200, 200, 100),   # border 40 + via2.4a - via2.4 45
}
SPIRAL = [40, 40, 36, 36, 32, 32, 28, 28, 24, 24]   # the atlas winding: N E S W ..., 2.5 turns
LEAD = 6


def _legs(lengths, start="N"):
    """(dx, dy) µm for legs of `lengths` turning clockwise from `start`."""
    dirs = "NESW"
    unit = {"N": (0, 1), "E": (1, 0), "S": (0, -1), "W": (-1, 0)}
    k = dirs.index(start)
    return [tuple(c * n for c in unit[dirs[(k + i) % 4]]) for i, n in enumerate(lengths)]


def _points(at, steps):
    pts = [at]
    for dx, dy in steps:
        pts.append((pts[-1][0] + dx * 1000, pts[-1][1] + dy * 1000))
    return pts


def wire(cell, name, at, steps, layer, net):
    """A W-wide path from `at` (nm) by `steps` (µm); returns the shape and its end points (nm)."""
    s = cell.path(name, at=cell.origin + vec(at[0] * nm, at[1] * nm), steps=[(dx * um, dy * um) for dx, dy in steps],
                  width=W * nm, layer=layer, net=net)
    return s, s.geom.points[0], s.geom.points[-1]


def via(cell, name, at, layer, net):
    """The largest cut array of `layer` in a W × W cap centred on `at` (nm)."""
    cut, space, enc = VIAS[layer]
    cap = Rect(at[0] - H, at[1] - H, at[0] + H, at[1] + H)
    return cell.vias(name, bottom=cap, top=cap, cut=cut * nm, space=space * nm, enclosure=enc * nm, layer=layer, net=net)


def pin(layer, at) -> Shape:
    """A W × W pin square on `layer` centred on a conductor end `at` (nm)."""
    return Shape(layer, Rect(at[0] - H, at[1] - H, at[0] + H, at[1] + H))


def spiral(cell, name, at, lengths, *, layer, bridge, via_layer, exit, net):
    """A winding of `lengths` from a LEAD-long lead at `at` (µm), and a bridge on `bridge` from
    its inner end by `exit` (µm steps), joined by a `via_layer` array. Returns (winding, bridge, pins)."""
    legs = _legs([lengths[0] + LEAD, *lengths[1:]])
    coil, a, b = wire(cell, name, (at[0] * 1000, (at[1] - LEAD) * 1000), legs, layer, net)
    over, _, c = wire(cell, f"{name}.bridge", b, exit, bridge, net)
    via(cell, f"{name}.via", b, via_layer, net)
    return coil, over, [pin(layer, a), pin(bridge, c)]


# ------------------------------------------------------- square spiral

@block(io=Io(L=InOut))
class SquareSpiral:
    """A 2.5-turn square spiral on met5 (the atlas winding), its inner end bridged out on met4."""
    layer: str = "met5"


@layout(SquareSpiral, SKY130)
def square_spiral_layout(self: SquareSpiral, cell):
    coil, over, pins = spiral(cell, "coil", (0, 0), SPIRAL, layer="met5", bridge="met4", via_layer="via4",
                              exit=[(14, 0)], net="L")
    return Bundle(L=pins[0]), {"pins": {"L": pins}}


def _pins_build(blk, *nets):
    def build(lib, pdk):
        cell = lib.layout(blk)
        return cell, pins_only(*nets), cell.data["pins"]
    return build


def square_spiral_predicates(cell):
    coil, over = cell["coil"], cell["coil.bridge"]
    crossings = region.native("intersection", [over], [coil])["polygons"]
    return [check("winding and bridge are one conductor (rla.connect)", ["L"], component_nets(cell, [coil, over])),
            check("met4 bridge under the winding: its via landing plus two crossed sides", 3, len(crossings),
                  "pieces of bridge ∩ winding (projected)")]


# ---------------------------------------------------- octagonal spiral

HD = 1415                      # diagonal edges sit HD off the centreline along x: HD / √2 = 1000.6 nm, half of W


def _offset(pts, h, d):
    """The outline of an octilinear centreline `pts` (nm): edges h (axis) or d along x (45°) each
    side, ends flat. Every turn is axis to 45° or back, so each vertex is a whole nm."""
    lines = []
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        ux, uy = (x1 > x0) - (x1 < x0), (y1 > y0) - (y1 < y0)
        nx, ny = -uy, ux
        k = d if ux and uy else h
        lines.append((nx, ny, nx * x0 + ny * y0, k))

    def meet(a, b, side):
        a1, b1, c1 = a[0], a[1], a[2] + side * a[3]
        a2, b2, c2 = b[0], b[1], b[2] + side * b[3]
        det = a1 * b2 - a2 * b1
        x, y = (c1 * b2 - c2 * b1), (a1 * c2 - a2 * c1)
        assert det in (1, -1), "octilinear turns only (axis to 45° or back)"
        return x // det, y // det

    def side(s):
        (nx, ny, _, k0), (mx, my, _, k1) = lines[0], lines[-1]
        first = (pts[0][0] + s * k0 * nx, pts[0][1] + s * k0 * ny)
        last = (pts[-1][0] + s * k1 * mx, pts[-1][1] + s * k1 * my)
        return [first] + [meet(a, b, s) for a, b in zip(lines, lines[1:])] + [last]

    return side(1) + side(-1)[::-1]


def _chamfer(pts, c):
    """Cut every inner corner of a Manhattan polyline `c` nm back along both legs."""
    out = [pts[0]]
    for p, q, r in zip(pts, pts[1:], pts[2:]):
        u = ((q[0] > p[0]) - (q[0] < p[0]), (q[1] > p[1]) - (q[1] < p[1]))
        v = ((r[0] > q[0]) - (r[0] < q[0]), (r[1] > q[1]) - (r[1] < q[1]))
        out += [(q[0] - c * u[0], q[1] - c * u[1]), (q[0] + c * v[0], q[1] + c * v[1])]
    return out + [pts[-1]]


def _extend(pts, e):
    """Push both end points `e` nm outward along their (axis) legs, as a square-ended path."""
    (a, b), (y, z) = pts[:2], pts[-2:]
    sa = ((a[0] > b[0]) - (a[0] < b[0]), (a[1] > b[1]) - (a[1] < b[1]))
    sz = ((z[0] > y[0]) - (z[0] < y[0]), (z[1] > y[1]) - (z[1] < y[1]))
    return [(a[0] + e * sa[0], a[1] + e * sa[1]), *pts[1:-1], (z[0] + e * sz[0], z[1] + e * sz[1])]


@block(io=Io(L=InOut))
class OctagonalSpiral:
    """The atlas square winding with every corner cut at 45° (`chamfer` µm back along each leg)
    on met5, drawn as one polygon on the 5 nm grid; its inner end bridged out on met4."""
    chamfer: int = 4


@layout(OctagonalSpiral, SKY130)
def octagonal_spiral_layout(self: OctagonalSpiral, cell):
    lengths = [SPIRAL[0] + LEAD, *SPIRAL[1:-1], SPIRAL[-1] - self.chamfer]  # inner end clear of the outer turn's corner
    centre = _points((0, -LEAD * 1000), _legs(lengths))
    line = _extend(_chamfer(centre, self.chamfer * 1000), H)
    cell.draw(Shape("met5", Polygon(_offset(line, H, HD)), net="L", name="coil"))
    end = centre[-1]
    over, _, c = wire(cell, "coil.bridge", end, [(46 - end[0] // 1000, 0)], "met4", "L")
    via(cell, "coil.via", end, "via4", "L")
    pins = [pin("met5", (0, -LEAD * 1000)), pin("met4", c)]
    return Bundle(L=pins[0]), {"pins": {"L": pins}, "line": line}


def octagonal_spiral_predicates(cell):
    pts = cell["coil"].geom.points
    n = len(pts) // 2
    left, right = pts[:n], pts[n:][::-1]
    edges = list(zip(pts, pts[1:] + pts[:1]))
    angles = [abs(x1 - x0) == abs(y1 - y0) or x0 == x1 or y0 == y1 for (x0, y0), (x1, y1) in edges]
    diag = sum(abs(x1 - x0) == abs(y1 - y0) != 0 for (x0, y0), (x1, y1) in edges)
    widths = []
    for (a, b), (p, q) in zip(zip(left, left[1:]), zip(right, right[1:])):
        ux, uy = (b[0] > a[0]) - (b[0] < a[0]), (b[1] > a[1]) - (b[1] < a[1])
        widths.append(abs(-uy * (a[0] - p[0]) + ux * (a[1] - p[1])) / (ux * ux + uy * uy) ** .5)
    return [check("every edge at a multiple of 45°", True, all(angles), f"{diag} diagonal edges of {len(edges)}"),
            check("conductor width ≥ met5.1 (1.6 µm) on every segment, 45° ones included", True, min(widths) >= 1600,
                  f"min {min(widths):.1f} nm"),
            check("vertices on the 5 nm grid", True, all(x % 5 == 0 and y % 5 == 0 for x, y in pts))]


# -------------------------------------------------- differential spiral

R1, R2, G = 22, 14, 4          # outer and inner half-size, half the gap at the crossover and the leads (µm)
MID = (R1 + R2) // 2


@block(io=Io(L=InOut))
class DifferentialSpiral:
    """A two-turn symmetric winding about x = 0: P and N leads at the bottom, one crossover at the
    top (one side on met5, the other on met4 between two via4s), the centre tap CT where the
    two inner halves meet at the bottom. P, CT and N are one conductor, all labelled L."""


@layout(DifferentialSpiral, SKY130)
def differential_spiral_layout(self: DifferentialSpiral, cell):
    low = -R1 - LEAD
    k = 1000
    a, p, _ = wire(cell, "a", (-G * k, low * k), [(0, LEAD), (G - R1, 0), (0, 2 * R1), (R1 - G, 0), (0, MID - R1), (2 * G, 0),
                                         (0, R2 - MID), (R2 - G, 0), (0, -2 * R2), (-R2, 0)], "met5", "L")
    b5, n, top = wire(cell, "b", (G * k, low * k), [(0, LEAD), (R1 - G, 0), (0, 2 * R1), (G - R1, 0)], "met5", "L")
    b4, _, _ = wire(cell, "b.cross", (G * k, R1 * k), [(0, MID - R1), (-2 * G, 0), (0, R2 - MID)], "met4", "L")
    b5i, _, _ = wire(cell, "b.inner", (-G * k, R2 * k), [(G - R2, 0), (0, -2 * R2), (R2, 0)], "met5", "L")
    ct, _, t = wire(cell, "ct", (0, -R2 * k), [(0, low + R2)], "met5", "L")
    for i, at in enumerate((top, (-G * k, R2 * k))):
        via(cell, f"b.via{i}", at, "via4", "L")
    pins = [pin("met5", p), pin("met5", n), pin("met5", t)]
    return Bundle(L=pins[0]), {"pins": {"L": pins}}


def differential_spiral_predicates(cell):
    metal = [s for s in cell.shapes if s.layer in ("met4", "met5")]
    mirror = [Path([(-x, y) for x, y in s.geom.points], s.geom.width) for s in metal]
    asym = region.area(region.xor(metal, mirror))
    return [check("winding mirror-symmetric about its axis (met4 ∪ met5, projected)", 0, asym, "xor area with its mirror, nm²"),
            check("P, N and CT on one conductor (rla.connect)", ["L"], component_nets(cell, metal))]


# ----------------------------------------------------------- transformers

@block(io=Io(P=InOut, S=InOut))
class StackedTransformer:
    """The atlas winding twice, stacked: primary on met4 (bridge over it on met5), secondary
    directly under it on met3 (bridge under it on met2)."""


@layout(StackedTransformer, SKY130)
def stacked_transformer_layout(self: StackedTransformer, cell):
    p, _, pp = spiral(cell, "primary", (0, 0), SPIRAL, layer="met4", bridge="met5", via_layer="via4", exit=[(14, 0)], net="P")
    s, _, sp = spiral(cell, "secondary", (0, 0), SPIRAL, layer="met3", bridge="met2", via_layer="via2", exit=[(14, 0)],
                      net="S")
    return Bundle(P=pp[0], S=sp[0]), {"pins": {"P": pp, "S": sp}}


def stacked_transformer_predicates(cell):
    p, s = cell["primary"], cell["secondary"]
    shared = region.area(region.intersect([p], [s]))
    return [check("secondary directly under the primary (projected overlap = primary area)", True,
                  shared == region.area([p]), f"{shared} of {region.area([p])} nm²"),
            check("primary is one conductor on P", ["P"], component_nets(cell, [p, cell["primary.bridge"]])),
            check("secondary is one conductor on S", ["S"], component_nets(cell, [s, cell["secondary.bridge"]]))]


@block(io=Io(P=InOut, S=InOut))
class InterleavedTransformer:
    """Two nested windings on met5, each turn of one between turns of the other (4 µm conductor
    pitch, 8 µm per winding); the primary's inner end is bridged out north and the
    secondary's east, both on met4."""


@layout(InterleavedTransformer, SKY130)
def interleaved_transformer_layout(self: InterleavedTransformer, cell):
    p, _, pp = spiral(cell, "primary", (0, 0), [40, 40, 32, 32, 24, 24], layer="met5", bridge="met4", via_layer="via4",
                      exit=[(0, 14)], net="P")
    s, _, sp = spiral(cell, "secondary", (4, 4), [32, 32, 24, 24, 16, 16], layer="met5", bridge="met4",
                      via_layer="via4", exit=[(18, 0)], net="S")
    return Bundle(P=pp[0], S=sp[0]), {"pins": {"P": pp, "S": sp}}


def interleaved_transformer_predicates(cell):
    y = 20_000
    cut = Rect(-10_000, y - 5, 60_000, y + 5)
    hits = []
    for net in "PS":
        for piece in region.intersect([cell["primary" if net == "P" else "secondary"]], [cut]):
            hits.append((piece.bbox.l, net))
    centre = 20_000                                   # the outer turn's centre line, x = 20 µm
    west = "".join(n for x, n in sorted(hits) if x < centre)
    east = "".join(n for x, n in sorted(hits, reverse=True) if x >= centre)
    alternate = all(a != b for side in (west, east) for a, b in zip(side, side[1:]))
    return [check("windings alternate from each outer edge inward (a cut at y = 20 µm)", True, alternate,
                  f"west to centre {west}, east to centre {east}"),
            check("primary is one conductor on P", ["P"], component_nets(cell, [cell["primary"], cell["primary.bridge"]])),
            check("secondary is one conductor on S", ["S"], component_nets(cell, [cell["secondary"], cell["secondary.bridge"]]))]


# --------------------------------------------------------------- CPW

@block(io=Io(SIG=InOut, VSS=InOut))
class CoplanarLine:
    """A 60 µm met3 line (4 µm signal, 6 µm ground rails, 3 µm gaps); the rails are tied over
    the signal at both ends by met4 straps on via3 arrays."""
    length: int = 60
    signal: int = 4
    gap: int = 3
    rail: int = 6


@layout(CoplanarLine, SKY130)
def coplanar_line_layout(self: CoplanarLine, cell):
    sig = cell.rect("sig", self.length * um, self.signal * um, layer="met3", net="SIG")
    lo = cell.rect("rail.lo", self.length * um, self.rail * um, at=sig.ll + vec(0 * um, -self.gap * um), own="ul",
                   layer="met3", net="VSS")
    hi = cell.rect("rail.hi", self.length * um, self.rail * um, at=sig.ul + vec(0 * um, self.gap * um), layer="met3",
                   net="VSS")
    for k, x in enumerate((3, self.length - 6)):
        strap = cell.rect(f"tie{k}", 3 * um, (hi.bbox.t - lo.bbox.b) * nm, at=lo.ll + vec(x * um, 0 * um), layer="met4", net="VSS")
        for rail in (lo, hi):
            cell.vias(f"tie{k}.{rail.name}", bottom=rail, top=strap, cut=200 * nm, space=200 * nm, enclosure=100 * nm,
                      layer="via3", net="VSS")
    b = sig.bbox
    pins = {"SIG": [Shape("met3", Rect(b.l, b.b, b.l + 2000, b.t)), Shape("met3", Rect(b.r - 2000, b.b, b.r, b.t))],
            "VSS": [Shape("met3", Rect(r.bbox.l, r.bbox.b, r.bbox.l + 2000, r.bbox.t)) for r in (lo, hi)]}
    return Bundle(SIG=pins["SIG"][0], VSS=pins["VSS"][0]), {"pins": pins}


def coplanar_line_predicates(cell):
    sig, lo, hi = cell["sig"].bbox, cell["rail.lo"].bbox, cell["rail.hi"].bbox
    gaps = (sig.b - lo.t, hi.b - sig.t)
    rails = [s for s in cell.shapes if s.net == "VSS"]
    return [check("equal gaps both sides along the whole line", True, gaps[0] == gaps[1] and lo.l == sig.l == hi.l
                  and lo.r == sig.r == hi.r, f"{gaps} nm"),
            check("signal is one conductor on SIG", ["SIG"], component_nets(cell, [cell["sig"]])),
            check("both rails and their ties one conductor on VSS", ["VSS"], component_nets(cell, rails))]


# ------------------------------------------------ patterned ground shield

@block(io=Io(L=InOut, VSS=InOut))
class ShieldedSpiral:
    """The square spiral over a met1 comb shield on VSS: a 3 µm bus under the leads and 2 µm
    fingers at a 3 µm pitch, open at the top (no closed loop for eddy current)."""
    fingers: int = 17


@layout(ShieldedSpiral, SKY130)
def shielded_spiral_layout(self: ShieldedSpiral, cell):
    coil, over, pins = spiral(cell, "coil", (0, 0), SPIRAL, layer="met5", bridge="met4", via_layer="via4",
                              exit=[(14, 0)], net="L")
    bus = cell.rect("shield.bus", (3 * self.fingers - 1) * um, 3 * um, at=cell.origin + vec(-3 * um, -11 * um),
                    layer="met1", net="VSS")
    for i in range(self.fingers):
        cell.rect(f"shield.f{i}", 2 * um, 54 * um, at=bus.ul + vec(3 * i * um, 0 * um), layer="met1", net="VSS")
    return Bundle(L=pins[0], VSS=bus), {"pins": {"L": pins[:2], "VSS": [bus]}}


def shielded_spiral_predicates(cell):
    shield = [s for s in cell.shapes if s.name.startswith("shield.")]
    polys = region.native("union", shield)["polygons"]
    coil = [cell["coil"], cell["coil.bridge"]]
    box = lambda shapes: (min(s.bbox.l for s in shapes), min(s.bbox.b for s in shapes),
                          max(s.bbox.r for s in shapes), max(s.bbox.t for s in shapes))
    (cl, cb, cr, ct), (sl, sb, sr, st) = box(coil), box(shield)
    return [check("shield has no closed loop (one polygon, no hole)", (1, 1), (len(polys), len(polys[0]) if polys else 0)),
            check("shield is one conductor on VSS", ["VSS"], component_nets(cell, shield)),
            check("winding is one conductor on L, apart from the shield", ["L"], component_nets(cell, coil)),
            check("shield spans the winding's footprint", True, sl <= cl and sb <= cb and cr <= sr and ct <= st)]


REAL = {
    "inductor-square-spiral": {
        "title": "Square spiral winding on met5",
        "about": "The atlas's 2.5-turn square winding on met5, 2 µm wide at a 4 µm pitch, with a 6 µm lead; its "
                 "inner end drops through a via4 to a met4 bridge out under two sides. DRC clean; LVS of the metal "
                 "alone: both ends labelled L, so an open or a short would fail. No inductance claim: the open "
                 "kit has no inductor model.",
        "build": _pins_build(SquareSpiral(), "L"),
        "show": ("SquareSpiral", "square_spiral_layout", "spiral", "wire", "via"),
        "expect": CLEAN,
        "predicates": square_spiral_predicates,
    },
    "inductor-octagonal": {
        "title": "Octagonal spiral winding with 45° corners",
        "about": "The same winding with every corner cut 4 µm back at 45°, drawn as one met5 polygon whose "
                 "vertices stay on the 5 nm grid (45° edges 1415 nm off the centreline along x: 1000.6 nm "
                 "across); the inner leg is 4 µm shorter to clear the outer turn's corner. via4 to a met4 bridge. "
                 "DRC clean; LVS of the metal alone. No inductance claim.",
        "build": _pins_build(OctagonalSpiral(), "L"),
        "show": ("OctagonalSpiral", "octagonal_spiral_layout", "_offset", "_chamfer"),
        "expect": CLEAN,
        "predicates": octagonal_spiral_predicates,
    },
    "differential-inductor": {
        "title": "Symmetric two-turn differential winding",
        "about": "Two turns symmetric about x = 0: P and N leads at the bottom, the outer halves cross to the "
                 "inner halves at the top (one side on met5, the other on met4 between two via4s, the same "
                 "footprint mirrored), and the centre tap leaves where the inner halves meet. P, N and CT are "
                 "one conductor, so all three are labelled L. No inductance or balance claim beyond the "
                 "measured mirror symmetry.",
        "build": _pins_build(DifferentialSpiral(), "L"),
        "show": ("DifferentialSpiral", "differential_spiral_layout"),
        "expect": CLEAN,
        "predicates": differential_spiral_predicates,
    },
    "transformer-stacked": {
        "title": "Stacked transformer: met4 over met3",
        "about": "The square winding as the primary on met4 (bridged over on met5) and again directly below as "
                 "the secondary on met3 (bridged under on met2), as the atlas stacks met4 over met3. LVS: P and S "
                 "are two nets, each labelled at both ends. No coupling claim.",
        "build": _pins_build(StackedTransformer(), "P", "S"),
        "show": ("StackedTransformer", "stacked_transformer_layout", "spiral"),
        "expect": CLEAN,
        "predicates": stacked_transformer_predicates,
    },
    "transformer-interleaved": {
        "title": "Interleaved transformer on met5",
        "about": "Two windings nested on met5 at a 4 µm conductor pitch (8 µm each), so their turns alternate; "
                 "the primary's inner end is bridged out north and the secondary's east, on met4. LVS: P and S "
                 "are two nets, each labelled at both ends. No coupling claim.",
        "build": _pins_build(InterleavedTransformer(), "P", "S"),
        "show": ("InterleavedTransformer", "interleaved_transformer_layout", "spiral"),
        "expect": CLEAN,
        "predicates": interleaved_transformer_predicates,
    },
    "coplanar-waveguide": {
        "title": "Coplanar line on met3",
        "about": "A 60 µm met3 signal (4 µm) between two 6 µm VSS rails at 3 µm gaps, the rails tied over the "
                 "signal at both ends by met4 straps on via3 arrays. LVS: SIG labelled at both ends, VSS on both "
                 "rails. No impedance claim (that needs the stack and EM).",
        "build": _pins_build(CoplanarLine(), "SIG", "VSS"),
        "show": ("CoplanarLine", "coplanar_line_layout"),
        "expect": CLEAN,
        "predicates": coplanar_line_predicates,
    },
    "patterned-ground-shield": {
        "title": "Spiral over a slotted met1 ground shield",
        "about": "The square spiral over a met1 comb on VSS: a 3 µm bus and seventeen 2 µm fingers at a 3 µm "
                 "pitch, open at the top so the shield has no loop. Fingers run north-south: across the "
                 "winding's east-west sides, along its north-south ones (a Manhattan comb, as in the atlas). "
                 "LVS: L and VSS are two nets. No Q claim.",
        "build": _pins_build(ShieldedSpiral(), "L", "VSS"),
        "show": ("ShieldedSpiral", "shielded_spiral_layout"),
        "expect": CLEAN,
        "predicates": shielded_spiral_predicates,
    },
}
