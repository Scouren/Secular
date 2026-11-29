"""Integration on real SKY130: matched NMOS blocks with their bias device or
dummies, strapped on met1, joined on met2 and closed by a p-tap guard ring
that is the bulk and VSS.

    cell = lib.layout(DiffPairBlock(("DABBAD",)))   # ABBA pair, end dummies, tail centred below, ring
    cell = lib.layout(MirrorBlock(("DAABAAD",)))    # 1:4 mirror with end dummies, ring

Placement is relational (unit_array; the tail is a free instance required
under the pair's centre); the predicates are measured on the drawn channels,
the tap ring and its connectivity. Matched units follow Hastings §13.3 as in
matching/real.py (examples/matched.py): L for the class, end dummies, every
met1 strap across its row, one orientation, taps within LU.2 reach.
"""
from rla import Bundle, In, InOut, Io, Length, Point, block, layout, mid, nm, um
from rla.route import E, N
from rla.sky130 import RIGHT, SKY130, NmosTile

from matched import L_MIRROR, even_straps, mosp, pair_l, practice_checks
from real_common import (CLEAN, GATE, MCON, NFET, UNIT, UNIT_GAP as GAP, centres, check, count_check, moments_check,
                         mos, reference, ring_checks, site, stack, strap_mos, tap_ring, unit_array)


def tie_to_ring(cell, name, ring, at: Point):
    """A met1 run from `at` (on a met1 VSS strap) east to the ring's li1, with an mcon there."""
    x = ring.E.member.cx
    cell.route(name, at=at, legs=[E(x)], layer="met1", width=400 * nm, net="VSS")
    cell.via(f"{name}.mcon", at=Point(x, at.y), lo="li1", hi="met1", spec=MCON, size=MCON.cut)


def ring_preds(cell) -> list:
    return ring_checks(cell, "guard", [u for u in cell.insts if u.name.startswith(UNIT + ".")])


# ------------------------------------------------------- differential pair

@block(io=Io(da=InOut, db=InOut, ga=In, gb=In, bias=In, VSS=InOut))
class DiffPairBlock:
    """A common-centroid NMOS pair on a common source `s` (D: dummies, every terminal on s),
    its tail NMOS (two fingers, gate `bias`) centred below, all in a p-tap ring on VSS."""
    rows: tuple
    w: Length = 1 * um
    l: Length = 150 * nm
    clearance: Length = 500 * nm


@layout(DiffPairBlock, SKY130)
def diff_pair_block_layout(self: DiffPairBlock, cell):
    units = unit_array(cell, NmosTile(self.w, 1, RIGHT, self.l), list(self.rows), gap=GAP, centroid=True)
    row = sorted((u for us in units.values() for u in us), key=lambda u: site(u)[1])
    tail = cell.instance(cell.lib.layout(NmosTile(self.w, 2, RIGHT)), f"{UNIT}.T.1.0").free()
    cell.require(tail.cx == mid(row[0].left, row[-1].right), tail.top + 500 * nm == row[0].bottom)
    nets = {"A": ("ga", "da"), "B": ("gb", "db"), "D": ("s", "s")}
    m1 = strap_mos(cell, units, {k: nets[k] for k in units})
    t1 = strap_mos(cell, {"T": [tail]}, {"T": ("bias", "s_tail")}, source="VSS")
    # the tail's drain (centred) up to the pair's common source on met2
    lo, hi = t1["s_tail"].start, Point(t1["s_tail"].start.x, m1["s"].start.y)
    stack(cell, "s.via1.lo", lo)
    stack(cell, "s.via1.hi", hi)
    cell.route("s.m2", at=lo, legs=[N(hi.y)], layer="met2", width=300 * nm, net="s")
    cell.solve()
    even_straps(cell)
    ring = tap_ring(cell, "guard", cell.bbox, clearance=self.clearance, net="VSS")
    tie_to_ring(cell, "VSS.tie", ring, t1["VSS"].points[-1])
    cell.solve()
    return Bundle(da=m1["da"].shape, db=m1["db"].shape, ga=m1["ga"].shape, gb=m1["gb"].shape,
                  bias=t1["bias"].shape, VSS=ring.S.member)


def differential_pair_block(lib, pdk):
    rows = ("DABBAD",)
    n, l = "".join(rows).count, pair_l(2, 1000)
    p = mosp(1.0, l.int() / 1000)
    ref = reference(pdk, ("da", "db", "ga", "gb", "bias", "VSS"), [
        (NFET, ("da", "ga", "s", "VSS"), p, n("A")),
        (NFET, ("db", "gb", "s", "VSS"), p, n("B")),
        (NFET, ("s", "s", "s", "VSS"), p, n("D")),
        (NFET, ("s", "bias", "VSS", "VSS"), mos(), 2)])    # the tail's two fingers
    return lib.layout(DiffPairBlock(rows, l=l)), ref, None


