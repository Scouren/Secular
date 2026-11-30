"""`rla.generators`: the four blocks Schemify asks Secular for. The first half needs LayoutRack (the
rules) and no tools; the sign-off half runs each generator's own `verify` (Magic DRC, Netgen LVS
against its reference netlist) and needs the tools:

    PDK_ROOT=~/.volare nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_generators -v'
"""
from __future__ import annotations

import os
import runpy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT.parent / "LayoutRack" / "python")]
if (ROOT.parent / "SpiceRack" / "tools" / "_src.py").exists():
    runpy.run_path(str(ROOT.parent / "SpiceRack" / "tools" / "_src.py"))
os.environ.setdefault("PDK_ROOT", os.path.expanduser("~/.volare"))

from rla import verify as V  # noqa: E402
try:
    from rla import generators as gen  # noqa: E402
except ImportError as e:  # no LayoutRack or no sky130A: the message says which
    raise unittest.SkipTest(str(e)) from None

try:
    import layoutrack  # noqa: E402
    import sprack  # noqa: E402
    SPICE, LAYOUT = sprack.PDK("sky130A"), layoutrack.pdk("sky130A")
    LAYOUT.deck("lvs", "netgen")
except Exception as e:  # noqa: BLE001 - any missing piece of the PDK skips the tool half
    SPICE, WHY = None, f"sky130A via SpiceRack and LayoutRack unavailable: {e}"
else:
    WHY = "magic and netgen not on PATH (run inside nix develop .#check)"
TOOLS = SPICE is not None and V.available()


class Centroid(unittest.TestCase):
    def test_orders(self):
        for (a, b), word in {(2, 2): "ABBA", (1, 2): "BAB", (4, 4): "ABABBABA", (2, 6): "ABBBBBBA", (1, 1): "AB"}.items():
            self.assertEqual(gen.centroid(a, b), word, (a, b))

    def test_even_counts_share_a_centroid(self):
        for a, b in [(2, 2), (4, 4), (2, 6), (4, 8), (6, 6), (1, 2), (3, 2), (5, 4)]:
            w = gen.centroid(a, b)
            self.assertEqual((w.count("A"), w.count("B")), (a, b))
            mid = (len(w) - 1) / 2
            for k in "AB":
                at = [i for i, c in enumerate(w) if c == k]
                self.assertAlmostEqual(sum(at) / len(at), mid, msg=(a, b, w))


