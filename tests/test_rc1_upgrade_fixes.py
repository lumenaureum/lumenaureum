import html
import io
import json
import os
import re
import shutil
import sys
import threading
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client
from helpers import host_bytes, host_has, host_write
from clockpin import freeze_clock

E = {"REMOTE_ADDR": "127.0.0.1"}
SECRET = b"SECRET-GPS-48.8584N"

def photo(path, size, color):
    from PIL import Image
    im = Image.new("RGB", size, color)
    for x_ in range(0, size[0], 37):
        im.putpixel((x_, x_ % size[1]), (255, 255, 255))
    exif = Image.Exif()
    exif[0x010E] = SECRET.decode()
    im.save(path, "JPEG", exif=exif.tobytes(), comment=SECRET)

def opened(G, key, blob, name):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(G.key_bytes(key)).decrypt(blob[:12], blob[12:], ("lumen-aureum-gallery:" + name).encode())

@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_PHOTO_FOLDERS", "1")
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    c.post("/setup/shoot", data={"preset_families": "1", "preset_realestate": "1"}, environ_base=E)
    src = tmp_path / "photos" / "export" / "lane"
    src.mkdir(parents=True)
    photo(src / "Kitchen.jpg", (3000, 2000), "red")
    photo(src / "kitchen.JPG", (2400, 3200), "blue")
    photo(src / "Café front.jpg", (1200, 800), "green")
    from vault import web as VW
    host = tmp_path / "host"
    host.mkdir()
    (host / ".vault-root").write_text("")
    cfg = VW.config()
    cfg["gallery_host"] = {"type": "local", "path": str(host)}
    VW.write_config(cfg)
    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES ('gallery_base_url', 'https://gallery.test/g/')")
    con.execute("INSERT INTO households (name) VALUES ('The Sample Family')")
    con.execute("INSERT INTO people (household_id, name, role, email) VALUES (1, 'Avery Sample', 'adult', 'avery@example.com')")
    con.commit(); con.close()
    from plugins import gallery as G
    return A, c, G, tmp_path, src, host

@pytest.fixture(autouse=True)
def _calm_day(monkeypatch):

    freeze_clock(monkeypatch)

def session(A, type_, **cols):
    con = A.connect()
    cur = con.execute("INSERT INTO sessions (household_id, type, stage, shoot_date) VALUES (1, ?, 'shot', ?)",
                      (type_, (date.today() - timedelta(days=3)).isoformat()))
    sid = cur.lastrowid
    for k_, v_ in cols.items():
        con.execute(f"UPDATE sessions SET {k_}=? WHERE id=?", (v_, sid))
    con.commit(); con.close()
    return sid

def join(prefix, sid):
    for t in [t for t in threading.enumerate() if t.name == f"{prefix}-{sid}"]:
        t.join(timeout=60)
        assert not t.is_alive()

def build(c, sid, src):
    c.post(f"/session/{sid}/gallery/build", data={"source_dir": str(src)}, environ_base=E)
    join("gallery", sid)
    j = c.get(f"/session/{sid}/gallery/status", environ_base=E).get_json()
    assert j["state"] == "done", j

def row(A, sql, args=()):
    con = A.connect()
    try:
        return con.execute(sql, args).fetchone()
    finally:
        con.close()

def manifest(G, gid, key):
    return json.loads(opened(G, key, (G.OUT_ROOT / gid / "manifest.bin").read_bytes(), "manifest.bin"))

def reassemble(G, folder, key, z):
    return b"".join(opened(G, key, (folder / p).read_bytes(), p) for p in z["parts"])

def host_limits(host, gid):
    import hostfiles
    for name in ("limits.txt", "limits.php"):
        for p in (host / gid).rglob(name):
            return hostfiles.state_bytes(p.read_bytes()).decode()
    return ""

def live(A):

    import types
    return types.SimpleNamespace(**A.app.view_functions["build_gallery"].__globals__)

def _restored(G, gid):

    shutil.rmtree(G.OUT_ROOT / gid)

