import io
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.real_clock("sets carry epoch deadlines that the collect script and the app compare with the real time; no calendar date is read")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from helpers_tools import need_tool
from test_gallery_expiry import env

PUBLIC = "https://www.example.com/g/"
ROUTER = r"""<?php
require __DIR__ . '/https-prepend.php';   // PHP's server before 8.4 runs no auto_prepend_file for a router
$u = (string)parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH);
if (preg_match('#^/g/(c-[A-Za-z0-9_-]{22})/$#', $u, $m)) { require __DIR__ . '/web/g/' . $m[1] . '/collect.php'; return true; }
if (preg_match('#^/g/c-[A-Za-z0-9_-]{22}/collect\.php$#', $u)) { return false; }
http_response_code(403);
return true;
"""

class Folder:

    def __init__(self, root):
        self.root = Path(root)

    def session(self):
        import contextlib
        return contextlib.nullcontext(self)

    def put_stream(self, name, reader, content_type=None, cache_control=None):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(reader.read())

    def get_stream(self, name, w):
        w.write((self.root / name).read_bytes())

    def stat(self, name):
        p = self.root / name
        return p.stat().st_size if p.is_file() else None

    def list(self, prefix=""):
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*")
                      if p.is_file() and p.relative_to(self.root).as_posix().startswith(prefix))

    def delete(self, name):
        (self.root / name).unlink(missing_ok=True)

    def remove_dir(self, prefix):
        try:
            (self.root / prefix.rstrip("/")).rmdir()
        except OSError:
            pass

def parts(tmp_path, n=2):
    out = []
    for i in range(1, n + 1):
        p = tmp_path / f"part{i}.html"
        p.write_bytes(os.urandom(5000 + i))
        out.append(p)
    return out

def test_a_set_goes_up_in_its_own_folder_and_gives_the_link(tmp_path):
    import arcacollect
    host = Folder(tmp_path / "host")
    files = parts(tmp_path)
    seen = []
    up = arcacollect.upload_set(files, time.time() + 86400, "https://www.example.com/g", studio="Lane  Studio",
                                contact="studio@example.com", host=host, progress=lambda d, t: seen.append((d, t)))
    assert re.fullmatch(r"c-[A-Za-z0-9_-]{22}", up.set_id)
    assert up.link == f"https://www.example.com/g/{up.set_id}/"
    assert up.host_paths == [f"{up.set_id}/arca-1.bin", f"{up.set_id}/arca-2.bin"]
    d = tmp_path / "host" / up.set_id
    assert sorted(p.name for p in d.iterdir()) == [".htaccess", "arca-1.bin", "arca-2.bin", "collect.php", "state.php"]
    assert (d / "arca-2.bin").read_bytes() == files[1].read_bytes()
    assert (d / "collect.php").read_bytes() == (arcacollect.ASSETS / "collect.php").read_bytes()
    st = (d / "state.php").read_bytes()
    assert st.startswith(b"<?php exit; ?>\n") and b"parts=2\n" in st and b"p1=waiting\np2=waiting\n" in st
    assert b"contact=studio@example.com" in st and b"Lane" not in st
    assert seen[0] == (0, 5) and seen[-1] == (5, 5)
    assert arcacollect.new_set_id() != arcacollect.new_set_id()
    arcacollect.remove_set(up.set_id, host=host)
    assert not d.exists()

class NoDotList(Folder):

    def list(self, prefix=""):
        return [n for n in super().list(prefix) if not n.rsplit("/", 1)[-1].startswith(".")]

def test_a_removed_set_leaves_no_folder_where_the_listing_hides_dot_files(tmp_path):
    import arcacollect
    host = NoDotList(tmp_path / "host")
    up = arcacollect.upload_set(parts(tmp_path), time.time() + 86400, "https://www.example.com/g", host=host)
    d = tmp_path / "host" / up.set_id
    assert (d / ".htaccess").is_file() and ".htaccess" not in " ".join(host.list(up.set_id + "/"))
    arcacollect.remove_set(up.set_id, host=host)
    assert not d.exists()

def test_a_static_web_host_cannot_carry_a_set(tmp_path, monkeypatch):
    import arcacollect
    from plugins import gallery as G
    monkeypatch.setattr(G, "static_host", lambda: True)
    with pytest.raises(arcacollect.NoCollectHere):
        arcacollect.upload_set(parts(tmp_path, 1), time.time() + 60, PUBLIC)
    monkeypatch.setattr(G, "has_host", lambda: True)
    ok, why = arcacollect.host_supports_arca()
    assert not ok and "can't carry sealed files (see Settings, Online galleries)" in why and "PHP" not in why

