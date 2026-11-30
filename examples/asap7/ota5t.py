"""A 5-transistor OTA in ASAP7 from `rla.asap7` tiles: an NMOS input pair, a PMOS mirror load,
an NMOS tail and its bias diode; Schemify's examples/asap7/ota5t.shcomp.

    PYTHONPATH=python python3 examples/asap7/ota5t.py OUTDIR       # OUTDIR/ota5t.gds

    M1 nmos d=mir  g=INP   s=tail     M3 pmos d=mir g=mir s=VDD (diode)
    M2 nmos d=OUT  g=INN   s=tail     M4 pmos d=OUT g=mir s=VDD
    M5 nmos d=tail g=IBIAS s=VSS      M6 nmos d=IBIAS g=IBIAS s=VSS (bias diode)

Every finger is its own nf = 1 tile (its own diffusion and dummy gates), so a device of nf
fingers is nf tiles. Rows, bottom to top: p-tap, tail, input pair, load, n-tap. The pair and
the load are interdigitated common-centroid (ABBA ABBA ...). Every tile is reflected (gate
contact up), so in each tile the left s/d line sits under its gate pad and can only run down,
the right one can run up past it. Between two rows a band of m2 tracks joins them: the lower
row's gate pads reach up to the gate tracks on m1 stubs, its right lines rise to the s/d
tracks, the upper row's left lines come down to them. A spare track between the two groups
keeps the stubs 27 nm clear of the lines coming down. One m3 riser joins mir to the load's gates.
The tail row is M6 halves either side of M5.

Pins (as the schematic's): INP, INN, IBIAS, OUT on m2; VDD, VSS on the tap rails (m1).
"""
import os
import sys

from rla import Bundle, In, InOut, Io, Library, Out, Rect, Shape, Transform, block, layout
from rla.asap7 import ASAP7, BOUND_B, CPP, CUT, FIN_P, M_LEN, SEL_V, NmosFin, NtapFin, PmosFin, PtapFin, ViaStack
from rla.verify import write_gds

W = 3 * CPP        # an nf = 1 tile
PITCH = 2 * CUT    # m2 track pitch: 18 wide, 18 apart (M2.S.1)
REACH = M_LEN // 2  # how far a line runs past the centre of the via that ends it


@block(io=Io(INP=In, INN=In, IBIAS=In, OUT=Out, VDD=InOut, VSS=InOut))
class Ota5t:
    """`nf_*` fingers of `nfin_*` fins: in = M1, M2; load = M3, M4; tail = M5; bias = M6
    (`nf_bias = 0`: none). `vt` for all. Defaults are ota5t.shcomp's."""
    nfin_in: int = 2
    nf_in: int = 2
    nfin_load: int = 2
    nf_load: int = 2
    nfin_tail: int = 4
    nf_tail: int = 2
    nfin_bias: int = 2
    nf_bias: int = 2
    vt: str = "rvt"


def _abba(n: int, a: str, b: str) -> list[str]:
    return [c for i in range(n) for c in ((a, b) if i % 2 == 0 else (b, a))]


