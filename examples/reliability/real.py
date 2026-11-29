"""Reliability on real SKY130: electromigration-aware wiring with the PDK's own current limits.

    cell = lib.layout(LeadEnd(across=7, along=2))    # 2 mA met1 -> met2 through a via1 array

The limits are the PDK's: sky130_fd_sc_hd's tech LEF gives DC average current
per µm of width for each metal and per cut for each via, at Tj = 90 °C. They
are copied here and, when the PDK is installed, compared to the file.
"""
import os
import re

from rla import Bundle, InOut, Io, Rect, Shape, block, layout, nm
from rla.sky130 import SKY130, cut

from real_common import CLEAN, check, pins_only

# sky130_fd_sc_hd__nom.tlef DCCURRENTDENSITY AVERAGE, Tj = 90 °C: mA per µm of width (metals), mA per cut (vias).
J_DC = {"met1": 2.8, "met2": 2.8}
I_CUT = {"via": 0.29}
TLEF = "sky130A/libs.ref/sky130_fd_sc_hd/techlef/sky130_fd_sc_hd__nom.tlef"
I_LEAD = 2.0                  # mA: the stated DC current through the transition
ENCL = 85                     # nm: met1 and met2 past every cut (via.5a / met2 one-direction rule, applied all round)
_, VIA, VIA_SPACE = cut("VIA1")


def tlef_limits() -> dict | None:
    """{layer: DC average limit} from the PDK's tech LEF, None when it is not installed."""
    path = os.path.join(os.environ.get("PDK_ROOT", os.path.expanduser("~/.volare")), TLEF)
    if not os.path.exists(path):
        return None
    out, layer = {}, None
    with open(path, encoding="utf-8") as f:
        for line in f:
            if m := re.match(r"LAYER (\S+)", line):
                layer = m.group(1)
            elif m := re.search(r"DCCURRENTDENSITY AVERAGE ([\d.]+)", line):
                out[layer] = float(m.group(1))
    return out


# ------------------------------------------------------------ lead-end via array

@block(io=Io(A=InOut))
class LeadEnd:
    """A met1 lead from the west hands `I_LEAD` to a met2 lead going east through an `across` ×
    `along` via1 array where they overlap. Both leads are as wide as the array (plus ENCL), and
    `length` long each side of it."""
    across: int = 7               # cuts across the current (the leading row)
    along: int = 2                # rows of cuts along it
    length: int = 5000            # nm


@layout(LeadEnd, SKY130)
def lead_end_layout(self: LeadEnd, cell):
    pitch = VIA + VIA_SPACE
    w = self.across * pitch - VIA_SPACE + 2 * ENCL
    lap = self.along * pitch - VIA_SPACE + 2 * ENCL
    m1 = cell.draw(Shape("met1", Rect(0, 0, self.length + lap, w), net="A", name="lead.met1"))
    cell.draw(Shape("met2", Rect(self.length, 0, 2 * self.length + lap, w), net="A", name="lead.met2"))
    for i in range(self.along):
        for j in range(self.across):
            x, y = self.length + ENCL + i * pitch, ENCL + j * pitch
            cell.draw(Shape("via", Rect(x, y, x + VIA, y + VIA), net="A", name=f"cut.{i}.{j}"))
    return Bundle(A=m1)


def em_lead_end_via_array(lib, pdk):
    return lib.layout(LeadEnd()), pins_only("A"), None


def em_via_array_along_current(lib, pdk):
    return lib.layout(LeadEnd(across=3, along=5)), pins_only("A"), None


def lead_end_checks(cell, leading_ok: bool) -> list[dict]:
    cuts = [s.bbox for s in cell.shapes if s.layer == "via"]
    front = min(c.l for c in cuts)
    lead = [c for c in cuts if c.l == front]           # the column facing the current coming in on met1
    out = []
    for layer in ("met1", "met2"):
        b = cell[f"lead.{layer}"].bbox
        width = (b.t - b.b) / 1000
        out.append(check(f"{layer} width carries {I_LEAD} mA at the PDK's {J_DC[layer]} mA/µm", True,
                         width * J_DC[layer] >= I_LEAD, f"{width:.3f} µm × {J_DC[layer]} = {width * J_DC[layer]:.2f} mA"))
    out += [check(f"enough cuts in all ({len(cuts)} × {I_CUT['via']} mA ≥ {I_LEAD} mA)", True,
                  len(cuts) * I_CUT["via"] >= I_LEAD, f"{len(cuts) * I_CUT['via']:.2f} mA"),
            check(f"the leading row alone carries {I_LEAD} mA ({len(lead)} cuts × {I_CUT['via']} mA)", leading_ok,
                  len(lead) * I_CUT["via"] >= I_LEAD, f"{len(lead) * I_CUT['via']:.2f} mA")]
    if (got := tlef_limits()) is not None:
        want = {**J_DC, **I_CUT}
        out.append(check("limits as in the PDK's tech LEF (sky130_fd_sc_hd nom, 90 °C)", want,
                         {k: got.get(k) for k in want}))
    return out


def em_lead_end_via_array_predicates(cell):
    return lead_end_checks(cell, True)


def em_via_array_along_current_predicates(cell):
    return lead_end_checks(cell, False)


REAL = {
    "em-lead-end-via-array": {
        "title": "EM: via array across the current, widths from the PDK",
        "about": "Hastings 3e §5.1.3, Fig 5.3 (only the cuts facing the incoming current conduct much of it) and "
                 "eq 5.11 (width from current), with Lienig and Thiele, Fundamentals of Electromigration-Aware IC "
                 "Design, §3.5.2 and §4.6. A met1 lead hands a stated 2 mA DC to a met2 lead through a via1 array "
                 "7 cuts across the current and 2 along it. The limits are SKY130's own (sky130_fd_sc_hd tech LEF, "
                 "Tj = 90 °C): 2.8 mA/µm on met1 and met2, 0.29 mA per via1 cut. The 7-cut leading row carries "
                 "2.03 mA; the leads, 2.24 µm wide to hold it, are above the 0.71 µm EM width. The current is a "
                 "stated value, not simulated; no per-cut current is extracted.",
        "build": em_lead_end_via_array,
        "show": ("LeadEnd", "lead_end_layout", "lead_end_checks", "em_lead_end_via_array"),
        "expect": CLEAN,
        "predicates": em_lead_end_via_array_predicates,
    },
    "em-via-array-along-current": {
        "title": "Counterexample: via array strung along the current",
        "about": "The wrong way in Hastings 3e Fig 5.3: as many cuts (15, 3 across × 5 along) on a narrower lead "
                 "that still meets the 2.8 mA/µm width. DRC and LVS are clean and a total-count rule passes "
                 "(15 × 0.29 mA), but the leading row is 3 cuts, 0.87 mA for a 2 mA lead, so the front cuts carry "
                 "most of the current over their limit.",
        "build": em_via_array_along_current,
        "show": ("LeadEnd", "lead_end_layout", "lead_end_checks", "em_via_array_along_current"),
        "expect": CLEAN,
        "predicates": em_via_array_along_current_predicates,
    },
}
