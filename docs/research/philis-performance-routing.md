# Philis performance-driven routing, and how to bring it to Secular

Question: Philis 2.0 "had a way of knowing whether the routes between two nodes were good, and it
involved simulation". Where does it come from, how exactly does it work, and how should Secular
(rla + SpiceRack + verify) do the same, also judging whether the user's PEX is any good?

Paths: `P/` = `EDA-Tools/Layout/Philis2_0`, `S/` = this repo,
`SR/` = `../SpiceRack`. `kan/` = `P/crates/kernel/analog/src`, `ann/` = `P/crates/frontend/annotator/src`.

## 0. Short answer

- The mechanism is the **shared performance budget** (`PerformanceBudget`, `kan/routing/performance.rs`).
  One row per spec bound: `used = Σ_i w_i·C_i ≤ limit`, with `w_i = sign·(∂f/∂C_i)/margin`. The
  sensitivities `∂f/∂C_i` come from simulating the schematic with a perturbation capacitor on each
  net (`performance.rs:15-28`). So routes are "good" when their parasitics, weighted by how much each
  net's parasitics move a spec, fit inside that spec's margin. Post-layout simulation stays the final
  judge, and the row is only the router's cheap linear guide to it (`performance.rs:26-28`).
- **It is not from Hastings.** It is Lampaert, Gielen and Sansen, *Analog Layout Generation for
  Performance and Manufacturability* (LAYLA): margins from eqs 2.1–2.7, the linear model in eqs
  2.12–2.13, sensitivity methods in §2.4.2, the penalty in eqs 4.9–4.12 and the router cost in eqs
  5.9–5.11. Graeb's *Analog Design Centering and Sizing* supplies the yield reserve, the
  do-not-worsen row and the finite-difference step. The Balasa/Graeb survey supplies "do not credit
  helpful terms". The handbook files this as constraint NET-04 and grounds it in Lampaert records
  O01–O03 only (`P/docs/ref/Notes/theory-provenance.json`, ids NET-04, O01, O02, O03).
- Hastings contributes the *pair mechanisms* the other route rules check, without simulation: star
  and Kelvin returns (§15.4.4, verified on PDF p. 818), the common-node ΔR·I offset
  (`kan/routing/common_node.rs:19-24`) and matching leads by extracted capacitance
  (`P/docs/ref/Notes/hastings.html`, capacitor-lead row). His only simulation advice is "resimulate
  after extraction" (H12-24; H13 on-resistance procedure, `P/docs/ref/textbooks/ref-hastings-13-…md:65`).
- **In Philis 2.0 the simulator half is not present.** The ngspice finite-difference producer was
  Philis 1.0's `frontend/library/src/perf.rs`, which exists only as citations in the notes (§2). In
  2.0 the data model, the scoring and the row builder are present, but no sensitivities are fed in,
  and no `PerformanceBudget` row is pushed into the router's `Requirements`.

## 1. What decides "this route between A and B is good"

Status vocabulary: `satisfied`, `violated` or `unknown`. Unknown is never a pass (`rule.rs` `known`;
the `codebase-constraints.md` §0 summary). The tiers are the objective `lex-min(V, Θ, PEX)`: hard
rows count violations, budget rows sum the normalised residual `(spent−budget)/budget` (priced by
augmented-Lagrangian λ/ρ in `gp::Prices`), cost rows feed the objective (`kan/base/report.rs:14-41`,
`kan/requirements.rs:10-30`, `P/crates/backend/placement/src/gp/mod.rs:49-59`).

