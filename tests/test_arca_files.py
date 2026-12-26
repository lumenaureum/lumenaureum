import base64
import hashlib
import json
import os
import re
import sys
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag
from latens_arca import absoluta, asset

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import arca

V = json.loads((Path(ROOT) / "tests" / "vectors" / "arca-v2-files.json").read_text(encoding="utf-8"))
V1 = json.loads((Path(ROOT) / "tests" / "vectors" / "arca-v1.json").read_text(encoding="utf-8"))
V1X = json.loads((Path(ROOT) / "tests" / "vectors" / "arca-v1-extra.json").read_text(encoding="utf-8"))
F = V["file"]
WORDS = "aloe cable cargo calm cane cape card carol carry carve"
CSV = b"\xef\xbb\xbfClient name,Email\r\nThe Sample Family,ana@example.com\r\n"

def _file(tail=None):
    return arca.files_page() + (F["tail"] if tail is None else tail).encode("utf-8")

def _vector_file(tail=None):

    return (F["page"] + (F["tail"] if tail is None else tail)).encode("utf-8")

def test_the_vectors_name_this_format():
    assert V["kdf"]["name"] == absoluta.KDF == "pbkdf2-sha512" and V["kdf"]["rounds"] == absoluta.ROUNDS == 600000
    assert V["associated_data"] == absoluta.FILES_AD + "<block name>" == "lumen-aureum-files:<block name>"
    assert F["head"] == dict(laa=2, kind="files", id=F["head"]["id"], salt=F["head"]["salt"], kdf="pbkdf2-sha512",
                             rounds=600000, count=2)
    assert list(F["head"]) == ["laa", "kind", "id", "salt", "kdf", "rounds", "count"]
    assert list(F["manifest"]) == ["v", "kind", "title", "items"] and F["manifest"]["v"] == 2
    assert all(list(it) == ["n", "t", "s", "sha"] for it in F["manifest"]["items"])
    assert [(it["n"], it["t"]) for it in F["manifest"]["items"]] == [("clients.csv", "text/csv"),
                                                                     ("client-1.json", "application/json")]
    assert absoluta.FILE_TYPES == {"text/csv": ".csv", "application/json": ".json"}
    assert len(V["invalid"]) >= 30

def test_the_key_is_the_photo_files_key():
    from plugins import gallery as G
    h = F["head"]
    raw = hashlib.pbkdf2_hmac("sha512", G.norm_codeword(F["passphrase"]).encode(),
                              G.key_bytes(h["salt"]) + h["id"].encode("ascii"), 600000, 32)
    assert raw.hex() == F["key_hex"] == absoluta.key(F["passphrase"], h["salt"], h["id"]).hex()
    assert absoluta.key("  " + F["passphrase"].upper() + " ", h["salt"], h["id"]).hex() == F["key_hex"]

def test_the_blocks_are_aes_256_gcm_with_this_kinds_associated_data():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    aes = AESGCM(bytes.fromhex(F["key_hex"]))
    for b in F["blocks"]:
        nonce = bytes.fromhex(b["nonce_hex"])
        plain = base64.b64decode(b["plain_b64"])
        sealed = nonce + aes.encrypt(nonce, plain, ("lumen-aureum-files:" + b["name"]).encode())
        assert base64.b64encode(sealed).decode() == b["sealed_b64"]
        with pytest.raises(InvalidTag):
            aes.decrypt(nonce, base64.b64decode(b["sealed_b64"])[12:], ("lumen-aureum-gallery:" + b["name"]).encode())
    assert [base64.b64decode(b["plain_b64"]) for b in F["blocks"][1:]] == [base64.b64decode(x) for x in F["files_b64"]]
    man = json.loads(base64.b64decode(F["blocks"][0]["plain_b64"]))
    assert man == F["manifest"]
    for it, b in zip(man["items"], F["files_b64"]):
        assert it["s"] == len(base64.b64decode(b)) and it["sha"] == hashlib.sha384(base64.b64decode(b)).hexdigest()

