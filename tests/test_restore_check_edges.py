import json
import os
import re
import shutil
import sys
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import TEST_PASSWORD, fresh_modules, unlock_new_install

@pytest.fixture
def st(tmp_path, monkeypatch):

    data, vault = tmp_path / "data", tmp_path / "vault"
    data.mkdir()
    vault.mkdir()
    (vault / ".vault-root").write_text("")
    (data / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(vault)}}))
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_GALLERY_ROOT", "galleries"), ("CRM_PHOTOS_ROOT", "photos")):
        monkeypatch.setenv(k, str(data / v))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    secret = unlock_new_install(A)
    import datakey
    import restore as R
    from vault import backup as BK
    s = NS(A=A, R=R, BK=BK, dk=datakey, secret=secret, data=data, vault=vault)

    def sql(q, *a):
        con = A.connect()
        try:
            got = con.execute(q, a).fetchall()
            con.commit()
            return [tuple(r) for r in got]
        finally:
            con.close()

    def face(text):
        A.FACES.mkdir(exist_ok=True)
        datakey.write_sealed(A.FACES / "1.jpg", text, "face:1", label="faces")

    def check(source, key=secret, **k):
        s.tok = R.check(source, key, **dict(dict(connect=A.connect, schema_now=A.SCHEMA_VERSION, fresh=False), **k))
        return R.PENDING[s.tok]

    def refused(words, source, key=secret, **k):
        with pytest.raises(R.Refused) as e:
            check(source, key, **k)
        assert words in str(e.value) and R.PENDING == {} and not R.stage_dir().exists() and not R.upload_dir().exists()
    s.sql, s.face, s.check, s.refused = sql, face, check, refused
    sql("INSERT INTO households (name) VALUES ('Client A')")
    face(b"old face")
    s.name, s.faces = BK.sealed_backup(str(A.DB_PATH), str(A.FACES), kind="manual")
    sql("INSERT INTO households (name) VALUES ('Client B')")
    face(b"new face")
    return s

def upload(path, filename="mine.age"):
    return NS(filename=filename, save=lambda to: shutil.copy(path, to))

def test_a_backup_of_this_studio_is_opened_with_its_faces(st):
    p = st.check(st.name)
    made = st.sql("SELECT created FROM vault_objects WHERE name=?", st.name)[0][0]
    assert p["label"] == f"the backup of {st.R.formats.moment(made)}" and p["checked"] is True and p["faces"] == "restored" and p["aside"] is False
    assert (p["then"]["clients"], p["now"]["clients"]) == (1, 2) and p["fresh"] is False
    assert [p[k] for k in ("older_key", "rotate", "waiting", "other_key", "relink", "gone_photos", "gone_other", "new_inq", "down", "marked", "went_back")] == \
        [False, False, False, False, 0, 0, 0, 0, [], [], ""]
    assert sorted(os.listdir(st.R.stage_dir())) == ["crm.db", "faces", "keyring.json", "storage.json"] and not st.R.upload_dir().exists()

def test_what_would_go_and_what_asks_for_attention(st):

    A, sql = st.A, st.sql
    sql("INSERT INTO households (id, name) VALUES (9, 'Client G')")
    for sid, gid in ((1, "then"), (2, "now")):
        sql("INSERT INTO sessions (id, household_id, type, stage, gallery_id) VALUES (?, 9, 'family', 'booked', ?)", sid, gid)
        sql("INSERT INTO galleries (session_id, key, upload_state, host_fp) VALUES (?, 'k', ?, 'h')", sid, "up" if sid == 1 else "removed")

    def photo(i, sid):
        sql("INSERT INTO photo_files (id, session_id, kind, name, size, received, ct_len, records, fkey, state, created) VALUES (?,?,'raw',?,1,1,1,1,'k','done','')", i, sid, i)
    photo("0" * 32, 1)
    name = st.BK.sealed_backup(str(A.DB_PATH), None, kind="manual")[0]
    photo("1" * 32, 1)
    photo("2" * 32, 1)
    photo("3" * 32, None)
    sql("UPDATE galleries SET upload_state=CASE session_id WHEN 1 THEN 'removed' ELSE 'up' END")
    sql("INSERT INTO settings (key, value) VALUES ('rotate_due', '2026-06-01')")
    p = st.check(name)
    assert (p["gone_photos"], p["gone_other"], p["down"], p["marked"], p["rotate"]) == (2, 1, ["now"], ["then"], True)
    assert p["faces"] == "none" and (p["missing"], p["missing_mirrored"]) == (1, 0)

