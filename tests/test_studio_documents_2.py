import json
import re

import pytest

import pagemark
from test_studio_documents import (E, _audit, _get, _new, _pdf_source, _pdf_text, _post, _rows, _run, _text,
                                   calm_day, studio)

@pytest.fixture
def lab(studio):

    A, c = studio
    with A.app.test_request_context():
        A._save_rules(LICENSE_TYPES=["portrait", "event"])
    _run(A, "INSERT INTO households (id, name, company) VALUES (5, 'Dana Fox', 'Bright Dental')")
    _run(A, "INSERT INTO people (id, household_id, name, role, email) VALUES (5, 5, 'Dana Fox', 'adult', 'dana@bright.example')")
    _run(A, """INSERT INTO sessions (id, household_id, type, stage, shoot_date, stops)
               VALUES (5, 5, 'portrait', 'booked', '2027-03-02', 'Bright Dental office')""")
    _run(A, "INSERT INTO session_people (session_id, person_id) VALUES (5, 5)")
    _run(A, "INSERT INTO documents (id, session_id, kind, about_person, signer) VALUES (50, 5, 'agreement', 5, 'Dana Fox')")
    _run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (5, 'Team headshots', 900, 'fee')")
    with A.app.test_request_context():
        assert A.licensed(5) and not A.licensed(1)
    return A, c

def _letter(A, monkeypatch, c, sid):

    return _pdf_source(A, monkeypatch, c, f"/letters/{sid}/print-release.pdf")[0]

def _printable(A, did):
    with A.app.test_request_context():
        return A.DOCUMENTS_API.printable(did)

def _status(A, did):
    return _rows(A, "SELECT status, sent, studio_signed FROM documents WHERE id=?", (did,))[0]

def test_the_new_kinds_are_definitions_like_every_other():
    import studiodocs
    import wording
    k = studiodocs.KINDS
    assert {"license", "transfer", "vendor", "consent", "custom"} <= set(k) <= set(k) | set(studiodocs.NEW_KINDS)
    assert all(studiodocs.is_studio(key) for key in ("license", "transfer", "vendor", "consent", "custom"))
    assert (k["license"].signs, k["license"].studio_signs, k["license"].session) == ("client", True, "required")
    assert (k["transfer"].signs, k["transfer"].studio_signs, k["transfer"].session) == ("studio", True, "required")
    assert (k["vendor"].signs, k["vendor"].studio_signs, k["vendor"].session) == ("named", True, "optional")
    assert (k["consent"].signs, k["consent"].studio_signs, k["consent"].session) == ("subject", False, "required")
    assert (k["custom"].signs, k["custom"].session, k["custom"].wording) == ("chosen", "optional", None)
    assert k["license"].template == k["transfer"].template == "copyright_letter.html"
    assert k["license"].wording == "license" and k["transfer"].wording == "transfer"
    assert {"vendor", "consent"} <= set(wording.STANDARD) and {"vendor", "consent"} <= set(wording.LABELS)
    assert set(studiodocs.NOT_CLIENT) == {"associate", "vendor", "transfer"}

    vals, err = studiodocs.clean("consent", {"website": "1", "social": "", "contests": "on", "sneaky": "x"})
    assert not err and vals == dict(website=True, social=False, print=False, contests=True)
    assert studiodocs.studio_signs("custom", {"studio_signs": True}) and not studiodocs.studio_signs("custom", {})
    assert studiodocs.title("custom", {"title": "  Proof   approval "}) == "Proof approval"

