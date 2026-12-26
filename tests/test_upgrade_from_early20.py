import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest

import test_upgrade_from_190 as U
from helpers import as_printed
from test_upgrade_from_190 import E, _sign_in, _sql

EARLY = Path(__file__).resolve().parent / "fixtures" / "db-2.0-early"
ROOT = EARLY.parent.parent.parent
IDS = json.loads((EARLY / "early.json").read_text())
KEPT = "('sids_before_20', 'site_show_address', 'words_kept', 'vendor_out_before_20', 'associate_text', 'waiver_text', 'consent_text')"

@pytest.fixture
def early(tmp_path, monkeypatch):
    monkeypatch.setattr(U, "FIXTURE", EARLY)
    monkeypatch.setattr(U, "DAY", date(2026, 12, 12))
    return U._open_studio(tmp_path, monkeypatch)

def _unlock_only(A):

    import datakey
    datakey.set_unlocked(datakey.unwrap_password(U.PASSWORD))

def _do(A, q, args=()):
    con = A.connect()
    con.execute(q, args)
    con.commit()
    con.close()

def _setting(A, key):
    r = _sql(A, "SELECT value FROM settings WHERE key=?", (key,))
    return r[0][0] if r else None

def _kept(A):
    return sorted(tuple(r) for r in _sql(A, f"SELECT key, value FROM settings WHERE key IN {KEPT}"))

def _printed(A, c, monkeypatch, urls):
    got, out = [], {}
    real = A.html_pdf
    monkeypatch.setattr(A, "html_pdf", lambda html, name: (got.append(html), real(html, name))[1])
    for url in urls:
        got.clear()
        assert c.get(url, environ_base=E).status_code == 200, url
        out[url] = got[0]
    monkeypatch.setattr(A, "html_pdf", real)
    return out

def test_the_fixture_is_as_the_early_build_left_it(early):
    A, c = early
    _unlock_only(A)
    assert _sql(A, "PRAGMA user_version")[0][0] == 14
    assert _setting(A, "sids_before_20") is None and _setting(A, "site_show_address") is None
    assert not re.search("AUTOINCREMENT", _sql(A, "SELECT sql FROM sqlite_master WHERE name='documents'")[0][0])
    assert not _sql(A, "SELECT 1 FROM sqlite_master WHERE name IN ('signed_copies', 'paper_copies', 'plugin_uses', 'plugin_terms')")

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_every_document_prints_as_the_early_build_printed_it_and_what_is_out_stays_out(early, monkeypatch):
    A, c = early
    _sign_in(A, c, time.time() + 30)
    assert _sql(A, "PRAGMA user_version")[0][0] == A.SCHEMA_VERSION == 15
    want = json.loads((EARLY / "documents-early.json").read_text())
    ids = [IDS[k] for k in ("license", "vendor", "associate", "consent", "waiver", "addendum")]
    was = _sql(A, "SELECT id, status, sent, studio_name, studio_signed, sent_print, studio_print FROM documents ORDER BY id")
    got = _printed(A, c, monkeypatch, want)
    for url in want:
        assert as_printed(got[url]) == as_printed(want[url]), url

    with A.app.test_request_context():
        for did in ids:
            A.DOCUMENTS_API.printable(did)
            assert A.sdoc_settle(did) == [], did
    assert _sql(A, "SELECT id, status, sent, studio_name, studio_signed, sent_print, studio_print FROM documents ORDER BY id") == was

    for did in ids:
        c.post(f"/documents/{did}/signed", environ_base=E)
    assert {r[0] for r in _sql(A, f"SELECT status FROM documents WHERE id IN ({','.join(map(str, ids))})")} == {"signed"}

OUT = ("license", "vendor", "associate", "consent", "waiver", "addendum")

