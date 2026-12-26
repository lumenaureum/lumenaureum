import pytest

from test_studio_documents import E, _audit, _get, _new, _post, _rows, _run, calm_day, studio
from test_studio_documents_3 import _no, quoted

def _replacing_with_a_new_quote(A, c, sid, vid):

    _post(c, f"/session/{sid}/quick", act="book")
    assert _rows(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0]["stage"] == "booked"
    _post(c, f"/session/{sid}/quote/replace")
    with A.app.test_request_context():
        assert A.replacing(sid)
    _post(c, f"/session/{sid}/money", what="line", label="Extra hour", amount="200")
    _post(c, f"/session/{sid}/quote/send", total="500.00")
    new = _rows(A, "SELECT id FROM quote_versions WHERE session_id=? ORDER BY id DESC", (sid,))[0]["id"]
    assert new != vid
    return new

def _booked_like_book_it(A, sid, new):
    rp = _rows(A, "SELECT new_vid, booked_at FROM quote_replacements WHERE session_id=?", (sid,))
    assert len(rp) == 1 and rp[0]["new_vid"] == new and rp[0]["booked_at"]
    with A.app.test_request_context():
        assert not A.replacing(sid)
        t = A.totals(sid)
        assert t["quoted"] == pytest.approx(500)
        want = A.deposit_required(sid, 500)
    assert _rows(A, "SELECT deposit_booked FROM sessions WHERE id=?", (sid,))[0]["deposit_booked"] == pytest.approx(want)
    assert _rows(A, "SELECT 1 FROM quote_marks WHERE vid=?", (new,))
    assert any(a.startswith(f"Booked the new quote {_no(A, new)} ($500.00)") for a in _audit(A))

def test_signing_the_acceptance_of_the_new_quote_books_it_as_book_it_does(quoted):
    A, c, sid, vid = quoted
    new = _replacing_with_a_new_quote(A, c, sid, vid)
    did = _new(c, f"quote:{new}", sid=str(sid))
    _post(c, f"/documents/{did}/signed")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "signed"
    _booked_like_book_it(A, sid, new)
    assert "New quote waiting for their OK" not in _get(c, f"/c/2?s={sid}")

def test_a_plugin_marking_the_new_quotes_acceptance_signed_books_it_too(quoted):
    A, c, sid, vid = quoted
    new = _replacing_with_a_new_quote(A, c, sid, vid)
    did = _new(c, f"quote:{new}", sid=str(sid))
    ctx = A.PluginContext("anyplugin")
    with A.app.app_context():
        assert ctx.documents.mark_signed(did, "Signed in person")["status"] == "signed"
    _booked_like_book_it(A, sid, new)

def test_the_canceled_quotes_acceptance_waits_while_it_is_replaced(quoted):
    A, c, sid, vid = quoted
    _post(c, f"/session/{sid}/quick", act="book")
    old = _new(c, f"quote:{vid}", sid=str(sid))
    _post(c, f"/session/{sid}/quote/replace")
    assert f"Quote {_no(A, vid)} was canceled to replace it" in _get(c, f"/documents/{old}")
    _post(c, f"/documents/{old}/signed")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (old,))[0]["status"] == "needed"
    with A.app.test_request_context():
        assert A.replacing(sid)

def _associate_signed_and_sent(A, c):
    did = _new(c, "associate", sid="1", person="2")
    _post(c, f"/documents/{did}/save", person="2", signer_name="", signer_email="", work="", pay="300")
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{did}/sent")
    assert _rows(A, "SELECT studio_signed, sent FROM documents WHERE id=?", (did,))[0]["sent"]
    assert "Signed for the studio by Avery Lane" in _get(c, f"/documents/{did}/document")
    _run(A, "UPDATE sessions SET stops='Lakeside Pavilion' WHERE id=1")
    return did

def _pages(A, monkeypatch, c, did):
    from test_studio_documents import _pdf_source, _text
    window = _text(_get(c, f"/documents/{did}/document"))
    assert "Lakeside Pavilion" in window and "Signed for the studio" not in window
    page = _get(c, f"/documents/{did}")
    assert "It has changed since you signed it. Sign it again, then send it again." in page
    html, _ = _pdf_source(A, monkeypatch, c, f"/documents/{did}/document.pdf")
    assert "Lakeside Pavilion" in html and "Signed for the studio" not in html

def test_viewing_a_document_that_reads_differently_changes_nothing(studio, monkeypatch):
    A, c = studio
    did = _associate_signed_and_sent(A, c)
    before, log = _rows(A, "SELECT * FROM documents WHERE id=?", (did,)), _audit(A)
    _pages(A, monkeypatch, c, did)
    assert _rows(A, "SELECT * FROM documents WHERE id=?", (did,)) == before and _audit(A) == log

    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    r = _rows(A, "SELECT studio_signed, sent, status FROM documents WHERE id=?", (did,))[0]
    assert r["studio_signed"] and r["sent"] is None and r["status"] == "needed"
    assert any("reads differently now than when the studio signed it" in a for a in _audit(A)[len(log):])

