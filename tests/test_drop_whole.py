import hashlib
import html
import json
import os

import pytest

from test_photos_b2 import (BASE, E, _history, _needs, _page, _row, _session, _sql, _tab, _task, browser, calm_day, env,
                            jpeg, two_locations)

MIB = 1 << 20
MOD = 1766600000000

def content(b, n=None):
    b = b if n is None else b[:n]
    return hashlib.sha256(b"".join(hashlib.sha256(b[i:i + MIB]).digest() for i in range(0, len(b), MIB))).hexdigest()

def post(c, url, body):
    return c.post(url, data=json.dumps(body), headers={"Content-Type": "application/json"}, environ_base=E)

def expect(c, files, kind="raw", mod=MOD):
    r = post(c, "/session/1/photos/expect", dict(kind=kind, files=[dict(name=n, size=len(b), mod=mod) for n, b in files]))
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()["files"]

def put(c, slot, data, kind="raw", upto=None):

    q = f"kind={kind}&size={len(data)}&id={slot['id']}"
    from urllib.parse import quote
    h = {"X-File-Name": quote(slot["name"])}
    at = c.get(f"/session/1/photos/status?{q}", headers=h, environ_base=E).get_json()["received"]
    while at < (upto or len(data)):
        r = c.post(f"/session/1/photos/upload?{q}&offset={at}", data=data[at:min(at + 8 * MIB, upto or len(data))],
                   headers=dict(h, **{"Content-Type": "application/octet-stream"}), environ_base=E)
        assert r.status_code == 200, r.get_data(as_text=True)
        at = r.get_json()["received"]

def drop(c, files, kind="raw", mod=MOD, stop=None):

    out = []
    for i, ((n, b), s) in enumerate(zip(files, expect(c, files, kind, mod))):
        if s.get("message"):
            out.append(s["message"])
            continue
        if s["check"]:
            j = post(c, "/session/1/photos/same", dict(id=s["id"], hashes={k: [m, content(b, m)] for k, m in s["check"]})).get_json()
            assert j["ok"], j
            s = j
            if j.get("again"):
                j["shown"] = n
            if j["same"] and j["received"] == len(b):
                out.append("=" + j["name"])
                continue
        if stop is not None and i >= stop:
            continue
        put(c, s, b, kind)
        out.append(s.get("shown") or s["name"])
    return out

def shots(n, size=3000, start=1):
    return [(f"IMG_{i:04d}.NEF", bytes([i % 251]) * size) for i in range(start, start + n)]

def rows(A, state="done"):
    return {r[0]: r[1] for r in _sql(A, "SELECT name, id FROM photo_files WHERE state=? ORDER BY name", (state,))}

def kept(A, name):
    import photostore
    con = A.connect()
    try:
        return photostore.plain_bytes(con.execute("SELECT * FROM photo_files WHERE name=? AND state='done'", (name,)).fetchone())
    finally:
        con.close()

def today_(c):
    return html.unescape(c.get("/", environ_base=E).get_data(as_text=True))

@pytest.mark.parametrize("arrived", [0, 1, 15, 24])
def test_what_never_arrived_is_named_until_it_does(env, arrived):
    A, c, tmp = env
    _session(A, "shot")
    files = shots(25)
    drop(c, files, stop=arrived)
    said = f"{arrived} of 25 files arrived. Missing: IMG_{arrived + 1:04d}.NEF"
    page = _page(c)
    assert said in page.split('id="photos"')[1] and said in _row(_needs(page), "Upload original photos")
    assert "Drop the same files again: those already here are skipped." in page and "The rest isn't coming" in page
    assert said in today_(c)
    for n, _b in files[arrived:]:
        assert n in page.split('id="missing-raw"')[1].split("</p>")[0]
    took = drop(c, files)
    assert took == ["=" + n for n, _ in files[:arrived]] + [n for n, _ in files[arrived:]]
    page = _page(c)
    assert "Missing:" not in page and "Missing:" not in today_(c) and "isn't coming" not in page
    assert list(rows(A)) == [n for n, _ in files] and not rows(A, "partial")
    assert all(kept(A, n) == b for n, b in files)

