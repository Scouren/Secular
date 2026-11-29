# Layout examples from the reference shelf, mapped to real SKY130 circuits

What each book and paper in `Philis2_0/docs/ref/` teaches by layout example, tagged against the 121 atlas cases (`relative-layout-atlas/index.json`), with the smallest real SKY130 circuit for each missing one. Inputs: the Philis notes (`ref/textbooks/*.md`, `ref/research/{hastings-*,matching,noise-em,surveys}.md`, `ref/Notes/*.html`, `RECIPES.md`) and the PDFs (checked: Hastings ch. 8, 10, 13, 14, 15; Lampaert results pages; Balasa-Graeb captions). Everything is paraphrased. Page numbers are **PDF pages** (Hastings printed page = PDF − 1).

**Sources:** **H** Hastings, *The Art of Analog Layout* 3e (2023) · **LGS** Lampaert/Gielen/Sansen, *Analog Layout Generation for Performance and Manufacturability* (1999) · **BG** Balasa & Graeb (eds.), *Analog Layout Synthesis* (2011) · **GR** Graeb, *Analog Design Centering and Sizing* (2007) · **CH** Charbon et al., *Substrate Noise* (2001) · **LT** Lienig & Thiele, *Fundamentals of Electromigration-Aware IC Design* (2018) · **PEL** Pelgrom, "Matching properties of MOS transistors" · **DRN** "Understanding MOSFET mismatch for analog design" · **LDM** "Precise characterization of long-distance mismatch" · **DPM** "Comparison of distance mismatch and pair matching" · **NTH** "Nth-order central symmetrical layout pattern" · **CCR** "Common-Centroid Layout … A Review and the Road Ahead" · **DAC** "Constructive Placement and Routing for CC Capacitor Arrays in Binary-Weighted and Split DACs" · **SRV** "Performance-Driven Analog Layout Automation" (survey) · **TOD** `todaes22yl.pdf` (performance-driven wire sizing).

**Status:** **C** covered by the atlas id(s) given · **P** partly covered (the cell says what is missing) · **M** missing · **NA** SKY130 cannot do it (reason given).
**Devices:** `N`/`P` MOS tiles, `R` xhigh_po, `MIM`, `MOM`, `PNP` (pnp_05v5 fixed cells), `D` (diode_pw2nd), `VAR`, `ISO` (deep-nwell NMOS), `tap`/`ring`. A device is available unless the row says "lack:".
**Checks:** `DRC`, `LVS`, `ant`, `dens`; `pred` = geometric predicate on the drawn shapes; `ext` = Magic extraction (C, or R via extresist); `sim` = ngspice on the extracted netlist; `MC` = ngspice Monte Carlo with the PDK mismatch models.

## 0. Gaps that block many rows (read first)

1. **The MOS generator has L = 150 nm only.**
   - H Table 13.5 (rule 3, p.712) asks for L ≥ 8.1 µm for minimal-class current matching of a 1.8 V NMOS mirror.
   - H Table 13.4 (rule 2) asks for ≥ 5.8 µm² of gate area at minimal class and ≥ 64 µm² at moderate class for voltage matching.
   - So every existing mirror and pair case is geometrically right but far below Hastings' sizing.
   - A variable-L tile also unblocks the Pelgrom/Drennan L sweeps.
2. **Missing generators:**
   - `diode_pd2nw` (p+/n-well diode), needed for dual-diode ESD, antiparallel diodes, the PSD antenna diode and diode arrays;
   - a p+-in-n-well ring (the CMOS hole-collecting guard ring);
   - a butted source-tap option;
   - half dummies;
   - an uncontacted cascode mid-node;
   - a per-device private n-well;
   - a bent (serpentine) xhigh_po;
   - a fill-block layer;
   - LVT and 5 V (or drain-extended) tiles.
3. **No substrate network in Magic extraction**, so isolation can be checked only by geometry and connectivity, not in dB.
   - The notes suggest that bare p-substrate taps all merge into one LVS node. Confirm this with a two-tap LVS run before using "separately grounded rings" as an LVS negative.
   - Inside an `ISO` p-well the nets stay separate.
4. **No thermal solver, no ESD snapback models, no inductor or fuse models.**
   - Thermal: use a per-device `temp` offset in ngspice from a 1/r estimate. That is a proxy, not a claim.
   - ESD clamps: DRC, LVS and topology only.
5. **A performance harness is the enabler for about a third of the rows below.**
   - Schematic-versus-extracted ngspice runs: GBW, PM, offset, delay.
   - Gradient injection: a per-device `delvto` computed from the measured unit centroid times an assumed gradient (GR §3.9, §4.1.2).
   - It turns the 16 existing matching patterns into offset numbers.
6. **Corrections to the brief and the notes:**
   - Fig 8.25 shows wafer orientation, not a serpentine with dummy ends. The resistor dummy figures are 8.3–8.6 and 8.18.
   - Fig 10.24A is a 2:1:2 arrangement, not a 3×3 grid; Fig 10.24B is the 3×3 eight-around-one.
   - The figure-description audit says the printed N in the Fig 8.20 partial-segment example should be 14, not 19.
   - The Appendix E crosscheck flags misprints in printed eqs E.6, E.8 and E.14.

## 1–2. Inventory with SKY130 mapping

The last column is the book's wrong way (or a natural one), plus the check that must fail.

### Hastings ch. 3–5: rules, process, failure mechanisms