def differential_pair_block_predicates(cell):
    c = centres(cell, GATE)
    pair = c["A"] + c["B"]
    return [count_check(cell, GATE, {"A": 2, "B": 2, "D": 2, "T": 1}),
            moments_check(cell, GATE, ["A", "B"], 1, True),
            check("tail gate centred under the pair", sum(x for x, _ in pair) / len(pair), c["T"][0][0],
                  "channel centroid x, nm"),
            *ring_preds(cell), *practice_checks(cell, "AB")]


# --------------------------------------------------------------- mirror

@block(io=Io(ref=InOut, out=InOut, VSS=InOut))
class MirrorBlock:
    """An NMOS mirror: B the diode-connected reference, A the outputs, D dummies
    (gate, drain and source on VSS); sources and bulk on VSS, a p-tap ring."""
    rows: tuple
    w: Length = 1 * um
    l: Length = L_MIRROR
    clearance: Length = 500 * nm


@layout(MirrorBlock, SKY130)
def mirror_block_layout(self: MirrorBlock, cell):
    units = unit_array(cell, NmosTile(self.w, 1, RIGHT, self.l), list(self.rows), gap=GAP, centroid=True)
    m1 = strap_mos(cell, units, {"A": ("ref", "out"), "B": ("ref", "ref"), "D": ("VSS", "VSS")}, source="VSS")
    cell.solve()
    even_straps(cell)
    ring = tap_ring(cell, "guard", cell.bbox, clearance=self.clearance, net="VSS")
    tie_to_ring(cell, "VSS.tie", ring, m1["VSS"].points[-1])
    cell.solve()
    return Bundle(ref=m1["ref"].shape, out=m1["out"].shape, VSS=ring.S.member)


def current_mirror_block(lib, pdk):
    rows = ("DAABAAD",)
    n, p = "".join(rows).count, mosp(1.0, L_MIRROR.int() / 1000)
    ref = reference(pdk, ("ref", "out", "VSS"), [
        (NFET, ("out", "ref", "VSS", "VSS"), p, n("A")),
        (NFET, ("ref", "ref", "VSS", "VSS"), p, n("B")),
        (NFET, ("VSS", "VSS", "VSS", "VSS"), p, n("D"))])
    return lib.layout(MirrorBlock(rows)), ref, None


def current_mirror_block_predicates(cell):
    c = centres(cell, GATE)
    xs = sorted(x for pts in c.values() for x, _ in pts)
    ends = sorted(x for x, _ in c["D"])
    return [count_check(cell, GATE, {"A": 4, "B": 1, "D": 2}),
            moments_check(cell, GATE, ["A", "B"], 1, True),
            check("dummies are the two end units", [xs[0], xs[-1]], ends),
            *ring_preds(cell), *practice_checks(cell, "AB")]


REAL = {
    "differential-pair-block": {
        "title": "ABBA NMOS pair with tail and guard ring",
        "about": "The ABBA pair of common-centroid-1d (NmosTile(w = 1 µm, nf = 1, L = 2.9 µm) units: 5.8 µm² of gate "
                 "per device, Hastings Table 13.4 minimal-class voltage matching; a full dummy at each end, H rule 12; "
                 "centroids required equal) with a two-finger tail NMOS as a free instance required 0.5 µm below the row and centred on it. The "
                 "tail's drain strap rises on met2 to the pair's common-source strap (net s, not a pin); its "
                 "source strap runs on met1 to the contacted p-tap ring, which is VSS and the bulk. "
                 "Every met1 strap crosses its whole row, so each matched gate has the same metal over it (H rule 17, "
                 "minimal class); the ring keeps every diffusion within LU.2's 15 µm.",
        "build": differential_pair_block,
        "show": ("DiffPairBlock", "diff_pair_block_layout", "tie_to_ring", "differential_pair_block"),
        "expect": CLEAN,
        "predicates": differential_pair_block_predicates,
    },
    "current-mirror-block": {
        "title": "1:4 NMOS current mirror with dummies and guard ring",
        "about": "Seven NmosTile(w = 1 µm, nf = 1, L = 8.1 µm: Hastings Table 13.5, minimal-class current matching "
                 "at 1 µA) units DAABAAD, centroids required equal in the solver. B is the "
                 "diode-connected reference, the four A drains are `out`; the end dummies have gate and drain "
                 "tied in li1 and both s/d on the VSS source strap, which runs on met1 to the p-tap ring "
                 "(VSS, the bulk). The reference lists the dummies as nfets with every terminal on VSS. "
                 "Every met1 strap crosses the whole row (identical metal over every gate, H rule 17, minimal class).",
        "build": current_mirror_block,
        "show": ("MirrorBlock", "mirror_block_layout", "tie_to_ring", "current_mirror_block"),
        "expect": CLEAN,
        "predicates": current_mirror_block_predicates,
    },
}
