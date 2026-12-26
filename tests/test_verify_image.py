import base64
import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))
import catalog_env as K
import verify_image as V

D = {n: "sha256:" + hashlib.sha256(n.encode()).hexdigest() for n in ("i2", "a2", "r2", "i1", "a1", "r1", "other")}
IMAGES = [dict(version="2.0.0", index=D["i2"], platforms={"linux/amd64": D["a2"], "linux/arm64": D["r2"]}),
          dict(version="1.9.0", index=D["i1"], platforms={"linux/amd64": D["a1"], "linux/arm64": D["r1"]})]
CORE = dict(version="2.0.0", notes="https://github.com/lumenaureum/lumenaureum/releases/tag/v2.0.0")
ENTRY = dict(name="alpha", title="Alpha", about="A plugin.", version="1.0.0", min_app="1.8.3",
             links=["https://lumenaureum.org/plugins/alpha-1.0.0.json"], sha256="0" * 64)

def signed(images=IMAGES, key=None):
    import plugin_catalog as PC
    c = dict(format=PC.FORMAT, list=PC.LIST, serial=7, issued="2026-12-01T00:00:00Z", expires="2027-12-01T00:00:00Z",
             plugins=[dict(ENTRY, price="free")], core=dict(CORE))
    if images is not None:
        c["core"]["images"] = json.loads(json.dumps(images))
    return PC.sign(c, key or K.KEY)

def write(tmp_path, c, name="catalog.json"):
    p = tmp_path / name
    p.write_text(json.dumps(c, indent=1))
    return str(p)

@pytest.fixture
def listed(tmp_path, monkeypatch):
    K.use_test_key(monkeypatch)
    return write(tmp_path, signed())

def run(capsys, *argv):
    rc = V.main(list(argv))
    return rc, capsys.readouterr().out

def test_a_listed_digest_matches_by_index_or_platform_and_says_how_to_pin_it(listed, capsys):
    rc, out = run(capsys, f"{V.IMAGE}:2.0.0@{D['i2']}", "--list", listed)
    assert rc == 0 and "MATCH" in out and "2.0.0, the multi-arch index" in out
    assert f"image: {V.IMAGE}:2.0.0@{D['i2']}" in out
    rc, out = run(capsys, D["r1"], "--list", listed)
    assert rc == 0 and "1.9.0, linux/arm64" in out and f"image: {V.IMAGE}:1.9.0@{D['i1']}" in out
    rc, out = run(capsys, f"{V.IMAGE}:2@{D['a2']}", "--list", listed)
    assert rc == 0 and "linux/amd64" in out

def test_an_unlisted_digest_or_a_tag_naming_another_release_does_not_match(listed, capsys):
    rc, out = run(capsys, D["other"], "--list", listed)
    assert rc == 1 and "NOT LISTED" in out
    rc, out = run(capsys, f"{V.IMAGE}:2.0.0@{D['i1']}", "--list", listed)
    assert rc == 1 and "MISMATCH" in out and "1.9.0" in out
    rc, out = run(capsys, f"docker.io/someone/else:2.0.0@{D['i2']}", "--list", listed)
    assert rc == 2 and "not ghcr.io/lumenaureum/lumenaureum" in out
    rc, out = run(capsys, "sha256:abc", "--list", listed)
    assert rc == 2

def test_with_no_digest_it_lists_every_signed_release(listed, capsys):
    rc, out = run(capsys, "--list", listed)
    assert rc == 0 and "signature good" in out and "serial 7" in out
    assert f"2.0.0: {V.IMAGE}:2.0.0@{D['i2']}" in out and f"1.9.0: {V.IMAGE}:1.9.0@{D['i1']}" in out

