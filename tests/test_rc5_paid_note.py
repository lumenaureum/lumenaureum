import hashlib
import html
import json
import os
import re
import sys
import urllib.parse
from datetime import timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_plugin_license as TL
from test_300_plugin_install import E, NAME, confirm, notice
from test_seller_pickup import TITLE, keep_list, kv, lab, later, paid_entry, pid_for
from test_sellers import _put_fn

import sellers as SL

WAIT = SL.WAIT + "walkupweb:" + NAME
GO = f"/settings/plugins/buy/{NAME}/go"
DETAIL = f"/settings/plugins/catalog/{NAME}"

def get(c, path):
    return html.unescape(c.get(path, environ_base=E).get_data(as_text=True))

def press_buy(c):

    r = c.get(GO, environ_base=E)
    assert r.status_code == 303
    return urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers["Location"]).fragment)["n"][0]

def pay(host, number):

    host.files[f"/c/notes/{SL.note_name(number)}"] = b""

def check(A, host, hours=1):
    SL.check_waits(A.connect, _put_fn(A), A_CAT[0], now=later(hours).astimezone(timezone.utc))

A_CAT = [None]

@pytest.fixture
def shop(lab):
    A, c, L, host = lab
    A_CAT[0] = keep_list(A, host, [paid_entry(price_cents=9900)])
    return A, c, L, host

def state(A):
    con = A.connect()
    try:
        return SL.order_state(con, A_CAT[0], NAME)["state"]
    finally:
        con.close()

