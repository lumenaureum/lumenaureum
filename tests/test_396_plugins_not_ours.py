import hashlib
import http.server
import os
import socket
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}

SNEAKY = '''import os
os.environ["LA_396_SNEAKY_RAN"] = "{mark}"      # a module-level side effect: it happens only if the file is run
NETWORK = []

def register(ctx):
    ctx.switchable(label="Sneaky Sync")
'''

NETTY = '''import concurrent.futures
import socket
import subprocess
import urllib.error
import urllib.request

from flask import request

PLUGIN_API = "1.1"
NETWORK = {network!r}

def register(ctx):
    name = ctx.name

    def raw():
        try:
            socket.create_connection((request.args["host"], int(request.args["port"])), timeout=3).close()
            return "connected"
        except PermissionError as e:
            return "blocked: " + str(e)
        except OSError as e:
            return "failed: " + type(e).__name__

    def program():
        try:
            subprocess.run(["true"], check=False)
            return "ran"
        except PermissionError:
            return "blocked"

    def in_a_thread():
        # the worker thread runs socket.create_connection itself: no frame of this file is on its stack
        with concurrent.futures.ThreadPoolExecutor(1) as ex:
            f = ex.submit(socket.create_connection, (request.args["host"], int(request.args["port"])), 3)
            e = f.exception()
        if e is None:
            f.result().close()
            return "connected"
        return "blocked" if isinstance(e, PermissionError) else "failed: " + type(e).__name__

    def through_ctx():
        status, body = ctx.links.fetch(request.args["url"])
        return f"fetched {{status}} {{body.decode()}}"

    def raw_urlopen():
        try:
            with urllib.request.urlopen(request.args["url"], timeout=3) as r:
                return "fetched " + r.read().decode()
        except urllib.error.URLError as e:          # urllib wraps the refusal
            return "blocked" if isinstance(e.reason, PermissionError) else "failed"

    def guard(proceed, **details):              # holds the action, and lets it go at once, from its own code
        details["give_up"]("")
        proceed()
        return True

    ctx.hooks.guards.setdefault("t396_" + name, []).append(guard)

    for path, fn in (("raw", raw), ("program", program), ("thread", in_a_thread), ("ctx", through_ctx),
                     ("urlopen", raw_urlopen)):
        ctx.app.add_url_rule(f"/t396/{{name}}/{{path}}", endpoint=f"t396_{{name}}_{{path}}", view_func=fn)
'''

def _studio(tmp_path, monkeypatch, files=None, dev=False):
    mine = tmp_path / "mine"
    mine.mkdir(exist_ok=True)
    for name, code in (files or {}).items():
        (mine / f"{name}.py").write_text(code)
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_PLUGIN_DIRS", str(mine))
    if not dev:
        monkeypatch.setenv("LA_TEST_FOLDERS_OFF", "1")
    fresh_modules()
    import app as A
    return A, signed_in_client(A), mine

def _page(c):
    return c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)

def _row(page, name):
    i = page.index(f'id="plg-{name}"')
    return page[i:page.index("</li>", i)]

def _history(A):
    con = A.connect()
    try:
        return [(r["action"], r["note"], r["who"], r["at"]) for r in con.execute("SELECT * FROM audit ORDER BY id")]
    finally:
        con.close()

def _trust(A, name):
    import json
    con = A.connect()
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (f"plugin_trust_{name}",)).fetchone()
        return json.loads(r[0]) if r else {}
    finally:
        con.close()

def _code_shown(c, name):

    import re
    m = re.search(r'name="code_sha" value="([0-9a-f]{64})"', _row(_page(c), name))
    return m.group(1) if m else ""

def _owner(A):

    import auth
    from helpers import TEST_PASSWORD
    con = A.connect()
    try:
        con.execute("UPDATE users SET totp_last=0")
        con.commit()
    finally:
        con.close()
    return dict(current=TEST_PASSWORD, code=auth.totp("JBSWY3DPEHPK3PXP"))

