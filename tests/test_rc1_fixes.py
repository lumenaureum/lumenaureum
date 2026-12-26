import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client
from clockpin import freeze_clock

E = {"REMOTE_ADDR": "127.0.0.1"}

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    c.post("/setup/shoot", data={"preset_families": "1"}, environ_base=E)
    con = A.connect()
    con.execute("INSERT INTO households (id, name) VALUES (1, 'Okonkwo')")
    con.execute("INSERT INTO people (id, household_id, name, role, relation) VALUES (1, 1, 'Marcus Okonkwo', 'parent', 'father')")
    con.commit()
    con.close()
    return A, c

def rows(A, sql, args=()):
    con = A.connect()
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()

def notice(c):
    with c.session_transaction() as s_:
        return s_.get("notice") or ""

def test_n2_inquiry_a_child_by_age_is_a_minor_even_with_the_box_unticked(env):

    A, c = env
    c.post("/inquiry", data={"household_id": "1", "type": "family", "subject_name": "June Okonkwo", "subject_age": "4",
                             "subject_relation": "daughter", "minor_shown": "1"}, environ_base=E)
    june = rows(A, "SELECT is_minor, role FROM people WHERE name='June Okonkwo'")[0]
    assert tuple(june) == (1, "child")
    assert "June Okonkwo is 4, so is saved as a minor" in notice(c)
    with A.app.test_request_context():
        p_ = A.q("SELECT * FROM people WHERE name='June Okonkwo'", one=True)
        assert A.release_signer(p_) == "Parent or guardian: Marcus Okonkwo"

def test_n2_person_form_age_under_majority_with_box_unticked_is_a_minor(env):
    A, c = env
    c.post("/client/1/person", data={"name": "June Okonkwo", "relation": "daughter", "age": "4", "minor_shown": "1"},
           environ_base=E)
    assert tuple(rows(A, "SELECT is_minor FROM people WHERE name='June Okonkwo'")[0]) == (1,)
    assert "is 4, so is saved as a minor" in notice(c)
    pid = rows(A, "SELECT id FROM people WHERE name='June Okonkwo'")[0][0]
    c.post(f"/person/{pid}", data={"name": "June Okonkwo", "relation": "daughter", "age": "4", "minor_shown": "1"},
           environ_base=E)
    assert tuple(rows(A, "SELECT is_minor FROM people WHERE id=?", (pid,))[0]) == (1,)

def test_n2_an_adult_marked_minor_is_kept_and_said(env):
    A, c = env
    c.post("/client/1/person", data={"name": "Ada Okonkwo", "relation": "aunt", "age": "30", "minor_shown": "1",
                                     "is_minor": "1"}, environ_base=E)
    assert tuple(rows(A, "SELECT is_minor FROM people WHERE name='Ada Okonkwo'")[0]) == (1,)
    assert "is 30 and marked Minor" in notice(c)

def test_n2_an_approximate_age_near_majority_still_leaves_it_to_the_box(env):
    A, c = env
    c.post("/client/1/person", data={"name": "Kim Okonkwo", "relation": "son", "age": "17", "age_approx": "1",
                                     "minor_shown": "1"}, environ_base=E)
    assert tuple(rows(A, "SELECT is_minor FROM people WHERE name='Kim Okonkwo'")[0]) == (0,)

def test_n2_birth_date_override_is_said_out_loud(env):
    A, c = env
    c.post("/client/1/person", data={"name": "Ivy Okonkwo", "relation": "daughter", "birth_date": "2020-01-01",
                                     "minor_shown": "1"}, environ_base=E)
    pid = rows(A, "SELECT id FROM people WHERE name='Ivy Okonkwo'")[0][0]
    assert rows(A, "SELECT is_minor FROM people WHERE id=?", (pid,))[0][0] == 1
    c.get("/", environ_base=E)
    c.post(f"/person/{pid}", data={"name": "Ivy Okonkwo", "relation": "daughter", "birth_date": "2020-01-01",
                                   "minor_shown": "1"}, environ_base=E)
    assert "Minor is unticked: they sign for themselves" in notice(c)