def test_each_state_line_reads_as_it_stands_now():
    import arcacollect as A
    now = 1_800_000_000
    h = "a" * 96
    until = now + 1000
    assert A.part_status("waiting", until, now).state == "waiting"
    assert A.part_status("waiting", now - 1, now) == A.PartStatus("expired", None, None, now - 1)
    assert A.part_status(f"claimed:{h}:{now - 60}", until, now) == A.PartStatus("claimed", now - 60, None, None)
    assert A.part_status(f"claimed:{h}:{now - 86401}", until, now).state == "unfinished"
    assert A.part_status(f"done:{h}:{now - 99}:{now - 9}", until, now) == A.PartStatus("done", now - 99, now - 9, None)
    assert A.part_status(f"done:-:{now - 99}:{now - 9}", until, now).state == "done"
    assert A.part_status(f"unfinished:{now - 9}:{now}", until, now).state == "unfinished"
    assert A.part_status(f"expired:{now}", until, now).state == "expired"
    for odd in (f"claimed:{'a' * 64}:{now - 60}", f"done:{'a' * 64}:{now - 99}:{now - 9}", f"claimed:{'A' * 96}:{now - 60}"):
        assert A.part_status(odd, until, now).state == "waiting"
    assert A.parse_state(b"parts=1\nuntil=5\n") is None
    assert A.parse_state(A.state_text(3, 77))[0:2] == (3, 77)

@pytest.fixture
def db():
    con = sqlite3.connect(":memory:")
    con.execute("""CREATE TABLE arca_files (id INTEGER PRIMARY KEY, session_id INTEGER, part INTEGER, parts INTEGER,
                   set_id TEXT, made_at TEXT, photo_count INTEGER, bytes INTEGER, fingerprint TEXT, host_path TEXT,
                   collect_state TEXT, collected_at TEXT, host_fp TEXT, host_name TEXT, host_gone TEXT)""")
    yield con
    con.close()

def test_the_check_maps_states_to_rows_and_history(tmp_path, db):
    import arcacollect as A
    host = Folder(tmp_path / "host")
    now = int(time.time())
    s1, s2 = A.new_set_id(), A.new_set_id()
    h = "c" * 96
    host.put_stream(f"{s1}/state.php", io.BytesIO(A.state_text(3, now + 999).replace(
        b"p1=waiting\np2=waiting\np3=waiting", f"p1=done:{h}:{now - 600}:{now - 300}\np2=claimed:{h}:{now - 90000}\np3=claimed:{h}:{now - 60}".encode())))
    host.put_stream(f"{s2}/state.php", io.BytesIO(A.state_text(1, now - 5)))
    rows = [(1, 7, 1, 3, s1, f"{s1}/arca-1.bin", "waiting"), (2, 7, 2, 3, s1, f"{s1}/arca-2.bin", "claimed"),
            (3, 7, 3, 3, s1, f"{s1}/arca-3.bin", "waiting"), (4, 8, 1, 1, s2, f"{s2}/arca-1.bin", "waiting"),
            (5, 8, 1, 1, "old", "c-" + "Z" * 22 + "/arca-1.bin", "replaced")]
    db.executemany("INSERT INTO arca_files (id, session_id, part, parts, set_id, host_path, collect_state) VALUES (?,?,?,?,?,?,?)", rows)
    said = []
    n = A.sync_rows(db, lambda text, sid=None: said.append((sid, text)), host=host)
    got = {r[0]: (r[1], r[2]) for r in db.execute("SELECT id, collect_state, collected_at FROM arca_files")}
    assert got[1] == ("collected", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 300)))
    assert got[2][0] == "unfinished" and got[3][0] == "claimed" and got[4][0] == "expired" and got[5][0] == "replaced"
    assert n == 4
    assert sorted(said) == [(7, "Sealed file collected (part 1 of 3)"),
                            (7, "Sealed file: collect started, not finished (part 2 of 3)"),
                            (8, "Sealed file not collected")]
    said.clear()
    assert A.sync_rows(db, lambda text, sid=None: said.append(text), host=host) == 0 and not said
    db.execute("DROP TABLE arca_files")
    assert A.sync_rows(db, lambda *a, **k: None, host=host) == 0

