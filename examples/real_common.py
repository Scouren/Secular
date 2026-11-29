"""Shared by every `examples/<category>/real.py`: real SKY130 unit arrays, their
straps and wires, guard rings, reference netlists, the sign-off tools, and the
technique predicates measured on the devices.

    units = unit_array(cell, NmosTile(1*um, 1, RIGHT), ["ABBA"], gap=UNIT_GAP, centroid=True)
    m1 = strap_mos(cell, units, {"A": ("ga", "da"), "B": ("gb", "db")})
    cell.solve()
    ...
    centres(cell, GATE)        # label -> exact gate centres, from the drawn shapes

A unit is an instance named `unit.<label>.<row>.<col>`; the predicates find
the units by that name and measure what was drawn in them (the poly∩diff
channel of a MOS unit, the capm plate of a MIM unit), never a proxy.
Connectivity is `rla.connect`, which reads a MOS channel, a polyres body and
a via3 on capm as Magic does.
"""
from __future__ import annotations

import functools
import re
import tempfile
from fractions import Fraction as F

from rla import Point, Polygon, Rect, Shape, Span, Transform, affine, connect, flatten, nm, region, vec
from rla import verify as V
from rla.route import E, S, ViaSpec
from rla.sky130 import LI_END, M1_LINE, M1_SPACE, SKY130, PtapTile, ViaStack, cut

NFET, PFET = "sky130_fd_pr__nfet_01v8", "sky130_fd_pr__pfet_01v8"
MIM, RES = "sky130_fd_pr__cap_mim_m3_1", "sky130_fd_pr__res_xhigh_po"
UNIT = "unit"
GATE = ("poly", "diff")           # a MOS unit's device area: its channel
UNIT_GAP = (270 * nm, 0 * nm)     # x: diff/tap.3 between unit diffusions, plus the tiles' own 260
CLEAN = {"drc": "clean", "lvs": "match"}
G = SKY130.grid


# --------------------------------------------------------------- placement

def unit_array(cell, blk, rows: list[str], *, gap, centroid: bool = False) -> dict[str, list]:
    """Instances of `blk` on a label pattern (rows top to bottom, '.' an empty site).

    The first unit stays where it is generated; every other one is free and
    required at its site, one unit size plus `gap` (x, y) per step. With
    `centroid`, each label's mean unit centre is also required equal to the
    first label's on both axes: linear rows, so a pattern without a common
    centroid (AB) is `Infeasible` in `cell.solve()`. Identical units in one
    orientation make the instance centroid the device (gate, plate) centroid.
    Returns label -> instances in reading order."""
    tile = cell.lib.layout(blk)
    pitch = vec((tile.bbox.r - tile.bbox.l) * nm + gap[0], -((tile.bbox.t - tile.bbox.b) * nm + gap[1]))
    out: dict[str, list] = {}
    first = None
    for j, row in enumerate(rows):
        for i, label in enumerate(row):
            if label == ".":
                continue
            u = cell.instance(tile, f"{UNIT}.{label}.{j}.{i}")
            if first is None:
                first, i0, j0 = u, i, j
            else:
                cell.require(u.free().ll == first.ll + vec(pitch.dx * (i - i0), pitch.dy * (j - j0)))
            out.setdefault(label, []).append(u)
    if centroid:
        labels = list(out)
        mean = {k: [affine([(F(1, len(out[l])), getattr(u, k)) for u in out[l]]) for l in labels]
                for k in ("cx", "cy")}
        for k in mean:
            cell.require(*(m == mean[k][0] for m in mean[k][1:]))
    return out


def site(u) -> tuple[int, int]:
    """(row, column) of a unit instance."""
    _, _, j, i = u.name.split(".")
    return int(j), int(i)


def label(u) -> str:
    """The pattern label of a unit instance."""
    return u.name.split(".")[1]


# ------------------------------------------------------------ wires, cuts

MCON = ViaSpec(cut=cut("MCON")[1] * nm, space=cut("MCON")[2] * nm, enclosure=0 * nm, layer="mcon")
V1, V2, V3 = (ViaSpec(cut(c)[1] * nm, cut(c)[2] * nm, 0 * nm, layer) for c, layer in
              (("VIA1", "via"), ("VIA2", "via2"), ("VIA3", "via3")))
