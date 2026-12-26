import io
import json
import os
import sys
from datetime import date, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}
PDF = b"%PDF-1.4\n% the signed agreement, Avery Sample\n%%EOF\n"

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):

    freeze_clock(monkeypatch)

@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    c.post("/setup/shoot", data={"preset_families": "1"}, environ_base=E)
    con = A.connect()
    con.execute("INSERT INTO households (id, name) VALUES (1, 'The Sample Family')")
    con.execute("INSERT INTO people (household_id, name, role, email) VALUES (1, 'Avery Sample', 'adult', 'a@example.com')")
    con.execute("INSERT INTO sessions (id, household_id, type, stage, shoot_date) VALUES (1, 1, 'family', 'booked', ?)",
                ((date.today() + timedelta(days=20)).isoformat(),))
    con.execute("INSERT INTO documents (id, session_id, kind, status, signed) VALUES (1, 1, 'agreement', 'signed', ?)",
                (date.today().isoformat(),))
    con.execute("INSERT INTO documents (id, session_id, kind, status) VALUES (2, 1, 'release', 'needed')")
    con.commit()
    con.close()
    return A, c

def _one(A, sql, args=()):
    con = A.connect()
    try:
        return con.execute(sql, args).fetchone()
    finally:
        con.close()

def _pc(A, did=1):
    r_ = _one(A, "SELECT * FROM paper_copies WHERE document_id=?", (did,))
    return dict(r_) if r_ else None

def _add(c, did, data, name="signed.pdf"):
    return c.post(f"/documents/{did}/paper-copy", data={"file": (io.BytesIO(data), name), "back": "/c/1?s=1"},
                  content_type="multipart/form-data", environ_base=E)

def test_the_signed_copy_is_kept_sealed_and_shown_with_the_session(env):
    A, c = env
    import photostore
    page = c.get("/c/1?s=1", environ_base=E).get_data(as_text=True)
    assert "Add the signed copy" in page
    r = _add(c, 1, PDF, "Sample agreement.pdf")
    assert r.status_code == 302
    pc = _pc(A)
    assert pc["session_id"] == 1 and pc["name"] == "Sample agreement.pdf"
    row = _one(A, "SELECT * FROM photo_files WHERE id=?", (pc["file_id"],))
    assert (row["session_id"], row["kind"], row["state"]) == (None, "signed", "done")
    on_disk = photostore.path_of(row["id"]).read_bytes()
    assert b"Avery Sample" not in on_disk and photostore.key_path(row["id"]).exists()
    got = c.get("/documents/1/paper-copy", environ_base=E)
    assert got.status_code == 200 and got.data == PDF and "no-store" in got.headers["Cache-Control"]
    assert got.mimetype == "application/pdf"
    page = c.get("/c/1?s=1", environ_base=E).get_data(as_text=True)
    assert "/documents/1/paper-copy" in page and "Replace the signed copy" in page
    assert _one(A, "SELECT 1 FROM audit WHERE session_id=1 AND action='Added the signed copy of the agreement'")

    with A.app.test_request_context():
        A.db()
        data = json.loads(A.client_export_json(1))
    assert [r_["name"] for r_ in data["paper_copies"]] == ["Sample agreement.pdf"]

def test_a_replaced_copy_goes(env):
    A, c = env
    import photostore
    _add(c, 1, PDF)
    first = _pc(A)["file_id"]
    _add(c, 1, b"\xff\xd8\xff\xe0" + b"0" * 64, "phone photo.jpg")
    second = _pc(A)
    assert second["file_id"] != first and second["name"] == "phone photo.jpg"
    assert not _one(A, "SELECT 1 FROM photo_files WHERE id=?", (first,)) and not photostore.path_of(first).exists()

def test_only_a_pdf_or_photo_of_a_signed_document(env):
    A, c = env
    _add(c, 2, PDF)
    _add(c, 1, b"MZ\x90\x00 not a document", "x.pdf")
    _add(c, 1, b"", "empty.pdf")
    assert not _one(A, "SELECT 1 FROM paper_copies")
    assert not _one(A, "SELECT 1 FROM photo_files WHERE kind='signed'")

