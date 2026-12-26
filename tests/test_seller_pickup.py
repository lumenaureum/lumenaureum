import base64
import json
import os
import secrets
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_env as CE
from clockpin import CALM, NEW_YORK, NOON, freeze_clock
import test_plugin_license as TL
from test_300_plugin_install import E, NAME, add_file, confirm, notice, studio
from test_sellers import SELLER_KEY, _put_fn, b64u, entry, raw

import sellers as SL

TITLE = "Sample Tool"
LONG = "txn_01h04vsbhqc62t8hmd4z3b578c"

class Host:

    def __init__(self, tmp_path, monkeypatch, shop):
        import calsend
        from fake_calendars import _Server
        from pathlib import Path
        self.files = {}
        self.drops = []

        def fn(method, path, query, headers, body):
            if method == "GET" and path in self.files:
                return 200, {"Content-Type": "application/octet-stream"}, self.files[path]
            if method == "POST" and path == "/c/order.php":
                self.drops.append(body)
                return 200, {"Content-Type": "application/json"}, b'{"ok":true}'
            return 404, {}, b"not here"
        self.srv = _Server(tmp_path, fn)
        both = tmp_path / f"trust-{self.srv.port}.pem"
        both.write_text(Path(self.srv.cafile).read_text() + Path(shop.srv.cafile).read_text())
        monkeypatch.setattr(calsend, "CA_FILE", str(both))
        monkeypatch.setattr(SL, "PORTS", (None, 443, self.srv.port))
        monkeypatch.setattr(SL, "HOST_PORT", self.srv.port)
        self.entry = entry(host="127.0.0.1", order="order.php")

    def close(self):
        self.srv.close()

@pytest.fixture
def lab(tmp_path, monkeypatch):
    freeze_clock(monkeypatch)
    P = CE.use_test_key(monkeypatch)
    monkeypatch.setattr(TL.T, "MLKEY", CE.KEY)
    monkeypatch.setattr(P, "restart_soon", lambda: False)
    L = TL.use_license_key(monkeypatch)
    shop = CE.Shop(tmp_path, monkeypatch)
    host = Host(tmp_path, monkeypatch, shop)
    A, c = studio(tmp_path, monkeypatch)
    yield A, c, L, host
    host.close()
    shop.close()

def paid_entry(**kw):
    return dict(dict(name=NAME, title=TITLE, about="A paid plugin for the tests.", version="1.0.0", min_app="1.0",
                     price="paid", seller="walkupweb", buy="https://127.0.0.1/plugins/sample/"), **kw)

def keep_list(A, host, entries=None):
    import plugin_catalog as K
    c = dict(CE.catalog([], serial=9), sellers=[host.entry])
    c["plugins"] = entries if entries is not None else [paid_entry()]
    c = K.sign({k: v for k, v in c.items() if k != "signature_mldsa87"}, CE.KEY)
    con = A.connect()
    try:
        K.save(con, c)
        con.commit()
    finally:
        con.close()
    return c

def kv(A, key):
    con = A.connect()
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else None
    finally:
        con.close()

def buy(c):

    assert c.post(f"/settings/plugins/buy/{NAME}", environ_base=E).status_code == 200
    assert c.get(f"/settings/plugins/buy/{NAME}/go", environ_base=E).status_code == 303

def pid_for(A, plugin=""):

    import plugin_install as P
    return SL.pickup_id(SELLER_KEY, P.public_from_text(_studio_key_text(A)), plugin)

def _studio_key_text(A):
    import plugin_install as P
    con = A.connect()
    try:
        return P.plugin_key(con)
    finally:
        con.close()

NOW = datetime.combine(CALM, NOON, tzinfo=NEW_YORK)

def later(hours=1):
    return NOW + timedelta(hours=hours)

