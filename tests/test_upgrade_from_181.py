import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "db-1.8.1"
FILES = ("crm.db", "keyring.json", "deletions.json", "doc-numbers.json", "ntfy.json")
PASSWORD = "river stone lamp harbor tulip"
TOTP_SECRET = "JBSWY3DPEHPK3PXP"
E = {"REMOTE_ADDR": "127.0.0.1"}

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
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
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

def test_the_fixture_is_a_1_8_1_database():
    assert (FIXTURE / "crm.db").read_bytes()[:16] != b"SQLite format 3\x00"
    assert all((FIXTURE / n).is_file() for n in FILES)
    assert any((FIXTURE / "vault").rglob("*.lap"))

def test_the_owner_signs_in_and_the_studio_updates_with_its_records(tmp_path, monkeypatch):
    A, c = _open(tmp_path, monkeypatch)
    vault_files = sorted(p.name for p in (tmp_path / "vault").rglob("*") if p.is_file())
    import auth
    r = c.post("/login", data=dict(email="owner@example.com", password=PASSWORD), environ_base=E)
    assert r.status_code in (200, 302), r.get_data(as_text=True)[:300]
    r = c.post("/login/2fa", data=dict(code=auth.totp(TOTP_SECRET, at=time.time() + 30)), environ_base=E)
    assert r.status_code == 302 and "/security" not in r.location, r.location
    assert c.get("/", environ_base=E).status_code == 200
    version = (Path(__file__).resolve().parent.parent / "VERSION").read_text().strip()
    assert _sql(A, "SELECT value FROM settings WHERE key='app_version'")[0][0] == version
    sid = _sql(A, "SELECT id FROM sessions WHERE title='418 Pine Street'")[0][0]
    assert {r[0] for r in _sql(A, "SELECT state FROM photo_files WHERE session_id=?", (sid,))} == {"sealed"}
    assert sorted(p.name for p in (tmp_path / "vault").rglob("*") if p.is_file()) == vault_files
    for tab in ("profile", "branding", "clients", "prices", "notifications", "system"):
        assert c.get(f"/settings?tab={tab}", environ_base=E).status_code == 200, tab

