import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, run, sql

DEPOSIT_KEPT = "If you cancel, I keep the deposit for that reason"

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def text(html):
    return re.sub(r"\s+", " ", re.sub(r"<style>.*?</style>|<[^>]+>", " ", str(html), flags=re.S)).replace("&#39;", "'").replace("&#34;", '"').replace("&amp;", "&")

def page(c, url):
    r = c.get(url, environ_base=E)
    assert r.status_code == 200, (url, r.status_code)
    return text(r.get_data(as_text=True))

def priced(A, type_="family", price=600, stage="booked", **cols):
    sid = new_session(A, type_, stage, shoot_date=cols.pop("shoot_date", day(30)), **cols)
    if price:
        sql(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Session', ?, 'custom')", (sid, price))
    return sid

def printed(A, did):

    return text(run(A, lambda: A.printable_document(did)["html"]))

def agreement(A, sid):
    return printed(A, one(A, "SELECT id FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0])

def before_20(A, sid):

    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('sids_before_20', ?)", (str(sid),))

def signed(A, c, sid):
    r = c.post(f"/session/{sid}/quick", data=dict(act="sign", kind="agreement"), environ_base=E)
    assert r.status_code in (200, 302)
    assert one(A, "SELECT status FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0] == "signed"

def test_a12_a_canceled_booking_is_refunded_what_it_paid_beyond_the_deposit(studio):
    A, c = studio
    sid = priced(A)
    said = agreement(A, sid)
    assert DEPOSIT_KEPT + ", and within 14 days I refund anything else you have paid." in said
    assert "it counts as a missed session: I keep the deposit, and within 14 days I refund anything else you have paid, and a new date" in said
    assert "within 14 days I refund anything else you have paid" in page(c, f"/session/{sid}/quote/preview")
    free = priced(A, price=0)
    assert "refund" not in agreement(A, free).split("3. Canceling")[1].split("4. If I cannot")[0]

def test_an_agreement_that_went_out_or_is_from_before_2_0_keeps_its_words(studio):
    A, c = studio
    old, sent, new = priced(A), priced(A), priced(A)
    before_20(A, old)
    assert DEPOSIT_KEPT + "." in agreement(A, old) and DEPOSIT_KEPT + "." in page(c, f"/session/{old}/quote/preview")
    signed(A, c, old)
    assert DEPOSIT_KEPT + "." in agreement(A, old)

    sql(A, "UPDATE documents SET sent=?, status='sent' WHERE session_id=? AND kind='agreement'", (day(0), sent))
    assert DEPOSIT_KEPT + "." in agreement(A, sent)

    said = agreement(A, new).split("1. Who this is between")[1]
    c.post(f"/session/{new}/docs/sent", data=dict(kind="agreement"), environ_base=E)
    assert json.loads(one(A, "SELECT data FROM doc_snapshots WHERE kind='agreement_sent' AND ref=?", (new,))[0])["words"] == 4
    assert run(A, lambda: A.agreement_changed(new)) is None
    assert agreement(A, new).split("1. Who this is between")[1].split("Signed")[0] == said.split("Signed")[0]
    signed(A, c, new)
    assert DEPOSIT_KEPT + ", and within 14 days I refund" in agreement(A, new)

def organizer(A, rights, type_, note=""):

    ev = sql(A, "INSERT INTO events (name, date, rights, rights_note, billing) VALUES ('Spring Pages Day', ?, ?, ?, 'organizer')",
             (day(30), rights, note)).lastrowid
    sid = priced(A, type_, 800, payer_event=ev)
    sql(A, "INSERT INTO payments (session_id, kind, amount, received, method) VALUES (?, 'balance', 800, ?, 'check')", (sid, day(0)))
    return ev, sid

def letter(A, sid):
    lt = run(A, lambda: A.copyright_letter(sid))
    return lt["title"], " ".join(t_ for _h, t_ in lt["sections"])

@pytest.mark.parametrize("types_transfer", [True, False])
@pytest.mark.parametrize("rights", ["organizer", "families", "custom"])
def test_a1_the_papers_of_an_organizers_event_name_one_owner(studio, rights, types_transfer):
    A, c = studio
    run(A, lambda: A._save_rules(LICENSE_TYPES=[] if types_transfer else list(A.C.SESSION_TYPES)))
    note = "The library owns the photos it picks. I keep the rest."
    ev, sid = organizer(A, rights, "family", note if rights == "custom" else "")
    said, quote = agreement(A, sid), page(c, f"/session/{sid}/quote/preview")
    title, words = letter(A, sid)
    if rights == "organizer":
        assert "I transfer to the organizer all copyright in the event photos I deliver" in said
        assert "The copyright in the event photos transfers to you once the balance is paid" in quote
        assert "Each family receives a personal license to its own photos." in quote
        assert title == "Copyright Transfer" and "I transfer to the organizer all copyright" in words
        assert run(A, lambda: A.photo_owner(sid)) == "organizer" and not run(A, lambda: A.licensed(sid))
    elif rights == "families":
        assert "I keep the copyright in the event photos." in said and "I keep the copyright in the event photos." in quote
        assert "transfers to you" not in quote and title == "Photo License" and "transfer" not in words
        assert run(A, lambda: A.photo_owner(sid)) == "studio" and run(A, lambda: A.licensed(sid))
    else:
        assert note in said and note in quote and note in words and "transfers to you" not in quote
        assert run(A, lambda: A.photo_owner(sid)) == "custom"

    other = "license" if rights == "organizer" else "transfer"
    did = sql(A, "INSERT INTO documents (session_id, kind, signer) VALUES (?, ?, '')", (sid, other)).lastrowid
    assert run(A, lambda: A.sdoc_waiting_why(A.sdoc(did)))[0] == "wrong_letter"

def test_a1_a_signed_agreement_decides_after_the_event_changes(studio):
    A, c = studio
    ev, sid = organizer(A, "families", "family")
    signed(A, c, sid)
    sql(A, "UPDATE events SET rights='organizer' WHERE id=?", (ev,))
    assert run(A, lambda: A.photo_owner(sid)) == "studio"
    assert letter(A, sid)[0] == "Photo License" and "I keep the copyright in the event photos." in letter(A, sid)[1]

def test_a1_a_familys_quote_at_an_event_never_promises_the_copyright(studio):
    A, c = studio
    run(A, lambda: A._save_rules(LICENSE_TYPES=[]))
    ev = sql(A, "INSERT INTO events (name, date, rights, billing) VALUES ('Pages Day', ?, 'organizer', 'families')", (day(30),)).lastrowid
    sid = priced(A, "family", 90, event_id=ev)
    said = page(c, f"/session/{sid}/quote/preview")
    assert "The organizer owns the copyright in the event photos. You receive a personal license" in said
    assert "transfers to you" not in said

def paid(A, sid, amount=600):
    sql(A, "INSERT INTO payments (session_id, kind, amount, received, method) VALUES (?, 'balance', ?, ?, 'check')",
        (sid, amount, day(0)))

def receipt(A, sid):
    return text(run(A, lambda: A.bill_doc_html(A.bill_ctx(sid, receipt=True, live=True)))).split("Thank you.")[1].split("Questions")[0]

def test_a2_the_receipt_speaks_from_the_signed_agreement(studio):
    A, c = studio
    run(A, lambda: A._save_rules(LICENSE_TYPES=list(A.C.SESSION_TYPES)))
    kept, unsigned = priced(A), priced(A)
    signed(A, c, kept)
    run(A, lambda: A._save_rules(LICENSE_TYPES=[]))
    gives = priced(A)
    signed(A, c, gives)
    for sid in (kept, unsigned, gives):
        paid(A, sid)
    assert "Your license to use the photos is set out in your agreement." in receipt(A, kept)
    assert "The copyright in your delivered photos passes to you as your signed agreement says." in receipt(A, gives)
    assert "copyright" not in receipt(A, unsigned) and "license" not in receipt(A, unsigned)
    sql(A, "INSERT INTO documents (session_id, kind, signer, status, signed) VALUES (?, 'transfer', '', 'signed', ?)", (unsigned, day(0)))
    assert "as your signed copyright transfer says." in receipt(A, unsigned)

def test_a2_an_organizers_receipt_points_to_the_agreement(studio):
    A, c = studio
    run(A, lambda: A._save_rules(LICENSE_TYPES=[]))
    ev, sid = organizer(A, "families", "family")
    assert "copyright" not in receipt(A, sid)
    signed(A, c, sid)
    assert "Who owns the photos, and how each of you may use them, is set out in your agreement." in receipt(A, sid)

def test_a2_a_receipt_issued_before_keeps_its_words(studio):
    A, c = studio
    sid = priced(A)
    paid(A, sid)
    v = run(A, lambda: A.bill_ctx(sid, receipt=True, live=True))
    old = {k_: v_ for k_, v_ in v.items() if k_ != "thanks"}
    assert "With this payment, the copyright in your delivered photos is yours." in run(A, lambda: A.bill_doc_html(dict(old, license=False)))

def test_a22_the_whole_agreement_names_every_paper_and_which_comes_first(studio):
    A, c = studio
    old, new = priced(A), priced(A)
    before_20(A, old)
    said = agreement(A, new)
    assert ("This agreement, the quote with its editing list, and any photo release, photo consent, addendum, or license or"
            " copyright letter that goes with it are our whole agreement. If they differ, this agreement comes first, except"
            " where an addendum or a photo consent changes it.") in said
    assert "This agreement and the quote are our whole agreement. Changes are made in writing." in agreement(A, old)

def test_a_studio_that_approved_the_sample_or_wrote_its_own_keeps_its_words(studio):

    A, c = studio
    import wording
    sid = priced(A)
    c.post("/settings/review/agreement", data={}, environ_base=E)
    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('agreement_text', ?)", (wording.AGREEMENT_1_9,))
    assert "This agreement and the quote are our whole agreement." in agreement(A, sid)
    assert "SAMPLE" not in agreement(A, sid)
    c.post("/settings/review/agreement", data=dict(revert="1"), environ_base=E)
    said = agreement(A, sid)
    assert "the quote with its editing list" in said and "SAMPLE" in said

def person(A, name, role="adult", relation="", minor=0, hid=1):
    return sql(A, "INSERT INTO people (household_id, name, role, relation, is_minor) VALUES (?,?,?,?,?)",
               (hid, name, role, relation, minor)).lastrowid

def photographed(A, sid, *pids):
    for pid in pids:
        sql(A, "INSERT INTO session_people (session_id, person_id) VALUES (?, ?)", (sid, pid))

def signers(A, sid, *pids):
    sql(A, "DELETE FROM documents WHERE session_id=? AND kind='agreement'", (sid,))
    for pid in pids:
        sql(A, "INSERT INTO documents (session_id, kind, about_person, signer) VALUES (?, 'agreement', ?, (SELECT name FROM people WHERE id=?))",
            (sid, pid, pid))

def entry(A, sid):
    return run(A, lambda: next(d_ for d_ in A.signable_documents(sid) if d_["kind"] == "agreement"))

def test_a11_a_grandparent_who_signs_is_never_called_the_parent(studio):
    A, c = studio
    rose, kid = person(A, "Rose Grant", "parent", "grandmother"), person(A, "Caleb Hollis", "child", "son", 1)
    sid = priced(A)
    signers(A, sid, rose)
    photographed(A, sid, kid)
    said = agreement(A, sid)
    assert "parent or guardian)" not in said and "A parent or guardian signs this agreement" not in said
    assert ("A minor is photographed at this session. Whoever signs this agreement does not agree to it for them: their"
            " parent or legal guardian signs a separate release before the session") in said
    assert entry(A, sid)["minors"] == 0

    signers(A, sid, rose, 1)
    said = agreement(A, sid)
    assert "A parent or guardian signs this agreement" in said
    assert "Dana Hollis (parent or guardian)" in said and "Rose Grant (parent or guardian)" not in said
    assert [s_["minors"] for s_ in entry(A, sid)["signers"]] == [0, 1] and entry(A, sid)["minors"] == 1

def test_a11_a_business_contact_and_a_couple_never_sign_for_a_minor(studio):
    A, c = studio
    kid = person(A, "Caleb Hollis", "child", "", 1)
    sid = priced(A)
    photographed(A, sid, kid)
    assert "Dana Hollis (parent or guardian)" in agreement(A, sid)
    sql(A, "UPDATE households SET company='Northwind Goods' WHERE id=1")
    assert "(parent or guardian)" not in agreement(A, sid) and entry(A, sid)["minors"] == 0
    sql(A, "UPDATE households SET company='' WHERE id=1")
    run(A, lambda: setattr(A.C, "COUPLE_TYPES", ("family",)))
    assert "(parent or guardian)" not in agreement(A, sid)
    before_20(A, sid)
    assert "Dana Hollis (parent or guardian)" in agreement(A, sid)

def test_a14_lent_products_are_covered_on_a_free_session_and_never_limited_for_gross_negligence(studio):
    A, c = studio
    c.post("/setup/shoot", data={"preset_families": "1", "preset_products": "1"}, environ_base=E)
    old, sold, free = priced(A, "product"), priced(A, "product"), priced(A, "product", price=0)
    before_20(A, old)
    assert "my responsibility for loss or damage is limited to the price of this session." in agreement(A, old)
    said = agreement(A, sold)
    assert ("If one is lost or damaged in my care, I pay to repair or replace it, up to the price of this session. This limit"
            " does not cover harm I cause through gross negligence or on purpose. Tell me before the session if anything is"
            " worth more.") in said
    assert "I pay to repair or replace it, up to its fair value." in agreement(A, free)

def test_a16_the_portfolio_discount_stays_once_paid_in_full_as_the_agreement_says(studio):
    A, c = studio
    old, sid = priced(A), priced(A)
    before_20(A, old)
    for s_ in (old, sid):
        sql(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Portfolio permission', -25, 'portfolio')", (s_,))
    assert "If, before the photos are delivered, you withdraw permission" in agreement(A, old)
    said = agreement(A, sid)
    assert "If, before the photos are delivered and before you have paid in full, you withdraw permission" in said
    assert "After either one, the discount stays" in said
    for s_, words in ((sid, "so the discount stays, as the agreement says."), (old, "so the discount stays.")):
        paid(A, s_, 575)
        c.post(f"/session/{s_}/portfolio", data=dict(set="declined"), environ_base=E)
        with c.session_transaction() as cookie:
            assert words in cookie["notice"]
        assert one(A, "SELECT 1 FROM lines WHERE session_id=? AND kind='portfolio'", (s_,))

def test_a10_the_consent_decides_for_the_person_it_names(studio):
    A, c = studio
    old, sid = priced(A), priced(A)
    before_20(A, old)
    said = "signs a separate photo consent, that consent decides for the photos of the person it names."
    assert said in agreement(A, sid) and "photo consent" not in agreement(A, old)
    did = sql(A, "INSERT INTO documents (session_id, kind, about_person, signer) VALUES (?, 'consent', 1, '')", (sid,)).lastrowid
    form = printed(A, did)
    assert "Where the session agreement or a photo release says something different, this form decides for the photos of Dana Hollis." in form
    assert "changes nothing else" not in form

def test_a20_a_balance_due_after_the_invoice_never_says_the_invoice_follows_the_session(studio):
    A, c = studio
    run(A, lambda: A._save_rules(NET_TERMS_TYPES=["family"]))
    old, sid = priced(A), priced(A)
    before_20(A, old)
    for said in (agreement(A, sid), page(c, f"/session/{sid}/quote/preview")):
        assert "due within 30 days of the invoice" in said and "which follows the session" not in said
    for said in (agreement(A, old), page(c, f"/session/{old}/quote/preview")):
        assert "due within 30 days of the invoice, which follows the session" in said

def test_a21_a_late_booking_is_due_when_they_sign_never_before_the_invoice(studio):
    A, c = studio
    run(A, lambda: A._save_rules(BEFORE_TYPES=["family"]))
    old, sid = priced(A), priced(A, shoot_date=day(7))
    before_20(A, old)
    assert "due 14 days before the session, or when you sign if that is later" in agreement(A, sid)
    assert "or when you sign" not in agreement(A, old)
    v = run(A, lambda: A.bill_ctx(sid))
    assert v["due_rule"] == run(A, lambda: A.long_date(day(0)))
    assert run(A, lambda: A.bill_ctx(old))["due_rule"] == run(A, lambda: A.long_date(day(16)))

def test_a13_each_session_of_a_plan_has_its_own_terms(studio):
    A, c = studio
    c.post("/setup/shoot", data={"preset_families": "1", "preset_weddings": "1"}, environ_base=E)
    kinds = [t["key"] for t in run(A, lambda: list(A.C.TYPES))]
    assert "wedding" in kinds
    head = priced(A, "family", 300)
    wed = priced(A, "wedding", 2800, plan_of=head, shoot_date=day(200))
    said = agreement(A, head).split("Sessions")[1].split("1. Who this is between")[0]
    first, second = said.split("Weddings" if "Weddings" in said else "Wedding", 1)
    assert "Photos within 15 business days (Monday to Friday)." in first and "One free reschedule with 48 hours' notice, then $" in first
    assert "Photos within 40 business days (Monday to Friday)." in second and "A new date depends on my availability." in second
    assert "Balance due on delivery; your photos are released on payment." in first
    assert "What is said here for a session applies to it, instead of the general terms below." in second
    assert "Canceling one session does not cancel the others, and I keep only that session's deposit." in second
    before_20(A, wed)
    old = agreement(A, head)
    assert "This agreement covers every session listed." in old and "Photos within" not in old and "Canceling one session" not in old

COUNT = "If I show you proofs to choose from, the days count from when I have your choices, if that is later."

def test_a28_the_delivery_days_wait_for_the_clients_choices(studio):
    A, c = studio
    old, sid = priced(A), priced(A)
    before_20(A, old)
    assert run(A, lambda: A.offers_proofs(sid)) and COUNT in agreement(A, sid) and COUNT not in agreement(A, old)
    run(A, lambda: A._save_rules(OFFER_RETOUCH=False))
    assert not run(A, lambda: A.offers_proofs(sid)) and "proofs to choose from" not in agreement(A, sid)

def test_a29_photos_shown_in_the_portfolio_are_not_said_to_be_deleted(studio):
    A, c = studio
    old, sid, no = priced(A), priced(A), priced(A, portfolio_no=1)
    before_20(A, old)
    assert "then delete them, except the photos I show in my portfolio." in agreement(A, sid)
    assert "then delete them. Copies" in agreement(A, no) and "then delete them. Copies" in agreement(A, old)

def test_a30_the_agreement_says_when_an_unopened_gallery_comes_down_and_its_days_once(studio):
    A, c = studio
    old, link, usb = priced(A), priced(A, delivery_method="link"), priced(A, delivery_method="usb")
    before_20(A, old)
    said = agreement(A, link)
    assert "The link stays open for 30 days after you first open it" in said
    assert "If nobody opens it, it closes after one year." in said and "(the gallery stays up" not in said
    assert "nobody opens it" not in agreement(A, old) and "nobody opens it" not in agreement(A, usb)
    a = run(A, lambda: dict(A.agreement_ctx(usb), delivery="as files, with an online gallery"))
    fields = run(A, lambda: A.agreement_fields(a))
    assert "(the gallery stays up 30 days after you first open it, or one year if nobody opens it)" in fields["HOW YOU DELIVER"]
    run(A, lambda: A.C.POLICY["family"].update(delivery_days=1))
    assert "within 1 day of the session" in agreement(A, link) and "within 1 days of the session" in agreement(A, old)

OTHERS = "Anyone else who wants to use the photos needs their own license from me."

def test_a25_an_exclusive_license_offers_no_one_else_a_license(studio):
    A, c = studio
    c.post("/setup/shoot", data={"preset_families": "1", "preset_realestate": "1"}, environ_base=E)
    run(A, lambda: A._save_rules(LICENSE_TYPES=["realestate"]))
    old, excl, plain = priced(A, "realestate", lic_exclusive=1), priced(A, "realestate", lic_exclusive=1), priced(A, "realestate")
    before_20(A, old)
    assert OTHERS in agreement(A, plain) and OTHERS in letter(A, plain)[1]
    assert OTHERS not in agreement(A, excl) and OTHERS not in letter(A, excl)[1]
    assert OTHERS in agreement(A, old) and OTHERS in letter(A, old)[1]
    assert "Your license includes giving the listing service (MLS)" in letter(A, excl)[1]
    assert "This includes giving the listing service (MLS)" in letter(A, old)[1]

def test_a25_the_license_letter_is_as_wide_as_the_agreement(studio):
    A, c = studio
    run(A, lambda: A._save_rules(LICENSE_TYPES=["family"]))
    old, sid, year = priced(A), priced(A), priced(A, lic_term="one year")
    before_20(A, old)
    wide = "It is permanent, and you may crop the photos or apply filters for these uses."
    assert wide in letter(A, sid)[1] and wide not in letter(A, old)[1] and wide not in letter(A, year)[1]

def test_a31_the_organizers_agreement_counts_portfolio_photos_as_each_release_does(studio):
    A, c = studio
    ev, sid = organizer(A, "organizer", "family")
    assert "I may show up to 2 photos of each family in my portfolio" in agreement(A, sid)
    assert "up to 2 photos of each family in my portfolio" in letter(A, sid)[1]
    plain = priced(A)
    assert "I may show up to 2 photos from your session in my portfolio" in agreement(A, plain)
    before_20(A, plain)
    assert "I may show up to 2 photos from your session in my portfolio" in agreement(A, sid)

def test_a15_each_release_lets_an_organizer_that_owns_the_photos_use_them(studio):
    A, c = studio
    ev, sid = organizer(A, "organizer", "family")
    assert "The organizer shows photos of people only as their releases allow." in agreement(A, sid)

    def release_of(type_="family"):
        fam = priced(A, type_, 0, event_id=ev)
        return fam, sql(A, "INSERT INTO documents (session_id, kind, about_person, signer) VALUES (?, 'release', 1, '')", (fam,)).lastrowid
    fam, did = release_of()
    assert "The organizer may use event photos in its newsletter and on its website, without names." in printed(A, did)
    noun = A.event_nouns
    A.event_nouns = lambda e: ("person", "people")
    try:
        assert ("I agree that the organizer may use my photos, with my name and role, in its directory, on its website, and in"
                " its press and marketing.") in printed(A, did)
    finally:
        A.event_nouns = noun
    before_20(A, fam)
    assert "The organizer may use" not in printed(A, did) and "only as their releases allow" not in agreement(A, sid)

def test_a23_a_quote_priced_by_the_image_never_includes_every_image(studio):
    A, c = studio
    by_image, whole = priced(A, "family", 0), priced(A)
    sql(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Product photos, per image x 10', 400, 'fee')", (by_image,))
    sql(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Additional retouching, per image', 20, 'fee')", (whole,))
    said = page(c, f"/session/{by_image}/quote/preview")
    assert "The price covers the number of images listed." in said and "Every edited image is included" not in said
    assert "Every edited image is included." in page(c, f"/session/{whole}/quote/preview")
    c.post("/setup/shoot", data={"preset_products": "1"}, environ_base=E)
    assert "Every edited image is included" in page(c, "/fees/sheet")
    groups = [("Products", [("Product photos, per image", "$40.00 each")])]
    ctx = run(A, lambda: A.fee_sheet_ctx())
    assert "except where a price is per image." in text(run(A, lambda: A.render_template("fee_sheet.html", **dict(ctx, groups=groups, per_image=True))))

def test_a32_the_quote_names_no_mileage_rate_it_does_not_have(studio):
    A, c = studio
    old, sid = priced(A), priced(A)
    before_20(A, old)
    said = page(c, f"/session/{sid}/quote/preview")
    assert "Travel is free within 25 miles each way. For a longer trip, I tell you the cost before you book. Location permits" in said
    assert "the mileage rate on your quote" in page(c, f"/session/{old}/quote/preview")
    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('mileage_rate', '0.67')")
    assert "Travel is free within 25 miles, then $0.67 a mile, each way. Location" in page(c, f"/session/{sid}/quote/preview")

def test_a19_an_addendum_for_a_minor_waits_for_a_parent_or_guardian(studio):
    A, c = studio
    sql(A, "UPDATE people SET name='Sam Hollis', role='child', is_minor=1 WHERE id=1")
    sid = priced(A)
    did = sql(A, "INSERT INTO documents (session_id, kind, signer, fields) VALUES (?, 'addendum', '', ?)",
              (sid, json.dumps(dict(hours=1)))).lastrowid
    code, why = run(A, lambda: A.sdoc_waiting_why(A.sdoc(did)))
    assert code == "no_signer" and "Sam Hollis is a minor: add a parent or guardian" in why
    c.post(f"/session/{sid}/quick", data=dict(act="sign", kind="agreement", guardian="Dana Hollis"), environ_base=E)
    assert 'Dana Hollis, parent or legal guardian of Sam Hollis, signing on their behalf ("you")' in printed(A, did)
    assert run(A, lambda: A.sdoc_waiting_why(A.sdoc(did)))[0] != "no_signer"

def test_a4_the_second_shooter_transfers_the_copyright_not_only_says_who_has_it(studio):
    A, c = studio
    did = sql(A, "INSERT INTO documents (kind, signer, fields) VALUES ('associate', 'Casey Nguyen', '{\"work\": \"June weddings\"}')").lastrowid
    said = printed(A, did)
    assert ("You transfer to the studio the copyright in every photo you take under this agreement, edited or not, from the"
            " moment you take it. If the studio asks, you sign any other paper needed to show this.") in said
    assert "The studio owns the copyright" not in said

def test_a8_a_vendor_agreement_waits_until_the_client_agreed_in_writing(studio):
    A, c = studio
    sid = priced(A)
    fields = dict(business="Bloom and Stem", web=True, photos="all the photos from the session")
    did = sql(A, "INSERT INTO documents (session_id, kind, signer, fields) VALUES (?, 'vendor', 'Pat Lee', ?)", (sid, json.dumps(fields))).lastrowid
    code, why = run(A, lambda: A.sdoc_waiting_why(A.sdoc(did)))
    assert code == "incomplete" and why.startswith("Ask the client first")
    assert "agreed in writing that this business may use them this way" in page(c, f"/documents/{did}")
    sql(A, "UPDATE documents SET fields=? WHERE id=?", (json.dumps(dict(fields, agreed=True)), did))
    assert run(A, lambda: A.sdoc_waiting_why(A.sdoc(did)))[0] == "studio_first"
    said = printed(A, did)
    assert "The studio shares only photos that the client agreed in writing you may use this way." in said
    assert "It does not give you the copyright in them." in said and "keeps the copyright in every photo" not in said

def test_a8_a_second_shooter_shows_only_photos_the_client_allows(studio):
    A, c = studio
    did = sql(A, "INSERT INTO documents (kind, signer, fields) VALUES ('associate', 'Casey Nguyen', '{\"work\": \"June weddings\"}')").lastrowid
    said = printed(A, did)
    assert ("The client decides which photos may be shown. Once the studio has delivered the photos and told you in writing which"
            " of yours you may show, you may show those") in said

def test_a9_the_waiver_says_plainly_what_happens_if_part_of_it_does_not_hold(studio):
    A, c = studio
    sid = priced(A)
    did = sql(A, "INSERT INTO documents (session_id, kind, about_person, signer, fields) VALUES (?, 'waiver', 1, '', '{\"water\": true}')",
              (sid,)).lastrowid
    said = printed(A, did)
    assert "If a court decides that part of this form does not hold, the rest still does." in said
    assert "Some states and countries" not in said and "As far as the law allows" not in said

def doc(name):
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), name), encoding="utf-8") as f:
        return re.sub(r"\s+", " ", f.read())

def test_b7_the_readme_says_when_the_app_contacts_us():
    said = doc("README.md")
    assert "doesn't check in with any server" not in said
    assert "It contacts us only if you ask it to: to check for new versions" in said

def test_b14_no_page_says_every_gallery_has_a_passphrase():
    assert "unless you turn that off for a kind of session" in doc("README.md")
    assert "every gallery has a passphrase" not in doc("docs/security.md") and "anyone who has such a link can open the gallery" in doc("docs/security.md")
    assert "Every gallery asks for a passphrase (since" not in doc("docs/photo-format.md")
    assert "(every gallery has one)" not in doc("docs/where-it-runs.md")

def test_b16_the_word_lists_license_and_debians_sources_are_named():
    said = doc("THIRD_PARTY_LICENSES.md")
    assert "CC BY 3.0 US (https://creativecommons.org/licenses/by/3.0/us/)" in said
    assert "https://sources.debian.org" in said and "https://snapshot.debian.org" in said

def test_a6_a_document_says_which_company_it_is_signed_for(studio):
    A, c = studio
    sid = priced(A)
    sql(A, "INSERT INTO documents (session_id, kind, signer, fields) VALUES (?, 'vendor', 'Pat Lee', '{\"business\": \"Bloom and Stem\"}')", (sid,))
    sql(A, "INSERT INTO documents (session_id, kind, signer) VALUES (?, 'addendum', '')", (sid,))
    sql(A, "INSERT INTO documents (session_id, kind, about_person, signer) VALUES (?, 'consent', 1, '')", (sid,))

    def companies():
        return {d_["kind"]: d_["company"] for d_ in run(A, lambda: A.signable_documents(sid))}
    assert companies() == {"agreement": "", "addendum": "", "consent": "", "vendor": "Bloom and Stem"}
    sql(A, "UPDATE households SET company='Northwind  Goods' WHERE id=1")
    assert companies() == {"agreement": "Northwind Goods", "addendum": "Northwind Goods", "consent": "", "vendor": "Bloom and Stem"}

def test_an_agreement_sent_with_earlier_words_says_the_corrected_ones_only_when_it_goes_again(studio):

    A, c = studio
    sid = priced(A)
    did = one(A, "SELECT id FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0]
    sql(A, "UPDATE documents SET sent=?, status='sent' WHERE id=?", (day(0), did))
    assert DEPOSIT_KEPT + "." in agreement(A, sid)
    again = text(run(A, lambda: A.printable_document(did, again=True)["html"]))
    assert DEPOSIT_KEPT + ", and within 14 days I refund" in again
    run(A, lambda: A.mark_document_sent(did, "shared for signing online", again=True))
    assert DEPOSIT_KEPT + ", and within 14 days I refund" in agreement(A, sid)

