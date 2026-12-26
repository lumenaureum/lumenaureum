import base64
import html
import json
import os
import re
import subprocess
import sys
import threading
import time
from urllib.parse import unquote

import pytest
from latens_arca import linkfiles, passphrase

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client
from helpers_tools import need_tool
from test_gallery_lifecycle_e2e import E, site

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HARNESS = os.path.join(ROOT, "tests", "viewer_harness.js")

def _plugin(A):
    return A.app.view_functions["build_gallery"].__globals__

def test_a_passphrase_is_five_words_from_the_list_and_only_those_count():
    from plugins import gallery as G
    seen = set()
    for _ in range(20):
        w = G.suggest_codeword()
        assert len(w.split(" ")) == 5 and all(p_ in G.CODEWORD_SET for p_ in w.split(" ")) and G.codeword_made(w)
        seen.add(w)
    assert len(seen) == 20
    made = G.suggest_codeword()
    assert G.codeword_made("  " + made.upper().replace(" ", "   ") + " ")
    assert not G.codeword_made("")
    assert not G.codeword_made("heron maple tide")
    assert not G.codeword_made("spruce otter raven lantern")
    assert not G.codeword_made(made + " " + made.split()[0])
    assert not G.codeword_made(" ".join(made.split()[:4]) + " zzzqx")
    assert len(passphrase.WORDS) == 1054 and G.CODEWORD_PICKS == 5 and linkfiles.ROUNDS == 600_000

@pytest.fixture
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_PHOTOS_ROOT", str(tmp_path / "photos"))
    monkeypatch.setenv("CRM_GALLERY_ROOT", str(tmp_path / "galleries"))
    monkeypatch.setenv("CRM_PHOTO_FOLDERS", "1")
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    c.post("/setup/shoot", data={"preset_families": "1"}, environ_base=E)
    return A, c, tmp_path

def _one(A, sql, args=()):
    con = A.connect()
    try:
        return con.execute(sql, args).fetchone()
    finally:
        con.close()

def _run(A, sql, args=()):
    con = A.connect()
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()

def test_a_new_session_has_one_and_new_passphrase_makes_another_until_it_is_online(app_env):
    A, c, tmp = app_env
    from plugins import gallery as G
    _run(A, "INSERT INTO households (id, name) VALUES (1, 'Lane')")
    c.post("/inquiry", data={"household_id": "1", "type": "family", "gallery_codeword": "heron maple tide"}, environ_base=E)
    sid, word = _one(A, "SELECT id, gallery_codeword FROM sessions WHERE household_id=1")
    assert G.codeword_made(word) and word != "heron maple tide"
    seen = {word}
    for _ in range(3):
        r = c.post(f"/session/{sid}/codeword", data={"gallery_codeword": "my own words", "back": f"/c/1?s={sid}"},
                   environ_base=E)
        assert r.status_code == 302
        w = _one(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0]
        assert G.codeword_made(w) and w not in seen
        seen.add(w)
    _run(A, "UPDATE sessions SET stage='shot' WHERE id=?", (sid,))
    page = c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)
    assert "Passphrase: " + w in page and ">New passphrase<" in page
    assert 'name="gallery_codeword"' not in page and "Make one for me" not in page

    _run(A, "INSERT INTO galleries (session_id, key, ekey, built_at, upload_state, uploaded_at, cw_fixed) "
            "VALUES (?, 'k', 'e', '2026-11-30', 'up', '2026-11-30', 'word')", (sid,))
    c.post(f"/session/{sid}/codeword", data={"back": f"/c/1?s={sid}"}, environ_base=E)
    assert _one(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0] == w

