import io
import os
import random
import re
import socket
import ssl
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client
import helpers_arca as H
from test_auth import E, claim, finish_setup, restart
from test_arca_full_size_metadata import camera_jpeg, exif_of

EMAIL_RULE = "Don't use your email address in your password."
STUDIO_RULE = "Don't use your studio's name in your password."

def _set_up(tmp_path, monkeypatch):

    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = A.app.test_client()
    _secret, _codes, master = claim(c, A)
    finish_setup(A)
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('studio_name', 'Golden Harbor')")
    con.commit()
    con.close()
    return A, master

@pytest.fixture
def owner(tmp_path, monkeypatch):

    _A, master = _set_up(tmp_path, monkeypatch)
    A, c = restart()
    return A, c, master

@pytest.fixture(params=["unlocked", "locked"])
def visitor(request, tmp_path, monkeypatch):

    A, master = _set_up(tmp_path, monkeypatch)
    if request.param == "locked":
        A, _c = restart()
    import datakey
    assert datakey.is_unlocked() == (request.param == "unlocked")
    return A, A.app.test_client(), master

def _page(r):
    import html
    return html.unescape(r.get_data(as_text=True))

def _post(c, **kw):
    return c.post("/unlock/master", data=kw, environ_base=E)

def test_m5_a_visitor_never_learns_the_password_rules_and_every_try_counts(visitor):
    A, c, master = visitor
    import datakey
    import netsec
    was_unlocked = datakey.is_unlocked()
    guess = "owner of the long dark night"
    r = _post(c, secret=master, password=guess, password2=guess, code="WRONG-CODE-0000")
    p = _page(r)
    assert EMAIL_RULE not in p and "That recovery code is wrong" in p
    r = _post(c, secret="AGE-SECRET-KEY-1" + "Q" * 58, password=guess, password2=guess, code=netsec.recovery_code())
    assert EMAIL_RULE not in _page(r)
    for _ in range(3):
        _post(c, secret=master, password=guess, password2=guess, code="WRONG-CODE-0000")
    r = _post(c, secret=master, password="a fine new long password", password2="a fine new long password",
              code=netsec.recovery_code())
    assert "Too many tries" in _page(r)
    assert datakey.is_unlocked() == was_unlocked and netsec.recovery_ok(netsec.recovery_code())
    th = A.app.config["auth_throttle"]
    assert sum(1 for _t, _ip, what in th.log if what in ("recovery code", "master key")) == 5

def test_m5_the_rules_hold_after_the_code_and_key_also_while_locked(owner):
    A, c, master = owner
    import datakey
    import netsec
    code = netsec.recovery_code()
    for pw, rule in (("owner of the long dark night", EMAIL_RULE), ("golden harbor in the evening", STUDIO_RULE)):
        r = _post(c, secret=master, password=pw, password2=pw, code=code)
        assert rule in _page(r), pw
        assert not datakey.is_unlocked() and netsec.recovery_ok(code)
    r = _post(c, secret=master, password="a fine new long password", password2="a different long password", code=code)
    assert "don't match" in _page(r) and not datakey.is_unlocked()
    r = _post(c, secret=master, password="a fine new long password", password2="a fine new long password", code=code)
    assert datakey.is_unlocked() and not netsec.recovery_ok(code)
    assert datakey.unwrap_password("a fine new long password")

def _segment(marker, payload):
    return b"\xff" + bytes([marker]) + (len(payload) + 2).to_bytes(2, "big") + payload

def _boundaries(raw):

    first = raw.index(b"\xff\xda")
    return [m.start() for m in re.finditer(rb"\xff[\xc4\xda\xdb\xdd\xd9]", raw) if m.start() > first]

def _plain_progressive():
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (320, 240), (30, 90, 160))
    ImageDraw.Draw(im).rectangle((40, 40, 200, 180), fill=(240, 200, 40))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=90, progressive=True)
    return b.getvalue()

XMP = (b"http://ns.adobe.com/xap/1.0/\0<x:xmpmeta><exif:GPSLatitude>40,26.7N</exif:GPSLatitude>"
       b"<aux:SerialNumber>BODY4567890</aux:SerialNumber></x:xmpmeta>")

