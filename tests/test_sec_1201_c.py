import ipaddress
import io
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}
CROSS = {"Sec-Fetch-Site": "cross-site"}

def studio(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_PLUGIN_ADD", "1")
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    fresh_modules()
    import app as A
    return A, signed_in_client(A)

def sql(A, text, args=()):
    con = A.connect()
    try:
        rows = con.execute(text, args).fetchall()
        con.commit()
        return rows
    finally:
        con.close()

def notice(c):
    with c.session_transaction() as s:
        return s.get("notice") or ""

def test_the_microsoft_sign_in_address_must_be_its_own_name():
    import calsend
    for ok in ("microsoft.com", "login.microsoftonline.com", "www.microsoft.com", "LOGIN.LIVE.COM", "live.com."):
        assert calsend._ms_host(ok), ok
    for bad in ("evil-microsoft.com", "notlive.com", "microsoft.com.evil.example", "", None, "microsoftonline.co"):
        assert not calsend._ms_host(bad), bad

def test_a_plugin_link_never_reaches_this_machine_or_link_local_but_may_reach_the_lan():
    import calsend
    ok = calsend.not_this_machine
    for a in ("127.0.0.1", "::1", "169.254.169.254", "fe80::1", "0.0.0.0", "224.0.0.1", "100.100.100.200",
              "fd00:ec2::254", "240.0.0.1"):
        assert not ok(ipaddress.ip_address(a)), a
    for a in ("192.168.1.20", "10.0.0.5", "172.16.3.4", "fd12:3456::1", "93.184.216.34", "100.64.1.2"):
        assert ok(ipaddress.ip_address(a)), a

def test_history_keeps_only_scheme_host_and_path_of_a_plugin_link():
    import plugin_install as P
    assert P.link_for_history("https://user:secret@example.com:8443/p/m.json?token=abc#x") == \
        "https://example.com:8443/p/m.json"
    assert P.link_for_history("https://[fd12::1]/m.json") == "https://[fd12::1]/m.json"
    assert P.link_for_history("not a link") == "a link"

def test_a_link_to_this_machine_is_refused_at_connect(tmp_path, monkeypatch):

    import calsend
    import plugin_install as P
    from test_300_plugin_install import PUB, _serve, build
    monkeypatch.setattr(P, "PLUGIN_SIGNING_KEY", PUB)
    monkeypatch.setattr(P, "LINK_PEER_OK", None)
    m, data = build(package="sample_tool.zip")
    srv = _serve(tmp_path, {"/m.json": json.dumps(m).encode(), "/sample_tool.zip": data})
    monkeypatch.setattr(calsend, "CA_FILE", srv.cafile)
    try:
        with pytest.raises(P.Refused) as e:
            P.from_link(srv.url + "/m.json")
        assert "this machine itself" in e.value.words and srv.requests == []
    finally:
        srv.close()

def test_a_server_error_is_not_named_by_its_status(tmp_path, monkeypatch):
    import calsend
    import plugin_install as P
    from test_300_plugin_install import PUB, _serve
    monkeypatch.setattr(P, "PLUGIN_SIGNING_KEY", PUB)
    monkeypatch.setattr(P, "LINK_PEER_OK", lambda a: True)
    srv = _serve(tmp_path, {"/gone.json": (418, {}, b"")})
    monkeypatch.setattr(calsend, "CA_FILE", srv.cafile)
    try:
        with pytest.raises(P.Refused) as e:
            P.from_link(srv.url + "/gone.json")
        assert "418" not in e.value.words and "answered with an error" in e.value.words
    finally:
        srv.close()

def test_nothing_is_downloaded_before_the_password_and_the_code_is_checked_after(tmp_path, monkeypatch):
    import plugin_install as P
    from test_300_plugin_install import PUB, confirm
    monkeypatch.setattr(P, "PLUGIN_SIGNING_KEY", PUB)
    A, c = studio(tmp_path, monkeypatch)
    fetched = []

    def fake_from_link(link, taken=(), keys=None):
        fetched.append(link)
        raise P.Refused("not a plugin, for the test")
    monkeypatch.setattr(P, "from_link", fake_from_link)
    link = "https://plugins.example.com/m.json?k=secret"
    c.post("/settings/plugins/add", data=dict(how="link", link=link, current="wrong password", code="000000"),
           environ_base=E)
    assert fetched == [] and "Your current password" in notice(c)
    f = confirm(A)
    c.post("/settings/plugins/add", data=dict(f, how="link", link=link), environ_base=E)
    assert fetched == [link] and "not a plugin, for the test" in notice(c)
    with c.session_transaction() as s:
        assert "secret" not in repr(dict(s))
    page = c.get("/settings/plugins", environ_base=E).get_data(as_text=True)
    assert "plugins.example.com/m.json?k=secret" in page
    with A.app.test_request_context():
        assert A.app.config["second_factor_ok"](1, f["code"])

def test_the_link_in_history_is_cut_to_scheme_host_and_path(tmp_path, monkeypatch):
    import plugin_install as P
    from test_300_plugin_install import PUB, build, confirm
    monkeypatch.setattr(P, "PLUGIN_SIGNING_KEY", PUB)
    A, c = studio(tmp_path, monkeypatch)
    m, data = build()
    def from_link(link, taken=(), keys=None):
        got, files = P.verify_package(data, taken=taken)
        return got, data, files
    monkeypatch.setattr(P, "from_link", from_link)
    c.post("/settings/plugins/add", data=dict(confirm(A), how="link",
                                              link="https://plugins.example.com/p/m.json?token=abc"), environ_base=E)
    assert "Added sample_tool" in notice(c), notice(c)
    acts = [r[0] for r in sql(A, "SELECT action FROM audit")]
    assert "Added the plugin sample_tool 1.0.0, from https://plugins.example.com/p/m.json" in acts
    assert not [a for a in acts if "token" in a]
    rec = json.loads(sql(A, "SELECT value FROM settings WHERE key='plugin_package_sample_tool'")[0][0])
    assert rec["source"] == "https://plugins.example.com/p/m.json"

def test_an_older_signed_version_put_back_in_the_folder_never_runs(tmp_path, monkeypatch):
    import plugin_install as P
    from test_300_plugin_install import NAME, PUB, build, confirm, turn_on
    monkeypatch.setattr(P, "PLUGIN_SIGNING_KEY", PUB)
    A, c = studio(tmp_path, monkeypatch)
    c.post("/settings/plugins/add", data=dict(confirm(A), how="file", package=(io.BytesIO(build(version="1.1.0")[1]),
                                                                                "p.zip")),
           content_type="multipart/form-data", environ_base=E)
    assert "Added sample_tool 1.1.0" in notice(c), notice(c)
    turn_on(A)
    old_m, old_data = build(version="1.0.0")
    _m, files = P.verify_package(old_data)
    P.write_folder(old_m, files)
    P.set_on(NAME, True)
    monkeypatch.delenv("LA_SAMPLE_TOOL_REGISTERED", raising=False)
    fresh_modules()
    import app as A
    assert NAME not in A.LOADED and NAME in A.ADDED_WAITING
    assert "LA_SAMPLE_TOOL_REGISTERED" not in os.environ
    c = signed_in_client(A)
    assert NAME not in A.LOADED and "LA_SAMPLE_TOOL_REGISTERED" not in os.environ
    assert A.PLUGIN_ERRORS == [f"{NAME} (added): it isn't the version this studio added"]
    assert c.get("/sample-tool", environ_base=E).status_code == 404
    assert P.check_folder(NAME)[0]["version"] == "1.1.0" and A.PLUGIN_CHANGES
    fresh_modules()
    import app as A
    signed_in_client(A)
    assert NAME in A.LOADED and os.environ.get("LA_SAMPLE_TOOL_REGISTERED") == "1"

def test_a_removed_plugin_planted_back_never_runs(tmp_path, monkeypatch):
    import plugin_install as P
    from test_300_plugin_install import NAME, PUB, build
    monkeypatch.setattr(P, "PLUGIN_SIGNING_KEY", PUB)
    A, c = studio(tmp_path, monkeypatch)
    m, data = build()
    _m, files = P.verify_package(data)
    P.write_folder(m, files)
    P.set_on(NAME, True)
    monkeypatch.delenv("LA_SAMPLE_TOOL_RAN", raising=False)
    fresh_modules()
    import app as A
    signed_in_client(A)
    assert NAME not in A.LOADED and "LA_SAMPLE_TOOL_RAN" not in os.environ
    assert A.PLUGIN_ERRORS == [f"{NAME} (added): the studio has no record of adding it"]
    assert not (tmp_path / "plugins" / NAME).exists()

def test_the_year_summary_pdf_is_refused_cross_site(tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    assert "money_summary_pdf" in A.WRITING_GETS
    r = c.get("/money/summary.pdf?year=2026", environ_base=E, headers=CROSS)
    assert r.status_code == 403
    assert not sql(A, "SELECT 1 FROM audit WHERE action LIKE 'Made the year summary%'")

def test_the_tax_fill_in_waits_for_the_cross_site_check(tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    sql(A, "INSERT INTO payments (session_id, kind, amount, received) VALUES (NULL, 'payment', 10, '2026-11-01')")
    if "tax" in [r[1] for r in sql(A, "PRAGMA table_info(payments)")]:
        sql(A, "UPDATE payments SET tax=NULL")
    calls = []
    monkeypatch.setattr(A, "_fill_all_payment_taxes", lambda: calls.append(1))
    r = c.post("/settings/restart", environ_base=E, headers=CROSS)
    assert r.status_code == 403 and calls == []
    c.post("/settings/restart", environ_base=E)
    assert calls == [1]

def test_a_failed_test_notice_keeps_the_topic_server_side(tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    import locknotice
    monkeypatch.setattr(locknotice, "check", lambda server, topic: "")
    monkeypatch.setattr(locknotice, "send", lambda cfg, text, title=None: "the server refused it")
    topic = "secret-topic-9f3a"
    c.post("/security/notice", data={"act": "test", "server": "https://ntfy.example.com", "topic": topic},
           environ_base=E)
    with c.session_transaction() as s:
        assert topic not in repr(dict(s))
    page = c.get("/settings?tab=notifications", environ_base=E).get_data(as_text=True)
    assert topic in page

@pytest.fixture
def pe(tmp_path, monkeypatch):
    import prints_env as PE
    return PE.make(tmp_path, monkeypatch)

def test_an_email_of_another_client_is_only_a_suggestion(pe):
    import prints_env as PE
    con = pe.A.connect()
    hid = con.execute("INSERT INTO households (id, name) VALUES (?, 'The Other Family')",
                      (int(con.execute("SELECT COALESCE(MAX(id), 0) + 100 FROM households").fetchone()[0]),)).lastrowid
    con.execute("INSERT INTO people (household_id, name, role, email) VALUES (?, 'Pat Other', 'adult', "
                "'pat.other@example.org')", (hid,))
    con.commit()
    con.close()
    PE.send(pe, PE.payload(pe, "d" * 32, email="Pat.Other@example.org", name="Someone"))
    PE.collect(pe)
    o = PE.q(pe, "SELECT * FROM print_orders")[0]
    assert o["state"] == "unmatched" and o["contact_id"] is None
    page = pe.c.get("/prints/review", environ_base=PE.E).get_data(as_text=True)
    assert "This email is on file for Pat Other, of The Other Family (another client)" in page
    pe.c.post(f"/prints/order/{o['id']}/match_other", environ_base=PE.E)
    o = PE.q(pe, "SELECT * FROM print_orders")[0]
    pid = PE.q(pe, "SELECT id FROM people WHERE email='pat.other@example.org'")[0]["id"]
    assert o["state"] == "new" and o["contact_id"] == pid

def test_unopenable_order_files_have_a_budget_and_one_history_line(pe):
    import prints_env as PE
    from prints_env import GID
    d = pe.host / GID / "orders"
    d.mkdir(exist_ok=True)
    for i in range(25):
        (d / (f"{i:032x}" + ".las")).write_bytes(b"LAS1" + os.urandom(200))
    PE.collect(pe)
    assert not list(d.glob("*.las"))
    kept = list((pe.G.KEPT_ROOT / GID / "orders-unopened").iterdir())
    assert len(kept) == 20
    lines = [r["action"] for r in PE.q(pe, "SELECT action FROM audit WHERE action LIKE '%orders folder could not%'")]
    assert lines == ["25 files in the gallery's orders folder could not be opened and were removed from the host; "
                     "20 set aside; 5 not kept (over the 20 files or 2 MB set aside per gallery)"]

def test_prepare_for_the_lab_writes_nothing_on_a_get(pe):
    import prints_env as PE
    PE.send(pe, PE.payload(pe, "e" * 32))
    PE.collect(pe)
    o = PE.q(pe, "SELECT * FROM print_orders")[0]
    con = pe.A.connect()
    con.execute("UPDATE print_orders SET state='paid', invoice_number='INV-9' WHERE id=?", (o["id"],))
    con.commit()
    con.close()
    import shutil
    shutil.rmtree(pe.G.OUT_ROOT / PE.GID, ignore_errors=True)
    n = len(PE.q(pe, "SELECT * FROM audit"))
    pe.c.get(f"/prints/order/{o['id']}/prepare", environ_base=PE.E)
    assert PE.q(pe, "SELECT state FROM print_orders")[0]["state"] == "paid"
    assert len(PE.q(pe, "SELECT * FROM audit")) == n

