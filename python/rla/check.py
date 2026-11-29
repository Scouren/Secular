"""Rule checks over flat geometry (plan 12 §4) and electrical facts (ADR-7).

    results = check.run(cell, [check.spacing("met1", 140 * nm), check.width("met1", 140 * nm)])
    results[0]["status"]          # "satisfied" | "violated" | "unknown"
    results[0]["offenders"]       # [{"shapes": [names], "value": measured}]

    facts = check.Facts(currents={"VDD": 2e-3}, classes={"VDD": "power"})
    check.em_width(cell, facts, {"met1": 1e-3})    # A per um of width

Builders return plain dicts; `run` sends them, with the rows, to the native
kernels in one call. A rule whose inputs are missing (no current for a net,
no shapes on a net, no wire to shield) reports "unknown", never "satisfied".
`evaluate(kind, args, rows) -> bool` is the hook `rla.Check.holds` calls for
the routing constructors `rla.spacing`, `rla.differential`, `rla.star_only`.
"""
from __future__ import annotations

import dataclasses
import json
import math
from fractions import Fraction as F

from . import _call, _impl, _len
from .connect import SKY130, rows_of

__all__ = ["spacing", "width", "enclosure", "star_only", "signature", "shield_cover", "run", "evaluate",
           "Facts", "em_width_floor", "em_width"]


# ---------------------------------------------------------------- builders

def spacing(layer: str, min, between: str = "nets") -> dict:
    """Pairs on `layer` closer than `min`: between different nets ("nets"), or any two pieces ("all")."""
    return {"kind": "spacing", "layer": layer, "min": _len(min).int(), "between": between}


def width(layer: str, min, net: str | None = None) -> dict:
    """Material of `layer` (of `net`) not covered by any `min` x `min` square inside it."""
    return {"kind": "width", "layer": layer, "min": _len(min).int(), "net": net}


def enclosure(outer: str, inner: str, min) -> dict:
    """Every `inner` shape grown by `min` (square corners) lies inside `outer`."""
    return {"kind": "enclosure", "outer": outer, "inner": inner, "min": _len(min).int()}


def star_only(net: str, root, halo=0, groups=None) -> dict:
    """Branches of `net` meet only within `halo` of `root` (a box [l, b, r, t] or a point).
    `groups`: lists of pins (boxes or shape names); default, one group per drawn object of the net."""
    return {"kind": "star_only", "net": net, "root": _box(root), "halo": _len(halo).int(), "groups": groups}


def signature(a: str, b: str, max_pct=0) -> dict:
    """Nets `a`, `b` have the same per-layer length / area / via count (within `max_pct` percent)."""
    return {"kind": "signature", "a": a, "b": b, "max_pct": max_pct}


def shield_cover(victim: str, reference: str, gap, min_pct: int = 100) -> dict:
    """`victim`'s wire runs flanked on both sides by `reference` within `gap`, for `min_pct` percent."""
    return {"kind": "shield_cover", "victim": victim, "reference": reference, "gap": _len(gap).int(),
            "min_pct": min_pct}


def run(cell_or_rows, checks, connects=None) -> list[dict]:
    """Every check's result, in order (native)."""
    rows = rows_of(cell_or_rows)
    checks = [_groups(c, rows) if c["kind"] == "star_only" and c.get("groups") is None else c for c in checks]
    req = {"shapes": rows, "connects": SKY130 if connects is None else connects, "checks": checks}
    return json.loads(_call(_impl.check, json.dumps(req)))["results"]


def evaluate(kind: str, args: dict, rows: list[dict]) -> bool:
    """Whether the routing check `kind` (args: plain JSON, DBU) holds on `rows`; unknown is False."""
    if kind == "differential":
        rows, a, b = _route_nets(rows, args["a"], args["b"])
        c = signature(a, b, args.get("max_pct", 0))
    elif kind == "star_only":
        c = {"kind": "star_only", "net": args["net"], "root": _box(args["root"]), "halo": args.get("halo", 0),
             "groups": args.get("groups")}
    elif kind == "spacing":
        c = {"kind": "spacing", "layer": args["layer"], "min": args["min"], "between": args.get("between", "nets")}
    else:
        c = {"kind": kind, **args}
    return run(rows, [c])[0]["status"] == "satisfied"


