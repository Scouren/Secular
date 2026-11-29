"""Reference of the native geometry entries `region`, `connect`, `check`.

Part of the `rla._ref` contract (re-exported there); the Zig twins are
`src/region.zig`, `src/connect.zig`, `src/check.zig`. Same JSON in, same JSON
out, same `ValueError("Code: message")` texts.

Model (ADR-4, ADR-5). Every shape row (`rla.flatten` output: rect / polygon /
path) becomes rectangles: a rect is itself, a path is one rectangle per
Manhattan segment extended by half its width at both ends (GDS pathtype 2),
a polygon is its own region fractured. A region is its slabs
`[(y0, y1, [x0, x1, x0, x1, ...])]`: bottom to top, disjoint, each slab's
intervals sorted and maximal, equal touching slabs merged, empty ones dropped.
Rings enter as vertical edges `(x, y0, y1, w, side)`; a point is inside an
operand where its winding is > 0, and every ring counts positively (the
nonzero rule over orientation-normalised rings), so overlapping shapes union.

Output polygons: outer rings counter-clockwise, holes clockwise (interior on
the left), no repeated closing vertex, no collinear vertices, each ring
starting at its lowest-then-leftmost vertex; pieces touching only at a corner
are separate rings. Polygons sorted by their outer's start `(y, x)`, holes
likewise.

ponytail: rectilinear only (45-degree edges raise Unsupported; upgrade path:
trapezoid slabs). Exact Python sweeps without active-edge pruning; the Zig
twin prunes. Pairwise O(n^2) narrow phase here; the Zig twin sweeps.
"""
from __future__ import annotations

import json
import math

LIMIT = 1 << 61
AMOUNT = 1 << 40  # a check's min, halo or gap; width doubles coordinates

_OPS = {
    "or": lambda a, b: a or b, "and": lambda a, b: a and b,
    "andnot": lambda a, b: a and not b, "xor": lambda a, b: a != b,
}
_REGION_OPS = {"union": "or", "intersection": "and", "difference": "andnot", "xor": "xor"}


# ------------------------------------------------------------------ shapes

def _coord(v):
    if not -LIMIT <= v <= LIMIT:
        raise ValueError(f"Overflow: coordinate {v} is outside +-2^61")
    return v


def rects_of(s) -> list[tuple]:
    """The rectangles of one shape row (see the module doc)."""
    name = s.get("name", "")
    if s["kind"] == "rect":
        l, b, r, t = (_coord(v) for v in s["box"])
        return [(min(l, r), min(b, t), max(l, r), max(b, t))]
    pts = [(_coord(x), _coord(y)) for x, y in s["points"]]
    if s["kind"] == "path":
        w = _coord(s["width"])
        if w % 2:
            raise ValueError(f"Unsupported: path {name} width {w} is odd; its edges would sit on a half DBU")
        h = w // 2
        segs = list(zip(pts, pts[1:])) or [(pts[0], pts[0])]
        for (x0, y0), (x1, y1) in segs:
            if x0 != x1 and y0 != y1:
                raise ValueError(f"Unsupported: path {name} segment ({x0}, {y0})-({x1}, {y1}) is not Manhattan")
        return [(min(x0, x1) - h, min(y0, y1) - h, max(x0, x1) + h, max(y0, y1) + h)
                for (x0, y0), (x1, y1) in segs]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    edges, area2 = [], 0
    for i, (x0, y0) in enumerate(pts):
        x1, y1 = pts[(i + 1) % len(pts)]
        if x0 != x1 and y0 != y1:
            raise ValueError(f"Unsupported: polygon {name} edge ({x0}, {y0})-({x1}, {y1}) is not Manhattan")
        area2 += x0 * y1 - x1 * y0
        if y0 != y1:
            edges.append([x0, min(y0, y1), max(y0, y1), 1 if y1 < y0 else -1, 0])
    if area2 == 0:
        return []
    if area2 < 0:
        for e in edges:
            e[3] = -e[3]
    return fracture(sweep(edges, "or"))


