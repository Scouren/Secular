"""Differential test: the native `rla._core` against its spec `rla._ref`.

Every case runs through both; outputs must parse to the same JSON (gds: the
same bytes) and coded errors (`ValueError("Code: message")`) must carry the
same message. Fixed fixtures first, then ~500 seeded random cases per
function.

Run: nix develop -c zig build py && python3 -m unittest tests.test_core_diff -v
"""
import json
import random
import re
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

try:
    from rla import _core  # noqa: E402
except ImportError as e:  # the package __init__ imports _core too
    if "_core" not in str(e):
        raise
    raise unittest.SkipTest(f"rla._core is not built; run `nix develop -c zig build py` ({e})")
from rla import _ref  # noqa: E402

CASES = 500
ORIENTS = ["R0", "R90", "R180", "R270", "MX", "MY", "MXR90", "MYR90"]


def outcome(fn, *args):
    """("ok", value) or ("err", message) for a ValueError; other exceptions propagate."""
    try:
        return ("ok", fn(*args))
    except ValueError as e:
        return ("err", str(e))


def code(msg):
    m = re.match(r"([A-Za-z]+): ", msg)
    return m.group(1) if m else msg


class Diff(unittest.TestCase):
    def same(self, name, req, *, as_json=True, h=None):
        args = (req,) if h is None else (h[0], req)
        ref = outcome(getattr(_ref, name), *args)
        args = (req,) if h is None else (h[1], req)
        got = outcome(getattr(_core, name), *args)
        self.assertEqual(ref[0], got[0], f"{name}({req!r}): ref {ref!r}, core {got!r}")
        if ref[0] == "err":
            self.assertEqual(code(ref[1]), code(got[1]), req)
            self.assertEqual(ref[1], got[1], req)
        elif ref[1] is None:
            self.assertIsNone(got[1], req)
        elif as_json:
            self.assertEqual(json.loads(ref[1]), json.loads(got[1]), req)
        else:
            self.assertEqual(ref[1], got[1], req)
        return ref


# ------------------------------------------------------------------ solve

def row(i, kind, terms, const, rid=None):
    return {"id": rid or f"r{i}", "kind": kind, "terms": terms, "const": const}


SOLVE_FIXTURES = [
    {"vars": [], "rows": []},
    {"vars": ["a", "b", "c"], "rows": [row(0, "eq", [[1, 1], [0, -1]], -5), row(1, "eq", [[2, 1], [1, -1]], -7),
                                       row(2, "ge", [[0, 1]], -3)]},
    {"vars": ["m", "a"], "rows": [row(0, "eq", [[0, 2], [1, -1]], -1)]},                       # off_grid
    {"vars": ["a", "b", "c"], "rows": [row(0, "ge", [[2, 1]], 0), row(1, "ge", [[1, 1], [0, -1]], -1),
                                       row(2, "ge", [[0, 1], [1, -1]], -1)]},                  # positive cycle
    {"vars": ["a", "b"], "rows": [row(0, "ge", [[0, -1]], -5)]},                               # upper bound
    {"vars": ["a", "b"], "rows": [row(0, "ge", [[0, 1], [1, 2]], 0)]},                         # unsupported
    {"vars": ["a", "b", "c"], "rows": [row(0, "ge", [[0, 1], [1, 1], [2, 1]], 0)]},            # 3 terms: unpack
    {"vars": ["a"], "rows": [row(0, "eq", [[3, 1]], 0)]},                                      # BadRow var
    {"vars": ["a"], "rows": [row(0, "le", [[0, 1]], 0)]},                                      # BadRow kind
    {"vars": ["a"], "rows": [row(0, "eq", [[0, 1]], 1), row(1, "eq", [[0, 1]], 2)]},           # eq infeasible
    {"vars": ["a"], "rows": [row(0, "ge", [[0, 1], [0, -1]], -1)]},                            # zero sum, infeasible
    {"vars": ["a", "b"], "rows": [row(0, "eq", [[0, 0]], 0), row(1, "ge", [[1, 1]], 4)]},     # zero coef: free
    {"vars": ["a", "b"], "rows": [row(0, "eq", [[0, 2], [1, -2]], -3)]},                       # half-DBU difference
    {"vars": ["a", "b", "c"], "rows": [row(0, "eq", [[0, 1], [1, 1], [2, -2]], 0, "sym"),
                                       row(1, "ge", [[1, 1], [0, -1]], -200, "gap")]},
    {"vars": ["a", "b"], "rows": [row(0, "ge", [[0, 3]], -7), row(1, "ge", [[1, -2]], 7)]},    # ceil / floor
]


