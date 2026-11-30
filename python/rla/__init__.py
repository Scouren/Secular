"""rla: Substrate 2's layout model in Python, on a Zig core.

Two ways to place things, in one cell:

    a = cell.rect("a", 1.2*um, 0.8*um, layer="met1")            # eager, like upstream
    b = cell.rect("b", 0.8*um, 0.8*um, at=a.lr + vec(300*nm, 0), layer="met1")

    p, q = cell.instance(unit).free(), cell.instance(unit).free() # relational
    cell.require(q.left >= p.right + 200*nm, p.cy == q.cy)
    cell.solve()

Eager placement moves things now (upstream `align_mut`). Relations move
nothing until `solve()`; reading an unsolved position raises `UnsolvedRead`.
Lengths carry units: `600*nm`, never `600`. x and y never compare.

Everything the native core does (registry, solve, flatten, GDS) is reachable
as a plain function over plain rows: `flatten(cell)`, `solve_rows(rows)`,
`gds_bytes(rows, tech)`.
"""
from __future__ import annotations

import dataclasses
import importlib
import json
import math
import os
import re
import sys
from fractions import Fraction as F
from typing import Any, Iterable

# The chosen core. Not named `_core`: that is the native submodule, and binding it
# here would let `import rla._core` (a test) swap the core under live handles.
_impl = importlib.import_module("rla._ref" if os.environ.get("RLA_CORE") == "ref" else "rla._core")

__all__ = [
    "Error", "UnitError", "UnsolvedRead", "OffGrid", "Infeasible", "Unsupported", "Violated",
    "Exhausted", "MissingImplementation", "DuplicateRegistration", "AssociatedTypeMismatch",
    "Length", "nm", "um", "Lin", "Point", "Vec", "vec", "mid", "affine",
    "Rect", "Polygon", "Path", "Transform", "Shape", "Group", "Instance", "Cell", "Bundle",
    "Span", "Port", "Constraint", "Check", "Either", "Solution", "Registry", "Library", "block", "layout", "Io", "In", "Out", "InOut",
    "Tech",
    "flatten", "solve_rows", "gds_bytes", "svg_text", "write_svg",
    # rla.route (plan 12), re-exported
    "E", "N", "W", "S", "H", "V", "Leg", "Via", "ViaSpec", "Tracks", "Route", "Box", "Ring",
    "route_rows", "meander", "within", "L", "Z", "U", "spacing", "differential", "star_only",
]

# ------------------------------------------------------------------ errors


class Error(Exception):
    """Base of every rla error; `code` is stable across releases."""
    code = "Error"


class UnitError(Error, TypeError): code = "UnitError"
class UnsolvedRead(Error): code = "UnsolvedRead"
class OffGrid(Error): code = "OffGrid"
class Infeasible(Error): code = "Infeasible"
class Unsupported(Error): code = "Unsupported"
class Violated(Error): code = "Violated"
class Exhausted(Error): code = "Exhausted"
class MissingImplementation(Error): code = "MissingImplementation"
class DuplicateRegistration(Error): code = "DuplicateRegistration"
class AssociatedTypeMismatch(Error): code = "AssociatedTypeMismatch"

_BY_CODE = {c.code: c for c in Error.__subclasses__()}


def _call(fn, *args):
    try:
        return fn(*args)
    except ValueError as e:
        code, _, msg = str(e).partition(": ")
        raise _BY_CODE.get(code, Error)(f"{code}: {msg}") from None


# ------------------------------------------------------------------- units


def _frac(x) -> F:
    if isinstance(x, bool):
        raise UnitError("a bool is not a number")
    if isinstance(x, (int, F)):
        return F(x)
    if isinstance(x, float):
        return F(repr(x))  # 0.15 means 0.15, not its binary neighbour
    raise UnitError(f"expected a number, got {type(x).__name__}")


class Length:
    """A length in DBU (1 nm). Exact; becomes an integer when it reaches geometry."""
    __slots__ = ("dbu",)

    def __init__(self, dbu):
        self.dbu = _frac(dbu)

    def __add__(self, o):
        if isinstance(o, Length):
            return Length(self.dbu + o.dbu)
        if isinstance(o, Lin):
            return o + self
        return NotImplemented

    def __sub__(self, o):
        if isinstance(o, Length):
            return Length(self.dbu - o.dbu)
        return NotImplemented

    def __mul__(self, k):
        if isinstance(k, (Length, Lin)):
            raise UnitError("length × length is an area; not supported here")
        return Length(self.dbu * _frac(k))

    __rmul__ = __mul__

    def __truediv__(self, k):
        if isinstance(k, Length):
            return self.dbu / k.dbu
        return Length(self.dbu / _frac(k))

    def __floordiv__(self, k):
        if isinstance(k, Length):
            return self.dbu // k.dbu
        return NotImplemented

    def __neg__(self):
        return Length(-self.dbu)

    def __abs__(self):
        return Length(abs(self.dbu))

    def __eq__(self, o):
        return isinstance(o, Length) and self.dbu == o.dbu

    def __lt__(self, o):
        return self.dbu < _len(o).dbu

    def __le__(self, o):
        return self.dbu <= _len(o).dbu

    def __gt__(self, o):
        return self.dbu > _len(o).dbu

    def __ge__(self, o):
        return self.dbu >= _len(o).dbu

    def __hash__(self):
        return hash(("Length", self.dbu))

    def __repr__(self):
        return f"{self.dbu}*nm" if self.dbu.denominator == 1 else f"({self.dbu})*nm"

    def int(self) -> int:
        """DBU as an integer; `UnitError` if it is not one."""
        if self.dbu.denominator != 1:
            raise UnitError(f"{self!r} is not a whole number of DBU")
        return int(self.dbu)


nm = Length(1)
um = Length(1000)


def _len(x) -> Length:
    if isinstance(x, Length):
        return x
    if isinstance(x, (int, float, F)) and x == 0:
        return Length(0)  # zero needs no unit
    raise UnitError(f"expected a Length such as 600*nm, got {x!r}")


# ------------------------------------------------------------- expressions


class Var:
    """A solver unknown: one translation of one free instance on one axis, or
    a `cell.free` variable (then `site` is where it was declared)."""
    __slots__ = ("name", "value", "site")

    def __init__(self, name: str):
        self.name, self.value, self.site = name, None, ""

    def __repr__(self):
        return self.name


class Lin:
    """An exact affine expression on one axis: a position or a displacement."""
    __slots__ = ("axis", "kind", "terms", "const")

    def __init__(self, axis: str, kind: str, terms: dict | None = None, const=0):
        self.axis, self.kind, self.terms, self.const = axis, kind, dict(terms or {}), _frac(const)

    # arithmetic -----------------------------------------------------------
    def _other(self, o) -> Lin:
        if isinstance(o, Lin):
            if o.axis != self.axis:
                raise UnitError(f"cannot mix {self.axis} and {o.axis}")
            return o
        return Lin(self.axis, "disp", {}, _len(o).dbu)

    def _comb(self, o: Lin, sign: int, kind: str) -> Lin:
        t = dict(self.terms)
        for v, c in o.terms.items():
            t[v] = t.get(v, 0) + sign * c
            if t[v] == 0:
                del t[v]
        return Lin(self.axis, kind, t, self.const + sign * o.const)

    def __add__(self, o):
        o = self._other(o)
        if self.kind == "pos" and o.kind == "pos":
            raise UnitError("cannot add two positions; use mid() or affine()")
        return self._comb(o, 1, "pos" if "pos" in (self.kind, o.kind) else "disp")

    __radd__ = __add__

    def __sub__(self, o):
        o = self._other(o)
        if self.kind == "disp" and o.kind == "pos":
            raise UnitError("displacement − position is not defined")
        kind = "disp" if self.kind == o.kind else "pos"
        return self._comb(o, -1, kind)

    def __rsub__(self, o):
        return (-self) + o if self.kind == "disp" else self._other(o).__sub__(self)

    def __mul__(self, k):
        if self.kind == "pos":
            raise UnitError("a position cannot be scaled")
        k = _frac(k)
        return Lin(self.axis, "disp", {v: c * k for v, c in self.terms.items() if c * k}, self.const * k)

    __rmul__ = __mul__

    def __truediv__(self, k):
        return self * (1 / _frac(k))

    def __neg__(self):
        return self * -1

    # constraints ----------------------------------------------------------
    def _rel(self, o, kind: str, strict: int = 0) -> Constraint:
        o = self._other(o)
        if self.kind != o.kind:
            raise UnitError(f"cannot compare a {self.kind} with a {o.kind}")
        d = self._comb(o, -1, "disp")
        return Constraint([(d.terms, d.const - strict, kind)])

    def __eq__(self, o):
        return self._rel(o, "eq")

    def __ge__(self, o):
        return self._rel(o, "ge")

    def __gt__(self, o):
        return self._rel(o, "ge", 1)

    def __le__(self, o):
        return self._other(o)._rel(self, "ge") if isinstance(o, Lin) else (-self + _len(o))._rel(0, "ge") if self.kind == "disp" else Lin(self.axis, "pos", {}, _len(o).dbu)._rel(self, "ge")

    def __lt__(self, o):
        c = self.__le__(o)
        (t, k, kind), = c.rows
        return Constraint([(t, k - 1, kind)])

    __hash__ = None

    def __bool__(self):
        raise TypeError("an rla expression has no truth value; pass it to cell.require()")

    # reading --------------------------------------------------------------
    @property
    def value(self) -> F:
        """Exact value in DBU; `UnsolvedRead` while a variable is unsolved."""
        s = self.const
        for v, c in self.terms.items():
            if v.value is None:
                raise UnsolvedRead(f"{v.name} is not solved yet; call cell.solve() first")
            s += c * v.value
        return s

    def int(self) -> int:
        v = self.value
        if v.denominator != 1:
            raise OffGrid(f"{self.axis} value {v} is not a whole DBU")
        return int(v)

    def length(self) -> Length:
        if self.kind != "disp":
            raise UnitError("a position is not a length")
        return Length(self.value)

    def __repr__(self):
        t = " + ".join(f"{c}·{v}" for v, c in self.terms.items())
        return f"{self.kind}_{self.axis}({t + ' + ' if t else ''}{self.const})"


