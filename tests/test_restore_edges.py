import contextlib
import io
import json
import os
import sqlite3
import sys
import tarfile
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import datakey
import restoreswap as RS
from clockpin import freeze_clock
from vault import backends as B, backup as BK, keys as K, unpack as U

@pytest.fixture(autouse=True)
def _calm_day(monkeypatch):
    freeze_clock(monkeypatch)

def tar(*members):

    t = io.BytesIO()
    with tarfile.open(fileobj=t, mode="w") as tf:
        for name, body, *to in members:
            ti = tarfile.TarInfo(name)
            if to:
                ti.type, ti.linkname = body, to[0]
            elif body is None:
                ti.type = tarfile.DIRTYPE
            else:
                ti.size = len(body)
            tf.addfile(ti, io.BytesIO(body) if isinstance(body, bytes) and not to else None)
    return t.getvalue()

@pytest.fixture
def plain(monkeypatch):

    @contextlib.contextmanager
    def opened(data, idents):
        with tarfile.open(fileobj=io.BytesIO(data), mode="r|") as tf:
            yield tf
    monkeypatch.setattr(U, "opened", opened)

def test_clean_names():
    assert all(U.clean(n) is True for n in ("a", "a/b.jpg", "...", "a" * 4095))
    assert not any(U.clean(n) for n in ("", "/a", "a/", "a//b", ".", "a/./b", "..", "a/../b", "a\0b", "a" * 4096))

def test_a_bundle_holds_only_its_files_each_once(plain, tmp_path):
    names = ("crm.db", "settings.json")
    for bad in ([("crm.db", b"1"), ("crm.db", b"2")], [("crm.db", b"1"), ("other", b"2")], [("crm.db", None)],
                [("crm.db", tarfile.SYMTYPE, "x")], []):
        with pytest.raises(ValueError):
            U.bundle(tar(*bad), [], str(tmp_path), names)
        assert os.listdir(tmp_path) == []
    U.bundle(tar(("crm.db", b"db"), ("settings.json", b"{}")), [], str(tmp_path), names, leave=("settings.json",))
    assert os.listdir(tmp_path) == ["crm.db"] and (tmp_path / "crm.db").read_bytes() == b"db"
    assert (tmp_path / "crm.db").stat().st_mode & 0o777 == 0o600

def test_faces_says_what_the_file_was(plain, tmp_path):
    assert U.faces(tar(("crm.db", b"x")), [], str(tmp_path)) is None
    assert U.faces(tar(), [], str(tmp_path)) is False
    assert os.listdir(tmp_path) == []
    got = tar(("faces", None), ("faces/7.jpg", b"7"), ("faces/" + "9" * 19 + ".jpg", b"9"), ("faces/07.jpg", b"no"),
              ("faces/0.jpg", b"no"), ("faces/" + "1" * 20 + ".jpg", b"no"), ("faces/7.jpg.tmp", b"no"))
    assert U.faces(got, [], str(tmp_path)) is True
    assert sorted(os.listdir(tmp_path / "faces")) == ["7.jpg", "9" * 19 + ".jpg"]

def test_a_file_shorter_than_it_says_is_refused(tmp_path):
    with pytest.raises(ValueError):
        U.write_new(str(tmp_path / "a"), io.BytesIO(b"12"), 3)
    (tmp_path / "there").write_bytes(b"mine")
    os.symlink(tmp_path / "there", tmp_path / "link")
    for name in ("there", "link"):
        with pytest.raises(FileExistsError):
            U.write_new(str(tmp_path / name), io.BytesIO(b"x"), 1)
    assert (tmp_path / "there").read_bytes() == b"mine"

def test_archive_links(tmp_path):

    ok = tmp_path / "ok"
    ok.mkdir()
    with U.tree(io.BytesIO(tar(("s/a", b"1"), ("s/b", tarfile.LNKTYPE, "s/a"))), str(ok)):
        pass
    assert (ok / "s" / "b").read_bytes() == b"1" and os.listdir(ok) == ["s"]
    for bad in ([("d/a", b"1"), ("l", tarfile.SYMTYPE, "d"), ("b", tarfile.LNKTYPE, "l/a")],
                [("a", b"1"), ("l", tarfile.SYMTYPE, "a"), ("l", b"2")]):
        no = tmp_path / "no"
        no.mkdir()
        with pytest.raises(U.NotOurs):
            with U.tree(io.BytesIO(tar(*bad)), str(no)):
                pass
        assert os.listdir(no) == []
        no.rmdir()

