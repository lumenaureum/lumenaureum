import html
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, run, sql
from journey_walker import Walker
from test_305_journeys import quoted

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def page_of(sid, hid=1):
    return f"/c/{hid}?s={sid}"

def notice(c):
    with c.session_transaction() as s_:
        return s_.get("notice") or ""

def booked(A, c, type_="family", **cols):
    sid = new_session(A, type_, "inquiry", shoot_date=day(14), delivery_method="usb", **cols)
    quoted(A, c, sid)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    return sid

def pay_deposit(A, sid):
    short = run(A, lambda: A.totals(sid)["deposit_short"])
    assert short > 0
    sql(A, "INSERT INTO payments (session_id, kind, amount, received, method) VALUES (?, 'deposit', ?, ?, 'cash')",
        (sid, short, day(0)))

def shoot(A, c, sid):
    sql(A, "UPDATE sessions SET shoot_date=? WHERE id=?", (day(0), sid))
    w = Walker(A, c)
    w.open(page_of(sid))
    w.tap("Shoot done")
    assert one(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0] == "shot"
    return w

def asks_for_the_balance(A, c, sid):
    w = Walker(A, c)
    w.open(page_of(sid))
    task = one(A, "SELECT done FROM tasks WHERE session_id=? AND title='Send invoice'", (sid,))
    return task[0] is None and not one(A, "SELECT 1 FROM invoice_sent WHERE session_id=?", (sid,)) and \
        "waiting on the client" not in w.text()

def mark_sent_on_the_invoice(A, c, sid):
    w = Walker(A, c)
    w.open(f"/session/{sid}/invoice")
    w.tap("Issue", exact=False)
    w.open(f"/session/{sid}/invoice")
    w.tap("Mark sent", exact=False)
    assert one(A, "SELECT number FROM invoice_sent WHERE session_id=?", (sid,))
    return w

@pytest.mark.parametrize("paid", ["after", "before"])
def test_r2_mark_sent_on_the_invoice_page_does_not_count_as_the_balance_invoice(studio, paid):
    A, c = studio
    sid = booked(A, c)
    if paid == "after":
        w = mark_sent_on_the_invoice(A, c, sid)
        assert any(l_.startswith("post /task/") for l_ in w.log), w.log
        pay_deposit(A, sid)
    else:
        w = Walker(A, c)
        w.open(f"/session/{sid}/invoice")
        w.tap("Issue", exact=False)
        pay_deposit(A, sid)
        w.open(f"/session/{sid}/invoice")
        w.tap("Mark sent", exact=False)
    shoot(A, c, sid)
    assert asks_for_the_balance(A, c, sid)

    mark_sent_on_the_invoice(A, c, sid)
    w.open(page_of(sid))
    assert one(A, "SELECT 1 FROM invoice_sent WHERE session_id=?", (sid,))
    assert one(A, "SELECT done FROM tasks WHERE session_id=? AND title='Send invoice'", (sid,))[0]

def test_r2_an_invoice_for_the_whole_price_sent_before_the_shoot_stays_sent(studio):
    A, c = studio
    sid = booked(A, c)
    pay_deposit(A, sid)
    mark_sent_on_the_invoice(A, c, sid)
    shoot(A, c, sid)
    assert not asks_for_the_balance(A, c, sid)

def bill(c, sid):

    page = c.get(f"/session/{sid}/invoice", environ_base=E).get_data(as_text=True)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page.split('<div class="page">', 1)[1])).split())

def issued(A, sid):
    return one(A, "SELECT number FROM doc_numbers WHERE session_id=? AND kind='INV'", (sid,))[0]

@pytest.mark.parametrize("paid", [True, False])
def test_r5_after_the_shoot_the_invoice_to_send_shows_the_deposit_as_paid_and_only_the_balance_due(studio, paid):
    A, c = studio
    sid = booked(A, c)
    mark_sent_on_the_invoice(A, c, sid)
    first = issued(A, sid)
    copy = one(A, "SELECT data, html FROM bill_snapshots WHERE number=?", (first,))
    dep, total = run(A, lambda: (A.totals(sid)["deposit_req"], A.totals(sid)["quoted"]))
    if paid:
        pay_deposit(A, sid)
    assert "Deposit due now" in bill(c, sid) and first in bill(c, sid)
    shoot(A, c, sid)
    left = total - dep if paid else total
    draft = bill(c, sid)
    assert issued(A, sid) == first and "DRAFT" in draft and f"Replaces {first}" in draft
    mark_sent_on_the_invoice(A, c, sid)
    second, says = issued(A, sid), bill(c, sid)
    assert second != first and second in says and f"Replaces {first}" in says and "DRAFT" not in says
    assert "Deposit due now" not in says and "Deposit invoice" not in says
    assert f"Balance due ${left:,.2f}" in says and (f"deposit, cash ${dep:,.2f}" in says) is paid, says

    assert tuple(one(A, "SELECT data, html FROM bill_snapshots WHERE number=?", (first,))) == tuple(copy)
    assert one(A, "SELECT kind FROM doc_numbers WHERE number=?", (first,))[0] == "INV-replaced:" + first
    assert round(one(A, "SELECT SUM(amount) FROM charges WHERE session_id=?", (sid,))[0], 2) == round(total, 2)

    sql(A, "INSERT INTO payments (session_id, kind, amount, received, method) VALUES (?, 'balance', 5, ?, 'cash')", (sid, day(0)))
    assert issued(A, sid) == second and f"Balance due ${left:,.2f}" in bill(c, sid)