def rect_edges(rects, side=0) -> list:
    out = []
    for l, b, r, t in rects:
        if l < r and b < t:
            out += [(l, b, t, 1, side), (r, b, t, -1, side)]
    return out


# ----------------------------------------------------------------- regions

def _scan(events, op) -> list:
    """Interval endpoints where `op` of the two windings (> 0) changes."""
    events = sorted(events, key=lambda e: e[0])
    win, inside, out, i = [0, 0], False, [], 0
    while i < len(events):
        x = events[i][0]
        while i < len(events) and events[i][0] == x:
            win[events[i][2]] += events[i][1]
            i += 1
        now = _OPS[op](win[0] > 0, win[1] > 0)
        if now != inside:
            out.append(x)
        inside = now
    assert not inside
    return out


def sweep(edges, op) -> list:
    ys = sorted({y for e in edges for y in (e[1], e[2])})
    slabs = []
    for y0, y1 in zip(ys, ys[1:]):
        xs = _scan([(x, w, k) for x, e0, e1, w, k in edges if e0 <= y0 and e1 >= y1], op)
        if not xs:
            continue
        if slabs and slabs[-1][1] == y0 and slabs[-1][2] == xs:
            slabs[-1] = (slabs[-1][0], y1, xs)
        else:
            slabs.append((y0, y1, xs))
    return slabs


def slab_rects(slabs) -> list:
    return [(xs[i], y0, xs[i + 1], y1) for y0, y1, xs in slabs for i in range(0, len(xs), 2)]


def combine(a, b, op) -> list:
    return sweep(rect_edges(slab_rects(a), 0) + rect_edges(slab_rects(b), 1), op)


def union(rects) -> list:
    return sweep(rect_edges(rects), "or")


def fracture(slabs) -> list:
    """Rectangles: each slab interval, extended up while the next slab has it."""
    done, open_ = [], {}
    for y0, y1, xs in slabs:
        nxt = {}
        for i in range(0, len(xs), 2):
            r = open_.pop((xs[i], xs[i + 1]), None)
            if r is None or r[3] != y0:
                if r is not None:
                    done.append(r)
                r = [xs[i], y0, xs[i + 1], y1]
            else:
                r[3] = y1
            nxt[(xs[i], xs[i + 1])] = r
        done += open_.values()
        open_ = nxt
    done += open_.values()
    return sorted((tuple(r) for r in done), key=lambda r: (r[1], r[0]))


def offset(slabs, d) -> list:
    """Grow (d > 0) or shrink (d < 0) with square corners, as Magic grow/shrink."""
    if d == 0 or not slabs:
        return slabs
    if d > 0:
        return union([(l - d, b - d, r + d, t + d) for l, b, r, t in slab_rects(slabs)])
    e = -d
    frame = [(min(s[2][0] for s in slabs) - e - 1, slabs[0][0] - e - 1,
              max(s[2][-1] for s in slabs) + e + 1, slabs[-1][1] + e + 1)]
    outside = combine(union(frame), slabs, "andnot")
    return combine(slabs, offset(outside, e), "andnot")


def area(slabs) -> int:
    return sum((y1 - y0) * sum(xs[i + 1] - xs[i] for i in range(0, len(xs), 2)) for y0, y1, xs in slabs)


def _sgn(v):
    return (v > 0) - (v < 0)


