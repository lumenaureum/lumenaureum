import base64
import hashlib
import json
import os
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import latens_arca
from latens_arca import linkfiles

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_env as CE
from clockpin import CALM, NEW_YORK, NOON, freeze_clock
from test_300_plugin_install import E, FILES, NAME, add_file, notice, studio

import sellers as SL

ROOT = Path(__file__).resolve().parent.parent
V = json.loads((ROOT / "tests" / "vectors" / "seller-code-v1.json").read_text())
HOST_HOUR = int(datetime.combine(CALM, NOON, tzinfo=NEW_YORK).timestamp()) // 3600

def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

def raw(k):
    return k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

def vec_key(who):
    return ec.derive_private_key(int(V[who]["private_hex"], 16), ec.SECP384R1())

SELLER_KEY = ec.generate_private_key(ec.SECP384R1())

SCRIPT = "page.php"
WORD = "por" + "tal"

def entry(host="lumenaureum.org", path="/c/", key=None, **kw):
    return dict(dict(id="walkupweb", name="Walk Up Web", host=host, path=path, script=SCRIPT,
                     key=b64u(raw(key or SELLER_KEY))), **kw)

def a_link(host="lumenaureum.org", path="/c/", lid=None, lkey=None, extra=""):
    return f"https://{host}{path}#p={lid or 'p-' + 'A' * 23}&k={lkey or b64u(bytes(32))}{extra}"

def test_the_code_vectors_hold_both_ways():

    assert hashlib.sha256(latens_arca.asset("codeword_words.txt")).hexdigest() == V["words_sha256"]
    studio_k, seller_k = vec_key("studio"), vec_key("seller")
    assert b64u(raw(studio_k)) == V["studio"]["public"] and b64u(raw(seller_k)) == V["seller"]["public"]
    for c in V["cases"]:
        w = SL.code_words(studio_k, raw(seller_k), c["link_id"], c["generation"])
        assert w == c["words"] == SL.code_words(seller_k, raw(studio_k), c["link_id"], c["generation"])
        assert len(w.split()) == 5 and all(x in SL.WORD_LIST for x in w.split())
        k = SL.page_key(c["link_key"], c["link_id"], w)
        assert k.hex() == c["page_key_hex"] and SL.proof_of(k) == c["proof"]
    s = V["sampling"]
    assert SL.pick_words(bytes.fromhex(s["seed_hex"]), [str(i) for i in range(s["list_length"])]).split() == s["picks"]

    ws = {SL.code_words(studio_k, raw(seller_k), c["link_id"], c["generation"]) for c in V["cases"]}
    assert len(ws) == len(V["cases"])
    other = ec.generate_private_key(ec.SECP384R1())
    assert SL.code_words(other, raw(seller_k), V["cases"][0]["link_id"], 1) != V["cases"][0]["words"]

def test_the_page_key_is_the_gallery_passphrase_key():

    from plugins import gallery as G
    c = V["cases"][0]
    k = base64.urlsafe_b64decode(G.codeword_key(c["link_key"], c["link_id"], c["words"]) + "=")
    assert k == SL.page_key(c["link_key"], c["link_id"], c["words"])

def test_the_code_refuses_keys_off_the_curve_and_bad_input():
    k = vec_key("studio")
    bad = bytearray(raw(vec_key("seller")))
    bad[-1] ^= 1
    with pytest.raises(ValueError):
        SL.code_words(k, bytes(bad), "p-" + "A" * 23, 1)
    for lid, gen in (("p-short", 1), ("p-" + "A" * 23, 0), ("p-" + "A" * 23, "1")):
        with pytest.raises(ValueError):
            SL.code_words(k, raw(vec_key("seller")), lid, gen)

def test_the_check_runs_on_the_gallery_schedule():
    from plugins import gallery as G
    assert SL.EVERY == G.SYNC_MIN * 60

def test_a_link_must_be_exactly_under_the_seller_entry():
    e = entry()
    p = SL.parse_link(a_link(), e)
    assert p == dict(base="https://lumenaureum.org/c/", id="p-" + "A" * 23, key=b64u(bytes(32)), gen=1)
    assert SL.parse_link(a_link(extra="&g=3"), e)["gen"] == 3
    assert SL.parse_link(a_link(host="LumenAureum.ORG"), e)["base"] == "https://lumenaureum.org/c/"
    assert SL.parse_link(a_link(host="lumenaureum.org:443"), e)
    assert SL.parse_link(a_link(path="/c/deeper/"), e)["base"] == "https://lumenaureum.org/c/deeper/"
    refused = [
        a_link().replace("https://", "http://"),
        a_link(host="buyer@lumenaureum.org"), a_link(host="u:pw@lumenaureum.org"),
        a_link(host="lumenaureum.org:8443"),
        a_link(host="evil-lumenaureum.org"), a_link(host="www.lumenaureum.org"),
        a_link(host="lumenaureum.org.example"), a_link(host="lumenaureum.orq"),
        a_link(path="/"), a_link(path="/other/"), a_link(path="/c/../x/"), a_link(path="/c"),
        a_link().replace("/c/#", "/c/?x=1#"),
        a_link().split("#")[0],
        a_link(extra="&x=1"), a_link(extra="&p=p-" + "B" * 23),
        a_link(extra="&g=0"), a_link(extra="&g=01"), a_link(extra="&g=-1"), a_link(extra="&g=1e3"),
        a_link(lid="p-short"), a_link(lkey="short"), a_link(lkey=b64u(bytes(31))),
        a_link(host="lumenaureum.org".replace("o", "\u00f6", 1)), a_link() + " ", a_link().replace("/c/", "/c\\/"),
        "", None, a_link() + "x" * SL.MAX_LINK,
    ]
    for bad in refused:
        assert SL.parse_link(bad, e) is None, bad
    assert SL.seller_for(a_link(), {"sellers": [e]})[0] == e
    assert SL.seller_for(a_link(host="example.com"), {"sellers": [e]}) == (None, None)
    assert SL.seller_for(a_link(), None) == (None, None)