def test_the_regular_check_reads_sealed_files(env):

    import arcacollect
    from test_gallery_expiry import E as E_
    A, c, _G, host = env
    now = int(time.time())
    sid_ = arcacollect.new_set_id()
    (host / sid_).mkdir()
    (host / sid_ / "state.php").write_bytes(arcacollect.state_text(1, now + 9999).replace(
        b"p1=waiting", f"p1=done:{'c' * 96}:{now - 600}:{now - 300}".encode()))
    con = A.connect()
    con.execute("""INSERT INTO arca_files (session_id, part, parts, set_id, made_at, fingerprint, host_path)
                   VALUES (1, 1, 1, ?, ?, ?, ?)""", ("s" * 22, "2026-12-03T00:00:00Z", "f" * 96, f"{sid_}/arca-1.bin"))
    con.commit()
    con.close()
    c.post("/gallery/sync", environ_base=E_)
    con = A.connect()
    try:
        assert con.execute("SELECT collect_state FROM arca_files").fetchone()[0] == "collected"
        assert [tuple(r) for r in con.execute("SELECT action, who FROM audit WHERE action LIKE 'Sealed file%'")] == \
            [("Sealed file collected", "Lumen Aureum")]
    finally:
        con.close()

@pytest.fixture
def served(tmp_path, monkeypatch):

    php = need_tool("php")
    web = tmp_path / "web" / "g"
    web.mkdir(parents=True)
    (tmp_path / "router.php").write_text(ROUTER)
    procs = {}

    def start(router):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        import helpers_arca as HA
        args = HA.php_cmd(php, tmp_path) + ["-S", f"127.0.0.1:{port}", "-t", str(tmp_path / "web")] + (
            [str(tmp_path / router)] if isinstance(router, str) else [str(tmp_path / "router.php")] if router else [])
        procs[port] = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       env=dict(os.environ, PHP_CLI_SERVER_WORKERS="4"), cwd=str(tmp_path))
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.05)
        import hostcheck
        real = hostcheck._http

        def http(m, u, headers=None, **kw):
            h = dict(headers or {})
            if u.startswith("https://www.example.com/"):
                h["X-Test-Tls"] = "on"
            u = re.sub(r"^https?://www\.example\.com/", f"http://127.0.0.1:{port}/", u)
            return real(m, u, headers=h, **kw)
        monkeypatch.setattr(hostcheck, "HTTP", http)
        return Folder(web)
    yield start
    for p in procs.values():
        p.terminate()
        p.wait(timeout=10)

@pytest.mark.real_clock("collect.php runs in its own PHP server process and reads the real clock")
def test_setup_check_passes_a_host_that_keeps_the_files_behind_the_script(served, tmp_path):
    import hostcheck
    host = served(True)
    r = hostcheck.collect_check(host, PUBLIC)
    assert r == dict(ok=True, https=True, detail="")
    assert not list((tmp_path / "web" / "g").iterdir())
    assert hostcheck.arca_verdict(dict(kind="ok", arca=r)) == (True, "")

@pytest.mark.real_clock("collect.php runs in its own PHP server process and reads the real clock")
def test_setup_check_refuses_a_host_that_hands_files_out_by_name(served, tmp_path):
    import hostcheck
    host = served(False)
    r = hostcheck.collect_check(host, PUBLIC)
    assert r["ok"] is False and r["https"] is True
    ok, why = hostcheck.arca_verdict(dict(kind="ok", arca=r))
    assert not ok and why.startswith("The web host failed the check for sealed files: ")
    assert not [p for p in (tmp_path / "web" / "g").iterdir() if p.name.startswith("c-")]

@pytest.mark.real_clock("collect.php runs in its own PHP server process and reads the real clock")
def test_the_status_read_pokes_the_clean_up_then_reads_through_the_host(served, tmp_path):
    import arcacollect as A
    host = served(True)
    files = parts(tmp_path, 1)
    up = A.upload_set(files, time.time() - 1, PUBLIC, host=host)
    st = A.read_status(up.set_id, host=host, base_url=PUBLIC)
    assert st[1].state == "expired"
    assert not (tmp_path / "web" / "g" / up.set_id / "arca-1.bin").exists()
    assert b"p1=expired:" in (tmp_path / "web" / "g" / up.set_id / "state.php").read_bytes()

def test_the_check_needs_https_and_the_verdict_says_why():
    import hostcheck
    assert hostcheck.collect_check(None, "http://www.example.com/g/") == dict(ok=False, https=False,
                                                                              detail="its web address doesn't start with https")
    v = hostcheck.arca_verdict
    assert v({}) == (False, "The web host hasn't been checked yet. Run the check in Settings, Online galleries.")
    assert v(dict(kind="none"))[1] == "Your web host can't carry sealed files (see Settings, Online galleries)."
    assert v(dict(kind="old", version="7.2"))[1] == v(dict(kind="none"))[1]
    assert "https" in v(dict(kind="ok", arca=dict(ok=False, https=False)))[1]
    assert "hasn't been checked for sealed files" in v(dict(kind="ok"))[1]

