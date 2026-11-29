"""Routing on real SKY130: nets between real device terminals, written with the
relational route templates (`cell.route`, `mirror`, `shield`, `meander`,
`star`, `htree`, `comb`, `bus`, `ring`, `mesh`, `via`) and solved with the
placement in one `cell.solve()`.

    cell = lib.layout(Symmetric())            # diff pair + PMOS load, drains joined by a mirrored met1 pair

Predicates are measured on what was drawn: route centrelines (`Route.shapes`),
`rla.check` (spacing, signature, star_only, shield_cover, em_width) on the
flat rows, `rla.connect` components through the cuts (`joined_check`). Wires,
cuts and via stacks are real_common's (`wire`, `cuts`, `stack`, WIDTH).
"""
import os
import re
from fractions import Fraction as F

from rla import (Bundle, In, InOut, Io, Length, Out, Point, Rect, Shape, Span, block, check, connect, flatten, layout,
                 mid, nm, region, um, vec)
from rla import verify as V
from rla.route import E, N, S, U, W, Tracks, Via, meander
from rla.sky130 import LEFT, RIGHT, SKY130, NmosTile, NtapTile, PmosTile, PtapTile

from inverter.sky130 import Inverter
from real_common import (CLEAN, MCON, NFET, ORDER, PFET, SPEC, V1, V2, V3, WIDTH, bound, check as pred, component_of,
                         components, cuts, device_centres, joined_check, m1_tracks, mos, reference, scratch, stack,
                         strap, vss_tap, wire, with_tools)

INV = Inverter(nw=1200 * nm, pw=2400 * nm)           # examples/inverter: upstream's test sizes


# ---------------------------------------------------------------- helpers

def vertices(r) -> list:
    """The drawn centreline of a route: every vertex of its Path shapes, in order."""
    out = []
    for s in r.shapes:
        out += [p for p in s.geom.points if not out or out[-1] != p]
    return out


def path_length(r) -> int:
    """Centreline length (nm) of the drawn route."""
    pts = vertices(r)
    return sum(abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in zip(pts, pts[1:]))


# ------------------------------------------------- diff pair + PMOS load

DIFF_IO = Io(outa=InOut, outb=InOut, ga=In, gb=In, s=InOut, vb=In, vdd=InOut, vnw=InOut, sub=InOut)


# Hastings 3e Tab 13.4 rule 2 (pair: W·L = 8.1 µm² >= 5.8) and Tab 13.5 rule 3 (load: L >= 8.1 µm)
PAIR_L = 8100 * nm


def diff_load(cell, gap=500 * nm, ptap=True):
    """An NMOS pair (one NmosTile, nf = 2, gate_dir LEFT: drains sd[0]/sd[2], common source sd[1],
    a gate contact each) under a PMOS load (one PmosTile, nf = 2, RIGHT: one common gate), both
    at L = PAIR_L, `gap` between the tiles, and their bulk taps (`bulk_taps`). Returns (nmos, pmos);
    the pair's axis is the middle s/d track."""
    n = cell.generate(NmosTile(1 * um, 2, LEFT, PAIR_L), "pair")
    p = cell.generate(PmosTile(1 * um, 2, RIGHT, PAIR_L), "load")
    p.align_mut("above", p.bbox, n.bbox, gap)
    bulk_taps(cell, n if ptap else None, p)
    return n, p


def bulk_taps(cell, n=None, p=None):
    """Contacted bulk taps beside MOS tiles, level with them: a PtapTile(1, 1) 270 nm (diff/tap.3)
    left of NMOS `n` ("ptap"), an NtapTile(1, 1) ("ntap") whose well, its bbox, abuts PMOS `p`'s
    left edge, so it overlaps p's well (50 nm past p's bbox), the tap 345 nm from p's diffusion.
    A bulk pin goes on a tap's li1, not a well."""
    out = []
    for u, blk, name, space in ((n, PtapTile(1, 1), "ptap", 270), (p, NtapTile(1, 1), "ntap", 0)):
        if u is not None:
            t = cell.generate(blk, name).free()
            cell.require(t.right == u.left - space * nm, t.cy == u.cy)
            out.append(t)
    return out


def diff_load_ports(cell, n, p, outa, outb, bulk=None):
    """The pins; the bulks on the taps' li1: `sub` on "ptap", `vnw` on "ntap", unless another tap
    gives the NMOS bulk (`bulk=("VSS", shape)`)."""
    io, lo = n.io, p.io
    name, shape = bulk or ("sub", cell["ptap"].io.vnb)
    return Bundle(outa=outa, outb=outb, ga=io.g[0], gb=io.g[1], s=io.sd[1], vb=lo.g[0], vdd=lo.sd[1],
                  vnw=cell["ntap"].io.vpb, **{name: shape})


def drain_straps(cell, n, p):
    """li1 straps from each pair drain up to its load drain (the columns line up)."""
    for k in (0, 2):
        cell.strap(f"drain{k}", n.ports.sd[k], p.ports.sd[k], layer="li1")


def diff_load_reference(pdk, sub="sub"):
    pair = dict(w=1.0, l=PAIR_L.int() / 1000, nf=1)
    return reference(pdk, ("outa", "outb", "ga", "gb", "s", "vb", "vdd", "vnw", sub), [
        (NFET, ("outa", "ga", "s", sub), pair, 1),
        (NFET, ("outb", "gb", "s", sub), pair, 1),
        (PFET, ("outa", "vb", "vdd", "vnw"), pair, 1),
        (PFET, ("outb", "vb", "vdd", "vnw"), pair, 1)])


# ------------------------------------------------------------ manhattan

@block(io=Io(vdd=InOut, vss=InOut, din=In, out=Out, ld=InOut, ls=InOut))
class Manhattan:
    """An inverter driving the gate of a load NMOS through one L-shaped met1 route."""
    rise: Length = 2 * um      # load gate above the inverter output's centre


@layout(Manhattan, SKY130)
def manhattan_layout(self: Manhattan, cell):
    inv = cell.generate(INV, "inv")
    load = cell.generate(NmosTile(1 * um, 1, RIGHT), "load").free()
    dout, g = inv.ports.dout, load.ports.g[0]
    cell.require(load.left == inv.right + 2 * um, g.cy == dout.cy + self.rise)
    cuts(cell, "a", dout.center, "li1", "met1")
    cuts(cell, "b", g.center, "li1", "met1")
    r = wire(cell, "out", dout.center, [E(g.cx), N(g.cy)], "met1", "out")
    cell.solve()
    io, lo = inv.io, load.io
    return Bundle(vdd=io.vdd, vss=io.vss, din=io.din, out=io.dout, ld=lo.sd[1], ls=lo.sd[0]), r


def inverter_rows(ins="din", out="out", vdd="vdd", vss="vss"):
    return [(NFET, (out, ins, vss, vss), mos(1.2), 1),
            (PFET, (out, ins, vdd, vdd), mos(2.4), 1)]


def manhattan_route(lib, pdk):
    ref = reference(pdk, ("vdd", "vss", "din", "out", "ld", "ls"), inverter_rows() + [
        (NFET, ("ld", "out", "ls", "vss"), mos(), 1)])
    return lib.layout(Manhattan()), ref, None


def manhattan_route_predicates(cell):
    r = cell.data
    pts = vertices(r)
    manhattan = all(a[0] == b[0] or a[1] == b[1] for a, b in zip(pts, pts[1:]))
    inv, load = cell["inv"], cell["load"]
    return [pred("route is Manhattan (axis-parallel legs)", True, manhattan, f"vertices {pts}"),
            pred("legs", 2, len(pts) - 1),
            joined_check(cell, "inverter output reaches the load gate", [inv.io.dout, load.io.g[0]])]


# ------------------------------------------------------------- symmetric

@block(io=DIFF_IO)
class Symmetric:
    """Diff-pair drains to their PMOS loads: route A on met1 with a jog outward, route B its mirror."""
    jog: Length = 600 * nm


@layout(Symmetric, SKY130)
def symmetric_layout(self: Symmetric, cell):
    n, p = diff_load(cell)
    axis = n.ports.sd[1].cx
    a0, a1 = n.ports.sd[0], p.ports.sd[0]
    for k, port in enumerate((a0, a1, n.ports.sd[2], p.ports.sd[2])):
        cuts(cell, f"c{k}", port.center, "li1", "met1")
    a = wire(cell, "outa", a0.center, [W(a0.cx - self.jog), N(a1.cy), E(a1.cx)], "met1", "outa")
    b = cell.mirror(a, "outb", about=axis, net="outb")
    cell.solve()
    return diff_load_ports(cell, n, p, n.io.sd[0], n.io.sd[2]), (a, b)


def symmetric_routing(lib, pdk):
    return lib.layout(Symmetric()), diff_load_reference(pdk), None


def symmetric_routing_predicates(cell):
    a, b = cell.data
    ch = sorted(device_centres(cell["pair"]))
    axis2 = ch[0][0] + ch[-1][0]                    # 2 · the pair's axis, from its two channels
    image = [(int(axis2 - x), y) for x, y in vertices(a)]
    return [pred("route B is route A mirrored about the pair's channel axis", True, image == vertices(b),
                 f"axis x = {axis2 / 2} nm; A {vertices(a)}; B {vertices(b)}"),
            pred("equal drawn lengths", path_length(a), path_length(b)),
            joined_check(cell, "A drain reaches its load", [cell["pair"].io.sd[0], cell["load"].io.sd[0]]),
            joined_check(cell, "B drain reaches its load", [cell["pair"].io.sd[2], cell["load"].io.sd[2]])]


# --------------------------------------------- outputs as a parallel pair

OUT_Y = (1500 * nm, 2100 * nm)   # pair-frame heights where outa/outb leave their drain straps


@block(io=DIFF_IO)
class Parallel:
    """The pair's outputs as two translated, equal met2 wires at a fixed pitch."""
    run: Length = 4 * um


@layout(Parallel, SKY130)
def parallel_layout(self: Parallel, cell):
    n, p = diff_load(cell)
    drain_straps(cell, n, p)
    routes = []
    for k, (net, y) in enumerate(zip(("outa", "outb"), OUT_Y)):
        at = Point(n.ports.sd[2 * k].cx, n.ports.sd[2 * k].bottom + 155 * nm + y)
        stack(cell, f"{net}.stack", at, "li1", "met2")
        routes.append(wire(cell, net, at, [E(self.run)], "met2", net))
    cell.solve()
    return diff_load_ports(cell, n, p, routes[0].shape, routes[1].shape), tuple(routes)


def differential_parallel(lib, pdk):
    return lib.layout(Parallel()), diff_load_reference(pdk), None


def differential_parallel_predicates(cell):
    a, b = cell.data
    (ya, yb) = vertices(a)[0][1], vertices(b)[0][1]
    res = check.run(cell, [check.signature("outa", "outb"), check.spacing("met2", 140 * nm)])
    return [pred("equal signatures (rla.check: per-layer length, area, vias)", "satisfied", res[0]["status"]),
            pred("parallel: translated copies", True,
                 [(x - vertices(a)[0][0], y - ya) for x, y in vertices(a)] ==
                 [(x - vertices(b)[0][0], y - yb) for x, y in vertices(b)]),
            pred("edge gap between the pair (nm)", 230, yb - ya - a.width),
            pred("met2 spacing (rla.check, 140 nm)", "satisfied", res[1]["status"])]


