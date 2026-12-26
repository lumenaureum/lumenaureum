import json

import pytest

import pagemark
from test_studio_documents import (E, _audit, _get, _new, _pdf_source, _post, _rows, _run, _text,
                                   calm_day, studio)

def _api(A):
    return A.PluginContext("anyplugin").documents

def _call(A, name, *a):
    with A.app.app_context():
        return getattr(_api(A), name)(*a)

def _associate(c, sign=True):
    did = _new(c, "associate", person="2")
    _post(c, f"/documents/{did}/save", person="2", signer_name="", signer_email="", work="2027 season", pay="300")
    if sign:
        _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    return did

def test_the_printable_page_leaves_out_the_hidden_review_link_and_says_it_is_sample(studio, monkeypatch):
    A, c = studio
    add = _new(c, "addendum", sid="1")
    _post(c, f"/documents/{add}/save", hours="1")
    custom = _new(c, "custom", sid="1")
    _post(c, f"/documents/{custom}/save", title="Album approval", signs="client")
    _post(c, f"/documents/{custom}/wording", text="# Approval\n[SIGNER] approves the album.")
    for did in (1, 2, add, custom):
        p = _call(A, "printable", did)
        assert p["sample"] is True, did
        assert "SAMPLE wording" in p["html"] and "Edit and review" not in p["html"], did
        assert p["fingerprint"] == pagemark.says(p["html"])

    for url in ("/session/1/agreement.pdf", "/doc/2/release.pdf", f"/documents/{add}/document.pdf"):
        assert "Edit and review this" in _pdf_source(A, monkeypatch, c, url)[0], url

    for doc in ("agreement", "release", "addendum"):
        _post(c, f"/settings/review/{doc}", type="family" if doc != "addendum" else "")
    _post(c, f"/documents/{custom}/review")
    for did in (1, 2, add, custom):
        p = _call(A, "printable", did)
        assert p["sample"] is False and "SAMPLE wording" not in p["html"], did

def test_a_quote_acceptance_prints_sample_until_its_terms_are_reviewed(studio):
    A, c = studio
    with A.app.test_request_context():
        sid = A.create_session(2, "portrait", stage="quoted", shoot_date="2027-08-01", subject_ids=(2,))
    _run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Portrait session', 300, 'fee')", (sid,))
    _post(c, f"/session/{sid}/quote/send", total="300.00")
    vid = _rows(A, "SELECT id FROM quote_versions WHERE session_id=? ORDER BY id DESC", (sid,))[0]["id"]
    acc = _new(c, f"quote:{vid}", sid=str(sid))
    p = _call(A, "printable", acc)
    assert p["sample"] and not p["reviewed"] and p["wording"] == dict(doc="terms", type="portrait")
    assert "SAMPLE wording" in p["html"] and "Edit and review" not in p["html"]
    done = _call(A, "approve_wording", acc)
    assert done["reviewed"] and done["id"] == acc
    with A.app.test_request_context():
        assert A.doc_reviewed("terms", "portrait")
    p = _call(A, "printable", acc)
    assert not p["sample"] and "SAMPLE wording" not in p["html"]
    assert any(a.startswith("Reviewed the terms wording for") for a in _audit(A))

