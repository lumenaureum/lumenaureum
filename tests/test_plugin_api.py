import os
import sys

import pytest
from latens_arca import asset

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules

def load(tmp_path, monkeypatch, files):
    mine = tmp_path / "my-plugins"
    mine.mkdir()
    for name, code in files.items():
        (mine / f"{name}.py").write_text(code)
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_PLUGIN_DIRS", str(mine))
    fresh_modules()
    import app as A
    return A

def plugin(api=None):
    head = f"PLUGIN_API = {api!r}\n" if api is not None else ""
    return head + ("def register(ctx):\n"
                   "    ctx.hooks.today.append(lambda: [dict(text='Hello', link='/')])\n"
                   "    import os\n"
                   "    os.environ['LA_TEST_API_SEEN'] = ctx.api_version\n")

def test_ctx_gives_the_interface_version_and_a_plugin_that_needs_it_or_less_loads(tmp_path, monkeypatch):
    monkeypatch.delenv("LA_TEST_API_SEEN", raising=False)
    A = load(tmp_path, monkeypatch, {"needs_one": plugin("1.0"), "says_nothing": plugin()})
    assert A.PLUGIN_API == "1.4" and A.PluginContext.api_version == "1.4"
    assert "needs_one" in A.LOADED and "says_nothing" in A.LOADED
    assert os.environ["LA_TEST_API_SEEN"] == "1.4"
    assert not A.PLUGIN_ERRORS

def test_a_plugin_that_needs_a_newer_interface_is_never_run_and_settings_says_why(tmp_path, monkeypatch):
    A = load(tmp_path, monkeypatch, {"newer_minor": plugin("1.7"), "newer_major": plugin("2.0"),
                                     "not_a_version": plugin("one"), "fine": plugin("1.0")})
    assert "fine" in A.LOADED
    assert not {"newer_minor", "newer_major", "not_a_version"} & set(A.LOADED)
    errors = " ".join(A.PLUGIN_ERRORS)
    assert ("newer_minor.py: it needs plugin interface 1.7, and this copy of Lumen Aureum has 1.4: update Lumen Aureum "
            "to use it") in errors
    assert "newer_major.py: it needs plugin interface 2.0" in errors
    assert "not_a_version.py: it names plugin interface 'one', which is not a version" in errors
    assert "error" not in errors

    mine = {f"plugins.{n_}" for n_ in ("newer_minor", "newer_major", "not_a_version", "fine")}
    assert [f.__module__ for f in A.hooks.today if getattr(f, "__module__", "") in mine] == ["plugins.fine"]

def test_the_refusal_reads_the_plugins_own_declaration(tmp_path, monkeypatch):
    import types
    A = load(tmp_path, monkeypatch, {})
    m = types.ModuleType("x")
    assert A.plugin_api_refusal(m) == ""
    for ok in ("1.0", "1.1", "1.2", "1.3", "1.4", "0.9", "1.00"):
        m.PLUGIN_API = ok
        assert A.plugin_api_refusal(m) == "", ok
    for bad in ("1.5", "10.0", "2.0"):
        m.PLUGIN_API = bad
        assert "update Lumen Aureum" in A.plugin_api_refusal(m), bad
    for odd in (1.0, "1", "1.0.0", "v1.0", ""):
        m.PLUGIN_API = odd
        assert "is not a version" in A.plugin_api_refusal(m), odd

CHECK = os.path.join(ROOT, "tools", "check_plugin_api.py")

def run_check(tmp_path, code, name="mine.py"):
    import subprocess
    f = tmp_path / name
    f.write_text(code)
    r = subprocess.run([sys.executable, CHECK, str(f)], capture_output=True, text=True)
    return r.returncode, [ln.split(": ", 1)[1] for ln in r.stdout.splitlines()]