def test_a_changed_digest_another_key_or_no_images_part_is_never_a_match(tmp_path, monkeypatch, capsys):
    K.use_test_key(monkeypatch)
    c = signed()
    c["core"]["images"][0]["index"] = D["other"]
    rc, out = run(capsys, D["other"], "--list", write(tmp_path, c, "changed.json"))
    assert rc == 2 and "NOT VERIFIED" in out and "signature" in out
    other, _ = K.new_key()
    rc, out = run(capsys, D["i2"], "--list", write(tmp_path, signed(key=other), "other.json"))
    assert rc == 2 and "NOT VERIFIED" in out
    rc, out = run(capsys, D["i2"], "--list", write(tmp_path, signed(images=None), "old.json"))
    assert rc == 2 and "names no image digests" in out

@pytest.mark.parametrize("bad", [
    [], [dict(IMAGES[0], extra=1)], [dict(IMAGES[0], version="2.0")], [IMAGES[0], IMAGES[0]],
    [dict(IMAGES[0], index="sha256:" + "A" * 64)], [dict(IMAGES[0], platforms={})],
    [dict(IMAGES[0], platforms={"windows/amd64": D["a2"]})], [dict(IMAGES[0], platforms={"linux/amd64": "x"})],
    "2.0.0"])
def test_an_images_part_of_the_wrong_shape_is_refused(bad, tmp_path, monkeypatch, capsys):
    K.use_test_key(monkeypatch)
    assert not V.images_ok(bad)
    rc, out = run(capsys, D["i2"], "--list", write(tmp_path, signed(images=bad)))
    assert rc == 2 and "NOT VERIFIED" in out

def test_the_digests_are_inside_core_and_the_app_reads_the_list(tmp_path, monkeypatch, capsys):

    import plugin_catalog as PC
    import updates as U
    K.use_test_key(monkeypatch)
    c = signed()
    got = PC.parse(json.dumps(c).encode())
    PC.verify(got)
    assert got["core"]["images"] == IMAGES and U.core_ok(got["core"]) and "images" not in got
    assert V.images(got)[1]["version"] == "1.9.0"
    beside = signed(images=None)
    beside = PC.sign(dict(beside, images=IMAGES), K.KEY)
    rc, out = run(capsys, D["i2"], "--list", write(tmp_path, beside, "beside.json"))
    assert rc == 2 and "names no image digests" in out

def test_the_docs_page_prints_the_real_key_fingerprint_and_the_tool_by_its_path():
    import plugin_install as P
    page = (ROOT / "docs" / "verify-image.md").read_text()
    real = hashlib.sha256(base64.b64decode(P.PLUGIN_SIGNING_KEY_MLDSA87)).hexdigest()
    assert real == V.key_fingerprint() and real in page
    assert "tools/verify_image.py" in page and re.search(r"@sha256:", page)
    assert "verify-image.md" in (ROOT / "docs" / "operations.md").read_text()

def test_a_withdrawn_release_is_never_a_match_and_an_old_list_says_so(tmp_path, monkeypatch, capsys):

    K.use_test_key(monkeypatch)
    c = signed()
    c["core"].update(version="2.0.0", withdrawn=[dict(version="1.9.0", why="It could expose client records.")])
    p = write(tmp_path, V.PC.sign(dict(c, issued="2025-01-01T00:00:00Z", expires="2026-01-01T00:00:00Z"), K.KEY))
    for ref in (D["i1"], D["r1"], f"{V.IMAGE}:1.9.0@{D['i1']}", f"{V.IMAGE}:1@{D['i1']}"):
        rc, out = run(capsys, ref, "--list", p)
        assert rc == 1 and "WITHDRAWN" in out and "It could expose client records." in out
        assert "MATCH" not in out and "Pin it" not in out
    rc, out = run(capsys, D["i2"], "--list", p)
    assert rc == 0 and "MATCH" in out and "this list is out of date" in out
    p = write(tmp_path, signed())
    rc, out = run(capsys, D["i1"], "--list", p)
    assert rc == 0 and "not the newest version" in out and "2.0.0" in out

