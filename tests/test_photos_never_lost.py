import html
import shutil
from pathlib import Path

import pytest

from test_drop_whole import (E, _session, _sql, browser, calm_day, content, drop, env, expect, post, put, rows, shots)
from test_gone_from_disk import _an_empty_photos_folder, alerts, disk, mirror, no_hashes, second

A1, A2, Z = b"a" * 3000, b"b" * 3000, b"z" * 3000
NOT_CONNECTED = "looks empty or not connected"

def ps():
    import photostore
    return photostore

def away(p):

    p = Path(p)
    p.rename(p.with_name(p.name + ".aside"))
    p.mkdir()

def back(p):
    p = Path(p)
    if p.with_name(p.name + ".aside").exists():
        shutil.rmtree(p)
        p.with_name(p.name + ".aside").rename(p)

def row(A, name):
    con = A.connect()
    try:
        return con.execute("SELECT * FROM photo_files WHERE name=?", (name,)).fetchone()
    finally:
        con.close()

def do(A, sql, args=()):
    con = A.connect()
    con.execute(sql, args)
    con.commit()
    con.close()

def bend(p):
    b = bytearray(Path(p).read_bytes())
    b[200] ^= 1
    Path(p).write_bytes(b)

def copies(tmp):
    return {p.stem: p for r in ("second", "second.aside") for p in (tmp / r).rglob("*.lap")}

def opens(r, path):
    from latens_arca import perennis
    try:
        with open(path, "rb") as f:
            return b"".join(perennis.iter_open(f, r["fkey"], r["id"], size=r["size"], records=r["records"]))
    except Exception:
        return None

def nothing_false(A, c, tmp):

    text = alerts(c)
    lost = not any((ps().PHOTOS_ROOT / x).exists() for x in ("sealed", ps().FOLDER_MARK))
    assert (NOT_CONNECTED in text) == lost
    con = A.connect()
    done = con.execute("SELECT * FROM photo_files WHERE state='done'").fetchall()
    con.close()
    have = copies(tmp)
    if "not in your backup locations" in text:
        assert any(not ps().path_of(r["id"]).exists() and r["id"] not in have for r in done), text
    here = [r for r in done if opens(r, ps().path_of(r["id"])) is not None]
    if "not on this machine" in text:
        assert any(not ps().path_of(r["id"]).exists() for r in done), text
    if "can't be opened on this machine" in text:
        assert len(here) < len(done), text
    if "has a copy that the app can't open" in text:
        assert any(r["id"] in have and opens(r, have[r["id"]]) is None for r in done), text
    return text

@pytest.fixture
def studio(env):
    A, c, tmp = env
    second(tmp)
    _session(A, "shot")
    drop(c, [("IMG_0001.NEF", A1), ("IMG_0002.NEF", A2)])
    mirror(A)
    assert set(copies(tmp)) == set(rows(A).values()) and ps().folder_state(A.connect()) == "ok"
    yield A, c, tmp
    back(ps().PHOTOS_ROOT)

FAULTS = ("photos away", "second away", "both away", "missing", "damaged", "missing, second away", "damaged, second away",
          "missing, never copied, second away")

