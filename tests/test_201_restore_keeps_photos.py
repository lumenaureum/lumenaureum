import html
import json
import os
import re
import secrets
import shutil
from datetime import date, timedelta

import pytest

from clockpin import CALM, freeze_clock
from helpers import signed_in_client
from real_loops import a_day
from test_restore_check_edges import st

E = {"REMOTE_ADDR": "127.0.0.1"}

@pytest.fixture
def studio(st, monkeypatch):

    A = st.A
    import photostore
    st.P = photostore
    st.day = CALM

    def browser():
        return signed_in_client(A)

    def go(n):
        st.day = CALM + timedelta(days=n)
        freeze_clock(monkeypatch, on=st.day)

    def passes():

        a_day(monkeypatch, A)

    def restore(source, **k):
        st.check(source, **k)
        st.R.apply(st.tok, A.connect, lambda: None)
        st.dk.set_unlocked(st.dk.unwrap_master(st.secret))
        A._unlocked_once.clear()
        A.on_unlock()

    def confirm():
        v = st.sql("SELECT value FROM settings WHERE key='clock_paused'")
        if v and v[0][0]:
            browser().post("/clock/confirm", data={"asked": v[0][0], "on": st.day.isoformat()}, environ_base=E)

    def photo(sid, name):
        con = A.connect()
        fid = photostore.keep(con, "receipt", name, b"photo " * 9000, A.vault_keys.master_pub(con))["id"]
        con.execute("UPDATE photo_files SET session_id=?, kind='raw' WHERE id=?", (sid, fid))
        con.commit()
        con.close()
        return photostore.path_of(fid)

    def today():
        page = browser().get("/", environ_base=E).get_data(as_text=True)
        m = re.search(r'<div id="photo-hold">(.*?)</form>', page, re.S)
        return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip() if m else ""
    st.browser, st.go, st.passes, st.restore, st.confirm, st.photo, st.today = browser, go, passes, restore, confirm, photo, today
    shutil.rmtree(photostore.ROOT, ignore_errors=True)
    browser()
    passes()
    return st

def recently_deleted(st):

    st.sql("INSERT INTO sessions (id, household_id, type, stage, shoot_date) VALUES (1, 1, 'family', 'inquiry', '2026-06-20')")
    files = [st.photo(1, "a.nef"), st.photo(1, "b.nef")]
    st.browser().post("/session/1/delete", environ_base=E)
    assert st.sql("SELECT destroy_on FROM deleted_sessions") == [((CALM + timedelta(days=7)).isoformat(),)]
    st.go(1), st.passes()
    name = st.BK.sealed_backup(str(st.A.DB_PATH), None, kind="manual")[0]
    st.browser().post("/client/1/restore/1", environ_base=E)
    return name, files

def last_week_on_notice(st):

    shipped = (CALM - timedelta(days=368)).isoformat()
    st.sql("INSERT INTO sessions (id, household_id, type, stage, shoot_date, sd_shipped) VALUES (1, 1, 'family', 'delivered', ?, ?)", shipped, shipped)
    st.sql("INSERT INTO retention (session_id, keep_days, sel_keep_days, notice) VALUES (1, 365, 365, ?)",
           json.dumps({"seal": [(CALM - timedelta(days=300)).isoformat(), (CALM - timedelta(days=361)).isoformat()]}))
    files = [st.photo(1, "a.nef"), st.photo(1, "b.nef")]
    st.sql("UPDATE sessions SET sd_shipped=? WHERE id=1", shipped)
    st.passes(), st.go(1), st.passes()
    name = st.BK.sealed_backup(str(st.A.DB_PATH), None, kind="manual")[0]
    st.browser().post("/session/1/raw/keep", environ_base=E)
    return name, files

def photos(st):

    return list(st.P.ROOT.rglob("*.lap")) + list((st.vault / "p").rglob("*.lap"))

def copies(st):
    return {p.stem for p in (st.vault / "photos").glob("*.lap")}

@pytest.fixture
def ids(request, studio, monkeypatch):

    if request.param == "2.0.0":
        monkeypatch.setattr(studio.P, "new_id", lambda con: secrets.token_hex(16), raising=False)
    return request.param

IDS = pytest.mark.parametrize("ids", ["2.0.0", "2.0.1"], indirect=True)

def not_ours(st):
    page = st.browser().get("/vault", environ_base=E).get_data(as_text=True)
    m = re.search(r'id="not-ours".*?</section>', page, re.S)
    return re.search(r'name="seen" value="([^"]+)"', m.group(0)).group(1) if m else ""

CASES = pytest.mark.parametrize("make", [recently_deleted, last_week_on_notice], ids=["recently deleted", "keep another year"])

