import html
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, make_studio, new_session

def _more(page, topic):
    i = page.index(f'id="more-{topic}"')
    return page[i:page.index("</details>", i)]

def test_delivery_details_is_reachable_on_a_shot_session(tmp_path, monkeypatch):

    A, c = make_studio(tmp_path, monkeypatch)
    sid = new_session(A, stage="shot", shoot_date="2026-01-01")
    page = html.unescape(c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True))
    assert 'id="delivery"' not in page
    menu = _more(page, "session")
    m = re.search(r'href="([^"]+)"><span class="ui-topic-label">Delivery details</span>', menu)
    assert m and "show=delivery" in m.group(1) and m.group(1).endswith("#delivery")
    opened = c.get(m.group(1).split("#")[0], environ_base=E).get_data(as_text=True)
    assert 'id="delivery"' in opened
    A.hooks.session_tabs.append(lambda s_: ("Spot Check", None, "<p>a plugin part</p>"))
    opened = c.get(m.group(1).split("#")[0], environ_base=E).get_data(as_text=True)
    assert 'id="spot-check">Spot Check</h3>' in opened
    A.hooks.session_tabs.pop()
    booked = new_session(A, stage="booked")
    page = html.unescape(c.get(f"/c/1?s={booked}", environ_base=E).get_data(as_text=True))
    assert "Delivery details" not in _more(page, "session")

NAV_PLUGIN = '''NETWORK = []

def register(ctx):
    ctx.switchable(label="Spot list")

    @ctx.app.get("/spot-list", endpoint="spot_list")
    def spot_list():
        from flask import render_template_string
        return render_template_string('{% extends "base.html" %}{% block body %}spots{% endblock %}')

    @ctx.app.get("/spot-list/<int:n>", endpoint="spot_one")
    def spot_one(n):
        return "one"

    ctx.hooks.nav.append(("Spot list", "spot_list"))
    ctx.hooks.nav.append(("Not mine", "clients"))
    ctx.hooks.nav.append(("Needs a number", "spot_one"))
'''

def test_a_plugins_top_bar_link_shows_while_it_is_on(tmp_path, monkeypatch):

    from helpers import fresh_modules, signed_in_client
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "spotlist.py").write_text(NAV_PLUGIN)
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_PLUGIN_DIRS", str(mine))
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    assert "spotlist" in A.LOADED

    def bar(url="/"):
        page = c.get(url, environ_base=E).get_data(as_text=True)
        i = page.index('<nav class="sections"')
        return page[i:page.index("</nav>", i)]
    assert "Spot list" not in bar()
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('plugin_on_spotlist', '1')")
    con.commit()
    con.close()
    nav = bar()
    assert re.search(r'<a href="/spot-list"[^>]*>Spot list</a>', nav)
    assert "Not mine" not in nav and "Needs a number" not in nav
    assert re.search(r'<a href="/spot-list"[^>]*class="on"[^>]*>Spot list</a>', bar("/spot-list"))

def test_a_refused_certificate_is_never_called_a_typo(monkeypatch):

    import http.client
    import ssl
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import calsend
    import plugin_install

    def refused(self):
        raise ssl.SSLCertVerificationError(1, "certificate verify failed: CA cert does not include key usage")
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", refused)
    try:
        calsend.fetch("GET", "https://plugins.example/catalog-2.json", peer_ok=lambda a: True)
        raise AssertionError("fetched")
    except calsend.SendError as e:
        assert e.words == "its security certificate isn't one this studio can trust"
    try:
        plugin_install._get("https://plugins.example/catalog-2.json", 1000, None, what="The plugin list",
                            nothing="Nothing changed.")
        raise AssertionError("fetched")
    except plugin_install.Refused as e:
        assert str(e) == ("The plugin list couldn't be downloaded: its security certificate isn't one this studio can"
                          " trust. Nothing changed.")
        assert "typos" not in str(e)

def test_the_walk_through_never_adds_s_to_a_type_name(tmp_path, monkeypatch):

    from test_user_testing_fixes import _app, E as E_
    A, c = _app(tmp_path, monkeypatch)
    pages = []
    for n in range(40):
        r = c.get(f"/settings/type/family/walk/{n}", environ_base=E_)
        if r.status_code == 200:
            pages.append(html.unescape(r.get_data(as_text=True)))
    text = "\n".join(pages)
    assert "Terms for Family</h2>" in text and ">the Family settings</a>" in text
    assert "Family's" not in text
    edit = html.unescape(c.get("/settings/type/family?all=1", environ_base=E_).get_data(as_text=True))
    assert "Family's" not in edit and "Put the Family steps back to the defaults?" in edit