def test_m6_xmp_and_comment_between_scans_go_and_the_picture_stays_bit_for_bit():

    import arca
    from PIL import Image
    clean = _plain_progressive()
    spots = _boundaries(clean)
    assert len(spots) >= 4
    at = spots[len(spots) // 2]
    raw = clean[:at] + _segment(0xE1, XMP) + _segment(0xFE, b"a private comment") + clean[at:]
    out = arca.full_size_photo(raw)
    for leak in (b"xmpmeta", b"GPSLatitude", b"BODY4567890", b"a private comment"):
        assert leak not in out, leak
    assert out == arca.full_size_photo(clean) == clean
    assert Image.open(io.BytesIO(out)).tobytes() == Image.open(io.BytesIO(raw)).tobytes()

@pytest.mark.parametrize("seed", range(40))
def test_m6_metadata_anywhere_goes(seed):

    import arca
    from PIL import Image
    rnd = random.Random(seed)
    progressive = seed % 4 != 0
    clean = camera_jpeg(progressive=progressive, size=(200 + 8 * seed, 150), trailer=False) if seed % 2 else None
    if clean is None:
        b = io.BytesIO()
        Image.new("RGB", (120 + 4 * seed, 90), (seed * 5 % 256, 80, 200)).save(b, "JPEG", progressive=progressive)
        clean = b.getvalue()
    expect = arca.full_size_photo(clean)
    raw, n_put = clean, 0
    for k in range(rnd.randint(1, 6)):
        token = b"SECRET-%d-%d" % (seed, k)
        marker = rnd.choice(list(range(0xE0, 0xF0)) + [0xFE])
        prefix = rnd.choice([b"", b"JFIF\0", b"ICC_PROFILE\0", b"Adobe", b"Exif\0\0", b"http://ns.adobe.com/xap/1.0/\0",
                             b"Photoshop 3.0\0"])
        payload = prefix + token + bytes(rnd.randrange(255) for _ in range(rnd.randint(0, 40)))
        first = raw.index(b"\xff\xda")
        at = rnd.choice(_boundaries(raw) + [first])
        if at == first and marker == 0xE2 and prefix == b"ICC_PROFILE\0":
            marker = 0xE3
        raw = raw[:at] + _segment(marker, payload) + raw[at:]
        n_put += 1
    assert n_put and raw != clean
    out = arca.full_size_photo(raw)
    for k in range(6):
        assert b"SECRET-%d-%d" % (seed, k) not in out
    assert arca._jpeg_split(out)[1] == arca._jpeg_split(clean)[1]
    assert out == expect
    assert Image.open(io.BytesIO(out)).tobytes() == Image.open(io.BytesIO(clean)).tobytes()

@pytest.mark.parametrize("marker", [0xF5, 0xC8, 0xDE, 0xC0])
def test_m6_an_unknown_marker_between_scans_is_refused_not_passed_on(marker):
    import arca
    clean = _plain_progressive()
    at = _boundaries(clean)[1]
    raw = clean[:at] + _segment(marker, b"UNKNOWN-STUFF") + clean[at:]
    with pytest.raises(ValueError):
        arca.full_size_photo(raw)

def test_m6_the_own_jpeg_gallery_delivery_uses_the_same_cleaner(tmp_path, monkeypatch):

    monkeypatch.setenv("CRM_GALLERY_ROOT", str(tmp_path / "galleries"))
    fresh_modules()
    from plugins import gallery as G
    clean = camera_jpeg(progressive=True, size=(640, 480), trailer=False)
    at = _boundaries(clean)[2]
    raw = clean[:at] + _segment(0xE1, XMP) + _segment(0xFE, b"a private comment") + clean[at:]
    d = tmp_path / "src"
    d.mkdir()
    (d / "final.jpg").write_bytes(raw)
    key = G.new_key()
    out, n, _ = G.build("gal_m6", d, key, download=True, originals=True, brand=dict(client="The Sample Family"))
    from test_311_fixes import delivered
    full, in_zip, _it = delivered(G, out, key, "gal_m6")
    import arca
    assert full == in_zip == arca.full_size_photo(clean)
    for leak in (b"xmpmeta", b"GPSLatitude", b"a private comment", b"BODY4567890"):
        assert leak not in full, leak

def _exif_with_ifd1(ex, thumb):

    import struct
    b = bytearray(ex.tobytes()[6:])
    e = "<" if b[:2] == b"II" else ">"
    off0 = struct.unpack_from(e + "I", b, 4)[0]
    n = struct.unpack_from(e + "H", b, off0)[0]
    ifd1 = len(b)
    struct.pack_into(e + "I", b, off0 + 2 + 12 * n, ifd1)
    data = ifd1 + 2 + 24 + 4
    b += struct.pack(e + "H", 2) + struct.pack(e + "HHII", 0x0201, 4, 1, data) \
        + struct.pack(e + "HHII", 0x0202, 4, 1, len(thumb)) + struct.pack(e + "I", 0) + thumb
    return b"Exif\0\0" + bytes(b)

def _l2_photo():

    from PIL import Image
    t = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 10, 10)).save(t, "JPEG", comment=b"THUMB-UNCROPPED")
    ex = Image.Exif()
    ex[0x010F], ex[0x0110], ex[0x0112] = "NIKON CORPORATION", "NIKON D7100", 6
    ex[0x013B], ex[0x8298] = "Pat Photographer", "(c) Studio"
    ex[0x010E], ex[0x013C], ex[0x0131] = "DESC-Smith house, 12 Elm St", "HOST-pats-laptop", "SOFT-private build"
    ex[0x9C9D] = "XPAUTHOR-Pat".encode("utf-16-le")
    sub = ex.get_ifd(0x8769)
    sub[0x829A], sub[0x829D], sub[0x9003] = 1 / 250, 5.6, "2026:11:30 14:05:00"
    sub[0x9286] = b"ASCII\0\0\0USERCOMMENT-call Pat"
    sub[0xA420] = "UNIQUEID-0011223344"
    payload = _exif_with_ifd1(ex, t.getvalue())
    b = io.BytesIO()
    Image.new("RGB", (320, 240), (10, 120, 60)).save(b, "JPEG", exif=payload)
    raw = b.getvalue()
    assert b"THUMB-UNCROPPED" in raw and b"USERCOMMENT" in raw
    return raw

