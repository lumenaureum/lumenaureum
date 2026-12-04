import os
import ssl
import sys

GROUPS = "X25519MLKEM768:SecP384r1MLKEM1024/secp384r1"
GROUPS_PQ_ONLY = "X25519MLKEM768:SecP384r1MLKEM1024"
HYBRIDS = ("X25519MLKEM768", "SecP384r1MLKEM1024")

_SSL_CTRL_SET_GROUPS_LIST = 92
_SSL_CTRL_GET_MIN_PROTO_VERSION = 130
_LIB = []
_WARNED = []

FLAG = "require-pq"

def flag_path():

    from pathlib import Path
    return Path(os.environ.get("CRM_DB", Path(__file__).resolve().parent / "data" / "crm.db")).parent / "tls" / FLAG

def setting_on():

    try:
        return flag_path().read_text().strip() == "on"
    except OSError:
        return False

def set_setting(on):

    p = flag_path()
    if on:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(FLAG + ".tmp")
        tmp.write_text("on\n")
        os.replace(tmp, p)
    else:
        try:
            p.unlink()
        except FileNotFoundError:
            pass

def require_pq():

    return setting_on()

def _libssl():

    if not _LIB:
        import ctypes
        import _ssl
        path = None
        if getattr(_ssl, "__file__", None):
            try:
                with open("/proc/self/maps") as f:
                    for line in f:
                        p = line.split()[-1] if line.strip() else ""
                        if "/libssl.so" in p:
                            path = p
                            break
            except OSError:
                pass
        if not path:
            _LIB.append(None)
            return None
        lib = ctypes.CDLL(path)
        lib.SSL_CTX_ctrl.restype = ctypes.c_long
        lib.SSL_CTX_ctrl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
        _LIB.append(lib)
    return _LIB[0]

def _ctx_ptr(ctx):

    import ctypes
    return ctypes.c_void_p.from_address(id(ctx) + object.__basicsize__).value

def _ssl_ptr(sock):

    import ctypes
    obj = sock._sslobj
    return ctypes.c_void_p.from_address(id(obj) + object.__basicsize__ + ctypes.sizeof(ctypes.c_void_p)).value

def _bind(lib):
    import ctypes
    if not getattr(lib, "_la_bound", False):
        lib.SSL_get_SSL_CTX.restype, lib.SSL_get_SSL_CTX.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        lib.SSL_version.restype, lib.SSL_version.argtypes = ctypes.c_int, [ctypes.c_void_p]
        lib.SSL_get0_group_name.restype, lib.SSL_get0_group_name.argtypes = ctypes.c_char_p, [ctypes.c_void_p]
        lib._la_bound = True
    return lib

_SELF_TEST = r"""
import ssl, sys
sys.path.insert(0, sys.argv[1])
import gunicorn_tls as T
print("ok" if T._self_test() else "no", flush=True)
"""
_LAYOUT = []

def _handshake(server_ctx, client_ctx):

    server_ctx.set_psk_server_callback(lambda identity: b"lumen-aureum-self-test-0123456789", "la")
    client_ctx.set_psk_client_callback(lambda hint: ("la", b"lumen-aureum-self-test-0123456789"))
    bios = [ssl.MemoryBIO() for _ in range(4)]
    srv = server_ctx.wrap_bio(bios[0], bios[1], server_side=True)
    cli = client_ctx.wrap_bio(bios[2], bios[3], server_side=False, server_hostname="self-test.invalid")
    for _ in range(8):
        for side, out, into in ((cli, bios[3], bios[0]), (srv, bios[1], bios[2])):
            try:
                side.do_handshake()
            except ssl.SSLWantReadError:
                pass
            data = out.read()
            if data:
                into.write(data)
    if srv.version() != "TLSv1.3":
        raise ssl.SSLError("self-test handshake did not finish")
    return srv

