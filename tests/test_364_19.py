import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules

E = {"REMOTE_ADDR": "127.0.0.1"}
OTHER = {"REMOTE_ADDR": "127.0.0.2"}

@pytest.fixture
def fresh(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "data/crm.db"), ("CRM_STORAGE_CFG", "data/storage.json"), ("CRM_PHOTOS_ROOT", "data/photos"),
                 ("CRM_GALLERY_ROOT", "data/galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "kept-by-the-install.txt").write_text("here before the demo")
    fresh_modules()
    import app as A
    return A, A.app.test_client(), tmp_path / "data"

def _start(A, c):
    t = time.monotonic()
    r = c.post("/demo/start", environ_base=E)
    took = time.monotonic() - t
    assert r.status_code == 302 and r.headers["Location"].endswith("/"), r.headers.get("Location")
    return took

def test_the_first_page_offers_the_demo_beside_setting_up(fresh):
    A, c, _ = fresh
    page = c.get("/setup/owner", environ_base=E).get_data(as_text=True)
    assert "Try the demo" in page and "Set up my studio" in page
    assert page.index("Set up my studio") < page.index("Try the demo")

    import re
    choice = page.split('id="start-choice"', 1)[1].split('id="restore-instead"', 1)[0]
    assert re.search(r'class="ui-btn ui-btn-primary" href="#setup-you">Set up my studio</a>\s*<p class="help">[^<]+</p>', choice)
    assert re.search(r'<button class="ui-btn ui-btn-primary">Try the demo</button>\s*<p class="help">[^<]+</p>', choice)
    assert "ui-btn-quiet" not in choice

def test_the_demo_opens_filled_in_seconds_with_a_banner_everywhere(fresh):
    A, c, data = fresh
    took = _start(A, c)
    assert took < 10, took
    today = c.get("/", environ_base=E).get_data(as_text=True)
    assert "The Harlows" in today or "Harlow" in today
    for url in ("/", "/clients", "/sessions", "/galleries", "/settings", "/alerts"):
        r = c.get(url, environ_base=E)
        assert r.status_code == 200, url
        page_ = r.get_data(as_text=True)
        assert 'id="demo-banner"' in page_ and "Set up my studio for real" in page_
        banner_ = page_.split('id="demo-banner"', 1)[1].split("</div>", 1)[0]
        assert 'data-confirm="This erases the demo and starts setting up your studio."' in banner_
    with A.app.app_context():
        assert A.q("SELECT COUNT(*) n FROM photo_files WHERE state='done'", one=True)["n"] == 8
        g = A.q("SELECT * FROM galleries", one=True)
        assert g["built_at"] and not g["uploaded_at"] and (g["upload_state"] or "") == ""
    import datakey
    assert not datakey.exists()
    assert not (data / "keyring.json").exists()
    alerts = c.get("/alerts", environ_base=E).get_data(as_text=True)
    assert "no master key" not in alerts and "No backup" not in alerts

def test_only_the_browser_that_started_it_gets_in(fresh):
    A, c, data = fresh
    _start(A, c)
    other = A.app.test_client()
    r = other.get("/", environ_base=OTHER)
    assert r.headers["Location"].endswith("/demo/elsewhere")
    for url in ("/clients", "/setup/owner", "/login", "/settings"):
        assert other.get(url, environ_base=OTHER).headers["Location"].endswith("/demo/elsewhere"), url
    r = other.post("/demo/real", environ_base=OTHER)
    assert r.headers["Location"].endswith("/demo/elsewhere") and (data / "demo.json").exists()
    page = other.get("/demo/elsewhere", environ_base=OTHER).get_data(as_text=True)
    assert "setup code" in page and "Harlow" not in page
    r = other.post("/demo/elsewhere", data={"claim": "0000-0000-0000"}, environ_base=OTHER)
    assert b"Wrong setup code" in r.data and (data / "demo.json").exists()
    c.set_cookie("la_demo", "not-the-token", domain="localhost")
    assert c.get("/", environ_base=E).headers["Location"].endswith("/demo/elsewhere")

def test_another_browser_with_the_setup_code_erases_it(fresh):
    A, c, data = fresh
    _start(A, c)
    other = A.app.test_client()
    r = other.post("/demo/elsewhere", data={"claim": sys.modules["netsec"].claim_code()}, environ_base=OTHER)
    assert r.headers["Location"].endswith("/setup/owner")
    assert not (data / "demo.json").exists() and not (data / "crm.db").exists()
    assert c.get("/", environ_base=E).headers["Location"].endswith("/setup/owner")

def test_nothing_leaves_a_demo(fresh, monkeypatch):
    A, c, data = fresh
    _start(A, c)
    for url in ("/security", "/vault", "/settings/import", "/settings/plugins/add", "/setup/storage",
                "/setup/galleries", "/settings/studio-page/upload", "/settings/calendar-send/now", "/gallery/sync",
                "/session/4/gallery/upload", "/settings/reset", "/clients/import"):
        r = c.post(url, data={}, environ_base=E)
        assert r.status_code == 302 and r.headers["Location"].endswith("/"), url
    import demo
    from vault import backends as B
    for cfg in ({"type": "sftp", "host": "h", "user": "u", "root": "r"}, {"type": "s3", "bucket": "b", "access_key": "a",
                                                                         "secret_key": "s"},
                {"type": "local", "path": str(data), "public": True}):
        with pytest.raises(demo.Refused):
            B.from_config(cfg)
    import locknotice
    with pytest.raises(demo.Refused):
        locknotice._post("https://ntfy.example.com/t", b"x", {})
    import calsend
    with pytest.raises(demo.Refused):
        calsend.fetch("GET", "https://calendar.example.com/")
    page = c.get("/settings?tab=plugins", environ_base=E)
    assert page.status_code in (200, 302)

def test_set_up_for_real_erases_everything_then_normal_setup(fresh):
    A, c, data = fresh
    before = sorted(os.listdir(data))
    _start(A, c)
    assert (data / "galleries").exists() and (data / "crm.db").exists()
    r = c.post("/demo/real", environ_base=E)
    assert r.headers["Location"].endswith("/setup/owner")
    assert sorted(os.listdir(data)) == before
    assert (data / "kept-by-the-install.txt").read_text() == "here before the demo"
    import datakey
    assert not datakey.is_unlocked() and not datakey.exists()
    assert c.get("/", environ_base=E).headers["Location"].endswith("/setup/owner")
    from test_auth import claim
    claim(c, A)
    assert datakey.exists() and datakey.is_unlocked()
    r = c.post("/setup/business", data=dict(business_name="North Light", photographer_name="Sam"), environ_base=E)
    assert r.status_code == 302
    page = c.get("/", environ_base=E).get_data(as_text=True)
    assert 'id="demo-banner"' not in page and "Harlow" not in page
    with A.app.app_context():
        assert A.q("SELECT COUNT(*) n FROM households", one=True)["n"] == 0
        assert A.q("SELECT COUNT(*) n FROM photo_files", one=True)["n"] == 0
    import demo
    with pytest.raises(demo.Refused):
        demo.erase()

def test_a_restart_erases_a_demo_it_can_no_longer_open(fresh, tmp_path):
    A, c, data = fresh
    _start(A, c)
    assert (data / "crm.db").exists()
    fresh_modules()
    import app as A2
    assert not (data / "demo.json").exists() and not (data / "crm.db").exists() and not (data / "galleries").exists()
    c2 = A2.app.test_client()
    assert c2.get("/", environ_base=E).headers["Location"].endswith("/setup/owner")
    assert "Try the demo" in c2.get("/setup/owner", environ_base=E).get_data(as_text=True)

def test_the_demo_is_never_offered_once_a_studio_has_an_owner(fresh):
    A, c, data = fresh
    from test_auth import claim
    claim(c, A)
    assert c.post("/demo/start", environ_base=E).status_code in (404, 302)
    assert not (data / "demo.json").exists()

