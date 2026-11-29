"""Vias on real SKY130: cut arrays between the nets of real devices.

    cell = lib.layout(MaxFit())      # drain of A to gate of B: met1 pads, a met2 strap, max-fit via1 arrays

Cut rules are the PDK's (mcon 170/190, via 150/170, via2 200/200; enclosures
from rla.sky130 rules). The predicates count and measure the drawn cuts. The
wires and cuts are real_common's.
"""
from rla import Bundle, In, InOut, Io, Length, Point, Rect, Shape, block, check, flatten, layout, nm, um
from rla.route import E, N, S
from rla.sky130 import RIGHT, SKY130, NmosTile, PtapTile, cut

from real_common import (CLEAN, MCON, NFET, check as pred, component_of, components, cuts, joined_check, m1_tracks,
                         mos, reference, ring_checks, stack, tap_ring, vss_tap, wire)

VIA1 = dict(cut=cut("VIA1")[1] * nm, space=cut("VIA1")[2] * nm, layer="via")    # 150 / 170
V1_ENC = 85 * nm        # via.5a / met2.5: the one-direction enclosure, kept on every side


def two_devices(cell, apart=3 * um):
    """NMOS A at the origin and NMOS B `apart` to its right, B's gate contact centred on the
    height of A's middle drain track, and a p-tap ("ptap") 270 nm left of A for the bulk."""
    a = cell.generate(NmosTile(1 * um, 1, RIGHT), "A")
    b = cell.generate(NmosTile(1 * um, 1, RIGHT), "B").free()
    d = a.ports.sd[1]
    cell.require(b.left == a.right + apart, b.ports.g[0].cy == m1_tracks(d)[1])
    tap = cell.generate(PtapTile(1, 1), "ptap").free()       # the bulk: a contacted p-tap, never the p-well
    cell.require(tap.right == a.left - 270 * nm, tap.cy == a.cy)
    return a, b


def drain_to_gate_reference(pdk, ports=("ga", "sa", "db", "sb", "sub"), bulk="sub"):
    """A's drain on B's gate: net x."""
    return reference(pdk, ports, [(NFET, ("x", "ga", "sa", bulk), mos(), 1), (NFET, ("db", "x", "sb", bulk), mos(), 1)])


def cut_grid(rows, layer, inside: Rect):
    """(columns, rows, cut boxes) of the `layer` cuts whose centres lie in `inside`."""
    def within(b):
        return inside.l <= (b[0] + b[2]) / 2 <= inside.r and inside.b <= (b[1] + b[3]) / 2 <= inside.t
    boxes = [r["box"] for r in rows if r["layer"] == layer and within(r["box"])]
    return len({b[0] for b in boxes}), len({b[1] for b in boxes}), boxes


# ------------------------------------------------------------- max fit

PAD = 1200 * nm


@block(io=Io(ga=In, sa=InOut, db=InOut, sb=InOut, sub=InOut))
class MaxFit:
    """A's drain to B's gate: a met1 pad on each (mcons, max fit in li1 ∩ pad), one met2 strap
    over both pads, and the largest centred via1 array in each pad ∩ strap (`cell.vias`)."""


