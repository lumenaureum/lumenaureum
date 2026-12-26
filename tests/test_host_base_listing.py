import html
import json
import re
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from test_host_capabilities import E, PUBLIC, app_env, served
from test_arca_collect_app import Folder, parts
from test_gallery import env, wait_built
from clockpin import freeze_clock

OPTS = b'Options -Indexes\n<FilesMatch "^\\.">\n  Require all denied\n</FilesMatch>\n'

class S3Folder(Folder):
    kind = "s3"

class Broken(Folder):
    def stat(self, name):
        raise OSError("connection dropped")

def test_the_guard_puts_an_empty_page_and_an_htaccess(tmp_path):
    import hostfiles
    host = Folder(tmp_path / "h")
    (tmp_path / "h").mkdir()
    assert hostfiles.guard_base(host) is True
    assert (tmp_path / "h" / "index.html").read_bytes() == b""
    assert (tmp_path / "h" / ".htaccess").read_bytes() == OPTS
    assert hostfiles.guard_base(host) is True
    assert sorted(p.name for p in (tmp_path / "h").iterdir()) == [".htaccess", "index.html"]

def test_the_guard_never_writes_over_what_is_there(tmp_path):
    import hostfiles
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.php").write_text("<?php echo 'home';")
    assert hostfiles.guard_base(Folder(site)) is True
    assert sorted(p.name for p in site.iterdir()) == ["index.php"]
    own = tmp_path / "own"
    own.mkdir()
    (own / "index.html").write_text("<p>my page</p>")
    (own / ".htaccess").write_text("ErrorDocument 404 /404.html\n")
    hostfiles.guard_base(Folder(own))
    assert (own / "index.html").read_text() == "<p>my page</p>" and (own / ".htaccess").read_text().startswith("Error")
    kept = tmp_path / "kept"
    kept.mkdir()
    (kept / ".htaccess").write_text("AuthType Basic\n")
    assert hostfiles.guard_base(Folder(kept)) is True
    assert (kept / "index.html").read_bytes() == b"" and (kept / ".htaccess").read_text() == "AuthType Basic\n"

def test_the_guard_skips_s3_and_never_raises(tmp_path):
    import hostfiles
    (tmp_path / "s3").mkdir()
    assert hostfiles.guard_base(S3Folder(tmp_path / "s3")) is False and not list((tmp_path / "s3").iterdir())
    assert hostfiles.guard_base(Broken(tmp_path / "x")) is False
    assert hostfiles.guard_base(hostfiles.HostFiles(Folder(tmp_path / "hf"), lambda f: None)) is True
    assert (tmp_path / "hf" / "index.html").is_file()

def test_a_sealed_file_set_upload_guards_the_folder(tmp_path, monkeypatch):
    import arcacollect
    freeze_clock(monkeypatch)
    host = Folder(tmp_path / "host")
    up = arcacollect.upload_set(parts(tmp_path), time.time() + 86400, PUBLIC, host=host)
    assert (tmp_path / "host" / "index.html").read_bytes() == b""
    assert (tmp_path / "host" / ".htaccess").read_bytes() == OPTS
    arcacollect.remove_set(up.set_id, host=host)
    assert (tmp_path / "host" / "index.html").is_file()

def test_a_gallery_upload_guards_the_folder(env):
    A, c, G, tmp, src = env
    from vault import web as VW
    host = tmp / "host"
    host.mkdir()
    (host / ".vault-root").write_text("")
    cfg = VW.config()
    cfg["gallery_host"] = {"type": "local", "path": str(host)}
    VW.write_config(cfg)
    c.post("/session/1/gallery/build", data={"source_dir": str(src)}, environ_base=E)
    assert wait_built(c)["state"] == "done"
    con = A.connect()
    gid = con.execute("SELECT gallery_id FROM sessions WHERE id=1").fetchone()[0]
    con.close()
    G.upload_gallery(gid, 5, "2027-12-31")
    assert (host / "index.html").read_bytes() == b"" and (host / ".htaccess").read_bytes() == OPTS
    assert (host / gid / "index.html").stat().st_size > 0

def _lister(root, honors_index=True):

    def http(m, u, **kw):
        if u.rstrip("/") == PUBLIC.rstrip("/"):
            if honors_index and (root / "index.html").is_file():
                return 200, {}, (root / "index.html").read_bytes()
            names = sorted(p.name for p in root.iterdir() if not p.name.startswith("."))
            return 200, {}, ("<html><body><h1>Index of /g</h1>" + "".join(
                f'<a href="{n}/">{n}/</a>' for n in names) + "</body></html>").encode()
        if "/probe-" in u:
            return 200, {}, json.dumps(dict(la=1, php="8.2.1", sha256=True)).encode()
        return 404, {}, b""
    return http

def test_the_check_finds_a_listing_and_the_guard_ends_it(tmp_path, monkeypatch):
    import hostcheck
    root = tmp_path / "g"
    root.mkdir()
    (root / "g-AAAAAAAAAAAAAAAAAAAAAAA").mkdir()
    host = Folder(root)
    monkeypatch.setattr(hostcheck, "HTTP", _lister(root))
    assert hostcheck.folder_lists(host, PUBLIC) is True
    assert sorted(p.name for p in root.iterdir()) == ["g-AAAAAAAAAAAAAAAAAAAAAAA"]
    monkeypatch.setattr(hostcheck, "collect_check", lambda h, b: dict(ok=None, https=True, detail=""))
    caps = hostcheck.capabilities(host, PUBLIC)
    assert caps["listing"] is False and (root / "index.html").is_file()
    monkeypatch.setattr(hostcheck, "HTTP", _lister(root, honors_index=False))
    assert hostcheck.capabilities(host, PUBLIC)["listing"] is True
    monkeypatch.setattr(hostcheck, "HTTP", lambda m, u, **kw: (_ for _ in ()).throw(OSError("no route")))
    assert hostcheck.folder_lists(host, PUBLIC) is None

