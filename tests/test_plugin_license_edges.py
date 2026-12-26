import base64
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_plugin_license import LKEY, LRAW, use_license_key

NAME = "edge_tool"
KID = "0123456789abcdef"

@pytest.fixture
def L(monkeypatch):
    import plugin_install as P
    L = use_license_key(monkeypatch)
    monkeypatch.setattr(P, "studio_keys", lambda con: {bytes.fromhex(KID): None})
    return L

@pytest.fixture
def con():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("CREATE TABLE plugin_uses (plugin TEXT NOT NULL, key TEXT NOT NULL, at TEXT NOT NULL, "
              "UNIQUE (plugin, key))")
    yield c
    c.close()

def lic(L, **kw):
    return L.sign(LKEY, NAME, KID, order="WUW-EDGE01", **kw)

def test_a_signature_field_of_8000_characters_is_the_longest(L):
    r = lic(L)
    assert L.parse(dict(r, signature_mldsa87="A" * 8000)) is not None
    assert L.parse(dict(r, signature_mldsa87="A" * 8001)) is None
    assert L.parse(dict(r, signature_mldsa87="A" * 7999)) is not None

def test_a_trial_of_1000_uses_is_the_biggest(L):
    assert L.verify(lic(L, kind="trial", limit="1000"))["limit"] == "1000"
    assert L.verify(lic(L, kind="trial", limit="999"))
    with pytest.raises(ValueError):
        lic(L, kind="trial", limit="1001")

def test_a_signature_that_is_not_strict_base64_does_not_check_out(L):
    r = lic(L)
    assert L.verify(r) == r
    s = r["signature_mldsa87"]
    for bad in (s[:100] + "!" + s[100:], s[:100] + "\n" + s[100:], s[:100] + " " + s[100:], s + "*"):
        assert L.verify(dict(r, signature_mldsa87=bad)) is None

def test_a_license_key_that_is_not_strict_base64_checks_nothing(L, monkeypatch):
    r = lic(L)
    b64 = base64.b64encode(LRAW).decode()
    for bad in (b64[:50] + "!" + b64[50:], b64[:50] + "\n" + b64[50:], "#" + b64):
        monkeypatch.setattr(L, "LICENSE_KEYS_MLDSA87", {L.issuer_id(LRAW): bad})
        assert L.verify(r) is None
    monkeypatch.setattr(L, "LICENSE_KEYS_MLDSA87", {L.issuer_id(LRAW): b64})
    assert L.verify(r) == r

def test_why_not_is_empty_for_a_license_that_can_be_used(L):
    r = lic(L)
    assert L.why_not(r, NAME, {KID}) == ""
    assert L.why_not(r, NAME, {"f" * 16}) == L.ELSEWHERE
    assert L.why_not(r, "other_tool", {KID}) == L.BAD

def test_a_studio_with_no_key_has_no_key_ids(L, monkeypatch, con):
    import plugin_install as P

    def none(c):
        raise RuntimeError("no studio key")
    monkeypatch.setattr(P, "studio_keys", none)
    assert L.kids_of(con) == set()
    assert L.keep(con, NAME, lic(L)) is False
    assert L.best(con, NAME) is None

def test_keep_says_exactly_whether_the_record_is_new(L, con):
    r = lic(L)
    assert L.keep(con, NAME, r) is True
    assert L.keep(con, NAME, r) is False
    assert L.keep(con, NAME, dict(r, order="WUW-OTHER")) is False
    assert L.keep(con, NAME, L.sign(LKEY, NAME, "f" * 16, order="WUW-EDGE02")) is False
    assert [x["id"] for x in L.kept(con, NAME)] == [r["id"]]

def test_state_of_a_plugin_that_needs_a_license_and_has_none(L, con):
    assert L.state(con, NAME, True) == dict(kind="none", limit=None, used=0, left=0, order="")
    assert L.may_start(L.state(con, NAME, True)) is False
    L.keep(con, NAME, lic(L, kind="trial", limit="2"))
    assert L.state(con, NAME, True) == dict(kind="trial", limit=2, used=0, left=2, order="WUW-EDGE01")

def test_the_license_that_counts_is_the_best_one_kept(L, con):
    five, nine = lic(L, kind="trial", limit="5", issued="2026-03-01"), lic(L, kind="trial", limit="9", issued="2026-01-01")
    old, new = lic(L, issued="2026-01-01", rid="f" * 32), lic(L, kind="reissue", replaces="f" * 32, issued="2026-02-01", rid="0" * 32)
    for r, best in ((nine, nine), (five, nine), (old, old), (new, new)):
        assert L.keep(con, NAME, r) is True and L.best(con, NAME) == best
    assert len(L.kept(con, NAME)) == 4 and L.keep(con, NAME, nine) is False
    assert L.state(con, NAME, True) == dict(kind="paid", limit=None, used=0, left=None, order="WUW-EDGE01")
    assert L.may_start(L.state(con, NAME, True)) is True

def test_a_trial_allows_its_uses_and_no_more(L, con):
    L.keep(con, NAME, lic(L, kind="trial", limit="2"))
    for used, left in ((0, 2), (1, 1), (2, 0), (3, 0)):
        st = L.state(con, NAME, True)
        assert st == dict(kind="trial", limit=2, used=used, left=left, order="WUW-EDGE01") and L.may_start(st) is (left > 0)
        L.count(con, NAME, f"use {used}")
        L.count(con, NAME, f"use {used}")
    st = L.state(con, NAME, False)
    assert st == dict(kind="not needed", limit=None, used=0, left=None, order="") and L.may_start(st) is True

def test_a_record_with_a_field_too_many_or_of_the_wrong_kind_is_none(L):
    r = lic(L)
    for bad in (None, [], dict(r, more="x"), {k: v for k, v in r.items() if k != "order"}, dict(r, limit=5), dict(r, replaces="f" * 32), dict(r, limit="5")):
        assert L.parse(bad) is None
    again = lic(L, kind="reissue", replaces="f" * 32)
    assert L.verify(again) == again and L.parse(dict(again, replaces="-")) is None and L.parse(dict(again, replaces="F" * 32)) is None
    assert lic(L, issued=None)["issued"][:2] == "20"

