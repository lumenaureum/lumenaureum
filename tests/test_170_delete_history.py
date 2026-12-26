import json
import os
import sys
from datetime import date, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}
DAY = date(2026, 12, 1)

@pytest.fixture
def install(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_PHOTOS_ROOT", str(tmp_path / "photos"))
    monkeypatch.setenv("CRM_GALLERY_ROOT", str(tmp_path / "galleries"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    monkeypatch.setattr(A, "today", lambda: DAY)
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

def _client(A, name="Quillfeather"):
    hid = _run(A, "INSERT INTO households (name) VALUES (?)", (name,))
    _run(A, "INSERT INTO people (household_id, name, email, role) VALUES (?, ?, 'q@example.com', 'adult')", (hid, name + " Ann"))
    return hid

def _session(A, hid, stage="inquiry", title="", typ="family", shoot="2026-12-20"):
    return _run(A, "INSERT INTO sessions (household_id, type, stage, title, shoot_date) VALUES (?,?,?,?,?)",
                (hid, typ, stage, title, shoot))

def _line(A, hid, sid, action, note=""):
    return _run(A, "INSERT INTO audit (at, household_id, session_id, action, note, who) VALUES (?,?,?,?,?, 'Owner')",
                ("2026-11-30 10:00:00", hid, sid, action, note))

def _upload(c, sid, name, data, kind="raw"):
    st = c.get(f"/session/{sid}/photos/status?kind={kind}&size={len(data)}", headers={"X-File-Name": name},
               environ_base=E).get_json()
    at, piece = st["received"], st["piece"]
    while at < len(data):
        r = c.post(f"/session/{sid}/photos/upload?kind={kind}&size={len(data)}&offset={at}", data=data[at:at + piece],
                   headers={"X-File-Name": name, "Content-Type": "application/octet-stream"}, environ_base=E)
        assert r.status_code == 200, r.get_data(as_text=True)
        at = r.get_json()["received"]

def test_the_client_page_shows_history_with_no_sessions(install):
    A, c = install
    hid = _client(A)
    _line(A, hid, None, "Changed the address")
    _run(A, "INSERT INTO log (household_id, at, channel, summary) VALUES (?, '2026-11-30 09:00:00', 'call', 'Asked about spring')", (hid,))
    page = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    assert 'id="history"' in page and "Asked about spring" in page and "Changed the address" in page
    assert f"/history?client={hid}" in page and "All history (2)" in page
    assert "Remove History of deleted sessions" in page and "No History entries of deleted sessions" in page

def test_a_plain_delete_takes_its_own_lines_leaves_one_nameless_line_and_can_be_brought_back(install):
    A, c = install
    hid = _client(A)
    keep = _session(A, hid, title="Spring minis")
    sid = _session(A, hid, title="Winter walk")
    _line(A, hid, sid, "Sent the quote")
    _line(A, hid, keep, "Booked it")
    _line(A, hid, None, "Changed the address")
    _run(A, "INSERT INTO log (household_id, session_id, at, channel, summary) VALUES (?,?, '2026-11-30 09:00:00', 'note', 'Wants snow')", (hid, sid))
    page = c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    assert "Delete this session? This will be deleted:" in page and "its History entries" in page and "Recently deleted" in page
    assert "Issued documents are kept in History" not in page
    r = c.post(f"/session/{sid}/delete", environ_base=E)
    assert r.status_code == 302
    assert not _rows(A, "SELECT 1 FROM sessions WHERE id=?", (sid,))
    assert not _rows(A, "SELECT 1 FROM audit WHERE session_id=?", (sid,))
    assert not _rows(A, "SELECT 1 FROM log WHERE summary='Wants snow'")
    left = _rows(A, "SELECT * FROM audit WHERE household_id=? AND action='A session was deleted'", (hid,))
    assert len(left) == 1 and left[0]["session_id"] is None and "Quillfeather" not in left[0]["note"]
    assert _rows(A, "SELECT 1 FROM audit WHERE session_id=? AND action='Booked it'", (keep,))
    assert _rows(A, "SELECT 1 FROM audit WHERE action='Changed the address'")
    rd = _rows(A, "SELECT * FROM deleted_sessions")
    assert [r_["session_id"] for r_ in rd] == [sid] and rd[0]["destroy_on"] == (DAY + timedelta(days=7)).isoformat()
    page = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    assert 'id="recently-deleted"' in page and "Bring back" in page
    c.post(f"/client/{hid}/restore/{sid}", environ_base=E)
    assert _rows(A, "SELECT title FROM sessions WHERE id=?", (sid,)) == [{"title": "Winter walk"}]
    assert _rows(A, "SELECT 1 FROM audit WHERE session_id=? AND action='Sent the quote'", (sid,))
    assert _rows(A, "SELECT 1 FROM log WHERE session_id=? AND summary='Wants snow'", (sid,))
    assert not _rows(A, "SELECT 1 FROM audit WHERE action='A session was deleted'")
    assert not _rows(A, "SELECT 1 FROM deleted_sessions")

def test_after_seven_days_its_photos_are_destroyed_through_photostore(install, monkeypatch):
    A, c = install
    import photostore
    hid = _client(A)
    sid = _session(A, hid, stage="shot")
    _upload(c, sid, "a.nef", b"x" * 5000)
    fid = _rows(A, "SELECT id FROM photo_files WHERE session_id=?", (sid,))[0]["id"]
    c.post(f"/session/{sid}/delete", environ_base=E)
    assert not _rows(A, "SELECT 1 FROM sessions WHERE id=?", (sid,))
    assert photostore.path_of(fid).exists()
    calls, real = [], photostore.delete_session
    monkeypatch.setattr(photostore, "delete_session", lambda con, s_: (calls.append(s_), real(con, s_))[1])
    with A.app.app_context():
        assert A.destroy_recently_deleted() == 0
        monkeypatch.setattr(A, "today", lambda: DAY + timedelta(days=7))
        assert A.destroy_recently_deleted() == 1
    assert calls == [sid]
    assert not photostore.path_of(fid).exists()
    assert _rows(A, "SELECT 1 FROM photo_deleted WHERE id=?", (fid,))
    assert not _rows(A, "SELECT 1 FROM photo_files") and not _rows(A, "SELECT 1 FROM deleted_sessions")
    assert [(d_["kind"], d_["id"]) for d_ in json.loads(A.DELETIONS_JSON.read_text())] == [("session", sid)]

@pytest.mark.parametrize("what", ["voided payment", "issued invoice", "signed agreement"])
def test_a_session_with_anything_official_is_archived_and_unarchived_in_one_click(install, what):
    A, c = install
    hid = _client(A)
    sid = _session(A, hid, stage="booked", title="Harbor lights")
    _line(A, hid, sid, "Sent the quote")
    if what == "voided payment":
        _run(A, "INSERT INTO payments (session_id, kind, amount, received, voided) VALUES (?, 'deposit', 50, '2026-11-01', '2026-11-02')", (sid,))
    elif what == "issued invoice":
        _run(A, "INSERT INTO doc_numbers (session_id, kind, number, issued) VALUES (?, 'I', 'INV-2026-0042', '2026-11-03')", (sid,))
    else:
        _run(A, "INSERT INTO documents (session_id, kind, status, signed) VALUES (?, 'agreement', 'signed', '2026-11-04')", (sid,))
    page = c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    assert "Archive session" in page and 'id="why-archive"' in page
    assert "Quillfeather" in c.get("/", environ_base=E).get_data(as_text=True)
    c.post(f"/session/{sid}/delete", environ_base=E)
    s_ = _rows(A, "SELECT archived FROM sessions WHERE id=?", (sid,))
    assert s_ and s_[0]["archived"] == DAY.isoformat()
    assert _rows(A, "SELECT 1 FROM audit WHERE session_id=? AND action='Sent the quote'", (sid,))
    assert not _rows(A, "SELECT 1 FROM deleted_sessions")
    page = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    sessions_part = page[page.index('id="sessions"'):page.index('+ New inquiry for')]
    assert "Harbor lights" not in sessions_part
    assert "Archived sessions (1)" in page and "Unarchive" in page
    assert "Quillfeather" not in c.get("/", environ_base=E).get_data(as_text=True)
    c.post(f"/session/{sid}/unarchive", data={"back": f"/client/{hid}"}, environ_base=E)
    assert _rows(A, "SELECT archived FROM sessions WHERE id=?", (sid,)) == [{"archived": None}]

def test_an_archived_session_is_read_only_and_its_documents_are_found_by_number(install):
    A, c = install
    hid = _client(A)
    sid = _session(A, hid, stage="booked", title="Harbor lights")
    _run(A, "INSERT INTO doc_numbers (session_id, kind, number, issued) VALUES (?, 'I', 'INV-2026-0042', '2026-11-03')", (sid,))
    c.post(f"/session/{sid}/delete", environ_base=E)
    r = c.post(f"/session/{sid}/stage", data={"stage": "lost"}, environ_base=E)
    assert r.status_code == 302
    assert _rows(A, "SELECT stage FROM sessions WHERE id=?", (sid,)) == [{"stage": "booked"}]
    r = c.get("/search?q=INV-2026-0042", environ_base=E)
    assert r.status_code == 302 and f"s={sid}" in r.headers["Location"]
    page = c.get(r.headers["Location"], environ_base=E).get_data(as_text=True)
    assert 'id="archived-note"' in page and "Unarchive" in page

def test_delete_all_lost_sessions_lists_first_and_skips_any_with_something_official(install):
    A, c = install
    hid = _client(A)
    junk = _session(A, hid, stage="lost", title="Test junk")
    paid = _session(A, hid, stage="lost", title="Paid once")
    live = _session(A, hid, stage="booked", title="Still on")
    _run(A, "INSERT INTO payments (session_id, kind, amount, received) VALUES (?, 'deposit', 20, '2026-11-01')", (paid,))
    page = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    assert "Delete all Lost sessions (1)" in page
    go_ = page[page.index('id="lost-go"'):page.index('id="lost-kept"')]
    assert "Test junk" in go_ and "Paid once" not in go_
    assert "Paid once" in page[page.index('id="lost-kept"'):]
    c.post(f"/client/{hid}/delete-lost", environ_base=E)
    assert [r_["session_id"] for r_ in _rows(A, "SELECT session_id FROM deleted_sessions")] == [junk]
    assert {r_["id"] for r_ in _rows(A, "SELECT id FROM sessions")} == {paid, live}
    line = _rows(A, "SELECT note FROM audit WHERE action='Deleted 1 Lost session'")
    assert line and "Kept" in line[0]["note"] and "Quillfeather" not in line[0]["note"]

def test_remove_history_of_deleted_sessions_takes_only_orphan_lines(install):
    A, c = install
    hid = _client(A)
    cur = _session(A, hid, stage="booked", title="Current one")
    _line(A, hid, cur, "Booked it")
    _line(A, hid, None, "Changed the address")
    _line(A, hid, 77, "Sent the quote")
    _line(A, hid, 77, "Deleted the Family session (Nov 1, 2026)", "Issued documents kept in History: INV-2026-0007")
    page = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    assert "Remove History of deleted sessions (2 entries)" in page
    c.post(f"/client/{hid}/history/deleted-sessions", data={"back": f"/client/{hid}"}, environ_base=E)
    assert _rows(A, "SELECT 1 FROM sessions WHERE id=?", (cur,))
    assert _rows(A, "SELECT 1 FROM audit WHERE session_id=? AND action='Booked it'", (cur,))
    assert _rows(A, "SELECT 1 FROM audit WHERE session_id IS NULL AND action='Changed the address'")
    assert not _rows(A, "SELECT 1 FROM audit WHERE session_id=77")
    left = _rows(A, "SELECT * FROM audit WHERE action LIKE 'Removed 2 History entries%'")
    assert len(left) == 1 and left[0]["session_id"] is None and "INV-2026-0007" in left[0]["note"]
    page = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    assert "No History entries of deleted sessions" in page

def test_reset_client_archives_official_sessions_deletes_the_rest_and_keeps_the_client(install):
    A, c = install
    hid = _client(A)
    plain = _session(A, hid, title="Plain one")
    paid = _session(A, hid, stage="booked", title="Paid one")
    _run(A, "INSERT INTO payments (session_id, kind, amount, received) VALUES (?, 'deposit', 100, '2026-11-01')", (paid,))
    _line(A, hid, plain, "Sent the quote")
    _line(A, hid, 55, "Old line of a session deleted before")
    page = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    lst = page[page.index('id="reset-list"'):]
    assert "Paid one" in lst and "archived, not deleted" in lst and "Plain one" in lst and "1 History entry" in lst
    c.post(f"/client/{hid}/reset", data={"confirm": "nope"}, environ_base=E)
    assert _rows(A, "SELECT 1 FROM sessions WHERE id=?", (plain,))
    c.post(f"/client/{hid}/reset", data={"confirm": "RESET"}, environ_base=E)
    assert _rows(A, "SELECT name FROM households WHERE id=?", (hid,)) == [{"name": "Quillfeather"}]
    assert _rows(A, "SELECT email FROM people WHERE household_id=?", (hid,)) == [{"email": "q@example.com"}]
    assert not _rows(A, "SELECT 1 FROM sessions WHERE id=?", (plain,))
    assert _rows(A, "SELECT archived FROM sessions WHERE id=?", (paid,))[0]["archived"]
    assert not _rows(A, "SELECT 1 FROM audit WHERE session_id IN (?, 55)", (plain,))
    reset = _rows(A, "SELECT * FROM audit WHERE action='Client reset'")
    assert len(reset) == 1 and reset[0]["session_id"] is None and "Quillfeather" not in reset[0]["note"]

def test_purge_is_labeled_purge_and_takes_archived_and_recently_deleted_sessions(install):
    A, c = install
    hid = _client(A)
    plain = _session(A, hid, title="Plain one")
    paid = _session(A, hid, stage="booked", title="Paid one")
    _run(A, "INSERT INTO payments (session_id, kind, amount, received) VALUES (?, 'deposit', 100, '2026-11-01')", (paid,))
    c.post(f"/session/{plain}/delete", environ_base=E)
    c.post(f"/session/{paid}/delete", environ_base=E)
    page = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    assert "Purge this client" in page and "Delete this client" not in page and "type PURGE" in page
    stays = page[page.index('id="purge-stays"'):]
    assert "no name" in stays and "overhead" in stays and "never used again" in stays
    c.post(f"/client/{hid}/delete", data={"confirm": "DELETE THEM"}, environ_base=E)
    assert _rows(A, "SELECT 1 FROM households WHERE id=?", (hid,))
    c.post(f"/client/{hid}/delete", data={"confirm": "purge"}, environ_base=E)
    assert not _rows(A, "SELECT 1 FROM households WHERE id=?", (hid,))
    assert not _rows(A, "SELECT 1 FROM sessions") and not _rows(A, "SELECT 1 FROM deleted_sessions")
    assert [r_["amount"] for r_ in _rows(A, "SELECT amount FROM books")] == [100]
    assert _rows(A, "SELECT 1 FROM audit WHERE action='Purged a client record and everything about it'")

