from datetime import timedelta

import pytest

from clockpin import CALM, freeze_clock
from helpers import signed_in_client
from journey_env import E, day, make_studio, one, run, sql

@pytest.fixture
def studio(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    from types import SimpleNamespace as NS
    s = NS(A=A, c=c)
    s.rows = lambda q, *a: [tuple(r) for r in sql_all(A, q, a)]

    def go(n):
        freeze_clock(monkeypatch, on=CALM + timedelta(days=n))
        s.c = signed_in_client(A)

    def post(url, **data):
        r = s.c.post(url, data=data, environ_base=E)
        assert r.status_code in (200, 302, 303) and "/login" not in r.headers.get("Location", ""), (url, r.status_code)
        with s.c.session_transaction() as ss:
            return ss.pop("notice", "") or ""

    def pay(sid, kind, amount, on):
        return post(f"/session/{sid}/money", what="payment", kind=kind, amount=str(amount), received=on, method="cash")

    def booked(intake=True, shoot=40, first=True):

        sid = run(A, lambda: A.create_session(1, "family", shoot_date=day(shoot)))
        post(f"/session/{sid}/money", what="line", label="Family session", amount="300", taxable="0", taxable_shown="1")
        with A.app.test_request_context():
            quoted = A.totals(sid)["quoted"]
        post(f"/session/{sid}/quote/send", total=f"{quoted:.2f}")
        post(f"/quote/{one(A, 'SELECT MAX(id) FROM quote_versions')[0]}/sent")
        post(f"/session/{sid}/quick", act="book")
        post(f"/session/{sid}/quick", act="sign", kind="agreement")
        if intake:
            post(f"/session/{sid}/intake/send")
        if first:
            post(f"/session/{sid}/invoice/deposit-sent")
        go(3)
        pay(sid, "deposit", "100.00", day(3))
        return sid

    def totals(sid):
        with A.app.test_request_context():
            return dict(A.totals(sid))
    s.go, s.post, s.pay, s.booked, s.totals = go, post, pay, booked, totals
    return s

def sql_all(A, q, a=()):
    con = A.connect()
    try:
        return con.execute(q, a).fetchall()
    finally:
        con.close()

def test_mark_done_on_send_the_invoice_files_the_balance_invoice(studio):
    s = studio
    sid = s.booked()
    issued = s.rows("SELECT * FROM bill_snapshots")
    first = s.rows("SELECT number FROM doc_numbers WHERE kind='INV'")[0][0]
    before = s.totals(sid)
    s.go(40), s.post(f"/session/{sid}/quick", act="shot")
    s.go(47)
    tid = s.rows("SELECT id FROM tasks WHERE title='Send invoice' AND session_id=?", sid)[0][0]
    s.post(f"/task/{tid}", set="1")
    second = s.rows("SELECT number FROM doc_numbers WHERE kind='INV'")[0][0]
    assert second != first and s.rows("SELECT number FROM invoice_sent") == [(second,)]
    assert s.rows("SELECT outcome FROM tasks WHERE id=?", tid) == [("done",)]
    data = s.rows("SELECT data FROM bill_snapshots WHERE number=?", second)[0][0]
    assert first in data
    assert [r for r in s.rows("SELECT * FROM bill_snapshots") if first in str(r[:3])] == issued
    after = s.totals(sid)
    assert {k: after[k] for k in ("quoted", "paid", "due")} == {k: before[k] for k in ("quoted", "paid", "due")}

def test_mark_done_leaves_an_invoice_for_the_whole_as_it_is(studio):
    s = studio
    sid = s.booked()
    s.go(40), s.post(f"/session/{sid}/quick", act="shot"), s.go(41)
    s.post(f"/session/{sid}/invoice/issue")
    was = s.rows("SELECT * FROM bill_snapshots ORDER BY 1"), s.rows("SELECT kind, number FROM doc_numbers ORDER BY 2")
    tid = s.rows("SELECT id FROM tasks WHERE title='Send invoice' AND session_id=?", sid)[0][0]
    s.post(f"/task/{tid}", set="1"), s.post(f"/task/{tid}", set="0"), s.post(f"/task/{tid}", set="1")
    assert (s.rows("SELECT * FROM bill_snapshots ORDER BY 1"), s.rows("SELECT kind, number FROM doc_numbers ORDER BY 2")) == was

def leads(s, sid):
    with s.A.app.test_request_context():
        return [a.get("what") for a in s.A.build_actions() if f"/session/{sid}" in str(a["who"].get("link")) or f"s={sid}" in str(a["who"].get("link"))]

def test_intake_questions_never_sent_are_not_needed_after_the_shoot(studio):
    s = studio
    sid = s.booked(intake=False)
    s.go(40), s.post(f"/session/{sid}/quick", act="shot")
    assert s.rows("SELECT outcome, note FROM step_closes WHERE session_id=? AND step='intake_done'", sid) == \
        [("na", "Settled: not needed after the shoot")]
    assert any("Not needed: " in r[0] and "Intake answers" in r[0] for r in s.rows("SELECT action FROM audit WHERE session_id=?", sid))
    s.go(60)
    assert "Send the intake questions" not in leads(s, sid) and leads(s, sid)

def test_intake_questions_that_were_sent_stay_open(studio):
    s = studio
    sid = s.booked(intake=True)
    s.go(40), s.post(f"/session/{sid}/quick", act="shot")
    assert not s.rows("SELECT 1 FROM step_closes WHERE session_id=? AND step='intake_done'", sid)

def test_a_session_already_shot_at_the_update_is_no_longer_led_by_them(studio):
    s = studio
    sid = s.booked(intake=False)
    s.go(40), s.post(f"/session/{sid}/quick", act="shot")
    sql(s.A, "DELETE FROM step_closes")
    was = s.rows("SELECT * FROM step_closes"), s.rows("SELECT COUNT(*) FROM audit WHERE session_id=?", sid)
    s.A._unlocked_once.clear()
    s.A.on_unlock()
    s.go(60)
    assert leads(s, sid) and not any("intake" in w.lower() for w in leads(s, sid))
    assert (s.rows("SELECT * FROM step_closes"), s.rows("SELECT COUNT(*) FROM audit WHERE session_id=?", sid)) == was

def test_the_mileage_help_says_when_the_rate_is_taken(studio):
    page = studio.c.get("/setup/money", environ_base=E).get_data(as_text=True).replace("&#39;", "'")
    assert "Each trip keeps the rate set on the day you type it in. Enter last year's trips before you change the rate." in page

def test_a_payment_partly_refunded_is_not_voided_before_its_refund(studio):
    s = studio
    sid = s.booked()
    s.pay(sid, "refund", "60.00", day(3))
    pid, rid = (s.rows("SELECT id FROM payments WHERE kind=?", k)[0][0] for k in ("deposit", "refund"))
    before = s.totals(sid), s.rows("SELECT * FROM payments"), s.rows("SELECT * FROM tax_adjustments"), s.rows("SELECT * FROM bill_snapshots")
    said = s.post(f"/money/payment/{pid}/delete", set="void")
    assert said == ("$60.00 of this money was already refunded, or used as a credit on another session. Void that refund or credit first, "
                    "then this. Nothing was changed.")
    assert (s.totals(sid), s.rows("SELECT * FROM payments"), s.rows("SELECT * FROM tax_adjustments"), s.rows("SELECT * FROM bill_snapshots")) == before
    s.post(f"/money/payment/{rid}/delete", set="void")
    s.post(f"/money/payment/{pid}/delete", set="void")
    assert s.totals(sid)["paid"] == 0
    assert "Restore the payment first" in s.post(f"/money/payment/{rid}/delete", set="restore") and s.totals(sid)["paid"] == 0
    s.post(f"/money/payment/{pid}/delete", set="restore")
    s.post(f"/money/payment/{rid}/delete", set="restore")
    assert s.totals(sid)["paid"] == 40

@pytest.mark.parametrize("typed, taken", [("12,50", None), ("7,99", None), ("1.234,56", None), ("$12,5", None), ("1,250", 1250.0),
                                          ("1,250.00", 1250.0), ("12.50", 12.5), ("1,234,567", 1234567.0), ("$1,200 ", 1200.0)])
def test_a_decimal_comma_is_refused_and_a_thousands_comma_read(studio, typed, taken):
    s = studio
    assert s.A.num(typed, None) == taken
    s.go(0)
    said = s.post("/money/overhead", label="Lens cloth", amount=typed, date=day(0))
    if taken is None:
        assert said == "Type an amount as a number, such as 150 or 149.50. Nothing was saved." and not s.rows("SELECT * FROM expenses")
    else:
        assert s.rows("SELECT amount FROM expenses") == [(taken,)]

def invoiced(s, shoot=10, first=True):

    sid = s.booked(shoot=shoot, first=first)
    s.go(shoot), s.post(f"/session/{sid}/quick", act="shot"), s.go(shoot + 1)
    s.post(f"/task/{s.rows('SELECT id FROM tasks WHERE title=? AND session_id=?', 'Send invoice', sid)[0][0]}", set="1")
    return sid

def says(s, sid, month="2026-07"):

    import re
    from urllib.parse import unquote
    with s.A.app.test_request_context():
        s_ = s.A.session_full(sid)
        r_, late = s.A.payment_reminder(s_), s.A.overdue(s_)["amount"]
        row = next((a for a in s.A.build_actions() if " owes " in (a.get("what") or "") or "balance first" in (a.get("what") or "")), {})
        stmt = [i["due_on"] for m in ("2026-06", month) for i in s.A.statement_ctx(1, m)["invoices"] if re.fullmatch(r"INV-\d+-\d+", i["number"])]
    page = words(s.c.get("/money", environ_base=E).get_data(as_text=True))
    return late, r_["words"], unquote(r_["mailto"]), row, page, stmt

def words(page):
    import html
    import re
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))

