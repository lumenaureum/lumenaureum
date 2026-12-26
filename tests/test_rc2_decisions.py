import html
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client
from clockpin import freeze_clock

E = {"REMOTE_ADDR": "127.0.0.1"}

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    c.post("/setup/shoot", data={"preset_families": "1"}, environ_base=E)
    con = A.connect()
    con.execute("INSERT INTO households (id, name) VALUES (1, 'Pell')")
    con.execute("INSERT INTO people (id, household_id, name, role) VALUES (1, 1, 'Ada Pell', 'adult')")
    con.commit()
    con.close()
    return A, c

def run(A, sql, args=()):
    con = A.connect()
    try:
        cur = con.execute(sql, args)
        con.commit()
        return cur.lastrowid
    finally:
        con.close()

def page(c, sid):
    return html.unescape(c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True))

def text(p):
    return " ".join(re.sub(r"<[^>]+>", " ", p).split())

def test_a_lost_session_shows_what_was_paid_and_no_balance(env):
    A, c = env
    sid = run(A, "INSERT INTO sessions (household_id, type, stage, shoot_date) VALUES (1, 'family', 'lost', '2026-11-01')")
    run(A, "INSERT INTO lines (session_id, label, amount) VALUES (?, 'Session', 307.40)", (sid,))
    run(A, "INSERT INTO payments (session_id, kind, amount, received, method) VALUES (?, 'deposit', 75, '2026-10-01', 'cash')", (sid,))
    t = text(page(c, sid))
    assert "$75.00 paid" in t and "balance $232.40" not in t and "of $307.40 paid" not in t

def test_a_handover_on_the_gallery_row_closes_the_drive_row_for_a_drive_session(env):
    A, c = env
    sid = run(A, "INSERT INTO sessions (household_id, type, stage, shoot_date, delivery_method) "
                 "VALUES (1, 'family', 'shot', '2026-11-01', 'usb')")
    r = c.post(f"/session/{sid}/deliver/another", data={"how": "usb", "step": "letter_mailed"}, environ_base=E)
    assert r.status_code == 302
    con = A.connect()
    try:
        assert con.execute("SELECT sd_shipped FROM sessions WHERE id=?", (sid,)).fetchone()[0]
        assert con.execute("SELECT 1 FROM step_closes WHERE session_id=? AND step='sd_shipped'", (sid,)).fetchone()
    finally:
        con.close()
    assert "Get the USB drive to Ada" not in text(page(c, sid))

    other = run(A, "INSERT INTO sessions (household_id, type, stage, shoot_date, delivery_method) "
                   "VALUES (1, 'family', 'shot', '2026-11-01', 'link')")
    c.post(f"/session/{other}/deliver/another", data={"how": "usb", "step": "letter_mailed"}, environ_base=E)
    con = A.connect()
    try:
        assert not con.execute("SELECT 1 FROM step_closes WHERE session_id=? AND step='sd_shipped'", (other,)).fetchone()
    finally:
        con.close()

@pytest.fixture
def studio(tmp_path, monkeypatch):
    from journey_env import make_studio
    return make_studio(tmp_path, monkeypatch)

def test_n20b_the_deposit_invoice_does_not_count_as_the_balance_invoice_after_the_shoot(studio):
    from journey_env import day, new_session, one
    from test_305_journeys import quoted
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=day(14), delivery_method="usb")
    quoted(A, c, sid)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    c.post(f"/session/{sid}/invoice/issue", data={"sample_ok": "1"}, environ_base=E)
    c.post(f"/session/{sid}/invoice/deposit-sent", data={}, environ_base=E)
    assert one(A, "SELECT 1 FROM invoice_sent WHERE session_id=?", (sid,))
    run(A, "UPDATE sessions SET shoot_date=? WHERE id=?", (day(-1), sid))
    c.post(f"/session/{sid}/quick", data={"act": "shot"}, environ_base=E)
    assert one(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0] == "shot"
    c.get(f"/session/{sid}", environ_base=E)

    assert one(A, "SELECT done FROM tasks WHERE session_id=? AND title=?", (sid, A.SEND_TASKS["invoice"]))[0] is None
    assert not one(A, "SELECT 1 FROM invoice_sent WHERE session_id=?", (sid,))
    t = text(html.unescape(c.get(f"/session/{sid}", environ_base=E, follow_redirects=True).get_data(as_text=True)))
    assert "Send the invoice" in t and "INV-2026-0001 sent" not in t, t
    hist = [r_[0] for r_ in A.connect().execute("SELECT action FROM audit WHERE session_id=?", (sid,)).fetchall()]
    assert any("balance" in h_ and "Send invoice" in h_ for h_ in hist), hist

    tid = one(A, "SELECT id FROM tasks WHERE session_id=? AND title=?", (sid, A.SEND_TASKS["invoice"]))[0]
    c.post(f"/task/{tid}", data={"set": "1"}, environ_base=E)
    c.get(f"/session/{sid}", environ_base=E)
    assert one(A, "SELECT 1 FROM invoice_sent WHERE session_id=?", (sid,))
    assert one(A, "SELECT done FROM tasks WHERE id=?", (tid,))[0]