def test_the_license_letter_never_changes_and_its_signable_copy_adds_only_the_signature_lines(lab, monkeypatch):
    A, c = lab
    letter = _letter(A, monkeypatch, c, 5)
    assert "Photo License" in letter and "Client&nbsp; Dana Fox, for Bright Dental" in letter
    did = _new(c, "license", sid="5")
    assert _rows(A, "SELECT kind, session_id FROM documents WHERE id=?", (did,))[0] == dict(kind="license", session_id=5)

    p = _printable(A, did)
    assert p["html"] == letter and p["fingerprint"] == pagemark.says(letter)
    assert p["signers"][0]["name"] == "Dana Fox" and p["signers"][0]["email"] == "dana@bright.example"
    assert p["studio"]["signs"] and not p["ready"] and "Sign it for the studio first" in p["waiting"]

    for step in ("sent", "signed"):
        _post(c, f"/documents/{did}/{step}")
    assert _status(A, did) == dict(status="needed", sent=None, studio_signed=None)
    with A.app.test_request_context(), pytest.raises(ValueError):
        A.DOCUMENTS_API.mark_signed(did, "Signed at the studio")
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    signed_html = _printable(A, did)["html"]
    head, tail = letter.split('<div class="sig">', 1), signed_html.split('<div class="sig">', 1)
    assert head[0] == tail[0]
    assert "Signed for the studio by Avery Lane" in tail[1] and "Client&nbsp; Dana Fox, for Bright Dental" in tail[1]
    assert _letter(A, monkeypatch, c, 5) == letter

    html, pdf = _pdf_source(A, monkeypatch, c, f"/documents/{did}/document.pdf")
    assert html == signed_html
    text = _pdf_text(pdf)
    assert "Photo License" in text and "SIGNED FOR THE STUDIO BY AVERY LANE" in text.upper() and "Dana Fox" in text
    window = _get(c, f"/documents/{did}/document")
    assert 'class="bar"' in window and "Mark sent" in window and "Your license" in window
    _post(c, f"/documents/{did}/sent")
    _post(c, f"/documents/{did}/signed")
    row = _rows(A, "SELECT * FROM documents WHERE id=?", (did,))[0]
    assert row["status"] == "signed" and row["signed_source"] == "On paper" and "Your license" in row["signed_copy"]
    log = _audit(A)
    assert "Added a photo license" in log and "Signed the photo license for the studio, as Avery Lane" in log
    assert "Marked the photo license signed by Dana Fox, on paper" in log

    with A.app.test_request_context():
        assert "license" not in [v for _, opts in A.new_doc_choices(5) for v, _ in opts]
    r = _post(c, "/documents/new", kind="license", sid="1")
    assert "/documents/" not in r.headers["Location"] and not _rows(A, "SELECT 1 FROM documents WHERE kind='license' AND session_id=1")

def test_a_license_waits_when_the_session_no_longer_licenses(lab):
    A, c = lab
    did = _new(c, "license", sid="5")
    with A.app.test_request_context():
        A._save_rules(LICENSE_TYPES=["event"])
    assert "receives the copyright, not a license" in _get(c, f"/documents/{did}")
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    _post(c, f"/documents/{did}/sent")
    assert _status(A, did)["sent"] is None

def test_the_copyright_transfer_is_signed_by_the_studio_alone(lab, monkeypatch):
    A, c = lab
    letter = _letter(A, monkeypatch, c, 1)
    assert "Copyright Transfer" in letter and "Client&nbsp; Alex Morgan" in letter
    did = _new(c, "transfer", sid="1")
    p = _printable(A, did)
    assert p["signers"] == [] and p["studio"]["signs"] and "Sign it for the studio first" in p["waiting"]
    assert p["html"].split('<div class="sig">', 1)[0] == letter.split('<div class="sig">', 1)[0]
    _post(c, f"/documents/{did}/signed")
    assert _status(A, did)["status"] == "needed"
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    page = _get(c, f"/documents/{did}")
    assert "The studio alone, as the copyright owner" in page and "Mark signed" in page
    html, pdf = _pdf_source(A, monkeypatch, c, f"/documents/{did}/document.pdf")
    sig = html.split('<div class="sig">', 1)[1]
    assert "Signed for the studio by Avery Lane" in sig and "Client" not in sig
    assert "transfers to you all copyright" in html and "SIGNED FOR THE STUDIO BY AVERY LANE" in _pdf_text(pdf).upper()
    _post(c, f"/documents/{did}/signed")
    row = _rows(A, "SELECT * FROM documents WHERE id=?", (did,))[0]
    assert row["status"] == "signed" and row["signed_copy"]
    assert "Marked the copyright transfer signed, on paper" in _audit(A)
    assert _letter(A, monkeypatch, c, 1) == letter

    _run(A, "INSERT INTO settings (key, value) VALUES ('transfer_text', '# Changed\nOther words.')")
    assert "Other words" not in _get(c, f"/documents/{did}/document") and "Other words" in _letter(A, monkeypatch, c, 1)
    with A.app.test_request_context():
        assert "a signed copyright transfer" in A.official_records(1)

