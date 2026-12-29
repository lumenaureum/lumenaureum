import json
import os
import sys
import time
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import as_printed
import test_upgrade_from_190 as U
from test_decided_edge_cases import env, one, run
from clockpin import freeze_clock

E = {"REMOTE_ADDR": "127.0.0.1"}
TASK = "SELECT due, offset_days FROM tasks WHERE session_id=? AND title='Send retouched photos'"

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):
    freeze_clock(monkeypatch)

def do(A, fn):
    with A.app.test_request_context():
        A.db()
        out = fn()
        A.db().commit()
        return out

def shot(A, sid=1, days=-3, type_="family", stage="delivered"):
    day = (A.today() + timedelta(days=days)).isoformat()
    run(A, "INSERT OR IGNORE INTO households (id, name) VALUES (1, 'Morgan')")

    run(A, """INSERT INTO sessions (id, household_id, type, stage, shoot_date, delivery_method, stage_changed)
              VALUES (?, 1, ?, ?, ?, 'link', ?)""", (sid, type_, stage, day, A.today().isoformat()))
    do(A, lambda: A.sync_workflow_tasks(sid))
    return day

def promised(A, day, stype="family"):
    return do(A, lambda: A.delivery_date(day, stype))

def test_the_retouching_waits_for_the_picks_then_is_due_when_the_photos_are_promised(env):
    A, c = env
    shot(A)
    on = A.C.galleries_on
    A.C.galleries_on = lambda: True
    try:
        do(A, lambda: A.date_retouching(1))
        assert tuple(one(A, TASK, (1,))) == (None, None)
        row = next(a for a in do(A, lambda: A.build_actions(1)) if a["what"].startswith("Send retouched") or "retouched" in a["what"])
        assert row["wait"] == "After their picks" and "after the client's picks arrive." in row["detail"] and row["when"] is None
        c.post("/session/1/quick", data={"act": "favorites", "retouch_picks": "IMG_1.jpg: warmer"}, environ_base=E)
        due = promised(A, A.today().isoformat())
        assert one(A, TASK, (1,))[0] == due and do(A, lambda: A.photos_due(1)) == due
        row = next(a for a in do(A, lambda: A.build_actions(1)) if a["what"].startswith("Retouch 1 photo"))
        assert row["when"] == due

        assert do(A, lambda: A.balance_due_date(A.setting("x", None) or one(A, "SELECT shoot_date FROM sessions WHERE id=1")[0],
                                                "family", sid=1)) == due

        do(A, lambda: A.sync_workflow_tasks(1))
        do(A, lambda: A.advance(1))
        assert one(A, TASK, (1,))[0] == due
    finally:
        A.C.galleries_on = on

def test_the_day_is_when_the_picks_arrived_not_when_the_app_looked(env):
    A, c = env
    shot(A, days=-20)
    came = (A.today() - timedelta(days=5)).isoformat()
    run(A, "UPDATE sessions SET retouch_picks='IMG_1.jpg' WHERE id=1")
    run(A, "INSERT INTO audit (at, household_id, session_id, action) VALUES (?, 1, 1, 'Picks received from the gallery: 1 to retouch, 0 ...')",
        (came + " 23:50:00",))
    do(A, lambda: A.date_retouching(1))
    assert one(A, TASK, (1,))[0] == promised(A, came)

def test_a_type_nobody_picks_for_counts_from_the_shoot(env):
    A, c = env
    types = [dict(t, steps={"delivered": [["auto", "first_visit"], ["do", "Send retouched photos", 28]]}) if t["key"] == "family" else t
             for t in A.C.TYPES]
    do(A, lambda: A._save_rules(TYPES=types))
    day = shot(A)
    assert tuple(one(A, TASK, (1,))) == (promised(A, day), None)

def test_days_the_owner_typed_for_the_step_stay(env):
    A, c = env
    types = [dict(t, steps={"delivered": [["auto", "favorites"], ["do", "Send retouched photos", 9]]}) if t["key"] == "family" else t
             for t in A.C.TYPES]
    do(A, lambda: A._save_rules(TYPES=types))
    day = shot(A, days=30)
    run(A, "UPDATE sessions SET retouch_picks='IMG_1.jpg' WHERE id=1")
    do(A, lambda: A.advance(1))
    from datetime import date
    assert tuple(one(A, TASK, (1,))) == ((date.fromisoformat(day) + timedelta(days=9)).isoformat(), 9)

