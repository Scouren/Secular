"""ESD on real SKY130: an RC-triggered supply clamp, laid out and simulated.

    cell = lib.layout(RcClamp())     # R + MIM trigger, three inverters, a wide NMOS across VDD-VSS

The trigger's timing is checked in ngspice (through SpiceRack's sky130A models)
on the reference circuit, which Netgen LVS ties to the layout. No ESD
snapback model exists in the open kit: the claim is the trigger, not the
clamp's current capability.
"""
import os
import re
import shutil
import subprocess

from rla import Bundle, InOut, Io, Length, Point, Polygon, Rect, Shape, block, flatten, layout, nm, region, um
from rla.route import E, N, S, W
from rla.sky130 import M1_LINE, RIGHT, SKY130, Diode, DiodePd2nw, MimCap, NmosTile, PrecisionResistorCell, cut, rule

from inverter.sky130 import Inverter
from real_common import (CLEAN, MIM, NFET, NWELL_DEPTH, PFET, RES, SDM, TAP_W, check, component_nets, cuts, drawn,
                         joined_check, mos, reference, scratch, sky130a, stack, strap_mos, tap_ring, unit_array, wire)

INV = Inverter(nw=1200 * nm, pw=2400 * nm)          # examples/inverter: upstream's test sizes
R_W, R_L = 350 * nm, 8750 * nm                      # xhigh_po: about 50 kΩ
C_SIDE = 14 * um                                    # MIM: about 0.4 pF, so R·C is about 20 ns
CLAMP_W, CLAMP_NF = 3 * um, 8
GAP = 1500 * nm


@block(io=Io(VDD=InOut, VSS=InOut))
class RcClamp:
    """Hastings' RC-triggered rail clamp: R (VDD to X) and C (X to VSS) hold X low through a fast
    VDD edge; three inverters turn that into a high gate G on a wide NMOS from VDD to VSS. On a
    slow power-up X follows VDD and the clamp stays off."""
    gap: Length = GAP


@layout(RcClamp, SKY130)
def rc_clamp_layout(self: RcClamp, cell):
    invs = [cell.generate(INV, f"inv{k}") for k in range(3)]
    for a, b in zip(invs, invs[1:]):
        b.align("to_the_right", a, self.gap)
    clamp = cell.generate(NmosTile(CLAMP_W, CLAMP_NF, RIGHT), "unit.C.0.0").align("to_the_right", invs[-1], self.gap)
    res = cell.generate(PrecisionResistorCell(R_W, R_L, "vert"), "R").align("to_the_left", invs[0], -self.gap)
    io = [i.io for i in invs]
    y0, vdd_y, vss_y = io[0].din.cy, io[0].vdd.cy, io[0].vss.cy
    mid = lambda sh: (sh.bbox.b + sh.bbox.t) // 2
    res.translate(0 * nm, (mid(io[0].din) - mid(res.io.n)) * nm)      # R's lower head on the chain level: X
    cap = cell.generate(MimCap(C_SIDE, C_SIDE), "C").align("to_the_left", res, -self.gap)
    cap.translate(0 * nm, (mid(io[0].vss) - cap.io.n.bbox.b - 2000) * nm)   # the tab reaches below the VSS rail
    m1 = strap_mos(cell, {"C": [clamp]}, {"C": ("G", "VDD")}, source="VSS")
    cell.solve()
    sd = clamp.io.sd
    x_vdd, x_vss = sd[CLAMP_NF - 3].cx, sd[CLAMP_NF].cx        # a drain and the last source, 1.29 µm apart
    # VDD: R's top head down to the rail, along the n-taps, up from the clamp's drain strap on met2.
    rt = res.io.p
    cuts(cell, "r.top", rt.center, "li1", "met1")
    for k, i in enumerate(io):
        cuts(cell, f"vdd{k}", i.vdd.center, "li1", "met1")
        cuts(cell, f"vss{k}", i.vss.center, "li1", "met1")
    vdd = wire(cell, "VDD", rt.center, [S(vdd_y), E(x_vdd)], "met1", "VDD")
    stack(cell, "vdd.top", Point(x_vdd, vdd_y))
    stack(cell, "vdd.bot", Point(x_vdd, m1["VDD"].shape.cy))
    wire(cell, "vdd.m2", Point(x_vdd, m1["VDD"].shape.cy), [N(vdd_y)], "met2", "VDD")
    # VSS: the MIM's bottom-plate tab, along the p-taps, down from the clamp's source strap on met2.
    tab = cap.io.n
    stack(cell, "vss.tab", Point(tab.cx, vss_y), "met1", "met3")
    vss = wire(cell, "VSS", Point(tab.cx, vss_y), [E(x_vss)], "met1", "VSS")
    stack(cell, "vss.top", Point(x_vss, m1["VSS"].shape.cy))
    stack(cell, "vss.bot", Point(x_vss, vss_y))
    wire(cell, "vss.m2", Point(x_vss, m1["VSS"].shape.cy), [S(vss_y)], "met2", "VSS")
    # X: the MIM's top plate out west on met4, down to met1, east over R's lower head to inverter 0's input.
    xl = cap.io.p.left - 1500 * nm - 140 * nm
    wire(cell, "x.m4", Point(cap.io.p.left + 1 * um, y0), [W(xl)], "met4", "X")
    cuts(cell, "x.via3", Point(xl, y0), "met3", "met4")
    stack(cell, "x.down", Point(xl, y0), "met1", "met3")
    cuts(cell, "r.bot", Point(res.io.n.cx, y0), "li1", "met1")
    cuts(cell, "x.in", Point(io[0].din.cx, y0), "li1", "met1")
    wire(cell, "X", Point(xl, y0), [E(io[0].din.cx)], "met1", "X")
    # The chain: each output leaves 700 nm above the chain level (an inverter's input and output
    # contacts are too close for two met1 pads side by side) and drops to the next input in the gap.
    y1 = y0 + 700 * nm
    for k, (a, b) in enumerate(zip(io, io[1:])):
        cuts(cell, f"o{k}", Point(a.dout.cx, y1), "li1", "met1")
        cuts(cell, f"i{k + 1}", Point(b.din.cx, y0), "li1", "met1")
        wire(cell, f"n{k}", Point(a.dout.cx, y1), [E(b.din.cx - 900 * nm), S(y0), E(b.din.cx)], "met1", f"n{k}")
    g = m1["G"].shape
    cuts(cell, "o2", Point(io[2].dout.cx, y1), "li1", "met1")
    wire(cell, "G", Point(io[2].dout.cx, y1), [E(clamp.left - 500 * nm), S(g.cy), E(g.left + 200 * nm)], "met1", "G")
    cell.solve()
    return Bundle(VDD=vdd.shape, VSS=vss.shape)


