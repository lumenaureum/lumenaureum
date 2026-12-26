import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gallery_earlier_hosts import (E, _back, _files, _gone, _history, _job, _move_page, _new_folder, _plugin,
                                        _setup_host, _today, site)

STILL = "a copy there still opens until it comes down"

def _moved(site, name):
    sid = site.gallery(name)
    _setup_host(site, _new_folder(site, "host2"))
    site.c.post("/galleries/move", environ_base=E)
    return sid, site.gid(sid)

def _notice(site):
    with site.c.session_transaction() as s_:
        return s_.get("notice") or ""

def _keeps(site, monkeypatch, gid, how):

    P = _plugin(site)
    real = P["open_host"]

    def opened(cfg):
        h = real(cfg)
        if cfg.get("path") == str(site.host):
            drop = h.delete

            def delete(name):
                if not name.startswith(gid + "/"):
                    return drop(name)
                if how == "refuses":
                    raise OSError("Permission denied")
            h.delete = delete
        return h
    monkeypatch.setitem(P, "open_host", opened)
    return lambda: monkeypatch.setitem(P, "open_host", real)

@pytest.mark.parametrize("how", ["refuses", "says yes"])
def test_old_copies_the_host_keeps_are_never_called_removed(site, monkeypatch, how):
    sid, gid = _moved(site, "Old Copy Stays")
    other = site.gallery("Comes Down")
    works = _keeps(site, monkeypatch, gid, how)
    n = len(_files(site.host, gid))
    site.c.post("/galleries/clear-old", environ_base=E)
    said = _job("gallery-clear-old")["message"]
    assert len(_files(site.host, gid)) == n and "Removed" not in said and "1 gallery is still there and still opens" in said
    assert any("1 gallery is still there and still opens" in h for h in _history(site))
    assert not any("Removed 1 galler" in h for h in _history(site))
    assert [r[0] for r in site.q("SELECT gallery_id FROM gallery_leftovers")] == [gid]
    assert len(site.VW.config()["gallery_hosts_prev"]) == 1
    assert "1 old gallery folder still has to come down" in _today(site)
    page = _move_page(site)
    assert "Take the old copies down" in page and gid in page
    works()
    site.q("DELETE FROM settings WHERE key LIKE 'gallery_unreachable:%'")
    site.c.post("/galleries/clear-old", environ_base=E)
    assert "Removed 1 gallery from" in _job("gallery-clear-old")["message"]
    assert _files(site.host, gid) == [] and not site.q("SELECT 1 FROM gallery_leftovers")
    assert not site.VW.config().get("gallery_hosts_prev") and site.gid(other)

def test_a_copy_kept_once_comes_down_at_a_regular_check(site, monkeypatch):
    sid, gid = _moved(site, "Later")
    works = _keeps(site, monkeypatch, gid, "refuses")
    site.c.post("/galleries/clear-old", environ_base=E)
    works()
    site.q("DELETE FROM settings WHERE key LIKE 'gallery_unreachable:%'")
    site.sync()
    assert _files(site.host, gid) == [] and not site.q("SELECT 1 FROM gallery_leftovers")
    assert site.q("SELECT moved_from FROM galleries WHERE session_id=?", (sid,))[0][0] is None

def test_a_copy_whose_orders_could_not_be_collected_keeps_its_host(site, monkeypatch):
    sid, gid = _moved(site, "Not Collected")

    def fails(g, host):
        raise OSError("unreadable order")
    monkeypatch.setitem(_plugin(site), "BEFORE_DELETE", [fails])
    site.c.post("/galleries/clear-old", environ_base=E)
    assert "could not be collected" in _job("gallery-clear-old")["message"]
    assert _files(site.host, gid) and site.VW.config()["gallery_hosts_prev"]
    assert [r[0] for r in site.q("SELECT gallery_id FROM gallery_leftovers")] == [gid]

