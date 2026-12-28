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
import json
import os
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction as F

from rla import Cell, Point, Polygon, Rect, Shape, Span, Transform, affine, connect, flatten, nm, region, um, vec
from rla import verify as V
from rla.kit import (LI_ENCL, LICON, LICON_ENCL, MCON, NW_ENCL, NWELL_DEPTH, ORDER, P_IN_NWELL, PDIFF_NWELL,  # noqa: F401
                     SDM, SPEC, TAP_W, UNIT, UNIT_GAP, V1, V2, V3, WIDTH, G, _jumper, cuts, label, m1_tracks, site,
                     reference, stack, strap, strap_mos, tap_ring, unit_array, vss_tap, wire)  # re-exported to the examples
from rla.route import E, S, ViaSpec
from rla.sky130 import LI_END, M1_LINE, M1_SPACE, SKY130, XPC_GROW, PtapTile, ViaStack, cut

NFET, PFET = "sky130_fd_pr__nfet_01v8", "sky130_fd_pr__pfet_01v8"
MIM, RES = "sky130_fd_pr__cap_mim_m3_1", "sky130_fd_pr__res_xhigh_po"
GATE = ("poly", "diff")           # a MOS unit's device area: its channel
# What Magic (the kit's full deck) and Netgen say of an entry, its `expect`. Many small circuits have no tap within 15 µm
# (LU.2, LU.3) or a lone resistor under the generated RPM's width (rpm.1): those name the rules, {"drc": {"fails": [...]}}.
CLEAN = {"drc": "clean", "lvs": "match"}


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


# ------------------------------------------------------------ reference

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


def resistor(nets, w: float, l: float) -> tuple:
    """A `reference` row for an xhigh_po resistor of width `w` and body length `l` (µm): the kit's device of that width,
    whose `l` is the drawn POLYRES, XPC_GROW longer at each end."""
    return f"{RES}_{w:.2f}".replace(".", "p"), nets, dict(l=round(l + 2 * XPC_GROW / 1000, 3)), 1


def diode(nets, d) -> tuple:
    """A `reference` row for the diode block `d` on `nets`, (anode, cathode): the kit's device takes µm² × 1e12, µm × 1e6."""
    p = d.params()
    return d.device, nets, dict(area=p["area"] * 1e12, perim=p["perimeter"] * 1e6), 1


def pins_only(*ports: str) -> str:
    """A reference with ports and no devices: Netgen compares the pin lists."""
    return f".subckt top {' '.join(ports)}\n.ends top\n"


# ---------------------------------------------------------------- tools

KIT = os.path.join(os.environ.get("PDK_ROOT") or os.path.expanduser("~/.ciel"), "sky130A")
MAGIC = os.path.join(KIT, "libs.tech", "magic")
# What a tool wants besides the kit: GPurify the name of the deck it carries, and any other what `$RLA_TOOLS` gives, e.g.
# {"calibre": {"host": "eda1", "setup": "/eda/cal.csh", "drc": {"deck": "/eda/drc.svrf"}, "lvs": {"deck": "/eda/lvs.svrf"}}}
ARGS = {"gpurify": {"carried": "sky130"}, **json.loads(os.environ.get("RLA_TOOLS", "{}"))}


@functools.cache
def sky130a():
    """SPRack's sky130A (devices, models, reference netlists), or None: geometric predicates only."""
    try:
        import sprack
        return sprack.PDK("sky130A")
    except Exception:  # noqa: BLE001 - any missing piece of the PDK
        return None


def scratch(tag: str) -> str:
    return tempfile.mkdtemp(prefix=f"rla-real-{tag}-")


def ask(cell, stage: str, tool: str, ref=None, pins=None) -> dict:
    """What `tool` says of `cell` at `stage`: the answer of `rla.verify.check`, plus `said`, its verdict in the words of
    an entry's `expect` ("clean" or {"fails": rule ids}, "match" or "mismatch", None for no verdict). Only `why`, and
    `said` None, when Schemify's checks plugin refuses: the tool, its files or the plugin itself is not there."""
    try:
        plugin = V.plugin()
    except FileNotFoundError as e:
        return {"why": str(e), "said": None}
    args, work = {**ARGS.get(tool, {}), **ARGS.get(tool, {}).get(stage, {})}, scratch(f"{tool}-{stage}")
    ref = ref if ref is None or isinstance(ref, str) else ref.netlist("ngspice", library=True)
    given = ref
    if ref and (tool, stage) == ("klayout", "lvs"):
        given, args["deck"] = _klayout_reference(ref), _klayout_deck(plugin, work)
    if stage in ("lvs", "pex"):
        args["netlist"] = given
    try:
        out = V.check(cell, stage, tool=tool, kit=KIT, top="top", pins=pins, workdir=work, **args)
    except plugin.Bad as e:
        return {"why": str(e), "said": None}
    if stage in ("drc", "erc") and out["clean"] is not None:
        out["said"] = "clean" if out["clean"] else {"fails": sorted({_rule_id(r) for r in out["by_rule"]})}
    else:
        if (tool, stage) == ("magic", "lvs"):
            out["clean"] = _netgen(os.path.join(work, ".schemify/tools/lvs/top"), ref, out["clean"])
        elif (tool, stage) == ("klayout", "lvs") and "opens" not in out:
            out.update(clean=None, why="KLayout extracted no device, so it compared nothing")
        out["said"] = {True: "match", False: "mismatch", None: None}[out["clean"]]
    return out


