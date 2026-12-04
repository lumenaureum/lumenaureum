import contextlib
import io
import os
import re
import socket
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
E = {"REMOTE_ADDR": "127.0.0.1"}
ROUTER = r"""<?php
require __DIR__ . '/https-prepend.php';   // PHP's server before 8.4 runs no auto_prepend_file for a router
$u = (string)parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH);
if (preg_match('#^/g/(c-[A-Za-z0-9_-]{22})/$#', $u, $m)) { require __DIR__ . '/web/g/' . $m[1] . '/collect.php'; return true; }
if (preg_match('#^/g/c-[A-Za-z0-9_-]{22}/collect\.php$#', $u)) { return false; }
http_response_code(403);
return true;
"""

HTTPS_PREPEND = r"""<?php
if (($_SERVER['HTTP_X_TEST_TLS'] ?? '') === 'on') { $_SERVER['HTTPS'] = 'on'; $_SERVER['REQUEST_SCHEME'] = 'https'; }
"""
TLS = {"X-Test-Tls": "on"}

def php_cmd(php, tmp_path):

    p = tmp_path / "https-prepend.php"
    p.write_text(HTTPS_PREPEND)
    return [php, "-d", f"auto_prepend_file={p}"]

OK_CAPS = {"kind": "ok", "version": "8.2", "arca": {"ok": True, "https": True, "detail": ""}}

class Folder:

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.writes = []

    def session(self):
        return contextlib.nullcontext(self)

    def put_stream(self, name, reader, content_type=None, cache_control=None):
        self.writes.append(name)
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

def env_vars(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries"), ("CRM_SITE_ROOT", "site"), ("CRM_SEALED_ROOT", "sealed")):
        monkeypatch.setenv(k, str(tmp_path / v))

def web_host(A, monkeypatch, tmp_path, base="https://www.example.com/g/", caps=None):

    host = Folder(tmp_path / "web" / "g")
    monkeypatch.setitem(A.app.config, "gallery_arca", dict(
        base_url=lambda: base, host=lambda: host, caps=lambda: dict(OK_CAPS if caps is None else caps),
        static=lambda: False, has_host=lambda: True))
    return host

def php_server(php, tmp_path):

    (tmp_path / "router.php").write_text(ROUTER)
    (tmp_path / "web" / "g").mkdir(parents=True, exist_ok=True)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    p = subprocess.Popen(php_cmd(php, tmp_path) + ["-S", f"127.0.0.1:{port}", "-t", str(tmp_path / "web"), str(tmp_path / "router.php")],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(tmp_path),
                         env=dict(os.environ, PHP_CLI_SERVER_WORKERS="2"))
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    return p, port

def jpeg(w, h, color):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "JPEG", quality=90)
    return b.getvalue()

def new_arca_session(A, c, name="Arden"):
    with A.app.test_request_context():
        hid = A.x("INSERT INTO households (name, address) VALUES (?, '12 Elm Street\nSpringfield')", (name,))
        sid = A.create_session(hid, "family", stage="shot", shoot_date="2026-06-10")
        A.db().commit()
    r = c.post(f"/session/{sid}/sealed-file", data={"sure": "1"}, environ_base=E)
    assert r.status_code == 302
    return hid, sid

def upload(c, sid, name, data, kind="export"):
    q_ = f"kind={kind}&size={len(data)}"
    j = c.get(f"/session/{sid}/photos/status?{q_}", headers={"X-File-Name": name}, environ_base=E).get_json()
    assert j.get("ok"), j
    at = j["received"]
    while at < len(data):
        r = c.post(f"/session/{sid}/photos/upload?{q_}&offset={at}", data=data[at:at + j["piece"]],
                   headers={"X-File-Name": name, "Content-Type": "application/octet-stream"}, environ_base=E)
        assert r.status_code == 200, r.get_data(as_text=True)
        at = r.get_json()["received"]

def photos(c, sid, n=3):

    out = [(f"photo-{i}.jpg", jpeg(320 + 8 * i, 240, (30 * i, 120, 200 - 40 * i))) for i in range(1, n + 1)]
    for name, data in out:
        upload(c, sid, name, data)
    return out

def make(c, sid, route, size="full", which="all", picks=()):
    return c.post(f"/session/{sid}/sealed-file/make", data={"route": route, "size": size, "which": which,
                                                            "pick": list(picks)}, environ_base=E)

def rows(A, sid):
    con = A.connect()
    try:
        return [dict(r) for r in con.execute("SELECT * FROM arca_files WHERE session_id=? ORDER BY id", (sid,))]
    finally:
        con.close()

def history(A, sid):
    con = A.connect()
    try:
        return [(r[0], r[1], r[2]) for r in con.execute("SELECT action, note, who FROM audit WHERE session_id=? ORDER BY id",
                                                         (sid,))]
    finally:
        con.close()

def notice(c):
    with c.session_transaction() as s_:
        return s_.get("notice") or ""

def word(A, sid):
    con = A.connect()
    try:
        return con.execute("SELECT arca_word_ref FROM sessions WHERE id=?", (sid,)).fetchone()[0]
    finally:
        con.close()

def collect(port, folder, part=1):

    import http.client

    def call(method, path, headers=None, body=None):
        h = dict(headers or {}, **TLS)
        if body is not None:
            h["Content-Type"] = "application/x-www-form-urlencoded"
        cn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        cn.request(method, path, body=body, headers=h)
        r = cn.getresponse()
        out = r.status, r.getheaders(), r.read()
        cn.close()
        return out
    st, _h, page = call("GET", f"/g/{folder}/")
    assert st == 200 and b"Collect" in page
    st, h, body = call("POST", f"/g/{folder}/collect.php", {"Cookie": "ck=1"}, f"part={part}")
    assert st == 303, body
    cookie = next(v for k, v in h if k.lower() == "set-cookie" and v.startswith(f"t{part}="))
    tok = re.match(rf"t{part}=([A-Za-z0-9_-]{{43}})", cookie).group(1)
    st, h, data = call("GET", f"/g/{folder}/collect.php?p={part}", {"Cookie": f"t{part}={tok}"})
    assert st == 200, data[:200]
    st2, _h, again = call("POST", f"/g/{folder}/collect.php", None, f"part={part}")
    assert st2 == 410
    return data

