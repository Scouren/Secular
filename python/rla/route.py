"""Relative routing (relative-layout-atlas/docs/plan/12-relative-routing.md).

A route is a start point and a list of compass legs; every vertex is an exact
`Lin`, so a route anchored to `inst.ports` stays attached when placement or
parameters change. Nothing searches: topology is what the caller writes, or
what a template (`mirror`, `offset`/`shield`, `meander`, `star`, `htree`,
`comb`, `bus`, `ring`, `mesh`) writes for it, and the rows go to the same
`cell.solve()` as placement.

    a = cell.route("a", at=tx.ports.a.center, legs=[E(4*um), N(jog), E(rx.ports.a.cx)],
                   layer="met1", width=200*nm, net="A", end=rx.ports.a)
    n = cell.mirror(a, "n", about=axis, net="AN")

Legs: `E/N/W/S(arg)` go *to* a position `Lin` or *by* a `Length`/displacement
measured along the leg (`W(1*um)` moves x by −1 µm) and add a direction row (sign·Δ ≥ `min_leg`, default 0, so a jog vanishes
when ports align); `H/V(to)` go to a coordinate with no declared direction
(the route then has no affine `length`); `Via(to, spec)` changes layer.

The `Cell` methods here (`CELL_METHODS`) are bound onto `rla.Cell`.
"""
from __future__ import annotations

import dataclasses
from fractions import Fraction as F

from . import (Check, Constraint, Group, Infeasible, Length, Lin, OffGrid, Path, Point, Rect, Shape, Span,
               UnitError, UnsolvedRead, Unsupported, _Anchored, _len, _pos, _site, affine, mid, nm, vec)

CELL_METHODS = ("route", "box", "strap", "mirror", "offset", "shield", "star", "htree", "comb",
                "bus", "via", "mesh")

# ------------------------------------------------------------------- legs

_AXIS = {"E": "x", "W": "x", "H": "x", "N": "y", "S": "y", "V": "y"}
_UNIT = {"E": (1, 0), "W": (-1, 0), "N": (0, 1), "S": (0, -1)}


class Leg:
    """One step of a route: `dir` in E/N/W/S (directed) or H/V (undirected)."""
    __slots__ = ("dir", "arg")

    def __init__(self, d: str, arg):
        self.dir, self.arg = d, arg

    def __repr__(self):
        return f"{self.dir}({self.arg!r})"


def E(arg) -> Leg: return Leg("E", arg)
def N(arg) -> Leg: return Leg("N", arg)
def W(arg) -> Leg: return Leg("W", arg)
def S(arg) -> Leg: return Leg("S", arg)
def H(to) -> Leg: return Leg("H", to)
def V(to) -> Leg: return Leg("V", to)


_BACK = {N: S, S: N, E: W, W: E}


@dataclasses.dataclass(frozen=True)
class ViaSpec:
    """A cut array rule (upstream `ViaMaker` as data): cut size, cut space,
    metal enclosure, cut layer."""
    cut: Length
    space: Length
    enclosure: Length
    layer: str


@dataclasses.dataclass(frozen=True)
class Via:
    """A layer-change leg: the route continues on `to`; cuts fill the w×w cap."""
    to: str
    spec: ViaSpec


def _walk(start: Point, legs) -> tuple[list[Point], list[str], list[tuple[int, Via]]]:
    x, y = start.x, start.y
    pts, dirs, vias = [Point(x, y)], [], []
    for leg in legs:
        if isinstance(leg, Via):
            vias.append((len(pts) - 1, leg))
            continue
        if not isinstance(leg, Leg):
            raise TypeError(f"a leg is E/N/W/S/H/V(...) or Via(...), not {leg!r}")
        axis = _AXIS[leg.dir]
        cur = x if axis == "x" else y
        a, sign = leg.arg, -1 if leg.dir in "WS" else 1
        if isinstance(a, Lin):
            if a.axis != axis:
                raise UnitError(f"{leg.dir} leg takes an {axis} position or displacement, got {a!r}")
            nxt = a if a.kind == "pos" else cur + a * sign
        else:
            nxt = cur + _len(a) * sign
        x, y = (nxt, y) if axis == "x" else (x, nxt)
        pts.append(Point(x, y))
        dirs.append(leg.dir)
    return pts, dirs, vias


def _coords(p: Point, q: Point, d: str) -> tuple[Lin, Lin]:
    return (p.x, q.x) if _AXIS[d] == "x" else (p.y, q.y)


