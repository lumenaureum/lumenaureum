import json
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from clockpin import freeze_clock
from test_money_audit_130 import E, env, get_zip, household, line, one, pay, post, run, session, stmt, year
import test_upgrade_from_190 as U

DAY = date(2026, 6, 17)
TERMS = dict(deposit="100", event_pct="50", reschedule_fee="25", delivery_days="15", delivery_unit="business",
             event_delivery_days="20", event_delivery_unit="business", net_days="30", before_days="30", bal_wedding="before",
             bal_realestate="after", pay_cash="1", pay_check="1")
PAID, SIGNED, OPEN, NET, LATE, WEDDING, MEMBER = range(1, 8)

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):
    freeze_clock(monkeypatch, on=DAY)

def do(A, fn):
    with A.app.test_request_context():
        A.db()
        out = fn()
        A.db().commit()
        return out

def terms(A, c, **new):
    r = post(c, "/setup/money", **dict(TERMS, **new))
    assert A.C.BALANCE_NET_DAYS == int(dict(TERMS, **new)["net_days"]), r.get_data(as_text=True)[:400]

def signed(A, sid):
    run(A, "INSERT INTO documents (session_id, kind, signer, status, signed) VALUES (?, 'agreement', 'Client', 'signed', '2026-05-01')", (sid,))

def studio(A, c):
    post(c, "/setup/shoot", preset_weddings="1", preset_families="1", preset_realestate="1")
    terms(A, c)
    for sid, stage, shoot, stype in ((PAID, "shot", "2026-05-20", "family"), (SIGNED, "booked", "2026-06-24", "family"),
                                     (OPEN, "quoted", "2026-06-25", "family"), (NET, "shot", "2026-06-01", "realestate"),
                                     (LATE, "delivered", "2026-05-01", "family"), (WEDDING, "booked", "2026-07-10", "wedding"),
                                     (MEMBER, "booked", "2026-06-26", "family")):
        household(A, sid, f"Client {sid}")
        session(A, sid, sid, stage, shoot, stype)
        line(c, sid, "Session", 300, taxable=False)
    signed(A, SIGNED)
    signed(A, WEDDING)
    run(A, "UPDATE sessions SET plan_of=? WHERE id=?", (SIGNED, MEMBER))
    for sid in (PAID, NET, LATE):
        post(c, f"/session/{sid}/invoice/issue")
        run(A, "INSERT INTO invoice_sent (session_id, number, sig) SELECT session_id, number, 'x' FROM doc_numbers WHERE session_id=?", (sid,))
    pay(c, PAID, "balance", "300.00", "2026-06-17")
    run(A, "UPDATE sessions SET sd_shipped=shoot_date WHERE id IN (?, ?)", (PAID, LATE))

def due(A):
    def get():
        out = {}
        for sid in range(1, 8):
            s = A.q("SELECT s.*, h.name AS household FROM sessions s JOIN households h ON h.id=s.household_id WHERE s.id=?", (sid,), one=True)
            t = A.totals(sid)
            r = A.payment_reminder(s, t, kind="balance") or {}
            out[sid] = (A.balance_due_date(s["shoot_date"], s["type"], sid=sid), A.photos_due(sid), A.overdue(s, t), A.balance_when(s, t),
                        A.owed_now(s["stage"], t, s["shoot_date"], A.row_type(s), sid), r.get("words"))
        return out
    return do(A, get)

def statements(A):
    return [[(r["number"], r["due_on"]) for r in stmt(A, h, "2026-06")["invoices"]] for h in (PAID, NET, LATE)]

