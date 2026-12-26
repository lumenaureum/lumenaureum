import json
import os
import sys
from decimal import Decimal

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import printorders as P
from clockpin import freeze_clock
from test_money_audit_130 import env, flat, household, one, pay, post, run, session, tot

@pytest.fixture(autouse=True)
def _calm_day(monkeypatch):
    freeze_clock(monkeypatch)

def test_dollars_and_cents():
    assert [P.dollars(c) for c in (None, 0, 5, 100, 123456, -1, -250)] == ["", "$0.00", "$0.05", "$1.00", "$1,234.56", "-$0.01", "-$2.50"]
    assert P.cents("0") == 0 and P.cents("$1,200") == 120000 and P.cents("0.05") == 5 and P.cents(None) is None

def test_the_markup_goes_from_1_to_20():
    assert P.markup_in("1") == 1 and P.markup_in("20") == 20 and P.markup_in(" 3.5 ") == Decimal("3.5")
    for bad in ("0.9", "20.1", "", "-3"):
        with pytest.raises(ValueError):
            P.markup_in(bad)

def test_a_cost_of_nothing_has_no_margin_and_one_cent_has():
    assert P.margin(100, 0) is None and P.margin(None, 100) is None and P.margin(100, 1) == (99, Decimal("100.0"))
    assert P.low_margin(1, 1) is True and P.low_margin(2, 1) is False
    assert P.low_margin(0, 0) is False and P.low_margin(None, 5) is False

def test_print_tax_is_rounded_half_up_to_the_cent():
    assert [P.tax_cents(a, r) for a, r in ((1000, 8.25), (1050, 5), (1000, 0), (999, "6.35"))] == [83, 53, 0, 63]

def test_shipping_follows_its_rule():
    assert P.shipping_charge(dict(rule="flat", flat=1200), None) == 1200 and P.shipping_charge(dict(rule="flat"), 900) == 0
    assert P.shipping_charge(dict(rule="cost_plus", handling=300), 900) == 1200
    assert P.shipping_charge(dict(rule="cost_plus"), 900) == 900
    assert P.shipping_charge(dict(rule="cost", handling=300), 900) == 900 and P.shipping_charge(None, 900) == 900
    assert P.shipping_charge(dict(rule="cost_plus", handling=300), None) is None

def test_what_a_booking_called_off_keeps(env):
    A = env[0]
    assert A.kept_split(300.0, 500.0, 100.0) == (100.0, 200.0)
    assert A.kept_split(60.0, 500.0, 100.0) == (60.0, 0.0)
    assert A.kept_split(-5.0, 500.0, 100.0) == (0.0, 0.0) and A.kept_split(50.0, 500.0, -1.0) == (0.0, 50.0)
    assert A.kept_split(80.0, 0.0, 100.0) == (80.0, 0.0)
    assert A.kept_split(80.0, 0.005, 0.0) == (80.0, 0.0) and A.kept_split(80.0, 0.01, 0.0) == (0.0, 80.0)

    assert A._kept_less_credit(260.0, 500.0, 100.0, 40.0) == (60.0, 200.0)
    assert A._kept_less_credit(300.0, 500.0, 100.0, 0.0) == (100.0, 200.0)
    assert A._kept_less_credit(0.0, 500.0, 100.0, 120.0) == (0.0, 20.0)

def test_the_deposit_of_the_quote_that_was_sent(env):
    A = env[0]

    def d(deposit, total, quoted, **k):
        return A._quoted_deposit(json.dumps(dict(deposit=deposit, total=total)), quoted, **k)
    assert d(120, 400, 400) == 120.0 and d(500, 400, 400) == 400.0 and d(-1, 400, 400) == 0.0
    assert d(120, 400, 400.004) == 120.0 and d(120, 400, 400.01) is None and d(120, 400, 450, booked=True) == 120.0
    assert d(120, 0, 0, booked=True) is None and d(120.0, 1, 1) == 1.0
    assert d("120", 400, 400) is None and d(120, "400", 400) is None
    for bad in (None, "", "{", "[]", "{}", '{"deposit": 1}', '{"total": 1}'):
        assert A._quoted_deposit(bad, 400) is None

def test_the_deposit_rules(env, monkeypatch):
    A = env[0]
    monkeypatch.setattr(A.C, "DEPOSIT_AMOUNT", 100)
    monkeypatch.setattr(A.C, "EVENT_DEPOSIT_PCT", 50)
    monkeypatch.setattr(A.C, "DEPOSIT_RULE", {"family": ("pct", 25), "newborn": ("amt", 80)})
    assert A._deposit_for("portrait", 400, False) == 100.0 and A._deposit_for("portrait", 60, False) == 60.0
    assert A._deposit_for("portrait", 300.02, True) == 150.01
    assert A._deposit_for("family", 333.0, True) == 83.25 and A._deposit_for("newborn", 60, False) == 60.0
    assert A._deposit_for("portrait", 0, True) == 0.0 and A._deposit_for("portrait", -5, False) == 0.0
    assert A._deposit_for("portrait", 400, True, family=True) == 0.0
    assert A._deposit_for("portrait", 0.5, False) == 0.5 and A._deposit_for("portrait", -0.5, False) == 0.0
    assert A._deposit_for(None, 400, False) == 100.0
    monkeypatch.setattr(A.C, "TYPE_KIND", dict(house="property", party="event", portrait="portrait"))
    step = [False]
    monkeypatch.setattr(A.C, "has_deposit_step", lambda t: step[0])
    assert A._deposit_for("party", 400, False) == 200.0
    assert A._deposit_for("house", 400, True) == 0.0 and A._deposit_for("portrait", 400, False) == 100.0
    step[0] = True
    assert A._deposit_for("house", 400, False) == 100.0