def test_nothing_anywhere_takes_a_typed_passphrase_or_turns_them_off(app_env):
    A, c, tmp = app_env
    _run(A, "INSERT INTO households (id, name) VALUES (1, 'Lane')")
    assert 'name="gallery_codeword"' not in c.get("/inquiry?hid=1&type=family", environ_base=E).get_data(as_text=True)
    type_page = c.get("/settings/type/family", environ_base=E).get_data(as_text=True)
    assert 'name="gallery_codeword"' not in type_page and "Ask for a gallery passphrase" not in type_page
    c.post("/inquiry", data={"household_id": "1", "type": "family"}, environ_base=E)
    sid, word = _one(A, "SELECT id, gallery_codeword FROM sessions WHERE household_id=1")
    _run(A, "UPDATE sessions SET stage='shot' WHERE id=?", (sid,))
    edit = c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    assert 'name="gallery_codeword"' not in edit and 'name="cw_make"' not in edit and word in edit
    c.post(f"/session/{sid}/delivery", data={"gallery_codeword": "blue", "cw_ok": "1"}, environ_base=E)
    assert _one(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0] == word
    assert c.post("/setup/galleries/codewords-off", environ_base=E).status_code in (404, 405)
    import walkthrough as W
    t_ = next(t for t in A.C.TYPES if t["key"] == "family")
    assert "codeword" not in [s_["id"] for s_ in W.steps_for(json.loads(json.dumps(t_)))]

def test_a_build_makes_one_when_the_session_has_none_or_a_typed_one(app_env):
    A, c, tmp = app_env
    from PIL import Image
    from plugins import gallery as G
    folder = tmp / "photos" / "export" / "lane"
    folder.mkdir(parents=True)
    for i in range(2):
        Image.new("RGB", (64, 48), ("red", "blue")[i]).save(folder / f"img{i}.jpg", "JPEG")
    _run(A, "INSERT INTO households (id, name) VALUES (1, 'Lane')")
    _run(A, "INSERT INTO sessions (id, household_id, type, stage, shoot_date, gallery_id, gallery_codeword) "
            "VALUES (1, 1, 'family', 'shot', '2026-10-01', 'g-passBuildAAAAAAAAAAAAAA', 'heron maple tide')")
    c.post("/session/1/gallery/build", data={"source_dir": str(folder) + "/"}, environ_base=E)
    for t in [t for t in threading.enumerate() if t.name == "gallery-1"]:
        t.join(timeout=30)
    word = _one(A, "SELECT gallery_codeword FROM sessions WHERE id=1")[0]
    key, ekey = _one(A, "SELECT key, ekey FROM galleries WHERE session_id=1")
    assert G.codeword_made(word) and ekey == G.codeword_key(key, "g-passBuildAAAAAAAAAAAAAA", word) != key
    with A.app.app_context():
        assert A.app.config["gallery_link"](1).endswith("&c=1")

