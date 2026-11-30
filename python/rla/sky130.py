# The device generators below are ported from Substrate 2 (https://github.com/ucb-substrate/substrate2),
# pdks/sky130/src/{mos.rs, layout.rs, res.rs}, under this licence:
#
# BSD 3-Clause License
#
# Copyright (c) 2023, Substrate Labs
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice, this
#    list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright notice,
#    this list of conditions and the following disclaimer in the documentation
#    and/or other materials provided with the distribution.
#
# 3. Neither the name of the copyright holder nor the names of its
#    contributors may be used to endorse or promote products derived from
#    this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
# DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
# FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
# DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
# SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
# CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
# OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
# OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

"""SKY130 for rla: layers and rules from LayoutRack, and the device generators
ported from upstream `pdks/sky130/src/{mos.rs, layout.rs, res.rs}`.

    from rla import Library
    from rla.sky130 import SKY130, NmosTile, device

    lib = Library(SKY130)
    tile = lib.layout(NmosTile(w=1200*nm, nf=2))         # tile.bundle.sd[0..2], .g[...], .b
    device("sky130_fd_pr__nfet_01v8")                     # -> NmosTile

rla keeps no PDK tables: numbers come from LayoutRack's role queries
(`layoutrack.pdk("sky130A").query()`), each read by the rule id it answers:
`rule("li.5")` is `QUERIES[("li.5", "")]`, `enclose("li", "contact", sides="one")`.
Upstream's own layout choices (track pitches, insets) stay named constants with
the `mos.rs`/`layout.rs`/`res.rs` line they come from. All coordinates are DBU
(1 nm) ints inside a generator; block fields are Lengths.

Layer GDS numbers are LayoutRack's (`Pdk.layer`); `rla.keepout` is an rla
annotation (GDS 255/0). Pin and label layers (`Tech.pins`) are upstream
`layers.rs` (SKY130_TO_GDS_PIN/LABEL_LAYER), numbered by LayoutRack's `<layer>.pin`
and `<layer>.label`. Colours, order and `view` are rla's own presentation.
"""
from __future__ import annotations

import os

from . import (Bundle, Cell, Error, Tech, In, InOut, Io, Length, MissingImplementation, OffGrid, Rect, Shape, Transform, _len, block,
               layout, nm)

try:
    import layoutrack as _lr
    PDK = _lr.pdk("sky130A")    # $PDK_ROOT, else ~/.volare
    PDK.rules()                 # LayoutRack's compiled core reads the Magic deck here
except (ImportError, OSError) as _e:
    raise ImportError(
        "rla.sky130 reads SKY130's layers and rules from LayoutRack (https://github.com/Scouren/LayoutRack, "
        "not on PyPI yet), with the sky130A PDK under $PDK_ROOT or ~/.volare. Put LayoutRack's python/ on "
        "PYTHONPATH (a checkout beside this one: PYTHONPATH=python:../LayoutRack/python) with its extension "
        f"built (`nix develop -c zig build py` there). Cause: {type(_e).__name__}: {_e}") from _e
_Q = PDK.query()


# rla's layer names, in drawing order; GDS pairs from LayoutRack.
_NAMES = [
    "dnwell", "nwell", "diff", "tap", "poly", "licon1", "li1", "mcon", "met1", "via", "met2", "via2",
    "met3", "via3", "met4", "via4", "met5", "capm", "rpm", "nsdm", "psdm", "npc", "prBoundary", "rla.keepout",
    "pwell", "urpm", "polyres", "polycut",                      # upstream layers.rs SKY130_TO_GDS_DRAWING_LAYER
    "pnp", "capacitor", "diode", "lvtn", "hvtp", "hvi",         # marker and id layers of PDK cells and generators
]
_RENAMED = {"polycut": "poly.cut"}   # Magic's `polycut` aliases the virtual polycont; GDS 66/14 is the lyp's poly.cut
_KEEPOUT = (255, 0)                  # rla.keepout: rla's own annotation, no PDK layer
_LAYERS = {n: _KEEPOUT if n == "rla.keepout" else PDK.layer(_RENAMED.get(n, n)).gds for n in _NAMES}

# upstream layers.rs: (SKY130_TO_GDS_PIN_LAYER, SKY130_TO_GDS_LABEL_LAYER)
_PINS = {n: (PDK.layer(f"{n}.pin").gds, PDK.layer(f"{n}.label").gds)
         for n in ("pwell", "nwell", "poly", "li1", "met1", "met2", "met3", "met4", "met5")}

_COLORS = {
    "dnwell": "#6c7fb8", "nwell": "#91a3cb", "diff": "#38824f", "tap": "#5a9e6f", "poly": "#b54c5c",
    "licon1": "#586479", "li1": "#8a6bbf", "mcon": "#586479", "met1": "#147d92", "via": "#586479",
    "met2": "#8055aa", "via2": "#586479", "met3": "#c67c22", "via3": "#586479", "met4": "#38824f",
    "via4": "#586479", "met5": "#b54c5c", "capm": "#147d92", "rpm": "#c67c22", "nsdm": "#9aa6b8",
    "psdm": "#9aa6b8", "npc": "#9aa6b8", "prBoundary": "#b3bac4", "rla.keepout": "#e0a04a",
}

SKY130 = Tech(
    name="sky130",
    grid=PDK.grid_nm,
    layers={**_LAYERS, **{f"{k}.pin": p for k, (p, _) in _PINS.items()}},
    colors=_COLORS,
    order={name: i for i, name in enumerate(_LAYERS)},
    pins=_PINS,
    # Drawings read best with implants and markers hidden, wells as outlines, cuts as dots.
    view={**{k: "hide" for k in ("nsdm", "psdm", "npc", "rpm", "urpm", "polyres", "polycut",
                                     "prBoundary", "pwell", "pnp", "capacitor", "diode", "lvtn", "hvtp", "hvi")},
            **{f"{k}.pin": "hide" for k in _PINS},
            **{k: "outline" for k in ("nwell", "dnwell")},
            **{k: "cut" for k in ("licon1", "mcon", "via", "via2", "via3", "via4")}},
)

# ------------------------------------------------------------------ rules

_RES, _NFET = "sky130_fd_pr__res_xhigh_po", "sky130_fd_pr__nfet_01v8"
# (rule id, `where`) -> the role query that answers it: (query method, roles, keywords);
# "device.min_w" reads that field of `device(...)`. Every `rule(...)` the generators make is here.
QUERIES = {
    ("met3.2", ""): ("space", ("metal3",), {}),
    ("met4.2", ""): ("space", ("metal4",), {}),
    ("licon.1", ""): ("width", ("contact",), {}),
    ("licon.2", ""): ("space", ("contact",), {}),
    ("licon.11", "nfet,nfetlvt"): ("space", ("contact", "gate"), {"device": _NFET}),
    ("licon.8", ""): ("enclose", ("poly", "contact"), {}),
    ("poly.8", "allfetsstd"): ("extend", ("poly", "diff"), {"device": "mos"}),
    ("diff/tap.8", ""): ("enclose", ("nwell", "pdiff"), {}),
    ("diff/tap.2", "allfetsstd"): ("width", ("diff",), {"device": "mos"}),
    ("poly.1a", ""): ("width", ("poly",), {}),
    ("li.1", ""): ("width", ("li",), {}),
    ("met1.2", ""): ("space", ("metal1",), {}),
    ("licon.5b", ""): ("space", ("tap_contact", "ndiff"), {}),
    ("licon.9 + psdm.5a", ""): ("space", ("contact", "pdiff"), {}),
    ("li.5", ""): ("enclose", ("li", "contact"), {"sides": "one"}),
    ("licon.7", ""): ("enclose", ("tap", "contact"), {"sides": "one"}),
    ("diff/tap.4", ""): ("extend", ("ptap", "ndiff"), {}),
    ("poly.6", ""): ("space", ("ptap", "gate"), {}),
    ("diff/tap.10", ""): ("enclose", ("nwell", "ntap"), {}),
    ("nwell.1", ""): ("width", ("nwell",), {}),
    ("licon.1b + 2 * li.5", ""): ("width", ("rpm",), {"device": _RES}),
    ("licon.1c + li.5", ""): ("extend", ("rpm", "poly_res"), {"device": _RES}),
    ("licon.8a", ""): ("enclose", ("poly", "contact"), {"sides": "one"}),
    ("poly.2", ""): ("space", ("poly",), {}),
    ("capm.3", ""): ("enclose", ("mim_bottom", "mim_top"), {}),
    ("capm.4 - via3.4", ""): ("enclose", ("mim_top", "mim_cut"), {}),
    ("capm.1", ""): ("width", ("mim_top",), {}),
    ("licon.5a", "ndic"): ("enclose", ("ndiff", "contact"), {"device": "diode"}),
    ("licon.5c", "ndic"): ("enclose", ("ndiff", "contact"), {"sides": "one", "device": "diode"}),
    ("li.6", "allli,*obsli,coreli"): ("area", ("li",), {}),
    ("licon.10", "nsc"): ("space", ("tap_contact", "gate"), {"device": "varactor"}),
    ("licon.14", ""): ("space", ("contact", "diff"), {}),
    ("diff/tap.9", "*ndiff"): ("space", ("ndiff", "nwell"), {}),
    ("dnwell.2", ""): ("width", ("dnwell",), {}),
    ("diff/tap.3", ""): ("space", ("diff",), {}),
    ("var.1", ""): ("device.min_l", ("varactor",), {}),
    ("var.2", ""): ("device.min_w", ("varactor",), {}),
    # No Magic statement: LayoutRack answers from the KLayout deck or SkyWater's published table.
    ("urpm.1a", ""): ("width", ("urpm",), {}),
    ("varac.5", ""): ("enclose", ("nwell", "varactor"), {"device": "varactor"}),
    ("nwell.5", ""): ("enclose", ("nwell", "dnwell"), {}),
    ("nwell.6", ""): ("extend", ("nwell", "dnwell"), {}),
    ("licon.15", ""): ("enclose", ("npc", "poly_contact"), {}),
    # ViaStack's _LEVELS and _METAL
    ("met1.4", ""): ("enclose", ("metal1", "via0"), {}),
    ("met1.5", ""): ("enclose", ("metal1", "via0"), {"sides": "one"}),
    ("via.5a - via.4a", ""): ("enclose", ("metal1", "via1"), {"sides": "one"}),
    ("met2.5 - met2.4", ""): ("enclose", ("metal2", "via1"), {"sides": "one"}),
    ("via2.4a - via2.4", ""): ("enclose", ("metal2", "via2"), {"sides": "one"}),
    ("met3.4", ""): ("enclose", ("metal3", "via2"), {}),
    ("li.6", ""): ("area", ("li",), {}),
    ("met1.1", ""): ("width", ("metal1",), {}),
    ("met1.6", ""): ("area", ("metal1",), {}),
    ("met2.1", ""): ("width", ("metal2",), {}),
    ("met2.6", ""): ("area", ("metal2",), {}),
    ("met3.1", ""): ("width", ("metal3",), {}),
    ("met3.6", ""): ("area", ("metal3",), {}),
}
# Magic cif layer -> LayoutRack cut role (`cut`).
CUT_ROLES = {"CONT": "contact", "MCON": "via0", "VIA1": "via1", "VIA2": "via2", "VIA3": "via3", "VIA4": "via4"}


