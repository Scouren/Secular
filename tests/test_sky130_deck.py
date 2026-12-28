"""rla.sky130's literals against the kit's own files: the drc and cifoutput sections of `sky130A.tech`
(Magic), the rules only the KLayout deck states, and the GDS pairs of `sky130A.lyp`.

    PYTHONPATH=python python3 -m unittest tests.test_sky130_deck -v

A wrong literal, or a kit revision that moves a value, fails here. The kit is `$PDK_ROOT/sky130A`,
else `~/.ciel/sky130A`; without one the file skips.
"""
from __future__ import annotations

import os
import re
import sys
import unittest
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from rla import sky130 as S  # noqa: E402

TECH = Path(os.environ.get("PDK_ROOT") or Path.home() / ".ciel", "sky130A", "libs.tech")
if not (TECH / "magic" / "sky130A.tech").is_file():
    raise unittest.SkipTest(f"no sky130A at {TECH.parent}")
MAGIC, DRC, LYP = ((TECH / f).read_text(encoding="utf-8", errors="replace").replace("\\\n", " ")
                   for f in ("magic/sky130A.tech", "klayout/drc/sky130A_mr.drc", "klayout/tech/sky130A.lyp"))

# rule id -> [(statement, its numbers in nm)]: `width *li 170 "Local interconnect width < %d (li.1)"`
STATED = defaultdict(list)
for text, rid in re.findall(r'^\s*([a-z0-9]+ [^"\n]*"[^"\n]*)\(([^"\n]*)\)"', MAGIC[MAGIC.index("\ndrc\n"):], re.M):
    STATED[rid].append((text, {int(n) for n in re.findall(r"(?<!\S)\d+(?!\S)", text)}
                        | {round(float(um) * 1000) for um in re.findall(r"([\d.]+)um", text)}))
for rid, um in re.findall(r'"(nwell\.6|urpm\.1a) : [^"\n]*: ([\d.]+)um"', DRC):
    STATED[rid].append(("", {round(float(um) * 1000)}))
UNSTATED = {"nwell.5", "licon.15"}    # in SkyWater's published table only


class Deck(unittest.TestCase):
    def test_rules(self):
        for (rid, where), want in S.RULES.items():
            if rid not in UNSTATED:
                with self.subTest(rule=rid, where=where):
                    got = [n for text, n in STATED[rid] if where in text]
                    self.assertTrue(got, "the deck does not state it")
                    self.assertTrue(any(want in n for n in got), f"{want} is in none of {got}")

    def test_cuts(self):
        got = defaultdict(set)
        for block in re.split(r"^\s*(?:temp)?layer ", MAGIC[:MAGIC.index("\ndrc\n")], flags=re.M)[1:]:
            for sizes in re.findall(r"squares-grid (\d+) (\d+) (\d+)", block):
                got[block.split()[0]].add(tuple(map(int, sizes)))
        self.assertEqual({k: got[k] for k in S.CUTS}, {k: {v} for k, v in S.CUTS.items()})

    def test_layers(self):
        lyp = {name: (int(a), int(b)) for name, a, b in re.findall(r"<name>(\S+) - (\d+)/(\d+)</name>", LYP)}
        kit = {"polyres": "poly.res", "polycut": "poly.cut", "prBoundary": "prBoundary.boundary", "urpm": "urpm",
               "diode": "areaid.diode"}
        for name, pair in S.SKY130.layers.items():
            if name != "rla.keepout" and not name.endswith(".pin"):    # keepout: rla's own annotation
                with self.subTest(layer=name):
                    self.assertEqual(pair, lyp[kit.get(name, f"{name}.drawing")])
        self.assertNotIn(S.SKY130.layers["rla.keepout"], lyp.values())
        for name, pairs in S.SKY130.pins.items():
            with self.subTest(pins=name):
                self.assertEqual(pairs, (lyp[f"{name}.pin"], lyp[f"{name}.label"]))
                self.assertEqual(S.SKY130.layers[f"{name}.pin"], pairs[0])


if __name__ == "__main__":
    unittest.main()