def test_picks_from_before_the_update_with_no_day_on_record_keep_their_date(env):
    A, c = env
    shot(A)
    run(A, "UPDATE sessions SET retouch_picks='IMG_1.jpg' WHERE id=1")
    run(A, "UPDATE tasks SET due='2027-02-20', offset_days=28 WHERE session_id=1 AND title='Send retouched photos'")
    do(A, lambda: A.date_retouching(1))
    do(A, lambda: A.date_retouching(1))
    assert tuple(one(A, TASK, (1,))) == ("2027-02-20", None)

def test_a_new_studio_starts_with_the_new_number(env):
    A, c = env
    assert do(A, lambda: A.setting("kept_defaults")) == "{}"
    assert A.C.DELIVERY_DAYS == 15 == A.C.delivery_days("family") and A.C.delivery_words("family") == "15 business days"

def _studio_190(tmp_path, monkeypatch, rules=None, never=("DELIVERY_DAYS", "EVENT_DELIVERY_DAYS")):

    A, c = U._open_studio(tmp_path, monkeypatch)
    import datakey
    import db
    key = datakey.unwrap_password(U.PASSWORD, tmp_path / "keyring.json")
    con = db.connect(tmp_path / "crm.db", key=key)
    was = json.loads((con.execute("SELECT value FROM settings WHERE key='rules'").fetchone() or ["{}"])[0])
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('rules', ?)", (
        json.dumps({**{k: v for k, v in was.items() if k not in never}, **(rules or {})}),))
    con.commit()
    con.close()
    U._sign_in(A, c, time.time() + 30)
    return A, c

def test_a_studio_that_never_saved_the_number_keeps_the_14_it_lived_with(tmp_path, monkeypatch):
    A, c = _studio_190(tmp_path, monkeypatch)
    raw = json.loads(U._sql(A, "SELECT value FROM settings WHERE key='rules'")[0][0])
    assert "DELIVERY_DAYS" not in raw
    assert A.C.DELIVERY_DAYS == 14 and A.C.current_rules()["DELIVERY_DAYS"] == 14
    assert do(A, lambda: A.kept_defaults()) == {"DELIVERY_DAYS": 14, "EVENT_DELIVERY_DAYS": 21}

    want = json.loads((U.FIXTURE / "documents-1.9.0.json").read_text())
    got, real = [], A.html_pdf
    monkeypatch.setattr(A, "html_pdf", lambda html, name: (got.append(html), real(html, name))[1])
    urls = [u for u in want if u.endswith("/agreement.pdf")]
    assert "within 14 days of the session" in want[urls[0]]
    for url in urls:
        got.clear()
        assert c.get(url, environ_base=E).status_code == 200 and as_printed(got[0]) == as_printed(want[url]), url
    do(A, lambda: A._save_rules(RESCHEDULE_FEE=40))
    assert A.C.DELIVERY_DAYS == 14
    do(A, lambda: A._save_rules(DELIVERY_DAYS=21))
    assert A.C.DELIVERY_DAYS == 21

def test_a_studio_that_saved_its_number_keeps_that(tmp_path, monkeypatch):
    A, c = _studio_190(tmp_path, monkeypatch, rules={"DELIVERY_DAYS": 10})
    assert A.C.DELIVERY_DAYS == 10

def test_business_days_are_monday_to_friday_across_weekends_and_the_new_year():
    from datetime import date as D

    import config as C
    on = lambda d, n: C.days_after(d, n, "business")
    fri, sat, sun, mon = D(2027, 1, 8), D(2027, 1, 9), D(2027, 1, 10), D(2027, 1, 11)
    assert on(fri, 1) == on(sat, 1) == on(sun, 1) == mon and on(mon, 1) == D(2027, 1, 12)
    assert on(fri, 5) == on(sat, 5) == on(sun, 5) == D(2027, 1, 15) and on(mon, 5) == D(2027, 1, 18)
    assert on(D(2026, 12, 31), 1) == D(2027, 1, 1)
    assert on(D(2026, 12, 31), 15) == D(2027, 1, 21) and on(mon, 15) == D(2027, 2, 1)
    assert on(mon, 0) == mon and C.days_after(fri, 14) == D(2027, 1, 22) == C.days_after(fri, 14, "calendar")
    for start in (fri, sat, sun, mon, D(2026, 12, 31), D(2028, 2, 28)):
        day, n = start, 0
        while n < 40:
            day += timedelta(days=1)
            n += day.weekday() < 5
            if day.weekday() < 5:
                assert on(start, n) == day, (start, n)