| Technique | Source | St | SKY130 circuit · devices | Checks | Wrong way → fails |
|---|---|---|---|---|---|
| On-grid geometry, 8 orthogonal transforms only | H §3.1.2–3.1.4 | C grid-legalization, grid-off-phase, orientation-matching | - | - | - |
| Width-rounding of 45° paths; no acute polygons | H §3.1.3 p.124–125 | P arbitrary-polygon | 45° met1 path at even vs odd multiples of the grid | DRC, vertex-on-grid pred | odd width → off-grid vertex, DRC |
| Sizing operations are not invertible (notch fill, arm loss) | H §3.2.1 Fig 3.14 | P notch-spacing | met1 U-notch + narrow arm sized ±s | XOR pred | - (demo) |
| Width/space/enclosure semantics, merge before check | H §3.2.2 | C minimum-width-area, minimum-area-counterexample, end-of-line-spacing | - | - | - |
| Spacing from depletion width + 50 % | H §3.2.3 Tab 3.1 p.140 | P voltage-domain-spacing | 1.8 V vs 5 V n-wells · lack: 5 V tile | DRC hv | under-spaced → DRC |
| PMOS sharing a backgate share one well; different bulk gets a private well | H §4.2.2–4.2.3; §13.2.3 p.700 | M | 2 PMOS on VDD in one well + a source-tied PMOS in its own well · lack: per-device well | DRC, LVS bulk | merged well → LVS bulk short |
| EM width W = I/(J·t), temperature derating, Blech exemption | H §5.1.3 eq 5.11–5.12 p.218 | P current-weighted-width (no derating) | mirror output strap sized at 125 °C | width pred | undersized → pred |
| Only the via faces toward the current conduct (lead-end arrays) | H §5.1.3 Fig 5.3 p.219 | M | 1 mA met1→met2 lead-end via array | pred: leading cuts × I_cut ≥ I | array elongated along the current → pred |
| Deposited-resistor minimum width from self-heating | H §5.1.1 eq 5.8 p.214; R22 | M | xhigh_po load at 0.1–1 mA | sim I, width pred | 0.35 µm at 1 mA → pred |
| Antenna jumper near the gate | H §5.1.6 Fig 5.8 | C antenna-layer-jump | - | - | - |
| Antenna diode types; no metal over the diode | H Fig 5.9 p.230 | P antenna-diode (N+ only) | same gate + P+/n-well diode · lack: pd2nw | ant, pred | metal over the diode → pred |
| Overcoat opening enclosed by pad metal | H §5.2.1 p.232 | P pad-ring | met5 pad + pad-opening layer | DRC pad.* | opening not enclosed → DRC |
| Scribe seal | H Fig 5.11 | C seal-ring | - | - | - |
| Gate poly lead stays inside the n-well | H §5.3.5 Fig 5.25 p.253 | M | PMOS, gate poly confined, met1 out | margin pred | crossing the well edge → pred only (field V_T ≫ 1.8 V) |
| Pin diffusion through < 10 kΩ can trigger latch-up; add series R | H §5.4.1 p.256 | M | pad → 10 kΩ R → N+ drain | LVS + graph pred | wired straight, no ring → pred |
| Latch-up: taps close in, separate well/substrate taps | H §5.4.2 Fig 5.29 | C substrate-tap-coverage, double-guard-ring | - | - | - |
| Minority ring strapped along its whole length, L/U ring open toward the die edge | H §5.4.4 Figs 5.33–5.37 | P double-guard-ring, contour-ring-l-shape | output NMOS: p-tap ring inside an n-well ring | ring_checks + strap continuity | gap in the strap → pred |
| DEMOS/LDMOS, DTI, NBL shadow, field plates, channel stops, hole-blocking rings | H §4.1–4.3, §5.3.5, §8.2.5 | NA | - | - | no NBL, DTI or HV generator in SKY130 |

### Hastings ch. 6–8: resistors, capacitors, inductors, R/C matching

| Technique | Source | St | SKY130 circuit · devices | Checks | Wrong way → fails |
|---|---|---|---|---|---|
| Strip resistor, contact-to-contact L, width bias | H §6.2 Fig 6.2 | C resistor-straight | - | - | - |
| Bent serpentine (corner ≈ 0.56 □), equal turn spacing; MIN class only | H Fig 6.3 eq 6.9 p.280; Fig 8.7 | P resistor-serpentine (series units only) | R meander with 2 bends · lack: bent xhigh_po | ext R vs formula | - |
| Dogbone heads; parallel segments beat dogbones | H Figs 6.5–6.6 | NA | - | - | xhigh_po heads are fixed by the PDK |
| Distributed RC of a poly resistor | H Fig 6.10 p.292 | M | 100 kΩ R | ext C, sim step | - |
| Body bias of diffused resistors, tank grouping | H Figs 6.13, 8.28 | NA | - | - | no diffused or well resistor generator; xhigh_po has no tank |
| Kelvin metal shunt: sense taps at the inner edges, force leads ≥ 2W straight | H §6.5.6 Fig 6.18 p.301; Fig 15.27B | P kelvin-sense (R only) | met1 shunt in a 10 mA path, met2 sense taps | LVS 4 nets, ext sense R | sense taken on the force lead → ext error |
| Metal-option trim (spare segments selected by one mask) | H §6.6.1 Figs 6.23–6.25 | M | 4 R units, met1 links select 3 or 4 | DRC+LVS both; pred: XOR of the variants = met1 only | difference on another layer → pred |
| Remote binary trim, switches sized inversely to segment R | H Fig 6.29 eq 6.25 p.315 | M | 3-bit R/2R/4R + N switches 4W/2W/W | sim code sweep | equal-W switches → non-uniform steps |
| Fuses, Zener zap, laser trim | H Figs 6.26–6.33 | NA | - | - | no fuse, zap or laser layers |
| Fringe C; equal area/perimeter | H §7.1 eq 7.6 | C same-area-different-perimeter, mim-capacitor | - | - | - |
| Junction cap: plate vs comb | H Fig 7.6 eq 7.18 p.334 | M | D plate vs a 4-finger comb of equal C | LVS area/perimeter, sim C at −1 V | - |
| MOS cap: S/D on all sides, gate contacted at both ends | H §7.1.3 Fig 7.12 Tab 7.2 | P mos-varactor | NMOS decap S=D=B=VSS, gate strapped at 1 vs 2 ends | ext gate R, sim C-V | one end → higher ESR |
| Plate orientation: bottom plate to the low-Z node; sandwich with a shielded middle plate | H §7.1.3 p.346, Fig 7.17; CH ch7 §4.1 | P capacitor-common-top-plate | 2 AC-coupling MIMs, bottom plate on the driven side | LVS terminal order, ext C to substrate per net | swapped plates → big parasitic on the high-Z node |
| Antiparallel split of asymmetric caps | H §7.1.3 p.343, 348 | M | 2 VAR antiparallel, common centroid | sim C(V) symmetry | single varactor → asymmetric C(V) |
| Lateral-flux caps: bars vs via pillars vs woven | H Figs 7.18–7.19 | P mom-capacitor | 3 met1–met3 variants on the same footprint | ext C/area, series R | - |
| Spirals, symmetric spiral, slotted shield | H Figs 7.22–7.25 | C inductor-*, patterned-ground-shield | - | - | no L/Q model |
| Inductor rules: strapped windings, keep-out ≥ ½W, ID ≥ 5W, nothing beneath | H §7.2.2 p.363 | P inductor-* | strapped met4/met5 spiral + fill-block halo | dens, keep-out pred | metal within ½W → pred |
| Ratios from identical units, never scaled W or L | H §8.1–8.2.2 p.369–375; R1, R2, R5 | P resistor-series-ratio, equal-length-unequal-r | 1:2 divider: 2 parallel units vs one 2W strip | LVS, sim ratio | 2W strip → ratio error |
| Random mismatch ∝ 1/(W√R); small R from parallel units; width/length floors per class | H eq 8.14–8.16 p.373; R3, R4, R10 | M | 100 k:10 k divider, 10 k = 2×20 k | MC, floor pred | a single min-width 10 k → larger σ |
| 1-D and 2-D CC, cross-coupled caps | H Figs 8.15–8.16, Tabs 8.2–8.3 | C common-centroid-*, capacitor-* | - | - | - |
| Ratio pattern library; 9:1 by a 2×2 series-parallel unit | H Tab 8.5 p.395; Ex 8.9 | P resistor-common-centroid, ratio-* (MOS only) | 9:1 R divider, B = a 2×2 unit | moments, LVS | - |
| One orientation for matched resistors | H R6 p.420 | P orientation-matching (MOS only) | ABBA R, one unit rotated | pred | rotated → pred |
| Resistor end dummies at the same pitch, tied quiet, ≥ 10 µm span | H Figs 8.3–8.4 p.376; R9 | P dummy-ended (MOS only) | ABBA R + 1 dummy per end to VSS | LVS (dummies in the reference), pitch and span pred | no dummies → pred |
| Ratiometric jumpers: vias in every jumper, same layer | H Fig 8.8 p.380; R23 | M | ABAABA R + 2 dummies, met1 jumpers | ext jumper R, via-count pred | one li1 jumper without a via → ext mismatch |
| Equalize lead C with jogs or stubs | H Fig 8.9 p.381; C10 | M | 1:2 MIM pair with a stub | ext lead C ∝ unit count | unequal leads → ext ratio error |
| Hydrogen: jumpers folded out (or a plate), fill block on every metal | H Fig 8.12 p.385; Fig 8.29 | M | ABBA R + dummies, folded-out met1 jumpers | dens; pred: equal metal-over-body per segment | folded in → pred |
| Faraday shield over a poly array; leads cross only at heads | H Fig 8.30 p.414; §6.4; R20–R21 | M | ABBA R, met1 shield, met2 aggressor | LVS shield net, overhang pred, ext coupling | unshielded crossing of one body → asymmetric ext C |
| Thermoelectric cancellation (alternating segment direction, even count) | H Fig 8.22 p.401; Fig 8.23C; R11 | M | 4-segment R wired as in 8.22B | pred: Σ signed current direction = 0 | 8.22A wiring → pred |
| The four CC rules incl. compactness; priority subgroups | H Tab 8.4 p.391–394 | P higher-moment-1d, common-centroid-dispersed | series-parallel R pair | moments, residue ∝ span² | non-compact array → higher residue |
| Pinwheel H+V array (quadratic term, piezo) | H Fig 8.17A p.394; eq 8.39 | M | 4 horizontal + 4 vertical R units | 2nd-order moments | all-horizontal ABBA → differs; 8.17B octagonal NA (no 45° poly) |
| Non-integer ratios: per-resistor length, partial segment, embedded dummies | H Figs 8.18–8.20 p.395–398; Fig 14.16; App D | M | 200 k:146 k R, interdigitated | sim ratio, sensitivity-S pred | equal segments + one short → S pred |
| Thermal: heater on a die axis, array on the same axis | H Figs 8.13, 8.21; R13–R14; Figs 10.28–10.29; LGS §4.12.4 | P thermal-matching-proxy, thermal-isolation | heater NMOS + ABBA R or N pair on its axis | axis pred, sim with per-device temp | off-axis → ΔR / offset |
| Stress: centre or axes, never corners, ≥ die thickness from edges | H Fig 8.27 Tab 8.8; R12, C12; Fig 15.10 | P keepout-region, seal-ring | array inside a seal-ring die frame | corner/edge pred | in a corner → pred |
| Same underlayer: nothing under caps or bodies, moat setback | H R17, R25, C5 | P shielded-capacitor | 2×2 MIM with cleared or solid underlayer | pred: nothing foreign under capm | met2 under one unit → pred |
| Cap dummy ring tied to the shields; top and bottom shields | H Fig 8.5 p.377; C7–C8; Ex 8.16 | P capacitor-binary-dummy, shielded-capacitor | binary MIM array, met5 top + met1 bottom shield | shield-net pred | floating dummies → pred |
| Non-integer cap by an equal-A/P rectangle | H Fig 8.2 eq 8.19–8.20; DAC §III-D | P same-area-different-perimeter | unit MIM + 1.3× MIM with matched A/P | ext A/P pred | scaled square → A/P mismatch |

