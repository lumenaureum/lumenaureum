import os
import sys
from urllib.parse import unquote

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, run, sql
from journey_walker import parse
from test_305_journeys import page_of, quoted

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def invoice_mail(c, sid):
    import re
    inv = c.get(f"/session/{sid}/invoice", environ_base=E).get_data(as_text=True)
    m = [unquote(x) for x in re.findall(r'href="(mailto:[^"]+)"', inv)]
    return inv, (m[0] if m else "")

def test_314_the_invoice_email_says_todays_due_line_and_the_invoice_stays_as_issued(studio):
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=day(14), delivery_method="usb")
    quoted(A, c, sid)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    c.post(f"/session/{sid}/invoice/issue", data={"sample_ok": "1"}, environ_base=E)
    c.post(f"/session/{sid}/invoice/deposit-sent", data={}, environ_base=E)
    _inv, mail = invoice_mail(c, sid)
    assert "deposit is due now" in mail
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "deposit", "amount": "100", "method": "check",
                                         "received": day(0), "once": "d1"}, environ_base=E)
    inv, mail = invoice_mail(c, sid)
    assert "Paid so far: $100.00. Balance: $200.00." in mail
    assert "deposit is due now" not in mail, mail
    assert "Due on delivery: your photos are released on payment." in mail

    words = parse(inv).words()
    assert "Payments None yet" in words and "The $100.00 deposit is due now and holds your date." in words

@pytest.mark.real_clock("sets the last gallery check in real seconds; the app measures its age with time.time()")
def test_317_the_gallery_line_agrees_with_from_the_client_before_any_check(studio):
    import time
    from test_310_fixes import closed_usb_gallery_online, from_client
    A, c = studio
    sid, _w = closed_usb_gallery_online(A, c)
    hook = next(fn for fn in A.hooks.client_online if fn.__name__ == "client_online")
    last, up_at = hook.__globals__["LAST_CHECK"], hook.__globals__["UP_AT"]
    last.clear()
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    act = next(n for n in parse(p).iter() if n.get("id") == "gal-activity").words()
    assert from_client(p).startswith("From the client: not checked yet") and act.startswith("Not checked yet"), act
    last["at"] = time.time() - 600
    up_at[sid] = time.time() - 60
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    assert next(n for n in parse(p).iter() if n.get("id") == "gal-activity").words().startswith("Not checked yet")
    last["at"] = time.time()
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    act = next(n for n in parse(p).iter() if n.get("id") == "gal-activity").words()
    assert act.startswith("Not opened yet") and from_client(p).startswith("From the client: not opened yet (checked"), act

from test_162_browser import browser

def test_318_after_book_it_the_page_no_longer_offers_book_it(studio, browser):
    from test_162_browser import BASE, _tab
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=day(14), delivery_method="usb")
    quoted(A, c, sid)
    ctx, p = _tab(browser, c, 1280)
    try:
        p.on("dialog", lambda d: d.accept())
        p.goto(BASE + page_of(sid))
        btn = p.get_by_role("button", name="Book it").first
        btn.click()
        p.wait_for_timeout(1500)
        assert one(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0] == "booked"
        assert p.get_by_role("button", name="Book it").count() == 0, p.locator("main").inner_text()[:800]
        assert "the final date?" not in p.locator("main").inner_text()
    finally:
        ctx.close()

def acts_of(A, sid):
    return run(A, lambda: A.build_actions(only_sid=sid))

def usb_proofs_online(A, c):

    from test_305_journeys import booked_and_ready, upload
    from journey_env import jpeg
    sid = new_session(A, "family", "inquiry", shoot_date=day(7), delivery_method="usb")
    booked_and_ready(A, c, sid)
    sql(A, "UPDATE sessions SET shoot_date=? WHERE id=?", (day(-20), sid))
    c.post(f"/session/{sid}/quick", data={"act": "shot"}, environ_base=E)
    for i in range(2):
        upload(c, sid, f"family-{i}.jpg", jpeg("gray"), "export")
    sql(A, "INSERT INTO galleries (session_id, key, built_at, upload_state, uploaded_at, proof, cw_fixed) "
           "VALUES (?, 'k', ?, 'up', ?, 1, 'none')", (sid, day(-12), day(-12)))
    sql(A, "UPDATE sessions SET gallery_built=? WHERE id=?", (day(-12), sid))
    run(A, lambda: A.advance(sid))
    return sid

