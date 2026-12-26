import hashlib
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import TEST_PASSWORD
from test_disc_paper import E, calm_day, env

NEW = "seven ducks under bridges"

@pytest.fixture
def counted(env, monkeypatch):

    import agecrypt
    from pyrage import passphrase
    seen, lock = dict(now=0, most=0, n=0), threading.Lock()

    def slowed(real):
        def f(*a, **k):
            with lock:
                seen["now"] += 1
                seen["n"] += 1
                seen["most"] = max(seen["most"], seen["now"])
            time.sleep(0.3)
            try:
                return real(*a, **k)
            finally:
                with lock:
                    seen["now"] -= 1
        return f
    monkeypatch.setattr(agecrypt.hashlib, "scrypt", slowed(hashlib.scrypt))
    monkeypatch.setattr(passphrase, "encrypt", slowed(passphrase.encrypt))
    return (*env, seen)

def together(*fns):
    out = []
    ts = [threading.Thread(target=lambda f=f: out.append(f())) for f in fns]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert len(out) == len(fns) and not any(t.is_alive() for t in ts)
    return out

@pytest.mark.parametrize("n", [2, 3])
def test_sign_ins_at_once_never_run_side_by_side(counted, n):
    A, _c, seen = counted

    def one(i):
        return lambda: A.app.test_client().post("/login", data={"email": "owner@example.com", "password": "wrong password 1"},
                                                environ_base={"REMOTE_ADDR": f"192.168.7.{i}"}).get_data(as_text=True)
    pages = together(*(one(i) for i in range(1, n + 1)))
    assert seen["most"] == 1 and sum("Busy checking other sign-ins" in p for p in pages) == n - seen["n"]

def test_no_other_way_to_a_password_check_runs_beside_one(counted):

    import datakey
    _A, _c, seen = counted
    key = datakey.dk()
    got = together(lambda: datakey.unwrap_password(TEST_PASSWORD), lambda: datakey.password_wrap(key, NEW) and key,
                   lambda: datakey.unwrap_password("wrong password 1") or key)
    assert got == [key] * 3 and seen["most"] == 1 and seen["n"] == 3

def test_a_known_browser_waits_and_gets_in_while_strangers_keep_trying(counted):
    import auth
    _A, _c, seen = counted
    stop, busy = threading.Event(), []

    def stranger():
        while not stop.is_set():
            try:
                auth.unwrap_password_limited("wrong password 1")
            except auth.Busy:
                busy.append(1)
                time.sleep(0.005)
    ts = [threading.Thread(target=stranger) for _ in range(4)]
    for t in ts:
        t.start()
    try:
        time.sleep(0.2)
        for _ in range(2):
            assert auth.unwrap_password_limited(TEST_PASSWORD, wait=auth.OWNER_WAIT)
    finally:
        stop.set()
        for t in ts:
            t.join(30)
    assert busy and seen["most"] == 1 and auth.SCRYPT_SLOTS.running == auth.SCRYPT_SLOTS.waiting == 0

def test_changing_the_password_and_signing_in_with_it_work_with_one_place(counted):
    import auth
    import datakey
    A, c, seen = counted
    r = c.post("/security", data={"act": "password", "current": TEST_PASSWORD, "password": NEW, "password2": NEW}, environ_base=E)
    assert b"Password changed" in r.data and datakey.unwrap_password(NEW) == datakey.dk()
    email = A.connect().execute("SELECT email FROM users").fetchone()[0]
    r = A.app.test_client().post("/login", data={"email": email, "password": NEW}, environ_base=E)
    assert r.headers.get("Location", "").endswith("/login/2fa")
    assert seen["most"] == 1 and auth.SCRYPT_SLOTS.running == auth.SCRYPT_SLOTS.waiting == 0