| Rule (file) | Quantity per net or pair | Threshold, and where it comes from | Tier |
|---|---|---|---|
| `PerformanceBudget` (`routing/performance.rs:15-129`) | `Σ w_i·C_i` (ground C) | `limit` 1 (headroom) or 0 (do-not-worsen); residual `(used−limit)⁺` | budget, repair `Budget` |
| same row: `r_nets`, `diff_pairs`, `coupling` fields (`:47-56`) | series R; `\|C_a−C_b\|`; `C_ab` | weights 1/Ω and 1/aF; a row carrying any of these reads **unknown** until measured (`:94-98`) | budget |
| `PlacePerf` (`placement/perf.rs:21-129`) | the same row, with C estimated as rectilinear MST × aF/nm | placement may spend `1−RESERVE` = 80 % (LAMP-34 idea; the 0.2 is Philis policy) | budget |
| `ParasiticBudget` (`routing/parasitic.rs:217-299`) | ground C = Σ_layer area·areacap + perimeter·fringe of the union (`stack.rs:104-124`); falls back to drawn length | `max_c_af` from class × gate load: Sensitive, Bias and Reference 1×, Signal 2× (`ann/classify.rs:65-73`); margin 35/30/25/20 % by class (`ann/policy.rs:69`) | budget |
| `Differential` (`routing/differential.rs:17-160`) | worst of: ΔC ground, Δ terminal R (star model, sorted), Δ via count per cut, weighted coupling skew, each in % of the pair mean | 5 % (`diff_pct10 = 50`, `ann/policy.rs:73`; `ann/extract.rs:110`) | budget, repair `Mirror` |
| `CommonNode` (`routing/common_node.rs:19-58`, `:135-165`) | max−min of the groups' routed R from the feeds; star branches meet only in the root halo | `max_delta_ohm = η·σ_rand/I`; ≤ 0 = unknown (Hastings mechanism) | budget, repair `Balance` |
| `CouplingBudget` (`routing/coupling.rs:25-64`) | Σ over aggressors of `ε·t·run/gap` (screened) + crossing area | class × load; own shield excluded | budget |
| `CrosstalkExclusion` (`routing/crosstalk.rs:13-25`) | least same-layer gap | `route_space × [8,7,3,1][class]` | budget |
| `IrDrop` (`routing/ir.rs:13-38`; budget in `ann/ir.rs:24-42`) | Σ I·R along the tree from `net_flow` (KCL, `current.rs:25-41`) | `ΔV = 0.1·(V_DS−V_DSsat)` of the fed device, else `0.01·V_supply` | budget |
| `Electromigration` (`routing/em.rs:45-83`) | per-segment I vs `w ≥ I/J`, per via `n ≥ ⌈I/I_cut⌉` | deck limits, derated; unknown without currents | **hard** |

Formulas behind the budget row:
- **Margins** (`ann/allocate.rs:36-49`): floor `m = (P_proc,min or f0) − lo − β·σ_f`, ceiling
  `m = hi − (P_proc,max or f0) − β·σ_f`, β = 3 (Lampaert eqs 2.6–2.7, LAMP-01; Graeb eqs 177/179,
  GRAEB-16).
- **Weights** (`ann/budget.rs:39-67`):
  - `w = sign·d/m`, where `sign` is −1 for a floor and +1 for a ceiling;
  - helpful terms (`w ≤ 0`) are dropped unless `credit_helpful` is set (BAL2-16);
  - `m ≤ 0` gives a do-not-worsen row (`limit 0`, scale `|bound|`, GRAEB-11) plus a
    `no_layout_margin` diagnostic.
- **R/C class of a net**: R-, C- or RC-sensitive when 100 µm of minimum wire spends ≥ 5 % of some
  margin (`budget.rs:22-30`; `rc_ref_len_um = 100` and `rc_share = 0.05` are Philis policy).
- **Lampaert's full router cost**: `ΔP_j = S_C·C + S_R·R + Σ ½·S_Cki·C_ki` (eq 5.10, LAMP-39).
  Philis 2.0 scores only the ground-C part (`performance.rs:78-81`).

Why one shared row beats per-net caps (Lampaert §2.3.3; `P/docs/ref/Notes/topic-performance-budgets.html`):
- In the handbook's example, PM ≥ 60° with a worst baseline of 66° gives the shared constraint
  `0.02·C_A + 0.05·C_B ≤ 6`.
- A 50/50 split into caps (`C_A ≤ 150`, `C_B ≤ 60`) rejects (200, 20) fF, which spends only 5°.
- Philis's unit test makes the same trade (`performance.rs:140-158`).

## 2. Where simulation enters

