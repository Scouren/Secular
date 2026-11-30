"""The four generators Schemify asks Secular for (`rla.generators`): differential pair, current
mirror, MOS capacitor, resistor array. Each is built by its function, its ports renamed to the
caller's nets, and checked by Magic DRC and Netgen LVS against the reference netlist the generator
itself returns (`Generated.reference`).

    g = diff_pair(w_nm=1000, l_nm=500, units=2, polarity="n", pins={"da": "outp", "db": "outn"}, cell="top")
    g.verify(layoutrack.pdk("sky130A"), sprack.PDK("sky130A"))

The predicates measure the drawn units: counts per device, equal centroids, a dummy at each end,
the pins named as asked.
"""
from rla.generators import current_mirror, diff_pair, mos_cap, res_array

from matched import practice_checks
from real_common import CLEAN, GATE, check, count_check, label, moments_check, site

BODY = ("polyres",)          # a resistor unit's device area


def _ends(cell, expected: str = "D") -> dict:
    """The first and last unit of the row are dummies."""
    row = sorted((u for u in cell.insts if u.name.startswith("unit.")), key=lambda u: site(u)[1])
    return check("a dummy at each end of the row", [expected, expected], [label(row[0]), label(row[-1])])


def _pins(g, expected: list) -> dict:
    return check("pins named as asked", expected, list(g.ports))


def _entry(title: str, about: str, build, show: tuple, predicates) -> dict:
    return {"title": title, "about": about, "build": build, "show": show, "expect": CLEAN,
            "predicates": predicates}


def _built(make):
    """`build(lib, pdk)` for a generator call `make()` named `top`: (cell, reference, pins)."""
    def build(lib, pdk):
        g = make()
        return g.cell, g.reference(pdk), g.pins
    return build


# ---------------------------------------------------------------- diff pair

def dp_n():
    return diff_pair(w_nm=1000, l_nm=500, units=2, polarity="n", cell="top")


def dp_p():
    return diff_pair(w_nm=2000, l_nm=500, units=4, polarity="p", cell="top",
                     pins={"da": "outp", "db": "outn", "ga": "inp", "gb": "inn", "s": "tail", "b": "vdd"})


def dp_n_predicates(cell):
    return [count_check(cell, GATE, {"A": 2, "B": 2, "D": 2}), moments_check(cell, GATE, ["A", "B"], 1, True),
            _ends(cell), *practice_checks(cell, "AB")]


def dp_p_predicates(cell):
    return [count_check(cell, GATE, {"A": 4, "B": 4, "D": 2}), moments_check(cell, GATE, ["A", "B"], 1, True),
            _ends(cell), *practice_checks(cell, "AB"),
            _pins(dp_p(), ["outp", "outn", "inp", "inn", "tail", "vdd"])]


# ----------------------------------------------------------- current mirror

def cm_n():
    return current_mirror(w_nm=1000, l_nm=1000, ref_units=1, out_units=2, polarity="n", cell="top")


def cm_p():
    return current_mirror(w_nm=2000, l_nm=1000, ref_units=2, out_units=4, polarity="p", cell="top",
                          pins={"ref": "ibias", "out": "iout", "s": "vdd", "b": "nw"})


def cm_n_predicates(cell):
    return [count_check(cell, GATE, {"R": 1, "O": 2, "D": 2}), moments_check(cell, GATE, ["R", "O"], 1, True),
            _ends(cell), *practice_checks(cell, "RO")]


def cm_p_predicates(cell):
    return [count_check(cell, GATE, {"R": 2, "O": 4, "D": 2}), moments_check(cell, GATE, ["R", "O"], 1, True),
            _ends(cell), *practice_checks(cell, "RO"), _pins(cm_p(), ["ibias", "iout", "vdd", "nw"])]


# ------------------------------------------------------------------ MOS cap

def cap_n():
    return mos_cap(w_nm=2000, l_nm=1000, units=4, polarity="n", cell="top")


def cap_p():
    return mos_cap(w_nm=1000, l_nm=500, units=3, polarity="p", cell="top", pins={"top": "g", "bot": "sd", "b": "vdd"})


def cap_n_predicates(cell):
    return [count_check(cell, GATE, {"C": 4}), *practice_checks(cell, "C")]


