"""Regenerate the catalogue in examples/EXAMPLES.md from the verified records.

The rows come from examples/real/<id>.json (written by scripts/render_real.py),
so the catalogue only lists what was actually built and checked. Everything
outside the catalogue markers is hand-written and left alone.

Run: python3 scripts/examples_index.py          (writes)
     python3 scripts/examples_index.py --check  (exit 1 if out of date)
"""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "examples" / "EXAMPLES.md"
BEGIN, END = "<!-- catalogue:begin -->", "<!-- catalogue:end -->"

NAMES = {  # category directory -> heading, in reading order
    "matching": "Matching", "transistors": "Transistors", "capacitors": "Capacitors",
    "resistors": "Resistors", "isolation": "Isolation and substrate", "esd": "ESD protection",
    "reliability": "Reliability (EM)", "routing": "Routing", "vias": "Vias and contacts",
    "placement": "Placement", "integration": "Integrated blocks", "rf": "RF structures",
    "geometry": "Geometry", "manufacturing": "Manufacturing rules", "counterexamples": "Counterexamples",
    "inverter": "Upstream examples",
}


def outcome(r: dict) -> str:
    """What the tools are expected to say, and whether they did."""
    exp = r.get("expect", {"drc": "clean", "lvs": "match"})
    drc = "DRC clean" if exp.get("drc") == "clean" else "fails DRC " + ", ".join(exp["drc"].get("fails", []))
    lvs = "LVS match" if exp.get("lvs") == "match" else "LVS mismatch"
    negatives = sum(1 for p in r.get("predicates", []) if p.get("expected") is False)
    neg = f"; {negatives} expected-negative check{'s' if negatives != 1 else ''}" if negatives else ""
    status = {True: "", False: " — **FAILED**", None: " — not verified"}[r.get("passed")]
    return f"{drc}, {lvs}{neg}{status}"


def disagreements(recs: list[dict]) -> list[str]:
    """A table of what each tool says that is not `expect`: how often, and the DRC rules it names."""
    out = ["### Where the tools disagree", "", "| Tool and check | Verdicts | Other than expected | The rules it marks |",
           "|---|---|---|---|"]
    for tool, stage in {(t, s): 0 for r in recs for t, c in r.get("checks", {}).items() for s in c}:
        who = f"{tool} {stage}"
        said = [(who in r["disagrees"], r["checks"][tool][stage]) for r in recs if r.get("checks", {}).get(tool, {}).get(stage)]
        rules = Counter(i for other, v in said if other and isinstance(v, dict) for i in v["fails"])
        out.append(f"| {who} | {len(said)} | {sum(other for other, _ in said)} | "
                   + ", ".join(f"{rule} ({n})" for rule, n in sorted(rules.items(), key=lambda x: (-x[1], x[0]))) + " |")
    return [*out, ""]


def catalogue() -> str:
    recs = [json.loads(p.read_text()) for p in sorted((ROOT / "examples" / "real").glob("*.json"))]
    by_cat: dict[str, list] = {}
    for r in recs:
        by_cat.setdefault(r["source"].split("/")[1], []).append(r)
    order = [c for c in NAMES if c in by_cat] + sorted(set(by_cat) - set(NAMES))
    out = [f"{len(recs)} examples, {sum(r.get('passed') is True for r in recs)} passing. "
           "Columns: `id` (record `examples/real/<id>.json`, drawing `<id>.svg`, layout `<id>.gds`), "
           "what it shows, and what the tools must report.", ""]
    out += disagreements(recs)
    for cat in order:
        rs = sorted(by_cat[cat], key=lambda r: r["id"])
        src = rs[0]["source"]
        out += [f"### {NAMES.get(cat, cat)} ({len(rs)}) — `{src}`", "",
                "| id | Shows | Expected outcome |", "|---|---|---|"]
        out += [f"| `{r['id']}` | {r['title']} | {outcome(r)} |" for r in rs]
        out.append("")
    return "\n".join(out)


def main() -> int:
    text = DOC.read_text()
    head, rest = text.split(BEGIN, 1)
    _, tail = rest.split(END, 1)
    new = f"{head}{BEGIN}\n{catalogue()}\n{END}{tail}"
    if "--check" in sys.argv:
        if new != text:
            print("examples/EXAMPLES.md catalogue is out of date: run python3 scripts/examples_index.py")
            return 1
        return 0
    DOC.write_text(new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
