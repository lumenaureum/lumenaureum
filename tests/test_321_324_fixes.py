import os
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, jpeg, make_studio, new_session, one, run, sql
from journey_walker import parse
from test_305_journeys import page_of, quoted, upload

PIN = date(2026, 11, 18)

def dd(n):
    return (PIN + timedelta(days=n)).isoformat()

def pin_clock(A, monkeypatch, on=PIN):

    real = A.datetime
    instant = datetime(on.year, on.month, on.day, 12, 0, tzinfo=timezone.utc)

    class Pinned(real):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
    monkeypatch.setattr(A, "datetime", Pinned)
    monkeypatch.setattr(A, "today", lambda: on)

@pytest.fixture
def studio(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    pin_clock(A, monkeypatch)
    return A, c

def book(A, c, sid, delivery="usb"):
    quoted(A, c, sid, sent=False)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)

def pay(c, sid, amount, kind="balance", once="p"):
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": kind, "amount": "%.2f" % amount, "method": "cash",
                                         "received": dd(0), "once": once}, environ_base=E)

def refund_form(p, row_id):
    row = next((n for n in parse(p).iter() if n.get("id") == row_id), None)
    assert row is not None, parse(p).words()[:600]
    form = next(f for f in row.iter() if f.tag == "form")
    return row, form, {i.get("name"): i for i in form.iter() if i.tag == "input"}

def test_321_an_overpayment_refunds_part_and_keeps_the_rest_as_a_credit(studio):
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=dd(14), delivery_method="usb")
    book(A, c, sid)
    due = run(A, lambda: A.totals(sid)["due"])
    pay(c, sid, due + 50, kind="deposit", once="over")
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    row, form, inputs = refund_form(p, "overpaid-credit")
    amt = inputs["amount"]

    assert amt.get("type") == "number" and abs(float(amt.get("value")) - 50) < 0.01 and abs(float(amt.get("max")) - 50) < 0.01
    assert inputs["kind"].get("value") == "refund" and "refund" in form.get("data-confirm")
    fields = {k: v.get("value") for k, v in inputs.items()}
    fields["amount"] = "20.00"
    c.post(form.get("action"), data=fields, environ_base=E)
    assert one(A, "SELECT kind, amount FROM payments WHERE session_id=? ORDER BY id DESC", (sid,))[:] == ("refund", -20.0)
    assert abs(run(A, lambda: A.totals(sid)["due"]) + 30) < 0.01
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    row, form, inputs = refund_form(p, "overpaid-credit")
    assert "$30.00" in row.words() and abs(float(inputs["amount"].get("value")) - 30) < 0.01
    fields = {k: v.get("value") for k, v in inputs.items()}
    c.post(form.get("action"), data=fields, environ_base=E)
    assert abs(run(A, lambda: A.totals(sid)["due"])) < 0.01
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    assert not [n for n in parse(p).iter() if n.get("id") == "overpaid-credit"]

def test_321_a_retouching_credit_refunds_part_too(studio):
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=dd(14), delivery_method="usb")
    quoted(A, c, sid, sent=False)
    c.post(f"/session/{sid}/quote/fee", data={"fee_key": "retouch", "qty": "2", "once": "rt"}, environ_base=E)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    pay(c, sid, run(A, lambda: A.totals(sid)["due"]), kind="deposit", once="all")
    tid = one(A, "SELECT id FROM tasks WHERE session_id=? AND title='Send retouched photos'", (sid,))[0]
    c.post("/close", data={"task": tid, "outcome": "na", "note_why": "No retouching for this session"}, environ_base=E)
    credit = -run(A, lambda: A.totals(sid)["due"])
    assert credit > 1
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    _row, form, inputs = refund_form(p, "retouch-credit")
    assert abs(float(inputs["amount"].get("value")) - credit) < 0.01 and abs(float(inputs["amount"].get("max")) - credit) < 0.01
    fields = {k: v.get("value") for k, v in inputs.items()}
    fields["amount"] = "1.00"
    c.post(form.get("action"), data=fields, environ_base=E)
    assert abs(run(A, lambda: A.totals(sid)["due"]) + credit - 1) < 0.01

def usb_proofs_online(A, c):

    sid = new_session(A, "family", "inquiry", shoot_date=dd(7), delivery_method="usb")
    book(A, c, sid)
    sql(A, "UPDATE documents SET status='signed', sent=?, signed=? WHERE session_id=?", (dd(-5), dd(-5), sid))
    pay(c, sid, 100, kind="deposit", once=f"d{sid}")
    sql(A, "UPDATE sessions SET start_time='00:01', stops='Riverside Park', intake=? WHERE id=?",
        ('{"who": "four of us", "interests": "the dog", "looks": "casual", "outfits": "2"}', sid))
    sql(A, "UPDATE tasks SET done=?, outcome='done' WHERE session_id=? AND stage IN ('booked','inquiry','quoted') AND done IS NULL",
        (dd(-3), sid))
    sql(A, "UPDATE sessions SET shoot_date=? WHERE id=?", (dd(-20), sid))
    c.post(f"/session/{sid}/quick", data={"act": "shot"}, environ_base=E)
    for i in range(2):
        upload(c, sid, f"family-{i}.jpg", jpeg("gray"), "export")
    sql(A, "INSERT INTO galleries (session_id, key, built_at, upload_state, uploaded_at, proof, cw_fixed) "
           "VALUES (?, 'k', ?, 'up', ?, 1, 'none')", (sid, dd(-12), dd(-12)))
    sql(A, "UPDATE sessions SET gallery_built=? WHERE id=?", (dd(-12), sid))
    run(A, lambda: A.advance(sid))
    return sid

def acts_of(A, sid):
    return run(A, lambda: A.build_actions(only_sid=sid))