def test_the_complete_file_has_its_fingerprint_and_opens():
    data = _vector_file()
    assert len(data) == F["file_len"] and hashlib.sha384(data).hexdigest() == F["fingerprint"] == absoluta.fingerprint(data)
    assert absoluta.fp_groups(F["fingerprint"]) == F["groups"] and absoluta.fp_short(F["fingerprint"]) == F["short"]
    head, blocks, at = absoluta.parse_files(data)
    assert head == F["head"] and at == len(F["page"].encode("utf-8")) and list(blocks) == ["laa-m", "laa-0", "laa-1"]
    man, files = absoluta.open_files(data, F["passphrase"])
    assert man == F["manifest"] and files == [base64.b64decode(x) for x in F["files_b64"]]
    page = F["page"]
    assert page.startswith("<!DOCTYPE html>") and page.endswith("</script>\n") and '<script id="laa-' not in page
    assert absoluta.CSP_TAG in page and "<title>Sealed file</title>" in page and page.count("Content-Security-Policy") == 1

def test_the_page_today_opens_the_vector_blocks():
    data = _file()
    absoluta.check_files_static(data, arca.files_page())
    assert absoluta.open_files(data, F["passphrase"].upper())[1] == [base64.b64decode(x) for x in F["files_b64"]]

def test_the_apps_writer_makes_exactly_the_complete_file(monkeypatch):

    import secrets
    monkeypatch.setattr(arca, "files_page", lambda: F["page"].encode("utf-8"))
    monkeypatch.setattr(absoluta, "_need_generated", lambda p: None)
    b64u = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    head, man = F["head"], F["manifest"]
    nonces = {b["name"]: bytes.fromhex(b["nonce_hex"]) for b in F["blocks"]}
    draws = [b64u(head["salt"]), b64u(head["id"])] + [nonces["laa-%d" % i] for i in range(head["count"])] + [nonces["laa-m"]]
    monkeypatch.setattr(secrets, "token_bytes", lambda n: draws.pop(0))
    files = [(it["n"], it["t"], base64.b64decode(b)) for it, b in zip(man["items"], F["files_b64"])]
    a = arca.build_files(files, F["passphrase"], title=man["title"])
    assert not draws and a.data == _vector_file() and a.fingerprint == F["fingerprint"]
    assert (a.id, a.part, a.parts, a.count) == (head["id"], 1, 1, 2)

@pytest.mark.parametrize("v", V["invalid"], ids=lambda v: v["name"])
def test_every_invalid_file_is_refused_where_the_vector_says(v):
    data = _vector_file(v["tail"])
    if v["refused"] == "layout":
        with pytest.raises(ValueError):
            absoluta.parse_files(data)
        with pytest.raises(ValueError):
            absoluta.check_files_static(data, arca.files_page())
    else:
        absoluta.parse_files(data)
    if v["refused"] == "tag":
        with pytest.raises(InvalidTag):
            absoluta.open_files(data, F["passphrase"])
    elif v["refused"] == "check":
        with pytest.raises(ValueError) as e:
            absoluta.open_files(data, F["passphrase"])
        assert not isinstance(e.value, InvalidTag)
    else:
        with pytest.raises(ValueError):
            absoluta.open_files(data, F["passphrase"])

def test_the_generator_reproduces_the_vectors(tmp_path):
    import subprocess
    out = tmp_path / "v.json"
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "make_arca_vectors.py"), "--files", "--out", str(out)],
                   check=True, timeout=300, capture_output=True)
    again = json.loads(out.read_text(encoding="utf-8"))
    for k in ("passphrase", "key_hex", "head", "blocks", "tail", "manifest", "files_b64"):
        assert again["file"][k] == F[k], k
    if again["file"]["page"] == F["page"]:
        assert again == V
    assert [(v["name"], v["refused"], v["code"], v["page"]) for v in again["invalid"]] == \
           [(v["name"], v["refused"], v["code"], v["page"]) for v in V["invalid"]]

def test_a_photo_reader_refuses_every_file_of_this_kind():

    for tail in [F["tail"]] + [v["tail"] for v in V["invalid"]]:
        data = _vector_file(tail)
        with pytest.raises((ValueError, InvalidTag)):
            absoluta.open(data, F["passphrase"])
    photo_form = next(v for v in V["invalid"] if v["name"] == "header-photo-form")
    data = _vector_file(photo_form["tail"])
    absoluta.parse(data)
    with pytest.raises(InvalidTag):
        absoluta.open(data, F["passphrase"])
    with pytest.raises(ValueError):
        absoluta.parse(_vector_file())
    with pytest.raises(ValueError):
        absoluta.check_static(_vector_file(), arca.page_prefix())