def test_r5_a_deposit_invoice_already_paid_in_full_stays_as_issued(studio):
    A, c = studio
    sid = booked(A, c)
    mark_sent_on_the_invoice(A, c, sid)
    first = issued(A, sid)
    due = run(A, lambda: A.totals(sid)["due"])
    sql(A, "INSERT INTO payments (session_id, kind, amount, received, method) VALUES (?, 'balance', ?, ?, 'cash')", (sid, due, day(0)))
    shoot(A, c, sid)
    assert "DRAFT" not in bill(c, sid) and first in bill(c, sid) and issued(A, sid) == first

def test_r5_a_type_paid_before_the_shoot_gets_its_balance_invoice_once_the_deposit_is_in(studio):
    A, c = studio
    with A.app.app_context():
        A._save_rules(BEFORE_TYPES=["family"], BALANCE_BEFORE_DAYS=3)
    sid = booked(A, c)
    w = Walker(A, c)
    w.open(f"/session/{sid}/invoice")
    w.tap("Issue", exact=False)
    first = issued(A, sid)
    c.post(f"/session/{sid}/invoice/deposit-sent", data={}, environ_base=E)
    assert "Deposit due now" in bill(c, sid) and issued(A, sid) == first
    pay_deposit(A, sid)
    assert f"Replaces {first}" in bill(c, sid)
    mark_sent_on_the_invoice(A, c, sid)
    says = bill(c, sid)
    assert issued(A, sid) != first and "Balance due $" in says and "Deposit due now" not in says

def test_r5_net_terms_never_start_again_with_the_balance_invoice(studio):

    A, c = studio
    with A.app.app_context():
        A._save_rules(NET_TERMS_TYPES=["family"])
    sid = booked(A, c)
    mark_sent_on_the_invoice(A, c, sid)
    first = issued(A, sid)
    sql(A, "UPDATE doc_numbers SET issued=? WHERE number=?", (day(-20), first))
    pay_deposit(A, sid)
    shoot(A, c, sid)
    want = run(A, lambda: A.long_date(A.balance_due_date(None, "family", issued=day(-20))))
    assert f"Due by {want}" in bill(c, sid)
    mark_sent_on_the_invoice(A, c, sid)
    assert issued(A, sid) != first and f"Due by {want}" in bill(c, sid)

from test_studio_page import env as site
from test_studio_site_release import php_site, upload
from test_w15_today import _review

ASKS = "Who is being photographed? Nobody is ticked yet."

def subjects(A, sid):
    con = A.connect()
    try:
        return [r_[0] for r_ in con.execute("SELECT p.name FROM session_people sp JOIN people p ON p.id=sp.person_id "
                                            "WHERE sp.session_id=? ORDER BY p.id", (sid,))]
    finally:
        con.close()

def newest(A):
    return tuple(one(A, "SELECT id, household_id FROM sessions ORDER BY id DESC LIMIT 1"))

def seniors_too(c):
    c.post("/setup/shoot", data={"preset_families": "1", "preset_seniors": "1", "preset_newborn": "1"}, environ_base=E)

def test_r1_a_senior_inquiry_from_the_public_form_ticks_nobody_and_stays_so_when_moved(site):
    A, c, S, tmp, web = site
    seniors_too(c)
    _review(A, c, S, web, dict(name="Renee Pruitt", email="renee@example.com", type="senior",
                               message="My son Caleb is a senior and we would love photos."))
    w = Walker(A, c)
    w.open("/")
    w.tap("Add as a client")
    sid, hid = newest(A)
    assert one(A, "SELECT type FROM sessions WHERE id=?", (sid,))[0] == "senior"
    assert subjects(A, sid) == []

