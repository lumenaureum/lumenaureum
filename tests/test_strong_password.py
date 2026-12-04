import gzip
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import TEST_PASSWORD, fresh_modules, signed_in_client
from clockpin import freeze_clock
from test_auth import E, PW, claim, finish_setup, restart, sign_in

STRONG = "maple lantern quiet harbor river"
EMAIL, STUDIO = "jane.doe@example.com", "Sample Studio"

@pytest.mark.parametrize("pw,why", [
    ("", "at least 16 characters"),
    ("fifteen chars!!", "at least 16 characters"),
    ("Password12345678!", "most commonly used"),
    ("!!2024passwordpassword", "most commonly used"),
    ("11223344556677889900", "most commonly used"),
    ("qwertyqwertyqwerty", "repeats itself"),
    ("abcabcabcabcabcabc", "repeats itself"),
    ("aaaaaaaaaaaaaaaaaaaa1", "repeats itself"),
    ("jane.doe photography rocks", "email address"),
    ("JANEDOE and the long walk home", "email address"),
    ("Sample Studio forever 2026", "studio's name"),
    ("the samplestudio long way round", "studio's name"),
])
def test_refused(pw, why):
    import auth
    got = auth.password_problem(pw, EMAIL, STUDIO)
    assert got and why in got, (pw, got)
    assert got.endswith(".") and "\n" not in got

@pytest.mark.parametrize("pw", [STRONG, "correct horse battery staple", TEST_PASSWORD, "a brand new password",
                                "Jane's dog Biscuit eats 4 socks", "sixteen  chars ok"])
def test_accepted(pw):
    import auth
    assert auth.password_problem(pw, EMAIL, STUDIO) is None, pw

def test_short_names_are_not_held_against_a_password():

    import auth
    assert auth.password_problem("a long walk by the river", "jo@example.com", "Abc") is None
    assert auth.MIN_PASSWORD == 16

def test_the_common_list_is_bundled_with_its_source_noted():
    import auth
    path = os.path.join(ROOT, "common_passwords.txt.gz")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        lines = f.read().splitlines()
    assert len(lines) > 90000 and lines == sorted(set(lines)) and all(ln == ln.lower() for ln in lines)
    assert "password" in auth.common_passwords() and "123456789" in auth.common_passwords()
    lic = open(os.path.join(ROOT, "THIRD_PARTY_LICENSES.md")).read()
    assert "common_passwords.txt.gz" in lic and "SecLists" in lic and "NCSC" in lic and "MIT" in lic
    assert "urlopen" not in open(os.path.join(ROOT, "auth.py")).read()

def test_the_suggestion():
    import auth
    from plugins import gallery as G
    seen = set()
    for _ in range(10):
        w = auth.suggest_password(EMAIL, STUDIO)
        parts = w.split(" ")
        assert len(parts) == auth.SUGGEST_WORDS == 6 and all(p in G.CODEWORD_SET for p in parts)
        assert auth.password_problem(w, EMAIL, STUDIO) is None
        seen.add(w)
    assert len(seen) == 10

def test_a_short_draw_is_drawn_again_never_made_longer(monkeypatch):

    import auth
    from plugins import gallery as G
    draws = iter(["a b c d e f", "maple lantern quiet harbor river otter"])
    monkeypatch.setattr(G, "suggest_codeword", lambda picks: (picks == 6 or pytest.fail(picks)) and next(draws))
    assert auth.suggest_password() == "maple lantern quiet harbor river otter"

