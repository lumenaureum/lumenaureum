import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from helpers import fresh_modules
from helpers_tools import need_tool

CERTS = "makes certificates the TLS libraries check against the real time"
HERE_PQ = ssl.OPENSSL_VERSION_INFO >= (3, 5)

def _pq_python(exe):

    try:
        r = subprocess.run([exe, "-I", "-c", "import sys, ssl, _ssl; print(sys.version_info[:2] == (3, 13) and "
                                             "ssl.OPENSSL_VERSION_INFO >= (3, 5) and "
                                             "bool(getattr(_ssl, '__file__', None)))"],
                           capture_output=True, text=True, timeout=30)
        return r.stdout.strip() == "True"
    except OSError:
        return False

def image_python():

    for exe in (sys.executable, "/usr/bin/python3", shutil.which("python3")):
        if exe and _pq_python(exe):
            return exe
    return need_tool("python3-with-openssl-3.5")

SERVER = r'''
import socket, ssl, sys, threading
sys.path.insert(0, sys.argv[1])
import gunicorn_tls
cert, key, mode = sys.argv[2], sys.argv[3], sys.argv[4]
ctx = gunicorn_tls.harden(ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER), mode == "pq")
ctx.load_cert_chain(cert, key)
s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(16)
print(s.getsockname()[1], flush=True)
def one(conn):
    try:
        t = ctx.wrap_socket(conn, server_side=True)
        data = t.recv(1024)
        t.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok" if data.startswith(b"GET ") else b"ok")
        t.close()
    except (OSError, ssl.SSLError):
        conn.close()
while True:
    c, _ = s.accept()
    threading.Thread(target=one, args=(c,), daemon=True).start()
'''

CLIENT = r'''
import json, socket, ssl, sys
sys.path.insert(0, sys.argv[1])
port, how = int(sys.argv[2]), sys.argv[3]
out = {}
try:
    if how == "pinned":
        import webtls
        ctx = webtls._pinned_context()
    elif how == "default":
        ctx = ssl.create_default_context(cafile=sys.argv[4])
    else:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        if how.startswith("curve:"):
            ctx.set_ecdh_curve(how[6:])
        if how == "tls12":
            ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        with ctx.wrap_socket(s, server_hostname="localhost") as t:
            t.sendall(b"x")
            out = dict(ok=True, version=t.version(), answer=t.recv(10).decode(), der=t.getpeercert(binary_form=True).hex())
except (OSError, ssl.SSLError) as e:
    out = dict(ok=False, error=str(e))
print(json.dumps(out))
'''