def picks_arrive(A, sid):
    sql(A, "UPDATE sessions SET retouch_picks='family-0.jpg: brighten', first_visit=? WHERE id=?", (day(-10), sid))
    run(A, lambda: A.advance(sid))

@pytest.mark.parametrize("off", [True, False])
def test_315_316_no_state_on_the_picks_path_has_zero_next_steps(studio, off):
    from test_305_journeys import retouch
    A, c = studio
    sid = usb_proofs_online(A, c)
    seen = []

    def state(name):
        st_ = one(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0]
        acts = acts_of(A, sid)
        seen.append((name, st_, [a_.get("what") for a_ in acts]))
        if st_ != "closed":
            assert acts, f"no next step at '{name}' ({st_}): {seen}"
        return acts
    state("proofs online")
    if off:
        retouch(c, False)
        state("retouching off")
    picks_arrive(A, sid)
    acts = state("picks in")
    whats = [a_.get("what") or "" for a_ in acts]
    assert any(w_.startswith("Retouch 1 photo") for w_ in whats), whats
    assert any(a_.get("close") == {"sid": sid, "step": "sd_shipped"} for a_ in acts), whats

    tid = one(A, "SELECT id FROM tasks WHERE session_id=? AND title='Send invoice'", (sid,))[0]
    c.post(f"/task/{tid}", data={"set": "1"}, environ_base=E)
    acts = state("invoice sent")
    assert [a_ for a_ in acts if " owes " in (a_.get("what") or "")], [a_.get("what") for a_ in acts]
    hand = next(a_ for a_ in acts if a_.get("close") == {"sid": sid, "step": "sd_shipped"})
    assert hand.get("wait") == "After payment" and "released on payment" in hand.get("detail", ""), hand
    due = run(A, lambda: A.totals(sid)["due"])
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "balance", "amount": "%.2f" % due, "method": "cash",
                                         "received": day(0), "once": "bal"}, environ_base=E)
    acts = state("paid")
    hand = next(a_ for a_ in acts if a_.get("close") == {"sid": sid, "step": "sd_shipped"})
    assert hand.get("wait") and "Upload original photos comes first" in (hand.get("detail") or ""), hand
    p = parse(c.get(page_of(sid), environ_base=E).get_data(as_text=True)).words()
    assert "Upload original photos comes first: do it or skip it, then record the handover." in p

    bid = one(A, "SELECT id FROM tasks WHERE session_id=? AND title='Back up photos'", (sid,))[0]
    c.post("/close", data={"task": bid, "outcome": "na", "note_why": "Kept on my own drive"}, environ_base=E)
    acts = state("originals skipped")
    hand = next(a_ for a_ in acts if a_.get("close") == {"sid": sid, "step": "sd_shipped"})
    assert not hand.get("wait"), hand
    from test_305_journeys import upload
    from journey_env import jpeg
    upload(c, sid, "family-0.jpg", jpeg("white"), "final")
    rid = one(A, "SELECT id FROM tasks WHERE session_id=? AND title='Send retouched photos'", (sid,))[0]
    c.post(f"/task/{rid}", data={"set": "1"}, environ_base=E)
    run(A, lambda: A.advance(sid))
    state("retouched sent")
    c.post(f"/session/{sid}/quick", data={"act": "mark", "field": "sd_shipped"}, environ_base=E)
    run(A, lambda: A.advance(sid))
    state("handed over")
    assert one(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0] == "closed", seen

