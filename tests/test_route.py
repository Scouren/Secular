"""Relative routing: slice 1, the templates and `either`.

Run: PYTHONPATH=python python3 -m unittest tests.test_route   (RLA_CORE=ref for the reference core)
"""
import importlib.util
import json
import random
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "python"),
                 str(Path(__file__).resolve().parents[2] / "LayoutRack" / "python")]

import rla  # noqa: E402
from rla import (E, N, W, Point, Shape, Span, Rect, Transform, mid, nm, um, vec,  # noqa: E402
                 _core, _ref)
try:
    from rla.sky130 import SKY130  # noqa: E402
except ImportError as e:  # no LayoutRack or no sky130A: the message says which
    raise unittest.SkipTest(str(e)) from None

U = 100 * nm


def line_after() -> int:
    """The line number of the caller's next line."""
    return sys._getframe(1).f_lineno + 1


def pin(name="p", layer="met1", net="N", size=4 * U):
    c = rla.Cell(f"pin_{name}", SKY130)
    c.bundle = rla.Bundle(p=c.rect(name, size, size, layer=layer, net=net))
    return c


def tile(w, name):
    """A stand-in transistor tile: two li1 source/drain stripes and a poly gate."""
    c = rla.Cell(name, SKY130)
    c.rect("diff", 750 * nm, w, layer="diff")
    s0 = c.rect("sd0", 170 * nm, w, layer="li1")
    s1 = c.rect("sd1", 170 * nm, w, at=c.origin + vec(580 * nm, 0), layer="li1")
    g = c.rect("g", 150 * nm, w + 260 * nm, at=c.origin + vec(300 * nm, -130 * nm), layer="poly")
    c.bundle = rla.Bundle(sd=[s0, s1], g=[g])
    return c


def inverter_eager(nw, pw):
    cell = rla.Cell("inv", SKY130)
    n = cell.instance(tile(nw, "n"), "nmos").transform(Transform.reflect_vert())
    p = cell.instance(tile(pw, "p"), "pmos")
    p.align("above", n, 600 * nm)
    p.align("left", n)
    ni, pi = n.io, p.io
    for name, a, b, layer in (("dout", ni.sd[1], pi.sd[1], "li1"), ("din", ni.g[0], pi.g[0], "poly")):
        r = Rect.from_spans(a.bbox.hspan(), Span(a.bbox.b, b.bbox.t))
        cell.draw(Shape(layer, r, net=name, name=name))
    return cell


def inverter_relational(nw, pw):
    cell = rla.Cell("inv", SKY130)
    n = cell.instance(tile(nw, "n"), "nmos").transform(Transform.reflect_vert()).free()
    p = cell.instance(tile(pw, "p"), "pmos").free()
    cell.require(p.bottom == n.top + 600 * nm, p.left == n.left)
    np, pp = n.ports, p.ports
    dout = cell.strap("dout", np.sd[1], pp.sd[1], layer="li1", net="dout")
    cell.strap("din", np.g[0], pp.g[0], layer="poly", net="din")
    cell.solve()
    return cell, n, p, dout


def values(pt: Point):
    return tuple(int(v) for v in pt.values())


# ------------------------------------------------------------------ slice 1


