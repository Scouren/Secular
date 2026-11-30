"""Placement, strapping and guard-ring helpers for SKY130 MOS unit arrays, shared by `rla.generators`
and the `examples/*/real.py` circuits (re-exported by `examples/real_common.py`).

    units = unit_array(cell, NmosTile(1*um, 1, RIGHT), ["ABBA"], gap=UNIT_GAP, centroid=True)
    m1 = strap_mos(cell, units, {"A": ("ga", "da"), "B": ("gb", "db")})
    ring = tap_ring(cell, "tap", cell.bbox, clearance=500*nm, net="b")

A unit is an instance named `unit.<label>.<row>.<col>`.
"""
from __future__ import annotations

from fractions import Fraction as F

from . import Bundle, Point, Rect, Shape, Span, affine, flatten, nm, vec
from .route import E, S, ViaSpec
from .sky130 import LI_END, M1_LINE, M1_SPACE, SKY130, PtapTile, ViaStack, cut

UNIT = "unit"
UNIT_GAP = (270 * nm, 0 * nm)     # x: diff/tap.3 between unit diffusions, plus the tiles' own 260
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
    - (g, source): drain on the source strap too, source and drain shorted (a MOS capacitor);
    - (source, d): gate on its own source: the gate strap is on `source`, and a met1 jumper
      west of the row joins it to the source strap (the gate track is below the source's).
    A net in several rows runs west to its own met2 column (`join` apart), a via1 per row.
    Returns net -> `Route` (`.shape` after `cell.solve()`): a joined net's met2 column,
    else its met1 strap."""
    every = sorted((u for us in units.values() for u in us), key=site)
    live = [n for n in nets.values() if n != (source, source)]
    gates = list(dict.fromkeys(g for g, _ in live))
    drains = [d for d in dict.fromkeys(d for _, d in live) if d not in gates and d != source]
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


RING = 500 * nm                   # tap ring clearance around the array


def even_straps(cell) -> None:
    """Run every horizontal met1 strap (a route) across the full width of the units it lies
    over, so each unit section has the same metal over its gate (H rule 17: identical metal
    over every section at minimal class). Call after `cell.solve()`."""
    units = [u.bbox for u in cell.insts if u.name.startswith(UNIT + ".")]
    for k, r in enumerate([r for r in flatten(cell) if r["layer"] == "met1" and r["kind"] == "path"]):
        (x0, y0), (x1, y1) = r["points"][0], r["points"][-1]
        h = r["width"] // 2
        row = [b for b in units if b.b < y0 + h and y0 - h < b.t]
        if y0 != y1 or len(r["points"]) != 2 or not row:
            continue
        cell.draw(Shape("met1", Rect(min(b.l for b in row), y0 - h, max(b.r for b in row), y0 + h),
                        net=r.get("net"), name=f"even.{k}"))


def finish(cell, m1: dict, *, net: str = "b", n: bool = False, even: bool = True, fill: bool = False):
    """Solve, run the met1 straps across their rows (`even_straps`, unless not `even`), and ring everything drawn
    in a contacted tap ring on `net` (a p-tap, or with `n` an n-tap in its own n-well): the
    bulk, which keeps every diffusion within LU.2/LU.3 reach (`fill`: see `bulk_ring`). Returns the
    Bundle of the `m1` routes' shapes plus `net` on the ring."""
    cell.solve()
    if even:
        even_straps(cell)
    return Bundle(**{k: r.shape for k, r in m1.items()}, **{net: bulk_ring(cell, net=net, n=n, fill=fill)})


def bulk_ring(cell, *, net: str = "b", n: bool = False, fill: bool = False):
    """Solve, then a contacted tap ring (p-tap, or with `n` an n-tap in its own n-well) RING
    outside everything drawn: its south li1, the shape to pin the bulk `net` on (a bulk pinned
    on a well shape would let a tap-less layout pass LVS). With `n` and `fill`, one solid n-well
    also covers everything inside the ring, so the units' own wells and the ring's join (a
    p-diffusion row's wells end 180 nm past it, the ring's well starts RING - NW_ENCL out)."""
    cell.solve()
    ring = tap_ring(cell, "tap", cell.bbox, clearance=RING, net=net, n=n)
    if n and fill:
        cell.draw(Shape("nwell", cell.bbox.expand(NW_ENCL * nm), net=net, name="tap.fill"))
    cell.solve()
    return ring.S.member


# ------------------------------------------------------------ reference

def reference(pdk, ports, devices, name: str = "top"):
    """A SpiceRack circuit holding `.subckt <name> <ports>`: `devices` are
    (device, nets, params, count) rows, one instance per unit. None without a PDK."""
    if pdk is None:
        return None
    import sprack
    c = sprack.Circuit(name, pdk=pdk)
    with c.subckt(name, *ports) as s:
        k = 0
        for dev, nets, params, count in devices:
            for _ in range(count):
                getattr(s, dev)(f"X{k}", *nets, **params)
                k += 1
    return c
