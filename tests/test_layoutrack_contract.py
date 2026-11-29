"""Consumer-side contract: what rla takes from LayoutRack (../LayoutRack) for SKY130.

    PYTHONPATH=python python3 -m unittest tests.test_layoutrack_contract -v
    PDK_ROOT=~/.volare nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_layoutrack_contract -v'

rla keeps no PDK tables: `rla.sky130.rule` asks the role query `rla.sky130.QUERIES`
names, `cut` asks `cut_array`, and the layers are `Pdk.layer`'s. This file pins
what the generators get as literals (VALUES, CUTS, LAYERS, PINS), so a LayoutRack
or PDK change that moves a value fails here, loudly, and not as a shifted layout.
A new `rule(...)` lookup in rla/sky130.py with no QUERIES row fails
`test_every_lookup_is_mapped`; one with no VALUES row fails `test_values`.

A known LayoutRack gap is an `expectedFailure`: when LayoutRack closes it the run
reports an "unexpected success", and rla's workaround for it can go.
"""
from __future__ import annotations

import ast
import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from functools import cache

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LAYOUTRACK = os.path.join(ROOT, "..", "LayoutRack", "python")
sys.path[:0] = [os.path.join(ROOT, "python"), LAYOUTRACK, HERE]
VOLARE = os.path.expanduser("~/.volare")

from rla import Library, Rect, Shape, nm, um  # noqa: E402

try:
    from rla import sky130 as S  # noqa: E402
except ImportError as e:  # no LayoutRack or no sky130A: the message says which
    raise unittest.SkipTest(str(e)) from None
import layoutrack as lr  # noqa: E402
from layoutrack import runs  # noqa: E402

PDK, Q = S.PDK, S.PDK.query()
TOOLS = all(shutil.which(t) for t in ("magic", "netgen"))
TECH_SHA1 = "5cecece06be4a20a6dfa8af54de7c94dfaed32dc"   # sky130A.tech of open_pdks fa87f8f4 (test.yaml OPEN_PDKS)

# (rule id, where) -> nm (nm² for an area): what the generators are built from.
VALUES = {
    ("licon.1", ""): 170, ("licon.2", ""): 170, ("licon.11", "nfet,nfetlvt"): 55, ("licon.8", ""): 50,
    ("poly.8", "allfetsstd"): 130, ("diff/tap.8", ""): 180, ("diff/tap.2", "allfetsstd"): 420,
    ("poly.1a", ""): 150, ("li.1", ""): 170, ("met1.2", ""): 140, ("licon.5b", ""): 60,
    ("licon.9 + psdm.5a", ""): 235, ("li.5", ""): 80, ("licon.7", ""): 120, ("diff/tap.4", ""): 290,
    ("poly.6", ""): 300, ("diff/tap.10", ""): 180, ("nwell.1", ""): 840, ("licon.1b + 2 * li.5", ""): 350,
    ("licon.1c + li.5", ""): 2160, ("licon.8a", ""): 80, ("poly.2", ""): 210, ("capm.3", ""): 140,
    ("capm.4 - via3.4", ""): 80, ("capm.1", ""): 1000, ("licon.5a", "ndic"): 40, ("licon.5c", "ndic"): 60,
    ("li.6", "allli,*obsli,coreli"): 56100, ("licon.10", "nsc"): 250, ("licon.14", ""): 190,
    ("diff/tap.9", "*ndiff"): 340, ("dnwell.2", ""): 3000, ("diff/tap.3", ""): 270,
    ("var.1", ""): 180, ("var.2", ""): 1000,
    # no Magic statement: the KLayout deck ("klayout") or SkyWater's published table ("documented")
    ("urpm.1a", ""): 1270, ("varac.5", ""): 150, ("nwell.5", ""): 400, ("nwell.6", ""): 1030, ("licon.15", ""): 100,
    # ViaStack's _LEVELS and _METAL
    ("met1.4", ""): 30, ("met1.5", ""): 60, ("via.5a - via.4a", ""): 30, ("met2.5 - met2.4", ""): 30,
    ("via2.4a - via2.4", ""): 45, ("met3.4", ""): 25, ("li.6", ""): 56100, ("met1.1", ""): 140,
    ("met1.6", ""): 83000, ("met2.1", ""): 140, ("met2.6", ""): 67600, ("met3.1", ""): 300, ("met3.6", ""): 240000,
}
CUTS = {"CONT": (0, 170, 170), "MCON": (0, 170, 190), "VIA1": (55, 150, 170), "VIA2": (40, 200, 200),
        "VIA3": (60, 200, 200), "VIA4": (190, 800, 800)}   # (border, size, space)
