import os
import sys
from datetime import timedelta
from urllib.parse import urlsplit

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client
from clockpin import freeze_clock

sync_api = pytest.importorskip("playwright.sync_api")
E = {"REMOTE_ADDR": "127.0.0.1"}
BASE = "https://app.test"
KEEP = ("content-type", "content-security-policy")

@pytest.fixture(scope="module")
def browser():
    try:
        pw = sync_api.sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as e:
        pytest.skip(f"chromium is not available: {e}")
    yield b
    b.close()
    pw.stop()

@pytest.fixture
def app_(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    for k, v in (("CRM_PHOTOS_DIR", "photos"), ("CRM_DATA_DIR", "data")):
        monkeypatch.setenv(k, str(tmp_path / v))
    (tmp_path / "data").mkdir()
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    con = A.connect()
    try:
        con.execute("INSERT INTO households (id, name) VALUES (1, 'Lopez')")
        con.execute("""INSERT INTO people (household_id, name, role, email, phone) VALUES
                       (1, 'Maria Lopez-Fernandez', 'parent', 'maria.lopez.fernandez@example.com', '555-123-4567')""")
        con.commit()
    finally:
        con.close()
    return A, c

@pytest.fixture(autouse=True)
def _calm_day(monkeypatch):

    freeze_clock(monkeypatch)

def _page(browser, c, width=1280, hover=True):
    def handle(route, request):
        u = urlsplit(request.url)
        path = u.path + ("?" + u.query if u.query else "")
        hdrs = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "x-file-name", "x-fetch")}
        if request.method == "POST":
            r = c.post(path, data=request.post_data_buffer or b"", headers=hdrs, environ_base=E)
        else:
            r = c.get(path, headers=hdrs, environ_base=E)
        if r.status_code in (301, 302, 303):
            loc = r.location
            route.fulfill(status=r.status_code, headers={"Location": BASE + loc if loc.startswith("/") else loc})
            return
        route.fulfill(status=r.status_code, body=r.data, headers={k: v for k, v in r.headers.items() if k.lower() in KEEP})
    ctx = browser.new_context(viewport={"width": width, "height": 800}, has_touch=not hover)
    ctx.route(BASE + "/**", handle)
    return ctx, ctx.new_page()

def test_n2_a_click_on_minor_after_typing_an_age_leaves_it_ticked(browser, app_):

    A, c = app_
    c.post("/setup/shoot", data={"preset_families": "1"}, environ_base=E)
    ctx, p = _page(browser, c)
    try:
        p.goto(BASE + "/inquiry?hid=1&type=family")
        p.fill("#f-subject_name", "June Lopez")
        p.click("#f-subject_age")
        p.keyboard.type("4")
        box = p.locator('input[name="subject_minor"]')
        box.click()
        assert box.is_checked()
        assert "under 18" in p.locator("[data-minor-note]").inner_text()
        p.fill("#f-subject_age", "30")
        p.locator("#f-subject_age").dispatch_event("change")
        assert not box.is_checked()
        box.click()
        assert box.is_checked()
    finally:
        ctx.close()

def test_n10_save_all_saves_the_good_photos_and_names_the_damaged_one(browser, tmp_path):
    import io
    import zipfile
    import arca
    from PIL import Image

    def jpeg(c):
        b = io.BytesIO()
        Image.new("RGB", (300, 200), c).save(b, "JPEG", quality=90)
        return b.getvalue()
    photos = [(f"Theo-0{i + 1}.jpg", jpeg((40 * i, 120, 200))) for i in range(5)]
    words = "bunny cadet river canal cameo quiet cedar aloe cable cargo"
    data = bytearray(arca.build_arca(photos, words).data)
    at = data.index(b'id="laa-2"')
    at = data.index(b">", at) + 200
    data[at] = ord("A") if data[at] != ord("A") else ord("B")
    path = tmp_path / "Sealed photos.html"
    path.write_bytes(bytes(data))
    ctx = browser.new_context(accept_downloads=True)
    page = ctx.new_page()
    try:
        page.goto(path.as_uri())
        page.wait_for_selector("#word")
        page.fill("#word", words)
        page.click("#open")
        page.wait_for_function("() => document.querySelectorAll('.cell').length === 5", timeout=30000)
        with page.expect_download() as dl:
            page.click("#dlallb")
        with zipfile.ZipFile(dl.value.path()) as z:
            assert z.testzip() is None
            assert z.namelist() == ["Theo-01.jpg", "Theo-02.jpg", "Theo-04.jpg", "Theo-05.jpg"]
            assert [z.read(n) for n in z.namelist()] == [b for n, b in photos if n != "Theo-03.jpg"]
        page.wait_for_selector("#savesay")
        said = page.text_content("#savesay")
        assert "Saved 4 of 5 photos" in said and "photo 3 (Theo-03.jpg)" in said
        assert "ask your photographer for a new file" in said
        assert "Try again" not in page.text_content("#dlallb")
    finally:
        ctx.close()