def _rows(sim: bool = False):
    """The clamp's devices. `sim`: the clamp NMOS as eight one-finger 3 µm devices (the same
    channel), since ngspice's sky130 binning rejects w = 24 µm at nf = 8."""
    rows = [(RES, ("VDD", "X", "VSS"), dict(w=R_W.int() / 1000, l=R_L.int() / 1000), 1),
            (MIM, ("X", "VSS"), dict(w=C_SIDE.int() / 1000, l=C_SIDE.int() / 1000), 1)]
    for a, b in (("X", "n0"), ("n0", "n1"), ("n1", "G")):
        rows += [(NFET, (b, a, "VSS", "VSS"), mos(1.2), 1), (PFET, (b, a, "VDD", "VDD"), mos(2.4), 1)]
    w = CLAMP_W.int() / 1000
    rows.append((NFET, ("VDD", "G", "VSS", "VSS"), mos(w, 1), CLAMP_NF) if sim else
                (NFET, ("VDD", "G", "VSS", "VSS"), mos(w * CLAMP_NF, CLAMP_NF), 1))
    return rows


def rc_rail_clamp(lib, pdk):
    return lib.layout(RcClamp()), reference(pdk, ("VDD", "VSS"), _rows()), None


def simulate(pdk, rise: float, stop: float, r_scale: float = 1.0) -> dict:
    """ngspice on the reference (`_rows(sim=True)`, sky130A tt, 27 °C) with VDD a 0 → 1.8 V ramp
    over `rise` s: {"gmax": max V(G), "imax": max clamp supply current (A)}; `r_scale` stretches
    R's length (and so τ)."""
    rows = _rows(sim=True)
    rows[0] = (RES, rows[0][1], dict(rows[0][2], l=rows[0][2]["l"] * r_scale), 1)
    net = reference(pdk, ("VDD", "VSS", "G"), rows).netlist("ngspice").rsplit(".end", 1)[0]
    tb = (f"Vdd VDD 0 PWL(0 0 {rise} 1.8)\nXt VDD 0 G top\n.tran {rise / 200} {stop}\n"
          ".meas tran gmax MAX v(G)\n.meas tran imin MIN i(Vdd)\n.end\n")
    work = scratch("rc-clamp")
    with open(os.path.join(work, "tb.sp"), "w", encoding="utf-8") as f:
        f.write(net + tb)
    out = subprocess.run(["ngspice", "-b", "tb.sp"], cwd=work, capture_output=True, text=True, timeout=600).stdout
    got = dict(re.findall(r"^(gmax|imin)\s*=\s*([-\d.e+]+)", out, re.M))
    return {"gmax": float(got["gmax"]), "imax": -float(got["imin"])}


