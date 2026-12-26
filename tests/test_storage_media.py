import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, run, set_stage, sql

MEDIA = [("sd", "SD card"), ("usb", "USB drive"), ("disc", "CD or DVD"), ("card", "Sealed card")]

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def lines(A, sid):
    con = A.connect()
    try:
        return [tuple(r) for r in con.execute("SELECT label, amount FROM lines WHERE session_id=? ORDER BY kind IN ('discount','tax'), kind='tax', id", (sid,))]
    finally:
        con.close()

def total(A, sid):
    return run(A, lambda: A.totals(sid)["quoted"])

def add(c, sid, key="family", **kw):
    return c.post(f"/session/{sid}/quote/fee", data={"fee_key": key, "qty": "1", **kw}, environ_base=E, follow_redirects=True).get_data(as_text=True)

def go(c, sid, how):
    return c.post(f"/session/{sid}/files-go", data={"delivery_method": how}, environ_base=E, follow_redirects=True).get_data(as_text=True)

def send(A, c, sid):
    c.post(f"/session/{sid}/quote/send", data={"total": "%.2f" % total(A, sid)}, environ_base=E)
    vid = one(A, "SELECT MAX(id) FROM quote_versions WHERE session_id=?", (sid,))[0]
    c.post(f"/quote/{vid}/sent", environ_base=E)
    return vid

def book(c, sid):
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)

def drop(A, c, sid, label):
    lid = one(A, "SELECT id FROM lines WHERE session_id=? AND label=?", (sid, label))[0]
    c.post(f"/money/line/{lid}/delete", environ_base=E)

def price(A, amount, **kw):

    def f():
        items = [dict(i, amount=amount, **kw) if i["key"] == "_media" else i for i in A.current_schedule()["items"]]
        A.x("INSERT INTO fee_schedules (created, items, note) VALUES ('2026-01-01', ?, 'Saved in Settings')", (json.dumps(items),))
    run(A, f)

def policy(A, c, **kw):
    def f():
        types = json.loads(json.dumps(A.C.TYPES))
        next(t for t in types if t["key"] == "family").setdefault("policy", {}).update(kw)
        A._save_rules(TYPES=types)
    run(A, f)

def form(c, type_="family"):
    import re
    page = c.get(f"/inquiry?hid=1&type={type_}", environ_base=E).get_data(as_text=True)
    m = re.search(r'name="delivery_method" value="(\w*)" checked', page)
    return 'name="deliver_gallery" value="1" checked' in page, m and m.group(1), page

def test_a_new_inquiry_has_only_the_online_gallery_ticked_for_every_type(studio):
    A, c = studio
    c.post("/setup/shoot", data={"preset_" + k: "1" for k in A.C.PRESETS}, environ_base=E)
    kinds = run(A, lambda: list(A.C.NEW_SESSION_TYPES))
    assert len(kinds) > 8
    for t in kinds:
        assert form(c, t)[:2] == (True, ""), t
    c.post("/inquiry", data={"household_id": "1", "type": "family", "deliver_shown": "1", "deliver_gallery": "1", "delivery_method": ""}, environ_base=E)
    assert one(A, "SELECT delivery_method FROM sessions ORDER BY id DESC")[0] == "link"
    c.post("/inquiry", data={"household_id": "1", "type": "family"}, environ_base=E)
    assert one(A, "SELECT delivery_method FROM sessions ORDER BY id DESC")[0] == "link"

def test_a_way_chosen_for_the_type_stays_and_so_do_older_sessions(studio):
    A, c = studio
    old = new_session(A, delivery_method=None)
    says = run(A, lambda: A.session_delivery_text(old))
    assert "on a USB drive" in says
    policy(A, c, delivery_method="sd")
    assert form(c)[:2] == (True, "sd")
    policy(A, c, delivery_method="", delivery="as files on a USB drive")
    assert form(c)[1] == "usb"
    policy(A, c, delivery="as full-resolution digital files, with an online gallery")
    assert form(c)[:2] == (True, "")
    assert run(A, lambda: A.session_delivery_text(old)) == says

def test_saving_a_types_page_untouched_is_not_a_choice(studio):
    A, c = studio
    for posted, kept in (("link", None), ("usb", "usb"), ("link", "link")):
        c.post("/settings/type/family", data={"label": "Family", "delivery": "as files", "delivery_method": posted}, environ_base=E)
        got = run(A, lambda: next(t for t in A.C.TYPES if t["key"] == "family")["policy"].get("delivery_method"))
        assert got == kept, posted

