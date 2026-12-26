import base64
import hashlib
import io
import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import arca
from cryptography.exceptions import InvalidTag
from latens_arca import absoluta, asset, linkfiles

WORDS = "Bunny Cadet  river canal cameo quiet cedar aloe cable cargo"
CLIENT = "The Sample Family"

def jpeg(w=400, h=300, c=(20, 90, 200)):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (w, h), c).save(b, "JPEG", quality=90)
    return b.getvalue()

@pytest.fixture(scope="module")
def photos():
    return [(f"{CLIENT} - wedding {i}.jpg", jpeg(400 + i, 300, (30 * i, 90, 200 - 20 * i))) for i in range(4)]

@pytest.fixture(scope="module")
def made(photos):
    return arca.build_arca(photos, WORDS, title=CLIENT)

def test_round_trip(made, photos):
    man, got = absoluta.open(made.data, "  bunny cadet RIVER canal cameo quiet cedar aloe CABLE  cargo ")
    assert got == [b for _, b in photos]
    assert [it["n"] for it in man["items"]] == [n for n, _ in photos]
    assert [it["s"] for it in man["items"]] == [len(b) for _, b in photos]
    assert [(it["w"], it["h"]) for it in man["items"]] == [(400 + i, 300) for i in range(4)]
    assert [it["sha"] for it in man["items"]] == [hashlib.sha384(b).hexdigest() for _, b in photos]
    assert (man["part"], man["parts"], man["set"], man["title"]) == (1, 1, made.set_id, CLIENT)
    assert made.count == 4 and (made.part, made.parts) == (1, 1)

def test_header_holds_only_format_numbers(made, photos):
    head, blocks, _ = absoluta.parse(made.data)
    assert set(head) == {"laa", "part", "parts", "id", "salt", "kdf", "rounds", "count"}
    assert head == dict(laa=1, part=1, parts=1, id=made.id, salt=head["salt"], kdf="pbkdf2-sha512", rounds=600000,
                        count=4)
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", head["salt"]) and len(base64.urlsafe_b64decode(head["salt"] + "=")) == 32
    assert re.fullmatch(r"[A-Za-z0-9_-]{22}", head["id"])
    assert made.set_id not in made.data.decode()
    text = made.data.decode("utf-8")
    for s in (CLIENT, "Sample", "wedding", WORDS, "bunny cadet", *(n for n, _ in photos)):
        assert s not in text and s.lower() not in text.lower()

def test_fresh_salt_and_id_every_file(photos):
    a, b = arca.build_arca(photos[:1], WORDS), arca.build_arca(photos[:1], WORDS)
    ha, hb = absoluta.parse(a.data)[0], absoluta.parse(b.data)[0]
    assert ha["salt"] != hb["salt"] and ha["id"] != hb["id"] and a.fingerprint != b.fingerprint

def _swap(data, x, y):
    head, blocks, _ = absoluta.parse(data)
    bx, by = (base64.b64encode(blocks[n]) for n in (x, y))
    out = data.replace(bx, b"@X@").replace(by, bx).replace(b"@X@", by)
    assert out != data
    return out

@pytest.mark.parametrize("x,y", [("laa-0", "laa-1"), ("laa-m", "laa-2")])
def test_swapped_blocks_fail(made, x, y):
    with pytest.raises(InvalidTag):
        absoluta.open(_swap(made.data, x, y), WORDS)

def test_reordered_block_lines_refused(made):
    head, blocks, _ = absoluta.parse(made.data)
    l0 = b'<script id="laa-0" type="application/octet-stream">' + base64.b64encode(blocks["laa-0"]) + b"</script>\n"
    l1 = b'<script id="laa-1" type="application/octet-stream">' + base64.b64encode(blocks["laa-1"]) + b"</script>\n"
    moved = made.data.replace(l0 + l1, l1 + l0)
    assert moved != made.data
    with pytest.raises(ValueError):
        absoluta.check_static(moved, arca.page_prefix())

def test_block_from_another_file_fails(made, photos):
    other = arca.build_arca(photos, WORDS)
    b_other = base64.b64encode(absoluta.parse(other.data)[1]["laa-0"])
    b_mine = base64.b64encode(absoluta.parse(made.data)[1]["laa-0"])
    with pytest.raises(InvalidTag):
        absoluta.open(made.data.replace(b_mine, b_other), WORDS)