class Slice1(unittest.TestCase):
    def test_ports_are_symbolic_until_solved(self):
        c = rla.Cell("t", SKY130)
        i = c.instance(pin(), "i").free()
        self.assertTrue(i.ports.p.left.terms)
        with self.assertRaises(rla.UnsolvedRead):
            i.ports.p.left.value
        c.require(i.ll == c.origin + vec(1 * um, 0))
        c.solve()
        self.assertEqual(i.ports.p.left.value, 1000)
        self.assertEqual(i.ports.p.layer, "met1")

    def test_relational_inverter_flattens_like_eager(self):
        for nw in (1.2 * um, 2.0 * um):
            cell, *_ = inverter_relational(nw, 2 * nw)
            self.assertEqual(rla.flatten(cell), rla.flatten(inverter_eager(nw, 2 * nw)))

    def test_mutation_keeps_dout_spanning_the_contacts(self):
        for nw in (1.2 * um, 2.0 * um):
            _, n, p, dout = inverter_relational(nw, 1.8 * um)
            self.assertEqual(dout.shape.bbox.b, n.io.sd[1].bbox.b)
            self.assertEqual(dout.shape.bbox.t, p.io.sd[1].bbox.t)
            self.assertEqual(dout.shape.bbox.hspan().lo, n.io.sd[1].bbox.l)

    def test_z_jog_collapses_when_ports_align(self):
        def build(dy):
            c = rla.Cell("z", SKY130)
            a = c.rect("a", 4 * U, 4 * U, layer="met1")
            b = c.instance(pin(), "b").free()
            c.require(b.left == a.right + 20 * U, b.cy == a.cy + dy)
            jog = c.free("jog", "x")
            c.require(jog == mid(a.cx, b.ports.p.cx))
            z = c.route("z", at=a.center, legs=rla.Z(b.ports.p.center, jog), layer="met1", width=2 * U,
                        end=b.ports.p)
            c.solve()
            self.assertEqual(values(z.end), values(b.ports.p.center))
            return z.shape.geom.points
        self.assertEqual(len(build(20 * U)), 4)
        self.assertEqual(build(0 * U), [(200, 200), (2600, 200)])

    def test_solved_positions_are_on_the_grid(self):
        c = rla.Cell("g", SKY130)
        a = c.rect("a", 1 * um, 1 * um, layer="met1")
        p = c.instance(pin()).free()
        c.require(p.left >= a.right + 3 * nm, p.bottom == a.bottom)
        c.solve()
        self.assertEqual((p.left - a.right).length(), 5 * nm)

    def test_off_grid_names_the_users_line(self):
        c = rla.Cell("g", SKY130)
        a = c.rect("a", 1 * um, 1 * um, layer="met1")
        p = c.instance(pin()).free()
        line = line_after()
        c.require(p.left == a.right + 3 * nm, p.bottom == a.bottom)
        with self.assertRaisesRegex(rla.OffGrid, rf"test_route\.py:{line}\b"):
            c.solve()

    def test_infeasible_names_the_route_line(self):
        c = rla.Cell("g", SKY130)
        a = c.rect("a", 4 * U, 4 * U, layer="met1")
        b = c.instance(pin()).free()
        c.require(b.right <= a.left, b.bottom == a.bottom)
        line = line_after()
        c.route("w", at=a.center, legs=[E(b.ports.p.cx)], layer="met1", width=2 * U)
        with self.assertRaisesRegex(rla.Infeasible, rf"test_route\.py:{line}\b"):
            c.solve()

    def test_three_variable_row_is_unsupported_with_core(self):
        c = rla.Cell("g", SKY130)
        p, q = c.instance(pin()).free(), c.instance(pin()).free()
        j = c.free("j", "x", disp=True)
        c.require(j >= 0 * nm, p.bottom == c.origin.y, q.bottom == c.origin.y)
        line = line_after()
        c.require(q.left - p.left >= j)
        with self.assertRaisesRegex(rla.Unsupported, rf"test_route\.py:{line}\b"):
            c.solve()
        rows = {"vars": ["a", "b", "c"], "rows": [{"id": "t", "kind": "ge", "terms": [[0, 1], [1, 1], [2, -1]],
                                                   "const": 0}]}
        out = rla.solve_rows(rows)
        self.assertEqual((out["status"], out["core"]), ("unsupported", ["t"]))

    def test_unbound_free_variable(self):
        c = rla.Cell("g", SKY130)
        c.free("jog", "y")
        with self.assertRaisesRegex(rla.Unsupported, "jog unbound"):
            c.solve()

    def test_route_rows_pure_tier(self):
        x = rla.Cell("g", SKY130).free("x", "x")
        pts, rows, length = rla.route_rows(Point(rla.Lin("x", "pos"), rla.Lin("y", "pos")), [E(x), N(2 * U), W(0 * nm)])
        self.assertEqual(len(pts), 4)
        self.assertEqual(len(rows.rows), 3)
        self.assertEqual(length.terms, {next(iter(x.terms)): 1})
        self.assertEqual(length.const, 200)


# --------------------------------------------------------------- templates


