"""Generate the mdBook source docs/book-src/ (gitignored) from the repository's Markdown.

Pages: the README as the introduction, examples/EXAMPLES.md, one page per example
category (each example's title, `about`, expected outcome and SVG, read from
examples/real/<id>.json), docs/status.md and docs/research/*.md. A relative link to
one of those files becomes a link to its page, a PNG is copied into the book, any other
repository file becomes a GitHub link; a link out of the repository fails the build.

Run: python3 scripts/book.py && mdbook build docs
"""
import json
import posixpath
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from examples_index import NAMES, outcome  # noqa: E402

OUT = ROOT / "docs" / "book-src"
BLOB = "https://github.com/Scouren/Secular/blob/main/"
LINK = re.compile(r"\]\(([^)\s]+)\)")


def relink(text: str, src: str, page: str, pages: dict[str, str]) -> str:
    """Rewrite the relative links of `text` (repository file `src`, book page `page`)."""
    def sub(m: re.Match) -> str:
        url = m.group(1)
        if re.match(r"[a-z]+:|#", url):
            return m.group(0)
        path, _, frag = url.partition("#")
        target = posixpath.normpath(posixpath.join(posixpath.dirname(src), path))
        if target.startswith(".."):
            sys.exit(f"{src}: link {url!r} leaves the repository")
        if target in pages:
            new = posixpath.relpath(pages[target], posixpath.dirname(page) or ".")
        elif target.endswith(".png"):  # an image (the logo): copied beside the book's pages
            shutil.copy(ROOT / target, OUT / posixpath.basename(target))
            new = posixpath.relpath(posixpath.basename(target), posixpath.dirname(page) or ".")
        else:
            new = BLOB + target
        return f"]({new}{'#' + frag if frag else ''})"
    return LINK.sub(sub, text)


def category_page(cat: str, recs: list[dict]) -> str:
    out = [f"# {NAMES.get(cat, cat)}", "",
           f"{len(recs)} examples from [`examples/{cat}/real.py`]({BLOB}examples/{cat}/real.py). "
           "Each drawing is to scale: implants hidden, wells dashed, contacts and vias as dark squares, matched units outlined by their label.", ""]
    for r in recs:
        out += [f"## {r['title']}", "", f"`{r['id']}` · **{outcome(r)}**", "", r["about"], "",
                f'<img src="../real/{r["id"]}.svg" alt="{r["id"]} layout" loading="lazy" style="max-width:100%">', ""]
    return "\n".join(out)


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    (OUT / "examples").mkdir(parents=True)
    (OUT / "research").mkdir()
    (OUT / "real").mkdir()

    recs = [json.loads(p.read_text()) for p in sorted((ROOT / "examples" / "real").glob("*.json"))]
    by_cat: dict[str, list] = {}
    for r in recs:
        by_cat.setdefault(r["source"].split("/")[1], []).append(r)
        shutil.copy(ROOT / "examples" / "real" / f"{r['id']}.svg", OUT / "real")
    cats = [c for c in NAMES if c in by_cat] + sorted(set(by_cat) - set(NAMES))

    research = sorted(p.name for p in (ROOT / "docs" / "research").glob("*.md"))
    pages = {"README.md": "intro.md", "examples/EXAMPLES.md": "examples.md", "docs/status.md": "status.md",
             **{f"docs/research/{n}": f"research/{n}" for n in research}}
    for src, page in pages.items():
        (OUT / page).write_text(relink((ROOT / src).read_text(), src, page, pages))
    for c in cats:
        (OUT / "examples" / f"{c}.md").write_text(category_page(c, sorted(by_cat[c], key=lambda r: r["id"])))

    def title(page: str) -> str:
        return (OUT / page).read_text().split("\n", 1)[0].lstrip("# ").strip()

    summary = ["# Summary", "", "[Secular](intro.md)", "", f"- [{title('examples.md')}](examples.md)"]
    summary += [f"  - [{NAMES.get(c, c)}](examples/{c}.md)" for c in cats]
    summary += ["- [Status](status.md)", "- [Research notes]()"]
    summary += [f"  - [{title('research/' + n)}](research/{n})" for n in research]
    (OUT / "SUMMARY.md").write_text("\n".join(summary) + "\n")
    print(f"{OUT}: {len(cats)} category pages, {len(recs)} examples, {len(research)} research notes")


if __name__ == "__main__":
    main()
