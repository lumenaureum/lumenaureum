import base64
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import date

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import host_has, host_text, host_write
from test_gallery_expiry import E, GID, env, go_live, days_ago
from test_gallery_php_111 import GID as PHP_GID, host as php_host

def one(A, sql):
    con = A.connect()
    r = con.execute(sql).fetchone()
    con.close()
    return r

def history(A):
    con = A.connect()
    r = [x[0] for x in con.execute("SELECT action FROM audit WHERE session_id=1 ORDER BY id")]
    con.close()
    return r

def b64u(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")

def close_request(G, key, gen, gid=GID, inside_gen=None, purpose="close"):

    from latens_arca import signata
    body = dict(v=1, id=secrets.token_hex(16), at="2026-06-17T15:00:00.000Z", gen=inside_gen or gen)
    return signata.seal_link(purpose, gid, G.key_bytes(key), json.dumps(body).encode())

def client_closes(host, G, key, gen, **kw):

    host_write(host / GID, "closed.txt", f"gen={gen}\nat=1781708400\nd={b64u(close_request(G, key, gen, **kw))}\n")

def gen_of(A):
    return one(A, "SELECT close_gen FROM galleries WHERE session_id=1")[0]

def wait_up(A):
    for _ in range(400):
        st = one(A, "SELECT upload_state FROM galleries WHERE session_id=1")[0]
        if st in ("up", "error"):
            return st
        time.sleep(0.05)

def online(A, G, c, host):
    go_live(A, G, days_ago(3))
    c.post("/gallery/sync", environ_base=E)
    return gen_of(A), one(A, "SELECT ekey FROM galleries WHERE session_id=1")[0]

def test_the_web_host_deadline_carries_the_gallerys_generation(env):
    A, c, G, host = env
    gen, _ = online(A, G, c, host)
    assert re.fullmatch(r"[0-9a-f]{16}", gen or "")
    assert f"gen={gen}\n" in host_text(host / GID, "limits.txt")
    assert one(A, "SELECT limits_gen FROM galleries WHERE session_id=1")[0] == gen
    c.post("/gallery/sync", environ_base=E)
    assert gen_of(A) == gen and f"gen={gen}\n" in host_text(host / GID, "limits.txt")

def test_a_close_from_the_client_takes_the_gallery_down_and_keeps_the_photos_here(env):
    A, c, G, host = env
    gen, key = online(A, G, c, host)
    built = sorted(p.name for p in (G.OUT_ROOT / GID).iterdir())
    client_closes(host, G, key, gen)
    c.post("/gallery/sync", environ_base=E)
    r = one(A, "SELECT upload_state, removed_at, client_closed_at, client_closed_seen, dark_at FROM galleries WHERE session_id=1")
    assert r[0] == "removed" and r[1] == date.today().isoformat() and r[2] and r[3] == 0 and r[4]
    assert [p.name for p in (host / GID).iterdir()] == ["index.html"]
    page = (host / GID / "index.html").read_text()
    assert "<title>This gallery has been closed</title>" in page and "<script" not in page and "Lane" not in page
    assert sorted(p.name for p in (G.OUT_ROOT / GID).iterdir()) == built
    h = history(A)
    assert any(x.startswith("Lane closed their gallery from its page") and "came off the web" in x for x in h), h
    assert not any(x.startswith("Gallery removed from the web") for x in h)

    line_ = next(x for x in h if x.startswith("Lane closed their gallery from its page"))
    assert A.history_icon(line_) == "photo_library" and A.HISTORY_KIND_OF_ICON["photo_library"] == "Photos and galleries"
    assert A.history_icon("Added the line Family session (1 hr)") == "request_quote"
    block = c.get("/c/1?s=1", environ_base=E).get_data(as_text=True)
    assert "The client closed it" in block and "/session/1/gallery/reopen" in block

    assert "/session/1/gallery/leave-closed" in block and "Leave it closed" in block
    assert "/session/1/gallery/back-online" not in block
    assert "Put back online" not in block and "Put it back online" not in block
    today = c.get("/", environ_base=E).get_data(as_text=True)
    assert "Lane closed their gallery" in today and "Reopen" in today

def test_today_shows_the_close_on_its_own_line_whatever_the_sessions_one_action_is(env):

    A, c, G, host = env
    gen, key = online(A, G, c, host)
    con = A.connect()
    con.execute("UPDATE sessions SET retouch_picks=?, first_visit=? WHERE id=1",
                ("img1.jpg: warmer skin\nimg2.jpg: crop tighter", days_ago(2)))
    con.commit()
    con.close()
    with A.app.test_request_context():
        A.sync_workflow_tasks(1)
        A.db().commit()
    client_closes(host, G, key, gen)
    c.post("/gallery/sync", environ_base=E)
    assert one(A, "SELECT upload_state FROM galleries WHERE session_id=1")[0] == "removed"
    today = c.get("/", environ_base=E).get_data(as_text=True)
    own = re.search(r'<li class="ui-tline[^"]*" id="line-c1".*?</li>', today, re.S)
    assert own, today
    assert "Lane closed their gallery" in own.group(0)
    assert "/session/1/gallery/reopen" in own.group(0) and "Reopen" in own.group(0)
    assert "/session/1/gallery/leave-closed" in own.group(0) and "Leave it closed" in own.group(0)
    lead = re.search(r'<li class="ui-tline[^"]*" id="line-s1".*?</li>', today, re.S)
    assert lead and "Retouch 2 photos" in lead.group(0) and "closed their gallery" not in lead.group(0)
    c.post("/session/1/gallery/leave-closed", environ_base=E)
    today = c.get("/", environ_base=E).get_data(as_text=True)
    assert 'id="line-c1"' not in today and "Lane closed their gallery" not in today and 'id="line-s1"' in today

@pytest.mark.parametrize("name", ["Sample", "Online Line"])
def test_history_files_the_close_by_what_happened_never_by_the_clients_name(env, name):

    A, c, G, host = env
    con = A.connect()
    con.execute("UPDATE households SET name=? WHERE id=1", (name,))
    con.commit()
    con.close()
    gen, key = online(A, G, c, host)
    client_closes(host, G, key, gen)
    c.post("/gallery/sync", environ_base=E)
    want = f"{name} closed their gallery from its page"
    with A.app.test_request_context():
        mine = [r_ for r_ in A.client_history(1) if r_["text"].startswith(want)]
        assert mine and all(r_["icon"] == "photo_library" for r_ in mine), A.client_history(1)
        studio = [r_ for r_ in A.studio_history()[0] if r_["text"].startswith(want)]
        assert studio and all(r_["icon"] == "photo_library" and r_["what"] == "Photos and galleries" for r_ in studio)
        names = A.history_names()
        assert A.history_kind(mine[0]["text"], "audit", names) == "Photos and galleries"

        assert A.history_icon(f"Sent {name} the sample prints wording", names) == "print"
        assert A.history_icon("Added the line Family session (1 hr)", names) == "request_quote"
        assert A.history_icon("Reviewed the sample wording", names) == "description"

def test_reopen_gives_a_new_generation_so_the_earlier_close_never_closes_it_again(env):
    A, c, G, host = env
    gen, key = online(A, G, c, host)
    old = close_request(G, key, gen)
    host_write(host / GID, "closed.txt", f"gen={gen}\nat=1781708400\nd={b64u(old)}\n")
    c.post("/gallery/sync", environ_base=E)
    assert one(A, "SELECT client_closed_days FROM galleries WHERE session_id=1")[0] == A.C.GALLERY_DAYS - 3
    r = c.post("/session/1/gallery/reopen", environ_base=E)
    assert r.status_code == 302
    assert wait_up(A) == "up"
    new = gen_of(A)
    assert new != gen and f"gen={new}\n" in host_text(host / GID, "limits.txt")
    assert tuple(one(A, "SELECT client_closed_at, restore_days FROM galleries WHERE session_id=1")) == (None, A.C.GALLERY_DAYS - 3)
    assert any(x.startswith("Reopened the gallery Lane closed, for") for x in history(A))
    assert "Gallery reopen" not in history(A)
    assert "Lane closed their gallery" not in c.get("/", environ_base=E).get_data(as_text=True)
    host_write(host / GID, "closed.txt", f"gen={gen}\nat=1781708400\nd={b64u(old)}\n")
    c.post("/gallery/sync", environ_base=E)
    assert one(A, "SELECT upload_state FROM galleries WHERE session_id=1")[0] == "up"
    assert not host_has(host / GID, "closed.txt")
    assert any(p.suffix == ".bin" for p in (host / GID).iterdir())

def test_a_request_that_does_not_open_with_the_gallery_key_is_not_taken(env):
    A, c, G, host = env
    gen, key = online(A, G, c, host)
    for kw in (dict(), dict(inside_gen="0" * 16)):
        if kw:
            client_closes(host, G, key, gen, **kw)
        else:
            client_closes(host, G, G.new_key(), gen)
        c.post("/gallery/sync", environ_base=E)
        assert tuple(one(A, "SELECT upload_state, client_closed_at FROM galleries WHERE session_id=1")) == ("up", None)
        assert not host_has(host / GID, "closed.txt")
    h = history(A)
    assert sum(x.startswith("A request to close this gallery reached the web host but did not open") for x in h) == 2

def test_leave_it_closed_takes_the_line_off_today(env):
    A, c, G, host = env
    gen, key = online(A, G, c, host)
    client_closes(host, G, key, gen)
    c.post("/gallery/sync", environ_base=E)
    c.post("/session/1/gallery/leave-closed", environ_base=E)
    assert tuple(one(A, "SELECT client_closed_seen, upload_state FROM galleries WHERE session_id=1")) == (1, "removed")
    h = history(A)
    assert "Left the gallery closed, as the client closed it" in h and "Gallery leave closed" not in h
    assert "Lane closed their gallery" not in c.get("/", environ_base=E).get_data(as_text=True)
    assert "/session/1/gallery/reopen" in c.get("/c/1?s=1", environ_base=E).get_data(as_text=True)

def test_a_gallery_taken_down_otherwise_keeps_put_back_online_and_has_no_reopen(env):
    A, c, G, host = env
    online(A, G, c, host)
    c.post("/session/1/gallery/close-now", environ_base=E)
    assert one(A, "SELECT upload_state, client_closed_at FROM galleries WHERE session_id=1")[0] == "removed"
    block = c.get("/c/1?s=1", environ_base=E).get_data(as_text=True)
    assert "Put back online" in block and "/session/1/gallery/back-online" in block
    assert "/session/1/gallery/reopen" not in block and "Leave it closed" not in block

def test_left_closed_it_still_offers_only_reopen(env):
    A, c, G, host = env
    gen, key = online(A, G, c, host)
    client_closes(host, G, key, gen)
    c.post("/gallery/sync", environ_base=E)
    c.post("/session/1/gallery/leave-closed", environ_base=E)
    block = c.get("/c/1?s=1", environ_base=E).get_data(as_text=True)
    assert "/session/1/gallery/reopen" in block and "/session/1/gallery/back-online" not in block

def test_reopen_refuses_a_gallery_the_client_did_not_close(env):
    A, c, G, host = env
    online(A, G, c, host)
    gen = gen_of(A)
    c.post("/session/1/gallery/reopen", environ_base=E)
    assert one(A, "SELECT upload_state FROM galleries WHERE session_id=1")[0] == "up" and gen_of(A) == gen

def test_no_close_is_read_on_a_web_host_without_php(env, monkeypatch):
    A, c, G, host = env
    gen, key = online(A, G, c, host)
    client_closes(host, G, key, gen)
    plugin = A.app.config["gallery_close_on"].__globals__
    monkeypatch.setitem(plugin, "static_host", lambda: True)
    c.post("/gallery/sync", environ_base=E)
    assert one(A, "SELECT upload_state FROM galleries WHERE session_id=1")[0] == "up"

def test_the_page_offers_it_only_with_the_gates_generation():
    page = open(os.path.join(ROOT, "plugins", "gallery_assets", "viewer.html")).read()
    assert "I'm done, close my gallery" in page
    assert "if (GATE && gen && subtle && !PREVIEW && !CARD) {" in page
    assert "Download everything you want to keep first." in page
    assert "Closing ends the link for everyone who has it." in page
    assert "Your picks are not sent yet." in page and "Your print order is not sent yet." in page

def call(url, form=None, proof=None):
    h = {"X-Proof": proof} if proof else {}
    data = None
    if form is not None:
        from urllib.parse import urlencode
        data, h["Content-Type"] = urlencode(form).encode(), "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, method="POST" if form is not None else "GET", headers=h)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)

def php_close(G, key, gen, gid=None, purpose="close", inside_gen=None):
    from latens_arca import signata
    body = dict(v=1, id=secrets.token_hex(16), at="2026-06-17T15:00:00.000Z", gen=inside_gen or gen)
    return signata.seal_link(purpose, gid or PHP_GID, G.key_bytes(key), json.dumps(body).encode())

LIMITS = "days=30\nunopened_until=2099-01-01\nproof=1\n"

@pytest.mark.real_clock("the web host runs in its own PHP server process and reads the real clock")
def test_close_php_needs_the_key_the_generation_and_a_sealed_request(php_host):
    base, d, proof, G, key = php_host
    u = base + "close.php"
    assert call(u)[0] == 405
    env = php_close(G, key, "0123456789abcdef")
    assert call(u, dict(d=b64u(env), g="0123456789abcdef"), proof)[0] == 409
    st, _, h = call(base + "gate.php?f=manifest.bin", proof=proof)
    assert st == 200 and "X-Gen" not in h
    gen = secrets.token_hex(8)
    host_write(d, "limits.txt", LIMITS + f"gen={gen}\n")
    st, _, h = call(base + "gate.php?f=manifest.bin", proof=proof)
    assert st == 200 and h["X-Gen"] == gen
    good = dict(d=b64u(php_close(G, key, gen)), g=gen)
    assert call(u, good)[0] == 403
    assert call(u, good, "0" * 32)[0] == 403
    assert call(u, dict(good, g="f" * 16), proof)[0] == 409
    assert call(u, dict(good, g="x"), proof)[0] == 409
    assert call(u, dict(d=b64u(php_close(G, key, gen, purpose="picks")), g=gen), proof)[0] == 400
    assert call(u, dict(d=b64u(php_close(G, key, gen, gid="g-galOther00AAAAAAAAAAAAA")), g=gen), proof)[0] == 400
    assert call(u, dict(d="A" * 2000, g=gen), proof)[0] == 413
    assert call(u, dict(g=gen), proof)[0] == 400
    assert not (d / "closed.php").exists()
    assert call(base + "picks.php", dict(d="x"), proof)[0] != 410

@pytest.mark.real_clock("the web host runs in its own PHP server process and reads the real clock")
def test_once_closed_nothing_of_the_gallery_is_served_until_it_is_reopened(php_host):
    base, d, proof, G, key = php_host
    gen = secrets.token_hex(8)
    host_write(d, "limits.txt", LIMITS + f'gen={gen}\ncontact="studio@example.com"\n')
    env = php_close(G, key, gen)
    st, _, _ = call(base + "close.php", dict(d=b64u(env), g=gen), proof)
    assert st == 204
    raw = (d / "closed.php").read_text()
    assert raw.startswith("<?php exit; ?>\n") and f"gen={gen}\n" in raw and f"d={b64u(env)}\n" in raw
    st, body, _ = call(base + "closed.php")
    assert body == b""
    st, body, _ = call(base + "gate.php?f=manifest.bin", proof=proof)
    assert st == 410 and json.loads(body) == {"closed": 1, "contact": "studio@example.com"}
    photo = next(p.name for p in d.iterdir() if re.fullmatch(r"[0-9a-f]{24}\.bin", p.name))
    assert call(base + "gate.php?f=" + photo)[0] == 410
    assert call(base + "picks.php", dict(d="x"), proof)[0] == 410
    assert call(base + "orders.php", dict(d="x", w="0"), proof)[0] == 410
    assert call(base + "close.php", dict(d=b64u(php_close(G, key, gen)), g=gen), proof)[0] == 204
    assert f"d={b64u(env)}\n" in (d / "closed.php").read_text()
    new = secrets.token_hex(8)
    host_write(d, "limits.txt", LIMITS + f"gen={new}\n")
    st, _, h = call(base + "gate.php?f=manifest.bin", proof=proof)
    assert st == 200 and h["X-Gen"] == new
    assert call(base + "close.php", dict(d=b64u(env), g=gen), proof)[0] == 409

def test_the_htaccess_keeps_closed_php_away():
    ht = open(os.path.join(ROOT, "plugins", "gallery_assets", "htaccess")).read()
    deny = re.search(r'<FilesMatch "([^"]+)">\s*Require all denied', ht).group(1)
    for name in ("closed.php", "closed.txt", "closed.php.abc123.tmp"):
        assert re.match(deny, name), name
    assert not re.match(deny, "close.php")

@pytest.fixture(scope="module")
def page_gallery(tmp_path_factory):
    pytest.importorskip("playwright.sync_api")
    tmp = tmp_path_factory.mktemp("closepage")
    was = os.environ.get("CRM_GALLERY_ROOT")
    os.environ["CRM_GALLERY_ROOT"] = str(tmp / "galleries")
    from helpers import fresh_modules
    fresh_modules()
    from PIL import Image
    from plugins import gallery as G
    src = tmp / "src"
    src.mkdir()
    for i, col in enumerate(((120, 90, 60), (60, 90, 120)), 1):
        Image.new("RGB", (400, 300), col).save(src / f"img{i}.jpg", "JPEG")
    key = G.new_key()
    out = G.build(PAGE_GID, src, key, picks=dict(retouch=2, market=2, email="", ref=PAGE_GID, post=True),
                  brand=dict(client="The Sample Family", studio="Sample Studio", what="Family session"))
    yield out.out_dir, key
    if was is None:
        os.environ.pop("CRM_GALLERY_ROOT", None)
    else:
        os.environ["CRM_GALLERY_ROOT"] = was
    fresh_modules()

PAGE_GID = "g-galClosePage1AAAAAAAAAA"
PAGE_BASE = f"https://gallery.test/g/{PAGE_GID}/"

class CloseHost:

    def __init__(self, folder, gen):
        self.folder, self.gen, self.closed, self.posted = folder, gen, False, None

    def handle(self, route):
        from urllib.parse import parse_qs
        req = route.request
        name = req.url.split("#")[0][len(PAGE_BASE):] or "index.html"
        if name.startswith("gate.php?f="):
            name = name.split("=", 1)[1]
            if self.closed:
                return route.fulfill(status=410, body=b'{"closed":1}', headers={"content-type": "application/json"})
            if "picks" in name and getattr(self, "picks", None):
                return route.fulfill(status=200, body=self.picks, headers={"content-type": "application/octet-stream"})
        if name.startswith("picks.php"):
            d_ = parse_qs(req.post_data_buffer.decode())["d"][0]
            self.picks = base64.urlsafe_b64decode(d_ + "=" * (-len(d_) % 4))
        if name == "close.php":
            f = parse_qs(req.post_data_buffer.decode())
            self.posted, self.closed = (f["d"][0], f["g"][0]), True
            return route.fulfill(status=204, body=b"")
        if name.split("?")[0].endswith(".php"):
            return route.fulfill(status=204, body=b"", headers={"X-Host-Scripts": "2.0.0"})
        p = self.folder / name
        if not p.is_file():
            return route.fulfill(status=404, body=b"")
        h = {"content-type": "text/html; charset=utf-8" if name.endswith(".html") else "application/octet-stream"}
        if name == "manifest.bin" and self.gen:
            h["X-Gen"] = self.gen
        return route.fulfill(status=200, body=p.read_bytes(), headers=h)

@pytest.fixture(scope="module")
def chromium():
    sync_api = pytest.importorskip("playwright.sync_api")
    try:
        pw = sync_api.sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as e:
        pytest.skip(f"chromium is not available: {e}")
    yield b
    b.close()
    pw.stop()

def _open(chromium, host, key):
    ctx = chromium.new_context(bypass_csp=True, viewport={"width": 1280, "height": 860})
    ctx.route("https://gallery.test/**", host.handle)
    ctx.add_init_script(f"localStorage.setItem('picks:/g/{PAGE_GID}/:welcomed', '1')")
    page = ctx.new_page()
    page.goto(PAGE_BASE + "#k=" + key)
    page.wait_for_selector(".cell")
    return ctx, page

def test_the_page_closes_the_gallery_after_asking(page_gallery, chromium):
    from latens_arca import signata
    folder, key = page_gallery
    from plugins import gallery as G
    gen = secrets.token_hex(8)
    host = CloseHost(folder, gen)
    ctx, page = _open(chromium, host, key)
    assert page.locator("#closegb").is_visible()
    assert page.locator("#closegb").inner_text() == "I'm done, close my gallery"
    page.locator(".cell").nth(0).click()
    page.locator("#pr").click()
    page.locator("#done").click()

    page.wait_for_function("document.getElementById('closeg').hidden")
    assert not page.locator("#closegb").is_visible()
    page.locator("#send").click()
    page.wait_for_function("!document.getElementById('closeg').hidden")
    page.locator("#closegb").click()
    assert page.locator("#closeask").is_visible()
    text = page.locator("#closeask").inner_text()
    assert "Closing ends the link for everyone who has it." in text and "Your picks are not sent yet." not in text
    page.locator("#closekeep").click()
    assert not page.locator("#closeask").is_visible() and host.posted is None
    page.locator("#closegb").click()
    page.locator("#closego").click()
    page.wait_for_function("document.body.innerText.includes('This gallery has been closed.')")
    d, g = host.posted
    assert g == gen
    env = base64.urlsafe_b64decode(d + "=" * (-len(d) % 4))
    body = json.loads(signata.open_link("close", PAGE_GID, G.key_bytes(key), env))
    assert body["v"] == 1 and body["gen"] == gen and re.fullmatch(r"[0-9a-f]{32}", body["id"])
    assert len(env) <= signata.PURPOSES["close"].max_len
    ctx.close()

def test_no_button_without_the_gates_generation(page_gallery, chromium):
    folder, key = page_gallery
    ctx, page = _open(chromium, CloseHost(folder, ""), key)
    assert not page.locator("#closegb").is_visible()
    ctx.close()

WORD_GID = "g-galClosePage2AAAAAAAAAA"

def test_after_closing_a_passphrase_gallery_the_page_says_closed_not_asks_again(page_gallery, chromium, tmp_path):

    from PIL import Image
    from plugins import gallery as G
    assert len(WORD_GID) == len(PAGE_GID)
    link_key, word = G.new_key(), "koala gloss cheer jiffy guide"
    src = tmp_path / "src"
    src.mkdir()
    for i, col in enumerate(((120, 90, 60), (60, 90, 120)), 1):
        Image.new("RGB", (400, 300), col).save(src / f"img{i}.jpg", "JPEG")
    out = G.build(WORD_GID, src, G.codeword_key(link_key, WORD_GID, word),
                  picks=dict(retouch=2, market=2, email="", ref=WORD_GID, post=True),
                  brand=dict(client="The Sample Family", studio="Sample Studio", what="Family session"))
    host = CloseHost(out.out_dir, secrets.token_hex(8))
    base = PAGE_BASE.replace(PAGE_GID, WORD_GID)
    ctx = chromium.new_context(bypass_csp=True, viewport={"width": 1280, "height": 860})
    ctx.route("https://gallery.test/**", host.handle)
    ctx.add_init_script(f"localStorage.setItem('picks:/g/{WORD_GID}/:welcomed', '1')")
    page = ctx.new_page()
    try:
        page.goto(base + "#k=" + link_key + "&c=1")
        page.locator("#msgact input[type=password]").fill(word)
        page.locator("#msgact button[type=submit]").click()
        page.wait_for_selector(".cell", timeout=60000)
        page.locator("#closegb").click()
        page.locator("#closego").click()
        page.wait_for_function("document.body.innerText.includes('This gallery has been closed.')", timeout=30000)
        assert host.posted is not None and host.posted[1] == host.gen
        assert page.locator("#msgact input[type=password]").count() == 0
        assert "protected by a passphrase" not in page.locator("body").inner_text()
        page.reload()
        page.wait_for_selector("#msgact input[type=password]")
    finally:
        ctx.close()

