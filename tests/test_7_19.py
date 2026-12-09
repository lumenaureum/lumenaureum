import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import TEST_PASSWORD, fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}
CODE = "Gate code 4417, lockbox 2290"
HIDDEN = "Private note, hidden"

@pytest.fixture
def install(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    import privatenotes
    privatenotes.close_all()
    c = signed_in_client(A)
    return A, c

def _rows(A, sql, args=()):
    con = A.connect()
    try:
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()

def _run(A, sql, args=()):
    con = A.connect()
    try:
        n = con.execute(sql, args).lastrowid
        con.commit()
        return n
    finally:
        con.close()

def _setup(A):
    hid = _run(A, "INSERT INTO households (name) VALUES ('Quillfeather')")
    _run(A, "INSERT INTO people (household_id, name, email, role) VALUES (?, 'Quill Ann', 'q@example.com', 'adult')", (hid,))
    sid = _run(A, "INSERT INTO sessions (household_id, type, stage, shoot_date) VALUES (?, 'family', 'booked', '2026-12-20')", (hid,))
    lid = _run(A, "INSERT INTO log (household_id, session_id, at, channel, summary) VALUES (?,?, '2026-11-30 09:00:00', 'note', ?)",
               (hid, sid, CODE))
    return hid, sid, lid

def _page(c, url):
    return c.get(url, environ_base=E).get_data(as_text=True)

def _show(c, pw=TEST_PASSWORD, back="/"):
    return c.post("/private/show", data={"current": pw, "back": back}, environ_base=E)

def _everywhere(A, c, hid, sid):

    return "".join(_page(c, u) for u in (f"/c/{hid}", f"/c/{hid}?s={sid}", f"/client/{hid}", f"/session/{sid}/edit",
                                          f"/history?client={hid}", "/history", "/history?q=lockbox", "/search?q=lockbox",
                                          "/search?q=Gate", "/search?q=Alarm", "/search?q=Door", "/"))

def test_make_private_hides_it_everywhere_but_the_clients_own_export(install):
    A, c = install
    hid, sid, lid = _setup(A)
    assert CODE in _page(c, f"/c/{hid}")
    r = c.post(f"/note/{lid}/private", data={"set": "on", "back": f"/c/{hid}#notes"}, environ_base=E)
    assert r.status_code == 302
    row = _rows(A, "SELECT * FROM log WHERE id=?", (lid,))[0]
    assert row["summary"] == HIDDEN and row["private_text"] == CODE
    all_ = _everywhere(A, c, hid, sid)
    assert "4417" not in all_ and HIDDEN in all_ and "Show private notes" in all_
    assert not any("4417" in (a["action"] + a["note"]) for a in _rows(A, "SELECT * FROM audit"))
    assert any(a["action"].startswith("Made a note from") and "private" in a["action"] for a in _rows(A, "SELECT * FROM audit"))
    data = json.loads(c.get(f"/client/{hid}/export.json", environ_base=E).get_data(as_text=True))
    assert [l_["private_text"] for l_ in data["log"]] == [CODE]

def test_the_password_again_shows_them_a_few_minutes_then_they_hide(install):
    A, c = install
    import privatenotes
    hid, sid, lid = _setup(A)
    c.post(f"/note/{lid}/private", data={"set": "on"}, environ_base=E)
    r = _show(c, "not the password", back=f"/c/{hid}")
    assert r.status_code == 302 and "4417" not in _page(c, f"/c/{hid}")
    th = A.app.config["auth_throttle"]
    assert any("Show private notes" in w for _t, _ip, w in th.log)
    _show(c, back=f"/c/{hid}")
    page = _page(c, f"/c/{hid}")
    assert CODE in page and "data-private-text" in page and "data-private-left" in page and "Hide private notes" in page
    assert CODE in _page(c, f"/history?client={hid}")
    assert "4417" not in _page(c, "/search?q=lockbox")
    assert any(a["action"].startswith("Security: showed private notes") for a in _rows(A, "SELECT * FROM audit"))
    for k_ in list(privatenotes._OPEN):
        privatenotes._OPEN[k_] = 1
    assert "4417" not in _page(c, f"/c/{hid}")
    _show(c)
    c.post("/private/hide", data={"back": "/"}, environ_base=E)
    assert "4417" not in _page(c, f"/c/{hid}")

def test_a_wrong_password_flood_locks_this_too(install):
    A, c = install
    hid, sid, lid = _setup(A)
    c.post(f"/note/{lid}/private", data={"set": "on"}, environ_base=E)
    for _ in range(5):
        _show(c, "wrong")
    _show(c)
    assert "4417" not in _page(c, f"/c/{hid}")

def test_make_not_private_needs_them_shown(install):
    A, c = install
    hid, sid, lid = _setup(A)
    c.post(f"/note/{lid}/private", data={"set": "on"}, environ_base=E)
    c.post(f"/note/{lid}/private", data={"set": "off"}, environ_base=E)
    assert _rows(A, "SELECT summary FROM log WHERE id=?", (lid,))[0]["summary"] == HIDDEN
    _show(c)
    c.post(f"/note/{lid}/private", data={"set": "off"}, environ_base=E)
    row = _rows(A, "SELECT * FROM log WHERE id=?", (lid,))[0]
    assert row["summary"] == CODE and row["private_text"] is None

def _mark_erase(c, lid):
    c.post(f"/note/{lid}/private", data={"set": "on"}, environ_base=E)
    c.post(f"/note/{lid}/erase", data={"erase": "1"}, environ_base=E)

def _stage(A, sid):
    return _rows(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0]["stage"]

def test_ending_by_hand_warns_first_then_erases_on_the_answer(install):
    A, c = install
    hid, sid, lid = _setup(A)
    keep = _run(A, "INSERT INTO log (household_id, session_id, at, channel, summary) VALUES (?,?, '2026-11-30 10:00:00', 'note', 'Side gate')",
                (hid, sid))
    _mark_erase(c, lid)
    c.post(f"/note/{keep}/private", data={"set": "on"}, environ_base=E)
    assert "Erase when the session ends" in _page(c, f"/c/{hid}")
    r = c.post(f"/session/{sid}/stage", data={"stage": "closed", "back": f"/c/{hid}?s={sid}"}, environ_base=E)
    assert r.status_code == 302 and _stage(A, sid) == "booked"
    assert _rows(A, "SELECT 1 FROM log WHERE id=?", (lid,))
    page = _page(c, f"/c/{hid}?s={sid}")
    assert "1 private note will be erased" in page and "Erase them and move to Closed" in page
    assert "Keep them and move to Closed" in page and "Leave it where it is" in page
    c.post(f"/session/{sid}/stage", data={"stage": "closed", "private_erase": "erase"}, environ_base=E)
    assert _stage(A, sid) == "closed" and not _rows(A, "SELECT 1 FROM log WHERE id=?", (lid,))
    assert _rows(A, "SELECT private_text FROM log WHERE id=?", (keep,)) == [{"private_text": "Side gate"}]
    assert any(a["action"] == "Erased 1 private note as the session ended" for a in _rows(A, "SELECT * FROM audit"))

def test_keep_them_and_continue_ends_it_and_keeps_the_notes(install):
    A, c = install
    hid, sid, lid = _setup(A)
    _mark_erase(c, lid)
    c.post(f"/session/{sid}/stage", data={"stage": "lost", "need_reason": "1", "lost_reason": "Other",
                                          "lost_note": "moved away", "private_erase": "keep"}, environ_base=E)
    assert _stage(A, sid) == "lost"
    assert _rows(A, "SELECT private_text, erase_at_close FROM log WHERE id=?", (lid,)) == [{"private_text": CODE, "erase_at_close": 0}]

def test_canceling_warns_too_and_waits_without_saving_the_reason(install):
    A, c = install
    hid, sid, lid = _setup(A)
    _mark_erase(c, lid)
    c.post(f"/session/{sid}/stage", data={"stage": "lost", "need_reason": "1", "lost_reason": "Other",
                                          "lost_note": "moved away"}, environ_base=E)
    assert _stage(A, sid) == "booked" and not _rows(A, "SELECT lost_reason FROM sessions WHERE id=?", (sid,))[0]["lost_reason"]
    page = _page(c, f"/c/{hid}?s={sid}")
    assert "Erase them and move to Lost" in page and 'name="lost_note" value="moved away"' in page

def test_an_ending_with_no_one_to_warn_erases_nothing_and_asks_on_the_page(install):
    A, c = install
    hid, sid, lid = _setup(A)
    _mark_erase(c, lid)
    with A.app.test_request_context():
        A.set_stage(sid, "closed")
        A.db().commit()
    assert _rows(A, "SELECT 1 FROM log WHERE id=?", (lid,))
    page = _page(c, f"/c/{hid}?s={sid}")
    assert "1 private note marked to be erased" in page and "Erase them now" in page and "Keep them" in page
    today_ = _page(c, "/")
    assert "1 private note is waiting to be erased." in today_ and f"/c/{hid}?s={sid}#private-erase" in today_
    assert "4417" not in today_ and HIDDEN not in today_
    c.post(f"/session/{sid}/private-erase", data={"choice": "erase"}, environ_base=E)
    assert not _rows(A, "SELECT 1 FROM log WHERE id=?", (lid,))
    assert "marked to be erased" not in _page(c, f"/c/{hid}?s={sid}")
    assert "waiting to be erased" not in _page(c, "/")

def test_today_counts_waiting_notes_across_sessions_and_keep_clears_them(install):
    A, c = install
    hid, sid, lid = _setup(A)
    sid2 = _run(A, "INSERT INTO sessions (household_id, type, stage, shoot_date) VALUES (?, 'family', 'booked', '2026-12-21')", (hid,))
    lid2 = _run(A, "INSERT INTO log (household_id, session_id, at, channel, summary) VALUES (?,?, '2026-11-30 11:00:00', 'note', 'Code 1')",
                (hid, sid2))
    lid3 = _run(A, "INSERT INTO log (household_id, session_id, at, channel, summary) VALUES (?,?, '2026-11-30 12:00:00', 'note', 'Code 2')",
                (hid, sid2))
    for l_ in (lid, lid2, lid3):
        _mark_erase(c, l_)
    assert "waiting to be erased" not in _page(c, "/")
    with A.app.test_request_context():
        A.set_stage(sid, "closed")
        A.set_stage(sid2, "lost")
        A.db().commit()
    today_ = _page(c, "/")
    assert "3 private notes are waiting to be erased." in today_ and "On 2 ended sessions" in today_
    assert f"s={sid}#private-erase" in today_ and f"s={sid2}#private-erase" in today_
    c.post(f"/session/{sid2}/private-erase", data={"choice": "keep"}, environ_base=E)
    assert _rows(A, "SELECT COUNT(*) n FROM log WHERE session_id=? AND erase_at_close=0 AND private_text IS NOT NULL", (sid2,)) == [{"n": 2}]
    assert "1 private note is waiting to be erased." in _page(c, "/")

def test_erase_is_only_for_a_private_note_on_a_session(install):
    A, c = install
    hid, sid, lid = _setup(A)
    c.post(f"/note/{lid}/erase", data={"erase": "1"}, environ_base=E)
    assert _rows(A, "SELECT erase_at_close FROM log WHERE id=?", (lid,))[0]["erase_at_close"] == 0

def test_add_a_note_private_from_the_start(install):
    A, c = install
    hid, sid, _lid = _setup(A)
    c.post(f"/client/{hid}/note", data={"text": "Alarm 8080", "session_id": sid, "channel": "note", "private": "1"},
           environ_base=E)
    row = _rows(A, "SELECT * FROM log WHERE private_text='Alarm 8080'")
    assert row and row[0]["summary"] == HIDDEN
    assert "8080" not in _everywhere(A, c, hid, sid)

def test_a_logged_call_made_private_stops_being_quoted_in_history(install):
    A, c = install
    hid, sid, _lid = _setup(A)
    c.post("/log", data={"household_id": hid, "session_id": sid, "channel": "call", "summary": "Door code 5150"},
           environ_base=E)
    assert _rows(A, "SELECT 1 FROM audit WHERE action='Logged call: Door code 5150'")
    lid = _rows(A, "SELECT id FROM log WHERE summary='Door code 5150'")[0]["id"]
    c.post(f"/note/{lid}/private", data={"set": "on"}, environ_base=E)
    assert not [a for a in _rows(A, "SELECT * FROM audit") if "5150" in a["action"]]
    assert "5150" not in _everywhere(A, c, hid, sid)

def test_client_and_session_details_notes_can_be_private(install):
    A, c = install
    hid, sid, _lid = _setup(A)
    import app as _a
    with A.app.test_request_context():
        seen_h = A.edit_stamp("households", hid)
        seen_s = A.edit_stamp("sessions", sid)
    c.post(f"/client/{hid}", data={"name": "Quillfeather", "notes": "Key under mat 3",
                                   "notes_shown": "1", "notes_private": "1", "seen": seen_h}, environ_base=E)
    h = _rows(A, "SELECT notes, notes_private FROM households WHERE id=?", (hid,))[0]
    assert h == {"notes": HIDDEN, "notes_private": "Key under mat 3"}
    c.post(f"/session/{sid}", data={"title": "", "type": "family", "shoot_date": "2026-12-20", "notes": "Lockbox 7788",
                                    "notes_shown": "1", "notes_private": "1", "notes_erase": "1", "seen": seen_s}, environ_base=E)
    s = _rows(A, "SELECT notes, notes_private, notes_erase FROM sessions WHERE id=?", (sid,))[0]
    assert s == {"notes": HIDDEN, "notes_private": "Lockbox 7788", "notes_erase": 1}
    all_ = _everywhere(A, c, hid, sid) + _page(c, "/search?q=under") + _page(c, "/search?q=Lockbox")
    assert "mat 3" not in all_ and "7788" not in all_
    with A.app.test_request_context():
        seen_h = A.edit_stamp("households", hid)
    c.post(f"/client/{hid}", data={"name": "Quillfeather Two", "seen": seen_h}, environ_base=E)
    assert _rows(A, "SELECT notes_private FROM households WHERE id=?", (hid,))[0]["notes_private"] == "Key under mat 3"
    _show(c)
    assert "Key under mat 3" in _page(c, f"/client/{hid}") and "Lockbox 7788" in _page(c, f"/session/{sid}/edit")
    c.post(f"/session/{sid}/stage", data={"stage": "closed"}, environ_base=E)
    assert _stage(A, sid) == "booked"
    c.post(f"/session/{sid}/stage", data={"stage": "closed", "private_erase": "erase"}, environ_base=E)
    assert _rows(A, "SELECT notes, notes_private FROM sessions WHERE id=?", (sid,))[0] == {"notes": "", "notes_private": None}

def test_a_deleted_session_brought_back_keeps_its_private_notes_private(install):
    A, c = install
    hid, sid, lid = _setup(A)
    _run(A, "UPDATE sessions SET stage='inquiry' WHERE id=?", (sid,))
    c.post(f"/note/{lid}/private", data={"set": "on"}, environ_base=E)
    c.post(f"/session/{sid}/delete", environ_base=E)
    assert not _rows(A, "SELECT 1 FROM log WHERE private_text=?", (CODE,))
    c.post(f"/client/{hid}/restore/{sid}", environ_base=E)
    assert _rows(A, "SELECT summary FROM log WHERE private_text=?", (CODE,)) == [{"summary": HIDDEN}]

def test_a_1_8_2_studio_updates_to_schema_13_and_its_notes_stay_as_they_were(tmp_path, monkeypatch):
    import time
    import test_upgrade_from_182 as U
    A, c = U._open(tmp_path, monkeypatch)
    from clockpin import freeze_clock
    freeze_clock(monkeypatch)
    import auth
    c.post("/login", data=dict(email="owner@example.com", password=U.PASSWORD), environ_base=E)
    r = c.post("/login/2fa", data=dict(code=auth.totp(U.TOTP_SECRET, at=time.time() + 30)), environ_base=E)
    assert r.status_code == 302
    assert U._sql(A, "PRAGMA user_version")[0][0] == A.SCHEMA_VERSION == 13
    logs = U._sql(A, "SELECT id, household_id, summary, private_text, erase_at_close FROM log ORDER BY id")
    assert logs and all(r_[3] is None and not r_[4] and r_[2] != HIDDEN for r_ in logs)
    assert all(r_[0] is None for r_ in U._sql(A, "SELECT notes_private FROM households"))
    lid, hid, text = logs[0][0], logs[0][1], logs[0][2]
    c.post(f"/note/{lid}/private", data={"set": "on"}, environ_base=E)
    assert tuple(U._sql(A, "SELECT summary, private_text FROM log WHERE id=?", (lid,))[0]) == (HIDDEN, text)
    assert c.get(f"/c/{hid}", environ_base=E).status_code == 200

