import html
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers_tools import need_tool
from test_gallery_lifecycle_e2e import E, site
from test_passphrase_170 import _remove

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HARNESS = os.path.join(ROOT, "tests", "viewer_harness.js")

def _page(site, url):
    return html.unescape(site.c.get(url, environ_base=E).get_data(as_text=True))

def _client_page(site, sid):
    hid = site.q("SELECT household_id FROM sessions WHERE id=?", (sid,))[0][0]
    return _page(site, f"/c/{hid}?s={sid}")

def _preview_hrefs(page):
    return re.findall(r'href="(/gallery-preview/[^"]+)"[^>]*>\s*(?:<[^>]+>\s*)*([^<]+)', page)

def _open(site, sid, runs):

    import base64
    node = need_tool("node")
    gid = site.gid(sid)
    files = {p.name: base64.b64encode(p.read_bytes()).decode() for p in (site.host / gid).iterdir() if p.is_file()}
    page = site.tmp / "page.html"
    page.write_bytes((site.host / gid / "index.html").read_bytes())
    cf = site.tmp / "runs.json"
    cf.write_text(json.dumps(dict(gid=gid, files=files, runs=runs)))
    return json.loads(subprocess.run([node, HARNESS, str(page), str(cf)], capture_output=True, text=True,
                                     timeout=180, check=True).stdout)

def test_preview_skips_the_passphrase_the_client_link_asks_for_it(site):
    sid = site.gallery("Lane", title="Lane by the river")
    key, ekey = site.q("SELECT key, ekey FROM galleries WHERE session_id=?", (sid,))[0]
    word = site.q("SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0][0]
    assert word and ekey and ekey != key
    page = _client_page(site, sid)
    pv = [h for h, label in _preview_hrefs(page) if "Preview the gallery" in label]
    assert pv, "no Preview the gallery link"
    frag = pv[0].split("#", 1)[1]
    assert frag == "k=" + ekey
    link = site.link(sid)
    assert link.endswith("&c=1") and ("k=" + key) in link
    out = _open(site, sid, [dict(name="preview", hash="#" + frag, words=[]),
                            dict(name="client", hash="#" + link.split("#", 1)[1], words=[word])])
    assert out["preview"]["title"] == "Lane by the river"
    assert not any("passphrase" in s_["say"] + s_["err"] for s_ in out["preview"]["seen"])
    assert out["client"]["title"] == "Lane by the river"
    assert "protected by a passphrase" in out["client"]["seen"][0]["say"]

def _menu_item(page, label):

    m = re.search(r'<a class="ui-menu-item ui-topic-item" role="menuitem" href="([^"]+)"[^>]*><span class="ui-topic-label">'
                  + re.escape(label) + "<", page)
    if m:
        return m.group(1), None
    m = re.search(r'aria-disabled="true"><span class="ui-topic-label">' + re.escape(label)
                  + r'</span><small class="ui-topic-why">([^<]+)<', page)
    assert m, label
    return None, m.group(1)

def test_preview_as_the_client_opens_it_asks_for_the_passphrase(site):
    sid = site.gallery("Lane", title="Lane by the river")
    key = site.q("SELECT key FROM galleries WHERE session_id=?", (sid,))[0][0]
    word = site.q("SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0][0]
    page = _client_page(site, sid)
    href, why = _menu_item(page, "Preview as the client opens it")
    assert why is None and href == f"/gallery-preview/{site.gid(sid)}/#k={key}&c=1"
    assert re.search(re.escape(f'href="{href}"') + r' target="_blank" rel="noopener"', page)

    assert _menu_item(page, "Preview the gallery")[0].endswith("#k=" + site.q(
        "SELECT ekey FROM galleries WHERE session_id=?", (sid,))[0][0])
    frag = href.split("#", 1)[1]
    out = _open(site, sid, [dict(name="asks", hash="#" + frag, words=["heron maple tide", word]),
                            dict(name="no_word", hash="#" + frag, words=[])])
    assert "protected by a passphrase" in out["asks"]["seen"][0]["say"]
    assert out["asks"]["seen"][1]["err"].startswith("That passphrase doesn't open this gallery")
    assert out["asks"]["title"] == "Lane by the river"
    assert out["no_word"]["title"] == ""
    r = site.c.get(href.split("#", 1)[0], environ_base=E)
    assert r.status_code == 200 and "Content-Security-Policy" in r.headers

def test_no_passphrase_to_ask_for_grays_it_with_the_reason(site):
    sid = site.gallery("Lane")
    _remove(site, sid, "the family asked for a plain link")
    page = _client_page(site, sid)
    assert _menu_item(page, "Preview as the client opens it") == (None, "No passphrase to ask for")
    assert _menu_item(page, "Preview the gallery")[0]

def test_not_built_yet_grays_it(site):
    con = site.A.connect()
    hid = con.execute("INSERT INTO households (name) VALUES ('Lane')").lastrowid
    sid = con.execute("INSERT INTO sessions (household_id, type, stage, shoot_date) VALUES (?, 'family', 'shot', "
                      "'2026-10-10')", (hid,)).lastrowid
    con.commit()
    con.close()
    page = _client_page(site, sid)
    assert _menu_item(page, "Preview as the client opens it") == (None, "Build it first")