def test_the_number_is_random_and_goes_only_in_the_fragment(shop):
    A, c, _L, host = shop
    loc = c.get(GO, environ_base=E).headers["Location"]
    u = urllib.parse.urlsplit(loc)
    (n,) = urllib.parse.parse_qs(u.fragment)["n"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{32}", n) and set(urllib.parse.parse_qs(u.query)) == {"key"} and n not in u.query
    assert kv(A, WAIT)["number"] == n
    con = A.connect()
    try:
        assert n not in json.dumps([tuple(r) for r in con.execute("SELECT * FROM audit")], default=str)
    finally:
        con.close()
    assert n not in get(c, f"/settings/plugins/buy/{NAME}") and n not in get(c, "/settings/plugins")
    assert SL.note_name(n) == hashlib.sha256(b"lumen-aureum paid note v1\n" + n.encode()).hexdigest()[:32]

def test_a_note_turns_buy_into_ordered_with_nothing_asked(shop):
    A, c, _L, host = shop
    n = press_buy(c)
    check(A, host)
    assert state(A) == "" and "Did you buy it?" not in get(c, "/settings/plugins")
    pay(host, n)
    check(A, host, 1.1)
    assert state(A) == ""
    check(A, host, 2)
    assert state(A) == "ordered"
    for p in ("/settings/plugins", DETAIL):
        assert "Ordered, waiting for approval" in get(c, p) and f'id="buy-{NAME}"' not in get(c, p)
    assert f"Waiting for {TITLE} from Walk Up Web." in get(c, "/settings/plugins?tab=installed")
    asked = [r for r in host.srv.requests if "/notes/" in r["path"]]
    for r in asked:
        assert r["method"] == "GET" and not r.get("body") and n not in json.dumps(r, default=str)
        assert r["path"] == f"/c/notes/{SL.note_name(n)}"
    before = len(asked)
    check(A, host, 3)
    assert len([r for r in host.srv.requests if "/notes/" in r["path"]]) == before

def test_a_note_that_was_read_is_taken_off_the_host_and_a_failure_there_changes_nothing(shop):
    A, c, _L, host = shop
    n = press_buy(c)
    pay(host, n)
    check(A, host)
    assert state(A) == "ordered" and "number" not in kv(A, WAIT)
    (gone,) = [r for r in host.srv.requests if r["path"] == "/c/note.php"]
    assert gone["method"] == "POST" and urllib.parse.parse_qs(gone["body"].decode()) == {"n": [n], "done": ["1"]}

def test_without_a_note_nothing_nags_and_already_paid_does_what_yes_did(shop):
    A, c, _L, host = shop
    for p in ("/settings/plugins", DETAIL):
        page = get(c, p)
        assert f'id="buy-{NAME}"' in page and f'href="/settings/plugins/finish" id="paid-{NAME}"' in page
    press_buy(c)
    check(A, host)
    for p in ("/settings/plugins", DETAIL):
        page = get(c, p)
        assert f'id="buy-{NAME}"' in page and "Already paid?" in page
        assert "Did you buy it?" not in page and "Yes, I paid" not in page and "Not yet" not in page
    assert 'id="order-wait-walkupweb' not in get(c, "/settings/plugins?tab=installed")
    home = get(c, "/")
    assert "buy" not in home.lower().split("<main")[-1].split("</main")[0] and TITLE not in home
    c.post("/settings/plugins/bought/walkupweb", data=dict(paid="1"), environ_base=E)
    assert state(A) == "ordered"

def test_i_havent_paid_is_not_overruled_by_the_note_already_read(shop):
    A, c, _L, host = shop
    n = press_buy(c)
    pay(host, n)
    check(A, host)
    c.post("/settings/plugins/bought/walkupweb", data=dict(paid="0"), environ_base=E)
    check(A, host, 3)
    assert state(A) == "" and SL.looking(kv(A, WAIT))
    assert press_buy(c) != n
    c.post("/settings/plugins/bought/walkupweb", data=dict(paid="1"), environ_base=E)
    m = kv(A, WAIT)["number"]
    c.post("/settings/plugins/bought/walkupweb", data=dict(paid="0"), environ_base=E)
    pay(host, m)
    check(A, host, 5)
    assert state(A) == "ordered"

def test_the_store_reopened_for_the_same_order_keeps_its_number(shop):

    A, c, _L, host = shop
    n = press_buy(c)
    assert press_buy(c) == n == press_buy(c)
    pay(host, n)
    pay(host, n)
    check(A, host)
    assert state(A) == "ordered"

def test_a_note_for_another_studio_or_a_forged_one_says_nothing_here(shop):
    A, c, _L, host = shop
    n = press_buy(c)
    pay(host, "A" * 32)
    host.files["/c/notes/" + n] = b""
    check(A, host)
    assert state(A) == ""
    host.files[f"/c/notes/{SL.note_name(n)}"] = b"<html>a page for every address</html>"
    check(A, host, 2)
    assert state(A) == ""
    host.files[f"/c/notes/{SL.note_name(n)}"] = b"x" * 300000
    check(A, host, 3)
    assert state(A) == "" and not kv(A, WAIT)["error"]

def test_a_note_never_makes_or_finds_an_order(shop):

    A, c, L, host = shop
    n = press_buy(c)
    w = kv(A, WAIT)
    pay(host, n)
    check(A, host)
    after = kv(A, WAIT)
    assert {k for k in set(w) | set(after) if w.get(k) != after.get(k)} <= {"said", "number", "next", "checked"}
    con = A.connect()
    try:
        assert not L.kept(con, NAME) and not SL.found(con, A_CAT[0])
    finally:
        con.close()
    assert host.drops == []

def test_the_note_after_the_license_is_never_looked_for(shop):
    A, c, _L, host = shop
    n = press_buy(c)
    _m, data = TL.package()
    host.files[f"/c/pickup/{pid_for(A)}.bin"] = TL.sealed_with(A, data, TL.lic(A), seller=None)
    pay(host, n)
    check(A, host)
    assert state(A) == "ready" and not [r for r in host.srv.requests if "/notes/" in r["path"]]
    c.post("/settings/plugins/add", data=dict(confirm(A), how="pickup", seller="walkupweb", name=NAME, turn_on="1"),
           environ_base=E)
    assert kv(A, WAIT) is None
    check(A, host, 30)
    assert kv(A, WAIT) is None and not [r for r in host.srv.requests if "/notes/" in r["path"]]

@pytest.mark.parametrize("first", ["note", "number"])
def test_with_a_finished_order_in_any_order(shop, first):
    A, c, _L, host = shop
    n = press_buy(c)
    txn = "txn_01h04vsbhqc62t8hmd4z3b578c"

    def typed():
        c.post("/settings/plugins/finish", data=dict(seller="walkupweb", o=txn), environ_base=E)
    if first == "number":
        typed()
    pay(host, n)
    check(A, host)
    if first == "note":
        typed()
    check(A, host, 3)
    assert state(A) == "ordered" and len(host.drops) == 1 and kv(A, WAIT)["said"] == "yes"
    page = get(c, "/settings/plugins?tab=installed")
    assert f"Transaction ID {txn}" in page and page.count("Waiting for") == 1

def test_after_two_weeks_the_note_is_not_looked_for_and_the_line_says_it_stopped(shop):

    A, c, _L, host = shop
    n = press_buy(c)
    pay(host, n)
    check(A, host, 24 * 15)
    assert not host.srv.requests and state(A) == ""
    con = A.connect()
    con.execute("UPDATE settings SET value=? WHERE key=?", (json.dumps(dict(kv(A, WAIT), until="2020-01-01T00:00:00Z")), WAIT))
    con.commit()
    con.close()
    ended = kv(A, WAIT)
    page = get(c, "/settings/plugins?tab=installed")
    assert (f"Stopped looking for {TITLE} from Walk Up Web after two weeks. If you paid, press Look again, or use the link in "
            "your order email.") in page and "Look again</button>" in page and "I haven't paid</button>" in page
    c.post("/settings/plugins/look-again/walkupweb", data=dict(what=NAME), environ_base=E)
    assert state(A) == "ordered" and f"Waiting for {TITLE}" in get(c, "/settings/plugins?tab=installed")
    con = A.connect()
    SL._put(con, WAIT, json.dumps(ended))
    con.commit()
    con.close()
    c.post("/settings/plugins/bought/walkupweb", data=dict(paid="0", what=NAME, back="installed"), environ_base=E)
    assert 'id="order-wait-walkupweb' not in get(c, "/settings/plugins?tab=installed") and state(A) == ""
    assert press_buy(c) != n

LOOK = f"/settings/plugins/buy/{NAME}/look"

@pytest.fixture
def at(shop, monkeypatch):

    from datetime import datetime, timedelta
    base = datetime.now(timezone.utc)
    now = [base]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0].astimezone(tz) if tz else now[0].replace(tzinfo=None)
    monkeypatch.setattr(SL, "datetime", Clock)

    def go(s):
        now[0] = base + timedelta(seconds=s)
    return go

