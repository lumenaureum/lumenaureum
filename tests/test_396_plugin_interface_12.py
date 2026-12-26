import os
import socket
import sys
import threading
import time

import pytest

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

def _studio(tmp_path, monkeypatch, files=None):

    mine = tmp_path / "mine"
    mine.mkdir(exist_ok=True)
    for name, code in (files or {}).items():
        (mine / f"{name}.py").write_text(code)
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_PLUGIN_DIRS", str(mine))
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    assert set(files or ()) <= set(A.LOADED), A.PLUGIN_ERRORS
    return A, c

def _history(A):
    con = A.connect()
    try:
        return [r["action"] for r in con.execute("SELECT action FROM audit ORDER BY id")]
    finally:
        con.close()

def _blocked_lines(A, who):
    import plugin_guard
    plugin_guard.flush()
    return [h for h in _history(A) if h.startswith(f"Blocked the plugin {who} ")]

def _row(c, name):
    import html
    page = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
    i = page.index(f'id="plg-{name}"')
    return html.unescape(page[i:page.index("</li>", i)])

def _text(r):
    return r.get_data(as_text=True)

FILER = '''import photostore
from flask import request

PLUGIN_API = "1.2"
NETWORK = []


def register(ctx):
    name = ctx.name

    def keep():
        return ctx.files.keep(request.form["name"], request.form["data"].encode())

    def read():
        try:
            return ctx.files.read(request.args["ref"])
        except ValueError as e:
            return "refused: " + str(e)

    def info():
        return repr(ctx.files.info(request.args["ref"]))

    def delete():
        return repr(ctx.files.delete(request.form["ref"]))

    def direct():
        # the app's photo store called from the plugin's own code: sealing runs a program, which it may never do
        con = ctx.connect()
        try:
            photostore.keep(con, "receipt", "x.pdf", b"x", master_pub=request.args["pub"])
            return "kept"
        except PermissionError as e:
            return "blocked: " + str(e)
        finally:
            con.close()

    for path, fn, methods in (("keep", keep, ["POST"]), ("read", read, ["GET"]), ("info", info, ["GET"]),
                              ("delete", delete, ["POST"]), ("direct", direct, ["GET"])):
        ctx.app.add_url_rule(f"/t396f/{name}/{path}", endpoint=f"t396f_{name}_{path}", view_func=fn, methods=methods)
'''

def test_ctx_files_keeps_a_plugins_own_file_sealed_and_only_that_plugin_reads_or_deletes_it(tmp_path, monkeypatch):
    A, c = _studio(tmp_path, monkeypatch, {"filer": FILER, "other": FILER, "equipment": FILER})
    import photostore
    r = c.post("/t396f/filer/keep", data={"name": "scan.pdf", "data": "%PDF the scan"}, environ_base=E)
    assert r.status_code == 200, _text(r)
    ref = _text(r)
    con = A.connect()
    try:
        row = con.execute("SELECT * FROM photo_files WHERE id=?", (ref,)).fetchone()
        assert (row["session_id"], row["kind"], row["state"], row["name"]) == (None, "plugin:filer", "done", "scan.pdf")
        assert photostore.label_of(con, row) == "Plugin files - filer"
    finally:
        con.close()
    on_disk = photostore.path_of(ref).read_bytes()
    assert on_disk.startswith(b"LAP1") and b"the scan" not in on_disk
    assert photostore.key_path(ref).exists()
    assert _text(c.get("/t396f/filer/read", query_string={"ref": ref}, environ_base=E)) == "%PDF the scan"
    assert "'name': 'scan.pdf'" in _text(c.get("/t396f/filer/info", query_string={"ref": ref}, environ_base=E))

    assert _text(c.get("/t396f/other/read", query_string={"ref": ref}, environ_base=E)) == \
        "refused: No such file of this plugin's."
    assert _text(c.get("/t396f/other/info", query_string={"ref": ref}, environ_base=E)) == "None"
    assert _text(c.post("/t396f/other/delete", data={"ref": ref}, environ_base=E)) == "False"
    assert photostore.path_of(ref).exists()

    assert not _blocked_lines(A, "filer")
    assert _text(c.post("/t396f/filer/delete", data={"ref": ref}, environ_base=E)) == "True"
    assert not photostore.path_of(ref).exists() and not photostore.key_path(ref).exists()
    assert _text(c.get("/t396f/filer/info", query_string={"ref": ref}, environ_base=E)) == "None"

    from vault import keys as VK
    con = A.connect()
    try:
        pub = VK.master_pub(con)
    finally:
        con.close()
    out = _text(c.get("/t396f/filer/direct", query_string={"pub": pub}, environ_base=E))
    assert out.startswith("blocked: Lumen Aureum blocked the plugin filer from running a program"), out

