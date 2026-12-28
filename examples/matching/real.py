"""Matching on real SKY130 NMOS: unit arrays of `NmosTile(w=1 µm, nf=1)`, one
finger per pattern unit, gates and drains strapped per device on met1, sized
and surrounded as Hastings §13.3 asks (examples/matched.py):

- L for the class: pairs get WL >= 5.8 µm² per device (Table 13.4, voltage
  matching, minimal class, 1.8 V); mirrors and banks L = 8.1 µm (Table 13.5,
  current matching, minimal class, 1 µA);
- a full dummy at each row end (rule 12), every terminal on s;
- every met1 strap runs across its whole row: identical metal over every gate
  (rule 17, minimal class);
- one orientation, gates centred in their own diffusions (equal SA/SB);
- a contacted p-tap ring, the bulk b, so every diffusion is within LU.2's 15 µm.

    lib = rla.Library(SKY130)
    cell = lib.layout(DiffPair(("DABBAD",), centroid=True, l=pair_l(2, 1000)))
    ask(cell, "lvs", "magic", pair_ref(pdk, ("DABBAD",), 1.0, 2.9))        # real_common: Magic and Netgen on it
"""
from rla import Bundle, In, InOut, Infeasible, Io, Length, Library, Rect, Shape, Span, block, layout, nm, um
from rla.sky130 import HALF_DUMMY_L, RIGHT, SKY130, NmosTile

from matched import L_MIRROR, bulk_ring, finish, gate_metal, mosp, pair_l, pair_ref, practice_checks
from real_common import (GATE, NFET, UNIT_GAP, CLEAN, alternation_check, border_check, check, count_check,
                         drawn, joined_check, label, overlap, m1_tracks, moments_check, nets_of, reference, site, strap,
                         strap_mos, unit_array)

GAP = (UNIT_GAP[0], 230 * nm)  # y: rows keep the 540 nm met1 track pitch (tracks run 45 past a tile, met1.2 140)
NETS = {"A": ("ga", "da"), "B": ("gb", "db"), "D": ("s", "s")}   # label -> (gate, drain); D: a dummy


@block(io=Io(da=InOut, db=InOut, ga=In, gb=In, s=InOut, b=InOut))
class DiffPair:
    """Two NMOS on a common source, one finger per pattern unit (A, B; D a dummy)."""
    rows: tuple
    centroid: bool = False   # require equal A/B centroids in the solver
    w: Length = 1 * um
    l: Length = 150 * nm
    metal: str = "even"      # H rule 17: "even" the same met1 over every gate (minimal class), "off" none over
                             # any gate (moderate/exceptional), "routed" straps only where their ports are


@layout(DiffPair, SKY130)
def diff_pair_layout(self: DiffPair, cell):
    units = unit_array(cell, NmosTile(self.w, 1, RIGHT, self.l), list(self.rows), gap=GAP, centroid=self.centroid)
    if self.metal == "off":
        m1, bulk = off_gate_straps(cell, units), bulk_ring(cell)
        return Bundle(**{n: r.shape for n, r in m1.items()}, b=bulk)
    return finish(cell, strap_mos(cell, units, {l: NETS[l] for l in units}), even=self.metal == "even")


def off_gate_straps(cell, units) -> dict:
    """One row of units strapped with no metal over any channel: each s/d li1 port runs up past the
    tile in li1 to its net's met1 track above the row (s nearest, then da, db), the gates on the
    tile's gate tracks below the diffusion; a dummy's drain is tied to its gate in li1 and both its
    s/d go to s. Returns net -> met1 Route."""
    every = sorted((u for us in units.values() for u in us), key=site)
    on = {"s": [], "da": [], "db": [], "ga": [], "gb": []}
    for u in every:
        g, d = NETS[label(u)]
        on["s"] += u.ports.sd[0::2]
        if d == "s":
            cell.strap(f"tie.{u.name}", u.ports.g[0], u.ports.sd[1], layer="li1", net="s")
            on["s"] += u.ports.sd[1::2]
        else:
            on[d] += u.ports.sd[1::2]
            on[g] += u.ports.g
    top, g_t = every[0].top, m1_tracks(every[0].ports.g[0])[::-1]
    out = {}
    for k, n in enumerate(("s", "da", "db")):
        y = top + 300 * nm + 540 * nm * k
        for j, p in enumerate(on[n]):
            cell.box(f"{n}.up{j}", Span(p.left, p.right), Span(p.top, y + 85 * nm), layer="li1", net=n)
        out[n] = strap(cell, n, on[n], y, net=n)
    for k, n in enumerate(("ga", "gb")):
        out[n] = strap(cell, n, on[n], g_t[k], net=n)
    return out