def random_solve(rng):
    n = rng.randint(0, 6)
    rows = []
    for i in range(rng.randint(0, 8)):
        roll = rng.random()
        rid = f"r{rng.randint(0, 9)}" if rng.random() < 0.15 else f"r{i}"
        if n and roll < 0.02:
            rows.append(row(i, "eq", [[rng.choice([-1, n, n + 3]), 1]], 0, rid))            # BadRow var
            continue
        if roll < 0.04:
            rows.append(row(i, rng.choice(["le", "EQ", 3]), [], 0, rid))                    # BadRow kind
            continue
        if n == 0:
            rows.append(row(i, rng.choice(["eq", "ge"]), [], rng.randint(-2, 2), rid))
            continue
        kind = "eq" if rng.random() < 0.4 else "ge"
        shape = rng.random()
        k = rng.choice([1, 1, 1, 2, 3])
        if shape < 0.3:
            terms = [[rng.randrange(n), rng.choice([k, -k])]]
        elif shape < 0.75 and n >= 2:
            a, b = rng.sample(range(n), 2)
            terms = [[a, k], [b, -k]]
        elif shape < 0.92:
            terms = [[rng.randrange(n), rng.randint(-3, 3)] for _ in range(rng.randint(1, 3))]
        else:
            terms = []
        rows.append(row(i, kind, terms, rng.randint(-12, 12), rid))
    return {"vars": [f"v{j}" for j in range(n)], "rows": rows}


class Solve(Diff):
    def test_fixtures(self):
        for req in SOLVE_FIXTURES:
            self.same("solve", json.dumps(req))

    def test_random(self):
        rng = random.Random(20261128)
        statuses = {}
        for _ in range(CASES):
            ref = self.same("solve", json.dumps(random_solve(rng)))
            key = json.loads(ref[1])["status"] if ref[0] == "ok" else code(ref[1])
            statuses[key] = statuses.get(key, 0) + 1
        # The generator must reach every outcome, or the comparison proves little.
        for want in ("satisfied", "infeasible", "unsupported", "off_grid", "BadRow"):
            self.assertIn(want, statuses, statuses)

    def test_overflow_is_an_error(self):
        req = {"vars": ["a"], "rows": [row(0, "eq", [[0, 1]], 10 ** 40)]}
        got = outcome(_core.solve, json.dumps(req))
        self.assertEqual(("err", "Overflow"), (got[0], code(got[1])))


# ---------------------------------------------------------------- flatten

def rect(name, box, **extra):
    return {"name": name, "kind": "rect", "box": box, **extra}


FLATTEN_FIXTURES = [
    {"top": "T", "cells": {"T": {}}},
    {"top": "T", "cells": {"T": {"insts": [{"name": "u", "cell": "U", "orient": "R90", "dx": 10, "dy": 0}]},
                           "U": {"shapes": [rect("r", [0, 0, 2, 1], layer="m1", net="vdd", label=None,
                                                 template={"w": 2, "f": 0.5}, orient="R0")]}}},
    {"top": "A", "cells": {"A": {"insts": [{"name": "a", "cell": "A", "orient": "R0", "dx": 0, "dy": 0}]}}},
    {"top": "B", "cells": {}},
    {"top": "T", "cells": {"T": {"insts": [{"name": "x", "cell": "nope", "orient": "MX", "dx": 1, "dy": 2}]}}},
    {"top": "T", "cells": {"T": {"shapes": [
        {"name": "p", "kind": "poly", "points": [[0, 0], [3, 0], [0, 4]], "layer": "m2", "box": "kept"},
        {"name": "w", "kind": "path", "points": [[0, 0], [5, 5]], "width": 3, "net": None, "points_note": 1},
        rect("q", [5, 5, -1, -1], extra=[1, "two", 3.25, True]),
    ]}}},
]


