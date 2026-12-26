import functools
import ipaddress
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
import calsend
import catalog_env as CE
import plugin_install as P
import plugin_license as L
import sellers as SL
import studiokey
import test_plugin_license as TL
from latens_arca import linkfiles, signata
from test_sellers import SELLER_KEY, a_link, entry, raw

NOW = datetime(2026, 6, 17, 16, 0, tzinfo=timezone.utc)
SID = "walkupweb"
LID, LKEY = "p-" + "A" * 23, "A" * 43
PEM = studiokey.new_pem()
STUDIO = raw(studiokey.load(PEM))
KID = signata.kid_of(STUDIO).hex()
DERIVE = functools.cache(linkfiles.derive_key)
PAGE = "https://lumenaureum.org/c/page.php"

class Con(sqlite3.Connection):
    def close(self):
        pass

class Host:

    def __init__(self):
        self.answers, self.asked = {}, []

    def fetch(self, method, url, headers=None, body=None, max_body=None, deadline=None, too_big="", peer_ok=None):
        self.asked.append(NS(method=method, url=url, headers=dict(headers or {}), body=body, peer_ok=peer_ok,
                             left=deadline - time.monotonic()))
        got = self.answers.get(url.split("&f=manifest.bin")[0], (404, {}, b""))
        got = got(headers) if callable(got) else got
        if isinstance(got, Exception):
            raise got
        if len(got[2]) > max_body:
            raise calsend.SendError(too_big)
        return got

@pytest.fixture
def con():
    c = sqlite3.connect(":memory:", factory=Con)
    c.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("CREATE TABLE plugin_uses (plugin TEXT NOT NULL, key TEXT NOT NULL, at TEXT NOT NULL, UNIQUE (plugin, key))")
    c.execute("INSERT INTO settings VALUES (?,?)", (studiokey.CURRENT, PEM))
    yield c
    sqlite3.Connection.close(c)

@pytest.fixture
def host(monkeypatch):
    CE.use_test_key(monkeypatch)
    monkeypatch.setattr(TL.T, "MLKEY", CE.KEY)
    TL.use_license_key(monkeypatch)
    monkeypatch.setattr(linkfiles, "derive_key", DERIVE)
    h = Host()
    monkeypatch.setattr(calsend, "fetch", h.fetch)
    return h

def cat(**kw):
    return dict(sellers=[entry(order="order.php", **kw)], plugins=[dict(name="beta", price="paid", seller=SID)])

def lic(name="beta", kind="paid", order="LA-1", studio=KID, limit="-"):
    return L.sign(TL.LKEY, name, studio, kind=kind, order=order, limit=limit)

def install(con, name="beta", version="1.0.0", sid=SID):
    con.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (P.SETTING + name, P.record(dict(version=version), b"x", "a file")))
    if sid:
        SL.mark_plugin(con, name, sid)

def page_words(lid=LID, gen=1):
    return SL.code_words(SELLER_KEY, STUDIO, lid, gen)

KEY = SL.page_key(LKEY, LID, page_words())

def page(**kw):
    return 200, {}, linkfiles.seal_file(KEY, "manifest.bin", json.dumps(kw).encode())

def plugin_file(name="beta", version="1.0.0", license=None, **kw):
    _m, data = TL.package(name=name, version=version, files={f"{name}.py": b"x = 1\n"})
    import base64
    body = dict(v=1, id="a" * 32, package=base64.b64encode(data).decode(), **kw)
    if license:
        body["license"] = license
    return signata.seal_studio("plugin", STUDIO, json.dumps(body).encode())

def answer(at, text):
    return dict(who="us", at=at, text=text)

def put(con):
    return lambda fn: fn(con)

def check(con, now=NOW, catalog=None):
    return SL.check_all(lambda: con, put(con), catalog or cat(), now)[SID]

@pytest.fixture
def linked(con, host):
    assert SL.keep_link(con, cat(), a_link(), "beta", datetime(2026, 6, 1, tzinfo=timezone.utc)) == SID
    install(con)
    host.answers[PAGE + "?p=" + LID] = page(thread=[answer("2026-05-01T00:00:00Z", "Old"), answer("2026-06-10T00:00:00Z", "Yes")])
    return con

