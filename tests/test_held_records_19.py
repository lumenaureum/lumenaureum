import os
import sys
from datetime import date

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
    yield A, c
    A.hooks.held_records.clear()
    A.hooks.document_actions.clear()

def _run(A, sql, args=()):
    con = A.connect()
    try:
        n = con.execute(sql, args).lastrowid
        con.commit()
        return n
    finally:
        con.close()

def _rows(A, sql, args=()):
    con = A.connect()
    try:
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()

def _client(A):
    hid = _run(A, "INSERT INTO households (name) VALUES ('Quillfeather')")
    s1 = _run(A, "INSERT INTO sessions (household_id, type, stage, title) VALUES (?, 'family', 'booked', 'Kept one')", (hid,))
    s2 = _run(A, "INSERT INTO sessions (household_id, type, stage, title) VALUES (?, 'family', 'inquiry', 'Plain one')", (hid,))
    return hid, s1, s2

def _official(A, sid):
    with A.app.app_context():
        return A.official_records(sid)

def _held(A, sids):
    with A.app.app_context():
        return A.held_records(sids)

def _holds(A, sid):
    A.hooks.held_records.append(lambda s_: [dict(what="a record kept by a plugin", verb="Download the kept record",
                                                 href=f"/kept/{s_}.zip")] if s_ == sid else [])

def test_no_plugin_answering_changes_nothing(install):
    A, c = install
    hid, s1, s2 = _client(A)
    assert _official(A, s1) == [] and _held(A, [s1, s2]) == []
    page = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    assert 'id="purge-held"' not in page
    c.post(f"/session/{s2}/delete", environ_base=E)
    assert not _rows(A, "SELECT 1 FROM sessions WHERE id=?", (s2,))

def test_a_held_record_makes_the_session_official_and_purge_offers_its_download(install):
    A, c = install
    hid, s1, s2 = _client(A)
    _holds(A, s1)
    assert _official(A, s1) == ["a record kept by a plugin"] and _official(A, s2) == []
    c.post(f"/session/{s1}/delete", environ_base=E)
    assert _rows(A, "SELECT archived FROM sessions WHERE id=?", (s1,)) == [{"archived": DAY.isoformat()}]
    page = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    held = page[page.index('id="purge-held"'):page.index('id="purge-stays"')]
    assert "Download these first" in held and 'href="/kept/%d.zip"' % s1 in held and "Download the kept record" in held

    c.post(f"/session/{s1}/unarchive", data={"back": f"/client/{hid}"}, environ_base=E)
    c.post(f"/client/{hid}/reset", data={"confirm": "RESET"}, environ_base=E)
    assert _rows(A, "SELECT archived FROM sessions WHERE id=?", (s1,)) == [{"archived": DAY.isoformat()}]
    assert not _rows(A, "SELECT 1 FROM sessions WHERE id=?", (s2,))

    c.post(f"/client/{hid}/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert not _rows(A, "SELECT 1 FROM sessions") and not _rows(A, "SELECT 1 FROM households WHERE id=?", (hid,))

def test_a_failing_hook_never_stops_a_page(install):
    A, c = install
    hid, s1, _s2 = _client(A)

    def broken(sid):
        raise RuntimeError("no")
    A.hooks.held_records.append(broken)
    A.hooks.held_records.append(lambda sid: [dict(verb="no what"), "not a dict"])
    assert _official(A, s1) == []
    assert c.get(f"/client/{hid}", environ_base=E).status_code == 200

def test_a_document_row_shows_the_links_a_plugin_adds(install):
    A, c = install
    hid, s1, _s2 = _client(A)
    did = _run(A, "INSERT INTO documents (session_id, kind, status) VALUES (?, 'agreement', 'signed')", (s1,))
    A.hooks.document_actions.append(lambda d_: [dict(verb="Download the kept copy", href=f"/kept/{d_['id']}.zip"),
                                                 dict(verb="Elsewhere", href="https://example.com/x")])
    A.hooks.document_actions.append(lambda d_: 1 / 0)
    page = c.get(f"/session/{s1}/edit", environ_base=E).get_data(as_text=True)
    row = page[page.index(f'id="doc-{did}"'):]
    row = row[:row.index("</form>", row.index("Signed on"))]
    assert 'href="/kept/%d.zip"' % did in row and "Download the kept copy" in row
    assert "example.com" not in page

def test_the_session_link_purposes_are_in_every_library():

    import re
    import sealed as S
    assert S.PURPOSES["reply"] == S.Purpose(7, S.STUDIO_LINK, 16384, "s")
    assert S.PURPOSES["receipt"] == S.Purpose(8, S.STUDIO, 2048, "")
    assert len({p.code for p in S.PURPOSES.values()}) == len(S.PURPOSES)
    js = open(os.path.join(ROOT, "plugins", "sealed_assets", "sealed.js")).read()
    assert 'reply: Object.freeze({ code: 7, mode: 3, max: 16384, kinds: "s" })' in js
    assert 'receipt: Object.freeze({ code: 8, mode: 2, max: 2048, kinds: "" })' in js
    php = open(os.path.join(ROOT, "plugins", "sealed_assets", "sealed.php")).read()
    assert re.search(r"'reply' => \[7, 3, 16384, 's'\], 'receipt' => \[8, 2, 2048, ''\]", php)

