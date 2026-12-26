import builtins
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import pytest
from latens_arca import absoluta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import TEST_PASSWORD, client_export_data
from test_decided_edge_cases import env, one, run

E = {"REMOTE_ADDR": "127.0.0.1"}
UNIQUE = "Quillfeather"
_spec = importlib.util.spec_from_file_location("la_decode", Path(ROOT) / "reference" / "la_decode.py")
la = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(la)

def seed(A):
    run(A, f"""
        INSERT INTO households (id, name, address, notes) VALUES (2, 'The {UNIQUE} Family', '12 Elm St', 'Likes mornings');
        INSERT INTO people (id, household_id, name, role, relation, email) VALUES
          (1, 2, 'Ana {UNIQUE}', 'parent', 'parent', 'ana@example.com'),
          (2, 2, 'Léo {UNIQUE}', 'child', 'child', '');
        INSERT INTO sessions (id, household_id, type, stage, shoot_date) VALUES (1, 2, 'family', 'booked', '2026-12-01');
        INSERT INTO payments (session_id, kind, amount, received, method, tax, taxable)
          VALUES (1, 'deposit', 100, '2026-11-02', 'cash', 0, 0);
    """)

def passphrase_on(page):
    m = re.search(r'<p id="export-passphrase"><b class="mono pw-words">([^<]+)</b>', page)
    return m and m.group(1)

def make(c, hid=2):

    r = c.post(f"/client/{hid}/export", data={"current": TEST_PASSWORD}, environ_base=E)
    assert r.status_code == 302 and r.headers["Location"].endswith("/export/sealed"), r.status_code
    page = c.get("/export/sealed", environ_base=E).get_data(as_text=True)
    f = c.get("/export/sealed/file", environ_base=E)
    assert f.status_code == 200 and f.mimetype == "application/octet-stream"
    return f.data, passphrase_on(page), page, f

def plain(A, hid=2, c=None):

    if c is not None:
        assert c.get(f"/client/{hid}/export", environ_base=E).status_code == 200
    with A.app.test_request_context():
        A.db()
        return A.client_export_json(hid)

def test_the_client_page_leads_to_the_password_page(env):
    A, c = env
    seed(A)
    page = c.get("/client/2", environ_base=E).get_data(as_text=True)
    assert 'href="/client/2/export"' in page and "Export everything about them" in page and "export.json" not in page
    form = c.get("/client/2/export", environ_base=E).get_data(as_text=True)
    assert 'action="/client/2/export"' in form and 'name="current"' in form and 'type="password"' in form
    assert "Make the sealed file" in form and "client-2.json" in form
    assert "It includes your private notes about them." in form
    assert "Lines that name other people who worked on their sessions, and those people's documents, are left out." in form
    assert "Give the file and the passphrase to your client separately" in form
    old = c.get("/client/2/export.json", environ_base=E)
    assert old.status_code == 302 and old.headers["Location"].endswith("/client/2/export")
    for url in ("/client/99/export", "/client/99/export.json"):
        assert c.get(url, environ_base=E).status_code == 404
    assert c.post("/client/99/export", data={"current": TEST_PASSWORD}, environ_base=E).status_code == 404

def test_a_wrong_password_makes_nothing(env):
    A, c = env
    seed(A)
    n = one(A, "SELECT COUNT(*) FROM audit")[0]
    th = A.app.config["auth_throttle"]
    before = len(th.log)
    for data in ({"current": "not the password"}, {}):
        r = c.post("/client/2/export", data=data, environ_base=E)
        assert r.status_code == 302 and r.headers["Location"].endswith("/client/2/export")
    assert [w_ for _t, _ip, w_ in list(th.log)[before:]] == ["current password on Export everything about them"] * 2
    page = c.get("/client/2/export", environ_base=E).get_data(as_text=True)
    assert "Your current password, please. Nothing was exported." in page
    assert one(A, "SELECT COUNT(*) FROM audit")[0] == n
    assert passphrase_on(c.get("/export/sealed", environ_base=E).get_data(as_text=True)) is None