def test_a_file_cut_in_the_middle_goes_on_from_there(env):
    A, c, tmp = env
    _session(A, "shot")
    big = [("IMG_0001.NEF", os.urandom(3 * MIB + 77)), ("IMG_0002.NEF", os.urandom(2 * MIB))]
    s = expect(c, big)
    put(c, s[0], big[0][1], upto=2 * MIB)
    assert "0 of 2 files arrived. Missing: IMG_0001.NEF, IMG_0002.NEF" in _page(c) and "Unfinished: IMG_0001.NEF (2 MB of 3 MB)" in _page(c)
    s = expect(c, big)
    assert s[0]["check"] and s[0]["check"][0][1] == 2 * MIB and not s[1]["check"]
    j = post(c, "/session/1/photos/same", dict(id=s[0]["id"], hashes={s[0]["check"][0][0]: [2 * MIB, content(big[0][1], 2 * MIB)]})).get_json()
    assert j["same"] and j["received"] == 2 * MIB and j["name"] == "IMG_0001.NEF"
    assert drop(c, big) == ["IMG_0001.NEF", "IMG_0002.NEF"] and kept(A, "IMG_0001.NEF") == big[0][1] and len(rows(A)) == 2

def test_two_tabs_drop_the_same_files(env):
    A, c, tmp = env
    _session(A, "shot")
    files = shots(3)
    a, b = expect(c, files), expect(c, files)
    assert [s["id"] for s in a] == [s["id"] for s in b]
    put(c, a[0], files[0][1])
    put(c, b[1], files[1][1])
    assert "2 of 3 files arrived. Missing: IMG_0003.NEF" in _page(c)
    put(c, b[2], files[2][1])
    assert len(rows(A)) == 3 and not rows(A, "partial")

def test_two_cards_with_the_same_names_and_sizes_are_both_kept(env):
    A, c, tmp = env
    _session(A, "shot")
    one = [("IMG_0013.NEF", b"head" * 300000 + b"1" * 9), ("IMG_0014.NEF", b"x" * 5000)]
    two = [("IMG_0013.NEF", b"head" * 300000 + b"2" * 9), ("IMG_0014.NEF", b"y" * 4000)]
    assert drop(c, one) == ["IMG_0013.NEF", "IMG_0014.NEF"]
    assert drop(c, two, mod=MOD + 5000) == ["IMG_0013 (2).NEF", "IMG_0014 (2).NEF"]
    assert [kept(A, n) for n in ("IMG_0013.NEF", "IMG_0013 (2).NEF", "IMG_0014.NEF", "IMG_0014 (2).NEF")] == [
        one[0][1], two[0][1], one[1][1], two[1][1]]
    assert drop(c, two) == ["=IMG_0013 (2).NEF", "=IMG_0014 (2).NEF"] and drop(c, one) == ["=IMG_0013.NEF", "=IMG_0014.NEF"]
    assert len(rows(A)) == 4 and "Missing:" not in _page(c)
    said = [h for h in _history(A) if h.startswith("Kept ")]
    assert said == ["Kept IMG_0014 (2).NEF beside a different IMG_0014.NEF", "Kept IMG_0013 (2).NEF beside a different IMG_0013.NEF"]

def test_a_second_card_never_fills_the_gap_the_first_one_left(env):
    A, c, tmp = env
    _session(A, "shot")
    one, two = shots(3), [(n, b"z" * len(b)) for n, b in shots(3)]
    drop(c, one, stop=1)
    assert drop(c, two, mod=MOD + 60000) == [f"IMG_000{i} (2).NEF" for i in (1, 2, 3)]
    assert "4 of 6 files arrived. Missing: IMG_0002.NEF, IMG_0003.NEF. " in _page(c)
    assert drop(c, one) == ["=IMG_0001.NEF", "IMG_0002.NEF", "IMG_0003.NEF"]
    assert len(rows(A)) == 6 and all(kept(A, n) == b for n, b in one)

def test_what_cannot_be_compared_is_kept_twice(env):
    A, c, tmp = env
    _session(A, "shot")
    files = shots(1)
    drop(c, files)
    fid = rows(A)["IMG_0001.NEF"]
    for hashes in ({}, {fid: [3000, ""]}, {fid: [3000, "0" * 64]}, {fid: [2999, content(files[0][1])]}, {"x": 1}, {fid: "no"}):
        s = expect(c, files)[0]
        j = post(c, "/session/1/photos/same", dict(id=s["id"], hashes=hashes)).get_json()
        assert j == dict(ok=True, same=False, id=s["id"], name="IMG_0001 (2).NEF", received=0), hashes
    import photostore
    p = photostore.path_of(fid)
    p.write_bytes(p.read_bytes()[:-1] + b"\0")
    s = expect(c, files)[0]
    j = post(c, "/session/1/photos/same", dict(id=s["id"], hashes={fid: [3000, content(files[0][1])]})).get_json()
    assert j["same"] is False