def test_each_document_gives_its_review_state_and_approves_its_wording_as_its_own_page_does(studio):
    A, c = studio
    add = _new(c, "addendum", sid="1")
    _post(c, f"/documents/{add}/save", hours="1")
    other = _new(c, "addendum", sid="1")
    listed = {d["id"]: d for d in _call(A, "signable", 1)}
    assert (listed[1]["reviewed"], listed[1]["wording"]) == (False, dict(doc="agreement", type=None))
    assert (listed[2]["reviewed"], listed[2]["wording"]) == (False, dict(doc="release", type=None))
    assert (listed[add]["reviewed"], listed[add]["wording"]) == (False, dict(doc="addendum", type=None))

    got = _call(A, "approve_wording", 1)
    assert got["reviewed"] and got["kind"] == "agreement"
    with A.app.test_request_context():
        assert A.doc_reviewed("agreement", "family") and A.doc_reviewed("agreement")
        assert A.setting("agreement_text").strip()
    assert any(a.startswith("Reviewed the agreement wording") for a in _audit(A))
    n = len(_audit(A))
    assert _call(A, "approve_wording", 1)["reviewed"] and len(_audit(A)) == n

    _call(A, "approve_wording", add)
    assert _call(A, "document", other)["reviewed"] and "Reviewed the addendum wording" in _audit(A)

    _post(c, "/settings/wording/release?type=family", text="# Release\nOur own family release words, [PERSON].")
    d = _call(A, "document", 2)
    assert (d["reviewed"], d["wording"]) == (False, dict(doc="release", type="family"))
    _call(A, "approve_wording", 2)
    with A.app.test_request_context():
        assert A.doc_reviewed("release", "family") and not A.doc_reviewed("release")

    custom = _new(c, "custom", sid="1")
    _post(c, f"/documents/{custom}/save", title="Album approval", signs="client")
    d = _call(A, "document", custom)
    assert (d["reviewed"], d["wording"]) == (False, dict(doc="custom", type=None))
    assert _call(A, "approve_wording", custom)["reviewed"]
    assert "Reviewed the wording of the Album approval" in _audit(A)

    _post(c, f"/documents/{add}/signed")
    d = _call(A, "document", add)
    assert d["status"] == "signed" and d["reviewed"] and d["wording"] is None
    with pytest.raises(ValueError, match="signed"):
        _call(A, "approve_wording", add)
    with pytest.raises(ValueError, match="no such document"):
        _call(A, "approve_wording", 99999)

    waiver = _new(c, "waiver", sid="1", person="1")
    _post(c, f"/documents/{waiver}/save", signer_name="", signer_email="", water="1")
    _post(c, f"/documents/{waiver}/signed")
    _post(c, "/settings/review/waiver")
    d = _call(A, "printable", waiver)
    assert d["status"] == "signed" and not d["reviewed"] and d["sample"] and d["wording"] is None

def test_a_document_about_one_person_says_who_and_whether_a_minor_on_the_session_day(studio):
    A, c = studio
    consent = _new(c, "consent", sid="1", person="1")
    waiver = _new(c, "waiver", sid="1", person="3")
    add = _new(c, "addendum", sid="1")
    listed = {d["id"]: d for d in _call(A, "signable", 1)}
    assert listed[2]["about"] == dict(person_id=3, name="Robin Morgan", minor=True)
    assert listed[consent]["about"] == dict(person_id=1, name="Alex Morgan", minor=False)
    assert listed[waiver]["about"] == dict(person_id=3, name="Robin Morgan", minor=True)
    assert listed[1]["about"] is None and listed[add]["about"] is None

    _run(A, "UPDATE people SET birth_date='2009-06-01', is_minor=1 WHERE id=3")
    with A.app.test_request_context():
        assert A.minor_on(A.q("SELECT * FROM people WHERE id=3", one=True), None)
    assert _call(A, "document", waiver)["about"]["minor"] is False
    assert _call(A, "document", 2)["about"]["minor"] is False

    _run(A, "INSERT INTO documents (id, session_id, kind, covers, covers_kind) VALUES (40, 1, 'release', 'Sam  Lee', 'minor')")
    _run(A, "INSERT INTO documents (id, session_id, kind, covers, covers_kind) VALUES (41, 1, 'release', 'The old mill', 'property')")
    assert _call(A, "document", 40)["about"] == dict(person_id=None, name="Sam Lee", minor=True)
    p = _call(A, "document", 41)
    assert p["about"] == dict(person_id=None, name="The old mill", minor=False)
    assert p["short"] == "property release" and p["title"] == "Property release"

