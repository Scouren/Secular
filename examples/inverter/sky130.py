"""Upstream `examples/latest/sky130_inverter`, ported near line for line.

    lib = rla.Library(SKY130)
    cell = lib.layout(Inverter(nw=1200*nm, pw=2400*nm))       # upstream's test sizes
    rla.verify.check(cell, "lvs", tool="magic", kit="~/.ciel/sky130A", netlist=schematic(cell_block, pdk), top="inverter")

Line by line, upstream `src/layout.rs` (left) and `inverter_layout` (right):

    38-39  cell.generate(NmosTile::new(nw, L150, 1).with_gate_dir(Left))   nmos = cell.generate(NmosTile(nw, 1, LEFT))
    40-41  cell.generate(PmosTile::new(pw, L150, 1).with_gate_dir(Left))   pmos = cell.generate(PmosTile(pw, 1, LEFT))
    45     nmos.transform_mut(Transformation::reflect_vert())             nmos.transform(Transform.reflect_vert())
    46     pmos.align_mut(Above, pmos.bbox_rect(), nmos.bbox_rect(), 600)  pmos.align_mut("above", pmos.bbox, nmos.bbox, 600*nm)
    50-55  dout = Shape(Li1, nmos.io().sd[1]...bounding_union(pmos sd[1]))  dout = Shape("li1", nmos.io.sd[1].bounding_union(pmos.io.sd[1]))
    56     cell.draw(dout.clone())                                         cell.draw(dout)
    58-63  din = Shape(Li1, nmos.io().g[0]...bounding_union(pmos g[0]))    din = Shape("li1", nmos.io.g[0].bounding_union(pmos.io.g[0]))
    64     cell.draw(din.clone())                                          cell.draw(din)
    68     ntap = cell.generate(NtapTile::new(2, 2))                       ntap = cell.generate(NtapTile(2, 2))
    69     ntap.align_mut(Above, ntap.bbox_rect(), pmos.bbox_rect(), 0)    ntap.align_mut("above", ntap.bbox, pmos.bbox)
    70-75  ntap.align_mut(CenterHorizontal, ..., pmos.bbox_rect(), 0)      ntap.align_mut("center_horizontal", ntap.bbox, pmos.bbox)
    77     ptap = cell.generate(PtapTile::new(2, 2))                       ptap = cell.generate(PtapTile(2, 2))
    78     ptap.align_mut(Beneath, ptap.bbox_rect(), nmos.bbox_rect(), -20) ptap.align_mut("beneath", ptap.bbox, nmos.bbox, -20*nm)
    79-84  ptap.align_mut(CenterHorizontal, ..., nmos.bbox_rect(), 0)      ptap.align_mut("center_horizontal", ptap.bbox, nmos.bbox)
    86     vdd = ntap.io().vpb.primary.clone()                             vdd = ntap.io.vpb
    87     vss = ptap.io().vnb.primary.clone()                             vss = ptap.io.vnb
    89     nmos_s = nmos.io().sd[0].bbox_rect()                            nmos_s = nmos.io.sd[0].bbox
    90-93  vss_conn = Rect::from_spans(nmos_s.hspan(), Span(vss bot, top)) vss_conn = Rect.from_spans(nmos_s.hspan(), Span(vss.bbox.b, nmos_s.t))
    94     cell.draw(Shape::new(Li1, vss_conn))                            cell.draw(Shape("li1", vss_conn))
    96     pmos_s = pmos.io().sd[0].bbox_rect()                            pmos_s = pmos.io.sd[0].bbox
    97-100 vdd_conn = Rect::from_spans(pmos_s.hspan(), Span(bot, vdd top)) vdd_conn = Rect.from_spans(pmos_s.hspan(), Span(pmos_s.b, vdd.bbox.t))
    101    cell.draw(Shape::new(Li1, vdd_conn))                            cell.draw(Shape("li1", vdd_conn))
    105-108 cell.draw(ntap) ... cell.draw(pmos)                            (generate already placed them in the cell)
    110-117 Ok((CellBundle { vdd, vss, din, dout }, ()))                   return Bundle(vdd=vdd, vss=vss, din=din, dout=dout)

`schematic` is upstream `src/lib.rs:324-346`, as a SpiceRack netlist.
"""
from rla import Bundle, In, InOut, Io, Length, Out, Rect, Shape, Span, Transform, block, layout, nm
from rla.sky130 import LEFT, SKY130, NmosTile, NtapTile, PmosTile, PtapTile


