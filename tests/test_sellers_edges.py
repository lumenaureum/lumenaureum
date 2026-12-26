import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sellers as SL
from test_sellers import a_link, entry

NOW = datetime(2026, 6, 17, 16, 0, tzinfo=timezone.utc)
PAID = dict(name="beta", price="paid", seller="walkupweb")

@pytest.fixture
def con():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    yield c
    c.close()

def cat(*plugins, **kw):
    return dict(sellers=[entry(**kw)], plugins=list(plugins))

def test_a_seller_entry_field_by_field():
    good = entry(contact="orders@lumenaureum.org", order="order.php")
    assert SL.entry_ok(entry()) is True is SL.entry_ok(good) and SL.entry_ok(entry(name="x" * 80)) and SL.entry_ok(entry(path="/"))
    for k, bad in dict(name=["x" * 81, " ", "a\nb", 5], id=["", 5], host=["", 5, "a..b"], path=[5, "/a//", "/c"], script=[5, "a.txt", ".php"],
                       key=[5, "", "AAAA"], contact=[5, "nobody"], order=[5, "order.txt"]).items():
        for v in bad:
            assert SL.entry_ok(dict(good, **{k: v})) is False, (k, v)
    for k in ("id", "name", "host", "path", "script", "key"):
        assert SL.entry_ok({x: y for x, y in good.items() if x != k}) is False
    twenty = [dict(entry(), id=f"s{i}") for i in range(21)]
    assert SL.list_ok([]) and SL.list_ok(twenty[:20]) and not SL.list_ok(twenty) and not SL.list_ok(None)

def test_a_link_at_its_longest_and_odd_ones():
    e = entry(path="/")
    pad = SL.MAX_LINK - len(a_link(path="//"))
    assert SL.parse_link(a_link(path="/" + "a" * pad + "/"), e) and SL.parse_link(a_link(path="/" + "a" * (pad + 1) + "/"), e) is None
    for path in ("/./", "/a//b/", "/..a/../"):
        assert SL.parse_link(a_link(path=path), e) is None, path
    assert SL.parse_link(a_link(path="/..a/"), e) and SL.parse_link(a_link(extra="&g"), e) is None and SL.parse_link(a_link(host="x.org:bad"), e) is None
    assert SL.parse_link(a_link(), None) is None and SL.parse_link(a_link(extra="\x7f"), e) is None

def test_a_link_to_the_buyers_page_is_told_from_a_plugins_link():
    c = cat()
    assert "at Walk Up Web, not a plugin" in SL.page_link_words(a_link(), c) and "at Walk Up Web" in SL.page_link_words("https://lumenaureum.org/c/x", c)
    assert "at other.example, not" in SL.page_link_words(a_link(host="other.example"), c) and "at the seller" in SL.page_link_words(a_link(host="b_d"), None)
    for other in ("https://lumenaureum.org/c/?f=1", "https://lumenaureum.org/plugins/a.json", "https://other.example/#p=1", "http://other.example/#p=1&k=2",
                  "https://other.example/#p=1&k=2&z=3", "", None):
        assert SL.page_link_words(other, c) == "", other

def test_a_long_number_and_its_slot():
    assert SL.long_enough("a" * 20) is True and SL.long_enough(" " + "a" * 19 + " ") is False
    assert SL.order_slot(" txn_a ") == SL.order_slot("TXN_A") != SL.order_slot("TXN_B")

def test_an_order_is_sent_only_with_a_number_nobody_can_guess(monkeypatch):
    import calsend
    sent, answer = [], [200]
    monkeypatch.setattr(calsend, "fetch", lambda method, url, **k: sent.append((method, url)) or (answer[0], {}, b""))
    e = entry(order="order.php")
    for bad_entry, number in ((entry(), "a" * 20), (e, "a" * 19), (e, ""), (e, "a b" * 9)):
        with pytest.raises(SL.NotOpened, match="doesn't take orders"):
            SL.send_order(bad_entry, number, "key")
    assert sent == []
    SL.send_order(e, "a" * 20, "key")
    assert sent == [("POST", "https://lumenaureum.org/c/order.php")]
    for st, words in ((429, "no more orders"), (507, "no more orders"), (500, "with an error"), (302, "with an error")):
        answer[0] = st
        with pytest.raises(SL.NotOpened, match=words):
            SL.send_order(e, "a" * 20, "key")

def test_five_words_and_the_draws_that_are_skipped():
    words = [str(i) for i in range(1000)]
    seed = b"".join(v.to_bytes(2, "big") for v in (65000, 64999, 0, 65535, 1000, 7, 1001))
    assert SL.pick_words(seed, words) == "999 0 0 7 1"
    with pytest.raises(ValueError):
        SL.pick_words(seed[:-2], words)