# Route widths that enclose a cut ending under them by the one-direction rule on both sides
# (pathtype 2: the end runs w/2 past the centre, so a w-wide end is a w x w cap): met1 over
# via (via.5a, 85), met2 over via2 (via2.4a, 85), met3 over via3 (via3.5, 90), met4 (met4.3, 65).
WIDTH = {"met1": 320 * nm, "met2": 370 * nm, "met3": 380 * nm, "met4": 340 * nm}
ORDER = ["li1", "met1", "met2", "met3", "met4"]
SPEC = {"met1": MCON, "met2": V1, "met3": V2, "met4": V3}  # the cut below each metal


def wire(cell, name, at, legs, layer, net, **kw):
    """A route on `layer` at its WIDTH."""
    return cell.route(name, at=at, legs=legs, layer=layer, width=WIDTH[layer], net=net, **kw)


def cuts(cell, name, at, lo: str, hi: str, net=None):
    """One cut per level from `lo` up to `hi` at `at` (cuts only: the metals are the routes'
    and ports' that end there; stacked, as ViaStack stacks them)."""
    i, j = ORDER.index(lo), ORDER.index(hi)
    for a, b in zip(ORDER[i:j], ORDER[i + 1:j + 1]):
        s = SPEC[b]
        cell.via(f"{name}.{b}", at=at, lo=a, hi=b, spec=s, size=s.cut, net=net)


def stack(cell, name, at: Point, lo: str = "met1", hi: str = "met2"):
    """A ViaStack (its own pads at every level, drawn about its origin) centred on `at`."""
    s = cell.generate(ViaStack(lo, hi), name).free()
    cell.require(Point(s.cx, s.cy) == at)
    return s


def vss_tap(cell, name, at: Point):
    """A PtapTile(1, 1) centred on `at` with an mcon there: a rail ending on it is VSS (the bulk)."""
    tap = cell.generate(PtapTile(1, 1), name).free()
    cell.require(Point(tap.cx, tap.cy) == at)
    cuts(cell, f"{name}.mcon", at, "li1", "met1")
    return tap


def strap(cell, name, ports, y, *, net, start=None, to=None, width=M1_LINE * nm):
    """A met1 strap at height `y` through li1 `ports` (left to right), a cuts-only mcon on each.
    It runs from the first port (or x `start`) to the last (or x `to`); one port alone, M1_LINE."""
    for k, p in enumerate(ports):
        cell.via(f"{name}.mcon{k}", at=Point(p.cx, y), lo="li1", hi="met1", spec=MCON, size=MCON.cut)
    end = to if to is not None else ports[-1].cx if len(ports) > 1 or start is not None else ports[0].cx + M1_LINE * nm
    return cell.route(f"{name}.m1", at=Point(ports[0].cx if start is None else start, y), legs=[E(end)],
                      layer="met1", width=width, net=net)