def test_a_balance_due_on_delivery_is_not_late_before_the_photos_were_offered(studio):
    s = studio
    sid = invoiced(s)
    paper = s.rows("SELECT * FROM bill_snapshots")
    s.go(80)
    late, said, mail, row, page, stmt = says(s, sid, "2026-06")
    assert late == 0 and said.endswith(", due on delivery") and not row.get("when")
    assert "balance for your family session is due on delivery. Your photos are released once it is paid." in mail and "It was due" not in mail
    assert "due on delivery" in page and "was due" not in page and "overdue" not in page.lower()
    assert stmt and set(stmt) == {"on delivery"}
    assert s.rows("SELECT * FROM bill_snapshots") == paper

def test_it_is_late_from_the_day_after_they_were_offered(studio):
    s = studio
    sid = invoiced(s)
    s.go(80)
    sql(s.A, "UPDATE sessions SET sd_shipped=? WHERE id=?", (day(80), sid))
    assert says(s, sid)[0] == 0
    s.go(81)
    late, said, mail, row, page, stmt = says(s, sid)
    assert late == 200 and "was due" in said and "It was due" in mail and "was due" in page
    with s.A.app.test_request_context():
        assert s.A.overdue(s.A.session_full(sid))["since"] == day(80)

def offered(s, sid):
    with s.A.app.test_request_context():
        return s.A.photos_offered(sid)

