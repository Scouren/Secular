"""Every real SKY130 circuit (`REAL` in examples/*/real.py): its predicates
pass on the built layout, and Magic DRC / Netgen LVS meet its `expect`.

    PDK_ROOT=~/.volare nix develop .#check -c sh -c 'PYTHONPATH=python python3 -m unittest tests.test_real_circuits -v'

Without SpiceRack's sky130A or the tools, the sign-off half skips.
"""
from __future__ import annotations

import importlib.util
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "examples"),
                 str(ROOT.parent / "LayoutRack" / "python")]
# SpiceRack: a checkout's python/ is the package itself; its tools/_src.py registers `sprack`.
if (ROOT.parent / "SpiceRack" / "tools" / "_src.py").exists():
    runpy.run_path(str(ROOT.parent / "SpiceRack" / "tools" / "_src.py"))
os.environ.setdefault("PDK_ROOT", os.path.expanduser("~/.volare"))

import rla  # noqa: E402
from rla import verify as V  # noqa: E402
try:
    from rla.sky130 import PDK_GDS, SKY130  # noqa: E402
except ImportError as e:  # no LayoutRack or no sky130A: the message says which
    raise unittest.SkipTest(str(e)) from None
from real_common import meets  # noqa: E402

try:
    import layoutrack  # noqa: E402
    import sprack  # noqa: E402
    PDK = sprack.PDK("sky130A")           # devices and reference netlists
    LAYOUT = layoutrack.pdk("sky130A")    # decks
    LAYOUT.deck("lvs", "netgen")
except Exception as e:  # noqa: BLE001 - any missing piece of the PDK skips the tool half
    PDK, WHY = None, f"sky130A via SpiceRack and LayoutRack unavailable: {e}"
else:
    WHY = "magic and netgen not on PATH (run inside nix develop .#check)"
TOOLS = PDK is not None and V.available()


def entries():
    for path in sorted(ROOT.glob("examples/*/real.py")):
        spec = importlib.util.spec_from_file_location(f"real_{path.parent.name}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        yield from mod.REAL.items()


REAL = dict(entries())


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


@unittest.skipUnless(TOOLS, WHY)
class SignOff(unittest.TestCase):
    def test_every_entry(self):
        for rid, r in REAL.items():
            with self.subTest(case=rid):
                cell, ref, pins = r["build"](rla.Library(SKY130), PDK)
                work = tempfile.mkdtemp(prefix=f"rla-real-{rid}-")
                out = V.verify(cell, ref, LAYOUT, work, top="top", pins=pins)
                self.assertTrue(meets(r["expect"], out["drc"], out["lvs"]),
                                f"{rid}: expected {r['expect']}, DRC {out['drc']['by_rule']}, LVS {out['lvs']} ({work})")


if __name__ == "__main__":
    unittest.main()
