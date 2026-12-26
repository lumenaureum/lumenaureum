import builtins
import csv
import io
import os
import re
import sys
import tempfile

import pytest
from latens_arca import absoluta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import TEST_PASSWORD, accounts_csvs, sealed_export
from test_decided_edge_cases import env, one, run
from test_37_155 import _upload, _token, _plan, _confirm

import client_csv as CC

E = {"REMOTE_ADDR": "127.0.0.1"}
HEADER = ["Client name", "Company", "Address", "Client notes", "Labels", "Source", "Person", "Relationship", "Email", "Phone", "Birth date",
          "Minor", "Person notes", "Client number"]
UNIQUE = "Quillfeather"

def seed(A):
    run(A, f"""
        INSERT INTO households (id, name, company, address, notes) VALUES
          (2, 'The {UNIQUE} Family', '', '12 Elm St' || char(10) || 'Springfield', 'Likes mornings' || char(10) || 'No flash'),
          (3, 'Acme Realty', 'Acme Realty LLC', '', ''),
          (4, '-Dash Family', '', '', '=not a formula'),
          (5, 'Été Famille', '', '3 Rue de la Paix', '');
        INSERT INTO people (id, household_id, name, role, relation, email, phone, birth_date, is_minor, notes) VALUES
          (1, 2, 'Ana {UNIQUE}', 'parent', 'parent', 'ana@example.com', '+1 555 0100', '1985-04-02', 0, '@ the door'),
          (2, 2, 'Léo {UNIQUE}', 'child', 'child', '', '', '2016-09-30', 1, 'Shy at first' || char(10) || 'Likes trains'),
          (3, 2, 'Pip', 'pet', 'dog', '', '', NULL, 0, ''),
          (4, 2, 'Teo {UNIQUE}', 'child', 'child', '', '', NULL, 1, ''),
          (5, 3, 'Bo Agent', 'adult', '', 'bo@acme.example', '(202) 555-0199', NULL, 0, ''),
          (6, 5, 'Zoé Été', 'adult', '', 'zoe@example.com', '', NULL, 0, '');
        UPDATE people SET minor_box=1, is_minor=1, birth_date='2000-01-01' WHERE id=6;
    """)

    run(A, "UPDATE households SET notes_private='private words here' WHERE id=3")

    run(A, "UPDATE households SET source='Referral' WHERE id=3; "
           "INSERT INTO client_labels (household_id, label) VALUES (3, 'Agent'), (3, 'Repeat'), (5, 'Wedding');")

def snapshot(A):

    with A.app.test_request_context():
        A.db()
        out = []
        for h in A.q("SELECT * FROM households ORDER BY name"):
            ppl = sorted((p["name"], p["relation"] or "", p["email"] or "", p["phone"] or "", (p["birth_date"] or "")[:10],
                          bool(A.minor_on(p)), p["notes"] or "")
                         for p in A.q("SELECT * FROM people WHERE household_id=?", (h["id"],)))
            labs = sorted(l["label"] for l in A.q("SELECT label FROM client_labels WHERE household_id=?", (h["id"],)))
            out.append((h["name"], h["company"] or "", h["address"] or "", h["notes"] or "", h["source"] or "", labs, ppl))
        return out

def audit_lines(A, like):
    con = A.connect()
    try:
        return [r[0] for r in con.execute("SELECT action FROM audit WHERE action LIKE ?", (like,)).fetchall()]
    finally:
        con.close()

def ready_page(c):
    return c.get("/export/sealed", environ_base=E).get_data(as_text=True)

def passphrase_on(page):
    m = re.search(r'<p id="export-passphrase"><b class="mono pw-words">([^<]+)</b>', page)
    return m and m.group(1)

def test_clients_offers_export_clients_beside_import(env):
    A, c = env
    page = c.get("/clients", environ_base=E).get_data(as_text=True)
    sec = page.split('id="client-file"', 1)[1]
    assert 'href="/clients/import"' in sec and 'href="/clients/export"' in sec and ">Export clients</a>" in sec
    form = c.get("/clients/export", environ_base=E).get_data(as_text=True)
    assert 'action="/clients/export"' in form and 'name="current"' in form and 'type="password"' in form
    assert "Make the sealed file" in form and "clients.csv" in form

