import io
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client
import helpers_arca as H

SECRETS = (b"BODY4567890", b"LENS0001", b"CAMSERIAL123", b"Pat Owner", b"SERIALINSIDE", b"a private comment",
           b"xmpmeta", b"GPSLatitude")
GPS_IFD = 0x8825
EXIF_IFD = 0x8769
SERIALS = (0xA430, 0xA431, 0xA435, 0x927C)

def camera_jpeg(progressive=False, size=(640, 480), trailer=True):

    from PIL import Image, ImageDraw
    im = Image.new("RGB", size, (90, 120, 200))
    ImageDraw.Draw(im).ellipse((100, 100, 400, 300), fill=(250, 200, 30))
    ex = Image.Exif()
    ex[0x010F], ex[0x0110], ex[0x0112] = "NIKON CORPORATION", "NIKON D7100", 6
    ex[0x013B], ex[0x8298], ex[0xC62F] = "Pat Photographer", "(c) Studio", "CAMSERIAL123"
    sub = ex.get_ifd(EXIF_IFD)
    sub[0x829A], sub[0x829D], sub[0x8827] = 1 / 250, 5.6, 400
    sub[0x9003], sub[0xA434] = "2026:11:30 14:05:00", "AF-S 50mm f/1.8G"
    sub[0xA431], sub[0xA435], sub[0xA430] = "BODY4567890", "LENS0001", "Pat Owner"
    sub[0x927C] = b"Nikon\0\x02\x10\0\0SERIALINSIDE" + b"\0" * 40
    gps = ex.get_ifd(GPS_IFD)
    gps[1], gps[2], gps[3], gps[4] = "N", (40.0, 26.0, 46.0), "W", (79.0, 58.0, 56.0)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=92, exif=ex.tobytes(), progressive=progressive, comment=b"a private comment")
    raw = b.getvalue()
    xmp = (b"http://ns.adobe.com/xap/1.0/\0<x:xmpmeta><exif:GPSLatitude>40,26.7N</exif:GPSLatitude>"
           b"<aux:SerialNumber>BODY4567890</aux:SerialNumber></x:xmpmeta>")
    raw = raw[:2] + b"\xff\xe1" + (len(xmp) + 2).to_bytes(2, "big") + xmp + raw[2:]
    if trailer:
        t = io.BytesIO()
        Image.new("RGB", (160, 120), (1, 2, 3)).save(t, "JPEG", exif=ex.tobytes())
        raw += t.getvalue()
    return raw

def exif_of(data):
    from PIL import Image
    ex = Image.open(io.BytesIO(data)).getexif()
    return ex, ex.get_ifd(EXIF_IFD)

def assert_trimmed(raw, out):
    import arca
    from PIL import Image
    ex, sub = exif_of(out)
    assert GPS_IFD not in ex and not ex.get_ifd(GPS_IFD)
    assert 0xC62F not in ex and not any(t in sub for t in SERIALS)
    for s in SECRETS:
        assert s not in out, s
    ex0, sub0 = exif_of(raw)
    for t in (0x010F, 0x0110, 0x0112, 0x013B, 0x8298):
        assert ex.get(t) == ex0.get(t), hex(t)
    for t in (0x829A, 0x829D, 0x8827, 0x9003, 0xA434):
        assert sub.get(t) == sub0.get(t), hex(t)
    assert arca._jpeg_split(out)[1] == arca._jpeg_split(raw)[1]
    a, b = Image.open(io.BytesIO(raw)), Image.open(io.BytesIO(out))
    assert a.size == b.size and a.tobytes() == b.tobytes()
    assert out.endswith(b"\xff\xd9") and out.count(b"\xff\xd8\xff") == 1

@pytest.mark.parametrize("progressive", [False, True])
def test_full_size_keeps_the_picture_and_the_camera_details_not_the_place_or_serials(progressive):
    import arca
    raw = camera_jpeg(progressive)
    ex0, sub0 = exif_of(raw)
    assert GPS_IFD in ex0 and sub0.get(0xA431) == "BODY4567890"
    out = arca.full_size_photo(raw)
    assert out != raw and len(out) < len(raw)
    assert_trimmed(raw, out)
    assert arca.delivery_photo(raw, full=True) == out
    assert arca.full_size_photo(out) == out

def test_full_size_without_anything_to_take_out_is_the_photo_itself():

    import arca
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (64, 48), (5, 6, 7)).save(b, "JPEG")
    raw = b.getvalue()
    assert arca.full_size_photo(raw) is raw
    b = io.BytesIO()
    ex = Image.Exif()
    ex[0x0110] = "NIKON D7100"
    Image.new("RGB", (64, 48), (5, 6, 7)).save(b, "JPEG", exif=ex.tobytes())
    raw = b.getvalue()
    out = arca.full_size_photo(raw)
    assert dict(exif_of(out)[0]) == {0x0110: "NIKON D7100"} and arca._jpeg_split(out)[1] == arca._jpeg_split(raw)[1]
    assert arca.full_size_photo(out) == out

def test_unreadable_exif_is_left_out_not_kept():
    import arca
    raw = camera_jpeg(trailer=False)
    i = raw.index(b"Exif\0\0") + 6
    broken = raw[:i] + b"XX" + raw[i + 2:]
    out = arca.full_size_photo(broken)
    ex, _sub = exif_of(out)
    assert len(ex) == 0 and b"Exif\0\0" not in out
    assert arca._jpeg_split(out)[1] == arca._jpeg_split(broken)[1]

