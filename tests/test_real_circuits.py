"""Every real SKY130 circuit (`REAL` in examples/*/real.py): its predicates pass on the built layout,
and the DRC and LVS of every tool Schemify's checks plugin can run here meet its `expect`, or say what
the committed record (examples/real/<id>.json, `checks`) says that tool does.

    PDK_ROOT=~/.ciel nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_real_circuits -v'

A tool that does not run skips in the plugin's words, and so does a circuit it gives no verdict on.
"""
from __future__ import annotations

import importlib.util
import json
import os
import runpy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "examples")]
# SPRack: a checkout's python/ is the package itself; its tools/_src.py registers `sprack`.
if (ROOT.parent / "SpiceRack" / "tools" / "_src.py").exists():
    runpy.run_path(str(ROOT.parent / "SpiceRack" / "tools" / "_src.py"))
os.environ.setdefault("PDK_ROOT", os.path.expanduser("~/.ciel"))

import rla  # noqa: E402
from rla.sky130 import PDK_GDS, SKY130  # noqa: E402
from real_common import meets, refusals, sign_off, sky130a  # noqa: E402


def entries():
    for path in sorted(ROOT.glob("examples/*/real.py")):
        spec = importlib.util.spec_from_file_location(f"real_{path.parent.name}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        yield from mod.REAL.items()


REAL = dict(entries())


def record(rid: str) -> dict:
    return json.loads((ROOT / "examples" / "real" / f"{rid}.json").read_text(encoding="utf-8"))


class Predicates(unittest.TestCase):
    def test_every_entry(self):
        self.assertTrue(REAL)
        for rid, r in REAL.items():
            with self.subTest(case=rid):
                self.assertLessEqual({"title", "about", "build", "show", "expect", "predicates"}, set(r))
                try:
                    cell, _, _ = r["build"](rla.Library(SKY130), None)
                except FileNotFoundError:   # a PDK cell (BJT, MOM cap), read from sky130_fd_pr.gds
                    if os.path.isfile(os.path.join(os.environ["PDK_ROOT"], PDK_GDS)):
                        raise
                    self.skipTest("sky130_fd_pr.gds not installed")
                preds = r["predicates"](cell)
                self.assertTrue(preds)
                self.assertEqual([q["name"] for q in preds if not q["passed"]], [], preds)


class SignOff(unittest.TestCase):
    def test_tools(self):
        """A tool that is not there is skipped; one that is there and fails to run is not."""
        for (tool, stage), why in refusals().items():
            with self.subTest(tool=tool, stage=stage):
                self.assertNotRegex(why, r"\bexit")
                if why:
                    self.skipTest(why)

    def test_records(self):
        """Every record was made with the tools and passed: what the catalogue says of them."""
        for rid in REAL:
            with self.subTest(case=rid):
                self.assertTrue(record(rid)["passed"])

    def test_every_entry(self):
        if all(refusals().values()):
            self.skipTest(next(iter(refusals().values())))
        for rid, r in REAL.items():
            cell, ref, pins = r["build"](rla.Library(SKY130), sky130a())
            for (tool, stage), out in sign_off(cell, ref, pins).items():
                with self.subTest(case=rid, tool=tool, stage=stage):
                    if out["said"] is None:
                        self.skipTest(out["why"])
                    if not meets(r["expect"], stage, out["said"]):
                        self.assertEqual(out["said"], record(rid)["checks"].get(tool, {}).get(stage),
                                         f"expected {r['expect'][stage]}; {out}")


if __name__ == "__main__":
    unittest.main()