class Build(unittest.TestCase):
    def test_ports_and_renaming(self):
        g = gen.diff_pair(w_nm=1000, l_nm=500, units=2)
        self.assertEqual(g.ports, ("da", "db", "ga", "gb", "s", "b"))
        g = gen.diff_pair(w_nm=1000, l_nm=500, units=2, pins={"da": "outp", "b": "vss", "s": "vss"})
        self.assertEqual(g.ports, ("outp", "db", "ga", "gb", "vss"))
        self.assertEqual(len(g.pins["vss"]), 2)          # two ports, one pin net
        self.assertEqual({t for _, nets, _, _ in g.devices for t in nets}, {"outp", "db", "ga", "gb", "vss"})

    def test_reference_devices(self):
        count = lambda g: {nets: n for _, nets, _, n in g.devices}
        self.assertEqual(count(gen.diff_pair(w_nm=1000, l_nm=500, units=4)),
                         {("da", "ga", "s", "b"): 4, ("db", "gb", "s", "b"): 4, ("s", "s", "s", "b"): 2})
        self.assertEqual(count(gen.current_mirror(w_nm=1000, l_nm=500, ref_units=1, out_units=3)),
                         {("ref", "ref", "s", "b"): 1, ("out", "ref", "s", "b"): 3, ("s", "s", "s", "b"): 2})
        self.assertEqual(count(gen.mos_cap(w_nm=1000, l_nm=500, units=5)), {("bot", "top", "bot", "b"): 5})
        self.assertEqual(sum(count(gen.res_array(w_nm=350, l_nm=2000, units=3)).values()), 5)

    def test_every_unit_is_drawn(self):
        for g, n in [(gen.diff_pair(w_nm=1000, l_nm=500, units=2), 6), (gen.mos_cap(w_nm=1000, l_nm=500, units=3), 3),
                     (gen.current_mirror(w_nm=1000, l_nm=500, ref_units=2, out_units=1), 5),
                     (gen.res_array(w_nm=350, l_nm=2000, units=3), 5)]:
            self.assertEqual(sum(u.name.startswith("unit.") for u in g.cell.insts), n, g.kind)

    def test_refusals(self):
        for call, why in [
            (lambda: gen.diff_pair(w_nm=1000, l_nm=500, units=3), "even"),
            (lambda: gen.diff_pair(w_nm=1001, l_nm=500, units=2), "multiple of 5"),
            (lambda: gen.diff_pair(w_nm=1000, l_nm=100, units=2), "150"),
            (lambda: gen.diff_pair(w_nm=100, l_nm=500, units=2), "at least"),
            (lambda: gen.diff_pair(w_nm=1000, l_nm=500, units=2, polarity="x"), "polarity"),
            (lambda: gen.diff_pair(w_nm=1000, l_nm=500, units=200), "units"),
            (lambda: gen.diff_pair(w_nm=1000, l_nm=500, units=2, cell="a b"), "letters"),
            (lambda: gen.diff_pair(w_nm=1000, l_nm=500, units=2, pins={"zz": "x"}), "no port zz"),
            (lambda: gen.current_mirror(w_nm=1000, l_nm=500, ref_units=0, out_units=1), "each device"),
            (lambda: gen.mos_cap(w_nm=1000, l_nm=500, units=0), "units"),
            (lambda: gen.res_array(w_nm=400, l_nm=2000, units=2), "one of"),
            (lambda: gen.res_array(w_nm=350, l_nm=100, units=2), "at least w"),
            (lambda: gen.generate("nope"), "generators"),
        ]:
            with self.assertRaises((ValueError, KeyError), msg=why) as cm:
                call()
            self.assertIn(why, str(cm.exception))


@unittest.skipUnless(TOOLS, WHY)
class SignOff(unittest.TestCase):
    """Each generator's layout is DRC clean (Magic) and matches its reference netlist (Netgen)."""

    def check(self, g):
        out = g.verify(LAYOUT, SPICE)
        self.assertEqual(out["drc"]["count"], 0, f"{g.kind}: {out['drc']['by_rule']} ({out['workdir']})")
        self.assertTrue(out["lvs"]["match"], f"{g.kind}: {out['lvs']['final']} {out['lvs']['mismatches']} ({out['workdir']})")

    def test_diff_pair(self):
        for pol in "np":
            with self.subTest(polarity=pol):
                self.check(gen.diff_pair(w_nm=1000, l_nm=500, units=2, polarity=pol, cell="dp"))

    def test_current_mirror(self):
        for pol in "np":
            with self.subTest(polarity=pol):
                self.check(gen.current_mirror(w_nm=1000, l_nm=1000, ref_units=1, out_units=2, polarity=pol, cell="cm"))

    def test_mos_cap(self):
        for pol in "np":
            with self.subTest(polarity=pol):
                self.check(gen.mos_cap(w_nm=1000, l_nm=500, units=3, polarity=pol, cell="cap"))

    def test_res_array(self):
        self.check(gen.res_array(w_nm=350, l_nm=2000, units=3, cell="ra"))

    def test_renamed_pins_reach_the_gds(self):
        g = gen.diff_pair(w_nm=1000, l_nm=500, units=2, cell="dp", pins={"da": "outp", "db": "outn", "ga": "inp", "gb": "inn", "s": "tail", "b": "vss"})
        self.check(g)


if __name__ == "__main__":
    unittest.main()