def test_the_paperwork_offers_whichever_letter_the_client_receives(lab):
    A, c = lab
    with A.app.test_request_context():
        on_family = [v for _, opts in A.new_doc_choices(1) for v, _ in opts]
        on_business = [v for _, opts in A.new_doc_choices(5) for v, _ in opts]
        alone = [v for _, opts in A.new_doc_choices() for v, _ in opts]
    assert "transfer" in on_family and "license" not in on_family and "consent" in on_family
    assert "license" in on_business and "transfer" not in on_business
    assert not {"license", "transfer", "consent", "addendum"} & set(alone) and {"associate", "vendor", "custom"} <= set(alone)
    edit = _get(c, "/session/1/edit")
    assert 'id="new-studio-doc"' in edit and "Copyright transfer, signed by the studio" in edit and "Custom document" in edit
    assert "Add another studio document" in _get(c, "/c/1?s=1&show=paperwork")

def test_a_vendor_agreement_end_to_end(lab, monkeypatch):
    A, c = lab
    did = _new(c, "vendor", sid="1")
    assert "First, name who signs it." in _get(c, f"/documents/{did}")
    _post(c, f"/documents/{did}/save", person="", signer_name="Pat Lee", signer_email="pat@bloom.example", business="",
          photos="all the photos from the session", web="1", credit="", takedown_days="5")
    assert "Fill in their business first." in _get(c, f"/documents/{did}")
    _post(c, f"/documents/{did}/save", person="", signer_name="Pat Lee", signer_email="pat@bloom.example",
          business="Bloom and Stem", photos="a chosen set", chosen="", web="1", credit="", takedown_days="5")
    assert "Say which photos they receive first." in _get(c, f"/documents/{did}")
    _post(c, f"/documents/{did}/save", person="", signer_name="Pat Lee", signer_email="pat@bloom.example",
          business="Bloom and Stem", photos="a chosen set", chosen="The ceremony flowers and the table settings",
          credit="", takedown_days="5")
    assert "Choose at least one way they may use the photos first." in _get(c, f"/documents/{did}")
    _post(c, f"/documents/{did}/save", person="", signer_name="Pat Lee", signer_email="pat@bloom.example",
          business="Bloom and Stem", photos="a chosen set", chosen="The ceremony flowers and the table settings",
          web="1", print="1", credit="", takedown_days="5", agreed="1")
    vals = json.loads(_rows(A, "SELECT fields FROM documents WHERE id=?", (did,))[0]["fields"])
    assert vals["web"] is True and vals["print"] is True and vals["contests"] is False and vals["takedown_days"] == 5
    assert not _rows(A, "SELECT 1 FROM people WHERE name='Pat Lee'")
    _post(c, f"/documents/{did}/sent")
    assert _status(A, did)["sent"] is None
    _post(c, f"/documents/{did}/studio-sign", studio_name="Avery Lane")
    doc = _get(c, f"/documents/{did}/document")
    text = _text(doc)
    for words in ("Vendor image-sharing agreement", "Vendor Bloom and Stem", "Signs for the vendor Pat Lee",
                  "Photos The ceremony flowers and the table settings", "Contests No", "Credit line Photo: Lane Studio",
                  "Taken down within 5 days", 'between Avery Lane, working through Lane Studio ("the studio") and Pat Lee, for Bloom and Stem',
                  "on your business's website and social media and in your printed marketing",
                  "You may not enter them in contests or awards.", "You may not sell the photos or license them",
                  "no filters, retouching, or changes to their color", "keep a photo private",
                  "within 5 days of being asked", "SAMPLE wording"):
        assert words in text, words
    sig = doc.split('<div class="sig">', 1)[1]
    assert sig.index("Signed for the studio by Avery Lane") < sig.index("Pat Lee")
    assert 'href="mailto:pat%40bloom.example' in doc or 'href="mailto:pat@bloom.example' in doc
    _, pdf = _pdf_source(A, monkeypatch, c, f"/documents/{did}/document.pdf")
    assert "Bloom and Stem" in _pdf_text(pdf) and "Signed for the studio by Avery Lane" in _pdf_text(pdf)
    _post(c, f"/documents/{did}/sent")
    _post(c, f"/documents/{did}/signed")
    assert _status(A, did)["status"] == "signed"
    log = _audit(A)
    assert "Added a vendor image-sharing agreement" in log
    assert "Marked the vendor image-sharing agreement signed by Pat Lee, on paper" in log

    assert "[TAKEDOWN DAYS]" in _get(c, "/settings/wording/vendor")
    assert "Vendor image-sharing agreement" in _get(c, "/settings?tab=documents")
    _post(c, "/settings/review/vendor", back="/")
    vid = _new(c, "vendor")
    assert "SAMPLE wording" not in _get(c, f"/documents/{vid}/document")

    _post(c, f"/documents/{vid}/save", person="2", signer_name="", signer_email="", business="Reyes Events", web="1",
          takedown_days="7")

    page = _get(c, f"/documents/{vid}")
    assert "Describe the photos they receive under The photos, in words, first." in page
    assert 'name="photos"' not in page and "All the photos from the session" not in page and 'name="chosen"' in page
    standalone = _get(c, "/documents").split('id="standalone"', 1)[1].split("</section>", 1)[0]
    assert f'href="/documents/{vid}"' in standalone and "Jordan Reyes" in standalone