def test_refusals_of_a_recorded_backup(st, monkeypatch):
    from vault import keys as K
    other = K.generate_master()[0]
    st.refused("That master key doesn't open this backup", st.name, other)
    for source in ("", "db/../x.age", "crm.db", "folder:" + st.name):
        st.refused("Choose a backup from the list", source)
    st.refused("Choose a backup from the list", st.name, fresh=True)
    st.refused("made by a newer version of Lumen Aureum", st.name, schema_now=st.A.SCHEMA_VERSION - 1)
    st.refused("That file holds only face photos", st.faces)
    real = st.sql("SELECT sha256 FROM vault_objects WHERE name=?", st.faces)[0][0]
    st.sql("UPDATE vault_objects SET sha256='00' WHERE name=?", st.faces)
    st.refused("The face photos file made with this backup is not the one the app made", st.name)
    st.sql("UPDATE vault_objects SET sha256=? WHERE name=?", real, st.faces)
    st.sql("UPDATE vault_objects SET sha256='00' WHERE name=?", st.name)
    st.refused("not the one the app made: its fingerprint differs", st.name)
    os.remove(st.vault / st.name)
    st.refused("isn't in the backup folder any more", st.name)
    st.sql("INSERT INTO settings (key, value) VALUES ('master_pending', ?)", json.dumps(dict(pub="age1", due="2026-06-19T16:00:00+00:00")))
    st.refused("A new master key is waiting to take effect on Fri Jun 19 at 4:00 pm", st.name)

def test_a_file_chosen_by_hand(st, tmp_path):
    db, faces = st.vault / st.name, st.vault / st.faces
    p = st.check("upload", upload=upload(db, "C:/x/" + "n" * 90))
    assert p["label"] == "the file " + "n" * 80 and p["checked"] is False and p["faces"] == "upload" and not st.R.upload_dir().exists()
    assert st.check("upload", upload=upload(db), faces_upload=upload(faces, ""))["faces"] == "upload"
    assert st.check("upload", upload=upload(db), faces_upload=upload(faces))["faces"] == "restored"
    st.refused("Choose the backup file first", "upload")
    st.refused("Choose the backup file first", "upload", upload=upload(db, ""))
    junk = tmp_path / "junk"
    junk.write_bytes(b"notes")
    st.refused("damaged or isn't a Lumen Aureum backup", "upload", upload=upload(junk))
    not_it = "The face photos file you chose is not the one the app made with this backup"
    st.refused(not_it, "upload", upload=upload(db), faces_upload=upload(junk))

    st.face(b"another run")
    other = st.BK.sealed_backup(str(st.A.DB_PATH), str(st.A.FACES), kind="manual")[1]
    st.refused(not_it, "upload", upload=upload(db), faces_upload=upload(st.vault / other))
    st.sql("DELETE FROM vault_objects WHERE name=?", st.faces)
    assert st.check("upload", upload=upload(db), faces_upload=upload(junk))["faces"] == "upload-unopened"