def test_r1_filed_under_a_client_then_moved_the_sender_is_never_ticked(site):
    A, c, S, tmp, web = site
    seniors_too(c)
    for hid_, who in ((90, "Osgood"), (91, "Tull")):
        sql(A, "INSERT INTO households (id, name) VALUES (?, ?)", (hid_, who + " Family"))
        sql(A, "INSERT INTO people (household_id, name, role) VALUES (?, ?, 'parent')", (hid_, "Vera " + who))
    _review(A, c, S, web, dict(name="Renee Pruitt", email="renee@example.com", type="senior", message="For my son Caleb."))
    w = Walker(A, c)
    w.open("/")
    w.type_in("client", "Osgood Family #90")
    w.tap("Add to this client")
    sid, hid = newest(A)
    assert hid == 90 and subjects(A, sid) == []
    w.open(page_of(sid, hid))
    w.type_in("client", "Tull Family #91")
    w.tap("Move to this client")
    assert newest(A) == (sid, 91) and subjects(A, sid) == []
    w.open(page_of(sid, 91))
    w.tap("Make it a new client")
    assert newest(A)[1] not in (90, 91) and subjects(A, sid) == []

def test_r1_a_family_inquiry_from_the_public_form_still_ticks_the_sender(site):
    A, c, S, tmp, web = site
    _review(A, c, S, web, dict(name="Pat Visitor", email="pat@example.com", type="family", message="Fall photos?"))
    w = Walker(A, c)
    w.open("/")
    w.tap("Add as a client")
    assert subjects(A, newest(A)[0]) == ["Pat Visitor"]

@pytest.mark.parametrize("type_", ["senior", "newborn"])
def test_r1_a_new_contact_and_a_typed_inquiry_tick_nobody(studio, type_):
    A, c = studio
    seniors_too(c)
    w = Walker(A, c)
    w.open("/contact/new")
    w.type_in("contact_name", "Renee Pruitt")
    w.type_in("email", "renee@example.com")
    w.tap("Save and start an inquiry")
    w.tap({"senior": "Senior portraits", "newborn": "Newborn"}[type_], exact=False)
    w.tap("Create inquiry")
    sid, hid = newest(A)
    assert one(A, "SELECT type FROM sessions WHERE id=?", (sid,))[0] == type_ and subjects(A, sid) == []

def test_r1_an_imported_client_s_inquiry_ticks_nobody(studio):
    import io
    A, c = studio
    seniors_too(c)
    r = c.post("/clients/import", data={"file": (io.BytesIO(b"Name,Email\r\nRenee Pruitt,renee@example.com\r\n"), "clients.csv")},
               content_type="multipart/form-data", environ_base=E)
    w = Walker(A, c)
    w.open(r.location)
    w.tap("Import", exact=False)
    hid = one(A, "SELECT household_id FROM people WHERE name='Renee Pruitt'")[0]
    w.open(f"/inquiry?hid={hid}")
    w.tap("Senior portraits", exact=False)
    w.tap("Create inquiry")
    assert newest(A)[1] == hid and subjects(A, newest(A)[0]) == []

def test_r4_the_session_asks_who_is_photographed_until_someone_is_ticked_and_holds_nothing_up(studio):
    A, c = studio
    seniors_too(c)
    sql(A, "INSERT INTO households (id, name) VALUES (70, 'Boyd')")
    sql(A, "INSERT INTO people (id, household_id, name, role, is_minor, birth_year) VALUES (70, 70, 'Tessa Boyd', 'adult', 1, ?)",
        (A.today().year - 17,))
    w = Walker(A, c)
    w.open("/inquiry?hid=70")
    w.tap("Senior portraits", exact=False)
    w.tap("Create inquiry")
    sid, _hid = newest(A)
    assert subjects(A, sid) == [] and w.sees(ASKS), w.text()[:600]

    quoted(A, c, sid)
    c.post(f"/session/{sid}/quick", data={"act": "book"}, environ_base=E)
    assert one(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0] == "booked"
    w.open(page_of(sid, 70))
    assert w.sees(ASKS)

    w.tap("Tick them in Edit details", exact=False)
    w.choose("subjects", "70")
    w.tap("Save details")
    w.open(page_of(sid, 70))
    assert not w.sees(ASKS)
    assert one(A, "SELECT 1 FROM documents WHERE session_id=? AND kind='release' AND about_person=70", (sid,))

def test_r4_a_place_an_organizer_and_an_ended_session_are_never_asked(studio):
    A, c = studio
    c.post("/setup/shoot", data={"preset_families": "1", "preset_realestate": "1"}, environ_base=E)
    ev = sql(A, "INSERT INTO events (name, date) VALUES ('Party', ?)", (day(9),)).lastrowid
    lost = new_session(A, "family", "lost")
    payer = new_session(A, "family", "inquiry", payer_event=ev)
    asked = new_session(A, "family", "inquiry")
    w = Walker(A, c)
    for sid, asks in ((lost, False), (payer, False), (asked, True)):
        w.open(page_of(sid))
        assert w.sees(ASKS) is asks, sid
    place = run(A, lambda: next((k_ for k_ in A.C.SESSION_TYPES if A.C.is_place(k_)), None))
    assert place
    w.open(page_of(new_session(A, place, "inquiry")))
    assert not w.sees(ASKS)

