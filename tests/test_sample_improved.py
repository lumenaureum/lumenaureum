import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_upgrade_from_190 as U190
from test_upgrade_from_190 import _open_studio
from journey_env import E, day, make_studio, new_session, one, run, sql
from journey_walker import Walker
from test_client_page_141 import BASE, _tab, browser

LINE = "The sample agreement has improved. Your approved wording hasn't changed."
LINK = "See what's new"
SAMPLE_PAGE = "/settings/wording/agreement/sample"
HASHES_1_9 = {"agreement": "706b38cc47e57538", "release": "0c58dbed244df529",
              "transfer": "d5cb5392a4de2fa8", "license": "ce18618356d4aa74"}
PET = "# Animals\nYour pet stays on a leash. [CLIENT] agrees."

@pytest.fixture
def studio(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    c.post("/setup/shoot", data={"preset_families": "1", "preset_pets": "1"}, environ_base=E)
    return A, c

def put(A, key, value):
    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))

def approved_in_19(A, text=None, key="agreement:*"):

    import wording
    if key == "agreement:*":
        put(A, "agreement_text", wording.AGREEMENT_1_9 if text is None else text)
    reviews = json.loads((one(A, "SELECT value FROM settings WHERE key='doc_reviews'") or ["{}"])[0] or "{}")
    put(A, "doc_reviews", json.dumps({**reviews, key: "2026-12-01"}))

def pet_in_19(A, c):
    c.post("/settings/wording/agreement?type=pet", data={"text": PET}, environ_base=E)
    approved_in_19(A, key="agreement:pet")

def today(A, c):
    w = Walker(A, c)
    w.open("/")
    return w

def told(A, c):
    return LINE in today(A, c).text()

def history(A, words):
    return one(A, "SELECT COUNT(*) FROM audit WHERE action LIKE ?", (f"%{words}%",))[0]

def reviewed(A, stype=None):
    return run(A, lambda: A.doc_reviewed("agreement", stype))

def view(A, sid):

    return run(A, lambda: (lambda a: (str(a["custom"]), a["reviewed"]))(A.agreement_view(sid)))

def test_a_1_9_0_studio_is_told_once_and_every_agreement_it_had_prints_as_before(tmp_path, monkeypatch):
    A, c = _open_studio(tmp_path, monkeypatch)
    U190._sign_in(A, c, time.time() + 30)
    assert not told(A, c)
    approved_in_19(A)
    sids = [r[0] for r in U190._sql(A, "SELECT DISTINCT session_id FROM documents WHERE kind='agreement' ORDER BY 1")]
    got = []
    real = A.html_pdf
    monkeypatch.setattr(A, "html_pdf", lambda html, name: (got.append(html), real(html, name))[1])

    def prints():
        got.clear()
        for sid in sids:
            assert c.get(f"/session/{sid}/agreement.pdf", environ_base=E).status_code == 200
        return list(got)
    before = prints()
    assert len(before) == len(sids) > 10 and "SAMPLE wording" not in before[0]
    w = today(A, c)
    assert w.text().count(LINE) == 1
    w.tap(LINK, within="sample-improved")
    page = w.text()
    assert "13. The whole agreement" in page and "any photo release, photo consent, addendum" in page
    assert "11. Safety and locations" not in page and "7. The photos" not in page
    assert "prints as SAMPLE until you approve it" in page and "sessions added before version 2.0" in page
    assert prints() == before
    w.tap("Use the new sample")
    assert "This agreement prints as SAMPLE" in w.text() and not reviewed(A)
    assert prints() == before
    w.tap("Reviewed - remove SAMPLE")
    assert reviewed(A) and prints() == before and not told(A, c)

    import wording
    with A.app.test_request_context():
        A.db()
        new = A.create_session(one(A, "SELECT household_id FROM sessions WHERE id=1")[0], "family")
        A.g.db.commit()
    assert "addendum" in view(A, new)[0] and "addendum" not in view(A, 1)[0]
    assert one(A, "SELECT value FROM settings WHERE key='agreement_text'")[0].split() == wording.STANDARD["agreement"].split()