def metal_policy_predicates(metal: str):
    """The §13.3 practice checks, then rule 17 per policy: no met1 over any gate ("off"), the same
    over each ("even"), or unequal ("routed", the wrong way)."""
    def preds(cell):
        over, area = gate_metal(cell, "AB")
        out = [count_check(cell, GATE, {"A": 2, "B": 2, "D": 2}), moments_check(cell, GATE, ["A", "B"], 1, True),
               dummies_on_source(cell)]
        out += [q for q in practice_checks(cell, "AB") if "met1" not in q["name"]]
        if metal == "off":
            out.append(check("no met1 over any matched gate", 0, max(area.values()), f"nm² per unit {area}"))
        else:
            out.append(check("the same met1 over every matched gate", metal == "even", len(over) == 1,
                             f"nm² per unit {area}"))
        return out
    return preds


def _contact_on_gate(cell) -> bool:
    """Is the drawn licon gc.licon inside a channel (poly ∩ diff) of the unit?"""
    rows = drawn(cell, "unit.A.0.0")
    chs = [o for l, p in rows if l == "poly" for k, d in rows if k == "diff" if (o := overlap(p, d))]
    cut = next(sh.geom for sh in cell.shapes if sh.name == "gc.licon")
    return any(overlap(cut, c) == cut for c in chs)


@block(io=Io(d=InOut, g=In, s=InOut, b=InOut))
class GateContact:
    """One NMOS whose gate is contacted where it crosses the diffusion: li1, licon1 and npc drawn
    over the channel (the wrong way of H rule 16), the s/d on met1-free li1 pins."""
    l: Length = 1 * um


@layout(GateContact, SKY130)
def gate_contact_layout(self: GateContact, cell):
    t = cell.generate(NmosTile(1 * um, 1, RIGHT, self.l), "unit.A.0.0")
    rows = drawn(cell, t.name)
    c = next(o for _, p in rows if _ == "poly" for _, d in rows if _ == "diff" if (o := overlap(p, d)))
    x, y = (c.l + c.r) // 2, (c.b + c.t) // 2                   # the channel's centre
    cell.draw(Shape("li1", Rect(x - 85, y - 170, x + 85, y + 170), net="g", name="gc.li1"))
    cell.draw(Shape("licon1", Rect(x - 85, y - 85, x + 85, y + 85), name="gc.licon"))
    cell.draw(Shape("npc", Rect(x - 185, y - 185, x + 185, y + 185), name="gc.npc"))
    return Bundle(d=t.io.sd[1], g=t.io.g[0], s=t.io.sd[0], b=bulk_ring(cell))


@block(io=Io(ref=InOut, out=InOut, s=InOut, b=InOut))
class Mirror:
    """An NMOS current mirror: B is the diode-connected reference, A the output, D dummies."""
    rows: tuple
    centroid: bool = False
    w: Length = 1 * um
    l: Length = L_MIRROR


@layout(Mirror, SKY130)
def mirror_layout(self: Mirror, cell):
    units = unit_array(cell, NmosTile(self.w, 1, RIGHT, self.l), list(self.rows), gap=GAP, centroid=self.centroid)
    nets = {"A": ("ref", "out"), "B": ("ref", "ref"), "D": ("s", "s")}
    return finish(cell, strap_mos(cell, units, {l: nets[l] for l in units}))


def mirror_reference(rows, pdk, w=1.0, l=L_MIRROR.int() / 1000):
    n, p = "".join(rows).count, mosp(w, l)
    return reference(pdk, ("ref", "out", "s", "b"), [(NFET, ("out", "ref", "s", "b"), p, n("A")),
                                                     (NFET, ("ref", "ref", "s", "b"), p, n("B")),
                                                     (NFET, ("s", "s", "s", "b"), p, n("D"))])