def test_r6_a_shared_row_shows_each_link_and_passphrase_with_its_own_copy_button(studio):
    A, c = studio
    a = dict(what="Agreement", verb="Show the signing links and passphrases", form="esign_agreement", sid=1, links=[
        dict(who="Renee Pruitt", link="https://x.test/l/a/#k=K1&c=1", message="For Renee: https://x.test/l/a/#k=K1&c=1",
             word="amber fox river stone lamp", given="phone call"),
        dict(who="Lorne Pruitt", link="https://x.test/l/b/#k=K2", word="", given="")])
    with A.app.test_request_context():
        out = A.app.jinja_env.from_string('{% import "_ui.html" as ui with context %}{{ ui.step_row(a, "/b") }}').render(a=a)
    from journey_walker import parse
    w = Walker(A, c)
    w.url, w.root = "/x", parse(out)
    w.tap("Show the signing links and passphrases")
    copies = [n for n in w.root.iter() if n.tag == "button" and n.has("data-copy")]
    assert [n.words() for n in copies] == ["Copy the link", "Copy the passphrase", "Copy the link"]
    got = ["".join(t_ for t_ in w.by_id(n.attrs["data-copy"][1:]).text if isinstance(t_, str)) for n in copies]
    assert got == ["For Renee: https://x.test/l/a/#k=K1&c=1", "amber fox river stone lamp", "https://x.test/l/b/#k=K2"]
    t = w.text()
    assert t.count("Send the link and the passphrase separately: you chose to give the passphrase by phone call.") == 1

def test_r9_the_drive_row_never_asks_for_originals_that_are_already_in(studio):
    from journey_env import jpeg
    from test_305_journeys import upload as put
    A, c = studio
    c.post("/settings/retouch", data={}, environ_base=E)
    sid = new_session(A, "family", "shot", shoot_date=day(-3), delivery_method="usb")
    w = Walker(A, c)
    w.open(page_of(sid))
    assert "Upload original photos comes first" in w.text()
    w.upload("raw", [("DSC_1.NEF", b"II*\x00" + b"r" * 400)], put, sid)
    w.open(page_of(sid))
    assert "Back up the originals: only one copy so far" in w.text()
    assert "Upload original photos comes first" not in w.text()
    assert "Only one copy of the originals so far." in w.by_id("row-sd_shipped").words()

def test_r10_mark_delivered_on_a_sealed_drive_closes_the_organizers_delivery_step(tmp_path, monkeypatch):
    import helpers_arca as H
    from clockpin import freeze_clock
    from helpers import fresh_modules, signed_in_client
    H.env_vars(tmp_path, monkeypatch)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    hid, sid = H.new_arca_session(A, c)
    ev = sql(A, "INSERT INTO events (name, date) VALUES ('Birthday', ?)", (day(-2),)).lastrowid
    sql(A, "UPDATE sessions SET payer_event=?, stage='shot', shoot_date=? WHERE id=?", (ev, day(-2), sid))
    run(A, lambda: A.sync_workflow_tasks(sid))
    title = "Deliver the organizer's copies"
    assert one(A, "SELECT done FROM tasks WHERE session_id=? AND title=?", (sid, title))[0] is None
    H.photos(c, sid, 1)
    H.make(c, sid, "drive")
    w = Walker(A, c)
    w.open(f"/session/{sid}/sealed-file")
    w.tap("Mark delivered")
    w.open(page_of(sid, hid))
    assert one(A, "SELECT done FROM tasks WHERE session_id=? AND title=?", (sid, title))[0]
    assert not any(a_["what"] == title for a_ in run(A, lambda: A.build_actions(sid)))

from test_320_19 import _closed_usb_with_proofs, site as gallery_site

def test_r11_sharing_a_download_gallery_beside_a_drive_says_its_photos_are_saved_again(gallery_site):
    from helpers_arca import photos
    st = gallery_site
    sid = _closed_usb_with_proofs(st, True)
    for stage in ("shot", "closed"):
        st.q("UPDATE sessions SET stage=? WHERE id=?", (stage, sid))
        if stage == "shot":
            photos(st.c, sid, 1)
        w = Walker(st.A, st.c)
        w.open(f"/session/{sid}")
        assert w.offers("Build the download gallery")
        note_ = [n for n in w.root.iter() if n.attrs.get("id") == "gal-resaved"]
        assert len(note_) == 1 and "is saved again in standard color" in note_[0].words() and w._visible(note_[0])[0], stage

    st.q("INSERT OR REPLACE INTO settings (key, value) VALUES ('deliver_originals', '1')")
    w.open(f"/session/{sid}")
    assert w.offers("Build the download gallery") and w.by_id("gal-resaved") is None

