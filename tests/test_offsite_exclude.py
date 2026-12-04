import html
import io
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}

def offsite_folder(path):

    from vault import backends as B
    os.makedirs(path, exist_ok=True)
    open(os.path.join(path, ".vault-root"), "a").close()
    b = B.LocalBackend(str(path))
    b.kind = "s3"
    return b

@pytest.fixture
def studio(tmp_path, monkeypatch):
    freeze_clock(monkeypatch)
    home = tmp_path / "vault"; home.mkdir(); (home / ".vault-root").write_text("")
    (tmp_path / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(home)}}))
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    monkeypatch.delenv("CRM_KEYRING", raising=False)
    fresh_modules()
    import app as A
    import arca_session
    import photostore
    from vault import keys as K, sync as SY, web as VW
    monkeypatch.setattr(photostore, "PHOTOS_ROOT", tmp_path / "photos")
    monkeypatch.setattr(photostore, "ROOT", tmp_path / "photos" / "sealed")
    c = signed_in_client(A)
    away = offsite_folder(tmp_path / "offsite")
    monkeypatch.setattr(SY, "second_backend", lambda: away)
    con = A.connect()
    con.execute("INSERT INTO households (name) VALUES ('Lane')")
    for _ in range(2):
        con.execute("INSERT INTO sessions (household_id, type, stage, shoot_date) VALUES (1, 'family', 'shot', '2026-06-01')")
    con.commit()
    con.execute("UPDATE sessions SET delivery=?, arca_since='2026-06-01T10:00:00' WHERE id=1",
                (arca_session.DELIVERY,))
    con.commit()
    mp = K.master_pub(con)
    for sid in (1, 2):
        for i in range(2):
            r = photostore.start(con, sid, "export", f"s{sid}-{i}.jpg", 1000, master_pub=mp)
            photostore.append(con, r, 0, io.BytesIO(bytes([sid]) * 1000), 1000)
    con.close()
    return A, c, tmp_path, VW.store_backends()[0], away

def ids(A, sid):
    con = A.connect()
    try:
        return [r[0] for r in con.execute("SELECT id FROM photo_files WHERE session_id=?", (sid,))]
    finally:
        con.close()

def on_offsite(away, fid):
    import photostore
    return {ext for ext in (".lap", ".key") if away.stat(photostore.MIRROR + fid + ext) is not None}

def toggle(c, sid, on):
    return c.post(f"/session/{sid}/offsite-backups", data={"keep_home": "1" if on else "0", "back": f"/session/{sid}"},
                  environ_base=E)

def acts(A):
    con = A.connect()
    try:
        return " | ".join(r[0] for r in con.execute("SELECT action FROM audit"))
    finally:
        con.close()

def test_offered_only_on_sealed_file_sessions(studio):
    A, c, tmp, home, away = studio
    page1 = html.unescape(c.get("/c/1?s=1&show=storage", environ_base=E).get_data(as_text=True))
    page2 = html.unescape(c.get("/c/1?s=2&show=storage", environ_base=E).get_data(as_text=True))
    assert "Keep this session out of off-site backups" in page1 and "could lose these photos for good" in page1
    assert "Keep this session out of off-site backups" not in page2
    toggle(c, 2, True)
    from vault import offsite
    con = A.connect()
    assert offsite.excluded(con) == set()
    con.close()
    assert "out of off-site" not in acts(A)

def test_off_site_copies_leave_it_out_and_home_keeps_it(studio):
    A, c, tmp, home, away = studio
    import photostore
    from vault import sync as SY, web as VW
    toggle(c, 1, True)
    con = A.connect()
    photostore.mirror_pass(con, away)
    photostore.mirror_pass(con, away, audit=True)
    con.close()
    assert all(not on_offsite(away, f) for f in ids(A, 1))
    assert all(on_offsite(away, f) == {".lap", ".key"} for f in ids(A, 2))
    con = A.connect()
    photostore.mirror_pass(con, home)
    con.close()
    assert all(on_offsite(home, f) == {".lap", ".key"} for f in ids(A, 1) + ids(A, 2))

    con = A.connect()
    for sid in (1, 2):
        rows = con.execute("SELECT * FROM photo_files WHERE session_id=? AND state='done'", (sid,)).fetchall()
        photostore.seal_to_vault(con, rows, VW.store_backends(), __import__("vault.keys", fromlist=["x"]).master_pub(con))
    SY.run(con, home, away)
    SY.run(con, home, away)
    names1 = {r[0] for r in con.execute("SELECT name FROM vault_objects WHERE session_id=1")}
    names2 = {r[0] for r in con.execute("SELECT name FROM vault_objects WHERE session_id=2")}
    con.close()
    assert names1 and names2
    assert all(home.stat(n) is not None for n in names1 | names2)
    assert all(away.stat(n) is None for n in names1)
    assert all(away.stat(n) is not None for n in names2)

