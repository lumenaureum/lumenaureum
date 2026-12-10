import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_download_gallery import E, build, env, join, row, session
from helpers import host_write
from clockpin import freeze_clock
import pytest

@pytest.fixture(autouse=True)
def _calm_day(monkeypatch):

    freeze_clock(monkeypatch)

def sql(A, q, args=()):
    con = A.connect()
    try:
        con.execute(q, args)
        con.commit()
    finally:
        con.close()

def actions(A, sid):
    con = A.connect()
    try:
        return [r[0] for r in con.execute("SELECT action FROM audit WHERE session_id=? ORDER BY id", (sid,))]
    finally:
        con.close()

def _opened_download_gallery(A, c, G, src, host, type_, method):
    sid = session(A, type_, delivery_method=method)
    if type_ == "family":
        c.post(f"/session/{sid}/gallery/no-picks", environ_base=E)
    build(c, sid, src)
    c.post(f"/session/{sid}/gallery/upload", environ_base=E)
    join("gal-up", sid)
    gid, = row(A, "SELECT gallery_id FROM sessions WHERE id=?", (sid,))
    assert G.online_download(gid)
    opened_on = date.today() - timedelta(days=1)
    sql(A, "UPDATE galleries SET uploaded_at=? WHERE session_id=?", ((opened_on - timedelta(days=1)).isoformat(), sid))
    sql(A, "INSERT INTO tasks (id, session_id, stage, title, sort) VALUES (?, ?, 'delivered', 'Send retouched photos', 1)",
        (9000 + sid, sid))
    host_write(host / gid, "seen.txt", opened_on.isoformat() + "T12:00:00Z")
    c.post("/gallery/sync", environ_base=E)
    return sid

def test_first_open_of_a_usb_sessions_download_gallery_is_not_the_usb_handover(env):
    A, c, G, tmp, src, host = env
    sid = _opened_download_gallery(A, c, G, src, host, "family", "usb")
    sd, fv = row(A, "SELECT sd_shipped, first_visit FROM sessions WHERE id=?", (sid,))
    assert fv and sd is None
    assert not row(A, "SELECT 1 FROM step_closes WHERE session_id=? AND step='sd_shipped'", (sid,))
    assert not row(A, "SELECT done FROM tasks WHERE id=?", (9000 + sid,))[0]
    acts = actions(A, sid)
    assert "Client opened the download gallery" in acts
    assert not any("files delivered" in a_ for a_ in acts)
    with A.app.test_request_context():
        A.db()
        s_ = A.q("SELECT * FROM sessions WHERE id=?", (sid,), one=True)
        exp = A.gallery_expires(s_)
        steps = {st_["label"]: st_["done"] for stage in A.workflow(sid)["stages"] for st_ in stage["steps"]}

    assert exp == date.fromisoformat(fv[:10]) + timedelta(days=A.C.gallery_days("family"))
    assert not steps["Files delivered"]

    c.post(f"/session/{sid}/deliver/another", data={"how": "usb", "step": "sd_shipped"}, environ_base=E)
    assert row(A, "SELECT sd_shipped FROM sessions WHERE id=?", (sid,))[0]

def test_first_open_of_a_link_sessions_download_gallery_is_still_files_delivered(env):
    A, c, G, tmp, src, host = env
    sid = _opened_download_gallery(A, c, G, src, host, "realestate", None)
    sd, fv = row(A, "SELECT sd_shipped, first_visit FROM sessions WHERE id=?", (sid,))
    assert sd and fv
    assert row(A, "SELECT done FROM tasks WHERE id=?", (9000 + sid,))[0]
    assert "Client opened the download gallery: files delivered" in actions(A, sid)

def test_email_the_link_needs_the_gallery_online_not_just_built(env):
    A, c, G, tmp, src, host = env
    sid = session(A, "realestate")
    build(c, sid, src)
    c.post(f"/session/{sid}/deliver/another", data={"how": "email", "step": "letter_mailed"}, environ_base=E)
    assert not row(A, "SELECT 1 FROM step_closes WHERE session_id=? AND step='letter_mailed'", (sid,))
    c.post(f"/session/{sid}/gallery/upload", environ_base=E)
    join("gal-up", sid)
    c.post(f"/session/{sid}/deliver/another", data={"how": "email", "step": "letter_mailed"}, environ_base=E)
    assert row(A, "SELECT 1 FROM step_closes WHERE session_id=? AND step='letter_mailed' AND outcome='done'", (sid,))