def test_r13_a_minor_by_age_is_told_to_change_the_age_not_to_untick_minor(studio):
    A, c = studio
    said = []
    for name, age in (("Caleb Pruitt", "17"), ("Ada Pruitt", "30")):
        w = Walker(A, c)
        w.open("/client/1")
        form = next(n for n in w.root.iter() if n.tag == "form" and n.attrs.get("id") == "pnew")
        for k_, v_ in (("name", name), ("relation", "son"), ("age", age)):
            next(n for n in form.iter() if n.attrs.get("name") == k_).attrs["value"] = v_
        next(n for n in form.iter() if n.attrs.get("name") == "is_minor").attrs["checked"] = ""
        w.tap("Add person", within=form)
        said.append(w.text())
    assert "Caleb Pruitt is 17" in said[0] and "Change the age if that is wrong." in said[0] and "Untick Minor" not in said[0]
    assert "Untick Minor if that is wrong." in said[1]

def test_r14_an_inquiry_with_no_notes_says_no_message_yet(studio):
    A, c = studio
    w = Walker(A, c)
    w.open("/inquiry?hid=1")
    w.tap("Family", exact=False)
    w.tap("Create inquiry")
    box = w.by_id("message").words()
    assert "No message yet." in box and "noted by you" not in box and "only the inquiry" not in box
    assert "Dana Hollis" in box and "Your note" not in box

def test_r16_history_names_the_parent_who_signed_the_minors_release(studio):
    A, c = studio
    kid = sql(A, "INSERT INTO people (household_id, name, role, is_minor, birth_year) VALUES (1, 'Caleb Hollis', 'child', 1, ?)",
              (A.today().year - 17,)).lastrowid
    sql(A, "UPDATE people SET role='parent' WHERE name='Dana Hollis'")
    w = Walker(A, c)
    w.open("/inquiry?hid=1")
    w.tap("Family", exact=False)
    w.tap("Create inquiry")
    sid, _hid = newest(A)
    did = one(A, "SELECT id FROM documents WHERE session_id=? AND kind='release' AND about_person=?", (sid, kid))[0]

    run(A, lambda: A.mark_document_signed(did, "Signed online with Signatures"))
    said = one(A, "SELECT action FROM audit WHERE action LIKE 'Marked the release signed%'")[0]
    assert said == "Marked the release signed by Dana Hollis for Caleb Hollis (Signed online with Signatures)"

def test_r16_approving_a_types_terms_reads_as_a_sentence(studio):
    A, c = studio
    seniors_too(c)
    from test_rc1_fixes import notice as notice_
    w = Walker(A, c)
    w.open("/settings/type/senior/walk/99")
    w.tap("Approve this document")
    assert "The Senior portraits terms are approved." in w.text() and "'s terms are approved" not in w.text(), notice_(c)

def test_r16_one_file_in_the_way_is_this_file(site):
    from test_studio_page import switch_on
    A, c, S, tmp, web = site
    (web / "index.html").write_bytes(b"<h1>my old page</h1>")
    switch_on(c)
    upload(c, S)
    w = Walker(A, c)
    w.open("/settings/studio-page")
    form = w.by_id("replace-theirs")
    assert form.attrs["data-confirm"].startswith("Replace this file on your web host") and "these" not in form.attrs["data-confirm"]
    assert form.words() == "Replace this file"

def test_r16_steps_for_this_session_names_the_delivery_as_its_row_does(studio):
    A, c = studio
    c.post("/settings/retouch", data={}, environ_base=E)
    sid = new_session(A, "family", "shot", shoot_date=day(-3), delivery_method="link")
    w = Walker(A, c)
    w.open(page_of(sid))
    row = "Deliver the photos once the gallery is built"
    assert row in w.text()
    w.open(f"/session/{sid}/steps")
    assert row in w.text() and "Mail the QR letter" not in w.text()

def test_r18_a_session_marked_shot_a_day_early_leaves_next_two_weeks(studio):
    A, c = studio
    sid = booked(A, c)
    sql(A, "UPDATE sessions SET shoot_date=? WHERE id=?", (day(1), sid))
    w = Walker(A, c)
    w.open("/")
    assert "Shoot: Hollis" in w.by_id("two-weeks").words()
    w.open(page_of(sid))
    w.tap("Mark shot", exact=False) if w.offers("Mark shot", exact=False) else w.tap("Skip to Shot")
    assert one(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0] == "shot"
    w.open("/")
    assert "Shoot:" not in w.by_id("two-weeks").words()