def test_turning_it_on_removes_what_was_sent_and_off_lets_it_back(studio):
    A, c, tmp, home, away = studio
    import photostore
    con = A.connect()
    photostore.mirror_pass(con, away)
    con.close()
    assert all(on_offsite(away, f) == {".lap", ".key"} for f in ids(A, 1))
    r = toggle(c, 1, True)
    assert r.status_code == 302
    assert all(not on_offsite(away, f) for f in ids(A, 1))
    assert all(on_offsite(away, f) == {".lap", ".key"} for f in ids(A, 2))
    a = acts(A)
    assert "Kept this session out of off-site backups: 2 copies removed from off-site backups." in a
    con = A.connect()
    assert not con.execute("SELECT 1 FROM photo_files WHERE session_id=1 AND mirrored IS NOT NULL").fetchone()
    con.close()
    toggle(c, 1, False)
    assert "Let this session's photos go to off-site backups again" in acts(A)
    con = A.connect()
    photostore.mirror_pass(con, away)
    con.close()
    assert all(on_offsite(away, f) == {".lap", ".key"} for f in ids(A, 1))

def test_photos_sealed_into_an_off_site_vault_stay_and_it_says_so(studio, monkeypatch):
    A, c, tmp, home, away = studio
    import photostore
    from vault import keys as K, web as VW
    vault_away = offsite_folder(tmp / "offsite-vault")
    con = A.connect()
    rows = con.execute("SELECT * FROM photo_files WHERE session_id=1 AND state='done'").fetchall()
    photostore.seal_to_vault(con, rows, [vault_away], K.master_pub(con))
    con.close()
    monkeypatch.setattr(VW, "store_backends", lambda: [vault_away])
    toggle(c, 1, True)
    a = acts(A)
    assert "2 photos already sealed into your off-site vault stay there" in a and "the only one" in a
    con = A.connect()
    names = [r[0] for r in con.execute("SELECT name FROM vault_objects WHERE session_id=1 AND kind='photo'")]
    con.close()
    assert names and all(vault_away.stat(n) is not None for n in names)

def test_a_session_kept_home_is_never_sealed_into_an_off_site_vault(studio, monkeypatch):
    A, c, tmp, home, away = studio
    import jobs
    from vault import web as VW
    real = VW.config
    monkeypatch.setattr(VW, "config", lambda: dict(real(), primary={"type": "s3", "bucket": "b"}))
    toggle(c, 1, True)
    c.post("/session/1/seal", data={"back": "/"}, environ_base=E)
    j = jobs.JOBS.get("seal:1") or {}
    assert "kept out of off-site backups, and your vault is off-site" in j.get("message", ""), j
    con = A.connect()
    assert {r[0] for r in con.execute("SELECT state FROM photo_files WHERE session_id=1")} == {"done"}
    con.close()

def test_after_a_restore_from_off_site_the_session_says_where_its_photos_are(studio):
    A, c, tmp, home, away = studio
    import photostore
    toggle(c, 1, True)
    for f in ids(A, 1):
        photostore.path_of(f).unlink()
        photostore.key_path(f).unlink()
    con = A.connect()
    assert photostore.mirror_pass(con, away) is not None
    photostore.mirror_pass(con, home)
    con.close()
    page = html.unescape(c.get("/c/1?s=1&show=storage", environ_base=E).get_data(as_text=True))
    assert "2 photos of this session: Kept only on your studio's server, not in this backup." in page
    page_on = html.unescape(c.get("/c/1?s=1&show=storage", environ_base=E).get_data(as_text=True))
    assert "still in the database backup" in page_on

