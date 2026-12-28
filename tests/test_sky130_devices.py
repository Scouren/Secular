"""SKY130 rule table and device generators; DRC and LVS with every tool Schemify's checks plugin runs here.

    PDK_ROOT=~/.ciel nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_sky130_devices -v'

Every generator variant passes DRC and a one-device LVS against a SPRack netlist, in each tool or with
the one thing that tool says otherwise named in the test (`but`). A multi-finger tile is one device once
its fingers are joined: the test cell straps each terminal's li1 on met1 through mcons on the tile's own
met1 tracks (mos.rs:381), as a user of the tile would.
"""
from __future__ import annotations

import os
import runpy
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "python"), os.path.join(ROOT, "examples")]
# SPRack: a checkout's python/ is the package itself; its tools/_src.py registers `sprack`.
_SRC = os.path.join(ROOT, "..", "SpiceRack", "tools", "_src.py")
if os.path.exists(_SRC):
    runpy.run_path(_SRC)
os.environ.setdefault("PDK_ROOT", os.path.expanduser("~/.ciel"))

import rla  # noqa: E402
from rla import Cell, Library, MissingImplementation, Rect, Shape, nm, region, um  # noqa: E402
from rla import sky130 as S  # noqa: E402
import real_common as R  # noqa: E402

PDK = R.sky130a()   # SPRack's sky130A: devices and reference netlists; None without it


class RuleTable(unittest.TestCase):
    """rla.sky130's rules against sky130A.tech (each value checked by hand at its line)."""

    def test_values(self):
        for rid, value in {"met1.1": 140, "met1.2": 140, "poly.1a": 150, "li.1": 170, "licon.1": 170,
                           "mcon.1": 170}.items():
            self.assertEqual(S.rule(rid), value, rid)
        self.assertEqual(S.cut("VIA1"), (55, 150, 170))   # via.1a: the cut is cifoutput's
        with self.assertRaises(KeyError):
            S.rule("poly.8")  # 130 and 110: `where` must say which


class Devices(unittest.TestCase):
    def test_device_names(self):
        self.assertIs(S.device("sky130_fd_pr__nfet_01v8"), S.NmosTile)
        self.assertIs(S.device("sky130_fd_pr__res_xhigh_po_0p35"), S.PrecisionResistorCell)
        with self.assertRaises(MissingImplementation) as e:
            S.device("sky130_fd_pr__nfet_g5v0d10v5")
        self.assertIn("sky130_fd_pr__pfet_01v8", str(e.exception))

    def test_ports(self):
        lib = Library(S.SKY130)
        for nf, d in ((1, S.LEFT), (2, S.LEFT), (4, S.RIGHT)):
            c = lib.layout(S.NmosTile(w=420 * nm, nf=nf, gate_dir=d))
            self.assertEqual((len(c.bundle.sd), len(c.bundle.g)), (nf + 1, S.MosTile(420 * nm, nf, d).n_gates()))

    def test_mos_geometry(self):
        """mos.rs by hand for w=420, nf=1: tracks 1 and 2 of (170, 260), gate between."""
        c = Library(S.SKY130).layout(S.NmosTile(w=420 * nm))
        self.assertEqual([s.bbox for s in c.bundle.sd], [Rect(345, -155, 515, 695), Rect(775, -155, 945, 695)])
        poly = [s.bbox for s in c.shapes if s.layer == "poly"]
        self.assertIn(Rect(570, -735, 720, 550), poly)  # gate: 430+85+55 .. 860-85-55, to w + poly.8

    def test_generator_rules(self):
        """Rules the Magic drc(fast) deck does not check: urpm.1a (KLayout), LU.2.1 (drc(full)),
        var.1 / var.2 (the varactor's own limits)."""
        lib = Library(S.SKY130)
        for w in S.RES_WIDTHS:
            for d in ("horiz", "vert"):
                urpm = [s.bbox for s in lib.layout(S.PrecisionResistorCell(w * nm, 2 * um, d)).shapes if s.layer == "urpm"]
                self.assertGreaterEqual(min(min(u.r - u.l, u.t - u.b) for u in urpm), 1270, (w, d))
        iso = lib.layout(S.IsoNmosTile(1 * um))
        on = lambda layer: [s.bbox for s in iso.shapes if s.layer == layer]
        well = region.subtract(on("dnwell"), on("nwell"))         # the isolated p-well
        tap = iso.bundle.b.bbox
        self.assertEqual(region.area(region.subtract([t for t in on("tap") if t.l <= tap.l < t.r], well)), 0)
        self.assertEqual(iso.bundle.b.layer, "li1")
        for w, l in ((1 * um, 150 * nm), (420 * nm, 500 * nm)):
            with self.assertRaises(ValueError):
                lib.layout(S.Varactor(w, l))
        for l, err, limit in ((145, S.OutOfRange, "150"), (100_005, S.OutOfRange, "100000"), (152, rla.OffGrid, "5 nm")):
            with self.assertRaises(err) as e:
                lib.layout(S.NmosTile(420 * nm, l=l * nm))
            self.assertIn(limit, str(e.exception))
            self.assertTrue(hasattr(e.exception, "code"))
        c = lib.layout(S.PmosTile(420 * nm, 2, S.LEFT, 1 * um))         # positional order kept
        gates = [s.bbox for s in c.shapes if s.layer == "poly" and s.bbox.b < 0 < s.bbox.t]
        self.assertTrue(gates and all(g.r - g.l == 1000 for g in gates), gates)


