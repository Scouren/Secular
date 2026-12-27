# Changelog

What changed for someone writing layouts with `rla`. Newest first.

## Unreleased

- `rla.sky130` and `rla.kit` need neither a PDK nor LayoutRack on the machine. SKY130's layers, rules and
  cut arrays are literals under their rule ids (`rla.sky130.RULES`, `CUTS`), as ASAP7's already were;
  `tests/test_layoutrack_contract.py` compares each with the PDK's own decks. The values are the same, so
  every layout is. `rla.verify`'s DRC and LVS jobs still run through LayoutRack.
- Removed: `rla.sky130.PDK`, `QUERIES`, `answer` and `Missing`. `rule(id)` answers the rules in `RULES` and
  raises `KeyError` for any other id; ask `layoutrack.pdk("sky130A").rules()` for the rest of the deck.

## 0.2.1 (2026-11-30)

- `examples/asap7/ota5t.py`: the 5-transistor OTA of Schemify's ASAP7 example (common-centroid
  input pair, PMOS mirror load, NMOS tail and bias diode; pins INP, INN, IBIAS, OUT, VDD, VSS), one
  nf = 1 tile per finger, rows joined by m2 track bands. KLayout DRC clean; `tests/test_asap7.py`
  checks its nets and that its devices are the schematic's (M1-M6, terminals and fins).
- `examples/asap7/cells.py` also writes `inv_rvt.gds`: the inverter with pins A, Y, VDD, VSS.
- `rla.sky130` imports on a kit whose LayoutRack answers lack some rules (ciel's sky130A has no
  answer for urpm.1a, licon.5a/5c and nwell.6). Such a module constant is now `rla.sky130.Missing`,
  which raises the lookup's `KeyError` only when a generator uses it (the poly resistor, the diode,
  the deep-n-well NMOS); MOS tiles and taps draw as before. `tests/test_sky130_kit.py` checks it.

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
