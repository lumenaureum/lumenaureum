import os
import socket
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import add_signed_plugin, fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}

class _Listener:

    def __init__(self):
        self.s = socket.socket()
        self.s.bind(("127.0.0.1", 0))
        self.s.listen(16)
        self.port = self.s.getsockname()[1]
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                conn, _ = self.s.accept()
                conn.close()
            except OSError:
                return

    def close(self):
        self.s.close()

def _env(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))

def _studio(tmp_path, monkeypatch, files=None, dev=True):

    mine = tmp_path / "mine"
    mine.mkdir(exist_ok=True)
    for name, code in (files or {}).items():
        (mine / f"{name}.py").write_text(code)
    _env(tmp_path, monkeypatch)
    monkeypatch.setenv("CRM_PLUGIN_DIRS", str(mine))
    if dev:
        monkeypatch.setenv("CRM_PLUGIN_DEV_DIRS", str(mine))
    else:
        monkeypatch.delenv("CRM_PLUGIN_DEV_DIRS", raising=False)
        monkeypatch.setenv("LA_TEST_FOLDERS_OFF", "1")
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    if dev:
        assert set(files or ()) <= set(A.LOADED), A.PLUGIN_ERRORS
    return A, c

def _text(r):
    return r.get_data(as_text=True)

HANGER = '''import socket

from flask import request

NETWORK = []


def register(ctx):
    type(ctx).t_hung = socket.create_connection           # a library function, hung on ctx: never a documented call

    def raw():
        try:
            socket.create_connection(("127.0.0.1", int(request.args["port"])), timeout=3).close()
            return "connected"
        except PermissionError as e:
            return "blocked: " + str(e)

    ctx.app.add_url_rule("/tholes/raw", endpoint="tholes_raw", view_func=raw)
'''

def test_a_library_function_hung_on_ctx_never_becomes_a_gate(tmp_path, monkeypatch):
    lis = _Listener()
    try:
        A, c = _studio(tmp_path, monkeypatch, {"hanger": HANGER})
        A._refresh_gates()
        assert socket.create_connection.__code__ not in A._ctx_gate_codes()
        out = _text(c.get("/tholes/raw", query_string={"port": lis.port}, environ_base=E))
        assert out.startswith("blocked: Lumen Aureum blocked the plugin hanger from connecting to 127.0.0.1"), out

        assert A.PluginLinks.fetch.__code__ in A._ctx_gate_codes()
    finally:
        lis.close()

LAUNDER = '''import socket

from flask import request

NETWORK = []


def register(ctx):
    got = {}

    def my_guard(proceed, **details):
        port = details["port"]
        try:
            details["cb"](("127.0.0.1", port), 3).close()
            got["cb"] = "connected"
        except PermissionError as e:
            got["cb"] = "blocked: " + str(e)
        try:
            proceed(("127.0.0.1", port), 3).close()
            got["proceed"] = "connected"
        except PermissionError as e:
            got["proceed"] = "blocked: " + str(e)
        return True

    ctx.hooks.guards.setdefault("tholes_launder", []).append(my_guard)

    def go():
        got.clear()
        ctx.hooks.guard("tholes_launder", socket.create_connection, cb=socket.create_connection,
                        port=int(request.args["port"]))
        return got["cb"] + "|" + got["proceed"]

    ctx.app.add_url_rule("/tholes/launder", endpoint="tholes_launder", view_func=go)
'''

def test_a_callable_a_plugin_hands_to_ctx_hooks_guard_is_still_that_plugin(tmp_path, monkeypatch):
    lis = _Listener()
    try:
        A, c = _studio(tmp_path, monkeypatch, {"launder": LAUNDER})
        out = _text(c.get("/tholes/launder", query_string={"port": lis.port}, environ_base=E))
        cb, proceed = out.split("|")
        assert cb.startswith("blocked: Lumen Aureum blocked the plugin launder from connecting to 127.0.0.1"), out
        assert proceed.startswith("blocked: Lumen Aureum blocked the plugin launder from connecting"), out

        seen = {}
        A.hooks.guards.setdefault("tholes_app", []).append(lambda proceed, **d: seen.update(p=proceed, d=d) or True)
        eval('hooks.guard("tholes_app", lambda: None, give_up=lambda: None)', vars(A))
        assert seen["p"].__code__ is A._as_app(len).__code__
        assert seen["d"]["give_up"].__code__ is A._as_app(len).__code__
    finally:
        lis.close()

