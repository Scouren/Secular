"""Manufacturing on real SKY130: metal at its width/area limits, met1 density in
check_density.py's 70 µm tile, slotted met3, antenna gates under check_antenna.py,
an ESD clamp beside a met5 pad, a met2 pin track, LV/HV n-well spacing, and the
three rules the Magic deck does not have (colouring, notch is there, end of line).

    cell = lib.layout(AntennaPair(jump=True))     # two gates, each on 200 µm of met1
    _antenna(cell)                                 # check_antenna.py on it (rla.verify.antenna_job)

Every rule value is `rla.sky130.rule(id)` or the deck's statement of it; the predicates
measure the drawn shapes. The tool predicates (antenna, density, full-style DRC,
KLayout) run only where Magic, Netgen and the sky130A PDK are present; without
them an entry keeps its geometric predicates.
"""

import re

from rla import (Bundle, In, InOut, Io, Length, Library, Point, Polygon, Rect, Shape, block, connect, flatten, layout, nm,
                 region, um, vec)
from rla import verify as V
from rla.sky130 import M1_LINE, RIGHT, SKY130, Diode, NmosTile, NtapTile, PtapTile, ViaStack, cut, rule

from real_common import (CLEAN, NFET, TAP_W, check, components, cuts, drc, mos, pins_only, reference, run, scratch,
                         sky130a_layout, strap_mos, tap_ring, unit_array, with_tools)

G = SKY130.grid


