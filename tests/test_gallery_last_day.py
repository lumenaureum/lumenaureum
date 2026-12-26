import json
import re
import subprocess
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from helpers import host_text, host_write
from helpers_tools import need_tool
from journey_env import E, day, make_studio, new_session, one, run, sql
from test_gallery_php_111 import call, host

SCRIPTS = [ROOT / "plugins" / "gallery_assets" / n for n in ("gate.php", "picks.php", "orders.php", "close.php")]
ZONES = ("America/New_York", "America/Los_Angeles", "Europe/Berlin", "Asia/Kolkata", "Pacific/Auckland", "UTC",
         "America/Santiago", "Australia/Lord_Howe")

def end_here(tz, seen, days):

    z = ZoneInfo(tz)
    d = datetime.fromisoformat(seen.replace("Z", "+00:00")).astimezone(z).date() + timedelta(days=days + 1)
    return int(datetime(d.year, d.month, d.day, tzinfo=z).timestamp()) - 1

@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
@pytest.mark.parametrize("host_tz", ["UTC", "Asia/Tokyo", "America/Los_Angeles"])
def test_every_script_ends_the_last_day_where_the_app_does(script, host_tz):
    php = need_tool("php")
    cases = []
    for tz in ZONES:
        for first in ("2026-12-01", "2026-03-01", "2026-10-10", "2026-02-07", "2026-08-08", "2027-02-28"):
            for at in ("00:10", "04:59", "05:01", "12:00", "23:50"):
                for days in (1, 7, 30, 60):
                    cases.append([tz, f"{first}T{at}:00Z", days])
    r = subprocess.run([php, "-d", f"date.timezone={host_tz}", str(ROOT / "tests" / "visit_end.php"), str(script), json.dumps(cases)],
                       capture_output=True, text=True, timeout=60)
    got = json.loads(r.stdout)
    assert [c for c, g in zip(cases, got) if g != end_here(*c)] == []

    assert all(g >= datetime.fromisoformat(c[1].replace("Z", "+00:00")).timestamp() + 86400 * c[2] - 3600 for c, g in zip(cases, got))

    r = subprocess.run([php, str(ROOT / "tests" / "visit_end.php"), str(script), json.dumps(
        [[None, "2026-12-01T12:00:00Z", 30], ["Mars/Olympus", "2026-12-01T12:00:00Z", 30], ["UTC", "garbage", 30]])], capture_output=True, text=True)
    assert json.loads(r.stdout) == [int(datetime(2026, 12, 31, 12, tzinfo=timezone.utc).timestamp())] * 2 + [False]

@pytest.mark.real_clock("the gate is a PHP program in its own process, which reads the real clock")
def test_the_page_is_told_the_last_day_by_the_studios_name_for_it(host):
    base, d, proof, _G, _key = host
    z = ZoneInfo("Pacific/Auckland")
    seen = datetime.now(timezone.utc) - timedelta(days=5)
    last = (seen.astimezone(z).date() + timedelta(days=7)).isoformat()
    host_write(d, "limits.txt", 'days=7\nunopened_until=2099-01-01\nwarn_days=7\nproof=1\ntz="Pacific/Auckland"\n')
    host_write(d, "seen.txt", seen.strftime("%Y-%m-%dT%H:%M:%SZ"))
    r = urllib.request.urlopen(urllib.request.Request(base + "gate.php?f=manifest.bin", headers={"X-Proof": proof}))
    assert r.headers["X-Sunset-Day"] == last
    assert datetime.fromisoformat(r.headers["X-Sunset"].replace("Z", "+00:00")).astimezone(z).strftime("%Y-%m-%d %H:%M:%S") == last + " 23:59:59"