def test_a_long_note_on_a_task_goes_under_the_row(tmp_path, monkeypatch):

    import pytest
    from test_162_browser import BASE, _tab
    try:
        from playwright import sync_api
        pw = sync_api.sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as e:
        pytest.skip(f"chromium is not available: {e}")
    from journey_env import day
    A, c = make_studio(tmp_path, monkeypatch)
    from journey_env import sql
    sid = new_session(A, stage="booked", shoot_date=day(3))
    sql(A, "INSERT INTO tasks (session_id, title, stage, own, sort) VALUES (?, 'Pack the reflector', 'booked', 1, 1)", (sid,))
    ctx, p = _tab(b, c, 1440)
    p.on("dialog", lambda d: d.accept())
    try:
        p.goto(BASE + f"/c/1?s={sid}")
        what = "Pack the reflector"
        row = p.locator("li.ui-todo", has_text=what).first
        title = row.locator(".ui-todo-what")
        tall = title.bounding_box()["height"]
        long = ("Your web host hands out files that must stay private, so nothing was shared. Contact your web host to"
                " turn on .htaccess files for your galleries' folder, then try again.")
        with c.session_transaction() as s:
            s["notice"] = long
            s["notice_refused"] = True
        row.get_by_role("button", name="Mark done").click()
        note = p.locator(".ui-note[data-ui-note]")
        note.wait_for()
        assert long in note.text_content()
        assert p.evaluate("document.querySelector('.ui-note[data-ui-note]').parentElement.matches('li.ui-todo')")
        title = p.locator("li.ui-todo", has_text=what).first.locator(".ui-todo-what")
        assert title.bounding_box()["height"] <= tall + 2 and title.bounding_box()["width"] > 150
    finally:
        ctx.close()
        b.close()
        pw.stop()

def test_recording_the_balance_says_it_is_paid(tmp_path, monkeypatch):

    from journey_env import run, sql
    A, c = make_studio(tmp_path, monkeypatch)
    sid = new_session(A, stage="shot", shoot_date="2026-01-01")
    sql(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Session', 400, 'fee')", (sid,))
    due = run(A, lambda: A.totals(sid)["due"])

    def pay(amount):
        c.post(f"/session/{sid}/money", data=dict(what="payment", kind="balance", amount=f"{amount:.2f}",
                                                  method="check", back=f"/c/1?s={sid}"), environ_base=E)
        with c.session_transaction() as s:
            return s.pop("notice", "")
    assert pay(100) == f"Recorded $100.00 from The Hollis Family. Balance ${due - 100:,.2f}."
    assert pay(due - 100) == f"Recorded ${due - 100:,.2f} from The Hollis Family. Paid in full."

def test_a_second_copy_on_a_drive_you_plug_in_is_listed_as_one(tmp_path, monkeypatch):

    make_studio(tmp_path, monkeypatch)
    import setup
    c = setup.backend_from_form({"secondary_type": "local.drive", "secondary_path": "/mnt/usb/backups"}, "secondary_")
    assert c == {"type": "local", "path": "/mnt/usb/backups", "drive": True}
    assert setup.conn_rows(c)[0] == ("Kind", "A drive you plug in") and setup.provider_of(c) == "local.drive"
    folder = setup.backend_from_form({"primary_type": "local", "primary_path": "/vault"}, "primary_")
    assert folder == {"type": "local", "path": "/vault"} and setup.provider_of(folder) == ""
    assert setup.conn_rows(folder)[0] == ("Kind", "A folder on this machine or a mounted share")
    from vault import backends as B
    (tmp_path / "usb").mkdir()
    B.LocalBackend.init_root(str(tmp_path / "usb"))
    assert B.from_config(dict(c, path=str(tmp_path / "usb"))).root == str(tmp_path / "usb")

def test_a_studio_with_no_events_is_never_shown_their_deposit(tmp_path, monkeypatch):

    A, c = make_studio(tmp_path, monkeypatch)
    card = c.get("/setup/money", environ_base=E).get_data(as_text=True)
    card = card[card.index('id="deposits-card"'):]
    card = card[:card.index("</section>")]
    assert "Deposit to hold a date" in card and "Deposit for events" not in card and "Event photos ready within" not in card
    c.post("/setup/shoot", data={"preset_families": "1", "preset_events": "1"}, environ_base=E)
    card = c.get("/setup/money", environ_base=E).get_data(as_text=True)
    card = card[card.index('id="deposits-card"'):]
    assert "Deposit for events" in card[:card.index("</section>")] and "Event photos ready within" in card

def test_q28_no_event_lines_in_the_edit_form_or_inquiry_without_events(tmp_path, monkeypatch):

    A, c = make_studio(tmp_path, monkeypatch)
    page = c.get("/setup/money", environ_base=E).get_data(as_text=True)
    assert "Deposit for events" not in page and "Event photos ready within" not in page
    assert 'type="hidden" name="event_pct"' in page and 'type="hidden" name="event_delivery_days"' in page
    assert "A team, school, or group day" not in c.get("/inquiry", environ_base=E).get_data(as_text=True)
    c.post("/setup/shoot", data={"preset_families": "1", "preset_events": "1"}, environ_base=E)
    assert 'id="f-event_pct"' in c.get("/setup/money", environ_base=E).get_data(as_text=True)
    assert "A team, school, or group day" in c.get("/inquiry", environ_base=E).get_data(as_text=True)