def test_a_passphrase_gallery_on_s3_opens_in_the_gallery_page(app_env, monkeypatch):
    A, c, tmp = app_env
    node = need_tool("node")
    from fake_s3 import ACCESS, SECRET, FakeS3
    from PIL import Image
    from vault import web as VW
    f = FakeS3(buckets=("gal",))
    try:
        VW.write_config(dict(VW.config(), gallery_host=dict(type="s3", bucket="gal", access_key=ACCESS, secret_key=SECRET,
                                                            endpoint=f.endpoint, region="us-east-1")))
        G = _plugin(A)
        assert G["static_host"]() and G["host_check_now"]() == {}
        folder = tmp / "photos" / "export" / "lane"
        folder.mkdir(parents=True)
        for i in range(2):
            Image.effect_noise((64, 48), 40 + i).convert("RGB").save(folder / f"img{i}.jpg", "JPEG")
        _run(A, "INSERT INTO households (id, name) VALUES (1, 'Lane')")
        _run(A, "INSERT INTO sessions (id, household_id, type, stage, shoot_date, title) "
                "VALUES (1, 1, 'family', 'shot', '2026-10-01', 'Lane by the river')")
        c.post("/session/1/gallery/build", data={"source_dir": str(folder) + "/"}, environ_base=E)
        for t in [t for t in threading.enumerate() if t.name == "gallery-1"]:
            t.join(timeout=30)
        s3_only = G["static_host"]
        G["static_host"] = lambda: False
        try:
            c.post("/session/1/gallery/upload", data={"early": "1"}, environ_base=E)
            for t in [t for t in threading.enumerate() if t.name.startswith("gal-up-1")]:
                t.join(timeout=30)
        finally:
            G["static_host"] = s3_only
        assert G["static_host"]()
        st, err, fixed = _one(A, "SELECT upload_state, upload_error, cw_fixed FROM galleries WHERE session_id=1")
        assert (st, fixed) == ("up", "word"), err
        gid, word = _one(A, "SELECT gallery_id, gallery_codeword FROM sessions WHERE id=1")
        with A.app.app_context():
            link = A.app.config["gallery_link"](1)
        assert link.endswith("&c=1")
        files = {k_.split("/", 1)[1]: base64.b64encode(v_[0]).decode() for k_, v_ in f.objects["gal"].items()
                 if k_.startswith(gid + "/")}
        assert "index.html" in files and "manifest.bin" not in files
        hash_ = link.split("#", 1)[1]
        cfg = dict(gid=gid, files=files, runs=[
            dict(name="link_and_word", hash="#" + hash_, words=[word]),
            dict(name="wrong_then_right", hash="#" + hash_, words=["heron maple tide", word.upper()]),
            dict(name="no_flag", hash="#" + hash_.replace("&c=1", ""), words=[word]),
            dict(name="link_only", hash="#" + hash_.replace("&c=1", ""), words=[])])
        page = tmp / "page.html"
        page.write_bytes(base64.b64decode(files["index.html"]))
        cf = tmp / "runs.json"
        cf.write_text(json.dumps(cfg))
        out = json.loads(subprocess.run([node, HARNESS, str(page), str(cf)], capture_output=True, text=True,
                                        timeout=180, check=True).stdout)
    finally:
        f.close()
    assert out["link_and_word"]["title"] == "Lane by the river"
    assert "protected by a passphrase" in out["link_and_word"]["seen"][0]["say"]
    wrong = out["wrong_then_right"]["seen"][1]
    assert wrong["err"].startswith("That passphrase doesn't open this gallery") and out["wrong_then_right"]["title"] == "Lane by the river"

    assert out["no_flag"]["title"] == "Lane by the river" and any("protected by a passphrase" in s_["say"] for s_ in out["no_flag"]["seen"])

    assert out["link_only"]["title"] == "" and "protected by a passphrase" in out["link_only"]["seen"][-1]["say"]

def test_setup_offers_no_way_to_turn_passphrases_off_on_s3(app_env):
    A, c, tmp = app_env
    page = c.get("/setup/galleries", environ_base=E).get_data(as_text=True)
    assert "Turn passphrases off" not in page and "s3_codewords_off" not in page
    assert 'data-be="gallery_s3"' not in page
    import hostcheck
    assert dict((k, lb) for k, lb in hostcheck.FEATURES)["codeword"] == "Limits guesses at a gallery passphrase"
    assert "codeword" in hostcheck.GATED and not hasattr(hostcheck, "gate_fails")

def test_the_update_flags_galleries_online_without_a_passphrase_made_here(app_env):
    A, c, tmp = app_env
    from plugins import gallery as G
    made = G.suggest_codeword()
    rows = [(1, "", "up"), (2, "heron maple tide", "up"), (3, made, "up"), (4, "spruce otter raven", "built"),
            (5, "amber harbor willow", "removed"), (6, "", "awaiting")]
    for sid, word, st in rows:
        _run(A, "INSERT INTO households (id, name) VALUES (?, ?)", (sid, f"H{sid}"))
        _run(A, "INSERT INTO sessions (id, household_id, type, stage, gallery_id, gallery_codeword) VALUES (?, ?, 'family', 'shot', ?, ?)",
             (sid, sid, f"g-flag{sid}AAAAAAAAAAAAAAAAAAA", word))
        _run(A, "INSERT INTO galleries (session_id, key, ekey, built_at, upload_state, uploaded_at, removed_at) VALUES (?, 'k', '', '2026-11-01', ?, ?, ?)",
             (sid, st, "2026-11-02" if st != "built" else None, "2026-11-20" if st == "removed" else None))
    con = A.connect()
    try:
        A._schema_11_passphrases(con)
        A._schema_11_passphrases(con)
    finally:
        con.close()
    flags = dict(A.connect().execute("SELECT session_id, cw_redo FROM galleries").fetchall())
    assert flags == {1: 1, 2: 1, 3: 0, 4: 0, 5: 0, 6: 1}

    assert [r[0] for r in A.connect().execute("SELECT upload_state FROM galleries ORDER BY session_id")] == \
        ["up", "up", "up", "built", "removed", "awaiting"]

    _run(A, "UPDATE galleries SET cw_redo=0")
    con = A.connect()
    try:
        A.MIGRATIONS[11](con)
        con.commit()
    finally:
        con.close()
    assert dict(A.connect().execute("SELECT session_id, cw_redo FROM galleries").fetchall()) == flags

