import os
import sys
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_download_gallery import E, build, env, join, row, session
from helpers import host_write
from clockpin import freeze_clock

TODAY = date(2026, 12, 1)

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):

    return freeze_clock(monkeypatch)

def test_the_day_from_the_host_is_believed_only_when_it_can_be_right(env):
    G = env[2]
    ck = G.checked_seen_day
    assert ck("2026-11-30T12:00:00Z", "2026-11-20", TODAY)[1:] == ("2026-11-30", True)
    visit, delivered, ok = ck("2020-01-01T00:00:00Z", "2026-11-20", TODAY)
    assert (visit, delivered, ok) == ("2026-11-20", "2026-12-01", False)
    visit, delivered, ok = ck("2026-11-21T12:00:00Z", "2026-11-20", TODAY)
    assert (visit, delivered, ok) == ("2026-11-21", "2026-12-01", False)
    assert ck("2031-01-01T00:00:00Z", "2026-11-20", TODAY) == ("2026-12-01", "2026-12-01", False)
    assert ck("not a date", None, TODAY) == ("2026-12-01", "2026-12-01", False)

def test_a_done_time_before_the_put_back_or_in_the_future_is_ignored(env, calm_day):
    G = env[2]
    now = calm_day.timestamp()

    assert G.checked_done_at(int(now) - 60, date.today().isoformat(), now) == int(now) - 60
    assert G.checked_done_at(int(now) + 86400, None, now) is None
    assert G.checked_done_at(86400 * 365, date.today().isoformat(), now) is None
    assert G.checked_done_at(None) is None

def test_a_planted_stamp_from_2020_records_no_early_delivery(env):
    A, c, G, tmp, src, host = env
    sid = session(A, "realestate")
    build(c, sid, src)
    c.post(f"/session/{sid}/gallery/upload", environ_base=E)
    join("gal-up", sid)
    gid, = row(A, "SELECT gallery_id FROM sessions WHERE id=?", (sid,))
    host_write(host / gid, "seen.txt", "2020-01-01T00:00:00Z")
    c.post("/gallery/sync", environ_base=E)
    sd, = row(A, "SELECT sd_shipped FROM sessions WHERE id=?", (sid,))
    assert sd == date.today().isoformat()
    assert row(A, "SELECT 1 FROM audit WHERE session_id=? AND action LIKE '%not believed as a delivery%'", (sid,))

def test_a_readable_zip_left_by_a_crash_is_removed_at_unlock(env):
    A, c, G, tmp, src, host = env
    G.OUT_ROOT.mkdir(parents=True, exist_ok=True)
    z = G.OUT_ROOT / ".oldid123456.zip"
    z.write_bytes(b"PK plain photos")
    b = G.OUT_ROOT / ".oldid123456.building"
    b.mkdir()
    (b / "x.bin").write_bytes(b"x")
    keep = G.OUT_ROOT / "oldid123456"
    keep.mkdir(exist_ok=True)
    assert any(getattr(f, "__name__", "") == "sweep_plain_leftovers" for f in A.UNLOCK_HOOKS)
    assert G.sweep_plain_leftovers() == 2
    assert not z.exists() and not b.exists() and keep.is_dir()