def _pos(axis, value) -> Lin:
    return Lin(axis, "pos", {}, value)


def mid(a: Lin, b: Lin) -> Lin:
    """The midpoint of two positions on one axis."""
    return affine([(F(1, 2), a), (F(1, 2), b)])


def affine(weighted: Iterable[tuple[Any, Lin]]) -> Lin:
    """sum(w_i · p_i) with sum(w_i) == 1 (a position) or 0 (a displacement)."""
    weighted = [(_frac(w), p) for w, p in weighted]
    total = sum(w for w, _ in weighted)
    axes = {p.axis for _, p in weighted}
    if len(axes) != 1 or total not in (0, 1) or any(p.kind != "pos" for _, p in weighted):
        raise UnitError("affine() takes positions on one axis with weights summing to 1 or 0")
    terms, const = {}, F(0)
    for w, p in weighted:
        const += w * p.const
        for v, c in p.terms.items():
            terms[v] = terms.get(v, 0) + w * c
    return Lin(axes.pop(), "pos" if total == 1 else "disp", {v: c for v, c in terms.items() if c}, const)


class Vec:
    """A 2D displacement."""
    __slots__ = ("dx", "dy")

    def __init__(self, dx, dy):
        self.dx = dx if isinstance(dx, Lin) else Lin("x", "disp", {}, _len(dx).dbu)
        self.dy = dy if isinstance(dy, Lin) else Lin("y", "disp", {}, _len(dy).dbu)

    def __add__(self, o):
        return Vec(self.dx + o.dx, self.dy + o.dy)

    def __neg__(self):
        return Vec(-self.dx, -self.dy)

    def __mul__(self, k):
        return Vec(self.dx * k, self.dy * k)

    __rmul__ = __mul__


def vec(dx, dy) -> Vec:
    return Vec(dx, dy)


class Point:
    """A 2D position: an x position and a y position."""
    __slots__ = ("x", "y")

    def __init__(self, x: Lin, y: Lin):
        self.x, self.y = x, y

    def __add__(self, v: Vec) -> Point:
        if not isinstance(v, Vec):
            raise UnitError("a point plus a vec(dx, dy) only")
        return Point(self.x + v.dx, self.y + v.dy)

    def __sub__(self, o):
        if isinstance(o, Point):
            return Vec(self.x - o.x, self.y - o.y)
        return self + (-o)

    def values(self) -> tuple[F, F]:
        return self.x.value, self.y.value

    def __eq__(self, o):
        """Both coordinates equal: a constraint, as for `Lin`."""
        if not isinstance(o, Point):
            raise UnitError("a point compares only with a point")
        return Constraint((self.x == o.x).rows + (self.y == o.y).rows)

    __hash__ = None

    def __repr__(self):
        return f"Point({self.x!r}, {self.y!r})"


# ---------------------------------------------------------------- geometry

ORIENT = {
    "R0": (1, 0, 0, 1), "R90": (0, -1, 1, 0), "R180": (-1, 0, 0, -1), "R270": (0, 1, -1, 0),
    "MX": (1, 0, 0, -1), "MY": (-1, 0, 0, 1), "MXR90": (0, 1, 1, 0), "MYR90": (0, -1, -1, 0),
}
_ORIENT_OF = {m: n for n, m in ORIENT.items()}


class Transform:
    """p' = M·p + (dx, dy), M one of the eight D4 orientations."""
    __slots__ = ("orient", "dx", "dy")

    def __init__(self, orient: str = "R0", dx: int = 0, dy: int = 0):
        if orient not in ORIENT:
            raise ValueError(f"unknown orientation {orient}; one of {', '.join(ORIENT)}")
        self.orient, self.dx, self.dy = orient, int(dx), int(dy)

    @staticmethod
    def identity() -> Transform:
        return Transform()

    @staticmethod
    def reflect_vert() -> Transform:
        """Mirror y (upstream `Transformation::reflect_vert`)."""
        return Transform("MX")

    @staticmethod
    def reflect_horiz() -> Transform:
        return Transform("MY")

    @staticmethod
    def rotate(quarter_turns: int) -> Transform:
        return Transform(("R0", "R90", "R180", "R270")[quarter_turns % 4])

    @staticmethod
    def translate(dx, dy) -> Transform:
        return Transform("R0", _len(dx).int(), _len(dy).int())

    def apply(self, x, y):
        a, b, c, d = ORIENT[self.orient]
        return a * x + b * y + self.dx, c * x + d * y + self.dy

    def then(self, outer: Transform) -> Transform:
        """`outer ∘ self`: apply self, then outer."""
        a, b, c, d = ORIENT[outer.orient]
        e, f, g, h = ORIENT[self.orient]
        m = (a * e + b * g, a * f + b * h, c * e + d * g, c * f + d * h)
        x, y = outer.apply(self.dx, self.dy)
        return Transform(_ORIENT_OF[m], x, y)

    def __repr__(self):
        return f"Transform({self.orient}, {self.dx}, {self.dy})"


def _value(v) -> F:
    return v.value if isinstance(v, Lin) else F(v)


class Span:
    """An interval on one axis: DBU ints (from a `Rect`) or `Lin` positions
    (from a `Port` or a relational `Box`)."""
    __slots__ = ("lo", "hi")

    def __init__(self, lo, hi):
        self.lo, self.hi = lo, hi

    def length(self) -> Length:
        return Length(_value(self.hi) - _value(self.lo))


class _Anchored:
    """Named anchors over a box: edges, corners, centre. Subclasses give `_box()`
    as (x-lo, y-lo, x-hi, y-hi) Lins."""

    def _box(self):
        raise NotImplementedError

    @property
    def left(self) -> Lin: return self._box()[0]
    @property
    def bottom(self) -> Lin: return self._box()[1]
    @property
    def right(self) -> Lin: return self._box()[2]
    @property
    def top(self) -> Lin: return self._box()[3]
    @property
    def cx(self) -> Lin: return mid(self.left, self.right)
    @property
    def cy(self) -> Lin: return mid(self.bottom, self.top)
    @property
    def ll(self) -> Point: return Point(self.left, self.bottom)
    @property
    def lr(self) -> Point: return Point(self.right, self.bottom)
    @property
    def ul(self) -> Point: return Point(self.left, self.top)
    @property
    def ur(self) -> Point: return Point(self.right, self.top)
    @property
    def center(self) -> Point: return Point(self.cx, self.cy)
    @property
    def width(self) -> Lin: return self.right - self.left
    @property
    def height(self) -> Lin: return self.top - self.bottom

    def hspan(self) -> Span: return Span(self.left, self.right)
    def vspan(self) -> Span: return Span(self.bottom, self.top)

    def anchor(self, name: str) -> Point:
        """'ll', 'lr', 'ul', 'ur', 'left', 'right', 'bottom', 'top', 'center'."""
        return {
            "ll": self.ll, "lr": self.lr, "ul": self.ul, "ur": self.ur, "center": self.center,
            "left": Point(self.left, self.cy), "right": Point(self.right, self.cy),
            "bottom": Point(self.cx, self.bottom), "top": Point(self.cx, self.top),
        }[name]


