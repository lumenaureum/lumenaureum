import json
import os
import re
import sys
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
E = {"REMOTE_ADDR": "127.0.0.1"}

@pytest.fixture
def env(tmp_path, monkeypatch):
    return _env(tmp_path, monkeypatch)

def _env(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries"), ("CRM_SITE_ROOT", "site")):
        monkeypatch.setenv(k, str(tmp_path / v))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    return A, c, tmp_path

def run(A, sql, args=()):
    con = A.connect()
    try:
        cur = con.execute(sql, args)
        con.commit()
        return cur.lastrowid
    finally:
        con.close()

def one(A, sql, args=()):
    con = A.connect()
    try:
        return con.execute(sql, args).fetchone()
    finally:
        con.close()

def new_session(A, name="Arden", event=False, stage="booked"):

    with A.app.test_request_context():
        hid = A.x("INSERT INTO households (name) VALUES (?)", (name,))
        eid = A.x("INSERT INTO events (name, date) VALUES ('School day', '2026-06-20')") if event else None
        sid = A.create_session(hid, "family", stage=stage, shoot_date="2026-06-10", event_id=eid)
        A.db().commit()
    return hid, sid

def notice(c):
    with c.session_transaction() as s_:
        return s_.get("notice") or ""

def set_arca(c, sid, sure=True):
    return c.post(f"/session/{sid}/sealed-file", data=dict(sure="1") if sure else {}, environ_base=E)

def test_setting_it_asks_once_then_sets_it_with_a_ten_word_passphrase_and_a_history_line(env):
    A, c, _ = env
    import arca_session
    from plugins import gallery as G
    hid, sid = new_session(A)
    page = c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    assert 'id="sealed-file"' in page and arca_session.TRADE in page and "Use Sealed file delivery" in page
    assert "Windows or Mac computer" in arca_session.TRADE and "offline" in arca_session.TRADE
    r = set_arca(c, sid, sure=False)
    assert r.status_code == 200 and "can&#39;t be turned off" in r.get_data(as_text=True)
    assert one(A, "SELECT delivery FROM sessions WHERE id=?", (sid,))[0] is None
    r = set_arca(c, sid)
    assert r.status_code in (302, 303)
    d, since, word = one(A, "SELECT delivery, arca_since, arca_word_ref FROM sessions WHERE id=?", (sid,))
    assert d == "arca" and since[:10] == date.today().isoformat()
    parts = word.split(" ")
    assert len(parts) == 10 and all(p_ in G.CODEWORD_SET for p_ in parts)
    assert tuple(one(A, "SELECT COUNT(*), MIN(who) FROM audit WHERE session_id=? AND action=?",
                     (sid, arca_session.HISTORY_SET))) == (1, "Owner")
    page = c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    assert word in page and "Sealed file passphrase" in page and "Use Sealed file delivery" not in page
    assert "Gallery passphrase" not in page
    set_arca(c, sid)
    assert one(A, "SELECT arca_word_ref FROM sessions WHERE id=?", (sid,))[0] == word
    assert one(A, "SELECT COUNT(*) FROM audit WHERE session_id=? AND action=?", (sid, arca_session.HISTORY_SET))[0] == 1
    block = page.split('id="sealed-file"', 1)[1].split("</section>", 1)[0]
    for bad in ("escrow", "insurance", "safe copy", "hand over", "the words", "Arca", "LAA"):
        assert bad.lower() not in block.lower(), bad

def test_the_passphrase_is_ten_words_for_a_sealed_file_and_five_for_a_gallery(env):
    import arca
    from plugins import gallery as G
    ten = {arca.new_passphrase() for _ in range(20)}
    five = {G.suggest_codeword() for _ in range(20)}
    assert len(ten) == 20 and len(five) == 20
    assert all(len(w.split(" ")) == 10 and set(w.split(" ")) <= G.CODEWORD_SET for w in ten)
    assert all(len(w.split(" ")) == 5 and G.codeword_made(w) for w in five)
    assert arca.ARCA_WORDS == 10 and G.CODEWORD_PICKS == 5
    assert not any(G.codeword_made(w) for w in ten)
    src = open(os.path.join(ROOT, "plugins", "gallery.py"), encoding="utf-8").read()
    body = src.split("def suggest_codeword(", 1)[1].split("\ndef ", 1)[0]
    assert "secrets.choice(CODEWORD_WORDS)" in body and "random." not in body

def _gallery(A, sid):
    run(A, "INSERT INTO galleries (session_id, key) VALUES (?, 'k')", (sid,))

def _gallery_down(A, sid):
    run(A, "INSERT INTO galleries (session_id, key, upload_state, removed_at) VALUES (?, 'k', 'removed', '2026-06-01')", (sid,))

def _gallery_history(A, sid):
    run(A, "INSERT INTO audit (at, session_id, action, route) VALUES ('2026-06-01 10:00:00', ?, 'Share a gallery', ?)",
        (sid, f"/session/{sid}/gallery/no-picks"))

def _letter(A, sid):
    run(A, "UPDATE sessions SET letter_mailed='2026-06-12' WHERE id=?", (sid,))

def _emailed_link(A, sid):
    run(A, "INSERT INTO step_closes (session_id, step, outcome, note) VALUES (?, 'letter_mailed', 'done', 'the gallery link by email instead')", (sid,))

def _built(A, sid):
    run(A, "UPDATE sessions SET gallery_built='2026-06-12' WHERE id=?", (sid,))

def _opened(A, sid):
    run(A, "UPDATE sessions SET first_visit='2026-06-13' WHERE id=?", (sid,))

def _card(A, sid):
    run(A, "INSERT INTO gallery_cards (session_id, code, card_id) VALUES (?, 'c', 'i')", (sid,))

def _handed(A, sid):
    run(A, "UPDATE sessions SET sd_shipped='2026-06-12' WHERE id=?", (sid,))

def _handed_step(A, sid):
    run(A, "INSERT INTO step_closes (session_id, step, outcome) VALUES (?, 'sd_shipped', 'done')", (sid,))

def _deliver_another(A, sid):
    run(A, "INSERT INTO audit (at, session_id, action, route) VALUES ('2026-06-01 10:00:00', ?, 'Got the photos to the client', ?)",
        (sid, f"/session/{sid}/deliver/another"))

def _print_order(A, sid):
    run(A, "INSERT INTO print_orders (oid, gid, session_id, state, payload) VALUES ('o1', 'g-x', ?, 'new', '{}')", (sid,))

def _print_offer(A, sid):
    run(A, "INSERT INTO print_galleries (session_id, gid, ever) VALUES (?, 'g-x', 1)", (sid,))

def _studio_photo(A, sid):
    run(A, "INSERT INTO studio_photos (id, source, session_id, file_id) VALUES ('p1', 'session', ?, 'f1')", (sid,))

def _studio_file(A, sid):
    run(A, "INSERT INTO studio_files (name, host_fp, size, session_id) VALUES ('photos/a.jpg', 'fp', 1, ?)", (sid,))

def _studio_history(A, sid):
    run(A, "INSERT INTO audit (at, session_id, action, route) VALUES ('2026-06-01 10:00:00', ?, 'Added photos', ?)",
        (sid, f"/settings/studio-page/photos/from/{sid}"))

SHOWN = [(_gallery, "it has had an online gallery"), (_gallery_down, "it has had an online gallery"),
         (_gallery_history, "it has had an online gallery"), (_built, "it has had an online gallery"),
         (_opened, "it has had an online gallery"),
         (_letter, "a gallery link or QR letter was sent"), (_emailed_link, "a gallery link or QR letter was sent"),
         (_card, "a sealed card was made for it"),
         (_handed, "its photos were already delivered another way"),
         (_handed_step, "its photos were already delivered another way"),
         (_deliver_another, "its photos were already delivered another way"),
         (_print_order, "it has had print orders or a print offer"),
         (_print_offer, "it has had print orders or a print offer"),
         (_studio_photo, "its photos have been on your studio page"),
         (_studio_file, "its photos have been on your studio page"),
         (_studio_history, "its photos have been on your studio page")]

@pytest.mark.parametrize("shown, why", SHOWN, ids=[f.__name__.strip("_") for f, _ in SHOWN])
def test_refused_once_photos_were_shown_another_way_with_the_reason(env, shown, why):
    A, c, _ = env
    hid, sid = new_session(A)
    shown(A, sid)
    set_arca(c, sid)
    assert one(A, "SELECT delivery, arca_word_ref FROM sessions WHERE id=?", (sid,))[:] == (None, "")
    assert notice(c) == f"Sealed file delivery isn't available for this session: {why}."
    page = c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    assert "Use Sealed file delivery" not in page and why in page.replace("&#39;", "'")
    import arca_session
    assert not one(A, "SELECT 1 FROM audit WHERE session_id=? AND action=?", (sid, arca_session.HISTORY_SET))

def test_refused_for_a_session_in_a_group_event(env):
    A, c, _ = env
    hid, sid = new_session(A, event=True)
    set_arca(c, sid)
    assert one(A, "SELECT delivery FROM sessions WHERE id=?", (sid,))[0] is None
    assert "it belongs to a group event" in notice(c)

def test_a_new_session_and_one_only_planned_are_offered_it(env):

    A, c, _ = env
    import arca_session
    hid, sid = new_session(A, stage="inquiry")
    assert one(A, "SELECT gallery_id, gallery_codeword FROM sessions WHERE id=?", (sid,))[0]
    con = A.connect()
    try:
        assert arca_session.shown_elsewhere(con, sid) == []
    finally:
        con.close()

def test_nothing_clears_it(env):

    A, c, _ = env
    hid, sid = new_session(A, stage="shot")
    set_arca(c, sid)
    c.post(f"/session/{sid}/files-go", data={"delivery_method": "usb"}, environ_base=E)
    c.post(f"/session/{sid}/delivery", data={"delivery": "", "delivery_method": "usb"}, environ_base=E)
    c.post(f"/session/{sid}", data={"delivery": "", "title": "Renamed"}, environ_base=E)
    assert one(A, "SELECT delivery FROM sessions WHERE id=?", (sid,))[0] == "arca"
    writes = []
    for dirpath, _, files in os.walk(ROOT):
        if any(p_ in dirpath for p_ in (os.sep + "tests", os.sep + ".git", "node_modules")):
            continue
        for f in files:
            if f.endswith(".py"):
                src = open(os.path.join(dirpath, f), encoding="utf-8").read()
                for m in re.finditer(r"(?i)\bdelivery\s*=\s*(NULL|''|\?)", src):
                    writes.append((f, src[max(0, m.start() - 60):m.end()]))
    assert [w for w, _ in writes] == ["arca_session.py"], writes

def test_a_set_session_is_not_offered_the_choice_again(env):
    A, c, _ = env
    hid, sid = new_session(A)
    set_arca(c, sid)
    page = c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    assert "Sealed file delivery, since" in page and "Use Sealed file delivery" not in page

def test_the_client_export_never_carries_the_passphrase(env):
    A, c, _ = env
    hid, sid = new_session(A)
    set_arca(c, sid)
    word = one(A, "SELECT arca_word_ref FROM sessions WHERE id=?", (sid,))[0]
    body = c.get(f"/client/{hid}/export.json", environ_base=E).get_data(as_text=True)
    assert word not in body and "arca_word_ref" not in body
    data = json.loads(body)
    assert data["sessions"] and all("arca_word_ref" not in s_ for s_ in data["sessions"])

def test_a_recently_deleted_sessions_kept_rows_in_the_export_carry_no_passphrase(env):
    A, c, _ = env
    hid, sid = new_session(A)
    set_arca(c, sid)
    word = one(A, "SELECT arca_word_ref FROM sessions WHERE id=?", (sid,))[0]
    c.post(f"/session/{sid}/delete", environ_base=E)
    assert not one(A, "SELECT 1 FROM sessions WHERE id=?", (sid,))
    assert word in one(A, "SELECT data FROM deleted_sessions WHERE session_id=?", (sid,))[0]
    body = c.get(f"/client/{hid}/export.json", environ_base=E).get_data(as_text=True)
    assert word not in body

def test_purge_removes_the_passphrase_at_once(env, monkeypatch):
    A, c, _ = env
    hid, sid = new_session(A)
    set_arca(c, sid)
    started = []
    monkeypatch.setattr(A, "_start_client_delete", lambda h_: started.append(h_["id"]))
    c.post(f"/client/{hid}/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert started == [hid]
    assert one(A, "SELECT arca_word_ref FROM sessions WHERE id=?", (sid,))[0] == ""
    assert one(A, "SELECT delivery FROM sessions WHERE id=?", (sid,))[0] == "arca"

def test_purge_strips_the_passphrase_from_a_session_kept_aside(env, monkeypatch):
    A, c, _ = env
    hid, sid = new_session(A)
    set_arca(c, sid)
    word = one(A, "SELECT arca_word_ref FROM sessions WHERE id=?", (sid,))[0]
    data = json.dumps({"rows": {"sessions": {"cols": ["id", "arca_word_ref"], "rows": [[sid + 100, word]]}}})
    run(A, "INSERT INTO deleted_sessions (session_id, household_id, deleted_at, destroy_on, data) VALUES (?,?,?,?,?)",
        (sid + 100, hid, "2026-06-16", "2026-06-23", data))
    monkeypatch.setattr(A, "_start_client_delete", lambda h_: None)
    c.post(f"/client/{hid}/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert word not in one(A, "SELECT data FROM deleted_sessions WHERE session_id=?", (sid + 100,))[0]

@pytest.fixture
def kept(tmp_path, monkeypatch):

    monkeypatch.setenv("CRM_PHOTO_FOLDERS", "1")
    A, c, tmp = _env(tmp_path, monkeypatch)
    shoot = (date.today() - timedelta(days=400)).isoformat()
    raw = tmp / "photos" / "raw" / shoot[:4] / f"{shoot}_lane"
    raw.mkdir(parents=True)
    (raw / "a.nef").write_bytes(b"raw")
    hid, sid = new_session(A)
    set_arca(c, sid)
    run(A, "UPDATE sessions SET stage='delivered', shoot_date=?, sd_shipped=? WHERE id=?", (shoot, shoot, sid))
    c.post(f"/session/{sid}/raw", data={"raw_dir": str(raw) + "/"}, environ_base=E)
    return A, c, sid, raw

def test_the_passphrase_goes_with_the_originals(kept):
    A, c, sid, raw = kept
    import arca_session
    word = one(A, "SELECT arca_word_ref FROM sessions WHERE id=?", (sid,))[0]
    assert word
    run(A, "UPDATE retention SET keep_until=? WHERE session_id=?", ((date.today() - timedelta(days=1)).isoformat(), sid))
    with A.app.app_context():
        A.app.config["retention_pass"]()
    assert raw.exists() and one(A, "SELECT arca_word_ref FROM sessions WHERE id=?", (sid,))[0] == word
    n = json.loads(one(A, "SELECT notice FROM retention WHERE session_id=?", (sid,))[0])
    n["purge"][0] = (date.today() - timedelta(days=8)).isoformat()
    run(A, "UPDATE retention SET notice=? WHERE session_id=?", (json.dumps(n), sid))
    with A.app.app_context():
        A.app.config["retention_pass"]()
    assert not raw.exists() and one(A, "SELECT orig_purged_at FROM retention WHERE session_id=?", (sid,))[0]
    assert one(A, "SELECT arca_word_ref FROM sessions WHERE id=?", (sid,))[0] == ""
    assert one(A, "SELECT who FROM audit WHERE session_id=? AND action=?", (sid, arca_session.PASSPHRASE_GONE))[0] == "Lumen Aureum"
    page = c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    assert "Removed with the original photos" in page

def test_an_early_delete_of_everything_takes_the_passphrase_too(kept):
    A, c, sid, raw = kept
    c.post(f"/session/{sid}/raw/early", data={"asked_on": "2026-01-02", "asked_by": "letter"}, environ_base=E)
    assert not raw.exists()
    assert one(A, "SELECT arca_word_ref FROM sessions WHERE id=?", (sid,))[0] == ""

