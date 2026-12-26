import contextlib
import json
import os
import re
import sqlite3
import sys
import types
from datetime import date, timedelta
from types import SimpleNamespace as NS

import flask
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import printorders as P
import studiokey
from clockpin import freeze_clock
from plugins import gallery as real
from plugins import print_core as PC

GID, KEY, WORD_KEY = "g-" + "A" * 23, bytes(range(32)), bytes(32)
OTHER = "g-" + "B" * 23
PEM = studiokey.new_pem()
SCHEMA = """
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE audit (id INTEGER PRIMARY KEY, at TEXT, household_id INTEGER, session_id INTEGER, action TEXT, who TEXT);
CREATE TABLE households (id INTEGER PRIMARY KEY, name TEXT, demo INTEGER DEFAULT 0);
CREATE TABLE people (id INTEGER PRIMARY KEY, household_id INTEGER, name TEXT, email TEXT);
CREATE TABLE sessions (id INTEGER PRIMARY KEY, household_id INTEGER, type TEXT, gallery_id TEXT, delivery TEXT);
CREATE TABLE galleries (session_id INTEGER, key TEXT, ekey TEXT, host_fp TEXT, removed_at TEXT, upload_state TEXT, uploaded_at TEXT, link_was TEXT);
"""

class Host:

    kind = "table"

    def __init__(self):
        self.files, self.deleted, self.fetched, self.fail, self.sessions = {}, [], [], None, 0

    def _check(self, name):
        if self.fail and self.fail in name:
            raise OSError("no answer")

    def list(self, prefix):
        self._check(prefix)
        return sorted(n for n in self.files if n.startswith(prefix))

    def stat(self, name):
        return len(self.files[name]) if name in self.files else None

    def get_stream(self, name, out):
        self._check(name)
        self.fetched.append(name)
        out.write(self.files[name])

    def delete(self, name):
        self._check(name)
        self.deleted.append(name)
        self.files.pop(name, None)

    def session(self):
        self.sessions += 1
        return contextlib.nullcontext()

