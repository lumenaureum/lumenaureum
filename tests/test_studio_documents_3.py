import json

import pytest

from clockpin import freeze_clock
import pagemark
from helpers import as_printed
from helpers import client_export_data
from test_studio_documents import (E, _audit, _get, _new, _pdf_source, _pdf_text, _post, _rows, _run, _text,
                                   studio)

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):
    freeze_clock(monkeypatch)

def _zone(A, name):
    _run(A, "INSERT INTO settings (key, value) VALUES ('timezone', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
         (name,))
    A.apply_settings()

def _associate_signed_for_the_studio(c):
    did = _new(c, "associate", person="2")
    _post(c, f"/documents/{did}/save", person="2", signer_name="", signer_email="", work="2027 season", pay="300")
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    return did

def test_ctx_documents_work_with_only_an_app_context(studio):

    from flask import has_request_context
    A, c = studio
    add = _new(c, "addendum", sid="1")
    _post(c, f"/documents/{add}/save", hours="1")
    alone = _associate_signed_for_the_studio(c)
    with A.app.test_request_context():
        in_request = {d: A.DOCUMENTS_API.printable(d) for d in (1, 2, add, alone)}
        listed = A.DOCUMENTS_API.signable(1)
    ctx = A.PluginContext("anyplugin")
    with A.app.app_context():
        assert not has_request_context()
        api = ctx.documents
        assert {k["key"] for k in api.kinds()} >= {"agreement", "release", "addendum", "associate", "waiver", "quote"}
        assert api.signable(1) == listed
        assert [d["id"] for d in api.signable()] == [alone]
        one = api.document(add)
        assert one["href"] == f"/documents/{add}/document" and one["ready"]
        assert api.document(1)["href"] == "/session/1/agreement" and api.document(2)["href"] == "/doc/2/release"
        for did, want in in_request.items():
            got = api.printable(did)
            assert got["html"] == want["html"] and got["fingerprint"] == want["fingerprint"], did
        assert api.printable(99999) is None and api.document(99999) is None
        with pytest.raises(ValueError):
            api.mark_signed(add, "Signed in person", fingerprint="0" * 64)
        done = api.mark_signed(add, "Signed in person", fingerprint=in_request[add]["fingerprint"])
        assert done["status"] == "signed" and done["signed_source"] == "Signed in person"
        assert api.mark_signed(alone, "Signed in person")["status"] == "signed"
        assert api.mark_signed(1, "Signed in person")["status"] == "signed"
        assert not has_request_context()
    rows = {r["id"]: r for r in _rows(A, "SELECT id, status, signed_source FROM documents")}
    assert all(rows[d]["status"] == "signed" and rows[d]["signed_source"] == "Signed in person" for d in (add, alone, 1))
    log = _audit(A)
    assert "Marked the addendum to the agreement signed by Alex Morgan (Signed in person)" in log
    assert "Marked the second shooter agreement signed by Jordan Reyes (Signed in person)" in log
    assert "Marked the agreement signed by Alex Morgan (Signed in person)" in log
    assert _rows(A, "SELECT 1 FROM doc_snapshots WHERE kind='agreement' AND ref=1")

def test_kinds_give_each_kind_its_short_noun_for_a_sentence(studio):
    import studiodocs
    A, c = studio
    with A.app.app_context():
        got = {k["key"]: k for k in A.DOCUMENTS_API.kinds()}
    assert set(got) == set(studiodocs.KINDS)
    assert all(got[k]["short"] == studiodocs.KINDS[k].short and got[k]["short"] for k in got)
    assert got["addendum"]["short"] == "addendum" and got["associate"]["short"] == "associate agreement"
    assert got["waiver"]["short"] == "liability waiver" and got["quote"]["short"] == "quote acceptance"
    assert all(got[k]["short"] == got[k]["short"].lower() for k in got)