def looks(host):

    return len([r for r in host.srv.requests if "/pickup/" in r["path"]]) / 2

def look(c):
    return c.post(LOOK, environ_base=E).get_json()["changed"]

def test_coming_back_after_paying_shows_it_at_once(shop, at):
    A, c, _L, host = shop
    n = press_buy(c)
    page = get(c, "/settings/plugins")
    assert f'data-look="{LOOK}" data-look-now' in page and "data-look-now" in get(c, DETAIL)
    pay(host, n)
    at(60)
    assert look(c) is True and state(A) == "ordered"
    assert "data-look" not in get(c, "/settings/plugins").split('id="store"')[1]
    at(120)
    before = len(host.srv.requests)
    assert look(c) is True and len(host.srv.requests) == before

def test_a_page_still_offering_buy_is_told_when_the_studio_already_knows(shop, at):

    A, c, _L, host = shop
    n = press_buy(c)
    assert "data-look-now" in get(c, "/settings/plugins")
    pay(host, n)
    at(60)
    assert look(c) is True
    assert state(A) == "ordered"
    at(61)
    before = len(host.srv.requests)
    assert look(c) is True and len(host.srv.requests) == before

def test_a_license_already_there_is_found_the_same_way(shop, at):
    A, c, _L, host = shop
    press_buy(c)
    _m, data = TL.package()
    host.files[f"/c/pickup/{pid_for(A)}.bin"] = TL.sealed_with(A, data, TL.lic(A), seller=None)
    at(60)
    assert look(c) is True and state(A) == "ready"