class Rect(_Anchored):
    """A concrete rectangle in DBU, in the frame of the cell that holds it."""
    __slots__ = ("l", "b", "r", "t")

    def __init__(self, l: int, b: int, r: int, t: int):
        if r < l or t < b:
            raise ValueError(f"inverted rectangle ({l}, {b}, {r}, {t})")
        self.l, self.b, self.r, self.t = int(l), int(b), int(r), int(t)

    @staticmethod
    def from_sides(l, b, r, t) -> Rect:
        return Rect(*(_len(v).int() for v in (l, b, r, t)))

    @staticmethod
    def from_spans(h: Span, v: Span) -> Rect:
        """Eager: `Lin` sides must already have values (see `cell.box` for the relational twin)."""
        return Rect(*(Lin("x", "pos", {}, _value(c)).int() for c in (h.lo, v.lo, h.hi, v.hi)))

    def _box(self):
        return _pos("x", self.l), _pos("y", self.b), _pos("x", self.r), _pos("y", self.t)

    def hspan(self) -> Span: return Span(self.l, self.r)
    def vspan(self) -> Span: return Span(self.b, self.t)

    def bbox(self) -> Rect:
        return self

    def bounding_union(self, o) -> Rect:
        o = _bbox_of(o)
        return Rect(min(self.l, o.l), min(self.b, o.b), max(self.r, o.r), max(self.t, o.t))

    def expand(self, d) -> Rect:
        d = _len(d).int()
        return Rect(self.l - d, self.b - d, self.r + d, self.t + d)

    def translated(self, dx: int, dy: int) -> Rect:
        return Rect(self.l + dx, self.b + dy, self.r + dx, self.t + dy)

    def transformed(self, t: Transform) -> Rect:
        (x0, y0), (x1, y1) = t.apply(self.l, self.b), t.apply(self.r, self.t)
        return Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

    def __eq__(self, o):
        return isinstance(o, Rect) and (self.l, self.b, self.r, self.t) == (o.l, o.b, o.r, o.t)

    def __hash__(self):
        return hash((self.l, self.b, self.r, self.t))

    def __repr__(self):
        return f"Rect({self.l}, {self.b}, {self.r}, {self.t})"


class Polygon:
    __slots__ = ("points",)

    def __init__(self, points):
        self.points = [(int(x), int(y)) for x, y in points]

    def bbox(self) -> Rect:
        xs, ys = [p[0] for p in self.points], [p[1] for p in self.points]
        return Rect(min(xs), min(ys), max(xs), max(ys))

    def transformed(self, t: Transform) -> Polygon:
        return Polygon([t.apply(x, y) for x, y in self.points])


class Path:
    """A centreline with a width; kept as a centreline until export (ADR-5)."""
    __slots__ = ("points", "width")

    def __init__(self, points, width: int):
        self.points, self.width = [(int(x), int(y)) for x, y in points], int(width)

    def bbox(self) -> Rect:
        # ponytail: half-width rounded outward for odd widths; exact checks use points + width.
        h = (self.width + 1) // 2
        xs, ys = [p[0] for p in self.points], [p[1] for p in self.points]
        return Rect(min(xs) - h, min(ys) - h, max(xs) + h, max(ys) + h)

    def transformed(self, t: Transform) -> Path:
        return Path([t.apply(x, y) for x, y in self.points], self.width)


def _bbox_of(o) -> Rect:
    if isinstance(o, Rect):
        return o
    if hasattr(o, "bbox"):
        b = o.bbox
        return b() if callable(b) else b
    raise TypeError(f"{type(o).__name__} has no bounding box")


# ------------------------------------------------------------------ shapes

ALIGN = ("left", "right", "bottom", "top", "center_horizontal", "center_vertical",
         "to_the_right", "to_the_left", "beneath", "above")


def _align_delta(mode: str, s: Rect, o: Rect, offset: int) -> tuple[int, int]:
    """Upstream `AlignRectMut::align_mut`, with exact centres (ADR-3)."""
    def half(n, what):
        if n % 2:
            raise OffGrid(f"{what}: centres are {n} half-DBU apart; the translation is not a whole DBU")
        return n // 2
    return {
        "left": (o.l - s.l + offset, 0), "right": (o.r - s.r + offset, 0),
        "bottom": (0, o.b - s.b + offset), "top": (0, o.t - s.t + offset),
        "to_the_right": (o.r - s.l + offset, 0), "to_the_left": (o.l - s.r + offset, 0),
        "beneath": (0, o.b - s.t + offset), "above": (0, o.t - s.b + offset),
        "center_horizontal": (half((o.l + o.r) - (s.l + s.r), mode) + offset, 0) if mode == "center_horizontal" else None,
        "center_vertical": (0, half((o.b + o.t) - (s.b + s.t), mode) + offset) if mode == "center_vertical" else None,
    }[_mode(mode)]


def _mode(m: str) -> str:
    m = {"cx": "center_horizontal", "cy": "center_vertical", "right_of": "to_the_right",
         "left_of": "to_the_left", "below": "beneath"}.get(m, m)
    if m not in ALIGN:
        raise ValueError(f"unknown align mode {m}; one of {', '.join(ALIGN)}")
    return m


class _Movable(_Anchored):
    """Eager placement shared by shapes and instances (upstream `TranslateMut`)."""

    def align(self, mode: str, other, offset=0):
        """Move now so that `mode` holds against `other` (anything with a bbox)."""
        return self.align_mut(mode, self.bbox, _bbox_of(other), offset)

    def align_mut(self, mode: str, srect: Rect, orect: Rect, offset=0):
        dx, dy = _align_delta(_mode(mode), srect, orect, _len(offset).int())
        return self._translate(*self._on_grid(dx, dy))

    def translate(self, dx, dy):
        return self._translate(*self._on_grid(_len(dx).int(), _len(dy).int()))

    def _on_grid(self, dx: int, dy: int) -> tuple[int, int]:
        """`(dx, dy)`, or OffGrid when the move is not a whole number of the manufacturing grid
        (an instance's cell's tech, or the cell a shape is drawn in), as `Cell._grid` refuses
        an off-grid shape: Magic would silently snap it."""
        g = self._grid_step()
        if dx % g or dy % g:
            raise OffGrid(f"{self.name or type(self).__name__}: move ({dx}, {dy}) DBU is off the {g} DBU grid")
        return dx, dy


class Shape(_Movable):
    """A layer + geometry + optional net and name. `tags` is plain metadata."""

    def __init__(self, layer: str, geom, *, net: str | None = None, name: str | None = None, **tags):
        if not isinstance(geom, (Rect, Polygon, Path)):
            raise TypeError("geometry must be a Rect, Polygon or Path")
        self.layer, self.geom, self.net, self.name, self.tags = layer, geom, net, name, tags

    @property
    def bbox(self) -> Rect:
        return self.geom.bbox()

    def _box(self):
        return self.bbox._box()

    def _translate(self, dx, dy):
        self.geom = self.geom.transformed(Transform("R0", dx, dy))
        return self

    def _grid_step(self) -> int:
        return getattr(self, "_grid", 1)    # set when drawn into a cell

    def transformed(self, t: Transform) -> Shape:
        return Shape(self.layer, self.geom.transformed(t), net=self.net, name=self.name, **self.tags)

    def bounding_union(self, o) -> Rect:
        return self.bbox.bounding_union(o)

    def row(self) -> dict:
        g = self.geom
        r = {"name": self.name or "", "layer": self.layer, "net": self.net, **self.tags}
        if isinstance(g, Rect):
            r.update(kind="rect", box=[g.l, g.b, g.r, g.t])
        elif isinstance(g, Path):
            r.update(kind="path", points=[list(p) for p in g.points], width=g.width)
        else:
            r.update(kind="polygon", points=[list(p) for p in g.points])
        return r


class Group(_Anchored):
    """Named members; anchors are those of the members' bounding box."""

    def __init__(self, name: str, members: list, rows: list[str] | None = None):
        self.name, self.members, self.rows = name, list(members), rows

    @property
    def bbox(self) -> Rect:
        boxes = [_bbox_of(m) for m in self.members]
        return Rect(min(b.l for b in boxes), min(b.b for b in boxes), max(b.r for b in boxes), max(b.t for b in boxes))

    def _box(self):
        return self.bbox._box()

    def leaves(self) -> list:
        out = []
        for m in self.members:
            out.extend(m.leaves() if isinstance(m, Group) else [m])
        return out

    def units(self, label: str) -> list[Shape]:
        return [s for s in self.leaves() if isinstance(s, Shape) and s.tags.get("label") == label]