def test_the_plugin_list_checks_its_sellers(monkeypatch):
    import plugin_catalog as K
    CE.use_test_key(monkeypatch)

    def listed(sellers):
        c = CE.catalog([], serial=1)
        c = dict(c, sellers=sellers)
        return json.dumps(K.sign(c, CE.KEY)).encode()
    assert K.parse(listed([entry()]))["sellers"] == [entry()]
    bad_point = bytearray(raw(SELLER_KEY))
    bad_point[-1] ^= 1
    for bad in ([entry(extra="x")], [entry(), entry()], [entry(host="Upper.Example")], [entry(path="c/")],
                [entry(key=None) | dict(key=b64u(bytes(bad_point)))], [entry(script="../x.php")],
                [entry(name="")], [entry(id="Walk Up")], "walkupweb", [entry()] * (SL.MAX_SELLERS + 1)):
        with pytest.raises(K.Refused):
            K.parse(listed(bad))
    assert "sellers" not in K.parse(json.dumps(CE.catalog([])).encode())

class Page:

    def __init__(self, tmp_path, monkeypatch, studio_raw, shop=None, lid=None, gen=1):
        import calsend
        from fake_calendars import _Server
        self.lid = lid or "p-" + secrets.token_urlsafe(17)[:23]
        self.lkey = b64u(secrets.token_bytes(32))
        self.gen = gen
        self.words = SL.code_words(SELLER_KEY, studio_raw, self.lid, gen)
        self.key = SL.page_key(self.lkey, self.lid, self.words)
        self.thread = []
        self.busy = 0
        self.blobs = []
        self.files = {}

        def fn(method, path, query, headers, body):
            if method == "GET" and path == "/c/" + SCRIPT and query.get("p") == self.lid and \
                    query.get("f") in self.files and set(query) == {"p", "f"}:
                return 200, {"Content-Type": "application/octet-stream"}, self.files[query["f"]]
            if self.busy:
                self.busy -= 1
                return 429, {"X-Work": f"8 {HOST_HOUR}"}, b""
            ok = (method == "GET" and path == "/c/" + SCRIPT and query == {"p": self.lid, "f": "manifest.bin"}
                  and headers.get("x-proof") == SL.proof_of(self.key))
            if "x-work" in headers:
                ok = ok and SL.work(headers["x-proof"], 8, int(headers["x-work"].split("-")[0])) is not None
            if not ok:
                return 302, {"Location": "/la-support/"}, b""
            blob = self.sealed()
            self.blobs.append(blob)
            return 200, {"Content-Type": "application/octet-stream"}, blob
        self.srv = _Server(tmp_path, fn)
        both = tmp_path / f"trust-{self.srv.port}.pem"
        both.write_text(Path(self.srv.cafile).read_text() + (Path(shop.srv.cafile).read_text() if shop else ""))
        monkeypatch.setattr(calsend, "CA_FILE", str(both))
        monkeypatch.setattr(SL, "PORTS", (None, 443, self.srv.port))
        self.entry = entry(host="127.0.0.1")
        self.link = f"https://127.0.0.1:{self.srv.port}/c/#p={self.lid}&k={self.lkey}" + (f"&g={gen}" if gen > 1
                                                                                           else "")

    def sealed(self):
        body = json.dumps(dict(v=1, kind="page", company="Walk Up Web", thread=self.thread,
                               plugins=getattr(self, "plugins", []))).encode()
        return linkfiles.seal_file(self.key, "manifest.bin", body)

    def close(self):
        self.srv.close()

def sealed_plugin(A, link=None, name=NAME, version="1.0.0", data=None):

    import plugin_install as P
    from latens_arca import signata as S
    if data is None:
        files = FILES if name == NAME else {f"{name}.py": b"def register(ctx):\n    pass\n"}
        _m, data = CE.package(name, files, version=version)
    con = A.connect()
    try:
        pub = P.public_from_text(P.plugin_key(con))
    finally:
        con.close()
    body = dict(v=1, id=secrets.token_hex(16), package=base64.b64encode(data).decode(),
                license={"format": "lumenaureum-license/1", "id": "0" * 32})
    if link:
        body["seller"] = link
    return S.seal_studio("plugin", pub, json.dumps(body).encode()), pub

def keep_list(A, sellers_):
    import plugin_catalog as K
    c = K.sign(dict(CE.catalog([], serial=7), sellers=sellers_), CE.KEY)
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

def today_lines(c):
    return c.get("/", environ_base=E).get_data(as_text=True)

@pytest.fixture
def shop(tmp_path, monkeypatch):
    freeze_clock(monkeypatch)
    P = CE.use_test_key(monkeypatch)
    monkeypatch.setattr(P, "restart_soon", lambda: False)
    s = CE.Shop(tmp_path, monkeypatch)
    yield s
    s.close()