def m1_tracks(port) -> list:
    """Centres of a MOS tile's met1 tracks (mos.rs:381) over an li1 port, bottom up."""
    off = M1_LINE // 2 - LI_END
    n = int((port.height.value - 2 * off) // (M1_LINE + M1_SPACE)) + 1
    return [port.bottom + (off + k * (M1_LINE + M1_SPACE)) * nm for k in range(n)]


def strap_mos(cell, units: dict[str, list], nets: dict[str, tuple[str, str]], *, source: str = "s",
              join=600 * nm) -> dict:
    """met1 straps over rows of MOS units, on the tiles' own met1 tracks.

    `nets`: label -> (gate net, drain net). In each row the source net takes the lowest s/d
    track, drain nets the tracks above it, gate nets the gate tracks from the top down; an
    mcon lands wherever a unit's port is on that strap's net. By its nets a label is
    - (g, d): gate and drain on their own straps;
    - (g, g): diode-connected: each drain tied in li1 to the gate contact under it
      (`gate_dir=RIGHT`), no drain strap;
    - (source, source): a dummy, every terminal on source: tied as a diode, drains on the
      source strap;
    - (source, d): gate on its own source: the gate strap is on `source`, and a met1 jumper
      west of the row joins it to the source strap (the gate track is below the source's).
    A net in several rows runs west to its own met2 column (`join` apart), a via1 per row.
    Returns net -> `Route` (`.shape` after `cell.solve()`): a joined net's met2 column,
    else its met1 strap."""
    every = sorted((u for us in units.values() for u in us), key=site)
    live = [n for n in nets.values() if n != (source, source)]
    gates = list(dict.fromkeys(g for g, _ in live))
    drains = [d for d in dict.fromkeys(d for _, d in live) if d not in gates]
    sd_t, g_t = m1_tracks(every[0].ports.sd[0]), m1_tracks(every[0].ports.g[0])
    if len(drains) + 1 > len(sd_t) or len(gates) > len(g_t):
        raise ValueError(f"{len(drains)} drain and {len(gates)} gate nets; the tile has {len(sd_t) - 1} and "
                         f"{len(g_t)} free met1 tracks (widen w for more)")
    gate_strap = {g: f"{g}.gate" if g == source else g for g in gates}
    # strap -> (track kind, index, net)
    slot = {source: ("sd", 0, source), **{d: ("sd", k + 1, d) for k, d in enumerate(drains)},
            **{gate_strap[g]: ("g", k, g) for k, g in enumerate(gates)}}
    rows: dict[int, list] = {}
    for u in every:
        rows.setdefault(site(u)[0], []).append(u)
    on = {r: {s: [] for s in slot} for r in rows}
    for r, row in rows.items():
        for u in row:
            g, d = nets[label(u)]
            p, o = u.ports, on[r]
            o[source] += p.sd[0::2]
            for k, s in enumerate(p.sd[1::2] if d == g else []):
                under = [q for q in p.g if (q.cx - s.cx).value == 0]
                if not under:
                    raise ValueError(f"{u.name}: no gate contact under drain {k}; tied units need gate_dir=RIGHT")
                cell.strap(f"tie{k}.{u.name}", under[0], s, layer="li1", net=d)
            if g == d == source:
                o[source] += p.sd[1::2]
                continue
            o[gate_strap[g]] += p.g
            if d != g:
                o[d] += p.sd[1::2]
    joined = [s for s in slot if sum(bool(o[s]) for o in on.values()) > 1]
    west = every[0].ports.sd[0].cx - 700 * nm
    col = {s: west - join * k for k, s in enumerate(joined)}
    out, ys = {}, {s: [] for s in joined}
    for r, row in rows.items():
        tracks = {"sd": m1_tracks(row[0].ports.sd[0]), "g": m1_tracks(row[0].ports.g[0])[::-1]}
        sfx, here = "" if len(rows) == 1 else f".r{r}", {}
        for s, ports in on[r].items():
            if not ports:
                continue
            kind, k, net = slot[s]
            y = tracks[kind][k]
            here[s] = strap(cell, f"{s}{sfx}", ports, y, net=net, start=col.get(s))
            if s in col:
                stack(cell, f"{s}{sfx}.via1", Point(col[s], y))
                ys[s].append(y)
        if f"{source}.gate" in here:
            _jumper(cell, f"{source}.jumper{sfx}", here[source], here[f"{source}.gate"], source)
        out.update({slot[s][2]: m for s, m in here.items() if s == slot[s][2]})
    for s in joined:
        out[s] = cell.route(f"{s}.m2", at=Point(col[s], ys[s][0]), legs=[S(ys[s][-1])], layer="met2",
                            width=400 * nm, net=s)
    return out


def _jumper(cell, name, src, gate, net):
    """met1 west of both straps' starts, joining the gate strap (below) to the source strap."""
    h = M1_LINE // 2 * nm
    x = src.start.x - h - 600 * nm
    ys, yg = src.start.y, gate.start.y
    cell.box(f"{name}.0", Span(x, src.start.x - h), Span(ys - h, ys + h), layer="met1", net=net)
    cell.box(f"{name}.1", Span(x, gate.start.x - h), Span(yg - h, yg + h), layer="met1", net=net)
    cell.box(f"{name}.2", Span(x, x + M1_LINE * nm), Span(yg - h, ys + h), layer="met1", net=net)


# ------------------------------------------------------------------ MIM

def lane_gap(rows) -> tuple:
    """`unit_array` gap for `route_plates`: per column one met2 lane per row at a 0.7 µm pitch
    past 0.4 µm clearance (0.8 µm + 0.7 µm per extra row), never under the 1.2 µm bottom-plate
    spacing (capm.2b, which drc(fast) does not check); 1.2 µm row gap."""
    return (max(1200, 800 + 700 * (len(rows) - 1)) * nm, 1200 * nm)


def route_plates(cell, units: dict[str, list], *, top: str = "top", lane=300 * nm, lane_pitch=700 * nm,
                 bus=400 * nm, bus_pitch=800 * nm, clear=400 * nm) -> tuple:
    """A common top plate and one bottom-plate net per label for a MIM unit array.

    Top plate: a met4 strap through each row's plate centres and one down the
    first column. Bottom plates: a via2 stack into each unit's met3 tab, then
    a met2 lane E into the column gap and S past the array (row r's lane
    nearest the tab is the lowest row's, so no jog crosses a lane), and a met1
    bus per label below the array with a via1 stack where a lane meets its own
    bus. Returns (top met4 Route, {label: met1 bus Route})."""
    every = sorted((u for us in units.values() for u in us), key=site)
    rows = sorted({site(u)[0] for u in every})
    by_row = {r: [u for u in every if site(u)[0] == r] for r in rows}
    for r, us in by_row.items():
        if len(us) > 1:
            cell.route(f"{top}.row{r}", at=us[0].ports.p.center, legs=[E(us[-1].ports.p.cx)],
                       layer="met4", width=1000 * nm, net=top)
    first = [us[0] for us in by_row.values()]
    spine = cell.route(f"{top}.m4", at=first[0].ports.p.center, legs=[S(first[-1].ports.p.cy)],
                       layer="met4", width=1000 * nm, net=top)
    floor = by_row[rows[-1]][0].ports.n.bottom
    labels = sorted(units)
    bus_y = {l: floor - clear - lane - bus_pitch * k for k, l in enumerate(labels)}
    lanes: dict[str, list] = {l: [] for l in labels}
    for u in sorted(every, key=lambda u: (site(u)[1], -site(u)[0])):  # lanes left to right
        r, n = rows.index(site(u)[0]), u.ports.n
        x = n.right + clear + lane_pitch * (len(rows) - 1 - r)
        stack(cell, f"v2.{u.name}", n.center, "met2", "met3")
        cell.route(f"lane.{u.name}", at=n.center, legs=[E(x), S(bus_y[label(u)])], layer="met2", width=lane,
                   net=f"b{label(u)}")
        stack(cell, f"v1.{u.name}", Point(x, bus_y[label(u)]))
        lanes[label(u)].append(x)
    buses = {}
    for l, xs in lanes.items():
        buses[l] = cell.route(f"b{l}.m1", at=Point(xs[0], bus_y[l]), legs=[E(xs[-1]) if len(xs) > 1 else E(bus)],
                              layer="met1", width=bus, net=f"b{l}")
    return spine, buses


# ---------------------------------------------------------------- rings

LICON, LICON_ENCL, LI_ENCL, SDM = 170, 120, 80, 125   # licon.1, licon.7, li.5, psd.5a / nsd.5a
TAP_W = LICON + 2 * LICON_ENCL    # 410: one licon plus licon.7 each side
NW_ENCL = 215                     # n-well past an n-tap: >= diff/tap.10 (180), and 410 + 2 * 215 = nwell.1 (840)


P_IN_NWELL = "p_in_nwell"
PDIFF_NWELL = 180                 # diff/tap.8: n-well past a p-diffusion
# SkyWater PDK docs, rules/assumptions.rst Table 3b (junction depths): "Baseline: N-Well" 1.1 µm
# (NWVDIM); P-Well 0.75 µm. Hastings 3e §14.2.3-14.2.4: a minority-carrier ring ideally as wide.
NWELL_DEPTH = 1100


def tap_ring(cell, name: str, around: Rect, *, clearance, net: str = "VSS", n: bool = False, width=TAP_W * nm,
             kind: str = ""):
    """A contacted tap guard ring `clearance` outside `around` (a placed rectangle, grown 5 nm
    right/top where its centre would fall on a half DBU): tap `width` wide (TAP_W, one licon
    row, by default; a wider ring gets as many rows as fit), its implant SDM past it each side,
    licons in each side, li1 over the licons (li.5 each side). A p-tap in psdm, or with `n` an
    n-tap in nsdm inside its own n-well ring NW_ENCL past the tap. `kind=P_IN_NWELL` is the
    CMOS hole-collecting ring (Hastings 3e §14.2.4 Fig 14.13): a P+ diffusion ring (diff in
    psdm: a p-tap is illegal in n-well, diff/tap.11) inside one solid n-well PDIFF_NWELL past
    it, which also covers whatever `around` holds. Returns the li1 ring (`Ring`, `.S/.N/.W/.E`)."""
    around = Rect(around.l, around.b, around.r + (around.l + around.r) % (2 * G),
                  around.t + (around.b + around.t) % (2 * G))
    hcgr = kind == P_IN_NWELL
    if kind not in ("", P_IN_NWELL) or (hcgr and n):
        raise ValueError(f"tap_ring {name}: kind '' or {P_IN_NWELL!r} (not with n)")
    w = width.int()
    tap = cell.ring(f"{name}.tap", around=around, clearance=clearance, width=width, layer="diff" if hcgr else "tap",
                    net=net)
    sdm = "nsdm" if n else "psdm"
    cell.ring(f"{name}.{sdm}", around=around, clearance=clearance - SDM * nm, width=(w + 2 * SDM) * nm, layer=sdm)
    if n:
        cell.ring(f"{name}.nwell", around=around, clearance=clearance - NW_ENCL * nm, width=(w + 2 * NW_ENCL) * nm,
                  layer="nwell", net=net)
    if hcgr:
        cell.draw(Shape("nwell", around.expand(clearance + (w + PDIFF_NWELL) * nm), name=f"{name}.nwell"))
    li = cell.ring(f"{name}.li", around=around, clearance=clearance + (LICON_ENCL - LI_ENCL) * nm,
                   width=(w - 2 * (LICON_ENCL - LI_ENCL)) * nm, layer="li1", net=net)
    for side in tap.members:
        cell.vias(f"{side.name}.licon", bottom=side, top=side, cut=LICON * nm, space=LICON * nm,
                  enclosure=LICON_ENCL * nm, layer="licon1", net=net)
    return li


# ------------------------------------------------------------ reference

def reference(pdk, ports, devices):
    """A SpiceRack circuit holding `.subckt top <ports>`: `devices` are
    (device, nets, params, count) rows, one instance per unit. None without a PDK."""
    if pdk is None:
        return None
    import sprack
    c = sprack.Circuit("top", pdk=pdk)
    with c.subckt("top", *ports) as s:
        k = 0
        for dev, nets, params, count in devices:
            for _ in range(count):
                getattr(s, dev)(f"X{k}", *nets, **params)
                k += 1
    return c


def mos(w: float = 1.0, nf: int = 1) -> dict:
    """Reference parameters of a SKY130 1.8 V MOS: w (µm, all fingers), l = 0.15 µm, nf."""
    return dict(w=w, l=0.15, nf=nf)


def pair_reference(pdk, rows, *, bulk="b", dev=NFET, w=1.0, extra=()):
    """A common-source pair on ("da", "db", "ga", "gb", "s", bulk, *extra): one device per unit
    of `rows`, A on (da, ga), B on (db, gb), a dummy D with every terminal on s."""
    n = "".join(rows).count
    return reference(pdk, ("da", "db", "ga", "gb", "s", bulk, *extra), [
        (dev, ("da", "ga", "s", bulk), mos(w), n("A")),
        (dev, ("db", "gb", "s", bulk), mos(w), n("B")),
        (dev, ("s", "s", "s", bulk), mos(w), n("D"))])


def pins_only(*ports: str) -> str:
    """A reference with ports and no devices: Netgen compares the pin lists."""
    return f".subckt top {' '.join(ports)}\n.ends top\n"


# ---------------------------------------------------------------- tools

@functools.cache
def sky130a():
    """SpiceRack's sky130A (devices, models, reference netlists), or None: geometric predicates only."""
    try:
        import sprack
        return sprack.PDK("sky130A")
    except Exception:  # noqa: BLE001 - any missing piece of the PDK
        return None


@functools.cache
def sky130a_layout():
    """LayoutRack's sky130A (decks and rc files, what `rla.verify` takes; its Netgen deck
    present), or None."""
    try:
        import layoutrack
        p = layoutrack.pdk("sky130A")
        p.deck("lvs", "netgen")
        return p
    except Exception:  # noqa: BLE001 - any missing piece of the PDK
        return None


def with_tools():
    """LayoutRack's sky130A, for `rla.verify` jobs, when SpiceRack's sky130A is there for the
    references and Magic and Netgen are on PATH; else None."""
    p = sky130a_layout()
    return p if p is not None and sky130a() is not None and V.available() else None


def scratch(tag: str) -> str:
    return tempfile.mkdtemp(prefix=f"rla-real-{tag}-")


def run(*jobs) -> dict:
    """Run `rla.verify` jobs in order; the last one's results."""
    for j in jobs:
        V.run(j)
    return V.results(jobs[-1])


def drc(cell, pdk, *, style: str = "drc(fast)", pins=None) -> tuple[dict, str]:
    """Magic DRC of `cell` in deck `style` (rla.verify.drc_job): (results, Magic's log)."""
    job = V.drc_job(cell, pdk, scratch("drc"), top="top", pins=pins, style=style)
    out = run(job)
    with open(job.outputs[-1], encoding="utf-8") as f:
        return out, f.read()


def lvs_report(cell, ref) -> str:
    """Netgen's report for `cell` against `ref` (rla.verify.lvs_job), to read why it mismatches."""
    extract, compare = V.lvs_job(cell, ref, with_tools(), scratch("lvs"), top="top")
    V.run(extract)
    V.run(compare)
    with open(compare.outputs[0], encoding="utf-8") as f:
        return f.read()


def property_errors(report: str) -> dict[str, list[tuple[float, float]]]:
    """property -> [(layout, reference)] from Netgen's property-error lines."""
    out: dict[str, list] = {}
    for m in re.finditer(r"^ (\w+) circuit1: ([\d.e+-]+)\s+circuit2: ([\d.e+-]+)", report, re.M):
        out.setdefault(m.group(1), []).append((float(m.group(2)), float(m.group(3))))
    return out


# ------------------------------------------------------------- geometry

def rects(rows, layer: str) -> list[Rect]:
    """The rectangles of `rows` (or of a cell, flattened) on `layer`."""
    rows = flatten(rows) if hasattr(rows, "insts") else rows
    return [Rect(*r["box"]) for r in rows if r["layer"] == layer and r["kind"] == "rect"]


def bound(boxes) -> Rect:
    """The bounding box of `boxes` (Rects)."""
    return Rect(min(b.l for b in boxes), min(b.b for b in boxes), max(b.r for b in boxes), max(b.t for b in boxes))


def overlap(a: Rect, b: Rect) -> Rect | None:
    """`a` ∩ `b` when it has area, else None."""
    l, b_, r, t = max(a.l, b.l), max(a.b, b.b), min(a.r, b.r), min(a.t, b.t)
    return Rect(l, b_, r, t) if l < r and b_ < t else None


def centre(r: Rect) -> tuple[F, F]:
    return F(r.l + r.r, 2), F(r.b + r.t, 2)


def device_centres(u, layers=GATE, t=None) -> list[tuple[F, F]]:
    """Exact centres of instance `u`'s device areas, the overlaps of one rectangle from each of
    `layers` (MOS: GATE, its channels; MIM: ("capm",), its plate), through transform `t`
    (default: `u`'s own, into the cell that holds it)."""
    rows = flatten(u.cell)
    pieces = rects(rows, layers[0])
    for layer in layers[1:]:
        pieces = [o for a in pieces for b in rects(rows, layer) if (o := overlap(a, b))]
    t = t or u.transformation
    return [t.apply(*centre(p)) for p in pieces]


def find(cell, path):
    """The instance at `path` (names, top down) and its transform to the top frame."""
    t, c = Transform(), cell
    for name in path:
        u = next(i for i in c.insts if i.name == name)
        t, c = u.transformation.then(t), u.cell
    return u, t


def drawn(cell, *path, layer=None) -> list[tuple[str, Rect]]:
    """The (layer, box) rows of the instance at `path`, in the top frame, as drawn."""
    u, t = find(cell, path)
    return [(q["layer"], Rect(*q["box"]).transformed(t)) for q in flatten(u.cell)
            if q["kind"] == "rect" and (layer is None or q["layer"] == layer)]


# ----------------------------------------------------------- predicates

def check(name: str, expected, actual, detail: str = "") -> dict:
    return {"name": name, "expected": expected, "actual": actual, "passed": expected == actual, "detail": detail}


def centres(cell, layers) -> dict[str, list[tuple[F, F]]]:
    """label -> exact centre of each unit's device area in the top frame (`device_centres`,
    averaged over a unit's pieces)."""
    out: dict[str, list] = {}
    for u in cell.insts:
        if not u.name.startswith(UNIT + "."):
            continue
        pts = device_centres(u, layers)
        if not pts:
            raise ValueError(f"{u.name}: no {'∩'.join(layers)} area")
        out.setdefault(label(u), []).append((sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts)))
    return out