LEAKS = (b"THUMB-UNCROPPED", b"DESC-Smith", b"HOST-pats", b"SOFT-private", b"USERCOMMENT", b"UNIQUEID",
         "XPAUTHOR".encode("utf-16-le"))

@pytest.mark.parametrize("keep_gps", [False, True])
def test_l2_thumbnail_and_free_text_go_even_with_nothing_on_the_drop_list(keep_gps):
    import arca
    from PIL import Image
    from PIL.ExifTags import IFD
    raw = _l2_photo()
    out = arca.full_size_photo(raw, keep_gps)
    for leak in LEAKS:
        assert leak not in out, leak
    ex, sub = exif_of(out)
    assert not ex.get_ifd(IFD.IFD1)
    assert (ex.get(0x010F), ex.get(0x0110), ex.get(0x0112), ex.get(0x013B), ex.get(0x8298)) == (
        "NIKON CORPORATION", "NIKON D7100", 6, "Pat Photographer", "(c) Studio")
    assert sub.get(0x829D) == 5.6 and sub.get(0x9003) == "2026:11:30 14:05:00"
    assert set(ex) <= arca.EXIF_KEEP and set(sub) <= arca.EXIF_KEEP_SUB
    assert arca._jpeg_split(out)[1] == arca._jpeg_split(raw)[1]
    assert Image.open(io.BytesIO(out)).tobytes() == Image.open(io.BytesIO(raw)).tobytes()

def test_l2_the_rule_written_down():

    import arca
    for t in arca.EXIF_DROP + arca.EXIF_DROP_SUB:
        assert t not in arca.EXIF_KEEP and t not in arca.EXIF_KEEP_SUB, hex(t)
    for t in (0x010E, 0x013C, 0x0131, 0x9C9B, 0x9C9C, 0x9C9D, 0x9C9E, 0x9C9F, 0x9286, 0xA420, 0xA005):
        assert t not in arca.EXIF_KEEP and t not in arca.EXIF_KEEP_SUB, hex(t)
    for t in (0x013B, 0x8298, 0x0112, 0x010F, 0x0110):
        assert t in arca.EXIF_KEEP, hex(t)
    assert arca.GPS_IFD not in arca.EXIF_KEEP