def test_export_asks_for_the_studio_password_and_a_wrong_one_makes_nothing(env):
    A, c = env
    seed(A)
    n = one(A, "SELECT COUNT(*) FROM audit")[0]
    th = A.app.config["auth_throttle"]
    before = len(th.log)
    r = c.post("/clients/export", data={"current": "not the password"}, environ_base=E)
    assert r.status_code == 302 and r.headers["Location"].endswith("/clients/export")
    r = c.post("/clients/export", data={}, environ_base=E)
    assert r.status_code == 302 and r.headers["Location"].endswith("/clients/export")
    fails = [w_ for _t, _ip, w_ in list(th.log)[before:]]
    page = c.get("/clients/export", environ_base=E).get_data(as_text=True)
    assert "Your current password, please. Nothing was exported." in page
    assert one(A, "SELECT COUNT(*) FROM audit")[0] == n
    assert fails == ["current password on Export clients"] * 2
    gone = ready_page(c)
    assert passphrase_on(gone) is None and "This passphrase is gone" in gone
    r = c.get("/export/sealed/file", environ_base=E)
    assert r.status_code == 302 and r.mimetype != "application/octet-stream"

def test_the_export_holds_clients_csv_in_imports_columns(env):
    A, c = env
    seed(A)
    files = sealed_export(c, "/clients/export")
    assert list(files) == ["clients.csv"]
    raw = files["clients.csv"]
    assert raw.startswith(b"\xef\xbb\xbf")
    header, rows, enc = CC.read(raw)
    assert header == HEADER and enc == "UTF-8"
    assert CC.guess(header) == ["client", "company", "address", "client_notes", "labels", "source", "person", "relationship", "email",
                                "phone", "birth_date", "minor", "person_notes", "client_number"]
    assert set(CC.guess(header)) == set(CC.FIELD_LABELS)
    text = raw.decode("utf-8-sig")
    assert "private words here" not in text
    assert "'+1 555 0100" in text and "'-Dash Family" in text and "'=not a formula" in text and "'@ the door" in text
    by = {}
    for r_ in csv.DictReader(io.StringIO(text)):
        by.setdefault(r_["Client number"], []).append(r_)
    assert sorted(by) == ["1", "2", "3", "4", "5"]
    assert [(r_["Person"], r_["Minor"], r_["Birth date"]) for r_ in by["2"]] == [
        (f"Ana {UNIQUE}", "no", "1985-04-02"), (f"Léo {UNIQUE}", "yes", "2016-09-30"), ("Pip", "", ""),
        (f"Teo {UNIQUE}", "yes", "")]
    assert [(r_["Client name"], r_["Person"]) for r_ in by["1"]] == [("Lane", "")]
    assert by["5"][0]["Minor"] == "yes" and by["5"][0]["Birth date"] == "2000-01-01"

def test_round_trip_import_reads_back_the_same_clients(env):

    A, c = env
    seed(A)
    before = snapshot(A)
    raw = sealed_export(c, "/clients/export")["clients.csv"]
    tok = _token(_upload(c, raw, "clients.csv"))
    plan = _plan(A, tok)
    assert not plan["add"] and not plan["problems"] and len(plan["match"]) == 5, plan
    assert [g_["ops"] for g_ in plan["match"]] == [[]] * 5, [g_["ops"] for g_ in plan["match"]]
    run(A, "DELETE FROM people; DELETE FROM households;")
    tok = _token(_upload(c, raw, "clients.csv"))
    plan = _plan(A, tok)
    assert len(plan["add"]) == 5 and not plan["match"] and not plan["problems"]
    r = _confirm(A, c, tok)
    assert r.status_code == 302 and r.headers["Location"].endswith("/clients")
    assert snapshot(A) == before

def test_the_passphrase_is_new_shown_once_and_kept_nowhere(env):
    A, c = env
    seed(A)
    from plugins import gallery as G
    words = []
    for _ in range(2):
        r = c.post("/clients/export", data={"current": TEST_PASSWORD}, environ_base=E)
        assert r.status_code == 302 and r.headers["Location"].endswith("/export/sealed")
        assert "sealed_export" not in r.headers.get("Set-Cookie", "")
        page = ready_page(c)
        w = passphrase_on(page)
        assert w and "Keep this passphrase" in page and "shown only this once" in page
        assert len(w.split()) == absoluta.WORDS and all(x in G.CODEWORD_SET for x in w.split())
        words.append(w)
        again = ready_page(c)
        assert passphrase_on(again) is None and w not in again and "This passphrase is gone" in again
        data = c.get("/export/sealed/file", environ_base=E).data
        assert absoluta.open_files(data, w)[1]
    assert words[0] != words[1]
    con = A.connect()
    try:
        for t in [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]:
            cols = [r[1] for r in con.execute(f'PRAGMA table_info("{t}")').fetchall()]
            for col in cols:
                for w in words:
                    hit = con.execute(f'SELECT COUNT(*) FROM "{t}" WHERE CAST("{col}" AS TEXT) LIKE ?',
                                      (f"%{w}%",)).fetchone()[0]
                    assert hit == 0, (t, col)
    finally:
        con.close()
    with c.session_transaction() as s:
        assert not any(w in str(v) for v in s.values() for w in words)

