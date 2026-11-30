# Changelog

What changed for someone writing layouts with `rla`. Newest first.

## 0.2.0 (2026-11-30)

- New technology: `rla.asap7` lays out ASAP7, the 7 nm predictive FinFET PDK. `NmosFin` and
  `PmosFin` take `nfin` fins, `nf` fingers on the fixed 54 nm gate pitch (L = 20 nm) and a VT
  (rvt, lvt, slvt), with dummy gates at both ends, LISD source/drain contacts and one LIG gate
  contact, all brought up to m1 pins. `PtapFin`, `NtapFin` and an m1-m3 `ViaStack` complete it.
  Rules are literals with their DRM rule ids; no PDK checkout is needed.
- `examples/asap7/cells.py`: an inverter and a 2-fin differential pair from those tiles. Both, and
  every tile variant in `tests/test_asap7.py`, pass the OpenROAD-flow-scripts KLayout DRC deck.
- `rla.Tech` moved from `rla.sky130` into `rla` (`rla.sky130.Tech` still works), so a technology
  module no longer needs LayoutRack to define its layers.

## 0.1.1 (2026-11-30)

- Removed `rla.generators` (`diff_pair`, `current_mirror`, `mos_cap`, `res_array`) and its eight
  example records; write layouts with the rla library (relations, routes, `rla.sky130` devices).

## 0.1.0 (2026-11-29)

The first release.

- `rla`: UC Berkeley Substrate 2's layout model in Python on a Zig core. Lengths carry units, x
  and y never mix, centres are exact, everything stays on the 5 nm grid.
- Relations: `require` and `solve` place `.free()` instances exactly; a contradiction raises
  `rla.Infeasible` naming the line, a centre between grid points raises `rla.OffGrid`.
- Routes whose legs stay attached, and templates on them: `strap`, `mirror`, `shield`, `star`,
  `htree`, `ring`, `mesh`, `meander`.
- SKY130 device generators in `rla.sky130` (MOS tiles, taps and guard rings, poly resistor, MIM
  cap, varactor, diodes, deep-n-well NMOS, via stacks, PDK cells), ported from Substrate 2.
- `rla.generators`: `diff_pair`, `current_mirror`, `mos_cap` and `res_array` from plain
  parameters, with their ports renamed to the caller's nets. Schemify's layout plugin calls it.
- `rla.kit`: MOS array placement, straps and tap rings shared by the examples and generators.
- Design rules, cut arrays, layers and DRC/LVS decks come from LayoutRack; `rla.verify` runs
  Magic DRC and Netgen LVS through `layoutrack.runs`.
- GDS read and write, to-scale SVG drawings with a legend.
- 178 SKY130 example circuits, each checked by Magic DRC, Netgen LVS and its own measured
  property, catalogued in `examples/EXAMPLES.md`.
- Packaging: `scripts/wheel_backend.py` builds the wheel and an sdist (`zig build py` plus a
  zip), with Zig 0.18.0-dev.1151.