def _marks(A):
    return {r["id"]: dict(r) for r in _sql(A, "SELECT id, status, sent, studio_name, studio_signed, sent_print, studio_print FROM documents")}

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_the_update_keeps_every_signature_and_sent_and_one_changed_word_takes_them_off(early, monkeypatch):

    A, c = early
    _unlock_only(A)
    was = _marks(A)
    held = [i for i in (IDS[k] for k in OUT) if was[i]["studio_print"] or was[i]["sent_print"]]
    assert len(held) == len(OUT) and all(":" not in v["sent_print"] + v["studio_print"] for v in was.values())
    _sign_in(A, c, time.time() + 30)
    now = _marks(A)
    facts = ("status", "sent", "studio_name", "studio_signed")
    for i in held:
        assert {k: now[i][k] for k in facts} == {k: was[i][k] for k in facts}, i
        for k in ("sent_print", "studio_print"):
            assert now[i][k].startswith("says1:") if was[i][k] else not now[i][k], (i, k)
    with A.app.test_request_context():
        assert [A.sdoc_settle(i) for i in held] == [[]] * len(held)

        real = A.sdoc_render

        def rewritten(*a, **k):
            html = re.sub(r"/\*.*?\*/", "", real(*a, **k), flags=re.S).replace("<style>", "<style>/* later */ body { color: navy }\n\n", 1)
            return html.replace("<table", '<table data-new="1"').replace("</div>", "</div>\n\n") + "\n"
        monkeypatch.setattr(A, "sdoc_render", rewritten)
        assert [A.sdoc_settle(i) for i in held] == [[]] * len(held)

        monkeypatch.setattr(A, "sdoc_render", lambda *a, **k: rewritten(*a, **k).replace("</body>", "<p>Truly.</p></body>"))
        assert all(A.sdoc_settle(i) for i in held)
        A.db().commit()
    after = _marks(A)
    assert not any(after[i]["sent"] or after[i]["studio_signed"] for i in held)

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_a_value_kept_another_way_claims_no_change(early):

    A, c = early
    _sign_in(A, c, time.time() + 30)
    for other in ("says9:" + "0" * 64, "0" * 64):
        _do(A, "UPDATE documents SET studio_print=CASE WHEN studio_print!='' THEN ? ELSE '' END, sent_print=CASE WHEN sent_print!='' THEN ? "
               "ELSE '' END", (other, other))
        with A.app.test_request_context():
            assert [A.sdoc_settle(IDS[k]) for k in OUT] == [[]] * len(OUT)

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_a_typed_capital_shows_on_what_is_typed_from_now_on(early, monkeypatch):

    A, c = early
    _sign_in(A, c, time.time() + 30)
    out, draft = (f"/documents/{IDS[k]}/document.pdf" for k in ("associate", "associate_draft"))
    old, new = "You photograph spring weddings, 2027 for the studio", "You photograph Spring weddings, 2027 for the studio"
    got = _printed(A, c, monkeypatch, [out, draft])
    assert old in got[out] and old in got[draft]
    c.post(f"/documents/{IDS['associate']}/studio-unsign", environ_base=E)
    c.post(f"/documents/{IDS['associate']}/studio-sign", data=dict(studio_name="Avery Lane"), environ_base=E)
    c.post(f"/documents/{IDS['associate']}/sent", environ_base=E)
    assert old in _printed(A, c, monkeypatch, [out])[out]
    with A.app.test_request_context():
        assert A.sdoc_settle(IDS["associate"]) == []
    f = json.loads(_sql(A, "SELECT fields FROM documents WHERE id=?", (IDS["associate_draft"],))[0][0])
    _do(A, "INSERT INTO documents (id, kind, status, signer, fields) VALUES (900, 'associate', 'needed', 'Jo Vance', ?)", (json.dumps(f),))
    f["work"] = "Autumn weddings, 2027"
    _do(A, "UPDATE documents SET fields=? WHERE id=?", (json.dumps(f), IDS["associate_draft"]))
    assert "You photograph Autumn weddings, 2027 for" in _printed(A, c, monkeypatch, [draft])[draft]
    assert new in _printed(A, c, monkeypatch, ["/documents/900/document.pdf"])["/documents/900/document.pdf"]

LINKS = """CREATE TABLE esign_links (id INTEGER PRIMARY KEY, session_id INTEGER, link_id TEXT, doc_id INTEGER, state TEXT)"""

