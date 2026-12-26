import base64
import os
import sys
import threading
from time import sleep as pause
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agecrypt as AC
import auth

SECRET = "JBSWY3DPEHPK3PXP"
T0 = 1_800_000_000

@pytest.fixture
def clock(monkeypatch):
    t = NS(now=float(T0))
    monkeypatch.setattr(auth, "time", NS(time=lambda: t.now))
    return t

def wrapped(data=b"the data key", password="right horse", work=2):

    import hashlib
    import hmac
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    def b64(b):
        return base64.b64encode(b).rstrip(b"=")

    def hkdf(key, salt, info):
        return HKDF(hashes.SHA256(), 32, salt=salt, info=info).derive(key)
    salt, file_key, nonce = os.urandom(16), os.urandom(16), os.urandom(16)
    key = hashlib.scrypt(password.encode(), salt=b"age-encryption.org/v1/scrypt" + salt, n=2 ** work, r=8, p=1, dklen=32)
    head = (b"age-encryption.org/v1\n-> scrypt " + b64(salt) + b" %d\n" % work
            + b64(ChaCha20Poly1305(key).encrypt(bytes(12), file_key, None)) + b"\n---")
    mac = hmac.digest(hkdf(file_key, None, b"header"), head, "sha256")
    return head + b" " + b64(mac) + b"\n" + nonce + ChaCha20Poly1305(hkdf(file_key, nonce, b"payload")).encrypt(
        bytes(11) + b"\x01", data, None)

@pytest.fixture
def here_only(monkeypatch):

    import pyrage

    def no(*_a):
        raise AssertionError("handed on to pyrage")
    monkeypatch.setattr(pyrage.passphrase, "decrypt", no)

@pytest.mark.parametrize("data", [b"", b"k", b"k" * 65520])
def test_the_app_opens_a_wrap_itself_whatever_its_size_up_to_65520_bytes(here_only, data):
    assert AC.passphrase_decrypt(wrapped(data), "right horse") == data

def test_any_changed_byte_of_a_wrap_is_refused(here_only):
    w = wrapped()
    with pytest.raises(AC.DecryptError):
        AC.passphrase_decrypt(w, "wrong horse")
    for at in (-1, -20, -(len(b"the data key") + 32)):
        bad = bytearray(w)
        bad[at] ^= 1
        with pytest.raises(AC.DecryptError):
            AC.passphrase_decrypt(bytes(bad), "right horse")
    at = w.index(b"--- ") + 4
    bad = w[:at] + (b"A" if w[at:at + 1] != b"A" else b"B") + w[at + 1:]
    with pytest.raises(AC.DecryptError, match="header was changed"):
        AC.passphrase_decrypt(bad, "right horse")

def test_a_costlier_wrap_is_left_to_pyrage(monkeypatch):
    import pyrage
    asked = []
    monkeypatch.setattr(pyrage.passphrase, "decrypt", lambda blob, pw: asked.append(pw) or b"theirs")
    monkeypatch.setattr(AC, "WORK_HERE", 3)
    assert AC.passphrase_decrypt(wrapped(work=3), "right horse") == b"the data key" and asked == []
    assert AC.passphrase_decrypt(wrapped(work=4), "right horse") == b"theirs" and asked == ["right horse"]
    assert AC.passphrase_decrypt(b"not a wrap", "x") == b"theirs"

def test_a_header_says_which_kind_of_key():
    def f(*kinds):
        return b"age-encryption.org/v1\n" + b"".join(b"-> " + k + b" abc\nbody\n" for k in kinds) + b"--- mac\n-> X25519 no\n"
    assert [AC.kind_of(f(*k)) for k in ([b"X25519"], [b"mlkem768x25519", b"odd-grease"], [b"scrypt"], [b"X25519", b"mlkem768x25519"],
                                       [b"odd"])] == ["x25519", "pq", "scrypt", "mixed", ""]
    assert AC.kind_of(b"-> X25519 a\n") == "" and AC.stanza_types(f(b"X25519", b"X25519")) == ["X25519", "X25519"]
    with pytest.raises(AC.AgeError, match="no recipient"):
        AC.encrypt(b"x", [])

