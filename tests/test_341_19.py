import ast
import os
import sys
import time as _time
from datetime import date, datetime, time, timedelta, timezone

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clockpin import NEW_YORK, freeze_clock
from test_user_testing_fixes import E, _app, _new, _q

DAY = date(2026, 11, 3)
LATE = time(23, 30)
UTC_STAMP = datetime.combine(DAY, LATE, tzinfo=NEW_YORK).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    _time.tzset()
    freeze_clock(monkeypatch, on=DAY, at=LATE)
    A, c = _app(tmp_path, monkeypatch)
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('timezone', 'America/New_York')")
    con.commit(); con.close()
    A.apply_settings()
    return A, c

def test_the_pin_is_a_day_neither_sqlite_clock_shows(studio):
    A, _c = studio
    assert A.today() == DAY and UTC_STAMP.startswith((DAY + timedelta(days=1)).isoformat())
    real = _q(A, "SELECT date('now','localtime'), date('now')")[0]
    assert DAY.isoformat() not in tuple(real)

def test_a_stage_move_and_its_log_are_dated_by_the_studio_day(studio):
    A, c = studio
    sid = _new(A, c, "family", subject_name="Ava")
    assert _q(A, "SELECT at FROM stage_log WHERE session_id=? AND stage='inquiry'", (sid,))[0][0] == DAY.isoformat()
    c.post(f"/session/{sid}/stage", data={"stage": "booked"}, environ_base=E)
    assert _q(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0][0] == "booked"
    assert _q(A, "SELECT at FROM stage_log WHERE session_id=? AND stage='booked'", (sid,))[0][0] == DAY.isoformat()
    created, changed = _q(A, "SELECT created, stage_changed FROM sessions WHERE id=?", (sid,))[0]
    assert created.startswith(f"{DAY.isoformat()} 23:30") and changed.startswith(f"{DAY.isoformat()} 23:30")

def test_a_closed_step_is_dated_by_the_studio_day_and_again_when_closed_again(studio):
    A, c = studio
    sid = _new(A, c, "family", subject_name="Ava")
    c.post("/close", data={"sid": str(sid), "step": "logged", "outcome": "na"}, environ_base=E)
    got = _q(A, "SELECT outcome, at FROM step_closes WHERE session_id=? AND step='logged'", (sid,))
    assert tuple(got[0]) == ("na", DAY.isoformat())
    con = A.connect()
    con.execute("UPDATE step_closes SET at='2026-01-05' WHERE session_id=? AND step='logged'", (sid,))
    con.commit(); con.close()
    c.post("/close", data={"sid": str(sid), "step": "logged", "outcome": "done"}, environ_base=E)
    got = _q(A, "SELECT outcome, at FROM step_closes WHERE session_id=? AND step='logged'", (sid,))
    assert tuple(got[0]) == ("done", DAY.isoformat())

def test_a_new_client_keeps_utc_from_the_app_clock(studio):
    A, c = studio
    c.post("/contact/new", data={"contact_name": "Sam Rowan", "household_name": "Rowan"}, environ_base=E)
    got = _q(A, "SELECT created FROM households WHERE name='Rowan'")
    assert got and got[0][0] == UTC_STAMP

def test_upcoming_shoots_follow_the_studio_day(studio):
    A, c = studio
    today_ = _new(A, c, "family", subject_name="Ava", shoot_date=DAY.isoformat())
    yesterday = _new(A, c, "family", subject_name="Ava", shoot_date=(DAY - timedelta(days=1)).isoformat())
    with A.app.test_request_context():
        ids = {r_["s"]["id"] for r_ in A.session_rows(A.VIEWS["upcoming"][1])}
    assert today_ in ids and yesterday not in ids

def test_older_rows_written_by_the_database_clock_still_read(studio):

    A, c = studio
    con = A.connect()
    con.execute("INSERT INTO households (name, created) VALUES ('Older', '2026-01-02 03:04:05')")
    con.commit(); con.close()
    page = c.get("/clients", environ_base=E)
    assert page.status_code == 200 and b"Older" in page.data

def test_a_studio_from_before_keeps_its_days_and_dates_new_ones_by_the_app_clock(tmp_path, monkeypatch):

    import test_upgrade_from_181 as U
    A, c = U._open(tmp_path, monkeypatch)
    freeze_clock(monkeypatch)
    import auth
    c.post("/login", data=dict(email="owner@example.com", password=U.PASSWORD), environ_base=U.E)
    c.post("/login/2fa", data=dict(code=auth.totp(U.TOTP_SECRET, at=_time.time() + 30)), environ_base=U.E)
    assert c.get("/", environ_base=U.E).status_code == 200
    sid = _q(A, "SELECT id FROM sessions WHERE title='418 Pine Street'")[0][0]
    rows = lambda t_: [tuple(r_) for r_ in _q(A, f"SELECT * FROM {t_} ORDER BY rowid")]
    before = {t_: rows(t_) for t_ in ("stage_log", "step_closes", "households")}
    assert before["stage_log"] and before["households"]
    c.post("/close", data={"sid": str(sid), "step": "logged", "outcome": "na"}, environ_base=U.E)
    assert rows("stage_log") == before["stage_log"] and rows("households") == before["households"]
    others = [r_ for r_ in rows("step_closes") if (r_[0], r_[1]) != (sid, "logged")]
    assert others == [r_ for r_ in before["step_closes"] if (r_[0], r_[1]) != (sid, "logged")]
    got = _q(A, "SELECT at FROM step_closes WHERE session_id=? AND step='logged'", (sid,))
    assert got and got[0][0] == A.today().isoformat()

DB_CLOCK = ("date('now'", "datetime('now'", "julianday('now'", "strftime('%", "CURRENT_TIMESTAMP", "CURRENT_DATE",
            "CURRENT_TIME")

def _shipped_sources():

    for name in sorted(os.listdir(ROOT)):
        if name.endswith(".py"):
            yield os.path.join(ROOT, name)
    for sub in ("plugins", "vault"):
        for base, dirs, files in os.walk(os.path.join(ROOT, sub)):
            dirs[:] = [d_ for d_ in dirs if not d_.startswith((".", "__"))]
            yield from (os.path.join(base, f_) for f_ in sorted(files) if f_.endswith(".py"))

def _uses(text):

    t_ = " ".join(text.split())
    for d_ in ("DEFAULT CURRENT_TIMESTAMP", "DEFAULT (date('now','localtime'))"):
        t_ = t_.replace(d_, "")
    return [w_ for w_ in DB_CLOCK if w_ in t_ and (w_ != "strftime('%" or "'now'" in t_)]

def test_no_app_sql_reads_the_database_clock():
    found = []
    for path in _shipped_sources():
        tree = ast.parse(open(path, encoding="utf-8").read())
        docs = {id(n_.body[0].value) for n_ in ast.walk(tree)
                if isinstance(n_, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n_.body
                and isinstance(n_.body[0], ast.Expr) and isinstance(n_.body[0].value, ast.Constant)}
        for n_ in ast.walk(tree):
            if isinstance(n_, ast.Constant) and isinstance(n_.value, str) and id(n_) not in docs and _uses(n_.value):
                found.append(f"{os.path.relpath(path, ROOT)}:{n_.lineno}: {_uses(n_.value)}")
    assert not found, "write the day from the app's clock (today(), now_local(), now_utc()):\n" + "\n".join(found)

