import json
import os
import sys
import urllib.parse
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_sellers_check_edges import (
    NOW, SID, a_link, calsend, cat, con, entry, host, install, L, lic, linked, note, P, plugin_file, put, SELLER_KEY, SL, STUDIO, studiokey)

def look(con, now=NOW, catalog=None, **kw):
    return SL.check_wait(lambda: con, put(con), catalog or cat(), SID, now, **kw)

def pickup(plugin=""):
    return SL.pickup_address(entry(), SL.pickup_id(SELLER_KEY, STUDIO, plugin))

OWN, NEWEST = pickup("beta"), pickup()
TXN = "txn_01h04vsbhqc62t8hmd4z3b578c"

def wait(con, what="beta"):
    return SL.waits(con).get((SID, what))

def sells(*names):
    return dict(cat(), plugins=[dict(name=n, price="paid", seller=SID) for n in names])

def note_url(number):
    return f"https://lumenaureum.org/c/notes/{SL.note_name(number)}"

def urls(host):
    return [q.url for q in host.asked]

def said(con, w, m=("beta", "1.0.0"), license=None, have=None, **extra):
    return SL.answers(con, w, dict(name=m[0], version=m[1]), dict(extra, license=license), have or {})

def test_only_the_order_waited_for_answers_the_wait(con, host):
    paid, trial, here = lic(), lic(kind="trial", limit="5"), dict(beta="1.0.0")
    w = dict(plugin="beta", had=[])
    assert said(con, w, license=paid) == "new" and said(con, w) == "" and said(con, w, license="x") == ""
    assert said(con, dict(plugin="gamma"), license=paid) == "" and said(con, w, license=lic(studio="0" * 16)) == ""
    by_number = dict(order="txn_abc")
    assert said(con, by_number, license=paid) == "" and said(con, by_number, license=paid, orders=["x", 5, "TXN_ABC"]) == "new"
    assert said(con, dict(order="la-1"), license=paid) == "new" and said(con, dict(order="la-1"), license=paid, orders=["x"]) == "new"
    assert said(con, {}, license=paid) == "new" and said(con, {}, license=trial) == ""
    L.keep(con, "beta", trial)
    assert said(con, dict(plugin="beta"), license=trial, have=here) == "" and said(con, w, license=paid) == "new"
    L.keep(con, "beta", paid)
    assert said(con, w, license=paid, have=here) == "here" and said(con, w, license=paid, have=dict(beta="1.1.0")) == "here"
    for have in ({}, dict(beta="0.9.0"), dict(beta="old")):
        assert said(con, w, license=paid, have=have) == "new" == said(con, dict(order="la-1"), license=paid, have=have), have
        assert said(con, dict(plugin="beta"), license=paid, have=have) == "" == said(con, {}, license=paid, have=have), have
    assert said(con, w, license=trial, have=here) == "" and said(con, {}, license=paid, have=here) == ""
    assert said(con, dict(w, had=[paid["id"]]), license=paid, have=here) == ""

def test_what_was_here_before_the_order_is_noted_once(con, host):
    old = lic()
    L.keep(con, "beta", old)
    assert SL.start_waiting(con, SID, "beta", now=NOW) is True
    assert wait(con)["had"] == [old["id"]] and wait(con)["since"] == SL.now_iso(NOW)
    L.keep(con, "beta", lic(order="LA-2"))
    SL.start_waiting(con, SID, "beta", now=NOW + timedelta(days=1))
    assert wait(con)["had"] == [old["id"]] and wait(con)["since"] == SL.now_iso(NOW)
    assert wait(con)["until"] == SL.now_iso(NOW + timedelta(days=15))
    SL.start_waiting(con, SID, order=TXN, now=NOW)
    w = wait(con, "#" + TXN.upper())
    assert (w["plugin"], w["order"], w["said"]) == ("", TXN, "yes") and "had" not in w and "said" not in wait(con)