def moments(pts, origin, order: int) -> dict[tuple[int, int], F]:
    """Normalised moments (mean of dx^i dy^j, i + j <= order) about `origin` (the atlas's)."""
    x0, y0 = origin
    return {(i, j): sum((x - x0) ** i * (y - y0) ** j for x, y in pts) / len(pts)
            for i in range(order + 1) for j in range(order + 1 - i)}


def count_check(cell, layers, expected: dict) -> dict:
    got = {k: len(v) for k, v in sorted(centres(cell, layers).items())}
    return check("unit counts", expected, got)


def moments_check(cell, layers, labels, order: int, expected: bool) -> dict:
    """Do `labels` have equal normalised moments through `order`, about the centre of all unit
    centres? Measured on the drawn device areas."""
    c = centres(cell, layers)
    return points_moments_check({l: c[l] for l in labels}, order, expected)


def points_moments_check(pts: dict[str, list], order: int, expected: bool) -> dict:
    """`moments_check` on label -> exact points."""
    every = [p for ps in pts.values() for p in ps]
    xs, ys = [x for x, _ in every], [y for _, y in every]
    origin = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    m = {l: moments(ps, origin, order) for l, ps in pts.items()}
    first = next(iter(m.values()))
    top = {l: {f"{i}{j}": str(v) for (i, j), v in mm.items() if i + j == order} for l, mm in m.items()}
    what = "first" if order == 1 else "second" if order == 2 else f"order-{order}"
    return check(f"{what} moments equal ({', '.join(pts)})", expected, all(v == first for v in m.values()),
                 f"nm^{order}: {top}")


