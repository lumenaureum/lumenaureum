import base64
import hashlib
import io
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import TEST_PASSWORD, fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}
NAME = "sample_tool"
CODE = b'''import os
from pathlib import Path

os.environ["LA_SAMPLE_TOOL_RAN"] = "1"           # the tests see whether any of it ran (conftest restores the environment)


def register(ctx):
    os.environ["LA_SAMPLE_TOOL_REGISTERED"] = "1"
    note = (Path(__file__).with_name("sample_tool_assets") / "note.txt").read_text()
    ctx.switchable(default=True, label="Sample tool", about="A plugin for the tests.")
    ctx.hooks.today.append(lambda: [dict(text="Sample tool reminder", link="/settings")])

    @ctx.app.get("/sample-tool", endpoint="sample_tool_page")
    def sample_tool_page():
        return note
'''
FILES = {f"{NAME}.py": CODE, f"{NAME}_assets/note.txt": b"from the assets folder", f"{NAME}_data.json": b"{}"}

def new_key():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    k = Ed25519PrivateKey.generate()
    return k, base64.b64encode(k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()

KEY, PUB = new_key()

def new_mldsa_key():
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    k = MLDSA87PrivateKey.generate()
    return k, base64.b64encode(k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()

MLKEY, MLPUB = new_mldsa_key()

def use_test_keys(monkeypatch, P=None):

    if P is None:
        import plugin_install as P
    monkeypatch.setattr(P, "PLUGIN_SIGNING_KEY_MLDSA87", MLPUB)
    return P

def build(key=KEY, name=NAME, version="1.0.0", min_app="1.0", files=None, sign=True, after=None, package=None,
          extra=None, mlkey=MLKEY, title=None):

    import plugin_install as P
    files = dict(FILES if files is None else files)
    entries = [dict(path=p, size=len(b), sha256=hashlib.sha256(b).hexdigest()) for p, b in sorted(files.items())]
    m = dict(format=P.FORMAT, name=name, version=version, min_app=min_app, files=entries)
    if title is not None:
        m["title"] = title
    if sign == "ed":
        m["signature"] = base64.b64encode(key.sign(P.signed_bytes(m))).decode()
    elif sign:
        m = P.sign_manifest(m, mlkey)
        if sign == "both":
            m["signature"] = base64.b64encode(key.sign(P.signed_bytes(m))).decode()
    if package:
        m["package"] = package
    if after:
        after(m)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(m))
        for p, b in files.items():
            z.writestr(p, b)
        if extra:
            extra(z)
    return m, buf.getvalue()

@pytest.fixture
def keyed(monkeypatch):
    P = use_test_keys(monkeypatch)
    monkeypatch.setattr(P, "LINK_PEER_OK", lambda a: True)
    return P

def studio(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    return A, signed_in_client(A)

def confirm(A, password=TEST_PASSWORD):

    import auth
    con = A.connect()
    try:
        con.execute("UPDATE users SET totp_last=0")
        con.commit()
    except Exception:
        pass
    finally:
        con.close()
    return dict(current=password, code=auth.totp("JBSWY3DPEHPK3PXP"))

def add_file(A, c, data, **kw):
    f = dict(confirm(A), how="file", package=(io.BytesIO(data), "plugin.zip"))
    f.update(kw)
    return c.post("/settings/plugins/add", data=f, content_type="multipart/form-data", environ_base=E)

def notice(c):
    with c.session_transaction() as s:
        return s.get("notice") or ""

def recorded(A):
    con = A.connect()
    try:
        return [r[0] for r in con.execute("SELECT key FROM settings WHERE key LIKE 'plugin_package_%'")]
    finally:
        con.close()

def on(A, name=NAME):
    with A.app.test_request_context():
        return A.plugin_on(name)

def turn_on(A, name=NAME):

    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES (?, '1') ON CONFLICT(key) DO UPDATE SET value='1'",
                (f"plugin_on_{name}",))
    con.commit()
    con.close()

def plant_folder(root, m, files, on=True):

    folder = root / "plugins" / m["name"]
    folder.mkdir(parents=True, exist_ok=True)
    for p_, b_ in files.items():
        (folder / p_).parent.mkdir(parents=True, exist_ok=True)
        (folder / p_).write_bytes(b_)
    (folder / "manifest.json").write_text(json.dumps(m, sort_keys=True, indent=1) + "\n")
    if on:
        (folder / ".on").touch()
    return folder

def switch(A, name=NAME):

    con = A.connect()
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (f"plugin_on_{name}",)).fetchone()
        return r[0] if r else None
    finally:
        con.close()

def P_stored(con):
    import plugin_install as P
    return P.stored(con)

def text(r):
    import html
    return html.unescape(" ".join(re.sub(r"<[^>]+>", " ", r.get_data(as_text=True)).split()))