# ----------------------------------------------------------- length tuning

@block(io=DIFF_IO)
class LengthTuned:
    """Both outputs end at one x; outb starts a drain pitch (17 µm) nearer, so a free-amplitude
    meander on it, beyond the devices, is required to make the two lengths equal."""
    pitch: Length = 800 * nm
    periods: int = 4         # the 16.76 µm drain pitch over 2 x 4 swings: 2095 nm, on the 5 nm grid


@layout(LengthTuned, SKY130)
def length_tuned_layout(self: LengthTuned, cell):
    n, p = diff_load(cell)
    drain_straps(cell, n, p)
    end = n.ports.sd[2].cx + (2 + 2 * self.periods * self.pitch.int() / 1000) * um
    starts = [Point(n.ports.sd[2 * k].cx, n.ports.sd[2 * k].bottom + 155 * nm + y) for k, y in enumerate(OUT_Y)]
    for net, at in zip(("outa", "outb"), starts):
        stack(cell, f"{net}.stack", at, "li1", "met2")
    amp = cell.free("amp", "y", disp=True)
    a = wire(cell, "outa", starts[0], [E(end)], "met2", "outa")
    b = wire(cell, "outb", starts[1], [E(1 * um), *meander(amp, self.periods, self.pitch), E(end)], "met2", "outb")
    cell.require(a.length == b.length)
    cell.solve()
    return diff_load_ports(cell, n, p, a.shapes[0], b.shapes[0]), (a, b)


def route_length_tuning(lib, pdk):
    return lib.layout(LengthTuned()), diff_load_reference(pdk), None


def route_length_tuning_predicates(cell):
    a, b = cell.data
    res = check.run(cell, [check.signature("outa", "outb"), check.spacing("met2", 140 * nm)])
    return [pred("drawn centreline lengths equal (nm)", path_length(a), path_length(b)),
            pred("outb carries the meander: drawn legs (outa, outb)", (1, 1 + 4 * LengthTuned.periods),
                 (len(vertices(a)) - 1, len(vertices(b)) - 1)),
            pred("signatures equal (rla.check: per-layer length, area, vias; corners are not in it)", "satisfied",
                 res[0]["status"]),
            pred("met2 spacing (rla.check, 140 nm)", "satisfied", res[1]["status"])]


# -------------------------------------------------------- topology matching

TOPOLOGY = [E(1 * um), N(800 * nm), E(3 * um)]   # one leg list, both outputs


@block(io=DIFF_IO)
class SameTopology:
    """Both outputs drawn from one leg list: same layer, width, legs and corners."""
    rise: Length = 1400 * nm     # outb's start above outa's: clears outa's jog


@layout(SameTopology, SKY130)
def same_topology_layout(self: SameTopology, cell):
    n, p = diff_load(cell)
    drain_straps(cell, n, p)
    routes = []
    for k, net in enumerate(("outa", "outb")):
        sd = n.ports.sd[2 * k]
        at = Point(sd.cx, sd.bottom + 155 * nm + OUT_Y[0] + self.rise * k)
        stack(cell, f"{net}.stack", at, "li1", "met2")
        routes.append(wire(cell, net, at, TOPOLOGY, "met2", net))
    cell.solve()
    return diff_load_ports(cell, n, p, n.io.sd[0], n.io.sd[2]), tuple(routes)


def route_topology_matching(lib, pdk):
    return lib.layout(SameTopology()), diff_load_reference(pdk), None


def route_topology_matching_predicates(cell):
    a, b = cell.data
    legs = lambda r: [(q[0] - p[0], q[1] - p[1]) for p, q in zip(vertices(r), vertices(r)[1:])]
    res = check.run(cell, [check.signature("outa", "outb"), check.spacing("met2", 140 * nm)])
    return [pred("same legs (drawn displacements)", legs(a), legs(b)),
            pred("equal signatures (rla.check)", "satisfied", res[0]["status"]),
            pred("met2 spacing (rla.check, 140 nm)", "satisfied", res[1]["status"])]


# ------------------------------------------------------ shielded differential

@block(io=Io(outa=InOut, outb=InOut, ga=In, gb=In, s=InOut, vb=In, vdd=InOut, vnw=InOut, VSS=InOut))
class Shielded:
    """The parallel outputs with VSS shields both sides of each (`cell.shield`), joined on the
    left by a met2 bar down to a p-tap: the shields are the pair's bulk, VSS."""
    run: Length = 4 * um
    gap: Length = 200 * nm


@layout(Shielded, SKY130)
def shielded_layout(self: Shielded, cell):
    n, p = diff_load(cell, ptap=False)
    drain_straps(cell, n, p)
    pitch = WIDTH["met2"] * 2 + self.gap           # track to track: wire, gap, shield
    ya = n.ports.sd[0].bottom + 155 * nm + OUT_Y[0]
    routes, shields = [], []
    for k, net in enumerate(("outa", "outb")):
        at = Point(n.ports.sd[2 * k].cx, ya + pitch * 2 * k)
        stack(cell, f"{net}.stack", at, "li1", "met2")
        r = wire(cell, net, at, [E(n.ports.sd[2].cx + self.run)], "met2", net)
        back = (r.start.x - n.ports.sd[0].cx).int() + 1500       # every shield starts 1.5 µm left of outa
        shields += cell.shield(r, f"sh{net}", side="both", gap=self.gap, net="VSS", trim=(-back * nm, 0 * nm))
        routes.append(r)
    tap = cell.generate(PtapTile(1, 1), "tap").free()
    bar_x = shields[0].start.x
    cell.require(tap.cx == bar_x, tap.top == n.ports.sd[0].bottom - 200 * nm)
    stack(cell, "tap.stack", tap.ports.vnb.center, "li1", "met2")
    wire(cell, "VSS.bar", tap.ports.vnb.center, [N(shields[-2].start.y)], "met2", "VSS")
    cell.solve()
    return diff_load_ports(cell, n, p, routes[0].shape, routes[1].shape, ("VSS", tap.io.vnb)), (routes, shields)


def shielded_differential(lib, pdk):
    return lib.layout(Shielded()), diff_load_reference(pdk, "VSS"), None


def shielded_differential_predicates(cell):
    (a, b), _ = cell.data
    res = check.run(cell, [check.shield_cover("outa", "VSS", 200 * nm), check.shield_cover("outb", "VSS", 200 * nm),
                           check.spacing("met2", 140 * nm), check.signature("outa", "outb")])
    rows, out, of = components(cell)
    vss = sorted({k for k, c in enumerate(out["components"]) if "VSS" in c["nets"]})
    return [pred("outa flanked by VSS both sides, 200 nm (rla.check shield_cover)", "satisfied", res[0]["status"],
                 str(res[0].get("measured"))),
            pred("outb flanked by VSS both sides, 200 nm (rla.check shield_cover)", "satisfied", res[1]["status"],
                 str(res[1].get("measured"))),
            pred("met2 spacing (rla.check, 140 nm)", "satisfied", res[2]["status"]),
            pred("shields are one VSS component with the p-tap (rla.connect)", 1, len(vss))]


# ----------------------------------------------------------- obstacle detour

def mos_rails(cell, name, u, nets, width=400 * nm):
    """Short met1 rails over one NmosTile's own tracks (source, drain, gate), an mcon each:
    `nets` = (source, drain, gate). Returns the rail routes."""
    io = u.ports
    out = []
    for k, (port, dy, net) in enumerate(((io.sd[0], 155, nets[0]), (io.sd[1], 695, nets[1]), (io.g[0], 695, nets[2]))):
        at = Point(port.cx, port.bottom + dy * nm)
        cell.via(f"{name}.mcon{k}", at=at, lo="li1", hi="met1", spec=MCON, size=MCON.cut)
        out.append(cell.route(f"{name}.{net}", at=at - vec(200 * nm, 0 * nm), legs=[E(600 * nm)], layer="met1",
                              width=width, net=net))
    return out


@block(io=Io(vdd=InOut, vss=InOut, din=In, out=Out, ld=InOut, ls=InOut, os=InOut, od=InOut, og=In))
class Detour:
    """The inverter-to-load net of manhattan-route with a third NMOS, its met1 rails drawn, on the
    straight line between them: the net goes over it (`U` legs) at a solved clearance."""
    clear: Length = 500 * nm      # obstacle top to the detour's centreline


@layout(Detour, SKY130)
def detour_layout(self: Detour, cell):
    inv = cell.generate(INV, "inv")
    obst = cell.generate(NmosTile(1 * um, 1, RIGHT), "obstacle").free()
    load = cell.generate(NmosTile(1 * um, 1, RIGHT), "load").free()
    dout, g = inv.ports.dout, load.ports.g[0]
    cell.require(obst.left == inv.right + 1500 * nm, obst.ports.sd[1].bottom + 695 * nm == dout.cy,
                 load.left == obst.right + 1500 * nm, g.cy == dout.cy)
    rails = mos_rails(cell, "o", obst, ("os", "od", "og"))
    jog = cell.free("jog", "y")
    cell.require(jog == obst.top + self.clear)
    cuts(cell, "a", dout.center, "li1", "met1")
    cuts(cell, "b", g.center, "li1", "met1")
    r = wire(cell, "out", dout.center, U(g.center, jog, out=N, along=E), "met1", "out")
    cell.solve()
    io, lo = inv.io, load.io
    return (Bundle(vdd=io.vdd, vss=io.vss, din=io.din, out=io.dout, ld=lo.sd[1], ls=lo.sd[0],
                   **{x.net: x.shape for x in rails}), r)


def obstacle_detour(lib, pdk):
    ref = reference(pdk, ("vdd", "vss", "din", "out", "ld", "ls", "os", "od", "og"), inverter_rows() + [
        (NFET, ("od", "og", "os", "vss"), mos(), 1),
        (NFET, ("ld", "out", "ls", "vss"), mos(), 1)])
    return lib.layout(Detour()), ref, None


def obstacle_detour_predicates(cell):
    r = cell.data
    ob = cell["obstacle"].bbox
    pts = vertices(r)
    res = check.run(cell, [check.spacing("met1", 140 * nm)])
    clear = min(y for _, y in pts[1:-1]) - r.width // 2 - ob.t
    direct = abs(pts[-1][0] - pts[0][0]) + abs(pts[-1][1] - pts[0][1])
    return [pred("met1 spacing between nets (rla.check, 140 nm)", "satisfied", res[0]["status"]),
            pred("detour edge clears the obstacle's bbox (nm)", True, clear > 0, f"{clear} nm"),
            pred("detour is longer than the straight line (nm)", True, path_length(r) > direct,
                 f"{path_length(r)} vs {direct}"),
            joined_check(cell, "inverter output reaches the load gate", [cell["inv"].io.dout, cell["load"].io.g[0]])]


# --------------------------------------------------------------- star

@block(io=Io(g=In, d=InOut, vss=InOut))
class StarLeg:
    """One NmosTile(1 µm) with its source strapped in li1 to its own p-tap: source = bulk = VSS."""