def test_a_code_is_good_one_step_either_way_and_never_twice():
    def ok(step, **k):
        return auth.totp_ok(SECRET, auth.totp(SECRET, T0 + step * 30), at=T0 + 15, **k)
    now = T0 // 30
    assert [ok(s) for s in (-2, -1, 0, 1, 2)] == [None, now - 1, now, now + 1, None]
    assert ok(0, after=now) is None and ok(0, after=now - 1) == now and ok(-1, after=now) is None
    code = auth.totp(SECRET, T0)
    assert auth.totp_ok(SECRET, f"{code[:3]} {code[3:]}", at=T0) == now
    assert auth.totp_ok(SECRET, code + "0", at=T0) is None and auth.totp_ok(SECRET, code[:5], at=T0) is None
    assert auth.totp_ok(SECRET, None, at=T0) is None

def test_the_code_just_used_is_known_for_what_it_is():
    now, code = T0 // 30, auth.totp(SECRET, T0)
    assert auth.totp_just_used(SECRET, code, now, at=T0 + 45) is True
    assert auth.totp_just_used(SECRET, code, now, at=T0 + 60) is False
    assert auth.totp_just_used(SECRET, code, now - 1, at=T0) is False
    assert auth.totp_just_used(SECRET, code, None, at=T0) is False and auth.totp_just_used("", code, now, at=T0) is False

def test_wrong_codes_wait_longer_each_time_up_to_15_minutes_and_are_forgotten_in_a_day(clock, monkeypatch, tmp_path):
    st = dict(fails=[], noticed=0.0, must_change=0.0)
    monkeypatch.setattr(auth.codestate, "load", lambda: {k: (list(v) if k == "fails" else v) for k, v in st.items()})
    monkeypatch.setattr(auth.codestate, "save", st.update)
    c = auth.CodeCeiling()
    told = []
    for n in range(1, 10):
        told.append(c.fail())
        assert c.wait() == 0
    assert c.fail() is True and not any(told) and c.must_change() is True
    waits = [c.wait()]
    for _ in range(6):
        told.append(c.fail())
        waits.append(c.wait())
    assert waits == [30, 60, 120, 240, 480, 900, 900] and not any(told)
    clock.now += 899
    assert c.wait() == 1
    clock.now += 1
    assert c.wait() == 0
    clock.now = T0 + 3599
    assert c.fail() is False
    clock.now = T0 + 3600
    assert c.fail() is True
    clock.now = T0 + 24 * 3600
    assert len(c.fails) == 18
    clock.now += 1
    assert len(c.fails) == 2
    c.changed_password()
    c.ok()
    assert c.must_change() is False and c.fails == [] and c.wait() == 0

def test_the_fifth_wrong_try_locks_the_address_for_15_minutes(clock):
    t = auth.Throttle()
    for _ in range(4):
        t.fail("10.0.0.5")
    assert t.ip_blocked("10.0.0.5") is False
    t.fail("10.0.0.5")
    assert t.ip_blocked("10.0.0.5") is True and t.ip_blocked("10.0.0.6") is False
    assert t.wait_text("10.0.0.5") == "in 15 minutes"
    clock.now += 14 * 60
    assert t.ip_blocked("10.0.0.5") and t.wait_text("10.0.0.5") == "in a minute"
    clock.now += 60
    assert not t.ip_blocked("10.0.0.5")

def test_four_wrong_tries_are_forgotten_after_15_minutes(clock):
    t = auth.Throttle()
    for _ in range(4):
        t.fail("10.0.0.5")
    clock.now += 15 * 60
    t.fail("10.0.0.5")
    assert not t.ip_blocked("10.0.0.5")
    t.ok("10.0.0.5")
    assert t.ip == {} and t.near == {} and t.until == {}

def test_a_sender_gets_20_wrong_tries_an_hour(clock):
    t = auth.Throttle()
    for n in range(20):
        assert not t.ip_blocked("2001:db8::ffff")
        t.fail(f"2001:db8::{n:x}")
        clock.now += 60
    assert t.ip_blocked("2001:db8::ffff") and not t.ip_blocked("2001:db8::ffff", known=True) and not t.ip_blocked("2001:db8:0:1::1")
    assert t.wait_text("2001:db8::ffff") == "in 40 minutes" and t.wait_text("2001:db8::ffff", known=True) == "in a minute"
    clock.now = T0 + 3600
    assert t.ip_blocked("2001:db8::ffff")
    clock.now += 1
    assert not t.ip_blocked("2001:db8::ffff")
    assert len(t.take_report()) == 20 and t.take_report() == []

