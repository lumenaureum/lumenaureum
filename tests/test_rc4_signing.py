import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, one, run, sql
from test_legal_words_20 import agreement, before_20, organizer, page, printed, signed, text
from test_legal_words_20 import priced as _priced

SHA = "b1e6aa31d64f5a17" + "0" * 48
NUMBER = "b1e6 aa31 d64f 5a17"

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def priced(A, type_="family", **kw):

    return _priced(A, type_, delivery_method="link", **kw)

def rows(A, sql_, args=()):
    con = A.connect()
    try:
        return [dict(r_) for r_ in con.execute(sql_, args).fetchall()]
    finally:
        con.close()

def household(A, sid):
    return one(A, "SELECT household_id FROM sessions WHERE id=?", (sid,))[0]

def people(A, sid, *who):

    out = []
    for name, minor, *more in who:
        cols = {**dict(household_id=household(A, sid), name=name, role="child" if minor else "adult", is_minor=1 if minor else 0),
                **(more[0] if more else {})}
        out.append(sql(A, f"INSERT INTO people ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", tuple(cols.values())).lastrowid)
        sql(A, "INSERT INTO session_people (session_id, person_id) VALUES (?,?)", (sid, out[-1]))
    return out

def nobody(A, sid):
    sql(A, "DELETE FROM session_people WHERE session_id=?", (sid,))

