import io
import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "db-1.8.0"
FILES = ("crm.db", "keyring.json", "deletions.json", "doc-numbers.json", "ntfy.json")
LEGACY_PASSWORD = "photo studio 19"
NEW_PASSWORD = "river stone lamp harbor tulip"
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
    import photostore
    monkeypatch.setattr(photostore, "PHOTOS_ROOT", tmp_path / "photos")
    monkeypatch.setattr(photostore, "ROOT", tmp_path / "photos" / "sealed")
    freeze_clock(monkeypatch)
    from vault import backup as B
    monkeypatch.setattr(B, "sealed_backup", lambda *a, **kw: None)
    from helpers import HttpsClient
    A.app.test_client_class = HttpsClient
    return A, A.app.test_client()

def _sign_in(A, c, at):

    import auth
    r = c.post("/login", data=dict(email="owner@example.com", password=LEGACY_PASSWORD), environ_base=E)
    assert r.status_code in (200, 302), r.get_data(as_text=True)[:300]
    r = c.post("/login/2fa", data=dict(code=auth.totp(TOTP_SECRET, at=at)), environ_base=E)
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    return r

def _sql(A, q, args=()):
    con = A.connect()
    try:
        out = con.execute(q, args).fetchall()
        con.commit()
        return out
    finally:
        con.close()

def test_the_fixture_is_a_1_8_0_database():
    assert (FIXTURE / "crm.db").read_bytes()[:16] != b"SQLite format 3\x00"
    assert all((FIXTURE / n).is_file() for n in FILES)
    assert any((FIXTURE / "vault").rglob("*.lap"))

def test_the_owner_with_a_password_from_before_1_8_signs_in_changes_it_and_reaches_a_working_page(tmp_path, monkeypatch):
    A, c = _open(tmp_path, monkeypatch)
    r = _sign_in(A, c, time.time() + 30)
    assert "/security" in r.location
    with c.session_transaction() as s:
        assert s.get("pw_change")
    assert c.get("/security", environ_base=E).status_code == 200
    r = c.get("/", environ_base=E)
    assert r.status_code == 302 and "/security" in r.location
    r = c.post("/security", data=dict(act="password", current=LEGACY_PASSWORD, password=NEW_PASSWORD,
                                      password2=NEW_PASSWORD), environ_base=E)
    assert "Password changed" in r.get_data(as_text=True)
    with c.session_transaction() as s:
        assert not s.get("pw_change")
    r = c.get("/", environ_base=E)
    assert r.status_code == 200, (r.status_code, r.headers.get("Location"))
    assert _sql(A, "SELECT value FROM settings WHERE key='app_version'")[0][0] == (Path(__file__).resolve().parent.parent / "VERSION").read_text().strip()

def test_the_sealed_selection_can_be_dropped_back_as_a_readable_copy(tmp_path, monkeypatch):

    A, c = _open(tmp_path, monkeypatch)
    _sign_in(A, c, time.time() + 30)
    c.post("/security", data=dict(act="password", current=LEGACY_PASSWORD, password=NEW_PASSWORD, password2=NEW_PASSWORD),
           environ_base=E)
    sid = _sql(A, "SELECT id FROM sessions WHERE title='418 Pine Street'")[0][0]
    before = _sql(A, "SELECT id, name, state FROM photo_files WHERE session_id=? ORDER BY name", (sid,))
    assert len(before) == 3 and {r[2] for r in before} == {"sealed"}
    vault_files = sorted(p.name for p in (tmp_path / "vault").rglob("*") if p.is_file())
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (65, 48), (30, 90, 160)).save(b, "JPEG")
    data = b.getvalue()
    name = before[0][1]
    url = f"/session/{sid}/photos/status?kind=export&size={len(data)}"

    assert c.get(url, headers={"X-File-Name": name}, environ_base=E).status_code == 409
    c.post("/photos-folder/right", environ_base=E)
    st = c.get(url, headers={"X-File-Name": name}, environ_base=E)
    assert st.status_code == 200, st.get_data(as_text=True)
    r = c.post(f"/session/{sid}/photos/upload?kind=export&size={len(data)}&offset=0", data=data,
               headers={"X-File-Name": name}, environ_base=E)
    assert r.status_code == 200 and r.get_json().get("done"), r.get_data(as_text=True)
    after = _sql(A, "SELECT id, name, state FROM photo_files WHERE session_id=? ORDER BY id", (sid,))
    states = {r[0]: (r[1], r[2]) for r in after}
    assert states[before[0][0]][1] == "sealed"
    assert [r for r in after if r[2] == "done"] and len(after) == 4
    assert sorted(p.name for p in (tmp_path / "vault").rglob("*") if p.is_file()) == vault_files