@layout(MaxFit, SKY130)
def max_fit_layout(self: MaxFit, cell):
    a, b = two_devices(cell)
    cell.solve()
    y = (b.io.g[0].bbox.b + b.io.g[0].bbox.t) // 2        # B's gate centre = A's drain track
    pads = []
    for li, name in ((a.io.sd[1], "padA"), (b.io.g[0], "padB")):
        pad = cell.draw(_rect("met1", (li.bbox.l + li.bbox.r) // 2, y, PAD.int(), PAD.int(), "x", name))
        cell.vias(f"{name}.mcon", bottom=li, top=pad, cut=MCON.cut, space=MCON.space, enclosure=0 * nm,
                  layer="mcon", net="x")
        pads.append(pad)
    l, r = pads[0].bbox.l, pads[1].bbox.r
    strap = cell.draw(_rect("met2", (l + r) // 2, y, r - l, PAD.int(), "x", "strap"))
    for pad in pads:
        cell.vias(f"{pad.name}.via", bottom=pad, top=strap, enclosure=V1_ENC, net="x", **VIA1)
    return Bundle(ga=a.io.g[0], sa=a.io.sd[0], db=b.io.sd[1], sb=b.io.sd[0], sub=cell["ptap"].io.vnb), (pads, strap)


def _rect(layer, cx, cy, w, h, net, name):
    """A w x h rectangle centred on (cx, cy), nm."""
    return Shape(layer, Rect(cx - w // 2, cy - h // 2, cx + w // 2, cy + h // 2), net=net, name=name)


def via_max_fit(lib, pdk):
    return lib.layout(MaxFit()), drain_to_gate_reference(pdk), None


def via_max_fit_predicates(cell):
    pads, strap = cell.data
    rows = flatten(cell)
    c, s, e = VIA1["cut"].int(), VIA1["space"].int(), V1_ENC.int()
    out = []
    for pad in pads:
        ov = pad.bbox   # the strap covers each pad
        fit = [(span - 2 * e + s) // (c + s) for span in (ov.r - ov.l, ov.t - ov.b)]
        nx, ny, boxes = cut_grid(rows, "via", ov)
        edge = min(min(b[0] - ov.l, b[1] - ov.b, ov.r - b[2], ov.t - b[3]) for b in boxes)
        out += [pred(f"{pad.name}: via1 array is the max fit in pad ∩ strap (cols, rows)", tuple(fit), (nx, ny),
                     f"{ov.r - ov.l} x {ov.t - ov.b} nm overlap; cut {c}, space {s}, enclosure {e}"),
                pred(f"{pad.name}: one more column would break the enclosure", True,
                     (nx + 1) * c + nx * s > ov.r - ov.l - 2 * e),
                pred(f"{pad.name}: least enclosure of the array (nm)", True, edge >= e, f"{edge} nm")]
    out.append(joined_check(cell, "A's drain reaches B's gate (rla.connect)", [cell["A"].io.sd[1], cell["B"].io.g[0]]))
    return out


# ------------------------------------------------------------ via stack

@block(io=Io(ga=In, sa=InOut, db=InOut, sb=InOut, sub=InOut))
class Stacked:
    """A's drain up a li1-met3 ViaStack, across on met3, down a ViaStack onto B's gate."""


@layout(Stacked, SKY130)
def stacked_layout(self: Stacked, cell):
    a, b = two_devices(cell)
    p, q = Point(a.ports.sd[1].cx, b.ports.g[0].cy), b.ports.g[0].center
    stack(cell, "up", p, "li1", "met3")
    stack(cell, "down", q, "li1", "met3")
    r = wire(cell, "x", p, [E(q.x)], "met3", "x")
    cell.solve()
    return Bundle(ga=a.io.g[0], sa=a.io.sd[0], db=b.io.sd[1], sb=b.io.sd[0], sub=cell["ptap"].io.vnb), r


def via_stack(lib, pdk):
    return lib.layout(Stacked()), drain_to_gate_reference(pdk), None


def via_stack_predicates(cell):
    out = []
    for name in ("up", "down"):
        rows = flatten(cell[name].cell)
        t = cell[name].transformation
        centres = {l: [t.apply((r["box"][0] + r["box"][2]) // 2, (r["box"][1] + r["box"][3]) // 2) for r in rows
                       if r["layer"] == l] for l in ("mcon", "via", "via2")}
        out.append(pred(f"{name}: one mcon, via, via2, stacked on one centre", True,
                        all(len(v) == 1 for v in centres.values()) and len({v[0] for v in centres.values()}) == 1,
                        str(centres)))
    rows, res, of = components(cell)
    comp = component_of(rows, of, cell["A"].io.sd[1])
    layers = {r["layer"] for r in rows if of.get(r["name"]) == comp}
    out += [joined_check(cell, "A's drain reaches B's gate through met3 (rla.connect)",
                         [cell["A"].io.sd[1], cell["B"].io.g[0]]),
            pred("the net uses every cut level up to met3", True, {"mcon", "via", "via2", "met3"} <= layers,
                 str(sorted(layers)))]
    return out


# ------------------------------------------------------------ via fence

@block(io=Io(ga=In, sa=InOut, db=InOut, sb=InOut, VSS=InOut))
class Fence:
    """A's drain to B's gate on met1 between two VSS rails (`cell.shield`); a met2 rail over each,
    stitched to it by a via1 row (the fence); a met2 bar joins the rails, a met1 drop ties them to a p-tap."""
    gap: Length = 200 * nm


@layout(Fence, SKY130)
def fence_layout(self: Fence, cell):
    a, b = two_devices(cell)
    p, q = Point(a.ports.sd[1].cx, b.ports.g[0].cy), b.ports.g[0].center
    cuts(cell, "a", p, "li1", "met1")
    cuts(cell, "b", q, "li1", "met1")
    sig = wire(cell, "x", p, [E(q.x)], "met1", "x")
    lo1, hi1 = cell.shield(sig, "sh1", side="both", gap=self.gap, net="VSS")
    lo2, hi2 = cell.shield(sig, "sh2", side="both", gap=self.gap, net="VSS", layer="met2")
    tap = vss_tap(cell, "tap", Point(p.x, a.bottom - 600 * nm))
    wire(cell, "VSS.drop", hi1.start, [S(tap.cy)], "met1", "VSS")      # hi1: the rail right of travel, below
    wire(cell, "VSS.bar", hi2.start, [N(lo2.start.y)], "met2", "VSS")
    cell.solve()
    for k, (m1, m2) in enumerate(((lo1, lo2), (hi1, hi2))):
        cell.vias(f"fence{k}", bottom=m1.shape, top=m2.shape, enclosure=V1_ENC, net="VSS", **VIA1)
    return (Bundle(ga=a.io.g[0], sa=a.io.sd[0], db=b.io.sd[1], sb=b.io.sd[0], VSS=tap.io.vnb),
            (sig, (lo1, hi1), (lo2, hi2)))


def via_fence(lib, pdk):
    return lib.layout(Fence()), drain_to_gate_reference(pdk, ("ga", "sa", "db", "sb", "VSS"), "VSS"), None


def via_fence_predicates(cell):
    sig, m1, m2 = cell.data
    rows = flatten(cell)
    res = check.run(cell, [check.shield_cover("x", "VSS", 200 * nm), check.spacing("met1", 140 * nm),
                           check.spacing("met2", 140 * nm)])
    c, s = VIA1["cut"].int(), VIA1["space"].int()
    fences = []
    for k, r in enumerate(m1):
        xs = sorted({x["box"][0] for x in rows if x["layer"] == "via" and x["name"].startswith(f"fence{k}.")})
        fences.append((len(xs), {b - a for a, b in zip(xs, xs[1:])}))
    _, out, of = components(cell)
    vss = sorted({k for k, cmp in enumerate(out["components"]) if "VSS" in cmp["nets"]})
    return [pred("signal flanked by VSS both sides within 200 nm (rla.check shield_cover)", "satisfied",
                 res[0]["status"], str(res[0].get("measured"))),
            pred("each rail stitched by a via1 row at the minimum pitch (cuts, pitches)", True,
                 all(n >= 10 and gaps == {c + s} for n, gaps in fences), str(fences)),
            pred("met1 and met2 spacing (rla.check, 140 nm)", ["satisfied"] * 2, [res[1]["status"], res[2]["status"]]),
            pred("rails, fence and p-tap one VSS component (rla.connect)", 1, len(vss)),
            joined_check(cell, "the signal joins A's drain to B's gate", [cell["A"].io.sd[1], cell["B"].io.g[0]])]


# ---------------------------------------------------- guard ring contacts

@block(io=Io(d=InOut, g=In, s=InOut, VSS=InOut))
class RingContacts:
    """One NMOS in a contacted p-tap ring: licon rows in the tap (`tap_ring`), a met1 ring over the
    li1 ring with an mcon row per side, so the ring is VSS on met1 too."""
    clearance: Length = 500 * nm


@layout(RingContacts, SKY130)
def ring_contacts_layout(self: RingContacts, cell):
    m = cell.generate(NmosTile(1 * um, 1, RIGHT), "m")
    li = tap_ring(cell, "guard", cell.bbox, clearance=self.clearance, net="VSS")
    inner = li.inner
    o = li.outer
    box = Rect(o.left.int(), o.bottom.int(), o.right.int(), o.top.int())
    i = Rect(inner.left.int(), inner.bottom.int(), inner.right.int(), inner.top.int())
    m1 = cell.ring("guard.m1", around=i, clearance=0 * nm, width=(i.l - box.l) * nm, layer="met1", net="VSS")
    for side, lis, mets in zip("SNWE", li.members, m1.members):
        bot = lis.bbox
        if side in "WE":   # W/E rows stop short of the S/N rows' corner cuts (mcon.2)
            bot = Rect(bot.l, bot.b + 30, bot.r, bot.t - 30)
        cell.vias(f"guard.m1.{side}.mcon", bottom=bot, top=mets, cut=MCON.cut, space=MCON.space, enclosure=80 * nm,
                  layer="mcon", net="VSS")
    return Bundle(d=m.io.sd[1], g=m.io.g[0], s=m.io.sd[0], VSS=m1.S.member)


def guard_ring_contacts(lib, pdk):
    return lib.layout(RingContacts()), reference(pdk, ("d", "g", "s", "VSS"), [(NFET, ("d", "g", "s", "VSS"), mos(), 1)]), None


def guard_ring_contacts_predicates(cell):
    rows = flatten(cell)
    counts = {}
    for side in "SNWE":
        for layer, prefix in (("licon1", f"guard.tap.{side}.licon."), ("mcon", f"guard.m1.{side}.mcon.")):
            boxes = sorted(r["box"] for r in rows if r["layer"] == layer and r["name"].startswith(prefix))
            along = sorted(b[0] for b in boxes) if side in "SN" else sorted(b[1] for b in boxes)
            counts[(side, layer)] = (len(boxes), {b - a for a, b in zip(along, along[1:])})
    pitch = {"licon1": 340, "mcon": 360}
    return ring_checks(cell, "guard", [cell["m"]]) + [
        pred("every side has a licon and an mcon row, each on one pitch (licon 340, mcon 360 nm)", True,
             all(n > 1 and gaps == {pitch[l]} for (_, l), (n, gaps) in counts.items()),
             str({f"{s}.{l}": n for (s, l), (n, _) in counts.items()})),
        joined_check(cell, "met1 ring on the tap ring (rla.connect)",
                     [s for s in cell.shapes if s.name in ("guard.m1.S", "guard.tap.S")])]


REAL = {
    "via-max-fit": {
        "title": "Drain to gate through max-fit via1 arrays",
        "about": "NMOS A's drain to NMOS B's gate (B placed by the solver 3 µm right, gate on A's drain track). "
                 "A 1.2 µm met1 pad on each, mcons max-fit in the li1 under it; one met2 strap over both pads and "
                 "`cell.vias` puts the largest centred via1 array (150 nm cuts, 170 nm space, 85 nm enclosure) in "
                 "each pad ∩ strap: 3 x 3.",
        "build": via_max_fit,
        "show": ("MaxFit", "max_fit_layout", "via_max_fit"),
        "expect": CLEAN,
        "predicates": via_max_fit_predicates,
    },
    "via-stack": {
        "title": "li1 to met3 ViaStacks between two devices",
        "about": "The same two NMOS; A's drain goes up a ViaStack(li1, met3) (mcon, via, via2 stacked on one "
                 "centre, each level's pad at its width and area rules), 3.8 µm across on met3, and down a "
                 "second ViaStack onto B's gate contact.",
        "build": via_stack,
        "show": ("Stacked", "stacked_layout", "via_stack"),
        "expect": CLEAN,
        "predicates": via_stack_predicates,
    },
    "via-fence": {
        "title": "Signal between via-fenced VSS rails",
        "about": "A's drain to B's gate on met1, `cell.shield` both sides at 200 nm on met1 and again on met2; "
                 "`cell.vias` stitches each met1 rail to the met2 rail over it with a row of via1 cuts at the "
                 "minimum pitch. A met2 bar joins the rails and a met1 drop ties them to a p-tap (VSS = bulk).",
        "build": via_fence,
        "show": ("Fence", "fence_layout", "via_fence"),
        "expect": CLEAN,
        "predicates": via_fence_predicates,
    },
    "guard-ring-contacts": {
        "title": "Guard ring with licon and mcon rows",
        "about": "An NmosTile(w = 1 µm) inside isolation/real.py's contacted p-tap ring (`tap_ring`: tap, psdm, "
                 "a licon row per side, li1) plus a met1 ring over the li1 ring with an mcon row per side, "
                 "pinned VSS on met1. The ring is the transistor's bulk in LVS.",
        "build": guard_ring_contacts,
        "show": ("RingContacts", "ring_contacts_layout", "guard_ring_contacts"),
        "expect": CLEAN,
        "predicates": guard_ring_contacts_predicates,
    },
}
