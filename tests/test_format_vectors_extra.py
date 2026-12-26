import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag
from latens_arca import absoluta, perennis

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
VEC = Path(ROOT) / "tests" / "vectors"
LAP = json.loads((VEC / "photo-format.json").read_text())
LAPX = json.loads((VEC / "photo-format-extra.json").read_text())
LAA = json.loads((VEC / "arca-v1.json").read_text())
LAAX = json.loads((VEC / "arca-v1-extra.json").read_text())

def _plain(v):
    if "plaintext_hex" in v:
        return bytes.fromhex(v["plaintext_hex"])
    return bytes(i % 251 for i in range(v["plaintext_len"]))

def _frames(blob):
    out, at = [], 4
    while at < len(blob):
        n = int.from_bytes(blob[at:at + 4], "big")
        out.append(blob[at:at + 4 + n])
        at += 4 + n
    return out

def lap_file(v):

    if "file_hex" in v:
        return bytes.fromhex(v["file_hex"])
    b = v.get("build")
    if b is None:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        pt, out = _plain(v), [b"LAP1"]
        chunks = [pt[i:i + LAP["record_bytes"]] for i in range(0, len(pt), LAP["record_bytes"])]
        for i, c in enumerate(chunks):
            ct = AESGCM(bytes.fromhex(v["key_hex"])).encrypt(
                bytes(4) + i.to_bytes(8, "big"), c, f"{v['file_id']}:{i}:{'last' if i == len(chunks) - 1 else 'more'}".encode())
            out += [len(ct).to_bytes(4, "big"), ct]
        return b"".join(out)
    base = lap_file(next(x for x in LAP["vectors"] if x["name"] == b["from"]))
    fr = _frames(base)
    data = bytearray(b"LAP1" + b"".join(fr[i] for i in b.get("records", range(len(fr)))))
    if b.get("xor"):
        data[b["xor"][0]] ^= b["xor"][1]
    return bytes(data[:len(data) - b.get("cut", 0)])

def test_the_key_record_opens_with_the_master_key_and_holds_the_photos_key(tmp_path):
    import agecrypt as AC
    import photostore
    k = LAPX["key_record"]
    v = next(x for x in LAP["vectors"] if x["name"] == k["opens"])
    body = AC.decrypt(base64.b64decode(k["record_b64"]), [AC.parse_identity(k["master_secret"])])
    assert body == k["json"].encode("ascii")
    m = json.loads(body)

    assert list(m) == ["v", "id", "session", "label", "kind", "name", "size", "fkey", "trail"]
    assert m["v"] == 1 and k["file"] == m["id"] + ".key" and len(m["id"]) == 32 and m["id"] == m["id"].lower()
    assert isinstance(m["session"], int) and isinstance(m["size"], int) and isinstance(m["trail"], list)
    assert len(m["fkey"]) == 64 and bytes.fromhex(m["fkey"]).hex() == m["fkey"]

    row = dict(id=m["id"], session_id=m["session"], kind=m["kind"], name=m["name"], size=m["size"], fkey=m["fkey"],
               key_trail="[]")
    assert photostore.key_body(row, m["label"]) == body
    p = tmp_path / (m["id"] + ".lap")
    p.write_bytes(lap_file(v))
    out = io.BytesIO()
    perennis.read_file_plain(p, m["id"], m["fkey"], out, size=m["size"])
    assert out.getvalue() == _plain(v)

@pytest.mark.parametrize("v", LAPX["invalid"], ids=lambda v: v["name"])
def test_every_invalid_photo_file_is_refused(v, tmp_path):
    data = lap_file(v)
    assert len(data) == v["file_len"] and hashlib.sha256(data).hexdigest() == v["file_sha256"]
    p = tmp_path / "x.lap"
    p.write_bytes(data)
    with pytest.raises((ValueError, InvalidTag)) as e:
        perennis.read_file_plain(p, v["file_id"], v["key_hex"], io.BytesIO(), size=v["size"])
    if v["refused"] == "size":
        assert "size" in str(e.value)
    if v["name"] == "short-record-before-last":
        assert "short record" in str(e.value)