def polygons(slabs) -> list:
    """Rings of the region's boundary, holes assigned (see the module doc)."""
    edges = []  # (x0, y0, x1, y1), interior on the left
    for i, (y0, y1, xs) in enumerate(slabs):
        below = slabs[i - 1][2] if i and slabs[i - 1][1] == y0 else []
        ev = [(x, 1 - 2 * (j % 2), 0) for j, x in enumerate(xs)] + [(x, 1 - 2 * (j % 2), 1) for j, x in enumerate(below)]
        up, down = _scan(ev, "andnot"), _scan([(x, w, 1 - k) for x, w, k in ev], "andnot")
        edges += [(up[j], y0, up[j + 1], y0) for j in range(0, len(up), 2)]
        edges += [(down[j + 1], y0, down[j], y0) for j in range(0, len(down), 2)]
        for j in range(0, len(xs), 2):
            edges += [(xs[j], y1, xs[j], y0), (xs[j + 1], y0, xs[j + 1], y1)]
        if i + 1 == len(slabs) or slabs[i + 1][0] != y1:
            edges += [(xs[j + 1], y1, xs[j], y1) for j in range(0, len(xs), 2)]
    out = {}
    for k, (x0, y0, _, _) in enumerate(edges):
        out.setdefault((x0, y0), []).append(k)
    used, rings = [False] * len(edges), []
    for s in range(len(edges)):
        if used[s]:
            continue
        ring, e = [], s
        while True:
            used[e] = True
            x0, y0, x1, y1 = edges[e]
            d = (_sgn(x1 - x0), _sgn(y1 - y0))
            ring.append((x0, y0, d))
            # Turn left where two continue: corner-touching pieces stay apart.
            e = max(out[(x1, y1)], key=lambda j: d[0] * _sgn(edges[j][3] - edges[j][1]) - d[1] * _sgn(edges[j][2] - edges[j][0]))
            if e == s:
                break
        pts = [(x, y) for k, (x, y, d) in enumerate(ring) if d != ring[k - 1][2]]
        k = min(range(len(pts)), key=lambda k: (pts[k][1], pts[k][0]))
        rings.append(pts[k:] + pts[:k])
    a2 = [sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(r, r[1:] + r[:1])) for r in rings]
    outers = sorted((k for k in range(len(rings)) if a2[k] > 0), key=lambda k: (rings[k][0][1], rings[k][0][0]))
    holes = {k: [] for k in outers}
    for h in sorted((k for k in range(len(rings)) if a2[k] < 0), key=lambda k: (rings[k][0][1], rings[k][0][0])):
        (x0, y0), (xp, yp) = rings[h][0], rings[h][-1]
        assert yp == y0 and xp > x0
        px, py = x0 + xp, 2 * y0 - 1  # doubled: just below the hole's bottom edge
        inside = [k for k in outers if _contains(rings[k], px, py)]
        holes[min(inside, key=lambda k: a2[k])].append(h)
    return [[[list(p) for p in rings[k]]] + [[list(p) for p in rings[h]] for h in holes[k]] for k in outers]


def _contains(ring, px, py):
    """Point (doubled coordinates, never on an edge) inside `ring`."""
    n = 0
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
        if x0 == x1 and 2 * x0 > px and min(y0, y1) * 2 < py < max(y0, y1) * 2:
            n += 1
    return n % 2 == 1


def region(req: str) -> str:
    r = json.loads(req)
    op = r["op"]
    if op not in _REGION_OPS and op != "offset":
        raise ValueError(f"BadRequest: op {op}")
    a = [q for s in r["a"] for q in rects_of(s)]
    b = [q for s in r.get("b", []) for q in rects_of(s)]
    if op == "offset":
        slabs = offset(union(a), _coord(r["d"]))
    else:
        slabs = sweep(rect_edges(a, 0) + rect_edges(b, 1), _REGION_OPS[op])
    out = {"polygons": polygons(slabs), "area": area(slabs)}
    if r.get("fracture", False):
        out["rects"] = [list(q) for q in fracture(slabs)]
    return json.dumps(out)


# ------------------------------------------------------------ connectivity

def _touch(p, q, touch=True):
    if touch:
        return p[0] <= q[2] and q[0] <= p[2] and p[1] <= q[3] and q[1] <= p[3]
    return p[0] < q[2] and q[0] < p[2] and p[1] < q[3] and q[1] < p[3]


def pairs(connects) -> set:
    """Layer pairs that conduct where they touch: `[a, b, via]` = a-via, via-b; `[a, b, null]` = a-b."""
    out = set()
    for a, b, via in connects:
        for u, v in ([(a, b)] if via is None else [(a, via), (via, b)]):
            out |= {(u, v), (v, u)}
    return out