def signer(A, sid, **cols):

    pid = one(A, "SELECT about_person FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0]
    if pid is None:
        pid = one(A, "SELECT id FROM people WHERE household_id=? AND is_minor=0 ORDER BY id", (household(A, sid),))[0]
        sql(A, "UPDATE documents SET about_person=? WHERE session_id=? AND kind='agreement'", (pid, sid))
    for k, v in cols.items():
        sql(A, f"UPDATE people SET {k}=? WHERE id=?", (v, pid))
    return pid

def agreement_row(A, sid):
    return one(A, "SELECT id FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0]

def addendum(A, c, sid):
    r = c.post("/documents/new", data=dict(kind="addendum", sid=str(sid)), environ_base=E)
    assert r.status_code == 302
    did = one(A, "SELECT MAX(id) FROM documents WHERE kind='addendum'")[0]
    assert c.post(f"/documents/{did}/save", data=dict(price_change="10"), environ_base=E).status_code == 302
    return did

def test_s1_an_addendum_gives_the_number_on_the_signed_agreement_or_none(studio):
    A, c = studio
    sid = priced(A)
    did = addendum(A, c, sid)
    assert "fingerprint" not in printed(A, did).lower()
    run(A, lambda: A.DOCUMENTS_API.mark_signed(agreement_row(A, sid), "Signed online", document_sha256=SHA))
    assert "fingerprint" not in printed(A, did).lower()
    c.post(f"/documents/{did}/save", data=dict(price_change="20"), environ_base=E)
    said = printed(A, did)
    assert f"Its fingerprint {NUMBER}" in said
    assert NUMBER in page(c, f"/documents/{did}")

def test_s1_a_paper_signature_gives_no_number_even_after_an_online_one(studio):
    A, c = studio
    sid = priced(A)
    row = agreement_row(A, sid)
    run(A, lambda: A.DOCUMENTS_API.mark_signed(row, "Signed online", document_sha256=SHA))
    assert run(A, lambda: A.signed_number(sid)) == NUMBER
    c.post(f"/session/{sid}/agreement/unsign", environ_base=E)
    assert run(A, lambda: A.signed_number(sid)) == ""
    signed(A, c, sid)
    assert run(A, lambda: A.signed_number(sid)) == ""
    assert "fingerprint" not in printed(A, addendum(A, c, sid)).lower()

def test_s1_two_signers_with_two_numbers_or_one_on_paper_give_none(studio):
    A, c = studio
    sid = priced(A)
    pid = signer(A, sid)
    two = sql(A, "INSERT INTO people (household_id, name, role) VALUES (?, 'Sam Second', 'adult')", (household(A, sid),)).lastrowid
    d2 = sql(A, "INSERT INTO documents (session_id, kind, about_person, signer) VALUES (?, 'agreement', ?, 'Sam Second')", (sid, two)).lastrowid
    d1 = one(A, "SELECT id FROM documents WHERE about_person=? AND kind='agreement'", (pid,))[0]
    mark = lambda d_, sha: run(A, lambda: A.DOCUMENTS_API.mark_signed(d_, "Signed online", document_sha256=sha))
    mark(d1, SHA)
    assert run(A, lambda: A.signed_number(sid)) == ""
    mark(d2, SHA)
    assert run(A, lambda: A.signed_number(sid)) == NUMBER
    run(A, lambda: A.DOCUMENTS_API.mark_unsigned(d2, "test"))
    c.post(f"/session/{sid}/quick", data=dict(act="sign", kind="agreement", did=str(d2)), environ_base=E)
    assert run(A, lambda: A.signed_number(sid)) == ""
    run(A, lambda: A.DOCUMENTS_API.mark_unsigned(d2, "test"))
    mark(d2, "a" * 64)
    assert run(A, lambda: A.signed_number(sid)) == ""
    with pytest.raises(ValueError):
        mark(d2, "not a number")

def test_s1_an_addendum_that_went_out_keeps_the_number_it_printed(studio):
    A, c = studio
    sid = priced(A)
    did = addendum(A, c, sid)
    was = json.loads(one(A, "SELECT fields FROM documents WHERE id=?", (did,))[0])
    was["agreement"].pop("words_mark")
    was["agreement"]["fingerprint"] = "f034 24ea 9df8 25c3"
    sql(A, "UPDATE documents SET fields=? WHERE id=?", (json.dumps(was), did))
    assert "f034" not in printed(A, did)
    assert run(A, lambda: A.sdoc_print_hash(did))
    sql(A, "UPDATE documents SET sent=?, status='sent' WHERE id=?", (day(0), did))
    assert "Its fingerprint f034 24ea 9df8 25c3" in printed(A, did)

def test_s4_marking_signed_on_paper_says_the_link_stops_and_tells_the_plugin(studio):
    A, c = studio
    sid = priced(A)
    row, told = agreement_row(A, sid), []
    note = "It was shared to be signed online: that link stops working."
    assert note not in page(c, f"/session/{sid}/agreement")
    A.hooks.document_online.append(lambda dids: dict(n=1 if row in dids else 0, at=None))
    A.hooks.signed_by_hand.append(lambda dids: told.append(dids) or "The link is down.")
    try:
        assert note in c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True)
        assert note in c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
        c.post(f"/doc/{row}", data=dict(note="in the drawer"), environ_base=E)
        assert not told
        signed(A, c, sid)
        assert told == [[row]] and "The link is down." in page(c, f"/session/{sid}/edit")
    finally:
        A.hooks.document_online.pop()
        A.hooks.signed_by_hand.pop()

def test_removing_a_document_shared_online_takes_its_link_down_first(studio):

    A, c = studio
    sid = priced(A)
    one, two = (sql(A, "INSERT INTO documents (session_id, kind, signer) VALUES (?, 'release', 'Dana Hollis')", (sid,)).lastrowid
                for _ in range(2))
    there = []

    def removing(dids):
        there.append((dids, bool(rows(A, "SELECT 1 AS n FROM documents WHERE id=?", (dids[0],)))))
        if dids == [two]:
            A.x("UPDATE documents SET status='signed' WHERE id=?", (two,))
            return None
        return "The link is down."
    A.hooks.document_removing.append(removing)
    try:
        c.post(f"/doc/{one}", data=dict(delete="1"), environ_base=E)
        assert "The link is down." in page(c, f"/session/{sid}/edit")
        c.post(f"/doc/{two}", data=dict(delete="1"), environ_base=E)
        assert "It was just signed online, so it is a record and stays." in page(c, f"/session/{sid}/edit")
    finally:
        A.hooks.document_removing.pop()
    assert there == [([one], True), ([two], True)]
    left = [r["id"] for r in rows(A, "SELECT id FROM documents WHERE kind='release' AND session_id=?", (sid,))]
    assert one not in left and two in left

def test_s4_the_event_page_says_it_too(studio):
    A, c = studio
    ev = sql(A, "INSERT INTO events (name, date) VALUES ('Spring Pages Day', ?)", (day(30),)).lastrowid
    sid = priced(A, event_id=ev)
    did = sql(A, "INSERT INTO documents (session_id, kind, signer) VALUES (?, 'release', 'Dana Hollis')", (sid,)).lastrowid
    note, told = "that link stops working.", []
    A.hooks.document_online.append(lambda dids: dict(n=1 if did in dids else 0, at=None))
    A.hooks.signed_by_hand.append(lambda dids: told.extend(dids))
    try:
        assert note in c.get(f"/event/{ev}", environ_base=E).get_data(as_text=True)
        c.post(f"/event/{ev}/releases", data=dict(session_id=str(sid)), environ_base=E)
        assert did in told and note not in c.get(f"/event/{ev}", environ_base=E).get_data(as_text=True)
    finally:
        A.hooks.document_online.pop()
        A.hooks.signed_by_hand.pop()

def test_the_link_sentence_is_the_new_one_and_goes_with_the_link(studio):
    A, c = studio
    import wording
    sid = priced(A)
    assert "Keep your gallery link, and its passphrase if it has one, private. Do not post them." in agreement(A, sid)
    for text_ in (wording.STANDARD["agreement"], wording.AGREEMENT_2_0_SECOND, wording.AGREEMENT_2_0_FIRST, wording.AGREEMENT_1_9):
        assert "our gallery link" in text_ and "our gallery link" not in wording.no_link_text(text_)

def test_the_portfolio_promise_says_which_photo_first_in_every_voice(studio):
    A, c = studio
    sid = priced(A)
    new = "Before I first show a photo, I will tell you which one, and you may say no to it, and I will not show it."
    assert new in agreement(A, sid)
    assert new in run(A, lambda: " ".join(t_ for _h, t_ in A.copyright_letter(sid)["sections"]))
    child, grown = people(A, sid, ("Eli Ellis", True), ("Ann Ellis", False))
    release = lambda pid: printed(A, sql(A, "INSERT INTO documents (session_id, kind, about_person, signer) VALUES (?, 'release', ?, '')", (sid, pid)).lastrowid)
    assert "Before a photo is first shown, the photographer will tell us which one, and we may say no to it, and it will not be shown;" in release(child)
    assert "Before a photo is first shown, the photographer will tell me which one, and I may say no to it, and it will not be shown;" in release(grown)
    ev, org = organizer(A, "families", "family")
    assert new in agreement(A, org) and "2 photos of each family" in agreement(A, org)
    sql(A, "UPDATE sessions SET favorites='12, 14', stage='delivered' WHERE id=?", (sid,))
    assert "Tell the client which photo before you first show it." in page(c, f"/session/{sid}/edit")

def test_the_weather_sentence_only_under_a_weather_sentence(studio):
    A, c = studio
    import wording
    sid = priced(A)
    said = agreement(A, sid)
    assert "Rain or ordinary bad weather is covered above." in said and "weather plan above" not in said
    assert said.index("If the weather turns") < said.index("Rain or ordinary bad weather")
    new = wording.STANDARD["agreement"]
    assert "Rain or ordinary" in wording.session_text(new, True, False)
    assert "Rain or ordinary" not in wording.session_text(new, False, False)
    assert "Rain or ordinary" not in wording.session_text(new.replace("[CANCELLATION]", "My own rules."), True, False)

def test_group_photos_are_named_at_a_group_event_only(studio):
    A, c = studio
    import wording
    said = "At a group event, group photos go to the families in them."
    assert said not in agreement(A, priced(A))
    ev, org = organizer(A, "families", "family")
    assert said in agreement(A, org)

    old = priced(A)
    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('agreement_text', ?)", (wording.AGREEMENT_2_0_FIRST,))
    kept = agreement(A, old)
    assert said in kept and "handled under the weather plan above" in kept and "keep the letter safe" in kept

def test_what_went_out_or_is_from_before_keeps_the_words_it_had(studio):
    A, c = studio
    old, sent, new = priced(A), priced(A), priced(A)
    before_20(A, old)
    sql(A, "UPDATE documents SET sent=?, status='sent' WHERE session_id=? AND kind='agreement'", (day(0), sent))
    sql(A, "INSERT OR REPLACE INTO doc_snapshots (kind, ref, at, data) VALUES ('agreement_sent', ?, ?, ?)",
        (sent, day(0), json.dumps(dict(deposit_paid=False, minors=False, words=2))))
    for sid in (old, sent):
        said = agreement(A, sid)
        assert "keep the letter safe" in said and "Before I first show a photo, you may say no to it" in said
        assert "At a group event, group photos" in said and "handled under the weather plan above" in said, sid
    first = agreement(A, new)
    c.post(f"/session/{new}/docs/sent", data=dict(kind="agreement"), environ_base=E)
    assert json.loads(one(A, "SELECT data FROM doc_snapshots WHERE kind='agreement_sent' AND ref=?", (new,))[0])["words"] == 4
    assert agreement(A, new) == first and run(A, lambda: A.agreement_changed(new)) is None
    signed(A, c, new)
    assert "Do not post them." in agreement(A, new)

def test_what_i_provide_names_the_minors_when_only_minors_are_photographed(studio):
    A, c = studio
    sid = priced(A)
    signer(A, sid, relation="mother", role="parent")
    nobody(A, sid)
    assert "I photograph you in the style you have asked for" in agreement(A, sid)
    people(A, sid, ("Eli", True))
    said = agreement(A, sid)
    assert "I photograph Eli in the style you have asked for, at the places and times we have agreed on. The look of the session is yours to plan" in said
    people(A, sid, ("Nora", True))
    assert "I photograph Eli and Nora in the style" in agreement(A, sid)
    people(A, sid, ("Theo", True))
    assert "I photograph Eli, Nora, and Theo in the style" in agreement(A, sid)
    people(A, sid, ("Ann", False))
    assert "I photograph you in the style" in agreement(A, sid)

def test_a_minor_with_no_name_is_the_minor(studio):
    A, c = studio
    sid = priced(A)
    signer(A, sid, relation="mother", role="parent")
    nobody(A, sid)
    people(A, sid, ("", True))
    assert "I photograph the minor in the style" in agreement(A, sid)
    people(A, sid, ("", True))
    assert "I photograph the minors in the style" in agreement(A, sid)

def test_what_i_provide_at_an_animal_session(studio):
    A, c = studio
    A.C.ANIMAL_TYPES = {"family"}
    sid = priced(A)
    signer(A, sid, relation="mother", role="parent")
    nobody(A, sid)
    people(A, sid, ("Biscuit", False, dict(role="pet")))
    assert "I photograph your animals, and you with them if you like, in the style" in agreement(A, sid)
    people(A, sid, ("Eli", True))
    assert "I photograph your animals, and Eli with them if you like, in the style" in agreement(A, sid)
    people(A, sid, ("Ann", False))
    assert "and you with them if you like" in agreement(A, sid)

def test_what_i_provide_keeps_you_for_a_client_who_is_the_minor_and_for_older_words(studio):
    A, c = studio
    sid, old = priced(A), priced(A)
    for s_ in (sid, old):
        signer(A, s_, relation="mother", role="parent")
        nobody(A, s_)
    pid, = people(A, sid, ("Eli", True))
    people(A, old, ("Eli", True))
    before_20(A, old)
    assert "I photograph you in the style" in agreement(A, old)
    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('sids_before_20', '0')")
    sql(A, "UPDATE documents SET about_person=?, signer='Eli' WHERE session_id=? AND kind='agreement'", (pid, sid))
    said = agreement(A, sid)
    assert "Their parent or legal guardian signs this agreement on their behalf" in said and "I photograph you in the style" in said

@pytest.fixture
def ruth(studio):

    A, c = studio
    sid = priced(A)
    pid = signer(A, sid, name="Ruth Ellis", relation="", role="adult")
    sql(A, "UPDATE documents SET signer='Ruth Ellis' WHERE session_id=? AND kind='agreement'", (sid,))
    nobody(A, sid)
    people(A, sid, ("Eli", True))
    return A, c, sid, pid

ASK = "Is Ruth Ellis the parent or legal guardian of Eli?"

def answer(c, sid, pid, said):
    return c.post(f"/session/{sid}/parent", data=dict(person=str(pid), answer=said, back=f"/session/{sid}/agreement"), environ_base=E)

def test_s8_the_agreement_waits_for_the_answer_and_can_still_be_read(ruth):
    A, c, sid, pid = ruth
    raw = c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True)
    assert ASK in raw and "No, someone else is" in raw and "Mark sent" not in raw and "Email it" not in raw
    assert c.get(f"/session/{sid}/agreement.pdf", environ_base=E).status_code == 200
    hid = household(A, sid)
    assert ASK in page(c, f"/c/{hid}?s={sid}")
    c.post(f"/session/{sid}/docs/sent", data=dict(kind="agreement"), environ_base=E)
    assert one(A, "SELECT sent FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0] is None
    assert run(A, lambda: A.DOCUMENTS_API.document(agreement_row(A, sid)))["ask"]["text"] == ASK

    answer(c, sid, pid + 999, "yes")
    answer(c, sid, pid, "maybe")
    assert one(A, "SELECT relation FROM people WHERE id=?", (pid,))[0] == ""

def test_s8_yes_is_kept_as_a_parent_and_asked_once(ruth):
    A, c, sid, pid = ruth
    release = sql(A, "INSERT INTO documents (session_id, kind, about_person, signer) SELECT ?, 'release', person_id, '' FROM session_people WHERE session_id=?",
                  (sid, sid)).lastrowid
    answer(c, sid, pid, "yes")
    assert tuple(one(A, "SELECT relation, role FROM people WHERE id=?", (pid,))) == ("parent or guardian", "parent")
    said = agreement(A, sid)
    assert "A parent or guardian signs this agreement, agrees to it on behalf of the minor photographed" in said
    raw = c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True)
    assert ASK not in raw and "Mark sent" in raw
    assert "Ruth Ellis" in one(A, "SELECT signer FROM documents WHERE id=?", (release,))[0]
    again = sql(A, "INSERT INTO sessions (household_id, type, stage, shoot_date) SELECT household_id, type, 'booked', shoot_date FROM sessions WHERE id=?", (sid,)).lastrowid
    sql(A, "INSERT INTO documents (session_id, kind, about_person, signer) VALUES (?, 'agreement', ?, 'Ruth Ellis')", (again, pid))
    sql(A, "INSERT INTO session_people (session_id, person_id) SELECT ?, person_id FROM session_people WHERE session_id=?", (again, sid))
    assert run(A, lambda: A.parent_question(again)) is None

    c.post(f"/person/{pid}", data=dict(name="Ruth Ellis", relation="parent or guardian"), environ_base=E)
    assert tuple(one(A, "SELECT relation, role FROM people WHERE id=?", (pid,))) == ("parent or guardian", "parent")