def test_paid_entries_parse_only_with_a_seller_and_a_buy_page_on_its_host(lab):
    A, c, L, host = lab
    import plugin_catalog as K
    import plugin_install as P

    def parses(e):
        cc = dict(CE.catalog([], serial=3), sellers=[host.entry], plugins=[e])
        try:
            K.parse(json.dumps(cc).encode())
            return True
        except P.Refused:
            return False
    assert parses(paid_entry())
    for bad in (dict(seller="nobody"), dict(buy="https://example.com/x/"), dict(buy="http://127.0.0.1/x/"),
                dict(buy="https://127.0.0.1/x/?a=1"), dict(buy="https://127.0.0.1/x/#a"),
                dict(buy="https://127.0.0.1:8443/x/"), dict(buy="https://u@127.0.0.1/x/"),
                dict(links=["https://127.0.0.1/a.json"]), dict(sha256="a" * 64)):
        assert not parses(paid_entry(**bad)), bad
    assert not parses({k: v for k, v in paid_entry().items() if k != "buy"})
    free = {k: v for k, v in paid_entry(price="free").items() if k not in ("seller", "buy")}
    assert not parses(free)

    assert parses(paid_entry(price_cents=4900)) and parses(paid_entry(price_cents=4950))
    for bad in (0, -100, 49.0, "4900", True, K.MAX_PRICE_CENTS + 1):
        assert not parses(paid_entry(price_cents=bad)), bad
    assert [K.price_words(dict(price_cents=v)) for v in (4900, 4950, 120000, None)] == ["$49", "$49.50", "$1,200", ""]

def test_discover_shows_paid_with_buy_and_never_offers_add(lab):
    A, c, L, host = lab
    import plugin_catalog as K
    keep_list(A, host)
    page = c.get("/settings/plugins", environ_base=E).get_data(as_text=True)

    assert TITLE in page and ">Paid<" not in page and 'id="buy-sample_tool"' in page
    assert "Pay once" not in page and "one-time" not in page.replace("one-time-code", "")
    assert "with this studio&#39;s plugin key filled in. The link also carries a random number, used once," in page
    assert "Nothing else about you or your studio is sent." in page
    assert "$" not in page.split('id="store"')[1].split("</ul>")[0]
    assert 'id="get-sample_tool' not in page
    con = A.connect()
    try:
        assert K.entry(con, NAME) is None and K.paid(con, NAME)["name"] == NAME
    finally:
        con.close()
    detail = c.get(f"/settings/plugins/catalog/{NAME}", environ_base=E).get_data(as_text=True)
    assert 'id="buy-sample_tool"' in detail and ">Buy</a>" in detail
    keep_list(A, host, [paid_entry(price_cents=4900)])
    page = c.get("/settings/plugins", environ_base=E).get_data(as_text=True)
    assert ">$49<" in page and "$49. Every update is free." in page and ">Paid<" not in page
    detail = c.get(f"/settings/plugins/catalog/{NAME}", environ_base=E).get_data(as_text=True)
    assert ">$49<" in detail and ">Buy, $49</a>" in detail and "one-time" not in detail.replace("one-time-code", "")

def test_the_pickup_id_is_the_same_from_both_sides(lab):
    A, c, L, host = lab
    import plugin_install as P
    studio_k = ec.generate_private_key(ec.SECP384R1())
    a = SL.pickup_id(studio_k, raw(SELLER_KEY))
    b = SL.pickup_id(SELLER_KEY, raw(studio_k))
    assert a == b and len(a) == 32
    assert SL.pickup_id(ec.generate_private_key(ec.SECP384R1()), raw(SELLER_KEY)) != a
    v = json.loads(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "vectors",
                                     "seller-code-v1.json")).read())
    from test_sellers import vec_key
    assert SL.pickup_id(vec_key("studio"), raw(vec_key("seller"))) == v["pickup_id"] == \
        SL.pickup_id(vec_key("seller"), raw(vec_key("studio")))
    assert SL.pickup_id(vec_key("studio"), raw(vec_key("seller")), v["pickup_plugin"]) == v["pickup_plugin_id"] == \
        SL.pickup_id(vec_key("seller"), raw(vec_key("studio")), v["pickup_plugin"]) != v["pickup_id"]