def test_consent_for_each_person_a_parent_or_guardian_for_a_minor(lab, monkeypatch):
    A, c = lab
    r = _post(c, "/documents/new", kind="consent", sid="1")
    assert r.status_code == 302 and "#paperwork" in r.headers["Location"]
    rows = {r_["about_person"]: r_ for r_ in _rows(A, "SELECT * FROM documents WHERE kind='consent' AND session_id=1")}
    assert set(rows) == {1, 3}
    robin = rows[3]["id"]
    with A.app.test_request_context():
        assert A.sdoc_signers(A.sdoc(robin))[0]["name"] == "Alex Morgan"
    _post(c, f"/documents/{robin}/save", signer_name="", signer_email="", website="1", social="", print="1", contests="")
    text = _text(_get(c, f"/documents/{robin}/document"))
    for words in ("Portfolio and social media consent", "Photographed Robin Morgan", "Signed by Alex Morgan, parent or guardian",
                  "On social media No", "In print and on display Yes", "On the photographer's website and portfolio: yes.",
                  "On social media: no.", "change your mind at any time, for future use", "Robin Morgan is under 18",
                  "parent or legal guardian", "SAMPLE wording"):
        assert words in text, words
    page = _get(c, f"/documents/{robin}")
    assert "Portfolio and social media consent for Robin Morgan" in page and "Sign for the studio" not in page

    _post(c, f"/documents/{robin}/sent")
    _post(c, f"/documents/{robin}/signed")
    assert _status(A, robin)["status"] == "signed"
    assert "Marked the portfolio and social media consent for Robin Morgan signed by Alex Morgan, on paper" in _audit(A)

    _run(A, "INSERT INTO people (id, household_id, name, role, is_minor) VALUES (7, 2, 'Kai Reyes', 'child', 1)")
    _run(A, "UPDATE people SET role='adult' WHERE id=2")
    _run(A, """INSERT INTO sessions (id, household_id, type, stage, shoot_date) VALUES (7, 2, 'family', 'booked', '2027-08-01')""")
    _run(A, "INSERT INTO session_people (session_id, person_id) VALUES (7, 7)")
    kai = _new(c, "consent", sid="7", person="7")
    assert "Kai Reyes is a minor: add a parent or guardian" in _get(c, f"/documents/{kai}")
    _post(c, f"/documents/{kai}/sent")
    assert _status(A, kai)["sent"] is None
    _post(c, f"/documents/{kai}/save", signer_name="Sam Ortiz", signer_email="sam@example.org", social="1")
    with A.app.test_request_context():
        assert A.sdoc_signers(A.sdoc(kai)) == [dict(name="Sam Ortiz", email="sam@example.org", person_id=None,
                                                    document_id=kai, signed=False)]
    _post(c, f"/documents/{kai}/sent")
    assert _status(A, kai)["status"] == "sent"

    r = _post(c, "/documents/new", kind="consent", sid="1")
    assert len(_rows(A, "SELECT 1 FROM documents WHERE kind='consent' AND session_id=1")) == 2
    with A.app.test_request_context():
        assert A.sdoc_signers(A.sdoc(rows[1]["id"]))[0]["name"] == "Alex Morgan"

    _run(A, "INSERT INTO people (id, household_id, name, role) VALUES (8, 1, 'Lee Morgan', 'adult')")
    lee = _new(c, "consent", sid="1", person="8")
    c.post("/person/8", data={"delete": "1"}, environ_base=E)
    assert not _rows(A, "SELECT 1 FROM documents WHERE id=?", (lee,))

