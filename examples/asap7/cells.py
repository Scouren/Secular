"""Two ASAP7 cells built from `rla.asap7` tiles: an inverter and a 2-fin NMOS differential pair.

    PYTHONPATH=python python3 examples/asap7/cells.py OUTDIR   # OUTDIR/{inverter,inv_rvt,diff_pair}.gds

Each GDS carries m1/m2/m3 pin shapes and labels (`rla.verify.write_gds`). Both pass the KLayout
deck of OpenROAD-flow-scripts (`flow/platforms/asap7/drc/asap7.lydrc`): tests/test_asap7.py.
"""
import os
import sys

from rla import Bundle, In, InOut, Io, Library, Out, Rect, Shape, Transform, block, layout
from rla.asap7 import ASAP7, BOUND_B, CPP, CUT, FIN_P, SEL_V, NmosFin, NtapFin, PmosFin, PtapFin, ViaStack
from rla.verify import write_gds


def _m1(cell, a: Rect, b: Rect) -> Shape:
    """An m1 line over the x span of `a`, joining it to `b` vertically."""
    return cell.draw(Shape("m1", Rect(a.l, min(a.b, b.b), a.r, max(a.t, b.t))))


@block(io=Io(vdd=InOut, vss=InOut, din=In, dout=Out))
class Inverter:
    """NMOS (gate contact up) under a PMOS that shares its gate contact, as ORFS INVx1; a tap
    under and over them. 3 fins each by default, as INVx1."""
    nfin_n: int = 3
    nfin_p: int = 3


@layout(Inverter, ASAP7)
def inverter_layout(t: Inverter, cell):
    an, ap = FIN_P * t.nfin_n, FIN_P * t.nfin_p
    nmos = cell.generate(NmosFin(t.nfin_n)).transform(Transform.reflect_vert())
    pmos = cell.generate(PmosFin(t.nfin_p)).transform(Transform("R0", 0, -2 * BOUND_B))
    ptap = cell.generate(PtapFin(1, 1)).transform(Transform("R0", 0, -(an + SEL_V) - (FIN_P + SEL_V)))
    ntap = cell.generate(NtapFin(1, 1)).transform(Transform("R0", 0, -2 * BOUND_B + ap + 2 * SEL_V))
    n, p = nmos.io, pmos.io
    dout = _m1(cell, n.sd[1].bbox, p.sd[1].bbox)
    _m1(cell, n.sd[0].bbox, ptap.io.vnb.bbox)
    _m1(cell, p.sd[0].bbox, ntap.io.vpb.bbox)
    return Bundle(vdd=ntap.io.vpb, vss=ptap.io.vnb, din=n.g, dout=dout)


@block(io=Io(d1=InOut, d2=InOut, g1=In, g2=In, s=InOut, b=InOut))
class DiffPair:
    """Two `NmosFin(nfin)` side by side (gate contacts up), their inner s/d joined on m2 and
    brought up to m3 at the centre (`s`), a p-tap under both (`b`)."""
    nfin: int = 2


@layout(DiffPair, ASAP7)
def diff_pair_layout(t: DiffPair, cell):
    a = FIN_P * t.nfin
    w = 3 * CPP                                            # an nf = 1 tile
    m1 = cell.generate(NmosFin(t.nfin)).transform(Transform.reflect_vert())
    m2 = cell.generate(NmosFin(t.nfin)).transform(Transform.reflect_vert()).transform(Transform("R0", w, 0))
    tap = cell.generate(PtapFin(1, 4)).transform(Transform("R0", 0, -(a + SEL_V) - (FIN_P + SEL_V)))
    y = -((a - CUT) // 2 + CUT // 2)                       # the s/d V0s' centre line
    left, right = m1.io.sd[1].bbox, m2.io.sd[0].bbox
    for s in (left, right):
        cell.generate(ViaStack("m1", "m2")).transform(Transform("R0", (s.l + s.r) // 2, y))
    cell.draw(Shape("m2", Rect((left.l + left.r) // 2, y - CUT // 2, (right.l + right.r) // 2, y + CUT // 2)))
    tail = cell.generate(ViaStack("m2", "m3")).transform(Transform("R0", w, y))
    return Bundle(d1=m1.io.sd[0], d2=m2.io.sd[1], g1=m1.io.g, g2=m2.io.g, s=tail.io.top, b=tap.io.vnb)


# inv_rvt: the inverter under the pin names of Schemify's ASAP7 examples.
INV_RVT_PINS = {"din": "A", "dout": "Y", "vdd": "VDD", "vss": "VSS"}


def write(outdir: str) -> dict[str, str]:
    """Write inverter.gds, inv_rvt.gds and diff_pair.gds into `outdir`; returns cell name -> path."""
    lib, out = Library(ASAP7), {}
    for name, blk, rename in (("inverter", Inverter(), {}), ("inv_rvt", Inverter(), INV_RVT_PINS),
                              ("diff_pair", DiffPair(), {})):
        cell = lib.layout(blk)
        out[name] = os.path.join(outdir, f"{name}.gds")
        write_gds(cell, out[name], name, {rename.get(k, k): [s] for k, s in cell.bundle.items()})
    return out


if __name__ == "__main__":
    os.makedirs(sys.argv[1], exist_ok=True)
    for path in write(sys.argv[1]).values():
        print(path)
