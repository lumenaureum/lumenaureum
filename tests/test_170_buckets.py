import io
import json
import zipfile
from datetime import date, timedelta

import pytest

from helpers import fresh_modules, signed_in_client

pytestmark = pytest.mark.real_clock("the keeping-photos daily pass runs in a plugin that reads the real date; the test sets deliveries relative to that same clock (pinning it is on the clock clean-up after 1.7.0)")

E = {"REMOTE_ADDR": "127.0.0.1"}

@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "data/crm.db"), ("CRM_STORAGE_CFG", "data/storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    (tmp_path / "data").mkdir()
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    con = A.connect()
    hid = con.execute("INSERT INTO households (name) VALUES ('Lane')").lastrowid
    sid = con.execute("INSERT INTO sessions (household_id, type, stage) VALUES (?, 'family', 'shot')", (hid,)).lastrowid
    con.commit(); con.close()
    return A, c, sid, hid

def jpeg(color=(200, 10, 10), size=(40, 30)):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "JPEG")
    return b.getvalue()

def send(c, sid, name, data, kind, of=""):
    q_ = f"kind={kind}&size={len(data)}" + (f"&of={of}" if of else "")
    st = c.get(f"/session/{sid}/photos/status?{q_}", headers={"X-File-Name": name}, environ_base=E)
    j = st.get_json()
    if not j.get("ok"):
        return j
    at = j["received"]
    while at < len(data):
        r = c.post(f"/session/{sid}/photos/upload?{q_}&offset={at}", data=data[at:at + j["piece"]],
                   headers={"X-File-Name": name, "Content-Type": "application/octet-stream"}, environ_base=E)
        assert r.status_code == 200, r.get_data(as_text=True)
        out = r.get_json()
        at = out["received"]
    return {**out, "ok": True}

def rows(A, sql, args=()):
    con = A.connect()
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()

def page(c, url):
    r = c.get(url, environ_base=E)
    assert r.status_code == 200, url
    return r.get_data(as_text=True)

def fid(A, sid, name, kind):
    return rows(A, "SELECT id FROM photo_files WHERE session_id=? AND name=? AND kind=?", (sid, name, kind))[0][0]

def test_each_bucket_says_what_it_is_for_and_where_to_drop(env):
    A, c, sid, hid = env
    send(c, sid, "DSC_0001.NEF", b"R" * 5000, "raw")
    send(c, sid, "DSC_0817.jpg", jpeg(), "export")
    p = page(c, f"/c/{hid}?s={sid}")
    assert "<b>Originals</b>" in p and "<b>Selection</b>" in p
    assert "Every file from the shoot, used or not" in p and "Only ever added to" in p

    assert "These are what Lane receives" in p or ("The photos Lane sees" in p and "the gallery is built from these" in p)
    assert "Drop everything from the shoot here to keep it in Originals" in p
    assert "Drop the edited photos here for the client&#39;s gallery" in p or "Drop the edited photos here" in p
    assert "Download all originals" in p

def test_straight_to_delivery_the_selection_is_the_delivery(env):
    A, c, sid, hid = env
    con = A.connect()
    con.execute("UPDATE sessions SET type='realestate' WHERE id=?", (sid,))
    con.commit(); con.close()
    send(c, sid, "kitchen.jpg", jpeg(), "export")
    with A.app.test_request_context():
        A.db()
        assert A.selection_is_delivery(sid)
        assert "These are what Lane receives" in A.photo_summary(sid)["export"]["about"]