def test_the_passphrase_length_follows_the_studios_setting(env):
    A, c = env
    seed(A)
    run(A, "INSERT INTO settings (key, value) VALUES ('arca_words', '14')")
    c.post("/clients/export", data={"current": TEST_PASSWORD}, environ_base=E)
    assert len(passphrase_on(ready_page(c)).split()) == 14
    run(A, "UPDATE settings SET value='4' WHERE key='arca_words'")
    c.post("/clients/export", data={"current": TEST_PASSWORD}, environ_base=E)
    assert len(passphrase_on(ready_page(c)).split()) == 10

def test_one_history_line_with_the_files_fingerprint(env):
    A, c = env
    seed(A)
    c.post("/clients/export", data={"current": TEST_PASSWORD}, environ_base=E)
    w = passphrase_on(ready_page(c))
    r = c.get("/export/sealed/file", environ_base=E)
    assert r.status_code == 200 and r.mimetype == "application/octet-stream"
    assert re.fullmatch(r'attachment; filename="Lumen Aureum clients \d{4}-\d\d-\d\d \(sealed\)\.html"',
                        r.headers["Content-Disposition"])
    assert r.headers["Cache-Control"] == "no-store"
    lines = audit_lines(A, "Exported the client list%")
    assert lines == [f"Exported the client list as a sealed file (5 clients): fingerprint {absoluta.fp_short(absoluta.fingerprint(r.data))}"]
    assert w not in lines[0]
    assert c.get("/export/sealed/file", environ_base=E).data == r.data
    assert len(audit_lines(A, "Exported%")) == 1

def test_the_file_is_sealed_and_opens_only_with_its_passphrase(env):
    A, c = env
    seed(A)
    import arca
    from cryptography.exceptions import InvalidTag
    c.post("/clients/export", data={"current": TEST_PASSWORD}, environ_base=E)
    w = passphrase_on(ready_page(c))
    data = c.get("/export/sealed/file", environ_base=E).data
    absoluta.check_files_static(data, arca.files_page())
    assert UNIQUE.encode() not in data and b"Acme" not in data and b"ana@example.com" not in data
    for wrong in (TEST_PASSWORD, w + " extra", " ".join(w.split()[:-1])):
        with pytest.raises((InvalidTag, ValueError)):
            absoluta.open_files(data, wrong)
    man, files = absoluta.open_files(data, w)
    assert man["title"] == "Client list" and [it["n"] for it in man["items"]] == ["clients.csv"]

def test_nothing_plain_is_written_to_disk(env, tmp_path, monkeypatch):

    import time

    own = tmp_path / "temporary"
    own.mkdir()
    monkeypatch.setenv("TMPDIR", str(own))
    monkeypatch.setattr(tempfile, "tempdir", str(own))
    A, c = env
    seed(A)
    writes = []
    real_open, real_os_open = builtins.open, os.open

    def guard_open(file, mode="r", *a, **kw):
        if any(ch in mode for ch in "wax+"):
            writes.append((str(file), mode))
        return real_open(file, mode, *a, **kw)

    def guard_os_open(path, flags, *a, **kw):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND):
            writes.append((str(path), flags))
        return real_os_open(path, flags, *a, **kw)

    def no_temp(*a, **kw):
        writes.append(("tempfile", a))
        raise AssertionError("a temporary file")
    t0 = time.time() - 2
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(builtins, "open", guard_open)
        mp.setattr(io, "open", guard_open)
        mp.setattr(os, "open", guard_os_open)
        for name in ("NamedTemporaryFile", "TemporaryFile", "SpooledTemporaryFile", "mkstemp", "mkdtemp"):
            mp.setattr(tempfile, name, no_temp)
        r = c.post("/clients/export", data={"current": TEST_PASSWORD}, environ_base=E)
        w = passphrase_on(ready_page(c))
        f = c.get("/export/sealed/file", environ_base=E)
    assert r.status_code == 302 and w and f.status_code == 200

    assert [w_ for w_ in writes if not os.path.basename(w_[0]).startswith(".healthz-")] == []
    for root in (tmp_path, tempfile.gettempdir()):
        for dp, _dn, fn in os.walk(root):
            for n in fn:
                p = os.path.join(dp, n)
                try:
                    st = os.stat(p)
                    if st.st_mtime < t0 or st.st_size > 50_000_000:
                        continue
                    with open(p, "rb") as fh:
                        body = fh.read()
                except OSError:
                    continue
                assert UNIQUE.encode() not in body and UNIQUE.encode("utf-16-le") not in body, p