def test_a_new_studio_promises_business_days_and_its_agreement_says_which(env):
    A, c = env
    assert (A.C.DELIVERY_DAYS, A.C.DELIVERY_UNIT, A.C.EVENT_DELIVERY_DAYS, A.C.EVENT_DELIVERY_UNIT) == (15, "business", 15, "business")
    day = shot(A)
    run(A, "INSERT INTO documents (session_id, kind, signer) VALUES (1, 'agreement', 'Alex Morgan')")
    text = c.get("/session/1/agreement", environ_base=E).get_data(as_text=True)
    assert "within 15 business days (Monday to Friday) of the session" in text and "business days days" not in text
    assert "ready within 15 business days (Monday to Friday) of the session" in dict(A.C.build_terms("family"))["Delivery"]
    from datetime import date
    assert do(A, lambda: A.balance_due_date(day, "family")) == A.C.days_after(date.fromisoformat(day), 15, "business").isoformat()

def test_a_types_own_number_keeps_its_own_unit(env):
    A, c = env
    c.post("/setup/shoot", data={"preset_weddings": "1", "preset_families": "1"}, environ_base=E)
    assert A.C.delivery_promise("wedding") == (40, "business") and A.C.delivery_promise("family") == (15, "business")
    c.post("/settings/type/family", data={"label": "Family", "minutes": "60", "delivery_days": "10", "delivery_unit": "calendar"}, environ_base=E)
    assert A.C.delivery_promise("family") == (10, "calendar") and A.C.delivery_words("family") == "10 days"
    c.post("/settings/type/family", data={"label": "Family", "minutes": "60", "delivery_days": "15", "delivery_unit": "business"}, environ_base=E)
    assert "delivery_days" not in next(t for t in A.C.TYPES if t["key"] == "family")["policy"]
    page = c.get("/setup/money", environ_base=E).get_data(as_text=True)
    assert '<option value="business" selected>business days (Monday to Friday)</option>' in page and "Weddings (40 business days)" in page

def test_a_settings_file_from_before_brings_calendar_days(env):
    A, c = env
    import settings_io
    assert settings_io._rules({"DELIVERY_DAYS": 14}) == {"DELIVERY_DAYS": 14, "DELIVERY_UNIT": "calendar"}
    with pytest.raises(settings_io.ImportProblem):
        settings_io._rules({"DELIVERY_DAYS": 14, "DELIVERY_UNIT": "weeks"})

def test_an_older_studio_counts_calendar_days_until_it_chooses(tmp_path, monkeypatch):
    A, c = _studio_190(tmp_path, monkeypatch)
    assert A.C.delivery_promise() == (14, "calendar") and (A.C.EVENT_DELIVERY_DAYS, A.C.EVENT_DELIVERY_UNIT) == (21, "calendar")
    sid = U._sql(A, "SELECT session_id FROM documents WHERE kind='agreement' AND status!='signed' LIMIT 1")
    sid = sid[0][0] if sid else U._sql(A, "SELECT session_id FROM documents WHERE kind='agreement' LIMIT 1")[0][0]
    assert "business day" not in c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True)
    do(A, lambda: A._save_rules(DELIVERY_DAYS=15, DELIVERY_UNIT="business"))
    assert A.C.delivery_words() == "15 business days"

def _picks(A, sid, came):
    run(A, "UPDATE sessions SET favorites='IMG_1.jpg' WHERE id=?", (sid,))
    run(A, "INSERT INTO audit (at, household_id, session_id, action) VALUES (?, 1, ?, 'Picks received from the gallery: 1 favorite')",
        (came + " 10:00:00", sid))

