import io
import os
import sys
import zipfile
from urllib.parse import unquote

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, run
from journey_walker import parse
from test_305_journeys import quoted
from test_download_gallery import env, manifest, opened, reassemble

def adobe_rgb_with_gps(path):

    from PIL import Image, ImageCms
    im = Image.new("RGB", (640, 480), (40, 160, 90))
    prof = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()
    ex = Image.Exif()
    ex[0x010F], ex[0xA431] = "Nikon", "SERIAL-123456"
    ex[0x8825] = {1: "N", 2: (40.0, 1.0, 2.0)}
    im.save(path, "JPEG", quality=100, exif=ex.tobytes(), icc_profile=prof)
    return path.read_bytes()

def delivered(G, out, key, gid):
    m = manifest(G, gid, key)
    it = m["items"][0]
    full = opened(G, key, (out / it["o"]).read_bytes(), it["o"])
    zf = zipfile.ZipFile(io.BytesIO(reassemble(G, out, key, m["zips"][0])))
    return full, zf.read(it["on"]), it

def test_311a_the_usual_delivery_is_still_saved_again(env):
    A, c, G, tmp, src, host = env
    d = tmp / "adobe"
    d.mkdir()
    orig = adobe_rgb_with_gps(d / "final.jpg")
    key = G.new_key()
    out, n, _ = G.build("gal_usual", d, key, download=True, brand=dict(client="The Sample Family", studio="Studio"))
    full, in_zip, _it = delivered(G, out, key, "gal_usual")
    assert full != orig and in_zip == full
    for leak in (b"SERIAL-123456", b"Nikon"):
        assert leak not in full

def test_311a_originals_on_deliver_the_picture_byte_for_byte_without_location_or_serials(env):

    A, c, G, tmp, src, host = env
    d = tmp / "adobe"
    d.mkdir()
    orig = adobe_rgb_with_gps(d / "final.jpg")
    from PIL import Image
    Image.new("RGB", (300, 200), "red").save(d / "logo.png", "PNG")
    key = G.new_key()
    out, n, _ = G.build("gal_orig", d, key, download=True, originals=True, brand=dict(client="The Sample Family"))
    assert n == 2
    m = manifest(G, "gal_orig", key)
    by_name = {it["n"]: it for it in m["items"]}
    it = by_name["final.jpg"]
    full = opened(G, key, (out / it["o"]).read_bytes(), it["o"])
    import arca
    from PIL import Image as _I
    assert full == arca.full_size_photo(orig) and it["os"] == len(full) and (it["ow"], it["oh"]) == (640, 480)
    assert arca._jpeg_split(full)[1] == arca._jpeg_split(orig)[1]
    ex = _I.open(io.BytesIO(full)).getexif()
    assert ex.get(0x010F) == "Nikon" and 0x8825 not in ex and b"SERIAL-123456" not in full
    assert _I.open(io.BytesIO(full)).info.get("icc_profile") == _I.open(io.BytesIO(orig)).info.get("icc_profile")
    zf = zipfile.ZipFile(io.BytesIO(reassemble(G, out, key, m["zips"][0])))
    assert zf.read(it["on"]) == full
    out3, _n, _ = G.build("gal_gps", d, key, download=True, originals=True, keep_gps=True,
                          brand=dict(client="The Sample Family"))
    it3 = {i_["n"]: i_ for i_ in manifest(G, "gal_gps", key)["items"]}["final.jpg"]
    full3 = opened(G, key, (out3 / it3["o"]).read_bytes(), it3["o"])
    ex3 = _I.open(io.BytesIO(full3)).getexif()
    assert ex3.get_ifd(0x8825).get(1) == "N" and b"SERIAL-123456" not in full3
    png = by_name["logo.png"]
    assert png["on"] == "logo.jpg" and opened(G, key, (out / png["o"]).read_bytes(), png["o"])[:3] == b"\xff\xd8\xff"

    out2, _n, _ = G.build("gal_proof", d, key, originals=True, brand=dict(client="The Sample Family"))
    assert "dl" not in manifest(G, "gal_proof", key)