LAYERS = {
    "dnwell": (64, 18), "nwell": (64, 20), "diff": (65, 20), "tap": (65, 44), "poly": (66, 20), "licon1": (66, 44),
    "li1": (67, 20), "mcon": (67, 44), "met1": (68, 20), "via": (68, 44), "met2": (69, 20), "via2": (69, 44),
    "met3": (70, 20), "via3": (70, 44), "met4": (71, 20), "via4": (71, 44), "met5": (72, 20), "capm": (89, 44),
    "rpm": (86, 20), "nsdm": (93, 44), "psdm": (94, 20), "npc": (95, 20), "prBoundary": (235, 4),
    "rla.keepout": (255, 0), "pwell": (64, 44), "urpm": (79, 20), "polyres": (66, 13), "polycut": (66, 14),
    "pnp": (82, 44), "capacitor": (82, 64), "diode": (81, 23), "lvtn": (125, 44), "hvtp": (78, 44), "hvi": (75, 20),
}
PINS = {"pwell": ((122, 16), (64, 59)), **{k: ((d, 16), (d, 5)) for k, d in
        (("nwell", 64), ("poly", 66), ("li1", 67), ("met1", 68), ("met2", 69), ("met3", 70), ("met4", 71), ("met5", 72))}}
NOT_PDK = {"rla.keepout"}           # rla's own annotation layer (255/0)
RENAMED = {"polycut": "poly.cut"}   # Magic aliases `polycut` to polycont (virtual); GDS 66/14 is lyp poly.cut
# Role -> rla layer drawn for it (the generators' physical layers).
ROLE_LAYERS = {
    "diff": "diff", "tap": "tap", "poly": "poly", "nwell": "nwell", "dnwell": "dnwell", "pwell": "pwell",
    "contact": "licon1", "li": "li1", "via0": "mcon", "metal1": "met1", "via1": "via", "metal2": "met2",
    "via2": "via2", "metal3": "met3", "via3": "via3", "metal4": "met4", "via4": "via4", "metal5": "met5",
    "nimplant": "nsdm", "pimplant": "psdm", "npc": "npc", "hvi": "hvi", "rpm": "rpm", "urpm": "urpm",
    "poly_res": "polyres", "mim_bottom": "met3", "mim_top": "capm", "mim_cut": "via3", "boundary": "prBoundary",
}