@layout(Ota5t, ASAP7)
def ota5t_layout(t: Ota5t, cell):
    half = t.nf_bias // 2
    rows = {"tail": ["M6"] * half + ["M5"] * t.nf_tail + ["M6"] * (t.nf_bias - half),
            "pair": _abba(t.nf_in, "M1", "M2"), "load": _abba(t.nf_load, "M3", "M4")}
    nfin = {"M1": t.nfin_in, "M2": t.nfin_in, "M3": t.nfin_load, "M4": t.nfin_load, "M5": t.nfin_tail,
            "M6": t.nfin_bias}
    span = max(len(r) for r in rows.values()) * W
    lx = {k: (span - len(r) * W) // 2 // W * W for k, r in rows.items()}       # centred, on the tile grid
    a = {k: FIN_P * max(nfin[d] for d in r) for k, r in rows.items()}          # deepest active of each row
    reach = {k: max(v, M_LEN) for k, v in a.items()}                           # s/d line length below the row line
    gap = 2 * PITCH - 2 * REACH                                                   # a spare track: stub top to line bottom
    assert gap >= 27                                                              # M1.S.3
    # Row lines (the reflected tiles' active tops) and tracks, bottom to top.
    y = {"tail": 0}
    tr = {"IBIAS": 2 * PITCH, "tail": 4 * PITCH}
    y["pair"] = tr["tail"] + REACH + 27 + reach["pair"]                         # tail's right lines clear the pair's
    tr |= {"INP": y["pair"] + 2 * PITCH, "INN": y["pair"] + 3 * PITCH,
           "mir": y["pair"] + 5 * PITCH, "OUT": y["pair"] + 6 * PITCH}
    y["load"] = tr["OUT"] + REACH + 27 + reach["load"]
    tr["mirg"] = y["load"] + 2 * PITCH                                          # the load's gates, mir

    vias = {k: [] for k in tr}                                                    # track -> x of its m1-m2 vias

    def m1(x: int, b: int, top: int):
        cell.draw(Shape("m1", Rect(x - CUT // 2, b, x + CUT // 2, top)))

    def via(net: str, x: int):
        vias[net].append(x)
        cell.generate(ViaStack("m1", "m2")).transform(Transform("R0", x, tr[net]))

    gate_net = {"M1": "INP", "M2": "INN", "M3": "mirg", "M4": "mirg", "M5": "IBIAS", "M6": "IBIAS"}
    left_net = {"M1": "tail", "M2": "tail", "M3": "mir", "M4": "OUT", "M5": None, "M6": None}  # down; None: VSS
    right_net = {"M1": "mir", "M2": "OUT", "M3": None, "M4": None, "M5": "tail", "M6": "IBIAS"}  # up; None: VDD
    rails = {}
    for row, devs in rows.items():
        mos = PmosFin if row == "load" else NmosFin
        for k, dev in enumerate(devs):
            x0 = lx[row] + k * W
            i = cell.generate(mos(nfin[dev], 1, t.vt)).transform(Transform.reflect_vert()).transform(
                Transform("R0", x0, y[row]))
            g, l, r = i.io.g.bbox, i.io.sd[0].bbox, i.io.sd[1].bbox
            sx = g.l + CUT // 2                                                   # gate stub, clear of the gate V0
            m1(sx, g.b, tr[gate_net[dev]] + REACH)
            via(gate_net[dev], sx)
            lx_, rx_ = (l.l + l.r) // 2, (r.l + r.r) // 2
            if left_net[dev]:
                m1(lx_, tr[left_net[dev]] - REACH, l.t)
                via(left_net[dev], lx_)
            else:
                rails.setdefault("VSS", []).append((lx_, l.t))
            if right_net[dev]:
                m1(rx_, r.b, tr[right_net[dev]] + REACH)
                via(right_net[dev], rx_)
            else:
                rails.setdefault("VDD", []).append((rx_, r.b))

    # Taps: as wide as their row, columns between its lines.
    nt, nl = len(rows["tail"]), len(rows["load"])
    ptap = cell.generate(PtapFin(1, 3 * nt - 2)).transform(
        Transform("R0", lx["tail"], -a["tail"] - SEL_V - (FIN_P + SEL_V)))
    vss = ptap.io.vnb
    ntap_y = tr["mirg"] + REACH + 27 - (FIN_P - CUT) // 2                       # its rail 27 above the gate stubs
    ntap = cell.generate(NtapFin(1, 3 * nl - 2)).transform(Transform("R0", lx["load"], ntap_y))
    vdd = ntap.io.vpb
    for x, top in rails["VSS"]:
        m1(x, vss.bbox.b, top)
    for x, b in rails.get("VDD", []):
        m1(x, b, vdd.bbox.t)
    # The load's n-well, continued up to the n-tap's.
    cell.draw(Shape("nwell", Rect(lx["load"], y["load"] - BOUND_B, lx["load"] + nl * W, ntap_y - SEL_V)))

    # mir up to the load's gates: one m3 riser left of everything.
    xr = min(lx.values()) - CPP
    for net in ("mir", "mirg"):
        vias[net].append(xr)
        cell.generate(ViaStack("m2", "m3")).transform(Transform("R0", xr, tr[net]))
    cell.draw(Shape("m3", Rect(xr - CUT // 2, tr["mir"], xr + CUT // 2, tr["mirg"])))

    tracks = {}
    for net, xs in vias.items():
        tracks[net] = cell.draw(Shape("m2", Rect(min(xs) - REACH, tr[net] - CUT // 2, max(xs) + REACH, tr[net] + CUT // 2),
                                      net="mir" if net == "mirg" else net))
    return Bundle(INP=tracks["INP"], INN=tracks["INN"], IBIAS=tracks["IBIAS"], OUT=tracks["OUT"], VDD=vdd, VSS=vss)


def write(outdir: str, ota: Ota5t | None = None) -> str:
    """Write OUTDIR/ota5t.gds (top cell "ota5t", pins labelled); returns its path."""
    cell = Library(ASAP7).layout(ota or Ota5t())
    path = os.path.join(outdir, "ota5t.gds")
    write_gds(cell, path, "ota5t", {k: [s] for k, s in cell.bundle.items()})
    return path


if __name__ == "__main__":
    os.makedirs(sys.argv[1], exist_ok=True)
    print(write(sys.argv[1]))
