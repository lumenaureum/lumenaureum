import html
import io
import re
import zipfile

import pytest

from test_drop_whole import BASE, E, _files, _session, _sql, _tab, browser, calm_day, content, drop, env, expect, post
from test_gone_from_disk import _an_empty_photos_folder, alerts, disk, mirror, no_hashes, second
from test_photos_never_lost import A1, A2, Z, away, back, bend, copies, do, opens, ps, row, studio

def text(page):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>|<style.*?</style>", " ", page, flags=re.S))))

def older_record(A, name):

    r = row(A, name)
    do(A, "UPDATE photo_files SET state='partial', received=0, ct_len=0, records=0, done_at=NULL, mirrored=NULL, note='drop:5', fkey=? "
       "WHERE id=?", ("0" * 64, r["id"]))
    return r

def restart(A, fid):
    con = A.connect()
    try:
        return ps().restart_if_diverged(con, con.execute("SELECT * FROM photo_files WHERE id=?", (fid,)).fetchone())
    finally:
        con.close()

def month_later(A):

    con = A.connect()
    for f in [p.stem for p in ps().ROOT.rglob("*.lap")]:
        con.execute("INSERT OR REPLACE INTO photo_orphans (id, first_seen) VALUES (?, '2020-01-01')", (f,))
    con.commit()
    return con

def test_a_file_set_aside_is_never_swept_and_alerts_names_it(studio):
    from vault import backends as B
    A, c, tmp = studio
    r = older_record(A, "IMG_0001.NEF")
    new = restart(A, r["id"])
    assert new["id"] != r["id"] and new["name"] == "IMG_0001.NEF"
    there = B.LocalBackend(str(tmp / "second"))
    for _ in range(2):
        con = month_later(A)
        ps().sweep_orphans(con)
        ps().mirror_pass(con, there, audit=True)
        con.close()
        ps().NOWHERE.clear()
    assert opens(r, ps().path_of(r["id"])) == A1 and ps().key_path(r["id"]).exists() and opens(r, copies(tmp)[r["id"]]) == A1
    said = text(alerts(c))
    assert "The app found an older IMG_0001.NEF of Diaz Family, Family that it can't open." in said and "recover-photos" in said
    page = alerts(c)
    assert f"/photo/{r['id']}/let-go" in page
    c.post(f"/photo/{r['id']}/let-go", environ_base=E)
    assert "found an older" not in alerts(c) and ps().path_of(r["id"]).exists()
    con = month_later(A)
    ps().sweep_orphans(con)
    con.close()
    assert not ps().path_of(r["id"]).exists()

def test_the_id_changes_and_is_recorded_in_one_commit(studio, monkeypatch):
    A, c, tmp = studio
    r = older_record(A, "IMG_0001.NEF")
    con = A.connect()
    seen = []

    class Con:
        def __getattr__(self, k):
            return getattr(con, k)

        def commit(self):
            con.commit()
            other = A.connect()
            seen.append({x[0]: x[1] for x in other.execute("SELECT id, state FROM photo_files WHERE name LIKE 'IMG_0001%'")})
            other.close()
    ps().restart_if_diverged(Con(), con.execute("SELECT * FROM photo_files WHERE id=?", (r["id"],)).fetchone())
    con.close()
    assert all(r["id"] in s for s in seen) and seen[-1][r["id"]] == "aside" and len(seen[-1]) == 2

def test_the_first_drop_goes_on_under_the_new_id(browser, studio):
    A, c, tmp = studio
    r = older_record(A, "IMG_0001.NEF")
    st = c.get(f"/session/1/photos/status?kind=raw&size=3000&id={r['id']}", headers={"X-File-Name": "IMG_0001.NEF"}, environ_base=E)
    j = st.get_json()
    assert st.status_code == 200 and j["ok"] and j["received"] == 0 and j["id"] == row(A, "IMG_0001.NEF")["id"] != r["id"]
    do(A, "UPDATE photo_files SET note='' WHERE id=?", (older_record(A, "IMG_0002.NEF")["id"],))
    ctx, p = _tab(browser, c, width=1280)
    try:
        p.goto(BASE + "/c/1?s=1")
        p.set_input_files("#dz-raw-1-in", files=_files(tmp, [("IMG_0002.NEF", Z)]))
        p.locator(".ui-added", has_text="1 file added").wait_for(timeout=20000)
        assert not p.locator(".dz-row.err").count()
    finally:
        ctx.close()
    assert disk(A)["IMG_0002.NEF"] == Z

