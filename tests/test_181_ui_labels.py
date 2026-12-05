import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client
from test_auth import E, PW, claim, finish_setup, restart, sign_in

STRONG = "maple lantern quiet harbor river"
LINK = 'href="/security/master-upgrade"'

def test_350_calendar_link_subtitles_match_the_redacted_feed():
    import settings_registry as R
    pages = {p["id"]: p for sec in R.GROUPS for p in sec["pages"]}
    for pid in ("calendar", "calsend"):
        what = pages[pid]["what"]
        assert '"Session"' in what and "day, start time, and length" in what, what
        assert "type" not in what.lower(), what

@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    for k, v in (("CRM_PHOTOS_DIR", "photos"), ("CRM_DATA_DIR", "data")):
        monkeypatch.setenv(k, str(tmp_path / v))
    (tmp_path / "data").mkdir()
    fresh_modules()
    import app as A
    return A, signed_in_client(A)

def _set(A, key, value):
    con = A.connect()
    try:
        con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value))
        con.commit()
    finally:
        con.close()

def test_352_link_absent_when_the_upgrade_is_done_and_nothing_waits(studio):
    A, c = studio
    body = c.get("/security", environ_base=E).get_data(as_text=True)
    assert "Upgrading your master key" not in body and LINK not in body

def test_352_link_present_while_the_old_key_is_still_wanted(studio):
    A, c = studio
    _set(A, "pq_left", "2")
    body = c.get("/security", environ_base=E).get_data(as_text=True)
    assert LINK in body and "Upgrading your master key" in body
    assert c.get("/security/master-upgrade", environ_base=E).status_code == 200
    _set(A, "pq_left", "0")
    _set(A, "pq_backups_left", "3")
    assert LINK in c.get("/security", environ_base=E).get_data(as_text=True)
    _set(A, "pq_backups_left", "0")
    assert LINK not in c.get("/security", environ_base=E).get_data(as_text=True)

@pytest.mark.real_clock("makes sign-in codes from the real time the app checks them against")
def test_352_link_present_before_the_upgrade_and_reaches_the_page_without_a_loop(tmp_path, monkeypatch):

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
    body = c.get("/security", environ_base=E).get_data(as_text=True)
    assert LINK not in body
    r = c.post("/security", data=dict(act="password", current="old 12 chars", password=STRONG, password2=STRONG),
               environ_base=E)
    body = r.get_data(as_text=True)
    assert "Password changed." in body and LINK in body and "Upgrading your master key" in body
    href = re.search(r'href="(/security/master-upgrade)"', body).group(1)
    r = c.get(href, environ_base=E)
    assert r.status_code == 200, (r.status_code, r.headers.get("Location"))

