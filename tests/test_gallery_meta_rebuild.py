import html
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_download_gallery import E, build, env, join, opened, row, session
from test_311_fixes import adobe_rgb_with_gps

NOTE = "These galleries' photos still carry location and camera serial numbers. Rebuild to remove them."

def run(A, sql, args=()):
    con = A.connect()
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()

def check(A, G, deliver_on=True):
    con = A.connect()
    try:
        return G.check_built_metadata(con, deliver_on)
    finally:
        con.close()

def today(c):
    return html.unescape(c.get("/", environ_base=E).get_data(as_text=True))

def online_gallery(A, c, G, tmp, monkeypatch, originals=True, as_before=True, built="2026-11-30", name=None):

    d = tmp / "photos" / "export" / (name or ("own" if originals else "usual"))
    d.mkdir(parents=True)
    adobe_rgb_with_gps(d / "final.jpg")
    c.post("/settings?tab=branding", data={"originals_posted": "1", "form_id": "originals",
                                            **({"originals": "1"} if originals else {})}, environ_base=E)
    import arca
    trim = arca.full_size_photo
    if as_before:
        monkeypatch.setattr(arca, "full_size_photo", lambda raw, keep_gps=False: raw)
    sid = session(A, "realestate")
    build(c, sid, d)
    c.post(f"/session/{sid}/gallery/upload", environ_base=E)
    join("gal-up", sid)
    assert row(A, "SELECT upload_state FROM galleries WHERE session_id=?", (sid,))[0] == "up"
    if as_before:
        monkeypatch.setattr(arca, "full_size_photo", trim)
        run(A, "UPDATE galleries SET meta_trim=0, meta_checked=0, meta_carries=0, built_at=? WHERE session_id=?",
            (built, sid))
    return sid, d

def state(A, sid):
    return tuple(row(A, "SELECT meta_trim, meta_carries, meta_checked FROM galleries WHERE session_id=?", (sid,)))

def test_an_own_jpeg_gallery_is_listed_until_the_rebuilt_copy_is_online(env, monkeypatch):
    A, c, G, tmp, src, host = env
    sid, d = online_gallery(A, c, G, tmp, monkeypatch)
    gid, key = row(A, "SELECT s.gallery_id, COALESCE(NULLIF(g.ekey, ''), g.key) FROM sessions s JOIN galleries g "
                      "ON g.session_id=s.id WHERE s.id=?", (sid,))
    assert G.build_carries(gid, key) is True
    assert NOTE not in today(c)
    assert check(A, G) == 1 and state(A, sid) == (0, 1, 1)
    assert check(A, G) == 0 and state(A, sid) == (0, 1, 1)
    t = today(c)
    assert NOTE in t and "Rebuild The Sample Family's gallery" in t
    build(c, sid, d)
    join("gal-up", sid)
    assert state(A, sid)[:2] == (1, 0)
    assert NOTE not in today(c)
    assert G.build_carries(gid, key) is False
    n_ = 0
    for f in sorted((host / gid).rglob("*.bin")):
        try:
            data = opened(G, key, f.read_bytes(), f.name)
        except Exception:
            continue
        if data[:3] == b"\xff\xd8\xff":
            n_ += 1
            assert not G.photo_carries(data) and b"SERIAL-123456" not in data, f.name
    assert n_ >= 1

def test_a_gallery_taken_down_is_no_longer_listed(env, monkeypatch):
    A, c, G, tmp, src, host = env
    sid, _d = online_gallery(A, c, G, tmp, monkeypatch)
    check(A, G)
    assert NOTE in today(c)
    run(A, "UPDATE galleries SET removed_at='2026-06-17', upload_state='removed' WHERE session_id=?", (sid,))
    assert NOTE not in today(c)

def test_the_usual_delivery_and_older_builds_are_never_listed(env, monkeypatch):
    A, c, G, tmp, src, host = env
    sid, _d = online_gallery(A, c, G, tmp, monkeypatch, originals=False)
    assert check(A, G) == 0 and state(A, sid) == (0, 0, 1)
    sid2, _d2 = online_gallery(A, c, G, tmp, monkeypatch, built="2026-11-20", name="older")
    monkeypatch.setattr(G, "build_carries", lambda gid, key: pytest.fail("a build from before 1.6.5 was read"))
    assert check(A, G) == 0 and state(A, sid2) == (0, 0, 1)
    assert NOTE not in today(c)