def test_a_custom_document_from_a_sample_fills_its_fields_on_a_session(lab, monkeypatch):
    import wording
    A, c = lab
    r = _post(c, "/documents/new", kind="custom:sample:publication", sid="1")
    did = int(r.headers["Location"].rsplit("/", 1)[1])
    page = _get(c, f"/documents/{did}")
    assert wording.CUSTOM_SCOPE in page
    assert "wills and trusts, divorce and other family law papers, or court papers" in wording.CUSTOM_SCOPE
    assert wording.CUSTOM_SCOPE not in _get(c, f"/documents/{did}")
    row = _rows(A, "SELECT * FROM documents WHERE id=?", (did,))[0]
    vals = json.loads(row["fields"])
    assert vals["title"] == "Publication consent" and vals["signs"] == "client" and "[SIGNER]" in vals["text"]
    text = _text(_get(c, f"/documents/{did}/document"))
    assert 'This is between Alex Morgan ("you") and Avery Lane, working through Lane Studio ("the photographer").' in text
    assert "photos from the Family session on June 5, 2027" in text and "SAMPLE wording" in text

    words = _get(c, f"/documents/{did}/wording")
    for part in ("Always", "When it is tied to a session", "Whoever signs it", "[SIGNER]", "[PRICE]", "[LAW]",
                 "Start from a sample", 'id="w-text"'):
        assert part in words, part
    _post(c, f"/documents/{did}/wording", text="# Terms\n[CLIENT] pays [PRICE] with a [DEPOSIT] deposit.\n\n# Law\nThe law of [LAW] applies.\x07")
    text = _text(_get(c, f"/documents/{did}/document"))
    assert "Alex Morgan pays $400.00 with a $" in text and "The law of the place where I do business applies." in text
    assert "\x07" not in json.loads(_rows(A, "SELECT fields FROM documents WHERE id=?", (did,))[0]["fields"])["text"]

    _post(c, f"/documents/{did}/review")
    assert "SAMPLE wording" not in _get(c, f"/documents/{did}/document")
    assert "Reviewed the wording of the Publication consent" in _audit(A)
    other = _new(c, "custom:sample:publication", sid="1")
    assert "SAMPLE wording" in _get(c, f"/documents/{other}/document")

    p = _printable(A, did)
    assert p["kind"] == "custom" and p["html"] and p["fingerprint"] == pagemark.says(p["html"])
    assert p["signers"][0]["name"] == "Alex Morgan" and p["ready"] and not p["studio"]["signs"]
    with A.app.test_request_context():
        done = A.DOCUMENTS_API.mark_signed(did, "Signed at the studio", fingerprint=p["fingerprint"])
        A.db().commit()
    assert done["status"] == "signed"
    _post(c, f"/documents/{did}/wording", text="# New\nChanged after signing.")
    assert "Changed after signing" not in _rows(A, "SELECT fields FROM documents WHERE id=?", (did,))[0]["fields"]