def test_tries_being_checked_count_as_wrong_until_they_are_done(clock):
    t = auth.Throttle()
    for _ in range(3):
        t.fail("10.0.0.5")
    with t.one_try("10.0.0.5") as a, t.one_try("10.0.0.5") as b, t.one_try("10.0.0.5") as c:
        assert (a, b, c) == ("", "", "busy")
        with t.one_try("10.0.0.6") as other:
            assert other == ""
    assert dict(t.now_checking) == {}
    with t.one_try("10.0.0.5") as again:
        assert again == ""
    t.fail("10.0.0.5")
    t.fail("10.0.0.5")
    with t.one_try("10.0.0.5") as locked:
        assert locked == "slow"

def test_two_password_checks_at_once_and_the_owner_waits_for_the_next(clock):
    c = auth.Checks(2)
    assert c.acquire() and c.acquire() and c.acquire() is False
    assert c.acquire(wait=0.01) is False and c.waiting == 0
    got = []
    t = threading.Thread(target=lambda: got.append(c.acquire(wait=20)))
    t.start()
    for _ in range(1000):
        if c.waiting:
            break
        pause(0.01)
    c.release()
    t.join(20)
    assert got == [True] and c.running == 2 and c.acquire() is False
    c.release()
    assert c.acquire() is True

def test_senders():
    assert auth.sender("::ffff:10.0.0.5") == "10.0.0.5" == auth.exact("::ffff:10.0.0.5")
    assert auth.sender("fe80::1%eth0") == "fe80::/64" and auth.exact("fe80::1%eth0") == "fe80::1"
    assert auth.sender(None) == "" == auth.exact(None) and auth.sender("client") == "client" == auth.exact("client")

def test_what_counts_as_the_owner_doing_something(clock):
    def did(method="GET", endpoint="today", **h):
        return auth.is_activity(NS(method=method, endpoint=endpoint, headers={k.replace("_", "-"): v for k, v in h.items()}))
    assert did() is True and did("POST") is True and did(Sec_Fetch_Mode="navigate") is True
    assert did(Sec_Fetch_Mode="cors") is False and did(X_LA_Background="1") is False and did("POST", Sec_Fetch_Mode="cors") is True
    assert did("POST", endpoint="idle_left") is False
    auth.LAST_SEEN["edge"] = T0 - 100.0
    assert auth.idle_left("edge", 900) == 800 and auth.idle_left("edge", 900, now=T0 + 800) == 0 and auth.idle_left("none", 900) == 900
    del auth.LAST_SEEN["edge"]

def test_password_rules_at_their_edges():
    good = "ornate walrus piano"
    assert auth.password_problem(good) is None and auth.password_problem(None)
    assert auth.password_problem("qwzx vbnm rtyp k") is None and "at least" in auth.password_problem("qwzx vbnm rtyp")
    assert "repeats" in auth.password_problem("walruswalruswalrus") and "repeats" in auth.password_problem("abcdabcddcbaabca")
    assert auth.password_problem(good, email="wal@x.org").startswith("Don't use your email")
    assert auth.password_problem(good, email="wa@x.org") is None
    assert auth.password_problem(good, studio="Pian").startswith("Don't use your studio") and auth.password_problem(good, studio="Pia") is None
    assert auth.name_in_password("", "Piano") is False

CHARS = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"

def bech32(hrp, groups):

    def polymod(vals):
        chk = 1
        for v in vals:
            top, chk = chk >> 25, (chk & 0x1ffffff) << 5 ^ v
            for i, g in enumerate((0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3)):
                chk ^= g if top >> i & 1 else 0
        return chk
    head = [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]
    m = polymod(head + groups + [0] * 6) ^ 1
    return hrp + "1" + "".join(CHARS[g] for g in groups + [m >> 5 * (5 - i) & 31 for i in range(6)])

def groups_of(data):
    bits = "".join(f"{b:08b}" for b in data)
    bits += "0" * (-len(bits) % 5)
    return [int(bits[i:i + 5], 2) for i in range(0, len(bits), 5)]

def test_a_typed_key_is_read_only_when_it_is_whole():
    for n in (0, 1, 2, 3, 4, 5, 31, 32, 33):
        data = bytes((i * 37 + 129) % 256 for i in range(n))
        t = bech32("age", groups_of(data))
        assert AC._bech32_data(t, "age") == data == AC._bech32_data(t.upper(), "age"), n
        assert AC._bech32_data(t[:-1] + CHARS[CHARS.index(t[-1]) ^ 1], "age") is None and AC._bech32_data(t, "agf") is None
        assert AC._bech32_data(t[:-1] + "b", "age") is None and AC._bech32_data("A" + t[1:], "age") is None
        assert (AC._classic_public(t) == t) is (n == 32)
    g = groups_of(b"\x80")
    for bad in ([g[0], g[1] | 1], [g[0], g[1] | 2], g + [0], [0], g[:1]):
        assert AC._bech32_data(bech32("age", bad), "age") is None, bad
    assert AC._bech32_data(bech32("", groups_of(b"ab")), "") is None and AC._bech32_data("age1" + "q" * 5, "age") is None and AC._bech32_data("", "") is None