@layout(StarLeg, SKY130)
def star_leg_layout(self: StarLeg, cell):
    m = cell.generate(NmosTile(1 * um, 1, RIGHT), "m")
    tap = cell.generate(PtapTile(1, 1), "tap").free()
    src = m.ports.sd[0]
    cell.require(tap.cx == src.cx - 1100 * nm, tap.cy == src.bottom + 695 * nm)
    cell.box("strap", Span(tap.ports.vnb.right, src.left), tap.ports.vnb.vspan(), layer="li1")
    cell.solve()
    return Bundle(g=m.io.g[0], d=m.io.sd[1], vss=tap.io.vnb)


#: Leg orientation so its gate contact faces the root, and that contact's offset from the root.
COMPASS = (("R0", 0, 1), ("MX", 0, -1), ("R270", 1, 0), ("R90", -1, 0))   # N, S, E, W


@block(io=Io(bias=In, d0=InOut, d1=InOut, d2=InOut, d3=InOut, vss=InOut))
class StarBias:
    """A bias node feeding four NMOS gates (N, S, E, W of it), one met1 branch each (`cell.star`)."""
    reach: Length = 2 * um         # root to each gate contact's near edge


@layout(StarBias, SKY130)
def star_bias_layout(self: StarBias, cell):
    leg = cell.lib.layout(StarLeg())
    root = cell.origin
    legs = []
    for k, (orient, dx, dy) in enumerate(COMPASS):
        u = cell.instance(leg, f"leg{k}").orient(orient).free()
        g = u.ports.g
        if dx == 0:
            cell.require(g.cx == root.x, (g.bottom - root.y if dy > 0 else root.y - g.top) == self.reach)
        else:
            cell.require(g.cy == root.y, (g.left - root.x if dx > 0 else root.x - g.right) == self.reach)
        legs.append(u)
    m1 = WIDTH["met1"]
    pad = cell.rect("root", m1, m1, at=root, own="center", layer="met1", net="bias")
    ends = [u.ports.g.center for u in legs]
    for k, e in enumerate(ends):
        cuts(cell, f"g{k}", e, "li1", "met1")
    branches = cell.star("bias", root=root, to=ends, layer="met1", width=m1, net="bias", halo=m1)
    cell.solve()
    return Bundle(bias=pad, **{f"d{k}": u.io.d for k, u in enumerate(legs)}, vss=legs[0].io.vss), (pad, branches)


def star_routing(lib, pdk):
    ref = reference(pdk, ("bias", "d0", "d1", "d2", "d3", "vss"), [
        (NFET, (f"d{k}", "bias", "vss", "vss"), mos(), 1) for k in range(4)])
    return lib.layout(StarBias()), ref, None