@pytest.fixture
def studio(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos")):
        monkeypatch.setenv(k, str(tmp_path / v))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('studio_name', ?)", (STUDIO,))
    con.commit()
    con.close()
    return A, c

def test_security_refuses_a_weak_new_password_and_takes_a_strong_one(studio):
    import html
    A, c = studio
    for weak, why in (("short one", "at least 16"), ("Password12345678!", "most commonly used"),
                      ("Sample Studio forever 2026", "studio's name"), ("the owner and the long night", "email address")):
        r = c.post("/security", data=dict(act="password", current=TEST_PASSWORD, password=weak, password2=weak),
                   environ_base=E)
        page = html.unescape(r.get_data(as_text=True))
        assert why in page, (weak, why)
    r = c.post("/security", data=dict(act="password", current=TEST_PASSWORD, password=STRONG, password2=STRONG + "x"),
               environ_base=E)
    assert "The two new passwords don't match." in html.unescape(r.get_data(as_text=True))
    r = c.post("/security", data=dict(act="password", current=TEST_PASSWORD, password=STRONG, password2=STRONG),
               environ_base=E)
    assert "Password changed." in r.get_data(as_text=True)

def test_each_form_offers_a_suggestion(studio):
    import html
    A, c = studio
    p = html.unescape(c.get("/security", environ_base=E).get_data(as_text=True))
    assert "Suggest a strong passphrase" in p and "A strong passphrase you could use" not in p
    p = html.unescape(c.get("/security?suggest=1", environ_base=E).get_data(as_text=True))
    m = re.search(r'A strong passphrase you could use: <b class="mono pw-words">([a-z ]+)</b>', p)
    assert m and len(m.group(1).split()) == 6
    p = html.unescape(c.get("/unlock/master?suggest=1", environ_base=E).get_data(as_text=True))
    assert "A strong passphrase you could use" in p

def test_setup_refuses_a_weak_password(tmp_path, monkeypatch):
    import html
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    c = A.app.test_client()
    assert "Suggest a strong passphrase" in c.get("/setup/owner", environ_base=E).get_data(as_text=True)
    page = html.unescape(c.get("/setup/owner?suggest=1", environ_base=E).get_data(as_text=True))
    assert "A strong passphrase you could use" in page

    assert '<b class="mono pw-words">' in page
    assert re.search(r"\.mono\.pw-words \{ word-break: normal; overflow-wrap: normal; \}", page)
    for weak, why in (("twelve chars", "at least 16"), ("Password12345678!", "most commonly used"),
                      ("owner of the long dark night", "email address")):
        r = c.post("/setup/owner", data=dict(claim=sys.modules["netsec"].claim_code(), name="Owner",
                                             email="owner@example.com", password=weak, password2=weak), environ_base=E)
        assert why in html.unescape(r.get_data(as_text=True)), (weak, why)
        with c.session_transaction() as s:
            assert "setup_tok" not in s

@pytest.mark.real_clock("makes sign-in codes from the real time the app checks them against")
def test_a_password_from_before_the_rules_must_be_replaced_at_the_next_sign_in(tmp_path, monkeypatch):
    import html
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    c = A.app.test_client()
    secret, _codes, _master = claim(c, A)
    finish_setup(A)
    import datakey
    datakey.rewrap_password("old 12 chars")
    A, c = restart()
    r = sign_in(c, secret, pw="old 12 chars")
    assert r.status_code == 302 and r.location.split("#")[0].endswith("/security")
    for path in ("/", "/clients", "/settings"):
        r = c.get(path, environ_base=E)
        assert r.status_code == 302 and r.location.split("#")[0].endswith("/security"), path
    page = html.unescape(c.get("/security", environ_base=E).get_data(as_text=True))
    import auth
    assert auth.WEAK_SENTENCE in page and auth.WEAK_SENTENCE.count(".") == 1
    r = c.post("/security", data=dict(act="password", current="old 12 chars", password="short", password2="short"),
               environ_base=E)
    assert c.get("/", environ_base=E).status_code == 302
    r = c.post("/security", data=dict(act="password", current="old 12 chars", password=STRONG, password2=STRONG),
               environ_base=E)
    assert "Password changed." in r.get_data(as_text=True)
    assert c.get("/", environ_base=E).status_code == 200
    assert auth.WEAK_SENTENCE not in html.unescape(c.get("/security", environ_base=E).get_data(as_text=True))
    A, c = restart()
    import time
    r = sign_in(c, secret, pw=STRONG, code=sys.modules["auth"].totp(secret, at=time.time() + 30))
    assert r.status_code == 302 and not r.location.split("#")[0].endswith(("/security", "/login"))

@pytest.mark.real_clock("makes sign-in codes from the real time the app checks them against")
def test_a_strong_password_is_never_asked_to_change(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    c = A.app.test_client()
    secret, _codes, _master = claim(c, A, pw=PW)
    finish_setup(A)
    A, c = restart()
    r = sign_in(c, secret)
    assert not r.location.split("#")[0].endswith("/security")
    assert c.get("/", environ_base=E).status_code == 200

SAVE_LINE = "Save it in your password manager or write it down somewhere safe."

def _suggested(page):
    m = re.search(r'A strong passphrase you could use: <b class="mono pw-words">([a-z ]+)</b>', page)
    return m.group(1) if m else None

def test_the_suggestion_pages_are_never_cached_and_fill_nothing_in(studio):
    import html
    A, c = studio
    for path in ("/security?suggest=1", "/unlock/master?suggest=1"):
        r = c.get(path, environ_base=E)
        page = html.unescape(r.get_data(as_text=True))
        assert r.headers.get("Cache-Control") == "no-store", path
        w = _suggested(page)
        assert w and len(w.split()) >= 6 and SAVE_LINE in page, path
        assert 'href="?suggest=1#pw-suggest"' in page
        assert not any(w in h for h in re.findall(r'(?:href|action|src)="([^"]*)"', page))
        for field in re.findall(r'<input[^>]*name="password2?"[^>]*>', page):
            assert 'autocomplete="new-password"' in field and "value=" not in field
    a = _suggested(html.unescape(c.get("/security?suggest=1", environ_base=E).get_data(as_text=True)))
    b = _suggested(html.unescape(c.get("/security?suggest=1", environ_base=E).get_data(as_text=True)))
    assert a != b

def test_setup_page_is_never_cached(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    r = A.app.test_client().get("/setup/owner?suggest=1", environ_base=E)
    assert r.headers.get("Cache-Control") == "no-store" and SAVE_LINE in r.get_data(as_text=True)

def test_a_used_suggestion_is_kept_nowhere(studio, tmp_path, caplog):

    import html
    import logging
    caplog.set_level(logging.DEBUG)
    A, c = studio
    w = _suggested(html.unescape(c.get("/security?suggest=1", environ_base=E).get_data(as_text=True)))
    r = c.post("/security", data=dict(act="password", current=TEST_PASSWORD, password=w, password2=w), environ_base=E)
    assert "Password changed." in r.get_data(as_text=True)
    con = A.connect()
    try:
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for row in con.execute(f'SELECT * FROM "{t}"').fetchall():
                assert not any(isinstance(v, str) and w in v for v in row), t
    finally:
        con.close()
    assert w not in caplog.text
    for f in tmp_path.rglob("*"):
        if f.is_file():
            assert w.encode() not in f.read_bytes(), f

MANAGER_64 = "k#9Lq!vR2$wZ8@pT^m4&Xs7*Fd1(Hc6)Jb3_Nn5+Gy0=Ut-Re|We~Qa;Zx:Cv,Bo"

def _random_like(n, seed):

    import hashlib
    abc = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789!@#$%^&*()-_=+[]{};:,.<>?/~ÄÖÜßéñçø€£¥☃漢字ж"
    stream = b"".join(hashlib.sha512(seed + bytes([i])).digest() for i in range(4))
    return "".join(abc[b % len(abc)] for b in stream[:n])

MANAGER_128 = _random_like(128, b"manager 128")

def test_manager_passwords_pass_every_rule():
    import auth
    assert len(MANAGER_64) == 64 and len(MANAGER_128) == 128
    for pw in (MANAGER_64, MANAGER_128, "Xq7#vL2!pZ9$wR4@", "aZ3$kP9!mQ2&rT6*"):
        assert auth.password_problem(pw, "owner@example.com", STUDIO) is None, pw

@pytest.mark.real_clock("makes sign-in codes from the real time the app checks them against")
@pytest.mark.parametrize("pw", [MANAGER_64, MANAGER_128])
def test_a_manager_password_is_set_and_signs_in_exactly_as_saved(tmp_path, monkeypatch, pw):

    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    c = A.app.test_client()
    secret, _codes, _master = claim(c, A)
    finish_setup(A)
    r = c.post("/security", data=dict(act="password", current=PW, password=pw, password2=pw), environ_base=E)
    assert "Password changed." in r.get_data(as_text=True)
    for wrong in (pw.strip() + " ", pw[:-1], " " + pw):
        A, c = restart()
        c.post("/login", data=dict(email="owner@example.com", password=wrong), environ_base=E)
        with c.session_transaction() as s:
            assert "pending_tok" not in s, repr(wrong)
    A, c = restart()
    r = sign_in(c, secret, pw=pw)
    assert r.status_code == 302 and not r.location.split("#")[0].endswith(("/security", "/login"))
    assert c.get("/", environ_base=E).status_code == 200

def test_password_fields_welcome_managers():

    tdir = os.path.join(ROOT, "templates")
    for name in ("auth_setup_owner.html", "auth_master_unlock.html", "auth_security.html", "auth_login.html"):
        text = open(os.path.join(tdir, name)).read()
        assert "onpaste" not in text.lower() and "oncopy" not in text.lower(), name
        for field in re.findall(r'<input[^>]*type="password"[^>]*>', text):
            nm = re.search(r'name="([a-z0-9_]+)"', field).group(1)
            if nm not in ("password", "password2", "current"):
                continue
            assert "maxlength" not in field, (name, field)
            want = "new-password" if nm in ("password", "password2") and name != "auth_login.html" else "current-password"
            assert f'autocomplete="{want}"' in field, (name, field)
    for js in os.listdir(os.path.join(ROOT, "static")):
        if js.endswith(".js"):
            text = open(os.path.join(ROOT, "static", js)).read()
            assert not re.search(r"""["']paste["'][^;]*preventDefault|onpaste""", text), js

@pytest.mark.real_clock("makes sign-in codes from the real time the app checks them against")
def test_a_password_from_before_the_rules_comes_before_the_master_key_upgrade(tmp_path, monkeypatch):

    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    c = A.app.test_client()
    secret, _codes, _master = claim(c, A)
    finish_setup(A)
    import datakey
    datakey.rewrap_password("old 12 chars")
    A, c = restart()
    monkeypatch.setattr(sys.modules["pqupgrade"], "needed", lambda: True)
    r = sign_in(c, secret, pw="old 12 chars")
    assert r.status_code == 302 and r.location.split("#")[0].endswith("/security")
    assert c.get("/security", environ_base=E).status_code == 200
    r = c.get("/", environ_base=E)
    assert r.status_code == 302 and r.location.split("#")[0].endswith("/security")
    r = c.post("/security", data=dict(act="password", current="old 12 chars", password=STRONG, password2=STRONG),
               environ_base=E)
    assert "Password changed." in r.get_data(as_text=True)
    r = c.get("/", environ_base=E)
    assert r.status_code == 302 and r.location.split("#")[0].endswith("/security/master-upgrade")
    assert c.get("/security/master-upgrade", environ_base=E).status_code == 200