def _shared_not_marked(A, risks=True):

    if risks:
        f = json.loads(_sql(A, "SELECT fields FROM documents WHERE id=?", (IDS["waiver"],))[0][0] or "{}")
        _do(A, "UPDATE documents SET fields=? WHERE id=?", (json.dumps({**f, "other_risks": "River stones are slick\nThe pier"}), IDS["waiver"]))
    _do(A, LINKS)
    _do(A, """INSERT INTO esign_links (session_id, link_id, doc_id, state) SELECT CASE WHEN kind='agreement' THEN session_id END, 'l' || id,
               CASE WHEN kind!='agreement' THEN id END, 'open' FROM documents WHERE status!='signed'""")
    _do(A, "UPDATE documents SET sent=NULL, sent_print='', status='needed' WHERE status!='signed' AND kind!='addendum'")

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_what_has_a_signing_link_but_was_never_marked_sent_prints_to_the_letter_as_it_did(early, monkeypatch):

    A, c = early
    _unlock_only(A)
    _shared_not_marked(A)
    _sign_in(A, c, time.time() + 30)
    want = json.loads((EARLY / "documents-early.json").read_text())
    waiver = f"/documents/{IDS['waiver']}/document.pdf"
    draft = f"/documents/{IDS['associate_draft']}/document.pdf"
    got = _printed(A, c, monkeypatch, {**want, draft: ""})
    for url in want:
        if url != waiver:
            assert as_printed(got[url]) == as_printed(want[url]), url
    assert "river stones are slick" in got[waiver] and "the pier" in got[waiver]

    f = json.loads(_sql(A, "SELECT fields FROM documents WHERE id=?", (IDS["waiver"],))[0][0])
    with A.app.test_request_context():
        assert f["other_risks"].splitlines()[0] == "River stones are slick"
        A.x("UPDATE documents SET fields=? WHERE id=?", (json.dumps({**f, "other_risks": f["other_risks"] + "\nDogs off the lead"}), IDS["waiver"]))
        A.g.db.commit()
    now = _printed(A, c, monkeypatch, [waiver])[waiver]
    assert "river stones are slick" in now and "Dogs off the lead" in now

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_the_moved_to_do_dates_are_said_in_history_once(early):
    A, c = early
    _unlock_only(A)
    was = dict(_sql(A, "SELECT id, due FROM tasks WHERE own=0 AND title='Send retouched photos' AND done IS NULL"))
    _sign_in(A, c, time.time() + 30)
    now = dict(_sql(A, "SELECT id, due FROM tasks WHERE own=0 AND title='Send retouched photos' AND done IS NULL"))
    n = sum(1 for i in was if i in now and now[i] != was[i])
    said = [r[0] for r in _sql(A, "SELECT action FROM audit WHERE action LIKE '%moved with this update%'")]
    assert n > 1 and len(said) == 1 and f"so {n} to-do dates moved with this update" in said[0]
    A._unlock_work()
    assert len(_sql(A, "SELECT 1 FROM audit WHERE action LIKE '%moved with this update%'")) == 1

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_an_agreement_shared_but_never_marked_sent_is_marked_signed_when_the_client_signs(early, monkeypatch):
    A, c = early
    _sign_in(A, c, time.time() + 30)
    sid = IDS["draft_session"]
    want = json.loads((EARLY / "documents-early.json").read_text())[f"/session/{sid}/agreement.pdf"]
    assert as_printed(_printed(A, c, monkeypatch, [f"/session/{sid}/agreement.pdf"])[f"/session/{sid}/agreement.pdf"]) == as_printed(want)
    with A.app.test_request_context():
        assert not A.agreement_out(sid) and A._words_said(sid) == 1

        assert A._words_said(IDS["made_session"]) == 1

        assert A._words_said(IDS["made_session"] + 1) == 4

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_what_was_not_out_follows_the_rules_of_today(early):
    A, c = early
    _sign_in(A, c, time.time() + 30)
    import wording
    with A.app.test_request_context():
        assert "Ask the client first" in A.sdoc_waiting(A.sdoc(IDS["vendor_draft"]))
        assert not A.sdoc_waiting(A.sdoc(IDS["vendor"]))
        assert A.kept_words("associate", IDS["associate"]) == wording.SAMPLES_EARLY_2_0["associate"]
        assert not A.kept_words("associate", IDS["associate_draft"])
        assert not A.sdoc_view(IDS["associate"])["reviewed"]
        assert A.sdoc_view(IDS["consent"])["reviewed"]

    c.post(f"/documents/{IDS['vendor']}/studio-unsign", environ_base=E)
    with A.app.test_request_context():
        assert "Ask the client first" in A.sdoc_waiting(A.sdoc(IDS["vendor"]))

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_the_backup_comes_first_and_today_says_so(early, monkeypatch):

    A, c = early
    from vault import backup as B, keys as K
    _unlock_only(A)
    con = A.connect()
    K.set_master_pub(con, K.generate_master()[1])
    con.close()
    import datakey
    datakey.lock()
    taken = []
    monkeypatch.setattr(B, "sealed_backup", lambda path, *a, **kw: taken.append(
        (kw.get("kind"), _sql(A, "PRAGMA user_version")[0][0], _setting(A, "sids_before_20"))))
    _sign_in(A, c, time.time() + 30)
    assert taken == [("upgrade", 14, None)]
    page = c.get("/", environ_base=E).get_data(as_text=True)
    assert "Updated to Lumen Aureum" in page and "Before the update" in page
    assert A._schema_mark() == 15

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_the_studio_page_keeps_the_address_it_has_online(early):
    A, c = early
    _sign_in(A, c, time.time() + 30)
    assert _setting(A, "site_show_address") == "1"
    assert _setting(A, "sids_before_20") == str(IDS["made_session"])