@pytest.fixture
def studio(tmp_path, monkeypatch):
    H.env_vars(tmp_path, monkeypatch)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    return A, c

def _settings(c):
    import html
    return html.unescape(c.get("/settings?tab=system", environ_base=H.E).get_data(as_text=True))

def _turn_on(c):
    return c.post("/settings?tab=system", data={"tlspq_posted": "1", "tls_require_pq": "1", "form_id": "tlspq"},
                  environ_base=H.E)

REFUSED = ("Your current browser does not use post-quantum connections, so it would be refused. Switch to a browser "
           "that does, then turn this on.")

def test_l6_not_turned_on_from_a_browser_that_would_be_refused(studio, monkeypatch):
    A, c = studio
    import gunicorn_tls
    monkeypatch.setattr(gunicorn_tls, "groups_supported", lambda: True)
    monkeypatch.setattr(gunicorn_tls, "connection_group", lambda environ: "secp384r1")
    _turn_on(c)
    assert gunicorn_tls.require_pq() is False and not gunicorn_tls.flag_path().exists()
    assert REFUSED in _settings(c)

def test_l6_not_turned_on_when_the_connection_cant_be_told(studio, monkeypatch):
    A, c = studio
    import gunicorn_tls
    monkeypatch.setattr(gunicorn_tls, "groups_supported", lambda: True)
    _turn_on(c)
    assert gunicorn_tls.require_pq() is False
    assert "can't tell whether your current connection uses post-quantum key exchange" in _settings(c)

def test_l6_turned_on_from_a_post_quantum_connection_and_off_from_any(studio, monkeypatch):
    A, c = studio
    import gunicorn_tls
    monkeypatch.setattr(gunicorn_tls, "groups_supported", lambda: True)
    monkeypatch.setattr(gunicorn_tls, "connection_group", lambda environ: "X25519MLKEM768")
    _turn_on(c)
    assert gunicorn_tls.require_pq() is True
    monkeypatch.setattr(gunicorn_tls, "connection_group", lambda environ: None)
    c.post("/settings?tab=system", data={"tlspq_posted": "1", "form_id": "tlspq"}, environ_base=H.E)
    assert gunicorn_tls.require_pq() is False

def _psk_contexts():
    s = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    cl = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    cl.check_hostname, cl.verify_mode = False, ssl.CERT_NONE
    s.set_psk_server_callback(lambda identity: b"k" * 32, "t")
    cl.set_psk_client_callback(lambda hint: ("t", b"k" * 32))
    return s, cl

def _real_group(client_groups):

    import gunicorn_tls as T
    s, cl = _psk_contexts()
    T.harden(s, False)
    cl.minimum_version = ssl.TLSVersion.TLSv1_3
    assert T.set_groups(cl, client_groups)
    a, b = socket.socketpair()
    got = {}

    def serve():
        with s.wrap_socket(a, server_side=True) as t:
            got["group"] = T.connection_group({"gunicorn.socket": t})
            t.sendall(b"x")
    th = threading.Thread(target=serve)
    th.start()
    with cl.wrap_socket(b) as t:
        t.recv(1)
    th.join(10)
    return got["group"]

def _needs_pq_python():
    if ssl.OPENSSL_VERSION_INFO < (3, 5) or not hasattr(ssl.SSLContext, "set_psk_server_callback"):
        pytest.skip("needs a Python with OpenSSL 3.5 or later linked as the image's is")
    fresh_modules()
    import gunicorn_tls as T
    if not T.layout_ok():
        pytest.skip("this Python's ssl module carries its own OpenSSL (the image's does not)")
    return T

def test_l6_the_group_of_a_real_connection_is_read():
    T = _needs_pq_python()
    assert _real_group("X25519MLKEM768") == "X25519MLKEM768"
    assert _real_group("secp384r1") == "secp384r1"
    assert T.connection_is_pq({"gunicorn.socket": socket.socket()}) is None
    assert T.connection_is_pq({}) is None

def test_l7_the_self_test_passes_on_the_images_python():
    T = _needs_pq_python()
    assert T._self_test() is True and T.groups_supported() is True

