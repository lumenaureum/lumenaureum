import base64
import html
import itertools
import json
import os
import re
import secrets
import sys
import urllib.parse
from datetime import timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_plugin_license as TL
from test_300_plugin_install import E, confirm, notice
from test_seller_pickup import keep_list, kv, lab, later, paid_entry, pid_for
from test_sellers import _put_fn, entry

import sellers as SL

A1, B1, C1, D2 = "alpha", "beta", "gamma", "delta"
SID, SID2 = "walkupweb", "othershop"
TXN, TXN2 = "txn_01h04vsbhqc62t8hmd4z3b578c", "txn_01h04vsbhqc62t8hmd4z3b579d"
DISCOVER, INSTALLED = "/settings/plugins", "/settings/plugins?tab=installed"

class Shop:
    def __init__(self, A, c, L, host, monkeypatch):
        self.A, self.c, self.L, self.host, self.hours, self.mp = A, c, L, host, 0, monkeypatch
        self.second = entry(host="127.0.0.1", path="/d/", id=SID2, name="Other Shop")
        self.sells(A1, B1, C1)

    def sells(self, *names, second=()):
        import catalog_env as CE
        import plugin_catalog as K
        es = [paid_entry(name=n, title=n.title(), price_cents=9900) for n in names]
        es += [paid_entry(name=n, title=n.title(), seller=SID2) for n in second]
        self.cat = keep_list(self.A, self.host, es)
        if second:
            c = {k: v for k, v in self.cat.items() if k != "signature_mldsa87"}
            self.cat = K.sign(dict(c, sellers=[self.host.entry, self.second], serial=c["serial"] + 1), CE.KEY)
            self.db(lambda con: K.save(con, self.cat))

    def db(self, fn):
        con = self.A.connect()
        try:
            out = fn(con)
            con.commit()
            return out
        finally:
            con.close()

    def buy(self, name):

        r = self.c.get(f"/settings/plugins/buy/{name}/go", environ_base=E)
        assert r.status_code == 303
        return urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers["Location"]).fragment)["n"][0]

    def pay(self, number, at="/c/"):
        self.host.files[f"{at}notes/{SL.note_name(number)}"] = b""

    def file(self, name, order="WUW-ORDER001", orders=(), version="1.0.0", kind="paid", limit="-"):
        from latens_arca import signata as S
        _m, data = TL.package(name=name, version=version, files={f"{name}.py": b"def register(ctx):\n    pass\n"})
        body = dict(v=1, id=secrets.token_hex(16), package=base64.b64encode(data).decode(),
                    license=TL.lic(self.A, name=name, order=order, kind=kind, limit=limit))
        if orders:
            body["orders"] = list(orders)
        return S.seal_studio("plugin", TL.studio_kid(self.A)[1], json.dumps(body).encode())

    def approve(self, name, at="/c/", old_tool=False, **kw):

        f = self.file(name, **kw)
        for p in ("",) if old_tool else (name, ""):
            self.host.files[f"{at}pickup/{pid_for(self.A, p)}.bin"] = f

    def look(self):
        self.hours += 1
        return SL.check_waits(self.A.connect, _put_fn(self.A), self.cat, now=later(self.hours).astimezone(timezone.utc))

    def states(self, *names):
        return self.db(lambda con: [SL.order_state(con, self.cat, n)["state"] for n in names or (A1, B1, C1)])

    def page(self, path):
        return html.unescape(self.c.get(path, environ_base=E).get_data(as_text=True))

    def shown(self, name):

        def one(p):
            return "".join(k for k in ("buy", "ordered", "add") if f'id="{k}-{name}"' in p)
        card, own = one(self.page(DISCOVER)), one(self.page(f"/settings/plugins/catalog/{name}"))
        assert card == own
        return card

    def add(self, name, seller=SID):
        self.c.post("/settings/plugins/add", data=dict(confirm(self.A), how="pickup", seller=seller, name=name, turn_on="1"),
                    environ_base=E)
        return notice(self.c)

    def said(self, what, paid, sid=SID):
        self.c.post(f"/settings/plugins/bought/{sid}", data=dict(paid=paid, what=what), environ_base=E)

    def finish(self, o, **kw):
        return self.c.post("/settings/plugins/finish", data=dict(seller=SID, o=o, **kw), environ_base=E)

    def waits(self):
        return self.db(lambda con: SL.waits(con))

    def clear(self):
        self.host.files.clear()
        self.host.srv.requests.clear()
        self.db(lambda con: con.execute("DELETE FROM settings WHERE key LIKE 'seller_wait_%' OR key LIKE 'plugin_license_%'"))

