"""Fundamental analog blocks on SKY130, drawn by relations (`rla.kit` placement and straps) and
renamed to the caller's nets: the four generators Schemify asks Secular for.

    from rla.generators import diff_pair
    g = diff_pair(w_nm=1000, l_nm=150, units=2, polarity="n", pins={"da": "outp", "b": "vss"})
    g.write_gds("dp.gds")                              # top cell `g.name`, pins labelled outp, db, ...
    g.verify(layoutrack.pdk("sky130A"), sprack.PDK("sky130A"))   # Magic DRC + Netgen LVS against g.reference(...)

| kind             | parameters (nm; as Schemify's core generators)  | generator ports          |
|------------------|--------------------------------------------------|--------------------------|
| `diff_pair`      | `w_nm, l_nm, units, polarity`; `units` even      | `da db ga gb s b`        |
| `current_mirror` | `w_nm, l_nm, ref_units, out_units, polarity`     | `ref out s b`            |
| `mos_cap`        | `w_nm, l_nm, units, polarity`                    | `top bot b`              |
| `res_array`      | `w_nm, l_nm, units`; `w_nm` an xhigh_po width    | `p n b`                  |

`pins` maps a generator port to the caller's net; a port not in it keeps its name. `Generated.pins`
and `.ports` are then in the caller's nets, and the cell's GDS labels and the reference netlist use
them. Two ports given one net are labelled twice and not joined inside the cell (the caller joins
them: the source rail and the bulk ring are apart), so `verify` reports that net open.

MOS blocks are one row of single-finger `NmosTile` / `PmosTile` units (a dummy at each end for the
pair and the mirror, common-centroid order), straps on met1, a contacted tap ring for the bulk `b`
(an n-tap in one solid n-well for `polarity="p"`). A dummy has every terminal on the source net `s`
(not on the bulk, as Schemify's old core drew them: the ring is not reachable on met1), so the
reference lists it as an off device. `res_array` is `units` xhigh_po strips in series from `p` to
`n` between an end dummy tied to `p` and one tied to `n`; `b` is the substrate, pinned on a p-tap
(Schemify's core had no `b`: the extractor reads the resistor's body terminal).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import Bundle, In, InOut, Io, Length, Library, Point, Span, block, layout, nm, um
from . import verify as V
from .kit import UNIT_GAP, finish, reference, site, strap, strap_mos, unit_array
from .sky130 import (L_MAX, L_MIN, M1_LINE, M1_SPACE, RES_WIDTHS, RIGHT, SD_EXT, SKY130, W_MIN, NmosTile, OutOfRange,
                     PmosTile, PrecisionResistorCell, PtapTile, _track_idx, rule)

_LIB = Library(SKY130)
NFET, PFET = "sky130_fd_pr__nfet_01v8", "sky130_fd_pr__pfet_01v8"
RES = "sky130_fd_pr__res_xhigh_po"
UNITS_MAX = 256                     # Schemify's core: most devices (or strips) in one block, dummies included
MOS_GAP = (UNIT_GAP[0], 230 * nm)   # x: diff/tap.3 between unit diffusions; y: rows would keep the met1 track pitch
RES_GAP = (250 * nm, 0 * nm)        # urpm tiles abut at the rpm 0.4 µm poly spacing, 250 nm more for li.3 between heads
TRACK = M1_LINE + M1_SPACE          # met1 pitch, nm
COLUMN = 600 * nm                   # the met1 column joining an end dummy's two heads, past the row
TAP_OUT = 1500 * nm                 # the substrate tap's centre west of the row: poly.9 (480 nm) from the widest strip


def centroid(a: int, b: int) -> str:
    """A symmetric order of `a` units "A" and `b` units "B" (common centroid in one dimension): one
    half interleaved evenly, the odd units in the middle, the half mirrored. `centroid(2, 2)` is
    "ABBA", `centroid(1, 2)` "BAB" (Schemify's `generator.centroid`)."""
    ha, hb, ia, ib, half = a // 2, b // 2, 0, 0, []
    while ia + ib < ha + hb:
        if ia < ha and (ia * (ha + hb) <= (ia + ib) * ha or ib == hb):
            half.append("A")
            ia += 1
        else:
            half.append("B")
            ib += 1
    return "".join(half) + "A" * (a % 2) + "B" * (b % 2) + "".join(reversed(half))


# ------------------------------------------------------------------ MOS rows

def _row(cell, polarity: str, w, l, word: str, nets: dict, source: str = "s"):
    """One row of units `word` (labels into `nets`: label -> (gate net, drain net)), strapped, in its tap ring."""
    tile = (NmosTile if polarity == "n" else PmosTile)(w, 1, RIGHT, l)
    units = unit_array(cell, tile, [word], gap=MOS_GAP)
    return finish(cell, strap_mos(cell, units, {k: nets[k] for k in units}, source=source),
                  n=polarity == "p", fill=polarity == "p")


@block(io=Io(da=InOut, db=InOut, ga=In, gb=In, s=InOut, b=InOut))
class DiffPair:
    """Devices A (`da`, `ga`) and B (`db`, `gb`) on source `s`, `units` fingers each, common centroid,
    a dummy at each end."""
    w: Length
    l: Length
    units: int
    polarity: str = "n"


@layout(DiffPair, SKY130)
def _diff_pair(self: DiffPair, cell):
    word = "D" + centroid(self.units, self.units) + "D"
    return _row(cell, self.polarity, self.w, self.l, word,
                {"A": ("ga", "da"), "B": ("gb", "db"), "D": ("s", "s")})


@block(io=Io(ref=InOut, out=InOut, s=InOut, b=InOut))
class CurrentMirror:
    """A diode-connected reference (drain and gate on `ref`, `ref_units` fingers) and an output (`out`,
    gate on `ref`, `out_units` fingers) on source `s`, interleaved common centroid, a dummy at each end."""
    w: Length
    l: Length
    ref_units: int
    out_units: int
    polarity: str = "n"


@layout(CurrentMirror, SKY130)
def _current_mirror(self: CurrentMirror, cell):
    word = "D" + centroid(self.ref_units, self.out_units).translate(str.maketrans("AB", "RO")) + "D"
    return _row(cell, self.polarity, self.w, self.l, word,
                {"R": ("ref", "ref"), "O": ("ref", "out"), "D": ("s", "s")})


@block(io=Io(top=InOut, bot=InOut, b=InOut))
class MosCap:
    """`units` fingers in parallel: gates on `top`, source and drain together on `bot`."""
    w: Length
    l: Length
    units: int
    polarity: str = "n"


@layout(MosCap, SKY130)
def _mos_cap(self: MosCap, cell):
    return _row(cell, self.polarity, self.w, self.l, "C" * self.units, {"C": ("top", "bot")}, source="bot")


# ------------------------------------------------------------------ resistor

def _tracks(port) -> list:
    """Met1 track centres over an li1 head, bottom up."""
    n = int((port.height.value - 400) // TRACK) + 1
    return [port.bottom + (200 + k * TRACK) * nm for k in range(n)]


@block(io=Io(p=InOut, n=InOut, b=InOut))
class ResArray:
    """`units` xhigh_po strips of width `w` and body length `l` in series from `p` to `n`, one row; the
    first strip enters at its top head, each link joins the next heads alternately bottom and top.
    An end dummy strip each side has both heads on the nearer of `p`, `n`, joined by a met1 column
    past the row."""
    w: Length
    l: Length
    units: int


@layout(ResArray, SKY130)
def _res_array(self: ResArray, cell):
    n = self.units
    units = unit_array(cell, PrecisionResistorCell(self.w, self.l, "vert"), ["D" + "A" * n + "D"], gap=RES_GAP)
    row = sorted((u for us in units.values() for u in us), key=lambda u: site(u)[1])
    head = lambda u, end: u.ports.p if end == "t" else u.ports.n
    flip = {"t": "b", "b": "t"}
    enter = lambda i: "t" if i % 2 else "b"          # unit i (1..n) is entered by this head
    y = {e: _tracks(head(row[0], e))[0] for e in "tb"}
    xw, xe = row[0].left - COLUMN, row[-1].right + COLUMN
    out = {}
    out["p"] = strap(cell, "p.t", [head(row[0], "t"), head(row[1], "t")], y["t"], net="p", start=xw)
    strap(cell, "p.b", [head(row[0], "b")], y["b"], net="p", start=xw)
    for i in range(1, n):                              # link i joins the heads unit i leaves by and unit i + 1 enters by
        e = flip[enter(i)]
        strap(cell, f"x{i}", [head(row[i], e), head(row[i + 1], e)], y[e], net=f"x{i}")
    last = flip[enter(n)]                              # the free end of the last unit, and the dummy beside it
    out["n"] = strap(cell, "n.f", [head(row[n], last), head(row[n + 1], last)], y[last], net="n", to=xe)
    strap(cell, "n.o", [head(row[n + 1], flip[last])], y[flip[last]], net="n", to=xe)
    for name, x, net in (("p.col", xw, "p"), ("n.col", xe, "n")):
        cell.box(name, Span(x - 200 * nm, x + 200 * nm), Span(y["b"] - 200 * nm, y["t"] + 200 * nm), layer="met1", net=net)
    tap = cell.generate(PtapTile(1, 1), "btap").free()
    cell.require(Point(tap.cx, tap.cy) == Point(row[0].left - TAP_OUT, row[0].ports.n.top + 1 * um))
    cell.solve()
    return Bundle(p=out["p"].shape, n=out["n"].shape, b=tap.io.vnb)


# ------------------------------------------------------------------ results

@dataclass
class Generated:
    """A generated cell in the caller's nets: `cell`, its `ports` (unique nets, generator order),
    `pins` (net -> shapes), and the reference `devices` (`rla.kit.reference` rows)."""
    kind: str
    name: str
    cell: object
    ports: tuple
    pins: dict
    devices: list

    def reference(self, pdk):
        """A SpiceRack circuit `.subckt <name> <ports>` of this block; None without `pdk`."""
        return reference(pdk, self.ports, self.devices, self.name)

    def write_gds(self, path: str) -> None:
        """The layout as GDS, top cell `name`, each pin a pin shape and label on its net."""
        V.write_gds(self.cell, path, self.name, self.pins)

    def verify(self, layout_pdk, spice_pdk, workdir: str | None = None) -> dict:
        """Magic DRC and Netgen LVS against `reference(spice_pdk)` (`rla.verify.verify`)."""
        return V.verify(self.cell, self.reference(spice_pdk), layout_pdk, workdir, top=self.name, pins=self.pins)


def _finish(kind: str, name: str, blk, pins: dict | None, devices) -> Generated:
    """Build `blk`, rename its ports through `pins`, and map the reference devices' nets the same way."""
    cell = _LIB.layout(blk)
    ports = list(type(blk).__rla_io__)
    pins = dict(pins or {})
    if bad := sorted(set(pins) - set(ports)):
        raise ValueError(f"{kind}: no port {', '.join(bad)}; ports are {', '.join(ports)}")
    if not re.fullmatch(r"[A-Za-z0-9_]+", name):
        raise ValueError(f"cell name {name!r}: letters, digits and _ only")
    net = lambda p: pins.get(p, p)
    shapes: dict[str, list] = {}
    for p in ports:
        shapes.setdefault(net(p), []).append(cell.bundle[p])
    rows = [(dev, tuple(net(t) for t in terms), params, count) for dev, terms, params, count in devices]
    return Generated(kind, name, cell, tuple(shapes), shapes, rows)


def _sd_tracks(w: int) -> int:
    """Met1 tracks over a tile's s/d li1 (mos.rs:383-384): one each for `s`, the drains."""
    return _track_idx(M1_LINE, M1_SPACE, w + SD_EXT, True) - _track_idx(M1_LINE, M1_SPACE, -SD_EXT, False) + 1


def _mos(kind: str, w_nm: int, l_nm: int, polarity: str) -> tuple[Length, Length, str]:
    g = SKY130.grid
    if polarity not in ("n", "p"):
        raise ValueError(f"{kind}: polarity {polarity!r}: n or p")
    if w_nm % g or w_nm < W_MIN:
        raise OutOfRange(f"{kind}: w {w_nm} nm: a multiple of {g} nm, at least {W_MIN} nm")
    if l_nm % g or not L_MIN <= l_nm <= L_MAX:
        raise OutOfRange(f"{kind}: l {l_nm} nm: a multiple of {g} nm, from {L_MIN} to {L_MAX} nm")
    return w_nm * nm, l_nm * nm, NFET if polarity == "n" else PFET


def _count(kind: str, what: str, n: int, lo: int = 1, hi: int = UNITS_MAX - 2) -> None:
    if not lo <= n <= hi:
        raise OutOfRange(f"{kind}: {what} {n}: {lo} to {hi}")


def _head_gap(w: int, l: int) -> int:
    """nm between the li1 of a resistor unit's two heads (negative: they overlap)."""
    t = _LIB.layout(PrecisionResistorCell(w * nm, l * nm, "vert"))
    return t.bundle.p.bbox.b - t.bundle.n.bbox.t


def diff_pair(*, w_nm: int, l_nm: int, units: int, polarity: str = "n", pins: dict | None = None,
              cell: str = "diff_pair") -> Generated:
    """Devices A and B of `units` fingers each (an even count), common centroid, an end dummy each
    side. Ports `da db ga gb s b`."""
    w, l, dev = _mos("diff_pair", w_nm, l_nm, polarity)
    if units % 2 or units < 2:
        raise OutOfRange(f"diff_pair: units {units}: an even count per device (2, 4, ...)")
    w_min = next(x for x in range(W_MIN, 100_000, SKY130.grid) if _sd_tracks(x) >= 3)
    if w_nm < w_min:
        raise OutOfRange(f"diff_pair: w {w_nm} nm: at least {w_min} nm (one met1 track each for s, da and db over a unit)")
    _count("diff_pair", "units", 2 * units)
    p = dict(w=w_nm / 1000, l=l_nm / 1000, nf=1)
    return _finish("diff_pair", cell, DiffPair(w, l, units, polarity), pins, [
        (dev, ("da", "ga", "s", "b"), p, units), (dev, ("db", "gb", "s", "b"), p, units),
        (dev, ("s", "s", "s", "b"), p, 2)])


def current_mirror(*, w_nm: int, l_nm: int, ref_units: int, out_units: int, polarity: str = "n",
                   pins: dict | None = None, cell: str = "current_mirror") -> Generated:
    """A diode-connected reference of `ref_units` fingers and an output of `out_units`, interleaved
    common centroid, an end dummy each side. Ports `ref out s b`."""
    w, l, dev = _mos("current_mirror", w_nm, l_nm, polarity)
    if ref_units < 1 or out_units < 1:
        raise OutOfRange("current_mirror: a mirror needs at least one unit of each device")
    _count("current_mirror", "ref_units + out_units", ref_units + out_units, 2)
    p = dict(w=w_nm / 1000, l=l_nm / 1000, nf=1)
    return _finish("current_mirror", cell, CurrentMirror(w, l, ref_units, out_units, polarity), pins, [
        (dev, ("ref", "ref", "s", "b"), p, ref_units), (dev, ("out", "ref", "s", "b"), p, out_units),
        (dev, ("s", "s", "s", "b"), p, 2)])


def mos_cap(*, w_nm: int, l_nm: int, units: int, polarity: str = "n", pins: dict | None = None,
            cell: str = "mos_cap") -> Generated:
    """`units` fingers in parallel, gates on `top`, source and drain on `bot`. Ports `top bot b`."""
    w, l, dev = _mos("mos_cap", w_nm, l_nm, polarity)
    _count("mos_cap", "units", units, 1, UNITS_MAX)
    return _finish("mos_cap", cell, MosCap(w, l, units, polarity), pins, [
        (dev, ("bot", "top", "bot", "b"), dict(w=w_nm / 1000, l=l_nm / 1000, nf=1), units)])


def res_array(*, w_nm: int, l_nm: int, units: int, pins: dict | None = None, cell: str = "res_array") -> Generated:
    """`units` xhigh_po strips in series from `p` to `n`, an end dummy each side. `w_nm` is one of
    `rla.sky130.RES_WIDTHS`. Ports `p n b`."""
    g = SKY130.grid
    if w_nm not in RES_WIDTHS:
        raise OutOfRange(f"res_array: w {w_nm} nm: one of {', '.join(map(str, sorted(RES_WIDTHS)))} nm")
    if l_nm % (2 * g) or l_nm < w_nm:
        raise OutOfRange(f"res_array: l {l_nm} nm: a multiple of {2 * g} nm, at least w ({w_nm} nm)")
    _count("res_array", "units", units)
    l_min = next(x for x in range(l_nm, 1_000_000, 2 * g) if _head_gap(w_nm, x) >= rule("li.3"))
    if l_nm < l_min:
        raise OutOfRange(f"res_array: l {l_nm} nm: at least {l_min} nm (the two heads' li1 are closer than li.3 below that)")
    p = dict(w=w_nm / 1000, l=l_nm / 1000)
    chain = ["p"] + [f"x{i}" for i in range(1, units)] + ["n"]
    return _finish("res_array", cell, ResArray(w_nm * nm, l_nm * nm, units), pins, [
        (RES, (chain[i], chain[i + 1], "b"), p, 1) for i in range(units)
    ] + [(RES, ("p", "p", "b"), p, 1), (RES, ("n", "n", "b"), p, 1)])


GENERATORS = {"diff_pair": diff_pair, "current_mirror": current_mirror, "mos_cap": mos_cap, "res_array": res_array}


def generate(kind: str, **params) -> Generated:
    """`GENERATORS[kind](**params)`; a `KeyError` names the kinds."""
    if kind not in GENERATORS:
        raise KeyError(f"no generator {kind!r}; generators: {', '.join(GENERATORS)}")
    return GENERATORS[kind](**params)