@pytest.mark.parametrize("known", [True, False], ids=["hash", "no-hash"])
@pytest.mark.parametrize("end", ["finished", "before the first byte", "isn't coming"])
@pytest.mark.parametrize("same", [True, False], ids=["same", "different"])
@pytest.mark.parametrize("fault", FAULTS)
def test_whatever_is_away_and_whatever_is_dropped_every_original_opens(studio, fault, same, end, known):
    A, c, tmp = studio
    if not known:
        no_hashes(A)
    r1 = row(A, "IMG_0001.NEF")
    confirmed = {A1, A2}
    if "never copied" in fault:
        do(A, "UPDATE photo_files SET mirrored=NULL WHERE id=?", (r1["id"],))
        copies(tmp)[r1["id"]].unlink()
        confirmed = {A2}
    if "missing" in fault:
        ps().path_of(r1["id"]).unlink()
    if "damaged" in fault:
        bend(ps().path_of(r1["id"]))
    if fault in ("photos away", "both away"):
        away(ps().PHOTOS_ROOT)
    if "second away" in fault or fault == "both away":
        away(tmp / "second")
    if end == "finished":
        mirror(A)
        nothing_false(A, c, tmp)
    new = [("IMG_0001.NEF", A1 if same else Z)]
    if fault in ("photos away", "both away"):
        r = post(c, "/session/1/photos/expect", dict(kind="raw", files=[dict(name="IMG_0001.NEF", size=3000, mod=5)]))
        assert r.status_code == 409 and NOT_CONNECTED in r.get_json()["message"]
        assert not list(ps().PHOTOS_ROOT.rglob("*")) and len(_sql(A, "SELECT 1 FROM photo_files")) == 2
    else:
        did = drop(c, new, mod=5, stop=None if end == "finished" else 0)
        if end == "finished" or did:
            confirmed.add(new[0][1])
        n = len(_sql(A, "SELECT 1 FROM photo_files WHERE state='partial'"))
        if end == "isn't coming" and n:
            A._PIECE_AT.clear()
            c.post("/session/1/photos/not-coming", data={"kind": "raw", "n": str(n)}, environ_base=E)
            assert not _sql(A, "SELECT 1 FROM photo_files WHERE state='partial'")
    nothing_false(A, c, tmp)
    back(ps().PHOTOS_ROOT)
    back(tmp / "second")
    ps()._AWAY.clear()
    mirror(A)
    mirror(A)
    have = disk(A)
    assert confirmed <= set(have.values()), {k: v[:3] for k, v in have.items()}
    con = A.connect()
    done = con.execute("SELECT * FROM photo_files WHERE state='done'").fetchall()
    con.close()
    kept = copies(tmp)
    for r in done:
        assert r["name"] in have or (r["name"] == "IMG_0001.NEF" and "never copied" in fault), r["name"]
        if r["id"] in kept:
            assert opens(r, kept[r["id"]]) == have[r["name"]], r["name"]
    assert row(A, "IMG_0001.NEF")["fkey"] == r1["fkey"]
    text = nothing_false(A, c, tmp)
    if "never copied" not in fault:
        assert "on this machine" not in text and NOT_CONNECTED not in text
        assert have["IMG_0001.NEF"] == A1
    if same and known and "photos" not in fault and fault != "both away" and end == "finished":
        assert set(have) == {"IMG_0001.NEF", "IMG_0002.NEF"}
    if not same and end == "finished" and "photos" not in fault and fault != "both away":
        assert have["IMG_0001 (2).NEF"] == Z

def test_a_location_that_cannot_be_opened_never_reads_as_no_copy_there(studio):
    A, c, tmp = studio
    r = row(A, "IMG_0001.NEF")
    ps().path_of(r["id"]).unlink()
    away(tmp / "second")
    with A.app.app_context():
        places = A._photo_places()
    assert len(places) == 2
    con = A.connect()
    assert ps().recover(con, r, places) == "unknown"
    ps().bring_all_back(con, places)
    con.close()
    assert row(A, "IMG_0001.NEF")["mirrored"] == r["mirrored"]
    mirror(A)
    assert "not in your backup locations" not in alerts(c)

def test_an_update_with_the_photos_in_place_sees_nothing_of_the_mark(studio):
    A, c, tmp = studio
    (ps().PHOTOS_ROOT / ps().FOLDER_MARK).unlink()
    do(A, "DELETE FROM settings WHERE key='photos_folder'")
    assert NOT_CONNECTED not in alerts(c)
    assert drop(c, [("IMG_0003.NEF", Z)]) == ["IMG_0003.NEF"]
    assert (ps().PHOTOS_ROOT / ps().FOLDER_MARK).exists() and ps().folder_state(A.connect()) == "ok"