def random_shape(rng, name):
    extra = {}
    for key in rng.sample(["layer", "net", "label", "template", "orient", "terminal", "w"], rng.randint(0, 4)):
        extra[key] = rng.choice(["met1", 7, None, 2.5, True, {"k": [1, 2]}, "λ-µ", -3])
    kind = rng.choice(["rect", "rect", "poly", "path"])
    if kind == "rect":
        return rect(name, [rng.randint(-50, 50) for _ in range(4)], **extra)
    pts = [[rng.randint(-50, 50), rng.randint(-50, 50)] for _ in range(rng.randint(1, 5))]
    s = {"name": name, "kind": kind, "points": pts, **extra}
    if kind == "path":
        s["width"] = rng.randint(1, 9)
    return s


def random_flatten(rng):
    k = rng.randint(1, 5)
    names = [f"C{i}" for i in range(k)]
    cells = {}
    for i, name in enumerate(names):
        cell = {}
        if rng.random() < 0.8:
            cell["shapes"] = [random_shape(rng, f"s{j}") for j in range(rng.randint(0, 3))]
        insts = []
        for j in range(rng.randint(0, 3) if i < k - 1 else 0):
            target = rng.choice(names[i + 1:])
            roll = rng.random()
            if roll < 0.03:
                target = "missing"                                     # UnknownCell
            elif roll < 0.05:
                target = names[rng.randint(0, i)]                      # a cycle: TooDeep
            insts.append({"name": f"i{j}", "cell": target, "orient": rng.choice(ORIENTS),
                          "dx": rng.randint(-100, 100), "dy": rng.randint(-100, 100)})
        if insts or rng.random() < 0.5:
            cell["insts"] = insts
        cells[name] = cell
    return {"top": names[0], "cells": cells}


class Flatten(Diff):
    def test_fixtures(self):
        for req in FLATTEN_FIXTURES:
            self.same("flatten", json.dumps(req))

    def test_extra_keys_survive(self):
        req = FLATTEN_FIXTURES[1]
        shape = json.loads(_core.flatten(json.dumps(req)))["shapes"][0]
        self.assertEqual(shape["net"], "vdd")
        self.assertEqual(shape["template"], {"w": 2, "f": 0.5})
        self.assertIsNone(shape["label"])

    def test_random(self):
        rng = random.Random(1128)
        seen = set()
        for _ in range(CASES):
            ref = self.same("flatten", json.dumps(random_flatten(rng)))
            seen.add("ok" if ref[0] == "ok" else code(ref[1]))
        self.assertEqual({"ok", "TooDeep", "UnknownCell"}, seen)


# -------------------------------------------------------------------- gds

GDS_UNITS = [0.001, 1e-9, 1, 0.5, 1e-6, 2.5e-10, 0, -0.001, 123456.789, 1e-3 / 3]


def random_gds(rng):
    shapes = []
    for _ in range(rng.randint(0, 6)):
        kind = rng.choice(["rect", "poly", "path", "boundary"])
        layer = [rng.randint(0, 255), rng.randint(0, 63)]
        if kind == "rect":
            shapes.append({"kind": kind, "gds": layer, "box": [rng.randint(-10 ** 6, 10 ** 6) for _ in range(4)]})
            continue
        pts = [[rng.randint(-10 ** 6, 10 ** 6), rng.randint(-10 ** 6, 10 ** 6)] for _ in range(rng.randint(1, 6))]
        if kind != "path" and rng.random() < 0.5:
            pts.append(list(pts[0]))
        s = {"kind": kind, "gds": layer, "points": pts}
        if kind == "path":
            s["width"] = rng.randint(1, 1000)
        shapes.append(s)
    word = "".join(rng.choice("abcdefgXYZ_0123") for _ in range(rng.randint(1, 12)))
    unit = rng.choice(GDS_UNITS + [rng.uniform(1e-12, 1e3)])
    return {"lib": word, "cell": word[::-1] + "c" * rng.randint(0, 1),
            "user_per_dbu": unit, "meters_per_dbu": rng.choice(GDS_UNITS), "shapes": shapes}