@pytest.fixture
def shop(lab, monkeypatch):
    A, c, L, host = lab
    return Shop(A, c, L, host, monkeypatch)

def test_buy_on_a_second_plugin_leaves_the_first_ones_order_alone(shop):

    shop.pay(shop.buy(A1))
    shop.look()
    assert shop.states() == ["ordered", "", ""]
    shop.buy(B1)
    assert shop.states() == ["ordered", "", ""]
    assert [shop.shown(n) for n in (A1, B1, C1)] == ["ordered", "buy", "buy"]
    page = shop.page(INSTALLED)
    assert "Waiting for Alpha from Walk Up Web." in page and "Waiting for Beta" not in page
    assert 'id="order-wait-walkupweb-alpha"' in page and "#order-wait-walkupweb-alpha" in shop.page(DISCOVER)
    assert shop.c.post(f"/settings/plugins/buy/{B1}/unopened", environ_base=E).status_code == 204
    assert list(shop.waits()) == [(SID, A1)]
    shop.approve(A1)
    shop.look()
    assert shop.states() == ["ready", "", ""] and [shop.shown(n) for n in (A1, B1)] == ["add", "buy"]
    assert "Added alpha 1.0.0" in shop.add(A1) and shop.waits() == {} and TL.kept(shop.A, A1)

@pytest.mark.parametrize("n", [2, 3])
def test_every_order_of_opening_paying_and_approving(shop, n):

    names = (A1, B1, C1)[:n]
    steps = [(what, x) for x in names[:2] for what in ("open", "pay", "approve")] + [("open", x) for x in names[2:]]
    tried = 0
    shop.buy(A1)
    for i, seq in enumerate(itertools.permutations(steps)):
        if any(seq.index(("open", x)) > seq.index(("pay", x)) or seq.index(("pay", x)) > seq.index(("approve", x))
               for x in names[:2]) or (n == 3 and i % 3):
            continue
        shop.clear()
        number, want = {}, dict.fromkeys(names, "")
        for what, x in seq:
            if what == "open":
                number[x] = shop.db(lambda con: SL.opened(con, SID, x, later(shop.hours)))
            elif what == "pay":
                shop.pay(number[x])
                want[x] = "ordered"
            else:
                shop.approve(x, order="WUW-" + x.upper())
                want[x] = "ready"
            shop.look()
            assert dict(zip(names, shop.states(*names))) == want, (seq, what, x)
        assert len(set(number.values())) == len(names)
        tried += 1
    assert tried == 20 if n == 2 else tried > 20

def test_both_stores_opened_first_and_only_one_paid(shop):
    for paid, other in ((A1, B1), (B1, A1)):
        shop.clear()
        numbers = {n: shop.buy(n) for n in (A1, B1)}
        shop.pay(numbers[paid])
        shop.look()
        assert shop.states(paid, other) == ["ordered", ""]
        shop.approve(paid)
        shop.look()
        assert shop.states(paid, other) == ["ready", ""]

def test_already_paid_and_i_havent_paid_are_for_their_own_plugin(shop):
    shop.buy(A1)
    shop.buy(B1)
    form = shop.page(DISCOVER)
    assert form.count('action="/settings/plugins/bought/walkupweb"') == 2 and f'name="what" value="{B1}"' in form
    shop.said(B1, "1")
    assert shop.states() == ["", "ordered", ""]
    shop.said(A1, "1")
    page = shop.page(INSTALLED)
    assert page.count("I haven't paid") == 2 and f'name="what" value="{A1}"' in page
    shop.said(B1, "0")
    assert shop.states() == ["ordered", "", ""]
    for bad in ("", "nothing", C1):
        shop.said(bad, "0")
        assert shop.states() == ["ordered", "", ""]

