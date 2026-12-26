import html
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, make_studio, one, run
from test_terms_from_quote import quote, set_type

WAS = "The session starts"
NOW = "Your session starts"

CANCEL_19 = ("The deposit reserves your date: I turn away other work to hold it. If you cancel, I keep the deposit for that reason."
             " One free reschedule with 48 hours' notice; after that, $50.00 per reschedule, which I may waive.")
DELIVERY_19 = "Your photos are ready within 14 days of the session, as full-resolution digital files on a USB drive"
REFUND_20 = "within 14 days I refund anything else you have paid"

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def reworded(A, monkeypatch):

    real = A.C.build_terms
    monkeypatch.setattr(A.C, "build_terms", lambda *a, **k: [(h, t.replace(WAS, NOW)) for h, t in real(*a, **k)])
    run(A, lambda: A._note_terms(update=True))

def approve(c, **kw):
    c.post("/settings/review/terms", data={"type": "family", **kw}, environ_base=E)

def ok(A, t="family"):
    return run(A, lambda: A.doc_reviewed("terms", t))

def save(A, c, **policy):

    set_type(A, **policy)
    run(A, A._note_terms)

def save_type(A, type_, **policy):
    def f():
        types = json.loads(json.dumps(A.C.TYPES))
        next(t for t in types if t["key"] == type_).setdefault("policy", {}).update(policy)
        A._save_rules(TYPES=types)
    run(A, f)
    run(A, A._note_terms)

def page(c, url):
    return html.unescape(c.get(url, environ_base=E).get_data(as_text=True))

def test_approved_terms_stay_in_print_through_an_update(studio, monkeypatch):
    A, c = studio
    approve(c)
    c.get("/settings/type/family/walk/99", environ_base=E)
    _sid, before = quote(A, c)
    reworded(A, monkeypatch)
    sid, vid = quote(A, c)
    for url in (f"/quote/{before}", f"/quote/{vid}", "/fees/sheet?type=family", "/settings/type/family?all=1"):
        text = page(c, url)
        assert WAS in text and NOW not in text, url
    assert ok(A) and "SAMPLE wording" not in page(c, f"/quote/{vid}")
    assert "An update reworded the sample. Your approved text stays until you change something it says." in page(c, "/settings/type/family?all=1")
    run(A, lambda: A._note_terms(update=True))
    assert ok(A) and WAS in page(c, "/fees/sheet?type=family")

def test_a_change_after_an_update_is_sample_again_and_its_quotes_keep_theirs(studio, monkeypatch):
    A, c = studio
    approve(c)
    reworded(A, monkeypatch)
    sid, vid = quote(A, c)
    save(A, c, notice_hours=72)
    text = page(c, "/fees/sheet?type=family")
    assert not ok(A) and NOW in text and "3 days' notice" in text and "SAMPLE wording" in text
    assert "SAMPLE wording" not in page(c, f"/quote/{vid}") and WAS in page(c, f"/quote/{vid}")
    _s2, v2 = quote(A, c)
    assert "SAMPLE wording" in page(c, f"/quote/{v2}")
    save(A, c, notice_hours=96)
    assert "SAMPLE wording" in page(c, f"/quote/{v2}")
    approve(c)
    assert ok(A) and "SAMPLE wording" not in page(c, "/fees/sheet?type=family")

def test_the_photographers_own_change_keeps_it_approved_and_is_what_an_update_keeps(studio, monkeypatch):
    A, c = studio
    approve(c)
    save(A, c, notice_hours=72)
    assert ok(A)
    m = run(A, lambda: A._setting_dict("review_marks")["terms:family"])
    assert "48 hours" in json.dumps(m["approved"]) and "3 days' notice" in json.dumps(m["terms"])
    reworded(A, monkeypatch)
    text = page(c, "/fees/sheet?type=family")
    assert ok(A) and "3 days' notice" in text and WAS in text and NOW not in text

def test_never_approved_it_gets_the_new_sample(studio, monkeypatch):
    A, c = studio
    reworded(A, monkeypatch)
    text = page(c, "/fees/sheet?type=family")
    assert not ok(A) and NOW in text and "SAMPLE wording" in text

