import html
import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from journey_env import E, day, jpeg, join, make_studio, new_session, one, run, sql
from test_305_journeys import upload
from test_restore_check_edges import st

ROOT = Path(__file__).resolve().parent.parent

def words(page):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>|<style.*?</style>", " ", page, flags=re.S))))

@pytest.fixture
def studio(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    page = lambda sid, url=None: c.get(url or f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)
    return A, c, page

def part(page, id_):
    m = re.search(rf'<div[^>]*id="{id_}".*?</div>\s*</div>', page, re.S)
    return words(m.group(0)) if m else ""

def proofs(A, c):
    sid = new_session(A, "family", "shot", shoot_date=day(-3))
    upload(c, sid, "a.jpg", jpeg(), "export")
    c.post(f"/session/{sid}/gallery/build", data={"from": "uploads"}, environ_base=E)
    join("gallery", sid)
    return sid

def test_a_gallery_no_pick_can_come_back_from_says_so_before_it_is_sent(studio):
    A, c, page = studio
    sid = proofs(A, c)
    said = page(sid)
    assert "Your client can't send picks from this gallery yet: your web host can't collect them, and you have no business email." in words(said)
    assert "/settings?tab=profile" in said and "Add your email" in said
    sql(A, "UPDATE galleries SET upload_state='up', uploaded_at=? WHERE session_id=?", (day(0), sid))
    from plugins import gallery as G
    G.mark_online(one(A, "SELECT gallery_id FROM sessions WHERE id=?", (sid,))[0])
    said = words(page(sid))
    assert "can see 1 photo" in said and "can pick from" not in said and "none pasted yet" not in said

    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('business_email', 'studio@example.com')")
    A.apply_settings()
    assert "it was built before your web host or business email was set up" in words(page(sid))
    c.post(f"/session/{sid}/gallery/build", data={"from": "uploads"}, environ_base=E)
    join("gallery", sid), join("gal-up", sid)
    assert "can't send picks" not in words(page(sid))

def test_a_web_host_that_runs_the_script_is_enough(studio):
    A, c, page = studio
    from plugins import gallery as G
    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('gallery_host_caps', ?)",
        (json.dumps(dict(fp=G.host_fingerprint(), setup=dict(kind="ok"), now=dict(kind="ok"))),))
    assert "can't send picks" not in words(page(proofs(A, c)))

def test_the_photos_block_says_what_the_gallery_block_says_without_a_web_host(studio):
    A, c, page = studio
    from vault import web as VW
    cfg = VW.config()
    cfg.pop("gallery_host")
    VW.write_config(cfg)
    sql(A, "DELETE FROM settings WHERE key='gallery_base_url'")
    A.apply_settings()
    sid = new_session(A, "family", "shot", shoot_date=day(-3))
    with A.app.test_request_context():
        assert A.selection_is_delivery(sid) is False
    upload(c, sid, "a.jpg", jpeg(), "export")
    assert "no picking round for this session" not in words(page(sid))

def delivery(A):
    sid = new_session(A, "family", "delivered", shoot_date=day(-20), gallery_id="abcdefabcdefabcdefabcdef", gallery_built=day(-5))
    sql(A, """INSERT INTO galleries (session_id, key, ekey, built_at, n_files, upload_state, uploaded_at, cw_fixed, sealed_gen)
              VALUES (?, 'k', 'k', ?, 1, 'up', ?, 'none', 1)""", (sid, day(-5), day(-5)))
    return sid

def test_a_letter_with_no_address_says_it_prints_as_a_draft(studio):
    A, c, page = studio
    sid = delivery(A)
    letters = lambda: run(A, lambda: next(a for fn in A.hooks.step_actions
                                          if (a := fn("QR letter mailed", A.session_full(sid))) and a.get("deliver")))["deliver"]["letter"]
    assert "no_address" not in letters()
    sql(A, "UPDATE households SET address=' ' WHERE id=1")
    assert letters()["no_address"]["who"] == "Dana"
    with A.app.test_request_context():
        t = A.app.jinja_env.from_string('{% import "_ui_photos.html" as ph with context %}{{ ph.deliver_ways(a, "/") }}')
        a = dict(what="x", post="/x", fields={}, deliver=dict(sid=sid, step="letter_mailed", mail="", usual="letter", online=True, letter=letters_of(A, sid)))
        assert "No mailing address for Dana yet, so the letter prints as a draft. Add the address" in words(t.render(a=a))