### Hastings ch. 9–11: bipolar and diodes

| Technique | Source | St | SKY130 circuit · devices | Checks | Wrong way → fails |
|---|---|---|---|---|---|
| 8:1 PTAT, eight-around-one 3×3 | H §10.2.3 Fig 10.24B p.514 | P bjt-emitter-ratio (1-D 4:1 only) | 9 diode-connected PNP | LVS m=1 vs m=8, centroid, sim ΔV_BE ≈ 54 mV | 8X clustered → centroid pred |
| 4:1 as 2:1:2 with mirrored units | H Fig 10.24A p.514 | P bjt-emitter-ratio | 5 PNP in 2-D | centroids on both axes | 1-D → larger 2nd moment |
| Cross-coupled quad, base contacts common-centroid too | H Fig 10.23 p.513 | P common-centroid-2d (MOS) | 4 PNP AB/BA as a diode pair | emitter and base centroids | asymmetric base contacts → pred; a true diff-pair quad is NA (collector = substrate) |
| Unit-emitter ratios only | H §10.2 p.506 | C bjt-emitter-ratio | - | - | mixed W0p68/W3p40 → identical-unit pred |
| Emitter degeneration sized for equal drop | H §10.2.2 eq 10.10 p.508 | M | 1X/3X PNP + R | sim ratio, MC | equal R → sim ratio off |
| Low-Z drain next to a vertical PNP | CH ch2 §2 p.38 | P bjt-emitter-ratio | PNP + adjacent p-tap on its own ground | distance and net pred | - |
| Diode-connected PNP as the precision diode; PSD strips in n-well | H §11.3.1 Fig 11.23 p.565 | M | pd2nw strips vs a PNP pair · lack: pd2nw | LVS, sim | - |
| Six diode-connected MOS forms | H Fig 11.14 p.553 | P ratio-* | N and P diode-connected, bulk variants | LVS terminal graph | - |
| Brokaw/ratioed quad, merged-base NPN, power NPN, lateral PNP, Zener, Schottky, deep-N+ rings | H §9.2.3, §10.1, Figs 10.22B, 10.25, §11.1 | NA | - | - | no NPN, lateral PNP, Zener or Schottky; an n-tap ring substitutes for deep-N+ |

### Hastings ch. 12–13: MOS layout, power MOS, MOS matching rules (Table 13.3 and rules 1–24, p.712–717)

