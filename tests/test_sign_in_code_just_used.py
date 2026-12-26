import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import CALM, NEW_YORK, NOON
from helpers import TEST_PASSWORD
from test_client_page_141 import E, env

SECRET = "JBSWY3DPEHPK3PXP"

def _sign_in(A, code):
    fresh = A.app.test_client()
    fresh.post("/login", data=dict(email="owner@example.com", password=TEST_PASSWORD), environ_base=E)
    return fresh, fresh.post("/login/2fa", data=dict(code=code), environ_base=E)

@pytest.mark.real_clock("a sign-in code is made from the real time in seconds")
def test_the_code_just_used_is_refused_with_words_that_say_so(env):
    A, c = env
    import auth
    con = A.connect()
    con.execute("UPDATE users SET email='owner@example.com', totp_last=0")
    con.commit()
    con.close()
    code = auth.totp(SECRET)
    _f, r = _sign_in(A, code)
    assert r.status_code == 302
    _f, r = _sign_in(A, code)
    text = r.get_data(as_text=True)
    assert "That code was just used. Wait for the next one on your phone." in text
    assert "/login/2fa" not in r.headers.get("Location", "") and r.status_code == 200
    _f, r = _sign_in(A, "000000" if code != "000000" else "111111")
    text = r.get_data(as_text=True).replace("&#39;", "'")
    assert "That code didn't work." in text and "just used" not in text

def test_just_used_matches_only_the_last_step():
    import auth
    now = datetime.combine(CALM, NOON, tzinfo=NEW_YORK).timestamp() + 7
    step = int(now // 30)
    code = auth.totp(SECRET, now)
    assert auth.totp_just_used(SECRET, code, step, at=now)
    assert not auth.totp_just_used(SECRET, code, step - 1, at=now)
    assert not auth.totp_just_used(SECRET, code, 0, at=now)
    assert not auth.totp_just_used(SECRET, "12345", step, at=now)

