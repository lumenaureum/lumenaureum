import html

import pytest

from test_photos_b2 import E, _session, _sql, calm_day, env

@pytest.fixture
def studio(env):
    A, c, tmp = env
    _session(A, "quoted", days=20)
    return A, c

def everything(A):
    return {t: [tuple(r) for r in _sql(A, f"SELECT * FROM {t} ORDER BY 1")] for t in ("lines", "payments", "expenses", "fee_schedules", "quotes")}, \
        [tuple(r) for r in _sql(A, "SELECT key, value FROM settings WHERE key IN ('mileage_rate', 'business_email', 'sales_tax_pct', 'rules') ORDER BY key")]

def said(c, url, data):
    r = c.post(url, data=data, environ_base=dict(E, HTTP_REFERER="https://localhost/settings?tab=prices"), follow_redirects=True)
    return html.unescape(r.get_data(as_text=True))

AMOUNT = "Type an amount as a number, such as 150 or 149.50. Nothing was saved."
ZERO = "Type an amount of 0 or more, such as 150. Nothing was saved."

@pytest.mark.parametrize("url, data, words", [
    ("/session/1/money", dict(what="line", label="Album", amount="abc"), AMOUNT),
    ("/session/1/money", dict(what="payment", kind="deposit", amount="1OO", received="2026-06-17"), AMOUNT),
    ("/session/1/money", dict(what="payment", kind="refund", amount="nan"), AMOUNT),
    ("/session/1/money", dict(what="expense", label="Backdrop", amount="12,5x", date="2026-06-17"), AMOUNT),
    ("/money/overhead", dict(label="Backdrop", amount="ten", date="2026-06-17"), AMOUNT),
    ("/session/1/quote/fee", dict(fee_key="custom", label="Album", amount="abc", qty="1"), AMOUNT),
    ("/session/1/quote/discount", dict(reason="Friend", pct="abc"), "Type a percentage from 0 to 100. Nothing was saved."),
    ("/session/1/quote/discount", dict(reason="Friend", pct="150"), "Type a percentage from 0 to 100. Nothing was saved."),
    ("/session/1/quote/discount", dict(reason="Friend", pct="-5"), "Type a percentage from 0 to 100. Nothing was saved."),
    ("/settings", dict(fees_posted="1", fee_amt_0="abc", fee_label_0="Changed"), ZERO),
    ("/settings", dict(fees_posted="1", new_label="Album", new_amount="-5"), ZERO),
    ("/settings", dict(fees_posted="1", new_label="Album", new_amount="99999999999"), "Amounts over $10,000,000 aren't taken. Nothing was saved."),
    ("/settings", dict(mileage_rate="abc"), "Type an amount from 0 to 100. Nothing was saved."),
    ("/settings", dict(mileage_rate="-1"), None),
    ("/settings", dict(sales_tax_pct="abc"), "Type a percentage from 0 to 25. Nothing was saved."),
    ("/settings", dict(business_email="nonsense", studio_name="Changed"), "Type an email address, such as studio@example.com. Nothing was saved.")])
def test_it_is_refused_and_nothing_is_saved(studio, url, data, words):
    A, c = studio
    before = everything(A)
    page = said(c, url, data)
    assert (words or "Nothing was saved.") in page and "data-refused" in page
    assert everything(A) == before

def test_what_is_right_is_saved_as_before(studio):
    A, c = studio
    said(c, "/settings", dict(fees_posted="1", new_label="Album", new_amount="$1,250.50"))
    assert '"amount": 1250.5' in _sql(A, "SELECT items FROM fee_schedules ORDER BY id DESC LIMIT 1")[0][0]
    said(c, "/settings", dict(mileage_rate="0.725", business_email="studio@example.com", studio_name="Sample"))
    assert dict(map(tuple, _sql(A, "SELECT key, value FROM settings WHERE key IN ('mileage_rate', 'business_email')"))) == {
        "mileage_rate": "0.725", "business_email": "studio@example.com"}
    said(c, "/settings", dict(business_email=""))
    assert _sql(A, "SELECT value FROM settings WHERE key='business_email'")[0][0] == ""
    said(c, "/session/1/money", dict(what="line", label="Album", amount="100"))
    said(c, "/session/1/money", dict(what="line", label="A credit", amount="-20"))
    assert _sql(A, "SELECT amount FROM lines WHERE label='A credit'")[0][0] == -20

@pytest.mark.parametrize("days", ["0", "9999", "abc", "-3", "2.5"])
def test_days_that_make_no_sense(studio, days):
    A, c = studio
    page = said(c, "/settings/type/family", dict(delivery_days=days, label="Family"))
    assert "Type a whole number of days from 1 to 365. Nothing was saved." in page