@pytest.mark.parametrize("how", ["not coming", "delete", "batch"])
def test_removing_the_unfinished_upload_never_destroys_a_whole_file(studio, how):
    A, c, tmp = studio
    r = older_record(A, "IMG_0001.NEF")
    A._PIECE_AT.clear()
    if how == "not coming":
        c.post("/session/1/photos/not-coming", data={"kind": "raw", "n": "1"}, environ_base=E)
    elif how == "delete":
        c.post(f"/photo/{r['id']}/delete", environ_base=E)
    else:
        con = A.connect()
        assert ps().spare(con, con.execute("SELECT * FROM photo_files WHERE id=?", (r["id"],)).fetchone()) == "aside"
        con.close()
    assert opens(r, ps().path_of(r["id"])) == A1 and "found an older" in alerts(c)
    assert not _sql(A, "SELECT 1 FROM photo_files WHERE state='partial'")

def test_a_key_change_never_cuts_a_whole_file_under_an_older_record(studio):
    import pqdatakey
    A, c, tmp = studio
    r = older_record(A, "IMG_0001.NEF")
    con = A.connect()
    pqdatakey._reset_partial(con, con.execute("SELECT rowid, * FROM photo_files WHERE id=?", (r["id"],)).fetchone(), "2" * 64)
    con.close()
    assert opens(r, ps().path_of(r["id"])) == A1 and "found an older" in alerts(c)
    r2 = older_record(A, "IMG_0002.NEF")
    con = A.connect()
    assert ps().keep_whole(con, con.execute("SELECT * FROM photo_files WHERE id=?", (r2["id"],)).fetchone()) is None
    con.close()
    assert opens(r2, ps().path_of(r2["id"])) == A2

def test_the_alert_about_a_photo_with_no_hash_says_the_upload_is_kept_beside(studio):
    A, c, tmp = studio
    for n in ("IMG_0001.NEF", "IMG_0002.NEF"):
        copies(tmp)[row(A, n)["id"]].unlink()
        ps().path_of(row(A, n)["id"]).unlink()
    mirror(A)
    assert "or upload them again." in alerts(c) and "beside" not in alerts(c)
    do(A, "UPDATE photo_files SET content_hash=NULL WHERE name='IMG_0002.NEF'")
    mirror(A)
    assert "or upload them again. It keeps 1 of the new files beside the old names: it can't tell that they are the same." in text(alerts(c))
    no_hashes(A)
    mirror(A)
    said = text(alerts(c))
    assert "or upload them again." not in said
    assert "If you upload them again, the app keeps the new files beside these: it can't tell that they are the same." in said
    assert drop(c, [("IMG_0001.NEF", A1)]) == ["IMG_0001 (2).NEF"]

def test_a_file_that_never_reads_back_stops_after_three_tries(browser, studio, monkeypatch):
    A, c, tmp = studio
    n = []
    monkeypatch.setattr(ps(), "own_hash", lambda r, *a, **k: (n.append(r["name"]), "")[1])
    ctx, p = _tab(browser, c, width=1280)
    try:
        p.goto(BASE + "/c/1?s=1")
        p.set_input_files("#dz-raw-1-in", files=_files(tmp, [("IMG_0007.NEF", Z)]))
        p.get_by_text("The photos folder can't keep this file").first.wait_for(timeout=20000)
        p.wait_for_timeout(2500)
    finally:
        ctx.close()
    assert len(n) == 3 and row(A, "IMG_0007.NEF")["state"] == "partial"

def test_a_photo_put_back_gets_its_copy_under_the_key_on_record(studio):
    from latens_arca import perennis
    A, c, tmp = studio
    r = row(A, "IMG_0001.NEF")
    there = copies(tmp)[r["id"]]
    good_elsewhere = b"".join(perennis.iter_seal("3" * 64, r["id"], io.BytesIO(A1), 3000))
    there.write_bytes(good_elsewhere)
    ps().path_of(r["id"]).unlink()
    from vault import backends as B
    seen, real = [], B.LocalBackend.put_stream

    def put(self, name, reader, *a, **k):
        if name.endswith(".lap") and "second" in self.root:
            seen.append(there.read_bytes() == good_elsewhere)
        return real(self, name, reader, *a, **k)
    assert drop(c, [("IMG_0001.NEF", A1)]) == ["IMG_0001.NEF"]
    assert row(A, "IMG_0001.NEF")["mirrored"] is None and there.read_bytes() == good_elsewhere
    B.LocalBackend.put_stream = put
    try:
        mirror(A)
    finally:
        B.LocalBackend.put_stream = real
    assert seen == [True] and opens(row(A, "IMG_0001.NEF"), there) == A1 and row(A, "IMG_0001.NEF")["mirrored"]

