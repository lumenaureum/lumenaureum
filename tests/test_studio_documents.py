import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pagemark
from clockpin import freeze_clock
from helpers import client_export_data, fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}
SHOOT = "2027-06-05"

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):
    freeze_clock(monkeypatch)

@pytest.fixture
def studio(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    _run(A, "INSERT INTO settings (key, value) VALUES ('photographer_name', 'Avery Lane') "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
    _run(A, "INSERT INTO settings (key, value) VALUES ('business_name', 'Lane Studio') "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
    _run(A, "INSERT INTO households (id, name) VALUES (1, 'Morgan')")
    _run(A, "INSERT INTO people (id, household_id, name, role, email) VALUES (1, 1, 'Alex Morgan', 'parent', 'alex@example.com')")
    _run(A, "INSERT INTO people (id, household_id, name, role, is_minor) VALUES (3, 1, 'Robin Morgan', 'child', 1)")
    _run(A, "INSERT INTO households (id, name) VALUES (2, 'Jordan Reyes')")
    _run(A, "INSERT INTO people (id, household_id, name, role, email) VALUES (2, 2, 'Jordan Reyes', 'adult', 'jordan@example.com')")
    _run(A, """INSERT INTO sessions (id, household_id, type, stage, shoot_date, start_time, stops)
               VALUES (1, 1, 'family', 'booked', ?, '15:30', 'Riverside Park')""", (SHOOT,))
    _run(A, "INSERT INTO session_people (session_id, person_id) VALUES (1, 3)")
    _run(A, "INSERT INTO documents (id, session_id, kind, about_person, signer) VALUES (1, 1, 'agreement', 1, 'Alex Morgan')")
    _run(A, "INSERT INTO documents (id, session_id, kind, about_person, signer) VALUES (2, 1, 'release', 3, 'Parent: Alex Morgan')")
    _run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (1, 'Family session', 400, 'fee')")
    return A, c

def _run(A, sql, args=()):
    con = A.connect()
    try:
        n = con.execute(sql, args).lastrowid
        con.commit()
        return n
    finally:
        con.close()

def _rows(A, sql, args=()):
    con = A.connect()
    try:
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()

def _audit(A):
    return [r["action"] for r in _rows(A, "SELECT action FROM audit ORDER BY id")]

def _post(c, url, **data):
    return c.post(url, data=data, environ_base=E)

def _get(c, url):
    r = c.get(url, environ_base=E)
    assert r.status_code == 200, (url, r.status_code)
    return r.get_data(as_text=True)

def _new(c, kind, **more):
    r = _post(c, "/documents/new", kind=kind, **more)
    assert r.status_code == 302 and re.search(r"/documents/\d+$", r.headers["Location"]), r.headers.get("Location")
    return int(r.headers["Location"].rsplit("/", 1)[1])

def _text(html):
    import html as H
    body = html.split('<div class="page">', 1)[1] if '<div class="page">' in html else html
    return " ".join(H.unescape(re.sub(r"<[^>]+>", " ", body)).split())

def _pdf_text(data):
    if not shutil.which("pdftotext"):
        pytest.skip("needs pdftotext (poppler-utils)")
    out = subprocess.run(["pdftotext", "-layout", "-", "-"], input=data, capture_output=True, check=True).stdout.decode()
    return " ".join(out.replace("-\n", "-").split())

def _pdf_source(A, monkeypatch, c, url):

    got = []
    real = A.html_pdf
    monkeypatch.setattr(A, "html_pdf", lambda html, name: (got.append((html, name)), real(html, name))[1])
    r = c.get(url, environ_base=E)
    monkeypatch.setattr(A, "html_pdf", real)
    assert r.status_code == 200 and r.data[:5] == b"%PDF-", url
    return got[0][0], r.data

def test_every_kind_is_a_definition_and_the_agreement_and_release_keep_their_own_paths():
    import studiodocs
    import wording
    assert set(studiodocs.KINDS) >= {"agreement", "release", "addendum", "associate"}
    for key, k in studiodocs.KINDS.items():
        assert k.key == key and k.name and k.template and k.signs in studiodocs.SIGNS
        assert k.session in ("required", "optional")

        assert k.wording in wording.STANDARD or (key in ("custom", "quote") and k.wording is None)
        assert os.path.exists(os.path.join(ROOT, "templates", k.template))
    assert studiodocs.KINDS["agreement"].builtin and studiodocs.KINDS["release"].builtin
    assert studiodocs.KINDS["agreement"].template == "agreement.html" and studiodocs.KINDS["release"].template == "release.html"
    assert not studiodocs.is_studio("agreement") and not studiodocs.is_studio("release") and not studiodocs.is_studio("other")
    assert studiodocs.is_studio("addendum") and studiodocs.is_studio("associate")
    add, asc = studiodocs.KINDS["addendum"], studiodocs.KINDS["associate"]
    assert (add.signs, add.studio_signs, add.session) == ("agreement signers", False, "required")
    assert (asc.signs, asc.studio_signs, asc.session) == ("named", True, "optional")

    assert studiodocs.clean("addendum", {"hours": "lots"})[1]
    assert studiodocs.clean("addendum", {"new_date": "2027-02-30"})[1]
    vals, err = studiodocs.clean("addendum", {"hours": "2", "price_change": "-50", "sneaky": "x"})
    assert not err and vals == {"hours": 2, "price_change": -50.0}
    assert studiodocs.clean("associate", {"pay": "-5"})[1]
    assert studiodocs.has_change({"price_change": -50.0}) and not studiodocs.has_change({"price_change": 0})

def test_an_addendum_is_made_filled_printed_sent_and_signed(studio, monkeypatch):
    A, c = studio
    did = _new(c, "addendum", sid="1")
    assert _rows(A, "SELECT session_id, kind, status FROM documents WHERE id=?", (did,))[0] == \
        dict(session_id=1, kind="addendum", status="needed")
    page = _get(c, f"/documents/{did}")
    assert "Fill in at least one change first." in page and "Alex Morgan" in page
    r = _post(c, f"/documents/{did}/sent", back=f"/documents/{did}")
    assert _rows(A, "SELECT sent FROM documents WHERE id=?", (did,))[0]["sent"] is None
    _post(c, f"/documents/{did}/save", hours="2", new_date="2027-06-12", new_time="16:00", new_place="City Hall steps",
          price_change="150", other="A second location after sunset.")
    vals = json.loads(_rows(A, "SELECT fields FROM documents WHERE id=?", (did,))[0]["fields"])
    names = vals.pop("agreement")
    assert vals == dict(hours=2, new_date="2027-06-12", new_time="16:00", new_place="City Hall steps", price_change=150.0,
                        other="A second location after sunset.")
    assert names["what"] == "Family session" and names["total"] == 400.0 and len(names["words_mark"]) == 19
    assert names["fingerprint"] == ""
    doc = _text(_get(c, f"/documents/{did}/document"))
    for words in ("Addendum to the agreement", "Added time 2 hours", "New date June 12, 2027", "New start time 4:00 pm",
                  "New place City Hall steps", "Price change $150.00 more", "New price $550.00",
                  "A second location after sunset.", "SAMPLE wording, not yet reviewed by you",
                  "changes the session agreement for the Family session on June 5, 2027 between Alex Morgan",
                  "The price goes up by $150.00, to $550.00."):
        assert words in doc, words
    html, pdf = _pdf_source(A, monkeypatch, c, f"/documents/{did}/document.pdf")
    assert 'class="bar"' not in html and "<form" not in html.split('<div class="page">', 1)[1]
    text = _pdf_text(pdf)
    for words in ("SAMPLE wording", "City Hall steps", "$150.00 more", "June 12, 2027", "Alex Morgan"):
        assert words in text, words
    _post(c, f"/documents/{did}/sent")
    assert _rows(A, "SELECT status, sent FROM documents WHERE id=?", (did,))[0] == dict(status="sent", sent=A.today().isoformat())
    _post(c, f"/documents/{did}/signed", signed_on=A.today().isoformat())
    row = _rows(A, "SELECT * FROM documents WHERE id=?", (did,))[0]
    assert row["status"] == "signed" and row["signed"] == A.today().isoformat() and row["signed_source"] == "On paper"
    assert "City Hall steps" in json.loads(row["signed_copy"])["custom"] or "City Hall steps" in row["signed_copy"]
    log = _audit(A)
    assert "Added an addendum to the agreement" in log and "Changed the addendum to the agreement" in log
    assert "Marked the addendum to the agreement sent" in log
    assert "Marked the addendum to the agreement signed by Alex Morgan, on paper" in log

    _run(A, "INSERT INTO settings (key, value) VALUES ('addendum_text', '# Changed\nNew words entirely.')")
    signed_doc = _text(_get(c, f"/documents/{did}/document"))
    assert "New words entirely" not in signed_doc and "City Hall steps" in signed_doc and "Signed copy received" in signed_doc
    _post(c, f"/documents/{did}/save", new_place="Somewhere else")
    assert "Somewhere else" not in _rows(A, "SELECT fields FROM documents WHERE id=?", (did,))[0]["fields"]

    stage = _get(c, "/c/1?s=1&show=paperwork")
    assert f'href="/documents/{did}"' in stage and "Signed addendum to the agreement" in stage
    assert f'id="doc-{did}"' in _get(c, "/session/1/edit")
    assert _rows(A, "SELECT session_id FROM audit WHERE action LIKE 'Marked the addendum%signed%'")[0]["session_id"] == 1

def test_an_addendum_names_the_agreement_as_it_was_when_the_addendum_was_made(studio):

    A, c = studio
    _run(A, "UPDATE documents SET status='sent', sent='2026-12-01' WHERE id=1")
    did = _new(c, "addendum", sid="1")
    _post(c, f"/documents/{did}/save", price_change="-40")
    doc = _text(_get(c, f"/documents/{did}/document"))
    assert "changes the session agreement dated December 1, 2026 for the Family session on June 5, 2027" in doc
    assert "Dated December 1, 2026." in doc and "not signed yet" not in doc and "sent December" not in doc
    assert "The price goes down by $40.00, to $360.00." in doc
    with A.app.test_request_context():
        ref = A.agreement_reference(1)
        before = A.DOCUMENTS_API.printable(did)
    want = hashlib.sha256(str(A_view_custom(A)).encode()).hexdigest()[:16]
    assert ref["words_mark"].replace(" ", "") == want and ref["words_mark"] not in doc
    assert ref["fingerprint"] == "" and "fingerprint" not in doc
    _post(c, "/session/1/quick", act="sign", kind="agreement", did="1")
    assert _rows(A, "SELECT status FROM documents WHERE id=1")[0]["status"] == "signed"
    with A.app.test_request_context():
        after = A.DOCUMENTS_API.printable(did)
        assert A.signed_copy("agreement", 1)
    assert after["html"] == before["html"] and after["fingerprint"] == before["fingerprint"]
    assert "Dated December 1, 2026." in _text(after["html"])

    assert "signed " + A.long_date(A.today().isoformat()) in _text(_get(c, f"/documents/{did}"))

    _post(c, f"/documents/{did}/save", price_change="-50")
    doc = _text(_get(c, f"/documents/{did}/document"))
    assert f"dated {A.long_date(A.today().isoformat())} for the Family session" in doc
    assert "The price goes down by $50.00, to $350.00." in doc

def test_an_addendum_says_when_its_agreement_changed_since_and_a_save_names_it_again(studio):
    A, c = studio
    did = _new(c, "addendum", sid="1")
    _post(c, f"/documents/{did}/save", price_change="100")
    with A.app.test_request_context():
        before = A.DOCUMENTS_API.printable(did)
    assert "New price $500.00" in _text(before["html"])

    _run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (1, 'Second location', 75, 'fee')")
    _run(A, "INSERT INTO settings (key, value) VALUES ('agreement_text', '# What we agree\nNew words for [CLIENT].')")
    with A.app.test_request_context():
        assert A.DOCUMENTS_API.printable(did)["fingerprint"] == before["fingerprint"]
        stale = A.addendum_names_stale(A.q("SELECT * FROM documents WHERE id=?", (did,), one=True))
    assert stale and stale["words_mark"] not in before["html"] and stale["total"] == 475.0
    assert "wording, price, date, or place has changed." in _get(c, f"/documents/{did}")
    _post(c, f"/documents/{did}/save", price_change="100")
    with A.app.test_request_context():
        now_ = A.DOCUMENTS_API.printable(did)
        assert not A.addendum_names_stale(A.q("SELECT * FROM documents WHERE id=?", (did,), one=True))
    assert "New price $575.00" in _text(now_["html"])
    assert "date, or place has changed" not in _get(c, f"/documents/{did}")
    assert "Changed the addendum to the agreement" in _audit(A)

def A_view_custom(A):
    with A.app.test_request_context():
        return A.agreement_view(1)["custom"]

def test_a_signed_addendum_says_what_is_left_to_change_on_the_session(studio):

    A, c = studio
    did = _new(c, "addendum", sid="1")
    _post(c, f"/documents/{did}/save", new_date="2027-06-12", price_change="200")
    assert "Change the session&#39;s own date yourself" in _get(c, f"/documents/{did}")
    assert "addendum-match" not in _get(c, f"/documents/{did}")
    _post(c, f"/documents/{did}/sent")
    _post(c, f"/documents/{did}/signed")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "signed"
    page = _get(c, f"/documents/{did}")
    assert "Marked signed. Change the session to match" in page
    page = _get(c, f"/documents/{did}")
    box = page.split('id="addendum-match"', 1)[1].split("</section>", 1)[0]
    assert "#f-shoot_date" in box and "#billing" in box
    assert "Still different on the session: the date and the price." in box
    assert "Session not changed to match yet" in _get(c, "/c/1?s=1&show=paperwork")
    assert _rows(A, "SELECT shoot_date FROM sessions WHERE id=1")[0]["shoot_date"] == SHOOT
    _run(A, "UPDATE sessions SET shoot_date='2027-06-12' WHERE id=1")
    page = _get(c, f"/documents/{did}")
    assert "Still different on the session: the price." in page
    assert "#f-shoot_date" not in page and "#billing" in page.split('id="addendum-match"', 1)[1].split("</section>", 1)[0]
    _run(A, "UPDATE lines SET amount=600 WHERE session_id=1")
    assert "addendum-match" not in _get(c, f"/documents/{did}")
    assert "Session not changed to match yet" not in _get(c, "/c/1?s=1&show=paperwork")

def test_an_addendum_needs_an_agreement_to_change(studio):
    A, c = studio
    _run(A, "INSERT INTO sessions (id, household_id, type, stage, shoot_date) VALUES (2, 1, 'family', 'booked', '2027-07-01')")
    r = _post(c, "/documents/new", kind="addendum", sid="2")
    assert r.status_code == 302 and "/documents/" not in r.headers["Location"]
    assert not _rows(A, "SELECT 1 FROM documents WHERE kind='addendum'")
    assert _post(c, "/documents/new", kind="addendum").status_code == 400
    assert _post(c, "/documents/new", kind="agreement", sid="1").status_code == 400

def test_a_standalone_associate_agreement_with_a_typed_signer_the_studio_signs_first(studio, monkeypatch):
    A, c = studio
    nav = _get(c, "/").split('<nav class="sections"', 1)[1].split("</nav>", 1)[0]
    assert ">Documents</a>" in nav
    page = _get(c, "/documents")
    assert "Add the document" in page
    assert re.search(r'id="standalone".*?>None\.</p>', page, re.S)
    assert 'id="session-papers"' in page
    did = _new(c, "associate")
    assert _rows(A, "SELECT session_id FROM documents WHERE id=?", (did,))[0]["session_id"] is None
    nav = _get(c, "/").split('<nav class="sections"', 1)[1].split("</nav>", 1)[0]
    assert ">Documents</a>" in nav
    _post(c, f"/documents/{did}/save", person="", signer_name="Casey Nguyen", signer_email="casey@example.net",
          role="associate photographer", work="Weddings from May through October 2027", pay="425", pay_per="per day",
          paid_when="within 10 days after each wedding", files_days="2", credit="")
    row = _rows(A, "SELECT * FROM documents WHERE id=?", (did,))[0]
    assert (row["about_person"], row["signer"], row["signer_email"]) == (None, "Casey Nguyen", "casey@example.net")
    assert not _rows(A, "SELECT 1 FROM people WHERE name='Casey Nguyen'")
    _post(c, f"/documents/{did}/save", person="", signer_name="Casey Nguyen", signer_email="not an email",
          role="associate photographer", work="x")
    assert _rows(A, "SELECT signer_email FROM documents WHERE id=?", (did,))[0]["signer_email"] == "casey@example.net"

    for step in ("sent", "signed"):
        _post(c, f"/documents/{did}/{step}")
    row = _rows(A, "SELECT * FROM documents WHERE id=?", (did,))[0]
    assert row["status"] == "needed" and row["sent"] is None
    assert "Sign it for the studio first" in _get(c, f"/documents/{did}")
    _post(c, f"/documents/{did}/studio-sign", studio_name="")
    assert _rows(A, "SELECT studio_signed FROM documents WHERE id=?", (did,))[0]["studio_signed"] is None
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    row = _rows(A, "SELECT * FROM documents WHERE id=?", (did,))[0]
    assert row["studio_name"] == "Avery Lane" and row["studio_signed"].startswith(A.today().isoformat())
    assert "Signed the associate photographer agreement for the studio, as Avery Lane" in _audit(A)
    doc = _get(c, f"/documents/{did}/document")
    text = _text(doc)
    for words in ("Associate photographer agreement", "Works with the studio Casey Nguyen", "Works as Associate photographer",
                  "Covers Weddings from May through October 2027", "Pay $425.00 per day, within 10 days after each wedding",
                  "Files handed over Within 2 days after each session", "You work with the studio as an associate photographer.",
                  "You transfer to the studio the copyright in every photo", "independent contractor", "Casey Nguyen, associate photographer for Lane Studio",
                  "You may not sell or license them", "for 12 months after", "SAMPLE wording"):
        assert words in text, words
    sig = doc.split('<div class="sig">', 1)[1]
    assert sig.index("Signed for the studio by Avery Lane") < sig.index("Casey Nguyen")
    assert 'href="mailto:casey%40example.net' in doc or 'href="mailto:casey@example.net' in doc
    _, pdf = _pdf_source(A, monkeypatch, c, f"/documents/{did}/document.pdf")
    text = _pdf_text(pdf)
    assert "Signed for the studio by Avery Lane" in text and "Casey Nguyen" in text and "$425.00 per day" in text
    _post(c, f"/documents/{did}/sent")
    _post(c, f"/documents/{did}/signed", signed_on="2026-01-02")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "sent"
    _post(c, f"/documents/{did}/signed", signed_on="2099-01-01")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "sent"
    _post(c, f"/documents/{did}/signed")
    assert _rows(A, "SELECT status, signed_source FROM documents WHERE id=?", (did,))[0] == dict(status="signed", signed_source="On paper")
    log = _audit(A)
    assert "Added a second shooter agreement, not tied to a session" in log
    assert "Marked the associate photographer agreement signed by Casey Nguyen, on paper" in log

    listing = _get(c, "/documents")
    standalone = listing.split('id="standalone"', 1)[1].split("</section>", 1)[0]
    assert f'href="/documents/{did}"' in standalone and "Casey Nguyen" in standalone

def test_a_change_after_the_studio_signed_takes_its_signature_off(studio):
    A, c = studio
    did = _new(c, "associate", person="2")
    assert _rows(A, "SELECT about_person, signer, signer_email FROM documents WHERE id=?", (did,))[0] == \
        dict(about_person=2, signer="Jordan Reyes", signer_email="jordan@example.com")
    _post(c, f"/documents/{did}/save", person="2", signer_name="Jordan Reyes", signer_email="", work="June 2027")
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{did}/sent")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "sent"
    _post(c, f"/documents/{did}/save", person="2", signer_name="Jordan Reyes", signer_email="", work="June and July 2027")
    row = _rows(A, "SELECT * FROM documents WHERE id=?", (did,))[0]
    assert row["studio_signed"] is None and row["studio_name"] == "" and row["sent"] is None and row["status"] == "needed"
    assert any(a.startswith("Changed the second shooter agreement: the studio's signature was taken off") for a in _audit(A))

    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{did}/save", person="2", signer_name="Jordan Reyes", signer_email="", work="June and July 2027")
    assert _rows(A, "SELECT studio_signed FROM documents WHERE id=?", (did,))[0]["studio_signed"]

    assert f'href="/documents/{did}"' in _get(c, "/client/2")
    assert did in [d["id"] for d in client_export_data(c, 2, environ_base=E).get("documents", [])]

def test_an_associate_agreement_on_a_session_shows_on_its_paperwork(studio):
    A, c = studio
    did = _new(c, "associate", sid="1")
    _post(c, f"/documents/{did}/save", person="2", signer_name="", signer_email="", pay="300", pay_per="per session")
    text = _text(_get(c, f"/documents/{did}/document"))
    assert "Covers The Family session on June 5, 2027 at Riverside Park" in text
    assert "You photograph the Family session on June 5, 2027 at Riverside Park for the studio." in text
    assert "Jordan Reyes" in text and "Alex Morgan" not in text
    stage = _get(c, "/c/1?s=1&show=paperwork")
    assert f'href="/documents/{did}"' in stage and "Second shooter agreement to sign" in stage
    assert 'id="more-paperwork"' in stage and "Add an addendum to the agreement" in stage and "Add a second shooter agreement" in stage
    edit = _get(c, "/session/1/edit")
    assert f'id="doc-{did}"' in edit and f'href="/documents/{did}"' in edit

    _post(c, f"/doc/{did}", cycle="1", **{"from": "needed"})
    _post(c, f"/doc/{did}", signed_on=A.today().isoformat())
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "needed"

def test_a_day_typed_in_a_second_shooter_agreement_keeps_its_capital(studio):

    A, c = studio
    did = _new(c, "associate", sid="1")
    _post(c, f"/documents/{did}/save", person="2", work="Saturday, January 16, 2027\nThe Harbor bake sale\nRiver Days")
    text = _text(_get(c, f"/documents/{did}/document"))
    assert "Saturday, January 16, 2027, the Harbor bake sale, and River Days for the studio" in text and "saturday" not in text

def test_the_wording_prints_sample_until_it_is_reviewed(studio):
    A, c = studio
    did = _new(c, "associate")
    assert "SAMPLE wording" in _get(c, f"/documents/{did}/document")
    page = _get(c, "/settings/wording/associate")
    assert "[CREDIT]" in page and 'id="w-type"' not in page
    _get(c, "/settings/wording/addendum")
    docs = _get(c, "/settings?tab=documents")
    assert "Addendum" in docs and "Second shooter or associate agreement" in docs
    _post(c, "/settings/review/associate", back="/")
    assert "SAMPLE wording" not in _get(c, f"/documents/{did}/document")
    import wording
    with A.app.test_request_context():
        assert A.setting("associate_text") == wording.STANDARD["associate"]
        assert not A.doc_reviewed("addendum")
    assert "Reviewed the second shooter or associate agreement wording" in _audit(A)

def test_the_extension_points_list_print_and_mark_documents_signed(studio, monkeypatch):
    A, c = studio
    add = _new(c, "addendum", sid="1")
    _post(c, f"/documents/{add}/save", hours="1")
    alone = _new(c, "associate", person="2")
    _post(c, f"/documents/{alone}/save", person="2", signer_name="", signer_email="", work="2027 season")
    with A.app.test_request_context():
        ctx = A.PluginContext("anyplugin")
        api = ctx.documents
        assert {k["key"] for k in api.kinds()} >= {"agreement", "release", "addendum", "associate"}
        got = api.signable(1)
        assert [d["kind"] for d in got] == ["agreement", "release", "addendum"]
        agr = got[0]
        assert agr["signers"] == [dict(name="Alex Morgan", email="alex@example.com", person_id=1, document_id=1, signed=False, minors=1)]
        assert got[2]["signers"][0]["name"] == "Alex Morgan" and got[2]["ready"]
        standalone = api.signable()
        assert [d["id"] for d in standalone] == [alone]
        assert standalone[0]["studio"]["signs"] and not standalone[0]["ready"]
        assert "Sign it for the studio first" in standalone[0]["waiting"]
        assert standalone[0]["signers"][0] == dict(name="Jordan Reyes", email="jordan@example.com", person_id=2,
                                                   document_id=alone, signed=False)

        p = api.printable(add)
        assert p["fingerprint"] == pagemark.says(p["html"]) and "Added time" in p["html"]
        with pytest.raises(ValueError):
            api.mark_signed(alone, "Signed at the studio")
        with pytest.raises(ValueError):
            api.mark_signed(add, "Signed at the studio", fingerprint="0" * 64)
        with pytest.raises(ValueError):
            api.mark_signed(add, "")
        assert api.printable(99999) is None and api.document(99999) is None
        done = api.mark_signed(add, "Signed at the studio", fingerprint=p["fingerprint"])
        assert done["status"] == "signed" and done["signed_source"] == "Signed at the studio"
        one = api.mark_signed(1, "Signed at the studio")
        assert one["status"] == "signed" and one["signers"][0]["signed"]
        A.db().commit()
    rows = {r["id"]: r for r in _rows(A, "SELECT id, status, signed_source FROM documents")}
    assert rows[add]["status"] == "signed" and rows[1]["status"] == "signed" and rows[1]["signed_source"] == "Signed at the studio"
    log = _audit(A)
    assert "Marked the addendum to the agreement signed by Alex Morgan (Signed at the studio)" in log
    assert "Marked the agreement signed by Alex Morgan (Signed at the studio)" in log
    assert _rows(A, "SELECT 1 FROM doc_snapshots WHERE kind='agreement' AND ref=1")

def test_the_agreement_and_release_print_through_the_extension_points_as_they_always_did(studio, monkeypatch):

    A, c = studio
    link = re.compile(r' <a href="[^"]*" target="_blank">Edit and review this (?:agreement|release) &rsaquo;</a>')
    for url, did in (("/session/1/agreement.pdf", 1), ("/doc/2/release.pdf", 2)):
        html, _ = _pdf_source(A, monkeypatch, c, url)
        assert link.search(html), url
        with A.app.test_request_context():
            assert A.DOCUMENTS_API.printable(did)["html"] == link.sub("", html), url
    _post(c, "/settings/review/agreement", type="family")
    _post(c, "/settings/review/release", type="family")
    for url, did in (("/session/1/agreement.pdf", 1), ("/doc/2/release.pdf", 2)):
        html, _ = _pdf_source(A, monkeypatch, c, url)
        with A.app.test_request_context():
            assert A.DOCUMENTS_API.printable(did)["html"] == html, url

    agr = _get(c, "/session/1/agreement")
    assert "Sign for the studio" not in agr and "Mark signed" in agr
    rel = _get(c, "/doc/2/release")
    assert "Sign for the studio" not in rel and "Robin Morgan" in rel

def test_a_signed_studio_document_makes_its_session_official(studio):
    A, c = studio
    _run(A, "DELETE FROM documents WHERE kind IN ('agreement', 'release')")
    _run(A, "DELETE FROM lines")
    _run(A, "INSERT INTO documents (id, session_id, kind, about_person, signer) VALUES (1, 1, 'agreement', 1, 'Alex Morgan')")
    did = _new(c, "addendum", sid="1")
    _post(c, f"/documents/{did}/save", hours="1")
    _post(c, f"/documents/{did}/signed")
    _run(A, "DELETE FROM documents WHERE kind='agreement'")
    with A.app.test_request_context():
        assert A.official_records(1) == ["a signed addendum"]
    c.post("/session/1/delete", environ_base=E)
    assert _rows(A, "SELECT archived FROM sessions WHERE id=1")[0]["archived"]
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "signed"

def test_a_deleted_session_brought_back_keeps_its_studio_documents(studio):
    A, c = studio
    _run(A, "DELETE FROM documents WHERE kind IN ('agreement', 'release')")
    _run(A, "UPDATE sessions SET stage='inquiry' WHERE id=1")
    did = _new(c, "associate", sid="1")
    _post(c, f"/documents/{did}/save", person="2", signer_name="", signer_email="", pay="300")
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    before = _rows(A, "SELECT * FROM documents WHERE id=?", (did,))[0]
    c.post("/session/1/delete", environ_base=E)
    assert not _rows(A, "SELECT 1 FROM documents WHERE id=?", (did,))
    c.post("/client/1/restore/1", environ_base=E)
    assert _rows(A, "SELECT * FROM documents WHERE id=?", (did,))[0] == before

def test_removing_a_person_or_purging_a_client_takes_their_documents_with_them(studio):
    A, c = studio
    kept = _new(c, "associate", person="2")
    _post(c, f"/documents/{kept}/save", person="2", signer_name="", signer_email="", work="2027 season")
    _post(c, f"/documents/{kept}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{kept}/signed")
    draft = _new(c, "associate", person="2")
    _run(A, "INSERT INTO people (id, household_id, name, role, email) VALUES (4, 2, 'Sam Reyes', 'adult', 'sam@example.com')")
    other = _new(c, "associate", person="4")
    c.post("/person/4", data={"delete": "1"}, environ_base=E)
    assert _rows(A, "SELECT about_person, signer, signer_email FROM documents WHERE id=?", (other,))[0] == \
        dict(about_person=None, signer="", signer_email="")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (kept,))[0]["status"] == "signed"
    c.post("/client/2/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert not _rows(A, "SELECT 1 FROM documents WHERE id IN (?, ?)", (kept, draft))
    assert _rows(A, "SELECT 1 FROM documents WHERE id=?", (other,))
    c.post(f"/documents/{other}/delete", environ_base=E)
    assert not _rows(A, "SELECT 1 FROM documents WHERE id=?", (other,))
    assert "Removed the second shooter agreement" in _audit(A)

def test_a_signed_document_is_never_removed(studio):
    A, c = studio
    did = _new(c, "addendum", sid="1")
    _post(c, f"/documents/{did}/save", other="Ten more minutes.")
    _post(c, f"/documents/{did}/signed")
    _post(c, f"/documents/{did}/delete")
    _post(c, f"/doc/{did}", delete="1")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "signed"
    _post(c, f"/documents/{did}/unsign")
    row = _rows(A, "SELECT * FROM documents WHERE id=?", (did,))[0]
    assert row["status"] == "sent" and row["signed_copy"] is None and "Ten more minutes" in row["old_copies"]
    assert "Marked the addendum to the agreement not signed; its signed copy is kept" in _audit(A)

def test_a_second_shooter_signing_is_not_the_client_agreeing(studio):

    A, c = studio
    _run(A, "DELETE FROM documents")
    _run(A, "UPDATE sessions SET stage='inquiry' WHERE id=1")
    did = _new(c, "associate", sid="1")
    _post(c, f"/documents/{did}/save", person="2", signer_name="", signer_email="", pay="300")
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{did}/signed")
    assert _rows(A, "SELECT status FROM documents WHERE id=?", (did,))[0]["status"] == "signed"
    assert [r["id"] for r in _rows(A, A.UNAGREED_SQL, ("family",))] == [1]
    _run(A, "INSERT INTO documents (session_id, kind, signer, status, signed) VALUES (1, 'agreement', 'Alex Morgan', 'signed', ?)",
         (A.today().isoformat(),))
    assert _rows(A, A.UNAGREED_SQL, ("family",)) == []