def test_n2_import_says_when_minor_disagrees_with_the_birth_date(env):
    A, c = env
    import client_csv as CC
    from datetime import date
    recs = CC.records(["Client", "Name", "Relationship", "Birth date", "Minor"],
                      [["Ray", "Jo Ray", "daughter", "2015-04-09", "no"], ["Ray", "Sam Ray", "son", "1990-01-01", "yes"],
                       ["Ray", "Al Ray", "son", "2015-04-09", "yes"]],
                      ["client", "person", "relationship", "birth_date", "minor"], 18, date(2026, 12, 21))
    notes = {r_[1]["person"]: r_[2] for r_ in recs}
    assert any("imported as an adult" in n_ for n_ in notes["Jo Ray"])
    assert any("imported as a minor" in n_ for n_ in notes["Sam Ray"])
    assert notes["Al Ray"] == []

def test_n1_review_link_for_a_type_not_walked_lands_on_its_terms_with_approve(env):
    A, c = env
    c.post("/setup/shoot", data={"preset_families": "1", "preset_newborn": "1"}, environ_base=E)
    con = A.connect()
    con.execute("UPDATE settings SET value='{}' WHERE key='walk'")
    con.commit(); con.close()
    with A.app.test_request_context():
        url = A.review_url("terms", "newborn")
    r = c.get(url, environ_base=E, follow_redirects=True)
    page = r.get_data(as_text=True)
    assert r.request.path.startswith("/settings/type/newborn/walk/")
    assert "Approve this document" in page
    assert "#" not in url

N3_CODE = """
import sys, re; sys.path.insert(0, 'tests')
from helpers import signed_in_client
import app as A, photostore
from vault import backup as BK
c = signed_in_client(A)
secret = c.master_secret
ip = {'environ_base': {'REMOTE_ADDR': '127.0.0.1'}}
con = A.connect()
con.execute("INSERT INTO households (id, name) VALUES (1, 'Priya Adler')")
con.execute("INSERT INTO sessions (id, household_id, type, title, stage) VALUES (1, 1, 'family', 'Theo newborn session', 'shot')")
for i in range(3):
    fid = '%032x' % (i + 1)
    con.execute("INSERT INTO photo_files (id, session_id, kind, name, size, fkey, state) VALUES (?, 1, 'raw', ?, 10, 'k', 'done')",
                (fid, 'IMG_%d.NEF' % i))
    p = photostore.path_of(fid); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b'x' * 10)
con.commit(); con.close()
with A.app.test_request_context():
    A.scan_missing_photos()
    print('alerts before', any('not on this machine' in a['text'] for a in A.system_alerts()))
name = BK.sealed_backup(str(A.DB_PATH), None, kind='manual')[0]
import shutil; shutil.rmtree(photostore.ROOT)                    # a new machine: only the backup folder came over
c.post('/vault/restore', data={'go': 'check', 'source': name, 'secret': secret}, **ip)
rv = c.get('/vault/restore?step=review').get_data(as_text=True)
t = ' '.join(re.sub(r'<[^>]+>', ' ', rv).split())
print('review says', 'The photos are not in this backup. 3 uploaded photos are not on this machine.' in t)
print('review where', str(photostore.PHOTOS_ROOT) in t)
page = c.get('/alerts', **ip).get_data(as_text=True)
t = ' '.join(re.sub(r'<[^>]+>', ' ', page).split())
print('alerts after', 'The photos of Priya Adler, Theo newborn session (3 files) are not on this machine.' in t)
print('nothing to fix', 'Nothing to fix' in t)
"""

def test_n3_restore_review_and_alerts_say_the_photos_are_not_here(tmp_path):
    import json
    import subprocess
    data, vault = tmp_path / "data", tmp_path / "vault"
    data.mkdir()
    vault.mkdir()
    (vault / ".vault-root").touch()
    (data / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(vault)}}))
    env = dict(os.environ, CRM_DB=str(data / "crm.db"), CRM_STORAGE_CFG=str(data / "storage.json"),
               CRM_PHOTOS_ROOT=str(tmp_path / "photos"), CRM_GALLERY_ROOT=str(data / "galleries"), CRM_GALLERY_SYNC="0")
    r = subprocess.run([sys.executable, "-c", N3_CODE], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-4000:]
    out = r.stdout
    assert "alerts before False" in out
    assert "review says True" in out and "review where True" in out
    assert "alerts after True" in out and "nothing to fix False" in out