def test_adding_a_sealed_plugin_keeps_its_seller_link(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, raw(ec.generate_private_key(ec.SECP384R1())), shop)
    try:
        keep_list(A, [pg.entry])
        env, _pub = sealed_plugin(A, pg.link)
        add_file(A, c, env)
        assert f"Added {NAME} 1.0.0." in notice(c)
        kept = kv(A, SL.LINK + "walkupweb")
        assert kept["link"] == pg.link and kept["plugin"] == NAME
        assert pg.srv.requests == [] and shop.requests == []

        import plugin_install as P
        con = A.connect()
        try:
            rec = con.execute("SELECT value FROM settings WHERE key=?", (P.SETTING + NAME,)).fetchone()[0]
        finally:
            con.close()
        assert pg.link not in rec and "lumenaureum-license" not in rec
    finally:
        pg.close()

def test_adding_it_from_a_link_keeps_the_seller_link_too(shop, tmp_path, monkeypatch):
    from test_300_plugin_install import confirm
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, raw(ec.generate_private_key(ec.SECP384R1())), shop)
    try:
        keep_list(A, [pg.entry])
        shop.routes["/files/0123abcd.bin"] = sealed_plugin(A, pg.link)[0]
        c.post("/settings/plugins/add", data=dict(confirm(A), how="link", link=shop.url + "/files/0123abcd.bin"),
               environ_base=E)
        assert f"Added {NAME} 1.0.0." in notice(c)
        assert kv(A, SL.LINK + "walkupweb")["link"] == pg.link
    finally:
        pg.close()

def test_a_sealed_file_without_the_sellers_license_never_replaces_the_kept_link(shop, tmp_path, monkeypatch):

    import test_plugin_license as TL
    monkeypatch.setattr(TL.T, "MLKEY", CE.KEY)
    L = TL.use_license_key(monkeypatch)
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, raw(ec.generate_private_key(ec.SECP384R1())), shop)
    try:
        cat = keep_list(A, [pg.entry])
        add_file(A, c, sealed_plugin(A, pg.link)[0])
        assert kv(A, SL.LINK + "walkupweb")["link"] == pg.link
        bogus = pg.link.rsplit("#", 1)[0] + "#p=p-" + "x" * 23 + "&k=" + "y" * 43
        assert SL.seller_for(bogus, cat)[0]
        add_file(A, c, sealed_plugin(A, bogus, name="free_gift")[0])
        assert "Added free_gift 1.0.0." in notice(c)
        assert kv(A, SL.LINK + "walkupweb")["link"] == pg.link
        from latens_arca import signata as S
        _m, data = TL.package(name="paid_one", files={"paid_one.py": b"def register(ctx):\n    pass\n"})
        _kid, raw_ = TL.studio_kid(A)
        body = dict(v=1, id=secrets.token_hex(16), package=base64.b64encode(data).decode(),
                    license=TL.lic(A, name="paid_one"), seller=bogus)
        add_file(A, c, S.seal_studio("plugin", raw_, json.dumps(body).encode()))
        assert kv(A, SL.LINK + "walkupweb")["link"] == bogus
        con = A.connect()
        try:
            assert L.best(con, "paid_one")
        finally:
            con.close()
    finally:
        pg.close()

def test_a_link_no_seller_entry_names_is_not_kept(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    keep_list(A, [entry()])
    shop.publish(K_sign(dict(CE.catalog([], serial=8), sellers=[entry()])))
    for link in ("https://example.com/c/#p=p-" + "A" * 23 + "&k=" + b64u(bytes(32)),
                 "https://lumenaureum.org.example/c/#p=p-" + "A" * 23 + "&k=" + b64u(bytes(32)),
                 "not a link"):
        env, _pub = sealed_plugin(A, link)
        con = A.connect()
        con.execute("DELETE FROM settings WHERE key LIKE 'plugin_package_%'")
        con.commit()
        con.close()
        add_file(A, c, env)
        assert f"Added {NAME} 1.0.0." in notice(c)
        assert kv(A, SL.LINK + "walkupweb") is None and shop.requests == []

    shop.srv.requests.clear()
    con = A.connect()
    con.execute("DELETE FROM settings WHERE key LIKE 'plugin_package_%'")
    con.commit()
    con.close()
    add_file(A, c, sealed_plugin(A)[0])
    assert f"Added {NAME} 1.0.0." in notice(c) and shop.requests == []

def K_sign(c):
    import plugin_catalog as K
    return K.sign(c, CE.KEY)

ASK = ("came from 127.0.0.1 with a link to your page there, where they answer your questions and post new "
       "versions.", "To use it, Lumen Aureum would like to check its plugin list now, once, to confirm the link really "
       "belongs to that seller.", "Nothing about you or your studio is sent.")

def _waiting_add(A, c, shop, pg, serial=9, sellers=None):

    shop.publish(K_sign(dict(CE.catalog([], serial=serial), sellers=[pg.entry] if sellers is None else sellers)))
    add_file(A, c, sealed_plugin(A, pg.link)[0])
    assert f"Added {NAME} 1.0.0." in notice(c)

def test_without_a_kept_list_the_add_asks_first_and_fetches_nothing(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, raw(ec.generate_private_key(ec.SECP384R1())), shop)
    try:
        _waiting_add(A, c, shop, pg)
        assert shop.requests == [] and pg.srv.requests == []
        assert kv(A, SL.LINK + "walkupweb") is None and kv(A, SL.PENDING + NAME)["link"] == pg.link
        page = today_lines(c)
        assert "One more thing" in page and all(w in page for w in ASK) and f"{NAME} came from 127.0.0.1 with a link" in page and "the seller" not in page
        assert ">Check now<" in page and ">Not now<" in page
        assert "Not connected yet" in c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
        with A.app.app_context():
            A.seller_tick()
        assert shop.requests == [] and pg.srv.requests == []
    finally:
        pg.close()

def test_not_now_keeps_the_plugin_and_fetches_nothing(shop, tmp_path, monkeypatch):
    import plugin_install as P
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, raw(ec.generate_private_key(ec.SECP384R1())), shop)
    try:
        _waiting_add(A, c, shop, pg)
        c.post("/settings/plugins/seller-not-now", data=dict(back="/"), environ_base=E)
        assert "Not connected yet" in notice(c)
        assert shop.requests == [] and pg.srv.requests == []
        assert "One more thing" not in today_lines(c)
        row = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
        assert "Not connected yet" in row and ">Check now<" in row
        con = A.connect()
        try:
            assert NAME in P.stored(con)
        finally:
            con.close()
        assert kv(A, SL.PENDING + NAME)["asked"] == "later" and kv(A, SL.LINK + "walkupweb") is None
    finally:
        pg.close()

