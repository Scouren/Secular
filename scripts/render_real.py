"""Build, draw and verify every real SKY130 circuit (the `REAL` tables of
examples/*/sky130.py and examples/*/real.py), into examples/real/<id>.{svg,gds,json}.

The JSON records the entry's `expect`, what Magic DRC and Netgen LVS said
(decks from LayoutRack, reference netlists from SpiceRack), the technique predicates measured on the layout, and
`passed`: the tool results meet `expect` and every predicate passes. Without
the tools, `verified` is false and `passed` null; the predicates are still
measured (they need no tools).

Run: PDK_ROOT=~/.volare nix develop .#check -c sh -c 'PYTHONPATH=python python3 scripts/render_real.py [id ...]'
"""
import importlib.util
import json
import os
import subprocess
import runpy
import sys
import tempfile
import traceback
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "examples"),
                 str(ROOT.parent / "LayoutRack" / "python")]
# SpiceRack: a checkout's python/ is the package itself; its tools/_src.py registers `sprack`.
if (ROOT.parent / "SpiceRack" / "tools" / "_src.py").exists():
    runpy.run_path(str(ROOT.parent / "SpiceRack" / "tools" / "_src.py"))
os.environ.setdefault("PDK_ROOT", os.path.expanduser("~/.volare"))

import rla  # noqa: E402
from rla import verify  # noqa: E402
from rla.sky130 import SKY130  # noqa: E402
from real_common import CLEAN, meets  # noqa: E402

OUT = ROOT / "examples" / "real"


def pdk():
    """(SpiceRack sky130A for the references, LayoutRack sky130A for the decks), or (None, None)."""
    try:
        import layoutrack
        import sprack
        decks = layoutrack.pdk("sky130A")
        decks.deck("lvs", "netgen")
        return sprack.PDK("sky130A"), decks
    except Exception as e:  # noqa: BLE001 - no PDK means drawings without evidence
        print(f"no sky130A (SpiceRack and LayoutRack): {e}", file=sys.stderr)
        return None, None


def tool_version(argv):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=30).stdout.strip().splitlines()[0]
    except Exception:  # noqa: BLE001
        return None


def tables(failed: list):
    """(source path, id, entry) for every REAL entry, examples/*/{sky130,real}.py. A module that
    fails to import is reported, appended to `failed` and skipped."""
    for path in sorted(ROOT.glob("examples/*/sky130.py")) + sorted(ROOT.glob("examples/*/real.py")):
        spec = importlib.util.spec_from_file_location(f"real_{path.parent.name}_{path.stem}", path)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except Exception:  # noqa: BLE001 - one broken example must not stop the others
            print(f"{path.relative_to(ROOT)}: import failed, skipped\n{traceback.format_exc()}", file=sys.stderr)
            failed.append(str(path.relative_to(ROOT)))
            continue
        for rid, r in getattr(mod, "REAL", {}).items():
            yield path, rid, r


def exact(v):
    """JSON for exact values in predicates: a whole Fraction as an int, any other as "p/q"."""
    if isinstance(v, Fraction):
        return int(v) if v.denominator == 1 else str(v)
    raise TypeError(f"{type(v).__name__} is not JSON serializable")


def main(only=()) -> int:
    p, decks = pdk()
    tools = p is not None and verify.available()
    OUT.mkdir(parents=True, exist_ok=True)
    count, failed = 0, []
    for path, rid, r in tables(failed):
        if only and rid not in only:
            continue
        cell, ref, pins = r["build"](rla.Library(SKY130), p)
        ports = {k: v for k, v in cell.bundle.items() if hasattr(v, "bbox")}
        boxes = {k: (v.bbox.l, v.bbox.b, v.bbox.r, v.bbox.t) for k, v in ports.items()}
        (OUT / f"{rid}.svg").write_text(
            rla.svg_sketch(rla.flatten(cell), SKY130, rid, style=SKY130.sketch, pins=boxes), encoding="utf-8")
        verify.write_gds(cell, str(OUT / f"{rid}.gds"), rid, {k: [v] for k, v in ports.items()} if pins is None else pins)
        expect = r.get("expect", CLEAN)
        preds = r["predicates"](cell) if "predicates" in r else []
        rec = {"id": rid, "title": r["title"], "about": r["about"], "show": list(r["show"]),
               "source": str(path.relative_to(ROOT)), "category": path.parent.name, "expect": expect,
               "predicates": preds, "verified": False, "passed": None,
               "date": datetime.now(timezone.utc).strftime("%Y-%m-%d")}
        if tools and ref is not None:
            out = verify.verify(cell, ref, decks, tempfile.mkdtemp(prefix=f"rla-real-{rid}-"), top="top", pins=pins)
            drc = {"count": out["drc"]["count"], "by_rule": out["drc"]["by_rule"]}
            lvs = {"match": out["lvs"]["match"], "final": out["lvs"]["final"], "mismatches": out["lvs"]["mismatches"]}
            rec.update(verified=True, drc=drc, lvs=lvs, passed=meets(expect, drc, lvs) and all(q["passed"] for q in preds),
                       tools={"magic": tool_version(["magic", "--version"]),
                              "netgen": tool_version(["netgen", "-batch", "quit"])})
        (OUT / f"{rid}.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False, default=exact) + "\n", encoding="utf-8")
        count += 1
        print(rid, "DRC", rec.get("drc", {}).get("count"), "LVS", rec.get("lvs", {}).get("match"),
              "predicates", f"{sum(q['passed'] for q in preds)}/{len(preds)}", "passed", rec["passed"])
    print(f"rendered {count} real circuits" + (f"; {len(failed)} modules failed to import: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(set(sys.argv[1:])))