def test_the_sealed_file_holds_exactly_what_the_export_always_held(env):
    A, c = env
    seed(A)
    run(A, "UPDATE sessions SET arca_word_ref='secret words here' WHERE id=1")
    want = plain(A, c=c)
    data, word, page, f = make(c)
    man, files = absoluta.open_files(data, word)
    assert [(it["n"], it["t"]) for it in man["items"]] == [("client-2.json", "application/json")]
    assert man["title"] == "Everything held about you"
    assert files == [want]
    got = json.loads(files[0])
    assert got["households"][0]["name"] == f"The {UNIQUE} Family" and len(got["people"]) == 2
    assert got["sessions"] and all("arca_word_ref" not in s_ for s_ in got["sessions"])
    assert "secret words here" not in files[0].decode()
    again = client_export_data(c, 2, environ_base=E)
    assert {k_: v_ for k_, v_ in again.items() if k_ != "audit"} == {k_: v_ for k_, v_ in got.items() if k_ != "audit"}
    assert UNIQUE.encode() not in data and b"ana@example.com" not in data and b"client-2" not in data
    assert re.fullmatch(r'attachment; filename="Lumen Aureum client 2 \d{4}-\d\d-\d\d \(sealed\)\.html"',
                        f.headers["Content-Disposition"])

def test_the_passphrase_is_shown_once_with_a_note_to_give_it_apart(env):
    A, c = env
    seed(A)
    from plugins import gallery as G
    data, word, page, _f = make(c)
    assert word and len(word.split()) == absoluta.WORDS and all(w_ in G.CODEWORD_SET for w_ in word.split())
    assert "Keep this passphrase" in page and "Give it to your client yourself, apart from the file" in page
    assert "Then press Save client-2.json." in page and "Back to the client" in page and 'href="/client/2"' in page
    again = c.get("/export/sealed", environ_base=E).get_data(as_text=True)
    assert passphrase_on(again) is None and word not in again and "This passphrase is gone" in again
    data2, word2, _p, _f2 = make(c)
    assert word2 != word and data2 != data
    con = A.connect()
    try:
        for t in [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]:
            for col in [r[1] for r in con.execute(f'PRAGMA table_info("{t}")').fetchall()]:
                for w_ in (word, word2):
                    assert con.execute(f'SELECT COUNT(*) FROM "{t}" WHERE CAST("{col}" AS TEXT) LIKE ?',
                                       (f"%{w_}%",)).fetchone()[0] == 0, (t, col)
    finally:
        con.close()

def test_one_history_line_with_the_fingerprint(env):
    A, c = env
    seed(A)
    data, _w, _p, _f = make(c)
    con = A.connect()
    try:
        rows = con.execute("SELECT action, household_id FROM audit WHERE action LIKE 'Exported everything%'").fetchall()
    finally:
        con.close()
    short = absoluta.fp_short(absoluta.fingerprint(data))
    assert [tuple(r_) for r_ in rows] == [(f"Exported everything held about this client as a sealed file: fingerprint {short}", 2)]
    with A.app.test_request_context():
        A.db()
        acts = [r_["text"] for r_ in A.account_activity()]
        hist = [r_["text"] for r_ in A.client_history(2)]
    assert f"Made a sealed file of everything kept about The {UNIQUE} Family: fingerprint {short}" in acts
    assert not [t for t in hist if "xport" in t or "sealed file of everything" in t]

def test_another_site_can_neither_make_nor_open_one(env):
    A, c = env
    seed(A)
    n = one(A, "SELECT COUNT(*) FROM audit")[0]
    for hdrs in ({"Sec-Fetch-Site": "cross-site"}, {"Origin": "https://evil.example"}):
        assert c.post("/client/2/export", data={"current": TEST_PASSWORD}, headers=hdrs, environ_base=E).status_code == 403
        assert c.get("/client/2/export", headers=hdrs, environ_base=E).status_code == 403
    assert one(A, "SELECT COUNT(*) FROM audit")[0] == n