def test_an_archived_sessions_document_that_reads_differently_never_changes(studio, monkeypatch):
    A, c = studio
    did = _associate_signed_and_sent(A, c)
    _run(A, "UPDATE sessions SET archived='2026-06-01' WHERE id=1")
    before, log = _rows(A, "SELECT * FROM documents WHERE id=?", (did,)), _audit(A)
    _pages(A, monkeypatch, c, did)
    with A.app.app_context():
        A.PluginContext("anyplugin").documents.signable(1)
    with A.app.test_request_context():
        assert A.sdoc_settle(did)
    assert _rows(A, "SELECT * FROM documents WHERE id=?", (did,)) == before and _audit(A) == log

def test_a_signed_acceptance_keeps_the_price_list_name_it_was_signed_with(quoted, monkeypatch):
    import json
    from test_studio_documents import _pdf_source
    A, c, sid, vid = quoted
    did = _new(c, f"quote:{vid}", sid=str(sid))
    _post(c, f"/documents/{did}/signed")
    signed_html, _ = _pdf_source(A, monkeypatch, c, f"/documents/{did}/document.pdf")
    assert "sample prices" in signed_html and "SAMPLE prices, not yet approved" in signed_html
    with A.app.test_request_context():
        printed = A.printable_document(did)["fingerprint"]
    with A.app.test_request_context():
        sched = _rows(A, "SELECT schedule_id FROM quote_versions WHERE id=?", (vid,))[0]["schedule_id"]
        A.approve_prices(sched)
        A.db().commit()
        now_ = A.sched_name(sched)
    assert now_.startswith("Prices as of")
    assert now_ in _pdf_source(A, monkeypatch, c, f"/quote/{vid}.pdf")[0]
    assert _pdf_source(A, monkeypatch, c, f"/documents/{did}/document.pdf")[0] == signed_html
    with A.app.test_request_context():
        assert A.printable_document(did)["fingerprint"] == printed

    copy_ = json.loads(_rows(A, "SELECT signed_copy FROM documents WHERE id=?", (did,))[0]["signed_copy"])
    copy_["quote"].pop("price_list"), copy_["quote"].pop("prices_sample")
    _run(A, "UPDATE documents SET signed_copy=? WHERE id=?", (json.dumps(copy_), did))
    old_ = _pdf_source(A, monkeypatch, c, f"/documents/{did}/document.pdf")[0]
    assert now_ in old_ and "SAMPLE prices" not in old_

def _logo(A, data):
    import base64
    b64 = base64.b64encode(data).decode()
    _run(A, "INSERT INTO settings (key, value) VALUES ('logo_png', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
         (b64,))
    return f"data:image/png;base64,{b64}"

def test_a_signed_document_keeps_the_logo_it_was_signed_with(studio):
    A, c = studio
    first = _logo(A, b"first logo")
    did = _new(c, "associate", sid="1", person="2")
    _post(c, f"/documents/{did}/save", person="2", signer_name="", signer_email="", work="", pay="300")
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{did}/signed")
    other = _new(c, "consent", sid="1", person="1")
    _post(c, f"/documents/{other}/save", website="1")
    _post(c, f"/documents/{other}/signed")
    with A.app.app_context():
        A.PluginContext("anyplugin").documents.mark_signed(1, "Signed in person")
    with A.app.test_request_context():
        before = {d: A.printable_document(d)["html"] for d in (did, other, 1)}
    assert all(first in h for h in before.values())
    window = _get(c, f"/documents/{did}/document")

    assert len(_rows(A, "SELECT 1 FROM settings WHERE key LIKE 'signed\\_logo\\_%' ESCAPE '\\'")) == 1
    second = _logo(A, b"second logo")
    with A.app.test_request_context():
        assert {d: A.printable_document(d)["html"] for d in (did, other, 1)} == before
    assert _get(c, f"/documents/{did}/document") == window and first in _get(c, "/session/1/agreement")
    draft = _new(c, "vendor", sid="1", person="2")
    assert second in _get(c, f"/documents/{draft}/document")

    import json
    copy_ = json.loads(_rows(A, "SELECT signed_copy FROM documents WHERE id=?", (did,))[0]["signed_copy"])
    copy_.pop("signed_logo")
    _run(A, "UPDATE documents SET signed_copy=? WHERE id=?", (json.dumps(copy_), did))
    assert second in _get(c, f"/documents/{did}/document")

    _run(A, "DELETE FROM settings WHERE key='logo_png'")
    none_ = _new(c, "associate", sid="1", person="2")
    _post(c, f"/documents/{none_}/save", person="2", signer_name="", signer_email="", work="", pay="300")
    _post(c, f"/documents/{none_}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{none_}/signed")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (none_,))[0]["status"] == "signed"
    _logo(A, b"third logo")
    assert 'class="doclogo"' not in _get(c, f"/documents/{none_}/document")