def awkward(A, c):

    flat(A, "8", "0.5")
    household(A, 1, "Hale")
    for sid, stage in ((1, "booked"), (2, "lost"), (3, "booked"), (4, "booked"), (5, "quoted"), (6, "booked")):
        session(A, sid, 1, stage, "2026-07-01")
    run(A, """INSERT INTO lines (session_id, label, amount, kind, taxable) VALUES
              (1,'P',500,'custom',1),(1,'Tax',40,'tax',0),(2,'P',500,'custom',1),(2,'Tax',40,'tax',0),(3,'P',200,'custom',0),
              (4,'P',300,'custom',0),(5,'P',60,'custom',0),(6,'P',250,'custom',0);
              UPDATE sessions SET deposit_booked=75 WHERE id IN (5, 6);
              INSERT INTO payments (id, session_id, kind, amount, received, method, tax, taxable, voided) VALUES
              (1,1,'deposit',100,'2026-06-01','cash',7.41,92.59,NULL),(2,1,'tip',20,'2026-06-02','cash',0,0,NULL),
              (3,1,'balance',50,'2026-06-02','cash',3.70,46.30,'2026-06-03'),(4,2,'deposit',300,'2026-06-01','cash',7.41,92.59,NULL),
              (5,3,'balance',200,'2026-06-01','cash',0,0,NULL),(6,3,'refund',-50,'2026-06-05','cash',0,0,NULL),
              (7,4,'deposit',100,'2026-06-01','cash',NULL,NULL,NULL);
              INSERT INTO refund_credits (payment_id, session_id, amount) VALUES (6,3,50);
              INSERT INTO write_offs (session_id, amount, at, why) VALUES (4,200,'2026-06-09','waived');
              INSERT INTO tax_adjustments (session_id, at, tax, taxable, why) VALUES (1,'2026-06-10',-1,-12.5,'changed'),
              (1,'2026-06-10',-3,-1,'void:3'),(4,'2026-06-10',2,20,'changed'),(5,'2026-06-10',0.5,5,'changed');
              INSERT INTO expenses (session_id, date, label, amount, miles, rate) VALUES (1,'2026-06-01','Lunch',10,20,NULL),
              (1,'2026-06-01','Trip',NULL,10,0.7);""")
    base = dict(kept=0, refund_due=0, tips=0, refund_credit=0, written_off=0, spent=0, miles=0, rate=0.5, cost=0)
    return {1: dict(base, quoted=540, paid=100, tips=20, due=440, spent=10, miles=30, cost=27, profit=100 + 20 - 6.41 - 27,
                    deposit_req=100, deposit_short=0),
            2: dict(base, quoted=540, paid=300, due=240, kept=100, refund_due=200, profit=100 - 7.41, deposit_req=100, deposit_short=0),
            3: dict(base, quoted=200, paid=150, due=0, refund_credit=50, profit=150, deposit_req=100, deposit_short=0),
            4: dict(base, quoted=300, paid=100, due=0, written_off=200, profit=100, deposit_req=100, deposit_short=0),
            5: dict(base, quoted=60, paid=0, due=60, profit=-0.5, deposit_req=60, deposit_short=60),
            6: dict(base, quoted=250, paid=0, due=250, profit=0, deposit_req=75, deposit_short=75)}

def test_totals_by_hand_and_the_same_both_ways(env, monkeypatch):
    A, c, _freeze = env
    monkeypatch.setattr(A.C, "DEPOSIT_AMOUNT", 100)
    want = awkward(A, c)
    with A.app.test_request_context():
        every, alone = A._all_totals(), {sid: A._totals(sid) for sid in want}
    for sid, w in want.items():
        assert every[sid] == pytest.approx(w, abs=0.0001), sid
        assert alone[sid] == pytest.approx(w, abs=0.0001), sid

def booked(A, price=400, **k):
    household(A, 1, "Hale")
    session(A, 1, 1, "booked", "2026-07-01")
    run(A, "INSERT INTO lines (session_id, label, amount, kind, taxable) VALUES (1,'P',?,'custom',0)", (price,))

def test_a_refund_is_a_credit_only_beyond_an_overpayment(env):
    A, c, freeze = env
    freeze("2026-07-10")
    booked(A)
    pay(c, 1, "balance", 450, "2026-07-01")
    pay(c, 1, "refund", 50, "2026-07-02")
    assert one(A, "SELECT COUNT(*) FROM refund_credits")[0] == 0 and tot(A, 1)["due"] == 0
    pay(c, 1, "refund", 400.01, "2026-07-03")
    assert tot(A, 1)["paid"] == 400
    pay(c, 1, "refund", 400, "2026-07-03")
    assert one(A, "SELECT SUM(amount) FROM refund_credits")[0] == 400
    t = tot(A, 1)
    assert (t["paid"], t["due"], t["quoted"]) == (0, 0, 400)

def test_a_tip_back_is_never_more_than_the_tips(env):
    A, c, freeze = env
    freeze("2026-07-10")
    booked(A)
    pay(c, 1, "tip", 20, "2026-07-01")
    pay(c, 1, "tip_back", 20.01, "2026-07-02")
    assert tot(A, 1)["tips"] == 20
    pay(c, 1, "tip_back", 20, "2026-07-02")
    assert tot(A, 1)["tips"] == 0 and tot(A, 1)["paid"] == 0

