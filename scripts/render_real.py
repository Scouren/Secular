"""Build, draw and verify every real SKY130 circuit (the `REAL` tables of
examples/*/sky130.py and examples/*/real.py), into examples/real/<id>.{svg,gds,json}.

The JSON records the entry's `expect`, what every tool that Schemify's checks plugin can run here said of
the DRC and the LVS (`checks`, null for no verdict; reference netlists from SPRack), which of those are not
`expect` (`disagrees`), the technique predicates measured on the layout, and `passed`: every predicate passes,
and the first tool with a verdict (Magic and Netgen, when they are there) meets `expect`. Without the tools,
`verified` is false and `passed` null; the predicates are still measured (they need no tools).

Run: PDK_ROOT=~/.ciel nix develop .#check -c sh -c 'PYTHONPATH=python python3 scripts/render_real.py [id ...]'
"""
import importlib.util
import json
import os
import subprocess
import runpy
import sys
import traceback
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "examples")]
# SPRack: a checkout's python/ is the package itself; its tools/_src.py registers `sprack`.
if (ROOT.parent / "SpiceRack" / "tools" / "_src.py").exists():
    runpy.run_path(str(ROOT.parent / "SpiceRack" / "tools" / "_src.py"))
os.environ.setdefault("PDK_ROOT", os.path.expanduser("~/.ciel"))

import rla  # noqa: E402
from rla import verify  # noqa: E402
from rla.sky130 import SKY130  # noqa: E402
from real_common import CLEAN, meets, refusals, sign_off, sky130a  # noqa: E402

OUT = ROOT / "examples" / "real"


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
    p = sky130a()
    for tool, why in refusals().items():
        if why:
            print(*tool, "does not run:", why, file=sys.stderr)
    OUT.mkdir(parents=True, exist_ok=True)
    count, failed = 0, []
    for path, rid, r in tables(failed):
        if only and rid not in only:
            continue
        cell, ref, pins = r["build"](rla.Library(SKY130), p)
        ports = {k: v for k, v in cell.bundle.items() if hasattr(v, "bbox")}
        boxes = {k: (v.bbox.l, v.bbox.b, v.bbox.r, v.bbox.t) for k, v in ports.items()}
        (OUT / f"{rid}.svg").write_text(
            rla.svg_text(rla.flatten(cell), SKY130, rid, pins=boxes), encoding="utf-8")
        verify.write_gds(cell, str(OUT / f"{rid}.gds"), rid, {k: [v] for k, v in ports.items()} if pins is None else pins)
        expect = r.get("expect", CLEAN)
        preds = r["predicates"](cell) if "predicates" in r else []
        rec = {"id": rid, "title": r["title"], "about": r["about"], "show": list(r["show"]),
               "source": str(path.relative_to(ROOT)), "category": path.parent.name, "expect": expect,
               "predicates": preds, "verified": False, "passed": None,
               "date": datetime.now(timezone.utc).strftime("%Y-%m-%d")}
        if ref is not None and not all(refusals().values()):
            checks: dict = {}
            for (tool, stage), out in sign_off(cell, ref, pins).items():
                checks.setdefault(tool, {})[stage] = out["said"]
            verdicts = [(f"{tool} {stage}", stage, said) for tool, c in checks.items() for stage, said in c.items() if said]
            first = {stage: said for _, stage, said in reversed(verdicts)}
            rec.update(verified=True, checks=checks,
                       disagrees=[who for who, stage, said in verdicts if not meets(expect, stage, said)],
                       passed=all(meets(expect, stage, first.get(stage)) for stage in ("drc", "lvs"))
                       and all(q["passed"] for q in preds),
                       tools={"magic": tool_version(["magic", "--version"]), "klayout": tool_version(["klayout", "-v"]),
                              "netgen": tool_version(["netgen", "-batch", "quit"])})
        (OUT / f"{rid}.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False, default=exact) + "\n", encoding="utf-8")
        count += 1
        print(rid, "checks", rec.get("checks"), "predicates", f"{sum(q['passed'] for q in preds)}/{len(preds)}",
              "passed", rec["passed"], flush=True)
    print(f"rendered {count} real circuits" + (f"; {len(failed)} modules failed to import: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(set(sys.argv[1:])))
