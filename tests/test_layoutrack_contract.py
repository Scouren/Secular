"""rla.sky130's literals against the PDK's own decks, as LayoutRack (../LayoutRack) reads them.

    PYTHONPATH=python python3 -m unittest tests.test_layoutrack_contract -v
    PDK_ROOT=~/.volare nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_layoutrack_contract -v'

rla needs neither LayoutRack nor a PDK. This file asks LayoutRack the role query of every rule
(`QUERIES`), cut array (`CUT_ROLES`) and layer rla.sky130 holds and compares the answers, so a
wrong literal, or a PDK revision that moves a value, fails here. A new rule in rla.sky130 with no
QUERIES row fails `test_every_lookup_is_mapped`. Skipped without LayoutRack or sky130A.

A known LayoutRack gap is an `expectedFailure`: when LayoutRack closes it the run reports an
"unexpected success", and rla's workaround for it can go.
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

from rla import sky130 as S  # noqa: E402

try:
    import layoutrack as lr
    from layoutrack import runs
    PDK = lr.pdk("sky130A")   # $PDK_ROOT, else ~/.volare
    PDK.rules()               # LayoutRack's compiled core reads the Magic deck here
except (ImportError, OSError) as e:
    raise unittest.SkipTest(f"no LayoutRack, or it has no sky130A here: {e}") from None
Q = PDK.query()
TOOLS = all(shutil.which(t) for t in ("magic", "netgen"))
TECH_SHA1 = "5cecece06be4a20a6dfa8af54de7c94dfaed32dc"   # sky130A.tech of open_pdks fa87f8f4 (test.yaml OPEN_PDKS)

_RES, _NFET = "sky130_fd_pr__res_xhigh_po", "sky130_fd_pr__nfet_01v8"
# (rule id, `where`) -> the role query that answers it: (query method, roles, keywords);
# "device.min_w" reads that field of `device(...)`. Every `rule(...)` the generators make is here.
QUERIES = {
    ("met3.2", ""): ("space", ("metal3",), {}),
    ("met4.2", ""): ("space", ("metal4",), {}),
    ("licon.1", ""): ("width", ("contact",), {}),
    ("licon.2", ""): ("space", ("contact",), {}),
    ("licon.11", "nfet,nfetlvt"): ("space", ("contact", "gate"), {"device": _NFET}),
    ("licon.8", ""): ("enclose", ("poly", "contact"), {}),
    ("poly.8", "allfetsstd"): ("extend", ("poly", "diff"), {"device": "mos"}),
    ("diff/tap.8", ""): ("enclose", ("nwell", "pdiff"), {}),
    ("diff/tap.2", "allfetsstd"): ("width", ("diff",), {"device": "mos"}),
    ("poly.1a", ""): ("width", ("poly",), {}),
    ("li.1", ""): ("width", ("li",), {}),
    ("met1.2", ""): ("space", ("metal1",), {}),
    ("licon.5b", ""): ("space", ("tap_contact", "ndiff"), {}),
    ("licon.9 + psdm.5a", ""): ("space", ("contact", "pdiff"), {}),
    ("li.5", ""): ("enclose", ("li", "contact"), {"sides": "one"}),
    ("licon.7", ""): ("enclose", ("tap", "contact"), {"sides": "one"}),
    ("diff/tap.4", ""): ("extend", ("ptap", "ndiff"), {}),
    ("poly.6", ""): ("space", ("ptap", "gate"), {}),
    ("diff/tap.10", ""): ("enclose", ("nwell", "ntap"), {}),
    ("nwell.1", ""): ("width", ("nwell",), {}),
    ("licon.1b + 2 * li.5", ""): ("width", ("rpm",), {"device": _RES}),
    ("licon.1c + li.5", ""): ("extend", ("rpm", "poly_res"), {"device": _RES}),
    ("licon.8a", ""): ("enclose", ("poly", "contact"), {"sides": "one"}),
    ("poly.2", ""): ("space", ("poly",), {}),
    ("capm.3", ""): ("enclose", ("mim_bottom", "mim_top"), {}),
    ("capm.4 - via3.4", ""): ("enclose", ("mim_top", "mim_cut"), {}),
    ("capm.1", ""): ("width", ("mim_top",), {}),
    ("licon.5a", "ndic"): ("enclose", ("ndiff", "contact"), {"device": "diode"}),
    ("licon.5c", "ndic"): ("enclose", ("ndiff", "contact"), {"sides": "one", "device": "diode"}),
    ("li.6", "allli,*obsli,coreli"): ("area", ("li",), {}),
    ("licon.10", "nsc"): ("space", ("tap_contact", "gate"), {"device": "varactor"}),
    ("licon.14", ""): ("space", ("contact", "diff"), {}),
    ("diff/tap.9", "*ndiff"): ("space", ("ndiff", "nwell"), {}),
    ("dnwell.2", ""): ("width", ("dnwell",), {}),
    ("diff/tap.3", ""): ("space", ("diff",), {}),
    ("var.1", ""): ("device.min_l", ("varactor",), {}),
    ("var.2", ""): ("device.min_w", ("varactor",), {}),
    # No Magic statement: LayoutRack answers from the KLayout deck or SkyWater's published table.
    ("urpm.1a", ""): ("width", ("urpm",), {}),
    ("varac.5", ""): ("enclose", ("nwell", "varactor"), {"device": "varactor"}),
    ("nwell.5", ""): ("enclose", ("nwell", "dnwell"), {}),
    ("nwell.6", ""): ("extend", ("nwell", "dnwell"), {}),
    ("licon.15", ""): ("enclose", ("npc", "poly_contact"), {}),
    # ViaStack's _LEVELS and _METAL
    ("met1.4", ""): ("enclose", ("metal1", "via0"), {}),
    ("met1.5", ""): ("enclose", ("metal1", "via0"), {"sides": "one"}),
    ("via.5a - via.4a", ""): ("enclose", ("metal1", "via1"), {"sides": "one"}),
    ("met2.5 - met2.4", ""): ("enclose", ("metal2", "via1"), {"sides": "one"}),
    ("via2.4a - via2.4", ""): ("enclose", ("metal2", "via2"), {"sides": "one"}),
    ("met3.4", ""): ("enclose", ("metal3", "via2"), {}),
    ("li.6", ""): ("area", ("li",), {}),
    ("met1.1", ""): ("width", ("metal1",), {}),
    ("met1.6", ""): ("area", ("metal1",), {}),
    ("met2.1", ""): ("width", ("metal2",), {}),
    ("met2.6", ""): ("area", ("metal2",), {}),
    ("met3.1", ""): ("width", ("metal3",), {}),
    ("met3.6", ""): ("area", ("metal3",), {}),
}
# Magic cif layer -> LayoutRack cut role (`cut`).
CUT_ROLES = {"CONT": "contact", "MCON": "via0", "VIA1": "via1", "VIA2": "via2", "VIA3": "via3", "VIA4": "via4"}


# Rules with no role query: compared with the deck's own statement.
STATED = {("diff/tap.19", "allnwell"), ("met1.3a", ""), ("met2.2", ""), ("nwell.2a", ""), ("nwell.8", ""), ("mcon.1", "")}


def answer(rid: str, where: str = ""):
    """LayoutRack's `Answer` for rule `rid` (`QUERIES`): `.nm`, `.rule_id`, `.file`, `.line`."""
    method, roles, kw = QUERIES[(rid, where)]
    name, _, part = method.partition(".")
    a = getattr(Q, name)(*roles, **kw)
    a = getattr(a, part) if part and a is not None else a
    if a is None:
        raise KeyError(f"LayoutRack sky130A answers nothing for {rid} ({name}{roles} {kw})")
    return a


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
    rules = {(n.args[0].value, n.args[1].value if len(n.args) > 1 else "") for n in const if n.func.id in ("rule", "_const")}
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
        """The Magic deck the values were frozen from (RULES moves with it)."""
        dialect, path, rc = PDK.rules_source
        self.assertEqual(dialect, "magic")
        self.assertEqual(os.path.basename(path), "sky130A.tech")
        self.assertTrue(os.path.samefile(path, PDK.deck("drc", "magic")))
        with open(path, "rb") as f:
            self.assertEqual(hashlib.sha1(f.read()).hexdigest(), TECH_SHA1)