| Technique | Source | St | SKY130 circuit · devices | Checks | Wrong way → fails |
|---|---|---|---|---|---|
| Folded fingers, equal section width | H §12.2.8 p.612 | C mos-folded-fingers, ratio-* | - | - | - |
| Odd/even fingers, drain inside (less junction C on the high-Z node) | H §12.2.8 p.612; LGS §2.6 eq 2.34, §3.3.4 | P mos-folded-fingers | 5T OTA output device nf=2, drain inside vs outside | ext AD/PD, sim GBW/PM | drain outside → more C, lower PM |
| Butted backgate tap at source ends; distributed plugs; max tap distance | H Figs 12.25, 12.34, 12.35 p.613–622; §4.2.3 | P substrate-tap-coverage | NMOS S-D-S with butted p-taps; wide PMOS with plugs · lack: butt option | DRC, LVS, distance pred | butt on a drain → LVS D–B short |
| Merged devices of unequal W (notched moat) | H Fig 12.26 | P diffusion-sharing | W = 2 µm and 1 µm sharing a source · lack: notch | DRC, LVS | - |
| Serpentine long-L, annular, waffle MOS | H Figs 12.29–12.32; §13.1.4; App D | M | lack: bent/annular gate generator; Magic W extraction unverified | - | - |
| Backgate pinning: taps between injector and victim | H Fig 12.33 p.620 | P guard-ring | switching NMOS + pair + p-tap row between them | pred: every straight path crosses a tap | tap on the far side → pred |
| Isolated tanks grouped noisy vs sensitive | H §12.2.2 p.599 | P deep-nwell-isolation | two ISO tanks: switch vs mirror | partition pred | both in one tank → pred |
| Directional halo: no 90° rotation | H §12.2.7 p.611; rule 24 | P orientation-matching | pair with one instance rotated in the hierarchy | Φ pred after flattening | rotated → pred (LVS passes) |
| V_T-flavour marker around every gate incl. dummies | H Figs 12.17, 12.20 | M | lack: LVT tile | LVS model | marker missing on a dummy → LVS |
| Power MOS: met1 per finger, perpendicular met2 buses; same-end vs opposite-end feed; rule of one-third | H Fig 13.2 p.647, Fig 13.6B p.652; App E p.870–876 | M | NMOS nf=20, W = 5 µm/finger | ext R (extresist) vs R_S·W/(3W_M), sim R_on | same-end feed on a long bus → higher R |
| Trapezoidal 45° buses | H Figs 13.16–13.17 | M | the same FET with met2 trapezoids | DRC, ext R | - |
| Gate RC: poly contacted at both ends | H §13.1.2 eq 13.23 p.654 | M | wide-finger switch, one vs both ends | sim turn-on delay | one end → delay over budget |
| SenseFET: a full inner finger (two halves at about mid-radius), Kelvin source, never outermost | H Figs 13.20–13.21 p.666; §14.1.3 p.732; §13.1.1 eq 13.6 | M | NMOS nf=24, sense fingers at ±¼ span, own drain, Kelvin source tap | LVS m ratio, position pred, sim ratio | outermost or single-centre sense → pred |
| Drain-extended MOS | H §13.1.5 | NA | - | - | in the PDK, but no Secular generator |
| 20:1 from identical units: 4 series vs 5 parallel | H §13.2.1 Fig 13.41 p.688 | M | NMOS mirror | LVS series + m, sim ratio ≈ 20 | a W/L-scaled device → identical-unit pred |
| Class sizing: L for current matching, area for voltage matching | H Tabs 13.4–13.5 p.711–712 | M | lack: variable-L tile (gap 1) | area/L class pred | L = 0.15 µm → pred |
| Full dummies, equal pitch, gates to backgate | H §13.2.2 p.692; rule 12 | C dummy-ended, dummy-perimeter | - | - | - |
| Half dummies; cross-coupled pair with half dummies | H Figs 13.51, 13.59 p.693–711 | M | lack: half-dummy option | DRC, LVS, moments + Φ_H/Φ_V | - |
| Moat ≥ 5/10 µm past the last gate (LOD) | H §13.2.2 p.697; rule 12 | P lod-stress-match | ABBA with stretched end diffusion | SA/SB pred | 0.3 µm end moat → pred |
| WPE: well edge ≥ 3 µm from matched gates | H §13.2.2 p.695; rule 19 | P well-proximity-match (symmetry only) | PMOS ABBA with ≥ 3 µm margins | distance pred | 1 µm → pred |
| Orientation Φ with S/D-subscripted patterns | H Tab 13.3, Fig 13.57 p.708–710 | P common-centroid-versus-diffusion | pair D A S B D B S A D | Φ_A = Φ_B pred | ABBA with drains in/out → Φ mismatch |
| Compactness: aspect ratio by class | H rule 9 p.713 | M | 16-unit pair, 1×16 vs 4×4 | AR pred, 2nd moment | 1×16 at EXC → pred |
| No contact on an active gate | H rule 16 p.714 | M | pair with poly contacts on field pads | DRC | licon over gate-on-diff → DRC |
| No metal over matched gates, or a full plate, or identical crossings | H rule 17, §13.2.4 p.703; SRV refs 31/33 | M | ABBA with a met1 plate vs a route over one device | pred: equal metal overlap per section; ext gate C | route over A only → pred |
| Fill block + identical compensating fill | H rule 18 p.715 | P density-fill | pair + 5 µm fill-block halo · lack: fill-block layer | dens, per-section fill pred | fill on one device → pred |
| Equal gate extension; metal gate straps, not a poly comb | H rules 21–22 p.715 | M | ABBA, equal endcaps, met1 straps | pred | poly comb within 1 µm of diff → pred |
| Keep foreign poly 3–10 µm away | H rule 23 p.715 | M | pair + an R 2 µm away | distance pred | → pred |
| Diagonal PMOS for EXC | H rule 24 p.716 | NA | - | - | no 45° devices (the book advises against it too) |
| Cascodes in the mirror ratio to equalize V_DS | H §13.2.3 eq 13.55 p.700 | P series-stack | cascoded 2:1 NMOS mirror | sim ratio vs V_out | uncascoded → error grows with ΔV_DS |

### Hastings ch. 14: merged devices, guard rings, single-level interconnect, ESD