def _step_15(A):
    con = A.connect()
    try:
        A.dbmod.set_user_version(con, "main", 14)
        con.commit()
    finally:
        con.close()
    A.init_db()

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_a_choice_already_made_is_kept(early):

    A, c = early
    _unlock_only(A)
    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES ('site_show_address', '0')")
    con.execute("INSERT INTO settings (key, value) VALUES ('sids_before_20', '16')")
    con.commit()
    con.close()
    A.init_db()
    assert _setting(A, "site_show_address") == "0" and _setting(A, "sids_before_20") == "16"

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_a_studio_already_on_todays_words_is_left_alone(early):

    A, c = early
    _unlock_only(A)
    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES ('wording_restored_2_0', '1')")
    con.commit()
    con.close()
    before = _kept(A)
    A.init_db()
    assert _sql(A, "PRAGMA user_version")[0][0] == 15 and _kept(A) == before

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_from_1_9_0_step_15_finds_nothing_to_do_and_a_second_run_changes_nothing(tmp_path, monkeypatch):
    A, c = U._open_studio(tmp_path, monkeypatch)
    _unlock_only(A)
    seen = []
    real = A._migrate_15
    monkeypatch.setitem(A.MIGRATIONS, 15, lambda con: (seen.append(_all(con)), real(con), seen.append(_all(con)))[1])
    A.init_db()
    assert len(seen) == 2 and seen[0] == seen[1]
    assert _setting(A, "sids_before_20") == str(_sql(A, "SELECT MAX(id) FROM sessions")[0][0])
    assert _setting(A, "vendor_out_before_20") is None and _setting(A, "words_kept") is None
    A.init_db()
    assert len(seen) == 2

def _all(con):
    return sorted(tuple(r) for r in con.execute("SELECT key, value FROM settings").fetchall()), \
        con.execute("SELECT * FROM documents ORDER BY id").fetchall()

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_step_15_twice_gives_the_same_studio(early):
    A, c = early
    _unlock_only(A)
    A.init_db()
    before = _kept(A)
    assert before
    _step_15(A)
    assert _kept(A) == before

def test_the_schema_is_the_one_of_a_new_install(early):

    import sqlite3

    import schema_pin
    A, c = early
    _unlock_only(A)
    A.on_unlock()
    con = sqlite3.connect(":memory:")
    lines = [ln for ln in schema_pin.pinned_path(A.SCHEMA_VERSION).read_text().splitlines() if ln and not ln.startswith("--")]
    for ln in sorted(lines, key=lambda ln: not ln.startswith("table ")):
        if "sqlite_sequence" not in ln.split(":", 1)[0]:
            con.execute(ln.split(": ", 1)[1])
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    assert len(tables) > 40
    for t in tables:
        want = {r[1] for r in con.execute(f"PRAGMA table_info({t})")}
        assert want <= {r[1] for r in _sql(A, f"PRAGMA table_info({t})")}, t
    indexes = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")}
    assert indexes <= {r[0] for r in _sql(A, "SELECT name FROM sqlite_master WHERE type='index'")}
    assert re.search("AUTOINCREMENT", _sql(A, "SELECT sql FROM sqlite_master WHERE name='documents'")[0][0])

def _place(tmp_path, fixture):
    data, vault = tmp_path / "data", tmp_path / "vault"
    data.mkdir()
    for name in U.FILES:
        shutil.copyfile(fixture / name, data / name)
    shutil.copytree(fixture / "photos", tmp_path / "photos")
    shutil.copytree(fixture / "vault", vault)
    (vault / ".vault-root").touch()
    (data / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(vault)}}))
    return data