def test_this_kinds_reader_refuses_every_photo_file():
    photos = arca.page_prefix() + V1["file"]["tail"].encode()
    absoluta.open(photos, V1["file"]["passphrase"])
    with pytest.raises(ValueError):
        absoluta.parse_files(photos)
    with pytest.raises(ValueError):
        absoluta.open_files(photos, V1["file"]["passphrase"])
    for v in V1X["invalid"]:
        with pytest.raises((ValueError, InvalidTag)):
            absoluta.open_files((V1X["file"]["page"] + v["tail"]).encode("utf-8"), V1X["file"]["passphrase"])

    h = V1["file"]["head"]
    head = json.dumps(dict(laa=2, kind="files", id=h["id"], salt=h["salt"], kdf=h["kdf"], rounds=h["rounds"],
                           count=h["count"]), separators=(",", ":"))
    tail = re.sub(r'<script id="laa-head" type="application/json">[^<]*</script>\n',
                  '<script id="laa-head" type="application/json">%s</script>\n' % head, V1["file"]["tail"], count=1)
    data = arca.files_page() + tail.encode()
    absoluta.parse_files(data)
    with pytest.raises(InvalidTag):
        absoluta.open_files(data, V1["file"]["passphrase"])

def test_the_photo_page_takes_only_the_photo_kind():

    assert absoluta.FORMAT == 1 and absoluta._HEAD.pattern.startswith(rb'<script id="laa-head" type="application/json">(\{"laa":1,')
    js = (Path(ROOT) / "plugins" / "gallery_assets" / "arca.js").read_text()
    assert "lumen-aureum-files" not in js and "h.laa === 1 ? h : null" in js
    js = (Path(ROOT) / "plugins" / "gallery_assets" / "arca_files.js").read_text()
    assert "lumen-aureum-gallery" not in js and "h.laa === 2 ? h : null" in js

def test_both_pages_carry_the_librarys_reader_and_decrypt_nothing_themselves():
    reader = asset("absoluta-reader.js").decode()
    for name, page in (("arca.js", arca.page_prefix()), ("arca_files.js", arca.files_page())):
        assert page.decode().count(reader) == 1
        own = (Path(ROOT) / "plugins" / "gallery_assets" / name).read_text()
        for word in ("subtle.", "PBKDF2", "AES-GCM", "SHA-384", "atob("):
            assert word not in own, (name, word)

def test_the_page_says_what_is_true_when_no_script_runs():

    for name, page in (("arca", arca.page_prefix().decode()), ("arca_files", arca.files_page().decode())):
        still = page.split("<body>", 1)[1].split("<script", 1)[0]
        assert "Save this file to your computer first, then open it. It may not open on a phone." in still, name
        assert "Opening your sealed file" not in still, name
        assert page.count('say("", "Opening your sealed file...");') == 1, name

def test_a_made_file_opens_and_is_static():
    a = arca.build_files([("clients.csv", "text/csv", CSV)], WORDS, title="Client list")
    absoluta.check_files_static(a.data, arca.files_page())
    man, files = absoluta.open_files(a.data, "  ALOE cable  cargo calm cane cape card carol carry carve ")
    assert files == [CSV] and man["title"] == "Client list" and man["items"][0]["n"] == "clients.csv"
    assert a.fingerprint == hashlib.sha384(a.data).hexdigest() and a.count == 1
    head = absoluta.parse_files(a.data)[0]
    assert list(head) == ["laa", "kind", "id", "salt", "kdf", "rounds", "count"] and head["laa"] == 2
    clear = a.data[a.data.index(b'<script id="laa-head"'):]
    assert b"Client list" not in a.data and b"clients.csv" not in a.data and b"Sample Family" not in a.data
    assert re.fullmatch(rb'(<script id="laa-[a-z0-9-]+" type="application/(json|octet-stream)">[^<]*</script>\n)+', clear)

def test_every_file_has_its_own_key():
    a = arca.build_files([("clients.csv", "text/csv", CSV)], WORDS)
    b = arca.build_files([("clients.csv", "text/csv", CSV)], WORDS)
    ha, hb = absoluta.parse_files(a.data)[0], absoluta.parse_files(b.data)[0]
    assert ha["salt"] != hb["salt"] and ha["id"] != hb["id"] and a.data != b.data