def test_a_newer_version_takes_the_photos_place_and_older_ones_stay_beneath(env):
    A, c, sid, hid = env
    first, second = jpeg((10, 10, 200)), jpeg((10, 200, 10))
    send(c, sid, "DSC_0817.jpg", first, "export")
    item = fid(A, sid, "DSC_0817.jpg", "export")
    assert send(c, sid, "DSC_0817a.jpg", second, "version", of=item)["done"]
    import photostore
    con = A.connect()
    try:
        sel = photostore.selection(con, sid)
    finally:
        con.close()
    assert len(sel) == 1 and sel[0]["current"]["name"] == "DSC_0817a.jpg" and len(sel[0]["versions"]) == 1
    p = page(c, f"/session/{sid}/photo/{item}")
    assert "DSC_0817a.jpg" in p and "the newest of 2 versions" in p and "Add a newer version" in p
    assert f'data-of="{item}"' in p
    hist = [r[0] for r in rows(A, "SELECT action FROM audit WHERE session_id=?", (sid,))]
    assert "Uploaded a newer version of DSC_0817.jpg: DSC_0817a.jpg (sealed)" in hist

    v_ = fid(A, sid, "DSC_0817a.jpg", "version")
    c.post(f"/photo/{v_}/delete", data={"back": f"/session/{sid}/photo/{item}"}, environ_base=E)
    con = A.connect()
    try:
        sel = photostore.selection(con, sid)
    finally:
        con.close()
    assert sel[0]["current"]["name"] == "DSC_0817.jpg" and not sel[0]["versions"]

def test_a_version_dropped_by_name_finds_its_photo_or_is_refused_in_words(env):
    A, c, sid, hid = env
    send(c, sid, "IMG_0042.jpg", jpeg(), "export")
    send(c, sid, "IMG_0004.jpg", jpeg(), "export")
    assert send(c, sid, "IMG_0042-Edit.jpg", jpeg((1, 2, 3)), "version")["done"]
    v_ = rows(A, "SELECT version_of FROM photo_files WHERE kind='version' AND name='IMG_0042-Edit.jpg'")[0][0]
    assert v_ == fid(A, sid, "IMG_0042.jpg", "export")
    j = send(c, sid, "Composite.jpg", jpeg(), "version")
    assert not j["ok"] and "matches no photo in the selection" in j["message"] and "Add a newer version" in j["message"]

    assert send(c, sid, "IMG_0004.jpg", jpeg((9, 9, 9)), "version")["done"]
    assert len(rows(A, "SELECT 1 FROM photo_files WHERE name='IMG_0004.jpg'")) == 2

def test_deleting_a_selection_photo_takes_its_versions_with_it(env):
    A, c, sid, hid = env
    send(c, sid, "a.jpg", jpeg(), "export")
    item = fid(A, sid, "a.jpg", "export")
    send(c, sid, "a-v2.jpg", jpeg((5, 5, 5)), "version", of=item)
    c.post(f"/photo/{item}/delete", environ_base=E)
    assert not rows(A, "SELECT 1 FROM photo_files WHERE session_id=?", (sid,))

def test_retouch_requested_and_retouched_are_marks_that_settle_the_retouch_step(env):
    A, c, sid, hid = env
    send(c, sid, "IMG_1.jpg", jpeg(), "export")
    send(c, sid, "IMG_2.jpg", jpeg(), "export")
    con = A.connect()
    con.execute("UPDATE sessions SET retouch_picks=? WHERE id=?", ("IMG_1.jpg: warmer", sid))
    con.commit(); con.close()
    s_ = rows(A, "SELECT id, retouch_picks FROM sessions WHERE id=?", (sid,))[0]
    with A.app.test_request_context():
        A.db()
        st = A.retouch_state(s_)
        assert (st["n"], st["n_in"], st["all_in"]) == (1, 0, False)
        assert A.retouch_refused(sid).startswith("0 of 1")
    one = fid(A, sid, "IMG_1.jpg", "export")
    p = page(c, f"/session/{sid}/photo/{one}")
    assert "Retouch requested by the client, in their picks" in p and "The client asked for it in their picks" in p
    j = send(c, sid, "IMG_1-retouched.jpg", jpeg((3, 3, 3)), "version")
    assert j["done"] and "IMG_1.jpg is marked retouched" in j["note"]
    with A.app.test_request_context():
        A.db()
        st = A.retouch_state(s_)
        assert st["all_in"] and st["n_fin"] == 1 and A.retouch_refused(sid) == ""

    two = fid(A, sid, "IMG_2.jpg", "export")
    c.post(f"/session/{sid}/photo/{two}/mark", data={"mark": "retouch", "set": "1"}, environ_base=E)
    with A.app.test_request_context():
        A.db()
        assert A.retouch_state(s_)["n"] == 2 and not A.retouch_state(s_)["all_in"]
    c.post(f"/session/{sid}/photo/{two}/mark", data={"mark": "retouched", "set": "1"}, environ_base=E)
    with A.app.test_request_context():
        A.db()
        assert A.retouch_state(s_)["all_in"]
    hist = [r[0] for r in rows(A, "SELECT action FROM audit WHERE session_id=?", (sid,))]
    assert "Asked for retouching on IMG_2.jpg" in hist and "Marked IMG_2.jpg retouched" in hist

    assert c.post(f"/session/{sid}/photo/{two}/mark", data={"mark": "client", "set": "1"}, environ_base=E).status_code == 400