def _studio_19(tmp_path, monkeypatch, approved):
    import datakey
    import db
    import test_upgrade_from_190 as U
    from test_upgrade_from_190 import _open_studio
    A, c = _open_studio(tmp_path, monkeypatch)
    con = db.connect(tmp_path / "crm.db", key=datakey.unwrap_password(U.PASSWORD, tmp_path / "keyring.json"))
    reviews = json.loads((con.execute("SELECT value FROM settings WHERE key='doc_reviews'").fetchone() or ["{}"])[0])
    reviews = {k: v for k, v in reviews.items() if not k.startswith("terms:")}
    if approved == "all":
        reviews.update({f"terms:{r[0]}": "2026-10-02" for r in con.execute("SELECT DISTINCT type FROM sessions")})
    if approved:
        reviews.update({"terms:family": "2026-10-02", "terms:*": "2026-10-02"})
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('doc_reviews', ?)", (json.dumps(reviews),))
    con.commit(); con.close()
    U._sign_in(A, c, time.time() + 30)
    return A, c

def test_a_1_9_studio_keeps_the_terms_it_approved_as_1_9_printed_them(tmp_path, monkeypatch):
    A, c = _studio_19(tmp_path, monkeypatch, True)
    said = dict(run(A, lambda: A.printed_terms("family")))
    assert said["Cancellation"].startswith(CANCEL_19) and said["Delivery"].startswith(DELIVERY_19)
    assert ok(A) and run(A, lambda: A.doc_reviewed("terms"))
    sheet = page(c, "/fees/sheet")
    assert "SAMPLE" not in sheet.split('<div class="page">', 1)[1] and REFUND_20 not in sheet
    assert "within 14 days of the session (21 for events)" in sheet

    assert run(A, lambda: A.C.delivery_default("family")) == "usb"
    others = run(A, lambda: [t["key"] for t in A.C.TYPES if t["key"] != "family" and A.C.TYPE_KIND[t["key"]] == "portrait"
                             and not A.C.POLICY[t["key"]].get("delivery_method")])
    assert all(run(A, lambda: A.C.delivery_default(k)) == "link" for k in others)
    hid = one(A, "SELECT id FROM households LIMIT 1")[0]
    sid = run(A, lambda: A.create_session(hid, "family"))
    terms = dict(run(A, lambda: A.quote_terms(A.session_full(sid), A.totals(sid))) and run(
        A, lambda: [list(t) for t in A.quote_terms(A.session_full(sid), {**A.totals(sid), "quoted": 300.0, "deposit_req": 100.0})]))
    assert terms["Cancellation"].startswith(CANCEL_19) and "on a USB drive" in terms["Delivery"]
    kept = run(A, lambda: A._setting_dict("review_marks")["terms:family"])
    assert (kept["on"], kept["by"]) == ("2026-10-02", "")
    save(A, c, notice_hours=72)
    assert not ok(A) and REFUND_20 in dict(run(A, lambda: A.printed_terms("family")))["Cancellation"]

def _quoted_19(A, c):

    for r in run(A, lambda: [tuple(r_) for r_ in A.q("SELECT id, type FROM sessions WHERE stage IN ('inquiry','quoted') ORDER BY id")]):
        if run(A, lambda: A.C.has_deposit_step(r[1]) and A._from_before_20(r[0]) and A.totals(r[0])["quoted"] > 0):
            c.post(f"/session/{r[0]}/quote/send", data={}, environ_base=E)
            return r[0], one(A, "SELECT MAX(id) FROM quote_versions WHERE session_id=?", (r[0],))[0], r[1]
    raise AssertionError("the 1.9 studio has no open session with a price")

def test_a_quote_of_an_older_session_is_never_cleaned_by_approving_the_new_sample(tmp_path, monkeypatch):

    from test_quote_old_words import SAYS
    A, c = _studio_19(tmp_path, monkeypatch, False)
    sid, vid, type_ = _quoted_19(A, c)
    text = page(c, f"/quote/{vid}")
    assert REFUND_20 not in text and "SAMPLE wording" in text
    preview = page(c, f"/session/{sid}/quote/preview")
    assert REFUND_20 not in preview and ">Approve this wording</button>" not in preview
    approve(c, type=type_)
    assert ok(A, type_) and REFUND_20 in page(c, f"/fees/sheet?type={type_}")
    text = page(c, f"/quote/{vid}")
    assert "SAMPLE wording" in text and SAYS in text and REFUND_20 not in text

    hid = one(A, "SELECT household_id FROM sessions WHERE id=?", (sid,))[0]
    assert ">Prepare updated quote</button>" in page(c, f"/c/{hid}?s={sid}")
    c.post(f"/session/{sid}/quote/send", data={}, environ_base=E)
    new = one(A, "SELECT MAX(id) FROM quote_versions WHERE session_id=?", (sid,))[0]
    text = page(c, f"/quote/{new}")
    assert new != vid and REFUND_20 in text and "SAMPLE wording" not in text

