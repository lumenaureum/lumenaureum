import base64
import html
import json
import os
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import calsend
import catalog_env as CE
import sellers as SL
import studiokey
import test_plugin_license as TL
from test_300_plugin_install import E, studio
from test_sellers import SELLER_KEY, entry, raw
from test_sellers_check_edges import Host

pytestmark = pytest.mark.real_clock("one app serves the whole file, so no test can pin its clock; each wait is written as old as the test needs it")

A1, B1, OTHER = "alpha", "beta", "gamma"
SID, SID2 = "walkupweb", "othershop"
TXN, TXN2 = "txn_01h04vsbhqc62t8hmd4z3b578c", "txn_01h04vsbhqc62t8hmd4z3b579d"
LIST, MINE = "/settings/plugins", "/settings/plugins?tab=installed"

@pytest.fixture(scope="module")
def one(tmp_path_factory):
    import plugin_catalog as K
    mp = pytest.MonkeyPatch()
    CE.use_test_key(mp)
    mp.setattr(TL.T, "MLKEY", CE.KEY)
    TL.use_license_key(mp)
    A, c = studio(tmp_path_factory.mktemp("buying"), mp)
    sellers = [entry(order="order.php"), entry(host="other.example", path="/d/", id=SID2, name="Other Shop", order="order.php")]
    plugins = [dict(name=n, title=n.title(), about="For the tests.", version="1.0.0", min_app="1.0", price="paid", seller=s, buy=f"https://{h}/plugins/{n}/")
               for n, s, h in ((A1, SID, "lumenaureum.org"), (B1, SID, "lumenaureum.org"), (OTHER, SID2, "other.example"))]
    cat = K.sign(dict({k: v for k, v in CE.catalog([], serial=9).items() if k != "signature_mldsa87"}, sellers=sellers, plugins=plugins), CE.KEY)
    con = A.connect()
    K.save(con, cat)
    con.commit()
    con.close()
    yield NS(A=A, c=c)
    mp.undo()

@pytest.fixture
def s(one, monkeypatch):
    host = Host()
    monkeypatch.setattr(calsend, "fetch", host.fetch)
    s = NS(A=one.A, c=one.c, host=host)

    def db(sql, *args):
        con = one.A.connect()
        try:
            got = [tuple(r) for r in con.execute(sql, args).fetchall()]
            con.commit()
            return got
        finally:
            con.close()

    def clean():
        db("DELETE FROM settings WHERE key LIKE 'seller_%' OR key LIKE 'plugin_package_%' OR key LIKE 'plugin_license_%' OR key LIKE 'license_note_%'")
        with one.c.session_transaction() as x:
            for k in ("notice", "notice_refused"):
                x.pop(k, None)

    def con_do(fn):
        con = one.A.connect()
        try:
            out = fn(con)
            con.commit()
            return out
        finally:
            con.close()
    s.db, s.do = db, con_do
    s.get = lambda path, **kw: one.c.get(path, environ_base=E, **kw)
    s.post = lambda path, **data: one.c.post(path, data=data, environ_base=E)
    s.waits = lambda: con_do(SL.waits)
    s.history = lambda: [r[0] for r in db("SELECT action FROM audit ORDER BY id")]
    s.key = lambda: con_do(plugin_key)
    clean()
    yield s
    clean()

def plugin_key(con):
    import plugin_install as P
    return P.plugin_key(con)

def told(s):

    with s.c.session_transaction() as x:
        return x.get("notice") or "", bool(x.get("notice_refused"))

def went(r, to):
    assert (r.status_code, r.headers["Location"]) == (302, to)
    return True

def store(s, name=A1):
    r = s.get(f"/settings/plugins/buy/{name}/go")
    assert r.status_code == 303
    return urllib.parse.urlsplit(r.headers["Location"])

def wait_for(s, plugin="", order="", days=0, sid=SID, **kw):

    def put(con):
        SL.start_waiting(con, sid, plugin, order=order, now=datetime.now(timezone.utc) - timedelta(days=days))
        what = SL.what_of(plugin, order)
        SL._keep_wait(con, sid, what, dict(SL.waits_at(con, sid)[what], **kw))
    s.do(put)

