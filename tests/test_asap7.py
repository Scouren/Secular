"""ASAP7 tiles; KLayout DRC with the OpenROAD-flow-scripts deck when it is reachable.

    PYTHONPATH=python python3 -m unittest tests.test_asap7 -v
    ASAP7_ROOT=.../ORFS/flow/platforms/asap7 nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_asap7 -v'

The DRC cases run `$ASAP7_ROOT/drc/asap7.lydrc` (LayoutRack's variable for the ORFS platform
directory) with `klayout -b`, and skip without either. Every tile variant and both example
cells must come back with no violation; a cell with a planted m1 width error must not.
(The deck's M1.S.* checks miss a 10 nm gap between two 18 x 54 nm lines, so the plant is a width.)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "python"), os.path.join(ROOT, "examples", "asap7")]

from rla import Cell, Library, Rect, Shape, Transform  # noqa: E402
from rla.asap7 import ASAP7, CPP, FIN_P, GATE_L, NmosFin, NtapFin, PmosFin, PtapFin, ViaStack  # noqa: E402
from rla.verify import write_gds  # noqa: E402
import cells  # noqa: E402  examples/asap7/cells.py

DECK = os.path.join(os.environ.get("ASAP7_ROOT", ""), "drc", "asap7.lydrc")
KLAYOUT = shutil.which("klayout")


def drc(cell, name: str) -> list[str]:
    """The categories of every violation the deck reports for `cell`."""
    with tempfile.TemporaryDirectory() as d:
        gds, rdb = os.path.join(d, f"{name}.gds"), os.path.join(d, f"{name}.lyrdb")
        write_gds(cell, gds, name, {})
        subprocess.run([KLAYOUT, "-b", "-r", DECK, "-rd", f"in_gds={gds}", "-rd", f"report_file={rdb}"],
                       check=True, capture_output=True)
        return [i.findtext("category").strip("'") for i in ET.parse(rdb).getroot().iter("item")]


class Tiles(unittest.TestCase):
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


@unittest.skipUnless(KLAYOUT and os.path.exists(DECK), "needs klayout on PATH and ASAP7_ROOT (ORFS flow/platforms/asap7)")
class Drc(unittest.TestCase):
    def test_example_cells_clean(self):
        lib = Library(ASAP7)
        for name, blk in (("inverter", cells.Inverter()), ("diff_pair", cells.DiffPair()),
                          ("inverter_1fin", cells.Inverter(1, 1)), ("diff_pair_1fin", cells.DiffPair(1))):
            with self.subTest(name):
                self.assertEqual(drc(lib.layout(blk), name), [])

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
        self.assertEqual(drc(top, "variants"), [])

    def test_deck_sees_a_planted_error(self):
        lib, top = Library(ASAP7), Cell("bad", ASAP7)
        n = top.instance(lib.layout(NmosFin(2, 1)))
        top.instance(lib.layout(PtapFin(1, 1))).transform(Transform("R0", 0, -200))
        s = n.io.sd[0].bbox
        top.draw(Shape("m1", Rect(s.l - 100, s.b, s.l - 90, s.t)))     # 10 nm wide
        self.assertIn("M1.W.1", drc(top, "bad"))


if __name__ == "__main__":
    unittest.main()