def handover(acts, sid):
    return next(a_ for a_ in acts if a_.get("close") == {"sid": sid, "step": "sd_shipped"})

def test_322_before_the_invoice_the_handover_names_the_invoice_then_the_balance_has_its_own_row(studio):
    A, c = studio
    sid = usb_proofs_online(A, c)
    sql(A, "UPDATE sessions SET retouch_picks='family-0.jpg: brighten', first_visit=? WHERE id=?", (dd(-10), sid))
    run(A, lambda: A.advance(sid))
    due = run(A, lambda: A.totals(sid)["due"])
    assert due > 0.005
    acts = acts_of(A, sid)
    whats = [a_.get("what") or "" for a_ in acts]
    hand = handover(acts, sid)
    money_ = run(A, lambda: A.money(due))

    assert not [w_ for w_ in whats if " owes " in w_], whats
    assert any(w_.startswith(f"Send the invoice ({money_} balance") for w_ in whats), whats
    assert hand.get("wait") == "After payment" and f"send the invoice ({money_}) first" in hand.get("detail", ""), hand
    page = parse(c.get(page_of(sid), environ_base=E).get_data(as_text=True)).words()
    assert f"send the invoice ({money_}) first" in page

    tid = one(A, "SELECT id FROM tasks WHERE session_id=? AND title='Send invoice'", (sid,))[0]
    c.post(f"/task/{tid}", data={"set": "1"}, environ_base=E)
    acts = acts_of(A, sid)
    assert [a_ for a_ in acts if " owes " in (a_.get("what") or "")], [a_.get("what") for a_ in acts]
    hand = handover(acts, sid)
    assert f"{money_} first, then record the handover" in hand.get("detail", "") and "invoice" not in hand.get("detail", ""), hand

def retouch_step(A, sid):
    wf = run(A, lambda: A.workflow(sid))
    return next(st_ for g_ in wf["stages"] for st_ in g_["steps"] if st_["label"] == "Send retouched photos")

@pytest.mark.parametrize("picks", ["favorites only", "nothing"])
def test_323_after_the_handover_with_nothing_to_retouch_there_is_no_retouching_step(studio, picks):
    A, c = studio
    sid = usb_proofs_online(A, c)
    if picks == "favorites only":
        sql(A, "UPDATE sessions SET favorites='family-1.jpg', first_visit=? WHERE id=?", (dd(-10), sid))
    run(A, lambda: A.advance(sid))
    pay(c, sid, run(A, lambda: A.totals(sid)["due"]), once="bal")
    bid = one(A, "SELECT id FROM tasks WHERE session_id=? AND title='Back up photos'", (sid,))[0]
    c.post("/close", data={"task": bid, "outcome": "na", "note_why": "Kept on my own drive"}, environ_base=E)
    assert not retouch_step(A, sid)["done"]
    c.post(f"/session/{sid}/quick", data={"act": "mark", "field": "sd_shipped"}, environ_base=E)
    run(A, lambda: A.advance(sid))
    assert one(A, "SELECT sd_shipped FROM sessions WHERE id=?", (sid,))[0]
    st_ = retouch_step(A, sid)
    assert st_["done"] and not st_.get("outcome") and st_.get("na_why") == "nothing picked to retouch", st_
    whats = [(a_.get("what") or "") for a_ in acts_of(A, sid)]
    assert not [w_ for w_ in whats if "etouch" in w_], whats

    sql(A, "UPDATE sessions SET retouch_picks='family-0.jpg: brighten' WHERE id=?", (sid,))
    st_ = retouch_step(A, sid)
    assert not st_["done"], st_

def test_323_retouch_picks_keep_their_step_after_the_handover(studio):
    A, c = studio
    sid = usb_proofs_online(A, c)
    sql(A, "UPDATE sessions SET retouch_picks='family-0.jpg: brighten', first_visit=? WHERE id=?", (dd(-10), sid))
    run(A, lambda: A.advance(sid))
    pay(c, sid, run(A, lambda: A.totals(sid)["due"]), once="bal")
    c.post(f"/session/{sid}/quick", data={"act": "mark", "field": "sd_shipped"}, environ_base=E)
    run(A, lambda: A.advance(sid))
    assert not retouch_step(A, sid)["done"]
    whats = [(a_.get("what") or "") for a_ in acts_of(A, sid)]
    assert [w_ for w_ in whats if w_.startswith("Retouch 1 photo")], whats

def test_324_the_gallery_line_keeps_what_it_knew_while_a_check_reads_the_host(tmp_path, monkeypatch):

    from test_310_fixes import closed_usb_gallery_online
    A, c = make_studio(tmp_path, monkeypatch)
    sid, _w = closed_usb_gallery_online(A, c)
    hook = next(fn for fn in A.hooks.client_online if fn.__name__ == "client_online")
    g_ = hook.__globals__
    g_["LAST_CHECK"].clear()
    act = lambda: next(n for n in parse(c.get(page_of(sid), environ_base=E).get_data(as_text=True)).iter()
                       if n.get("id") == "gal-activity").words()
    assert act().startswith("Not checked yet")
    seen = []
    real_seen_at = g_["seen_at"]

    def reading(gid):
        seen.append(((g_["LAST_CHECK"].get("sid") or {}).get(sid), g_["LAST_CHECK"].get("at")))
        return real_seen_at(gid)
    check = next(fn for fn in A.hooks.client_checks if fn.__name__ == "client_check")
    try:
        g_["seen_at"] = reading
        run(A, lambda: check([sid]))
    finally:
        g_["seen_at"] = real_seen_at
    assert seen == [(None, None)], seen
    assert (g_["LAST_CHECK"].get("sid") or {}).get(sid)
    assert act().startswith("Not opened yet")