def test_originals_is_only_added_to_marks_client_supplied_and_can_be_downloaded(env):
    A, c, sid, hid = env
    send(c, sid, "DSC_0001.NEF", b"N" * 3000, "raw")
    j = send(c, sid, "DSC_0001.NEF", b"M" * 2999, "raw")
    assert not j["ok"] and "already here" in j["message"] and "Reload this page" in j["message"]
    send(c, sid, "from-grandma.jpg", jpeg(), "raw")
    g_ = fid(A, sid, "from-grandma.jpg", "raw")
    c.post(f"/session/{sid}/photo/{g_}/mark", data={"mark": "client", "set": "1"}, environ_base=E)
    assert rows(A, "SELECT marks FROM photo_files WHERE id=?", (g_,))[0][0] == "client"
    assert "Client-supplied" in page(c, f"/c/{hid}?s={sid}")

    r = c.post(f"/session/{sid}/photo/{g_}/to-selection", environ_base=E)
    assert r.status_code == 302
    assert [r_[0] for r_ in rows(A, "SELECT kind FROM photo_files WHERE session_id=? AND name='from-grandma.jpg' ORDER BY kind", (sid,))] == ["export", "raw"]

    z = c.get(f"/session/{sid}/originals.zip", environ_base=E)
    assert z.status_code == 200 and z.headers["Content-Type"] == "application/zip"
    zf = zipfile.ZipFile(io.BytesIO(z.get_data()))
    assert sorted(zf.namelist()) == ["DSC_0001.NEF", "from-grandma.jpg"] and zf.read("DSC_0001.NEF") == b"N" * 3000
    assert any(r_[0].startswith("Downloaded all originals (2 files)") for r_ in rows(A, "SELECT action FROM audit"))

def test_two_keeping_numbers_print_in_the_agreement_and_live_in_settings(env):
    A, c, sid, hid = env
    import config as C
    assert C.originals_keep_days("family") == 365
    assert C.selection_keep_days("family") == C.raw_keep_days("family") == 90
    p = page(c, "/settings/keeping")
    assert 'name="orig_family"' in p and 'name="sel_family"' in p and "Originals: every file from the shoot" in p and "What Originals and Selection are for" not in p
    c.post("/settings/keeping", data={"orig_family": "730", "sel_family": "90"}, environ_base=E)
    assert (C.originals_keep_days("family"), C.selection_keep_days("family")) == (730, 90)
    with A.app.test_request_context():
        A.db()
        f_ = A.agreement_fields(A.agreement_ctx(sid))
        assert f_["HOW LONG"] == "two years" and f_["HOW LONG EDITED"] == "90 days"
        import wording
        text = A.agreement_view(sid)["custom"]
        assert "for two years after delivery" in text and "for 90 days" in text

        old = "I keep the unedited files and my copies of the edited photos for [HOW LONG] after delivery, then delete them."
        assert "[HOW LONG EDITED]" in wording.two_keeps_text(old)
        assert wording.two_keeps_text("My own words for [HOW LONG].") == "My own words for [HOW LONG]."

