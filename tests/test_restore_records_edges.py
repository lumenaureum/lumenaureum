import os
import sqlite3
import sys
from datetime import date, datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import datakey
import restore as R
from clockpin import CALM, freeze_clock

MIN = 60 * 10**9

@pytest.fixture(autouse=True)
def _calm_day(monkeypatch):
    freeze_clock(monkeypatch)

@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(datakey, "KEYRING", tmp_path / "keyring.json")
    monkeypatch.setattr(R, "PENDING", {})
    return tmp_path

def aside(data, *stamps, whole=True):
    for s in stamps:
        d = data / "set-aside" / s
        d.mkdir(parents=True)
        for f in ("crm.db", "keyring.json") if whole else ("crm.db",):
            (d / f).write_text("x")

def test_set_aside_data_goes_on_its_30th_day_and_nothing_else_does(data):
    assert R.set_aside_copies() == [] == R.expiring(date(2026, 12, 22)) and R.expire(date(2026, 12, 22)) == 0
    aside(data, "2026-11-21-235959", "2026-11-22-000000", "2026-11-23-120000", "2026-12-20-120000", "mine")
    assert R.expire(date(2026, 12, 22)) == 2
    assert sorted(os.listdir(data / "set-aside")) == ["2026-11-23-120000", "2026-12-20-120000", "mine"]

def test_today_says_it_a_few_days_before(data):
    aside(data, "2026-11-22-120000", "2026-11-23-120000", "mine")
    first, w = date(2026, 12, 22), R.WARN_DAYS
    assert [x["stamp"] for x in R.expiring(first.replace(day=22 - w))] == ["2026-11-22-120000"]
    assert R.expiring(first.replace(day=21 - w)) == []
    late = R.expiring(date(2026, 12, 30))
    assert [(x["made"], x["gone"]) for x in late] == [(date(2026, 11, 22), date(2026, 12, 30)), (date(2026, 11, 23), date(2026, 12, 30))]

def test_only_whole_copies_are_offered_newest_first(data):
    aside(data, "2026-11-22-120000", "2026-11-23-080910")
    aside(data, "2026-11-24-120000", whole=False)
    assert [(x["stamp"], x["when"]) for x in R.set_aside_copies()] == [("2026-11-23-080910", "2026-11-23T08:09:10"), ("2026-11-22-120000", "2026-11-22T12:00:00")]