def test_check_now_fetches_the_list_once_and_connects(shop, tmp_path, monkeypatch):
    import plugin_catalog as K
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, raw(ec.generate_private_key(ec.SECP384R1())), shop)
    try:
        _waiting_add(A, c, shop, pg)
        c.post("/settings/plugins/seller-check", data=dict(back="/"), environ_base=E)
        assert f"Connected {NAME} to Walk Up Web" in notice(c)
        assert [r["path"] for r in shop.requests] == [CE.FIRST]
        assert kv(A, SL.LINK + "walkupweb")["link"] == pg.link and kv(A, SL.PENDING + NAME) is None
        con = A.connect()
        try:
            assert K.kept(con)[0]["serial"] == 9
            assert con.execute("SELECT value FROM settings WHERE key=?", (SL.SELLER_OF + NAME,)).fetchone()[0] == \
                "walkupweb"
        finally:
            con.close()
        assert "One more thing" not in today_lines(c) and pg.srv.requests == []
        assert "Not connected yet" not in c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
    finally:
        pg.close()

def test_browse_plugins_connects_a_waiting_link(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, raw(ec.generate_private_key(ec.SECP384R1())), shop)
    try:
        _waiting_add(A, c, shop, pg)
        c.post("/settings/plugins/seller-not-now", data=dict(back="/"), environ_base=E)
        CE.browse(c)
        assert f"Connected {NAME} to Walk Up Web" in notice(c)
        assert kv(A, SL.LINK + "walkupweb")["link"] == pg.link and kv(A, SL.PENDING + NAME) is None
    finally:
        pg.close()

def test_a_link_the_list_does_not_confirm_is_dropped_with_a_plain_message(shop, tmp_path, monkeypatch):
    import plugin_install as P
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, raw(ec.generate_private_key(ec.SECP384R1())), shop)
    try:
        _waiting_add(A, c, shop, pg, sellers=[entry()])
        c.post("/settings/plugins/seller-check", data=dict(back="/"), environ_base=E)
        words = notice(c)
        assert f"The link that came with {NAME} isn't from a seller on Lumen Aureum's plugin list, so it was " \
               "removed. You still have the plugin." == words
        assert kv(A, SL.PENDING + NAME) is None and kv(A, SL.LINK + "walkupweb") is None
        con = A.connect()
        try:
            assert NAME in P.stored(con)
        finally:
            con.close()
        assert "One more thing" not in today_lines(c) and pg.srv.requests == []
    finally:
        pg.close()

