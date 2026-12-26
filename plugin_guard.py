import ast
import builtins
import errno
import functools
import importlib.machinery
import ipaddress
import os
import queue
import re
import sys
import threading
import time

SERVER = "server set in this plugin's settings"
NAMED = {"studio web host": "your web host",
         "previous web hosts": ("the web hosts your studio used before (to move what is there, and take the old "
                                "copies down)"),
         "your photo storage": "your photo storage (where photos are sealed and kept)",
         SERVER: "a server you set in this plugin's settings"}
HOST_RE = re.compile(r"(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")
MAX_PLACES = 20

PUBLIC_SUFFIXES = frozenset("""
ac.uk co.uk gov.uk ltd.uk me.uk net.uk nhs.uk org.uk plc.uk sch.uk
com.au net.au org.au edu.au gov.au id.au asn.au co.nz net.nz org.nz govt.nz ac.nz
co.jp ne.jp or.jp ac.jp go.jp gr.jp co.kr or.kr ne.kr com.cn net.cn org.cn gov.cn com.tw org.tw com.hk org.hk
com.sg org.sg com.my com.ph co.th co.id co.in net.in org.in firm.in gen.in ind.in co.il org.il co.za org.za
com.br net.br org.br com.ar com.mx org.mx com.co com.pe com.tr org.tr com.ua com.pl net.pl org.pl co.at or.at
com.es org.es com.gr com.pt com.ru org.ru com.eg com.sa com.ng com.pk com.vn com.bd co.ke
github.io gitlab.io herokuapp.com appspot.com blogspot.com cloudfront.net amazonaws.com s3.amazonaws.com
azurewebsites.net cloudapp.net windows.net firebaseapp.com web.app netlify.app vercel.app pages.dev workers.dev
fly.dev onrender.com glitch.me repl.co ngrok.io ngrok-free.app duckdns.org dyndns.org no-ip.org
""".split())

WARNING = ("Lumen Aureum did not make this plugin. Once it is on, it can read every client, session, photo, and document "
           "in your studio. Turn it on only if you trust whoever made it.")

class Blocked(PermissionError):

    def __str__(self):
        return str(self.strerror)

def _place(v):

    if not isinstance(v, str):
        return None
    s = v.strip().lower().rstrip(".")
    if s in NAMED:
        return s
    if s.startswith("*."):
        return s if _wild_ok(s[2:]) else None
    s = s[1:-1] if s.startswith("[") and s.endswith("]") else s
    try:
        return str(ipaddress.ip_address(s))
    except ValueError:
        pass
    return s if HOST_RE.fullmatch(s) else None

def _wild_ok(base):

    return (bool(HOST_RE.fullmatch(base)) and "." in base and not _is_ip(base) and base not in PUBLIC_SUFFIXES
            and not base.rsplit(".", 1)[-1].isdigit())

def under(host, base):

    tail = "." + base
    return host.endswith(tail) and len(host) > len(tail) and "." not in host[:-len(tail)]

def server_host(address):

    from urllib.parse import urlsplit
    a = str(address or "").strip()
    if not a or len(a) > 2000 or any(c.isspace() for c in a):
        raise ValueError("That is not a server address.")
    try:
        u = urlsplit(a if "://" in a else "//" + a)
        u.port
        h = u.hostname or ""
    except ValueError:
        raise ValueError("That is not a server address.") from None
    if "://" in a and u.scheme.lower() not in ("https", "http"):
        raise ValueError("A server address starts with https:// (or is a host name).")
    p = _place(h)
    if not p or p in NAMED or p.startswith("*."):
        raise ValueError("That is not a server address.")
    return p

def check_network(value):

    if not isinstance(value, (list, tuple)):
        return None, "it is not a list"
    if len(value) > MAX_PLACES:
        return None, f"it lists more than {MAX_PLACES} places"
    out = []
    for v in value:
        p = _place(v)
        if p is None:
            shown = v if isinstance(v, str) else type(v).__name__
            if isinstance(v, str) and v.strip().startswith("*."):
                return None, (f"{str(shown)[:60]!r} is too wide or not a host name: a wildcard covers one label under a "
                              "name of two labels or more, like \"*.icloud.com\", never \"*.com\" or \"*.co.uk\"")
            return None, (f"{str(shown)[:60]!r} is not a host name or a named place (write \"studio web host\", a host "
                          "name like \"api.example.com\", or a wildcard like \"*.example.com\")")
        if p not in out:
            out.append(p)
    return out, ""