| Technique | Source | St | SKY130 circuit · devices | Checks | Wrong way → fails |
|---|---|---|---|---|---|
| Thin ring on the injector, n-well blocking ring outside it, separate ring returns | H Fig 14.3 p.726, Fig 14.40 p.771, §5.4.3; CH Figs 8.15–8.17, 8.23, 8.26 Tab 8.1; LGS §2.9.3 | P double-guard-ring, guard-ring | switching NMOS in a p-tap ring on VSS_N, n-well ring on VDD_A; victim pair (ISO) on VSS_Q; each ground to its own pad | LVS separate ports, shared-segment pred | one strap joining the rings → LVS short vs 2-pin reference; ring on the victim only → pred; dB NA |
| Electron-collecting ring (n-ring on the top supply, width ≥ well depth) around a pad-connected NMOS | H §14.2.3 Fig 14.12 p.738; checklist 8 | P double-guard-ring | pad-driven NMOS: p-tap ring + wide n-ring on VDD · lack: ring-width parameter | pred: every pad-net diffusion inside a VDD n-ring | ring on VSS → pred |
| Hole-collecting ring (p+ in n-well) around a pad PMOS | H §14.2.4 Fig 14.13 | M | lack: p+-in-n-well ring | ring closure, net = VSS | ring on VDD → pred |
| Deep isolation: tub around the smaller, sensitive block | H Fig 14.14 p.739; CH §9 Figs 8.27–8.30 | P deep-nwell-isolation | ISO pair beside a switching NMOS, n-ring on a quiet VDDA | pred: deep-nwell area < aggressor, ring net | tub around the big digital block → pred |
| Shared well merging and its legality | H Figs 14.1–14.2 p.723; §14.1.4–14.1.5 | P diffusion-sharing, well-proximity-match | 3-output PMOS mirror in one well vs 3 wells; a pad PMOS must stay out | well-count and legality pred | pad PMOS merged → pred (DRC clean) |
| Matched devices share no debiasing region | H §14.1 p.724 | P well-proximity-match | PMOS pair in a well, plus a current-drawing load | pred | load in the same well → pred |
| Single-level routing, tunnels and jumpers; never power through a jumper | H §14.3 Figs 14.16–14.20; §15.4.3 | P crossover | bandgap core on met1 only; poly/li1 crossunder | one-layer and net-class pred, ext jumper R | VDD through a poly jumper → pred + IR |
| Crossing over resistors (not sensitive or high-sheet ones) | H §14.3.2 | P crossover | clock over an R body | ext C | → C budget |
| Stretch every matched device if one is stretched | H §14.3.2 item 3 | P orientation-matching | pair with a widened S-D gap | identical-template pred, ext C_d | only one stretched → pred |
| GGNMOS pad clamp + p-tap ring + ECGR | H §14.4.1 Fig 14.30 p.758; Tab 14.2 | P esd-keepout | met5 pad → N nf=8, gate = source = VSS, rings · lack: drain-ballast spacing option | LVS, drain contact-to-gate pred, ring closure | gate on an internal net or no ECGR → LVS/pred; no snapback model |
| RC-triggered rail clamp (R1C1 20–50 ns) | H Fig 14.31 p.760 | M | R + MIM trigger, 3 inverters, big NMOS | sim: fires on a 1 V/ns edge, quiet on a 1 ms ramp | τ = 1 µs → false trigger at power-up |
| Substrate-pumped NMOS with a floating p-ring | H Fig 14.32 p.761 | M | 3 NMOS in an ISO p-well, p-well tap on N2 | LVS ring net = N2 | in bulk → LVS merges it with VSS |
| Dual diodes + one rail clamp; ESD metal ≤ 1–2 Ω | H Fig 14.28 p.756, eq 14.4; Fig 5.7 | M | pad, D to VSS, pd2nw to VDD · lack: pd2nw | ext R pred, sim DC | narrow met1 → R pred |
| Antiparallel diodes between grounds | H Fig 14.27 | M | lack: pd2nw | sim ±0.7 V | - |
| Drain ballast per finger (RW product) | H Fig 14.36 | NA (partial) | - | - | xhigh_po sheet too high for ~100 Ω ballast |
| CDM clamp at the gate + matched series R on both inputs | H Figs 14.35B, 14.37–14.38 p.766–769 | P symmetric-routing | pad → 40 k R → pair gate, local clamp; mirror R on the other input | distance pred, sim offset | clamp at the pad → pred; R on one side only → sim offset |
| ESD metal: adiabatic area, chamfered corners, filled via overlaps | H §14.4.3 eqs 14.5–14.6, Figs 14.41–14.42 | P current-weighted-width, via-max-fit | pad → clamp on a met4+met5 ring | ext R ≤ 2 Ω, no-90° pred | square inside corner → pred |
| One peripheral ESD cluster behind one ring; a clamp on every pad incl. Kelvin pads | H §14.2 p.735; Fig 14.39 p.770 | P esd-keepout, pad-ring | 4 pads + clamps behind an n-ring | closure and per-pad clamp pred | gap in the ring / sense pad without a clamp → pred |
| Bipolar/SCR clamps, thick-field NMOS | H §14.4.1–14.4.2 | NA | - | - | no NPN, lateral PNP, Zener or SCR model |

### Hastings ch. 15 and appendices: assembling the die

| Technique | Source | St | SKY130 circuit · devices | Checks | Wrong way → fails |
|---|---|---|---|---|---|
| Mirrored identical blocks (dual op-amp), pad adjacency | H §15.2 Figs 15.5–15.6 | P symmetry-vertical, hierarchical-group | two 5T OTAs mirrored about an axis | block mirror pred | translated copy → pred |
| Routing reserve strips, choke points | H §15.2 Fig 15.8 | C compact-versus-channel, obstacle-detour | - | - | - |
| Anti-delamination slots along the current, staggered | H §15.3.2 Fig 15.11 eq 15.16 | P metal-slotting | wide met4 lead, staggered slots | ext R, orientation pred | slots across the current → R up |
| Scribe seal doubles as the ground ring | H Fig 15.9 | P seal-ring | seal + inner p-tap ring strapped to the VSS pad | connectivity | - |
| Bond pads: lead widths; no matched device under a pad or met5 edge | H §15.3.3 Figs 15.12–15.14 | P pad-ring | pads at 125 µm pitch, widened leads | DRC pad, lead-width pred | met5 edge across a matched bbox → pred |
| At least 2 cuts per layer change; fill wide-lead overlaps | H Tab 15.3 Fig 15.21; LT §4.6.1 | C via-stack, via-max-fit, redundant-parallel-wires | add a ≥ 2-cut pred on power nets | - | single via on VDD → pred |
| Routing pitch; wide leads as integer track multiples | H §15.4.2–15.4.3 Tab 15.4 | P parallel-bus | met2 channel: 3 signals + a 2-track VDD | pitch pred | - |
| Star return of matched sources (vs a shared ground line) | H Fig 15.26 p.818; LDM Fig 5; BG §4.4.1 Fig 4.12 | P star-routing (bias fan-out only) | 2 mirror NMOS + a 1 mA dump device on VSS | ext R, sim ratio | daisy chain → ratio error ≈ gm·I·R (LVS still matches) |
| Crossing coupling (V = R·S·C); intermediate-metal shield plate 2–3 µm past the crossing | H §14.1 eq 14.1; §15.4.4 Fig 15.28A p.820 | P crossover, shielded-differential | met3 clock over a met1 high-Z node, met2 plate on AGND | ext C, sim spike | no plate, or plate on a noisy ground → over budget |
| Slew-limiting R on static control lines | H §15.4.4 p.820 | M | inverter → 50 kΩ R → long line | sim slew | - |
| 135° corners; via arrays on straight runs, not at the bend | H Fig 15.29 p.822; LT §2.3.3, §4.6.4–4.6.5 Figs 4.25–4.29 | P arbitrary-polygon, via-max-fit | 2 mA met1→met2 corner, 2×4 array | ext + sim per-cut current, no-90° pred | array at the corner → max/mean cut current over limit |
| Packing factor (bbox / Σ device area) | H §15.1.2 eq 15.1 | M | metric on the integration cases | metric | - |
| Voltage-domain spacing; EM minimum width | H §15.4.4 | C voltage-domain-spacing, current-weighted-width | - | - | - |

### Substrate noise (CH)

| Technique | Source | St | SKY130 circuit · devices | Checks | Wrong way → fails |
|---|---|---|---|---|---|
| Isolation vs distance and contact size; ring-width sweep (test chip) | CH ch8 Figs 8.2–8.8, 8.19–8.22; App D | M / P guard-ring | p-tap pads at swept distances and sizes | geometry; sim only on a hand-built R model | electrical result NA (no substrate extraction) |
| Dominant aggressor on the diff pair's bisector | CH §3.1 Fig 8.9 p.131 | M | CC pair + inverter aggressor | pred: \|d(a,A) − d(a,B)\| = 0 | on the line through both halves → pred |
| Equal substrate exposure within a pair | CH §3.2 Fig 8.10 | P differential-pair-block | pair in one ring | ext AD/PD, ring-distance pred | larger drain on one half → ext |
| One thin ring around both halves; dense taps near sensitive nodes | CH §7 Figs 8.24–8.25; ch7 §2 | C differential-pair-block, substrate-tap-coverage | - | - | - |
| Every n-well tied to a quiet supply | CH ch2 §2 p.38 | P substrate-tap-coverage | PMOS load, n-tap on VDDA | LVS, well-net pred | floating well → LVS; digital VDD → pred |
| Decap beside a clocked block | CH ch7 §4.3 | M | inverter chain + MIM decap | sim supply ripple | - |
| Shield under the input pad | CH ch7 §3 Fig 7.3 | M | met5 pad over a met1 VSS plate | ext pad C | unshielded → C to substrate |
| Ring around the output stage of a high-gain amp | CH ch7 §1 Fig 7.1 | M | 2-stage CS amp | distance and ring pred | feedback not simulable |
| Fully differential, mirrored VCO cells | CH ch5 §3.3 | P symmetry-vertical | 4-stage differential ring oscillator | mirror pred, sim oscillation | - |

