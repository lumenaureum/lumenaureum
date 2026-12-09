import json
import os
import re
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import TEST_PASSWORD, fresh_code, fresh_modules, made_up_addresses_are_clients, signed_in_client
from test_auth import PW, claim, client, finish_setup, restart
from test_vault_command_line import RECOVERY, _owner, _run, install

E = {"REMOTE_ADDR": "127.0.0.1"}
OWNER_TOTP = "JBSWY3DPEHPK3PXP"
NEW_PW = "a brand new river stone password"

@pytest.fixture(autouse=True)
def _made_up_addresses(monkeypatch):
    made_up_addresses_are_clients(monkeypatch)

def _clock(monkeypatch):

    T = [time.time()]
    monkeypatch.setattr(time, "time", lambda: T[0])
    return T

def _state_file():
    import datakey
    return datakey.KEYRING.parent / "code-ceiling.json"

@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    return A, signed_in_client(A)

def test_the_ceiling_keeps_its_counts_across_a_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    fresh_modules()
    import auth
    T = _clock(monkeypatch)
    cc = auth.CodeCeiling()
    told = [cc.fail() for _ in range(10)]
    assert told == [False] * 9 + [True] and cc.wait() == 30
    fresh_modules()
    import auth as auth2
    assert auth2 is not auth
    cc2 = auth2.CodeCeiling()
    assert len(cc2.fails) == 10 and cc2.wait() == 30
    T[0] += 31
    assert cc2.fail() is False
    assert cc2.wait() == 60
    data = json.loads(_state_file().read_text())
    assert set(data) <= {"fails", "noticed", "must_change"}
    assert all(isinstance(v, (int, float)) for v in data["fails"])
    assert oct(os.stat(_state_file()).st_mode & 0o777) == "0o600"
    assert not [p for p in _state_file().parent.iterdir() if p.name.endswith(".tmp")]