class Gds(Diff):
    def test_fixtures(self):
        base = {"lib": "L", "cell": "TOP", "user_per_dbu": 0.001, "meters_per_dbu": 1e-9}
        for shapes in ([], [{"kind": "rect", "gds": [1, 0], "box": [0, 0, 2, 1]}],
                       [{"kind": "poly", "gds": [5, 2], "points": [[0, 0], [1, 0], [0, 1], [0, 0]]}],
                       [{"kind": "path", "gds": [66, 20], "width": 14, "points": [[0, 0], [100, 0], [100, 50]]}]):
            self.same("gds", json.dumps({**base, "shapes": shapes}), as_json=False)

    def test_real8(self):
        for v in GDS_UNITS + [1e-300, 7.0, 15.999999, 16.0, 1 / 16, 2.0 ** -60]:
            req = {"lib": "L", "cell": "C", "user_per_dbu": v, "meters_per_dbu": 1e-9, "shapes": []}
            self.same("gds", json.dumps(req), as_json=False)

    def test_random(self):
        rng = random.Random(28)
        for _ in range(CASES):
            self.same("gds", json.dumps(random_gds(rng)), as_json=False)


def random_structure(rng, name, names):
    pts = lambda k: [[rng.randint(-10 ** 6, 10 ** 6), rng.randint(-10 ** 6, 10 ** 6)] for _ in range(k)]
    lay = lambda: {"layer": rng.randint(0, 255), "datatype": rng.randint(0, 63)}

    def ref(aref):
        r = {"cell": rng.choice(names or ["missing"]), "mirror": rng.random() < 0.3, "angle": rng.choice([0.0, 0.0, 90.0, 180.0, 270.0, 45.5]),
             "mag": rng.choice([1.0, 1.0, 1.0, 2.0, 0.5])}
        if aref:
            r.update(cols=rng.randint(1, 5), rows=rng.randint(1, 5), points=pts(3))
        else:
            x, y = pts(1)[0]
            r.update(x=x, y=y)
        return r
    word = lambda: "".join(rng.choice("abcXYZ_01 ") for _ in range(rng.randint(1, 9)))

    def path(kind):  # extensions are written for type 4 only
        ext = [rng.randint(-50, 50), rng.randint(-50, 50)] if kind == 4 and rng.random() < 0.5 else [0, 0]
        return {**lay(), "pathtype": kind, "width": rng.randint(0, 500), "ext": ext, "points": pts(rng.randint(1, 4))}
    return {"name": name,
            "boundaries": [{**lay(), "points": pts(rng.randint(1, 6))} for _ in range(rng.randint(0, 3))],
            "paths": [path(rng.choice([0, 2, 4, 4, 1])) for _ in range(rng.randint(0, 2))],
            "texts": [{"text": word(), **lay(), "x": rng.randint(-999, 999), "y": rng.randint(-999, 999)}
                      for _ in range(rng.randint(0, 2))],
            "srefs": [ref(False) for _ in range(rng.randint(0, 2))],
            "arefs": [ref(True) for _ in range(rng.randint(0, 1))]}


def random_gds_full(rng):
    """random_gds plus texts, srefs and structures (gds_read's format)."""
    req = random_gds(rng)
    names = [f"s{i}" for i in range(rng.randint(0, 4))]
    req["structures"] = [random_structure(rng, n, names + ["missing"] * (rng.random() < 0.2)) for n in names]
    if names:
        req["srefs"] = random_structure(rng, "t", names)["srefs"]
    req["texts"] = random_structure(rng, "t", names)["texts"]
    return req


PDK_GDS = Path.home() / ".volare/sky130A/libs.ref/sky130_fd_pr/gds/sky130_fd_pr.gds"