class Rules(unittest.TestCase):
    def test_every_lookup_is_mapped(self):
        rules, cuts = rla_lookups()
        self.assertEqual(rules - QUERIES.keys(), set(), "rla.sky130 lookups with no role query")
        self.assertLessEqual(cuts, CUT_ROLES.keys())
        self.assertEqual(QUERIES.keys() | STATED, set(S.RULES), "a role query with no rule, or a rule with no query")

    def test_values(self):
        for key, want in sorted(S.RULES.items()):
            with self.subTest(rule=key):
                if key in STATED:
                    got = {c.value for c in PDK.rules().checks if c.id == key[0] and key[1] in ",".join(c.layers)}
                    self.assertEqual(got, {want})
                else:
                    self.assertEqual(answer(*key).nm, want)

    def test_provenance(self):
        """Each answer names a check: an id, a real file:line (a URL for a documented row), and
        among the governing check and its candidates a statement of rla's id."""
        for rid, where in sorted(QUERIES):
            with self.subTest(rule=rid, where=where):
                a = answer(rid, where)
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
        for cif, want in sorted(S.CUTS.items()):
            with self.subTest(cut=cif, role=CUT_ROLES[cif]):
                array = Q.cut_array(CUT_ROLES[cif])
                self.assertIsInstance(array, lr.CutArray)
                self.assertEqual(tuple(a.nm for a in (array.border, array.size, array.space)), want)
                self.assertEqual(len({a.line for a in array[:3]}), 1)
                self.assertTrue(lines(array.size.file)[array.size.line - 1].strip())