def test_a_page_from_before_the_update_never_calls_a_file_the_same_by_its_name_and_size(env):
    A, c, tmp = env
    _session(A, "shot")
    drop(c, shots(1))
    r = c.get("/session/1/photos/status?kind=raw&size=3000", headers={"X-File-Name": "IMG_0001.NEF"}, environ_base=E)
    assert r.status_code == 409 and "Reload this page" in r.get_json()["message"] and "received" not in r.get_json()

def test_the_rest_is_not_coming(env):
    A, c, tmp = env
    _session(A, "shot")
    drop(c, shots(4), stop=2)
    page = _page(c)
    assert "Stop waiting for these 2 files: IMG_0003.NEF, IMG_0004.NEF? They are not in your studio." in page
    c.post("/session/1/photos/not-coming", data=dict(kind="raw", n="1", back="/c/1?s=1"), environ_base=E)
    assert len(rows(A, "partial")) == 2
    import app
    app._PIECE_AT.clear()
    c.post("/session/1/photos/not-coming", data=dict(kind="raw", n="2", back="/c/1?s=1"), environ_base=E)
    assert not rows(A, "partial") and len(rows(A)) == 2 and "Missing:" not in _page(c) and "Missing:" not in today_(c)
    r = _sql(A, "SELECT action, note FROM audit WHERE action LIKE 'Said%'")
    assert [tuple(x) for x in r] == [("Said the rest isn't coming: 2 files dropped never arrived", "IMG_0003.NEF, IMG_0004.NEF")]

def test_not_while_files_are_still_arriving(env):
    A, c, tmp = env
    _session(A, "shot")
    drop(c, shots(4), stop=2)
    r = c.post("/session/1/photos/not-coming", data=dict(kind="raw", n="2", back="/c/1?s=1"), environ_base=E, follow_redirects=True)
    assert "Files are still arriving for this session" in r.get_data(as_text=True) and len(rows(A, "partial")) == 2

def test_original_photos_are_not_done_while_a_file_is_missing(env):
    A, c, tmp = env
    two_locations(tmp)
    _session(A, "shot")
    drop(c, shots(3), stop=2)
    import photostore
    mark = photostore.config_mark({"type": "local", "path": str(tmp / "second")})
    _sql(A, "UPDATE photo_files SET mirrored=? WHERE state='done'", (mark,))

    def settle():
        with A.app.test_request_context():
            A.settle_backups()
            A.db().commit()
        _page(c)
    settle()
    row = _row(_needs(_page(c)), "Upload original photos")
    assert not _task(A, "Back up photos")[0] and not [h for h in _history(A) if "both storage locations" in h]
    assert row.index("2 of 3 files arrived. Missing: IMG_0003.NEF.") < row.index("On both storage locations: 2 of 2")
    drop(c, shots(3))
    settle()
    assert not _task(A, "Back up photos")[0]
    _sql(A, "UPDATE photo_files SET mirrored=?", (mark,))
    settle()
    assert _task(A, "Back up photos")[0] and "Upload original photos done: the 3 files in Originals are on both storage locations" in _history(A)

def test_the_testers_course_9_of_25_with_2_cut_never_closes_the_step(env):

    A, c, tmp = env
    two_locations(tmp)
    (tmp / "second").mkdir()
    (tmp / "second" / ".vault-root").write_text("")
    _session(A, "shot")
    files = [(f"IMG_{i:04d}.NEF", bytes([i]) * (3 * MIB if i in (10, 11) else 3000)) for i in range(1, 26)]
    slots = expect(c, files)
    for i in range(9):
        put(c, slots[i], files[i][1])
    for i in (9, 10):
        put(c, slots[i], files[i][1], upto=2 * MIB)

    def copied():
        A._mirror_now()
        with A.app.test_request_context():
            A.settle_backups()
            A.db().commit()
        return html.unescape(c.get("/c/1?s=1", environ_base=E).get_data(as_text=True))
    page = copied()
    assert _sql(A, "SELECT COUNT(*) FROM photo_files WHERE COALESCE(mirrored, '')!=''")[0][0] == 9 == len(list((tmp / "second").rglob("*.lap")))
    row = _row(_needs(page), "Upload original photos")
    assert "9 of 25 files arrived. Missing: IMG_0010.NEF, IMG_0011.NEF, IMG_0012.NEF" in row and not _task(A, "Back up photos")[0]
    assert "9 of 25 files arrived." in today_(c) and not [h for h in _history(A) if "both storage locations" in h]
    drop(c, files)
    assert len(rows(A)) == 25 and not rows(A, "partial")
    page = _page(c)
    assert not _task(A, "Back up photos")[0] and "On both storage locations: 9 of 25 files in Originals; 16 still to be copied" in page
    assert "Upload original photos" in today_(c)
    page = copied()
    assert _task(A, "Back up photos")[0] and "Upload original photos done: the 25 files in Originals are on both storage locations" in _history(A)
    assert all(kept(A, n) == b for n, b in files)

    import photostore
    second = {p.stem: p for p in (tmp / "second").rglob("*.lap")}
    assert set(second) == set(rows(A).values()) and len(second) == 25
    assert all(second[i].read_bytes() == photostore.path_of(i).read_bytes() for i in second)
    assert not [p for p in (tmp / "data").rglob("*.lap")] + [p for p in (tmp / "vault").rglob("*.lap")]