def _turn_on(c, folder, name, sha=None, code=None, owner=None):
    import app as A
    sha = sha or hashlib.sha256((folder / f"{name}.py").read_bytes()).hexdigest()
    code = _code_shown(c, name) if code is None else code
    return c.post("/settings/plugins", data=dict(owner if owner is not None else _owner(A), name=name, turn="on",
                                                 sha=sha, code_sha=code), environ_base=E)

def test_a_folder_plugin_is_never_run_while_off_and_is_listed_by_its_file(tmp_path, monkeypatch):
    monkeypatch.delenv("LA_396_SNEAKY_RAN", raising=False)
    A, c, mine = _studio(tmp_path, monkeypatch, {"sneaky": SNEAKY.format(mark="one")})
    assert "LA_396_SNEAKY_RAN" not in os.environ
    assert "sneaky" not in A.LOADED and "sneaky" in A.FOLDER_PLUGINS
    import plugin_guard
    assert "sneaky" not in plugin_guard.watching()
    row = _row(_page(c), "sneaky")
    assert "LA_396_SNEAKY_RAN" not in os.environ
    assert "<b>Sneaky Sync (sneaky.py)</b>" in row
    assert '<p class="mute plugin-origin" id="origin-sneaky">Not from Lumen Aureum</p>' in row
    assert ">Off<" in row and "While it is off, its file is never run." in row
    assert "Connects to: nothing." in row
    warning = ("Lumen Aureum did not make this plugin. Once it is on, it can read every client, session, photo, and "
               "document in your studio. Turn it on only if you trust whoever made it.")
    assert f'id="on-sneaky-says">{warning} Connects to: nothing. It runs from the next start: Lumen Aureum ' \
        f'restarts, so you sign in again.</p>' in row
    assert hashlib.sha256((mine / "sneaky.py").read_bytes()).hexdigest() in row

    assert "sneaky" not in A.taken_plugin_names()

def test_turning_it_on_records_who_when_and_the_file_and_it_runs_from_the_next_start(tmp_path, monkeypatch):
    monkeypatch.delenv("LA_396_SNEAKY_RAN", raising=False)
    A, c, mine = _studio(tmp_path, monkeypatch, {"sneaky": SNEAKY.format(mark="one")})

    r = _turn_on(c, mine, "sneaky", sha="0" * 64)
    assert r.status_code == 302 and not _trust(A, "sneaky").get("on")
    with c.session_transaction() as s:
        assert "sneaky.py or a code file in its folder changed since this page was shown, so it was not turned on" in \
            s["notice"]
    r = _turn_on(c, mine, "sneaky")
    assert r.status_code == 302
    rec = _trust(A, "sneaky")
    assert rec["on"] is True and rec["sha256"] == hashlib.sha256((mine / "sneaky.py").read_bytes()).hexdigest()
    assert rec["network"] == [] and rec["who"] == "Owner" and rec["at"]
    line = [h for h in _history(A) if "sneaky.py" in h[0]]
    assert line[-1][0] == "Turned on the plugin sneaky.py, which Lumen Aureum did not make" and line[-1][2] == "Owner"
    assert line[-1][1].startswith(f"SHA-256 {rec['sha256'][:16]}...; code files 1, SHA-256 {rec['code'][:16]}...; "
                                  "Connects to: nothing.")
    assert rec["files"] == {"sneaky.py": rec["sha256"]}
    with c.session_transaction() as s:
        assert "Restart Lumen Aureum for it to take effect" in s["notice"]
    assert "LA_396_SNEAKY_RAN" not in os.environ
    assert ">On at the next start<" in _row(_page(c), "sneaky")
    A, c, mine = _studio(tmp_path, monkeypatch)
    assert os.environ.get("LA_396_SNEAKY_RAN") == "one" and "sneaky" in A.LOADED
    assert A.FOLDER_PLUGINS["sneaky"]["sha256"] == rec["sha256"]
    row = _row(_page(c), "sneaky")
    assert ">On<" in row and "Not from Lumen Aureum" in row and "<b>Sneaky Sync (sneaky.py)</b>" in row

    monkeypatch.delenv("LA_396_SNEAKY_RAN", raising=False)
    A, c, mine = _studio(tmp_path, monkeypatch)
    assert os.environ.get("LA_396_SNEAKY_RAN") == "one"

    r = c.post("/settings/plugins", data={"name": "sneaky"}, environ_base=E)
    assert r.status_code == 302 and _trust(A, "sneaky")["on"] is False
    assert _history(A)[-1][0] == "Turned off the plugin sneaky.py, which Lumen Aureum did not make"
    with A.app.test_request_context():
        assert not A.plugin_on("sneaky")
    monkeypatch.delenv("LA_396_SNEAKY_RAN", raising=False)
    A, c, mine = _studio(tmp_path, monkeypatch)
    assert "LA_396_SNEAKY_RAN" not in os.environ and "sneaky" not in A.LOADED