def test_a_photo_being_given_a_new_key_is_never_called_damaged(studio, monkeypatch):

    import threading

    import pqdatakey
    A, c, tmp = studio
    r = row(A, "IMG_0001.NEF")
    got = []

    def look():
        con = A.connect()
        try:
            got.append(ps().check(con, r))
        finally:
            con.close()
    threads = []

    def at(where):
        if where == "rekey:swapped" and not threads:
            threads.append(threading.Thread(target=look))
            threads[0].start()
            threads[0].join(1.5)
    monkeypatch.setattr(pqdatakey, "_at", at)
    from vault import keys as VK
    con = A.connect()
    rid = con.execute("SELECT rowid FROM photo_files WHERE id=?", (r["id"],)).fetchone()[0]
    out = dict(rekeyed=0, reset=0, missing=[], unopened=[], unopened_ids=[], bytes=0, skipped=[])
    pqdatakey._rekey_one(con, rid, VK.master_pub(con), out, None)
    con.close()
    threads[0].join(20)
    assert got == [True] and out["rekeyed"] == 1 and row(A, "IMG_0001.NEF")["fkey"] != r["fkey"]
    assert "can't be opened" not in alerts(c) and disk(A)["IMG_0001.NEF"] == A1

def test_no_background_reading_while_photos_get_new_keys(studio):
    import threading

    import locks
    A, c, tmp = studio
    no_hashes(A)
    out = []

    def some():
        con = A.connect()
        out.append(ps().hash_some(con, lambda: False))
        con.close()
    with locks.MIRROR:
        t = threading.Thread(target=some)
        t.start()
        t.join(20)
    assert out == [2] and not _sql(A, "SELECT 1 FROM photo_files WHERE content_hash IS NOT NULL")
    some()
    assert out == [2, 0]

def test_a_copy_found_not_to_open_is_not_fetched_again(studio, monkeypatch):
    from vault import backends as B
    A, c, tmp = studio
    r = row(A, "IMG_0001.NEF")
    there = copies(tmp)[r["id"]]
    good = there.read_bytes()
    bend(there)
    ps().path_of(r["id"]).unlink()
    got, real = [], B.LocalBackend.get_stream

    def get(self, name, w):
        if name.endswith(f"{r['id']}.lap"):
            got.append(name)
        return real(self, name, w)
    monkeypatch.setattr(B.LocalBackend, "get_stream", get)
    for _ in range(3):
        mirror(A)
    assert len(got) == 1 and "has a copy that the app can't open" in alerts(c)
    there.write_bytes(good + b"x")
    mirror(A)
    there.write_bytes(good)
    ps().SHUT.clear()
    mirror(A)
    assert disk(A)["IMG_0001.NEF"] == A1
    bend(there)
    ps().path_of(r["id"]).unlink()
    mirror(A)
    there.write_bytes(good)
    assert drop(c, [("IMG_0001.NEF", A1)]) == ["=IMG_0001.NEF"]

def wanted(c, A, how, fid):
    if how == "download":
        return text(c.get(f"/photo/{fid}", environ_base=E, follow_redirects=True).get_data(as_text=True))
    if how == "zip":
        return c.get("/session/1/originals.zip", environ_base=E).data
    return c.get(f"/photo/{fid}/thumb", environ_base=E).status_code

@pytest.mark.parametrize("how", ["download", "zip", "thumb"])
def test_a_damaged_photo_is_noticed_and_its_good_copy_fetched(studio, how):
    A, c, tmp = studio
    r = row(A, "IMG_0001.NEF")
    bend(ps().path_of(r["id"]))
    said = wanted(c, A, how, r["id"])
    if how == "download":
        assert ("IMG_0001.NEF is damaged on this machine. The app is looking for a good copy in your backup locations. "
                "Try again shortly.") in said and "relink-photos" not in said
    assert r["id"] in A._LOOK
    A._look_for_copies()
    assert disk(A)["IMG_0001.NEF"] == A1 and "can't be opened" not in alerts(c)
    assert c.get(f"/photo/{r['id']}", environ_base=E).data == A1

