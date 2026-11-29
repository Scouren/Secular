"""Magic DRC and Netgen LVS of an rla cell, as plain jobs: plan, run, parse.

    from rla.verify import verify
    out = verify(cell, reference, lr.pdk("sky130A"))   # reference: a sprack.Circuit holding .subckt <top>
    out["drc"]["count"], out["lvs"]["match"]

Each step is a `Job(tool, stage, argv, cwd, env, inputs, outputs)`: `drc_job` /
`lvs_job` write the GDS into `workdir` and return the job(s); `run(job)` runs one;
`results(job)` reads its outputs. `pdk` is a LayoutRack Pdk (`layoutrack.pdk(name)`).
DRC, extraction and LVS are LayoutRack's own plans (`layoutrack.runs.job`, kept as
`Job.plan`), run and parsed by `layoutrack.runs` (`run`, `results`): Magic with the
PDK's tech file, DRC on a flat copy, Netgen with the PDK's setup. Outputs are listed
report first, log last.

Not yet through LayoutRack: a cell holding PDK cells that Magic must take from the
PDK's own view (`cell.pdk_view`: bipolars, vpp caps, the seal ring), which
`layoutrack.runs` cannot preload, keeps rla's Magic script for DRC and extraction
(its Netgen compare is LayoutRack's); and `antenna_job` / `density_job`, the PDK's
check scripts, which `layoutrack.runs` does not plan. Those jobs' `env` is what
they add to the environment (`PDK_ROOT`, the directory holding `pdk.root`, read
by the Magic rc file).

Ports become GDS pins and labels as upstream `layout.rs::to_gds` writes them:
the shape on the layer's pin layer, and its name as text on the pin and the
label layer at the shape's centre (core TEXT records). Magic reads those as
ports. PDK fixed cells kept by `rla.gds` are written as their own structures.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass

from . import Shape, Transform, flatten
from .gds import ref_of, write as gds_write


@dataclass(frozen=True)
class Job:
    tool: str
    stage: str
    argv: list[str]
    cwd: str
    env: dict[str, str]
    inputs: list[str]
    outputs: list[str]
    plan: object = None     # the `layoutrack.runs.Job` this runs, or None for rla's own script


def _planned(plan, inputs: list[str], outputs: list[str]) -> Job:
    """`plan` (a layoutrack.runs.Job) as a Job: `inputs` / `outputs` in rla's order."""
    if plan.tool == "magic":
        _grid(plan.inputs["script"])
    return Job(plan.tool, plan.stage, list(plan.argv), plan.cwd, plan.env, inputs, outputs, plan)


# The PDK rc's grid setup, which LayoutRack's Magic driver (-rcfile /dev/null) leaves out: without
# it Magic reads sky130's 5 nm GDS on its 10 nm lambda, redefines the grid part-way through the
# read and reports false 5 nm slivers (licon.2, li.5 on a diode or varactor's contact arrays).
# ponytail: patches LayoutRack's written driver; drop when runs.job sets the grid itself.
_RC_GRID = "set scalefac [tech lambda]\nif {[lindex $scalefac 1] < 2} { scalegrid 1 2 }\n"


def _grid(script: str) -> None:
    with open(script, encoding="utf-8") as f:
        text = f.read()
    with open(script, "w", encoding="utf-8") as f:
        f.write(_RC_GRID + text)


def available() -> bool:
    """Both sign-off tools are on PATH."""
    return all(shutil.which(t) for t in ("magic", "netgen"))


# -------------------------------------------------------------------- GDS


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