def test_the_studio_signature_is_kept_in_utc_and_shown_on_the_studio_clock(studio, monkeypatch):

    A, c = studio
    _zone(A, "Pacific/Kiritimati")
    assert A.today().isoformat() == "2026-06-18"
    did = _associate_signed_for_the_studio(c)
    at = _rows(A, "SELECT studio_signed FROM documents WHERE id=?", (did,))[0]["studio_signed"]
    assert at == "2026-06-17T16:00:00+00:00"
    assert "Signed by Avery Lane, Thu Jun 18 at 6:00 am" in _get(c, f"/documents/{did}")
    assert "June 18, 2026, 6:00 am" in _text(_get(c, f"/documents/{did}/document"))
    with A.app.test_request_context():
        assert A.DOCUMENTS_API.document(did)["studio"]["signed_at"] == at
    _post(c, f"/documents/{did}/sent")
    _post(c, f"/documents/{did}/signed", signed_on="2026-06-17")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "sent"
    _post(c, f"/documents/{did}/signed", signed_on="2026-06-18")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "signed"

    other = _associate_signed_for_the_studio(c)
    _zone(A, "America/New_York")
    assert "Signed by Avery Lane, Wed Jun 17 at 12:00 pm" in _get(c, f"/documents/{other}")
    assert "June 17, 2026, 12:00 pm" in _text(_get(c, f"/documents/{other}/document"))

def test_a_studio_signature_written_before_it_carried_its_zone_moves_to_utc_once(studio):

    A, c = studio
    _zone(A, "America/New_York")
    did = _associate_signed_for_the_studio(c)
    other = _associate_signed_for_the_studio(c)
    _run(A, "UPDATE documents SET studio_signed='2026-06-17 21:30:00' WHERE id=?", (did,))
    _run(A, "UPDATE documents SET studio_signed='not a time' WHERE id=?", (other,))
    kept = _rows(A, "SELECT studio_signed FROM documents WHERE id=1")[0]["studio_signed"]
    assert "Signed by Avery Lane, Wed Jun 17 at 9:30 pm" in _get(c, f"/documents/{did}")
    for _ in range(2):
        con = A.connect()
        try:
            A._schema_14_documents(con)
        finally:
            con.close()
        got = {r["id"]: r["studio_signed"] for r in _rows(A, "SELECT id, studio_signed FROM documents")}
        assert got[did] == "2026-06-18T01:30:00+00:00" and got[other] == "not a time" and got[1] == kept
    assert "Signed by Avery Lane, Wed Jun 17 at 9:30 pm" in _get(c, f"/documents/{did}")