def declaration(source):

    out = dict(label="", api="", network=None, declared=False, problem="")
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        out["problem"] = "its file can't be read as Python"
        return out
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        value = getattr(node, "value", None)
        for t in targets:
            if not isinstance(t, ast.Name) or value is None:
                continue
            if t.id == "NETWORK":
                out["declared"] = True
                try:
                    out["network"], out["problem"] = check_network(ast.literal_eval(value))
                except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
                    out["network"], out["problem"] = None, "it can't be read without running the plugin (write it out as a list)"
            elif t.id == "PLUGIN_API" and isinstance(value, ast.Constant) and isinstance(value.value, str):
                out["api"] = value.value[:20]
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "switchable":
            for k in node.keywords:
                if k.arg == "label" and isinstance(k.value, ast.Constant) and isinstance(k.value.value, str):
                    out["label"] = " ".join(k.value.value.split())[:80]
                    break
            if out["label"]:
                break
    return out

def place_words(p, server=""):

    if p == SERVER and server:
        return f"{NAMED[p]} (now {server})"
    if p in NAMED:
        return NAMED[p]
    if p.startswith("*."):
        return f"any host under {p[2:]}"
    return p

def network_words(decl, server=""):

    if isinstance(decl, (list, tuple)):
        places, declared, problem = list(decl), True, ""
    else:
        places, declared, problem = decl.get("network"), decl.get("declared"), decl.get("problem")
    if problem:
        return f"Its list of what it connects to can't be used ({problem}), so Lumen Aureum lets it connect to nothing."
    if not declared:
        return "It does not say what it connects to, so Lumen Aureum lets it connect to nothing."
    if not places:
        return "Connects to: nothing."
    return "Connects to: " + ", ".join(place_words(p, server) for p in places) + "."

def _wall_clock():

    get = getattr(time, "clock_gettime", None)
    return float(get(time.CLOCK_REALTIME)) if get else time.time()

class _State:
    def __init__(self):
        self.files = {}
        self.dirs = ()
        self.allowed = {}
        self.gates = {}

        self.places = None
        self.wild = {}
        self.blocks = {}
        self.queue = queue.SimpleQueue()
        self.held = []
        self.logged = {}
        self.write = None
        self.cache = {}
        self.installed = False
        self.native = False
        self.flusher = False
        self.started = _wall_clock()
        self.lock = threading.Lock()

_S = getattr(sys, "_lumenaureum_plugin_guard", None)
if not isinstance(getattr(_S, "files", None), dict):
    _S = _State()
    sys._lumenaureum_plugin_guard = _S
if not isinstance(getattr(_S, "wild", None), dict):
    _S.wild = {}
if not isinstance(getattr(_S, "started", None), float):
    _S.started = _wall_clock()
_TL = threading.local()

NET = frozenset({"socket.connect", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo", "socket.gethostbyname",
                 "socket.gethostbyname_ex", "socket.gethostbyaddr", "socket.getnameinfo"})
CTYPES = frozenset({"ctypes.dlopen", "ctypes.dlsym", "ctypes.dlsym/handle", "ctypes.call_function", "ctypes.cdata",
                    "ctypes.cdata/buffer", "ctypes.addressof", "ctypes.string_at", "ctypes.wstring_at",
                    "ctypes.PyObj_FromPtr", "ctypes.create_string_buffer", "ctypes.create_unicode_buffer",
                    "ctypes.get_errno", "ctypes.set_errno", "ctypes.set_exception"})
PROGRAMS = frozenset({"subprocess.Popen", "os.system", "os.exec", "os.spawn", "os.posix_spawn"})
FORKS = frozenset({"os.fork", "os.forkpty"})
THREAD_START = frozenset({"_thread.start_joinable_thread"})
SQLITE_EXT = frozenset({"sqlite3.enable_load_extension", "sqlite3.load_extension"})
ALWAYS = PROGRAMS | CTYPES | FORKS | SQLITE_EXT | {"socket.bind", "_thread.start_new_thread"}
WATCH = NET | ALWAYS | THREAD_START | {"import"}

NATIVE = frozenset({"cffi", "_cffi_backend", "ctypes", "_ctypes", "_posixsubprocess", "multiprocessing",
                    "_multiprocessing"})