def test_what_counts_as_offered(studio):
    s = studio
    sid = invoiced(s)
    assert offered(s, sid) is None
    sql(s.A, "INSERT INTO galleries (session_id, key, built_at, upload_state, uploaded_at, proof) VALUES (?, 'k', ?, 'up', ?, 1)", (sid, day(20), day(20)))
    with s.A.app.test_request_context():
        assert s.A.app.config["gallery_proofs"](sid)
    assert offered(s, sid) is None
    sql(s.A, "UPDATE galleries SET proof=0")
    assert offered(s, sid) == day(20)
    sql(s.A, "UPDATE galleries SET upload_state='', uploaded_at=NULL")
    assert offered(s, sid) is None
    sql(s.A, "INSERT INTO arca_files (session_id, set_id, made_at, fingerprint, collect_state) VALUES (?, 'x', ?, 'f', 'waiting')", (sid, day(21)))
    assert offered(s, sid) is None
    sql(s.A, "UPDATE arca_files SET collect_state='collected', collected_at=?", (day(22) + "T10:00:00",))
    assert offered(s, sid) == day(22)
    sql(s.A, "DELETE FROM arca_files")
    sql(s.A, "INSERT INTO step_closes (session_id, step, outcome, note, at) VALUES (?, 'sd_shipped', 'na', '', ?)", (sid, day(23)))
    assert offered(s, sid) == day(23)
    sql(s.A, "DELETE FROM step_closes")
    sql(s.A, "UPDATE sessions SET stage='closed', stage_changed=? WHERE id=?", (day(24), sid))
    assert offered(s, sid) == day(24)

def built_and_held(s, sid, on):

    sql(s.A, "INSERT INTO galleries (session_id, key, built_at, upload_state, proof) VALUES (?, 'k', ?, '', 3)", (sid, day(on)))