def test_n5_suggest_shows_in_place_and_keeps_what_was_typed(browser, tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "fresh.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "fresh-storage.json"))
    fresh_modules()
    import app as A
    c = A.app.test_client()
    ctx, p = _page(browser, c)
    try:
        p.goto(BASE + "/setup/owner")
        p.fill("#claim", "1A2B-3C4D-5E6F")
        p.fill("#name", "Lena Whitcombe")
        p.fill("#email", "lena@example.com")
        p.on("dialog", lambda d: (_ for _ in ()).throw(AssertionError("asked to leave the page: " + d.message)))
        p.click("text=Suggest a strong passphrase")
        words = p.locator("#pw-suggest .pw-words")
        assert words.is_visible() and len(words.inner_text().split()) == 6
        assert "suggest" not in p.url
        assert (p.input_value("#claim"), p.input_value("#name"), p.input_value("#email")) == \
            ("1A2B-3C4D-5E6F", "Lena Whitcombe", "lena@example.com")
        assert p.get_attribute("#pw", "type") == "password"
        p.check("[data-show-pw]")
        assert p.get_attribute("#pw", "type") == "text" and p.get_attribute("#pw2", "type") == "text"
    finally:
        ctx.close()

@pytest.mark.parametrize("width", [1280, 390])
def test_r6_back_from_sharing_the_row_opens_and_both_buttons_copy(browser, app_, width):
    A, c = app_
    c.post("/setup/shoot", data={"preset_families": "1"}, environ_base=E)
    from journey_env import new_session, set_stage
    sid = new_session(A, "family", "inquiry")
    set_stage(A, sid, "booked")
    link = "https://links.test/l/s-abcdefghijklmnopqrstuvw/#k=" + "K" * 43 + "&c=1"
    shared = dict(verb="Show the signing link and passphrase", form="esign_agreement", sid=sid, links=[
        dict(who="Maria", link=link, message="For Maria: " + link, word="amber fox river stone lamp", given="phone call")])
    A.hooks.step_actions.append(lambda label, s: shared if label == "Agreement signed" else None)
    ctx, p = _page(browser, c, width=width, hover=width > 500)
    ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
    try:
        p.goto(BASE + f"/c/1?s={sid}#f-agreement_signed-{sid}")
        dlg = p.locator(f"#f-agreement_signed-{sid}")
        dlg.wait_for(state="visible")
        assert "Send the link and the passphrase separately" in dlg.inner_text()
        for button, want in (("Copy the link", "For Maria: " + link), ("Copy the passphrase", "amber fox river stone lamp")):
            dlg.get_by_role("button", name=button).click()
            p.wait_for_function("w => navigator.clipboard.readText().then(t => t === w)", arg=want)
        assert dlg.evaluate("d => d.scrollWidth <= d.clientWidth + 1")
        if os.environ.get("R6_SHOT"):
            p.screenshot(path=os.environ["R6_SHOT"] + f"-{width}.png")
    finally:
        ctx.close()

@pytest.mark.parametrize("width", [1280, 390])
def test_share_again_under_more_opens_its_form_over_the_page(browser, app_, width):

    A, c = app_
    c.post("/setup/shoot", data={"preset_families": "1"}, environ_base=E)
    from journey_env import new_session, set_stage
    sid = new_session(A, "family", "inquiry")
    set_stage(A, sid, "booked")
    again = dict(verb="Share the agreement again", form="again", post="/x/share", fields=dict(back="/"), confirm="Share it?",
                 share=dict(routes={"call": "phone call"}, help="Given a separate way.", say="The link you sent stops working."))
    shared = dict(verb="Show the signing link", form="esign_agreement", sid=sid, more_items=[again],
                  links=[dict(who="Maria", link="https://links.test/l/x/#k=K", word="", given="")])
    A.hooks.step_actions.append(lambda label, s: shared if label == "Agreement signed" else None)
    ctx, p = _page(browser, c, width=width, hover=width > 500)
    try:
        p.goto(BASE + f"/c/1?s={sid}")
        row = p.locator("#row-agreement_signed")
        row.locator("details.ui-rowmore summary").click()
        row.get_by_text("Share the agreement again", exact=True).click()
        dlg = p.locator(f"#f-agreement_signed-{sid}-again")
        dlg.wait_for(state="visible")
        assert "The link you sent stops working." in dlg.inner_text() and dlg.locator("input[name=word]").is_checked()
        assert dlg.get_by_role("button", name="Share the agreement again").is_visible() and "/x/share" not in p.url
        assert dlg.evaluate("d => d.scrollWidth <= d.clientWidth + 1")
    finally:
        ctx.close()