def test_u2_after_a_restore_a_download_gallery_is_still_a_download_gallery_online(env):
    A, c, G, tmp, src, host = env
    sid = session(A, "realestate")
    build(c, sid, src)
    c.post(f"/session/{sid}/gallery/upload", environ_base=E)
    join("gal-up", sid)
    gid, = row(A, "SELECT gallery_id FROM sessions WHERE id=?", (sid,))
    G = live(A)
    assert G.is_download(gid) and G.online_mode(gid) is True
    _restored(G, gid)
    assert G.is_download(gid) and G.online_mode(gid) is True
    page = html.unescape(c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True))
    assert "no gallery yet" not in page and "not online yet" not in page
    gal = html.unescape(c.get("/galleries", environ_base=E).get_data(as_text=True))
    assert "Proofing" not in gal

def test_u2_limits_rewritten_without_the_build_here_keep_the_key_proof(env):
    A, c, G, tmp, src, host = env
    sid = session(A, "realestate")
    build(c, sid, src)
    c.post(f"/session/{sid}/gallery/upload", environ_base=E)
    join("gal-up", sid)
    gid, = row(A, "SELECT gallery_id FROM sessions WHERE id=?", (sid,))
    G = live(A)
    assert "proof=1" in host_limits(host, gid).split()
    _restored(G, gid)
    G.put_limits(gid, 30, "2099-01-01")
    assert "proof=1" in host_limits(host, gid).split()
    con = A.connect()
    con.execute("UPDATE galleries SET page_set='x' WHERE session_id=?", (sid,))
    con.commit(); con.close()
    for p in (host / gid).rglob("limits.*"):
        p.unlink()
    G.put_limits(gid, 30, "2099-01-01")
    assert "proof=1" in host_limits(host, gid).split()

def test_u1_the_update_pass_keeps_the_galleries_folder_from_listing(env):
    import hostfiles
    A, c, G, tmp, src, host = env
    sid = session(A, "realestate")
    build(c, sid, src)
    c.post(f"/session/{sid}/gallery/upload", environ_base=E)
    join("gal-up", sid)
    for n in (hostfiles.BASE_INDEX, hostfiles.BASE_HTACCESS):
        (host / n).unlink()
    with A.app.app_context():
        A.app.config["gallery_upgrade_run"]()
    assert (host / hostfiles.BASE_INDEX).exists() and (host / hostfiles.BASE_HTACCESS).exists()
    (host / hostfiles.BASE_INDEX).unlink()
    with A.app.app_context():
        A.app.config["gallery_upgrade_run"]()
    assert not (host / hostfiles.BASE_INDEX).exists()

def test_u3_an_unreachable_host_at_the_update_says_it_is_waiting(env, monkeypatch):
    import refit
    A, c, G, tmp, src, host = env
    sid = session(A, "realestate")
    build(c, sid, src)
    c.post(f"/session/{sid}/gallery/upload", environ_base=E)
    join("gal-up", sid)
    con = A.connect()
    con.execute("UPDATE galleries SET page_set=NULL WHERE session_id=?", (sid,))
    con.commit(); con.close()

    def down(*a, **kw):
        raise OSError("[Errno -3] Temporary failure in name resolution")
    monkeypatch.setattr(refit, "run_all", down)
    with A.app.app_context():
        out = A.app.config["gallery_upgrade_run"]()
    assert "Already done" not in out and "Waiting for your web host" in out

def test_n9_the_passphrase_stays_on_the_gallery_block_once_online(env):
    A, c, G, tmp, src, host = env
    sid = session(A, "family")
    build(c, sid, src)
    c.post(f"/session/{sid}/gallery/upload", environ_base=E)
    join("gal-up", sid)
    word, = row(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))
    page = html.unescape(c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True))
    m = re.search(r'id="gal-word"(.*?)</', page, re.S)
    assert word and m and f"Passphrase: {word}" in m.group(1)

def test_n14_a_download_gallery_says_its_photos_are_saved_again_before_it_is_built(env):
    A, c, G, tmp, src, host = env
    sid = session(A, "realestate")
    from test_download_gallery import upload
    for p_ in sorted(src.iterdir())[:2]:
        upload(c, sid, p_.name, p_.read_bytes(), "export")
    page = html.unescape(c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True))
    m = re.search(r'id="gal-resaved">(.*?)</p>', page, re.S)
    assert m and "saved again" in m.group(1) and "Delivered photos" in m.group(1)