@pytest.mark.parametrize("asked", ["", "BALANCE_AGAIN", "BALANCE_AGAIN_WAS"])
def test_an_entry_written_before_the_new_wording_still_counts_as_asked_once(studio, asked):
    from journey_env import new_session, one
    from test_305_journeys import quoted
    from journey_env import day
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=day(14), delivery_method="usb")
    quoted(A, c, sid)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    c.post(f"/session/{sid}/invoice/issue", data={"sample_ok": "1"}, environ_base=E)
    c.post(f"/session/{sid}/invoice/deposit-sent", data={}, environ_base=E)
    if asked:
        run(A, "INSERT INTO audit (at, session_id, action) VALUES (?, ?, ?)", (day(-2) + " 10:00:00", sid, getattr(A, asked)))
    run(A, "UPDATE sessions SET shoot_date=? WHERE id=?", (day(-1), sid))
    c.post(f"/session/{sid}/quick", data={"act": "shot"}, environ_base=E)
    c.get(f"/session/{sid}", environ_base=E)
    assert bool(one(A, "SELECT 1 FROM invoice_sent WHERE session_id=?", (sid,))) is bool(asked)

def booked_ahead(A, days):
    from journey_env import day
    on = day(days)
    return run(A, "INSERT INTO sessions (household_id, type, stage, shoot_date, start_time) "
                  "VALUES (1, 'family', 'booked', ?, '10:00')", (on,)), on

def test_n25_mark_shot_a_week_early_asks_which_date_is_right(env):
    A, c = env
    sid, on = booked_ahead(A, 7)
    p = page(c, sid)
    assert f"Shot today, or on {A.nice(on)}?" in p and 'data-ui-open="mark-shot-when"' in p

    c.post(f"/session/{sid}/quick", data={"act": "mark_shot"}, environ_base=E)
    con = A.connect()
    assert con.execute("SELECT stage FROM sessions WHERE id=?", (sid,)).fetchone()[0] == "booked"
    con.close()

    c.post(f"/session/{sid}/quick", data={"act": "mark_shot", "when": "today"}, environ_base=E)
    con = A.connect()
    s_ = con.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
    con.close()
    assert s_["stage"] == "shot" and s_["shoot_date"][:10] == A.today().isoformat()
    with A.app.test_request_context():
        assert A.shot_early(s_) is None

    sid2, on2 = booked_ahead(A, 7)
    c.post(f"/session/{sid2}/quick", data={"act": "mark_shot", "when": "planned"}, environ_base=E)
    con = A.connect()
    s2 = con.execute("SELECT * FROM sessions WHERE id=?", (sid2,)).fetchone()
    con.close()
    assert s2["stage"] == "shot" and s2["shoot_date"][:10] == on2
    with A.app.test_request_context():
        assert A.shot_early(s2) is None

def test_n25_a_day_early_marks_shot_as_before(env):
    A, c = env
    sid, on = booked_ahead(A, 1)
    assert "mark-shot-when" not in page(c, sid)
    c.post(f"/session/{sid}/quick", data={"act": "mark_shot"}, environ_base=E)
    con = A.connect()
    s_ = con.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
    con.close()
    assert s_["stage"] == "shot" and s_["shoot_date"][:10] == on
    with A.app.test_request_context():
        assert A.shot_early(s_) == A.today().isoformat()

def test_n6_a_share_step_opens_its_form_with_the_passphrase_ticked(env):
    A, c = env
    a = dict(what="Agreement", verb="Share for signing", post="/x/share", fields=dict(back="/c/1?s=1", approve="1"),
             confirm="Share it?", form="esign_agreement", sid=1, share=dict(routes={"call": "phone call", "text": "text message"},
                                                                              help="Given a separate way."))
    with A.app.test_request_context():
        t = A.app.jinja_env.from_string('{% import "_ui.html" as ui with context %}{% import "_today.html" as tu with context %}'
                                        '<row>{{ ui.step_action(a, "/b") }}</row><today>{{ tu.today_do(dict(a=a), "/b") }}</today>'
                                        '<form-here>{{ ui.step_form(a, "/b") }}</form-here>')
        out = t.render(a=a)
    row = out.split("<row>")[1].split("</row>")[0]
    today = out.split("<today>")[1].split("</today>")[0]
    form = out.split("<form-here>")[1].split("</form-here>")[0]
    assert 'data-ui-open="f-' in row and 'data-ui-open="f-' in today
    assert 'action="/x/share"' not in row and 'action="/x/share"' not in today
    assert re.search(r'<input type="checkbox" name="word" value="1" checked>', form) and "Ask for a passphrase" in form
    assert '<option value="call">phone call</option>' in form and 'data-confirm="Share it?"' in form
    assert 'name="approve" value="1"' in form and 'name="back" value="/c/1?s=1"' in form
    assert form.count('name="back"') == 1 and ">Share for signing</button>" in form

def test_an_inquiry_typed_in_with_no_message_is_never_your_note(env):

    A, c = env
    c.post("/inquiry", data={"household_id": "1", "type": "family", "subjects": "1"}, environ_base=E)
    sid = rows_(A, "SELECT MAX(id) FROM sessions")
    t = text(html.unescape(c.get(f"/c/1?s={sid}&show=message", environ_base=E).get_data(as_text=True)))
    assert "Your note" not in t and "Ada Pell" in t and "No message yet." in t

    c.post("/contact/new", data={"contact_name": "Priya Adler", "email": "p@example.com", "note": "Due Jan 2",
                                 "then": "inquiry", "same_ok": "1"}, environ_base=E)
    hid = rows_(A, "SELECT id FROM households WHERE name='Priya Adler'")
    lid = rows_(A, "SELECT id FROM log WHERE household_id=?", (hid,))
    c.post("/inquiry", data={"household_id": str(hid), "type": "family", "msg": str(lid)}, environ_base=E)
    sid2 = rows_(A, "SELECT MAX(id) FROM sessions")
    assert "Your note" in text(html.unescape(c.get(f"/c/{hid}?s={sid2}", environ_base=E).get_data(as_text=True)))

def rows_(A, sql, args=()):
    con = A.connect()
    try:
        return con.execute(sql, args).fetchone()[0]
    finally:
        con.close()