def test_the_tool_rebuilds_the_frozen_file_byte_for_byte():

    import photostore
    v = next(x for x in LAP["vectors"] if x["name"] == "one-record")

    class Con:
        def execute(self, *a):
            return type("R", (), {"rowcount": 1, "__iter__": lambda self: iter(()), "fetchone": lambda self: None,
                                  "fetchall": lambda self: []})()

        def commit(self):
            pass
    keep = photostore.ROOT
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        photostore.ROOT = Path(d)
        try:
            row = dict(id=v["file_id"], size=v["plaintext_len"], received=0, records=0, ct_len=0, state="partial",
                       fkey=v["key_hex"])
            photostore.append(Con(), row, 0, io.BytesIO(_plain(v)), v["plaintext_len"])
            assert photostore.path_of(v["file_id"]).read_bytes().hex() == v["file_hex"]
        finally:
            photostore.ROOT = keep

def _file(tail=None):
    F = LAAX["file"]
    return (F["page"] + (F["tail"] if tail is None else tail)).encode("utf-8")

@pytest.mark.parametrize("v", LAAX["normalization"]["vectors"], ids=lambda v: v["normalized"][:20])
def test_normalization_vectors_in_python(v):
    from plugins import gallery as G
    assert G.norm_codeword(v["passphrase"]) == v["normalized"]
    assert absoluta.key(v["passphrase"], v["salt"], v["id"]).hex() == v["key_hex"]

