# Analog layout constraints for Secular: catalogue, checks, priorities

This catalogue lists what the layout sources say a layout engineer must honour. For each constraint it gives how
Secular (rla, SKY130, Magic DRC, Netgen LVS) can check it and whether that check exists yet.
Sources:
- Hastings, *The Art of Analog Layout* 3e (2023);
- Lampaert/Gielen/Sansen 1999;
- Balasa and Graeb (eds.), *Analog Layout Synthesis* 2011;
- Graeb, *Analog Design Centering and Sizing* 2007;
- Charbon et al., *Substrate Noise* 2001;
- Lienig and Thiele, *EM-aware IC design* 2018;
- the papers in Philis `docs/ref/`: Pelgrom'88, Drennan'03, Schaper'01, Schaper and Linnenbank, Dai Nth-order, the Karmokar CC review and DAC paper, the performance-driven survey, and todaes22yl.

All of it was read through the Philis 2.0 notes. Hastings §13.3 rules 1–24 and Table 13.4 were checked against the PDF
(book pp. 709–715). The text paraphrases the sources. Every number is the source's own, unless it is marked *[derived]*.

## 0. Keys

**Source files.** Paths are relative to `Philis2_0/docs/ref/`.
- Hastings chapter notes: `textbooks/ref-hastings-NN-*.md` is cited as **H05, H06, H08, H09, H12, H13, H14, H15**.
- Hastings research digests: `research/hastings-{mos,passives,die}.md` is cited as **HM, HP, HD**.
- `textbooks/ref-mismatch-papers.md` is **MM**; `ref-common-centroid-papers.md` is **CC**; `ref-lienig-electromigration.md` is **EM**; `ref-charbon-substrate-noise.md` is **SUB**.
- `ref-lampaert-performance-driven-layout.md` is **LA**; `ref-balasa-graeb-survey-part{1,2}*.md` are **B1, B2**; `ref-graeb-design-centering-sizing.md` is **GR**.
- `ref-surveys-state-of-the-art.md` is **SV**; `research-constraint-identification.md` is **CI**; `ref-00-prior-notes-handbook.md` is **NB**.
- `LAYOUT-FUNDAMENTALS.md` (Philis's own 68-row technique table) is **LF**; `research/noise-em.md` is **RN**.

**Citation form.** "H §13.3 r17 · H13:760" means book section and rule, then the note file and its line.

**Code paths.** In the Philis code, `Ph/` is `Philis2_0/crates/kernel/analog/src/` and `PhA/` is
`Philis2_0/crates/frontend/annotator/src/`. Secular paths are relative to the Secular root.

**Tier.** This is Philis's model (`Ph/requirements.rs:10-33`). Secular has the same three arms
(`python/rla/__init__.py:1123,1151,1159`).
- **H**, hard: legality or exact equality (`cell.require`). It is repaired, never traded off.
- **B**, budget: a priced residual against an allowance (`cell.budget`).
- **C**, cost: an objective term (`cell.prefer`).
- "B+C" means a feasible set plus a gradient toward it.
- Hastings' precision class sets the tier and the numbers. **MIN/MOD/EXC** is ±10/3/1 mV or % for MOS, and ±1–5 / 0.1–1 / 0.01–0.1 % for R/C (H §13.3 · H13:679; H §8.3 · H08:195; `Ph/matching/class.rs:172`).

**Check.**
- **G**: a geometric predicate on flat rla rows, using `rla.region`, `rla.connect` and `rla.check`.
- **DRC/LVS/ANT/DEN**: Magic DRC (incl. `drc(full)`), Netgen LVS (`rla.verify.check`), `check_antenna.py`, `check_density.py` (`examples/real_common.py`).
- **X**: extraction plus simulation.
- **OP**: operating-point lint, from a simulation of the schematic.
- **PKG**: die or package level, outside a block.

**Inputs.**
- `set`: matched-set membership and class.
- `nets`: net labels or terminal roles.
- `I`: currents (`rla.check.Facts`).
- `P`: device power.
- `op`: V_GS, V_DS, gm.
- `proc`: process coefficients such as A_VT and J_max.
- `cls`: net class (sensitive, noisy, power).
- `S`: sensitivities.

**Status.**
- **Sec✓**: a reusable Secular check exists.
- **Sec(ex)**: only a per-example predicate in `examples/*/real.py`; no reusable check.
- **Phi**: implemented in Philis only (the file is named).
- **new**: neither has it.

**SKY130 facts that change priorities.** These come from LF:24-32 and the Secular rule table.
- The BSIM4 LOD stress model is live (`kvth0` 9.8e-9, `saref` ≤ 3 µm), so SA/SB differences appear in simulation.
- There are no WPE parameters: WPE is physical but invisible to simulation.
- A_VT is 9.5 mV·µm (n) and 11.5 mV·µm (p), MC-fitted. There is no S_VT; the 1.63 µV/µm in the deck is a proxy (MM:172).
- li has no EM limit.
- LU.2/LU.3 (diffusion within 15 µm of a tap) are `drc(full)` rules (`rules/sky130A.json`, tech line 4165).

## 1. Catalogue

### 1.1 MOS matching (Hastings §13.3 rules 1–24, plus papers)

| ID | Constraint (numbers) | Why | Source | Tier | Check · inputs | Status |
|---|---|---|---|---|---|---|
| M1 | Identical unit sections: same W, L, variant and finger width. Ratios come from unit count; 20:1 is 4 series vs 5 parallel. No series units at EXC | W/L process bias cancels only between identical sections | H §13.3 r1 · H13:499, H12:426; Pelgrom mask systematic MM:52 | H | G: one template per set · set | Sec(ex) `same template` (placement/real.py); Phi BC in cell.rs `Unitization` |
| M2 | Area for voltage matching, σVt = c_Vt/√(WL). Table 13.4, µm² at 12/5/3.3/1.8 V: MIN 423/56/19/5.8, MOD 4 700/630/220/64, EXC 42 000/5 600/1 900/580 | Pelgrom area law | H §13.3 r2, Table 13.4 (p.711) · H13:688; Pelgrom MM:47 | B | OP/G: WL per unit vs class · set, proc | Phi `Ph/matching/sizing.rs` (notes only); new in Sec |
| M3 | Current matching needs length, not width. At 1 µA and 1.8 V: NMOS L ≥ 8.1/27/81 µm, PMOS ≥ 4.9/16/49 µm (MIN/MOD/EXC), scaled by I_D^−½. Drennan: "depends strongly on L and not W" | gm/I_D term | H r3, Table 13.5 · H13:697; Drennan §III-A MM:88 | B | OP lint · op, set | new |
| M4 | V_GS−V_T ≥ 100 mV in every corner for current-matched sets; avoid subthreshold | STI stringers make mismatch blow up | H r4 · H13:589 | B | OP · op | new (LF row 3: none) |
| M5 | Pocket-implant devices stop improving past L of about 1–2 µm. Thin oxide is preferred (c_Vt ≈ 1 mV·µm per nm of t_ox). W, L ≥ 1 µm | Pelgrom validity | H r5, r6, r11 · H13:508, HM:400 | C | lint on variant and size · set | new |
| M6 | Same channel orientation and equal signed current direction Φ = (1/N)Σφᵢ per member. A rotated device mismatches by several %, up to 5 % on tilted wafers. Directional halos allow reflection or 180° rotation, never 90° | Stress, tilted implants | H r7, eq.13.61 · H13:526, H12:408; Pelgrom MM:56 | H at EXC, B at MOD (`Ph/matching/class.rs:159`) | G: channel axis, plus S→D from nets · set, nets | Sec(ex) `examples/counterexamples/real.py:351`; Phi `Ph/placement/orientation.rs` |
| M7 | Proximity by class: MIN as close as possible, MOD adjacent or interdigitated, EXC always common centroid | Gradient ∝ centroid distance | H r8 · H13:706 | B+C | G: edge gap and centroid · set | Sec(ex) `examples/placement/real.py:319`; Phi `Ph/placement/proximity.rs` |
| M8 | Compactness. Current matching: MIN ≤ 10:1, MOD ≤ 3:1, EXC square. Voltage matching: MIN ≤ 3:1, MOD/EXC square. Measured per CC subarray | Nonlinear gradient residue grows with extent | H r9 · H13:715 | B | G: aspect of the active-unit hull · set | new |
| M9 | Prefer 2-D CC (cross-coupled). AB/BA leaves ≈ 60 % of ABBA's residual | Cancels both axes | H r10, p.709 (verified) · H13:670 | C | G: moments (A2) | Sec(ex) 2-D cases; new as a check |
| M10 | End dummies. MOD with L < ~3 µm: one full dummy per end, STI moat ≥ 5 µm. EXC: outer dummy poly ≥ 10 µm from the active gate, moat ≥ 10 µm. Gates tied off | Poly microloading, LOD at end fingers | H r12 (p.713–714) · H13:724; `Ph/matching/class.rs:99` | H | G: on-diffusion neighbour gate at unit pitch on both sides of every active finger; LVS dummy cards · set | Sec(ex) `examples/matching/real.py:111`; new as a check |
| M11 | LOD/STI: equal SA/SB on every finger, or SA/SB ≥ saref. Stress moves k by ≥ 10 % and Vt by ≥ 10 mV. Moat 3–5 µm past the last gate | Live in the SKY130 model | H §13.2.2 · H13:562; CC eq.11 (CC:108) | B | G: SA_i, SB_i per finger from poly∩diff; X with sa/sb · set | Sec(ex) `examples/transistors/real.py:489`; Phi `Ph/placement/environment.rs` (Θ, ENV_TOL 0.2) |
| M12 | Single-row CC is inherently LOD-mismatched (inner vs outer cells). Use two rows with A/B swapped | Unequal Σ1/(SA+L/2) | Karmokar §V-A · CC:155,654 | B | G: M11 aggregated per device | new |
| M13 | WPE: reaches 3–5 µm, worst within 1–2 µm (5 % at 1.8 µm, 25 % at 0.95 µm). Well edge to gate: EXC ≥ 5–10 µm or ≥ 2× well depth, MOD ≥ 3 µm, MIN ≥ 2 µm. **Equal** across the set, NMOS to foreign n-well included | Well-implant scatter | H §13.2.2, r19 (p.715) · H13:553,778 | B | G: min distance from gate to any nwell edge · set | Sec(ex) `examples/transistors/real.py:454`; Phi `Ph/placement/environment.rs` |
| M14 | OSE/PSE: equal OD-to-OD spacing and poly pitch around each matched gate | STI width and etch loading | H p.697 · LF row 6–7; CC:663 | B | G: neighbour diff/poly distances per unit · set | new (Phi none) |
| M15 | No contacts on the active gate (poly∩diff), even where DRC allows it | Disturbs the gate | H r16 (p.714) · H13:751 | H | G: licon ∩ gate = ∅ · set | new |
| M16 | Metal over the active gate. MIN: identical metal over every section, or an M1 field plate. MOD/EXC: no plate, no crossing leads. EXC: minimise metal within 5–10 µm. Up to 20 % current mismatch from hydrogenation | H passivation | H r17 (p.715) · H13:625,760, HM:540 | H | G: area(met_k ∩ gate) per unit, = 0 or equal · set | Phi `Ph/routing/metal_over_gate.rs` (H); new in Sec |
| M17 | Block dummy fill over the matched array plus 5–10 µm on every metal. Unequal nearby fill gives up to 1 % | CMP and hydrogen | H r18 · H13:769 | H | G: fill-block layer covers bbox ⊕ halo; DEN · set | new (Phi BC in fill) |
| M18 | Extend every gate 1–2 µm beyond the overhang rule, equally. Strap fingers in metal, not poly (MOD/EXC). A poly comb sits ≥ 1–2 µm from the moat | Corner rounding, etch | H r21, r22 · H13:787 | H at MOD+ | G: equal poly extension ≥ rule + 1 µm; no poly between gates · set | new (Phi class table `Ph/matching/class.rs:102`) |
| M19 | No foreign poly within 5–10 µm (EXC) or 3–5 µm (MOD). Poly-0 or capacitor plates ≥ 150 µm away | Etch loading, topography | H r23 · H13:796, HM:521-522 | H | G: halo ∩ foreign poly = ∅ · set | new |
| M20 | Never use an outer finger as the sense or matched unit: it differs by up to 10 % | Edge effects | H §13.2.2 · H13:580 | H | G: sense unit not at the row end · set | new |
| M21 | Equal V_DS (CLM) and equal stress over time (HCI drifts up to tens of mV; NBTI on PMOS inputs at unequal V_GS). Cascode the pair | Systematic offset and aging | H §13.2.3 · H13:598-616; H05:139,156 | B | OP · op | new |
| M22 | A shared well for same-body matched PMOS, with equal well-edge distance | WPE plus area | LF row 47; H r19 | C | G | new |
| M23 | S/D fully contacted along W, symmetric (cuts at minimum pitch). The gate is contacted at both ends for wide or RF fingers (R_g one-sided /3, two-sided /12) | R_S degenerates gm: ΔI/I ≈ −gm·ΔR_S | LF row 10–11; H06:285 | B | G: cut count per S/D region; X · op | new |
| M24 | Diagonal (45°) PMOS only for EXC under heavy package stress, never with directional implants | Piezoresistance | H r24 · H13:643 | — | PKG | out of scope (SKY130: no 45° gates) |

### 1.2 Matched-set pattern (CC, moments, dispersion; Hastings Table 8.4/13.2 and papers)

| ID | Constraint (numbers) | Why | Source | Tier | Check · inputs | Status |
|---|---|---|---|---|---|---|
| A1 | Coincidence: weighted centroids equal, x_COG(A) = x_COG(B), on electrical units, not bounding boxes | Cancels linear gradients | H Table 8.4 r1 · H08:492; Balasa eq.3.15 B1:887; NB:557 | H (EXC), B | G: moments order 1 · set | Sec✓ in the solver (`examples/real_common.py:30` `centroid=True`); Sec(ex) `moments_check` (`real_common.py:252`); Phi `Ph/matching/moments.rs` |
| A2 | Symmetry about both axes, i.e. moments equal up to order n (x², xy, y² for n = 2). Point symmetry cancels odd orders (self-symmetric) or even orders (A reflects B). ABBA leaves Δx² = 2·pitch² | Nonlinear gradients | H Table 8.4 r2; Dai eqs.3-6 · CC:289,315; NB:566 | B | G: `moments_check(order=n)` · set | Sec(ex) higher-moment cases; Phi `cancelled_order` is report only |
| A3 | Dispersion: many small CC subarrays. The quadratic residue grows with subarray size². Correlation metric ρ_ab = ρ_u^{D/L_c} | Short correlation length | H Table 8.4 r3 · H13:661; Karmokar eqs.12-16 · CC:113-116 | C | G: subarray count, or dispersion score | new |
| A4 | Do not use CC when parasitics dominate. A StrongARM with 1.6–6.1 µm devices is best clustered; DP 80 / CM 40 units are best as 4-row CC | Routing R and C beats gradient | Karmokar §V-B · CC:162-164 | C | X | new (policy note) |
| A5 | Odd unit counts cannot be fully CC. Put the odd unit at the centre (C0, C1 diagonal) or pair it with a dummy | Parity | DACP §IV · CC:217 | H | G: solver gives `Infeasible` | Sec✓ (`matching-impossible-singletons`) |
| A6 | The Nth-order pattern P_n = P_{n−1} + rot180 needs 2^n units per device. Every order doubles contacts and vias | Routing cost vs order | Dai §III–IV · CC:260-263, nth-order.html:43 | C | G | Phi generator only (`Ph/matching/pattern.rs`) |
| A7 | Pelgrom budget σ²(ΔP) = A²/(WL) + S²D², with A a **pair** constant. Gradient cap D ≤ η·A/(S·√WL); η = 0.3 costs +4.4 % σ. SKY130 deck: A_VT 9.5 mV·µm, S proxy 1.63 µV/µm, so D* = 0.58 mm at 100 µm² *[derived]* | Random + gradient | Pelgrom eq.1 · MM:47,172,194; NB:530 | B | G (centroid distance) + proc · set | Phi `Ph/matching/mismatch.rs`, `Ph/placement/matched_set.rs`; new in Sec |
| A8 | Long-distance mismatch grows as L (MOS) or W (resistor) shrinks: 0.35 µm nMOS at L = 0.35 gives 9.8 mV/mm. Narrow poly perpendicular to the wafer flat is dominant | Short-L gradients | Schaper'01 Table II · MM:115-117 | B | as A7, with S(L) | new |
| A9 | Mismatch is bias-dependent: σV_GS = σI_D/gm. The bare A/√WL is "physically incorrect" for wide/short and narrow/long devices | Model accuracy | Drennan eqs.4-6 · MM:70-80 | — | OP/X | new (reporting) |

### 1.3 Resistors (Hastings §8.3.1, R1–R25)

| ID | Constraint (numbers) | Why | Source | Tier | Check · inputs | Status |
|---|---|---|---|---|---|---|
| R1 | Same material, same width, equal-length straight segments, one orientation (even for non-adjacent members) | Width bias, piezoresistance | H §8.3.1 R1, R2, R5, R6 · H08:681,258,267,321 | H | G: one unit template, one axis · set | Sec(ex) resistor cases |
| R2 | Width floor 150/200/400 % of minimum; length floor 3×/5×/10× minimum (MIN/MOD/EXC). EXC poly path ≥ 200 µm | Random error ∝ 1/W; head share | H R4, R10 · H08:546; `Ph/matching/class.rs:108-109` | H by class | G: segment W, L · set, proc | new |
| R3 | CC/interdigitated (ABBA ≻ ABAB ≻ AABB). Mandatory even at MOD when die > 15 mm², P > 250 mW, or within 250 µm of an edge or heat source | Gradients | H R7, R8 · H08:600,573 | B | G: A1/A2 on bodies · set | Sec(ex) `examples/resistors/real.py:191,238` |
| R4 | Dummies: MOD one full-width per end; EXC spanning 5–10 µm (≥ 10 µm in §8.2.3); body extension ≥ 3×/5× width; pitch = active pitch | Etch microloading reaches ≥ 10 µm (2 % on 1 µm R) | H R9, §8.2.3 · H08:294,82 | H | G: same-width neighbour at pitch on both ends · set | new |
| R5 | Even segment count with alternating current direction (Σ dir = 0). 1 °C × 100 µV/°C = 0.4 % | Thermoelectric EMF | H R11 · H08:582 | H at MOD+ | G: signed direction per series string · nets | new |
| R6 | Interconnect R scales with the ratio, with Kelvin taps at EXC. A 100 µm × 0.5 µm jumper at 50 mΩ/□ is 1 % of 1 kΩ | Jumper and via R not ratiometric | H R23 · H08:357 | B | G+R: R_route(a)/R_route(b) = ratio · nets, proc | new |
| R7 | No unconnected leads over bodies (MOD). EXC: a met2 plate ≥ 10 µm beyond the body, no met1 under it. Metal over poly gives up to 10 % | Hydrogen, modulation, coupling | H R20, R21, §8.2.6 · H08:420,429,101 | H | G: foreign metal ∩ body = ∅ · set, nets | new |
| R8 | ≥ 5 µm from moat edges; foreign diffusions ≥ 150 % of minimum spacing; poly R spaced from poly-poly caps | Underlayer and topography | H R17, R24, R25 · H08:393,339,330 | B | G | new |
| R9 | Power density at EXC ≤ 1–2 µW/µm²; deposited-R self-heating ΔT ≈ 5 °C design target | Self-heating TC error | H R22 · H08:672; H05:77 | B | G+I: I²R/area · I | new |
| R10 | Serpentines only at MIN (each 90° bend adds W/2) | Geometry-induced error | H R16 · H08:591, H12:489 | H at MOD+ | G | new |

### 1.4 Capacitors (Hastings §8.3.2, C1–C13; DAC papers)

| ID | Constraint (numbers) | Why | Source | Tier | Check · inputs | Status |
|---|---|---|---|---|---|---|
| C1 | Unit arrays with equal area/perimeter. EXC uses squares, MOD rectangles up to 2–3:1; optimum 20–50 µm squares. A non-integer unit keeps the unit's A/P | Edge bias, periphery | H C1–C4 · H08:276,690; DACP eqs.40-45 CC:467 | H | G: unit size; A/P of the odd unit · set | Sec(ex) `same-area-different-perimeter` |
| C2 | Dummy ring on all four sides at active pitch, both plates tied. Unshielded fringing reaches 10–30 µm | Fringe and etch environment | H C7 · H08:303; CC:476 | H | G: border complete · set | Sec(ex) `examples/matching/real.py:111` (MOS); new for MIM |
| C3 | Bottom plate to the low-Z node, or an n-well shield under it. Top plate to the sensitive node | Bottom-plate parasitic, substrate noise | H C6 · H08:402; Charbon §7.4.1 SUB:111 | H | G+nets: plate role per terminal · nets | new |
| C4 | Equal lead C per unit. ≈ 0.13 fF/µm, so 100 µm = 1.3 % of 1 pF. Lead spacing ≥ 2 µm or 2–3× ILD. All leads cross a given metal, or none do | Lead C adds to the ratio | H C10 · H08:375; `Ph/routing/plate_ratio.rs` | B | G/X: lead length·C per unit · stack C | Phi `plate_ratio.rs`; new in Sec |
| C5 | Top- and bottom-plate wires never overlap (C_TB gives code-dependent INL). Top plate as an MST. Keep MSB vias low (MSB sets f3dB) | DAC linearity and speed | DACP §IV-B · CC:224,228,220 | H | G: region overlap top∩bottom = ∅ · nets | new |
| C6 | Shield: all MOD/EXC, 3–5 µm overhang, to analog ground; noisy lines ≥ 3–4 µm clear. Nothing routed beneath accurate caps | Fringe fields | H C5, C8 · H08:384,393 | B | G · nets, cls | Sec(ex) `shielded-capacitor` |
| C7 | Under an oxide gradient (γ = 100 ppm), a spiral 10-bit array gives 4.93/2.56 LSB vs 0.06/0.34 for chessboard. Dispersion beats compactness for caps | t0/t nonlinearity | DACP Table III · CC:241,346 | C | G: Msys from a gradient sweep | Phi `Ph/matching/dac.rs` |

### 1.5 Bipolar and diodes (Hastings §10.3.1, §11)

| ID | Constraint (numbers) | Why | Source | Tier | Check · inputs | Status |
|---|---|---|---|---|---|---|
| Q1 | Identical unit emitters. Ratio by count, even 4:1–16:1. 8:1 as a 3×3 eight-around-one; unit centred; dummy ring | Periphery; CC is mandatory at MOD/EXC | H §10.3.1 r1–r6 · H09:439-538 | H | G: A1 on emitters · set | Sec(ex) `bjt-emitter-ratio` |
| Q2 | Away from heat: ≥ 250 µm from ≥ 250 mW (MIN). V_BE TC −2 mV/°C, so ±1 mV ↔ ±0.5 °C | Thermal | H r7 · H09:547,556 | B | G+P (T1) | new |
| Q3 | Equal V_CE (cascode at MOD/EXC); below high injection; reverse V_EB ≤ ~50 % V_EBO | Early effect, beta degradation | H r13–r17 · H09:619-637 | B | OP | new |
| Q4 | Diodes: never match across types; matched arrays within a few hundred µm, cross-coupled | I_S geometry | H §11.3 · H09:790,799 | H | G | new |

### 1.6 Thermal, stress, die placement

| ID | Constraint (numbers) | Why | Source | Tier | Check · inputs | Status |
|---|---|---|---|---|---|---|
| T1 | Separate matched sets from power devices by ≥ 1 µm per mW (½–¼ usually enough at MOD). EXC needs large separation even from 250 mW. Switching power is P = I·V·t_s·f_s | ΔP = α·d_CC·∇T | H r14 (p.714 verified) · H13:742; H08:600 | B+C | G: edge gap ≥ P(mW)·1 µm · P, set | Sec(ex) `examples/isolation/real.py:395` (≥ 10 µm); Phi `Ph/placement/heat.rs` |
| T2 | Matched pairs on an isotherm: symmetric about the heat source's axis, with the heat source on the pair's symmetry axis | Gradients cancel by symmetry | H §13.2.5, §10.2.3; Lampaert §2.8 LA:519 | C | G: Δdistance to source · P | Sec(ex) `isolation/real.py:396`; Phi `Ph/base/thermal.rs` (field) |
| T3 | Die zones. MIN: not in corners, ≥ 50–100 µm from edges. MOD: inset 100–250 µm. EXC: interior on a die axis. Corner exclusion ≥ 5 % of the long side | Package stress | H r13, r15 (p.714) · H13:733; H15:337 | — | PKG: export a centroid hint | out of block scope |
| T4 | Stretch every member alike; no thick metal edge or BOAC over matched devices | Stress identity | H §14.3.2, §15.3.3 · H14:765, H15:346 | H | G | new |

### 1.7 Routing: symmetry, parasitics, coupling, shielding, common nodes

| ID | Constraint (numbers) | Why | Source | Tier | Check · inputs | Status |
|---|---|---|---|---|---|---|
| W1 | Symmetric placement. Pair: x_a + x_b = 2·axis, y_a = y_b. Self-symmetric device on the axis. Mirror vs Perfect (Perfect under tilted implants) | Matched parasitics | Balasa §1.1.4 · B1:338-354; Lampaert §4.2 LA:758 | H+C | G/solver affine rows · set | Sec✓ (affine relations; atlas `symmetry`); Phi `Ph/placement/symmetry.rs` |
| W2 | Symmetry island: group members connected by shared edges | Common well, less coupling | Balasa Def.2.1 · B1:659 | B+C | G: components of the abutment graph | Phi `Ph/placement/island.rs`; new in Sec |
| W3 | Differential nets mirrored: equal per-layer length, area and via count; \|R_p−R_n\| ≤ ΔR, \|C_p−C_n\| ≤ ΔC; equal aggressor coupling Σ\|C(p,a)−C(n,a)\|·S_a ≤ budget | Offset, CMRR | Lampaert §5.7.3 LA:984; PDS SV:344; PARSY B2:735 | B | G: `signature`; R/C from the stack · nets, proc | Sec✓ `python/rla/check.py:53` (geometry only), `route.mirror` (`route.py:477`); Phi `Ph/routing/differential.rs` (R, C, coupling) |
| W4 | Common-node R per member (star/Kelvin). A mirror gives ΔI/I ≈ gm·ΔR_S; 100 µA, gm 1 mS, ΔR 10 Ω → 1 %. Star rule: return to one point; 10 □ × 30 mΩ/□ × 1 mA = 0.3 mV. A common-node IR drop looks like a gradient (8.3 mV/mm) | Shared-impedance offset | H §15.4.4 · H15:526,535; LF row 41; Schaper MM:113; NB:800 | B | G: branches meet at the root (`star_only`); R(root→terminal) per member from sheet R · nets, op | Sec✓ `check.py:47` topology only; Phi `Ph/routing/common_node.rs` (ΔR) |
| W5 | Kelvin: sense joins at the device terminal and carries no force current; sense-lead R matched | IR drop in the sense path | H §15.4.4, §6.5.6 · H15:535, H06:166 | H | G/connect: force and sense share no metal | Sec(ex) `examples/resistors/real.py:317` |
| W6 | Crosstalk ΔV ≈ C_c/(C_v+C_c)·ΔV_a, or C·R·dV/dt (10 fF × 100 kΩ × 1 GV/s = 1 V). A M1×M2 crossing is 0.05 fF/µm². Sum over every aggressor | Victim noise | H §15.4.4 · H15:490; NB:782; `Ph/routing/coupling.rs` | B | G: lateral + crossing overlap C per victim · cls, proc | Phi `crosstalk.rs`, `coupling.rs`; new in Sec |
| W7 | Noisy never above, below or beside sensitive; cross at right angles; no switching digital over analog, matched devices, caps or high-sheet resistors | Coupling, hydrogenation | H §15.4.4, §14.3.2 · H15:499, H14:747 | H | G: noisy-class metal ∩ (sensitive metal ⊕ d) and ∩ device footprints = ∅ · cls | new |
| W8 | Shield: space first, shield last; reference tied to the victim's quiet ground, 2–3 µm past a crossing | Contain fringe fields | H §15.4.4 · H15:517; Balasa §4.4.3 B2:627 | B | G: `shield_cover` · nets | Sec✓ `check.py:58`; Phi `Ph/routing/shield.rs` |
| W9 | Per-net parasitic budgets come from sensitivities: ΔP_j = Σ S·x ≤ layout margin. Coupled budgets, never boxed per net; routing reserve 20 % at placement | Performance-driven | Lampaert eqs.2.1-2.13, §4 · LA:262,281,888; NB:476 | B | X/G: C per net · S | Phi `Ph/routing/parasitic.rs`, `performance.rs`, `Ph/placement/perf.rs`; new in Sec |
| W10 | Separate analog and digital supply returns, no shared segment; ESD pad-to-pad metal ≤ 2 Ω | Common-impedance coupling | LF row 54; H §14.4.3 · H14:949 | H | G/connect on supply nets · cls | new |
| W11 | Redundant cuts (≥ 2) at every layer change of critical nets, the same count per side; via arrays in straight runs; 135° bends | Via R variability, EM | H R23, §15.4.1/4 · H15:400,580 | B | G: cut count per transition · nets | new |

### 1.8 Substrate, isolation, latch-up

| ID | Constraint (numbers) | Why | Source | Tier | Check · inputs | Status |
|---|---|---|---|---|---|---|
| S1 | Aggressor–victim separation. In bulk (SKY130) the gain keeps growing with distance (≈ −67 → −80 dB over 400 µm at 100 MHz). On epi it saturates at ~4× t_epi | Resistive substrate | Charbon §8.2 · SUB:120-121; `PhA/emit.rs:58` | B+C | G: edge gap · cls | Sec(ex) `isolation/real.py` (`thermal-isolation`); Phi `Ph/placement/isolation.rs` |
| S2 | Put the injector on the receiver's symmetry axis (common mode). A 5 % C_sub mismatch costs 40 dB | Differential rejection | Charbon §8.3.1 · SUB:123-124 | C | G: \|d(a,g)−d(b,g)\| · cls | Phi `SubstrateBalance` (C); new in Sec |
| S3 | Guard rings: ring the injector first, at minimum width with a very good ground. Use a dedicated quiet return, never shared with the signal ground or ESD. Dual rings on separate pins (−130 dB vs −62) | Ring bounce re-injects | Charbon §8.5-8.6 · SUB:128-132; H §14 · H14:484,493 | H (role), B (R) | G: `ring_checks` (closed, one net); net ≠ signal ground · nets, cls | Sec(ex) `examples/real_common.py:266`; Phi `Ph/cell.rs` `GuardRingRequirement` |
| S4 | Latch-up: taps within 15 µm of every diffusion (SKY130 LU.2/LU.3); backgate contacts 25–250 µm. ECGR around injectors (pin-connected diffusions, < ~50 kΩ) | Parasitic SCR | H §12.2.9, §14.2 · H12:561, H14:396,664 | H | DRC(full) | Sec✓ via `drc(full)` (`examples/isolation` `substrate-tap-coverage`) |
| S5 | Every n-well AC-grounded locally to a quiet supply; a deep n-well tub for sensitive blocks | A floating well injects | Charbon Ch.2 · SUB:65; H §14.2.5 · H14:511 | H | G/connect: every nwell has a tap on a supply net | DRC `nwell.4` (full) partly; new for "quiet" |
| S6 | Merge legality: sensitive with sensitive and noisy with insensitive are fine; noisy with sensitive in one tank is forbidden | Shared-region injection | H §14.1 · H14:520 | H | G: well/ring membership vs cls | new |

### 1.9 Reliability: EM, IR, antenna, ESD, dielectric

| ID | Constraint (numbers) | Why | Source | Tier | Check · inputs | Status |
|---|---|---|---|---|---|---|
| E1 | DC EM per segment: w ≥ I/(J·t). Hastings J_max 5·10⁵ A/cm² at 105 °C (50 mA on 1 µm → 10 µm). Lienig: w_nom = max(i_eq/j_eq, i_peak/j_peak)/h; Cu loses > 50 % of its limit per +10 K | Black: MTF = A·j^−n·e^{Ea/kT} | H §5.1.3, §15.4.4 · H05:92, H15:571; Lienig eqs.2.1, 3.21 · EM:79,241 | H | G: width per net/layer at floor · I, proc | Sec✓ `check.py:110` `em_width` (net-level); Phi `Ph/routing/em.rs` (per segment, KCL `current.rs`) |
| E2 | Via arrays: n ≥ ⌈I/I_cut⌉, only front-row faces conduct, and redundancy (yield) is not the same as an array (J). Current crowding: no 90° bends | Via depletion | Lienig §4.6 · EM:243,333,348; H05:93 | H | G: cuts per transition vs current · I | Phi `em.rs` (front row); new in Sec |
| E3 | RMS/Joule and peak limits per net class (DC/<10 kHz vs AC); Blech immortality (jL)_B ≈ 1200 A/cm in Hastings, 375–3700 A/cm for Cu | AC heals; short segments immortal | Lienig §3.3, §4.3 · EM:198,285,357; H05:89 | B | G+I(rms) | new (Phi DC only) |
| E4 | In-cell EM: one licon per S/D carries the whole finger current; li has no SKY130 EM limit | Crowding | LF row 64 | B | G: I_finger/n_cuts · I | new |
| E5 | IR drop on current-carrying nets within budget (LGS eq.2.33) | Bias shift | `Ph/routing/ir.rs` | B | G+R · I, proc | Phi only; new in Sec |
| E6 | Antenna. Typical limits: poly perimeter ≤ 100 µm⁻¹, areal ≤ 500. Repair by a jumper next to the gate or a diode; ≤ 3.3 V processes need both diode types | Plasma charging | H §5.1.6 · H05:112-117 | H | ANT | Sec✓ `real_common.antenna`, cases `antenna-layer-jump`, `antenna-diode`; Phi `Ph/routing/antenna.rs` |
| E7 | ESD: one primary device per pin; ≤ 2 Ω metal pad-to-pad (2 kV HBM ≈ 1.3 A); adiabatic area A = √(ρτI²/(2C_VΔT)); 45° chamfers | Strike path IR | H §14.4 · H14:805,949,969,982 | H | G+R; PKG | Sec(ex) `esd-keepout`; Phi `EsdWidth` (`em.rs:90`) |
| E8 | Fill and density windows without touching matched nodes (M17) | CMP | H r18 · H13:769 | H | DEN | Sec✓ `real_common.density` |
| E9 | HV spacing by ΔV between leads; voltage-domain well spacing | Dielectric breakdown | H §15.4.4 · H15:553 | H | DRC (hv rules) | Sec✓ (`voltage-domain-spacing`) |

### 1.10 Constraint identification (what produces the rows)

| ID | Rule | Source | Status |
|---|---|---|---|
| I1 | Building-block library. Diff pair and simple mirror give T1–T2 matching; cascode mirrors add T3–T4 plus proximity T1–T3, T2–T4. Propagate symmetry along drain nets with equal (type, W, L, role) | Graeb §3.2.2 · B1:972,984 | Phi `PhA/` catalog; new in Sec (user-declared today) |
| I2 | Priority M_sym ≻ M_block ≻ P_block ≻ Sym ≻ P_net. Pre-flight over-constraint checks: a device in two symmetry groups; prox max < isolation min; a positive cycle | Balasa eq.3.19 · B1:944; Graeb ch.7 B2:969 | Phi `Ph/intent.rs` `ReqType`; Sec has `infeasible` with source lines |
| I3 | Orientation Φ from the sign of the op-point I_D (D/S roles) | CI:310 | new |

## 2. Where Secular stands

- **Covered by tools:** DRC and LVS run through `rla.verify.check`, antenna and density with the kit's scripts. Latch-up taps (`drc(full)`) and shorts/opens/floating gates (`rla.connect`) are covered.
- **Reusable geometric checks:** spacing, width, enclosure, `star_only`, `signature`, `shield_cover`, `em_width`. The solver handles centroid equality and affine symmetry.
- **The gap:** most §13.3 rules exist only as one-off predicates in `examples/*/real.py`. That covers LOD (M11), WPE (M13), orientation (M6), dummies (M10), thermal (T1), proximity (M7) and Kelvin (W5). No reusable `rla.check` kind takes a matched set and its class.
- **Nothing anywhere** checks metal over gate (M16), contacts on gate (M15), foreign-poly halo (M19), compactness (M8), resistor dummies and current direction (R4, R5), plate roles (C3, C5), noisy-over-sensitive keep-out (W7) or common-node ΔR (W4).

## 3. Priorities (impact on real analog performance × checkable in Secular now)

Rank, constraint, why it ranks here, and what checking it needs:

1. **Matched-set environment signature: M16, M11, M13, M6, M10, M15, M19, M18.**
   - Why: these are the largest systematic terms the layout alone decides. Metal over gate is up to 20 %. LOD is ≥ 10 mV and live in SKY130 simulation. WPE is 5–25 %. Orientation is several %.
   - Needs: rows, `region` and `connect` only. All are hard or budget by class, and the per-example predicates already exist to port.
2. **Moments as a check: A1, A2, M8, M9.**
   - Why: CC is the core matching claim. Today `moments_check` lives in `examples/real_common.py:252`.
   - Needs: move it into `rla.check`, add order-n and the subarray aspect test.
3. **Common-node and differential R: W4, W3, R6.**
   - Why: ΔR = 10 Ω gives 1 % at gm 1 mS, and the solver happily draws an unbalanced star.
   - Needs: SKY130 sheet R per layer (li 12.8, met1 0.125 Ω/□), via R and a tree walk. `signature` and `star_only` already find the shapes.
4. **Noisy/sensitive keep-out and coupling: W7, W6, S1, S2, C3, C5.**
   - Why: needs only net classes (`Facts.classes` exists) plus geometry. Crossing C is area × a per-layer C.
5. **EM per segment and via: E1, E2, E4.**
   - Why: `em_width` is net-level today. Per-segment current needs a KCL tree; Philis `Ph/routing/current.rs` is the reference.
6. **Thermal separation: T1, T2.** Add `power` to `Facts`; then it is a one-line edge-gap check (1 µm/mW).
7. **Mismatch ledger: A7, M2, M3.** Needs A_VT from SpiceRack and a class. S_VT is missing for SKY130, so the gradient term reports `unknown`.
8. **Op-point lints: M4, M21, Q3.** These need a schematic simulation. They come last because they are not layout geometry.

**Smallest first slice.** Add `rla.check.matched(units, cls="MOD")`. The kernel is Python over `rows_of(cell)` plus `rla.region`, with no Zig change. It returns one row per unit and the usual `satisfied` / `violated` / `unknown` status.

Inputs:
- `units`: `{label: [instance names]}`, as `unit_array` already returns.
- The gate of each unit is `poly ∩ diff` from the rows.

It computes and checks four things:
- **(a) M16, metal over gate.** `area(met_k ∩ gate)` per unit and layer must be 0 for MOD/EXC, and equal across the set for MIN.
- **(b) M11, LOD.** SA and SB per finger come from the diff extent along the channel. Require equal (SA, SB) multisets per label.
- **(c) M13, WPE.** Take the minimum distance from each gate to any `nwell` edge, foreign wells included. Require it ≥ the class floor (2/3/5 µm) and equal across labels.
- **(d) M15, contact on gate.** `licon ∩ gate = ∅`.

Missing layers or nets give `unknown`. Class floors live in one table, copied from `Ph/matching/class.rs:99-102`.

Oracles:
- the existing `lod-stress-match` and `well-proximity-match` real cases (positive);
- a new counterexample: met1 across one unit of `common-centroid-1d`, which must fail (a).

Skipped in this slice:
- Φ/orientation (M6): needs S/D roles from nets. Add it next, since the `symmetry-conflicts-orientation` predicate exists.
- Dummies (M10), poly halo (M19) and gate extension (M18): add them in slice 2 with the same signature table.