@pytest.fixture
def lab(tmp_path, monkeypatch):
    path, host = tmp_path / "t.db", Host()

    def connect():
        c = sqlite3.connect(path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA synchronous=OFF")
        return c
    con = connect()
    con.executescript(SCHEMA)
    s = NS(on=True, host=host, told=[], kept=tmp_path / "kept", has_host=True)

    def q(sql, args=(), one=False):
        got = con.execute(sql, args).fetchall()
        return (got[0] if got else None) if one else got

    def x(sql, args=()):
        cur = con.execute(sql, args)
        con.commit()
        return cur.lastrowid
    glb = dict(KEPT_ROOT=s.kept, GID_OK=real.GID_OK, is_link=real.is_link, key_bytes=lambda k: dict(k=KEY, e=WORD_KEY)[k], has_host=lambda: s.has_host,
               host_fingerprint=lambda: "h1", gallery_host=lambda: host, BEFORE_DELETE=[], SYNC_HOOKS=[])
    app = flask.Flask("t")
    app.add_url_rule("/settings/plugins", "plugins_settings", lambda: "")
    app.config["clock_ok"] = lambda: True
    app.config["gallery_take_down"] = types.FunctionType((lambda: 0).__code__, glb)
    unlock = []

    def add_column(c, table, col, decl):
        c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    ctx = NS(app=app, q=q, x=x, connect=connect, migrate=lambda sql: con.executescript(sql), on_unlock=lambda f: unlock.append(f) or f,
             add_column=add_column, audit=lambda words, sid=None, who="": s.told.append((words, sid, who)), plugin_on=lambda n: s.on,
             correction_words=lambda t, r: "fix" if r["corrects"] else "", hooks=NS(client_checks=[], today=[]), unlocked=lambda: True)
    monkeypatch.setattr(PC, "_GMOD", [None])
    monkeypatch.setenv("CRM_TESTING", "1")
    PC.register(ctx)
    for f in unlock:
        f()
    x("INSERT INTO settings VALUES (?,?)", (studiokey.CURRENT, PEM))
    x("INSERT INTO households VALUES (1, 'The Sample Family', 0), (2, 'Lane', 0), (3, 'Demo', 1)")
    x("INSERT INTO people VALUES (1, 1, 'Avery Sample', ' Avery@Example.com '), (2, 2, 'Lee Lane', 'lee@example.com'), (3, 3, 'Demo', 'demo@example.com')")
    x("INSERT INTO sessions VALUES (1, 1, 'family', ?, NULL), (2, 2, 'family', ?, NULL)", (GID, OTHER))
    x("INSERT INTO galleries VALUES (1, 'k', NULL, 'h1', NULL, 'up', '2026-01-01', NULL), (2, 'k', NULL, NULL, NULL, 'up', '2026-01-01', 'oldfolder')")
    s.con, s.q, s.x, s.app, s.ctx, s.unlock, s.glb = con, q, x, app, ctx, unlock, glb
    s.core, s.cfg = app.config["print_core"], app.config
    s.set = lambda k, v: x("INSERT OR REPLACE INTO settings VALUES (?,?)", (k, v))
    s.val = lambda sql, *a: (lambda r: r[0] if r else None)(q(sql, a, one=True))
    yield s
    con.close()

def order(n=1, email="avery@example.com", each=3000, item="8x10", plv=1, **kw):
    lines = [dict(p="a" * 24 + ".bin", n="Lane-034.jpg", item=item, qty=2, crop=[0, 0, 1, 1], turn=0, each=each, ppi=300)]
    return dict(dict(v=1, oid=f"{n:032x}", at="2026-06-20T15:00:00Z", plv=plv, cur="USD", who=dict(name="Avery Sample", email=email, phone=""),
                     ship=dict(how="pickup"), lines=lines, sub=2 * each, ack=True, rel=dict(kind="new", prev=None), note=""), **kw)

def send(s, data, gid=GID, name=None, raw=None, key=KEY):
    env = raw if raw is not None else P.seal_order(data, s.core.studio_public(), gid, key)
    path = f"{gid}/orders/{name or P.host_name(env)}"
    s.host.files[path] = env
    return path

def orders(s):
    return [dict(r) for r in s.q("SELECT * FROM print_orders ORDER BY id")]

def collect(s, gid=GID, **kw):
    return s.core.collect_from(gid, s.host, **kw)

def test_an_order_is_recorded_with_its_client_and_then_leaves_the_host(lab):
    s = lab
    first = P.starter_items()[2]
    path = send(s, order(item=first["id"], each=first["each"]))
    s.host.files[f"{GID}/orders/index.html"] = b""
    s.host.files["g/other.las"] = b"x"
    assert collect(s) == 1 and s.host.deleted == [path]
    (o,) = orders(s)
    assert (o["state"], o["contact_id"], o["session_id"], o["gid"], o["bill_name"], o["plv"], o["flags"]) == ("new", 1, 1, GID, "Avery Sample", 1, "{}")
    (ln,) = s.q("SELECT * FROM print_order_lines")
    assert (ln["n"], ln["label"], ln["w"], ln["h"], ln["qty"], ln["each_cents"], ln["shown_cents"], ln["crop_confirmed"]) == (
        1, first["label"], first["w"], first["h"], 2, first["each"], first["each"], 1)
    (a,) = s.q("SELECT * FROM audit")
    assert a["action"] == "Print order received from Avery Sample: 2 prints" and a["who"] == "Lumen Aureum" and s.told == []

def test_the_price_is_the_photographers_not_the_one_the_page_sent(lab):
    s = lab
    items = [dict(id="i1", label="8x10 matte", w=8, h=10, finish="matte", each_cents=4000), dict(id="i2", label="Ask", w=1, h=1, each_cents=None)]
    s.x("INSERT INTO price_list_versions VALUES (1, ?, '')", (json.dumps(dict(items=items)),))
    s.x("INSERT INTO price_list_versions VALUES (3, '{', '')")
    s.set("prints_plv", "2")
    s.x("INSERT INTO price_list_items (id, label, w, h, each_cents) VALUES ('i1', '8x10 lustre', 8, 10, 5000)")
    for n, (plv, item, crop) in enumerate(((1, "i1", [0, 0, 1, 1]), (2, "i1", [0, 0, 0.5, 1]), (1, "i2", [0, 0, 1, 1]), (3, "i1", [0, 0, 1, 1]),
                                           (1, "gone", [0, 0, 1, 1]))):
        o = order(n, item=item, plv=plv, each=100)
        o["lines"][0]["crop"] = crop
        send(s, o)
        assert collect(s) == 1
    got = [(r["label"], r["each_cents"], r["shown_cents"], r["crop_confirmed"]) for r in s.q("SELECT * FROM print_order_lines ORDER BY id")]
    assert got == [("8x10 lustre", 4000, 100, 1), ("8x10 lustre", 5000, 100, 0), ("Ask", 100, 100, 1), ("8x10 lustre", 100, 100, 1), ("gone", 100, 100, 1)]
    assert s.core.list_price({"a": dict(each_cents="x")}, "a") is None and s.core.price_list_of(9) == {}
    s.set("prints_plv", "junk")
    assert list(s.core.price_list_of(1)) == ["i1", "i2"]
    s.x("DELETE FROM price_list_versions")
    assert list(s.core.price_list_of(1)) == ["i1"]
    s.set("prints_plv", "0")
    assert list(s.core.price_list_of(1)) == ["i1"]

def test_the_finish_the_client_chose_is_on_the_line(lab):
    s = lab
    s.x("INSERT INTO price_list_items (id, label, w, h, finish, each_cents) VALUES ('i1', '8x10', 8, 10, 'lustre', 5000)")
    send(s, order(item="i1"))
    collect(s)
    assert s.val("SELECT finish FROM print_order_lines") == "lustre"

def test_a_gallery_with_a_passphrase_and_one_from_an_older_folder(lab, monkeypatch):
    import upgrade_140
    s = lab
    s.x("UPDATE galleries SET ekey='e' WHERE session_id=1")
    send(s, order(1), key=WORD_KEY)
    assert collect(s) == 1
    asked = []

    def older(kmap, env, folder, key):
        asked.append((env, folder, key))
        if env == b"bad":
            raise ValueError
        return json.dumps(order(2)).encode()
    monkeypatch.setattr(upgrade_140, "open_order_before_links", older)
    send(s, None, gid="oldfolder", raw=b"good", name="a" * 32 + ".las")
    send(s, None, gid="oldfolder", raw=b"bad", name="b" * 32 + ".las")
    assert collect(s, gid="oldfolder") == 1 and asked == [(b"good", "oldfolder", KEY), (b"bad", "oldfolder", KEY)]
    assert orders(s)[1]["gid"] == OTHER and len(list(s.core.unopened_dir(OTHER).iterdir())) == 1

def test_the_largest_order_is_fetched_and_nothing_larger(lab):
    from latens_arca import signata
    s = lab
    body = json.dumps(order()).encode()
    spare = 65536 - signata.studio_overhead(len(GID)) - len(body)
    env = signata.seal_studio("print-order", s.core.studio_public(), body + b" " * spare, gid=GID, link_key=KEY)
    assert len(env) == 65536
    send(s, None, raw=env, name="a" * 32 + ".las")
    assert collect(s) == 1 and len(orders(s)) == 1
    big = send(s, None, raw=env + b"x", name="b" * 32 + ".las")
    assert collect(s) == 0 and big in s.host.deleted and big not in s.host.fetched

def test_an_order_the_host_sends_part_of_stays_there(lab):

    s = lab
    path = send(s, order())
    whole, real = s.host.files[path], s.host.get_stream
    s.host.get_stream = lambda name, out: out.write(whole[:len(whole) // 2])
    with pytest.raises(OSError, match="of a print order"):
        collect(s)
    assert collect(s, strict=False) == 0 and s.host.files == {path: whole} and s.told == []
    assert not s.core.unopened_dir(GID).exists() or not list(s.core.unopened_dir(GID).iterdir())
    s.host.get_stream = real
    assert collect(s) == 1 and len(orders(s)) == 1 and path not in s.host.files

def test_a_file_too_large_to_fetch_is_not_said_to_be_set_aside(lab):
    s = lab
    send(s, None, raw=b"x" * 65537, name="f" * 32 + ".las")
    collect(s)
    assert "not kept (larger than any order)" in str(s.told) and "set aside" not in str(s.told)

def test_a_check_inside_a_request_keeps_what_the_request_did(lab):
    s = lab
    send(s, order())
    with s.app.test_request_context():
        flask.g.db = s.con
        s.con.execute("INSERT INTO households VALUES (9, 'Just added', 0)")
        assert collect(s) == 1
    send(s, order())
    assert collect(s) == 0 and len(orders(s)) == 1 and s.val("SELECT name FROM households WHERE id=9") == "Just added"

def test_when_the_order_reached_the_host(lab, tmp_path):
    from datetime import datetime
    f = tmp_path / "a.las"
    f.write_bytes(b"x")
    os.utime(f, (1782000000, 1782000000))
    want = datetime.fromtimestamp(1782000000).isoformat(timespec="seconds")
    at = lab.core.host_mtime
    assert at(NS(kind="local", _p=lambda n: tmp_path / n), "a.las") == want and at(NS(kind="local", _p=lambda n: tmp_path / n), "gone") is None
    sftp = NS(kind="sftp", _p=lambda n: "/srv/" + n, _run=lambda fn: fn(NS(stat=lambda p: NS(st_mtime=1782000000 if p == "/srv/a.las" else 0))))
    assert at(sftp, "a.las") == want and at(NS(kind="s3"), "a.las") is None

def test_an_order_is_taken_in_once(lab):
    s = lab
    send(s, order())
    assert collect(s) == 1
    path = send(s, order())
    assert collect(s) == 0 and len(orders(s)) == 1 and path in s.host.deleted
    s.x("DELETE FROM print_orders")
    send(s, order())
    assert collect(s) == 0 and orders(s) == []

def test_an_order_from_an_address_not_on_file_is_never_billed_to_another_client(lab):
    s = lab
    for n, email in enumerate(("lee@example.com", "new@example.com", "AVERY@example.com")):
        send(s, order(n, email=email))
        collect(s)
    assert [(o["state"], o["contact_id"]) for o in orders(s)] == [("unmatched", None), ("unmatched", None), ("new", 1)]
    assert "from someone not on file" in s.val("SELECT action FROM audit ORDER BY id")
    assert s.core.other_contact(1, " LEE@example.com") == dict(id=2, name="Lee Lane", client="Lane")
    for email in ("avery@example.com", "demo@example.com", "", None, "x@example.com"):
        assert s.core.other_contact(1, email) is None
    assert s.core.other_contact(99, "lee@example.com")["id"] == 2 and s.core.match_contact(99, "lee@example.com") is None
    assert s.core.match_contact(1, "") is None is s.core.match_contact(1, None)

def test_an_order_that_breaks_a_rule_is_kept_to_look_at(lab):
    s = lab
    send(s, order(sub=1))
    assert collect(s) == 1 and s.host.files == {}
    (o,) = orders(s)
    assert o["state"] == "unreadable" and "does not add up" in json.loads(o["flags"])["why"] and json.loads(o["payload"])["sub"] == 1
    assert o["oid"] == f"{1:032x}"
    send(s, order(oid="short"))
    assert collect(s) == 1 and re.fullmatch("x[0-9a-f]{31}", orders(s)[1]["oid"])

def test_a_file_that_does_not_open_is_set_aside_up_to_twenty(lab, monkeypatch):
    s = lab
    one = send(s, None, raw=b"junk", name="a" * 32 + ".las")
    assert collect(s) == 0 and one in s.host.deleted
    d = s.core.unopened_dir(GID)
    assert d == s.kept / GID / "orders-unopened" and [f.read_bytes() for f in d.iterdir()] == [b"junk"]
    assert s.told == [("1 file in the gallery's orders folder could not be opened and was removed from the host; 1 set aside", 1, "Lumen Aureum")]
    for i in range(21):
        send(s, None, raw=b"junk", name=f"{i:032x}.las")
    s.told.clear()
    collect(s)
    assert len(list(d.iterdir())) == 20 and s.host.files == {}
    assert s.told[0][0] == ("21 files in the gallery's orders folder could not be opened and were removed from the host; 19 set aside; "
                            "2 not kept (over the 20 files or 2 MB set aside per gallery)")
    s.told.clear()
    collect(s)
    assert s.told == []

def test_what_is_set_aside_stays_under_its_size(lab, monkeypatch):
    s = lab
    monkeypatch.setattr(PC, "UNOPENED_MAX_BYTES", 10)
    for i in range(3):
        send(s, None, raw=b"12345", name=f"{i:032x}.las")
    collect(s)
    assert len(list(s.core.unopened_dir(GID).iterdir())) == 2
    big = send(s, None, raw=b"x" * 65537, name="f" * 32 + ".las")
    s.host.fail = big
    with pytest.raises(OSError):
        collect(s)
    s.host.fail = None
    assert s.host.files == {big: b"x" * 65537}

def test_a_host_that_fails_loses_no_order(lab):
    s = lab
    one, two = send(s, order(1)), send(s, order(2))
    s.host.fail = min(one, two)
    with pytest.raises(OSError):
        s.glb["BEFORE_DELETE"][0](GID, s.host)
    assert len(s.host.files) == 2
    assert collect(s, strict=False) == 1 and list(s.host.files) == [min(one, two)]
    s.host.fail = None
    assert collect(s) == 1 and s.host.files == {} and collect(s, gid="nobody") == 0

def test_one_file_that_fails_does_not_hold_the_others(lab):
    s = lab
    s.x("INSERT INTO print_galleries (session_id, ever) VALUES (1, 1)")
    s.host.fail = min(send(s, order(1)), send(s, order(2)))
    good = []
    assert s.cfg["prints_collect"](read=good) == 1 and good == [GID]

def test_every_gallery_that_ever_offered_prints_is_read(lab):
    s = lab
    s.x("INSERT INTO print_galleries (session_id, ever) VALUES (1, 1), (2, 1)")
    send(s, order(1))
    send(s, order(2), gid=OTHER)
    good, bad = [], []
    s.host.fail = OTHER
    assert s.cfg["prints_collect"](failed=bad, read=good) == 1 and (good, bad) == ([GID], [OTHER]) and s.cfg["prints_collect"]() == 0
    check = s.ctx.hooks.client_checks[0]
    assert check([2]) == dict(got=[], failed=True, read=False)
    s.host.fail = None
    assert check([1]) == dict(got=[], failed=False, read=True) and check([2]) == dict(got=["1 new print order"], failed=False, read=True)
    assert check(None) == dict(got=[], failed=False, read=False)
    for sql in ("UPDATE print_galleries SET ever=0", "UPDATE print_galleries SET ever=1; UPDATE galleries SET host_fp='h2'",
                "UPDATE galleries SET host_fp='h1', removed_at='x'", "UPDATE galleries SET removed_at=NULL, upload_state='failed'"):
        s.con.executescript(sql)
        good.clear()
        s.cfg["prints_collect"](read=good)
        assert good == [], sql
    s.con.executescript("UPDATE galleries SET upload_state='up'; UPDATE sessions SET gallery_id='../x' WHERE id=1")
    s.cfg["prints_collect"](read=good)
    assert good == [OTHER]
    s.has_host = False
    assert s.cfg["prints_collect"]() == 0

def test_the_gallery_is_found_by_its_link_or_the_folder_it_had(lab):
    row = lab.core.gallery_row
    assert row(sid=1)["gallery_id"] == GID and row(gid=GID)["sid"] == 1 and row(gid="oldfolder")["sid"] == 2 and row(gid="x") is None
    lab.x("UPDATE galleries SET link_was=? WHERE session_id=2", (GID,))
    assert row(gid=GID)["sid"] == 1
    lab.x("UPDATE sessions SET delivery='files' WHERE id=1")
    assert row(sid=1) is None and row(gid=GID)["sid"] == 2

def test_orders_that_come_while_off_are_kept_and_counted_on_today(lab):
    s = lab

    def today():
        with s.app.test_request_context():
            return [t["text"] for t in s.ctx.hooks.today[0]()]
    s.on = False
    send(s, order(1))
    collect(s)
    assert json.loads(orders(s)[0]["flags"]) == {} and today() == []
    s.set("plugin_off_n_prints", "2")
    send(s, order(2))
    send(s, order(3, sub=1))
    collect(s)
    assert [json.loads(o["flags"]).get("off_n") for o in orders(s)] == [None, 2, 2]
    assert today() == ["2 print orders arrived while print orders are off (kept: turn print orders on to review them)"]
    s.x("UPDATE print_orders SET state='closed' WHERE id=3")
    assert today()[0].startswith("1 print order arrived while")
    s.set("plugin_off_n_prints", "3")
    assert today() == []
    s.set("prints_offers_stuck", "1")
    assert today() == ["Print offers still on 1 gallery: the web host did not answer. Tried again at each gallery check."]
    s.set("prints_offers_stuck", "2")
    assert "2 galleries:" in today()[0]
    s.on = True
    assert today() == []
    send(s, order(4))
    collect(s)
    assert "off_n" not in json.loads(orders(s)[3]["flags"])

def offered(s):
    return {r["session_id"]: r["offer_sig"] for r in s.q("SELECT * FROM print_galleries")}

def test_turned_off_the_offers_come_down_and_a_waiting_order_keeps_its_folder(lab):
    s = lab
    s.x("INSERT INTO print_galleries (session_id, offer_sig, ever) VALUES (1, 'a', 0), (2, 'b', 0)")
    waiting = send(s, order(), gid=OTHER)
    for g_ in (GID, OTHER):
        for n in ("offer.bin", "offer-kid.php", "orders/index.html", "orders/keep.txt"):
            s.host.files[f"{g_}/{n}"] = b""
    check = s.glb["SYNC_HOOKS"][0]
    check()
    assert offered(s) == {1: "a", 2: "b"}
    s.on, s.host.fail = False, f"{OTHER}/offer.bin"
    assert s.core.offers_down() == 1 and offered(s) == {1: "", 2: "b"} and s.core.setting("prints_offers_stuck") == "1"
    assert s.host.deleted[:2] == [f"{GID}/offer-kid.php", f"{GID}/offer.bin"] and [t[:2] for t in s.told] == [
        ("Prints no longer offered on the gallery (print orders are off)", 1)]
    s.host.fail = None
    check()
    assert offered(s) == {1: "", 2: ""} and s.core.setting("prints_offers_stuck") == ""
    assert set(s.host.files) == {waiting, f"{OTHER}/orders/index.html", f"{OTHER}/orders/keep.txt"} and len(s.told) == 2
    s.set("prints_offers_stuck", "1")
    s.on = True
    check()
    assert s.core.setting("prints_offers_stuck") == ""

def test_offers_on_a_gallery_off_the_web_or_on_another_host_are_not_asked_about(lab):
    s = lab
    s.on = False
    s.x("INSERT INTO print_galleries (session_id, offer_sig) VALUES (1, 'a'), (2, 'b')")
    s.x("UPDATE galleries SET removed_at='2026-01-01' WHERE session_id=1")
    s.x("UPDATE galleries SET host_fp='h2' WHERE session_id=2")
    assert s.core.offers_down() == 0 and offered(s) == {1: "", 2: "b"} and s.host.deleted == []
    s.x("UPDATE galleries SET host_fp=NULL WHERE session_id=2")
    s.has_host = False
    assert s.core.offers_down() == 0 and s.host.deleted == []
    s.has_host = True
    s.x("UPDATE sessions SET gallery_id='../x' WHERE id=2")
    assert s.core.offers_down() == 0 and s.host.deleted == [] and offered(s)[2] == "b"

def test_the_photos_stay_while_prints_are_offered_or_an_order_is_open(lab):
    s = lab
    held = s.cfg["print_hold"]
    assert held(1) is False
    s.x("INSERT INTO print_galleries (session_id, offer_sig, ever) VALUES (1, 'a', 1)")
    assert held(1) is True and held(2) is False and s.cfg["print_galleries_on"]("h1") == 1 and s.cfg["print_galleries_on"]("h2") == 0
    s.x("UPDATE galleries SET removed_at='2026-01-01'")
    assert held(1) is False
    add_order(s, state="paid")
    assert held(1) is True and s.cfg["print_orders_of"](1) == 1
    s.x("UPDATE print_orders SET state='closed'")
    assert held(1) is False

SHIP = dict(how="other", name="Gran", addr1="12 Elm St", city="Springfield", state="IL", zip="62704", country="US")

@pytest.mark.parametrize("ship, contact, days, state, reduced", [
    (SHIP, 1, 365, "closed", True), (SHIP, 1, 364, "closed", False), (SHIP, 1, 365, "shipped", False), (SHIP, 1, 365, "canceled", True),
    (dict(SHIP, how="me"), 1, 365, "closed", False), (dict(SHIP, how="me"), None, 365, "expired", True)])
def test_an_address_goes_a_year_after_the_order_closed(lab, monkeypatch, ship, contact, days, state, reduced):
    s = lab
    freeze_clock(monkeypatch)
    add_order(s, state=state, contact_id=contact, payload=json.dumps(dict(ship=ship, note="n")),
              closed_at=(date.today() - timedelta(days=days)).isoformat() + "T10:00:00")
    s.cfg["print_trim"]()
    (o,) = orders(s)
    left = json.loads(o["payload"])
    assert left["note"] == "n" and ("addr1" in left["ship"]) is not reduced and left["ship"]["zip"] == "62704"
    assert len(s.told) == int(reduced) and (o["reduced_at"] is not None) is (days >= 365 and state != "shipped")
    s.cfg["print_trim"]()
    assert len(s.told) == int(reduced)

def add_order(s, session_id=1, state="closed", **kw):
    kw = dict(dict(oid=os.urandom(16).hex(), gid=GID, session_id=session_id, state=state, payload="{}", bill_name="Avery", contact_id=1), **kw)
    return s.x(f"INSERT INTO print_orders ({', '.join(kw)}) VALUES ({', '.join('?' * len(kw))})", tuple(kw.values()))

def paid(s, oid, cents, day, kind="payment", **kw):
    kw = dict(order_id=oid, kind=kind, amount_cents=cents, received=day, **kw)
    return s.x(f"INSERT INTO print_payments ({', '.join(kw)}) VALUES ({', '.join('?' * len(kw))})", tuple(kw.values()))

def invoice(total, ship, tax, **kw):
    return dict(total=total, ship_cents=ship, tax_cents=tax, **kw)

def cost(s, oid, day="2026-03-01", kind="order", **kw):
    kw = dict(dict(order_id=oid, day=day, kind=kind, products=0, shipping=0, tax=0, other=0), **kw)
    return s.x(f"INSERT INTO print_lab_costs ({', '.join(kw)}) VALUES ({', '.join('?' * len(kw))})", tuple(kw.values()))

def test_payments_split_into_prints_shipping_and_tax_add_up_to_the_invoice(lab):
    s, year = lab, lab.cfg["prints_year"]
    o = add_order(s, invoice_number="P-1", invoice_data=json.dumps(invoice(10000, 1000, 701)))
    for cents, day in ((3333, "2025-12-31"), (3333, "2026-01-02"), (3334, "2026-01-03")):
        paid(s, o, cents, day, method="Card")
    paid(s, o, 999, "2026-01-04", voided="2026-01-05")
    a, b = year(2025), year("2026")
    assert [(r["amount"], r["sales"], r["ship"], r["tax"]) for r in a["rows"]] == [(3333, 2766, 333, 234)]
    assert [(r["amount"], r["sales"], r["ship"], r["tax"]) for r in b["rows"]] == [(3333, 2766, 334, 233), (3334, 2767, 333, 234)]
    assert (a["sales"] + b["sales"], a["shipping"] + b["shipping"], a["tax"] + b["tax"]) == (8299, 1000, 701)
    assert b["received"] == 6667 and b["profit"] == 6667 - 467 and b["any"] is True and year(2024)["any"] is False
    r = b["rows"][0]
    assert (r["day"], r["invoice"], r["who"], r["kind"], r["method"], r["fix"]) == ("2026-01-02", "P-1", "Avery", "payment", "Card", "")
    paid(s, o, 10000, "2026-02-01", kind="refund", corrects=1)
    c = year(2026)
    assert c["refunds"] == 10000 and c["received"] == -3333 and c["rows"][-1]["amount"] == -10000 and c["rows"][-1]["fix"] == "fix"
    assert (a["tax"] + c["tax"], a["shipping"] + c["shipping"], a["sales"] + c["sales"]) == (0, 0, 0)

def test_a_payment_keeps_the_invoice_it_was_made_against(lab):
    s, year = lab, lab.cfg["prints_year"]
    first, second = invoice(1000, 100, 50, at="2026-03-01T09:00:00", number="P-1"), invoice(2000, 0, 0, at="2026-05-01T09:00:00", number="P-2")
    o = add_order(s, invoice_number="P-3", invoice_data=json.dumps(invoice(500, 0, 100)), flags=json.dumps(dict(voided=[second, first, "x", dict(at="2020")])))
    for day in ("2026-02-01", "2026-04-01", "2026-06-01"):
        paid(s, o, 1000, day)
    assert [r["invoice"] for r in year(2026)["rows"]] == ["P-1", "P-2", "P-3"]
    s.x("UPDATE print_orders SET invoice_data=NULL, invoice_number=NULL")
    assert [r["invoice"] for r in year(2026)["rows"]] == ["P-1", "P-2", "P-2"]
    s.x("UPDATE print_orders SET flags='{', invoice_data='{'")
    y = year(2026)
    assert [(r["invoice"], r["sales"], r["tax"]) for r in y["rows"]] == [("", 0, 0)] * 3 and y["received"] == 3000

def test_a_payment_on_the_day_the_order_changed_is_for_the_new_invoice(lab):
    s = lab
    old = invoice(1000, 0, 100, at="2026-03-01", number="P-1")
    paid(s, add_order(s, invoice_number="P-2", invoice_data=json.dumps(invoice(1000, 0, 50)), flags=json.dumps(dict(voided=[old]))), 1000, "2026-03-01")
    assert [(r["invoice"], r["tax"]) for r in s.cfg["prints_year"](2026)["rows"]] == [("P-2", 50)]

def test_an_erased_clients_payments_keep_their_parts(lab):
    s = lab
    o = add_order(s, invoice_data=json.dumps(invoice(10700, 1000, 700)))
    paid(s, o, 10700, "2026-02-01")
    paid(s, o, 1070, "2026-02-02", kind="refund")
    s.x("INSERT INTO print_books (day, what, amount_cents) VALUES ('2026-02-03', 'payment', 5)")
    parts = ("received", "sales", "shipping", "tax", "refunds", "profit")
    before = s.cfg["prints_year"](2026)
    s.cfg["print_keep_books"]([1])
    s.x("DELETE FROM print_payments")
    after = s.cfg["prints_year"](2026)
    assert [after[k] for k in parts] == [before[k] for k in parts] == [9635, 8100, 900, 630, 1070, 9005]
    assert [(r["sales"], r["ship"], r["tax"]) for r in after["rows"]] == [(0, 0, 0), (9000, 1000, 700), (-900, -100, -70)]

def test_what_the_lab_cost(lab):
    s = lab
    o = add_order(s, invoice_number="P-1")
    cost(s, o, products=1000, shipping=200, tax=90, other=50, lab_name="Lab", lab_number="7")
    cost(s, o, kind="refund", products=-100, tax=-9)
    cost(s, o, kind="remake", day="2027-01-01", products=5)
    y = s.cfg["prints_year"](2026)
    assert (y["cost"], y["lab_tax"], y["profit"], y["received"], y["any"]) == (1150, 81, -1231, 0, True)
    assert [(c["what"], c["lab"], c["number"], c["products"], c["tax"]) for c in y["costs"]] == [("lab order", "Lab", "7", 1000, 90), ("lab refund", "", "", -100, -9)]
    assert s.cfg["prints_year"](2027)["costs"][0]["what"] == "remake"

def test_money_stays_in_the_year_when_a_client_is_deleted(lab):
    s = lab
    o, other = add_order(s, invoice_data=json.dumps(invoice(5000, 0, 0))), add_order(s, session_id=2)
    paid(s, o, 5000, "2026-02-01")
    paid(s, o, 1000, "2026-02-02", kind="refund")
    paid(s, o, 700, "2026-02-03", voided="x")
    paid(s, other, 50, "2026-02-04")
    cost(s, o, products=1000, shipping=200, other=50, tax=90)
    cost(s, o, day="2026-03-02")
    held = s.cfg["print_money_held"]
    assert held(1) == 40.0 and held(2) == 0.5 and held(3) == 0
    before = s.cfg["prints_year"](2026)
    s.cfg["print_keep_books"]([1])
    s.x("DELETE FROM print_payments WHERE order_id=?", (o,))
    s.x("DELETE FROM print_lab_costs")
    after = s.cfg["prints_year"](2026)
    assert [after[k] for k in ("received", "cost", "lab_tax", "profit")] == [before[k] for k in ("received", "cost", "lab_tax", "profit")] == [4050, 1250, 90, 2710]
    assert [(r["day"], r["what"], r["amount_cents"]) for r in s.q("SELECT * FROM print_books")] == [
        ("2026-02-01", "payment", 5000), ("2026-02-02", "refund", -1000), ("2026-03-01", "lab_cost", 1250), ("2026-03-01", "lab_tax", 90)]
    assert [(r["who"], r["amount"]) for r in after["rows"]] == [("Avery", 50), ("Deleted client", 5000), ("Deleted client", -1000)]

def test_the_accountants_files(lab):
    s = lab
    assert s.cfg["prints_accounts"](2026) == []
    o = add_order(s, invoice_number="P-1", invoice_data=json.dumps(invoice(10000, 1000, 700)))
    p = paid(s, o, 10000, "2026-01-02", method="Check")
    paid(s, o, 1050, "2026-01-03", kind="refund", corrects=p)
    cost(s, o, products=1005, shipping=200, other=1, tax=90, lab_name="Lab", lab_number="7")
    (a, ah, ar), (b, bh, br) = s.cfg["prints_accounts"](2026)
    assert (a, b) == ("prints.csv", "print-lab-costs.csv") and all(len(r) == len(ah) for r in ar) and len(br[0]) == len(bh)
    assert ar[0] == ["2026-01-02", "P-1", "Avery", "payment", "Check", "100.00", "83.00", "10.00", "7.00", ""] and ar[1][5] == "-10.50" and ar[1][-1] == "fix"
    assert br == [["2026-03-01", "P-1", "Avery", "Lab", "lab order", "7", "10.05", "2.00", "0.01", "0.90"]]
    assert s.cfg["prints_corrections"](2026) == [dict(day="2026-01-03", words="fix", amount=-10.5)] and s.cfg["prints_corrections"](2025) == []

def test_the_clients_statement_lists_what_was_billed_to_them(lab):
    s = lab
    o = add_order(s, invoice_number="P-1", invoice_issued="2026-01-01", invoice_data=json.dumps(invoice(10050, 0, 0)))
    add_order(s, invoice_number="P-2")
    add_order(s, contact_id=2, invoice_number="P-9", invoice_data="{}")
    paid(s, o, 10050, "2026-01-02", method="Check")
    paid(s, o, 50, "2026-01-03", kind="refund")
    paid(s, o, 60, "2026-01-03", voided="x")
    assert s.cfg["prints_statement"](1) == (
        [dict(sid=1, number="P-1", issued="2026-01-01", amount=100.5, kind="Print order")],
        [dict(sid=1, received="2026-01-02", method="Check", kind="print order", amount=100.5),
         dict(sid=1, received="2026-01-03", method="", kind="print refund", amount=-0.5),
         dict(sid=1, received="2026-01-03", method="", kind="credit (refund, not owed)", amount=0.5)])
    assert [i["number"] for i in s.cfg["prints_statement"](2)[0]] == ["P-9"]

def test_the_one_cost_an_early_order_had_becomes_its_first(lab):
    s = lab
    base = dict(ordered_at="2026-01-05T10:00:00", cost_products=100, cost_tax=9, lab_name="Lab", lab_orders='[{"number": 7}]')
    add_order(s, **base)
    add_order(s, state="canceled", cancel_lab="Canceled at the lab", closed_at="2026-01-09T10:00:00", **dict(base, lab_orders="{"))
    add_order(s, state="canceled", cancel_lab="Asked", **dict(base, lab_orders="[]", cost_products=None, cost_shipping=3, cost_other=4))
    add_order(s, ordered_at="2026-01-05")
    add_order(s, cost_products=5)
    for _ in range(2):
        for f in s.unlock:
            f()
    got = [(r["order_id"], r["day"], r["kind"], r["lab_number"], r["products"], r["shipping"], r["tax"], r["other"], r["reverses"]) for r in
           s.q("SELECT * FROM print_lab_costs ORDER BY id")]
    assert got == [(1, "2026-01-05", "order", "7", 100, 0, 9, 0, None), (2, "2026-01-05", "order", "", 100, 0, 9, 0, None),
                   (2, "2026-01-09", "refund", "", -100, 0, -9, 0, 2), (3, "2026-01-05", "order", "", 0, 3, 9, 4, None)]
    assert {r["lab_name"] for r in s.q("SELECT * FROM print_lab_costs")} == {"Lab"}

@pytest.mark.parametrize("sets, counted", [(dict(plugin_on_prints="0", plugin_off_at_prints="2026-01-05T10:00:00"), True),
                                           (dict(plugin_on_prints="1", plugin_off_at_prints="2026-01-05T10:00:00"), False), (dict(plugin_on_prints="0"), False),
                                           (dict(plugin_on_prints="0", plugin_off_at_prints="2026-01-05T10:00:00", plugin_off_n_prints="4"), False)])
def test_orders_that_came_while_off_before_the_update_still_count(lab, sets, counted):
    s = lab
    for at, flags in (("2026-01-05T09:59:59", "{}"), ("2026-01-05T10:00:00", '{"why": "x"}'), ("2026-01-06", "{")):
        add_order(s, collected_at=at, flags=flags)
    for k, v in sets.items():
        s.set(k, v)
    for f in s.unlock:
        f()
    got = [o["flags"] for o in orders(s)]
    assert got == (["{}", '{"why": "x", "off_n": 1}', '{"off_n": 1}'] if counted else ["{}", '{"why": "x"}', "{"])
    assert s.core.setting("plugin_off_n_prints") == ("1" if counted else sets.get("plugin_off_n_prints", ""))

def test_a_database_from_before_a_column_gets_it(tmp_path, lab):
    s = lab
    s.con.executescript("ALTER TABLE print_payments DROP COLUMN corrects; ALTER TABLE print_galleries DROP COLUMN proofs")
    s.unlock[0]()
    assert {"corrects", "note"} <= {r[1] for r in s.q("PRAGMA table_info(print_payments)")} and "proofs" in {r[1] for r in s.q("PRAGMA table_info(print_galleries)")}

def test_the_studio_key_is_the_one_kept(lab):
    s = lab
    assert s.core.studio_pem() == PEM and len(s.core.key_map()) == 1 and len(s.core.studio_public()) == 97
    s.x("DELETE FROM settings")
    made = s.core.studio_pem()
    assert made.startswith("-----BEGIN PRIVATE KEY") and s.core.setting(studiokey.CURRENT) == made and s.core.setting("none", "d") == "d"

def test_the_gallery_module_is_there_before_the_plugin_is(monkeypatch):
    monkeypatch.setattr(PC, "_GMOD", [None])
    from plugins import gallery as now
    assert PC._G() is now