@pytest.mark.parametrize("have,comes", [("x", "x/y"), ("x/y", "x")])
def test_archives_never_swap_a_folder_for_a_file(tmp_path, have, comes):
    with U.tree(io.BytesIO(tar((have, b"have"))), str(tmp_path)):
        pass
    with pytest.raises(U.NotOurs):
        with U.tree(io.BytesIO(tar((comes, b"comes"))), str(tmp_path)):
            pass
    assert (tmp_path / have).read_bytes() == b"have" and os.listdir(tmp_path) == ["x"]

def test_a_link_in_an_archive_counts_as_a_file_when_archives_join(tmp_path):

    with U.tree(io.BytesIO(tar(("x/a", b"1"), ("f", b"2"))), str(tmp_path)):
        pass
    with U.tree(io.BytesIO(tar(("d/b", b"3"), ("f", tarfile.SYMTYPE, "d"))), str(tmp_path)):
        pass
    assert os.readlink(tmp_path / "f") == "d"
    with pytest.raises(U.NotOurs):
        with U.tree(io.BytesIO(tar(("d/c", b"4"), ("x", tarfile.SYMTYPE, "d"))), str(tmp_path)):
            pass
    assert os.listdir(tmp_path / "x") == ["a"] and not (tmp_path / "x").is_symlink()

@pytest.fixture
def vault(tmp_path):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    K.init(con)
    bk = B.LocalBackend.init_root(str(tmp_path / "v"))

    def add(kind, days=0, name=None, backend=None):
        name = name or f"db/{len(bk.list()):032x}.age"
        bk.put_stream(name, io.BytesIO(name.encode()))
        con.execute("INSERT INTO vault_objects (session_id, kind, name, backend, size, sha256, created) VALUES (NULL,?,?,?,1,?,?)",
                    (kind, name, backend or bk.kind, "sha-" + name, (datetime.now() - timedelta(days=days, hours=1)).isoformat(timespec="seconds")))
        return name
    yield con, bk, add
    con.close()

@pytest.mark.parametrize("kind,keep", [("db", 5), ("faces", 5), ("manual", 10), ("manual-faces", 10), ("upgrade", 3),
                                       ("upgrade-faces", 3)])
def test_the_newest_of_each_kind_stay(vault, kind, keep):
    con, bk, add = vault
    names = [add(kind) for _ in range(keep + 2)]
    BK.prune(con, [bk], 5)
    assert sorted(bk.list()) == sorted(names[2:])

@pytest.mark.parametrize("kind", ["reset", "reset-faces", "manual", "manual-faces", "upgrade", "upgrade-faces", "found"])
def test_these_go_after_30_days_and_nightly_ones_do_not(vault, kind):
    con, bk, add = vault
    con.execute("INSERT INTO settings (key, value) VALUES ('vault_master_pub', 'pub')")
    night = add("db", 400)
    at30, _gone = (add(kind, days, f"db/{K.made_name('pub')}.age") for days in (30, 31))
    BK.prune(con, [bk], 5)
    assert sorted(bk.list()) == sorted([night, at30])

def test_a_reset_sessions_archive_stays_for_the_whole_30th_day(vault):
    con, bk, add = vault
    for sid, days in ((1, 30), (2, 31)):
        con.execute("UPDATE vault_objects SET session_id=? WHERE name=?", (sid, add("session", days, f"s/{sid}.age")))
        con.execute("INSERT INTO vault_keys (session_id, pub, wrapped, orphaned) VALUES (?, 'p', 'w', ?)",
                    (sid, (datetime.now() - timedelta(days=days, hours=1)).isoformat(" ", "seconds")))
    BK.prune(con, [bk], 5)
    assert bk.list() == ["s/1.age"] and con.execute("SELECT session_id FROM vault_keys").fetchall() == [(1,)]

