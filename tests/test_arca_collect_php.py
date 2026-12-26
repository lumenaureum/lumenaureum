import hashlib
import http.client
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.real_clock("sets carry epoch deadlines that the collect script and the app compare with the real time; no calendar date is read")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from helpers_tools import need_tool
import helpers_arca as HA

ASSETS = ROOT / "plugins" / "arca_assets"
SET = "c-TestSet" + "A" * 15
assert re.fullmatch(r"c-[A-Za-z0-9_-]{22}", SET)
ROUTER = r"""<?php
require __DIR__ . '/https-prepend.php';   // PHP's server before 8.4 runs no auto_prepend_file for a router
$u = (string)parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH);
if (preg_match('#^/(c-[A-Za-z0-9_-]{22})/$#', $u, $m)) { require __DIR__ . '/web/' . $m[1] . '/collect.php'; return true; }
if (preg_match('#^/c-[A-Za-z0-9_-]{22}/collect\.php$#', $u)) { return false; }
http_response_code(403);
return true;
"""
REAL = "collect.php runs in its own PHP server process and reads the real clock"

def state(parts=2, until=None, extra=None, studio="", contact=""):
    import arcacollect
    raw = arcacollect.state_text(parts, until if until is not None else time.time() + 30 * 86400, studio, contact)
    if extra:
        raw = raw.decode()
        for k, v in extra.items():
            raw = re.sub(rf"^{k}=.*$", f"{k}={v}", raw, flags=re.M) if re.search(rf"^{k}=", raw, re.M) else raw + f"{k}={v}\n"
        raw = raw.encode()
    return raw

@pytest.fixture
def site(tmp_path):
    php = need_tool("php")
    d = tmp_path / "web" / SET
    d.mkdir(parents=True)
    shutil.copy(ASSETS / "collect.php", d / "collect.php")
    shutil.copy(ASSETS / "htaccess", d / ".htaccess")
    parts = {1: os.urandom(300_000), 2: os.urandom(1000)}
    for n, b in parts.items():
        (d / f"arca-{n}.bin").write_bytes(b)
    (d / "state.php").write_bytes(state(2, studio="Lane Studio", contact="studio@example.com"))
    (tmp_path / "router.php").write_text(ROUTER)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    env = dict(os.environ, PHP_CLI_SERVER_WORKERS="4")
    p = subprocess.Popen(HA.php_cmd(php, tmp_path) + ["-S", f"127.0.0.1:{port}", "-t", str(tmp_path / "web"), str(tmp_path / "router.php")],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, cwd=str(tmp_path))
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    yield port, d, parts
    p.terminate()
    p.wait(timeout=10)

def call(port, method, path, headers=None, body=None, https=True):

    h = dict(headers or {})
    if https:
        h.update(HA.TLS)
    if body is not None:
        h.setdefault("Content-Type", "application/x-www-form-urlencoded")
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    out = (r.status, {k.lower(): v for k, v in r.getheaders()}, [v for k, v in r.getheaders() if k.lower() == "set-cookie"], data)
    c.close()
    return out

def base(path=""):
    return f"/{SET}/{path}"

def claim(port, n=1, ck=True):
    st, h, cookies, body = call(port, "POST", base("collect.php"), {"Cookie": "ck=1"} if ck else None, f"part={n}")
    assert st == 303, body
    tok = re.search(rf"t{n}=([A-Za-z0-9_-]{{43}});", cookies[0]).group(1)
    return tok, h, cookies

def st_text(d):
    return (d / "state.php").read_bytes()

def settled(d, pattern, seconds=10):

    end = time.time() + seconds
    while True:
        raw = st_text(d).decode()
        if re.search(pattern, raw, re.M) or time.time() > end:
            return raw
        time.sleep(0.05)

