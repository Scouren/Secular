"""Consumer-side contract: how rla will use LayoutRack (../LayoutRack) for SKY130.

    PYTHONPATH=python python3 -m unittest tests.test_layoutrack_contract -v
    PDK_ROOT=~/.volare nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_layoutrack_contract -v'

rla reads its numbers from rules/sky130A.json (`rla.sky130.rule`, `cut`) and its
layers from `SKY130.layers`. Before rla switches to `layoutrack.pdk("sky130A")`,
each of those reads is pinned here against the role query that would replace it,
with rla's values taken at run time from rla.sky130.

A known LayoutRack gap is an `expectedFailure`. When LayoutRack closes it the run
reports an "unexpected success": that lookup can switch, and its entry moves out
of GAPS / LAYER_GAPS. A new `rule(...)` lookup in rla/sky130.py with no QUERIES
row fails `test_every_lookup_is_mapped`.
"""
from __future__ import annotations

import ast
import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from collections import Counter
from functools import cache

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LAYOUTRACK = os.path.join(ROOT, "..", "LayoutRack", "python")
sys.path[:0] = [os.path.join(ROOT, "python"), LAYOUTRACK, HERE]
VOLARE = os.path.expanduser("~/.volare")

from rla import Library, Rect, Shape, nm  # noqa: E402
from rla import sky130 as S  # noqa: E402

try:
    import layoutrack as lr
    from layoutrack import runs
    PDK = lr.pdk("sky130A", root=VOLARE)
except Exception as e:  # noqa: BLE001 - no LayoutRack core or no sky130A: nothing to pin
    lr = PDK = None
    WHY = f"layoutrack / sky130A unavailable: {type(e).__name__}: {e}"
else:
    WHY = ""
    Q = PDK.query()
TOOLS = all(shutil.which(t) for t in ("magic", "netgen"))