def _run(code, data, dies=False):
    env = dict(os.environ, CRM_TESTING="1", CRM_DB=str(data / "crm.db"), CRM_STORAGE_CFG=str(data / "storage.json"),
               CRM_PHOTOS_ROOT=str(data.parent / "photos"), CRM_GALLERY_ROOT=str(data / "galleries"),
               CRM_SITE_ROOT=str(data / "site"), CRM_GALLERY_SYNC="0")
    env.pop("CRM_KEYRING", None)
    env.pop("CRM_PHOTO_FOLDERS", None)
    r = subprocess.run([sys.executable, "-c", OPEN + code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    assert r.returncode == (-signal.SIGKILL if dies else 0), (r.returncode, r.stdout, r.stderr[-4000:])
    return r.stdout

OPEN = f"""
import os, re, signal, sys; sys.path.insert(0, 'tests')
import app as A, datakey
from vault import backup as BK, keys as K
PASSWORD = {U.PASSWORD!r}
def sql(q, a=()):
    con = A.connect(); r = con.execute(q, a).fetchall(); con.commit(); con.close(); return [tuple(x) for x in r]
def version(): return sql('PRAGMA user_version')[0][0]
def kept(): return sql("SELECT value FROM settings WHERE key='sids_before_20'")
datakey.set_unlocked(datakey.unwrap_password(PASSWORD))
"""

@pytest.mark.parametrize("fixture, was", [(EARLY, 14), (U.FIXTURE, 13)])
def test_killed_in_the_middle_it_is_as_it_was_and_the_next_start_finishes(tmp_path, fixture, was):
    data = _place(tmp_path, fixture)
    _run("""
real = A.MIGRATIONS[15]
def dies(con):
    real(con)
    assert con.execute("SELECT 1 FROM settings WHERE key='sids_before_20'").fetchone()
    os.kill(os.getpid(), signal.SIGKILL)
A.MIGRATIONS[15] = dies
A.init_db()
""", data, dies=True)
    out = _run("""
print('found', version(), kept())
A.on_unlock()
print('now', version(), len(kept()))
""", data)
    assert f"found {was} []" in out and "now 15 1" in out, out

@pytest.mark.parametrize("fixture, was", [(EARLY, 14), (U.FIXTURE, 13)])
def test_a_backup_from_before_restores_and_is_updated_and_the_build_before_refuses_the_data(tmp_path, fixture, was):

    data = _place(tmp_path, fixture)
    out = _run(f"""
from helpers import HttpsClient, fresh_code
secret, pub = K.generate_master()
key = datakey.dk()                       # the fixture's master key was not kept: a new one for the same data
(A.DB_PATH.parent / 'keyring.json').unlink()
datakey.create_from(key, datakey.password_wrap(key, PASSWORD), pub)
datakey.set_unlocked(key)
con = A.connect(); K.set_master_pub(con, pub); con.close()
A.on_unlock()
assert version() == 15
name = sql("SELECT name FROM vault_objects WHERE kind='upgrade' ORDER BY id DESC LIMIT 1")[0][0]
docs = sql("SELECT id, kind, status, sent FROM documents ORDER BY id")
sql("INSERT INTO households (name) VALUES ('After the update')")
A.app.test_client_class = HttpsClient
c = A.app.test_client()
import auth
with c.session_transaction() as s: s['uid'] = 1; s['sid'] = auth.start_session(1)
ip = {{'environ_base': {{'REMOTE_ADDR': '127.0.0.1'}}}}
r = c.post('/vault/restore', data={{'go': 'check', 'source': name, 'secret': secret}}, **ip)
page = re.sub(r'<[^>]+>', ' ', c.get('/vault/restore?step=review', **ip).get_data(as_text=True))
print('review', r.status_code, 'What changes' in page, '' if r.status_code == 302 else re.findall(r'ui-note-error[^>]*>(.{5,300})', r.get_data(as_text=True)))
r = c.post('/vault/restore', data={{'go': 'restore', 'password': PASSWORD, 'code': fresh_code(A)}}, **ip)
print('restored', r.status_code)
datakey.set_unlocked(datakey.unwrap_password(PASSWORD))
print('found', version(), kept())
A.on_unlock()
print('now', version(), len(kept()), not sql("SELECT 1 FROM households WHERE name='After the update'"),
      sql("SELECT id, kind, status, sent FROM documents ORDER BY id") == docs)
# the build before: it reads up to 14
A.SCHEMA_VERSION = 14
r = A.app.test_client().get('/login', **ip)
print('before the password', r.status_code, 'not changed' in r.get_data(as_text=True))
try: A.init_db(); print('OPENED')
except A.SchemaTooNew as e: print('refused', e.args[0])
""", data)
    assert "review 302 True" in out and "restored 200" in out, out
    assert f"found {was} []" in out and "now 15 1 True True" in out, out
    assert "before the password 409" in out and "refused 15" in out and "OPENED" not in out, out

