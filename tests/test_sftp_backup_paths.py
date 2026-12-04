import io
import json
import os
import sys
from datetime import datetime

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client, unlock_new_install

paramiko = pytest.importorskip("paramiko")
from test_207_160 import cfg, sftpd

E = {"REMOTE_ADDR": "127.0.0.1"}
NIGHT = datetime(2026, 6, 17, 3, 0)

def _on_server(sftpd, prefix=""):

    top = os.path.join(sftpd["root"], "g")
    out = {}
    for d, _, files in os.walk(top):
        for f in files:
            rel = os.path.relpath(os.path.join(d, f), top)
            if rel.startswith(prefix):
                out[rel] = os.path.getsize(os.path.join(d, f))
    return out

def _local_store(tmp_path, name="store"):
    p = tmp_path / name
    p.mkdir()
    (p / ".vault-root").write_text("")
    return {"type": "local", "path": str(p)}

def _studio(tmp_path, monkeypatch, primary, secondary=None, client=True):
    c_ = {"primary": primary}
    if secondary:
        c_["secondary"] = secondary
    (tmp_path / "storage.json").write_text(json.dumps(c_))
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A) if client else None
    if not client:
        unlock_new_install(A)
    con = A.connect()
    try:
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('setup_complete', '1')")
        con.execute("INSERT INTO households (name) VALUES ('The Harlows')")
        con.commit()
    finally:
        con.close()
    return A, c

def _setting(A, key):
    con = A.connect()
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r[0] if r else None
    finally:
        con.close()

def _recorded(A, kinds, backend="sftp"):

    con = A.connect()
    try:
        return {r[0]: r[1] for r in con.execute(
            f"SELECT name, size FROM vault_objects WHERE deleted IS NULL AND backend=? AND kind IN ({','.join('?' * len(kinds))})",
            (backend, *kinds))}
    finally:
        con.close()

def test_the_nightly_backup_lands_on_an_sftp_primary_location(sftpd, tmp_path, monkeypatch):
    A, _ = _studio(tmp_path, monkeypatch, cfg(sftpd))
    from vault import web as VW
    assert VW.run_if_due(A.connect, A.DB_PATH, A.FACES, now=NIGHT) is True
    assert not _setting(A, "backup_last_error")
    rec = _recorded(A, ("db", "faces"))
    assert rec and _on_server(sftpd, "db/") == rec

def test_back_up_now_lands_on_an_sftp_primary_location(sftpd, tmp_path, monkeypatch):
    A, c = _studio(tmp_path, monkeypatch, cfg(sftpd))
    import jobs
    r = c.post("/vault/backup-now", environ_base=E)
    assert "backup-now" in jobs.JOBS, (r.status_code, r.headers.get("Location"))
    assert jobs.JOBS["backup-now"]["state"] == "done" and jobs.JOBS["backup-now"]["message"] == "Backed up."
    assert not _setting(A, "backup_last_error")
    rec = _recorded(A, ("manual", "manual-faces"))
    assert rec and _on_server(sftpd, "db/") == rec

def test_the_backups_before_an_upgrade_and_a_reset_land_on_an_sftp_primary_location(sftpd, tmp_path, monkeypatch):
    A, _ = _studio(tmp_path, monkeypatch, cfg(sftpd), client=False)
    con = A.connect()
    try:
        A._upgrade_backup(con, "1.6.7")
    finally:
        con.close()
    from vault import backup as BK
    BK.sealed_backup(str(A.DB_PATH), str(A.FACES) if A.FACES.exists() else None, kind="reset")
    rec = _recorded(A, ("upgrade", "upgrade-faces", "reset", "reset-faces"))
    assert rec and _on_server(sftpd, "db/") == rec
    con = A.connect()
    try:
        kinds = {r[0] for r in con.execute("SELECT kind FROM vault_objects WHERE deleted IS NULL")}
    finally:
        con.close()
    assert {"upgrade", "reset"} <= kinds