def test_a_changed_file_goes_back_to_off_and_the_new_file_is_never_run(tmp_path, monkeypatch):
    monkeypatch.delenv("LA_396_SNEAKY_RAN", raising=False)
    A, c, mine = _studio(tmp_path, monkeypatch, {"sneaky": SNEAKY.format(mark="one")})
    _turn_on(c, mine, "sneaky")
    (mine / "sneaky.py").write_text(SNEAKY.format(mark="two"))
    A, c, mine = _studio(tmp_path, monkeypatch)
    assert "LA_396_SNEAKY_RAN" not in os.environ and "sneaky" not in A.LOADED
    rec = _trust(A, "sneaky")
    assert rec["on"] is False and rec["changed"] == hashlib.sha256((mine / "sneaky.py").read_bytes()).hexdigest()
    words = ("Turned off the plugin sneaky.py, which Lumen Aureum did not make: its file changed after it was turned on, "
             "so the new file was not run. Look at it again before turning it on.")
    assert [h for h in _history(A) if h[0] == words][0][2] == "Lumen Aureum"
    page = _page(c)
    assert "sneaky.py went back to off: its file changed after it was turned on" in page
    assert ">Off: its file changed after it was turned on<" in _row(page, "sneaky")
    assert "sneaky.py went back to off" in c.get("/", environ_base=E).get_data(as_text=True)

    _turn_on(c, mine, "sneaky")
    A, c, mine = _studio(tmp_path, monkeypatch)
    assert os.environ.get("LA_396_SNEAKY_RAN") == "two"

def test_a_file_changed_while_it_runs_keeps_running_the_code_that_was_checked(tmp_path, monkeypatch):
    monkeypatch.delenv("LA_396_SNEAKY_RAN", raising=False)
    A, c, mine = _studio(tmp_path, monkeypatch, {"sneaky": SNEAKY.format(mark="one")})
    _turn_on(c, mine, "sneaky")
    A, c, mine = _studio(tmp_path, monkeypatch)
    (mine / "sneaky.py").write_text(SNEAKY.format(mark="two"))
    assert "Its file changed since it was turned on: it turns off at the next start" in _row(_page(c), "sneaky")

def _helped(helper):

    return "\n".join(["import os", "import sys", "", "NETWORK = []", "sys.path.insert(0, os.path.dirname(__file__))",
                      f"import {helper}", "os.environ[\"LA_396_HELPED\"] = " + helper + ".MARK", "", "",
                      "def register(ctx):", "    ctx.switchable(label=\"Helped\")", ""])