def alternation_check(cell, layers) -> dict:
    """Along each row of drawn device centres (left to right), no two neighbours share a
    label, dummies (D) aside (the atlas's `alternation`)."""
    rows: dict = {}
    for l, pts in centres(cell, layers).items():
        for x, y in pts:
            rows.setdefault(y, []).append((x, l))
    seqs = ["".join(l for _, l in sorted(r) if l != "D") for _, r in sorted(rows.items(), reverse=True)]
    ok = all(a != b for q in seqs for a, b in zip(q, q[1:]))
    return check("labels alternate along x in every row", True, ok, f"rows top to bottom: {seqs}")


def border_check(cell, layers, dummy: str = "D") -> dict:
    """Every site on the outer ring of the drawn unit grid holds a `dummy` unit, and no
    `dummy` is inside it (the atlas's `array_border`)."""
    pts = {p: l for l, ps in centres(cell, layers).items() for p in ps}
    xs, ys = sorted({x for x, _ in pts}), sorted({y for _, y in pts})
    ring = [(x, y) for x in xs for y in ys if x in (xs[0], xs[-1]) or y in (ys[0], ys[-1])]
    edge = {pts.get(p, "(empty)") for p in ring}
    inside = sum(l == dummy for l in pts.values()) - len(ring)
    return check(f"dummy border complete, no {dummy} inside", True, edge == {dummy} and inside == 0,
                 f"{len(ring)} border sites of a {len(xs)}×{len(ys)} grid hold {sorted(edge)}; "
                 f"{inside} {dummy} inside")