@pytest.fixture
def cert(tmp_path, monkeypatch):
    for var in ("CRM_TLS", "CRM_TLS_CERT", "CRM_TLS_KEY", "CRM_TLS_SAN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    fresh_modules()
    import netsec
    return netsec.ensure_cert()

@pytest.fixture
def serve(tmp_path, cert):

    py, procs = image_python(), []
    (tmp_path / "tls_server.py").write_text(SERVER)

    def start(mode="default"):
        p = subprocess.Popen([py, "-I", str(tmp_path / "tls_server.py"), str(ROOT), str(cert[0]), str(cert[1]), mode],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        procs.append(p)
        line = p.stdout.readline()
        assert line.strip().isdigit(), p.stderr.read()[-2000:]
        return int(line)
    yield start
    for p in procs:
        p.kill()
        p.wait(timeout=10)

def py_client(tmp_path, port, how, cafile=""):

    (tmp_path / "tls_client.py").write_text(CLIENT)
    r = subprocess.run([image_python(), "-I", str(tmp_path / "tls_client.py"), str(ROOT), str(port), how, str(cafile)],
                       capture_output=True, text=True, timeout=60)
    return json.loads(r.stdout.strip().splitlines()[-1])

def s_client(port, groups=None, extra=()):

    cmd = [need_tool("openssl"), "s_client", "-connect", f"127.0.0.1:{port}", "-servername", "localhost", *extra]
    if groups:
        cmd += ["-groups", groups]
    out = subprocess.run(cmd, input=b"", capture_output=True, timeout=30)
    txt = (out.stdout + out.stderr).decode("utf-8", "replace")
    m = re.search(r"Negotiated TLS1\.3 group: (\S+)", txt)
    group = m.group(1) if m else None
    if group in (None, "<NULL>"):
        k = re.search(r"(?:Peer|Server) Temp Key: (?:ECDH, )?(\S+?),", txt)
        group = k.group(1) if k and "alert" not in txt.lower() else None
    proto = re.search(r"New, (TLSv[\d.]+)", txt)
    return group, proto.group(1) if proto and group else None, txt

def test_the_test_tools_are_new_enough():

    v = subprocess.run([need_tool("openssl"), "version"], capture_output=True, text=True).stdout
    m = re.match(r"OpenSSL (\d+)\.(\d+)", v)
    assert m and (int(m.group(1)), int(m.group(2))) >= (3, 5), v
    assert _pq_python(image_python())

def test_the_listener_is_tls_1_3_and_sets_the_groups_where_it_can():
    import _ssl
    import gunicorn_tls as T
    assert T.GROUPS == "X25519MLKEM768:SecP384r1MLKEM1024/secp384r1"
    assert T.GROUPS_PQ_ONLY == "X25519MLKEM768:SecP384r1MLKEM1024"
    assert T.groups_supported() == (HERE_PQ and bool(getattr(_ssl, "__file__", None)))
    for pq in (False, True):
        if pq and not T.groups_supported():
            continue
        ctx = T.harden(ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER), pq)
        assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3
    ctx = T.ssl_context(None, lambda: ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER))
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3

def test_the_image_python_sets_the_groups(tmp_path):
    r = subprocess.run([image_python(), "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import gunicorn_tls; "
                        "print(gunicorn_tls.groups_supported())", str(ROOT)], capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "True", r.stderr

def test_the_setting_is_off_by_default_and_kept_beside_the_certificate(tmp_path, monkeypatch):

    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    import gunicorn_tls as T
    assert T.flag_path() == tmp_path / "tls" / "require-pq"
    assert T.require_pq() is False and T.setting_on() is False
    monkeypatch.setenv("CRM_TLS_REQUIRE_PQ", "on")
    assert T.require_pq() is False
    T.set_setting(True)
    assert T.flag_path().read_text() == "on\n" and T.require_pq() is True
    monkeypatch.setenv("CRM_TLS_REQUIRE_PQ", "off")
    assert T.require_pq() is True
    T.set_setting(False)
    assert not T.flag_path().exists() and T.require_pq() is False
    T.set_setting(False)
    T.flag_path().write_text("yes")
    assert T.require_pq() is False

def test_a_wrong_pointer_is_never_used(monkeypatch):

    import gunicorn_tls as T
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    monkeypatch.setattr(ssl.SSLContext, "minimum_version", property(lambda self: ssl.TLSVersion.TLSv1_2,
                                                                     ssl.SSLContext.minimum_version.__set__))
    assert T._ctypes_set_groups(ctx, T.GROUPS) is False

def test_without_a_group_list_the_default_warns_and_never_shuts_everyone_out(monkeypatch, capsys):
    import gunicorn_tls as T
    monkeypatch.setattr(T, "set_groups", lambda ctx, g: False)
    monkeypatch.setattr(T, "_WARNED", [])
    ctx = T.harden(ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER), False)
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3
    assert "OpenSSL's own defaults apply" in capsys.readouterr().err
    monkeypatch.setattr(T, "_WARNED", [])
    ctx = T.harden(ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER), True)
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3
    assert "Require post-quantum connections can't be held here" in capsys.readouterr().err