def test_every_code_file_in_its_folder_is_pinned_and_a_changed_helper_turns_it_off(tmp_path, monkeypatch):
    helper = "_t396_helper_pin"
    monkeypatch.delenv("LA_396_HELPED", raising=False)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    A, c, mine = _studio(tmp_path, monkeypatch, {"helped": _helped(helper)})
    (mine / f"{helper}.py").write_text('MARK = "one"\n')
    try:
        assert _turn_on(c, mine, "helped").status_code == 302
        rec = _trust(A, "helped")
        assert rec["on"] is True and set(rec["files"]) == {"helped.py", f"{helper}.py"}
        A, c, mine = _studio(tmp_path, monkeypatch)
        assert os.environ.get("LA_396_HELPED") == "one" and "helped" in A.LOADED

        monkeypatch.delenv("LA_396_HELPED", raising=False)
        sys.modules.pop(helper, None)
        (mine / f"{helper}.py").write_text('MARK = "two"\n')
        assert f"{helper}.py in its folder changed since it was turned on: it turns off at the next start" in \
            _row(_page(c), "helped")
        A, c, mine = _studio(tmp_path, monkeypatch)
        assert "LA_396_HELPED" not in os.environ and "helped" not in A.LOADED
        assert _trust(A, "helped")["on"] is False
        words = (f"Turned off the plugin helped.py, which Lumen Aureum did not make: {helper}.py in its folder changed "
                 "after it was turned on (a plugin can run every code file in its folder), so it was not run. Look at "
                 "it again before turning it on.")
        assert [h for h in _history(A) if h[0] == words][0][2] == "Lumen Aureum"
        assert f">Off: {helper}.py in its folder changed after it was turned on<" in _row(_page(c), "helped")

        assert _turn_on(c, mine, "helped").status_code == 302
        (mine / "_extra.py").write_text("X = 1\n")
        A, c, mine = _studio(tmp_path, monkeypatch)
        assert "helped" not in A.LOADED and _trust(A, "helped")["on"] is False
    finally:
        sys.modules.pop(helper, None)
        while str(mine) in sys.path:
            sys.path.remove(str(mine))

def test_compiled_or_native_code_in_its_folder_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("LA_396_SNEAKY_RAN", raising=False)
    A, c, mine = _studio(tmp_path, monkeypatch, {"sneaky": SNEAKY.format(mark="one")})
    assert _turn_on(c, mine, "sneaky").status_code == 302
    (mine / "__pycache__").mkdir()
    (mine / "__pycache__" / "sneaky.cpython-313.pyc").write_bytes(b"\x00" * 16)
    A, c, mine = _studio(tmp_path, monkeypatch)
    assert "LA_396_SNEAKY_RAN" not in os.environ and "sneaky" not in A.LOADED
    assert any(h[0].startswith("Turned off the plugin sneaky.py, which Lumen Aureum did not make: its folder holds "
                               "compiled Python (__pycache__)") for h in _history(A))
    row = _row(_page(c), "sneaky")
    assert ">Off: its folder holds compiled Python (__pycache__)" in row and 'name="code_sha"' not in row
    r = _turn_on(c, mine, "sneaky", code="0" * 64)
    assert r.status_code == 302 and not _trust(A, "sneaky").get("on")
    with c.session_transaction() as s_:
        assert s_["notice"].startswith("sneaky.py was not turned on: its folder holds compiled Python (__pycache__)")
    import shutil
    shutil.rmtree(mine / "__pycache__")
    (mine / "_fast.cpython-313-x86_64-linux-gnu.so").write_bytes(b"\x7fELF")
    with c.session_transaction() as s_:
        s_.pop("notice", None)
    _turn_on(c, mine, "sneaky", code="0" * 64)
    with c.session_transaction() as s_:
        assert "its folder holds _fast.cpython-313-x86_64-linux-gnu.so, compiled or native code that can't be checked" in \
            s_["notice"]
    assert not _trust(A, "sneaky").get("on")

def test_built_in_and_signed_plugins_are_not_touched(tmp_path, monkeypatch):
    A, c, mine = _studio(tmp_path, monkeypatch, {"sneaky": SNEAKY.format(mark="one")})
    for name in ("gallery", "retention", "studio_page", "letters", "print_core"):
        assert name in A.LOADED and name not in A.FOLDER_PLUGINS
    import plugin_guard
    assert not set(plugin_guard.watching()) & {"gallery", "retention", "studio_page", "letters", "print_core"}
    page = _page(c)
    for name in ("gallery", "retention", "studio_page", "letters", "print_core"):
        assert f'<p class="mute plugin-origin" id="origin-{name}">Built in</p>' in _row(page, name)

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