def _flag(site, sid, word="heron maple tide"):

    site.q("UPDATE sessions SET gallery_codeword=? WHERE id=?", (word, sid))
    con = site.A.connect()
    try:
        from plugins.gallery import flag_new_words
        flag_new_words(con)
        con.commit()
    finally:
        con.close()
    assert site.q("SELECT cw_redo FROM galleries WHERE session_id=?", (sid,))[0][0] == 1

def _page(site, url):
    return html.unescape(site.c.get(url, environ_base=E).get_data(as_text=True))

def test_a_flagged_gallery_stays_online_and_today_asks_with_no_deadline(site):
    sid = site.gallery("Lane")
    gid = site.gid(sid)
    before = sorted(p.name for p in (site.host / gid).iterdir())
    _flag(site, sid)
    today = _page(site, "/")
    assert "Give Lane's gallery a new passphrase" in today
    assert "deadline" not in today.lower().split("give lane's gallery a new passphrase")[1][:400]
    site.sync()
    assert tuple(site.q("SELECT upload_state, removed_at, cw_redo FROM galleries WHERE session_id=?", (sid,))[0]) == ("up", None, 1)
    assert sorted(p.name for p in (site.host / gid).iterdir()) == before
    block = _page(site, f"/c/{site.q('SELECT household_id FROM sessions WHERE id=?', (sid,))[0][0]}?s={sid}")
    assert "went online without a passphrase the app made" in block and "Give it a new passphrase" in block
    assert "Extend to" not in block

def test_a_flagged_gallery_is_not_updated_extended_or_moved(site):
    sid = site.gallery("Lane")
    gid = site.gid(sid)
    _flag(site, sid)
    G = site.A.app.config["gallery_take_down"].__globals__
    files = sorted(p.name for p in (site.host / gid).iterdir())

    site.c.post(f"/session/{sid}/gallery/build", data={"source_dir": site.q("SELECT source_dir FROM galleries WHERE session_id=?", (sid,))[0][0]},
                environ_base=E)
    assert site.c.get(f"/session/{sid}/gallery/status", environ_base=E).get_json()["error"] == G["REDO_WORDS"]
    with pytest.raises(RuntimeError, match="needs a new passphrase"):
        G["upload_gallery"](gid)
    (site.tmp / "galleries" / gid / ".online").unlink()
    site.c.post(f"/session/{sid}/gallery/upload", environ_base=E)
    assert site.q("SELECT upload_error FROM galleries WHERE session_id=?", (sid,))[0][0] == G["REDO_WORDS"]
    assert sorted(p.name for p in (site.host / gid).iterdir()) == files

    site.c.post(f"/session/{sid}/quick", data={"act": "extend"}, environ_base=E)
    site.c.post(f"/session/{sid}/delivery", data={"extension_used": "1"}, environ_base=E)
    site.c.post(f"/session/{sid}/gallery/closing-day", data={"day": "2027-01-15"}, environ_base=E)
    assert tuple(site.q("SELECT s.extension_used, g.close_on FROM sessions s JOIN galleries g ON g.session_id=s.id WHERE s.id=?",
                        (sid,))[0]) == (0, None)

    new = site.tmp / "host2"
    new.mkdir()
    (new / ".vault-root").write_text("")
    cfg = site.VW.config()
    from plugins.gallery import setup_host
    setup_host(cfg, {"type": "local", "path": str(new)})
    site.VW.write_config(cfg)
    site.c.post("/galleries/move", environ_base=E)
    for t in [t for t in threading.enumerate() if "move" in t.name]:
        t.join(timeout=60)
    time.sleep(0.5)
    assert not (new / gid).exists()
    hist = " ".join(r[0] for r in site.q("SELECT action FROM audit"))
    assert "Left on the earlier host until each has a new passphrase: Lane" in hist

