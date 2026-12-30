Secular is rla, a Python library that lays out circuits as relations. No tools: write an rla
script, run it with python.run.

- `import rla; from rla import nm, um, vec, mid, E, N`. Lengths carry units (`600*nm`).
- SKY130: `from rla.sky130 import SKY130, NmosTile, rule` (project on sky130A, pdk.use);
  `rla.Library(SKY130).layout(NmosTile(w=1*um, l=1*um, nf=2))`, `rule("met1.2")`.
- ASAP7: `from rla.asap7 import ASAP7, NmosFin, PmosFin, PtapFin, NtapFin, ViaStack`;
  `NmosFin(nfin=2, nf=1)`, L fixed 20 nm, layers m1-m3.
- `c = rla.Cell("top", TECH)`; `c.rect(name, w, h, at=a.lr + vec(300*nm, 0), layer=, net=)`;
  `c.route(name, at=p, legs=[E(x), N(y)], layer=, width=, net=)`.
- Relations: `i = c.instance(sub).free()`, `c.require(i.left >= j.right + 1*um)`, `c.solve()`.
- GDS: `import rla.verify`; `rla.verify.write_gds(c, path, cell, pins)` labels pins; write
  `out/.schemify/tools/layout/<block>/<cell>.gds`, pass that path minus `out/` in `stage`; on
  Accept layout.drc and layout.lvs read it there.