def test_a_studio_without_online_galleries_offers_a_download_link_and_its_quote_says_so(studio):
    A, c = studio
    sql(A, "DELETE FROM settings WHERE key='gallery_base_url'")
    gallery, drive, page = form(c)
    assert gallery and drive == "" and "Download link</label>" in page and "Online gallery" not in page
    sid = new_session(A)
    add(c, sid)
    quote = c.get(f"/session/{sid}/quote/preview", environ_base=E).get_data(as_text=True)
    assert "through a download link I send you" in quote and "online gallery" not in quote and "USB" not in quote

def test_a_new_studio_has_storage_media_at_25_and_it_is_sample_like_the_rest(studio):
    A, c = studio
    item = run(A, lambda: next(i for i in A.current_schedule()["items"] if i["key"] == "_media"))
    assert (item["label"], item["amount"], item["unit"]) == ("Storage media", 25, "flat")
    assert not run(A, lambda: A.prices_approved(A.current_schedule()["id"]))

@pytest.mark.parametrize("how, name", MEDIA)
def test_each_medium_is_one_line_named_for_it(studio, how, name):
    A, c = studio
    sid = new_session(A, delivery_method=how)
    add(c, sid)
    add(c, sid, "extra_person")
    fam = one(A, "SELECT amount FROM lines WHERE session_id=? AND fee_key='family'", (sid,))[0]
    assert [ln for ln in lines(A, sid) if ln[0] == name] == [(name, 25)]
    assert total(A, sid) == fam + 25 + 25

def test_it_follows_the_delivery_until_booked_then_changes_with_replace_the_quote(studio):
    A, c = studio
    sid = new_session(A)
    add(c, sid)
    fam = total(A, sid)
    assert "The quote now has USB drive, $25.00." in go(c, sid, "usb")
    assert total(A, sid) == fam + 25
    send(A, c, sid)
    assert not run(A, lambda: A.quote_changed(sid))
    go(c, sid, "sd")
    assert lines(A, sid)[-1] == ("SD card", 25) and run(A, lambda: A.quote_changed(sid))["total"] == fam + 25
    assert "SD card was taken off the quote." in go(c, sid, "link")
    assert total(A, sid) == fam and run(A, lambda: A.quote_changed(sid))
    go(c, sid, "usb")
    assert not run(A, lambda: A.quote_changed(sid))
    book(c, sid)
    assert one(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0] == "booked"
    before = lines(A, sid)
    go(c, sid, "link")
    assert lines(A, sid) == before
    r = c.post(f"/session/{sid}/quote/replace", environ_base=E, follow_redirects=True).get_data(as_text=True)
    assert f"It follows how the photos go out now: ${fam:,.2f}, was ${fam + 25:,.2f}." in r
    assert total(A, sid) == fam
    go(c, sid, "disc")
    assert lines(A, sid)[-1] == ("CD or DVD", 25)

def test_taken_off_by_hand_it_stays_off_until_added_again(studio):
    A, c = studio
    sid = new_session(A, delivery_method="usb")
    add(c, sid)
    fam = total(A, sid) - 25
    drop(A, c, sid, "USB drive")
    add(c, sid, "extra_person")
    go(c, sid, "sd")
    c.post(f"/session/{sid}/quote/discount", data={"pct": "0"}, environ_base=E)
    assert total(A, sid) == fam + 25
    assert 'value="_media"' in c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)
    add(c, sid, "_media")
    assert lines(A, sid)[-1] == ("SD card", 25) and total(A, sid) == fam + 50
    assert "already on this quote" in add(c, sid, "_media") and total(A, sid) == fam + 50
    assert 'value="_media"' not in c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)

def test_it_is_never_a_quote_by_itself(studio):
    A, c = studio
    sid = new_session(A)
    go(c, sid, "usb")
    assert lines(A, sid) == []
    add(c, sid)
    drop(A, c, sid, lines(A, sid)[0][0])
    assert lines(A, sid) == []
    link = new_session(A)
    add(c, link)
    assert "go out on a drive, card, or disc" in add(c, link, "_media") and len(lines(A, link)) == 1

