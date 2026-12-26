import html
import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from test_host_capabilities import E, PUBLIC, _Folder, app_env, served
from test_276_155 import _host, _setting, env
from test_settings_io import install, upload

N = "probe-1.php"

@pytest.mark.parametrize("loc", ["https://[::1/g/" + N, "http://[zz]/a", "https://example.com:99999/g/" + N])
def test_a_malformed_redirect_is_never_raised(loc):
    import hostcheck
    assert hostcheck.redirect_of("https://example.com/g/", N, 302, {"location": loc}) is None

@pytest.mark.parametrize("loc", ["https://anything@example.com/g/" + N, "https://u:secret@www.example.com/g/" + N,
                                 "https://@example.com/g/" + N])
def test_a_redirect_with_a_user_name_is_never_the_same_site(loc):
    import hostcheck
    assert hostcheck.redirect_of("https://example.com/g/", N, 302, {"location": loc}) is None
    assert hostcheck.redirect_of("https://example.com/g/", N, 302, {"location": "https://www.example.com/g/" + N})["same"]

def test_the_probe_says_a_broken_redirect_plainly(monkeypatch, tmp_path):
    import hostcheck
    monkeypatch.setattr(hostcheck, "HTTP", lambda m, u, **kw: (302, {"location": "https://[::1/g/x"}, b""))
    p = hostcheck.probe(_Folder(tmp_path), PUBLIC + "g/")
    assert p.kind == "unreachable" and p["redirect"] == dict(status=302, to="", same=False, bad=True)
    assert not list(tmp_path.glob("probe-*"))
    caps = hostcheck.capabilities(_Folder(tmp_path), PUBLIC + "g/")
    assert caps["kind"] == "unreachable" and caps["redirect"]["bad"]

@pytest.mark.real_clock("measures the age of the last host check in real seconds")
def test_the_daily_check_survives_a_broken_redirect(app_env, monkeypatch):
    A, c = app_env
    assert c.post("/setup/host-check", environ_base=E).status_code in (302, 303)
    import hostcheck

    def age():
        con = A.connect()
        caps = json.loads(con.execute("SELECT value FROM settings WHERE key='gallery_host_caps'").fetchone()[0])
        caps["checked"] = time.time() - 2 * 86400
        con.execute("UPDATE settings SET value=? WHERE key='gallery_host_caps'", (json.dumps(caps),))
        con.commit()
        con.close()

    def caps_now():
        con = A.connect()
        try:
            return json.loads(con.execute("SELECT value FROM settings WHERE key='gallery_host_caps'").fetchone()[0])
        finally:
            con.close()

    age()
    real = hostcheck.HTTP
    asked = []

    def http(m, u, **kw):
        if "/probe-" in u:
            asked.append(u)
            return 302, {"location": "https://[::1/g/" + u.rsplit("/", 1)[1]}, b""
        return real(m, u, **kw)
    monkeypatch.setattr(hostcheck, "HTTP", http)
    c.post("/gallery/sync", environ_base=E)
    caps = caps_now()
    assert len(asked) == 1 and time.time() - caps["checked"] < 600
    assert caps["now"]["kind"] == "unreachable" and caps["now"]["redirect"]["bad"]
    c.post("/gallery/sync", environ_base=E)
    assert len(asked) == 1
    today = html.unescape(c.get("/alerts", environ_base=E).get_data(as_text=True))
    assert "Your web host sent the galleries' address somewhere else at the last daily check." in today
    page = html.unescape(c.get("/setup/galleries", environ_base=E).get_data(as_text=True))
    assert "Your web host sends this address on, but not to a web address that can be used" in page
    assert "Use that address instead" not in page and "[::1" not in page

    age()
    monkeypatch.setattr(hostcheck, "probe", lambda host, base: (_ for _ in ()).throw(ValueError("Invalid IPv6 URL")))
    c.post("/gallery/sync", environ_base=E)
    caps = caps_now()
    assert caps["now"]["kind"] == "unreachable" and time.time() - caps["checked"] < 600
    assert "Your web host could not be reached at the last daily check" in html.unescape(c.get("/alerts", environ_base=E).get_data(as_text=True))

def test_a_redirect_with_a_user_name_is_not_suggested_in_settings(app_env, monkeypatch):
    import hostcheck
    A, c = app_env
    monkeypatch.setattr(hostcheck, "HTTP", lambda m, u, **kw: (
        301, {"location": "https://anything@www.example.com/g/" + u.rsplit("/", 1)[1]}, b""))
    c.post("/setup/host-check", environ_base=E)
    page = html.unescape(c.get("/setup/galleries", environ_base=E).get_data(as_text=True))
    assert "Use that address instead" not in page and "anything@" not in page
    assert "not to a web address that can be used" in page

def test_an_address_with_a_user_name_is_refused_everywhere(env, tmp_path, monkeypatch):
    import hostcheck
    assert hostcheck.address_problem("https://example.com/g/") == ""
    assert hostcheck.address_problem("https://name@example.com/g/") == hostcheck.USER_IN_ADDRESS
    assert hostcheck.address_problem("https://a:b@example.com/g/") == hostcheck.USER_IN_ADDRESS
    assert hostcheck.address_problem("https://[::1/g/")
    A, tmp = env
    c = __import__("helpers").signed_in_client(A, setup_done=False)
    r = c.post("/setup/galleries", data=_host(tmp, "https://name@example.com/g/"), environ_base=E)
    assert _setting(A, "gallery_base_url") in (None, "")
    assert "can't have a user name in it" in html.unescape(r.get_data(as_text=True))
    c2 = __import__("helpers").signed_in_client(A)
    c2.post("/settings", data=dict(gallery_base_url="https://name@example.com/g/"), environ_base=E)
    assert _setting(A, "gallery_base_url") in (None, "")
    assert "can't have a user name in it" in html.unescape(
        c2.get("/settings", environ_base=E, follow_redirects=True).get_data(as_text=True))
    c2.post("/settings", data=dict(gallery_base_url="https://example.com/g/"), environ_base=E)
    assert _setting(A, "gallery_base_url") == "https://example.com/g/"

def test_a_settings_file_with_a_user_name_in_the_address_changes_nothing(tmp_path, monkeypatch):
    A, c = install(tmp_path, "one", monkeypatch, setup_done=False)
    upload(c, {"lumen_aureum_settings": 1, "settings": {"gallery_base_url": "https://name@example.com/g/"}})
    with A.app.test_request_context():
        assert A.setting("gallery_base_url") == ""

