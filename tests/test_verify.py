"""`rla.verify`: what `check` asks of Schemify's checks plugin, with a stand-in that answers its own request.

    PYTHONPATH=python python3 -m unittest tests.test_verify -v
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

import rla  # noqa: E402
from rla import gds, um, verify  # noqa: E402
from rla.sky130 import SKY130  # noqa: E402


class Check(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rla-verify-")
        stub = os.path.join(self.dir, "plugin.py")
        Path(stub).write_text("def check(args, root):\n    return {**args, 'root': root}\n")
        env = mock.patch.dict(os.environ, SCHEMIFY_CHECKS=stub)
        env.start()
        verify.plugin.cache_clear()
        self.addCleanup(verify.plugin.cache_clear)
        self.addCleanup(env.stop)
        self.cell = rla.Cell("pad", SKY130)
        self.cell.bundle = rla.Bundle(A=self.cell.rect("a", 1 * um, 1 * um, layer="met1"))

    def test_request(self):
        out = verify.check(self.cell, "lvs", tool="calibre", kit="kits/sky130A", netlist=".subckt pad A\n.ends\n",
                           deck="lvs.svrf", workdir=self.dir, host="eda1", setup="/eda/cal.csh")
        self.assertEqual(out["workdir"], out["root"])
        self.assertEqual({k: out[k] for k in ("stage", "tool", "top", "pdk", "host", "setup")},
                         dict(stage="lvs", tool="calibre", top="pad", pdk="sky130A", host="eda1", setup="/eda/cal.csh"))
        self.assertEqual((out["kit_dir"], out["deck"]), (os.path.abspath("kits/sky130A"), os.path.abspath("lvs.svrf")))
        self.assertEqual(Path(out["root"], out["netlist"]).read_text(), ".subckt pad A\n.ends\n")
        layout = gds.cell(gds.read(os.path.join(out["root"], out["layout"]), top="pad"), "pad", SKY130)
        self.assertEqual({(s.layer, s.bbox) for s in layout.shapes},
                         {(layer, rla.Rect(0, 0, 1000, 1000)) for layer in ("met1", "met1.pin")})
        self.assertEqual({t["text"] for t in layout.texts}, {"A"})

    def test_label_on_the_metal(self):
        """A U: the middle of its bounding box is the gap."""
        u = rla.Shape("met1", rla.Polygon([(0, 0), (3000, 0), (3000, 3000), (2600, 3000), (2600, 400), (400, 400),
                                           (400, 3000), (0, 3000)]))
        path = os.path.join(self.dir, "u.gds")
        verify.write_gds(self.cell, path, "u", {"U": [u], "P": [rla.Shape("met1", rla.Path([(0, 0), (900, 0), (900, 200)], 100))]})
        texts = {t["text"]: (t["x"], t["y"]) for t in gds.cell(gds.read(path, top="u"), "u", SKY130).texts}
        self.assertEqual(texts, {"U": (1500, 200), "P": (450, 0)})

    def test_no_plugin(self):
        with mock.patch.dict(os.environ, SCHEMIFY_CHECKS=os.path.join(self.dir, "none.py")):
            verify.plugin.cache_clear()
            with self.assertRaisesRegex(FileNotFoundError, "none.py: set SCHEMIFY_CHECKS"):
                verify.check(self.cell, "drc", tool="magic", kit="sky130A")


if __name__ == "__main__":
    unittest.main()
