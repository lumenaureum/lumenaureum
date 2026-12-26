from test_studio_documents import E, _audit, _new, _post, _run, calm_day, studio, SHOOT

def _call(A, name, *a, **k):
    with A.app.app_context():
        return getattr(A.PluginContext("anyplugin").documents, name)(*a, **k)

def _signers(A, did):
    return [(s_["name"], s_["email"], s_["person_id"]) for s_ in _call(A, "document", did)["signers"]]

def test_a_release_is_signed_as_its_paper_copy_reads(studio):
    A, c = studio
    d = _call(A, "document", 2)
    assert _signers(A, 2) == [("Alex Morgan", "alex@example.com", 1)] and d["signs_for"] == "Robin Morgan"
    _run(A, "UPDATE documents SET signer='' WHERE id=2")
    assert _signers(A, 2) == [("Alex Morgan", "alex@example.com", 1)]
    assert _call(A, "document", 2)["signs_for"] == "Robin Morgan"
    _run(A, "UPDATE people SET role='adult' WHERE id=1")
    d = _call(A, "document", 2)
    assert d["signers"] == [] and d["signs_for"] == "Robin Morgan" and d["about"]["minor"] is True
    _run(A, "UPDATE people SET role='parent' WHERE id=1")

    _run(A, "INSERT INTO people (id, household_id, name, role, email) VALUES (5, 1, 'Casey Morgan', 'adult', 'casey@example.com')")
    _run(A, "INSERT INTO documents (id, session_id, kind, about_person, signer) VALUES (42, 1, 'release', 5, '')")
    assert _signers(A, 42) == [("Casey Morgan", "casey@example.com", 5)]
    assert _call(A, "document", 42)["signs_for"] == ""

    _run(A, "UPDATE documents SET signer='Alex Morgan' WHERE id=42")
    assert _signers(A, 42) == [("Alex Morgan", "alex@example.com", 1)]
    _run(A, "UPDATE documents SET signer='Someone Else' WHERE id=42")
    assert _signers(A, 42) == [("Someone Else", "", None)]

    _run(A, "INSERT INTO documents (id, session_id, kind, covers, covers_kind) VALUES (43, 1, 'release', 'Sam  Lee', 'guest')")
    _run(A, "INSERT INTO documents (id, session_id, kind, covers, covers_kind) VALUES (44, 1, 'release', 'Kim Lee', 'minor')")
    _run(A, "INSERT INTO documents (id, session_id, kind, covers, covers_kind) VALUES (45, 1, 'release', 'The old mill', 'property')")
    assert _signers(A, 43) == [("Sam Lee", "", None)]
    assert _signers(A, 44) == [] and _call(A, "document", 44)["signs_for"] == "Kim Lee"
    assert _signers(A, 45) == [] and _call(A, "document", 45)["about"]["name"] == "The old mill"
    _run(A, "UPDATE documents SET signer='Pat Lee' WHERE id IN (44, 45)")
    assert _signers(A, 44) == [("Pat Lee", "", None)] and _call(A, "document", 44)["signs_for"] == "Kim Lee"
    assert _signers(A, 45) == [("Pat Lee", "", None)] and _call(A, "document", 45)["signs_for"] == ""

def test_an_agreement_names_who_signs_with_their_email_and_a_lone_blank_row_is_the_first_adult(studio):
    A, c = studio
    d = _call(A, "document", 1)
    assert _signers(A, 1) == [("Alex Morgan", "alex@example.com", 1)]
    assert d["signs"] == "client" and d["signs_for"] == "" and d["household_id"] == 1
    assert d["session"] == dict(id=1, client="Morgan", what=A.C.doc_label("family"), date=SHOOT)
    _run(A, "UPDATE documents SET about_person=NULL, signer='' WHERE id=1")
    assert _signers(A, 1) == [("Alex Morgan", "alex@example.com", 1)]
    _run(A, "UPDATE documents SET signer='Alex Morgan' WHERE id=1")
    assert _signers(A, 1) == [("Alex Morgan", "alex@example.com", 1)]

def test_an_agreement_for_a_minor_client_is_signed_for_them(studio):
    A, c = studio
    _run(A, "INSERT INTO households (id, name) VALUES (3, 'Taylor Quinn')")
    _run(A, "INSERT INTO people (id, household_id, name, role, is_minor) VALUES (6, 3, 'Taylor Quinn', 'adult', 1)")
    _run(A, "INSERT INTO sessions (id, household_id, type, stage, shoot_date) VALUES (3, 3, 'family', 'booked', ?)", (SHOOT,))
    _run(A, "INSERT INTO documents (id, session_id, kind, about_person, signer) VALUES (50, 3, 'agreement', 6, '')")
    with A.app.test_request_context():
        want = A.agreement_view(3)["guardian_for"]
    assert want == "Taylor Quinn" and _call(A, "document", 50)["signs_for"] == want

