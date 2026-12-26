import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_grp_wedding_155 import DEV_A, DEV_B, E, GID, gal, pick, put, recorded, seal

def _host_files(d):
    return sorted(p.name for p in d.iterdir() if p.name.endswith(".las"))

def test_a_device_that_isnt_the_client_can_be_ignored(gal):
    A, c, G, d, key = gal
    put(d, key, f"picks-{DEV_A}.las", seal(key, [pick("a.jpg", 0, r=True), pick("b.jpg", 1, m=True)], dev=DEV_A))
    put(d, key, f"picks-{DEV_B}.las", seal(key, [pick("b.jpg", 1, v=True), pick("c.jpg", 2, v=True)], dev=DEV_B))
    c.post("/gallery/sync", environ_base=E)
    assert recorded(A) == ("a.jpg", "", "b.jpg, c.jpg")
    page = c.get("/c/1?s=1", environ_base=E).get_data(as_text=True)
    assert "Picks by device" in page and f"Device {DEV_B[:8]}" in page and "Ignore this device" in page
    before = _host_files(d)
    r = c.post("/session/1/gallery/devices", data={"device": DEV_B, "act": "ignore"}, environ_base=E)
    assert r.status_code == 302
    assert recorded(A) == ("a.jpg", "b.jpg", "")
    c.post("/gallery/sync", environ_base=E)
    assert len(_host_files(d)) == len(before) - 1
    assert recorded(A) == ("a.jpg", "b.jpg", "")
    c.post("/session/1/gallery/devices", data={"device": DEV_B, "act": "count"}, environ_base=E)
    assert recorded(A) == ("a.jpg", "", "b.jpg, c.jpg")

def test_a_bad_device_id_changes_nothing(gal):
    A, c, G, d, key = gal
    r = c.post("/session/1/gallery/devices", data={"device": "../../x"}, environ_base=E)
    assert r.status_code == 302 and G.ignored_devices(GID) == set()

def test_devices_that_disagree_are_flagged_never_decided(gal):

    A, c, G, d, key = gal
    put(d, key, f"picks-{DEV_A}.las", seal(key, [pick("a.jpg", 0, r=True), pick("b.jpg", 1, m=True)], dev=DEV_A))
    put(d, key, f"picks-{DEV_B}.las", seal(key, [pick("b.jpg", 1, v=True)], dev=DEV_B))
    c.post("/gallery/sync", environ_base=E)
    assert recorded(A)[2] == "b.jpg"
    from test_grp_wedding_155 import sql
    hist = [r_[0] for r_ in sql(A, "SELECT action FROM audit WHERE session_id=1 ORDER BY id")]
    assert any("Devices disagree on 1 photo" in h and "b.jpg" in h for h in hist)
    page = c.get("/c/1?s=1", environ_base=E).get_data(as_text=True)
    assert "Devices disagree on 1 photo" in page
    assert f"device {DEV_A[:8]} said suggested" in page and f"device {DEV_B[:8]} said don&#39;t show" in page

def test_ignoring_a_device_never_hides_its_no(gal):
    A, c, G, d, key = gal
    put(d, key, f"picks-{DEV_A}.las", seal(key, [pick("a.jpg", 0, m=True)], dev=DEV_A))
    put(d, key, f"picks-{DEV_B}.las", seal(key, [pick("a.jpg", 0, v=True), pick("c.jpg", 2, v=True)], dev=DEV_B))
    c.post("/gallery/sync", environ_base=E)
    c.post("/session/1/gallery/devices", data={"device": DEV_B, "act": "ignore"}, environ_base=E)
    page = c.get("/c/1?s=1", environ_base=E).get_data(as_text=True)
    assert "It said not to show: a.jpg, c.jpg" in page
    assert "Devices disagree on 1 photo" in page and "(ignored)" in page
    from test_grp_wedding_155 import sql
    hist = [r_[0] for r_ in sql(A, "SELECT action FROM audit WHERE session_id=1 ORDER BY id")]
    assert any("That device said not to show: a.jpg, c.jpg" in h for h in hist)

def test_a_picks_file_with_an_impossible_index_never_stops_another_devices_picks(gal):

    A, c, G, d, key = gal
    bad = dict(pick("", 0, r=True), i=float("inf"))
    put(d, key, f"picks-{DEV_B}.las", seal(key, [bad, dict(bad, i="x"), dict(bad, i=-3), dict(bad, i=None)], dev=DEV_B))
    c.post("/gallery/sync", environ_base=E)
    assert recorded(A)[0] == "photo 1"
    put(d, key, f"picks-{DEV_A}.las", seal(key, [pick("a.jpg", 4, r=True)], dev=DEV_A))
    c.post("/gallery/sync", environ_base=E)
    assert set(recorded(A)[0].split("\n")) == {"photo 1", "a.jpg"}
    page = c.get("/c/1?s=1", environ_base=E).get_data(as_text=True)
    assert f"Device {DEV_B[:8]}" in page and f"Device {DEV_A[:8]}" in page
    r = c.post("/session/1/gallery/devices", data={"device": DEV_B, "act": "ignore"}, environ_base=E)
    assert r.status_code == 302 and recorded(A) == ("a.jpg", "", "")

def test_picks_that_could_not_be_taken_in_are_tried_again(gal, monkeypatch):
    A, c, G, d, key = gal
    mod = A.app.config["gallery_module"]
    real = mod.merged_picks
    put(d, key, f"picks-{DEV_A}.las", seal(key, [pick("a.jpg", 0, r=True)], dev=DEV_A))

    def breaks(*a, **k):
        raise RuntimeError("no")
    monkeypatch.setitem(mod._g, "merged_picks", breaks)
    c.post("/gallery/sync", environ_base=E)
    assert recorded(A)[0] != "a.jpg" and "be checked right now" in c.get("/c/1?s=1", environ_base=E).get_data(as_text=True)
    monkeypatch.setitem(mod._g, "merged_picks", real)
    c.post("/gallery/sync", environ_base=E)
    assert recorded(A)[0] == "a.jpg"

