# Changelog

What changed for someone writing layouts with `rla`. Newest first.

## 0.3.1 (2026-12-29)

- Fixed: the nitride cut (npc) of SKY130's transistors reached 80 nm past the gate contact, and that of a half dummy
  90 nm, where `licon.15` asks 100. **Draw again any layout made with `NmosTile`, `PmosTile`
  or `IsoNmosTile`.** Of the open tools only GPurify checks this rule, so Magic and KLayout passed such a layout. Nothing
  else of a transistor moved, but one with `half_dummy` is 10 nm taller.

## 0.3.0 (2026-12-28)

- New: `rla.verify.check(cell, stage, tool=, kit=)` runs DRC, LVS, ERC or PEX through Schemify's checks plugin:
  KLayout, Magic with Netgen, GPurify, Calibre on a host, or a program of yours, with the kit's own files. The plugin
  comes from a Schemify checkout, or from `$SCHEMIFY_CHECKS`.
- Removed from `rla.verify`: `verify`, `Job`, `drc_job`, `lvs_job`, `antenna_job`, `density_job`, `run`, `results`, `env`
  and `available`, and `pdk_view` of the PDK's fixed cells. `write_gds` and `pins_of` are as they were, and the kit's
  `check_antenna.py` and `check_density.py` run from `examples/real_common.py`. Magic gets the GDS alone, no longer the
  PDK's own views of its cells: it extracts no vpp capacitor (KLayout does) and marks the seal ring's corners.
- `write_gds` puts the pin and label of an odd-shaped piece of metal on the metal: on its largest rectangle, where it was
  the middle of the bounding box, which may be beside it. KLayout found no such pin.
- Magic checks with the kit's full DRC deck, not the fast one: 21 example circuits now name the rules it marks (LU.2, LU.3,
  rpm.1, licon.16, capm.11), and each example's record says what every tool found.
- The kit is ciel's sky130A (`~/.ciel`, open_pdks 8afc8346), volare's before. Its Magic extracts a poly resistor as the
  device of its width, with an `l` 0.12 µm over the block's `length`, and a diode as the PDK's subcircuit.
- `rla.sky130` and `rla.kit` need no PDK on the machine. SKY130's layers, rules and cut arrays are literals under their
  rule ids (`rla.sky130.RULES`, `CUTS`), as ASAP7's already were; `tests/test_sky130_deck.py` compares them with the kit's
  own decks. The values are the same, so every layout is.
- Removed: `rla.sky130.PDK`, `QUERIES`, `answer` and `Missing`. `rule(id)` answers the rules in `RULES` and raises
  `KeyError` for any other id.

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