def answer(rid: str, where: str = ""):
    """LayoutRack's `Answer` for rule `rid` (`QUERIES`): `.nm`, `.rule_id`, `.file`, `.line`."""
    method, roles, kw = QUERIES[(rid, where)]
    name, _, part = method.partition(".")
    a = getattr(_Q, name)(*roles, **kw)
    a = getattr(a, part) if part and a is not None else a
    if a is None:
        raise KeyError(f"LayoutRack sky130A answers nothing for {rid} ({name}{roles} {kw})")
    return a


def rule(rid: str, where: str = "") -> int:
    """The value (nm, nm² for an area) of rule `rid`. A generator's rule is its role query
    (`QUERIES`); any other id is the deck's own statements of it (`PDK.rules()`), `where`
    picking among them by an operand-layer substring. `KeyError` names the candidates."""
    if (rid, where) in QUERIES:
        return answer(rid, where).nm
    st = [c for c in PDK.rules().checks if c.id == rid and where in ",".join(c.layers)]
    values = {c.value for c in st}
    if len(values) != 1:
        raise KeyError(f"rule {rid!r}{' where ' + where if where else ''}: "
                       + ("; ".join(f"line {c.source[1]}: {c.layers} {c.value}" for c in st) or "no statement")
                       + f" in {PDK.rules_source[1]}")
    return values.pop()


class Missing:
    """A rule this kit's LayoutRack does not answer, held by a module constant until a generator
    uses it: any arithmetic or comparison on it raises the lookup's `KeyError`. So `import
    rla.sky130` works on a kit missing, say, urpm.1a, and only the poly resistor fails."""

    def __init__(self, err: KeyError):
        self.err = err

    def _raise(self, *_):
        raise KeyError(f"{self.err.args[0]}; a generator needs it") from self.err

    def __repr__(self):
        return f"Missing({self.err.args[0]!r})"


for _op in ("add", "sub", "mul", "floordiv", "truediv", "mod", "lt", "le", "gt", "ge", "neg", "int", "index"):
    setattr(Missing, f"__{_op}__", Missing._raise)
    setattr(Missing, f"__r{_op}__", Missing._raise)


def _const(rid: str, where: str = ""):
    """`rule(rid, where)` for a module constant: a `Missing` when the kit has no answer."""
    try:
        return rule(rid, where)
    except KeyError as e:
        return Missing(e)


def cut(cif_layer: str) -> tuple[int, int, int]:
    """(border, size, separation) of the cut array Magic writes for `cif_layer`: LayoutRack's
    `cut_array` of its role (`CUT_ROLES`)."""
    a = _Q.cut_array(CUT_ROLES[cif_layer])
    return a.border.nm, a.size.nm, a.space.nm


# ------------------------------------------------------- upstream geometry

def _track(line: int, space: int, i: int) -> tuple[int, int]:
    """`UniformTracks::new(line, space).track(i)` (tracks.rs `get`)."""
    start = i * (line + space) - line // 2
    return start, start + line


