"""Capacitor arrays on real SKY130 MIM units: `MimCap(2 µm, 2 µm)` per pattern
unit, one common top plate (met4) and one bottom-plate net per label.

    cell = lib.layout(CapArray(("23332", "31013", "23332"), centroid=True))

Label k is bit k of a binary DAC (2^k units); its bottom plates are net `b<k>`.
The predicates are measured on the drawn capm plates.

Other label sets reuse the pattern with the column gap sized to the row count
(`PairArray`, `QuadArray`, `DummyArray`, `SegmentedArray`: `mim_array_layout`);
`SplitDac`, `ShieldedMim`, `MomCap` (the PDK's cap_vpp cell) and
`VaractorArray` are the single-structure cases; `CouplingPair` (plate
orientation) and `RatioPair` (non-integer ratio) the textbook pairs. The top
plate is routed apart from the bottom-plate wiring (`top_plate_apart`,
`bottom_lanes`). Plate nets are traced with rla.connect, which reads a via3
inside capm as Magic's mimcc (capm to met4); with the tools, `parasitics`
reads Magic's extracted capacitances.
"""
from fractions import Fraction as F

from rla import (Bundle, InOut, Io, Length, Point, Rect, Shape, Span, block, connect, flatten, layout, nm, region, um,
                 vec)
from rla.route import E, S
from rla.sky130 import SKY130, MimCap, PtapTile, Varactor, fixed, rule

from real_common import (CLEAN, MIM, alternation_check, border_check, bound, centres, check, components, count_check,
                         drawn, label, lane_gap, moments_check, nets_of, rects, reference, route_plates, site, stack,
                         scratch, strap, unit_array, with_tools)

PLATE = ("capm",)             # a MIM unit's device area: its capm plate


@block(io=Io(top=InOut, b0=InOut, b1=InOut, b2=InOut, b3=InOut))
class CapArray:
    """A 4-bit capacitor array: label k ('0'..'3') is bit k."""
    rows: tuple
    centroid: bool = False   # require equal bit centroids in the solver
    unit: Length = 2 * um
    apart: bool = True       # top-plate wiring clear of every bottom-plate wire (else real_common.route_plates)


def capacitor_binary_grid(lib, pdk):
    return _array(lib, pdk, CapArray, ("23332", "31013", "23332"))


def capacitor_binary_grid_predicates(cell):
    return [count_check(cell, PLATE, {"0": 1, "1": 2, "2": 4, "3": 8}),
            moments_check(cell, PLATE, ["0", "1", "2", "3"], 1, True), apart_check(cell), lead_check(cell),
            *extracted_lead_check(cell, {"0": 1, "1": 2, "2": 4, "3": 8})]


def capacitor_plate_overlap(lib, pdk):
    rows = ("23332", "31013", "23332")
    return lib.layout(CapArray(rows, centroid=True, apart=False)), mim_reference(rows, pdk), None


def capacitor_plate_overlap_predicates(cell):
    return [count_check(cell, PLATE, {"0": 1, "1": 2, "2": 4, "3": 8}),
            moments_check(cell, PLATE, ["0", "1", "2", "3"], 1, True), apart_check(cell, expected=False),
            *extracted_lead_check(cell, {"0": 1, "1": 2, "2": 4, "3": 8}, expected=False)]


# ------------------------------------------------ other label sets, one layout

@block(io=Io(top=InOut, bA=InOut, bB=InOut))
class PairArray(CapArray):
    """Two equal capacitors A and B (bottom plates bA, bB) on one common top plate."""


@block(io=Io(top=InOut, bA=InOut, bB=InOut, bC=InOut, bE=InOut))
class QuadArray(CapArray):
    """Four equal thermometer groups A, B, C, E on one common top plate."""


@block(io=Io(top=InOut, b0=InOut, b1=InOut, b2=InOut, b3=InOut, bD=InOut))
class DummyArray(CapArray):
    """The 4-bit array of CapArray plus dummy units D; the dummies' bottom plates are net bD (tie it to VSS)."""


@block(io=Io(top=InOut, b0=InOut, b1=InOut, bA=InOut, bB=InOut, bC=InOut, bE=InOut))
class SegmentedArray(CapArray):
    """A 2-bit binary segment (0, 1) and four thermometer groups (A, B, C, E) on one top plate."""


HALF, CLEAR = 500 * nm, 400 * nm   # half the met4 top-plate strap width; clearance past the bottom plates


def top_plate_apart(cell, units: list, net: str) -> None:
    """A common met4 top plate that never crosses a bottom-plate wire (DAC §II-A, IV-B Fig 9d:
    top and bottom wiring must not overlap, or code-dependent C_TB enters the ratio). One strap
    per column through its plate centres, the columns joined by a rail north of the array; the
    bottom-plate tabs and lanes sit east of the plates and below the array, so nothing crosses.
    Each strap runs on past the lowest plate as a dead-end stub, so every unit's met3 margin is
    crossed twice, north and south: equal lead overlap per unit (H §8.2.4 Fig 8.9B, rule C10)."""
    cols: dict[int, list] = {}
    for u in units:
        cols.setdefault(site(u)[1], []).append(u)
    rail = min(units, key=site).ports.n.top + CLEAR
    for c, us in sorted(cols.items()):
        low = max(us, key=site)
        x = us[0].ports.p.cx
        cell.box(f"{net}.col{c}", Span(x - HALF, x + HALF), Span(low.ports.n.bottom - CLEAR / 2, rail + 2 * HALF),
                 layer="met4", net=net)
    xs = [us[0].ports.p.cx for _, us in sorted(cols.items())]
    cell.box(f"{net}.rail", Span(xs[0] - HALF, xs[-1] + HALF), Span(rail, rail + 2 * HALF), layer="met4", net=net)


def bottom_lanes(cell, units: dict[str, list], *, lane=300 * nm, lane_pitch=700 * nm, bus=400 * nm,
                 bus_pitch=800 * nm, clear=CLEAR) -> dict:
    """The bottom-plate half of real_common.route_plates: a via2 stack into each unit's met3 tab,
    a met2 lane E into the column gap and S past the array, and a met1 bus per label below it.
    Returns {label: met1 bus Route}."""
    every = sorted((u for us in units.values() for u in us), key=site)
    rows = sorted({site(u)[0] for u in every})
    floor = max(every, key=site).ports.n.bottom
    labels = sorted(units)
    bus_y = {k: floor - clear - lane - bus_pitch * i for i, k in enumerate(labels)}
    lanes: dict[str, list] = {k: [] for k in labels}
    for u in sorted(every, key=lambda u: (site(u)[1], -site(u)[0])):  # lanes left to right
        r, n = rows.index(site(u)[0]), u.ports.n
        x = n.right + clear + lane_pitch * (len(rows) - 1 - r)
        stack(cell, f"v2.{u.name}", n.center, "met2", "met3")
        cell.route(f"lane.{u.name}", at=n.center, legs=[E(x), S(bus_y[label(u)])], layer="met2", width=lane,
                   net=f"b{label(u)}")
        stack(cell, f"v1.{u.name}", Point(x, bus_y[label(u)]))
        lanes[label(u)].append(x)
    return {k: cell.route(f"b{k}.m1", at=Point(xs[0], bus_y[k]), legs=[E(xs[-1]) if len(xs) > 1 else E(bus)],
                          layer="met1", width=bus, net=f"b{k}") for k, xs in lanes.items()}