def test_what_is_said_when_no_good_copy_can_be_had(studio):
    A, c, tmp = studio
    r = row(A, "IMG_0001.NEF")
    bend(ps().path_of(r["id"]))
    bend(copies(tmp)[r["id"]])
    A._LOOKED.clear()
    wanted(c, A, "download", r["id"])
    A._look_for_copies()
    assert "and neither can its copy in your backup location. If you restored an older backup, run" in wanted(c, A, "download", r["id"])
    assert "No good copy was found in your backup locations." in alerts(c)
    copies(tmp)[r["id"]].unlink()
    ps().SHUT.clear()
    mirror(A)
    said = wanted(c, A, "download", r["id"])
    assert "No copy was found in your backup locations. Upload it again from your original." in said and "relink-photos" not in said

def test_a_folder_that_is_not_there_is_what_the_download_says(studio):
    A, c, tmp = studio
    fid = row(A, "IMG_0001.NEF")["id"]
    away(ps().PHOTOS_ROOT)
    said = wanted(c, A, "download", fid)
    assert "Your photos folder looks empty or not connected, so IMG_0001.NEF can't be opened now." in said and "within the hour" not in said
    r = c.get("/session/1/originals.zip", environ_base=E)
    assert r.status_code == 302

def test_the_zip_leaves_out_what_does_not_open_and_names_it(studio):
    A, c, tmp = studio
    drop(c, [("IMG_0003.NEF", Z)])
    bend(ps().path_of(row(A, "IMG_0001.NEF")["id"]))
    ps().path_of(row(A, "IMG_0002.NEF")["id"]).unlink()
    z = zipfile.ZipFile(io.BytesIO(c.get("/session/1/originals.zip", environ_base=E).data))
    assert z.testzip() is None and sorted(z.namelist()) == ["IMG_0003.NEF", "NOT IN THIS ZIP.txt"] and z.read("IMG_0003.NEF") == Z
    note = z.read("NOT IN THIS ZIP.txt").decode()
    assert "2 of the 3 originals are not in this zip" in note
    assert "IMG_0001.NEF: damaged on the studio's machine" in note and "IMG_0002.NEF: not on the studio's machine now" in note

@pytest.mark.parametrize("url", ["/session/1/originals.zip", "/photo/{fid}"])
def test_a_download_that_fails_part_way_breaks_the_connection(studio, monkeypatch, url):
    A, c, tmp = studio
    big = b"k" * (3 << 20)
    drop(c, [("IMG_0009.NEF", big)])
    real = ps().iter_plain

    def cut(r):
        for i, b in enumerate(real(r)):
            if r["name"] == "IMG_0009.NEF" and i == 2:
                raise OSError("the disk")
            yield b
    monkeypatch.setattr(ps(), "verify", lambda r: None)
    monkeypatch.setattr(ps(), "iter_plain", cut)
    r = c.get(url.format(fid=row(A, "IMG_0009.NEF")["id"]), environ_base=E, buffered=False)
    it, got = iter(r.response), 0
    with pytest.raises(A.DownloadBroken):
        for b in it:
            got += len(b)
    assert got >= 1 << 20

SILENT = "The photos folder could not be read, because its disk didn't answer. Nothing was changed."

@pytest.fixture
def silent(monkeypatch):

    real, on = ps().perennis.iter_open, []

    def iter_open(*a, **k):
        if on:
            raise OSError(5, "Input/output error")
        yield from real(*a, **k)
    monkeypatch.setattr(ps().perennis, "iter_open", iter_open)
    return lambda yes: on.append(1) if yes else on.clear()

def unfinished(A, name):

    r = row(A, name)
    do(A, "UPDATE photo_files SET state='partial', received=0, ct_len=0, records=0, done_at=NULL, mirrored=NULL, note='drop:5' WHERE id=?", (r["id"],))
    return r