def write_gds(cell, path: str, top: str, pins: dict[str, list[Shape]]) -> None:
    """The flattened cell as GDS `top`, with `pins` as pin shapes and labels. Cells imported
    with `rla.gds.cell(..., keep=True)` (PDK fixed cells) stay their own structures, placed by sref."""
    tech = cell.tech
    rows, texts = [r for r in flatten(cell) if not r.get("gds_cell")], []
    for name, shapes in pins.items():
        for s in shapes:
            if s.layer not in tech.pins:
                raise ValueError(f"pin {name} is on {s.layer}, which has no pin layer; pin layers: {', '.join(tech.pins)}")
            b = s.bbox
            rows.append({"name": f"pin.{name}", "layer": f"{s.layer}.pin", "kind": "rect", "box": [b.l, b.b, b.r, b.t]})
            x, y = (b.l + b.r) // 2, (b.b + b.t) // 2
            texts += [{"text": name, "layer": g[0], "datatype": g[1], "x": x, "y": y} for g in tech.pins[s.layer]]
    srefs, structures = [], {}
    _kept(cell, Transform(), srefs, structures)
    with open(path, "wb") as f:
        f.write(gds_write(rows, tech, top, texts=texts, structures=list(structures.values()), srefs=srefs))


# ------------------------------------------------------------------- plans


def env(pdk) -> dict[str, str]:
    """What a job adds to the environment: `PDK_ROOT`, the parent of the PDK directory (the rc
    files read `$PDK_ROOT/<name>/...`)."""
    return {"PDK_ROOT": os.path.dirname(pdk.root)}


def _magic(stage: str, pdk, workdir: str, tcl: str, gds: str, outputs: list[str]) -> Job:
    script = os.path.join(workdir, f"{stage}.tcl")
    with open(script, "w", encoding="utf-8") as f:
        f.write(tcl)
    rc = pdk.deck("magic", "rc")
    log = os.path.join(workdir, f"{stage}.log")
    return Job("magic", stage, ["magic", "-dnull", "-noconsole", "-rcfile", rc, script], workdir,
               env(pdk), [gds, script, rc], outputs + [log])


def _prepare(cell, workdir: str, top, pins):
    os.makedirs(workdir, exist_ok=True)
    top = top or cell.name
    gds = os.path.join(workdir, f"{top}.gds")
    write_gds(cell, gds, top, pins_of(cell) if pins is None else pins)
    return top, gds


def _views(cell) -> list[str]:
    """PDK cells under `cell` that Magic takes from the PDK's own view (`cell.pdk_view`)."""
    if getattr(cell, "pdk_view", None):
        return [cell.pdk_view]
    return sorted({v for i in cell.insts for v in _views(i.cell)})


def _read(cell, gds: str) -> str:
    """Tcl reading `gds`; PDK fixed cells are loaded first from the PDK's library path
    (the magicrc's addpath), and `gds noduplicates` keeps those views over the stream's copy."""
    views = _views(cell)
    if not views:
        return f"gds read {{{gds}}}"
    loads = "\n".join(f"load {v} -silent" for v in views)
    return f"{loads}\ngds noduplicates true\ngds read {{{gds}}}"


def drc_job(cell, pdk, workdir: str, *, top: str | None = None, pins=None, style: str = "drc(fast)") -> Job:
    """Magic DRC of `cell` in deck `style`: "drc(fast)" is the tech's default (as upstream's
    tools/magic/templates/drc.tcl), "drc(full)" adds the rules fast skips (LU.2, nwell.8, ...).
    LayoutRack's plan: a flat copy, checked 1 µm past the cell. With PDK views, rla's script
    with the PDK's rc file, the box grown 2 µm."""
    from layoutrack import runs
    top, gds = _prepare(cell, workdir, top, pins)
    if not _views(cell):
        plan = runs.job("magic", "drc", pdk.deck("drc", "magic"), layout=gds, top=top,
                        workdir=os.path.join(workdir, "drc"), extra={"style": style})
        return _planned(plan, [gds, plan.inputs["script"], plan.inputs["deck"]],
                        [plan.outputs["report"], plan.outputs["log"]])
    report = os.path.join(workdir, "drc.txt")
    select = "" if style == "drc(fast)" else f"drc style {style}\n"
    tcl = f"""{_read(cell, gds)}
load {top}
{select}drc on
select top cell
box grow c 2um
drc check
drc catchup
set scale [expr {{[cif scale out] * 1000.0}}]
set out [open {{{report}}} w]
puts $out "count [drc list count total]"
foreach {{why boxes}} [drc listall why] {{
    foreach b $boxes {{
        puts $out "marker [join [lmap c $b {{expr {{round($c * $scale)}}}}] {{ }}] $why"
    }}
}}
close $out
quit -noprompt
"""
    return _magic("drc", pdk, workdir, tcl, gds, [report])


