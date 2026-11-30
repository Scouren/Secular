# Changelog

What changed for someone writing layouts with `rla`. Newest first.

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
