import shutil

import pytest

from test_drop_whole import (E, _page, _session, _sql, _task, browser, calm_day, drop, env, expect, kept, post, put, rows,
                             shots, today_)
from test_drop_whole import _exports

def disk(A):

    import photostore
    con = A.connect()
    out = {}
    try:
        for r in con.execute("SELECT * FROM photo_files WHERE state='done'"):
            if photostore.path_of(r["id"]).exists():
                try:
                    out[r["name"]] = photostore.plain_bytes(r)
                except Exception:
                    pass
    finally:
        con.close()
    return out

def files_on_disk():
    import photostore
    return len(list(photostore.ROOT.rglob("*.lap")))

@pytest.fixture(autouse=True)
def _an_empty_photos_folder(calm_day, env):

    import photostore
    shutil.rmtree(photostore.ROOT, ignore_errors=True)
    photostore.NOWHERE.clear()
    photostore._AWAY.clear()

def empty_disk():
    import photostore
    shutil.rmtree(photostore.ROOT)

def no_hashes(A):
    con = A.connect()
    con.execute("UPDATE photo_files SET content_hash=NULL")
    con.commit()
    con.close()

def second(tmp):
    (tmp / "second").mkdir(exist_ok=True)
    (tmp / "second" / ".vault-root").write_text("")
    from vault import web as VW
    cfg = VW.config()
    cfg["secondary"] = {"type": "local", "path": str(tmp / "second")}
    VW.write_config(cfg)

def alerts(c):
    import html
    return html.unescape(c.get("/alerts", environ_base=E).get_data(as_text=True))

def mirror(A):
    with A.app.app_context():
        A.mirror_photos()

def test_the_disk_is_empty_and_no_copy_was_ever_made(env):
    A, c, tmp = env
    _session(A, "shot")
    files = shots(4)
    drop(c, files)
    ids = rows(A)
    con = A.connect()
    con.execute("UPDATE photo_files SET note='kept words', created='2026-01-01' WHERE name='IMG_0002.NEF'")
    con.commit()
    con.close()
    empty_disk()
    assert files_on_disk() == 0
    mirror(A)
    text = alerts(c)
    assert "are not on this machine, and not in your backup locations" in text and "or upload them again." in text
    assert drop(c, files) == [n for n, _b in files]
    assert files_on_disk() == 4 and disk(A) == dict(files)
    assert rows(A) == ids
    assert _sql(A, "SELECT note FROM photo_files WHERE name='IMG_0002.NEF'")[0][0] == "kept words"
    assert "not on this machine" not in alerts(c)
    assert drop(c, files) == ["=" + n for n, _b in files] and files_on_disk() == 4

def test_the_disk_is_empty_after_the_second_copy_was_made(env):
    A, c, tmp = env
    second(tmp)
    _session(A, "shot")
    files = shots(4)
    drop(c, files)
    mirror(A)
    assert _task(A, "Back up photos")[0]
    empty_disk()
    assert drop(c, files) == ["=" + n for n, _b in files]
    assert files_on_disk() == 4 and disk(A) == dict(files) and len(rows(A)) == 4
    empty_disk()
    mirror(A)
    assert disk(A) == dict(files)

def test_a_different_file_never_takes_the_place_of_one_whose_copy_is_there(env):
    A, c, tmp = env
    second(tmp)
    _session(A, "shot")
    drop(c, [("IMG_0001.NEF", b"a" * 3000)])
    mirror(A)
    empty_disk()
    assert drop(c, [("IMG_0001.NEF", b"b" * 3000)], mod=5) == ["IMG_0001 (2).NEF"]
    assert disk(A) == {"IMG_0001.NEF": b"a" * 3000, "IMG_0001 (2).NEF": b"b" * 3000}

def test_a_backup_location_that_does_not_answer_is_never_taken_for_empty(env, monkeypatch):
    A, c, tmp = env
    import photostore
    second(tmp)
    _session(A, "shot")
    drop(c, [("IMG_0001.NEF", b"a" * 3000)])
    mirror(A)
    no_hashes(A)
    empty_disk()
    from vault import backends as B
    real = B.LocalBackend.stat

    def off(self, name):
        if name.startswith("photos/"):
            raise OSError("not reached")
        return real(self, name)
    monkeypatch.setattr(B.LocalBackend, "stat", off)
    assert drop(c, [("IMG_0001.NEF", b"a" * 3000)]) == ["IMG_0001 (2).NEF"]
    assert any("beside IMG_0001.NEF: the first one can't be opened here now" in h[0] for h in _sql(A, "SELECT action FROM audit"))
    assert "looks for them in your backup locations" in alerts(c) or "They come back from the copy" in alerts(c)
    monkeypatch.setattr(B.LocalBackend, "stat", real)
    photostore._AWAY.clear()
    mirror(A)
    assert disk(A) == {"IMG_0001.NEF": b"a" * 3000, "IMG_0001 (2).NEF": b"a" * 3000}

def test_the_same_photo_is_put_back_whatever_the_backup_location_does(env, monkeypatch):
    A, c, tmp = env
    second(tmp)
    _session(A, "shot")
    files = shots(3)
    drop(c, files)
    ids, keys = rows(A), _sql(A, "SELECT id, fkey, ct_len, records FROM photo_files ORDER BY id")
    import photostore
    was = {i: photostore.path_of(i).read_bytes() for i in ids.values()}
    empty_disk()
    from vault import backends as B

    def off(self, name):
        raise OSError("not reached")
    monkeypatch.setattr(B.LocalBackend, "stat", off)
    assert drop(c, files) == [n for n, _b in files]
    assert rows(A) == ids and _sql(A, "SELECT id, fkey, ct_len, records FROM photo_files ORDER BY id") == keys
    assert {i: photostore.path_of(i).read_bytes() for i in ids.values()} == was