class GdsWrite(Diff):
    """The writer's texts, srefs and structures; inputs without them are `Gds` above."""

    def test_random(self):
        rng = random.Random(29)
        for _ in range(CASES):
            req = random_gds_full(rng)
            req["structures"] = [s for s in req["structures"] if all(p["pathtype"] != 1 for p in s["paths"])]
            self.same("gds", json.dumps(req), as_json=False)

    def test_texts_only_append(self):
        """A stream with texts is the stream without them plus the TEXT elements before ENDSTR."""
        base = {"lib": "L", "cell": "TOP", "user_per_dbu": 0.001, "meters_per_dbu": 1e-9,
                "shapes": [{"kind": "rect", "gds": [68, 20], "box": [0, 0, 400, 400]}]}
        plain = _core.gds(json.dumps(base))
        texts = [{"text": "vdd", "layer": 68, "datatype": 5, "x": 200, "y": 200}]
        labelled = _core.gds(json.dumps({**base, "texts": texts}))
        self.assertEqual(labelled[:len(plain) - 8], plain[:-8])
        self.assertEqual(labelled[-8:], plain[-8:])  # ENDSTR, ENDLIB


class GdsRead(Diff):
    def read(self, data: bytes, top=None):
        req = json.dumps({"top": top})
        ref, got = outcome(_ref.gds_read, data, req), outcome(_core.gds_read, data, req)
        self.assertEqual(ref[0], got[0], f"{top}: ref {str(ref)[:300]}, core {str(got)[:300]}")
        if ref[0] == "err":
            self.assertEqual(ref[1], got[1])
        else:
            self.assertEqual(json.loads(ref[1]), json.loads(got[1]))
        return ref

    def test_round_trip(self):
        """gds_read(gds(req)) gives back what gds wrote, through both cores."""
        rng = random.Random(30)
        seen = set()
        for _ in range(CASES):
            req = random_gds_full(rng)
            data = _ref.gds(json.dumps(req))
            top = rng.choice([None, req["cell"], "nope"] + [s["name"] for s in req["structures"]])
            ref = self.read(data, top)
            seen.add("ok" if ref[0] == "ok" else code(ref[1]))
            if ref[0] == "ok" and top is None:
                back = {s["name"]: s for s in json.loads(ref[1])["structures"]}
                for s in req["structures"]:
                    self.assertEqual(back[s["name"]], s)
        self.assertEqual({"ok", "Unsupported", "UnknownCell"}, seen)

    def test_corrupt(self):
        """Truncated and bit-flipped streams fail with the same message in both."""
        rng = random.Random(31)
        seen = set()
        for _ in range(CASES):
            data = bytearray(_ref.gds(json.dumps(random_gds_full(rng))))
            if rng.random() < 0.3:
                data = data[:rng.randrange(len(data))]
            else:
                for _ in range(rng.randint(1, 3)):
                    data[rng.randrange(len(data))] = rng.randrange(256)
            ref = self.read(bytes(data), None)
            seen.add("ok" if ref[0] == "ok" else code(ref[1]))
        self.assertLessEqual({"ok", "BadGds", "Unsupported"}, seen)

    def test_fixtures(self):
        def stream(*recs):
            return b"".join(struct.pack(">HH", len(d) + 4, t) + d for t, d in recs)
        head = [(0x0002, b"\x02\x58"), (0x0206, b"LB"), (0x0305, bytes(16))]
        box = [(0x2D00, b""), (0x0D02, b"\0\1"), (0x2E02, b"\0\0"), (0x1003, bytes(8)), (0x1100, b"")]
        node = [(0x1500, b""), (0x0D02, b"\0\1"), (0x2A02, b"\0\0"), (0x1003, bytes(8)), (0x1100, b"")]
        sref = [(0x0A00, b""), (0x1206, b"A\0"), (0x1A01, b"\0\x02"), (0x1003, bytes(8)), (0x1100, b"")]
        st = lambda name, *els: [(0x0502, bytes(24)), (0x0606, name)] + [r for e in els for r in e] + [(0x0700, b"")]
        cases = [b"", stream(*head), stream(*head, (0x0400, b"")) + b"\0" * 100,
                 stream(*head, *st(b"A", box), *st(b"B"), (0x0400, b"")),
                 stream(*head, *st(b"A", node), (0x0400, b"")), stream(*head, *st(b"A", sref), (0x0400, b"")),
                 stream(*head, *st(b"A"), *st(b"A"), (0x0400, b"")), stream(*head, (0x1406, b"x\0"), (0x0400, b"")),
                 stream(*head, *st(b"\xc3\xa9"), (0x0400, b"")), stream(*head, (0x0D02, b"\0\1"), (0x0400, b"")),
                 stream(*head, *st(b"A", [(0x0800, b""), (0x0D02, b"\0\1"), (0x1100, b"")]), (0x0400, b""))]
        for data in cases:
            for top in (None, "A", "B"):
                self.read(data, top)

    @unittest.skipUnless(PDK_GDS.is_file(), "sky130A not installed")
    def test_pdk(self):
        """The PDK's own library: NODE elements refuse the whole of it; cells without them read."""
        data = PDK_GDS.read_bytes()
        self.assertEqual(code(self.read(data)[1]), "Unsupported")
        for top in ("sky130_fd_pr__rf_pnp_05v5_W3p40L3p40", "sky130_fd_pr__cap_vpp_04p4x04p6_m1m2m3_shieldl1"):
            self.assertEqual(self.read(data, top)[0], "ok")