def _strap(cell: Cell, shapes: list[Shape], y: int, net: str):
    """mcons on each li1 shape at height `y`, joined by met1 (met1.5 past the outer mcons)."""
    _, size, _ = S.cut("MCON")
    one = S.rule("met1.5")
    for s in shapes:
        cx = (s.bbox.l + s.bbox.r) // 2
        cell.draw(Shape("mcon", Rect(cx - size // 2, y - size // 2, cx + size // 2, y + size // 2)))
    lo = min(s.bbox.l for s in shapes) - one
    hi = max(s.bbox.r for s in shapes) + one
    cell.draw(Shape("met1", Rect(lo, y - S.M1_LINE // 2, hi, y + S.M1_LINE // 2), net=net))


def mos_device(blk, lib, dev) -> tuple[Cell, dict]:
    """A one-device test cell: the tile with a tap on its left, its terminals strapped on met1,
    the bulk pinned on the tap's li1 (a well label alone would pass LVS with no tap)."""
    tile = lib.layout(blk)
    cell = Cell(f"t_{tile.name}", S.SKY130)
    cell.instance(tile)
    own = tile.bundle.b.layer == "li1"   # IsoNmosTile: its own p-tap in the isolated well
    pins = S.terminals(blk, tile.bundle, dev, bulk=None if own else [_tap(cell, lib, blk, tile)])
    off = S.M1_LINE // 2 - S.LI_END  # an li1 end to the centre of its met1 track
    sd = tile.bundle.sd[0].bbox
    for t, y in (("s", sd.b + off), ("d", sd.t - off), ("g", tile.bundle.g[0].bbox.t - off)):
        if len(pins[t]) > 1:
            _strap(cell, pins[t], y, t)
    return cell, pins


def _tap(cell, lib, blk, tile) -> Shape:
    """A one-column tap left of `tile`, centred on it: an NtapTile whose n-well abuts a PMOS's,
    or a PtapTile diff/tap.3 (270) from an NMOS's diffusion (130 inside each bbox). Its li1."""
    pmos = isinstance(blk, S.PmosTile)
    tap = lib.layout((S.NtapTile if pmos else S.PtapTile)(1, 2))
    t = cell.instance(tap)
    t.align("to_the_left", tile, (0 if pmos else -10) * nm)
    t.align("bottom", tile, ((tile.bbox.t - tile.bbox.b) - (tap.bbox.t - tap.bbox.b)) // 2 // 5 * 5 * nm)
    return t.io.vpb if pmos else t.io.vnb


def reference(dev, **params):
    return R.reference(PDK, dev.terminals, [(dev.name, dev.terminals, params, 1)])


def um_(x) -> float:
    return float(x.dbu) / 1000


def fails(*rules: str) -> dict:
    return {"fails": list(rules)}


# GPurify's sky130 deck asks SkyWater's licon.15, npc 100 nm past a gate contact, where a MOS tile draws 80 (no other
# deck checks it), has a diode's area in other units than the kit, and declares no size of a MIM cap to compare.
NPC = {"gpurify drc": fails("licon.15")}
UNSIZED = {"gpurify lvs": "mismatch"}


class Tools(unittest.TestCase):
    lib = Library(S.SKY130)

    def setUp(self):
        if PDK is None or all(R.refusals().values()):
            self.skipTest("; ".join(filter(None, R.refusals().values())) or "no SPRack beside this checkout")

    def needs_magic(self):
        if why := R.refusals()["magic", "drc"]:
            self.skipTest(why)

    def check(self, name, cell, ref, pins, drc="clean", lvs="match", but=None):
        """Every tool that runs here says `drc` and `lvs` of `cell`, but for what `but` has of one ("klayout drc")."""
        for (tool, stage), out in R.sign_off(cell, ref, pins).items():
            with self.subTest(case=name, tool=tool, stage=stage):
                if out["said"] is None:
                    self.skipTest(out["why"])
                want = drc if stage == "drc" else lvs
                self.assertEqual(out["said"], (but or {}).get(f"{tool} {stage}", want), out)


class SignOff(Tools):
    def test_mos(self):
        for cls in (S.NmosTile, S.PmosTile):
            for w in (S.W_MIN * nm, 1200 * nm):
                for nf in (1, 2, 4):
                    for d in (S.LEFT, S.RIGHT):
                        blk = cls(w=w, nf=nf, gate_dir=d)
                        with self.subTest(blk=blk):
                            dev = PDK.devices[blk.device]
                            cell, pins = mos_device(blk, self.lib, dev)
                            ref = reference(dev, w=um_(w) * nf, l=0.15, nf=nf)
                            self.check(f"{cls.__name__}_w{w.int()}_nf{nf}_{d}", cell, ref, pins, but=NPC)

    def test_bulk_needs_a_tap(self):
        """Without a tap the bulk terminal has no pin (the well is no label), so LVS fails: in Netgen, which compares the
        top cell's pins by name, and of the well in KLayout, whose script names the substrate itself. GPurify matches the
        devices and passes it."""
        for cls in (S.NmosTile, S.PmosTile):
            blk = cls(w=420 * nm)
            dev = PDK.devices[blk.device]
            tile = self.lib.layout(blk)
            cell = Cell("bare", S.SKY130)
            cell.instance(tile)
            pins = S.terminals(blk, tile.bundle, dev)
            self.assertEqual(pins["b"], [])
            self.check(f"{cls.__name__}_no_tap", cell, reference(dev, w=0.42, l=0.15, nf=1), pins, lvs="mismatch", but={
                **NPC, "magic drc": fails("LU.2") if cls is S.NmosTile else fails("LU.3", "nwell.4"),
                "gpurify lvs": "match", **({"klayout lvs": "match"} if cls is S.NmosTile else {})})

    def test_mos_lengths(self):
        """Variable gate length: DRC clean and a one-device LVS match, l in µm in the reference. Four fingers of 4 µm or
        more reach past LU.2's 15 µm (LU.3 of a PMOS) from the test cell's one tap."""
        self.assertGreaterEqual(PDK.devices[S.NmosTile.device].params["l"].max * 1e9, S.L_MAX)
        for cls in (S.NmosTile, S.PmosTile):
            for l in (150, 500, 1000, 4000, 8000):
                for nf in (1, 4):
                    blk = cls(w=1200 * nm, nf=nf, l=l * nm)
                    with self.subTest(blk=blk):
                        dev = PDK.devices[blk.device]
                        cell, pins = mos_device(blk, self.lib, dev)
                        ref = reference(dev, w=1.2 * nf, l=l / 1000, nf=nf)
                        far = {"magic drc": fails("LU.2" if cls is S.NmosTile else "LU.3")} if nf * l >= 16000 else {}
                        self.check(f"{cls.__name__}_l{l}_nf{nf}", cell, ref, pins, but={**NPC, **far})

    def test_taps(self):
        for cls, port in ((S.NtapTile, "vpb"), (S.PtapTile, "vnb")):
            for x, y in ((2, 2), (4, 1)):
                with self.subTest(cls=cls, x=x, y=y):
                    cell = self.lib.layout(cls(x, y))
                    ref = f".subckt top {port}\n.ends top\n"
                    self.check(f"{cls.__name__}_{x}x{y}", cell, ref, {port: [cell.bundle[port]]})

    def test_resistor(self):
        """rpm.1: Magic draws its own RPM round a lone resistor, narrower than the 1.27 µm URPM in the GDS, which
        KLayout's deck measures (urpm.1a)."""
        for w, length, d in ((350 * nm, 2 * um, "horiz"), (690 * nm, 4 * um, "vert"), (1410 * nm, 6 * um, "vert")):
            blk = S.PrecisionResistorCell(w, length, d)
            with self.subTest(blk=blk):
                dev = PDK.devices[blk.binned]
                cell = self.lib.layout(blk)
                ref = R.reference(PDK, dev.terminals, [R.resistor(dev.terminals, um_(w), um_(length))])
                self.check(f"res_{w.int()}_{d}", cell, ref, S.terminals(blk, cell.bundle, dev),
                           but={"magic drc": fails("rpm.1")} if w.int() < 1270 else None)

    def test_mim_cap(self):
        blk = S.MimCap(2 * um, 3 * um)
        dev = PDK.devices[blk.device]
        cell = self.lib.layout(blk)
        ref = reference(dev, w=2.0, l=3.0)
        self.check("mimcap", cell, ref, S.terminals(blk, cell.bundle, dev), but=UNSIZED)

    def test_via_stacks(self):
        """One net from li1 to met3: both ends carry the same pin, so LVS fails on a broken stack."""
        for bot, top, n in (("li1", "met1", 1), ("li1", "met3", 1), ("li1", "met3", 2), ("met1", "met3", 3)):
            with self.subTest(bot=bot, top=top, n=n):
                cell = self.lib.layout(S.ViaStack(bot, top, n, n))
                pins = {"a": [cell.bundle.bot, cell.bundle.top]}
                self.check(f"via_{bot}_{top}_{n}", cell, ".subckt top a\n.ends top\n", pins)

    def test_inverter(self):
        """Item 10: upstream sky130_inverter at its test sizes (nw 1200, pw 2400), DRC and LVS clean; a tool with an ERC
        gives a verdict (GPurify: the undriven input is a floating gate), one with a PEX finds capacitance."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("inverter_example", os.path.join(ROOT, "examples/inverter/sky130.py"))
        ex = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ex)
        inv = ex.Inverter(nw=1200 * nm, pw=2400 * nm)
        cell = self.lib.layout(inv)
        self.assertEqual(sorted(cell.bundle), ["din", "dout", "vdd", "vss"])
        ref = ex.schematic(inv, PDK, "top")
        self.check("inverter", cell, ref, None, but=NPC)
        for tool in dict.fromkeys(tool for tool, _ in R.refusals()):
            for stage in ("erc", "pex"):
                with self.subTest(tool=tool, stage=stage):
                    out = R.ask(cell, stage, tool, ref)
                    if "clean" not in out:
                        self.skipTest(out["why"])
                    if stage == "erc":
                        self.assertIsNotNone(out["said"], out)
                    else:
                        self.assertGreater(out["caps"]["coupling_f"] + out["caps"]["ground_f"], 1e-15, out)

    def test_counterexamples(self):
        """The harness fails what it should: a narrow met1 and a stack without its via2."""
        cell = Cell("narrow", S.SKY130)
        cell.draw(Shape("met1", Rect(0, 0, 100, 2000)))
        self.check("narrow", cell, R.pins_only("a"), {"a": cell.shapes}, drc=fails("met1.1"))

        whole = self.lib.layout(S.ViaStack("li1", "met3"))
        broken = Cell("broken", S.SKY130)
        for s in whole.shapes:
            if s.layer != "via2":
                broken.draw(Shape(s.layer, s.geom))
        pins = {"a": [whole.bundle.bot, whole.bundle.top]}
        self.check("broken", broken, R.pins_only("a"), pins, lvs="mismatch")


# ----------------------------------------------- fixed cells, new generators, jobs

PDK_GDS = os.path.join(os.environ["PDK_ROOT"], S.PDK_GDS)
PNP = "sky130_fd_pr__pnp_05v5_W3p40L3p40"
VPPS = ("sky130_fd_pr__cap_vpp_04p4x04p6_m1m2m3_shieldl1", "sky130_fd_pr__cap_vpp_08p6x07p8_m1m2m3_shieldl1")


@unittest.skipUnless(os.path.isfile(PDK_GDS), "sky130_fd_pr.gds not installed")
class FixedCells(unittest.TestCase):
    """rla.sky130.fixed: the PDK's own GDS structure, read by the core, ports from its labels."""

    def test_pnp(self):
        cell = S.fixed(PNP)
        self.assertEqual(sorted(cell.bundle), ["Base", "Collector", "Emitter"])
        # 236/0 (the cell's outline) is no layer of rla.sky130, which skips it; the GDS keeps the structure.
        self.assertEqual(cell.skipped, {"236/0": 1})
        emitter = [s.bbox for s in cell.shapes if s.layer == "diff"]
        self.assertEqual(len(emitter), 1)
        e = emitter[0]
        self.assertEqual((e.r - e.l, e.t - e.b), (3400, 3400))   # W3p40L3p40: a 3.4 µm square emitter

    def test_vpp_terminals(self):
        dev = type("Dev", (), {"terminals": ("c0", "c1", "b")})
        cell = S.fixed(VPPS[0], dev)
        self.assertEqual(list(cell.bundle), ["c0", "c1", "b"])
        self.assertEqual([cell.bundle[t].layer for t in ("c0", "c1", "b")], ["met2", "met2", "pwell"])
        with self.assertRaises(KeyError) as e:
            S.fixed(VPPS[0], type("Dev", (), {"terminals": ("c0", "m4")}))
        self.assertIn("m4", str(e.exception))

    def test_unsupported(self):
        """The library as a whole holds NODE elements, which the reader refuses by name."""
        from rla import gds
        with self.assertRaises(rla.Unsupported) as e:
            gds.read(PDK_GDS)
        self.assertIn("NODE", str(e.exception))


def _antenna_cell(lib, jump: bool) -> Cell:
    """A one-finger NMOS gate driving a 200 µm met1 run; `jump`: the run reaches the gate
    through a 3 µm met2 bridge, so at the met1 etch the gate sees only its short stub."""
    tile = lib.layout(S.NmosTile(w=420 * nm))
    cell = Cell("ant", S.SKY130)
    cell.instance(tile)
    g = tile.bundle.g[0].bbox
    x, y = (g.l + g.r) // 2, (g.b + g.t) // 2
    cell.instance(lib.layout(S.ViaStack("li1", "met1"))).translate(x * nm, y * nm)
    end, start = x + 200_000, x
    if jump:
        start = x + 3000
        for at in (x, start):
            cell.instance(lib.layout(S.ViaStack("met1", "met2"))).translate(at * nm, y * nm)
        cell.draw(Shape("met2", Rect(x - 200, y - 150, start + 200, y + 150)))
    cell.draw(Shape("met1", Rect(start - 200, y - 150, end, y + 150)))
    return cell


class SignOffMore(Tools):
    """Fixed PDK cells, the diode/varactor/iso-NMOS generators, the kit's antenna and density scripts."""

    def test_fixed(self):
        """Magic knows a vpp cap only by the PDK's own .mag view, which a GDS does not name: no LVS verdict there."""
        for name in (PNP, *VPPS):
            with self.subTest(name=name):
                dev = PDK.devices[name]
                cell = S.fixed(name, dev)
                self.check(name, cell, reference(dev), {t: [cell.bundle[t]] for t in dev.terminals})

    def test_seal_ring(self):
        """The ring's own mask geometry is outside sky130A.tech's deck (45° diffusion under SEALID): x.2 fires there."""
        self.needs_magic()
        ring = S.seal_ring(50 * um, 50 * um, tempfile.mkdtemp(prefix="rla-seal-"))
        self.assertEqual((ring.bbox.l, ring.bbox.t), (1450, 60550))      # 50 µm + 2 × 6 µm, the ring's outer edge
        self.assertIn("x.2", R.magic(ring, pins={})["said"]["fails"])

    def test_diode(self):
        """KLayout's runset finds this diode only inside a p-tap ring, which the test cell has not."""
        for w, l in ((1 * um, 2 * um), (290 * nm, 290 * nm)):
            d = S.Diode(w, l)
            with self.subTest(d=d):
                self.assertEqual(PDK.devices[d.device].terminals, ("N", "P"))
                cell = self.lib.layout(d)
                self.check(f"diode_{w.int()}x{l.int()}", cell, R.reference(PDK, ("N", "P"), [R.diode(("N", "P"), d)]),
                           {"N": [cell.bundle.n], "P": [cell.bundle.p]}, but={**UNSIZED, "klayout lvs": "mismatch"})
        cell = self.lib.layout(S.Diode(1 * um, 2 * um))
        wrong = R.reference(PDK, ("N", "P"), [R.diode(("N", "P"), S.Diode(1 * um, 3 * um))])
        self.check("diode_wrong_area", cell, wrong, {"N": [cell.bundle.n], "P": [cell.bundle.p]}, lvs="mismatch")

    def test_varactor_marker(self):
        """Magic's only marker is licon.16 on the channel, which its own sky130_fd_pr__cap_var_lvt (sky130A.tcl gencell)
        also gets: the deck counts the `var` channel as a tap that no contact reaches (`tap_missing_licon`), a false one."""
        self.needs_magic()
        for blk in (S.Varactor(1 * um, 500 * nm), S.Varactor(5 * um, 180 * nm)):
            with self.subTest(blk=blk):
                cell = self.lib.layout(blk)
                out = R.magic(cell, pins={})
                self.assertEqual((out["said"], out["markers_total"]), ({"fails": ["licon.16"]}, 1))
                poly = [s.bbox for s in cell.shapes if s.layer == "poly"][0]
                tap = [s.bbox for s in cell.shapes if s.layer == "tap"][0]
                self.assertEqual(out["markers"][0]["box_nm"], [poly.l, tap.b, poly.r, tap.t])

    def test_opens(self):
        """A label on two disjoint conductors is an open, though ext2spice merges them by name."""
        cell = Cell("open", S.SKY130)
        a = cell.rect("a", 1 * um, 1 * um, layer="met1", net="A")
        b = cell.rect("b", 1 * um, 1 * um, at=cell.origin + rla.vec(3 * um, 0 * nm), layer="met1", net="A")
        self.check("opens", cell, R.pins_only("A"), {"A": [a, b]}, lvs="mismatch")

    def test_varactor(self):
        """KLayout finds no net on the bulk: it connects a p-substrate through a tap only, and the tile's b is a pin."""
        for w, l in ((1 * um, 500 * nm), (5 * um, 180 * nm)):
            v = S.Varactor(w, l)
            with self.subTest(v=v):
                dev = PDK.devices[v.device]
                cell = self.lib.layout(v)
                self.check(f"var_{w.int()}x{l.int()}", cell, reference(dev, w=um_(w), l=um_(l)),
                           {t: [cell.bundle[t]] for t in dev.terminals},
                           but={"magic drc": fails("licon.16"), "klayout lvs": "mismatch"})

    def test_iso_nmos(self):
        for nf in (1, 2):
            blk = S.IsoNmosTile(1 * um, nf)
            with self.subTest(blk=blk):
                dev = PDK.devices[blk.device]
                cell, pins = mos_device(blk, self.lib, dev)
                tile = cell.insts[0].cell
                pins["w"] = [tile.bundle.w]
                dn = [s.bbox for s in tile.shapes if s.layer == "dnwell"][0]
                self.assertGreaterEqual(min(dn.r - dn.l, dn.t - dn.b), S.rule("dnwell.2"))
                ref = R.reference(PDK, (*dev.terminals, "w"), [(dev.name, dev.terminals, dict(w=nf * 1.0, l=0.15, nf=nf), 1)])
                self.check(f"iso_nmos_nf{nf}", cell, ref, pins, but=NPC)

    def test_antenna(self):
        """check_antenna.py: a gate on 200 µm of met1 violates on metal1; a met2 jump next to the gate clears it."""
        self.needs_magic()
        self.assertEqual(R.antenna(_antenna_cell(self.lib, True)), [])
        v, = R.antenna(_antenna_cell(self.lib, False))
        self.assertEqual(v["plane"], "metal1")
        self.assertGreater(v["ratio"], v["limit"])

    def test_density(self):
        """check_density.py: a 35 × 70 µm met1 block in one 70 µm tile is half of it (plus a 1 µm corner mark)."""
        self.needs_magic()
        cell = Cell("dense", S.SKY130)
        cell.draw(Shape("met1", Rect(0, 0, 35_000, 70_000)))
        cell.draw(Shape("met1", Rect(69_000, 69_000, 70_000, 70_000)))
        tile, = R.density(cell)
        self.assertAlmostEqual(tile["MET1"], (35 * 70 + 1) / 4900, places=4)
        self.assertEqual(tile["MET2"], 0.0)


# ------------------------------- MOS options, pd2nw diode, serpentine resistor

def _on(cell, layer):
    return [s.bbox for s in cell.shapes if s.layer == layer]


class Options(unittest.TestCase):
    """Geometry of the MosTile options, the pd2nw diode and the bent resistor, by hand."""
    lib = Library(S.SKY130)

    def test_ballast(self):
        """licon.11 from the gate to its source contact, licon.11 + ballast to its drain contact."""
        c = self.lib.layout(S.NmosTile(1 * um, 2, ballast=1 * um))
        sd = [s.bbox for s in c.bundle.sd]
        gates = sorted((p for p in _on(c, "poly") if p.b < 0 < p.t and p.r - p.l == 150), key=lambda p: p.l)
        self.assertEqual([(g.l - sd[0].r, sd[1].l - g.r) for g in gates[:1]], [(55, 1055)])
        self.assertEqual([(g.l - sd[1].r, sd[2].l - g.r) for g in gates[1:]], [(1055, 55)])

    def test_half_dummy(self):
        """The diffusion ends under each dummy poly, poly.8 (130) short of its outer edge."""
        c = self.lib.layout(S.NmosTile(1 * um, 2, half_dummy=True))
        diff = _on(c, "diff")[0]
        poly = [p for p in _on(c, "poly") if p.b < 0 < p.t]
        left, right = min(poly, key=lambda p: p.l), max(poly, key=lambda p: p.r)
        self.assertEqual((diff.l - left.l, right.r - diff.r), (130, 130))
        self.assertEqual((left.r - diff.l, diff.r - right.l), (S.HALF_DUMMY_L,) * 2)

    def test_butt(self):
        """A tap abuts the diffusion at each source end (both for even nf), psdm split at the edge."""
        for nf, ends in ((1, 1), (2, 2)):
            c = self.lib.layout(S.NmosTile(1 * um, nf, butt="source"))
            diff, taps = _on(c, "diff")[0], _on(c, "tap")
            self.assertEqual(len(taps), ends)
            self.assertTrue(all(t.r == diff.l or t.l == diff.r for t in taps))
            self.assertEqual(c.bundle.b.layer, "li1")
            self.assertEqual(region.area(region.intersect(_on(c, "nsdm"), _on(c, "psdm"))), 0)
        with self.assertRaises(ValueError):
            self.lib.layout(S.NmosTile(1 * um, 2, butt="drain"))          # even nf: both ends are sources

    def test_serpentine_l(self):
        r = S.SerpentineResistorCell(350 * nm, 4 * um, 3, 500 * nm)
        self.assertEqual(r.magic_l(), 3 * 4000 + 2 * (500 + 350))


class SignOffOptions(Tools):
    def test_butted_tap(self):
        """The butted tap is the bulk, one conductor with the end it abuts: bulk = source
        ("source"), or bulk = drain ("drain", the wrong way: a drain-bulk short)."""
        for cls, butted in ((S.NmosTile, ("nsd.5b.butted", "psd.5a.butted")),
                            (S.PmosTile, ("nsd.5a.butted", "psd.5b.butted"))):
            for nf, butt, bulk in ((1, "source", "s"), (2, "source", "s"), (1, "drain", "d")):
                blk = cls(1 * um, nf, butt=butt)
                with self.subTest(blk=blk):
                    cell, pins = mos_device(blk, self.lib, PDK.devices[blk.device])
                    del pins["b"]
                    ref = f".subckt top d g s\nX0 d g s {bulk} {blk.device} w={nf} l=0.15 nf={nf}\n.ends top\n"
                    self.check(f"{cls.__name__}_butt_{butt}_nf{nf}", cell, ref, pins,
                               but={"gpurify drc": fails("licon.15", *butted)})

    def test_half_dummy(self):
        """Magic extracts each half dummy as a device with every terminal on its outer track (the
        source for even nf), w = the tile's w, l = HALF_DUMMY_L. KLayout and GPurify do not: the diffusion ends under
        the dummy gate, which GPurify's DRC marks too (poly.7)."""
        for cls in (S.NmosTile, S.PmosTile):
            blk = cls(1 * um, 2, half_dummy=True)
            dev = PDK.devices[blk.device]
            cell, pins = mos_device(blk, self.lib, dev)
            ref = R.reference(PDK, dev.terminals, [(dev.name, dev.terminals, dict(w=2.0, l=0.15, nf=2), 1),
                                                   (dev.name, "sssb", dict(w=1.0, l=S.HALF_DUMMY_L / 1000, nf=1), 2)])
            marks = ("licon.15", "poly.7") if cls is S.NmosTile else ("licon.15", "licon.9", "poly.7")
            self.check(f"{cls.__name__}_half_dummy", cell, ref, pins,
                       but={"gpurify drc": fails(*marks), "klayout lvs": "mismatch", "gpurify lvs": "mismatch"})

    def test_ballast(self):
        for cls in (S.NmosTile, S.PmosTile):
            blk = cls(2 * um, 4, ballast=1 * um)
            dev = PDK.devices[blk.device]
            cell, pins = mos_device(blk, self.lib, dev)
            self.check(f"{cls.__name__}_ballast", cell, reference(dev, w=8.0, l=0.15, nf=4), pins, but=NPC)

    def test_diode_pd2nw(self):
        """The anode, N, is the P+ diffusion, the cathode, P, the n-well, as SPRack's roles."""
        dev = PDK.devices[S.DiodePd2nw.device]
        self.assertEqual((dev.terminals, dev.roles), (("N", "P"), ("anode", "cathode")))
        for w, l in ((1 * um, 2 * um), (290 * nm, 290 * nm)):
            d = S.DiodePd2nw(w, l)
            with self.subTest(d=d):
                cell = self.lib.layout(d)
                self.check(f"pd2nw_{w.int()}x{l.int()}", cell, R.reference(PDK, ("N", "P"), [R.diode(("N", "P"), d)]),
                           S.terminals(d, cell.bundle, dev))
        cell = self.lib.layout(S.DiodePd2nw(1 * um, 2 * um))
        wrong = R.reference(PDK, ("N", "P"), [R.diode(("N", "P"), S.DiodePd2nw(1 * um, 3 * um))])
        self.check("pd2nw_wrong_area", cell, wrong, {"N": [cell.bundle.a], "P": [cell.bundle.k]}, lvs="mismatch")

    def test_serpentine(self):
        """One xhigh_po of the cell's width and `magic_l()`; 1 µm more fails on l. KLayout measures a longer l (the body's
        area over its width)."""
        for r in (S.SerpentineResistorCell(350 * nm, 4 * um, 3, 500 * nm), S.SerpentineResistorCell(1410 * nm, 6 * um, 2, 1 * um)):
            with self.subTest(r=r):
                dev, cell = PDK.devices[S.PrecisionResistorCell(r.width, r.length).binned], self.lib.layout(r)
                w, l, pins = um_(r.width), r.magic_l() / 1000, S.terminals(r, cell.bundle, dev)
                right, wrong = (R.reference(PDK, dev.terminals, [R.resistor(dev.terminals, w, x)]) for x in (l, l + 1))
                but = {"gpurify drc": fails("npc.5"), "klayout lvs": "mismatch",
                       "magic drc": fails("rpm.1") if r.legs == 3 else "clean"}
                self.check(f"serp_{r.width.int()}_{r.legs}", cell, right, pins, but=but)
                self.check(f"serp_{r.legs}_wrong", cell, wrong, pins, lvs="mismatch", but=but)


if __name__ == "__main__":
    unittest.main()