def test_a_write_off_is_what_is_owed_and_paying_part_of_it_after_all_takes_back_that_part(env):
    A, c, freeze = env
    freeze("2026-07-10")
    booked(A)
    pay(c, 1, "balance", 100, "2026-07-01")

    def offs():
        con = A.connect()
        try:
            return [tuple(r) for r in con.execute("SELECT amount, why FROM write_offs ORDER BY id")]
        finally:
            con.close()
    with A.app.test_request_context():
        A.write_off_balance(1)
        A.db().commit()
    assert offs() == [(300.0, "waived")] and tot(A, 1)["due"] == 0
    with A.app.test_request_context():
        A.write_off_balance(1)
        A.db().commit()
    assert len(offs()) == 1
    pay(c, 1, "balance", 120, "2026-07-05")
    assert offs()[1:] == [(-120.0, "paid")] and tot(A, 1)["due"] == 0
    rid = one(A, "SELECT MAX(id) FROM payments")[0]
    post(c, f"/money/payment/{rid}/delete", set="void")
    assert offs()[2:] == [(120.0, "unpaid")] and tot(A, 1)["due"] == 0

def test_numbers_take_the_highest_of_the_three_places_that_remember_them(env, monkeypatch):
    A, _c, freeze = env
    freeze("2026-07-10")
    household(A, 1, "Hale")
    for sid in (1, 2, 3, 4):
        session(A, sid, 1, "booked", "2026-07-01")
    with A.app.test_request_context():
        A.db()
        assert A.doc_number(1, "INV") == "INV-2026-0001" == A.doc_number(1, "INV")
        assert A.doc_number(1, "R") == "R-2026-0001"
        for n in (1, 2, 1000000):
            errs, changes = A.raise_doc_numbers({"INV": n})
            assert list(errs) == ["INV"] and changes == []
        assert "It is 2 now: type 3 or higher" in A.raise_doc_numbers({"INV": 1})[0]["INV"]
        assert A.raise_doc_numbers({"INV": 999999}, save=False)[1]
        assert A.next_doc_numbers()["INV"] == (2, "INV-2026-0002")
        assert A.raise_doc_numbers({"INV": 3})[1] == [("INV", "INV-2026-0002", "INV-2026-0003")]
        assert A.doc_number(2, "INV") == "INV-2026-0003"
        assert A.raise_doc_numbers({"INV": 50})[1]
        A.db().commit()
        marks = A._number_marks()
        assert marks["INV-2026-"] == 49 == A._db_run_mark("INV-2026-")
        A._save_number_marks({k: v for k, v in marks.items() if k != "INV-2026-"})
        assert A.doc_number(3, "INV") == "INV-2026-0050"
        A.db().execute("DELETE FROM id_marks")
        A.db().execute("DELETE FROM doc_numbers WHERE session_id=3")
        assert A.doc_number(4, "INV") == "INV-2026-0051"

def test_a_quotes_date_number_counts_on_and_a_new_day_starts_at_01(env):
    A = env[0]
    with A.app.test_request_context():
        A.db()
        assert [A.next_quote_doc_number(d) for d in ("2026-07-10 09:00", "2026-07-10 10:00", "2026-07-11 08:00")] == \
            ["2026071001", "2026071002", "2026071101"]
        marks = A._number_marks()
        assert marks["Q-20260711"] == 1 and "Q-20260710" not in marks
        A._save_number_marks({})
        A.db().execute("INSERT INTO audit (at, action, route, note) VALUES ('2026-07-11', 'Sent', '/session/9/quote/send', 'quote 2026071107, $5')")
        assert A.next_quote_doc_number("2026-07-11 09:00") == "2026071108"
        A._save_number_marks({})
        A.db().execute("DELETE FROM audit")
        A.db().execute("INSERT INTO quote_versions (number, data) VALUES ('2026071112', '{}')")
        assert A.next_quote_doc_number("2026-07-11 09:00") == "2026071113"

def test_the_next_number_counts_what_was_issued_even_with_both_marks_lost(env):
    A, _c, freeze = env
    freeze("2026-07-10")
    household(A, 1, "Hale")
    session(A, 1, 1, "booked", "2026-07-01")
    with A.app.test_request_context():
        A.db()
        A.doc_number(1, "INV")
        A._save_number_marks({})
        A.db().execute("DELETE FROM id_marks")
        assert A.next_doc_numbers() == {"INV": (2, "INV-2026-0002"), "R": (1, "R-2026-0001")}

def test_two_presses_of_issue_at_once_give_the_one_number(env, monkeypatch):

    A, _c, freeze = env
    freeze("2026-07-10")
    household(A, 1, "Hale")
    session(A, 1, 1, "booked", "2026-07-01")
    real = A.x

    def x(sql, args=()):
        if "INSERT INTO doc_numbers" in sql:
            monkeypatch.setattr(A, "x", real)
            real(sql, (1, "INV", "INV-2026-0044", "2026-07-10"))
        return real(sql, args)
    monkeypatch.setattr(A, "x", x)
    with A.app.test_request_context():
        A.db()
        assert A.doc_number(1, "INV") == "INV-2026-0044"

def test_what_a_lost_bookings_refund_line_says(env):
    A = env[0]
    assert A.refund_words("Quinn", "Canceled", 10, 100) == "Quinn canceled. Refund owed: $10.00. Deposit of $100.00 is retained."
    assert A.refund_words("Quinn", None, 1234.5, 0.005) == "Quinn canceled. Refund owed: $1,234.50."
    assert A.refund_words("Quinn", "No-show", 0, 0.01) == "Quinn did not show. Refund owed: $0.00. Deposit of $0.01 is retained."
    assert A.refund_words("Quinn", "Price", 1, 0) == "Quinn was not booked (price). Refund owed: $1.00."
    assert [A.after_refund_default(v) for v in (0, 0.005, 0.01, -1)] == ["hold", "hold", "release", "hold"]

def test_the_deposit_a_session_was_booked_with_is_kept_once(env, monkeypatch):
    A = env[0]
    household(A, 1, "Hale")
    for sid in (1, 2):
        session(A, sid, 1, "booked", "2026-07-01")
    run(A, "INSERT INTO lines (session_id, label, amount, kind, taxable) VALUES (1,'P',400,'custom',0)")
    kept = []
    with A.app.test_request_context():
        A.db()
        for amount in (100, 150):
            monkeypatch.setattr(A.C, "DEPOSIT_AMOUNT", amount)
            for sid in (1, 2):
                A.lock_deposit(sid)
            kept.append([r["deposit_booked"] for r in A.q("SELECT deposit_booked FROM sessions ORDER BY id")])
    assert kept == [[100.0, None], [100.0, None]]