def test_nothing_is_written_into_a_photos_folder_that_is_not_there(studio):
    A, c, tmp = studio
    away(ps().PHOTOS_ROOT)
    con = A.connect()
    for f in (lambda: ps().start(con, 1, "raw", "x.NEF", 10), lambda: ps().keep(con, "receipt", "r.pdf", b"x")):
        with pytest.raises(ps().UploadError, match="not connected"):
            f()
    assert ps().mirror_pass(con, A._photo_places()[0]) == (0, 0, 0)
    con.close()
    r = c.get("/session/1/photos/status?kind=raw&size=10", headers={"X-File-Name": "y.NEF"}, environ_base=E)
    assert r.status_code == 409 and NOT_CONNECTED in r.get_json()["message"]
    assert not list(ps().PHOTOS_ROOT.rglob("*"))
    text = alerts(c)
    assert NOT_CONNECTED in text and "This is the right folder" in text and "upload them again" not in text

def test_a_new_disk_is_the_right_folder_once_the_owner_says_so(studio):
    A, c, tmp = studio
    away(ps().PHOTOS_ROOT)
    page = c.get("/alerts", environ_base=E).get_data(as_text=True)
    assert 'action="/photos-folder/right"' in page and "data-confirm=" in page.split('action="/photos-folder/right"', 1)[1][:900]
    c.post("/photos-folder/right", environ_base=E)
    assert NOT_CONNECTED not in alerts(c)
    mirror(A)
    assert disk(A) == {"IMG_0001.NEF": A1, "IMG_0002.NEF": A2}
    assert drop(c, [("IMG_0003.NEF", Z)]) == ["IMG_0003.NEF"]

def test_a_record_older_than_its_file_never_cuts_it_back(studio):

    A, c, tmp = studio
    r = row(A, "IMG_0001.NEF")
    do(A, "UPDATE photo_files SET state='partial', received=0, ct_len=0, records=0, done_at=NULL, mirrored=NULL, note='drop:5' WHERE id=?", (r["id"],))
    A._PIECE_AT.clear()
    c.post("/session/1/photos/not-coming", data={"kind": "raw", "n": "1"}, environ_base=E)
    assert ps().path_of(r["id"]).exists()
    drop(c, [("IMG_0001.NEF", Z)], mod=5)
    assert A1 in disk(A).values()
    do(A, "UPDATE photo_files SET state='partial', received=0, ct_len=0, records=0, fkey=? WHERE id=?", ("0" * 64, r["id"]))
    was = ps().path_of(r["id"]).read_bytes()
    con = A.connect()
    new = ps().restart_if_diverged(con, con.execute("SELECT * FROM photo_files WHERE id=?", (r["id"],)).fetchone())
    con.close()
    assert new["id"] != r["id"] and ps().path_of(r["id"]).read_bytes() == was

def test_a_new_master_key_never_overwrites_the_only_key_of_a_file(studio):
    A, c, tmp = studio
    r = row(A, "IMG_0001.NEF")
    kp = ps().key_path(r["id"])
    was = kp.read_bytes()
    do(A, "UPDATE photo_files SET fkey=? WHERE id=?", ("1" * 64, r["id"]))
    from vault import keys as VK
    con = A.connect()
    failed = []
    ps().reseal_keys(con, VK.master_pub(con), failed)
    assert failed == ["IMG_0001.NEF"] and kp.read_bytes() == was
    from vault import web as VW
    with pytest.raises(Exception):
        ps().seal_to_vault(con, [con.execute("SELECT * FROM photo_files WHERE id=?", (r["id"],)).fetchone()], VW.store_backends(),
                           VK.master_pub(con))
    con.close()
    assert ps().path_of(r["id"]).exists() and row(A, "IMG_0001.NEF")["state"] == "done" and kp.read_bytes() == was