def test_the_two_weeks_and_look_again_are_each_orders_own(shop):
    shop.buy(A1)
    shop.said(A1, "1")
    shop.buy(B1)
    shop.said(B1, "1")
    old = dict(kv(shop.A, f"{SL.WAIT}{SID}:{A1}"), until="2020-01-01T00:00:00Z")
    shop.db(lambda con: SL._put(con, f"{SL.WAIT}{SID}:{A1}", json.dumps(old)))
    page = shop.page(INSTALLED)
    assert "Stopped looking for Alpha from Walk Up Web after two weeks." in page and "Waiting for Beta from" in page
    shop.c.post(f"/settings/plugins/look-again/{SID}", data=dict(what=A1), environ_base=E)
    page = shop.page(INSTALLED)
    assert "Stopped looking" not in page and "Waiting for Alpha" in page and "Waiting for Beta" in page

def test_a_wait_never_told_paid_that_ended_is_said_for_its_plugin_alone(shop):
    for n in (A1, B1, C1):
        shop.buy(n)
    shop.said(C1, "1")
    old = dict(kv(shop.A, f"{SL.WAIT}{SID}:{A1}"), until="2020-01-01T00:00:00Z")
    shop.db(lambda con: SL._put(con, f"{SL.WAIT}{SID}:{A1}", json.dumps(old)))
    page = shop.page(INSTALLED)
    assert "Stopped looking for Alpha" in page and "for Beta" not in page and "Waiting for Gamma" in page
    shop.said(A1, "0")
    assert "Stopped looking" not in shop.page(INSTALLED) and shop.states() == ["", "", "ordered"]

def test_a_line_that_has_stopped_looking_can_be_removed_and_no_other(shop):

    for n in (A1, B1):
        shop.buy(n)
        shop.said(n, "1")
    assert ">Remove<" not in shop.page(INSTALLED).split('id="order-wait-', 1)[1].split("</div>", 1)[0]
    shop.said(A1, "remove")
    assert shop.states()[:2] == ["ordered", "ordered"]
    old = dict(kv(shop.A, f"{SL.WAIT}{SID}:{A1}"), until="2020-01-01T00:00:00Z")
    shop.db(lambda con: SL._put(con, f"{SL.WAIT}{SID}:{A1}", json.dumps(old)))
    assert 'value="remove"' in shop.page(INSTALLED)
    shop.said(A1, "remove")
    page = shop.page(INSTALLED)
    assert "Stopped looking" not in page and "Waiting for Beta" in page and shop.states()[1] == "ordered"
    assert kv(shop.A, f"{SL.WAIT}{SID}:{A1}") in (None, {}, "")

def test_two_approved_before_either_is_added(shop):

    for n in (A1, B1):
        shop.pay(shop.buy(n))
        shop.approve(n, order="WUW-" + n.upper())
    shop.look()
    assert shop.states() == ["ready", "ready", ""]
    home = shop.page("/")
    assert "alpha is ready to add" in home and "beta is ready to add" in home
    assert f"edit=pick-{SID}-{A1}#pick-{SID}-{A1}-dlg" in home
    page = shop.page(INSTALLED)
    ids = re.findall(r'\bid="([^"]+)"', page)
    assert f"pick-{SID}-{A1}-dlg" in ids and f"pick-{SID}-{B1}-dlg" in ids
    assert not [i for i in ids if i.startswith(("pick-", "pl-cur-pick", "pl-code-pick")) and ids.count(i) > 1]
    assert f'id="pick-{SID}-{B1}-dlg"' in shop.page(DISCOVER.replace("plugins", f"plugins?tab=installed&edit=pick-{SID}-{B1}"))
    assert "Added alpha 1.0.0" in shop.add(A1)
    assert shop.states() == ["", "ready", ""] and shop.shown(B1) == "add"
    assert "Added beta 1.0.0" in shop.add(B1) and shop.waits() == {}
    assert TL.kept(shop.A, A1)[0]["order"] == "WUW-ALPHA" and TL.kept(shop.A, B1)[0]["order"] == "WUW-BETA"