def test_at_0_there_is_no_line_and_no_row_on_the_clients_price_list(studio):
    A, c = studio
    assert "Storage media" in c.get("/fees/sheet", environ_base=E).get_data(as_text=True)
    price(A, 0)
    sid = new_session(A, delivery_method="usb")
    add(c, sid)
    assert len(lines(A, sid)) == 1
    assert "Storage media" not in c.get("/fees/sheet", environ_base=E).get_data(as_text=True)
    assert "Storage media" in c.get("/settings?tab=prices", environ_base=E).get_data(as_text=True)

def test_a_new_price_reaches_new_quotes_and_a_requote_only(studio):
    A, c = studio
    sid = new_session(A, delivery_method="usb")
    add(c, sid)
    price(A, 40)
    go(c, sid, "sd")
    assert lines(A, sid)[-1] == ("SD card", 25)
    c.post(f"/session/{sid}/quote/requote", environ_base=E)
    assert lines(A, sid)[-1] == ("SD card", 40)
    price(A, 0)
    c.post(f"/session/{sid}/quote/requote", environ_base=E)
    assert len(lines(A, sid)) == 1

def test_removed_from_the_price_list_and_typed_again_it_is_the_same_item(studio):
    A, c = studio
    items = run(A, lambda: A.current_schedule()["items"])
    n = [i["key"] for i in items].index("_media")
    form_ = {"fees_posted": "1", **{f"fee_label_{i}": it["label"] for i, it in enumerate(items)},
             **{f"fee_amt_{i}": str(it["amount"]) for i, it in enumerate(items)}, **{f"fee_tax_{i}": "1" for i in range(len(items))}}
    c.post("/settings", data={**form_, f"fee_del_{n}": "1"}, environ_base=E)
    assert "_media" not in run(A, lambda: [i["key"] for i in A.current_schedule()["items"]])
    del form_[f"fee_label_{len(items) - 1}"], form_[f"fee_amt_{len(items) - 1}"]
    c.post("/settings", data={"fees_posted": "1", "new_label": "Storage media", "new_amount": "15"}, environ_base=E)
    assert run(A, lambda: next(i["amount"] for i in A.current_schedule()["items"] if i["key"] == "_media")) == 15

    import settings_io
    assert "_media" in [i["key"] for i in settings_io._fees(items)]

def test_discount_tax_deposit_installments_refund_and_the_books(studio):

    A, c = studio
    run(A, lambda: A._put_setting("taxes", json.dumps([dict(key="st", name="Sales tax", rate=10, included=False, default=True)])))
    def fam300():
        items = [dict(i, amount=300) if i["key"] == "family" else i for i in A.current_schedule()["items"]]
        A.x("UPDATE fee_schedules SET items=? WHERE id=?", (json.dumps(items), A.current_schedule()["id"]))
    run(A, fam300)
    sid = new_session(A, delivery_method="usb", shoot_date=day(20))
    add(c, sid)
    assert [a for _l, a in lines(A, sid)] == [300, 25, 32.5]
    c.post(f"/session/{sid}/quote/discount", data={"pct": "20", "reason": "friends"}, environ_base=E)
    assert [a for _l, a in lines(A, sid)] == [300, 25, -65, 26] and total(A, sid) == 286
    c.post(f"/session/{sid}/quote/discount", data={"pct": "100"}, environ_base=E)
    assert total(A, sid) == 0
    c.post(f"/session/{sid}/quote/discount", data={"pct": "20"}, environ_base=E)
    vid = send(A, c, sid)
    book(c, sid)
    c.post(f"/session/{sid}/installments", data={"n": "2"}, environ_base=E)
    t = run(A, lambda: A.totals(sid))
    assert t["quoted"] == 286 and t["deposit_req"] == 100
    assert [p["amount"] for p in run(A, lambda: A.payment_schedule(sid))] == [93, 93]
    def shows(url):
        page = c.get(url, environ_base=E, follow_redirects=True).get_data(as_text=True)
        assert "USB drive" in page, url
        return page
    assert "$25.00" in shows(f"/quote/{vid}")
    assert "286" in shows(f"/session/{sid}/agreement")
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "deposit", "amount": "100", "method": "cash"}, environ_base=E)
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "balance", "amount": "186", "method": "cash"}, environ_base=E)
    assert "$25.00" in shows(f"/session/{sid}/invoice")
    assert run(A, lambda: A.totals(sid)["due"]) == 0
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "refund", "amount": "22", "method": "cash"}, environ_base=E)
    t = run(A, lambda: A.totals(sid))
    assert (t["quoted"], t["paid"]) == (286, 264) and lines(A, sid)[1] == ("USB drive", 25)

    got = run(A, lambda: A.year_summary(int(day(0)[:4])))
    assert (got["net"], round(got["tax"], 2)) == (264, 24)