def test_a_quote_in_words_approved_before_2_stays_clean(tmp_path, monkeypatch):
    A, c = _studio_19(tmp_path, monkeypatch, "all")
    sid, vid, type_ = _quoted_19(A, c)
    assert ok(A, type_) and "SAMPLE wording" not in page(c, f"/quote/{vid}")
    save_type(A, type_, notice_hours=72)
    assert not ok(A, type_) and "SAMPLE wording" not in page(c, f"/quote/{vid}")
    approve(c, type=type_)
    assert "SAMPLE wording" not in page(c, f"/quote/{vid}")

def test_a_studio_that_ran_an_earlier_2_0_build_never_gets_1_9s_words(studio):

    A, c = studio
    _sid, vid = quote(A, c)
    run(A, lambda: A._put_setting("doc_reviews", json.dumps({"terms:family": "2026-12-20", "terms:*": "2026-12-20", "agreement:*": "2026-12-20"})))
    run(A, lambda: A._put_setting("sids_before_20", "0"))
    assert "SAMPLE wording" not in page(c, f"/quote/{vid}")
    run(A, A._mark_terms_before_2)
    assert not ok(A) and not run(A, lambda: A.doc_reviewed("terms")) and run(A, lambda: A.doc_reviewed("agreement", "family"))
    said = dict(run(A, lambda: A.printed_terms("family")))
    assert REFUND_20 in said["Cancellation"] and "SAMPLE wording" not in page(c, f"/quote/{vid}")
    assert run(A, lambda: A.C.delivery_default("family")) == "link"
    assert one(A, "SELECT 1 FROM audit WHERE action LIKE 'Updated to 2.0: approve your terms again.%the price list%'")

def test_the_price_lists_code_is_the_same_after_the_update(tmp_path, monkeypatch):
    import datakey
    import db
    import test_upgrade_from_190 as U
    from test_upgrade_from_190 import _open_studio
    A, c = _open_studio(tmp_path, monkeypatch)
    con = db.connect(tmp_path / "crm.db", key=datakey.unwrap_password(U.PASSWORD, tmp_path / "keyring.json"))
    cur = con.execute("SELECT MAX(id) FROM fee_schedules").fetchone()[0]
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('price_approvals', ?)",
                (json.dumps({str(cur): {"on": "2026-06-17", "code": "2026061701"}}),))
    con.commit(); con.close()
    U._sign_in(A, c, time.time() + 30)
    now = run(A, lambda: A.current_schedule()["id"])
    assert now == cur + 1 and run(A, lambda: A.sched_code(now)) == "2026061701"
    assert "(2026061701)" in page(c, "/fees/sheet")
    items = run(A, lambda: A.current_schedule()["items"])
    c.post("/settings?tab=prices", data={"fees_posted": "1", "fee_amt_0": str(items[0]["amount"] + 5)}, environ_base=E)
    assert run(A, lambda: A.sched_code(A.current_schedule()["id"])) not in ("", "2026061701")

def test_a_1_9_studio_that_never_approved_gets_the_new_sample(tmp_path, monkeypatch):
    A, c = _studio_19(tmp_path, monkeypatch, False)
    said = dict(run(A, lambda: A.printed_terms("family")))
    assert REFUND_20 in said["Cancellation"] and not ok(A) and not run(A, lambda: A.doc_reviewed("terms"))
    text = page(c, "/fees/sheet?type=family")
    assert "SAMPLE wording" in text and REFUND_20 in text

def _agreement(A, c, sid):
    import html as H
    return H.unescape(c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True))

def _updated_quote(A, c, sid):
    c.post(f"/session/{sid}/quote/send", data={}, environ_base=E)
    return page(c, f"/quote/{one(A, 'SELECT MAX(id) FROM quote_versions WHERE session_id=?', (sid,))[0]}")