@CASES
def test_nothing_goes_while_the_data_set_aside_is_here_and_the_way_back_works(studio, make):
    st = studio
    name, files = make(st)
    for n in range(2, 10):
        st.go(n), st.passes()
    on_disk = lambda: len(photos(st))
    assert on_disk() == 2
    st.restore(name)
    for n in range(9, 30, 3):
        st.go(n), st.passes(), st.confirm(), st.passes()
        assert on_disk() == 2, n
    assert st.today().startswith("No photos are deleted on their dates until July 26. The data set aside at the restore on June 26 may still need them.")
    back = st.R.set_aside_copies()[0]["stamp"]
    st.restore("aside", stamp=back)
    for n in range(30, 36):
        st.go(n), st.passes(), st.confirm(), st.passes()
    assert on_disk() == 2 and st.sql("SELECT COUNT(*) FROM photo_files WHERE session_id=1") == [(2,)]

@CASES
def test_when_the_folder_goes_what_came_due_gets_a_week_then_goes(studio, make):
    st = studio
    name, files = make(st)
    for n in range(2, 10):
        st.go(n), st.passes()
    st.restore(name)
    gone_on = lapsed = None
    for n in range(9, 60):
        st.go(n), st.passes(), st.confirm(), st.passes()
        if lapsed is None and not list(st.R.aside_root().iterdir()):
            lapsed = n
        if gone_on is None and not photos(st):
            gone_on = n
    assert lapsed == 39 and 7 <= gone_on - lapsed <= 8
    assert st.today() == ""

@CASES
def test_the_owner_lets_deletion_run_and_it_still_gives_a_week(studio, make):
    st = studio
    name, files = make(st)
    for n in range(2, 10):
        st.go(n), st.passes()
    st.restore(name)
    st.passes(), st.confirm(), st.passes()
    stamp = st.R.set_aside_copies()[0]["stamp"]
    c = st.browser()
    c.post("/photos/delete-on-schedule", data={"stamp": "2020-01-01-000000"}, environ_base=E)
    assert st.today()
    c.post("/photos/delete-on-schedule", data={"stamp": stamp}, environ_base=E)
    assert st.today() == "" and st.sql("SELECT COUNT(*) FROM audit WHERE action LIKE 'Photos are deleted on their dates again%'") == [(1,)]
    with st.A.app.app_context():
        assert st.A.photo_deletion_day("2026-06-24") == "2026-07-03"
    gone_on = None
    for n in range(9, 20):
        st.go(n), st.passes()
        if gone_on is None and not photos(st):
            gone_on = n
    assert 16 <= gone_on <= 17
    assert os.path.isdir(st.R.aside_root() / stamp)

@CASES
def test_the_review_says_how_many_sessions_are_due(studio, make):
    st = studio
    name, files = make(st)
    assert st.check(name)["photos_due"] == (0 if make is recently_deleted else 1)
    st.go(9), st.passes()
    assert st.check(name)["photos_due"] == 1
    c = st.browser()
    with c.session_transaction() as s:
        s["restore_tok"] = st.tok
    page = c.get("/vault/restore?step=review", environ_base=E).get_data(as_text=True)
    assert "1 session in this backup is due to have its photos deleted. No photos are deleted on their dates while the data set aside is here" in page

def test_what_the_owner_purges_goes_at_once(studio):
    st = studio
    name, files = recently_deleted(st)
    for n in range(2, 10):
        st.go(n), st.passes()
    st.restore(name)
    st.passes(), st.confirm(), st.passes()
    assert files[0].exists()
    with st.A.app.test_request_context():
        assert st.A.destroy_recently_deleted(1) == 1
    assert not files[0].exists() and not files[1].exists()

def test_a_studio_updated_with_data_set_aside_waits_too(studio):

    st = studio
    name, files = recently_deleted(st)
    for n in range(2, 10):
        st.go(n), st.passes()
    st.restore(name)
    st.sql("DELETE FROM settings WHERE key IN ('deletions_from', 'deletions_released')")
    st.passes(), st.confirm(), st.passes()
    assert files[0].exists() and st.today()

def test_a_new_machine_waits_a_week(studio):

    st = studio
    name, files = recently_deleted(st)
    con = st.A.dbmod.connect(st.A.DB_PATH)
    con.close()
    p = st.check(name)
    p["fresh"] = True
    st.R._reconcile(p, st.A.connect)
    con = st.A.dbmod.connect(st.R.stage_dir() / "crm.db", key=p["key"])
    assert con.execute("SELECT value FROM settings WHERE key='deletions_from'").fetchone()[0] == "wait"
    con.close()