def test_untaxed_in_settings_it_carries_no_tax(studio):
    A, c = studio
    run(A, lambda: A._put_setting("taxes", json.dumps([dict(key="st", name="Sales tax", rate=10, included=False, default=True)])))
    price(A, 25, taxable=False)
    sid = new_session(A, delivery_method="usb")
    add(c, sid)
    fam = lines(A, sid)[0][1]
    assert total(A, sid) == round(fam * 1.1 + 25, 2)

def test_a_group_events_family_pays_the_events_price(studio):
    A, c = studio
    c.post("/setup/shoot", data={"preset_families": "1", "preset_events": "1"}, environ_base=E)
    c.post("/events", data={"name": "Spring day", "date": day(9)}, environ_base=E)
    sql(A, "UPDATE events SET billing='families', family_price=35")
    sid = new_session(A, "event", event_id=1, delivery_method="usb")
    run(A, lambda: A._price_family(sid, A.q("SELECT * FROM events", one=True)))
    assert lines(A, sid) == [("Spring day - family session", 35)]
    add(c, sid, "_media")
    assert total(A, sid) == 60

def test_a_session_on_a_plan_stays_billed_on_the_plan(studio):
    A, c = studio
    head = new_session(A)
    add(c, head)
    sid = new_session(A, plan_of=head)
    go(c, sid, "usb")
    assert lines(A, sid) == [] and run(A, lambda: A.billed_on_plan(sid))

def test_booked_without_a_quote_and_paid_it_stays_as_billed(studio):
    A, c = studio
    sid = new_session(A, stage="booked", delivery_method="usb")
    add(c, sid)
    assert lines(A, sid)[-1] == ("USB drive", 25)
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "deposit", "amount": "100", "method": "cash"}, environ_base=E)
    go(c, sid, "link")
    assert lines(A, sid)[-1] == ("USB drive", 25)

def test_a_quote_from_before_has_no_such_price_and_never_gets_the_line_by_itself(studio):
    A, c = studio
    run(A, lambda: A.x("UPDATE fee_schedules SET items=?", (json.dumps([i for i in A.current_schedule()["items"] if i["key"] != "_media"]),)))
    sid = new_session(A, delivery_method=None)
    add(c, sid)
    fam = lines(A, sid)
    run(A, lambda: A._put_setting("media_price_2_0", ""))
    run(A, lambda: A.approve_prices(1, on="2026-11-18"))
    run(A, A.media_price_upgrade)
    run(A, A.media_price_upgrade)
    now = run(A, A.current_schedule)
    assert now["id"] == 2 and now["items"][-1] == {"key": "_media", "label": "Storage media", "amount": 0, "unit": "flat"}
    assert run(A, lambda: A.sched_name(2)) == "Prices as of Nov 18, 2026"
    price(A, 30)
    go(c, sid, "sd")
    c.post(f"/session/{sid}/quote/discount", data={"pct": "0"}, environ_base=E)
    assert lines(A, sid) == fam

def test_a_1_9_studio_keeps_every_total_and_its_approved_prices(tmp_path, monkeypatch):
    import datakey
    import db
    import test_upgrade_from_190 as U
    from test_upgrade_from_190 import _open_studio
    A, c = _open_studio(tmp_path, monkeypatch)
    ask = {t: f"SELECT * FROM {t} ORDER BY 1" for t in ("lines", "payments", "quote_versions", "bill_snapshots", "doc_numbers", "charges")}
    ask["quotes"] = "SELECT session_id, schedule_id, discount_pct, created, expires, sent FROM quotes ORDER BY 1"
    ask["sessions"] = "SELECT id, delivery_method, stage FROM sessions ORDER BY 1"
    con = db.connect(tmp_path / "crm.db", key=datakey.unwrap_password(U.PASSWORD, tmp_path / "keyring.json"))
    had = {k: [tuple(r) for r in con.execute(s)] for k, s in ask.items()}
    old = con.execute("SELECT id, items FROM fee_schedules ORDER BY id DESC LIMIT 1").fetchone()
    approved = json.loads(con.execute("SELECT value FROM settings WHERE key='price_approvals'").fetchone()[0])
    con.close()
    assert had["lines"] and had["quotes"]
    U._sign_in(A, c, time.time() + 30)
    for k, s in ask.items():
        assert [tuple(r)[:len(had[k][0])] for r in U._sql(A, s)] == had[k], k
    cur = run(A, A.current_schedule)
    assert cur["items"][:-1] == json.loads(old[1]) and (cur["items"][-1]["key"], cur["items"][-1]["amount"]) == ("_media", 0)
    assert run(A, lambda: A.prices_approved(cur["id"])) == (str(old[0]) in approved)

    for sid, in U._sql(A, "SELECT session_id FROM quotes"):
        was = [r for r in had["lines"] if r[1] == sid and r[1]]
        run(A, lambda: A.reapply_discount(sid))
        assert not U._sql(A, "SELECT 1 FROM lines WHERE session_id=? AND fee_key='_media'", (sid,)), was