def test_a_new_answer_shows_on_today_and_reading_it_clears_it(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    con = A.connect()
    try:
        import plugin_install as P
        studio_raw = P.public_from_text(P.plugin_key(con))
    finally:
        con.close()
    pg = Page(tmp_path, monkeypatch, studio_raw, shop)
    try:
        cat = keep_list(A, [pg.entry])

        pg.thread = [dict(who="you", at="2026-01-02T10:00:00Z", text="Does it work offline?"),
                     dict(who="us", at="2026-01-02T12:00:00Z", text="Yes, it does.")]
        add_file(A, c, sealed_plugin(A, pg.link)[0])
        with A.app.app_context():
            A.seller_tick()
        assert len(pg.srv.requests) == 1
        st = kv(A, SL.STATE + "walkupweb")
        assert st["unread"] == [] and st["error"] == "" and len(st["thread"]) == 2
        assert "answered your question" not in today_lines(c)
        with A.app.app_context():
            A.seller_tick()
        assert len(pg.srv.requests) == 1

        later = datetime.now(timezone.utc) + timedelta(hours=1)
        pg.thread += [dict(who="you", at=SL.now_iso(later), text="Can two people sign the same form?"),
                      dict(who="us", at=SL.now_iso(later + timedelta(minutes=5)), text="Yes: add a second signer.")]

        def put(fn):
            c_ = A.connect()
            try:
                fn(c_)
                c_.commit()
            finally:
                c_.close()
        assert SL.check_all(A.connect, put, cat, now=later + timedelta(hours=1)) == {"walkupweb": 1}
        page = today_lines(c)
        assert "Walk Up Web answered your question" in page and "/settings/plugins/messages/walkupweb" in page
        r = c.get("/settings/plugins/messages/walkupweb", environ_base=E)
        body = r.get_data(as_text=True)
        assert r.status_code == 200 and "Messages from Walk Up Web" in body
        assert "Yes: add a second signer." in body and "Can two people sign the same form?" in body
        assert "Yes, it does." in body and "Walk Up Web answered" in body and "New" in body
        assert pg.words not in body and pg.link.replace("&", "&amp;") in body
        assert "Your passphrase for Walk Up Web's page is hidden." in body and "Show passphrase" in body
        assert "no-store" in r.headers["Cache-Control"]
        assert WORD not in body.lower()
        assert "answered your question" not in today_lines(c)
        assert kv(A, SL.STATE + "walkupweb")["unread"] == []
        assert SL.check_all(A.connect, put, cat, now=later + timedelta(hours=2)) == {"walkupweb": 0}
        assert "answered your question" not in today_lines(c)
        assert c.get("/settings/plugins/messages/nobody", environ_base=E).status_code == 404
        assert c.get("/settings/plugins/messages/Bad..id", environ_base=E).status_code == 404
    finally:
        pg.close()

def test_a_refused_code_is_not_asked_again_for_a_day_and_a_busy_host_gets_its_work(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, raw(ec.generate_private_key(ec.SECP384R1())), shop)
    try:
        cat = keep_list(A, [pg.entry])
        add_file(A, c, sealed_plugin(A, pg.link)[0])

        def put(fn):
            c_ = A.connect()
            try:
                fn(c_)
                c_.commit()
            finally:
                c_.close()
        t0 = datetime.now(timezone.utc)
        SL.check_all(A.connect, put, cat, now=t0)
        st = kv(A, SL.STATE + "walkupweb")
        assert "didn't open" in st["error"] and st["unread"] == []
        for hours in (1, 12, 23):
            SL.check_all(A.connect, put, cat, now=t0 + timedelta(hours=hours))
        assert len(pg.srv.requests) == 1
        SL.check_all(A.connect, put, cat, now=t0 + timedelta(hours=25))
        assert len(pg.srv.requests) == 2
    finally:
        pg.close()
    con = A.connect()
    try:
        import plugin_install as P
        studio_raw = P.public_from_text(P.plugin_key(con))
    finally:
        con.close()
    pg = Page(tmp_path, monkeypatch, studio_raw, shop)
    try:
        cat = keep_list(A, [pg.entry])
        con = A.connect()
        con.execute("DELETE FROM settings WHERE key LIKE 'plugin_package_%'")
        con.execute("DELETE FROM settings WHERE key=?", (SL.LINK + "walkupweb",))
        con.commit()
        con.close()
        add_file(A, c, sealed_plugin(A, pg.link)[0])
        pg.busy = 1
        pg.thread = [dict(who="us", at="2999-01-01T00:00:00Z", text="Welcome.")]
        assert SL.check_all(A.connect, put, cat, now=t0 + timedelta(days=3)) == {"walkupweb": 1}
        assert [r["headers"].get("x-work") is not None for r in pg.srv.requests] == [False, True]
    finally:
        pg.close()

def test_the_host_only_holds_ciphertext_and_the_check_sends_nothing_about_the_studio(shop, tmp_path, monkeypatch):

    A, c = studio(tmp_path, monkeypatch)
    con = A.connect()
    try:
        import plugin_install as P
        studio_raw = P.public_from_text(P.plugin_key(con))
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('studio_name', 'Maple Lane Family Portraits')")
        con.commit()
    finally:
        con.close()
    pg = Page(tmp_path, monkeypatch, studio_raw, shop)
    try:
        keep_list(A, [pg.entry])
        env, _pub = sealed_plugin(A, pg.link)
        add_file(A, c, env)
        pg.thread = [dict(who="you", at="2999-01-01T00:00:00Z", text="When is the newborn template ready?"),
                     dict(who="us", at="2999-01-01T01:00:00Z", text="Next week, with the wedding one.")]
        with A.app.app_context():
            A.seller_tick()
        assert kv(A, SL.STATE + "walkupweb")["unread"]

        (blob,) = pg.blobs
        secrets_ = [pg.words, pg.lkey, pg.link, "newborn template", "wedding one", "Walk Up Web"]
        for s in secrets_:
            assert s.encode() not in blob and s.encode() not in env
        assert pg.key not in blob and base64.urlsafe_b64decode(pg.lkey + "=") not in env

        (r,) = pg.srv.requests
        assert r["method"] == "GET" and r["body"] == b"" and r["path"] == "/c/" + SCRIPT
        assert r["query"] == {"p": pg.lid, "f": "manifest.bin"}
        assert set(r["headers"]) <= {"host", "user-agent", "accept", "accept-encoding", "x-proof", "connection"}
        assert r["headers"]["user-agent"] == SL.USER_AGENT and r["headers"]["x-proof"] == SL.proof_of(pg.key)
        sent = pg.srv.bodies()
        con = A.connect()
        try:
            plugin_key_text = P.plugin_key(con)
        finally:
            con.close()
        for s in ("Maple Lane", plugin_key_text, pg.lkey, pg.words, pg.key.hex(), "Owner", "owner@example.com"):
            assert s not in sent, s

        assert SL.proof_of(pg.key) != pg.key.hex()[:32]
    finally:
        pg.close()

def test_core_never_says_the_sellers_word_for_its_page():

    for f in ("sellers.py", "templates/seller_messages.html", "plugin_install.py", "plugin_catalog.py", "app.py",
              "tests/test_sellers.py", "tests/vectors/seller-code-v1.json"):
        assert WORD not in (ROOT / f).read_text().lower(), f

def _put_fn(A):
    def put(fn):
        c_ = A.connect()
        try:
            fn(c_)
            c_.commit()
        finally:
            c_.close()
    return put

def _studio_raw(A):
    import plugin_install as P
    con = A.connect()
    try:
        return P.public_from_text(P.plugin_key(con))
    finally:
        con.close()

def remove(A, c, name):
    from test_300_plugin_install import confirm
    return c.post("/settings/plugins/remove", data=dict(confirm(A), name=name), environ_base=E)

def test_removing_the_last_plugin_from_a_seller_forgets_it(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, _studio_raw(A), shop)
    try:
        cat = keep_list(A, [pg.entry])
        add_file(A, c, sealed_plugin(A, pg.link)[0])
        add_file(A, c, sealed_plugin(A, pg.link, name="second_tool")[0])
        assert "Added second_tool 1.0.0." in notice(c)
        pg.thread = [dict(who="us", at="2999-01-01T00:00:00Z", text="Thank you for your order.")]
        t0 = datetime.now(timezone.utc)
        assert SL.check_all(A.connect, _put_fn(A), cat, now=t0) == {"walkupweb": 1}
        assert "Walk Up Web answered your question" in today_lines(c)
        remove(A, c, NAME)
        assert "Removed" in notice(c)
        assert kv(A, SL.LINK + "walkupweb") and kv(A, SL.STATE + "walkupweb")["thread"]
        assert "Walk Up Web answered your question" in today_lines(c)
        SL.check_all(A.connect, _put_fn(A), cat, now=t0 + timedelta(hours=1))
        asked = len(pg.srv.requests)
        assert asked == 2
        remove(A, c, "second_tool")
        assert kv(A, SL.LINK + "walkupweb") is None and kv(A, SL.STATE + "walkupweb") is None
        assert kv(A, SL.SELLER_OF + NAME) is None and kv(A, SL.SELLER_OF + "second_tool") is None
        assert "answered your question" not in today_lines(c)
        assert c.get("/settings/plugins/messages/walkupweb", environ_base=E).status_code == 404
        assert SL.check_all(A.connect, _put_fn(A), cat, now=t0 + timedelta(hours=5)) == {}
        with A.app.app_context():
            A.seller_tick()
        assert len(pg.srv.requests) == asked
        add_file(A, c, sealed_plugin(A, pg.link)[0])
        assert kv(A, SL.LINK + "walkupweb")["link"] == pg.link
        con = A.connect()
        try:
            assert con.execute("SELECT value FROM settings WHERE key=?", (SL.SELLER_OF + NAME,)).fetchone()[0] == \
                "walkupweb"
        finally:
            con.close()
    finally:
        pg.close()

def test_a_newer_version_on_the_page_is_offered_on_today_and_installs_only_on_the_press(shop, tmp_path, monkeypatch):
    import plugin_install as P
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, _studio_raw(A), shop)
    try:
        cat = keep_list(A, [pg.entry])
        add_file(A, c, sealed_plugin(A, pg.link)[0])
        f_new = secrets.token_hex(12) + ".bin"
        t0 = datetime.now(timezone.utc)
        hours = iter(range(1, 100))

        def check():
            return SL.check_all(A.connect, _put_fn(A), cat, now=t0 + timedelta(hours=next(hours)))
        for same in ("1.0.0", "0.9.0"):
            pg.plugins = [dict(name=NAME, title="Sample Tool", version=same, file=f_new)]
            check()
            assert "is ready" not in today_lines(c)
        pg.plugins = [dict(name=NAME, title="Sample Tool", version="1.1.0", file=f_new),
                      dict(name="not_installed", title="Other", version="2.0.0", file=secrets.token_hex(12) + ".bin"),
                      dict(name="Bad Name", title="x", version="9", file="x.bin")]
        check()
        page = today_lines(c)
        assert "Sample Tool 1.1.0 is ready" in page and ">Update<" in page and "Other 2.0.0" not in page
        assert [r["query"].get("f") for r in pg.srv.requests] == ["manifest.bin"] * len(pg.srv.requests)
        r = c.get("/settings/plugins/messages/walkupweb?edit=upd-" + NAME, environ_base=E).get_data(as_text=True)
        assert 'name="how" value="seller"' in r and "Sample Tool 1.1.0 is ready. You have 1.0.0." in r

        def press():
            from test_300_plugin_install import confirm
            return c.post("/settings/plugins/add", data=dict(confirm(A), how="seller", seller="walkupweb", name=NAME),
                          environ_base=E)

        from test_300_plugin_install import build
        env_ok, _pub = sealed_plugin(A, pg.link, version="1.1.0")
        for bad, words in ((env_ok[:200] + bytes([env_ok[200] ^ 1]) + env_ok[201:], "damaged or was changed"),
                           (sealed_plugin(A, pg.link, version="1.1.0", data=build(version="1.1.0", sign=False)[1])[0],
                            "isn't signed"),
                           (sealed_plugin(A, pg.link, version="1.2.0")[0], "isn't the plugin and version")):
            pg.files = {f_new: bad}
            press()
            assert words in notice(c), notice(c)
            con = A.connect()
            try:
                assert P.stored(con)[NAME]["manifest"]["version"] == "1.0.0"
            finally:
                con.close()
        pg.files = {f_new: env_ok}
        n_before = len(pg.srv.requests)
        press()
        assert "Updated sample_tool to 1.1.0." in notice(c), notice(c)
        assert [r_["query"] for r_ in pg.srv.requests[n_before:]] == [{"p": pg.lid, "f": f_new}]
        con = A.connect()
        try:
            assert P.stored(con)[NAME]["manifest"]["version"] == "1.1.0"
        finally:
            con.close()
        assert "is ready" not in today_lines(c)
    finally:
        pg.close()