def lvs_job(cell, reference_netlist, pdk, workdir: str, *, top: str | None = None, pins=None) -> tuple[Job, Job]:
    """(Magic extraction, Netgen compare) of `cell` against `reference_netlist`:
    a sprack.Circuit (written as an ngspice library) or SPICE text, holding `.subckt <top>`."""
    from layoutrack import runs
    top, gds = _prepare(cell, workdir, top, pins)
    if not _views(cell):
        plan = runs.job("magic", "lvs", pdk.deck("drc", "magic"), layout=gds, top=top,
                        workdir=os.path.join(workdir, "extract"))
        layout, ext = plan.outputs["netlist"], os.path.join(plan.cwd, f"{top}.ext")
        extract = _planned(plan, [gds, plan.inputs["script"], plan.inputs["deck"]], [layout, ext, plan.outputs["log"]])
    else:
        extract = _view_extract(cell, pdk, workdir, top, gds)
        layout, ext = extract.outputs[:2]
    ref = os.path.join(workdir, "reference.spice")
    text = reference_netlist if isinstance(reference_netlist, str) else reference_netlist.netlist("ngspice", library=True)
    with open(ref, "w", encoding="utf-8") as f:
        f.write(text)
    setup = pdk.deck("lvs", "netgen")
    plan = runs.job("netgen", "lvs", setup, layout=layout, netlist=ref, top=top, workdir=os.path.join(workdir, "lvs"))
    compare = _planned(plan, [layout, ref, setup, ext], [plan.outputs["report"], plan.outputs["json"], plan.outputs["log"]])
    return extract, compare


def _view_extract(cell, pdk, workdir: str, top: str, gds: str) -> Job:
    """rla's Magic extraction, for a cell with PDK views (see the module doc)."""
    layout = os.path.join(workdir, "layout.spice")
    tcl = f"""{_read(cell, gds)}
load {top}
select top cell
extract do local
extract all
ext2spice lvs
ext2spice -o {{{layout}}}
quit -noprompt
"""
    return _magic("extract", pdk, workdir, tcl, gds, [layout, os.path.join(workdir, f"{top}.ext")])


def _magicrc(pdk, workdir: str, extra: str) -> None:
    """A `.magicrc` in `workdir` that sources the PDK's, then `extra`: the PDK's check scripts
    take their rc file from the layout's directory."""
    with open(os.path.join(workdir, ".magicrc"), "w", encoding="utf-8") as f:
        f.write(f"source {{{pdk.deck('magic', 'rc')}}}\n{extra}\n")


def antenna_job(cell, pdk, workdir: str, *, top: str | None = None, pins=None) -> tuple[Job, Job]:
    """(GDS to .mag, the PDK's `check_antenna.py`) of `cell`: the script reads a Magic layout,
    so the first job writes `<top>.mag` (and its PDK-less subcells) into `workdir`. Magic
    reports a violation in words only in its antenna debug mode (else as feedback, which the
    script does not print), so the rc file turns that on."""
    top, gds = _prepare(cell, workdir, top, pins)
    _magicrc(pdk, workdir, "antennacheck debug")
    mag = os.path.join(workdir, f"{top}.mag")
    tcl = f"""{_read(cell, gds)}
load {top}
writeall force
quit -noprompt
"""
    convert = _magic("mag", pdk, workdir, tcl, gds, [mag])
    report = os.path.join(workdir, "antenna.txt")
    script = pdk.deck("antenna", "magic")
    check = Job("python3", "antenna", ["python3", script, os.path.join(workdir, top), report], workdir,
                env(pdk), [mag, script], [report, os.path.join(workdir, "antenna.log")])
    return convert, check


