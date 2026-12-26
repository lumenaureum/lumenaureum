import base64
import hashlib
import html
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from latens_arca import perennis

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import TEST_PASSWORD, fresh_modules, signed_in_client
from test_pq_upgrade import (
    VAULT_BEFORE, Boom, assert_all_on_new, assert_every_photo_opens, assert_every_record_opens, assert_vault_on_new,
    build_old_studio, capture_vault, crash_at, old, page, photo_shas, restart_like, upgrade_via_page, vault_contents)

try:
    import paramiko
    from test_207_160 import cfg as sftp_cfg, sftpd
except ImportError:
    sftp_cfg = None

E = {"REMOTE_ADDR": "127.0.0.1"}

def _within(seconds, fn):

    box = {}

    def go():
        try:
            box["out"] = fn()
        except BaseException as e:
            box["err"] = e
    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(seconds)
    assert not t.is_alive(), f"still running after {seconds}s: stuck"
    if "err" in box:
        raise box["err"]
    return box.get("out")

def _ids(*secrets_):
    import agecrypt as AC
    return [AC.parse_identity(s) for s in secrets_]

def test_the_vault_is_recoverable_with_the_new_key_alone_and_standard_age(old):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import photostore
    from vault import seal as S, web as VW
    old_sess = {sid: ids for sid, ids in VAULT_BEFORE["sess"].items()}
    new = upgrade_via_page(c, old_secret)
    bk = VW.store_backends()[0]
    con = A.connect()
    try:
        archives = [n for (n,) in con.execute("SELECT name FROM vault_objects WHERE kind='session' AND deleted IS NULL")]
        sealed = con.execute("SELECT * FROM photo_files WHERE state='sealed'").fetchall()
    finally:
        con.close()
    assert len(archives) == 2 and len(sealed) == 2
    for k, name in enumerate(archives):
        meta = S.open_orphan(name, new, bk, str(tmp / f"orphan{k}"))
        sess = AC.parse_identity(AC.decrypt(base64.b64decode(meta["wrapped"]), _ids(new)).decode())
        assert sess.kind == "pq"
        with pytest.raises(AC.AgeError):
            AC.decrypt((store / name).read_bytes(), old_sess[3])
        with pytest.raises(Exception):
            S.open_orphan(name, old_secret, bk, str(tmp / f"orphan-old{k}"))
    assert sorted(p.name for p in tmp.glob("orphan*/*/*.txt")) == ["a.txt", "a1.txt"]
    keyfile = tmp / "master-key.txt"
    keyfile.write_text(new + "\n")
    age = os.path.join(AC.bin_dir(), "age")
    for r in sealed:
        name = photostore.vault_name(r)
        m = json.loads(subprocess.run([age, "-d", "-i", str(keyfile), str(store / (name[:-4] + ".key"))],
                                      capture_output=True, check=True).stdout)
        assert m["pq_rekeyed"] == 1 and m["fkey"] != VAULT_BEFORE["photos"][r["id"]][0]
        assert photostore.trail_tag(VAULT_BEFORE["photos"][r["id"]][0], r["id"]) in m["trail"]
        out = io.BytesIO()
        perennis.read_file_plain(store / name, r["id"], m["fkey"], out, size=r["size"])
        assert out.getvalue() in (b"A" * 3000, b"B" * 3000)
    import jobs
    msg = jobs.JOBS["pq-upgrade"]["message"]
    assert "In the vault: 2 session archives sealed again to new post-quantum session keys (1 session" in msg, msg
    assert "2 sealed photos given new keys" in msg