def test_a_checked_backup_waits_only_so_long(data, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(R.time, "time", lambda: now[0])
    (data / "restore-check").mkdir()
    R.PENDING["t"] = dict(at=1000.0)
    now[0] = 1000.0 + R.TTL
    assert R.take("other") is None is R.take(None) and R.take("t") and (data / "restore-check").exists()
    now[0] += 1
    assert R.take("t") is None and R.PENDING == {} and not (data / "restore-check").exists()

def name(n):
    return f"db/{n:032x}.age"

def test_a_folders_backups_newest_first_and_the_file_that_may_hold_the_faces(data):
    (data / "db").mkdir()
    for n, at in ((1, 0), (2, 0), (3, 10 * MIN), (4, 10 * MIN + 1), (5, 30 * MIN)):
        (data / name(n)).write_bytes(b"x" * n)
        os.utime(data / name(n), ns=(at, at))
    for other in ("notes.txt", ".hidden.age"):
        (data / "db" / other).write_text("x")
    (data / name(9)).mkdir()
    got = R.folder_backups(str(data))
    assert [r["name"] for r in got] == [name(n) for n in (5, 4, 3, 2, 1)] and got[0]["size"] == 5 and "_ns" not in got[0]
    assert R.folder_partners(str(data), name(1)) == [name(2), name(3)]
    assert R.folder_partners(str(data), name(3)) == [name(4)] and R.folder_partners(str(data), name(4)) == []
    assert R.folder_partners(str(data), name(8)) == [] and R.folder_backups(str(data / "none")) == []

def records(*rows):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE vault_objects (id INTEGER PRIMARY KEY, session_id, kind, name, backend, size, sha256, created, deleted)")
    for i, (kind, n, gone) in enumerate(rows, 1):
        con.execute("INSERT INTO vault_objects (id, kind, name, deleted) VALUES (?,?,?,?)", (i, kind, name(n), gone))
    return con

def test_the_recorded_faces_file_is_the_one_of_the_same_run():
    con = records(("db", 1, None), ("faces", 2, None), ("db", 3, None), ("manual", 4, None), ("manual-faces", 5, None), ("db", 6, None),
                  ("faces", 7, "gone"), ("db", 8, None), ("faces", 9, None))
    assert [R.faces_partner(con, name(n)) for n in (1, 3, 4, 6, 8)] == [name(2), None, name(5), None, name(9)]
    assert R.faces_partner(con, name(2)) is None is R.faces_partner(con, "db/none") is R.faces_partner(sqlite3.connect(":memory:"), name(1))

def test_photos_with_another_key_now():
    assert R._rekeyed(dict(a=b"1", b=b"2", c=b"3", e=b"5"), dict(a=b"1", b=b"x", d=b"4", e=b"5")) == 1
    assert R._wrong_key(ValueError("No matching keys found")) is True and R._wrong_key(ValueError("cut short")) is False

def studio(path, online=(), leftovers=(), backups=(), settings=()):

    con = sqlite3.connect(path)
    con.executescript("""CREATE TABLE sessions (id INTEGER PRIMARY KEY, gallery_id);
        CREATE TABLE galleries (session_id, host_fp, link_was, upload_state, removed_at, close_on);
        CREATE TABLE gallery_leftovers (gallery_id TEXT NOT NULL, host_fp TEXT NOT NULL, added TEXT, PRIMARY KEY (gallery_id, host_fp));
        CREATE TABLE vault_objects (id INTEGER PRIMARY KEY, session_id, kind, name, backend, size, sha256, created, deleted);
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT); CREATE TABLE audit (at, action, who);""")
    for sid, gid, fp, was in online:
        con.execute("INSERT INTO sessions VALUES (?,?)", (sid, gid))
        con.execute("INSERT INTO galleries VALUES (?,?,?,'up',NULL,'2027-01-01')", (sid, fp, was))
    con.executemany("INSERT INTO gallery_leftovers VALUES (?,?,'2026-01-01')", leftovers)
    con.executemany("INSERT INTO vault_objects (kind, name, backend, sha256) VALUES (?,?,?,'s')", backups)
    con.executemany("INSERT INTO settings VALUES (?,?)", settings)
    con.commit()
    con.close()

@pytest.fixture
def reconcile(data, monkeypatch):

    monkeypatch.setattr(R.D, "connect", lambda p, key=None: sqlite3.connect(p))

    def go(then, now=None, **p):
        (data / "restore-check").mkdir()
        studio(data / "restore-check" / "crm.db", **then)
        if now is not None:
            studio(data / "now.db", **now)
        R._reconcile(dict(dict(stage=str(data / "restore-check"), key=b"", fresh=now is None, label="the backup of May 1", stamp="S"), **p),
                     lambda: sqlite3.connect(data / "now.db"))
        con = sqlite3.connect(data / "restore-check" / "crm.db")
        return lambda sql: con.execute(sql).fetchall()
    return go

def test_galleries_after_a_restore(reconcile):
    q = reconcile(then=dict(online=[(1, "both", "h1", ""), (2, "then", "h1", ""), (3, "undo", "h1", ""), (4, "wait2", "h1", "")]),
                  now=dict(online=[(1, "both", "h1", ""), (5, "new", "h2", "newold"), (6, "same", "h2", "same"), (7, "nohost", "", ""), (8, "plain", "h2", "")],
                           leftovers=[("undo", "h1"), ("wait2", "h9"), ("gone", "h1")]))
    assert sorted(g for g, in q("SELECT s.gallery_id FROM galleries g JOIN sessions s ON s.id=g.session_id WHERE g.removed_at IS NULL")) == ["both", "undo"]
    assert q("SELECT upload_state, close_on FROM galleries WHERE session_id=2") == [("removed", None)]

    assert sorted(q("SELECT gallery_id, host_fp FROM gallery_leftovers")) == [("gone", "h1"), ("new", "h2"), ("newold", "h2"), ("plain", "h2"), ("same", "h2"), ("wait2", "h9")]

def test_newer_backups_stay_on_record_once(reconcile):
    q = reconcile(then=dict(backups=[("db", "a", "local")]),
                  now=dict(backups=[("db", "a", "local"), ("db", "a", "s3"), ("faces", "b", "local"), ("session", "c", "local")]))
    assert q("SELECT name, backend, sha256 FROM vault_objects ORDER BY name, backend") == [("a", "local", "s"), ("a", "s3", "s"), ("b", "local", "s")]

@pytest.mark.parametrize("p,due,why", [({}, None, None), (dict(rotate=True), CALM.isoformat(), None),
                                       (dict(other_key=True), CALM.isoformat(), "restore")])
def test_a_rotation_asked_for_is_asked_again(reconcile, p, due, why):
    q = reconcile(then=dict(settings=[("master_pending", "x")]), now={}, **p)
    got = dict(q("SELECT key, value FROM settings"))
    assert (got.get("rotate_due"), got.get("rotate_why")) == (due, why) and "master_pending" not in got

def test_the_history_line_says_what_came_back(reconcile):
    q = reconcile(then={}, faces="restored", waiting=True, stamp="")
    said = q("SELECT action, who FROM audit")
    assert said == [("Restored the backup of May 1; the face photos came back with it; the new master key that was waiting in the backup was "
                     "not carried over", "Owner")]
    assert abs((datetime.now() - datetime.fromisoformat(q("SELECT at FROM audit")[0][0])).total_seconds()) < 60

def test_a_faces_file_that_does_not_open_leaves_the_faces_here(data, monkeypatch):
    from vault import backends as B, seal as S, unpack
    bk = B.LocalBackend.init_root(str(data / "v"))
    stage = data / "stage"
    (stage / "faces").mkdir(parents=True)
    assert R.open_faces(name(1), "no key", bk, stage) is False and not (stage / "faces").exists()
    for real in (S.Mismatch("other"), unpack.NotOurs()):
        def fails(*_a, e=real):
            raise e
        monkeypatch.setattr(S, "fetched", fails)
        with pytest.raises(type(real)):
            R.open_faces(name(1), "no key", bk, stage)

def test_a_database_from_before_a_table_says_nothing_of_it():
    con = sqlite3.connect(":memory:")
    assert R.online(con) == {} and R.not_here(con) == (0, 0) and R._photo_keys(con) == {}
    con.execute("CREATE TABLE galleries (session_id, upload_state)")
    assert R.online(con) == {}
    con.executescript("""CREATE TABLE sessions (id, gallery_id); INSERT INTO sessions VALUES (1, 'g1'), (2, 'g2'), (3, '');
                         INSERT INTO galleries VALUES (1, 'up'), (2, 'removed'), (3, 'up');""")
    assert R.online(con) == {"g1": (1, "", "")}

def test_photos_whose_files_are_not_here(monkeypatch, data):
    import photostore
    (data / "a").write_text("x")
    monkeypatch.setattr(photostore, "path_of", lambda i: data / i)
    con = sqlite3.connect(":memory:")
    con.executescript("CREATE TABLE photo_files (id, mirrored, state, session_id, fkey); INSERT INTO photo_files VALUES "
                      "('a', 1, 'done', 1, 'k'), ('b', 1, 'done', 1, NULL), ('c', NULL, 'done', 1, 'k'), ('d', NULL, 'partial', 1, 'k');")
    gone, mirrored = R.not_here(con)
    assert (gone, mirrored) == (2, 1) and set(R._photo_keys(con)) == {"a", "b", "c"} and R._photo_keys(con)["a"] == R._photo_keys(con)["c"]

def test_an_uploaded_backup_the_studio_made_has_its_faces_file_checked_too(data):
    con = records(("db", 1, None), ("faces", 2, None))
    con.execute("UPDATE vault_objects SET sha256=?, backend='s3' WHERE id=1", (R._file_sha(__file__),))
    con.execute("UPDATE vault_objects SET sha256='faces sha', backend='s3' WHERE id=2")

    class Kept:
        def __getattr__(self, k):
            return (lambda: None) if k == "close" else getattr(con, k)
    assert R.upload_partner_sha(Kept, __file__) == "faces sha" and R.upload_partner_sha(None, __file__) is None
    con.execute("INSERT INTO vault_objects (id, kind, name, backend, sha256) VALUES (3, 'faces', ?, 'local', 'local sha')", (name(2),))
    assert R.upload_partner_sha(Kept, __file__) == "local sha"
    con.execute("DELETE FROM vault_objects WHERE kind='faces'")
    assert not R.upload_partner_sha(Kept, __file__) and not R.upload_partner_sha(Kept, R.__file__)

def test_the_owners_password_before_and_after(data, monkeypatch):
    import auth
    opens = dict(now=b"key", then=b"key", other=b"old key")

    def unwrap(pw, ring=None, wait=0):
        if pw not in opens or ring is not None and pw != "then":
            raise ValueError("no")
        return opens[pw]
    monkeypatch.setattr(auth, "unwrap_password_limited", unwrap)
    monkeypatch.setattr(datakey, "unwrap_password", unwrap)
    monkeypatch.setattr(datakey, "dk", lambda: b"key")
    assert [R.password_ok(p) for p in ("now", "other", "wrong", None)] == [True, False, False, False]
    R.PENDING["t"] = dict(at=R.time.time(), stage=str(data))
    assert [R.same_password("t", p) for p in ("then", "now", "", None)] == [True, False, False, False] and R.same_password("gone", "then") is False

def test_a_copy_made_before_a_reset_finds_its_faces_the_old_way_only_when_it_must(monkeypatch):
    from vault import web as W
    asked = []
    monkeypatch.setattr(W, "reset_faces_before_161", lambda con: asked.append(1) or {name(1): name(2)})
    con = records(("reset", 1, None), ("reset", 2, None), ("reset", 3, None), ("reset-faces", 4, None), ("db", 5, None))
    assert R.faces_partner(con, name(3)) == name(4) and R.faces_partner(con, name(5)) is None and asked == []
    assert R.faces_partner(con, name(1)) == name(2) and asked == [1]

def test_a_database_with_neither_table_whole_has_no_gallery_online():
    con = sqlite3.connect(":memory:")
    con.executescript("CREATE TABLE galleries (session_id); CREATE TABLE sessions (id)")
    assert R.online(con) == {}