@pytest.mark.parametrize("moved", [False, True])
def test_replace_link_says_when_the_old_link_still_opens(site, moved):
    sid = site.gallery("Stolen Link")
    old = site.gid(sid)
    _setup_host(site, _new_folder(site, "host2"))
    if moved:
        site.c.post("/galleries/move", environ_base=E)
    _gone(site.host)
    site.c.post(f"/session/{sid}/gallery/replace-link", environ_base=E)
    lines = [h for h in _history(site, sid) if "Replaced the gallery's link" in h]
    assert site.gid(sid) != old and len(lines) == 1
    for text in (_notice(site), lines[0]):
        assert STILL in text and "no longer opens anything" not in text
    _back(site.host)
    assert _files(site.host, old)

def test_replace_link_with_nothing_left_says_so(site):
    sid = site.gallery("Plain")
    site.c.post(f"/session/{sid}/gallery/replace-link", environ_base=E)
    assert _notice(site).startswith("The old link no longer opens anything. The gallery is being built at its new link")

def _page(site, sid):
    hid = site.q("SELECT household_id FROM sessions WHERE id=?", (sid,))[0][0]
    return site.c.get(f"/c/{hid}?s={sid}", environ_base=E).get_data(as_text=True)

def test_take_down_now_says_when_a_copy_still_opens(site):
    sid = site.gallery("Take Down")
    gid = site.gid(sid)
    _setup_host(site, _new_folder(site, "host2"))
    _gone(site.host)
    site.c.post(f"/session/{sid}/gallery/take-down", environ_base=E)
    said = _notice(site)
    assert STILL in said and "is off the web host" not in said
    assert any(STILL in h for h in _history(site, sid))
    page = _page(site, sid)
    assert STILL in page and ", off the web<" not in page
    assert ", off the web" not in site.c.get("/galleries", environ_base=E).get_data(as_text=True)
    _back(site.host)
    assert _files(site.host, gid)
    site.q("DELETE FROM settings WHERE key LIKE 'gallery_unreachable:%'")
    site.sync()
    assert _files(site.host, gid) == [] and STILL not in _page(site, sid) and ", off the web" in _page(site, sid)

@pytest.mark.parametrize("moved", [False, True])
def test_close_now_says_when_a_copy_still_opens(site, moved):
    sid = site.gallery("Close Now")
    gid = site.gid(sid)
    _setup_host(site, _new_folder(site, "host2"))
    if moved:
        site.c.post("/galleries/move", environ_base=E)
    _gone(site.host)
    site.c.post(f"/session/{sid}/gallery/close-now", environ_base=E)
    assert STILL in _notice(site)
    lines = _history(site, sid)
    assert any("still opens" in h for h in lines)
    if not moved:
        assert not any("removed from the web" in h for h in lines)
    assert STILL in _page(site, sid)
    _back(site.host)
    assert _files(site.host, gid)

def test_close_now_with_nothing_left_says_nothing_more(site):
    sid = site.gallery("Closed Fine")
    site.c.post(f"/session/{sid}/gallery/close-now", environ_base=E)
    assert _notice(site) == "" and ", off the web" in _page(site, sid)

MAYBE = "If a copy is there, it still opens until it comes down"

@pytest.mark.parametrize("do", ["take-down", "replace-link", "close-now"])
def test_an_earlier_host_the_gallery_was_never_on_is_not_said_to_have_a_copy(site, do):

    old_host = site.host
    new = _new_folder(site, "host2")
    _setup_host(site, new)
    sid = site.gallery("Never There")
    gid = site.gid(sid)
    assert _files(new, gid) and not _files(old_host, gid)
    _gone(old_host)
    site.c.post(f"/session/{sid}/gallery/{do}", environ_base=E)
    said = [_notice(site)] + _history(site, sid) + [_page(site, sid)]
    assert not any(STILL in t for t in said) and not any("everywhere" in t for t in said) and _files(new, gid) in ([], ["index.html"])
    if do != "close-now":
        assert "could not look on the web host" in said[0] and MAYBE in said[0]

