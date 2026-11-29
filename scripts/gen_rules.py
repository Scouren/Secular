"""Generate rules/sky130A.json from the PDK's own Magic tech file.

    PDK_ROOT=~/.volare python3 scripts/gen_rules.py [tech] [out]

Read: the `drc` section (one entry per statement, keyed by the rule id in
parentheses at the end of its message), the `connect` section, and the
`cifoutput` style `gdsii` (Magic layer → GDS layer, and the cut arrays Magic
writes for contacts: `squares-grid border size separation`).

Values are nm: the drc section says `scalefactor 10` (values in tenths of a
lambda) and cifoutput `scalefactor 10 nanometers` (10 nm per lambda), so a
written 140 is 14 lambda = 140 nm. Areas are nm².

Magic draws a contact (mcon, v1, ...) as the area its metals must cover, not as
the cut: `width v1/m1 260 (via.1a + 2 * via.4a)` is the 150 nm cut plus 55 nm
of metal each side. The physical cut is the cifoutput squares entry.

ponytail: replaced by LayoutRack's rule step once it exists (../LayoutRack).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys

_TOKEN = re.compile(r'"[^"]*"?|\S+')  # one rect_only message has no closing quote
_ID = re.compile(r"\(([^()]*)\)\s*$")


def _section(lines: list[str], name: str) -> tuple[int, int]:
    """[start, end) line indices of the top-level section `name`."""
    start = lines.index(name) + 1
    end = start + lines[start:].index("end")
    return start, end


def _statements(lines: list[str], start: int, end: int):
    """(line number, tokens) per statement; backslash joins lines; '#' starts a comment line."""
    i = start
    while i < end:
        first, text = i + 1, ""
        while True:
            s = lines[i].strip()
            i += 1
            if s.startswith("#"):
                s = ""
            if s.endswith("\\") and i < end:
                text += s[:-1] + " "
                continue
            text += s
            break
        if text.strip():
            yield first, _TOKEN.findall(text)


def _drc(lines, start, end) -> tuple[dict, dict]:
    rules: dict[str, list] = {}
    header: dict = {}
    variants = "*"
    for line, tok in _statements(lines, start, end):
        kind = tok[0]
        if kind in ("style", "scalefactor", "cifstyle"):
            header[kind] = " ".join(tok[1:])
            continue
        if kind == "variants":
            variants = " ".join(tok[1:])
            continue
        message = tok[-1].strip('"') if tok[-1].startswith('"') else ""
        args = tok[1:-1] if message else tok[1:]
        nums = [i for i, a in enumerate(args) if re.fullmatch(r"-?\d+", a)]
        cut = nums[0] if nums else len(args)
        m = _ID.search(message)
        rid = m.group(1).strip() if m else f"{kind}@{line}"
        rules.setdefault(rid, []).append({
            "kind": kind, "layers": args[:cut], "value": int(args[cut]) if nums else None,
            "args": args[cut + 1:], "variants": variants, "line": line, "message": message,
        })
    return rules, header


def _connects(lines, start, end) -> list:
    return [{"line": line, "a": tok[0].split(","), "b": tok[1].split(",")}
            for line, tok in _statements(lines, start, end)]


def _cifoutput(lines, start, end) -> dict:
    """Style `gdsii` only: GDS layer per CIF layer, the Magic types it draws, squares."""
    out, cur, style = {}, None, None
    for line, tok in _statements(lines, start, end):
        if tok[0] == "style":
            style, cur = tok[1], None
            continue
        if style != "gdsii":
            continue
        if tok[0] == "layer":
            cur = {"line": line, "types": tok[2].split(",") if len(tok) > 2 else [], "ops": []}
            out.setdefault(tok[1], []).append(cur)
        elif cur is not None and tok[0] == "calma":
            cur["gds"] = [int(tok[1]), int(tok[2])]
        elif cur is not None and tok[0] in ("squares", "squares-grid"):
            b, size, sep = (int(t) for t in tok[1:4])
            cur["squares"] = {"border": b, "size": size, "separation": sep, "line": line}
        elif cur is not None:
            cur["ops"].append(" ".join(tok))
    return out


def generate(tech: str) -> dict:
    with open(tech, "rb") as f:
        raw = f.read()
    lines = raw.decode().splitlines()
    rules, header = _drc(lines, *_section(lines, "drc"))
    return {
        "source": {"path": tech, "sha1": hashlib.sha1(raw).hexdigest()},
        "unit": "nm (areas nm²)",
        "drc": header,
        "rules": rules,
        "connects": _connects(lines, *_section(lines, "connect")),
        "cif": _cifoutput(lines, *_section(lines, "cifoutput")),
    }


def main(argv: list[str]) -> None:
    root = os.path.expanduser(os.environ.get("PDK_ROOT", "~/.volare"))
    tech = argv[1] if len(argv) > 1 else os.path.join(root, "sky130A/libs.tech/magic/sky130A.tech")
    out = argv[2] if len(argv) > 2 else os.path.join(os.path.dirname(__file__), "..", "rules", "sky130A.json")
    data = generate(tech)
    # The checked-in path is PDK_ROOT-relative, so the file does not depend on who generated it.
    data["source"]["path"] = os.path.relpath(os.path.realpath(tech), os.path.realpath(root)) if os.path.realpath(tech).startswith(os.path.realpath(root)) else tech
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
        f.write("\n")
    print(f"{out}: {len(data['rules'])} rule ids, {len(data['connects'])} connects, {len(data['cif'])} cif layers")


if __name__ == "__main__":
    main(sys.argv)
