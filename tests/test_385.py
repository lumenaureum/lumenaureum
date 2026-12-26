import base64
import json
import re
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_env as K
from helpers import fresh_modules, signed_in_client

pytestmark = pytest.mark.real_clock("the list's issued and expiry dates, the local HTTPS server's certificate, and the "
                                    "two-factor codes are all checked against the real clock")
E = K.E
MOVED = ("equipment", "crew", "calendar_send", "prints")
TOOL = b'''from pathlib import Path


def register(ctx):
    ctx.switchable(default=False, label="Sample tool", about="A plugin for the tests.")

    @ctx.app.get("/sample-tool", endpoint="sample_tool_page")
    def sample_tool_page():
        return (Path(__file__).with_name("sample_tool_assets") / "note.txt").read_text()
'''
TOOL_FILES = {"sample_tool.py": TOOL, "sample_tool_assets/note.txt": b"from the assets folder"}

def studio(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.delenv("CRM_PLUGIN_DIRS", raising=False)
    fresh_modules()
    import app as A
    return A, signed_in_client(A)

@pytest.fixture
def shop(tmp_path, monkeypatch):
    K.use_test_key(monkeypatch)
    s = K.Shop(tmp_path, monkeypatch)
    yield s
    s.close()

def text(r):
    import html
    raw = r if isinstance(r, str) else r.get_data(as_text=True)
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw)))

def main(p):

    return p[p.index('id="ui-head"'):]

def tile(c, name):

    p = page(c)
    m = re.search(rf'<li class="ui-tile" id="cat-{name}".*?</li>', p, re.S)
    assert m, f"no card for {name}"
    return text(re.search(r'<span class="ui-chip[^"]*"[^>]*>(.*?)</span>', m.group(0)).group(1)).strip(), text(m.group(0))

def page(c, url="/settings/plugins"):
    r = c.get(url, environ_base=E)
    assert r.status_code == 200, url
    return r.get_data(as_text=True)

def running(A):

    return set(A.ADDED) | {p_["name"] for p_ in A.PLUGINS_LOADED}

def recorded(A):
    con = A.connect()
    try:
        return sorted(r[0] for r in con.execute("SELECT key FROM settings WHERE key LIKE 'plugin_package_%'"))
    finally:
        con.close()

def setting(A, key):
    con = A.connect()
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r[0] if r else None
    finally:
        con.close()

def test_the_four_plugins_are_not_in_the_image_and_the_server_switch_is_gone():
    for n in MOVED:
        assert not (ROOT / "plugins" / f"{n}.py").exists(), n
    for n in ("gallery", "letters", "retention", "print_core", "studio_page"):
        assert (ROOT / "plugins" / f"{n}.py").is_file(), n
    assert (ROOT / "calsend.py").is_file() and (ROOT / "printorders.py").is_file()
    for f in ["app.py", "plugin_install.py", "plugin_catalog.py", "compose.yaml", "compose-desktop.yaml",
              "plugins/README.md", *(str(p.relative_to(ROOT)) for p in (ROOT / "docs").glob("*.md"))]:
        if f != "docs/security.md":
            assert "CRM_PLUGIN_ADD" not in (ROOT / f).read_text(), f
    assert "`CRM_PLUGIN_ADD` switch is retired, with no replacement" in (ROOT / "docs" / "security.md").read_text()
    assert json.loads((ROOT / "plugin_withdrawn.json").read_text())["withdrawn"] == []

