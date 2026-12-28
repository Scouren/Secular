"""An rla cell as GDS, and its DRC, LVS, ERC and PEX by Schemify's checks plugin.

    from rla.verify import check, write_gds
    write_gds(cell, "top.gds", "top", pins)
    drc = check(cell, "drc", tool="magic", kit="~/.ciel/sky130A")
    lvs = check(cell, "lvs", tool="klayout", kit="~/.ciel/sky130A", netlist=reference, top="top")
    drc["clean"], drc["by_rule"], lvs["clean"], lvs["mismatches"]

rla has no DRC or LVS runner of its own. The plugin is one file of Schemify (`builtin/checks/src/plugin.py`,
standard library only); it runs KLayout, Magic with Netgen, GPurify, Calibre on a host, or a program of
yours, with the kit's own files, and raises its `Bad` when a tool or its files are missing.

Ports become GDS pins and labels as upstream `layout.rs::to_gds` writes them:
the shape (of an odd one, its largest rectangle) on the layer's pin layer, and its name as text
on the pin and the label layer at that centre (core TEXT records). Magic reads those as
ports. PDK fixed cells kept by `rla.gds` are written as their own structures.
"""
from __future__ import annotations

import functools
import importlib.util
import os
import tempfile

from . import Path, Rect, Shape, Transform, flatten
from .gds import ref_of, write as gds_write


def pins_of(cell) -> dict[str, list[Shape]]:
    """Default pins: the cell's bundle, list entries named `name_i`."""
    out = {}
    for k, v in cell.bundle.items():
        if isinstance(v, Shape):
            out[k] = [v]
        else:
            for i, s in enumerate(v):
                out[f"{k}_{i}"] = [s]
    return out


def _kept(cell, t, srefs: list, structures: dict) -> None:
    """Srefs (top frame) and structures of the cells under `cell` that `rla.gds` keeps verbatim."""
    if getattr(cell, "gds", None):
        srefs.append(ref_of(cell.name, t))
        for s in cell.gds:
            structures.setdefault(s["name"], s)
        return
    for i in cell.insts:
        _kept(i.cell, i.transformation.then(t), srefs, structures)


def _pad(s: Shape) -> Rect:
    """The rectangle of `s` a pin and its label go on: `s` itself, the longest run of a path, or the largest
    piece of a polygon cut at its corners' heights. The middle of a bounding box may be beside the metal."""
    g = s.geom
    if isinstance(g, Rect):
        return g
    if isinstance(g, Path):
        runs = [Path(run, g.width).bbox() for run in zip(g.points, g.points[1:])]
    else:
        runs, edges = [], list(zip(g.points, g.points[1:] + g.points[:1]))
        ys = sorted({y for _, y in g.points})
        for b, t in zip(ys, ys[1:]):
            xs = sorted(x for (x, y0), (_, y1) in edges if min(y0, y1) <= b and t <= max(y0, y1))
            runs += [Rect(l, b, r, t) for l, r in zip(xs[::2], xs[1::2])]
    return max(runs, key=lambda r: (r.r - r.l) * (r.t - r.b))


def write_gds(cell, path: str, top: str, pins: dict[str, list[Shape]]) -> None:
    """The flattened cell as GDS `top`, with `pins` as pin shapes and labels. Cells imported
    with `rla.gds.cell(..., keep=True)` (PDK fixed cells) stay their own structures, placed by sref."""
    tech = cell.tech
    rows, texts = [r for r in flatten(cell) if not r.get("gds_cell")], []
    for name, shapes in pins.items():
        for s in shapes:
            if s.layer not in tech.pins:
                raise ValueError(f"pin {name} is on {s.layer}, which has no pin layer; pin layers: {', '.join(tech.pins)}")
            b = _pad(s)
            rows.append({"name": f"pin.{name}", "layer": f"{s.layer}.pin", "kind": "rect", "box": [b.l, b.b, b.r, b.t]})
            x, y = (b.l + b.r) // 2, (b.b + b.t) // 2
            texts += [{"text": name, "layer": g[0], "datatype": g[1], "x": x, "y": y} for g in tech.pins[s.layer]]
    srefs, structures = [], {}
    _kept(cell, Transform(), srefs, structures)
    with open(path, "wb") as f:
        f.write(gds_write(rows, tech, top, texts=texts, structures=list(structures.values()), srefs=srefs))


@functools.cache
def plugin():
    """Schemify's checks plugin, imported from `$SCHEMIFY_CHECKS` (the path of its `plugin.py`), else from
    the Schemify this checkout is a submodule of, else from a `Schemify` checkout beside this one."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    named = os.environ.get("SCHEMIFY_CHECKS")
    places = [named] if named else [os.path.normpath(os.path.join(root, p, "checks/src/plugin.py"))
                                    for p in ("../..", "../Schemify/builtin")]
    path = next(filter(os.path.isfile, places), None)
    if path is None:
        raise FileNotFoundError(f"no Schemify checks plugin at {' or '.join(places)}: set SCHEMIFY_CHECKS to the "
                                "builtin/checks/src/plugin.py of a github.com/Scouren/Schemify checkout")
    spec = importlib.util.spec_from_file_location("schemify_checks", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(cell, stage: str, *, tool: str, kit: str, netlist=None, deck: str = "", top: str | None = None, pins=None,
          workdir: str | None = None, **args) -> dict:
    """Check `stage` (drc, lvs, erc, pex) of `cell` with `tool`: the plugin's answer (`clean` is True, False
    or None for no verdict, then `why`; docs/plugins/layout-check.md of Schemify), plus `workdir`, which its
    file paths start from. `kit` is the PDK's directory, `deck` a file in place of the kit's own, `netlist`
    the reference: SPICE text or a sprack.Circuit holding `.subckt <top>`. `args` go to the plugin as they
    are: `carried="sky130"` (GPurify's own deck), `host=`, `setup=` (Calibre), `programs=`, `args=`."""
    root = os.path.realpath(workdir or tempfile.mkdtemp(prefix="rla-check-"))
    os.makedirs(root, exist_ok=True)
    top = top or cell.name
    write_gds(cell, os.path.join(root, f"{top}.gds"), top, pins_of(cell) if pins is None else pins)
    kit = os.path.abspath(os.path.expanduser(kit))
    args = {**args, "stage": stage, "tool": tool, "layout": f"{top}.gds", "top": top, "kit_dir": kit,
            "pdk": os.path.basename(kit), "deck": deck and os.path.abspath(deck)}
    if netlist is not None:
        args["netlist"] = f"{top}.spice"
        with open(os.path.join(root, args["netlist"]), "w", encoding="utf-8") as f:
            f.write(netlist if isinstance(netlist, str) else netlist.netlist("ngspice", library=True))
    return {**plugin().check(args, root), "workdir": root}