### Electromigration (LT)

| Technique | Source | St | SKY130 circuit · devices | Checks | Wrong way → fails |
|---|---|---|---|---|---|
| Width from average, RMS and peak current | LT §3.5.2 eq 3.21–3.24 | C current-weighted-width (currents from Facts, not sim) | - | - | - |
| Via cut count from current, temperature and crowding | LT §3.5.2 eq 3.25 | P via-max-fit | 2 mA nf=8 NMOS drain strap | sim I → cut-count pred | one via → pred |
| Via below vs via above (jL limits differ about 10×) | LT §4.4 Figs 4.13–4.15 | M | met2 fed from met1 vs from met3 | sim current sign, jL pred | Al constants need calibration |
| Blech segments; check the whole tree | LT §4.3 eqs 4.1, 4.6–4.9 | P antenna-layer-jump (same geometry, other purpose) | long met1 run split by met2 hops; branched variant | sim currents, j·L pred | unbroken, or per-edge-only check → pred |
| Reservoir at the cathode end, DC nets only | LT §4.5.2–4.5.4 | M | DC strap with an extended end past its via | pred | at the anode, or on an AC net → pred |
| Pin-region ampacity (land on the trunk) | LT §3.5.3 Fig 3.15 | M | NMOS source comb: trunk vs finger-tip landing | sim + width pred | tip → pred |
| Worst-case segment current in multi-mode trees | LT §3.3.2–3.3.3 Figs 3.9–3.10 | P current-weighted-width | 3-terminal tree shared by two modes | sim both modes | single-mode sizing → undersized |
| Mesh strap currents; wide wire into one via; support polygons | LT EM-47; §2.1 Fig 2.3; §3.6 Fig 3.17 | P power-mesh / M | ring + mesh, or a met2 strap on one via | extresist + sim, ampacity pred | single via → pred |
| Redundant vias, slotting | LT §4.6.1, §4.2 | C redundant-parallel-wires, metal-slotting | - | - | - |

### Mismatch papers (PEL, DRN, LDM, DPM) and GR

| Technique | Source | St | SKY130 circuit · devices | Checks | Wrong way → fails |
|---|---|---|---|---|---|
| Area-scaling pair array (σ² ∝ 1/WL); also wide/short and narrow/long devices | PEL eq 1, 3, Tab 1, Figs 1–3; DRN §I–II | M | rows of NMOS pairs at several W · lack: variable L | MC σ(ΔV_GS) vs 1/√(WL) | - |
| Distance and orientation array (30/250/500 µm, rotated 90°) | PEL Figs 1–2 | M | 6 NMOS at those positions | distance and orientation pred | distance effect NA (no gradient in the models) |
| Long-distance stripe with force/sense lines | LDM Figs 2, 4–5, Tab II; DPM Figs 1–2 | M | NMOS + R stripe, shared force line, separate sense lines | Kelvin pred, ext + sim IR | sense on the force line → fake gradient |
| Multiplicity belongs in the output (1:4 vs 4:1 vs 4:4) | DRN §III-C Tab III | P ratio-4-to-1, current-mirror-block | 3 CC mirrors with dummies | MC σ(I_out) | 4:1 → about 2× the σ |
| NMOS vs PMOS mirror under current bias | DRN §III-B Tab II | M | 1:1 N and P mirrors at 10 µA | MC | - |
| Bandgap error budget | PEL Fig 4 | P bjt-emitter-ratio, resistor-common-centroid | PNP 3×3 + CC R + a simple op-amp | MC error ledger | - |
| Layout systematic offset as a mean V_T shift; pairs found from sensitivities | GR §3.9, §4.1.2 eq 74, §5.4, §6.3.4 | M | harness over the existing matching cases | sim with gradient delvto | side-by-side → offset ≠ 0; CC ≈ 0 |

### Common-centroid papers (NTH, CCR, DAC)

| Technique | Source | St | SKY130 circuit · devices | Checks | Wrong way → fails |
|---|---|---|---|---|---|
| Nth-order central symmetry, orders 1–5 | NTH §III–IV Figs 2–4 Tab I | C order 2 (higher-moment-*); P order ≥ 3 | 4×4 3rd-order NMOS pair, 2 rows on met2 | moments to order 3 | 2×2 → order-2 fails; hexagonal NA |
| Spiral, chessboard and block-chessboard binary arrays | DAC §IV-A Alg 1; CCR §III-C | C capacitor-spiral-pairing, -chessboard, -block-chessboard, -binary-dummy | - | - | - |
| Split DAC: C_A as two half-slots at the centre | DAC §IV-C Figs 10–11 | P capacitor-split-dac | 3+3-bit MIM DAC | slot-symmetry pred | - |
| Bottom-plate BFS branch/trunk/bridge routing, mirrored | DAC §IV-B Figs 7–8; CCR Fig 7 | M | 4-bit MIM DAC, spiral | mirror pred, per-bit via count, ext R/C | unmirrored → pred |
| Non-overlapped top/bottom wiring; top-plate MST | DAC §II-A, IV-B Fig 9d; CCR Fig 4 | M | the same DAC | ext C_TB/C_TS, sim DNL/INL | trunks under the top bus → C_TB > 0, INL |
| Dispersion vs via count vs f3dB; parallel MSB wires | DAC §III-C, V, Tabs I–II, Figs 9c, 15 | M | 4-bit spiral vs chessboard | via count, ext + sim τ, DNL | - |
| Lead parasitics in bit ratio; dispersion metric ρ | CCR §II-B, §III-C; DAC eq 13–16 | M / P capacitor-chessboard | binary MIM array | ext C_lead/C_k, ρ pred | clustered → low ρ |
| Single-row CC LOD mismatch vs two-row swap | CCR §V-A Fig 9 | P lod-stress-match, multirow-mos-centroid | ABBA row vs ABBA/BAAB | SA/SB pred | single row → SA/SB differ |
| Effective Gm: interdigitated > CC > clustered (source R) | CCR §V-A eq 25 | P side-by-side, interdigitated-1d, common-centroid-1d | 3 pairs with real source routing | ext + sim Gm | clustered → lowest Gm |
| Euler path + ratio-greedy multi-device rows | CCR §IV Fig 8 | P diffusion-euler-break, current-mirror-block | 5-output mirror M = [2,2,4,8,8] | centroids, break count | - |
| When not to use CC (small PMOS mirror in a 5T OTA) | CCR §V-B | M | 5T OTA: CC pair + clustered mirror vs all-CC | MC + ext offset | all-CC single row → worse |
| Fishbone routing; MOM vs enclosed plate; FinFET orientation | CCR §III-B, IV | C fishbone-routing, mom-capacitor; FinFET NA (planar) | - | - | - |

### Layout synthesis and performance (LGS, BG, SRV, TOD)

