import itertools
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, make_studio, one, run, set_stage, sql
from journey_walker import parse
from test_305_journeys import retouch
from test_321_324_fixes import dd, pin_clock

pytestmark = pytest.mark.nightly

STAGES = ["booked", "shot", "delivered", "closed"]
DELIVERY = ["usb", "link"]
RETOUCH = ["none", "dropped", "picked"]
MONEY = ["unpaid", "deposit", "invoiced", "paid", "overpaid"]
GALLERY = ["none", "online"]

GALLERY_WORDS = re.compile(r"gallery releases|gallery link|Email link|QR letter|Mail the letter|Not opened yet|"
                           r"Not checked yet|opened the gallery|Hold again|gallery is online|gallery comes down|"
                           r"gallery's days|Remind them to pick", re.I)

def combos(stage, offer):

    for dl, rt, mn, gl in itertools.product(DELIVERY, RETOUCH, MONEY, GALLERY):
        if stage == "booked" and (gl == "online" or rt == "picked"):
            continue
        if rt == "picked" and gl == "none":
            continue
        if not offer and rt == "dropped":
            continue
        if stage != "booked" and mn == "unpaid":
            continue
        yield dl, rt, mn, gl

def make(A, c, n, stage, dl, rt, mn, gl):

    hid = sql(A, "INSERT INTO households (name, address) VALUES (?, '12 Elm St, Springfield')", (f"Family {n}",)).lastrowid
    sql(A, "INSERT INTO people (household_id, name, role, email, phone) VALUES (?, ?, 'adult', ?, '555-0100')",
        (hid, f"Pat {n}", f"pat{n}@example.com"))
    sid = run(A, lambda: A.create_session(hid, "family", stage="inquiry", shoot_date=dd(14)))
    sql(A, "UPDATE sessions SET delivery_method=? WHERE id=?", (dl, sid))
    c.post(f"/session/{sid}/quote/fee", data={"fee_key": "family", "qty": "1", "once": f"q{sid}"}, environ_base=E)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    if mn != "unpaid":
        pay(c, sid, 100, "deposit", f"d{sid}")
    if stage != "booked":
        sql(A, "UPDATE sessions SET shoot_date=?, start_time='10:00', stops='Riverside Park' WHERE id=?", (dd(-20), sid))
        c.post(f"/session/{sid}/quick", data={"act": "shot"}, environ_base=E)
    if gl == "online":
        sql(A, "INSERT INTO galleries (session_id, key, built_at, upload_state, uploaded_at, proof, cw_fixed) "
               "VALUES (?, 'k', ?, 'up', ?, ?, 'none')", (sid, dd(-12), dd(-12), 1 if dl == "usb" else 0))
        sql(A, "UPDATE sessions SET gallery_built=? WHERE id=?", (dd(-12), sid))
    if rt == "picked":
        sql(A, "UPDATE sessions SET retouch_picks='family-0.jpg: brighten', favorites='family-1.jpg', first_visit=? "
               "WHERE id=?", (dd(-10), sid))
    elif rt == "dropped":
        t_ = one(A, "SELECT id FROM tasks WHERE session_id=? AND own=0 AND title='Send retouched photos'", (sid,))
        if t_:
            c.post("/close", data={"task": t_[0], "outcome": "na", "note_why": "No retouching for this session"},
                   environ_base=E)
    if stage in ("delivered", "closed"):
        set_stage(A, sid, stage)
    if mn in ("invoiced", "paid", "overpaid") and stage != "booked":
        t_ = one(A, "SELECT id FROM tasks WHERE session_id=? AND own=0 AND title='Send invoice' AND done IS NULL", (sid,))
        if t_:
            c.post(f"/task/{t_[0]}", data={"set": "1"}, environ_base=E)
        else:
            run(A, lambda: A._invoice_marked_sent(sid))
    elif mn == "invoiced":
        c.post(f"/session/{sid}/invoice/deposit-sent", data={}, environ_base=E)
    due = run(A, lambda: A.totals(sid)["due"])
    if mn == "paid" and due > 0.005:
        pay(c, sid, due, "balance", f"b{sid}")
    elif mn == "overpaid":
        pay(c, sid, max(due, 0) + 40, "balance", f"o{sid}")
    run(A, lambda: A.advance(sid))
    return hid, sid

def pay(c, sid, amount, kind, once):
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": kind, "amount": "%.2f" % amount, "method": "cash",
                                         "received": dd(-1), "once": once}, environ_base=E)

