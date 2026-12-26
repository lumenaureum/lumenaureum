import base64
import json
import os
import sys
from pathlib import Path

import pytest
from latens_arca import absoluta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import arca

sync_api = pytest.importorskip("playwright.sync_api")
WORDS = "bunny cadet river canal cameo quiet cedar aloe cable cargo"
V = json.loads((Path(ROOT) / "tests" / "vectors" / "arca-v2-files.json").read_text(encoding="utf-8"))
F = V["file"]
CSV = "\ufeffClient name,Email\r\nThe Sample Family,ana@example.com\r\nÉlodie Été,e@example.com\r\n".encode("utf-8")
WRONG = "That passphrase doesn't open this file"
CANT = "This file can't be opened"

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

def opened(browser, path, wait="#word"):
    ctx = browser.new_context(accept_downloads=True)
    page = ctx.new_page()
    log = []
    page.on("request", lambda r: log.append(r.url))
    page.on("websocket", lambda w: log.append(w.url))
    page.goto(path.as_uri())
    if wait:
        page.wait_for_selector(wait)
    return ctx, page, log

def network(log, path):
    return [u for u in log if u != path.as_uri() and not u.startswith("blob:")]

def unlock(page, word):
    page.fill("#word", word)
    page.click("#open")

def saves(page, n):
    page.wait_for_function(f"() => document.querySelectorAll('#dlall button.save').length === {n}", timeout=30000)
    return [b.text_content() for b in page.query_selector_all("#dlall button.save")]

def outcome(page):

    page.wait_for_function("""() => document.querySelectorAll('#dlall button.save').length > 0
        || document.getElementById('msgerr').textContent.includes("doesn't open this file")
        || document.getElementById('msgerr').textContent.includes("can't be opened")""", timeout=30000)
    err = page.text_content("#msgerr")
    if WRONG in err:
        return "passphrase"
    if CANT in err:
        return "damaged"
    return "opens"

def test_open_and_save_offline(browser, tmp_path):
    a = arca.build_files([("clients.csv", "text/csv", CSV)], WORDS, title="Client list")
    path = tmp_path / "Lumen Aureum clients (sealed).html"
    path.write_bytes(a.data)
    ctx, page, log = opened(browser, path)
    try:
        assert page.title() == "Sealed file"
        assert "Sample Family" not in page.content() and "clients.csv" not in page.inner_text("body")
        assert page.is_hidden("#dlall") and page.is_hidden("#keep")
        assert "Type the passphrase for this file." in page.text_content("#msgsay")
        unlock(page, "bunny cadet river canal cameo quiet cedars aloe cable cargo")
        page.wait_for_function("() => document.getElementById('msgerr').textContent.includes(\"%s\")" % WRONG)
        assert page.locator("#dlall button").count() == 0
        unlock(page, "  BUNNY cadet river  canal cameo quiet cedar Aloe cable cargo ")
        assert saves(page, 1) == ["Save clients.csv"]
        assert page.text_content("#title") == "Client list" and page.text_content("#meta") == "1 file"
        assert page.is_visible("#keep") and "no longer sealed" in page.text_content("#keep")
        assert page.is_hidden("#safari")
        assert "Sample Family" not in page.inner_text("body")
        with page.expect_download() as dl:
            page.click("#dlall button.save")
        assert dl.value.suggested_filename == "clients.csv"
        assert open(dl.value.path(), "rb").read() == CSV
        assert network(log, path) == []
        csp = page.evaluate("document.querySelector('meta[http-equiv=\"Content-Security-Policy\"]').content")
        assert csp == absoluta.CSP
    finally:
        ctx.close()

def test_the_vectors_open_in_the_browser(browser, tmp_path):

    path = tmp_path / "v.html"
    path.write_bytes(arca.files_page() + F["tail"].encode())
    ctx, page, log = opened(browser, path)
    try:
        unlock(page, F["passphrase"].upper())
        assert saves(page, 2) == ["Save clients.csv", "Save client-1.json"]
        assert page.text_content("#title") == F["manifest"]["title"] and page.text_content("#meta") == "2 files"
        for i, b in enumerate(F["files_b64"]):
            with page.expect_download() as dl:
                page.click('#dlall button[data-i="%d"]' % i)
            assert dl.value.suggested_filename == F["manifest"]["items"][i]["n"]
            assert open(dl.value.path(), "rb").read() == base64.b64decode(b)
        assert network(log, path) == []
    finally:
        ctx.close()

def test_the_complete_vector_file_opens_with_its_own_page(browser, tmp_path):
    path = tmp_path / "complete.html"
    path.write_bytes((F["page"] + F["tail"]).encode("utf-8"))
    ctx, page, log = opened(browser, path)
    try:
        unlock(page, F["passphrase"])
        assert saves(page, 2) == ["Save clients.csv", "Save client-1.json"]
        assert network(log, path) == []
    finally:
        ctx.close()

@pytest.mark.parametrize("v", V["invalid"], ids=lambda v: v["name"])
def test_every_invalid_file_does_what_the_vector_says_in_the_page(browser, tmp_path, v):

    path = tmp_path / "x.html"
    path.write_bytes(arca.files_page() + v["tail"].encode("utf-8"))
    ctx, page, log = opened(browser, path, wait=None)
    try:
        page.wait_for_function("""() => document.getElementById('word')
            || document.getElementById('msgerr').textContent.includes("can't be opened")""", timeout=30000)
        if v["page"] == "header" or v["name"] == "header-spaces":
            assert CANT in page.text_content("#msgerr") and page.locator("#word").count() == 0, v["name"]
            return
        unlock(page, F["passphrase"])
        got = outcome(page)
        assert got == v["page"], (v["name"], got)
        if got != "opens":
            assert page.locator("#dlall button").count() == 0
        assert network(log, path) == []
    finally:
        ctx.close()

