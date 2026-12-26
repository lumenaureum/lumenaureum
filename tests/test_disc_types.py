import json
import os
import sys
from datetime import timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_client_page_141 import E, _page, env
from clockpin import freeze_clock
from test_39_155 import q, run

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):

    freeze_clock(monkeypatch)

def _realestate(A, c, stage="booked", intake=None):
    c.post("/setup/shoot", data={"preset_realestate": "1", "preset_families": "1"}, environ_base=E)
    con = A.connect()
    con.execute("""INSERT INTO sessions (id, household_id, type, stage, shoot_date, start_time, title, intake)
                   VALUES (1, 1, 'realestate', ?, ?, '10:00', '2150 Example Ave', ?)""",
                (stage, (A.today() + timedelta(days=5)).isoformat(), json.dumps(intake or {})))
    con.commit()
    con.close()
    with A.app.test_request_context():
        A.sync_workflow_tasks(1)
        A.db().commit()

def test_access_notes_show_in_the_shoot_and_beside_confirm_access(env):
    A, c = env
    _realestate(A, c, intake={"access": "Lockbox on side door, code 4471", "rooms": "Kitchen and the deck"})
    page = _page(c)
    shoot = page.split('id="shoot"', 1)[1].split("</section>", 1)[0]
    assert "Lockbox on side door, code 4471" in shoot and "Kitchen and the deck" in shoot
    assert "Access: Lockbox on side door, code 4471" in page

def test_paperwork_says_none_needed_when_the_agreement_was_skipped(env):
    A, c = env
    _realestate(A, c)
    run(A, "INSERT INTO documents (session_id, kind, status) VALUES (1, 'agreement', 'needed')")
    r = c.post("/close", data={"sid": "1", "step": "agreement_signed", "outcome": "na", "back": "/c/1?s=1"},
               environ_base=E)
    assert r.status_code == 302
    page = _page(c)
    assert "Paperwork: none needed" in page and "Paperwork: all signed" not in page
    hint = page.split('id="agreement-off-hint"', 1)[1].split("</small>", 1)[0]
    assert "Never needed for Real estate?" in hint and "Turn this step off for the type" in hint
    assert "/settings/type/realestate#steps" in hint

def test_your_own_prices_are_not_called_the_starter_prices(env):
    A, c = env
    with A.app.test_request_context():
        sch = A.current_schedule()
        assert A.sched_name(sch["id"]) == "Sample prices"
    data = {"fees_posted": "1"}
    for i, it in enumerate(sch["items"]):
        data.update({f"fee_label_{i}": it["label"], f"fee_amt_{i}": str(it["amount"] + (5 if i == 0 else 0))})
    c.post("/settings?tab=prices", data=data, environ_base=E)
    with A.app.test_request_context():
        new = A.current_schedule()
        assert new["id"] != sch["id"] and A.sched_name(new["id"]) == "Your prices"
        assert not A.prices_starter(new["id"])
    page = c.get("/settings?tab=prices", environ_base=E).get_data(as_text=True)
    assert "<b>Your prices:</b> not yet approved by you" in page and "the starter prices" not in page
    fees = c.get(f"/fees/{new['id']}", environ_base=E).get_data(as_text=True)
    assert "These are your prices, not yet approved by you." in fees

def test_older_versions_never_share_a_name(env):
    A, c = env
    run(A, "INSERT INTO fee_schedules (created, items, note) VALUES ('2026-12-20T09:14:00', '[]', 'Starting estimates')")
    run(A, "INSERT INTO fee_schedules (created, items, note) VALUES ('2026-12-20T10:30:00', '[]', 'Starting estimates')")
    with A.app.test_request_context():
        rows = A.q("SELECT id, created FROM fee_schedules ORDER BY id DESC")
        names = [v["name"] for v in A.sched_versions(rows)]
    assert len(names) == len(set(names)), names

def test_the_price_list_names_each_types_deposit_and_delivery(env):
    A, c = env
    c.post("/setup/shoot", data={"preset_weddings": "1", "preset_families": "1", "preset_realestate": "1"},
           environ_base=E)
    terms = dict(A.C.build_terms())
    assert "Weddings: a deposit of" in terms["Booking"] or "Weddings: a retainer of" in terms["Booking"]
    assert "Real estate: 1 business day." in terms["Delivery"]
    assert " 1 days" not in " ".join(terms.values())
    assert "within 1 business day (Monday to Friday) of the session" in dict(A.C.build_terms("realestate"))["Delivery"]

def test_real_estate_has_its_own_wording_and_a_next_day_default(env):
    A, c = env
    c.post("/setup/shoot", data={"preset_realestate": "1"}, environ_base=E)
    C = A.C
    assert C.delivery_days("realestate") == 1
    assert C.wear_sentence("realestate") == ("Have the home show-ready: lights on, counters clear, cars out of the "
                                             "driveway, pets away.")
    editing = " ".join(" ".join(lines) for _h, lines in C.build_editing("realestate"))
    assert "color and exposure" in editing and "Straight verticals" in editing and "Window views kept visible" in editing
    assert "sized for listings" not in C.fill("realestate", "delivery")
    import walkthrough as W
    t = next(t_ for t_ in C.TYPES if t_["key"] == "realestate")
    steps = {st["id"]: st for st in W.steps_for(t)}
    assert "Real estate is usually the next business day." in steps["delivery_days"]["why"]
    assert steps["wear"]["title"] == "Getting the home ready"
    assert steps["wear"]["preview"]().startswith("Have the home show-ready")

def test_what_you_shoot_starts_with_your_types_ticked(env):
    A, c = env
    page = c.get("/setup/shoot", environ_base=E).get_data(as_text=True)
    for k in ("portraits", "families", "events"):
        assert f'name="preset_{k}" value="1" checked' in page, k
    assert "<span>Family</span>" in page and "<span>Families</span>" not in page