def test_a_damaged_jpeg_is_refused_plainly():
    import arca
    raw = camera_jpeg(trailer=False)
    for bad in (b"", b"\xff\xd8", raw[:200], raw[:-2], b"PNG" + raw):
        with pytest.raises(ValueError):
            arca.full_size_photo(bad)

def test_delivery_size_keeps_no_metadata_at_all():
    import arca
    raw = camera_jpeg()
    out = arca.delivery_photo(raw)
    ex, sub = exif_of(out)
    assert len(ex) == 0 and len(sub) == 0
    for s in SECRETS + (b"Exif\0\0", b"NIKON", b"Pat Photographer"):
        assert s not in out, s

@pytest.fixture
def studio(tmp_path, monkeypatch):
    H.env_vars(tmp_path, monkeypatch)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    return A, c

@pytest.mark.parametrize("size", ["full", "delivery"])
def test_through_the_app(studio, tmp_path, monkeypatch, size):

    import arca
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    raw = camera_jpeg(size=(1200, 900))
    H.upload(c, sid, "DSC_0001.jpg", raw)
    r = H.make(c, sid, "drive", size=size)
    assert r.status_code == 302, r.get_data(as_text=True)
    (row,) = H.rows(A, sid)
    r = c.post(f"/session/{sid}/sealed-file/{row['set_id']}/download", data={"separate": "1", "part": "1"},
               environ_base=H.E)
    assert r.status_code == 200
    import hashlib
    assert hashlib.sha384(r.get_data()).hexdigest() == row["fingerprint"]
    (photo,) = arca.open_arca(r.get_data(), H.word(A, sid))[1]
    for s in SECRETS:
        assert s not in photo, s
    ex, sub = exif_of(photo)
    assert GPS_IFD not in ex and not any(t in sub for t in SERIALS)
    if size == "full":
        assert_trimmed(raw, photo)
    else:
        assert len(ex) == 0

def test_keep_photo_location_keeps_gps_and_still_takes_out_the_rest():
    import arca
    raw = camera_jpeg()
    out = arca.full_size_photo(raw, keep_gps=True)
    ex, sub = exif_of(out)
    ex0, _ = exif_of(raw)
    assert ex.get_ifd(GPS_IFD) == ex0.get_ifd(GPS_IFD) and ex.get_ifd(GPS_IFD)[1] == "N"
    assert 0xC62F not in ex and not any(t in sub for t in SERIALS)
    for s in SECRETS:
        if s != b"GPSLatitude":
            assert s not in out, s
    assert b"xmpmeta" not in out and b"GPSLatitude" not in out
    assert arca._jpeg_split(out)[1] == arca._jpeg_split(raw)[1]
    assert GPS_IFD not in exif_of(arca.full_size_photo(raw))[0]
    d = arca.delivery_photo(raw, keep_gps=True)
    assert len(exif_of(d)[0]) == 0 and b"Exif\0\0" not in d

@pytest.mark.parametrize("size,tick", [("full", False), ("full", True), ("delivery", True)])
def test_keep_photo_location_through_the_app(studio, size, tick):

    import arca
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    raw = camera_jpeg(size=(1200, 900))
    H.upload(c, sid, "DSC_0002.jpg", raw)
    page = c.get(f"/session/{sid}/sealed-file", environ_base=H.E).get_data(as_text=True)
    assert 'name="keep_gps" value="1">' in page and "Keep photo location (GPS)" in page
    assert "Anyone you share these photos with can see where they were taken." in page
    data = {"route": "drive", "size": size, "which": "all"}
    if tick:
        data["keep_gps"] = "1"
    r = c.post(f"/session/{sid}/sealed-file/make", data=data, environ_base=H.E)
    assert r.status_code == 302, r.get_data(as_text=True)
    (row,) = H.rows(A, sid)
    r = c.post(f"/session/{sid}/sealed-file/{row['set_id']}/download", data={"separate": "1", "part": "1"},
               environ_base=H.E)
    (photo,) = arca.open_arca(r.get_data(), H.word(A, sid))[1]
    ex, sub = exif_of(photo)
    assert not any(t in sub for t in SERIALS) and 0xC62F not in ex
    kept = size == "full" and tick
    assert (GPS_IFD in ex and bool(ex.get_ifd(GPS_IFD))) == kept
    notes = [n for a, n, _w in H.history(A, sid) if a.startswith("Sealed file saved")]
    assert notes == [("Full size, location kept" if kept else "Full size" if size == "full" else "Delivery size")]

def test_a_serial_number_in_the_main_directory_goes_too():

    import arca
    from PIL import Image
    ex = Image.Exif()
    ex[0x010F], ex[0xA431], ex[0xA435], ex[0x927C] = "Nikon", "SERIAL-123456", "LENS-777", b"MAKER-NOTE-9"
    sub = ex.get_ifd(EXIF_IFD)
    sub[0xC62F] = "CAMSERIAL-ODD"
    b = io.BytesIO()
    Image.new("RGB", (64, 48), (1, 2, 3)).save(b, "JPEG", exif=ex.tobytes())
    out = arca.full_size_photo(b.getvalue())
    for s in (b"SERIAL-123456", b"LENS-777", b"MAKER-NOTE-9", b"CAMSERIAL-ODD"):
        assert s not in out, s
    assert exif_of(out)[0].get(0x010F) == "Nikon"

