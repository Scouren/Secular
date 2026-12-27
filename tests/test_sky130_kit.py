"""`rla.sky130` draws with no PDK, no SpiceRack and no LayoutRack on the machine.

    PYTHONPATH=python python3 -m unittest tests.test_sky130_kit -v
"""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CHILD = """
import sys
import rla
from rla import nm
import rla.kit
import rla.sky130 as S
lib = rla.Library(S.SKY130)
c = lib.layout(S.NmosTile(w=1000 * nm, nf=2))
assert sorted(c.bundle) == ["b", "g", "sd"] and len(c.bundle.sd) == 3
lib.layout(S.PrecisionResistorCell(350 * nm, 2000 * nm))
assert S.rule("met1.1") == 140 and S.cut("CONT") == (0, 170, 170)
try:
    S.rule("no.such")
except KeyError as e:
    assert "no.such" in str(e)
else:
    raise AssertionError("an unknown rule answered")
assert "layoutrack" not in sys.modules
"""


class NoKit(unittest.TestCase):
    def test_draws(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"PATH": os.environ.get("PATH", ""), "HOME": home, "PDK_ROOT": home,
                   "PYTHONPATH": os.path.join(ROOT, "python")}
            r = subprocess.run([sys.executable, "-c", CHILD], env=env, cwd=home, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