@pytest.mark.parametrize("on", [True, False])
def test_files_that_cant_be_read_follow_the_setting(env, monkeypatch, on):
    A, c, G, tmp, src, host = env
    sid, _d = online_gallery(A, c, G, tmp, monkeypatch)
    monkeypatch.setattr(G, "build_carries", lambda gid, key: None)
    check(A, G, deliver_on=on)
    assert state(A, sid)[1] == (1 if on else 0)

def test_a_gallery_built_now_is_trimmed_and_never_checked(env, monkeypatch):
    A, c, G, tmp, src, host = env
    sid, _d = online_gallery(A, c, G, tmp, monkeypatch, as_before=False)
    assert state(A, sid)[:2] == (1, 0)
    monkeypatch.setattr(G, "build_carries", lambda gid, key: pytest.fail("a trimmed build was read"))
    assert check(A, G) == 0 and NOTE not in today(c)

def test_photo_carries():
    import io
    from PIL import Image
    from plugins import gallery as G
    import arca
    from test_arca_full_size_metadata import camera_jpeg
    raw = camera_jpeg()
    assert G.photo_carries(raw) and not G.photo_carries(arca.full_size_photo(raw))
    assert G.photo_carries(arca.full_size_photo(raw, keep_gps=True))
    b = io.BytesIO()
    Image.new("RGB", (32, 32)).save(b, "JPEG")
    assert not G.photo_carries(b.getvalue()) and not G.photo_carries(b"not a jpeg")

def _app(marker, payload):
    return b"\xff" + bytes([marker]) + (len(payload) + 2).to_bytes(2, "big") + payload

def test_photo_carries_reads_xmp_past_the_first_256_kb():

    import io
    from PIL import Image
    from plugins import gallery as G
    b = io.BytesIO()
    Image.new("RGB", (32, 32)).save(b, "JPEG")
    clean = b.getvalue()
    filler = b"".join(_app(0xE9, b"MAKER\0" + bytes([i]) * 60000) for i in range(5))
    xmp = _app(0xE1, b"http://ns.adobe.com/xap/1.0/\0<x:xmpmeta><exif:GPSLatitude>40,26.7N</exif:GPSLatitude></x:xmpmeta>")
    raw = clean[:2] + filler + xmp + clean[2:]
    assert raw.index(b"http://ns.adobe.com/xap/1.0/") > 262144
    assert G.photo_carries(raw)
    assert not G.photo_carries(clean[:2] + filler + clean[2:])

def test_photo_carries_reads_xmp_between_scans():
    import io
    from PIL import Image
    from plugins import gallery as G
    b = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 200, 30)).save(b, "JPEG", progressive=True)
    raw = b.getvalue()
    first = raw.index(b"\xff\xda")
    second = raw.index(b"\xff\xda", first + 2)
    xmp = _app(0xE1, b"http://ns.adobe.com/xap/1.0/\0<aux:SerialNumber>BODY4567890</aux:SerialNumber>")
    raw2 = raw[:second] + xmp + raw[second:]
    assert not G.photo_carries(raw) and G.photo_carries(raw2)

def test_galleries_checked_before_the_whole_scan_are_checked_again_once(env, monkeypatch):
    A, c, G, tmp, src, host = env
    sid, _d = online_gallery(A, c, G, tmp, monkeypatch)

    run(A, "UPDATE galleries SET meta_checked=1, meta_carries=0 WHERE session_id=?", (sid,))
    run(A, "DELETE FROM settings WHERE key=?", (G.META_RECHECK,))
    assert NOTE not in today(c)
    assert check(A, G) == 1 and state(A, sid) == (0, 1, 1)
    assert NOTE in today(c)
    run(A, "UPDATE galleries SET meta_carries=0 WHERE session_id=?", (sid,))
    monkeypatch.setattr(G, "build_carries", lambda gid, key: pytest.fail("checked a second time"))
    assert check(A, G) == 0 and state(A, sid) == (0, 0, 1)