def _moved_19(tmp_path, monkeypatch, out=None):

    A, c = _studio_19(tmp_path, monkeypatch, False)
    sid, vid, type_ = _quoted_19(A, c)
    if not run(A, lambda: A.q("SELECT 1 FROM documents WHERE session_id=? AND kind='agreement'", (sid,), one=True)):
        run(A, lambda: A.x("INSERT INTO documents (session_id, kind) VALUES (?, 'agreement')", (sid,)))
    run(A, lambda: A.x("UPDATE documents SET status='needed', sent=NULL, signed=NULL WHERE session_id=? AND kind='agreement'", (sid,)))
    if out:
        c.post(f"/session/{sid}/docs/sent", data={"kind": "agreement"}, environ_base=E)
        if out == "signed":
            run(A, lambda: A.x("UPDATE documents SET status='signed', signed='2026-12-11' WHERE session_id=? AND kind='agreement'", (sid,)))
            run(A, A._snapshot_signed)
    return A, c, sid, type_

def test_an_agreement_not_out_yet_moves_with_the_updated_quote(tmp_path, monkeypatch):
    A, c, sid, type_ = _moved_19(tmp_path, monkeypatch)
    assert REFUND_20 not in _agreement(A, c, sid)
    approve(c, type=type_)
    assert REFUND_20 not in _agreement(A, c, sid)
    assert REFUND_20 in _updated_quote(A, c, sid)
    text = _agreement(A, c, sid)
    cancel = dict(run(A, lambda: A.printed_terms(type_)))["Cancellation"]
    assert cancel in text and run(A, lambda: A.agreement_terms_behind(sid)) == ""

@pytest.mark.parametrize("out", ["sent", "signed"])
def test_an_agreement_that_went_out_stays_and_the_photographer_is_told(tmp_path, monkeypatch, out):
    A, c, sid, type_ = _moved_19(tmp_path, monkeypatch, out)
    was = run(A, lambda: A.signed_copy("agreement", sid)) if out == "signed" else None
    approve(c, type=type_)
    hid = one(A, "SELECT household_id FROM sessions WHERE id=?", (sid,))[0]
    assert "earlier terms" not in page(c, f"/c/{hid}?s={sid}") and "agreement-changed" not in page(c, f"/c/{hid}?s={sid}")
    assert REFUND_20 in _updated_quote(A, c, sid)
    text = page(c, f"/c/{hid}?s={sid}")
    if out == "signed":
        assert "The signed agreement has your earlier terms, and the quote has the ones you approved since. Tell the client, or have it signed again." in text
        assert run(A, lambda: A.signed_copy("agreement", sid)) == was and REFUND_20 not in _agreement(A, c, sid)
    else:
        assert "The agreement you sent has your earlier terms, and this quote has the ones you approved since. Send the agreement again." in text
        assert "has changed since: the terms." in text
        c.post(f"/session/{sid}/docs/sent", data={"kind": "agreement", "again": "1"}, environ_base=E)
        assert "has changed since" not in page(c, f"/c/{hid}?s={sid}") and REFUND_20 in _agreement(A, c, sid)

def test_a_new_session_of_a_type_approved_before_2_says_1_9s_terms_on_both(tmp_path, monkeypatch):
    A, c = _studio_19(tmp_path, monkeypatch, True)
    hid = one(A, "SELECT id FROM households LIMIT 1")[0]
    sid = run(A, lambda: A.create_session(hid, "family"))
    c.post(f"/session/{sid}/money", data={"what": "line", "label": "Family session", "amount": "300"}, environ_base=E)
    quote_, text = _updated_quote(A, c, sid), _agreement(A, c, sid)
    cancel = dict(run(A, lambda: A.printed_terms("family")))["Cancellation"]
    assert cancel.startswith(CANCEL_19) and cancel in quote_ and cancel in text and REFUND_20 not in text

def test_no_new_number_for_a_booked_quote_by_a_request_made_by_hand(studio):
    A, c = studio
    sid, vid = quote(A, c)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    set_type(A, notice_hours=72)
    r = c.post(f"/session/{sid}/quote/send", data={}, environ_base=E, follow_redirects=True)
    assert "The quote was booked, so it stays as agreed." in r.get_data(as_text=True)
    assert c.post(f"/session/{sid}/quote/send", data={}, headers={"X-Quote-Fetch": "1"}, environ_base=E).status_code == 409
    assert one(A, "SELECT MAX(id), COUNT(*) FROM quote_versions WHERE session_id=?", (sid,))[:] == (vid, 1)
    c.post(f"/session/{sid}/quote/replace", environ_base=E)
    c.post(f"/session/{sid}/quote/send", data={}, environ_base=E)
    assert one(A, "SELECT COUNT(*) FROM quote_versions WHERE session_id=?", (sid,))[0] == 2

