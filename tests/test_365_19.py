import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}

@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    return A, tmp_path

def _setting(A, k):
    con = A.connect()
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
    finally:
        con.close()
    return r[0] if r else None

def _set(A, k, v):
    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
    con.commit()
    con.close()

def _fast_start(A, c):
    r = c.post("/setup/business", data=dict(business_name="North Light Photo", photographer_name="Sam Rivera",
                                            browser_tz="America/Chicago"), environ_base=E)
    assert r.status_code == 302 and r.headers["Location"].endswith("/"), r.data[:400]
    return r

def _today(c):
    r = c.get("/", environ_base=E)
    assert r.status_code == 200
    return r.get_data(as_text=True)

def test_the_first_run_asks_only_the_two_names(env):
    A, tmp = env
    c = signed_in_client(A, setup_done=False)
    r = c.get("/", environ_base=E)
    assert r.status_code == 302 and r.headers["Location"].endswith("/setup/business")
    page = c.get("/setup/business", environ_base=E).get_data(as_text=True)
    assert 'name="business_name"' in page and 'name="photographer_name"' in page
    assert 'value="Owner"' in page
    for gone in ('name="timezone"', 'name="home_zip"', 'name="business_email"', 'name="studio_name"',
                 "Backups", "Payments and terms", "optional"):
        assert gone not in page, gone
    assert page.count('required') == 2
    assert "Open my studio" in page and "Use the defaults" not in page
    r = c.post("/setup/business", data=dict(business_name="North Light Photo", photographer_name=" "), environ_base=E)
    assert r.status_code == 200 and b"your own name" in r.data and _setting(A, "setup_complete") != "1"

def test_saving_the_names_opens_today_with_backups_on(env):
    A, tmp = env
    c = signed_in_client(A, setup_done=False)
    _fast_start(A, c)
    assert _setting(A, "setup_complete") == "1" and _setting(A, "fast_start") == "1"
    assert _setting(A, "timezone") == "America/Chicago"
    from vault import web as VW
    cfg = VW.config()
    assert cfg["primary"] == {"type": "local", "path": str(tmp / "vault")} and cfg.get("fast_default")
    assert (tmp / "vault" / ".vault-root").exists()
    assert A.app.config["conn_status"]()["primary"]["ok"]
    assert not os.path.exists(tmp / "vault" / "db")
    page = _today(c)
    assert "Finish your studio" in page
    for words in ("contact details and home location", "what you shoot", "payments and terms", "taxes", "documents",
                  "online galleries"):
        assert f"Finish your studio: {words}" in page, words
    assert "Your backups are on the same disk as your studio. Move them somewhere safer." in page
    assert "Move your backups" in page
    alerts = c.get("/alerts", environ_base=E).get_data(as_text=True)
    assert "same disk" not in alerts and "Set up online galleries" not in alerts

def test_each_item_goes_once_saved_or_skipped_and_backups_only_when_safer(env, monkeypatch):
    A, tmp = env
    c = signed_in_client(A, setup_done=False)
    _fast_start(A, c)
    r = c.post("/setup/later/taxes", environ_base=E)
    assert r.status_code == 404
    r = c.post("/setup/later/tax", environ_base=E)
    assert r.status_code == 302
    page = _today(c)
    assert "Finish your studio: taxes" not in page and "Finish your studio: payments and terms" in page
    c.post("/setup/shoot", data={"preset_portrait": "1"}, environ_base=E)
    assert "Finish your studio: what you shoot" not in _today(c)
    _set(A, "business_email", "studio@example.com")
    assert "contact details" not in _today(c)
    import setup
    with A.app.test_request_context():
        items = A.app.config["studio_todo"]()
    assert [i["key"] for i in items][-1] == "backups" and items[-1]["skip"] is None
    monkeypatch.setattr(setup, "same_disk", lambda a, b: False)
    with A.app.test_request_context():
        assert "backups" not in [i["key"] for i in A.app.config["studio_todo"]()]
    for key in ("money", "documents", "galleries"):
        c.post(f"/setup/later/{key}", environ_base=E)
    page = _today(c)
    assert "Finish your studio" not in page

def test_photos_wait_for_a_safer_place_than_the_data_disk(env, monkeypatch):
    A, tmp = env
    c = signed_in_client(A, setup_done=False)
    _fast_start(A, c)
    import photostore
    calls = []
    monkeypatch.setattr(photostore, "mirror_pass", lambda con, b, audit=False: calls.append(b) or (0, 0, 0))
    with A.app.app_context():
        A.mirror_photos()
    assert calls == []
    import setup
    monkeypatch.setattr(setup, "same_disk", lambda a, b: False)
    with A.app.app_context():
        A.mirror_photos()
    assert len(calls) == 1

def test_choosing_a_place_yourself_ends_the_fast_start_folder(env):
    A, tmp = env
    c = signed_in_client(A, setup_done=False)
    _fast_start(A, c)
    other = tmp / "elsewhere"
    other.mkdir()
    r = c.post("/setup/storage", data=dict(only="primary", primary_type="local", primary_path=str(other),
                                           primary_init="1", one_disk_ok="1", backup_time="02:40"), environ_base=E)
    assert r.status_code == 302, r.data[:600]
    from vault import web as VW
    cfg = VW.config()
    assert cfg["primary"]["path"] == str(other) and not cfg.get("fast_default")

def test_a_studio_that_finished_the_older_walk_is_unchanged(env):
    A, tmp = env
    c = signed_in_client(A)
    _set(A, "setup_done", json.dumps(["business", "storage", "shoot", "money", "tax", "documents", "galleries", "network"]))
    page = _today(c)
    assert "Finish your studio" not in page
    with A.app.test_request_context():
        assert A.app.config["studio_todo"]() == []
    from vault import web as VW
    assert not VW.config().get("fast_default")

def test_a_studio_part_way_through_the_older_walk_lands_on_today(env):
    A, tmp = env
    c = signed_in_client(A, setup_done=False)
    _set(A, "business_name", "North Light Photo")
    _set(A, "photographer_name", "Sam Rivera")
    _set(A, "setup_done", json.dumps(["business", "storage", "shoot"]))
    page = _today(c)
    assert _setting(A, "setup_complete") == "1"
    assert "Finish your studio: payments and terms" in page and "Finish your studio: what you shoot" not in page
    c2 = signed_in_client(A, setup_done=False)
    assert c2.get("/setup/tax", environ_base=E).status_code == 200

def test_a_studio_part_way_with_only_the_owner_account_goes_to_the_names(env):
    A, tmp = env
    c = signed_in_client(A, setup_done=False)
    r = c.get("/clients", environ_base=E)
    assert r.headers["Location"].endswith("/setup/business")
    r = c.get("/setup/storage", environ_base=E)
    assert r.status_code == 200