class Bundle(dict):
    """IO geometry by name; attribute access (`io.sd[1]`)."""

    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k) from None


def _map_bundle(v, t: Transform):
    if hasattr(v, "drawn"):  # a relational Box or Route: its drawn shape
        v = v.drawn()
    if isinstance(v, (Shape, Rect, Polygon, Path)):
        return v.transformed(t)
    if isinstance(v, dict):
        return Bundle({k: _map_bundle(x, t) for k, x in v.items()})
    if isinstance(v, (list, tuple)):
        return [_map_bundle(x, t) for x in v]
    return v


class Port(_Anchored):
    """A child IO shape seen through an instance: the same anchors as a box,
    as `Lin`s that carry the instance's translation variables while it is
    free (constants once it is placed), plus the shape's layer and net."""
    __slots__ = ("box", "layer", "net")

    def __init__(self, box: tuple[Lin, Lin, Lin, Lin], layer=None, net=None):
        self.box, self.layer, self.net = box, layer, net

    def _box(self):
        return self.box

    def __repr__(self):
        return f"Port({self.layer}, {self.net}, {self.box})"


def _port_bundle(v, t: Transform, x: dict, y: dict):
    if hasattr(v, "drawn"):
        v = v.drawn()
    if isinstance(v, (Shape, Rect, Polygon, Path)):
        b = _bbox_of(v.transformed(t))
        return Port((Lin("x", "pos", x, b.l), Lin("y", "pos", y, b.b), Lin("x", "pos", x, b.r),
                     Lin("y", "pos", y, b.t)), getattr(v, "layer", None), getattr(v, "net", None))
    if isinstance(v, dict):
        return Bundle({k: _port_bundle(e, t, x, y) for k, e in v.items()})
    if isinstance(v, (list, tuple)):
        return [_port_bundle(e, t, x, y) for e in v]
    return v


class Instance(_Movable):
    """A placed occurrence of a cell. Eager by default; `.free()` makes its
    translation two solver unknowns."""

    def __init__(self, cell: Cell, name: str):
        self.cell, self.name, self.t = cell, name, Transform()
        self.vx = self.vy = None

    def free(self) -> Instance:
        if self.vx is None:
            self.vx, self.vy = Var(self.name + ".x"), Var(self.name + ".y")
        return self

    def _settled(self) -> bool:
        return self.vx is None or (self.vx.value is not None and self.vy.value is not None)

    def _freeze(self):
        if self.vx is not None and self.vx.value is not None:
            self.t = Transform(self.t.orient, self.t.dx + int(self.vx.value), self.t.dy + int(self.vy.value))
            self.vx = self.vy = None

    def _box(self):
        b = self.cell.bbox.transformed(self.t)
        x = {self.vx: 1} if self.vx is not None else {}
        y = {self.vy: 1} if self.vy is not None else {}
        return Lin("x", "pos", x, b.l), Lin("y", "pos", y, b.b), Lin("x", "pos", x, b.r), Lin("y", "pos", y, b.t)

    @property
    def transformation(self) -> Transform:
        if not self._settled():
            raise UnsolvedRead(f"{self.name} is free and not solved yet; call cell.solve() first")
        self._freeze()
        return self.t

    @property
    def bbox(self) -> Rect:
        return self.cell.bbox.transformed(self.transformation)

    @property
    def io(self) -> Bundle:
        return _map_bundle(self.cell.bundle, self.transformation)

    @property
    def ports(self) -> Bundle:
        """`io` as `Port`s: symbolic while free, so routes and boxes can end on them."""
        x = {self.vx: 1} if self.vx is not None else {}
        y = {self.vy: 1} if self.vy is not None else {}
        return _port_bundle(self.cell.bundle, self.t, x, y)

    @property
    def data(self):
        return self.cell.data

    def _translate(self, dx, dy):
        if self.vx is not None:
            raise Error(f"{self.name} is free; place it with cell.require(), not align/translate")
        self.t = Transform(self.t.orient, self.t.dx + dx, self.t.dy + dy)
        return self

    def _grid_step(self) -> int:
        return getattr(self.cell.tech, "grid", 1)

    def transform(self, t: Transform) -> Instance:
        """Apply `t` after the current transform (upstream `transform_mut`)."""
        if self.vx is not None:
            raise Error(f"{self.name} is free; set its orientation before .free()")
        self._on_grid(t.dx, t.dy)
        self.t = self.t.then(t)
        return self

    def orient(self, o: str) -> Instance:
        self.t = Transform(o, self.t.dx, self.t.dy)
        return self

    def leaves(self):
        return [self]


# ------------------------------------------------------------- constraints


class Constraint:
    """Rows `sum(c·var) + k (== | >=) 0` built by comparing expressions."""

    def __init__(self, rows):
        self.rows, self.where = rows, ""

    def __bool__(self):
        raise TypeError("a constraint has no truth value; pass it to cell.require()")

    def holds(self) -> bool:
        """Evaluate against solved values (or constants)."""
        for terms, k, kind in self.rows:
            s = Lin("x", "disp", terms, k).value
            if (kind == "eq" and s != 0) or (kind == "ge" and s < 0):
                return False
        return True


class Check:
    """A rule over the final geometry (spacing, star-only, route signature):
    plain data until `solve()` hands it, with the flat rows, to the geometry
    module `rla.check` (`evaluate(kind, args, rows) -> bool`)."""

    def __init__(self, kind: str, **args):
        self.kind, self.args, self.where = kind, args, ""

    def __bool__(self):
        raise TypeError("a check has no truth value; pass it to cell.require() or cell.budget()")

    def holds(self, rows: list[dict]) -> bool:
        try:
            mod = importlib.import_module("rla.check")
            evaluate = mod.evaluate
        except (ImportError, AttributeError):
            raise NotImplementedError(
                f"{self.where}: rla.{self.kind} needs rla.check.evaluate(kind, args, rows), the "
                "geometry module over the check.zig kernels (plan 12 §4), which does not exist yet") from None
        return bool(evaluate(self.kind, {k: _plain(v) for k, v in self.args.items()}, rows))


def _plain(v):
    """Check arguments as JSON-ready data: names, DBU ints, boxes."""
    if hasattr(v, "drawn"):
        return v.name
    if isinstance(v, Length):
        return v.int()
    if isinstance(v, Lin):
        return v.int()
    if isinstance(v, Point):
        return [v.x.int(), v.y.int()]
    if isinstance(v, _Anchored):
        return [c.int() for c in v._box()]
    if isinstance(v, (list, tuple)):
        return [_plain(e) for e in v]
    return v


class Either:
    """Declared alternatives, each a list of constraints; `solve()` keeps the
    first feasible one in declaration order (`chosen`, an index)."""

    def __init__(self, alts: list[list[Constraint]]):
        self.alts, self.where, self.chosen = alts, "", None


_PKG = os.path.dirname(os.path.abspath(__file__))


def _site() -> str:
    """`file:line` of the first caller outside the rla package (the user's line)."""
    f = sys._getframe(1)
    while f is not None and os.path.dirname(os.path.abspath(f.f_code.co_filename)) == _PKG:
        f = f.f_back
    return "?" if f is None else f"{os.path.basename(f.f_code.co_filename)}:{f.f_lineno}"


class Solution:
    def __init__(self, status, values, free, core, budgets):
        self.status, self.values, self.free, self.core, self.budgets = status, values, free, core, budgets

    def __repr__(self):
        return f"Solution({self.status}, free={self.free}, core={self.core})"


def solve_rows(rows: dict) -> dict:
    """Pure tier under `Cell.solve`: rows in, solution out (native)."""
    return json.loads(_call(_impl.solve, json.dumps(rows)))


# -------------------------------------------------------------------- cell