def test_a_plugin_here_takes_its_license_and_the_other_wait_goes_on(shop):
    from test_300_plugin_install import add_file
    add_file(shop.A, shop.c, shop.file(A1, kind="trial", limit="5", order="WUW-TRIAL"))
    shop.pay(shop.buy(A1))
    shop.pay(shop.buy(B1))
    shop.approve(A1)
    assert shop.look() == {SID: "license"}
    assert list(shop.waits()) == [(SID, B1)] and shop.states(A1, B1) == ["", "ordered"]
    shop.approve(B1)
    assert shop.look() == {SID: "found"} and shop.states(A1, B1) == ["", "ready"]

def test_the_license_came_by_the_sellers_page_before_the_file_was_looked_for(shop):

    make = TL.lic
    for n, o in ((B1, "WUW-BETA"), (C1, "WUW-GAMMA")):
        if n == B1:
            shop.pay(shop.buy(B1))
        else:
            shop.finish(TXN)
        shop.look()
        rec = make(shop.A, name=n, order=o)
        shop.db(lambda con, rec=rec: SL.keep_licenses(con, [rec]))
        shop.mp.setattr(TL, "lic", lambda *a, rec=rec, **k: rec)
        shop.approve(n, orders=[o] if n == B1 else [TXN, o])
        assert shop.look() == {SID: "found"} and shop.states(n) == ["ready"]
    assert "Added beta" in shop.add(B1) and shop.states() == ["", "", "ready"]

def test_added_from_its_link_ends_that_wait_only(shop):
    from test_300_plugin_install import add_file
    for n in (A1, B1):
        shop.pay(shop.buy(n))
    shop.finish(TXN)
    shop.look()
    add_file(shop.A, shop.c, shop.file(A1, orders=[TXN]))
    assert list(shop.waits()) == [(SID, B1)]

def test_files_of_an_order_tool_from_before(shop):

    for n in (A1, B1):
        shop.pay(shop.buy(n))
    shop.approve(B1, old_tool=True)
    shop.look()
    assert shop.states() == ["ordered", "ready", ""]
    shop.approve(A1, old_tool=True)
    shop.look()
    assert shop.states() == ["ready", "ready", ""]
    assert "isn't the plugin and version" in shop.add(B1) and shop.states() == ["ready", "ready", ""]
    assert "Added alpha" in shop.add(A1)

def test_the_file_of_a_plugin_whose_own_name_holds_another_answers_nothing_for_it(shop):
    shop.pay(shop.buy(A1))
    shop.host.files[f"/c/pickup/{pid_for(shop.A, A1)}.bin"] = shop.file(B1)
    shop.look()
    assert shop.states() == ["ordered", "ready", ""]
    assert shop.waits()[SID, A1].get("found") is None

def test_a_file_that_cannot_be_opened_never_hides_the_others(shop):
    for n in (A1, B1):
        shop.pay(shop.buy(n))
    shop.host.files[f"/c/pickup/{pid_for(shop.A, A1)}.bin"] = b"LAS2 broken"
    shop.host.files[f"/c/pickup/{pid_for(shop.A, B1)}.bin"] = shop.file(B1)
    shop.look()
    assert shop.states() == ["ordered", "ready", ""]
    assert shop.waits()[SID, A1]["error"] and not shop.waits()[SID, B1].get("error")

def test_a_transaction_id_names_no_plugin_when_the_seller_sells_several(shop):
    shop.pay(shop.buy(A1))
    shop.look()
    shop.buy(B1)
    shop.finish(TXN)
    assert shop.states() == ["ordered", "", ""]
    page = shop.page(INSTALLED)
    assert f"Waiting for your order from Walk Up Web (Transaction ID {TXN})." in page and "Waiting for Alpha" in page
    shop.approve(C1, order="WUW-GAMMA", orders=[TXN, "WUW-GAMMA"])
    shop.approve(A1, order="WUW-ALPHA")
    shop.look()
    assert shop.states() == ["ready", "", "ready"]
    assert set(shop.waits()) == {(SID, A1), (SID, B1), (SID, C1)}