def test_one_click_gives_it_a_new_passphrase_and_drafts_the_message(site):
    sid = site.gallery("Lane")
    gid = site.gid(sid)
    hid = site.q("SELECT household_id FROM sessions WHERE id=?", (sid,))[0][0]
    site.q("INSERT INTO people (household_id, name, email, role) VALUES (?, 'Ava Lane', 'ava@example.com', 'parent')", (hid,))
    _flag(site, sid)
    link_before = site.link(sid)
    old_ekey = site.q("SELECT ekey FROM galleries WHERE session_id=?", (sid,))[0][0]
    page = _page(site, f"/session/{sid}/gallery/new-passphrase")
    word = re.search(r'name="word" value="([a-z ]+)"', page).group(1)
    assert word in page and ">New passphrase<" in page and "Use this passphrase" in page
    again = re.search(r'name="word" value="([a-z ]+)"', _page(site, f"/session/{sid}/gallery/new-passphrase")).group(1)
    assert again != word

    site.c.post(f"/session/{sid}/gallery/new-passphrase", data={"word": "heron maple tide"}, environ_base=E)
    assert site.q("SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0][0] == "heron maple tide"
    site.c.post(f"/session/{sid}/gallery/new-passphrase", data={"word": word}, environ_base=E)
    for t in [t for t in threading.enumerate() if t.name == f"gallery-{sid}"]:
        t.join(timeout=60)
    time.sleep(0.3)
    redo, tell, fixed, ekey, st = site.q("SELECT cw_redo, cw_tell, cw_fixed, ekey, upload_state FROM galleries WHERE session_id=?",
                                         (sid,))[0]
    assert (redo, tell, fixed, st) == (0, 1, "word", "up") and ekey != old_ekey
    assert site.q("SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0][0] == word
    link_after = site.link(sid)
    assert link_after.split("&")[0] == link_before.split("&")[0]
    from plugins import gallery as Gm
    assert ekey == Gm.codeword_key(link_after.split("#k=")[1].split("&")[0], gid, word)
    from helpers import host_has, remember_key
    remember_key(gid, ekey)
    assert host_has(site.host / gid, "manifest.bin")
    remember_key(gid, old_ekey)
    assert not host_has(site.host / gid, "manifest.bin")
    assert "Give Lane's gallery a new passphrase" not in _page(site, "/")
    block = _page(site, f"/c/{hid}?s={sid}")
    assert "The gallery has a new passphrase: tell the client" in block and "Tell the client" in block
    tell = _page(site, f"/session/{sid}/gallery/tell-passphrase")
    assert word in tell
    for way in ("Email it", "Text it", "Copy the message", "Print a passphrase card", "I told them by phone or in person",
                "I told them another way"):
        assert way in tell, way
    assert "checked" not in tell.split('id="tell-word"')[1]
    drafts = [unquote(m_) for m_ in re.findall(r'(mailto:[^"]+)', tell)]
    assert not drafts
    r = site.c.post(f"/session/{sid}/gallery/passphrase-sent", data={"how": "email", "mail": "1"}, environ_base=E)
    draft = unquote(r.headers["Location"])
    assert draft.startswith("mailto:ava@example.com?") and word in draft and gid not in draft and "#k=" not in draft
    hist = " ".join(r[0] for r in site.q("SELECT action FROM audit WHERE session_id=?", (sid,)))
    assert word not in hist and "Gave the gallery a new passphrase" in hist
    assert "Told the client the gallery's passphrase by email" in hist
    assert site.q("SELECT cw_tell FROM galleries WHERE session_id=?", (sid,))[0][0] == 0
    assert "tell the client" not in _page(site, f"/c/{hid}?s={sid}")

    site.c.post(f"/session/{sid}/quick", data={"act": "extend"}, environ_base=E)
    assert site.q("SELECT extension_used FROM sessions WHERE id=?", (sid,))[0][0] == 1

def _tell_env(site, phone="555-201-0100", emailed=False):
    sid = site.gallery("Lane")
    hid = site.q("SELECT household_id FROM sessions WHERE id=?", (sid,))[0][0]
    site.q("INSERT INTO people (household_id, name, email, phone, role) VALUES (?, 'Ava Lane', 'ava@example.com', ?, 'parent')",
           (hid, phone))
    site.q("UPDATE galleries SET cw_tell=1 WHERE session_id=?", (sid,))
    if emailed:
        site.q("INSERT INTO audit (at, session_id, action, who) VALUES ('2026-11-20 10:00', ?, 'Got the photos to the client: the gallery link by email instead', 'Owner')",
               (sid,))
    return sid, site.q("SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0][0]

@pytest.mark.parametrize("how, words", [("text", "by text message"), ("print", "on a printed passphrase card"),
                                        ("phone", "by phone or in person"), ("other", "another way")])
def test_each_way_of_telling_clears_the_to_do_and_history_names_it(site, how, words):
    sid, word = _tell_env(site)
    data = {"how": how, "sms": "1"} if how == "text" else {"how": how, "card": "1"} if how == "print" else {"how": how}
    r = site.c.post(f"/session/{sid}/gallery/passphrase-sent", data=data, environ_base=E)
    if how == "text":
        assert r.headers["Location"].startswith("sms:5552010100?&body=") and word in unquote(r.headers["Location"])
        assert "#k=" not in unquote(r.headers["Location"])
    elif how == "print":
        assert r.mimetype == "application/pdf" and r.data.startswith(b"%PDF")
    assert site.q("SELECT cw_tell FROM galleries WHERE session_id=?", (sid,))[0][0] == 0
    hist = [r_[0] for r_ in site.q("SELECT action FROM audit WHERE session_id=?", (sid,))]
    assert f"Told the client the gallery's passphrase {words}" in hist and not [h for h in hist if word in h]

def test_the_email_way_says_when_the_mailbox_would_hold_both_and_text_needs_a_number(site):
    sid, word = _tell_env(site, phone="", emailed=True)
    tell = _page(site, f"/session/{sid}/gallery/tell-passphrase")
    assert "You emailed them the gallery link. If you email the passphrase too, both are in one mailbox." in tell
    assert "no phone number on file" in tell and "Copy the message" in tell and word in tell

def test_a_typed_passphrase_replaced_at_the_build_asks_to_tell_the_client(app_env):
    A, c, tmp = app_env
    from PIL import Image
    folder = tmp / "photos" / "export" / "lane"
    folder.mkdir(parents=True)
    Image.new("RGB", (64, 48), "red").save(folder / "img0.jpg", "JPEG")
    _run(A, "INSERT INTO households (id, name) VALUES (1, 'Lane')")
    _run(A, "INSERT INTO sessions (id, household_id, type, stage, shoot_date, gallery_id, gallery_codeword) "
            "VALUES (1, 1, 'family', 'shot', '2026-10-01', 'g-passTellAAAAAAAAAAAAAAA', 'heron maple tide')")
    c.post("/session/1/gallery/build", data={"source_dir": str(folder) + "/"}, environ_base=E)
    for t in [t for t in threading.enumerate() if t.name == "gallery-1"]:
        t.join(timeout=30)
    assert _one(A, "SELECT cw_tell FROM galleries WHERE session_id=1")[0] == 1
    page = html.unescape(c.get("/c/1?s=1", environ_base=E).get_data(as_text=True))
    assert "The gallery has a new passphrase: tell the client" in page
    hist = [r_[0] for r_ in A.connect().execute("SELECT action FROM audit WHERE session_id=1")]
    assert any("typed by hand was replaced" in h for h in hist) and not any("heron" in h for h in hist)

def _remove(site, sid, note):
    r = site.c.post(f"/session/{sid}/gallery/remove-passphrase", data={"note": note}, environ_base=E)
    for t in [t for t in threading.enumerate() if t.name == f"gallery-{sid}"]:
        t.join(timeout=60)
    time.sleep(0.3)
    return r

def test_remove_needs_a_note_then_rebuilds_at_the_same_link_and_opens_without_one(site):
    sid = site.gallery("Lane")
    gid = site.gid(sid)
    hid = site.q("SELECT household_id FROM sessions WHERE id=?", (sid,))[0][0]
    block = _page(site, f"/c/{hid}?s={sid}")
    assert "Remove the passphrase" in block and "anyone with the link opens it without a passphrase" in block
    word = site.q("SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0][0]
    _remove(site, sid, "   ")
    assert site.q("SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0][0] == word
    assert site.q("SELECT cw_off FROM galleries WHERE session_id=?", (sid,))[0][0] == 0
    link_before = site.link(sid)
    _remove(site, sid, "the family asked for a plain link for grandparents")
    key, ekey, fixed, off, st = site.q("SELECT key, ekey, cw_fixed, cw_off, upload_state FROM galleries WHERE session_id=?",
                                       (sid,))[0]
    assert (off, fixed, st) == (1, "none", "up") and (ekey or key) == key
    link = site.link(sid)
    assert not link.endswith("&c=1") and link == link_before.replace("&c=1", "")
    from helpers import host_has, remember_key
    remember_key(gid, key)
    assert host_has(site.host / gid, "manifest.bin")
    hist = [r_[0] for r_ in site.q("SELECT action FROM audit WHERE session_id=?", (sid,))]
    assert "Removed the gallery passphrase: the family asked for a plain link for grandparents" in hist
    assert not [h for h in hist if word in h]
    block = _page(site, f"/c/{hid}?s={sid}")
    assert "No passphrase: removed on purpose." in block and "Add a passphrase" in block

def test_a_gallery_without_a_passphrase_on_purpose_is_not_flagged_or_held_back(site):
    sid = site.gallery("Lane")
    _remove(site, sid, "the client asked")
    con = site.A.connect()
    try:
        from plugins.gallery import flag_new_words
        flag_new_words(con)
        con.commit()
    finally:
        con.close()
    assert site.q("SELECT cw_redo FROM galleries WHERE session_id=?", (sid,))[0][0] == 0
    assert "gallery a new passphrase" not in _page(site, "/")
    site.c.post(f"/session/{sid}/quick", data={"act": "extend"}, environ_base=E)
    assert site.q("SELECT extension_used FROM sessions WHERE id=?", (sid,))[0][0] == 1
    G = site.A.app.config["gallery_take_down"].__globals__
    assert G["word_problem"](site.gid(sid)) == ""

def test_add_a_passphrase_back_makes_one_and_offers_the_ways_to_tell(site):
    sid = site.gallery("Lane")
    hid = site.q("SELECT household_id FROM sessions WHERE id=?", (sid,))[0][0]
    _remove(site, sid, "test")
    r = site.c.post(f"/session/{sid}/gallery/add-passphrase", environ_base=E)
    assert r.headers["Location"].endswith(f"/session/{sid}/gallery/new-passphrase")
    page = _page(site, f"/session/{sid}/gallery/new-passphrase")
    word = re.search(r'name="word" value="([a-z ]+)"', page).group(1)
    site.c.post(f"/session/{sid}/gallery/new-passphrase", data={"word": word}, environ_base=E)
    for t in [t for t in threading.enumerate() if t.name == f"gallery-{sid}"]:
        t.join(timeout=60)
    time.sleep(0.3)
    off, redo, tell, fixed = site.q("SELECT cw_off, cw_redo, cw_tell, cw_fixed FROM galleries WHERE session_id=?", (sid,))[0]
    assert (off, redo, tell, fixed) == (0, 0, 1, "word")
    assert site.link(sid).endswith("&c=1")
    assert "The gallery has a new passphrase: tell the client" in _page(site, f"/c/{hid}?s={sid}")

