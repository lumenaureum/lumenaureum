import json
from datetime import timedelta

import pytest

from clockpin import freeze_clock
from helpers import client_export_data
from test_studio_documents import E, _audit, _get, _new, _post, _rows, _run, _text, studio, SHOOT
from test_studio_documents_3 import quoted

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):
    freeze_clock(monkeypatch)

def _call(A, name, *a, **k):
    with A.app.app_context():
        return getattr(A.PluginContext("anyplugin").documents, name)(*a, **k)

def _row(A, did):
    return _rows(A, "SELECT * FROM documents WHERE id=?", (did,))[0]

def _associate(c, sid="1", person="2"):
    did = _new(c, "associate", sid=sid, person=person)
    _post(c, f"/documents/{did}/save", person=person, signer_name="", signer_email="", work="", pay="300")
    return did

def test_a_page_that_reads_differently_takes_the_studio_signature_and_sent_off(studio):
    A, c = studio
    did = _associate(c)
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{did}/sent")
    r = _row(A, did)
    assert r["studio_signed"] and r["sent"] and r["studio_print"] and r["sent_print"] == r["studio_print"]
    _get(c, f"/documents/{did}")
    assert _row(A, did)["studio_signed"] and _row(A, did)["sent"]

    _run(A, "UPDATE sessions SET stops='Lakeside Pavilion' WHERE id=1")
    before, log = _row(A, did), _audit(A)
    assert "Lakeside Pavilion" in _text(_get(c, f"/documents/{did}/document"))
    page = _get(c, f"/documents/{did}")
    assert "Sign it for the studio first" in page and "It has changed since you signed it. Sign it again, then send it again." in page
    assert _row(A, did) == before and _audit(A) == log
    _post(c, f"/documents/{did}/signed")
    r = _row(A, did)
    assert (r["studio_signed"], r["studio_name"], r["sent"], r["status"]) == (None, "", None, "needed")
    assert _audit(A)[-1] == ("The second shooter agreement reads differently now than when the studio signed it: the "
                             "studio's signature was taken off: sign it again and it needs sending again")
    assert "Sign it for the studio first" in _get(c, f"/documents/{did}")

def test_a_page_that_changed_since_it_was_sent_is_not_marked_signed_as_that_copy(studio):
    A, c = studio
    did = _new(c, "consent", sid="1", person="1")
    _post(c, f"/documents/{did}/save", website="1")
    _post(c, f"/documents/{did}/sent")
    assert _row(A, did)["sent"] and _row(A, did)["sent_print"]
    _run(A, "UPDATE people SET name='Alexandra Morgan' WHERE id=1")
    with pytest.raises(ValueError, match="reads differently now than when it was signed for the studio or sent"):
        _call(A, "mark_signed", did, "Signed at the studio")
    r = _row(A, did)
    assert (r["status"], r["sent"], r["sent_print"]) == ("needed", None, "")
    assert _audit(A)[-1] == ("The portfolio and social media consent for Alexandra Morgan reads differently now than "
                             "when it was sent: it needs sending again")
    _post(c, f"/documents/{did}/sent")
    assert _call(A, "mark_signed", did, "Signed at the studio")["status"] == "signed"

def test_a_clients_export_leaves_out_documents_other_people_sign_and_a_contacts_has_theirs(studio):
    A, c = studio
    did = _associate(c)
    alone = _new(c, "associate", person="2")
    morgan = [d["id"] for d in client_export_data(c, 1, environ_base=E)["documents"]]
    assert did not in morgan and {1, 2} <= set(morgan)
    jordan = [d["id"] for d in client_export_data(c, 2, environ_base=E)["documents"]]
    assert {did, alone} <= set(jordan)

