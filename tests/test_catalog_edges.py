import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_env as K
import plugin_catalog as PC
import plugin_install as P
from clockpin import freeze_clock
from test_catalog_two_lists import FREE, base, paid_entry, seller, signed

SHA = "a" * 64

@pytest.fixture(autouse=True)
def _calm_day(monkeypatch):
    freeze_clock(monkeypatch)

def takes(e=None, **parts):
    try:
        PC.parse(signed(base(**(dict(plugins=[e]) if e is not None else {}), **parts)))
        return True
    except PC.Refused:
        return False

def link(n):
    return "https://x.example/" + "a" * (n - 18)

@pytest.mark.parametrize("field,most", [("title", 80), ("about", 400), ("tagline", 120), ("category", 30), ("license", 40), ("whatsnew", 600)])
def test_a_text_field_at_its_longest_and_one_past_it(field, most):
    assert takes(dict(FREE, **{field: "x"})) and takes(dict(FREE, **{field: "x" * most})) and takes(dict(FREE, **{field: " " + "x" * most}))
    for bad in ("x" * (most + 1), "", "  ", "a\nb", 5):
        assert not takes(dict(FREE, **{field: bad})), bad

@pytest.mark.parametrize("field,good,bad", [
    ("links", [[link(P.MAX_LINK)], [link(30)] * 3], [[], [link(30)] * 4, [link(P.MAX_LINK + 1)], ["http://x.example/a"], [5], "https://x"]),
    ("source", [link(P.MAX_LINK)], [link(P.MAX_LINK + 1), "http://x.example/a", 5]),
    ("size", [1, P.MAX_PACKAGE], [0, P.MAX_PACKAGE + 1, True, "5"]),
    ("released", ["2026-12-01"], ["2026-12-1", 20261201]),
    ("adds", [[], ["x" * 160] * 8], [["x"] * 9, ["x" * 161], "x"]),
    ("reach", [[], [dict(what="x" * 60, why="x" * 240)] * 6], [[dict(what="x", why="x")] * 7, [dict(what="x" * 61, why="x")],
                                                             [dict(what="x", why="x" * 241)], [dict(what="x")], ["x"], "x"]),
    ("icon", [dict(path="a.png", sha256=SHA)], [dict(path="a.jpg", sha256=SHA), dict(path="../a.png", sha256=SHA), dict(path="a.png", sha256="a"),
                                                dict(path="a.png"), "a.png"]),
    ("screenshots", [[], [dict(path="a.jpg", sha256=SHA)] * 4], [[dict(path="a.jpg", sha256=SHA)] * 5, [dict(path="a.gif", sha256=SHA)], "x"]),
    ("sha256", ["b" * 64], ["b" * 63, None]), ("price", ["free", "later"], [None, 5]), ("name", ["ab"], ["", "A b", None])])
def test_every_other_field(field, good, bad):
    assert all(takes(dict(FREE, **{field: v})) for v in good)
    for v in bad:
        assert not takes(dict(FREE, **{field: v})), v

def test_the_list_itself():
    many = [dict(FREE, name=f"p{i}") for i in range(201)]
    assert takes(plugins=many[:200]) and not takes(plugins=many) and not takes(plugins=[FREE, FREE]) and not takes(plugins=[5]) and not takes(plugins={})
    assert takes(serial=1) and takes(serial=2 ** 53 - 1)
    for bad in (dict(serial=0), dict(serial=2 ** 53), dict(serial=True), dict(serial="5"), dict(list=1), dict(list=True), dict(list=None),
                dict(format="other"), dict(issued="2026-12-01"), dict(expires="2026-12-01"), dict(sellers="x"), dict(core="x")):
        assert not takes(**bad), bad
    raw = signed(base())
    assert PC.parse(raw + b" " * (PC.MAX_CATALOG - len(raw)))["serial"] == 5
    for bad in (raw + b" " * (PC.MAX_CATALOG - len(raw) + 1), b"[]", b"\xff", raw.decode()):
        with pytest.raises(PC.Refused):
            PC.parse(bad)

