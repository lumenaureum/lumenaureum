import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, sql

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def test_a_recorded_notice_does_not_survive_an_error_page(studio, monkeypatch):
    A, c = studio
    monkeypatch.setitem(A.app.config, "PROPAGATE_EXCEPTIONS", False)
    A.app.testing = False
    sid = new_session(A, "family", "booked", shoot_date=day(14))
    sql(A, "INSERT INTO payments (session_id, kind, amount, received, method) VALUES (?, 'deposit', 100, ?, 'cash')", (sid, day(0)))
    said = []

    def fails(*a, **kw):
        said.append(A.session.get("notice") or "")
        raise RuntimeError("no")
    A_session_notice = "Recorded. That's more than the refund due."
    real = A.amount_in

    def early(v, *a, **kw):
        A.session["notice"], A.session["notice_refused"] = A_session_notice, "warn"
        return real(v, *a, **kw)
    monkeypatch.setattr(A, "amount_in", early)
    monkeypatch.setattr(A, "record_payment", fails)
    r = c.post(f"/session/{sid}/money", data=dict(what="payment", kind="other", amount="60", received=day(0), method="cash"), environ_base=E)
    assert r.status_code == 500 and said == [A_session_notice]
    with c.session_transaction() as s:
        assert not s.get("notice") and not s.get("notice_refused")
    assert one(A, "SELECT COUNT(*) FROM payments WHERE session_id=?", (sid,))[0] == 1

def test_a_notice_that_is_true_survives_a_page_that_fails_to_open(studio):
    A, c = studio
    with c.session_transaction() as s:
        s["notice"] = "Recorded $5.00."
    assert c.get("/no-such-page", environ_base=E).status_code == 404
    with c.session_transaction() as s:
        assert s.get("notice") == "Recorded $5.00."

def test_the_intake_questions_are_not_called_sent_without_an_address(studio):
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=day(14))
    sql(A, "UPDATE people SET email=''")
    c.post(f"/session/{sid}/intake/send", data={"mail": "1", "back": "/c/1"}, environ_base=E)
    assert one(A, "SELECT COUNT(*) FROM log WHERE summary=?", (A.INTAKE_SENT,))[0] == 0
    with c.session_transaction() as s:
        assert "no email address, so nothing was sent" in s["notice"]
    sql(A, "UPDATE people SET email='dana@example.com'")
    r = c.post(f"/session/{sid}/intake/send", data={"mail": "1", "back": "/c/1"}, environ_base=E)
    assert r.location.startswith("mailto:") and one(A, "SELECT COUNT(*) FROM log WHERE summary=?", (A.INTAKE_SENT,))[0] == 1