def test_nothing_plain_is_written_to_disk(env, tmp_path, monkeypatch):
    import time

    own = tmp_path / "temporary"
    own.mkdir()
    monkeypatch.setenv("TMPDIR", str(own))
    monkeypatch.setattr(tempfile, "tempdir", str(own))
    A, c = env
    seed(A)
    writes = []
    real_open, real_os_open = builtins.open, os.open

    def guard_open(file, mode="r", *a, **kw):
        if any(ch in mode for ch in "wax+"):
            writes.append((str(file), mode))
        return real_open(file, mode, *a, **kw)

    def guard_os_open(path, flags, *a, **kw):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND):
            writes.append((str(path), flags))
        return real_os_open(path, flags, *a, **kw)

    def no_temp(*a, **kw):
        writes.append(("tempfile", a))
        raise AssertionError("a temporary file")
    t0 = time.time() - 2
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(builtins, "open", guard_open)
        mp.setattr(io, "open", guard_open)
        mp.setattr(os, "open", guard_os_open)
        for name in ("NamedTemporaryFile", "TemporaryFile", "SpooledTemporaryFile", "mkstemp", "mkdtemp"):
            mp.setattr(tempfile, name, no_temp)
        data, word, _p, _f = make(c)
    assert data and word
    assert [w_ for w_ in writes if not os.path.basename(w_[0]).startswith(".healthz-")] == []
    for root in (tmp_path, tempfile.gettempdir()):
        for dp, _dn, fn in os.walk(root):
            for n in fn:
                p = os.path.join(dp, n)
                try:
                    st = os.stat(p)
                    if st.st_mtime < t0 or st.st_size > 50_000_000:
                        continue
                    with open(p, "rb") as fh:
                        body = fh.read()
                except OSError:
                    continue
                assert UNIQUE.encode() not in body and UNIQUE.encode("utf-16-le") not in body, p

def test_the_reference_decoder_opens_it(env, tmp_path, monkeypatch):

    A, c = env
    seed(A)
    want = plain(A, c=c)
    data, word, _p, _f = make(c)
    f, pw = tmp_path / "sealed.html", tmp_path / "pw.txt"
    f.write_bytes(data)
    pw.write_text(word)
    fp = absoluta.fingerprint(data)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    assert la.main(["absoluta", "check", str(f), "--fingerprint", fp]) == 0
    assert la.main(["absoluta", "verify", str(f), "--passphrase-file", str(pw), "--fingerprint", fp]) == 0
    assert la.main(["absoluta", "decode", str(f), "--passphrase-file", str(pw), "--fingerprint", fp]) == 0
    got = {p.name: p.read_bytes() for p in (work / "absoluta-files").iterdir()}
    assert got == {"client-2.json": want}
    pw.write_text(word + " extra")
    assert la.main(["absoluta", "verify", str(f), "--passphrase-file", str(pw)]) == 1

def test_the_client_opens_it_in_a_browser(env, tmp_path):

    sync_api = pytest.importorskip("playwright.sync_api")
    A, c = env
    seed(A)
    want = plain(A, c=c)
    data, word, _p, _f = make(c)
    path = tmp_path / "sealed.html"
    path.write_bytes(data)
    try:
        pw = sync_api.sync_playwright().start()
        browser = pw.chromium.launch()
    except Exception as e:
        pytest.skip(f"chromium is not available: {e}")
    try:
        ctx = browser.new_context(accept_downloads=True)
        page = ctx.new_page()
        log = []
        page.on("request", lambda r: log.append(r.url))
        page.on("websocket", lambda w: log.append(w.url))
        page.goto(path.as_uri())
        page.wait_for_selector("#word")
        assert UNIQUE not in page.content()
        page.fill("#word", "wrong words entirely here")
        page.click("#open")
        page.wait_for_function("() => document.getElementById('msgerr').textContent.includes(\"doesn't open this file\")",
                               timeout=30000)
        page.fill("#word", word.upper())
        page.click("#open")
        page.wait_for_function("() => document.querySelectorAll('#dlall button.save').length === 1", timeout=30000)
        assert [b.text_content() for b in page.query_selector_all("#dlall button.save")] == ["Save client-2.json"]
        assert page.text_content("#title") == "Everything held about you" and page.text_content("#meta") == "1 file"
        assert "no longer sealed" in page.text_content("#keep")
        with page.expect_download() as dl:
            page.click('#dlall button[data-i="0"]')
        assert dl.value.suggested_filename == "client-2.json"
        assert open(dl.value.path(), "rb").read() == want
        assert [u for u in log if u != path.as_uri() and not u.startswith("blob:")] == []
        ctx.close()
    finally:
        browser.close()
        pw.stop()