def test_a_type_form_with_the_one_old_number_sets_both(env):
    A, c, sid, hid = env
    with A.app.test_request_context():
        assert A._keep_days_from({"keep_raw_days": "120"}, "family") == dict(keep_raw_days=120, keep_originals_days=120,
                                                                              keep_selection_days=120)
        assert A._keep_days_from({"keep_originals_days": "730", "keep_selection_days": "60"}, "family")["keep_selection_days"] == 60

def _delivered(A, sid, days_ago):
    d_ = (date.today() - timedelta(days=days_ago)).isoformat()
    con = A.connect()
    con.execute("UPDATE sessions SET stage='delivered', sd_shipped=? WHERE id=?", (d_, sid))
    con.commit(); con.close()

def _on_notice(A, sid, key, days=8):
    con = A.connect()
    n = json.loads(con.execute("SELECT notice FROM retention WHERE session_id=?", (sid,)).fetchone()[0] or "{}")
    n[key][0] = (date.today() - timedelta(days=days)).isoformat()
    con.execute("UPDATE retention SET notice=? WHERE session_id=?", (json.dumps(n), sid))
    con.commit(); con.close()

def test_each_bucket_is_deleted_on_its_own_day_after_its_own_notice(env):
    A, c, sid, hid = env
    c.post("/settings/keeping", data={"orig_family": "730", "sel_family": "30"}, environ_base=E)
    send(c, sid, "DSC_1.NEF", b"R" * 2000, "raw")
    send(c, sid, "DSC_1.jpg", jpeg(), "export")
    _delivered(A, sid, 40)
    run = A.app.config["retention_pass"]
    with A.app.app_context():
        run()
    assert tuple(rows(A, "SELECT keep_days, sel_keep_days FROM retention WHERE session_id=?", (sid,))[0]) == (730, 30)
    assert len(rows(A, "SELECT 1 FROM photo_files WHERE session_id=?", (sid,))) == 2
    today_ = page(c, "/")
    assert "The selection is deleted at home" in today_ and "The originals are deleted for good" not in today_
    _on_notice(A, sid, "purge_sel")
    with A.app.app_context():
        run()
    assert [tuple(r_) for r_ in rows(A, "SELECT kind FROM photo_files WHERE session_id=?", (sid,))] == [("raw",)]
    r_ = tuple(rows(A, "SELECT purged_at, sel_purged_at, orig_purged_at FROM retention WHERE session_id=?", (sid,))[0])
    assert r_ == (None, date.today().isoformat(), None)
    assert any(a_[0].startswith("Selection deleted 30 days after delivery: 1 file")
               for a_ in rows(A, "SELECT action FROM audit WHERE session_id=?", (sid,)))
    p = page(c, f"/c/{hid}?s={sid}&show=storage")
    assert "Selection (what the client sees) deleted" in p and "Originals (every file from the shoot) deletes" in p

    assert send(c, sid, "DSC_2.NEF", b"S" * 100, "raw")["ok"]
    j = send(c, sid, "late.jpg", jpeg(), "export")
    assert not j["ok"] and "The selection was deleted" in j["message"]

    with A.app.app_context():
        due = A.app.config["retention_due"](sid)
    c.post(f"/session/{sid}/raw/keep", data={"bucket": "originals"}, environ_base=E)
    with A.app.app_context():
        assert A.app.config["retention_due"](sid) == due + timedelta(days=365)

