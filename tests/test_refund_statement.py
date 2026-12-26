import json
import re

import pytest

from test_yearclose_160 import E, env, household, line, one, post, session, text

def closing(A, month, hid=1):
    with A.app.test_request_context():
        return A.statement_ctx(hid, month)["closing"]

def pay(c, kind, amount, day, sid=1):
    post(c, f"/session/{sid}/money", what="payment", kind=kind, amount=str(amount), received=day, method="cash")

CASES = {
    "in full": ([("balance", 35), ("refund", 35)], [0, 0, 0]),
    "in part": ([("balance", 35), ("refund", 15)], [0, 0, 0]),
    "twice": ([("balance", 35), ("refund", 15), ("refund", 20)], [0, 0, 0]),
    "with a tip": ([("balance", 35), ("tip", 10), ("refund", 35)], [0, 0, 0]),
    "deposit, then the rest": ([("deposit", 15), ("refund", 15)], [20, 20, 20]),
    "too much, then the extra back": ([("balance", 50), ("refund", 15)], [-15, 0, 0]),
    "too much, then all of it back": ([("balance", 50), ("refund", 50)], [-15, 0, 0]),
}
DAYS = ["2026-09-10", "2026-10-10", "2026-11-10", "2026-12-10"]

@pytest.mark.parametrize("what", CASES)
def test_a_session_paid_without_an_invoice(env, what):
    A, c, freeze = env
    did, want = CASES[what]
    freeze("2026-09-01")
    household(A, 1, "Lane")
    session(A, 1, 1, "shot", "2026-08-20")
    line(c, 1, "Session", 35)
    for day, (kind, amt) in zip(DAYS, did):
        freeze(day)
        pay(c, kind, amt, day)
    freeze("2026-12-20")
    assert [closing(A, m) for m in ("2026-09", "2026-10", "2026-12")] == want, what
    page = text(c.get("/client/1/statement?m=2026-12", environ_base=E).get_data(as_text=True))
    assert "Credit on" not in page
    assert ("Balance due" in page and "$20.00" in page) == (want[-1] == 20)

def test_a_refund_after_the_years_end(env):
    A, c, freeze = env
    freeze("2026-12-05")
    household(A, 1, "Lane")
    session(A, 1, 1, "shot", "2026-12-01")
    line(c, 1, "Session", 35)
    pay(c, "balance", 35, "2026-12-05")
    before = c.get("/client/1/statement?m=2026-12", environ_base=E).get_data(as_text=True)
    freeze("2027-02-10")
    pay(c, "refund", 35, "2027-02-10")
    assert closing(A, "2026-12") == 0 and closing(A, "2027-02") == 0 and closing(A, "2027-01") == 0
    after = c.get("/client/1/statement?m=2026-12", environ_base=E).get_data(as_text=True)

    main = lambda p: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", p.split("<body", 1)[1])).replace("Dec 1, 2026", "Dec 1")[:6000]
    assert main(before) == main(after)

def test_the_price_lowered_after_payment(env):
    A, c, freeze = env
    freeze("2026-09-01")
    household(A, 1, "Lane")
    session(A, 1, 1, "shot", "2026-08-20")
    line(c, 1, "Session", 35)
    pay(c, "balance", 35, "2026-09-01")
    lid = one(A, "SELECT id FROM lines WHERE label='Session'")[0]
    con = A.connect()
    con.execute("UPDATE lines SET amount=25 WHERE id=?", (lid,))
    con.commit()
    con.close()
    with A.app.test_request_context():
        A.sync_charges(1)
        A.db().commit()
    assert closing(A, "2026-09") == -10
    freeze("2026-10-10")
    pay(c, "refund", 35, "2026-10-10")
    assert closing(A, "2026-10") == 0

def test_a_charge_withdrawn_before_this_version_returns_once(env):
    A, c, freeze = env
    freeze("2026-09-01")
    household(A, 1, "Lane")
    session(A, 1, 1, "shot", "2026-08-20")
    line(c, 1, "Session", 35)
    pay(c, "balance", 35, "2026-09-01")
    freeze("2026-10-10")
    pay(c, "refund", 35, "2026-10-10")
    con = A.connect()
    con.execute("INSERT INTO charges (session_id, at, amount, number, label) VALUES (1, '2026-10-10', -35, '', 'Work done withdrawn')")
    con.execute("DELETE FROM settings WHERE key='refunded_charges'")
    con.commit()
    con.close()
    assert closing(A, "2026-10") == -35
    for _ in range(2):
        with A.app.test_request_context():
            A._restore_refunded_charges()
            A.db().commit()
    freeze("2026-12-20")
    assert [closing(A, m) for m in ("2026-09", "2026-10", "2026-12")] == [0, 0, 0]

PRINTS = {
    "in full": ([("payment", 4850), ("refund", 4850)], 0),
    "in part": ([("payment", 4850), ("refund", 2000)], 0),
    "twice": ([("payment", 4850), ("refund", 2000), ("refund", 2850)], 0),
    "half paid, that half back": ([("payment", 2000), ("refund", 2000)], 28.5),
    "too much, the extra back": ([("payment", 5000), ("refund", 150)], 0),
    "too much, not yet back": ([("payment", 5000)], -1.5),
}

@pytest.mark.parametrize("what", PRINTS)
def test_a_print_order(env, what):
    A, c, freeze = env
    freeze("2026-12-20")
    household(A, 1, "Lane")
    session(A, 1, 1, "delivered", "2026-08-20")
    did, want = PRINTS[what]
    con = A.connect()
    pid = con.execute("SELECT id FROM people WHERE household_id=1 LIMIT 1").fetchone()
    pid = pid[0] if pid else con.execute("INSERT INTO people (household_id, name, role) VALUES (1, 'Ana Lane', 'adult')").lastrowid
    con.execute("""INSERT INTO print_orders (oid, gid, session_id, contact_id, state, invoice_number, invoice_issued, invoice_data, collected_at, payload)
                   VALUES (?, 'g-x', 1, ?, 'paid', 'P-1', '2026-09-01', ?, '2026-09-01', '{}')""", ("a" * 32, pid, json.dumps(dict(total=4850))))
    for day, (kind, cents) in zip(DAYS, did):
        con.execute("INSERT INTO print_payments (order_id, kind, amount_cents, received, method) VALUES (1, ?, ?, ?, 'cash')", (kind, cents, day))
    con.commit()
    con.close()
    assert closing(A, "2026-12") == want
    page = text(c.get("/client/1/statement?m=2026-12", environ_base=E).get_data(as_text=True))
    assert ("Balance due" in page) == (want > 0) and ("Credit on" in page) == (want < 0)