def test_owed_to_you_rows_offer_remind_them(tmp_path, monkeypatch):
    import html
    from helpers import fresh_modules, signed_in_client
    from test_241_155 import _event_families, sql as sql241
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    sid = _event_families(A, c)
    for n_ in ("Chen", "Diaz"):
        sql241(A, "UPDATE sessions SET stage='shot' WHERE id=?", (sid[n_],))
        sql241(A, "INSERT INTO invoice_sent (session_id, number, sig) VALUES (?, ?, 'x')", (sid[n_], f"INV-{n_}"))
    page = html.unescape(c.get(f"/money?year={A.today().year}", environ_base=E).get_data(as_text=True))
    owed = page.split('id="owed"', 1)[1].split("</section>", 1)[0]
    rows = owed.split('<div class="ui-remind-row">')[1:]
    chen = next(r_ for r_ in rows if f"s={sid['Chen']}&" in r_)
    assert f'action="/session/{sid["Chen"]}/remind"' in chen and ">Remind them</button>" in chen
    assert 'data-ui-mail="mailto:lee@example.com' in chen
    diaz = next(r_ for r_ in rows if f"s={sid['Diaz']}&" in r_)
    assert ">Remind them by email</button>" in diaz and ">Remind them by text</button>" in diaz

def test_sessions_filter_finds_a_company_contact_and_the_property_address(tmp_path, monkeypatch):
    import json
    from helpers import fresh_modules, signed_in_client
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    c.post("/setup/shoot", data={"preset_families": "1", "preset_realestate": "1"}, environ_base=E)
    con = A.connect()
    con.execute("INSERT INTO households (id, name, company) VALUES (1, 'Brightline Realty', 'Brightline Realty')")
    con.execute("INSERT INTO people (household_id, name, role, email) VALUES (1, 'Harper Vale', 'adult', 'h@example.com')")
    con.execute("INSERT INTO households (id, name) VALUES (2, 'The Other Family')")
    con.execute("""INSERT INTO sessions (id, household_id, type, stage, title, intake) VALUES
                   (1, 1, 'realestate', 'booked', '', ?)""", (json.dumps({"address": "12 Orchard Lane, Maple Falls"}),))
    con.execute("INSERT INTO sessions (id, household_id, type, stage, title, stops) VALUES (2, 2, 'family', 'booked', '', 'Linden Park')")
    con.execute("INSERT INTO sessions (id, household_id, type, stage, title, intake) VALUES (3, 2, 'family', 'booked', '', '')")
    con.commit(); con.close()

    def found(term):
        import re
        r_ = c.get("/sessions", query_string={"view": "all", "q": term}, environ_base=E)
        assert r_.status_code == 200, r_.get_data(as_text=True)[-2000:]
        return {int(m_) for m_ in re.findall(r"/c/\d+\?s=(\d+)", r_.get_data(as_text=True))}
    assert found("Harper") == {1}
    assert found("Orchard") == {1} and found("Maple Falls") == {1}
    assert found("Linden") == {2}
    assert found("Brightline") == {1}
    assert found("Zebra") == set()

def test_a_family_added_to_an_event_takes_its_venue_as_the_place(tmp_path, monkeypatch):
    from helpers import fresh_modules, signed_in_client
    from test_241_155 import _event_families, sql as sql241
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    sid = _event_families(A, c)
    sql241(A, "UPDATE sessions SET stops='Side door, Town Hall' WHERE id=?", (sid["Diaz"],))
    with A.app.test_request_context():
        A.db()
        bell = A.session_full(sid["Bell"])
        assert A.has_place(bell)
        assert A.focus_extra(bell, bell, None)["place"] == "Town Hall"
        diaz = A.session_full(sid["Diaz"])
        assert A.focus_extra(diaz, diaz, None)["place"] == "Side door, Town Hall"
    hid = sql241(A, "SELECT household_id FROM sessions WHERE id=?", (sid["Bell"],))[0][0]
    page = c.get(f"/c/{hid}?s={sid['Bell']}", environ_base=E).get_data(as_text=True)
    assert "Town Hall" in page and "no place" not in page

def test_add_a_kind_of_shoot_from_new_inquiry_leads_back_to_it(tmp_path, monkeypatch):
    import html
    from helpers import fresh_modules, signed_in_client
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    sql(A, "INSERT INTO households (id, name) VALUES (1, 'The Sample Family')")
    p = html.unescape(c.get("/inquiry?hid=1", environ_base=E).get_data(as_text=True))
    assert 'href="/setup/shoot?inquiry=1#types"' in p
    p = html.unescape(c.get("/setup/shoot?inquiry=1", environ_base=E).get_data(as_text=True))
    assert '<a class="ui-go" href="/inquiry?hid=1">Back to New inquiry</a>' in p
    assert 'name="back" value="/inquiry?hid=1"' in p
    r = c.post("/setup/shoot", data={"preset_families": "1", "back": "/inquiry?hid=1"}, environ_base=E)
    assert r.status_code in (302, 303) and r.headers["Location"].endswith("/inquiry?hid=1")
    for bad in ("https://example.com/inquiry?hid=1", "//example.com/inquiry?hid=1", "/inquiry?hid=1&next=/x",
                "/money"):
        r = c.post("/setup/shoot", data={"preset_families": "1", "back": bad}, environ_base=E)
        assert not r.headers.get("Location", "").endswith(bad.split("/", 3)[-1]) or "setup" in r.headers["Location"]

    assert "Back to New inquiry" not in c.get("/setup/shoot", environ_base=E).get_data(as_text=True)