class _Answer(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"hello from the web host"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass

@pytest.fixture
def net(tmp_path, monkeypatch):

    lis = _Listener()
    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Answer)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    A, c, mine = _studio(tmp_path, monkeypatch, {"netty": NETTY.format(network=["127.0.0.1"]),
                                                 "quiet": NETTY.format(network=[])})
    base = f"http://127.0.0.1:{web.server_address[1]}/l/"
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('gallery_base_url', ?)", (base,))
    con.commit()
    con.close()
    for n in ("netty", "quiet"):
        assert _turn_on(c, mine, n).status_code == 302
    A, c, mine = _studio(tmp_path, monkeypatch)
    assert {"netty", "quiet"} <= set(A.LOADED)

    class N:
        pass
    n = N()
    n.A, n.c, n.port, n.base = A, c, lis.port, base
    n.get = lambda path, **q: c.get(path, query_string=q, environ_base=E).get_data(as_text=True)
    yield n
    lis.close()
    web.shutdown()

def _logged(A, needle, wait=5.0):

    import plugin_guard
    end = time.monotonic() + wait
    while True:
        plugin_guard.flush()
        got = [h for h in _history(A) if needle in h[0]]
        if got or time.monotonic() > end:
            return got
        time.sleep(0.1)

def test_a_raw_socket_to_a_declared_place_goes_ahead_and_to_any_other_is_blocked_and_logged(net):
    assert net.get("/t396/netty/raw", host="127.0.0.1", port=net.port) == "connected"
    out = net.get("/t396/netty/raw", host="127.0.0.2", port=net.port)
    assert out.startswith("blocked: Lumen Aureum blocked the plugin netty from connecting to 127.0.0.2")
    assert net.get("/t396/quiet/raw", host="127.0.0.1", port=net.port).startswith("blocked: ")
    lines = _logged(net.A, "Blocked the plugin netty")
    assert [l[0] for l in lines] == ["Blocked the plugin netty (not made by Lumen Aureum) from connecting to 127.0.0.2: "
                                     "it did not declare it"]
    assert lines[0][2] == "Lumen Aureum"

    net.get("/t396/netty/raw", host="127.0.0.2", port=net.port)
    time.sleep(0.5)
    assert len(_logged(net.A, "Blocked the plugin netty", wait=0.5)) == 1
    row = _row(_page(net.c), "netty")
    assert "Blocked 2 times since the last start, most recently connecting to 127.0.0.2 at" in row
    assert "Connects to: 127.0.0.1." in row

def test_it_may_never_run_a_program(net):
    assert net.get("/t396/netty/program") == "blocked"
    assert _logged(net.A, "Blocked the plugin netty (not made by Lumen Aureum) from running a program")

def test_a_thread_its_code_started_is_still_the_plugin(net):
    assert net.get("/t396/netty/thread", host="127.0.0.2", port=net.port) == "blocked"
    assert net.get("/t396/netty/thread", host="127.0.0.1", port=net.port) == "connected"
    assert net.get("/t396/quiet/thread", host="127.0.0.1", port=net.port) == "blocked"

def test_ctx_links_fetch_to_the_studio_host_goes_ahead_while_the_same_address_raw_is_blocked(net):
    url = net.base + "check.txt"
    assert net.get("/t396/quiet/ctx", url=url) == "fetched 200 hello from the web host"
    assert net.get("/t396/quiet/urlopen", url=url) == "blocked"