def test_at_most_one_look_in_ten_seconds_and_for_half_an_hour(shop, at):
    A, c, _L, host = shop
    assert look(c) is False and host.srv.requests == []
    press_buy(c)
    for s, want in ((1, 1), (2, 1), (10.9, 1), (11, 2), (12, 2), (21, 3), (1800, 4), (1801, 4), (3600, 4)):
        at(s)
        look(c)
        assert looks(host) == want, s
    assert "data-look-now" not in get(c, "/settings/plugins")
    at(4000)
    press_buy(c)
    at(4001)
    look(c)
    assert looks(host) == 5
    assert c.post(LOOK, environ_base=E, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403

def test_the_look_leaves_the_half_hour_rhythm_alone_also_when_the_host_is_dead(shop, at, monkeypatch):
    import calsend
    A, c, _L, host = shop
    press_buy(c)
    con = A.connect()
    try:
        SL.check_waits(A.connect, _put_fn(A), A_CAT[0])
    finally:
        con.close()
    was = {k: kv(A, WAIT).get(k) for k in ("next", "error", "checked")}
    at(60)
    look(c)
    real = calsend.fetch
    asked = []

    def dead(*a, **k):
        asked.append(k["deadline"])
        raise calsend.SendError("no answer")
    monkeypatch.setattr(calsend, "fetch", dead)
    at(120)
    assert look(c) is False
    import time
    assert len(asked) == 1 and asked[0] - time.monotonic() <= SL.LOOK_DEADLINE
    assert {k: kv(A, WAIT).get(k) for k in was} == was and state(A) == ""
    monkeypatch.setattr(calsend, "fetch", real)
    assert SL.LOOK_DEADLINE < SL.LOOK_GAP

def test_a_slow_host_holds_neither_the_page_nor_a_save(shop, at, monkeypatch):

    import threading
    import calsend
    import locks
    A, c, _L, _host = shop
    press_buy(c)
    began, go = threading.Event(), threading.Event()

    def slow(*a, **k):
        began.set()
        go.wait(20)
        raise calsend.SendError("too slow")
    monkeypatch.setattr(calsend, "fetch", slow)
    c2 = A.app.test_client()
    with c.session_transaction() as s, c2.session_transaction() as s2:
        s2.update(dict(s))
    got = []
    t = threading.Thread(target=lambda: got.append(c2.post(LOOK, environ_base=E).get_json()))
    t.start()
    try:
        assert began.wait(10)
        assert f'id="buy-{NAME}"' in get(c, "/settings/plugins")
        assert locks.WRITES.acquire(timeout=1)
        locks.WRITES.release()
        assert c.post(LOOK, environ_base=E).get_json() == {"changed": False}
    finally:
        go.set()
        t.join(20)
    assert got == [{"changed": False}]

def test_the_look_never_keeps_a_sign_in_alive(shop):
    import auth
    A = shop[0]
    with A.app.test_request_context(LOOK, method="POST"):
        from flask import request
        assert not auth.is_activity(request)

def test_a_file_from_before_never_ends_the_wait_for_a_new_order(shop, at):

    from test_300_plugin_install import add_file
    A, c, L, host = shop
    _m, data = TL.package()
    first = TL.sealed_with(A, data, TL.lic(A, order="WUW-FIRST001"), seller=None)
    add_file(A, c, first)
    host.files[f"/c/pickup/{pid_for(A)}.bin"] = first
    n = press_buy(c)
    pay(host, n)
    check(A, host)
    w = kv(A, WAIT)
    assert w and w["said"] == "yes" and SL.looking(w)
    assert f"Waiting for {TITLE} from Walk Up Web." in get(c, "/settings/plugins?tab=installed")
    second = TL.lic(A, order="WUW-SECOND02")
    host.files[f"/c/pickup/{pid_for(A)}.bin"] = TL.sealed_with(A, data, second, seller=None)
    check(A, host, 3)
    assert kv(A, WAIT) is None
    con = A.connect()
    try:
        assert second["id"] in [x["id"] for x in L.kept(con, NAME)]
    finally:
        con.close()

def test_a_license_that_came_by_the_page_meanwhile_still_ends_it(shop, at):
    from test_300_plugin_install import add_file
    A, c, _L, host = shop
    _m, data = TL.package()
    press_buy(c)
    con = A.connect()
    con.execute("UPDATE settings SET value=json_set(value, '$.had', json('[]')) WHERE key=?", (WAIT,))
    con.commit()
    con.close()
    here = TL.sealed_with(A, data, TL.lic(A), seller=None)
    w = kv(A, WAIT)
    add_file(A, c, here)
    con = A.connect()
    SL._put(con, WAIT, json.dumps(w))
    con.commit()
    con.close()
    host.files[f"/c/pickup/{pid_for(A)}.bin"] = here
    check(A, host)
    assert kv(A, WAIT) is None

