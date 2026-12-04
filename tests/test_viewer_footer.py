import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_viewer_download import BASE, GID, _open, _photos, browser
from test_viewer_browser import Host
from helpers import fresh_modules

pytest.importorskip("playwright.sync_api")
EMAIL = "hello.from.a.rather.long.studio.address@example-photography-studio.com"

@pytest.fixture(scope="module")
def built(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("viewer_footer")
    was = os.environ.get("CRM_GALLERY_ROOT")
    os.environ["CRM_GALLERY_ROOT"] = str(tmp / "galleries")
    fresh_modules()
    from plugins import gallery as G
    _photos(tmp / "src", 1)
    out = {}
    for name, studio, who in (("own", "Sam Sample Photography", "Sam Sample"),
                              ("other", "Sample Light Studio", "Alex Lens")):
        G.OUT_ROOT = tmp / name
        key = G.new_key()
        G.build(GID, tmp / "src", key, picks=dict(post=True), download=True,
                brand=dict(client="The Sample Family", studio=studio, photographer=who, email=EMAIL, phone="555-0100",
                           what="Portrait session", site="https://studio.example.com/"))
        json.loads(_open(G, key, (G.OUT_ROOT / GID / "manifest.bin").read_bytes(), "manifest.bin"))
        out[name] = (G.OUT_ROOT / GID, key)
    yield out
    if was is None:
        os.environ.pop("CRM_GALLERY_ROOT", None)
    else:
        os.environ["CRM_GALLERY_ROOT"] = was
    fresh_modules()

def _items(browser, folder, key, width):
    ctx = browser.new_context(bypass_csp=True, viewport={"width": width, "height": 844})
    ctx.route("https://gallery.test/**", Host(folder).handle)
    page = ctx.new_page()
    page.goto(BASE + "#k=" + key)
    page.wait_for_selector(".cell")
    items = page.eval_on_selector_all("#contact > span", "els => els.map(e => { const r = e.getBoundingClientRect(); "
                                      "return [e.textContent, r.left, r.top, r.height, getComputedStyle(e).display]; })")
    ctx.close()
    return items

def test_the_name_shows_once_when_the_studio_carries_it(built, browser):
    folder, key = built["own"]
    assert _items(browser, folder, key, 1280)[0][0] == "Sam Sample Photography"

def test_a_different_photographer_is_named_with_the_studio(built, browser):
    folder, key = built["other"]
    assert _items(browser, folder, key, 1280)[0][0] == "Alex Lens, Sample Light Studio"

def test_on_a_phone_each_item_is_its_own_line_and_never_cut(built, browser):
    folder, key = built["own"]
    items = _items(browser, folder, key, 390)
    texts = [i[0] for i in items]
    assert texts[0] == "Sam Sample Photography" and EMAIL in texts and "555-0100" in texts
    tops = [i[2] for i in items]
    assert tops == sorted(tops) and len(set(round(t) for t in tops)) == len(tops)
    assert all(i[4] == "block" for i in items)
    one_line = min(i[3] for i in items)
    for t, _, _, h, _ in items:
        if t != EMAIL:
            assert h < one_line * 1.5, (t, h)

