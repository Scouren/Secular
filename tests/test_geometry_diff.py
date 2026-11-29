"""Differential test: native `region`, `connect`, `check` against `rla._ref`.

Same harness as test_core_diff.py: outputs must parse to the same JSON and
coded errors must carry the same message. Fixed fixtures first, then seeded
random cases per entry (rect soups, polygons taken from earlier outputs,
paths, layer stacks, every kernel).

Run: nix develop -c zig build py && python3 -m unittest tests.test_geometry_diff -v
"""
import json
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_core_diff import Diff  # noqa: E402  (skips the module when _core is not built)
from rla import _ref  # noqa: E402

CASES = 300
OPS = ["union", "intersection", "difference", "xor", "offset"]
LAYERS = ["m1", "m2", "v1", "poly"]
CONNECTS = [["m1", "m2", "v1"], ["poly", "m1", None]]


def rect(name, l, b, w, h, layer="m1", net=None):
    return {"name": name, "kind": "rect", "layer": layer, "net": net, "box": [l, b, l + w, b + h]}


def soup(rng, n, span=60, size=25, prefix="s"):
    return [rect(f"{prefix}{i}", rng.randrange(-span, span), rng.randrange(-span, span),
                 rng.randrange(0, size), rng.randrange(0, size)) for i in range(n)]


def path(rng, name, layer="m1", net=None):
    x, y, pts = rng.randrange(-40, 40), rng.randrange(-40, 40), []
    pts.append([x, y])
    for _ in range(rng.randrange(0, 4)):
        if rng.random() < 0.5:
            x += rng.randrange(-30, 30)
        else:
            y += rng.randrange(-30, 30)
        pts.append([x, y])
    return {"name": name, "kind": "path", "layer": layer, "net": net, "points": pts, "width": 2 * rng.randrange(1, 6)}


def polygons_from(rng, prefix="p"):
    """Hole-free rings of a random union, as polygon rows (closed or not)."""
    out = json.loads(_ref.region(json.dumps({"op": "union", "a": soup(rng, rng.randrange(1, 5))})))
    rows = []
    for k, poly in enumerate(out["polygons"]):
        ring = poly[0] if rng.random() < 0.5 else list(reversed(poly[0]))
        if rng.random() < 0.3:
            ring = ring + [ring[0]]
        rows.append({"name": f"{prefix}{k}", "kind": "polygon", "layer": "m1", "points": ring})
    return rows


def mixed(rng, prefix):
    rows = soup(rng, rng.randrange(0, 6), prefix=prefix)
    rows += [path(rng, f"{prefix}w{i}") for i in range(rng.randrange(0, 3))]
    rows += polygons_from(rng, prefix + "p") if rng.random() < 0.5 else []
    return rows


REGION_FIXTURES = [
    {"op": "union", "a": []},
    {"op": "union", "a": [rect("a", 0, 0, 10, 10), rect("b", 5, 0, 10, 10)]},
    {"op": "union", "a": [rect("a", 0, 0, 1, 1), rect("b", 1, 1, 1, 1)]},                    # corner touch
    {"op": "difference", "a": [rect("o", 0, 0, 30, 30)], "b": [rect("h", 10, 10, 10, 10)], "fracture": True},
    {"op": "union", "a": [rect("o", 0, 0, 30, 30)], "b": [rect("h", 10, 10, 10, 10)]},
    {"op": "difference", "a": [rect("o", 0, 0, 50, 50), rect("i", 20, 20, 10, 10)],
     "b": [rect("h", 10, 10, 30, 30)], "fracture": True},                                       # island in a hole
    {"op": "offset", "a": [rect("a", 0, 0, 100, 40), rect("b", 0, 0, 40, 100)], "d": 10, "fracture": True},
    {"op": "offset", "a": [rect("a", 0, 0, 100, 40), rect("b", 0, 0, 40, 100)], "d": -15},
    {"op": "offset", "a": [rect("a", 0, 0, 10, 10)], "d": -5},
    {"op": "xor", "a": [rect("a", 0, 0, 10, 10)], "b": [rect("b", 5, 5, 10, 10)]},
    {"op": "union", "a": [{"name": "p", "kind": "polygon", "points": [[0, 0], [10, 10], [10, 0]]}]},
    {"op": "union", "a": [{"name": "w", "kind": "path", "points": [[0, 0], [5, 5]], "width": 2}]},
    {"op": "union", "a": [{"name": "w", "kind": "path", "points": [[0, 0], [5, 0]], "width": 3}]},
    {"op": "union", "a": [rect("big", 0, 0, 1 << 62, 1)]},
    {"op": "smash", "a": []},
]


def connect_case(rng):
    shapes = []
    for i in range(rng.randrange(0, 14)):
        layer = rng.choice(LAYERS)
        net = rng.choice([None, None, "A", "B", "C"])
        if rng.random() < 0.2:
            shapes.append(path(rng, f"w{i}", layer, net))
        else:
            s = rect(f"r{i}", rng.randrange(-50, 50), rng.randrange(-50, 50), rng.randrange(0, 30),
                     rng.randrange(0, 30), layer, net)
            shapes.append(s)
    req = {"shapes": shapes, "connects": rng.sample(CONNECTS, rng.randrange(0, 3)),
           "gates": ["poly"] if rng.random() < 0.7 else []}
    if rng.random() < 0.3:
        req["touch"] = False
    return req


