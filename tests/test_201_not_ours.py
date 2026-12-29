import html
import io
import json
import os
import re
import sys
from datetime import timedelta

import pytest

from clockpin import CALM, freeze_clock
from helpers import fresh_modules, signed_in_client
from real_loops import a_day
from test_restore_check_edges import NS

E = {"REMOTE_ADDR": "127.0.0.1"}

@pytest.fixture
def studios(tmp_path, monkeypatch):

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / ".vault-root").write_text("")

    def studio(name, photos=None):
        dk = sys.modules.get("datakey")
        if dk is not None:
            dk.lock()
        d = tmp_path / name
        d.mkdir()
        (d / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(vault)}}))
        for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_GALLERY_ROOT", "galleries")):
            monkeypatch.setenv(k, str(d / v))
        fresh_modules()
        import app as A
        import photostore as P
        monkeypatch.setattr(P, "PHOTOS_ROOT", photos or d / "photos")
        monkeypatch.setattr(P, "ROOT", (photos or d / "photos") / "sealed")
        freeze_clock(monkeypatch)
        c = signed_in_client(A)
        from vault import backends as B, backup as BK
        s = NS(A=A, P=P, BK=BK, c=c, secret=c.master_secret, vault=vault, data=d, bk=B.LocalBackend(str(vault)), day=0)

        def sql(q, *a):
            con = A.connect()
            try:
                got = [tuple(r) for r in con.execute(q, a).fetchall()]
                con.commit()
                return got
            finally:
                con.close()

        def photo(name):
            con = A.connect()
            fid = P.keep(con, "receipt", name, b"photo " * 9000, A.vault_keys.master_pub(con))["id"]
            con.close()
            return fid

        def night(n=1):
            for _ in range(n):
                s.day += 1
                freeze_clock(monkeypatch, on=CALM + timedelta(days=s.day))
                a_day(monkeypatch, A, night=CALM + timedelta(days=s.day))

        def page(url="/vault"):
            return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", signed_in_client(A).get(url, environ_base=E).get_data(as_text=True))))
        s.sql, s.photo, s.night, s.page = sql, photo, night, page
        return s
    return studio

def in_(vault, sub, ext):
    return {p.name for p in (vault / sub).glob("*" + ext)} if (vault / sub).is_dir() else set()

def test_another_studios_backups_and_photos_outlive_every_timer(studios, tmp_path):
    shared = tmp_path / "photos"
    one = studios("one", photos=shared)
    fids = [one.photo("a.nef"), one.photo("b.nef")]
    one.night(2)
    theirs = in_(one.vault, "db", ".age")
    assert len(theirs) == 2 and {f + ".lap" for f in fids} <= in_(one.vault, "photos", ".lap")
    two = studios("two", photos=shared)
    mine = two.photo("c.nef")
    two.night(70)
    assert theirs <= in_(two.vault, "db", ".age")
    assert {f + ".lap" for f in fids} <= in_(two.vault, "photos", ".lap") and all(two.P.path_of(f).exists() for f in fids)
    assert "Not made by this studio 2 backup files" in two.page() and "and 4 photo files" in two.page()

    c = signed_in_client(two.A)
    c.post("/vault/not-ours/delete", data={"seen": "9-9"}, environ_base=E)
    assert theirs <= in_(two.vault, "db", ".age")
    c.post("/vault/not-ours/delete", data={"seen": "2-4"}, environ_base=E)
    import jobs
    assert jobs.JOBS["not-ours"]["state"] == "done", jobs.JOBS["not-ours"]
    assert not theirs & in_(two.vault, "db", ".age") and len(in_(two.vault, "db", ".age")) == 30
    assert in_(two.vault, "photos", ".lap") == {mine + ".lap"} and two.P.path_of(mine).exists() and not two.P.path_of(fids[0]).exists()
    assert "Not made by this studio" not in two.page()
    assert two.sql("SELECT COUNT(*) FROM audit WHERE action='Deleted 2 backup files and 4 photo files this studio did not make'") == [(1,)]

