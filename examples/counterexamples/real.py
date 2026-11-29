"""Counterexamples on real SKY130: layouts that look right and fail a separate check,
each in the tool and for the reason its `expect` (or its expected-false predicate) names.

    cell = lib.layout(Abutted())          # two NMOS whose diffusions touch: Netgen reports the short

The predicates measure the drawn shapes; the tool predicates (KLayout's off-grid
check, Magic's read log) run only where the tools and the sky130A PDK are present.
"""
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from fractions import Fraction as F

from rla import (Bundle, Cell, In, InOut, Io, Length, OffGrid, Rect, Shape, block, connect, flatten, layout, nm,
                 region, um, vec)
from rla import verify as V
from rla.sky130 import RIGHT, SKY130, XPC_GROW, MimCap, NmosTile, PrecisionResistorCell, PtapTile, rule

from real_common import (CLEAN, MIM, NFET, RES, bound, check, drc, lvs_report, mirror_check, mos, pair_reference,
                         pins_only, property_errors, reference, scratch, sky130a, strap_mos, with_tools)

G = SKY130.grid


def _bulk_tap(cell, inst, gap=1 * um):
    """A PtapTile(1, 2) `gap` left of `inst`, bottoms aligned: its li1 is the bulk pin (the
    substrate is pinned on a contacted tap, never on a well shape)."""
    tap = cell.generate(PtapTile(1, 2), f"bulk.{inst.name}").align("to_the_left", inst, -gap)
    return tap.align("bottom", inst, 0).io.vnb


# ---------------------------------------------------------------- off grid

OFF = 3                 # nm: the atlas's 3U offset on a 2U pitch, here 3 nm on the 5 nm grid


def _raw(cell, s: Shape) -> Shape:
    """Add `s` without `Cell.draw`'s grid guard (which raises OffGrid), as a foreign GDS would carry it."""
    cell.names[s.name] = s
    cell.shapes.append(s)
    return s


@block(io=Io(A=InOut))
class OffPhase:
    """Two met1 rectangles: `a` on the grid, `b` a legal distance away but `OFF` nm off phase."""


@layout(OffPhase, SKY130)
def off_phase_layout(self: OffPhase, cell):
    a = cell.rect("a", 1 * um, 600 * nm, layer="met1", net="A")
    x, y = a.bbox.r + 300 + OFF, a.bbox.b + 100
    _raw(cell, Shape("met1", Rect(x, y, x + 600, y + 400), net="B", name="b"))
    return Bundle(A=a)


def grid_off_phase(lib, pdk):
    return lib.layout(OffPhase()), pins_only("A"), None


