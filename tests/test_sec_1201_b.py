import json
import os

import pytest

from test_studio_page import E, env, setting, switch_on
from test_studio_site_release import php_site, upload
from test_studio_inquiries import GOOD, put_inquiry
from test_w15_today import _item, _review, _today, q as _q

def q(A, sql, args=()):
    return [tuple(r_) for r_ in _q(A, sql, args)]

def ex(A, sql, args=()):
    con = A.connect()
    try:
        cur = con.execute(sql, args)
        con.commit()
        return cur.lastrowid
    finally:
        con.close()

def _client(A, hid, name, person, email, phone=""):
    ex(A, "INSERT INTO households (id, name) VALUES (?, ?)", (hid, name))
    ex(A, "INSERT INTO people (household_id, name, role, email, phone) VALUES (?, ?, 'parent', ?, ?)", (hid, person, email, phone))

def _file(c, rid, client, **extra):
    data = {"do": "add_existing", "id": rid, "client": client, "type": "family", "back": "/", "contact_asked": "1"}
    data.update(extra)
    return c.post("/settings/studio-page/inquiries/review", data=data, environ_base=E)

def _everywhere(A, needles):

    hits = []
    con = A.connect()
    try:
        for (t_,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            cols = [r_[1] for r_ in con.execute(f'PRAGMA table_info("{t_}")')]
            for row in con.execute(f'SELECT * FROM "{t_}"').fetchall():
                for col, v in zip(cols, row):
                    if isinstance(v, bytes):
                        v = v.decode("utf-8", "replace")
                    if isinstance(v, str) and any(n_.lower() in v.lower() for n_ in needles):
                        hits.append((t_, col, v[:120]))
    finally:
        con.close()
    return hits

SECRETS = ("Riley Carter", "riley@example.org", "555-0142", "Morgan Grant", "grant@example.org", "Waived for Morgan")

def _grant_with_inquiry(A, c, S, web):
    _client(A, 51, "Grant Family", "Morgan Grant", "grant@example.org")
    ids = _review(A, c, S, web, dict(name="Riley Carter", email="riley@example.org", phone="555-0142",
                                     message="Could we book an autumn shoot?"))
    assert _file(c, ids["Riley Carter"], "Grant Family #51", add_contact="1").status_code == 302
    sid = q(A, "SELECT id FROM sessions WHERE household_id=51")[0][0]
    assert json.loads(q(A, "SELECT sender FROM studio_inquiries WHERE session_id=?", (sid,))[0][0])["name"] == "Riley Carter"

    ex(A, "INSERT INTO expenses (session_id, date, label, amount, note) VALUES (?, '2026-06-01', 'Prints', 20, 'Morgan Grant asked')",
       (sid,))
    ex(A, "INSERT INTO write_offs (session_id, amount, at, why, note) VALUES (?, 15, '2026-06-02', 'waived', 'Waived for Morgan')",
       (sid,))
    return sid

def test_a_deleted_client_leaves_no_name_email_phone_or_note_anywhere(env):
    A, c, S, tmp, web = env
    sid = _grant_with_inquiry(A, c, S, web)
    sha = q(A, "SELECT sha256 FROM studio_inquiries WHERE session_id=?", (sid,))[0][0]
    c.post("/client/51/delete", data={"confirm": "PURGE"}, environ_base=E)
    assert not q(A, "SELECT 1 FROM households WHERE id=51")
    assert _everywhere(A, SECRETS) == []

    assert q(A, "SELECT outcome FROM studio_inquiries WHERE sha256=?", (sha,)) == [("added",)]
    assert q(A, "SELECT amount, note FROM write_offs") == [(15, "")]
    assert q(A, "SELECT amount, note FROM expenses WHERE session_id IS NULL") == [(20, "")]

def test_a_deleted_session_forgets_who_sent_its_inquiry(env, monkeypatch):
    A, c, S, tmp, web = env
    from datetime import date
    sid = _grant_with_inquiry(A, c, S, web)
    ex(A, "DELETE FROM write_offs WHERE session_id=?", (sid,))
    monkeypatch.setattr(A, "today", lambda: date(2026, 12, 1))
    c.post(f"/session/{sid}/delete", environ_base=E)
    assert not q(A, "SELECT 1 FROM sessions WHERE id=?", (sid,))
    assert q(A, "SELECT note FROM expenses WHERE session_id IS NULL") == [("",)]
    monkeypatch.setattr(A, "today", lambda: date(2026, 12, 8))
    with A.app.app_context():
        assert A.destroy_recently_deleted() == 1
    assert q(A, "SELECT sender, contact_id, log_id FROM studio_inquiries WHERE session_id=?", (sid,)) == [(None, None, None)]

def test_leftover_inquiry_senders_of_deleted_clients_are_cleared_at_sign_in(env):
    A, c, S, tmp, web = env
    _grant_with_inquiry(A, c, S, web)
    ex(A, "INSERT INTO studio_inquiries (sha256, session_id, household_id, received, outcome, sender, contact_id, log_id) "
          "VALUES ('old', 9001, 9001, '2026-01-01', 'added', ?, 4, 5)", (json.dumps(dict(name="Gone Person")),))
    for fn in A.UNLOCK_HOOKS:
        if getattr(fn, "__name__", "") == "_review_cols":
            fn()
    assert q(A, "SELECT sender, contact_id, log_id FROM studio_inquiries WHERE sha256='old'") == [(None, None, None)]
    assert q(A, "SELECT COUNT(*) FROM studio_inquiries WHERE sender IS NOT NULL")[0][0] == 1

def test_a_deleted_organizer_takes_the_line_that_added_them(env):
    A, c, S, tmp, web = env
    c.post("/events", data={"name": "Picture day", "date": "2027-10-02"}, environ_base=E)
    eid = q(A, "SELECT id FROM events")[0][0]
    c.post(f"/event/{eid}/billing", data={"billing": "organizer"}, environ_base=E)
    c.post(f"/event/{eid}/billing", data={"org_name": "Robin Hale", "org_email": "robin@example.org"}, environ_base=E)
    hid = q(A, "SELECT id FROM households WHERE name='Robin Hale'")[0][0]
    assert q(A, "SELECT household_id FROM audit WHERE action LIKE 'Added Robin Hale as the organizer%'") == [(hid,)]
    for sid_, in q(A, "SELECT id FROM sessions WHERE household_id=?", (hid,)):
        ex(A, "UPDATE sessions SET payer_event=NULL WHERE id=?", (sid_,))
    c.post(f"/client/{hid}/delete", data={"confirm": "DELETE"}, environ_base=E)
    assert not q(A, "SELECT 1 FROM households WHERE id=?", (hid,))
    assert not q(A, "SELECT 1 FROM audit WHERE action LIKE '%Robin Hale%' OR note LIKE '%Robin Hale%'")

def test_a_phone_only_match_says_so_and_names_the_details_a_filing_adds(env):
    A, c, S, tmp, web = env
    _client(A, 61, "Carter Family", "Sam Carter", "sam@example.org", "555-0199")
    ids = _review(A, c, S, web, dict(name="Not Sam", email="forged@example.org", phone="555-0199"))
    item = _item(_today(c), ids["Not Sam"])
    assert "Add to Carter Family</button>" in item
    assert 'name="add_contact" value="1" checked' in item
    assert "Only the phone number matches" in item
    assert "as a contact (email forged@example.org, phone 555-0199)" in item

    c.post("/settings/studio-page/inquiries/review", data={"id": ids["Not Sam"], "add_to": "61", "contact_asked": "1"},
           environ_base=E)
    assert q(A, "SELECT COUNT(*) FROM sessions WHERE household_id=61")[0][0] == 1
    assert q(A, "SELECT name FROM people WHERE household_id=61") == [("Sam Carter",)]

def test_today_shows_a_bounded_part_of_a_flood_and_a_check_stops_collecting(env, monkeypatch):
    A, c, S, tmp, web = env
    _review(A, c, S, web, *[dict(name=f"Visitor {n}", email=f"v{n}@example.org") for n in range(5)])
    rv_ = A.app.config["inquiry_review"]
    with A.app.test_request_context():
        assert len(rv_["rows"](3)) == 3 and len(rv_["rows"]()) == 5

    monkeypatch.setitem(rv_, "show", 3)
    page = _today(c)
    assert page.count('<li class="ui-mail') == 3 and "5 website inquiries to review" in page and "The oldest 3 show here" in page

    monkeypatch.setitem(A.app.config["studio_page_collect"].__globals__, "INQ_WAITING_MAX", 5)
    pub = S.inquiry_public(setting(A, "studio_key_p384"))
    put_inquiry(web, S.seal_inquiry(pub, dict(GOOD, name="Late Visitor")))
    before = sorted(p_.name for p_ in (web / "inquiries").glob("*.las"))
    assert before
    res = A.app.config["studio_page_collect"]()
    assert res["added"] == 0 and sorted(p_.name for p_ in (web / "inquiries").glob("*.las")) == before
    assert "collected once fewer than 5 wait" in setting(A, "site_inq_note")

def test_the_studio_page_never_targets_the_data_folder(env):
    A, c, S, tmp, web = env
    data = os.path.dirname(os.environ["CRM_DB"])
    with pytest.raises(S.SiteProblem):
        S.site_target({"type": "local", "path": os.path.join(data, "g")}, "https://www.example.com/g/")
    above = os.path.dirname(data)
    with pytest.raises(S.SiteProblem):
        S.site_target({"type": "local", "path": os.path.join(above, "g")}, "https://www.example.com/g/")
    with pytest.raises(S.SiteProblem):
        S.open_host({"type": "local", "path": os.path.join(data, "g")}, {"type": "local", "path": data})
    cfg, _url, _f = S.site_target({"type": "local", "path": str(web / "g")}, "https://www.example.com/g/")
    assert cfg["path"] == str(web)

def test_the_14_upgrade_changes_only_the_script_tag_of_the_uploaded_contact_page(env):
    A, c, S, tmp, web = env
    switch_on(c)
    upload(c, S)
    contact = web / "contact" / "index.html"
    assert "assets/inquiry.js?v=" in contact.read_text()
    old = contact.read_text().replace("assets/inquiry.js?v=", "assets/inquiry.js?v=0000")
    contact.write_text(old)
    import hashlib
    fp = q(A, "SELECT host_fp FROM studio_files WHERE name='contact/index.html'")[0][0]
    ex(A, "UPDATE studio_files SET sha256=? WHERE name='contact/index.html' AND host_fp=?",
       (hashlib.sha256(old.encode()).hexdigest(), fp))
    ex(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('business_email', 'edited-not-uploaded@example.com')")
    up = A.app.config["studio_page_upgrade"]
    with A.app.app_context():
        host = up["hosts"]()[0]
        up["put_form"](host)
    now = contact.read_text()
    assert "edited-not-uploaded" not in now
    js_v = hashlib.sha256((S.ASSETS / "inquiry.js").read_bytes()).hexdigest()[:8]
    assert now == old.replace(next(p_ for p_ in old.split('"') if "assets/inquiry.js?v=" in p_).split("assets/")[1],
                              "inquiry.js?v=" + js_v)

    contact.write_text(old + "<!-- theirs -->")
    with A.app.app_context():
        up["put_form"](up["hosts"]()[0])
    assert contact.read_text() == old + "<!-- theirs -->"

def test_raw_error_text_is_scrubbed(env):
    A, c, S, tmp, web = env
    import errtext
    e = RuntimeError("failed https://user:pw@host.example/x?X-Amz-Signature=abc")
    assert "pw" not in errtext.named(e) and "abc" not in errtext.named(e)
    src = (S.Path(S.__file__)).read_text()
    assert 'f"The preview couldn\'t be built: {e}"' not in src and 'f"the check stopped: {e}"' not in src
    import vault.backup as VB
    assert 'f"{type(e).__name__}: {e}"' not in S.Path(VB.__file__).read_text()

def test_inquiry_php_refuses_a_post_from_another_sites_page(tmp_path):

    import base64
    import shutil
    import socket
    import subprocess
    import time
    import urllib.error
    import urllib.request
    from helpers_tools import need_tool
    from test_studio_site_release import FIXED_KEY, WORK, _free_port
    from plugins import studio_page as S
    need_tool("php")
    site = tmp_path / "site"
    (site / "inquiries").mkdir(parents=True)
    (site / "inquiry.php").write_text(S.inquiry_php_source("cd" * 16, WORK, S.kid_hex(FIXED_KEY[1])))
    shutil.copyfile(S.Path(S.__file__).parent / "sealed_assets" / "sealed.php", site / "sealed.php")
    port = _free_port()
    srv = subprocess.Popen(["php", "-S", f"127.0.0.1:{port}", "-t", str(site)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)

        def post(origin, n):
            blob = S.seal_inquiry(FIXED_KEY[1], dict(GOOD, name=f"Visitor {n}"))
            body = b"w=" + S.solve_work(blob, WORK).encode() + b"&d=" + base64.urlsafe_b64encode(blob).rstrip(b"=")
            h = {"Content-Type": "application/x-www-form-urlencoded"}
            if origin is not None:
                h["Origin"] = origin
            try:
                return urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/inquiry.php", data=body,
                                                                     headers=h, method="POST"), timeout=10).status
            except urllib.error.HTTPError as e:
                return e.code
        assert post("https://evil.example", 1) == 403
        assert post("null", 2) == 403
        assert not list((site / "inquiries").glob("*.las"))
        assert post(f"http://127.0.0.1:{port}", 3) == 204
        assert post(None, 4) == 204
        assert len(list((site / "inquiries").glob("*.las"))) == 2
    finally:
        srv.terminate()
        srv.wait(timeout=10)