def test_the_studios_own_leftovers_still_go_after_30_days(studios):

    s = studios("one")
    fid = s.photo("purged.nef")
    s.night()
    name = s.sql("SELECT name FROM vault_objects WHERE kind='db'")[0][0]
    s.sql("DELETE FROM vault_objects")
    s.sql("DELETE FROM photo_files")
    s.night(29)
    assert os.path.exists(s.vault / name) and s.P.path_of(fid).exists() and "Not made by this studio" not in s.page()
    s.night(4)
    assert not os.path.exists(s.vault / name)
    assert not s.P.path_of(fid).exists() and fid + ".lap" not in in_(s.vault, "photos", ".lap")

@pytest.mark.parametrize("how", ["restore", "reset"])
def test_files_from_before_2_0_1_are_known_after_a_restore_and_a_reset(studios, how, monkeypatch):

    s = studios("one")
    name = s.BK.sealed_backup(str(s.A.DB_PATH), None, kind="manual")[0]
    monkeypatch.setattr(s.P, "new_id", lambda con: "ab" * 16, raising=False)
    fid = s.photo("later.nef")
    s.sql("UPDATE photo_files SET id=? WHERE id=?", fid, fid)
    s.night()
    if how == "restore":
        import datakey
        import restore as R
        tok = R.check(name, s.secret, connect=s.A.connect, schema_now=s.A.SCHEMA_VERSION, fresh=False)
        R.apply(tok, s.A.connect, lambda: None)
        datakey.set_unlocked(datakey.unwrap_master(s.secret))
        s.A._unlocked_once.clear()
        s.A.on_unlock()
    else:
        with s.A.app.app_context():
            s.A._reset_work()
    assert s.P.path_of(fid).exists() and not s.sql("SELECT 1 FROM photo_files")
    s.night(29)
    assert s.P.path_of(fid).exists()
    s.night(4)
    assert not s.P.path_of(fid).exists() and fid + ".lap" not in in_(s.vault, "photos", ".lap")

def test_a_backup_its_own_studio_removed_is_no_longer_listed(studios):
    s = studios("one")
    s.bk.put_stream("db/" + "c" * 32 + ".age", io.BytesIO(b"theirs"))
    s.night()
    assert "1 backup file" in s.page()
    os.remove(s.vault / "db" / ("c" * 32 + ".age"))
    s.night()
    assert "Not made by this studio" not in s.page()

def test_setup_says_the_place_holds_backups_and_offers_restore(studios, tmp_path, monkeypatch):
    s = studios("one")
    s.night()
    two = studios("two")
    two.sql("DELETE FROM settings WHERE key='setup_complete'")
    other = tmp_path / "elsewhere"
    other.mkdir()
    two.A.vault_web.write_config({"primary": {"type": "local", "path": str(other)}, "one_disk_ok": True})
    two.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('setup_complete', '1')")
    c = signed_in_client(two.A)
    form = {"primary_type": "local", "primary_path": str(two.vault), "backup_time": "02:40", "only": "primary", "one_disk_ok": "1"}
    r = c.post("/setup/storage", data=form, environ_base=E)
    page = html.unescape(r.get_data(as_text=True))
    assert "This place already holds a studio's backups." in page and f"/vault/restore?folder={two.vault}" in page.replace("%2F", "/")
    assert two.A.vault_web.config()["primary"]["path"] == str(other)
    listed = c.get("/vault/restore", query_string={"folder": str(two.vault)}, environ_base=E).get_data(as_text=True)
    theirs = next(iter(in_(two.vault, "db", ".age")))
    assert f'value="folder:db/{theirs}"' in listed
    import restore as R
    tok = R.check("folder:db/" + theirs, s.secret, connect=two.A.connect, schema_now=two.A.SCHEMA_VERSION, fresh=False, folder=str(two.vault))
    assert R.PENDING[tok]["then"]["clients"] == 0
    c.post("/setup/storage", data=dict(form, has_backups_ok="1"), environ_base=E)
    assert two.A.vault_web.config()["primary"]["path"] == str(two.vault)

def test_the_first_page_of_a_new_install_says_so_too(studios, monkeypatch, tmp_path):
    s = studios("one")
    s.night()
    import setup as S
    monkeypatch.setattr(S, "VAULT_MOUNT", str(s.vault))
    with s.A.app.test_request_context():
        assert s.A._restore.folder_choices() == [str(s.vault)]
        from flask import render_template
        page = render_template("auth_setup_owner.html", used_folder=str(s.vault), keep={}, err=None, min_pw=12, pw_err="", suggestion="", suggest_words="")
    assert f"The backup folder {s.vault} already holds a studio's backups." in page