def test_two_transaction_ids_at_once_and_a_corrected_one(shop):
    shop.finish(TXN)
    shop.finish(TXN2)
    page = shop.page(INSTALLED)
    assert TXN in page and TXN2 in page
    slip = TXN2[:-1] + "x"
    shop.finish(slip, was=TXN2)
    assert set(shop.waits()) == {(SID, "#" + TXN.upper()), (SID, "#" + slip.upper())}
    shop.finish(TXN, was=slip)
    assert set(shop.waits()) == {(SID, "#" + TXN.upper())}
    shop.approve(B1, orders=[TXN])
    shop.look()
    assert shop.states() == ["", "ready", ""] and "Added beta" in shop.add(B1) and shop.waits() == {}

def test_a_number_answers_whichever_plugin_the_list_had(shop):

    shop.sells(A1)
    shop.buy(A1)
    shop.finish(TXN)
    assert shop.states(A1) == ["ordered"]
    shop.approve(B1, orders=[TXN])
    shop.look()
    assert shop.states(A1) == [""] and set(shop.waits()) == {(SID, A1), (SID, B1)}
    assert "beta is ready to add" in shop.page("/")

def test_two_sellers_with_a_plugin_waiting_at_each(shop):
    shop.sells(A1, B1, second=(D2,))
    na, nd = shop.buy(A1), shop.buy(D2)
    shop.buy(B1)
    shop.pay(nd, at="/d/")
    shop.look()
    assert shop.states(A1, B1, D2) == ["", "", "ordered"]
    shop.pay(na)
    shop.approve(D2, at="/d/")
    assert shop.look() == {SID: "none", SID2: "found"}
    assert shop.states(A1, B1, D2) == ["ordered", "", "ready"]
    assert "Added delta" in shop.add(D2, seller=SID2) and set(shop.waits()) == {(SID, A1), (SID, B1)}

def old_row(shop, **kw):
    now = later(shop.hours)
    w = dict(plugin=A1, since=SL.now_iso(now), until=SL.now_iso(now + timedelta(days=13)), next="", error="", stopped="",
             said="yes", had=[])
    w.update(kw)
    shop.db(lambda con: SL._put(con, SL.WAIT + SID, json.dumps({k: v for k, v in w.items() if v is not None})))

def test_an_order_from_before_goes_on_and_is_written_anew_once(shop):
    old_row(shop)
    assert shop.states() == ["ordered", "", ""] and shop.shown(A1) == "ordered"
    assert kv(shop.A, SL.WAIT + SID)
    shop.buy(B1)
    assert kv(shop.A, SL.WAIT + SID) is None and shop.states() == ["ordered", "", ""]
    before = shop.waits()
    shop.said(B1, "0")
    assert shop.waits()[SID, A1] == before[SID, A1]
    shop.approve(A1)
    shop.look()
    assert shop.states() == ["ready", "", ""] and "Added alpha" in shop.add(A1)

@pytest.mark.parametrize("row, states, whats", [
    (dict(had=None, said=""), ["", "", ""], {A1}),
    (dict(plugin="", order=TXN), ["", "", ""], {"#" + TXN.upper()}),
    (dict(order=TXN), ["ordered", "", ""], {A1}),
    (dict(found=dict(name=A1, version="1.0.0", title="Alpha")), ["ready", "", ""], {A1}),
    (dict(plugin="", order=TXN, found=dict(name=B1, version="1.0.0", title="B")), ["", "ready", ""], {B1}),
    (dict(plugin=B1, number="n" * 32, found=dict(name=A1, version="1.0.0", title="Alpha")), ["ready", "", ""], {A1, B1}),
    (dict(until="2020-01-01T00:00:00Z"), ["ordered", "", ""], {A1}),
    (dict(plugin=""), ["", "", ""], set()),
])
def test_what_a_row_from_before_becomes(shop, row, states, whats):
    old_row(shop, **row)
    assert shop.states() == states and {k for _s, k in shop.waits()} == whats
    shop.page(INSTALLED)
    was = shop.waits()
    shop.db(lambda con: SL._changing(con, SID))
    assert kv(shop.A, SL.WAIT + SID) is None and shop.waits() == was and shop.states() == states

def test_a_wait_the_old_studio_mixed_up_still_gets_its_paid_plugin(shop):

    for old_tool in (True, False):
        shop.clear()
        old_row(shop, plugin=B1)
        shop.approve(A1, old_tool=old_tool)
        if not old_tool:
            shop.approve("epsilon")
        shop.look()
        assert shop.states()[0] == "ready"
        shop.said(B1, "0")
        assert shop.states() == ["ready", "", ""]