@pytest.mark.parametrize("kind", ["local", "s3"])
def test_the_second_location_takes_the_new_copies(old, monkeypatch, tmp_path, kind):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import jobs
    import photostore
    from vault import backends as B, sync as SY
    f = None
    if kind == "local":
        (tmp / "second").mkdir()
        (tmp / "second" / ".vault-root").write_text("")
        second = B.LocalBackend(str(tmp / "second"))
    else:
        from fake_s3 import ACCESS, SECRET, FakeS3
        f = FakeS3(buckets=("away",))
        second = B.S3Backend("away", ACCESS, SECRET, endpoint=f.endpoint, region="us-east-1", prefix="studio")
    try:
        monkeypatch.setattr(SY, "second_backend", lambda: second)
        con = A.connect()
        SY.run(con, B.LocalBackend(str(store)), second)
        names = [n for (n,) in con.execute("""SELECT name FROM vault_objects WHERE deleted IS NULL
                                              AND kind IN ('session', 'photo', 'photo-key', 'session-key')""")]
        con.close()

        def there(n):
            b = io.BytesIO()
            second.get_stream(n, b)
            return b.getvalue()
        was = {n: there(n) for n in names}
        upgrade_via_page(c, old_secret)
        assert jobs.JOBS["pq-upgrade"]["state"] == "done", jobs.JOBS["pq-upgrade"]
        for n in names:
            now = there(n)
            assert now == (store / n).read_bytes() and now != was[n], n
            if n.endswith(".age"):
                assert AC.kind_of(now) == "pq"
                with pytest.raises(AC.AgeError):
                    AC.decrypt(now, VAULT_BEFORE["sess"][3])
        con = A.connect()
        for r in con.execute("SELECT * FROM photo_files WHERE state='sealed'").fetchall():
            with pytest.raises(Exception):
                perennis.read_file_plain(_tmpfile(tmp, there(photostore.vault_name(r))), r["id"],
                                           VAULT_BEFORE["photos"][r["id"]][0], io.BytesIO(), size=r["size"])
        con.close()
        assert not [n for n in second.list("") if n.endswith(".pq-new")]
    finally:
        if f is not None:
            f.close()

def _tmpfile(tmp, data):
    p = tmp / f"probe-{hashlib.sha256(data).hexdigest()[:12]}.lap"
    p.write_bytes(data)
    return p

@pytest.mark.parametrize("point", ["archive:uploaded", "archive:verified", "archive:replaced", "archive:keyfile",
                                   "vphoto:uploaded", "vphoto:swapped", "vphoto:keyed", "vphoto:recorded"])
def test_a_crash_at_the_second_archive_or_photo_carries_on(old, point):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import pqupgrade
    new, _ = AC.generate_pq()
    shas = photo_shas(A)
    crash_at(point, nth=2)
    with pytest.raises(Boom):
        pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    pqupgrade.HOOK[0] = None
    restart_like()
    assert_every_record_opens(A, store, _ids(old_secret, new))
    assert_every_photo_opens(A)
    line = pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))
    assert photo_shas(A) == shas
    assert "In the vault: 2 session archives sealed again to new post-quantum session keys (1 session," in line, line
    assert "and 2 sealed photos given new keys" in line

def test_a_session_opened_mid_upgrade_uses_the_new_key_waiting_for_it(old):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import pqupgrade
    from vault import seal as S, web as VW
    new, _ = AC.generate_pq()
    crash_at("archive:keyfile")
    with pytest.raises(Boom):
        pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    pqupgrade.HOOK[0] = None
    con = A.connect()
    try:
        kinds = sorted(AC.kind_of((store / n).read_bytes()) for (n,) in con.execute(
            "SELECT name FROM vault_objects WHERE kind='session' AND deleted IS NULL"))
        assert kinds == ["pq", "x25519"]
        S.open_session(con, 3, new, VW.store_backends()[0], str(tmp / "mid"))
    finally:
        con.close()
    assert sorted(p.name for p in (tmp / "mid").rglob("*.txt")) == ["a.txt", "a1.txt"]

def test_a_session_whose_seal_never_finished_can_be_sealed_after_the_upgrade(old):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    from vault import keys as K, seal as S, web as VW
    con = A.connect()
    p_before = con.execute("SELECT pub FROM vault_keys WHERE session_id=2").fetchone()[0]
    con.close()
    assert not AC.is_pq_public(p_before)
    new = upgrade_via_page(c, None)
    con = A.connect()
    try:
        assert AC.is_pq_public(con.execute("SELECT pub FROM vault_keys WHERE session_id=2").fetchone()[0])
        src = tmp / "late2"; src.mkdir(); (src / "z.txt").write_text("late")
        name = S.seal_session(con, 2, [str(src)], VW.store_backends())
        assert AC.kind_of((store / name).read_bytes()) == "pq"
        S.open_session(con, 2, new, VW.store_backends()[0], str(tmp / "o2"))
        assert [p.read_text() for p in (tmp / "o2").rglob("z.txt")] == ["late"]

        con.execute("INSERT INTO sessions (household_id, type, stage) VALUES (1, 'family', 'shot')")
        sid = con.execute("SELECT MAX(id) FROM sessions").fetchone()[0]
        csec, cpub = AC.generate_classic()
        con.execute("INSERT INTO vault_keys (session_id, pub, wrapped, created) VALUES (?,?,?,?)",
                    (sid, cpub, K.wrap(csec.encode(), K.master_pub(con)), "2026-06-01T00:00:00"))
        con.commit()
        src2 = tmp / "late4"; src2.mkdir(); (src2 / "y.txt").write_text("four")
        S.seal_session(con, sid, [str(src2)], VW.store_backends())
        assert AC.is_pq_public(K.session_pub(con, sid))
        S.open_session(con, sid, new, VW.store_backends()[0], str(tmp / "o4"))
    finally:
        con.close()