def test_the_order_is_found_offered_and_downloaded_again_on_the_press(con, host):
    SL.start_waiting(con, SID, "beta", now=NOW)
    assert look(con) == "none" and look(con, NOW + timedelta(minutes=28)) is None and urls(host) == [OWN, NEWEST]
    host.answers[OWN] = (200, {}, plugin_file(license=lic(), orders=["txn_abc"]))
    t = NOW + timedelta(minutes=29)
    assert SL.check_waits(lambda: con, put(con), cat(), t) == {SID: "found"} and SL.check_waits(lambda: con, put(con), dict(sellers=[]), t) == {}
    assert SL.found(con, cat()) == [dict(seller=SID, name="beta", version="1.0.0", title="beta")]
    assert L.best(con, "beta")["order"] == "LA-1" and SL.order_name(con, "LA-1") == "txn_abc" and note(con) == "arrived"
    assert wait(con)["since"] == SL.now_iso(NOW) and look(con, NOW + timedelta(days=1)) is None
    keys = P.studio_keys(con)

    def get(name="beta", sid=SID, catalog=None):
        extra = {}
        m, data, files = SL.fetch_pickup(con, catalog or cat(), sid, name, keys, extra=extra)
        return m["name"], m["version"], data[:2], list(files), extra["orders"]
    want = ("beta", "1.0.0", b"PK", ["beta.py"], ["txn_abc"])
    assert get() == want and host.asked[-1].url == OWN and 80 < host.asked[-1].left <= 90
    assert SL.fetch_pickup(con, cat(), SID, "beta", keys)[0]["name"] == "beta"

    def refused(words, **kw):
        with pytest.raises(P.Refused) as e:
            get(**kw)
        assert words in e.value.words
    n = len(host.asked)
    refused(SL.NOT_ON_PAGE, name="gamma")
    refused(SL.NOT_ON_PAGE, sid="nobody")
    refused(SL.NOT_ON_PAGE, catalog=dict(sellers=[]))
    assert len(host.asked) == n
    good = host.answers.pop(OWN)
    refused(SL.NOT_ON_PAGE)
    for got in (plugin_file(version="1.0.1"), plugin_file("gamma"), b"PK plain"):
        host.answers[OWN] = (200, {}, got)
        host.answers.pop(NEWEST, None)
        refused(SL.NOT_NAMED)
        host.answers[NEWEST] = good
        assert get() == want
    host.answers[OWN] = calsend.SendError("no answer")
    refused("couldn't be downloaded: the seller's host couldn't be reached: no answer. Nothing was added.")

def test_a_plugin_already_here_takes_its_license_and_the_sellers_new_link(linked, host):
    new = a_link(lid="p-" + "B" * 23)
    SL.start_waiting(linked, SID, "beta", now=NOW)
    host.answers[OWN] = (200, {}, plugin_file(license=lic(), seller=new))
    assert look(linked) == "license" and wait(linked) is None and L.best(linked, "beta")["order"] == "LA-1"
    assert SL.kept_links(linked)[SID]["link"] == new and SL.plugins_from(linked, SID) == ["beta"]

def test_a_plugin_is_not_marked_as_a_sellers_by_a_link_nobody_knows(con, host):
    install(con, sid="")
    SL.start_waiting(con, SID, "beta", now=NOW)
    host.answers[OWN] = (200, {}, plugin_file(license=lic(), seller=a_link(host="other.example")))
    assert look(con) == "license" and SL.plugins_from(con, SID) == []

def test_a_license_with_a_link_to_nobody_known_keeps_no_link(linked, host):
    SL.start_waiting(linked, SID, "beta", now=NOW)
    host.answers[OWN] = (200, {}, plugin_file(license=lic(), seller=a_link(host="other.example")))
    assert look(linked) == "license" and SL.kept_links(linked)[SID]["link"] == a_link()

@pytest.mark.parametrize("have", ["0.9.0", "old"])
def test_a_newer_version_with_the_license_is_offered(con, host, have):
    install(con, version=have)
    SL.start_waiting(con, SID, "beta", now=NOW)
    host.answers[OWN] = (200, {}, plugin_file(license=lic()))
    assert look(con) == "found" and wait(con)["found"]["version"] == "1.0.0"

def test_a_file_that_does_not_open_is_said_and_tried_again_in_two_hours(con, host):
    SL.start_waiting(con, SID, "beta", now=NOW)
    host.answers[OWN] = (200, {}, b"PK plain")
    assert look(con) == "none" and wait(con)["error"] == SL.NOT_NAMED and wait(con)["next"] == SL.now_iso(NOW + timedelta(hours=2))
    host.answers[NEWEST] = host.answers.pop(OWN)
    assert look(con, NOW + timedelta(hours=2)) == "none" and wait(con)["error"] == SL.NOT_NAMED
    host.answers = {OWN: (200, {}, plugin_file(license=lic()))}
    assert look(con, NOW + timedelta(hours=4)) == "found" and wait(con)["error"] == ""