def test_a_waiting_document_gives_a_code_for_why(studio):
    A, c = studio
    assoc = _associate(c, sign=False)
    waiver = _new(c, "waiver", sid="1", person="1")
    custom = _new(c, "custom")
    _post(c, f"/documents/{custom}/save", title="Studio rental terms", person="2", signer_name="", signer_email="")
    _post(c, f"/documents/{custom}/wording", text="# Rental\n[SIGNER] rents the studio for [PRICE].")
    blank = _new(c, "vendor", person="2")
    got = {did: _call(A, "document", did) for did in (1, assoc, waiver, custom, blank)}
    assert got[1]["waiting_code"] is None and got[1]["waiting"] == ""
    assert got[assoc]["waiting_code"] == "studio_first" and "for the studio first" in got[assoc]["waiting"]
    assert got[waiver]["waiting_code"] == "incomplete" and got[waiver]["waiting"] == "Tick or write at least one risk first."
    assert got[custom]["waiting_code"] == "unfilled_field" and "[PRICE]" in got[custom]["waiting"]
    assert got[blank]["waiting_code"] == "incomplete"
    _post(c, f"/documents/{assoc}/studio-sign", studio_name="Avery Lane")
    d = _call(A, "document", assoc)
    assert d["waiting_code"] is None and d["ready"]
    p = _call(A, "printable", custom)
    assert p["html"] is None and p["waiting_code"] == "unfilled_field"

    for did in (1, 2, assoc, waiver, custom, blank):
        d = _call(A, "document", did)
        assert (d["waiting_code"] is None) == (d["waiting"] == ""), did
        assert d["waiting_code"] is None or d["waiting_code"] in A.WAITING_CODES

def test_a_quote_acceptance_replaced_by_a_newer_quote_says_replaced(studio):
    A, c = studio
    with A.app.test_request_context():
        sid = A.create_session(2, "portrait", stage="quoted", shoot_date="2027-08-01", subject_ids=(2,))
    _run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Portrait session', 300, 'fee')", (sid,))
    _post(c, f"/session/{sid}/quote/send", total="300.00")
    vid = _rows(A, "SELECT id FROM quote_versions WHERE session_id=? ORDER BY id DESC", (sid,))[0]["id"]
    acc = _new(c, f"quote:{vid}", sid=str(sid))
    assert _call(A, "document", acc)["waiting_code"] is None
    _run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Extra hour', 120, 'fee')", (sid,))
    assert _call(A, "document", acc)["waiting_code"] == "quote_changed"
    _post(c, f"/session/{sid}/quote/send", total="420.00")
    d = _call(A, "document", acc)
    assert d["waiting_code"] == "replaced" and d["waiting"].startswith("Quote ")

def test_a_custom_document_is_named_by_its_own_title_and_every_document_carries_its_noun(studio):
    A, c = studio
    custom = _new(c, "custom", sid="1")
    _post(c, f"/documents/{custom}/save", title="  Album   approval ", signs="client")
    add = _new(c, "addendum", sid="1")
    assoc = _associate(c)
    with A.app.app_context():
        kinds = {k["key"]: k for k in _api(A).kinds()}
    assert kinds["custom"]["short"] == "custom document"
    listed = {d["id"]: d for d in _call(A, "signable", 1)}
    assert listed[custom]["short"] == "Album approval" == listed[custom]["title"]
    assert listed[1]["short"] == "agreement" and listed[2]["short"] == "release" and listed[add]["short"] == "addendum"
    assert _call(A, "document", assoc)["short"] == "second shooter agreement"
    assert _call(A, "printable", custom)["short"] == "Album approval"

    for d in listed.values():
        assert {"id", "kind", "name", "title", "session_id", "status", "sent", "signed", "signers", "studio", "waiting",
                "ready", "href", "signed_source"} <= set(d)
        assert {"short", "waiting_code", "reviewed", "wording", "about"} <= set(d)
    assert json.dumps(listed, default=str)

def test_approving_for_a_session_type_no_longer_offered_approves_the_general_wording(studio):
    A, c = studio
    _run(A, "UPDATE sessions SET type='gone_type' WHERE id=1")
    assert _call(A, "document", 1)["wording"] == dict(doc="agreement", type=None)
    assert _call(A, "approve_wording", 1)["reviewed"]
    with A.app.test_request_context():
        assert A.doc_reviewed("agreement")
    assert "Reviewed the agreement wording for gone_type" in _audit(A)

