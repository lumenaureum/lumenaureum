import base64
import html
import json
import os
import re
import sys
import urllib.parse

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_env as CE
import test_plugin_license as TL
from test_300_plugin_install import E, NAME, add_file, confirm, notice
from test_seller_pickup import TITLE, _studio_key_text, keep_list, kv, lab, later, paid_entry, pid_for
from test_sellers import SELLER_KEY, _put_fn, raw

import sellers as SL

WAIT = SL.WAIT + "walkupweb:" + NAME
TXN = "txn_01h04vsbhqc62t8hmd4z3b578c"

def get(c, path):
    r = c.get(path, environ_base=E)
    return html.unescape(r.get_data(as_text=True))

def discover(c):
    return get(c, "/settings/plugins")

def installed(c):
    return get(c, "/settings/plugins?tab=installed")

def left_for_the_store(c):
    assert c.get(f"/settings/plugins/buy/{NAME}/go", environ_base=E).status_code == 303

def finish(c, o):
    return c.post("/settings/plugins/finish", data=dict(seller="walkupweb", o=o), environ_base=E)

def sent(host):

    from latens_arca import signata as S
    form = urllib.parse.parse_qs(host.drops[-1].decode())
    env = base64.urlsafe_b64decode(form["d"][0] + "==")
    return json.loads(S.open_studio("order", {S.kid_of(raw(SELLER_KEY)): SELLER_KEY}, env)), form["s"][0]