def test_s8_no_uses_the_separate_release_and_says_where_to_name_the_parent(ruth):
    A, c, sid, pid = ruth
    r = answer(c, sid, pid, "no")
    said = agreement(A, sid)
    assert "Whoever signs this agreement does not agree to it for them: their parent or legal guardian signs a separate release before the session" in said
    assert one(A, "SELECT role FROM people WHERE id=?", (pid,))[0] == "adult"
    assert "add the parent or guardian under People" in page(c, f"/session/{sid}/edit")
    assert run(A, lambda: A.parent_question(sid)) is None
    kid = rows(A, "SELECT p.* FROM people p JOIN session_people sp ON sp.person_id=p.id WHERE sp.session_id=?", (sid,))[0]
    assert run(A, lambda: A.guardian_of(kid)) is None

def test_s8_two_minors_are_one_question(ruth):
    A, c, sid, pid = ruth
    people(A, sid, ("Nora", True))
    assert run(A, lambda: A.parent_question(sid))["text"] == "Is Ruth Ellis the parent or legal guardian of Eli and Nora?"

@pytest.mark.parametrize("case", ["no minor", "related", "business", "couple", "sent", "before 2.0", "parent"])
def test_s8_never_asked_where_it_is_known_or_too_late(ruth, case):
    A, c, sid, pid = ruth
    assert run(A, lambda: A.parent_question(sid))["text"] == ASK
    if case == "no minor":
        nobody(A, sid)
    elif case == "related":
        sql(A, "UPDATE people SET relation='grandmother' WHERE id=?", (pid,))
    elif case == "business":
        sql(A, "UPDATE households SET company='Northwind' WHERE id=?", (household(A, sid),))
    elif case == "couple":
        A.C.COUPLE_TYPES = {"family"}
    elif case == "sent":
        sql(A, "UPDATE documents SET sent=?, status='sent' WHERE session_id=? AND kind='agreement'", (day(0), sid))
    elif case == "before 2.0":
        before_20(A, sid)
    else:
        sql(A, "UPDATE people SET role='parent' WHERE id=?", (pid,))
    assert run(A, lambda: A.parent_question(sid)) is None

def test_s8_the_relationship_field_opens_with_help_that_fits_the_client(ruth):
    A, c, sid, pid = ruth
    raw = c.get(f"/client/{household(A, sid)}?edit=person-{pid}&field=relation", environ_base=E).get_data(as_text=True)
    assert len(re.findall(r'name="relation"[^>]*autofocus', raw)) == 1
    assert "Who this person is to the client." not in raw and "someone who signs for a child" in text(raw)

def test_an_agreement_that_went_out_keeps_whom_it_says_i_photograph(studio):
    A, c = studio
    sid = priced(A)
    signer(A, sid, relation="mother", role="parent")
    nobody(A, sid)
    people(A, sid, ("Eli", True))
    c.post(f"/session/{sid}/docs/sent", data=dict(kind="agreement"), environ_base=E)
    people(A, sid, ("Nora", True), ("Ann", False))
    assert "I photograph Eli in the style" in agreement(A, sid)
    assert run(A, lambda: A.agreement_changed(sid)) is None
    signed(A, c, sid)
    assert "I photograph Eli in the style" in agreement(A, sid)