def test_a_document_names_its_session_and_client_record_and_who_signs_a_chosen_kind(studio):
    A, c = studio
    did = _new(c, "associate", person="2")
    d = _call(A, "document", did)
    assert d["session"] is None and d["household_id"] == 2 and d["signs"] == "named"
    custom = _new(c, "custom", sid="1")
    _post(c, f"/documents/{custom}/save", title="Album approval", signs="client")
    d = _call(A, "document", custom)
    assert d["signs"] == "client" and d["household_id"] == 1 and d["session"]["id"] == 1
    _run(A, "UPDATE documents SET fields=json_set(fields, '$.signs', 'named') WHERE id=?", (custom,))
    assert _call(A, "document", custom)["signs"] == "named"

    _run(A, "INSERT INTO events (id, name, date) VALUES (7, 'Spring Recital', '2027-04-02')")
    _run(A, "UPDATE sessions SET event_id=7 WHERE id=1")
    s_ = _call(A, "document", 2)["session"]
    assert (s_["what"], s_["date"]) == ("Spring Recital", "2027-04-02")

def test_the_page_as_it_will_print_once_approved_and_an_agreements_price(studio):
    A, c = studio
    for did in (1, 2):
        p, ok_ = _call(A, "printable", did), _call(A, "printable", did, approved=True)
        assert p["sample"] is True and "SAMPLE wording" in p["html"], did
        assert ok_["sample"] is False and "SAMPLE wording" not in ok_["html"], did
        assert _call(A, "document", did)["reviewed"] is False, did
        _call(A, "approve_wording", did)
        assert _call(A, "printable", did)["html"] == ok_["html"], did
    price = _call(A, "printable", 1)["price"]
    assert set(price) == {"total", "deposit", "balance_rule", "plan", "deposit_paid"} and price["total"] == 400.0 and price["plan"] is False
    with A.app.test_request_context():
        a_ = A.agreement_view(1)
    assert price["deposit"] == float(a_["deposit"]) and price["balance_rule"] == a_["balance_rule"]
    assert _call(A, "printable", 2)["price"] is None

def test_mark_not_signed_reopens_a_document_as_the_apps_own_button_does(studio):
    A, c = studio
    import pytest
    with pytest.raises(ValueError, match="not marked signed"):
        _call(A, "mark_unsigned", 2, "Signed on the wrong copy")
    _call(A, "mark_signed", 2, "Signed at the studio")
    with pytest.raises(ValueError, match="Say why"):
        _call(A, "mark_unsigned", 2, "  ")
    d = _call(A, "mark_unsigned", 2, "Signed on the wrong copy")
    assert d["status"] == "sent" and d["signed"] is None and d["signed_source"] == ""
    assert _audit(A)[-1] == "Marked the release not signed (Signed on the wrong copy)"
    _call(A, "mark_signed", 1, "Signed at the studio")
    assert "Signed copy received" in _call(A, "printable", 1)["html"]
    _call(A, "mark_unsigned", 1, "Signed an earlier version")
    assert _audit(A)[-1] == "Marked the agreement not signed for Alex Morgan (Signed an earlier version)"
    p = _call(A, "printable", 1)
    assert p["status"] == "sent" and "Signed copy received" not in p["html"]
    assert _run_rows(A, "SELECT COUNT(*) n FROM doc_snapshots WHERE kind='agreement' AND ref=1")[0]["n"] == 0
    assert _run_rows(A, "SELECT COUNT(*) n FROM doc_snapshots_old WHERE kind='agreement' AND ref=1")[0]["n"] == 1

    did = _new(c, "associate", person="2")
    _post(c, f"/documents/{did}/save", person="2", signer_name="", signer_email="", work="2027 season", pay="300")
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _call(A, "mark_signed", did, "Signed at the studio")
    _call(A, "mark_unsigned", did, "The wrong season")
    r_ = _run_rows(A, "SELECT status, old_copies FROM documents WHERE id=?", (did,))[0]
    assert r_["status"] != "signed" and r_["old_copies"] and r_["old_copies"] != "[]"
    assert _audit(A)[-1].endswith("not signed; its signed copy is kept (The wrong season)")

def _run_rows(A, sql, args=()):
    con = A.connect()
    try:
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()