def _layout_fails(monkeypatch, child):
    fresh_modules()
    import gunicorn_tls as T
    monkeypatch.setattr(T, "_SELF_TEST", child)
    monkeypatch.setattr(T, "_LAYOUT", [])
    return T

@pytest.mark.parametrize("child", ["import os; os.abort()", "print('no')", "import time; time.sleep(60)"])
def test_l7_a_failed_or_crashing_self_test_means_no_reading_by_offset(monkeypatch, capsys, child):
    if "sleep" in child:
        import subprocess
        real = subprocess.run
        monkeypatch.setattr(subprocess, "run", lambda *a, **kw: real(*a, **{**kw, "timeout": 1}))
    if not hasattr(ssl.SSLContext, "set_psk_server_callback"):
        pytest.skip("the handshake here needs Python 3.13's TLS 1.3 PSK")
    T = _layout_fails(monkeypatch, child)
    monkeypatch.setattr(T, "_libssl", lambda: object())
    monkeypatch.setattr(T.ssl, "OPENSSL_VERSION_INFO", (3, 5, 0, 0, 0))

    def never(*_a):
        raise AssertionError("read by offset without a confirmed self-test")
    monkeypatch.setattr(T, "_ctx_ptr", never)
    monkeypatch.setattr(T, "_ssl_ptr", never)
    if sys.implementation.name != "cpython" or not sys.platform.startswith("linux"):
        pytest.skip("the offset reading is only ever tried by CPython on Linux")
    assert T.layout_ok() is False
    assert T.groups_supported() is False
    ctx = T.harden(ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER), True)
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3
    s, cl = _psk_contexts()
    a, b = socket.socketpair()
    got = {}

    def serve():
        try:
            with s.wrap_socket(a, server_side=True) as t:
                got["group"] = T.connection_group({"gunicorn.socket": t})
                t.sendall(b"x")
        except ssl.SSLError as e:
            got["error"] = e
    th = threading.Thread(target=serve)
    th.start()
    with cl.wrap_socket(b) as t:
        t.recv(1)
    th.join(10)
    assert "error" not in got
    if not hasattr(ssl.SSLSocket, "group"):
        assert got.get("group") is None
    assert "self-test" in capsys.readouterr().err

def test_l7_settings_says_it_cant_be_enforced(studio, monkeypatch):
    A, c = studio
    import gunicorn_tls
    monkeypatch.setattr(gunicorn_tls, "groups_supported", lambda: False)
    assert "This can't be enforced here" in _settings(c)
    gunicorn_tls.set_setting(True)
    p = _settings(c)
    assert "This can't be enforced here:" in p and "every browser still gets in" in p
    monkeypatch.setattr(gunicorn_tls, "connection_group", lambda environ: "X25519MLKEM768")
    gunicorn_tls.set_setting(False)
    _turn_on(c)
    assert gunicorn_tls.require_pq() is False and "this installation can't refuse other connections" in _settings(c)

def test_sftp_pinned_paramiko_is_the_one_with_mlkem():
    lock = (ROOT / "requirements.lock").read_text()
    assert re.search(r"^paramiko==5\.1\.0 ", lock, re.M)

def test_sftp_offers_the_post_quantum_key_exchange_first():
    import paramiko
    try:
        from paramiko.kex_mlkem import KexMLKEM768X25519
    except ImportError:
        pytest.skip(f"paramiko {paramiko.__version__} here has no ML-KEM key exchange (the image pins 5.1.0)")
    if not KexMLKEM768X25519.is_available():
        pytest.skip("this cryptography build has no ML-KEM")
    assert paramiko.Transport._preferred_kex[0] == "mlkem768x25519-sha256"
    fresh_modules()
    from vault import backends as B
    seen = {}

    class Watch(paramiko.SSHClient):
        def connect(self, host, **kw):
            seen.update(kw)
            raise OSError("stop here")
    priv, pub = B.new_ssh_key()
    bk = B.SFTPBackend("nas.example", "crm", "", "/srv/vault", private_key=priv,
                       host_key="ssh-ed25519 " + pub.split()[1])
    old = paramiko.SSHClient
    paramiko.SSHClient = Watch
    try:
        with pytest.raises(OSError):
            bk._open()
    finally:
        paramiko.SSHClient = old
    assert seen and "disabled_algorithms" not in seen

