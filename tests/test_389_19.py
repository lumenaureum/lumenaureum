import html
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}
S3 = dict(type="s3", bucket="galleries", access_key="AK", secret_key="SK", endpoint="https://s3.example.com")

def _app(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    monkeypatch.setenv("HOME", str(tmp_path))
    fresh_modules()
    import app as A
    import setup
    tested = []
    monkeypatch.setattr(setup, "test_backend", lambda cfg, *a, **kw: tested.append(cfg) or None)
    import hostcheck
    monkeypatch.setattr(hostcheck, "capabilities", lambda *a, **kw: dict(kind="ok", features=[], at="now"))
    c = signed_in_client(A)
    return A, c, tested

@pytest.fixture
def env(tmp_path, monkeypatch):
    return _app(tmp_path, monkeypatch)

def _host():
    from vault import web as VW
    return VW.config().get("gallery_host") or {}

def _on_s3_already(A):
    from vault import web as VW
    VW.write_config(dict(VW.config(), gallery_host=dict(S3)))
    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES ('gallery_base_url', 'https://example.com/g/') "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
    con.commit()
    con.close()

def _gallery(A, gid, word, host_fp=None, state="built"):
    from plugins import gallery as Gm
    key = Gm.new_key()
    con = A.connect()
    con.execute("INSERT INTO households (id, name) VALUES (1, 'Lane')")
    con.execute("INSERT INTO sessions (id, household_id, type, gallery_id, gallery_codeword) VALUES (1, 1, 'family', ?, ?)",
                (gid, word))
    con.execute("INSERT INTO galleries (session_id, key, ekey, built_at, upload_state, n_files, host_fp, uploaded_at) "
                "VALUES (1, ?, ?, '2026-11-17', ?, 3, ?, ?)", (key, Gm.codeword_key(key, gid, word), state, host_fp,
                                                               "2026-11-17" if host_fp else None))
    con.commit()
    con.close()

def _state(A):
    con = A.connect()
    try:
        return tuple(con.execute("SELECT upload_state, upload_error FROM galleries WHERE session_id=1").fetchone())
    finally:
        con.close()

def test_the_galleries_step_offers_no_s3_and_the_backup_step_still_does(env):
    A, c, _t = env
    page = c.get("/setup/galleries", environ_base=E).get_data(as_text=True)
    sel = page.split('id="f-gallery_type"', 1)[1].split("</select>", 1)[0]
    assert 'value="s3' not in sel and "Cloud storage" not in sel
    assert 'data-be="gallery_s3"' not in page and 'name="gallery_bucket"' not in page
    store = c.get("/setup/storage?replace=secondary", environ_base=E).get_data(as_text=True)
    assert 'value="s3"' in store and 'value="s3.b2"' in store and 'name="secondary_bucket"' in store

def test_s3_posted_as_the_web_host_is_refused_and_nothing_changes(env):
    A, c, tested = env
    import setup
    form = dict(gallery_days="30", unopened_days="14", gallery_base_url="https://example.com/g/", gallery_type="s3",
                gallery_bucket="galleries", gallery_access_key="AK", gallery_secret_key="SK",
                gallery_endpoint="https://s3.example.com")
    page = html.unescape(c.post("/setup/galleries", data=form, environ_base=E).get_data(as_text=True))
    assert setup.NO_S3_GALLERIES in page and _host().get("type") != "s3" and not tested
    for kind in ("s3", "s3.b2"):
        r = c.post("/setup/test/gallery", data=dict(form, gallery_type=kind), environ_base=E).get_json()
        assert r == {"ok": False, "message": setup.NO_S3_GALLERIES}
    assert not tested

def test_a_settings_file_never_puts_galleries_on_s3_and_imports_the_rest():

    import json
    import settings_io
    f = {"lumen_aureum_settings": 1, "settings": {"business_name": "North Light", "gallery_base_url": "https://example.com/g/"},
         "storage": {"gallery_host": dict(S3), "secondary": dict(S3, bucket="away")}}
    notes = []
    settings, _r, _f, storage = settings_io.parse(json.dumps(f), {}, notes)
    assert notes == [settings_io.SKIPPED_S3_GALLERIES]
    assert settings_io.SKIPPED_S3_GALLERIES == ("Skipped: galleries on S3 storage. Connect a web host that runs PHP in "
                                                "Setup, Online galleries.")
    assert "gallery_host" not in storage and "gallery_base_url" not in settings
    assert settings["business_name"] == "North Light" and storage["secondary"]["bucket"] == "away"
    notes = []
    settings, _r, _f, storage = settings_io.parse(json.dumps(f), {"gallery_host": dict(S3, bucket="other")}, notes)
    assert notes and "gallery_host" not in storage
    notes = []
    settings, _r, _f, storage = settings_io.parse(json.dumps(f), {"gallery_host": dict(S3)}, notes)
    assert not notes and storage["gallery_host"]["secret_key"] == "SK"
    assert settings["gallery_base_url"] == "https://example.com/g/"

def test_importing_another_studios_s3_galleries_into_a_blank_install(tmp_path, monkeypatch):
    import json
    from vault import web as VW
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    c = signed_in_client(A, setup_done=False)
    import io
    body = json.dumps({"lumen_aureum_settings": 1, "settings": {"business_name": "North Light",
                                                               "gallery_base_url": "https://example.com/g/"},
                       "storage": {"gallery_host": dict(S3)}}).encode()
    c.post("/settings/import", data={"back": "/setup/business", "file": (io.BytesIO(body), "s.json")},
           content_type="multipart/form-data", environ_base=E)
    with c.session_transaction() as ss:
        res = dict(ss["import_result"])
    assert res.get("ok") and not res.get("gallery")
    import settings_io
    assert settings_io.SKIPPED_S3_GALLERIES in res["notices"]
    page = html.unescape(c.get("/setup/business", environ_base=E).get_data(as_text=True))
    assert settings_io.SKIPPED_S3_GALLERIES in page and "This file sets your online galleries" not in page
    with A.app.test_request_context():
        assert A.setting("business_name") == "North Light" and not A.setting("gallery_base_url")
    assert "gallery_host" not in VW.config()

def test_a_studio_on_s3_keeps_its_host_and_is_told_what_to_do(env):
    A, c, _t = env
    _on_s3_already(A)
    page = html.unescape(c.get("/setup/galleries", environ_base=E).get_data(as_text=True))
    assert 'id="s3-galleries"' in page and "Cloud storage (S3) no longer hosts galleries" in page
    assert _host() == S3
    G = A.app.view_functions["build_gallery"].__globals__
    with A.app.test_request_context():
        lines = [d for fn in A.hooks.today for d in (fn() or []) if "no longer hosts galleries" in d.get("text", "")]
    assert len(lines) == 1 and "replace=gallery" in lines[0]["link"]
    assert G["static_host"]() and G["has_host"]()

def test_nothing_new_goes_up_to_s3(env, monkeypatch):
    A, c, _t = env
    _on_s3_already(A)
    G = A.app.view_functions["build_gallery"].__globals__
    gid = "g-galOnS3x389AAAAAAAAAAA"
    _gallery(A, gid, G["suggest_codeword"]())
    opened = []
    monkeypatch.setitem(G, "gallery_host", lambda *a: opened.append(1))
    with pytest.raises(RuntimeError) as e:
        G["upload_gallery"](gid)
    assert str(e.value) == G["S3_WORDS"] and not opened
    started = []

    class _T:
        def __init__(self, *a, **kw):
            started.append(kw)

        def start(self):
            pass
    monkeypatch.setattr(G["threading"], "Thread", _T)
    r = c.post("/session/1/gallery/upload", environ_base=E, follow_redirects=True)
    assert _state(A) == ("error", G["S3_WORDS"]) and not started
    assert "no longer hosts galleries" in html.unescape(r.get_data(as_text=True))

def test_a_gallery_online_on_s3_stays_online_when_its_update_is_refused(env, monkeypatch):
    A, c, _t = env
    _on_s3_already(A)
    G = A.app.view_functions["build_gallery"].__globals__
    gid = "g-galOnS3y389AAAAAAAAAAA"
    _gallery(A, gid, G["suggest_codeword"](), host_fp=G["host_fingerprint"](), state="up")
    started = []
    monkeypatch.setattr(G["threading"], "Thread", lambda *a, **kw: started.append(kw))
    c.post("/session/1/gallery/upload", environ_base=E)
    assert _state(A) == ("up", G["S3_WORDS"]) and not started

def test_galleries_never_move_onto_s3(env, monkeypatch):
    A, c, _t = env
    _on_s3_already(A)
    G = A.app.view_functions["build_gallery"].__globals__
    gid = "g-galMoved389AAAAAAAAAAA"
    _gallery(A, gid, G["suggest_codeword"](), host_fp="an-earlier-php-host", state="up")
    uploaded = []
    monkeypatch.setitem(G, "upload_gallery", lambda *a, **kw: uploaded.append(a))
    import jobs
    ran = []

    def _start(app_, key, label, fn, **kw):
        with app_.test_request_context():
            ran.append(fn({}))
    monkeypatch.setattr(jobs, "start", _start)
    c.post("/galleries/move", environ_base=E)
    assert ran and ran[0] == "Nothing was moved. " + G["S3_WORDS"] and not uploaded

def test_the_studio_page_does_not_go_to_s3(env):
    A, c, _t = env
    _on_s3_already(A)
    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES ('site_on', '1')")
    con.commit()
    con.close()
    from plugins import studio_page as SP
    page = html.unescape(c.get("/settings/studio-page", environ_base=E).get_data(as_text=True))
    assert SP.NO_S3_WORDS in page

    cfg, url, folder = SP.site_target(dict(S3, prefix="site/g"), "https://example.com/g/")
    assert cfg["prefix"] == "site" and url == "https://example.com/" and folder == "g"

def test_replacing_s3_with_a_web_host_makes_it_an_earlier_host_to_move_from(env, tmp_path):
    A, c, tested = env
    _on_s3_already(A)
    G = A.app.view_functions["build_gallery"].__globals__
    s3_fp = G["host_fingerprint"]()
    gid = "g-galToMove389AAAAAAAAAA"
    _gallery(A, gid, G["suggest_codeword"](), host_fp=s3_fp, state="up")
    web = tmp_path / "www" / "g"
    web.mkdir(parents=True)
    from vault import backends as VB
    (web / VB.LocalBackend.MARKER).write_text("")
    r = c.post("/setup/galleries?replace=gallery", data=dict(gallery_days="30", unopened_days="14", gallery_type="local",
                                                            gallery_path=str(web),
                                                            gallery_base_url="https://example.com/g/"), environ_base=E)
    assert r.status_code == 302 and _host().get("type") == "local"
    from vault import web as VW
    assert [h["bucket"] for h in G["earlier_host_cfgs"](VW.config())] == ["galleries"]
    assert not G["static_host"]()
    with A.app.test_request_context():
        texts = [d["text"] for fn in A.hooks.today for d in (fn() or [])]
    assert not any("no longer hosts galleries" in t for t in texts)
    assert any("1 gallery is still on your earlier web host" in t for t in texts)
    page = html.unescape(c.get("/galleries/move", environ_base=E).get_data(as_text=True))
    assert "Lane" in page and "Put 1 gallery on the new host" in page

