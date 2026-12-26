import html
import json
import os
import re
import shutil
import sys
import time
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import as_printed, fresh_modules

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "db-1.9.0"
FILES = ("crm.db", "keyring.json", "deletions.json", "doc-numbers.json", "ntfy.json")
PASSWORD = "river stone lamp harbor tulip"
TOTP_SECRET = "JBSWY3DPEHPK3PXP"
E = {"REMOTE_ADDR": "127.0.0.1"}
NEW_COLUMNS = {"fields", "signer_email", "studio_name", "studio_signed", "signed_source", "signed_copy", "old_copies",
               "created"}
DAY = date(2026, 12, 11)

def _open_studio(tmp_path, monkeypatch):
    for name in FILES:
        shutil.copyfile(FIXTURE / name, tmp_path / name)
    for d in ("photos", "vault"):
        shutil.copytree(FIXTURE / d, tmp_path / d)
    (tmp_path / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(tmp_path / "vault")}}))
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries"), ("CRM_SITE_ROOT", "site")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.delenv("CRM_KEYRING", raising=False)
    monkeypatch.delenv("CRM_PHOTO_FOLDERS", raising=False)
    freeze_clock(monkeypatch, on=DAY)
    fresh_modules()
    import app as A
    from vault import backup as B
    monkeypatch.setattr(B, "sealed_backup", lambda *a, **kw: None)
    from helpers import HttpsClient
    A.app.test_client_class = HttpsClient
    return A, A.app.test_client()

def _sql(A, q, args=()):
    con = A.connect()
    try:
        return con.execute(q, args).fetchall()
    finally:
        con.close()

def _sign_in(A, c, at):
    import auth
    r = c.post("/login", data=dict(email="owner@example.com", password=PASSWORD), environ_base=E)
    assert r.status_code in (200, 302), r.get_data(as_text=True)[:300]
    r = c.post("/login/2fa", data=dict(code=auth.totp(TOTP_SECRET, at=at)), environ_base=E)
    assert r.status_code == 302 and "/security" not in r.location, r.location
    assert c.get("/", environ_base=E).status_code == 200

def test_the_fixture_is_a_1_9_0_database():
    assert (FIXTURE / "crm.db").read_bytes()[:16] != b"SQLite format 3\x00"
    assert all((FIXTURE / n).is_file() for n in FILES)
    printed = json.loads((FIXTURE / "documents-1.9.0.json").read_text())
    assert sum(k.endswith("/agreement.pdf") for k in printed) == 3 and sum(k.endswith("/release.pdf") for k in printed) == 3

def test_the_studio_updates_and_keeps_every_document_as_it_was(tmp_path, monkeypatch):
    A, c = _open_studio(tmp_path, monkeypatch)
    _sign_in(A, c, time.time() + 30)
    version = (Path(__file__).resolve().parent.parent / "VERSION").read_text().strip()
    assert _sql(A, "SELECT value FROM settings WHERE key='app_version'")[0][0] == version
    assert _sql(A, "PRAGMA user_version")[0][0] == A.SCHEMA_VERSION == 15
    cols = {r[1] for r in _sql(A, "PRAGMA table_info(documents)")}
    assert NEW_COLUMNS <= cols
    assert _sql(A, "SELECT 1 FROM sqlite_master WHERE type='index' AND name='documents_kind'")
    rows = _sql(A, "SELECT kind, status, fields, signer_email, studio_signed, signed_source, signed_copy, old_copies "
                   "FROM documents")
    assert rows and {r[0] for r in rows} == {"agreement", "release"}
    assert all(r[2:] == ("{}", "", None, "", None, "[]") for r in rows)
    assert any(r[1] == "signed" for r in rows)

    assert c.get("/documents", environ_base=E).status_code == 200
    nav = c.get("/", environ_base=E).get_data(as_text=True).split('<nav class="sections"', 1)[1].split("</nav>", 1)[0]
    assert "/documents" in nav

@pytest.mark.parametrize("marked", [True, False])
def test_its_agreements_and_releases_print_as_1_9_0_printed_them(tmp_path, monkeypatch, marked):

    A, c = _open_studio(tmp_path, monkeypatch)
    if not marked:
        import datakey
        import db
        con = db.connect(tmp_path / "crm.db", key=datakey.unwrap_password(PASSWORD, tmp_path / "keyring.json"))
        con.execute("UPDATE documents SET sent=NULL, status='needed' WHERE status!='signed'")
        con.commit()
        con.close()
    _sign_in(A, c, time.time() + 30)
    printed = json.loads((FIXTURE / "documents-1.9.0.json").read_text())
    got = []
    real = A.html_pdf
    monkeypatch.setattr(A, "html_pdf", lambda html, name: (got.append(html), real(html, name))[1])
    for url, html in printed.items():
        got.clear()
        r = c.get(url, environ_base=E)
        assert r.status_code == 200 and r.data[:5] == b"%PDF-", url
        assert as_printed(got[0]) == as_printed(html), url

