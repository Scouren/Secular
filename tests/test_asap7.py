"""ASAP7 tiles, and their DRC through Schemify's checks plugin (`rla.verify.check`).

    PYTHONPATH=python python3 -m unittest tests.test_asap7 -v
    ASAP7_ROOT=.../ORFS/flow/platforms/asap7 nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_asap7 -v'

KLayout runs `$ASAP7_ROOT/drc/asap7.lydrc`, the OpenROAD-flow-scripts deck, and GPurify the asap7
deck it carries; each skips in the plugin's words without its program or its deck. Every tile
variant and the example cells must come back with no violation (but `KNOWN` ones); a cell with a
planted m1 width error must not. (KLayout's M1.S.* checks miss a 10 nm gap between two 18 x 54 nm lines, so the
plant is a width.)
"""
from __future__ import annotations

import os
import sys
import unittest
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "python"), os.path.join(ROOT, "examples", "asap7")]

from rla import Cell, Library, Rect, Shape, Transform  # noqa: E402
from rla.asap7 import ASAP7, CPP, FIN_P, GATE_L, NmosFin, NtapFin, PmosFin, PtapFin, ViaStack  # noqa: E402
from rla import verify  # noqa: E402
import cells  # noqa: E402  examples/asap7/cells.py
import ota5t  # noqa: E402  examples/asap7/ota5t.py
from rla import connect  # noqa: E402

KIT = os.environ.get("ASAP7_ROOT", "asap7")
TOOLS = {"klayout": {"deck": os.path.join(KIT, "drc", "asap7.lydrc")}, "gpurify": {"carried": "asap7"}}
# What GPurify's deck marks on the tiles and the ORFS one, which they were drawn against, does not.
KNOWN = {"klayout": set(), "gpurify": {"FIN.S.1", "GATE.S.1", "M1.S.2", "M1.S.3", "V0.M1.EN.1", "V1.M1.EN.1.ALL"}}


