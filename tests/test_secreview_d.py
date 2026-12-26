import io
import json
import os
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import TEST_PASSWORD, fresh_code
from test_disc_paper import PDF, E, _add, _one, _pc, calm_day, env

@pytest.fixture
def slow(env, monkeypatch):

    A, c = env
    import auth
    import datakey
    seen = dict(now=0, most=0, n=0)
    lock = threading.Lock()

    def check(pw, *a, **k):
        with lock:
            seen["now"] += 1; seen["n"] += 1
            seen["most"] = max(seen["most"], seen["now"])
        time.sleep(0.6)
        with lock:
            seen["now"] -= 1
        return datakey.dk() if pw == TEST_PASSWORD else None
    monkeypatch.setattr(datakey, "unwrap_password", check)
    return A, c, auth, seen

def _tries(A, ips, answers, email="owner@example.com", pw="wrong password 1"):
    def one(ip):
        r = A.app.test_client().post("/login", data={"email": email, "password": pw}, environ_base={"REMOTE_ADDR": ip})
        t = r.get_data(as_text=True)
        answers.append("busy" if "Busy checking other sign-ins" in t else "saving" if "Busy finishing" in t else "answered")
    ts = [threading.Thread(target=one, args=(ip,)) for ip in ips]
    for t in ts:
        t.start()
    return ts

def test_d1_wrong_sign_ins_never_hold_up_a_save_and_only_one_is_checked_at_a_time(slow):
    A, c, auth, seen = slow
    import locks
    answers = []
    ts = _tries(A, [f"192.168.7.{i}" for i in range(1, 13)], answers)
    time.sleep(0.25)
    assert locks.WRITES.acquire(timeout=0.1), "a password check holds the write lock"
    locks.WRITES.release()
    t0 = time.monotonic()
    assert c.post("/session/stay", environ_base=E).status_code in (200, 302)
    took = time.monotonic() - t0
    for t in ts:
        t.join()
    assert took < 0.5, took
    assert seen["most"] == 1 and seen["n"] == 1 and sorted(answers) == ["answered"] + ["busy"] * 11, (seen, answers)
    th = A.app.config["auth_throttle"]
    assert len(th.log) == 1

def test_d1_the_owners_browser_gets_the_next_place_during_a_flood(slow):
    A, c, auth, seen = slow
    stop, answers = threading.Event(), []

    def flood(k):
        i = 0
        while not stop.is_set():
            i += 1
            for t in _tries(A, [f"10.{k}.{i // 250}.{i % 250 + 1}"], answers):
                t.join()
    ts = [threading.Thread(target=flood, args=(k,)) for k in range(5)]
    for t in ts:
        t.start()
    try:
        time.sleep(0.5)
        t0 = time.monotonic()
        assert auth.unwrap_password_limited(TEST_PASSWORD, wait=auth.OWNER_WAIT)
        took = time.monotonic() - t0
    finally:
        stop.set()
        for t in ts:
            t.join()
    assert took < 2.5 and seen["most"] == 1, (took, seen)

@pytest.mark.parametrize("at_once", [2, 9])
def test_d1_the_lockout_count_is_exact_when_tries_arrive_together(slow, monkeypatch, at_once):

    A, c, auth, seen = slow
    monkeypatch.setattr(auth, "SCRYPT_SLOTS", auth.Checks(50))
    th, ip, answers = A.app.config["auth_throttle"], "192.168.9.9", []
    while seen["n"] < auth.MAX_FAILS and len(answers) < 60:
        for t in _tries(A, [ip] * at_once, answers):
            t.join()
    for t in _tries(A, [ip] * at_once, answers):
        t.join()
    assert seen["n"] == auth.MAX_FAILS and th.ip_blocked(ip) and len(th.near["192.168.9.9"]) == auth.MAX_FAILS
    assert not th.now_checking