def test_fingerprint_is_the_sha384_of_the_whole_file(made):

    assert made.fingerprint == hashlib.sha384(made.data).hexdigest() == absoluta.fingerprint(made.data)
    assert re.fullmatch(r"[0-9a-f]{96}", made.fingerprint)
    assert b"laa-fp" not in made.data and made.fingerprint.encode() not in made.data
    assert made.data.endswith(b"</script>\n") and made.data.rindex(b'<script id="laa-3"') > made.data.rindex(b"laa-m")
    pos = made.data.rindex(b"</script>\n") - 30
    changed = made.data[:pos] + (b"A" if made.data[pos:pos + 1] != b"A" else b"B") + made.data[pos + 1:]
    assert absoluta.fingerprint(changed) != made.fingerprint
    for extra in (b"x", b"\n", b'<script id="laa-fp" type="application/json">{}</script>\n'):
        with pytest.raises(ValueError):
            absoluta.check_static(made.data + extra, arca.page_prefix())

def test_fingerprint_groups_and_short_form(made):
    g = absoluta.fp_groups(made.fingerprint)
    assert len(g) == 12 and all(re.fullmatch(r"[0-9a-f]{8}", x) for x in g) and "".join(g) == made.fingerprint
    assert absoluta.fp_groups(made.fingerprint.upper()) == g
    assert made.short == absoluta.fp_short(made.fingerprint) == g[0] + " " + g[1]
    assert made.fingerprint.startswith(made.short.replace(" ", ""))
    for bad in ("", "0" * 64, "0" * 95, "g" * 96, "0" * 97):
        with pytest.raises(ValueError):
            absoluta.fp_groups(bad)

def test_wrong_passphrase_fails(made):
    with pytest.raises(InvalidTag):
        absoluta.open(made.data, "bunny cadet river canal cameo quiet cedars aloe cable cargo")
    with pytest.raises(ValueError):
        absoluta.open(made.data, "   ")

def test_key_is_pbkdf2_sha512_and_galleries_keep_sha256():

    import hashlib as h
    from plugins import gallery as G
    vec = json.loads((Path(ROOT) / "tests" / "vectors" / "gallery-codeword.json").read_text())
    assert vec["rounds"] == linkfiles.ROUNDS == absoluta.ROUNDS == 600000
    assert absoluta.KDF == "pbkdf2-sha512"
    for v in vec["vectors"]:
        assert G.norm_codeword(v["word"]) == v["normalized"]
        assert G.codeword_key(v["link_key"], v["gallery_id"], v["word"]) == v["key"]
        want = h.pbkdf2_hmac("sha512", v["normalized"].encode(), G.key_bytes(v["link_key"]) + v["gallery_id"].encode(),
                             600000, 32)
        assert absoluta.key(v["word"], v["link_key"], v["gallery_id"]) == want != G.key_bytes(v["key"])

def test_blocks_are_gallery_link_files(made):

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    head, blocks, _ = absoluta.parse(made.data)
    aes = AESGCM(absoluta.key(WORDS, head["salt"], head["id"]))
    for name, b in blocks.items():
        aes.decrypt(b[:12], b[12:], ("lumen-aureum-gallery:" + name).encode())
    assert list(blocks) == ["laa-m", "laa-0", "laa-1", "laa-2", "laa-3"]

def test_new_passphrase_is_ten_listed_words():
    from plugins import gallery as G
    seen = set()
    for _ in range(20):
        w = absoluta.new_passphrase()
        parts = w.split(" ")
        assert len(parts) == absoluta.WORDS == 10 and all(p in G.CODEWORD_SET for p in parts) and G.norm_codeword(w) == w
        seen.add(w)
    assert len(seen) == 20

def test_policy_allows_no_connection(made):
    text = made.data.decode()
    metas = re.findall(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', text)
    assert metas == [absoluta.CSP]
    assert absoluta.CSP == ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src blob:; "
                        "font-src data:; base-uri 'none'; form-action 'none'")
    assert "connect-src" not in text and "sha256-" not in text.split("<script")[0] and "sha384-" not in text.split("<script")[0]
    js = arca.viewer_script()
    for word in ("fetch", "XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource", "importScripts", "navigator.share",
                 "localStorage", "sessionStorage", "seen.php", "picks", "draft", "orders", "http:", "https:"):
        assert word not in js, word

def test_page_script_needs_no_escaping(made):
    js = arca.viewer_script()
    assert "\r" not in made.data.decode() and "\r" not in js
    assert not re.search(r"</script|<!--|<script", js, re.I)
    page = arca.page_prefix().decode()
    assert page.count("<script>") == 1 and page.endswith(js + "</script>\n")

