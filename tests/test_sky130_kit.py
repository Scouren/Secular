"""`rla.sky130` imports on a kit whose LayoutRack answers lack some rules, and still draws MOS.

    PYTHONPATH=python python3 -m unittest tests.test_sky130_kit -v

The kit is ciel's sky130A (`~/.ciel/ciel/sky130/versions/*/sky130A`, or `$SKY130_KIT`). There
LayoutRack answers nothing for urpm.1a, licon.5a/5c (diode) and nwell.6: those constants are
`Missing` until a generator uses them. Runs in a child so its `PDK_ROOT` does not leak; skips
without the kit or LayoutRack (a checkout beside this one).
"""
import glob
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAYOUTRACK = os.path.join(ROOT, "..", "LayoutRack", "python")
KIT = os.environ.get("SKY130_KIT") or next(iter(sorted(glob.glob(os.path.expanduser(
    "~/.ciel/ciel/sky130/versions/*/sky130A")))), "")

CHILD = """
import rla
from rla import nm
import rla.sky130 as S
c = rla.Library(S.SKY130).layout(S.NmosTile(w=1000 * nm, nf=2))
assert sorted(c.bundle) == ["b", "g", "sd"] and len(c.bundle.sd) == 3
missing = sorted(k for k, v in vars(S).items() if isinstance(v, S.Missing))
print(" ".join(missing))
if "URPM_MIN" in missing:
    try:
        rla.Library(S.SKY130).layout(S.PrecisionResistorCell(350 * nm, 2000 * nm))
    except KeyError as e:
        assert "urpm.1a" in str(e), e
    else:
        raise AssertionError("a resistor drew without urpm.1a")
"""


@unittest.skipUnless(os.path.isdir(KIT) and os.path.isdir(LAYOUTRACK), "needs ciel's sky130A and ../LayoutRack")
class CielKit(unittest.TestCase):
    def test_imports_and_draws_nmos(self):
        env = {**os.environ, "PDK_ROOT": os.path.dirname(KIT),
               "PYTHONPATH": os.pathsep.join([os.path.join(ROOT, "python"), LAYOUTRACK])}
        r = subprocess.run([sys.executable, "-c", CHILD], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