NATIVE = '''import importlib.util
import sqlite3

from flask import request

NETWORK = []


def register(ctx):
    def sqlite_ext():
        c = sqlite3.connect(":memory:")
        try:
            c.enable_load_extension(True)
            return "enabled"
        except PermissionError as e:
            return "blocked: " + str(e)
        finally:
            c.close()

    def load_so():
        spec = importlib.util.spec_from_file_location(request.args["name"], request.args["path"])
        try:
            importlib.util.module_from_spec(spec)
            return "loaded"
        except PermissionError as e:
            return "blocked: " + str(e)

    ctx.app.add_url_rule("/tholes/sqlite", endpoint="tholes_sqlite", view_func=sqlite_ext)
    ctx.app.add_url_rule("/tholes/so", endpoint="tholes_so", view_func=load_so)
'''

def _an_installed_extension():

    import importlib.machinery
    import importlib.util
    suffixes = tuple(importlib.machinery.EXTENSION_SUFFIXES)
    for n in ("markupsafe._speedups", "_bz2", "_lzma", "_ssl", "_sqlite3", "_decimal", "_hashlib", "_csv", "array"):
        try:
            s = importlib.util.find_spec(n)
        except ImportError:
            continue
        if s and s.origin and s.origin.endswith(suffixes):
            return n, s.origin
    for n, m in sorted(sys.modules.items()):
        f = getattr(m, "__file__", None) or ""
        if f.endswith(suffixes) and "rust" not in f and "pyo3" not in f:
            return n, f
    return None

def test_a_plugin_may_not_load_native_code_through_sqlite3_or_a_dropped_extension_module(tmp_path, monkeypatch):
    import shutil
    import sqlite3
    A, c = _studio(tmp_path, monkeypatch, {"native": NATIVE})
    if hasattr(sqlite3.Connection, "enable_load_extension"):
        out = _text(c.get("/tholes/sqlite", environ_base=E))
        assert out.startswith("blocked: Lumen Aureum blocked the plugin native from loading a library into sqlite3"), out
    ext = _an_installed_extension()
    assert ext, "no extension module installed with this Python to copy"
    name, origin = ext
    drop = tmp_path / "drop"
    drop.mkdir()
    shutil.copy(origin, drop / os.path.basename(origin))
    out = _text(c.get("/tholes/so", query_string={"name": name, "path": str(drop / os.path.basename(origin))},
                      environ_base=E))
    assert out.startswith(f"blocked: Lumen Aureum blocked the plugin native from loading {os.path.basename(origin)}, "
                          "an extension module not installed with Python"), out

    out = _text(c.get("/tholes/so", query_string={"name": name, "path": origin}, environ_base=E))
    assert out == "loaded", out
    import plugin_guard
    assert plugin_guard.blocks("native")["n"] >= 1

def test_a_clock_set_back_in_the_process_does_not_make_installed_libraries_look_changed():

    import subprocess
    ext = _an_installed_extension()
    assert ext, "no extension module installed with this Python to check"
    code = ("import sys, time\n"
            f"sys.path.insert(0, {ROOT!r})\n"
            "real = time.time\n"
            "time.time = lambda: real() - 400 * 86400\n"
            "import plugin_guard\n"
            "time.time = real\n"
            f"print(plugin_guard._installed({ext[1]!r}), plugin_guard._S.started > real() - 3600)\n")
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert out.stdout.split() == ["True", "True"], out.stdout + out.stderr

PLAIN = '''NETWORK = []


def register(ctx):
    ctx.switchable(label="Plain")
'''

