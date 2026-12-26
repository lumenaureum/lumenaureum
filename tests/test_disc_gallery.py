import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from test_download_gallery import E, env, row, session

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):

    freeze_clock(monkeypatch)

def _in_request(A, fn):
    with A.app.test_request_context():
        A.db()
        out = fn()
        A.g.db.commit()
        return out

def test_deliver_without_picks_leaves_nothing_about_picks(env):
    A, c, G, tmp, src, host = env
    sid = session(A, "family", delivery_method="link")
    _in_request(A, lambda: A.sync_workflow_tasks(sid))
    assert any(st[:2] == ("auto", "favorites") for v_ in _in_request(A, lambda: A.flow_for(sid)).values() for st in v_)
    c.post(f"/session/{sid}/gallery/no-picks", environ_base=E)
    flow = _in_request(A, lambda: A.flow_for(sid))
    assert not any(st[:2] in (("auto", "favorites"), ("do", "Send retouched photos")) for v_ in flow.values() for st in v_)

    con = A.connect()
    con.execute("UPDATE sessions SET stage='delivered', gallery_built=?, first_visit=?, sd_shipped=? WHERE id=?",
                (date.today().isoformat(),) * 3 + (sid,))
    con.commit()
    con.close()
    _in_request(A, lambda: A.sync_workflow_tasks(sid))
    _in_request(A, lambda: A.advance(sid))
    assert row(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0] == "closed"
    p = c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)
    assert "Record picks" not in p and "Picks sent" not in p

class NoValidConnectionsError(OSError):
    pass

def test_an_upload_that_cant_reach_the_host_says_so_plainly_and_is_tried_again(env, monkeypatch):
    A, c, G, tmp, src, host = env
    from test_download_gallery import build, join
    from vault import web as VW
    cfg = VW.config()
    cfg["gallery_host"]["host"] = "reyesframe.test"
    VW.write_config(cfg)
    sid = session(A, "realestate", delivery_method="link", title="88 Riverbend Ct")
    from vault import backends as VB
    real = VB.from_config

    def down(cfg_, *a, **kw):
        if cfg_.get("public"):
            raise NoValidConnectionsError(None, "Unable to connect to port 22 on 10.77.0.2")
        return real(cfg_, *a, **kw)
    monkeypatch.setattr(VB, "from_config", down)
    build(c, sid, src)
    join("gal-up", sid)
    if row(A, "SELECT upload_state FROM galleries WHERE session_id=?", (sid,))[0] != "error":
        c.post(f"/session/{sid}/gallery/upload", environ_base=E)
        join("gal-up", sid)
    state, err = row(A, "SELECT upload_state, upload_error FROM galleries WHERE session_id=?", (sid,))
    assert state == "error"
    assert err == ("Couldn't reach your web host (reyesframe.test), so the gallery isn't online yet. Is your internet "
                   "down? Press Upload again once it's back.")
    page = c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)
    assert "Errno" not in page and "Unable to connect" not in page and "Upload failed: Couldn" not in page
    today = c.get("/", environ_base=E).get_data(as_text=True)
    assert "Gallery for 88 Riverbend Ct isn&#39;t online" in today or "Gallery for 88 Riverbend Ct isn't online" in today
    assert "Upload again" in today

    monkeypatch.setattr(VB, "from_config", real)
    c.post("/gallery/sync", environ_base=E)
    join("gal-up", sid)
    assert row(A, "SELECT upload_state FROM galleries WHERE session_id=?", (sid,))[0] == "up"
    today = c.get("/", environ_base=E).get_data(as_text=True)
    assert "88 Riverbend Ct isn" not in today

