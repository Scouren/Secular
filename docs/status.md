# Secular status

The goal checklist and where each item stands. User-facing overview: [README](../README.md).

## Done means

Open PDKs only (sky130 first). rla keeps no PDK tables: rule values, cut arrays, layers, decks and
the DRC/extraction/LVS runs come from LayoutRack (`../LayoutRack`: `layoutrack.pdk(name)`'s `query()`,
`layer()`, `deck(stage, tool)`, and `layoutrack.runs`); devices, models and reference netlists from
SpiceRack (`pdk.devices`, `sprack.Circuit`). SpiceRack holds no layout data. Still rla's own: the
SKY130 drawing-layer connections (`rla.connect.SKY130`), until LayoutRack maps Magic's connect section.

| # | Item | Done when | Status |
|---|---|---|---|
| 1 | Runtime registry (ADR-1) | Python blocks and SpiceRack devices resolve; missing/duplicate/mismatch errors name the candidates; cache keys are canonical | done (SpiceRack devices: `rla.sky130.device(name)`, `MissingImplementation` lists the generators) |
| 2 | Relations and solve (ADR-2, 3) | difference + affine + exact centres; `infeasible`/`off_grid`/`unsupported` name source lines; bounded `either` → `exhausted` | done |
| 3 | Relative routing (plan 12) | legs, `cell.route`, `inst.ports`, `strap`/`mirror`/`shield`/`meander`/`star`/`htree`/`ring`; routes stay attached when parameters change | done (`tests/test_route.py`); route checks (`spacing`, `star_only`, `differential`) are constructors until `rla.check` (check.zig kernels) lands |
| 4 | Connectivity (ADR-4, 6) | exact shape contact incl. ports, per the PDK's layer connections; nets extracted; shorts, opens and floating gates reported (basic ERC) | done (`rla.connect`, `src/connect.zig`); devices read as Magic does (`connect.devices`: a MOS channel splits its diffusion, a polyres body is no conductor, via3 inside capm is mimcc); SKY130 connections are an explicit drawing-layer list until LayoutRack maps Magic's connect section |
| 5 | Regions (ADR-5) | union, difference, offset with holes; contour guard ring and density computed exactly | done for Manhattan (`rla.region`, `src/region.zig`); 45° edges raise `Unsupported` |
| 6 | Electrical facts (ADR-7) | per-layout facts (currents, net classes); EM width floor; rules lacking inputs report `unknown` | done (`rla.check.Facts`, `em_width_floor`, `em_width`; kernels in `src/check.zig`) |
| 7 | SKY130 rules from LayoutRack | every generator value a LayoutRack role query, traceable to its rule id, file and line | done: `rla.sky130.rule(id)` asks `QUERIES[id]` (`answer(id)` gives the provenance), `cut` asks `cut_array`, layers from `Pdk.layer`; values pinned in `tests/test_layoutrack_contract.py` |
| 8 | SKY130 devices | nfet/pfet multi-finger tiles, n/p taps, poly resistor, MIM cap, contact/via stacks, ported from upstream `pdks/sky130`; each passes Magic DRC and a one-device Netgen LVS | done: `rla.sky130`; `tests/test_sky130_devices.py` (`nix develop .#check`, `PDK_ROOT=~/.volare`); also `Diode`, `Varactor`, `IsoNmosTile`, and PDK fixed cells (`fixed`: pnp, vpp caps; `seal_ring`) read from the PDK's GDS by the core's `gds_read`; MOS tiles take any gate length `l=` on the 5 nm grid from 150 nm (poly.1a) to 100 µm (the model bin), clean in DRC and LVS; a MOS bulk pin sits on a tap's contacted li1, never on the well (`terminals(..., bulk=[tap.io.vnb])`), so a device whose well no tap ties down fails LVS |
| 9 | Verification harness | `rla.verify(cell)` runs Magic DRC and Netgen LVS (decks from LayoutRack; reference netlist from SpiceRack); results are structured | done: `rla.verify.verify(cell, reference, pdk)`; DRC, extraction and LVS are `layoutrack.runs` plans (`job`/`run`/`results`, `Job.plan`), except a cell with PDK views (bipolars, vpp caps, seal ring: rla's Magic script, which preloads them); `antenna_job`, `density_job` (the PDK's Magic scripts, which `layoutrack.runs` does not plan); `drc_job(style="drc(fast)" | "drc(full)")`; pin labels are core GDS TEXT records |
| 10 | Upstream inverter | `examples/latest/sky130_inverter` ported; DRC and LVS clean | done: `examples/inverter/sky130.py` (also clean in `drc(full)`) |
| 11 | Real-circuit atlas | each of the 121 techniques as its simplest real SKY130 circuit: DRC clean, LVS clean, the technique's predicate checked on the devices; counterexamples fail in the tool as intended | done: `examples/<category>/real.py` on the shared `examples/real_common.py` (see `examples/EXAMPLES.md`); `scripts/render_real.py` → 161 real circuits in `examples/real/` (121 atlas cases + 40 additions: 39 textbook cases from Hastings, Balasa-Graeb, Lampaert, Charbon, Lienig-Thiele and the CC/DAC papers, plus the upstream inverter), all `passed: true` on Magic `drc(fast)` + Netgen LVS + the predicates; `tests/test_real_circuits.py` |
| 13 | Quality | all tests pass on the native core; Zig lint clean; plan docs match the code | ongoing: full suite green native and `RLA_CORE=ref` (tools included); grid holes closed (eager moves, path half widths raise `OffGrid`); generator fixes from the correct-by-construction audit (IsoNmosTile p-tap, urpm.1a, varactor var.1/var.2) |
| 14 | Generators for a host program | `diff_pair`, `current_mirror`, `mos_cap`, `res_array` with pin renaming, DRC clean and LVS matching their reference netlist on sky130 | done: `rla.generators` on the shared placement and strap helpers `rla.kit`; `examples/generators/real.py` (8 records, n and p), `tests/test_generators.py`; limits: `diff_pair` w >= 735 nm (three met1 tracks), `res_array` w one of `RES_WIDTHS`, l a multiple of 10 nm and >= 540 nm (li.3 between heads) |

Out of scope for this goal: the analog optimiser (P2), Philis interop, gm/Id sizing, the versioned
design database with undo, PDKs other than sky130 (gf180 and IHP follow LayoutRack), and Calibre.