@pytest.mark.needs_plugin("prints")
def test_a_pick_up_order_is_never_headed_shipped(tmp_path, monkeypatch):
    import prints_env as PE
    from test_print_orders import OID1
    import printorders as P
    e = PE.make(tmp_path, monkeypatch)
    PE.send(e, PE.payload(e, OID1, ship={"how": "pickup"}))
    PE.collect(e)
    oid = PE.q(e, "SELECT id FROM print_orders ORDER BY id")[0]["id"]
    con = e.A.connect()
    con.execute("UPDATE print_orders SET state='shipped', lab_name='Sample Print Lab' WHERE id=?", (oid,))
    con.commit(); con.close()

    def head():
        return e.c.get(f"/prints/order/{oid}", environ_base=PE.E).data.decode().split("<h1>", 1)[1].split("</h1>", 1)[0]
    h_ = head()
    assert "Arrived at the studio" in h_ and "Shipped" not in h_ and "at Sample Print Lab" not in h_
    con = e.A.connect()
    con.execute("UPDATE print_orders SET state='delivered' WHERE id=?", (oid,))
    con.commit(); con.close()
    h_ = head()
    assert "Picked up" in h_ and "Delivered" not in h_
    assert P.state_words("shipped") == "Shipped" and P.state_words("shipped", pickup=True) == "Arrived at the studio"

def _plain_app(tmp_path, monkeypatch):
    from helpers import fresh_modules, signed_in_client
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    c.post("/setup/shoot", data={"preset_families": "1"}, environ_base=E)
    sql(A, "INSERT INTO households (id, name) VALUES (1, 'The Sample Family')")
    sql(A, "INSERT INTO people (household_id, name, role, email) VALUES (1, 'Avery Sample', 'adult', 'avery@example.com')")
    return A, c

def _new_session(A, stage, shoot_date=None):
    with A.app.test_request_context():
        A.db()
        sid = A.create_session(1, "family", stage=stage, shoot_date=shoot_date)
        A.g.db.commit()
    return sid

def test_session_details_says_quote_not_booked_before_the_booking(tmp_path, monkeypatch):
    import html
    A, c = _plain_app(tmp_path, monkeypatch)
    sid = _new_session(A, "inquiry")
    p = html.unescape(c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True))
    assert '<span class="ui-fact-k">Quote</span>' in p and '<span class="ui-fact-k">Booked</span>' not in p
    sql(A, "UPDATE sessions SET stage='booked' WHERE id=?", (sid,))
    p = html.unescape(c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True))
    assert '<span class="ui-fact-k">Booked</span>' in p and '<span class="ui-fact-k">Quote</span>' not in p

def test_the_skip_dialog_names_steps_as_the_task_list_does(tmp_path, monkeypatch):
    import html
    A, c = _plain_app(tmp_path, monkeypatch)
    sid = _new_session(A, "booked", (date.today() - timedelta(days=1)).isoformat())
    p = html.unescape(c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True))
    asks = [seg_.split('"', 1)[0] for seg_ in p.split('data-confirm="')[1:]]
    skip = next(a_ for a_ in asks if a_.startswith("Skip to Shot?"))
    assert "Send the session sheet" in skip and "Send session details" not in skip
    assert not any("Send session details" in a_ for a_ in asks)
    with A.app.test_request_context():
        assert A.row_word("Send session details") == "Send the session sheet"
        assert A.row_word("Deposit received") == "Collect the deposit"

def test_today_says_1_family(tmp_path, monkeypatch):
    import html
    from helpers import fresh_modules, signed_in_client
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    day = (date.today() + timedelta(days=2)).isoformat()
    c.post("/events", data={"name": "Spring Recital", "date": day, "venue": "Town Hall"}, environ_base=E)
    c.post("/event/1/family", data={"household_name": "Bell", "parent_name": "Pat Bell", "phone": "555-0142"},
           environ_base=E)
    sql(A, "UPDATE sessions SET start_time='', shoot_date=? WHERE event_id=1", (day,))
    assert A.connect().execute("SELECT COUNT(*) FROM sessions WHERE event_id=1").fetchone()[0] == 1
    p = html.unescape(c.get("/", environ_base=E).get_data(as_text=True))
    week = p.split('id="two-weeks"', 1)[1].split("</section>", 1)[0]
    assert "Spring Recital" in week
    assert "1 family" in week and "1 families" not in week

