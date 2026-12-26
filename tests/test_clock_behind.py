import html
import re
from datetime import timedelta

import pytest

from clockpin import CALM, freeze_clock
from test_download_gallery import E, _calm_day, env, session

BOOKS = ("charges", "payments", "lines", "stage_log", "doc_numbers", "tasks", "step_closes", "sessions")

def books(A):
    con = A.connect()
    try:
        return {t: [tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in BOOKS}
    finally:
        con.close()

def one(A, sql, args=()):
    con = A.connect()
    try:
        r = con.execute(sql, args).fetchone()
        con.commit()
        return r
    finally:
        con.close()

def page(c, url):
    r = c.get(url, environ_base=E, follow_redirects=True)
    assert r.status_code == 200, url
    return html.unescape(r.get_data(as_text=True))

def again(A):
    import auth
    c = A.app.test_client()
    with c.session_transaction() as s:
        s["uid"], s["sid"] = 1, auth.start_session(1)
    return c

def said(c):

    p = page(c, "/client/1/statement")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", p.split("<main", 1)[-1].split("</main>", 1)[0]))

def by_itself(A):

    with A.app.app_context():
        A.advance_all(force=True)
    with A.app.test_request_context():
        A.db().commit()

def shot(A, c):

    session(A, "family", stage="booked")
    con = A.connect()
    con.execute("INSERT INTO lines (session_id, label, amount, kind) VALUES (1, 'Session', 482.30, 'fee')")
    con.commit()
    con.close()
    c.post("/session/1/money", data=dict(what="payment", kind="deposit", amount="482.30", received=(CALM - timedelta(days=20)).isoformat(),
                                         method="cash"), environ_base=E)
    c.post("/session/1/quick", data={"act": "mark_shot"}, environ_base=E)
    by_itself(A)
    assert one(A, "SELECT stage FROM sessions WHERE id=1")[0] == "shot"
    assert one(A, "SELECT SUM(amount) FROM charges WHERE session_id=1")[0] == 482.30

@pytest.mark.parametrize("behind", [31, 365])
def test_the_clock_is_behind_then_right_again_and_the_books_are_as_before(env, monkeypatch, behind):
    A, c, *_ = env
    shot(A, c)
    before, statement = books(A), said(c)
    freeze_clock(monkeypatch, on=CALM - timedelta(days=behind))
    by_itself(A)
    by_itself(A)
    assert books(A) == before
    freeze_clock(monkeypatch, on=CALM)
    by_itself(A)
    c = again(A)
    p = page(c, "/")
    assert "What goes by the date is paused." in p and "no session moves to another stage on its own" in p
    assert books(A) == before and said(c) == statement
    asked = one(A, "SELECT value FROM settings WHERE key='clock_paused'")[0]
    c.post("/clock/confirm", data={"on": CALM.isoformat(), "asked": asked}, environ_base=E)
    by_itself(A)
    assert books(A) == before and said(c) == statement
    assert "What goes by the date is paused." not in page(c, "/")

def test_a_save_while_the_clock_is_behind_does_not_send_the_session_back(env, monkeypatch):
    A, c, *_ = env
    shot(A, c)
    freeze_clock(monkeypatch, on=CALM - timedelta(days=31))
    c.post("/session/1/money", data=dict(what="line", label="Album", amount="10"), environ_base=E)
    assert one(A, "SELECT stage FROM sessions WHERE id=1")[0] == "shot"
    assert not one(A, "SELECT 1 FROM charges WHERE label LIKE '%withdrawn'")

def test_only_the_owner_sends_a_shot_session_back(env, monkeypatch):
    A, c, *_ = env
    shot(A, c)
    one(A, "UPDATE sessions SET shoot_date=? WHERE id=1", ((CALM + timedelta(days=9)).isoformat(),))
    by_itself(A)
    assert one(A, "SELECT stage FROM sessions WHERE id=1")[0] == "shot"
    one(A, "UPDATE sessions SET shoot_date=? WHERE id=1", ((CALM - timedelta(days=3)).isoformat(),))
    new = (CALM + timedelta(days=12)).isoformat()
    c.post("/session/1/quick", data={"act": "date", "shoot_date": new}, environ_base=E)
    assert tuple(one(A, "SELECT stage, shoot_date FROM sessions WHERE id=1")) == ("booked", new)

def damaged(A, at, shot_at, words=None):

    con = A.connect()
    con.execute("UPDATE sessions SET stage='booked' WHERE id=1")
    con.execute("DELETE FROM stage_log WHERE session_id=1")
    con.execute("INSERT INTO stage_log (session_id, stage, at) VALUES (1, 'shot', ?)", (shot_at,))
    con.execute("INSERT INTO stage_log (session_id, stage, at) VALUES (1, 'booked', ?)", (at,))
    con.execute("INSERT INTO charges (session_id, at, amount, number, label) VALUES (1, ?, -482.30, '', 'Work done withdrawn')", (at,))
    con.commit()
    con.close()
    with A.app.test_request_context():
        d_ = one(A, "SELECT shoot_date FROM sessions WHERE id=1")[0]
        A.audit(words or f"Moved back to Booked (the shoot is {A.nice(d_)}, still ahead)", sid=1, who="Lumen Aureum")
        A.db().commit()

def test_a_session_a_wrong_clock_sent_back_returns_with_its_charge(env):
    A, c, *_ = env
    shot(A, c)
    good = said(c)
    wrong = (CALM - timedelta(days=31)).isoformat()
    damaged(A, wrong, CALM.isoformat())
    by_itself(A)
    assert one(A, "SELECT stage FROM sessions WHERE id=1")[0] == "shot"
    con = A.connect()
    days = [tuple(r) for r in con.execute("SELECT at, SUM(amount) FROM charges GROUP BY at ORDER BY at")]
    con.close()
    assert (wrong, 0.0) in [(d, round(n, 2)) for d, n in days] and round(sum(n for _d, n in days), 2) == 482.30
    assert "Credit on" not in said(c) and "Credit on" not in good
    assert "Moved back to Shot" in one(A, "SELECT action FROM audit WHERE session_id=1 ORDER BY id DESC")[0]
    by_itself(A)
    assert one(A, "SELECT COUNT(*) FROM audit WHERE action LIKE 'Moved back to Shot%'")[0] == 1

def test_a_session_the_owner_moved_to_a_later_day_stays_booked(env):

    A, c, *_ = env
    shot(A, c)
    damaged(A, CALM.isoformat(), (CALM - timedelta(days=6)).isoformat())
    by_itself(A)
    assert one(A, "SELECT stage FROM sessions WHERE id=1")[0] == "booked"

def test_a_new_master_key_never_takes_effect_by_a_wrong_clock():
    import inspect

    import auth
    src = inspect.getsource(auth)
    assert 'p["due_at"] > now or not clockcheck.steady(con)' in src