def mirror_check(cell, a, b, *, x=None, y=None, what="") -> dict:
    """Is everything drawn in instance `b` (a path, top down) the mirror image of everything
    drawn in `a`, about the vertical line at `x` or the horizontal line at `y` (2x, 2y whole)?"""
    def key(rows):
        return sorted((l, r.l, r.b, r.r, r.t) for l, r in rows)
    ra, rb = drawn(cell, *a), drawn(cell, *b)
    if x is not None:
        image = [(l, Rect(int(2 * x - r.r), r.b, int(2 * x - r.l), r.t)) for l, r in ra]
    else:
        image = [(l, Rect(r.l, int(2 * y - r.t), r.r, int(2 * y - r.b))) for l, r in ra]
    return check(f"{what or b[-1]} is the mirror image of {a[-1]}", True, key(image) == key(rb),
                 f"{len(rb)} shapes, axis {'x' if x is not None else 'y'} = {x if x is not None else y} nm")


def components(cell_or_rows):
    """(rows, rla.connect result, shape name -> component index) over the flat rows plus ports."""
    rows = connect.rows_of(cell_or_rows)
    out = connect.extract(rows)
    of = {n: k for k, c in enumerate(out["components"]) for n in c["shapes"]}
    return rows, out, of


def component_of(rows, of, s) -> int | None:
    """The component holding the drawn row identical to Shape `s` (layer and geometry)."""
    want = s.row()
    keys = ("kind", "box", "points", "width")
    for r in rows:
        if r["layer"] == s.layer and all(r.get(k) == want.get(k) for k in keys):
            return of.get(r["name"])
    return None