def test_311a_the_switch_is_off_until_turned_on_and_says_what_goes_along(env):
    A, c, G, tmp, src, host = env
    p = c.get("/settings?tab=branding", environ_base=E).get_data(as_text=True)
    sw = next(n for n in parse(p).iter() if n.get("id") == "f-originals")
    assert sw.get("name") == "originals" and not sw.has("checked")
    t = parse(p).words()
    for w in ("Deliver my own JPEG files, exactly as I exported them", "Serial numbers",
              "your camera, lens, exposure and date", "Adobe RGB stays Adobe RGB", "Keep photo location (GPS)",
              "Anyone you share these photos with can see where they were taken."):
        assert w in t, w
    gps = next(n for n in parse(p).iter() if n.get("id") == "f-originals_gps")
    assert gps.get("name") == "originals_gps" and not gps.has("checked")
    c.post("/settings?tab=branding", data={"originals_posted": "1", "originals": "1", "form_id": "originals"}, environ_base=E)
    assert one(A, "SELECT value FROM settings WHERE key='deliver_originals'")[0] == "1"
    c.post("/settings?tab=branding", data={"credit_posted": "1", "credit": "1", "form_id": "credit"}, environ_base=E)
    assert one(A, "SELECT value FROM settings WHERE key='deliver_originals'")[0] == "1"
    c.post("/settings?tab=branding", data={"originals_posted": "1", "form_id": "originals"}, environ_base=E)
    assert one(A, "SELECT value FROM settings WHERE key='deliver_originals'")[0] == ""
    c.post("/settings?tab=branding", data={"originals_posted": "1", "originals": "1", "originals_gps": "1",
                                            "form_id": "originals"}, environ_base=E)
    assert one(A, "SELECT value FROM settings WHERE key='deliver_originals_gps'")[0] == "1"
    c.post("/settings?tab=branding", data={"originals_posted": "1", "originals": "1", "form_id": "originals"}, environ_base=E)
    assert one(A, "SELECT value FROM settings WHERE key='deliver_originals_gps'")[0] == ""

def test_311a_a_download_gallery_built_in_the_app_follows_the_switch(env):
    A, c, G, tmp, src, host = env
    from test_download_gallery import build, session
    d = G.PHOTOS_ROOT / "export" / "adobe"
    d.mkdir(parents=True)
    orig = adobe_rgb_with_gps(d / "final.jpg")
    c.post("/settings?tab=branding", data={"originals_posted": "1", "originals": "1", "form_id": "originals"}, environ_base=E)
    sid = session(A, "realestate")
    build(c, sid, d)
    g = one(A, "SELECT g.key, g.ekey, s.gallery_id FROM galleries g JOIN sessions s ON s.id=g.session_id WHERE g.session_id=?", (sid,))
    key, gid = g[1] or g[0], g[2]
    m = manifest(G, gid, key)
    it = m["items"][0]
    import arca
    got = opened(G, key, (G.OUT_ROOT / gid / it["o"]).read_bytes(), it["o"])
    assert m["dl"] == 1 and got == arca.full_size_photo(orig) and arca._jpeg_split(got)[1] == arca._jpeg_split(orig)[1]
    assert b"SERIAL-123456" not in got

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def reminder(A, sid):
    r_ = run(A, lambda: A.payment_reminder(A.q("SELECT * FROM sessions WHERE id=?", (sid,), one=True), kind="balance"))
    return unquote(r_["mailto"])

def test_311b_the_balance_reminder_names_payments_since_the_invoice_was_issued(studio):
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=day(14), delivery_method="usb")
    quoted(A, c, sid)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    c.post(f"/session/{sid}/invoice/issue", data={"sample_ok": "1"}, environ_base=E)
    c.post(f"/session/{sid}/invoice/deposit-sent", data={}, environ_base=E)
    num = one(A, "SELECT number FROM doc_numbers WHERE session_id=? AND kind='INV'", (sid,))[0]
    assert "Since invoice" not in reminder(A, sid)
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "deposit", "amount": "100", "method": "check",
                                         "received": day(0), "once": "d1"}, environ_base=E)
    body = reminder(A, sid)
    when = run(A, lambda: A.long_date(day(0)))
    assert f"Since invoice {num} was issued, I have received $100.00 (check, {when}). Thank you." in body, body
    assert "the $200.00 balance" in body

    inv = parse(c.get(f"/session/{sid}/invoice", environ_base=E).get_data(as_text=True)).words()
    assert "Payments None yet" in inv

def booked(A, c):
    sid = new_session(A, "family", "inquiry", shoot_date=day(14), delivery_method="usb")
    quoted(A, c, sid)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    return sid

def pay(c, sid, amount, method, when, once):
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "deposit", "amount": str(amount), "method": method,
                                         "received": when, "once": once}, environ_base=E)

@pytest.mark.parametrize("deposit_on", [0, -3])
def test_311b_a_payment_already_on_the_issued_invoice_is_never_named_again(studio, deposit_on):
    A, c = studio
    sid = booked(A, c)
    pay(c, sid, 100, "cash", day(deposit_on), "dep")
    c.post(f"/session/{sid}/invoice/issue", data={"sample_ok": "1"}, environ_base=E)
    num = one(A, "SELECT number FROM doc_numbers WHERE session_id=? AND kind='INV'", (sid,))[0]
    inv = parse(c.get(f"/session/{sid}/invoice", environ_base=E).get_data(as_text=True)).words()
    assert "$100.00" in inv and "Payments None yet" not in inv
    assert "Since invoice" not in reminder(A, sid)
    pay(c, sid, 75, "check", day(0), "chk")
    body = reminder(A, sid)
    when = run(A, lambda: A.long_date(day(0)))
    assert f"Since invoice {num} was issued, I have received $75.00 (check, {when}). Thank you." in body, body
    assert "$100.00 (cash" not in body

