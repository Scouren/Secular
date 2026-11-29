"""Regions, connectivity and rule checks through the Python API (README rows 4-6),
and the routing constructors `rla.spacing` / `rla.differential` / `rla.star_only`
evaluated end to end through `rla.check.evaluate`.

Run: PYTHONPATH=python python3 -m unittest tests.test_geometry -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT.parent / "LayoutRack" / "python")]

import rla  # noqa: E402
from rla import E, N, W, Rect, Shape, Violated, nm, um  # noqa: E402
from rla import check, connect, region  # noqa: E402
try:
    from rla.sky130 import SKY130  # noqa: E402
except ImportError as e:  # no LayoutRack or no sky130A: the message says which
    raise unittest.SkipTest(str(e)) from None

U = 100 * nm


def box(s):
    g = s.geom
    return (g.l, g.b, g.r, g.t)


class Regions(unittest.TestCase):
    def test_contour_guard_ring_around_an_l_block(self):
        # L = 1000x400 bar + 400x1000 bar sharing the corner; ring 200 wide at clearance 100.
        block = [Shape("diff", Rect(0, 0, 1000, 400)), Shape("diff", Rect(0, 0, 400, 1000))]
        ring = region.subtract(region.offset(block, 300 * nm), region.offset(block, 100 * nm), layer="tap")
        # Grown L by d: two (1000+2d)x(400+2d) bars less their (400+2d)^2 overlap.
        def grown(d):
            return 2 * (1000 + 2 * d) * (400 + 2 * d) - (400 + 2 * d) ** 2
        self.assertEqual(region.area(ring), grown(300) - grown(100))
        self.assertEqual(sum((r.r - r.l) * (r.t - r.b) for r in (s.geom for s in ring)), grown(300) - grown(100))
        self.assertTrue(all(isinstance(s.geom, Rect) and s.layer == "tap" for s in ring))  # holed: rectangles
        poly = region.native("difference", region.offset(block, 300 * nm), region.offset(block, 100 * nm))["polygons"]
        self.assertEqual(len(poly), 1)
        outer, hole = poly[0]
        self.assertEqual(outer, [[-300, -300], [1300, -300], [1300, 700], [700, 700], [700, 1300], [-300, 1300]])
        self.assertEqual(hole[0], [-100, -100])  # clockwise from its lowest-left vertex
        self.assertEqual(hole[1], [-100, 1100])
        # The ring keeps its clearance: nothing of it within 100 nm of the block.
        self.assertEqual(region.intersect(ring, region.offset(block, 100 * nm)), [])
        c = rla.Cell("guard", SKY130)
        drawn = region.draw(c, "g", ring, net="VSS")
        self.assertEqual([s.name for s in drawn], [f"g.{i}" for i in range(len(ring))])

    def test_shrink_and_union_of_an_l(self):
        block = [Shape("met1", Rect(0, 0, 1000, 400)), Shape("met1", Rect(0, 0, 400, 1000))]
        (u,) = region.union(block)
        self.assertEqual(u.geom.points, [(0, 0), (1000, 0), (1000, 400), (400, 400), (400, 1000), (0, 1000)])
        (s,) = region.offset(block, -100 * nm)
        self.assertEqual(s.geom.points, [(100, 100), (900, 100), (900, 300), (300, 300), (300, 900), (100, 900)])
        (r,) = region.union([Rect(0, 0, 10, 10)])
        self.assertEqual(r.geom, Rect(0, 0, 10, 10))

    def test_density_counts_overlap_once(self):
        # a and b overlap by 5: union area 150 in a 20x10 window = 3/4 (counted once, not 200).
        a, b = Shape("met1", Rect(0, 0, 10, 10)), Shape("met1", Rect(5, 0, 15, 10))
        window = Rect(0, 0, 20, 10)
        covered = region.area(region.intersect([a, b], [window]))
        self.assertEqual(covered, 150)
        self.assertEqual(f"{covered}/{(window.r - window.l) * (window.t - window.b)}", "150/200")
        self.assertEqual(covered * 4, 3 * 200)

    def test_non_manhattan_is_unsupported(self):
        tri = Shape("met1", rla.Polygon([(0, 0), (10, 10), (10, 0)]), name="tri")
        with self.assertRaisesRegex(rla.Unsupported, "polygon tri edge .* not Manhattan"):
            region.union([tri])


class Connectivity(unittest.TestCase):
    def test_port_only_conductor_joins_its_pieces(self):
        # Two unlabelled met1 bars, bridged only by the cell's port shape "A".
        c = rla.Cell("t", SKY130)
        c.rect("l", 400 * nm, 200 * nm, layer="met1")
        c.rect("r", 400 * nm, 200 * nm, at=c.origin + rla.vec(600 * nm, 0), layer="met1")
        c.bundle["A"] = Shape("met1", Rect(300, 0, 700, 200))
        out = connect.extract(c)
        self.assertEqual(out["components"], [{"shapes": ["l", "r", "port.A"], "nets": ["A"]}])
        self.assertEqual(out["nets"], {"A": [0]})
        # Without the port the bars are two unlabelled pieces.
        self.assertEqual(len(connect.extract(rla.flatten(c))["components"]), 2)

    def test_edge_touch_is_contact(self):
        rows = [Shape("met1", Rect(0, 0, 10, 10), net="A", name="a").row(),
                Shape("met1", Rect(10, 0, 20, 10), name="b").row()]
        self.assertEqual(connect.extract(rows)["components"], [{"shapes": ["a", "b"], "nets": ["A"]}])
        self.assertEqual(len(connect.extract(rows, touch=False)["components"]), 2)

    def test_a_short_and_an_open(self):
        c = rla.Cell("t", SKY130)
        c.rect("a", 1 * um, 200 * nm, layer="met1", net="A")
        c.rect("b", 1 * um, 200 * nm, at=c.origin + rla.vec(0, 100 * nm), layer="met2", net="B")
        c.rect("v", 150 * nm, 150 * nm, at=c.origin + rla.vec(100 * nm, 50 * nm), layer="via")  # joins A and B
        c.rect("a2", 1 * um, 200 * nm, at=c.origin + rla.vec(3 * um, 0), layer="met1", net="A")  # A again, apart
        out = connect.extract(c)
        self.assertEqual(out["shorts"], [0])
        self.assertEqual(out["components"][0], {"shapes": ["a", "b", "v"], "nets": ["A", "B"]})
        self.assertEqual(out["opens"], ["A"])
        self.assertEqual(out["nets"], {"A": [0, 1], "B": [0]})

    def test_a_floating_gate(self):
        c = rla.Cell("t", SKY130)
        c.rect("g", 150 * nm, 1 * um, layer="poly")
        c.rect("lc", 170 * nm, 170 * nm, at=c.origin + rla.vec(0, 1200 * nm), layer="poly")
        c.rect("con", 170 * nm, 170 * nm, at=c.origin + rla.vec(0, 1200 * nm), layer="licon1")
        c.rect("li", 170 * nm, 500 * nm, at=c.origin + rla.vec(0, 1200 * nm), layer="li1", net="G")
        out = connect.extract(c)
        self.assertEqual(out["floating"], [0])  # g: poly, unlabelled, touches nothing
        self.assertEqual(out["components"][0]["shapes"], ["g"])
        self.assertEqual(out["components"][1], {"shapes": ["lc", "con", "li"], "nets": ["G"]})

    def test_devices_are_not_conductors(self):
        # Each pair of labelled terminals touches one conductor that a device layer crosses:
        # a MOS channel (poly over diff), a resistor body (polyres over poly), a MIM plate
        # (met3 bottom, capm, via3 inside it up to met4: Magic's mimcc, capm to met4).
        rect = lambda name, layer, box, net=None: Shape(layer, Rect(*box), net=net, name=name).row()
        rows = [rect("d", "diff", (0, 0, 1000, 400)), rect("g", "poly", (425, -100, 575, 500)),
                rect("cs", "licon1", (100, 100, 270, 270)), rect("s", "li1", (100, 100, 270, 270), "S"),
                rect("cd", "licon1", (730, 100, 900, 270)), rect("dr", "li1", (730, 100, 900, 270), "D"),
                rect("r", "poly", (0, 2000, 2000, 2400)), rect("body", "polyres", (500, 1900, 1500, 2500)),
                rect("ca", "licon1", (100, 2100, 270, 2270)), rect("a", "li1", (100, 2100, 270, 2270), "A"),
                rect("cb", "licon1", (1730, 2100, 1900, 2270)), rect("b", "li1", (1730, 2100, 1900, 2270), "B"),
                rect("m3", "met3", (0, 4000, 3000, 7000), "N"), rect("plate", "capm", (500, 4500, 2500, 6500)),
                rect("v", "via3", (1000, 5000, 1200, 5200)), rect("m4", "met4", (500, 4500, 2500, 6500), "P")]
        out = connect.extract(rows)
        self.assertEqual(out["shorts"], [])
        self.assertEqual(sorted(out["nets"]), ["A", "B", "D", "N", "P", "S"])
        names = {s for c in out["components"] for s in c["shapes"]}
        self.assertLessEqual({"d#0", "d#1", "r#0", "r#1"}, names)           # the split pieces
        self.assertIn({"shapes": ["plate", "v", "m4"], "nets": ["P"]}, out["components"])   # v: mimcc
        # Without the device layers the same conductors short each pair.
        bare = [r for r in rows if r["layer"] not in ("poly", "polyres", "capm")]
        bare += [rect("r", "poly", (0, 2000, 2000, 2400))]
        self.assertEqual(len(connect.extract(bare)["shorts"]), 3)


class Checks(unittest.TestCase):
    def test_kernels_report_status_offenders_and_values(self):
        rows = [Shape("met1", Rect(0, 0, 1000, 140), net="A", name="a").row(),
                Shape("met1", Rect(0, 240, 1000, 380), net="B", name="b").row(),
                Shape("met1", Rect(0, 600, 1000, 700), net="C", name="thin").row()]
        sp, wd = check.run(rows, [check.spacing("met1", 140 * nm), check.width("met1", 140 * nm)])
        self.assertEqual((sp["status"], sp["offenders"]), ("violated", [{"shapes": ["a", "b"], "value": 100}]))
        self.assertEqual(wd["status"], "violated")
        self.assertEqual(wd["offenders"], [{"shapes": ["thin"], "value": 100}])
        (ok,) = check.run(rows, [check.spacing("met1", 100 * nm)])
        self.assertEqual((ok["status"], ok["measured"]), ("satisfied", None))

    def test_em_floor_is_unknown_without_a_current(self):
        rows = [Shape("met1", Rect(0, 0, 10000, 300), net="VDD", name="vdd").row(),
                Shape("met1", Rect(0, 1000, 10000, 1300), net="OUT", name="out").row()]
        limits = {"met1": 1e-3}  # A per um of width
        facts = check.Facts(currents={"VDD": 2e-4}, classes={"VDD": "power", "OUT": "signal"})
        self.assertEqual(check.em_width_floor(facts, limits), {"OUT": {"met1": None}, "VDD": {"met1": 200}})
        by_net = {r["net"]: r for r in check.em_width(rows, facts, limits)}
        self.assertEqual(by_net["OUT"]["status"], "unknown")      # no current: never "satisfied"
        self.assertEqual(by_net["VDD"]["status"], "satisfied")    # 300 nm >= 200 nm
        hot = check.Facts(currents={"VDD": 5e-4, "OUT": 1e-5})
        by_net = {r["net"]: r for r in check.em_width(rows, hot, limits)}
        self.assertEqual((by_net["VDD"]["status"], by_net["VDD"]["floor"]), ("violated", 500))
        self.assertEqual(by_net["OUT"]["status"], "satisfied")
        self.assertEqual(facts.nets("power"), ["VDD"])

    def test_route_kernels_are_unknown_without_inputs(self):
        rows = [Shape("met1", Rect(0, 0, 100, 10), net="A", name="a").row()]
        res = check.run(rows, [check.signature("A", "B"), check.shield_cover("Z", "A", 50 * nm),
                               check.star_only("Z", Rect(0, 0, 1, 1))])
        self.assertEqual([r["status"] for r in res], ["unknown"] * 3)


class RouteChecks(unittest.TestCase):
    """`rla.spacing`, `rla.differential`, `rla.star_only` through `cell.solve()`."""

    def test_spacing(self):
        for gap, ok in ((3 * U, True), (2 * U, False)):
            c = rla.Cell("t", SKY130)
            a = c.route("a", at=c.origin, legs=[E(20 * U)], layer="met2", width=2 * U, net="A")
            c.route("b", at=a.start + rla.vec(0, gap + 2 * U), legs=[E(20 * U)], layer="met2", width=2 * U, net="B")
            c.require(rla.spacing("met2", 280 * nm))
            if ok:
                c.solve()
            else:
                with self.assertRaises(Violated):
                    c.solve()

    def test_differential(self):
        for extra, ok in ((0, True), (2 * U, False)):
            c = rla.Cell("t", SKY130)
            p = c.route("p", at=c.origin, legs=[E(30 * U)], layer="met1", width=2 * U, net="P")
            legs = [E(30 * U)] + ([N(extra)] if extra else [])
            n = c.route("n", at=c.origin + rla.vec(0, 6 * U), legs=legs, layer="met1", width=2 * U, net="N")
            c.require(rla.differential(p, n))
            if ok:
                c.solve()
            else:
                with self.assertRaises(Violated):
                    c.solve()

    def test_star_only(self):
        for bridged in (False, True):
            c = rla.Cell("t", SKY130)
            for name, leg in (("e", E(20 * U)), ("n", N(20 * U)), ("w", W(20 * U))):
                c.route(name, at=c.origin, legs=[leg], layer="met1", width=2 * U, net="A")
            if bridged:  # e and n also meet far from the root
                c.route("x", at=c.origin + rla.vec(20 * U, 0), legs=[N(20 * U), W(20 * U)], layer="met1",
                        width=2 * U, net="A")
            c.require(rla.star_only("A", c.origin, halo=3 * U))
            if bridged:
                with self.assertRaises(Violated):
                    c.solve()
            else:
                c.solve()


if __name__ == "__main__":
    unittest.main()