def test_the_setting_never_stops_the_start(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    for var in ("CRM_TLS", "CRM_TLS_CERT", "CRM_TLS_KEY", "CRM_TRUSTED_PROXIES"):
        monkeypatch.delenv(var, raising=False)
    fresh_modules()
    import gunicorn_tls
    import netsec
    gunicorn_tls.set_setting(True)
    for ok in (True, False):
        monkeypatch.setattr(gunicorn_tls, "groups_supported", lambda: ok)
        assert netsec.startup_problem() is None

@pytest.mark.real_clock(CERTS)
def test_default_hybrid_first_p384_for_older_browsers_nothing_weaker(serve):
    port = serve("default")
    assert s_client(port)[:2] == ("X25519MLKEM768", "TLSv1.3")
    assert s_client(port, "X25519MLKEM768")[0] == "X25519MLKEM768"
    assert s_client(port, "SecP384r1MLKEM1024")[0] == "SecP384r1MLKEM1024"
    assert s_client(port, "X25519MLKEM768:X25519:secp384r1")[0] == "X25519MLKEM768"
    assert s_client(port, "X25519:secp256r1:secp384r1")[:2] == ("secp384r1", "TLSv1.3")
    assert s_client(port, "secp384r1")[0] == "secp384r1"
    for g in ("X25519", "secp256r1", "X25519:secp256r1", "secp521r1"):
        assert s_client(port, g)[0] is None, g
    got = s_client(port, extra=("-tls1_2",))
    assert got[0] is None and "alert protocol version" in got[2]

@pytest.mark.real_clock(CERTS)
def test_require_pq_refuses_every_classical_key_exchange(serve):
    port = serve("pq")
    assert s_client(port)[:2] == ("X25519MLKEM768", "TLSv1.3")
    assert s_client(port, "SecP384r1MLKEM1024")[0] == "SecP384r1MLKEM1024"
    for g in ("secp384r1", "X25519:secp256r1:secp384r1", "X25519", "secp256r1"):
        assert s_client(port, g)[0] is None, g
    assert s_client(port, extra=("-tls1_2",))[0] is None

@pytest.mark.real_clock(CERTS)
def test_pythons_own_client_and_the_certificate(serve, tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    port = serve("default")
    got = py_client(tmp_path, port, "plain")
    assert got["ok"] and got["version"] == "TLSv1.3" and got["answer"] == "ok"
    c = x509.load_der_x509_certificate(bytes.fromhex(got["der"]))
    assert isinstance(c.public_key(), ec.EllipticCurvePublicKey) and c.public_key().curve.name == "secp384r1"
    assert isinstance(c.signature_hash_algorithm, hashes.SHA384)
    assert py_client(tmp_path, port, "curve:secp384r1")["ok"]
    for how in ("curve:prime256v1", "curve:X25519", "tls12"):
        assert not py_client(tmp_path, port, how)["ok"], how
    pq = serve("pq")
    assert py_client(tmp_path, pq, "plain")["ok"]
    assert not py_client(tmp_path, pq, "curve:secp384r1")["ok"]

@pytest.mark.real_clock(CERTS)
@pytest.mark.parametrize("mode", ["default", "pq"])
def test_the_health_check_still_gets_through(serve, mode):

    port = serve(mode)
    env = {k: v for k, v in os.environ.items() if k.startswith(("PATH", "SYSTEMROOT"))}
    env["CRM_PORT"] = str(port)
    r = subprocess.run([image_python(), "-I", "-S", str(ROOT / "healthcheck.py")], env=env, timeout=30)
    assert r.returncode == 0

@pytest.mark.real_clock(CERTS)
def test_the_apps_own_clients_offer_a_hybrid(serve, cert, tmp_path):

    port = serve("pq")
    for how in ("pinned", "default"):
        got = py_client(tmp_path, port, how, cert[0])
        assert got["ok"] and got["version"] == "TLSv1.3", (how, got)

def _gunicorn(tmp_path, cert, env_extra=None, python=None):
    (tmp_path / "tinyapp.py").write_text("def app(environ, start_response):\n"
                                         "    start_response('200 OK', [('Content-Type', 'text/plain')])\n"
                                         "    return [b'ok']\n")
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    import serve
    env = {k: v for k, v in os.environ.items() if not k.startswith("CRM_TLS")}
    import gunicorn
    site = str(Path(gunicorn.__file__).resolve().parent.parent)
    env.update(PYTHONPATH=os.pathsep.join([str(ROOT), str(tmp_path)] + ([site] if python else [])), **(env_extra or {}))
    args = [python or sys.executable, "-m", "gunicorn", "--bind", f"127.0.0.1:{port}", "--workers", "1", "--worker-class",
            "gthread", "--threads", "2", "--no-control-socket", *serve.tls_args(*cert), "tinyapp:app"]
    log = open(tmp_path / "gunicorn.log", "w")
    p = subprocess.Popen(args, env=env, cwd=str(tmp_path), stdout=log, stderr=log)
    for _ in range(300):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            if p.poll() is not None:
                raise AssertionError((tmp_path / "gunicorn.log").read_text()[-2000:])
            time.sleep(0.05)
    return p, port

def _stop(p):
    p.terminate()
    try:
        p.wait(timeout=15)
    except subprocess.TimeoutExpired:
        p.kill()

@pytest.mark.real_clock(CERTS)
@pytest.mark.parametrize("which", ["this", "image"])
def test_gunicorn_uses_the_listeners_rules(tmp_path, cert, which):

    HERE_PQ = globals()["HERE_PQ"] or which == "image"
    p, port = _gunicorn(tmp_path, cert, python=image_python() if which == "image" else None)
    try:
        group, proto, txt = s_client(port)
        assert proto == "TLSv1.3"
        assert "Peer signature type: ecdsa_secp384r1_sha384" in txt and "Server public key is 384 bit" in txt
        assert group == ("X25519MLKEM768" if HERE_PQ else "X25519")
        assert s_client(port, extra=("-tls1_2",))[0] is None
        assert s_client(port, "secp384r1")[0] == "secp384r1"
        if HERE_PQ:
            assert s_client(port, "X25519:secp256r1")[0] is None
        ctx = ssl.create_default_context(cafile=str(cert[0]))
        with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
            with ctx.wrap_socket(s, server_hostname="localhost") as t:
                t.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
                assert t.recv(100).startswith(b"HTTP/1.1 200") and t.version() == "TLSv1.3"
    finally:
        _stop(p)
    assert ("OpenSSL's own defaults apply" in (tmp_path / "gunicorn.log").read_text()) is not HERE_PQ

@pytest.mark.real_clock(CERTS)
@pytest.mark.parametrize("which", ["this", "image"])
def test_gunicorn_follows_the_setting_at_once(tmp_path, cert, which):

    HERE_PQ = globals()["HERE_PQ"] or which == "image"
    import gunicorn_tls
    p, port = _gunicorn(tmp_path, cert, python=image_python() if which == "image" else None)
    try:
        assert s_client(port, "secp384r1")[0] == "secp384r1"
        gunicorn_tls.set_setting(True)
        if HERE_PQ:
            assert s_client(port)[:2] == ("X25519MLKEM768", "TLSv1.3")
            assert s_client(port, "SecP384r1MLKEM1024")[0] == "SecP384r1MLKEM1024"
            for g in ("secp384r1", "X25519:secp256r1:secp384r1", "X25519", "secp256r1"):
                assert s_client(port, g)[0] is None, g
        else:
            assert s_client(port)[1] == "TLSv1.3"
        gunicorn_tls.set_setting(False)
        assert s_client(port, "secp384r1")[0] == "secp384r1"
    finally:
        _stop(p)
    if not HERE_PQ:
        assert "can't be held here" in (tmp_path / "gunicorn.log").read_text()

