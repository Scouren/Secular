"""Transistor structures on real SKY130 devices: fingers, shared and broken
diffusions, stacks, multi-row centroids, well and LOD environments, finger
quantization, and a PNP emitter ratio from the PDK's fixed `rf_pnp_05v5` cell.

    cell = lib.layout(SharedPair())          # two NMOS abutted on one source diffusion
    channels(cell)                           # every drawn channel: its strip, gate net, s/d nets

The diffusion predicates are measured on the drawn layout: `channels` finds
each channel as poly ∩ diff, the diffusion strip it sits in (the union of
the diff shapes) and the nets of the li1 contacts on either side and of its
poly, through `rla.connect` (which splits a diffusion at its channels). Every MOS case sits in a contacted
p-tap ring whose li1 carries the bulk pin b (`matched.bulk_ring`): a bulk pinned
on a well shape would let a tap-less layout pass LVS.
"""
from fractions import Fraction as F

from rla import Bundle, In, InOut, Io, Length, Point, Rect, Shape, block, connect, flatten, layout, nm, region, um
from rla.route import E, N, S
from rla.sky130 import LEFT, RIGHT, SKY130, NmosTile, NtapTile, PmosTile, fixed, rule

from matched import L_MIRROR, bulk_ring, even_straps, finish, pair_l, pair_ref, practice_checks
from real_common import (CLEAN, GATE, MCON, NFET, PFET, UNIT_GAP as GAP, bound, centre, check, component_of,
                         components, count_check, drawn, m1_tracks, moments_check, mos, overlap, points_moments_check, rects,
                         reference, site, stack, strap, strap_mos, unit_array, wire)

PNP = "sky130_fd_pr__pnp_05v5_W0p68L0p68"
ROW_GAP = 300 * nm                  # between stacked rows: the met1 tracks reach 45 nm past a tile
W_FINGER = rule("diff/tap.2", "allfetsstd")   # 420: the narrowest legal finger, the sizing quantum
NETS = {"A": ("ga", "da"), "B": ("gb", "db"), "D": ("s", "s")}   # D: a dummy, every terminal on s


# ------------------------------------------------------------ helpers

def tracks(u, sd_nets, gate_nets) -> dict:
    """net -> met1 track y over MOS instance `u`: s/d nets bottom up, gate nets top down."""
    sd_t, g_t = m1_tracks(u.ports.sd[0]), m1_tracks(u.ports.g[0])[::-1]
    if len(sd_nets) > len(sd_t) or len(gate_nets) > len(g_t):
        raise ValueError(f"{len(sd_nets)} s/d and {len(gate_nets)} gate nets; the tile has {len(sd_t)} and {len(g_t)}")
    return {**dict(zip(sd_nets, sd_t)), **dict(zip(gate_nets, g_t))}


def _hull(pts) -> Rect:
    return Rect(min(x for x, _ in pts), min(y for _, y in pts), max(x for x, _ in pts), max(y for _, y in pts))


def channels(cell) -> list[dict]:
    """Every drawn MOS channel, by strip then x: {strip (index), box (poly ∩ diff), gate,
    left, right (nets of the poly and of the nearest li1 contacts each side; an
    unlabelled node is `n<k>`)}. Strips are the connected diffusions (rla.region)."""
    rows = connect.rows_of(cell)
    net = {}
    for k, c in enumerate(connect.extract(rows)["components"]):
        for s in c["shapes"]:
            net[s] = "+".join(c["nets"]) or f"n{k}"
    named = lambda layer: [(r["name"], Rect(*r["box"])) for r in rows if r["layer"] == layer and r["kind"] == "rect"]
    polys = region.native("union", [r for r in rows if r["layer"] == "diff"])["polygons"]
    strips = sorted((_hull(p[0]) for p in polys), key=lambda s: (-s.t, s.l))
    out = []
    for i, st in enumerate(strips):
        li = {b: net[n] for n, b in named("li1") if overlap(b, st)}
        for name, p in named("poly"):
            ch = overlap(p, st)
            if ch is None:
                continue
            left = max((b for b in li if b.r <= ch.l), key=lambda b: b.r)
            right = min((b for b in li if b.l >= ch.r), key=lambda b: b.l)
            out.append({"strip": i, "box": ch, "gate": net[name], "left": li[left], "right": li[right]})
    return sorted(out, key=lambda c: (c["strip"], c["box"].l))


def strips(chs) -> list[list[dict]]:
    out: dict[int, list] = {}
    for c in chs:
        out.setdefault(c["strip"], []).append(c)
    return list(out.values())