def test_receipts_kept_before_ctx_files_are_the_equipment_plugins_own_files(tmp_path, monkeypatch):
    A, c = _studio(tmp_path, monkeypatch, {"equipment": FILER, "other": FILER})
    import photostore
    from vault import keys as VK
    con = A.connect()
    try:
        row = photostore.keep(con, "receipt", "receipt.pdf", b"%PDF receipt", master_pub=VK.master_pub(con),
                              label="Receipts")
    finally:
        con.close()
    ref = row["id"]
    assert _text(c.get("/t396f/equipment/read", query_string={"ref": ref}, environ_base=E)) == "%PDF receipt"
    assert _text(c.get("/t396f/other/read", query_string={"ref": ref}, environ_base=E)).startswith("refused: ")
    assert _text(c.post("/t396f/equipment/delete", data={"ref": ref}, environ_base=E)) == "True"
    assert not photostore.path_of(ref).exists()

def test_a_plugin_files_reference_is_checked_and_a_file_must_have_bytes(tmp_path, monkeypatch):
    A, c = _studio(tmp_path, monkeypatch)
    with A.app.app_context():
        f = A.PluginContext("filer").files
        for bad in ("../x", "", None, 7, "A" * 32):
            assert f.info(bad) is None and f.delete(bad) is False
            with pytest.raises(ValueError):
                f.read(bad)
        with pytest.raises(ValueError):
            f.keep("empty.txt", b"")
        with pytest.raises(TypeError):
            f.keep("text.txt", "not bytes")

SERVY = '''import socket
from flask import request

PLUGIN_API = "1.2"
NETWORK = {network!r}


def register(ctx):
    name = ctx.name

    def setsrv():
        try:
            host = ctx.network.set_server(request.args.get("use") or request.form.get("server", ""))
        except ValueError as e:
            return "refused: " + str(e)
        if request.args.get("port"):             # and reach it in the same request, before the request has saved
            socket.create_connection((host, int(request.args["port"])), timeout=3).close()
            return "set and connected " + host + " " + ctx.network.server()
        return "set " + host

    def clear():
        ctx.network.clear_server()
        return "cleared"

    def raw():
        try:
            socket.create_connection((request.args["host"], int(request.args["port"])), timeout=3).close()
            return "connected"
        except PermissionError as e:
            return "blocked: " + str(e)

    ctx.app.add_url_rule(f"/t396s/{{name}}/set", endpoint=f"t396s_{{name}}_set", view_func=setsrv,
                         methods=["GET", "POST"])
    ctx.app.add_url_rule(f"/t396s/{{name}}/clear", endpoint=f"t396s_{{name}}_clear", view_func=clear, methods=["POST"])
    ctx.app.add_url_rule(f"/t396s/{{name}}/raw", endpoint=f"t396s_{{name}}_raw", view_func=raw)
'''

@pytest.fixture
def servers(tmp_path, monkeypatch):
    lis = _Listener()
    A, c = _studio(tmp_path, monkeypatch, {"servy": SERVY.format(network=["server set in this plugin's settings"]),
                                           "plain": SERVY.format(network=[])})

    class N:
        pass
    n = N()
    n.A, n.c, n.port = A, c, lis.port
    n.raw = lambda who, host="127.0.0.1": _text(c.get(f"/t396s/{who}/raw", query_string={"host": host, "port": lis.port},
                                                        environ_base=E))
    yield n
    lis.close()

