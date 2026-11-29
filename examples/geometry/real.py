"""Non-Manhattan geometry on real SKY130: a 45° met1 polygon from relative edge steps.

    cell = lib.layout(Bevel())                 # the atlas's beveled octagon on met1

Magic checks it as drawn (SKY130 allows 45° edges on the metals); the predicates are measured
on the polygon's own vertices.
"""
from rla import Bundle, InOut, Io, Rect, Shape, block, layout, nm
from rla.sky130 import SKY130, rule

from real_common import CLEAN, check, pins_only

U = 100 * nm                    # the atlas teaching unit
EDGES = [(16, 0), (4, 4), (0, 8), (-4, 4), (-16, 0), (-4, -4), (0, -8), (4, -4)]


@block(io=Io(A=InOut))
class Bevel:
    """The atlas's beveled octagon (edge steps in U) as one met1 polygon, net A."""
    scale: int = 1              # U per atlas unit


@layout(Bevel, SKY130)
def bevel_layout(self: Bevel, cell):
    k = self.scale * U
    poly = cell.polygon("bevel", at=cell.origin, steps=[(dx * k, dy * k) for dx, dy in EDGES], layer="met1", net="A")
    b = poly.bbox
    cx, cy = (b.l + b.r) // 2, (b.b + b.t) // 2
    return Bundle(A=Shape("met1", Rect(cx - 200, cy - 200, cx + 200, cy + 200)))


def arbitrary_polygon(lib, pdk):
    return lib.layout(Bevel()), pins_only("A"), None


def _seg_dist(p, q, r, s) -> float:
    """Distance between segments pq and rs (0 if they cross)."""
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    if (cross(p, q, r) > 0) != (cross(p, q, s) > 0) and (cross(r, s, p) > 0) != (cross(r, s, q) > 0):
        return 0.0

    def pt(a, b, c):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((c[0] - a[0]) * dx + (c[1] - a[1]) * dy) / (dx * dx + dy * dy)))
        return ((a[0] + t * dx - c[0]) ** 2 + (a[1] + t * dy - c[1]) ** 2) ** .5
    return min(pt(p, q, r), pt(p, q, s), pt(r, s, p), pt(r, s, q))


def arbitrary_polygon_predicates(cell):
    pts = cell["bevel"].geom.points
    pts = pts[:-1] if pts[0] == pts[-1] else pts
    edges = list(zip(pts, pts[1:] + pts[:1]))
    octilinear = all(x0 == x1 or y0 == y1 or abs(x1 - x0) == abs(y1 - y0) for (x0, y0), (x1, y1) in edges)
    diag = sum(x0 != x1 and y0 != y1 for (x0, y0), (x1, y1) in edges)
    n = len(edges)
    gap = min(_seg_dist(*edges[i], *edges[j]) for i in range(n) for j in range(i + 2, n) if (i, j) != (0, n - 1))
    return [check("every edge at a multiple of 45°, some at 45°", (True, 4), (octilinear, diag)),
            check("vertices on the 5 nm grid", True, all(x % SKY130.grid == 0 and y % SKY130.grid == 0 for x, y in pts)),
            check("simple, and no two non-adjacent edges closer than met1.1", True, gap >= rule("met1.1"), f"{gap:.0f} nm")]


REAL = {
    "arbitrary-polygon": {
        "title": "Beveled met1 octagon with 45° edges",
        "about": "The atlas's beveled octagon, 2.4 × 1.6 µm, drawn from its eight relative edge steps as one met1 "
                 "polygon with four 45° edges, every vertex on the 5 nm grid. Magic DRC reads the 45° edges as "
                 "drawn; LVS: one pin, A, on the polygon.",
        "build": arbitrary_polygon,
        "show": ("Bevel", "bevel_layout", "arbitrary_polygon"),
        "expect": CLEAN,
        "predicates": arbitrary_polygon_predicates,
    },
}
