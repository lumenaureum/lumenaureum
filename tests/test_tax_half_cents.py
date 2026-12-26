import json
import os
import shutil
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "tools")]
from clockpin import freeze_clock
from helpers import fresh_modules
from make_fixture_half_cents import (BOOKED, CANCELED, DAY, DISCOUNTED, DRAFT, HALF, INSIDE, PAID, PASSWORD, PLAN, SENT,
                                     TAXES, figures)
from test_money_audit_130 import E, env, household, line, one, pay, post, run, session, tot, year

FIXTURE = ROOT / "tests" / "fixtures" / "half-cents-1.9.0"
WAS = json.loads((FIXTURE / "figures.json").read_text())

@pytest.fixture
def upgraded(tmp_path, monkeypatch):

    for name in ("crm.db", "keyring.json"):
        shutil.copyfile(FIXTURE / name, tmp_path / name)
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.delenv("CRM_KEYRING", raising=False)
    freeze_clock(monkeypatch, on=DAY)
    fresh_modules()
    import app as A
    from vault import backup as B
    monkeypatch.setattr(B, "sealed_backup", lambda *a, **kw: None)
    from helpers import signed_in_client, unlock_new_install
    unlock_new_install(A, password=PASSWORD)
    return A, signed_in_client(A)

def in_req(A, fn):
    with A.app.test_request_context():
        A.db()
        out = fn()
        A.g.db.commit()
        return out

def but_the_draft(f):

    return {k_: v_ for k_, v_ in f.items() if k_ != str(DRAFT)}

def adjustments(A):
    return one(A, "SELECT COUNT(*) FROM tax_adjustments")[0]

def test_the_rounding_is_exact_and_half_up(env):
    A, _c, _f = env
    assert A.half_up(Fraction("2662.5")) == 26.63 and A.half_up(Fraction("-2662.5")) == -26.63
    assert A.half_up(Fraction("2662.4999999999999999")) == 26.62 and A.half_up(Fraction(0)) == 0
    assert A.times(0.725, 37) == 26.83 and A.times(20, 3) == 60