| What | Analysis | Extracted | Status |
|---|---|---|---|
| Spec baseline f0 and process range | testbench `.meas` at the schematic; corners or Monte Carlo for `P_proc` (LAMP-01 recipe) | `f0`, `proc`, `sigma_f` (`ann/evidence.rs:76-101`) | 1.0: nominal only, and with both bounds set it dropped the ceiling (`ref-lampaert…md:274-277`). 2.0: input struct only |
| ∂f/∂C per net | perturbation: +10 fF to ground on one net, one run per net in parallel, forward difference | `d_c` (per aF) | 1.0 `library/perf.rs:189-228`, Δ = 10 000 aF, schematic point only (`ref-lampaert…md:323-324`; `ref-surveys…md:405`). Not in 2.0 |
| ∂f/∂R, ∂f/∂C_ab | series R at the driver pin, C between pairs | `d_r`, `d_cc` (`evidence.rs:91-100`) | documented intent (LAMP-03 recipe); row fields exist, `diff_pairs` never filled |
| ∂f/∂V_T per matched set | DC source in series with one gate | `d_vt` → offset allowances (`ann/allocate.rs:1-8`, Lampaert eqs 4.25–4.27) | consumer in 2.0, producer was 1.0 |
| Adjoint or `.sens` | ∂H/∂C_k = −jω·v_k·v̂_k from 2 AC solves | all `d_c` at once | proposal ID-16, accept if within 5 % of FD (`research-constraint-identification.md:505-509, 815-818`) |
| Op-point currents and headroom | `.op` | branch currents for EM, IR, ΔR budgets; `V_DS−V_DSsat` | 2.0 consumes them (`ann/ir.rs`, `verify::Intent`, `P/crates/kernel/verify/src/lib.rs:157-167`), but the engine never gets an op point (`engine/src/route.rs:258`, dead code; `:876-878`, ΔR budget 0) |
| Mismatch coefficients | sky130 Monte Carlo (`benchmarks/characterize_mismatch.py`) | A_VT, A_β | done, offline, into deck data (`kernel/verify/src/pdk_data/sky130.rs:83-101`) |

How 2.0 handles each piece:
- **Sensitivities.** `Evidence.sens` is optional (`ann/evidence.rs:25-27`).
  - `engine::run_in` calls `annotate`, which passes `Evidence::default()`
    (`P/crates/frontend/engine/src/lib.rs:843`; `ann/lib.rs:108-110`).
  - When sensitivities do arrive, only the R/C classes of `budget::rows` are kept. The rows "are the
    library's, which owns the post-layout loop" (`ann/lib.rs:474-487`), and that library is 1.0's.
- **Post-layout judging** is designed but not implemented:
  - The intended loop is extract → simulate → compare predicted against actual → refresh
    sensitivities when outside the domain (handbook ch. 27 `topic-performance-loop.html`; EVD-06).
  - What Philis 2.0 does have at sign-off is GPurify's analytical PEX. Its total C is the scalar
    PEX tier (`verify/src/lib.rs:70-100`).
  - The handbook flags that scalar as blind to *which node* the C sits on (`performance.html` §I–II).
  - Q29 makes equal lead C and path R of a differential pair a sign-off claim on the extracted
    network (`P/docs/DECISIONS.md:448-453`). The gate is still open: sky130 `ota` vout1/vout2
    extract to 4.949 against 4.562 fF (`P/docs/ROADMAP.md:74-80`).
- **Cross-tool PEX** (PERF-16):
  - `benchmarks/signoff_xcheck.py:112-141` runs Magic `ext2spice cthresh 0` and folds substrate and
    `**FLOATING` caps into ground.
  - `:172-198` compares GPurify (unmerged, merged, field-solved) against Magic per net, as
    `|C_field−C_magic|/C_magic`. No threshold is set.

## 3. Design for Secular

Constraints:
- Secular runs its checks through `rla.verify.check`, which hands the GDS to Schemify's checks plugin
  and returns its answer. (This note was written when it planned jobs of its own; `Job` below is that.)
- It has the status `satisfied | violated | unknown`, and `Facts` for currents and classes
  (`S/python/rla/check.py:1-14, 84-98`).
- Its tier rule is in `relative-layout-atlas/docs/plan/11-decisions.md:61`.
- SpiceRack plans simulations as jobs (`SR/python/sprack/jobs.py:18-30, 113-180`;
  `Circuit.job`, `SR/python/sprack/__init__.py:1192-1204`). Its statement kinds include
  `op`, `ac`, `noise`, `sens`, `montecarlo` and `measure` (`__init__.py:497-518`).
- The package has no raw-file reader, so read `.meas` lines from the log.

### (a) PEX: `rla.verify.check(cell, "pex", tool="magic", kit=...)`
- The plugin's Magic extraction has resistance and coupling (`cthresh 0`) and answers with the netlist's path. The
  PDK ships no PEX script, so the Tcl lives in the plugin. What follows is the job this note planned instead.
- **C only:** `extract style <style>`, then `extract do local`, `extract all`, `ext2spice cthresh 0`,
  `ext2spice -o pex.spice`. Philis ran the same in its cross-check (`signoff_xcheck.py:117`).
