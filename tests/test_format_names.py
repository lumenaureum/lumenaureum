import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EARLIER = re.compile(r"Perpetuum|Sigillum|Aureum Arca")
NAMES = re.compile(r"Latens Arca|Perennis|Signata|Absoluta")
PAGES = ("templates/", "static/", "plugins/gallery_assets/viewer.html", "plugins/gallery_assets/arca.html",
         "plugins/gallery_assets/arca_files.html")

def _texts():
    for p in ROOT.rglob("*"):
        rel = p.relative_to(ROOT).as_posix()
        if not p.is_file() or rel.startswith("tests/") or (rel.startswith(".") and not rel.startswith(".github/")):
            continue
        if p.suffix in (".py", ".html", ".js", ".php", ".md", ".css", ".txt", ".json", ".svg"):
            yield rel, p.read_text(errors="replace")

def test_the_names_are_in_the_format_docs_once_each():
    sealed_doc = (ROOT / "docs" / "sealed-format.md").read_text()
    photo_doc = (ROOT / "docs" / "photo-format.md").read_text()
    for line in ("- LAP = Perennis: ", "- LAS = Signata: ", "- LAA = Absoluta: "):
        assert sealed_doc.count(line) == 1, line
    assert "Link files have no name of their own" in sealed_doc
    assert "**Perennis**\n(LAP1)" in photo_doc

    assert sealed_doc.index("## The four formats\n") < sealed_doc.index("- LAP = Perennis")

def test_the_earlier_names_are_nowhere():
    assert [rel for rel, t in _texts() if EARLIER.search(t)] == []

def test_the_names_are_never_in_the_pages():
    seen = [rel for rel, t in _texts() if rel.startswith(PAGES)]
    assert len(seen) > 20
    bad = []
    for rel, t in _texts():
        if rel.startswith(PAGES):
            shown = re.sub(r"(?s)<!--.*?-->|\{#.*?#\}|^\s*//[^\n]*$", "", t, flags=re.M)
            if NAMES.search(shown):
                bad.append(rel)
    assert bad == []