def test_every_whole_dollar_price_is_taxed_to_the_exact_cent(env):

    A, _c, _f = env
    household(A, 1, "Heron family")
    session(A, 1, 1, "inquiry", "2026-12-20", "family")
    run(A, "INSERT INTO lines (session_id, label, amount, kind, taxable) VALUES (1, 'Session', 1, 'custom', 1)")
    for rate in ("8.875", "7.25", "8.25", "4.5"):
        run(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('taxes', ?)", (json.dumps([dict(TAXES[0], rate=float(rate))]),))
        with A.app.test_request_context():
            for price in range(1, 3001):
                A.x("UPDATE lines SET amount=? WHERE session_id=1", (price,))
                want = (price * 100 * Fraction(rate) / 100 + Fraction(1, 2)).__floor__()
                assert round(A.tax_figures(1)[0]["amount"] * 100) == want, (rate, price)

def test_a_new_session_quote_invoice_payment_and_refund(env):
    A, c, _f = env
    run(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('taxes', ?)", (json.dumps(TAXES[:1]),))
    household(A, 1, "Heron family")
    session(A, 1, 1, "quoted", "2099-05-01", "family")
    line(c, 1, "Family session", 300)
    assert tot(A, 1)["quoted"] == 326.63
    run(A, "UPDATE sessions SET stage='quoted'")
    post(c, "/session/1/quote/send", total="326.63")
    data = json.loads(one(A, "SELECT data FROM quote_versions WHERE session_id=1")[0])
    assert data["total"] == 326.63 and data["lines"][-1]["amount"] == 26.63
    today = A.today().isoformat()
    pay(c, 1, "deposit", "100.00", today)
    pay(c, 1, "balance", "226.63", today)
    assert year(A, A.today().year)["tax_due"] == 26.63
    pay(c, 1, "refund", "326.63", today)
    assert year(A, A.today().year)["tax_due"] == 0

def test_a_half_cent_share_of_a_part_payment_goes_up(env):

    A, c, _f = env
    run(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('taxes', ?)", (json.dumps(TAXES[:1]),))
    household(A, 1, "Heron family")
    session(A, 1, 1, "quoted", "2099-05-01", "family")
    line(c, 1, "Family session", "100.57")
    today = A.today().isoformat()
    pay(c, 1, "deposit", "54.75", today)
    assert [r_[0] for r_ in [one(A, "SELECT tax FROM payments")]] == [4.47]
    pay(c, 1, "balance", "54.75", today)
    assert year(A, A.today().year)["tax_due"] == 8.93

def test_a_tax_inside_the_price(env):

    A, c, _f = env
    run(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('taxes', ?)", (json.dumps([dict(TAXES[1], default=True)]),))
    household(A, 1, "Heron family")
    session(A, 1, 1, "quoted", "2099-05-01", "family")
    line(c, 1, "Family session", "100.11")
    with A.app.test_request_context():
        assert A.tax_figures(1)[0]["amount"] == 16.69 and A.totals(1)["quoted"] == 100.11
    pay(c, 1, "deposit", "100.11", A.today().isoformat())
    assert year(A, A.today().year)["tax_due"] == 16.69

def test_travel_by_the_mile_is_to_the_exact_cent(env):
    A, _c, _f = env
    assert A.fee_amount(dict(amount=0.725, unit="mile"), 37) == (0.725, 26.83)

def test_an_upgraded_studio_reads_to_the_cent_as_1_9_0_did(upgraded):
    A, _c = upgraded
    now = in_req(A, lambda: figures(A))
    was = but_the_draft(WAS)
    for k_ in was:
        assert now[k_] == was[k_], k_
    assert WAS[str(SENT)]["taxes"] == [["Sales tax", 26.62]]
    assert WAS[str(DISCOUNTED)]["entries"][0][3] == 161.87
    assert WAS[str(INSIDE)]["taxes"] == [["Tax in the price", 16.68]]
    assert now[str(DRAFT)]["taxes"] == [["Sales tax", 26.63]] and now[str(DRAFT)]["totals"]["quoted"] == 326.63

def test_working_on_after_the_update_moves_nothing_issued(upgraded):

    A, c = upgraded

    def again():
        A.retax_open_quotes()
        for sid in range(1, 10):
            A.reapply_discount(sid)
            A.money_changed(sid)
    before = adjustments(A)
    in_req(A, again)
    assert adjustments(A) == before
    now = in_req(A, lambda: figures(A))
    assert but_the_draft(now) == but_the_draft(WAS)
    with A.app.test_request_context():
        assert not A.quote_changed(SENT)

def test_the_rest_is_paid_and_given_back_at_the_figures_agreed(upgraded):
    A, c = upgraded
    day = DAY.isoformat()
    pay(c, BOOKED, "balance", "226.62", day)
    assert abs(tot(A, BOOKED)["due"]) < 0.005
    taxes = lambda sid: round(in_req(A, lambda: A.stored_tax(sid)), 2)
    assert taxes(BOOKED) == 26.62
    pay(c, HALF, "balance", "54.75", day)
    assert taxes(HALF) == 8.93
    pay(c, BOOKED, "refund", "326.62", day)
    assert taxes(BOOKED) == 0
    assert round(sum(r_["tax"] for r_ in year(A, 2025)["tax_rows"]), 2) == WAS["year 2025"]["tax"]
    post(c, f"/session/{SENT}/invoice/issue")
    html = one(A, "SELECT html FROM bill_snapshots WHERE session_id=?", (SENT,))[0]
    assert "$326.62" in html and "$26.62" in html and "326.63" not in html

def test_a_price_changed_after_the_update_is_taxed_exactly(upgraded):
    A, c = upgraded

    def put(amount):
        A.x("UPDATE lines SET amount=? WHERE session_id=? AND kind='custom'", (amount, SENT))
        A.reapply_discount(SENT)
        return A.totals(SENT)["quoted"]
    assert in_req(A, lambda: put(340)) == 370.18
    assert in_req(A, lambda: put(300)) == 326.62

def test_a_line_without_a_tax_leaves_the_tax_alone(upgraded):

    A, _c = upgraded

    def park(sid):
        A.x("INSERT INTO lines (session_id, label, amount, kind, taxable) VALUES (?, 'Parking', 10, 'custom', 0)", (sid,))
        A.reapply_discount(sid)
        return A.totals(sid)["quoted"], [f_["amount"] for f_ in A.tax_figures(sid)]
    assert in_req(A, lambda: park(SENT)) == (336.62, [26.62])
    assert in_req(A, lambda: park(INSIDE)) == (110.11, [16.68])

def _look_again(A):

    run(A, "DELETE FROM settings WHERE key=?", (A.TAXED_BEFORE,))

def test_a_session_that_cannot_be_worked_out_stops_nothing(upgraded, monkeypatch):

    A, _c = upgraded
    before = json.loads(one(A, "SELECT value FROM settings WHERE key=?", (A.TAXED_BEFORE,))[0])["sessions"]
    _look_again(A)
    real = A._tax_target

    def bad(sid, by_name=False):
        if sid == BOOKED:
            raise ValueError("a bad value in this session")
        return real(sid, by_name)
    monkeypatch.setattr(A, "_tax_target", bad)
    in_req(A, A._keep_old_taxes)
    monkeypatch.setattr(A, "_tax_target", real)
    after = json.loads(one(A, "SELECT value FROM settings WHERE key=?", (A.TAXED_BEFORE,))[0])["sessions"]
    assert after == dict(before, **{str(BOOKED): ["*"]})
    in_req(A, lambda: A.reapply_discount(BOOKED))
    assert tot(A, BOOKED)["quoted"] == 326.62

@pytest.mark.parametrize("how", ["link", "sent"])
def test_a_price_on_a_document_that_is_out_never_moves(upgraded, how):

    A, _c = upgraded
    assert tot(A, DRAFT)["quoted"] == 326.63
    run(A, "UPDATE lines SET amount=26.62 WHERE session_id=? AND kind='tax'", (DRAFT,))
    if how == "link":
        run(A, "CREATE TABLE esign_links (id INTEGER PRIMARY KEY, session_id INTEGER, doc_id INTEGER)")
        run(A, "INSERT INTO esign_links (session_id) VALUES (?)", (DRAFT,))
    else:
        run(A, "INSERT INTO documents (session_id, kind, signer, sent) VALUES (?, 'agreement', 'Ann Wigeon', '2026-12-01')", (DRAFT,))
    _look_again(A)
    in_req(A, A._keep_old_taxes)
    in_req(A, lambda: A.reapply_discount(DRAFT))
    assert tot(A, DRAFT)["quoted"] == 326.62

def test_the_unlock_goes_on_when_the_look_fails(upgraded, monkeypatch):
    A, _c = upgraded
    _look_again(A)
    run(A, "DELETE FROM settings WHERE key='charges_seeded'")

    def bad():
        raise ValueError("the look as a whole")
    monkeypatch.setattr(A, "_keep_old_taxes", bad)
    A._unlock_work()
    assert one(A, "SELECT value FROM settings WHERE key='charges_seeded'")[0] == "1"
    in_req(A, lambda: A.reapply_discount(SENT))
    assert tot(A, SENT)["quoted"] == 326.62

def test_a_reschedule_fee_keeps_the_plan_agreed(upgraded):

    A, _c = upgraded

    def fee():
        A.x("""INSERT INTO lines (session_id, label, amount, kind, fee_key, taxable) VALUES (?, 'Reschedule fee', 50, 'fee',
               'reschedule', 1)""", (PLAN,))
        A.reapply_discount(PLAN)
        return [r_["amount"] for r_ in A.installment_schedule(PLAN)], A.totals(PLAN)["quoted"]
    plan, total = in_req(A, fee)
    assert plan[:2] == [75.54, 75.54] and total == 381.06
    assert round(sum(plan), 2) == round(total - 100, 2)

def test_the_look_is_taken_once_and_a_new_studio_has_nothing_to_keep(upgraded, tmp_path):
    A, c = upgraded
    kept = json.loads(one(A, "SELECT value FROM settings WHERE key=?", (A.TAXED_BEFORE,))[0])
    assert set(kept["sessions"]) == {str(s_) for s_ in (SENT, BOOKED, PAID, HALF, INSIDE, PLAN, CANCELED, DISCOUNTED)}
    in_req(A, A._keep_old_taxes)
    assert json.loads(one(A, "SELECT value FROM settings WHERE key=?", (A.TAXED_BEFORE,))[0]) == kept
    household(A, 50, "New family")
    session(A, 50, 50, "quoted", "2027-06-01", "family")
    line(c, 50, "Family session", 300)
    assert tot(A, 50)["quoted"] == 326.63

def test_print_orders_split_as_before_only_for_orders_from_before(upgraded):
    import printorders as P
    A, _c = upgraded
    assert P.share(5, 1, 2) == 3 and P.share(-5, 1, 2) == -3 and P.share(446, 1, 3) == 149
    with A.app.test_request_context():
        assert not A.app.config["prints_split_before"](1)
        A.x("UPDATE settings SET value=? WHERE key=?", (json.dumps(dict(sessions={}, prints=7)), A.TAXED_BEFORE))
        assert A.app.config["prints_split_before"](7) and not A.app.config["prints_split_before"](8)