def letters_of(A, sid):
    return next(a for fn in A.hooks.step_actions if (a := fn("QR letter mailed", A.session_full(sid))) and a.get("deliver"))["deliver"]["letter"]

def test_a_letter_marked_mailed_prints_again_and_its_step_reopens(studio):
    A, c, page = studio
    sid = delivery(A)
    assert "Print the QR letter again" not in page(sid)
    c.post(f"/session/{sid}/quick", data={"act": "mark", "field": "letter_mailed"}, environ_base=E)
    assert one(A, "SELECT letter_mailed FROM sessions WHERE id=?", (sid,))[0]
    assert one(A, "SELECT 1 FROM audit WHERE action='QR letter marked mailed today'")
    assert f'href="/letters/{sid}/qr-letter.pdf"' in page(sid) and "Print the QR letter again" in page(sid)
    steps = page(sid, f"/session/{sid}/steps")
    assert 'name="unmail" value="1"' in steps
    c.post(f"/session/{sid}/steps", data={"unmail": "1"}, environ_base=E)
    assert one(A, "SELECT letter_mailed, gallery_id FROM sessions WHERE id=?", (sid,))[0] is None
    assert one(A, "SELECT upload_state FROM galleries WHERE session_id=?", (sid,))[0] == "up"
    assert 'name="unmail"' not in page(sid, f"/session/{sid}/steps")
    assert one(A, "SELECT 1 FROM audit WHERE action='Mail the QR letter is open again: it was marked mailed'")

def test_nothing_typed_on_the_sign_in_pages_is_kept_for_a_reload(studio):
    A, c, page = studio
    t = A.app.test_client().get("/login", environ_base=E).get_data(as_text=True)
    assert re.search(r'<main class="auth" data-no-keep>.*<form method="post"', t, re.S)

def test_the_restore_pages_say_times_as_the_rest_of_the_app_does(st, monkeypatch):
    import os
    import time
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('timezone', 'America/New_York')")
    name = st.BK.sealed_backup(str(st.A.DB_PATH), None, kind="manual")[0]
    at = datetime.fromisoformat("2026-06-17T21:22:00+00:00").timestamp()
    os.utime(st.vault / name, (at, at))
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    listed = next(b for b in st.R.folder_backups(str(st.vault)) if b["name"] == name)
    assert (listed["created"], listed["zone"]) == ("2026-06-17T21:22:00", "UTC")
    p = st.check("folder:" + name, fresh=True, connect=None, folder=str(st.vault))
    assert p["label"] == f"the backup of Wed Jun 17 at 5:22 pm (in {st.vault})"

def test_the_last_change_is_the_last_line_not_the_latest_looking_one(st):
    st.sql("INSERT INTO audit (at, action, who) VALUES ('2026-06-17 17:20:00', 'Setup finished, in UTC', 'Owner')")
    st.sql("INSERT INTO audit (at, action, who) VALUES ('2026-06-17 12:38:00', 'A change, in the studio''s time', 'Owner')")
    con = st.A.connect()
    assert st.R.summary(con)["last_change"] == "2026-06-17 12:38"
    con.close()

def test_the_docs_name_what_the_app_has():
    doc = (ROOT / "docs" / "where-it-runs.md").read_text()
    assert '"A web server at\n   home" for galleries' in doc and '"A folder a web server' not in doc
    assert "Type your current password and a two-factor code" in (ROOT / "docs" / "operations.md").read_text()
    readme = " ".join((ROOT / "README.md").read_text().split())
    assert "never sit on a website" not in readme and "exposes no client records" not in readme
    assert "With a collect link, the file waits on your web host until the client collects it, and the host has no way to open the file." in readme

def test_the_refusal_names_the_address_and_reads_on_a_phone(studio, monkeypatch):
    A, c, page = studio
    import netsec
    monkeypatch.setattr(netsec, "refused_as_gateway", lambda ip: True)
    r = c.get("/", environ_base={"REMOTE_ADDR": "192.168.160.1"})
    t = r.get_data(as_text=True)
    assert r.status_code == 403 and "The address is 192.168.160.1, Docker's own." in t and "#reaching-the-app" in t
    assert "<title>" in t and 'name="viewport"' in t

def test_about_has_a_heading(studio):
    A, c, page = studio
    assert "<h1" in page(0, "/about")

