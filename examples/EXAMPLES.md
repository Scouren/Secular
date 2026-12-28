# Examples: real SKY130 layout techniques

Each example is the smallest real SKY130 circuit that shows one analog layout technique. Each was
built with `rla` and checked three ways:
- **DRC and LVS**, using the PDK's own decks, in every tool that
  [Schemify's checks plugin](../README.md#check-it) can run: Magic with Netgen, KLayout, GPurify;
- **the technique's own check**, measured on the drawn devices (centroids, mirror images, unit counts,
  extracted R or C).

Many have a *wrong-way* partner that must fail, for the reason the textbooks give. Sources:
- the Relative Layout Atlas's 121 techniques (case ids kept);
- Hastings, *The Art of Analog Layout* (3rd ed.), and the layout papers and books cited in each example.

## Find an example

1. **Scan the [catalogue](#catalogue)** below. It's grouped by topic, one row per example: `id`, what it
   shows, and what the tools must report.
2. **Search the records,** e.g. `grep -l "common centroid" examples/real/*.json`.
   `examples/real/<id>.json` holds the full description (`about`), including the textbook citation.
3. **Search by device or helper,** e.g. `grep -n "MimCap\|PtapTile" examples/*/real.py`.

## Read an example

| You want | Look at |
|---|---|
| What it shows and why, with sources | `about` in `examples/real/<id>.json` |
| The code | `source` in the record (`examples/<category>/real.py`). The entry `REAL["<id>"]` names its `build` function, and `show` lists the block, layout and helpers that matter |
| The layout | `examples/real/<id>.svg` (to scale: implants hidden, wells dashed, contacts and vias as dark squares, matched units outlined by label, ports labelled, legend and scale bar) and `<id>.gds` (open in KLayout or Magic) |
| What was checked, and the results | in the record: `expect`, `predicates` (each with `name`, `expected`, `actual`, `passed`, `detail`), `checks` (what each tool said, null for no verdict), `disagrees` (which of those are not `expect`) and `passed` |

In a record, `expect` is what Magic and Netgen must say: `{"drc": "clean", "lvs": "match"}`, or exactly how
they fail:
- `{"drc": {"fails": ["met1.6"]}}` must fail DRC on exactly those rule ids: the point of a counterexample, or
  a rule so small a circuit does not meet (LU.2 and LU.3, a tap within 15 µm; rpm.1, a lone resistor's implant);
- `{"lvs": {"mismatch": "<why>"}}` must fail LVS for that reason.

A predicate with `expected: false` is a property that must **not** hold. For example, ABBA's second
moments differ.

## What "passed" means, and what it doesn't

- **Magic's DRC (the full deck) and Netgen's LVS say what `expect` does,** and every predicate passes. Where
  Netgen has no verdict (Magic extracts no vpp capacitor from a GDS), the next tool's counts.
- **The other tools may say otherwise.** `disagrees` in the record names them, the
  [catalogue](#where-the-tools-disagree) counts them, and a tool that starts to say something new fails the tests.
- **LVS is Netgen with SKY130's setup.** It merges parallel and series devices and ignores `nf`.
  So unit counts and ratios are checked by the predicates, not by LVS.
- **Not sign-off.** There is no PEX, no simulation of performance (except where an example says so),
  and no inductance or Q for the RF structures (the open kit has no inductor model).
- **Variable gate length:** examples that need realistic L use `NmosTile/PmosTile(l=)` and say which
  Hastings table set it.
- **Bulk terminals are pinned on contacted taps,** so a layout without its tap would fail LVS.

## Add an example

1. **Pick the category file:** `examples/<category>/real.py`. It must be one level deep; tests and the
   renderer find only `examples/*/real.py`.
2. **Write the circuit** as an `@block` + `@layout` pair, like `DiffPair` / `diff_pair_layout` in
   `matching/real.py`. Put relational constraints in it, and call `cell.solve()`.
3. **Add a `REAL["<id>"]` entry:**
   - `title`;
   - `about`, with a source citation;
   - `build(lib, pdk) -> (cell, reference, pins)`;
   - `show`;
   - `expect` (`CLEAN` for positives);
   - `predicates(cell) -> [check(...), ...]`, measured on what was drawn.
4. **Reuse the helpers:**
   - `real_common.py`:
     - placing and strapping: `unit_array`, `strap_mos`, `strap`, `route_plates`, `tap_ring`;
     - wires: `wire`, `cuts`, `stack`;
     - reference netlists: `reference`, `pair_reference`, `pins_only`, `resistor`, `diode`;
     - checks: `count_check`, `moments_check`, `ring_checks`, `mirror_check`, `joined_check`;
     - running the tools: `ask`, `magic`, `parasitics`, `antenna`, `density`.
   - `matched.py` (Hastings §13.3 practice): `pair_l`, `even_straps`, `finish`, `practice_checks`.

   If a device or option is missing, write it; it's a short function over `rla` primitives.
5. **Verify and refresh the catalogue:**

   ```sh
   PDK_ROOT=~/.ciel nix develop .#check -c sh -c 'PYTHONPATH=python python3 scripts/render_real.py <id>'
   PDK_ROOT=~/.ciel nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_real_circuits'
   python3 scripts/examples_index.py
   ```

Never loosen a check to get a pass.

## Not covered (and why)

| What | Why it's missing |
|---|---|
| Per-cut current crowding in via arrays | needs a resistive extraction of the array |
| Substrate isolation in dB | Magic extracts no substrate network |
| StrongARM tight vs spread, gradient-offset in mV, Monte Carlo | needs a schematic-vs-extracted simulation harness |
| NPN/HBT, Schottky, buried layers, diffused resistors with body bias | SKY130 has no such devices; gf180mcuD and IHP SG13G2 do (installed, not yet wired) |
| Lateral PNP, Zener, deep trench, laser trim | no open PDK provides them |

## Catalogue

<!-- catalogue:begin -->
170 examples, 170 passing. Columns: `id` (record `examples/real/<id>.json`, drawing `<id>.svg`, layout `<id>.gds`), what it shows, and what the tools must report.

### Where the tools disagree

| Tool and check | Verdicts | Other than expected | The rules it marks |
|---|---|---|---|
| magic drc | 170 | 0 |  |
| magic lvs | 169 | 0 |  |
| klayout drc | 170 | 79 | nsdm.1 (49), urpm.2 (10), psdm.1 (5), capm.2b_a (1), licon.13_a (1), licon.17 (1), met1_OFFGRID (1) |
| klayout lvs | 149 | 7 |  |
| gpurify drc | 146 | 105 | licon.15 (101), nsd.2 (48), licon.2b (3), lvs.net_seed_conflict (2), lvs.short_path (2), nsd.5b.butted (2), psd.2 (2), psd.5a.butted (2), licon.11 (1), licon.13 (1), licon.14 (1), licon.17 (1), met1.2.notch (1), npc.4 (1), npc.5 (1), nsd.5a.butted (1), poly.7 (1), psd.5b.butted (1), x.1b (1) |
| gpurify lvs | 142 | 25 |  |

### Matching (20) — `examples/matching/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `common-centroid-1d` | ABBA NMOS differential pair | DRC clean, LVS match; 1 expected-negative check |
| `common-centroid-2d` | AB/BA cross-quad NMOS differential pair | DRC clean, LVS match; 1 expected-negative check |
| `common-centroid-dispersed` | ABBA/BAAB NMOS differential pair | DRC clean, LVS match |
| `contact-over-gate` | A contact on the active gate (counterexample) | fails DRC diff/tap.2, licon.11, LVS mismatch |
| `cross-coupled-half-dummies` | Cross-coupled pair with half dummies | DRC clean, LVS match |
| `dummy-ended` | Dummy-ended NMOS differential pair, DABBAABBAD | DRC clean, LVS match |
| `dummy-perimeter` | Common-centroid NMOS pair with a dummy perimeter | DRC clean, LVS match |
| `four-device-centroid` | Four matched NMOS outputs, ABCEECBA | DRC clean, LVS match |
| `higher-moment-1d` | ABBABAAB NMOS differential pair (second order) | DRC clean, LVS match; 1 expected-negative check |
| `higher-moment-2d` | 4 × 4 second-order NMOS differential pair | DRC clean, LVS match |
| `interdigitated-1d` | ABABABAB NMOS differential pair | DRC clean, LVS match; 1 expected-negative check |
| `matching-impossible-singletons` | AB singletons: no common centroid | DRC clean, LVS match; 1 expected-negative check |
| `metal-over-gate-policy` | No metal over matched gates: straps lifted off the row | DRC clean, LVS match |
| `metal-over-gate-routed` | Metal over matched gates as routed (wrong way) | DRC clean, LVS match; 1 expected-negative check |
| `ratio-2-to-1` | 1:2 NMOS current mirror, ABA | DRC clean, LVS match |
| `ratio-3-to-1` | 1:3 NMOS current mirror, AABAABAA | DRC clean, LVS match |
| `ratio-3-to-2` | 2:3 NMOS current mirror, ABABA | DRC clean, LVS match |
| `ratio-4-to-1` | 1:4 NMOS current mirror, AABAA | DRC clean, LVS match |
| `side-by-side` | AAAABBBB NMOS differential pair (clustered) | DRC clean, LVS match; 1 expected-negative check |
| `three-device-centroid` | Three matched NMOS outputs, ABCCBA | DRC clean, LVS match |

### Transistors (23) — `examples/transistors/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `bjt-cross-quad` | Cross-coupled PNP quad, AB / BA | DRC clean, LVS match |
| `bjt-emitter-ratio` | 4:1 PNP emitter ratio, AABAA | DRC clean, LVS match |
| `butted-source-tap` | Butted source taps | DRC clean, LVS match |
| `butted-tap-on-drain` | Butted tap on a drain (wrong way) | DRC clean, LVS mismatch |
| `cc-lod-single-row` | LOD: ABBA in one diffusion (wrong way) | DRC clean, LVS match; 1 expected-negative check |
| `cc-lod-two-row` | LOD: ABBA over BAAB in two diffusions | DRC clean, LVS match |
| `common-centroid-versus-diffusion` | ABBA contiguous versus ABAB broken | DRC clean, LVS match; 2 expected-negative checks |
| `diffusion-euler-break` | Four NMOS on one source: a diffusion break | DRC clean, LVS match; 1 expected-negative check |
| `diffusion-sharing` | Two NMOS sharing a source diffusion | DRC clean, LVS match |
| `fin-quantization` | Finger quantization: W = 3 × 0.42 µm | DRC clean, LVS match |
| `lod-stress-match` | Two NMOS on equal separate diffusions | DRC clean, LVS match |
| `mirror-20-to-1-scaled` | 20:1 NMOS mirror by scaled W and L (wrong way) | DRC clean, LVS match; 1 expected-negative check |
| `mirror-20-to-1-units` | 20:1 NMOS mirror from identical units | DRC clean, LVS match |
| `mos-folded-fingers` | Four-finger NMOS, W = 4 µm | DRC clean, LVS match |
| `multirow-mos-centroid` | Two-row NMOS pair, ABBA / BAAB | DRC clean, LVS match |
| `orientation-phi-sd` | Current direction Φ: S/D-subscripted ABBA vs a shared-source pair | DRC clean, LVS match; 1 expected-negative check |
| `power-mos-bus-feed` | Power NMOS: met1 fingers, met2 buses fed from opposite ends | DRC clean, LVS match |
| `power-mos-same-end` | Power NMOS fed from one end (wrong way) | DRC clean, LVS match; 2 expected-negative checks |
| `ptat-bjt-8-to-1` | 8:1 PTAT PNP array, eight around one | DRC clean, LVS match |
| `sensefet-outermost` | SenseFET on the outermost fingers (wrong way) | DRC clean, LVS match; 2 expected-negative checks |
| `sensefet-placement` | SenseFET inside a 24-finger NMOS | DRC clean, LVS match |
| `series-stack` | Two-high NMOS stack | DRC clean, LVS match |
| `well-proximity-match` | PMOS pair mirrored in one n-well | DRC clean, LVS match |

### Capacitors (21) — `examples/capacitors/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `cap-plate-orientation` | AC-coupling MIMs with the bottom plate on the driven side | DRC clean, LVS match |
| `cap-plate-swapped` | AC-coupling MIMs with the plates swapped (expected negative) | DRC clean, LVS mismatch; 2 expected-negative checks |
| `capacitor-binary-dummy` | 4-bit MIM DAC inside a dummy ring | DRC clean, LVS match |
| `capacitor-binary-grid` | 4-bit binary MIM capacitor DAC | DRC clean, LVS match |
| `capacitor-block-chessboard` | Block checkerboard MIM pair, 4×4 | DRC clean, LVS match |
| `capacitor-chessboard` | Checkerboard MIM pair, 4×4 | DRC clean, LVS match |
| `capacitor-clustered` | Clustered MIM pair, 4×4 (expected negative) | DRC clean, LVS match; 1 expected-negative check |
| `capacitor-common-top-plate` | Common top plate over separate bottom plates, ABBA | DRC clean, LVS match |
| `capacitor-concentric` | Concentric MIM pair, 4×4 | DRC clean, LVS match; 1 expected-negative check |
| `capacitor-noninteger-ratio` | Non-integer MIM ratio 1.3 with equal area/periphery | DRC clean, LVS match |
| `capacitor-noninteger-scaled` | Non-integer MIM ratio 1.3 from a scaled square (expected negative) | DRC clean, LVS match; 1 expected-negative check |
| `capacitor-plate-overlap` | 4-bit MIM DAC with top-plate straps over the bottom-plate lanes (expected negative) | DRC clean, LVS match; 2 expected-negative checks |
| `capacitor-segmented-dac` | Segmented MIM DAC: binary 0, 1 beside thermometer ABCE | DRC clean, LVS match |
| `capacitor-spiral-pairing` | Spiral-paired MIM groups, 4×4 | DRC clean, LVS match |
| `capacitor-split-dac` | Split MIM DAC with a bridge capacitor | DRC clean, LVS match |
| `capacitor-termination-split` | LSB and termination split in two, ABBA | DRC clean, LVS match |
| `capacitor-thermometer` | Thermometer MIM groups ABCE / ECBA | DRC clean, LVS match |
| `mim-capacitor` | One MIM capacitor, 5 µm × 4 µm | DRC clean, LVS match |
| `mom-capacitor` | MOM capacitor: the PDK's cap_vpp cell | DRC clean, LVS match |
| `mos-varactor` | Four-gate MOS varactor array | fails DRC licon.16, LVS match |
| `shielded-capacitor` | MIM capacitor over a met1 VSS shield | DRC clean, LVS match |

### Resistors (13) — `examples/resistors/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `kelvin-sense` | Four-terminal Kelvin resistor | fails DRC rpm.1, LVS match |
| `r2r-ladder` | R-2R ladder from nine identical units, end dummies | DRC clean, LVS match |
| `resistor-bent-serpentine` | Bent serpentine xhigh_po | fails DRC rpm.1, LVS match |
| `resistor-common-centroid` | ABBA divide-by-two from xhigh_po units, end dummies | DRC clean, LVS match |
| `resistor-faraday-shield` | Faraday shield between a resistor array and a crossing lead | DRC clean, LVS match |
| `resistor-no-end-dummies` | ABBA divider without end dummies (expected negative) | DRC clean, LVS match; 1 expected-negative check |
| `resistor-noninteger-ratio` | Non-integer ratio 200 k : 146 k from per-resistor segment lengths | fails DRC rpm.1, LVS match |
| `resistor-series-ratio` | 2:1 from three identical units, ABA, end dummies | DRC clean, LVS match |
| `resistor-serpentine` | Four-unit serpentine resistor | DRC clean, LVS match |
| `resistor-straight` | One xhigh_po resistor | fails DRC rpm.1, LVS match |
| `resistor-string` | Four-unit resistor string with taps, end dummies | DRC clean, LVS match |
| `resistor-thermoelectric-additive` | Series units wired so thermoelectric EMFs add (expected negative) | DRC clean, LVS match; 1 expected-negative check |
| `resistor-unshielded-crossing` | A lead across a resistor array without a shield (expected negative) | DRC clean, LVS match; 1 expected-negative check |

### Isolation and substrate (12) — `examples/isolation/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `contour-ring-l-shape` | p-tap ring following an L-shaped device group | DRC clean, LVS match |
| `deep-nwell-isolation` | NMOS in an isolated p-well (deep n-well) | DRC clean, LVS match |
| `double-guard-ring` | NMOS pair in a p-tap ring inside an n-tap ring | DRC clean, LVS match |
| `guard-ring` | NMOS pair in a p-tap guard ring | DRC clean, LVS match |
| `hole-collecting-ring` | Hole-collecting guard ring round a pad PMOS | DRC clean, LVS match; 1 expected-negative check |
| `injector-ring-separate-returns` | Ring the injector; each ground on its own return | DRC clean, LVS match |
| `injector-ring-shared-return` | Counterexample: the ring shares the quiet return | DRC clean, LVS mismatch; 1 expected-negative check |
| `pad-ring` | met5 pads placed from the die boundary | DRC clean, LVS match |
| `seal-ring` | PDK seal ring around a chip area | fails DRC LU.3, diff/tap.8, x.2, LVS match |
| `substrate-tap-coverage` | NMOS row with p-taps for latch-up reach | DRC clean, LVS match |
| `thermal-isolation` | Matched pair kept away from a hot output device | fails DRC LU.2, LVS match |
| `thermal-matching-proxy` | Matched pair symmetric about a hot output device | fails DRC LU.2, LVS match |

### ESD protection (5) — `examples/esd/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `antiparallel-diodes` | Antiparallel diodes between grounds | DRC clean, LVS match |
| `dual-diode-narrow-leads` | Dual diodes on signal-width leads (wrong way) | DRC clean, LVS match; 2 expected-negative checks |
| `dual-diode-pad` | Dual-diode pad protection | DRC clean, LVS match |
| `ggnmos-drain-ballast` | GGNMOS clamp with drain ballast and a wide electron ring | DRC clean, LVS match |
| `rc-rail-clamp` | RC-triggered supply clamp | fails DRC capm.11, rpm.1, LVS match; 1 expected-negative check |

### Reliability (EM) (2) — `examples/reliability/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `em-lead-end-via-array` | EM: via array across the current, widths from the PDK | DRC clean, LVS match |
| `em-via-array-along-current` | Counterexample: via array strung along the current | DRC clean, LVS match; 1 expected-negative check |

### Routing (23) — `examples/routing/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `balanced-h-tree` | Clock to four inverters through an H-tree | DRC clean, LVS match |
| `crossing-shield-plate` | Clock crossing a high-Z lead over a grounded plate | DRC clean, LVS match |
| `crossover` | met1 under met2: two bits that swap | DRC clean, LVS match |
| `current-weighted-width` | Trunk and branch widths from currents | DRC clean, LVS match |
| `daisy-chain` | Four NMOS gates chained | DRC clean, LVS match |
| `daisy-return-counterexample` | Mirror sources on a shared ground rail (wrong way) | fails DRC LU.2, LVS match; 2 expected-negative checks |
| `differential-parallel` | Differential outputs as a parallel met2 pair | fails DRC LU.2, LU.3, LVS match |
| `fishbone-routing` | VSS fishbone to a row of NMOS sources | DRC clean, LVS match |
| `kelvin-junction-counterexample` | Sense lead tapped on the force lead (wrong way) | fails DRC LU.2, LVS match; 2 expected-negative checks |
| `kelvin-sense-junction` | Sense lead joined at the device (Kelvin connection) | fails DRC LU.2, LVS match |
| `manhattan-route` | Inverter output to a load gate, one L route | DRC clean, LVS match |
| `obstacle-detour` | A net over an obstacle block | DRC clean, LVS match |
| `parallel-bus` | 4-bit bus between two NMOS rows | DRC clean, LVS match |
| `power-mesh` | VDD ring and mesh over an inverter pair | DRC clean, LVS match |
| `power-ring` | VDD and VSS rings around an inverter pair | DRC clean, LVS match; 1 expected-negative check |
| `redundant-parallel-wires` | Inverter output to a load gate over two wires | DRC clean, LVS match; 1 expected-negative check |
| `route-length-tuning` | Two outputs equalised by a meander | fails DRC LU.2, LU.3, LVS match |
| `route-topology-matching` | Both outputs drawn from one leg list | fails DRC LU.2, LU.3, LVS match |
| `shielded-differential` | Differential outputs between VSS shields | fails DRC LU.2, LU.3, LVS match |
| `star-routing` | Bias node to four gates as a star | DRC clean, LVS match |
| `star-vs-daisy-return` | Mirror sources returned to ground at a star | DRC clean, LVS match |
| `symmetric-routing` | Differential pair drains to a PMOS load, mirrored routes | fails DRC LU.2, LU.3, LVS match |
| `unshielded-crossing-counterexample` | Clock crossing a high-Z lead with no plate (wrong way) | DRC clean, LVS match; 1 expected-negative check |

### Vias and contacts (4) — `examples/vias/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `guard-ring-contacts` | Guard ring with licon and mcon rows | DRC clean, LVS match |
| `via-fence` | Signal between via-fenced VSS rails | DRC clean, LVS match |
| `via-max-fit` | Drain to gate through max-fit via1 arrays | DRC clean, LVS match |
| `via-stack` | li1 to met3 ViaStacks between two devices | DRC clean, LVS match |

### Placement (18) — `examples/placement/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `boundary-aspect-ratio` | Cross-quad of NMOS inside an envelope | DRC clean, LVS match |
| `boundary-port-location` | Inverter output pinned to the envelope's top centre | DRC clean, LVS match |
| `center-corner-alignment` | NMOS on centre and corner anchors | DRC clean, LVS match |
| `compact-versus-channel` | Reserved routing channel between two NMOS | DRC clean, LVS match |
| `edge-anchor-alignment` | NMOS placed from a neighbour's edges | DRC clean, LVS match |
| `grid-legalization` | NMOS offset on the track pitches | DRC clean, LVS match |
| `hierarchical-group` | Two NMOS sub-blocks mirrored about a tail | DRC clean, LVS match |
| `keepout-region` | Keep-out between a sensitive pair and an aggressor | DRC clean, LVS match |
| `nonoverlap-disjunction` | Non-overlap as a disjunction of four orders | DRC clean, LVS match |
| `ordered-aligned-row` | NMOS row with one shared gap | DRC clean, LVS match |
| `orientation-matching` | Two NMOS from one template, one orientation | DRC clean, LVS match |
| `pad-edge-counterexample` | Matched pair across a bond pad's edge (wrong way) | DRC clean, LVS match; 2 expected-negative checks |
| `pad-keepout` | Matched pair kept clear of a bond pad | DRC clean, LVS match |
| `proximity-and-separation` | Matched NMOS pair kept away from a noisy NMOS | DRC clean, LVS match |
| `split-axis-counterexample` | 5T OTA with the load pair on its own axis (wrong way) | fails DRC LU.3, LVS match; 1 expected-negative check |
| `symmetry-horizontal` | NMOS mirrored about a p-tap strip | DRC clean, LVS match |
| `symmetry-island-5t` | 5T OTA devices as one symmetry island on one axis | fails DRC LU.3, LVS match |
| `symmetry-vertical` | NMOS pairs mirrored about a symmetric tail | DRC clean, LVS match |

### Integrated blocks (2) — `examples/integration/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `current-mirror-block` | 1:4 NMOS current mirror with dummies and guard ring | DRC clean, LVS match |
| `differential-pair-block` | ABBA NMOS pair with tail and guard ring | DRC clean, LVS match |

### RF structures (7) — `examples/rf/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `coplanar-waveguide` | Coplanar line on met3 | DRC clean, LVS match |
| `differential-inductor` | Symmetric two-turn differential winding | DRC clean, LVS match |
| `inductor-octagonal` | Octagonal spiral winding with 45° corners | DRC clean, LVS match |
| `inductor-square-spiral` | Square spiral winding on met5 | DRC clean, LVS match |
| `patterned-ground-shield` | Spiral over a slotted met1 ground shield | DRC clean, LVS match |
| `transformer-interleaved` | Interleaved transformer on met5 | DRC clean, LVS match |
| `transformer-stacked` | Stacked transformer: met4 over met3 | DRC clean, LVS match |

### Geometry (1) — `examples/geometry/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `arbitrary-polygon` | Beveled met1 octagon with 45° edges | DRC clean, LVS match |

### Manufacturing rules (12) — `examples/manufacturing/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `antenna-diode` | Antenna: diode on the gate net | DRC clean, LVS match |
| `antenna-layer-jump` | Antenna: met2 jump next to the gate | DRC clean, LVS match |
| `density-fill` | met1 fill in a 70 µm density tile | DRC clean, LVS match |
| `density-union-overlap` | Density counts overlapping met1 once | DRC clean, LVS match |
| `end-of-line-spacing` | Line end: not in the SKY130 deck | DRC clean, LVS match |
| `esd-keepout` | Pad, ringed GGNMOS clamp and core keep-out | fails DRC LU.2, LVS match |
| `metal-slotting` | Slotted met3 power plate | DRC clean, LVS match |
| `minimum-width-area` | met1 at minimum width and area | DRC clean, LVS match |
| `multipatterning-coloring` | Colouring: not applicable to SKY130 | DRC clean, LVS match |
| `notch-spacing` | met1 notch at and under met1.2 | fails DRC met1.2, LVS match |
| `pin-access` | Output pin on a met2 track | DRC clean, LVS match |
| `voltage-domain-spacing` | 1.8 V and 5 V n-wells at nwell.8 | DRC clean, LVS match |

### Counterexamples (6) — `examples/counterexamples/real.py`

| id | Shows | Expected outcome |
|---|---|---|
| `diffusion-short-counterexample` | Abutted NMOS on different nets | DRC clean, LVS mismatch |
| `equal-length-unequal-r` | Equal length, unequal resistance | fails DRC rpm.1, LVS mismatch; 1 expected-negative check |
| `grid-off-phase` | met1 3 nm off the 5 nm grid | DRC clean, LVS match |
| `minimum-area-counterexample` | met1 wide enough, too small | fails DRC met1.6, LVS match; 1 expected-negative check |
| `same-area-different-perimeter` | MIM caps: same area, other perimeter | DRC clean, LVS mismatch; 1 expected-negative check |
| `symmetry-conflicts-orientation` | Mirrored pair, opposite current | DRC clean, LVS match; 1 expected-negative check |

### Upstream examples (1) — `examples/inverter/sky130.py`

| id | Shows | Expected outcome |
|---|---|---|
| `inverter` | CMOS inverter (upstream Substrate 2 example) | DRC clean, LVS match |

<!-- catalogue:end -->