def test_purging_the_client_destroys_the_copy(env):
    A, c = env
    import photostore
    _add(c, 1, PDF)
    fid = _pc(A)["file_id"]
    r = c.post("/client/1/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert r.status_code == 302
    assert not _one(A, "SELECT 1 FROM households WHERE id=1"), "the purge did not run"
    assert not _one(A, "SELECT 1 FROM paper_copies")
    assert not _one(A, "SELECT 1 FROM photo_files WHERE id=?", (fid,)) and not photostore.path_of(fid).exists()

def test_a_fresh_2_0_database_has_the_table(env):
    A, c = env
    cols = [r_[1] for r_ in A.connect().execute("PRAGMA table_info(paper_copies)")]
    assert cols == ["document_id", "session_id", "file_id", "name", "added"]
    assert _one(A, "PRAGMA user_version")[0] == A.SCHEMA_VERSION == 15
    assert not _one(A, "SELECT 1 FROM settings WHERE key LIKE 'paper_copy_%'")

def test_a_1_9_database_upgraded_gets_the_table(tmp_path, monkeypatch):
    import time
    import test_upgrade_from_190 as U
    A, c = U._open_studio(tmp_path, monkeypatch)
    U._sign_in(A, c, time.time() + 30)
    assert _one(A, "PRAGMA user_version")[0] == 15
    assert [r_[1] for r_ in A.connect().execute("PRAGMA table_info(paper_copies)")] == \
        ["document_id", "session_id", "file_id", "name", "added"]
    did = _one(A, "SELECT id, session_id FROM documents WHERE status='signed' AND session_id IS NOT NULL LIMIT 1")
    hid = _one(A, "SELECT household_id FROM sessions WHERE id=?", (did[1],))[0]
    r = c.post(f"/documents/{did[0]}/paper-copy", data={"file": (io.BytesIO(PDF), "signed.pdf"),
                                                       "back": f"/c/{hid}?s={did[1]}"},
               content_type="multipart/form-data", environ_base=U.E)
    assert r.status_code == 302
    assert _pc(A, did[0])["session_id"] == did[1]
    assert c.get(f"/documents/{did[0]}/paper-copy", environ_base=U.E).data == PDF

def test_a_recently_deleted_sessions_copy_goes_aside_with_it(env):
    A, c = env
    import photostore
    _add(c, 1, PDF)
    fid = _pc(A)["file_id"]
    with A.app.test_request_context():
        A.db()
        aside = A._session_snapshot(1)
    assert aside["paper_copies"]["rows"][0][aside["paper_copies"]["cols"].index("file_id")] == fid

    con = A.connect()
    con.execute("""INSERT INTO deleted_sessions (session_id, household_id, deleted_at, destroy_on, data)
                   VALUES (1, 1, '2026-12-20', '2026-12-27', ?)""", (json.dumps({"rows": aside}),))
    con.execute("DELETE FROM paper_copies")
    con.execute("DELETE FROM documents")
    con.commit()
    con.close()
    with A.app.app_context():
        assert A.sweep_paper_copies() == 0
    assert photostore.path_of(fid).exists()

    con = A.connect()
    con.execute("DELETE FROM deleted_sessions")
    con.commit()
    con.close()
    with A.app.app_context():
        assert A.sweep_paper_copies() == 1
    assert not photostore.path_of(fid).exists()

RESTORE = """
import sys, os, io, json; sys.path.insert(0, 'tests')
from helpers import signed_in_client, TEST_PASSWORD, fresh_code
import app as A, datakey
from vault import backup as BK
c = signed_in_client(A)
secret = c.master_secret
E = {'environ_base': {'REMOTE_ADDR': '127.0.0.1'}}
def sql(q, a=()):
    con = A.connect(); r = con.execute(q, a).fetchall(); con.commit(); con.close(); return r
sql("INSERT INTO households (id, name) VALUES (1, 'The Sample Family')")
sql("INSERT INTO sessions (id, household_id, type, stage) VALUES (1, 1, 'family', 'booked')")
sql("INSERT INTO documents (id, session_id, kind, status, signed) VALUES (1, 1, 'agreement', 'signed', '2026-12-01')")
sql("INSERT INTO documents (id, session_id, kind, status, signed) VALUES (2, 1, 'release', 'signed', '2026-12-01')")
PDF = b'%PDF-1.4 the signed agreement'
c.post('/documents/1/paper-copy', data={'file': (io.BytesIO(PDF), 'agreement.pdf')}, content_type='multipart/form-data', **E)
fid = sql("SELECT file_id FROM paper_copies WHERE document_id=1")[0][0]
name = BK.sealed_backup(str(A.DB_PATH), None, kind='manual')[0]
c.post('/documents/2/paper-copy', data={'file': (io.BytesIO(b'%PDF-1.4 the release'), 'release.pdf')}, content_type='multipart/form-data', **E)
print('before', sorted(r_[0] for r_ in sql("SELECT document_id FROM paper_copies")))
r = c.post('/vault/restore', data={'go': 'check', 'source': name, 'secret': secret}, **E)
r = c.post('/vault/restore', data={'go': 'restore', 'password': TEST_PASSWORD, 'code': fresh_code(A)}, **E)
datakey.set_unlocked(datakey.unwrap_password(TEST_PASSWORD)); A.on_unlock()
print('after', [tuple(r_) for r_ in sql("SELECT document_id, session_id, file_id = ?, name FROM paper_copies", (fid,))])
c = signed_in_client(A)
got = c.get('/documents/1/paper-copy', **E)
print('download', got.status_code, got.data == PDF)
"""

def test_a_restored_backup_brings_back_its_signed_copies(tmp_path):
    import subprocess
    data = tmp_path / "data"
    data.mkdir()
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / ".vault-root").write_text("")
    (data / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(vault)}}))
    env_ = dict(os.environ, CRM_DB=str(data / "crm.db"), CRM_STORAGE_CFG=str(data / "storage.json"),
                CRM_PHOTOS_ROOT=str(tmp_path / "photos"), CRM_GALLERY_ROOT=str(data / "galleries"), CRM_GALLERY_SYNC="0")
    r = subprocess.run([sys.executable, "-c", RESTORE], cwd=ROOT, env=env_, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-4000:]
    out = r.stdout
    assert "before [1, 2]" in out, out
    assert "after [(1, 1, 1, 'agreement.pdf')]" in out, out
    assert "download 200 True" in out, out