@pytest.mark.parametrize("bits", [0, 3, 8, 11])
def test_the_work_a_busy_host_asks_for(bits):
    import hashlib
    hour, nonce = SL.work("ab" * 16, bits, 500000, time.monotonic() + 10).split("-")
    pre = hashlib.sha256(b"lumen-aureum gate work\0" + b"ab" * 16 + b"\0" + b"500000").digest()
    n = int(nonce, 16)

    def zeros(i):
        return 256 - int.from_bytes(hashlib.sha256(pre + i.to_bytes(8, "big")).digest(), "big").bit_length()
    assert hour == "500000" and zeros(n) >= bits and not any(zeros(i) >= bits for i in range(n))

def test_threads_notes_and_plugins_keep_only_what_is_whole():
    ok = dict(who="us", at="2026-06-01T00:00:00Z", text="Yes")
    page = dict(thread=[ok, dict(ok, who="you"), dict(ok, who="them"), dict(ok, at=""), dict(ok, at="x" * 41), dict(ok, text=""), dict(ok, text=5), 5,
                        dict(ok, text="x" * 4001), dict(ok, at="x" * 40, text="x" * 4000)])
    assert [(m["who"], len(m["text"])) for m in SL.thread_of(page)] == [("seller", 3), ("you", 3), ("seller", 4000)]
    assert len(SL.thread_of(dict(thread=[ok] * 501))) == 500 and SL.thread_of(dict(thread="x")) == []
    assert SL.notes_of("a\t b\r\nc\x00\x1f\x7f\x9fd\u202e") == "a b cd" and SL.notes_of(None) == "" and SL.notes_of("x" * 300) == "x" * 300
    assert SL.notes_of("x" * 301) == "x" * 297 + "..."
    p = dict(name="beta", title=" Beta ", version="1.2.0", file="a" * 24 + ".bin")
    listed = SL.plugins_of(dict(plugins=[p, dict(p, version="1.10.0", note=dict(lines=["Refunded", 5, "", "4th"])), dict(p, version="1.3.0"),
                                         dict(p, name="aa", title="x" * 80), dict(p, name="b1", title="x" * 81), dict(p, name="b2", title=" "),
                                         dict(p, name="b3", version="x"), dict(p, name="b4", file="a.bin"), dict(p, name="b5", title="a\nb"), 5]))
    assert [(x["name"], x["version"], x["title"], x.get("note")) for x in listed] == [("aa", "1.2.0", "x" * 80, None), ("beta", "1.10.0", "Beta", ["Refunded"])]
    assert len(SL.plugins_of(dict(plugins=[dict(p, name=f"p{i}") for i in range(101)]))) == 100

def test_answers_become_unread_once():
    def m(who, at, h):
        return dict(who=who, at=at, h=h)
    st = {}
    first = [m("seller", "2026-06-01", "old"), m("seller", "2026-06-02", "day"), m("you", "2026-06-03", "mine")]
    assert SL.take(st, first, "2026-06-02", NOW) == 1 and st["unread"] == ["day"] and st["seen"] == ["day", "old"]
    assert SL.take(st, first, "2026-06-02", NOW) == 0 and st["unread"] == ["day"]
    late = m("seller", "2026-05-01", "late")
    assert SL.take(st, [first[0], late], "2026-06-02", NOW) == 1 and st["unread"] == ["late"] and st["checked"] == "2026-06-17T16:00:00Z"

def test_when_a_check_is_due():
    assert SL.due({}, NOW) and SL.due(dict(next="junk"), NOW) and SL.due(dict(next=SL.now_iso(NOW)), NOW)
    assert SL.due(dict(next=SL.now_iso(NOW + timedelta(seconds=1))), NOW) is False

def test_only_the_seller_can_replace_the_link_to_its_page(con):
    c, one, two = cat(), a_link(), a_link(lid="p-" + "B" * 23)
    assert SL.keep_link(con, c, one, "beta", NOW) == "walkupweb"
    SL._put(con, SL.STATE + "walkupweb", json.dumps(dict(next="later", error="x", seen=["h"])))
    assert SL.keep_link(con, c, one, "beta", NOW) == "walkupweb" and SL.state(con, "walkupweb")["next"] == "later"
    assert SL.keep_link(con, c, two, "beta", NOW) == "" and SL.kept_links(con)["walkupweb"]["link"] == one
    assert SL.keep_link(con, c, two, "beta", NOW, vouched=True) == "walkupweb" and SL.kept_links(con)["walkupweb"]["link"] == two
    st = SL.state(con, "walkupweb")
    assert (st["next"], st["error"], st["seen"], st["thread"]) == ("", "", ["h"], [])
    assert SL.keep_link(con, c, a_link(host="other.example"), "beta", NOW) == ""

def test_reading_some_answers_leaves_the_others(con):
    SL.keep_link(con, cat(), a_link(), "beta", NOW)
    SL._put(con, SL.STATE + "walkupweb", json.dumps(dict(unread=["a", "b"])))
    assert SL.unread(con, cat()) == [dict(id="walkupweb", name="Walk Up Web", count=2)] and SL.unread(con, None) == []
    assert SL.mark_read(con, "walkupweb", ["a"]) is True and SL.state(con, "walkupweb")["unread"] == ["b"]
    assert SL.mark_read(con, "walkupweb", ["a"]) is False and SL.mark_read(con, "walkupweb") is True and SL.unread(con, cat()) == []