def density_job(cell, pdk, workdir: str, *, top: str | None = None, pins=None) -> Job:
    """The PDK's `check_density.py` on `cell`'s GDS (named for its top cell, as the script wants).
    Densities come per 70 µm tile; 700 µm windows (and their limits) only for a layout that big.
    The script never loads the top cell (its `load` line goes to stdout, not its Tcl), so the rc
    file creates it first and the script's `gds read` fills it."""
    top, gds = _prepare(cell, workdir, top, pins)
    _magicrc(pdk, workdir, f"load {top}")
    script = pdk.deck("density", "magic")
    log = os.path.join(workdir, "density.log")
    return Job("python3", "density", ["python3", script, os.path.basename(gds)], workdir,
               env(pdk), [gds, script], [log])


# --------------------------------------------------------------- run/parse


def run(job: Job) -> int:
    """Run one job; its stdout and stderr go to the job's last output (the log)."""
    missing = [p for p in job.inputs if not os.path.exists(p)]
    if missing:
        raise FileNotFoundError(f"{job.tool} {job.stage}: inputs not there: {', '.join(missing)}")
    if job.plan is not None:
        from layoutrack import runs
        return runs.run(job.plan, timeout=600).returncode
    with open(job.outputs[-1], "w", encoding="utf-8") as log:
        return subprocess.run(job.argv, cwd=job.cwd, env={**os.environ, **job.env}, stdout=log,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=600).returncode


_MARKER = re.compile(r"marker (-?\d+) (-?\d+) (-?\d+) (-?\d+) (.*)")
_RULE = re.compile(r"\(([^()]*)\)\s*$")


def results(job: Job) -> dict:
    """drc: {count, markers: [{rule, why, box (nm)}], by_rule};
    lvs: {match, final, mismatches, opens, checked}; extract: {netlist, opens};
    antenna: {count, violations: [{plane, ratio, limit, gate, rect}], checked} (rects in the
    .mag's units); density: {tiles: [{x, y, FOM, POLY, LI1, MET1, ..}], windows: {layer: [{x, y,
    density}]}, errors, windowed} (windows and their limits only for a layout of 700 µm or more)."""
    if job.plan is not None:
        return _lr_results(job)
    if job.stage == "extract":
        with open(job.outputs[0], encoding="utf-8") as f:
            return {"netlist": f.read(), "opens": _opens(job.outputs[1])}
    with open(job.outputs[0], encoding="utf-8") as f:
        text = f.read()
    if job.stage == "antenna":
        return _antenna(text)
    if job.stage == "density":
        return _density(text)
    if job.stage == "drc":
        markers = []
        for m in _MARKER.finditer(text):
            why = m.group(5).strip()
            rid = _RULE.search(why)
            markers.append({"rule": rid.group(1) if rid else why, "why": why, "box": [int(m.group(i)) for i in range(1, 5)]})
        count = int(re.search(r"^count (\d+)", text, re.M).group(1))
        by_rule: dict[str, int] = {}
        for mk in markers:
            by_rule[mk["rule"]] = by_rule.get(mk["rule"], 0) + 1
        return {"count": count, "markers": markers, "by_rule": by_rule}
    raise ValueError(f"no reader for a {job.tool} {job.stage} job of rla's own")