def nets(cell) -> dict:
    """rla.connect over ASAP7's conducting layers: shorts, opens, label -> component count, and
    the devices: Counter of (nmos | pmos, gate net, sorted s/d nets, fins), one per gate finger."""
    ren = {"active": "diff", "gate": "poly"}       # connect.devices splits diff by poly: s/d apart
    rows = [{**r, "layer": ren.get(r["layer"], r["layer"]), "name": f"r{i}"} for i, r in enumerate(connect.rows_of(cell))]
    out = connect.extract(rows, [["diff", "lisd", None], ["poly", "lig", None], ["lisd", "m1", "v0"],
                                 ["lig", "m1", "v0"], ["m1", "m2", "v1"], ["m2", "m3", "v2"]])
    comp = {n: "/".join(c["nets"]) for c in out["components"] for n in c["shapes"]}
    ov = lambda a, b: a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
    wells = [r["box"] for r in rows if r["layer"] == "nwell"]
    devs = Counter()
    for d in (r for r in rows if r["layer"] == "diff"):
        sd = tuple(sorted(comp[n] for n in comp if n.startswith(d["name"] + "#")))
        for g in (r for r in rows if r["layer"] == "poly" and ov(r["box"], d["box"])):
            kind = "pmos" if any(ov(d["box"], w) for w in wells) else "nmos"
            devs[(kind, comp[g["name"]], sd, (d["box"][3] - d["box"][1]) // FIN_P)] += 1
    return {"shorts": [out["components"][i]["nets"] for i in out["shorts"]], "opens": out["opens"],
            "nets": {k: len(v) for k, v in out["nets"].items()}, "devices": devs}


OTAS = [ota5t.Ota5t(), ota5t.Ota5t(2, 1, 3, 1, 2, 3, 1, 1, "lvt"), ota5t.Ota5t(1, 3, 1, 2, 1, 1, 3, 0)]


class Tiles(unittest.TestCase):
    def test_ota_nets(self):
        """Every net of the OTA is one piece, and no two nets touch."""
        lib = Library(ASAP7)
        for t in OTAS:
            with self.subTest(t):
                n = nets(lib.layout(t))
                self.assertEqual((n["shorts"], n["opens"]), ([], []))
                self.assertEqual(sorted(n["nets"]), ["IBIAS", "INN", "INP", "OUT", "VDD", "VSS", "mir", "tail"])

    def test_ota_devices_are_the_schematic(self):
        """ota5t.shcomp: M1..M6, nf = 2 each (two single-finger tiles), fins as given."""
        n = nets(Library(ASAP7).layout(ota5t.Ota5t()))
        self.assertEqual(n["devices"], Counter({
            ("nmos", "INP", ("mir", "tail"), 2): 2, ("nmos", "INN", ("OUT", "tail"), 2): 2,      # M1, M2
            ("pmos", "mir", ("VDD", "mir"), 2): 2, ("pmos", "mir", ("OUT", "VDD"), 2): 2,       # M3, M4
            ("nmos", "IBIAS", ("VSS", "tail"), 4): 2, ("nmos", "IBIAS", ("IBIAS", "VSS"), 2): 2}))  # M5, M6

    def test_mos_ports_and_pitch(self):
        lib = Library(ASAP7)
        c = lib.layout(NmosFin(nfin=3, nf=2))
        self.assertEqual(len(c.bundle.sd), 3)
        gates = sorted((s.bbox for s in c.shapes if s.layer == "gate"), key=lambda r: r.l)
        self.assertEqual([g.l for g in gates], [CPP * i + (CPP - GATE_L) // 2 for i in range(4)])
        self.assertTrue(all(g.r - g.l == GATE_L for g in gates))
        act = next(s.bbox for s in c.shapes if s.layer == "active")
        self.assertEqual(act.t - act.b, 3 * FIN_P)
        self.assertEqual(sum(s.layer == "fin" for s in c.shapes), 3)
        self.assertTrue(all(s.layer == "m1" for s in [*c.bundle.sd, c.bundle.g]))

    def test_bad_parameters(self):
        lib = Library(ASAP7)
        for b in (NmosFin(nfin=0), PmosFin(nf=0), NmosFin(vt="hvt"), PtapFin(n=0), ViaStack("m2", "m1")):
            with self.assertRaises(ValueError, msg=b):
                lib.layout(b)


class Drc(unittest.TestCase):
    def setUp(self):
        try:
            self.refused = verify.plugin().Bad
        except FileNotFoundError as e:
            self.skipTest(str(e))

    def check(self, cell, name, marks=None):
        """Each tool that runs here finds nothing in `cell` past `KNOWN`, or at least the rule `marks`."""
        for tool, args in TOOLS.items():
            with self.subTest(name, tool=tool):
                try:
                    out = verify.check(cell, "drc", tool=tool, kit=KIT, top=name, pins={}, **args)
                except self.refused as e:
                    self.skipTest(str(e))
                self.assertIsNotNone(out["clean"], out)
                if marks:
                    self.assertIn(marks, out["by_rule"], out)
                else:
                    self.assertLessEqual(set(out["by_rule"]), KNOWN[tool], out)

    def test_example_cells_clean(self):
        lib = Library(ASAP7)
        for name, blk in (("inverter", cells.Inverter()), ("diff_pair", cells.DiffPair()),
                          ("inverter_1fin", cells.Inverter(1, 1)), ("diff_pair_1fin", cells.DiffPair(1)),
                          *((f"ota5t_{i}", t) for i, t in enumerate(OTAS))):
            self.check(lib.layout(blk), name)

    def test_tile_variants_clean(self):
        """Each tile alone, 1 µm apart in one cell; one tap of each kind for the latch-up rule."""
        lib, top, x = Library(ASAP7), Cell("variants", ASAP7), 0
        blocks = [NmosFin(nfin, nf, vt) for nfin in (1, 2, 4) for nf in (1, 2, 3) for vt in ("rvt", "lvt")]
        blocks += [PmosFin(nfin, nf) for nfin in (1, 3) for nf in (1, 4)]
        blocks += [PtapFin(1, 1), PtapFin(2, 3), NtapFin(1, 1), NtapFin(3, 2)]
        blocks += [ViaStack("m1", "m2"), ViaStack("m2", "m3"), ViaStack("m1", "m3")]
        for b in blocks:
            i = top.instance(lib.layout(b))
            i.transform(Transform("R0", x - i.bbox.l, 0))
            x = i.bbox.r + 1000
        self.check(top, "variants")

    def test_deck_sees_a_planted_error(self):
        lib, top = Library(ASAP7), Cell("bad", ASAP7)
        n = top.instance(lib.layout(NmosFin(2, 1)))
        top.instance(lib.layout(PtapFin(1, 1))).transform(Transform("R0", 0, -200))
        s = n.io.sd[0].bbox
        top.draw(Shape("m1", Rect(s.l - 100, s.b, s.l - 90, s.t)))     # 10 nm wide
        self.check(top, "bad", marks="M1.W.1")


if __name__ == "__main__":
    unittest.main()