def test_a_backup_takes_only_its_own_files_and_a_stray_link_never_stops_it(tmp_path, monkeypatch):
    secret, pub = K.generate_master()
    (tmp_path / "keyring.json").write_text("ring")
    (tmp_path / "faces").mkdir()
    (tmp_path / "faces" / "1.jpg").write_bytes(b"face")
    os.symlink(tmp_path / "nowhere", tmp_path / "faces" / "2.jpg")
    bk = B.LocalBackend.init_root(str(tmp_path / "v"))
    db = str(tmp_path / "live.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    K.init(con)
    K.set_master_pub(con, pub)
    con.commit()
    con.close()
    monkeypatch.setattr(BK.D, "connect", sqlite3.connect)
    monkeypatch.setattr(BK.D, "snapshot", lambda dest, src_path: open(dest, "wb").write(open(src_path, "rb").read()))
    monkeypatch.setattr(datakey, "KEYRING", tmp_path / "keyring.json")
    monkeypatch.setattr(BK.W, "store_backends", lambda: [bk])
    monkeypatch.setattr(BK, "EXTRAS", [lambda: [("settings.json", b"{}"), ("storage.json", b""), ("notes.txt", b"no")], lambda: None])
    name, faces = BK.sealed_backup(db, str(tmp_path / "faces"))

    def holds(n):
        with U.opened(os.path.join(bk.root, n), [K.parse_secret(secret)]) as tf:
            return [m.name for m in tf]
    assert holds(name) == ["crm.db", "keyring.json", "settings.json"]
    assert holds(faces) == ["faces", "faces/1.jpg"]

def test_a_backup_with_a_copy_somewhere_not_set_up_here_is_left_alone(vault):
    con, bk, add = vault
    name = add("db")
    con.execute("INSERT INTO vault_objects (session_id, kind, name, backend, size, sha256, created) VALUES (NULL,'db',?,'elsewhere',1,'x','2026-01-01T00:00:00')", (name,))
    BK._drop(con, {bk.kind: bk}, name, datetime.now())
    assert bk.list() == [name]
    assert con.execute("SELECT COUNT(*) FROM vault_objects WHERE deleted IS NULL").fetchone()[0] == 2

def test_a_file_with_no_record_is_taken_in_and_has_no_fingerprint_of_its_own(vault):
    con, bk, add = vault
    mine = add("db")
    bk.put_stream("db/" + "f" * 32 + ".age", io.BytesIO(b"stray"))
    BK.prune(con, [bk], 5)
    stray = "db/" + "f" * 32 + ".age"
    assert con.execute("SELECT kind, size, backend FROM vault_objects WHERE name=?", (stray,)).fetchall() == [("found", 5, bk.kind)]
    assert BK.recorded_sha(con, stray) is None and BK.recorded_sha(con, "db/none.age") is None
    assert BK.recorded_sha(con, mine) == BK.recorded_sha(con, mine, bk.kind) == "sha-" + mine
    assert BK.recorded_sha(con, mine, "elsewhere") is None

LIVE = {"crm.db": "live db", "crm.db-wal": "live wal", "keyring.json": "live ring", "storage.json": "live storage"}
STAGED = {"crm.db": "new db", "keyring.json": "new ring", "deletions.restored.json": "new deletions"}
STAMP = "2026-12-22-101010"

@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "data"
    (d / RS.STAGE / RS.BESIDE).mkdir(parents=True)
    (d / RS.STAGE / RS.BESIDE / "README.txt").write_text("about")
    (d / "faces").mkdir()
    (d / "faces" / "1.jpg").write_text("live face")
    for f, t in LIVE.items():
        (d / f).write_text(t)
    for f, t in STAGED.items():
        (d / RS.STAGE / f).write_text(t)
    monkeypatch.setattr(datakey, "KEYRING", d / "keyring.json")
    monkeypatch.setattr(datakey, "mark_floor", lambda: None)
    return d

def files(d):
    return {str(p.relative_to(d)): p.read_text() for p in sorted(d.rglob("*")) if p.is_file()}

BEFORE = dict(LIVE, **{"faces/1.jpg": "live face"})

def cut_at(monkeypatch, n):

    real, k = RS._move, [0]

    def mv(a, b):
        k[0] += 1
        if k[0] == n:
            raise OSError("no")
        real(a, b)
    monkeypatch.setattr(RS, "_move", mv)

def test_a_swap_moves_the_studio_aside_and_the_backup_in(data):
    RS.swap(STAMP, True)
    a = f"set-aside/{STAMP}/"
    assert files(data) == dict(STAGED, **{"faces/1.jpg": "live face", a + "README.txt": "about"},
                               **{a + f: t for f, t in LIVE.items()})
    assert RS.recover() == "" and not (data / RS.STAGE).exists()

def test_staged_faces_take_the_place_of_the_ones_here(data):
    (data / RS.STAGE / "faces").mkdir()
    (data / RS.STAGE / "faces" / "1.jpg").write_text("new face")
    RS.swap(STAMP, True)
    assert (data / "faces" / "1.jpg").read_text() == "new face"
    assert (data / "set-aside" / STAMP / "faces" / "1.jpg").read_text() == "live face"

@pytest.mark.parametrize("n", range(1, 9))
def test_a_swap_that_fails_at_any_move_leaves_the_data_as_it_was(data, monkeypatch, n):
    cut_at(monkeypatch, n)
    with pytest.raises(OSError, match="no"):
        RS.swap(STAMP, True)
    got = {f: t for f, t in files(data).items() if not f.startswith(RS.STAGE)}
    assert got == BEFORE and not RS.pending()
    assert not (data / "set-aside" / STAMP).exists()

def test_nothing_staged_means_nothing_moves(data):
    (data / RS.STAGE / "keyring.json").unlink()
    with pytest.raises(FileNotFoundError):
        RS.swap(STAMP, True)
    assert {f: t for f, t in files(data).items() if not f.startswith(RS.STAGE)} == BEFORE and not RS.pending()

def mark(data, **k):
    m = dict(v=1, stamp=STAMP, out=[f for f in RS.OUT_ORDER if f in LIVE], back=False)
    m["in"] = [f for f in RS.IN_ORDER if f in STAGED]
    RS._write_mark(data, dict(m, **k))

def test_a_swap_written_down_but_not_begun_is_finished(data):
    mark(data)
    assert RS.recover() == "finished"
    assert (data / "crm.db").read_text() == "new db" and (data / "set-aside" / STAMP / "crm.db").read_text() == "live db"
    assert not RS.pending() and not (data / RS.STAGE).exists()

def test_a_swap_that_lost_a_staged_file_is_taken_back(data):

    mark(data)
    (data / RS.STAGE / "crm.db").unlink()
    assert RS.recover() == "undone" and files(data) == BEFORE

def test_a_swap_being_taken_back_is_never_turned_round(data):
    mark(data, back=True)
    assert RS.recover() == "undone" and files(data) == BEFORE

def test_a_live_file_gone_from_both_places_stops_everything(data):
    mark(data)
    (data / RS.STAGE / "crm.db").unlink()
    (data / "keyring.json").unlink()
    with pytest.raises(RS.Stuck):
        RS.recover()
    assert RS.pending() and (data / "crm.db").read_text() == "live db"

@pytest.mark.parametrize("bad", [dict(stamp="../2026-12-22-101010"), dict(stamp="2026-12-22-1010101"), dict(out=["crm.db", "../x"]),
                                 {"in": ["crm.db", "keyring.json", "app.py"]}, {"in": ["crm.db"]}, {"in": ["keyring.json"]}])
def test_a_marker_that_names_anything_else_moves_nothing(data, bad):
    mark(data, **bad)
    was = files(data)
    with pytest.raises(RS.Stuck):
        RS.recover()
    assert files(data) == was

def test_an_unfinished_check_is_dropped_only_by_the_app(data):
    (data / RS.UPLOAD).mkdir()
    (data / (RS.MARK + ".tmp")).write_text("half")
    assert RS.recover(drop_check=False) == "" and (data / RS.STAGE).exists() and (data / RS.UPLOAD).exists()
    assert RS.recover() == "" and files(data) == BEFORE

def test_no_data_folder_is_no_restore(tmp_path, monkeypatch):
    monkeypatch.setattr(datakey, "KEYRING", tmp_path / "none" / "keyring.json")
    assert RS.recover() == ""

def test_the_marker_is_for_the_owner_only_and_says_what_moves(data):
    mark(data)
    m = json.loads((data / RS.MARK).read_text())
    assert m["stamp"] == STAMP and (data / RS.MARK).stat().st_mode & 0o777 == 0o600
    assert RS._read_mark(data) == m

class Killed(BaseException):
    pass

def kill_at(monkeypatch, n):
    real, k = RS._move, [0]

    def mv(a, b):
        k[0] += 1
        if k[0] == n:
            raise Killed
        real(a, b)
    monkeypatch.setattr(RS, "_move", mv)
    return real

@pytest.mark.parametrize("n", range(1, 9))
def test_a_swap_killed_at_any_move_is_finished_at_the_next_start(data, monkeypatch, n):
    real = kill_at(monkeypatch, n)
    with pytest.raises(Killed):
        RS.swap(STAMP, True)
    monkeypatch.setattr(RS, "_move", real)
    assert RS.recover(drop_check=False) == "finished"
    a = f"set-aside/{STAMP}/"
    assert files(data) == dict(STAGED, **{"faces/1.jpg": "live face", a + "README.txt": "about"}, **{a + f: t for f, t in LIVE.items()})
    assert not (data / RS.STAGE).exists()

@pytest.mark.parametrize("n", range(1, 7))
def test_a_swap_killed_while_it_is_taken_back_is_taken_back_at_the_next_start(data, monkeypatch, n):
    (data / RS.STAGE / "faces").mkdir()
    (data / RS.STAGE / "faces" / "1.jpg").write_text("new face")
    real, k = RS._move, [0]

    def mv(a, b):
        k[0] += 1
        if k[0] == 9:
            raise OSError("no")
        if k[0] == 9 + n:
            raise Killed
        real(a, b)
    monkeypatch.setattr(RS, "_move", mv)
    with pytest.raises(Killed):
        RS.swap(STAMP, True)
    assert json.loads((data / RS.MARK).read_text())["back"] is True
    monkeypatch.setattr(RS, "_move", real)
    assert RS.recover() == "undone" and files(data) == BEFORE

@pytest.mark.parametrize("whole", [True, False])
def test_the_largest_and_the_smallest_restore_are_finished(data, whole):
    if whole:
        (data / "crm.db-shm").write_text("live shm")
        (data / RS.STAGE / "faces").mkdir()
        for f in RS.IN_ORDER:
            if f != "faces":
                (data / RS.STAGE / f).write_text("new")
        mark(data, out=list(RS.OUT_ORDER), **{"in": list(RS.IN_ORDER)})
    else:
        mark(data, out=[], **{"in": ["crm.db", "keyring.json"]})
    assert RS.recover() == "finished"
    assert (data / "set-aside" / STAMP / "crm.db").exists() is whole

def test_a_new_install_sets_nothing_aside_but_a_stray_faces_folder(data):

    import shutil
    shutil.rmtree(data / RS.STAGE / RS.BESIDE)
    RS.swap(STAMP, False)
    assert not (data / "set-aside").exists() and (data / "crm.db").read_text() == "new db" and (data / "faces" / "1.jpg").exists()

@pytest.mark.parametrize("text", ["", "[]", "{}", "null"])
def test_a_marker_that_cannot_be_read_stops_the_start(data, capsys, text):
    (data / RS.MARK).write_text(text)
    was = files(data)
    with pytest.raises(SystemExit) as e:
        RS.at_start()
    assert str(data / RS.STAGE) in str(e.value) and str(data / RS.ASIDE) in capsys.readouterr().err and files(data) == was

def test_the_start_says_what_it_did(data, monkeypatch, capsys):
    monkeypatch.setitem(RS.LAST, "did", "")
    assert RS.at_start() == "" == RS.LAST["did"] and capsys.readouterr().out == ""
    for f, t in STAGED.items():
        (data / RS.STAGE).mkdir(exist_ok=True)
        (data / RS.STAGE / f).write_text(t)
    mark(data)
    assert RS.at_start() == "finished" == RS.LAST["did"] and RS.SAID["finished"] in capsys.readouterr().out

def test_taking_a_swap_back_never_deletes_a_database_left_in_the_set_aside_folder(data):

    mark(data, out=["keyring.json"])
    (data / RS.STAGE / "crm.db").unlink()
    (data / "crm.db").unlink()
    (data / "set-aside" / STAMP).mkdir(parents=True)
    (data / "set-aside" / STAMP / "crm.db").write_text("someone's")
    assert RS.recover() == "undone" and (data / "set-aside" / STAMP / "crm.db").read_text() == "someone's"