- **With R** (`r=True`, follow-up): `ext2sim labels on`, `ext2sim`, `extresist tolerance 10`,
  `extresist all`, `ext2spice extresist on`, `ext2spice cthresh 0 rthresh 0`. This is the usual Magic
  flow, but it has not been run here (`magic` is not on PATH outside `nix develop .#check`), so
  pin it with a fixture.
- **Devices-only baseline:** `ext2spice cthresh infinite` (to confirm on the installed Magic). It
  isolates wire parasitics from device-geometry effects (AS/AD/PS/PD); see (b).
- **Style variants** come from the tech file (`~/.volare/sky130A/libs.tech/magic/sky130A.tech:4838`):
  `ngspice()` (µm units, so the testbench needs `scale=1u`: `pdk.scale`,
  `SR/python/sprack/__init__.py:2148-2150`) and the corners `(hrhc)`, `(lrlc)`, `(hrlc)`, `(lrhc)`.
- **`results()` stage "pex":**
  - `{ground: {net: F}, coupling: {(a,b): F}, resist: [(a,b,Ω)], nets, opens}`;
  - substrate, the `**FLOATING` marker and rail nets count as ground;
  - the rails policy is listed, not hidden;
  - `opens`: labels on more than one node of the `.ext`.

### (b) Simulation through SpiceRack (`rla/perf.py`, new)
- A `Spec(metric, meas, lo, hi, sigma=None)` list, and a testbench builder `tb(dut_netlist_text) ->
  sprack.Circuit`. The builder adds sources, `.op`, `.ac` and `.noise` as needed, plus `measure`
  statements, and includes the DUT as text.
- **Three DUT netlists:** S, the schematic (`sprack.Circuit`); D, the layout with devices only (Magic,
  `cthresh infinite`); P, the layout with C (and later R). `f(D)−f(S)` is device-geometry or
  LVS-parameter drift; `f(P)−f(D)` is what the routes cost, the term the route verdict predicts.
- **Running:** `job = c.job("ngspice", wd)`, `sprack.run(job)`, then parse
  `^\s*(\w+)\s*=\s*([-+\d.eE]+)` from `job.outputs["log"]`.
- **Corners:** loop `pdk.corners` (tt, ff, ss, sf, fs, …) for the process range (LAMP-01); σ_f from
  sky130 Monte Carlo (`tt_mm`) later. Cache every run by netlist, models, corner and tool version
  (`sprack.tool_version`; `11-decisions.md:32`).