class Templates(unittest.TestCase):
    def test_l_and_u(self):
        c = rla.Cell("t", SKY130)
        a = c.rect("a", 4 * U, 4 * U, layer="met1")
        b = c.rect("b", 4 * U, 4 * U, at=a.center + vec(10 * U, 0), own="center", layer="met1")
        r = c.route("l", at=a.center, legs=rla.L(b.center + vec(0, 6 * U)), layer="met1", width=2 * U)
        self.assertEqual(r.shape.geom.points, [(200, 200), (1200, 200), (1200, 800)])
        jog = c.free("over", "y")
        c.require(jog >= a.top + 4 * U)
        u = c.route("u", at=a.center, legs=rla.U(b.center, jog), layer="met2", width=2 * U, end=b)
        c.solve()
        self.assertEqual(u.shape.geom.points, [(200, 200), (200, 800), (1200, 800), (1200, 200)])

    def test_via_legs_and_requests(self):
        c = rla.Cell("t", SKY130)
        spec = rla.ViaSpec(cut=150 * nm, space=170 * nm, enclosure=50 * nm, layer="via")
        r = c.route("v", at=c.origin, legs=[E(2 * um), rla.Via("met2", spec), N(2 * um)], layer="met1",
                    width=400 * nm)
        self.assertEqual([(s.layer, s.geom.points) for s in r.shapes],
                         [("met1", [(0, 0), (2000, 0)]), ("met2", [(2000, 0), (2000, 2000)])])
        self.assertEqual(len(c.groups["v.v0"].members), 1)
        self.assertEqual(c.groups["v.v0"].members[0].bbox, Rect(1925, -75, 2075, 75))
        i = c.instance(pin(size=1 * um)).free()
        c.require(i.ll == c.origin + vec(5 * um, 0))
        c.via("drop", at=i.ports.p.center, lo="met1", hi="met2", spec=spec, size=400 * nm)
        self.assertNotIn("drop", c.groups)
        c.solve()
        self.assertEqual(c.groups["drop"].members[0].bbox, Rect(5425, 425, 5575, 575))

    def test_mesh_over_free_region(self):
        c = rla.Cell("t", SKY130)
        core = c.instance(pin(size=2 * um), "core").free()
        c.require(core.ll == c.origin + vec(1 * um, 1 * um))
        spec = rla.ViaSpec(cut=150 * nm, space=170 * nm, enclosure=50 * nm, layer="via3")
        m = c.mesh("pdn", region=core, pitch=1 * um, width=400 * nm, layers=("met3", "met4"), net="VDD",
                   via=spec, margin=500 * nm)
        c.solve()
        self.assertEqual([r.shape.geom.points for r in m["v"]], [[(1500, 1000), (1500, 3000)],
                                                                  [(2500, 1000), (2500, 3000)]])
        self.assertEqual(len(m["vias"]), 4)
        self.assertEqual(c.groups["pdn.c1.1"].members[0].bbox, Rect(2425, 2425, 2575, 2575))

    def test_comb_and_bus(self):
        c = rla.Cell("t", SKY130)
        x0 = c.free("x0", "x")
        c.require(x0 == c.origin.x)
        trunk = c.route("trunk", at=Point(x0, rla.Lin("y", "pos")), legs=[E(32 * U)], layer="met1",
                        width=4 * U, net="BIAS")
        taps = [c.instance(pin(), f"t{i}").free() for i in range(4)]
        for i, t in enumerate(taps):
            c.require(t.ports.p.center == Point(rla.Lin("x", "pos", {}, (6 + 7 * i) * 100), rla.Lin("y", "pos", {}, 1000)))
        branches = c.comb("branch", trunk=trunk, to=[t.ports.p for t in taps], width=2 * U)
        starts = [Point(c.free(f"sx{i}", "x"), c.free(f"sy{i}", "y")) for i in range(3)]
        bus = [c.route(f"b{i}", at=p, legs=[E(10 * U)], layer="met2", width=2 * U, net=f"B{i}")
               for i, p in enumerate(starts)]
        tracks = rla.Tracks(c.free("t0", "y"), 5 * U)
        c.require(tracks.start == c.origin.y + 20 * U, *(p.x == c.origin.x for p in starts))
        c.bus(bus, tracks)
        c.solve()
        for b, t in zip(branches, taps):
            self.assertEqual(values(b.start), (int(t.ports.p.cx.value), 0))
            self.assertEqual(values(b.end), values(t.ports.p.center))
        self.assertEqual([r.shape.geom.points[0][1] for r in bus], [2000, 2500, 3000])

    def test_strap_axis_x(self):
        c = rla.Cell("t", SKY130)
        a = c.rect("a", 2 * U, 4 * U, layer="li1")
        b = c.instance(pin(layer="li1")).free()
        c.require(b.left == a.right + 10 * U, b.bottom == a.bottom)
        s = c.strap("s", a, b.ports.p, layer="li1", axis="x")
        c.solve()
        self.assertEqual(s.shape.bbox, Rect(0, 0, 1600, 400))

    def test_checks_wait_for_the_geometry_module(self):
        c = rla.Cell("t", SKY130)
        c.route("a", at=c.origin, legs=[E(4 * U)], layer="met2", width=2 * U, net="A")
        c.require(rla.spacing("met2", 280 * nm))
        if importlib.util.find_spec("rla.check") is None:
            with self.assertRaisesRegex(NotImplementedError, "rla.check"):
                c.solve()
        with self.assertRaises(TypeError):
            bool(rla.star_only("A", c.origin))


# ------------------------------------------------------------------ either