def test_an_agreement_from_before_2_0_keeps_its_deposit_words_when_it_goes_out_from_2_0(tmp_path, monkeypatch):

    A, c = _open_studio(tmp_path, monkeypatch)
    _sign_in(A, c, time.time() + 30)
    want = json.loads((FIXTURE / "documents-1.9.0.json").read_text())["/session/16/agreement.pdf"]
    assert "due when you sign" in want
    with A.app.test_request_context():
        assert not A.agreement_out(16) and A.agreement_ctx(16)["deposit_in"]
    got = []
    real = A.html_pdf
    monkeypatch.setattr(A, "html_pdf", lambda h, name: (got.append(h), real(h, name))[1])
    page = c.get("/session/16/agreement", environ_base=E).get_data(as_text=True)
    form = re.search(r'<form method="post" action="([^"]+)" class="ui-action marksent">(.*?)</form>', page, re.S)
    fields = {re.search(r'name="([^"]+)"', t)[1]: html.unescape((re.search(r'value="([^"]*)"', t) or [0, ""])[1])
              for t in re.findall(r"<input[^>]+>", form[2]) if "name=" in t}
    assert "Mark sent" in form[2]
    assert c.post(html.unescape(form[1]), data=fields, environ_base=E).status_code in (200, 302)
    with A.app.test_request_context():
        assert A.agreement_out(16)
    assert c.get("/session/16/agreement.pdf", environ_base=E).status_code == 200 and as_printed(got[-1]) == as_printed(want)

def test_its_license_and_transfer_letters_print_as_1_9_0_printed_them(tmp_path, monkeypatch):

    A, c = _open_studio(tmp_path, monkeypatch)
    _sign_in(A, c, time.time() + 30)
    printed = json.loads((FIXTURE / "letters-1.9.0.json").read_text())
    assert len(printed) == len(_sql(A, "SELECT id FROM sessions"))
    assert {v["name"].split("-")[0] for v in printed.values()} == {"photo", "copyright"}
    got = []
    real = A.html_pdf
    monkeypatch.setattr(A, "html_pdf", lambda html, name: (got.append((html, name)), real(html, name))[1])
    for url, want in printed.items():
        got.clear()
        r = c.get(url, environ_base=E)
        assert r.status_code == 200 and r.data[:5] == b"%PDF-", url
        assert (as_printed(got[0][0]), got[0][1]) == (as_printed(want["html"]), want["name"]), url

def test_its_quotes_print_as_1_9_0_printed_them(tmp_path, monkeypatch):

    import re
    A, c = _open_studio(tmp_path, monkeypatch)
    _sign_in(A, c, time.time() + 30)
    printed = json.loads((FIXTURE / "quotes-1.9.0.json").read_text())
    assert len(printed) == len(_sql(A, "SELECT id FROM quote_versions")) > 0
    got = []
    real = A.html_pdf
    monkeypatch.setattr(A, "html_pdf", lambda html, name: (got.append((html, name)), real(html, name))[1])
    for url, want in printed.items():
        got.clear()
        r = c.get(url, environ_base=E)
        assert r.status_code == 200 and r.data[:5] == b"%PDF-", url
        assert (as_printed(got[0][0]), got[0][1]) == (as_printed(want["html"]), want["name"]), url

    vid, sid = _sql(A, "SELECT id, session_id FROM quote_versions ORDER BY id DESC LIMIT 1")[0]
    r = c.post("/documents/new", data=dict(kind=f"quote:{vid}", sid=str(sid)), environ_base=E)
    assert r.status_code == 302 and "/documents/" in r.headers["Location"], r.headers.get("Location")
    did = int(r.headers["Location"].rsplit("/", 1)[1])
    lines = re.compile(r"<h2>Acceptance</h2>.*?</div></div>", re.S)
    want = printed[f"/quote/{vid}.pdf"]["html"]
    got.clear()
    c.get(f"/documents/{did}/document.pdf", environ_base=E)
    assert as_printed(lines.sub("", got[0][0])) == as_printed(want)

    with A.app.test_request_context():
        acc = A.DOCUMENTS_API.printable(did)["html"]
    link = re.compile(r' <a href="[^"]*" target="_blank">Edit and review this wording &rsaquo;</a>')
    assert as_printed(lines.sub("", acc)) == as_printed(link.sub("", want))
    got.clear()
    c.get(f"/quote/{vid}.pdf", environ_base=E)
    assert as_printed(got[0][0]) == as_printed(printed[f"/quote/{vid}.pdf"]["html"])

