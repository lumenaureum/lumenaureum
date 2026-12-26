import os
import sys

import pytest
from latens_arca import absoluta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client
from helpers_tools import need_tool
import helpers_arca as H

REAL = "collect.php runs in its own PHP server process and compares the collect window with the real clock"

@pytest.fixture
def studio(tmp_path, monkeypatch):
    H.env_vars(tmp_path, monkeypatch)
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    return A, c

@pytest.mark.real_clock(REAL)
def test_make_collect_open_and_save(studio, tmp_path, monkeypatch):
    sync_api = pytest.importorskip("playwright.sync_api")
    php = need_tool("php")
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    shots = H.photos(c, sid, 3)
    proc, port = H.php_server(php, tmp_path)
    try:
        host = H.web_host(A, monkeypatch, tmp_path, base=f"https://127.0.0.1:{port}/g/")
        r = H.make(c, sid, "collect", size="full")
        assert r.status_code == 302, r.get_data(as_text=True)
        (row,) = H.rows(A, sid)
        folder = row["host_path"].split("/")[0]
        assert row["collect_state"] == "waiting" and (row["part"], row["parts"], row["photo_count"]) == (1, 1, 3)
        assert f"{folder}/arca-1.bin" in host.writes
        assert any(a.startswith("Sealed file placed on the web host for collection (part 1 of 1): fingerprint "
                                f"{absoluta.fp_short(row['fingerprint'])}, 3 photos") for a, _n, _w in H.history(A, sid))
        assert not any((tmp_path / "sealed").rglob("*.html"))
        data = H.collect(port, folder)
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    import hashlib
    assert hashlib.sha384(data).hexdigest() == row["fingerprint"]
    path = tmp_path / "Sealed photos.html"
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
        page.on("request", lambda q_: log.append(q_.url))
        page.goto(path.as_uri())
        page.wait_for_selector("#word")
        assert page.locator("#fp").count() == 0
        page.fill("#word", "wrong " * 7)
        page.click("#open")
        page.wait_for_function("() => document.getElementById('msgerr').textContent.includes(\"That passphrase doesn't open this file\")")
        assert page.locator(".cell").count() == 0
        page.fill("#word", H.word(A, sid).upper())
        page.click("#open")
        page.wait_for_function("() => document.querySelectorAll('.cell').length === 3", timeout=30000)
        for i, (name, b) in enumerate(shots):
            page.click(f'.cell[data-i="{i}"]')
            page.wait_for_selector("#big.on", timeout=30000)
            with page.expect_download() as dl:
                page.click("#dl")
            assert dl.value.suggested_filename == name
            assert open(dl.value.path(), "rb").read() == b
            page.keyboard.press("Escape")
        assert [u for u in log if u != path.as_uri() and not u.startswith("blob:")] == []
        ctx.close()
    finally:
        browser.close()
        pw.stop()

def test_the_usb_drive_route_uploads_nothing(studio, tmp_path, monkeypatch):
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 2)
    host = H.web_host(A, monkeypatch, tmp_path)
    r = H.make(c, sid, "drive")
    assert r.status_code == 302
    (row,) = H.rows(A, sid)
    assert host.writes == [] and row["host_path"] is None and row["collect_state"] == "drive"
    r = c.post(f"/session/{sid}/sealed-file/{row['set_id']}/download", data={"separate": "1", "part": "1"},
               environ_base=H.E)
    assert r.status_code == 200 and 'filename="Sealed photos.html"' in r.headers["Content-Disposition"]
    import hashlib
    assert hashlib.sha384(r.get_data()).hexdigest() == row["fingerprint"] == absoluta.fingerprint(r.get_data())
    assert len(absoluta.open(r.get_data(), H.word(A, sid))[1]) == 2