def _direction_rows(pts, dirs, min_leg) -> Constraint:
    rows = []
    for p, q, d in zip(pts, pts[1:], dirs):
        if d in _UNIT:
            a, b = _coords(p, q, d)
            rows += ((b - a if sum(_UNIT[d]) > 0 else a - b) >= min_leg).rows
    return Constraint(rows)


def _length(pts, dirs) -> Lin | None:
    """Σ sign·Δ as one affine expression (axis "len"); None with an H/V leg."""
    total = Lin("len", "disp")
    for p, q, d in zip(pts, pts[1:], dirs):
        if d not in _UNIT:
            return None
        a, b = _coords(p, q, d)
        dd = (b - a) * sum(_UNIT[d])
        total = total + Lin("len", "disp", dd.terms, dd.const)
    return total


def route_rows(start: Point, legs, min_leg=0) -> tuple[list[Point], Constraint, Lin | None]:
    """Pure tier under `cell.route`: (vertices, direction rows, length)."""
    pts, dirs, _ = _walk(start, legs)
    return pts, _direction_rows(pts, dirs, min_leg), _length(pts, dirs)


def meander(amp, periods: int, pitch, along=E, swing=N) -> list[Leg]:
    """`periods` × (swing amp, along pitch, back amp, along pitch): legs only.
    With `amp` a `cell.free(..., disp=True)` the length is 2·periods·amp + const."""
    back = _BACK[swing]
    return [leg for _ in range(periods) for leg in (swing(amp), along(pitch), back(amp), along(pitch))]


def within(x: Lin, y: Lin, tol) -> Constraint:
    """|x − y| ≤ tol as two affine rows. For length matching the default band
    is tol = periods·grid (always holds a lattice point); `x == y` is exact
    and reports `off_grid` when the grid forbids it."""
    return Constraint((x - y <= tol).rows + (y - x <= tol).rows)


def L(to, h=E, v=N, first: str = "x") -> list[Leg]:
    """Two legs to `to`: horizontal then vertical (`first="x"`) or the reverse."""
    p = _point(to)
    return [h(p.x), v(p.y)] if first == "x" else [v(p.y), h(p.x)]


def Z(to, jog: Lin, h=E, v=N, first: str = "x") -> list[Leg]:
    """Three legs to `to` with the middle one at `jog` (an x position for
    `first="x"`, else y), usually a `cell.free` variable."""
    p = _point(to)
    return [h(jog), v(p.y), h(p.x)] if first == "x" else [v(jog), h(p.x), v(p.y)]


def U(to, jog: Lin, out=N, along=E) -> list[Leg]:
    """Out to `jog`, along to `to`, back to `to`: a detour around something."""
    p = _point(to)
    if out in (N, S):
        return [out(jog), along(p.x), _BACK[out](p.y)]
    return [out(jog), along(p.y), _BACK[out](p.x)]


# ----------------------------------------------------------------- checks
# Constructors only; `rla.check` (the geometry module) evaluates them.

def spacing(layer: str, min) -> Check:
    """Hard: every pair of different-net shapes on `layer` at least `min` apart."""
    return Check("spacing", layer=layer, min=_len(min))


def differential(a, b) -> Check:
    """The two routes have the same per-layer length/area/vias signature."""
    return Check("differential", a=a, b=b)


def star_only(net: str, root, halo=0) -> Check:
    """Shapes of `net` meet only within `halo` of `root` (star/Kelvin)."""
    return Check("star_only", net=net, root=root, halo=_len(halo))


# ---------------------------------------------------------------- objects


def _grid(cell) -> int:
    return getattr(cell.tech, "grid", 1)


def _point(at) -> Point:
    if isinstance(at, Point):
        return at
    if isinstance(at, _Anchored):
        return at.center
    raise TypeError(f"expected a Point or something with anchors, got {type(at).__name__}")


def _land(pt: Point, target, w: int) -> Constraint:
    """`pt` on `target`: equal to a Point, or inside a box shrunk by w/2."""
    if isinstance(target, Point):
        return pt == target
    h = Length(F(w, 2))
    return Constraint((pt.x >= target.left + h).rows + (pt.x <= target.right - h).rows
                      + (pt.y >= target.bottom + h).rows + (pt.y <= target.top - h).rows)