def _lr_results(job: Job) -> dict:
    """`results` of a LayoutRack plan, parsed by `layoutrack.runs.results`."""
    from layoutrack import runs
    r = runs.results(job.plan)
    if job.stage == "lvs" and job.tool == "magic":   # extraction
        if r.netlist is None:
            raise RuntimeError(f"Magic extraction failed ({job.cwd}): {r.log[-2000:]}")
        with open(r.netlist, encoding="utf-8") as f:
            return {"netlist": f.read(), "opens": _opens(job.outputs[1])}
    if job.stage == "drc":
        if r.clean is None:
            raise RuntimeError(f"Magic DRC failed ({job.cwd}): {r.log[-2000:]}")
        markers = [{"rule": m.rule, "why": m.message, "box": list(m.box)} for m in r.markers]
        by_rule: dict[str, int] = {}
        for mk in markers:
            by_rule[mk["rule"]] = by_rule.get(mk["rule"], 0) + 1
        return {"count": len(markers), "markers": markers, "by_rule": by_rule}
    with open(job.outputs[0], encoding="utf-8") as f:   # Netgen's report: its verdict line
        text = f.read()
    final = re.findall(r"^Final result:\s*(.*)$", text, re.M)
    last = final[-1] if final else ""
    # A cell without devices (a tap, a via stack) is "Not checked" by Netgen past its pins.
    empty = "has no elements" in last
    opens = _opens(job.inputs[3])
    clean = r.clean if r.clean is not None or not empty else "Cell pin lists are equivalent" in text
    if clean is None:
        raise RuntimeError(f"Netgen LVS failed ({job.cwd}): {r.log[-2000:]}")
    return {"match": clean and not opens, "final": last, "mismatches": list(r.mismatches), "opens": opens,
            "checked": "pins" if empty else "netlist"}


_VIOLATION = re.compile(r"Antenna violation detected at plane (\S+)\s+Effective antenna ratio (\S+) > limit (\S+)"
                        r"\s+Gate rect \((-?\d+) (-?\d+)\) to \((-?\d+) (-?\d+)\)"
                        r"\s+Antenna rect \((-?\d+) (-?\d+)\) to \((-?\d+) (-?\d+)\)")


def _antenna(text: str) -> dict:
    out = [{"plane": m.group(1), "ratio": float(m.group(2)), "limit": float(m.group(3)),
            "gate": [int(m.group(i)) for i in range(4, 8)], "rect": [int(m.group(i)) for i in range(8, 12)]}
           for m in _VIOLATION.finditer(text)]
    return {"count": len(out), "violations": out, "checked": "antennacheck finished." in text}


def _density(text: str) -> dict:
    tiles, windows, layer = [], {}, None
    for line in text.splitlines():
        if m := re.match(r"Density results for tile x=(\d+) y=(\d+)", line):
            tiles.append({"x": int(m.group(1)), "y": int(m.group(2))})
        elif (m := re.match(r"(FOM|POLY|LI1|MET[1-5]): ([-\d.e]+)$", line)) and tiles:
            tiles[-1][m.group(1)] = float(m.group(2))
        elif m := re.match(r"(\S+) Density:$", line):
            layer = m.group(1)
            windows[layer] = []
        elif (m := re.match(r"Tile \((\d+), (\d+)\):\s+(\S+)", line)) and layer:
            windows[layer].append({"x": int(m.group(1)), "y": int(m.group(2)), "density": float(m.group(3))})
    errors = re.findall(r"\*\*\*Error:\s*(.*)", text)
    return {"tiles": tiles, "windows": windows, "errors": errors, "windowed": bool(windows)}


def _opens(ext: str) -> list[str]:
    """Labels Magic put on more than one node. ext2spice merges such nodes by name, so
    Netgen never sees the open; the extraction (`node "<name>" ...` lines) does."""
    with open(ext, encoding="utf-8") as f:
        names = re.findall(r'^node "([^"]+)"', f.read(), re.M)
    return sorted({n for n in names if names.count(n) > 1})


def verify(cell, reference, pdk, workdir: str | None = None, *, top: str | None = None, pins=None) -> dict:
    """Magic DRC and Netgen LVS of `cell`; `{"drc": results, "lvs": results, "workdir": ...}`."""
    workdir = workdir or tempfile.mkdtemp(prefix="rla-verify-")
    drc = drc_job(cell, pdk, workdir, top=top, pins=pins)
    run(drc)
    extract, compare = lvs_job(cell, reference, pdk, workdir, top=top, pins=pins)
    run(extract)
    run(compare)
    return {"drc": results(drc), "lvs": results(compare), "workdir": workdir}