def test_a_new_studio_never_sees_it(studio):
    A, c = studio
    assert not told(A, c)
    assert c.get(SAMPLE_PAGE, environ_base=E).status_code == 302
    c.post("/settings/review/agreement", data={}, environ_base=E)
    assert reviewed(A) and not told(A, c)
    c.post("/settings/wording/agreement", data={"text": "# Ours\nOur own words."}, environ_base=E)
    assert not told(A, c)
    c.post("/settings/wording/agreement?type=pet", data={"text": PET}, environ_base=E)
    assert not told(A, c)
    c.post("/settings/review/agreement", data={"type": "pet"}, environ_base=E)
    assert reviewed(A, "pet") and not told(A, c)
    put(A, "agreement_samples", "{}")
    assert told(A, c)

def test_wording_still_sample_or_already_the_same_is_not_told(studio):
    import wording
    A, c = studio
    put(A, "agreement_text", wording.AGREEMENT_1_9)
    assert not told(A, c)
    approved_in_19(A, wording.STANDARD["agreement"].replace("\n\n", "\n\n\n").replace('"', "\u201d"))
    assert not told(A, c)
    approved_in_19(A)
    assert told(A, c)

def test_wording_approved_on_the_document_counts_as_seen(studio):
    A, c = studio
    c.post("/settings/wording/agreement/here", data={"text": "# Ours\nOur own words."}, environ_base=E)
    assert reviewed(A) and not told(A, c)
    put(A, "agreement_samples", "{}")
    assert told(A, c)

def test_dismiss_ends_the_line_until_the_sample_changes_again(studio, monkeypatch):
    import wording
    A, c = studio
    approved_in_19(A)
    w = today(A, c)
    w.tap("Dismiss", within="sample-improved")
    assert LINE not in w.text() and not told(A, c)
    assert one(A, "SELECT value FROM settings WHERE key='agreement_text'")[0] == wording.AGREEMENT_1_9 and reviewed(A)
    w.open("/settings/wording/agreement")
    assert w.offers(LINK)
    sample = wording.STANDARD["agreement"]
    monkeypatch.setitem(wording.STANDARD, "agreement", sample.replace("# 5. ", "# 6. ").replace("\n\n", "\n \n"))
    assert not told(A, c)
    monkeypatch.setitem(wording.STANDARD, "agreement", sample.replace("Rain or ordinary", "Rain, snow or ordinary"))
    assert told(A, c)

def test_keep_changes_nothing_and_ends_the_line_until_the_sample_changes_again(studio, monkeypatch):
    import wording
    A, c = studio
    approved_in_19(A)
    sid = new_session(A)
    before = view(A, sid)
    w = today(A, c)
    w.tap(LINK, within="sample-improved")
    w.tap("Keep my wording")
    assert "Your agreement wording is kept." in w.text() and not w.offers(LINK)
    assert not told(A, c) and view(A, sid) == before and reviewed(A)
    assert history(A, "Kept the approved agreement wording instead of the new sample") == 1
    assert history(A, "sample") == 1
    monkeypatch.setitem(wording.STANDARD, "agreement", wording.STANDARD["agreement"].replace("Rain or", "Rain, snow or"))
    assert told(A, c)

def test_use_then_approve(studio):
    import wording
    A, c = studio
    approved_in_19(A)
    sid = new_session(A)
    w = today(A, c)
    w.tap(LINK, within="sample-improved")
    w.tap("Use the new sample")
    assert "This agreement prints as SAMPLE" in w.text() and not told(A, c)
    assert "addendum" in view(A, sid)[0] and view(A, sid)[1] is False
    assert history(A, "Replaced the agreement wording with the new sample") == 1
    w.tap("Reviewed - remove SAMPLE")
    assert view(A, sid)[1] is True and not told(A, c)
    assert run(A, lambda: A.own_wording("agreement")).split() == wording.STANDARD["agreement"].split()

    c.post(SAMPLE_PAGE, data={"key": "agreement:*", "do": "use"}, environ_base=E)
    assert reviewed(A) and history(A, "Replaced the agreement") == 1