def _emit(cell, s: Shape, reserved: bool) -> Shape:
    cell._grid(s)
    if not reserved:
        cell._name(s.name, s, "S")
    cell.shapes.append(s)
    return s


def _constant(pts) -> bool:
    return not any(c.terms for p in pts for c in (p.x, p.y))


def _settle(cell, obj, rows: Constraint, pts) -> None:
    """Draw now when the geometry is constant (checking its constant rows),
    else at `cell.solve()`."""
    if not _constant(pts):
        cell.pending.append(obj)
        return
    for terms, k, kind in rows.rows:
        if not terms and ((kind == "eq" and k != 0) or (kind == "ge" and k < 0)):
            raise Infeasible(f"{rows.where}: {obj.name} does not hold on constant geometry ({k} DBU)")
    obj._materialise()


class LegView:
    """Leg i of a route: `track` (its fixed coordinate), `lo`/`hi` (its span)."""
    __slots__ = ("track", "lo", "hi")

    def __init__(self, track: Lin, lo: Lin, hi: Lin):
        self.track, self.lo, self.hi = track, lo, hi


class Route:
    """A relational wire: Manhattan vertices as `Point`s of `Lin`s, drawn as
    `Path` shapes (one per layer run) and via arrays at `solve()`."""

    def __init__(self, cell, name, points, dirs, *, layer, width: int, net, vias):
        self.cell, self.name, self.points, self.dirs = cell, name, points, dirs
        self.layer, self.width, self.net, self.vias = layer, width, net, vias
        self.where, self.shapes = "", []
        self._len = _length(points, dirs)

    @property
    def start(self) -> Point:
        return self.points[0]

    @property
    def end(self) -> Point:
        return self.points[-1]

    @property
    def length(self) -> Lin:
        """Centreline length as an affine `Lin` (axis "len")."""
        if self._len is None:
            raise Unsupported(f"{self.where}: {self.name} has an H/V leg; its length is not affine")
        return self._len

    def leg(self, i: int) -> LegView:
        p, q, d = self.points[i], self.points[i + 1], self.dirs[i]
        if d not in _UNIT:
            raise Unsupported(f"{self.name} leg {i} is {d}: its direction (lo/hi) is not declared")
        a, b = _coords(p, q, d)
        lo, hi = (a, b) if sum(_UNIT[d]) > 0 else (b, a)
        return LegView(p.y if _AXIS[d] == "x" else p.x, lo, hi)

    @property
    def shape(self) -> Shape:
        if not self.shapes:
            raise UnsolvedRead(f"{self.name} is not drawn yet (call cell.solve()) or collapsed to a point")
        return self.shapes[0]

    def drawn(self) -> Shape:
        return self.shape

    def _materialise(self):
        g = _grid(self.cell)
        pts = []
        for p in self.points:
            x, y = p.x.value, p.y.value
            if x.denominator != 1 or y.denominator != 1 or x % g or y % g:
                raise OffGrid(f"{self.where}: {self.name} vertex ({x}, {y}) is off the {g} DBU grid")
            pts.append((int(x), int(y)))
        runs, begin, layer = [], 0, self.layer
        for i, v in self.vias:
            runs.append((layer, pts[begin:i + 1]))
            layer, begin = v.to, i
        runs.append((layer, pts[begin:]))
        for layer, run in runs:
            run = _simplify(run)
            if len(run) < 2:
                continue
            name = f"{self.name}.{len(self.shapes)}" if self.shapes else self.name
            self.shapes.append(_emit(self.cell, Shape(layer, Path(run, self.width), net=self.net, name=name),
                                     reserved=not self.shapes))
        h = self.width // 2
        for j, (i, v) in enumerate(self.vias):
            x, y = pts[i]
            cap = Rect(x - h, y - h, x + h, y + h)
            s = v.spec
            self.cell.vias(f"{self.name}.v{j}", bottom=cap, top=cap, cut=s.cut, space=s.space,
                           enclosure=s.enclosure, layer=s.layer, net=self.net)


def _simplify(run):
    """Drop repeated vertices and the middle of straight, monotone triples."""
    out = []
    for p in run:
        if out and out[-1] == p:
            continue
        if len(out) >= 2:
            a, b = out[-2], out[-1]
            for k in (0, 1):
                if a[1 - k] == b[1 - k] == p[1 - k] and (b[k] - a[k]) * (p[k] - b[k]) >= 0:
                    out.pop()
                    break
        out.append(p)
    return out


