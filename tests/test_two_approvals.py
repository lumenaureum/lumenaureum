import html
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, make_studio, new_session, one, run

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def page(c, url):
    return html.unescape(c.get(url, environ_base=E).get_data(as_text=True))

def approve_form(text, url):

    f = re.search(rf'<form method="post" action="{re.escape(url)}"(.*?)</form>', text, re.S).group(0)
    return dict(re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', f)), f

def left(c, vid):
    m = re.search(r'id="quote-left">(.*?)</span>', page(c, f"/quote/{vid}"))
    return m.group(1) if m else ""

def quote(A, c):
    sid = new_session(A)
    c.post(f"/session/{sid}/quote/fee", data={"fee_key": "family", "qty": "1"}, environ_base=E)
    c.post(f"/session/{sid}/quote/send", data={"total": "300"}, environ_base=E)
    return one(A, "SELECT MAX(id) FROM quote_versions")[0]

def reviewed(A, *a):
    return run(A, lambda: A.doc_reviewed("terms", *a))

@pytest.mark.parametrize("where", ["/fees/1", "/fees/sheet", "quote"])
def test_two_approvals_clear_a_quote_and_the_price_list(studio, where):
    A, c = studio
    vid = quote(A, c)
    where = f"/quote/{vid}" if where == "quote" else where
    assert left(c, vid) == "Still to approve: your prices and your family session terms."
    fields, form = approve_form(page(c, where), "/fees/1/approve")
    assert "Approve these prices and the terms on your price list as they are?" in form
    c.post("/fees/1/approve", data=fields, environ_base=E)
    r = page(c, "/fees/1")
    assert "and the terms on your price list. They print as yours from now on." in r
    assert run(A, lambda: A.prices_approved(1)) and reviewed(A) and not reviewed(A, "family")
    assert left(c, vid) == "Still to approve: your family session terms."
    assert "SAMPLE" not in page(c, "/fees/sheet").split('<div class="page">', 1)[1] and "/approve" not in page(c, "/fees/1")
    c.post("/settings/review/terms", data={"type": "family"}, environ_base=E)
    text = page(c, f"/quote/{vid}")
    assert left(c, vid) == "" and "SAMPLE" not in text.split('<div class="page">', 1)[1]

def test_each_record_says_what_when_and_by_whom(studio):
    A, c = studio
    fields, _f = approve_form(page(c, "/fees/1"), "/fees/1/approve")
    c.post("/fees/1/approve", data=fields, environ_base=E)
    day = run(A, lambda: A.today().isoformat())
    price = run(A, lambda: A._price_approvals()["1"])
    terms = run(A, lambda: A._setting_dict("review_marks")["terms:*"])
    assert (price["on"], price["by"]) == (day, "Owner") and price["code"]
    assert (terms["on"], terms["by"], terms["mark"]) == (day, "Owner", fields["terms"])
    assert terms["terms"] == [list(t) for t in run(A, lambda: A.C.build_terms(None, A.setting("business_name")))]
    said = [r[0] for r in run(A, lambda: A.q("SELECT action FROM audit ORDER BY id"))]
    assert any(s.startswith("Approved the prices") for s in said) and any(s.startswith("Reviewed the terms") for s in said)

def test_an_edit_puts_only_the_terms_back_and_approve_covers_them_again(studio):
    A, c = studio
    fields, _f = approve_form(page(c, "/fees/1"), "/fees/1/approve")
    c.post("/fees/1/approve", data=fields, environ_base=E)
    c.post("/settings/review/terms", data={"type": "family"}, environ_base=E)
    run(A, lambda: A._put_setting("business_name", "Harbor Bridge Photography"))
    assert run(A, lambda: A.prices_approved(1)) and reviewed(A, "family")
    changed = run(A, lambda: A._save_rules(TRAVEL_FREE_MILES=40)) or run(A, A.terms_mark) != fields["terms"]
    assert changed and not reviewed(A)
    again, form = approve_form(page(c, "/fees/1"), "/fees/1/approve")
    assert "Approve the terms on your price list as they are?" in form and ">Approve these terms</button>" in form
    r = c.post("/fees/1/approve", data=fields, environ_base=E, follow_redirects=True).get_data(as_text=True)
    assert "changed since this page opened" in r and not reviewed(A)
    c.post("/fees/1/approve", data=again, environ_base=E)
    assert reviewed(A) and "/approve" not in page(c, "/fees/1")

def test_prices_changed_stay_approved_and_leave_the_terms_alone(studio):
    A, c = studio
    fields, _f = approve_form(page(c, "/fees/1"), "/fees/1/approve")
    c.post("/fees/1/approve", data=fields, environ_base=E)
    items = run(A, lambda: A.current_schedule()["items"])
    c.post("/settings?tab=prices", data={"fees_posted": "1", "fee_amt_0": str(items[0]["amount"] + 5)}, environ_base=E)
    new = run(A, lambda: A.current_schedule()["id"])
    assert new == 2 and run(A, lambda: A.prices_approved(2)) and reviewed(A)

@pytest.mark.parametrize("had", ["prices", "terms"])
def test_a_studio_that_approved_one_before_keeps_it(studio, had):
    A, c = studio
    if had == "terms":
        run(A, lambda: A._put_setting("doc_reviews", json.dumps({"terms:*": "2026-10-02"})))
        run(A, lambda: A._put_setting("from_19", "1"))
        run(A, A._mark_terms_before_2)
        kept = run(A, lambda: A._setting_dict("review_marks")["terms:*"])
        assert (kept["on"], kept["by"]) == ("2026-10-02", "")
    else:
        run(A, lambda: A.approve_prices(1))
    assert reviewed(A) == (had == "terms") and run(A, lambda: A.prices_approved(1)) == (had == "prices")
    fields, form = approve_form(page(c, "/fees/1"), "/fees/1/approve")
    assert ("terms" in fields) == (had == "prices")
    assert ("Approve these prices as they are?" in form) == (had == "terms")
    c.post("/fees/1/approve", data=fields, environ_base=E)
    assert reviewed(A) and run(A, lambda: A.prices_approved(1))
    if had == "terms":
        assert run(A, lambda: A._reviews()["terms:*"]) == "2026-10-02"

def reworded(A, monkeypatch):

    real = A.C.build_terms
    monkeypatch.setattr(A.C, "build_terms", lambda *a, **k: [(h, t.replace("The session starts", "Your session starts")) for h, t in real(*a, **k)])
    run(A, lambda: A._note_terms(update=True))

def test_an_update_never_changes_approved_terms(studio, monkeypatch):
    A, c = studio
    fields, _f = approve_form(page(c, "/fees/1"), "/fees/1/approve")
    c.post("/fees/1/approve", data=fields, environ_base=E)
    was = page(c, "/fees/sheet").split("<h2>Terms</h2>", 1)[1]
    reworded(A, monkeypatch)
    assert reviewed(A) and "Your session starts" in json.dumps(run(A, A._terms_words))
    for url in ("/fees/sheet", "/fees/1", "/settings?tab=prices"):
        assert "The session starts" in page(c, url) and "Your session starts" not in page(c, url), url
    assert page(c, "/fees/sheet").split("<h2>Terms</h2>", 1)[1] == was

    c.post("/settings?tab=prices", data={"fees_posted": "1", "fee_amt_0": "310"}, environ_base=E)
    run(A, lambda: A._note_terms(update=True))
    assert reviewed(A) and "The session starts" in page(c, "/fees/sheet")

    run(A, lambda: A._save_rules(TRAVEL_FREE_MILES=40))
    run(A, A._note_terms)
    text = page(c, "/fees/sheet").split('<div class="page">', 1)[1]
    assert not reviewed(A) and "Your session starts" in text and "40 miles" in text and "SAMPLE" in text

def test_terms_edited_before_an_update_or_never_approved_follow_the_new_sample(studio, monkeypatch):
    A, c = studio
    fields, _f = approve_form(page(c, "/fees/1"), "/fees/1/approve")
    c.post("/fees/1/approve", data=fields, environ_base=E)
    run(A, lambda: A._save_rules(TRAVEL_FREE_MILES=40))
    c.post("/settings?tab=prices", data={}, environ_base=E)
    reworded(A, monkeypatch)
    assert not reviewed(A) and "Your session starts" in page(c, "/fees/sheet")
    run(A, lambda: A._put_setting("doc_reviews", "{}"))
    assert not reviewed(A) and "Your session starts" in page(c, "/fees/sheet")

def test_terms_approved_before_2_stay_as_they_stood_at_the_update(studio, monkeypatch):
    A, c = studio
    run(A, lambda: A._put_setting("doc_reviews", json.dumps({"terms:*": "2026-10-02"})))
    run(A, lambda: A._put_setting("from_19", "1"))
    run(A, A._mark_terms_before_2)
    reworded(A, monkeypatch)
    assert reviewed(A) and "The session starts" in page(c, "/fees/sheet") and "SAMPLE" not in page(c, "/fees/sheet").split('<div class="page">', 1)[1]