def pickup(s, name):

    from latens_arca import signata as S
    import plugin_install as P
    _m, data = TL.package(name=name, files={f"{name}.py": b"def register(ctx):\n    pass\n"})
    body = dict(v=1, id="a" * 32, package=base64.b64encode(data).decode(), license=TL.lic(s.A, name=name))
    pub = P.public_from_text(s.key())
    s.host.answers[SL.pickup_address(entry(), SL.pickup_id(SELLER_KEY, pub, name))] = (200, {}, S.seal_studio("plugin", pub, json.dumps(body).encode()))

def drops(s):
    return [q for q in s.host.asked if q.url.endswith("order.php")]

def test_buy_names_the_store_and_leads_there_by_an_ordinary_link(s):
    for r in (s.get(f"/settings/plugins/buy/{A1}"), s.post(f"/settings/plugins/buy/{A1}")):
        page = html.unescape(r.get_data(as_text=True))
        assert r.status_code == 200 and "Alpha is sold at lumenaureum.org. Taking you there now." in page
        assert f'href="/settings/plugins/buy/{A1}/go"' in page and f'data-unopened="/settings/plugins/buy/{A1}/unopened"' in page
    assert s.waits() == {} and told(s) == ("", False)

def test_a_plugin_not_on_the_list_is_not_sold(s):
    before = s.history()
    went(s.get("/settings/plugins/buy/nothing"), LIST)
    assert told(s) == ("That plugin isn't on the plugin list. Press Browse plugins to get the list again.", True)
    went(s.get("/settings/plugins/buy/nothing/go"), LIST)
    assert s.post("/settings/plugins/buy/nothing/unopened").status_code == 404
    assert s.post("/settings/plugins/buy/nothing/look").get_json() == dict(changed=False)
    assert s.waits() == {} and s.history() == before

def test_on_the_way_to_the_store_the_studio_starts_waiting(s):
    n = len(s.history())
    u = store(s)
    (number,), (key,) = urllib.parse.parse_qs(u.fragment)["n"], urllib.parse.parse_qs(u.query)["key"]
    assert f"{u.scheme}://{u.netloc}{u.path}" == "https://lumenaureum.org/plugins/alpha/" and key == s.key() and len(key) == 130
    ((where, w),) = s.waits().items()
    assert where == (SID, A1) and w["number"] == number and len(number) == 32 and SL.looking(w)
    assert s.history()[n:] == ["Opened the store for Alpha, at lumenaureum.org"] and s.host.asked == []
    store(s, OTHER)
    assert set(s.waits()) == {(SID, A1), (SID2, OTHER)} and s.history()[-1] == "Opened the store for Gamma, at other.example"

def test_a_studio_that_never_had_a_key_gets_one_for_its_first_plugin(s):
    s.db("DELETE FROM settings WHERE key=?", studiokey.CURRENT)
    (key,) = urllib.parse.parse_qs(store(s).query)["key"]
    assert len(key) == 130 and key == s.key()
    s.db("DELETE FROM settings WHERE key=?", studiokey.CURRENT)
    s.host.answers["https://lumenaureum.org/c/order.php"] = (200, {}, b"")
    s.post("/settings/plugins/finish", seller=SID, o=TXN)
    assert opened_drop(s)["key"] == s.key() and len(s.key()) == 130

def test_a_seller_the_list_no_longer_describes_still_gets_words(s, monkeypatch):
    monkeypatch.setattr(SL, "entries", lambda catalog: {})
    assert "Alpha is sold at the store." in html.unescape(s.get(f"/settings/plugins/buy/{A1}").get_data(as_text=True))
    store(s)
    assert s.history()[-1] == "Opened the store for Alpha, at the seller"
    monkeypatch.setattr(SL, "MAX_WAITS", 1)
    went(s.get(f"/settings/plugins/buy/{B1}/go"), MINE)
    assert "already waiting for 1 orders from the seller." in told(s)[0]

def test_too_many_orders_waited_for_stops_before_the_store(s, monkeypatch):
    monkeypatch.setattr(SL, "MAX_WAITS", 1)
    wait_for(s, A1)
    n = len(s.history())
    went(s.get(f"/settings/plugins/buy/{B1}/go"), MINE)
    assert told(s) == ("This studio is already waiting for 1 orders from Walk Up Web. Add the ones that are ready, then try again.", True)
    assert list(s.waits()) == [(SID, A1)] and len(s.history()) == n

def test_a_store_that_did_not_open_ends_only_its_own_wait(s):
    store(s)
    store(s, B1)
    r = s.post(f"/settings/plugins/buy/{A1}/unopened")
    assert (r.status_code, r.data) == (204, b"") and list(s.waits()) == [(SID, B1)]