def test_a_sealed_session_lands_on_an_sftp_primary_location(sftpd, tmp_path, monkeypatch):
    A, _ = _studio(tmp_path, monkeypatch, cfg(sftpd), client=False)
    from vault import keys as K, seal as S, web as VW
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "DSC_0001.NEF").write_bytes(os.urandom(200_000))
    con = A.connect()
    try:
        con.execute("INSERT INTO sessions (household_id, type) VALUES (1, 'family')")
        con.commit()
        K.session_pub(con, 1)
        name = S.seal_session(con, 1, [str(raw)], VW.store_backends())
    finally:
        con.close()
    rec = _recorded(A, ("session", "session-key"))
    assert name in rec and name + ".key" in rec and _on_server(sftpd, "s/") == rec

def test_the_daily_copy_lands_on_an_sftp_second_location(sftpd, tmp_path, monkeypatch):
    A, c = _studio(tmp_path, monkeypatch, _local_store(tmp_path), secondary=cfg(sftpd))
    from vault import web as VW
    assert VW.run_if_due(A.connect, A.DB_PATH, A.FACES, now=NIGHT) is True

    assert _setting(A, "backup_second_error") == ""
    rec = _recorded(A, ("db", "faces"), backend="local")
    assert rec and _on_server(sftpd) == rec
    import jobs
    c.post("/vault/backup-now", environ_base=E)
    assert jobs.JOBS["backup-now"]["message"] == "Backed up." and _setting(A, "backup_second_error") == ""
    assert _on_server(sftpd) == _recorded(A, ("db", "faces", "manual", "manual-faces"), backend="local")
    page = c.get("/vault", environ_base=E).get_data(as_text=True)
    assert "couldn't be checked" not in page

def test_a_seal_to_more_than_one_location_copies_to_sftp(sftpd, tmp_path, monkeypatch):

    A, _ = _studio(tmp_path, monkeypatch, _local_store(tmp_path), client=False)
    from vault import backends as B, seal as S
    local = B.from_config(_local_store(tmp_path, "store2"))
    f = tmp_path / "bundle.tar"
    f.write_bytes(os.urandom(150_000))
    con = A.connect()
    try:
        name = S.seal_file(con, str(f), [local, B.from_config(cfg(sftpd))])
    finally:
        con.close()
    assert _on_server(sftpd) == {name: local.stat(name)}

def test_the_pq_reseal_of_a_backup_works_on_an_sftp_location(sftpd, tmp_path, monkeypatch):

    pytest.importorskip("pqdatakey")

    (tmp_path / "storage.json").write_text(json.dumps({"primary": cfg(sftpd)}))
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    old_secret = unlock_new_install(A, classic=True)
    from vault import backup as BK, keys as K, web as VW
    import agecrypt as AC
    with AC.classic_allowed():
        name = BK.sealed_backup(str(A.DB_PATH), None)[0]
    import pqdatakey as pq
    bk = VW.store_backends()[0]
    new_secret, _ = K.generate_master()
    old_id, new_id = AC.parse_identity(old_secret), AC.parse_identity(new_secret)
    size, sha = pq.reseal_one(bk, name, old_id, new_id, new_id.public(), A.connect)
    assert _on_server(sftpd, "db/")[name] == size and not any(n.endswith(pq.NEW_SUFFIX) for n in _on_server(sftpd))
    import hashlib
    with open(os.path.join(sftpd["root"], "g", name), "rb") as f_:
        assert hashlib.sha256(f_.read()).hexdigest() == sha

def test_files_and_memory_copies_always_went_to_sftp(sftpd, tmp_path):

    fresh_modules()
    from vault import backends as B
    be = B.from_config(cfg(sftpd))
    p = tmp_path / "photo.jpg"
    p.write_bytes(os.urandom(100_000))
    with open(p, "rb") as f:
        assert be.put_stream("gid/photo.jpg", f)[0] == 100_000
    assert be.put_stream("gid/limits.txt", io.BytesIO(b"7\n"))[0] == 2
    assert _on_server(sftpd, "gid/") == {"gid/photo.jpg": 100_000, "gid/limits.txt": 2}

