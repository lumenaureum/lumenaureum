import base64
import io
import json
import os
import sys
import zipfile
from pathlib import Path

import pytest
from latens_arca import absoluta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import arca

sync_api = pytest.importorskip("playwright.sync_api")
WORDS = "bunny cadet river canal cameo quiet cedar aloe cable cargo"

def jpeg(w, h, c):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (w, h), c).save(b, "JPEG", quality=90)
    return b.getvalue()

@pytest.fixture(scope="module")
def photos():
    return [(f"photo {i}.jpg", jpeg(600 + 10 * i, 400, (40 * i, 120, 220 - 30 * i))) for i in range(3)]

@pytest.fixture(scope="module")
def browser():
    try:
        pw = sync_api.sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as e:
        pytest.skip(f"chromium is not available: {e}")
    yield b
    b.close()
    pw.stop()

def opened(browser, path):

    ctx = browser.new_context(accept_downloads=True)
    page = ctx.new_page()
    log = []
    page.on("request", lambda r: log.append(r.url))
    page.on("websocket", lambda w: log.append(w.url))
    page.goto(path.as_uri())
    page.wait_for_selector("#word")
    return ctx, page, log

def network(log, path):

    return [u for u in log if u != path.as_uri() and not u.startswith("blob:")]

def unlock(page, word):
    page.fill("#word", word)
    page.click("#open")

def test_open_view_save_offline(browser, photos, tmp_path):
    a = arca.build_arca(photos, WORDS, title="Sample title")
    path = tmp_path / "Sealed photos.html"
    path.write_bytes(a.data)
    ctx, page, log = opened(browser, path)
    try:
        assert page.title() == "Sealed photos"
        assert page.locator("#fp, #fpline, #fphex").count() == 0
        assert a.fingerprint not in page.content() and "ingerprint" not in page.inner_text("body")
        assert page.is_hidden("#part")
        unlock(page, "Bunny Cadet river  canal cameo quiet cedars aloe cable cargo")
        page.wait_for_function("() => document.getElementById('msgerr').textContent.includes(\"That passphrase doesn't open this file\")")
        assert "Type the passphrase from your letter." in page.text_content("#msgerr")
        assert page.locator(".cell").count() == 0
        unlock(page, "  BUNNY cadet river  canal cameo quiet cedar aloe cable cargo ")
        page.wait_for_function("() => document.querySelectorAll('.cell').length === 3", timeout=30000)
        assert page.text_content("#title") == "Sample title"
        assert "3 photos" in page.text_content("#meta")
        assert page.is_hidden("#safari")
        page.wait_for_function("() => document.querySelectorAll('.cell img.on').length === 3", timeout=30000)
        page.click('.cell[data-i="1"]')
        page.wait_for_selector("#big.on", timeout=30000)
        assert page.text_content("#count") == "2 / 3"
        with page.expect_download() as dl:
            page.click("#dl")
        assert dl.value.suggested_filename == "photo 1.jpg"
        assert open(dl.value.path(), "rb").read() == photos[1][1]
        page.keyboard.press("Escape")
        with page.expect_download() as dl:
            page.click("#dlallb")
        assert dl.value.suggested_filename == "Photos.zip"
        with zipfile.ZipFile(dl.value.path()) as z:
            assert z.testzip() is None
            assert [(i.filename, i.compress_type) for i in z.infolist()] == [(n, zipfile.ZIP_STORED) for n, _ in photos]
            assert [z.read(n) for n, _ in photos] == [b for _, b in photos]
        assert network(log, path) == []
        csp = page.evaluate("document.querySelector('meta[http-equiv=\"Content-Security-Policy\"]').content")
        assert csp == absoluta.CSP
    finally:
        ctx.close()

def test_no_request_even_when_the_page_tries(browser, photos, tmp_path):

    import http.server
    import threading
    hits = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        do_POST = do_GET

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    path = tmp_path / "s.html"
    path.write_bytes(arca.build_arca(photos[:1], WORDS).data)
    ctx, page, log = opened(browser, path)
    try:
        got = page.evaluate("""async (base) => { const out = [];
          try { await fetch(base + '/fetch'); out.push('fetch'); } catch (e) {}
          try { navigator.sendBeacon(base + '/beacon', 'x'); } catch (e) {}
          const i = new Image(); i.src = base + '/img.png';
          await new Promise(r => { i.onload = i.onerror = r; setTimeout(r, 1500); });
          const f = document.createElement('iframe'); f.src = base + '/frame'; document.body.append(f);
          await new Promise(r => setTimeout(r, 1000));
          return out; }""", base)
        assert got == []
        assert hits == []
    finally:
        ctx.close()
        srv.shutdown()