def look(s, name=A1):
    r = s.post(f"/settings/plugins/buy/{name}/look")
    assert r.status_code == 200
    return r.get_json()["changed"]

def note(s, name=A1):
    s.host.answers["https://lumenaureum.org/c/notes/" + SL.note_name(s.waits()[SID, name]["number"])] = (200, {}, b"")

def test_nothing_is_asked_before_the_store_was_opened(s):
    assert look(s) is False and s.host.asked == []

def test_the_look_is_made_at_once_whatever_the_half_hour_says(s):
    store(s)
    s.do(lambda con: SL._keep_wait(con, SID, A1, dict(SL.waits(con)[SID, A1], next=SL.now_iso(datetime.now(timezone.utc) + timedelta(minutes=20)))))
    assert look(s) is False and len(s.host.asked) == 3
    assert look(s) is False and len(s.host.asked) == 3

def test_a_payment_shows_when_she_comes_back_and_stays_known(s):
    store(s)
    note(s)
    assert look(s) is True and s.waits()[SID, A1]["said"] == "yes"
    s.host.asked.clear()
    assert look(s) is True and s.host.asked == []

def test_an_approved_plugin_shows_when_she_comes_back(s):
    store(s)
    pickup(s, A1)
    assert look(s) is True and s.waits()[SID, A1]["found"]["name"] == A1

def test_a_license_for_a_plugin_already_here_shows_too(s):
    import plugin_install as P
    s.db("INSERT INTO settings VALUES (?,?)", P.SETTING + A1, P.record(dict(version="1.0.0"), b"x", "a file"))
    store(s)
    pickup(s, A1)
    assert look(s) is True and s.waits() == {}

def test_a_demo_asks_no_one(s, monkeypatch):
    store(s)
    note(s)
    monkeypatch.setattr(s.A._demo, "on", lambda: True)
    r = s.post(f"/settings/plugins/buy/{A1}/look")
    assert not (r.get_json(silent=True) or {}).get("changed") and s.host.asked == [] and s.waits()[SID, A1]["said"] == ""

def bought(s, sid=SID, **data):
    return s.post(f"/settings/plugins/bought/{sid}", **data)

def test_already_paid_and_i_havent_paid(s):
    wait_for(s, A1)
    wait_for(s, B1)
    went(bought(s, what=A1, paid="1"), LIST)
    assert told(s) == ("Good. Once your order is approved, usually within a business day, it arrives here, ready to add.", False)
    assert s.waits()[SID, A1]["said"] == "yes" and "said" not in s.waits()[SID, B1]
    with s.c.session_transaction() as x:
        x.pop("notice")
    went(bought(s, what=A1, paid="0", back="installed"), MINE)
    assert told(s) == ("", False) and s.waits()[SID, A1]["said"] == "no"
    went(bought(s, what=A1, back="elsewhere"), LIST)
    assert s.waits()[SID, A1]["said"] == "no"

def test_a_button_for_no_wait_or_for_one_of_several_changes_nothing(s):
    went(bought(s, paid="1"), LIST)
    wait_for(s, A1)
    for sid, data in ((SID, dict(what=B1)), ("Walk Up!", {}), (SID2, {})):
        went(bought(s, sid, paid="1", **data), LIST)
    went(bought(s, paid="1"), LIST)
    assert s.waits()[SID, A1]["said"] == "yes"
    s.do(lambda con: SL.say(con, SID, A1, "no"))
    wait_for(s, B1)
    went(bought(s, paid="1"), LIST)
    assert s.waits()[SID, A1]["said"] == "no" and "said" not in s.waits()[SID, B1]

def test_remove_ends_only_a_wait_that_is_over(s):
    wait_for(s, A1)
    wait_for(s, B1, days=15, found=dict(name=B1, version="1.0.0"))
    for what in (A1, B1):
        went(bought(s, what=what, paid="remove"), MINE)
        assert (SID, what) in s.waits() and "said" not in s.waits()[SID, what]
    wait_for(s, A1, days=15)
    wait_for(s, order=TXN, days=15)
    went(bought(s, what=A1, paid="remove"), MINE)
    assert set(s.waits()) == {(SID, B1), (SID, "#" + TXN.upper())} and told(s) == ("", False)

def opened_drop(s):

    from latens_arca import signata as S
    env = urllib.parse.parse_qs(drops(s)[-1].body.decode())["d"][0]
    return json.loads(S.open_studio("order", {S.kid_of(raw(SELLER_KEY)): SELLER_KEY}, base64.urlsafe_b64decode(env + "==")))