VT = 0.45      # V: below this the clamp NMOS is off (sky130 nfet_01v8 tt V_T is about 0.5 V)


def rc_rail_clamp_predicates(cell):
    io = {k: cell[f"inv{k}"].io for k in range(3)}
    c, r, cap = cell["unit.C.0.0"].io, cell["R"].io, cell["C"].io
    m = cell["C"]
    bottom = next(q for q in m.cell.shapes if q.layer == "met3").transformed(m.transformation)   # plate and tab
    out = [joined_check(cell, "X: R's lower head, the MIM top plate and inverter 0's input", [r.n, cap.p, io[0].din]),
           joined_check(cell, "VDD: R's upper head, every n-tap and the clamp drains", [r.p, *(i.vdd for i in io.values()),
                                                                                   *c.sd[1::2]]),
           joined_check(cell, "VSS: the MIM bottom plate, every p-tap and the clamp sources",
                        [bottom, *(i.vss for i in io.values()), *c.sd[0::2]]),
           joined_check(cell, "the third inverter drives the clamp gates", [io[2].dout, *c.g]),
           joined_check(cell, "VDD and VSS are separate", [r.p, bottom], expected=False)]
    if sky130a() is None or not shutil.which("ngspice"):
        return out
    pdk = sky130a()
    edge, slow, fast = simulate(pdk, 1.8e-9, 100e-9), simulate(pdk, 1e-3, 1.2e-3), simulate(pdk, 1e-6, 2e-6)
    long_tau = simulate(pdk, 1e-6, 2e-6, r_scale=50)
    fmt = lambda s: f"V(G) max {s['gmax']:.3f} V, clamp current max {s['imax'] * 1e3:.3f} mA"
    return out + [
        check("fires on a 1 V/ns VDD edge (gate above VDD/2)", True, edge["gmax"] > 0.9, fmt(edge)),
        check(f"quiet on a 1 ms power-up ramp (gate below {VT} V)", True, slow["gmax"] < VT, fmt(slow)),
        check(f"quiet on a 1 µs power-up ramp (gate below {VT} V)", True, fast["gmax"] < VT, fmt(fast)),
        check("wrong way: τ × 50 (about 1 µs) false-triggers on the 1 µs power-up", True, long_tau["gmax"] > 0.9,
              fmt(long_tau))]


# ------------------------------------------------ dual and antiparallel diodes
# Hastings 3e §14.4.1 (Antiparallel Diodes, Fig 14.27; Dual Diodes, Fig 14.28): an N+/substrate
# diode (Diode, diode_pw2nd) and a P+/n-well diode (DiodePd2nw, diode_pd2nw), both contacted
# over their whole area through an mcon array under a met1 plate.

R_SQ = 0.125           # Ω/□ met1: sky130A.tech extract `resist (allm1)/metal1 125` (mΩ/□)
ESD_R = 2.0            # Ω: Hastings §14.4.1 (Dual Diodes): ESD metal between two pins at most two ohms
D_W, D_L = 3 * um, 5 * um
PAD = 10 * um          # the met1 landing standing in for the bondpad
LEAD_L = 8 * um        # pad edge to each diode's contact plate
LEAD_W = 4 * um        # Hastings: "a wide low-resistance metal trace"; the wrong way uses a 0.35 µm signal width


