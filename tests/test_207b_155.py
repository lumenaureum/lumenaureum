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
SAYS = "This web host can't check passphrases."

def _app(tmp_path, monkeypatch, setup_done=True):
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
    monkeypatch.setattr(hostcheck, "capabilities", lambda *a, **kw: dict(kind="none", features=[], at="now"))
    c = signed_in_client(A, setup_done=setup_done)
    return A, c, tested

@pytest.fixture
def env(tmp_path, monkeypatch):
    return _app(tmp_path, monkeypatch)

def _s3_form(**kw):
    f = dict(gallery_days="30", unopened_days="14", gallery_base_url="https://example.com/g/", gallery_type="s3",
             gallery_bucket="galleries", gallery_access_key="AK", gallery_secret_key="SK",
             gallery_endpoint="https://s3.example.com")
    f.update(kw)
    return f

def _host():
    from vault import web as VW
    return VW.config().get("gallery_host") or {}

def _history(A):
    con = A.connect()
    try:
        return [r[0] for r in con.execute("SELECT action FROM audit ORDER BY id")]
    finally:
        con.close()

def test_s3_saves_like_any_host_and_nothing_is_asked_or_switched(env):
    A, c, tested = env
    page = html.unescape(c.get("/setup/galleries", environ_base=E).get_data(as_text=True))
    block = page.split('<div class="be" data-be="gallery_s3"><div class="hint">A static website', 1)[1].split(
        'data-be="gallery_any"', 1)[0]
    assert SAYS not in block and "s3_codewords_off" not in block and "Turn passphrases off" not in block
    assert "Galleries here still ask for their passphrase" in block
    r = c.post("/setup/galleries", data=_s3_form(), environ_base=E)
    assert r.status_code == 302 and _host().get("type") == "s3" and tested
    assert not any("passphrases off" in h for h in _history(A))

def _on_s3_already(A):
    from vault import web as VW
    VW.write_config(dict(VW.config(), gallery_host=dict(S3)))
    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES ('gallery_base_url', 'https://example.com/g/') "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
    con.commit()
    con.close()

def test_a_studio_on_s3_is_not_told_its_host_cant_check_passphrases(env):
    A, c, _t = env
    _on_s3_already(A)
    page = html.unescape(c.get("/setup/galleries", environ_base=E).get_data(as_text=True))
    assert 'id="no-cw-check"' not in page and SAYS not in page
    with A.app.test_request_context():
        assert not any(SAYS in a["text"] for a in A.system_alerts())
    assert c.post("/setup/galleries/codewords-off", environ_base=E).status_code in (404, 405)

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

def test_a_made_passphrase_goes_up_on_s3_and_a_typed_one_goes_nowhere(env, monkeypatch):
    A, c, _t = env
    _on_s3_already(A)
    G = A.app.view_functions["build_gallery"].__globals__
    gid = "g-galStatic207bAAAAAAAAA"
    _gallery(A, gid, G["suggest_codeword"]())
    assert G["word_problem"](gid) == ""
    con = A.connect()
    con.execute("UPDATE sessions SET gallery_codeword='maple lantern heron' WHERE id=1")
    con.commit()
    con.close()
    opened = []
    monkeypatch.setitem(G, "gallery_host", lambda *a: opened.append(1))
    with pytest.raises(RuntimeError) as e:
        G["upload_gallery"](gid)
    assert str(e.value) == G["NO_WORD"] and not opened

def test_move_galleries_puts_a_made_passphrase_gallery_on_s3(env, monkeypatch):
    A, c, _t = env
    _on_s3_already(A)
    G = A.app.view_functions["build_gallery"].__globals__
    gid = "g-galMoved207bAAAAAAAAAA"
    _gallery(A, gid, G["suggest_codeword"](), host_fp="an-earlier-php-host", state="up")
    out = G["OUT_ROOT"] / gid
    out.mkdir(parents=True, exist_ok=True)
    (out / "manifest.bin").write_bytes(b"x")
    uploaded = []
    monkeypatch.setitem(G, "upload_gallery", lambda *a, **kw: uploaded.append(a))
    class _Host:
        def __getattr__(self, name):
            return lambda *a, **kw: None
    monkeypatch.setitem(G, "gallery_host", lambda *a: _Host())
    import jobs
    ran = []

    def _start(app_, key, label, fn, **kw):
        job = {}
        with app_.test_request_context():
            ran.append(fn(job))
    monkeypatch.setattr(jobs, "start", _start)
    c.post("/galleries/move", environ_base=E)
    assert ran and uploaded and ran[0].startswith("Moved 1 gallery")
    assert "Left on the earlier host" not in ran[0]