def test_the_owners_form_sets_the_server_the_plugin_may_then_reach_shown_and_in_history(servers):
    n = servers
    assert n.raw("servy").startswith("blocked: Lumen Aureum blocked the plugin servy from connecting to 127.0.0.1")
    assert "Connects to: a server you set in this plugin's settings." in _row(n.c, "servy")
    r = n.c.post("/t396s/servy/set", data={"server": "127.0.0.1"}, environ_base=E)
    assert _text(r) == "set 127.0.0.1"
    assert n.raw("servy") == "connected"
    assert n.raw("servy", "127.0.0.2").startswith("blocked: ")
    assert "a server you set in this plugin's settings (now 127.0.0.1)" in _row(n.c, "servy")
    assert "The plugin servy may connect to 127.0.0.1: the server set in its settings" in _history(n.A)
    with n.A.app.app_context():
        assert n.A.PluginContext("servy").network.server() == "127.0.0.1"

    r = n.c.post("/t396s/servy/set", data={"server": "https://dav.example.test:8443/remote.php/dav"}, environ_base=E)
    assert _text(r) == "set dav.example.test"
    assert n.raw("servy").startswith("blocked: ")

    r = n.c.post("/t396s/servy/set", query_string={"port": n.port}, data={"server": "127.0.0.1"}, environ_base=E)
    assert _text(r) == "set and connected 127.0.0.1 127.0.0.1"
    assert n.c.post("/t396s/servy/clear", environ_base=E).status_code == 200
    assert n.raw("servy").startswith("blocked: ")
    with n.A.app.app_context():
        assert n.A.PluginContext("servy").network.server() == ""
    assert any(h.startswith("The plugin servy no longer has a server set in its settings") for h in _history(n.A))

def test_the_server_is_refused_from_a_background_call_another_address_or_a_plugin_that_does_not_declare_it(servers):
    n = servers

    r = n.c.post("/t396s/servy/set", query_string={"use": "127.0.0.1"}, data={"server": "127.0.0.3"}, environ_base=E)
    assert _text(r).startswith("refused: A plugin's server is set only from its own settings form")

    r = n.c.get("/t396s/servy/set", query_string={"use": "127.0.0.1"}, environ_base=E)
    assert _text(r).startswith("refused: ")

    r = n.c.post("/t396s/plain/set", data={"server": "127.0.0.1"}, environ_base=E)
    assert _text(r) == ("refused: The plugin plain does not declare \"server set in this plugin's settings\" in "
                        "NETWORK.")

    got = []

    def bg():
        with n.A.app.app_context():
            try:
                n.A.PluginContext("servy").network.set_server("127.0.0.1")
                got.append("set")
            except ValueError as e:
                got.append(str(e))
    t = threading.Thread(target=bg)
    t.start()
    t.join()
    assert got == ["A plugin's server is set only from its own settings form, as the owner saves it."]

    with n.A.app.app_context():
        n.A.PluginContext("servy").x("INSERT INTO settings (key, value) VALUES (?, ?)",
                                     ("plugin_server_servy", '{"host": "127.0.0.1", "tag": "0"}'))
    assert n.raw("servy").startswith("blocked: ")
    assert "(now 127.0.0.1)" not in _row(n.c, "servy")

    r = n.c.post("/t396s/servy/set", data={"server": "ftp://x.example.test/"}, environ_base=E)
    assert _text(r).startswith("refused: ")
    with n.A.app.app_context():
        assert n.A.PluginContext("servy").network.server() == ""
    assert n.raw("servy").startswith("blocked: ")
    assert not any("may connect to" in h for h in _history(n.A))

def test_a_server_name_reaches_only_public_addresses():
    import plugin_guard as G
    G._S.allowed["servy2"] = (G.SERVER,)
    G._S.cache["named:" + G.SERVER + "\0servy2"] = (time.monotonic() + 300, frozenset({"dav.example.test"}))
    G._S.cache["dav.example.test"] = (time.monotonic() + 300, frozenset({"192.168.4.9"}))
    try:
        assert G.allowed("servy2", "dav.example.test", lookup=True)
        assert not G.allowed("servy2", "dav.example.test") and not G.allowed("servy2", "192.168.4.9")
        G._S.cache["dav.example.test"] = (time.monotonic() + 300, frozenset({"93.184.215.14"}))
        assert G.allowed("servy2", "dav.example.test") and G.allowed("servy2", "93.184.215.14")
        assert not G.allowed("servy2", "other.example.test", lookup=True)
    finally:
        G._S.allowed.pop("servy2", None)
        G.forget_places()