def mim_array_layout(self: CapArray, cell):
    """Units on the pattern, the column gap sized to the row count; top plate by `top_plate_apart`
    and bottom plates by `bottom_lanes` (or both by `route_plates`, without `apart`); `top` is the
    first unit's plate."""
    units = unit_array(cell, MimCap(self.unit, self.unit), list(self.rows), gap=lane_gap(self.rows),
                       centroid=self.centroid)
    if self.apart:
        top_plate_apart(cell, [u for us in units.values() for u in us], "top")
        buses = bottom_lanes(cell, units)
    else:
        _, buses = route_plates(cell, units)
    cell.solve()
    first = min((u for us in units.values() for u in us), key=site)
    return Bundle(top=first.io.p, **{f"b{k}": r.shape for k, r in buses.items()})


for _t in (CapArray, PairArray, QuadArray, DummyArray, SegmentedArray):
    layout(_t, SKY130)(mim_array_layout)


def mim_reference(rows, pdk, unit=2.0):
    """One MIM per unit: label k's bottom plates are b<k>, every top plate is `top`."""
    labels = sorted(set("".join(rows)) - {"."})
    n = "".join(rows).count
    return reference(pdk, ("top", *(f"b{k}" for k in labels)),
                     [(MIM, ("top", f"b{k}"), dict(w=unit, l=unit), n(k)) for k in labels])


def _array(lib, pdk, blk, rows, centroid=True):
    return lib.layout(blk(rows, centroid=centroid)), mim_reference(rows, pdk), None


# ----------------------------------------------------------- predicates

def plate(u, layer: str = "met4") -> str:
    """The flat row name of MIM unit `u`'s top (met4) or bottom (met3) plate."""
    return f"{u.name}/{next(s.name for s in u.cell.shapes if s.layer == layer)}"


def plates_check(cell, label_net: dict[str, str], layer: str = "met4") -> dict:
    """Each label's unit plates (met4 top, met3 bottom) sit on the net given, through the drawn metal."""
    names = {plate(u, layer): u.name.split(".")[1] for u in cell.insts
             if u.name.startswith("unit.") and u.name.split(".")[1] in label_net}
    got = nets_of(cell, names)
    actual = {k: sorted({n for s, lab in names.items() if lab == k for n in got[s]}) for k in label_net}
    what = "top" if layer == "met4" else "bottom"
    return check(f"unit {what} plates on their nets", {k: [v] for k, v in label_net.items()}, actual,
                 f"{len(names)} plates")


def plate_overlaps(cell) -> tuple[int, dict[str, int]]:
    """(plan-view area where top-plate wiring crosses bottom-plate wiring, unit -> area of top-plate
    wiring over that unit's own bottom-plate margin), nm². Top-plate wiring: met4 on a t* net
    (top, tl, tm) off the capm plates; bottom-plate wiring: metal on a b* net off every unit's
    bottom plate (capm grown by capm.3): the tabs, lanes, vias and buses. Nets through the drawn
    metal (rla.connect)."""
    rows, out, of = components(cell)

    def on(r, prefix):
        return r["name"] in of and any(n.startswith(prefix) for n in out["components"][of[r["name"]]]["nets"])
    capm = [r for r in rows if r["layer"] == "capm"]
    m = rule("capm.3") * nm
    top = region.subtract([r for r in rows if r["layer"] == "met4" and on(r, "t")], capm)
    bottom = region.subtract([r for r in rows if r["layer"] in ("met1", "met2", "met3") and on(r, "b")],
                             region.offset(capm, m))
    cross = region.area(region.intersect(top, bottom)) if top and bottom else 0
    own = {}
    for u in cell.insts:
        if u.name.startswith("unit."):
            c = [r for _, r in drawn(cell, u.name, layer="capm")]
            own[u.name] = region.area(region.intersect(top, region.subtract(region.offset(c, m), c))) if top else 0
    return cross, own


def parasitics(cell, pdk) -> dict[tuple[str, str], float]:
    """Magic's parasitic capacitances of `cell` (fF), {(net, net): C} with the net names sorted;
    the substrate is VSUBS. Extraction as rla.verify's LVS step, but `ext2spice cthresh 0` keeps
    every coupling and area cap. ponytail: built from rla.verify's private _prepare/_read/_magic;
    a `parasitic_job` in rla.verify is the upgrade."""
    import re
    from rla import verify as V
    work = scratch("ext")
    top, gds = V._prepare(cell, work, "top", None)
    out = f"{work}/parasitic.spice"
    tcl = (f"{V._read(cell, gds)}\nload {top}\nselect top cell\nextract do local\nextract all\n"
           f"ext2spice cthresh 0\next2spice -o {{{out}}}\nquit -noprompt\n")
    V.run(V._magic("parasitic", pdk, work, tcl, gds, [out]))
    with open(out, encoding="utf-8") as f:
        caps = re.findall(r"^C\d+ (\S+) (\S+) ([\d.e+-]+)f", f.read(), re.M)
    return {tuple(sorted((a, b))): float(c) for a, b, c in caps}


SPREAD = 0.05   # fF: top-to-bit parasitic per unit, max - min (about 0.6 % of a 2 µm MIM unit)


def extracted_lead_check(cell, counts: dict[str, int], expected: bool = True) -> list[dict]:
    """With the tools: Magic's parasitic C between the top plate and each bit's bottom net, per
    unit of that bit, agrees across bits within SPREAD (H rule C10: lead C enters the ratio)."""
    if (pdk := with_tools()) is None:
        return []
    c = parasitics(cell, pdk)
    per = {k: c.get(tuple(sorted(("top", f"b{k}"))), 0.0) / n for k, n in counts.items()}
    spread = max(per.values()) - min(per.values())
    return [check(f"extracted top-to-bit parasitic per unit within {SPREAD} fF across bits", expected,
                  spread <= SPREAD, f"fF per unit {({k: round(v, 4) for k, v in per.items()})}, spread {spread:.4f}")]


def apart_check(cell, expected: bool = True) -> dict:
    """DAC §II-A, IV-B (Fig 9d); CCR Fig 4: top-plate and bottom-plate wiring never overlap."""
    cross, _ = plate_overlaps(cell)
    return check("top-plate wiring crosses no bottom-plate wire", expected, cross == 0,
                 f"plan-view top-over-bottom wiring area {cross} nm² (C_TB, code-dependent in a DAC)")