def test_a_new_studio_offers_adding_and_shows_no_dead_end_into_a_moved_plugin(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    p = page(c)
    assert 'id="browse"' in p and "Browse plugins" in p and "Add from a link" in p and "Or add from a file" in p
    assert "plugin key" in p
    nav = page(c, "/settings?tab=profile")
    assert "/settings/plugin/prints" not in nav and "/settings/plugin/calendar_send" not in nav
    for n in MOVED:
        assert c.get(f"/settings/plugin/{n}", environ_base=E).status_code == 404, n
    found = c.get("/search?q=print+prices", environ_base=E).get_data(as_text=True)
    assert "/settings/plugin/prints" not in found
    cal = page(c, "/settings?tab=calendar")
    assert 'href="/settings/plugins#browse"' in cal and "Browse plugins" in cal
    assert "calendar_send_settings" not in A.app.view_functions
    assert shop.requests == []

def test_the_list_is_fetched_only_on_the_press_and_kept_for_the_page(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    e = shop.offer("sample_tool", TOOL_FILES, title="Sample tool")
    paid = dict(shop.offer("paid_tool", {"paid_tool.py": b"def register(ctx):\n    pass\n"}), price="20.00")
    shop.publish(K.catalog([e, paid], serial=3))
    assert "sample-tool" not in page(c) and shop.requests == []
    r = K.browse(c)
    assert r.status_code == 302 and r.headers["Location"].endswith("/settings/plugins")
    assert [q["path"] for q in shop.requests] == [K.FIRST]
    assert all(set(q["headers"]) & {"cookie", "authorization"} == set() for q in shop.requests)
    p = text(c.get("/settings/plugins", environ_base=E))
    assert "Sample tool" in p and "Add Sample tool" in p and "Version 1.0.0. Adding restarts Lumen Aureum, so you sign in again." in p
    raw = c.get("/settings/plugins", environ_base=E).get_data(as_text=True)
    assert "Add sample_tool?" not in raw
    assert 'name="turn_on" value="1" checked' in raw.split('id="get-sample_tool-says"', 1)[1].split("</form>", 1)[0]
    assert tile(c, "sample_tool")[0] == "Free" and "Get" in tile(c, "sample_tool")[1]
    assert "Paid Tool" not in p
    assert setting(A, "plugin_catalog_serial_2") == "3"
    con = A.connect()
    assert con.execute("SELECT action FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0] == \
        "Checked Lumen Aureum's plugin list"
    con.close()
    A, c = studio(tmp_path, monkeypatch)
    assert "Add Sample tool" in text(c.get("/settings/plugins", environ_base=E))
    assert len(shop.requests) == 1

def test_when_github_fails_the_list_and_the_plugin_come_from_lumenaureum_org(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    e = shop.offer("sample_tool", TOOL_FILES, title="Sample tool")
    shop.routes[K.FIRST] = (503, {}, b"down")
    shop.publish(K.catalog([e]), at=K.SECOND)
    for p_ in [p_ for p_ in list(shop.routes) if p_.startswith("/gh/")]:
        del shop.routes[p_]
    K.browse(c)
    assert [q["path"] for q in shop.requests] == [K.FIRST, K.SECOND] and K.notice(c) == ""
    r = K.add_listed(A, c, "sample_tool")
    assert r.status_code == 302 and "Added sample_tool 1.0.0." in K.notice(c), K.notice(c)
    assert [q["path"] for q in shop.requests][2:] == ["/gh/sample_tool-1.0.0.json", "/site/sample_tool-1.0.0.json",
                                                      "/site/sample_tool-1.0.0.zip"]
    assert recorded(A) == ["plugin_package_sample_tool"]
    con = A.connect()
    assert con.execute("SELECT action FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0] == \
        f"Added the plugin sample_tool 1.0.0, from Browse plugins, {shop.url}/site/sample_tool-1.0.0.json"
    con.close()
    shop.routes[K.SECOND] = (503, {}, b"down too")
    K.browse(c)
    assert "The plugin list couldn't be downloaded" in K.notice(c) and "Nothing changed." in K.notice(c)

def test_a_list_signed_wrongly_or_older_than_one_seen_is_refused(shop, tmp_path, monkeypatch):
    import plugin_catalog as PC
    import plugin_install as P
    A, c = studio(tmp_path, monkeypatch)
    e = shop.offer("sample_tool", TOOL_FILES)
    shop.publish(K.catalog([e], serial=5))
    K.browse(c)
    assert setting(A, "plugin_catalog_serial_2") == "5"
    shop.publish(K.catalog([e], serial=4))
    K.browse(c)
    assert K.notice(c) == PC.OLDER and setting(A, "plugin_catalog_serial_2") == "5"
    other, _pub = K.new_key()
    shop.publish(K.catalog([e], serial=9, key=other))
    K.browse(c)
    assert K.notice(c) == PC.BAD_SIG and setting(A, "plugin_catalog_serial_2") == "5"

    cat = K.catalog([e], serial=9)
    cat["signature_mldsa87"] = base64.b64encode(K.KEY.sign(PC.canonical(cat), P.MLDSA_CONTEXT)).decode()
    shop.publish(cat)
    K.browse(c)
    assert K.notice(c) == PC.BAD_SIG

    m, _data = K.package("sample_tool", TOOL_FILES)
    m["signature_mldsa87"] = base64.b64encode(K.KEY.sign(P.signed_bytes(m), PC.CONTEXT)).decode()
    with pytest.raises(P.Refused) as err:
        P.verify_signature(P.parse_manifest(json.dumps(m).encode()))
    assert err.value.words == P.BAD_SIG
    assert PC.CONTEXT != P.MLDSA_CONTEXT
    shop.routes[K.FIRST] = b'{"format": "something else"}'
    K.browse(c)
    assert K.notice(c) == PC.NOT_LIST and setting(A, "plugin_catalog_serial_2") == "5"

def test_the_signed_bytes_are_the_canonical_json_without_the_signature():
    import plugin_catalog as PC
    c = {"serial": 2, "format": PC.FORMAT, "plugins": [{"z": 1, "a": "é"}], "signature_mldsa87": "x"}
    assert PC.canonical(c) == b'{"format":"lumenaureum-catalog/1","plugins":[{"a":"\\u00e9","z":1}],"serial":2}'
    assert PC.CATALOG_URLS == ("https://github.com/lumenaureum/plugins/releases/latest/download/catalog-2.json",
                               "https://lumenaureum.org/plugins/catalog-2.json")
    assert PC.default_expiry("2026-12-09T00:00:00Z") == "2027-12-09T00:00:00Z"

def test_an_expired_list_still_lists_and_says_it_is_out_of_date(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    e = shop.offer("sample_tool", TOOL_FILES, title="Sample tool")
    shop.publish(K.catalog([e], issued=datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=400)))
    K.browse(c)
    p = text(c.get("/settings/plugins", environ_base=E))
    assert "This list is out of date." in p and "Add Sample tool" in p

def test_add_then_update_from_the_list_through_the_add_from_link_checks(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    e = shop.offer("sample_tool", TOOL_FILES, title="Sample tool")
    shop.publish(K.catalog([e], serial=1))
    K.browse(c)
    K.add_listed(A, c, "sample_tool", password="wrong password")
    assert "That password isn't right." in K.notice(c) and recorded(A) == []
    K.add_listed(A, c, "sample_tool")
    assert "Added sample_tool 1.0.0. It stays off until you turn it on." in K.notice(c)
    assert recorded(A) == ["plugin_package_sample_tool"] and setting(A, "plugin_label_sample_tool") == "Sample tool"
    p = text(c.get("/settings/plugins", environ_base=E))
    assert tile(c, "sample_tool")[0] == "Installed" and "Turn on" in tile(c, "sample_tool")[1] and "Add Sample tool" not in p
    assert 'id="added-sample_tool"' in page(c, "/settings/plugins?tab=installed")
    A, c = studio(tmp_path, monkeypatch)
    assert "sample_tool" in A.ADDED_OFF and "Sample tool" in text(c.get("/settings/plugins", environ_base=E))
    e2 = shop.offer("sample_tool", TOOL_FILES, version="1.1.0", title="Sample tool")
    shop.publish(K.catalog([e2], serial=2))
    K.browse(c)
    p = text(c.get("/settings/plugins", environ_base=E))
    assert tile(c, "sample_tool")[0] == "Update to 1.1.0" and "Update Sample tool to 1.1.0" in p
    K.add_listed(A, c, "sample_tool")
    assert "Updated sample_tool to 1.1.0." in K.notice(c)
    con = A.connect()
    got = json.loads(con.execute("SELECT value FROM settings WHERE key='plugin_package_sample_tool'").fetchone()[0])
    con.close()
    assert got["manifest"]["version"] == "1.1.0"
    assert tile(c, "sample_tool")[0] == "Installed"

def test_the_package_must_be_the_one_the_list_names(shop, tmp_path, monkeypatch):
    import plugin_install as P
    A, c = studio(tmp_path, monkeypatch)
    e = shop.offer("sample_tool", TOOL_FILES)
    shop.publish(K.catalog([dict(e, sha256="0" * 64)]))
    K.browse(c)
    K.add_listed(A, c, "sample_tool")
    assert K.notice(c) == P.NOT_LISTED and recorded(A) == []
    shop.publish(K.catalog([dict(e, name="other_tool")], serial=2))
    K.browse(c)
    K.add_listed(A, c, "other_tool")
    assert K.notice(c) == P.NOT_LISTED and recorded(A) == []
    K.add_listed(A, c, "not_listed")
    assert "isn't on the plugin list this studio has" in K.notice(c) and recorded(A) == []

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 64

def _sha(b):
    import hashlib
    return hashlib.sha256(b).hexdigest()

def _store_entry(shop, **kw):
    e = shop.offer("sample_tool", TOOL_FILES, title="Sample tool")
    e.update(tagline="A tool for the tests, on your terms.", category="Shoot day", released="2026-12-15", size=4096,
             license="AGPL-3.0", source="https://example.org/plugins/sample_tool.py", adds=["A page of its own", "A line on Today"],
             reach=[dict(what="Your web host", why="To fetch a note."), dict(what="Nothing else", why="It contacts no one.")],
             whatsnew="First in the library.", icon=dict(path="sample.png", sha256=_sha(PNG)),
             screenshots=[dict(path="sample-1.jpg", sha256=_sha(JPEG))])
    e.update(kw)
    return e

def test_discover_is_a_store_of_cards_and_each_plugin_has_its_own_page(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    shop.publish(K.catalog([_store_entry(shop), dict(_store_entry(shop), name="later_tool", title="Later tool",
                                                      category="Money", min_app="9.0")]))
    p = page(c)
    assert 'id="tab-discover" href="/settings/plugins" aria-current="page"' in p and 'id="browse-first"' in p
    assert "<details" not in main(p) and "Featured" not in p
    assert "Add features to your studio. Every plugin from Lumen Aureum is signed by Walk Up Web LLC and checked before it runs." in text(p)
    assert "See the plugins Lumen Aureum publishes." in text(p) and "free to add" not in p
    assert text(main(p)).count("Walk Up Web") == 1
    K.browse(c)
    p = page(c)
    assert "<details" not in main(p)
    assert 'placeholder="Search plugins"' in p and text(main(p)).count("Walk Up Web") == 1
    chips = re.findall(r'data-f-key="cat" data-f-val="([^"]+)"', p)
    assert chips == ["Shoot day", "Money"]
    chip, words = tile(c, "sample_tool")
    assert chip == "Free" and "Sample tool A plugin for the tests. Free Get" in words
    assert tile(c, "later_tool")[0] == "Needs 9.0" and "Get" not in tile(c, "later_tool")[1]
    assert re.search(r"Checked today · Check again", text(p))
    assert "Have a plugin file or a link from a seller? Add a plugin" in text(p)

    dlg = text(re.search(r'<dialog[^>]*id="get-sample_tool-dlg".*?</dialog>', p, re.S).group(0))
    for words_ in ("Add Sample tool", "Version 1.0.0. Adding restarts Lumen Aureum, so you sign in again.",
                   "Current password", "Two-factor code", "Cancel", "Add"):
        assert words_ in dlg, words_
    assert "sign" not in dlg.replace("sign in", "").lower()
    assert 'id="get-later_tool-dlg"' not in p

    d = page(c, "/settings/plugins/catalog/sample_tool")
    t = text(d)
    assert "Walk Up Web" not in text(main(d)) and "Signed" not in text(main(d))
    for words_ in ("Settings › Plugins › Sample tool", "A tool for the tests, on your terms.",
                   "Sample tool A tool for the tests, on your terms. Free Get", "Get Adds in about a minute",
                   "What it adds A page of its own A line on Today",
                   "What it can reach Your web host To fetch a note. Nothing else It contacts no one. Your studio's records "
                   "Like every plugin, it runs inside your studio and can read what the studio holds.",
                   "What's new in 1.0.0 First in the library.", "Version 1.0.0", "Released Dec 2026",
                   "Needs Lumen Aureum 1.0 or newer", "Size 4 KB", "License AGPL-3.0, free", "Source Read the code"):
        assert words_ in t, words_
    assert 'href="https://example.org/plugins/sample_tool.py"' in d and 'id="get-sample_tool-dlg"' in d
    assert c.get("/settings/plugins/catalog/not_listed", environ_base=E).status_code == 302

    for doc in (p, d):
        srcs = re.findall(r'<img[^>]+src="([^"]*)"', doc)
        assert all(s_.startswith("/") and not s_.startswith("//") for s_ in srcs), srcs
        assert any(s_.startswith("/settings/plugins/picture/") for s_ in srcs)
    assert f'src="/settings/plugins/picture/{_sha(PNG)}"' in p and f'src="/settings/plugins/picture/{_sha(JPEG)}"' in d

def test_installed_lists_built_in_and_added_plugins_each_on_one_line(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    shop.publish(K.catalog([_store_entry(shop)]))
    K.browse(c)
    K.add_listed(A, c, "sample_tool")
    A, c = studio(tmp_path, monkeypatch)
    p = page(c, "/settings/plugins?tab=installed")
    assert 'id="tab-installed" href="/settings/plugins?tab=installed" aria-current="page"' in p and "<details" not in main(p)
    assert p.index('id="added"') < p.index('id="built-in"')
    row = re.search(r'<li class="ui-item" id="plg-sample_tool">.*?</li>', p, re.S).group(0)
    assert "From Lumen Aureum (signed)" in text(row) and "Version 1.0.0." in text(row) and "Turn on" in row
    assert "Remove" in row
    built = p[p.index('id="built-in"'):]
    assert "Online galleries" in built and "From Lumen Aureum (signed)" not in built and "sample_tool" not in built
    assert 'id="rm-sample_tool-dlg"' in p

def test_pictures_are_fetched_only_when_a_store_page_shows_them_and_only_if_signed(shop, tmp_path, monkeypatch):
    import plugin_catalog as PC
    A, c = studio(tmp_path, monkeypatch)
    e = _store_entry(shop)
    shop.routes["/github/sample.png"] = PNG
    shop.routes["/github/sample-1.jpg"] = b"\xff\xd8\xff not the signed bytes"
    shop.routes["/site/sample-1.jpg"] = JPEG
    shop.publish(K.catalog([e]))
    assert c.get(f"/settings/plugins/picture/{_sha(PNG)}", environ_base=E).status_code == 404
    assert shop.requests == []
    K.browse(c)
    for url in ("/settings/plugins?tab=installed", "/", "/settings?tab=profile"):
        page(c, url)
    assert [q["path"] for q in shop.requests] == [K.FIRST]
    r = c.get(f"/settings/plugins/picture/{_sha(PNG)}", environ_base=E)
    assert (r.status_code, r.data, r.headers["Content-Type"], r.headers["X-Content-Type-Options"]) == (
        200, PNG, "image/png", "nosniff")
    r = c.get(f"/settings/plugins/picture/{_sha(JPEG)}", environ_base=E)
    assert (r.status_code, r.data, r.headers["Content-Type"]) == (200, JPEG, "image/jpeg")
    assert [q["path"] for q in shop.requests][1:] == ["/github/sample.png", "/github/sample-1.jpg", "/site/sample-1.jpg"]
    assert all(set(q["headers"]) & {"cookie", "authorization", "referer"} == set() for q in shop.requests)
    n = len(shop.requests)
    assert c.get(f"/settings/plugins/picture/{_sha(PNG)}", environ_base=E).data == PNG
    assert len(shop.requests) == n
    kept = sorted(p_.name for p_ in (tmp_path / "plugin-pictures").iterdir())
    assert kept == sorted([f"{_sha(PNG)}.png", f"{_sha(JPEG)}.jpg"])
    (tmp_path / "plugin-pictures" / f"{_sha(PNG)}.png").write_bytes(b"\x89PNG changed on disk")
    shop.routes["/github/sample.png"] = shop.routes["/site/sample.png"] = b"\x89PNG\r\n\x1a\n other bytes"
    assert c.get(f"/settings/plugins/picture/{_sha(PNG)}", environ_base=E).status_code == 404
    assert c.get("/settings/plugins/picture/" + "0" * 64, environ_base=E).status_code == 404
    assert c.get("/settings/plugins/picture/../../crm.db", environ_base=E).status_code == 404
    assert len(shop.requests) == n + 2

    big = b"\x89PNG\r\n\x1a\n" + b"\0" * PC.MAX_ICON
    shop.publish(K.catalog([_store_entry(shop, icon=dict(path="big.png", sha256=_sha(big)))], serial=2))
    shop.routes["/github/big.png"] = big
    K.browse(c)
    assert c.get(f"/settings/plugins/picture/{_sha(big)}", environ_base=E).status_code == 404
    shop.publish(K.catalog([_store_entry(shop, icon=dict(path="pic.png", sha256=_sha(JPEG)),
                                               screenshots=[])], serial=3))
    shop.routes["/github/pic.png"] = JPEG
    K.browse(c)
    assert c.get(f"/settings/plugins/picture/{_sha(JPEG)}", environ_base=E).status_code == 404

@pytest.mark.parametrize("field, value", [
    ("icon", {"path": "sample.jpg", "sha256": "0" * 64}), ("icon", {"path": "../crm.db.png", "sha256": "0" * 64}),
    ("screenshots", [{"path": "a.png", "sha256": "0" * 64}] * 5), ("screenshots", [{"path": "a.gif", "sha256": "0" * 64}]),
    ("reach", [{"what": "Your web host"}]), ("adds", ["x"] * 9), ("source", "http://example.org/"),
    ("released", "December 2026"), ("size", "96 KB"), ("tagline", "x" * 121)])
def test_a_list_whose_store_fields_are_the_wrong_shape_is_refused(shop, tmp_path, monkeypatch, field, value):
    import plugin_catalog as PC
    A, c = studio(tmp_path, monkeypatch)
    shop.publish(K.catalog([_store_entry(shop, **{field: value})]))
    K.browse(c)
    assert K.notice(c) == PC.NOT_LIST and setting(A, "plugin_catalog_serial_2") is None

def test_a_withdrawn_version_is_refused_at_add_and_stops_loading(shop, tmp_path, monkeypatch):
    import io

    import plugin_install as P
    A, c = studio(tmp_path, monkeypatch)
    _m, data = K.package("sample_tool", TOOL_FILES)
    r = c.post("/settings/plugins/add", data=dict(K.confirm(A), how="file", package=(io.BytesIO(data), "p.zip")),
               content_type="multipart/form-data", environ_base=E)
    assert r.status_code == 302 and recorded(A) == ["plugin_package_sample_tool"]
    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES ('plugin_on_sample_tool', '1')")
    con.commit()
    con.close()
    wd = tmp_path / "withdrawn.json"
    wd.write_text(json.dumps({"withdrawn": [{"name": "sample_tool", "version": "1.0"}]}))
    monkeypatch.setattr(P, "WITHDRAWN_FILE", wd)
    A, c = studio(tmp_path, monkeypatch)
    assert "sample_tool" not in running(A) and c.get("/sample-tool", environ_base=E).status_code == 404
    assert A.PLUGIN_ERRORS == ["sample_tool (added): Lumen Aureum withdrew version 1.0.0: update it from Browse plugins"]
    assert "withdrew version 1.0.0" in text(c.get("/settings/plugins", environ_base=E))
    with pytest.raises(P.Refused) as err:
        P.verify_package(data)
    assert err.value.words == P.WITHDRAWN.format(name="sample_tool", version="1.0.0")
    e = shop.offer("sample_tool", TOOL_FILES, title="Sample tool")
    shop.publish(K.catalog([e]))
    K.browse(c)
    p = text(c.get("/settings/plugins", environ_base=E))
    assert tile(c, "sample_tool")[0] == "Withdrawn" and "Update Sample tool" not in p
    assert 'data-tip="Version 1.0.0 was withdrawn."' in page(c)
    _m, newer = K.package("sample_tool", TOOL_FILES, version="1.0.1")
    c.post("/settings/plugins/add", data=dict(K.confirm(A), how="file", package=(io.BytesIO(newer), "p.zip")),
           content_type="multipart/form-data", environ_base=E)
    assert "Updated sample_tool to 1.0.1." in K.notice(c)
    import hashlib
    wd.write_text(json.dumps({"withdrawn": [{"name": "sample_tool", "sha256": hashlib.sha256(newer).hexdigest()}]}))
    with pytest.raises(P.Refused, match="withdrew sample_tool 1.0.1"):
        P.verify_package(newer)
    assert P.is_withdrawn("sample_tool", "1.0.2") is False

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "db-1.8.3"
FIX_FILES = ("crm.db", "keyring.json", "deletions.json", "doc-numbers.json", "ntfy.json")
FIX_PASSWORD = "river stone lamp harbor tulip"
STAND_IN = b'''def register(ctx):
    ctx.switchable(default=False, label="Print orders")

    @ctx.app.get("/stand-in-prints", endpoint="stand_in_prints")
    def stand_in_prints():
        return str(ctx.q("SELECT COUNT(*) AS n FROM print_orders", one=True)["n"])
'''

def _fixture_app(tmp_path, monkeypatch, copy):
    if copy:
        for name in FIX_FILES:
            shutil.copyfile(FIXTURE / name, tmp_path / name)
        for d in ("photos", "vault"):
            shutil.copytree(FIXTURE / d, tmp_path / d)
        (tmp_path / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(tmp_path / "vault")}}))
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries"), ("CRM_SITE_ROOT", "site")):
        monkeypatch.setenv(k, str(tmp_path / v))
    for k in ("CRM_KEYRING", "CRM_PHOTO_FOLDERS", "CRM_PLUGIN_DIRS"):
        monkeypatch.delenv(k, raising=False)
    fresh_modules()
    import app as A
    from vault import backup as B
    monkeypatch.setattr(B, "sealed_backup", lambda *a, **kw: None)
    from helpers import HttpsClient
    A.app.test_client_class = HttpsClient
    return A, A.app.test_client()

def _sign_in(A, c):

    import auth
    r = c.post("/login", data=dict(email="owner@example.com", password=FIX_PASSWORD), environ_base=E)
    assert r.status_code in (200, 302)

    r = c.post("/login/2fa", data=dict(code=auth.totp("JBSWY3DPEHPK3PXP", at=time.time() + 30)), environ_base=E)
    assert r.status_code == 302 and "/login" not in r.location, r.location
    con = A.connect()
    con.execute("UPDATE users SET totp_last=0")
    con.commit()
    con.close()

def _restart(tmp_path, monkeypatch, copy=False):
    A, c = _fixture_app(tmp_path, monkeypatch, copy)
    _sign_in(A, c)
    return A, c

def _alerts(c):
    return text(c.get("/alerts", environ_base=E))

NOTICE = "now a plugin you add in Settings, Plugins, from Browse plugins, or with Add from a file when the studio has no internet access."

def test_an_updated_studio_that_had_the_four_on_keeps_their_records_and_is_told_until_it_adds_or_dismisses(
        shop, tmp_path, monkeypatch):
    A, c = _restart(tmp_path, monkeypatch, copy=True)
    con = A.connect()
    assert [setting(A, f"plugin_on_{n}") for n in MOVED] == ["1"] * 4
    assert [tuple(r) for r in con.execute("SELECT name, serial FROM equipment")] == [("Camera body", "SN-1830")]
    assert [tuple(r) for r in con.execute("SELECT name, role FROM crew")] == [("Second Shooter", "Second shooter")]
    con.execute("INSERT INTO calsend_secret (name, value, at) VALUES ('sign-in', x'00', 0)")
    con.execute("INSERT INTO print_orders (oid, gid, state, payload) VALUES ('o-kept', 'g-kept', 'new', '{}')")
    con.commit()
    before = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("equipment", "crew", "calsend_secret", "print_orders")}
    con.close()
    for _ in range(2):
        A, c = _restart(tmp_path, monkeypatch)
        a = _alerts(c)
        for label in ("Equipment:", "Crew:", "Send sessions to your calendar:", "Print orders:"):
            assert f"{label} {NOTICE}" in a, label
        assert "Your equipment records and packing lists are kept." in a and "Your crew list and call sheets are kept." in a
        assert a.count("Dismiss") == 4
        assert not any(n in running(A) for n in MOVED)
    con = A.connect()
    assert {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in before} == before
    con.close()
    assert shop.requests == []

    r = c.post("/settings/plugins/moved-dismiss", data={"name": "crew"}, environ_base=E)
    assert r.status_code == 302 and "Crew:" not in _alerts(c)
    A, c = _restart(tmp_path, monkeypatch)
    assert "Crew:" not in _alerts(c) and "Equipment:" in _alerts(c)

    e = shop.offer("prints", {"prints.py": STAND_IN}, title="Print orders")
    shop.publish(K.catalog([e]))
    K.browse(c)
    assert "Add Print orders" in text(c.get("/settings/plugins", environ_base=E))
    K.add_listed(A, c, "prints", password=FIX_PASSWORD)
    assert "Added prints 1.0.0. It is on, as it was before." in K.notice(c), K.notice(c)
    assert "Print orders:" not in _alerts(c)
    A, c = _restart(tmp_path, monkeypatch)
    assert "prints" in running(A) and not A.PLUGIN_ERRORS
    assert c.get("/stand-in-prints", environ_base=E).get_data(as_text=True) == str(before["print_orders"])
    a = _alerts(c)
    assert "Print orders:" not in a and "Crew:" not in a and "Equipment:" in a and "Send sessions to your calendar:" in a
    import catalog_env
    c.post("/settings/plugins/remove", data=dict(catalog_env.confirm(A, FIX_PASSWORD), name="prints"), environ_base=E)
    A, c = _restart(tmp_path, monkeypatch)
    assert "Print orders:" not in _alerts(c)
    con = A.connect()
    assert con.execute("SELECT COUNT(*) FROM print_orders").fetchone()[0] == before["print_orders"]
    con.close()

def test_a_studio_that_never_turned_one_on_is_told_nothing(tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('plugin_on_equipment', '0')")
    con.commit()
    con.close()
    assert "now a plugin you add" not in _alerts(c)
    r = c.post("/settings/plugins/moved-dismiss", data={"name": "gallery"}, environ_base=E)
    assert r.status_code == 302 and setting(A, "plugin_moved_seen_gallery") is None

def test_a_fresh_install_holds_the_moved_plugins_tables_with_none_added(tmp_path, monkeypatch):

    import sqlite3
    A, c = studio(tmp_path, monkeypatch)
    want = sqlite3.connect(":memory:")
    want.executescript("CREATE TABLE sessions (id INTEGER PRIMARY KEY); CREATE TABLE expenses (id INTEGER PRIMARY KEY);"
                       + A.KEPT_PLUGIN_TABLES)
    names = sorted(r[0] for r in want.execute("SELECT name FROM sqlite_master WHERE type='table'")
                   if r[0] not in ("sessions", "expenses"))
    assert names == sorted(["calsend_events", "calsend_secret", "call_sheets", "crew", "equipment", "packing_lists",
                            "packing_ticks", "session_crew"])
    con = A.connect()
    try:
        for t in names:
            have = [r[1:3] for r in con.execute(f"PRAGMA table_info({t})")]
            assert have == [r[1:3] for r in want.execute(f"PRAGMA table_info({t})")], t
    finally:
        con.close()
    assert not any(n in running(A) for n in MOVED)