def test_the_passphrase_shows_only_after_the_password_and_code_and_only_in_that_answer(shop, tmp_path, monkeypatch):
    from test_300_plugin_install import confirm
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, _studio_raw(A), shop)
    try:
        keep_list(A, [pg.entry])
        add_file(A, c, sealed_plugin(A, pg.link)[0])
        url = "/settings/plugins/messages/walkupweb"
        body = c.get(url, environ_base=E).get_data(as_text=True)
        assert pg.words not in body and "is hidden" in body and "Open Walk Up Web&#39;s page" in body
        th = A.app.config.get("auth_throttle")
        fails = []
        if th is not None:
            real = th.fail
            monkeypatch.setattr(th, "fail", lambda ip, what: fails.append(what) or real(ip, what))
        good = confirm(A)
        for bad in (dict(good, current="not the password"), dict(good, code="000000")):
            r = c.post(url + "/show", data=bad, environ_base=E)
            text = r.get_data(as_text=True)
            assert r.status_code == 200 and pg.words not in text and "is hidden" in text
            assert "please" in text or "code didn" in text or "password isn" in text
        if th is not None:
            assert len(fails) == 2
        r = c.post(url + "/show", data=confirm(A), environ_base=E)
        text = r.get_data(as_text=True)
        assert pg.words in text and "no-store" in r.headers["Cache-Control"]
        assert pg.words not in c.get(url, environ_base=E).get_data(as_text=True)
        con = A.connect()
        try:
            for k, v in con.execute("SELECT key, value FROM settings").fetchall():
                assert pg.words not in str(v), k
        finally:
            con.close()
    finally:
        pg.close()