def test_a_wrong_or_empty_passphrase_opens_nothing():
    a = arca.build_files([("clients.csv", "text/csv", CSV)], WORDS)
    with pytest.raises(InvalidTag):
        absoluta.open_files(a.data, WORDS + " extra")
    with pytest.raises(ValueError):
        absoluta.open_files(a.data, "   ")
    with pytest.raises(ValueError):
        arca.build_files([("clients.csv", "text/csv", CSV)], " \u200b ")

@pytest.mark.parametrize("files", [
    [],
    [("clients.csv", "text/html", CSV)],
    [("clients.csv", "application/octet-stream", CSV)],
    [("clients.html", "text/csv", CSV)],
    [(".csv", "text/csv", CSV)],
    [("../clients.csv", "text/csv", CSV)],
    [("a/b.csv", "text/csv", CSV)],
    [("a\\b.csv", "text/csv", CSV)],
    [(".hidden.csv", "text/csv", CSV)],
    [("rtl\u202evsc.csv", "text/csv", CSV)],
    [("x" * 300 + ".csv", "text/csv", CSV)],
    [("clients.csv", "text/csv", b"")],
    [("clients.csv", "text/csv", "text, not bytes")],
    [("a.csv", "text/csv", CSV), ("A.CSV", "text/csv", CSV)],
    [("client-1.csv", "application/json", b"{}")],
    [("client-1.json", "text/csv", CSV)],
    [(".json", "application/json", b"{}")],
], ids=lambda f: repr(f)[:40])
def test_the_writer_refuses_what_the_format_cant_carry(files):
    with pytest.raises(ValueError):
        arca.build_files(files, WORDS)

def test_the_writer_caps_the_count_and_size(monkeypatch):
    with pytest.raises(ValueError):
        arca.build_files([("f%d.csv" % i, "text/csv", b"x") for i in range(absoluta.FILES_COUNT_MAX + 1)], WORDS)
    monkeypatch.setattr(absoluta, "FILES_BYTES_MAX", 10)
    with pytest.raises(ValueError):
        arca.build_files([("a.csv", "text/csv", b"x" * 11)], WORDS)

def test_the_page_carries_the_gallery_passphrase_block_and_nothing_to_escape():
    v = (Path(ROOT) / "plugins" / "gallery_assets" / "viewer.html").read_text()
    block = v[v.index("// passphrase.js begin\n"):v.index("// passphrase.js end\n") + len("// passphrase.js end\n")]
    js = arca.files_script()
    assert js.count(block) == 1 and "const normWord" in js
    assert not re.search(r"</script|<!--", js, re.I) and "fetch(" not in js and "XMLHttpRequest" not in js
    page = arca.files_page().decode()
    assert page.count("<script") == 1 and "connect-src" not in page and "http://" not in page.split("<style>")[0]
    assert "lumen-aureum-files:" in js and "Save " in js

def test_a_page_that_would_hold_a_block_tag_or_another_policy_is_refused(monkeypatch):
    real = arca.viewer_css
    monkeypatch.setattr(arca, "viewer_css", lambda: real() + '/* <script id="laa-head" */')
    with pytest.raises(RuntimeError):
        arca.files_page()
    monkeypatch.setattr(arca, "viewer_css", lambda: real() + "/* connect-src */")
    with pytest.raises(RuntimeError):
        arca.files_page()

def test_a_copy_with_crlf_line_endings_still_parses_but_is_not_the_letters_file():
    a = arca.build_files([("clients.csv", "text/csv", CSV)], WORDS)
    crlf = a.data.replace(b"\n", b"\r\n")
    assert absoluta.open_files(crlf, WORDS)[1] == [CSV]
    assert absoluta.fingerprint(crlf) != a.fingerprint

def test_a_json_file_round_trips_with_its_type():

    body = '{"households": [{"id": 7, "name": "The Sample Family"}]}'.encode()
    a = arca.build_files([("client-7.json", "application/json", body)], WORDS, title="Everything held about you")
    man, files = absoluta.open_files(a.data, WORDS)
    assert files == [body] and man["items"][0]["t"] == "application/json" and man["items"][0]["n"] == "client-7.json"
    assert b"Sample Family" not in a.data and b"client-7" not in a.data