@pytest.mark.parametrize("cut", [None, 100])
def test_one_file_of_many_is_missing_or_cut_short(env, cut):
    A, c, tmp = env
    import photostore
    _session(A, "shot")
    files = shots(12)
    drop(c, files)
    p = photostore.path_of(rows(A)["IMG_0007.NEF"])
    p.write_bytes(p.read_bytes()[:cut]) if cut else p.unlink()
    mirror(A)
    assert "1 of the" in alerts(c) or "(1 file)" in alerts(c)
    assert drop(c, files) == [("" if n == "IMG_0007.NEF" else "=") + n for n, _b in files]
    assert disk(A) == dict(files) and len(rows(A)) == 12

def test_a_damaged_file_comes_back_from_its_copy(env):
    A, c, tmp = env
    import photostore
    second(tmp)
    _session(A, "shot")
    files = shots(2)
    drop(c, files)
    mirror(A)
    p = photostore.path_of(rows(A)["IMG_0001.NEF"])
    b = bytearray(p.read_bytes())
    b[200] ^= 1
    p.write_bytes(b)
    assert set(disk(A)) == {"IMG_0002.NEF"}
    assert drop(c, files) == ["=IMG_0001.NEF", "=IMG_0002.NEF"] and disk(A) == dict(files)

def test_a_copy_that_is_damaged_too_counts_as_none(env):
    A, c, tmp = env
    second(tmp)
    _session(A, "shot")
    files = shots(1)
    drop(c, files)
    mirror(A)
    (p,) = (tmp / "second").rglob("*.lap")
    b = bytearray(p.read_bytes())
    b[200] ^= 1
    p.write_bytes(b)
    empty_disk()
    assert drop(c, files) == ["IMG_0001.NEF"] and disk(A) == dict(files)

def test_picks_versions_and_marks_stay_with_a_photo_that_fills_its_gap(env):
    A, c, tmp = env
    import photostore
    _session(A, "shot")
    pics = _exports(3)
    drop(c, pics, "export")
    ids = rows(A)
    con = A.connect()
    photostore.set_mark(con, ids["pic2.jpg"], "retouch", True)
    con.commit()
    drop(c, [("pic2-Edit.jpg", _exports(6)[5][1])], "version")
    versions = _sql(A, "SELECT id, version_of FROM photo_files WHERE kind='version'")
    assert versions and versions[0][1] == ids["pic2.jpg"]
    photostore.path_of(ids["pic2.jpg"]).unlink()
    took = drop(c, pics, "export", stop=1)
    assert took == ["=pic1.jpg"] or took[0] == "=pic1.jpg"
    A._PIECE_AT.clear()
    c.post("/session/1/photos/not-coming", data={"kind": "export", "n": "1"}, environ_base=E)
    r = _sql(A, "SELECT state, size, received FROM photo_files WHERE id=?".replace("?", f"'{ids['pic2.jpg']}'"))[0]
    assert r[0] == "done" and r[1] == r[2]
    assert _sql(A, "SELECT id, version_of FROM photo_files WHERE kind='version'") == versions
    drop(c, pics, "export")
    assert {k: v for k, v in rows(A).items() if k in ids} == ids and disk(A)["pic2.jpg"] == pics[1][1]
    con = A.connect()
    assert "retouch" in photostore.marks_of(con.execute("SELECT * FROM photo_files WHERE id=?", (ids["pic2.jpg"],)).fetchone())
    con.close()

def test_after_a_restore_of_an_older_backup_the_photos_sealed_since_come_back_from_the_vault(env):

    A, c, tmp = env
    import photostore
    from vault import keys as VK, web as VW
    _session(A, "shot")
    files = shots(4)
    drop(c, files)
    con = A.connect()
    before = [tuple(r) for r in con.execute("SELECT * FROM photo_files")]
    cols = [d[0] for d in con.execute("SELECT * FROM photo_files").description]
    from pathlib import Path
    root = Path(VW.config()["primary"]["path"])
    root.mkdir(parents=True, exist_ok=True)
    (root / ".vault-root").write_text("")
    rs = con.execute("SELECT * FROM photo_files WHERE state='done'").fetchall()
    assert photostore.seal_to_vault(con, rs, VW.store_backends(), VK.master_pub(con)) == 4
    con.commit()
    con.execute("DELETE FROM photo_deleted")
    con.execute("DELETE FROM photo_files")
    con.executemany(f"INSERT INTO photo_files ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", before)
    con.commit()
    con.close()
    empty = files_on_disk()
    assert empty == 0, sorted(photostore.ROOT.rglob("*.lap"))[:3]
    with A.app.test_request_context():
        A.scan_missing_photos()
    text = alerts(c)
    assert "upload them again" not in text and "brings back what is there" in text
    mirror(A)
    assert files_on_disk() == 4 and disk(A) == dict(files)
    assert "not on this machine" not in alerts(c)

def test_the_steps_close_only_on_files_that_are_here_too(env):
    A, c, tmp = env
    second(tmp)
    _session(A, "shot")
    drop(c, shots(3))
    import photostore
    con = A.connect()
    mark = photostore.config_mark({"type": "local", "path": str(tmp / "second")})
    con.execute("UPDATE photo_files SET mirrored=?", (mark,))
    con.commit()
    con.close()
    empty_disk()
    with A.app.test_request_context():
        assert A.settle_backup(1) is False
    assert not _task(A, "Back up photos")[0]