def _exports(n):
    return [(f"pic{i}.jpg", jpeg((20 * i, 90, 40))) for i in range(1, n + 1)]

def test_the_edited_photos_have_not_arrived_with_the_first_of_them(env):
    A, c, tmp = env
    _session(A, "shot")
    drop(c, _exports(3), "export", stop=1)
    assert not _task(A, "Edit")[0] and not _task(A, "Cull")[0]
    assert "1 of 3 photos arrived. Missing: pic2.jpg, pic3.jpg. " in _row(_needs(_page(c)), "Upload edited photos")
    drop(c, _exports(3), "export")
    assert _task(A, "Edit")[0] and _task(A, "Cull")[0]

def test_a_gallery_is_not_built_without_the_photos_that_never_arrived(env):
    A, c, tmp = env
    _session(A, "shot")
    drop(c, _exports(3), "export", stop=2)
    r = c.post("/session/1/gallery/build", data={"from": "uploads"}, environ_base=E)
    page = html.unescape(r.get_data(as_text=True))
    assert "1 of 3 photos hasn't arrived" in page and "Missing: pic3.jpg." in page and "Build it anyway" in page
    assert not _sql(A, "SELECT built_at FROM galleries WHERE session_id=1 AND built_at IS NOT NULL")
    r = c.post("/session/1/gallery/build", data={"from": "uploads", "as_is": "1"}, environ_base=E)
    assert r.status_code == 302

def test_two_different_photos_of_one_name_are_both_in_the_selection(env):
    A, c, tmp = env
    _session(A, "shot")
    a, b = jpeg((200, 10, 10)), jpeg((10, 10, 200))
    n = max(len(a), len(b))
    a, b = a.ljust(n, b"\0"), b.ljust(n, b"\0")
    drop(c, [("IMG_0001.jpg", a)], "export")
    assert drop(c, [("IMG_0001.jpg", b)], "export", mod=MOD + 1) == ["IMG_0001 (2).jpg"]
    import photostore
    con = A.connect()
    assert [r["name"] for r in photostore.current_rows(con, 1)] == ["IMG_0001 (2).jpg", "IMG_0001.jpg"] or \
        sorted(r["name"] for r in photostore.current_rows(con, 1)) == ["IMG_0001 (2).jpg", "IMG_0001.jpg"]
    con.close()

def test_a_newer_version_that_never_arrived_is_said_too(env):
    A, c, tmp = env
    _session(A, "shot")
    drop(c, _exports(2), "export")
    s = expect(c, [("pic1-Edit.jpg", jpeg((1, 2, 3))), ("nothing-like-it.jpg", jpeg())], "version")
    assert s[0]["name"] == "pic1-Edit.jpg" and "matches no photo in the selection" in s[1]["message"]
    page = _page(c)
    assert "0 of 1 newer version arrived. Missing: pic1-Edit.jpg." in page and 'name="kind" value="version"' in page
    assert _sql(A, "SELECT note FROM audit WHERE action='Not added: 1 of the 2 files dropped'")[0][0].startswith("nothing-like-it.jpg matches no photo")
    assert drop(c, [("pic1-Edit.jpg", jpeg((1, 2, 3)))], "version") == ["pic1-Edit.jpg"] and "Missing:" not in _page(c)