def test_d1_one_code_signs_in_once_however_many_arrive_together(env):
    A, _c = env
    a, b = A.app.test_client(), A.app.test_client()
    email = _one(A, "SELECT email FROM users")[0]
    for x in (a, b):
        assert x.post("/login", data={"email": email, "password": TEST_PASSWORD}, environ_base=E).headers["Location"].endswith("/login/2fa")
    code, got = fresh_code(A), []
    ts = [threading.Thread(target=lambda x=x: got.append(x.post("/login/2fa", data={"code": code}, environ_base=E).status_code))
          for x in (a, b)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(got) == [200, 302]

def _unsign_agreement(A, c, how):
    if how == "page":
        return c.post("/session/1/agreement/unsign", data={}, environ_base=E)
    if how == "paperwork":
        return c.post("/doc/1", data={"cycle": "1", "from": "signed"}, environ_base=E)
    if how == "date":
        return c.post("/doc/1", data={"signed_on": ""}, environ_base=E)
    with A.app.test_request_context():
        A.mark_document_unsigned(1, "the signer withdrew it")
        A.db().commit()

@pytest.mark.parametrize("how", ["page", "paperwork", "date", "plugin"])
def test_d2_a_scan_stays_with_its_own_signing(calm_day, env, how):
    A, c = env
    import photostore
    _add(c, 1, PDF, "first.pdf")
    fid = _pc(A)["file_id"]
    _unsign_agreement(A, c, how)
    assert _one(A, "SELECT status FROM documents WHERE id=1")[0] != "signed" and _pc(A) is None
    line = _one(A, "SELECT * FROM audit WHERE route='paper-copy-kept'")
    assert line and line["session_id"] == 1 and line["household_id"] == 1 and "Kept the signed copy of the agreement" in line["action"]
    assert "not the signed copy of a later signing" in line["action"]
    for page in ("/client/1", "/history?client=1"):
        assert f"/history/{line['id']}/paper-copy" in c.get(page, environ_base=E).get_data(as_text=True), page
    c.post("/doc/1", data={"signed_on": A.today().isoformat()}, environ_base=E)
    assert _one(A, "SELECT status FROM documents WHERE id=1")[0] == "signed"
    assert c.get("/documents/1/paper-copy", environ_base=E).status_code == 404
    page = c.get("/c/1?s=1", environ_base=E).get_data(as_text=True)
    assert "/documents/1/paper-copy\"" not in page.replace('action="/documents/1/paper-copy"', "") and "Add the signed copy" in page
    A.sweep_paper_copies()
    got = c.get(f"/history/{line['id']}/paper-copy", environ_base=E)
    assert got.status_code == 200 and got.data == PDF and photostore.path_of(fid).exists()
    second = b"\xff\xd8\xff\xe0" + b"2" * 64
    _add(c, 1, second, "second.jpg")
    assert c.get("/documents/1/paper-copy", environ_base=E).data == second
    assert c.get(f"/history/{line['id']}/paper-copy", environ_base=E).data == PDF

def test_d2_the_studio_documents_steps_from_the_review(env):
    A, c = env
    did = int(c.post("/documents/new", data={"kind": "custom", "person": "1"}, environ_base=E).headers["Location"].rsplit("/", 1)[1])
    def go(what, **d):
        return c.post(f"/documents/{did}/{what}", data=d, environ_base=E).status_code
    go("wording", text="# Terms\n\nThe fee is $100.")
    go("save", title="Deal", signs="named", signer_name="Avery Sample", person="1")
    go("signed")
    _add(c, did, PDF, "scan.pdf")
    n = _one(A, "SELECT COUNT(*) FROM audit WHERE action LIKE 'Added the signed copy%' OR action LIKE 'Paper copy%'")[0]
    assert n == 1 and _one(A, "SELECT 1 FROM audit WHERE action='Added the signed copy of the Deal' AND household_id=1")
    go("unsign")
    go("wording", text="# Terms\n\nThe fee is $9,000.")
    go("signed")
    assert _one(A, "SELECT status FROM documents WHERE id=?", (did,))[0] == "signed"
    assert c.get(f"/documents/{did}/paper-copy", environ_base=E).status_code == 404
    line = _one(A, "SELECT * FROM audit WHERE route='paper-copy-kept'")
    assert "the Deal" in line["action"] and line["household_id"] == 1
    assert c.get(f"/history/{line['id']}/paper-copy", environ_base=E).data == PDF

def test_d2_a_corrected_signing_date_keeps_the_scan_and_a_purge_takes_the_kept_one(env):
    A, c = env
    import photostore
    _add(c, 1, PDF)
    fid = _pc(A)["file_id"]
    day = _one(A, "SELECT signed FROM documents WHERE id=1")[0]
    c.post("/doc/1", data={"signed_on": day[:8] + "01"}, environ_base=E)
    assert _pc(A)["file_id"] == fid and not _one(A, "SELECT 1 FROM audit WHERE route='paper-copy-kept'")
    c.post("/session/1/agreement/unsign", data={}, environ_base=E)
    A.sweep_paper_copies()
    assert photostore.path_of(fid).exists()
    con = A.connect(); con.execute("DELETE FROM audit WHERE household_id=1 OR session_id=1"); con.commit(); con.close()
    A.sweep_paper_copies()
    assert not photostore.path_of(fid).exists() and not _one(A, "SELECT 1 FROM photo_files WHERE id=?", (fid,))

@pytest.mark.parametrize("name,plain", [("Umowa-Łódź-подпись.pdf", None), ("Договор.pdf", "file.pdf"), ("合同.pdf", "file.pdf"),
                                        ("Agreement – signed.pdf", None), ("plain name.pdf", "plain name.pdf"), ("Émile.pdf", "Emile.pdf")])
def test_d3_a_paper_copy_with_any_name_downloads(env, name, plain):
    from urllib.parse import quote
    A, c = env
    assert _add(c, 1, PDF, name).status_code == 302
    r = c.get("/documents/1/paper-copy", environ_base=E)
    assert r.status_code == 200 and r.data == PDF
    cd = r.headers["Content-Disposition"]
    cd.encode("ascii")
    kept = _pc(A)["name"]
    assert cd.startswith('attachment; filename="') and (kept.isascii() or cd.endswith("filename*=UTF-8''" + quote(kept, safe="")))
    if plain:
        assert f'filename="{plain}"' in cd

def test_d3_a_signed_copy_a_plugin_named_and_every_attachment_name(env):
    A, c = env
    con = A.connect()
    con.execute("INSERT INTO signed_copies (document_id, plugin, label, name, data, kept) VALUES (1, 'x', 'agreement', 'Zażółć \"a\".zip', ?, '')", (b"PK",))
    con.commit(); con.close()
    r = c.get("/documents/1/signed-copy", environ_base=E)
    assert r.status_code == 200 and r.data == b"PK"
    for n in ("a\r\nSet-Cookie: x=1.pdf", 'q"uote.pdf', "..\\..\\x.pdf", "", "🙂", "🙂.jpg", ".pdf"):
        v = A.attachment(n)
        v.encode("ascii")
        assert "\r" not in v and "\n" not in v and v.split(";")[1].count('"') == 2 and 'filename=""' not in v, (n, v)