def test_keys_already_read_are_taken_as_they_are():
    secret, pub = AC.generate_classic()
    ident, rec = AC.parse_identity(secret), AC.parse_recipient(pub)
    assert AC.parse_identity(ident) is ident and AC.parse_recipient(rec) is rec and AC.check_recipient(pub).text == pub
    for bad in ("", None, secret[:-1], "AGE-SECRET-KEY-2" + secret[16:]):
        with pytest.raises(AC.AgeError):
            AC.parse_identity(bad)
    for kinds, words in (([b"scrypt"], "sealed with a password"), ([b"X25519", b"mlkem768x25519"], "both kinds of key"), ([b"odd"], "not an age file")):
        blob = b"age-encryption.org/v1\n" + b"".join(b"-> " + k + b" abc\nbody\n" for k in kinds) + b"--- mac\n"
        with pytest.raises(AC.DecryptError, match=words):
            AC.decrypt(blob, [ident])

def test_the_floor_and_the_pinned_program_answer_yes_or_no(monkeypatch, tmp_path):
    for fn, says in ((lambda: True, True), (lambda: None, False), (lambda: 1 / 0, False)):
        monkeypatch.setattr(AC, "_FLOOR", [fn])
        assert AC.classical_refused() is says
        with AC.classic_allowed():
            assert AC.classical_refused() is False
    assert AC.verified_dir(tmp_path) is False and AC.verified_dir(AC.bin_dir()) is True
    (tmp_path / "age").write_bytes(b"x")
    (tmp_path / "age-keygen").write_bytes(b"x")
    assert AC.verified_dir(tmp_path) is False

def test_the_codes_are_the_standards_own():

    key = base64.b32encode(b"12345678901234567890").decode()
    assert [auth.totp(key, t) for t in (59, 1111111109, 1234567890, 2000000000)] == ["287082", "081804", "005924", "279037"]
    short = base64.b32encode(b"1234567").decode().rstrip("=")
    assert auth.totp(short, 59) == auth.totp(short + "====", 59) == auth.totp(short.lower(), 59)
    now, nxt = T0 // 30, auth.totp(SECRET, T0 + 30)
    assert auth.totp_just_used(SECRET, nxt, now + 1, at=T0) is True and auth.totp_just_used(SECRET, nxt[:5], now + 1, at=T0) is False
    assert auth.totp_just_used(None, nxt, now + 1, at=T0) is False

def test_the_command_lines_second_factor(monkeypatch):
    import sqlite3
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE audit (at, action, who)")
    seen = NS(wait=0, right=False, tell=False, log=[])

    class Ceiling:
        fails = [1] * 10

        def wait(self):
            return seen.wait

        def ok(self):
            seen.log.append("ok")

        def fail(self):
            seen.log.append("fail")
            return seen.tell
    monkeypatch.setattr(auth, "CodeCeiling", Ceiling)
    monkeypatch.setattr(auth, "_second_factor_cli", lambda c, code: seen.log.append(code) or seen.right)
    monkeypatch.setattr(auth, "send_code_notice", lambda n: seen.log.append(n))
    assert auth.second_factor_ok(con, "") is False and seen.log == []
    seen.wait = 5
    assert auth.second_factor_ok(con, "123456") is False and seen.log == []
    seen.wait = 0
    assert auth.second_factor_ok(con, "123456") is False and seen.log == ["123456", "fail"]
    seen.right = True
    assert auth.second_factor_ok(con, "123456") is True and seen.log[2:] == ["123456", "ok"]
    seen.right, seen.tell = False, True
    assert auth.second_factor_ok(con, "1") is False and seen.log[-1] == 10
    assert [r[0].startswith("Security: ") for r in con.execute("SELECT action FROM audit")] == [True]