def test_n11_a_note_typed_on_new_contact_reads_your_note(env):
    A, c = env
    c.post("/contact/new", data={"contact_name": "Priya Adler", "email": "priya@example.com", "note": "Due Jan 2, wants wraps",
                                 "then": "inquiry", "same_ok": "1"}, environ_base=E)
    hid = rows(A, "SELECT id FROM households WHERE name='Priya Adler'")[0][0]
    lid = rows(A, "SELECT id FROM log WHERE household_id=?", (hid,))[0][0]
    form = c.get(f"/inquiry?hid={hid}&type=family&msg={lid}", environ_base=E).get_data(as_text=True)
    assert "Your note" in form and "Their message" not in form
    c.post("/inquiry", data={"household_id": str(hid), "type": "family", "msg": str(lid)}, environ_base=E)
    sid = rows(A, "SELECT MAX(id) FROM sessions")[0][0]
    page = c.get(f"/c/{hid}?s={sid}", environ_base=E).get_data(as_text=True)
    assert "Due Jan 2, wants wraps" in page
    assert "Your note" in page and "noted by you" not in page and "Their message" not in page

def test_n12_price_list_is_headed_with_the_business_name(env):
    A, c = env
    con = A.connect()
    for k, v in (("photographer_name", "Lena Whitcombe"), ("business_name", "Little Fern Photography")):
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (k, v))
    con.commit(); con.close()
    page = c.get("/fees/sheet", environ_base=E).get_data(as_text=True)
    assert "<h1>Little Fern Photography - price list</h1>" in page
    assert "Lena Whitcombe - price list" not in page

def test_n15_a_wrong_password_says_it_is_wrong_and_an_empty_one_asks(env):
    A, c = env
    with A.app.test_request_context(environ_base=E):
        assert A._owner_password({"current": "not my password"}, "Add a plugin") == \
            "That password isn't right. Nothing was changed."
        assert A._owner_password({"current": ""}, "Add a plugin") == "Your current password, please. Nothing was changed."

def test_n22_payment_details_end_as_a_sentence(env):
    A, c = env
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('pay_details', 'Venmo @littlefern-example')")
    con.commit(); con.close()
    with A.app.test_request_context():
        assert A.pay_details_sentence() == "Venmo @littlefern-example."
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('pay_details', 'Zelle to me (any time)')")
    con.commit(); con.close()
    with A.app.test_request_context():
        assert A.pay_details_sentence() == "Zelle to me (any time)."

def test_n21_setup_stepper_has_one_mark_per_step(tmp_path, monkeypatch):
    import re
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    c = signed_in_client(A, setup_done=False)
    page = c.get("/setup/business", environ_base=E).get_data(as_text=True)
    stepper = page[page.index('class="stepper"'):page.index("</ol>")]
    cap = re.search(r"Step (\d) of (\d)", page)
    assert cap and stepper.count("<li") == int(cap.group(2))
    assert re.search(r'class="dot">%s<' % cap.group(1), stepper)

U45_CODE = """
import sys, re, json; sys.path.insert(0, 'tests')
from helpers import signed_in_client
import app as A
from vault import backup as BK
c = signed_in_client(A)
secret = c.master_secret
ip = {'environ_base': {'REMOTE_ADDR': '127.0.0.1'}}
con = A.connect()
con.execute("CREATE TABLE IF NOT EXISTS studio_inquiries (sha256 TEXT PRIMARY KEY, session_id INTEGER, household_id INTEGER, received TEXT, outcome TEXT NOT NULL)")
now = con.execute("PRAGMA user_version").fetchone()[0]
con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('app_version', '1.9.0')")
con.commit()
con.execute("PRAGMA user_version = 13")                        # the copy holds 1.9.0's layout, as a real one does
con.close()
name = BK.sealed_backup(str(A.DB_PATH), None, kind='upgrade')[0]
con = A.connect()
con.execute(f"PRAGMA user_version = {now}")
con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('upgrade_from', ?)", (json.dumps({name: '1.9.0'}),))
for i in range(4):                                             # collected by the newer version, after the backup
    con.execute("INSERT INTO studio_inquiries (sha256, received, outcome) VALUES (?, '2026-12-21', 'waiting')", ('%064x' % i,))
con.commit(); con.close()
page = c.get('/vault/restore', **ip).get_data(as_text=True)
print('list says from', 'Before the update from 1.9.0' in ' '.join(re.sub(r'<[^>]+>', ' ', page).split()))
c.post('/vault/restore', data={'go': 'check', 'source': name, 'secret': secret}, **ip)
rv = c.get('/vault/restore?step=review', **ip).get_data(as_text=True)
t = ' '.join(re.sub(r'<[^>]+>', ' ', rv).split())
print('went back', 'To go back to 1.9.0, stop Lumen Aureum after the restore and start 1.9.0 on this data, before you sign in.' in t)
print('inquiries', '4 website inquiries came in after this backup and are not in it.' in t)
"""