def _rule_id(rule: str) -> str:
    """`met1.6` of Magic's "Metal1 minimum area < 0.083um^2 (met1.6)" and of the other decks' `m1.6`."""
    return re.sub(r"^m(?=\d)", "met", rule[rule.rfind("(") + 1:].rstrip(")"))


def _netgen(ran: str, ref: str, clean):
    """Magic and Netgen's own verdict, from the files of the run. The plugin's `clean` takes "Netlists match" anywhere in
    the report as a match, so it passes a cell whose pins fail to match or whose device properties differ, and it has none
    for a cell without devices, of which Netgen compares the pins only. A label on two nodes is an open that ext2spice
    merges by name, so only the .ext shows it."""
    with open(os.path.join(ran, "work/ext/top.ext"), encoding="utf-8") as f:
        nodes = re.findall(r'^node "([^"]+)"', f.read(), re.M)
    if len(nodes) != len(set(nodes)):
        return False
    with open(os.path.join(ran, "reports/top.lvs.out"), encoding="utf-8") as f:
        text = f.read()
    if not re.search(r"^[a-z]", ref, re.M | re.I) and "Not checked" in text:
        return "Cell pin lists are equivalent" in text
    return clean and "Final result: Circuits match uniquely" in text and "property errors" not in text


def _klayout_deck(plugin, work: str) -> str:
    """The kit's KLayout LVS runset with its option to merge the reference's parallel devices, as it merges the layout's."""
    kit = plugin.kit_file({"kit_dir": KIT}, "klayout", plugin.KLAYOUT_SCRIPTS["lvs"])
    if kit:
        with open(os.path.join(work, "lvs.lvs"), "w", encoding="utf-8") as f:
            f.write(f'$schematic_simplify = "true"\n# %include {kit}\n')
    return kit and f.name


def _klayout_reference(text: str) -> str:
    """`text` as the kit's KLayout LVS runset reads a reference: M, R, C, D and Q cards where SPRack has the PDK's
    subcircuits, sizes in metres, a MIM or varactor by its area and perimeter."""
    def card(m: re.Match) -> str:
        name, nets, model, p = m[1], m[2], m[3], {k: float(v) for k, v in re.findall(r"(\w+)=(\S+)", m[4])}
        kind = next((k for part, k in (("fet", "M"), ("_res_", "R"), ("diode", "D"), ("pnp", "Q")) if part in model), "C")
        if kind == "M" or kind == "R":
            size = {k: f"{p[k]}u" for k in ("w", "l") if k in p}
        elif kind == "D":
            size = {"A": p["area"] * 1e-24, "P": p["perim"] * 1e-12}
        elif "w" in p:
            model, size = model.replace("cap_mim_m3_1", "model__cap_mim"), {
                "A": f"{p['w'] * p['l']}p", "P": f"{2 * (p['w'] + p['l'])}u"}
        else:
            size = {}
        return f"{kind}{name} {nets} {model} " + " ".join(f"{k}={v}" for k, v in size.items())
    return re.sub(r"^x(\S+) (.*?) (sky130_\S+)(.*)$", card, text, flags=re.M | re.I)


@functools.cache
def refusals() -> dict[tuple[str, str], str]:
    """{(tool, stage): why the plugin cannot run it here, "" when it can} for DRC and LVS, Magic first."""
    try:
        tools = sorted({**V.plugin().CAN, **ARGS}, key="magic".__ne__)
    except FileNotFoundError as e:
        return {("checks plugin", ""): str(e)}
    square = Cell("square", SKY130)
    pins = {"A": [square.rect("a", 1 * um, 1 * um, layer="met1")]}
    asked = {(t, s): ask(square, s, t, pins_only("A"), pins) for t in tools for s in ("drc", "lvs")}
    return {k: "" if "clean" in out else out["why"] for k, out in asked.items()}