@pytest.mark.skipif(not shutil.which("pdftotext"), reason="needs pdftotext (poppler-utils)")
def test_r19_the_sealed_file_letter_is_headed_and_signed_with_the_business_name(tmp_path, monkeypatch):
    import helpers_arca as H
    from clockpin import freeze_clock
    from helpers import fresh_modules, signed_in_client
    H.env_vars(tmp_path, monkeypatch)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    _hid, sid = H.new_arca_session(A, c)
    for k_, v_ in (("photographer_name", "Dale Ferris"), ("business_name", "Heron Lane Photography"), ("studio_name", "")):
        sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k_, v_))
    H.photos(c, sid, 1)
    H.make(c, sid, "drive")
    w = Walker(A, c)
    w.open(f"/session/{sid}/sealed-file")
    href = w.find("Letter with the passphrase").attrs["href"]

    def letter():
        pdf = c.get(href, environ_base=E).data
        return subprocess.run(["pdftotext", "-layout", "-", "-"], input=pdf, capture_output=True, check=True).stdout.decode()
    head, sig = letter().split("Dear", 1)[0], letter().split("With thanks,", 1)[1]
    assert "HERON LANE PHOTOGRAPHY" in head and "Dale Ferris" in head, head
    assert "Dale Ferris" in sig and "Heron Lane Photography" in sig, sig

    sql(A, "UPDATE settings SET value='Dale Ferris' WHERE key='business_name'")
    assert letter().split("With thanks,", 1)[1].count("Dale Ferris") == 1

def deposit_line(c, sid):
    t = " ".join(re.sub(r"<[^>]+>", " ", html.unescape(c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True))).split())
    return re.search(r"Deposit \$[\d.]+, (already paid|due when you sign)", t).group(1)

def printed(A, sid):
    did = one(A, "SELECT id FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0]
    return run(A, lambda: A.printable_document(did)["fingerprint"])

def press_on_the_agreement(A, c, sid, label):
    w = Walker(A, c)
    w.open(f"/session/{sid}/agreement")
    w.tap(label)
    return w

@pytest.mark.parametrize("way", ["Mark sent", "Mark signed"])
def test_r15_an_agreement_not_out_yet_says_a_paid_deposit_is_paid_and_keeps_saying_it(studio, way):
    A, c = studio
    sid = booked(A, c)
    assert deposit_line(c, sid) == "due when you sign"
    pay_deposit(A, sid)
    assert deposit_line(c, sid) == "already paid"
    was = printed(A, sid)
    press_on_the_agreement(A, c, sid, way)
    sql(A, "DELETE FROM payments WHERE session_id=?", (sid,))
    assert deposit_line(c, sid) == "already paid"
    if way == "Mark sent":
        assert printed(A, sid) == was

def test_r15_an_agreement_already_out_or_signed_never_changes(studio):
    A, c = studio
    sid = booked(A, c)
    press_on_the_agreement(A, c, sid, "Mark sent")
    was = printed(A, sid)
    pay_deposit(A, sid)
    assert deposit_line(c, sid) == "due when you sign" and printed(A, sid) == was

    sql(A, "DELETE FROM doc_snapshots WHERE kind='agreement_sent'")
    assert deposit_line(c, sid) == "due when you sign"
    was = printed(A, sid)
    did = one(A, "SELECT id FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0]
    run(A, lambda: A.mark_document_signed(did, "Signed online with Signatures", fingerprint=was))
    assert deposit_line(c, sid) == "due when you sign"
    press_on_the_agreement(A, c, sid, "Mark not signed")
    assert deposit_line(c, sid) == "due when you sign"

def _update_waiting(tmp_path, monkeypatch, where):

    import errno
    import json
    import sqlite3
    from helpers import HttpsClient, fresh_modules, signed_in_client
    store = tmp_path / "vault-disk"
    store.mkdir()
    (store / ".vault-root").write_text("")
    (tmp_path / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(store)}}))
    for k_, v_ in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos")):
        monkeypatch.setenv(k_, str(tmp_path / v_))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    import datakey
    from vault import backends as B, backup as BK
    signed_in_client(A)
    datakey.lock()
    A.app.test_client_class = HttpsClient
    A._unlocked_once.clear()
    base, ran = A.SCHEMA_VERSION, []
    monkeypatch.setattr(A, "SCHEMA_VERSION", base + 1)
    monkeypatch.setattr(A, "MIGRATIONS", {base + 1: lambda con: (ran.append(1), con.execute("CREATE TABLE t9 (x)"))})
    full = {"on": True}
    if where == "data":
        snap = BK.D.snapshot

        def snapshot(*a, **kw):
            if full["on"]:
                raise sqlite3.OperationalError("database or disk is full")
            return snap(*a, **kw)
        monkeypatch.setattr(BK.D, "snapshot", snapshot)
    else:
        read = B._Hashing.read

        def no_room(self, n=-1):
            if full["on"]:
                raise OSError(errno.ENOSPC, "No space left on device")
            return read(self, n)
        monkeypatch.setattr(B._Hashing, "read", no_room)
    return A, store, base, full, ran

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def _sign_in_text(A, ahead=0):
    import time
    import auth
    from helpers import TEST_PASSWORD
    c = A.app.test_client()
    r = c.post("/login", data=dict(email="owner@example.com", password=TEST_PASSWORD), environ_base=E)
    if "/login/2fa" in r.headers.get("Location", ""):
        r = c.post("/login/2fa", data=dict(code=auth.totp("JBSWY3DPEHPK3PXP", at=time.time() + ahead)), environ_base=E)
    return r, " ".join(re.sub(r"<[^>]+>", " ", html.unescape(r.get_data(as_text=True))).split())

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
@pytest.mark.parametrize("where, one_disk", [("backup", False), ("data", False), ("backup", True)])
def test_v1_signing_in_to_update_names_the_disk_that_is_full(tmp_path, monkeypatch, where, one_disk):
    A, store, base, full, ran = _update_waiting(tmp_path, monkeypatch, where)
    if not one_disk:
        monkeypatch.setattr(A, "_same_disk", lambda a, b: a == b or str(store) not in (a, b), raising=False)
    r, said = _sign_in_text(A)
    assert r.status_code == 507, said
    data = f"the studio's data folder ({tmp_path})"
    if one_disk:
        assert f"The disk that holds both {data} and your backups ({store}) is full" in said and "The disk is full" in said
    elif where == "backup":
        assert f"The disk that holds your backups ({store}) is full" in said and "The backup disk is full" in said
        assert "data folder" not in said and "data disk" not in said
    else:
        assert f"The disk that holds {data} is full" in said and "The data disk is full" in said and str(store) not in said
    assert "Nothing was updated. Free at least" in said
    assert not ran
    full["on"] = False
    r, said = _sign_in_text(A, ahead=30)
    assert r.status_code == 302, said
    con = A.connect()
    assert A._schema_version(con) == base + 1
    con.close()

