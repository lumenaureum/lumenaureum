import os
import re
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_plugin_license as TL
from test_300_plugin_install import NAME, studio
import catalog_env as CE
from test_seller_pickup import keep_list, kv, paid_entry
from test_sellers import entry

import sellers as SL

sync_api = pytest.importorskip("playwright.sync_api")
WAIT = SL.WAIT + "walkupweb:" + NAME
TXN = "txn_01h04vsbhqc62t8hmd4z3b578c"
SHOTS = os.environ.get("LA_SHOTS")

class Pair:
    pass

@pytest.fixture
def pair(tmp_path, monkeypatch):
    from fake_calendars import _Server, make_cert
    from werkzeug.serving import make_server
    import plugin_catalog as K
    CE.use_test_key(monkeypatch)
    TL.use_license_key(monkeypatch)
    A, c = studio(tmp_path, monkeypatch)
    p = Pair()
    p.A, p.c, p.store_up = A, c, True
    (tmp_path / "store").mkdir()

    def shop(method, path, query, headers, body):
        if path == "/buy/sample/":
            return 200, {"Content-Type": "text/html"}, b"<!doctype html><title>The store</title><h1>The store</h1>"
        return 404, {}, b"not here"
    p.store = _Server(tmp_path / "store", shop)
    p.host = Pair()
    p.host.entry = entry(host="127.0.0.1", order="order.php", contact="help@example.com")
    keep_list(A, p.host, [paid_entry(price_cents=9900)])
    monkeypatch.setattr(K, "buy_address", lambda e, key: p.store.url + "/buy/sample/?key=" + key)
    cert, key = make_cert(tmp_path)
    srv = make_server("127.0.0.1", 0, A.app, threaded=True, ssl_context=(cert, key))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    p.url = f"https://127.0.0.1:{srv.server_port}"
    yield p
    srv.shutdown()
    p.store.close()

@pytest.fixture(params=["chromium", "firefox", "webkit"])
def tab(request, pair):
    with sync_api.sync_playwright() as pw:
        try:
            b = getattr(pw, request.param).launch()
        except Exception as e:
            pytest.skip(f"{request.param} is not available: {e}")
        ctx = b.new_context(ignore_https_errors=True, viewport=dict(width=1200, height=850))
        ctx.add_cookies([dict(name=k.key, value=k.value, url=pair.url, secure=True)
                         for k in pair.c._cookies.values()])
        page = ctx.new_page()
        page.engine = request.param
        yield page
        b.close()

def shot(page, name):
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, f"{name}-{page.engine}.png"), full_page=True)

def soon(fn, what, secs=20):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        got = fn()
        if got:
            return got
        time.sleep(0.1)
    raise AssertionError(what)

def press_buy(page):
    with page.expect_popup() as pop:
        page.locator(f"a#buy-{NAME}, #buy-{NAME} button").first.click()
    return pop.value

def test_buy_opens_the_store_and_the_card_then_asks(pair, tab):
    tab.goto(pair.url + "/settings/plugins")
    shot(tab, "discover-buy")
    store = press_buy(tab)
    store.wait_for_url(re.compile(re.escape(pair.store.url) + "/buy/sample/.*"), timeout=20000)
    assert store.title() == "The store"
    asked = [r for r in pair.store.requests if r["path"] == "/buy/sample/"]
    assert len(asked) == 1 and re.fullmatch(r"[A-Za-z0-9_-]{130}", asked[0]["query"]["key"])
    assert "referer" not in asked[0]["headers"]
    w = soon(lambda: kv(pair.A, WAIT), "the studio was never told the store opened")
    assert w["plugin"] == NAME and SL.looking(w)
    tab.reload()
    tab.locator(f"#buy-{NAME}").wait_for()
    assert tab.get_by_text("Did you buy it?").count() == 0
    shot(tab, "discover-opened")
    tab.get_by_role("button", name="Already paid?").click()
    tab.get_by_text("Ordered, waiting for approval").first.wait_for()
    shot(tab, "discover-ordered")

def test_a_store_that_never_opens_leaves_nothing_waiting(pair, tab):

    late = tab.context.new_page()
    late.add_init_script("Object.defineProperty(navigator, 'onLine', {get: () => false})")
    late.goto(pair.url + f"/settings/plugins/buy/{NAME}")
    assert "The store didn't open." in late.locator("#store-says").inner_text()
    late.engine = tab.engine
    shot(late, "store-didnt-open")
    late.close(run_before_unload=True)
    time.sleep(1)
    assert kv(pair.A, WAIT) is None and pair.store.requests == []