def test_a_new_install_reads_the_folder_it_is_given(st):
    k = dict(fresh=True, connect=None, folder=str(st.vault))
    p = st.check("folder:" + st.name, **k)
    assert re.fullmatch(rf"the backup of \w+ \w+ \d+(, \d+)? at \d+:\d+ [ap]m \(in {st.vault}\)", p["label"]) and (p["now"], p["checked"], p["fresh"]) == (None, False, True)
    assert (p["down"], p["marked"], p["other_key"], p["older_key"], p["rotate"]) == ([], [], False, False, False) and p["faces"] == "restored"
    os.remove(st.vault / ".vault-root")
    other = "db/" + "e" * 32 + ".age"
    shutil.copy(st.vault / st.name, st.vault / other)
    for f, at in ((st.name, 1000), (st.faces, 1000), (other, 1060)):
        os.utime(st.vault / f, (at, at))
    assert st.check("folder:" + st.name, **k)["faces"] == "restored" and st.check("folder:" + other, **k)["faces"] == "none"
    for source, folder in (("folder:db/../x.age", str(st.vault)), ("folder:" + st.name, ""), ("folder:" + st.name, str(st.vault / "none"))):
        st.refused("Choose a backup from the list", source, **dict(k, folder=folder))

def test_the_restore_itself_and_back_again(st, monkeypatch):
    import jobs
    import locks
    R, A, said = st.R, st.A, []
    st.check(st.name)

    def refused(words):
        with pytest.raises(R.Refused, match=words):
            R.apply(st.tok, A.connect, lambda: said.append("restart"))
        assert said == [] and R.set_aside_copies() == [] and st.dk.is_unlocked() and st.sql("SELECT COUNT(*) FROM households") == [(2,)]
    monkeypatch.setitem(jobs.JOBS, "j", dict(state="running", label="Sealing"))
    refused("Wait until this finishes: Sealing")
    monkeypatch.setitem(jobs.JOBS, "j", dict(state="done", label="Sealing"))
    with monkeypatch.context() as m:
        m.setattr(st.BK, "_ONE_AT_A_TIME", NS(acquire=lambda timeout: False))
        refused("A backup is running")
    with monkeypatch.context() as m:
        m.setattr(locks, "WRITES", NS(acquire=lambda timeout: False))
        refused("The app is busy saving")
    os.rename(R.stage_dir() / "crm.db", R.stage_dir() / "x")
    refused("That check has expired")
    os.rename(R.stage_dir() / "x", R.stage_dir() / "crm.db")
    with pytest.raises(R.Refused, match="That check has expired"):
        R.apply("another", A.connect, lambda: None)
    (st.data / "deletions.json").write_text("[]")
    kept = (st.data / "storage.json").read_bytes()
    os.remove(R.stage_dir() / "storage.json")

    def clients():
        return [r[0] for r in st.sql("SELECT name FROM households ORDER BY id")]

    def unlock():
        st.dk.set_unlocked(st.dk.unwrap_password(TEST_PASSWORD))

    def the_face():
        return st.dk.open_bytes((A.FACES / "1.jpg").read_bytes(), "face:1", label="faces")
    key = st.dk.dk()
    where = R.apply(st.tok, A.connect, lambda: said.append("restart"), fresh_done=lambda: said.append("fresh"))
    assert said == ["restart"] and not st.dk.is_unlocked() and R.PENDING == {} and not R.stage_dir().exists() and not R._GUARD.locked()
    stamp = R.set_aside_copies()[0]["stamp"]
    assert where == str(st.data / "set-aside" / stamp)
    assert sorted(os.listdir(where)) == ["README.txt", "crm.db", "deletions.json", "faces", "keyring.json", "storage.json"]
    assert (st.data / "deletions.json").read_text() == "[]"
    con = R.D.connect(os.path.join(where, "crm.db"), key=key)
    last = con.execute("SELECT action FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0]
    con.close()
    assert last.startswith("Restored the backup of ") and last.endswith(f"; this data was set aside in set-aside/{stamp}")
    assert (st.data / "storage.json").read_bytes() == kept
    unlock()
    assert clients() == ["Client A"] and the_face() == b"old face"

    p = st.check("aside", stamp=stamp)
    assert p["label"] == "the data set aside on " + st.R.formats.moment(stamp[:10]) and p["aside"] is True and p["checked"] is False and p["faces"] == "restored" and p["then"]["clients"] == 2
    for bad in ("", "../x", "2020-01-01-000000"):
        st.refused("That copy isn't there any more", "aside", stamp=bad)
    none = st.BK.sealed_backup(str(A.DB_PATH), None, kind="manual")[0]
    st.check(none)
    theirs, live = (R.stage_dir() / "storage.json").read_bytes(), st.data / "storage.json"
    st.dk.write_sealed(live, st.dk.open_bytes(live.read_bytes(), "storage", label="storage") + b"\n", "storage", label="storage")
    monkeypatch.setattr(R, "datetime", type("D", (R.datetime,), dict(now=classmethod(lambda cls, tz=None: cls(2026, 6, 17, 13, 0, 0)))))
    where = R.apply(st.tok, A.connect, lambda: None)
    assert os.path.basename(where) == "2026-06-17-130000" and sorted(os.listdir(where + "/faces")) == ["1.jpg"]
    assert live.read_bytes() == theirs
    unlock()
    assert the_face() == b"old face"

def test_a_new_install_takes_a_backup_with_nothing_set_aside(st):
    said = []
    st.check("folder:" + st.name, fresh=True, connect=None, folder=str(st.vault))
    for f in ("crm.db", "crm.db-wal", "crm.db-shm", "keyring.json", "storage.json"):
        if (st.data / f).exists():
            os.remove(st.data / f)
    shutil.rmtree(st.data / "faces")
    assert st.R.apply(st.tok, None, lambda: said.append("restart"), fresh_done=lambda: said.append("fresh")) is None
    assert said == ["fresh", "restart"] and st.R.set_aside_copies() == []
    st.dk.set_unlocked(st.dk.unwrap_password(TEST_PASSWORD))
    assert st.sql("SELECT name FROM households") == [("Client A",)] and (st.data / "storage.json").exists()

def test_the_owner_hears_of_it_at_every_place_set_up_once(st, monkeypatch):
    import inboxnotice
    import locknotice
    sent = []
    monkeypatch.setattr(locknotice, "send", lambda cfg, text, title: sent.append((cfg["server"], cfg["topic"])))
    also = [None]
    monkeypatch.setattr(inboxnotice, "newmaster_also", lambda connect: also[0])
    st.R.tell_owner(st.A.connect)
    assert sent == []
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('ntfy_server', 'https://n.example')")
    st.R.tell_owner(st.A.connect)
    assert sent == []
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('ntfy_topic', 't')")
    for also[0], want in ((None, 1), (dict(server="https://n.example", topic="t"), 1), (dict(server="https://n.example", topic="u"), 2),
                          (dict(server="https://m.example", topic="t"), 2)):
        sent.clear()
        st.R.tell_owner(st.A.connect)
        assert len(sent) == want
    monkeypatch.setattr(locknotice, "send", lambda *a, **k: 1 / 0)
    st.R.tell_owner(st.A.connect)

def test_a_faces_file_gone_or_not_ours_never_stops_the_backup_itself(st, monkeypatch):
    from vault import unpack

    def not_ours(*_a, **_k):
        raise unpack.NotOurs
    with monkeypatch.context() as m:
        m.setattr(st.R, "open_faces", not_ours)
        assert st.check(st.name)["faces"] == "refused"
        db = st.vault / st.name
        st.refused("holds something that isn't a face photo", "upload", upload=upload(db), faces_upload=upload(st.vault / st.faces))
    os.remove(st.vault / st.faces)
    assert st.check(st.name)["faces"] == "unopened"

def test_no_password_is_right_while_the_studio_is_locked(st):
    assert st.R.password_ok(TEST_PASSWORD) is True
    st.dk.lock()
    assert st.R.password_ok(TEST_PASSWORD) is False