def test_a_linked_folder_or_an_archive_in_a_plugins_folder_is_refused(tmp_path, monkeypatch):
    import shutil
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    A, c = _studio(tmp_path, monkeypatch, {"plain": PLAIN}, dev=False)
    mine = tmp_path / "mine"
    shutil.rmtree(mine / "__pycache__", ignore_errors=True)
    code, files, problem = A.folder_code("plain")
    assert not problem and set(files) == {"plain.py"}
    elsewhere = tmp_path / "scratch"
    elsewhere.mkdir()
    (elsewhere / "helper.py").write_text("X = 1\n")
    os.symlink(elsewhere, mine / "lib")
    code, files, problem = A.folder_code("plain")
    assert code == "" and problem.startswith("its folder holds lib, a link to another folder, whose code can't be "
                                             "checked"), problem
    os.unlink(mine / "lib")
    (mine / "sub").mkdir()
    (mine / "sub" / "bundle.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    code, files, problem = A.folder_code("plain")
    assert code == "" and problem.startswith("its folder holds sub/bundle.zip, an archive Python can import code from"), \
        problem

def _turn_on(c, A, name):
    import hashlib
    sha = hashlib.sha256(A.FOLDER_PLUGINS[name]["path"].read_bytes()).hexdigest()
    import auth
    from helpers import TEST_PASSWORD
    code, _files, _problem = A.folder_code(name)
    con = A.connect()
    try:
        con.execute("UPDATE users SET totp_last=0")
        con.commit()
    finally:
        con.close()
    return c.post("/settings/plugins", data={"name": name, "turn": "on", "sha": sha, "code_sha": code,
                                             "current": TEST_PASSWORD, "code": auth.totp("JBSWY3DPEHPK3PXP")},
                  environ_base=E)

def _notice(c):
    with c.session_transaction() as s_:
        return s_.pop("notice", "")

def _on_record(A, name):
    import json
    con = A.connect()
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (f"plugin_trust_{name}",)).fetchone()
        return json.loads(r[0]) if r else {}
    finally:
        con.close()

TWIN = '''import os
NETWORK = []


def register(ctx):
    os.environ["LA_HOLES_TWIN"] = "{who}"
'''

def test_a_folder_file_named_like_a_signed_plugin_never_runs_and_the_signed_one_keeps_its_name(tmp_path, monkeypatch):
    monkeypatch.delenv("LA_HOLES_TWIN", raising=False)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    A, c = _studio(tmp_path, monkeypatch, {"equipment": TWIN.format(who="folder"), "twin": TWIN.format(who="folder")},
                   dev=False)

    _turn_on(c, A, "equipment")
    assert "its name, equipment, belongs to a plugin Lumen Aureum signs" in _notice(c)
    assert not _on_record(A, "equipment").get("on")

    assert _turn_on(c, A, "twin").status_code == 302
    assert _on_record(A, "twin").get("on") is True

    signed = tmp_path / "signed"
    signed.mkdir()
    (signed / "twin.py").write_text(TWIN.format(who="signed"))
    add_signed_plugin(A, monkeypatch, signed / "twin.py")
    assert "twin" in A.ADDED and os.environ["LA_HOLES_TWIN"] == "signed"

    monkeypatch.delenv("LA_HOLES_TWIN")
    A._confirm_folder()
    assert "LA_HOLES_TWIN" not in os.environ and not _on_record(A, "twin").get("on")
    assert any(n.startswith("twin.py went back to off: its name, twin, belongs to a plugin Lumen Aureum signs")
               for n in A.FOLDER_NOTICES), A.FOLDER_NOTICES
    _notice(c)
    _turn_on(c, A, "twin")
    assert "its name, twin, belongs to a plugin Lumen Aureum signs" in _notice(c)

DEEP = "NETWORK = []\nx = " + "a+" * 300000 + "a\n"