def test_the_signed_bytes_are_pinned(keyed):

    P = keyed
    files = [dict(path="b.txt", size=2, sha256="b" * 64), dict(path="a.py", size=1, sha256="a" * 64)]
    lines = f"{'a' * 64} 1 a.py\n{'b' * 64} 2 b.txt\n"
    want = (f"lumenaureum-plugin/1\nname x1\nversion 1.2.3\nmin_app 1.7\nfiles "
            f"{hashlib.sha256(lines.encode()).hexdigest()}\n").encode()
    assert P.signed_bytes(dict(name="x1", version="1.2.3", min_app="1.7", files=files)) == want
    m, data = build()
    assert P.verify_package(data)[0]["name"] == NAME
    spaced = json.dumps(m, indent=4).encode()
    assert P.parse_manifest(spaced)["signature_mldsa87"] == m["signature_mldsa87"]

def test_a_display_name_is_signed_with_the_rest(keyed):

    P = keyed
    files = [dict(path="a.py", size=1, sha256="a" * 64)]
    lines = f"{'a' * 64} 1 a.py\n"
    want = (f"lumenaureum-plugin/1\nname x1\nversion 1.2.3\nmin_app 2.0\ntitle Caf\u00e9 helper\nfiles "
            f"{hashlib.sha256(lines.encode()).hexdigest()}\n").encode("utf-8")
    assert P.signed_bytes(dict(name="x1", version="1.2.3", min_app="2.0", title="Caf\u00e9 helper", files=files)) == want
    m, data = build(title="Studio helper")
    got = P.verify_package(data)[0]
    assert got["title"] == "Studio helper" and P.display_name(got) == "Studio helper"
    assert P.display_name(P.verify_package(build()[1])[0]) == NAME
    for after in (lambda m: m.update(title="Something else"), lambda m: m.pop("title")):
        with pytest.raises(P.Refused):
            P.verify_package(build(title="Studio helper", after=after)[1])
    with pytest.raises(P.Refused):
        P.verify_package(build(after=lambda m: m.update(title="Studio helper"))[1])
    for bad in ("", " Studio", "Studio  helper", "Studio\nhelper", "x" * 61, 5, ["Studio"]):
        with pytest.raises(P.Refused):
            P.parse_manifest(json.dumps(dict(m, title=bad)).encode())

