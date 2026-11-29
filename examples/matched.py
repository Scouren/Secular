"""Textbook practice for matched MOS units (Hastings, *The Art of Analog Layout* 3e,
§13.3 rules 1–24, Tables 13.4–13.5), shared by matching/, transistors/ and
integration/ real.py:

    l = pair_l(units_per_device, w)       # gate length for voltage matching (Table 13.4)
    even_straps(cell)                     # every met1 strap across its whole row (rule 17, MIN)
    ring = tap_ring(cell, "tap", cell.bbox, clearance=RING, net="b")
    practice_checks(cell, "AB")           # orientation, SA/SB, metal over gates, LU.2 tap reach

The checks are measured on the drawn units (instances `unit.<label>.<row>.<col>`).
"""
from __future__ import annotations

import math

from rla import Bundle, Rect, Shape, flatten, nm, region

from real_common import NFET, UNIT, check, drawn, label, overlap, reference, tap_ring

# H Table 13.4 (p.711, rule 2): gate area for minimal-class voltage matching at 1.8 V.
AREA_MIN = 5_800_000              # nm², per matched device
L_FLOOR = 1000                    # nm: W, L >= 1 µm (H rules 5, 6, 11: pocket implants)
# H Table 13.5 (p.712, rule 3): NMOS gate length for minimal-class current matching, 1.8 V, 1 µA.
L_MIRROR = 8100 * nm
RING = 500 * nm                   # tap ring clearance around the array
LU_REACH = 15_000                 # nm: LU.2 / LU.3, diffusion to its tap < 15 µm (drc(full) only)


def pair_l(units: int, w_nm: int):
    """Gate length giving each device of `units` unit fingers of width `w_nm` at least
    AREA_MIN of gate (H Table 13.4, minimal class), on the 5 nm grid, never under L_FLOOR."""
    return max(L_FLOOR, 5 * math.ceil(AREA_MIN / (units * w_nm) / 5)) * nm


def mosp(w: float, l: float, nf: int = 1) -> dict:
    """Reference parameters of a 1.8 V MOS, w and l in µm."""
    return dict(w=w, l=l, nf=nf)


def pair_ref(pdk, rows, w: float, l: float, bulk: str = "b", dev: str = NFET):
    """A common-source pair on (da, db, ga, gb, s, bulk): A on (da, ga), B on (db, gb), dummies D
    with every terminal on s; one device per unit of `rows`."""
    n, p = "".join(rows).count, mosp(w, l)
    return reference(pdk, ("da", "db", "ga", "gb", "s", bulk), [
        (dev, ("da", "ga", "s", bulk), p, n("A")), (dev, ("db", "gb", "s", bulk), p, n("B")),
        (dev, ("s", "s", "s", bulk), p, n("D"))])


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


def finish(cell, m1: dict, *, net: str = "b", n: bool = False, even: bool = True):
    """Solve, run the met1 straps across their rows (`even_straps`, unless not `even`), and ring everything drawn
    in a contacted tap ring on `net` (a p-tap, or with `n` an n-tap in its own n-well): the
    bulk, which keeps every diffusion within LU.2/LU.3 reach. Returns the Bundle of the
    `m1` routes' shapes plus `net` on the ring."""
    cell.solve()
    if even:
        even_straps(cell)
    return Bundle(**{k: r.shape for k, r in m1.items()}, **{net: bulk_ring(cell, net=net, n=n)})


def bulk_ring(cell, *, net: str = "b", n: bool = False):
    """Solve, then a contacted tap ring (p-tap, or with `n` an n-tap in its own n-well) RING
    outside everything drawn: its south li1, the shape to pin the bulk `net` on (a bulk pinned
    on a well shape would let a tap-less layout pass LVS)."""
    cell.solve()
    ring = tap_ring(cell, "tap", cell.bbox, clearance=RING, net=net, n=n)
    cell.solve()
    return ring.S.member


def _units(cell, labels):
    return [u for u in cell.insts if u.name.startswith(UNIT + ".") and label(u) in labels]


def _channels(cell, u) -> tuple[list[Rect], list[Rect]]:
    """(channels, diffusions) of unit `u`, drawn, in the top frame."""
    rows = drawn(cell, u.name)
    polys = [r for l, r in rows if l == "poly"]
    diffs = [r for l, r in rows if l == "diff"]
    return [o for p in polys for d in diffs if (o := overlap(p, d))], diffs


def gate_metal(cell, labels: str) -> tuple[set, dict]:
    """(the distinct met1 ∩ channel patterns, each relative to its channel; unit -> met1 area over
    its gates, nm²) over the matched units of `labels`."""
    met1 = [r for r in flatten(cell) if r["layer"] == "met1"]
    over, area = set(), {}
    for u in _units(cell, labels):
        for c in _channels(cell, u)[0]:
            got = region.native("intersection", met1, [c])["rects"] if met1 else []
            over.add(tuple(sorted((l - c.l, b - c.b, r - c.l, t - c.b) for l, b, r, t in got)))
            area[u.name] = area.get(u.name, 0) + sum((r - l) * (t - b) for l, b, r, t in got)
    return over, area


def practice_checks(cell, labels: str, *, reach_rule: str = "LU.2", orient: bool = True) -> list[dict]:
    """H §13.3 on the matched units of `labels`, measured on the drawn geometry:
    - rule 7/24: one orientation for every unit (no rotation, no mirror between them), unless
      not `orient` (a deliberately mirrored pair);
    - §13.2.2 LOD: the same (SA, SB) for every finger (gate to diffusion edge along the channel);
    - rule 17: identical met1 over every gate (the met1 ∩ channel pattern, relative to the channel);
    - `reach_rule` (LU.2 / LU.3): every diffusion within 15 µm of a tap (the Magic rule's own
      construction: diff minus the taps grown by 15 µm is empty)."""
    us = _units(cell, labels)
    taps = [r for r in flatten(cell) if r["layer"] == "tap"]
    orients, sasb, diffs = set(), set(), []
    for u in us:
        chs, ds = _channels(cell, u)
        diffs += ds
        orients.add(u.transformation.orient)
        sasb |= {(c.l - d.l, d.r - c.r) for c in chs for d in ds if overlap(d, c)}
    over, area = gate_metal(cell, labels)
    far = region.area(region.subtract(diffs, region.offset(taps, LU_REACH * nm))) if taps else None
    out = [check(f"one orientation for every matched unit ({len(us)})", 1, len(orients), f"{sorted(orients)}")]
    return out * orient + [
        check("equal SA/SB on every matched finger", 1, len(sasb), f"(SA, SB) nm: {sorted(sasb)}"),
        check("identical met1 over every matched gate", 1, len(over), f"met1 over gate, nm²: {sorted(set(area.values()))}"),
        check(f"every diffusion within 15 µm of a tap ({reach_rule})", 0, far, "nm² of diffusion out of reach")]
