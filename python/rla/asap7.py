"""ASAP7 for rla: the layer map, the grid, the design rules the tiles need, and FinFET
device tiles, taps and via stacks.

    from rla import Library
    from rla.asap7 import ASAP7, NmosFin, PmosFin, PtapFin, NtapFin, ViaStack

    lib = Library(ASAP7)
    n = lib.layout(NmosFin(nfin=2, nf=2))      # n.bundle.sd[0..2], n.bundle.g: shapes on m1

Unlike `rla.sky130`, the numbers here are literals and need no PDK checkout: ASAP7's rules
are mostly exact values (a 7 nm fin on a 27 nm pitch, a 20 nm gate on a 54 nm pitch). Each
carries its rule id from the ASAP7 design rule manual (asap7_drm_201207a.pdf) as the KLayout
deck of OpenROAD-flow-scripts checks it (`flow/platforms/asap7/drc/asap7.lydrc`); the via
shapes are the tech LEF's VIA12/VIA23 (`asap7_tech_1x_201209.lef`). Layer numbers are the
PDK layer map (ORFS `KLayout/asap7.lyp`). Coordinates are DBU = 1 nm, the LEF's
manufacturing grid, so a GDS written by rla is true size ("1x").

A MOS tile (`NmosFin`, `PmosFin`), x from the tile's left edge, y from the active's bottom:

    gates      nf + 2 gates on the CPP pitch, the outer two dummies (diffusion break)
    fins       nfin fins under the active, across the whole tile
    sd[j]      LISD + SDT between gates j and j+1, a V0, and an m1 line up from y = 0
    g          one LIG strip over every real gate below the active, a V0, an m1 pad
    selects    nselect (NmosFin) or pselect + nwell (PmosFin) over the tile boundary,
               which runs from the LIG's centre line to SEL_V above the active

So an `NmosFin` reflected about y (gate contact up) and a `PmosFin` 2 * BOUND_B above it share
their LIG, V0 and gate pad, and their gates join: an inverter's input (`examples/asap7/cells.py`).
A tap tile (`PtapFin`, `NtapFin`) of n columns is as wide as a MOS tile of nf = n, with its
contacts over that tile's gates, so the tile's sd lines can run down onto the tap's m1 rail
between the tap's V0s.
"""
from __future__ import annotations

from . import Bundle, In, InOut, Io, Rect, Shape, Tech, block, layout

# rla layer name -> (GDS layer, datatype), from the PDK layer map. "boundary" is the cell
# outline (100/0, ORFS's BOUNDARY); the tiles draw it so abutment reads off the layout.
_LAYERS = {
    "nwell": (1, 0), "fin": (2, 0), "gate": (7, 0), "dummy": (8, 0), "gcut": (10, 0), "active": (11, 0),
    "nselect": (12, 0), "pselect": (13, 0), "lig": (16, 0), "lisd": (17, 0), "v0": (18, 0),
    "m1": (19, 0), "m2": (20, 0), "v1": (21, 0), "v2": (25, 0), "m3": (30, 0), "v3": (35, 0),
    "m4": (40, 0), "v4": (45, 0), "m5": (50, 0), "v5": (55, 0), "m6": (60, 0), "v6": (65, 0),
    "m7": (70, 0), "v7": (75, 0), "m8": (80, 0), "v8": (85, 0), "m9": (90, 0), "v9": (95, 0),
    "sdt": (88, 0), "slvt": (97, 0), "lvt": (98, 0), "boundary": (100, 0),
}
# layer -> (pin, label): the lyt's `M1.PIN : 19/251`, `M1.LABEL : 19/2`, ...
_PINS = {f"m{i}": ((10 * i, 251), (10 * i, 2)) for i in range(2, 10)} | {"m1": ((19, 251), (19, 2))}