def test_what_is_settled_keeps_its_due_dates(env):
    A, c, _f = env
    studio(A, c)
    was, on_paper = due(A), statements(A)
    assert was[PAID][0] == "2026-06-10" and was[NET][0] == "2026-07-17" and was[WEDDING][0] == "2026-06-10"
    assert was[LATE][2]["amount"] == 300 and all(p[0][1] for p in on_paper)
    terms(A, c, delivery_days="60", delivery_unit="calendar", net_days="90", before_days="5")
    now = due(A)
    assert {k: now[k] for k in now if k != OPEN} == {k: was[k] for k in was if k != OPEN}
    assert now[OPEN][0] == "2026-08-24"
    assert statements(A) == on_paper

    signed(A, OPEN)
    terms(A, c, delivery_days="3", net_days="10", before_days="1")
    again = due(A)
    assert again[OPEN] == now[OPEN] and {k: again[k] for k in again if k != OPEN} == {k: was[k] for k in was if k != OPEN}
    assert statements(A) == on_paper

    run(A, "UPDATE sessions SET shoot_date='2026-07-01' WHERE id=?", (SIGNED,))
    assert due(A)[SIGNED][0] == "2026-07-22"

    household(A, 20, "New")
    session(A, 20, 20, "quoted", "2026-07-01", "family")
    assert do(A, lambda: A.balance_due_date("2026-07-01", "family", sid=20)) == do(A, lambda: A.delivery_date("2026-07-01", "family")) != "2026-07-22"

def test_a_paid_deposit_counts_as_approved(env):

    A, c, _f = env
    studio(A, c)
    for sid in (30, 31, 32):
        household(A, sid, f"Client {sid}")
        session(A, sid, sid, "quoted", "2026-07-01", "family")
        line(c, sid, "Session", 300, taxable=False)
    pay(c, 30, "deposit", "100.00", "2026-06-17")
    pay(c, 32, "deposit", "100.00", "2026-06-17")
    run(A, "UPDATE payments SET voided='2026-06-17' WHERE session_id=32")
    when = lambda: do(A, lambda: [A.balance_due_date("2026-07-01", "family", sid=sid) for sid in (30, 31, 32)])
    assert when() == ["2026-07-22"] * 3
    terms(A, c, delivery_days="60", delivery_unit="calendar")
    assert when() == ["2026-07-22", "2026-08-30", "2026-08-30"]

def test_a_session_of_a_type_no_longer_in_settings_keeps_its_date(env):
    A, c, _f = env
    studio(A, c)
    run(A, "UPDATE sessions SET type='retired' WHERE id=?", (LATE,))
    was = do(A, lambda: A.photos_due(LATE))
    terms(A, c, delivery_days="60", delivery_unit="calendar")
    assert do(A, lambda: A.photos_due(LATE)) == was

def test_a_types_own_delivery_time_too(env):
    A, c, _f = env
    studio(A, c)
    was, on_paper = due(A), statements(A)
    post(c, "/settings/type/family", label="Family", minutes="60", delivery_days="45", delivery_unit="calendar")
    assert A.C.delivery_promise("family") == (45, "calendar")
    now = due(A)
    assert {k: now[k] for k in now if k != OPEN} == {k: was[k] for k in was if k != OPEN} and now[OPEN][0] != was[OPEN][0]
    assert statements(A) == on_paper

def test_an_agreement_not_signed_yet_says_todays_time_and_a_signed_ones_plan_the_time_agreed(env):
    A, c, _f = env
    studio(A, c)
    terms(A, c, delivery_days="60", delivery_unit="calendar")
    assert do(A, lambda: (A.promise_of(OPEN, "family"), A.promise_of(MEMBER, "family"), A.agreement_ctx(OPEN)["delivery_days"],
                          A.agreement_ctx(MEMBER)["delivery_days"])) == ((60, "calendar"), (15, "business"), 60, 15)