GOOD = '''
PLUGIN_API = "1.0"
from flask import redirect, request, session, url_for, render_template_string

def register(ctx):
    app, q, x = ctx.app, ctx.q, ctx.x
    ctx.migrate("""CREATE TABLE IF NOT EXISTS mine_notes (id INTEGER PRIMARY KEY, session_id INTEGER, note TEXT)""")

    @app.post("/mine/<int:sid>", endpoint="mine_save")
    def mine_save(sid):
        x("INSERT INTO mine_notes (session_id, note) VALUES (?, ?)", (sid, request.form.get("note", "")))
        session["notice"] = "Saved."
        return redirect(ctx.safe_back(request.form.get("back")) or url_for("session_edit", sid=sid))

    def tab(s):
        n = q("SELECT COUNT(*) n FROM mine_notes WHERE session_id=?", (s["id"],), one=True)["n"]
        docs = ctx.documents.signable(s["id"])
        return ("Notes", n, render_template_string(
            '{% from "_macros.html" import help with context %}<form action="{{ url_for(\\'mine_save\\', sid=s.id) }}">'
            '{{ help("Your notes") }}</form>', s=s) + str(len(docs)) + ctx.money(5) + ctx.tz)
    ctx.hooks.session_tabs.append(tab)
    ctx.hooks.regular_check.append(lambda: ctx.links.ready())
    app.config.setdefault("ep_words", {})["mine_save"] = "Saved a note"
    app.config["mine_state"] = {}
    app.logger.info("loaded")
'''

BAD = '''
import app as A
import photostore
from studiokey import public_raw
from flask import current_app, g
import importlib

def register(ctx):
    app = ctx.app
    gm = app.config.get("gallery_module")
    f = current_app.view_functions["agreement_pdf"].__globals__["agreement_view"]
    ctx.setting("business_name")
    ctx.hooks.alerts.append(lambda: [])
    app.before_request(lambda: None)
    importlib.import_module("hostcheck")
    ctx.q("SELECT name FROM people WHERE id=?", (1,))
    ctx.x("UPDATE documents SET status='signed' WHERE id=?", (1,))
    url_for("settings_view")
    T = '{% extends "agreement.html" %}{{ url_for("money_view") }}'
'''

def test_the_check_passes_a_plugin_that_stays_on_the_interface_and_names_each_reach_past_it(tmp_path):
    rc, out = run_check(tmp_path, GOOD)
    assert rc == 0 and out == []
    rc, out = run_check(tmp_path, BAD)
    assert rc == 1
    for words in ("imports the app's own code: app", "imports the app's own code: photostore",
                  "imports the app's own code: studiokey", "flask's current_app (use ctx.app)",
                  "flask's g (the app's own request state)", "reaches into the app's functions (view_functions)",
                  "reaches into the app's functions (__globals__)",
                  "ctx.app.config['gallery_module'] is not part of the plugin interface",
                  "ctx.setting is not part of the plugin interface", "ctx.hooks.alerts is not part of the plugin interface",
                  "ctx.app.before_request is not part of the plugin interface",
                  "imports the app's own code: hostcheck",
                  "SQL on the app's own table 'people' (use a ctx call, or a table of your own)",
                  "SQL on the app's own table 'documents' (use a ctx call, or a table of your own)",
                  "url_for('settings_view'): not one of the app's pages the guide lists",
                  "url_for('money_view') in a template: not one of the app's pages the guide lists",
                  "uses the app's template 'agreement.html', which the guide does not list"):
        assert words in out, words

FIXTURES = os.path.join(ROOT, "tests", "fixtures", "plugins")