def test_capabilities_carries_the_collect_check(monkeypatch):
    import hostcheck
    monkeypatch.setattr(hostcheck, "HTTP", lambda m, u, **kw: (404, {}, b""))
    caps = hostcheck.capabilities(None, PUBLIC)
    assert caps["arca"]["ok"] is None
    assert hostcheck.arca_verdict(caps)[0] is False

ROUTER_HANDS_OUT_COPIES = r"""<?php
require __DIR__ . '/https-prepend.php';   // PHP's server before 8.4 runs no auto_prepend_file for a router
$u = (string)parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH);
if (preg_match('#^/g/(c-[A-Za-z0-9_-]{22})/$#', $u, $m)) { require __DIR__ . '/web/g/' . $m[1] . '/collect.php'; return true; }
if (preg_match('#^/g/c-[A-Za-z0-9_-]{22}/(collect\.php|claimed-[0-9]{1,2}-[0-9a-f]{16}\.bin)$#', $u)) { return false; }
http_response_code(403);
return true;
"""

@pytest.mark.real_clock("collect.php runs in its own PHP server process and reads the real clock")
def test_setup_check_refuses_a_host_that_hands_out_the_collected_copy_by_name(served, tmp_path):

    import hostcheck
    (tmp_path / "router-copies.php").write_text(ROUTER_HANDS_OUT_COPIES)
    host = served("router-copies.php")
    r = hostcheck.collect_check(host, PUBLIC)
    assert r == dict(ok=False, https=True, detail="it hands out a collected file by name, around the collect script")
    assert not [p for p in (tmp_path / "web" / "g").iterdir() if p.name.startswith("c-")]

def test_the_check_names_the_collected_copy_as_collect_php_does():

    import inspect
    import hostcheck
    import arcacollect
    src = inspect.getsource(hostcheck.collect_check)
    assert "hashlib.sha384(tok.encode()).hexdigest()[:16]" in src and "sha256" not in src
    php = (arcacollect.ASSETS / "collect.php").read_text()
    assert "$h = hash('sha384', $tok);" in php and "substr($hash, 0, 16)" in php

class SlowHost:

    def __init__(self, folder, slow):
        self.folder, self.slow, self.timeouts = folder, slow, []

    def __call__(self, m, u, headers=None, data=None, timeout=20):
        if u.startswith("http://"):
            raise OSError("no plain http")
        if m == "POST":
            self.timeouts.append(timeout)
            time.sleep(self.slow)
            d = re.search(r"/(c-[A-Za-z0-9_-]{22})/", u).group(1)
            self.folder.put_stream(f"{d}/claimed-1-{'0' * 16}.bin", io.BytesIO(b"late"))
            return 410, {}, b""
        if u.endswith("/"):
            return 200, {}, b'<html data-collect="1">'
        return 404, {}, b""

def _gone(root, seconds=5):
    end = time.time() + seconds
    while [p for p in root.iterdir() if p.name.startswith("c-")] and time.time() < end:
        time.sleep(0.05)
    return not [p for p in root.iterdir() if p.name.startswith("c-")]

def test_the_check_collects_have_a_timeout_well_under_the_wait():

    import hostcheck
    assert hostcheck.CLAIM_BARRIER + 2 * hostcheck.CLAIM_TIMEOUT <= hostcheck.CLAIM_JOIN / 2

def test_a_late_collect_is_waited_for_before_the_clean_up(tmp_path, monkeypatch):
    import hostcheck
    root = tmp_path / "g"
    root.mkdir()
    host = Folder(root)
    fake = SlowHost(host, 0.6)
    monkeypatch.setattr(hostcheck, "HTTP", fake)
    monkeypatch.setattr(hostcheck, "CLAIM_JOIN", 0.2)
    monkeypatch.setattr(hostcheck, "LATE_WAIT", 5)
    r = hostcheck.collect_check(host, PUBLIC)
    assert r == dict(ok=None, https=True, detail="its web address didn't answer in time")
    assert fake.timeouts == [hostcheck.CLAIM_TIMEOUT] * 2
    assert not [p for p in root.iterdir() if p.name.startswith("c-")]

def test_a_collect_later_than_the_wait_is_cleaned_up_when_it_ends(tmp_path, monkeypatch):
    import hostcheck
    root = tmp_path / "g"
    root.mkdir()
    host = Folder(root)
    monkeypatch.setattr(hostcheck, "HTTP", SlowHost(host, 1.0))
    monkeypatch.setattr(hostcheck, "CLAIM_JOIN", 0.2)
    monkeypatch.setattr(hostcheck, "LATE_WAIT", 0.2)
    r = hostcheck.collect_check(host, PUBLIC)
    assert r["ok"] is None
    assert _gone(root)