def _new_route(cell, name, pts, dirs, *, layer, width, net, vias=(), landings=(), min_leg=0) -> Route:
    g = _grid(cell)
    w = _len(width).int()
    if w <= 0 or w % (2 * g):
        raise OffGrid(f"{name}: width {w} DBU is not a positive even multiple of the {g} DBU grid")
    if not dirs:
        raise ValueError(f"{name}: a route needs at least one E/N/W/S/H/V leg")
    r = Route(cell, name, pts, dirs, layer=layer, width=w, net=net, vias=list(vias))
    cell._name(name, r, "R")
    rows = _direction_rows(pts, dirs, min_leg)
    for c in landings:
        rows.rows += c.rows
    cell.require(rows)
    r.where = rows.where
    _settle(cell, r, rows, pts)
    return r


class Box(_Anchored):
    """A relational rectangle (`Rect.from_spans` over `Lin` spans), drawn at
    `solve()`; `shape` afterwards."""

    def __init__(self, cell, name, sides, layer, net, tags):
        self.cell, self.name, self.sides, self.layer, self.net, self.tags = cell, name, sides, layer, net, tags
        self.where, self._shape = "", None

    def _box(self):
        return self.sides

    @property
    def shape(self) -> Shape:
        if self._shape is None:
            raise UnsolvedRead(f"{self.name} is not drawn yet; call cell.solve() first")
        return self._shape

    def drawn(self) -> Shape:
        return self.shape

    @property
    def bbox(self) -> Rect:
        return self.shape.bbox

    def _materialise(self):
        v = [c.value for c in self.sides]
        if any(x.denominator != 1 for x in v):
            raise OffGrid(f"{self.where}: {self.name} lands on a fraction of a DBU")
        self._shape = _emit(self.cell, Shape(self.layer, Rect(*map(int, v)), net=self.net, name=self.name,
                                             **self.tags), reserved=True)


def _side(axis: str, v) -> Lin:
    if isinstance(v, Lin):
        if v.axis != axis or v.kind != "pos":
            raise UnitError(f"a span on {axis} takes {axis} positions, got {v!r}")
        return v
    return _pos(axis, v.dbu if isinstance(v, Length) else v)


class _Frame(_Anchored):
    __slots__ = ("sides",)

    def __init__(self, sides):
        self.sides = sides

    def _box(self):
        return self.sides


class Side:
    """One side of a ring: its member (Shape or Box) and its centre `track`."""
    __slots__ = ("member", "track")

    def __init__(self, member, track: Lin):
        self.member, self.track = member, track


class Ring(Group):
    """`cell.ring`: members `name.S/N/W/E`, `inner`/`outer` frames and `S/N/W/E` sides with `.track`."""

    def __init__(self, name, members, inner: _Anchored, outer: _Anchored):
        super().__init__(name, members)
        self.inner, self.outer = inner, outer
        s, n, w, e = members
        self.S = Side(s, mid(outer.bottom, inner.bottom))
        self.N = Side(n, mid(inner.top, outer.top))
        self.W = Side(w, mid(outer.left, inner.left))
        self.E = Side(e, mid(inner.right, outer.right))


def ring_group(cell, name, members, inner, outer) -> Ring:
    g = Ring(name, members, inner, outer)
    cell._name(name, g, "G")
    cell.groups[name] = g
    return g


class _ViaRequest:
    def __init__(self, cell, name, at: Point, spec: ViaSpec, size: int, net, tags):
        self.cell, self.name, self.at, self.spec, self.size, self.net, self.tags = cell, name, at, spec, size, net, tags
        self.where, self.group = "", None

    def _materialise(self):
        x, y = self.at.values()
        h = F(self.size, 2)
        sides = (x - h, y - h, x + h, y + h)
        if any(c.denominator != 1 for c in sides):
            raise OffGrid(f"{self.where}: via {self.name} lands on a half DBU")
        cap = Rect(*map(int, sides))
        s = self.spec
        self.group = self.cell.vias(self.name, bottom=cap, top=cap, cut=s.cut, space=s.space,
                                    enclosure=s.enclosure, layer=s.layer, net=self.net)
        for m in self.group.members:
            m.tags.update(self.tags)


# ----------------------------------------------------------- cell methods