def test_crlf_copy_still_opens(browser, photos, tmp_path):
    a = arca.build_arca(photos[:2], WORDS)
    path = tmp_path / "crlf.html"
    path.write_bytes(a.data.replace(b"\n", b"\r\n"))
    ctx, page, log = opened(browser, path)
    try:
        unlock(page, WORDS)
        page.wait_for_function("() => document.querySelectorAll('.cell').length === 2", timeout=30000)
        page.click('.cell[data-i="0"]')
        with page.expect_download() as dl:
            page.click("#dl")
        assert open(dl.value.path(), "rb").read() == photos[0][1]
        assert network(log, path) == []
    finally:
        ctx.close()

def test_each_part_opens_alone(browser, photos, tmp_path):
    one = len(arca.build_arca(photos[:1], WORDS).data)
    each = max(len(b) for _, b in photos)
    parts = arca.build_set(photos, WORDS, ceiling=one + 2 * (4 * each // 3 + 100))
    assert len(parts) == 2
    k = 0
    for a in parts:
        path = tmp_path / f"part{a.part}.html"
        path.write_bytes(a.data)
        ctx, page, log = opened(browser, path)
        try:
            assert page.text_content("#part") == f"Part {a.part} of 2"
            assert page.locator("#fp").count() == 0
            unlock(page, WORDS)
            page.wait_for_function(f"() => document.querySelectorAll('.cell').length === {a.count}", timeout=30000)
            assert f"Part {a.part} of 2" in page.text_content("#meta")
            with page.expect_download() as dl:
                page.click("#dlallb")
            assert dl.value.suggested_filename == f"Photos - part {a.part} of 2.zip"
            with zipfile.ZipFile(dl.value.path()) as z:
                assert [z.read(i) for i in z.namelist()] == [b for _, b in photos[k:k + a.count]]
            k += a.count
            assert network(log, path) == []
        finally:
            ctx.close()
    assert k == len(photos)

VECTORS = json.loads((Path(ROOT) / "tests" / "vectors" / "arca-v1.json").read_text())

def vector_file():

    return arca.page_prefix() + VECTORS["file"]["tail"].encode()

def test_the_vectors_open_in_the_browser(browser, tmp_path):

    F = VECTORS["file"]
    data = vector_file()
    path = tmp_path / "Sealed photos.html"
    path.write_bytes(data)
    want = [base64.b64decode(b) for b in F["photos_b64"]]
    ctx, page, log = opened(browser, path)
    try:
        hx = page.evaluate("""async (b64) => { const raw = atob(b64); const u = new Uint8Array(raw.length);
          for (let i = 0; i < raw.length; i++) u[i] = raw.charCodeAt(i);
          return [...new Uint8Array(await crypto.subtle.digest('SHA-384', u))].map(b => b.toString(16).padStart(2, '0')).join(''); }""",
                           base64.b64encode(data).decode())
        assert hx == absoluta.fingerprint(data) and len(hx) == 96
        unlock(page, F["passphrase"].upper())
        page.wait_for_function("() => document.querySelectorAll('.cell').length === 2", timeout=30000)
        assert page.text_content("#title") == F["manifest"]["title"]
        for i, b in enumerate(want):
            page.click('.cell[data-i="%d"]' % i)
            page.wait_for_selector("#big.on", timeout=30000)
            with page.expect_download() as dl:
                page.click("#dl")
            assert dl.value.suggested_filename == F["manifest"]["items"][i]["n"]
            assert open(dl.value.path(), "rb").read() == b
            page.keyboard.press("Escape")
        assert network(log, path) == []
    finally:
        ctx.close()

def test_the_browser_derives_the_vector_keys(browser, tmp_path):

    path = tmp_path / "v.html"
    path.write_bytes(vector_file())
    ctx, page, log = opened(browser, path)
    try:
        got = page.evaluate(r"""async (vs) => { const out = [];
          for (const v of vs) {
            const s = v.salt.replace(/-/g, '+').replace(/_/g, '/'); const raw = atob(s + '==='.slice((s.length + 3) % 4));
            const salt = new Uint8Array([...raw].map(c => c.charCodeAt(0)).concat([...new TextEncoder().encode(v.id)]));
            const w = v.passphrase.normalize('NFKC').replace(/[\u200b-\u200d\u2060\ufeff\u00ad]/g, '')
              .replace(/[\x00-\x1f\x7f-\x9f\s\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+/g, ' ').trim().toLowerCase();
            const base = await crypto.subtle.importKey('raw', new TextEncoder().encode(w), 'PBKDF2', false, ['deriveBits']);
            const bits = await crypto.subtle.deriveBits({name: 'PBKDF2', hash: 'SHA-512', salt, iterations: 600000}, base, 256);
            out.push([w, [...new Uint8Array(bits)].map(b => b.toString(16).padStart(2, '0')).join('')]);
          } return out; }""", VECTORS["kdf"]["vectors"])
        assert got == [[v["normalized"], v["key_hex"]] for v in VECTORS["kdf"]["vectors"]]
    finally:
        ctx.close()

@pytest.mark.parametrize("change", ["old kdf", "rounds", "old fingerprint"])
def test_an_older_or_changed_header_is_refused_plainly(browser, tmp_path, change):

    data = vector_file()
    if change == "old kdf":
        data = data.replace(b'"kdf":"pbkdf2-sha512"', b'"kdf":"pbkdf2-sha256"')
    elif change == "rounds":
        data = data.replace(b'"rounds":600000', b'"rounds":1000')
    path = tmp_path / "x.html"
    if change == "old fingerprint":
        data = data + ('<script id="laa-fp" type="application/json">{"fp":"K7QM-2XRT-9FWD-H3PA-C8NE","sha384":"%s"}'
                       '</script>\n' % ("0" * 96)).encode()
        path.write_bytes(data)
        ctx = browser.new_context()
        page = ctx.new_page()
        try:
            page.goto(path.as_uri())
            page.wait_for_selector("#word")
            assert page.locator("#fpline, #fp").count() == 0 and "K7QM" not in page.inner_text("body")
        finally:
            ctx.close()
        return
    path.write_bytes(data)
    ctx = browser.new_context()
    page = ctx.new_page()
    try:
        page.goto(path.as_uri())
        page.wait_for_function("() => document.getElementById('msgerr').textContent.includes(\"This file can't be opened\")")
        assert page.locator("#word").count() == 0
    finally:
        ctx.close()

def test_safari_is_told_to_allow_downloads(browser, photos, tmp_path):

    path = tmp_path / "s.html"
    path.write_bytes(arca.build_arca(photos[:1], WORDS).data)
    ua = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 "
          "Safari/605.1.15")
    ctx = browser.new_context(user_agent=ua)
    ctx.add_init_script("Object.defineProperty(Navigator.prototype, 'vendor', {get: () => 'Apple Computer, Inc.'});")
    page = ctx.new_page()
    try:
        page.goto(path.as_uri())
        page.wait_for_selector("#word")
        assert page.is_hidden("#safari")
        unlock(page, WORDS)
        page.wait_for_function("() => document.querySelectorAll('.cell').length === 1", timeout=30000)
        assert page.is_visible("#safari")
        assert page.text_content("#safari") == "If Safari asks whether to allow downloads, choose Allow."
    finally:
        ctx.close()

def test_a_fourteen_word_passphrase_opens_it(browser, photos, tmp_path):

    w = absoluta.new_passphrase(14)
    a = arca.build_arca(photos[:1], w)
    path = tmp_path / "Sealed photos.html"
    path.write_bytes(a.data)
    ctx, page, log = opened(browser, path)
    try:
        unlock(page, "  " + w.upper().replace(" ", "   ") + " ")
        page.wait_for_function("() => document.querySelectorAll('.cell').length === 1", timeout=30000)
        assert network(log, path) == []
    finally:
        ctx.close()