@pytest.mark.parametrize("how", ["status", "piece", "delete", "not coming", "batch", "same", "key change", "scan"])
def test_a_read_error_sets_nothing_aside_and_removes_nothing(studio, silent, monkeypatch, how):
    import pqdatakey
    A, c, tmp = studio
    r = unfinished(A, "IMG_0001.NEF")
    do(A, "UPDATE photo_files SET note='' WHERE id=?", (r["id"],))
    do(A, "UPDATE photo_files SET name='IMG_0001 (2).NEF' WHERE name='IMG_0002.NEF'")
    before = [tuple(x) for x in _sql(A, "SELECT * FROM photo_files ORDER BY id")]
    H = {"X-File-Name": "IMG_0001.NEF"}
    A._PIECE_AT.clear()
    silent(True)
    said = SILENT
    if how == "status":
        said = c.get(f"/session/1/photos/status?kind=raw&size=3000&id={r['id']}", headers=H, environ_base=E).get_json()["message"]
    elif how == "piece":
        said = c.post(f"/session/1/photos/upload?kind=raw&size=3000&id={r['id']}&offset=0", data=A1, headers=H, environ_base=E).get_json()["message"]
    elif how == "delete":
        said = c.post(f"/photo/{r['id']}/delete", headers={"X-Fetch": "1"}, environ_base=E).get_json()["message"]
    elif how == "not coming":
        said = text(c.post("/session/1/photos/not-coming", data={"kind": "raw", "n": "1"}, environ_base=E, follow_redirects=True).get_data(as_text=True))
    elif how == "batch":
        monkeypatch.setattr(A, "bulk_photo_rows", lambda *a: [row(A, "IMG_0001.NEF")])
        said = text(c.post("/session/1/photos/delete", data={"what": "pick", "pick": r["id"], "n": "1"}, environ_base=E,
                           follow_redirects=True).get_data(as_text=True))
    elif how == "same":
        real = ps().own_hash
        monkeypatch.setattr(ps(), "own_hash", lambda x, n, **k: real(x, n, **k) if x["id"] == r["id"] else content(A1))
        said = post(c, "/session/1/photos/same", dict(id=r["id"], hashes={row(A, "IMG_0001 (2).NEF")["id"]: [3000, content(A1)]})).get_json()["message"]
    elif how == "key change":
        con = A.connect()
        with pytest.raises(pqdatakey.Stopped, match="didn't answer"):
            pqdatakey._reset_partial(con, con.execute("SELECT rowid, * FROM photo_files WHERE id=?", (r["id"],)).fetchone(), "2" * 64)
        with pytest.raises(OSError):
            ps().keep_whole(con, con.execute("SELECT * FROM photo_files WHERE id=?", (r["id"],)).fetchone())
        con.close()
    else:
        A.scan_missing_photos()
    assert SILENT in said
    silent(False)
    assert [tuple(x) for x in _sql(A, "SELECT * FROM photo_files ORDER BY id")] == before
    assert opens(r, ps().path_of(r["id"])) == A1 and ps().key_path(r["id"]).exists()
    A.scan_missing_photos()
    assert disk(A)["IMG_0001.NEF"] == A1 and row(A, "IMG_0001.NEF")["id"] == r["id"]

def test_a_length_that_can_not_be_asked_is_no_empty_file(studio, monkeypatch):
    from pathlib import Path
    A, c, tmp = studio
    r = unfinished(A, "IMG_0001.NEF")
    real = Path.stat

    def stat(self, **k):
        if self.name == r["id"] + ".lap":
            raise OSError(5, "Input/output error")
        return real(self, **k)
    monkeypatch.setattr(Path, "stat", stat)
    st = c.get(f"/session/1/photos/status?kind=raw&size=3000&id={r['id']}", headers={"X-File-Name": "IMG_0001.NEF"}, environ_base=E)
    monkeypatch.setattr(Path, "stat", real)
    assert SILENT in st.get_json()["message"] and row(A, "IMG_0001.NEF")["fkey"] == r["fkey"]
    assert opens(r, ps().path_of(r["id"])) == A1

def test_an_upload_that_can_not_be_read_back_is_refused_and_found_whole_later(studio, silent):
    A, c, tmp = studio
    lost = row(A, "IMG_0001.NEF")
    copies(tmp)[lost["id"]].unlink()
    ps().path_of(lost["id"]).unlink()
    mirror(A)
    s = expect(c, [("IMG_0001.NEF", A1)])[0]
    j = post(c, "/session/1/photos/same", dict(id=s["id"], hashes={k: [m, content(A1, m)] for k, m in s["check"]})).get_json()
    assert j["again"]
    H = {"X-File-Name": s["name"]}
    at = f"kind=raw&size=3000&id={s['id']}"
    assert c.get(f"/session/1/photos/status?{at}", headers=H, environ_base=E).get_json()["received"] == 0
    silent(True)
    got = c.post(f"/session/1/photos/upload?{at}&offset=0", data=A1, headers=H, environ_base=E)
    silent(False)
    assert got.status_code == 400 and SILENT in got.get_json()["message"]
    now = row(A, s["name"])
    assert (now["id"], now["state"], now["received"]) == (s["id"], "partial", 0) and opens(dict(dict(now), records=1), ps().path_of(s["id"])) == A1
    assert not _sql(A, "SELECT 1 FROM photo_files WHERE state='aside'")
    drop(c, [("IMG_0001.NEF", A1)])
    assert disk(A) == {"IMG_0001.NEF": A1, "IMG_0002.NEF": A2} and row(A, "IMG_0001.NEF")["id"] == lost["id"]