def test_a_gallery_extended_since_the_backup_keeps_its_last_day(studio):
    st = studio
    st.sql("INSERT INTO sessions (id, household_id, type, stage, gallery_id, first_visit) VALUES (1, 1, 'family', 'delivered', 'abcdefabcdefabcdefabcdef', ?)",
           (CALM - timedelta(days=20)).isoformat())
    st.sql("INSERT INTO sessions (id, household_id, type, stage, gallery_id, first_visit) VALUES (2, 1, 'family', 'delivered', 'bbcdefabcdefabcdefabcdef', ?)",
           (CALM - timedelta(days=20)).isoformat())
    for sid in (1, 2):
        st.sql("INSERT INTO galleries (session_id, key, upload_state, uploaded_at, host_fp) VALUES (?, 'k', 'up', '2026-05-20', 'fp')", sid)
    name = st.BK.sealed_backup(str(st.A.DB_PATH), None, kind="manual")[0]
    later = (CALM + timedelta(days=200)).isoformat()
    st.sql("UPDATE galleries SET close_on=? WHERE session_id=1", later)
    st.sql("UPDATE sessions SET extension_used=1 WHERE id=2")
    ends = lambda: [str(st.A.gallery_expires(st.A.q("SELECT * FROM sessions WHERE id=?", (i,), one=True)))[:10] for i in (1, 2)]
    with st.A.app.test_request_context():
        want = ends()
    st.restore(name)
    with st.A.app.test_request_context():
        assert ends() == want and want[0] == later

@IDS
def test_photos_under_recently_deleted_are_nobody_elses_and_come_back(studio, ids):

    st = studio
    st.sql("INSERT INTO sessions (id, household_id, type, stage, shoot_date) VALUES (1, 1, 'family', 'inquiry', '2026-06-20')")
    files = [st.photo(1, "a.nef"), st.photo(1, "b.nef")]
    st.passes()
    assert copies(st) == {f.stem for f in files}
    st.browser().post("/session/1/delete", environ_base=E)
    assert st.sql("SELECT COUNT(*) FROM photo_files") == [(0,)]
    for n in range(1, 7):
        st.go(n), st.passes()
        assert not_ours(st) == "" and all(f.exists() for f in files) and copies(st) == {f.stem for f in files}, n
    con = st.A.connect()
    from vault import backends as B
    assert st.P.drop_not_ours(con, B.LocalBackend(str(st.vault))) == (0, 0)
    con.close()
    st.browser().post("/client/1/restore/1", environ_base=E)
    st.passes()
    assert st.sql("SELECT state FROM photo_files") == [("done",)] * 2 and all(f.exists() for f in files) and copies(st) == {f.stem for f in files}

@IDS
def test_the_page_and_the_files_agree_every_day_of_the_wait(studio, ids):

    st = studio
    name, files = recently_deleted(st)
    for n in range(2, 10):
        st.go(n), st.passes()
    st.restore(name)
    gone_on = None
    for n in range(9, 60):
        st.go(n), st.passes(), st.confirm(), st.passes()
        with st.A.app.test_request_context():
            listed = [r["on"] for r in st.A.recently_deleted(1)]
        here = [f.exists() for f in files] + [f.stem in copies(st) for f in files]
        assert all(here) if listed else not any(here), (n, listed, here)
        assert not_ours(st) == "", n
        gone_on = gone_on or (n if not listed else None)
    assert gone_on == 46

@IDS
def test_photos_only_the_studio_set_aside_knows_wait_for_its_folder(studio, ids):

    st = studio
    st.sql("INSERT INTO sessions (id, household_id, type, stage, shoot_date) VALUES (1, 1, 'family', 'inquiry', '2026-06-20')")
    name = st.BK.sealed_backup(str(st.A.DB_PATH), None, kind="manual")[0]
    files = [st.photo(1, "later.nef")]
    st.passes(), st.go(1), st.passes()
    st.restore(name)
    if ids == "2.0.0":
        st.sql("DROP TABLE IF EXISTS photo_ours")
    gone_on = None
    for n in range(1, 40):
        st.go(n), st.passes()
        folder = any(st.R.aside_root().iterdir())
        if folder:
            assert files[0].exists() and files[0].stem in copies(st) and not_ours(st) == "", n
        elif not files[0].exists():
            gone_on = gone_on or n
        if n == 29:
            assert folder
    if ids == "2.0.1":
        assert gone_on == 32
    else:
        assert files[0].exists() and not_ours(st) == "0-2"