def test_a_clients_export_holds_nothing_of_another_persons_agreement_from_any_table(studio):

    A, c = studio
    did = _associate(c)
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{did}/signed")
    con = A.connect()
    con.executescript(f"""CREATE TABLE plug_links (id INTEGER PRIMARY KEY, session_id INTEGER, doc_id INTEGER, signer TEXT, html BLOB);
        CREATE TABLE plug_other (id INTEGER PRIMARY KEY, session_id INTEGER, paper INTEGER REFERENCES documents(id), t TEXT);
        INSERT INTO plug_links VALUES (1, 1, {did}, 'Jordan Reyes', x'4142'), (2, 1, 1, 'Alex Morgan', x'4344'),
                                      (3, 1, 9999, 'Casey Vendor', x'4546');
        INSERT INTO plug_other VALUES (1, 1, {did}, 'THEIRS'), (2, 1, 1, 'OURS');
        INSERT INTO paper_copies VALUES ({did}, 1, 'f1', 'Jordan pay.pdf', '2027-01-01'), (1, 1, 'f2', 'Morgan agreement.pdf', '2027-01-01');
        INSERT INTO crew (id, name, rate_cents) VALUES (5, 'Quinn Hale', 30000);
        INSERT INTO expenses (id, session_id, date, label, amount) VALUES (71, 1, '2027-01-01', 'Second shooter', 301),
            (72, 1, '2027-01-01', 'Parking at the bridge', 12), (73, 1, '2027-01-01', 'Paid Jordan  Reyes', 302);
        INSERT INTO session_crew (session_id, crew_id, role, expense_id) VALUES (1, 5, 'assistant', 71);
        INSERT INTO audit (at, household_id, session_id, action) VALUES ('2027-01-01', 1, 1, 'Added Quinn Hale to the crew and this session'),
            ('2027-01-01', 1, 1, 'Signed online by Casey Vendor'), ('2027-01-01', 1, 1, 'Moved the shoot');""")
    con.commit()
    con.close()

    def check(tables, text):
        for word in ("Jordan", "Casey", "Quinn", "THEIRS", "econd shooter", "jordan@example.com", "301", "302", "b'", "b64"):
            assert word not in text, word
        assert "session_crew" not in tables and "Parking at the bridge" in text and "Moved the shoot" in text
        assert "Alex Morgan" in text and "OURS" in text and "Morgan agreement.pdf" in text
    data = client_export_data(c, 1, environ_base=E)
    check(data, json.dumps(data))
    assert [r["id"] for r in data["plug_links"]] == [2] and "html" not in data["plug_links"][0]
    with A.app.test_request_context():
        kept = json.dumps(dict(rows=A._session_snapshot(1)), default=str)
    assert "Jordan pay.pdf" in kept
    _run(A, "INSERT INTO deleted_sessions (session_id, household_id, created, deleted_at, destroy_on, what, data) "
            "VALUES (99, 1, '', '', '', 'x', ?)", (kept,))
    aside = client_export_data(c, 1, environ_base=E)["deleted_sessions"][0]["data"]
    check(json.loads(aside)["rows"], aside)

    assert did in [d["id"] for d in client_export_data(c, 2, environ_base=E)["documents"]]

def test_one_common_word_as_a_name_or_a_title_never_takes_the_clients_own_lines(studio):

    A, c = studio
    did = _new(c, "custom", sid="1")
    _post(c, f"/documents/{did}/save", title="Release", signs="named", signer_name="Casey Vendor")
    con = A.connect()
    con.executescript("""INSERT INTO crew (id, name) VALUES (5, 'May');
        INSERT INTO session_crew (session_id, crew_id) VALUES (1, 5);
        INSERT INTO tasks (id, session_id, title) VALUES (901, 1, 'Send the gallery by May 14'), (902, 1, 'Get the model release signed');
        INSERT INTO expenses (session_id, date, label, amount) VALUES (1, '2027-01-01', 'Flowers, due in May', 12);
        INSERT INTO audit (at, household_id, session_id, action) VALUES ('2027-01-01', 1, 1, 'Moved the shoot, to May 14, 2027'),
            ('2027-01-01', 1, 1, 'Casey Vendor called');""")
    con.commit()
    con.close()
    data = client_export_data(c, 1, environ_base=E)
    text = json.dumps(data)
    for mine in ("Send the gallery by May 14", "Get the model release signed", "Flowers, due in May", "Moved the shoot, to May 14, 2027"):
        assert mine in text, mine
    assert "Casey" not in text and "session_crew" not in data and did not in [d["id"] for d in data["documents"]]

