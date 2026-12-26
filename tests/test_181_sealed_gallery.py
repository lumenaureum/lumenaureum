import html
import io
import json
import os
import sys
import threading
import time
from datetime import date, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import CALM, freeze_clock
from helpers import fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}
OLD_WORD = "heron maple tide"

@pytest.fixture
def env(tmp_path, monkeypatch):
    store = tmp_path / "store"
    store.mkdir()
    (store / ".vault-root").write_text("")
    (tmp_path / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(store)}}))
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_PHOTOS_ROOT", str(tmp_path / "photos"))
    monkeypatch.setenv("CRM_GALLERY_ROOT", str(tmp_path / "galleries"))
    monkeypatch.delenv("CRM_PHOTO_FOLDERS", raising=False)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    con = A.connect()
    hid = con.execute("INSERT INTO households (name) VALUES ('Pine Street Realty')").lastrowid
    sid = con.execute("INSERT INTO sessions (household_id, type, stage, shoot_date, title) VALUES (?, 'realestate', 'shot', "
                      "'2026-05-01', '418 Pine Street')", (hid,)).lastrowid
    con.commit()
    con.close()
    return A, c, sid, hid, tmp_path, store

def jpeg(i):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (64 + i, 48), (30 * i % 255, 90, 160)).save(b, "JPEG")
    return b.getvalue()

PHOTOS = {f"DSC_{i:04d}.jpg": jpeg(i) for i in range(1, 4)}

def drop(c, sid, name, data, kind="export", fid=""):

    st = c.get(f"/session/{sid}/photos/status?kind={kind}&size={len(data)}&id={fid}", headers={"X-File-Name": name}, environ_base=E)
    assert st.status_code == 200, st.get_data(as_text=True)
    at = st.get_json()["received"]
    while at < len(data):
        r = c.post(f"/session/{sid}/photos/upload?kind={kind}&size={len(data)}&offset={at}", data=data[at:],
                   headers={"X-File-Name": name}, environ_base=E)
        assert r.status_code == 200, r.get_data(as_text=True)
        at = len(data) if r.get_json().get("done") else r.get_json().get("received", len(data))

def rows(A, sid, kind=None):
    con = A.connect()
    try:
        sql = "SELECT * FROM photo_files WHERE session_id=?" + (" AND kind=?" if kind else "") + " ORDER BY name"
        return con.execute(sql, (sid, kind) if kind else (sid,)).fetchall()
    finally:
        con.close()

def seal_all(A, sid):

    import photostore
    from vault import keys as VK
    from vault import web as VW
    con = A.connect()
    try:
        with A.app.app_context():
            photostore.seal_to_vault(con, photostore.files(con, sid, done_only=True), VW.store_backends(), VK.master_pub(con))
        con.execute("INSERT INTO retention (session_id, sealed_at) VALUES (?,?) ON CONFLICT(session_id) DO UPDATE SET sealed_at="
                    "excluded.sealed_at", (sid, CALM.isoformat()))
        con.commit()
    finally:
        con.close()

def sql(A, q, args=()):
    con = A.connect()
    try:
        out = con.execute(q, args).fetchall()
        con.commit()
        return out
    finally:
        con.close()

def wait_build(c, sid):
    for t in [t for t in threading.enumerate() if t.name == f"gallery-{sid}"]:
        t.join(timeout=90)
    return c.get(f"/session/{sid}/gallery/status", environ_base=E).get_json()

def delivered_gallery(A, c, sid):

    for n, d in PHOTOS.items():
        drop(c, sid, n, d)
    sql(A, "UPDATE sessions SET stage='delivered', sd_shipped=? WHERE id=?", ((CALM - timedelta(days=30)).isoformat(), sid))
    c.post(f"/session/{sid}/gallery/build", data={"from": "uploads"}, environ_base=E)
    assert wait_build(c, sid)["state"] == "done"

def closed_after_retention(A, c, sid):

    sql(A, "UPDATE sessions SET gallery_codeword=?, stage='closed' WHERE id=?", (OLD_WORD, sid))
    sql(A, "UPDATE galleries SET upload_state='removed', removed_at=?, cw_redo=1 WHERE session_id=?",
        (CALM.isoformat(), sid))
    seal_all(A, sid)
    assert {r["state"] for r in rows(A, sid)} == {"sealed"}

def page(c, hid, sid):
    return html.unescape(c.get(f"/c/{hid}?s={sid}", environ_base=E).get_data(as_text=True))

def new_passphrase(c, sid):
    import re
    p = html.unescape(c.get(f"/session/{sid}/gallery/new-passphrase", environ_base=E).get_data(as_text=True))
    return re.search(r'name="word" value="([a-z ]+)"', p).group(1)

def notice(c, hid, sid):
    with c.session_transaction() as s:
        return s.get("notice")