@pytest.mark.real_clock(REAL)
def test_the_landing_page_changes_nothing_and_shows_each_part(site):
    port, d, _parts = site
    before = st_text(d), sorted(p.name for p in d.iterdir())
    for _ in range(3):
        st, h, cookies, body = call(port, "GET", base())
        assert st == 200
    assert (st_text(d), sorted(p.name for p in d.iterdir() if p.name != "lock.php")) == before
    page = body.decode()
    assert "Collect part 1" in page and "Collect part 2" in page and 'name="part" value="1"' in page
    assert "Lane Studio" in page and "studio@example.com" in page
    assert "passphrase" in page and "the words" not in page.lower()
    assert "If Safari asks whether to allow downloads, choose Allow." in page
    m = re.search(r"script-src 'sha384-([^']+)'", h["content-security-policy"])
    js = re.search(r"<script>(.*?)</script>", page, re.S).group(1)
    import base64
    assert m and base64.b64decode(m.group(1)) == hashlib.sha384(js.encode()).digest()
    assert "default-src 'none'" in h["content-security-policy"] and "connect-src" not in h["content-security-policy"]
    assert h["cache-control"] == "no-store"
    assert any(c.startswith("ck=1;") for c in cookies)
    for bad in ("escrow", "insurance", "safe copy", "hand over", "arca", "laa"):
        assert bad not in page.lower()