def cap_p_predicates(cell):
    return [count_check(cell, GATE, {"C": 3}), *practice_checks(cell, "C"), _pins(cap_p(), ["g", "sd", "vdd"])]


# --------------------------------------------------------------- resistors

def res():
    return res_array(w_nm=690, l_nm=4000, units=4, cell="top")


def res_renamed():
    return res_array(w_nm=350, l_nm=2000, units=3, cell="top", pins={"p": "in", "n": "out", "b": "vss"})


def res_predicates(cell):
    return [count_check(cell, BODY, {"A": 4, "D": 2}), _ends(cell)]


def res_renamed_predicates(cell):
    return [count_check(cell, BODY, {"A": 3, "D": 2}), _ends(cell), _pins(res_renamed(), ["in", "out", "vss"])]


REAL = {
    "generator-diff-pair": _entry(
        "Differential pair generator, NMOS",
        "`diff_pair(w_nm=1000, l_nm=500, units=2)`: devices A and B of two single-finger NmosTile units each, ABBA "
        "between a dummy at each end (every terminal on the source s), met1 straps on the tiles' own tracks, one "
        "met1 over every gate, a contacted p-tap ring for the bulk b. Ports da db ga gb s b.",
        _built(dp_n), ("dp_n", "dp_n_predicates", "diff_pair"), dp_n_predicates),
    "generator-diff-pair-pmos": _entry(
        "Differential pair generator, PMOS, ports renamed",
        "`diff_pair(w_nm=2000, l_nm=500, units=4, polarity='p')` with its ports mapped to the caller's nets "
        "(da -> outp, ga -> inp, s -> tail, b -> vdd, ...): PmosTile units in one solid n-well inside an n-tap ring. "
        "The GDS labels and the reference netlist carry the renamed nets.",
        _built(dp_p), ("dp_p", "dp_p_predicates", "diff_pair"), dp_p_predicates),
    "generator-current-mirror": _entry(
        "Current mirror generator, NMOS 1:2",
        "`current_mirror(w_nm=1000, l_nm=1000, ref_units=1, out_units=2)`: the diode-connected reference R once "
        "and the output O twice, interleaved ORO between dummies. Ports ref out s b.",
        _built(cm_n), ("cm_n", "cm_n_predicates", "current_mirror"), cm_n_predicates),
    "generator-current-mirror-pmos": _entry(
        "Current mirror generator, PMOS 2:4, ports renamed",
        "`current_mirror(w_nm=2000, l_nm=1000, ref_units=2, out_units=4, polarity='p')`; ref -> ibias, out -> "
        "iout, s -> vdd, b -> nw (the n-tap ring).",
        _built(cm_p), ("cm_p", "cm_p_predicates", "current_mirror"), cm_p_predicates),
    "generator-mos-cap": _entry(
        "MOS capacitor generator, NMOS",
        "`mos_cap(w_nm=2000, l_nm=1000, units=4)`: four NmosTile units in parallel, the gates on top and every "
        "source and drain on bot, in a p-tap ring (b). Ports top bot b.",
        _built(cap_n), ("cap_n", "cap_n_predicates", "mos_cap"), cap_n_predicates),
    "generator-mos-cap-pmos": _entry(
        "MOS capacitor generator, PMOS, ports renamed",
        "`mos_cap(w_nm=1000, l_nm=500, units=3, polarity='p')` with top -> g, bot -> sd, b -> vdd.",
        _built(cap_p), ("cap_p", "cap_p_predicates", "mos_cap"), cap_p_predicates),
    "generator-res-array": _entry(
        "Resistor array generator",
        "`res_array(w_nm=690, l_nm=4000, units=4)`: four xhigh_po strips in series from p to n, joined at alternate "
        "heads, between end dummies tied to p and to n by met1 columns past the row; the substrate b on a p-tap. "
        "Ports p n b.",
        _built(res), ("res", "res_predicates", "res_array"), res_predicates),
    "generator-res-array-renamed": _entry(
        "Resistor array generator, ports renamed",
        "`res_array(w_nm=350, l_nm=2000, units=3)` with p -> in, n -> out, b -> vss; an odd count ends on the "
        "other head row.",
        _built(res_renamed), ("res_renamed", "res_renamed_predicates", "res_array"), res_renamed_predicates),
}