def test_what_is_remembered_of_wrong_tries_is_dropped_in_time(clock):
    t = auth.Throttle()
    t.MAX_TRACKED = 3
    for n in range(4):
        t.fail(f"10.0.0.{n}")
    assert len(t.ip) == 4 and len(t.near) == 4
    t.fail("10.0.0.9")
    assert len(t.ip) == 4 and "10.0.0.0" not in t.near
    clock.now += 15 * 60 - 1
    t._sweep()
    assert "10.0.0.9" in t.near
    clock.now += 1
    t._sweep()
    assert t.near == {}
    for _ in range(5):
        t.fail("10.0.0.7")
    assert "10.0.0.7" in t.until
    clock.now += 15 * 60 + 1
    t._sweep()
    assert t.until == {}

def test_tries_count_against_the_whole_network_unless_the_browser_is_known(clock):
    t = auth.Throttle()
    for n in range(19):
        t.fail(f"2001:db8::{n:x}")
    with t.one_try("2001:db8::aaaa") as a, t.one_try("2001:db8::bbbb") as b, t.one_try("2001:db8::cccc", known=True) as c:
        assert (a, b, c) == ("", "busy", "")
    t = auth.Throttle()
    for _ in range(4):
        t.fail("10.0.0.5")
    clock.now += 15 * 60
    with t.one_try("10.0.0.5") as a, t.one_try("10.0.0.5") as b:
        assert (a, b) == ("", "")

def settings_db(**kw):
    import sqlite3
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("CREATE TABLE users (created TEXT)")
    con.executemany("INSERT INTO settings VALUES (?,?)", kw.items())
    return con

def test_a_new_master_key_waiting():
    import json
    due = "2026-06-19T16:00:00+00:00"
    p = auth.master_pending(settings_db(master_pending=json.dumps(dict(pub="age1", due=due))))
    assert p["pub"] == "age1" and p["due"] == due and p["when"] == auth.when_text(p["due_at"])
    for bad in ("", "null", "[]", "x", json.dumps(dict(pub="", due=due)), json.dumps(dict(due=due)), json.dumps(dict(pub="age1")), json.dumps(dict(pub="a", due="x"))):
        assert auth.master_pending(settings_db(master_pending=bad)) is None, bad
    assert auth.master_pending(settings_db()) is None

def test_when_the_master_key_is_asked_to_be_checked(monkeypatch):
    from datetime import date
    today = date(2026, 6, 17)

    def due(made=None, **kw):
        con = settings_db(**kw)
        if made:
            con.execute("INSERT INTO users VALUES (?)", (made,))
        return auth.master_check_due(con, today)
    monkeypatch.setattr(auth.datakey, "exists", lambda: True)
    assert [due(made) for made in (None, "2026-06-10 09:00:00", "2026-06-11 09:00:00")] == [True, True, False]
    assert [due(master_checked=d) for d in ("2026-03-19", "2026-03-20")] == [True, False]
    assert [due(master_checked="2026-01-01", master_check_later=d) for d in ("2026-06-17", "2026-06-18")] == [True, False]
    monkeypatch.setattr(auth.datakey, "exists", lambda: False)
    assert due() is False

def test_common_passwords_however_they_are_dressed(monkeypatch):
    monkeypatch.setattr(auth, "common_passwords", lambda: frozenset(["correct horse battery", "ilovemydogverymuch"]))
    for pw in ("Correct Horse Battery", "I love my dog very much", "12ILoveMyDogVeryMuch!!"):
        assert "most commonly used" in auth.password_problem(pw), pw
    assert auth.password_problem("2026 1234 5678 !!") is None
    assert auth.password_problem("aabbccddeabcdeac") is None and "repeats" in auth.password_problem("aabbccddabcdaacd")

def test_a_third_password_check_is_turned_away_and_the_place_is_given_back(monkeypatch):
    c = auth.Checks(1)
    monkeypatch.setattr(auth, "SCRYPT_SLOTS", c)
    monkeypatch.setattr(auth.datakey, "unwrap_password", lambda pw: pw.encode())
    assert auth.unwrap_password_limited("pw") == b"pw" and c.running == 0
    c.acquire()
    with pytest.raises(auth.Busy):
        auth.unwrap_password_limited("pw")
    assert c.running == 1
    c.waiting, c.most = 1, 2
    assert c.acquire() is False

def test_wrong_tries_spread_over_the_15_minutes_count_together(clock):
    t = auth.Throttle()
    for _ in range(4):
        t.fail("10.0.0.5")
        clock.now += 4 * 60
    clock.now -= 2 * 60
    with t.one_try("10.0.0.5") as a, t.one_try("10.0.0.5") as b:
        assert (a, b) == ("", "busy")
    t.fail("10.0.0.5")
    assert t.ip_blocked("10.0.0.5")