def trails_needed(edges) -> int:
    """Diffusion strips (trails) needed to cover a terminal graph: per connected
    part, half its odd-degree nodes, at least one."""
    parent = {}

    def root(a):
        parent.setdefault(a, a)
        while parent[a] != a:
            a = parent[a]
        return a

    deg: dict[str, int] = {}
    for a, b in edges:
        deg[a], deg[b] = deg.get(a, 0) + 1, deg.get(b, 0) + 1
        parent[root(a)] = root(b)
    parts: dict[str, int] = {}
    for n, d in deg.items():
        parts[root(n)] = parts.get(root(n), 0) + d % 2
    return sum(max(1, odd // 2) for odd in parts.values())


def sequence(strip) -> list[str]:
    """s/d nets along one strip, left to right."""
    return [strip[0]["left"]] + [c["right"] for c in strip]


def gate_moments_check(chs, labels: dict[str, str], order: int, expected: bool) -> dict:
    """Equal normalised moments through `order` of the channels grouped by gate net
    (`labels`: gate net -> label), about the centre of those channels."""
    return points_moments_check({l: [centre(c["box"]) for c in chs if c["gate"] == g] for g, l in labels.items()},
                                order, expected)


# --------------------------------------------------------- bjt-emitter-ratio

@block(io=Io(Emitter=InOut, Base=InOut, Collector=InOut))
class Pnp:
    """The PDK's fixed vertical PNP (`rla.sky130.fixed`): emitter in an n-well base, a p-tap collector ring."""
    name: str = PNP


@layout(Pnp, SKY130)
def pnp_layout(self: Pnp, cell):
    return cell.instance(fixed(self.name), "pnp").io


# Contact rows of the W0p68L0p68 cell (its .mag, 5 nm units × 5): the base n-tap ring's
# top side spans y 2675..3035, the collector p-tap ring's bottom side y 130..635.
BASE_Y, COLLECTOR_Y = 2855 * nm, 380 * nm


@block(io=Io(ea=InOut, eb=InOut, b=InOut, c=InOut))
class PnpRatio:
    """Emitter-ratioed PNPs (bandgap core) on a label pattern, any number of rows: A's emitters are
    `ea`, B's `eb`; common base and collector."""
    rows: tuple


EMITTER = {"A": ("met2", 700 * nm), "B": ("met3", 0 * nm)}   # label -> (strap layer, run above the emitter)


@layout(PnpRatio, SKY130)
def pnp_ratio_layout(self: PnpRatio, cell):
    """Per row: met1 base and collector rails through every unit's ring contact; rows joined by
    met2 columns west of the array. Per label with several units: a via stack on each emitter up
    to its layer (A met2, B met3), a run east to that label's column (A's 700 nm above the emitter,
    clear of B's met2 pad) and the column joining the rows. A single unit's emitter is its pin."""
    units = unit_array(cell, Pnp(), list(self.rows), gap=(200 * nm, 200 * nm), centroid=True)
    every = sorted((u for us in units.values() for u in us), key=site)
    rows = [[u for u in every if site(u)[0] == r] for r in sorted({site(u)[0] for u in every})]
    left, right = every[0].left, max(every, key=lambda u: site(u)[1]).right
    pins = {}
    for k, (net, dy) in enumerate((("b", BASE_Y), ("c", COLLECTOR_Y))):
        x0 = left - 600 * nm * (k + 1) if len(rows) > 1 else rows[0][0].cx
        for r, row in enumerate(rows):
            y = row[0].bottom + dy
            for u in row:
                cell.via(f"{net}.mcon.{u.name}", at=Point(u.cx, y), lo="li1", hi="met1", spec=MCON, size=MCON.cut)
            pins[net] = cell.route(f"{net}.m1.r{r}", at=Point(x0, y), legs=[E(row[-1].cx)], layer="met1",
                                   width=300 * nm, net=net)
            if len(rows) > 1:
                stack(cell, f"{net}.v1.r{r}", Point(x0, y))
        if len(rows) > 1:
            pins[net] = cell.route(f"{net}.m2", at=Point(x0, rows[0][0].bottom + dy),
                                   legs=[S(rows[-1][0].bottom + dy)], layer="met2", width=400 * nm, net=net)
    for k, (lab, us) in enumerate(sorted(units.items())):
        net = f"e{lab.lower()}"
        if len(us) == 1:
            pins[net] = us[0]           # its Emitter port, once solved
            continue
        layer, up = EMITTER[lab]
        x = right + 600 * nm + 800 * nm * k
        for u in us:
            e = u.ports.Emitter.center
            stack(cell, f"{net}.stack.{u.name}", e, "met1", layer)
            pins[net] = wire(cell, f"{net}.{u.name}", e, ([N(e.y + up)] if up.int() else []) + [E(x)], layer, net)
        ys = sorted({site(u)[0] for u in us})
        if len(ys) > 1:
            top, bot = (next(u for u in us if site(u)[0] == j) for j in (ys[0], ys[-1]))
            pins[net] = wire(cell, f"{net}.col", Point(x, top.ports.Emitter.cy + up), [S(bot.ports.Emitter.cy + up)],
                             layer, net)
    cell.solve()
    return Bundle(**{n: p.io.Emitter if hasattr(p, "io") else p.shape for n, p in pins.items()})


def pnp_reference(pdk, rows):
    n = "".join(rows).count
    return reference(pdk, ("ea", "eb", "b", "c"), [(PNP, ("c", "b", "ea"), {}, n("A")),
                                                   (PNP, ("c", "b", "eb"), {}, n("B"))])


def base_centroids(cell) -> dict:
    """label -> mean centre of each unit's base contacts: its licon cuts inside the n-well (the base)
    and off the emitter diffusion, drawn, in the top frame."""
    out: dict[str, list] = {}
    for u in cell.insts:
        if not u.name.startswith("unit."):
            continue
        rows = drawn(cell, u.name)
        well = [r for l, r in rows if l == "nwell"]
        emit = [r for l, r in rows if l == "diff"]
        cuts = [r for l, r in rows if l == "licon1" and any(overlap(r, w) for w in well)
                and not any(overlap(r, e) for e in emit)]
        out.setdefault(u.name.split(".")[1], []).extend(centre(c) for c in cuts)
    return out


def pnp_predicates(rows):
    n = "".join(rows).count
    def preds(cell):
        area: dict[str, int] = {}
        for u in cell.insts:
            if u.name.startswith("unit."):
                label = u.name.split(".")[1]
                area[label] = area.get(label, 0) + region.area([r for r in flatten(u.cell) if r["layer"] == "diff"])
        return [count_check(cell, ("diff",), {"A": n("A"), "B": n("B")}),
                check("emitter area ratio A:B", str(F(n("A"), n("B"))), str(F(area["A"], area["B"])), f"nm²: {area}"),
                moments_check(cell, ("diff",), ["A", "B"], 1, True),
                points_moments_check(base_centroids(cell), 1, True) | {"name": "base contacts: first moments equal"}]
    return preds


def bjt_emitter_ratio(lib, pdk):
    rows = ("AABAA",)
    return lib.layout(PnpRatio(rows)), pnp_reference(pdk, rows), None


bjt_emitter_ratio_predicates = pnp_predicates(("AABAA",))
PTAT, QUAD = ("AAA", "ABA", "AAA"), ("AB", "BA")


# -------------------------------------------------------- mos-folded-fingers

@block(io=Io(d=InOut, g=In, s=InOut, b=InOut))
class FoldedMos:
    """One NMOS folded into `nf` fingers of width `w` on one diffusion (W = nf × w)."""
    nf: int = 4
    w: Length = 1 * um


@layout(FoldedMos, SKY130)
def folded_mos_layout(self: FoldedMos, cell):
    units = unit_array(cell, NmosTile(self.w, self.nf, RIGHT), ["A"], gap=GAP)
    m1 = strap_mos(cell, units, {"A": ("g", "d")})
    b = bulk_ring(cell)
    return Bundle(**{n: r.shape for n, r in m1.items()}, b=b)


def mos_l(w: float, l) -> dict:
    """Reference parameters for one unit of width `w` µm and gate length `l` (a Length)."""
    return dict(w=w, l=l.int() / 1000, nf=1)


def mos_folded_fingers(lib, pdk):
    return lib.layout(FoldedMos()), reference(pdk, ("d", "g", "s", "b"), [(NFET, ("d", "g", "s", "b"), mos(4.0, 4), 1)]), None


def mos_folded_fingers_predicates(cell):
    chs = channels(cell)
    seq = [sequence(s) for s in strips(chs)]
    edges = [(c["left"], c["right"]) for c in chs]
    w = sum(c["box"].t - c["box"].b for c in chs)
    return [check("fingers on one diffusion", [4], [len(s) for s in strips(chs)]),
            check("s/d contacts alternate", [["s", "d", "s", "d", "s"]], seq),
            check("total W, nm", 4000, w, "sum of the channel widths"),
            check("one trail covers the fingers (Euler)", 1, trails_needed(edges), f"edges {edges}")]


# --------------------------------------------------------- diffusion-sharing

def abut(cell, name_a: str, name_b: str, tile):
    """A mirrored copy of `tile` (name_a) and a plain one (name_b), placed so their
    sources (sd[0]) are one contact: the two diffusions abut on the source."""
    a = cell.generate(tile, name_a).orient("MY").free()
    b = cell.generate(tile, name_b).free()
    cell.require(b.ports.sd[0].cx == a.ports.sd[0].cx, b.ports.sd[0].cy == a.ports.sd[0].cy)
    return a, b


@block(io=Io(d1=InOut, d2=InOut, g1=In, g2=In, s=InOut, b=InOut))
class SharedPair:
    """Two NMOS abutted on a shared source diffusion: D1 –A– S –B– D2."""
    w: Length = 1 * um


@layout(SharedPair, SKY130)
def shared_pair_layout(self: SharedPair, cell):
    a, b = abut(cell, "unit.A.0.0", "unit.B.0.1", NmosTile(self.w, 1, RIGHT))
    cell.require(a.ll == cell.origin)
    bulk = bulk_ring(cell)
    return Bundle(d1=a.io.sd[1], d2=b.io.sd[1], g1=a.io.g[0], g2=b.io.g[0], s=a.io.sd[0], b=bulk)


def diffusion_sharing(lib, pdk):
    ref = reference(pdk, ("d1", "d2", "g1", "g2", "s", "b"), [(NFET, ("d1", "g1", "s", "b"), mos(), 1),
                                                              (NFET, ("d2", "g2", "s", "b"), mos(), 1)])
    return lib.layout(SharedPair()), ref, None


def diffusion_sharing_predicates(cell):
    chs = channels(cell)
    a, b = (cell[n] for n in ("unit.A.0.0", "unit.B.0.1"))
    return [check("abutted: one diffusion strip", [2], [len(s) for s in strips(chs)]),
            check("the shared contact is both sources", True, a.io.sd[0].bbox == b.io.sd[0].bbox),
            check("s/d nets along the strip", [["d1", "s", "d2"]], [sequence(s) for s in strips(chs)]),
            check("one trail (Euler)", 1, trails_needed([(c["left"], c["right"]) for c in chs]))]


# ----------------------------------------------------- diffusion-euler-break

@block(io=Io(da=InOut, db=InOut, dc=InOut, de=InOut, ga=In, gb=In, gc=In, ge=In, s=InOut, b=InOut))
class FourOnSource:
    """Four NMOS on one source: two abutted pairs (A|B, C|E) with a diffusion break between."""
    w: Length = 1 * um


@layout(FourOnSource, SKY130)
def four_on_source_layout(self: FourOnSource, cell):
    tile = NmosTile(self.w, 1, RIGHT)
    a, b = abut(cell, "unit.A.0.0", "unit.B.0.1", tile)
    c, e = abut(cell, "unit.C.0.2", "unit.E.0.3", tile)
    cell.require(a.ll == cell.origin, c.left == b.right + GAP[0], c.bottom == a.bottom)
    src = [a.ports.sd[0], c.ports.sd[0]]
    s = strap(cell, "s", src, m1_tracks(src[0])[0], net="s")
    bulk = bulk_ring(cell)
    pins = {f"d{k}": u.io.sd[1] for k, u in zip("abce", (a, b, c, e))}
    pins.update({f"g{k}": u.io.g[0] for k, u in zip("abce", (a, b, c, e))})
    return Bundle(**pins, s=s.shape, b=bulk)


def diffusion_euler_break(lib, pdk):
    ref = reference(pdk, ("da", "db", "dc", "de", "ga", "gb", "gc", "ge", "s", "b"), [
        (NFET, (f"d{k}", f"g{k}", "s", "b"), mos(), 1) for k in "abce"])
    return lib.layout(FourOnSource()), ref, None


def diffusion_euler_break_predicates(cell):
    chs = channels(cell)
    edges = [(c["left"], c["right"]) for c in chs]
    deg = {}
    for x, y in edges:
        deg[x], deg[y] = deg.get(x, 0) + 1, deg.get(y, 0) + 1
    odd = sorted(n for n, d in deg.items() if d % 2)
    return [check("Euler trail through all four devices", False, trails_needed(edges) == 1,
                  f"odd-degree nets {odd}, degrees {deg}"),
            check("diffusion strips = trails needed", trails_needed(edges), len(strips(chs)),
                  f"s/d nets per strip {[sequence(s) for s in strips(chs)]}")]


# --------------------------------------------------------------- series-stack

@block(io=Io(d=InOut, g1=In, g2=In, s=InOut, b=InOut))
class Stack:
    """Two NMOS in series on one diffusion (a cascode): S –g1– X –g2– D, X internal."""
    w: Length = 1 * um


@layout(Stack, SKY130)
def stack_layout(self: Stack, cell):
    t = cell.generate(NmosTile(self.w, 2, LEFT), "stack")   # LEFT: a gate contact per finger
    return Bundle(s=t.io.sd[0], d=t.io.sd[2], g1=t.io.g[0], g2=t.io.g[1], b=bulk_ring(cell))


def series_stack(lib, pdk):
    ref = reference(pdk, ("d", "g1", "g2", "s", "b"), [(NFET, ("x", "g1", "s", "b"), mos(), 1),
                                                       (NFET, ("d", "g2", "x", "b"), mos(), 1)])
    return lib.layout(Stack()), ref, None


def series_stack_predicates(cell):
    chs = channels(cell)
    edges = [(c["left"], c["right"]) for c in chs]
    seq = [sequence(s) for s in strips(chs)]
    x = seq[0][1] if len(seq) == 1 and len(seq[0]) == 3 else None
    nodes = {n for e in edges for n in e}
    return [check("stack on one diffusion: s, X, d", True, x is not None and seq[0][::2] == ["s", "d"], f"{seq}"),
            check("internal node X: degree 2, no pin", (2, False), (sum(e.count(x) for e in edges), x in cell.bundle)),
            check("terminal graph is a tree (a path)", True, len(edges) == len(nodes) - 1 and trails_needed(edges) == 1)]


# ------------------------------------------------------ multirow-mos-centroid

@block(io=Io(da=InOut, db=InOut, ga=In, gb=In, s=InOut, b=InOut))
class MultiRowPair:
    """A common-source NMOS pair over several rows; each row strapped on met1, rows joined on met2,
    in a p-tap ring (the bulk b)."""
    rows: tuple
    w: Length = 1 * um
    l: Length = 150 * nm


@layout(MultiRowPair, SKY130)
def multirow_pair_layout(self: MultiRowPair, cell):
    units = unit_array(cell, NmosTile(self.w, 1, RIGHT, self.l), list(self.rows), gap=(GAP[0], ROW_GAP),
                       centroid=True)
    return finish(cell, strap_mos(cell, units, {k: NETS[k] for k in units}))


def multirow_mos_centroid(lib, pdk):
    rows, l = ("DABBAD", "DBAABD"), pair_l(4, 1000)
    return lib.layout(MultiRowPair(rows, l=l)), pair_ref(pdk, rows, 1.0, l.int() / 1000), None


def multirow_mos_centroid_predicates(cell):
    return [count_check(cell, GATE, {"A": 4, "B": 4, "D": 4}),
            moments_check(cell, GATE, ["A", "B"], 1, True), *practice_checks(cell, "AB")]


# ------------------------------------------------------- well-proximity-match

@block(io=Io(da=InOut, db=InOut, ga=In, gb=In, s=InOut, w=InOut))
class WellPair:
    """A PMOS pair mirrored about the centre of one n-well, its n-tap on the axis."""
    margin: Length = 3 * um      # the drawn well past the tiles' own well: H rule 19, >= 3 µm (moderate class)
    w: Length = 1 * um
    l: Length = 150 * nm


@layout(WellPair, SKY130)
def well_pair_layout(self: WellPair, cell):
    tile = PmosTile(self.w, 1, RIGHT, self.l)
    a = cell.generate(tile, "unit.A.0.0").orient("MY").free()
    b = cell.generate(tile, "unit.B.0.1").free()
    tap = cell.generate(NtapTile(1, 2), "tap").free()
    cell.require(a.ll == cell.origin, b.bottom == a.bottom, tap.cy == a.cy,
                 tap.left == a.right + 500 * nm, b.left == tap.right + 500 * nm)
    m1 = strap_mos(cell, {"A": [a], "B": [b]}, NETS)
    cell.solve()
    even_straps(cell)
    box = bound(rects(cell, "nwell")).expand(self.margin)
    cell.rect("well", (box.r - box.l) * nm, (box.t - box.b) * nm, at=box.ll, layer="nwell", net="w")
    return Bundle(**{n: r.shape for n, r in m1.items()}, w=tap.io.vpb)


def well_proximity_match(lib, pdk):
    l = pair_l(1, 1000)
    return lib.layout(WellPair(l=l)), pair_ref(pdk, ("AB",), 1.0, l.int() / 1000, bulk="w", dev=PFET), None


def well_proximity_match_predicates(cell):
    rows = flatten(cell)
    well = region.native("union", [r for r in rows if r["layer"] == "nwell"])["polygons"]
    wb = _hull(well[0][0] if len(well) == 1 else [(0, 0)])
    dist, gate = {}, {}
    for c in channels(cell):
        d, g = next(x for x in rects(rows, "diff") if overlap(x, c["box"])), c["box"]
        dist[c["gate"]] = {"outer": min(d.l - wb.l, wb.r - d.r), "inner": max(d.l - wb.l, wb.r - d.r),
                           "bottom": d.b - wb.b, "top": wb.t - d.t}
        gate[c["gate"]] = min(g.l - wb.l, wb.r - g.r, g.b - wb.b, wb.t - g.t)
    return [check("one n-well, a rectangle", (1, 1), (len(well), len(well[0]) if well else 0)),
            check("mirrored well-edge distances (A vs B)", True, dist.get("ga") == dist.get("gb"), f"nm: {dist}"),
            check("every gate >= 3 µm from the well edge (H rule 19)", True, min(gate.values()) >= 3000,
                  f"nm: {gate}"),
            *practice_checks(cell, "AB", reach_rule="LU.3", orient=False)]


# ---------------------------------------------------------- lod-stress-match

@block(io=Io(da=InOut, db=InOut, ga=In, gb=In, s=InOut, b=InOut))
class LodPair:
    """Two NMOS on separate equal diffusions, each gate centred in its own, in a p-tap ring."""
    w: Length = 1 * um
    l: Length = 150 * nm


@layout(LodPair, SKY130)
def lod_pair_layout(self: LodPair, cell):
    units = unit_array(cell, NmosTile(self.w, 1, RIGHT, self.l), ["AB"], gap=GAP)
    return finish(cell, strap_mos(cell, units, NETS))


def lod_stress_match(lib, pdk):
    l = pair_l(1, 1000)
    return lib.layout(LodPair(l=l)), pair_ref(pdk, ("AB",), 1.0, l.int() / 1000), None


def lod_stress_match_predicates(cell):
    diffs = rects(cell, "diff")
    sa_sb, size = {}, {}
    for c in channels(cell):
        d = next(x for x in diffs if overlap(x, c["box"]))
        sa_sb[c["gate"]] = (c["box"].l - d.l, d.r - c["box"].r)
        size[c["gate"]] = (d.r - d.l, d.t - d.b)
    return [check("separate diffusions", 2, len(diffs)),
            check("A gate centred (SA = SB)", True, sa_sb["ga"][0] == sa_sb["ga"][1], f"nm {sa_sb['ga']}"),
            check("B gate centred (SA = SB)", True, sa_sb["gb"][0] == sa_sb["gb"][1], f"nm {sa_sb['gb']}"),
            check("equal SA, SB and diffusion size", True, sa_sb["ga"] == sa_sb["gb"] and size["ga"] == size["gb"],
                  f"nm: SA/SB {sa_sb}, size {size}"),
            *practice_checks(cell, "AB")]


# ---------------------------------------------------------- fin-quantization

def fin_quantization(lib, pdk):
    nf = 3
    ref = reference(pdk, ("d", "g", "s", "b"), [(NFET, ("d", "g", "s", "b"), mos(nf * W_FINGER / 1000, nf), 1)])
    return lib.layout(FoldedMos(nf, W_FINGER * nm)), ref, None


def fin_quantization_predicates(cell):
    chs = channels(cell)
    ws = [c["box"].t - c["box"].b for c in chs]
    xs = [centre(c["box"])[0] for c in chs]
    return [check("fingers", 3, len(chs)),
            check(f"every finger is the {W_FINGER} nm quantum (diff/tap.2)", [W_FINGER] * 3, ws),
            check("W is a whole number of fingers", (True, 3), (sum(ws) % W_FINGER == 0, sum(ws) // W_FINGER)),
            check("fingers on one pitch", 1, len({b - a for a, b in zip(xs, xs[1:])}), f"centres {[str(x) for x in xs]}")]


# ------------------------------------------- common-centroid-versus-diffusion

@block(io=Io(da1=InOut, db1=InOut, ga1=In, gb1=In, s1=InOut,
             da2=InOut, db2=InOut, ga2=In, gb2=In, s2=InOut, b=InOut))
class CentroidVsDiffusion:
    """Two common-source pairs: ABBA as one contiguous diffusion (contacts dA S dB S dA),
    and ABAB as four unit diffusions (no finger order shares every abutment)."""
    w: Length = 1 * um


@layout(CentroidVsDiffusion, SKY130)
def centroid_vs_diffusion_layout(self: CentroidVsDiffusion, cell):
    units = unit_array(cell, NmosTile(self.w, 1, RIGHT), ["ABAB"], gap=GAP)
    m2 = strap_mos(cell, units, {"A": ("ga2", "da2"), "B": ("gb2", "db2")}, source="s2")
    t = cell.generate(NmosTile(self.w, 4, LEFT), "abba").free()   # LEFT: gate contacts under t0, t2, t4
    first = units["A"][0]
    cell.require(t.left == first.left, t.bottom == first.top + ROW_GAP)
    p = t.ports
    on = {"s1": [p.sd[1], p.sd[3]], "da1": [p.sd[0], p.sd[4]], "db1": [p.sd[2]],
          "ga1": [p.g[0], p.g[2]], "gb1": [p.g[1]]}
    y = tracks(t, ("s1", "da1", "db1"), ("ga1", "gb1"))
    m1 = {n: strap(cell, f"abba.{n}", ports, y[n], net=n) for n, ports in on.items()}
    b = bulk_ring(cell)
    return Bundle(**{n: r.shape for n, r in {**m1, **m2}.items()}, b=b)


def common_centroid_versus_diffusion(lib, pdk):
    ref = reference(pdk, ("da1", "db1", "ga1", "gb1", "s1", "da2", "db2", "ga2", "gb2", "s2", "b"), [
        (NFET, (f"d{l}{k}", f"g{l}{k}", f"s{k}", "b"), mos(), 2) for k in "12" for l in "ab"])
    return lib.layout(CentroidVsDiffusion()), ref, None


def _shareable(devices) -> bool:
    """Can these devices (each a pair of s/d nets, in order) sit on one diffusion,
    each flipped either way, with every abutment one net? (All 2^n orientations.)"""
    n = len(devices)
    for flips in range(2 ** n):
        ds = [d[::-1] if flips >> i & 1 else d for i, d in enumerate(devices)]
        if all(a[1] == b[0] for a, b in zip(ds, ds[1:])):
            return True
    return False


def common_centroid_versus_diffusion_predicates(cell):
    chs = channels(cell)
    abba = [c for c in chs if c["gate"] in ("ga1", "gb1")]
    abab = [c for c in chs if c["gate"] in ("ga2", "gb2")]
    devices = [(c["left"], c["right"]) for c in abab]
    return [gate_moments_check(abba, {"ga1": "A", "gb1": "B"}, 1, True),
            gate_moments_check(abab, {"ga2": "A", "gb2": "B"}, 1, False),
            check("ABBA: one diffusion, every abutment one net", (1, ["da1", "s1", "db1", "s1", "da1"]),
                  (len(strips(abba)), sequence(abba) if len(strips(abba)) == 1 else None)),
            check("ABAB: some finger orientation shares every abutment", False, _shareable(devices),
                  f"devices' s/d nets {devices}; A|B abutments meet da2|db2 or a drain|s2; "
                  f"drawn as {len(strips(abab))} diffusions")]


# ------------------------------------------------------- orientation-phi-sd

def phi(chs, gate: str, source: str) -> F:
    """H eq 13.61 / Table 13.3: the mean signed current direction of the channels on `gate`:
    +1 where the source is the left contact, −1 where it is the right one."""
    on = [c for c in chs if c["gate"] == gate]
    return F(sum(1 if c["left"] == source else -1 for c in on), len(on))


JOIN = ("s", "da", "db", "ga", "gb")   # met2 column order west of a joined array


def abba_tile(cell, name, tile, outer: str, inner: str, sfx: str, join: bool = False):
    """An nf = 4 `tile` (gate_dir LEFT) as one diffusion d<outer> S d<inner> S d<outer>: the outer
    fingers are `outer`, the inner two `inner`; met1 straps on its own tracks, with `join` each
    starting at its net's met2 column west of the tile (JOIN order, 600 nm apart).
    Returns (instance, net -> strap Route)."""
    t = cell.generate(tile, name).free()
    p, o, i = t.ports, outer.lower(), inner.lower()
    start = {n: p.sd[0].cx - 700 * nm - 600 * nm * k for k, n in enumerate(JOIN)} if join else {}
    on = {f"s{sfx}": [p.sd[1], p.sd[3]], f"d{o}{sfx}": [p.sd[0], p.sd[4]], f"d{i}{sfx}": [p.sd[2]],
          f"g{o}{sfx}": [p.g[0], p.g[2]], f"g{i}{sfx}": [p.g[1]]}
    y = tracks(t, tuple(f"{n}{sfx}" for n in ("s", "da", "db")), tuple(f"{n}{sfx}" for n in ("ga", "gb")))
    return t, {n: strap(cell, f"{name}.{n}", ports, y[n], net=n, start=start.get(n))
               for n, ports in on.items()}


@block(io=Io(da1=InOut, db1=InOut, ga1=In, gb1=In, s1=InOut, da2=InOut, db2=InOut, ga2=In, gb2=In, s2=InOut,
             b=InOut))
class PhiPair:
    """Two common-source NMOS pairs: ABBA on one diffusion with S/D-subscripted contacts
    dA S dB S dA (each device has one finger each way), and A|B abutted on a shared source,
    dA A S B dB (A's current runs opposite to B's)."""
    w: Length = 1 * um
    l: Length = 150 * nm


@layout(PhiPair, SKY130)
def phi_pair_layout(self: PhiPair, cell):
    t, m1 = abba_tile(cell, "abba", NmosTile(self.w, 4, LEFT, self.l), "A", "B", "1")
    a, b = abut(cell, "shared.A", "shared.B", NmosTile(self.w, 1, RIGHT, self.l))
    cell.require(t.ll == cell.origin, a.left == t.left, a.top + 500 * nm == t.bottom)
    bulk = bulk_ring(cell)
    return Bundle(**{n: r.shape for n, r in m1.items()}, da2=a.io.sd[1], db2=b.io.sd[1], ga2=a.io.g[0],
                  gb2=b.io.g[0], s2=a.io.sd[0], b=bulk)


def orientation_phi_sd(lib, pdk):
    l = pair_l(1, 1000)
    p = mos_l(1.0, l)
    ref = reference(pdk, ("da1", "db1", "ga1", "gb1", "s1", "da2", "db2", "ga2", "gb2", "s2", "b"), [
        (NFET, (f"d{x}{k}", f"g{x}{k}", f"s{k}", "b"), p, 2 if k == "1" else 1) for k in "12" for x in "ab"])
    return lib.layout(PhiPair(l=l)), ref, None


def orientation_phi_sd_predicates(cell):
    chs = channels(cell)
    got = {g: phi(chs, g, f"s{g[-1]}") for g in ("ga1", "gb1", "ga2", "gb2")}
    show = {g: str(v) for g, v in got.items()}
    return [check("ABBA, S/D-subscripted: Φ_A = Φ_B", True, got["ga1"] == got["gb1"], f"Φ {show}"),
            check("shared-source A|B: Φ_A = Φ_B", False, got["ga2"] == got["gb2"], f"Φ {show}"),
            gate_moments_check([c for c in chs if c["gate"] in ("ga1", "gb1")], {"ga1": "A", "gb1": "B"}, 1, True)]


# ------------------------------------------------------------ cc-lod-two-row

@block(io=Io(da=InOut, db=InOut, ga=In, gb=In, s=InOut, b=InOut))
class LodRows:
    """A common-source pair as nf = 4 diffusions, one per row: "ABBA" puts A on the outer fingers
    (dA S dB S dA), "BAAB" puts B there; rows joined per net by met2 columns west of the array."""
    rows: tuple
    w: Length = 1 * um
    l: Length = 150 * nm


@layout(LodRows, SKY130)
def lod_rows_layout(self: LodRows, cell):
    tile = NmosTile(self.w, 4, LEFT, self.l)
    ts, straps = [], []
    for r, row in enumerate(self.rows):
        t, m1 = abba_tile(cell, f"row{r}", tile, row[0], row[1], "", len(self.rows) > 1)
        if ts:
            cell.require(t.left == ts[0].left, t.top + 600 * nm == ts[-1].bottom)
        else:
            cell.require(t.ll == cell.origin)
        ts.append(t)
        straps.append(m1)
    pins = dict(straps[0])
    if len(self.rows) > 1:
        for n in JOIN:
            ends = [m[n].start for m in straps]
            for k, e in enumerate(ends):
                stack(cell, f"{n}.via1.{k}", e)
            pins[n] = cell.route(f"{n}.m2", at=ends[0], legs=[S(ends[-1].y)], layer="met2", width=400 * nm, net=n)
    bulk = bulk_ring(cell)
    return Bundle(**{n: r.shape for n, r in pins.items()}, b=bulk)


def sa_sb(cell, gate: str) -> list:
    """Sorted (SA, SB) of every drawn channel on `gate`: gate edge to its diffusion's ends."""
    diffs = rects(cell, "diff")
    out = []
    for c in channels(cell):
        if c["gate"] == gate:
            d = next(x for x in diffs if overlap(x, c["box"]))
            out.append((c["box"].l - d.l, d.r - c["box"].r))
    return sorted(out)


def _lod(rows):
    l = pair_l(2 * len(rows), 1000)
    return lambda lib, pdk: (lib.layout(LodRows(rows, l=l)), pair_ref(pdk, rows, 1.0, l.int() / 1000), None)


def lod_rows_predicates(expected: bool):
    def preds(cell):
        a, b = sa_sb(cell, "ga"), sa_sb(cell, "gb")
        return [check("A and B have the same (SA, SB) multiset", expected, a == b, f"nm: A {a}, B {b}"),
                gate_moments_check(channels(cell), {"ga": "A", "gb": "B"}, 1, True)]
    return preds


# ---------------------------------------------------------- mirror-20-to-1

@block(io=Io(ref=InOut, out=InOut, s=InOut, b=InOut))
class Mirror20:
    """A 20:1 NMOS mirror. Units: the diode-connected reference is four identical fingers in series
    on one diffusion (W/4L), the output five in parallel (5W/L). `scaled`: the wrong way, one
    reference W/(4L) and one output 5W/L, the ratio set by drawn W and L."""
    scaled: bool = False
    w: Length = 1 * um
    l: Length = L_MIRROR


@layout(Mirror20, SKY130)
def mirror20_layout(self: Mirror20, cell):
    if self.scaled:
        r = cell.generate(NmosTile(self.w, 1, RIGHT, self.l * 4), "ref")
        o = cell.generate(NmosTile(self.w * 5, 1, RIGHT, self.l), "out").free()
        tie, rs, rd = r.ports.g[0], [r.ports.sd[0]], r.ports.sd[1]
    else:
        r = cell.generate(NmosTile(self.w, 4, LEFT, self.l), "ref")       # gate contacts under sd 0, 2, 4
        o = cell.generate(NmosTile(self.w, 5, RIGHT, self.l), "out").free()
        tie, rs, rd = r.ports.g[2], [r.ports.sd[0]], r.ports.sd[4]
    cell.require(o.left == r.right + GAP[0], o.bottom == r.bottom)
    cell.strap("ref.tie", tie, rd, layer="li1", net="ref")             # diode: top drain to its gate in li1
    y = tracks(r, ("s", "out"), ("ref",))     # bottom-aligned tiles share their track heights
    p = o.ports
    m1 = {"s": strap(cell, "s", rs + list(p.sd[0::2]), y["s"], net="s"),
          "out": strap(cell, "out", list(p.sd[1::2]), y["out"], net="out"),
          "ref": strap(cell, "ref", list(r.ports.g) + list(p.g), y["ref"], net="ref")}
    bulk = bulk_ring(cell)
    return Bundle(**{n: q.shape for n, q in m1.items()}, b=bulk)


def mirror_20_to_1(scaled):
    def build(lib, pdk):
        blk = Mirror20(scaled)
        w, l = blk.w.int() / 1000, blk.l.int() / 1000
        if scaled:
            rows = [(NFET, ("ref", "ref", "s", "b"), dict(w=w, l=4 * l, nf=1), 1),
                    (NFET, ("out", "ref", "s", "b"), dict(w=5 * w, l=l, nf=1), 1)]
        else:
            chain = ["s", "x1", "x2", "x3", "ref"]
            rows = [(NFET, (d, "ref", s_, "b"), dict(w=w, l=l, nf=1), 1) for s_, d in zip(chain, chain[1:])]
            rows.append((NFET, ("out", "ref", "s", "b"), dict(w=w, l=l, nf=1), 5))
        return lib.layout(blk), reference(pdk, ("ref", "out", "s", "b"), rows), None
    return build


def mirror_20_predicates(scaled):
    def preds(cell):
        chs = channels(cell)
        size = sorted({(c["box"].r - c["box"].l, c["box"].t - c["box"].b) for c in chs})
        ref = [c for c in chs if {c["left"], c["right"]} != {"s", "out"}]
        out = [c for c in chs if {c["left"], c["right"]} == {"s", "out"}]
        ratio = (sum(F(c["box"].t - c["box"].b, c["box"].r - c["box"].l) for c in out)
                 * sum(F(c["box"].r - c["box"].l, c["box"].t - c["box"].b) for c in ref))
        return [check("mirror ratio (Σ W/L out × Σ L/W reference, drawn)", "20", str(ratio),
                      f"{len(ref)} reference and {len(out)} output fingers"),
                check("every finger the same unit (L, W)", not scaled, len(size) == 1, f"nm (L, W): {size}"),
                check("reference fingers in series on one diffusion", (not scaled, 1),
                      (len(ref) == 4 and all(c["strip"] == ref[0]["strip"] for c in ref), len(strips(out))),
                      f"reference s/d nets {[sequence(x) for x in strips(ref)]}")]
    return preds


# ------------------------------------------------------- sensefet-placement

@block(io=Io(d=InOut, g=In, s=InOut, ss=InOut, b=InOut))
class SenseFet:
    """An NMOS of `nf` fingers on one diffusion with a sense device inside it: the source contacts
    `sense` (even s/d indices) are the sense source ss, every other source s; drain and gate shared."""
    sense: tuple = (6, 18)
    nf: int = 24
    w: Length = 1 * um


@layout(SenseFet, SKY130)
def sensefet_layout(self: SenseFet, cell):
    t = cell.generate(NmosTile(self.w, self.nf, RIGHT), "fet")
    p = t.ports
    on = {"s": [q for k, q in enumerate(p.sd) if k % 2 == 0 and k not in self.sense],
          "ss": [p.sd[k] for k in self.sense], "d": list(p.sd[1::2]), "g": list(p.g)}
    y = tracks(t, ("s", "ss", "d"), ("g",))
    m1 = {n: strap(cell, n, ports, y[n], net=n) for n, ports in on.items()}
    bulk = bulk_ring(cell)
    return Bundle(**{n: q.shape for n, q in m1.items()}, b=bulk)


def sensefet(sense):
    def build(lib, pdk):
        blk = SenseFet(sense)
        n_sense = sum((k > 0) + (k < blk.nf) for k in sense)
        ref = reference(pdk, ("d", "g", "s", "ss", "b"), [(NFET, ("d", "g", "s", "b"), mos(), blk.nf - n_sense),
                                                          (NFET, ("d", "g", "ss", "b"), mos(), n_sense)])
        return lib.layout(blk), ref, None
    return build


def sensefet_predicates(good: bool):
    def preds(cell):
        chs = channels(cell)
        xs = [centre(c["box"])[0] for c in chs]
        lo, hi = min(xs), max(xs)
        mid, quarter = (lo + hi) / 2, (hi - lo) / 4
        sense = [(centre(c["box"])[0], c) for c in chs if "ss" in (c["left"], c["right"])]
        halves = [[x for x, _ in sense if x < mid], [x for x, _ in sense if x > mid]]
        at = [sum(h) / len(h) - mid if h else None for h in halves]
        pitch = xs[1] - xs[0]
        quarter_ok = all(a is not None and abs(abs(a) - quarter) <= pitch for a in at)
        return [check("main : sense fingers", "20:4" if good else "22:2", f"{len(chs) - len(sense)}:{len(sense)}"),
                check("no sense finger at either end of the device", good, lo not in [x for x, _ in sense]
                      and hi not in [x for x, _ in sense]),
                check("sense halves at ±¼ of the span from the centre (within a finger pitch)", good, quarter_ok,
                      f"offsets {[str(a) for a in at]} nm, ¼ span {quarter} nm"),
                check("sense centroid on the device centre", True, sum(x for x, _ in sense) / len(sense) == mid)]
    return preds


# ------------------------------------------------------- power-mos-bus-feed

STRIP = 260 * nm          # met1 per finger over a 170 nm s/d li1: met1.2 140 to the next at the 430 pitch


@block(io=Io(d=InOut, g=In, s=InOut, b=InOut))
class PowerMos:
    """A wide NMOS with met1 down every s/d finger and two perpendicular met2 buses, S over the lower
    half and D over the upper half, a via1 array wherever a finger meets its own bus. The S lead
    leaves the bus at the west end; the D lead at the east end (`opposite`) or the west (same end)."""
    opposite: bool = True
    nf: int = 20
    w: Length = 5 * um


@layout(PowerMos, SKY130)
def power_mos_layout(self: PowerMos, cell):
    t = cell.generate(NmosTile(self.w, self.nf, RIGHT), "fet")
    sd = t.io.sd
    lo, hi = sd[0].bbox.b, sd[0].bbox.t
    mid = (lo + hi) // 2 // 5 * 5
    west, east = sd[0].bbox.l - 1000, sd[-1].bbox.r + 1000
    bus = {"s": (lo + 100, mid - 100), "d": (mid + 100, hi - 100)}
    met2 = {n: cell.draw(Shape("met2", Rect(sd[0].bbox.l - 100, b, sd[-1].bbox.r + 100, t_), net=n, name=f"{n}.bus"))
            for n, (b, t_) in bus.items()}
    for k, port in enumerate(sd):
        net, x = ("s" if k % 2 == 0 else "d"), port.bbox.l + 85
        cell.draw(Shape("met1", Rect(x - STRIP.int() // 2, lo, x + STRIP.int() // 2, hi), net=net, name=f"m1.{k}"))
        for j, y in enumerate(range(lo + 200, hi - 145, 360)):
            h = MCON.cut.int() // 2
            cell.draw(Shape("mcon", Rect(x - h, y - h, x + h, y + h), net=net, name=f"mcon.{k}.{j}"))
        b_, t_ = bus[net]
        for j, y in enumerate(range(b_ + 130, t_ - 129, 320)):      # via.1a 150, via.2 170, 55 enclosed
            cell.draw(Shape("via", Rect(x - 75, y - 75, x + 75, y + 75), net=net, name=f"via1.{k}.{j}"))
    lead = {"s": (west, sd[0].bbox.l - 100), "d": (sd[-1].bbox.r + 100, east) if self.opposite else (west, sd[0].bbox.l - 100)}
    pins = {n: cell.draw(Shape("met2", Rect(l, bus[n][0], r, bus[n][1]), net=n, name=f"{n}.lead")) for n, (l, r) in lead.items()}
    g = strap(cell, "g", list(t.ports.g), tracks(t, (), ("g",))["g"], net="g")
    bulk = bulk_ring(cell)
    return Bundle(**pins, g=g.shape, b=bulk)


def power_mos(opposite):
    def build(lib, pdk):
        blk = PowerMos(opposite)
        w = blk.w.int() / 1000 * blk.nf
        return lib.layout(blk), reference(pdk, ("d", "g", "s", "b"), [(NFET, ("d", "g", "s", "b"), mos(w, blk.nf), 1)]), None
    return build


def power_mos_predicates(opposite):
    def preds(cell):
        rows = flatten(cell)
        lead = {n: next(Rect(*r["box"]) for r in rows if r["name"] == f"{n}.lead") for n in "sd"}
        feed = {n: F(b.l + b.r, 2) for n, b in lead.items()}
        strip_x = {int(r["name"].split(".")[1]): (F(r["box"][0] + r["box"][2], 2), r["net"])
                   for r in rows if r["layer"] == "met1" and r["name"].startswith("m1.")}
        path = []
        for k in range(len(strip_x) - 1):
            (xa, na), (xb, nb) = strip_x[k], strip_x[k + 1]
            xs, xd = (xa, xb) if na == "s" else (xb, xa)
            path.append(abs(xs - feed["s"]) + abs(xd - feed["d"]))
        pitch = strip_x[1][0] - strip_x[0][0]
        spread = max(path) - min(path)
        return [check("S and D leads at opposite ends of the buses", opposite,
                      (feed["s"] < strip_x[0][0]) != (feed["d"] < strip_x[0][0]), f"lead centres x {feed}"),
                check("every finger sees the same bus length S lead → finger → D lead (± one pitch)", opposite,
                      spread <= 2 * pitch, f"spread {spread} nm over {len(path)} fingers, pitch {pitch} nm"),
                check("a via1 column into its own bus on every s/d finger", len(strip_x),
                      len({r["name"].split(".")[1] for r in rows if r["layer"] == "via" and r["name"].startswith("via1.")}))]
    return preds


#: Real circuits for atlas cases of this category (scripts/render_real.py, the site, tests/test_real_circuits.py).
REAL = {
    "bjt-emitter-ratio": {
        "title": "4:1 PNP emitter ratio, AABAA",
        "about": "Five of the PDK's fixed sky130_fd_pr__rf_pnp_05v5_W0p68L0p68 cells (rla.sky130.fixed, kept as "
                 "the PDK's GDS structure) in a row AABAA, centroids required equal in the solver. met1 rails "
                 "join every base (the n-tap ring's top side) and every collector (the p-tap ring's bottom side); "
                 "a met2 strap with via1 stacks joins the four A emitters; B's emitter is its own pin.",
        "build": bjt_emitter_ratio,
        "show": ("Pnp", "pnp_layout", "PnpRatio", "pnp_ratio_layout", "bjt_emitter_ratio"),
        "expect": CLEAN,
        "predicates": bjt_emitter_ratio_predicates,
    },
    "ptat-bjt-8-to-1": {
        "title": "8:1 PTAT PNP array, eight around one",
        "about": "Hastings 3e §10.2.3, Fig 10.24B (and §10.3.1 rules 1–6): the bandgap's 8:1 emitter ratio as a 3 × 3 "
                 "array of identical sky130_fd_pr__rf_pnp_05v5_W0p68L0p68 cells (rla.sky130.fixed), the unit B in the "
                 "centre and the eight A around it, centroids required equal in the solver. Ratios come from unit "
                 "count only (one cell size). Per row, met1 rails join the bases and the collectors, joined across rows "
                 "by met2 columns west of the array; A's emitters run on met2 to a column east of it; B's emitter is "
                 "its own pin. LVS sees eight A against one B (ΔV_BE = kT/q·ln 8 ≈ 54 mV; not simulated here).",
        "build": lambda lib, pdk: (lib.layout(PnpRatio(PTAT)), pnp_reference(pdk, PTAT), None),
        "show": ("PnpRatio", "pnp_ratio_layout", "pnp_reference", "base_centroids"),
        "expect": CLEAN,
        "predicates": pnp_predicates(PTAT),
    },
    "orientation-phi-sd": {
        "title": "Current direction Φ: S/D-subscripted ABBA vs a shared-source pair",
        "about": "Hastings 3e Table 13.3 and Fig 13.57 (eq 13.61; rule 7): matched devices need the same mean current "
                 "direction Φ, not just the same channel axis, because tilted implants and stress act on it. Top: one "
                 "NmosTile(nf = 4) as dA S dB S dA, so A and B each have one finger conducting each way (Φ_A = Φ_B = 0) "
                 "and a common centroid with no diffusion break. Below: the usual space saver, A and B abutted on a "
                 "shared source, dA A S B dB, where A's current runs opposite to B's (Φ_A = −Φ_B; expected negative). "
                 "L = 5.8 µm (Table 13.4 area). Φ is read from the drawn channels and the nets of the contacts beside them.",
        "build": orientation_phi_sd,
        "show": ("phi", "abba_tile", "PhiPair", "phi_pair_layout", "orientation_phi_sd"),
        "expect": CLEAN,
        "predicates": orientation_phi_sd_predicates,
    },
    "cc-lod-two-row": {
        "title": "LOD: ABBA over BAAB in two diffusions",
        "about": "Karmokar et al., CC review §V-A Fig 9, and Hastings 3e §13.2.2 (LOD, rule 12): in one shared "
                 "diffusion dA S dB S dA the outer fingers (A) sit next to the trench and the inner ones (B) do not, so "
                 "SA/SB differ between the devices even though the centroids match. Two rows with the roles swapped, "
                 "ABBA over BAAB, give A and B the same multiset of (SA, SB). Each row is an NmosTile(nf = 4, "
                 "L = 1.45 µm: Table 13.4 area over four fingers) strapped on met1 and joined per net by met2 columns. "
                 "cc-lod-single-row is the one-row version.",
        "build": _lod(("ABBA", "BAAB")),
        "show": ("abba_tile", "LodRows", "lod_rows_layout", "sa_sb"),
        "expect": CLEAN,
        "predicates": lod_rows_predicates(True),
    },
    "cc-lod-single-row": {
        "title": "LOD: ABBA in one diffusion (wrong way)",
        "about": "The wrong way of cc-lod-two-row (Karmokar et al. §V-A Fig 9; Hastings 3e §13.2.2): one NmosTile(nf = 4) "
                 "as dA S dB S dA. Centroids match, DRC and LVS are clean, but A's fingers are the outer ones and B's the "
                 "inner ones, so their (SA, SB) differ (expected negative): a stress mismatch the SKY130 BSIM LOD model "
                 "(saref, kvth0) does see.",
        "build": _lod(("ABBA",)),
        "show": ("abba_tile", "LodRows", "lod_rows_layout", "sa_sb"),
        "expect": CLEAN,
        "predicates": lod_rows_predicates(False),
    },
    "mirror-20-to-1-units": {
        "title": "20:1 NMOS mirror from identical units",
        "about": "Hastings 3e §13.2.1, Fig 13.41 (rule 1: ratios from identical units): a 20:1 mirror where every finger "
                 "is the same NmosTile unit (w = 1 µm, L = 8.1 µm, Table 13.5): the diode-connected reference is four "
                 "units in series on one diffusion (W/4L; the internal nodes are contacted but unconnected), the "
                 "output five in parallel (5W/L), so the ratio is 5 × 4 = 20 with no scaled dimension. Gates, sources "
                 "and outputs on met1 straps, the reference's top drain tied to its gate in li1; a p-tap ring is the "
                 "bulk. LVS checks the series chain and the five parallel units.",
        "build": mirror_20_to_1(False),
        "show": ("Mirror20", "mirror20_layout", "mirror_20_to_1"),
        "expect": CLEAN,
        "predicates": mirror_20_predicates(False),
    },
    "mirror-20-to-1-scaled": {
        "title": "20:1 NMOS mirror by scaled W and L (wrong way)",
        "about": "The wrong way of mirror-20-to-1-units (Hastings 3e §13.2.1, rule 1): the same 20:1 drawn as one "
                 "reference of W = 1 µm, L = 32.4 µm and one output of W = 5 µm, L = 8.1 µm. DRC and LVS are clean and "
                 "the drawn ratio is 20, but the units differ, so width and length bias (and their mismatch) no longer "
                 "cancel between the devices (expected negative).",
        "build": mirror_20_to_1(True),
        "show": ("Mirror20", "mirror20_layout", "mirror_20_to_1"),
        "expect": CLEAN,
        "predicates": mirror_20_predicates(True),
    },
    "sensefet-placement": {
        "title": "SenseFET inside a 24-finger NMOS",
        "about": "Hastings 3e §13.1.4, Figs 13.20–13.21 and §14.1.3: the sense device of a current-sensing FET "
                 "is made of whole fingers of the power device, never the outermost, split into two halves placed "
                 "symmetrically about mid-span so gradients and edge effects cancel. One NmosTile(w = 1 µm, nf = 24): "
                 "the source contacts at ±¼ of the span (s/d indices 6 and 18, two fingers each) are the sense source "
                 "ss on their own met1 strap; drain and gate are shared. LVS sees 20 main against 4 sense fingers. "
                 "(A separate Kelvin tap on the main source is not drawn: Netgen would see it as the same net.)",
        "build": sensefet((6, 18)),
        "show": ("SenseFet", "sensefet_layout", "sensefet"),
        "expect": CLEAN,
        "predicates": sensefet_predicates(True),
    },
    "sensefet-outermost": {
        "title": "SenseFET on the outermost fingers (wrong way)",
        "about": "The wrong way of sensefet-placement (Hastings 3e Figs 13.20–13.21): the sense source on the two end "
                 "contacts (s/d indices 0 and 24), one end finger each. DRC and LVS are clean (22:2), the sense centroid "
                 "is still central, but the sense fingers see the device's edge (LOD, etch, temperature) and not the "
                 "mid-span average (expected negative).",
        "build": sensefet((0, 24)),
        "show": ("SenseFet", "sensefet_layout", "sensefet"),
        "expect": CLEAN,
        "predicates": sensefet_predicates(False),
    },
    "power-mos-bus-feed": {
        "title": "Power NMOS: met1 fingers, met2 buses fed from opposite ends",
        "about": "Hastings 3e §13.1.1, Fig 13.2 and Fig 13.6B (App. E, rule of one-third): a wide NMOS (NmosTile "
                 "w = 5 µm, nf = 20, W = 100 µm) with met1 down every source and drain finger and two perpendicular "
                 "met2 buses over it, S over the lower half and D over the upper, via1 arrays where a finger meets its "
                 "own bus. The S lead leaves at the west end and the D lead at the east end, so the bus length from "
                 "lead to finger to lead is the same for every finger (± one pitch) and the current spreads evenly. "
                 "power-mos-same-end is the wrong way.",
        "build": power_mos(True),
        "show": ("PowerMos", "power_mos_layout", "power_mos"),
        "expect": CLEAN,
        "predicates": power_mos_predicates(True),
    },
    "power-mos-same-end": {
        "title": "Power NMOS fed from one end (wrong way)",
        "about": "The wrong way of power-mos-bus-feed (Hastings 3e Fig 13.6A vs 13.6B): the same device with both leads "
                 "at the west end. DRC and LVS are clean, but the fingers nearest the leads see a short bus path and the "
                 "far ones twice the bus length, so the current crowds at the lead end and R_on rises (expected "
                 "negative; the predicate measures the path spread on the drawn leads and fingers).",
        "build": power_mos(False),
        "show": ("PowerMos", "power_mos_layout", "power_mos"),
        "expect": CLEAN,
        "predicates": power_mos_predicates(False),
    },
    "bjt-cross-quad": {
        "title": "Cross-coupled PNP quad, AB / BA",
        "about": "Hastings 3e §10.2, Fig 10.23: a matched PNP pair as a cross-coupled quad, A on one diagonal and B on "
                 "the other, so the emitters and the base contacts both have a common centroid. Four identical "
                 "rf_pnp_05v5_W0p68L0p68 cells; bases and collectors on met1 rails per row joined by met2 columns; A's "
                 "emitters on met2 (run 0.7 µm above the emitter, clear of B's via pad), B's on met3, each to its own "
                 "column east of the array. The collector is the substrate in SKY130, so this is a diode-connected "
                 "pair (a true differential-pair quad is not possible).",
        "build": lambda lib, pdk: (lib.layout(PnpRatio(QUAD)), pnp_reference(pdk, QUAD), None),
        "show": ("PnpRatio", "pnp_ratio_layout", "pnp_reference", "base_centroids"),
        "expect": CLEAN,
        "predicates": pnp_predicates(QUAD),
    },
    "mos-folded-fingers": {
        "title": "Four-finger NMOS, W = 4 µm",
        "about": "One NmosTile(w = 1 µm, nf = 4): four gates on one diffusion, s/d contacts alternating source "
                 "and drain, sources and drains each strapped on met1. The reference is one device, W = 4 µm, nf = 4; "
                 "Netgen merges the four extracted fingers and compares the total W (a 3 µm reference fails).",
        "build": mos_folded_fingers,
        "show": ("FoldedMos", "folded_mos_layout", "mos_folded_fingers"),
        "expect": CLEAN,
        "predicates": mos_folded_fingers_predicates,
    },
    "diffusion-sharing": {
        "title": "Two NMOS sharing a source diffusion",
        "about": "Two NmosTile(w = 1 µm, nf = 1), one mirrored, required by the solver to put their source "
                 "contacts on the same spot: the diffusions abut on the source, D1 –A– S –B– D2. The predicates "
                 "read the strip and its contact nets back from the drawn layout.",
        "build": diffusion_sharing,
        "show": ("abut", "SharedPair", "shared_pair_layout", "diffusion_sharing"),
        "expect": CLEAN,
        "predicates": diffusion_sharing_predicates,
    },
    "diffusion-euler-break": {
        "title": "Four NMOS on one source: a diffusion break",
        "about": "Four NMOS (A, B, C, E) share a source; each has its own drain and gate. The terminal graph has "
                 "four odd-degree nets (each drain), so no single trail exists: two abutted pairs A|B and C|E, a "
                 "diffusion break between them, the two source contacts strapped on met1.",
        "build": diffusion_euler_break,
        "show": ("FourOnSource", "four_on_source_layout", "diffusion_euler_break"),
        "expect": CLEAN,
        "predicates": diffusion_euler_break_predicates,
    },
    "series-stack": {
        "title": "Two-high NMOS stack",
        "about": "One NmosTile(w = 1 µm, nf = 2, gate contacts LEFT, one per finger) used as a series stack: the "
                 "middle contact is the internal node X, with no pin; the outer ones are S and D.",
        "build": series_stack,
        "show": ("Stack", "stack_layout", "series_stack"),
        "expect": CLEAN,
        "predicates": series_stack_predicates,
    },
    "multirow-mos-centroid": {
        "title": "Two-row NMOS pair, ABBA / BAAB",
        "about": "Eight NmosTile(w = 1 µm, nf = 1, L = 1.45 µm: 5.8 µm² per device, Hastings Table 13.4 "
                 "minimal-class voltage matching) units on ABBA / BAAB with equal centroids required in the solver, "
                 "a full dummy at each row end (H rule 12). Each row has its own met1 straps (s, da, db, ga, gb), run "
                 "across the whole row so every gate has the same metal over it (H rule 17, minimal class); every "
                 "net's rows meet in a met2 column west of the array (`strap_mos`). A p-tap ring is the bulk.",
        "build": multirow_mos_centroid,
        "show": ("MultiRowPair", "multirow_pair_layout", "multirow_mos_centroid"),
        "expect": CLEAN,
        "predicates": multirow_mos_centroid_predicates,
    },
    "well-proximity-match": {
        "title": "PMOS pair mirrored in one n-well",
        "about": "Two PmosTile(w = 1 µm, nf = 1, L = 5.8 µm: Hastings Table 13.4 area), B the mirror image of A, an "
                 "n-tap on the axis between them, and one n-well drawn 3 µm past the tiles' own wells, so every gate "
                 "is at least 3 µm from the well edge (H §13.2.2 and rule 19, moderate class) and the distances are "
                 "mirrored. Well-edge distances are measured from each device's diffusion and gate to the merged "
                 "n-well. The mirror reverses the current direction of B (H Table 13.3; see orientation-phi-sd).",
        "build": well_proximity_match,
        "show": ("WellPair", "well_pair_layout", "well_proximity_match"),
        "expect": CLEAN,
        "predicates": well_proximity_match_predicates,
    },
    "lod-stress-match": {
        "title": "Two NMOS on equal separate diffusions",
        "about": "Two NmosTile(w = 1 µm, nf = 1, L = 5.8 µm: Hastings Table 13.4 area) on separate diffusions; the "
                 "generator centres each gate in its diffusion, so SA = SB on both (H §13.2.2: equal SA/SB on every "
                 "finger). SA and SB (gate to diffusion edge) are measured on the drawn channel and diffusion; the "
                 "straps cross both devices alike (H rule 17) and a p-tap ring is the bulk.",
        "build": lod_stress_match,
        "show": ("LodPair", "lod_pair_layout", "lod_stress_match"),
        "expect": CLEAN,
        "predicates": lod_stress_match_predicates,
    },
    "fin-quantization": {
        "title": "Finger quantization: W = 3 × 0.42 µm",
        "about": "SKY130 is planar, so the case is finger quantization: an NmosTile with three fingers of the "
                 "narrowest legal width (diff/tap.2, 0.42 µm) gives W = 1.26 µm; any other W is a different "
                 "finger count or width.",
        "build": fin_quantization,
        "show": ("FoldedMos", "folded_mos_layout", "fin_quantization"),
        "expect": CLEAN,
        "predicates": fin_quantization_predicates,
    },
    "common-centroid-versus-diffusion": {
        "title": "ABBA contiguous versus ABAB broken",
        "about": "Two common-source NMOS pairs. ABBA is one NmosTile(nf = 4) with contacts dA S dB S dA: common "
                 "centroid and no break, because every abutment is one net. ABAB has no common centroid, and "
                 "no finger orientation makes its abutments agree (an A|B junction meets dA|dB or a drain|S), so "
                 "it is drawn as four unit diffusions.",
        "build": common_centroid_versus_diffusion,
        "show": ("CentroidVsDiffusion", "centroid_vs_diffusion_layout", "common_centroid_versus_diffusion"),
        "expect": CLEAN,
        "predicates": common_centroid_versus_diffusion_predicates,
    },
}


# ------------------------------------------------------- butted source taps
# Hastings 3e §12.2.8 Fig 12.25: sectioned transistors with backgate contacts abutting the source
# fingers at the ends of the array (MosTile `butt`): the bulk tap shares the source's li1 strip.

@block(io=Io(d=InOut, g=In, VSS=InOut))
class ButtedNmos:
    """An NMOS (drain d, gate g, source VSS) whose bulk is butted p-taps at the `butt` ends."""
    nf: int = 2
    butt: str = "source"
    w: Length = 2 * um


@layout(ButtedNmos, SKY130)
def butted_nmos_layout(self: ButtedNmos, cell):
    units = unit_array(cell, NmosTile(self.w, self.nf, RIGHT, butt=self.butt), ["N"], gap=(0 * nm, 0 * nm))
    m1 = strap_mos(cell, units, {"N": ("g", "d")}, source="VSS")
    cell.solve()
    return Bundle(**{k: r.shape for k, r in m1.items()})


def _butted_reference(pdk, blk: ButtedNmos):
    return reference(pdk, ("d", "g", "VSS"), [(NFET, ("d", "g", "VSS", "VSS"), mos(blk.w.int() / 1000 * blk.nf, blk.nf), 1)])


def butted_source_tap(lib, pdk):
    blk = ButtedNmos()
    return lib.layout(blk), _butted_reference(pdk, blk), None


def butted_tap_on_drain(lib, pdk):
    blk = ButtedNmos(nf=1, butt="drain")
    return lib.layout(blk), _butted_reference(pdk, blk), None


def _butt_checks(cell, ends: list, bulk: list) -> list[dict]:
    u = cell["unit.N.0.0"]
    diff = next(r for _, r in drawn(cell, u.name, layer="diff"))
    taps = [r for _, r in drawn(cell, u.name, layer="tap")]
    sd = [s.bbox for s in u.io.sd]
    kind = []
    for t in taps:
        edge = diff.l if t.r == diff.l else diff.r if t.l == diff.r else None
        end = min(range(len(sd)), key=lambda k: abs((sd[k].l + sd[k].r) // 2 - (edge if edge is not None else 0)))
        kind.append(None if edge is None else "source" if end % 2 == 0 else "drain")
    n, p = rects(cell, "nsdm"), rects(cell, "psdm")
    edges = [diff.l if t.r == diff.l else diff.r for t in taps]
    split = region.area(region.intersect(n, p)) == 0 and all(any(e in (q.l, q.r) for q in p) for e in edges)
    rows, out, of = components(cell)
    ks = {component_of(rows, of, Shape("tap", t)) for t in taps}
    nets = sorted({n for k in ks if k is not None for n in out["components"][k]["nets"]}) + ([] if len(ks) == 1 else ["(split)"])
    return [check("a tap abuts the diffusion at each end it is butted to; that end's outer track is", ends, kind,
                  "per tap: the s/d kind of the track at the abutting diffusion edge"),
            check("psdm and nsdm split at the butting edge (no overlap)", True, split),
            check("bulk (the butted taps) is one conductor with", bulk, nets,
                  "nets of the taps' component (rla.connect through licon and li1)")]


def butted_source_tap_predicates(cell):
    return _butt_checks(cell, ["source", "source"], ["VSS"])


def butted_tap_on_drain_predicates(cell):
    return _butt_checks(cell, ["drain"], ["d"])


REAL.update({
    "butted-source-tap": {
        "title": "Butted source taps",
        "about": "Hastings 3e §12.2.8 Fig 12.25: a sectioned transistor whose backgate contacts abut the source "
                 "fingers. An NmosTile(w = 2 µm, nf = 2, butt = \"source\"): S-D-S, a p-tap abutting the diffusion "
                 "at both source ends, its licon column licon.5b (60 nm) from the butting edge and licon.7 from its "
                 "far edge (350 nm long, over diff/tap.4's 290), its li1 run over the source track so tap and source "
                 "share one li1 strip; nsdm and psdm split at the butting edge, and the end gates stay poly.6 (300 nm) "
                 "from the tap. The bulk is the source, VSS, with no separate tap.",
        "build": butted_source_tap,
        "show": ("ButtedNmos", "butted_nmos_layout", "butted_source_tap"),
        "expect": CLEAN,
        "predicates": butted_source_tap_predicates,
    },
    "butted-tap-on-drain": {
        "title": "Butted tap on a drain (wrong way)",
        "about": "Hastings 3e §12.2.8 Fig 12.25, the wrong way: a one-finger NmosTile with its tap butted to the "
                 "drain end (butt = \"drain\"). DRC passes (the butting rules do not know which end is the source); "
                 "the tap shorts the bulk to the drain, so LVS against the reference's bulk on VSS fails.",
        "build": butted_tap_on_drain,
        "show": ("ButtedNmos", "butted_tap_on_drain"),
        "expect": {"drc": "clean", "lvs": {"mismatch": "the butted tap ties the bulk to the drain d, not VSS"}},
        "predicates": butted_tap_on_drain_predicates,
    },
})