def test_a_one_label_wildcard_is_read_shown_and_never_wider_than_one_name():
    import plugin_guard as G
    d = G.declaration(b'NETWORK = ["*.iCloud.com", "caldav.icloud.com"]\n')
    assert d["network"] == ["*.icloud.com", "caldav.icloud.com"] and not d["problem"]
    assert G.network_words(d) == "Connects to: any host under icloud.com, caldav.icloud.com."
    for wide in ("*.com", "*.co.uk", "*.github.io", "*.amazonaws.com", "*.*.icloud.com", "*.10.0.0.1", "*.",
                 "**.icloud.com", "*icloud.com", "*.icloud.com/x"):
        bad = G.declaration(f"NETWORK = [{wide!r}]\n".encode())
        assert bad["network"] is None and bad["problem"], wide
    assert "too wide" in G.declaration(b'NETWORK = ["*.co.uk"]\n')["problem"]

def test_a_wildcard_reaches_one_label_under_its_name_and_public_addresses_only():
    import plugin_guard as G
    G._S.allowed["wildy"] = ("*.example.test",)
    now = time.monotonic() + 300
    G._S.cache["p12-caldav.example.test"] = (now, frozenset({"93.184.215.14"}))
    G._S.cache["inside.example.test"] = (now, frozenset({"10.1.2.3"}))
    try:
        assert G.allowed("wildy", "p12-caldav.example.test", lookup=True)
        assert G.allowed("wildy", "93.184.215.14")
        assert G.allowed("wildy", "p12-caldav.example.test")
        assert not G.allowed("wildy", "93.184.215.15")
        for no in ("example.test", "a.b.example.test", "example.test.evil", "xexample.test"):
            assert not G.allowed("wildy", no, lookup=True), no
        assert G.allowed("wildy", "inside.example.test", lookup=True)
        assert not G.allowed("wildy", "inside.example.test") and not G.allowed("wildy", "10.1.2.3")
    finally:
        G._S.allowed.pop("wildy", None)
        G._S.wild.pop("wildy", None)