@pytest.fixture
def studio(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    from plugins import gallery as G
    host_dir = tmp_path / "host"
    return A, c, G, host_dir

def gallery(A, **cols):
    sid = new_session(A, "family", shoot_date=day(-20), first_visit=cols.pop("first_visit", day(-3)), delivery_method="usb")
    vals = dict(session_id=sid, key="k" * 43, built_at=day(-4), n_files=1, upload_state="up", uploaded_at=day(-4), limits_days=30, **cols)
    sql(A, f"INSERT OR REPLACE INTO galleries ({', '.join(vals)}) VALUES ({', '.join('?' * len(vals))})", tuple(vals.values()))
    return sid

def mail(A, monkeypatch, sid):
    s = run(A, lambda: A.q("SELECT s.*, h.name AS household FROM sessions s JOIN households h ON h.id=s.household_id WHERE s.id=?", (sid,), one=True))
    with A.app.test_request_context():
        A.db()
        return unquote(A.app.config["gallery_link_mail"](s))

def says(iso):
    d = date.fromisoformat(iso)
    return f"The gallery is open until {d.strftime('%A, %B')} {d.day}."

def test_the_day_is_named_only_once_the_host_keeps_to_it(studio, monkeypatch):
    A, c, G, host_dir = studio
    sid = gallery(A, limits_until=None)
    m = mail(A, monkeypatch, sid)
    assert "The gallery is open for 30 days after you first open it." in m and "open until" not in m

    run(A, lambda: [f(sid) for f in A.hooks.on["gallery_window_changed"]])
    gid = one(A, "SELECT gallery_id FROM sessions WHERE id=?", (sid,))[0]
    lim = dict(ln.split("=", 1) for ln in host_text(host_dir / gid, "limits.txt").splitlines() if "=" in ln)
    assert lim["until"] == day(27) and int(lim["until_ts"]) == G.day_close(day(27))
    assert one(A, "SELECT limits_until FROM galleries WHERE session_id=?", (sid,))[0] == day(27)
    assert says(day(27)) in mail(A, monkeypatch, sid)
    assert run(A, lambda: A.gallery_expires(A.q("SELECT * FROM sessions WHERE id=?", (sid,), one=True))).isoformat() == day(27)

def test_an_extension_the_host_did_not_get_is_not_promised(studio, monkeypatch):
    A, c, G, host_dir = studio
    sid = gallery(A, limits_until=day(27))
    (host_dir / ".vault-root").unlink()
    sql(A, "UPDATE sessions SET extension_used=1 WHERE id=?", (sid,))
    run(A, lambda: [f(sid) for f in A.hooks.on["gallery_window_changed"]])
    assert says(day(27)) in mail(A, monkeypatch, sid)

def test_a_gallery_put_up_by_this_version_names_its_day_at_once(studio, monkeypatch):
    A, c, G, host_dir = studio
    sid = gallery(A, limits_until="")
    assert says(day(27)) in mail(A, monkeypatch, sid)

def test_the_limits_name_the_studios_zone_and_follow_a_change_of_it(studio, monkeypatch):
    A, c, G, host_dir = studio
    gid = "g-" + "A" * 23
    monkeypatch.setenv("TZ", "America/New_York")
    import io
    wrote = []

    class H:
        def put_stream(self, name, f, **k):
            wrote.append((name, f.read().decode()))

        def stat(self, name):
            return None
    monkeypatch.setattr(G, "_limits_had_proof", lambda *a: False)
    G.put_limits(gid, 30, "2027-01-01", host=H(), gen="")
    text = wrote[-1][1]
    assert 'tz="America/New_York"' in text
    monkeypatch.setattr(G, "_read", lambda *a, **k: io.BytesIO(text.encode()).read())
    monkeypatch.setenv("TZ", "Europe/Berlin")
    assert G.retime_limits(gid, H()) and 'tz="Europe/Berlin"' in wrote[-1][1]
    monkeypatch.setenv("TZ", ":/etc/localtime")
    assert G.studio_zone() == ""

from test_gallery_expiry import GID, days_ago, env, go_live, state

def test_the_next_check_gives_a_gallery_from_before_2_its_whole_last_day(env):

    A, c, G, host_ = env
    go_live(A, G, None)
    lim = "\n".join(ln for ln in host_text(host_ / GID, "limits.txt").splitlines() if not ln.startswith("tz=")) + "\n"
    host_write(host_ / GID, "limits.txt", lim)
    host_write(host_ / GID, "seen.txt", days_ago(2) + "T23:30:00Z")
    sql(A, "UPDATE galleries SET limits_until=NULL, uploaded_at=?", (days_ago(3),))
    c.post("/gallery/sync", environ_base=E)
    first, ends = one(A, "SELECT s.first_visit, g.limits_until FROM sessions s JOIN galleries g ON g.session_id=s.id WHERE s.id=1")
    assert ends == (date.fromisoformat(first) + timedelta(days=30)).isoformat()
    got = dict(ln.split("=", 1) for ln in host_text(host_ / GID, "limits.txt").splitlines() if "=" in ln)
    assert (got["until"], int(got["until_ts"])) == (ends, G.day_close(ends)) and got["proof"] == "1"
    before = host_text(host_ / GID, "limits.txt")
    c.post("/gallery/sync", environ_base=E)
    assert host_text(host_ / GID, "limits.txt") == before and state(A)[0] == "up"

def test_an_edited_first_visit_and_an_extension_reach_the_host(env):
    A, c, G, host_ = env
    go_live(A, G, days_ago(5))
    c.post("/gallery/sync", environ_base=E)
    c.post("/session/1/quick", data={"act": "extend"}, environ_base=E)
    want = (date.fromisoformat(days_ago(5)) + timedelta(days=60)).isoformat()
    assert f"until={want}\n" in host_text(host_ / GID, "limits.txt")
    assert one(A, "SELECT limits_until FROM galleries")[0] == want
    c.post("/gallery/sync", environ_base=E)
    assert f"until={want}\n" in host_text(host_ / GID, "limits.txt")