def test_an_answer_is_told_once_and_the_page_asked_every_half_hour(linked, host):
    assert check(linked) == 1 and [m["text"] for m in SL.state(linked, SID)["thread"]] == ["Old", "Yes"]
    assert SL.unread(linked, cat()) == [dict(id=SID, name="Walk Up Web", count=1)]
    assert check(linked, NOW + timedelta(minutes=28)) is None and len(host.asked) == 1
    assert check(linked, NOW + timedelta(minutes=29)) == 0 and len(host.asked) == 2

def test_the_page_is_asked_with_its_proof_and_never_on_this_machine(linked, host, monkeypatch):
    monkeypatch.setattr(P, "LINK_PEER_OK", None)
    check(linked)
    q = host.asked[0]
    assert q.method == "GET" and q.url == f"{PAGE}?p={LID}&f=manifest.bin" and q.headers["X-Proof"] == SL.proof_of(KEY)
    assert q.peer_ok(ipaddress.ip_address("93.184.216.34")) and not q.peer_ok(ipaddress.ip_address("127.0.0.1"))
    assert 25 < q.left <= 30

@pytest.mark.parametrize("got, words, hours", [
    ((302, {"location": "/"}, b""), "didn't open with this studio's code", 24), ((500, {}, b""), "answered with an error", 2),
    ((199, {}, b""), "answered with an error", 2), ((201, {}, b""), "answered with an error", 2),
    ((429, {}, b""), "answered with an error", 2), ((429, {"x-work": "23 5"}, b""), "answered with an error", 2),
    ((200, {}, b"x" * (SL.MAX_PAGE + 1)), "larger than a page", 2), ((200, {}, b"x" * SL.MAX_PAGE), "couldn't be opened", 2),
    (ValueError(), "address isn't complete", 2)])
def test_a_page_that_does_not_open_says_why_keeps_what_was_there_and_waits(linked, host, got, words, hours):
    check(linked)
    host.answers[PAGE + "?p=" + LID] = got
    t = NOW + timedelta(hours=1)
    assert check(linked, t) == 0
    st = SL.state(linked, SID)
    assert words in st["error"] and len(st["thread"]) == 2 and len(st["unread"]) == 1
    n = len(host.asked)
    assert check(linked, t + timedelta(hours=hours, seconds=-1)) is None and len(host.asked) == n
    host.answers[PAGE + "?p=" + LID] = page()
    assert check(linked, t + timedelta(hours=hours)) == 0 and SL.state(linked, SID)["error"] == ""

def test_a_page_that_is_no_page_is_not_taken(linked, host):
    host.answers[PAGE + "?p=" + LID] = (200, {}, linkfiles.seal_file(KEY, "manifest.bin", b"[1]"))
    assert check(linked) == 0 and "couldn't be opened" in SL.state(linked, SID)["error"]

def test_a_busy_host_gets_its_work_once(linked, host, monkeypatch):
    done = []
    monkeypatch.setattr(SL, "work", lambda proof, bits, hour, deadline: done.append((proof, bits, hour)) or "5-ab")
    good = page()
    host.answers[PAGE + "?p=" + LID] = lambda h: good if h.get("X-Work") == "5-ab" else (429, {"x-work": " 22 5 "}, b"")
    assert check(linked) == 0 and SL.state(linked, SID)["error"] == "" and done == [(SL.proof_of(KEY), 22, 5)]
    host.answers[PAGE + "?p=" + LID] = (429, {"x-work": "1 5"}, b"")
    check(linked, NOW + timedelta(hours=1))
    assert len(done) == 2 and len(host.asked) == 4

def test_the_work_stops_when_the_check_has_no_time_left(monkeypatch):
    import hashlib
    n = []

    def sha256(b):
        n.append(1)
        assert len(n) < 20000, "it never stops"
        return hashlib.sha256(b)
    monkeypatch.setattr(SL, "hashlib", NS(sha256=sha256))
    with pytest.raises(SL.NotOpened, match="busy"):
        SL.work("ab", 99, 5, time.monotonic() - 1)
    n.clear()
    monkeypatch.setattr(SL, "time", NS(monotonic=lambda: len(n)))
    with pytest.raises(SL.NotOpened, match="busy"):
        SL.work("ab", 99, 5, 10000)
    monkeypatch.setattr(SL, "time", time)
    n.clear()
    proof = next(p for p in map(str, range(99)) if int(SL.work(p, 12, 5).split("-")[1], 16) > 4200 or n.clear())
    n.clear()
    assert SL.work(proof, 12, 5, time.monotonic() + 60) == SL.work(proof, 12, 5)