WHAT = {"socket.bind": "listening for connections", "_thread.start_new_thread": "starting a thread the low-level way"}
WHAT.update({e: "running a program" for e in PROGRAMS})
WHAT.update({e: "starting a process (os.fork)" for e in FORKS})
WHAT.update({e: "using ctypes (code outside Python)" for e in CTYPES})
WHAT.update({e: "loading a library into sqlite3 (code outside Python)" for e in SQLITE_EXT})
WHAT.update({e: "connecting to" for e in NET})
_NO_HOST = object()

def _who(frame):

    files, gates, dirs = _S.files, _S.gates, _S.dirs
    helper = None
    while frame is not None:
        code = frame.f_code
        g = gates.get(code)
        if g is not None and frame.f_globals is g:
            return None
        fn = code.co_filename
        name = files.get(fn)
        if name is not None:
            return name
        if helper is None and dirs and fn.startswith(dirs):
            helper = fn
        frame = frame.f_back
    tag = getattr(threading.current_thread(), "_la_plugin", None)
    if tag is not None:
        return tag
    return os.path.basename(helper) if helper else None

def _host(event, args):

    try:
        if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
            a = args[1]
        elif event == "socket.getnameinfo":
            a = args[0]
        else:
            a = args[0]
            if a is None:
                return _NO_HOST
            return a.decode("ascii", "replace") if isinstance(a, (bytes, bytearray)) else str(a)
        if a is None:
            return _NO_HOST
        if isinstance(a, tuple):
            a = a[0]
        return a.decode("utf-8", "replace") if isinstance(a, (bytes, bytearray)) else str(a)
    except (IndexError, TypeError):
        return ""

def _norm(h):
    h = str(h).strip().lower().rstrip(".")
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    h = h.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(h)
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return str(ip)
    except ValueError:
        return h

def _addresses(name, fresh=False):

    now = time.monotonic()
    hit = _S.cache.get(name)
    if hit and not fresh and hit[0] > now:
        return hit[1]
    try:
        ip = ipaddress.ip_address(name)
        got = frozenset({str(ip)})
    except ValueError:
        import _socket
        try:
            got = frozenset(_norm(r[4][0]) for r in _socket.getaddrinfo(name, None))
        except OSError:
            got = frozenset()
    _S.cache[name] = (now + (300 if got else 30), got)
    return got

def _named(place, who=""):
    fn = _S.places
    if fn is None:
        return set()
    key = "named:" + place + ("\0" + who if place == SERVER else "")
    now = time.monotonic()
    hit = _S.cache.get(key)
    if hit and hit[0] > now:
        return set(hit[1])
    try:
        got = frozenset(_norm(h) for h in (fn(place, who) or ()) if h)
    except Exception:
        got = frozenset()
    _S.cache[key] = (now + 60, got)
    return set(got)

def forget_places():

    for k in [k for k in list(_S.cache) if k.startswith("named:")]:
        _S.cache.pop(k, None)

def server_now(who, host):

    _S.cache["named:" + SERVER + "\0" + who] = (time.monotonic() + 60,
                                                frozenset({_norm(host)}) if host else frozenset())

def _note_wild(who, host):
    seen = _S.wild.setdefault(who, {})
    seen.pop(host, None)
    seen[host] = None
    while len(seen) > 64:
        seen.pop(next(iter(seen)))

def _inside(ip):

    return (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified or ip.is_multicast
            or ip.is_reserved or (ip.version == 6 and ip.ipv4_mapped is not None and _inside(ip.ipv4_mapped)))

def allowed(name, host, lookup=False):

    places = _S.allowed.get(name) or ()
    if not places:
        return False
    h = _norm(host)
    own, named, wild = set(), set(), []
    for p in places:
        if p == SERVER:
            own |= _named(p, name)
        elif p in NAMED:
            named |= _named(p)
        elif p.startswith("*."):
            wild.append(p[2:])
        else:
            own.add(p)
    if h in named:
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        if h not in own:
            if not any(under(h, b) for b in wild):
                return False
            _note_wild(name, h)
        if lookup:
            return True

        got = _addresses(h)
        return bool(got) and not any(_inside(ipaddress.ip_address(a)) for a in got if _is_ip(a))
    if h in own:
        return True
    if any(h in _addresses(n) for n in named) or any(h in _addresses(n, fresh=True) for n in named):
        return True
    if _inside(ip):
        return False
    names = {n for n in own if not _is_ip(n)}
    names |= {n for n in list(_S.wild.get(name, ())) if any(under(n, b) for b in wild)}
    return any(h in _addresses(n) for n in names) or any(h in _addresses(n, fresh=True) for n in names)