def test_going_back_on_the_last_day_finds_every_photo(studio):
    st = studio
    st.sql("INSERT INTO sessions (id, household_id, type, stage, shoot_date) VALUES (1, 1, 'family', 'inquiry', '2026-06-20')")
    name = st.BK.sealed_backup(str(st.A.DB_PATH), None, kind="manual")[0]
    files = [st.photo(1, "later.nef"), st.photo(1, "deleted.nef")]
    st.passes()
    st.restore(name)
    for n in range(1, 30):
        st.go(n), st.passes()
    st.restore("aside", stamp=st.R.set_aside_copies()[0]["stamp"])
    for n in range(30, 75):
        st.go(n), st.passes(), st.confirm()
    assert st.sql("SELECT COUNT(*) FROM photo_files") == [(2,)] and all(f.exists() for f in files)

@IDS
def test_the_first_reset_lets_go_what_was_under_recently_deleted_as_its_own(studio, ids):
    st = studio
    st.sql("INSERT INTO sessions (id, household_id, type, stage, shoot_date) VALUES (1, 1, 'family', 'inquiry', '2026-06-20')")
    f = st.photo(1, "a.nef")
    st.browser().post("/session/1/delete", environ_base=E)
    with st.A.app.app_context():
        st.A._reset_work()
    for n in range(1, 30):
        st.go(n), st.passes()
        assert f.exists() and not_ours(st) == "", n
    st.go(30), st.passes(), st.go(31), st.passes()
    assert not f.exists()

def test_the_master_key_upgrade_clears_no_copy_a_record_can_bring_back(studio, tmp_path):

    from vault import backends as B
    import pqupgrade
    st = studio
    st.sql("INSERT INTO sessions (id, household_id, type, stage, shoot_date) VALUES (1, 1, 'family', 'inquiry', '2026-06-20')")
    f = st.photo(1, "a.nef")
    old, new = B.LocalBackend.init_root(str(tmp_path / "old")), B.LocalBackend.init_root(str(tmp_path / "new"))
    import io
    for fid in (f.stem, "ab" * 16):
        old.put_stream(st.P.MIRROR + fid + ".lap", io.BytesIO(b"copy"))
    st.browser().post("/session/1/delete", environ_base=E)
    con = st.A.connect()
    pqupgrade.sweep_stale_copies(con, new, [old])
    con.close()
    assert len(old.list(st.P.MIRROR)) == 2

def test_a_restore_that_lands_during_a_long_keeping_pass_is_seen_before_each_delete(studio, monkeypatch):

    st = studio
    name, files = last_week_on_notice(st)
    st.sql("UPDATE retention SET keep_until=NULL, sel_keep_until=NULL")
    for n in range(2, 7):
        st.go(n), st.passes()
    assert len(photos(st)) == 2
    asked, real = [], st.A.app.config["photo_deletions_ok"]
    monkeypatch.setitem(st.A.app.config, "photo_deletions_ok", lambda: (asked.append(1), len(asked) == 1 and real())[1])
    for n in (7, 8, 9):
        asked.clear(), st.go(n)
        with st.A.app.app_context():
            st.A.clock_ok(), st.A.app.config["retention_pass"](), st.A.db().commit()
    assert len(asked) == 2 and len(photos(st)) == 2

def test_a_folder_that_can_not_be_removed_says_what_to_do(studio, monkeypatch):

    st = studio
    name, files = recently_deleted(st)
    st.restore(name)
    monkeypatch.setattr(st.R.shutil, "rmtree", lambda *a, **k: None)
    for n in range(2, 35):
        st.go(n), st.passes(), st.confirm()
    stamp = st.R.set_aside_copies()[0]["stamp"]
    assert f"If this line is still here tomorrow, the app can't remove that folder: delete {stamp} from set-aside in your data folder." in st.today()

def test_photos_sealed_under_the_restored_records_are_found_on_the_way_back(studio):

    st = studio
    shipped = (CALM - timedelta(days=2)).isoformat()
    st.sql("INSERT INTO sessions (id, household_id, type, stage, shoot_date, sd_shipped) VALUES (1, 1, 'family', 'delivered', ?, ?)", shipped, shipped)
    st.photo(1, "a.nef"), st.photo(1, "b.nef")
    st.passes()
    name = st.BK.sealed_backup(str(st.A.DB_PATH), None, kind="manual")[0]
    st.restore(name)
    for n in range(1, 12):
        st.go(n), st.passes(), st.confirm()
    assert st.sql("SELECT DISTINCT state FROM photo_files") == [("sealed",)] and not list(st.P.ROOT.rglob("*.lap"))
    st.restore("aside", stamp=st.R.set_aside_copies()[-1]["stamp"])
    st.passes()
    con = st.A.connect()
    rows = con.execute("SELECT * FROM photo_files").fetchall()
    assert [r["state"] for r in rows] == ["done", "done"] and all(st.P.plain_bytes(r) == b"photo " * 9000 for r in rows)
    con.close()