class Layers(unittest.TestCase):
    def test_layers(self):
        got = {k: v for k, v in S.SKY130.layers.items() if not k.endswith(".pin")}
        for name in set(got) - NOT_PDK:
            with self.subTest(layer=name):
                layer = PDK.layer(RENAMED.get(name, name))
                self.assertEqual(got[name], layer.gds)
                self.assertTrue(layer.source)

    def test_labels(self):
        for name, pair in S.SKY130.pins.items():
            with self.subTest(layer=name):
                self.assertEqual(pair, (PDK.layer(f"{name}.pin").gds, PDK.layer(f"{name}.label").gds))
        self.assertEqual({k: v for k, v in S.SKY130.layers.items() if k.endswith(".pin")},
                         {f"{k}.pin": p for k, (p, _) in S.SKY130.pins.items()})

    def test_renamed(self):
        """rla's `polycut` is a Magic alias of the virtual polycont, not GDS 66/14."""
        for name in RENAMED:
            self.assertIsNone(PDK.layer(name).gds)
        for name in NOT_PDK:
            self.assertNotIn(S.SKY130.layers[name], {l.gds for l in PDK.layers.values()})

    def test_roles(self):
        used = {r for _, roles, _ in QUERIES.values() for r in roles} | ROLE_LAYERS.keys()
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

    def test_magic_grid(self):
        """LayoutRack's Magic driver replays the PDK rc's `scalegrid`: a clean diode (5 nm
        contact arrays) reads clean, with no false 5 nm slivers."""
        work = tempfile.mkdtemp(prefix="lr-contract-grid-")
        gds = os.path.join(work, "top.gds")
        self.V.write_gds(self.lib.layout(S.Diode(1 * um, 2 * um)), gds, "top", {})
        j = runs.job("magic", "drc", PDK.deck("drc", "magic"), layout=gds, top="top", workdir=os.path.join(work, "drc"))
        runs.run(j, timeout=600)
        got = runs.results(j)
        self.assertTrue(got.clean, [(m.rule, m.box) for m in got.markers])


if __name__ == "__main__":
    unittest.main()