@pytest.mark.parametrize("copy_is_good", [True, False])
def test_a_damaged_file_is_never_sent_over_its_copy(studio, copy_is_good):
    A, c, tmp = studio
    r = row(A, "IMG_0001.NEF")
    there = copies(tmp)[r["id"]]
    if not copy_is_good:
        bend(there)
    was = there.read_bytes()
    bend(ps().path_of(r["id"]))
    do(A, "UPDATE photo_files SET mirrored=NULL, content_hash=NULL WHERE id=?", (r["id"],))
    mirror(A)
    assert there.read_bytes() == was
    if copy_is_good:
        assert disk(A)["IMG_0001.NEF"] == A1 and "on this machine" not in alerts(c)
    else:
        assert "1 photo file of Diaz Family" in alerts(c) and "can't be opened on this machine" in nothing_false(A, c, tmp)

def test_a_copy_that_does_not_open_is_never_fetched_back(studio):
    A, c, tmp = studio
    r = row(A, "IMG_0001.NEF")
    bend(copies(tmp)[r["id"]])
    ps().path_of(r["id"]).unlink()
    from vault import backends as B
    with pytest.raises(ps().CopyUnreadable):
        ps().fetch_back(r, B.LocalBackend(str(tmp / "second")))
    assert not ps().path_of(r["id"]).exists()
    mirror(A)
    assert "has a copy that the app can't open" in html.unescape(alerts(c))

def test_what_a_file_holds_is_kept_when_it_is_whole_and_for_older_ones_in_the_background(studio):
    A, c, tmp = studio
    assert [r[0] for r in _sql(A, "SELECT content_hash FROM photo_files ORDER BY name")] == [content(A1), content(A2)]
    no_hashes(A)
    con = A.connect()
    assert ps().hash_some(con, lambda: True) == 2
    assert ps().hash_some(con, lambda: False) == 0
    con.close()
    assert [r[0] for r in _sql(A, "SELECT content_hash FROM photo_files ORDER BY name")] == [content(A1), content(A2)]

def test_only_files_of_the_same_name_are_compared(studio):
    A, c, tmp = studio
    other = row(A, "IMG_0002.NEF")["id"]
    s = expect(c, [("SCAN_9.NEF", A2)])[0]
    j = post(c, "/session/1/photos/same", dict(id=s["id"], hashes={other: [3000, content(A2)]})).get_json()
    assert j["same"] is False and row(A, "SCAN_9.NEF")

def test_an_upload_that_is_not_the_photo_it_was_to_put_back_stays_beside_it(studio):
    A, c, tmp = studio
    r = row(A, "IMG_0001.NEF")
    copies(tmp)[r["id"]].unlink()
    ps().path_of(r["id"]).unlink()
    s = expect(c, [("IMG_0001.NEF", A1)], mod=5)[0]
    j = post(c, "/session/1/photos/same", dict(id=s["id"], hashes={r["id"]: [3000, content(A1)]})).get_json()
    assert j["again"] and j["id"] == s["id"]
    put(c, j, Z)
    assert disk(A)["IMG_0001 (2).NEF"] == Z and row(A, "IMG_0001.NEF")["state"] == "done" and not ps().path_of(r["id"]).exists()

def test_a_file_that_finished_meanwhile_is_not_deleted(studio, monkeypatch):
    A, c, tmp = studio
    drop(c, [("IMG_0003.NEF", Z), ("IMG_0004.NEF", Z)], stop=0)
    con = A.connect()
    stale = ps().missing(con, 1, ("raw",))
    con.close()
    s = {r["name"]: dict(id=r["id"], name=r["name"]) for r in stale}
    put(c, s["IMG_0003.NEF"], Z)
    monkeypatch.setattr(ps(), "missing", lambda *a, **k: stale)
    A._PIECE_AT.clear()
    c.post("/session/1/photos/not-coming", data={"kind": "raw", "n": "2"}, environ_base=E)
    assert disk(A)["IMG_0003.NEF"] == Z and not row(A, "IMG_0004.NEF")
    assert [r[0] for r in _sql(A, "SELECT action FROM audit WHERE action LIKE 'Said the rest%'")] == ["Said the rest isn't coming: 1 file dropped never arrived"]