def test_a_session_from_before_2_counts_from_the_shoot_and_a_new_one_from_the_picks(env):
    A, c = env
    day = shot(A, 1, days=-40)
    shot(A, 2, days=-40)
    came = (A.today() - timedelta(days=2)).isoformat()
    for sid in (1, 2):
        run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Session', 300, 'custom')", (sid,))
        _picks(A, sid, came)
    run(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('sids_before_20', '1')")
    do(A, lambda: [A.date_retouching(sid) for sid in (1, 2)])
    agreed, now = promised(A, day), promised(A, came)
    assert agreed < A.today().isoformat() < now
    for sid, due in ((1, agreed), (2, now)):
        assert do(A, lambda: A.balance_due_date(day, "family", sid=sid)) == due, sid
        assert do(A, lambda: A.photos_due(sid)) == due == one(A, TASK, (sid,))[0], sid
    late = lambda sid: do(A, lambda: A.overdue(A.q("SELECT s.*, h.name AS household FROM sessions s JOIN households h ON h.id=s.household_id "
                                                   "WHERE s.id=?", (sid,), one=True)))
    assert not late(1)["amount"]
    run(A, "UPDATE sessions SET sd_shipped=?", (day,))
    assert late(1)["amount"] == 300 and late(1)["since"] == agreed and not late(2)["amount"]

def test_a_session_from_before_2_never_waits_for_its_picks_to_have_a_date(env):
    A, c = env
    day = shot(A)
    run(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('sids_before_20', '1')")
    on = A.C.galleries_on
    A.C.galleries_on = lambda: True
    try:
        assert do(A, lambda: A.photos_due(1)) == promised(A, day)
    finally:
        A.C.galleries_on = on

def test_the_statement_says_the_day_the_reminder_says(env):
    A, c = env
    day = shot(A, days=-20)
    came = (A.today() - timedelta(days=2)).isoformat()
    run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (1, 'Session', 300, 'custom')")
    _picks(A, 1, came)
    run(A, "INSERT INTO charges (session_id, at, amount, number, label) VALUES (1, ?, 300, 'INV-2027-001', '')", (A.today().isoformat(),))
    run(A, "UPDATE sessions SET sd_shipped=?", (day,))
    due = [r["due_on"] for r in do(A, lambda: A.statement_ctx(1, A.today().isoformat()[:7]))["invoices"]]
    assert due == [do(A, lambda: A.long_date(promised(A, came)))] != [do(A, lambda: A.long_date(promised(A, day)))]

def test_the_forms_say_how_many_agreements_a_new_delivery_time_changes(env):
    A, c = env
    c.post("/setup/shoot", data={"preset_weddings": "1", "preset_families": "1"}, environ_base=E)
    said = "out and not signed yet"
    pages = "/setup/money", "/settings/type/family", "/settings/type/wedding"
    get = lambda: [c.get(u, environ_base=E).get_data(as_text=True) for u in pages]
    assert not any(said in p for p in get())
    for sid, type_, status in ((1, "family", "sent"), (2, "family", "sent"), (3, "family", "signed"), (4, "wedding", "sent")):
        shot(A, sid, type_=type_, stage="booked", days=20)
        run(A, "INSERT INTO documents (session_id, kind, signer, status, sent) VALUES (?, 'agreement', 'Alex Morgan', ?, ?)",
            (sid, status, A.today().isoformat()))
    money, family, wedding = get()
    assert "2 agreements are out and not signed yet. If you change the delivery time, they will say the new one" in money
    assert "2 agreements are out and not signed yet." in family and "1 agreement is out and not signed yet." in wedding

def test_the_presets_of_a_new_studio_and_of_one_from_before_2(env, tmp_path, monkeypatch):
    A, c = env
    of = lambda key: {k: v for k, v in A.C.shipped_type(key)["policy"].items() if k.startswith("delivery_") and k != "delivery_method"}
    assert of("wedding") == {"delivery_days": 40, "delivery_unit": "business"}
    assert of("realestate") == {"delivery_days": 1, "delivery_unit": "business"}
    try:
        A.C.apply({}, A.DEFAULTS_BEFORE_2)
        assert of("wedding") == {"delivery_days": 60, "delivery_unit": "calendar"}
        assert of("realestate") == {"delivery_days": 1, "delivery_unit": "calendar"}
        A.C.apply({"TYPES": [dict(key="wedding", label="Weddings", kind="portrait", policy=dict(delivery_days=60))]}, A.DEFAULTS_BEFORE_2)
        assert A.C.delivery_words("wedding") == "60 days"
    finally:
        A.C.apply({})