def _ceil(x: int, g: int = G) -> int:
    return -(-x // g) * g


def _joined(cell, name: str) -> tuple[list[str], set[str]]:
    """(nets, shape names) of the conductor holding shape `name` (rla.connect)."""
    _, out, of = components(cell)
    comp = out["components"][of[name]]
    return comp["nets"], set(comp["shapes"])


def _bulk_tap(cell, inst, gap=1 * um, right=False):
    """A PtapTile(1, 2) `gap` left (or right) of `inst`, bottoms aligned: its li1 is the bulk pin
    (the substrate is pinned on a contacted tap, never on a well shape)."""
    tap = cell.generate(PtapTile(1, 2), f"bulk.{inst.name}")
    tap.align("to_the_right", inst, gap) if right else tap.align("to_the_left", inst, -gap)
    return tap.align("bottom", inst, 0).io.vnb


def _area(r: Rect) -> int:
    return (r.r - r.l) * (r.t - r.b)


# -------------------------------------------------------- width and area

@block(io=Io(N=InOut))
class MinWidthArea:
    """One met1 rectangle at the met1.1 width, made just long enough for met1.6."""


@layout(MinWidthArea, SKY130)
def min_width_area_layout(self: MinWidthArea, cell):
    w = rule("met1.1")                               # 140
    l = _ceil(-(-rule("met1.6") // w))              # 83000 nm² / 140 nm, up to the 5 nm grid: 595
    return Bundle(N=cell.rect("metal", w * nm, l * nm, layer="met1", net="N"))


def minimum_width_area(lib, pdk):
    return lib.layout(MinWidthArea()), pins_only("N"), None


def minimum_width_area_predicates(cell):
    b = cell["metal"].bbox
    w, l = b.r - b.l, b.t - b.b
    return [check("width = met1.1", rule("met1.1"), w, "nm"),
            check("area meets met1.6", True, w * l >= rule("met1.6"), f"{w * l} nm² vs {rule('met1.6')}"),
            check("one grid step shorter fails met1.6", True, w * (l - G) < rule("met1.6"),
                  f"{w * (l - G)} nm²: width alone does not decide the length")]


# ---------------------------------------------------------------- density

TILE = 70 * um        # check_density.py: `box size 70um 70um`, the step every density is reported on


def _limits(layer: str) -> tuple[float, float]:
    """(min, max) density of `layer` from the PDK's check_density.py (its whole-chip limits)."""
    with open(sky130a_layout().deck("density", "magic"), encoding="utf-8") as f:
        text = f.read()
    acc = f"{layer.lower()}accum"
    lo = re.search(rf"if {acc} < ([\d.]+)", text).group(1)
    hi = re.search(rf"elif {acc} > ([\d.]+)", text).group(1)
    return float(lo), float(hi)


def _density(cell, pdk) -> dict:
    return run(V.density_job(cell, pdk, scratch("density"), top="top"))


@block(io=Io(A=InOut))
class FilledWindow:
    """A 70 µm density window: one met1 signal wire across it, then met1 fill squares
    on a pitch, kept `clear` away from the wire (fill is floating metal)."""
    fill: Length = 2200 * nm
    pitch: Length = 3390 * nm       # 21 squares span the window: 2.2 + 20 × 3.39 = 70 µm
    clear: Length = 1 * um
    wire: Length = 1 * um


@layout(FilledWindow, SKY130)
def filled_window_layout(self: FilledWindow, cell):
    window = cell.rect("window", TILE, TILE, layer="prBoundary")
    wire = cell.rect("wire", TILE, self.wire, at=window.ll + vec(0 * nm, (TILE - self.wire) / 2),
                     layer="met1", net="A")
    keep = wire.bbox.expand(self.clear)
    k = 0
    for j in range((TILE - self.fill).int() // self.pitch.int() + 1):
        for i in range((TILE - self.fill).int() // self.pitch.int() + 1):
            at = window.ll + vec(self.pitch * i, self.pitch * j)
            sq = Rect(at.x.int(), at.y.int(), (at.x + self.fill).int(), (at.y + self.fill).int())
            if sq.r <= keep.l or sq.l >= keep.r or sq.t <= keep.b or sq.b >= keep.t:
                cell.rect(f"fill.{k}", self.fill, self.fill, at=at, layer="met1")
                k += 1
    return Bundle(A=wire)


def density_fill(lib, pdk):
    return lib.layout(FilledWindow()), pins_only("A"), None


def _met1_density(cell, names=None) -> float:
    rows = [s for s in cell.shapes if s.layer == "met1" and (names is None or s.name in names)]
    return region.area(rows) / TILE.int() ** 2


def density_fill_predicates(cell):
    bare, filled = _met1_density(cell, {"wire"}), _met1_density(cell)
    out = [check("tile is the window (70 µm, check_density.py's step)", TILE.int(), cell["window"].bbox.r)]
    if sky130a_layout() is None:
        return out + [check("fill raises met1 density", True, filled > bare, f"{bare:.4f} -> {filled:.4f}")]
    lo, hi = _limits("MET1")
    out += [check("signal wire alone is below the met1 minimum", True, bare < lo, f"{bare:.4f} < {lo}"),
            check("filled window is within the met1 limits", True, lo <= filled <= hi, f"{lo} <= {filled:.4f} <= {hi}")]
    if (pdk := with_tools()) is not None:
        t = _density(cell, pdk)["tiles"]
        got = t[0]["MET1"] if len(t) == 1 else None
        out.append(check("check_density.py MET1 of the tile = drawn union / tile", True,
                         got is not None and abs(got - filled) < 1e-4, f"tool {got}, drawn {filled:.6f}"))
    return out


@block(io=Io(N=InOut))
class OverlapWindow:
    """Two 20 × 70 µm met1 rectangles overlapping by half in one 70 µm tile."""
    w: Length = 20 * um
    shift: Length = 10 * um


@layout(OverlapWindow, SKY130)
def overlap_window_layout(self: OverlapWindow, cell):
    a = cell.rect("a", self.w, TILE, layer="met1", net="N")
    cell.rect("b", self.w, TILE, at=a.ll + vec(self.shift, 0 * nm), layer="met1", net="N")
    # check_density.py measures cover within the layout's bbox, so a 1 µm met1 mark in the far
    # corner makes the bbox the whole tile (as tests/test_sky130_devices.py's density test).
    cell.rect("mark", 1 * um, 1 * um, at=a.ll + vec(TILE, TILE), own="ur", layer="met1")
    return Bundle(N=a)


def density_union_overlap(lib, pdk):
    return lib.layout(OverlapWindow()), pins_only("N"), None


def density_union_overlap_predicates(cell):
    a, b, mark = (cell[n].bbox for n in ("a", "b", "mark"))
    tile = TILE.int() ** 2
    union, summed = _met1_density(cell), (_area(a) + _area(b) + _area(mark)) / tile
    out = [check("union density = 30 × 70 µm + the 1 µm² mark, of the tile", (30 * 70 + 1) * 10 ** 6,
                 round(union * tile), f"{union:.6f}"),
           check("summed rectangles double-count the overlap", True, summed > union, f"sum {summed:.6f}")]
    if (pdk := with_tools()) is not None:
        t = _density(cell, pdk)["tiles"]
        got = t[0]["MET1"] if len(t) == 1 else None
        out.append(check("check_density.py MET1 = the union, not the sum", True,
                         got is not None and abs(got - union) < 1e-4 and abs(got - summed) > 1e-2,
                         f"tool {got}, union {union:.6f}, sum {summed:.6f}"))
    return out


# --------------------------------------------------------------- slotting

WIDE_OVER, WIDE_SPACE = 3000, 400    # met3.3d: met3 wider than 3 µm keeps 400 nm to others


@block(io=Io(PWR=InOut, SIG=InOut))
class SlottedPlate:
    """A 15 × 13 µm met3 power plate cut into `n` strips by slots between two end bars,
    with an unrelated met3 signal line at plain met3.2 spacing along one bar. No strip or
    bar is wider than met3.3d's 3 µm, so the wide-metal spacing never applies."""
    n: int = 4
    strip: Length = 2500 * nm
    slot: Length = 1 * um
    bar: Length = 2500 * nm


@layout(SlottedPlate, SKY130)
def slotted_plate_layout(self: SlottedPlate, cell):
    span = self.strip * self.n + self.slot * (self.n - 1)
    left = cell.rect("bar.l", self.bar, span, layer="met3", net="PWR")
    inner = self.strip * self.n                                       # the strips' length between the bars
    for i in range(self.n):
        cell.rect(f"strip.{i}", inner, self.strip, at=left.lr + vec(0 * nm, (self.strip + self.slot) * i),
                  layer="met3", net="PWR")
    right = cell.rect("bar.r", self.bar, span, at=left.lr + vec(inner, 0 * nm), layer="met3", net="PWR")
    sig = cell.rect("sig", rule("met3.1") * nm, span, at=left.ll - vec(rule("met3.2") * nm, 0 * nm), own="lr",
                    layer="met3", net="SIG")
    return Bundle(PWR=right, SIG=sig)


def metal_slotting(lib, pdk):
    return lib.layout(SlottedPlate()), pins_only("PWR", "SIG"), None


def metal_slotting_predicates(cell):
    plate = [s for s in cell.shapes if s.net == "PWR"]
    poly = region.native("union", plate)["polygons"]
    widest = max(min(s.bbox.r - s.bbox.l, s.bbox.t - s.bbox.b) for s in plate)
    gap = cell["bar.l"].bbox.l - cell["sig"].bbox.r
    bb = Rect(min(s.bbox.l for s in plate), min(s.bbox.b for s in plate),
              max(s.bbox.r for s in plate), max(s.bbox.t for s in plate))
    return [check("plate is one polygon with n - 1 slots", [1, 3], [len(poly), len(poly[0]) - 1] if poly else []),
            check("no strip or bar wider than met3.3d's threshold", True, widest < WIDE_OVER,
                  f"widest {widest} nm < {WIDE_OVER} nm; unslotted it would be {min(bb.r - bb.l, bb.t - bb.b)} nm"),
            check("signal at met3.2, under met3.3d's wide spacing", True,
                  gap == rule("met3.2") < WIDE_SPACE, f"{gap} nm (wide metal would need {WIDE_SPACE})")]


# ---------------------------------------------------------------- antenna

RUN = 200 * um          # met1 run per gate: far past met1's antenna ratio for one 0.42 × 0.15 µm gate
JUMP = 3 * um           # met2 bridge length (the jump) next to the gate


def _gate_run(cell, lib, tag: str, y, *, jump: bool = False, diode: Diode | None = None):
    """An NMOS (w = 420 nm, one finger) at height `y` whose gate drives `RUN` of met1 east.
    `jump`: the run reaches the gate over a met2 bridge, so at the met1 etch the gate sees
    only a stub. `diode`: an antenna diode beside the gate on the same net (met1 stub).
    Returns (tile instance, gate li1 port, met1 run, diode instance or None)."""
    tile = cell.instance(lib.layout(NmosTile(420 * nm)), f"unit.{tag}.0.0").translate(0 * nm, y)
    g = tile.io.g[0].bbox
    x, yc = (g.l + g.r) // 2, (g.b + g.t) // 2
    cell.instance(lib.layout(ViaStack("li1", "met1")), f"pc.{tag}").translate(x * nm, yc * nm)
    start = x
    if jump:
        start = x + JUMP.int()
        for k, at in enumerate((x, start)):
            cell.instance(lib.layout(ViaStack("met1", "met2")), f"jump.{tag}.{k}").translate(at * nm, yc * nm)
        cell.draw(Shape("met2", Rect(x - 200, yc - 150, start + 200, yc + 150), net=tag, name=f"bridge.{tag}"))
    run = cell.draw(Shape("met1", Rect(start - 200, yc - 150, x + RUN.int(), yc + 150), net=tag, name=f"run.{tag}"))
    d = None
    if diode is not None:
        d = cell.instance(lib.layout(diode), f"diode.{tag}")
        p = d.cell.bundle.p.bbox
        dx, dy = x + 3000 - (p.l + p.r) // 2, yc + 1500 - (p.b + p.t) // 2
        d.translate(dx * nm, dy * nm)
        pc = d.io.p.bbox
        cx, cy = (pc.l + pc.r) // 2, (pc.b + pc.t) // 2
        cell.instance(lib.layout(ViaStack("li1", "met1")), f"dc.{tag}").translate(cx * nm, cy * nm)
        cell.draw(Shape("met1", Rect(cx - 150, yc, cx + 150, cy + 150), net=tag, name=f"stub.{tag}"))
    return tile, run, d


@block(io=Io(G1=InOut, G2=InOut, b=InOut))
class AntennaPair:
    """Two NMOS gates, each driving 200 µm of met1, 10 µm apart. Gate G2 is protected:
    `jump` puts a met2 bridge next to it; otherwise `diode` puts an antenna diode on it."""
    jump: bool = False
    diode: Diode | None = None


@layout(AntennaPair, SKY130)
def antenna_pair_layout(self: AntennaPair, cell):
    lib = cell.lib
    t1, r1, _ = _gate_run(cell, lib, "G1", 0 * nm)
    t2, r2, _ = _gate_run(cell, lib, "G2", 10 * um, jump=self.jump, diode=self.diode)
    return Bundle(G1=r1, G2=r2, b=_bulk_tap(cell, t1))


def _antenna_reference(pdk, diode: Diode | None = None) -> str | None:
    if pdk is None:
        return None
    text = reference(pdk, ("G1", "G2", "b"), [
        (NFET, ("d1", "G1", "s1", "b"), mos(0.42), 1),
        (NFET, ("d2", "G2", "s2", "b"), mos(0.42), 1)]).netlist("ngspice", library=True)
    if diode is None:
        return text
    # Magic extracts the diode as the PDK subcircuit's inner element (`D0 N P ...`, N the
    # p-substrate); SpiceRack's X instance is a black box to Netgen (tests/test_sky130_devices.py).
    p = diode.params()
    line = f"D0 b G2 {diode.device} area={p['area']} pj={p['perimeter']}\n"
    return text.replace(".ends top", line + ".ends top", 1)


def _antenna(cell, pdk) -> dict:
    return run(*V.antenna_job(cell, pdk, scratch("antenna"), top="top"))


def _met1_at_etch(cell, tag: str) -> int:
    """met1 area joined to gate `tag` through poly, li1 and mcon only (what the gate
    carries while met1 is etched, before via and met2 exist), nm²."""
    rows = [r for r in flatten(cell) if r["layer"] in ("poly", "licon1", "li1", "mcon", "met1")]
    out = connect.extract(rows, [["poly", "li1", "licon1"], ["li1", "met1", "mcon"]])
    gate = next(r["name"] for r in rows if r["layer"] == "li1" and r["name"].startswith(f"pc.{tag}"))
    comp = next(c for c in out["components"] if gate in c["shapes"])
    return region.area([r for r in rows if r["name"] in comp["shapes"] and r["layer"] == "met1"])


def _antenna_checks(cell, protected: str) -> list[dict]:
    if (pdk := with_tools()) is None:
        return []
    out = _antenna(cell, pdk)
    t1 = cell["unit.G1.0.0"].bbox
    # Gate rects come in the .mag's internal units: 2 per lambda, 10 nm per lambda (sky130A.tech).
    return [check("check_antenna.py ran", True, out["checked"]),
            check("violations: only the unprotected gate (G1), on metal1", [("metal1", True)],
                  [(v["plane"], t1.b <= v["gate"][1] * 5 <= t1.t) for v in out["violations"]],
                  "; ".join(f"ratio {v['ratio']} > {v['limit']}" for v in out["violations"]) + f" ({protected} clean)")]


def antenna_layer_jump(lib, pdk):
    return lib.layout(AntennaPair(jump=True)), _antenna_reference(pdk), None


def antenna_layer_jump_predicates(cell):
    a1, a2 = _met1_at_etch(cell, "G1"), _met1_at_etch(cell, "G2")
    return [check("met1 on G2 at the met1 etch is only its stub", True, a2 * 100 < a1,
                  f"G1 {a1} nm², G2 {a2} nm²")] + _antenna_checks(cell, "G2 (met2 jump)")


ANTENNA_DIODE = Diode(1 * um, 1 * um)


def antenna_diode(lib, pdk):
    return lib.layout(AntennaPair(diode=ANTENNA_DIODE)), _antenna_reference(pdk, ANTENNA_DIODE), None


def antenna_diode_predicates(cell):
    rows = flatten(cell)
    a1, a2 = _met1_at_etch(cell, "G1"), _met1_at_etch(cell, "G2")
    nets, _ = _joined(cell, next(r["name"] for r in rows if r["layer"] == "li1" and r["name"].startswith("diode.G2")))
    run = RUN.int() * 300
    return [check("both gates carry the whole run at the met1 etch", True, min(a1, a2) >= run,
                  f"G1 {a1} nm², G2 {a2} nm² (the run alone {run})"),
            check("the diode's diffusion is on G2's net", ["G2"], sorted(nets))] + _antenna_checks(cell, "G2 (diode)")


# -------------------------------------------------- colouring, notch, EOL

def _deck_mentions(*words: str) -> list[str]:
    """Rule ids of sky130A.tech whose kind or message names any of `words`; none without LayoutRack to read it."""
    pdk = sky130a_layout()
    if pdk is None:
        return []
    pat = re.compile("|".join(words), re.I)
    return sorted({c.id for c in pdk.rules().checks if pat.search(c.kind + " " + c.message)})


@block(io=Io(L=InOut, C=InOut, R=InOut))
class ThreeLines:
    """Three met1 lines at minimum spacing (met1.2), one net each."""
    length: Length = 2 * um


@layout(ThreeLines, SKY130)
def three_lines_layout(self: ThreeLines, cell):
    w, s = rule("met1.1") * nm, rule("met1.2") * nm
    out, at = {}, cell.origin
    for k in "LCR":
        out[k] = cell.rect(k, w, self.length, at=at, layer="met1", net=k)
        at = out[k].lr + vec(s, 0 * nm)
    return Bundle(out)


def multipatterning_coloring(lib, pdk):
    return lib.layout(ThreeLines()), pins_only("L", "C", "R"), None


def multipatterning_coloring_predicates(cell):
    lines = sorted((s for s in cell.shapes if s.layer == "met1"), key=lambda s: s.bbox.l)
    # A conflict: two lines at the minimum spacing, which one exposure could not split.
    edges = [[a.name, b.name] for a in lines for b in lines
             if a.bbox.l < b.bbox.l and b.bbox.l - a.bbox.r <= rule("met1.2")]
    colour, ok = {lines[0].name: 0}, True
    for _ in lines:   # two-colour the path by propagation
        for a, b in edges:
            if a in colour and b not in colour:
                colour[b] = 1 - colour[a]
            ok &= not (a in colour and b in colour and colour[a] == colour[b])
    return [check("conflict graph (pairs at met1.2)", [["L", "C"], ["C", "R"]], edges),
            check("two-colourable", True, ok and len(colour) == len(lines), str(colour)),
            check("colour / mask rules in the SKY130 Magic deck: not applicable", [],
                  _deck_mentions(r"colou?r", r"mask", r"double.?pattern", r"multi.?pattern"))]


@block(io=Io(A=InOut, B=InOut))
class Notches:
    """Two met1 U shapes (a base and two arms), one net each: notch A at met1.2,
    notch B one grid step under it."""
    arm: Length = 300 * nm
    depth: Length = 1500 * nm


@layout(Notches, SKY130)
def notches_layout(self: Notches, cell):
    out, at = {}, cell.origin
    for net, notch in (("A", rule("met1.2")), ("B", rule("met1.2") - G)):
        width = self.arm * 2 + notch * nm
        base = cell.rect(f"{net}.base", width, self.arm, at=at, layer="met1", net=net)
        cell.rect(f"{net}.left", self.arm, self.depth, at=base.ul, layer="met1", net=net)
        cell.rect(f"{net}.right", self.arm, self.depth, at=base.ur, own="lr", layer="met1", net=net)
        out[net] = base
        at = base.lr + vec(2 * um, 0 * nm)
    return Bundle(out)


def notch_spacing(lib, pdk):
    return lib.layout(Notches()), pins_only("A", "B"), None


def _notch(cell, net: str) -> Rect:
    left, base, right = (cell[f"{net}.{k}"].bbox for k in ("left", "base", "right"))
    return Rect(left.r, base.t, right.l, left.t)


def notch_spacing_predicates(cell):
    widths = {n: _notch(cell, n).r - _notch(cell, n).l for n in "AB"}
    holes = [len(p) for p in region.native("union", [s for s in cell.shapes if s.layer == "met1"])["polygons"]]
    out = [check("each U is one merged polygon (a notch, not a gap between shapes)", [1, 1], holes),
           check("notch widths (A at met1.2, B under it)", {"A": rule("met1.2"), "B": rule("met1.2") - G}, widths)]
    if (pdk := with_tools()) is not None:
        res, _ = drc(cell, pdk)
        nb = _notch(cell, "B")
        inside = all(nb.l - G <= m["box"][0] and m["box"][2] <= nb.r + G for m in res["markers"])
        out.append(check("Magic flags met1.2 in notch B only", True, res["count"] > 0 and inside,
                         f"{res['count']} markers {sorted(res['by_rule'])}"))
    return out


@block(io=Io(A=InOut, B=InOut))
class LineEnd:
    """A met1 line whose end faces a perpendicular met1 bar of another net at met1.2."""
    length: Length = 3 * um


@layout(LineEnd, SKY130)
def line_end_layout(self: LineEnd, cell):
    w = rule("met1.1") * nm
    line = cell.rect("line", self.length, w, layer="met1", net="A")
    bar = cell.rect("bar", w, 2 * um, at=line.anchor("right") + vec(rule("met1.2") * nm, 0 * nm), own="left",
                    layer="met1", net="B")
    return Bundle(A=line, B=bar)


def end_of_line_spacing(lib, pdk):
    return lib.layout(LineEnd()), pins_only("A", "B"), None


def end_of_line_spacing_predicates(cell):
    gap = cell["bar"].bbox.l - cell["line"].bbox.r
    return [check("line end to the bar = met1.2 (side spacing)", rule("met1.2"), gap, "nm"),
            check("end-of-line rules in the SKY130 Magic deck: none", [],
                  _deck_mentions(r"end.?of.?line", r"\beol\b", r"line.?end"))]


# ------------------------------------------------------------ ESD keep-out

KEEPOUT = 10 * um       # this example's pad keep-out for core devices: the Magic deck has no ESD layout rule
PAD = 20 * um
CLAMP_GAP = 3 * um      # clamp diffusion to the pad edge


def _up_to_met5(cell, at, net: str, size=3 * um):
    """met3 → met5 at `at` (a point in nm): met3 and met4 landings `size` square, a via3
    array and a via4 array (Magic's own cut sizes, cut("VIA3"/"VIA4")) centred on it."""
    x, y, h = at[0], at[1], size.int() // 2
    for layer in ("met3", "met4"):
        cell.draw(Shape(layer, Rect(x - h, y - h, x + h, y + h), net=net, name=f"{layer}.{net}"))
    for layer, cif, n in (("via3", "VIA3", 4), ("via4", "VIA4", 2)):
        _, c, sp = cut(cif)
        span = n * c + (n - 1) * sp
        for i in range(n):
            for j in range(n):
                l, b = x - span // 2 + i * (c + sp), y - span // 2 + j * (c + sp)
                cell.draw(Shape(layer, Rect(l, b, l + c, b + c), net=net, name=f"{layer}.{net}.{i}.{j}"))


@block(io=Io(IO=InOut, VSS=InOut, VDD=InOut, gk=In, dk=InOut, sk=InOut))
class PadClamp:
    """A met5 pad with a gate-grounded NMOS clamp (drain on the pad; gate, source and bulk on VSS)
    `CLAMP_GAP` beside it, ringed by a contacted p-tap ring on VSS and, outside it, an n-tap ring
    in its own n-well on VDD (the electron-collecting ring); a core NMOS held outside the pad's
    `KEEPOUT`."""
    clamp_w: Length = 2 * um
    nf: int = 8


@layout(PadClamp, SKY130)
def pad_clamp_layout(self: PadClamp, cell):
    lib = cell.lib
    clamp = unit_array(cell, NmosTile(self.clamp_w, self.nf, RIGHT), ["C"], gap=(0 * nm, 0 * nm))
    core = unit_array(cell, NmosTile(1 * um, 1, RIGHT), ["K"], gap=(0 * nm, 0 * nm))
    c = clamp["C"][0]
    diff = next(r for r in flatten(c.cell) if r["layer"] == "diff")["box"]
    right = c.transformation.apply(diff[2], diff[1])[0]
    climb = 2500      # the pad hangs from the drain strap: its via stack sits this far inside (met5.3)
    m1 = strap_mos(cell, clamp, {"C": ("VSS", "IO")}, source="VSS")      # gate-grounded: gate on the source
    io = m1["IO"].shape.bbox
    pad = cell.rect("pad", PAD, PAD, at=cell.origin + vec((right + CLAMP_GAP.int()) * nm,
                                                          ((io.b + io.t) // 2 - climb) * nm), layer="met5", net="IO")
    keep = cell.draw(Shape("rla.keepout", pad.bbox.expand(KEEPOUT), name="keepout"))
    k = core["K"][0]
    k.translate((keep.bbox.l - k.bbox.r - 1000) * nm, 0 * nm)
    mk = strap_mos(cell, core, {"K": ("gk", "dk")}, source="sk")
    cell.solve()
    # The rings go round the clamp and its straps (gate jumper included), not the core device.
    mine = [c.bbox] + [s.bbox for s in cell.shapes if s.name.startswith(("VSS.", "IO."))]
    around = Rect(min(b.l for b in mine), min(b.b for b in mine), max(b.r for b in mine), max(b.t for b in mine))
    pring = tap_ring(cell, "esd.p", around, clearance=500 * nm, net="VSS")
    nring = tap_ring(cell, "esd.n", around.expand(500 * nm + TAP_W * nm), clearance=600 * nm, net="VDD", n=True)
    # The source strap runs west onto the p-tap ring: the clamp's source and bulk are one VSS.
    src, w = m1["VSS"].shape, pring.W.member
    ys, h, xw = (src.bbox.b + src.bbox.t) // 2, M1_LINE // 2, w.bbox.l + (w.bbox.r - w.bbox.l) // 2
    cuts(cell, "esd.p.src", Point(w.cx, src.cy), "li1", "met1", net="VSS")
    cell.draw(Shape("met1", Rect(xw - h, ys - h, src.bbox.l, ys + h), net="VSS", name="esd.p.src.m1"))
    # The drain strap runs east under the pad and climbs to met5 there.
    to = (pad.bbox.l + climb, (io.b + io.t) // 2)
    cell.draw(Shape("met1", Rect(io.l, io.b, to[0] + 400, io.t), net="IO", name="io.east"))
    cell.instance(lib.layout(ViaStack("met1", "met3")), "io.up").translate(to[0] * nm, to[1] * nm)
    _up_to_met5(cell, to, "IO")
    return Bundle(IO=pad, VSS=pring.S.member, VDD=nring.S.member, gk=mk["gk"].shape, dk=mk["dk"].shape,
                  sk=mk["sk"].shape)


def esd_keepout(lib, pdk):
    clamp = PadClamp()
    ref = reference(pdk, ("IO", "VSS", "VDD", "gk", "dk", "sk"), [
        (NFET, ("IO", "VSS", "VSS", "VSS"), mos(clamp.clamp_w.int() / 1000 * clamp.nf, clamp.nf), 1),   # w: all fingers
        (NFET, ("dk", "gk", "sk", "VSS"), mos(), 1)])
    return lib.layout(clamp), ref, None


def _diffs(cell, unit: str) -> list[dict]:
    return [r for r in flatten(cell) if r["layer"] == "diff" and r["name"].startswith(unit)]


def _hole(cell, ring: str) -> list:
    """The hole of ring `ring`'s tap (one polygon with one hole), [] when it is not closed."""
    union = region.native("union", [s for s in cell.shapes if s.name.startswith(ring + ".tap.")])["polygons"]
    return [Polygon(union[0][1])] if len(union) == 1 and len(union[0]) == 2 else []


def esd_keepout_predicates(cell):
    keep, pad = cell["keepout"].bbox, cell["pad"].bbox
    clamp, core = _diffs(cell, "unit.C"), _diffs(cell, "unit.K")
    gap = pad.l - max(r["box"][2] for r in clamp)
    nets, shapes = _joined(cell, "pad")
    c = cell["unit.C.0.0"]
    drains = {f"{c.name}/{s.name}" for s in c.cell.bundle.sd[1::2]}
    pin, nin = _hole(cell, "esd.p"), _hole(cell, "esd.n")
    ring_net = lambda r: _joined(cell, next(s.name for s in cell.shapes if s.name.startswith(r + ".li.")))[0]
    gate_nets, gate_shapes = _joined(cell, f"{c.name}/{c.cell.bundle.g[0].name}")
    on_ring = any(n.startswith("esd.p.li.") for n in gate_shapes)
    return [check("core diffusion inside the keep-out", 0, region.area(region.intersect(core, [keep])), "nm²"),
            check("clamp beside the pad, inside the keep-out", True,
                  region.area(region.subtract(clamp, [keep])) == 0 and gap == CLAMP_GAP.int(), f"{gap} nm to the pad"),
            check("pad reaches the clamp drains, and only them", (["IO"], True), (nets, drains <= shapes)),
            check("gate grounded: the clamp's gate is one conductor with its source and the p-tap ring (VSS)",
                  (["VSS"], True), (gate_nets, on_ring)),
            check("both rings closed", (True, True), (bool(pin), bool(nin))),
            check("clamp diffusion (all pad-connected diffusion) inside the p-tap ring, the core device outside both",
                  (0, 0), (region.area(region.subtract(clamp, pin)) if pin else None,
                           region.area(region.intersect(core, nin)) if nin else None), "nm²"),
            check("p-tap ring on VSS, n-tap ring on VDD (the electron-collecting ring)", (["VSS"], ["VDD"]),
                  (ring_net("esd.p"), ring_net("esd.n")))]


# --------------------------------------------------------------- pin access

M2_PITCH = rule("met2.1") + rule("met2.2")       # met2 tracks: one minimum line plus one minimum space


@block(io=Io(OUT=InOut, IN=In, VSS=InOut, b=InOut))
class PinOnTrack:
    """An NMOS whose drain comes up to an `OUT` pin on a met2 track over the device; the gate's
    met2 line runs two tracks above, so the pin's own track and both neighbours stay free
    over the pin (its access region)."""
    w: Length = 1 * um
    pin: Length = 1 * um


@layout(PinOnTrack, SKY130)
def pin_on_track_layout(self: PinOnTrack, cell):
    lib = cell.lib
    units = unit_array(cell, NmosTile(self.w, 1, RIGHT), ["A"], gap=(0 * nm, 0 * nm))
    m1 = strap_mos(cell, units, {"A": ("IN", "OUT")}, source="VSS")
    cell.solve()
    out, inp = m1["OUT"].shape.bbox, m1["IN"].shape.bbox
    top = units["A"][0].bbox.t
    k = -(-top // M2_PITCH) + 1                                       # first track clear above the device
    y_pin, y_in = k * M2_PITCH, (k + 2) * M2_PITCH
    w2 = rule("met2.1")
    vx, vy = out.r - 300, (out.b + out.t) // 2
    cell.instance(lib.layout(ViaStack("met1", "met2")), "out.via").translate(vx * nm, vy * nm)
    cell.draw(Shape("met2", Rect(vx - 150, vy, vx + 150, y_pin), net="OUT", name="out.riser"))
    pin = cell.draw(Shape("met2", Rect(vx - 150, y_pin - w2 // 2, vx - 150 + self.pin.int(), y_pin + w2 // 2),
                          net="OUT", name="pin"))
    # The gate climbs west of the device, then its met2 line runs two tracks above the pin.
    gx, gy = units["A"][0].bbox.l - 1000, (inp.b + inp.t) // 2
    cell.draw(Shape("met1", Rect(gx - 200, inp.b, inp.r, inp.t), net="IN", name="in.west"))
    cell.instance(lib.layout(ViaStack("met1", "met2")), "in.via").translate(gx * nm, gy * nm)
    cell.draw(Shape("met2", Rect(gx - 150, gy, gx + 150, y_in + w2 // 2), net="IN", name="in.riser"))
    line = cell.draw(Shape("met2", Rect(gx - 150, y_in - w2 // 2, pin.bbox.r + 1000, y_in + w2 // 2),
                           net="IN", name="in.line"))
    access = pin.bbox
    cell.draw(Shape("rla.keepout", Rect(access.l, y_pin - M2_PITCH - w2 // 2, access.r, y_pin + M2_PITCH + w2 // 2),
                    name="access"))
    return Bundle(OUT=pin, IN=line, VSS=m1["VSS"].shape, b=_bulk_tap(cell, units["A"][0], right=True))


def pin_access(lib, pdk):
    ref = reference(pdk, ("OUT", "IN", "VSS", "b"), [(NFET, ("OUT", "IN", "VSS", "b"), mos(), 1)])
    return lib.layout(PinOnTrack()), ref, None


def pin_access_predicates(cell):
    pin, access = cell["pin"].bbox, cell["access"].bbox
    others = [s for s in cell.shapes if s.layer == "met2" and s.net != "OUT"]
    nets, shapes = _joined(cell, "pin")
    u = cell["unit.A.0.0"]
    drain = f"{u.name}/{u.cell.bundle.sd[1].name}"
    return [check("pin centred on a met2 track", 0, ((pin.b + pin.t) // 2) % M2_PITCH, f"pitch {M2_PITCH} nm"),
            check("access region (the pin's track and both neighbours) free of other met2", 0,
                  region.area(region.intersect(others, [access])) if others else 0, "nm²"),
            check("pin reaches the drain, on its net alone", (["OUT"], True), (nets, drain in shapes)),
            check("pin lies over the device", True, pin.b > max(s.bbox.t for s in cell.shapes if s.net == "OUT"
                                                                   and s.layer == "met1"))]


# -------------------------------------------------------- voltage domains

MV_NWELL_TAP = rule("diff/tap.19", "allnwell")  # 330: n-well past an MV n-tap


@block(io=Io(VDD=InOut, VDD5=InOut))
class WellPair:
    """A 1.8 V n-well (an NtapTile) and a 5 V n-well (the same tap under HVI, its well
    diff/tap.19 past the tap) `spacing` apart, each tap on its own supply."""
    spacing: Length = rule("nwell.8") * nm


@layout(WellPair, SKY130)
def well_pair_layout(self: WellPair, cell):
    tile = cell.lib.layout(NtapTile(1, 2))
    lv = cell.instance(tile, "lv")
    hv = cell.instance(tile, "hv")
    well = lambda i: next(r["box"] for r in flatten(i.cell) if r["layer"] == "nwell")
    tap = next(r["box"] for r in flatten(tile) if r["layer"] == "tap")
    hv_well = Rect(tap[0], tap[1], tap[2], tap[3]).expand(MV_NWELL_TAP * nm)
    hv.translate((well(lv)[2] + self.spacing.int() - hv_well.l) * nm, 0 * nm)
    w = hv_well.transformed(hv.transformation)
    cell.draw(Shape("nwell", w, name="hv.nwell"))
    cell.draw(Shape("hvi", w, name="hv.hvi"))
    return Bundle(VDD=lv.io.vpb, VDD5=hv.io.vpb)


def voltage_domain_spacing(lib, pdk):
    return lib.layout(WellPair()), pins_only("VDD", "VDD5"), None


def _wells(cell) -> tuple[list[dict], list[dict]]:
    rows = flatten(cell)
    lv = [r for r in rows if r["layer"] == "nwell" and r["name"].startswith("lv")]
    hv = [r for r in rows if r["layer"] == "nwell" and r["name"].startswith("hv")]
    return lv, hv


def voltage_domain_spacing_predicates(cell):
    lv, hv = _wells(cell)
    gap = min(h["box"][0] for h in hv) - max(r["box"][2] for r in lv)
    hvi = [r for r in flatten(cell) if r["layer"] == "hvi"]
    out = [check("HV well is the HVI one", True, region.area(region.subtract(hv, hvi)) == 0),
           check("LV to HV n-well = nwell.8, above nwell.2a", True, gap == rule("nwell.8") > rule("nwell.2a"),
                 f"{gap} nm (nwell.8 {rule('nwell.8')}, nwell.2a {rule('nwell.2a')})")]
    if (pdk := with_tools()) is not None:
        full, _ = drc(cell, pdk, style="drc(full)")
        bad, _ = drc(Library(SKY130).layout(WellPair(rule("nwell.2a") * nm)), pdk, style="drc(full)")
        out += [check("drc(full) clean (nwell.8 is a full-style rule)", {}, full["by_rule"]),
                check("at nwell.2a instead, drc(full) flags nwell.8", ["nwell.8"], sorted(bad["by_rule"]),
                      f"{bad['count']} markers")]
    return out


# ------------------------------------------------------------- the table

REAL = {
    "minimum-width-area": {
        "title": "met1 at minimum width and area",
        "about": "One met1 rectangle exactly met1.1 (140 nm) wide, its length the least on the 5 nm grid "
                 "that meets met1.6 (83 000 nm²): 595 nm. DRC clean; one grid step shorter would fail met1.6, "
                 "so the width rule alone does not fix the shape.",
        "build": minimum_width_area,
        "show": ("MinWidthArea", "min_width_area_layout", "minimum_width_area"),
        "expect": CLEAN,
        "predicates": minimum_width_area_predicates,
    },
    "density-fill": {
        "title": "met1 fill in a 70 µm density tile",
        "about": "A 70 µm window (check_density.py's tile) with one 1 µm met1 signal wire across it, then "
                 "2.2 µm met1 fill squares on a 3.39 µm pitch kept 1 µm off the wire. Alone the wire is far "
                 "below the PDK's met1 minimum; with fill the tile sits inside check_density.py's MET1 limits. "
                 "The script applies its limits only to whole 700 µm windows, so this tile's density is compared "
                 "to them here, and must equal the drawn union.",
        "build": density_fill,
        "show": ("FilledWindow", "filled_window_layout", "density_fill"),
        "expect": CLEAN,
        "predicates": density_fill_predicates,
    },
    "density-union-overlap": {
        "title": "Density counts overlapping met1 once",
        "about": "Two 20 × 70 µm met1 rectangles overlapping by 10 µm in one 70 µm tile (a 1 µm met1 mark in "
                 "the far corner makes the layout's bbox the tile, which check_density.py measures within). "
                 "The script reports 3/7 of the tile, the union; summing the rectangles would say 4/7.",
        "build": density_union_overlap,
        "show": ("OverlapWindow", "overlap_window_layout", "density_union_overlap"),
        "expect": CLEAN,
        "predicates": density_union_overlap_predicates,
    },
    "metal-slotting": {
        "title": "Slotted met3 power plate",
        "about": "A 15 × 13 µm met3 plate built as four 2.5 µm strips between two 2.5 µm end bars, leaving three "
                 "1 µm slots. No piece is wider than met3.3d's 3 µm, so an unrelated met3 line runs at plain "
                 "met3.2 (300 nm) along it, where a solid plate would need met3.3d's 400 nm. The SKY130 deck "
                 "has no slotting rule of its own; slotting is what keeps the wide-metal rule from applying.",
        "build": metal_slotting,
        "show": ("SlottedPlate", "slotted_plate_layout", "metal_slotting"),
        "expect": CLEAN,
        "predicates": metal_slotting_predicates,
    },
    "antenna-layer-jump": {
        "title": "Antenna: met2 jump next to the gate",
        "about": "Two NmosTile(w = 420 nm) gates, each driving 200 µm of met1. G1's run starts at its gate; "
                 "G2's run reaches its gate over a 3 µm met2 bridge, so while met1 is etched G2 carries only a "
                 "stub. The PDK's check_antenna.py (rla.verify.antenna_job) flags G1 on metal1 and passes G2.",
        "build": antenna_layer_jump,
        "show": ("AntennaPair", "antenna_pair_layout", "_gate_run", "antenna_layer_jump"),
        "expect": CLEAN,
        "predicates": antenna_layer_jump_predicates,
    },
    "antenna-diode": {
        "title": "Antenna: diode on the gate net",
        "about": "The same two gates on 200 µm of met1 each; G2 also has a 1 × 1 µm diode_pw2nd_05v5 (Diode) "
                 "beside the gate, joined to its run by a met1 stub. Magic's antenna check treats a net with "
                 "non-FET diffusion as tied down (sky130A.tech `tiedown alldiffnonfet`), so check_antenna.py "
                 "flags only G1. LVS sees the diode as the PDK's D element.",
        "build": antenna_diode,
        "show": ("AntennaPair", "antenna_pair_layout", "_gate_run", "antenna_diode"),
        "expect": CLEAN,
        "predicates": antenna_diode_predicates,
    },
    "esd-keepout": {
        "title": "Pad, ringed GGNMOS clamp and core keep-out",
        "about": "Hastings 3e §14.4.1 Fig 14.30 (the gate-grounded NMOS pad clamp) and §14.2.3 Fig 14.12 (the "
                 "electron-collecting ring round a pad-connected NMOS). A 20 µm met5 pad; an NmosTile(w = 2 µm, "
                 "nf = 8) clamp 3 µm beside it, drains climbing to the pad through via1–via4, gate jumpered to "
                 "source on met1 and the source strap tied onto a contacted p-tap ring (G = S = B = VSS); outside "
                 "that ring an n-tap ring in its own n-well on VDD; a core NMOS held outside a 10 µm keep-out round "
                 "the pad. Not shown: drain ballasting (the tile has no drain contact-to-gate spacing option) and "
                 "a ring width set from the well depth (tap_ring has one width). The keep-out width is this "
                 "example's choice: the Magic deck has no ESD layout rule and SKY130's open kit no ESD model, so "
                 "only the floorplan and connectivity are claimed.",
        "build": esd_keepout,
        "show": ("PadClamp", "pad_clamp_layout", "_up_to_met5", "esd_keepout"),
        "expect": CLEAN,
        "predicates": esd_keepout_predicates,
    },
    "pin-access": {
        "title": "Output pin on a met2 track",
        "about": "An NmosTile(w = 1 µm) drain strapped on met1, a via1 and a met2 riser up to an OUT pin on the "
                 "first met2 track (met2.1 + met2.2 pitch) clear above the device. The gate's met2 line runs two "
                 "tracks higher, so the pin's track and both neighbours over the pin stay free (the access "
                 "region, drawn on rla.keepout).",
        "build": pin_access,
        "show": ("PinOnTrack", "pin_on_track_layout", "pin_access"),
        "expect": CLEAN,
        "predicates": pin_access_predicates,
    },
    "voltage-domain-spacing": {
        "title": "1.8 V and 5 V n-wells at nwell.8",
        "about": "Two NtapTile(1, 2) n-wells on VDD and VDD5; the 5 V one under HVI with its well diff/tap.19 "
                 "(330 nm) past the MV tap, 2 µm (nwell.8) from the 1.8 V well. nwell.8 is a drc(full) rule, so "
                 "beyond the fast-style sign-off a drc(full) run is clean here and flags nwell.8 when the same "
                 "pair sits at the LV-only nwell.2a (1.27 µm).",
        "build": voltage_domain_spacing,
        "show": ("WellPair", "well_pair_layout", "voltage_domain_spacing"),
        "expect": CLEAN,
        "predicates": voltage_domain_spacing_predicates,
    },
    "multipatterning-coloring": {
        "title": "Colouring: not applicable to SKY130",
        "about": "Three met1 lines at met1.2. Their conflict graph (pairs at minimum spacing) is the path "
                 "L–C–R, which two colours cover. SKY130 is single-patterned: its Magic deck has no colour or "
                 "mask rule, so the graph is computed and nothing in the deck checks it.",
        "build": multipatterning_coloring,
        "show": ("ThreeLines", "three_lines_layout", "multipatterning_coloring"),
        "expect": CLEAN,
        "predicates": multipatterning_coloring_predicates,
    },
    "notch-spacing": {
        "title": "met1 notch at and under met1.2",
        "about": "Two met1 U shapes, each one merged polygon. A's notch is met1.2 (140 nm), B's one grid step "
                 "less (135 nm). Magic flags met1.2 inside B's notch only: spacing applies within one polygon.",
        "build": notch_spacing,
        "show": ("Notches", "notches_layout", "notch_spacing"),
        "expect": {"drc": {"fails": ["met1.2"]}, "lvs": "match"},
        "predicates": notch_spacing_predicates,
    },
    "end-of-line-spacing": {
        "title": "Line end: not in the SKY130 deck",
        "about": "A minimum-width met1 line ends 140 nm (met1.2) from a met1 bar of another net. DRC clean: "
                 "the Magic deck has no end-of-line rule, so a line end needs only side spacing. Reported as not "
                 "in the deck, not as checked.",
        "build": end_of_line_spacing,
        "show": ("LineEnd", "line_end_layout", "end_of_line_spacing"),
        "expect": CLEAN,
        "predicates": end_of_line_spacing_predicates,
    },
}
