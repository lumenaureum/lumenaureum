import threading

import pytest

from test_studio_page import E, add_own, env, jpeg_with_metadata, setting, switch_on, wait

PAGE = "/settings/studio-page"

@pytest.fixture
def held(env, monkeypatch):

    A, c, S, tmp, web = env
    switch_on(c)
    add_own(c, jpeg_with_metadata())
    live = A.app.config["studio_page_do_upload"].__globals__
    go, real = threading.Event(), live["publish"]

    def slow(*a, progress=None, **k):
        progress(2, 5)
        assert go.wait(60)
        return real(*a, progress=progress, **k)
    monkeypatch.setitem(live, "publish", slow)
    yield A, c, S, go, web
    go.set()
    wait(S)

def test_the_page_says_how_far_the_upload_is_and_when_it_ended(held):
    A, c, S, go, web = held
    assert c.get(PAGE + "/status", environ_base=E).get_json()["upload"] == "idle"
    c.post(PAGE + "/upload", environ_base=E)
    page = c.get(PAGE, environ_base=E).get_data(as_text=True)
    assert "Uploading the studio page" in page and 'data-poll-up="/settings/studio-page/status"' in page
    for _ in range(200):
        st = c.get(PAGE + "/status", environ_base=E).get_json()
        if "2 of 5" in st["up_label"]:
            break
        threading.Event().wait(0.05)
    assert st == {"upload": "uploading", "up_label": "Uploading the studio page: 2 of 5"}
    go.set()
    wait(S)
    assert c.get(PAGE + "/status", environ_base=E).get_json()["upload"] == "idle"
    page = c.get(PAGE, environ_base=E).get_data(as_text=True)
    assert "Online since" in page and "data-poll-up" not in page

def test_the_job_shows_from_the_first_page_even_before_its_thread_runs(held, monkeypatch):
    A, c, S, go, web = held
    started = []

    class Later(threading.Thread):
        def start(self):
            if self.name.startswith("studio-page-upload"):
                started.append(self)
            else:
                super().start()
    monkeypatch.setattr(S.threading, "Thread", Later)
    c.post(PAGE + "/upload", environ_base=E)
    page = c.get(PAGE, environ_base=E).get_data(as_text=True)
    assert "Uploading the studio page" in page and "Not online yet" not in page
    c.post(PAGE + "/upload", environ_base=E)
    assert len(started) == 1
    go.set()
    started[0].run()
    assert setting(A, "site_state") == "up", setting(A, "site_error")

def test_an_upload_replaced_by_a_newer_one_does_not_stay_running(held):
    A, c, S, go, web = held
    A.app.config["studio_page_do_upload"]("an older stamp")
    assert c.get(PAGE + "/status", environ_base=E).get_json()["upload"] == "idle"

def test_in_a_browser_the_result_shows_without_a_reload(held, tmp_path):
    sync_api = pytest.importorskip("playwright.sync_api")
    from fake_calendars import make_cert
    from werkzeug.serving import make_server
    A, c, S, go, web = held
    (tmp_path / "tls").mkdir()
    srv = make_server("127.0.0.1", 0, A.app, threaded=True, ssl_context=make_cert(tmp_path / "tls"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"https://127.0.0.1:{srv.server_port}"
    try:
        with sync_api.sync_playwright() as pw:
            try:
                b = pw.chromium.launch()
            except Exception as e:
                pytest.skip(f"chromium is not available: {e}")
            ctx = b.new_context(ignore_https_errors=True, viewport=dict(width=1200, height=850))
            ctx.add_cookies([dict(name=k.key, value=k.value, url=url, secure=True) for k in c._cookies.values()])
            p = ctx.new_page()
            p.goto(url + PAGE)
            p.on("dialog", lambda d: d.accept())
            p.locator("#publish button", has_text="Upload").click()
            p.locator("#sp-job", has_text="2 of 5").wait_for(timeout=15000)
            p.evaluate("window.sameLoad = true")
            p.locator("#publish button", has_text="Preview the site").focus()
            go.set()
            p.locator("#publish", has_text="Online since").wait_for(timeout=15000)
            assert p.evaluate("window.sameLoad") is True
            assert p.locator("#sp-job").count() == 0 and p.locator("#publish button", has_text="Upload").is_enabled()
            b.close()
    finally:
        srv.shutdown()