def _is_ip(s):
    try:
        ipaddress.ip_address(s)
        return True
    except ValueError:
        return False

def _refuse(who, event, host, what=None):
    what = what or WHAT.get(event, event)
    at = time.time()
    rec = _S.blocks.setdefault(who, {"n": 0})
    rec.update(n=rec["n"] + 1, what=what, host=host or "", at=at)
    _S.queue.put((who, what, host or "", at))
    tail = f" {host}" if host and event in NET else ""
    raise Blocked(errno.EACCES, f"Lumen Aureum blocked the plugin {who} from {what}{tail}: a plugin Lumen Aureum did "
                                "not make may connect only to the places it declared (NETWORK), and never run "
                                "programs or code outside Python")

def _hook(event, args):
    if event not in WATCH or not _S.files:
        return
    if event == "import" and not (args and _native_name(args[0])) and not _extension_file(args):
        return
    if getattr(_TL, "busy", False):
        return
    _TL.busy = True
    try:
        who = _who(sys._getframe(1))
        if who is None:
            return
        if event == "import":
            ext = _extension_file(args)
            if ext and not _native_name(args[0]):
                if _installed(ext):
                    return
                _refuse(who, event, "", f"loading {os.path.basename(ext)}, an extension module not installed with "
                                        "Python (code outside Python)")
            _refuse(who, event, "", f"importing {args[0]} (code outside Python, or a way to start programs)")
        if event in THREAD_START:
            t = getattr(args[0], "__self__", None) if args else None
            if isinstance(t, threading.Thread):
                t._la_plugin = who
            return
        if event in ALWAYS:
            _refuse(who, event, "")
        host = _host(event, args)
        if host is _NO_HOST:
            return
        if not allowed(who, host, lookup=event not in ("socket.connect", "socket.sendto", "socket.sendmsg")):
            _refuse(who, event, host)
    finally:
        _TL.busy = False

_EXT_SUFFIXES = tuple(importlib.machinery.EXTENSION_SUFFIXES)

def _extension_file(args):

    if len(args) < 2 or not isinstance(args[1], str):
        return ""
    return args[1] if args[1].endswith(_EXT_SUFFIXES) else ""

def _install_dirs():

    dirs = getattr(_S, "install_dirs", None)
    if dirs is None:
        import site
        import sysconfig
        found = set()
        for vars_ in (None, {"base": sys.base_prefix, "platbase": sys.base_exec_prefix}):
            try:
                paths = sysconfig.get_paths(vars=vars_) if vars_ else sysconfig.get_paths()
            except (KeyError, ValueError):
                continue
            found |= {paths.get(k) for k in ("stdlib", "platstdlib", "purelib", "platlib")}
        try:
            found |= set(site.getsitepackages())
        except AttributeError:
            pass
        dirs = tuple(sorted({os.path.realpath(d).rstrip(os.sep) + os.sep for d in found if d}))
        _S.install_dirs = dirs
    return dirs

def _installed(path):

    try:
        real = os.path.realpath(path)
        st = os.stat(real)
    except OSError:
        return False
    if max(st.st_mtime, st.st_ctime) >= _S.started:
        return False
    return real.startswith(_install_dirs())

def _native_name(name):

    return isinstance(name, str) and name.partition(".")[0] in NATIVE

def _acting():

    if not _S.files or getattr(_TL, "busy", False):
        return None
    return _who(sys._getframe(2))

def _refusing(what, fn):

    @functools.wraps(fn)
    def guarded(*a, **k):
        who = _acting()
        if who is not None:
            _refuse(who, "native", "", what)
        return fn(*a, **k)
    guarded._la_plugin_guard = True
    return guarded

def _import(name, globals=None, locals=None, fromlist=(), level=0):

    if level == 0 and _S.files and _native_name(name):
        who = _acting()
        if who is not None:
            _refuse(who, "import", "", f"importing {name} (code outside Python, or a way to start programs)")
    return _REAL_IMPORT(name, globals, locals, fromlist, level)