def test_after_buy_it_looks_then_offers_the_plugin_on_today(lab):
    A, c, L, host = lab
    cat = keep_list(A, host)
    buy(c)
    SL.check_waits(A.connect, _put_fn(A), cat)
    path = f"/c/pickup/{pid_for(A)}.bin"
    pickups = lambda: [r_ for r_ in host.srv.requests if "/notes/" not in r_["path"]]
    assert [r_["path"] for r_ in pickups()] == [f"/c/pickup/{pid_for(A, NAME)}.bin", path]

    sent = host.srv.requests[0]
    assert sent["method"] == "GET" and not sent.get("body") and "x-proof" not in {k.lower() for k in sent["headers"]}
    assert kv(A, SL.WAIT + "walkupweb:" + NAME).get("found") is None
    SL.check_waits(A.connect, _put_fn(A), cat)
    assert len(pickups()) == 2
    _m, data = TL.package()
    host.files[path] = TL.sealed_with(A, data, TL.lic(A), seller=None)
    SL.check_waits(A.connect, _put_fn(A), cat, now=later())
    assert kv(A, SL.WAIT + "walkupweb:" + NAME)["found"] == dict(name=NAME, version="1.0.0", title=NAME)
    home = c.get("/", environ_base=E).get_data(as_text=True)
    assert f"{NAME} is ready to add" in home
    c.post("/settings/plugins/add", data=dict(confirm(A), how="pickup", seller="walkupweb", name=NAME, turn_on="1"),
           environ_base=E)
    assert f"Added {NAME} 1.0.0" in notice(c)
    assert kv(A, SL.WAIT + "walkupweb:" + NAME) is None and TL.kept(A)

def test_it_stops_after_two_weeks_and_look_again_starts_over(lab):
    A, c, L, host = lab
    cat = keep_list(A, host)
    buy(c)
    assert SL.check_waits(A.connect, _put_fn(A), cat, now=later(24 * 15)) == {"walkupweb": None}
    assert host.srv.requests == []
    page = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
    assert "Waiting for" not in page and "Did you buy it?" not in page
    c.post("/settings/plugins/bought/walkupweb", data=dict(paid="1"), environ_base=E)
    w = kv(A, SL.WAIT + "walkupweb:" + NAME)
    w["until"] = SL.now_iso(datetime.now(timezone.utc) - timedelta(minutes=1))
    con = A.connect()
    con.execute("UPDATE settings SET value=? WHERE key=?", (json.dumps(w), SL.WAIT + "walkupweb:" + NAME))
    con.commit()
    con.close()
    page = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
    assert f"Stopped looking for {TITLE} from Walk Up Web after two weeks." in page and "Look again" in page
    c.post("/settings/plugins/look-again/walkupweb", environ_base=E)
    assert SL.looking(kv(A, SL.WAIT + "walkupweb:" + NAME))

def test_a_plugin_already_here_only_takes_the_license(lab):

    A, c, L, host = lab
    cat = keep_list(A, host)
    _m, data = TL.package()
    add_file(A, c, TL.sealed_with(A, data, TL.lic(A, kind="trial", limit="5")))
    buy(c)
    host.files[f"/c/pickup/{pid_for(A)}.bin"] = TL.sealed_with(A, data, TL.lic(A, order="WUW-PAID02"))
    assert SL.check_waits(A.connect, _put_fn(A), cat) == {"walkupweb": "license"}
    assert kv(A, SL.WAIT + "walkupweb:" + NAME) is None
    con = A.connect()
    try:
        assert L.best(con, NAME)["order"] == "WUW-PAID02"
    finally:
        con.close()
    con = A.connect()
    try:
        assert con.execute("SELECT value FROM settings WHERE key=?", (SL.NOTE + NAME,)).fetchone()[0] == "arrived"
    finally:
        con.close()
    assert "Your license for" in c.get("/", environ_base=E).get_data(as_text=True)
    c.get("/settings/plugins?tab=installed", environ_base=E)
    assert "Your license for" not in c.get("/", environ_base=E).get_data(as_text=True)

