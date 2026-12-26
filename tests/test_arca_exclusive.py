import ast
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client

ROOT = Path(__file__).resolve().parent.parent
E = {"REMOTE_ADDR": "127.0.0.1"}

PUBLISHING = re.compile(r"galler|/letters/|print|studio-page|/deliver|picks|card|preview|download|export|zip|mail|send|share|offer")
STUDIO_WIDE = "studio-wide, no one session: its photos pass the studio page's data-layer check (why_not)"
TAKES_DOWN = "takes a gallery down or closes it: publishes nothing (a sealed file session never has a gallery)"
SEALED_ONLY = "the sealed file's own route: refuses (404) any session that is not a sealed file session"
GALLERIES_ALL = "every gallery at once: its queries leave sealed file sessions out (data layer), and one never has a gallery"
EXEMPT = {
    "client_export": "the page for the client's own data (sealed); strips the sealed file passphrase (test_arca_session.py)",
    "client_export_make": "the client's own data, sealed; strips the sealed file passphrase (tested in test_arca_session.py)",
    "client_export_old": "the client export's old address: a redirect, no photos",
    "settings_export": "studio settings, no session", "settings_import_gallery": "studio settings, no session",
    "money_accounts": "the books, no photos", "money_accounts_zip": "the books' old address: a redirect, no photos",
    "clients_export_sealed": "the client list (sealed), no session and no photos", "clients_export_make": "the client list (sealed), no photos",
    "sealed_export_ready": "the sealed export's passphrase page, no photos", "sealed_export_file": "the sealed export's file, no photos",
    "galleries_view": "a list for the photographer", "gallery_status": "a read for the photographer",
    "gallery_cover": "the cover thumbnail on the photographer's list of galleries; none exists for a sealed file session",
    "gallery_font_file": "a font for the photographer's settings page",
    "galleries_clear_old": TAKES_DOWN, "galleries_forget_host": TAKES_DOWN, "galleries_strays_keep": TAKES_DOWN,
    "galleries_strays_remove": TAKES_DOWN, "gallery_close_now": TAKES_DOWN, "gallery_closing_day": TAKES_DOWN,
    "gallery_take_down_now": TAKES_DOWN, "gallery_leave_closed": "notes the client's close was seen: publishes nothing", "gallery_put_back_page": "the dark page of a gallery that came down: no photos",
    "galleries_move": GALLERIES_ALL, "galleries_move_go": GALLERIES_ALL, "galleries_rebuild_details": GALLERIES_ALL,
    "gallery_refit_retry": GALLERIES_ALL, "gallery_sync_now": GALLERIES_ALL,
    "letter_release": "the print release (permission to print), no photos and no link",
    "letter_labels": "labels for a drive the photographer fills: the session's own delivery record",
    "prints_order": "reads an order; none exists for a sealed file session", "prints_invoice": "reads an order's invoice",
    "prints_line_image": "the photographer's view of an order line", "prints_line_photo": "the photographer's view",
    "prints_crop": "the photographer's view of a crop", "prints_prepare": "the photographer's view before the lab",
    "prints_prepare_takeback": "undoes a prepare: publishes nothing", "prints_review": "the photographer's list",
    "prints_settings": STUDIO_WIDE, "prints_save": STUDIO_WIDE, "prints_fill": STUDIO_WIDE,
    "prints_lab_choice": STUDIO_WIDE, "prints_lab_costs": STUDIO_WIDE, "prints_lab_starter": STUDIO_WIDE,
    "prints_switch": STUDIO_WIDE,
    "delivery_undo": "undoes a recorded handover: publishes nothing",
    "session_intake_send": "the intake form to the client: no photos", "quote_preview": "the quote, no photos",
    "quote_send": "the quote, no photos", "originals_zip": "the photographer's own originals (requirements R5)",
    "studio_page": STUDIO_WIDE, "studio_page_forget_host": STUDIO_WIDE, "studio_page_favicon": STUDIO_WIDE,
    "studio_page_favicon_png": STUDIO_WIDE, "studio_page_inquiries": STUDIO_WIDE, "studio_page_review": STUDIO_WIDE,
    "studio_page_thumb": STUDIO_WIDE, "studio_page_photo": STUDIO_WIDE, "studio_page_add_own": "the photographer's own photos",
    "studio_page_preview_build": STUDIO_WIDE, "studio_page_put_back": STUDIO_WIDE, "studio_page_remove_file": STUDIO_WIDE,
    "studio_page_replace": STUDIO_WIDE, "studio_page_status": "a read for the photographer", "studio_page_save": STUDIO_WIDE, "studio_page_show": STUDIO_WIDE,
    "studio_page_switch": STUDIO_WIDE, "studio_page_take_down": STUDIO_WIDE, "studio_page_take_down_earlier": STUDIO_WIDE,
    "studio_page_upload": STUDIO_WIDE, "studio_page_widget": STUDIO_WIDE, "studio_page_preview": STUDIO_WIDE,
    "studio_page_preview_file": STUDIO_WIDE,
    "type_walk_preview": "a session type's walk-through, no session",
    "contact_email": "adds an email address to the client's record: sends nothing",
    "session_delivery": "records delivery dates the photographer types: publishes nothing",
    "setup_gallery_app_key": "setup, no session",
    "calendar_send_settings": "the calendar, no photos", "calendar_send_caldav": "the calendar, no photos",
    "calendar_send_cancel": "the calendar, no photos", "calendar_send_google": "the calendar, no photos",
    "calendar_send_now": "the calendar, no photos", "calendar_send_off": "the calendar, no photos",
    "calendar_send_outlook_start": "the calendar, no photos", "calendar_send_outlook_finish": "the calendar, no photos",
    "calendar_send_pick": "the calendar, no photos", "calendar_send_test": "the calendar, no photos",

    "letter_sealed": SEALED_ONLY, "sealed_file_download": SEALED_ONLY,
}