def test_a_plugin_that_reaches_past_ctx_fails_and_the_same_plugin_on_ctx_alone_passes():

    import subprocess
    r = subprocess.run([sys.executable, CHECK, os.path.join(FIXTURES, "reaches_past.py")], capture_output=True, text=True)
    assert r.returncode == 1
    out = [ln.split(": ", 1)[1] for ln in r.stdout.splitlines()]
    for words in ("imports the app's own code: app", "imports the app's own code: sys.modules.get('app')",
                  "ctx.setting is not part of the plugin interface", "reaches into ctx itself (vars): only the guide's calls",
                  "reaches into the app's functions (__globals__)", "reaches into the app's functions (f_globals)"):
        assert words in out, words
    assert out.count("imports the app's own code: app") == 2
    r = subprocess.run([sys.executable, CHECK, os.path.join(FIXTURES, "stays_on_ctx.py")], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == "", r.stdout

def test_a_ctx_part_asked_for_by_name_is_judged_as_written_out(tmp_path):
    rc, out = run_check(tmp_path, 'PLUGIN_API = "1.4"\ndef register(ctx):\n'
                                  '    a = getattr(ctx, "app_version", "")\n'
                                  '    b = getattr(ctx.hooks, "alerts")\n'
                                  '    c = getattr(ctx.app, "view_functions")\n'
                                  '    d = getattr(ctx, "set" + "ting")\n'
                                  '    e = getattr(ctx.hooks, "on", {})\n')
    assert rc == 1
    assert out == ["ctx.hooks.alerts is not part of the plugin interface",
                   "ctx.app.view_functions is not part of the plugin interface",
                   "ctx asked for a part by a name worked out as it runs (getattr): only the guide's calls"]

def test_the_guide_documents_everything_the_check_allows(tmp_path, monkeypatch):

    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import check_plugin_api as K
    guide = open(os.path.join(ROOT, "plugins", "README.md")).read()
    for n_ in K.CTX:
        assert f"ctx.{n_}" in guide, n_
    for n_ in K.HOOKS | K.CONFIG_KEYS | K.ENDPOINTS | K.TEMPLATES:
        assert f"`{n_}`" in guide or f'"{n_}"' in guide or f"`{n_}[" in guide or f"ctx.hooks.{n_}" in guide, n_
    for n_ in K.APP_ATTRS:
        assert f"ctx.app.{n_}" in guide or f"@ctx.app.{n_}" in guide, n_
    A = load(tmp_path, monkeypatch, {})
    ctx = A.PluginContext("x")
    for n_ in K.CTX - {"prints"}:
        assert hasattr(ctx, n_), n_
    for n_ in K.HOOKS:
        assert hasattr(A.hooks, n_), n_

def test_the_guide_names_the_interface_each_ctx_call_arrived_in():

    import re
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import check_plugin_api as K
    guide = open(os.path.join(ROOT, "plugins", "README.md")).read()
    rows = dict(re.findall(r"^\| (1\.\d) \| (.+) \|$", guide, re.M))
    assert list(rows) == ["1.0", "1.1", "1.2", "1.3", "1.4"]
    where = {}
    for v_, calls in rows.items():
        for n_ in re.findall(r"`ctx\.([a-z_A-Z]+)", calls):
            where.setdefault(n_, v_)
    assert set(K.CTX) <= set(where), set(K.CTX) - set(where)
    assert where["files"] == "1.2" and where["signed_copies"] == "1.3" and where["on_host_check"] == "1.4"
    have = re.search(r'^PLUGIN_API = "([0-9.]+)"', open(os.path.join(ROOT, "app.py")).read(), re.M).group(1)
    assert max(rows) == have

def test_the_guides_own_example_reads_only_the_sessions_it_says_it_does(tmp_path):

    import test_plugins
    rc, out = run_check(tmp_path, test_plugins.example_code(), "thank_you.py")
    assert set(out) == {"SQL on the app's own table 'sessions' (use a ctx call, or a table of your own)",
                        "SQL on the app's own table 'households' (use a ctx call, or a table of your own)"}

def hosted(tmp_path, monkeypatch, files=None):
    A = load(tmp_path, monkeypatch, files or {})
    from helpers import signed_in_client
    c = signed_in_client(A)
    from vault import web as VW
    host = tmp_path / "host"
    host.mkdir()
    (host / ".vault-root").write_text("")
    cfg = VW.config()
    cfg["gallery_host"] = {"type": "local", "path": str(host)}
    VW.write_config(cfg)
    con = A.connect()
    for k, v in (("gallery_base_url", "https://links.test/l/"), ("business_name", "Sample Studio"),
                 ("photographer_name", "Pat Owner"), ("business_email", "studio@example.com")):
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))
    con.commit()
    con.close()
    return A, c, host