def test_the_list_is_taken_whole_or_not_at_all(env):
    A, c, tmp = env
    _session(A, "shot")
    for body in ({}, [], dict(kind="raw", files=[]), dict(kind="raw", files=["a"]), dict(kind="other", files=[dict(name="a", size=1)]),
                 dict(kind="raw", files=[dict(name="a.NEF", size=5, mod="x")])):
        assert post(c, "/session/1/photos/expect", body).status_code == 400, body
    assert not rows(A, "partial")
    s = expect(c, [("ok.NEF", b"1"), ("empty.NEF", b"")])
    assert s[0]["name"] == "ok.NEF" and s[1]["message"] == "Files from 1 byte to 4 GB."

def _files(tmp, files, card="card"):

    d = tmp / card
    d.mkdir(exist_ok=True)
    for n, b in files:
        (d / n).write_bytes(b)
        os.utime(d / n, (MOD // 1000, MOD // 1000))
    return [str(d / n) for n, _b in files]

@pytest.mark.parametrize("dies_at", [0, 2, 5])
def test_the_browser_is_killed_and_the_page_says_what_is_missing(browser, env, dies_at):
    A, c, tmp = env
    _session(A, "shot")
    files = shots(6, size=2000)
    ctx, p = _tab(browser, c, width=1280)
    n = []

    def dies(route, request):
        n.append(1)
        route.abort() if len(n) > dies_at else route.fallback()
    ctx.route(BASE + "/session/1/photos/upload*", dies)
    p.goto(BASE + "/c/1?s=1")
    p.set_input_files("#dz-raw-1-in", files=_files(tmp, files))
    for _ in range(200):
        if len(n) > dies_at and len(rows(A, "done")) == dies_at:
            break
        p.wait_for_timeout(100)
    ctx.close()
    ctx, p = _tab(browser, c, width=1280)
    try:
        p.goto(BASE + "/c/1?s=1")
        assert f"{dies_at} of 6 files arrived. Missing: " in p.locator("#missing-raw").inner_text()
        p.set_input_files("#dz-raw-1-in", files=_files(tmp, files))
        note = p.locator(".ui-added").first
        note.wait_for(timeout=20000)
        assert note.inner_text() == (f"{6 - dies_at} file{'' if dies_at == 5 else 's'} added"
                                     + (f". {dies_at} were already here" if dies_at else ""))
        p.locator("#missing-raw").wait_for(state="detached")
        assert len(rows(A)) == 6 and not rows(A, "partial")
    finally:
        ctx.close()

def test_the_result_of_the_drop_names_the_file_kept_beside_and_the_one_refused(browser, env):
    A, c, tmp = env
    _session(A, "shot")
    drop(c, [("IMG_0001.NEF", b"a" * 3 * MIB)])
    ctx, p = _tab(browser, c, width=1280)
    try:
        p.goto(BASE + "/c/1?s=1")
        p.set_input_files("#dz-raw-1-in", files=_files(tmp, [("IMG_0001.NEF", b"a" * (3 * MIB - 1) + b"b"), ("empty.NEF", b"")]))
        p.locator(".ui-added", has_text="1 file added").wait_for(timeout=20000)
        text = " ".join(p.locator(".ui-added").all_inner_texts())
        assert "A different IMG_0001.NEF was already here, so this one is kept as IMG_0001 (2).NEF. Both are kept." in text
        assert "1 file was not added. empty.NEF: Files from 1 byte to 4 GB." in text
        p.set_input_files("#dz-raw-1-in", files=_files(tmp, [("IMG_0001.NEF", b"a" * 3 * MIB)], "again"))
        p.locator(".ui-added", has_text="1 was already here, nothing to add").wait_for(timeout=20000)
    finally:
        ctx.close()
    assert list(rows(A)) == ["IMG_0001 (2).NEF", "IMG_0001.NEF"]

def test_nothing_goes_up_when_the_list_did_not_reach_the_app(browser, env):
    A, c, tmp = env
    _session(A, "shot")
    ctx, p = _tab(browser, c, width=1280)
    ctx.route(BASE + "/session/1/photos/expect", lambda route, request: route.abort())
    try:
        p.goto(BASE + "/c/1?s=1")
        p.set_input_files("#dz-raw-1-in", files=_files(tmp, shots(2)))
        p.locator(".ui-note-error", has_text="Nothing was uploaded. Drop them again.").wait_for(timeout=20000)
    finally:
        ctx.close()
    assert not rows(A) and not rows(A, "partial")