def test_a_finished_gallery_held_for_the_balance_counts_from_the_day_the_client_was_told(studio):
    s = studio
    sid = invoiced(s)
    paper = s.rows("SELECT * FROM bill_snapshots")
    s.post(f"/session/{sid}/remind", kind="balance", how="email")
    built_and_held(s, sid, 60)
    s.go(80)
    late, said, mail, *_ = says(s, sid)
    assert late == 0 and offered(s, sid) is None
    assert said == "Balance $200.00, due on delivery; photos ready"
    assert "is due on delivery. Your photos are ready, and are released once it is paid." in mail
    s.post(f"/session/{sid}/remind", kind="balance", how="email")
    assert offered(s, sid) == day(80) and says(s, sid)[0] == 0
    s.go(81)
    late, said, mail, row, page, _ = says(s, sid)
    assert late == 200 and "was due" in said and "It was due" in mail and "Your photos are ready" in mail and "was due" in page
    s.post(f"/session/{sid}/remind", kind="balance", how="email")
    assert offered(s, sid) == day(80)
    assert s.rows("SELECT * FROM bill_snapshots") == paper

def test_the_step_that_gets_the_gallery_to_them_counts_and_a_letter_to_proofs_does_not(studio):
    s = studio
    sid = invoiced(s)
    built_and_held(s, sid, 60)
    sql(s.A, "UPDATE sessions SET letter_mailed=? WHERE id=?", (day(30), sid))
    assert offered(s, sid) is None
    s.go(70), s.post("/close", sid=sid, step="letter_mailed", outcome="na")
    assert offered(s, sid) is None
    s.post("/close", sid=sid, step="letter_mailed", outcome="done")
    assert offered(s, sid) == day(70)

def test_the_proofs_online_are_not_the_finished_photos_built_since(studio):

    s = studio
    sid = invoiced(s)
    gid = "abcdefabcdefabcdefabcdef"
    sql(s.A, "UPDATE sessions SET gallery_id=? WHERE id=?", (gid, sid))
    built_and_held(s, sid, 60)
    sql(s.A, "UPDATE galleries SET upload_state='up', uploaded_at=?", (day(20),))
    with s.A.app.test_request_context():
        assert s.A.finished_gallery(sid) == "built"
    assert offered(s, sid) is None
    from plugins import gallery as G
    (G.OUT_ROOT / gid).mkdir(parents=True)
    G.mark_online(gid)
    assert offered(s, sid) == day(20)

@pytest.mark.parametrize("kind", ["NET_TERMS_TYPES", "BEFORE_TYPES"])
def test_a_fixed_due_date_stays(studio, kind, monkeypatch):
    s = studio
    sid = invoiced(s)
    monkeypatch.setattr(s.A.C, kind, ["family"])
    s.go(80)
    with s.A.app.test_request_context():
        s_ = s.A.session_full(sid)
        assert s.A.balance_day(sid, s_["shoot_date"], "family") == s.A.balance_due_date(s_["shoot_date"], "family", sid=sid)
        assert s.A.overdue(s_)["amount"] == 200

def test_work_done_and_its_reversal_are_left_out_beside_the_invoice(studio):
    s = studio
    sid = invoiced(s, first=False)
    ledger = s.rows("SELECT * FROM charges")
    assert [r[-1] for r in s.rows("SELECT amount, number, label FROM charges ORDER BY id")] == ["Work done", "Work done replaced", ""]
    with s.A.app.test_request_context():
        v = s.A.statement_ctx(1, "2026-06")
    assert [(i["number"][:3], i["amount"]) for i in v["invoices"]] == [("INV", 300.0)]
    assert v["closing"] == 200 and s.rows("SELECT * FROM charges") == ledger

def test_one_of_the_pair_in_another_month_shows_both(studio):
    s = studio
    sid = s.booked(shoot=10, first=False)
    s.go(10), s.post(f"/session/{sid}/quick", act="shot"), s.go(20)
    s.post(f"/task/{s.rows('SELECT id FROM tasks WHERE title=? AND session_id=?', 'Send invoice', sid)[0][0]}", set="1")
    with s.A.app.test_request_context():
        june, july = s.A.statement_ctx(1, "2026-06"), s.A.statement_ctx(1, "2026-07")
    assert [i["number"] for i in june["invoices"]] == ["Work done"] and june["closing"] == 200
    assert [i["number"][:18] for i in july["invoices"]][0] == "Work done replaced" and len(july["invoices"]) == 2 and july["closing"] == 200

@pytest.mark.parametrize("price, pct, up, was", [("740.04", "12.5", 92.51, 92.50), ("1609.50", "5", 80.48, 80.47),
                                                 ("280.50", "25", 70.13, 70.12), ("300.00", "10", 30.0, 30.0)])
