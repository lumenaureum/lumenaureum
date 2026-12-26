import html
import json

import pytest

from test_client_page_141 import BASE, E, _session, _tab, browser, env

def q(A, sql, args=()):
    con = A.connect()
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()

PAY = dict(what="payment", kind="deposit", amount="100.00", received="2026-06-17", method="cash")

@pytest.fixture
def booked(env):
    A, c = env
    _session(A, "booked", days=10)
    con = A.connect()
    con.execute("INSERT INTO lines (session_id, label, amount, kind) VALUES (1, 'Session', 500, 'fee')")
    con.commit()
    con.close()
    return A, c

def stopped(A):

    A._ONCE.clear()

def test_the_same_form_sent_again_after_a_restart_is_booked_once(booked):
    A, c = booked
    c.post("/session/1/money", data=dict(PAY, once="tok-A"), environ_base=E)
    stopped(A)
    r = c.post("/session/1/money", data=dict(PAY, once="tok-A"), environ_base=E, follow_redirects=True)
    assert "That was sent twice. It was saved once." in html.unescape(r.get_data(as_text=True))
    assert len(q(A, "SELECT 1 FROM payments")) == 1
    c.post("/session/1/money", data=dict(PAY, once="tok-A", amount="50.00"), environ_base=E)
    c.post("/session/1/money", data=dict(PAY, once="tok-B"), environ_base=E)
    assert [r_[0] for r_ in q(A, "SELECT amount FROM payments ORDER BY id")] == [100, 50, 100]

def test_the_app_says_whether_it_was_saved(booked):
    A, c = booked
    ask = lambda t: c.get(f"/saved-once?once={t}", environ_base=E).get_json()
    assert ask("tok-A") == ask("") == dict(saved=False)
    c.post("/session/1/money", data=dict(PAY, once="tok-A"), environ_base=E)
    assert ask("tok-A") == dict(saved=True)
    stopped(A)
    assert ask("tok-A") == dict(saved=True) and ask("tok-B") == dict(saved=False)
    c.post("/session/1/money", data=dict(PAY, once="tok-C", amount="-4"), environ_base=E)
    stopped(A)
    assert ask("tok-C") == dict(saved=False)
    kept = json.loads(q(A, "SELECT value FROM settings WHERE key='once_saved'")[0][0])
    assert len(kept) == 1 and "tok" not in json.dumps(kept)

def test_a_save_that_failed_keeps_no_mark(booked, monkeypatch):
    A, c = booked

    def full(*a, **k):
        raise RuntimeError("the disk")
    monkeypatch.setattr(A, "_snapshot_signed", lambda: None)
    real = A._once_save
    monkeypatch.setattr(A, "_once_save", lambda: (real(), full()))
    c.post("/session/1/money", data=dict(PAY, once="tok-A"), environ_base=E)
    monkeypatch.setattr(A, "_once_save", real)
    assert not q(A, "SELECT 1 FROM payments") and c.get("/saved-once?once=tok-A", environ_base=E).get_json() == dict(saved=False)

def test_only_the_last_two_weeks_and_the_last_400_are_kept(booked):
    A, c = booked
    c.post("/session/1/money", data=dict(PAY, once="tok-0"), environ_base=E)
    day = json.loads(q(A, "SELECT value FROM settings WHERE key='once_saved'")[0][0])[0][2]
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('once_saved', ?)",
                (json.dumps([["a", "b", day - 15, True], "junk"] + [[f"k{i}", "t", day, True] for i in range(500)]),))
    con.commit()
    con.close()
    c.post("/session/1/money", data=dict(PAY, once="tok-A"), environ_base=E)
    kept = json.loads(q(A, "SELECT value FROM settings WHERE key='once_saved'")[0][0])
    assert len(kept) == 400 and kept[-1][1] == A._once_mark("tok-A")

def _expense(p, amount):
    p.goto(BASE + "/money?edit=add-expense")
    f = p.locator("form[action='/money/overhead']")
    if not f.locator("[name=amount]").is_visible():
        p.locator("[aria-controls='add-expense'], [data-ui-open='add-expense']").first.click()
    f.locator("[name=label]").fill("Backdrop")
    f.locator("[name=amount]").fill(amount)
    return f

@pytest.mark.parametrize("saved", [True, False])
def test_the_page_that_comes_back_says_what_happened(browser, booked, saved):
    A, c = booked
    ctx, p = _tab(browser, c, width=1280)
    try:
        f = _expense(p, "58.20")

        def dies(route, request):
            if saved:
                c.post("/money/overhead", data=request.post_data_buffer, headers={"Content-Type": request.headers["content-type"]}, environ_base=E)
            stopped(A)
            route.fulfill(status=503, body="<html><body data-keep-typing>Sign in</body></html>", headers={"content-type": "text/html"})
        ctx.route(BASE + "/money/overhead", dies)
        f.evaluate("f => { f.removeAttribute('data-ui-inplace'); f.requestSubmit(); }")
        p.wait_for_selector("[data-keep-typing]")
        p.evaluate("sessionStorage.removeItem('la-keep-sent')")
        ctx.unroute(BASE + "/money/overhead")
        p.goto(BASE + "/money?edit=add-expense")
        note = p.locator("[data-kept]")
        note.wait_for(state="attached")
        said = note.text_content()
        amount = p.locator("form[action='/money/overhead'] [name=amount]")
        if saved:
            assert said == "This was saved before the page reloaded." and amount.input_value() == ""
            p.reload()
            assert not p.locator("[data-kept]").count()
        else:
            assert said == "What you typed before the page reloaded is back. It is not saved yet." and amount.input_value() == "58.20"
            p.locator("form[action='/money/overhead']").evaluate("f => f.requestSubmit()")
            p.wait_for_timeout(1200)
        assert [r[0] for r in q(A, "SELECT amount FROM expenses")] == [58.2]
    finally:
        ctx.close()

def test_a_form_without_a_token_never_claims_it_was_not_saved(browser, booked):
    A, c = booked
    ctx, p = _tab(browser, c, width=1280)
    try:
        p.goto(BASE + "/session/1/edit")
        p.evaluate("""() => { const f = [...document.querySelectorAll('form[method=post]')].find(f => !f.elements.once && f.querySelector('input[type=text]:not([autocomplete]), textarea'));
          const el = f.querySelector('input[type=text]:not([autocomplete]), textarea'); el.dataset.t = '1'; }""")
        p.locator("[data-t]").first.evaluate("el => { let d = el.closest('.ui-inline, dialog'); if (d) { d.hidden = false; } }")
        p.locator("[data-t]").first.fill("typed and sent", force=True)
        p.evaluate("""() => { const f = document.querySelector('[data-t]').form, K = 'la-keep:' + location.pathname + location.search;
          const s = JSON.parse(sessionStorage.getItem(K)), id = Object.keys(s)[0]; sessionStorage.setItem('la-keep-out', JSON.stringify({ [K + '|' + id]: '' })); }""")
        p.reload()
        p.locator("[data-kept]").first.wait_for(state="attached")
        assert "Look on this page whether it was saved before you send it again." in p.locator("[data-kept]").first.text_content()
    finally:
        ctx.close()