@block(io=Io(g=In, da=InOut, db=InOut, dc=InOut, s=InOut, b=InOut))
class Bank3:
    """Three matched NMOS (A, B, C) on a common gate and source, one drain each:
    the output side of a three-output mirror; D dummies."""
    rows: tuple
    w: Length = 1.5 * um   # four s/d met1 tracks: the source and three drains
    l: Length = L_MIRROR


@block(io=Io(g=In, da=InOut, db=InOut, dc=InOut, de=InOut, s=InOut, b=InOut))
class Bank4:
    """Four matched NMOS (A, B, C, E) on a common gate and source, one drain each; D dummies."""
    rows: tuple
    w: Length = 2 * um     # five s/d met1 tracks: the source and four drains
    l: Length = L_MIRROR


@layout(Bank3, SKY130)
@layout(Bank4, SKY130)
def bank_layout(self, cell):
    units = unit_array(cell, NmosTile(self.w, 1, RIGHT, self.l), list(self.rows), gap=GAP, centroid=True)
    nets = {l: ("s", "s") if l == "D" else ("g", f"d{l.lower()}") for l in units}
    return finish(cell, strap_mos(cell, units, nets))


def bank_reference(rows, pdk, w, l=L_MIRROR.int() / 1000):
    n, labels, p = "".join(rows).count, sorted(set("".join(rows)) - {"D"}), mosp(w, l)
    return reference(pdk, ("g", *(f"d{l.lower()}" for l in labels), "s", "b"),
                     [(NFET, (f"d{l.lower()}", "g", "s", "b"), p, n(l)) for l in labels]
                     + [(NFET, ("s", "s", "s", "b"), p, n("D"))])


def _n(rows, l) -> int:
    return "".join(rows).count(l)


def _pair(rows, centroid=True):
    """A `build` for a DiffPair pattern, L sized for its unit count (pair_l)."""
    l = pair_l(min(_n(rows, "A"), _n(rows, "B")), 1000)
    return lambda lib, pdk: (lib.layout(DiffPair(rows, centroid=centroid, l=l)),
                             pair_ref(pdk, rows, 1.0, l.int() / 1000), None)


def _mirror(rows):
    return lambda lib, pdk: (lib.layout(Mirror(rows, centroid=True)), mirror_reference(rows, pdk), None)


def _bank(blk, rows):
    return lambda lib, pdk: (lib.layout(blk(rows)), bank_reference(rows, pdk, blk(rows).w.int() / 1000), None)


def _preds(rows, labels, *moments, extra=()):
    """Unit counts of `rows`, (labels, order, expected) moment checks, extra(cell) checks, the
    dummies' nets, then the §13.3 practice checks on the matched `labels`."""
    counts = {l: _n(rows, l) for l in sorted(set("".join(rows)))}
    return lambda cell: ([count_check(cell, GATE, counts)]
                         + [moments_check(cell, GATE, list(l), o, e) for l, o, e in moments]
                         + [f(cell) for f in extra]
                         + ([dummies_on_source(cell)] if "D" in counts else [])
                         + practice_checks(cell, labels))


def dummies_on_source(cell) -> dict:
    """Every dummy terminal (its poly gate and both s/d li1) is on net s, through
    the drawn conductors (rla.connect)."""
    ds = [u for u in cell.insts if u.name.startswith("unit.D.")]
    names = [f"{u.name}/{s.name}" for u in ds for s in u.cell.shapes if s.layer in ("poly", "li1")]
    nets = {n for ns in nets_of(cell, names).values() for n in ns or ["(floating)"]}
    return check(f"dummy gate, drain and source on s ({len(ds)} units)", ["s"], sorted(nets))


def singletons_infeasible(cell) -> dict:
    """The solver rejects a common centroid for two single units (DABD)."""
    try:
        Library(SKY130).layout(DiffPair(("DABD",), centroid=True, l=pair_l(1, 1000)))
        got = "solved"
    except Infeasible as e:
        got = "Infeasible"
        detail = str(e)[:160]
    return check("common-centroid require on DABD", "Infeasible", got, detail if got == "Infeasible" else "")


def common_centroid_1d(lib, pdk):
    return _pair(("DABBAD",))(lib, pdk)


def ratio_4_to_1(lib, pdk):
    return _mirror(("DAABAAD",))(lib, pdk)


