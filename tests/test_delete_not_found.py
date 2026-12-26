import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, sql

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def drawn(A, c, monkeypatch, path, gone, start):

    real, state = A.q, dict(n=0, at=0)

    def q(*a, **k):
        state["n"] += 1
        if state["n"] == state["at"]:
            gone()
        return real(*a, **k)
    monkeypatch.setattr(A, "q", q)
    out, at = [], 0
    while True:
        at += 1
        start()
        state.update(n=0, at=at)
        r = c.get(path, environ_base=E)
        if state["n"] < at:
            return out
        out.append((at, r.status_code))

@pytest.mark.parametrize("others", [0, 1])
@pytest.mark.parametrize("path", ["/client/1", "/c/1"])
def test_a_client_page_drawn_while_a_session_goes_is_never_not_found(studio, monkeypatch, path, others):
    A, c = studio
    if others:
        new_session(A, "family", "booked", shoot_date=day(30))
    sid = []
    seen = drawn(A, c, monkeypatch, path, lambda: sql(A, "DELETE FROM sessions WHERE id=?", (sid[-1],)),
                 lambda: (sid and sql(A, "DELETE FROM sessions WHERE id=?", (sid[-1],)),
                          sid.append(new_session(A, "family", "booked", shoot_date=day(14)))))
    assert len(seen) > 20 and {n: at for at, n in seen if n not in (200, 302)} == {}

def test_an_event_page_drawn_while_a_session_goes(studio, monkeypatch):
    A, c = studio
    sql(A, "INSERT INTO events (id, name, date) VALUES (7, 'Duck race', '2027-05-01')")
    sid = []
    seen = drawn(A, c, monkeypatch, "/event/7", lambda: sql(A, "DELETE FROM sessions WHERE id=?", (sid[-1],)),
                 lambda: (sid.append(new_session(A, "family", "booked", shoot_date=day(14))),
                          sql(A, "UPDATE sessions SET event_id=7 WHERE id=?", (sid[-1],))))
    assert len(seen) > 5 and {n: at for at, n in seen if n != 200} == {}

def test_what_the_owner_is_told_is_kept(studio, monkeypatch):

    A, c = studio
    for gone, path, ends in (("sessions", "/client/1", "/client/1"), ("sessions", "/c/1", "/client/1"), ("households", "/client/1", "/clients")):
        sid = new_session(A, "family", "booked", shoot_date=day(14))
        done = []

        def late(real, gone=gone, done=done, sid=sid):
            def f(s_):
                if not done:
                    done.append(1)
                    sql(A, f"DELETE FROM {gone} WHERE id=?", (sid if gone == "sessions" else 1,))
                return real(s_)
            return f
        if path == "/c/1":
            monkeypatch.setattr(A, "workflow", late(A.workflow))
        else:
            monkeypatch.setitem(A.app.jinja_env.globals, "booked_hint", late(A.booked_hint))
        with c.session_transaction() as s:
            s["notice"] = "Deleting a duck."
        r = c.get(path, environ_base=E, follow_redirects=True)
        assert done and r.status_code == 200 and r.request.path == ends and b"Deleting a duck." in r.data

@pytest.mark.parametrize("path", ["/client/99", "/c/99", "/event/99"])
def test_an_address_that_never_was_is_still_not_found(studio, path):
    A, c = studio
    assert c.get(path, environ_base=E).status_code == 404
    with c.session_transaction() as s:
        assert "notice" not in s

@pytest.mark.parametrize("what", ["one", "reset", "lost"])
def test_the_page_after_a_delete_as_the_app_runs_it(studio, monkeypatch, what):

    A, c = studio
    monkeypatch.setenv("CRM_JOBS_ASYNC", "1")
    kept = new_session(A, "family", "booked", shoot_date=day(40))
    sql(A, "INSERT INTO payments (session_id, amount, received, method) VALUES (?, 300, '2026-12-01', 'Check')", (kept,))
    import jobs
    import time
    for _ in range(4):
        sid = new_session(A, "family", "lost" if what == "lost" else "booked", shoot_date=day(14))
        path, data = {"one": (f"/session/{sid}/delete", {}), "reset": ("/client/1/reset", {"confirm": "RESET"}),
                      "lost": ("/client/1/delete-lost", {})}[what]
        r = c.post(path, data=data, environ_base=E, follow_redirects=True)
        assert r.status_code == 200 and b"The progress shows at the bottom of the page." in r.data
        for _w in range(200):
            if not any(j["state"] == "running" for j in list(jobs.JOBS.values())):
                break
            time.sleep(0.05)
        assert not one(A, "SELECT 1 FROM sessions WHERE id=?", (sid,))
    assert one(A, "SELECT SUM(amount) FROM payments")[0] == 300