def test_a_studio_that_went_back_and_forth_keeps_both(shop):

    shop.pay(shop.buy(A1))
    shop.look()
    old_row(shop, plugin=B1)
    assert shop.states() == ["ordered", "ordered", ""]
    old_row(shop, plugin=A1, said="")
    shop.buy(C1)
    assert shop.states() == ["ordered", "", ""] and set(shop.waits()) == {(SID, A1), (SID, C1)}

def asked(shop, what="/pickup/"):
    return [r["path"] for r in shop.host.srv.requests if what in r["path"]]

def test_the_host_is_asked_for_each_file_once_a_round(shop):
    for n in (A1, B1, C1):
        shop.buy(n)
    now = later(1).astimezone(timezone.utc)

    def at(minutes):
        shop.host.srv.requests.clear()
        SL.check_waits(shop.A.connect, _put_fn(shop.A), shop.cat, now=now + timedelta(minutes=minutes))
        return sorted(asked(shop))
    every = sorted(f"/c/pickup/{pid_for(shop.A, p)}.bin" for p in (A1, B1, C1, ""))
    assert at(0) == every and len(asked(shop, "/notes/")) == 3
    assert at(20) == [] == at(28)
    assert at(29) == every
    w = dict(shop.waits()[SID, B1], next=SL.now_iso(now + timedelta(minutes=40)))
    shop.db(lambda con: SL._keep_wait(con, SID, B1, w))
    assert at(40) == every and at(58) == [] and at(69) == every
    w = dict(shop.waits()[SID, B1], next=SL.now_iso(now + timedelta(hours=9)))
    shop.db(lambda con: SL._keep_wait(con, SID, B1, w))
    assert at(100) == [p for p in every if pid_for(shop.A, B1) not in p]

def test_a_host_that_is_down_is_tried_once_and_the_rest_waits(shop, monkeypatch):
    import calsend
    for n in (A1, B1, C1):
        shop.buy(n)
    tries = []

    def down(*a, **k):
        tries.append(1)
        raise calsend.SendError("no answer")
    monkeypatch.setattr(calsend, "fetch", down)
    shop.look()
    assert len(tries) == 1 and all(w["error"] for w in shop.waits().values())
    shop.hours += .5
    SL.check_waits(shop.A.connect, _put_fn(shop.A), shop.cat, now=later(shop.hours).astimezone(timezone.utc))
    assert len(tries) == 1

def test_coming_back_looks_once_for_all_the_stores_opened(shop):
    numbers = {n: shop.buy(n) for n in (A1, B1)}
    assert shop.page(DISCOVER).count("data-look-now") == 2
    shop.pay(numbers[B1])

    def look(n):
        return shop.c.post(f"/settings/plugins/buy/{n}/look", environ_base=E).get_json()["changed"]
    assert look(A1) is False and len(asked(shop)) == 3
    assert look(B1) is True and look(A1) is False and len(asked(shop)) == 3
    assert shop.states() == ["", "ordered", ""]

def test_no_more_waits_than_the_limit_and_none_looked_for_is_dropped(shop, monkeypatch):
    monkeypatch.setattr(SL, "MAX_WAITS", 3)
    shop.buy(A1)
    shop.finish(TXN)
    shop.finish(TXN2)
    third = TXN[:-1] + "z"
    r = html.unescape(shop.finish(third).get_data(as_text=True))
    assert "already waiting for 3 orders from Walk Up Web" in r and "Nothing was sent." in r and len(shop.host.drops) == 2
    assert shop.c.get(f"/settings/plugins/buy/{B1}/go", environ_base=E).headers["Location"].endswith("tab=installed")
    assert "already waiting for 3 orders" in notice(shop.c) and len(shop.waits()) == 3
    assert shop.finish(third, was=TXN2).status_code == 302 and len(shop.waits()) == 3
    over = dict(shop.waits()[SID, A1], until="2020-01-01T00:00:00Z")
    shop.db(lambda con: SL._keep_wait(con, SID, A1, over))
    shop.buy(B1)
    assert {k for _s, k in shop.waits()} == {B1, "#" + TXN.upper(), "#" + third.upper()}

