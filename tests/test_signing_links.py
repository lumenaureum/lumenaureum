import json
import os
import re
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, sql

PAGE = "/signing-links"
NO_RECORD = "It can't be collected any more: this studio has no record of the link."
SIG = "sign-1700000000-" + "a" * 32 + ".las"

@pytest.fixture
def studio(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    new_session(A, "family", "booked", shoot_date=day(14))
    monkeypatch.setattr("vault.backup.sealed_backup", lambda *a, **k: ["x"])
    return A, c, tmp_path / "host"

def link(A, host, *more, plugin="esign", up=True):

    from latens_arca import signata
    i = signata.link_id("s")
    sql(A, "INSERT INTO link_owners (link_id, plugin, created) VALUES (?, ?, '2026-12-01 10:00:00')", (i, plugin))
    if up:
        (host / i).mkdir(parents=True)
        for n in ("sealed.php", "sign.php", ".htaccess", "about.bin", "agreement.bin", "index.html", *more):
            (host / i / n).write_text("x")
    return i

def host_two(tmp_path):

    from vault import web as VW
    b = tmp_path / "host2"
    b.mkdir()
    (b / ".vault-root").write_text("")
    cfg = VW.config()
    cfg["gallery_hosts_prev"] = [cfg["gallery_host"]]
    cfg["gallery_host"] = {"type": "local", "path": str(b)}
    VW.write_config(cfg)
    return b

def page(c, path=PAGE):
    return re.sub(r"\s+", " ", c.get(path, environ_base=E).get_data(as_text=True)).replace("&#39;", "'")

def check(c):
    c.post(PAGE + "/check", environ_base=E)
    return page(c)

def down(c, *ids, anyway=()):
    import jobs
    jobs.JOBS.pop("signing-links-down", None)
    r = c.post(PAGE + "/take-down", data={"link": list(ids), "anyway": list(anyway)}, environ_base=E)
    return (jobs.JOBS.get("signing-links-down") or {}).get("message") or "", re.sub(r"\s+", " ", r.get_data(as_text=True))

def dead(host, i):
    import signinglinks
    return [p.name for p in (host / i).iterdir()] == ["index.html"] and (host / i / "index.html").read_bytes() == signinglinks.GONE

def rows(text):
    return re.findall(r'id="link-(s-[\w-]+)"', text)

def purge(c, hid=1):
    import jobs
    c.post(f"/client/{hid}/delete", data={"confirm": "PURGE"}, environ_base=E)
    return jobs.JOBS[f"client-delete:{hid}"]["message"]

def reset(c, **data):
    import jobs
    c.post("/settings/reset", data=dict(confirm="RESET", **data), environ_base=E)
    return jobs.JOBS["reset"]["message"]

def away(host):
    (host / ".vault-root").rename(host / ".gone")
    return lambda: (host / ".gone").rename(host / ".vault-root")

def test_the_list_names_each_link_and_nothing_else(studio):
    A, c, host = studio
    a, b = link(A, host), link(A, host, SIG)
    link(A, host, up=False)
    d = link(A, host)
    for n in os.listdir(host / d):
        if n != "index.html":
            (host / d / n).unlink()
    (host / "g-someone-elses").mkdir()
    text = page(c)
    assert rows(text) == [a, b] or rows(text) == [b, a]
    assert text.count("Someone signed here.") == 1 and NO_RECORD in text and "Add Signatures again" not in text
    assert "the app doesn't know whose link each one is" in text and "Tue Dec 1" in text and "Last checked" in text
    assert "a folder on this computer (host)" in text

def test_a_host_that_cant_be_reached_is_named_and_what_was_seen_stays(studio):
    A, c, host = studio
    a = link(A, host)
    assert rows(page(c)) == [a]
    back = away(host)
    text = check(c)
    assert rows(text) == [a] and "seen there" in text and "a folder on this computer (host) couldn't be checked" in text
    assert "No signing link is online" not in text
    back()
    text = check(c)
    assert rows(text) == [a] and "couldn't be checked" not in text

def test_never_reached_is_never_all_clear(studio):
    A, c, host = studio
    link(A, host)
    away(host)
    text = page(c)
    assert not rows(text) and "couldn't be checked, so links there may still be online" in text and "No signing link is online" not in text
    home = page(c, "/")
    assert "Signing links may still be online: a folder on this computer (host) couldn't be checked" in home
    said = purge(c)
    assert "Signing links may still be online, theirs included" in said and "everything about it" not in said

def test_what_signatures_noted_is_listed_while_the_host_is_away(studio):

    A, c, host = studio
    a, gone = link(A, host), link(A, host, up=False)
    from plugins import gallery as G
    with A.app.app_context():
        fp = G.host_fingerprint()
    sql(A, "CREATE TABLE esign_hosted (link_id TEXT PRIMARY KEY, up INTEGER, host_id TEXT)")
    for i, up in ((a, 1), (gone, 0)):
        sql(A, "INSERT INTO esign_hosted VALUES (?, ?, ?)", (i, up, fp))
    back = away(host)
    text = page(c)
    assert rows(text) == [a] and "Your web host couldn't be reached, so a signature may be waiting here." in text and "couldn't be checked" in text
    back()
    text = check(c)
    assert rows(text) == [a] and "No signature is waiting." in text

def test_take_down_leaves_what_signatures_leaves(studio):
    A, c, host = studio
    a, b = link(A, host, "signed.bin", ".signed"), link(A, host)
    text = page(c)
    assert "Take all 2 down" in text
    said, _ = down(c, a)
    assert "1 signing link is down." in said and dead(host, a) and not dead(host, b)
    assert rows(page(c)) == [b]
    assert one(A, "SELECT action FROM audit WHERE action LIKE 'Took 1 signing link down: %'")[0].endswith(a)
    down(c, b)
    assert dead(host, b) and "No signing link is online" in page(c)

def test_a_waiting_signature_is_asked_about_once_more(studio):
    A, c, host = studio
    a, b = link(A, host, SIG), link(A, host)
    page(c)
    said, text = down(c, a, b)
    assert not said and "A signature is waiting. Delete it?" in text and "for good" in text
    assert "Take down only the other" in text and (host / a / SIG).exists() and (host / b / "sign.php").exists()
    said, _ = down(c, a, b, anyway=[a])
    assert "2 signing links are down." in said and dead(host, a) and dead(host, b)
    assert one(A, "SELECT 1 FROM audit WHERE action LIKE '%A signature nobody had collected was deleted%'")

def test_a_signature_made_after_the_page_was_drawn_is_not_deleted(studio):
    A, c, host = studio
    a, b = link(A, host), link(A, host)
    page(c)
    (host / a / SIG).write_text("signed")
    said, _ = down(c, a, b)
    assert "1 signing link is down." in said and "a signature is waiting in it" in said and dead(host, b)
    assert (host / a / SIG).read_text() == "signed" and (host / a / "sign.php").exists()
    assert "Someone signed here." in page(c)

@pytest.mark.parametrize("when", ["sign.php", "about.bin"])
def test_a_signature_made_during_the_takedown_is_not_deleted(studio, monkeypatch, when):

    A, c, host = studio
    a = link(A, host)
    page(c)
    from vault.backends import LocalBackend
    real = LocalBackend.delete

    def delete(self, name):
        if name == f"{a}/{when}":
            (host / a / SIG).write_text("signed")
        return real(self, name)
    monkeypatch.setattr(LocalBackend, "delete", delete)
    said, _ = down(c, a)
    assert "a signature is waiting in it" in said and (host / a / SIG).read_text() == "signed" and (host / a / ".htaccess").exists()
    assert (host / a / "sign.php").exists() == (when == "sign.php")
    monkeypatch.setattr(LocalBackend, "delete", real)
    assert "is down." in down(c, a, anyway=[a])[0] and dead(host, a)

def test_with_the_host_away_nothing_is_said_to_be_down(studio):
    A, c, host = studio
    a = link(A, host)
    page(c)
    back = away(host)
    said, _ = down(c, a)
    assert "may still be online" in said and "is down" not in said and rows(page(c)) == [a]
    back()
    assert "is down." in down(c, a)[0]

def test_what_the_host_keeps_is_said(studio, monkeypatch):
    A, c, host = studio
    a = link(A, host)
    page(c)
    from vault.backends import LocalBackend
    real = LocalBackend.delete
    monkeypatch.setattr(LocalBackend, "delete", lambda self, n: None if n.endswith("agreement.bin") else real(self, n))
    said, _ = down(c, a)
    assert f"couldn't be taken down. Delete this folder on your web host: {a}" in said and rows(page(c)) == [a]

@pytest.mark.parametrize("at", [0, 1, 2])
def test_one_link_that_cant_go_never_stops_the_others(studio, monkeypatch, at):
    A, c, host = studio
    ids = [link(A, host) for _ in range(3)]
    page(c)
    from vault.backends import LocalBackend
    real = LocalBackend.delete

    def delete(self, name):
        if name == f"{ids[at]}/sign.php":
            raise PermissionError("not the owner")
        return real(self, name)
    monkeypatch.setattr(LocalBackend, "delete", delete)
    said, _ = down(c, *ids)
    assert "2 signing links are down." in said and f"1 signing link couldn't be taken down. Delete this folder on your web host: {ids[at]}." in said
    assert [dead(host, i) for i in ids] == [n != at for n in range(3)] and rows(page(c)) == [ids[at]]

def test_an_earlier_host_is_looked_at_too(studio, tmp_path):
    A, c, host = studio
    a = link(A, host, SIG)
    two = host_two(tmp_path)
    b = link(A, two)
    text = page(c)
    assert set(rows(text)) == {a, b} and "(host2)" in text and "(host)" in text
    away(host)
    text = check(c)
    assert set(rows(text)) == {a, b} and "a folder on this computer (host) couldn't be checked" in text
    down(c, b)
    assert dead(two, b) and rows(page(c)) == [a]
    from vault import web as VW
    cfg = VW.config()
    cfg.pop("gallery_hosts_prev")
    VW.write_config(cfg)
    text = check(c)
    assert "no longer has the settings of a folder on this computer (host)" in text and a in text

def test_a_purge_says_what_is_online_and_never_a_name(studio):
    A, c, host = studio
    ids = [link(A, host), link(A, host, SIG), link(A, host, "signed.bin")]
    page(c)
    box = page(c, "/client/1")
    box = box[box.index('id="purge-what"'):box.index('id="confirm-del"')]
    assert "3 signing links are still online and may include theirs." in box and PAGE in box
    said = purge(c)
    assert said.startswith("Purged from this studio. 3 signing links are still online and may include theirs.")
    import jobs
    assert jobs.JOBS["client-delete:1"]["go"][0] == PAGE
    assert set(rows(page(c))) == set(ids)
    kept = one(A, "SELECT value FROM settings WHERE key='signing_links_seen'")[0]
    lines = " ".join(r[0] for r in sql_all(A, "SELECT action || note FROM audit"))
    assert "3 signing links are still online" in lines and "Hollis" not in kept + lines and "Dana" not in kept + lines

def test_one_link_is_called_it(studio):
    A, c, host = studio
    link(A, host)
    page(c)
    box = page(c, "/client/1").replace("&#39;", "'")
    assert "Signatures isn't added, so purging doesn't take it down. Take it down first:" in box
    assert purge(c).endswith("1 signing link is still online and may include theirs. Take it down here:")

def sql_all(A, q):
    con = A.connect()
    try:
        return con.execute(q).fetchall()
    finally:
        con.close()

@pytest.mark.parametrize("made", [False, True])
def test_with_none_online_a_purge_says_everything_went(studio, made):
    A, c, host = studio
    if made:
        link(A, host, up=False)
    assert purge(c).startswith("Purged the client record and everything about it.")
    assert "signing link" not in page(c, "/").lower()

@pytest.mark.parametrize("ticked", [{}, {"take_down": "1"}])
def test_a_reset_keeps_the_list_and_says_so(studio, ticked):
    A, c, host = studio
    a = link(A, host)
    page(c)
    text = page(c, "/settings?tab=system")
    assert "1 signing link is still online.</b> Signatures isn't added, so a reset doesn't take it down. It stays listed afterward:" in \
        text.replace("&#39;", "'")
    said = reset(c, **ticked)
    assert said.endswith("1 signing link is still online. It stays listed here:") and not one(A, "SELECT 1 FROM households")
    assert rows(check(c)) == [a] and "sign.php" in os.listdir(host / a)

def test_a_reset_that_never_looked_before_looks_now(studio):
    A, c, host = studio
    a = link(A, host)
    assert "1 signing link is still online." in reset(c, take_down="1") and rows(page(c)) == [a]

def test_today_says_so_until_they_are_down(studio):
    A, c, host = studio
    a = link(A, host, SIG)
    assert "signing link" not in page(c, "/")
    for fn in A.hooks.regular_check:
        fn()
    home = page(c, "/")
    assert "1 signing link is still online. A signature is waiting in it" in home and PAGE in home
    down(c, a, anyway=[a])
    assert "still online" not in page(c, "/")

def test_the_regular_check_asks_once_a_day_and_each_hour_while_one_is_away(studio, monkeypatch):
    A, c, host = studio
    asked = []
    monkeypatch.setattr(A, "_start_signing_check", lambda: asked.append(1))

    def due(ago):
        asked.clear()
        with A.app.app_context():
            seen = A._signing_seen()
            A._signing_keep(dict(seen, tried=time.time() - ago))
            A._signing_check_due()
        return bool(asked)
    with A.app.app_context():
        A._signing_check_due()
    assert not asked
    link(A, host)
    with A.app.app_context():
        A.check_signing_links()
    assert not due(7200) and due(90000)
    away(host)
    with A.app.app_context():
        A.check_signing_links()
    assert not due(60) and due(7200)

def test_a_host_known_clear_is_not_doubted_while_signatures_stays_off(studio):
    A, c, host = studio
    link(A, host, up=False)
    page(c)
    away(host)
    assert "couldn't be checked" in check(c)
    assert "signing link" not in page(c, "/").lower()
    assert "everything about it" in purge(c)

def test_a_studio_without_a_signing_link_reads_nothing_for_it(studio, monkeypatch):

    A, c, _host = studio

    def never():
        raise AssertionError("the web hosts' settings were read")
    monkeypatch.setattr(A, "_signing_hosts", never)
    for path in ("/", "/client/1", "/settings?tab=system"):
        assert c.get(path, environ_base=E).status_code == 200

def test_a_page_never_waits_for_the_host(studio, monkeypatch):
    A, c, host = studio
    a = link(A, host)
    page(c)
    from plugins import gallery as G

    def never(cfg):
        raise AssertionError("a page asked the web host")
    monkeypatch.setattr(G, "open_host", never)
    for path in (PAGE, "/", "/client/1", "/settings?tab=system"):
        page(c, path)
    assert rows(page(c)) == [a]
    seen = json.loads(one(A, "SELECT value FROM settings WHERE key='signing_links_seen'")[0])
    sql(A, "UPDATE settings SET value=? WHERE key='signing_links_seen'", (json.dumps(dict(seen, tried=0)),))
    started = []
    monkeypatch.setattr("jobs.start", lambda *a, **k: started.append(a[1]))
    assert rows(page(c)) == [a] and started == ["signing-links"]

def test_only_listed_links_can_be_taken_down(studio):
    A, c, host = studio
    other = link(A, host, plugin="ducks")
    page(c)
    assert down(c, other, "s-" + "x" * 23)[0] == "" and "sign.php" in os.listdir(host / other)

def test_online_galleries_leads_to_the_list_once_a_link_was_made(studio):
    A, c, host = studio
    assert 'id="signing-links"' not in page(c, "/setup/galleries")
    link(A, host)
    assert 'id="signing-links"' in page(c, "/setup/galleries")

def test_a_purge_deletes_signatures_rows_of_the_client_without_its_code(studio):

    A, c, _host = studio
    sql(A, "INSERT INTO households (id, name) VALUES (77, 'Casey Lee')")
    sql(A, "INSERT INTO people (id, household_id, name, role) VALUES (770, 77, 'Casey Lee', 'adult')")
    sid = one(A, "SELECT id FROM sessions")[0]
    sql(A, """CREATE TABLE esign_links (id INTEGER PRIMARY KEY, session_id INTEGER REFERENCES sessions(id) ON DELETE CASCADE,
              doc_id INTEGER, doc_kind TEXT, record TEXT, made_for TEXT, link_id TEXT)""")
    rows_ = [(1, None, 900, 1, None), (2, None, 901, 1, "{}"), (3, sid, 902, 1, None), (4, sid, 903, 1, "{}"),
             (5, None, 904, 0, None), (6, sid, 905, 0, None), (7, None, 906, None, None)]
    for i, s, did, theirs, rec in rows_:
        if theirs is not None:
            sql(A, "INSERT INTO documents (id, session_id, kind, about_person, signer) VALUES (?, ?, 'custom', ?, 'x')",
                (did, s, 770 if theirs else None))
        sql(A, "INSERT INTO esign_links VALUES (?, ?, ?, 'custom', ?, 'Casey Lee', ?)", (i, s, did, rec, f"s-{i}"))
    purge(c, 77)
    assert [r[0] for r in sql_all(A, "SELECT id FROM esign_links ORDER BY id")] == [4, 5, 6]

@pytest.mark.parametrize("lacks", ["doc_id", "doc_kind", "record", "session_id", "link_id"])
def test_a_table_of_another_version_never_stops_a_purge(studio, lacks):
    A, c, _host = studio
    cols = [n for n in ("doc_id", "doc_kind", "record", "session_id", "link_id") if n != lacks]
    sql(A, "CREATE TABLE esign_links (id INTEGER PRIMARY KEY, " + ", ".join(f"{n} TEXT" for n in cols) + ")")
    sql(A, "INSERT INTO households (id, name) VALUES (77, 'Casey Lee')")
    sql(A, "INSERT INTO people (id, household_id, name, role) VALUES (770, 77, 'Casey Lee', 'adult')")
    sql(A, "INSERT INTO documents (id, kind, about_person, signer) VALUES (900, 'custom', 770, 'Casey Lee')")
    c.post("/person/770", data={"delete": "1"}, environ_base=E)
    assert not one(A, "SELECT 1 FROM people WHERE id=770")
    assert "Purged the client record" in purge(c, 77) and not one(A, "SELECT 1 FROM households WHERE id=77")
    c.post("/session/1/delete", environ_base=E)
    assert not one(A, "SELECT 1 FROM sessions WHERE id=1")