def test_the_owners_path_drop_the_photos_back_then_a_new_passphrase_then_back_online(env):
    A, c, sid, hid, tmp, store = env
    delivered_gallery(A, c, sid)
    closed_after_retention(A, c, sid)
    sealed_ids = {r["name"]: r["id"] for r in rows(A, sid)}
    vault_files = sorted(p.name for p in store.rglob("*") if p.is_file() and p.name.endswith((".lap", ".key")))
    assert vault_files and len(vault_files) == 2 * len(PHOTOS)

    word = new_passphrase(c, sid)
    c.post(f"/session/{sid}/gallery/new-passphrase", data={"word": word}, environ_base=E)
    n = notice(c, hid, sid)
    assert "sealed in the vault" in n and "No edited photos" not in n
    assert sql(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0][0] == OLD_WORD

    for name, data in PHOTOS.items():
        drop(c, sid, name, data)
    now = {r["name"]: r for r in rows(A, sid, "export")}
    for name in PHOTOS:
        assert now[name]["state"] == "done" and now[name]["id"] != sealed_ids[name]
        old = now[name.replace(".jpg", " (sealed copy).jpg")]
        assert old["id"] == sealed_ids[name] and old["state"] == "sealed"
    assert sorted(p.name for p in store.rglob("*") if p.is_file() and p.name.endswith((".lap", ".key"))) == vault_files

    word = new_passphrase(c, sid)
    c.post(f"/session/{sid}/gallery/new-passphrase", data={"word": word}, environ_base=E)
    assert wait_build(c, sid)["state"] == "done"
    assert sql(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0][0] == word
    assert sql(A, "SELECT n_files FROM galleries WHERE session_id=?", (sid,))[0][0] == len(PHOTOS)

    r = c.post(f"/session/{sid}/gallery/back-online", data={"days": "30"}, environ_base=E)
    assert r.status_code == 302
    assert sql(A, "SELECT restore_days FROM galleries WHERE session_id=?", (sid,))[0][0] == 30
    assert "needs a new passphrase" not in (notice(c, hid, sid) or "")

def test_355_a_drop_onto_a_sealed_photo_makes_a_readable_copy_and_leaves_the_sealed_one_alone(env):
    A, c, sid, hid, tmp, store = env
    name, data = "DSC_0001.jpg", PHOTOS["DSC_0001.jpg"]
    drop(c, sid, name, data)
    seal_all(A, sid)
    sealed = rows(A, sid)[0]
    files_before = sorted(p.name for p in store.rglob("*") if p.is_file())
    drop(c, sid, name, data)
    got = {r["name"]: r for r in rows(A, sid)}
    assert got[name]["state"] == "done" and got[name]["id"] != sealed["id"] and got[name]["fkey"]
    kept = got["DSC_0001 (sealed copy).jpg"]
    assert (kept["id"], kept["state"], kept["fkey"], kept["ct_len"]) == (sealed["id"], "sealed", "", sealed["ct_len"])
    assert sorted(p.name for p in store.rglob("*") if p.is_file()) == files_before
    import photostore
    assert photostore.plain_bytes(got[name]) == data

    seal_all(A, sid)
    drop(c, sid, name, data)
    names = sorted(r["name"] for r in rows(A, sid))
    assert names == ["DSC_0001 (sealed copy 2).jpg", "DSC_0001 (sealed copy).jpg", "DSC_0001.jpg"]

def test_355_a_drop_cut_off_half_way_loses_nothing_and_finishes_on_the_next_drop(env):
    A, c, sid, hid, tmp, store = env
    name, data = "DSC_0002.jpg", PHOTOS["DSC_0002.jpg"]
    drop(c, sid, name, data)
    seal_all(A, sid)
    files_before = sorted(p.name for p in store.rglob("*") if p.is_file())
    st = c.get(f"/session/{sid}/photos/status?kind=export&size={len(data)}", headers={"X-File-Name": name}, environ_base=E)
    assert st.get_json()["received"] == 0
    by = {r["name"]: r["state"] for r in rows(A, sid)}
    assert by == {"DSC_0002 (sealed copy).jpg": "sealed", "DSC_0002.jpg": "partial"}
    assert sorted(p.name for p in store.rglob("*") if p.is_file()) == files_before
    fid = next(r["id"] for r in rows(A, sid) if r["name"] == name)
    drop(c, sid, name, data, fid=fid)
    by = {r["name"]: r["state"] for r in rows(A, sid)}
    assert by == {"DSC_0002 (sealed copy).jpg": "sealed", "DSC_0002.jpg": "done"}

def test_355_retention_seals_the_readable_copies_again_a_week_after_they_came_back(env):
    A, c, sid, hid, tmp, store = env
    delivered_gallery(A, c, sid)
    closed_after_retention(A, c, sid)
    for name, data in PHOTOS.items():
        drop(c, sid, name, data)
    run = A.app.config["retention_pass"]

    today = date.today()
    sql(A, "UPDATE retention SET notice=? WHERE session_id=?",
        (json.dumps({"seal": [(today - timedelta(days=20)).isoformat(), (today - timedelta(days=23)).isoformat()]}), sid))
    with A.app.app_context():
        run()
        run()
    assert {r["state"] for r in rows(A, sid, "export") if "sealed copy" not in r["name"]} == {"done"}
    sql(A, "UPDATE photo_files SET done_at=? WHERE state='done'", ((date.today() - timedelta(days=8)).strftime("%Y-%m-%d 12:00:00"),))
    with A.app.app_context():
        run()
    assert {r["state"] for r in rows(A, sid)} == {"sealed"}
    assert len(rows(A, sid)) == 2 * len(PHOTOS)