def test_an_upgraded_studio_makes_and_signs_every_new_document(tmp_path, monkeypatch):

    A, c = _open_studio(tmp_path, monkeypatch)
    _sign_in(A, c, time.time() + 30)
    printed = json.loads((FIXTURE / "letters-1.9.0.json").read_text())
    with A.app.test_request_context():
        lic_sid = next(r[0] for r in _sql(A, "SELECT id FROM sessions WHERE event_id IS NULL ORDER BY id") if A.licensed(r[0]))
        tr_sid = next(r[0] for r in _sql(A, "SELECT id FROM sessions WHERE event_id IS NULL ORDER BY id") if not A.licensed(r[0]))

    def new(**data):
        r = c.post("/documents/new", data=data, environ_base=E)
        assert r.status_code == 302, data
        return r.headers["Location"]

    made = {}
    for kind, sid in (("license", lic_sid), ("transfer", tr_sid), ("vendor", tr_sid), ("custom:sample:approval", tr_sid)):
        made[kind.split(":")[0]] = int(new(kind=kind, sid=str(sid)).rsplit("/", 1)[1])
    new(kind="consent", sid=str(tr_sid))
    new(kind="waiver", sid=str(tr_sid))
    consents = [r[0] for r in _sql(A, "SELECT id FROM documents WHERE kind IN ('consent', 'waiver') AND session_id=?",
                                   (tr_sid,))]
    assert consents and {r[0] for r in _sql(A, "SELECT kind FROM documents WHERE id IN (%s)" % ",".join(
        str(d) for d in consents))} == {"consent", "waiver"}
    for did in consents:
        c.post(f"/documents/{did}/save", data=dict(website="1", terrain="1", activity="A walk on the dunes"),
               environ_base=E)

    with A.app.test_request_context():
        q_sid = next(r[0] for r in _sql(A, """SELECT session_id FROM quote_versions v WHERE id=(SELECT MAX(id)
                     FROM quote_versions WHERE session_id=v.session_id) ORDER BY id""")
                     if not A.acceptance_waiting(dict(kind="quote", session_id=r[0], fields=json.dumps(dict(
                         quote=_sql(A, "SELECT MAX(id) FROM quote_versions WHERE session_id=?", (r[0],))[0][0])))))
    made["quote"] = int(new(kind="quote", sid=str(q_sid)).rsplit("/", 1)[1])
    c.post(f"/documents/{made['vendor']}/save", data=dict(person="", signer_name="Pat Lee", signer_email="pat@example.org",
                                                         business="Bloom and Stem", web="1", takedown_days="7", agreed="1",
                                                         photos="all the photos from the session"), environ_base=E)
    for kind in ("license", "transfer", "vendor"):
        c.post(f"/documents/{made[kind]}/studio-sign", data=dict(studio_name="Avery Marsh"), environ_base=E)
    for did in list(made.values()) + consents:
        r = c.get(f"/documents/{did}/document.pdf", environ_base=E)
        assert r.status_code == 200 and r.data[:5] == b"%PDF-", did
        c.post(f"/documents/{did}/signed", environ_base=E)
    assert {r[0] for r in _sql(A, "SELECT status FROM documents WHERE id IN (%s)" % ",".join(
        str(d) for d in list(made.values()) + consents))} == {"signed"}
    with A.app.test_request_context():
        for did in made.values():
            p = A.DOCUMENTS_API.printable(did)
            assert p["html"] and p["fingerprint"].startswith("says1:") and p["status"] == "signed", did
    got = []
    real = A.html_pdf
    monkeypatch.setattr(A, "html_pdf", lambda html, name: (got.append(html), real(html, name))[1])
    for sid in (lic_sid, tr_sid):
        got.clear()
        url = f"/letters/{sid}/print-release.pdf"
        assert c.get(url, environ_base=E).status_code == 200
        assert as_printed(got[0]) == as_printed(printed[url]["html"]), url

def test_a_person_removed_after_the_update_is_found_by_a_later_purge(tmp_path, monkeypatch):

    A, c = _open_studio(tmp_path, monkeypatch)
    _sign_in(A, c, time.time() + 30)
    assert not _sql(A, "SELECT 1 FROM removed_signers")
    assert not _sql(A, "SELECT 1 FROM documents WHERE kind NOT IN ('agreement', 'release', 'other')")
    con = A.connect()
    con.execute("INSERT INTO households (id, name) VALUES (900, 'Casey Lee')")
    con.execute("INSERT INTO people (id, household_id, name, role, email) VALUES (900, 900, 'Casey Lee', 'adult', 'casey@example.net')")
    con.commit()
    con.close()
    r = c.post("/documents/new", data={"kind": "associate", "person": "900"}, environ_base=E)
    did = int(r.headers["Location"].rsplit("/", 1)[1])
    c.post(f"/documents/{did}/save", data=dict(person="900", signer_name="", signer_email="", role="second shooter", pay="300",
                                              pay_per="per session", work="The 2027 season"), environ_base=E)
    c.post(f"/documents/{did}/studio-sign", data={"studio_name": "Pat Owner"}, environ_base=E)
    c.post(f"/documents/{did}/signed", data={}, environ_base=E)
    assert _sql(A, "SELECT status FROM documents WHERE id=?", (did,))[0][0] == "signed"
    c.post("/person/900", data={"delete": "1"}, environ_base=E)
    c.post("/client/900/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert not _sql(A, "SELECT 1 FROM documents WHERE id=?", (did,)) and not _sql(A, "SELECT 1 FROM households WHERE id=900")