def test_another_site_can_neither_make_nor_take_one(env):
    A, c = env
    seed(A)
    n = one(A, "SELECT COUNT(*) FROM audit")[0]
    r = c.post("/clients/export", data={"current": TEST_PASSWORD}, headers={"Sec-Fetch-Site": "cross-site"},
               environ_base=E)
    assert r.status_code == 403 and one(A, "SELECT COUNT(*) FROM audit")[0] == n
    c.post("/clients/export", data={"current": TEST_PASSWORD}, environ_base=E)
    for url in ("/export/sealed", "/export/sealed/file"):
        assert c.get(url, headers={"Sec-Fetch-Site": "cross-site"}, environ_base=E).status_code == 403
    assert passphrase_on(ready_page(c))
    assert {"sealed_export_ready", "sealed_export_file"} <= A.WRITING_GETS

def test_details_csv_opens_the_sealed_export_page(env):
    A, c = env
    page = c.get("/money?year=2026", environ_base=E).get_data(as_text=True)
    sec = page.split('id="accountant"', 1)[1]
    assert 'formaction="/money/accounts"' in sec and ">Details (CSV)</button>" in sec and "accounts.zip" not in sec
    form = c.get("/money/accounts?year=2025", environ_base=E).get_data(as_text=True)
    assert 'action="/money/accounts"' in form and 'name="current"' in form and '<option value="2025" selected>' in form
    old = c.get("/money/accounts.zip?year=2025", environ_base=E)
    assert old.status_code == 302 and old.headers["Location"].endswith("/money/accounts?year=2025")

def test_details_are_the_years_csv_files_sealed(env):
    A, c = env
    seed(A)
    run(A, """INSERT INTO sessions (id, household_id, type, stage, shoot_date) VALUES (1, 2, 'portrait', 'booked', '2026-03-01');
              INSERT INTO payments (session_id, kind, amount, received, method) VALUES (1, 'deposit', 100, '2026-03-01', 'cash');
              INSERT INTO expenses (session_id, date, label, amount, miles) VALUES (NULL, '2026-02-10', '=cmd', 20, 0);""")
    with A.app.test_request_context():
        A.db()
        want = dict(A.accounts_files(2026))
    got = accounts_csvs(c, 2026)
    assert got == want and list(got) == list(want)
    assert {"payments.csv", "expenses.csv", "mileage.csv", "sales-tax.csv", "write-offs.csv", "summary.csv"} <= set(got)
    lines = audit_lines(A, "Exported accounts for 2026%")
    assert len(lines) == 1 and re.fullmatch(r"Exported accounts for 2026 as a sealed file: fingerprint [0-9a-f]{8} [0-9a-f]{8}",
                                            lines[0])

def test_details_ask_for_the_password_too(env):
    A, c = env
    n = one(A, "SELECT COUNT(*) FROM audit")[0]
    r = c.post("/money/accounts", data={"year": "2026", "current": "wrong"}, environ_base=E)
    assert r.status_code == 302 and r.headers["Location"].endswith("/money/accounts?year=2026")
    page = c.get("/money/accounts?year=2026", environ_base=E).get_data(as_text=True)
    assert "That password isn&#39;t right. Nothing was exported." in page or "That password isn't right. Nothing was exported." in page
    assert one(A, "SELECT COUNT(*) FROM audit")[0] == n and passphrase_on(ready_page(c)) is None

def test_the_ready_page_says_how_to_open_it(env):
    A, c = env
    seed(A)
    c.post("/clients/export", data={"current": TEST_PASSWORD}, environ_base=E)
    page = ready_page(c)
    assert "Save the sealed file" in page and 'href="/export/sealed/file"' in page
    assert "Then press Save clients.csv." in page and "no longer sealed" in page
    c.post("/money/accounts", data={"year": "2026", "current": TEST_PASSWORD}, environ_base=E)
    page = ready_page(c)
    assert "Each CSV file has its own Save button." in page and "Back to Finances" in page