def components(layers, rects, meets, touch=True) -> list:
    """Connected items, each ascending, ordered by their first item."""
    parent = list(range(len(layers)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(len(layers)):
        for j in range(i + 1, len(layers)):
            if layers[i] != layers[j] and (layers[i], layers[j]) not in meets:
                continue
            if any(_touch(p, q, touch) for p in rects[i] for q in rects[j]):
                a, b = find(i), find(j)
                parent[max(a, b)] = min(a, b)
    groups = {}
    for i in range(len(layers)):
        groups.setdefault(find(i), []).append(i)
    return sorted(groups.values(), key=lambda g: g[0])


def connect(req: str) -> str:
    r = json.loads(req)
    shapes = r["shapes"]
    rects = [rects_of(s) for s in shapes]
    gates = set(r.get("gates", []))
    comps = components([s["layer"] for s in shapes], rects, pairs(r.get("connects", [])), r.get("touch", True))
    out, nets = [], {}
    for k, c in enumerate(comps):
        ns = sorted({shapes[i]["net"] for i in c if shapes[i].get("net") is not None})
        out.append({"shapes": [shapes[i]["name"] for i in c], "nets": ns})
        for n in ns:
            nets.setdefault(n, []).append(k)
    return json.dumps({
        "components": out, "nets": nets,
        "shorts": [k for k, c in enumerate(out) if len(c["nets"]) > 1],
        "opens": sorted(n for n, ks in nets.items() if len(ks) > 1),
        "floating": [k for k, c in enumerate(comps) if not out[k]["nets"] and any(shapes[i]["layer"] in gates for i in c)],
    })


# ------------------------------------------------------------------ checks

class _Shapes:
    def __init__(self, rows):
        self.name = [s["name"] for s in rows]
        self.layer = [s["layer"] for s in rows]
        self.net = [s.get("net") for s in rows]
        self.rects = [rects_of(s) for s in rows]
        self.length, self.square = [], []
        for s, rs in zip(rows, self.rects):
            if s["kind"] == "rect":
                l, b, r, t = rs[0]
                self.length.append(max(r - l, t - b))
                self.square.append(int(r - l == t - b and r > l))
            elif s["kind"] == "path":
                p = s["points"]
                self.length.append(sum(abs(x1 - x0) + abs(y1 - y0) for (x0, y0), (x1, y1) in zip(p, p[1:])))
                self.square.append(0)
            else:
                xs, ys = [q[0] for q in s["points"]], [q[1] for q in s["points"]]
                self.length.append(max(max(xs) - min(xs), max(ys) - min(ys)))
                self.square.append(0)

    def sel(self, layer=None, net=None):
        return [i for i in range(len(self.name))
                if (layer is None or self.layer[i] == layer) and (net is None or self.net[i] == net)]


def _result(kind, offenders, measured, status=None, **extra):
    status = status or ("violated" if offenders else "satisfied")
    return {"kind": kind, "status": status, "offenders": offenders, "measured": measured, **extra}


def _worst(offenders):
    return min(o["value"] for o in offenders) if offenders else None


def _amount(c, key, default=None):
    v = c[key] if default is None else c.get(key, default)
    if not 0 <= v <= AMOUNT:
        raise ValueError(f"BadRequest: {key} {v} is outside 0..2^40")
    return v


def _d2(p, q):
    dx = max(0, q[0] - p[2], p[0] - q[2])
    dy = max(0, q[1] - p[3], p[1] - q[3])
    return dx * dx + dy * dy


def _k_spacing(c, S, meets):
    mn, mode = _amount(c, "min"), c.get("between", "nets")
    if mode not in ("nets", "all"):
        raise ValueError(f"BadRequest: between {mode}")
    idx = [i for i in S.sel(layer=c["layer"]) if S.rects[i]]
    offs = []
    for k, i in enumerate(idx):
        for j in idx[k + 1:]:
            d2 = min(_d2(p, q) for p in S.rects[i] for q in S.rects[j])
            ni, nj = S.net[i], S.net[j]
            if mode == "all":
                bad = 0 < d2 < mn * mn
            else:
                apart = ni is not None and nj is not None and ni != nj
                bad = not (ni is not None and ni == nj) and (0 < d2 < mn * mn or (d2 == 0 and apart))
            if bad:
                offs.append({"shapes": [S.name[i], S.name[j]], "value": math.sqrt(d2)})
    return _result("spacing", offs, _worst(offs))


def _k_width(c, S, meets):
    idx = S.sel(layer=c["layer"], net=c.get("net"))
    doubled = {i: [tuple(2 * v for v in q) for q in S.rects[i]] for i in idx}
    R = union([q for i in idx for q in doubled[i]])
    s = _amount(c, "min") - 1  # doubled units: removes widths <= min - 1, keeps widths >= min
    offs = []
    if s > 0:
        for v in fracture(combine(R, offset(offset(R, -s), s), "andnot")):
            names = [S.name[i] for i in idx if any(_touch(v, q, False) for q in doubled[i])]
            offs.append({"shapes": names, "value": min(v[2] - v[0], v[3] - v[1]) / 2})
    return _result("width", offs, _worst(offs))


def _k_enclosure(c, S, meets):
    mn = _amount(c, "min")
    O = union([q for i in S.sel(layer=c["outer"]) for q in S.rects[i]])

    def within(e, si):
        return not combine(offset(si, e), O, "andnot")
    offs = []
    for i in S.sel(layer=c["inner"]):
        si = union(S.rects[i])
        if not si or within(mn, si):
            continue
        lo, hi = -1, mn - 1  # the largest e < min that fits; -1 when the shape leaves `outer`
        while lo < hi:
            mid = (lo + hi + 1) // 2
            lo, hi = (mid, hi) if within(mid, si) else (lo, mid - 1)
        offs.append({"shapes": [S.name[i]], "value": lo})
    return _result("enclosure", offs, _worst(offs))


def _minus(a, g):
    """`a` less `g` (Philis common_node.rs `minus`): up to four rectangles."""
    if a[0] >= g[2] or g[0] >= a[2] or a[1] >= g[3] or g[1] >= a[3]:
        return [a]
    l, r = max(a[0], g[0]), min(a[2], g[2])
    parts = [(a[0], a[1], l, a[3]), (r, a[1], a[2], a[3]), (l, a[1], r, g[1]), (l, g[3], r, a[3])]
    return [p for p in parts if p[2] > p[0] and p[3] > p[1]]


def _k_star(c, S, meets):
    idx = S.sel(net=c["net"])
    if not idx:
        return _result("star_only", [], None, "unknown")
    h = _amount(c, "halo")
    l, b, r, t = (_coord(v) for v in c["root"])
    # A pin is a box [l, b, r, t] (any layer) or a shape name (its pieces).
    groups = [[p if isinstance(p, str) else tuple(_coord(v) for v in p) for p in g] for g in c["groups"]]
    pieces = [(i, p) for i in idx for q in S.rects[i] for p in _minus(q, (l - h, b - h, r + h, t + h))]
    comps = components([S.layer[i] for i, _ in pieces], [[p] for _, p in pieces], meets)
    offs, worst = [], 0
    for comp in comps:
        k = sum(1 for g in groups if any(S.name[pieces[m][0]] == pin if isinstance(pin, str) else _touch(pieces[m][1], pin)
                                         for pin in g for m in comp))
        worst = max(worst, k)
        if k > 1:
            offs.append({"shapes": [S.name[i] for i in sorted({pieces[m][0] for m in comp})], "value": k})
    return _result("star_only", offs, worst)


def _k_signature(c, S, meets):
    sig = {}
    for side in ("a", "b"):
        m = {}
        for i in S.sel(net=c[side]):
            e = m.setdefault(S.layer[i], [0, [], 0])
            e[0] += S.length[i]
            e[1] += S.rects[i]
            e[2] += S.square[i]
        sig[side] = {lay: [v[0], area(union(v[1])), v[2]] for lay, v in m.items()}
    a, b = sig["a"], sig["b"]
    if not a or not b:
        return _result("signature", [], None, "unknown", signatures=sig)
    layers = sorted(set(a) | set(b))
    zero = [0, 0, 0]
    tot = [sum(a.get(lay, zero)[k] + b.get(lay, zero)[k] for lay in layers) for k in range(3)]

    def pct(delta, k):
        return float(200 * delta) / float(tot[k]) if tot[k] else 0.0
    measured = max(pct(sum(abs(a.get(lay, zero)[k] - b.get(lay, zero)[k]) for lay in layers), k) for k in range(3))
    offs = []
    for lay in layers:
        if a.get(lay) != b.get(lay):
            value = max(pct(abs(a.get(lay, zero)[k] - b.get(lay, zero)[k]), k) for k in range(3))
            names = [S.name[i] for i in range(len(S.name)) if S.layer[i] == lay and S.net[i] in (c["a"], c["b"])]
            offs.append({"shapes": names, "value": value})
    status = "satisfied" if measured <= c.get("max_pct", 0) else "violated"
    return _result("signature", offs, measured, status, signatures=sig)


def _spans(refs, layer, horiz, c0, c1, lo, hi, gap, below):
    """The run's stretch shadowed by reference metal on one side (Philis shield.rs)."""
    spans = []
    for lay, (l, b, r, t) in refs:
        s0, s1 = (b, t) if horiz else (l, r)
        g = (c0 - s1 if s1 <= c0 else None) if below else (s0 - c1 if s0 >= c1 else None)
        if lay != layer or g is None or g > gap:
            continue
        a0, a1 = (l, r) if horiz else (b, t)
        a0, a1 = max(a0, lo), min(a1, hi)
        if a0 < a1:
            spans.append((a0, a1))
    merged = []
    for a0, a1 in sorted(spans):
        if merged and a0 <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], a1)
        else:
            merged.append([a0, a1])
    return merged