@pytest.mark.parametrize("change", [dict(buy="http://lumenaureum.org/c/beta/"), dict(buy="https://other.example/c/beta/"),
                                    dict(buy="https://lumenaureum.org:443/c/"), dict(buy="https://me@lumenaureum.org/c/"),
                                    dict(buy="https://lumenaureum.org/c/?a=1"), dict(buy="https://lumenaureum.org/c/?"),
                                    dict(buy="https://lumenaureum.org/c/#a"), dict(buy="https://lumenaureum.org/c/#"),
                                    dict(buy="https://lumenaureum.org"), dict(buy="https://lumenaureum.org/é"), dict(buy=None),
                                    dict(buy="https://lumenaureum.org:x/"), dict(buy="https://lumenaureum.org/" + "a" * P.MAX_LINK),
                                    dict(seller="nobody"), dict(links=[link(30)]), dict(sha256=SHA), dict(price_cents=0),
                                    dict(price_cents=PC.MAX_PRICE_CENTS + 1), dict(price_cents=True), dict(price_cents="4900")])
def test_a_paid_entry_goes_only_to_its_own_seller(change):
    s = [seller()]
    assert takes(dict(paid_entry(), price_cents=PC.MAX_PRICE_CENTS), sellers=s) and takes(paid_entry(), sellers=s)
    at = "https://lumenaureum.org/"
    assert takes(dict(paid_entry(), buy=at + "a" * (P.MAX_LINK - len(at))), sellers=s) and not takes(dict(paid_entry(), buy=at + "a" * (P.MAX_LINK - len(at) + 1)), sellers=s)
    assert not takes(dict(paid_entry(), **change), sellers=s) and not takes(paid_entry())

def test_a_price_as_the_store_shows_it():
    assert [PC.price_words(dict(price_cents=c)) for c in (1, 4900, 4950, 120000, 0, None, True)] == \
        ["$0.01", "$49", "$49.50", "$1,200", "", "", ""] and PC.price_words(None) == ""
    assert PC.buy_address(dict(buy="https://x.example/b/"), "a+b/c=") == "https://x.example/b/?key=a%2Bb%2Fc%3D"

@pytest.fixture
def con(monkeypatch):
    K.use_test_key(monkeypatch)
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    yield c
    c.close()

def test_the_highest_serial_seen_never_goes_back(con):
    seven, six = (PC.check(signed(base(serial=n)), con) for n in (7, 6))
    assert PC.save(con, seven) is seven
    assert PC.seen_serial(con) == 7 and PC.check(signed(base(serial=7)), con)["serial"] == 7
    PC.save(con, seven)
    with pytest.raises(PC.Refused, match="older"):
        PC.check(signed(base(serial=6)), con)
    with pytest.raises(PC.Refused, match="older"):
        PC.save(con, six)
    assert PC.kept(con)[0]["serial"] == 7 and PC.seen_serial(con) == 7

def test_a_list_changed_after_signing_is_never_used(con, monkeypatch):
    c = json.loads(signed(base()))
    PC.save(con, c)
    assert PC.entry(con, "alpha")["version"] == "1.0.0" and PC.entry(con, "beta") is None and PC.paid(con, "alpha") is None
    con.execute("UPDATE settings SET value=replace(value, '1.0.0', '6.6.6') WHERE key=?", (PC.LAST,))
    assert PC.kept(con) == (None, "") and PC.entry(con, "alpha") is None and PC.paid(con, "alpha") is None
    for sig in (c["signature_mldsa87"][:-4] + "AAAA", "!" + c["signature_mldsa87"], ""):
        with pytest.raises(PC.Refused, match="signature doesn't match"):
            PC.verify(dict(c, signature_mldsa87=sig))
    assert PC.canonical(dict(b="\u00e9", a=[1], signature_mldsa87="x")) == b'{"a":[1],"b":"\\u00e9"}'
    for key in ("", "not base64", P.PLUGIN_SIGNING_KEY_MLDSA87 + "!"):
        monkeypatch.setattr(P, "PLUGIN_SIGNING_KEY_MLDSA87", key)
        with pytest.raises(PC.Refused, match="no key"):
            PC.verify(c)