def test_normalization_vectors_in_the_pages_own_block():

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    import arca
    from latens_arca import asset
    block = asset("passphrase.js").decode()
    assert block in (Path(ROOT) / "plugins" / "gallery_assets" / "viewer.html").read_text()
    assert block in arca.viewer_script()
    vs = LAAX["normalization"]["vectors"] + LAA["kdf"]["vectors"]
    script = block + "\nconst vs = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n" \
                     "process.stdout.write(JSON.stringify(vs.map(v => normWord(v.passphrase))));\n"
    out = subprocess.run([node, "-e", script], input=json.dumps(vs), capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [v["normalized"] for v in vs]

def test_the_complete_file_has_its_fingerprint_and_opens():
    F = LAAX["file"]
    data = _file()
    assert len(data) == F["file_len"] and hashlib.sha384(data).hexdigest() == F["fingerprint"]
    assert absoluta.fingerprint(data) == F["fingerprint"] and absoluta.fp_groups(F["fingerprint"]) == F["groups"]
    assert F["tail"] == LAA["file"]["tail"]
    head, blocks, at = absoluta.parse(data)
    assert at == len(F["page"].encode("utf-8")) and head == LAA["file"]["head"]
    man, photos = absoluta.open(data, F["passphrase"])
    assert man == LAA["file"]["manifest"] and photos == [base64.b64decode(b) for b in LAA["file"]["photos_b64"]]
    page = F["page"]
    assert page.startswith("<!DOCTYPE html>") and page.endswith("</script>\n") and '<script id="laa-' not in page
    assert absoluta.CSP_TAG in page and "<title>Sealed photos</title>" in page

def test_the_apps_writer_makes_exactly_the_complete_file(monkeypatch):

    import secrets
    import arca
    F = LAAX["file"]
    monkeypatch.setattr(arca, "page_prefix", lambda font=None: F["page"].encode("utf-8"))
    monkeypatch.setattr(absoluta, "_need_generated", lambda p: None)
    b64u = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    head, man = LAA["file"]["head"], LAA["file"]["manifest"]
    nonces = {b["name"]: bytes.fromhex(b["nonce_hex"]) for b in LAA["file"]["blocks"]}
    draws = [b64u(head["salt"]), b64u(head["id"])] + [nonces["laa-%d" % i] for i in range(head["count"])] + [nonces["laa-m"]]
    monkeypatch.setattr(secrets, "token_bytes", lambda n: draws.pop(0))
    photos = [(it["n"], base64.b64decode(b)) for it, b in zip(man["items"], LAA["file"]["photos_b64"])]
    a = arca.build_arca(photos, F["passphrase"], set_id=man["set"], title=man["title"])
    assert not draws and a.data == _file() and a.fingerprint == F["fingerprint"]

@pytest.mark.parametrize("v", LAAX["invalid"], ids=lambda v: v["name"])
def test_every_invalid_sealed_file_is_refused_where_the_vector_says(v):
    data = _file(v["tail"])
    if v["refused"] == "layout":
        with pytest.raises(ValueError):
            absoluta.parse(data)
        return
    absoluta.parse(data)
    if v["refused"] == "tag":
        with pytest.raises(InvalidTag):
            absoluta.open(data, LAAX["file"]["passphrase"])
    else:
        with pytest.raises(ValueError) as e:
            absoluta.open(data, LAAX["file"]["passphrase"])
        assert not isinstance(e.value, InvalidTag)

def test_the_page_must_not_hold_a_block_tag_or_another_policy(monkeypatch):
    import arca
    real = arca.viewer_css
    monkeypatch.setattr(arca, "viewer_css", lambda: real() + '/* <script id="laa-head" */')
    with pytest.raises(RuntimeError):
        arca.page_prefix()
    monkeypatch.setattr(arca, "viewer_css", lambda: real() + "/* connect-src */")
    with pytest.raises(RuntimeError):
        arca.page_prefix()

HOSTILE = ["../../evil.jpg", "..\\..\\evil.jpg", "/etc/passwd", "C:\\Windows\\x.jpg", "..", ".", ".hidden.jpg",
           " . .jpg", "a\x00b.jpg", "tab\there.jpg", "rtl\u202egpj.exe", "zero\u200bwidth.jpg", "x" * 400 + ".jpg",
           "", "photo.jpg", "Photo.JPG", "été.jpg"]

def test_a_name_from_the_database_is_never_a_path_in_the_manifest():
    from plugins import gallery as G
    names = G.zip_names([absoluta.item_name(n, i) for i, n in enumerate(HOSTILE)])
    assert all(absoluta.name_ok(n) for n in names), [n for n in names if not absoluta.name_ok(n)]
    assert len({n.lower() for n in names}) == len(names)
    for n in names:
        assert "/" not in n and "\\" not in n and not n.startswith(".") and len(n) <= absoluta.NAME_MAX
        assert not any(ord(c) < 32 or ord(c) == 127 for c in n)
    assert names[-3:] == ["photo.jpg", "Photo (2).JPG", "été.jpg"]

def test_the_writer_refuses_a_name_that_is_a_path():
    import arca
    jpg = base64.b64decode(LAA["file"]["photos_b64"][0])
    for bad in ("../x.jpg", "a/b.jpg", "a\\b.jpg", ".x.jpg", "..", "", "x" * 256, "a\x01.jpg", "rtl\u202e.jpg"):
        with pytest.raises(ValueError):
            arca.build_arca([(bad, jpg)], "aloe cable cargo calm cane cape card carol carry carve")

def test_make_parts_uses_safe_names_for_whatever_the_database_holds(monkeypatch, tmp_path):

    import arca
    import arca_session
    jpg = base64.b64decode(LAA["file"]["photos_b64"][0])
    rows = [dict(id="a" * 32, name="../../evil.jpg", size=len(jpg)), dict(id="b" * 32, name="..", size=len(jpg))]
    seen = []

    class Con:
        def execute(self, sql, *a):
            return type("C", (), {"fetchone": lambda s: ("aloe cable cargo calm cane cape card carol carry carve",
                                                         arca_session.DELIVERY)})()
    monkeypatch.setattr(arca_session, "photo_choices", lambda con, sid: rows)
    monkeypatch.setattr(arca_session, "_sealed_photo", lambda f, full, keep_gps=False: (f["name"], jpg))
    monkeypatch.setattr(arca_session, "sealed_root", lambda: tmp_path)
    real = arca.build_arca
    monkeypatch.setattr(arca, "build_arca", lambda photos, *a, **kw: seen.extend(n for n, _ in photos) or real(photos, *a, **kw))
    arca_session.make_parts(Con(), 1, [r["id"] for r in rows], full=False)
    assert seen == ["evil.jpg", "photo-2.jpg"]

def test_the_page_saves_a_photo_under_a_safe_name():

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    src = (Path(ROOT) / "plugins" / "gallery_assets" / "arca.js").read_text()
    i = src.index("function fileName(")
    j = src.index("\n}\n", i) + 3
    script = ("let m = {items: JSON.parse(require('fs').readFileSync(0, 'utf8')).map(n => ({n}))};\n" + src[i:j]
              + "const used = new Set();\nprocess.stdout.write(JSON.stringify(m.items.map((_, k) => fileName(k, used))));\n")
    out = subprocess.run([node, "-e", script], input=json.dumps(HOSTILE), capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert len({n.lower() for n in got}) == len(got)
    for n in got:
        assert n and not any(c in n for c in '\\/:*?"<>|') and not n.startswith(".") and len(n) <= 130
        assert not any(ord(c) < 32 or ord(c) == 127 or 0x200b <= ord(c) <= 0x200f or 0x202a <= ord(c) <= 0x202e
                       for c in n)
        assert n.lower().endswith((".jpg", ".jpeg"))