| Technique | Source | St | SKY130 circuit · devices | Checks | Wrong way → fails |
|---|---|---|---|---|---|
| Performance-driven vs plain placement (offset and delay) | LGS §4.12.1 Figs 4.17–4.19 Tabs 4.1–4.2 p.119; BG ch3 Ex.2 Fig 3.10 | M | StrongARM comparator (~11 FETs), tight vs spread pairs | sim offset + delay under a gradient | spread → over budget, LVS clean |
| 5T OTA on one axis, specs checked after layout | LGS §4.12.2 Figs 4.20–4.21 Tab 4.3 | P differential-pair-block | 5T OTA, tail on the axis | sim GBW/PM/offset, schematic vs extracted | asymmetric → offset/CMRR |
| Fully differential OTA + CMFB on one axis | LGS §4.12.3 Tab 4.4; BG Figs 3.36, 6.6 | P hierarchical-group | FD 2-stage, R CMFB, MIM C_c | shared-axis pred, sim CMRR/PSRR | per-stage axes → CMRR drop |
| Miller OTA benchmark (symmetric input, asymmetric output) | BG Figs 1.1, 2.5a, 3.30, 5.15a | M | 5T + PMOS CS + MIM C_c + R R_z | island pred on stage 1, sim | - |
| Folded-cascode benchmark | BG ch3 Ex.3 Figs 3.34–3.35 | M | ~14 FETs | area-usage metric, sim | - |
| Symmetry island: one connected abutting component | BG §2.2.2 Def 2.1 Figs 2.5–2.6 | P symmetry-vertical | 5T stage {(M1,M2),(M3,M4),M5} | island pred | scattered → pred |
| Mirror vs perfect vs self-symmetric pairs | BG §1.1.4, eq 2.1–2.2 | P symmetry-*, orientation-matching | pair mirrored vs translated | map preds | perfect pair given mirrored routes → signature pred |
| One axis across blocks; nested groups | BG §3.2.2.2 Figs 3.13–3.15, §2.7.1, §2.8.1 | M | FC OTA, every pair on one x | axis pred | off by one pitch → pred |
| Clusters share one well or ring | BG §2.1, §2.8.2 Fig 2.25 | P proximity-and-separation, guard-ring | 5T OTA: one n-well, one ring | well-count pred | split wells → pred |
| Cascode-mirror requirements (both levels matched, aligned) | BG §3.2.1 Tab 3.1 | P current-mirror-block, series-stack | 4-NMOS cascode mirror | alignment pred | - |
| Matched devices get the same finger count | BG §3.1.2; LGS §4.7 | P orientation-matching | pair nf 2/2 vs 2/1 at equal W | nf pred | LVS passes, pred fails |
| Retargeting by compaction keeps relative placement | BG ch5 Figs 5.13–5.16 Tab 5.1; ch4 Figs 4.22–4.25 | P edge-anchor-alignment | Miller OTA at two sizings, one program | DRC+LVS both, mirror pred | naive edge graph → overlap, DRC/LVS |
| Aspect ratio by fold count | BG §5.7.2 Fig 5.14; ch6 §6.4 | P boundary-aspect-ratio | Miller OTA at 2 AR targets | AR pred, sim | - |
| Pre- vs post-layout gap | BG ch6 Tab 6.7; TOD Fig 3; SRV Fig 2 | M | harness on any OTA | sim schematic vs extracted | - |
| Symmetric routing past a one-sided obstacle | LGS §5.7.3 Fig 5.11; BG Fig 4.13 | P symmetric-routing, obstacle-detour | pair drains with a wire on one side | mirror pred, ext ΔC | detour on one side only → pred, ΔC |
| Symmetric crossover connector for nets crossing the axis | BG §4.4.2 Fig 4.14 | P crossover | StrongARM cross-coupled latch | signature pred, ext R/C | naive one-net jump → differ |
| Exact matching: same layers, vias, bends, widths | SRV §II-B; TOD §3 | P route-topology-matching | diff outputs | signature with via and bend count | extra via → pred |
| Bundles past aggressors at corners | BG §4.5.5 | P differential-parallel | pair turning past a clock | ext C per net | - |
| Shielding: space first; same-layer, plate or tap-row shield | BG §4.4.3 Fig 4.16 | P shielded-differential, via-fence | comparator clock beside a latch input, 4 variants | ext C_c, sim kickback | unshielded at min spacing → over budget |
| Net classes set routing order and spacing | LGS §1.5.2.4; BG §4.5.1 | M | StrongARM clk vs input nets | class-spacing pred, sim offset | clk beside a gate net → pred |
| Parasitic bounds from sensitivities | BG §4.5.3 eq 4.5–4.9; LGS §5.7–5.8 | M | Miller OTA, ∂GBW/∂C per node | ext C ≤ bound | long first-stage output route → PM drop |
| Uncontacted shared cascode node | LGS §3.7.2 Fig 3.8 | P series-stack · lack: option maybe | NMOS cascode stack | ext node C, sim pole | contacted → lower PM |
| MOS slicing: tap distance, strap sizing | LGS §3.7.1 Figs 3.5–3.7 | P substrate-tap-coverage | Miller output PMOS sliced | DRC latch-up, EM pred | taps at the ends only → DRC |
| Matching rules: equal bend count, same surroundings | LGS §2.7.2 Figs 2.10–2.13 | P orientation-matching, dummy-ended | R pair with unequal bends; a foreign shape on one side | bend and halo pred | LVS passes, pred fails |
| Critical-area yield: spread and widen in leftover space | LGS §5.8.3–5.10 | M | 5T OTA routed at min vs spread | λ pred, sim | spread adds C to a critical net → GBW |
| Monotonic current-flow placement | SRV §II-B | M | 5T/FC OTA | monotonic-y pred | scrambled order → pred |
| Performance-driven wire sizing (per net, not uniform) | TOD Fig 1, Fig 8, Tabs 7–11 | P redundant-parallel-wires | 5T OTA source net at 1/2/3 tracks | ext + sim UGF | uniform 3× → below per-net; small deltas at 130 nm |
| Array routing by abutment (equal R/C per unit) | BG §4.6.2 | P fishbone-routing, parallel-bus | 4-unit current-steering DAC | ext R/C per unit | - |
| Diffusion merging, routing reserve, LDE-aware placement, RF exact length | LGS §3.3, §4.5.3; SRV §II-B; BG §4.6.1 | C diffusion-*, compact-versus-channel, lod-stress-match, well-proximity-match, route-length-tuning | - | - | - |

## 3. Top 30 new real circuits

Ranking is value to a layout engineer × buildable now. Every row uses only devices Secular has today. Rows 1–2 are enablers.

Every case is expected to be DRC+LVS clean unless the row says otherwise; the Expected column lists only what goes beyond that. Each row is ready to append to `examples/EXAMPLES.md`.