ASAP7 = Tech(
    name="asap7",
    grid=1,                                         # LEF MANUFACTURINGGRID 0.001
    layers={**_LAYERS, **{f"{k}.pin": p for k, (p, _) in _PINS.items()}},
    colors={"nwell": "#91a3cb", "fin": "#9aa6b8", "gate": "#b54c5c", "active": "#38824f", "lig": "#c67c22",
            "lisd": "#8a6bbf", "m1": "#147d92", "m2": "#8055aa", "m3": "#c67c22",
            **{k: "#586479" for k in ("v0", "v1", "v2", "v3")}},
    order={name: i for i, name in enumerate(_LAYERS)},
    pins=_PINS,
    view={**{k: "hide" for k in ("nselect", "pselect", "sdt", "slvt", "lvt", "boundary", "fin")},
          **{f"{k}.pin": "hide" for k in _PINS},
          "nwell": "outline", **{k: "cut" for k in ("v0", "v1", "v2", "v3")}},
)

# ------------------------------------------------------------------ rules (nm)

FIN_W = 7            # FIN.W.1: exact fin width
FIN_P = 27           # FIN.S.1: exact fin pitch
FIN_L = 108          # FIN.W.2: min fin length
GATE_L = 20          # GATE.W.1: exact gate length (the only L)
CPP = 54             # GATE.S.1: exact gate pitch
GATE_ACT = 4         # GATE.ACTIVE.EX.1: gate past active (and here past the LIG)
ACT_GATE = 25        # GATE.ACTIVE.EX.2: active past gate (the deck checks 25; its message says 20)
DUMMY_ACT = 9        # GATE.ACTIVE.S.4: a gate off the active to the active
ACT_FIN = 10         # ACTIVE.FIN.EX.1: active past fin
ACT_V = 27           # ACTIVE.S.1: active to active, vertically
TAP_W = 16           # ACTIVE.W.3: min active width (a tap's)
ACT_AREA = 864       # ACTIVE.A.1A: min active area
SEL_H = 46           # NSELECT.ACTIVE.EN.1, PSELECT.ACTIVE.EN.1: select past active, horizontally
SEL_V = 27           # NSELECT.ACTIVE.EN.2, PSELECT.ACTIVE.EN.2: ... vertically
WELL_ACT = 27        # ACTIVE.WELL.EN.1, ACTIVE.WELL.S.4: well past / to active
LISD_W = 24          # LISD.W.1, SDT.W.1: s/d contact width
SDT_GATE = 5         # SDT.GATE.S.2: SDT to gate
LISD_V0 = 3          # V0.LISD.EN.2: LISD past V0 on two opposite sides
LIG_LISD = 14        # LIG.LISD.S.6: LIG to LISD
LIG_GATE = 17        # LIG.LISD.S.9B: LIG to a gate it does not touch, horizontally
LIG_H = 22           # ORFS INVx1's gate contact; LIG.W.1 is 16
CUT = 18             # V0.W.1, V1.W.1, V2.W.1 = M1.W.1, M2.W.1, M3.W.1: a cut is as wide as its metal (V0.M1.AUX.3)
M_GAP = 27           # M1.S.3 (27; M1.S.2 is 25): m1 gate pad to the sd lines
M_LEN = 38           # metal pad length: 18 * 38 >= 666, the LEF M1 AREA (deck M1.A.1: 504)
V_END = 10           # VIA12/VIA23 metal past the cut along the metal: >= 5 (V1.M2.EN.2, V2.M3.EN.2)

assert CPP - GATE_L - 2 * SDT_GATE == LISD_W, "SDT/LISD fills the gap between gates less SDT.GATE.S.2"
assert LISD_W - CUT == 2 * LISD_V0, "V0 centred in LISD"
assert CPP - GATE_L - DUMMY_ACT == ACT_GATE, "an active between dummy gates is exactly ACT_GATE past its gates"
assert FIN_P == FIN_W + 2 * ACT_FIN, "an active of nfin fins is nfin * FIN_P tall (ACTIVE.W.2)"
assert CUT * M_LEN >= 666

# Gate contact, below the active (y < 0): the m1 pad M_GAP under the sd lines, which start at y = 0.
PAD_T = -M_GAP                                    # -27
PAD_B = PAD_T - CUT                               # -45: the gate V0 and m1 pad
LIG_T, LIG_B = PAD_T + (LIG_H - CUT) // 2, PAD_B - (LIG_H - CUT) // 2   # -25, -47
GATE_B = LIG_B - GATE_ACT                         # -51
BOUND_B = (LIG_T + LIG_B) // 2                    # -36: the tile boundary, the LIG's centre line
assert -LIG_T >= LIG_LISD

