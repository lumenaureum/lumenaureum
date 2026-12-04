import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gallery_expiry import E, GID, env, go_live, days_ago
from test_gallery_sunset import stamp

def test_every_ask_carries_kind_summary_and_its_own_action_id(env):
    A = env[0]
    seen = []
    A.hooks.guards.setdefault("held_test", []).append(lambda proceed, **d: seen.append(d) or True)
    try:
        assert A.hooks.guard("held_test", lambda: None, sid=None)
        assert A.hooks.guard("held_test", lambda: None, sid=None)
    finally:
        A.hooks.guards.pop("held_test")
    assert seen[0]["action_id"] != seen[1]["action_id"] and len(seen[0]["action_id"]) >= 32
    assert seen[0]["n_files"] == 0 and seen[0]["kind"] == "" and seen[0]["summary"] == ""

def test_an_old_style_guard_still_works(env):
    A = env[0]
    held = []
    A.hooks.guards.setdefault("held_test", []).append(lambda proceed, **kw: held.append(proceed) or True)
    try:
        assert A.hooks.guard("held_test", lambda: None, sid=None, gallery_id="x", n_files=3)
    finally:
        A.hooks.guards.pop("held_test")
    assert len(held) == 1

def test_summaries_are_neutral_and_counted(env):
    from plugins.gallery import held_summary
    assert held_summary("upload", 1) == "Upload one gallery (1 encrypted photo) to the web host"
    assert held_summary("move", 412, n_galleries=3) == "Move 3 galleries (412 encrypted photos) to the new web host"
    assert "2 earlier web hosts" in held_summary("clear-old", 0, n_hosts=2)
    assert "1 gallery folder " in held_summary("strays", 0, n_folders=1)

def test_take_the_old_copies_down_asks_with_a_removal_card(env, tmp_path):
    A, c, G, host = env
    from vault import web as VW
    go_live(A, G, days_ago(1))
    stamp(A, G)
    new = tmp_path / "host2"
    new.mkdir()
    (new / ".vault-root").write_text("")
    cfg = VW.config()
    cfg["gallery_host_prev"], cfg["gallery_host"] = cfg["gallery_host"], {"type": "local", "path": str(new)}
    VW.write_config(cfg)
    con = A.connect()
    con.execute("UPDATE galleries SET host_fp=? WHERE session_id=1", (G.host_fingerprint(),))
    con.commit(); con.close()
    held = []

    def strict(proceed, n_files, *, kind, summary, action_id, sid, gallery_id, **kw):
        held.append(dict(kind=kind, summary=summary, n=n_files, action_id=action_id, gid=gallery_id))
        return True
    A.hooks.guards.setdefault("gallery_upload", []).append(strict)
    try:
        r = c.post("/galleries/clear-old", environ_base=E)
    finally:
        A.hooks.guards["gallery_upload"].pop()
    assert r.status_code == 302
    assert held and held[0]["kind"] == "remove-from-host" and held[0]["n"] == 0 and held[0]["gid"] is None
    assert "Remove the old gallery copies" in held[0]["summary"] and GID not in held[0]["summary"]
    assert (host / GID / "manifest.bin").exists()