| # | Case (new id) | Source | Circuit | Expected |
|---|---|---|---|---|
| 1 | perf-harness-5t-ota | LGS §4.12.2; BG ch6 Tab 6.7 | 5T OTA (N pair, P mirror, tail on the axis) | island + mirror preds; sim schematic vs extracted GBW/PM/offset within margin |
| 2 | gradient-offset-matching | GR §3.9, §4.1.2; atlas matching cases | the existing diff-pair patterns + per-unit delvto = gradient × centroid | sim offset: side-by-side ≠ 0 (expected negative), ABBA ≈ 0, order-2 patterns ≈ 0 under a quadratic gradient |
| 3 | strongarm-placement-ab | LGS Tabs 4.1–4.2; BG Fig 3.10 | StrongARM comparator, tight vs spread pairs | both clean; spread variant fails the sim offset/delay budget |
| 4 | miller-ota-two-stage | BG Figs 1.1, 3.30 | Miller OTA + MIM C_c + R R_z | island pred on stage 1; sim PM loss after extraction reported |
| 5 | star-vs-daisy-return | H Fig 15.26; LDM Fig 5; BG Fig 4.12 | 2 mirror NMOS + a 1 mA dump on VSS, star vs daisy | daisy: LVS still matches, sim ratio error ≈ gm·I·R (expected negative) |
| 6 | via-array-inline-vs-corner | H Fig 15.29, Fig 5.3; LT Figs 4.25–4.29 | 2 mA met1→met2 corner, 2×4 via1 array | inline passes; at the corner, extracted max/mean cut current over limit (negative) |
| 7 | rc-rail-clamp | H Fig 14.31 | R+MIM trigger → 3 inverters → wide NMOS, in a tap ring | sim fires on a 1 V/ns edge, off on a 1 ms ramp; τ = 1 µs variant false-triggers (negative) |
| 8 | ggnmos-pad-clamp | H Fig 14.30, Tab 14.2 | met5 pad → N nf=8 (G=S=B=VSS), p-tap ring + n-ring on VDD | drain-gate spacing pred; ring closure; gate on an internal net → LVS mismatch (negative) |
| 9 | injector-ring-separate-returns | H Figs 14.3, 14.40; CH Figs 8.15–8.17, 8.26 | switching NMOS ringed, ISO victim pair ringed, two ground pads | shared-segment pred; strap joining the rings → LVS short (negative) |
| 10 | aggressor-on-bisector | CH Fig 8.9 | CC NMOS pair + inverter aggressor | \|d(a,A) − d(a,B)\| = 0; aggressor on the pair's line fails (negative) |
| 11 | crossing-shield-plate | H eq 14.1, Fig 15.28A | met3 clock over a met1 high-Z node, met2 AGND plate | ext C drops; no-plate variant fails the sim spike budget (negative) |
| 12 | clock-shield-policy | BG §4.4.3 Fig 4.16; LGS §1.5.2.4 | StrongARM clock beside the latch input: spacing / same-layer / plate / tap row | ext C_c per variant; min-spacing unshielded over budget (negative) |
| 13 | power-mos-bus-feed | H Figs 13.2, 13.6B; App E | N nf=20 with met1 fingers, met2 S/D buses, same-end vs opposite-end feed | ext R ≈ R_S·W/(3W_M); same-end feed has higher R_on |
| 14 | sensefet-placement | H Figs 13.20–13.21, §14.1.3 | N nf=24, 2 sense fingers at ±¼ span, Kelvin source | LVS m ratio; position pred; outermost-finger variant fails (negative) |
| 15 | mirror-20-to-1-units | H Fig 13.41 | 20:1 mirror: 4 series vs 5 parallel units | sim ratio ≈ 20; W/L-scaled variant fails the identical-unit pred (negative) |
| 16 | metal-over-gate-policy | H rules 16–17, §13.2.4; SRV | ABBA pair: met1 plate vs a route over one device | equal-overlap pred; one-sided route fails (negative); licon over gate fails DRC (negative) |
| 17 | orientation-phi-sd | H Tab 13.3, Fig 13.57 | pair D A S B D B S A D | Φ_A = Φ_B; ABBA drains-in variant fails (negative) |
| 18 | resistor-thermoelectric | H Fig 8.22 | 4-segment xhigh_po, 8.22B wiring | Σ direction = 0; 8.22A wiring fails (negative) |
| 19 | resistor-end-dummies | H Figs 8.3–8.4, R9 | ABBA R + an end dummy at the same pitch to VSS | dummies in the LVS reference; pitch/span pred; no-dummy variant fails (negative) |
| 20 | resistor-faraday-shield | H Fig 8.30, R20–R21 | ABBA R under a met1 shield, met2 aggressor | overhang pred; unshielded crossing of one body → asymmetric ext C (negative) |
| 21 | resistor-jumpers-folded-out | H Figs 8.8, 8.12 | ABAABA R + dummies, folded-out met1 jumpers with vias | equal metal-over-body and jumper R; folded-in jumpers fail (negative) |
| 22 | resistor-noninteger-ratio | H Figs 8.18–8.20, 14.16 | 200 k:146 k xhigh_po interdigitated | sim ratio in tolerance; sensitivity pred |
| 23 | cap-plate-orientation | H §7.1.3; CH ch7 §4.1 | 2 AC-coupling MIMs, bottom plate to the driven node | per-net ext C to substrate; swapped variant puts it on the high-Z node (negative) |
| 24 | cc-dac-nonoverlap-routing | DAC Figs 7–9; CCR Fig 4 | 4-bit MIM DAC, spiral, BFS bottom trunks on met2, top MST on met4 | ext C_TB = 0; sim DNL/INL ≤ ±0.5 LSB; overlapped trunks fail (negative) |
| 25 | dac-dispersion-vs-rc | DAC Tabs I–II, Fig 15 | 4-bit spiral vs chessboard, MSB on 2 parallel wires | via count and sim τ reported per pattern |
| 26 | ptat-bjt-8-to-1 | H Fig 10.24B (2:1:2 variant: Fig 10.24A) | 9 diode-connected PNP, unit in the centre | centroid pred; sim ΔV_BE ≈ 54 mV; clustered 8X fails (negative) |
| 27 | symmetric-route-obstacle-crossover | LGS Fig 5.11; BG Figs 4.13–4.14 | diff drains with a one-sided obstacle; latch crossover connector | mirror and signature preds; ext ΔC = 0; naive crossing fails (negative) |
| 28 | mirror-multiplicity-mc | DRN Tab III | 1:4, 4:1, 4:4 CC mirrors with dummies | MC σ(I_out); 4:1 about 2× worse |
| 29 | cc-lod-two-row | CCR Fig 9; H rule 12 | ABBA single shared row vs ABBA/BAAB | SA/SB equal in the 2-row version; the single row fails (negative) |
| 30 | cdm-gate-clamp-balanced-r | H Figs 14.35B, 14.37–14.38 | pad → 40 kΩ R → pair gate, local clamp + D, matched R on the other input | clamp-distance pred; one-sided R → sim offset (negative) |

Next after these (each blocked by one gap from §0):
- needs pd2nw: dual-diode pad (H Fig 14.28);
- needs a p+-in-n-well ring: the hole-collecting ring (H Fig 14.13);
- needs variable L: the Pelgrom W·L sweep (PEL Tab 1) and the class-sized mirror (H Tab 13.5);
- needs the butt option: the butted tap + plugs (H Figs 12.25, 12.35);
- needs half dummies: the cross-coupled pair with half dummies (H Fig 13.59);
- needs a fill-block layer: the fill block over matched devices (H rule 18);
- needs the uncontacted-node option: the uncontacted cascode (LGS Fig 3.8).