def text_of(html):
    return " ".join(re.sub(r"<[^>]+>", " ", html).replace("&#34;", '"').replace("&quot;", '"').replace("&#39;", "'").split())

def check(A, c, hid, sid, label):

    bad = []
    s = run(A, lambda: A.q("SELECT s.*, h.name AS household FROM sessions s JOIN households h ON h.id=s.household_id "
                           "WHERE s.id=?", (sid,), one=True))
    tt = run(A, lambda: A.totals(sid))
    inv = run(A, lambda: A.invoice_went(sid))
    owed = run(A, lambda: A.owed_billed(s, tt))
    acts = run(A, lambda: A.build_actions(only_sid=sid))
    money = lambda v: run(A, lambda: A.money(v))
    where = f"{label} -> {s['stage']}, due {tt['due']:.2f}{', invoiced' if inv else ''}"
    page = c.get(f"/c/{hid}?s={sid}", environ_base=E).get_data(as_text=True)
    root = parse(page)

    if s["stage"] not in ("closed", "lost") and not acts:
        bad.append(f"{where}: no next step")

    if owed:
        billing = next((n for n in root.iter() if n.get("id") == "billing"), None)
        if billing is None or f"balance {money(tt['due'])}" not in billing.words():
            bad.append(f"{where}: owed, but the Payments line does not say balance {money(tt['due'])}")
        owes = [a_ for a_ in acts if " owes " in (a_.get("what") or "")
                or (a_.get("collect") and (a_.get("what") or "").startswith("Collect the "))]
        if s["stage"] not in ("closed", "lost") and not owes:
            bad.append(f"{where}: owed, but no '{s['household']} owes' row: {[a_.get('what') for a_ in acts]}")
        for a_ in owes:
            if not a_["what"].startswith((f"{s['household']} owes {money(tt['due'])}", f"Collect the {money(tt['due'])} ")) \
                    and "installment" not in a_["what"]:
                bad.append(f"{where}: the owes row says '{a_['what']}', the balance is {money(tt['due'])}")

        r_ = run(A, lambda: A.payment_reminder(s, tt, kind="balance"))
        if not r_ or abs(r_["amount"] - round(tt["due"], 2)) > 0.005:
            bad.append(f"{where}: the reminder asks for {r_ and r_['amount']}, the balance is {tt['due']:.2f}")

    if tt["quoted"] > 0.005:
        ag = c.get(f"/session/{sid}/agreement", environ_base=E)
        if ag.status_code == 200:
            body = ag.get_data(as_text=True)
            body = body.split("<h1>Session agreement", 1)[1] if "<h1>Session agreement" in body else body
            if money(tt["quoted"]) not in text_of(body):
                bad.append(f"{where}: the agreement does not show the price {money(tt['quoted'])}")
        if inv:
            iv = text_of(c.get(f"/session/{sid}/invoice", environ_base=E).get_data(as_text=True))
            if money(tt["quoted"]) not in iv:
                bad.append(f"{where}: the invoice does not show the total {money(tt['quoted'])}")

    has_gallery = bool(s["gallery_built"] or one(A, "SELECT 1 FROM galleries WHERE session_id=?", (sid,))
                       or s["delivery_method"] == "link")
    if not has_gallery:
        for a_ in acts:
            words = " ".join(str(a_.get(k) or "") for k in ("what", "detail", "note", "verb"))
            if GALLERY_WORDS.search(words):
                bad.append(f"{where}: no gallery, but a row says '{words.strip()}'")
        if any(n.get("id") == "gal-activity" for n in root.iter()):
            bad.append(f"{where}: no gallery, but the Gallery block says what the client did with it")
    return bad

@pytest.mark.parametrize("offer", ["retouching offered", "retouching off"])
@pytest.mark.parametrize("stage", STAGES)
def test_319_every_state_keeps_the_invariants(tmp_path, monkeypatch, stage, offer):
    A, c = make_studio(tmp_path, monkeypatch)
    pin_clock(A, monkeypatch)
    on = offer == "retouching offered"
    retouch(c, on)
    bad, n = [], 0
    for n, (dl, rt, mn, gl) in enumerate(combos(stage, on), 2):
        label = f"{stage}/{dl}/retouch {rt}/{mn}/gallery {gl}"
        hid, sid = make(A, c, n, stage, dl, rt, mn, gl)
        bad += check(A, c, hid, sid, label)
    assert n > 2
    assert not bad, f"{len(bad)} broken invariant(s):\n  " + "\n  ".join(bad)

