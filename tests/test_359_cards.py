import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}
BASE = "https://app.test"

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    for k, v in (("CRM_PHOTOS_DIR", "photos"), ("CRM_DATA_DIR", "data")):
        monkeypatch.setenv(k, str(tmp_path / v))
    (tmp_path / "data").mkdir()
    fresh_modules()
    import app as A
    return A, signed_in_client(A)

def _dialog(page, id_):
    m = re.search(r'<dialog[^>]*id="%s-dlg"[^>]*>' % re.escape(id_), page)
    assert m, id_
    return m.group(0)

def test_profile_cards_show_what_is_set_and_the_forms_are_closed(env):
    A, c = env
    c.post("/settings?tab=profile", data={"form_id": "business", "photographer_name": "Ann Example"}, environ_base=E)
    page = c.get("/settings?tab=profile", environ_base=E).get_data(as_text=True)
    names = page.split('id="names"', 1)[1].split("<dialog", 1)[0]
    assert "Ann Example" in names and "Tax ID on invoices" in names and "Not set" in names
    for id_ in ("names", "contact"):
        assert " open" not in _dialog(page, id_)
    assert 'class="ms ui-sec-ic" aria-hidden="true">badge<' in page

def test_the_edit_link_without_script_shows_the_form_in_the_page(env):
    A, c = env
    page = c.get("/settings?tab=profile&edit=contact", environ_base=E).get_data(as_text=True)
    assert " open" in _dialog(page, "contact") and " open" not in _dialog(page, "names")
    assert 'href="/settings?tab=profile&amp;edit=names#names-dlg"' in page

def test_a_refused_save_comes_back_with_its_dialog_open(env):
    A, c = env
    r = c.post("/settings?tab=profile", data={"form_id": "reach", "business_website": "not a site"}, environ_base=E)
    page = c.get(r.headers["Location"], environ_base=E).get_data(as_text=True)
    assert "data-ui-dlg-open" in _dialog(page, "contact") and " open" not in _dialog(page, "names")

def test_a_save_says_saved_on_the_card(env):
    A, c = env
    r = c.post("/settings?tab=clients", data={"form_id": "minors-form", "clients_posted": "1", "age_majority": "19"}, environ_base=E)
    assert "saved=minors-form" in r.headers["Location"]
    page = c.get(r.headers["Location"], environ_base=E).get_data(as_text=True)
    card = page.split('id="minors"', 1)[1].split("<dialog", 1)[0]
    assert "19" in card and "Saved." in card

def test_the_split_forms_leave_each_others_fields_alone(env):
    A, c = env
    c.post("/settings?tab=clients", data={"form_id": "clients-form", "clients_posted": "1", "check_in_snooze_months": "9"}, environ_base=E)
    c.post("/settings?tab=clients", data={"form_id": "minors-form", "clients_posted": "1", "age_majority": "21"}, environ_base=E)
    page = c.get("/settings?tab=clients", environ_base=E).get_data(as_text=True)
    assert "9 months" in page and ">21<" in page
    c.post("/settings?tab=profile", data={"form_id": "business", "photographer_name": "Ann"}, environ_base=E)
    c.post("/settings?tab=profile", data={"form_id": "reach", "business_phone": "555"}, environ_base=E)
    page = c.get("/settings?tab=profile", environ_base=E).get_data(as_text=True)
    assert "Ann" in page and "555" in page

def test_branding_cards(env):
    A, c = env
    page = c.get("/settings?tab=branding", environ_base=E).get_data(as_text=True)
    card = page.split('id="gallery-look-card"', 1)[1].split("<dialog", 1)[0]
    assert "Classic" in card and "Proof mark" in card
    assert 'id="gallery-look"' in page.split('id="gallery-look-card-dlg"', 1)[1]
    assert "Upload a logo" in page.split('id="logo-sec"', 1)[1].split("<dialog", 1)[0]

@pytest.fixture(scope="module")
def browser():
    try:
        from playwright import sync_api
        pw = sync_api.sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as e:
        pytest.skip(f"chromium is not available: {e}")
    yield b
    b.close()
    pw.stop()

def _tab(browser, c, width=1280):
    from urllib.parse import urlsplit

    def handle(route, request):
        u = urlsplit(request.url)
        path = u.path + ("?" + u.query if u.query else "")
        hdrs = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "sec-fetch-mode", "x-la-background", "x-la-inplace")}
        r = (c.post(path, data=request.post_data_buffer or b"", headers=hdrs, environ_base=E) if request.method == "POST"
             else c.get(path, headers=hdrs, environ_base=E))
        for _ in range(5):
            if r.status_code not in (301, 302, 303):
                break
            lu = urlsplit(r.location)
            r = c.get(lu.path + ("?" + lu.query if lu.query else ""), environ_base=E)
        route.fulfill(status=r.status_code, body=r.data,
                      headers={k: v for k, v in r.headers.items() if k.lower() in ("content-type", "content-security-policy")})
    ctx = browser.new_context(viewport={"width": width, "height": 800})
    ctx.route(BASE + "/**", handle)
    return ctx, ctx.new_page()

def test_edit_opens_a_modal_and_escape_puts_back_what_was_typed(browser, env):
    A, c = env
    ctx, p = _tab(browser, c)
    try:
        p.goto(BASE + "/settings?tab=profile")
        p.click("#names .sui-card-edit")
        assert p.evaluate("document.getElementById('names-dlg').matches(':modal')")
        p.fill("#f-studio_name", "Typed but not saved")
        p.once("dialog", lambda d: d.accept())
        p.keyboard.press("Escape")
        assert not p.evaluate("document.getElementById('names-dlg').open")
        assert p.input_value("#f-studio_name") != "Typed but not saved"
    finally:
        ctx.close()

def test_saving_from_the_dialog_updates_the_card(browser, env):
    A, c = env
    ctx, p = _tab(browser, c)
    try:
        p.goto(BASE + "/settings?tab=profile")
        p.click("#contact .sui-card-edit")
        p.fill("#f-business_phone", "555-0199")
        p.click("#contact-dlg .sui-save button")
        p.wait_for_load_state()
        assert "555-0199" in p.inner_text("#contact .sui-card-facts")
        assert not p.evaluate("document.getElementById('contact-dlg').open")
    finally:
        ctx.close()

def test_a_link_to_a_field_opens_its_dialog(browser, env):
    A, c = env
    ctx, p = _tab(browser, c)
    try:
        p.goto(BASE + "/settings?tab=clients#f-age_majority")
        assert p.evaluate("document.getElementById('minors-dlg').matches(':modal')")
        assert p.evaluate("document.activeElement.id") == "f-age_majority"
    finally:
        ctx.close()