def lead_check(cell) -> dict:
    """H §8.2.4 Fig 8.9, rule C10: every unit sees the same top-plate lead over its bottom plate."""
    _, own = plate_overlaps(cell)
    return check("every unit's top lead crosses its bottom plate equally", 1, len(set(own.values())),
                 f"top-lead-over-own-bottom-plate areas {sorted(set(own.values()))} nm² over {len(own)} units")


# ------------------------------------------------------------ split DAC

@block(io=Io(tl=InOut, tm=InOut, bA=InOut, bB=InOut, bP=InOut, bQ=InOut))
class SplitDac:
    """A split capacitor DAC in one row: the LSB array (A, B; top plate tl), the bridge capacitor X
    (top plate on tl, bottom plate on tm) and the MSB array (P, Q; top plate tm)."""
    rows: tuple = ("ABAXPQQP",)
    unit: Length = 2 * um


@layout(SplitDac, SKY130)
def split_dac_layout(self: SplitDac, cell):
    units = unit_array(cell, MimCap(self.unit, self.unit), list(self.rows), gap=lane_gap(self.rows))
    lsb, msb, x = {k: units[k] for k in "AB"}, {k: units[k] for k in "PQ"}, units["X"][0]
    top_plate_apart(cell, [*lsb["A"], *lsb["B"], x], "tl")    # the bridge's top plate on the LSB rail
    top_plate_apart(cell, [*msb["P"], *msb["Q"]], "tm")
    lsb_bus, msb_bus = bottom_lanes(cell, lsb), bottom_lanes(cell, msb)
    cell.solve()
    # The bridge's bottom plate (its met3 tab) up to tm: met4 over the tab, met4.2 clear of the
    # bridge's own plate, north to the MSB rail and along it; via3 where it overlaps the tab.
    plate, tab, p0 = x.io.p.bbox, x.io.n.bbox, msb["P"][0].io.p.bbox
    rail, l = tab.t + CLEAR.int(), plate.r + rule("met4.2")
    m4 = cell.draw(Shape("met4", Rect(l, tab.b, tab.r, rail + 2 * HALF.int()), net="tm", name="tm.bridge"))
    cell.draw(Shape("met4", Rect(l, rail, (p0.l + p0.r) // 2, rail + 2 * HALF.int()), net="tm", name="tm.link"))
    cell.vias("tm.v3", bottom=tab, top=Rect(l, tab.b, tab.r, tab.t), cut=200 * nm, space=200 * nm, enclosure=100 * nm,
              layer="via3", net="tm")
    return Bundle(tl=lsb["A"][0].io.p, tm=m4, **{f"b{k}": r.shape for k, r in {**lsb_bus, **msb_bus}.items()})


def capacitor_split_dac(lib, pdk):
    unit = dict(w=2.0, l=2.0)
    ref = reference(pdk, ("tl", "tm", "bA", "bB", "bP", "bQ"), [
        (MIM, ("tl", "bA"), unit, 2), (MIM, ("tl", "bB"), unit, 1), (MIM, ("tl", "tm"), unit, 1),
        (MIM, ("tm", "bP"), unit, 2), (MIM, ("tm", "bQ"), unit, 2)])
    return lib.layout(SplitDac()), ref, None


def capacitor_split_dac_predicates(cell):
    x = next(u for u in cell.insts if u.name.startswith("unit.X."))
    got = nets_of(cell, [plate(x), plate(x, "met3")])
    return [moments_check(cell, PLATE, ["A", "B"], 1, True),
            moments_check(cell, PLATE, ["P", "Q"], 1, True),
            plates_check(cell, {"A": "tl", "B": "tl", "P": "tm", "Q": "tm"}),
            check("bridge: top plate on tl, bottom plate on tm", [["tl"], ["tm"]], list(got.values()),
                  "the bridge is a capacitor edge between the arrays' top plates, not a short"),
            apart_check(cell)]


# --------------------------------------------------------- single MIM

def mim_capacitor(lib, pdk):
    blk = MimCap(5 * um, 4 * um)
    return lib.layout(blk), reference(pdk, ("p", "n"), [(MIM, ("p", "n"), dict(w=5.0, l=4.0), 1)]), None


def margin(outer: Rect, inner: Rect) -> int:
    """The least distance from an edge of `inner` out to `outer`'s (negative: not enclosed)."""
    return min(inner.l - outer.l, inner.b - outer.b, outer.r - inner.r, outer.t - inner.t)


def mim_capacitor_predicates(cell):
    rows = flatten(cell)
    capm, m3 = bound(rects(rows, "capm")), bound(rects(rows, "met3"))
    got = nets_of(cell, ["port.p", "port.n"])
    return [check("met3 bottom plate encloses capm by capm.3", True, margin(m3, capm) >= rule("capm.3"),
                  f"margin {margin(m3, capm)} nm, capm.3 = {rule('capm.3')} nm"),
            check("capm area, nm²", 5000 * 4000, (capm.r - capm.l) * (capm.t - capm.b)),
            check("top and bottom plates on separate nets", [["p"], ["n"]], list(got.values()))]


# --------------------------------------------------------- shielded MIM

@block(io=Io(top=InOut, bot=InOut, VSS=InOut))
class ShieldedMim:
    """A MIM capacitor over a met1 shield plate (VSS) `margin` past the capm plate on every side."""
    w: Length = 4 * um
    l: Length = 4 * um
    margin: Length = 3 * um   # H §8.3.2 C8 and layout-constraints C6: a shield 3-5 µm past the plate takes the fringe


@layout(ShieldedMim, SKY130)
def shielded_mim_layout(self: ShieldedMim, cell):
    cap = cell.instance(cell.lib.layout(MimCap(self.w, self.l)), "cap")
    p = cap.io.p.bbox
    m = self.margin.int()
    shield = cell.draw(Shape("met1", Rect(p.l - m, p.b - m, p.r + m, p.t + m), net="VSS", name="shield"))
    return Bundle(top=cap.io.p, bot=cap.io.n, VSS=shield)


def shielded_capacitor(lib, pdk):
    ref = reference(pdk, ("top", "bot", "VSS"), [(MIM, ("top", "bot"), dict(w=4.0, l=4.0), 1)])
    return lib.layout(ShieldedMim()), ref, None


def shielded_capacitor_predicates(cell):
    rows = flatten(cell)
    capm, shield = bound(rects(rows, "capm")), bound(rects(rows, "met1"))
    got = nets_of(cell, ["port.top", "port.bot", "port.VSS"])
    return [check("met1 shield encloses the capm plate by 3 µm", 3000, margin(shield, capm), "nm"),
            check("shield net separate from both plates", [["top"], ["bot"], ["VSS"]], list(got.values()))]


# ------------------------------------------------- plate orientation

@block(io=Io(inp=InOut, inn=InOut, gp=InOut, gn=InOut))
class CouplingPair:
    """Two AC-coupling MimCap(w, w) units from driven inputs (inp, inn) to high-impedance nodes (gp, gn).
    With `bottom_driven` each bottom plate (met3, the plate nearer the substrate) is on the driven side
    and each top plate (met4) on the high-impedance side; otherwise the plates are swapped."""
    w: Length = 4 * um
    bottom_driven: bool = True


@layout(CouplingPair, SKY130)
def coupling_pair_layout(self: CouplingPair, cell):
    units = unit_array(cell, MimCap(self.w, self.w), ["PN"], gap=(1200 * nm, 0 * nm))
    cell.solve()
    io = {}
    for k, (drv, hiz) in (("P", ("inp", "gp")), ("N", ("inn", "gn"))):
        u = units[k][0].io
        io[drv], io[hiz] = (u.n, u.p) if self.bottom_driven else (u.p, u.n)
    return Bundle(**io)


def _coupling(lib, pdk, bottom_driven):
    """The reference is the designer's: top plates (MIM c0) on gp, gn; bottom plates (c1) on inp, inn."""
    ref = reference(pdk, ("inp", "inn", "gp", "gn"),
                    [(MIM, ("gp", "inp"), dict(w=4.0, l=4.0), 1), (MIM, ("gn", "inn"), dict(w=4.0, l=4.0), 1)])
    return lib.layout(CouplingPair(bottom_driven=bottom_driven)), ref, None


def cap_plate_orientation(lib, pdk):
    return _coupling(lib, pdk, True)


def cap_plate_swapped(lib, pdk):
    return _coupling(lib, pdk, False)


def orientation_check(cell, high_z=("gp", "gn"), expected: bool = True) -> dict:
    """H §8.3.2 rule C6 (p.422), §7.1.3; Charbon ch7 §4.1: the bottom plate, which carries the larger
    parasitic to the substrate, goes to the low-impedance (driven) node, never to a high-Z one."""
    us = [u for u in cell.insts if u.name.startswith("unit.")]
    got = nets_of(cell, [plate(u, "met3") for u in us])
    bottoms = sorted(n for ns in got.values() for n in ns)
    return check("no high-impedance node on a bottom (met3) plate", expected, not set(bottoms) & set(high_z),
                 f"bottom plates on {bottoms}; high-Z nodes {list(high_z)}")


def substrate_check(cell, expected: bool = True) -> list[dict]:
    """With the tools: Magic's extracted C to the substrate is smaller on each high-Z node than on
    its driven node."""
    if (pdk := with_tools()) is None:
        return []
    c = parasitics(cell, pdk)
    sub = {n: c.get(tuple(sorted((n, "VSUBS"))), 0.0) for n in ("inp", "inn", "gp", "gn")}
    return [check("extracted C to substrate: high-Z node < its driven node", expected,
                  sub["gp"] < sub["inp"] and sub["gn"] < sub["inn"], f"fF {sub}")]


def cap_plate_orientation_predicates(cell):
    return [orientation_check(cell), count_check(cell, PLATE, {"P": 1, "N": 1}), *substrate_check(cell)]


def cap_plate_swapped_predicates(cell):
    return [orientation_check(cell, expected=False), count_check(cell, PLATE, {"P": 1, "N": 1}),
            *substrate_check(cell, expected=False)]


# ------------------------------------------------ non-integer ratio

@block(io=Io(pa=InOut, na=InOut, pb=InOut, nb=InOut))
class RatioPair:
    """A square MimCap(s, s) (A) and a MimCap(w, l) (B) side by side, bottoms aligned."""
    w: Length
    l: Length
    s: Length = 4 * um


@layout(RatioPair, SKY130)
def ratio_pair_layout(self: RatioPair, cell):
    a = cell.instance(cell.lib.layout(MimCap(self.s, self.s)), "unit.A.0.0")
    b = cell.instance(cell.lib.layout(MimCap(self.w, self.l)), "unit.B.0.1")
    cell.require(b.free().ll == a.ll + vec((a.bbox.r - a.bbox.l + 1200) * nm, 0 * nm))
    cell.solve()
    return Bundle(pa=a.io.p, na=a.io.n, pb=b.io.p, nb=b.io.n)


def equal_ap(s: int, r) -> tuple[int, int]:
    """H §8.1 Fig 8.2, eqs 8.19-8.20 (after Tsividis): the rectangle of area r·s² with the square's
    area/periphery ratio s/4: L, W = s(r ± sqrt(r(r - 1))), on the 5 nm grid."""
    d = (r * (r - 1)) ** 0.5
    return tuple(round(s * (r + k * d) / 5) * 5 for k in (1, -1))


RATIO = 1.3
AP = equal_ap(4000, RATIO)                     # (7700, 2700) nm
SCALED = round(4000 * RATIO ** 0.5 / 5) * 5    # 4560 nm: the scaled square


def _ratio(lib, pdk, w, l):
    ref = reference(pdk, ("pa", "na", "pb", "nb"), [(MIM, ("pa", "na"), dict(w=4.0, l=4.0), 1),
                                                    (MIM, ("pb", "nb"), dict(w=w / 1000, l=l / 1000), 1)])
    return lib.layout(RatioPair(w * nm, l * nm)), ref, None


def capacitor_noninteger_ratio(lib, pdk):
    return _ratio(lib, pdk, *AP)


def capacitor_noninteger_scaled(lib, pdk):
    return _ratio(lib, pdk, SCALED, SCALED)


def ap_checks(cell, expected: bool = True) -> list[dict]:
    """Area ratio and area/periphery of the drawn capm plates."""
    r = {label(u): drawn(cell, u.name, layer="capm")[0][1] for u in cell.insts if u.name.startswith("unit.")}
    area = {k: (x.r - x.l) * (x.t - x.b) for k, x in r.items()}
    ap = {k: F(area[k], 2 * (x.r - x.l + x.t - x.b)) for k, x in r.items()}
    ratio, dap = F(area["B"], area["A"]), ap["B"] / ap["A"] - 1
    return [check(f"area ratio B : A = {RATIO} within 0.1 %", True, abs(ratio / F(RATIO) - 1) < F(1, 1000),
                  f"{float(ratio):.5f}; B {r['B'].r - r['B'].l} × {r['B'].t - r['B'].b} nm"),
            check("equal area/periphery (edge bias cancels in the ratio)", expected, abs(dap) < F(1, 1000),
                  f"A/P of B / A − 1 = {float(dap) * 100:.3f} %")]


def capacitor_noninteger_ratio_predicates(cell):
    return ap_checks(cell)


def capacitor_noninteger_scaled_predicates(cell):
    return ap_checks(cell, expected=False)


# ------------------------------------------------------- MOM (cap_vpp)

VPP = "sky130_fd_pr__cap_vpp_08p6x07p8_m1m2m3_shieldl1"


@block(io=Io(c0=InOut, c1=InOut, b=InOut))
class MomCap:
    """The PDK's fixed interdigitated MOM capacitor `name` (sky130_fd_pr.gds), placed as its own structure."""
    name: str = VPP


@layout(MomCap, SKY130)
def mom_cap_layout(self: MomCap, cell):
    vpp = cell.instance(fixed(self.name), "vpp")
    io = vpp.io
    return Bundle(c0=io.C0, c1=io.C1, b=io.SUB)


def mom_capacitor(lib, pdk):
    return lib.layout(MomCap()), reference(pdk, ("c0", "c1", "b"), [(VPP, ("c0", "c1", "b"), {}, 1)]), None


def _gap(a, b) -> int:
    """The least distance between shapes `a` and `b` (rows), nm: the largest d with no overlap of both grown d/2."""
    lo, hi = 0, 2000
    while hi - lo > 10:   # grown by multiples of 5 nm (the grid)
        mid = (lo + hi) // 20 * 10
        touching = region.area(region.intersect(region.offset(a, mid // 2 * nm), region.offset(b, mid // 2 * nm)))
        lo, hi = (lo, mid) if touching else (mid, hi)
    return lo


def mom_capacitor_predicates(cell):
    rows = {r["name"]: r for r in connect.rows_of(cell)}
    out = connect.extract(list(rows.values()))
    comb = {c["nets"][0]: [rows[s] for s in c["shapes"]] for c in out["components"] if c["nets"] in (["c0"], ["c1"])}
    bb = cell.bbox
    cut = Rect(bb.l, bb.b + (bb.t - bb.b) // 4, bb.r, bb.b + (bb.t - bb.b) // 4 + 5)
    # met3 is the plain interdigitated level (met1 has a c1 spine down the middle with fingers on both sides).
    order = [k for _, k in sorted((s.bbox.l, k) for k in comb
                                  for s in region.intersect([x for x in comb[k] if x["layer"] == "met3"], [cut]))]
    m2 = {k: [x for x in comb[k] if x["layer"] == "met2"] for k in comb}
    gap, m2_space = _gap(m2["c0"], m2["c1"]), rule("met2.2")
    return [check("combs c0 and c1: two components, no short", (["c0", "c1"], []), (sorted(comb), out["shorts"])),
            check("met3 fingers alternate c0/c1 across the cell", True,
                  len(order) > 2 and all(a != b for a, b in zip(order, order[1:])),
                  f"{len(order)} pieces on a line across the cell: {''.join(k[1] for k in order)}"),
            check(f"met2 fingers closer than met2.2 ({m2_space} nm): the vpp cell's own spacing", True,
                  0 < gap < m2_space, f"least c0-c1 met2 gap {gap} nm (to 10 nm); DRC clean under the cell's marker")]


# --------------------------------------------------------- MOS varactor

@block(io=Io(c0=InOut, c1=InOut, b=InOut))
class VaractorArray:
    """`n` Varactor(w, l) units in a row, wells abutted: gates (c0) and taps (c1) strapped on met1."""
    n: int = 4
    w: Length = 1 * um
    l: Length = 500 * nm


@layout(VaractorArray, SKY130)
def varactor_array_layout(self: VaractorArray, cell):
    row = unit_array(cell, Varactor(self.w, self.l), ["G" * self.n], gap=(0 * nm, 0 * nm))["G"]
    c0 = strap(cell, "c0", [u.ports.c0 for u in row], row[0].ports.c0.cy, net="c0")
    c1 = strap(cell, "c1", [u.ports.c1 for u in row], row[0].ports.c1.cy, net="c1")
    tap = cell.generate(PtapTile(1, 1), "btap").free()   # b (the substrate) pinned on a real tap, not the well
    cell.require(Point(tap.cx, tap.cy) == Point(row[0].ll.x - 1500 * nm, row[0].ports.c0.cy))
    cell.solve()
    return Bundle(c0=c0.shape, c1=c1.shape, b=tap.io.vnb)


def mos_varactor(lib, pdk):
    ref = reference(pdk, ("c0", "c1", "b"), [("sky130_fd_pr__cap_var_lvt", ("c0", "c1", "b"), dict(w=1.0, l=0.5), 4)])
    return lib.layout(VaractorArray()), ref, None


def mos_varactor_predicates(cell):
    gates = sorted(x for x, _ in centres(cell, ("poly", "tap"))["G"])
    steps = {b - a for a, b in zip(gates, gates[1:])}
    return [count_check(cell, ("poly", "tap"), {"G": 4}),
            check("gates on one pitch over the taps", 1, len(steps),
                  f"pitch {[int(x) for x in steps]} nm, gate l = 500 nm")]


# ------------------------------------------------------- pattern cases

def capacitor_binary_dummy(lib, pdk):
    return _array(lib, pdk, DummyArray, ("DDDDDDD", "D23332D", "D31013D", "D23332D", "DDDDDDD"))


def capacitor_binary_dummy_predicates(cell):
    return [count_check(cell, PLATE, {"0": 1, "1": 2, "2": 4, "3": 8, "D": 20}),
            moments_check(cell, PLATE, ["0", "1", "2", "3"], 1, True),
            border_check(cell, PLATE), apart_check(cell)]


def capacitor_chessboard(lib, pdk):
    return _array(lib, pdk, PairArray, ("ABAB", "BABA", "ABAB", "BABA"))


def capacitor_chessboard_predicates(cell):
    return [count_check(cell, PLATE, {"A": 8, "B": 8}), moments_check(cell, PLATE, ["A", "B"], 1, True),
            alternation_check(cell, PLATE)]


def capacitor_block_chessboard(lib, pdk):
    return _array(lib, pdk, PairArray, ("AABB", "AABB", "BBAA", "BBAA"))


def capacitor_block_chessboard_predicates(cell):
    return [count_check(cell, PLATE, {"A": 8, "B": 8}), moments_check(cell, PLATE, ["A", "B"], 1, True)]


def capacitor_concentric(lib, pdk):
    return _array(lib, pdk, PairArray, ("AAAA", "ABBA", "ABBA", "AAAA"))


def capacitor_concentric_predicates(cell):
    return [count_check(cell, PLATE, {"A": 12, "B": 4}), moments_check(cell, PLATE, ["A", "B"], 1, True),
            moments_check(cell, PLATE, ["A", "B"], 2, False)]


def capacitor_clustered(lib, pdk):
    return _array(lib, pdk, PairArray, ("AAAA", "AAAA", "BBBB", "BBBB"), centroid=False)


def capacitor_clustered_predicates(cell):
    return [count_check(cell, PLATE, {"A": 8, "B": 8}), moments_check(cell, PLATE, ["A", "B"], 1, False)]


def capacitor_thermometer(lib, pdk):
    return _array(lib, pdk, QuadArray, ("ABCE", "ECBA"))


def capacitor_thermometer_predicates(cell):
    return [count_check(cell, PLATE, {k: 2 for k in "ABCE"}), moments_check(cell, PLATE, list("ABCE"), 1, True)]


def capacitor_termination_split(lib, pdk):
    return _array(lib, pdk, PairArray, ("ABBA",))


def capacitor_termination_split_predicates(cell):
    return [count_check(cell, PLATE, {"A": 2, "B": 2}), moments_check(cell, PLATE, ["A", "B"], 1, True)]


def capacitor_spiral_pairing(lib, pdk):
    # capacitors/sky130.py SPIRAL_ORDER: point-reflected pairs in spiral order, two pairs per group.
    return _array(lib, pdk, QuadArray, ("AABB", "CEEC", "CEEC", "BBAA"))


def capacitor_spiral_pairing_predicates(cell):
    return [count_check(cell, PLATE, {k: 4 for k in "ABCE"}), moments_check(cell, PLATE, list("ABCE"), 1, True)]


def capacitor_segmented_dac(lib, pdk):
    return _array(lib, pdk, SegmentedArray, ("ABCE.101", "ECBA"), centroid=False)


def capacitor_segmented_dac_predicates(cell):
    return [count_check(cell, PLATE, {"0": 1, "1": 2, "A": 2, "B": 2, "C": 2, "E": 2}),
            moments_check(cell, PLATE, ["0", "1"], 1, True),
            moments_check(cell, PLATE, list("ABCE"), 1, True)]


def capacitor_common_top_plate(lib, pdk):
    return _array(lib, pdk, PairArray, ("ABBA",))


def capacitor_common_top_plate_predicates(cell):
    return [moments_check(cell, PLATE, ["A", "B"], 1, True),
            plates_check(cell, {"A": "top", "B": "top"}),
            plates_check(cell, {"A": "bA", "B": "bB"}, "met3"), apart_check(cell), lead_check(cell)]

REAL = {
    "capacitor-binary-grid": {
        "title": "4-bit binary MIM capacitor DAC",
        "about": "Fifteen MimCap(2 µm × 2 µm) units on the atlas pattern 23332 / 31013 / 23332 (bit k has 2^k units), "
                 "centroids required equal in the solver. One met4 strap per column joins the top plates to a rail "
                 "north of the array, so no top-plate wire crosses a bottom-plate wire (DAC §II-A, IV-B Fig 9d) and every "
                 "unit's top lead crosses its own bottom plate equally (H §8.2.4 Fig 8.9B: a dead-end stub past the "
                 "lowest plate); each unit's met3 tab drops through a via2 to a met2 lane in the column gap and down "
                 "to its bit's met1 bus. With the tools, Magic's extracted top-to-bit parasitic per unit agrees across"
                 " the bits within 0.05 fF (0.63-0.66 fF).",
        "build": capacitor_binary_grid,
        "show": ("CapArray", "mim_array_layout", "capacitor_binary_grid"),
        "expect": CLEAN,
        "predicates": capacitor_binary_grid_predicates,
    },
    "capacitor-binary-dummy": {
        "title": "4-bit MIM DAC inside a dummy ring",
        "about": "The binary grid of capacitor-binary-grid (23332 / 31013 / 23332) inside a ring of 20 dummy MimCap(2 "
                 "µm × 2 µm) units; 35 units, centroids required equal in the solver. The dummies are real MIMs on the"
                 " common top plate with their own bottom-plate net bD (tie it to VSS), so LVS sees them. One met4 "
                 "strap per column joins the top plates to a rail north of the array, so no top-plate wire crosses a "
                 "bottom-plate wire (DAC §II-A, IV-B Fig 9d) and every unit's top lead crosses its own bottom plate equally"
                 " (H §8.2.4 Fig 8.9B: a dead-end stub past the lowest plate); each unit's met3 tab drops through a "
                 "via2 to a met2 lane in the column gap and down to its group's met1 bus (bottom_lanes).",
        "build": capacitor_binary_dummy,
        "show": ("DummyArray", "mim_array_layout", "capacitor_binary_dummy"),
        "expect": CLEAN,
        "predicates": capacitor_binary_dummy_predicates,
    },
    "capacitor-chessboard": {
        "title": "Checkerboard MIM pair, 4×4",
        "about": "Sixteen MimCap(2 µm × 2 µm) units, A and B alternating in x and y (ABAB / BABA / ...), centroids "
                 "required equal. One met4 strap per column joins the top plates to a rail north of the array, so no "
                 "top-plate wire crosses a bottom-plate wire (DAC §II-A, IV-B Fig 9d) and every unit's top lead crosses its"
                 " own bottom plate equally (H §8.2.4 Fig 8.9B: a dead-end stub past the lowest plate); each unit's "
                 "met3 tab drops through a via2 to a met2 lane in the column gap and down to its group's met1 bus "
                 "(bottom_lanes).",
        "build": capacitor_chessboard,
        "show": ("PairArray", "mim_array_layout", "capacitor_chessboard"),
        "expect": CLEAN,
        "predicates": capacitor_chessboard_predicates,
    },
    "capacitor-block-chessboard": {
        "title": "Block checkerboard MIM pair, 4×4",
        "about": "Sixteen MimCap(2 µm × 2 µm) units in 2×2 blocks (AABB / AABB / BBAA / BBAA), centroids required "
                 "equal. One met4 strap per column joins the top plates to a rail north of the array, so no top-plate "
                 "wire crosses a bottom-plate wire (DAC §II-A, IV-B Fig 9d) and every unit's top lead crosses its own "
                 "bottom plate equally (H §8.2.4 Fig 8.9B: a dead-end stub past the lowest plate); each unit's met3 "
                 "tab drops through a via2 to a met2 lane in the column gap and down to its group's met1 bus "
                 "(bottom_lanes).",
        "build": capacitor_block_chessboard,
        "show": ("PairArray", "mim_array_layout", "capacitor_block_chessboard"),
        "expect": CLEAN,
        "predicates": capacitor_block_chessboard_predicates,
    },
    "capacitor-concentric": {
        "title": "Concentric MIM pair, 4×4",
        "about": "Sixteen MimCap(2 µm × 2 µm) units: B is the inner 2×2, A the ring of twelve around it. Centroids "
                 "equal (required in the solver); the second moments differ, the expected negative. One met4 strap per"
                 " column joins the top plates to a rail north of the array, so no top-plate wire crosses a "
                 "bottom-plate wire (DAC §II-A, IV-B Fig 9d) and every unit's top lead crosses its own bottom plate equally"
                 " (H §8.2.4 Fig 8.9B: a dead-end stub past the lowest plate); each unit's met3 tab drops through a "
                 "via2 to a met2 lane in the column gap and down to its group's met1 bus (bottom_lanes).",
        "build": capacitor_concentric,
        "show": ("PairArray", "mim_array_layout", "capacitor_concentric"),
        "expect": CLEAN,
        "predicates": capacitor_concentric_predicates,
    },
    "capacitor-clustered": {
        "title": "Clustered MIM pair, 4×4 (expected negative)",
        "about": "Sixteen MimCap(2 µm × 2 µm) units, A in the top two rows and B in the bottom two, placed without a "
                 "centroid requirement. DRC and LVS are clean; the first moments differ, which is the case's point (a "
                 "large first-gradient error). One met4 strap per column joins the top plates to a rail north of the "
                 "array, so no top-plate wire crosses a bottom-plate wire (DAC §II-A, IV-B Fig 9d) and every unit's top "
                 "lead crosses its own bottom plate equally (H §8.2.4 Fig 8.9B: a dead-end stub past the lowest "
                 "plate); each unit's met3 tab drops through a via2 to a met2 lane in the column gap and down to its "
                 "group's met1 bus (bottom_lanes).",
        "build": capacitor_clustered,
        "show": ("PairArray", "mim_array_layout", "capacitor_clustered"),
        "expect": CLEAN,
        "predicates": capacitor_clustered_predicates,
    },
    "capacitor-thermometer": {
        "title": "Thermometer MIM groups ABCE / ECBA",
        "about": "Eight MimCap(2 µm × 2 µm) units, four equal thermometer groups, each a point-mirrored pair; all four"
                 " centroids required equal. One met4 strap per column joins the top plates to a rail north of the "
                 "array, so no top-plate wire crosses a bottom-plate wire (DAC §II-A, IV-B Fig 9d) and every unit's top "
                 "lead crosses its own bottom plate equally (H §8.2.4 Fig 8.9B: a dead-end stub past the lowest "
                 "plate); each unit's met3 tab drops through a via2 to a met2 lane in the column gap and down to its "
                 "group's met1 bus (bottom_lanes).",
        "build": capacitor_thermometer,
        "show": ("QuadArray", "mim_array_layout", "capacitor_thermometer"),
        "expect": CLEAN,
        "predicates": capacitor_thermometer_predicates,
    },
    "capacitor-termination-split": {
        "title": "LSB and termination split in two, ABBA",
        "about": "Four MimCap(2 µm × 2 µm) units: the LSB (A) and the termination (B) capacitor are two units each, so"
                 " ABBA gives them one centroid (required in the solver). One met4 strap per column joins the top "
                 "plates to a rail north of the array, so no top-plate wire crosses a bottom-plate wire (DAC §II-A, IV-B "
                 "Fig 9d) and every unit's top lead crosses its own bottom plate equally (H §8.2.4 Fig 8.9B: a "
                 "dead-end stub past the lowest plate); each unit's met3 tab drops through a via2 to a met2 lane in "
                 "the column gap and down to its group's met1 bus (bottom_lanes).",
        "build": capacitor_termination_split,
        "show": ("PairArray", "mim_array_layout", "capacitor_termination_split"),
        "expect": CLEAN,
        "predicates": capacitor_termination_split_predicates,
    },
    "capacitor-spiral-pairing": {
        "title": "Spiral-paired MIM groups, 4×4",
        "about": "Sixteen MimCap(2 µm × 2 µm) units from capacitors/sky130.py's spiral order (AABB / CEEC / CEEC / "
                 "BBAA): each site and its point reflection form a pair, two pairs per group; all four centroids "
                 "required equal. One met4 strap per column joins the top plates to a rail north of the array, so no "
                 "top-plate wire crosses a bottom-plate wire (DAC §II-A, IV-B Fig 9d) and every unit's top lead crosses its"
                 " own bottom plate equally (H §8.2.4 Fig 8.9B: a dead-end stub past the lowest plate); each unit's "
                 "met3 tab drops through a via2 to a met2 lane in the column gap and down to its group's met1 bus "
                 "(bottom_lanes).",
        "build": capacitor_spiral_pairing,
        "show": ("QuadArray", "mim_array_layout", "capacitor_spiral_pairing"),
        "expect": CLEAN,
        "predicates": capacitor_spiral_pairing_predicates,
    },
    "capacitor-segmented-dac": {
        "title": "Segmented MIM DAC: binary 0, 1 beside thermometer ABCE",
        "about": "Eleven MimCap(2 µm × 2 µm) units on one common top plate: a 2-bit binary segment (101: bit 1 two "
                 "units around bit 0) and the ABCE / ECBA thermometer segment, an empty site between them. The two "
                 "segments share one grid, so the solver is not asked for one centroid over both; each segment's "
                 "centroids are measured equal. One met4 strap per column joins the top plates to a rail north of the "
                 "array, so no top-plate wire crosses a bottom-plate wire (DAC §II-A, IV-B Fig 9d) and every unit's top "
                 "lead crosses its own bottom plate equally (H §8.2.4 Fig 8.9B: a dead-end stub past the lowest "
                 "plate); each unit's met3 tab drops through a via2 to a met2 lane in the column gap and down to its "
                 "group's met1 bus (bottom_lanes).",
        "build": capacitor_segmented_dac,
        "show": ("SegmentedArray", "mim_array_layout", "capacitor_segmented_dac"),
        "expect": CLEAN,
        "predicates": capacitor_segmented_dac_predicates,
    },
    "capacitor-split-dac": {
        "title": "Split MIM DAC with a bridge capacitor",
        "about": "One row of MimCap(2 µm × 2 µm) units: LSB array ABA (top plate tl), the bridge capacitor X, MSB "
                 "array PQQP (top plate tm). The LSB met4 strap runs on over the bridge's top plate; the bridge's met3"
                 " tab goes up through via3 to a met4 bar into the MSB top plate, so the bridge is a capacitor from tl"
                 " to tm in LVS. Each array's bottom plates go to their own buses (route_plates per array).",
        "build": capacitor_split_dac,
        "show": ("SplitDac", "split_dac_layout", "capacitor_split_dac"),
        "expect": CLEAN,
        "predicates": capacitor_split_dac_predicates,
    },
    "mim-capacitor": {
        "title": "One MIM capacitor, 5 µm × 4 µm",
        "about": "MimCap(5 µm, 4 µm): the capm plate on a met3 bottom plate (capm.3 surround, 1 µm terminal tab), met4"
                 " top plate through a via3 array inside capm. Enclosure and area measured on the drawn plates; the "
                 "plates' nets are traced through the drawn metal, with a via3 inside capm read as Magic's mimcc (capm"
                 " to met4).",
        "build": mim_capacitor,
        "show": ("MimCap", "mim_capacitor", "mim_capacitor"),
        "expect": CLEAN,
        "predicates": mim_capacitor_predicates,
    },
    "mom-capacitor": {
        "title": "MOM capacitor: the PDK's cap_vpp cell",
        "about": "The PDK's fixed interdigitated capacitor sky130_fd_pr__cap_vpp_08p6x07p8_m1m2m3_shieldl1 "
                 "(met1/met2/met3 combs over an li1 shield), read from sky130_fd_pr.gds and placed as its own "
                 "structure. Magic extracts it as the PDK device (its C comes from the model, not from extracted "
                 "coupling), so LVS checks the device and its terminals. Measured on the cell's geometry: the two "
                 "combs are separate components, their met1 fingers alternate on met3, and the least met2 finger gap.",
        "build": mom_capacitor,
        "show": ("MomCap", "mom_cap_layout", "mom_capacitor"),
        "expect": CLEAN,
        "predicates": mom_capacitor_predicates,
    },
    "mos-varactor": {
        "title": "Four-gate MOS varactor array",
        "about": "Four Varactor(w = 1 µm, l = 0.5 µm) units (sky130_fd_pr__cap_var_lvt: a poly gate across an N+ tap "
                 "in n-well) in a row with their wells abutted into one. Gates (c0) and taps (c1) are strapped on met1"
                 " through cuts-only mcons; LVS sees four varactors in parallel.",
        "build": mos_varactor,
        "show": ("VaractorArray", "varactor_array_layout", "mos_varactor"),
        "expect": CLEAN,
        "predicates": mos_varactor_predicates,
    },
    "shielded-capacitor": {
        "title": "MIM capacitor over a met1 VSS shield",
        "about": "MimCap(4 µm, 4 µm) over a met1 plate tied to VSS, 3 µm past the capm plate on every side (Hastings "
                 "§8.3.2 C5, C8: a solid plate, not routing, under an accurate capacitor, 3-5 µm past it). LVS sees "
                 "the capacitor and a separate VSS net; the shield's enclosure and net separation are measured on the "
                 "drawing.",
        "build": shielded_capacitor,
        "show": ("ShieldedMim", "shielded_mim_layout", "shielded_capacitor"),
        "expect": CLEAN,
        "predicates": shielded_capacitor_predicates,
    },
    "capacitor-plate-overlap": {
        "title": "4-bit MIM DAC with top-plate straps over the bottom-plate lanes (expected negative)",
        "about": "The capacitor-binary-grid array routed the plain way (real_common.route_plates): a met4 strap along "
                 "each row joins the top plates across every column gap, over the met3 tabs and met2 bottom-plate "
                 "lanes there. DRC and LVS are clean and the centroids coincide, but each crossing is a "
                 "top-to-bottom-plate capacitance on whichever bit owns the lane, so the bit ratios pick up "
                 "code-dependent C_TB (DAC paper §II-A, IV-B Fig 9; CCR Fig 4): the overlap check fails, and Magic's "
                 "extracted top-to-bit parasitic per unit spreads by 0.13 fF across the bits (0.68-0.80 fF), the "
                 "case's point.",
        "build": capacitor_plate_overlap,
        "show": ("CapArray", "mim_array_layout", "capacitor_plate_overlap"),
        "expect": CLEAN,
        "predicates": capacitor_plate_overlap_predicates,
    },
    "cap-plate-orientation": {
        "title": "AC-coupling MIMs with the bottom plate on the driven side",
        "about": "Two MimCap(4 µm × 4 µm) coupling capacitors from driven inputs inp, inn to high-impedance nodes gp, "
                 "gn (gates, say). Each bottom plate (met3, the plate facing the substrate, with the larger parasitic)"
                 " is on the driven node and each top plate (met4) on the high-impedance one, as Hastings §8.3.2 rule "
                 "C6 and §7.1.3 and Charbon ch. 7 §4.1 ask. The predicate traces which nets reach the met3 plates; "
                 "with the tools, Magic's extracted C to the substrate is about half as large on gp, gn (0.45 fF) as "
                 "on inp, inn (0.92 fF).",
        "build": cap_plate_orientation,
        "show": ("CouplingPair", "coupling_pair_layout", "cap_plate_orientation"),
        "expect": CLEAN,
        "predicates": cap_plate_orientation_predicates,
    },
    "cap-plate-swapped": {
        "title": "AC-coupling MIMs with the plates swapped (expected negative)",
        "about": "cap-plate-orientation with each capacitor's plates swapped: the met3 bottom plate, and its parasitic"
                 " to the substrate, now hangs on the high-impedance nodes gp, gn, where substrate noise couples in "
                 "and the extra load divides the coupled signal (H §8.3.2 rule C6). Against the designer's reference "
                 "(top plates, MIM c0, on gp, gn) Netgen fails pin matching (inp ↔ gp, inn ↔ gn): a capacitor's plates"
                 " are not interchangeable in LVS. The plate-role check and Magic's extracted C to the substrate (now "
                 "larger on gp, gn) fail too, the case's point.",
        "build": cap_plate_swapped,
        "show": ("CouplingPair", "coupling_pair_layout", "cap_plate_swapped"),
        "expect": {"drc": "clean", "lvs": {"mismatch": "plates swapped: gp, gn on the bottom plates where the "
                                                       "reference has inp, inn (pin matching fails)"}},
        "predicates": cap_plate_swapped_predicates,
    },
    "capacitor-noninteger-ratio": {
        "title": "Non-integer MIM ratio 1.3 with equal area/periphery",
        "about": "A MimCap(4 µm × 4 µm) square and a 7.7 µm × 2.7 µm MimCap: area ratio 1.3, and the rectangle keeps "
                 "the square's area/periphery ratio (s/4), so an edge bias moves both capacitors by the same fraction "
                 "and cancels in the ratio (Hastings §8.2.2 Fig 8.2, eqs 8.19-8.20: L, W = s(r ± √(r(r−1))); rule C1). "
                 "Measured on the drawn capm plates.",
        "build": capacitor_noninteger_ratio,
        "show": ("RatioPair", "ratio_pair_layout", "equal_ap", "capacitor_noninteger_ratio"),
        "expect": CLEAN,
        "predicates": capacitor_noninteger_ratio_predicates,
    },
    "capacitor-noninteger-scaled": {
        "title": "Non-integer MIM ratio 1.3 from a scaled square (expected negative)",
        "about": "The 1.3 ratio as a 4 µm square and a 4.56 µm square (side × √1.3): the areas are right, but the "
                 "larger square has 14 % more area per unit periphery, so any edge bias changes the ratio (Hastings "
                 "§8.2.2, the text before Fig 8.2). DRC and LVS are clean; the area/periphery check fails, the case's "
                 "point.",
        "build": capacitor_noninteger_scaled,
        "show": ("RatioPair", "ratio_pair_layout", "capacitor_noninteger_scaled"),
        "expect": CLEAN,
        "predicates": capacitor_noninteger_scaled_predicates,
    },
    "capacitor-common-top-plate": {
        "title": "Common top plate over separate bottom plates, ABBA",
        "about": "Four MimCap(2 µm × 2 µm) units, ABBA: one met4 strap is the common top plate of all four; A's and "
                 "B's bottom plates go to separate met1 buses. Measured through the drawn metal: every top plate is on"
                 " `top`, the bottom plates on bA and bB.",
        "build": capacitor_common_top_plate,
        "show": ("PairArray", "mim_array_layout", "capacitor_common_top_plate"),
        "expect": CLEAN,
        "predicates": capacitor_common_top_plate_predicates,
    },
}