VTS = {"rvt": None, "lvt": "lvt", "slvt": "slvt"}   # SpiceRack's nmos_rvt, nmos_lvt, nmos_slvt


def _draw(cell, layer: str, l: int, b: int, r: int, t: int) -> Shape:
    return cell.draw(Shape(layer, Rect(l, b, r, t)))


def _fins(cell, nfin: int, width: int):
    for k in range(nfin):
        _draw(cell, "fin", 0, k * FIN_P + ACT_FIN, width, k * FIN_P + ACT_FIN + FIN_W)


def _check(name, nfin: int, n: int, vt: str = "rvt"):
    if nfin < 1 or n < 1 or vt not in VTS:
        raise ValueError(f"{name}: needs nfin >= 1, nf (or n) >= 1, vt in {', '.join(VTS)}")


# --------------------------------------------------------------------- MOS

def _mos(cell, nfin: int, nf: int, vt: str):
    """The tile's shapes common to N and P; returns (sd, g, boundary)."""
    _check(cell.name, nfin, nf, vt)
    w, a = CPP * (nf + 2), FIN_P * nfin            # tile width, active height
    _fins(cell, nfin, w)
    for i in range(nf + 2):                         # gates on the CPP pitch, 0 and nf + 1 dummies
        x = CPP * i + (CPP - GATE_L) // 2
        _draw(cell, "gate", x, GATE_B, x + GATE_L, a + GATE_ACT)
    _draw(cell, "active", CPP // 2 + GATE_L // 2 + DUMMY_ACT, 0,
          CPP * (nf + 1) + CPP // 2 - GATE_L // 2 - DUMMY_ACT, a)
    v0_b = (a - CUT) // 2
    sd = []
    for j in range(nf + 1):                         # s/d between gates j and j + 1
        c = CPP * (j + 1)
        _draw(cell, "lisd", c - LISD_W // 2, 0, c + LISD_W // 2, a)
        _draw(cell, "sdt", c - LISD_W // 2, 0, c + LISD_W // 2, a)
        _draw(cell, "v0", c - CUT // 2, v0_b, c + CUT // 2, v0_b + CUT)
        sd.append(_draw(cell, "m1", c - CUT // 2, 0, c + CUT // 2, max(a, M_LEN)))
    # One LIG over every real gate, LIG_GATE clear of the dummies; V0 at its left end, as ORFS INVx1.
    _draw(cell, "lig", CPP, LIG_B, CPP * (nf + 1), LIG_T)
    _draw(cell, "v0", CPP + 1, PAD_B, CPP + 1 + CUT, PAD_T)
    g = _draw(cell, "m1", CPP + 1 + CUT - M_LEN, PAD_B, CPP + 1 + CUT, PAD_T)   # runs left: clear of sd[1]
    bound = Rect(0, BOUND_B, w, a + SEL_V)
    _draw(cell, "boundary", *_sides(bound))
    if VTS[vt]:
        _draw(cell, VTS[vt], *_sides(bound))
    return sd, g, bound


def _sides(r: Rect):
    return r.l, r.b, r.r, r.t


@block(io=Io(sd=[InOut], g=In))
class NmosFin:
    """An NMOS of `nf` fingers of `nfin` fins each, L = 20 nm, in nselect. `sd[j]` (m1) is the
    s/d between gates j and j + 1 (sources even, drains odd); `g` (m1) is every gate."""
    nfin: int = 2
    nf: int = 1
    vt: str = "rvt"                # rvt | lvt | slvt: the VT marker over the tile


@layout(NmosFin, ASAP7)
def _nmos(t: NmosFin, cell):
    sd, g, bound = _mos(cell, t.nfin, t.nf, t.vt)
    _draw(cell, "nselect", *_sides(bound))
    return Bundle(sd=sd, g=g)


@block(io=Io(sd=[InOut], g=In))
class PmosFin:
    """`NmosFin` in pselect, in an n-well over the tile boundary (WELL_ACT past the active)."""
    nfin: int = 2
    nf: int = 1
    vt: str = "rvt"


@layout(PmosFin, ASAP7)
def _pmos(t: PmosFin, cell):
    sd, g, bound = _mos(cell, t.nfin, t.nf, t.vt)
    assert -bound.b >= WELL_ACT and SEL_V >= WELL_ACT
    _draw(cell, "pselect", *_sides(bound))
    _draw(cell, "nwell", *_sides(bound))
    return Bundle(sd=sd, g=g)


# -------------------------------------------------------------------- taps

def _tap(cell, nfin: int, n: int):
    """A tap tile's shapes; returns (m1 rail, boundary). Columns sit over the gates of a MOS
    tile of nf = n (x = CPP * (j + 1) + CPP / 2), one active across them."""
    _check(cell.name, nfin, n)
    w, a = CPP * (n + 2), FIN_P * nfin
    assert w >= FIN_L
    _fins(cell, nfin, w)
    cols = [CPP * (j + 1) + CPP // 2 for j in range(n)]
    span = cols[-1] - cols[0]
    half = -(-(max(span + TAP_W, -(-ACT_AREA // a)) - span) // 2)    # ACTIVE.W.3, and ACTIVE.A.1A for few fins
    _draw(cell, "active", cols[0] - half, 0, cols[-1] + half, a)
    assert cols[0] - half >= SEL_H
    v0_b = (a - CUT) // 2
    for c in cols:
        _draw(cell, "lisd", c - LISD_W // 2, 0, c + LISD_W // 2, a)
        _draw(cell, "sdt", c - LISD_W // 2, 0, c + LISD_W // 2, a)
        _draw(cell, "v0", c - CUT // 2, v0_b, c + CUT // 2, v0_b + CUT)
    rail = _draw(cell, "m1", 0, v0_b, w, v0_b + CUT)     # as tall as the V0s (V0.M1.AUX.3)
    bound = Rect(0, -SEL_V, w, a + SEL_V)
    _draw(cell, "boundary", *_sides(bound))
    return rail, bound


@block(io=Io(vnb=InOut))
class PtapFin:
    """A substrate tap: p+ active in pselect, `n` contacts of `nfin` fins; `vnb` is its m1 rail."""
    nfin: int = 1
    n: int = 1


@layout(PtapFin, ASAP7)
def _ptap(t: PtapFin, cell):
    rail, bound = _tap(cell, t.nfin, t.n)
    _draw(cell, "pselect", *_sides(bound))
    return Bundle(vnb=rail)


@block(io=Io(vpb=InOut))
class NtapFin:
    """An n-well tap: n+ active in nselect and nwell; `vpb` is its m1 rail."""
    nfin: int = 1
    n: int = 1


@layout(NtapFin, ASAP7)
def _ntap(t: NtapFin, cell):
    rail, bound = _tap(cell, t.nfin, t.n)
    _draw(cell, "nselect", *_sides(bound))
    _draw(cell, "nwell", *_sides(bound))
    return Bundle(vpb=rail)


# -------------------------------------------------------------- via stacks

_METALS = ["m1", "m2", "m3"]
_VERTICAL = {"m1": True, "m2": False, "m3": True}    # LEF DIRECTION
_CUTS = {"m1": "v1", "m2": "v2"}                       # the cut above each metal


@block(io=Io(bot=InOut, top=InOut))
class ViaStack:
    """One cut per level from `bot` up to `top` (m1, m2, m3), centred on the origin: the LEF's
    VIA12/VIA23 with each metal a CUT-wide pad M_LEN long in its routing direction (m1, m3
    vertical, m2 horizontal), so a cut is exactly as wide as the metal across it."""
    bot: str = "m1"
    top: str = "m2"


@layout(ViaStack, ASAP7)
def _via_stack(v: ViaStack, cell):
    lo, hi = _METALS.index(v.bot), _METALS.index(v.top)
    if hi <= lo:
        raise ValueError(f"{v}: bot below top in {_METALS}")
    h, e = CUT // 2, M_LEN // 2
    assert e - h >= V_END
    ports = {}
    for m in _METALS[lo:hi + 1]:
        ports[m] = _draw(cell, m, -h, -e, h, e) if _VERTICAL[m] else _draw(cell, m, -e, -h, e, h)
        if m != v.top:
            _draw(cell, _CUTS[m], -h, -h, h, h)
    return Bundle(bot=ports[v.bot], top=ports[v.top])
