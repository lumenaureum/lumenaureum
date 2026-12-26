import html

import pytest

from test_download_gallery import E, _calm_day, env, join, row, session, upload
from test_photos_b2 import jpeg

OLD = "This gallery was built before {} changed. Build it again first."

def run(A, sql, args=()):
    con = A.connect()
    con.execute(sql, args)
    con.commit()
    con.close()

def page(c, url="/c/1?s=1"):
    r = c.get(url, environ_base=E, follow_redirects=True)
    assert r.status_code == 200, url
    return html.unescape(r.get_data(as_text=True))

def block(c, sid=1):
    return page(c, f"/c/1?s={sid}").split('id="gallery"', 1)[1].split("</section>", 1)[0]

def build(c, sid=1, **data):
    r = c.post(f"/session/{sid}/gallery/build", data=dict({"from": "finals"}, **data), environ_base=E)
    join("gallery", sid)
    return html.unescape(r.get_data(as_text=True)) if r.status_code == 200 else ""

def later(A, name, minutes):

    run(A, f"UPDATE photo_files SET done_at=datetime(done_at, '+{minutes} minutes') WHERE name=?", (name,))

@pytest.fixture
def five(env):

    A, c, G, tmp, src, host = env
    sid = session(A, "family", delivery_method="link", retouch_picks="IMG_1.jpg: warmer\nIMG_2.jpg: crop\nIMG_3.jpg")
    assert sid == 1
    run(A, "INSERT INTO tasks (id, session_id, stage, title, sort) VALUES (9101, 1, 'shot', 'Send retouched photos', 1)")
    for i in range(1, 5):
        upload(c, 1, f"IMG_{i}.jpg", jpeg((20 * i, 5, 5)), "export")
    upload(c, 1, "IMG_1-Edit.jpg", jpeg((250, 250, 250)), "version")
    return A, c, G

def rest_arrive(A, c):
    for i, n in enumerate(("IMG_2-Edit.jpg", "IMG_3-Edit.jpg")):
        upload(c, 1, n, jpeg((250, 250, 100 + i)), "version")
        later(A, n, 5)

def test_building_with_retouches_open_asks_once_and_names_them(five):
    A, c, G = five
    asked = build(c)
    assert "2 of 3 photos aren't retouched yet" in asked and "Still to retouch: IMG_2.jpg, IMG_3.jpg. " in asked
    assert "Built now, your client gets them as uploaded before." in asked and "Build it anyway" in asked and 'name="from" value="finals"' in asked
    assert not row(A, "SELECT built_at FROM galleries WHERE session_id=1 AND built_at IS NOT NULL")
    assert build(c, as_is="1") == "" and row(A, "SELECT n_files FROM galleries WHERE session_id=1")[0] == 4

def test_nothing_is_asked_when_every_photo_is_there(five):
    A, c, G = five
    rest_arrive(A, c)
    assert build(c) == ""
    c.post("/session/1/gallery/upload", environ_base=E)
    join("gal-up", 1)
    assert row(A, "SELECT upload_state FROM galleries WHERE session_id=1")[0] == "up"
    assert row(A, "SELECT done FROM tasks WHERE id=9101")[0]
    assert "changed" not in block(c)
    assert G.online_is_current(row(A, "SELECT gallery_id FROM sessions WHERE id=1")[0])
    c.post("/session/1/gallery/upload", environ_base=E)
    assert "Nothing was uploaded" not in page(c)

def test_an_old_build_goes_online_only_on_purpose(five):
    A, c, G = five
    build(c, as_is="1")
    rest_arrive(A, c)
    b = block(c)
    assert OLD.format("2 photos") in b and "Build it again</button>" in b and "Upload it as it was</button>" in b
    assert 'ui-btn-primary">Build it again<' in b and 'ui-btn-primary">Upload' not in b
    r = c.post("/session/1/gallery/upload", environ_base=E, follow_redirects=True)
    assert OLD.format("2 photos") + " Nothing was uploaded." in html.unescape(r.get_data(as_text=True))
    assert not row(A, "SELECT upload_state FROM galleries WHERE session_id=1")[0]
    assert OLD.format("2 photos") in page(c, "/galleries")
    c.post("/session/1/gallery/upload", data={"as_is": "1"}, environ_base=E)
    join("gal-up", 1)
    assert row(A, "SELECT upload_state FROM galleries WHERE session_id=1")[0] == "up"
    assert not row(A, "SELECT done FROM tasks WHERE id=9101")[0]

def test_build_it_again_then_upload_gives_the_client_the_retouched_ones(five):
    A, c, G = five
    build(c, as_is="1")
    rest_arrive(A, c)
    assert build(c) == ""
    b = block(c)
    assert "Build it again first" not in b and "Upload</button>" in b
    c.post("/session/1/gallery/upload", environ_base=E)
    join("gal-up", 1)
    assert row(A, "SELECT done FROM tasks WHERE id=9101")[0]

def test_send_retouched_photos_is_not_done_by_hand_while_the_gallery_online_lacks_them(five):
    A, c, G = five
    build(c, as_is="1")
    c.post("/session/1/gallery/upload", environ_base=E)
    join("gal-up", 1)
    rest_arrive(A, c)
    r = c.post("/task/9101", data={"set": "1", "back": "/c/1?s=1"}, environ_base=E, follow_redirects=True)
    assert "The gallery online doesn't hold the retouched photos yet." in html.unescape(r.get_data(as_text=True))
    assert not row(A, "SELECT done FROM tasks WHERE id=9101")[0]
    b = block(c)
    assert "2 new photos since the gallery was made" in b and "Add to the gallery</button>" in b and "Build it again first" not in b

def test_a_drive_delivery_is_marked_by_hand_as_before(five):
    A, c, G = five
    run(A, "UPDATE sessions SET delivery_method='usb' WHERE id=1")
    rest_arrive(A, c)
    c.post("/task/9101", data={"set": "1", "back": "/c/1?s=1"}, environ_base=E)
    assert row(A, "SELECT done FROM tasks WHERE id=9101")[0]

def test_proofs_go_the_same_way(env):
    A, c, G, tmp, src, host = env
    session(A, "family", delivery_method="link")
    for i in range(1, 4):
        upload(c, 1, f"IMG_{i}.jpg", jpeg((20 * i, 5, 5)), "export")
    assert build(c, **{"from": "uploads"}) == ""
    upload(c, 1, "IMG_4.jpg", jpeg((99, 5, 5)), "export")
    later(A, "IMG_4.jpg", 5)
    r = c.post("/session/1/gallery/upload", environ_base=E, follow_redirects=True)
    assert OLD.format("1 photo") in html.unescape(r.get_data(as_text=True)) and not row(A, "SELECT upload_state FROM galleries WHERE session_id=1")[0]