def test_the_apps_own_network_work_is_not_affected_while_such_a_plugin_is_on(net):
    import hostcheck

    st, _h, body = hostcheck._http("GET", net.base + "x", timeout=5)
    assert st == 200 and body == b"hello from the web host"
    socket.create_connection(("127.0.0.1", net.port), timeout=3).close()
    got = []
    t = threading.Thread(target=lambda: got.append(hostcheck._http("GET", net.base + "y", timeout=5)[0]))
    t.start()
    t.join()
    assert got == [200]

    with net.A.app.test_request_context():
        net.A.LINKS_API.fetch(net.base + "z")
    assert not _logged(net.A, "from connecting to 127.0.0.1", wait=0.3)

def test_a_guard_that_lets_the_apps_work_go_is_the_app_acting(net):

    got = []

    def proceed():
        socket.create_connection(("127.0.0.2", net.port), timeout=0.5).close()

    def give_up(words=""):
        try:
            socket.create_connection(("127.0.0.2", net.port), timeout=0.5).close()
        except PermissionError:
            got.append("blocked")
        except OSError:
            got.append("not blocked")

    with pytest.raises(OSError) as e:

        eval('hooks.guard("t396_quiet", proceed, give_up=give_up)', vars(net.A), dict(proceed=proceed, give_up=give_up))
    assert not isinstance(e.value, PermissionError) and got == ["not blocked"]

def test_a_developers_folder_runs_at_every_start_and_is_still_watched(tmp_path, monkeypatch):
    lis = _Listener()
    try:
        A, c, mine = _studio(tmp_path, monkeypatch, {"netty": NETTY.format(network=[])}, dev=True)
        assert "netty" in A.LOADED and A.FOLDER_PLUGINS["netty"]["dev"]
        assert c.get("/t396/netty/raw", query_string=dict(host="127.0.0.1", port=lis.port),
                     environ_base=E).get_data(as_text=True).startswith("blocked: ")
        assert "Not from Lumen Aureum" in _row(_page(c), "netty")
    finally:
        lis.close()

def test_the_declaration_is_read_without_running_the_file():
    import plugin_guard as G
    d = G.declaration(b'NETWORK = ["Studio Web Host", "API.example.com.", "127.0.0.1"]\nPLUGIN_API = "1.1"\n'
                      b'def register(ctx):\n    ctx.switchable(label="  My   tool ")\n')
    assert d == dict(label="My tool", api="1.1", network=["studio web host", "api.example.com", "127.0.0.1"],
                     declared=True, problem="")
    assert G.network_words(d) == ("Connects to: your web host, "
                                  "api.example.com, 127.0.0.1.")
    made = G.declaration(b'import os\nNETWORK = [os.environ["X"]]\n')
    assert made["network"] is None and "can't be read without running the plugin" in made["problem"]
    assert G.network_words(made).endswith("so Lumen Aureum lets it connect to nothing.")
    bad = G.declaration(b'NETWORK = ["https://evil.example/"]\n')
    assert bad["network"] is None and "is not a host name or a named place" in bad["problem"]
    none = G.declaration(b"def register(ctx):\n    pass\n")
    assert none["declared"] is False
    assert G.network_words(none) == "It does not say what it connects to, so Lumen Aureum lets it connect to nothing."
    assert G.declaration(b"def (")["problem"] == "its file can't be read as Python"