def test_an_unknown_or_unfillable_field_blocks_sending_printing_and_signing(lab, monkeypatch):
    A, c = lab
    did = _new(c, "custom")
    assert json.loads(_rows(A, "SELECT fields FROM documents WHERE id=?", (did,))[0]["fields"])["signs"] == "named"
    _post(c, f"/documents/{did}/save", title="Studio rental terms", person="2", signer_name="", signer_email="")
    _post(c, f"/documents/{did}/wording", text="# Rental\n[SIGNER] rents the studio for [PRICE] under [PHOTOGRAPHR].")
    page = _get(c, f"/documents/{did}")
    assert "[PRICE] fills in only on a document tied to a session." in page
    assert "[PHOTOGRAPHR] is not a field the app knows" in page
    _post(c, f"/documents/{did}/sent")
    _post(c, f"/documents/{did}/signed")
    assert _status(A, did)["status"] == "needed" and _status(A, did)["sent"] is None
    r = c.get(f"/documents/{did}/document.pdf", environ_base=E)
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/documents/{did}/document")
    assert "Not final." in _get(c, f"/documents/{did}/document")
    p = _printable(A, did)
    assert p["html"] is None and p["fingerprint"] is None and "[PRICE]" in p["waiting"] and not p["ready"]
    with A.app.test_request_context():
        with pytest.raises(ValueError, match=r"\[PRICE\]"):
            A.DOCUMENTS_API.mark_signed(did, "Signed at the studio", fingerprint="0" * 64)
        with pytest.raises(ValueError, match=r"\[PRICE\]"):
            A.DOCUMENTS_API.mark_signed(did, "Signed at the studio")
    _post(c, f"/documents/{did}/wording", text="# Rental\n[SIGNER] rents the studio from [PHOTOGRAPHER]. The law of [LAW] applies.")
    assert _printable(A, did)["html"] and "Jordan Reyes rents the studio from Avery Lane" in _text(_get(c, f"/documents/{did}/document"))
    _, pdf = _pdf_source(A, monkeypatch, c, f"/documents/{did}/document.pdf")
    assert "Jordan Reyes rents the studio" in _pdf_text(pdf)