def test_the_wait_for_an_order(con):
    c, sid = cat(PAID), "walkupweb"

    def st(at=NOW):
        return SL.order_state(con, c, "beta", at)
    assert st() == dict(state="", seller=sid) and SL.order_state(con, c, "none", NOW) == dict(state="", seller="")
    number = SL.opened(con, sid, "beta", NOW)
    assert len(number) == 32 and SL.opened(con, sid, "beta", NOW) == number and st() == dict(state="", seller=sid, opened=True, look=True)
    assert st(NOW + timedelta(minutes=30))["look"] is True and st(NOW + timedelta(minutes=30, seconds=1))["look"] is False
    last = NOW + timedelta(days=14)
    assert st(last - timedelta(seconds=1))["opened"] is True and st(last)["opened"] is False
    assert SL.may_look(con, sid, "beta", NOW) is True and SL.may_look(con, sid, "beta", NOW + timedelta(seconds=9)) is False
    assert SL.may_look(con, sid, "beta", NOW + timedelta(seconds=10)) is True and SL.may_look(con, "nobody", "beta", NOW) is False
    SL.say(con, sid, "beta", "maybe")
    assert st()["state"] == ""
    SL.say(con, sid, "beta", "yes")
    assert st()["state"] == "ordered" and st()["look"] is False and SL.opened(con, sid, "beta", NOW) == number and st()["state"] == "ordered"
    SL.unopened(con, sid, "beta")
    assert st()["state"] == "ordered"
    w = SL.waits(con)[sid, "beta"]
    SL._put(con, SL.WAIT + sid + ":beta", json.dumps(dict(w, found=dict(name="beta", version="1.0.0"))))
    assert st()["state"] == "ready" and SL.found(con, c) == [dict(seller=sid, name="beta", version="1.0.0", title="")] and SL.found(con, None) == []

def test_a_store_that_did_not_open_leaves_things_as_they_were(con):
    SL.opened(con, "walkupweb", "beta", NOW)
    SL.unopened(con, "walkupweb", "beta")
    assert SL.waits(con) == {}
    SL.start_waiting(con, "walkupweb", "beta", now=NOW)
    SL.say(con, "walkupweb", "beta", "no")
    SL.opened(con, "walkupweb", "beta", NOW)
    SL.unopened(con, "walkupweb", "beta")
    assert SL.waits(con)["walkupweb", "beta"]["said"] == "no"
    later = NOW + timedelta(days=15)
    SL.opened(con, "walkupweb", "beta", later)
    w = SL.waits(con)["walkupweb", "beta"]
    assert w["said"] == "" and w["since"] == SL.now_iso(later) and "was" not in w

def test_an_order_number_alone_is_this_plugins_only_when_the_seller_sells_no_other(con):
    SL.start_waiting(con, "walkupweb", order="txn_1", now=NOW)
    assert SL.order_state(con, cat(PAID), "beta", NOW)["state"] == "ordered"
    assert SL.order_state(con, cat(PAID, dict(PAID, name="gamma")), "beta", NOW)["state"] == ""
    assert SL.order_state(con, cat(PAID, dict(PAID, name="gamma", price="free")), "beta", NOW)["state"] == "ordered"

def test_the_paid_note_is_an_empty_file_and_nothing_else(monkeypatch):
    import calsend
    answer = NS(st=200, body=b"")
    monkeypatch.setattr(calsend, "fetch", lambda *a, **k: (answer.st, {}, answer.body))
    assert SL.get_note(entry(), "abc") is True and SL.get_pickup(entry(), "ab") == b""
    answer.body = b"<html>"
    assert SL.get_note(entry(), "abc") is False
    answer.st, answer.body = 404, b""
    assert SL.get_note(entry(), "abc") is False and SL.get_pickup(entry(), "ab") is None
    answer.st = 500
    with pytest.raises(SL.NotOpened):
        SL.get_pickup(entry(), "ab")

def test_the_number_on_the_receipt(con):
    lic = dict(order="LA-1")
    for i in range(51):
        SL.keep_order_name(con, dict(license=dict(order=f"LA-{i}"), orders=[f"txn_{i}", "other"]))
    assert SL.order_name(con, "LA-50") == "txn_50" and SL.order_name(con, "LA-1") == "txn_1" and SL.order_name(con, "LA-0") == "LA-0"
    for extra in (dict(license=lic, orders=[]), dict(license=lic, orders=["no spaces here"]), dict(license=None, orders=["txn_9"]),
                  dict(license=dict(order=""), orders=["txn_9"]), dict(license=lic)):
        SL.keep_order_name(con, extra)
    assert SL.order_name(con, "LA-1") == "txn_1" and SL.order_name(con, "") == ""