def test_an_agreement_that_went_out_keeps_its_words(studio):
    A, c = studio
    approved_in_19(A, "# Ours\nOur own words for [CLIENT].")
    sent, signed, old, new = (new_session(A, stage="booked", shoot_date=day(30)) for _ in range(4))
    put(A, "sids_before_20", "0")
    c.post(f"/session/{sent}/docs/sent", data=dict(kind="agreement"), environ_base=E)
    c.post(f"/session/{signed}/quick", data=dict(act="sign", kind="agreement"), environ_base=E)
    sheet = lambda sid: c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True)
    before = {sid: view(A, sid) for sid in (sent, signed)}
    docs = {sid: one(A, "SELECT id FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0] for sid in (sent, signed)}
    given = {sid: run(A, lambda: A.printable_document(docs[sid])["fingerprint"]) for sid in docs}
    c.post(SAMPLE_PAGE, data={"key": "agreement:*", "do": "use"}, environ_base=E)
    for sid in (sent, signed):
        assert view(A, sid) == before[sid] and "Our own words for" in sheet(sid) and "SAMPLE wording" not in sheet(sid)
        assert run(A, lambda: A.printable_document(docs[sid])["fingerprint"]) == given[sid]
    assert run(A, lambda: A.agreement_changed(sent)) is None and "Send it again" not in sheet(sent)
    assert run(A, lambda: A.signable_document(docs[sent])["reviewed"]) is True
    assert "SAMPLE wording" in sheet(new) and "Our own words" not in sheet(new)
    c.post(f"/session/{signed}/agreement/unsign", environ_base=E)
    assert "Our own words for" in str(view(A, signed)[0])

def test_a_session_from_before_2_0_keeps_the_studios_own_words(studio):
    A, c = studio
    approved_in_19(A, "# Ours\nOur own words for [CLIENT].")
    old, new = new_session(A), new_session(A)
    put(A, "sids_before_20", str(old))
    before = view(A, old)
    c.post(SAMPLE_PAGE, data={"key": "agreement:*", "do": "use"}, environ_base=E)
    c.post("/settings/review/agreement", data={}, environ_base=E)
    assert view(A, old) == before and "Our own words" not in view(A, new)[0]

def test_a_plans_agreement_passed_on_keeps_its_words(studio):

    A, c = studio
    approved_in_19(A, "# Ours\nOur own words for [CLIENT].")
    put(A, "sids_before_20", "0")
    head, rest = new_session(A, stage="booked", shoot_date=day(30)), new_session(A, stage="booked", shoot_date=day(40))
    sql(A, "UPDATE sessions SET plan_of=? WHERE id=?", (head, rest))
    c.post(f"/session/{head}/docs/sent", data=dict(kind="agreement"), environ_base=E)
    c.post(SAMPLE_PAGE, data={"key": "agreement:*", "do": "use"}, environ_base=E)
    assert history(A, "Replaced the agreement wording") == 1
    run(A, lambda: A._pass_plan_on(head))
    assert "Our own words" in view(A, rest)[0] and view(A, rest)[1] is True

def test_approving_the_sample_keeps_1_9s_words_for_a_session_from_before_2_0(studio):
    A, c = studio
    old = new_session(A)
    put(A, "sids_before_20", str(old))
    before = view(A, old)[0]
    c.post("/settings/review/agreement", data={}, environ_base=E)
    assert view(A, old) == (before, True)

def test_a_type_with_its_own_wording(studio):
    A, c = studio
    pet_in_19(A, c)
    family, pet = new_session(A), new_session(A, "pet")
    w = today(A, c)
    assert w.text().count(LINE) == 1
    w.tap(LINK, within="sample-improved")
    assert "Your pet stays on a leash." in w.text() and w.by_id("sample-pet") and not w.by_id("sample-all")
    assert "The sample has no section like this." in w.text()
    w.tap("Use the new sample")
    assert "Your pet" not in view(A, pet)[0] and view(A, pet)[1] is False and view(A, family)[1] is False
    assert history(A, "Replaced the agreement wording for Pets with the new sample") == 1
    w.tap("Reviewed - remove SAMPLE")
    assert view(A, pet)[1] is True and not told(A, c)

def test_two_wordings_are_one_line_and_each_is_answered_on_its_own(studio):
    A, c = studio
    approved_in_19(A)
    pet_in_19(A, c)
    family, pet = new_session(A), new_session(A, "pet")
    was = view(A, family)
    w = today(A, c)
    assert w.text().count(LINE) == 1
    w.tap(LINK, within="sample-improved")
    w.tap("Keep my wording", within="sample-all")
    assert w.by_id("sample-pet") and not w.by_id("sample-all")
    assert not told(A, c)
    w.tap("Use the new sample", within="sample-pet")
    assert "addendum" in view(A, pet)[0] and view(A, pet)[1] is False
    assert view(A, family) == was

def test_the_wording_page_links_to_whats_new_only_for_its_own_wording(studio):
    A, c = studio
    approved_in_19(A)
    pet_in_19(A, c)
    w = today(A, c)
    w.tap(LINK, within="sample-improved")
    w.tap("Use the new sample", within="sample-all")
    assert not w.offers(LINK)
    w.open("/settings/wording/agreement?type=pet")
    assert w.offers(LINK)

def save_unchanged(A, c, doc, stype=""):
    w = Walker(A, c)
    w.open(f"/settings/wording/{doc}" + (f"?type={stype}" if stype else ""))
    w.tap("Save")
    assert "Saved." in w.text()

@pytest.mark.parametrize("doc", ["agreement", "release", "transfer", "license", "addendum", "associate", "vendor",
                                 "consent", "waiver"])
def test_save_without_a_change_keeps_the_approved_words(studio, monkeypatch, doc):
    import wording
    A, c = studio
    was = wording.STANDARD[doc]
    save_unchanged(A, c, doc)
    assert not run(A, lambda: A.setting(f"{doc}_text"))
    c.post(f"/settings/review/{doc}", data={}, environ_base=E)
    save_unchanged(A, c, doc)
    assert "The standard wording." in c.get(f"/settings/wording/{doc}", environ_base=E).get_data(as_text=True)
    monkeypatch.setitem(wording.STANDARD, doc, was + "\n# New\nA later version says more.")
    assert run(A, lambda: A.own_wording(doc)) == was.strip() and run(A, lambda: A.doc_reviewed(doc))
    assert told(A, c) is (doc == "agreement")

def test_save_without_a_change_keeps_a_types_approved_words(studio):

    A, c = studio
    pet_in_19(A, c)
    approved_in_19(A, PET)
    save_unchanged(A, c, "agreement", "pet")
    assert reviewed(A, "pet")
    c.post("/settings/wording/agreement", data={"text": "# Ours\nOther words."}, environ_base=E)
    assert run(A, lambda: A.own_wording("agreement", "pet")) == PET and reviewed(A, "pet")

def test_a_1_9_0_studio_that_lost_its_approved_words_gets_them_back(tmp_path, monkeypatch):

    import wording
    A, c = _open_studio(tmp_path, monkeypatch)
    real = A._freeze_reviewed_wording

    def lost_then_unlock():
        A._put_setting("doc_reviews", json.dumps({f"{d}:*": "2026-12-01" for d in wording.SAMPLES_1_9}))
        A.x("DELETE FROM settings WHERE key IN ('agreement_text', 'release_text', 'transfer_text', 'license_text')")
        A._put_setting("agreement_text", "")
        real()
    monkeypatch.setattr(A, "_freeze_reviewed_wording", lost_then_unlock)
    U190._sign_in(A, c, time.time() + 30)
    for doc, text in wording.SAMPLES_1_9.items():
        assert run(A, lambda: A.setting(f"{doc}_text")).strip() == text.strip() and run(A, lambda: A.doc_reviewed(doc)), doc
    assert told(A, c)

    c.post("/settings/review/agreement", data={"revert": "1"}, environ_base=E)
    run(A, real)
    assert not run(A, lambda: A.setting("agreement_text"))

def test_nothing_is_put_back_for_a_new_studio_or_unapproved_wording(studio):
    A, c = studio
    assert run(A, lambda: A.setting("wording_restored_2_0")) == "1"
    put(A, "wording_restored_2_0", "")
    run(A, A._freeze_reviewed_wording)
    assert not run(A, lambda: A.setting("agreement_text")) and not told(A, c)

def test_the_1_9_samples_are_never_edited():
    import hashlib
    import wording
    assert {d: hashlib.sha256(t.encode()).hexdigest()[:16] for d, t in wording.SAMPLES_1_9.items()} == HASHES_1_9

def test_the_two_wordings_are_side_by_side_on_a_computer_and_stacked_on_a_phone(browser, studio):
    A, c = studio
    approved_in_19(A)
    for width, beside in ((1280, True), (390, False)):
        ctx, p = _tab(browser, c, width=width)
        try:
            p.goto(BASE + SAMPLE_PAGE)
            a, b = (p.locator(".sample-diff").first.locator("> div").nth(i).bounding_box() for i in (0, 1))
            assert (abs(a["y"] - b["y"]) < 2 and b["x"] > a["x"] + 200) if beside else (b["y"] >= a["y"] + a["height"] and b["x"] == a["x"])
            assert p.evaluate("document.documentElement.scrollWidth") <= width
            assert p.locator("mark").count() > 0
        finally:
            ctx.close()

OWN = "# Ours\nOur own approved words."

def text_of(A, doc, ref):

    def read():
        if doc == "agreement":
            v = A.agreement_view(ref)
            return str(v["custom"]), bool(v["reviewed"])
        if doc == "release":
            v = A.release_view(ref)
            return str(v["custom"]), bool(v["reviewed"])
        if doc in ("license", "transfer"):
            lt = A.copyright_letter(ref, doc=doc)
            return " ".join(t for _h, t in lt["sections"]), not lt["draft"]
        v = A.sdoc_view(ref)
        return str(v["custom"]), bool(v["reviewed"])
    return run(A, read)

def approve_own(A, c, doc, stype=""):
    at = f"/settings/wording/{doc}" + (f"?type={stype}" if stype else "")
    c.post(at, data={"text": OWN}, environ_base=E)
    c.post(f"/settings/review/{doc}", data={"type": stype} if stype else {}, environ_base=E)

def revert(A, c, doc, stype=""):

    w = Walker(A, c)
    w.open(f"/settings/wording/{doc}" + (f"?type={stype}" if stype else ""))
    w.tap("Use the general wording" if stype else "Revert to default")

def two_booked(A):

    sids = [new_session(A, stage="booked", shoot_date=day(30)) for _ in range(2)]
    for sid in sids:
        if not one(A, "SELECT 1 FROM documents WHERE session_id=? AND kind='release'", (sid,)):
            sql(A, "INSERT INTO documents (session_id, kind, about_person, signer) VALUES (?, 'release', 1, 'Dana Hollis')", (sid,))
    put(A, "sids_before_20", str(sids[0]))
    return sids

def row(A, sid, kind):
    return one(A, "SELECT id FROM documents WHERE session_id=? AND kind=?", (sid, kind))[0]

@pytest.mark.parametrize("stype", ["", "family"])
@pytest.mark.parametrize("doc", ["agreement", "release", "license", "transfer"])
def test_going_back_keeps_a_session_from_before_2_0_and_one_that_was_sent(studio, doc, stype):
    A, c = studio
    old, sent = two_booked(A)
    new = new_session(A, stage="booked", shoot_date=day(40))
    if doc == "release" and not one(A, "SELECT 1 FROM documents WHERE session_id=? AND kind='release'", (new,)):
        sql(A, "INSERT INTO documents (session_id, kind, about_person, signer) VALUES (?, 'release', 1, 'Dana Hollis')", (new,))
    approve_own(A, c, doc, stype)
    if doc in ("license", "transfer"):
        run(A, lambda: A._save_rules(LICENSE_TYPES=[] if doc == "transfer" else list(A.C.SESSION_TYPES)))
        c.post("/documents/new", data=dict(kind=doc, sid=str(sent)), environ_base=E)
        c.post(f"/documents/{row(A, sent, doc)}/studio-sign", data=dict(studio_name="Avery Marsh"), environ_base=E)
        c.post(f"/documents/{row(A, sent, doc)}/sent", environ_base=E)
        assert one(A, "SELECT sent FROM documents WHERE id=?", (row(A, sent, doc),))[0]
    else:
        c.post(f"/session/{sent}/docs/sent", data=dict(kind=doc), environ_base=E)
    ref = {s: row(A, s, "release") if doc == "release" else s for s in (old, sent, new)}
    before = {s: text_of(A, doc, ref[s]) for s in ref}
    assert all("Our own approved words." in t and final for t, final in before.values())
    given = run(A, lambda: A.printable_document(row(A, sent, doc))["fingerprint"])
    revert(A, c, doc, stype)
    assert text_of(A, doc, ref[old]) == before[old] and text_of(A, doc, ref[sent]) == before[sent]
    assert run(A, lambda: A.printable_document(row(A, sent, doc))["fingerprint"]) == given
    assert run(A, lambda: A.signable_document(row(A, sent, doc))["reviewed"]) is True
    assert "Our own" not in text_of(A, doc, ref[new])[0] and text_of(A, doc, ref[new])[1] is False

@pytest.mark.parametrize("doc", ["addendum", "associate", "vendor", "consent", "waiver"])
def test_going_back_keeps_a_studio_document_that_was_sent_or_signed_for_the_studio(studio, doc):
    A, c = studio
    sid = new_session(A, stage="booked", shoot_date=day(30))
    approve_own(A, c, doc)
    dids = [sql(A, "INSERT INTO documents (session_id, kind, about_person, signer, status, fields) VALUES (?,?,1,'Dana Hollis','needed','{}')",
                (sid, doc)).lastrowid for _ in range(3)]
    sent, signed, new = dids
    sql(A, "UPDATE documents SET sent=?, status='sent', sent_print=? WHERE id=?", (day(0), run(A, lambda: A.sdoc_print_hash(sent)), sent))
    sql(A, "UPDATE documents SET studio_name='Avery Marsh', studio_signed='2026-06-17T12:00:00+00:00', studio_print=? WHERE id=?",
        (run(A, lambda: A.sdoc_print_hash(signed)), signed))
    before = {d: text_of(A, doc, d) for d in dids}
    revert(A, c, doc)
    for did in (sent, signed):
        assert text_of(A, doc, did) == before[did] and "Our own approved words." in before[did][0]
        assert run(A, lambda: A.sdoc_shown(did)[1]) == ""
    assert "Our own" not in text_of(A, doc, new)[0] and text_of(A, doc, new)[1] is False

def test_going_back_from_wording_never_approved_keeps_nothing(studio):

    A, c = studio
    c.post("/settings/wording/agreement", data={"text": OWN}, environ_base=E)
    sid = new_session(A, stage="booked", shoot_date=day(30))
    c.post(f"/session/{sid}/docs/sent", data=dict(kind="agreement"), environ_base=E)
    revert(A, c, "agreement")
    assert view(A, sid)[1] is False and run(A, lambda: A.agreement_changed(sid))["what"] == "the terms"

OLD_LINK = " Your gallery link works for anyone who has it: keep it private and do not post it."
NEW_LINK = " Keep your gallery link, and its passphrase if it has one, private. Do not post them."

def build_before(A, monkeypatch):

    import wording
    m = monkeypatch.context()
    p = m.__enter__()
    p.setitem(wording.STANDARD, "agreement", wording.AGREEMENT_2_0_SECOND)
    p.setattr(wording, "NO_LINK_SWAPS", [s_ for s_ in wording.NO_LINK_SWAPS if s_[0] != NEW_LINK])
    p.setattr(wording, "UP_TO_DATE", (wording.WEATHER_ABOVE, " keep it private and do not post it."))
    p.setattr(A, "_words_now", lambda ref: 1 if A._from_before_20(ref) else 3)
    return m

def four(A, c):

    def make():
        A.x("INSERT INTO households (name) VALUES ('Sample Family')")
        hid = A.q("SELECT MAX(id) AS i FROM households", one=True)["i"]
        A.x("INSERT INTO people (household_id, name, role, email) VALUES (?, 'Avery Sample', 'adult', 'a@example.com')", (hid,))
        got = [A.create_session(hid, "family", stage="booked", shoot_date="2027-05-15") for _ in range(4)]
        A.x("INSERT INTO events (name, date) VALUES ('Picture Day', '2027-05-15')")
        ev = A.q("SELECT MAX(id) AS i FROM events", one=True)["i"]
        A.x("UPDATE sessions SET delivery_method='link' WHERE id IN (?,?,?)", (got[0], got[2], got[3]))
        A.x("UPDATE sessions SET delivery_method='usb' WHERE id=?", (got[1],))
        A.x("UPDATE sessions SET payer_event=? WHERE id=?", (ev, got[2]))
        A.g.db.commit()
        return got
    sids = run(A, make)
    c.post(f"/session/{sids[3]}/docs/sent", data=dict(kind="agreement"), environ_base=E)
    return sids

def facts(A, sids):

    return [run(A, lambda: (str(A.agreement_view(s_)["custom"]), A.agreement_facts(s_)["terms"])) for s_ in sids]

def test_an_agreement_approved_on_the_build_before_prints_as_it_did(studio, monkeypatch):
    import wording
    A, c = studio
    was = build_before(A, monkeypatch)
    c.post("/settings/review/agreement", data={}, environ_base=E)
    assert reviewed(A) and OLD_LINK in run(A, lambda: A.own_wording("agreement"))
    sids = four(A, c)
    before = facts(A, sids)
    was.__exit__(None, None, None)
    assert facts(A, sids) == before
    link, usb, event, sent = (t_ for t_, _f in before)
    assert OLD_LINK.strip() in link and "our gallery link" not in usb and "At a group event, group photos" in event
    assert "At a group event, group photos" not in link
    assert run(A, lambda: A.agreement_changed(sids[3])) is None

    assert told(A, c)
    changes = run(A, lambda: A.sample_changes())
    assert [s_["sample"]["head"] for s_ in changes[0]["sections"]] == ["12. Your information"]
    assert [p_.strip() for p_, new in changes[0]["sections"][0]["sample"]["parts"] if new] == [
        "Keep your gallery link, and its passphrase if it has one, private.", "Do not post them."]
    c.post(SAMPLE_PAGE, data=dict(key="agreement:*", do="use"), environ_base=E)
    c.post("/settings/review/agreement", data={}, environ_base=E)
    after = facts(A, sids)
    assert after[3] == before[3]
    assert NEW_LINK.strip() in after[0][0] and "our gallery link" not in after[1][0]

def test_a_sample_agreement_sent_on_the_build_before_keeps_its_words(studio, monkeypatch):
    A, c = studio
    was = build_before(A, monkeypatch)
    sids = four(A, c)
    before = facts(A, sids)
    was.__exit__(None, None, None)
    now = facts(A, sids)
    assert now[3] == before[3] and OLD_LINK.strip() in now[3][0]
    assert run(A, lambda: A.agreement_changed(sids[3])) is None
    assert NEW_LINK.strip() in now[0][0] and OLD_LINK.strip() not in now[0][0]
    assert "our gallery link" not in now[1][0] and not told(A, c)

def test_the_samples_that_went_out_are_never_edited():
    import wording
    assert [wording.words_mark(t_) for t_ in (wording.AGREEMENT_2_0_SECOND, wording.AGREEMENT_2_0_FIRST, wording.AGREEMENT_1_9)] == [
        "933a049f617fd8fa", "3af8eb6f258b6fe3", "7e93d4731896db12"]
    assert wording.AGREEMENT_2_0_SECOND.replace(OLD_LINK, NEW_LINK) == wording.STANDARD["agreement"]