def test_one_source_with_the_gallery_page():
    v = (Path(ROOT) / "plugins" / "gallery_assets" / "viewer.html").read_text()
    js, page = arca.viewer_script(), arca.page_prefix().decode()
    block = asset("passphrase.js").decode()
    assert block in js and block in v
    assert v[v.index("<style>\n") + 8:v.index("</style>")] in page
    assert "<title>Sealed photos</title>" in page

def test_clear_html_is_static(made, photos):
    absoluta.check_static(made.data, arca.page_prefix())
    head_at = made.data.index(b'<script id="laa-head"')
    assert made.data[:head_at] == arca.page_prefix()
    assert arca.build_arca(photos[:1], absoluta.new_passphrase()).data[:head_at] == arca.page_prefix()
    clear = re.sub(rb'<script id="laa-(?:m|\d+)" type="application/octet-stream">[A-Za-z0-9+/=]*</script>\n', b"",
                   made.data[head_at:])
    clear = re.sub(rb'<script id="laa-head" type="application/json">\{[^<]*\}</script>\n', b"", clear)
    assert clear == b""
    for bad in (made.data.replace(b"<title>Sealed photos</title>", b"<title>The Sample Family</title>"),
                made.data.replace(b'"kdf":"pbkdf2-sha512"', b'"kdf":"pbkdf2-sha512","who":"Sam"'),
                made.data.replace(b'"kdf":"pbkdf2-sha512"', b'"kdf":"pbkdf2-sha256"'),
                made.data.replace(b'"rounds":600000', b'"rounds":1000'),
                made.data[:head_at] + b"<p>Sam</p>\n" + made.data[head_at:]):
        with pytest.raises(ValueError):
            absoluta.check_static(bad, arca.page_prefix())

def test_theme_font_is_embedded_as_data():
    a = arca.build_arca([("a.jpg", jpeg())], WORDS, font="elegant")
    page = a.data.decode()
    assert 'class="f-elegant"' in page and "url(data:font/woff2;base64," in page
    absoluta.check_static(a.data, arca.page_prefix("elegant"))
    with pytest.raises(ValueError):
        arca.page_prefix("own")

def test_refuses_what_is_not_a_jpeg():
    with pytest.raises(ValueError):
        arca.build_arca([("a.png", b"\x89PNG\r\n\x1a\n" + b"0" * 100)], WORDS)
    with pytest.raises(ValueError):
        arca.build_arca([], WORDS)
    with pytest.raises(ValueError):
        arca.build_arca([("a.jpg", jpeg())], WORDS, part=2, parts=1)

def test_delivery_size():
    from PIL import Image
    big = jpeg(4000, 3000)
    d = arca.delivery_photo(big)
    with Image.open(io.BytesIO(d)) as im:
        assert im.size == (arca.ARCA_DELIVERY_EDGE, 2250) and not im.info.get("exif")
    small = jpeg(1200, 800)
    with Image.open(io.BytesIO(arca.delivery_photo(small))) as im:
        assert im.size == (1200, 800)
    assert arca.delivery_photo(big, full=True) is big
    assert arca.ARCA_DELIVERY_EDGE == 3000

def test_split_parts():
    MB = 1024 * 1024
    assert arca.split_parts([100 * MB] * 7, 300 * MB) == [[0, 1], [2, 3], [4, 5], [6]]
    assert arca.split_parts([10 * MB] * 3, 300 * MB) == [[0, 1, 2]]
    assert arca.split_parts([400 * MB, 1 * MB], 300 * MB) == [[0], [1]]
    sizes = [3 * MB + i * 7919 for i in range(150)]
    parts = arca.split_parts(sizes, 100 * MB)
    assert [i for p in parts for i in p] == list(range(150))
    for p in parts:
        assert arca.estimate_bytes([sizes[i] for i in p]) <= 100 * MB

def test_parts_each_open_alone(photos):
    one = len(arca.build_arca(photos[:1], WORDS).data)
    each = max(len(b) for _, b in photos)
    ceiling = one + 2 * (4 * each // 3 + 100)
    parts = arca.build_set(photos, WORDS, ceiling=ceiling)
    assert len(parts) >= 2
    got = []
    for k, a in enumerate(parts):
        assert len(a.data) <= ceiling
        assert (a.part, a.parts) == (k + 1, len(parts))
        man, ph = absoluta.open(a.data, WORDS)
        assert (man["part"], man["parts"], man["set"]) == (k + 1, len(parts), parts[0].set_id)
        got += ph
    assert got == [b for _, b in photos]
    assert len({a.id for a in parts}) == len(parts) and len({a.fingerprint for a in parts}) == len(parts)
    assert len({absoluta.parse(a.data)[0]["salt"] for a in parts}) == len(parts)