PAIR = ("NmosTile(w = 1 µm, nf = 1) units, L = 5.8 µm² / (units per device × 1 µm), at least 1 µm "
        "(Hastings Table 13.4, minimal-class voltage matching)")
MIRROR = "NmosTile(w = 1 µm, nf = 1, L = 8.1 µm) units (Hastings Table 13.5, minimal-class current matching at 1 µA)"
PRACTICE = (" A full dummy ends each row (H rule 12, every terminal on s); every met1 strap crosses the whole row, so "
            "each gate has the same metal over it (H rule 17, minimal class); one orientation and centred gates give "
            "equal SA/SB (H §13.2.2); a contacted p-tap ring (the bulk b) keeps every diffusion within LU.2's 15 µm.")


def _entry(title, about, build, show, predicates):
    return {"title": title, "about": about + PRACTICE, "build": build, "show": show, "expect": CLEAN,
            "predicates": predicates}


PAIR_SHOW = ("DiffPair", "diff_pair_layout", "_pair")
MIRROR_SHOW = ("Mirror", "mirror_layout", "_mirror")

#: Real circuits for atlas cases of this category (scripts/render_real.py, the site, tests/test_real_circuits.py).
REAL = {
    "common-centroid-1d": _entry(
        "ABBA NMOS differential pair",
        f"ABBA between end dummies: six {PAIR}. The solver places them on one pitch and is required to give A "
        "and B equal centroids. Sources share the lowest met1 track; da, db, ga, gb each have their own met1 "
        "track, with an mcon only on that device's units.",
        common_centroid_1d, ("DiffPair", "diff_pair_layout", "common_centroid_1d"),
        _preds(("DABBAD",), "AB", ("AB", 1, True), ("AB", 2, False))),
    "ratio-4-to-1": _entry(
        "1:4 NMOS current mirror, AABAA",
        f"AABAA between end dummies: seven {MIRROR}, common centroids required in the solver. B is the "
        "diode-connected reference (drain tied to its gate in li1, under the drain); the gate strap joins all "
        "the gates; A's drains form `out`. LVS sees four parallel A fingers against one B.",
        ratio_4_to_1, ("Mirror", "mirror_layout", "ratio_4_to_1"),
        _preds(("DAABAAD",), "AB", ("AB", 1, True))),
    "side-by-side": _entry(
        "AAAABBBB NMOS differential pair (clustered)",
        f"A's four units then B's four, between end dummies: ten {PAIR}, on one pitch with no centroid "
        "requirement; strapped as in common-centroid-1d. Expected negative: the A and B gate centroids are four "
        "unit pitches apart.",
        _pair(("DAAAABBBBD",), centroid=False), PAIR_SHOW, _preds(("DAAAABBBBD",), "AB", ("AB", 1, False))),
    "interdigitated-1d": _entry(
        "ABABABAB NMOS differential pair",
        f"A and B alternating, between end dummies: ten {PAIR}, no centroid requirement (an alternating row of "
        "even length has none: B sits one pitch right of A on average).",
        _pair(("DABABABABD",), centroid=False), PAIR_SHOW,
        _preds(("DABABABABD",), "AB", ("AB", 1, False), extra=(lambda c: alternation_check(c, GATE),))),
    "common-centroid-2d": _entry(
        "AB/BA cross-quad NMOS differential pair",
        f"AB over BA, a dummy at each row end: eight {PAIR}, centroids required equal on both axes. Each row is "
        "strapped on its own met1 tracks; every net runs west to its own met2 column, which joins the two rows "
        "through a via1 per row.",
        _pair(("DABD", "DBAD")), PAIR_SHOW, _preds(("DABD", "DBAD"), "AB", ("AB", 1, True), ("AB", 2, False))),
    "common-centroid-dispersed": _entry(
        "ABBA/BAAB NMOS differential pair",
        f"ABBA over BAAB, a dummy at each row end: twelve {PAIR}, centroids required equal; rows strapped on met1 "
        "and joined per net by met2 columns west of the array.",
        _pair(("DABBAD", "DBAABD")), PAIR_SHOW, _preds(("DABBAD", "DBAABD"), "AB", ("AB", 1, True))),
    "dummy-ended": _entry(
        "Dummy-ended NMOS differential pair, DABBAABBAD",
        f"ABBAABBA between two dummies: ten {PAIR}. A dummy's drain is tied to its gate in li1 and both its s/d "
        "sit on the source strap, so gate, drain and source are all s; the reference lists each dummy as an NMOS "
        "with every terminal on s.",
        _pair(("DABBAABBAD",)), PAIR_SHOW, _preds(("DABBAABBAD",), "AB", ("AB", 1, True))),
    "dummy-perimeter": _entry(
        "Common-centroid NMOS pair with a dummy perimeter",
        f"A 2 × 4 ABBA/BAAB core inside a full ring of sixteen dummy units (4 rows × 6), {PAIR}. Dummies have every "
        "terminal on s; each row is strapped on met1 and the rows are joined per net by met2 columns west of the "
        "array.",
        _pair(("DDDDDD", "DABBAD", "DBAABD", "DDDDDD")), PAIR_SHOW,
        _preds(("DDDDDD", "DABBAD", "DBAABD", "DDDDDD"), "AB", ("AB", 1, True),
               extra=(lambda c: border_check(c, GATE),))),
    "higher-moment-1d": _entry(
        "ABBABAAB NMOS differential pair (second order)",
        f"The Prouhet pattern ABBABAAB between end dummies: ten {PAIR}, first moments required equal in the "
        "solver; the second moments match too, the third do not.",
        _pair(("DABBABAABD",)), PAIR_SHOW, _preds(("DABBABAABD",), "AB", ("AB", 2, True), ("AB", 3, False))),
    "higher-moment-2d": _entry(
        "4 × 4 second-order NMOS differential pair",
        f"ABBA / BAAB / BAAB / ABBA, a dummy at each row end: twenty-four {PAIR}, centroids required equal; x², "
        "xy and y² of the gate centres match. Rows joined per net by met2 columns.",
        _pair(("DABBAD", "DBAABD", "DBAABD", "DABBAD")), PAIR_SHOW,
        _preds(("DABBAD", "DBAABD", "DBAABD", "DABBAD"), "AB", ("AB", 2, True))),
    "ratio-2-to-1": _entry(
        "1:2 NMOS current mirror, ABA",
        f"ABA between end dummies: five {MIRROR}, common centroids required. B is the diode-connected reference; "
        "LVS sees two parallel A units against one B.",
        _mirror(("DABAD",)), MIRROR_SHOW, _preds(("DABAD",), "AB", ("AB", 1, True))),
    "ratio-3-to-1": _entry(
        "1:3 NMOS current mirror, AABAABAA",
        f"Six A and two B (the ratio doubled so B can be split about the centre) between end dummies: ten "
        f"{MIRROR}, common centroids required. B is the diode-connected reference.",
        _mirror(("DAABAABAAD",)), MIRROR_SHOW, _preds(("DAABAABAAD",), "AB", ("AB", 1, True))),
    "ratio-3-to-2": _entry(
        "2:3 NMOS current mirror, ABABA",
        f"Three A and two B alternating, between end dummies: seven {MIRROR}, common centroids required. B is "
        "the diode-connected reference.",
        _mirror(("DABABAD",)), MIRROR_SHOW,
        _preds(("DABABAD",), "AB", ("AB", 1, True), extra=(lambda c: alternation_check(c, GATE),))),
    "three-device-centroid": _entry(
        "Three matched NMOS outputs, ABCCBA",
        "ABCCBA between end dummies: eight NmosTile(w = 1.5 µm, nf = 1, L = 8.1 µm: Hastings Table 13.5) units on "
        "a common gate g and source, drains da, db, dc: the output side of a three-output mirror. w = 1.5 µm gives "
        "four s/d met1 tracks (source and three drains); the three centroids are required equal in the solver.",
        _bank(Bank3, ("DABCCBAD",)), ("Bank3", "bank_layout", "_bank"),
        _preds(("DABCCBAD",), "ABC", ("ABC", 1, True))),
    "four-device-centroid": _entry(
        "Four matched NMOS outputs, ABCEECBA",
        "ABCEECBA between end dummies: ten NmosTile(w = 2 µm, nf = 1, L = 8.1 µm: Hastings Table 13.5) units on a "
        "common gate and source, drains da, db, dc, de. w = 2 µm gives five s/d met1 tracks (source and four "
        "drains); the four centroids are required equal in the solver.",
        _bank(Bank4, ("DABCEECBAD",)), ("Bank4", "bank_layout", "_bank"),
        _preds(("DABCEECBAD",), "ABCE", ("ABCE", 1, True))),
    "metal-over-gate-policy": {
        "title": "No metal over matched gates: straps lifted off the row",
        "about": "Hastings 3e §13.2.4 and §13.3 rule 17: hydrogen from the passivation, and the metal itself, shift V_T "
                 "and mobility under metal (up to 20 % current mismatch), so at moderate and exceptional matching no "
                 "lead may cross a matched gate (minimal class allows identical metal over every section, which the "
                 f"other matching cases use). DABBAD, {PAIR}: every s/d li1 port runs up past the row in li1 to its "
                 "net's met1 strap above it (s, da, db), the gates take the tile's tracks below the diffusion, so no "
                 "matched or dummy channel has any met1 over it. metal-over-gate-routed is the wrong way.",
        "build": lambda lib, pdk: (lib.layout(DiffPair(("DABBAD",), centroid=True, l=pair_l(2, 1000), metal="off")),
                                   pair_ref(pdk, ("DABBAD",), 1.0, pair_l(2, 1000).int() / 1000), None),
        "show": ("DiffPair", "diff_pair_layout", "off_gate_straps", "metal_policy_predicates"),
        "expect": CLEAN,
        "predicates": metal_policy_predicates("off"),
    },
    "metal-over-gate-routed": {
        "title": "Metal over matched gates as routed (wrong way)",
        "about": "The wrong way of metal-over-gate-policy (Hastings 3e rule 17): the same DABBAD pair strapped on the "
                 "tile's own met1 tracks, each strap only from its first port to its last, so db crosses the B gates "
                 "and not the A ones and the outer units have less metal over them than the inner ones. DRC and LVS "
                 "are clean; the met1 over each gate differs (expected negative).",
        "build": lambda lib, pdk: (lib.layout(DiffPair(("DABBAD",), centroid=True, l=pair_l(2, 1000), metal="routed")),
                                   pair_ref(pdk, ("DABBAD",), 1.0, pair_l(2, 1000).int() / 1000), None),
        "show": ("DiffPair", "diff_pair_layout", "metal_policy_predicates"),
        "expect": CLEAN,
        "predicates": metal_policy_predicates("routed"),
    },
    "contact-over-gate": {
        "title": "A contact on the active gate (counterexample)",
        "about": "Hastings 3e §13.3 rule 16: never contact a gate over the channel; contact it on field poly beside the "
                 "diffusion (as every NmosTile does). Here one NmosTile(w = 1 µm, L = 1 µm) also gets li1, a licon and "
                 "npc in the middle of its channel. Magic reads that licon over diffusion as a diffusion contact, not a "
                 "poly contact: DRC flags licon.11 (diffusion contact to gate) and diff/tap.2 (the transistor slivers "
                 "beside it), and LVS no longer finds the one-device reference, since the contact splits the channel.",
        "build": lambda lib, pdk: (lib.layout(GateContact()), reference(pdk, ("d", "g", "s", "b"), [
            (NFET, ("d", "g", "s", "b"), mosp(1.0, 1.0), 1)]), None),
        "show": ("GateContact", "gate_contact_layout"),
        "expect": {"drc": {"fails": ["diff/tap.2", "licon.11"]},
                   "lvs": {"mismatch": "the licon on the channel is read as a diffusion contact: the device splits"}},
        "predicates": lambda cell: [check("the licon lies inside the channel (poly ∩ diff)", True, _contact_on_gate(cell))],
    },
    "matching-impossible-singletons": _entry(
        "AB singletons: no common centroid",
        f"Two single units between end dummies, {PAIR}. Requiring equal A/B centroids makes the solve Infeasible "
        "(the predicate runs it); the circuit drawn is the same row without that requirement, DRC/LVS clean, whose "
        "centroids differ by one pitch (expected negative).",
        _pair(("DABD",), centroid=False), ("DiffPair", "diff_pair_layout", "singletons_infeasible"),
        _preds(("DABD",), "AB", ("AB", 1, False), extra=(singletons_infeasible,))),
}