def test_a_file_set_aside_keeps_its_key_and_comes_back_when_it_opens(studio):
    A, c, tmp = studio
    r = unfinished(A, "IMG_0001.NEF")
    p = ps().path_of(r["id"])
    good, rec = p.read_bytes(), ps().key_path(r["id"]).read_bytes()
    bend(p)
    new = restart(A, r["id"])
    aside = row(A, "IMG_0001 (set aside).NEF")
    assert new["id"] != r["id"] and aside["id"] == r["id"] and aside["fkey"] == r["fkey"] and ps().key_path(r["id"]).read_bytes() == rec
    assert "The app found an older IMG_0001.NEF of Diaz Family, Family" in text(alerts(c))
    assert row(A, "IMG_0001 (set aside).NEF")["state"] == "aside"
    p.write_bytes(good)
    assert "found an older" not in alerts(c)
    now = [x for x in _sql(A, "SELECT id, state, name, fkey FROM photo_files WHERE id=?", (r["id"],))][0]
    assert tuple(now) == (r["id"], "done", "IMG_0001 (2).NEF", r["fkey"])
    assert disk(A)["IMG_0001 (2).NEF"] == A1 and "opens again, so it is back on record" in str([tuple(x) for x in _sql(A, "SELECT action FROM audit")])
    mirror(A)
    assert opens(r, copies(tmp)[r["id"]]) == A1

def test_a_version_that_comes_back_is_a_version_of_its_photo_again(studio):
    A, c, tmp = studio
    r = row(A, "IMG_0001.NEF")
    sel = row(A, "IMG_0002.NEF")
    do(A, "UPDATE photo_files SET kind='export' WHERE id=?", (sel["id"],))
    do(A, "UPDATE photo_files SET kind='version', version_of=? WHERE id=?", (sel["id"], r["id"]))
    unfinished(A, "IMG_0001.NEF")
    p = ps().path_of(r["id"])
    good = p.read_bytes()
    bend(p)
    con = A.connect()
    assert ps().spare(con, con.execute("SELECT * FROM photo_files WHERE id=?", (r["id"],)).fetchone()) == "aside"
    con.close()
    p.write_bytes(good)
    with A.app.app_context():
        A.scan_missing_photos()
    now = row(A, "IMG_0001.NEF")
    assert (now["id"], now["state"], now["version_of"], now["note"]) == (r["id"], "done", sel["id"], "")

def test_a_new_key_never_touches_the_key_record_of_a_file_set_aside(studio):

    import json

    import datakey
    import db as D
    import pqdatakey
    import pqupgrade
    import rotate
    from vault import keys as VK
    A, c, tmp = studio
    r = older_record(A, "IMG_0001.NEF")
    restart(A, r["id"])
    rec, was = ps().key_path(r["id"]).read_bytes(), tuple(row(A, "IMG_0001 (set aside).NEF"))
    con = A.connect()
    assert row(A, "IMG_0001 (set aside).NEF")["fkey"] == "0" * 64
    assert r["id"] not in {x["id"] for x in pqupgrade._local_rows(con)} and r["id"] in {p.stem for p in pqupgrade._stray_keys(con)}
    ps().reseal_keys(con, VK.master_pub(con))
    pqdatakey._put(con, pqdatakey.PENDING, json.dumps(dict(id=r["id"], fkey="2" * 64, reset=1, rowid=None)))
    con.commit()
    pqdatakey.settle_pending(con, VK.master_pub(con))
    con.close()
    rotate._stage_photos(D.DB_PATH, datakey.dk())
    with A.app.app_context():
        A._seal_missing_photo_keys()
    assert ps().key_path(r["id"]).read_bytes() == rec and tuple(row(A, "IMG_0001 (set aside).NEF")) == was
    assert not list(ps().ROOT.rglob(r["id"] + ".*" + rotate.STAGED)) and opens(r, ps().path_of(r["id"])) == A1

