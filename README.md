![Secular](icon.png)

# Secular

**Write analog IC layouts as relationships, not coordinates.** `rla` is a Python layout library on a
Zig core. It keeps UC Berkeley Substrate 2's layout model, changed only where it blocked whole classes
of layouts. It ships with 170 real SKY130 example circuits, each checked by the PDK's own Magic DRC
and Netgen LVS, and ASAP7 FinFET device tiles checked by KLayout DRC.

```python
b = cell.rect("b", 0.8*um, 0.8*um, at=a.lr + vec(300*nm, 0), layer="met1")   # 300 nm right of a
cell.require(mid(p.cx, q.cx) == axis.cx)                                      # p, q symmetric about axis
```

## Why

- **Relations survive edits.** Change a width and re-solve: gaps, symmetry and alignment still hold.
  You never type an absolute coordinate.
- **Exact by construction.**
  - Lengths carry units (`600*nm`; a bare `600` is an error).
  - x and y positions can't be mixed.
  - Centres are exact, never silently rounded.
  - Everything stays on the technology's manufacturing grid (5 nm SKY130, 1 nm ASAP7).
- **The upstream model still works.** Substrate 2's eager style (`align`, `transform`, tiling) is
  unchanged. Relations are an extra path, solved exactly by the Zig core.