@pytest.fixture
def arca_env(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries"), ("CRM_SITE_ROOT", "site")):
        monkeypatch.setenv(k, str(tmp_path / v))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    return A, c

def run(A, sql, args=()):
    con = A.connect()
    try:
        cur = con.execute(sql, args)
        con.commit()
        return cur.lastrowid
    finally:
        con.close()

def one(A, sql, args=()):
    con = A.connect()
    try:
        return con.execute(sql, args).fetchone()
    finally:
        con.close()

def new_session(A, name, arca=False, stage="shot"):
    with A.app.test_request_context():
        hid = A.x("INSERT INTO households (name) VALUES (?)", (name,))
        sid = A.create_session(hid, "family", stage=stage, shoot_date="2026-06-10")
        A.db().commit()
    if arca:
        con = A.connect()
        try:
            import arca_session as arca_
            arca_.set_arca(con, sid)
            con.commit()
        finally:
            con.close()
    return sid

def test_every_publishing_route_is_guarded_or_exempt_with_a_reason(arca_env):
    A, c = arca_env
    import arca_session
    eps = {r.endpoint for r in A.app.url_map.iter_rules()}
    assert not set(arca_session.ROUTES) - eps - PLUGIN_ROUTES, "arca_session.ROUTES names a route that no longer exists"
    assert not set(EXEMPT) & set(arca_session.ROUTES)
    missing = sorted(f"{r.endpoint} {r.rule}" for r in A.app.url_map.iter_rules()
                     if PUBLISHING.search(r.rule) and r.endpoint not in arca_session.ROUTES and r.endpoint not in EXEMPT)
    assert not missing, ("a route that may publish for a session is neither guarded (arca_session.ROUTES) nor exempt here "
                         "with a reason: " + ", ".join(missing))
    assert set(arca_session.ROUTES.values()) <= set(arca_session.WHAT)

PLUGIN_ROUTES = {"prints_gallery_switch", "prints_act", "prints_line", "prints_crop_save", "prints_prepare_zip"}

def _url_and_method(A, ep, sid, oid):
    rule = next(r for r in A.app.url_map.iter_rules() if r.endpoint == ep)
    gid = one(A, "SELECT gallery_id FROM sessions WHERE id=?", (sid,))[0]
    vals = {"sid": sid, "gid": gid, "p": "index.html", "oid_": oid, "lid": 1, "do": "cancel"}
    with A.app.test_request_context():
        from flask import url_for
        url = url_for(ep, **{a: vals[a] for a in rule.arguments})
    return url, ("POST" if "POST" in rule.methods else "GET")

def test_every_guarded_route_is_refused_for_a_sealed_file_session_before_it_runs(arca_env, monkeypatch):

    A, c = arca_env
    import arca_session
    plain, sealed_ = new_session(A, "Plain"), new_session(A, "Sealed", arca=True)
    orders = {s_: run(A, "INSERT INTO print_orders (oid, gid, session_id, state, payload) VALUES (?, 'g-x', ?, 'new', '{}')",
                      (f"o{s_}", s_)) for s_ in (plain, sealed_)}
    run(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('plugin_on_prints', '1')")
    ran = []
    routes = {ep: w for ep, w in arca_session.ROUTES.items() if ep in A.app.view_functions}
    assert set(arca_session.ROUTES) - set(routes) <= PLUGIN_ROUTES
    for ep in routes:
        monkeypatch.setitem(A.app.view_functions, ep, lambda _ep=ep, **kw: (ran.append(_ep), "ran")[1])
    lines_before = one(A, "SELECT COUNT(*) FROM audit WHERE session_id=?", (sealed_,))[0]
    for ep, what in sorted(routes.items()):
        url, method = _url_and_method(A, ep, sealed_, orders[sealed_])
        r = c.open(url, method=method, data={"sure": "1"} if method == "POST" else None, environ_base=E)
        assert ep not in ran, f"{ep} ran for a sealed file session"
        if what == "preview":
            assert r.status_code == 404, ep
        else:
            assert r.status_code in (302, 303), (ep, r.status_code)
            with c.session_transaction() as s_:
                assert s_.get("notice") == arca_session.refusal(what), ep
        url, method = _url_and_method(A, ep, plain, orders[plain])
        c.open(url, method=method, data={} if method == "POST" else None, environ_base=E)
        assert ran[-1:] == [ep], f"{ep} did not reach its own code for an ordinary session"
    assert one(A, "SELECT COUNT(*) FROM audit WHERE session_id=?", (sealed_,))[0] == lines_before

def test_the_guard_answers_by_session_gallery_id_and_print_order(arca_env):
    A, c = arca_env
    import arca_session
    plain, sealed_ = new_session(A, "Plain"), new_session(A, "Sealed", arca=True)
    con = A.connect()
    try:
        assert arca_session.arca_blocks(con, sealed_, "gallery") == arca_session.refusal("gallery")
        assert arca_session.arca_blocks(con, plain, "gallery") == "" and arca_session.arca_blocks(con, None, "gallery") == ""
        assert arca_session.arca_blocks(con, 99999, "gallery") == ""
    finally:
        con.close()
    for w in arca_session.WHAT:
        assert "sealed file" in arca_session.refusal(w) and "escrow" not in arca_session.refusal(w)

def test_a_sealed_file_session_never_joins_a_group_event_after_the_choice(arca_env):

    A, c = arca_env
    plain, sealed_ = new_session(A, "Plain"), new_session(A, "Sealed", arca=True)
    eid = run(A, "INSERT INTO events (name, date) VALUES ('School day', '2026-06-20')")
    for sid in (plain, sealed_):
        r = c.post(f"/session/{sid}", data={"title": "Spring", "type": "family", "shoot_date": "2026-06-10",
                                            "event_id": str(eid)}, environ_base=E)
        assert r.status_code in (200, 302)
    assert one(A, "SELECT event_id FROM sessions WHERE id=?", (plain,))[0] == eid
    ev_, title_ = one(A, "SELECT event_id, title FROM sessions WHERE id=?", (sealed_,))
    assert ev_ is None and title_ != "Spring"
    with c.session_transaction() as s_:
        assert "can't join a group event" in (s_.get("notice") or "")
    r = c.post(f"/session/{sealed_}", data={"title": "Spring", "type": "family", "shoot_date": "2026-06-10",
                                           "event_id": ""}, environ_base=E)
    assert tuple(one(A, "SELECT event_id, title FROM sessions WHERE id=?", (sealed_,))) == (None, "Spring")

def test_only_the_session_save_sets_a_sessions_event():

    found = []
    for path in [ROOT / "app.py"] + sorted((ROOT / "plugins").glob("*.py")):
        tree = ast.parse(path.read_text())
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search(
                        r"UPDATE\s+sessions\s+SET\b(?:(?!WHERE)[^;])*?[\s,]event_id\s*=", node.value, re.I | re.S):
                    found.append((path.name, fn.name))
    assert sorted(set(found)) == [("app.py", "session_save")], found

MODULES = ["plugins/studio_page.py", "plugins/print_core.py", "printorders.py", "refit.py",
           "plugins/gallery.py", "plugins/letters.py"]
PICKS_SESSIONS = re.compile(r"\b(FROM|JOIN)\s+sessions\s+s\b", re.I)
READS = "reads for the photographer, or by one session or gallery ID: publishes nothing"
REVIEWED = {
    ("plugins/studio_page.py", "session_row"): "the one session's row; why_not refuses a sealed file session",
    ("plugins/studio_page.py", "collect_picks"): "collects what clients sent to galleries online; none for a sealed file session",
    ("plugins/studio_page.py", "inquiry_items"): "inquiries from the studio page form: no photos",
    ("plugins/gallery.py", "folder_proof"): READS, ("plugins/gallery.py", "check_gallery"): READS,
    ("plugins/gallery.py", "_page_set_known"): READS,
    ("plugins/gallery.py", "remember_present_modes"): "U2: keeps each gallery's kind at unlock; publishes nothing",
    ("plugins/gallery.py", "flag_new_words"): "flags galleries online for a new passphrase: publishes nothing",
    ("plugins/gallery.py", "arca_problem"): "finds a sealed file session's gallery ID, to refuse it",
    ("plugins/gallery.py", "word_problem"): READS, ("plugins/gallery.py", "has_word"): READS,
    ("plugins/gallery.py", "_moved_here"): READS, ("plugins/gallery.py", "f"): READS,
    ("plugins/gallery.py", "_migrate_cols"): "schema upkeep at unlock",
    ("plugins/gallery.py", "picks_before_delete"): "collects picks before a folder comes down",
    ("plugins/gallery.py", "gallery_adopt"): "names the clients of a folder to adopt; the route is guarded",
    ("plugins/gallery.py", "adopted_end"): READS, ("plugins/gallery.py", "possibly_online"): READS,
    ("plugins/gallery.py", "check_moved"): "collects picks sent to an old copy", ("plugins/gallery.py", "clear_leftovers"): TAKES_DOWN,
    ("plugins/gallery.py", "retime_all"): "deadlines of galleries online (none for a sealed file session)",
    ("plugins/gallery.py", "clear_old_dark"): TAKES_DOWN, ("plugins/gallery.py", "draft_status_sid"): READS,
    ("plugins/gallery.py", "take_down"): TAKES_DOWN, ("plugins/gallery.py", "reset_online"): TAKES_DOWN,
    ("plugins/gallery.py", "reset_take_down"): TAKES_DOWN, ("plugins/gallery.py", "served_check"): READS,
    ("plugins/gallery.py", "served_today"): READS,
    ("plugins/gallery.py", "window_changed"): "a gallery online gets its new closing day (none for a sealed file session)",
    ("plugins/gallery.py", "client_check"): READS, ("plugins/gallery.py", "galleries_view"): READS,
    ("plugins/gallery.py", "stale_details"): READS, ("plugins/gallery.py", "gallery_cover"): READS,
    ("plugins/gallery.py", "redo_today"): "Today's list of galleries flagged for a new passphrase",
    ("plugins/gallery.py", "client_closed_today"): "Today's list of galleries the client closed: publishes nothing",
    ("plugins/gallery.py", "close_gen"): READS,
    ("plugins/letters.py", "load"): "a letter's session; letter_qr and letter_card are guarded routes",
}

MUST_FILTER = {("plugins/studio_page.py", "eligible_sessions"), ("plugins/studio_page.py", "studio_page"),
               ("plugins/print_core.py", "gallery_row"),
               ("plugins/print_core.py", "collect_all"), ("plugins/print_core.py", "offers_down"),
               ("refit.py", "run_all"), ("plugins/gallery.py", "move_rows"), ("plugins/gallery.py", "new_link_rows"),
               ("plugins/gallery.py", "sync_once"), ("plugins/gallery.py", "gallery_link")}

def _session_queries():

    out = []
    for f in MODULES:
        tree = ast.parse((ROOT / f).read_text(encoding="utf-8"))
        stack = []

        class V(ast.NodeVisitor):
            def visit_FunctionDef(self, n):
                stack.append(n.name)
                self.generic_visit(n)
                stack.pop()

            def visit_Constant(self, n):
                if isinstance(n.value, str) and PICKS_SESSIONS.search(n.value):
                    out.append((f, stack[-1] if stack else "", n.lineno, n.value))
        V().visit(tree)
    return out

def test_every_query_that_picks_sessions_for_publishing_leaves_sealed_file_sessions_out():
    found = _session_queries()
    unfiltered = sorted({(f, fn) for f, fn, _, sql in found if "delivery IS NULL" not in sql} - set(REVIEWED))
    assert not unfiltered, ("a query that picks sessions neither filters sealed file sessions (s.delivery IS NULL) nor "
                            f"is reviewed here: {unfiltered}")
    filtered = {(f, fn) for f, fn, _, sql in found if "delivery IS NULL" in sql}
    assert MUST_FILTER <= filtered, sorted(MUST_FILTER - filtered)
    have = {(f, fn) for f, fn, _, _ in found}
    assert not set(REVIEWED) - have, f"reviewed queries no longer there: {sorted(set(REVIEWED) - have)}"

def test_the_studio_page_check_and_the_galleries_chokepoints_name_sealed_file_sessions():
    src = (ROOT / "plugins" / "studio_page.py").read_text(encoding="utf-8")
    why_not = src.split("def why_not(", 1)[1].split("\n    def ", 1)[0]
    assert 's["delivery"]' in why_not
    g_src = (ROOT / "plugins" / "gallery.py").read_text(encoding="utf-8")
    assert "arca_problem(gid) or word_problem(gid)" in g_src.split("def upload_gallery(", 1)[1].split("\ndef ", 1)[0]
    assert "arca_session(s)" in g_src.split("    def ensure(s):", 1)[1].split("\n    def ", 1)[0]

def test_a_sealed_file_sessions_gallery_never_goes_up_and_has_no_link(arca_env):

    A, c = arca_env
    import arca_session
    plain, sealed_ = new_session(A, "Plain"), new_session(A, "Sealed", arca=True)
    for s_ in (plain, sealed_):
        run(A, "INSERT INTO galleries (session_id, key, built_at) VALUES (?, 'a2V5', '2026-06-12')", (s_,))
    G = A.app.view_functions["build_gallery"].__globals__
    gid = one(A, "SELECT gallery_id FROM sessions WHERE id=?", (sealed_,))[0]
    with pytest.raises(RuntimeError) as e:
        G["upload_gallery"](gid, 30)
    assert str(e.value) == arca_session.refusal("gallery")
    assert G["arca_problem"](one(A, "SELECT gallery_id FROM sessions WHERE id=?", (plain,))[0]) == ""
    with A.app.test_request_context():
        link = A.app.config["gallery_link"]
        assert link(sealed_) is None and link(plain)
        mail = A.app.config["gallery_link_mail"]
        assert mail(A.q("SELECT * FROM sessions WHERE id=?", (sealed_,), one=True)) == ""

def test_a_sealed_file_session_has_no_gallery_block_or_gallery_steps(arca_env):
    A, c = arca_env
    sealed_ = new_session(A, "Sealed", arca=True)
    with A.app.test_request_context():
        url = A.stage_url(sealed_)
    page = c.get(url, environ_base=E, follow_redirects=True).get_data(as_text=True)
    assert "Sealed file delivery: no online gallery" in page
    for word in ("Build gallery", "Share a gallery", "Deliver without picks"):
        assert word not in page, word
    with A.app.test_request_context():
        s_ = A.q("SELECT * FROM sessions WHERE id=?", (sealed_,), one=True)
        assert A.gallery_unasked(s_, A.C.WORKFLOW[s_["type"]])
        assert not A.app.config["gallery_for"](s_)

from test_studio_page import env, session_photo, switch_on

def test_the_studio_page_never_offers_or_shows_a_sealed_file_sessions_photos(env):
    A, c, S, tmp, web = env
    switch_on(c)
    a = session_photo(A, "a.jpg")
    c.post("/settings/studio-page/photos/from/1", data={"file": [a]}, environ_base=E)
    c.post("/settings/studio-page/preview", environ_base=E)
    assert len(list((S.SITE_ROOT / "preview" / "photos").iterdir())) == 1
    page = c.get("/settings/studio-page", environ_base=E).get_data(as_text=True)
    assert '<option value="1"' in page

    con = A.connect()
    con.execute("UPDATE sessions SET delivery='arca' WHERE id=1")
    con.commit(); con.close()
    c.post("/settings/studio-page/preview", environ_base=E)
    assert not (S.SITE_ROOT / "preview" / "photos").exists()
    page = c.get("/settings/studio-page?from=1", environ_base=E).get_data(as_text=True)
    assert '<option value="1"' not in page and "Not shown: the session is delivered only by sealed file" in page
    assert 'name="file"' not in page