def _klayout_offgrid(cell, pdk) -> list[tuple[str, float]] | None:
    """(category, x µm) of every marker of the PDK's KLayout deck (LayoutRack `deck("drc", "klayout")`)
    run with only its off-grid section; None without klayout."""
    if not shutil.which("klayout"):
        return None
    work = scratch("offgrid")
    gds, report = os.path.join(work, "top.gds"), os.path.join(work, "klayout.xml")
    V.write_gds(cell, gds, "top", V.pins_of(cell))
    subprocess.run(["klayout", "-b", "-rd", f"input={gds}", "-rd", "top_cell=top", "-rd", f"report={report}",
                    "-rd", "offgrid=true", "-r", pdk.deck("drc", "klayout")],
                   cwd=work, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    out = []
    for item in ET.parse(report).getroot().iter("item"):
        value = item.findtext("values/value") or ""
        out.append((item.findtext("category").strip("'"), float(re.search(r"\(([-\d.]+),", value).group(1))))
    return out


def grid_off_phase_predicates(cell):
    b = cell["b"].bbox
    try:
        Cell("probe", SKY130).draw(Shape("met1", b))
        guarded = False
    except OffGrid:
        guarded = True
    out = [check("b is off the 5 nm grid (and a is on it)", (True, False),
                 (b.l % G != 0, cell["a"].bbox.r % G != 0), f"b.l = {b.l} nm"),
           check("rla's grid guard refuses b (it was written raw)", True, guarded)]
    if (pdk := with_tools()) is not None:
        snapped = re.search(r"Input off lambda grid.*snapped to grid", drc(cell, pdk)[1])
        out.append(check("Magic snaps b on read (so its DRC cannot see it)", True, snapped is not None,
                         snapped.group(0) if snapped else ""))
        marks = _klayout_offgrid(cell, pdk)
        if marks is not None:
            xs = {b.l / 1000, b.r / 1000}
            out.append(check("KLayout PDK deck: x.1b off-grid, only at b's vertices", (True, True),
                             (bool(marks) and {c for c, _ in marks} == {"m1_OFFGRID"}, all(x in xs for _, x in marks)),
                             f"{len(marks)} markers"))
    return out


# --------------------------------------------------------- diffusion short

@block(io=Io(dA=InOut, gA=In, sA=InOut, dB=InOut, gB=In, sB=InOut, b=InOut))
class Abutted:
    """Two NmosTile(w = 1 µm) placed so A's drain diffusion touches B's source diffusion."""
    w: Length = 1 * um


@layout(Abutted, SKY130)
def abutted_layout(self: Abutted, cell):
    tile = cell.lib.layout(NmosTile(self.w, 1, RIGHT))
    diff = next(r["box"] for r in flatten(tile) if r["layer"] == "diff")
    a = cell.instance(tile, "unit.A.0.0")
    b = cell.instance(tile, "unit.B.0.1").free()
    cell.require(b.ll == a.ll + vec((diff[2] - diff[0]) * nm, 0 * nm))     # diffusion edge on diffusion edge
    cell.solve()
    pa, pb = a.io, b.io
    return Bundle(dA=pa.sd[1], gA=pa.g[0], sA=pa.sd[0], dB=pb.sd[1], gB=pb.g[0], sB=pb.sd[0],
                  b=_bulk_tap(cell, a))


def diffusion_short_counterexample(lib, pdk):
    ref = reference(pdk, ("dA", "gA", "sA", "dB", "gB", "sB", "b"), [(NFET, ("dA", "gA", "sA", "b"), mos(), 1),
                                                                      (NFET, ("dB", "gB", "sB", "b"), mos(), 1)])
    return lib.layout(Abutted()), ref, None


def diffusion_short_counterexample_predicates(cell):
    diffs = [r for r in flatten(cell) if r["layer"] == "diff"]
    out = connect.extract(cell)     # the channels split each diffusion into source and drain
    shorted = sorted(sorted(c["nets"]) for c in out["components"] if len(c["nets"]) > 1)
    out = [check("the two diffusions are one region", 1, len(region.native("union", diffs)["polygons"])),
           check("source/drain pieces joining two nets (rla.connect)", [["dA", "sB"]], shorted)]
    if with_tools() is not None:
        report = lvs_report(cell, diffusion_short_counterexample(cell.lib, sky130a())[1])
        nets = re.search(r"Number of nets: (\d+) \*\*Mismatch\*\*\s*\|Number of nets: (\d+)", report)
        got = (int(nets.group(1)), int(nets.group(2))) if nets else None
        out.append(check("Netgen: the layout has one net fewer (layout, reference)", (6, 7), got))
    return out


# ----------------------------------------------------- equal length, unequal R

@block(io=Io(a1=InOut, b1=InOut, a2=InOut, b2=InOut, sub=InOut))
class TwoResistors:
    """Two xhigh_po resistors of the same `length`, widths `w1` and `w2`, one above the other."""
    length: Length = 5 * um
    w1: Length = 350 * nm
    w2: Length = 690 * nm


@layout(TwoResistors, SKY130)
def two_resistors_layout(self: TwoResistors, cell):
    r1 = cell.generate(PrecisionResistorCell(self.w1, self.length), "R1")
    r2 = cell.generate(PrecisionResistorCell(self.w2, self.length), "R2").free()
    cell.require(r2.ll == r1.ul + vec(0 * nm, 2 * um))
    cell.solve()
    p1, p2 = r1.io, r2.io
    return Bundle(a1=p1.p, b1=p1.n, a2=p2.p, b2=p2.n, sub=_bulk_tap(cell, r1))


def equal_length_unequal_r(lib, pdk):
    blk = TwoResistors()
    l = blk.length.int() / 1000
    # The reference a length-only design rule would write: the same resistor twice.
    ref = reference(pdk, ("a1", "b1", "a2", "b2", "sub"), [
        (RES, ("a1", "b1", "sub"), dict(w=0.35, l=l), 1),
        (RES, ("a2", "b2", "sub"), dict(w=0.35, l=l), 1)])
    return lib.layout(blk), ref, None


def _bodies(cell) -> dict[str, Rect]:
    """Each resistor's body as drawn: its polyres marker (rla.sky130: the extracted l plus 60 nm each end)."""
    out = {}
    for r in flatten(cell):
        if r["layer"] == "polyres":
            out[r["name"].split("/")[0]] = Rect(*r["box"])
    return out


def equal_length_unequal_r_predicates(cell):
    b = _bodies(cell)
    length = {k: v.r - v.l for k, v in b.items()}
    width = {k: v.t - v.b for k, v in b.items()}
    squares = {k: (length[k] - 2 * XPC_GROW) / width[k] for k in b}     # Magic's extracted l over w
    out = [check("equal drawn length", True, length["R1"] == length["R2"], f"{length} nm"),
           check("widths", {"R1": 350, "R2": 690}, width),
           check("equal resistance (squares L/W)", False, squares["R1"] == squares["R2"],
                 ", ".join(f"{k} {v:.2f} sq" for k, v in squares.items()))]
    if with_tools() is not None:
        errors = property_errors(lvs_report(cell, equal_length_unequal_r(cell.lib, sky130a())[1]))
        out.append(check("Netgen property errors (layout, reference)", {"w": [(0.69, 0.35)]}, errors))
    return out


# -------------------------------------------------------------- min area

@block(io=Io(N=InOut))
class SmallMetal:
    """One met1 rectangle wider than met1.1 both ways, smaller than met1.6."""
    w: Length = 250 * nm
    h: Length = 300 * nm


@layout(SmallMetal, SKY130)
def small_metal_layout(self: SmallMetal, cell):
    return Bundle(N=cell.rect("metal", self.w, self.h, layer="met1", net="N"))


def minimum_area_counterexample(lib, pdk):
    return lib.layout(SmallMetal()), pins_only("N"), None


def minimum_area_counterexample_predicates(cell):
    b = cell["metal"].bbox
    w, h = b.r - b.l, b.t - b.b
    return [check("passes met1.1 width", True, min(w, h) >= rule("met1.1"), f"{w} × {h} nm"),
            check("meets met1.6 area", False, w * h >= rule("met1.6"), f"{w * h} nm² < {rule('met1.6')}")]


# ------------------------------------------------ same area, other perimeter

@block(io=Io(t1=InOut, n1=InOut, t2=InOut, n2=InOut))
class TwoMims:
    """A square and a 1:4 MIM capacitor of the same plate area, side by side."""
    side: Length = 4 * um


@layout(TwoMims, SKY130)
def two_mims_layout(self: TwoMims, cell):
    c1 = cell.generate(MimCap(self.side, self.side), "unit.S.0.0")
    c2 = cell.generate(MimCap(self.side / 2, self.side * 2), "unit.T.0.1").free()
    cell.require(c2.ll == c1.lr + vec(3 * um, 0 * nm))
    cell.solve()
    return Bundle(t1=c1.io.p, n1=c1.io.n, t2=c2.io.p, n2=c2.io.n)


def same_area_different_perimeter(lib, pdk):
    s = TwoMims().side.int() / 1000
    ref = reference(pdk, ("t1", "n1", "t2", "n2"), [
        (MIM, ("t1", "n1"), dict(w=s, l=s), 1),
        (MIM, ("t2", "n2"), dict(w=s, l=s), 1)])    # matched by area alone
    return lib.layout(TwoMims()), ref, None


def same_area_different_perimeter_predicates(cell):
    plates = {}
    for r in flatten(cell):
        if r["layer"] == "capm":
            plates[r["name"].split(".")[1]] = Rect(*r["box"])
    area = {k: (v.r - v.l) * (v.t - v.b) for k, v in plates.items()}
    perim = {k: 2 * ((v.r - v.l) + (v.t - v.b)) for k, v in plates.items()}
    out = [check("equal capm area", True, area["S"] == area["T"], f"{area} nm²"),
           check("equal capm perimeter", False, perim["S"] == perim["T"], f"{perim} nm")]
    if with_tools() is not None:
        errors = property_errors(lvs_report(cell, same_area_different_perimeter(cell.lib, sky130a())[1]))
        out.append(check("Netgen property errors (layout, reference)", {"w": [(2.0, 4.0)], "l": [(8.0, 4.0)]}, errors))
    return out


# -------------------------------------------- symmetry vs current direction

@block(io=Io(da=InOut, db=InOut, ga=In, gb=In, s=InOut, b=InOut))
class MirroredPair:
    """Two NmosTile(w = 1 µm) units, B the mirror image (MY) of A about the axis between them,
    on a common source: the geometry is symmetric, so B's source sits on its right."""
    w: Length = 1 * um


@layout(MirroredPair, SKY130)
def mirrored_pair_layout(self: MirroredPair, cell):
    tile = cell.lib.layout(NmosTile(self.w, 1, RIGHT))
    a = cell.instance(tile, "unit.A.0.0")
    b = cell.instance(tile, "unit.B.0.1").orient("MY").free()
    cell.require(b.left == a.right + 270 * nm, b.bottom == a.bottom)
    m1 = strap_mos(cell, {"A": [a], "B": [b]}, {"A": ("ga", "da"), "B": ("gb", "db")})
    cell.solve()
    return Bundle(**{n: r.shape for n, r in m1.items()}, b=_bulk_tap(cell, a))


def symmetry_conflicts_orientation(lib, pdk):
    return lib.layout(MirroredPair()), pair_reference(pdk, ("AB",)), None


def symmetry_conflicts_orientation_predicates(cell):
    a, b = cell["unit.A.0.0"], cell["unit.B.0.1"]
    axis = F(a.bbox.r + b.bbox.l, 2)
    # Source to drain direction along x, from the li1 ports as placed.
    direction = {i.name.split(".")[1]: (1 if i.io.sd[1].bbox.l > i.io.sd[0].bbox.l else -1) for i in (a, b)}
    return [mirror_check(cell, (a.name,), (b.name,), x=axis, what="B (every drawn rectangle)"),
            check("same source-to-drain direction", False, direction["A"] == direction["B"], str(direction))]


# ------------------------------------------------------------- the table

REAL = {
    "grid-off-phase": {
        "title": "met1 3 nm off the 5 nm grid",
        "about": "A met1 rectangle on the grid and a second one placed a legal 300 nm away plus 3 nm: off the "
                 "5 nm manufacturing grid, written into the cell raw (rla's own grid guard raises OffGrid). "
                 "The 2.5 nm of the atlas cannot be written: GDS here is in 1 nm units. Magic does not flag it: "
                 "its GDS reader snaps the shape to its grid and warns, so Magic DRC and LVS pass on a shape "
                 "that is not the one drawn. The PDK's KLayout deck (x.1b, off-grid section) flags b's vertices, "
                 "and only them.",
        "build": grid_off_phase,
        "show": ("OffPhase", "off_phase_layout", "_raw", "grid_off_phase"),
        "expect": CLEAN,
        "predicates": grid_off_phase_predicates,
    },
    "diffusion-short-counterexample": {
        "title": "Abutted NMOS on different nets",
        "about": "Two NmosTile(w = 1 µm) placed by the solver so A's drain diffusion edge meets B's source "
                 "diffusion edge. DRC is clean (touching diffusion merges), but the merged diffusion is one "
                 "conductor: Netgen finds dA and sB shorted against the two-transistor reference.",
        "build": diffusion_short_counterexample,
        "show": ("Abutted", "abutted_layout", "diffusion_short_counterexample"),
        "expect": {"drc": "clean", "lvs": {"mismatch": "dA and sB shorted through the abutted diffusion"}},
        "predicates": diffusion_short_counterexample_predicates,
    },
    "equal-length-unequal-r": {
        "title": "Equal length, unequal resistance",
        "about": "Two xhigh_po resistors (PrecisionResistorCell) of the same 5 µm length, 0.35 µm and 0.69 µm "
                 "wide. A reference that takes equal length for equal R (both 0.35 µm) fails LVS on W: Netgen "
                 "compares the extracted w and l.",
        "build": equal_length_unequal_r,
        "show": ("TwoResistors", "two_resistors_layout", "equal_length_unequal_r"),
        "expect": {"drc": "clean", "lvs": {"mismatch": "R2's extracted w (0.69 µm) is not the reference's 0.35"}},
        "predicates": equal_length_unequal_r_predicates,
    },
    "minimum-area-counterexample": {
        "title": "met1 wide enough, too small",
        "about": "A 250 × 300 nm met1 rectangle: wider than met1.1 (140 nm) both ways, 75 000 nm² against "
                 "met1.6's 83 000. Magic DRC fails met1.6 and nothing else: width is not full DRC.",
        "build": minimum_area_counterexample,
        "show": ("SmallMetal", "small_metal_layout", "minimum_area_counterexample"),
        "expect": {"drc": {"fails": ["met1.6"]}, "lvs": "match"},
        "predicates": minimum_area_counterexample_predicates,
    },
    "same-area-different-perimeter": {
        "title": "MIM caps: same area, other perimeter",
        "about": "A 4 × 4 µm and a 2 × 8 µm MimCap: the same 16 µm² plate, perimeters 16 and 20 µm, so the "
                 "fringe differs. A reference matching by area (both 4 × 4) fails LVS: SKY130's Netgen setup "
                 "deletes `perim` but compares w and l, so the shape shows up as a W/L property error (and, the two "
                 "caps being symmetric, Netgen's pairing by property value then fails pin matching too).",
        "build": same_area_different_perimeter,
        "show": ("TwoMims", "two_mims_layout", "same_area_different_perimeter"),
        "expect": {"drc": "clean", "lvs": {"mismatch": "the 2 × 8 µm cap's w/l differ from the 4 × 4 reference"}},
        "predicates": same_area_different_perimeter_predicates,
    },
    "symmetry-conflicts-orientation": {
        "title": "Mirrored pair, opposite current",
        "about": "Two NmosTile(w = 1 µm) units, B the MY mirror of A about the axis between them, on a common "
                 "source. Every drawn rectangle of B mirrors A's, and DRC and LVS pass (a netlist has no "
                 "orientation), yet B's source is on its right: current runs the opposite way in B, which a "
                 "geometric mirror check alone does not catch.",
        "build": symmetry_conflicts_orientation,
        "show": ("MirroredPair", "mirrored_pair_layout", "symmetry_conflicts_orientation"),
        "expect": CLEAN,
        "predicates": symmetry_conflicts_orientation_predicates,
    },
}