def test_out_of_date_starts_the_second_after():
    at = datetime(2027, 12, 1, tzinfo=timezone.utc)
    assert PC.expired(base(), at) is False and PC.expired(base(), at.replace(second=1)) is True
    assert PC.default_expiry("2026-12-01T00:00:00Z") == "2027-12-01T00:00:00Z"

def test_the_next_host_is_asked_until_one_list_checks_out(con, monkeypatch):
    sent = {"a": signed(base(serial=3)), "b": b"{}", "c": None}

    def get(url, most, deadline, what, nothing):
        assert most == PC.MAX_CATALOG == 524288 and 0 < deadline - time.monotonic() <= PC.DEADLINE
        if sent[url] is None:
            raise P.Refused("no answer")
        return url, sent[url]
    monkeypatch.setattr(P, "_get", get)
    assert PC.fetch(con, ["c", "b", "a"])["serial"] == 3
    with pytest.raises(P.Refused, match="isn't Lumen Aureum's plugin list"):
        PC.fetch(con, ["b", "c"])
    with pytest.raises(P.Refused, match="no answer"):
        PC.fetch(con, ["c"])

def test_a_picture_is_the_one_the_list_names_or_nothing(con, monkeypatch, tmp_path):
    import hashlib
    png, folder = b"\x89PNG\r\n\x1a\n" + b"x" * 20, tmp_path / "new" / "pics"
    sha, not_png = hashlib.sha256(png).hexdigest(), hashlib.sha256(b"GIF89a").hexdigest()
    PC.save(con, json.loads(signed(base(plugins=[dict(FREE, icon=dict(path="a.png", sha256=sha), screenshots=[dict(path="b.png", sha256=not_png)])]))))
    assert PC.pictures(PC.kept(con)[0]) == {sha: ("a.png", 262144), not_png: ("b.png", 2097152)}
    asked, sent = [], {"a.png": png, "b.png": b"GIF89a"}

    def get(url, most, deadline, what, nothing):
        asked.append((url, most))
        assert 0 < deadline - time.monotonic() <= PC.PICTURE_DEADLINE
        return url, sent[url.rsplit("/", 1)[1]]
    monkeypatch.setattr(P, "_get", get)
    urls = ["https://x.example/p/catalog-2.json"]
    assert PC.picture(con, not_png, folder, urls) is None and not folder.exists()
    assert PC.picture(con, sha, folder, urls) == (png, "image/png") and asked[-1] == ("https://x.example/p/a.png", PC.MAX_ICON)
    n = len(asked)
    assert PC.picture(con, sha, folder, urls) == (png, "image/png") and len(asked) == n and os.listdir(folder) == [sha + ".png"]
    (folder / (sha + ".png")).write_bytes(b"changed")
    sent["a.png"] = b"\x89PNG\r\n\x1a\nother"
    assert PC.picture(con, sha, folder, urls) is None
    sent["a.png"] = png
    assert PC.picture(con, sha, folder, urls) == (png, "image/png") and (folder / (sha + ".png")).read_bytes() == png
    assert PC.picture(con, "b" * 64, folder, urls) is None and PC.picture(con, None, folder, urls) is None

def test_what_the_kept_list_sells_and_a_serial_that_is_no_number(con):
    PC.save(con, json.loads(signed(base(plugins=[FREE, paid_entry()], sellers=[seller()]))))
    assert PC.paid(con, "beta")["buy"] == paid_entry()["buy"] and PC.paid(con, "alpha") is None and PC.entry(con, "beta") is None
    con.execute("UPDATE settings SET value='x' WHERE key=?", (PC.SERIAL,))
    assert PC.seen_serial(con) == 0

def test_a_signature_field_at_its_longest():
    for n, ok in ((8000, True), (8001, False)):
        raw = json.dumps(dict(base(), signature_mldsa87="A" * n)).encode()
        if ok:
            assert PC.parse(raw)["serial"] == 5
        else:
            with pytest.raises(PC.Refused):
                PC.parse(raw)