@cache
def lines(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read().splitlines()


@cache
def rla_lookups():
    """Every (id, where) rla.sky130 passes to `rule`, and every cif layer to `cut`, read from its source."""
    with open(S.__file__, encoding="utf-8") as f:
        calls = [n for n in ast.walk(ast.parse(f.read())) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
    const = [n for n in calls if n.args and all(isinstance(a, ast.Constant) for a in n.args)]
    rules = {(n.args[0].value, n.args[1].value if len(n.args) > 1 else "") for n in const if n.func.id == "rule"}
    cuts = {n.args[0].value for n in const if n.func.id == "cut"}
    for _, _, cif, _, bot, top in S._LEVELS:
        rules |= {(k, "") for k in (*bot, *top) if k}
        cuts.add(cif)
    rules |= {(k, "") for ids in S._METAL.values() for k in ids}
    return rules, cuts | {"CONT"}   # CONT: the licon array (LICON, LICON_SPACE)


class Pdk(unittest.TestCase):
    def test_discovery(self):
        self.assertEqual(PDK.name, "sky130A")
        default = os.path.join(os.environ.get("PDK_ROOT") or VOLARE, "sky130A")
        self.assertEqual(os.path.realpath(PDK.root), os.path.realpath(default))
        self.assertEqual(PDK.grid_nm, S.SKY130.grid)
        self.assertEqual(PDK.grid_nm, 5)

    def test_decks(self):
        for stage, tool in (("drc", "magic"), ("lvs", "netgen"), ("drc", "klayout")):
            with self.subTest(deck=(stage, tool)):
                self.assertTrue(os.path.isfile(PDK.deck(stage, tool)), PDK.deck(stage, tool))

    def test_rules_source(self):
        """The Magic deck the values were frozen from (VALUES moves with it)."""
        dialect, path, rc = PDK.rules_source
        self.assertEqual(dialect, "magic")
        self.assertEqual(os.path.basename(path), "sky130A.tech")
        self.assertTrue(os.path.samefile(path, PDK.deck("drc", "magic")))
        with open(path, "rb") as f:
            self.assertEqual(hashlib.sha1(f.read()).hexdigest(), TECH_SHA1)


class Rules(unittest.TestCase):
    def test_every_lookup_is_mapped(self):
        rules, cuts = rla_lookups()
        self.assertEqual(rules - S.QUERIES.keys(), set(), "rla.sky130 lookups with no role query")
        self.assertLessEqual(cuts, S.CUT_ROLES.keys())
        self.assertEqual(set(S.QUERIES), set(VALUES), "a role query with no frozen value, or a value with no query")

    def test_values(self):
        for key, want in sorted(VALUES.items()):
            with self.subTest(rule=key, query=S.QUERIES[key]):
                self.assertEqual(S.rule(*key), want)

    def test_provenance(self):
        """Each answer names a check: an id, a real file:line (a URL for a documented row), and
        among the governing check and its candidates a statement of rla's id."""
        for rid, where in sorted(S.QUERIES):
            with self.subTest(rule=rid, where=where):
                a = S.answer(rid, where)
                self.assertTrue(a.rule_id and a.file)
                self.assertIn(a.source_kind, ("primary", "klayout", "lef", "documented"))
                if a.source_kind == "documented":
                    self.assertEqual(a.line, 0)
                else:
                    self.assertTrue(lines(a.file)[a.line - 1].strip(), f"{a.file}:{a.line}")
                self.assertIn(rid, {a.rule_id} | {c.rule_id for c in a.candidates})


class Cuts(unittest.TestCase):
    def test_cut_arrays(self):
        """rla.sky130.cut(cif) == (border, size, space) of cut_array(role), from one squares line."""
        for cif, want in sorted(CUTS.items()):
            with self.subTest(cut=cif, role=S.CUT_ROLES[cif]):
                array = Q.cut_array(S.CUT_ROLES[cif])
                self.assertIsInstance(array, lr.CutArray)
                self.assertEqual(S.cut(cif), want)
                self.assertEqual(len({a.line for a in array[:3]}), 1)
                self.assertTrue(lines(array.size.file)[array.size.line - 1].strip())


class Layers(unittest.TestCase):
    def test_layers(self):
        got = {k: v for k, v in S.SKY130.layers.items() if not k.endswith(".pin")}
        self.assertEqual(got, LAYERS)
        self.assertEqual(list(got), list(LAYERS))   # drawing order
        for name in set(LAYERS) - NOT_PDK:
            with self.subTest(layer=name):
                self.assertTrue(PDK.layer(RENAMED.get(name, name)).source)

    def test_labels(self):
        self.assertEqual(S.SKY130.pins, PINS)
        self.assertEqual({k: v for k, v in S.SKY130.layers.items() if k.endswith(".pin")},
                         {f"{k}.pin": p for k, (p, _) in PINS.items()})

    def test_renamed(self):
        """rla's `polycut` is a Magic alias of the virtual polycont, not GDS 66/14."""
        for name in RENAMED:
            self.assertIsNone(PDK.layer(name).gds)
        for name in NOT_PDK:
            self.assertNotIn(S.SKY130.layers[name], {l.gds for l in PDK.layers.values()})

    def test_roles(self):
        used = {r for _, roles, _ in S.QUERIES.values() for r in roles} | ROLE_LAYERS.keys()
        for role in sorted(used):
            with self.subTest(role=role):
                layer = PDK.layer(PDK.roles[role])
                if role in ROLE_LAYERS:
                    self.assertEqual(layer.gds, S.SKY130.layers[ROLE_LAYERS[role]])


@unittest.skipUnless(TOOLS, "magic and netgen not on PATH (run inside nix develop .#check)")
class Runs(unittest.TestCase):
    """rla.verify's DRC is layoutrack.runs' plan, run and results."""

    @classmethod
    def setUpClass(cls):
        import test_sky130_devices as D   # the SpiceRack PDK and one-device cell rla's sign-off tests use
        if D.PDK is None:
            raise unittest.SkipTest(D.WHY)
        cls.D = D
        from rla import verify as V
        cls.V = V
        cls.lib, cls.blk = Library(S.SKY130), S.NmosTile(w=S.W_MIN * nm)

    def drc(self, name, cell, pins):
        job = self.V.drc_job(cell, PDK, tempfile.mkdtemp(prefix=f"lr-contract-{name}-"), top="top", pins=pins)
        self.assertIsInstance(job.plan, runs.Job)
        self.V.run(job)
        return self.V.results(job)

    def test_clean_tile(self):
        cell, pins = self.D.mos_device(self.blk, self.lib, self.D.PDK.devices[self.blk.device])
        out = self.drc("clean", cell, pins)
        self.assertEqual((out["count"], out["by_rule"], out["markers"]), (0, {}, []))

    def test_narrow_met1(self):
        cell, pins = self.D.mos_device(self.blk, self.lib, self.D.PDK.devices[self.blk.device])
        b = cell.bbox
        cell.draw(Shape("met1", Rect(b.r + 2000, b.b, b.r + 2100, b.b + 2000)))   # 100 nm < met1.1 (140)
        self.assertIn("met1.1", self.drc("narrow", cell, pins)["by_rule"])

    @unittest.expectedFailure
    def test_gap_magic_grid(self):
        """LayoutRack's Magic driver (-rcfile /dev/null) leaves out the PDK rc's `scalegrid 1 2`:
        a clean diode reads with false licon.2 slivers. rla.verify prepends the rc's grid lines
        (`verify._grid`); when this passes unpatched, that workaround can go."""
        work = tempfile.mkdtemp(prefix="lr-contract-grid-")
        gds = os.path.join(work, "top.gds")
        self.V.write_gds(self.lib.layout(S.Diode(1 * um, 2 * um)), gds, "top", {})
        j = runs.job("magic", "drc", PDK.deck("drc", "magic"), layout=gds, top="top", workdir=os.path.join(work, "drc"))
        runs.run(j, timeout=600)
        got = runs.results(j)
        self.assertTrue(got.clean, [(m.rule, m.box) for m in got.markers])


if __name__ == "__main__":
    unittest.main()
