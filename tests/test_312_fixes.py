import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, run, sql
from journey_walker import parse
from test_305_journeys import page_of, quoted
from test_162_browser import browser

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def by_id(html, i):
    return next((n for n in parse(html).iter() if n.get("id") == i), None)

def booked_agreement_sent(A, c, delivery="link"):
    sid = new_session(A, "family", "inquiry", shoot_date=day(14), delivery_method=delivery)
    quoted(A, c, sid)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)
    c.post(f"/session/{sid}/docs/sent?kind=agreement", data={}, environ_base=E)
    assert one(A, "SELECT status FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0] == "sent"
    return sid

def test_312a_a_sent_agreement_that_changed_says_so_and_is_sent_again(studio):
    A, c = studio
    sid = booked_agreement_sent(A, c)
    doc = c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True)
    assert by_id(doc, "doc-changed") is None and "Sent " in parse(doc).words()
    assert by_id(c.get(page_of(sid), environ_base=E).get_data(as_text=True), "agreement-changed") is None

    sql(A, "UPDATE sessions SET shoot_date=? WHERE id=?", (day(21), sid))
    c.post(f"/session/{sid}/files-go", data={"delivery_method": "usb", "back": page_of(sid)}, environ_base=E)
    doc = c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True)
    line = by_id(doc, "doc-changed")
    assert line is not None and "Changed since you sent it" in line.words(), parse(doc).words()[:400]
    assert "the date" in line.words() and "how the files are delivered" in line.words()
    page = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    hint = by_id(page, "agreement-changed")
    assert hint is not None and "the date and how the files are delivered" in hint.words() and "Send it again" in hint.words()

    form = next(f for f in parse(doc).iter() if f.tag == "form" and "marksent" in f.cls())
    c.post(form.get("action").replace("&amp;", "&"), data={"back": f"/session/{sid}/agreement"}, environ_base=E)
    assert by_id(c.get(page_of(sid), environ_base=E).get_data(as_text=True), "agreement-changed") is None
    assert by_id(c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True), "doc-changed") is None

    sql(A, "UPDATE sessions SET shoot_date=? WHERE id=?", (day(28), sid))
    assert by_id(c.get(page_of(sid), environ_base=E).get_data(as_text=True), "agreement-changed") is not None
    c.post(f"/session/{sid}/quick", data={"act": "sign", "kind": "agreement"}, environ_base=E)
    assert by_id(c.get(page_of(sid), environ_base=E).get_data(as_text=True), "agreement-changed") is None

def test_312a_deleting_the_session_takes_the_sent_copy_with_it(studio):
    A, c = studio
    sid = booked_agreement_sent(A, c)
    assert one(A, "SELECT COUNT(*) FROM doc_snapshots WHERE kind='agreement_sent' AND ref=?", (sid,))[0] == 1
    run(A, lambda: A._delete_session_rows(sid))
    assert one(A, "SELECT COUNT(*) FROM doc_snapshots WHERE kind='agreement_sent' AND ref=?", (sid,))[0] == 0

def test_312b_a_line_quantity_typed_then_add_the_line_saves_both(studio, browser):
    from test_162_browser import BASE, _tab
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=day(14))
    quoted(A, c, sid, sent=False)
    lid = one(A, "SELECT id FROM lines WHERE session_id=?", (sid,))[0]
    ctx, p = _tab(browser, c, 1280)
    try:
        p.on("dialog", lambda d: d.accept())
        p.goto(BASE + page_of(sid))
        p.locator(f"form[action='/line/{lid}/qty'] input[name=qty]").fill("2")
        p.get_by_role("link", name="Add a line").click()
        p.locator("form.qnewf select[name=fee_key]").first.select_option("extra_person")
        p.get_by_role("button", name="Add the line").first.click()
        p.locator("form.ui-qty").nth(1).wait_for()
        p.wait_for_timeout(900)
        rows = A.connect().execute("SELECT fee_key, qty FROM lines WHERE session_id=? ORDER BY id", (sid,)).fetchall()
        assert [tuple(r) for r in rows] == [("family", 2.0), ("extra_person", 1.0)], [tuple(r) for r in rows]
        assert p.locator(f"form[action='/line/{lid}/qty'] input[name=qty]").input_value() == "2"
        p.reload()
        p.wait_for_timeout(500)
        assert p.locator("[data-kept]").count() == 0
    finally:
        ctx.close()