def test_353_sealed_only_gives_one_plain_notice_and_the_header_does_not_say_none(env):
    A, c, sid, hid, tmp, store = env
    delivered_gallery(A, c, sid)
    closed_after_retention(A, c, sid)

    c.post(f"/session/{sid}/gallery/build", data={"from": "uploads"}, environ_base=E)
    job = wait_build(c, sid)
    assert job["state"] == "error" and "sealed in the vault" in job["error"] and "No edited photos" not in job["error"]
    word = new_passphrase(c, sid)
    c.post(f"/session/{sid}/gallery/new-passphrase", data={"word": word}, environ_base=E)
    n = notice(c, hid, sid)
    assert n.startswith("Nothing was changed.") and "sealed in the vault" in n and "Drop the photos back into the selection" in n
    assert "nothing is left here" not in n.lower() and "No edited photos" not in n
    p = page(c, hid, sid)
    assert "sealed in the vault" in p
    sel = p.split('id="photos-export"')[1].split('id="photos-')[0]
    assert "none yet" not in sel and "none readable now" in sel and "3 files sealed in the vault" in sel
    orig = p.split('id="photos-raw"')[1].split('id="photos-')[0] if 'id="photos-raw"' in p else ""
    assert "none yet" in orig

def test_353_with_nothing_at_all_the_old_words_stay(env):
    A, c, sid, hid, tmp, store = env
    delivered_gallery(A, c, sid)
    sql(A, "UPDATE sessions SET gallery_codeword=?, stage='closed' WHERE id=?", (OLD_WORD, sid))
    sql(A, "UPDATE galleries SET upload_state='removed', removed_at=?, cw_redo=1 WHERE session_id=?", (date.today().isoformat(), sid))
    sql(A, "DELETE FROM photo_files WHERE session_id=?", (sid,))
    word = new_passphrase(c, sid)
    c.post(f"/session/{sid}/gallery/new-passphrase", data={"word": word}, environ_base=E)
    n = notice(c, hid, sid)
    assert "Nothing is left here to build this gallery from" in n and "sealed" not in n

def test_354_a_failed_build_leaves_the_session_as_it_was(env, monkeypatch):
    A, c, sid, hid, tmp, store = env
    delivered_gallery(A, c, sid)
    sql(A, "UPDATE sessions SET gallery_codeword=?, stage='closed' WHERE id=?", (OLD_WORD, sid))
    sql(A, "UPDATE galleries SET upload_state='removed', removed_at=?, cw_redo=1 WHERE session_id=?", (date.today().isoformat(), sid))
    G = A.app.view_functions["build_gallery"].__globals__
    real_build = G["build"]

    def boom(*a, **k):
        raise RuntimeError("the build broke")
    monkeypatch.setitem(G, "build", boom)
    word = new_passphrase(c, sid)
    c.post(f"/session/{sid}/gallery/new-passphrase", data={"word": word}, environ_base=E)
    job = wait_build(c, sid)
    assert job["state"] == "error" and "the build broke" in job["error"]
    assert sql(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0][0] == OLD_WORD
    assert sql(A, "SELECT cw_redo FROM galleries WHERE session_id=?", (sid,))[0][0] == 1
    hist = " ".join(r[0] for r in sql(A, "SELECT action FROM audit WHERE session_id=?", (sid,)))
    assert word not in hist

    monkeypatch.setitem(G, "build", real_build)
    word2 = new_passphrase(c, sid)
    c.post(f"/session/{sid}/gallery/new-passphrase", data={"word": word2}, environ_base=E)
    assert wait_build(c, sid)["state"] == "done"
    assert sql(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0][0] == word2

def test_354_a_refused_try_never_saves_the_passphrase(env):
    A, c, sid, hid, tmp, store = env
    delivered_gallery(A, c, sid)
    closed_after_retention(A, c, sid)
    word = new_passphrase(c, sid)
    c.post(f"/session/{sid}/gallery/new-passphrase", data={"word": word}, environ_base=E)
    assert sql(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0][0] == OLD_WORD
    assert sql(A, "SELECT cw_redo FROM galleries WHERE session_id=?", (sid,))[0][0] == 1

def test_encrypt_them_now_seals_a_session_never_sealed_even_with_photos_that_just_arrived(env):
    A, c, sid, hid, tmp, store = env
    for n, d in PHOTOS.items():
        drop(c, sid, n, d)
    assert sql(A, "SELECT sealed_at FROM retention WHERE session_id=?", (sid,)) == []
    c.post(f"/session/{sid}/seal", environ_base=E)
    for _ in range(200):
        if {r["state"] for r in rows(A, sid)} == {"sealed"}:
            break
        time.sleep(0.1)
    assert {r["state"] for r in rows(A, sid)} == {"sealed"}
    assert sql(A, "SELECT sealed_at FROM retention WHERE session_id=?", (sid,))[0][0] == date.today().isoformat()