def test_a_damaged_archive_is_named_and_the_rest_moves(old):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import jobs
    con = A.connect()
    names = [n for (n,) in con.execute("SELECT name FROM vault_objects WHERE kind='session' AND deleted IS NULL ORDER BY id")]
    con.close()
    blob = (store / names[1]).read_bytes()
    (store / names[1]).write_bytes(blob[:-40])
    VAULT_BEFORE.clear()
    new = upgrade_via_page(c, old_secret)
    j = jobs.JOBS["pq-upgrade"]
    assert j["state"] == "done", j
    assert "1 missing or damaged, left as they were: " + names[1] in j["message"], j["message"]
    assert (store / names[1]).read_bytes() == blob[:-40]
    assert AC.kind_of((store / names[0]).read_bytes()) == "pq"
    import pqvault
    from vault import keys as K
    con = A.connect()
    try:
        assert pqvault.pending_identity(con, 3, AC.parse_identity(new)) is None
        cur, earlier = K.session_identities(con, 3, new)
        assert cur.kind == "pq" and earlier.kind == "x25519"
        assert AC.decrypt((store / names[0]).read_bytes(), [cur])
    finally:
        con.close()

def test_without_the_old_key_the_vault_waits_then_moves_with_it(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import jobs
    new = upgrade_via_page(c, None)
    j = jobs.JOBS["pq-upgrade"]
    assert j["state"] == "done", j
    assert "still on the old key (it wasn't given)" in j["message"], j["message"]
    con = A.connect()
    kinds = [AC.kind_of((store / n).read_bytes()) for (n,) in con.execute(
        "SELECT name FROM vault_objects WHERE kind='session' AND deleted IS NULL")]
    con.close()
    assert kinds == ["x25519", "x25519"]
    c.post("/security/master-upgrade", data={"act": "resume", "new": new, "old": old_secret, "password": TEST_PASSWORD},
           environ_base=E)
    assert jobs.JOBS["pq-upgrade"]["state"] == "done", jobs.JOBS["pq-upgrade"]
    assert "In the vault: 2 session archives sealed again" in jobs.JOBS["pq-upgrade"]["message"]
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))