def test_a_custom_document_is_the_start_of_the_next_one(lab):
    A, c = lab
    first = _new(c, "custom", sid="1")
    page = _get(c, f"/documents/{first}")
    assert "Write what is agreed first. It still says" in page and "Write the text" in page and "Mark sent" not in page
    _post(c, f"/documents/{first}/save", title="Album approval", signs="client", studio_signs="1")
    _post(c, f"/documents/{first}/wording", text="# Approval\n[SIGNER] approves the album for the [SESSION].")
    _post(c, f"/documents/{first}/review")
    _post(c, f"/documents/{first}/studio-sign", studio_name="Avery Lane")
    with A.app.test_request_context():
        offered = dict(o for _, opts in A.new_doc_choices() for o in opts)
    assert offered.get(f"custom:{first}") == "Custom document: from your Album approval"
    again = _new(c, f"custom:{first}", sid="5")
    vals = json.loads(_rows(A, "SELECT fields FROM documents WHERE id=?", (again,))[0]["fields"])
    assert vals["title"] == "Album approval" and "[SIGNER] approves the album" in vals["text"]
    assert vals["signs"] == "client" and vals["studio_signs"] is True and "reviewed" not in vals
    row = _rows(A, "SELECT studio_signed, status FROM documents WHERE id=?", (again,))[0]
    assert row["studio_signed"] is None and row["status"] == "needed"
    assert "Dana Fox approves the album for the" in _text(_get(c, f"/documents/{again}/document"))

    assert "Sign it for the studio first" in _get(c, f"/documents/{again}")
    _post(c, f"/documents/{first}/wording", text="# Approval\n[SIGNER] approves the album and its cover.")
    assert _rows(A, "SELECT studio_signed FROM documents WHERE id=?", (first,))[0]["studio_signed"] is None
    assert any(a.startswith("Changed the wording of the Album approval: the studio's signature was taken off") for a in _audit(A))

    alone = _new(c, f"custom:{first}")
    assert json.loads(_rows(A, "SELECT fields FROM documents WHERE id=?", (alone,))[0]["fields"])["signs"] == "named"

def test_a_custom_document_is_text_only(lab):
    A, c = lab
    did = _new(c, "custom")
    r = c.post(f"/documents/{did}/wording", data={"text": ""}, environ_base=E)
    assert r.status_code == 302
    assert json.loads(_rows(A, "SELECT fields FROM documents WHERE id=?", (did,))[0]["fields"])["text"].strip()
    form = _get(c, f"/documents/{did}/wording").split('<div class="wording">', 1)[1]
    assert 'type="file"' not in form and "multipart" not in form and "<textarea" in form
    assert c.get("/settings/wording/custom", environ_base=E).status_code == 404

def test_ctx_documents_gives_every_new_kind_with_its_page_and_fingerprint(lab):
    A, c = lab
    made = {"license": _new(c, "license", sid="5"), "transfer": _new(c, "transfer", sid="1"),
            "vendor": _new(c, "vendor", sid="1"), "custom": _new(c, "custom:sample:approval", sid="1")}
    _post(c, "/documents/new", kind="consent", sid="1", person="3")
    made["consent"] = _rows(A, "SELECT id FROM documents WHERE kind='consent'")[0]["id"]
    with A.app.test_request_context():
        api = A.PluginContext("anyplugin").documents
        kinds = {k["key"]: k for k in api.kinds()}
        assert {"license", "transfer", "vendor", "consent", "custom"} <= set(kinds)
        assert kinds["transfer"]["signs"] == "studio" and kinds["custom"]["signs"] == "chosen"
        assert not kinds["custom"]["builtin"] and kinds["agreement"]["builtin"]
        listed = {d["kind"]: d for d in api.signable(1) + api.signable(5)}
        for kind, did in made.items():
            assert listed[kind]["id"] == did, kind
            p = api.printable(did)
            assert p["kind"] == kind and p["html"] and p["fingerprint"].startswith("says1:"), kind
            assert p["fingerprint"] == pagemark.says(p["html"])
            assert api.document(did)["href"] == f"/documents/{did}/document"

def test_upgrade_side_wording_and_settings_carry_the_new_documents(lab):
    A, c = lab
    import settings_io
    assert {"vendor_text", "consent_text"} <= set(settings_io.SETTING_KEYS)
    docs = _get(c, "/settings?tab=documents")
    assert "Portfolio and social media consent" in docs and "Vendor image-sharing agreement" in docs
    assert "[CHOICES]" in _get(c, "/settings/wording/consent")