def test_v1_a_full_folder_that_is_not_the_backups_is_named_as_itself(studio, tmp_path):
    A, c = studio
    e = OSError(28, "No space left on device")
    e.full_folder = str(tmp_path / "host")
    with A.app.test_request_context(environ_base=E):
        assert A.full_disk(e)[0].endswith(f"the folder {tmp_path / 'host'}") and "backups" not in A.full_disk(e)[0]

@pytest.mark.real_clock("the app measures a check's age with time.time()")
def test_v4_a_gallery_that_cannot_be_read_says_so_and_since_when(studio, monkeypatch):
    from test_310_fixes import closed_usb_gallery_online
    A, c = studio
    sid, _w = closed_usb_gallery_online(A, c)
    G = next(fn for fn in A.hooks.client_online if fn.__name__ == "client_online").__globals__
    G["LAST_CHECK"].clear()
    down = {"on": True}
    import hostfiles
    real = hostfiles.read_capped

    def read_capped(*a, **kw):
        if down["on"]:
            raise OSError("[Errno -3] Temporary failure in name resolution")
        return real(*a, **kw)
    monkeypatch.setattr(hostfiles, "read_capped", read_capped)

    def check():
        import jobs
        w = Walker(A, c)
        w.open(page_of(sid))
        w.tap("Check now")
        job = jobs.JOBS[A.client_check_key(1)]
        for _ in range(200):
            if job["state"] != "running":
                break
            import time
            time.sleep(0.05)
        job["ended"] = 0
        w.open(page_of(sid))
        return w.by_id("gal-activity").words(), w.by_id("from-client").words()

    def card():
        w = Walker(A, c)
        w.open("/galleries")
        return w.text()
    act, line = check()
    since = f"(since {A.nice(day(0))} at "
    assert act.startswith("Can't be checked right now " + since) and "Not opened" not in act, act
    assert "can't be checked right now " + since in line and "not opened yet" not in line, line
    assert "Can't be checked right now " + since in card() and "Not opened yet" not in card()

    down["on"] = False
    act, line = check()
    assert act.startswith("Not opened yet") and "not opened yet (checked" in line

    sql(A, "UPDATE sessions SET first_visit=?, sd_shipped=? WHERE id=?", (day(0), day(0), sid))
    down["on"] = True
    act, line = check()
    assert act.startswith("Opened ") and "can't be checked right now " + since in act and "last checked" in act, act
    assert "can't be checked right now" in line and "last checked" in line
    down["on"] = False
    act, _line = check()
    assert act.startswith("Opened ") and "can't be checked" not in act

def test_r3_an_agreement_counts_the_minors_it_says_a_parent_agrees_for(studio):
    A, c = studio
    kids = [sql(A, "INSERT INTO people (household_id, name, role, is_minor) VALUES (1, ?, 'child', 1)", (n_,)).lastrowid
            for n_ in ("Caleb Hollis", "Ada Hollis")]
    sql(A, "UPDATE people SET relation='mother' WHERE id=1 AND COALESCE(relation, '')=''")
    sid = new_session(A, "family", "booked", shoot_date=day(9))

    def entry():
        return run(A, lambda: next(d_ for d_ in A.signable_documents(sid) if d_["kind"] == "agreement"))

    def clause():
        page = c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True)
        return [w_ for w_ in ("minor", "minors") if f"on behalf of the {w_} photographed" in page]
    assert entry()["minors"] == 0 and clause() == []
    for n_, kid in enumerate(kids, 1):
        w = Walker(A, c)
        w.open(f"/session/{sid}/edit")
        w.choose("subjects", str(kid))
        w.tap("Save details")
        assert entry()["minors"] == n_ and clause() == [("minor", "minors")[n_ - 1]]