- **Checked by the PDK's own tools.** `rla.verify` runs Magic DRC and Netgen LVS, with the PDK's decks
  from [LayoutRack](https://github.com/Scouren/LayoutRack) and reference netlists from [SPRack](https://github.com/Scouren/SPRack).

## Quick start

Needs [Nix](https://nixos.org). Drawing needs no PDK. `rla.verify` needs the SKY130 PDK, which
[ciel](https://github.com/fossi-foundation/ciel) (volare's successor) installs, in `$PDK_ROOT` or `~/.volare`, and a [LayoutRack](https://github.com/Scouren/LayoutRack) checkout beside
this one, its extension built (`cd ../LayoutRack && nix develop -c zig build py`).

```sh
nix develop -c zig build py          # build the Zig core into python/rla/_core.abi3.so (Zig 0.18.0-dev.1151)
PYTHONPATH=python python3 -c "import rla; print(rla.nm)"
```

`nix develop .#check` adds Magic, Netgen and KLayout for DRC/LVS.

## Examples

Every snippet below was run against this tree, with `PYTHONPATH=python:../LayoutRack/python`; the comments
show its output.

### Place by anchors

```python
import rla
from rla import nm, um, vec
from rla.sky130 import SKY130

cell = rla.Cell("pair", SKY130)
a = cell.rect("a", 1.2*um, 0.8*um, layer="met1")
b = cell.rect("b", 0.8*um, 0.8*um, at=a.lr + vec(300*nm, 0), layer="met1")
print(b.bbox)                                         # Rect(1500, 0, 2300, 800)

rla.write_svg(cell, "pair.svg")                       # to-scale drawing with legend
open("pair.gds", "wb").write(rla.gds_bytes(rla.flatten(cell), SKY130, "pair"))
```

### Let the solver place things

`.free()` instances are placed by `require` + `solve`. Here two units sit symmetrically about an axis
block, 1 µm apart:

```python
unit = rla.Cell("unit", SKY130); unit.rect("r", 0.6*um, 0.8*um, layer="diff")
axis = rla.Cell("axis", SKY130); axis.rect("r", 0.4*um, 2*um, layer="prBoundary")

top = rla.Cell("top", SKY130)
p, q = top.instance(unit).free(), top.instance(unit).free()
x = top.instance(axis)
top.require(q.left >= p.right + 1*um, p.cy == q.cy, p.bottom == x.bottom,
            rla.mid(p.cx, q.cx) == x.cx)
top.solve()
print(p.bbox, q.bbox)                                 # Rect(-900, 0, -300, 800) Rect(700, 0, 1300, 800)
```

A contradiction raises `rla.Infeasible`, naming the line of your `require`. A centre that would land
between grid points raises `rla.OffGrid`.

### Routes that stay attached

A route is a list of compass legs to positions. Because the legs aim at a free instance's
anchors, the wire follows it when the instance moves:

```python
from rla import E, N

c = rla.Cell("wire", SKY130)
a = c.instance(unit)
b = c.instance(unit).free()
c.require(b.left == a.right + 3*um, b.bottom == a.bottom + 2*um)
c.route("w", at=a.center, legs=[E(b.cx), N(b.cy)], layer="met1", width=200*nm, net="n")
c.solve()
print([r["points"] for r in rla.flatten(c) if r["kind"] == "path"])
# [[[300, 400], [3900, 400], [3900, 2400]]]
```

Templates build on the same legs: `cell.strap`, `mirror`, `shield`, `star`, `htree`, `ring`, `mesh`,
and `rla.meander(...)` for length-matching legs. None of them is a maze router; each one only emits
legs and constraints.

### Real devices

SKY130 device generators live in `rla.sky130`:
- MOS tiles with any gate length, butted taps, half dummies and drain ballast;
- taps and guard rings;
- the poly resistor (straight or serpentine), MIM cap and varactor;
- diodes (incl. pd2nw), deep-n-well NMOS and via stacks;
- PDK cells (BJTs, MOM caps).

```python
from rla.sky130 import NmosTile

nmos = rla.Library(SKY130).layout(NmosTile(w=1*um, l=1*um, nf=2))
print(sorted(nmos.bundle))                            # ['b', 'g', 'sd']  ports, as geometry
```

### ASAP7

`rla.asap7` lays out ASAP7 (the 7 nm predictive FinFET PDK): NMOS/PMOS tiles of `nfin` fins and
`nf` fingers on the fixed 54 nm gate pitch (L = 20 nm, rvt/lvt/slvt), p- and n-taps, and m1-m3
via stacks. It needs no PDK checkout: its rules are literals, each with its DRM rule id.

```python
from rla.asap7 import ASAP7, NmosFin

lib = rla.Library(ASAP7)
nmos = lib.layout(NmosFin(nfin=2, nf=2))
print(len(nmos.bundle.sd), nmos.bundle.g.layer)       # 3 m1  (s/d lines and the gate pad)
```

`examples/asap7/cells.py` builds an inverter and a 2-fin differential pair from these tiles, and
`examples/asap7/ota5t.py` a 5-transistor OTA (common-centroid input pair, PMOS mirror, NMOS tail,
pins INP, INN, IBIAS, OUT, VDD, VSS). Each writes its GDS
(`PYTHONPATH=python python3 examples/asap7/ota5t.py OUTDIR`). All pass the KLayout
deck of [OpenROAD-flow-scripts](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts)
(`flow/platforms/asap7/drc/asap7.lydrc`); `tests/test_asap7.py` runs it when `ASAP7_ROOT` points
at that platform directory, and checks the OTA's nets with `rla.connect` (no shorts, no opens).

### Design rules, layers and decks from LayoutRack

[LayoutRack](https://github.com/Scouren/LayoutRack) reads the PDK's own decks and answers in PDK-neutral terms. It takes
questions by kind and layer *role*, never by foundry rule id. Every answer says which rule it came
from. Run this with `PYTHONPATH=../LayoutRack/python`:

```python
import layoutrack as lr

pdk = lr.pdk("sky130A")                               # found under $PDK_ROOT or ~/.volare
q = pdk.query()

a = q.width("metal1")
print(a.nm, a.rule_id, a.line)                        # 140 met1.1 4424   (sky130A.tech:4424)
print(q.enclose("li", "contact", sides="one").nm)     # 80    li.5
print(q.space("contact", "gate", device="nfet").nm)   # 55    licon.11
print(pdk.layer("met1").gds)                          # (68, 20)
print(pdk.deck("lvs", "netgen"))                      # .../libs.tech/netgen/sky130A_setup.tcl

# The same question, other PDKs:
print(lr.pdk("gf180mcuD").query().width("metal1").nm,   # 230
      lr.pdk("ihp-sg13g2").query().width("metal1").nm)  # 160
```

#### Lay out from those rules, then check with the PDK's deck

A met1 pair at exactly minimum width and space, plus an mcon landing:
- each pad is sized from LayoutRack's width, enclosure and *area* answers;
- the layout is drawn with `rla`;
- it is checked by LayoutRack's own Magic DRC run, using the PDK's deck.

Run inside `nix develop .#check` with `PYTHONPATH=python:../LayoutRack/python`:

```python
import math
import layoutrack as lr
from layoutrack import runs
import rla
from rla import nm, um, vec
from rla.sky130 import SKY130

pdk = lr.pdk("sky130A")
q = pdk.query()

def pad(role, cut, enc=0):
    """Smallest on-grid square holding `cut` with `enc` per side that meets the role's area rule."""
    side = max(cut + 2 * enc, math.isqrt(q.area(role).nm - 1) + 1)
    return -(-side // pdk.grid_nm) * pdk.grid_nm * nm

w   = q.width("metal1").nm * nm                    # 140  met1.1
s   = q.space("metal1").nm * nm                    # 140  met1.2
cut = q.width("via0").nm                           # 170  mcon (sky130's li-to-met1 cut is role via0)
enc = q.enclose("metal1", "via0", sides="one").nm  # 60   met1.5
m1, li = pad("metal1", cut, enc), pad("li", cut)   # 290 (met1.6 area), 240 (li.6 area)

def draw(gap):
    cell = rla.Cell("pair", SKY130)
    a = cell.rect("a", w, 2*um, layer="met1")
    b = cell.rect("b", w, 2*um, at=a.lr + vec(gap, 0), layer="met1")
    p = cell.rect("m1", m1, m1, at=b.lr + vec(s, 0), layer="met1")
    c = cell.rect("cut", cut*nm, cut*nm, at=p.ll + vec(enc*nm, enc*nm), layer="mcon")
    cell.rect("li", li, li, at=c.center - vec(li / 2, li / 2), layer="li1")
    return cell

for tag, gap in [("min", s), ("tight", s - 10*nm)]:
    open(f"{tag}.gds", "wb").write(rla.gds_bytes(rla.flatten(draw(gap)), SKY130, "pair"))
    job = runs.job("magic", "drc", pdk.deck("drc", "magic"), layout=f"{tag}.gds", top="pair", workdir=f"drc-{tag}")
    runs.run(job)
    r = runs.results(job)
    print(tag, r.clean, sorted({m.rule for m in r.markers}))
# min True []
# tight False ['met1.2']
```

At the minimums the layout is clean; 10 nm tighter fails on exactly the rule that set the space. Leave
out the li pad and Magic reports `li.6`: area rules count too.

`rla.sky130` is built on these calls. Every generator number is a role question like these
(`rla.sky130.QUERIES`; `rule("li.5")` reads well at the call site, `answer("li.5")` gives its rule,
file and line), its cut arrays are `cut_array`, its layers `pdk.layer`, and `rla.verify` runs
DRC, extraction and LVS through `layoutrack.runs`. That is what will make them work on any PDK
LayoutRack can read.

## 170 example circuits

[`examples/EXAMPLES.md`](examples/EXAMPLES.md) catalogues every example: matching, transistors,
capacitors, resistors, isolation, ESD, reliability, routing, vias, placement, RF, manufacturing rules
and counterexamples.

- **What they are:** each is the smallest real SKY130 circuit that shows one technique, from the
  Relative Layout Atlas and from Hastings' *The Art of Analog Layout* and related books and papers.
- **How they're checked:** Magic DRC, Netgen LVS, and the technique's own property measured on the
  drawn devices (centroids, mirror images, unit counts, extracted R and C).
- **Wrong-way partners:** many examples have a partner that must fail for the reason the book gives.

```sh
PDK_ROOT=~/.volare nix develop .#check -c sh -c \
  'PYTHONPATH=python python3 scripts/render_real.py common-centroid-1d'   # -> examples/real/common-centroid-1d.{svg,gds,json}
```

## How it fits

```
SPRack     ── devices, models, reference netlists ──┐
LayoutRack ── decks and runs, for rla.verify only ──┼──>  rla  ──>  GDS, drawings, DRC/LVS results
Magic, Netgen, KLayout ── the PDK's own checks ─────┘
```

`rla` draws with nothing else installed: SKY130's and ASAP7's layers, rules and cut arrays are literals under
their rule ids (`rla.sky130.RULES`). `tests/test_layoutrack_contract.py` compares SKY130's with the PDK's own
decks. Only `rla.verify`'s DRC and LVS jobs take decks and runs from LayoutRack, which is not on PyPI yet (see
[the LayoutRack example](#design-rules-layers-and-decks-from-layoutrack)).

## Layout

| Path | What |
|---|---|
| `src/` | Zig core: exact solver, flatten, GDS read/write, regions, connectivity, check kernels |
| `python/rla/` | Python API (`__init__.py`, `route.py`, `region.py`, `connect.py`, `check.py`, `verify.py`, `sky130.py`, `asap7.py`, `kit.py`) and the reference core `_ref.py` |
| `examples/` | Real circuits (`<category>/real.py`), shared helpers, rendered records (`real/`), the catalogue; ASAP7 cells in `asap7/` |
| `tests/` | Python tests; the native core is diffed against the reference core |
| `docs/` | [Status checklist](docs/status.md) and research notes (`docs/research/`) |

## Tests

```sh
nix develop -c zig build test py                     # Zig tests, lint, catalogue check, extension
PYTHONPATH=python python3 -m unittest discover -s tests
RLA_CORE=ref PYTHONPATH=python python3 -m unittest discover -s tests   # the pure-Python reference core
PDK_ROOT=~/.volare nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest discover -s tests'  # + DRC/LVS
PDK_ROOT=~/.volare nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_layoutrack_contract -v'  # how rla uses LayoutRack
ASAP7_ROOT=.../flow/platforms/asap7 nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_asap7 -v'  # ASAP7 + KLayout DRC
nix develop -c zig build examples                    # regenerate examples/EXAMPLES.md's catalogue
```

## Limits

- **SKY130 and ASAP7.** gf180mcuD and IHP SG13G2 are installed and their decks proven, but not yet
  wired in. ASAP7 has device tiles, taps and m1-m3 via stacks, checked by KLayout DRC only: no LVS,
  and no Calibre DRC (the PDK does not ship its Calibre decks).
- **"Passed" means Magic's fast DRC style plus Netgen LVS.** It is not sign-off:
  - Magic's full style and KLayout check more (latch-up tap reach, implant spacing);
  - Netgen merges parallel and series devices and ignores `nf`.
- **No PEX-driven performance checks,** and no inductor model for the RF structures.
- **Regions are Manhattan only;** 45° edges raise `Unsupported`.

## License

BSD 3-Clause. See [LICENSE](LICENSE). The SKY130 device generators are ported from
[UC Berkeley Substrate 2](https://github.com/ucb-substrate/substrate2), also BSD 3-Clause; its
copyright notice is in LICENSE and at the top of [`python/rla/sky130.py`](python/rla/sky130.py).