def test_the_check_takes_a_wildcard_and_reports_one_too_wide(tmp_path):
    import subprocess
    check = os.path.join(ROOT, "tools", "check_plugin_api.py")
    ok = tmp_path / "ok.py"
    ok.write_text('NETWORK = ["*.icloud.com", "server set in this plugin\'s settings"]\n\n\ndef register(ctx):\n'
                  '    ctx.files.keep("a", b"a")\n    ctx.network.set_server("x")\n')
    wide = tmp_path / "wide.py"
    wide.write_text('NETWORK = ["*.com"]\n\n\ndef register(ctx):\n    pass\n')
    r = subprocess.run([sys.executable, check, str(ok)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
    r = subprocess.run([sys.executable, check, str(wide)], capture_output=True, text=True)
    assert r.returncode == 1 and "NETWORK can't be used: '*.com' is too wide" in r.stdout

def test_built_in_plugins_say_what_they_connect_to_on_their_rows(tmp_path, monkeypatch):
    A, c = _studio(tmp_path, monkeypatch)
    import plugin_guard
    assert not set(plugin_guard.watching()) & {"gallery", "retention", "studio_page", "letters", "print_core"}
    web = "your web host"
    before = "the web hosts your studio used before (to move what is there, and take the old copies down)"
    assert f"Connects to: {web}, {before}." in _row(c, "gallery")
    assert f"Connects to: {web}, {before}." in _row(c, "studio_page")
    assert f"Connects to: {web}." in _row(c, "print_core")
    assert "Connects to: your photo storage (where photos are sealed and kept)." in _row(c, "retention")
    assert "Connects to: nothing." in _row(c, "letters")

def test_the_named_places_are_the_studios_own_settings(tmp_path, monkeypatch):
    A, c = _studio(tmp_path, monkeypatch)
    from vault import web as VW
    cfg = VW.config()
    cfg["primary"] = {"type": "sftp", "host": "Store.example.net", "user": "u", "root": "/v"}
    cfg["secondary"] = {"type": "s3", "bucket": "keep", "access_key": "a", "secret_key": "s",
                        "endpoint": "https://s3.example.org"}
    cfg["gallery_hosts_prev"] = [{"type": "sftp", "host": "old.example.com", "user": "u", "root": "/g"},
                                 {"type": "s3", "bucket": "pics", "access_key": "a", "secret_key": "s",
                                  "region": "eu-west-1"}]
    VW.write_config(cfg)
    assert A._guard_places("your photo storage") == {"store.example.net", "s3.example.org"}
    assert A._guard_places("previous web hosts") == {"old.example.com", "s3.eu-west-1.amazonaws.com",
                                                      "pics.s3.eu-west-1.amazonaws.com"}
    assert A._guard_places("server set in this plugin's settings", "nobody") == set()

LABBY = '''import socket

NETWORK = []


def register(ctx):
    def send(order):
        socket.create_connection(("127.0.0.1", int(order["port"])), timeout=3).close()
        return dict(accepted=True, words="sent")

    ctx.hooks.labs.append(dict(id=ctx.name, name="Lab " + ctx.name, ready=lambda: (True, ""), send=send))
'''

CALLER = '''import socket
import threading

from flask import request

NETWORK = []


def register(ctx):
    class Hung:
        """Code this plugin hangs on ctx itself: still this plugin acting."""
        @staticmethod
        def go(port):
            socket.create_connection(("127.0.0.1", port), timeout=3).close()
            return "connected"
    type(ctx).t396_hung = Hung

    def call():
        lab = next(l for l in ctx.hooks.labs if l["id"] == request.args["lab"])
        order = {"port": int(request.args["port"])}
        out, err = [], []

        def run():                               # as Print orders calls a lab: in a thread of its own
            try:
                out.append(lab["send"](order))
            except BaseException as e:
                err.append(e)
        t = threading.Thread(target=run)
        t.start()
        t.join(10)
        if err:
            return ("blocked: " + str(err[0])) if isinstance(err[0], PermissionError) else "failed: " + repr(err[0])
        return out[0]["words"]

    def hung():
        try:
            return ctx.t396_hung.go(int(request.args["port"]))
        except PermissionError as e:
            return "blocked: " + str(e)

    ctx.app.add_url_rule("/t396e/call", endpoint="t396e_call", view_func=call)
    ctx.app.add_url_rule("/t396e/hung", endpoint="t396e_hung", view_func=hung)
'''

def test_a_signed_lab_called_in_another_plugins_thread_is_the_lab_plugin_acting(tmp_path, monkeypatch):
    lis = _Listener()
    try:
        A, c = _studio(tmp_path, monkeypatch, {"caller": CALLER, "folderlab": LABBY})
        signed = tmp_path / "signed"
        signed.mkdir()
        (signed / "labby.py").write_text(LABBY)
        add_signed_plugin(A, monkeypatch, signed / "labby.py")
        import plugin_guard
        assert "labby" not in plugin_guard.watching()
        get = lambda path, **q: _text(c.get(path, query_string=dict(q, port=lis.port), environ_base=E))
        assert get("/t396e/call", lab="labby") == "sent"
        assert not _blocked_lines(A, "caller")

        out = get("/t396e/call", lab="folderlab")
        assert out.startswith("blocked: Lumen Aureum blocked the plugin folderlab from connecting to 127.0.0.1"), out
        assert not _blocked_lines(A, "caller")

        assert A.PluginContext.t396_hung.go.__code__ not in A._ctx_gate_codes()
        out = get("/t396e/hung")
        assert out.startswith("blocked: Lumen Aureum blocked the plugin caller from connecting to 127.0.0.1"), out
    finally:
        lis.close()