# ------------------------------------------------------------------- facts

@dataclasses.dataclass(frozen=True)
class Facts:
    """Read-only electrical inputs of one layout (ADR-7): DC current magnitude
    per net (A) and net class ("signal", "power", "clock", ...). Absent = unknown."""
    currents: dict = dataclasses.field(default_factory=dict)
    classes: dict = dataclasses.field(default_factory=dict)

    def current(self, net: str) -> float | None:
        return self.currents.get(net)

    def nets(self, net_class: str) -> list[str]:
        return sorted(n for n, c in self.classes.items() if c == net_class)


def em_width_floor(facts: Facts, limits: dict) -> dict:
    """net -> layer -> least width in DBU, `ceil(I / J_max)`, for every net the
    facts name; None where the net's current is unknown. `limits`: layer -> A per um."""
    nets = sorted(set(facts.currents) | set(facts.classes))
    return {n: {layer: _floor(facts.current(n), j) for layer, j in limits.items()} for n in nets}


def em_width(cell_or_rows, facts: Facts, limits: dict, nets=None) -> list[dict]:
    """The EM width floor per (net, layer) with shapes: a native width check of
    the net's shapes at the floor; "unknown" where the current is unknown."""
    rows = rows_of(cell_or_rows)
    nets = sorted({r["net"] for r in rows if r.get("net")}) if nets is None else nets
    out, todo = [], []
    for net in nets:
        for layer in limits:
            if not any(r.get("net") == net and r["layer"] == layer for r in rows):
                continue
            w = _floor(facts.current(net), limits[layer])
            tag = {"net": net, "layer": layer, "floor": w}
            if w is None:
                out.append({"kind": "em_width", "status": "unknown", "offenders": [], "measured": None, **tag})
            else:
                out.append(tag)
                todo.append((len(out) - 1, {"kind": "width", "layer": layer, "min": w, "net": net}))
    if todo:
        for (k, _), res in zip(todo, run(rows, [c for _, c in todo])):
            out[k] = {**res, "kind": "em_width", **out[k]}
    return out


# ---- private ----

def _floor(current, j) -> int | None:
    """`ceil(I / J)` in DBU (nm) for J in A per um; exact on the decimal values given."""
    return None if current is None else math.ceil(F(repr(current)) / F(repr(j)) * 1000)


def _box(root) -> list[int]:
    if hasattr(root, "_box"):
        return [c.int() for c in root._box()]
    if hasattr(root, "x") and hasattr(root, "y"):
        x, y = root.x.int(), root.y.int()
        return [x, y, x, y]
    v = [int(c) for c in root]
    return v * 2 if len(v) == 2 else v


def _owner(name: str) -> str:
    """The drawn object a shape row belongs to: `r`, `r.1`, `r.v0.3` -> `r`."""
    return name.split(".")[0]


def _groups(c: dict, rows: list[dict]) -> dict:
    groups: dict[str, list[str]] = {}
    for r in rows:
        if r.get("net") == c["net"]:
            groups.setdefault(_owner(r["name"]), []).append(r["name"])
    return {**c, "groups": list(groups.values())}


def _route_nets(rows, a, b):
    """Rows with routes `a`, `b` relabelled as their own nets; plain nets pass through."""
    def mine(r, route):
        return r["name"] == route or r["name"].startswith(route + ".")
    if not any(mine(r, a) or mine(r, b) for r in rows):
        return rows, a, b
    tag_a, tag_b = f"route:{a}", f"route:{b}"
    out = [{**r, "net": tag_a if mine(r, a) else tag_b if mine(r, b) else r.get("net")} for r in rows]
    return out, tag_a, tag_b
