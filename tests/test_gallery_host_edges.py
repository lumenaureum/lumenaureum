import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_host_edges import Host

GID, WAS = "g-" + "A" * 23, "oldname1"
PHOTO, OLD = "a" * 24 + ".bin", "b" * 24 + ".bin"

class Web(Host):
    def __init__(self, **files):
        super().__init__(**files)
        self.gone, self.dirs, self.types = [], [], {}

    def put_stream(self, name, reader, content_type=None, cache_control=None):
        self.types[name.rsplit("/", 1)[-1]] = content_type
        return super().put_stream(name, reader, content_type, cache_control)

    def delete(self, name):
        self.gone.append(name)
        super().delete(name)

    def remove_dir(self, name):
        self.dirs.append(name)

@pytest.fixture
def G(tmp_path, monkeypatch):
    from plugins import gallery as G
    for k, v in dict(_CONNECT=None, _DB=None, OUT_ROOT=tmp_path, CONTACT=lambda: "me@studio.example", BEFORE_DELETE=[], OFFER_PUT=[],
                     static_host=lambda: False, host_shared=lambda: False, refresh_page=lambda gid: False, was_of=lambda gid: ("", False)).items():
        monkeypatch.setattr(G, k, v)
    monkeypatch.delenv("TZ", raising=False)
    G.web = Web()
    monkeypatch.setattr(G, "gallery_host", lambda: G.web)
    return G

def built(tmp_path, page="<script>async function keyProof(){}</script>"):
    d = tmp_path / GID
    d.mkdir()
    for n, t in (("index.html", page), ("manifest.bin", "m"), (PHOTO, "p"), (".online", "x"), (".download", "x"), ("x.tmp", "x")):
        (d / n).write_text(t)
    return d

def limits(G):
    return G.web.f[GID + "/limits.txt"].decode()

def test_scripts_go_up_first_then_the_deadline_and_the_page_last(G, tmp_path):
    built(tmp_path)
    told, offered = [], []
    G.OFFER_PUT.append(lambda gid, host: offered.append(sorted(set(x.split("/")[1] for x in host.log if "/" in x) & {PHOTO, "manifest.bin", "index.html"})))
    n = G.upload_gallery(GID, days=30, unopened_until="2026-12-31", progress=lambda done, total: told.append((done, total)))
    up = [x.split("/")[1] for x in G.web.log if x.startswith(GID + "/")]
    k = len(G.HOST_SCRIPTS)
    assert up[0] == "sealed.php" and sorted(up[:k]) == sorted(G.HOST_SCRIPTS) and up[k:] == ["limits.txt", PHOTO, "manifest.bin", "index.html"]
    assert n == k + 4 and told[0] == (0, k + 3) and told[-1] == (k + 3, k + 3)
    assert offered == [[PHOTO, "manifest.bin"]]
    assert [G.web.types[x] for x in ("index.html", PHOTO, "gate.php", ".htaccess")] == [G.MIME[x] for x in (".html", ".bin", ".php", ".htaccess")]
    assert G.web.f["index.html"] == b"" and ".htaccess" in G.web.f
    G.web = Web()
    assert G.upload_gallery(GID) == k + 3 and GID + "/limits.txt" not in G.web.f

def test_a_refused_gallery_sends_nothing(G, tmp_path, monkeypatch):
    built(tmp_path)
    for k in ("arca_problem", "word_problem"):
        with monkeypatch.context() as m:
            m.setattr(G, k, lambda gid: "no")
            with pytest.raises(RuntimeError, match="no"):
                G.upload_gallery(GID, 30, "2026-12-31")
    with monkeypatch.context() as m:
        m.setattr(G, "static_host", lambda: True)
        with pytest.raises(RuntimeError, match="S3"):
            G.upload_gallery(GID, 30, "2026-12-31")
    assert G.web.log == []

def test_the_deadline_file_says_all_the_gate_needs(G, tmp_path):
    built(tmp_path)
    G.put_limits(GID, 30, "2026-12-31T10:00", until="2027-01-15", once=[PHOTO, "../x.bin"], gen="0" * 16)
    said = limits(G).splitlines()
    assert said == ["days=30", "unopened_until=2026-12-31", f"unopened_ts={G.day_close('2026-12-31')}", "warn_days=7", "until=2027-01-15",
                    f"until_ts={G.day_close('2027-01-15')}", "once=" + PHOTO, 'contact="me@studio.example"', "proof=1", "gen=" + "0" * 16]
    (tmp_path / GID / "index.html").write_text("an older page")
    G.put_limits(GID, 1, "2026-12-31", gen="not one")
    assert limits(G).splitlines()[3:] == ["warn_days=1", 'contact="me@studio.example"']