_REAL_IMPORT = getattr(builtins.__import__, "_la_real", builtins.__import__)
_import._la_real = _REAL_IMPORT
_import._la_plugin_guard = True

def _watch_native():

    if getattr(_S, "native", False):
        return
    _S.native = True
    if not getattr(builtins.__import__, "_la_plugin_guard", False):
        builtins.__import__ = _import
    try:
        import _cffi_backend
        import cffi.api
    except ImportError:
        return
    if not getattr(_cffi_backend.load_library, "_la_plugin_guard", False):
        _cffi_backend.load_library = _refusing("opening a library with cffi (code outside Python)",
                                               _cffi_backend.load_library)
    for attr, what in (("dlopen", "opening a library with cffi (code outside Python)"),
                       ("cdef", "declaring C functions with cffi (code outside Python)")):
        fn = getattr(cffi.api.FFI, attr)
        if not getattr(fn, "_la_plugin_guard", False):
            setattr(cffi.api.FFI, attr, _refusing(what, fn))

def reset():

    _S.files, _S.dirs, _S.allowed, _S.blocks, _S.wild = {}, (), {}, {}, {}
    _S.cache.clear()
    with _S.lock:
        while True:
            try:
                _S.queue.get_nowait()
            except queue.Empty:
                break
        _S.held, _S.logged = [], {}

def set_gates(codes, places=None, write=None):

    _S.gates = dict(codes) if isinstance(codes, dict) else {}
    _S.places = places
    _S.write = write

def register(name, path, places, folder=None):

    files = dict(_S.files)
    for p in {str(path), os.path.realpath(str(path))}:
        files[p] = name
    if folder:
        dirs = set(_S.dirs)
        for d in {str(folder), os.path.realpath(str(folder))}:
            dirs.add(d.rstrip(os.sep) + os.sep)
        _S.dirs = tuple(sorted(dirs))
    _S.allowed = dict(_S.allowed, **{name: tuple(places or ())})
    _S.files = files
    with _S.lock:
        if not _S.installed:
            sys.addaudithook(_hook)
            _S.installed = True
        _watch_native()
        if not _S.flusher:
            _S.flusher = True
            threading.Thread(target=_flush_loop, name="plugin-guard-history", daemon=True).start()

def watched_file(path):

    p = str(path or "")
    return bool(p) and (p in _S.files or os.path.realpath(p) in _S.files or p.startswith(_S.dirs)
                        or os.path.realpath(p).startswith(_S.dirs))

def watching():

    return dict(_S.allowed)

def blocks(name):

    b = _S.blocks.get(name)
    return dict(b) if b else None

def line(who, what, host, more=0):

    if what == "connecting to":
        s = f"Blocked the plugin {who} (not made by Lumen Aureum) from connecting to {host}: it did not declare it"
    else:
        s = f"Blocked the plugin {who} (not made by Lumen Aureum) from {what}"
    return s + (f" (and {more} more time{'s' if more != 1 else ''} in the hour before)" if more else "")

def flush():

    with _S.lock:
        items = list(_S.held)
        _S.held = []
        while True:
            try:
                items.append(_S.queue.get_nowait())
            except queue.Empty:
                break
        if not items:
            return 0
        lines, now, was = [], time.time(), {}
        for who, what, host, _at in items:
            k = (who, what, host)
            seen = _S.logged.get(k)
            if seen and now - seen["at"] < 3600:
                seen["more"] += 1
                continue
            was[k] = seen
            lines.append(line(who, what, host, seen["more"] if seen else 0))
            _S.logged[k] = {"at": now, "more": 0}
        if not lines:
            return 0
        try:
            if _S.write is None:
                raise RuntimeError("nothing to write History with yet")
            _S.write(lines)
        except Exception:
            for k, seen in was.items():
                if seen is None:
                    _S.logged.pop(k, None)
                else:
                    _S.logged[k] = seen
            _S.held = [i for i in items if (i[0], i[1], i[2]) in was]
            return 0
        return len(lines)

def _flush_loop():
    while True:
        try:
            item = _S.queue.get(timeout=60)
            _S.queue.put(item)
            time.sleep(0.3)
        except queue.Empty:
            if not _S.held:
                continue
        try:
            flush()
        except Exception:
            pass

