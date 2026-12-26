import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, sql

@pytest.fixture(params=["ctx.x", "ctx.connect"])
def writer(request, tmp_path, monkeypatch):

    A, c = make_studio(tmp_path, monkeypatch)
    ran = []

    def hook(name, answer=None):
        def fn(*a, **kw):
            put = "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (f"hook_{name}", str(len(ran)))
            if request.param == "ctx.x":
                A.x(*put)
            else:
                con = A.connect()
                try:
                    con.execute(*put)
                    con.commit()
                finally:
                    con.close()
            ran.append(name)
            return answer
        fn.__name__ = name
        return fn
    return A, c, hook, ran

def kept(A, name):
    return one(A, "SELECT 1 FROM settings WHERE key=?", (f"hook_{name}",)) is not None

def save_host(c, tmp_path, folder):
    (tmp_path / folder).mkdir(exist_ok=True)
    return c.post("/setup/galleries?replace=gallery", environ_base=E, data=dict(
        gallery_type="local", gallery_path=str(tmp_path / folder), gallery_init="1", gallery_base_url="https://gallery.test/g/",
        gallery_days="30", unopened_days="365"))

def test_saving_a_web_host_with_a_plugin_that_checks_it(writer, tmp_path, monkeypatch):
    A, c, hook, ran = writer
    monkeypatch.setitem(A.HOST_CHECKS, "checker", hook("host_check", dict(ok=True, text="Works here.")))
    held, real = [], A.run_host_checks

    def checks(*a, **kw):
        real(*a, **kw)
        held.append(bool(A.g.get("tx") and A.g.get("write_lock")))
    monkeypatch.setitem(A.app.config, "plugin_host_checks", checks)
    monkeypatch.setattr(A, "plugin_on", lambda n: n == "checker")
    r = save_host(c, tmp_path, "host2")
    assert r.status_code == 302, r.get_data(as_text=True)[-1500:]
    assert ran and kept(A, "host_check") and held == [True]
    assert json.loads(one(A, "SELECT value FROM settings WHERE key='plugin_host_check_checker'")[0])["text"] == "Works here."
    from vault import web as VW
    assert VW.config()["gallery_host"]["path"].endswith("host2")
    assert one(A, "SELECT 1 FROM audit WHERE route='/setup/galleries'")
    assert c.post("/setup/host-check", environ_base=E).status_code == 302 and ran.count("host_check") == 2

def test_every_hook_inside_a_document_or_session_save(writer, monkeypatch):
    A, c, hook, ran = writer
    for name in ("document_removing", "signed_by_hand", "document_checks", "sessions_deleting", "client_checks", "host_changing", "sessions_deleted"):
        if hasattr(A.hooks, name):
            answer = {} if name.endswith("checks") else None
            getattr(A.hooks, name).append(hook(name, answer))
    sid = new_session(A, "family", "booked", shoot_date=day(14))
    did = sql(A, "INSERT INTO documents (session_id, kind, signer) VALUES (?, 'agreement', 'Dana Hollis')", (sid,)).lastrowid
    c.post("/documents/new", data=dict(kind="custom", sid=str(sid)), environ_base=E)
    own = one(A, "SELECT id FROM documents WHERE kind='custom'")
    assert own, "a document of the studio's own"
    assert c.post(f"/documents/{own[0]}/check", environ_base=E).status_code == 302
    assert c.post(f"/documents/{own[0]}/delete", environ_base=E).status_code == 302
    assert c.post(f"/session/{sid}/quick", data={"act": "sign", "kind": "agreement", "did": str(did)}, environ_base=E).status_code < 500
    assert one(A, "SELECT status FROM documents WHERE id=?", (did,))[0] == "signed"
    other = new_session(A, "family", "inquiry", shoot_date=day(20))
    c.post(f"/session/{other}/delete", environ_base=E)
    assert not one(A, "SELECT 1 FROM sessions WHERE id=?", (other,))
    c.post("/client/1/check", environ_base=E)
    c.get("/setup/galleries?replace=gallery", environ_base=E)
    for name in ("document_checks", "document_removing", "signed_by_hand", "sessions_deleting", "client_checks"):
        assert name in ran and kept(A, name), (name, ran)