def test_the_paid_note_is_read_once_and_the_wait_goes_on(con, host):
    n = SL.opened(con, SID, "beta", NOW)
    assert look(con) == "none" and wait(con)["said"] == "" and host.asked[-1].url == note_url(n)
    host.answers[note_url(n)] = (200, {}, b"")
    t = NOW + timedelta(hours=1)
    assert look(con, t) == "none" and wait(con)["said"] == "yes" and "number" not in wait(con)
    drop = host.asked[-1]
    assert (drop.method, drop.url) == ("POST", "https://lumenaureum.org/c/note.php")
    assert urllib.parse.parse_qs(drop.body.decode()) == dict(n=[n], done=["1"])
    host.asked.clear()
    assert look(con, t + timedelta(hours=1)) == "none" and urls(host) == [OWN, NEWEST]

def test_a_file_from_an_earlier_order_does_not_hide_the_paid_note(con, host):
    old = lic("gamma")
    L.keep(con, "gamma", old)
    host.answers[NEWEST] = (200, {}, plugin_file("gamma", license=old))
    n = SL.opened(con, SID, "beta", NOW)
    host.answers[note_url(n)] = (200, {}, b"")
    assert look(con) == "none" and wait(con)["said"] == "yes" and wait(con, "gamma") is None

def test_the_note_is_not_asked_for_when_the_order_is_here_or_the_host_is_away(con, host):
    SL.opened(con, SID, "beta", NOW)
    host.answers[OWN] = calsend.SendError("no answer")
    assert look(con) == "none" and urls(host) == [OWN] and "no answer" in wait(con)["error"]
    assert look(con, NOW + timedelta(hours=2, seconds=-1)) is None
    host.answers[OWN] = (200, {}, plugin_file(license=lic()))
    assert look(con, NOW + timedelta(hours=2)) == "found" and urls(host) == [OWN, OWN, NEWEST] and wait(con)["error"] == ""

def test_a_store_opened_again_while_the_host_answered_keeps_its_new_number(con, host):
    n = SL.opened(con, SID, "beta", NOW)

    def meanwhile(_h):
        SL._put(con, f"{SL.WAIT}{SID}:beta", json.dumps(dict(wait(con), number="another")))
        return 200, {}, b""
    host.answers[note_url(n)] = meanwhile
    assert look(con) == "none" and wait(con)["number"] == "another" and wait(con)["said"] == ""

def test_a_wait_ended_while_the_host_answered_stays_ended(con, host):
    SL.start_waiting(con, SID, "beta", now=NOW)

    def meanwhile(_h):
        SL.end_wait(con, SID, "beta")
        return 404, {}, b""
    host.answers[OWN] = meanwhile
    assert look(con) == "none" and SL.waits(con) == {}

def test_a_look_on_coming_back_is_short_and_leaves_the_rhythm(con, host):
    SL.opened(con, SID, "beta", NOW)
    SL.start_waiting(con, SID, "gamma", now=NOW)
    look(con)
    before = wait(con)
    host.asked.clear()
    host.answers[OWN] = calsend.SendError("no answer")
    assert look(con, NOW + timedelta(minutes=1)) is None and look(con, NOW + timedelta(minutes=1), quick=True) == "none"
    assert wait(con) == before and urls(host) == [OWN] and 5 < host.asked[0].left <= 8
    host.answers[OWN] = (404, {}, b"")
    look(con, NOW + timedelta(minutes=2), quick=True)
    assert urls(host)[1:3] == [OWN, NEWEST] and [5 < q.left <= 8 for q in host.asked] == [True] * 4
    assert look(con, NOW + timedelta(minutes=31), quick=True) is None and look(con, NOW + timedelta(days=14), quick=True) is None

def test_nothing_is_asked_without_a_wait_a_seller_or_a_studio_key(con, host):
    assert look(con) is None
    SL.start_waiting(con, SID, "beta", now=NOW)
    assert look(con, catalog=dict(sellers=[])) is None and look(con, NOW + timedelta(days=14)) is None
    con.execute("DELETE FROM settings WHERE key=?", (studiokey.CURRENT,))
    assert look(con) is None and look(con, quick=True) is None and host.asked == []

