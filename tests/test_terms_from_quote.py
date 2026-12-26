import html
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, make_studio, new_session, one, run

BOTH = "This changes future quotes. To change this one, edit its Delivery line, then press Prepare updated quote."
ONLY = "This changes future quotes. To change this one, press Prepare updated quote."

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def set_type(A, **policy):
    def f():
        types = json.loads(json.dumps(A.C.TYPES))
        next(t for t in types if t["key"] == "family").setdefault("policy", {}).update(policy)
        A._save_rules(TYPES=types)
    run(A, f)

def quote(A, c, **cols):
    sid = new_session(A, **cols)
    c.post(f"/session/{sid}/quote/fee", data={"fee_key": "family", "qty": "1"}, environ_base=E)
    c.post(f"/session/{sid}/quote/send", data={"total": "%.2f" % run(A, lambda: A.totals(sid)["quoted"])}, environ_base=E)
    return sid, one(A, "SELECT MAX(id) FROM quote_versions")[0]

def edit_link(c, url):
    page = c.get(url, environ_base=E).get_data(as_text=True)
    return html.unescape(re.search(r'href="([^"]+)"[^>]*>Edit and review this wording', page).group(1))

def approve(c, walk=False):
    r = c.post("/settings/type/family/walk/approve", environ_base=E) if walk else c.post(
        "/settings/review/terms", data={"type": "family", "back": "/settings/type/family#terms"}, environ_base=E)
    page = c.get(r.location.split("#")[0], environ_base=E).get_data(as_text=True)
    m = re.search(r'id="terms-note">(.*?) <a', page, re.S)
    return html.unescape(m.group(1)) if m else ""

def test_the_delivery_line_is_named_when_the_sessions_own_way_differs(studio):
    A, c = studio
    sid, vid = quote(A, c, delivery_method="usb")
    c.get(edit_link(c, f"/quote/{vid}"), environ_base=E)
    assert approve(c, walk=True) == BOTH
    assert "terms-note" not in c.get("/settings/type/family", environ_base=E).get_data(as_text=True)

    page = c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)
    assert "Delivery" in page and 'aria-label="Change how the files are delivered"' in page
    c.post(f"/session/{sid}/files-go", data={"delivery_method": "link"}, environ_base=E)
    assert ">Prepare updated quote</button>" in c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)

def test_other_words_only_need_the_updated_quote(studio):
    A, c = studio
    sid, vid = quote(A, c)
    c.get(edit_link(c, f"/quote/{vid}"), environ_base=E)
    set_type(A, notice_hours=72)
    assert approve(c) == ONLY
    assert ">Prepare updated quote</button>" in c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)

def test_nothing_is_said_when_the_quote_has_the_same_words_or_none_was_open(studio):
    A, c = studio
    _sid, vid = quote(A, c)
    c.get(edit_link(c, f"/quote/{vid}"), environ_base=E)
    assert approve(c) == ""
    set_type(A, notice_hours=72)
    assert approve(c) == ""

def test_a_booked_quote_is_never_called_changeable(studio):
    A, c = studio
    sid, vid = quote(A, c, delivery_method="usb")
    c.get(edit_link(c, f"/quote/{vid}"), environ_base=E)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    assert approve(c) == ""