def route(cell, name, *, at, legs, layer: str, width, net=None, end=None, min_leg=0) -> Route:
    """A wire from `at` (a Point, or a port's centre) along `legs`; `end=`
    lands the last vertex on a Point (equality) or inside a port/box shrunk
    by width/2. Rows join `cell.solve()`; an all-constant route draws now."""
    pts, dirs, vias = _walk(_point(at), legs)
    w = _len(width).int()
    landings = [_land(pts[-1], end, w)] if end is not None else []
    return _new_route(cell, name, pts, dirs, layer=layer, width=width, net=net, vias=vias,
                      landings=landings, min_leg=min_leg)


def box(cell, name, h: Span, v: Span, *, layer: str, net=None, **tags) -> Box:
    """A rectangle over two spans whose ends may be `Lin`s (ports, boxes, free variables)."""
    sides = (_side("x", h.lo), _side("y", v.lo), _side("x", h.hi), _side("y", v.hi))
    b = Box(cell, name, sides, layer, net, tags)
    cell._name(name, b, "B")
    rows = Constraint((sides[2] >= sides[0]).rows + (sides[3] >= sides[1]).rows)
    cell.require(rows)
    b.where = rows.where
    _settle(cell, b, rows, [Point(sides[0], sides[1]), Point(sides[2], sides[3])])
    return b


def strap(cell, name, a, b, *, layer: str, net=None, axis: str = "y") -> Box:
    """A box over `a`'s span from `a` to `b`: `a.bottom → b.top` (axis "y")
    or `a.left → b.right` (axis "x"); `b` past `a` is a row."""
    if axis == "y":
        return box(cell, name, a.hspan(), Span(a.bottom, b.top), layer=layer, net=net)
    return box(cell, name, Span(a.left, b.right), a.vspan(), layer=layer, net=net)


def mirror(cell, r: Route, name, *, about: Lin, net=None, start=None, end=None) -> Route:
    """`r` reflected about the position `about` (an x position mirrors x):
    vertices 2·about − v, so the pair stays symmetric for any solved axis.
    `start=`/`end=` land the image's ends (Point or port)."""
    flip = {"E": "W", "W": "E"} if about.axis == "x" else {"N": "S", "S": "N"}
    if about.axis == "x":
        pts = [Point(affine([(2, about), (-1, p.x)]), p.y) for p in r.points]
    else:
        pts = [Point(p.x, affine([(2, about), (-1, p.y)])) for p in r.points]
    dirs = [flip.get(d, d) for d in r.dirs]
    landings = [_land(pts[0], start, r.width)] if start is not None else []
    if end is not None:
        landings.append(_land(pts[-1], end, r.width))
    return _new_route(cell, name, pts, dirs, layer=r.layer, width=r.width * nm, net=net or r.net,
                      vias=r.vias, landings=landings)


def offset(cell, r: Route, name, *, side: str, gap, width=None, net=None, layer=None, trim=(0, 0)):
    """A parallel route at `gap` (edge to edge) on `side` ("left"/"right" of
    the direction of travel, or "both" → (name.l, name.r)): each track moves
    by w/2 + gap + w'/2, corners at the offset legs' intersections. `trim`
    shortens the first/last leg (negative extends). One layer, no vias."""
    if side == "both":
        kw = dict(gap=gap, width=width, net=net, layer=layer, trim=trim)
        return (offset(cell, r, f"{name}.l", side="left", **kw), offset(cell, r, f"{name}.r", side="right", **kw))
    if any(d not in _UNIT for d in r.dirs):
        raise Unsupported(f"{name}: offset needs E/N/W/S legs, {r.name} has {r.dirs}")
    ws = _len(width).int() if width is not None else r.width
    d = F(r.width, 2) + _len(gap).dbu + F(ws, 2)
    sgn = {"left": 1, "right": -1}[side]
    normal = [(-_UNIT[k][1] * sgn * d, _UNIT[k][0] * sgn * d) for k in r.dirs]
    pts = []
    for j, p in enumerate(r.points):
        before = normal[j - 1] if j > 0 else None
        after = normal[j] if j < len(normal) else None
        if before is not None and after is not None and before != after:
            if before == (-after[0], -after[1]):
                raise Unsupported(f"{name}: {r.name} reverses at vertex {j}; no offset corner")
            off = (before[0] + after[0], before[1] + after[1])
        else:
            off = before if before is not None else after
        pts.append(p + vec(off[0] * nm, off[1] * nm))
    t0, t1 = _len(trim[0]).dbu, _len(trim[1]).dbu
    u0, u1 = _UNIT[r.dirs[0]], _UNIT[r.dirs[-1]]
    pts[0] = pts[0] + vec(u0[0] * t0 * nm, u0[1] * t0 * nm)
    pts[-1] = pts[-1] - vec(u1[0] * t1 * nm, u1[1] * t1 * nm)
    return _new_route(cell, name, pts, list(r.dirs), layer=layer or r.layer, width=ws * nm,
                      net=net if net is not None else r.net)