def test_the_photo_page_refuses_every_file_of_this_kind(browser, tmp_path):

    path = tmp_path / "p.html"
    path.write_bytes(arca.page_prefix() + F["tail"].encode())
    ctx, page, log = opened(browser, path, wait=None)
    try:
        page.wait_for_function("() => document.getElementById('msgerr').textContent.includes(\"%s\")" % CANT)
        assert page.locator("#word").count() == 0
    finally:
        ctx.close()
    v = next(x for x in V["invalid"] if x["name"] == "header-photo-form")
    path.write_bytes(arca.page_prefix() + v["tail"].encode())
    ctx, page, log = opened(browser, path)
    try:
        unlock(page, F["passphrase"])
        page.wait_for_function("() => document.getElementById('msgerr').textContent.includes(\"%s\")" % WRONG,
                               timeout=30000)
        assert page.locator(".cell").count() == 0
    finally:
        ctx.close()

def test_this_page_refuses_a_photo_file(browser, tmp_path):
    v1 = json.loads((Path(ROOT) / "tests" / "vectors" / "arca-v1.json").read_text())
    path = tmp_path / "x.html"
    path.write_bytes(arca.files_page() + v1["file"]["tail"].encode())
    ctx, page, log = opened(browser, path, wait=None)
    try:
        page.wait_for_function("() => document.getElementById('msgerr').textContent.includes(\"%s\")" % CANT)
        assert page.locator("#word").count() == 0
    finally:
        ctx.close()

def test_crlf_copy_still_opens(browser, tmp_path):
    a = arca.build_files([("clients.csv", "text/csv", CSV), ("summary.csv", "text/csv", b"month\r\n")], WORDS)
    path = tmp_path / "crlf.html"
    path.write_bytes(a.data.replace(b"\n", b"\r\n"))
    ctx, page, log = opened(browser, path)
    try:
        unlock(page, WORDS)
        saves(page, 2)
        with page.expect_download() as dl:
            page.click('#dlall button[data-i="1"]')
        assert open(dl.value.path(), "rb").read() == b"month\r\n"
        assert network(log, path) == []
    finally:
        ctx.close()

def test_a_hostile_name_never_saves_as_a_path(browser, tmp_path):

    for bad in ("../../evil.csv", "..\\x\\run.csv", ".csv", "a\u202egpj.csv", "C:\\Windows\\x.csv", "run.bat", "a\n.csv", "GOOD.csv"):
        path = tmp_path / "bad.html"
        path.write_bytes(_forged(["good.csv", bad]))
        ctx, page, log = opened(browser, path)
        try:
            unlock(page, WORDS)
            assert outcome(page) == "damaged", bad
            assert page.locator("#dlall button").count() == 0
        finally:
            ctx.close()
    names = ["C:run?.csv", "a|b*.csv", " x.csv", "same.csv", "SA?ME.csv"]
    path = tmp_path / "h.html"
    path.write_bytes(_forged(names))
    ctx, page, log = opened(browser, path)
    try:
        unlock(page, WORDS)
        labels = saves(page, len(names))
        got = []
        for i in range(len(names)):
            with page.expect_download() as dl:
                page.click('#dlall button[data-i="%d"]' % i)
            got.append(dl.value.suggested_filename)
            assert open(dl.value.path(), "rb").read() == b"x%d" % i
        assert got == ["Crun.csv", "ab.csv", "x.csv", "same.csv", "SAME (2).csv"]
        assert labels == ["Save " + n for n in got]
        assert network(log, path) == []
    finally:
        ctx.close()

def _forged(names):

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    import hashlib
    salt, aid = "A" * 43, "B" * 22
    key = absoluta.key(WORDS, salt, aid)
    body = [b"x%d" % i for i in range(len(names))]
    man = dict(v=2, kind="files", title="", items=[dict(n=n, t="text/csv", s=len(b), sha=hashlib.sha384(b).hexdigest())
                                                    for n, b in zip(names, body)])
    head = dict(laa=2, kind="files", id=aid, salt=salt, kdf="pbkdf2-sha512", rounds=600000, count=len(names))

    def blk(name, pt):
        nonce = os.urandom(12)
        sealed = nonce + AESGCM(key).encrypt(nonce, pt, ("lumen-aureum-files:" + name).encode())
        return '<script id="%s" type="application/octet-stream">%s</script>\n' % (name, base64.b64encode(sealed).decode())
    tail = ('<script id="laa-head" type="application/json">%s</script>\n' % json.dumps(head, separators=(",", ":"))
            + blk("laa-m", json.dumps(man, separators=(",", ":")).encode()) + "".join(blk("laa-%d" % i, b) for i, b in enumerate(body)))
    return arca.files_page() + tail.encode()

def test_safari_is_told_to_allow_downloads(browser, tmp_path):
    path = tmp_path / "s.html"
    path.write_bytes(arca.build_files([("clients.csv", "text/csv", CSV)], WORDS).data)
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
        saves(page, 1)
        assert page.text_content("#safari") == "If Safari asks whether to allow downloads, choose Allow."
    finally:
        ctx.close()