@block(io=Io(vdd=InOut, vss=InOut, din=In, dout=Out))
class Inverter:
    """lib.rs:313-320."""
    nw: Length  # NMOS width
    pw: Length  # PMOS width


@layout(Inverter, SKY130)
def inverter_layout(self: Inverter, cell):
    nmos = cell.generate(NmosTile(self.nw, 1, LEFT))
    pmos = cell.generate(PmosTile(self.pw, 1, LEFT))

    nmos.transform(Transform.reflect_vert())
    pmos.align_mut("above", pmos.bbox, nmos.bbox, 600 * nm)

    dout = Shape("li1", nmos.io.sd[1].bounding_union(pmos.io.sd[1]))
    cell.draw(dout)

    din = Shape("li1", nmos.io.g[0].bounding_union(pmos.io.g[0]))
    cell.draw(din)

    ntap = cell.generate(NtapTile(2, 2))
    ntap.align_mut("above", ntap.bbox, pmos.bbox)
    ntap.align_mut("center_horizontal", ntap.bbox, pmos.bbox)

    ptap = cell.generate(PtapTile(2, 2))
    ptap.align_mut("beneath", ptap.bbox, nmos.bbox, -20 * nm)
    ptap.align_mut("center_horizontal", ptap.bbox, nmos.bbox)

    vdd = ntap.io.vpb
    vss = ptap.io.vnb

    nmos_s = nmos.io.sd[0].bbox
    vss_conn = Rect.from_spans(nmos_s.hspan(), Span(vss.bbox.b, nmos_s.t))
    cell.draw(Shape("li1", vss_conn))

    pmos_s = pmos.io.sd[0].bbox
    vdd_conn = Rect.from_spans(pmos_s.hspan(), Span(pmos_s.b, vdd.bbox.t))
    cell.draw(Shape("li1", vdd_conn))

    return Bundle(vdd=vdd, vss=vss, din=din, dout=dout)


def schematic(inv: Inverter, pdk, name: str = "inverter"):
    """lib.rs:324-346: the same inverter as a SpiceRack circuit (sky130 lengths are µm)."""
    import sprack
    um_ = lambda x: float(x.dbu) / 1000
    c = sprack.Circuit(name, pdk=pdk)
    with c.subckt(name, "vdd", "vss", "din", "dout") as s:
        s.sky130_fd_pr__nfet_01v8("nmos", "dout", "din", "vss", "vss", w=um_(inv.nw), l=0.15, nf=1)
        s.sky130_fd_pr__pfet_01v8("pmos", "dout", "din", "vdd", "vdd", w=um_(inv.pw), l=0.15, nf=1)
    return c


def build(lib, pdk):
    """The circuit `scripts/render_real.py` draws and verifies: (cell, reference, pins)."""
    inv = Inverter(nw=1200 * nm, pw=2400 * nm)
    return lib.layout(inv), (schematic(inv, pdk, "top") if pdk else None), None


#: Real circuits in this module, for scripts/render_real.py and the site.
REAL = {
    "inverter": {
        "title": "CMOS inverter (upstream Substrate 2 example)",
        "about": "UC Berkeley Substrate 2's sky130_inverter ported near line for line: NMOS and PMOS tiles "
                 "placed with eager align, li1 straps from bounding unions of the device ports, "
                 "n-tap and p-tap tiles. nw = 1.2 µm, pw = 2.4 µm.",
        "build": build,
        "show": ("Inverter", "inverter_layout"),
    },
}