def test_the_small_calls_give_plain_data(tmp_path, monkeypatch):
    A, c, _host = hosted(tmp_path, monkeypatch)
    ctx = A.PluginContext("x")
    import about
    with A.app.app_context():
        assert ctx.studio() == dict(name="Sample Studio", photographer="Pat Owner", email="studio@example.com", phone="")
        assert ctx.tz == A.TZ.key and isinstance(ctx.tz, str)
        assert ctx.app_version == about.version()
        assert ctx.last_backup() is None
        assert ctx.long_date("2026-12-11") == "December 11, 2026" and ctx.money(1250.5) == "$1,250.50"
        pdf = ctx.pdf("<p>Hello</p>", attachments=[("note.html", b"<p>Hello</p>", "The note")], uncompressed=True)
    assert pdf.startswith(b"%PDF") and b"/EmbeddedFile" in pdf and b"note.html" in pdf

def test_link_pages_reach_only_link_folders_and_the_studios_own_host(tmp_path, monkeypatch):
    A, c, host = hosted(tmp_path, monkeypatch)
    links = A.PluginContext("x").links
    from latens_arca import signata
    with A.app.app_context():
        assert links.ready() and links.base_url() == "https://links.test/l/"
        lid = links.new_id()
        assert signata.LINK_ID.fullmatch(lid) and lid.startswith("s-")
        h = links.host()
        h.put(f"{lid}/a.bin", b"sealed bytes", "application/octet-stream")
        assert (host / lid / "a.bin").read_bytes() == b"sealed bytes" and h.get(f"{lid}/a.bin") == b"sealed bytes"
        assert h.list(lid + "/") == [f"{lid}/a.bin"]
        for bad in ("g-" + lid[2:] + "/a.bin", "a.bin", f"{lid}/../x", f"{lid}/sub/a.bin", "../etc/passwd", f"{lid}.d/x",
                    f"{lid}/..", f"{lid}/."):
            with pytest.raises(ValueError):
                h.put(bad, b"x")
        with pytest.raises(ValueError):
            h.list("g-" + lid[2:] + "/")
        h.delete(f"{lid}/a.bin")
        h.remove_folder(lid + "/")
        assert not (host / lid).exists()
        with pytest.raises(ValueError):
            links.fetch("https://elsewhere.test/x")
        with pytest.raises(OSError):
            links.fetch("https://links.test/l/" + lid + "/index.html")
        s_ = links.scripts()
        assert s_["sealed_js"] == asset("sealed.js").decode() and s_["sealed_php"] == asset("sealed.php")
        assert s_["passphrase_js"].startswith("// passphrase.js begin") and "normWord" in s_["passphrase_js"]
        import hostcheck
        assert s_["script_set"] == hostcheck.SCRIPT_SET
        key = links.studio_key()
        assert isinstance(key, bytes) and len(key) == 97
        assert links.studio_key() == key
        with pytest.raises(ValueError):
            links.open_reply(b"not an envelope", lid, bytes(32))
        with pytest.raises(ValueError):
            links.open_receipt(b"not an envelope")
        words = links.passphrase()
        assert len(words.split()) == 5
        g_ = A.app.config["gallery_module"]
        assert links.passphrase_key("A" * 43, lid, words) == g_.codeword_key("A" * 43, lid, words)