class Cell(_Anchored):
    """A layout cell under construction (upstream `CellBuilder`) and, once
    finished, the generated cell (`bundle`, `data`)."""

    def __init__(self, name: str, tech=None, *, lib: Library | None = None):
        self.name, self.tech, self.lib = name, tech, lib
        self.shapes: list[Shape] = []
        self.insts: list[Instance] = []
        self.groups: dict[str, Group] = {}
        self.graphs: dict[str, dict] = {}
        self.names: dict[str, Any] = {}
        self.constraints: list[Constraint] = []
        self.budgets: list[tuple[Constraint, Any]] = []
        self.preferences: list[tuple[Lin, F]] = []
        self.checks: list[Check] = []
        self.checked = 0  # how many of `checks` the last solve() evaluated
        self.eithers: list[Either] = []
        self.frees: list[Var] = []
        self.pending: list = []  # relational boxes, routes, vias: drawn by solve()
        self.bundle: Bundle = Bundle()
        self.data = None

    # naming and lookup ----------------------------------------------------
    def _name(self, name: str | None, obj, prefix: str) -> str:
        if name is None:
            name = f"{prefix}{len(self.names)}"
        if name in self.names or name == "frame":
            raise ValueError(f"duplicate name {name} in cell {self.name}")
        self.names[name] = obj
        return name

    def __getitem__(self, name: str):
        return self.names[name]

    @property
    def origin(self) -> Point:
        """The cell's own frame origin; meaningful only inside this cell."""
        return Point(_pos("x", 0), _pos("y", 0))

    @property
    def bbox(self) -> Rect:
        boxes = [s.bbox for s in self.shapes] + [i.bbox for i in self.insts]
        if not boxes:
            return Rect(0, 0, 0, 0)
        return Rect(min(b.l for b in boxes), min(b.b for b in boxes), max(b.r for b in boxes), max(b.t for b in boxes))

    def _box(self):
        return self.bbox._box()

    # upstream CellBuilder ---------------------------------------------------
    def generate(self, block, name: str | None = None) -> Instance:
        """Generate `block` through the library's registry and place it at the origin."""
        if self.lib is None:
            raise Error("this cell has no Library; use cell.instance(other_cell) or build it with Library.layout")
        return self.instance(self.lib.layout(block), name)

    def instance(self, cell: Cell, name: str | None = None) -> Instance:
        """Place an existing cell (no registry involved)."""
        inst = Instance(cell, "")
        inst.name = self._name(name, inst, "I")
        self.insts.append(inst)
        return inst

    def draw(self, obj):
        """Add a Shape (or an Instance created elsewhere) to this cell."""
        if isinstance(obj, Shape):
            self._grid(obj)
            obj._grid = getattr(self.tech, "grid", 1)
            if obj.name is not None and obj.name in self.names:
                raise ValueError(f"duplicate name {obj.name} in cell {self.name}")
            obj.name = self._name(obj.name, obj, "S")
            self.shapes.append(obj)
            return obj
        if isinstance(obj, Instance):
            if obj not in self.insts:
                obj.name = self._name(obj.name or None, obj, "I")
                self.insts.append(obj)
            return obj
        raise TypeError(f"cannot draw a {type(obj).__name__}")

    def _grid(self, s: Shape):
        g = getattr(self.tech, "grid", 1)
        coords = [s.geom.l, s.geom.b, s.geom.r, s.geom.t] if isinstance(s.geom, Rect) else [c for p in s.geom.points for c in p]
        bad = [c for c in coords if c % g]
        if bad:
            raise OffGrid(f"{s.name or 'shape'} on {s.layer}: {bad[0]} DBU is off the {g} DBU grid")
        if isinstance(s.geom, Path) and s.geom.width % (2 * g):
            raise OffGrid(f"{s.name or 'shape'} on {s.layer}: half its width {s.geom.width} DBU is off the {g} DBU grid")

    # relative construction (atlas operations) ---------------------------------
    def rect(self, name, w, h, *, at: Point | None = None, own: str = "ll", layer: str, net=None, **tags) -> Shape:
        """A w×h rectangle whose `own` anchor sits at `at` (default: the origin)."""
        w, h = _len(w).int(), _len(h).int()
        if w <= 0 or h <= 0:
            raise ValueError(f"{name}: nonpositive size")
        x, y = (at or self.origin).values()
        ox, oy = Rect(0, 0, w, h).anchor(own).values()
        l, b = x - ox, y - oy
        if l.denominator != 1 or b.denominator != 1:
            raise OffGrid(f"{name}: anchor lands on a half DBU")
        return self.draw(Shape(layer, Rect(int(l), int(b), int(l) + w, int(b) + h), net=net, name=name, **tags))

    def path(self, name, *, at: Point, steps, width, layer: str, net=None, closed=False, **tags) -> Shape:
        """A centreline from `at` by relative steps [(dx, dy), ...]."""
        pts = self._walk(name, at, steps, closed)
        w = _len(width).int()
        if w <= 0:
            raise ValueError(f"{name}: nonpositive width")
        return self.draw(Shape(layer, Path(pts, w), net=net, name=name, **tags))

    def polygon(self, name, *, at: Point, steps, layer: str, net=None, **tags) -> Shape:
        return self.draw(Shape(layer, Polygon(self._walk(name, at, steps, True)), net=net, name=name, **tags))

    def _walk(self, name, at, steps, closed):
        x, y = at.values()
        pts = [(x, y)]
        for dx, dy in steps:
            dx, dy = _len(dx).dbu, _len(dy).dbu
            if dx == dy == 0:
                raise ValueError(f"{name}: zero-length step")
            x, y = x + dx, y + dy
            pts.append((x, y))
        if closed and pts[-1] != pts[0]:
            pts.append(pts[0])
        if any(c.denominator != 1 for p in pts for c in p):
            raise OffGrid(f"{name}: vertex on a half DBU")
        return [(int(a), int(b)) for a, b in pts]

    def group(self, name, members) -> Group:
        members = [self.names[m] if isinstance(m, str) else m for m in members]
        if not members:
            raise ValueError(f"empty group {name}")
        g = Group(name, members)
        self._name(name, g, "G")
        self.groups[name] = g
        return g

    def array(self, name, rows: list[str], *, unit, gap, at: Point | None = None, layer: str,
              template="unit", dummy="D") -> Group:
        """Units from a label pattern; rows read top to bottom, '.' is empty."""
        if not rows or not rows[0] or any(len(r) != len(rows[0]) for r in rows):
            raise ValueError(f"{name}: nonrectangular pattern")
        w, h = (_len(v).int() for v in unit)
        gx, gy = (_len(v).int() for v in gap)
        x0, y0 = (at or self.origin).values()
        units = []
        for j, row in enumerate(rows):
            for i, s in enumerate(row):
                if s == ".":
                    continue
                l, b = x0 + i * (w + gx), y0 + (len(rows) - 1 - j) * (h + gy)
                units.append(self.draw(Shape(layer, Rect(int(l), int(b), int(l) + w, int(b) + h),
                                             name=f"{name}.{j}.{i}", label=s, orient="R0", template=template)))
        g = self.group(name, units)
        g.rows = list(rows)
        return g

    def ring(self, name, *, around, clearance, width, layer: str, net=None) -> Group:
        """Four non-overlapping sides around `around` (atlas `ring` partition).
        Relational when `around` is free: the sides follow it (`rla.route.ring`)."""
        if not isinstance(around, Rect) and any(c.terms for c in around._box()):
            return _route.ring(self, name, around=around, clearance=clearance, width=width, layer=layer, net=net)
        c, w = _len(clearance).int(), _len(width).int()
        if c < 0 or w <= 0:
            raise ValueError(f"{name}: invalid ring")
        i = _bbox_of(around).expand(c * nm)
        o = i.expand(w * nm)
        sides = {"S": Rect(o.l, o.b, o.r, i.b), "N": Rect(o.l, i.t, o.r, o.t),
                 "W": Rect(o.l, i.b, i.l, i.t), "E": Rect(i.r, i.b, o.r, i.t)}
        members = [self.draw(Shape(layer, r, net=net, name=f"{name}.{k}")) for k, r in sides.items()]
        return _route.ring_group(self, name, members, i, o)

    def vias(self, name, *, bottom, top, cut, space, enclosure, layer: str, net=None) -> Group:
        """The largest centred cut array inside both metals' overlap."""
        a, b = _bbox_of(bottom), _bbox_of(top)
        c, s, e = (_len(v).int() for v in (cut, space, enclosure))
        if c <= 0 or s < 0 or e < 0:
            raise ValueError(f"{name}: invalid via parameters")
        ov = Rect(max(a.l, b.l), max(a.b, b.b), max(max(a.l, b.l), min(a.r, b.r)), max(max(a.b, b.b), min(a.t, b.t)))
        nx = max(0, (ov.r - ov.l - 2 * e + s) // (c + s))
        ny = max(0, (ov.t - ov.b - 2 * e + s) // (c + s))
        if nx == 0 or ny == 0:
            raise ValueError(f"{name}: no legal via fits")
        w, h = nx * c + (nx - 1) * s, ny * c + (ny - 1) * s
        x0, y0 = F(ov.l + ov.r, 2) - F(w, 2), F(ov.b + ov.t, 2) - F(h, 2)
        if x0.denominator != 1 or y0.denominator != 1:
            raise OffGrid(f"{name}: centred array lands on a half DBU")
        cuts = []
        for j in range(ny):
            for i in range(nx):
                x, y = int(x0) + i * (c + s), int(y0) + j * (c + s)
                cuts.append(self.draw(Shape(layer, Rect(x, y, x + c, y + c), net=net, name=f"{name}.{j}.{i}")))
        return self.group(name, cuts)

    def graph(self, name, edges, nodes=()) -> dict:
        """An authored graph (net topology, conflicts); data, not geometry."""
        self.graphs[name] = {"nodes": list(nodes), "edges": [list(e) for e in edges]}
        return self.graphs[name]

    # relations --------------------------------------------------------------
    def free(self, name: str, axis: str, disp: bool = False) -> Lin:
        """A new solver unknown on `axis` ("x" or "y"): a position, or a
        displacement with `disp=True` (jogs, axes, amplitudes). `solve()`
        raises `Unsupported` if no constraint names it."""
        if axis not in ("x", "y"):
            raise ValueError(f"{name}: axis is 'x' or 'y', not {axis!r}")
        v = Var(name)
        v.site = _site()
        self.frees.append(v)
        return Lin(axis, "disp" if disp else "pos", {v: 1}, 0)

    def require(self, *cons) -> list:
        """Hard constraints (or checks): satisfied exactly by `solve()` or it raises."""
        where = _site()
        for c in cons:
            if isinstance(c, Check):
                c.where = where
                self.checks.append(c)
                continue
            if not isinstance(c, Constraint):
                raise TypeError("require() takes comparisons such as a.left >= b.right + 200*nm")
            c.where = where
            self.constraints.append(c)
        return list(cons)

    def either(self, *alts) -> Either:
        """One of the alternatives (each a constraint or a list of them) must
        hold: the first feasible in declaration order, tried in a bounded
        enumeration (`solve(tries=)`; past it, `Exhausted`). No search otherwise."""
        if len(alts) < 2:
            raise ValueError("either() takes two or more alternatives")
        norm = [[a] if isinstance(a, Constraint) else list(a) for a in alts]
        if not all(isinstance(c, Constraint) for a in norm for c in a):
            raise TypeError("either() alternatives are constraints or lists of constraints")
        e = Either(norm)
        e.where = _site()
        self.eithers.append(e)
        return e

    def budget(self, con, spec=None):
        """A priced budget: reported with its status after solve (v0: not optimised)."""
        if isinstance(con, Check) and any(c is con for c in self.checks):
            raise ValueError("a check is either required (hard) or a budget, not both")
        con.where = _site()
        self.budgets.append((con, spec))
        return con

    def prefer(self, expr: Lin, weight=1):
        """A cost term (v0: recorded and reported, not optimised)."""
        self.preferences.append((expr, _frac(weight)))
        return expr

    def lower(self) -> tuple[dict, list[Var], dict]:
        """Plain rows for the native solver, its variables, and the owner
        (`Constraint` or `Either`) of each row id. Variables are in grid
        units (x = grid · k), so every solved position is on the grid."""
        g = getattr(self.tech, "grid", 1)
        vars_: dict[Var, int] = {}
        owners: dict[str, Any] = {}

        def rows_of(c, owner, keep_const):
            out = []
            for terms, k, kind in c.rows:
                live = {v: x * g for v, x in terms.items() if v.value is None}
                k = k + sum(x * v.value for v, x in terms.items() if v.value is not None)
                if not live and not keep_const:
                    if (kind == "eq" and k != 0) or (kind == "ge" and k < 0):
                        raise Infeasible(f"{c.where}: constraint between fixed things does not hold ({k} DBU)")
                    continue
                m = math.lcm(*(F(x).denominator for x in live.values()), F(k).denominator)
                rid = str(len(owners))
                owners[rid] = owner
                out.append({"id": rid, "kind": kind, "const": int(k * m),
                            "terms": [[vars_.setdefault(v, len(vars_)), int(x * m)] for v, x in live.items()]})
            return out

        rows = [r for c in self.constraints for r in rows_of(c, c, False)]
        either = [{"id": f"e{i}", "alts": [[r for c in alt for r in rows_of(c, e, True)] for alt in e.alts]}
                  for i, e in enumerate(self.eithers) if e.chosen is None]
        return {"vars": [v.name for v in vars_], "rows": rows, "either": either}, list(vars_), owners

    def solve(self, tries: int = 256) -> Solution:
        """Place every free instance and variable so all `require`d rows hold
        exactly (jointly with routes), then draw the relational boxes, routes
        and vias and evaluate the required checks. `tries` bounds the
        `either` enumeration."""
        req, vars_, owners = self.lower()
        unbound = [v for v in self.frees if v.value is None and v not in vars_]
        if unbound:
            raise Unsupported(f"{unbound[0].name} unbound: declared at {unbound[0].site}, named by no constraint")
        out = {"values": [], "free": [], "chosen": []}
        if req["rows"] or req["either"]:
            req["tries"] = tries
            out = solve_rows(req)
            if out["status"] != "satisfied":
                where = ", ".join(sorted({owners[i].where for i in out["core"]}))
                err = {"infeasible": Infeasible, "off_grid": OffGrid, "unsupported": Unsupported,
                       "exhausted": Exhausted}.get(out["status"], Violated)
                raise err(f"{out['status']}: constraints at {where}")
        g = getattr(self.tech, "grid", 1)
        for v, x in zip(vars_, out["values"]):
            v.value = F(x) * g
        for e, i in zip([e for e in self.eithers if e.chosen is None], out["chosen"]):
            e.chosen = i
            self.constraints.extend(e.alts[i])  # the kept alternative is now plain rows
        for i in self.insts:
            i._freeze()
        pending, self.pending = self.pending, []
        for p in pending:
            p._materialise()
        if self.checks:
            flat = flatten(self)
            bad = [c.where for c in self.checks if not c.holds(flat)]
            if bad:
                raise Violated(f"violated: checks at {', '.join(bad)}")
        self.checked = len(self.checks)
        free = [vars_[i].name for i in out["free"]]
        return Solution("satisfied", {v.name: v.value for v in vars_}, free, [], self._budgets())

    def _budgets(self):
        flat = flatten(self) if any(isinstance(c, Check) for c, _ in self.budgets) else None
        return [(c.where, spec, "satisfied" if (c.holds(flat) if isinstance(c, Check) else c.holds()) else "violated")
                for c, spec in self.budgets]

    def unsolved(self) -> bool:
        return bool(self.pending or len(self.checks) > self.checked
                    or any(e.chosen is None for e in self.eithers)) or any(
            v.value is None for c in self.constraints for t, _, _ in c.rows for v in t)


# --------------------------------------------------------------- registry

In, Out, InOut = "in", "out", "inout"


class Io(dict):
    """Declared IO: name -> direction (or a list of directions for a bus)."""

    def __init__(self, **ports):
        super().__init__(ports)


def block(io: Io | None = None):
    """Make a class a block: a frozen dataclass with declared IO."""
    def wrap(cls):
        cls = dataclasses.dataclass(frozen=True)(cls)
        cls.__rla_io__ = io if io is not None else Io()
        cls.__rla_name__ = f"{cls.__module__}.{cls.__qualname__}"
        return cls
    return wrap


@dataclasses.dataclass(frozen=True)
class Tech:
    """A technology: its name, manufacturing grid (DBU) and layer map; `rla.sky130.SKY130`,
    `rla.asap7.ASAP7`. `pins` maps a layer to its (pin, label) GDS pairs; `view` a layer to
    "hide" | "outline" | "cut" for `svg_text`."""
    name: str
    grid: int
    layers: dict[str, tuple[int, int]]
    colors: dict[str, str] = dataclasses.field(default_factory=dict)
    order: dict[str, int] = dataclasses.field(default_factory=dict)
    pins: dict[str, tuple[tuple[int, int], tuple[int, int]]] = dataclasses.field(default_factory=dict)
    view: dict[str, str] = dataclasses.field(default_factory=dict)


def _block_name(t) -> str:
    n = getattr(t, "__rla_name__", None)
    if n is None:
        raise TypeError(f"{t!r} is not an @rla.block class")
    return n


class Registry:
    """The runtime `impl Layout for T` table; lookups run in the native core."""

    def __init__(self):
        self.handle = _impl.registry_new()
        self.impls: dict[str, Any] = {}

    def register(self, block_type, view: str, schema: str, fn, version: int = 1):
        impl = f"{fn.__module__}.{fn.__qualname__}#{len(self.impls)}"
        _call(_impl.register, self.handle, json.dumps(
            {"block": _block_name(block_type), "view": view, "schema": schema, "impl": impl, "version": version}))
        self.impls[impl] = fn
        return fn

    def layout(self, block_type, tech, version: int = 1):
        """Decorator: `@reg.layout(Inverter, SKY130)` over `def f(self, cell)`."""
        return lambda fn: self.register(block_type, "layout", tech.name, fn, version)

    def resolve(self, block_type, view: str, schema: str):
        r = json.loads(_call(_impl.resolve, self.handle, json.dumps(
            {"block": _block_name(block_type), "view": view, "schema": schema})))
        return self.impls[r["impl"]], r["version"]


default_registry = Registry()
layout = default_registry.layout


class Library:
    """Generates, validates and caches cells for one technology."""

    def __init__(self, tech, registry: Registry | None = None):
        self.tech, self.registry = tech, registry or default_registry
        self.cache: dict[tuple, Cell] = {}

    def resolve(self, block_type, view: str = "layout"):
        return self.registry.resolve(block_type, view, self.tech.name)

    def layout(self, b) -> Cell:
        fn, version = self.resolve(type(b))
        key = (_block_name(type(b)), fn.__qualname__, version, self.tech.name,
               tuple((f.name, getattr(b, f.name)) for f in dataclasses.fields(b)))
        if key in self.cache:
            return self.cache[key]
        cell = Cell(f"{type(b).__name__}_{len(self.cache)}", self.tech, lib=self)
        out = fn(b, cell)
        bundle, data = out if isinstance(out, tuple) else (out, None)
        if cell.unsolved():
            cell.solve()
        bundle = Bundle(bundle or {})
        want = set(type(b).__rla_io__)
        if set(bundle) != want:
            raise AssociatedTypeMismatch(f"{type(b).__name__}: returned ports {sorted(bundle)}, declared {sorted(want)}")
        cell.bundle, cell.data = bundle, data
        self.cache[key] = cell
        return cell

    def write_gds(self, cell: Cell, path: str) -> None:
        with open(path, "wb") as f:
            f.write(gds_bytes(flatten(cell), self.tech, cell.name))


# ------------------------------------------------------------------ export


def flatten(cell: Cell) -> list[dict]:
    """Every shape of the hierarchy in the top frame, as plain rows (native)."""
    cells, seen = {}, {}

    def walk(c: Cell) -> str:
        if id(c) in seen:
            return seen[id(c)]
        key = f"{c.name}#{len(seen)}"
        seen[id(c)] = key
        insts = []
        for i in c.insts:
            t = i.transformation
            insts.append({"name": i.name, "cell": walk(i.cell), "orient": t.orient, "dx": t.dx, "dy": t.dy})
        cells[key] = {"shapes": [s.row() for s in c.shapes], "insts": insts}
        return key

    top = walk(cell)
    return json.loads(_call(_impl.flatten, json.dumps({"cells": cells, "top": top})))["shapes"]


def gds_bytes(rows: list[dict], tech, cell_name: str = "TOP") -> bytes:
    """GDSII bytes for flat rows; layers mapped through `tech.layers` (native)."""
    shapes = []
    for r in rows:
        if r["layer"] not in tech.layers:
            raise UnitError(f"layer {r['layer']} is not in {tech.name}")
        s = {"gds": list(tech.layers[r["layer"]]), "kind": r["kind"]}
        s.update({k: r[k] for k in ("box", "points", "width") if k in r})
        shapes.append(s)
    return _call(_impl.gds, json.dumps({"lib": tech.name, "cell": cell_name, "user_per_dbu": 1e-3,
                                        "meters_per_dbu": 1e-9, "shapes": shapes}))


# Units of one device share a colour, so matching patterns read at a glance.
_LABEL_COLORS = {"A": "#147d92", "B": "#8055aa", "C": "#c67c22", "D": "#a2a7b0", "E": "#38824f",
                 "F": "#b54c5c", "0": "#147d92", "1": "#8055aa", "2": "#c67c22", "3": "#38824f",
                 "T": "#b54c5c"}


_SUPPLY = {"VSS", "GND", "VDD", "VCC", "AVDD", "AVSS", "DVDD", "DVSS"}
_NET_PALETTE = ("#147d92", "#8055aa", "#c67c22", "#38824f", "#b54c5c", "#2f6fb0", "#8a6d3b")


def _net_color(net: str) -> str:
    """Wires of one net share a colour; supplies and shields are grey."""
    if net.upper() in _SUPPLY:
        return "#7b8794"
    return _NET_PALETTE[sum(map(ord, net)) % len(_NET_PALETTE)]


def _row_box(r):
    if r["kind"] == "rect":
        return r["box"]
    if r["kind"] == "polygon":
        xs, ys = [p[0] for p in r["points"]], [p[1] for p in r["points"]]
        return [min(xs), min(ys), max(xs), max(ys)]
    h = r.get("width", 0) / 2
    xs, ys = [p[0] for p in r["points"]], [p[1] for p in r["points"]]
    return [min(xs) - h, min(ys) - h, max(xs) + h, max(ys) + h]


def _merge_outlines(rows: list[dict], view: dict) -> list[dict]:
    """Outline layers (wells) drawn as the mask sees them: one outline per merged
    region, not one per tile that drew a piece of it."""
    from . import region
    out = [r for r in rows if view.get(r["layer"]) != "outline" or r["kind"] == "path"]
    for layer in sorted({r["layer"] for r in rows if view.get(r["layer"]) == "outline" and r["kind"] != "path"}):
        merged = region.native("union", [r for r in rows if r["layer"] == layer and r["kind"] != "path"])
        for k, rings in enumerate(merged["polygons"]):
            out += [{"name": f"{layer}.{k}.{j}", "layer": layer, "kind": "polygon", "points": ring}
                    for j, ring in enumerate(rings)]
    return out


_FONT = "Inter, 'Helvetica Neue', Arial, sans-serif"
_UNIT = re.compile(r"(?:^|/)unit\.([A-Za-z0-9]+)\.")  # a matched unit instance: unit.<label>.<row>.<col>


def _label(row) -> str | None:
    """A shape's unit label: its own `label`, or its unit instance's."""
    if row.get("label"):
        return row["label"]
    m = _UNIT.search(row["name"])
    return m.group(1) if m else None


def _nice(span: float) -> float:
    """A round scale-bar length (1, 2 or 5 × 10^k) near a fifth of `span`."""
    target = span / 5
    k = 10 ** math.floor(math.log10(target))
    return max((m * k for m in (1, 2, 5)), key=lambda v: -abs(v - target) if v <= target * 1.6 else -1e18)


def svg_text(rows: list[dict], tech, title: str = "", *, view: dict | None = None,
             pins: dict | None = None) -> str:
    """A clean, to-scale drawing of flat rows, for reading a layout at a glance.

    Layers stack in `tech.order`, each with its colour from `tech.colors`; metals are
    hatched in alternating directions so overlaps stay readable. `view` maps a layer
    to "hide" (implants, markers), "outline" (wells: dashed, merged) or "cut"
    (contacts, vias: small dark squares); default `tech.view`. Unit labels (A, B, …)
    tint their shapes. `pins` (name -> (l, b, r, t)) are labelled where they don't
    collide: straps at their left end, columns above, small pads on top. A legend of
    the drawn layers and a scale bar sit under the drawing; hover a shape for its
    name, layer and net. A matched unit (an instance named `unit.<label>.…`) has its
    diffusion tinted by its label, with the label on it."""
    view = getattr(tech, "view", {}) if view is None else view
    rows = _merge_outlines([r for r in rows if view.get(r["layer"]) != "hide"], view)
    if not rows:
        return '<svg xmlns="http://www.w3.org/2000/svg"/>\n'
    boxes = [_row_box(r) for r in rows]
    l, b = min(x[0] for x in boxes), min(x[1] for x in boxes)
    r_, t = max(x[2] for x in boxes), max(x[3] for x in boxes)
    size = max(r_ - l, t - b) or 1
    font = size / 42
    stroke = size / 900

    # Pin labels: place each, nudging off earlier labels; the canvas grows to hold them.
    def text_box(x, y, s, anchor):
        w = len(s) * font * 0.62
        x0 = {"end": x - w, "middle": x - w / 2}.get(anchor, x)
        return (x0, y - font * 0.6, x0 + w, y + font * 0.6)

    def hits(a, c):
        return a[0] < c[2] and c[0] < a[2] and a[1] < c[3] and c[1] < a[3]

    placed, labels = [], []
    for name, (pl, pb, pr, pt) in sorted((pins or {}).items(), key=lambda kv: (-kv[1][3], kv[1][0])):
        w, h, gap = pr - pl, pt - pb, font * 0.5
        cy, cx = (pb + pt) / 2, (pl + pr) / 2
        if w >= 3 * h:   # a strap: at its left end, outside
            tries = [(pl - gap, cy, "end"), (pr + gap, cy, "start")]
        elif h >= 3 * w:  # a column: above it, then below
            tries = [(cx, pt + gap + font * 0.5, "middle"), (cx, pb - gap - font * 0.5, "middle")]
        else:
            tries = [(cx, cy, "middle"), (cx, pt + gap + font * 0.5, "middle")]
        tries += [(x, y + d * font * 1.3, a) for d in (1, -1, 2, -2, 3, -3) for x, y, a in tries[:1]]
        for x, y, a in tries:
            box = text_box(x, y, name, a)
            if not any(hits(box, p) for p in placed):
                break
        placed.append(box)
        labels.append((x, y, a, name))
        l, b, r_, t = min(l, box[0]), min(b, box[1]), max(r_, box[2]), max(t, box[3])

    shown = sorted({r["layer"] for r in rows}, key=lambda k: tech.order.get(k, 0))
    layers = [k for k in shown if view.get(k) != "cut"] + (["contact / via"] if any(view.get(k) == "cut" for k in shown) else [])
    pad = font
    l, r_, t = l - pad, r_ + pad, t + pad
    grow = (t - b) * 0.6 - (r_ - l)  # a tall, narrow cell: widen the canvas (centred) for legend and scale bar
    if grow > 0:
        l, r_ = l - grow / 2, r_ + grow / 2
    # Legend rows under the drawing: swatch + name, wrapped to the drawing's width.
    def item(k):  # legend entry width: swatch, gap, name, gap
        return font * 1.4 + len(k) * font * 0.6 + font
    legend, x, row = [], 0.0, 0
    for k in layers:
        if x and x + item(k) > r_ - l:
            x, row = 0.0, row + 1
        legend.append((k, x, row))
        x += item(k)
    foot = font * (1.9 + 1.5 * (row + 1))
    b -= pad
    height = t - b + foot

    def X(v): return v - l
    def Y(v): return t - v

    metals = [k for k in tech.order if k == "li1" or k.startswith("met")]
    defs = []
    for i, k in enumerate(metals):
        c = tech.colors.get(k, "#5c7387")
        ang = 45 if i % 2 == 0 else -45
        p = font * (0.55 + 0.12 * i)
        defs.append(f'<pattern id="p-{k}" patternUnits="userSpaceOnUse" width="{p:.1f}" height="{p:.1f}" '
                    f'patternTransform="rotate({ang})"><rect width="{p:.1f}" height="{p:.1f}" fill="{c}" '
                    f'fill-opacity=".14"/><line x1="0" y1="0" x2="0" y2="{p:.1f}" stroke="{c}" '
                    f'stroke-width="{p * 0.22:.1f}" stroke-opacity=".7"/></pattern>')

    def paint(layer, label=None):
        """(fill, fill-opacity, stroke, dash) for a shape on `layer`."""
        c = _LABEL_COLORS.get(label) or tech.colors.get(layer, "#5c7387")
        mode = "cut" if layer == "contact / via" else view.get(layer)
        if mode == "outline":
            return "none", 0, c, f' stroke-dasharray="{font * 0.5:.1f} {font * 0.3:.1f}"'
        if mode == "cut":
            return "#2e3440", 0.9, "none", ""
        if layer in metals and not label:
            return f"url(#p-{layer})", 1, c, ""
        return c, 0.32 if label is None else 0.45, c, ""

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {r_ - l:.1f} {height:.1f}" width="900" '
           f'role="img" aria-label="{title}" font-family="{_FONT}">',
           f'<defs>{"".join(defs)}</defs>', '<rect width="100%" height="100%" fill="#ffffff"/>']
    units = []
    for row in sorted(rows, key=lambda r: tech.order.get(r["layer"], 0)):
        lab = _label(row) if row["layer"] in ("diff", "tap") else None
        fill, op, sc, dash = paint(row["layer"], lab)
        tip = f'<title>{row["name"]} · {row["layer"]}{" · " + row["net"] if row.get("net") else ""}</title>'
        if row["kind"] == "path":
            pts = " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in row["points"])
            c = tech.colors.get(row["layer"], "#5c7387")
            paint_ = f"url(#p-{row['layer']})" if row["layer"] in metals else c
            out.append(f'<polyline points="{pts}" stroke="{paint_}" stroke-opacity="{1 if row["layer"] in metals else .55}" '
                       f'stroke-width="{row["width"]:.1f}" fill="none" stroke-linecap="square" '
                       f'stroke-linejoin="miter">{tip}</polyline>')
            continue
        if row["kind"] == "rect":
            x0, y0, x1, y1 = row["box"]
            shape = f'<rect x="{X(x0):.1f}" y="{Y(y1):.1f}" width="{x1 - x0:.1f}" height="{y1 - y0:.1f}"'
        else:
            shape = '<polygon points="' + " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in row["points"]) + '"'
        out.append(f'{shape} fill="{fill}" fill-opacity="{op}" stroke="{sc}" stroke-width="{stroke:.1f}"{dash}>{tip}'
                   + ("</rect>" if row["kind"] == "rect" else "</polygon>"))
        if lab in _LABEL_COLORS and row["kind"] == "rect":
            units.append((row["box"], lab))
    for (x0, y0, x1, y1), lab in units:  # on top: the matching pattern is the point of these drawings
        c = _LABEL_COLORS[lab]
        out.append(f'<rect x="{X(x0):.1f}" y="{Y(y1):.1f}" width="{x1 - x0:.1f}" height="{y1 - y0:.1f}" fill="none" '
                   f'stroke="{c}" stroke-width="{stroke * 3:.1f}"/>')
        if min(x1 - x0, y1 - y0) >= 1.2 * font:
            out.append(f'<text x="{X((x0 + x1) / 2):.1f}" y="{Y((y0 + y1) / 2):.1f}" font-size="{font * 1.1:.1f}" '
                       f'font-weight="700" text-anchor="middle" dominant-baseline="central" fill="{c}" '
                       f'stroke="#ffffff" stroke-width="{font * 0.22:.1f}" paint-order="stroke">{lab}</text>')
    for x, y, a, name in labels:
        out.append(f'<text x="{X(x):.1f}" y="{Y(y):.1f}" font-size="{font:.1f}" font-weight="600" text-anchor="{a}" '
                   f'dominant-baseline="central" fill="#1f2933" stroke="#ffffff" stroke-width="{font * 0.25:.1f}" '
                   f'paint-order="stroke">{name}</text>')

    # Footer: scale bar, then the legend.
    y0 = t - b + font * 0.4
    bar = _nice(r_ - l)
    unit = f"{bar / 1000:g} µm" if bar >= 1000 else f"{bar:g} nm"
    out.append(f'<g fill="#1f2933" font-size="{font * 0.85:.1f}"><rect x="{pad:.1f}" y="{y0:.1f}" width="{bar:.1f}" '
               f'height="{font * 0.25:.1f}"/><text x="{pad + bar + font * 0.5:.1f}" y="{y0 + font * 0.15:.1f}" '
               f'dominant-baseline="central">{unit}</text></g>')
    for k, x, row in legend:
        fill, op, sc, dash = paint(k)
        ly = y0 + font * (1.0 + 1.5 * row)
        out.append(f'<rect x="{pad + x:.1f}" y="{ly:.1f}" width="{font:.1f}" height="{font:.1f}" fill="{fill}" '
                   f'fill-opacity="{op}" stroke="{sc}" stroke-width="{stroke * 1.5:.1f}"{dash}/>'
                   f'<text x="{pad + x + font * 1.4:.1f}" y="{ly + font / 2:.1f}" font-size="{font * 0.85:.1f}" '
                   f'dominant-baseline="central" fill="#3e4c59">{k}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def write_svg(cell: Cell, path: str) -> None:
    """`svg_text` of the flattened cell, with its ports labelled."""
    pins = {k: (v.bbox.l, v.bbox.b, v.bbox.r, v.bbox.t) for k, v in cell.bundle.items() if hasattr(v, "bbox")}
    with open(path, "w", encoding="utf-8") as f:
        f.write(svg_text(flatten(cell), cell.tech, cell.name, pins=pins))


# ------------------------------------------------------------ routing
# Relative routing (plan 12) lives in rla.route; its Cell methods are bound here.

from . import route as _route  # noqa: E402
from .route import (E, N, W, S, H, V, Leg, Via, ViaSpec, Tracks, Route, Box, Ring,  # noqa: E402
                    route_rows, meander, within, L, Z, U, spacing, differential, star_only)

for _m in _route.CELL_METHODS:
    setattr(Cell, _m, getattr(_route, _m))
