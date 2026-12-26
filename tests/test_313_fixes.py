import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, run, sql
from journey_walker import parse
from test_305_journeys import page_of, quoted

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def paid_in_full(A, c, delivery, retouch_qty=2):
    sid = new_session(A, "family", "inquiry", shoot_date=day(14), delivery_method=delivery)
    quoted(A, c, sid, sent=False)
    if retouch_qty:
        c.post(f"/session/{sid}/quote/fee", data={"fee_key": "retouch", "qty": str(retouch_qty), "once": "rt"}, environ_base=E)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    due = run(A, lambda: A.totals(sid)["due"])
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "deposit", "amount": "%.2f" % due, "method": "cash",
                                         "received": day(0), "once": "all"}, environ_base=E)
    return sid

def refund(c, sid, amount, after=None):
    data = {"what": "payment", "kind": "refund", "amount": "%.2f" % amount, "method": "cash", "received": day(0),
            "once": f"r{amount}"}
    if after:
        data["after_refund"] = after
    c.post(f"/session/{sid}/money", data=data, environ_base=E)

def online_download_gallery(A, sid):

    sql(A, "UPDATE sessions SET stage='shot', shoot_date=?, gallery_built=? WHERE id=?", (day(-3), day(-1), sid))
    sql(A, "INSERT INTO galleries (session_id, key, built_at, upload_state, uploaded_at, cw_fixed) VALUES (?, 'k', ?, 'up', ?, 'none')",
        (sid, day(-1), day(-1)))

def refund_history(A, sid):
    return [r[0] for r in A.connect().execute("SELECT action FROM audit WHERE session_id=? AND action LIKE '%refund%'", (sid,))]

def test_313a_a_credit_given_back_leaves_no_release_line_or_hold(studio):
    A, c = studio
    sid = paid_in_full(A, c, "link")
    tid = one(A, "SELECT id FROM tasks WHERE session_id=? AND title='Send retouched photos'", (sid,))[0]
    c.post("/close", data={"task": tid, "outcome": "na", "note_why": "No retouching for this session"}, environ_base=E)
    credit = -run(A, lambda: A.totals(sid)["due"])
    assert credit > 0.005
    refund(c, sid, credit)
    assert abs(run(A, lambda: A.totals(sid)["due"])) < 0.01
    online_download_gallery(A, sid)
    t = parse(c.get(page_of(sid), environ_base=E).get_data(as_text=True)).words()
    assert "releases once nothing is owed" not in t and "Hold again" not in t
    assert not [h for h in refund_history(A, sid) if "releases once nothing is owed" in h], refund_history(A, sid)

def test_313a_a_refund_of_money_paid_toward_the_price_can_still_be_held(studio):
    A, c = studio
    sid = paid_in_full(A, c, "link", retouch_qty=0)
    refund(c, sid, 100, after="release")
    online_download_gallery(A, sid)
    t = parse(c.get(page_of(sid), environ_base=E).get_data(as_text=True)).words()
    assert "After the refund, the gallery is released once nothing is owed." in t and "Hold again" in t

def test_313a_a_refund_with_money_still_owed_still_says_so(studio):
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=day(14), delivery_method="link")
    quoted(A, c, sid, sent=False)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "deposit", "amount": "100", "method": "cash",
                                         "received": day(0), "once": "dep"}, environ_base=E)
    refund(c, sid, 50, after="release")
    online_download_gallery(A, sid)
    t = parse(c.get(page_of(sid), environ_base=E).get_data(as_text=True)).words()
    assert "After the refund, the gallery is released once nothing is owed." in t and "Hold again" in t
    assert [h for h in refund_history(A, sid) if "After this refund, the gallery releases once nothing is owed" in h]

def test_313b_a_session_with_no_gallery_says_the_photos(studio):
    A, c = studio
    sid = paid_in_full(A, c, "usb", retouch_qty=0)
    refund(c, sid, 100, after="release")
    hist = refund_history(A, sid)
    assert [h for h in hist if "After this refund, the photos are released once nothing is owed" in h], hist
    assert not [h for h in hist if "the gallery" in h], hist

def test_313c_an_overpayment_shows_as_a_credit_and_refunds_in_one_tap(studio):
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=day(14), delivery_method="usb")
    quoted(A, c, sid, sent=False)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    due = run(A, lambda: A.totals(sid)["due"])
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "deposit", "amount": "%.2f" % (due + 50), "method": "cash",
                                         "received": day(0), "once": "over"}, environ_base=E)
    assert abs(run(A, lambda: A.totals(sid)["due"]) + 50) < 0.01
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    row = next((n for n in parse(p).iter() if n.get("id") == "overpaid-credit"), None)
    assert row is not None and "$50.00" in row.words() and "Record refund" in row.words(), parse(p).words()[:600]
    form = next(f for f in row.iter() if f.tag == "form")
    fields = {i.get("name"): i.get("value") for i in form.iter() if i.tag == "input"}
    assert fields["kind"] == "refund" and abs(float(fields["amount"]) - 50) < 0.01
    c.post(form.get("action"), data=fields, environ_base=E)
    assert one(A, "SELECT kind, amount FROM payments WHERE session_id=? ORDER BY id DESC", (sid,))[:] == ("refund", -50.0)
    assert abs(run(A, lambda: A.totals(sid)["due"])) < 0.01
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    t = parse(p).words()
    assert not [n for n in parse(p).iter() if n.get("id") == "overpaid-credit"]

    assert "releases once nothing is owed" not in t and "Hold again" not in t
    assert not [h for h in refund_history(A, sid) if "once nothing is owed" in h or "held until" in h], refund_history(A, sid)

@pytest.mark.parametrize("stage", ["shot", "closed"])
def test_313c_the_credit_shows_at_later_stages_too(studio, stage):
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=day(14), delivery_method="usb")
    quoted(A, c, sid, sent=False)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    due = run(A, lambda: A.totals(sid)["due"])
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "deposit", "amount": "%.2f" % (due + 50), "method": "cash",
                                         "received": day(0), "once": "over"}, environ_base=E)
    sql(A, "UPDATE sessions SET stage=?, shoot_date=? WHERE id=?", (stage, day(-3), sid))
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    assert [n for n in parse(p).iter() if n.get("id") == "overpaid-credit"]

def test_313c_a_retouching_credit_is_not_said_twice(studio):
    A, c = studio
    sid = paid_in_full(A, c, "usb")
    tid = one(A, "SELECT id FROM tasks WHERE session_id=? AND title='Send retouched photos'", (sid,))[0]
    c.post("/close", data={"task": tid, "outcome": "na", "note_why": "No retouching for this session"}, environ_base=E)
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    ids = [n.get("id") for n in parse(p).iter()]
    assert "retouch-credit" in ids and "overpaid-credit" not in ids