def test_a_transaction_id_looks_at_every_plugin_the_seller_sells(con, host):
    SL.start_waiting(con, SID, order=TXN, now=NOW)
    look(con, catalog=sells("beta", "gamma"))
    assert urls(host) == [OWN, pickup("gamma"), NEWEST]
    host.asked.clear()
    SL.start_waiting(con, SID, "beta", now=NOW)
    look(con, catalog=sells("beta", "gamma"))
    assert urls(host) == [OWN, pickup("gamma"), NEWEST]

def test_the_times_a_look_is_worth(con):
    w = dict(plugin="beta", until=SL.now_iso(NOW + timedelta(days=1)))
    t = NOW.timestamp()
    assert SL.look_open(dict(w, opened=t), NOW) and not SL.look_open(dict(w, opened=t + 1), NOW) and not SL.look_open(dict(w, opened="x"), NOW)
    for last, may in ((t, False), (t - 9.5, False), (t - 10, True), (t + 0.5, True), ("x", True)):
        SL._put(con, f"{SL.WAIT}{SID}:beta", json.dumps(dict(w, opened=t, looked=last)))
        assert SL.may_look(con, SID, "beta", NOW) is may, last
    assert SL.looking(dict(w, found={"name": "beta"}), NOW) is False is SL.looking({}, NOW) is SL.looking(dict(until="junk"), NOW)

def test_yes_and_not_yet_after_an_order_number(con):
    SL.start_waiting(con, SID, "beta", order=TXN, now=NOW)
    for words, state in (("no", ""), ("", "ordered"), ("yes", "ordered")):
        SL.say(con, SID, "beta", words)
        assert SL.order_state(con, cat(), "beta", NOW)["state"] == state
    SL.say(con, SID, "gamma", "yes")
    assert list(SL.waits(con)) == [(SID, "beta")]

def test_only_waits_that_are_over_make_room(con, monkeypatch):
    monkeypatch.setattr(SL, "MAX_WAITS", 3)

    def start(name, days, said="", **kw):
        SL.start_waiting(con, SID, name, now=NOW - timedelta(days=days))
        SL._put(con, f"{SL.WAIT}{SID}:{name}", json.dumps(dict(wait(con, name), said=said, **kw)))
    start("paid", 40, "yes")
    start("newer", 20)
    start("older", 30)
    assert SL.room(con, SID, "beta", NOW) is True and len(SL.waits(con)) == 3
    assert SL.start_waiting(con, SID, "beta", now=NOW) is True and {k for _s, k in SL.waits(con)} == {"paid", "newer", "beta"}
    assert SL.start_waiting(con, SID, "delta", now=NOW) is True and {k for _s, k in SL.waits(con)} == {"paid", "beta", "delta"}
    start("paid", 40, "yes", found=dict(name="paid", version="1.0.0"))
    assert SL.room(con, SID, "beta", NOW) is True and SL.room(con, SID, "eps", NOW) is False
    assert SL.start_waiting(con, SID, "eps", now=NOW) is False and SL.opened(con, SID, "eps", NOW) == "" and len(SL.waits(con)) == 3

def test_a_corrected_transaction_id_takes_the_wrong_ones_place(con):
    SL.start_waiting(con, SID, order=TXN, now=NOW)
    SL.start_waiting(con, SID, order=TXN[:-1] + "d", instead=TXN.upper(), now=NOW)
    assert [k for _s, k in SL.waits(con)] == ["#" + TXN[:-1].upper() + "D"]
    SL.start_waiting(con, SID, order=TXN[:-1] + "d", instead=TXN[:-1] + "D", now=NOW)
    assert len(SL.waits(con)) == 1
    SL.start_waiting(con, SID, "beta", order="txn_old", now=NOW)
    SL.start_waiting(con, SID, order=TXN, instead="txn_old", now=NOW)
    assert (wait(con)["order"], wait(con)["said"]) == ("", "") and wait(con, "#" + TXN.upper())["said"] == "yes"

