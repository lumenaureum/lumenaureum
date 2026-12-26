import os
import sys
from datetime import timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_client_page_141 import E, _page, _session, env
from clockpin import freeze_clock
from test_39_155 import q, _priced, _ctx

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):

    freeze_clock(monkeypatch)

def _before(A, days=30):
    with A.app.test_request_context():
        A._save_rules(BEFORE_TYPES=["family"], BALANCE_BEFORE_DAYS=days)
        A.db().commit()

def _invoice_task(A):
    return q(A, "SELECT id, stage, due, done FROM tasks WHERE session_id=1 AND title='Send invoice'")

def test_the_balance_invoice_is_a_booked_task_due_per_the_terms(env):
    A, c = env
    _before(A)
    _session(A, "booked", days=60)
    _priced(A)
    shoot = (A.today() + timedelta(days=60))
    rows = _invoice_task(A)
    assert len(rows) == 1 and rows[0][1] == "booked", rows
    assert q(A, "SELECT offset_days FROM tasks WHERE id=?", (rows[0][0],))[0][0] == -30
    assert rows[0][2] and rows[0][2] != shoot.isoformat()

    v = _ctx(A, A.bill_ctx, 1)
    assert v["due_rule"] == A.long_date((shoot - timedelta(days=30)).isoformat())
    today = c.get("/", environ_base=E).get_data(as_text=True)
    assert "Send the balance invoice" in today or "Send the balance invoice" in _page(c)

def test_the_deposit_invoice_does_not_settle_the_balance_invoice(env):
    A, c = env
    _before(A)
    _session(A, "booked", days=60)
    _priced(A)
    r = c.post("/session/1/invoice/deposit-sent", data={}, environ_base=E)
    assert r.status_code in (302, 303)
    _page(c)
    assert _invoice_task(A)[0][3] is None

def test_other_types_keep_send_invoice_after_the_shoot(env):
    A, c = env
    _session(A, "booked", days=60)
    _priced(A)
    rows = _invoice_task(A)
    assert len(rows) == 1 and rows[0][1] == "shot", rows

def test_after_the_shoot_an_unsent_balance_invoice_asks_in_shot(env):
    A, c = env
    _before(A)
    _session(A, "booked", days=60)
    _priced(A)
    con = A.connect()
    con.execute("UPDATE sessions SET stage='shot' WHERE id=1")
    con.commit()
    con.close()
    with A.app.test_request_context():
        A.sync_workflow_tasks(1)
        A.db().commit()
    rows = [r_ for r_ in _invoice_task(A) if r_[3] is None]
    assert len(rows) == 1 and rows[0][1] == "shot", rows

def test_a_payment_link_prints_on_invoices_and_quotes(env):
    A, c = env
    _session(A, "booked", days=60)
    c.post("/settings", data={"payment_link": "https://square.link/u/reyesframe"}, environ_base=E)
    assert q(A, "SELECT value FROM settings WHERE key='payment_link'")[0][0] == "https://square.link/u/reyesframe"
    _priced(A)
    inv = c.get("/session/1/invoice", environ_base=E).get_data(as_text=True)
    assert 'Pay online: <a href="https://square.link/u/reyesframe" rel="noopener noreferrer">' in inv
    page = c.get("/session/1/quote/preview", environ_base=E).get_data(as_text=True)
    assert 'Pay online: <a href="https://square.link/u/reyesframe"' in page

def test_only_an_https_payment_link_is_kept(env):
    A, c = env
    for bad in ("http://square.link/u/x", "javascript:alert(1)", "square.link/u/x", "https://exa mple.com",
                'https://example.com/"><script>'):
        c.post("/settings", data={"payment_link": bad}, environ_base=E)
        assert not q(A, "SELECT value FROM settings WHERE key='payment_link' AND value != ''"), bad
        assert A.clean_payment_link(bad) is None
    assert A.clean_payment_link(" https://www.paypal.com/paypalme/reyes ") == "https://www.paypal.com/paypalme/reyes"

def test_no_payment_link_leaves_quotes_as_they_were(env):
    A, c = env
    _session(A, "booked", days=60)
    _priced(A)
    page = c.get("/session/1/quote/preview", environ_base=E).get_data(as_text=True)
    assert page and "Pay online" not in page
    assert "Pay online" not in c.get("/session/1/invoice", environ_base=E).get_data(as_text=True)