def test_a_browser_that_stays_takes_the_waiting_back(pair, tab, monkeypatch):

    real = pair.A.app.view_functions["plugin_buy_go"]

    def nowhere(name):
        real(name)
        return "", 204
    monkeypatch.setitem(pair.A.app.view_functions, "plugin_buy_go", nowhere)
    late = tab.context.new_page()
    late.goto(pair.url + f"/settings/plugins/buy/{NAME}", wait_until="commit")
    soon(lambda: kv(pair.A, WAIT), "the link was not followed")
    late.get_by_text("The store didn't open.").wait_for(timeout=30000)
    soon(lambda: kv(pair.A, WAIT) is None, "the studio still waits")

def test_the_finish_page_and_the_waiting_line(pair, tab):
    tab.goto(pair.url + "/settings/plugins")
    tab.get_by_role("link", name="Finish your order").click()
    shot(tab, "finish")
    tab.fill("#finish-order", "325-10130")
    tab.click("#finish-go")
    tab.locator("#finish-error").wait_for()
    assert "That is the invoice number." in tab.locator("#finish-error").inner_text()
    assert tab.locator("#finish-order").input_value() == "325-10130"
    con = pair.A.connect()
    try:
        SL.start_waiting(con, "walkupweb", order=TXN)
        con.commit()
    finally:
        con.close()
    tab.goto(pair.url + "/settings/plugins?tab=installed")
    row = tab.locator(f"#order-wait-walkupweb-{TXN.upper()}")
    assert TXN in row.inner_text() and "help@example.com" in row.inner_text()
    shot(tab, "installed-waiting")
    row.get_by_role("link", name="Change the Transaction ID").click()
    tab.wait_for_url("**/settings/plugins/finish?**")
    assert tab.locator("#finish-order").input_value() == TXN

def test_the_license_reads_on_a_phone_and_a_desk(pair, tab):

    from test_legal_text import TEXT
    con = pair.A.connect()
    try:
        con.execute("INSERT INTO plugin_terms (plugin, version, title, sha256, text, accepted, who) VALUES "
                    "(?, '1.0.0', 'T', ?, ?, '2026-12-22T10:00:00', 'Owner')", (NAME, "0" * 64, TEXT))
        con.commit()
    finally:
        con.close()
    for width in (320, 360, 1280):
        for scheme in ("dark", "light"):
            con = pair.A.connect()
            con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('app_theme', ?)", (scheme,))
            con.commit()
            con.close()
            tab.emulate_media(color_scheme=scheme)
            tab.set_viewport_size(dict(width=width, height=780))
            tab.goto(pair.url + f"/settings/plugins/license/{NAME}")
            wide, size, wrap, box = tab.evaluate("""() => { const p = document.querySelector("#terms-text p:nth-of-type(2)"),
              c = getComputedStyle(p), b = document.getElementById("terms-text"); return [document.documentElement.scrollWidth,
              parseFloat(c.fontSize), c.textWrap || "", b.scrollHeight - b.clientHeight]; }""")
            assert wide <= width and size >= 16 and "balance" not in wrap and box <= 1, (width, wide, size, wrap, box)
            shot(tab, f"studio-license-{width}-{scheme}")

@pytest.mark.parametrize("where", ["/settings/plugins", f"/settings/plugins/catalog/{NAME}"])
def test_back_in_the_studio_the_button_changes_in_place(pair, tab, monkeypatch, where):

    asked, go = [], threading.Event()

    def note(e, number, deadline=None):
        asked.append(number)
        go.wait(8)
        return True
    monkeypatch.setattr(SL, "get_pickup", lambda *a, **k: None)
    monkeypatch.setattr(SL, "get_note", note)
    monkeypatch.setattr(SL, "drop_note", lambda *a, **k: None)
    tab.goto(pair.url + where)
    tab.evaluate("() => { window.same = 1; }")
    store = press_buy(tab)
    store.wait_for_url(re.compile(re.escape(pair.store.url) + "/buy/sample/.*"), timeout=20000)
    n = soon(lambda: kv(pair.A, WAIT), "the store was not noted")["number"]
    store.close()
    tab.bring_to_front()
    tab.evaluate("() => { window.dispatchEvent(new Event('focus')); window.dispatchEvent(new Event('focus')); }")
    soon(lambda: asked, "nothing was looked for")
    assert tab.locator(f"#buy-{NAME}").is_visible()
    go.set()
    tab.get_by_text("Ordered, waiting for approval").first.wait_for()
    assert tab.locator(f"#buy-{NAME}").count() == 0 and tab.evaluate("window.same") == 1
    assert asked == [n]