def test_the_deposit_holds_the_proofs_until_it_is_paid_or_closed(env, monkeypatch):
    A, c, freeze = env
    freeze("2026-07-10")
    monkeypatch.setattr(A.C, "DEPOSIT_AMOUNT", 100)
    booked(A)

    def held():
        with A.app.test_request_context():
            return A.deposit_held(1)
    assert held() == 100.0
    pay(c, 1, "deposit", 99.99, "2026-07-01")
    assert held() == 0.01
    pay(c, 1, "deposit", 0.01, "2026-07-02")
    assert held() == 0.0
    run(A, "UPDATE payments SET voided='2026-07-03'; INSERT INTO step_closes (session_id, step, outcome) VALUES (1, 'deposit_paid', 'done')")
    assert held() == 100.0
    run(A, "UPDATE step_closes SET outcome='waived'")
    assert held() == 0.0

def test_taking_back_a_waived_balance(env):

    A, _c, freeze = env
    freeze("2026-07-10")
    booked(A)
    run(A, """INSERT INTO write_offs (session_id, amount, at, why) VALUES (1,50,'2025-12-31','waived'),(1,350,'2026-01-01','waived')""")
    with A.app.test_request_context():
        A.db()
        A.unwaive_balance(1)
        A.db().commit()
        assert [tuple(r) for r in A.q("SELECT amount, at, why FROM write_offs ORDER BY id")] == [(50.0, "2025-12-31", "waived"),
                                                                                                (-50.0, "2026-07-10", "taken back")]
        assert A.totals(1)["due"] == 400
        n = A.q("SELECT COUNT(*) FROM audit", one=True)[0]
        A.unwaive_balance(1)
        assert A.q("SELECT COUNT(*) FROM audit", one=True)[0] == n and A.written_off(1) == 0

def test_a_closed_year_takes_no_money(env):
    A, _c, freeze = env
    freeze("2026-07-10")
    with A.app.test_request_context():
        A.db()
        assert A.books_open_from() == "2026-01-01"
        assert A.closed_year_refusal("2026-01-01") == "" == A.closed_year_refusal("") == A.closed_year_refusal(None)
        assert "2025 is closed: the app records nothing more" in A.closed_year_refusal("2025-12-31")
        assert "Add a late expense on Finances for 2025" in A.closed_year_refusal("2025-12-31", "expense")
        assert A.closed_year_change_refusal("2026-01-01") == "" == A.closed_year_change_refusal(None)
        assert "That expense is in 2025, which is closed" in A.closed_year_change_refusal("2025-12-31", "expense")

def test_the_right_part_of_a_payment_is_a_credit_and_its_correction_follows(env):

    A, _c, freeze = env
    freeze("2026-07-10")
    booked(A)
    run(A, """INSERT INTO payments (id, session_id, kind, amount, received, method, tax, taxable) VALUES
              (1,1,'balance',400,'2025-06-01','cash',0,0),(2,1,'refund',-100,'2025-06-02','cash',0,0);
              INSERT INTO refund_credits (payment_id, session_id, amount) VALUES (2,1,80);""")
    with A.app.test_request_context():
        A.db()
        r = A.q("SELECT * FROM payments WHERE id=2", one=True)
        pid = A._correction_payment(r, 50, "2026-07-10", "half")
        assert tuple(A.q("SELECT amount, kind, received, note, corrects FROM payments WHERE id=?", (pid,), one=True)) == \
            (50.0, "refund", "2026-07-10", "half", 2)
        assert A.refund_credit(1) == 40.0 and A.totals(1)["paid"] == 350.0

def test_the_deposit_asked_for_is_the_sent_quotes_until_a_new_quote(env, monkeypatch):
    A = env[0]
    monkeypatch.setattr(A.C, "DEPOSIT_AMOUNT", 100)
    booked(A)
    run(A, """INSERT INTO quote_versions (session_id, data) VALUES (1, '{"deposit": 30, "total": 400}'), (1, '{"deposit": 40, "total": 400}')""")

    def asks(*a):
        with A.app.test_request_context():
            both = A.deposit_required(1, *a)
            assert a or A.totals(1)["deposit_req"] == both
            return both
    assert asks() == 40.0 == asks(400) and asks(0) == 0.0 == asks(-0.5) and asks(0.5) == 0.5
    assert asks(450) == 40.0
    run(A, "UPDATE sessions SET stage='quoted'")
    assert asks(450) == 100.0 and asks() == 40.0
    for stage, line_, deposit in (("quoted", 450, 100.0), ("booked", 450, 40.0), ("quoted", 400, 40.0)):
        run(A, f"UPDATE sessions SET stage='{stage}'; UPDATE lines SET amount={line_}")
        assert asks() == deposit
    run(A, "UPDATE sessions SET stage='booked', deposit_booked=75; UPDATE quote_versions SET data='{}'")
    assert asks() == 75.0 and asks(60) == 60.0 and asks(-0.5) == 0.0
    run(A, "UPDATE lines SET amount=0.5; UPDATE sessions SET deposit_booked=0.25")
    assert asks() == 0.25
    run(A, "UPDATE lines SET amount=400; UPDATE sessions SET deposit_booked=75")
    run(A, "INSERT INTO quote_replacements (session_id, at) VALUES (1, '2026-06-17')")
    assert asks() == 100.0
    run(A, "INSERT INTO lines (session_id, label, amount, kind, fee_key) VALUES (1,'Hours',0,'fee','event')")
    assert asks() == 200.0
    run(A, """INSERT INTO events (id, name) VALUES (1, 'Reunion'); UPDATE sessions SET event_id=1;
              UPDATE quote_versions SET data='{"deposit": 40, "total": 400}'""")
    assert asks() == 0.0