def test_a_waiver_for_each_person_taking_part_a_parent_or_guardian_for_a_minor(studio, monkeypatch):
    A, c = studio
    page = _get(c, "/session/1/edit")
    assert "Liability waiver, for each person taking part" in page
    r = _post(c, "/documents/new", kind="waiver", sid="1")
    assert r.status_code == 302 and "#paperwork" in r.headers["Location"]
    rows = {r_["about_person"]: r_ for r_ in _rows(A, "SELECT * FROM documents WHERE kind='waiver' AND session_id=1")}
    assert set(rows) == {1, 3}
    assert "Added a liability waiver for Robin Morgan" in _audit(A)
    robin = rows[3]["id"]
    with A.app.test_request_context():
        assert A.sdoc_signers(A.sdoc(robin))[0]["name"] == "Alex Morgan"

    edit = _get(c, f"/documents/{robin}")
    assert "Tick or write at least one risk first." in edit and "Liability waiver for Robin Morgan" in edit
    assert "Some states limit what a liability waiver can cover" in edit and "Sign for the studio" not in edit
    assert "The session and its risks" in edit
    _post(c, f"/documents/{robin}/sent")
    assert _rows(A, "SELECT sent FROM documents WHERE id=?", (robin,))[0]["sent"] is None
    _post(c, f"/documents/{robin}/save", signer_name="", signer_email="", activity="a family session by the river",
          terrain="1", water="1", animals="", other_risks="Climbing the old stone wall for one photo",
          emergency="Pat Morgan, 555-0142")
    vals = json.loads(_rows(A, "SELECT fields FROM documents WHERE id=?", (robin,))[0]["fields"])
    assert vals == dict(activity="a family session by the river", terrain=True, water=True, heights=False, animals=False,
                        props=False, weather=False, other_risks="Climbing the old stone wall for one photo",
                        emergency="Pat Morgan, 555-0142")
    text = _text(_get(c, f"/documents/{robin}/document"))
    for words in ("Liability waiver", "Taking part Robin Morgan", "Where Riverside Park",
                  "Signed by Alex Morgan, parent or guardian", "Emergency contact Pat Morgan, 555-0142",
                  "taking part in the Family session on June 5, 2027 at Riverside Park", "A family session by the river.",
                  "- walking and standing on uneven, rocky, sandy, slippery, or steep ground", "- being in or near water",
                  "- Climbing the old stone wall for one photo", "Robin Morgan is healthy and fit enough to take part",
                  "is not responsible for the loss of, or damage to, phones, jewelry",
                  "In an emergency, the photographer may also call Pat Morgan, 555-0142.",
                  "If a court decides that part of this form does not hold, the rest still does", "Robin Morgan is under 18",
                  "I agree to this form for them", "SAMPLE wording"):
        assert words in text, words
    assert "being near animals" not in text
    html, pdf = _pdf_source(A, monkeypatch, c, f"/documents/{robin}/document.pdf")
    assert 'class="bar"' not in html and "<form" not in html.split('<div class="page">', 1)[1]
    pdf_text = _pdf_text(pdf)
    assert "Liability waiver" in pdf_text and "Riverside Park" in pdf_text and "SAMPLE wording" in pdf_text

    alex = rows[1]["id"]
    _post(c, f"/documents/{alex}/save", signer_name="", signer_email="", props="1")
    with A.app.test_request_context():
        text = _text(A.DOCUMENTS_API.printable(alex)["html"])
    assert "Alex Morgan is healthy and fit enough" in text and "Parent or guardian" not in text
    assert "Emergency contact" not in text and "In an emergency, the photographer may call for emergency help" not in text
    assert "If Alex Morgan is hurt, the photographer may call for emergency help." in text

    _post(c, f"/documents/{robin}/sent")
    _post(c, f"/documents/{robin}/signed")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (robin,))[0]["status"] == "signed"
    assert "Marked the liability waiver for Robin Morgan signed by Alex Morgan, on paper" in _audit(A)
    stage = _get(c, "/session/1/edit")
    assert f'id="doc-{robin}"' in stage and "Liability waiver - Robin Morgan" in stage

    r = _post(c, "/documents/new", kind="waiver", sid="1")
    assert len(_rows(A, "SELECT 1 FROM documents WHERE kind='waiver' AND session_id=1")) == 2

    _run(A, "INSERT INTO people (id, household_id, name, role) VALUES (8, 1, 'Lee Morgan', 'adult')")
    lee = _new(c, "waiver", sid="1", person="8")
    c.post("/person/8", data={"delete": "1"}, environ_base=E)
    assert not _rows(A, "SELECT 1 FROM documents WHERE id=?", (lee,))

    words = _get(c, "/settings/wording/waiver")
    assert "[RISKS]" in words and "Some states limit what a liability waiver can cover" in words
    _post(c, "/settings/review/waiver")
    assert "SAMPLE wording" not in _text(_get(c, f"/documents/{alex}/document"))