CONNECT_FIXTURES = [
    {"shapes": []},
    {"shapes": [rect("a", 0, 0, 10, 10, net="A"), rect("b", 10, 0, 10, 10, net="B")]},            # edge touch: short
    {"shapes": [rect("a", 0, 0, 10, 10, net="A"), rect("b", 10, 0, 10, 10, net="B")], "touch": False},
    {"shapes": [rect("a", 0, 0, 10, 10, net="A"), rect("b", 20, 0, 10, 10, net="A")]},            # open
    {"shapes": [rect("g", 0, 0, 10, 10, "poly"), rect("m", 0, 0, 10, 10, "m1", "A")]},             # no connect: floats
    {"shapes": [rect("g", 0, 0, 10, 10, "poly"), rect("m", 0, 0, 10, 10, "m1", "A")], "gates": ["poly"],
     "connects": [["poly", "m1", None]]},
]


def check_case(rng):
    shapes = [dict(s, net=rng.choice([None, "A", "B", "S", "G"])) for s in mixed(rng, "x")]
    for s in shapes:
        s["layer"] = rng.choice(["m1", "m1", "m2", "v1"])
    for i in range(rng.randrange(0, 4)):  # shield-friendly long runs
        y = rng.randrange(-40, 40)
        shapes.append(rect(f"run{i}", rng.randrange(-60, 0), y, rng.randrange(30, 90), rng.randrange(2, 8),
                           "m1", rng.choice(["S", "G"])))
    kinds = [
        lambda: {"kind": "spacing", "layer": "m1", "min": rng.randrange(0, 20), "between": rng.choice(["nets", "all"])},
        lambda: {"kind": "width", "layer": rng.choice(["m1", "m2"]), "min": rng.randrange(0, 12),
                 "net": rng.choice([None, "A"])},
        lambda: {"kind": "enclosure", "outer": "m1", "inner": rng.choice(["v1", "m2"]), "min": rng.randrange(0, 8)},
        lambda: {"kind": "star_only", "net": rng.choice(["A", "B", "Z"]),
                 "root": [rng.randrange(-20, 20), rng.randrange(-20, 20), rng.randrange(20, 40), rng.randrange(20, 40)],
                 "halo": rng.randrange(0, 10),
                 "groups": [[[rng.randrange(-60, 60), rng.randrange(-60, 60)] * 2 for _ in range(2)]
                            + [s["name"] for s in shapes if rng.random() < 0.1] for _ in range(rng.randrange(0, 4))]},
        lambda: {"kind": "signature", "a": rng.choice(["A", "B"]), "b": rng.choice(["B", "S", "Z"]),
                 "max_pct": rng.choice([0, 5, 12.5])},
        lambda: {"kind": "shield_cover", "victim": rng.choice(["S", "A"]), "reference": "G",
                 "gap": rng.randrange(0, 30), "min_pct": rng.choice([50, 100])},
    ]
    return {"shapes": shapes, "connects": CONNECTS, "checks": [rng.choice(kinds)() for _ in range(rng.randrange(1, 4))]}


CHECK_FIXTURES = [
    {"shapes": [], "checks": [{"kind": "star_only", "net": "A", "root": [0, 0, 0, 0], "halo": 0, "groups": []},
                              {"kind": "signature", "a": "A", "b": "B"},
                              {"kind": "shield_cover", "victim": "A", "reference": "B", "gap": 1}]},
    {"shapes": [rect("w", 0, 0, 100, 3)], "checks": [{"kind": "width", "layer": "m1", "min": 4},
                                                     {"kind": "width", "layer": "m1", "min": 3}]},
    {"shapes": [rect("o", 0, 0, 10, 10), rect("v", 2, 2, 3, 3, "v1")],
     "checks": [{"kind": "enclosure", "outer": "m1", "inner": "v1", "min": 3}]},
    {"shapes": [rect("a", 0, 0, 10, 10)], "checks": [{"kind": "spacing", "layer": "m1", "min": -1}]},
    {"shapes": [rect("a", 0, 0, 10, 10)], "checks": [{"kind": "spacing", "layer": "m1", "min": 1, "between": "x"}]},
    {"shapes": [rect("a", 0, 0, 10, 10)], "checks": [{"kind": "lvs"}]},
]


class GeometryDiff(Diff):
    def test_region_fixtures(self):
        for req in REGION_FIXTURES:
            self.same("region", json.dumps(req))

    def test_region_random(self):
        rng = random.Random(5)
        for _ in range(CASES):
            req = {"op": rng.choice(OPS), "a": mixed(rng, "a"), "b": mixed(rng, "b"),
                   "d": rng.randrange(-15, 16), "fracture": rng.random() < 0.5}
            self.same("region", json.dumps(req))

    def test_connect_fixtures(self):
        for req in CONNECT_FIXTURES:
            self.same("connect", json.dumps(req))

    def test_connect_random(self):
        rng = random.Random(6)
        for _ in range(CASES):
            self.same("connect", json.dumps(connect_case(rng)))

    def test_check_fixtures(self):
        for req in CHECK_FIXTURES:
            self.same("check", json.dumps(req))

    def test_check_random(self):
        rng = random.Random(7)
        for _ in range(CASES):
            self.same("check", json.dumps(check_case(rng)))


if __name__ == "__main__":
    unittest.main()