def test_both_buckets_on_one_day_are_one_deletion(env):
    A, c, sid, hid = env
    send(c, sid, "DSC_1.NEF", b"R" * 2000, "raw")
    send(c, sid, "DSC_1.jpg", jpeg(), "export")
    c.post("/settings/keeping", data={"orig_family": "90", "sel_family": "90"}, environ_base=E)
    _delivered(A, sid, 200)
    run = A.app.config["retention_pass"]
    with A.app.app_context():
        run()
    _on_notice(A, sid, "purge")
    _on_notice(A, sid, "purge_sel")
    with A.app.app_context():
        run()
    assert not rows(A, "SELECT 1 FROM photo_files WHERE session_id=?", (sid,))
    assert rows(A, "SELECT purged_at FROM retention WHERE session_id=?", (sid,))[0][0] == date.today().isoformat()
    lines = [a_[0] for a_ in rows(A, "SELECT action FROM audit WHERE session_id=? AND action LIKE 'Deleted%'", (sid,))]
    assert lines == ["Deleted 90 days after delivery: 2 uploaded photos"]

def test_finals_become_newer_versions_and_retention_gets_both_numbers(env):

    A, c, sid, hid = env
    send(c, sid, "IMG_0042.jpg", jpeg(), "export")
    send(c, sid, "IMG_0007.jpg", jpeg(), "export")
    send(c, sid, "IMG_0042-Edit.jpg", jpeg((1, 1, 1)), "version", of=fid(A, sid, "IMG_0042.jpg", "export"))
    send(c, sid, "IMG_0007.jpg", jpeg((2, 2, 2)), "version", of=fid(A, sid, "IMG_0007.jpg", "export"))
    send(c, sid, "Collage.jpg", jpeg((3, 3, 3)), "export")
    con = A.connect()

    con.execute("UPDATE photo_files SET kind='final', version_of=NULL WHERE kind='version'")
    con.execute("UPDATE photo_files SET kind='final' WHERE name='Collage.jpg'")
    con.execute("UPDATE photo_files SET marks='', note=''")
    con.execute("ALTER TABLE retention RENAME TO retention_new")
    con.execute("""CREATE TABLE retention (session_id INTEGER PRIMARY KEY, raw_dir TEXT DEFAULT '', keep_until TEXT,
                   purged_at TEXT, early_note TEXT DEFAULT '', sealed_at TEXT, unsealed_dir TEXT DEFAULT '', unsealed_at TEXT,
                   notice TEXT DEFAULT '{}', keep_days INTEGER)""")
    con.execute("DROP TABLE retention_new")
    until = (date.today() + timedelta(days=12)).isoformat()
    con.execute("INSERT INTO retention (session_id, keep_until, keep_days, notice) VALUES (?,?,?,?)",
                (sid, until, 182, json.dumps({"purge": ["2026-01-01", until]})))
    con.commit()
    before = {r[0]: r[1:] for r in con.execute("SELECT id, fkey, size, ct_len FROM photo_files")}
    A._schema_11_buckets(con)
    A._schema_11_buckets(con)
    got = {r["name"] + "/" + r["kind"]: dict(of=r["version_of"], marks=r["marks"], note=r["note"])
           for r in con.execute("SELECT * FROM photo_files")}
    after = {r[0]: r[1:] for r in con.execute("SELECT id, fkey, size, ct_len FROM photo_files")}
    ret = con.execute("SELECT keep_days, sel_keep_days, keep_until, sel_keep_until, notice FROM retention").fetchone()
    con.close()
    assert after == before
    i42, i07 = fid(A, sid, "IMG_0042.jpg", "export"), fid(A, sid, "IMG_0007.jpg", "export")
    assert got["IMG_0042-Edit.jpg/version"]["of"] == i42 and got["IMG_0007.jpg/version"]["of"] == i07
    assert got["IMG_0042.jpg/export"]["marks"] == got["IMG_0007.jpg/export"]["marks"] == "retouched"
    assert got["Collage.jpg/export"]["marks"] == "retouched" and "matched no photo" in got["Collage.jpg/export"]["note"]
    assert not any(k_.endswith("/final") for k_ in got)
    assert tuple(ret[:4]) == (182, 182, until, until) and json.loads(ret[4])["purge_sel"] == ["2026-01-01", until]
    p = page(c, f"/session/{sid}/photo/{fid(A, sid, 'Collage.jpg', 'export')}")
    assert "matched no photo in the selection" in p

