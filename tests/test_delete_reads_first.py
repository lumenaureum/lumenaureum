import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one

def test_a_plugin_can_keep_a_session_that_is_being_deleted(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    import jobs
    sid = new_session(A, "family", "inquiry", shoot_date=day(14))
    asked, why = [], ["It was just signed, so nothing was deleted."]
    A.hooks.sessions_deleting.append(lambda sids: (asked.append(sids), why[0])[1])
    c.post(f"/session/{sid}/delete", environ_base=E)
    assert asked == [[sid]] and one(A, "SELECT 1 FROM sessions WHERE id=?", (sid,))
    assert jobs.JOBS[f"session-delete:{sid}"]["message"] == why[0]
    why[0] = None
    c.post(f"/session/{sid}/delete", environ_base=E)
    assert not one(A, "SELECT 1 FROM sessions WHERE id=?", (sid,))

def test_a_plugin_can_tell_an_earlier_web_host(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    from vault import web as VW
    links = A.PluginLinks("x")
    with A.app.app_context():
        was = links.place()
        assert was == links.place() and was["id"] and was["name"]
        (tmp_path / "host2").mkdir()
        (tmp_path / "host2" / ".vault-root").write_text("")
        cfg = VW.config()
        cfg["gallery_host"] = {"type": "local", "path": str(tmp_path / "host2")}
        VW.write_config(cfg)
        assert links.place()["id"] != was["id"]

def test_a_plugin_can_tell_that_nothing_is_saved_yet(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    ctx = A.PluginContext("x")
    with A.app.test_request_context("/", method="POST"):
        assert ctx.saving() is False
        A.g.tx = True
        assert ctx.saving() is True
        A.g.pop("tx")

def test_a_plugin_reaches_an_earlier_web_host_while_the_app_has_its_settings(tmp_path, monkeypatch):

    A, c = make_studio(tmp_path, monkeypatch)
    from vault import web as VW
    import pytest
    links = A.PluginLinks("x")
    link = "s-" + "A" * 23
    with A.app.test_request_context("/"):
        was = links.place()["id"]
        old = tmp_path / "host" / link
        old.mkdir()
        (old / "a.txt").write_text("here")
        (tmp_path / "host2").mkdir()
        (tmp_path / "host2" / ".vault-root").write_text("")
        cfg = VW.config()
        A.app.config["gallery_module"].setup_host(cfg, {"type": "local", "path": str(tmp_path / "host2")})
        VW.write_config(cfg)
        assert links.host().list(link + "/") == [] and links.host(was).get(link + "/a.txt") == b"here"
        cfg.pop("gallery_hosts_prev")
        VW.write_config(cfg)
        with pytest.raises(LookupError):
            links.host(was)

def test_what_a_plugin_says_around_a_delete_and_a_new_web_host_is_shown(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    import jobs
    sid = new_session(A, "family", "inquiry", shoot_date=day(14))
    con = A.connect()
    did = con.execute("INSERT INTO documents (session_id, kind) VALUES (?, 'agreement')", (sid,)).lastrowid
    con.commit()
    con.close()
    A.hooks.document_online.append(lambda dids: dict(n=int(did in dids)))
    A.hooks.sessions_deleted.append(lambda sids: f"Its link is down, {sids}.")
    A.hooks.host_changing.append(lambda: "2 documents are out.")
    A.hooks.client_checks.append(lambda sids: dict(read=True, more=["One is on the earlier host."]))
    assert "it stops working" in c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    c.post("/client/1/check", environ_base=E)
    assert jobs.JOBS["client-check:1"]["message"].endswith("One is on the earlier host.")
    assert "2 documents are out." in c.get("/setup/galleries?replace=gallery", environ_base=E).get_data(as_text=True)
    assert "2 documents are out." not in c.get("/setup/galleries", environ_base=E).get_data(as_text=True)
    c.post(f"/session/{sid}/delete", environ_base=E)
    assert jobs.JOBS[f"session-delete:{sid}"]["message"].endswith(f"Its link is down, [{sid}].")