shield = offset  # a shield is an offset route on the reference net (`net="VSS"`)


def star(cell, name, *, root, to, layer: str, width, net=None, first: str = "y", halo=None) -> list[Route]:
    """One route per target from `root` (L-shaped, `first` axis first),
    named `name0`, `name1`, ...; with `halo`, also requires `star_only`
    (branches meet only at the root). Kelvin = a two-branch star."""
    r0 = _point(root)
    out = []
    for i, t in enumerate(to):
        c = _point(t)
        legs = [V(c.y), H(c.x)] if first == "y" else [H(c.x), V(c.y)]
        out.append(route(cell, f"{name}{i}", at=r0, legs=legs, layer=layer, width=width, net=net, end=t))
    if halo is not None:
        cell.require(star_only(net, root, halo))
    return out


def htree(cell, prefix, *, root, leaves, layers, width, net=None, via: ViaSpec | None = None) -> dict:
    """An H-tree from `root` to 4^k `leaves` (ordered left-top, left-bottom,
    right-top, right-bottom; recursively by quarters). Arms x_l, x_r, y_b,
    y_t are free with mid(x_l, x_r) == root.x and mid(y_b, y_t) == root.y,
    so root-to-leaf paths are equal by construction; leaves land exactly.
    Parts are `prefix + "l"`, `"r"`, `"lt"`, `"lb"`, `"rt"`, `"rb"` (deeper:
    `"lt.l"`, ...); `layers` is one layer or (horizontal, vertical)."""
    hl, vl = (layers, layers) if isinstance(layers, str) else layers
    n = len(leaves)
    if n < 4 or n & (n - 1) or (n.bit_length() - 1) % 2:
        raise ValueError(f"{prefix}htree: {n} leaves; an H-tree takes 4^k")
    r = _point(root)
    xl, xr = cell.free(prefix + "xl", "x"), cell.free(prefix + "xr", "x")
    yb, yt = cell.free(prefix + "yb", "y"), cell.free(prefix + "yt", "y")
    cell.require(mid(xl, xr) == r.x, mid(yb, yt) == r.y)
    kw = dict(width=width, net=net)
    out = {"l": route(cell, prefix + "l", at=r, legs=[W(xl)], layer=hl, **kw),
           "r": route(cell, prefix + "r", at=r, legs=[E(xr)], layer=hl, **kw)}
    for side, x in (("l", xl), ("r", xr)):
        j = Point(x, r.y)
        if via is not None and hl != vl:
            _request_via(cell, f"{prefix}{side}.via", at=j, lo=hl, hi=vl, spec=via, net=net)
        for end, y, leg in (("t", yt, N), ("b", yb, S)):
            out[side + end] = route(cell, prefix + side + end, at=j, legs=[leg(y)], layer=vl, **kw)
    q = n // 4
    for i, k in enumerate(("lt", "lb", "rt", "rb")):
        part = leaves[i * q:(i + 1) * q]
        if q == 1:
            cell.require(_point(part[0]) == out[k].end)
        else:
            sub = htree(cell, f"{prefix}{k}.", root=out[k].end, leaves=part, layers=layers, width=width,
                        net=net, via=via)
            out.update({f"{k}.{s}": v for s, v in sub.items()})
    return out


def comb(cell, name, *, trunk: Route, to, width=None, layer=None, net=None) -> list[Route]:
    """Fishbone: a perpendicular branch from the one-leg `trunk` to each
    target, starting on the trunk at the target's coordinate (`name0`, ...)."""
    if len(trunk.dirs) != 1 or trunk.dirs[0] not in _UNIT:
        raise ValueError(f"{name}: the trunk is a one-leg E/N/W/S route")
    lv = trunk.leg(0)
    across = _AXIS[trunk.dirs[0]] == "x"
    out = []
    for i, t in enumerate(to):
        c = _point(t)
        along = c.x if across else c.y
        cell.require(along >= lv.lo, along <= lv.hi)
        start = Point(c.x, lv.track) if across else Point(lv.track, c.y)
        legs = [V(c.y)] if across else [H(c.x)]
        out.append(route(cell, f"{name}{i}", at=start, legs=legs, layer=layer or trunk.layer,
                         width=width if width is not None else trunk.width * nm,
                         net=net if net is not None else trunk.net, end=t))
    return out


