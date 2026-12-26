import html
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, one, run, sql
from test_305_journeys import quoted

@pytest.fixture
def studio(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    c.post("/setup/shoot", data={"preset_families": "1", "preset_realestate": "1"}, environ_base=E)
    return A, c

def text(c, path):
    r = c.get(path, environ_base=E, follow_redirects=True)
    assert r.status_code == 200, path
    return " ".join(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", html.unescape(r.get_data(as_text=True)))).split())

def inquiry(A, c, type_="family", **ways):
    c.post("/inquiry", data=dict(household_id="1", type=type_, once=os.urandom(4).hex(), shoot_date=day(30), deliver_shown="1", **ways),
           environ_base=E)
    return one(A, "SELECT MAX(id) FROM sessions")[0]

def seal(c, sid):
    r = c.post(f"/session/{sid}/sealed-file", data={"sure": "1"}, environ_base=E)
    with c.session_transaction() as s:
        return r, s.get("notice") or ""

def client_page(c, sid):
    return text(c, f"/c/1?s={sid}")

WAYS = {"usb": dict(delivery_method="usb", deliver_gallery="1"), "sd": dict(delivery_method="sd", deliver_gallery="1"),
        "link": dict(deliver_gallery="1"), "usb only": dict(delivery_method="usb")}

def handed_out(A, c, sid):

    did = one(A, "SELECT id FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0]
    a_, p_ = run(A, lambda: (str(A.agreement_view(sid)["custom"]), A.printable_document(did)["html"]))
    vid = one(A, "SELECT MAX(id) FROM quote_versions WHERE session_id=?", (sid,))[0]
    quote = json.dumps(run(A, lambda: A.quote_terms(A.session_full(sid), A.totals(sid)))) if not vid else \
        one(A, "SELECT data FROM quote_versions WHERE id=?", (vid,))[0]
    out = dict(agreement=a_, shared=re.sub(r"(?s)<style.*?</style>", "", p_), sheet=text(c, f"/session/{sid}/details"), quote=quote)
    return {k: html.unescape(v).lower() for k, v in out.items()}

@pytest.mark.parametrize("type_", ["family", "realestate"])
@pytest.mark.parametrize("ways", WAYS)
def test_w1_nothing_a_sealed_file_session_hands_out_promises_a_gallery(studio, ways, type_):
    A, c = studio
    sid = inquiry(A, c, type_, **WAYS[ways])
    before = " ".join(handed_out(A, c, sid).values())
    assert ("gallery" in before or "the link stays open" in before) or (ways, type_) == ("usb only", "realestate")
    assert "Sealed file delivery is set." in seal(c, sid)[1]
    for what, said in handed_out(A, c, sid).items():
        assert "gallery" not in said and "the link stays open" not in said, what
    page = client_page(c, sid)
    assert "and a download gallery" not in page and "The download gallery stays either way" not in page
    sql(A, "UPDATE sessions SET stage='shot', shoot_date=? WHERE id=?", (day(-1), sid))
    todo = json.dumps(run(A, lambda: A.workflow(sid)), default=str)
    assert "allery" not in todo and "QR letter" not in todo

def test_w1_an_invoice_and_a_quote_in_figures_say_nothing_of_one(studio):
    A, c = studio
    sid = inquiry(A, c, **WAYS["usb"])
    seal(c, sid)
    quoted(A, c, sid)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    c.post(f"/session/{sid}/invoice/issue", data={"sample_ok": "1"}, environ_base=E)
    assert "gallery" not in text(c, f"/session/{sid}/invoice").lower()
    vid = one(A, "SELECT MAX(id) FROM quote_versions WHERE session_id=?", (sid,))[0]
    assert "gallery" not in json.dumps(json.loads(one(A, "SELECT data FROM quote_versions WHERE id=?", (vid,))[0])["terms"]).lower()

def test_w1_what_was_sent_or_signed_before_the_switch_stays_and_the_owner_is_told(studio):
    A, c = studio
    sid = inquiry(A, c, **WAYS["usb"])
    quoted(A, c, sid)
    sent = one(A, "SELECT data FROM quote_versions WHERE session_id=?", (sid,))[0]
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    did = one(A, "SELECT id FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0]
    c.post(f"/doc/{did}", data={"cycle": "1", "from": "needed"}, environ_base=E)
    c.post(f"/doc/{did}", data={"cycle": "1", "from": "sent"}, environ_base=E)
    assert one(A, "SELECT status FROM documents WHERE id=?", (did,))[0] == "signed"
    signed = text(c, f"/session/{sid}/agreement")
    assert "with an online gallery" in signed
    _r, said = seal(c, sid)
    assert said.startswith("Sealed file delivery is set.")
    assert ("The signed agreement says you deliver the photos as full-resolution digital files on a USB drive, with an online gallery. "
            "Tell the client, or have it signed again.") in said
    assert text(c, f"/session/{sid}/agreement") == signed
    assert one(A, "SELECT data FROM quote_versions WHERE session_id=?", (sid,))[0] == sent
    page = client_page(c, sid)
    assert "The signed agreement says you deliver the photos" in page and "The quote you sent says:" in page

def test_w1_an_agreement_sent_and_not_signed_is_to_be_sent_again(studio):
    A, c = studio
    sid = inquiry(A, c, **WAYS["usb"])
    c.get(f"/session/{sid}/agreement", environ_base=E)
    run(A, lambda: (A.keep_deposit_said(sid), A.x("UPDATE documents SET status='sent', sent=? WHERE session_id=? AND kind='agreement'", (day(0), sid)),
                    A.keep_agreement_sent(sid)))
    assert "has changed since" not in client_page(c, sid)
    seal(c, sid)
    page = client_page(c, sid)
    assert "has changed since: how the files are delivered" in page and "Send it again" in page

def test_w1_another_session_of_the_client_keeps_its_gallery(studio):
    A, c = studio
    sealed, other = inquiry(A, c, **WAYS["usb"]), inquiry(A, c, **WAYS["usb"])
    was = text(c, f"/session/{other}/agreement")
    seal(c, sealed)
    assert text(c, f"/session/{other}/agreement") == was and "with an online gallery" in was

