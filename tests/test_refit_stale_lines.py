import json
from types import SimpleNamespace

import pytest

class Studio:

    def __init__(self, refit, state, rows=()):
        self.v = {}
        self.rows = list(rows)
        refit.save_state(self.x, state)

    def q(self, sql, args=(), one=False):
        if "FROM galleries" in sql:
            return self.rows
        key = args[0] if args else "gallery_base_url"
        got = [{"value": self.v[key]}] if key in self.v else []
        return (got[0] if got else None) if one else got

    def x(self, sql, args=()):
        self.v[args[0]] = args[1]

@pytest.fixture
def refit(monkeypatch):
    import refit as R
    monkeypatch.setattr(R, "fingerprint", lambda G: "fp-new")
    return R

def lines(R, s):
    return [x["text"] for x in R.today_lines(None, s.q, str)]

def test_a_cache_that_let_go_is_no_longer_reported(refit, monkeypatch):
    page = [b"old"]
    monkeypatch.setattr(refit.hostcheck, "fetch", lambda url: (200, page[0]))
    gs = {}
    for hours in (0, refit.CACHE_GIVE_UP_HOURS):
        with pytest.raises(refit.Wait):
            refit._https_page(SimpleNamespace(now=1e9 + hours * 3600), "g1", "https://x.test/", b"new", gs)
    assert gs["cache_stuck"]
    page[0] = b"new"
    refit._https_page(SimpleNamespace(now=1e9 + 7 * 3600), "g1", "https://x.test/", b"new", gs)
    assert gs == {}

def ctx(s):
    return SimpleNamespace(q=s.q, x=s.x, audit=lambda *a, **k: None, hooks=SimpleNamespace(fire=lambda *a: None))

G = SimpleNamespace(has_host=lambda: True, host_fingerprint=lambda: "h1", is_link=lambda g: True)
HELD = dict(fp="fp-new", since=1e9, hosts={}, now=[], galleries={"gone": {"quiet": True, "cache_stuck": True, "why": "quiet"}})

def test_a_gallery_taken_off_the_web_while_it_waited_is_no_longer_reported(refit):
    s = Studio(refit, json.loads(json.dumps(HELD)))
    assert len(lines(refit, s)) == 2
    refit.run_all(ctx(s), G)
    assert lines(refit, s) == []

def test_updating_one_gallery_says_nothing_of_the_others(refit):
    s = Studio(refit, json.loads(json.dumps(HELD)))
    refit.run_all(ctx(s), G, only_sid=7)
    assert len(lines(refit, s)) == 2