# ------------------------------------------------- half dummies (H Fig 13.59)

XC_W, XC_L = 1 * um, 1 * um     # each unit nf = 2 of 1 µm; L = 1 µm, so the dummy channel (>= 420 nm) is L too


@block(io=Io(da=InOut, db=InOut, g=In, s=InOut, b=InOut))
class CrossCoupledHalfDummies:
    """Hastings Fig 13.59: a cross-coupled pair AB/BA with a common gate g, each unit an
    NmosTile(nf = 2) with `half_dummy` ends (MosTile option), in a p-tap ring (the bulk b)."""
    rows: tuple = ("AB", "BA")


@layout(CrossCoupledHalfDummies, SKY130)
def cross_coupled_layout(self: CrossCoupledHalfDummies, cell):
    units = unit_array(cell, NmosTile(XC_W, 2, RIGHT, XC_L, half_dummy=True), list(self.rows), gap=GAP, centroid=True)
    m1 = strap_mos(cell, units, {"A": ("g", "da"), "B": ("g", "db")})
    return finish(cell, m1, net="b")


def cross_coupled_half_dummies(lib, pdk):
    blk, l = CrossCoupledHalfDummies(), XC_L.int() / 1000
    n = "".join(blk.rows).count
    ref = reference(pdk, ("da", "db", "g", "s", "b"), [
        (NFET, ("da", "g", "s", "b"), mosp(2 * XC_W.int() / 1000, l, 2), n("A")),
        (NFET, ("db", "g", "s", "b"), mosp(2 * XC_W.int() / 1000, l, 2), n("B")),
        (NFET, ("s", "s", "s", "b"), mosp(XC_W.int() / 1000, max(l, HALF_DUMMY_L / 1000)), 2 * len("".join(blk.rows)))])
    return lib.layout(blk), ref, None