def _self_test():

    import ctypes
    if sys.implementation.name != "cpython" or not sys.platform.startswith("linux") or ssl.OPENSSL_VERSION_INFO < (3, 5):
        return False
    lib = _libssl()
    if lib is None:
        return False
    _bind(lib)
    for want in HYBRIDS[:1] + ("secp384r1",):
        sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

        for c_, v_ in ((sctx, ssl.TLSVersion.TLSv1_2), (sctx, ssl.TLSVersion.TLSv1_3), (cctx, ssl.TLSVersion.TLSv1_3)):
            c_.minimum_version = v_
            p_ = _ctx_ptr(c_)
            if not p_ or lib.SSL_CTX_ctrl(p_, _SSL_CTRL_GET_MIN_PROTO_VERSION, 0, None) != int(v_):
                return False
        for c_, g_ in ((sctx, GROUPS), (cctx, want)):
            if lib.SSL_CTX_ctrl(_ctx_ptr(c_), _SSL_CTRL_SET_GROUPS_LIST, 0, ctypes.c_char_p(g_.encode())) != 1:
                return False
        srv = _handshake(sctx, cctx)
        p = _ssl_ptr(srv)
        if not p or lib.SSL_get_SSL_CTX(p) != _ctx_ptr(sctx) or lib.SSL_version(p) != 0x0304:
            return False
        if (lib.SSL_get0_group_name(p) or b"").decode("ascii", "replace") != want:
            return False
    return True

def layout_ok():

    if not _LAYOUT:
        ok = False
        if (sys.implementation.name == "cpython" and sys.platform.startswith("linux")
                and ssl.OPENSSL_VERSION_INFO >= (3, 5) and _libssl() is not None):
            import subprocess
            from pathlib import Path
            try:
                r = subprocess.run([sys.executable, "-I", "-c", _SELF_TEST, str(Path(__file__).resolve().parent)],
                                   capture_output=True, text=True, timeout=30)
                ok = r.returncode == 0 and r.stdout.strip() == "ok"
            except (OSError, subprocess.SubprocessError):
                ok = False
            if not ok:
                print("HTTPS: the self-test of the key exchange list failed on this Python, so OpenSSL's own defaults "
                      "apply (TLS 1.3 only still holds) and Require post-quantum connections can't be held here.",
                      file=sys.stderr, flush=True)
        _LAYOUT.append(ok)
    return _LAYOUT[0]

def connection_group(environ):

    sock = (environ or {}).get("gunicorn.socket")
    if not isinstance(sock, ssl.SSLSocket):
        return None
    try:
        if hasattr(sock, "group"):
            g = sock.group()
            return str(g) if g else None
        if not layout_ok():
            return None
        lib = _libssl()
        if lib is None:
            return None
        _bind(lib)
        p = _ssl_ptr(sock)
        if not p or lib.SSL_version(p) != 0x0304:
            return None
        g = lib.SSL_get0_group_name(p)
        return g.decode("ascii", "replace") if g else None
    except (OSError, AttributeError, ValueError):
        return None

def connection_is_pq(environ):

    g = connection_group(environ)
    return None if g is None else g in HYBRIDS

def _ctypes_set_groups(ctx, groups):

    if sys.implementation.name != "cpython" or not sys.platform.startswith("linux") or ssl.OPENSSL_VERSION_INFO < (3, 5):
        return False
    try:
        import ctypes
        lib = _libssl()
        if lib is None or not layout_ok():
            return False
        p = _ctx_ptr(ctx)
        if not p or lib.SSL_CTX_ctrl(p, _SSL_CTRL_GET_MIN_PROTO_VERSION, 0, None) != int(ctx.minimum_version):
            return False
        return lib.SSL_CTX_ctrl(p, _SSL_CTRL_SET_GROUPS_LIST, 0, ctypes.c_char_p(groups.encode("ascii"))) == 1
    except (OSError, AttributeError, ValueError):
        return False

def set_groups(ctx, groups):

    if hasattr(ctx, "set_groups"):
        try:
            ctx.set_groups(groups)
            return True
        except (ValueError, ssl.SSLError):
            return False
    return _ctypes_set_groups(ctx, groups)

def groups_supported():

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    return set_groups(ctx, GROUPS_PQ_ONLY)

def harden(ctx, pq_only=None):

    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    pq_only = require_pq() if pq_only is None else pq_only
    if not set_groups(ctx, GROUPS_PQ_ONLY if pq_only else GROUPS):
        if pq_only not in _WARNED:
            _WARNED.append(pq_only)
            print("HTTPS: this Python or OpenSSL can't be given a key exchange list, so OpenSSL's own defaults apply "
                  "(TLS 1.3 only still holds)" + ("; Require post-quantum connections can't be held here." if pq_only
                                                  else "."), file=sys.stderr, flush=True)
    return ctx

def on_starting(server):

    layout_ok()

def ssl_context(config, default_ssl_context_factory):
    return harden(default_ssl_context_factory())