def test_a_trial_file_left_on_the_host_never_ends_the_wait_for_the_purchase(lab):

    A, c, L, host = lab
    cat = keep_list(A, host)
    _m, data = TL.package()
    trial = TL.lic(A, kind="trial", limit="5", order="WUW-TRIAL01")
    add_file(A, c, TL.sealed_with(A, data, trial))
    path = f"/c/pickup/{pid_for(A)}.bin"
    host.files[path] = TL.sealed_with(A, data, trial)
    buy(c)
    assert SL.check_waits(A.connect, _put_fn(A), cat) == {"walkupweb": "none"}
    w = kv(A, SL.WAIT + "walkupweb:" + NAME)
    assert w and SL.looking(w) and not w.get("found")
    host.files[path] = TL.sealed_with(A, data, TL.lic(A, order="WUW-PAID03"))
    assert SL.check_waits(A.connect, _put_fn(A), cat, now=later()) == {"walkupweb": "license"}
    assert kv(A, SL.WAIT + "walkupweb:" + NAME) is None

def test_a_file_for_another_plugin_is_passed_over(lab):

    A, c, L, host = lab
    cat = keep_list(A, host)
    other = "other_tool"
    _m, data = TL.package(name=other, files={f"{other}.py": b"x = 1\n"})
    path = f"/c/pickup/{pid_for(A)}.bin"
    mine = TL.lic(A, name=other, order="WUW-OTHER1")
    host.files[path] = TL.sealed_with(A, data, mine)
    con = A.connect()
    assert L.keep(con, other, mine)
    con.commit()
    con.close()
    buy(c)
    assert SL.check_waits(A.connect, _put_fn(A), cat) == {"walkupweb": "none"}
    w = kv(A, SL.WAIT + "walkupweb:" + NAME)
    assert SL.looking(w) and not w.get("found")
    con = A.connect()
    try:
        assert SL.found(con, cat) == [] and list(SL.waits(con)) == [("walkupweb", NAME)]
    finally:
        con.close()
    host.files[path] = TL.sealed_with(A, data, TL.lic(A, name=other, order="WUW-OTHER2"))
    assert SL.check_waits(A.connect, _put_fn(A), cat, now=later()) == {"walkupweb": "found"}
    con = A.connect()
    try:
        assert [f["name"] for f in SL.found(con, cat)] == [other]
    finally:
        con.close()
    w = kv(A, SL.WAIT + "walkupweb:" + NAME)
    assert SL.looking(w) and not w.get("found")

def test_a_finish_wait_takes_only_the_file_naming_its_order(lab):

    A, c, L, host = lab
    cat = keep_list(A, host)
    from latens_arca import signata as S
    _m, data = TL.package()
    path = f"/c/pickup/{pid_for(A)}.bin"
    con = A.connect()
    SL.start_waiting(con, "walkupweb", order="PROV-5551")
    con.commit()
    con.close()

    def pickup(orders):
        _kid, raw_ = TL.studio_kid(A)
        body = dict(v=1, id=secrets.token_hex(16), package=base64.b64encode(data).decode(),
                    license=TL.lic(A, order="WUW-ABCD2345"), orders=orders)
        return S.seal_studio("plugin", raw_, json.dumps(body).encode())
    host.files[path] = pickup(["WUW-ZZZZ9999"])
    assert SL.check_waits(A.connect, _put_fn(A), cat) == {"walkupweb": "found"}
    w = kv(A, SL.WAIT + "walkupweb:#PROV-5551")
    assert SL.looking(w) and not w.get("found")
    host.files[path] = pickup(["WUW-ABCD2345", "prov-5551"])
    assert SL.check_waits(A.connect, _put_fn(A), cat, now=later()) == {"walkupweb": "found"}
    assert kv(A, SL.WAIT + "walkupweb:#PROV-5551") is None
    assert kv(A, SL.WAIT + "walkupweb:" + NAME)["found"]["name"] == NAME