def cross_coupled_half_dummies_predicates(cell):
    ends, tied = [], []
    for u in (i for i in cell.insts if i.name.startswith("unit.")):
        diff = next(r for _, r in drawn(cell, u.name, layer="diff"))
        polys = [r for _, r in drawn(cell, u.name, layer="poly") if r.b < diff.b and r.t > diff.t]
        left, right = min(polys, key=lambda r: r.l), max(polys, key=lambda r: r.r)
        ends.append((diff.l - left.l, right.r - diff.r, left.r - diff.l, diff.r - right.l))
        tied += [Shape("poly", left), Shape("poly", right), u.io.sd[0]]
    want = (130, 130, max(XC_L.int(), HALF_DUMMY_L), max(XC_L.int(), HALF_DUMMY_L))
    return [count_check(cell, GATE, {"A": 2, "B": 2}),
            check("half dummies: every unit's diffusion ends under its end polys, poly.8 short of their outer edges",
                  [want] * 4, ends, "per unit (left overhang, right overhang, left channel, right channel), nm"),
            joined_check(cell, "every half dummy gate on its source (s)", tied),
            moments_check(cell, GATE, ["A", "B"], 1, True)]


REAL["cross-coupled-half-dummies"] = {
    "title": "Cross-coupled pair with half dummies",
    "about": "Hastings 3e §13.2.6 Fig 13.59 (and §13.2.2 Fig 13.45C): a cross-coupled pair AB/BA with a common gate, "
             "each unit an NmosTile(w = 1 µm, nf = 2, l = 1 µm, half_dummy) whose end gates are half dummies: one "
             "source/drain termination, the diffusion ending under the dummy poly, the poly running poly.8 (130 nm) on "
             "over field (Hastings: moat over poly plus poly over moat). Magic reads that channel end as a gate end, "
             "so the dummy channel is at least diff/tap.2 (420 nm) long; here it equals L. Each dummy's poly is "
             "contacted above the diffusion and tied in li1 to its source track, so Magic extracts it as a device "
             "with every terminal on s (listed in the reference). Units in a p-tap ring (bulk b); equal first "
             "moments of A and B about the array centre.",
    "build": cross_coupled_half_dummies,
    "show": ("CrossCoupledHalfDummies", "cross_coupled_layout", "cross_coupled_half_dummies"),
    "expect": CLEAN,
    "predicates": cross_coupled_half_dummies_predicates,
}