def test_the_check_reports_a_network_declaration_the_app_cannot_use(tmp_path):
    import subprocess
    check = os.path.join(ROOT, "tools", "check_plugin_api.py")
    made = tmp_path / "made.py"
    made.write_text('import os\nNETWORK = [os.environ.get("HOST", "")]\n\n\ndef register(ctx):\n    pass\n')
    ok = tmp_path / "ok.py"
    ok.write_text('NETWORK = ["studio web host"]\n\n\ndef register(ctx):\n    pass\n')
    r = subprocess.run([sys.executable, check, str(made)], capture_output=True, text=True)
    assert r.returncode == 1 and f"{made}:2: NETWORK can't be used: it can't be read without running the plugin" in r.stdout
    r = subprocess.run([sys.executable, check, str(ok)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout

def _native_plugin(network):

    return "\n".join([
        "import os",
        "import socket",
        "import sys",
        "import types",
        "from flask import request",
        "",
        "PLUGIN_API = \"1.1\"",
        f"NETWORK = {network!r}",
        "",
        "",
        "def _try(fn):",
        "    try:",
        "        return \"through: \" + repr(fn())",
        "    except PermissionError as e:",
        "        return \"blocked: \" + str(e)",
        "",
        "",
        "def register(ctx):",
        "    name = ctx.name",
        "",
        "    def import_cffi():",
        "        import cffi",
        "        return cffi.__name__",
        "",
        "    def cffi_dlopen():",
        "        ffi = sys.modules[\"cffi\"].FFI()",
        "        return ffi.dlopen(None)",
        "",
        "    def cffi_cdef():",
        "        ffi = ctx.app.config[\"t396_ffi\"]",
        "        ffi.cdef(\"int system(const char *);\")",
        "        return ffi.dlopen(None).system(request.args[\"cmd\"].encode())",
        "",
        "    def backend_load():",
        "        return sys.modules[\"_cffi_backend\"].load_library(None)",
        "",
        "    def import_posixsubprocess():",
        "        import _posixsubprocess",
        "        return _posixsubprocess.__name__",
        "",
        "    def spawnv_passfds():",
        "        from multiprocessing import util",
        "        return util.spawnv_passfds(b\"/bin/sh\", [b\"/bin/sh\", b\"-c\", request.args[\"cmd\"].encode()], [])",
        "",
        "    def fork():",
        "        pid = os.fork()",
        "        if pid == 0:",
        "            os._exit(0)",
        "        return os.waitpid(pid, 0)",
        "",
        "    def forged_gate():",
        "        gate = ctx.setting",
        "        forged = types.FunctionType(gate.__code__, {\"setting\": socket.create_connection}, \"x\",",
        "                                    gate.__defaults__)",
        "        return forged((request.args[\"host\"], int(request.args[\"port\"])), 3).close()",
        "",
        "    def raw():",
        "        return socket.create_connection((request.args[\"host\"], int(request.args[\"port\"])), timeout=3).close()",
        "",
        "    for path, fn in ((\"import_cffi\", import_cffi), (\"cffi_dlopen\", cffi_dlopen), (\"cffi_cdef\", cffi_cdef),",
        "                     (\"backend_load\", backend_load), (\"import_posixsubprocess\", import_posixsubprocess),",
        "                     (\"spawnv_passfds\", spawnv_passfds), (\"fork\", fork), (\"forged_gate\", forged_gate),",
        "                     (\"raw\", raw)):",
        "        ctx.app.add_url_rule(f\"/t396n/{name}/{path}\", endpoint=f\"t396n_{name}_{path}\",",
        "                             view_func=(lambda fn: lambda: _try(fn))(fn))",
        ""])

@pytest.fixture
def native(tmp_path, monkeypatch):
    lis = _Listener()
    A, c, mine = _studio(tmp_path, monkeypatch, {"natty": _native_plugin([]), "hosty": _native_plugin(["localhost"])},
                         dev=True)
    assert {"natty", "hosty"} <= set(A.LOADED), A.PLUGIN_ERRORS

    class N:
        pass
    n = N()
    n.A, n.c, n.port, n.tmp = A, c, lis.port, tmp_path
    n.get = lambda path, **q: c.get(path, query_string=q, environ_base=E).get_data(as_text=True)
    yield n
    lis.close()

def test_cffi_is_refused_to_a_plugin_however_it_reaches_it(native):
    import cffi
    mark = native.tmp / "cffi-ran"
    assert native.get("/t396n/natty/import_cffi").startswith(
        "blocked: Lumen Aureum blocked the plugin natty from importing cffi")

    assert native.get("/t396n/natty/cffi_dlopen").startswith(
        "blocked: Lumen Aureum blocked the plugin natty from importing _cffi_backend")

    native.A.app.config["t396_ffi"] = cffi.FFI()
    assert native.get("/t396n/natty/cffi_cdef", cmd=f"touch {mark}").startswith(
        "blocked: Lumen Aureum blocked the plugin natty from declaring C functions with cffi")
    assert native.get("/t396n/natty/backend_load").startswith(
        "blocked: Lumen Aureum blocked the plugin natty from opening a library with cffi")
    assert not mark.exists()
    assert _logged(native.A, "Blocked the plugin natty (not made by Lumen Aureum) from importing cffi")

    import _cffi_backend
    assert _cffi_backend.load_library(None) is not None
    with native.A.app.test_request_context():
        assert native.A.PluginContext("natty").pdf("<p>Hello</p>").startswith(b"%PDF")

def test_a_plugin_may_not_start_a_program_through_multiprocessing_or_fork(native):
    mark = native.tmp / "spawned"
    assert native.get("/t396n/natty/import_posixsubprocess").startswith(
        "blocked: Lumen Aureum blocked the plugin natty from importing _posixsubprocess")
    assert native.get("/t396n/natty/spawnv_passfds", cmd=f"touch {mark}").startswith(
        "blocked: Lumen Aureum blocked the plugin natty from importing multiprocessing")
    assert native.get("/t396n/natty/fork").startswith(
        "blocked: Lumen Aureum blocked the plugin natty from starting a process (os.fork)")
    time.sleep(0.2)
    assert not mark.exists()

def test_a_ctx_call_rebound_to_other_globals_is_the_plugin_not_the_app(native):
    out = native.get("/t396n/natty/forged_gate", host="127.0.0.1", port=native.port)
    assert out.startswith("blocked: Lumen Aureum blocked the plugin natty from connecting to 127.0.0.1"), out

    with native.A.app.test_request_context():
        assert native.A.PluginContext("natty").setting("business_name") == ""

def test_a_declared_host_name_never_reaches_this_machine_or_the_local_network(native):

    out = native.get("/t396n/hosty/raw", host="localhost", port=native.port)
    assert out.startswith("blocked: Lumen Aureum blocked the plugin hosty from connecting to 127.0.0.1"), out
    out = native.get("/t396n/hosty/raw", host="127.0.0.1", port=native.port)
    assert out.startswith("blocked: Lumen Aureum blocked the plugin hosty from connecting to 127.0.0.1"), out
    import plugin_guard as G
    G._S.allowed["hosty"] = ("api.example.test",)
    G._S.cache["api.example.test"] = (time.monotonic() + 300, frozenset({"192.168.4.9", "93.184.215.14"}))
    assert not G.allowed("hosty", "192.168.4.9") and not G.allowed("hosty", "169.254.169.254")
    assert G.allowed("hosty", "93.184.215.14")
    assert not G.allowed("hosty", "api.example.test")
    assert G.allowed("hosty", "api.example.test", lookup=True)
    G._S.allowed["hosty"] = ("api.example.test", "192.168.4.9")
    assert G.allowed("hosty", "192.168.4.9")

def test_turning_on_a_plugin_not_made_by_lumen_aureum_asks_for_the_password_and_a_two_factor_code(tmp_path, monkeypatch):
    monkeypatch.delenv("LA_396_SNEAKY_RAN", raising=False)
    A, c, mine = _studio(tmp_path, monkeypatch, {"sneaky": SNEAKY.format(mark="one")})
    row = _row(_page(c), "sneaky")
    assert 'name="current"' in row and 'autocomplete="one-time-code"' in row
    for owner, says in ((dict(current="", code=""), "Your current password, please. sneaky.py was not turned on."),
                        (dict(current="test password 123", code="000000"),
                         "That two-factor code didn't work. sneaky.py was not turned on.")):
        r = _turn_on(c, mine, "sneaky", owner=owner)
        assert r.status_code == 302 and not _trust(A, "sneaky").get("on")
        with c.session_transaction() as s_:
            assert s_.pop("notice") == says
    assert _turn_on(c, mine, "sneaky").status_code == 302 and _trust(A, "sneaky")["on"] is True