def test_a_file_for_another_studio_is_not_offered(lab):
    A, c, L, host = lab
    from latens_arca import signata as S
    cat = keep_list(A, host)
    buy(c)
    other = ec.generate_private_key(ec.SECP384R1())
    _m, data = TL.package()
    body = dict(v=1, id=secrets.token_hex(16), package=base64.b64encode(data).decode())
    host.files[f"/c/pickup/{pid_for(A)}.bin"] = S.seal_studio("plugin", raw(other), json.dumps(body).encode())
    SL.check_waits(A.connect, _put_fn(A), cat)
    w = kv(A, SL.WAIT + "walkupweb:" + NAME)
    assert not w.get("found") and "another studio" in w["error"]

def test_licenses_on_the_page_are_kept_and_others_ignored(lab):
    A, c, L, host = lab
    con = A.connect()
    try:
        good, other = TL.lic(A), TL.lic(A, studio="0" * 16)
        assert SL.keep_licenses(con, SL.licenses_of({"licenses": [{"record": good}, {"record": other}, "x", {}]})) \
            == [NAME]
        con.commit()
        assert [x["id"] for x in L.kept(con, NAME)] == [good["id"]]
        assert con.execute("SELECT value FROM settings WHERE key=?", (SL.NOTE + NAME,)).fetchone()[0] == "arrived"
        assert SL.keep_licenses(con, [good]) == []
    finally:
        con.close()

def test_a_transaction_id_is_recognized_and_sends_only_the_sealed_order(lab):
    A, c, L, host = lab
    from latens_arca import signata as S
    keep_list(A, host)
    r = c.post("/settings/plugins/add", data=dict(confirm(A), how="link", link=LONG), environ_base=E)
    assert r.status_code == 302 and "/settings/plugins/finish" in r.headers["Location"]
    assert host.srv.requests == []
    page = c.get(r.headers["Location"], environ_base=E).get_data(as_text=True).replace("&#39;", "'")
    assert "Finish your order from Walk Up Web" in page and f'value="{LONG}"' in page
    assert "this studio's plugin key (it can only lock things to this studio)" in page and "Nothing else is sent." in page
    c.post("/settings/plugins/finish", data=dict(seller="walkupweb", o="325-10103"), environ_base=E)
    assert host.drops == []
    c.post("/settings/plugins/finish", data=dict(seller="walkupweb", o=LONG), environ_base=E)
    assert len(host.drops) == 1 and f"Sent, for Transaction ID {LONG}." in notice(c)
    d = urllib.parse.parse_qs(host.drops[0].decode())
    assert set(d) == {"d", "s"} and d["s"] == [SL.order_slot(LONG)]
    assert SL.order_slot(" ord-12345") == SL.order_slot("ORD-12345") == \
        "fa9bee8b267b57158de10fc352842d45"
    env = base64.urlsafe_b64decode(d["d"][0] + "==")
    body = json.loads(S.open_studio("order", {S.kid_of(raw(SELLER_KEY)): SELLER_KEY}, env))
    assert body == dict(v=1, order=LONG, key=_studio_key_text(A))
    w = kv(A, SL.WAIT + "walkupweb:#" + LONG.upper())
    assert w["order"] == LONG and SL.looking(w)

def test_an_id_typed_before_the_plugin_list_is_kept_on_the_page(lab):
    A, c, L, host = lab
    r = c.post("/settings/plugins/add", data=dict(confirm(A), how="link", link=LONG), environ_base=E)
    page = c.get(r.headers["Location"], environ_base=E).get_data(as_text=True)
    assert "Get the plugin list" in page and LONG in page
    assert host.srv.requests == []

def test_a_seller_entry_may_name_its_order_script():
    e = entry(order="order.php")
    assert SL.entry_ok(e) and SL.entry_ok(entry())
    assert not SL.entry_ok(entry(order="../x.php")) and not SL.entry_ok(entry(other="x"))