# --------------------------------------------------------------- registry

class Registry(Diff):
    def test_fixtures(self):
        h = (_ref.registry_new(), _core.registry_new())
        key = {"block": "Inv", "view": "layout", "schema": "sky130"}
        self.assertIsNone(self.same("register", json.dumps({**key, "impl": "inv", "version": 3}), h=h)[1])
        self.same("resolve", json.dumps(key), h=h)
        self.same("register", json.dumps({**key, "impl": "other", "version": 1}), h=h)       # Duplicate
        self.same("resolve", json.dumps({**key, "schema": "ihpé\U0001F600"}), h=h)      # Missing
        self.same("register", json.dumps({**key, "view": "sch", "impl": {"fn": "x"}, "version": 2.9}), h=h)
        self.same("resolve", json.dumps({**key, "view": "sch"}), h=h)
        for stale in (-1, 10 ** 30):
            self.assertEqual(outcome(_ref.resolve, stale, json.dumps(key)),
                             outcome(_core.resolve, stale, json.dumps(key)))
        _ref.registry_free(h[0])
        _core.registry_free(h[1])
        self.assertEqual(code(outcome(_ref.registry_free, h[0])[1]), code(outcome(_core.registry_free, h[1])[1]))
        self.assertEqual(code(outcome(_ref.resolve, h[0], json.dumps(key))[1]),
                         code(outcome(_core.resolve, h[1], json.dumps(key))[1]))

    def test_random(self):
        rng = random.Random(5)
        live = [(_ref.registry_new(), _core.registry_new())]
        freed = []
        pool = ["a", "b", "c"]
        for _ in range(CASES):
            roll = rng.random()
            if roll < 0.05:
                live.append((_ref.registry_new(), _core.registry_new()))
                continue
            if roll < 0.08 and len(live) > 1:
                h = live.pop(rng.randrange(len(live)))
                self.assertEqual(outcome(_ref.registry_free, h[0]), outcome(_core.registry_free, h[1]))
                freed.append(h)
                continue
            if roll < 0.11 and freed:
                h = rng.choice(freed)
                req = json.dumps({"block": "a", "view": "a", "schema": "a"})
                self.assertEqual(code(outcome(_ref.resolve, h[0], req)[1]), "StaleHandle")
                self.assertEqual(code(outcome(_core.resolve, h[1], req)[1]), "StaleHandle")
                continue
            h = rng.choice(live)
            key = {"block": rng.choice(pool), "view": rng.choice(pool), "schema": rng.choice(pool)}
            if roll < 0.5:
                req = {**key, "impl": rng.choice(["f", "g", "h\"q"]), "version": rng.randint(0, 9)}
                self.same("register", json.dumps(req), h=h)
            else:
                self.same("resolve", json.dumps(key), h=h)


if __name__ == "__main__":
    unittest.main()