def test_too_many_wrong_tries_shows_nothing(shop, tmp_path, monkeypatch):
    from test_300_plugin_install import confirm
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, _studio_raw(A), shop)
    try:
        keep_list(A, [pg.entry])
        add_file(A, c, sealed_plugin(A, pg.link)[0])
        th = A.app.config.get("auth_throttle")
        if th is None:
            pytest.skip("no sign-in limits in this setup")
        monkeypatch.setattr(th, "ip_blocked", lambda ip: True)
        text = c.post("/settings/plugins/messages/walkupweb/show", data=confirm(A),
                      environ_base=E).get_data(as_text=True)
        assert "Too many wrong tries" in text and pg.words not in text
    finally:
        pg.close()

def test_settings_plugins_links_the_sellers_messages_page_and_search_finds_it(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, _studio_raw(A), shop)
    try:
        _waiting_add(A, c, shop, pg)
        row = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
        assert "messages and your passphrase" not in row and "Not connected yet. It came with a link to your page " \
            "at 127.0.0.1" in row
        c.post("/settings/plugins/seller-check", data=dict(back="/"), environ_base=E)
        row = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
        assert "From Walk Up Web: messages and your passphrase" in row
        assert 'href="/settings/plugins/messages/walkupweb"' in row
        page = c.get("/settings/plugins/messages/walkupweb", environ_base=E).get_data(as_text=True)
        assert "Show passphrase" in page
        for term in ("messages", "passphrase", "walk up web", "Walk"):
            found = c.get("/search", query_string={"q": term}, environ_base=E).get_data(as_text=True)
            assert "Messages from Walk Up Web" in found and "/settings/plugins/messages/walkupweb" in found, term
        with A.app.test_request_context():
            assert any(e["text"] == "Messages from Walk Up Web" for e in A.settings_find("passphrase"))
        assert [r["path"] for r in shop.requests] == [CE.FIRST]
        assert pg.srv.requests == []
    finally:
        pg.close()

def test_a_page_link_pasted_into_add_is_named_plainly_and_nothing_is_fetched(shop, tmp_path, monkeypatch):
    from test_300_plugin_install import confirm
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, _studio_raw(A), shop)
    try:
        keep_list(A, [pg.entry])
        base = f"https://127.0.0.1:{pg.srv.port}/c/"
        for link, where in ((pg.link, "Walk Up Web"), (base, "Walk Up Web"), (base + "#p=" + pg.lid, "Walk Up Web"),
                            ("https://shop.example/x/#p=p-" + "A" * 23 + "&k=" + "B" * 43, "shop.example")):
            c.post("/settings/plugins/add", data=dict(confirm(A), how="add", link=link), environ_base=E)
            assert notice(c) == (f"That's your page at {where}, not a plugin, so nothing was added. To add the plugin, "
                                 "use the plugin's own link from your order email (or Copy link on that page)."), link
        assert pg.srv.requests == [] and shop.requests == []
        cat = keep_list(A, [pg.entry])

        assert SL.page_link_words(f"{base}{SCRIPT}?p={pg.lid}&f={'a' * 24}.bin", cat) == ""
        assert SL.page_link_words("https://lumenaureum.org/plugins/x.json", cat) == ""
        assert SL.page_link_words("https://example.com/c/#section", cat) == ""
    finally:
        pg.close()