class Tracks:
    """Uniform tracks (upstream `UniformTracks`) whose origin is a `Lin`:
    track i's centre is `start + i·pitch`."""

    def __init__(self, start: Lin, pitch):
        self.start, self.pitch = start, _len(pitch)

    def center(self, i: int) -> Lin:
        return self.start + self.pitch * i


def bus(cell, routes, tracks: Tracks, leg: int = 0) -> list[Constraint]:
    """Route i's leg `leg` runs on track i."""
    return cell.require(*(r.leg(leg).track == tracks.center(i) for i, r in enumerate(routes)))


def via(cell, name, *, at, lo: str, hi: str, spec: ViaSpec, size=None, net=None):
    """A via array request at `at` (may be symbolic), in a size×size cap
    (default cut + 2·enclosure), drawn by `cell.vias` at solve. Draws the
    cuts only; the `lo`/`hi` metals are the routes' (kept as tags)."""
    p = _point(at)
    s = _len(size).int() if size is not None else (spec.cut + spec.enclosure * 2).int()
    if name in cell.names:
        raise ValueError(f"duplicate name {name} in cell {cell.name}")
    req = _ViaRequest(cell, name, p, spec, s, net, {"lo": lo, "hi": hi})
    req.where = _site()
    _settle(cell, req, Constraint([]), [p])
    return req


_request_via = via  # `htree`/`mesh` take a ViaSpec argument named `via`


def mesh(cell, name, *, region, pitch, width, layers, net=None, via: ViaSpec | None = None, margin=0) -> dict:
    """Orthogonal rails over `region` (its size must be known; its place may
    be free): horizontal on layers[0], vertical on layers[1], tracks at
    `margin + i·pitch` from the low edges, vias at the crossings."""
    hl, vl = layers
    p, m = _len(pitch), _len(margin)
    try:
        wide, tall = region.width.value, region.height.value
    except UnsolvedRead:
        raise Unsupported(f"{name}: a mesh needs a region of known size (its position may be free)") from None
    nx, ny = int((wide - 2 * m.dbu) // p.dbu) + 1, int((tall - 2 * m.dbu) // p.dbu) + 1
    if nx < 1 or ny < 1:
        raise ValueError(f"{name}: margin leaves no track")
    xs = [region.left + m + p * i for i in range(nx)]
    ys = [region.bottom + m + p * j for j in range(ny)]
    kw = dict(width=width, net=net)
    out = {"h": [route(cell, f"{name}.h{j}", at=Point(region.left, y), legs=[E(region.right)], layer=hl, **kw)
                 for j, y in enumerate(ys)],
           "v": [route(cell, f"{name}.v{i}", at=Point(x, region.bottom), legs=[N(region.top)], layer=vl, **kw)
                 for i, x in enumerate(xs)], "vias": []}
    if via is not None:
        out["vias"] = [_request_via(cell, f"{name}.c{j}.{i}", at=Point(x, y), lo=hl, hi=vl, spec=via, net=net)
                       for j, y in enumerate(ys) for i, x in enumerate(xs)]
    return out


def ring(cell, name, *, around, clearance, width, layer: str, net=None) -> Ring:
    """The relational ring: four boxes whose sides follow `around`'s `Lin`s."""
    c, w = _len(clearance), _len(width)
    if c.dbu < 0 or w.dbu <= 0:
        raise ValueError(f"{name}: invalid ring")
    l, b, r, t = around._box()
    i = (l - c, b - c, r + c, t + c)
    o = (i[0] - w, i[1] - w, i[2] + w, i[3] + w)
    spans = {"S": (Span(o[0], o[2]), Span(o[1], i[1])), "N": (Span(o[0], o[2]), Span(i[3], o[3])),
             "W": (Span(o[0], i[0]), Span(i[1], i[3])), "E": (Span(i[2], o[2]), Span(i[1], i[3]))}
    members = [box(cell, f"{name}.{k}", h, v, layer=layer, net=net) for k, (h, v) in spans.items()]
    return ring_group(cell, name, members, _Frame(i), _Frame(o))