@pytest.mark.real_clock("measures the age of the last host check in real seconds")
def test_a_studio_set_up_before_is_guarded_at_the_next_daily_check(app_env, served):
    A, c = app_env
    root = served[0] / "g"
    c.post("/setup/host-check", environ_base=E)
    assert (root / "index.html").read_bytes() == b"" and (root / ".htaccess").read_bytes() == OPTS
    (root / "index.html").unlink()
    (root / ".htaccess").unlink()
    con = A.connect()
    caps = json.loads(con.execute("SELECT value FROM settings WHERE key='gallery_host_caps'").fetchone()[0])
    caps["checked"] = time.time() - 2 * 86400
    con.execute("UPDATE settings SET value=? WHERE key='gallery_host_caps'", (json.dumps(caps),))
    con.commit()
    con.close()
    c.post("/gallery/sync", environ_base=E)
    assert (root / "index.html").read_bytes() == b"" and (root / ".htaccess").read_bytes() == OPTS

def test_settings_says_plainly_when_the_folder_still_lists(app_env, monkeypatch):
    import hostcheck
    A, c = app_env
    c.post("/setup/host-check", environ_base=E)
    page = html.unescape(c.get("/setup/galleries", environ_base=E).get_data(as_text=True))
    assert "Anyone can see the names of your galleries" not in page
    monkeypatch.setattr(hostcheck, "folder_lists", lambda host, base: True)
    c.post("/setup/host-check", environ_base=E)
    raw = c.get("/setup/galleries", environ_base=E).get_data(as_text=True)
    page = html.unescape(raw)
    i = page.index('id="hostcaps-listing"')
    line = page[i:page.index("</p>", i)]
    assert ("Anyone can see the names of your galleries and sealed files: your web host shows a list of the folders at "
            "your galleries' address.") in line
    assert "Contact your web host to turn off folder listings (directory indexes) for that folder." in line
    assert 'class="qh"' in line
    assert not re.search(r"\bs-\w", line)

def test_the_htaccess_refuses_dotfiles_and_the_one_written_before_is_brought_up_to_date(tmp_path):

    import hostfiles
    assert re.search(rb'<FilesMatch "\^\\\.">\s*Require all denied\s*</FilesMatch>', hostfiles.BASE_HTACCESS_TEXT)
    old = tmp_path / "old"
    old.mkdir()
    (old / "index.html").write_bytes(b"")
    (old / ".htaccess").write_bytes(b"Options -Indexes\n")
    assert hostfiles.guard_base(Folder(old)) is True
    assert (old / ".htaccess").read_bytes() == OPTS
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / ".htaccess").write_bytes(b"Options -Indexes\nErrorDocument 404 /404.html\n")
    hostfiles.guard_base(Folder(mine))
    assert (mine / ".htaccess").read_bytes() == b"Options -Indexes\nErrorDocument 404 /404.html\n"

def test_a_web_server_at_home_can_pass_through_the_galleries_folder(tmp_path):

    import os
    import stat
    import hostfiles
    from vault import backends as B
    root = tmp_path / "g"
    root.mkdir(mode=0o700)
    os.chmod(root, 0o700)
    B.LocalBackend.init_root(str(root))
    os.chmod(root / ".vault-root", 0o644)
    host = B.LocalBackend(str(root), public=True)
    assert hostfiles.guard_base(host) is True
    assert stat.S_IMODE(root.stat().st_mode) == 0o711
    assert stat.S_IMODE((root / ".vault-root").stat().st_mode) == 0o600
    os.chmod(root, 0o755)
    hostfiles.guard_base(host)
    assert stat.S_IMODE(root.stat().st_mode) == 0o755
    vault = tmp_path / "v"
    vault.mkdir()
    os.chmod(vault, 0o700)
    B.LocalBackend.init_root(str(vault))
    hostfiles.open_base(B.LocalBackend(str(vault)))
    assert stat.S_IMODE(vault.stat().st_mode) == 0o700

def test_the_host_check_opens_the_folder_before_it_asks(tmp_path, monkeypatch):

    import os
    import stat
    import hostcheck
    from vault import backends as B
    root = tmp_path / "g"
    root.mkdir()
    os.chmod(root, 0o700)
    B.LocalBackend.init_root(str(root))
    monkeypatch.setattr(hostcheck, "HTTP", lambda m, u, **kw: (_ for _ in ()).throw(OSError("no route")))
    hostcheck.capabilities(B.LocalBackend(str(root), public=True), PUBLIC)
    assert stat.S_IMODE(root.stat().st_mode) == 0o711

def test_setup_makes_a_new_galleries_folder_a_web_server_can_pass_through(tmp_path):
    import os
    import stat
    import setup
    g = tmp_path / "galleries"
    assert setup.test_backend({"type": "local", "path": str(g)}, init_local=True, web=True) == ""
    assert stat.S_IMODE(g.stat().st_mode) == 0o711
    assert stat.S_IMODE((g / ".vault-root").stat().st_mode) == 0o600
    v = tmp_path / "vault"
    assert setup.test_backend({"type": "local", "path": str(v)}, init_local=True) == ""
    assert stat.S_IMODE(v.stat().st_mode) == 0o700