def test_a_gate_that_asks_for_the_key_is_never_loosened_without_the_built_copy_here(G, monkeypatch):
    G.put_limits(GID, 30, "2026-12-31")
    assert "proof=1" not in limits(G)
    G.web.f[GID + "/limits.txt"] = b"<?php exit; ?>\ndays=30\nproof=1\n"
    G.put_limits(GID, 30, "2026-12-31")
    assert "proof=1" in limits(G).split()
    G.web.f[GID + "/limits.txt"] = b"days=30\nproof=10\n"
    assert G._limits_had_proof(G.web, GID) is False
    with monkeypatch.context() as m:
        m.setattr(G.web, "stat", lambda name: 1 / 0)
        assert G._limits_had_proof(G.web, GID) is False
    monkeypatch.setattr(G, "_page_set_known", lambda gid: True)
    G.put_limits(GID, 30, "2026-12-31")
    assert "proof=1" in limits(G).split()

def test_an_update_removes_only_the_earlier_builds_photos(G, tmp_path):
    built(tmp_path)
    keep = ["index.html", "manifest.bin", PHOTO, "limits.txt", "picks.las", ".htaccess", "gate.php", "note.txt", "c" * 23 + ".bin"]
    G.web.f = {f"{GID}/{n}": b"x" for n in keep + [OLD, "font.woff2", "font-light.woff2"]}
    assert G.prune_host(GID) == (3, []) and sorted(G.web.f) == sorted(f"{GID}/{n}" for n in keep)
    G.web.f[f"{GID}/{OLD}"] = b"x"

    def no(_name):
        raise OSError("not yours")
    G.web.delete = no
    assert G.prune_host(GID) == (0, [OLD])

def test_everything_a_client_sent_is_collected_before_anything_goes(G):
    G.web.f = {f"{GID}/{n}": b"x" for n in ("index.html", PHOTO, "orders/1.las", ".htaccess")}
    seen = []

    def collect(gid, host):
        seen.append((gid, len(host.gone)))
        if len(seen) == 1:
            host.f[f"{GID}/orders/2.las"] = b"late"
        elif len(seen) == 2:
            for n in ("1", "2"):
                host.f.pop(f"{GID}/orders/{n}.las")
    G.BEFORE_DELETE.append(collect)
    assert G.delete_gallery(GID)
    assert seen == [(GID, 0), (GID, 0)] and G.web.f == {} and G.web.dirs == [f"{GID}/orders/", f"{GID}/"]

def test_a_collection_that_fails_deletes_nothing(G):
    was = {f"{GID}/index.html": b"x"}
    G.web.f = dict(was)

    def no(_gid, _host):
        raise OSError("unread")
    G.BEFORE_DELETE.append(no)
    for take in (G.delete_gallery, G.go_dark, G.clear_dark, lambda g: G.remove_from(g, G.web)):
        with pytest.raises(OSError, match="unread"):
            take(GID)
    assert G.web.f == was and G.web.gone == []

def test_a_file_that_stays_is_an_error_not_a_success(G):
    G.web.f = {f"{GID}/index.html": b"x", f"{GID}/{PHOTO}": b"x"}
    G.web.delete = lambda n: G.web.f.pop(n, None) if n.endswith(".html") else None
    with pytest.raises(OSError, match="still on the host"):
        G.delete_gallery(GID)
    assert G.web.dirs == []

def test_the_folder_from_before_the_move_goes_with_the_gallery(G, monkeypatch):
    monkeypatch.setattr(G, "was_of", lambda gid: (WAS, False) if gid == GID else ("", False))
    both = {f"{GID}/index.html": b"x", f"{WAS}/index.html": b"redirect"}
    G.web.f = dict(both)
    n, dark = G.go_dark(GID, "Studio", "me@studio.example")
    assert dark is True and sorted(G.web.f) == sorted(both) and b"has gone dark" in G.web.f[f"{GID}/index.html"]
    G.clear_dark(GID)
    assert G.web.f == {}
    G.web.f = dict(both)
    G.delete_gallery(GID)
    assert G.web.f == {}
    G.web.f = {f"{WAS}/.htaccess": b"x"}
    assert G.remove_from(GID, G.web) and G.web.f == {} and G.remove_from(GID, G.web) == 0
    G.web.f = {f"{GID}/.htaccess": b"x"}
    G.web.list = lambda prefix="": [n for n in sorted(G.web.f) if n.startswith(prefix) and "/." not in n]
    G.remove_from(GID, G.web)
    assert G.web.f == {}