@pytest.mark.parametrize("how", ["delete", "in place", "batch", "upload", "mark", "page"])
def test_no_other_way_removes_or_changes_a_file_set_aside(studio, how):
    A, c, tmp = studio
    r = older_record(A, "IMG_0001.NEF")
    do(A, "UPDATE photo_files SET kind='export' WHERE id=?", (r["id"],))
    restart(A, r["id"])
    name = "IMG_0001 (set aside).NEF"
    was = tuple(row(A, name))
    said = "IMG_0001.NEF is an older file that the app keeps, so nothing was deleted. See Alerts to take it off the list."
    if how == "delete":
        got = text(c.post(f"/photo/{r['id']}/delete", environ_base=E, follow_redirects=True).get_data(as_text=True))
    elif how == "in place":
        a = c.post(f"/photo/{r['id']}/delete", headers={"X-Fetch": "1"}, environ_base=E)
        got = a.get_json()["message"]
        assert a.status_code == 409
    elif how == "batch":
        got = text(c.post("/session/1/photos/delete", data={"what": "pick", "pick": r["id"], "n": "1"}, environ_base=E,
                          follow_redirects=True).get_data(as_text=True))
    elif how == "upload":
        got = c.post(f"/session/1/photos/upload?kind=export&size=3000&id={r['id']}&offset=0", data=A1, headers={"X-File-Name": name},
                     environ_base=E).get_json()["message"]
        said = "The app keeps an older file under that name: see Alerts. Give this one another name."
    elif how == "mark":
        assert c.post(f"/session/1/photo/{r['id']}/mark", data={"mark": "retouch", "set": "1"}, environ_base=E).status_code == 404
        got = said
    else:
        assert c.get(f"/session/1/photo/{r['id']}", environ_base=E).status_code == 404
        got = said
    assert said in got
    assert tuple(row(A, name)) == was and opens(r, ps().path_of(r["id"])) == A1 and ps().key_path(r["id"]).exists()

@pytest.mark.parametrize("why", ["read back", "full disk"])
def test_a_power_cut_never_leaves_an_unfinished_file_with_every_byte(studio, monkeypatch, why):
    A, c, tmp = studio
    size = ps().REC + 500
    s = expect(c, [("IMG_0009.NEF", b"q" * size)])[0]
    con = A.connect()
    r = con.execute("SELECT * FROM photo_files WHERE id=?", (s["id"],)).fetchone()
    seen = []

    class Con:
        def __getattr__(self, k):
            return getattr(con, k)

        def commit(self):
            con.commit()
            other = A.connect()
            seen.append(tuple(other.execute("SELECT state, received, ct_len FROM photo_files WHERE id=?", (s["id"],)).fetchone())
                        + (ps()._on_disk(s["id"]),))
            other.close()
    if why == "read back":
        monkeypatch.setattr(ps(), "own_hash", lambda *a, **k: "")
    else:
        real = ps()._write_all

        def full(fd, data):
            if len(data) < ps().REC and len(data) > 100:
                import os
                os.write(fd, bytes(data[:50]))
                raise ps().DiskFull(ps().FULL_AGAIN)
            real(fd, data)
        monkeypatch.setattr(ps(), "_write_all", full)
    with pytest.raises(ps().UploadError):
        ps().append(Con(), r, 0, io.BytesIO(b"q" * size), size)
    now = con.execute("SELECT * FROM photo_files WHERE id=?", (s["id"],)).fetchone()
    con.close()
    assert seen and all(x == ("partial", 0, 0, 0) for x in seen) and now["fkey"] != r["fkey"]

@pytest.mark.parametrize("n", [5, 6, 8])
def test_alerts_says_how_many_more_files_were_set_aside(studio, n):
    A, c, tmp = studio
    drop(c, [(f"IMG_{i:04d}.NEF", bytes([i]) * 3000) for i in range(11, 11 + n)])
    for i in range(11, 11 + n):
        restart(A, older_record(A, f"IMG_{i:04d}.NEF")["id"])
    said = text(alerts(c))
    assert said.count("The app found an older ") == 5
    more = {5: "", 6: "And 1 more older file like this.",
            8: "And 3 more older files like this."}[n]
    assert more in said and ("more older file" in said) == bool(more)

