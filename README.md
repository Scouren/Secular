![Secular](icon.png)

# Secular

**Write analog IC layouts as relationships, not coordinates.** `rla` is a Python layout library on a
Zig core. It keeps UC Berkeley Substrate 2's layout model, changed only where it blocked whole classes
of layouts. It ships with 170 real SKY130 example circuits, each checked with the PDK's own decks in
Magic and Netgen, KLayout and GPurify, and ASAP7 FinFET device tiles checked by KLayout DRC.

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
- **Checked by the tools you have.** `rla.verify.check` hands a layout to
  [Schemify](https://github.com/Scouren/Schemify)'s checks plugin, which runs DRC, LVS, ERC and PEX in KLayout, Magic
  with Netgen, GPurify, Calibre on a host, or a program of yours. Reference netlists come from
  [SPRack](https://github.com/Scouren/SPRack).

## Quick start

Needs [Nix](https://nixos.org). Drawing needs no PDK. Checking needs a tool, the PDK
([ciel](https://github.com/fossi-foundation/ciel) installs SKY130 in `~/.ciel`), and the plugin: one Python file,
found in a Schemify checkout beside this one, in the Schemify this is a submodule of, or where `$SCHEMIFY_CHECKS` says.

```sh
nix develop -c zig build py          # build the Zig core into python/rla/_core.abi3.so (Zig 0.18.0-dev.1151)
PYTHONPATH=python python3 -c "import rla; print(rla.nm)"
```

`nix develop .#check` adds Magic, Netgen and KLayout.

## Examples

Every snippet that prints was run against this tree, with `PYTHONPATH=python`; the comments show its output.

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

### Check it

`check(cell, stage, tool=, kit=)` writes the cell's GDS and runs one check on it: `drc`, `lvs`, `erc` or `pex`. The
decks are the kit's own (`<kit>/libs.tech/<tool>/`), or the file you name with `deck=`. Two met1 lines at
met1.2 are clean, and 10 nm closer they are not (inside `nix develop .#check`):

```python
from rla.sky130 import rule
from rla.verify import check

def pair(gap):
    cell = rla.Cell("pair", SKY130)
    a = cell.rect("a", rule("met1.1")*nm, 2*um, layer="met1")
    cell.rect("b", rule("met1.1")*nm, 2*um, at=a.lr + vec(gap, 0), layer="met1")
    return cell

for tool in "magic", "klayout":
    for gap in rule("met1.2")*nm, rule("met1.2")*nm - 10*nm:
        out = check(pair(gap), "drc", tool=tool, kit="~/.ciel/sky130A")
        print(tool, out["clean"], out["by_rule"])
# magic True {}
# magic False {'Metal1 spacing < 0.14um (met1.2)': 2}
# klayout True {}
# klayout False {'m1.2': 1}
```

The answer is the plugin's ([its fields](https://github.com/Scouren/Schemify/blob/main/docs/plugins/layout-check.md)):
`clean` is True, False, or None for no verdict, and then `why` says why. LVS takes `netlist=`, SPICE text or a
SPRack circuit. A tool or a deck that is not there is an error that says what to install or name. What a tool
needs besides goes through as it is:

```python
check(cell, "drc", tool="gpurify", kit=kit, carried="sky130")                       # the deck GPurify ships
check(cell, "lvs", tool="calibre", kit=kit, netlist=ref, host="eda1", setup="/eda/cal.csh", deck="/eda/lvs.svrf")
check(cell, "drc", tool="mydrc", kit=kit, programs={"mydrc": {"path": "/opt/mydrc", "args": {"drc": "{gds} -o {report}"}}})
```

## 170 example circuits

[`examples/EXAMPLES.md`](examples/EXAMPLES.md) catalogues every example: matching, transistors,
capacitors, resistors, isolation, ESD, reliability, routing, vias, placement, RF, manufacturing rules
and counterexamples.

- **What they are:** each is the smallest real SKY130 circuit that shows one technique, from the
  Relative Layout Atlas and from Hastings' *The Art of Analog Layout* and related books and papers.
- **How they're checked:** DRC and LVS in every tool that is there, and the technique's own property measured
  on the drawn devices (centroids, mirror images, unit counts, extracted R and C).
- **Wrong-way partners:** many examples have a partner that must fail for the reason the book gives.

```sh
PDK_ROOT=~/.ciel nix develop .#check -c sh -c \
  'PYTHONPATH=python python3 scripts/render_real.py common-centroid-1d'   # -> examples/real/common-centroid-1d.{svg,gds,json}
```

## How it fits

```
SPRack ── devices, models, reference netlists ──┐
                                                ├──>  rla  ──>  GDS, drawings  ──>  Schemify's checks plugin  ──>  DRC, LVS, ERC, PEX
SKY130 and ASAP7 rules, as literals ────────────┘                                   (KLayout, Magic + Netgen, GPurify, Calibre, yours)
```

`rla` draws with nothing else installed: SKY130's and ASAP7's layers, rules and cut arrays are literals under
their rule ids (`rla.sky130.RULES`). `tests/test_sky130_deck.py` compares SKY130's with the kit's own decks.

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
PDK_ROOT=~/.ciel nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest discover -s tests'  # + DRC/LVS
ASAP7_ROOT=.../flow/platforms/asap7 nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_asap7 -v'  # ASAP7 + KLayout DRC
nix develop -c zig build examples                    # regenerate examples/EXAMPLES.md's catalogue
```

The DRC/LVS tests run once per tool that is installed and has its files, and skip the others in the plugin's
words. `$RLA_TOOLS` gives a tool what it needs besides:
`RLA_TOOLS='{"calibre": {"host": "eda1", "setup": "/eda/cal.csh", "drc": {"deck": "/eda/drc.svrf"}}}'`.

## Limits

- **SKY130 and ASAP7.** gf180mcuD and IHP SG13G2 are installed and their decks proven, but not yet
  wired in. ASAP7 has device tiles, taps and m1-m3 via stacks, clean in KLayout's DRC: no LVS, no Calibre
  DRC (the PDK does not ship its Calibre decks), and GPurify's deck marks more (`KNOWN` in `tests/test_asap7.py`).
- **"Passed" means Magic's DRC (the full deck) and Netgen's LVS say what the example expects.** It is not sign-off:
  - the tools do not agree: KLayout's deck marks implant spacing Magic does not check, GPurify's the poly
    contact's NPC. [`examples/EXAMPLES.md`](examples/EXAMPLES.md#where-the-tools-disagree) counts them, each record names them;
  - Netgen merges parallel and series devices and ignores `nf`.
- **A Magic and Netgen LVS can pass with swapped pins or other device sizes:** the plugin takes "Netlists match"
  anywhere in Netgen's report for a match. Netgen's own verdict is the last lines of `report`; the tests here read those.
- **No PEX-driven performance checks,** and no inductor model for the RF structures.
- **Regions are Manhattan only;** 45° edges raise `Unsupported`.

## License

BSD 3-Clause. See [LICENSE](LICENSE). The SKY130 device generators are ported from
[UC Berkeley Substrate 2](https://github.com/ucb-substrate/substrate2), also BSD 3-Clause; its
copyright notice is in LICENSE and at the top of [`python/rla/sky130.py`](python/rla/sky130.py).
