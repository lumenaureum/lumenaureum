import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, make_studio, one, run, set_stage, sql
from test_terms_from_quote import quote, set_type

SAYS = "This quote still has terms you never approved. To use your approved terms, press Prepare updated quote."

@pytest.fixture
def studio(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    run(A, lambda: A.approve_prices(1))
    return A, c

def approve(c, **kw):
    c.post("/settings/review/terms", data={"type": "family", **kw}, environ_base=E)

def printed(A, c, vid, monkeypatch=None):

    page = c.get(f"/quote/{vid}", environ_base=E).get_data(as_text=True).split('<div class="page">', 1)[1]
    with A.app.test_request_context():
        A.db()
        v = A.quote_version(vid)
        pdf = A.render_template("quote_doc.html", v=v, pdf=True, send=None).split('<div class="page">', 1)[1]
    assert ("SAMPLE" in page) == ("SAMPLE" in pdf)
    assert SAYS not in pdf
    return "SAMPLE" in page, SAYS in page

def test_a_quote_with_the_words_approved_prints_clean(studio):
    A, c = studio
    _sid, vid = quote(A, c)
    assert printed(A, c, vid) == (True, False)
    approve(c)
    assert printed(A, c, vid) == (False, False)
    set_type(A, notice_hours=72)
    assert printed(A, c, vid) == (False, False)

def test_older_words_stay_sample_until_prepared_again(studio):
    A, c = studio
    sid, vid = quote(A, c)
    set_type(A, notice_hours=72)
    approve(c)
    assert printed(A, c, vid) == (True, True)
    assert ">Prepare updated quote</button>" in c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)
    c.post(f"/session/{sid}/quote/send", data={"total": "300"}, environ_base=E)
    new = one(A, "SELECT MAX(id) FROM quote_versions")[0]
    assert new != vid and printed(A, c, new) == (False, False)
    assert printed(A, c, vid) == (True, False)

def test_booked_with_older_words_it_stays_sample_and_names_no_button(studio):
    A, c = studio
    sid, vid = quote(A, c)
    set_type(A, notice_hours=72)
    approve(c)
    set_stage(A, sid, "booked")
    assert printed(A, c, vid) == (True, False)

def test_words_put_back_to_the_quotes_own_count_again(studio):
    A, c = studio
    _sid, vid = quote(A, c)
    was = run(A, lambda: A.C.POLICY["family"]["notice_hours"])
    set_type(A, notice_hours=72)
    approve(c)
    set_type(A, notice_hours=was)
    assert printed(A, c, vid) == (False, False)

def test_words_approved_in_an_earlier_version_stay_clean(studio):
    A, c = studio
    _sid, vid = quote(A, c)
    approve(c)
    approve(c, revert="1")
    assert printed(A, c, vid) == (False, False)
    set_type(A, notice_hours=72)
    approve(c)
    assert printed(A, c, vid) == (False, False)

@pytest.mark.parametrize("how", ["booked", "signed", "replaced"])
def test_a_quote_no_longer_open_does_not_change(studio, how):

    A, c = studio
    sid, vid = quote(A, c)
    if how == "booked":
        set_stage(A, sid, "booked")
    elif how == "signed":
        sql(A, "INSERT INTO documents (session_id, kind, status, signed, fields) VALUES (?, 'quote', 'signed', '2026-06-17', ?)",
            (sid, '{"quote": "%d"}' % vid))
    else:
        c.post(f"/session/{sid}/quote/fee", data={"fee_key": "extra_person", "qty": "1"}, environ_base=E)
        c.post(f"/session/{sid}/quote/send", data={"total": "325"}, environ_base=E)
        assert one(A, "SELECT MAX(id) FROM quote_versions")[0] != vid
    data = one(A, "SELECT data FROM quote_versions WHERE id=?", (vid,))[0]
    set_type(A, notice_hours=72)
    approve(c)
    assert printed(A, c, vid) == (True, False)
    assert one(A, "SELECT data FROM quote_versions WHERE id=?", (vid,))[0] == data

def test_booked_with_the_very_words_approved_later_it_keeps_its_mark_and_booked_clean_it_stays_clean(studio):
    A, c = studio
    sid, vid = quote(A, c)
    set_stage(A, sid, "booked")
    approve(c)
    assert printed(A, c, vid) == (True, False)
    sid2, vid2 = quote(A, c)
    set_stage(A, sid2, "booked")
    assert printed(A, c, vid2) == (False, False)
    approve(c, revert="1")
    assert printed(A, c, vid2) == (False, False) and printed(A, c, vid) == (True, False)

def test_its_acceptance_says_the_same(studio):
    A, c = studio
    sid, vid = quote(A, c)
    r = c.post("/documents/new", data=dict(kind=f"quote:{vid}", sid=str(sid)), environ_base=E)
    did = int(r.headers["Location"].rsplit("/", 1)[1])
    set_type(A, notice_hours=72)
    approve(c)
    with A.app.test_request_context():
        A.db()
        got = A.DOCUMENTS_API.printable(did)
        assert got["sample"] and SAYS not in got["html"]
        assert not got["reviewed"] and got["wording"] is None

