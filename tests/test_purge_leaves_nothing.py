import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, sql

@pytest.fixture
def studio(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    sid = new_session(A, "family", "booked", shoot_date=day(14))
    return A, c, sid, one(A, "SELECT household_id FROM sessions WHERE id=?", (sid,))[0]

def as_a_job(A, fn):

    out = []

    def work():
        with A.app.app_context():
            out.append(fn())
    t = threading.Thread(target=work)
    t.start()
    t.join(60)
    return out[0]

def test_what_a_plugin_asks_of_the_documents_never_ends_the_purges_save(studio, monkeypatch):
    A, _c, sid, hid = studio
    sql(A, "INSERT INTO payments (session_id, amount, received, method) VALUES (?, 300, '2026-12-01', 'Check')", (sid,))
    seen = []

    def forgets(sids, hid_):
        seen.append((A.DOCUMENTS_API.of_client(hid_), A.DOCUMENTS_API.signable(), A.g.get("tx")))
    monkeypatch.setitem(A.hooks.on, "records_deleted", A.hooks.on["records_deleted"] + [forgets])
    as_a_job(A, lambda: A._delete_client(hid, one(A, "SELECT created FROM households WHERE id=?", (hid,))[0]))
    assert seen and seen[0][2] is True and not one(A, "SELECT 1 FROM households WHERE id=?", (hid,))
    assert one(A, "SELECT SUM(amount) FROM books")[0] == 300

def test_of_client_finds_their_documents_on_other_sessions_too(studio):
    A, _c, sid, hid = studio
    sql(A, "INSERT INTO households (id, name) VALUES (77, 'Casey Lee')")
    sql(A, "INSERT INTO people (id, household_id, name, role) VALUES (770, 77, 'Casey Lee', 'adult')")
    sql(A, "INSERT INTO documents (id, session_id, kind, about_person) VALUES (900, ?, 'second_shooter', 770)", (sid,))
    assert as_a_job(A, lambda: A.DOCUMENTS_API.of_client(77)) == [900]
    assert 900 in as_a_job(A, lambda: A.DOCUMENTS_API.of_client(hid))

def test_plugins_say_what_is_online_before_and_take_it_down_after(studio, monkeypatch):
    A, c, sid, hid = studio
    sql(A, "INSERT INTO deleted_sessions (session_id, household_id, created, deleted_at, destroy_on, what, data) "
           "VALUES (555, ?, '', '2026-12-01', '2099-01-01', 'A session', '{\"rows\": {}}')", (hid,))
    asked, gone = [], []
    monkeypatch.setattr(A.hooks, "client_purging", [lambda sids, h: asked.append((set(sids), h)) or "Two ducks are online."])
    monkeypatch.setattr(A.hooks, "sessions_deleted", [lambda sids: gone.append(set(sids)) or "The ducks came down."])
    page = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    assert "Two ducks are online." in page[page.index('id="purge-what"'):page.index('id="confirm-del"')]
    assert asked[-1] == ({sid, 555}, hid)
    monkeypatch.setitem(A.app.config, "gallery_take_down", lambda sid_: ["an-earlier-host"])
    import jobs
    r = c.post(f"/client/{hid}/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert r.location.endswith("/clients")
    said = jobs.JOBS[f"client-delete:{hid}"]["message"]
    assert gone == [{sid, 555}] and "The ducks came down." in said
    assert "1 old gallery copy could not be taken off a web host yet. Lumen Aureum tries it again at every check." in said
    assert one(A, "SELECT COUNT(*) FROM audit WHERE action LIKE 'After a client was purged: 1 old gallery copy could%'")[0] == 1

@pytest.mark.parametrize("path", ["/", "/clients"])
@pytest.mark.parametrize("read", [3, 4, 8, 15, 30, 60])
def test_a_purge_while_a_page_is_drawn_is_never_not_found(studio, monkeypatch, path, read):

    A, c, _sid, hid = studio
    real, reads = A.q, []

    def q(*a, **k):
        reads.append(1)
        if len(reads) == read:
            sql(A, "DELETE FROM households WHERE id=?", (hid,))
        return real(*a, **k)
    monkeypatch.setattr(A, "q", q)
    r = c.get(path, environ_base=E)
    assert len(reads) >= read or path == "/clients"
    assert r.status_code == 200

def test_a_reset_keeps_a_plugins_list_of_what_is_still_to_come_down(studio, monkeypatch):
    A, _c, _sid, _hid = studio
    monkeypatch.setattr("vault.backup.sealed_backup", lambda *a, **k: ["x"])
    sql(A, "CREATE TABLE ducks (link_id TEXT)")
    sql(A, "INSERT INTO ducks VALUES ('s-1')")
    sql(A, "INSERT INTO link_owners (link_id, plugin, created) VALUES ('s-1', 'ducks', '2026-12-01')")
    hook = dict(count=lambda: 1, take_down=lambda job: (0, 1), keep=("ducks",))
    monkeypatch.setattr(A.hooks, "reset_pages", [hook])
    as_a_job(A, lambda: A._reset_work({}, True))
    assert one(A, "SELECT COUNT(*) FROM ducks")[0] == 1 == one(A, "SELECT COUNT(*) FROM link_owners")[0]
    assert not one(A, "SELECT 1 FROM households")
    as_a_job(A, lambda: A._reset_work({}, False))
    assert one(A, "SELECT COUNT(*) FROM ducks")[0] == 0