def test_a_waiver_is_kept_with_its_session_and_purged_with_its_client(studio):
    A, c = studio
    _post(c, "/documents/new", kind="waiver", sid="1", person="3")
    did = _rows(A, "SELECT id FROM documents WHERE kind='waiver'")[0]["id"]
    _post(c, f"/documents/{did}/save", signer_name="", signer_email="", heights="1")
    _post(c, f"/documents/{did}/signed")
    with A.app.test_request_context():
        assert "a signed liability waiver" in A.official_records(1)
    assert did in [d["id"] for d in client_export_data(c, 1, environ_base=E).get("documents", [])]
    c.post("/session/1/delete", environ_base=E)
    assert _rows(A, "SELECT archived FROM sessions WHERE id=1")[0]["archived"]
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "signed"
    c.post("/client/1/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert not _rows(A, "SELECT 1 FROM documents WHERE id=?", (did,))

@pytest.fixture
def quoted(studio):

    A, c = studio
    with A.app.test_request_context():
        sid = A.create_session(2, "portrait", stage="quoted", shoot_date="2027-08-01", subject_ids=(2,))
    _run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Portrait session', 300, 'fee')", (sid,))
    r = _post(c, f"/session/{sid}/quote/send", total="300.00")
    assert r.status_code == 302 and "/quote/" in r.headers["Location"], r.headers.get("Location")
    vid = _rows(A, "SELECT id FROM quote_versions WHERE session_id=? ORDER BY id DESC", (sid,))[0]["id"]
    return A, c, sid, vid

def _no(A, vid):
    with A.app.test_request_context():
        return A.quote_no(vid)

def test_the_client_signs_the_quote_exactly_as_it_was_sent_and_that_books_it(quoted, monkeypatch):
    A, c, sid, vid = quoted
    no = _no(A, vid)
    quote_html, _ = _pdf_source(A, monkeypatch, c, f"/quote/{vid}.pdf")
    assert "Acceptance" not in quote_html

    assert "Add an acceptance to sign" in _get(c, f"/quote/{vid}")
    assert f"Acceptance of quote {no}, for the client to sign" in _get(c, f"/session/{sid}/edit")
    did = _new(c, f"quote:{vid}", sid=str(sid))
    assert f"Added an acceptance of quote {no}" in _audit(A)
    assert json.loads(_rows(A, "SELECT fields FROM documents WHERE id=?", (did,))[0]["fields"]) == \
        dict(quote=vid, no=no, total=300.0)
    assert f'href="/documents/{did}"' in _get(c, f"/quote/{vid}") and "Add an acceptance to sign" not in _get(c, f"/quote/{vid}")
    assert f"Acceptance of quote {no}, for the client" not in _get(c, f"/session/{sid}/edit")
    r = _post(c, "/documents/new", kind=f"quote:{vid}", sid=str(sid))
    assert "/documents/" not in r.headers["Location"] and len(_rows(A, "SELECT 1 FROM documents WHERE kind='quote'")) == 1

    html, pdf = _pdf_source(A, monkeypatch, c, f"/documents/{did}/document.pdf")
    import re
    assert as_printed(re.sub(r"<h2>Acceptance</h2>.*?</div></div>", "", html, flags=re.S)) == as_printed(quote_html)
    text = _text(html)
    assert f"By signing, I accept quote {no} as it is written above: the session, the price, the payments, and the terms." in text
    assert "Jordan Reyes Date" in text and "$300.00" in text
    assert "By signing, I accept quote" in _pdf_text(pdf) and "Jordan Reyes" in _pdf_text(pdf)
    assert _pdf_source(A, monkeypatch, c, f"/quote/{vid}.pdf")[0] == quote_html
    window = _get(c, f"/documents/{did}/document")
    assert "Mark signed" in window and "Jordan Reyes" in window

    _run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Extra hour', 120, 'fee')", (sid,))
    assert f"The session&#39;s quote changed since quote {no}" in _get(c, f"/documents/{did}")
    _post(c, f"/documents/{did}/signed")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "needed"
    _run(A, "DELETE FROM lines WHERE label='Extra hour'")

    assert _rows(A, "SELECT done FROM tasks WHERE session_id=? AND title='Client said yes'", (sid,))[0]["done"] is None
    _post(c, f"/documents/{did}/signed")
    row = _rows(A, "SELECT status, signed, signed_source FROM documents WHERE id=?", (did,))[0]
    assert row == dict(status="signed", signed=A.today().isoformat(), signed_source="On paper")
    assert _rows(A, "SELECT done FROM tasks WHERE session_id=? AND title='Client said yes'", (sid,))[0]["done"] == \
        A.today().isoformat()
    assert _rows(A, "SELECT 1 FROM quote_marks WHERE vid=?", (vid,))
    assert _rows(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0]["stage"] == "booked"
    log = _audit(A)
    assert f"Marked the acceptance of quote {no} signed by Jordan Reyes, on paper; its total $300.00" in log
    with A.app.test_request_context():
        assert "a signed quote acceptance" in A.official_records(sid)

    signed = _text(_get(c, f"/documents/{did}/document"))
    assert "Signed copy received" in signed and f"quote {no}" in signed

def test_a_quote_acceptance_waits_when_a_newer_quote_replaced_it(quoted):
    A, c, sid, vid = quoted
    no = _no(A, vid)
    did = _new(c, f"quote:{vid}", sid=str(sid))
    _run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Extra hour', 120, 'fee')", (sid,))
    _post(c, f"/session/{sid}/quote/send", total="420.00")
    newer = _rows(A, "SELECT id FROM quote_versions WHERE session_id=? ORDER BY id DESC", (sid,))[0]["id"]
    assert newer != vid
    page = _get(c, f"/documents/{did}")
    assert f"Quote {no} was replaced by quote {_no(A, newer)}" in page
    _post(c, f"/documents/{did}/sent")
    assert _rows(A, "SELECT sent FROM documents WHERE id=?", (did,))[0]["sent"] is None
    with A.app.test_request_context():
        with pytest.raises(ValueError):
            A.DOCUMENTS_API.mark_signed(did, "Signed in person")
    assert f"Acceptance of quote {_no(A, newer)}, for the client to sign" in _get(c, f"/session/{sid}/edit")
    assert _rows(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0]["stage"] == "quoted"
    _post(c, f"/documents/{did}/delete")
    assert not _rows(A, "SELECT 1 FROM documents WHERE id=?", (did,))

    with A.app.test_request_context():
        other = A.create_session(2, "portrait", stage="inquiry", shoot_date="2027-09-01", subject_ids=(2,))
    r = _post(c, "/documents/new", kind="quote", sid=str(other))
    assert "/documents/" not in r.headers["Location"]
    assert not _rows(A, "SELECT 1 FROM documents WHERE session_id=? AND kind='quote'", (other,))

def test_ctx_documents_signs_the_new_kinds(quoted):

    A, c, sid, vid = quoted
    acc = _new(c, f"quote:{vid}", sid=str(sid))
    _post(c, "/documents/new", kind="waiver", sid=str(sid), person="2")
    waiver = _rows(A, "SELECT id FROM documents WHERE kind='waiver'")[0]["id"]
    _post(c, f"/documents/{waiver}/save", signer_name="", signer_email="", water="1")
    ctx = A.PluginContext("anyplugin")
    with A.app.app_context():
        api = ctx.documents
        kinds = {k["key"]: k for k in api.kinds()}
        assert (kinds["waiver"]["signs"], kinds["waiver"]["studio_signs"], kinds["waiver"]["session"]) == \
            ("subject", False, "required")
        assert (kinds["quote"]["signs"], kinds["quote"]["studio_signs"], kinds["quote"]["short"]) == \
            ("client", False, "quote acceptance")
        assert kinds["waiver"]["short"] == "liability waiver"
        listed = {d["kind"]: d for d in api.signable(sid)}
        assert listed["quote"]["id"] == acc and listed["quote"]["ready"] and listed["waiver"]["ready"]
        assert listed["quote"]["signers"][0]["name"] == "Jordan Reyes" and listed["quote"]["title"].startswith("Acceptance of quote")
        for did in (acc, waiver):
            p = api.printable(did)
            assert p["fingerprint"] == pagemark.says(p["html"]), did
            assert api.mark_signed(did, "Signed in person", fingerprint=p["fingerprint"])["status"] == "signed"
    assert _rows(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0]["stage"] == "booked"
    assert any(a.startswith("Marked the acceptance of quote") and a.endswith("(Signed in person); its total $300.00")
               for a in _audit(A))