def star_routing_predicates(cell):
    pad, branches = cell.data
    b = pad.bbox
    res = check.run(cell, [check.star_only("bias", [b.l, b.b, b.r, b.t], 5 * nm)])   # halo: one grid step
    legs = [cell[f"leg{k}"] for k in range(4)]
    return [pred("bias branches meet only on the root pad, +5 nm (rla.check star_only)", "satisfied", res[0]["status"],
                 str(res[0].get("offenders"))),
            pred("one branch per gate, each from the root", [True] * 4,
                 [vertices(r)[0] == ((b.l + b.r) // 2, (b.b + b.t) // 2) for r in branches]),
            joined_check(cell, "bias reaches all four gates", [u.io.g for u in legs])]


# ------------------------------------------------------------- H-tree

@block(io=Io(clk=In, out0=Out, out1=Out, out2=Out, out3=Out, vdd=InOut, vss=InOut))
class ClockTree:
    """A clock into four inverters (2 x 2) through an H-tree: met2 arms, met3 legs, via2 at the
    junctions; a li1-met3 ViaStack on each input. vdd joins the four n-taps on met1."""
    gx: Length = 3 * um           # column gap
    gy: Length = 3025 * nm        # row gap: both input spacings then halve onto the 5 nm grid


@layout(ClockTree, SKY130)
def clock_tree_layout(self: ClockTree, cell):
    invs = [cell.generate(INV, f"inv{k}") for k in range(4)]   # lt, lb, rt, rb
    for u in invs[1:]:
        u.free()
    lt, lb, rt, rb = invs
    cell.require(lb.left == lt.left, lb.top == lt.bottom - self.gy, rt.bottom == lt.bottom,
                 rt.left == lt.right + self.gx, rb.left == rt.left, rb.bottom == lb.bottom)
    rx, ry = cell.free("root.x", "x"), cell.free("root.y", "y")
    leaves = [u.ports.din.center for u in invs]
    for k, p in enumerate(leaves):
        stack(cell, f"in{k}", p, "li1", "met3")
    tree = cell.htree("clk.", root=Point(rx, ry), leaves=leaves, layers=("met2", "met3"), width=WIDTH["met2"], net="clk",
                       via=V2)
    vdd = [u.ports.vdd.center for u in invs]
    for k, p in enumerate(vdd):
        cuts(cell, f"vdd{k}", p, "li1", "met1")
    wire(cell, "vdd.top", vdd[0], [E(vdd[2].x)], "met1", "vdd")
    wire(cell, "vdd.bot", vdd[1], [E(vdd[3].x)], "met1", "vdd")
    wire(cell, "vdd.spine", vdd[0], [W(lt.left - 800 * nm), S(vdd[1].y), E(vdd[1].x)], "met1", "vdd")
    cell.solve()
    io = [u.io for u in invs]
    return (Bundle(clk=tree["l"].shape, **{f"out{k}": x.dout for k, x in enumerate(io)}, vdd=io[0].vdd,
                   vss=io[0].vss), tree)


def balanced_h_tree(lib, pdk):
    rows = [r for k in range(4) for r in inverter_rows(ins="clk", out=f"out{k}")]
    ref = reference(pdk, ("clk", "out0", "out1", "out2", "out3", "vdd", "vss"), rows)
    return lib.layout(ClockTree()), ref, None


def balanced_h_tree_predicates(cell):
    t = cell.data
    paths = {leaf: path_length(t[side]) + path_length(t[leaf]) for side in "lr" for leaf in (side + "t", side + "b")}
    ends = [vertices(t[k])[-1] for k in ("lt", "lb", "rt", "rb")]
    ins = [cell[f"inv{k}"].io.din.bbox for k in range(4)]
    return [pred("root-to-leaf lengths equal (drawn, nm)", True, len(set(paths.values())) == 1, str(paths)),
            pred("each leaf ends on its inverter input's centre", [True] * 4,
                 [e == ((b.l + b.r) // 2, (b.b + b.t) // 2) for e, b in zip(ends, ins)]),
            joined_check(cell, "clk reaches all four inputs", [cell[f"inv{k}"].io.din for k in range(4)])]


# ------------------------------------------------------------- NMOS rows

ROW_GAP = 270 * nm     # diff/tap.3 between unit diffusions, plus the tiles' own 260 (matching/real.py)
SRC, DRN, GATE = 155, 695, 695   # met1 track centres above an s/d port's / gate port's bottom (nm)


def nmos_row(cell, name, n: int, at: Point) -> list:
    """`n` NmosTile(1 µm, nf = 1) units left to right on one pitch, the first's lower left at `at`
    (may be symbolic): free instances `name0`, `name1`, ..."""
    tile = cell.lib.layout(NmosTile(1 * um, 1, RIGHT))
    pitch = (tile.bbox.r - tile.bbox.l) * nm + ROW_GAP
    us = [cell.instance(tile, f"{name}{i}").free() for i in range(n)]
    for i, u in enumerate(us):
        cell.require(u.ll == at + vec(pitch * i, 0 * nm))
    return us


def rail(cell, name, ports, dy: int, net, to=None):
    """A 400 nm met1 `strap` on the tile track `dy` above the ports' bottom."""
    return strap(cell, name, ports, ports[0].bottom + dy * nm, net=net, to=to, width=400 * nm)


def row_rows(pdk, ports, devices):
    return reference(pdk, ports, [(NFET, nets, mos(), 1) for nets in devices])


def drop(rows, prefix):
    """Rows without the drawn object `prefix` (a route's shapes are `prefix`, `prefix.1`, ...)."""
    return [r for r in rows if r["name"] != prefix and not r["name"].startswith(prefix + ".")]


def joined_in(rows, shapes) -> bool:
    _, _, of = components(rows)
    got = [component_of(rows, of, s) for s in shapes]
    return None not in got and len(set(got)) == 1


# ------------------------------------------------------------- fishbone

@block(io=Io(g=In, d0=InOut, d1=InOut, d2=InOut, d3=InOut, VSS=InOut))
class Fishbone:
    """Four NMOS sources to VSS: a met1 trunk above the row and one branch per source (`cell.comb`),
    the trunk ending on a p-tap (source = bulk = VSS)."""
    above: Length = 600 * nm      # trunk centre above the row's top


@layout(Fishbone, SKY130)
def fishbone_layout(self: Fishbone, cell):
    us = nmos_row(cell, "m", 4, cell.origin)
    g = rail(cell, "g", [u.ports.g[0] for u in us], GATE, "g")
    y = us[0].top + self.above
    tap = vss_tap(cell, "tap", Point(us[-1].right + 1 * um, y))
    trunk = wire(cell, "VSS", Point(us[0].ports.sd[0].cx, y), [E(tap.cx)], "met1", "VSS")
    ends = [Point(u.ports.sd[0].cx, u.ports.sd[0].bottom + DRN * nm) for u in us]
    for k, e in enumerate(ends):
        cuts(cell, f"s{k}", e, "li1", "met1")
    branches = cell.comb("VSSb", trunk=trunk, to=ends)
    cell.solve()
    return Bundle(g=g.shape, **{f"d{k}": u.io.sd[1] for k, u in enumerate(us)}, VSS=tap.io.vnb), (trunk, branches)


def fishbone_routing(lib, pdk):
    ref = row_rows(pdk, ("g", "d0", "d1", "d2", "d3", "VSS"), [(f"d{k}", "g", "VSS", "VSS") for k in range(4)])
    return lib.layout(Fishbone()), ref, None


def fishbone_routing_predicates(cell):
    trunk, branches = cell.data
    ty = vertices(trunk)[0][1]
    bs = [vertices(b) for b in branches]
    xs = [b[0][0] for b in bs]
    us = [cell[f"m{k}"] for k in range(4)]
    return [pred("one branch per source, each perpendicular from the trunk", [True] * 4,
                 [len(b) == 2 and b[0][1] == ty and b[0][0] == b[1][0] for b in bs]),
            pred("branches on one pitch (nm)", 1, len({b - a for a, b in zip(xs, xs[1:])}), str(xs)),
            joined_check(cell, "sources and the p-tap are one VSS net",
                         [u.io.sd[0] for u in us] + [cell["tap"].io.vnb])]


# ----------------------------------------------------------- daisy chain

@block(io=Io(g=In, d0=InOut, d1=InOut, d2=InOut, d3=InOut, s=InOut, sub=InOut))
class Daisy:
    """Four NMOS gates chained: link k is its own met1 route from gate k to gate k + 1."""


@layout(Daisy, SKY130)
def daisy_layout(self: Daisy, cell):
    us = nmos_row(cell, "m", 4, cell.origin)
    bulk_taps(cell, us[0])
    s = rail(cell, "s", [u.ports.sd[0] for u in us], SRC, "s")
    gs = [u.ports.g[0].center for u in us]
    for k, p in enumerate(gs):
        cuts(cell, f"g{k}", p, "li1", "met1")
    links = [wire(cell, f"link{k}", a, [E(b.x)], "met1", "g") for k, (a, b) in enumerate(zip(gs, gs[1:]))]
    cell.solve()
    return (Bundle(g=us[0].io.g[0], **{f"d{k}": u.io.sd[1] for k, u in enumerate(us)}, s=s.shape,
                   sub=cell["ptap"].io.vnb),
            links)


def daisy_chain(lib, pdk):
    ref = row_rows(pdk, ("g", "d0", "d1", "d2", "d3", "s", "sub"), [(f"d{k}", "g", "s", "sub") for k in range(4)])
    return lib.layout(Daisy()), ref, None


def daisy_chain_predicates(cell):
    rows = connect.rows_of(cell)
    gates = [cell[f"m{k}"].io.g[0] for k in range(4)]
    splits = []
    for k in range(3):   # without link k, gates 0..k and k+1..3 stay joined among themselves only
        rest = drop(rows, f"link{k}")
        splits.append(joined_in(rest, gates[:k + 1]) and joined_in(rest, gates[k + 1:])
                      and not joined_in(rest, gates[k:k + 2]))
    return [pred("all four gates on one net (rla.connect)", True, joined_in(rows, gates)),
            pred("a chain: removing link k splits the gates between k and k + 1", [True] * 3, splits)]


# ------------------------------------------------------------ parallel bus

BUS_IO = Io(g=In, o0=InOut, o1=InOut, o2=InOut, o3=InOut, VSS=InOut)


def two_rows(cell, n: int, shift, space):
    """Drivers (row `drv`) above loads (row `ld`), loads `shift` to the right and `space` lower than
    a row height; both rows' sources on met1 rails ending on p-taps (VSS), driver gates on a rail."""
    tile = cell.lib.layout(NmosTile(1 * um, 1, RIGHT)).bbox
    drv = nmos_row(cell, "drv", n, cell.origin)
    ld = nmos_row(cell, "ld", n, cell.origin + vec(shift, -(space + (tile.t - tile.b) * nm)))
    taps = []
    for name, us in (("drv", drv), ("ld", ld)):
        y = us[0].ports.sd[0].bottom + SRC * nm
        x = us[-1].right + 1 * um
        rail(cell, f"{name}.s", [u.ports.sd[0] for u in us], SRC, "VSS", to=x)
        taps.append(vss_tap(cell, f"{name}.tap", Point(x, y)))
    g = rail(cell, "g", [u.ports.g[0] for u in drv], GATE, "g")
    return drv, ld, g, taps


@block(io=BUS_IO)
class Bus:
    """A 4-bit bus: driver k's drain to load k's gate, the horizontal legs on four met2 tracks
    one pitch apart (`cell.bus`), track 0 lowest."""
    pitch: Length = 600 * nm
    shift: Length = 4 * um


@layout(Bus, SKY130)
def bus_layout(self: Bus, cell):
    drv, ld, g, taps = two_rows(cell, 4, self.shift, 4 * self.pitch + 1600 * nm)
    routes = []
    for k, (a, b) in enumerate(zip(drv, ld)):
        d, gi = a.ports.sd[1], b.ports.g[0]
        top, bot = Point(d.cx, d.bottom + DRN * nm), gi.center
        stack(cell, f"d{k}.stack", top, "li1", "met2")
        stack(cell, f"g{k}.stack", bot, "li1", "met2")
        t = cell.free(f"t{k}", "y")
        routes.append(wire(cell, f"b{k}", top, [S(t), E(bot.x), S(bot.y)], "met2", f"b{k}"))
    start = cell.free("bus.y0", "y")
    cell.require(start == ld[0].top + 800 * nm)
    cell.bus(routes, Tracks(start, self.pitch), leg=1)
    cell.solve()
    return Bundle(g=g.shape, **{f"o{k}": u.io.sd[1] for k, u in enumerate(ld)}, VSS=taps[0].io.vnb), routes


def bus_rows(n):
    return [(f"b{k}", "g", "VSS", "VSS") for k in range(n)] + [(f"o{k}", f"b{k}", "VSS", "VSS") for k in range(n)]


def parallel_bus(lib, pdk):
    return lib.layout(Bus()), row_rows(pdk, ("g", "o0", "o1", "o2", "o3", "VSS"), bus_rows(4)), None


def parallel_bus_predicates(cell):
    routes = cell.data
    ys = [vertices(r)[1][1] for r in routes]
    res = check.run(cell, [check.spacing("met2", 140 * nm)])
    rows, out, of = components(cell)
    bits = [{component_of(rows, of, cell[f"drv{k}"].io.sd[1]), component_of(rows, of, cell[f"ld{k}"].io.g[0])}
            for k in range(4)]
    return [pred("track pitch (drawn horizontal legs, nm)", [600] * 3, [b - a for a, b in zip(ys, ys[1:])]),
            pred("met2 spacing between bits (rla.check, 140 nm)", "satisfied", res[0]["status"]),
            pred("bit k joins driver k's drain to load k's gate, four separate nets (rla.connect)", True,
                 all(len(b) == 1 and None not in b for b in bits) and len({min(b) for b in bits}) == 4, str(bits))]


# --------------------------------------------------------------- crossover

@block(io=Io(g=In, o0=InOut, o1=InOut, VSS=InOut))
class Crossover:
    """Driver 0 to load 1 and driver 1 to load 0: b0's horizontal leg is met1 (`Via` legs), b1 is
    met2 throughout and crosses over it with no via."""
    shift: Length = 700 * nm


@layout(Crossover, SKY130)
def crossover_layout(self: Crossover, cell):
    drv, ld, g, taps = two_rows(cell, 2, self.shift, 2400 * nm)
    ends = []
    for k in range(2):
        d, gi = drv[k].ports.sd[1], ld[1 - k].ports.g[0]
        ends.append((Point(d.cx, d.bottom + DRN * nm), gi.center))
        stack(cell, f"d{k}.stack", ends[k][0], "li1", "met2")
        stack(cell, f"g{k}.stack", ends[k][1], "li1", "met2")
    ya = ld[0].top + 1600 * nm
    (a0, a1), (b0, b1) = ends
    r0 = wire(cell, "b0", a0, [S(ya), Via("met1", V1), E(a1.x), Via("met2", V1), S(a1.y)], "met2", "b0")
    r1 = wire(cell, "b1", b0, [S(ya - 800 * nm), W(b1.x), S(b1.y)], "met2", "b1")
    cell.solve()
    return Bundle(g=g.shape, o0=ld[0].io.sd[1], o1=ld[1].io.sd[1], VSS=taps[0].io.vnb), (r0, r1)


def crossover(lib, pdk):
    rows = [("b0", "g", "VSS", "VSS"), ("b1", "g", "VSS", "VSS"),       # driver k drives bit k
            ("o1", "b0", "VSS", "VSS"), ("o0", "b1", "VSS", "VSS")]     # bit k drives load 1 - k
    return lib.layout(Crossover()), row_rows(pdk, ("g", "o0", "o1", "VSS"), rows), None


def crossover_predicates(cell):
    r0, r1 = cell.data
    m1 = [s for s in r0.shapes if s.layer == "met1"]
    m2 = [s for s in r1.shapes if s.layer == "met2"]
    over = region.area(region.intersect(m1, m2))
    rows, out, of = components(cell)
    c0 = {component_of(rows, of, cell["drv0"].io.sd[1]), component_of(rows, of, cell["ld1"].io.g[0])}
    c1 = {component_of(rows, of, cell["drv1"].io.sd[1]), component_of(rows, of, cell["ld0"].io.g[0])}
    return [pred("b0's met1 and b1's met2 cross (overlap area, nm²)", True, over > 0, f"{over} nm²"),
            pred("no short (rla.connect: shorts)", [], out["shorts"]),
            pred("b0 and b1 are two separate nets", True, len(c0) == len(c1) == 1 and c0 != c1, f"{c0} {c1}")]


# ---------------------------------------------------- current-weighted width

#: DC currents (A) the widths come from: 0.5 mA per source, 2 mA in the trunk. J_max is a
#: round 1 mA/µm for met1 and met2, an illustrative figure, not the PDK's EM table.
UNIT_I, J_MAX = 0.5e-3, 1e-3


@block(io=Io(g=In, d0=InOut, d1=InOut, d2=InOut, d3=InOut, VSS=InOut))
class Weighted:
    """fishbone-routing with widths from currents: met1 branches at the floor of one source's
    current, a met2 trunk at the floor of all four (`check.em_width_floor`), via1 at the junctions."""
    above: Length = 1500 * nm


@layout(Weighted, SKY130)
def weighted_layout(self: Weighted, cell):
    floor = lambda i: check.em_width_floor(check.Facts(currents={"VSS": i}), {"m": J_MAX})["VSS"]["m"]
    wb, wt = floor(UNIT_I) * nm, floor(4 * UNIT_I) * nm
    us = nmos_row(cell, "m", 4, cell.origin)
    g = rail(cell, "g", [u.ports.g[0] for u in us], GATE, "g")
    y = us[0].top + self.above
    at = Point(us[-1].right + 2 * um, y)
    tap = cell.generate(PtapTile(2, 2), "tap").free()
    cell.require(Point(tap.cx, tap.cy) == at)
    stack(cell, "tap.stack", at, "li1", "met2")
    trunk = cell.route("VSS", at=Point(us[0].ports.sd[0].cx, y), legs=[E(at.x)], layer="met2", width=wt, net="VSS")
    ends = [Point(u.ports.sd[0].cx, u.ports.sd[0].bottom + DRN * nm) for u in us]
    for k, e in enumerate(ends):
        cuts(cell, f"s{k}", e, "li1", "met1")
        cuts(cell, f"j{k}", Point(e.x, y), "met1", "met2")
    branches = cell.comb("VSSb", trunk=trunk, to=ends, width=wb, layer="met1")
    cell.solve()
    return Bundle(g=g.shape, **{f"d{k}": u.io.sd[1] for k, u in enumerate(us)}, VSS=tap.io.vnb), (trunk, branches)


def current_weighted_width(lib, pdk):
    ref = row_rows(pdk, ("g", "d0", "d1", "d2", "d3", "VSS"), [(f"d{k}", "g", "VSS", "VSS") for k in range(4)])
    return lib.layout(Weighted()), ref, None


def current_weighted_width_predicates(cell):
    trunk, branches = cell.data
    rows = connect.rows_of(cell)
    mine = lambda r, names: any(r["name"] == n or r["name"].startswith(n + ".") for n in names)
    t = check.em_width([r for r in rows if mine(r, [trunk.name])], check.Facts(currents={"VSS": 4 * UNIT_I}),
                       {"met2": J_MAX})[0]
    b = check.em_width([r for r in rows if mine(r, [x.name for x in branches])],
                       check.Facts(currents={"VSS": UNIT_I}), {"met1": J_MAX})[0]
    return [pred("trunk meets the EM floor for 2 mA (rla.check em_width, met2)", "satisfied", t["status"],
                 f"floor {t['floor']} nm, drawn {trunk.width} nm"),
            pred("each branch meets the floor for 0.5 mA (em_width, met1)", "satisfied", b["status"],
                 f"floor {b['floor']} nm, drawn {branches[0].width} nm"),
            pred("trunk wider than a branch by the current ratio", 4, trunk.width // branches[0].width),
            joined_check(cell, "sources and the p-tap are one VSS net",
                         [cell[f"m{k}"].io.sd[0] for k in range(4)] + [cell["tap"].io.vnb])]


# -------------------------------------------------------- redundant wires

@block(io=Io(vdd=InOut, vss=InOut, din=In, out=Out, ld=InOut, ls=InOut))
class Doubled:
    """manhattan-route's inverter and load joined by two parallel met1 wires, one per load gate track."""


@layout(Doubled, SKY130)
def doubled_layout(self: Doubled, cell):
    inv = cell.generate(INV, "inv")
    load = cell.generate(NmosTile(1 * um, 1, RIGHT), "load").free()
    dout, g = inv.ports.dout, load.ports.g[0]
    cell.require(load.left == inv.right + 2 * um, g.bottom + SRC * nm == dout.cy)
    wires = []
    for k, dy in enumerate((SRC, DRN)):
        y = g.bottom + dy * nm
        cuts(cell, f"a{k}", Point(dout.cx, y), "li1", "met1")
        cuts(cell, f"b{k}", Point(g.cx, y), "li1", "met1")
        wires.append(wire(cell, f"out{k}", Point(dout.cx, y), [E(g.cx)], "met1", "out"))
    cell.solve()
    io, lo = inv.io, load.io
    return Bundle(vdd=io.vdd, vss=io.vss, din=io.din, out=io.dout, ld=lo.sd[1], ls=lo.sd[0]), wires


def redundant_parallel_wires(lib, pdk):
    ref = reference(pdk, ("vdd", "vss", "din", "out", "ld", "ls"), inverter_rows() + [
        (NFET, ("ld", "out", "ls", "vss"), mos(), 1)])
    return lib.layout(Doubled()), ref, None


def redundant_parallel_wires_predicates(cell):
    rows = connect.rows_of(cell)
    ends = [cell["inv"].io.dout, cell["load"].io.g[0]]
    one = [joined_in(drop(rows, f"out{k}"), ends) for k in range(2)]
    none = joined_in(drop(drop(rows, "out0"), "out1"), ends)
    return [pred("still joined with either wire removed (rla.connect)", [True, True], one),
            pred("open with both removed", False, none),
            pred("met1 spacing (rla.check, 140 nm)", "satisfied",
                 check.run(cell, [check.spacing("met1", 140 * nm)])[0]["status"])]


# ---------------------------------------------------------- power ring, mesh

PAIR_GAP = 1500 * nm


def inverter_pair(cell):
    a = cell.generate(INV, "inv0")
    b = cell.generate(INV, "inv1")
    b.align_mut("to_the_right", b.bbox, a.bbox, PAIR_GAP)
    return a, b


POWER_PAD = 900       # nm: the pad square of every metal in a power stack


def power_stack(cell, name, port, hi: str, net: str):
    """li1 `port` (constant) up to `hi`: a POWER_PAD square on each metal from met1 to `hi`, and at
    every layer change the largest centred cut array (mcons in the port's li1 ∩ the met1 pad; 100 nm
    enclosure above), so no layer change on a supply hangs on one cut (Hastings 3e Tab 15.3 Fig
    15.21: at least two)."""
    b, h = port.bbox, POWER_PAD // 2
    cx, cy = (b.l + b.r) // 2, (b.b + b.t) // 2
    below = port
    for layer in ORDER[1:ORDER.index(hi) + 1]:
        pad = cell.draw(Shape(layer, Rect(cx - h, cy - h, cx + h, cy + h), net=net, name=f"{name}.{layer}"))
        spec = SPEC[layer]
        cell.vias(f"{name}.{spec.layer}", bottom=below, top=pad, cut=spec.cut, space=spec.space,
                  enclosure=(0 if layer == "met1" else 100) * nm, layer=spec.layer, net=net)
        below = pad


def power_cuts(cell, name) -> dict[str, int]:
    """Cut layer -> cuts drawn by `power_stack` `name`."""
    out: dict[str, int] = {}
    for r in flatten(cell):
        if r["name"].startswith(f"{name}.") and r["layer"] in ("mcon", "via", "via2", "via3"):
            out[r["layer"]] = out.get(r["layer"], 0) + 1
    return out


def to_ring(cell, name, port, side, lo: str, layer: str, net: str):
    """A `power_stack` from `port` (a placed li1 Shape) up to `layer` and a strap on `layer` to
    `side`'s track."""
    power_stack(cell, f"{name}.stack", port, layer, net)
    b = port.bbox
    at = cell.origin + vec((b.l + b.r) // 2 * nm, (b.b + b.t) // 2 * nm)
    leg = N if side.track.value > (b.b + b.t) // 2 else S
    return wire(cell, name, at, [leg(side.track)], layer, net)


def two_cut_check(cell, names) -> dict:
    got = {n: power_cuts(cell, f"{n}.stack") for n in names}
    return pred("every supply layer change has >= 2 cuts (Hastings Tab 15.3)", True,
                all(c and min(c.values()) >= 2 for c in got.values()), str(got))


@block(io=Io(in0=In, out0=Out, in1=In, out1=Out, VDD=InOut, VSS=InOut))
class PowerRing:
    """Two inverters inside a VDD ring on met3 and a VSS ring on met4 (same footprint); each
    inverter's n-tap straps up to the VDD ring's N side, its p-tap down to the VSS ring's S side."""
    clearance: Length = 1 * um
    width: Length = 1 * um


@layout(PowerRing, SKY130)
def power_ring_layout(self: PowerRing, cell):
    a, b = inverter_pair(cell)
    core = a.bbox.bounding_union(b.bbox)
    vdd = cell.ring("VDD", around=core, clearance=self.clearance, width=self.width, layer="met3", net="VDD")
    vss = cell.ring("VSS", around=core, clearance=self.clearance, width=self.width, layer="met4", net="VSS")
    for k, u in enumerate((a, b)):
        to_ring(cell, f"vdd{k}", u.io.vdd, vdd.N, "li1", "met3", "VDD")
        to_ring(cell, f"vss{k}", u.io.vss, vss.S, "li1", "met4", "VSS")
    cell.solve()
    return Bundle(in0=a.io.din, out0=a.io.dout, in1=b.io.din, out1=b.io.dout, VDD=vdd.S.member, VSS=vss.S.member)


def pair_rows(vss="VSS"):
    return [r for k in range(2) for r in inverter_rows(ins=f"in{k}", out=f"out{k}", vdd="VDD", vss=vss)]


def power_ring(lib, pdk):
    ref = reference(pdk, ("in0", "out0", "in1", "out1", "VDD", "VSS"), pair_rows())
    return lib.layout(PowerRing()), ref, None


def ring_closed(cell, name) -> bool:
    sides = [s for s in cell.shapes if s.name.startswith(name + ".") and s.name.count(".") == 1]
    u = region.native("union", sides)["polygons"]
    return len(u) == 1 and len(u[0]) == 2


def power_ring_predicates(cell):
    a, b = cell["inv0"].io, cell["inv1"].io
    ring = lambda n: [s for s in cell.shapes if s.name == f"{n}.S"][0]
    return [two_cut_check(cell, ("vdd0", "vdd1", "vss0", "vss1")),
            pred("VDD ring closed: one met3 polygon with one hole (rla.region)", True, ring_closed(cell, "VDD")),
            pred("VSS ring closed: one met4 polygon with one hole", True, ring_closed(cell, "VSS")),
            joined_check(cell, "both n-taps on the VDD ring (rla.connect)", [a.vdd, b.vdd, ring("VDD")]),
            joined_check(cell, "both p-taps on the VSS ring", [a.vss, b.vss, ring("VSS")]),
            joined_check(cell, "VDD and VSS are separate nets", [a.vdd, a.vss], expected=False)]


@block(io=Io(in0=In, out0=Out, in1=In, out1=Out, VDD=InOut, vss=InOut))
class PowerMesh:
    """The inverter pair in a met3 VDD ring plus a VDD mesh over the ring's centreline frame:
    met3 rails across, met4 straps up, a via3 at every crossing (`cell.mesh`)."""
    pitch: Length = 3 * um
    width: Length = 1 * um


@layout(PowerMesh, SKY130)
def power_mesh_layout(self: PowerMesh, cell):
    a, b = inverter_pair(cell)
    pair = a.bbox.bounding_union(b.bbox)
    p, w, c = self.pitch.int(), self.width.int(), 500
    # the core is sized so the ring's centreline frame is 2 x 4 pitches: the mesh's last rails are the ring's sides
    cx, frame = (pair.l + pair.r) // 2, (2 * p, 4 * p)
    core = Rect(cx - frame[0] // 2 + c + w // 2, pair.b - 210, cx + frame[0] // 2 - c - w // 2,
                pair.b - 210 + frame[1] - 2 * c - w)
    vdd = cell.ring("VDD", around=core, clearance=c * nm, width=self.width, layer="met3", net="VDD")
    box = Rect(vdd.W.track.int(), vdd.S.track.int(), vdd.E.track.int(), vdd.N.track.int())
    grid = cell.mesh("mesh", region=box, pitch=self.pitch, width=800 * nm, layers=("met3", "met4"), net="VDD")
    for k, u in enumerate((a, b)):
        to_ring(cell, f"vdd{k}", u.io.vdd, vdd.N, "li1", "met3", "VDD")
    cell.solve()
    # the template puts one cut in a cut-sized cap; a supply crossing gets the largest array that the
    # 800 nm rails hold, 2 x 2 (via3.5 90 nm enclosure), as Hastings Tab 15.3 asks
    for i, h in enumerate(grid["h"]):
        for j, v in enumerate(grid["v"]):
            cell.vias(f"mesh.x{i}.{j}", bottom=h.shape, top=v.shape, cut=V3.cut, space=V3.space, enclosure=90 * nm,
                      layer="via3", net="VDD")
    return (Bundle(in0=a.io.din, out0=a.io.dout, in1=b.io.din, out1=b.io.dout, VDD=vdd.S.member, vss=a.io.vss),
            (box, grid))


def power_mesh(lib, pdk):
    ref = reference(pdk, ("in0", "out0", "in1", "out1", "VDD", "vss"), pair_rows("vss"))
    return lib.layout(PowerMesh()), ref, None


def power_mesh_predicates(cell):
    box, grid = cell.data
    a, b = cell["inv0"].io, cell["inv1"].io
    hs = [vertices(r)[0][1] for r in grid["h"]]
    vs = [vertices(r)[0][0] for r in grid["v"]]
    rows, out, of = components(cell)
    vdd = {component_of(rows, of, s) for s in [a.vdd, b.vdd] + [r.shape for r in grid["h"] + grid["v"]]}
    xs = {}
    for r in rows:
        if r["layer"] == "via3" and r["name"].startswith("mesh.x"):
            k = ".".join(r["name"].split(".")[1:3])          # mesh.x<i>.<j>.<row>.<col>
            xs[k] = xs.get(k, 0) + 1
    return [pred("rails (met3 across, met4 up)", (5, 3), (len(hs), len(vs))),
            pred("outer rails on the ring's sides", True,
                 (hs[0], hs[-1], vs[0], vs[-1]) == (box.b, box.t, box.l, box.r)),
            pred("a via3 array at every crossing, each >= 2 cuts (Hastings Tab 15.3)", [len(hs) * len(vs), True],
                 [len(xs), min(xs.values()) >= 2], f"cuts per crossing: {sorted(set(xs.values()))}"),
            pred("mesh, ring and both n-taps one VDD net (rla.connect)", 1, len(vdd), str(vdd)),
            pred("VDD ring closed (rla.region)", True, ring_closed(cell, "VDD")),
            two_cut_check(cell, ("vdd0", "vdd1"))]


REAL = {
    "manhattan-route": {
        "title": "Inverter output to a load gate, one L route",
        "about": "The examples/inverter cell (nw = 1.2 µm, pw = 2.4 µm) drives the gate of an NmosTile(w = 1 µm) "
                 "placed by the solver 2 µm to its right with its gate 2 µm above the output's centre. One met1 "
                 "route, E then N, from an mcon on the output li1 to an mcon on the load's gate contact.",
        "build": manhattan_route,
        "show": ("Manhattan", "manhattan_layout", "manhattan_route"),
        "expect": CLEAN,
        "predicates": manhattan_route_predicates,
    },
    "symmetric-routing": {
        "title": "Differential pair drains to a PMOS load, mirrored routes",
        "about": "An NMOS pair (one NmosTile, nf = 2, a gate contact per finger, common source in the middle) "
                 "under a PMOS load (PmosTile, nf = 2, one common gate), all at w = 1 µm, L = 8.1 µm (Hastings 3e "
                 "Table 13.4 rule 2: pair W·L >= 5.8 µm²; Table 13.5 rule 3: load L >= 8.1 µm), each bulk on a "
                 "contacted tap beside its tile. Drain A to load A is a met1 route with an outward jog; drain B's "
                 "route is `cell.mirror` of it about the middle s/d track.",
        "build": symmetric_routing,
        "show": ("Symmetric", "symmetric_layout", "diff_load", "symmetric_routing"),
        "expect": CLEAN,
        "predicates": symmetric_routing_predicates,
    },
}

REAL.update({
    "differential-parallel": {
        "title": "Differential outputs as a parallel met2 pair",
        "about": "The symmetric-routing pair and load (L = 8.1 µm, bulks on taps), drains strapped to their "
                 "loads in li1. Each output leaves its drain through a li1-met2 ViaStack and runs 4 µm E on met2; "
                 "outb is outa translated, "
                 "600 nm higher (230 nm edge gap), so both have one signature.",
        "build": differential_parallel,
        "show": ("Parallel", "parallel_layout", "differential_parallel"),
        "expect": CLEAN,
        "predicates": differential_parallel_predicates,
    },
    "route-length-tuning": {
        "title": "Two outputs equalised by a meander",
        "about": "Both outputs end at one x on met2, past the devices; outb starts a drain pitch (16.76 µm, the pair "
                 "at L = 8.1 µm, Hastings 3e Tables 13.4-13.5) nearer that end. Its route carries a four-period "
                 "`meander` beyond the devices whose amplitude is a free variable, and `cell.require(a.length == "
                 "b.length)` makes the solver pick it (2095 nm). The signatures differ: length only is matched.",
        "build": route_length_tuning,
        "show": ("LengthTuned", "length_tuned_layout", "route_length_tuning"),
        "expect": CLEAN,
        "predicates": route_length_tuning_predicates,
    },
    "route-topology-matching": {
        "title": "Both outputs drawn from one leg list",
        "about": "Each output is `cell.route(..., legs=TOPOLOGY)` from its own drain (E 1 µm, N 0.8 µm, E 3 µm "
                 "on met2): the same legs, corners and vias, so the same signature, wherever they start.",
        "build": route_topology_matching,
        "show": ("SameTopology", "same_topology_layout", "TOPOLOGY", "route_topology_matching"),
        "expect": CLEAN,
        "predicates": route_topology_matching_predicates,
    },
    "shielded-differential": {
        "title": "Differential outputs between VSS shields",
        "about": "The parallel met2 outputs, each with `cell.shield(side=\"both\", gap=200 nm, net=\"VSS\")`; the "
                 "shield between them is shared. The shields run back to a met2 bar that drops to a p-tap, so "
                 "they are the pair's bulk, VSS, in LVS.",
        "build": shielded_differential,
        "show": ("Shielded", "shielded_layout", "shielded_differential"),
        "expect": CLEAN,
        "predicates": shielded_differential_predicates,
    },
})

REAL.update({
    "obstacle-detour": {
        "title": "A net over an obstacle block",
        "about": "manhattan-route's inverter and load with a third NmosTile between them, its source, drain and "
                 "gate met1 rails drawn and pinned, its drain rail on the straight line. The output goes over it "
                 "with `U` legs (N, E, S) to a jog the solver puts 0.5 µm above the obstacle's bbox.",
        "build": obstacle_detour,
        "show": ("Detour", "detour_layout", "mos_rails", "obstacle_detour"),
        "expect": CLEAN,
        "predicates": obstacle_detour_predicates,
    },
    "star-routing": {
        "title": "Bias node to four gates as a star",
        "about": "Four NmosTile legs (each its source strapped in li1 to its own p-tap, so source = bulk = VSS) "
                 "placed by the solver N, S, E and W of a root, rotated so every gate contact faces it, 2 µm out. "
                 "`cell.star` draws one met1 branch per gate from the root, with `halo` requiring star_only.",
        "build": star_routing,
        "show": ("StarLeg", "star_leg_layout", "StarBias", "star_bias_layout", "star_routing"),
        "expect": CLEAN,
        "predicates": star_routing_predicates,
    },
    "balanced-h-tree": {
        "title": "Clock to four inverters through an H-tree",
        "about": "Four examples/inverter cells in 2 x 2, 3 µm apart, placed by the solver. `cell.htree` draws "
                 "met2 arms and met3 legs with via2 at the junctions; its free arm ends are required symmetric "
                 "about a free root, and each leaf lands on a li1-met3 ViaStack on an inverter input.",
        "build": balanced_h_tree,
        "show": ("ClockTree", "clock_tree_layout", "balanced_h_tree"),
        "expect": CLEAN,
        "predicates": balanced_h_tree_predicates,
    },
})

REAL.update({
    "fishbone-routing": {
        "title": "VSS fishbone to a row of NMOS sources",
        "about": "Four NmosTile(w = 1 µm) units on one pitch. A met1 trunk 0.6 µm above the row ends on a p-tap; "
                 "`cell.comb` drops one branch from it to an mcon on each source. The gates share a met1 rail; "
                 "the drains are pins.",
        "build": fishbone_routing,
        "show": ("Fishbone", "fishbone_layout", "nmos_row", "rail", "fishbone_routing"),
        "expect": CLEAN,
        "predicates": fishbone_routing_predicates,
    },
    "daisy-chain": {
        "title": "Four NMOS gates chained",
        "about": "The fishbone's row with its sources on one met1 rail; the gates are joined by three separate "
                 "met1 routes, gate k to gate k + 1. The predicate removes each link in turn and checks that the "
                 "gates split exactly there (rla.connect), which is what makes it a chain.",
        "build": daisy_chain,
        "show": ("Daisy", "daisy_layout", "daisy_chain"),
        "expect": CLEAN,
        "predicates": daisy_chain_predicates,
    },
    "parallel-bus": {
        "title": "4-bit bus between two NMOS rows",
        "about": "Four drivers above four loads shifted 4 µm right. Bit k runs from driver k's drain (li1-met2 "
                 "ViaStack) S to a free track, E, and S onto load k's gate; `cell.bus` puts the four horizontal "
                 "legs on met2 tracks 0.6 µm apart, track 0 lowest, so no leg crosses another bit.",
        "build": parallel_bus,
        "show": ("Bus", "bus_layout", "two_rows", "parallel_bus"),
        "expect": CLEAN,
        "predicates": parallel_bus_predicates,
    },
    "crossover": {
        "title": "met1 under met2: two bits that swap",
        "about": "Two drivers and two loads; b0 goes from driver 0 to load 1 with its horizontal leg on met1 "
                 "(`Via` legs to met1 and back), b1 from driver 1 to load 0 on met2 only, so b1's drop crosses "
                 "over b0's met1 with no via between them.",
        "build": crossover,
        "show": ("Crossover", "crossover_layout", "crossover"),
        "expect": CLEAN,
        "predicates": crossover_predicates,
    },
    "current-weighted-width": {
        "title": "Trunk and branch widths from currents",
        "about": "fishbone-routing with 0.5 mA per source: `check.em_width_floor` at a round 1 mA/µm gives "
                 "500 nm met1 branches and a 2 µm met2 trunk (2 mA), via1 at each junction, a li1-met2 ViaStack "
                 "onto a 2 x 2 p-tap. em_width checks the trunk at 2 mA and the branches at 0.5 mA.",
        "build": current_weighted_width,
        "show": ("Weighted", "weighted_layout", "current_weighted_width"),
        "expect": CLEAN,
        "predicates": current_weighted_width_predicates,
    },
})

REAL.update({
    "redundant-parallel-wires": {
        "title": "Inverter output to a load gate over two wires",
        "about": "manhattan-route's circuit with the load placed so both of its gate contact's met1 tracks meet "
                 "the inverter output: two straight met1 wires, 220 nm apart, each with its own mcons. Removing "
                 "either keeps the net; removing both opens it (rla.connect).",
        "build": redundant_parallel_wires,
        "show": ("Doubled", "doubled_layout", "redundant_parallel_wires"),
        "expect": CLEAN,
        "predicates": redundant_parallel_wires_predicates,
    },
    "power-ring": {
        "title": "VDD and VSS rings around an inverter pair",
        "about": "Two examples/inverter cells 1.5 µm apart inside a 1 µm met3 VDD ring and a met4 VSS ring on the "
                 "same footprint. Each n-tap goes up a `power_stack` (0.9 µm pads, the largest cut array at each "
                 "level: 2 x 2 mcon, via1, via2 and via3, never one cut on a supply, Hastings 3e §15.4.1 Fig "
                 "15.21) and a met3 strap N to the VDD ring; each p-tap up a stack to met4 and a strap S to the VSS "
                 "ring.",
        "build": power_ring,
        "show": ("PowerRing", "power_ring_layout", "to_ring", "power_ring"),
        "expect": CLEAN,
        "predicates": power_ring_predicates,
    },
    "power-mesh": {
        "title": "VDD ring and mesh over an inverter pair",
        "about": "The pair in a met3 VDD ring sized so its centreline frame is 2 x 4 pitches of 3 µm; `cell.mesh` "
                 "over that frame draws five 0.8 µm met3 rails and three met4 straps, its outer rails on the ring, and "
                 "each of the 15 crossings gets a 2 x 2 via3 array (Hastings 3e §15.4.1: at least two cuts per "
                 "layer change on a supply). The n-taps go up `power_stack`s to the ring; VSS is the p-taps.",
        "build": power_mesh,
        "show": ("PowerMesh", "power_mesh_layout", "power_mesh"),
        "expect": CLEAN,
        "predicates": power_mesh_predicates,
    },
})


# ------------------------------------------------ star vs daisy ground return
# H Fig 15.26 (§15.3.4, PDF p.818): matched sources return to ground at a star, so a large
# neighbouring current does not drop a differential voltage between them. Measured on the
# drawn met1: R = R□·length/width per leg of the return tree, currents summed toward the tap.

R_SQ = F(1, 8)                                  # Ω/□, SKY130 met1 sheet resistance (0.125 typical)
MIRROR = NmosTile(2 * um, 1, RIGHT, 8100 * nm)  # H Tab 13.5 rule 3: L >= 8.1 µm, minimal-class current match
DUMP = NmosTile(4 * um, 1, RIGHT)
I_UNIT, I_DUMP = F(1, 10_000), F(1, 1000)       # A: 100 µA in each mirror side, 1 mA in the dump device


def mos_l(w: float, l: float) -> dict:
    return dict(w=w, l=l, nf=1)


def return_voltages(routes, root, loads: dict) -> dict:
    """Exact node voltages (V) of a tree of routes carrying `loads` ({vertex: A}) to `root`:
    each drawn leg is R_SQ · length / width. Raises on a loop (not a tree)."""
    adj, edges = {}, 0
    for r in routes:
        pts = vertices(r)
        for a, b in zip(pts, pts[1:]):
            res = R_SQ * (abs(b[0] - a[0]) + abs(b[1] - a[1])) / r.width
            adj.setdefault(a, []).append((b, res))
            adj.setdefault(b, []).append((a, res))
            edges += 1
    if edges != len(adj) - 1:
        raise ValueError(f"return net is not a tree: {edges} legs, {len(adj)} vertices")
    order, parent = [root], {root: None}
    for p in order:
        for q, res in adj[p]:
            if q not in parent:
                parent[q] = (p, res)
                order.append(q)
    current = {p: F(loads.get(p, 0)) for p in order}
    for p in reversed(order[1:]):
        current[parent[p][0]] += current[p]
    v = {root: F(0)}
    for p in order[1:]:
        q, res = parent[p]
        v[p] = v[q] + res * current[p]
    return v


@block(io=Io(ref=InOut, out=InOut, dd=InOut, gd=In, VSS=InOut))
class GroundReturn:
    """A 1:1 NMOS mirror (M1 diode-connected, M2 output, L = 8.1 µm, side by side in one
    orientation) and a 1 mA dump NMOS M3 above them, every source returned on met1 to one p-tap
    (VSS, the bulk). Star: one lead per source from the tap, which sits midway over the mirror
    (`cell.star`). Daisy: the tap moves 2 µm left of M1 and one rail runs from it past M1's,
    M3's and M2's leads."""
    daisy: bool = False
    gap: Length = 1 * um
    rise: Length = 1500 * nm


@layout(GroundReturn, SKY130)
def ground_return_layout(self: GroundReturn, cell):
    m1 = cell.generate(MIRROR, "m1")
    m2, m3 = cell.generate(MIRROR, "m2").free(), cell.generate(DUMP, "m3").free()
    s1, s2, s3 = (u.ports.sd[0] for u in (m1, m2, m3))
    y = m1.top + self.rise
    x = mid(s1.cx, s2.cx)
    cell.require(m2.left == m1.right + self.gap, m2.bottom == m1.bottom, s3.cx == x, m3.bottom == y + self.rise)
    g1, g2 = m1.ports.g[0], m2.ports.g[0]
    cell.strap("m1.diode", g1, m1.ports.sd[1], layer="li1", net="ref")       # gate contact is under the drain
    t = m1_tracks(g1)[0]
    for k, g in enumerate((g1, g2)):
        cuts(cell, f"ref.g{k}", Point(g.cx, t), "li1", "met1")
    wire(cell, "ref.gates", Point(g1.cx, t), [E(g2.cx)], "met1", "ref")
    ends = [Point(s1.cx, m1_tracks(s1)[-1]), Point(s2.cx, m1_tracks(s2)[-1]), Point(s3.cx, m1_tracks(s3)[0])]
    for k, e in enumerate(ends):
        cuts(cell, f"src{k}", e, "li1", "met1")
    if self.daisy:
        tap = vss_tap(cell, "tap", Point(s1.cx - 2 * um, y))
        stops = [s1.cx, x, s2.cx]
        leads = [wire(cell, f"VSS.rail{k}", Point(a, y), [E(b)], "met1", "VSS")
                 for k, (a, b) in enumerate(zip([tap.cx] + stops, stops))]
        leads += [wire(cell, f"VSS.drop{k}", Point(e.x, y), [(N if k == 2 else S)(e.y)], "met1", "VSS")
                  for k, e in enumerate(ends)]
    else:
        tap = vss_tap(cell, "tap", Point(x, y))
        leads = cell.star("VSS", root=Point(x, y), to=ends, layer="met1", width=WIDTH["met1"], net="VSS",
                          first="x", halo=WIDTH["met1"])
    cell.solve()
    io = (m1.io, m2.io, m3.io)
    return (Bundle(ref=io[0].sd[1], out=io[1].sd[1], dd=io[2].sd[1], gd=io[2].g[0], VSS=tap.io.vnb),
            (leads, [(int(e.x.value), int(e.y.value)) for e in ends], (tap.cx.int(), y.int())))


def ground_return(daisy):
    def build(lib, pdk):
        ref = reference(pdk, ("ref", "out", "dd", "gd", "VSS"), [
            (NFET, ("ref", "ref", "VSS", "VSS"), mos_l(2, 8.1), 1),
            (NFET, ("out", "ref", "VSS", "VSS"), mos_l(2, 8.1), 1),
            (NFET, ("dd", "gd", "VSS", "VSS"), mos(4), 1)])
        return lib.layout(GroundReturn(daisy=daisy)), ref, None
    return build


def ground_return_predicates(daisy):
    def predicates(cell):
        leads, (e1, e2, e3), root = cell.data
        full = return_voltages(leads, root, {e1: I_UNIT, e2: I_UNIT, e3: I_DUMP})
        dump = return_voltages(leads, root, {e3: I_DUMP})
        dv, dd = full[e2] - full[e1], dump[e2] - dump[e1]
        uv = lambda v: f"{float(v) * 1e6:.2f} µV"
        out = [pred("mirror sources at one return potential (V(M2 src) = V(M1 src), drawn met1 R)", not daisy,
                    dv == 0, f"ΔV = {uv(dv)}; the dump's 1 mA alone gives {uv(dd)}; common drop {uv(full[e1])}"),
               pred("the dump current drops nothing across the matched pair", not daisy, dd == 0, uv(dd)),
               joined_check(cell, "every source and the tap one VSS net (rla.connect)",
                            [cell[n].io.sd[0] for n in ("m1", "m2", "m3")] + [cell["tap"].io.vnb])]
        if not daisy:
            h = WIDTH["met1"].int() // 2
            res = check.run(cell, [check.star_only("VSS", [root[0] - h, root[1] - h, root[0] + h, root[1] + h],
                                                   5 * nm)])[0]
            out.append(pred("VSS leads meet only on the root square over the tap, +5 nm (rla.check star_only)",
                            "satisfied", res["status"], str(res.get("offenders"))))
        return out
    return predicates


# ------------------------------------------------------------ Kelvin sense
# H §6.5.6 Fig 6.18 and §15.3.4 (PDF p.818): a sense lead carries no current and joins the
# force lead at the device, so the force lead's IR drop is not in what it senses.

I_FORCE = F(1, 1000)          # A through the force lead


@block(io=Io(d=InOut, g=In, s=InOut, od=InOut, os=InOut, sub=InOut))
class KelvinSense:
    """NMOS M (w = 4 µm) sinks I_FORCE through a 1 µm met1 force lead to its source pin `s`, 20 µm
    away; a met2 sense lead runs to the gate of a sense NMOS MS by that pin. `at_device`: the sense
    lead starts on M's source strip (its own li1-met2 stack, on the bottom track; the force mcon is
    on the top one). Otherwise it taps the force lead at the pin end (a via1 on the lead)."""
    at_device: bool = True
    run: Length = 20 * um
    lead: Length = 1 * um


@layout(KelvinSense, SKY130)
def kelvin_layout(self: KelvinSense, cell):
    m = cell.generate(DUMP, "m")
    ms = cell.generate(NmosTile(1 * um, 1, RIGHT), "ms").free()
    bulk_taps(cell, m)
    s = m.ports.sd[0]
    top, bot = m1_tracks(s)[-1], m1_tracks(s)[0]
    yf, xp = m.top + 1 * um, s.cx - self.run
    cell.require(ms.ports.g[0].cx == xp, ms.top == m.bottom)
    cuts(cell, "force.mcon", Point(s.cx, top), "li1", "met1")
    kw = dict(layer="met1", width=self.lead, net="s")
    up = cell.route("force.up", at=Point(s.cx, top), legs=[N(yf)], **kw)
    run = cell.route("force.run", at=Point(s.cx, yf), legs=[W(xp)], **kw)
    pad = cell.route("force.pad", at=Point(xp, yf), legs=[W(xp - 1 * um)], **kw)
    gate = ms.ports.g[0].center
    stack(cell, "sense.gate", gate, "li1", "met2")
    if self.at_device:
        start = Point(s.cx, bot)
        stack(cell, "sense.tap", start, "li1", "met2")
        legs = [W(gate.x), S(gate.y)]
    else:
        start = Point(xp, yf)
        cuts(cell, "sense.tap", start, "met1", "met2")
        legs = [S(gate.y)]
    sense = wire(cell, "sense", start, legs, "met2", "s")
    cell.solve()
    return (Bundle(d=m.io.sd[1], g=m.io.g[0], s=pad.shape, od=ms.io.sd[1], os=ms.io.sd[0], sub=cell["ptap"].io.vnb),
            (up, run, sense, (int(start.x.value), int(start.y.value))))


def kelvin(at_device):
    def build(lib, pdk):
        ref = reference(pdk, ("d", "g", "s", "od", "os", "sub"), [
            (NFET, ("d", "g", "s", "sub"), mos(4), 1), (NFET, ("od", "s", "os", "sub"), mos(), 1)])
        return lib.layout(KelvinSense(at_device=at_device)), ref, None
    return build


def kelvin_predicates(at_device):
    def predicates(cell):
        up, run, sense, start = cell.data
        terminal, root = vertices(up)[0], vertices(run)[-1]
        v = return_voltages([up, run], root, {terminal: I_FORCE})
        probe = Shape("met1", Rect(start[0] - 5, start[1] - 5, start[0] + 5, start[1] + 5))
        on_lead = region.area(region.intersect([probe], up.shapes + run.shapes)) > 0
        junction = start if on_lead else terminal
        err = v[terminal] - v[junction]
        rows = connect.rows_of(cell)
        m_src, pin = cell["m"].io.sd[0], cell.bundle.s
        return [pred("sense lead joins the force lead at the device terminal", at_device, not on_lead,
                     f"sense starts at {start}; force mcon at {terminal}"),
                pred("no force-lead IR drop in the sensed voltage", at_device, err == 0,
                     f"{float(err) * 1e3:.3f} mV at {float(I_FORCE) * 1e3:.0f} mA; force lead "
                     f"{float(v[terminal]) * 1e3:.3f} mV end to end"),
                pred("the force path does not use the sense lead (open sense, M still on s; rla.connect)", True,
                     joined_in(drop(rows, "sense"), [m_src, pin])),
                joined_check(cell, "sense lead reaches the sense gate", [m_src, cell["ms"].io.g[0]])]
    return predicates


REAL.update({
    "star-vs-daisy-return": {
        "title": "Mirror sources returned to ground at a star",
        "about": "Hastings 3e §15.4.4, Fig 15.26 (PDF pp.817–818); Balasa-Graeb §4.4.1 Fig 4.12. A 1:1 NMOS mirror "
                 "(w = 2 µm, L = 8.1 µm per Hastings Table 13.5 rule 3, both R0 side by side) and a 1 mA dump NMOS "
                 "above it. Each source has its own met1 lead to one p-tap (`cell.star`, star_only), the tap midway "
                 "over the mirror, so the dump's current never flows in a matched lead. Measured on the drawn "
                 "met1 (0.125 Ω/□, 100 µA per side): the two mirror sources sit at one potential.",
        "build": ground_return(False),
        "show": ("GroundReturn", "ground_return_layout", "return_voltages", "ground_return"),
        "expect": CLEAN,
        "predicates": ground_return_predicates(False),
    },
    "daisy-return-counterexample": {
        "title": "Mirror sources on a shared ground rail (wrong way)",
        "about": "Hastings 3e Fig 15.26's wrong way: the star-vs-daisy-return circuit with one met1 rail from a "
                 "p-tap left of M1, past M1's, the dump's and M2's leads. DRC and LVS are clean (same nets), but "
                 "the dump's 1 mA flows through the rail between the mirror's sources and drops a differential "
                 "voltage there, an offset of gm·ΔV in the mirror's output. Expected negative.",
        "build": ground_return(True),
        "show": ("GroundReturn", "ground_return_layout", "ground_return"),
        "expect": CLEAN,
        "predicates": ground_return_predicates(True),
    },
    "kelvin-sense-junction": {
        "title": "Sense lead joined at the device (Kelvin connection)",
        "about": "Hastings 3e §6.5.6 Fig 6.18 and §15.4.4 (PDF p.818). NMOS M (w = 4 µm) sinks 1 mA through a "
                 "20 µm, 1 µm-wide met1 force lead to its source pin; a met2 sense lead from M's source strip (its "
                 "own li1-met2 stack, a track below the force mcon) runs to the gate of a sense NMOS by the pin. "
                 "Sense and force are one net in LVS; the predicate locates where they join and computes the "
                 "force-lead IR drop the sense would see from the drawn met1: none.",
        "build": kelvin(True),
        "show": ("KelvinSense", "kelvin_layout", "kelvin"),
        "expect": CLEAN,
        "predicates": kelvin_predicates(True),
    },
    "kelvin-junction-counterexample": {
        "title": "Sense lead tapped on the force lead (wrong way)",
        "about": "kelvin-sense-junction with the sense lead's via1 on the force lead at the pin end instead of on "
                 "the device. Same nets, so DRC and LVS are clean, as Hastings warns (§15.4.4): the sense now "
                 "reads the pin, short of the whole force-lead drop (about 2.6 mV at 1 mA). Expected negative.",
        "build": kelvin(False),
        "show": ("KelvinSense", "kelvin_layout", "kelvin"),
        "expect": CLEAN,
        "predicates": kelvin_predicates(False),
    },
})


# --------------------------------------------------- crossing shield plate
# H §14.1 eq 14.1 and §15.4.4 Fig 15.28A (PDF p.820): where a noisy line must cross a
# high-impedance one, an intermediate-metal plate on a quiet ground, reaching 2-3 µm past the
# crossing, takes the coupling. Measured: Magic's extracted coupling capacitance.

def coupling_ff(cell, pdk, a: str, b: str) -> float:
    """Coupling capacitance (fF) between nets `a` and `b` as Magic extracts it with the PDK's rc
    file (`extract all`, `ext2spice cthresh 0`: every coupling capacitor), summed."""
    work = scratch("cc")
    gds, spice, script, log = (os.path.join(work, n) for n in ("top.gds", "cc.spice", "cc.tcl", "cc.log"))
    V.write_gds(cell, gds, "top", V.pins_of(cell))
    with open(script, "w", encoding="utf-8") as f:
        f.write(f"gds read {{{gds}}}\nload top\nselect top cell\nextract all\next2spice cthresh 0\n"
                f"ext2spice -o {{{spice}}}\nquit -noprompt\n")
    rc = pdk.deck("magic", "rc")
    V.run(V.Job("magic", "cc", ["magic", "-dnull", "-noconsole", "-rcfile", rc, script], work,
                V.env(pdk), [gds, script, rc], [spice, log]))
    scale = {"a": 1e-3, "f": 1.0, "p": 1e3, "": 1e15}
    with open(spice, encoding="utf-8") as f:
        caps = re.findall(r"^C\S*\s+(\S+)\s+(\S+)\s+([\d.]+(?:e[+-]?\d+)?)([afp]?)\b", f.read(), re.M | re.I)
    return sum(float(v) * scale[u.lower()] for n1, n2, v, u in caps if {n1, n2} == {a, b})


# Hastings eq 14.1, V = R·S·C: a 100 kΩ node, a 1 V/ns clock edge and a 1 mV upset budget give C <= 10 aF
# (illustrative figures, not from a spec).
CC_BUDGET = 1e-3 / (100e3 * 1e9) * 1e15       # fF


@block(io=Io(hz=InOut, dv=InOut, sv=InOut, clk=InOut, dc=InOut, sc=InOut, VSS=InOut))
class Crossing:
    """A met3 clock (the gate of NMOS MC) crosses over the 10 µm met1 lead of NMOS MV's gate, a
    high-impedance node. `plate`: a met2 plate on VSS (a p-tap under it) reaches `over` past the
    crossing on every side."""
    plate: bool = True
    over: Length = 3 * um


@layout(Crossing, SKY130)
def crossing_layout(self: Crossing, cell):
    mv = cell.generate(NmosTile(1 * um, 1, RIGHT), "mv")
    mc = cell.generate(NmosTile(1 * um, 1, RIGHT), "mc").free()
    g = mv.ports.g[0].center
    x = g.x + 6 * um                                   # the crossing
    cell.require(mc.ports.g[0].cx == x, mc.bottom == mv.top + 6 * um)
    cuts(cell, "hz.mcon", g, "li1", "met1")
    hz = wire(cell, "hz", g, [E(g.x + 10 * um)], "met1", "hz")
    top = mc.ports.g[0].center
    stack(cell, "clk.stack", top, "li1", "met3")
    clk = wire(cell, "clk", top, [S(g.y - 6 * um)], "met3", "clk")
    h = WIDTH["met3"].int() // 2 + self.over.int()          # x half-size: clock half-width + overhang
    v = WIDTH["met1"].int() // 2 + self.over.int()
    tap = cell.generate(PtapTile(1, 1), "tap").free()          # the bulk's tap, in both variants
    at = Point(x - h * nm + 600 * nm, g.y + v * nm - 600 * nm)
    cell.require(Point(tap.cx, tap.cy) == at)
    if self.plate:
        stack(cell, "tap.stack", at, "li1", "met2")
        cell.box("plate", Span(x - h * nm, x + h * nm), Span(g.y - v * nm, g.y + v * nm), layer="met2", net="VSS")
    cell.solve()
    io = (mv.io, mc.io)
    pins = Bundle(hz=hz.shape, dv=io[0].sd[1], sv=io[0].sd[0], clk=clk.shape, dc=io[1].sd[1], sc=io[1].sd[0],
                  VSS=tap.io.vnb)
    return pins, (hz, clk)


def crossing(plate):
    def build(lib, pdk):
        ref = reference(pdk, ("hz", "dv", "sv", "clk", "dc", "sc", "VSS"), [
            (NFET, ("dv", "hz", "sv", "VSS"), mos(), 1), (NFET, ("dc", "clk", "sc", "VSS"), mos(), 1)])
        return lib.layout(Crossing(plate=plate)), ref, None
    return build


def crossing_predicates(plate):
    def predicates(cell):
        hz, clk = cell.data[:2]
        over = region.intersect(hz.shapes, clk.shapes)          # the crossing, in plan
        out = [pred("the clock (met3) crosses the high-Z lead (met1)", True, region.area(over) > 0)]
        if plate:
            p = [s for s in cell.shapes if s.name == "plate"][0].bbox
            c = bound([s.bbox for s in over])
            reach = min(c.l - p.l, c.b - p.b, p.r - c.r, p.t - c.t)
            out.append(pred("met2 plate reaches >= 2 µm past the crossing on every side (nm)", True, reach >= 2000,
                            f"{reach} nm"))
            out.append(joined_check(cell, "plate on VSS through the p-tap (rla.connect)",
                                    [s for s in cell.shapes if s.name == "plate"] + [cell["tap"].io.vnb]))
        if (pdk := with_tools()) is not None:
            c = coupling_ff(cell, pdk, "clk", "hz")
            out.append(pred(f"extracted clk-hz coupling within {CC_BUDGET * 1000:.0f} aF (Magic)", plate,
                            c <= CC_BUDGET, f"{c * 1000:.2f} aF"))
        return out
    return predicates


REAL.update({
    "crossing-shield-plate": {
        "title": "Clock crossing a high-Z lead over a grounded plate",
        "about": "Hastings 3e §14.1 eq 14.1 and §15.4.4 Fig 15.28A (PDF p.820). A met3 clock line (the gate of "
                 "NMOS MC) crosses the 10 µm met1 gate lead of NMOS MV, a high-impedance node. Between them a met2 "
                 "plate on VSS (a p-tap under it, li1-met2 stack) reaches 3 µm past the crossing on every side, "
                 "Hastings' 2-3 µm. Magic's extracted clk-hz coupling is checked against 10 aF, eq 14.1 for a "
                 "100 kΩ node, a 1 V/ns edge and a 1 mV upset (about 8 aF drawn; 10 aF at 2.5 µm, 52 aF with no "
                 "plate). The price is about 2 fF more from hz to the plate.",
        "build": crossing(True),
        "show": ("Crossing", "crossing_layout", "coupling_ff", "crossing"),
        "expect": CLEAN,
        "predicates": crossing_predicates(True),
    },
    "unshielded-crossing-counterexample": {
        "title": "Clock crossing a high-Z lead with no plate (wrong way)",
        "about": "crossing-shield-plate without the met2 plate: DRC and LVS are clean, but the met3-met1 overlap "
                 "couples the clock straight into the high-Z node, V = R·S·C in Hastings' eq 14.1. Magic's "
                 "extracted clk-hz capacitance is over the 10 aF budget. Expected negative.",
        "build": crossing(False),
        "show": ("Crossing", "crossing_layout", "crossing"),
        "expect": CLEAN,
        "predicates": crossing_predicates(False),
    },
})