def test_a_write_off_keeps_its_reason(env):
    A, _c, freeze = env
    freeze("2026-07-10")
    booked(A)
    with A.app.test_request_context():
        A.db()
        A.write_off_balance(1, "  a   friend ")
        A.db().commit()
        assert tuple(A.q("SELECT amount, at, note FROM write_offs", one=True)) == (400.0, "2026-07-10", "a friend")
        assert A.q("SELECT action FROM audit ORDER BY id DESC LIMIT 1", one=True)[0] == \
            "Wrote off the balance of $400.00 (waived: a friend). A write-off, not a payment"

def test_what_a_gallery_does_after_a_refund(env):
    A, c, freeze = env
    freeze("2026-07-10")
    booked(A)

    def now():
        with A.app.test_request_context():
            return A.after_refund(1)
    pay(c, 1, "balance", 400, "2026-07-01")
    assert now() is None
    pay(c, 1, "refund", 100, "2026-07-02")
    assert now() == "release"
    run(A, "UPDATE sessions SET refund_release='hold'")
    assert now() == "hold"
    run(A, "UPDATE sessions SET refund_release=NULL")
    assert now() == "release"
    run(A, "UPDATE payments SET voided='2026-07-03' WHERE kind='refund'")
    assert now() is None

def taxes(A, *items):
    run(A, "INSERT INTO settings (key, value) VALUES ('taxes', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (json.dumps([dict(key=k, name=n, rate=r, included=inc, default=on) for k, n, r, inc, on in items]),))

def inside(A, fn):
    with A.app.test_request_context():
        A.db()
        out = fn()
        A.db().commit()
        return out

def figures(A, **k):
    return inside(A, lambda: [(f["name"], round(f["base"], 4), f["amount"]) for f in A.tax_figures(1, **k)])

def priced(A, *lines, discount=0):

    household(A, 1, "Hale")
    session(A, 1, 1, "quoted", "2026-07-01")
    for amount, taxable, untaxed, fee in lines:
        run(A, "INSERT INTO lines (session_id, label, amount, kind, taxable, untaxed, fee_key) VALUES (1,'P',?,'custom',?,?,?)", (amount, taxable, untaxed, fee))
    if discount:
        run(A, "INSERT OR REPLACE INTO quotes (session_id, discount_pct) VALUES (1, ?)", (discount,))

def test_taxes_added_on_top(env):
    A = env[0]
    taxes(A, ("a", "State", 6, False, True), ("b", "City", 1.5, False, True), ("c", "Off", 9, False, False), ("d", "Zero", 0, False, True),
          ("h", "Half", 0.5, False, True))
    priced(A, (200, 1, "", None), (100, 1, "b", None), (50, 0, "", None), (40, 1, "", "reschedule"), discount=10)

    assert figures(A) == [("State", 310.0, 18.6), ("City", 220.0, 3.3), ("Half", 310.0, 1.55)]
    assert figures(A, without_fee=True) == [("State", 270.0, 16.2), ("City", 180.0, 2.7), ("Half", 270.0, 1.35)]
    assert inside(A, lambda: A.session_tax_rate(1)) == 8.0 and inside(A, lambda: A.taxable_base(1)) == 310.0
    run(A, "UPDATE households SET tax_exempt=1")
    assert figures(A) == []

def test_taxes_the_price_already_holds(env):
    A = env[0]
    taxes(A, ("v", "VAT", 20, True, True), ("e", "Eco", 5, True, True), ("t", "Tourism", 10, False, True))
    priced(A, (125, 1, "", None), (60, 1, "e,t", None), (10, 0, "", None), (25, 1, "", "reschedule"), discount=20)

    assert figures(A) == [("VAT", 140.0, 28.0), ("Eco", 100.0, 5.0), ("Tourism", 100.0, 10.0)]
    assert figures(A, without_fee=True) == [("VAT", 120.0, 24.0), ("Eco", 80.0, 4.0), ("Tourism", 80.0, 8.0)]
    assert inside(A, lambda: A.included_taxes(1)) == [dict(name="VAT", rate=20.0, amount=28.0), dict(name="Eco", rate=5.0, amount=5.0)]
    assert inside(A, lambda: A.session_tax_rate(1)) == 10.0

def test_the_rates_a_client_said_yes_to_are_kept(env):
    A = env[0]
    taxes(A, ("a", "State", 6, False, True), ("v", "VAT", 20, True, True), ("c", "Off", 9, False, False))
    priced(A, (100, 1, "", None))
    inside(A, lambda: A.lock_tax_rate(1))
    taxes(A, ("a", "State", 7, False, True), ("n", "New", 1, False, True))
    inside(A, lambda: A.lock_tax_rate(1))
    assert one(A, "SELECT tax_rate FROM sessions")[0] == 6.0 == inside(A, lambda: A.session_tax_rate(1))
    con = A.connect()
    kept = [tuple(r) for r in con.execute("SELECT key, name, rate, included, pick FROM session_taxes ORDER BY key")]
    con.close()
    assert kept == [("a", "State", 6.0, 0, 1), ("c", "Off", 9.0, 0, 0), ("v", "VAT", 20.0, 1, 1)]
    run(A, "UPDATE households SET tax_exempt=1")
    assert figures(A)[0][0] == "State"

def test_an_exempt_client_stays_exempt_on_what_was_agreed(env):
    A = env[0]
    taxes(A, ("a", "State", 6, False, True))
    priced(A, (100, 1, "", None))
    run(A, "UPDATE households SET tax_exempt=1")
    inside(A, lambda: A.lock_tax_rate(1))
    run(A, "UPDATE households SET tax_exempt=0")
    assert one(A, "SELECT tax_exempt FROM sessions")[0] == 1 and figures(A) == []

def test_the_tax_in_money_not_filled_yet(env):
    A = env[0]
    assert A._tax_carried((5.0, 0), 8, 108, 54) == 5.0 and A._tax_carried((0.0, 0), 8, 108, 54) == 0.0
    assert A._tax_carried((5.0, 1), 8, 108, 54) == 4.0 == A._tax_carried(None, 8, 108, 54)
    assert A._tax_carried(None, 8, 108, 216) == 8.0
    assert A._tax_carried(None, 0.08, 1, 0.5) == 0.04 and A._tax_carried(None, 0.08, 0.5, 1) == 0.08
    assert A._tax_carried(None, 8, 0, 54) == 0.0 == A._tax_carried(None, 8, 108, 0) == A._tax_carried(None, 8, 108, -5) == A._tax_carried(None, 8, 108, -0.5)

def test_each_payment_keeps_its_share_of_the_tax(env):
    A, c, freeze = env
    freeze("2026-07-10")
    taxes(A, ("sales", "Sales tax", 8, False, True))
    household(A, 1, "Hale")
    session(A, 1, 1, "booked", "2026-07-01")
    run(A, "INSERT INTO lines (session_id, label, amount, kind, taxable, tax_key) VALUES (1,'P',100,'custom',1,NULL),(1,'Sales tax (8%)',8,'tax',0,'sales')")

    def carried():
        con = A.connect()
        try:
            return [tuple(r) for r in con.execute("SELECT amount, tax, taxable FROM payments ORDER BY id")]
        finally:
            con.close()
    for kind, amount in (("deposit", 54), ("tip", 10), ("balance", 74), ("refund", 40)):
        pay(c, 1, kind, amount, "2026-07-05")

    assert carried() == [(54.0, 4.0, 50.0), (10.0, 0.0, 0.0), (74.0, 4.0, 50.0), (-40.0, -1.48, -18.52)]
    t = tot(A, 1)
    assert (t["paid"], t["due"], t["refund_credit"], t["tips"]) == (88.0, 0.0, 20.0, 10.0) and round(t["profit"], 2) == round(88 + 10 - 6.52, 2)

def says(c):
    with c.session_transaction(base_url="https://localhost") as s:
        return s.pop("notice", None)

def test_what_the_app_says_after_a_payment(env):
    A, c, freeze = env
    freeze("2026-07-10")
    booked(A)
    pay(c, 1, "deposit", 100, "2026-07-01")
    assert says(c) == "Recorded $100.00 from Hale. Balance $300.00."
    pay(c, 1, "balance", 300, "2026-07-02")
    assert says(c) == "Recorded $300.00 from Hale. Paid in full."
    pay(c, 1, "other", 0.01, "2026-07-03")
    assert says(c).startswith("Recorded. That is $0.01 more than the balance, so the session shows a $0.01 credit.")
    pay(c, 1, "tip", 5, "2026-07-03")
    assert says(c) is None

def test_what_is_refused_records_nothing(env):
    A, c, freeze = env
    freeze("2026-07-10")
    booked(A)
    pay(c, 1, "deposit", 100, "2026-07-01")
    pay(c, 1, "tip", 5, "2026-07-01")
    says(c)
    n = one(A, "SELECT COUNT(*) FROM payments")[0]
    for kind, amount, day, method, words in (
            ("gift", 5, "2026-07-01", "cash", "Choose what the payment is"), ("balance", 0, "2026-07-01", "cash", "positive number"),
            ("balance", -0.5, "2026-07-01", "cash", "positive number"), ("tip_back", -0.5, "2026-07-01", "cash", "positive number"),
            ("balance", "", "2026-07-01", "cash", "positive number"), ("tip_back", "", "2026-07-01", "cash", "positive number"),
            ("tip_back", 10 ** 9, "2026-07-01", "cash", "aren't taken"), ("tip_back", 0, "2026-07-01", "cash", "positive number"),
            ("balance", 5, "2025-12-31", "cash", "2025 is closed"), ("tip_back", 5, "2025-12-31", "cash", "2025 is closed"),
            ("balance", 5, "2026-07-01", "other", "For Other, say what it was"), ("balance", 5, "2026-07-12", "cash", "future"),
            ("refund", 100.01, "2026-07-01", "cash", "($100.00). To give a tip back"), ("tip_back", 5.01, "2026-07-01", "cash", "Only $5.00 in tips"),
            ("balance", 10 ** 9, "2026-07-01", "cash", "aren't taken")):
        pay(c, 1, kind, amount, day, method)
        assert words in (says(c) or ""), (kind, amount, day)
    assert one(A, "SELECT COUNT(*) FROM payments")[0] == n
    pay(c, 1, "balance", 5, "2026-07-11")
    post(c, "/session/1/money", what="payment", kind="balance", amount="7", received="2026-07-01", method="other", note=" a  trade ")
    assert [tuple(r) for r in rows(A, "SELECT amount, note FROM payments ORDER BY id DESC LIMIT 2")] == [(7.0, "a trade"), (5.0, "")]

def rows(A, sql):
    con = A.connect()
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()

def test_a_refund_of_a_lost_booking_beyond_what_is_due_lowers_the_deposit_kept(env, monkeypatch):
    A, c, freeze = env
    freeze("2026-07-10")
    monkeypatch.setattr(A.C, "DEPOSIT_AMOUNT", 100)
    booked(A)
    pay(c, 1, "deposit", 250, "2026-07-01")
    run(A, "UPDATE sessions SET stage='lost', lost_reason='Canceled'")
    says(c)
    pay(c, 1, "refund", 50, "2026-07-02")
    assert "more than the refund due" not in (says(c) or "")
    t = tot(A, 1)
    assert (t["kept"], t["refund_due"], t["refund_credit"]) == (100.0, 100.0, 0)
    pay(c, 1, "refund", 130, "2026-07-03")
    assert says(c) == "Recorded. That's $30.00 more than the refund due, so less of the deposit is kept: $70.00."
    assert tot(A, 1)["kept"] == 70.0 and one(A, "SELECT COUNT(*) FROM refund_credits")[0] == 0

def test_a_first_payment_moves_an_inquiry_on_and_a_line_is_added_with_its_tax(env):
    A, c, freeze = env
    freeze("2026-07-10")
    household(A, 1, "Hale")
    session(A, 1, 1, "inquiry", "2026-08-01")
    for label, amount, taxed in (("Album", 200, "1"), ("Gift", 50, "0")):
        post(c, "/session/1/money", what="line", label=label, amount=str(amount), taxable=taxed, taxable_shown="1")
    post(c, "/session/1/money", what="line", label="Plain", amount="10")
    assert [tuple(r) for r in rows(A, "SELECT label, amount, taxable FROM lines ORDER BY id")] == [("Album", 200.0, 1), ("Gift", 50.0, 0), ("Plain", 10.0, 1)]
    says(c)
    post(c, "/session/1/money", what="line", label="Too much off", amount="-260.01")
    assert "A credit can't be more than the rest of the quote ($260.00)" in says(c)
    pay(c, 1, "deposit", 1, "2026-07-01")
    assert one(A, "SELECT stage FROM sessions")[0] != "inquiry" and one(A, "SELECT tax_rate FROM sessions")[0] is not None

def test_a_voided_payment_takes_its_tax_with_it_and_brings_it_back(env):
    A, c, freeze = env
    freeze("2026-07-10")
    booked(A)
    pay(c, 1, "balance", 400, "2026-07-01")
    for want, voided, due in (("void", "2026-07-10", 400), ("void", "2026-07-10", 400), ("restore", None, 0), ("restore", None, 0)):
        post(c, "/money/payment/1/delete", set=want)
        assert one(A, "SELECT voided FROM payments")[0] == voided and tot(A, 1)["due"] == due
    run(A, "UPDATE payments SET received='2025-07-01'")
    says(c)
    post(c, "/money/payment/1/delete", set="void")
    assert "That payment is in 2025, which is closed" in says(c) and one(A, "SELECT voided FROM payments")[0] is None

def lines(A, *rows_):

    run(A, "DELETE FROM lines")
    for r in rows_:
        run(A, "INSERT INTO lines (session_id, label, amount, kind, taxable, untaxed, tax_key) VALUES (1,?,?,?,?,?,?)", r)

def booked_with(A, freeze, *items):
    freeze("2026-07-10")
    taxes(A, *items)
    household(A, 1, "Hale")
    session(A, 1, 1, "booked", "2026-07-01")

def recorded(A, table):
    return [(r[0], r[1], json.loads(r[2]) if r[2] else None) for r in rows(A, f"SELECT tax, taxable, tax_parts FROM {table} ORDER BY id")]

def test_money_is_split_between_two_taxes_and_a_new_price_is_a_correction(env):
    A, c, freeze = env
    booked_with(A, freeze, ("a", "State", 6, False, True), ("b", "City", 2, False, True))

    def price(n):

        lines(A, ("P", 100 * n, "custom", 1, "", None), ("Q", 50 * n, "custom", 1, "b", None), ("State (6%)", 9 * n, "tax", 0, "", "a"),
              ("City (2%)", 2 * n, "tax", 0, "", "b"))
    price(1)
    for _ in range(2):
        pay(c, 1, "balance", 80.5, "2026-07-05")
    half = (5.5, 75.0, {"State": [4.5, 75.0], "City": [1.0, 50.0]})
    assert recorded(A, "payments") == [half, half] and inside(A, lambda: A._tax_target(1)) == (11.0, 150.0)
    price(2)
    inside(A, lambda: A.settle_tax(1))
    assert recorded(A, "tax_adjustments") == []
    price(0.5)
    inside(A, lambda: A.settle_tax(1))
    assert recorded(A, "tax_adjustments") == [(-5.5, -75.0, {"State": [-4.5, -75.0], "City": [-1.0, -50.0]})]
    inside(A, lambda: A.settle_tax(1))
    assert len(recorded(A, "tax_adjustments")) == 1 and recorded(A, "payments") == [half, half]

def test_a_tax_in_the_price_beside_one_on_top(env):
    A, c, freeze = env
    booked_with(A, freeze, ("v", "VAT", 20, True, True), ("t", "Tourism", 10, False, True))
    lines(A, ("P", 120, "custom", 1, "", None), ("Tourism (10%)", 10, "tax", 0, "", "t"))
    pay(c, 1, "deposit", 65, "2026-07-05")
    assert recorded(A, "payments") == [(15.0, 50.0, {"Tourism": [5.0, 50.0], "VAT": [10.0, 50.0]})]

def test_a_tax_in_the_price_alone_and_one_no_longer_in_settings(env):
    A, c, freeze = env
    booked_with(A, freeze, ("v", "VAT", 20, True, True))
    lines(A, ("P", 120, "custom", 1, "", None))
    pay(c, 1, "deposit", 60, "2026-07-05")
    assert recorded(A, "payments") == [(10.0, 50.0, {"VAT": [10.0, 50.0]})]
    run(A, "DELETE FROM payments")
    taxes(A)
    run(A, "DELETE FROM session_taxes; UPDATE sessions SET tax_rate=NULL")
    lines(A, ("P", 100, "custom", 1, "", None), ("Old tax (3%)", 3, "tax", 0, "", "old"))
    pay(c, 1, "deposit", 51.5, "2026-07-06")
    assert recorded(A, "payments") == [(1.5, 50.0, {"Old tax": [1.5, 50.0]})]

def test_half_a_dollar_today_with_its_reference(env):
    A, c, freeze = env
    freeze("2026-07-10")
    booked(A)
    for kind in ("balance", "tip", "tip_back"):
        r = post(c, "/session/1/money", what="payment", kind=kind, amount="0.5", received="", method="check", ref=" 1012 " + "x" * 40)
        assert r.headers["Location"].endswith("#money") and "/session/1" in r.headers["Location"]
    assert [tuple(r) for r in rows(A, "SELECT kind, amount, received, ref FROM payments ORDER BY id")] == [
        (k, v, "2026-07-10", ("1012 " + "x" * 40)[:40]) for k, v in (("balance", 0.5), ("tip", 0.5), ("tip", -0.5))]
    r = post(c, "/session/1/money", what="payment", kind="balance", amount="1", received="", back="/clients")
    assert r.headers["Location"].endswith("/clients")

def test_a_form_sent_twice_and_a_locked_quote_change_nothing(env, monkeypatch):
    A, c, freeze = env
    freeze("2026-07-10")
    booked(A)

    def count():
        return one(A, "SELECT (SELECT COUNT(*) FROM lines), (SELECT COUNT(*) FROM payments), (SELECT COUNT(*) FROM expenses)")[:]
    with monkeypatch.context() as m:
        m.setattr(A, "sent_twice", lambda: True)
        pay(c, 1, "balance", 5, "2026-07-01")
        assert count() == (1, 0, 0) and says(c)
    with monkeypatch.context() as m:
        m.setattr(A, "quote_locked", lambda sid: True)
        post(c, "/session/1/money", what="line", label="Album", amount="5")
        assert says(c) == A.QUOTE_LOCKED and count() == (1, 0, 0)
        pay(c, 1, "balance", 5, "2026-07-01")
        assert count() == (1, 1, 0)
    post(c, "/session/1/money", what="line", label="Album", amount=str(10 ** 9))
    assert "aren't taken" in says(c) and count() == (1, 1, 0)
    post(c, "/session/1/money", what="expense", label="Gas", amount="-1", date="2026-07-01")
    assert "An expense is a positive amount" in says(c) and count() == (1, 1, 0)
    post(c, "/session/1/money", what="expense", label="Gas", amount="12", date="2026-07-01")
    assert count() == (1, 1, 1)

def test_a_refund_says_in_history_what_the_gallery_does(env):
    A, c, freeze = env
    freeze("2026-07-10")
    booked(A)
    pay(c, 1, "balance", 400, "2026-07-01")
    said = rows(A, "SELECT action FROM audit ORDER BY id DESC LIMIT 1")[0][0]
    assert "After this refund" not in said and said == said.rstrip(" .")
    pay(c, 1, "refund", 400, "2026-07-02")
    assert "After this refund, " in rows(A, "SELECT action FROM audit ORDER BY id DESC LIMIT 1")[0][0]
    assert one(A, "SELECT refund_release FROM sessions")[0] == "hold"

def test_a_correction_is_of_the_same_kind_with_its_own_tax(env):
    A, _c, freeze = env
    booked_with(A, freeze, ("a", "State", 8, False, True))
    lines(A, ("P", 100, "custom", 1, "", None), ("State (8%)", 8, "tax", 0, "", "a"))
    run(A, """INSERT INTO payments (id, session_id, kind, amount, received, method, tax, taxable, tax_parts) VALUES
              (1,1,'balance',108,'2025-06-01','check',8,100,'{"State": [8, 100]}'),(2,1,'tip',20,'2025-06-01',NULL,0,0,NULL)""")
    for pid, delta in ((1, -54), (2, -5)):
        inside(A, lambda: A._correction_payment(A.q("SELECT * FROM payments WHERE id=?", (pid,), one=True), delta, "2026-07-10", "typo"))
    assert [tuple(r) for r in rows(A, "SELECT kind, amount, method, tax, taxable, corrects FROM payments WHERE id > 2 ORDER BY id")] == [
        ("balance", -54.0, "check", -4.0, -50.0, 1), ("tip", -5.0, "", 0.0, 0.0, 2)]

def test_a_payment_voided_before_it_had_its_tax_gets_it_when_restored(env):
    A, c, freeze = env
    booked_with(A, freeze, ("a", "State", 8, False, True))
    lines(A, ("P", 100, "custom", 1, "", None), ("State (8%)", 8, "tax", 0, "", "a"))
    run(A, """INSERT INTO payments (id, session_id, kind, amount, received, method, voided) VALUES
              (1,1,'balance',54,'2026-06-01','cash','2026-06-02'),(2,1,'tip',20,'2026-06-01','cash','2026-06-02')""")
    for pid in (1, 2):
        post(c, f"/money/payment/{pid}/delete", set="restore")

    assert [tuple(r) for r in rows(A, "SELECT kind, tax, taxable FROM payments ORDER BY id")] == [("balance", 4.0, 50.0), ("other", 1.48, 18.52)]

    assert recorded(A, "tax_adjustments") == [(0.0, 0.0, {"State": [1.48, 18.52], "Sales tax": [-1.48, -18.52]})]

def test_less_of_the_price_taxed_with_the_same_tax_is_a_correction_too(env):
    A, c, freeze = env
    booked_with(A, freeze, ("a", "State", 8, False, True))
    tax = ("State (8%)", 8, "tax", 0, "", "a")
    lines(A, ("P", 100, "custom", 1, "", None), tax)
    pay(c, 1, "balance", 108, "2026-07-05")
    lines(A, ("P", 50, "custom", 1, "", None), ("Q", 50, "custom", 0, "", None), tax)
    inside(A, lambda: A.settle_tax(1))
    assert recorded(A, "tax_adjustments") == [(0.0, -50.0, {"State": [0.0, -50.0]})]