def sign_off(cell, ref, pins=None) -> dict[tuple[str, str], dict]:
    """{(tool, stage): `ask`} of every tool that runs here, DRC and LVS."""
    with ThreadPoolExecutor(4) as pool:
        jobs = {(t, s): pool.submit(ask, cell, s, t, ref, pins) for (t, s), why in refusals().items() if not why}
        return {k: job.result() for k, job in jobs.items()}


def meets(expect: dict, stage: str, said) -> bool:
    """Is a verdict (`ask`'s `said`) what an entry's `expect` states? DRC "clean" is no marker, {"fails": ids} exactly
    those rule ids failing. LVS "match" is a match, {"mismatch": why} is none."""
    want = expect[stage]
    if stage == "drc":
        return said == (want if want == "clean" else {"fails": sorted(want["fails"])})
    return said == ("match" if want == "match" else "mismatch")


def magic(cell, stage: str = "drc", ref=None, pins=None) -> dict | None:
    """`ask` of Magic (with Netgen), or None where it does not run: a predicate on it is then left out."""
    out = ask(cell, stage, "magic", ref, pins)
    return out if "clean" in out else None


def report(out: dict, key: str = "report") -> str:
    """The text of a file an answer names: its `report`, `log` or `netlist`."""
    with open(os.path.join(out["workdir"], out[key]), encoding="utf-8") as f:
        return f.read()


def parasitics(cell) -> dict[tuple[str, str], float] | None:
    """Magic's parasitic capacitances of `cell` (fF), {(net, net): C} with the net names sorted. The extraction splits a
    net at its resistances (`net.n0`, `net.t1`); here it is one. An unnamed well (`w_0_0#`) is the substrate, VSUBS."""
    if (out := magic(cell, "pex")) is None:
        return None
    caps: dict = {}
    for *nets, c in re.findall(r"^C\S+ (\S+) (\S+) ([\d.e+-]+)f", report(out, "netlist"), re.M):
        key = tuple(sorted(re.sub(r"^w_\S+#$", "VSUBS", n.split(".")[0]) for n in nets))
        caps[key] = caps.get(key, 0.0) + float(c)
    return caps


def property_errors(text: str) -> dict[str, list[tuple[float, float]]]:
    """property -> [(layout, reference)] from the property-error lines of Netgen's report."""
    out: dict[str, list] = {}
    for m in re.finditer(r"^ (\w+) circuit1: ([\d.e+-]+)\s+circuit2: ([\d.e+-]+)", text, re.M):
        out.setdefault(m.group(1), []).append((float(m.group(2)), float(m.group(3))))
    return out


def _kit_script(cell, script: str, *args: str, rc: str = "") -> str:
    """What the kit's Magic script `script` prints for `cell`, whose GDS is `top.gds` where it runs. `rc` follows the
    kit's own lines in the `.magicrc` there."""
    work = scratch(script)
    V.write_gds(cell, os.path.join(work, "top.gds"), "top", V.pins_of(cell))
    with open(os.path.join(work, ".magicrc"), "w", encoding="utf-8") as f:
        f.write(f"source {MAGIC}/sky130A.magicrc\n{rc}\n")
    return subprocess.run(["python3", os.path.join(MAGIC, script), *(a.format(work=work) for a in args)], cwd=work,
                          env={**os.environ, "PDK_ROOT": os.path.dirname(KIT)}, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=600).stdout


def antenna(cell) -> list[dict]:
    """The violations of the kit's `check_antenna.py`: [{plane, ratio, limit, gate}], the gate's box in 5 nm units. Magic
    names them in words only in its antenna debug mode."""
    text = _kit_script(cell, "check_antenna.py", "{work}/top", rc="gds read top.gds\nantennacheck debug")
    if "antennacheck finished." not in text:
        raise RuntimeError(f"check_antenna.py did not run: {text[-2000:]}")
    return [{"plane": m[1], "ratio": float(m[2]), "limit": float(m[3]), "gate": [int(m[i]) for i in range(4, 8)]}
            for m in re.finditer(r"Antenna violation detected at plane (\S+)\s+Effective antenna ratio (\S+) > limit (\S+)"
                                 r"\s+Gate rect \((-?\d+) (-?\d+)\) to \((-?\d+) (-?\d+)\)", text)]


def density(cell) -> list[dict]:
    """The densities the kit's `check_density.py` finds: [{layer: density}], one per 70 µm tile."""
    text = _kit_script(cell, "check_density.py", "top.gds")
    tiles = [{k: float(v) for k, v in re.findall(r"^(FOM|POLY|LI1|MET[1-5]): ([-\d.e]+)$", tile, re.M)}
             for tile in text.split("Density results for tile")[1:]]
    if not tiles:
        raise RuntimeError(f"check_density.py did not run: {text[-2000:]}")
    return tiles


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