@pytest.mark.real_clock(REAL)
def test_the_phone_question_covers_the_buttons(site):
    port, _d, _p = site
    st, _h, _c, body = call(port, "GET", base(), {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148"})
    page = body.decode()
    assert st == 200 and '<body class="phone">' in page
    assert "Save this file to your computer first, then open it. It may not open on a phone. Are you on a computer right now?" in page
    assert "I&#039;m on a computer - show the collect buttons" in page or "I'm on a computer - show the collect buttons" in page
    assert ".phone .parts{display:none}" in page and ".phone .pc:checked~.parts{display:block}" in page
    st, _h, _c, body = call(port, "GET", base(), {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0"})
    assert '<body class="">' in body.decode()

@pytest.mark.real_clock(REAL)
def test_https_is_required(site):
    port, d, _p = site
    before = st_text(d)
    for method, path, body in (("GET", base(), None), ("POST", base("collect.php"), "part=1"), ("GET", base("collect.php?p=1"), None)):
        st, _h, cookies, _b = call(port, method, path, body=body, https=False)
        assert st == 403 and not cookies
    assert st_text(d) == before and (d / "arca-1.bin").is_file()

@pytest.mark.real_clock(REAL)
def test_two_collects_at_once_one_wins(site):
    port, d, parts = site
    out = []
    gate = threading.Barrier(4)

    def go():
        gate.wait(10)
        out.append(call(port, "POST", base("collect.php"), {"Cookie": "ck=1"}, "part=1"))
    ts = [threading.Thread(target=go) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    codes = sorted(o[0] for o in out)
    assert codes == [303, 410, 410, 410]
    won = next(o for o in out if o[0] == 303)
    assert won[1]["location"] == "collect.php?p=1"
    ck = won[2][0]
    assert re.fullmatch(rf"t1=[A-Za-z0-9_-]{{43}}; Max-Age=\d+; Path=/{SET}/; Secure; HttpOnly; SameSite=Strict", ck)
    lost = next(o for o in out if o[0] == 410)
    assert "This part was already collected." in lost[3].decode() and "studio@example.com" in lost[3].decode()
    tok = re.search(r"t1=([^;]+)", ck).group(1)
    h = hashlib.sha384(tok.encode()).hexdigest()
    assert not (d / "arca-1.bin").exists() and (d / f"claimed-1-{h[:16]}.bin").read_bytes() == parts[1]
    assert re.search(rf"^p1=claimed:{h}:\d+$", st_text(d).decode(), re.M) and len(h) == 96
    assert re.search(r"^p2=waiting$", st_text(d).decode(), re.M) and (d / "arca-2.bin").is_file()
    assert tok.encode() not in st_text(d)

@pytest.mark.real_clock(REAL)
def test_the_download_needs_the_cookie_and_t_only_without_one(site):
    port, d, parts = site
    st, h, cookies, _b = call(port, "POST", base("collect.php"), None, "part=2")
    assert st == 303 and h["location"].startswith("collect.php?p=2&t=")
    tok = h["location"].split("&t=", 1)[1]
    assert cookies and f"t2={tok};" in cookies[0]
    assert call(port, "GET", base("collect.php?p=2"))[0] == 403
    st, hh, _c, body = call(port, "GET", base("collect.php?p=2"), {"Cookie": f"t2={tok}"})
    assert st == 200 and body == parts[2]
    assert hh["content-type"] == "application/octet-stream" and hh["accept-ranges"] == "bytes"
    assert hh["content-disposition"] == 'attachment; filename="Sealed photos - Part 2 of 2.html"'
    assert hh["cache-control"] == "no-store"
    st, _h, _c, body = call(port, "GET", base(f"collect.php?p=2&t={tok}"))
    assert st == 200 and body == parts[2]
    other = "A" * 43
    assert call(port, "GET", base(f"collect.php?p=2&t={tok}"), {"Cookie": f"t2={other}"})[0] == 403
    assert call(port, "GET", base(f"collect.php?p=2&t={other}"))[0] == 403
    assert call(port, "GET", base("collect.php?p=1"), {"Cookie": f"t1={tok}"})[0] == 403
    assert re.search(r"^m2=url$", st_text(d).decode(), re.M)

@pytest.mark.real_clock(REAL)
def test_a_part_collected_with_the_cookie_never_takes_t(site):

    port, d, parts = site
    tok, h, _c = claim(port, 1)
    assert h["location"] == "collect.php?p=1"
    assert re.search(r"^m1=cookie$", st_text(d).decode(), re.M)
    assert call(port, "GET", base(f"collect.php?p=1&t={tok}"))[0] == 403
    st, _h, _c, body = call(port, "GET", base("collect.php?p=1"), {"Cookie": f"t1={tok}"})
    assert st == 200 and body == parts[1]
    assert call(port, "GET", base(f"collect.php?p=1&t={tok}"))[0] == 403

    h1 = hashlib.sha384(tok.encode()).hexdigest()
    raw = re.sub(r"^m1=.*\n", "", st_text(d).decode(), flags=re.M)
    (d / "state.php").write_text(raw)
    assert call(port, "GET", base(f"collect.php?p=1&t={tok}"))[0] == 200 and h1 in raw

@pytest.mark.real_clock(REAL)
def test_the_way_is_dropped_with_the_token(site):
    port, d, _parts = site
    now = int(time.time())
    h1 = "a" * 96
    (d / "arca-1.bin").rename(d / f"claimed-1-{h1[:16]}.bin")
    (d / "state.php").write_bytes(state(2, extra={"p1": f"claimed:{h1}:{now - 86401}", "m1": "cookie"}))
    assert call(port, "GET", base("collect.php?s=1"))[0] == 204
    t = st_text(d).decode()
    assert re.search(r"^p1=unfinished:", t, re.M) and "m1=" not in t

@pytest.mark.real_clock(REAL)
def test_ranges_resume_and_stay_after_done(site):
    port, d, parts = site
    tok, _h, _c = claim(port)
    ck = {"Cookie": f"t1={tok}"}
    size = len(parts[1])
    st, h, _c, body = call(port, "GET", base("collect.php?p=1"), dict(ck, Range="bytes=0-99"))
    assert st == 206 and body == parts[1][:100] and h["content-range"] == f"bytes 0-99/{size}"
    assert re.search(r"^p1=claimed:", settled(d, r"^r1=0-99$"), re.M) and "r1=0-99" in st_text(d).decode()
    st, h, _c, body = call(port, "GET", base("collect.php?p=1"), dict(ck, Range="bytes=100-"))
    assert st == 206 and body == parts[1][100:] and h["content-range"] == f"bytes 100-{size - 1}/{size}"
    assert re.search(r"^p1=done:[0-9a-f]{96}:\d+:\d+$", settled(d, r"^p1=done:"), re.M)
    assert "r1=" not in st_text(d).decode()
    done_line = re.search(r"^p1=.*$", st_text(d).decode(), re.M).group(0)

    res = []

    def get(rng):
        res.append((rng, call(port, "GET", base("collect.php?p=1"), dict(ck, Range=rng))))
    ts = [threading.Thread(target=get, args=(f"bytes={i * 1000}-{i * 1000 + 999}",)) for i in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    for rng, (st, _h, _c, body) in res:
        a, b = map(int, rng[6:].split("-"))
        assert st == 206 and body == parts[1][a:b + 1]
    st, _h, _c, body = call(port, "GET", base("collect.php?p=1"), dict(ck, Range="bytes=-10"))
    assert st == 206 and body == parts[1][-10:]
    st, _h, _c, body = call(port, "GET", base("collect.php?p=1"), dict(ck, Range="bytes=0-1,5-6"))
    assert st == 200 and body == parts[1]
    st, _h, _c, body = call(port, "GET", base("collect.php?p=1"), dict(ck, Range="bytes=0-9", **{"If-Range": '"other"'}))
    assert st == 200 and body == parts[1]
    st, h, _c, _b = call(port, "GET", base("collect.php?p=1"), dict(ck, Range=f"bytes={size}-"))
    assert st == 416 and h["content-range"] == f"bytes */{size}"
    assert re.search(r"^p1=.*$", st_text(d).decode(), re.M).group(0) == done_line
    assert call(port, "GET", base("collect.php?p=1"), {"Range": "bytes=0-9"})[0] == 403

@pytest.mark.real_clock(REAL)
def test_the_clean_up_after_an_hour_a_day_and_the_window(site):
    port, d, parts = site
    now = int(time.time())
    h1, h2 = "a" * 96, "b" * 96
    (d / "arca-1.bin").rename(d / f"claimed-1-{h1[:16]}.bin")
    (d / "arca-2.bin").rename(d / f"claimed-2-{h2[:16]}.bin")

    (d / "state.php").write_bytes(state(2, extra={"p1": f"done:{h1}:{now - 7200}:{now - 3540}", "p2": f"claimed:{h2}:{now - 82800}"}))
    assert call(port, "GET", base("collect.php?s=1"))[0] == 204
    assert (d / f"claimed-1-{h1[:16]}.bin").exists() and (d / f"claimed-2-{h2[:16]}.bin").exists()

    (d / "state.php").write_bytes(state(2, extra={"p1": f"done:{h1}:{now - 7200}:{now - 3601}", "p2": f"claimed:{h2}:{now - 86401}"}))
    st, _h, _c, body = call(port, "GET", base())
    assert st == 200
    assert not list(d.glob("claimed-*"))
    t = st_text(d).decode()
    assert re.search(rf"^p1=done:-:{now - 7200}:{now - 3601}$", t, re.M)
    assert re.search(rf"^p2=unfinished:{now - 86401}:\d+$", t, re.M)
    assert body.decode().count("Collected") == 2

    (d / "arca-1.bin").write_bytes(parts[1])
    (d / "state.php").write_bytes(state(1, until=now - 1))
    st, _h, _c, body = call(port, "POST", base("collect.php"), {"Cookie": "ck=1"}, "part=1")
    assert st == 410 and "No longer available" in body.decode()
    assert not (d / "arca-1.bin").exists() and re.search(r"^p1=expired:\d+$", st_text(d).decode(), re.M)

@pytest.mark.real_clock(REAL)
def test_the_landing_page_says_collect_resume_or_collected(site):
    port, d, _p = site
    tok, _h, _c = claim(port, 1)
    st, _h, _c, body = call(port, "GET", base(), {"Cookie": f"ck=1; t1={tok}"})
    page = body.decode()
    assert "Part 1 of 2: Resume download" in page and 'href="collect.php?p=1"' in page and "Collect part 2" in page
    st, _h, _c, body = call(port, "GET", base(), {"Cookie": "ck=1"})
    page = body.decode()
    assert "Part 1 of 2: Collected" in page and "Resume" not in page and "http-equiv=\"refresh\"" not in page

    st, _h, _c, body = call(port, "GET", base())
    assert '<meta http-equiv="refresh" content="0;url=collect.php?r=1">' in body.decode()
    st, _h, _c, body = call(port, "GET", base("collect.php?r=1"))
    assert "refresh" not in body.decode()

    st, h, _c, _b = call(port, "POST", base("collect.php"), {"Cookie": f"ck=1; t1={tok}"}, "part=1")
    assert st == 303 and h["location"] == "collect.php?p=1"

@pytest.mark.real_clock(REAL)
def test_a_collect_from_another_site_is_refused(site):
    port, d, _p = site
    assert call(port, "POST", base("collect.php"), {"Origin": "https://elsewhere.example"}, "part=1")[0] == 403
    assert call(port, "POST", base("collect.php"), {"Sec-Fetch-Site": "cross-site"}, "part=1")[0] == 403
    assert call(port, "POST", base("collect.php"), None, "part=3")[0] == 404
    assert call(port, "POST", base("collect.php"), None, "part=../state")[0] == 404
    assert (d / "arca-1.bin").is_file()

@pytest.mark.real_clock(REAL)
def test_nothing_is_served_by_name(site):
    port, d, _p = site
    tok, _h, _c = claim(port, 1)
    h = hashlib.sha384(tok.encode()).hexdigest()
    for n in ("arca-2.bin", "state.php", f"claimed-1-{h[:16]}.bin", "lock.php", ".htaccess"):
        st, _h, _c, body = call(port, "GET", base(n))
        assert st == 403 and not body, n

    ht = (ASSETS / "htaccess").read_text()
    assert "DirectoryIndex collect.php" in ht and "Options -Indexes" in ht
    assert "RewriteRule ^$ collect.php [L]" in ht and "RewriteRule !^collect\\.php$ - [F,L]" in ht
    assert '<FilesMatch "^(arca-.*|claimed-.*|state\\.php.*|lock\\.php|.*\\.tmp)$">\n  Require all denied' in ht

    r = subprocess.run([need_tool("php"), str(d / "state.php")], capture_output=True)
    assert r.returncode == 0 and r.stdout == b""

@pytest.mark.real_clock(REAL)
def test_the_app_reads_the_state_through_the_host_not_the_web(site):
    import arcacollect
    port, d, _p = site
    tok, _h, _c = claim(port, 1)
    st, _h, _c, body = call(port, "GET", base("collect.php?s=1"))
    assert st == 204 and body == b""
    st, _h, _c, body = call(port, "GET", base("collect.php?status=1"))
    assert b"claimed" not in body and tok.encode() not in body

    class Folder:
        def stat(self, name):
            p = d.parent / name
            return p.stat().st_size if p.exists() else None

        def get_stream(self, name, w):
            w.write((d.parent / name).read_bytes())
    got = arcacollect.read_status(SET, host=Folder())
    assert got[1].state == "claimed" and got[1].claimed_at and got[2].state == "waiting"

def test_collect_php_keeps_to_php_74_and_parses():
    src = (ASSETS / "collect.php").read_text()
    code = "\n".join(l_.split("//", 1)[0] for l_ in src.splitlines())
    for pat in (r"\bfn\s*\(", r"\bmatch\s*\(", r"str_starts_with|str_ends_with|str_contains", r"\?->", r"#\[",
                r"^\s*(public|private|protected)\s+(int|string|bool|array|float|\?)", r"\benum\s+\w+"):
        assert not re.search(pat, code, re.M), pat
    r = subprocess.run([need_tool("php"), "-l", str(ASSETS / "collect.php")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    low = src.lower()
    for bad in ("escrow", "insurance", "safe copy", "hand over", "the words"):
        assert bad not in low

@pytest.mark.real_clock(REAL)
def test_collect_works_from_a_real_browser(site):

    sync_api = pytest.importorskip("playwright.sync_api")
    port, d, parts = site
    try:
        pw = sync_api.sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as e:
        pytest.skip(f"chromium is not available: {e}")
    try:
        ctx = b.new_context(accept_downloads=True, extra_http_headers=dict(HA.TLS),
                            viewport={"width": 1280, "height": 860})
        page = ctx.new_page()
        sent = []
        page.on("request", lambda r: sent.append(r.headers.get("origin")) if r.method == "POST" else None)
        page.goto(f"http://127.0.0.1:{port}{base()}")
        assert page.evaluate("document.querySelector('meta[name=referrer]').content") == "same-origin"
        with page.expect_download(timeout=30000) as dl:
            page.locator("form.part button", has_text="Collect part 1").click()
        assert sent == [f"http://127.0.0.1:{port}"]
        assert Path(dl.value.path()).read_bytes() == parts[1]
        assert re.search(r"^p1=(claimed|done):", settled(d, r"^p1=done:"), re.M)
        ctx.close()
    finally:
        b.close()
        pw.stop()

@pytest.mark.real_clock(REAL)
def test_a_header_a_client_sends_never_counts_as_https(site):

    port, d, _p = site
    before = st_text(d)
    for h in ({"X-Forwarded-Proto": "https"}, {"X-Forwarded-SSL": "on"}, {"CF-Visitor": '{"scheme":"https"}'},
              {"Forwarded": "for=192.0.2.1;proto=https"}):
        for method, path, body in (("GET", base(), None), ("POST", base("collect.php"), "part=1")):
            st, _h, cookies, _b = call(port, method, path, headers=h, body=body, https=False)
            assert st == 403 and not cookies, (h, method)
    assert st_text(d) == before and (d / "arca-1.bin").is_file()

@pytest.mark.real_clock(REAL)
def test_no_lock_no_collect(site):

    port, d, _p = site
    (d / "lock.php").mkdir()
    before = st_text(d)
    for method, path, body in (("GET", base(), None), ("POST", base("collect.php"), "part=1")):
        st, h, cookies, b = call(port, method, path, body=body)
        assert st == 503 and h.get("retry-after") == "60" and not [c_ for c_ in cookies if c_.startswith("t1=")]
        assert b"try again" in b
    assert st_text(d) == before and (d / "arca-1.bin").is_file()
    (d / "lock.php").rmdir()
    assert call(port, "POST", base("collect.php"), body="part=1")[0] == 303

@pytest.mark.real_clock(REAL)
def test_a_collect_whose_state_cannot_be_saved_puts_the_part_back(tmp_path):

    import resource
    import signal
    php = need_tool("php")
    d = tmp_path / "web" / SET
    d.mkdir(parents=True)
    shutil.copy(ASSETS / "collect.php", d / "collect.php")
    (d / "arca-1.bin").write_bytes(b"x" * 100)
    (d / "state.php").write_bytes(state(1))
    (tmp_path / "router.php").write_text(ROUTER)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()

    def small_files():
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (100, 100))
    p = subprocess.Popen(HA.php_cmd(php, tmp_path) + ["-S", f"127.0.0.1:{port}", "-t", str(tmp_path / "web"),
                                                      str(tmp_path / "router.php")],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(tmp_path), preexec_fn=small_files)
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.05)
        before = st_text(d)
        st, _h, cookies, b = call(port, "POST", base("collect.php"), body="part=1")
        assert st == 503 and b"try again" in b and not [c_ for c_ in cookies if c_.startswith("t1=")]
        assert (d / "arca-1.bin").read_bytes() == b"x" * 100 and not list(d.glob("claimed-*"))
        assert st_text(d) == before
    finally:
        p.terminate()
        p.wait(timeout=10)