def test_the_old_link_leads_on_only_once_the_move_is_done(G, monkeypatch):
    for still_open, there in ((True, False), (False, True)):
        monkeypatch.setattr(G, "was_of", lambda gid, s=still_open: (WAS, s))
        G.put_redirect(GID, G.web)
        assert (f"{WAS}/index.html" in G.web.f) is there
    assert GID.encode() in G.web.f[f"{WAS}/index.html"]

def test_a_dark_page_that_cannot_go_up_is_said_so(G):
    assert G.put_dark(GID) is True and b"has gone dark" in G.web.f[f"{GID}/index.html"]
    assert G.put_dark(GID, closed=True) is True and b"has been closed" in G.web.f[f"{GID}/index.html"]

    def no(*_a, **_k):
        raise OSError("full")
    G.web.put_stream = no
    assert G.put_dark(GID) is False

@pytest.mark.parametrize("bad", ["", "short", "../../etc", "a/b/c/d", "x" * 65])
def test_no_folder_but_a_gallerys_is_ever_touched(G, bad):
    for f in (G.delete_gallery, G.clear_dark, G.prune_host, G.upload_gallery, lambda g: G.remove_from(g, G.web),
              lambda g: G.put_limits(g, 1, "2026-12-31")):
        with pytest.raises(ValueError):
            f(bad)
    assert G.web.log == [] == G.web.gone

def test_what_a_browser_may_keep(G):
    assert [G.cache_for(n) for n in ("index.html", "manifest.bin", PHOTO, "font.woff2", "gate.php", "a" * 23 + ".bin")] == \
        [G.CACHE_FRESH, G.CACHE_FRESH, G.CACHE_FOREVER, G.CACHE_FRESH, G.CACHE_FRESH, G.CACHE_FRESH]

def test_galleries_at_the_top_of_a_website_are_noticed(G):
    def top(url="https://x.example/g/", **cfg):
        return G.at_site_top(cfg, url)
    assert top("https://x.example/") and top("x.example") and top(type="sftp", root="/home/me/public_html") and top(type="sftp", root="~")
    assert top(type="sftp", root="/srv/x.example") and top(type="local", path="/")
    assert not top() and not top("x.example/g") and not top(type="local", path="/srv/x.example") and not top(type="sftp", root="/srv/www/g")
    assert not top(type="s3", root="public_html") and not top(type="local", path="")

def test_the_database_says_whether_the_page_online_sends_the_key_proof(G, monkeypatch):
    import sqlite3

    def studio(page_set):
        def connect():
            con = sqlite3.connect(":memory:")
            con.executescript("CREATE TABLE sessions (id, gallery_id); CREATE TABLE galleries (session_id, page_set);")
            con.execute("INSERT INTO sessions VALUES (1, ?)", (GID,))
            con.execute("INSERT INTO galleries VALUES (1, ?)", (page_set,))
            return con
        return connect
    assert G._page_set_known(GID) is False
    for page_set, known in ((None, False), ("", False), ("2.0.0", True)):
        monkeypatch.setattr(G, "_CONNECT", studio(page_set))
        assert G._page_set_known(GID) is known
    assert G._page_set_known("g-" + "B" * 23) is False is G._page_set_known(None) is G._page_set_known("no")
    monkeypatch.setattr(G, "_CONNECT", lambda: 1 / 0)
    assert G._page_set_known(GID) is False

def test_an_orders_folder_with_no_order_in_it_is_collected_once(G):
    G.web.f = {f"{GID}/orders/index.html": b"", f"{GID}/index.html": b"x", f"{GID}/old.las": b"x"}
    seen = []
    G.BEFORE_DELETE.append(lambda gid, host: seen.append(gid))
    assert G.remove_from(GID, G.web) == 3 and seen == [GID] and G.web.f == {}
    assert G.remove_from(GID, G.web) == 0