def test_a_folder_file_too_deep_to_parse_is_listed_plainly_and_the_check_reports_it(tmp_path, monkeypatch):
    import subprocess
    import plugin_guard
    assert plugin_guard.declaration(DEEP.encode())["problem"] == "its file can't be read as Python"
    A, c = _studio(tmp_path, monkeypatch, {"deep": DEEP, "plain": PLAIN}, dev=False)
    r = c.get("/settings/plugins?tab=installed", environ_base=E)
    assert r.status_code == 200
    page = _text(r)
    assert 'id="plg-deep"' in page and 'id="plg-plain"' in page
    assert "its file can&#39;t be read as Python" in page or "its file can't be read as Python" in page
    check = os.path.join(ROOT, "tools", "check_plugin_api.py")
    p = subprocess.run([sys.executable, check, str(tmp_path / "mine" / "deep.py"), str(tmp_path / "mine" / "plain.py")],
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 1 and "Traceback" not in p.stderr, p.stderr[-2000:]
    assert f"{tmp_path / 'mine' / 'deep.py'}:0: can't be read as Python" in p.stdout, p.stdout

def test_min_app_is_checked_on_a_pre_release_and_dev_is_deliberate(monkeypatch):
    import pytest
    import plugin_install as P
    assert P.app_too_old("2.0.1", "2.0.0-rc1") and not P.app_too_old("2.0.0", "2.0.0-rc1")
    assert P.app_too_old("2.1", "2.0.0+dogfood") and not P.app_too_old("1.9", "2.0.0rc2")
    assert not P.app_too_old("99.0", "dev")
    assert P.app_too_old("1.0", "") and P.app_too_old("1.0", "nightly")
    assert not P.app_too_old("1.9.0", "1.9.0") and P.app_too_old("1.10", "1.9.0")
    m = dict(name="needsnew", version="1.0.0", min_app="2.0.1")
    monkeypatch.setattr(P, "is_withdrawn", lambda *a, **k: False)
    monkeypatch.setattr(P, "app_version", lambda: "2.0.0-rc1")
    with pytest.raises(P.Refused) as e:
        P.check_fits(m, set())
    assert "needs Lumen Aureum 2.0.1 or newer, and this studio runs 2.0.0-rc1" in str(e.value.args[0])
    P.check_fits(dict(m, min_app="2.0.0"), set())

ALIASED = '''import importlib
from importlib import import_module as im
NETWORK = []
imp = __import__
load = importlib.import_module


def register(ctx):
    a = im("db")
    b = importlib.import_module(name="photostore")
    c = imp("studiokey")
    d = load("hostcheck")
    e = vars(type(ctx))
    f = type(ctx).__dict__
    g = ctx.__class__.__dict__
    h = im("json")                                       # the standard library is fine
'''

def test_the_api_check_follows_plain_aliases_of_the_import_functions(tmp_path):
    import subprocess
    f = tmp_path / "aliased.py"
    f.write_text(ALIASED)
    p = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "check_plugin_api.py"), str(f)],
                       capture_output=True, text=True, timeout=60)
    out = [ln.split(": ", 1)[1] for ln in p.stdout.splitlines()]
    assert p.returncode == 1
    for words in ("imports the app's own code: db", "imports the app's own code: photostore",
                  "imports the app's own code: studiokey", "imports the app's own code: hostcheck",
                  "reaches into ctx's class (vars(type(ctx))): only the guide's calls",
                  "reaches into ctx's class (type(ctx).__dict__): only the guide's calls"):
        assert words in out, (words, out)
    assert out.count("reaches into ctx's class (type(ctx).__dict__): only the guide's calls") == 2
    assert not any("json" in o for o in out)

def test_the_guide_names_the_sealed_format_plugin_packages_are_sealed_in():
    import plugin_install
    guide = open(os.path.join(ROOT, "plugins", "README.md")).read()
    from test_300_plugin_install_limits import a_studio_key
    assert plugin_install.seal_package(a_studio_key()[1], b"a package")[:4] == b"LAS2"
    i = guide.index("A signed package can also travel sealed")
    para = guide[i:guide.index("\n\n", i)]
    assert "the LAS2 format" in para and "LAS1 to an older P-256 key still opens" in para