def test_a_link_that_went_while_the_page_was_asked_keeps_nothing(linked, host):
    def gone(_h):
        SL.after_remove(linked, "beta")
        return page(thread=[answer("2026-06-10T00:00:00Z", "Yes")])
    linked.execute("DELETE FROM settings WHERE key=?", (P.SETTING + "beta",))
    host.answers[PAGE + "?p=" + LID] = gone
    assert check(linked) == 0 and SL.kept_links(linked) == {}
    assert not linked.execute("SELECT 1 FROM settings WHERE key=?", (SL.STATE + SID,)).fetchone()

def test_a_studio_without_a_key_or_a_seller_no_longer_listed_asks_nothing(linked, host):
    assert SL.check_all(lambda: linked, put(linked), dict(sellers=[]), NOW) == {} and SL.words_for(linked, dict(sellers=[]), SID) is None
    assert SL.words_for(linked, cat(host="other.example"), SID) is None and check(linked, catalog=cat(host="other.example")) is None
    e, p, words = SL.words_for(linked, cat(), SID)
    assert (e["id"], p["id"], words) == (SID, LID, page_words())
    linked.execute("DELETE FROM settings WHERE key=?", (studiokey.CURRENT,))
    assert SL.studio_private(linked) is None and check(linked) is None and host.asked == []
    assert not linked.execute("SELECT 1 FROM settings WHERE key=?", (studiokey.CURRENT,)).fetchone()

def test_the_words_need_a_whole_link_id_and_a_p384_key():
    from cryptography.hazmat.primitives.asymmetric import ec
    k = studiokey.load(PEM)
    for lid, gen in ((None, 1), ("", 1), (LID, "1"), (LID, 0), (LID, 10 ** 9)):
        with pytest.raises(ValueError, match="link ID or generation"):
            SL.code_words(k, raw(SELLER_KEY), lid, gen)
    for f in (lambda k: SL.code_words(k, raw(SELLER_KEY), LID), lambda k: SL.pickup_id(k, raw(SELLER_KEY))):
        with pytest.raises(ValueError, match="P-384 studio key"):
            f(ec.generate_private_key(ec.SECP256R1()))

def note(con, name="beta"):
    return SL.notes(con).get(name)

def test_today_says_a_license_came_only_when_a_paid_one_is_new_here(con, host):
    trial, small = lic(kind="trial", limit="5", order="LA-T"), lic(kind="trial", limit="9", order="LA-T2")
    assert SL.keep_licenses(con, [dict(plugin=5), {}, trial]) == ["beta"] and note(con) is None
    assert SL.keep_licenses(con, [small]) == ["beta"] and note(con) is None
    assert SL.keep_licenses(con, [lic()]) == ["beta"] and note(con) == "arrived"
    con.execute("DELETE FROM settings WHERE key=?", (SL.NOTE + "beta",))
    assert SL.keep_licenses(con, [lic(order="LA-2")]) == ["beta"] and note(con) is None
    assert SL.keep_licenses(con, [lic(name="gamma")]) == ["gamma"] and note(con, "gamma") == "arrived"

def listed(name="beta", version="1.1.0", mark="a", **kw):
    return dict(dict(name=name, title=name.title(), version=version, file=mark * 24 + ".bin"), **kw)

def test_updates_are_only_for_what_came_from_that_seller_and_is_older(linked, host):
    install(linked, "older", "2.0.0")
    install(linked, "elsewhere", sid="")
    linked.execute("INSERT INTO settings VALUES (?,?)", (P.SETTING + "broken", "{"))
    SL.mark_plugin(linked, "broken", SID)
    host.answers[PAGE + "?p=" + LID] = page(plugins=[listed(notes="New"), listed("older"), listed("elsewhere"), listed("broken"), listed("absent")])
    check(linked)
    assert SL.updates(linked, cat()) == [dict(seller=SID, name="beta", title="Beta", version="1.1.0", have="1.0.0", notes="New")]
    assert SL.updates(linked, dict(sellers=[])) == []
    install(linked, "beta", "old")
    assert SL.updates(linked, cat()) == []