def test_a_plugins_regular_check_runs_at_the_end_of_the_apps(tmp_path, monkeypatch):
    A, c, _host = hosted(tmp_path, monkeypatch)
    ran = []
    A.hooks.regular_check.append(lambda: ran.append(1))
    A.hooks.regular_check.append(lambda: 1 / 0)
    A.hooks.regular_check.append(lambda: ran.append(2))
    c.post("/gallery/sync", data={"back": "/"}, environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert ran == [1, 2]

def test_a_plugin_writes_only_to_the_links_it_made(tmp_path, monkeypatch):
    A, c, host = hosted(tmp_path, monkeypatch)
    mine, theirs = A.PluginContext("x").links, A.PluginContext("y").links
    with A.app.app_context():
        lid = mine.new_id()
        h = mine.host()
        h.put(f"{lid}/index.html", b"<p>mine</p>", "text/html")
        h.put(f"{lid}/answer.php", b"<?php echo 1;", "text/plain")
        h.put(f"{lid}/.htaccess", b"Options -Indexes", "text/plain")
        other = theirs.host()
        for name in (f"{lid}/index.html", f"{lid}/x.html"):
            with pytest.raises(ValueError, match="only the plugin that made a link writes there"):
                other.put(name, b"<p>theirs</p>", "text/html")
            with pytest.raises(ValueError, match="only the plugin that made a link writes there"):
                other.delete(name)
        with pytest.raises(ValueError, match="only the plugin that made a link writes there"):
            other.remove_folder(lid + "/")
        assert (host / lid / "index.html").read_bytes() == b"<p>mine</p>"
        assert other.get(f"{lid}/index.html") == b"<p>mine</p>"
        unrecorded = A.signata.link_id("s")
        with pytest.raises(ValueError):
            h.put(f"{unrecorded}/index.html", b"x")
        with pytest.raises(ValueError):
            A.LINKS_API.host().put(f"{lid}/index.html", b"x")

def test_a_plugin_not_made_by_lumen_aureum_puts_only_static_files_in_its_links(tmp_path, monkeypatch):
    A, c, host = hosted(tmp_path, monkeypatch)
    A.FOLDER_PLUGINS["outside"] = dict(path=tmp_path / "outside.py", folder=tmp_path, dev=False, loaded=True,
                                       sha256="", endpoints=set())
    links = A.PluginContext("outside").links
    with A.app.app_context():
        lid = links.new_id()
        h = links.host()
        for ok in ("index.html", "app.js", "site.css", "data.json", "read-me.txt", "a.png", "b.JPG", "c.webp", "d.pdf",
                   "e.zip", "answer.las"):
            h.put(f"{lid}/{ok}", b"x")
            assert (host / lid / ok).read_bytes() == b"x", ok
        for bad in ("relay.php", ".htaccess", ".user.ini", "x.php.txt", "page.phtml", "a.svg", "noext", "a.html.php",
                    "shell.cgi", ".hidden.html"):
            with pytest.raises(ValueError, match="only static files"):
                h.put(f"{lid}/{bad}", b"<?php echo 1;")
            assert not (host / lid / bad).exists(), bad

        php = links.scripts()["sealed_php"]
        h.put(f"{lid}/sealed.php", php, "text/plain")
        assert (host / lid / "sealed.php").read_bytes() == php
        with pytest.raises(ValueError, match="only static files"):
            h.put(f"{lid}/sealed.php", php + b"\n<?php system($_GET['c']);")
        h.delete(f"{lid}/index.html")
        assert not (host / lid / "index.html").exists()

SIGNED_LINKER = "\n".join([
    "PLUGIN_API = \"1.0\"",
    "",
    "def register(ctx):",
    "    ctx.app.config[\"t_linker_ctx\"] = ctx",
    "",
])

def test_a_plugin_added_signed_keeps_every_file_kind_in_its_own_links(tmp_path, monkeypatch):

    A, c, host = hosted(tmp_path, monkeypatch)
    src = tmp_path / "src"
    (src / "linker_assets").mkdir(parents=True)
    (src / "linker.py").write_text(SIGNED_LINKER)
    (src / "linker_assets" / "page.html").write_text("<p>page</p>")
    from helpers import add_signed_plugin
    assert add_signed_plugin(A, monkeypatch, src / "linker.py") == "linker"
    assert "linker" in A.ADDED and "linker" not in A.FOLDER_PLUGINS
    ctx = A.app.config["t_linker_ctx"]
    with A.app.app_context():
        lid = ctx.links.new_id()
        h = ctx.links.host()
        for name, data in (("sign.php", b"<?php echo 1;"), (".htaccess", b"Options -Indexes"), ("doc.bin", b"\x00\x01"),
                           ("index.html", b"<p>x</p>")):
            h.put(f"{lid}/{name}", data, "application/octet-stream")
            assert (host / lid / name).read_bytes() == data, name
        theirs = A.PluginContext("other").links
        other = theirs.new_id()
        with pytest.raises(ValueError, match="only the plugin that made a link writes there"):
            h.put(f"{other}/index.html", b"x")

CHECKER = """
PLUGIN_API = "1.4"
NETWORK = []
import os
def register(ctx):
    ctx.switchable(default=True, label="Checker")
    @ctx.on_host_check
    def host_line():
        n = int(os.environ.get("LA_TEST_HOST_CHECKS", "0")) + 1
        os.environ["LA_TEST_HOST_CHECKS"] = str(n)
        if os.environ.get("LA_TEST_HOST_CHECK_FAILS"):
            return dict(ok=False, text="Signing is not working on your web host yet.", tell="Contact your web host to allow it.",
                        why="A security filter is the usual cause.")
        return dict(ok=True, text="Signing works on your web host.")
"""

def setting_(A, key):
    con = A.connect()
    try:
        r_ = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r_[0] if r_ else None
    finally:
        con.close()

def test_a_plugins_host_check_runs_at_setups_check_and_once_after_it_is_turned_on(tmp_path, monkeypatch):
    monkeypatch.setenv("LA_TEST_HOST_CHECKS", "0")
    monkeypatch.delenv("LA_TEST_HOST_CHECK_FAILS", raising=False)
    A, c, _host = hosted(tmp_path, monkeypatch, {"checker": CHECKER})
    assert "checker" in A.HOST_CHECKS and "checker" in A.LOADED
    E_ = {"REMOTE_ADDR": "127.0.0.1"}

    with A.app.app_context():
        A.run_host_checks(due=True)
        A.run_host_checks(due=True)
    assert os.environ["LA_TEST_HOST_CHECKS"] == "1"
    import json
    kept = json.loads(setting_(A, "plugin_host_check_checker"))
    assert kept["ok"] is True and kept["text"] == "Signing works on your web host." and kept["tell"] == kept["why"] == ""

    c.post("/setup/host-check", environ_base=E_)
    assert os.environ["LA_TEST_HOST_CHECKS"] == "2"
    page = c.get("/setup/galleries", environ_base=E_).get_data(as_text=True)
    assert "Signing works on your web host." in page

    c.post("/settings/plugins", data={"name": "checker", "turn": "off"}, environ_base=E_)
    with A.app.app_context():
        assert A.plugin_host_lines() == []
        A.run_host_checks(due=True)
    assert os.environ["LA_TEST_HOST_CHECKS"] == "2"
    assert "Signing works on your web host." not in c.get("/setup/galleries", environ_base=E_).get_data(as_text=True)
    monkeypatch.setenv("LA_TEST_HOST_CHECK_FAILS", "1")
    c.post("/settings/plugins", data={"name": "checker", "turn": "on"}, environ_base=E_)
    with A.app.app_context():
        A.run_host_checks(due=True)
        A.run_host_checks(due=True)
    assert os.environ["LA_TEST_HOST_CHECKS"] == "3"
    page = c.get("/setup/galleries", environ_base=E_).get_data(as_text=True)
    assert "Signing is not working on your web host yet." in page and "Contact your web host to allow it." in page

    assert 'Contact your web host to allow it.<span class="qh"' in page
    assert '<span class="qh-pop" role="tooltip">A security filter is the usual cause.</span>' in page
    assert 'id="hostcaps-detail"' in page

    kept = json.loads(setting_(A, "plugin_host_check_checker"))
    assert kept["why"] == "A security filter is the usual cause."
    del kept["why"]
    con = A.connect()
    try:
        con.execute("UPDATE settings SET value=? WHERE key='plugin_host_check_checker'", (json.dumps(kept),))
        con.commit()
    finally:
        con.close()
    with A.app.app_context():
        assert [(l_["tell"], l_["why"]) for l_ in A.plugin_host_lines()] == [("Contact your web host to allow it.", "")]
    page = c.get("/setup/galleries", environ_base=E_).get_data(as_text=True)
    assert "Contact your web host to allow it.</span>" in page and "A security filter is the usual cause." not in page

def test_a_host_check_that_raises_is_logged_and_not_tried_again_by_itself(tmp_path, monkeypatch):
    A, c, _host = hosted(tmp_path, monkeypatch)
    ran = []

    def broken():
        ran.append(1)
        raise RuntimeError("the plugin's own problem")
    monkeypatch.setitem(A.HOST_CHECKS, "broken", broken)
    monkeypatch.setattr(A, "plugin_on", lambda n: n == "broken")
    with A.app.app_context():
        A.run_host_checks(due=True)
        A.run_host_checks(due=True)
        assert ran == [1] and A.plugin_host_lines() == []
        A.run_host_checks()
    assert ran == [1, 1]

def test_a_link_page_answer_can_be_sealed_and_posted_as_a_phone_does(tmp_path, monkeypatch):
    A, c, _host = hosted(tmp_path, monkeypatch)
    links = A.PluginContext("x").links
    import hostcheck
    sent = []

    def fake_http(method, url, headers=None, data=None, timeout=20):
        sent.append(dict(method=method, url=url, headers=dict(headers or {}), data=data))
        return 201, {}, b'{"ok":true}'
    monkeypatch.setattr(hostcheck, "_http", fake_http)
    with A.app.app_context():
        lid = links.new_id()
        key = os.urandom(32)
        env = links.seal_reply(b'{"v":1}', lid, key)
        assert links.open_reply(env, lid, key) == b'{"v":1}'
        with pytest.raises(ValueError):
            links.open_reply(env, links.new_id(), key)
        from latens_arca import signata
        st, body = links.fetch(f"https://links.test/l/{lid}/sign.php", form={"d": signata.encode(env)})
        assert (st, body) == (201, b'{"ok":true}')
        with pytest.raises(ValueError):
            links.fetch("https://elsewhere.test/sign.php", form={"d": "x"})
        with pytest.raises(ValueError):
            links.fetch(f"https://links.test/l/{lid}/sign.php", form="d=x")
        links.fetch(f"https://links.test/l/{lid}/index.html")
        links.fetch(f"https://links.test/l/{lid}/?t=1734600000000", phone=True)
    post, get, page = sent
    assert post["method"] == "POST" and post["data"] == b"d=" + signata.encode(env).encode()
    assert post["headers"]["Content-Type"] == "application/x-www-form-urlencoded"
    assert post["headers"]["Origin"] == "https://links.test" and "iPhone" in post["headers"]["User-Agent"]
    assert get["method"] == "GET" and get["data"] is None and "User-Agent" not in get["headers"]

    assert page["method"] == "GET" and page["data"] is None and page["url"].endswith("/?t=1734600000000")
    assert page["headers"]["User-Agent"] == post["headers"]["User-Agent"] and "iPhone" in page["headers"]["User-Agent"]
    assert page["headers"]["Accept"] == "*/*" and "Content-Type" not in page["headers"] and "Origin" not in page["headers"]