def finish(s, o=TXN, seller=SID, **data):
    return s.post("/settings/plugins/finish", o=o, seller=seller, **data)

def refused(s, r, words):
    page = html.unescape(r.get_data(as_text=True))
    assert r.status_code == 200 and words in page and 'id="finish-' in page, words
    return True

def test_a_transaction_id_goes_to_its_seller_and_is_waited_for(s):
    for at in ("lumenaureum.org/c", "other.example/d"):
        s.host.answers[f"https://{at}/order.php"] = (200, {}, b"")
    n = len(s.history())
    went(finish(s, " txn_01h04vsbhqc62 t8hmd4z3b578c\r\n"), MINE)
    assert [q.url for q in drops(s)] == ["https://lumenaureum.org/c/order.php"] and opened_drop(s) == dict(v=1, order=TXN, key=s.key())
    assert s.waits()[SID, "#" + TXN.upper()]["order"] == TXN
    assert s.history()[n:] == [f"Sent Walk Up Web this studio's plugin key for order {TXN}"]
    assert told(s) == (f"Sent, for Transaction ID {TXN}. Once your order is approved, usually within a business day, your plugin arrives here, "
                       "ready to add.", False)
    went(finish(s, TXN2, SID2), MINE)
    assert drops(s)[-1].url == "https://other.example/d/order.php" and (SID2, "#" + TXN2.upper()) in s.waits()

def test_what_is_no_transaction_id_is_never_sent(s, monkeypatch):
    for o, words in (("325-10103", "That is the invoice number."), ("", "doesn't look like a Transaction ID"), ("txn_short", "doesn't look like"),
                     ("https://lumenaureum.org/c/finish", "doesn't look like"), ("txn/" + "a" * 30, "doesn't look like")):
        refused(s, finish(s, o), words)
    for seller in ("nobody", ""):
        refused(s, finish(s, seller=seller), "Get Lumen Aureum's plugin list first, so the app knows who to send it to. Nothing was sent.")
    assert s.host.asked == [] and s.waits() == {}

def test_a_host_that_does_not_take_it_leaves_nothing_waiting(s):
    n = len(s.history())
    s.host.answers["https://lumenaureum.org/c/order.php"] = (429, {}, b"")
    refused(s, finish(s), "The order couldn't be sent: the seller's host is taking no more orders for the moment; try again in an hour. "
                          "Nothing changed. Try again in a moment.")
    assert s.waits() == {} and len(s.history()) == n

def test_a_corrected_id_takes_the_wrong_ones_place_even_when_there_is_no_room(s, monkeypatch):
    monkeypatch.setattr(SL, "MAX_WAITS", 1)
    s.host.answers["https://lumenaureum.org/c/order.php"] = (200, {}, b"")
    wait_for(s, order=TXN)
    for was in ({}, dict(was="txn_somethingelse")):
        refused(s, finish(s, TXN2, **was), "already waiting for 1 orders from Walk Up Web. Add the ones that are ready, then try again. Nothing was sent.")
    assert drops(s) == []
    went(finish(s, TXN2, was=TXN), MINE)
    assert list(s.waits()) == [(SID, "#" + TXN2.upper())] and len(drops(s)) == 1

def again(s, sid=SID, **data):
    return s.post(f"/settings/plugins/look-again/{sid}", **data)

def test_look_again_is_two_more_weeks_of_the_same_order(s):
    n = len(s.history())
    wait_for(s, A1, days=15)
    wait_for(s, order=TXN, days=15)
    since = {k: w["since"] for k, w in s.waits().items()}
    for what, order in ((A1, None), ("#" + TXN.upper(), TXN)):
        assert not SL.looking(s.waits()[SID, what])
        went(again(s, what=what), MINE)
        w = s.waits()[SID, what]
        assert SL.looking(w) and w["said"] == "yes" and w.get("order") == order and w["since"] == since[SID, what]
    assert len(s.waits()) == 2 and s.history()[n:] == ["Looked again for an order from a seller"] * 2

def test_look_again_for_nothing_is_nothing(s):
    n = len(s.history())
    wait_for(s, A1, days=15)
    for sid, data in ((SID, dict(what=B1)), (SID2, {}), ("Walk Up!", {})):
        went(again(s, sid, **data), MINE)
    assert not SL.looking(s.waits()[SID, A1]) and len(s.history()) == n