def test_a_plugin_shows_by_its_display_name_from_the_add_on(keyed, tmp_path, monkeypatch):

    A, c = studio(tmp_path, monkeypatch)
    _m, data = build(title="Studio helper")
    add_file(A, c, data)
    assert notice(c).startswith("Added Studio helper 1.0.0. It stays off until you turn it on.")
    page = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
    added = text(c.get("/settings/plugins?tab=installed", environ_base=E)).split("Added", 1)[1]
    assert "Studio helper" in added and "Remove Studio helper" in page and f"Remove {NAME}" not in page
    con = A.connect()
    assert con.execute("SELECT action FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0] == \
        "Added the plugin Studio helper 1.0.0, from a file"
    con.close()

    A, c = studio(tmp_path, monkeypatch)
    assert NAME in A.ADDED_OFF and "LA_SAMPLE_TOOL_RAN" not in os.environ
    assert "Studio helper" in text(c.get("/settings/plugins?tab=installed", environ_base=E))
    c.post("/settings/plugins", data={"name": NAME, "turn": "on"}, environ_base=E)
    assert notice(c).startswith("Turned Studio helper on.")
    con = A.connect()
    assert con.execute("SELECT action FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0] == "Turned Studio helper on"
    con.close()

    A, c = studio(tmp_path, monkeypatch)
    assert NAME in A.LOADED and not A.PLUGIN_ERRORS
    assert "Studio helper" in text(c.get("/settings/plugins?tab=installed", environ_base=E))
    about = " ".join(c.get("/about", environ_base=E).get_data(as_text=True).split())
    assert "Added plugins signed by Lumen Aureum: Studio helper. They run inside the app with the same access it has." in about
    assert "WARNING" not in about
    c.post("/settings/plugins/remove", data=dict(confirm(A), name=NAME), environ_base=E)
    assert notice(c).startswith("Removed Studio helper.")
    con = A.connect()
    assert con.execute("SELECT action FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0] == "Removed the plugin Studio helper"
    con.close()

@pytest.mark.parametrize("case", ["bad_hash", "bad_signature", "unsigned", "wrong_key", "extra_file", "missing_file",
                                  "traversal", "symlink", "outside_assets"])
def test_a_package_that_does_not_check_out_is_refused(keyed, case):
    P = keyed
    other, _pub = new_mldsa_key()
    if case == "bad_hash":
        _m, data = build()
        m = json.loads(zipfile.ZipFile(io.BytesIO(data)).read("manifest.json"))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("manifest.json", json.dumps(m))
            for p, b in FILES.items():
                z.writestr(p, b + b"# changed" if p.endswith(".py") else b)
        data, words = buf.getvalue(), P.MISMATCH
    elif case == "bad_signature":
        _m, data = build(after=lambda m: m.update(version="1.0.1"))
        words = P.BAD_SIG
    elif case == "unsigned":
        _m, data = build(sign=False)
        words = P.UNSIGNED
    elif case == "wrong_key":
        _m, data = build(mlkey=other)
        words = P.BAD_SIG
    elif case == "extra_file":
        _m, data = build(extra=lambda z: z.writestr(f"{NAME}_assets/more.txt", b"not signed"))
        words = P.MISMATCH
    elif case == "missing_file":
        _m, full = build()
        zin = zipfile.ZipFile(io.BytesIO(full))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for n in zin.namelist():
                if not n.endswith("note.txt"):
                    z.writestr(n, zin.read(n))
        data, words = buf.getvalue(), P.MISMATCH
    elif case == "traversal":
        _m, data = build(extra=lambda z: z.writestr("../evil.py", b"x"))
        words = P.NOT_SAFE
    elif case == "symlink":
        def link(z):
            zi = zipfile.ZipInfo(f"{NAME}_assets/link")
            zi.external_attr = (0o120777 << 16)
            z.writestr(zi, "/etc/passwd")
        _m, data = build(extra=link)
        words = P.NOT_SAFE
    else:
        _m, data = build(files=dict(FILES, **{"other_assets/x.txt": b"x"}))
        words = P.NOT_SAFE
    with pytest.raises(P.Refused) as e:
        P.verify_package(data)
    assert e.value.words == words

def test_oversize_and_zip_bombs_are_refused(keyed, monkeypatch):
    P = keyed
    _m, data = build()
    monkeypatch.setattr(P, "MAX_PACKAGE", len(data) - 1)
    with pytest.raises(P.Refused, match="larger than a plugin can be"):
        P.verify_package(data)
    monkeypatch.setattr(P, "MAX_PACKAGE", 16 * 1024 * 1024)
    bomb = b"\0" * (2 * 1024 * 1024)
    _m, data = build(files=dict(FILES, **{f"{NAME}_assets/big.bin": bomb}))
    assert len(data) < 64 * 1024
    monkeypatch.setattr(P, "MAX_FILE", 1024 * 1024)
    with pytest.raises(P.Refused, match="larger than a plugin can be"):
        P.verify_package(data)
    monkeypatch.setattr(P, "MAX_FILE", 16 * 1024 * 1024)
    monkeypatch.setattr(P, "MAX_TOTAL", 1024 * 1024)
    with pytest.raises(P.Refused, match="larger than a plugin can be"):
        P.verify_package(data)

def test_a_name_of_a_built_in_or_core_plugin_and_a_too_new_version_are_refused(keyed):
    P = keyed
    for name in ("gallery", "retention"):
        files = {f"{name}.py": CODE}
        _m, data = build(name=name, files=files)
        with pytest.raises(P.Refused, match="already part of Lumen Aureum"):
            P.verify_package(data, taken={"gallery", "retention", "print_core"})
    _m, data = build(min_app="99.0")
    with pytest.raises(P.Refused, match=r"needs Lumen Aureum 99\.0 or newer"):
        P.verify_package(data)

def test_with_no_key_set_every_plugin_is_refused(monkeypatch):
    import plugin_install as P
    use_test_keys(monkeypatch)
    monkeypatch.setattr(P, "PLUGIN_SIGNING_KEY_MLDSA87", "")
    _m, data = build()
    with pytest.raises(P.Refused) as e:
        P.verify_package(data)
    assert e.value.words == P.NO_KEY

def test_the_mldsa_key_is_shipped():
    import plugin_install as P
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PublicKey
    MLDSA87PublicKey.from_public_bytes(base64.b64decode(P.PLUGIN_SIGNING_KEY_MLDSA87, validate=True))

def test_a_package_with_the_old_second_signature_still_installs(keyed):

    P = keyed
    m, data = build(sign="both")
    assert m["signature"] and m["signature_mldsa87"] and P.verify_package(data)[0]["name"] == NAME
    assert len(base64.b64decode(m["signature_mldsa87"])) == 4627

def test_mldsa_alone_installs(keyed):
    P = keyed
    m, data = build()
    assert not m.get("signature") and P.verify_package(data)[0]["signature_mldsa87"] == m["signature_mldsa87"]

def test_ed25519_only_is_refused_with_plain_words(keyed):

    P = keyed
    _m, data = build(sign="ed")
    with pytest.raises(P.Refused) as e:
        P.verify_package(data)
    assert e.value.words == P.OLD_SIGNATURE and "Ask whoever made it for an updated package" in e.value.words

def test_the_old_second_signature_is_not_read(keyed):

    P = keyed
    for sig in (base64.b64encode(new_key()[0].sign(b"x")).decode(), "not a signature"):
        _m, data = build(after=lambda m, s_=sig: m.__setitem__("signature", s_))
        assert P.verify_package(data)[0]["name"] == NAME
    _m, data = build(sign="both", mlkey=new_mldsa_key()[0])
    with pytest.raises(P.Refused) as e:
        P.verify_package(data)
    assert e.value.words == P.BAD_SIG
    assert not hasattr(P, "PLUGIN_SIGNING_KEY")
    assert "asymmetric.ed25519" not in open(os.path.join(ROOT, "plugin_install.py")).read()

def test_a_swapped_or_altered_mldsa_signature_is_refused(keyed):
    P = keyed
    m1, _ = build()
    m2, _ = build(version="2.0.0")
    for bad in (m2["signature_mldsa87"],
                base64.b64encode(bytes([base64.b64decode(m1["signature_mldsa87"])[0] ^ 1])
                                 + base64.b64decode(m1["signature_mldsa87"])[1:]).decode(),
                "!" + m1["signature_mldsa87"][1:]):
        with pytest.raises(P.Refused) as e:
            P.verify_signature(P.parse_manifest(json.dumps(dict(m1, signature_mldsa87=bad)).encode()))
        assert e.value.words in (P.BAD_SIG, P.NOT_PLUGIN)

def test_the_mldsa_signature_uses_its_context(keyed):

    P = keyed
    m, _ = build(sign=False)
    m["signature_mldsa87"] = base64.b64encode(MLKEY.sign(P.signed_bytes(m))).decode()
    with pytest.raises(P.Refused) as e:
        P.verify_signature(P.parse_manifest(json.dumps(m).encode()))
    assert e.value.words == P.BAD_SIG

def _serve(tmp_path, routes):
    from fake_calendars import _Server

    def fn(method, path, query, headers, body):
        r = routes.get(path)
        if r is None:
            return 404, {}, b"not here"
        return r if isinstance(r, tuple) else (200, {}, r)
    return _Server(tmp_path, fn)

def test_from_a_link_follows_redirects_on_https_and_refuses_http(keyed, tmp_path, monkeypatch):
    P = keyed
    import calsend
    m, data = build(package="pkg/sample_tool-1.0.0.zip")
    link_m = json.dumps(m).encode()
    srv = _serve(tmp_path, {})
    srv_routes = {"/m.json": (302, {"Location": "/real/m.json"}, b""), "/real/m.json": link_m,
                  "/real/pkg/sample_tool-1.0.0.zip": data,
                  "/to-http.json": (302, {"Location": "http://127.0.0.1:1/m.json"}, b"")}
    srv.close()
    srv = _serve(tmp_path, srv_routes)
    monkeypatch.setattr(calsend, "CA_FILE", srv.cafile)
    try:
        got, pkg, files = P.from_link(srv.url + "/m.json")
        assert got["name"] == NAME and pkg == data and files[f"{NAME}_assets/note.txt"] == b"from the assets folder"
        assert [r["path"] for r in srv.requests] == ["/m.json", "/real/m.json", "/real/pkg/sample_tool-1.0.0.zip"]
        assert all(set(r["headers"]) & {"authorization", "cookie"} == set() for r in srv.requests)
        with pytest.raises(P.Refused, match="must start with https://"):
            P.from_link(srv.url.replace("https://", "http://") + "/m.json")
        with pytest.raises(P.Refused, match="isn't https://"):
            P.from_link(srv.url + "/to-http.json")
        n = len(srv.requests)
        bad, _d = build(mlkey=new_mldsa_key()[0], package="pkg/sample_tool-1.0.0.zip")
        srv_routes["/bad.json"] = json.dumps(bad).encode()
        with pytest.raises(P.Refused) as e:
            P.from_link(srv.url + "/bad.json")
        assert e.value.words == P.BAD_SIG and len(srv.requests) == n + 1
        monkeypatch.setattr(P, "MAX_PACKAGE", len(data) - 1)
        with pytest.raises(P.Refused, match="larger than a plugin can be"):
            P.from_link(srv.url + "/m.json")
    finally:
        srv.close()

def test_a_dripping_server_is_cut_off_by_the_overall_deadline(keyed, tmp_path, monkeypatch):

    P = keyed
    import calsend
    from fake_s3 import make_cert
    cert, key = make_cert(tmp_path)
    monkeypatch.setattr(calsend, "CA_FILE", cert)
    monkeypatch.setattr(calsend, "TIMEOUT", 3)
    monkeypatch.setattr(P, "DEADLINE", 2)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    stop = threading.Event()

    def drip():
        raw, _ = srv.accept()
        try:
            conn = ctx.wrap_socket(raw, server_side=True)
            conn.recv(65536)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
            while not stop.is_set():
                conn.sendall(b" ")
                time.sleep(0.3)
        except OSError:
            pass
        finally:
            raw.close()

    threading.Thread(target=drip, daemon=True).start()
    t0 = time.monotonic()
    try:
        with pytest.raises(P.Refused, match="took too long"):
            P.from_link(f"https://127.0.0.1:{port}/m.json")
        assert time.monotonic() - t0 < 5
    finally:
        stop.set()
        srv.close()

def test_add_from_a_file_loads_at_the_next_start_off_until_turned_on_then_remove(keyed, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    page = text(c.get("/settings/plugins", environ_base=E)) + text(c.get("/settings/plugins?tab=installed", environ_base=E))
    assert "Add from a link" in page and "Or add from a file" in page and "None yet." in page
    _m, data = build()
    r = add_file(A, c, data)
    assert r.status_code == 302 and r.headers["Location"].endswith("#added")
    assert "Added sample_tool 1.0.0. It stays off until you turn it on." in notice(c)
    assert "Restart Lumen Aureum for it to take effect." in notice(c)
    assert recorded(A) == ["plugin_package_sample_tool"]
    assert not (tmp_path / "plugins").exists()
    page = text(c.get("/settings/plugins?tab=installed", environ_base=E))
    assert "Version 1.0.0. It loads at the next start." in page and "Restart Lumen Aureum for the plugin changes" in page
    con = A.connect()
    assert con.execute("SELECT action FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0] == \
        "Added the plugin sample_tool 1.0.0, from a file"
    con.close()
    r = add_file(A, c, data)
    assert "already has sample_tool 1.0.0" in notice(c)

    A, c = studio(tmp_path, monkeypatch)
    assert NAME not in A.LOADED and NAME in A.ADDED_OFF and not A.PLUGIN_ERRORS
    assert "LA_SAMPLE_TOOL_RAN" not in os.environ and "LA_SAMPLE_TOOL_REGISTERED" not in os.environ
    assert "sample_tool_page" not in A.app.view_functions and not on(A)
    assert c.get("/sample-tool", environ_base=E).status_code == 404
    assert "Sample tool reminder" not in text(c.get("/", environ_base=E))
    page = text(c.get("/settings/plugins?tab=installed", environ_base=E))
    assert "From Lumen Aureum (signed)" in page and "While it is off, none of it runs." in page
    assert "Version 1.0.0. Off: none of it runs until you turn it on." in page
    r = c.post("/settings/plugins", data={"name": NAME, "turn": "on"}, environ_base=E)
    assert r.status_code == 302 and "Turned sample_tool on. Restart Lumen Aureum for it to take effect." in notice(c)
    assert switch(A) == "1" and A.PLUGIN_CHANGES and not (tmp_path / "plugins").exists()
    assert "On at the next start" in text(c.get("/settings/plugins?tab=installed", environ_base=E))

    A, c = studio(tmp_path, monkeypatch)
    assert NAME in A.LOADED and not A.PLUGIN_ERRORS and os.environ.get("LA_SAMPLE_TOOL_REGISTERED") == "1"
    assert on(A) and "Sample tool reminder" in text(c.get("/", environ_base=E))
    assert c.get("/sample-tool", environ_base=E).get_data() == b"from the assets folder"
    page = text(c.get("/settings/plugins?tab=installed", environ_base=E))
    assert "Sample tool" in page and "Version 1.0.0." in page

    _m, newer = build(version="1.1.0")
    add_file(A, c, newer)
    assert "Updated sample_tool to 1.1.0." in notice(c)
    _m, older = build(version="0.9.0")
    add_file(A, c, older)
    assert "already has sample_tool 1.1.0" in notice(c)
    con = A.connect()
    assert P_stored(con)[NAME]["manifest"]["version"] == "1.1.0"
    con.close()
    assert switch(A) == "1"

    import plugin_install as P
    asked = []
    monkeypatch.setattr(P, "restart_soon", lambda: asked.append(1) or True)
    r = c.post("/settings/plugins", data={"name": NAME}, environ_base=E)
    assert asked and "Turned Sample tool off. Lumen Aureum restarts now for it to take effect" in notice(c)
    monkeypatch.setattr(P, "restart_soon", lambda: False)
    assert not on(A)
    assert c.get("/sample-tool", environ_base=E).status_code == 404
    monkeypatch.delenv("LA_SAMPLE_TOOL_REGISTERED")
    A, c = studio(tmp_path, monkeypatch)
    assert NAME in A.ADDED_OFF and "LA_SAMPLE_TOOL_REGISTERED" not in os.environ

    r = c.post("/settings/plugins/remove", data=dict(confirm(A), name=NAME), environ_base=E)
    assert r.status_code == 302 and "Removed Sample tool." in notice(c)
    assert recorded(A) == [] and not (tmp_path / "plugins").exists()
    con = A.connect()
    assert con.execute("SELECT COUNT(*) FROM settings WHERE key='plugin_on_sample_tool'").fetchone()[0] == 0
    con.close()
    A, c = studio(tmp_path, monkeypatch)
    assert NAME not in A.LOADED and c.get("/sample-tool", environ_base=E).status_code == 404

def test_add_from_a_link_in_the_studio(keyed, tmp_path, monkeypatch):
    import calsend
    m, data = build(package="sample_tool.zip")
    srv = _serve(tmp_path, {"/p/manifest.json": json.dumps(m).encode(), "/p/sample_tool.zip": data})
    monkeypatch.setattr(calsend, "CA_FILE", srv.cafile)
    try:
        A, c = studio(tmp_path, monkeypatch)
        r = c.post("/settings/plugins/add", data=dict(confirm(A), how="link", link=srv.url + "/p/manifest.json"),
                   environ_base=E)
        assert r.status_code == 302 and "Added sample_tool 1.0.0." in notice(c)
        assert recorded(A) == ["plugin_package_sample_tool"]
        con = A.connect()
        assert con.execute("SELECT action FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0] == \
            f"Added the plugin sample_tool 1.0.0, from {srv.url}/p/manifest.json"
        con.close()
        r = c.post("/settings/plugins/add", data=dict(confirm(A), how="link", link="http://127.0.0.1/x.json"),
                   environ_base=E)
        assert "must start with https://" in notice(c)
    finally:
        srv.close()

def test_refusals_in_the_studio_add_nothing(keyed, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    for data, words in ((build(sign=False)[1], "isn't signed"), (build(mlkey=new_mldsa_key()[0])[1], "signature doesn't match"),
                        (build(name="gallery", files={"gallery.py": CODE})[1], "already part of Lumen Aureum"),
                        (build(name="print_core", files={"print_core.py": CODE})[1], "already part of Lumen Aureum"),
                        (build(min_app="99.0")[1], "needs Lumen Aureum 99.0"), (b"not a zip", "isn't a Lumen Aureum")):
        add_file(A, c, data)
        assert words in notice(c)
    assert recorded(A) == [] and not (tmp_path / "plugins").exists()
    r = c.get("/settings/plugins", environ_base=E)
    assert 'data-refused' in r.get_data(as_text=True)

def test_owner_only_and_confirmed_with_password_and_two_factor(keyed, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    _m, data = build()
    stranger = A.app.test_client()
    r = stranger.post("/settings/plugins/add", data=dict(how="file", current=TEST_PASSWORD, code="000000",
                                                         package=(io.BytesIO(data), "p.zip")),
                      content_type="multipart/form-data", environ_base=E)
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    add_file(A, c, data, current="wrong password")
    assert "That password isn't right." in notice(c)
    add_file(A, c, data, code="000000")
    assert "two-factor code didn't work" in notice(c)
    add_file(A, c, data, current="", code="")
    assert "Your current password, please." in notice(c)
    assert recorded(A) == []
    add_file(A, c, data)
    assert recorded(A) == ["plugin_package_sample_tool"]
    r = c.post("/settings/plugins/remove", data=dict(name=NAME, current=TEST_PASSWORD, code="000000"), environ_base=E)
    assert "Nothing was removed." in notice(c) and recorded(A) == ["plugin_package_sample_tool"]
    r = stranger.post("/settings/plugins/remove", data=dict(confirm(A), name=NAME), environ_base=E)
    assert "/login" in r.headers["Location"] and recorded(A) == ["plugin_package_sample_tool"]

def _swap_package(A, data, manifest=None):

    con = A.connect()
    rec = json.loads(con.execute("SELECT value FROM settings WHERE key='plugin_package_sample_tool'").fetchone()[0])
    rec["package"] = base64.b64encode(data).decode()
    if manifest is not None:
        rec["manifest"] = manifest
    con.execute("UPDATE settings SET value=? WHERE key='plugin_package_sample_tool'", (json.dumps(rec),))
    con.commit()
    con.close()

def test_the_database_copy_is_checked_again_at_every_unlock(keyed, tmp_path, monkeypatch):

    A, c = studio(tmp_path, monkeypatch)
    m, good = build()
    add_file(A, c, good)
    assert "Added sample_tool" in notice(c), notice(c)
    turn_on(A)
    m = json.loads(zipfile.ZipFile(io.BytesIO(good)).read("manifest.json"))
    for change in ("code", "extra"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for p_, b_ in FILES.items():
                z.writestr(p_, b_ + b"\n# changed\n" if change == "code" and p_.endswith(".py") else b_)
            if change == "extra":
                z.writestr(f"{NAME}_assets/planted.txt", b"x")
        _swap_package(A, buf.getvalue())
        monkeypatch.delenv("LA_SAMPLE_TOOL_RAN", raising=False)
        A, c = studio(tmp_path, monkeypatch)
        assert NAME not in A.LOADED and "LA_SAMPLE_TOOL_RAN" not in os.environ, change
        assert A.PLUGIN_ERRORS == [f"{NAME} (added): its files changed since it was added"], change
        page = text(c.get("/settings/plugins?tab=installed", environ_base=E))
        assert "Didn't load at the last start: its files changed since it was added." in page
        assert not (tmp_path / "plugins").exists()
    _swap_package(A, good)
    A, c = studio(tmp_path, monkeypatch)
    assert NAME in A.LOADED and not A.PLUGIN_ERRORS

def test_a_plugin_added_before_1_8_with_only_the_older_signature_stops_loading(keyed, tmp_path, monkeypatch):

    import plugin_install as P
    A, c = studio(tmp_path, monkeypatch)
    add_file(A, c, build()[1])
    assert "Added sample_tool" in notice(c), notice(c)
    turn_on(A)
    old_m, old_zip = build(sign="ed")
    con = A.connect()
    rec = json.loads(con.execute("SELECT value FROM settings WHERE key='plugin_package_sample_tool'").fetchone()[0])
    rec["manifest"] = P.parse_manifest(json.dumps(old_m).encode())
    rec["package"] = base64.b64encode(old_zip).decode()
    con.execute("UPDATE settings SET value=? WHERE key='plugin_package_sample_tool'", (json.dumps(rec),))
    con.commit()
    con.close()
    A, c = studio(tmp_path, monkeypatch)
    assert NAME not in A.LOADED
    assert A.PLUGIN_ERRORS == [f"{NAME} (added): it is signed only with the older key: it needs an updated package"]
    add_file(A, c, build(version="1.1.0")[1])
    assert "sample_tool" in notice(c) and "1.1.0" in notice(c), notice(c)
    A, c = studio(tmp_path, monkeypatch)
    assert NAME in A.LOADED and not A.PLUGIN_ERRORS

def test_with_no_key_nothing_is_added_and_nothing_added_before_loads(tmp_path, monkeypatch):
    import plugin_install as P
    use_test_keys(monkeypatch, P)
    A, c = studio(tmp_path, monkeypatch)
    _m, data = build()
    add_file(A, c, data)
    monkeypatch.setattr(P, "PLUGIN_SIGNING_KEY_MLDSA87", "")
    A, c = studio(tmp_path, monkeypatch)
    assert NAME not in A.LOADED
    assert A.PLUGIN_ERRORS == [f"{NAME} (added): this version has no key to check plugins with"]
    page = text(c.get("/settings/plugins", environ_base=E))
    assert "Plugins can't be added yet" in page and "Add from a link" not in page
    add_file(A, c, build(version="2.0.0")[1])
    assert notice(c) == P.NO_KEY

RUN_ENV = """
import sys; sys.path.insert(0, 'tests')
import plugin_install as P
P.PLUGIN_SIGNING_KEY_MLDSA87 = MLPUBKEY
"""

def _run(code, data):
    env = dict(os.environ, CRM_TESTING="1", CRM_DB=str(data / "crm.db"), CRM_STORAGE_CFG=str(data / "storage.json"),
               CRM_PHOTOS_ROOT=str(data.parent / "photos"), CRM_GALLERY_ROOT=str(data / "galleries"),
               CRM_GALLERY_SYNC="0")
    r = subprocess.run([sys.executable, "-c", (RUN_ENV + code).replace("MLPUBKEY", repr(MLPUB))], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-4000:]
    return r.stdout

def test_backup_then_restore_onto_a_new_install_keeps_it(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / ".vault-root").touch()
    old = tmp_path / "old" / "data"
    old.mkdir(parents=True)
    (old / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(vault)}}))
    pkg = tmp_path / "pkg.zip"
    pkg.write_bytes(build()[1])
    out = _run("""
import io
from helpers import signed_in_client
import app as A, auth
from vault import backup as BK
c = signed_in_client(A)
r = c.post('/settings/plugins/add', data={'how': 'file', 'current': 'test password 123', 'code': auth.totp('JBSWY3DPEHPK3PXP'),
           'package': (io.BytesIO(open(PKG, 'rb').read()), 'p.zip')}, content_type='multipart/form-data',
           environ_base={'REMOTE_ADDR': '127.0.0.1'})
print('added', r.status_code)
con = A.connect(); con.execute("INSERT INTO settings (key, value) VALUES ('plugin_on_sample_tool', '1')"); con.commit(); con.close()
BK.sealed_backup(str(A.DB_PATH), None, kind='manual')
print('SECRET', c.master_secret)
""".replace("PKG", repr(str(pkg))), old)
    assert "added 302" in out, out
    secret = out.split("SECRET ")[1].split()[0]
    new = tmp_path / "new" / "data"
    new.mkdir(parents=True)
    out = _run("""
import os, re
from helpers import HttpsClient
import app as A, netsec
A.app.test_client_class = HttpsClient
c = A.app.test_client()
ip = {'environ_base': {'REMOTE_ADDR': '127.0.0.1'}}
p = c.post('/setup/restore', data={'go': 'list', 'folder': VAULT, 'claim': netsec.claim_code()}, **ip).get_data(as_text=True)
names = re.findall(r'value="folder:(db/[^"]+)"', p)
r = c.post('/setup/restore', data={'go': 'check', 'source': 'folder:' + names[0], 'folder': VAULT, 'secret': SECRET,
                                   'claim': netsec.claim_code()}, **ip)
print('checked', r.status_code)
r = c.post('/setup/restore', data={'go': 'restore'}, **ip)
print('restored', r.status_code)
print('folder', (A.DB_PATH.parent / 'plugins').exists())
""".replace("VAULT", repr(str(vault))).replace("SECRET", repr(secret)), new)
    assert "checked 302" in out and "restored 200" in out, out
    assert "folder False" in out, out
    out = _run("""
from helpers import signed_in_client
import app as A
print('before', 'sample_tool' in A.LOADED)
c = signed_in_client(A)
print('loaded', 'sample_tool' in A.LOADED, A.PLUGIN_ERRORS)
with A.app.test_request_context():
    print('on', A.plugin_on('sample_tool'))
""", new)
    assert "before False" in out and "loaded True []" in out and "on True" in out, out

def test_a_restore_sets_an_old_plugins_folder_aside_and_writes_nothing(keyed, tmp_path, monkeypatch):

    P = keyed
    A, c = studio(tmp_path, monkeypatch)
    add_file(A, c, build()[1])
    m, data = build()
    plant_folder(tmp_path, m, P.verify_package(data)[1])
    (tmp_path / "plugins" / "stale_one").mkdir()
    aside = tmp_path / "set-aside" / "now"
    aside.mkdir(parents=True)
    import datakey
    import restore
    assert P.after_restore in restore.AFTER_APPLY
    P.after_restore(datakey.dk(), aside)
    assert sorted(os.listdir(aside / "plugins")) == ["sample_tool", "stale_one"]
    assert not (tmp_path / "plugins").exists()

def test_a_planted_folder_never_runs_and_goes_at_unlock(keyed, tmp_path, monkeypatch):

    P = keyed
    A, c = studio(tmp_path, monkeypatch)
    m, data = build()
    plant_folder(tmp_path, m, P.verify_package(data)[1], on=True)
    monkeypatch.delenv("LA_SAMPLE_TOOL_RAN", raising=False)
    A, c = studio(tmp_path, monkeypatch)
    assert NAME not in A.LOADED and NAME not in A.ADDED_OFF and "LA_SAMPLE_TOOL_RAN" not in os.environ
    assert not A.PLUGIN_ERRORS and not (tmp_path / "plugins").exists()
    assert c.get("/sample-tool", environ_base=E).status_code == 404

def test_adding_can_turn_it_on_in_the_same_restart_and_every_restart_is_asked_first(keyed, tmp_path, monkeypatch):

    A, c = studio(tmp_path, monkeypatch)
    page = c.get("/settings/plugins", environ_base=E).get_data(as_text=True)
    assert page.count('name="turn_on" value="1" checked') >= 1
    assert "Adding a plugin restarts Lumen Aureum, so you sign in again." in page
    assert "Lumen Aureum restarts, so you&#39;ll sign in again." not in page and "you'll sign in again.\"" not in page
    _m, data = build()
    add_file(A, c, data, turn_on="1")
    assert "Added sample_tool 1.0.0 and turned it on." in notice(c) and switch(A) == "1"
    con = A.connect()
    assert con.execute("SELECT action FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0] == \
        "Added the plugin sample_tool 1.0.0, from a file, and turned it on"
    con.close()
    page = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
    assert "Removing it restarts Lumen Aureum, so you sign in again." in page and "Remove sample_tool?" not in page
    A, c = studio(tmp_path, monkeypatch)
    assert NAME in A.LOADED and on(A) and not A.PLUGIN_ERRORS