def _inter_len(p, q):
    i = j = n = 0
    while i < len(p) and j < len(q):
        n += max(0, min(p[i][1], q[j][1]) - max(p[i][0], q[j][0]))
        if p[i][1] < q[j][1]:
            i += 1
        else:
            j += 1
    return n


def _k_shield(c, S, meets):
    gap, runs = _amount(c, "gap"), []
    for i in S.sel(net=c["victim"]):
        for l, b, r, t in S.rects[i]:
            w, h = r - l, t - b
            if min(w, h) > 0 and max(w, h) >= 3 * min(w, h):
                runs.append((S.layer[i], True, b, t, l, r, i) if w > h else (S.layer[i], False, l, r, b, t, i))
    merged = []
    for run in sorted(runs):
        m = merged[-1] if merged else None
        if m and m[:4] == list(run[:4]) and run[4] <= m[5]:
            m[5] = max(m[5], run[5])
            m[6].append(run[6])
        else:
            merged.append(list(run[:6]) + [[run[6]]])
    refs = [(S.layer[i], q) for i in S.sel(net=c["reference"]) for q in S.rects[i]]
    total = covered = 0
    offs = []
    for layer, horiz, c0, c1, lo, hi, ids in merged:
        cov = _inter_len(*(_spans(refs, layer, horiz, c0, c1, lo, hi, gap, below) for below in (True, False)))
        total += hi - lo
        covered += cov
        if cov < hi - lo:
            offs.append({"shapes": [S.name[i] for i in sorted(set(ids))], "value": float(cov) / float(hi - lo)})
    if total == 0:
        return _result("shield_cover", [], None, "unknown")
    status = "satisfied" if covered * 100 >= c.get("min_pct", 100) * total else "violated"
    return _result("shield_cover", offs, float(covered) / float(total), status)


_KERNELS = {"spacing": _k_spacing, "width": _k_width, "enclosure": _k_enclosure,
            "star_only": _k_star, "signature": _k_signature, "shield_cover": _k_shield}


def check(req: str) -> str:
    r = json.loads(req)
    S = _Shapes(r["shapes"])
    meets = pairs(r.get("connects", []))
    results = []
    for c in r["checks"]:
        if c["kind"] not in _KERNELS:
            raise ValueError(f"BadRequest: check kind {c['kind']}")
        results.append(_KERNELS[c["kind"]](c, S, meets))
    return json.dumps({"results": results})
