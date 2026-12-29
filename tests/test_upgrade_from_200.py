import json
import os
import shutil
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import as_printed, fresh_modules

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "db-2.0.0"
FILES = ("crm.db", "keyring.json", "deletions.json", "doc-numbers.json", "ntfy.json")
PASSWORD = "river stone lamp harbor tulip"
TOTP_SECRET = "JBSWY3DPEHPK3PXP"
E = {"REMOTE_ADDR": "127.0.0.1"}
DAY = date(2026, 12, 11)
KEPT = ("bill_snapshots", "charges", "credit_uses", "deposit_credits", "documents", "doc_numbers", "doc_snapshots", "expenses",
        "households", "invoice_sent", "lines", "payments", "people", "photo_files", "print_orders", "print_order_lines",
        "print_payments", "quotes", "quote_versions", "refund_credits", "session_people", "session_taxes", "sessions",
        "tax_adjustments", "vault_objects", "write_offs")

def _open(tmp_path, monkeypatch):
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

def _rows(con):

    out = {}
    for t in KEPT:
        cols = sorted(r[1] for r in con.execute(f"PRAGMA table_info({t})"))
        out[t] = [dict(zip(cols, tuple(r))) for r in con.execute(f"SELECT {', '.join(cols)} FROM {t} ORDER BY rowid")]
    return out

def test_the_fixture_is_a_2_0_0_database():
    assert (FIXTURE / "crm.db").read_bytes()[:16] != b"SQLite format 3\x00"
    assert all((FIXTURE / n).is_file() for n in FILES)
    printed = json.loads((FIXTURE / "documents-2.0.0.json").read_text())
    assert sum(k.endswith("/agreement.pdf") for k in printed) == 3 and sum(k.endswith("/release.pdf") for k in printed) == 3

def test_the_studio_updates_with_every_record_as_it_was(tmp_path, monkeypatch):
    import datakey
    import db
    A, c = _open(tmp_path, monkeypatch)
    shutil.copyfile(FIXTURE / "crm.db", tmp_path / "before.db")
    con = db.connect(tmp_path / "before.db", key=datakey.unwrap_password(PASSWORD, tmp_path / "keyring.json"))
    try:
        assert con.execute("SELECT value FROM settings WHERE key='app_version'").fetchone()[0] == "2.0.0"
        before = _rows(con)
    finally:
        con.close()
    assert before["payments"] and before["documents"] and before["photo_files"] and before["bill_snapshots"]
    files = {p.relative_to(tmp_path): p.read_bytes() for d in ("photos", "vault") for p in (tmp_path / d).rglob("*") if p.is_file()}
    assert files
    _sign_in(A, c, time.time() + 30)
    version = (Path(__file__).resolve().parent.parent / "VERSION").read_text().strip()
    assert _sql(A, "SELECT value FROM settings WHERE key='app_version'")[0][0] == version
    assert _sql(A, "PRAGMA user_version")[0][0] == A.SCHEMA_VERSION
    con = A.connect()
    try:
        after = _rows(con)
    finally:
        con.close()
    for t in KEPT:
        assert [{k: r[k] for k in b} for r, b in zip(after[t], before[t])] == before[t] and len(after[t]) == len(before[t]), t
    assert {p: (tmp_path / p).read_bytes() for p in files} == files
    for page in ("/", "/settings", "/documents"):
        assert c.get(page, environ_base=E, follow_redirects=True).status_code == 200, page

def test_its_agreements_and_releases_print_as_2_0_0_printed_them(tmp_path, monkeypatch):
    A, c = _open(tmp_path, monkeypatch)
    _sign_in(A, c, time.time() + 30)
    printed = json.loads((FIXTURE / "documents-2.0.0.json").read_text())
    got = []
    real = A.html_pdf
    monkeypatch.setattr(A, "html_pdf", lambda html, name: (got.append(html), real(html, name))[1])
    for url, html in printed.items():
        got.clear()
        r = c.get(url, environ_base=E)
        assert r.status_code == 200 and r.data[:5] == b"%PDF-", url
        assert as_printed(got[0]) == as_printed(html), url