def test_the_vault_on_an_sftp_location_moves_and_carries_on_after_a_crash(tmp_path, monkeypatch, request):

    if sftp_cfg is None:
        pytest.skip("paramiko is not installed")
    sftpd = request.getfixturevalue("sftpd")
    cfg = sftp_cfg
    freeze_clock(monkeypatch)
    (tmp_path / "storage.json").write_text(json.dumps({"primary": cfg(sftpd)}))
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_PHOTOS_ROOT", str(tmp_path / "photos"))
    monkeypatch.setenv("CRM_GALLERY_ROOT", str(tmp_path / "galleries"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    monkeypatch.delenv("CRM_UNLOCK_KEY_FILE", raising=False)
    monkeypatch.delenv("CRM_KEYRING", raising=False)
    fresh_modules()
    import app as A
    import agecrypt as AC
    import jobs
    import photostore
    import pqupgrade
    from vault import web as VW
    monkeypatch.setattr(photostore, "PHOTOS_ROOT", tmp_path / "photos")
    monkeypatch.setattr(photostore, "ROOT", tmp_path / "photos" / "sealed")
    jobs.JOBS.clear()
    pqupgrade.BLOCKED.clear(); pqupgrade.STATE.clear(); pqupgrade.HOOK[0] = None
    c = signed_in_client(A, classic=True)
    VW.PATHS.update(db=tmp_path / "crm.db", faces=tmp_path / "faces")
    build_old_studio(A, tmp_path)
    store = Path(sftpd["root"]) / "g"
    capture_vault(A, store, c.master_secret)
    try:
        new, _ = AC.generate_pq()
        for point in ("archive:replaced", "vphoto:swapped"):
            crash_at(point)
            with pytest.raises(Boom):
                _within(300, lambda: pqupgrade.run(A.connect, c.master_secret, new, password=TEST_PASSWORD))
            pqupgrade.HOOK[0] = None
            restart_like()
            arch, photos, _ = vault_contents(A, store, [c.master_secret, new])
            assert arch == VAULT_BEFORE["arch"]
        _within(300, lambda: pqupgrade.run(A.connect, c.master_secret, new, password=TEST_PASSWORD))
        assert_vault_on_new(A, store, new, c.master_secret)
        con = A.connect()
        try:
            for (n,) in con.execute("SELECT DISTINCT name FROM vault_objects WHERE deleted IS NULL AND kind IN "
                                    "('db','manual','upgrade')"):
                assert AC.kind_of((store / n).read_bytes()) == "pq", n
        finally:
            con.close()
    finally:
        VAULT_BEFORE.clear()

def _spoil(path):
    b = bytearray(path.read_bytes())
    b[-5] ^= 1
    path.write_bytes(bytes(b))

def test_a_photo_that_doesnt_open_at_the_end_is_named_and_the_owner_can_finish(old):
    A, c, tmp, store, old_secret, _ = old
    import jobs
    import photostore
    import pqupgrade
    con = A.connect()
    r = con.execute("SELECT * FROM photo_files WHERE state='done' AND name='p1.jpg'").fetchone()
    con.close()
    kept = {}

    def hook(p):
        if p == "resealed" and not kept:
            kept["bytes"] = photostore.path_of(r["id"]).read_bytes()
            _spoil(photostore.path_of(r["id"]))
    pqupgrade.HOOK[0] = hook
    new = upgrade_via_page(c, old_secret)
    pqupgrade.HOOK[0] = None
    j = jobs.JOBS["pq-upgrade"]
    assert j["state"] == "error" and "1 photo didn't open with its key: p1.jpg" in j["message"], j
    assert pqupgrade.needed()
    p = page(c)
    assert "1 photo didn't check out" in p and "p1.jpg" in p and "relink-photos" in p
    assert "I know this photo doesn't open now. Finish the upgrade without it" in p
    assert c.get("/", environ_base=E).location.endswith("/security/master-upgrade")

    c.post("/security/master-upgrade", data={"act": "resume", "new": new, "old": old_secret}, environ_base=E)
    assert jobs.JOBS["pq-upgrade"]["state"] == "error" and pqupgrade.needed()

    c.post("/security/master-upgrade", data={"act": "resume", "new": new, "old": old_secret, "ack": "1"}, environ_base=E)
    j = jobs.JOBS["pq-upgrade"]
    assert j["state"] == "done", j
    assert "You chose to finish although 1 photo didn't open with its key: p1.jpg" in j["message"]
    assert not pqupgrade.needed()
    for where in ("/", "/history"):
        r_ = c.get(where, environ_base=E)
        text = html.unescape(r_.get_data(as_text=True))
        assert r_.status_code == 200 and "1 photo didn't open with its key: p1.jpg (named at the end of the master key " \
            "upgrade)" in text and "relink-photos" in text
    hist = html.unescape(c.get("/history", environ_base=E).get_data(as_text=True))
    assert "Chose to finish the master key upgrade without p1.jpg" in hist

    photostore.path_of(r["id"]).write_bytes(kept["bytes"])
    pqupgrade._OPENS.clear()
    assert "named at the end of the master key upgrade" not in html.unescape(c.get("/", environ_base=E).get_data(as_text=True))

def test_a_photo_that_keeps_failing_its_new_key_can_stay_on_its_key(old, monkeypatch):
    A, c, tmp, store, old_secret, _ = old
    import jobs
    import photostore
    import pqupgrade
    real = photostore.rekey

    def spoiled(r, tmp_, new_hex):
        out = real(r, tmp_, new_hex)
        if r["name"] == "p0.jpg":
            _spoil(tmp_)
        return out
    monkeypatch.setattr(photostore, "rekey", spoiled)
    shas = photo_shas(A)
    new = upgrade_via_page(c, old_secret)
    assert jobs.JOBS["pq-upgrade"]["state"] == "error"
    p = page(c)
    assert "p0.jpg" in p and "Finish the upgrade with this photo left on its current key" in p
    c.post("/security/master-upgrade", data={"act": "resume", "new": new, "old": old_secret, "ack": "1",
                                             "password": TEST_PASSWORD}, environ_base=E)
    j = jobs.JOBS["pq-upgrade"]
    assert j["state"] == "done", j
    assert "1 photo couldn't be given a new key and kept its old one, as you chose" in j["message"] and "p0.jpg" in j["message"]
    assert photo_shas(A) == shas
    assert not pqupgrade.needed()

def test_the_reset_of_an_unfinished_upload_waits_for_that_upload(old):
    A, c, tmp, store, old_secret, _ = old
    import locks
    import photostore
    import pqdatakey
    from vault import keys as K
    con = A.connect()
    mp = K.master_pub(con)
    import agecrypt as AC
    with AC.classic_allowed():
        row = photostore.start(con, 2, "export", "late.jpg", 2000, master_pub=mp)
    rowid = con.execute("SELECT rowid FROM photo_files WHERE id=?", (row["id"],)).fetchone()[0]
    lk = locks.photo(row["id"])
    lk.acquire()
    out = dict(rekeyed=0, reset=0, missing=[], unopened=[], unopened_ids=[], bytes=0, skipped=[])
    err = []

    def rekey():
        c2 = A.connect()
        try:
            with AC.classic_allowed():
                pqdatakey._rekey_one(c2, rowid, mp, out, None)
        except BaseException as e:
            err.append(e)
        finally:
            c2.close()
    t = threading.Thread(target=rekey)
    t.start()
    time.sleep(0.5)
    assert t.is_alive()
    assert con.execute("SELECT fkey FROM photo_files WHERE id=?", (row["id"],)).fetchone()[0] == row["fkey"]
    with AC.classic_allowed():
        photostore.append(con, row, 0, io.BytesIO(b"x" * 2000), 2000, master_pub=mp)
    lk.release()
    t.join(30)
    assert not err, err
    now = con.execute("SELECT * FROM photo_files WHERE id=?", (row["id"],)).fetchone()
    con.close()
    assert now["state"] == "done"
    assert photostore.plain_bytes(now) == b"x" * 2000

def test_the_photo_copy_pass_and_the_rekey_take_turns(old, monkeypatch):
    A, c, tmp, store, old_secret, _ = old
    import photostore
    import pqdatakey
    import pqupgrade
    from vault import backends as B, keys as K
    con = A.connect()
    mp = K.master_pub(con)
    import agecrypt as AC
    with AC.classic_allowed():
        row = photostore.start(con, 2, "export", "new.jpg", 2000, master_pub=mp)
        photostore.append(con, row, 0, io.BytesIO(b"n" * 2000), 2000)
    con.close()
    target = B.LocalBackend(str(store))
    real = photostore._file_sha
    started, go = threading.Event(), threading.Event()
    copier = {}

    def slow_sha(p):
        out = real(p)
        if threading.current_thread() is copier.get("t") and row["id"] in str(p) and not started.is_set():
            started.set()
            go.wait(3)
        return out
    monkeypatch.setattr(photostore, "_file_sha", slow_sha)

    def copy():
        c1 = A.connect()
        try:
            photostore.mirror_pass(c1, target)
        finally:
            c1.close()
    t1 = threading.Thread(target=copy)
    copier["t"] = t1
    t1.start()
    assert started.wait(10)
    t2 = threading.Thread(target=lambda: pqdatakey.rekey_photos(A.connect, {}, mp, {}))
    t2.start()
    t2.join(1.5)
    go.set()
    t1.join(30)
    t2.join(60)
    pqupgrade.journal_path().unlink(missing_ok=True)
    con = A.connect()
    try:
        mark = photostore.location_mark(target)
        for r in con.execute("SELECT * FROM photo_files WHERE state='done'").fetchall():
            if r["mirrored"] == mark:
                assert photostore._remote_sha(target, photostore.MIRROR + r["id"] + ".lap") == \
                    real(photostore.path_of(r["id"])), r["name"]
    finally:
        con.close()