def test_a_file_whose_piece_is_arriving_is_not_deleted(studio):
    A, c, tmp = studio
    import locks
    drop(c, [("IMG_0003.NEF", Z)], stop=0)
    A._PIECE_AT.clear()
    with locks.photo(row(A, "IMG_0003.NEF")["id"]):
        c.post("/session/1/photos/not-coming", data={"kind": "raw", "n": "1"}, environ_base=E)
    assert row(A, "IMG_0003.NEF")

def test_a_new_files_name_is_on_the_disk_before_it_is_called_received(studio, monkeypatch):
    A, c, tmp = studio
    seen, real = [], ps()._sync_dir

    def sync(p):
        seen.append((Path(p), [r[0] for r in _sql(A, "SELECT state FROM photo_files WHERE name='IMG_0003.NEF'")]))
        return real(p)
    monkeypatch.setattr(ps(), "_sync_dir", sync)
    drop(c, [("IMG_0003.NEF", Z)])
    assert (ps().path_of(row(A, "IMG_0003.NEF")["id"]).parent, ["partial"]) in seen

def test_a_page_from_before_the_update_never_goes_on_with_a_file_by_its_name(studio):
    A, c, tmp = studio
    drop(c, [("IMG_0003.NEF", Z)], stop=0)
    big = b"q" * (3 << 20)
    put(c, expect(c, [("IMG_0004.NEF", big)])[0], big, upto=1 << 20)
    for n, size in (("IMG_0001.NEF", 3000), ("IMG_0003.NEF", 3000), ("IMG_0004.NEF", len(big))):
        r = c.get(f"/session/1/photos/status?kind=raw&size={size}", headers={"X-File-Name": n}, environ_base=E)
        assert r.status_code == 409 and "Reload this page" in r.get_json()["message"]
    assert c.get("/session/1/photos/status?kind=raw&size=5", headers={"X-File-Name": "new.NEF"}, environ_base=E).status_code == 200

def test_the_drop_puts_a_lost_photo_back_and_says_when_it_cannot_tell(browser, studio):
    from test_drop_whole import BASE, _files, _tab
    A, c, tmp = studio
    for n in ("IMG_0001.NEF", "IMG_0002.NEF"):
        copies(tmp)[row(A, n)["id"]].unlink()
        ps().path_of(row(A, n)["id"]).unlink()
    do(A, "UPDATE photo_files SET content_hash=NULL WHERE name='IMG_0002.NEF'")
    ids = rows(A)
    ctx, p = _tab(browser, c, width=1280)
    try:
        p.goto(BASE + "/c/1?s=1")
        p.set_input_files("#dz-raw-1-in", files=_files(tmp, [("IMG_0001.NEF", A1), ("IMG_0002.NEF", A2)]))
        p.locator(".ui-added", has_text="2 files added").wait_for(timeout=20000)
        text = " ".join(p.locator(".ui-added").all_inner_texts())
        assert "IMG_0002.NEF as IMG_0002 (2).NEF: kept under a second name." in text and "can't tell whether they are the same" in text
        assert "IMG_0001 (2)" not in text
    finally:
        ctx.close()
    assert {k: v for k, v in rows(A).items() if k in ids} == ids
    assert disk(A) == {"IMG_0001.NEF": A1, "IMG_0002 (2).NEF": A2}
    mirror(A)
    assert "(1 of the 2 files) are not on this machine, and not in your backup locations" in " ".join(html.unescape(alerts(c)).split()) \
        or "(1 file) are not on this machine" in alerts(c)

def test_the_alert_about_the_folder_and_its_button_in_a_browser(browser, studio):
    from test_drop_whole import BASE, _tab
    A, c, tmp = studio
    away(ps().PHOTOS_ROOT)
    ctx, p = _tab(browser, c, width=1280)
    try:
        p.goto(BASE + "/alerts")
        p.on("dialog", lambda d: d.accept())
        p.get_by_role("button", name="This is the right folder").click()
        ok = p.locator("dialog[open] button.ui-btn-primary, .ui-dialog[open] button.primary")
        if ok.count():
            ok.first.click()
        p.get_by_text("Uploads go on.").wait_for(timeout=16000)
    finally:
        ctx.close()
    assert ps().folder_state(A.connect()) == "ok"