def test_312c_the_add_a_person_form_says_parent_or_guardian_and_the_message_stays_the_minors(studio):
    A, c = studio
    from test_307_fixes import minor_client
    sid = minor_client(A, c)
    hid = one(A, "SELECT household_id FROM sessions WHERE id=?", (sid,))[0]
    cp = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    fold = by_id(cp, "person-new-dlg")
    assert fold is not None and "add their parent or guardian here" in fold.words()
    rel = next(n for n in fold.iter() if n.tag == "input" and n.get("name") == "relation")
    assert "guardian" in rel.get("placeholder")

    def sender():
        p = c.get(f"/c/{hid}?s={sid}&show=message", environ_base=E).get_data(as_text=True)
        m = by_id(p, "message")
        return m.words() if m is not None else ""
    assert "Emery Halvorsen" in sender()
    c.post(f"/client/{hid}/person", data={"name": "Jo Halvorsen", "relation": "mother", "email": "jo@example.com"},
           environ_base=E)
    assert "Emery Halvorsen" in sender() and "Jo Halvorsen" not in sender(), sender()
    assert by_id(c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True), "add-guardian-hint") is None

def test_312e_the_sessions_that_keep_retouching_are_one_line_each(studio):
    A, c = studio
    sids = []
    for title in ("Senior portraits, Rowan", "Spring minis, Oak Park, 2nd", ""):
        sid = new_session(A, "family", "shot", shoot_date=day(-5), delivery_method="link", title=title,
                          retouch_picks="IMG_1.jpg: soften the glare")
        sids.append(sid)
    c.post("/settings/retouch", data={}, environ_base=E)
    p = c.get("/settings?tab=prices", environ_base=E).get_data(as_text=True)
    box = by_id(p, "retouch-owed")
    assert box is not None and "3 sessions already asked for it and keep it" in box.words()
    items = [n for n in box.iter() if n.tag == "li"]
    assert len(items) == 3, [i.words() for i in items]
    assert "The Hollis Family (Senior portraits, Rowan)" in [i.words() for i in items]

def test_312f_sent_thank_you_is_said_once(request):
    import time
    from test_viewer_browser import Host, open_page, pick_retouch
    folder, key = request.getfixturevalue("gallery")
    b_ = request.getfixturevalue("viewer_browser")
    ctx, page = open_page(b_, Host(folder), key, phone=True)
    try:
        pick_retouch(page, 0, "fix the glare")
        page.locator("#send").click()
        page.locator("#sent", has_text="Sent.").wait_for()
        time.sleep(1.5)
        assert page.locator("#sent").inner_text() == "Sent. Thank you! You can change them and send again."
        assert "Sent." not in page.locator("#live").text_content()
        n = page.evaluate("[...document.querySelectorAll('body *:not(script)')].filter(e => !e.children.length"
                          " && e.textContent.includes('Sent. Thank you!')).length")
        assert n == 1, n
    finally:
        ctx.close()

from test_viewer_browser import gallery

@pytest.fixture(scope="module")
def viewer_browser():
    from playwright import sync_api
    try:
        pw = sync_api.sync_playwright().start()
        b_ = pw.chromium.launch()
    except Exception as e:
        pytest.skip(f"chromium is not available: {e}")
    yield b_
    b_.close()
    pw.stop()

@pytest.mark.parametrize("dm", ["usb", "link"])
def test_312g_steps_for_this_session_lists_each_step_once(studio, dm):
    A, c = studio
    sid = new_session(A, "family", "shot", shoot_date=day(-3), delivery_method=dm,
                      retouch_picks="IMG_1.jpg: soften the glare")
    p = c.get(f"/session/{sid}/steps", environ_base=E).get_data(as_text=True)
    shown = [n.get("value") for n in parse(p).iter() if n.tag == "input" and n.get("name") == "shown"]
    assert shown and len(shown) == len(set(shown)), shown
    rows = run(A, lambda: A.session_step_list(sid))
    words = [r_["words"] for _st, rr in rows for r_ in rr]
    for w_ in ("Files delivered", "Send retouched photos"):
        assert words.count(w_) <= 1, rows