TAX = json.dumps([dict(key="st", name="Sales tax", rate=10, included=False, default=True)])

def test_the_clients_statement_charges_the_drive_with_the_session(studio):

    A, c = studio
    run(A, lambda: A._put_setting("taxes", TAX))
    sid = new_session(A, delivery_method="usb", shoot_date=day(20))
    add(c, sid)
    book(c, sid)
    c.post(f"/session/{sid}/invoice/issue", data={"sample_ok": "1"}, environ_base=E)
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "deposit", "amount": "100", "method": "cash"}, environ_base=E)
    page = c.get("/client/1/statement", environ_base=E).get_data(as_text=True)
    assert "$357.50" in page and "$257.50" in page and "$330.00" not in page

def test_the_years_csv_files_count_the_drive_and_its_tax(studio):

    import csv
    import io
    A, c = studio
    run(A, lambda: A._put_setting("taxes", TAX))
    sid = new_session(A, delivery_method="usb", shoot_date=day(20))
    add(c, sid)
    book(c, sid)
    c.post(f"/session/{sid}/money", data={"what": "payment", "kind": "balance", "amount": "357.50", "method": "cash"}, environ_base=E)
    files = {n: list(csv.reader(io.StringIO(b.decode("utf-8-sig")))) for n, b, *_ in run(A, lambda: A.accounts_files(int(day(0)[:4])))}
    pay = dict(zip(files["payments.csv"][0], files["payments.csv"][1]))
    tax = dict(zip(files["sales-tax.csv"][0], files["sales-tax.csv"][1]))
    assert float(pay["amount"]) == 357.5
    assert (float(tax["taxable amount"]), float(tax["sales tax"])) == (325, 32.5)

def test_an_organizers_quote_has_one_line_however_many_come(studio):

    A, c = studio
    c.post("/setup/shoot", data={"preset_families": "1", "preset_events": "1"}, environ_base=E)
    c.post("/events", data={"name": "Spring day", "date": day(9)}, environ_base=E)
    sql(A, "UPDATE events SET billing='organizer', org_price=40, org_per='person'")
    org = new_session(A, "event", payer_event=1, delivery_method="usb")
    for _ in range(2):
        new_session(A, "event", event_id=1)
    run(A, lambda: A._org_line(1))
    assert lines(A, org) == [("Spring day, per family x 2", 80), ("USB drive", 25)] and total(A, org) == 105
    new_session(A, "event", event_id=1)
    run(A, lambda: A._org_line(1))
    assert sorted(lines(A, org)) == [("Spring day, per family x 3", 120), ("USB drive", 25)] and total(A, org) == 145
    quote = c.get(f"/session/{org}/quote/preview", environ_base=E).get_data(as_text=True)
    assert "USB drive" in quote and "$145.00" in quote

def test_delivery_changed_after_the_quote_was_sent_is_a_changed_quote_even_without_a_line(studio):
    A, c = studio
    price(A, 0)
    sid = new_session(A, delivery_method="usb", shoot_date=day(20))
    add(c, sid)
    vid = send(A, c, sid)
    assert not run(A, lambda: A.quote_changed(sid))
    go(c, sid, "link")
    assert run(A, lambda: A.quote_changed(sid))
    r = c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E, follow_redirects=True)
    assert "This quote changed since you sent it." in r.get_data(as_text=True)
    assert one(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0] == "quoted"
    go(c, sid, "usb")
    assert not run(A, lambda: A.quote_changed(sid))
    go(c, sid, "link")
    new = send(A, c, sid)
    assert new != vid and not run(A, lambda: A.quote_changed(sid))
    book(c, sid)
    assert one(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0] == "booked"