def test_upload_before_payment_is_not_tried_again_as_a_plain_upload(env, monkeypatch):

    A, c, G, tmp, src, host = env
    from test_download_gallery import build, join
    from vault import backends as VB
    real = VB.from_config

    def down(cfg_, *a, **kw):
        if cfg_.get("public"):
            raise NoValidConnectionsError(None, "Unable to connect to port 22 on 10.77.0.2")
        return real(cfg_, *a, **kw)
    monkeypatch.setattr(VB, "from_config", down)
    sid = session(A, "family", delivery_method="link", title="88 Riverbend Ct")
    con = A.connect()
    con.execute("INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Session', 300, 'custom')", (sid,))
    con.commit()
    con.close()
    build(c, sid, src)
    join("gal-up", sid)
    c.post(f"/session/{sid}/gallery/upload", data={"early": "1"}, environ_base=E)
    join("gal-up", sid)
    said = row(A, "SELECT upload_state, upload_error FROM galleries WHERE session_id=?", (sid,))
    assert said[0] == "error" and said[1].startswith("Couldn't reach your web host")
    with A.app.test_request_context():
        A.db()
        assert A.release_blocked(sid) == 300
    monkeypatch.setattr(VB, "from_config", real)
    c.post("/gallery/sync", environ_base=E)
    join("gal-up", sid)
    assert row(A, "SELECT upload_state, upload_error FROM galleries WHERE session_id=?", (sid,)) == said
    assert "88 Riverbend Ct isn" in c.get("/", environ_base=E).get_data(as_text=True)
    c.post(f"/session/{sid}/gallery/upload", data={"early": "1"}, environ_base=E)
    join("gal-up", sid)
    assert row(A, "SELECT upload_state FROM galleries WHERE session_id=?", (sid,))[0] == "up"

def test_other_upload_failures_are_not_called_unreachable():
    from plugins import gallery as G
    assert G.unreached(NoValidConnectionsError(None, "Unable to connect to port 22 on 10.77.0.2"))
    assert G.unreached(ConnectionRefusedError(111, "Connection refused"))
    assert not G.unreached(PermissionError(13, "Permission denied"))
    assert not G.unreached(RuntimeError("Disk quota exceeded"))

def _link_alone(A, key, on=True):
    with A.app.test_request_context():
        A.db()
        types = [dict(t_) for t_ in A.C.TYPES]
        for t_ in types:
            if t_["key"] == key:
                if on:
                    t_["link_alone"] = True
                else:
                    t_.pop("link_alone", None)
        A._save_rules(TYPES=types)
        A.db().commit()

def test_link_alone_is_off_for_every_type_by_default(env):
    A, c, G, tmp, src, host = env
    assert not any(A.C.link_alone(t_["key"]) for t_ in A.C.TYPES)
    assert not any("link_alone" in p_ for p_ in A.C.PRESETS.values())
    page = c.get("/settings/type/realestate?all=1", environ_base=E).get_data(as_text=True)
    box = page.split('id="link-alone"', 1)[1].split("</label>", 1)[0]
    assert 'name="link_alone" value="1" style' in box and "checked" not in box
    assert "Open with the link alone (anyone with the link can see it)" in box
    assert "anyone the link reaches" in page

def test_a_type_set_to_open_with_the_link_alone_builds_without_a_passphrase(env):
    A, c, G, tmp, src, host = env
    from test_download_gallery import build
    _link_alone(A, "realestate")
    assert A.C.link_alone("realestate") and not A.C.link_alone("family")
    sid = session(A, "realestate", delivery_method="link", gallery_codeword="")
    build(c, sid, src)
    word, = row(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))
    off, = row(A, "SELECT cw_off FROM galleries WHERE session_id=?", (sid,))
    assert word == "" and off == 1
    assert row(A, "SELECT 1 FROM audit WHERE session_id=? AND action LIKE 'The gallery opens with the link alone%'", (sid,))
    with A.app.test_request_context():
        link = A.app.config["gallery_link"](sid)
    assert "&c=1" not in link

    other = session(A, "family", delivery_method="link")
    build(c, other, src)
    w2, = row(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (other,))
    assert G.codeword_made(w2)

def test_the_type_page_saves_the_box_and_off_again(env):
    A, c, G, tmp, src, host = env
    c.post("/settings/type/realestate", data={"link_alone_shown": "1", "link_alone": "1"}, environ_base=E)
    assert A.C.link_alone("realestate")
    c.post("/settings/type/realestate", data={"link_alone_shown": "1"}, environ_base=E)
    assert not A.C.link_alone("realestate")