def _plate(cell, name: str, li, net: str) -> Shape:
    """A cuts-only mcon array inside li1 shape `li` (100 nm in, MCON pitch) and a met1 plate over
    `li`'s box: the diode's contact. Returns the plate."""
    _, size, sep = cut("MCON")
    b, pitch = li.bbox, size + sep
    nx, ny = ((s - 200 + sep) // pitch for s in (b.r - b.l, b.t - b.b))
    x0 = (b.l + (b.r - b.l - (nx * pitch - sep)) // 2) // 5 * 5
    y0 = (b.b + (b.t - b.b - (ny * pitch - sep)) // 2) // 5 * 5
    for i in range(nx):
        for j in range(ny):
            x, y = x0 + i * pitch, y0 + j * pitch
            cell.draw(Shape("mcon", Rect(x, y, x + size, y + size), net=net, name=f"{name}.mcon.{i}.{j}"))
    return cell.draw(Shape("met1", b, net=net, name=f"{name}.plate"))


@block(io=Io(IO=InOut, VSS=InOut, VDD=InOut))
class DualDiodes:
    """Hastings Fig 14.28: pad IO with D1 (N+ in the substrate: anode VSS through a contacted p-tap
    ring, cathode IO) left of it and D2 (P+ in n-well: anode IO, cathode VDD on its n-tap) right
    of it, each on a `lead` wide met1 lead; an n-tap ring on VDD round D1's p-tap ring (the
    electron-collecting ring Hastings puts between the dual diodes and other circuitry), tied
    to D2's cathode on met2."""
    lead: Length = LEAD_W


@block(io=Io(GND2=InOut, VSS=InOut))
class AntiparallelDiodes:
    """Hastings Fig 14.27: D1 (N+ in the substrate) from VSS (the substrate, through a p-tap ring)
    to GND2, D2 (P+ in n-well) from GND2 to VSS (its n-tap, joined to the ring on met2): a
    forward diode each way between the two grounds. GND2 is a met1 landing on wide leads."""
    lead: Length = LEAD_W


def _diode_pair(self, cell, dual: bool):
    """D1 in its rings, the met1 landing (`pad`), D2; returns (pad, VSS ring li1, D2's cathode li1)."""
    lib, top = cell.lib, "IO" if dual else "GND2"
    d1 = cell.instance(lib.layout(Diode(D_W, D_L)), "D1")
    around = Rect(-SDM, -SDM, D_W.int() + SDM, D_L.int() + SDM)            # D1's nsdm
    pring = tap_ring(cell, "esd.p", around, clearance=600 * nm, net="VSS")
    rings = [pring]
    if dual:
        rings.append(tap_ring(cell, "esd.n", around.expand(600 * nm + TAP_W * nm), clearance=600 * nm, net="VDD", n=True))
    p1 = _plate(cell, "D1", d1.io.p, top)
    yc, h = D_L.int() // 2, self.lead.int() // 2
    pad = cell.draw(Shape("met1", Rect(p1.bbox.r + LEAD_L.int(), yc - PAD.int() // 2, p1.bbox.r + LEAD_L.int() + PAD.int(),
                                       yc + PAD.int() // 2), net=top, name="pad"))
    d2t = lib.layout(DiodePd2nw(D_W, D_L))
    d2 = cell.instance(d2t, "D2").translate((pad.bbox.r + LEAD_L.int() - d2t.bundle.a.bbox.l) * nm, 0 * nm)
    p2 = _plate(cell, "D2", d2.io.a, top)
    for k, (l, r) in enumerate(((p1.bbox.r, pad.bbox.l), (pad.bbox.r, p2.bbox.l))):
        cell.draw(Shape("met1", Rect(l, yc - h, r, yc + h), net=top, name=f"lead.{k}"))
    # D2's cathode joins the outer ring (VDD, dual) or the p-tap ring (VSS, antiparallel) on met2.
    ring, k = rings[-1].N.member, d2.io.k
    net = "VDD" if dual else "VSS"
    at = Point(k.cx, k.top - 400 * nm)
    stack(cell, "k.up", Point(ring.cx, ring.cy), "li1", "met2")
    stack(cell, "k.down", at, "li1", "met2")
    wire(cell, "k.m2", Point(ring.cx, ring.cy), [E(at.x), S(at.y)], "met2", net)
    cell.solve()
    return pad, pring.S.member, k


@layout(DualDiodes, SKY130)
def dual_diodes_layout(self: DualDiodes, cell):
    pad, vss, vdd = _diode_pair(self, cell, True)
    return Bundle(IO=pad, VSS=vss, VDD=vdd)


@layout(AntiparallelDiodes, SKY130)
def antiparallel_diodes_layout(self: AntiparallelDiodes, cell):
    pad, vss, _ = _diode_pair(self, cell, False)
    return Bundle(GND2=pad, VSS=vss)


def _d_lines(top: str, k2: str) -> str:
    """The two diodes as Magic extracts them (the PDK subcircuits' inner D elements, as in
    tests/test_sky130_devices.py): D1 on (VSS, top), D2 on (top, k2), area µm² and pj µm."""
    p1, p2 = Diode(D_W, D_L).params(), DiodePd2nw(D_W, D_L).params()
    return (f"D0 VSS {top} {Diode.device} area={p1['area']} pj={p1['perimeter']}\n"
            f"D1 {top} {k2} {DiodePd2nw.device} area={p2['area']} pj={p2['perimeter']}\n")


def dual_diode_pad(lib, pdk):
    return lib.layout(DualDiodes()), f".subckt top IO VSS VDD\n{_d_lines('IO', 'VDD')}.ends top\n", None


def dual_diode_narrow(lib, pdk):
    return lib.layout(DualDiodes(lead=350 * nm)), f".subckt top IO VSS VDD\n{_d_lines('IO', 'VDD')}.ends top\n", None


def antiparallel_diodes(lib, pdk):
    return lib.layout(AntiparallelDiodes()), f".subckt top GND2 VSS\n{_d_lines('GND2', 'VSS')}.ends top\n", None


def _lead_checks(cell, wide: bool) -> list[dict]:
    """Each lead's met1 resistance, R_SQ · length / width of the drawn rectangle (current along x)."""
    out = []
    for k, what in enumerate(("pad to D1", "pad to D2")):
        r = cell[f"lead.{k}"].bbox
        ohm = R_SQ * (r.r - r.l) / (r.t - r.b)
        out.append(check(f"metal {what} at most {ESD_R:g} Ω (Hastings §14.4.1)", wide, ohm <= ESD_R,
                         f"{(r.r - r.l) / 1000:g} µm × {(r.t - r.b) / 1000:g} µm of met1 at {R_SQ} Ω/□: {ohm:.2f} Ω"))
    return out


def _diode_checks(cell, top: str, k2: str) -> list[dict]:
    d1, d2 = cell["D1"].io, cell["D2"].io
    hole = region.native("union", [s for s in cell.shapes if s.name.startswith("esd.p.tap.")])["polygons"]
    closed = len(hole) == 1 and len(hole[0]) == 2
    diff1 = [r for r in flatten(cell) if r["layer"] == "diff" and r["name"].startswith("D1/")]
    inside = region.area(region.subtract(diff1, [Polygon(hole[0][1])])) if closed else None
    ring = next(s for s in cell.shapes if s.name.startswith("esd.p.li."))
    return [joined_check(cell, f"{top}: the landing, D1's cathode and D2's anode", [cell["pad"], d1.p, d2.a]),
            joined_check(cell, f"{k2}: D2's cathode (its n-tap) and the {'outer n-tap' if k2 == 'VDD' else 'p-tap'} ring",
                         [d2.k, next(s for s in cell.shapes if s.name.startswith(("esd.n.li." if k2 == "VDD" else "esd.p.li.")))]),
            check("D1's anode: a closed p-tap ring round it on VSS (the substrate contact)", (True, 0, ["VSS"]),
                  (closed, inside, component_nets(cell, [ring])), "ring closed, D1 diffusion outside the hole (nm²), net")]


def dual_diode_pad_predicates(cell):
    return _diode_checks(cell, "IO", "VDD") + _lead_checks(cell, True)


def dual_diode_narrow_predicates(cell):
    return _diode_checks(cell, "IO", "VDD") + _lead_checks(cell, False)


def apd_simulate(pdk) -> dict:
    """ngspice DC (sky130A tt, 27 °C) of the two diodes as extracted, VSS at 0 V: V(GND2) -> the
    current (A) into GND2, swept -0.7 .. 0.7 V in 0.1 V steps."""
    lib = os.path.join(pdk.root, "sky130A/libs.tech/ngspice/sky130.lib.spice")
    net = _d_lines("GND2", "0").replace("D0 VSS ", "D0 0 ")
    tb = f"* antiparallel diodes\n.lib {lib} tt\n{net}V1 GND2 0 0\n.dc V1 -0.7 0.7 0.1\n.print dc i(V1)\n.end\n"
    work = scratch("apd")
    with open(os.path.join(work, "tb.sp"), "w", encoding="utf-8") as f:
        f.write(tb)
    out = subprocess.run(["ngspice", "-b", "tb.sp"], cwd=work, capture_output=True, text=True, timeout=600).stdout
    return {round(float(v), 1): -float(i) for v, i in re.findall(r"^\d+\s+([-\d.e+]+)\s+([-\d.e+]+)\s*$", out, re.M)}


def antiparallel_diodes_predicates(cell):
    out = _diode_checks(cell, "GND2", "VSS") + _lead_checks(cell, True)
    if sky130a() is None or not shutil.which("ngspice"):
        return out
    i = apd_simulate(sky130a())
    fmt = ", ".join(f"{v:+g} V: {i[v]:.3g} A" for v in (-0.7, -0.2, 0.2, 0.7))
    return out + [check("conducts both ways at ±0.7 V (|I| > 1 µA, opposite signs)", True,
                        i[0.7] > 1e-6 and i[-0.7] < -1e-6, fmt),
                  check("blocks at ±0.2 V (|I| < 1 nA)", True, max(abs(i[0.2]), abs(i[-0.2])) < 1e-9, fmt)]


# ----------------------------------------------- GGNMOS with drain ballast
# Hastings 3e §14.4.1 (GGNMOS, Fig 14.30): more NMoat between the drain contacts and the gate
# than the minimum improves robustness ("drain ballasting"); §14.2.3 Fig 14.12: the
# electron-collecting n-ring round a pad-connected NMOS, ideally as wide as the well is deep.

GG_W, GG_NF = 2 * um, 8
DCGS = 1 * um          # drain contact to gate: this example's choice past licon.11; the open deck has no ESD rule
ECGR_W = NWELL_DEPTH   # n-tap ring width: the n-well depth (SkyWater Table 3b), so its n-well is wider still


@block(io=Io(IO=InOut, VSS=InOut, VDD=InOut))
class BallastedClamp:
    """A grounded-gate NMOS (drain IO; gate, source and bulk VSS) with `ballast` more space
    between gate and drain contact than between gate and source contact (NmosTile `ballast`), in
    a contacted p-tap ring on VSS and an n-tap ring `ring` wide in its n-well on VDD."""
    ballast: Length = DCGS - 55 * nm
    ring: Length = ECGR_W * nm


@layout(BallastedClamp, SKY130)
def ballasted_clamp_layout(self: BallastedClamp, cell):
    clamp = unit_array(cell, NmosTile(GG_W, GG_NF, RIGHT, ballast=self.ballast), ["C"], gap=(0 * nm, 0 * nm))
    m1 = strap_mos(cell, clamp, {"C": ("VSS", "IO")}, source="VSS")      # gate-grounded: gate on the source
    cell.solve()
    c = clamp["C"][0]
    mine = [c.bbox] + [s.bbox for s in cell.shapes if s.name.startswith(("VSS.", "IO."))]
    around = Rect(min(b.l for b in mine), min(b.b for b in mine), max(b.r for b in mine), max(b.t for b in mine))
    pring = tap_ring(cell, "esd.p", around, clearance=500 * nm, net="VSS")
    nring = tap_ring(cell, "esd.n", around.expand(500 * nm + TAP_W * nm), clearance=600 * nm, net="VDD", n=True,
                     width=self.ring)
    src, w = m1["VSS"].shape, pring.W.member          # source strap onto the p-tap ring: S = B = VSS
    ys, h, xw = (src.bbox.b + src.bbox.t) // 2, M1_LINE // 2, w.bbox.l + (w.bbox.r - w.bbox.l) // 2
    cuts(cell, "esd.p.src", Point(w.cx, src.cy), "li1", "met1", net="VSS")
    cell.draw(Shape("met1", Rect(xw - h, ys - h, src.bbox.l, ys + h), net="VSS", name="esd.p.src.m1"))
    return Bundle(IO=m1["IO"].shape, VSS=pring.S.member, VDD=nring.S.member)


def ggnmos_drain_ballast(lib, pdk):
    ref = reference(pdk, ("IO", "VSS", "VDD"), [
        (NFET, ("IO", "VSS", "VSS", "VSS"), mos(GG_W.int() / 1000 * GG_NF, GG_NF), 1)])
    return lib.layout(BallastedClamp()), ref, None


def _contact_to_gate(cell, unit: str) -> dict[str, set]:
    """{"drain": {...}, "source": {...}}: every gate's spacing (nm) to the nearest licon column on
    each side, measured on the drawn poly, diff and licon of instance `unit`."""
    u = cell[unit]
    diff = next(r for l, r in drawn(cell, unit) if l == "diff")
    gates = [r for l, r in drawn(cell, unit, layer="poly") if r.b < diff.b and r.t > diff.t and r.l > diff.l]
    cols = sorted({(r.l, r.r) for l, r in drawn(cell, unit, layer="licon1") if r.b >= diff.b and r.t <= diff.t})
    drains = {(s.bbox.l + s.bbox.r) // 2 for s in u.io.sd[1::2]}
    out = {"drain": set(), "source": set()}
    for g in gates:
        lo = max((c for c in cols if c[1] <= g.l), key=lambda c: c[1])
        hi = min((c for c in cols if c[0] >= g.r), key=lambda c: c[0])
        for c, gap in ((lo, g.l - lo[1]), (hi, hi[0] - g.r)):
            out["drain" if (c[0] + c[1]) // 2 in drains else "source"].add(gap)
    return out


def ggnmos_drain_ballast_predicates(cell):
    c = cell["unit.C.0.0"]
    gaps = _contact_to_gate(cell, "unit.C.0.0")
    ntap = [s.bbox for s in cell.shapes if s.name.startswith("esd.n.tap.") and s.layer == "tap"]
    nwell = [s.bbox for s in cell.shapes if s.name.startswith("esd.n.nwell.") and s.layer == "nwell"]
    narrow = lambda rs: min(min(r.r - r.l, r.t - r.b) for r in rs)
    hole = lambda r: region.native("union", [s for s in cell.shapes if s.name.startswith(r + ".tap.")])["polygons"]
    closed = [len(p) == 1 and len(p[0]) == 2 for p in (hole("esd.p"), hole("esd.n"))]
    diff = [r for r in flatten(cell) if r["layer"] == "diff" and r["name"].startswith("unit.C")]
    outside = region.area(region.subtract(diff, [Polygon(hole("esd.p")[0][1])])) if closed[0] else None
    li = lambda r: [next(s for s in cell.shapes if s.name.startswith(r + ".li."))]
    return [check("drain contact to gate: DCGS (1 µm) at every drain side", [DCGS.int()], sorted(gaps["drain"]),
                  f"nm, {GG_NF} gates; licon.11 is {rule('licon.11', 'nfet,nfetlvt')}"),
            check("source contact to gate: licon.11 (the ballast is the drain side only)",
                  [rule("licon.11", "nfet,nfetlvt")], sorted(gaps["source"]), "nm"),
            check(f"n-tap ring (ECGR) at least the n-well depth ({NWELL_DEPTH} nm) wide, its n-well wider", (True, True),
                  (narrow(ntap) >= NWELL_DEPTH, narrow(nwell) > NWELL_DEPTH), f"tap {narrow(ntap)} nm, n-well {narrow(nwell)} nm"),
            check("both rings closed, the clamp diffusion inside the p-tap ring", (True, True, 0), (*closed, outside)),
            check("p-tap ring on VSS, n-tap ring on VDD", (["VSS"], ["VDD"]),
                  (component_nets(cell, li("esd.p")), component_nets(cell, li("esd.n")))),
            joined_check(cell, "gate grounded: gates, sources and the p-tap ring one conductor",
                         [*c.io.g, *c.io.sd[0::2], *li("esd.p")])]


REAL = {
    "rc-rail-clamp": {
        "title": "RC-triggered supply clamp",
        "about": "Hastings 3e §14.4.1, Fig 14.31: an RC-triggered rail clamp. An xhigh_po resistor (0.35 × 8.75 µm, "
                 "about 50 kΩ) from VDD to X and a 14 × 14 µm MIM (about 0.4 pF, bottom plate on VSS, the low-impedance "
                 "side, Hastings §7.1.3) from X to VSS set τ ≈ 20 ns; three inverters turn a low X into a high gate on "
                 "an NmosTile(w = 3 µm, nf = 8) clamp from VDD to VSS. Wired on met1 rails along the inverters' taps, "
                 "met2 risers into the clamp's straps and a met4 lead off the MIM's top plate. ngspice on the "
                 "reference circuit (LVS ties it to the layout): the gate goes high on a 1 V/ns edge and stays below "
                 "V_T on 1 ms and 1 µs power-up ramps; with τ fifty times longer (about 1 µs, the wrong way) the 1 µs "
                 "power-up fires the clamp. A 1 ms ramp does not fire even then, so the false trigger needs a fast "
                 "power-up. No snapback or current-capability claim: the open kit has no ESD model.",
        "build": rc_rail_clamp,
        "show": ("RcClamp", "rc_clamp_layout", "_rows", "simulate", "rc_rail_clamp_predicates"),
        "expect": CLEAN,
        "predicates": rc_rail_clamp_predicates,
    },
    "dual-diode-pad": {
        "title": "Dual-diode pad protection",
        "about": "Hastings 3e §14.4.1 (Dual Diodes), Fig 14.28: pad IO clamped to the substrate by D1 "
                 "(diode_pw2nd: Diode 3 × 5 µm, anode VSS through a contacted p-tap ring) and to VDD by D2 "
                 "(diode_pd2nw: DiodePd2nw 3 × 5 µm, its n-tap the cathode on VDD), each contacted over its whole area "
                 "under a met1 plate and fed by a 4 µm wide, 8 µm long met1 lead (0.25 Ω at 0.125 Ω/□, under "
                 "Hastings' two-ohm rule). An n-tap ring in its own n-well on VDD rings D1 (the electron-collecting "
                 "ring Hastings places between the dual diodes and other circuitry). The VDD rail clamp the scheme "
                 "relies on is rc-rail-clamp; the 10 µm met1 landing stands in for the bondpad. No ESD model: "
                 "connectivity, LVS of both diodes (area, perimeter) and the lead resistance are claimed.",
        "build": dual_diode_pad,
        "show": ("DualDiodes", "_diode_pair", "dual_diodes_layout", "_plate", "_d_lines", "dual_diode_pad"),
        "expect": CLEAN,
        "predicates": dual_diode_pad_predicates,
    },
    "dual-diode-narrow-leads": {
        "title": "Dual diodes on signal-width leads (wrong way)",
        "about": "Hastings 3e §14.4.1 (Dual Diodes), Fig 14.28 and eq 14.4: the dual-diode-pad layout with 0.35 µm "
                 "met1 leads, a signal width. DRC and LVS pass; each 8 µm lead is 2.86 Ω, over the two-ohm limit on "
                 "the metal an ESD current crosses, so the lead predicates fail (expected).",
        "build": dual_diode_narrow,
        "show": ("DualDiodes", "_lead_checks", "dual_diode_narrow"),
        "expect": CLEAN,
        "predicates": dual_diode_narrow_predicates,
    },
    "antiparallel-diodes": {
        "title": "Antiparallel diodes between grounds",
        "about": "Hastings 3e §14.4.1 (Antiparallel Diodes), Fig 14.27: D1 (diode_pw2nd, N+ in the substrate) from "
                 "VSS to GND2 and D2 (diode_pd2nw, P+ in n-well) from GND2 to VSS, its n-tap joined to D1's p-tap ring "
                 "on met2; GND2 a met1 landing on 4 µm leads. One stripe each rather than the book's interdigitated "
                 "fingers. ngspice (sky130A tt) on the two diodes as Magic extracts them: a forward diode each way "
                 "at ±0.7 V, blocking at ±0.2 V. Hastings' electron-collecting ring round the structure is shown in "
                 "dual-diode-pad, not here.",
        "build": antiparallel_diodes,
        "show": ("AntiparallelDiodes", "_diode_pair", "antiparallel_diodes_layout", "apd_simulate"),
        "expect": CLEAN,
        "predicates": antiparallel_diodes_predicates,
    },
    "ggnmos-drain-ballast": {
        "title": "GGNMOS clamp with drain ballast and a wide electron ring",
        "about": "Hastings 3e §14.4.1 (GGNMOS, Fig 14.30): a gate-grounded NmosTile(w = 2 µm, nf = 8) clamp, drain "
                 "IO, gate, source and bulk VSS, with `ballast` so every drain contact sits 1 µm from its gate "
                 "(\"larger overlaps of NMoat over contact improve robustness\") while every source contact keeps "
                 "licon.11 (55 nm). A contacted p-tap ring on VSS, and outside it an n-tap ring in its own n-well on "
                 "VDD that is 1.1 µm wide: Hastings §14.2.3 Fig 14.12 wants an electron-collecting ring at least as "
                 "wide as the well is deep, and the SkyWater PDK's junction-depth table (rules/assumptions, Table "
                 "3b) gives the n-well 1.1 µm (p-well 0.75 µm). SKY130's s/d is silicided and the open deck has no "
                 "silicide block or ESD rule, so the 1 µm is this example's choice and no ballast resistance is "
                 "claimed: the spacing, rings and connectivity are.",
        "build": ggnmos_drain_ballast,
        "show": ("BallastedClamp", "ballasted_clamp_layout", "_contact_to_gate", "ggnmos_drain_ballast"),
        "expect": CLEAN,
        "predicates": ggnmos_drain_ballast_predicates,
    },
}