class Either(unittest.TestCase):
    def setup(self):
        c = rla.Cell("t", SKY130)
        a = c.rect("a", 1 * um, 1 * um, layer="met1")
        p = c.instance(pin()).free()
        c.require(p.bottom == a.bottom)
        return c, a, p

    def test_first_feasible_in_declaration_order(self):
        c, a, p = self.setup()
        e = c.either(p.left >= a.right + 1 * um, p.right <= a.left - 1 * um)
        c.solve()
        self.assertEqual(e.chosen, 0)
        c, a, p = self.setup()
        c.require(p.right <= a.right)
        e = c.either([p.left >= a.right + 1 * um], [p.right <= a.left - 1 * um, p.right >= a.left - 2 * um])
        c.solve()
        self.assertEqual(e.chosen, 1)
        self.assertGreaterEqual((a.left - p.right).length(), 1 * um)

    def test_exhausted_and_infeasible_name_the_either(self):
        c, a, p = self.setup()
        c.require(p.right <= a.right)
        line = line_after()
        c.either(p.left >= a.right + 1 * um, p.right <= a.left - 1 * um)
        with self.assertRaisesRegex(rla.Exhausted, rf"test_route\.py:{line}\b"):
            c.solve(tries=1)
        c, a, p = self.setup()
        c.require(p.left >= a.left, p.right <= a.right)
        line = line_after()
        c.either(p.left >= a.right + 1 * um, p.right <= a.left - 1 * um)
        with self.assertRaisesRegex(rla.Infeasible, rf"test_route\.py:{line}\b"):
            c.solve()


def row(rid, kind, terms, const):
    return {"id": rid, "kind": kind, "terms": terms, "const": const}


EITHER_FIXTURES = [
    {"vars": ["a"], "rows": [row("lo", "ge", [[0, 1]], -5)],
     "either": [{"id": "e", "alts": [[row("a1", "ge", [[0, -1]], 2)], [row("a2", "eq", [[0, 1]], -9)]]}]},
    {"vars": ["a"], "rows": [row("lo", "ge", [[0, 1]], -5)], "tries": 1,
     "either": [{"id": "e", "alts": [[row("a1", "ge", [[0, -1]], 2)], [row("a2", "eq", [[0, 1]], -9)]]}]},
    {"vars": ["a", "b"], "rows": [], "either": [
        {"id": "e0", "alts": [[row("x", "eq", [[0, 2], [1, -2]], -3)], [row("y", "ge", [[0, 1], [1, -1]], 0)]]},
        {"id": "e1", "alts": [[], [row("z", "ge", [[1, 1]], 1)]]}]},
    {"vars": [], "rows": [], "either": [{"id": "e", "alts": []}]},                                  # BadRow
    {"vars": ["a"], "rows": [], "tries": 0, "either": []},                                         # BadRow
    {"vars": ["a"], "rows": [], "either": [{"id": "e", "alts": [[row("q", "eq", [[4, 1]], 0)]]}]},  # BadRow var
]


def random_either(rng):
    n = rng.randint(1, 4)

    def rrow(rid):
        kind = "eq" if rng.random() < 0.3 else "ge"
        if rng.random() < 0.5 and n >= 2:
            a, b = rng.sample(range(n), 2)
            k = rng.choice([1, 1, 2])
            terms = [[a, k], [b, -k]]
        else:
            terms = [[rng.randrange(n), rng.choice([1, -1, 2, -3])] for _ in range(rng.randint(0, 2))]
        return row(rid, kind, terms, rng.randint(-9, 9))
    req = {"vars": [f"v{i}" for i in range(n)], "rows": [rrow(f"r{i}") for i in range(rng.randint(0, 4))],
           "either": [{"id": f"e{g}", "alts": [[rrow(f"e{g}.{a}.{k}") for k in range(rng.randint(0, 2))]
                                               for a in range(rng.randint(1, 3))]}
                      for g in range(rng.randint(0, 3))]}
    if rng.random() < 0.6:
        req["tries"] = rng.randint(1, 6)
    return req


class EitherDiff(unittest.TestCase):
    """`_core.solve` against `_ref.solve` on `either` requests."""

    def same(self, req):
        text = json.dumps(req)
        outs = []
        for fn in (_ref.solve, _core.solve):
            try:
                outs.append(("ok", json.loads(fn(text))))
            except ValueError as e:
                outs.append(("err", str(e)))
        self.assertEqual(outs[0], outs[1], text)
        return outs[0]

    def test_fixtures(self):
        got = [self.same(r) for r in EITHER_FIXTURES]
        self.assertEqual(got[0][1]["chosen"], [1])
        self.assertEqual(got[1][1]["status"], "exhausted")
        self.assertEqual(got[2][1]["chosen"], [1, 0])
        self.assertEqual([g[0] for g in got[3:]], ["err"] * 3)

    def test_random(self):
        rng = random.Random(20261128)
        seen = set()
        for _ in range(500):
            ok, out = self.same(random_either(rng))
            seen.add(out["status"] if ok == "ok" else out.split(":")[0])
        for want in ("satisfied", "infeasible", "exhausted", "unsupported"):
            self.assertIn(want, seen)


if __name__ == "__main__":
    unittest.main()
