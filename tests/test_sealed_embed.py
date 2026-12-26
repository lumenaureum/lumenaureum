import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import sync_sealed
from latens_arca import asset

def test_each_copy_is_the_source_byte_for_byte():
    assert len(sync_sealed.COPIES) == 4
    for p, name in sync_sealed.COPIES:
        text = p.read_text()
        assert all(text.count(m) == 1 for m in sync_sealed.marks(name)), (p, name)
        assert sync_sealed.embedded(text, name) == asset(name).decode(), f"{p.name} carries an old copy of {name}: run tools/sync_sealed.py"

def test_the_check_mode_agrees():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "sync_sealed.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr

def test_the_check_catches_a_changed_copy(tmp_path, monkeypatch):
    v = tmp_path / "viewer.html"
    v.write_text(sync_sealed.VIEWER.read_text().replace("const LAS = (() => {", "const LAS = (() => { /* changed */", 1))
    monkeypatch.setattr(sync_sealed, "COPIES", ((v, "sealed.js"),))
    assert sync_sealed.main(["--check"]) == 1
    assert sync_sealed.main([]) == 0 and sync_sealed.embedded(v.read_text(), "sealed.js") == sync_sealed.block("sealed.js")

def test_the_page_uses_the_library_not_its_own_sealing():
    viewer = (ROOT / "plugins" / "gallery_assets" / "viewer.html").read_text()
    inquiry = (ROOT / "plugins" / "studio_assets" / "inquiry.js").read_text()
    outside = viewer
    for name in ("sealed.js", "passphrase.js", "link-file-reader.js"):
        outside = outside.replace(sync_sealed.embedded(outside, name), "")
    assert "LinkFile.open(" in outside and "LinkFile.passphraseKey(" in outside and "PBKDF2\"" not in outside
    assert "LAS.sealLink(" in outside and "LAS.openLink(" in outside
    assert 'sentOn("picks.las")' in outside and "gate.php?f=draft.las" in outside
    assert 'sentOn(mine("picks"))' in outside and 'mine("draft")' in outside
    assert "deriveBits" not in inquiry.replace(sync_sealed.embedded(inquiry, "sealed.js"), "")
    assert "LAS.sealStudio(\"inquiry\"" in inquiry