def test_purging_a_contact_keeps_what_they_signed_on_another_clients_session(studio):
    A, c = studio
    signed = _associate(c)
    _post(c, f"/documents/{signed}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{signed}/signed")
    draft = _associate(c)
    vendor = _new(c, "vendor", sid="1", person="2")
    alone = _new(c, "associate", person="2")
    assert "jordan@example.com" in json.dumps(json.loads(_row(A, signed)["signed_copy"])["signers"])
    page = _get(c, "/client/2")
    assert 'id="purge-kept"' in page and "Second shooter agreement, signed by Jordan Reyes, on Morgan" in page
    assert "stays there, as those clients' records, with their name. A record signed online keeps their email too" in page.replace("&#39;", "'")
    c.post("/client/2/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert not _rows(A, "SELECT 1 FROM households WHERE id=2")
    import jobs
    said = jobs.JOBS["client-delete:2"]["message"]
    assert said == ("Purged the client record. 1 document they signed on other clients' sessions stays there, with their name, "
                    "and their email if signed online.")
    r = _row(A, signed)
    assert (r["status"], r["signer"], r["signer_email"], r["about_person"]) == ("signed", "Jordan Reyes", "", None)
    copy_ = json.loads(r["signed_copy"])
    assert [(s_["name"], s_["email"], s_["person_id"]) for s_ in copy_["signers"]] == [("Jordan Reyes", "", None)]
    for d_ in (draft, vendor):
        assert (_row(A, d_)["signer"], _row(A, d_)["signer_email"], _row(A, d_)["about_person"]) == ("", "", None)
    assert not _rows(A, "SELECT 1 FROM documents WHERE id=?", (alone,))
    assert 'id="purge-kept"' not in _get(c, "/client/1")

def _alone(c):
    did = _new(c, "associate", person="2")
    _post(c, f"/documents/{did}/save", person="2", signer_name="", signer_email="", work="The 2027 season", pay="300")
    return did

def _signed(c, did):
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{did}/signed")
    return did

def _everything(A):
    con = A.connect()
    try:
        return {t: json.dumps([[str(v) for v in tuple(r)] for r in con.execute(f'SELECT * FROM "{t}"')]) for (t,) in
                con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    finally:
        con.close()

def test_what_a_person_signed_goes_with_their_client_also_when_they_were_removed_before(studio):

    A, c = studio
    alone, other = _signed(c, _alone(c)), _signed(c, _associate(c))
    con = A.connect()
    con.execute("INSERT INTO sessions (id, household_id, type, stage) VALUES (22, 2, 'family', 'booked')")
    con.execute("INSERT INTO payments (session_id, amount, received, method) VALUES (22, 300, '2027-01-05', 'Check')")
    con.commit()
    con.close()
    before = {i: dict(_row(A, i)) for i in (alone, other)}
    c.post("/person/2", data={"delete": "1"}, environ_base=E)
    assert not _rows(A, "SELECT 1 FROM people WHERE id=2")
    for i in (alone, other):
        assert dict(_row(A, i)) == dict(before[i], about_person=None)
    assert "removed_signers" not in client_export_data(c, 2, environ_base=E)
    assert "signed by Jordan Reyes, on Morgan" in _get(c, "/client/2")
    c.post("/client/2/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert not _rows(A, "SELECT 1 FROM documents WHERE id=?", (alone,)) and not _rows(A, "SELECT 1 FROM removed_signers")
    r = _row(A, other)
    assert (r["status"], r["signer"], r["signer_email"], r["about_person"]) == ("signed", "Jordan Reyes", "", None)
    assert [(s_["name"], s_["email"], s_["person_id"]) for s_ in json.loads(r["signed_copy"])["signers"]] == [("Jordan Reyes", "", None)]
    assert not [t for t, text in _everything(A).items() if "jordan@example.com" in text]
    assert [b["amount"] for b in _rows(A, "SELECT amount FROM books")] == [300]

def test_a_document_someone_else_signs_now_is_not_the_removed_persons(studio):
    A, c = studio
    did, again = _alone(c), _signed(c, _alone(c))
    c.post("/person/2", data={"delete": "1"}, environ_base=E)
    _post(c, f"/documents/{again}/unsign")
    for i in (did, again):
        _post(c, f"/documents/{i}/save", person="", signer_name="Casey Vendor", signer_email="casey@example.net",
              work="The 2027 season", pay="300")
        assert _row(A, _signed(c, i))["status"] == "signed"
    c.post("/client/2/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert [_row(A, i)["signer"] for i in (did, again)] == ["Casey Vendor"] * 2

def test_a_replaced_signers_link_goes_with_their_client_and_the_new_ones_stays(studio):

    A, c = studio
    did = _alone(c)
    con = A.connect()
    con.execute("CREATE TABLE esign_links (session_id INTEGER, link_id TEXT, doc_id INTEGER, doc_kind TEXT, record TEXT, made_for TEXT)")
    con.execute("INSERT INTO esign_links VALUES (NULL, 's-old', ?, 'associate', NULL, 'Jordan Reyes')", (did,))
    con.commit()
    con.close()
    _post(c, f"/documents/{did}/save", person="2", signer_name="", signer_email="", work="The 2028 season", pay="300")
    assert not _rows(A, "SELECT 1 FROM removed_signers")
    _post(c, f"/documents/{did}/save", person="1", signer_name="", signer_email="", work="The 2028 season", pay="300")
    con = A.connect()
    con.execute("INSERT INTO esign_links VALUES (NULL, 's-new', ?, 'associate', NULL, 'the new one')", (did,))
    con.commit()
    con.close()
    c.post("/client/2/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert [r["link_id"] for r in _rows(A, "SELECT link_id FROM esign_links")] == ["s-new"] and _row(A, did)["about_person"] == 1

def test_whose_a_document_was_is_never_guessed(studio):

    A, c = studio
    alone = _signed(c, _alone(c))
    c.post("/person/2", data={"delete": "1"}, environ_base=E)
    con = A.connect()
    con.execute("DELETE FROM removed_signers")
    con.commit()
    con.close()
    c.post("/client/2/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert _row(A, alone)["signer"] == "Jordan Reyes"

def test_a_document_signed_before_is_a_record_and_is_never_removed(studio):
    A, c = studio
    did = _new(c, "consent", sid="1", person="1")
    _post(c, f"/documents/{did}/save", website="1")
    _post(c, f"/documents/{did}/signed")
    _post(c, f"/documents/{did}/unsign")
    assert json.loads(_row(A, did)["old_copies"]) and _row(A, did)["status"] != "signed"
    _post(c, f"/documents/{did}/delete")
    assert _rows(A, "SELECT 1 FROM documents WHERE id=?", (did,))
    c.post(f"/doc/{did}", data={"delete": "1"}, environ_base=E)
    assert _rows(A, "SELECT 1 FROM documents WHERE id=?", (did,))
    with A.app.test_request_context():
        assert "a signed portfolio and social media consent" in A.official_records(1)
        A._sdoc_purge_people([1])
    assert _row(A, did)["about_person"] == 1

def test_an_archived_sessions_documents_never_change(studio):
    A, c = studio
    did = _associate(c)
    _run(A, "UPDATE sessions SET archived='2026-06-01' WHERE id=1")
    before = _row(A, did)
    for url, data in ((f"/documents/{did}/save", dict(person="2", signer_name="Someone Else", pay="900")),
                      (f"/documents/{did}/studio-sign", dict(studio_name="Avery Lane")),
                      (f"/documents/{did}/delete", {}), (f"/doc/{did}", dict(delete="1")),
                      (f"/doc/{did}", dict(signer="Someone Else"))):
        r = c.post(url, data=data, environ_base=E)
        assert r.status_code == 302 and r.headers["Location"].startswith("/c/1"), url
        assert _row(A, did) == before, url
    n = len(_rows(A, "SELECT 1 FROM documents"))
    _post(c, "/documents/new", kind="vendor", sid="1")
    assert len(_rows(A, "SELECT 1 FROM documents")) == n
    for name, args in (("mark_signed", (did, "Signed at the studio")), ("mark_unsigned", (did, "Wrong copy")),
                       ("approve_wording", (did,))):
        with pytest.raises(ValueError, match="Its session is archived"):
            _call(A, name, *args)
    assert _row(A, did) == before

def test_the_paperwork_row_never_edits_a_studio_document(studio):
    A, c = studio
    did = _associate(c)
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{did}/signed")
    before = _row(A, did)
    r = c.post(f"/doc/{did}", data={"signer": "Someone Else", "note": "changed"}, environ_base=E)
    assert r.headers["Location"].endswith(f"/documents/{did}") and _row(A, did) == before
    draft = _associate(c)
    before = _row(A, draft)
    c.post(f"/doc/{draft}", data={"signer": "Someone Else", "note": "changed"}, environ_base=E)
    assert _row(A, draft) == before
    c.post(f"/doc/{draft}", data={"delete": "1"}, environ_base=E)
    assert not _rows(A, "SELECT 1 FROM documents WHERE id=?", (draft,))
    assert _audit(A)[-1] == "Removed the second shooter agreement"

def test_picking_another_contact_takes_their_name_and_email(studio):
    A, c = studio
    did = _associate(c)
    assert (_row(A, did)["signer"], _row(A, did)["signer_email"]) == ("Jordan Reyes", "jordan@example.com")

    _post(c, f"/documents/{did}/save", person="1", signer_name="Jordan Reyes", signer_email="jordan@example.com",
          pay="300")
    r = _row(A, did)
    assert (r["about_person"], r["signer"], r["signer_email"]) == (1, "Alex Morgan", "alex@example.com")

    _post(c, f"/documents/{did}/save", person="2", signer_name="J. Reyes", signer_email="j@reyes.example", pay="300")
    r = _row(A, did)
    assert (r["about_person"], r["signer"], r["signer_email"]) == (2, "J. Reyes", "j@reyes.example")

def test_a_stale_addendum_waits_until_it_names_the_agreement_as_it_reads_now(studio):
    A, c = studio
    did = _new(c, "addendum", sid="1")
    _post(c, f"/documents/{did}/save", hours="1")
    assert _call(A, "document", did)["waiting_code"] is None
    for change, undo in (("UPDATE sessions SET stops='Lakeside Pavilion' WHERE id=1", None),
                         ("UPDATE sessions SET shoot_date='2027-07-10' WHERE id=1", None)):
        _run(A, change)
        d = _call(A, "document", did)
        assert d["waiting_code"] == "stale" and "reads differently now than when this addendum was made" in d["waiting"]
        _post(c, f"/documents/{did}/sent")
        assert _row(A, did)["sent"] is None
        with pytest.raises(ValueError, match="reads differently now"):
            _call(A, "mark_signed", did, "Signed at the studio")
        _post(c, f"/documents/{did}/save", hours="1")
        assert _call(A, "document", did)["waiting_code"] is None
    assert "stale" in A.WAITING_CODES

def test_the_page_as_approved_has_no_sample_for_every_kind(studio):
    A, c = studio
    with A.app.test_request_context():
        A._save_rules(LICENSE_TYPES=["portrait", "event"])
        sid = A.create_session(2, "portrait", stage="quoted", shoot_date="2027-08-01", subject_ids=(2,))
    _run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Portrait session', 300, 'fee')", (sid,))
    _run(A, "INSERT INTO documents (session_id, kind, about_person, signer) VALUES (?, 'agreement', 2, 'Jordan Reyes')",
         (sid,))
    _post(c, f"/session/{sid}/quote/send", total="300.00")
    vid = _rows(A, "SELECT id FROM quote_versions WHERE session_id=? ORDER BY id DESC", (sid,))[0]["id"]
    docs = dict(agreement=1, release=2, addendum=_new(c, "addendum", sid="1"), associate=_associate(c),
                transfer=_new(c, "transfer", sid="1"), license=_new(c, "license", sid=str(sid)),
                vendor=_new(c, "vendor", sid="1", person="2"), consent=_new(c, "consent", sid="1", person="1"),
                waiver=_new(c, "waiver", sid="1", person="1"), quote=_new(c, f"quote:{vid}", sid=str(sid)),
                custom=_new(c, "custom", sid="1"))
    _post(c, f"/documents/{docs['custom']}/save", title="Album approval", signs="client")
    import studiodocs
    assert set(docs) == set(studiodocs.KINDS)
    for kind, did in docs.items():
        p, ok_ = _call(A, "printable", did), _call(A, "printable", did, approved=True)
        assert p["html"] and "SAMPLE wording" in p["html"] and p["sample"] is True, kind
        assert "SAMPLE wording" not in ok_["html"] and ok_["sample"] is False, kind
        assert _call(A, "document", did)["reviewed"] is False, kind

def test_marking_signed_needs_someone_named_to_sign(studio):
    A, c = studio
    _run(A, "INSERT INTO documents (id, session_id, kind, covers, covers_kind) VALUES (45, 1, 'release', 'The old mill', 'property')")
    with pytest.raises(ValueError, match="Nobody is named to sign it yet"):
        _call(A, "mark_signed", 45, "Signed at the studio")
    _run(A, "INSERT INTO documents (id, session_id, kind, about_person, signer) VALUES (60, 1, 'agreement', NULL, '')")
    with pytest.raises(ValueError, match="Nobody is named to sign it yet"):
        _call(A, "mark_signed", 60, "Signed at the studio")
    assert _row(A, 45)["status"] != "signed" and _row(A, 60)["status"] != "signed"
    assert _call(A, "mark_signed", 1, "Signed at the studio")["signers"][0]["signed"] is True
    _run(A, "UPDATE documents SET signer='Pat Lee' WHERE id=45")
    assert _call(A, "mark_signed", 45, "Signed at the studio")["status"] == "signed"

def test_mark_not_signed_on_a_quote_acceptance_says_the_session_stays_booked(quoted):
    A, c, sid, vid = quoted
    did = _new(c, f"quote:{vid}", sid=str(sid))
    _post(c, f"/documents/{did}/signed")
    assert _rows(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0]["stage"] == "booked"
    _post(c, f"/documents/{did}/unsign")
    assert _rows(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0]["stage"] == "booked"
    assert _audit(A)[-1] == ("The session stays Booked and its Client said yes step stays done: marking the acceptance "
                             "not signed does not undo the booking. To undo it, move the session back to Quoted.")

def test_documents_others_sign_are_not_the_clients_paperwork(studio):
    A, c = studio
    soon = (A.today() + timedelta(days=3)).isoformat()
    _run(A, "UPDATE sessions SET shoot_date=? WHERE id=1", (soon,))
    _run(A, "DELETE FROM documents WHERE kind IN ('agreement', 'release')")
    _run(A, "DELETE FROM lines")
    with A.app.test_request_context():
        A._save_rules(LICENSE_TYPES=["portrait", "event"])
    did = _associate(c)
    transfer = _new(c, "transfer", sid="1")
    with A.app.test_request_context():
        assert {r_["id"] for r_ in A._needs_you()["paperwork"]} & {did, transfer} == set()
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{did}/signed", signed_on="2026-05-01")
    with A.app.test_request_context():
        assert not A._billed_on(1)
        docs = _rows(A, "SELECT kind, status, signed FROM documents WHERE session_id=1")
        sr = _rows(A, "SELECT * FROM sessions WHERE id=1")[0]
        assert A.stage_dates(sr, docs, []).get("booked") != "2026-05-01"

def test_approving_the_wording_a_signed_page_shows_leaves_the_studio_signature_on(studio):
    A, c = studio
    did = _associate(c)
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{did}/sent")
    assert "SAMPLE wording" in _call(A, "printable", did)["html"]
    _call(A, "approve_wording", did)
    assert "SAMPLE wording" not in _text(_get(c, f"/documents/{did}/document"))
    r = _row(A, did)
    assert r["studio_signed"] and r["sent"] and r["status"] == "sent"