def test_a_discounts_half_cent_rounds_up_and_what_was_made_before_stays(studio, price, pct, up, was):
    s = studio
    sid = run(s.A, lambda: s.A.create_session(1, "family", shoot_date=day(40)))
    s.post(f"/session/{sid}/money", what="line", label="Family session", amount=price, taxable="0", taxable_shown="1")
    s.post(f"/session/{sid}/quote/discount", pct=pct, reason="")
    line = lambda: s.rows("SELECT amount FROM lines WHERE session_id=? AND kind='discount'", sid)
    again = lambda: run(s.A, lambda: s.A.reapply_discount(sid))
    assert line() == [(-up,)]
    again()
    assert line() == [(-up,)]
    sql(s.A, "UPDATE lines SET amount=? WHERE session_id=? AND kind='discount'", (-was, sid))
    again()
    assert line() == [(-was,)]
    s.post(f"/session/{sid}/money", what="line", label="Album", amount="100", taxable="0", taxable_shown="1")
    from fractions import Fraction as F
    exact = (F(price) + 100) * F(pct) / 100
    assert line() == [(-int(exact * 100 + F(1, 2)) / 100,)]

def test_moved_to_delivered_by_hand_counts_as_offered_from_that_day(studio):
    s = studio
    sid = invoiced(s)
    s.go(30)
    s.post(f"/session/{sid}/stage", stage="delivered")
    assert offered(s, sid) == day(30)
    s.go(150)
    late, said, mail, row, page, _ = says(s, sid)
    assert late == 200 and "was due" in said and "released once it is paid" not in mail and "due on delivery" not in page

    s.post(f"/session/{sid}/stage", stage="shot")
    s.go(160)
    assert offered(s, sid) is None
    run(s.A, lambda: s.A.move_on(sid, "delivered", "their picks came in", who="Lumen Aureum"))
    assert s.rows("SELECT stage FROM sessions WHERE id=?", sid) == [("delivered",)] and offered(s, sid) is None

def test_reopening_the_letter_keeps_the_day_the_client_was_told(studio):
    s = studio
    sid = invoiced(s)
    built_and_held(s, sid, 20)
    s.go(30)
    sql(s.A, "UPDATE sessions SET letter_mailed=? WHERE id=?", (day(30), sid))
    assert offered(s, sid) == day(30)
    s.go(40), s.post(f"/session/{sid}/steps", unmail="1")
    assert s.rows("SELECT letter_mailed FROM sessions WHERE id=?", sid) == [(None,)] and offered(s, sid) == day(30)
    assert says(s, sid)[0] == 200

def test_a_replaced_link_keeps_the_day_the_photos_were_offered(studio):
    from test_305_journeys import upload
    from journey_env import jpeg, join
    s = studio
    sid = invoiced(s)
    s.go(20)
    upload(s.c, sid, "a.jpg", jpeg(), "export")
    s.post(f"/session/{sid}/gallery/build", **{"from": "uploads"})
    join("gallery", sid)
    s.post(f"/session/{sid}/gallery/upload", early="1")
    join("gal-up", sid)
    sql(s.A, "UPDATE galleries SET proof=0 WHERE session_id=?", (sid,))
    assert offered(s, sid) == day(20)
    s.go(60)
    s.post(f"/session/{sid}/gallery/replace-link")
    join("gallery", sid)
    assert s.rows("SELECT uploaded_at FROM galleries WHERE session_id=?", sid) == [(None,)]
    assert offered(s, sid) == day(20) and says(s, sid)[0] == 200

def test_an_undone_handover_forgets_the_day(studio):
    s = studio
    sid = invoiced(s)
    s.go(30)
    sql(s.A, "UPDATE sessions SET sd_shipped=? WHERE id=?", (day(30), sid))
    run(s.A, lambda: s.A.remember_offered(sid))
    s.post(f"/session/{sid}/deliver/undo")
    assert offered(s, sid) is None

def test_a_percent_with_a_decimal_comma_is_refused_and_the_discount_stays(studio):
    s = studio
    sid = run(s.A, lambda: s.A.create_session(1, "family", shoot_date=day(40)))
    s.post(f"/session/{sid}/money", what="line", label="Family session", amount="300", taxable="0", taxable_shown="1")
    s.post(f"/session/{sid}/quote/discount", pct="10", reason="")
    assert s.post(f"/session/{sid}/quote/discount", pct="12,5", reason="") == "Type a percentage from 0 to 100. Nothing was saved."
    assert s.rows("SELECT discount_pct FROM quotes WHERE session_id=?", sid) == [(10.0,)]