### (c) Budget derivation (port `ann/allocate.rs::margins` and `ann/budget.rs::rows` as written)
1. Compute `f0` and the corner range on S, then margins per bound, then `limit`, as in §1.
2. Compute `d_c[n]` by forward difference on each candidate non-rail net:
   - add `C(n, 0, Δ)` and `C(n, 0, 2Δ)`;
   - Δ = max(1 fF, 10 % of the net's expected C);
   - if the two slopes differ by > 20 %, halve Δ once (GRAEB-23 recipe);
   - with N nets this costs `2N+1` runs per corner, which is fine for cells of ≤ 20 nets.
3. **Pairs** (follow-up), only for declared pairs: rla `mirror` or `differential` routes, or the
   victim–aggressor `Facts.classes`.
   - `d_cc` for `C(a,b,Δ)`;
   - a differential term `∂f/∂(C_a−C_b)` from perturbing one side only. Philis left this field
     empty (`performance.rs:51-54`).
4. **Rows:** `w = sign·d/m`, drop `w ≤ 0`; a `m ≤ 0` row becomes do-not-worsen.
   - Optional children, cap and length per net: `C_max,n = share_n/w_n` and then length through
     areacap/perimc. These steer `rla.route` and are always re-checked against the parent row
     (`topic-performance-budgets.html` "independent caps").

### (d) Route verdict per row and per pair
- **Row j:** `used_j = Σ_n w_jn·C_n(P)` (wire C: the S and D netlists carry none). Status:
  - `satisfied` when `used ≤ limit`;
  - `violated` otherwise;
  - `unknown` when:
    - a row net is missing from the extraction or is open;
    - the row has R, coupling or differential terms that were not extracted (as
      `performance.rs:94-98`);
    - the sensitivity linearity check failed;
    - the PEX error band (e) straddles `limit`.
- **Tier:** budget, residual `(used−limit)⁺`; report each net's share `w·C / used` (LAMP-35).
- **A–B pair** (matched nets): ΔC, ΔR, Δvias and coupling skew in % of the mean, against the
  sensitivity-derived differential row when one exists; otherwise against Philis's 5 % policy
  default, labelled as policy. The geometric precheck is `rla.check.signature(a, b, max_pct)`
  (`check.py:51-53`).
- **Closing check (the judge):** simulate P.
  - The spec verdict is `lo ≤ f(P) ≤ hi` per corner.
  - Model validity is `|Δf_sim − Σ S·C| ≤ τ·m`, with Δf_sim = f(P)−f(D) and τ = 0.25 as policy.
  - On failure, re-derive the sensitivities around P (EVD-06), so the verdict cannot pass on a
    stale linear model.

### (e) PEX-quality indicators (`verify.pex_quality(cell, pex, pdk, pairs, rows=None)`)
Each indicator returns `plausible | suspect | unknown`, with the offending nets.

1. **Completeness and units.**
   - Every labelled net and no opens.
   - All C > 0.
   - Each coupling pair listed once.
   - A calibration wire (one met1 rect) lands within 10 % of its analytic C. A missing `scale=1u`
     shows up as a ~1e12 error.
2. **Analytic geometry bound.**
   - For C: `C_an = Σ_layer areacap·A + perimc·P` of each net's union, with values read from the
     tech file's `extract` section for the same style. For met1 nominal that is 25.78 aF/µm² and
     40.57 aF/µm (`sky130A.tech:5145-5146`), the very numbers GPurify's test pins
     (`P/crates/kernel/verify/src/lib.rs:606-610`).
   - For R: `R_an = Σ R□·L/W + n_cut·R_cut`; met1 125 mΩ/□ (`sky130A.tech:4949`; `stack.rs:126-141`).
   - Expected: `ground+Σcoupling ≈ C_an` within a band (start at ±30 % and calibrate per PDK on
     fixtures, because Magic's halo and fringe shielding redistribute C), and ground alone ≤ C_an.
3. **Symmetry.**
   - Take each declared mirror pair whose geometry signature matches exactly (`signature(a,b,0)`
     satisfied). Extracted C_a and C_b, and R_a and R_b, must then agree within 1 %.
   - If they do not, split the cause by neighbour, comparing `C_a,k` against `C_b,mirror(k)`:
     - neighbours asymmetric means a real environment finding;
     - neighbours symmetric means the extraction is suspect.
   - This is exactly the Q29/M2 gap Philis still has open.
4. **Corner bracket.** Extract with `(lrlc)` and `(hrhc)`; nominal C and R must lie between them.
   The spread is also the PEX model-uncertainty reserve charged against margins.
5. **Cross-tool comparison.**
   - The installed sky130A ships no KLayout PEX deck: `libs.tech/klayout` has only
     drc/lvs/scripts/tech. Report `unknown`.
   - Follow-up: kpex or another extractor, compared per net like Philis PERF-16.
6. **Sensitivity-weighted error.**
   - `e_j = Σ_n |w_jn|·max(|C_magic−C_an|, corner spread)` per row.
   - If `used_j ± e_j` straddles `limit`, the row is `unknown` ("PEX cannot decide").
   - Nets are ranked by `|w|·error`, so a 50 % error on a numb net is shown as harmless.
7. **Prediction against simulation.** A large closing-check residual with a plausible extraction
   means nonlinearity. With a suspect extraction it implicates the PEX. A large `f(D)−f(S)` points
   at device-parameter extraction (AS/AD/PS/PD) rather than at routes.

### Slices
- **Slice 1** (C only, tt, ngspice):
  - the "pex" parser over `verify.check(cell, "pex", ...)`;
  - `perf.py` with `Spec`, `sensitivities`, `rows` and `verdict`;
  - indicators 1, 2 (C), 3 (C) and 6;
  - tests:
    - a fixture of two mirrored met1 wires plus one detoured, with analytic C by hand;
    - a synthetic row test copied from `performance.rs:140-173` (the shared-margin trade and the
      zero-limit row).
- **Slice 2:** R through extresist, with series-R sensitivity (split the instance terminal from its
  net) and IR/EM currents from `.op` into `check.Facts`.
- **Slice 3:** coupling and differential terms; corners and Monte Carlo σ_f; the corner-bracket
  indicator.
- **Later:**
  - AC adjoint or ngspice `.sens`, accepted only within 5 % of FD (ID-16);
  - a placement-time `budget` relation for rla's solver (MST estimate with a 20 % reserve, as
    `PlacePerf`);
  - Lampaert's routing order F_k (LAMP-42).
- **Skipped:** learned surrogates; the handbook puts sensitivity baselines first (`performance.html` §IV–V).