RES, NFET = "sky130_fd_pr__res_xhigh_po", "sky130_fd_pr__nfet_01v8"
# (rla rule id, rla `where`) -> (query, roles, keywords). "device.min_w" reads that field
# of `device(...)`. The mapping follows LayoutRack's python/test_pdk.py (RULE_CASES).
QUERIES = {
    ("licon.1", ""): ("width", ("contact",), {}),
    ("licon.2", ""): ("space", ("contact",), {}),
    ("licon.11", "nfet,nfetlvt"): ("space", ("contact", "gate"), {"device": NFET}),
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
    ("licon.1b + 2 * li.5", ""): ("width", ("rpm",), {"device": RES}),
    ("licon.1c + li.5", ""): ("extend", ("rpm", "poly_res"), {"device": RES}),
    ("licon.8a", ""): ("enclose", ("poly", "contact"), {"sides": "one"}),
    ("poly.2", ""): ("space", ("poly",), {}),
    ("capm.3", ""): ("enclose", ("mim_bottom", "mim_top"), {}),
    ("capm.4 - via3.4", ""): ("enclose", ("mim_top", "mim_cut"), {}),
    ("capm.1", ""): ("width", ("mim_top",), {}),
    ("licon.5a", "ndic"): ("enclose", ("ndiff", "contact"), {"device": "diode"}),
    ("licon.5c", "ndic"): ("enclose", ("ndiff", "contact"), {"sides": "one", "device": "diode"}),
    ("li.6", "allli,*obsli,coreli"): ("area", ("li",), {}),
    ("licon.10", "nsc"): ("space", ("contact", "varactor"), {"device": "varactor"}),
    ("licon.14", ""): ("space", ("contact", "diff"), {}),
    ("diff/tap.9", "*ndiff"): ("space", ("ndiff", "nwell"), {}),
    ("dnwell.2", ""): ("width", ("dnwell",), {}),
    ("diff/tap.3", ""): ("space", ("diff",), {}),
    ("var.1", ""): ("device.min_l", ("varactor",), {}),
    ("var.2", ""): ("device.min_w", ("varactor",), {}),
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
# Lookups whose role query does not (yet) give rla's value: one expectedFailure each.
GAPS = {  # each in the shape LayoutRack committed to (layoutrack-b2, 2026-11-29)
    ("licon.5b", ""): "needs derived role `tap_contact` (licon on tap: Magic nsc/psc); then "
                      "space(tap_contact, ndiff) = 60 from sky130A.tech:4322",
    ("poly.6", ""): "space(a, b) must also read edge_rule (Magic edge4way) checks; then "
                    "space(ptap, gate) = 300 from sky130A.tech:4615 (approximated if not a pure spacing)",
    ("licon.5a", "ndic"): "enclose(..., device='diode') must select the diode-contact statement "
                          "(sky130A.tech:4317), not the diffusion one (4312)",
    ("licon.5c", "ndic"): "enclose(..., sides='one', device='diode') must select the diode-contact "
                          "statement (sky130A.tech:4332), not the diffusion one (4327)",
}
# rla constants no Magic deck states. LayoutRack will answer them from the PDK's other files
# (KLayout deck, tech LEF, or its documented rule table: Answer.source_kind); until then, one
# expectedFailure each, asserting rla's value.
MISSING = {
    "URPM_MIN": ("width", ("urpm",), {}),
    "VAR_NWELL": ("enclose", ("nwell", "varactor"), {"device": "varactor"}),
    "NWELL_OUT": ("enclose", ("nwell", "dnwell"), {}),
    "NWELL_IN": ("extend", ("nwell", "dnwell"), {}),   # the n-well ring over the deep n-well, inward
    "NPC_PC": ("enclose", ("npc", "contact"), {}),
    "TAP_GATE": ("space", ("tap_contact", "gate"), {"device": "varactor"}),  # licon.10: nsc to varactor gate, 250
}
CUT_ROLES = {"CONT": "contact", "MCON": "via0", "VIA1": "via1", "VIA2": "via2", "VIA3": "via3", "VIA4": "via4"}

NOT_PDK = {"rla.keepout"}           # rla's own annotation layer (255/0)
RENAMED = {"polycut": "poly.cut"}   # Magic aliases `polycut` to polycont (virtual); GDS 66/14 is lyp poly.cut
LAYER_GAPS = {"outline": "236/0 is in sky130A.tech only as an ignored cifinput layer (line 3891, "
                         "'Various unused layers'), not in sky130A.lyp: LayoutRack has no layer for it"}
# Role -> rla layer drawn for it (the generators' physical layers).
ROLE_LAYERS = {
    "diff": "diff", "tap": "tap", "poly": "poly", "nwell": "nwell", "dnwell": "dnwell", "pwell": "pwell",
    "contact": "licon1", "li": "li1", "via0": "mcon", "metal1": "met1", "via1": "via", "metal2": "met2",
    "via2": "via2", "metal3": "met3", "via3": "via3", "metal4": "met4", "via4": "via4", "metal5": "met5",
    "nimplant": "nsdm", "pimplant": "psdm", "npc": "npc", "hvi": "hvi", "rpm": "rpm", "urpm": "urpm",
    "poly_res": "polyres", "mim_bottom": "met3", "mim_top": "capm", "mim_cut": "via3", "boundary": "prBoundary",
}


def ask(method, roles, kw):
    name, _, field = method.partition(".")
    answer = getattr(Q, name)(*roles, **kw)
    return getattr(answer, field) if field and answer is not None else answer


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


@unittest.skipIf(PDK is None, WHY)
class Pdk(unittest.TestCase):
    def test_discovery(self):
        self.assertEqual(PDK.name, "sky130A")
        self.assertEqual(os.path.realpath(PDK.root), os.path.realpath(os.path.join(VOLARE, "sky130A")))
        default = os.path.join(os.environ.get("PDK_ROOT") or VOLARE, "sky130A")
        self.assertEqual(os.path.realpath(lr.pdk("sky130A").root), os.path.realpath(default))
        self.assertEqual(PDK.grid_nm, S.SKY130.grid)
        self.assertEqual(PDK.grid_nm, 5)

    def test_decks(self):
        for stage, tool in (("drc", "magic"), ("lvs", "netgen"), ("drc", "klayout")):
            with self.subTest(deck=(stage, tool)):
                self.assertTrue(os.path.isfile(PDK.deck(stage, tool)), PDK.deck(stage, tool))

    def test_rules_source_is_rlas_tech_file(self):
        dialect, path, rc = PDK.rules_source
        self.assertEqual(dialect, "magic")
        self.assertEqual(os.path.basename(path), "sky130A.tech")
        self.assertTrue(os.path.samefile(path, PDK.deck("drc", "magic")))
        with open(path, "rb") as f:   # the same revision rules/sky130A.json was generated from
            self.assertEqual(hashlib.sha1(f.read()).hexdigest(), S.RULES["source"]["sha1"])


@unittest.skipIf(PDK is None, WHY)
class Rules(unittest.TestCase):
    def check(self, rid, where):
        method, roles, kw = QUERIES[(rid, where)]
        answer, want = ask(method, roles, kw), S.rule(rid, where)
        self.assertIsNotNone(answer, f"{method}{roles} {kw}: None, rla {rid} = {want}")
        self.assertEqual(answer.nm, want, f"{method}{roles} {kw}: {answer.rule_id} "
                                          f"{answer.file}:{answer.line} = {answer.nm}; rla {rid} = {want}")
        # Provenance: an id, a real file:line, the statement rla's `where` picks as the answer or a
        # candidate, and among the candidates a statement of rla's id.
        self.assertTrue(answer.rule_id)
        if where:
            picked = {st["line"] for st in S.RULES["rules"][rid] if where in ",".join(st["layers"])}
            cites = {answer.line} | {c.line for c in answer.candidates}
            self.assertTrue(picked & cites, f"{rid} where {where!r}: cites {sorted(cites)}, rla {sorted(picked)}")
        self.assertTrue(lines(answer.file)[answer.line - 1].strip(), f"{answer.file}:{answer.line}")
        cited = {s["line"] for s in S.RULES["rules"][rid]}
        self.assertTrue(any(c.rule_id == rid and c.line in cited for c in answer.candidates),
                        (rid, cited, [(c.rule_id, c.line) for c in answer.candidates]))

    def test_every_lookup_is_mapped(self):
        rules, cuts = rla_lookups()
        self.assertEqual(rules - QUERIES.keys(), set(), "rla.sky130 lookups with no role query here")
        self.assertLessEqual(cuts, CUT_ROLES.keys())

    def test_values(self):
        for rid, where in sorted(rla_lookups()[0] - GAPS.keys()):
            with self.subTest(rule=rid, where=where, query=QUERIES[(rid, where)]):
                self.check(rid, where)

    def test_missing_constants_exist(self):
        for const in MISSING:
            self.assertIsInstance(getattr(S, const, None), int, const)


def _gap(key, why):
    @unittest.expectedFailure
    def test(self):
        self.check(*key)
    test.__doc__ = f"{key[0]}: {why}"
    return test


def _missing(const, query):
    @unittest.expectedFailure
    def test(self):
        method, roles, kw = query
        answer = ask(method, roles, kw)
        self.assertIsNotNone(answer, f"{method}{roles} {kw}: None")
        self.assertEqual(answer.nm, getattr(S, const))
        self.assertTrue(answer.rule_id and answer.file)
    test.__doc__ = f"{const}: {query} must answer rla's {const}, citing a PDK file"
    return test


for _const, _query in MISSING.items():
    setattr(Rules, f"test_gap_{_const.lower()}", _missing(_const, _query))


for _key, _why in GAPS.items():
    setattr(Rules, "test_gap_" + "".join(c if c.isalnum() else "_" for c in _key[0]), _gap(_key, _why))


@unittest.skipIf(PDK is None, WHY)
class Cuts(unittest.TestCase):
    def test_cut_arrays(self):
        """rla.sky130.cut(cif) == (border, size, space) of cut_array(role), from the same squares line."""
        for cif in sorted(rla_lookups()[1]):
            with self.subTest(cut=cif, role=CUT_ROLES[cif]):
                array = Q.cut_array(CUT_ROLES[cif])
                self.assertIsInstance(array, lr.CutArray)
                self.assertEqual((array.border.nm, array.size.nm, array.space.nm), S.cut(cif))
                line = next(e["squares"]["line"] for e in S.RULES["cif"][cif] if "squares" in e)
                self.assertEqual({a.line for a in array[:3]}, {line})


@unittest.skipIf(PDK is None, WHY)
class Layers(unittest.TestCase):
    def test_layers(self):
        for name, gds in S.SKY130.layers.items():
            if name in NOT_PDK or name in LAYER_GAPS:
                continue
            with self.subTest(layer=name):
                layer = PDK.layer(RENAMED.get(name, name))
                self.assertEqual(layer.gds, gds, layer.source)

    def test_labels(self):
        for name, (pin, label) in S.SKY130.pins.items():
            with self.subTest(layer=name):
                self.assertEqual(PDK.layer(f"{name}.pin").gds, pin)
                self.assertEqual(PDK.layer(f"{name}.label").gds, label)

    def test_renamed(self):
        """rla's `polycut` is a Magic alias of the virtual polycont, not GDS 66/14."""
        for name in RENAMED:
            self.assertIsNone(PDK.layer(name).gds)
        for name in NOT_PDK:
            self.assertNotIn(S.SKY130.layers[name], {l.gds for l in PDK.layers.values()})

    def test_roles(self):
        used = {r for k, (_, roles, _) in QUERIES.items() if k not in GAPS for r in roles}
        used |= ROLE_LAYERS.keys()
        for role in sorted(used):
            with self.subTest(role=role):
                layer = PDK.layer(PDK.roles[role])
                if role in ROLE_LAYERS:
                    self.assertEqual(layer.gds, S.SKY130.layers[ROLE_LAYERS[role]])


def _layer_gap(name, why):
    @unittest.expectedFailure
    def test(self):
        self.assertEqual(PDK.layer(name).gds, S.SKY130.layers[name])
    test.__doc__ = f"{name}: {why}"
    return test


for _name, _why in LAYER_GAPS.items():
    setattr(Layers, f"test_gap_{_name}", _layer_gap(_name, _why))


@unittest.skipIf(PDK is None, WHY)
@unittest.skipUnless(TOOLS, "magic and netgen not on PATH (run inside nix develop .#check)")
class Runs(unittest.TestCase):
    """Magic DRC through layoutrack.runs on the GDS rla.verify writes, against rla.verify's own DRC."""

    @classmethod
    def setUpClass(cls):
        import test_sky130_devices as D   # the SpiceRack PDK and one-device cell rla's sign-off tests use
        if D.PDK is None:
            raise unittest.SkipTest(D.WHY)
        cls.D = D
        from rla import verify as V
        cls.V = V
        cls.lib, cls.blk = Library(S.SKY130), S.NmosTile(w=S.W_MIN * nm)

    def tile(self):
        """A clean one-finger NmosTile with its p-tap, terminals pinned (test_sky130_devices.mos_device)."""
        return self.D.mos_device(self.blk, self.lib, self.D.PDK.devices[self.blk.device])

    def drc(self, name, cell, pins):
        work = tempfile.mkdtemp(prefix=f"lr-contract-{name}-")
        mine = self.V.drc_job(cell, PDK, work, top="top", pins=pins)   # writes top.gds (verify.write_gds)
        self.V.run(mine)
        rla = self.V.results(mine)
        j = runs.job("magic", "drc", PDK.deck("drc", "magic"), layout=mine.inputs[0], top="top",
                     workdir=os.path.join(work, "layoutrack"))
        runs.run(j, timeout=600)
        got = runs.results(j)
        self.assertIsNotNone(got.clean, got.log)
        found = Counter(m.rule for m in got.markers)
        rla_boxes = {(m["rule"], tuple(m["box"])) for m in rla["markers"]}
        print(f"\n{name}: layoutrack {len(got.markers)} {dict(found)}; rla.verify count {rla['count']} "
              f"({len(rla_boxes)} distinct boxes) {rla['by_rule']}; difference "
              f"{len(got.markers) - len(rla_boxes)} ({work})", file=sys.stderr)
        # LayoutRack checks a flat copy 1 um past the cell; rla.verify checks the hierarchy.
        self.assertGreaterEqual(len(got.markers), len(rla_boxes))
        self.assertGreaterEqual(set(found), set(rla["by_rule"]))
        return got, rla

    def test_clean_tile(self):
        cell, pins = self.tile()
        got, rla = self.drc("clean", cell, pins)
        self.assertEqual(rla["count"], 0, rla["by_rule"])
        self.assertTrue(got.clean, got.markers)
        self.assertEqual(got.markers, ())

    def test_narrow_met1(self):
        cell, pins = self.tile()
        b = cell.bbox
        cell.draw(Shape("met1", Rect(b.r + 2000, b.b, b.r + 2100, b.b + 2000)))   # 100 nm < met1.1 (140)
        got, rla = self.drc("narrow", cell, pins)
        self.assertIn("met1.1", rla["by_rule"])
        self.assertFalse(got.clean)
        self.assertIn("met1.1", {m.rule for m in got.markers})


if __name__ == "__main__":
    unittest.main()