def test_the_state_file_is_bounded_and_a_damaged_one_is_not_a_way_around_it(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    fresh_modules()
    import auth
    _clock(monkeypatch)
    cc = auth.CodeCeiling()
    for _ in range(700):
        cc.fail()
    assert len(_state_file().read_bytes()) < 64 * 1024
    assert cc.wait() == auth.CODE_MAX_WAIT
    _state_file().write_text("{not json")
    assert auth.CodeCeiling().wait() == 0
    _state_file().write_text(json.dumps({"fails": ["x", None, 1e30], "noticed": "y", "must_change": []}))
    assert auth.CodeCeiling().wait() == 0 and not auth.CodeCeiling().must_change()

_COUNTER = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
import auth
go = sys.argv[2]
while not os.path.exists(go):
    time.sleep(0.005)
cc = auth.CodeCeiling()
for _ in range(int(sys.argv[3])):
    cc.fail()
"""

@pytest.mark.real_clock("two app processes (the web app and the command line) count at once; a subprocess is not pinned")
def test_two_processes_counting_at_once_lose_no_wrong_code(tmp_path, monkeypatch):

    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    go = tmp_path / "go"
    n = 150
    procs = [subprocess.Popen([sys.executable, "-c", _COUNTER, ROOT, str(go), str(n)], env=dict(os.environ))
             for _ in range(2)]
    time.sleep(1.0)
    go.write_text("")
    for p in procs:
        assert p.wait(120) == 0
    fresh_modules()
    import auth
    assert len(auth.CodeCeiling().fails) == 2 * n

def test_security_plugins_and_restore_count_against_the_same_ceiling(studio, monkeypatch):
    A, c = studio
    import auth
    import plugin_install as P_
    restore = A._restore
    T = _clock(monkeypatch)
    cc = auth.CodeCeiling()
    ips = iter(f"10.0.{i}.1" for i in range(100))
    for _ in range(3):
        r = c.post("/security", data=dict(act="newmaster", current=TEST_PASSWORD, code="000000"),
                   environ_base={"REMOTE_ADDR": next(ips)})
        assert "two-factor code didn&#39;t work" in r.get_data(as_text=True).replace("&#x27;", "&#39;")
    assert len(cc.fails) == 3
    monkeypatch.setitem(A.ADDED, "demo", dict(version="1.0.0", endpoints=[]))
    for _ in range(3):
        c.post("/settings/plugins/remove", data=dict(name="demo", current=TEST_PASSWORD, code="000000"),
               environ_base={"REMOTE_ADDR": next(ips)})
    assert len(cc.fails) == 6
    for _ in range(4):
        restore.PENDING["t"] = dict(id="i1", stage="", key=b"", label="a backup", checked="", then={}, now={},
                                    down=[], marked=[], gone_photos=0, gone_other=0, at=time.time(), fresh=False,
                                    faces=False, older_key=False, rotate=False, waiting=None)
        with c.session_transaction() as s:
            s["restore_tok"] = "t"
        r = c.post("/vault/restore", data=dict(go="restore", password=TEST_PASSWORD, code="000000"),
                   environ_base={"REMOTE_ADDR": next(ips)})
        assert r.status_code == 400 and "two-factor code didn" in r.get_data(as_text=True)
    assert len(cc.fails) == 10 and cc.wait() == 30
    r = c.post("/security", data=dict(act="newmaster", current=TEST_PASSWORD, code=fresh_code(A)), environ_base=E)
    assert b"Too many wrong two-factor codes" in r.data and not auth.NEWKEY
    assert A.app.config["second_factor_ok"](1, fresh_code(A)) is False
    T[0] += 31
    r = c.post("/security", data=dict(act="newmaster", current=TEST_PASSWORD, code=fresh_code(A)), environ_base=E)
    assert r.location.endswith("/security/new-master-key")
    assert not cc.fails

def test_the_command_line_counts_and_waits_on_the_same_ceiling(install, monkeypatch):
    A, cli, datakey, secret, store = install
    import auth
    T = _clock(monkeypatch)
    datakey.set_unlocked(datakey.unwrap_password(TEST_PASSWORD))
    con = A.connect()
    _owner(con)
    con.close()
    datakey.lock()
    answers = {"code": "000000"}
    monkeypatch.setattr(cli.getpass, "getpass",
                        lambda prompt="": answers["code"] if "two-factor" in prompt.lower() else TEST_PASSWORD)
    for _ in range(10):
        with pytest.raises(SystemExit) as e:
            _run(cli, ["remove-archive", "session/none.las"])
        assert "isn't the two-factor code" in str(e.value)
        datakey.lock()
    assert len(auth.CodeCeiling().fails) == 10
    answers["code"] = RECOVERY[0]
    with pytest.raises(SystemExit) as e:
        _run(cli, ["remove-archive", "session/none.las"])
    assert "Too many wrong two-factor codes" in str(e.value)
    datakey.set_unlocked(datakey.unwrap_password(TEST_PASSWORD))
    con = A.connect()
    try:
        assert len(json.loads(con.execute("SELECT recovery FROM users WHERE id=1").fetchone()[0])) == 3
    finally:
        con.close()
    datakey.lock()
    T[0] += 31
    with pytest.raises(SystemExit) as e:
        _run(cli, ["remove-archive", "session/none.las"])
    assert "two-factor" not in str(e.value)
    assert not auth.CodeCeiling().fails

def test_the_notice_says_the_password_has_likely_been_compromised():
    import auth
    text = auth.code_notice_text(10)
    assert "10 wrong two-factor codes" in text and "http" not in text
    assert "your password has likely been compromised" in text.lower()
    assert "change it" in text.lower()

def _attempt(c, code, ip, pw=PW):
    env = {"REMOTE_ADDR": ip}
    c.post("/login", data=dict(email="owner@example.com", password=pw), environ_base=env)
    return c.post("/login/2fa", data=dict(code=code), environ_base=env)

def test_after_the_notice_the_next_sign_in_asks_for_a_new_password_first(client, monkeypatch):
    A, c = client
    freeze_clock(monkeypatch)
    secret, _, _ = claim(c, A)
    finish_setup(A)
    A, c = restart()
    auth_ = sys.modules["auth"]
    T = _clock(monkeypatch)
    import locknotice
    sent = []
    monkeypatch.setattr(locknotice, "read_config", lambda: {"server": "https://ntfy.example.com", "topic": "t1"})
    monkeypatch.setattr(locknotice, "_post", lambda url, body, headers: sent.append(body.decode()))
    for i in range(10):
        _attempt(c, "000000", f"10.0.{i}.1")
        T[0] += 1
    t_ = A.app.config.get("code_notice_thread")
    if t_ is not None:
        t_.join(10)
    assert len(sent) == 1 and "likely been compromised" in sent[0]
    assert auth_.CodeCeiling().must_change()
    A, c = restart()
    auth_ = sys.modules["auth"]
    T[0] += 31
    r = _attempt(c, auth_.totp(secret, at=T[0]), "10.1.0.1")
    assert r.status_code == 302 and "/security" in r.location
    assert "/security" in c.get("/", environ_base=E).location
    page = c.get("/security", environ_base=E).get_data(as_text=True)
    assert "likely been compromised" in re.sub(r"\s+", " ", page)
    assert auth_.CodeCeiling().must_change()
    r = c.post("/security", data=dict(act="password", current=PW, password=NEW_PW, password2=NEW_PW), environ_base=E)
    assert b"Password changed" in r.data
    assert not auth_.CodeCeiling().must_change()
    assert c.get("/", environ_base=E).status_code != 302 or "/security" not in c.get("/", environ_base=E).location
    c.post("/logout", environ_base=E)
    T[0] += 60
    r = _attempt(c, auth_.totp(secret, at=T[0]), "10.1.0.2", pw=NEW_PW)
    assert r.status_code == 302 and "/security" not in r.location

def test_the_forced_page_still_lets_the_owner_sign_out(client, monkeypatch):
    A, c = client
    freeze_clock(monkeypatch)
    secret, _, _ = claim(c, A)
    finish_setup(A)
    A, c = restart()
    auth_ = sys.modules["auth"]
    T = _clock(monkeypatch)
    for _ in range(10):
        auth_.CodeCeiling().fail()
    assert auth_.CodeCeiling().must_change()
    T[0] += 31
    r = _attempt(c, auth_.totp(secret, at=T[0]), "10.1.0.1")
    assert "/security" in r.location
    r = c.post("/logout", environ_base=E)
    assert r.status_code == 302 and "/login" in r.location
    assert "/login" in c.get("/", environ_base=E).location