def test_an_erased_clients_trade_stays_on_its_line(env):
    A, c, _f = env
    household(A, 1, "Heron family")
    session(A, 1, 1, "shot", "2026-06-10", "family")
    line(c, 1, "Session", 300, taxable=False)
    pay(c, 1, "deposit", "100.00", "2026-06-17", method="Other: trade, a framed print from the Herons")
    pay(c, 1, "balance", "200.00", "2026-06-17")
    figures = lambda: do(A, lambda: {k: v for k, v in A.year_summary(2026).items() if k in ("sessions", "other", "gross", "net", "tax", "refunds")})
    before = figures()
    assert before["other"] == 100 and before["sessions"] == 200
    csv_ = [(r["kind"], r["amount"]) for r in get_zip(c, 2026)["payments.csv"]]
    do(A, lambda: A._delete_client_rows(1, None, [1]))
    assert figures() == before
    assert [(r["kind"], r["amount"]) for r in get_zip(c, 2026)["payments.csv"]] == csv_
    con = A.connect()
    kept = json.dumps([tuple(r) for r in con.execute("SELECT * FROM books")])
    con.close()
    assert "Heron" not in kept and "framed" not in kept

def test_a_trip_entered_now_is_to_the_exact_cent_everywhere(env):
    A, c, _f = env
    run(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('mileage_rate', '0.725')")
    household(A, 1, "Heron family")
    session(A, 1, 1, "shot", "2026-06-10", "family")
    post(c, "/session/1/money", what="expense", label="Drive", miles="37", amount="0", date="2026-06-10")
    assert year(A, 2026)["exp"]["mc"] == 26.83 == do(A, lambda: A.fee_amount(dict(amount=0, unit="mile"), 37))[1]
    f = get_zip(c, 2026)
    assert f["mileage.csv"][0]["amount"] == f["summary.csv"][-1]["mileage"] == "26.83"
    assert do(A, lambda: (A.totals(1)["cost"], A._totals(1)["cost"], A.year_summary(2026)["mileage"])) == (26.83, 26.83, 26.83)
    assert "$26.83" in c.get("/money?year=2026", environ_base=E).get_data(as_text=True)
    do(A, lambda: A._delete_client_rows(1, None, [1]))
    assert year(A, 2026)["exp"]["mc"] == 26.83

def test_a_trip_from_before_keeps_its_cents_through_everything(env):
    A, c, _f = env
    household(A, 1, "Heron family")
    session(A, 1, 1, "shot", "2025-06-10", "family")
    run(A, "INSERT INTO expenses (id, session_id, date, label, amount, miles, rate, old_cents) VALUES (1, 1, '2025-06-10', 'Drive', 0, 37, 0.725, 1)")
    assert year(A, 2025)["exp"]["mc"] == 26.82

    post(c, "/money/expense/1/correct", should_be="0", miles_should_be="0", why="typed twice")
    assert (year(A, 2025)["exp"]["mc"], year(A, 2026)["exp"]["mc"]) == (26.82, -26.82)
    do(A, lambda: A._delete_client_rows(1, None, [1]))
    assert (year(A, 2025)["exp"]["mc"], year(A, 2026)["exp"]["mc"]) == (26.82, -26.82)

def test_the_update_marks_the_trips_already_there(tmp_path, monkeypatch):

    A, c = U._open_studio(tmp_path, monkeypatch)
    U._sign_in(A, c, int(__import__("time").time()))
    con = A.connect()
    try:
        assert con.execute("SELECT COUNT(*) FROM expenses WHERE miles != 0 AND NOT old_cents").fetchone()[0] == 0
        assert json.loads(con.execute("SELECT value FROM settings WHERE key='due_terms'").fetchone()[0])["kept"] == {}

        con.execute("ALTER TABLE expenses DROP COLUMN old_cents")
        con.execute("INSERT INTO expenses (id, date, label, amount, miles, rate) VALUES (9001, '2026-03-03', 'Drive', 0, 37, 0.725)")
        con.commit()
    finally:
        con.close()
    A.init_db()
    assert do(A, lambda: A.year_corrections("2026")) is not None
    assert do(A, lambda: A.q("SELECT " + A.trip_sql() + " v FROM expenses WHERE id=9001", (0,), one=True)["v"]) == 26.82