def test_an_update_is_the_very_file_the_page_named(linked, host):
    install(linked, "older", "1.0.0")
    host.answers[PAGE + "?p=" + LID] = page(plugins=[listed("older", mark="b"), listed()])
    check(linked)
    at = f"{PAGE}?p={LID}&f={'a' * 24}.bin"
    keys = P.studio_keys(linked)

    def get(name="beta", sid=SID, catalog=None):
        return SL.fetch_update(linked, catalog or cat(), sid, name, keys)
    host.answers[at] = (200, {}, plugin_file(version="1.1.0"))
    m, data, files = get()
    assert (m["name"], m["version"]) == ("beta", "1.1.0") and data[:2] == b"PK" and list(files) == ["beta.py"]
    assert host.asked[-1].url == at and 80 < host.asked[-1].left <= 90
    for other in (plugin_file(version="1.2.0"), plugin_file("older", "1.1.0"), b"PK plain"):
        host.answers[at] = (200, {}, other)
        with pytest.raises(P.Refused) as e:
            get()
        assert e.value.words == SL.NOT_NAMED
    for bad in (dict(name="absent"), dict(sid="nobody"), dict(catalog=cat(host="other.example"))):
        n = len(host.asked)
        with pytest.raises(P.Refused) as e:
            get(**bad)
        assert e.value.words == SL.NOT_ON_PAGE and len(host.asked) == n

def test_two_updates_at_one_version_are_each_their_own_file(linked, host):
    install(linked, "older", "1.0.0")
    host.answers[PAGE + "?p=" + LID] = page(plugins=[listed("older", mark="b"), listed()])
    check(linked)
    host.answers[f"{PAGE}?p={LID}&f={'b' * 24}.bin"] = (200, {}, plugin_file("older", "1.1.0"))
    assert SL.fetch_update(linked, cat(), SID, "older", P.studio_keys(linked))[0]["name"] == "older"

def test_a_refund_is_said_under_its_own_plugin(linked):
    lines = dict(note=["Refunded June 3.", 5])
    SL._put(linked, SL.STATE + SID, json.dumps(dict(plugins=["x", dict(name="other", note=["Not this"]), dict(lines, name="beta")])))
    assert SL.plugin_note(linked, "beta") == ["Refunded June 3."] and SL.plugin_note(linked, "nothing") == []
    linked.execute("DELETE FROM settings WHERE key=?", (SL.LINK + SID,))
    assert SL.plugin_note(linked, "beta") == []

def test_a_waiting_link_is_asked_about_once_and_connected_or_dropped(con):
    one, bad = a_link(), a_link(host="Other.example")
    for n, link, title in (("beta", one, "Beta"), ("gamma", bad, ""), ("gone", one, "Gone")):
        SL.set_pending(con, n, link, title, NOW)
    install(con, "beta", sid="")
    install(con, "gamma", sid="")
    con.execute("INSERT INTO settings VALUES (?,?)", (SL.PENDING + "junk", "[]"))
    assert {n: (r["host"], r["asked"], r["vouched"]) for n, r in SL.pending(con).items()} == {
        "beta": ("lumenaureum.org", "", False), "gamma": ("other.example", "", False)}
    assert SL.not_now(con) == 2 and SL.not_now(con) == 0 and SL.pending(con)["beta"]["asked"] == "later"
    assert SL.connect_pending(con, cat(), NOW) == ([("Beta", "Walk Up Web")], ["gamma"])
    assert SL.pending(con) == {} and SL.kept_links(con)[SID]["link"] == one and SL.plugins_from(con, SID) == ["beta"]
    assert SL.link_host("https:///x") == "a web address" == SL.link_host("https://[x/")

@pytest.mark.parametrize("vouched", [True, False])
def test_a_waiting_link_replaces_the_sellers_only_when_it_came_with_a_license(linked, vouched):
    other = a_link(lid="p-" + "B" * 23)
    SL.set_pending(linked, "beta", other, "Beta", NOW, vouched)
    done, dropped = SL.connect_pending(linked, cat(), NOW)
    assert (SL.kept_links(linked)[SID]["link"] == other) is vouched and (done == []) is not vouched and (dropped == []) is vouched