def test_buy_is_a_link_to_the_studios_own_page_and_waits_for_nothing_yet(lab):
    A, c, _L, host = lab
    keep_list(A, host, [paid_entry(price_cents=9900)])
    page = discover(c)
    assert re.search(rf'href="/settings/plugins/buy/{NAME}" target="_blank" data-store [^>]*id="buy-{NAME}">Buy, \$99</a>', page)
    assert f'action="/settings/plugins/buy/{NAME}"' not in page
    for r in (c.get(f"/settings/plugins/buy/{NAME}", environ_base=E),
              c.post(f"/settings/plugins/buy/{NAME}", environ_base=E)):
        body = html.unescape(r.get_data(as_text=True))
        assert r.status_code == 200 and "Location" not in r.headers
        assert re.search(rf'href="/settings/plugins/buy/{NAME}/go" id="store-go"', body)
        csp = r.headers["Content-Security-Policy"]
        assert "form-action 'self'" in csp and "127.0.0.1" not in csp and "https:" not in csp
    assert kv(A, WAIT) is None and "Your browser opened the store" not in discover(c)
    go = f"/settings/plugins/buy/{NAME}/go"
    assert c.get(go, environ_base=E, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403 and kv(A, WAIT) is None
    u = urllib.parse.urlsplit(c.get(go, environ_base=E).headers["Location"])
    assert f"{u.scheme}://{u.netloc}{u.path}" == "https://127.0.0.1/plugins/sample/"
    assert urllib.parse.parse_qs(u.query) == {"key": [_studio_key_text(A)]}
    w = kv(A, WAIT)
    assert w["plugin"] == NAME and SL.looking(w) and host.srv.requests == []

def test_a_store_that_did_not_open_takes_the_waiting_back(lab):
    A, c, _L, host = lab
    keep_list(A, host)

    def unopened():
        assert c.post(f"/settings/plugins/buy/{NAME}/unopened", environ_base=E).status_code == 204
    left_for_the_store(c)
    unopened()
    assert kv(A, WAIT) is None and f'id="buy-{NAME}"' in discover(c)
    left_for_the_store(c)
    c.post("/settings/plugins/bought/walkupweb", data=dict(paid="0"), environ_base=E)
    left_for_the_store(c)
    unopened()
    assert kv(A, WAIT)["said"] == "no" and SL.looking(kv(A, WAIT))
    c.post("/settings/plugins/bought/walkupweb", data=dict(paid="1"), environ_base=E)
    unopened()
    assert kv(A, WAIT)["said"] == "yes"

def test_the_card_says_where_the_order_stands_instead_of_buy(lab):
    A, c, _L, host = lab
    cat = keep_list(A, host, [paid_entry(price_cents=9900)])
    left_for_the_store(c)
    detail = f"/settings/plugins/catalog/{NAME}"
    for page in (discover(c), get(c, detail)):
        assert f'id="buy-{NAME}"' in page and "Already paid?" in page and "Did you buy it?" not in page
    page = installed(c)
    assert 'id="order-wait-walkupweb' not in page and "Waiting for" not in page
    assert SL.looking(kv(A, WAIT))
    left_for_the_store(c)
    c.post("/settings/plugins/bought/walkupweb", data=dict(paid="1"), environ_base=E)
    for page in (discover(c), get(c, detail)):
        assert "Ordered, waiting for approval" in page and f'id="buy-{NAME}"' not in page
    assert f"Waiting for {TITLE} from Walk Up Web." in installed(c)
    _m, data = TL.package()
    host.files[f"/c/pickup/{pid_for(A)}.bin"] = TL.sealed_with(A, data, TL.lic(A), seller=None)
    SL.check_waits(A.connect, _put_fn(A), cat, now=later())
    for page in (discover(c), get(c, detail)):
        assert "Ready to add" in page and f'id="add-{NAME}"' in page and f'id="buy-{NAME}"' not in page
    c.post("/settings/plugins/add", data=dict(confirm(A), how="pickup", seller="walkupweb", name=NAME, turn_on="1"),
           environ_base=E)
    assert f'id="buy-{NAME}"' not in discover(c)

def test_a_store_opened_and_left_two_weeks_ago_offers_buy_again(lab):
    A, c, _L, host = lab
    cat = keep_list(A, host)
    con = A.connect()
    try:
        SL.opened(con, "walkupweb", NAME, now=later(-24 * 20))
        assert SL.order_state(con, cat, NAME)["state"] == ""
        SL.say(con, "walkupweb", NAME, "yes")
        assert SL.order_state(con, cat, NAME)["state"] == "ordered"
        con.commit()
    finally:
        con.close()
    assert "Stopped looking for" in installed(c) and "Look again" in installed(c)

def test_only_the_transaction_id_finishes_an_order(lab):

    A, c, _L, host = lab
    keep_list(A, host)
    form = get(c, "/settings/plugins/finish")
    assert "It's in your receipt email and starts with txn_." in html.unescape(form) and "link you copied" not in form
    assert 'name="email"' not in form and "order number" not in form
    for bad, words in (("325-10103", "That is the invoice number. Enter the Transaction ID from your receipt email instead. "
                                     "It starts with txn_."), ("167349-10003", "That is the invoice number."),
                       ("txn_01h04", "That doesn't look like a Transaction ID."), ("WUW-54MGTCFH", "doesn't look like a"),
                       ("order 12", "doesn't look like a"), ("txn_01h04vsbhqc62t8hmd4z3b57!c", "doesn't look like a")):
        page = html.unescape(finish(c, bad).get_data(as_text=True))
        assert words in page and "Nothing was sent." in page and host.drops == [] and kv(A, WAIT) is None, bad
        assert f'value="{bad}"' in page
    assert finish(c, f"  {TXN[:12]}\n{TXN[12:]} ").status_code == 302
    said, slot = sent(host)
    assert said == dict(v=1, order=TXN, key=_studio_key_text(A)) and slot == SL.order_slot(TXN)
    with pytest.raises(SL.NotOpened):
        SL.send_order(host.entry, "325-10103", _studio_key_text(A))
    assert len(host.drops) == 1

def test_a_link_finishes_nothing(lab):

    A, c, _L, host = lab
    keep_list(A, host)
    for link in (f"https://127.0.0.1:{host.srv.port}/c/finish#o={TXN}", "https://example.com/c/finish#o=" + TXN):
        page = html.unescape(finish(c, link).get_data(as_text=True))
        assert "That doesn't look like a Transaction ID." in page and host.drops == [] and kv(A, WAIT) is None

def test_the_id_typed_is_shown_and_can_be_corrected(lab):
    A, c, _L, host = lab
    host.entry["contact"] = "help@example.com"
    keep_list(A, host)
    wrong = TXN[:-1] + "d"
    finish(c, wrong)
    assert wrong in notice(c)
    page = installed(c)
    assert f"Waiting for your order from Walk Up Web (Transaction ID {wrong})." in page
    assert "If it isn't here after two business days, write to" in page and "mailto:help@example.com" in page
    assert "give this Transaction ID" in page and "order number" not in page
    assert "Ordered, waiting for approval" in discover(c)
    link = re.search(rf'href="(/settings/plugins/finish[^"]*)"[^>]*id="order-change-walkupweb-{wrong.upper()}"', page)[1]
    form = get(c, link)
    assert f'id="finish-order" name="o" value="{wrong}"' in form and f'name="was" value="{wrong}"' in form
    c.post("/settings/plugins/finish", data=dict(seller="walkupweb", o=TXN, was=wrong), environ_base=E)
    page = installed(c)
    assert f"(Transaction ID {TXN})" in page and wrong not in page

def test_a_busy_host_says_when_to_try_again(lab, monkeypatch):
    import calsend
    A, c, _L, host = lab
    keep_list(A, host)
    monkeypatch.setattr(calsend, "fetch", lambda *a, **k: (429, {}, b""))
    page = html.unescape(finish(c, TXN).get_data(as_text=True))
    assert "try again in an hour" in page and kv(A, WAIT) is None

def test_finish_your_order_is_in_sight_and_asks_no_password(lab):
    A, c, _L, host = lab
    assert "Bought already" not in discover(c)
    page = get(c, "/settings/plugins/finish?o=325-10103")
    assert "Get the plugin list" in page and 'name="to" value="finish"' in page and 'name="o" value="325-10103"' in page
    r = c.post("/settings/plugins/add", data=dict(how="add", link=TXN), environ_base=E)
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/settings/plugins/finish?o={TXN}")
    keep_list(A, host)
    assert "Bought already" in discover(c) and 'href="/settings/plugins/finish"' in discover(c) and 'href="/settings/plugins/finish"' in installed(c)
    r = c.post("/settings/plugins/add", data=dict(how="add", link=TXN), environ_base=E)
    assert r.headers["Location"].endswith(f"/settings/plugins/finish?o={TXN}")
    r = c.post("/settings/plugins/add", data=dict(how="add", link=" 325-10103 "), environ_base=E)
    assert r.headers["Location"].endswith("/settings/plugins/finish?o=325-10103")
    assert 'type="url"' not in installed(c).split('id="pl-link"')[0].rsplit("<input", 1)[1]
    r = c.post("/settings/plugins/add", data=dict(how="add", link="https://127.0.0.1/x.zip"), environ_base=E)
    assert "/finish" not in r.headers["Location"]

def test_browse_from_the_finish_page_comes_back_to_it(lab, monkeypatch):
    A, c, _L, host = lab
    r = c.post("/settings/plugins/browse", data=dict(to="finish", o="325-10103"), environ_base=E)
    assert r.headers["Location"].endswith("/settings/plugins/finish?o=325-10103")

def test_one_order_number_and_the_plugins_own_name(lab):

    A, c, L, host = lab
    cat = keep_list(A, host)
    _m, data = TL.package()
    add_file(A, c, TL.sealed_with(A, data, TL.lic(A, kind="trial", limit="5")))
    con = A.connect()
    con.execute("DELETE FROM settings WHERE key=?", (f"plugin_label_{NAME}",))
    con.commit()
    con.close()
    left_for_the_store(c)
    path = f"/c/pickup/{pid_for(A)}.bin"
    from latens_arca import signata as S
    import plugin_install as P
    rec = TL.lic(A, order="WUW-PAID0002")
    body = dict(v=1, id="ab" * 16, package=base64.b64encode(data).decode(), license=rec, orders=[TXN, "WUW-PAID0002"])
    host.files[path] = S.seal_studio("plugin", P.public_from_text(_studio_key_text(A)), json.dumps(body).encode())
    assert SL.check_waits(A.connect, _put_fn(A), cat) == {"walkupweb": "license"}
    assert f"Your license for {TITLE} arrived" in get(c, "/")
    con = A.connect()
    try:
        assert SL.order_name(con, "WUW-PAID0002") == TXN and SL.order_name(con, "OTHER-1") == "OTHER-1"
        assert L.best(con, NAME)["order"] == "WUW-PAID0002"
    finally:
        con.close()

def test_a_plugin_removed_after_buying_is_never_offered_for_sale_again(lab):
    A, c, _L, host = lab
    keep_list(A, host, [paid_entry(price_cents=9900)])
    _m, data = TL.package()
    add_file(A, c, TL.sealed_with(A, data, TL.lic(A)))
    assert "You can add it again from the link in your order email" in installed(c)
    c.post("/settings/plugins/remove", data=dict(confirm(A), name=NAME), environ_base=E)
    page = discover(c)
    assert f'id="buy-{NAME}"' not in page and "Add it again" in page
    assert "Add it again from the link in your order email." in page

def test_a_plugin_that_is_on_is_not_offered_turn_on(lab, monkeypatch):
    A, c, _L, _host = lab
    monkeypatch.setattr(A, "plugin_on", lambda n: True)
    monkeypatch.setattr(A, "PLUGINS_LOADED", [dict(name=NAME)])
    monkeypatch.setitem(A.SWITCHES, NAME, dict(links=[]))
    with A.app.test_request_context("/"):
        assert A._open_link(NAME)[1] == "See it in Installed"
        monkeypatch.setattr(A, "plugin_on", lambda n: False)
        assert A._open_link(NAME)[1] == "Turn on"

def test_a_refund_is_said_where_the_plugin_is(lab):
    A, c, _L, host = lab
    keep_list(A, host)
    _m, data = TL.package()
    add_file(A, c, TL.sealed_with(A, data, TL.lic(A)))
    page = dict(plugins=[dict(name=NAME, title=TITLE, version="1.0.0", file="ab" * 12 + ".bin",
                              note=dict(lines=[f"You were refunded for {TITLE}.\x1b[2J", "Updates <b>stopped</b>.", 7]))])
    listed = SL.plugins_of(page)
    assert listed[0]["note"] == [f"You were refunded for {TITLE}.[2J", "Updates <b>stopped</b>."]
    con = A.connect()
    try:
        SL._put(con, SL.LINK + "walkupweb", json.dumps(dict(link="x", plugin=NAME, added="")))
        SL.mark_plugin(con, NAME, "walkupweb")
        SL._put(con, SL.STATE + "walkupweb", json.dumps(dict(plugins=listed)))
        con.commit()
    finally:
        con.close()
    body = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
    assert f"You were refunded for {TITLE}." in body and "Updates &lt;b&gt;stopped" in body
    assert f'href="/settings/plugins/buy/{NAME}"' in body and ">Buy again</a>" in body
    left_for_the_store(c)
    c.post("/settings/plugins/bought/walkupweb", data=dict(paid="1"), environ_base=E)
    page = installed(c)
    assert "Buy again" not in page and f"Waiting for {TITLE} from Walk Up Web." in page

def test_the_list_190_reads_is_never_taken_for_this_one(lab):
    import plugin_catalog as K
    import plugin_install as P
    c190 = {k: v for k, v in CE.catalog([], serial=12).items() if k != "list"}
    con = lab[0].connect()
    try:
        with pytest.raises(P.Refused, match="isn't Lumen Aureum's plugin list"):
            K.check(json.dumps(K.sign(c190, CE.KEY)).encode(), con)
        for bad in (1, 3, True, "2", None):
            with pytest.raises(P.Refused):
                K.check(json.dumps(K.sign(dict(c190, list=bad), CE.KEY)).encode(), con)
        assert K.check(json.dumps(CE.catalog([], serial=12)).encode(), con)["list"] == 2
    finally:
        con.close()

def test_a_pickup_file_without_a_license_never_moves_the_kept_page_link(lab):

    A, c, _L, host = lab
    keep_list(A, host)
    link = f"https://127.0.0.1:{host.srv.port}/c/#p={{}}&k=" + "A" * 43
    mine, theirs = (link.format("p-" + ch * 23) for ch in "Ab")
    con = A.connect()
    try:
        SL._put(con, SL.LINK + "walkupweb", json.dumps(dict(link=mine, plugin="other", added="")))
        SL.start_waiting(con, "walkupweb", plugin=NAME)
        w = SL.waits(con)["walkupweb", NAME]
        SL._put(con, WAIT, json.dumps(dict(w, found=dict(name=NAME, version="1.0.0", title=TITLE))))
        con.commit()
    finally:
        con.close()
    _m, data = TL.package(licensed=False)
    host.files[f"/c/pickup/{pid_for(A)}.bin"] = TL.sealed_with(A, data, None, seller=theirs)
    c.post("/settings/plugins/add", data=dict(confirm(A), how="pickup", seller="walkupweb", name=NAME), environ_base=E)
    assert kv(A, SL.LINK + "walkupweb")["link"] == mine

def test_a_sellers_host_cannot_keep_the_studio_working_past_the_check():
    import time
    with pytest.raises(SL.NotOpened):
        SL.work("ab" * 16, 60, 1, time.monotonic() + 0.2)

def test_a_sellers_contact_is_an_address_or_the_entry_is_refused(lab):
    e = lab[3].entry
    assert SL.entry_ok(dict(e, contact="contact@walkupweb.com"))
    for bad in ("", "x", "a@b", "a@b.com?subject=x", "a b@c.com", 'a"@c.com', 7):
        assert not SL.entry_ok(dict(e, contact=bad)), bad

