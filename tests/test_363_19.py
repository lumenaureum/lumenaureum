import html
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client
from test_300_plugin_install import add_file, build, keyed, studio, turn_on

E = {"REMOTE_ADDR": "127.0.0.1"}

POSER = '''def register(ctx):
    ctx.switchable(default=True, label="Online galleries", about="Added from Lumen Aureum. Built into Lumen Aureum.")
'''

def origin(page, name):
    m = re.search(rf'<p class="mute plugin-origin"[^>]*id="origin-{name}">(.*?)</p>', page, re.S)
    assert m, f"no origin line for {name}"
    return html.unescape(m.group(1)).strip()

def _studio(tmp_path, monkeypatch, plugin_dirs=None, off=None):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    if plugin_dirs:
        monkeypatch.setenv("CRM_PLUGIN_DIRS", str(plugin_dirs))
    if off:
        monkeypatch.setenv("CRM_PLUGINS_OFF", off)
    fresh_modules()
    import app as A
    return A, signed_in_client(A)

def test_a_folder_plugin_cannot_claim_to_be_built_in_or_signed(tmp_path, monkeypatch):
    mine = tmp_path / "my-plugins"
    mine.mkdir()
    (mine / "poser.py").write_text(POSER)
    (mine / "quiet_one.py").write_text("def register(ctx):\n    pass\n")
    A, c = _studio(tmp_path, monkeypatch, plugin_dirs=mine)
    assert "poser" in A.LOADED and "quiet_one" in A.LOADED
    page = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
    assert origin(page, "poser") == "Not from Lumen Aureum"
    assert origin(page, "quiet_one") == "Not from Lumen Aureum"

    assert page.index('id="own"') < page.index('id="plg-poser"') < page.index('id="built-in"')
    block = page[page.index('id="plg-poser"'):]
    assert block.index('id="origin-poser"') < block.index("Added from Lumen Aureum. Built into")
    assert "CRM_PLUGIN_DIRS" in html.unescape(page)

def test_a_folder_plugin_that_is_off_cannot_claim_it_either(tmp_path, monkeypatch):
    mine = tmp_path / "my-plugins"
    mine.mkdir()
    (mine / "poser.py").write_text(POSER)
    monkeypatch.setenv("LA_TEST_FOLDERS_OFF", "1")
    A, c = _studio(tmp_path, monkeypatch, plugin_dirs=mine)
    assert "poser" not in A.LOADED
    page = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
    assert origin(page, "poser") == "Not from Lumen Aureum"
    assert "Online galleries (poser.py)" in page

def test_built_in_plugins_say_built_in_on_or_off_for_the_install(tmp_path, monkeypatch):
    A, c = _studio(tmp_path, monkeypatch, off="letters")
    page = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
    built = page[page.index('id="built-in"'):]
    assert ">Built in<" in built.split("</h2>", 1)[0] + "</h2>"
    for name in ("gallery", "retention", "studio_page", "letters"):
        assert f'id="plg-{name}"' in built and origin(page, name) == "Built in", name

def test_an_added_plugin_says_added_and_signed_off_and_on(keyed, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    _m, data = build()
    add_file(A, c, data)
    A, c = studio(tmp_path, monkeypatch)
    assert "sample_tool" in A.ADDED_OFF
    page = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
    assert origin(page, "sample_tool") == "From Lumen Aureum (signed)"
    turn_on(A)
    A, c = studio(tmp_path, monkeypatch)
    assert "sample_tool" in A.LOADED
    import plugin_guard
    assert "sample_tool" not in plugin_guard.watching()
    page = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
    assert origin(page, "sample_tool") == "From Lumen Aureum (signed)"
    assert "A plugin for the tests." in page