def test_a_plugin_that_came_ends_its_own_waits(con, host):
    def start():
        con.execute("DELETE FROM settings WHERE key LIKE 'seller_wait_%'")
        for n in ("beta", "gamma"):
            SL.start_waiting(con, SID, n, now=NOW)
        SL.start_waiting(con, SID, order=TXN, now=NOW)

    def left(**kw):
        start()
        SL.order_came(con, "beta", kw.pop("extra", {}), **kw)
        return sorted(k for _s, k in SL.waits(con))
    number = "#" + TXN.upper()
    assert left() == [number, "beta", "gamma"] and left(paid=True) == [number, "gamma"] == left(picked=SID) and len(left(picked="other")) == 3
    assert left(extra=dict(license=lic(), orders=[TXN])) == ["beta", "gamma"]
    assert len(left(extra=dict(license=lic(studio="0" * 16), orders=[TXN]))) == 3 == len(left(extra=dict(orders=[TXN])))
    start()
    SL._put(con, f"{SL.WAIT}{SID}:beta", json.dumps(dict(wait(con), found=dict(name="beta"))))
    SL.order_came(con, "beta", {})
    assert wait(con) is None

def test_a_wait_kept_twice_is_the_one_that_knows_more(con):
    def rows(old, new):
        con.execute("DELETE FROM settings WHERE key LIKE 'seller_wait_%'")
        SL._put(con, SL.WAIT + SID, json.dumps(dict(old, plugin="beta", old_row=1)))
        SL._put(con, f"{SL.WAIT}{SID}:beta", json.dumps(dict(new, plugin="beta")))
        return "old_row" in wait(con)
    found = dict(found=dict(name="beta"))
    assert not rows({}, {}) and rows(dict(said="yes"), {}) and not rows(dict(said="yes"), dict(said="yes")) and rows(found, dict(said="yes"))
    assert not rows(dict(said="yes"), found)
    for junk in ("{", "[]", "{}"):
        con.execute("DELETE FROM settings WHERE key LIKE 'seller_wait_%'")
        SL._put(con, SL.WAIT + SID, junk)
        assert SL.waits(con) == {}

def test_a_row_from_before_is_read_as_what_it_knew_and_written_once(con, host):
    def row(**w):
        con.execute("DELETE FROM settings WHERE key LIKE 'seller_wait_%'")
        SL._put(con, SL.WAIT + SID, json.dumps(dict(dict(since=SL.now_iso(NOW), until=SL.now_iso(NOW + timedelta(days=9)), next=""), **w)))
        return {k: (x["plugin"], x.get("said", ""), bool(x.get("found")), x["old"]) for (_s, k), x in SL.waits(con).items()}
    number = "#" + TXN.upper()
    assert row(plugin="", order=TXN, said="yes") == {number: ("", "yes", False, True)} and row(plugin="", order="") == {}
    assert row(plugin="beta", order=TXN, said="yes") == {"beta": ("beta", "yes", False, True)}
    both = row(plugin="gamma", said="yes", found=dict(name="beta", version="1.0.0"))
    assert both == {"beta": ("beta", "yes", True, True), "gamma": ("gamma", "", False, True)}
    SL.say(con, SID, "gamma", "no")
    keys = [k for k, in con.execute("SELECT key FROM settings WHERE key LIKE 'seller_wait_%' ORDER BY key")]
    assert keys == [f"{SL.WAIT}{SID}:beta", f"{SL.WAIT}{SID}:gamma"] and wait(con)["found"] and wait(con, "gamma")["said"] == "no"
    row(plugin="beta")
    look(con, catalog=sells("beta", "gamma"))
    assert urls(host)[:3] == [OWN, pickup("gamma"), NEWEST]

def test_a_number_corrected_leaves_every_other_order_alone(con):
    other = TXN[:-1] + "e"
    for o in (TXN, other):
        SL.start_waiting(con, SID, order=o, now=NOW)
    SL.start_waiting(con, SID, order=TXN[:-1] + "d", instead=TXN, now=NOW)
    assert sorted(w["order"] for w in SL.waits(con).values()) == [TXN[:-1] + "d", other]

def test_a_seller_no_longer_listed_offers_nothing(con):
    SL.start_waiting(con, SID, "beta", now=NOW)
    SL.say(con, SID, "beta", "yes")
    assert SL.order_state(con, dict(cat(), sellers=[]), "beta", NOW) == dict(state="", seller=SID)