@pytest.mark.parametrize("way", ["Mark sent", "Mark signed"])
def test_an_agreement_that_went_out_keeps_the_minor_or_the_minors_it_said(studio, way):

    A, c = studio
    kids = [sql(A, "INSERT INTO people (household_id, name, role, is_minor) VALUES (1, ?, 'child', 1)", (n_,)).lastrowid
            for n_ in ("Caleb Hollis", "Ada Hollis")]
    sql(A, "UPDATE people SET relation='mother' WHERE id=1 AND COALESCE(relation, '')=''")

    def says(sid):
        page = c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True)
        return [w_ for w_ in ("minor", "minors") if f"on behalf of the {w_} photographed" in page]

    def session(who):
        sid = new_session(A, "family", "booked", shoot_date=day(9))
        for kid in who:
            sql(A, "INSERT INTO session_people (session_id, person_id) VALUES (?, ?)", (sid, kid))
        return sid
    two, one_ = session(kids), session(kids[:1])
    assert (says(two), says(one_)) == (["minors"], ["minor"])
    for sid in (two, one_):
        press_on_the_agreement(A, c, sid, way)
    sql(A, "DELETE FROM session_people WHERE session_id=? AND person_id=?", (two, kids[1]))
    sql(A, "INSERT INTO session_people (session_id, person_id) VALUES (?, ?)", (one_, kids[1]))
    assert (says(two), says(one_)) == (["minors"], ["minor"])

    sql(A, "DELETE FROM doc_snapshots WHERE kind='agreement_sent'")
    old = session(kids)
    assert says(one_) == ["minor"] and says(old) == ["minors"]
    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('sids_before_20', ?)", (str(old),))
    assert says(old) == ["minor"]

def test_v1_a_full_temporary_folder_is_named_as_itself(studio, monkeypatch):

    import shutil as shutil_
    import sqlite3
    import tempfile
    from collections import namedtuple
    A, c = studio
    tmp, use = tempfile.gettempdir(), namedtuple("usage", "total used free")
    monkeypatch.setattr(A, "_same_disk", lambda a, b: a == b)
    monkeypatch.setattr(shutil_, "disk_usage", lambda p: use(1 << 30, 0, 0 if str(p) == tmp else 1 << 30))
    full = A.full_disk(sqlite3.OperationalError("database or disk is full"))
    assert full == (f"temporary files ({tmp})", "The disk for temporary files is full")
    monkeypatch.setattr(shutil_, "disk_usage", lambda p: use(1 << 30, 0, 0))
    assert A.full_disk(sqlite3.OperationalError("database or disk is full"))[1] == "The data disk is full"

def test_share_again_under_more_opens_the_same_share_form_as_the_steps_own_button(studio):

    A, c = studio
    from journey_walker import parse
    share = dict(routes={"call": "phone call", "text": "text message"}, help="Given a separate way.")
    first = dict(what="Agreement", verb="Share for signing", post="/x/share", fields=dict(back="/c/1?s=1"), confirm="Share it?",
                 form="esign_agreement", sid=1, share=share)
    again = dict(verb="Share the agreement again", form="again", post="/x/share", fields=dict(back="/c/1?s=1"),
                 confirm="Share it?", share=dict(share, say="The link you sent stops working."))
    shared = dict(what="Agreement", verb="Show the signing link", form="esign_agreement", sid=1, more_items=[
        dict(verb="Mark signed", post="/x/sign", fields=dict(act="sign")), again],
        links=[dict(who="Renee Pruitt", link="https://x.test/l/a/#k=K1", word="", given="")])

    def pressed(a, button, **pick):
        with A.app.test_request_context():
            out = A.app.jinja_env.from_string('{% import "_ui.html" as ui with context %}{{ ui.step_row(a, "/b") }}').render(a=a)
        w = Walker(A, c)
        w.url, w.root, sent = "/x", parse(out), []
        w._post = lambda action, data, **k_: sent.append((action, dict(data)))
        w.tap(button)
        assert not sent
        dlg = next(n for n in w.root.iter() if n.tag == "dialog" and w._visible(n)[0])
        w.tap(button, within=dlg)
        return sent, dlg.words(), w

    one_, words1, _w = pressed(first, "Share for signing")
    two_, words2, w = pressed(shared, "Share the agreement again")
    assert one_ == two_ and one_[0][0] == "/x/share" and one_[0][1]["word"] == "1" and one_[0][1]["route"] == "call"
    assert "The link you sent stops working." in words2 and "stops working" not in words1
    assert w.offers("Mark signed")