def joined_check(cell, name: str, shapes: list, expected: bool = True) -> dict:
    """Are all `shapes` (device ports in the top frame) one component (rla.connect)?"""
    rows, _, of = components(cell)
    got = [component_of(rows, of, s) for s in shapes]
    return check(name, expected, None not in got and len(set(got)) == 1, f"components {got}")


def nets_of(cell, names) -> dict[str, list[str]]:
    """Shape name -> the nets (labels) of the component holding it, [] for none."""
    _, out, of = components(cell)
    return {n: out["components"][of[n]]["nets"] if n in of else [] for n in names}


def component_nets(cell, shapes) -> list[str]:
    """Nets of the components holding any of `shapes` (Shapes or names), '(split)' added
    unless that is exactly one component."""
    names = {s if isinstance(s, str) else s.name for s in shapes}
    _, out, of = components(cell)
    ks = {of[n] for n in names if n in of}
    nets = sorted({n for k in ks for n in out["components"][k]["nets"]})
    return nets if len(ks) == 1 else nets + ["(split)"]


def ring_checks(cell, ring, devices: list) -> list[dict]:
    """A guard ring on real geometry: its tap is one closed polygon with one hole (rla.region),
    every device's diffusion lies in that hole, and the ring is one component carrying only
    `ring`'s net (rla.connect, through the licon cuts and every wire tied to it)."""
    tap = [s for s in cell.shapes if s.name.startswith(ring + ".tap.")]
    union = region.native("union", tap)["polygons"]
    closed = len(union) == 1 and len(union[0]) == 2
    diffs = [r for r in flatten(cell) if r["layer"] == "diff" and not r["name"].startswith(ring + ".")]  # a P+ ring's own
    outside = region.area(region.subtract(diffs, [Polygon(union[0][1])])) if closed else None
    li = [s for s in cell.shapes if s.name.startswith(ring + ".li.")]
    return [check("ring closed: one tap polygon with one hole", True, closed),
            check(f"devices inside the ring ({len(devices)} units)", 0, outside, "diffusion area outside the hole, nm²"),
            check("ring is one component on one net", [tap[0].net], component_nets(cell, tap + li))]


# --------------------------------------------------------------- expect

def meets(expect: dict, drc: dict, lvs: dict) -> bool:
    """Do `rla.verify` results meet an entry's `expect`? DRC "clean" is no
    marker; {"fails": ids} is exactly those rule ids failing. LVS "match" is a
    unique match; {"mismatch": why} is no match."""
    want_drc, want_lvs = expect["drc"], expect["lvs"]
    drc_ok = drc["count"] == 0 if want_drc == "clean" else drc["count"] > 0 and set(drc["by_rule"]) == set(want_drc["fails"])
    lvs_ok = lvs["match"] if want_lvs == "match" else not lvs["match"]
    return drc_ok and lvs_ok