def test_the_add_dialog_asks_for_the_password_and_code_once(shop, tmp_path, monkeypatch):
    from test_300_plugin_install import confirm
    import io
    import plugin_install as P
    A, c = studio(tmp_path, monkeypatch)
    page = c.get("/settings/plugins?edit=add", environ_base=E).get_data(as_text=True)
    dlg = page[page.index('id="add-dlg"'):]
    dlg = dlg[:dlg.index("</form>")]
    assert dlg.count('name="current"') == 1 and dlg.count('name="code"') == 1 and dlg.count('name="turn_on"') == 1
    assert dlg.index('id="pl-link"') < dlg.index('id="pl-file"')
    assert ">Add the plugin<" in dlg and 'value="add"' in dlg
    env, _pub = sealed_plugin(A)
    shop.routes["/files/0123abcd.bin"] = env
    both = dict(confirm(A), how="add", link=shop.url + "/files/0123abcd.bin", package=(io.BytesIO(env), "p.bin"))
    c.post("/settings/plugins/add", data=both, content_type="multipart/form-data", environ_base=E)
    assert notice(c) == "Use the link or the file, not both. Nothing was added."
    c.post("/settings/plugins/add", data=dict(confirm(A), how="add", link=""), environ_base=E)
    assert notice(c) == "Paste the plugin's link, or choose its file. Nothing was added."
    assert shop.requests == []
    c.post("/settings/plugins/add", data=dict(confirm(A), how="add", package=(io.BytesIO(env), "p.bin")),
           content_type="multipart/form-data", environ_base=E)
    assert f"Added {NAME} 1.0.0" in notice(c) and shop.requests == []
    remove(A, c, NAME)
    c.post("/settings/plugins/add", data=dict(confirm(A), how="add", link=shop.url + "/files/0123abcd.bin"),
           environ_base=E)
    assert f"Added {NAME} 1.0.0" in notice(c)
    con = A.connect()
    try:
        assert NAME in P.stored(con)
    finally:
        con.close()

def test_the_remove_dialog_says_the_messages_go_with_the_last_plugin_from_a_seller(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, _studio_raw(A), shop)
    say = ("Your messages from Walk Up Web leave this studio too; your page there keeps them. New versions from "
           "Walk Up Web stop showing on your Today page.")
    try:
        keep_list(A, [pg.entry])
        add_file(A, c, sealed_plugin(A, pg.link)[0])
        add_file(A, c, sealed_plugin(A, pg.link, name="second_tool")[0])
        page = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
        assert say not in page
        remove(A, c, NAME)
        page = c.get("/settings/plugins?tab=installed", environ_base=E).get_data(as_text=True)
        assert page.count(say) == 1 and 'id="rm-second_tool-seller"' in page
    finally:
        pg.close()

def test_a_versions_note_shows_with_its_update_plain_and_capped(shop, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    pg = Page(tmp_path, monkeypatch, _studio_raw(A), shop)
    try:
        cat = keep_list(A, [pg.entry])
        add_file(A, c, sealed_plugin(A, pg.link)[0])
        pg.plugins = [dict(name=NAME, title="Sample Tool", version="1.1.0", file=secrets.token_hex(12) + ".bin",
                           notes="Fixes the <b>date</b>\non the\x00 receipt.\u202e")]
        SL.check_all(A.connect, _put_fn(A), cat, now=datetime.now(timezone.utc) + timedelta(hours=1))
        r = c.get("/settings/plugins/messages/walkupweb?edit=upd-" + NAME, environ_base=E).get_data(as_text=True)
        shown = "What's new: Fixes the &lt;b&gt;date&lt;/b&gt; on the receipt."
        assert r.replace("&#39;", "'").count(shown) == 2
        assert "<b>date</b>" not in r and "\u202e" not in r
    finally:
        pg.close()
    assert SL.notes_of(None) == "" and SL.notes_of(5) == ""
    long_ = SL.notes_of("word " * 200)
    assert len(long_) == SL.NOTES_MAX and long_.endswith("...")
    assert SL.plugins_of(dict(plugins=[dict(name=NAME, title="T", version="1.0.0", file="a" * 24 + ".bin")]))[0][
        "notes"] == ""

def test_the_link_host_shown_before_the_check_is_plain_ascii():
    assert SL.link_host("https://Shop.Example:8443/c/#p=x") == "shop.example"
    assert SL.link_host("https://xn--bcher-kva.example/c/") == "xn--bcher-kva.example"
    assert SL.link_host("not a link") == "a web address"
    assert SL.link_host("https://exa mple.com/") == "a web address"

def test_last_checked_says_the_time_as_well_as_the_day(tmp_path, monkeypatch):

    freeze_clock(monkeypatch)
    A, _c = studio(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    iso = SL.now_iso(now)
    words = A._checked_when(iso)
    assert words.startswith(("today at ", "yesterday at ")) and words.endswith((" am", " pm"))
    assert A._checked_when(SL.now_iso(now - timedelta(days=1))).startswith(("yesterday at ", "today at "))
    old = A._checked_when("2026-03-04T15:07:00Z")
    assert old.startswith("March ") and ", 2026 at " in old
    assert A._checked_when("") == "" and A._checked_when("not a time") == ""

