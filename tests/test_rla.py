"""rla API: units, typed positions, eager and relational placement, registry.

Run: PYTHONPATH=python python3 -m unittest tests.test_rla   (RLA_CORE=ref for the reference core)
"""
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "python"),
                 str(Path(__file__).resolve().parents[2] / "LayoutRack" / "python")]

import rla  # noqa: E402
from rla import mid, nm, um, vec  # noqa: E402
try:
    from rla.sky130 import SKY130  # noqa: E402
except ImportError as e:  # no LayoutRack or no sky130A: the message says which
    raise unittest.SkipTest(str(e)) from None


def unit(w=0.6 * um, h=0.8 * um, layer="diff"):
    c = rla.Cell("unit", SKY130)
    c.rect("r", w, h, layer=layer)
    return c


class Units(unittest.TestCase):
    def test_types(self):
        c = rla.Cell("t", SKY130)
        a = c.rect("a", 1.2 * um, 0.8 * um, layer="met1")
        with self.assertRaises(rla.UnitError):
            a.left + a.right
        with self.assertRaises(rla.UnitError):
            a.left == a.top
        with self.assertRaises(rla.UnitError):
            c.rect("b", 600, 600, layer="met1")
        with self.assertRaises(TypeError):
            bool(a.left == a.right)
        self.assertEqual((a.right - a.left).length(), 1200 * nm)
        self.assertEqual(0.15 * um, 150 * nm)

    def test_grid(self):
        c = rla.Cell("t", SKY130)
        with self.assertRaises(rla.OffGrid):
            c.rect("a", 3 * nm, 5 * nm, layer="met1")

    def test_moves_stay_on_grid(self):
        """Every eager move and a path's half width are on the 5 nm grid, as a drawn shape is
        (Magic would snap an off-grid one silently)."""
        c = rla.Cell("t", SKY130)
        a = c.rect("a", 1 * um, 1 * um, layer="met1")
        p = c.instance(unit())
        for move in (lambda: p.translate(3 * nm, 0 * nm), lambda: p.align("above", a, 2 * nm),
                     lambda: p.transform(rla.Transform("R90", 0, 7)), lambda: a.translate(0 * nm, 1 * nm)):
            with self.assertRaises(rla.OffGrid):
                move()
        with self.assertRaises(rla.OffGrid):     # 155 wide: its edges 77.5 nm off the centreline
            c.path("w", at=c.origin, steps=[(1 * um, 0 * nm)], width=155 * nm, layer="met1")
        p.translate(5 * nm, 0 * nm).transform(rla.Transform("R90", 0, 10))
        a.translate(0 * nm, 5 * nm)
        c.path("ok", at=c.origin, steps=[(1 * um, 0 * nm)], width=160 * nm, layer="met1")
        self.assertEqual(a.bbox.b, 5)


class Eager(unittest.TestCase):
    def test_anchor_and_align(self):
        c = rla.Cell("t", SKY130)
        a = c.rect("a", 1.2 * um, 0.8 * um, layer="met1")
        b = c.rect("b", 0.8 * um, 0.8 * um, at=a.lr + vec(300 * nm, 0), layer="met1")
        self.assertEqual(b.bbox, rla.Rect(1500, 0, 2300, 800))
        p = c.instance(unit())
        p.align("above", a, 100 * nm)
        p.align("center_horizontal", a)
        self.assertEqual(p.bbox, rla.Rect(300, 900, 900, 1700))

    def test_center_parity_is_exact(self):
        c = rla.Cell("t", SKY130)
        a = c.rect("a", 1 * um, 1 * um, layer="met1")
        p = c.instance(unit(w=605 * nm))
        with self.assertRaises(rla.OffGrid):  # upstream would truncate silently
            p.align("center_horizontal", a)


class Relational(unittest.TestCase):
    def test_symmetry_about_solved_axis(self):
        top = rla.Cell("top", SKY130)
        p, q = top.instance(unit()).free(), top.instance(unit()).free()
        axis = top.instance(unit(w=0.4 * um, h=2 * um, layer="prBoundary"))
        top.require(q.left >= p.right + 1 * um, p.cy == q.cy, p.bottom == axis.bottom,
                    mid(p.cx, q.cx) == axis.cx)
        top.solve()
        self.assertEqual(mid(p.cx, q.cx).value, axis.cx.value)
        self.assertEqual((q.left - p.right).length(), 1 * um)

    def test_unsolved_read(self):
        top = rla.Cell("top", SKY130)
        p = top.instance(unit()).free()
        with self.assertRaises(rla.UnsolvedRead):
            p.bbox

    def test_infeasible_names_site(self):
        top = rla.Cell("top", SKY130)
        m, n = top.instance(unit()).free(), top.instance(unit()).free()
        top.require(n.left >= m.right + 100 * nm, m.left >= n.right)
        with self.assertRaisesRegex(rla.Infeasible, r"test_rla\.py:\d+"):
            top.solve()

    def test_free_instance_cannot_align(self):
        top = rla.Cell("top", SKY130)
        p = top.instance(unit()).free()
        with self.assertRaises(rla.Error):
            p.align("left", top.rect("a", 1 * um, 1 * um, layer="met1"))


class Registry(unittest.TestCase):
    def test_generate_cache_and_io(self):
        reg = rla.Registry()

        @rla.block(io=rla.Io(a=rla.InOut))
        class Pad:
            w: rla.Length

        @reg.layout(Pad, SKY130)
        def pad(self, cell):
            return {"a": cell.rect("m", self.w, self.w, layer="met1")}

        lib = rla.Library(SKY130, reg)
        self.assertIs(lib.layout(Pad(1 * um)), lib.layout(Pad(1 * um)))
        top = rla.Cell("top", SKY130, lib=lib)
        i = top.generate(Pad(1 * um)).translate(2 * um, 0)
        self.assertEqual(i.io.a.bbox, rla.Rect(2000, 0, 3000, 1000))
        with self.assertRaises(rla.DuplicateRegistration):
            reg.layout(Pad, SKY130)(pad)

    def test_missing_and_mismatch(self):
        reg = rla.Registry()

        @rla.block(io=rla.Io(a=rla.InOut, b=rla.InOut))
        class Two:
            pass

        lib = rla.Library(SKY130, reg)
        with self.assertRaises(rla.MissingImplementation):
            lib.layout(Two())
        reg.layout(Two, SKY130)(lambda self, cell: {"a": cell.rect("m", 1 * um, 1 * um, layer="met1")})
        with self.assertRaises(rla.AssociatedTypeMismatch):
            lib.layout(Two())


class Export(unittest.TestCase):
    def test_flatten_and_gds(self):
        top = rla.Cell("top", SKY130)
        top.instance(unit()).transform(rla.Transform.reflect_vert()).translate(1 * um, 0)
        rows = rla.flatten(top)
        self.assertEqual(rows[0]["box"], [1000, -800, 1600, 0])
        g = rla.gds_bytes(rows, SKY130, "top")
        self.assertEqual(g[:4], bytes.fromhex("00060002"))


if __name__ == "__main__":
    unittest.main()