def test_the_page_is_forgotten_with_the_last_plugin_from_its_seller(linked):
    install(linked, "gamma")
    install(linked, "other", sid="somebody")
    SL._put(linked, SL.STATE + SID, "{}")
    SL.set_pending(linked, "gamma", a_link(), "Gamma")

    def remove(name):
        linked.execute("DELETE FROM settings WHERE key=?", (P.SETTING + name,))
        return SL.after_remove(linked, name)
    assert remove("gamma") == "" and SID in SL.kept_links(linked) and SL.plugins_from(linked, SID) == ["beta"]
    assert not linked.execute("SELECT 1 FROM settings WHERE key=?", (SL.PENDING + "gamma",)).fetchone()
    assert remove("unmarked") == "" and remove("beta") == SID and SL.kept_links(linked) == {}
    left = [k for k, in linked.execute("SELECT key FROM settings WHERE key LIKE '%seller%'")]
    assert left == [SL.SELLER_OF + "other"]

def test_every_request_to_the_seller_has_an_end_and_never_goes_to_this_machine(host, monkeypatch):
    monkeypatch.setattr(P, "LINK_PEER_OK", None)
    e = entry(order="order.php")
    host.answers["https://lumenaureum.org/c/order.php"] = (200, {}, b"")
    for ask in (lambda **k: SL.get_note(e, "abc", **k), lambda **k: SL.drop_note(e, "abc", **k), lambda **k: SL.get_pickup(e, "ab", **k),
                lambda **k: SL.send_order(e, "a" * 20, "key", **k), lambda **k: SL.fetch(e, SL.parse_link(a_link(), e), KEY, **k)):
        for kw, most in (({}, 30), (dict(deadline=time.monotonic() + 9), 9)):
            try:
                ask(**kw)
            except SL.NotOpened:
                pass
            q = host.asked[-1]
            assert most - 5 < q.left <= most and q.headers["User-Agent"] == "LumenAureum"
            assert not q.peer_ok(ipaddress.ip_address("127.0.0.1")) and q.peer_ok(ipaddress.ip_address("93.184.216.34"))

def test_a_host_that_cannot_be_asked_is_no_note(host):
    e = entry()
    host.answers[f"https://lumenaureum.org/c/notes/{SL.note_name('abc')}"] = calsend.SendError("no answer")
    assert SL.get_note(e, "abc") is False
    host.answers["https://lumenaureum.org/c/note.php"] = ValueError()
    assert SL.drop_note(e, "abc") is None and host.asked[-1].method == "POST"

def test_limits_at_their_edge(con):
    e = entry()
    assert SL.entry_ok(entry(name="X")) and SL.entry_ok(dict(e, id=5)) is False
    assert SL.parse_link("", e) is None and SL.parse_link(a_link(host=""), e) is None and SL.parse_link("https:///c/" + a_link()[-73:], e) is None
    assert SL.parse_link(a_link().replace("&k=", "&k=" + "A"), e) is None and SL.parse_link(a_link().replace("#p=p", "#p=P"), e) is None
    for path in ("/c/a b/", "/c/a\x7fb/", "/c/a\\b/"):
        assert SL.parse_link(a_link(path=path), e) is None, path
    assert SL.notes_of("a b") == "a b" and SL.plugins_of(dict(plugins=[listed(title="X")]))[0]["title"] == "X"
    assert SL.thread_of(dict(thread=[dict(who="us", at="1", text="k")]))[0]["text"] == "k"
    con.execute("INSERT INTO settings VALUES (?, '{\"link\": 5}'), (?, '[]')", (SL.LINK + "a", SL.LINK + "b"))
    assert SL.kept_links(con) == {}
    SL._put(con, SL.ORDER_NAMES, json.dumps({"LA-1": "", "LA-2": 5}))
    assert SL.order_name(con, "LA-1") == "LA-1" and SL.order_name(con, "LA-2") == "LA-2"
    for bad in ("", None, "http://["):
        assert SL.page_link_words(bad, cat()) == ""

def test_a_page_link_is_known_by_its_shape_whatever_its_host_is():
    assert "at other.example, not" in SL.page_link_words(a_link(host="other.example", extra="&g=2"), None)
    assert "at the seller, not" in SL.page_link_words(a_link(host="a" * 64 + "\u00f6.example"), None)

def test_names_and_work_the_host_works_out_too():
    import hashlib
    assert SL.note_name("abc") == hashlib.sha256(b"lumen-aureum paid note v1\nabc").hexdigest()[:32]
    pre = hashlib.sha256(b"lumen-aureum gate work\0ab\x005").digest()
    for bits in (1, 9):
        nonce = bytes.fromhex(SL.work("ab", bits, 5).split("-")[1])
        assert int.from_bytes(hashlib.sha256(pre + nonce).digest(), "big") >> (256 - bits) == 0

