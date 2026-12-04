import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, jpeg, join, make_studio, new_session, one, run, sql
from journey_walker import Walker, parse
from test_305_journeys import page_of, quoted, retouch, upload
from test_162_browser import browser

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def words(c, url):
    return parse(c.get(url, environ_base=E).get_data(as_text=True)).words()

def closed_usb_gallery_online(A, c):

    retouch(c, False)
    sid = new_session(A, "family", "closed", delivery_method="usb", shoot_date=day(-10))
    w = Walker(A, c)
    w.open(page_of(sid))
    w.tap("Share a gallery")
    w.upload("export", [(f"family-{i}.jpg", jpeg()) for i in range(3)], upload, sid)
    w.tap("Build and put online")
    join("gallery", sid)
    join("gal-up", sid)
    assert one(A, "SELECT cw_fixed FROM galleries WHERE session_id=?", (sid,))[0] == "word"
    return sid, w

def more_item(p, label):

    root = parse(p)
    more = next(n for n in root.iter() if "ui-gal-more" in n.cls())
    for n in more.iter():
        if "ui-topic-item" in n.cls() or (n.tag in ("a", "button") and "ui-menu-item" in n.cls()):
            if n.words().startswith(label):
                return "is-off" not in n.cls(), n.words()
    return None

def test_310a_a_shared_gallery_has_its_passphrase_and_replace_the_link_keeps_one(studio):

    A, c = studio
    from plugins.gallery import codeword_made
    sid, w = closed_usb_gallery_online(A, c)
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    t = parse(p).words()
    assert "Anyone with this link can" not in t and "replace the link" not in t
    word = one(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0]
    assert codeword_made(word)
    item = more_item(p, "New passphrase")
    assert item and not item[0] and "Online with its passphrase" in item[1], item
    w.open(page_of(sid))
    w.tap("Replace this link")
    join("gallery", sid)
    p = c.get(page_of(sid), environ_base=E).get_data(as_text=True)
    item = more_item(p, "New passphrase")
    assert item and item[0], item
    now = one(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0]
    assert codeword_made(now) and "Passphrase: " + now in parse(p).words()

def test_310b_edit_details_shows_the_fixed_passphrase_instead_of_a_box_that_drops_it(studio):
    A, c = studio
    sid, _w = closed_usb_gallery_online(A, c)
    word = one(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0]
    e = c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    assert 'name="gallery_codeword"' not in e
    t = parse(e).words()
    assert f'"{word}"' in t and "its passphrase stays as it is" in t

    c.post(f"/session/{sid}/delivery", data={"gallery_codeword": "heron maple tide river", "delivery_method": "usb"},
           environ_base=E)
    assert one(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0] == word
    r = c.post(f"/session/{sid}/codeword", data={"back": page_of(sid)}, environ_base=E)
    assert "Not changed: the gallery is already online" in words(c, r.headers["Location"])
    assert one(A, "SELECT gallery_codeword FROM sessions WHERE id=?", (sid,))[0] == word

def test_310b_a_gallery_not_online_shows_its_passphrase_and_no_box(studio):
    A, c = studio
    sid = new_session(A, "family", "shot", shoot_date=day(-3), delivery_method="link")
    e = c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    assert 'name="gallery_codeword"' not in e and "New passphrase on the client page" in parse(e).words()

def test_310e_share_a_gallery_chosen_on_a_closed_session_never_says_after_the_shoot(studio):
    A, c = studio
    retouch(c, False)
    sid = new_session(A, "family", "closed", delivery_method="usb", shoot_date=day(-10))
    w = Walker(A, c)
    w.open(page_of(sid))
    w.tap("Share a gallery")
    item = more_item(c.get(page_of(sid), environ_base=E).get_data(as_text=True), "Share a gallery")
    assert item and not item[0], item
    assert "comes after the shoot" not in item[1] and "Already chosen: upload the photos, then build the gallery" in item[1]

    sid2 = new_session(A, "family", "booked", delivery_method="link", shoot_date=day(10))
    p = c.get(page_of(sid2), environ_base=E).get_data(as_text=True)
    if "ui-gal-more" in p:
        assert "Not yet: the gallery comes after the shoot" in more_item(p, "Share a gallery")[1]

def replace_forms(p):
    return [f for f in parse(p).iter() if f.tag == "form" and "/gallery/replace-link" in (f.get("action") or "")]

def test_310f_replace_this_link_names_a_qr_letter_only_where_there_is_one(studio):
    A, c = studio
    sid, w = closed_usb_gallery_online(A, c)
    forms = replace_forms(c.get(page_of(sid), environ_base=E).get_data(as_text=True))
    assert forms and all("QR letter" not in (f.get("data-confirm") or "") and "send the client the new link" in
                         (f.get("data-confirm") or "") for f in forms), [f.get("data-confirm") for f in forms]
    w.open(page_of(sid))
    w.tap("Replace this link")
    t = words(c, page_of(sid))
    assert "QR letter" not in t
    hist = [r[0] for r in A.connect().execute("SELECT action FROM audit WHERE session_id=? AND action LIKE 'Replaced%'", (sid,))]
    assert hist and "QR letter" not in hist[0]

    sql(A, "UPDATE sessions SET delivery_method='link', letter_mailed=? WHERE id=?", (day(-1), sid))
    sql(A, "UPDATE galleries SET upload_state='up', uploaded_at=?, cw_fixed='none' WHERE session_id=?", (day(-1), sid))
    forms = replace_forms(c.get(page_of(sid), environ_base=E).get_data(as_text=True))
    assert forms and all("send the client a new QR letter" in (f.get("data-confirm") or "") for f in forms)

def from_client(p):
    n = next((n for n in parse(p).iter() if n.get("id") == "from-client"), None)
    return n.words() if n is not None else ""

@pytest.mark.real_clock("sets the last gallery check in real seconds; the app measures its age with time.time()")
def test_310g_from_the_client_says_not_checked_before_the_app_has_looked(studio):
    A, c = studio
    sid, _w = closed_usb_gallery_online(A, c)
    last = next(fn for fn in A.hooks.client_online if fn.__name__ == "client_online").__globals__["LAST_CHECK"]
    last.clear()
    line = from_client(c.get(page_of(sid), environ_base=E).get_data(as_text=True))
    assert line.startswith("From the client: not checked yet") and "not opened yet" not in line, line
    import time
    last["at"] = time.time() + 1
    line = from_client(c.get(page_of(sid), environ_base=E).get_data(as_text=True))
    assert line.startswith("From the client: not opened yet (checked just now)"), line

def test_310d_mark_sent_on_a_sample_agreement_asks_first(studio, browser):
    from test_162_browser import BASE, _tab
    A, c = studio
    sid = new_session(A, "family", "inquiry", shoot_date=day(14), delivery_method="usb")
    quoted(A, c, sid)
    c.post(f"/session/{sid}/quick", data={"act": "book", "final_shown": "1", "final": "1"}, environ_base=E)

    def sent():
        return one(A, "SELECT sent FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0]
    for answer in (False, True):
        ctx, p = _tab(browser, c, 390)
        try:
            asked = []
            p.on("dialog", lambda d: (asked.append(d.message), d.accept() if answer else d.dismiss()))
            p.goto(BASE + f"/session/{sid}/agreement")
            assert p.locator(".draft").count()
            p.get_by_role("button", name="Mark sent").click()
            p.wait_for_timeout(600)
            assert len(asked) == 1 and asked[0].startswith("This still prints SAMPLE"), asked
            assert bool(sent()) is answer
        finally:
            ctx.close()