def _track_idx(line: int, space: int, coord: int, up: bool) -> int:
    """`UniformTracks::to_track_idx` with RoundingMode::Up / ::Down."""
    p = line + space
    return -((-(coord - line // 2)) // p) if up else (coord + line // 2) // p


def _union(a, b):
    return min(a[0], b[0]), max(a[1], b[1])


def _grow(s, d):
    """`Span::expand_all(d)`; a negative `d` is `shrink_all`."""
    return s[0] - d, s[1] + d


def _rect(h, v) -> Rect:
    return Rect(min(h), min(v), max(h), max(v))  # Span::new orders its ends


def _hs(r: Rect):
    return r.l, r.r


def _vs(r: Rect):
    return r.b, r.t


def _draw(cell, layer: str, r: Rect) -> Shape:
    return cell.draw(Shape(layer, r))


def _dbu(x) -> int:
    return _len(x).int()


# --------------------------------------------------------------------- MOS

LI_LINE, LI_SPACE = 170, 260      # mos.rs:380 UniformTracks::new(170, 260): li1 tracks
M1_LINE, M1_SPACE = 400, 140      # mos.rs:381 UniformTracks::new(400, 140): met1 tracks
SD_EXT = 10                       # mos.rs:383,384,394: s/d tracks run 10 past the diff
LI_END = 45                       # mos.rs:389,412: li1 ends 45 inside the met1 tracks
CUT_INSET = 80                    # mos.rs:416,418: first s/d licon 80 above the track end
DIFF_EXT = 130                    # mos.rs:425,427: diff 130 past the outer s/d tracks
PC_INSET = 90                     # mos.rs:450: poly licon 90 below the gate li1 top
POLY_PAD = 350                    # mos.rs:456,466,475: poly contact pad height
NPC_EXT = (10, 100)               # mos.rs:458-459: npc past the pad (vert, horiz)
SDM_EXT = 130                     # mos.rs:560,631, layout.rs:182,248: n/psdm past diff or tap

LICON = _const("licon.1")                       # 170: s/d and poly cut
LICON_SPACE = _const("licon.2")                 # 170: mos.rs:416,418 (340 = licon.1 + licon.2)
GATE_LICON = _const("licon.11", "nfet,nfetlvt")  # 55: mos.rs:402 shrink_all(55)
POLY_LICON = _const("licon.8")                  # 50: mos.rs:465 expand_all(50)
POLY_ENDCAP = _const("poly.8", "allfetsstd")    # 130: mos.rs:475 self.w + 130
NWELL_DIFF = _const("diff/tap.8")               # 180: mos.rs:636 expand_all(180)
W_MIN = _const("diff/tap.2", "allfetsstd")      # 420: transistor width
L_MIN = _const("poly.1a")                       # 150: MosLength::L150, the shortest gate
L_MAX = 100_000                               # SpiceRack sky130A nfet/pfet_01v8 model bin: l max 1e-4 m
assert LI_LINE == LICON == rule("li.1") and M1_SPACE == rule("met1.2")
assert LI_SPACE - 2 * GATE_LICON == L_MIN, "mos.rs: at L150 the gate is the li1 gap less licon.11 each side"


class OutOfRange(Error, ValueError):
    """A generator parameter outside its legal range; the message names the limit."""
    code = "OutOfRange"


def sd_space(l: int) -> int:
    """The gap between neighbouring s/d li1 tracks of a MOS with gate length `l` (nm): the gate
    plus licon.11 to the s/d contacts each side (mos.rs:398-404 read for any l; 260 at L150)."""
    return l + 2 * GATE_LICON

RIGHT, LEFT = "right", "left"     # mos.rs:279 GateDir


@block(io=Io(sd=[InOut], g=[In]))
class MosTile:
    """mos.rs:329 `MosTile`: `nf` fingers of width `w`, li1 s/d tracks, gate contacts below.
    `l` is any gate length on the 5 nm grid in [L_MIN, L_MAX] (upstream fixes L150): the s/d
    track gap is `sd_space(l)`, everything else as at L150. `OffGrid` / `OutOfRange` otherwise.
    Options (not upstream; defaults draw exactly the upstream tile): `butt` abuts a contacted tap
    on the diffusion ends whose outer track is a source ("source") or a drain ("drain", the wrong
    way); `half_dummy` puts a dummy gate past both outer tracks with diffusion on its inner side
    only, tied in li1 to that track; `ballast` widens every gap on its drain side, so the gate
    sits licon.11 from its source contact and licon.11 + `ballast` from its drain contact."""
    w: Length
    nf: int = 1
    gate_dir: str = RIGHT
    l: Length = 150 * nm
    butt: str = ""                 # "source" | "drain": a butted tap at those ends (see _butt)
    half_dummy: bool = False       # an end dummy gate past each outer track (see _half_dummy)
    ballast: Length = 0 * nm       # extra gate-to-drain-contact spacing (drain ballast)

    def n_gates(self) -> int:
        """mos.rs:358-362: gate contacts are shared pairwise, starting from `gate_dir`."""
        return self.nf // 2 + 1 if self.gate_dir == LEFT else (self.nf - 1) // 2 + 1


BUTT_LICON = _const("licon.5b")          # 60: a butted tap's contact to the diffusion it abuts
PC_PDIFF = _const("licon.9 + psdm.5a")    # 235: a poly contact to (p-)diffusion; also > licon.14 (190)
HALF_DUMMY_L = W_MIN                    # 420: diff/tap.2 read across a half dummy's channel (_half_dummy)


def _mos_core(t: MosTile, cell):
    """mos.rs:376 `MosTile::layout_inner` plus the options: returns (sd, g, diff, bbox, butts),
    `butts` as [(tap, li1 Shape, side)] with side -1 (left end) or +1 (right end)."""
    w, nf, left = _dbu(t.w), t.nf, t.gate_dir == LEFT
    if t.gate_dir not in (LEFT, RIGHT) or nf < 1 or w < W_MIN:
        raise ValueError(f"{t}: needs nf >= 1, w >= {W_MIN} nm, gate_dir left|right")
    l, bal = _dbu(t.l), _dbu(t.ballast)
    if l % SKY130.grid or bal % SKY130.grid:
        raise OffGrid(f"{t}: l = {l} nm, ballast = {bal} nm: off the {SKY130.grid} nm grid")
    if not L_MIN <= l <= L_MAX:
        raise OutOfRange(f"{t}: l = {l} nm outside [{L_MIN} (poly.1a), {L_MAX} (model bin l max)] nm")
    if t.butt not in ("", "source", "drain") or bal < 0 or (t.butt and t.half_dummy):
        raise ValueError(f"{t}: butt '' | source | drain, ballast >= 0, not both butt and half_dummy")
    space = sd_space(l) + bal
    top_m1 = _track_idx(M1_LINE, M1_SPACE, w + SD_EXT, True)                       # mos.rs:383
    bot_m1 = _track_idx(M1_LINE, M1_SPACE, -SD_EXT, False)                         # mos.rs:384
    gate_top_m1 = bot_m1 - 1                                                        # mos.rs:385
    gate_vspan = _grow(_union(_track(M1_LINE, M1_SPACE, gate_top_m1),
                              _track(M1_LINE, M1_SPACE, gate_top_m1 - 1)), -LI_END)  # mos.rs:386-389
    tracks = [_rect(_track(LI_LINE, space, i), (-SD_EXT, w + SD_EXT)) for i in range(1, nf + 2)]  # mos.rs:391-396
    # mos.rs:398-404: licon.11 from both contacts; with a ballast, licon.11 from the source (even) side.
    gate_spans = [(a.r + GATE_LICON, a.r + GATE_LICON + l) if i % 2 == 0 else (b.l - GATE_LICON - l, b.l - GATE_LICON)
                  for i, (a, b) in enumerate(zip(tracks, tracks[1:]))]

    sd = []
    sd_vspan = _grow(_union(_track(M1_LINE, M1_SPACE, bot_m1), _track(M1_LINE, M1_SPACE, top_m1)), -LI_END)
    for rect in tracks:                                                             # mos.rs:407-422
        sd.append(_draw(cell, "li1", _rect(_hs(rect), sd_vspan)))
        num_cuts = (w + 2 * SD_EXT - 2 * CUT_INSET + LICON_SPACE) // (LICON + LICON_SPACE)
        for j in range(num_cuts):
            base = rect.b + SD_EXT + CUT_INSET + (LICON + LICON_SPACE) * j
            _draw(cell, "licon1", _rect(_hs(rect), (base, base + LICON)))

    ext = GATE_LICON + max(l, HALF_DUMMY_L) if t.half_dummy else DIFF_EXT  # a half dummy's channel ends the diffusion
    diff = _draw(cell, "diff", Rect(tracks[0].l - ext, 0, tracks[-1].r + ext, w)).geom  # mos.rs:424-430

    def gate_idx(i: int) -> int:                                                    # mos.rs:439-442
        return (i + 1) // 2 if left else i // 2

    g = [None] * t.n_gates()
    for i in range(nf):                                                             # mos.rs:433-469
        li_track = tracks[i if (i % 2 == 0) == left else i + 1]
        poly_li = _rect(_hs(li_track), gate_vspan)
        if i == 0 or gate_idx(i) != gate_idx(i - 1):
            g[gate_idx(i)] = _draw(cell, "li1", poly_li)
            _draw(cell, "licon1", _rect(_hs(li_track), (poly_li.t - PC_INSET, poly_li.t - PC_INSET - LICON)))
            npc = _rect(_grow(_hs(poly_li), NPC_EXT[1]), _grow((poly_li.t, poly_li.t - POLY_PAD), NPC_EXT[0]))
            _draw(cell, "npc", npc)
        poly_h = _union(_union(gate_spans[i], _hs(li_track)), _grow(_hs(poly_li), POLY_LICON))
        _draw(cell, "poly", _rect(poly_h, (poly_li.t - POLY_PAD, poly_li.t)))

    for span in gate_spans:                                                         # mos.rs:472-477
        _draw(cell, "poly", _rect(span, (gate_vspan[1] - POLY_PAD, w + POLY_ENDCAP)))

    if t.half_dummy:
        for track, side in ((tracks[0], -1), (tracks[-1], 1)):
            _half_dummy(cell, track, side, w, max(l, HALF_DUMMY_L))
    butts = []
    if t.butt:
        ends = [-1, 1] if nf % 2 == 0 else [-1] if t.butt == "source" else [1]
        if t.butt == "drain" and nf % 2 == 0:
            raise ValueError(f"{t}: an even nf has sources at both ends: no drain to butt")
        for side in ends:
            butts.append(_butt(cell, diff, tracks[0] if side < 0 else tracks[-1], side, w, sd_vspan))

    return sd, g, diff, cell.bbox, butts                                            # mos.rs:479-481


def _half_dummy(cell, track: Rect, side: int, w: int, l: int):
    """Hastings 3e §13.2.2 Fig 13.45C: a dummy gate licon.11 past the outer track, its channel `l`
    long ending the diffusion and its poly poly.8 (130) on past it over field: "the minimum
    overlap of moat over poly plus the minimum overhang of poly over moat". Magic reads the
    channel's outer edge (poly to fet) as a gate end, so the channel is at least diff/tap.2
    (HALF_DUMMY_L) long. The poly runs up to a contact PC_PDIFF above the diffusion, tied in li1
    to the outer track."""
    inner = track.l - GATE_LICON if side < 0 else track.r + GATE_LICON
    span = (inner - l - POLY_ENDCAP, inner) if side < 0 else (inner, inner + l + POLY_ENDCAP)
    cx = (span[0] + span[1]) // 2 // SKY130.grid * SKY130.grid
    pc = Rect(cx - LICON // 2, w + PC_PDIFF, cx + LICON // 2, w + PC_PDIFF + LICON)
    pad = _rect(_union(span, (pc.l - POLY_LICON, pc.r + POLY_LICON)), (pc.b - POLY_PC_ONE, pc.t + POLY_PC_ONE))
    _draw(cell, "poly", _rect(span, (-POLY_ENDCAP, pad.t)))
    _draw(cell, "poly", pad)
    _draw(cell, "licon1", pc)
    _draw(cell, "npc", _rect(_grow(_hs(pad), NPC_EXT[1]), _grow(_vs(pad), NPC_EXT[0])))
    _draw(cell, "li1", _rect(_union(_hs(pc), _hs(track)), (pc.b - LI_LICON, pc.t + LI_LICON)))
    _draw(cell, "li1", _rect(_hs(track), (0, pc.t + LI_LICON)))


def _butt(cell, diff: Rect, track: Rect, side: int, w: int, sd_vspan):
    """Hastings 3e Fig 12.25: a tap abutting the diffusion end at `side`, BUTT_W long (one licon
    column licon.5b from the butting edge, licon.7 to the tap's far edge; >= diff/tap.4), as tall
    as the diffusion; its li1 runs over the outer s/d track, so the tap and that track share one
    li1 contact strip. Returns (tap, li1 Shape, side)."""
    edge = diff.l if side < 0 else diff.r
    tap = _rect((edge, edge + side * BUTT_W), (0, w))
    _draw(cell, "tap", tap)
    x = edge - BUTT_LICON - LICON if side < 0 else edge + BUTT_LICON
    ys = _cuts(0, w, TAP_LICON)        # licon.7 one way: along the edge (licon.5b on the butting side)
    for y in ys:
        _draw(cell, "licon1", Rect(x, y, x + LICON, y + LICON))
    li = _draw(cell, "li1", _rect(_union((x, x + LICON), _hs(track)),
                                  _union(sd_vspan, (ys[0] - LI_LICON, ys[-1] + LICON + LI_LICON))))
    return tap, li, side


def _mos_tile(t: MosTile, cell):
    """mos.rs:376 `MosTile::layout_inner`: returns (Bundle(sd, g), (diff, bbox))."""
    sd, g, diff, bbox, _ = _mos_core(t, cell)
    return Bundle(sd=sd, g=g), (diff, bbox)


def _implants(cell, diff: Rect, bbox: Rect, butts, own: str, other: str):
    """mos.rs:555-577 / 626-649: `own` implant SDM_EXT past the diffusion (and across the bbox);
    a butted tap takes `other`, split from `own` at the butting edge."""
    sdm = diff.expand(SDM_EXT * nm)
    lo, hi = _union(_hs(bbox), _hs(sdm))
    for tap, _, side in butts:
        if side < 0:
            lo = diff.l
            _draw(cell, other, Rect(tap.l - SDM_EXT, sdm.b, diff.l, sdm.t))
        else:
            hi = diff.r
            _draw(cell, other, Rect(diff.r, sdm.b, tap.r + SDM_EXT, sdm.t))
    _draw(cell, own, _rect((lo, hi), _vs(sdm)))


@layout(MosTile, SKY130)
def _mos_tile_layout(t: MosTile, cell):
    return _mos_tile(t, cell)


@block(io=Io(sd=[InOut], g=[In], b=InOut))
class NmosTile:
    """mos.rs:510 `NmosTile`: a MosTile with nsdm; `b` is the p-well (substrate) as geometry, not a
    bulk pin: `terminals` wants a tap's li1 for that."""
    w: Length
    nf: int = 1
    gate_dir: str = RIGHT
    l: Length = 150 * nm
    butt: str = ""
    half_dummy: bool = False
    ballast: Length = 0 * nm
    device = "sky130_fd_pr__nfet_01v8"

    @property
    def tile(self) -> MosTile:
        return MosTile(self.w, self.nf, self.gate_dir, self.l, self.butt, self.half_dummy, self.ballast)


@layout(NmosTile, SKY130)
def _nmos_tile(t: NmosTile, cell):
    """mos.rs:555-577. With `butt`, `b` is the (first) butted tap's li1, a bulk pin."""
    sd, g, diff, bbox, butts = _mos_core(t.tile, cell)
    _implants(cell, diff, bbox, butts, "nsdm", "psdm")
    b = _draw(cell, "pwell", bbox)
    return Bundle(sd=sd, g=g, b=butts[0][1] if butts else b)


@block(io=Io(sd=[InOut], g=[In], b=InOut))
class PmosTile:
    """mos.rs:581 `PmosTile`: a MosTile with psdm in an n-well; `b` is the n-well as geometry, not a
    bulk pin (see NmosTile)."""
    w: Length
    nf: int = 1
    gate_dir: str = RIGHT
    l: Length = 150 * nm
    butt: str = ""
    half_dummy: bool = False
    ballast: Length = 0 * nm
    device = "sky130_fd_pr__pfet_01v8"

    @property
    def tile(self) -> MosTile:
        return MosTile(self.w, self.nf, self.gate_dir, self.l, self.butt, self.half_dummy, self.ballast)


@layout(PmosTile, SKY130)
def _pmos_tile(t: PmosTile, cell):
    """mos.rs:626-649. With `butt`, the n-well also covers the n-taps diff/tap.10 past them and
    `b` is the (first) butted tap's li1."""
    sd, g, diff, bbox, butts = _mos_core(t.tile, cell)
    _implants(cell, diff, bbox, butts, "psdm", "nsdm")
    well = diff.expand(NWELL_DIFF * nm).bounding_union(bbox)
    for tap, _, _ in butts:
        well = well.bounding_union(tap.expand(NWELL_TAP * nm))
    b = _draw(cell, "nwell", well)
    return Bundle(sd=sd, g=g, b=butts[0][1] if butts else b)


# -------------------------------------------------------------------- taps

TAP_LI_END = LICON // 2            # layout.rs:110 expand_all(85): li1 ends at the outer cut edges
TAP_VERT = 65                      # layout.rs:125 tap 65 past the cuts vertically
LI_LICON = _const("li.5")            # 80: layout.rs:112 li1 past the cuts horizontally
TAP_LICON = _const("licon.7")        # 120: layout.rs:125 tap past the cuts horizontally
BUTT_W = BUTT_LICON + LICON + TAP_LICON   # 350: a butted tap's length (_butt)
assert BUTT_W >= rule("diff/tap.4") and DIFF_EXT + LICON + GATE_LICON >= rule("poly.6"), "a butted tap fits"
NWELL_TAP = _const("diff/tap.10")    # 180: layout.rs:186 expand_all(180)
NWELL_MIN = _const("nwell.1")        # 840: not upstream; see _ntap_tile


def _tap_tile(xtracks: int, ytracks: int, cell):
    """layout.rs:101 `TapTile::layout`: returns (li, tap, bbox)."""
    if xtracks < 1 or ytracks < 1:
        raise ValueError("a tap tile needs at least one track each way")
    li_h = _union(_track(LI_LINE, LI_SPACE, 0), _track(LI_LINE, LI_SPACE, xtracks - 1))     # layout.rs:105
    cy = lambda y: sum(_track(M1_LINE, M1_SPACE, y)) // 2
    inner = _rect(li_h, _grow((cy(0), cy(ytracks - 1)), TAP_LI_END))                        # layout.rs:106-111
    li = _draw(cell, "li1", _rect(_grow(li_h, LI_LICON), _vs(inner))).geom                 # layout.rs:112-113
    for x in range(xtracks):                                                                 # layout.rs:115-123
        for y in range(ytracks):
            _draw(cell, "licon1", _rect(_track(LI_LINE, LI_SPACE, x), _grow((cy(y), cy(y)), LICON // 2)))
    tap = _draw(cell, "tap", _rect(_grow(li_h, TAP_LICON), _grow(_vs(inner), TAP_VERT))).geom  # layout.rs:125-126
    return li, tap, cell.bbox                                                                # layout.rs:128-129


@block(io=Io(vpb=InOut))
class NtapTile:
    """layout.rs:138 `NtapTile`: an N+ tap in an n-well; `vpb` is its li1."""
    xtracks: int
    ytracks: int


@layout(NtapTile, SKY130)
def _ntap_tile(t: NtapTile, cell):
    """layout.rs:174-198."""
    li, tap, bbox = _tap_tile(t.xtracks, t.ytracks, cell)
    vpb = _draw(cell, "li1", li)
    nsdm = tap.expand(SDM_EXT * nm)
    _draw(cell, "nsdm", _rect(_union(_hs(bbox), _hs(nsdm)), _vs(nsdm)))
    nwell = tap.expand(NWELL_TAP * nm)
    h, v = _union(_hs(bbox), _hs(nwell)), _union(_vs(bbox), _vs(nwell))
    # Changed from upstream: a one-track tile's well (tap + diff/tap.10 each side,
    # 660 nm) is narrower than nwell.1, so each side grows to it, centred.
    h, v = (_grow(s, max(0, -(-(NWELL_MIN - (s[1] - s[0])) // (2 * SKY130.grid)) * SKY130.grid)) for s in (h, v))
    _draw(cell, "nwell", _rect(h, v))
    return Bundle(vpb=vpb)


@block(io=Io(vnb=InOut))
class PtapTile:
    """layout.rs:204 `PtapTile`: a P+ tap; `vnb` is its li1."""
    xtracks: int
    ytracks: int


@layout(PtapTile, SKY130)
def _ptap_tile(t: PtapTile, cell):
    """layout.rs:240-257."""
    li, tap, bbox = _tap_tile(t.xtracks, t.ytracks, cell)
    vnb = _draw(cell, "li1", li)
    psdm = tap.expand(SDM_EXT * nm)
    _draw(cell, "psdm", _rect(_union(_hs(bbox), _hs(psdm)), _vs(psdm)))
    return Bundle(vnb=vnb)


# --------------------------------------------------------------- resistor

# res.rs:284-286. The slot is the licon.1b cut (Magic's xpc is it plus li.5 each
# side) and licon.1c long (Magic's extend is licon.1c + li.5 each end).
SLOTTED_LICON_W = _const("licon.1b + 2 * li.5") - 2 * LI_LICON      # 190
SLOTTED_LICON_L = _const("licon.1c + li.5") - 2 * LI_LICON          # 2000
SLOTTED_LICON_SPACING = 510                                        # res.rs:286
POLY_SLOT = _const("licon.8a")       # 80: res.rs:409,419,423 poly past the slot
RES_NPC, RES_PSDM, RES_URPM = 95, 110, 200                         # res.rs:436-438
URPM_MIN = _const("urpm.1a")   # 1270: urpm width (KLayout sky130A deck; Magic's deck has no urpm width rule)
POLYCUT_W = 5                                                      # res.rs:447
RES_LCM = (LI_LINE + LI_SPACE, M1_LINE + M1_SPACE)                 # atoll.rs:41-54 li1/met1 pitches: res.rs:460-474
# Changed from upstream (res.rs:409,419-420,441), whose resistor starts where the
# slot ends (head 2080) and was checked only with Pegasus (its test is ignored).
# Magic reads the contact region `xpc` as the head poly grown XPC_GROW into the
# resistor (sky130A.tech cifinput `templayer xpolyterm ... grow 60`) and wants it
# licon.1c + li.5 long, so the head is that long and POLYRES starts XPC_GROW before
# it ends. Magic's extracted `l` is then the block's `length`.
HEAD = _const("licon.1c + li.5")                                     # 2160
XPC_GROW = 60
assert (SLOTTED_LICON_W, SLOTTED_LICON_L) == (190, 2000), "res.rs:284-285"

# res.rs:315-336 PrecisionResistorWidth: width (nm) -> licons per terminal.
RES_WIDTHS = {350: 1, 690: 1, 1410: 2, 2850: 4, 5730: 8}


@block(io=Io(p=InOut, n=InOut))
class PrecisionResistorCell:
    """res.rs:342 `PrecisionResistorCell`: a p+ poly (urpm, xhigh_po) resistor; `dir` is "horiz" or "vert".

    `device` is what Magic extracts from GDS: the generic `sky130_fd_pr__res_xhigh_po`
    with `w`, since the width ID types (`res0p35`, ...) have no GDS layer; `binned`
    is the width's own subcircuit (res.rs's open-PDK primitive)."""
    width: Length
    length: Length
    dir: str = "horiz"
    device = "sky130_fd_pr__res_xhigh_po"

    @property
    def binned(self) -> str:
        w = _dbu(self.width)
        return f"sky130_fd_pr__res_xhigh_po_{w // 1000}p{w % 1000 // 10:02d}"


@layout(PrecisionResistorCell, SKY130)
def _precision_resistor(r: PrecisionResistorCell, cell):
    """res.rs:398-487."""
    poly_h, length = _dbu(r.width), _dbu(r.length)
    if poly_h not in RES_WIDTHS or r.dir not in ("horiz", "vert") or length <= 0:
        raise ValueError(f"{r}: width one of {sorted(RES_WIDTHS)} nm, dir horiz|vert, length > 0")
    shapes = []

    def put(layer: str, rect: Rect) -> Shape:
        shapes.append(Shape(layer, rect))
        return shapes[-1]

    poly_w = 2 * HEAD + length                                                  # res.rs:409 (see HEAD)
    poly = put("poly", Rect(0, 0, poly_w, poly_h)).geom
    n = RES_WIDTHS[poly_h]
    licon_y0 = (poly_h - (SLOTTED_LICON_W * n + SLOTTED_LICON_SPACING * (n - 1))) // 2  # res.rs:416-417
    licon_y1 = poly_h - licon_y0
    x0, x1 = POLY_SLOT + SLOTTED_LICON_L, poly_w - POLY_SLOT - SLOTTED_LICON_L
    for i in range(n):                                                          # res.rs:421-427
        y0 = licon_y0 + i * (SLOTTED_LICON_W + SLOTTED_LICON_SPACING)
        put("licon1", Rect(POLY_SLOT, y0, x0, y0 + SLOTTED_LICON_W))
        put("licon1", Rect(x1, y0, poly_w - POLY_SLOT, y0 + SLOTTED_LICON_W))
    li_left = put("li1", Rect(0, licon_y0 - LI_LICON, x0 + LI_LICON, licon_y1 + LI_LICON))   # res.rs:429-434
    li_right = put("li1", Rect(x1 - LI_LICON, licon_y0 - LI_LICON, poly_w, licon_y1 + LI_LICON))
    put("npc", poly.expand(RES_NPC * nm))                                       # res.rs:436-442
    put("psdm", poly.expand(RES_PSDM * nm))
    urpm = poly.expand(RES_URPM * nm)              # res.rs:438, widened across the strip to urpm.1a
    grow = max(0, -(-(URPM_MIN - urpm.height.int()) // (2 * SKY130.grid)) * SKY130.grid)
    put("urpm", Rect(urpm.l, urpm.b - grow, urpm.r, urpm.t + grow))
    put("polyres", Rect(HEAD - XPC_GROW, 0, poly_w - HEAD + XPC_GROW, poly_h))  # res.rs:439-442 (see HEAD)
    cx = poly_w // 2                                                            # res.rs:444-448
    put("polycut", Rect(cx, 0, cx + POLYCUT_W, poly_h))
    xf = Transform.rotate(3) if r.dir == "vert" else Transform()                # res.rs:450-456 R270
    for s in shapes:
        cell.draw(s.transformed(xf))
    ports = []
    for s in (li_left, li_right):                                               # res.rs:460-476
        b = s.geom.transformed(xf)
        (ux, uy), h = RES_LCM, LI_LINE // 2
        snapped = Rect(b.l // ux * ux, b.b // uy * uy, -(-b.r // ux) * ux, -(-b.t // uy) * uy)
        ports.append(_draw(cell, "li1", snapped.expand(h * nm)))
    return Bundle(p=ports[0], n=ports[1])


@block(io=Io(p=InOut, n=InOut))
class SerpentineResistorCell:
    """A bent xhigh_po (not upstream): `legs` horizontal body legs, each `length` long between its
    corners, `space` apart, joined at alternate ends by `width`-wide links with square corners
    (Hastings 3e §6.2 Fig 6.3); heads, slots, implants and markers as PrecisionResistorCell.
    `p` is the first leg's head (left), `n` the last leg's. Magic extracts one
    sky130_fd_pr__res_xhigh_po of width `width`; its `l` counts each corner square as Magic does
    (`magic_l()`), not as Hastings' 0.56 squares."""
    width: Length
    length: Length
    legs: int = 3
    space: Length = rule("poly.2") * nm
    device = "sky130_fd_pr__res_xhigh_po"

    def magic_l(self) -> int:
        """The `l` (nm) Magic extracts: the legs, plus per link its `space` and one `width` (its two
        corner squares at half a square each; Hastings' eq 6.9 gives 0.5587 each)."""
        return self.legs * _dbu(self.length) + (self.legs - 1) * (_dbu(self.space) + _dbu(self.width))


@layout(SerpentineResistorCell, SKY130)
def _serpentine_resistor(r: SerpentineResistorCell, cell):
    w, length, space = _dbu(r.width), _dbu(r.length), _dbu(r.space)
    if w not in RES_WIDTHS or r.legs < 2 or length <= 0 or space < rule("poly.2"):
        raise ValueError(f"{r}: width one of {sorted(RES_WIDTHS)} nm, legs >= 2, length > 0, space >= poly.2")
    x0, x1, last = HEAD, HEAD + length, r.legs - 1
    y = [k * (w + space) for k in range(r.legs)]
    body = [Rect(x0, y[k], x1, y[k] + w) for k in range(r.legs)]
    body += [Rect(x1, y[k], x1 + w, y[k + 1] + w) if k % 2 == 0 else Rect(x0 - w, y[k], x0, y[k + 1] + w)
             for k in range(last)]
    right = last % 2 == 0                                   # the last leg's free end
    heads = [Rect(0, 0, HEAD, w), Rect(x1, y[last], x1 + HEAD, y[last] + w) if right else
             Rect(0, y[last], HEAD, y[last] + w)]
    for b in body + heads:
        _draw(cell, "poly", b)
    n = RES_WIDTHS[w]
    ports = []
    for h, outer_left in ((heads[0], True), (heads[1], not right)):
        y0 = h.b + (w - (SLOTTED_LICON_W * n + SLOTTED_LICON_SPACING * (n - 1))) // 2   # res.rs:416-417
        y1 = h.t - (y0 - h.b)
        xa = h.l + POLY_SLOT if outer_left else h.r - POLY_SLOT - SLOTTED_LICON_L
        for i in range(n):                                                          # res.rs:421-427
            yy = y0 + i * (SLOTTED_LICON_W + SLOTTED_LICON_SPACING)
            _draw(cell, "licon1", Rect(xa, yy, xa + SLOTTED_LICON_L, yy + SLOTTED_LICON_W))
        li = Rect(h.l, y0 - LI_LICON, xa + SLOTTED_LICON_L + LI_LICON, y1 + LI_LICON) if outer_left else \
            Rect(xa - LI_LICON, y0 - LI_LICON, h.r, y1 + LI_LICON)                  # res.rs:429-434
        _draw(cell, "li1", li)
        (ux, uy), half = RES_LCM, LI_LINE // 2                                      # res.rs:460-476
        snapped = Rect(li.l // ux * ux, li.b // uy * uy, -(-li.r // ux) * ux, -(-li.t // uy) * uy)
        ports.append(_draw(cell, "li1", snapped.expand(half * nm)))
    for b in body:                                          # the body, XPC_GROW into each head (see HEAD)
        _draw(cell, "polyres", b)
    for h, outer_left in ((heads[0], True), (heads[1], not right)):
        _draw(cell, "polyres", Rect(h.r - XPC_GROW, h.b, h.r, h.t) if outer_left else Rect(h.l, h.b, h.l + XPC_GROW, h.t))
    poly = Rect(min(b.l for b in body + heads), 0, max(b.r for b in body + heads), y[last] + w)
    _draw(cell, "npc", poly.expand(RES_NPC * nm))                                   # res.rs:436-442
    _draw(cell, "psdm", poly.expand(RES_PSDM * nm))
    urpm = poly.expand(RES_URPM * nm)
    grow = max(0, -(-(URPM_MIN - urpm.height.int()) // (2 * SKY130.grid)) * SKY130.grid)
    _draw(cell, "urpm", Rect(urpm.l, urpm.b - grow, urpm.r, urpm.t + grow))
    return Bundle(p=ports[0], n=ports[1])


# ------------------------------------------------------------------ MIM cap

# Upstream cap.rs has a schematic only; this layout is new: a capm plate on a
# met3 bottom plate, contacted from met4 through a via3 array.
CAPM_M3 = _const("capm.3")                                  # met3 past capm
VIA3_BORDER, VIA3, VIA3_SPACE = cut("VIA3")               # 60, 200, 200
CAPM_VIA3 = _const("capm.4 - via3.4") + VIA3_BORDER         # capm past a via3 cut
CAPM_MIN = _const("capm.1")
M3_TAB = 1000                                             # rla choice: the bottom-plate terminal past the plate


@block(io=Io(p=InOut, n=InOut))
class MimCap:
    """cap.rs:614 `MimCap` (kind Capm, m=1): top plate `p` (met4), bottom plate `n` (met3)."""
    w: Length
    l: Length
    device = "sky130_fd_pr__cap_mim_m3_1"


@layout(MimCap, SKY130)
def _mim_cap(c: MimCap, cell):
    w, l = _dbu(c.w), _dbu(c.l)
    if min(w, l) < CAPM_MIN:
        raise ValueError(f"{c}: capm sides >= {CAPM_MIN} nm (capm.1)")
    capm = _draw(cell, "capm", Rect(0, 0, w, l)).geom
    bot = capm.expand(CAPM_M3 * nm)
    _draw(cell, "met3", Rect(bot.l, bot.b, bot.r + M3_TAB, bot.t))
    n = Shape("met3", Rect(bot.r, bot.b, bot.r + M3_TAB, bot.t))
    p = _draw(cell, "met4", capm)
    pitch, g = VIA3 + VIA3_SPACE, SKY130.grid
    nx, ny = ((s - 2 * CAPM_VIA3 + VIA3_SPACE) // pitch for s in (w, l))
    x0, y0 = ((s - (k * pitch - VIA3_SPACE)) // 2 // g * g for s, k in ((w, nx), (l, ny)))
    for i in range(nx):
        for j in range(ny):
            x, y = x0 + i * pitch, y0 + j * pitch
            _draw(cell, "via3", Rect(x, y, x + VIA3, y + VIA3))
    return Bundle(p=p, n=n)


# -------------------------------------------------------------- via stacks

# One level per cut: (bottom metal, cut layer, cif layer, top metal,
#  bottom all-sides / one-direction rule ids, top all-sides / one-direction rule ids).
# Magic writes a cut `border` inside its contact, so a physical enclosure is the
# border plus Magic's surround value.
_LEVELS = [
    ("li1", "mcon", "MCON", "met1", (None, None), ("met1.4", "met1.5")),
    ("met1", "via", "VIA1", "met2", (None, "via.5a - via.4a"), (None, "met2.5 - met2.4")),
    ("met2", "via2", "VIA2", "met3", (None, "via2.4a - via2.4"), ("met3.4", None)),
]
_METAL = {"li1": ("li.1", "li.6"), "met1": ("met1.1", "met1.6"), "met2": ("met2.1", "met2.6"),
          "met3": ("met3.1", "met3.6")}
_ORDER = ["li1", "met1", "met2", "met3"]


def _enclosure(border: int, ids) -> tuple[int, int]:
    """(all sides, one direction) of a metal around one cut, nm."""
    every = border + (rule(ids[0]) if ids[0] else 0)
    return every, max(every, border + (rule(ids[1]) if ids[1] else 0))


@block(io=Io(bot=InOut, top=InOut))
class ViaStack:
    """Contacts from `bot` up to `top` (li1, met1, met2, met3), each level an `nx` × `ny`
    cut array centred on the origin; one-direction enclosures run along x."""
    bot: str = "li1"
    top: str = "met3"
    nx: int = 1
    ny: int = 1


@layout(ViaStack, SKY130)
def _via_stack(v: ViaStack, cell):
    lo, hi = _ORDER.index(v.bot), _ORDER.index(v.top)
    if hi <= lo or v.nx < 1 or v.ny < 1:
        raise ValueError(f"{v}: bot below top in {_ORDER}, nx, ny >= 1")
    need = {m: (0, 0) for m in _ORDER[lo:hi + 1]}     # half sizes each metal needs
    for bot, layer, cif, top, enc_b, enc_t in _LEVELS[lo:hi]:
        border, size, sep = cut(cif)
        hx, hy = (k * size + (k - 1) * sep for k in (v.nx, v.ny))
        for metal, ids in ((bot, enc_b), (top, enc_t)):
            every, one = _enclosure(border, ids)
            need[metal] = (max(need[metal][0], hx // 2 + one), max(need[metal][1], hy // 2 + every))
        for i in range(v.nx):
            for j in range(v.ny):
                x, y = -hx // 2 + i * (size + sep), -hy // 2 + j * (size + sep)
                _draw(cell, layer, Rect(x, y, x + size, y + size))
    ports = {}
    g = SKY130.grid
    for metal, (ax, ay) in need.items():
        width, area = (rule(r) for r in _METAL[metal])
        ay = max(ay, -(-width // 2 // g) * g)
        ax = max(ax, ay, -(-area // (4 * ay) // g) * g)   # grow along x to the minimum area
        ports[metal] = _draw(cell, metal, Rect(-ax, -ay, ax, ay))
    return Bundle(bot=ports[v.bot], top=ports[v.top])


# ------------------------------------------------- SpiceRack device names

DEVICES = {
    "sky130_fd_pr__nfet_01v8": NmosTile,
    "sky130_fd_pr__pfet_01v8": PmosTile,
    "sky130_fd_pr__cap_mim_m3_1": MimCap,
    "sky130_fd_pr__res_xhigh_po": PrecisionResistorCell,
    **{PrecisionResistorCell(w * nm, 0 * nm).binned: PrecisionResistorCell for w in RES_WIDTHS},
}


def device(name: str):
    """The block type that lays out SpiceRack device `name`; `MissingImplementation` otherwise."""
    try:
        return DEVICES[name]
    except KeyError:
        raise MissingImplementation(f"no sky130 layout generator for {name}; generators exist for: "
                                    + ", ".join(sorted(DEVICES))) from None


# What each upstream port is, by the role SpiceRack gives the device's terminal.
_BY_ROLE = {"drain": lambda io: io.sd[1::2], "source": lambda io: io.sd[0::2],
            "gate": lambda io: io.g, "bulk": lambda io: [io.b] if io.b.layer == "li1" else []}
_BY_POSITION = {MimCap: ("p", "n"), PrecisionResistorCell: ("p", "n"), SerpentineResistorCell: ("p", "n")}


def terminals(blk, bundle: Bundle, dev, bulk=None) -> dict[str, list[Shape]]:
    """SpiceRack terminal name -> the port shapes of `blk` that are it.

    `dev` is `pdk.devices[blk.device]`. MOS terminals go by role (source = even
    sd, drain = odd sd, as upstream's inverter wires sd[0] and sd[1]); a
    resistor's or capacitor's by position (p, n). A terminal no port carries
    (a poly resistor's body) is the substrate: a p-well pin over the ports'
    bounding box, which Magic reads as p-well (cifinput `pwell ... or SUBTXT,SUBPIN`).

    A MOS bulk pin sits on a tap's contacted li1, never on the well: `bulk` (shapes, e.g.
    `[tap.io.vnb]`) or the tile's own `b` when that is a tap's li1 (IsoNmosTile). An
    NmosTile/PmosTile's `b` is its well, so without `bulk` the bulk terminal has no pin and
    LVS fails, as it should for a device whose well no tap ties down.
    """
    if all(dev.roles[:len(dev.terminals)]) and set(dev.roles) <= set(_BY_ROLE):
        pick = {**_BY_ROLE, **({"bulk": lambda io: list(bulk)} if bulk is not None else {})}
        return {t: list(pick[r](bundle)) for t, r in zip(dev.terminals, dev.roles)}
    names = _BY_POSITION[type(blk)]
    out = {t: [bundle[n]] for t, n in zip(dev.terminals, names)}
    for t in dev.terminals[len(names):]:
        bbox = Rect(min(s.bbox.l for s in bundle.values()), min(s.bbox.b for s in bundle.values()),
                    max(s.bbox.r for s in bundle.values()), max(s.bbox.t for s in bundle.values()))
        out[t] = [Shape("pwell", bbox)]
    return out


# ------------------------------------------------------------- fixed cells

PDK_GDS = "sky130A/libs.ref/sky130_fd_pr/gds/sky130_fd_pr.gds"
SEAL_RING = "sky130A/libs.tech/magic/seal_ring_generator/sky130_gen_sealring.py"

# The PDK's fixed cells are GDS structures of sky130_fd_pr.gds. Some id layers Magic
# extracts by (the bipolars' pnp3p40, the vpp caps' `device primitive`) live only in
# the PDK's .mag view of the same structure, so verification loads that view by name
# (`cell.pdk_view`, read by rla.verify) while the GDS written is the structure read here.
# SpiceRack's bipolar names are the PDK's `rf_` cells (sky130A.tcl draws them; the
# plain-named structures carry no port labels and extract as the generic pnp_05v5).
FIXED_CELLS = {
    "sky130_fd_pr__pnp_05v5_W3p40L3p40": "sky130_fd_pr__rf_pnp_05v5_W3p40L3p40",
    "sky130_fd_pr__pnp_05v5_W0p68L0p68": "sky130_fd_pr__rf_pnp_05v5_W0p68L0p68",
}
# SpiceRack terminal -> the PDK label that names it, where the two differ beyond case.
_LABEL_OF = {"b": "SUB"}


def _pdk_root(pdk_root: str | None) -> str:
    return pdk_root or os.environ.get("PDK_ROOT") or os.path.expanduser("~/.volare")


def _port(tech, text: str, layer: str, x: int, y: int) -> Shape:
    """A label as a port: a grid square on `layer` at the label point."""
    g = tech.grid
    return Shape(layer, Rect(x - g, y - g, x + g, y + g), name=f"port.{text}")


def fixed(name: str, dev=None, *, pdk_root: str | None = None):
    """SpiceRack device (or PDK cell) `name` as the PDK's own GDS structure
    (`sky130_fd_pr.gds`, read by the core), a Cell kept as that structure.

    `cell.bundle` maps each port label to a small port square on the label's layer;
    with `dev` (`pdk.devices[name]`) it maps SpiceRack's terminals instead (case-blind,
    `b` is the label `SUB`). `KeyError` names a terminal no label carries."""
    from . import gds
    struct = FIXED_CELLS.get(name, name)
    cell = gds.cell(gds.read(os.path.join(_pdk_root(pdk_root), PDK_GDS), top=struct), struct, SKY130, keep=True)
    cell.pdk_view = struct
    by_label = {lab: layer for layer, (_, lab) in SKY130.pins.items()}
    ports = {t["text"]: _port(SKY130, t["text"], by_label[(t["layer"], t["datatype"])], t["x"], t["y"])
             for t in cell.texts if (t["layer"], t["datatype"]) in by_label}
    if dev is None:
        cell.bundle = Bundle(ports)
        return cell
    folded = {k.casefold(): v for k, v in ports.items()}
    missing = [t for t in dev.terminals if _LABEL_OF.get(t, t).casefold() not in folded]
    if missing:
        raise KeyError(f"{name}: no label for terminal(s) {', '.join(missing)}; labels: {', '.join(ports)}")
    cell.bundle = Bundle({t: folded[_LABEL_OF.get(t, t).casefold()] for t in dev.terminals})
    return cell


def seal_ring(width: Length, height: Length, workdir: str, *, pdk_root: str | None = None):
    """The PDK's seal ring around a `width` × `height` chip (`seal_ring_generator`, run with
    Magic in `workdir`), as a Cell kept as its GDS structures. The ring's outer corner is the
    origin; the chip area starts at (6 µm, 6 µm), as the generator documents. `cell.pdk_view`
    is the generator's abstract view, which rla.verify gives Magic in place of the GDS copy."""
    import subprocess
    from . import gds
    os.makedirs(workdir, exist_ok=True)
    w, h = (f"{_dbu(v) / 1000:g}" for v in (width, height))
    script = os.path.join(_pdk_root(pdk_root), SEAL_RING)
    run = subprocess.run(["python3", script, w, h, "out", "-force"], cwd=workdir, capture_output=True, text=True,
                         stdin=subprocess.DEVNULL, timeout=600)
    path = os.path.join(workdir, "out", "advSeal_6um_gen.gds")
    if run.returncode or not os.path.exists(path):
        raise RuntimeError(f"seal_ring_generator failed ({run.returncode}): {run.stdout[-400:]}{run.stderr[-400:]}")
    cell = gds.cell(gds.read(path, top="advSeal_6um_gen"), "advSeal_6um_gen", SKY130, keep=True)
    # The ring's mask geometry is in the generator's own layers (45° diffusion under SEALID,
    # which sky130A.tech's GDS input ignores); the generator's abstract (obsactive and the
    # nikon cross, tech sky130A) is the view Magic checks, as the generator intends.
    cell.pdk_view = os.path.abspath(path[:-len(".gds")])
    return cell


# ------------------------------------------------- diode, varactor, iso-NMOS
# New generators (no upstream layout): numbers from LayoutRack, each rule id named.

DIFF_LICON = _const("licon.5a", "ndic")          # 40: diode overlap of its contact
DIFF_LICON_ONE = _const("licon.5c", "ndic")      # 60: ... in one direction
LI_AREA = _const("li.6", "allli,*obsli,coreli")  # 56100
TAP_GATE = _const("licon.10", "nsc")             # 250: tap contact to varactor gate
VAR_NWELL = _const("varac.5")                    # 150: n-well overlap of varactor poly (SkyWater's table)
PC_DIFF = _const("licon.14")                     # 190: poly contact to diffusion
POLY_PC = _const("licon.8")                      # 50: poly around a poly contact
POLY_PC_ONE = _const("licon.8a")                 # 80: ... in one direction
NDIFF_NWELL = _const("diff/tap.9", "*ndiff")     # 340: n-diffusion to n-well
DNWELL_MIN = _const("dnwell.2")                  # 3000
NWELL_OUT = _const("nwell.5")                    # 400: n-well past the deep n-well edge, outward (SkyWater's table)
NWELL_IN = _const("nwell.6")                     # 1030: ... inward (KLayout deck)
NPC_PC = _const("licon.15")                      # 100: npc past the poly contact (SkyWater's table; mos.rs:458-459 NPC_EXT)


def _cuts(lo: int, hi: int, inset: int) -> list[int]:
    """Starts of the licon cuts (licon.1 at licon.2 pitch) centred in [lo + inset, hi - inset]."""
    span = hi - lo - 2 * inset
    n = (span + LICON_SPACE) // (LICON + LICON_SPACE)
    if n < 1:
        raise ValueError(f"{hi - lo} nm holds no licon with {inset} nm each side")
    used = n * LICON + (n - 1) * LICON_SPACE
    x0 = (lo + inset + (span - used) // 2) // SKY130.grid * SKY130.grid
    return [x0 + i * (LICON + LICON_SPACE) for i in range(n)]


def _substrate_pin(cell, at: Rect) -> Shape:
    """A p-substrate port: a pwell pin square left of `at` (Magic reads SUBPIN as pwell)."""
    g = 10 * SKY130.grid
    return Shape("pwell", Rect(at.l - 4 * g, at.b, at.l - 3 * g, at.b + g))


@block(io=Io(n=InOut, p=InOut))
class Diode:
    """sky130_fd_pr__diode_pw2nd_05v5: an N+ diffusion (`w` × `l`, diode marker, nsdm) in the
    p-substrate, contacted on li1. `p` is the diffusion (li1), `n` the substrate: the model is
    `D0 N P`, so SpiceRack's N is the anode (p-substrate) and P the cathode (n-diffusion)."""
    w: Length
    l: Length
    device = "sky130_fd_pr__diode_pw2nd_05v5"

    def params(self) -> dict:
        """SpiceRack's parameters (µm², µm), as Magic extracts them (a = area, p = pj)."""
        w, l = _dbu(self.w) / 1000, _dbu(self.l) / 1000
        return {"area": round(w * l, 6), "perimeter": round(2 * (w + l), 6)}


@layout(Diode, SKY130)
def _diode(d: Diode, cell):
    diff, p = _diode_body(d, cell, "nsdm")
    return Bundle(p=p, n=_substrate_pin(cell, diff))


def _diode_body(d, cell, sdm: str):
    """A contacted `w` × `l` diffusion with the diode marker and implant `sdm`: (diff, li1 Shape)."""
    w, l = _dbu(d.w), _dbu(d.l)
    least = LICON + 2 * DIFF_LICON_ONE
    if min(w, l) < least:
        raise ValueError(f"{d}: sides >= {least} nm (licon.1 + 2 * licon.5c)")
    diff = _draw(cell, "diff", Rect(0, 0, w, l)).geom
    _draw(cell, "diode", diff)
    _draw(cell, sdm, diff.expand(SDM_EXT * nm))
    xs, ys = _cuts(0, w, DIFF_LICON_ONE), _cuts(0, l, DIFF_LICON_ONE)
    for x in xs:
        for y in ys:
            _draw(cell, "licon1", Rect(x, y, x + LICON, y + LICON))
    li = Rect(xs[0], ys[0] - LI_LICON, xs[-1] + LICON, ys[-1] + LICON + LI_LICON)
    if li.width.int() * li.height.int() < LI_AREA:  # one cut: grow along y to li.6
        grow = -(-(LI_AREA // li.width.int() - li.height.int()) // (2 * SKY130.grid)) * SKY130.grid
        li = Rect(li.l, li.b - grow, li.r, li.t + grow)
    return diff, _draw(cell, "li1", li)


DIFF_TAP = _const("diff/tap.3")                  # 270: the diode's diffusion to its n-tap
PDIFF_NWELL = _const("diff/tap.8")               # 180: n-well past the p-diffusion


@block(io=Io(a=InOut, k=InOut))
class DiodePd2nw:
    """sky130_fd_pr__diode_pd2nw_05v5, the mirror of `Diode`: a P+ diffusion (`w` × `l`, diode
    marker, psdm) in an n-well, with a one-column N+ tap DIFF_TAP to its right in the same well.
    `a` (anode) is the diffusion's li1, `k` (cathode) the tap's: Magic extracts `D0 a k` with
    the diffusion's area and perimeter (`params()`), the well as the cathode node."""
    w: Length
    l: Length
    device = "sky130_fd_pr__diode_pd2nw_05v5"
    params = Diode.params


@layout(DiodePd2nw, SKY130)
def _diode_pd2nw(d: DiodePd2nw, cell):
    diff, a = _diode_body(d, cell, "psdm")
    x0 = diff.r + DIFF_TAP
    least = LICON + 2 * TAP_VERT                     # the tap holds one cut row however short the diode
    v = _grow(_vs(diff), max(0, -(-(least - diff.height.int()) // (2 * SKY130.grid)) * SKY130.grid))
    tap = _draw(cell, "tap", _rect((x0, x0 + LICON + 2 * TAP_LICON), v)).geom
    _draw(cell, "nsdm", tap.expand(SDM_EXT * nm))
    x, ys = x0 + TAP_LICON, _cuts(tap.b, tap.t, TAP_VERT)
    for y in ys:
        _draw(cell, "licon1", Rect(x, y, x + LICON, y + LICON))
    li = Rect(x, ys[0] - LI_LICON, x + LICON, ys[-1] + LICON + LI_LICON)
    if li.width.int() * li.height.int() < LI_AREA:  # one cut: grow along y to li.6
        grow = -(-(LI_AREA // li.width.int() - li.height.int()) // (2 * SKY130.grid)) * SKY130.grid
        li = Rect(li.l, li.b - grow, li.r, li.t + grow)
    k = _draw(cell, "li1", li)
    well = diff.expand(PDIFF_NWELL * nm).bounding_union(tap.expand(NWELL_TAP * nm))
    g = SKY130.grid
    h, v = (_grow(s, max(0, -(-(NWELL_MIN - (s[1] - s[0])) // (2 * g)) * g)) for s in (_hs(well), _vs(well)))
    _draw(cell, "nwell", _rect(h, v))       # nwell.1, as _ntap_tile
    return Bundle(a=a, k=k)


_BY_POSITION[DiodePd2nw] = ("a", "k")


@block(io=Io(c0=InOut, c1=InOut, b=InOut))
class Varactor:
    """sky130_fd_pr__cap_var_lvt: a poly gate (`l` long, `w` wide) across an N+ tap in an
    n-well (Magic's `varactor`: poly over tap, nsdm, n-well, no hvtp). `c0` is the gate (li1
    on its poly contact), `c1` the tap (li1, both sides joined by the well), `b` the substrate."""
    w: Length
    l: Length
    device = "sky130_fd_pr__cap_var_lvt"


@layout(Varactor, SKY130)
def _varactor(v: Varactor, cell):
    w, l = _dbu(v.w), _dbu(v.l)
    if w < rule("var.2") or l < rule("var.1"):
        raise ValueError(f"{v}: w >= {rule('var.2')} nm (var.2), l >= {rule('var.1')} nm (var.1)")
    left = TAP_LICON                                     # first tap contact column, licon.7 inside the tap
    gate = left + LICON + TAP_GATE                       # licon.10 from it
    right = gate + l + TAP_GATE
    tap = _draw(cell, "tap", Rect(0, 0, right + LICON + TAP_LICON, w)).geom
    _draw(cell, "nsdm", tap.expand(SDM_EXT * nm))
    ys = _cuts(0, w, TAP_VERT)
    c1 = []
    for x in (left, right):
        for y in ys:
            _draw(cell, "licon1", Rect(x, y, x + LICON, y + LICON))
        c1.append(_draw(cell, "li1", Rect(x, ys[0] - LI_LICON, x + LICON, ys[-1] + LICON + LI_LICON)))
    # Gate poly: poly.8 past the tap on top, down to a poly contact licon.14 below the tap.
    cx = gate + l // 2 // SKY130.grid * SKY130.grid
    pc = Rect(cx - LICON // 2, -PC_DIFF - LICON, cx + LICON // 2, -PC_DIFF)
    pad = Rect(pc.l - POLY_PC, pc.b - POLY_PC_ONE, pc.r + POLY_PC, pc.t + POLY_PC_ONE)
    _draw(cell, "poly", Rect(gate, pad.t, gate + l, w + POLY_ENDCAP))
    _draw(cell, "poly", Rect(min(pad.l, gate), pad.b, max(pad.r, gate + l), pad.t))
    _draw(cell, "licon1", pc)
    _draw(cell, "npc", pc.expand(NPC_PC * nm))
    c0 = _draw(cell, "li1", Rect(pc.l, pc.b - LI_LICON, pc.r, pc.t + LI_LICON))
    poly = Rect(min(pad.l, gate), pad.b, max(pad.r, gate + l), w + POLY_ENDCAP)
    well = tap.expand(NWELL_TAP * nm).bounding_union(poly.expand(VAR_NWELL * nm))
    _draw(cell, "nwell", well)
    return Bundle(c0=c0, c1=c1[0], b=_substrate_pin(cell, well))


@block(io=Io(sd=[InOut], g=[In], b=InOut, w=InOut))
class IsoNmosTile:
    """An NmosTile in an isolated p-well: deep n-well under it, an n-well ring over the deep
    n-well's edge (nwell.5/6: 400 nm outside, 1030 nm inside), an N+ tap in the ring's left
    side, and a P+ tap in the isolated p-well right of the NMOS (LU.2.1: n-diffusion in deep
    n-well within 15 µm of a p-tap). `b` is that p-tap (li1), `w` the ring's tap (li1)."""
    w: Length
    nf: int = 1
    gate_dir: str = RIGHT
    l: Length = 150 * nm
    device = "sky130_fd_pr__nfet_01v8"

    @property
    def nmos(self) -> NmosTile:
        return NmosTile(self.w, self.nf, self.gate_dir, self.l)


@layout(IsoNmosTile, SKY130)
def _iso_nmos(t: IsoNmosTile, cell):
    io = _nmos_tile(t.nmos, cell)
    diff = [s.geom for s in cell.shapes if s.layer == "diff"][0]
    g = SKY130.grid
    ptap = Cell("ptap", SKY130)
    vnb = _ptap_tile(PtapTile(1, 2), ptap).vnb
    nb, pb = cell.bbox, ptap.bbox                          # diff/tap.3 between the tile bboxes
    to_p = Transform("R0", nb.r + rule("diff/tap.3") - pb.l, ((nb.b + nb.t) - (pb.b + pb.t)) // 2 // g * g)
    for s in ptap.shapes:
        cell.draw(Shape(s.layer, s.geom.transformed(to_p)))
    hole = diff.expand(NDIFF_NWELL * nm).bounding_union(cell.bbox)   # the isolated p-well
    dn = hole.expand(NWELL_IN * nm)
    grow = [max(0, -(-(DNWELL_MIN - s) // (2 * g)) * g) for s in (dn.width.int(), dn.height.int())]
    dn = Rect(dn.l - grow[0], dn.b - grow[1], dn.r + grow[0], dn.t + grow[1])
    hole = dn.expand(-NWELL_IN * nm)
    _draw(cell, "dnwell", dn)
    out = dn.expand(NWELL_OUT * nm)
    for r in (Rect(out.l, out.b, hole.l, out.t), Rect(hole.r, out.b, out.r, out.t),
              Rect(hole.l, out.b, hole.r, hole.b), Rect(hole.l, hole.t, hole.r, out.t)):
        _draw(cell, "nwell", r)
    tap = Cell("ntap", SKY130)
    vpb = _ntap_tile(NtapTile(1, 2), tap).vpb
    tb = tap.bbox
    dx = ((out.l + hole.l) - (tb.l + tb.r)) // 2 // g * g
    dy = ((out.b + out.t) - (tb.b + tb.t)) // 2 // g * g
    move = Transform("R0", dx, dy)
    for s in tap.shapes:
        cell.draw(Shape(s.layer, s.geom.transformed(move)))
    return Bundle(sd=io.sd, g=io.g, b=vnb.transformed(to_p), w=vpb.transformed(move))