def test_u4_u5_before_the_update_restore_says_to_switch_and_counts_inquiries(tmp_path):
    import json
    import subprocess
    data, vault = tmp_path / "data", tmp_path / "vault"
    data.mkdir()
    vault.mkdir()
    (vault / ".vault-root").touch()
    (data / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(vault)}}))
    env = dict(os.environ, CRM_DB=str(data / "crm.db"), CRM_STORAGE_CFG=str(data / "storage.json"),
               CRM_PHOTOS_ROOT=str(tmp_path / "photos"), CRM_GALLERY_ROOT=str(data / "galleries"), CRM_GALLERY_SYNC="0")
    r = subprocess.run([sys.executable, "-c", U45_CODE], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-4000:]
    assert "list says from True" in r.stdout
    assert "went back True" in r.stdout and "inquiries True" in r.stdout

def test_u8_a_code_just_used_is_said_as_the_sign_in_says_it(env):
    A, c = env
    import auth
    con = A.connect()
    secret = con.execute("SELECT totp_secret FROM users WHERE id=1").fetchone()[0]
    import time
    now = time.time()
    code, step = auth.totp(secret, now), int(now // 30)
    con.execute("UPDATE users SET totp_last=? WHERE id=1", (step,))
    con.commit(); con.close()
    with A.app.test_request_context(environ_base=E):
        from flask import session
        session["uid"] = 1
        assert A._owner_code({"code": code}, "Restore") == \
            "That code was just used. Wait for the next one on your phone. Nothing was changed."
        assert A._owner_code({"code": "000000"}, "Restore") == "That two-factor code didn't work. Nothing was changed."

def test_u9_errors_reaching_a_host_are_plain_words():
    import socket
    import errtext
    import setup
    e = socket.gaierror(-3, "Temporary failure in name resolution")
    assert errtext.reach(e) == "couldn't reach your web host"
    cfg = dict(type="local", path="/srv/www/g")
    msg = setup.plain_error(FileNotFoundError(2, "No such file or directory", "/srv/www/g"), cfg)
    assert "FileNotFoundError" not in msg and "Errno" not in msg and "/srv/www/g" in msg
    src = open(os.path.join(ROOT, "plugins", "studio_page.py")).read()
    assert 'f"the check stopped: {errtext.words(e' not in src

def test_u6_a_full_data_disk_says_so_with_a_title(env):
    import sqlite3
    A, c = env
    full = sqlite3.OperationalError("database or disk is full")
    with A.app.test_request_context(environ_base=E):
        try:
            raise A.UpgradeBlocked("database or disk is full") from full
        except A.UpgradeBlocked as e:
            body, code = A._upgrade_blocked(e)[:2]
        t = " ".join(re.sub(r"<[^>]+>", " ", body).split())
        assert "<title>The data disk is full" in body and code == 507
        assert "data folder" in t and "is full" in t and "Free at least" in t and "vault" not in t

        class Wrapped(Exception):
            original_exception = full
        body, code = A._server_error(Wrapped())[:2]
        assert "<title>The data disk is full" in body and "Something went wrong" not in body

def test_u7_newer_data_refusal_does_not_claim_the_file_was_untouched():
    src = open(os.path.join(ROOT, "templates", "schema_too_new.html")).read()
    assert "Nothing was changed" not in src and "Your clients and records were not changed." in src

def test_n16_offline_names_the_connection_not_a_typed_address(monkeypatch):
    import socket
    import calsend

    def gone(*a, **kw):
        raise socket.gaierror(-3, "Temporary failure in name resolution")
    monkeypatch.setattr(socket, "getaddrinfo", gone)
    with pytest.raises(calsend.SendError) as e:
        calsend.fetch("GET", "https://plugins.example.com/list.json", deadline=__import__("time").monotonic() + 5)
    assert "internet connection" in e.value.words and "check it," not in e.value.words

def test_q11_a_newborn_inquiry_does_not_tick_the_parent_as_photographed(env):
    A, c = env
    c.post("/setup/shoot", data={"preset_families": "1", "preset_newborn": "1"}, environ_base=E)
    p = c.get("/inquiry?hid=1&type=newborn", environ_base=E).get_data(as_text=True)
    assert re.search(r'name="subjects" value="1"\s*>', p)
    assert not re.search(r'name="subjects" value="1"\s*checked', p)
    fam = c.get("/inquiry?hid=1&type=family", environ_base=E).get_data(as_text=True)
    assert re.search(r'name="subjects" value="1"\s*checked', fam)

