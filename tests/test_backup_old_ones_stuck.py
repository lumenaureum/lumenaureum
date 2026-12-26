import json
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}
NIGHT = datetime(2026, 6, 17, 3, 0)

@pytest.fixture
def s(tmp_path, monkeypatch):

    for n in ("store", "second"):
        (tmp_path / n).mkdir()
        (tmp_path / n / ".vault-root").write_text("")
    (tmp_path / "storage.json").write_text(json.dumps({k: {"type": "local", "path": str(tmp_path / v)}
                                                       for k, v in (("primary", "store"), ("secondary", "second"))}))
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    from vault import backends as B, backup as BK, web as VW
    monkeypatch.setattr(BK.sealed_backup, "__defaults__", (None, "db", 2))
    A.night = lambda d, m=0: VW.run_if_due(A.connect, A.DB_PATH, A.FACES, now=NIGHT + timedelta(days=d, minutes=m))
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('setup_complete', '1')")
    con.commit()
    con.close()
    for d in range(2):
        assert A.night(d)
    return A, c, B, BK, tmp_path

def setting(A, k):
    con = A.connect()
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
        return (r[0] if r else "") or ""
    finally:
        con.close()

def locked(monkeypatch, B, folder):
    real = B.LocalBackend.delete

    def delete(self, name):
        if self.root.endswith(folder):
            raise PermissionError(13, "Permission denied", name)
        real(self, name)
    monkeypatch.setattr(B.LocalBackend, "delete", delete)
    return lambda: monkeypatch.setattr(B.LocalBackend, "delete", real)

def files(tmp, n):
    return len([f for f in os.listdir(tmp / n / "db") if f.endswith(".age")])

@pytest.mark.parametrize("where", ["store", "second"])
def test_an_old_backup_that_cannot_go_is_its_own_thing(s, monkeypatch, where):
    A, c, B, BK, tmp = s
    free = locked(monkeypatch, B, where)
    was = files(tmp, "store")
    assert A.night(2) is True
    n = files(tmp, "store")
    assert n >= was and [A.night(2, m) for m in range(1, 5)] == [False] * 4 and files(tmp, "store") == n
    assert not setting(A, "backup_last_error") and not setting(A, "backup_second_error")
    assert "ermission" in setting(A, "backup_prune_error")
    page = c.get("/vault", environ_base=E).get_data(as_text=True)
    assert "Your backups are made, but older ones could not be removed" in page and "The last backup failed" not in page
    assert "older ones could not be removed" in c.get("/alerts", environ_base=E).get_data(as_text=True)
    free()
    assert A.night(3) is True
    assert not setting(A, "backup_prune_error") and files(tmp, "store") == files(tmp, "second")
    assert "could not be removed" not in c.get("/vault", environ_base=E).get_data(as_text=True)

def test_an_update_is_not_stopped_by_it(s, monkeypatch):
    A, _c, B, BK, tmp = s
    for _ in range(3):
        BK.sealed_backup(str(A.DB_PATH), None, "upgrade")
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) SELECT 'upgrade_from', json_group_object(name, 'x' || id) FROM vault_objects WHERE kind='upgrade'")
    con.commit()
    locked(monkeypatch, B, "store")
    A._upgrade_backup(con, "1.9.0")
    assert con.execute("SELECT COUNT(*) FROM vault_objects WHERE kind='upgrade' AND deleted IS NULL").fetchone()[0] == 4
    con.close()

@pytest.mark.parametrize("opens", [True, False])
def test_history_says_whether_the_backup_opened(s, monkeypatch, opens):
    A, c, B, BK, tmp = s
    import auth
    from vault import web as VW
    monkeypatch.setattr(auth, "master_key_opens", lambda k: True)
    monkeypatch.setattr(VW, "check_backup", lambda *a: [("Backups", True, "ok"), ("Second location", opens, "x")])
    c.post("/vault/check", data={"secret": "AGE-SECRET-KEY-PQ-1" + "A" * 30}, environ_base=E)
    con = A.connect()
    (last,) = con.execute("SELECT action FROM audit WHERE action LIKE 'Checked the newest backup%' ORDER BY id DESC LIMIT 1").fetchone()
    con.close()
    assert last == ("Checked the newest backup: it opens" if opens else "Checked the newest backup: it did not open")

def test_a_session_kept_out_of_off_site_backups_is_not_said_to_be_about_room(s, monkeypatch):

    A, c, B, BK, tmp = s
    from vault import offsite
    con = A.connect()
    name = con.execute("SELECT name FROM vault_secondary LIMIT 1").fetchone()[0]
    monkeypatch.setattr(offsite, "is_offsite", lambda b: True)
    monkeypatch.setattr(offsite, "names_of", lambda con_, sids: {name})
    free = locked(monkeypatch, B, "second")
    monkeypatch.setattr(BK, "prune", lambda *a: None)
    assert A.night(2) is True
    con.close()
    assert not setting(A, "backup_prune_error") and "ermission" in setting(A, "backup_home_error")
    for url in ("/vault", "/alerts"):
        page = c.get(url, environ_base=E).get_data(as_text=True)
        assert "A session you keep out of off-site backups still has a copy" in page and "take up more and more room" not in page
    free()
    assert A.night(3) is True and not setting(A, "backup_home_error")

