import contextlib
import json
import os
import re
import sys
import urllib.parse
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hostcheck
import hostfiles
import refit as R
from clockpin import freeze_clock
from latens_arca import linkfiles

GID, KEY = "g-" + "A" * 23, bytes(range(32))
OTHER = "g-" + "B" * 23
BASE = "https://www.example.com/g/"
PROOF = hostfiles.proof_of(KEY)
NOW = datetime(2026, 6, 17, 16, 0, tzinfo=timezone.utc).timestamp()
SCRIPTS = ("sealed.php", "gate.php", "picks.php", "orders.php", ".htaccess")
LIMITS = b"days=30\nunopened_until=2026-12-31\nproof=1\n"

def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def local(at):
    return datetime.fromtimestamp(at).isoformat(timespec="seconds")

class Host:

    kind = "table"

    def __init__(self):
        self.files, self.puts, self.on_put = {}, [], None

    def stat(self, name):
        return len(self.files[name]) if name in self.files else None

    def get_stream(self, name, out):
        out.write(self.files[name])

    def put_stream(self, name, f, content_type=None, cache_control=None):
        self.puts.append((name, content_type, cache_control))
        self.files[name] = f.read()
        if self.on_put:
            self.on_put(name)

    def delete(self, name):
        self.files.pop(name, None)

    def session(self):
        return contextlib.nullcontext()

class Row(dict):
    pass

def page(gate=True, credit=True, cws="", new=True, proof=True):
    return (f"<html data-gate=\"{int(gate)}\" data-cws=\"{cws}\">" + ("new" if new else "old") + (" id=\"la\"" if credit else "")
            + (" async function keyProof" if proof else ""))

@pytest.fixture
def lab(tmp_path, monkeypatch):

    freeze_clock(monkeypatch)
    from plugins import gallery as real
    host = Host()
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "viewer.html").write_text("this release")
    G = NS(ASSETS=assets, HOST_SCRIPTS=SCRIPTS, HOST_SCRIPTS_SET="9.9", MIME=real.MIME, KEPT_ROOT=tmp_path / "kept", OUT_ROOT=tmp_path / "out",
           host_script=lambda n: b"new " + n.encode(), cache_for=real.cache_for, _read=real._read, upload_order=real.upload_order, is_link=real.is_link,
           page_cws=real.page_cws, viewer_page=lambda gid, gate, credit, cws: page(gate, credit, cws), key_bytes=lambda k: k,
           online_download=lambda gid: False, has_host=lambda: True, host_fingerprint=lambda: "h1", gallery_host=lambda: host)
    s = NS(G=G, host=host, probe=dict(kind="ok"), http=[], stale=None, door=True, answers={}, kept={}, rows=[], fired=[], sql=[], doors=[])
    seal = lambda n, b: linkfiles.seal_file(KEY, n, b)

    def put_online(gid):
        d = {n: b"old " + n.encode() for n in SCRIPTS}
        d.update({"index.html": page(new=False).encode(), "limits.txt": LIMITS,
                  hostfiles.name_for(PROOF, "manifest.bin"): seal("manifest.bin", b'{"items": [{"t": "p1.bin"}]}'), "p1.bin": seal("p1.bin", b"photo")})
        host.files.update({f"{gid}/{n}": b for n, b in d.items()})
        s.rows.append(Row(gallery_id=gid, sid=len(s.rows) + 1, key=KEY, ekey=None, draft_at=None, retouch_picks=None, favorites=None, veto=None,
                          stage="delivered", adopted=0))
    s.put_online = put_online
    put_online(GID)

    def http(method, url, headers=None, data=None, timeout=20):
        s.http.append((method, url, headers, data))
        u = urllib.parse.urlsplit(url)
        path, name = u.path[len("/g/"):], u.path.rsplit("/", 1)[1]
        if (method, name) in s.answers:
            got = s.answers[method, name]
            if isinstance(got, Exception):
                raise got
            return got
        if name == "index.html" and s.stale:
            return 200, {}, s.stale
        if name == "gate.php":
            f = urllib.parse.parse_qs(u.query)["f"][0]
            if (headers or {}).get("X-Proof") != PROOF:
                return 403, {}, b""
            path = path.replace("gate.php", hostfiles.name_for(PROOF, f) if f in hostfiles.GATED else f)
        elif method == "POST":
            return 400, {"x-host-scripts": "9.9"}, b""
        elif name.endswith(".bin") and name.startswith(PROOF[:4]):
            return 403, {}, b""
        return (200, {}, host.files[path]) if path in host.files else (404, {}, b"")
    monkeypatch.setattr(hostcheck, "HTTP", http)
    monkeypatch.setattr(hostcheck, "probe", lambda h, base: s.doors.append("probe") or hostcheck.Probe(s.probe))
    monkeypatch.setattr(hostcheck, "door_closed", lambda base, gid, want, wait=2: s.doors.append((base, gid, want, wait)) or s.door)

    def q(sql, args=(), one=False):
        if "FROM settings" in sql:
            k = args[0] if args else re.search(r"key='(\w+)'", sql).group(1)
            got = [{"value": s.kept[k]}] if k in s.kept else []
            return (got[0] if got else None) if one else got
        return [r for r in s.rows if s.kept.get(("page_set", r["sid"])) != args[0]]

    def x(sql, args=()):
        if "INTO settings" in sql:
            s.kept[args[0]] = args[1]
        else:
            s.kept["page_set", args[1]] = args[0]
    s.kept["gallery_base_url"] = BASE + " "
    s.q, s.x = q, x
    s.ctx = NS(q=q, x=x, audit=lambda *a, **k: None, hooks=NS(fire=lambda *a: s.fired.append(a)))
    s.run = lambda state=None, now=NOW: R.Run(G, q, x, None, BASE, {} if state is None else state, now)
    s.at = lambda name, gid=GID: host.files.get(f"{gid}/{name}")
    return s

def refit(s, run=None, i=0, **kw):
    return R.refit_gallery(run or s.run(), s.rows[i], s.host, "h1", BASE, **kw)

def waits(s, run=None, i=0, **kw):
    with pytest.raises(R.Wait) as e:
        refit(s, run, i, **kw)
    return e.value.why

def tell(s):
    return [t["text"] for t in R.today_lines(s.G, s.q, lambda h: f"host {h}")]

def test_the_scripts_go_first_the_page_last_and_the_old_ones_are_kept(lab):
    s, run = lab, lab.run()
    assert refit(s, run) == "done"
    names = [n.split("/", 1)[1] for n, _t, _c in s.host.puts]
    assert names[0] == "sealed.php" and names[-1] == "index.html" and sorted(names) == sorted([*SCRIPTS, "index.html"])
    assert dict((n.split("/", 1)[1], t) for n, t, _c in s.host.puts)[".htaccess"] == "text/plain" and s.host.puts[-1][1:] == ("text/html; charset=utf-8", s.G.cache_for("index.html"))
    assert s.at("index.html") == page().encode() and s.at("gate.php") == b"new gate.php" and s.at("limits.txt") == LIMITS
    prev = s.G.KEPT_ROOT / GID / "prev"
    assert {p.name for p in prev.iterdir()} == {*SCRIPTS, "index.html", "limits.txt", ".for"} and (prev / "gate.php").read_bytes() == b"old gate.php"
    assert s.kept["page_set", 1] == run.fp and run.state["hosts"]["h1"]["canary_ok_fp"] == run.fp and s.doors[-1] == (BASE, GID, "9.9", 2)
    assert run.state["hosts"]["h1"]["php"] == "ok"

def test_a_gallery_already_right_is_checked_and_not_uploaded(lab):
    s = lab
    refit(s)
    s.host.puts.clear()
    s.rows[0]["draft_at"] = local(NOW - 60)
    assert refit(s) == "done" and s.host.puts == []
    s.host.files[f"{GID}/picks.php"] = b"another"
    assert waits(s) == "quiet" and refit(s, force=True) == "done" and s.at("picks.php") == b"new picks.php"

def test_the_page_keeps_what_the_old_one_said(lab):
    s = lab
    s.host.files[f"{GID}/index.html"] = page(gate=False, credit=False, cws="saltsalt", new=False).encode()
    s.host.files[f"{GID}/manifest.bin"] = s.at(hostfiles.name_for(PROOF, "manifest.bin"))
    s.answers["GET", hostfiles.name_for(PROOF, "manifest.bin")] = (200, {}, s.at("manifest.bin"))
    assert refit(s) == "done" and s.at("index.html") == page(gate=False, credit=False, cws="saltsalt").encode()
    assert not [u for m, u, _h, _d in s.http if m == "POST" or "gate.php" in u]

def test_the_fingerprint_changes_with_the_page_a_script_or_the_credit(lab):
    G = lab.G
    seen = {R.fingerprint(G)}
    G.CREDIT_HTML = "mark"
    seen.add(R.fingerprint(G))
    G.host_script = lambda n: b"newer " + n.encode()
    seen.add(R.fingerprint(G))
    (G.ASSETS / "viewer.html").write_text("next release")
    seen.add(R.fingerprint(G))
    assert len(seen) == 4 and all(len(f) == 16 for f in seen)

def test_the_proof_line_comes_with_the_page_that_sends_it(lab):
    s = lab
    bare = LIMITS.replace(b"proof=1\n", b"")
    s.host.files[f"{GID}/limits.txt"] = bare
    refit(s)
    assert s.at("limits.txt") == LIMITS and [n for n, _t, _c in s.host.puts].index(f"{GID}/limits.txt") < [n for n, _t, _c in s.host.puts].index(f"{GID}/index.html")
    s.host.files.update({f"{GID}/limits.txt": bare, f"{GID}/index.html": page(new=False, proof=False).encode()})
    s.host.puts.clear()
    refit(s)
    assert s.at("limits.txt") == LIMITS and s.host.puts[-1][0] == f"{GID}/limits.txt" and s.host.puts[-2][0] == f"{GID}/index.html"

def test_the_gallerys_flags_are_written_once(lab):
    s = lab
    s.G.limits_flags = lambda gid: "codeword=1\nshared=1\n"
    s.host.files[f"{GID}/limits.txt"] = b"codeword=0\n" + LIMITS
    refit(s)
    assert s.at("limits.txt") == LIMITS + b"codeword=1\nshared=1\n"
    n = len(s.host.puts)
    R.flags_up(s.G, s.host, GID)
    s.host.delete(f"{GID}/limits.txt")
    R.flags_up(s.G, s.host, GID)
    assert len(s.host.puts) == n

@pytest.mark.parametrize("ago, waits_", [(5.9, True), (6, False), (7, False)])
def test_a_client_who_is_picking_is_waited_for_six_hours(lab, ago, waits_):
    s, run, r = lab, lab.run(), lab.rows[0]
    r["draft_at"] = local(NOW - ago * 3600)
    assert R.busy(run, r, s.host) is waits_
    r["draft_at"] = "junk"
    s.host.files[f"{GID}/seen.txt"] = iso(NOW - ago * 3600).encode() + b"\n"
    assert R.busy(run, r, s.host) is waits_
    for k in ("retouch_picks", "favorites", "veto"):
        assert R.busy(run, Row(r, **{k: "3"}), s.host) is False
    for stage in ("closed", "lost"):
        assert R.busy(run, Row(r, stage=stage), s.host) is False
    s.G.online_download = lambda gid: True
    assert R.busy(run, r, s.host) is False

def test_a_first_visit_nobody_can_read_and_an_older_record_wait_for_nothing(lab):
    s, r = lab, lab.rows[0]
    assert R.busy(s.run(), r, s.host) is False
    s.host.files[f"{GID}/seen.txt"] = b"junk"
    assert R.busy(s.run(), r, s.host) is False
    s.host.files[f"{GID}/seen.txt"] = iso(NOW - 60).encode()
    assert R.busy(s.run(), Row(gallery_id=GID), s.host) is False

def test_the_wait_is_a_week_at_most_and_do_it_now_ends_it(lab):
    s = lab
    s.rows[0]["draft_at"] = local(NOW - 60)
    state = dict(since=NOW - 7 * 86400 + 1)
    assert waits(s, s.run(state)) == "quiet" and state["galleries"][GID]["quiet"] is True and s.host.puts == []
    assert waits(s, s.run({})) == "quiet"
    assert refit(s, s.run(dict(now=[GID]))) == "done"
    s.host.files[f"{GID}/picks.php"] = b"another"
    state["since"] = NOW - 7 * 86400
    assert refit(s, s.run(state)) == "done" and "quiet" not in state["galleries"][GID]

@pytest.mark.parametrize("probe, why", [(dict(kind="unreachable"), "unreachable"), (dict(kind="unreachable", cert="changed"), "cert-changed"),
                                        (dict(kind="old", version="7.2"), "old-php")])
def test_a_host_that_cannot_run_it_is_left_as_it_is(lab, probe, why):
    s, run = lab, lab.run()
    s.probe = dict(probe, detail="as found")
    before = dict(s.host.files)
    with pytest.raises(R.Wait) as e:
        refit(s, run)
    assert (e.value.why, e.value.words) == (why, "as found") and s.host.files == before
    waits(s, run)
    assert s.doors == ["probe"]

def test_a_host_without_php_gets_the_page_and_no_script(lab):
    s = lab
    s.probe = dict(kind="none")
    did = []
    steps = R.Steps()
    for n in ("static", "record", "after", "after_door"):
        setattr(steps, n, lambda run, r, host, n=n: did.append(n))
    assert refit(s, steps=steps) == "done" and [n for n, _t, _c in s.host.puts] == [f"{GID}/index.html"] and s.at("gate.php") == b"old gate.php"
    assert did == ["static", "record", "after"] and s.kept["page_set", 1]
    assert refit(s) == "done" and len(s.host.puts) == 1
    s.host.files[f"{GID}/index.html"] = page(new=False).encode()
    s.host.on_put = lambda n: s.host.files.update({n: b"cut"})
    assert waits(s) == "readback"

def test_without_php_an_open_old_page_keeps_its_files_until_the_new_one_is_up(lab, monkeypatch):
    s, seen = lab, []
    s.probe = dict(kind="none")
    monkeypatch.setattr(hostfiles, "relayout", lambda host, gid, remove=True: seen.append((remove, s.at("index.html") == page().encode())))
    refit(s)
    assert seen == [(False, False), (True, True)]

def test_a_page_missing_on_the_host_waits_unless_the_built_one_may_go(lab):
    s = lab
    s.host.delete(f"{GID}/index.html")
    assert waits(s) == "missing"
    (s.G.OUT_ROOT / GID).mkdir(parents=True)
    (s.G.OUT_ROOT / GID / "index.html").write_text(page(credit=False, new=False))
    assert refit(s, need_page=False) == "done" and s.at("index.html") == page(credit=False).encode()
    assert not (s.G.KEPT_ROOT / GID / "prev" / "index.html").exists()

def test_scripts_not_running_yet_or_a_page_cut_short_wait_for_the_next_check(lab):
    s = lab
    s.door, s.probe = False, dict(kind="ok", wait=62)
    assert waits(s) == "door" and s.doors[-1][3] == 62 and s.at("index.html") == page(new=False).encode()
    s.door = True
    s.host.on_put = lambda n: n.endswith("index.html") and s.host.files.update({n: b"cut"})
    assert waits(s) == "readback" and ("page_set", 1) not in s.kept

def test_an_old_page_in_a_cache_is_tried_for_six_hours_before_today_says_so(lab):
    s, state = lab, {}
    s.stale = page(new=False).encode()
    assert waits(s, s.run(state)) == "cache" and state["galleries"][GID] == dict(cache_since=NOW)
    assert waits(s, s.run(state, NOW + 6 * 3600 - 1)) == "cache" and "cache_stuck" not in state["galleries"][GID]
    assert waits(s, s.run(state, NOW + 6 * 3600)) == "cache" and state["galleries"][GID]["cache_stuck"] is True
    s.kept[R.STATE_KEY] = json.dumps(state)
    assert tell(s) == ["A cache in front of your host still serves the old gallery page."]
    s.stale = None
    assert refit(s, s.run(state)) == "done" and "cache_since" not in state["galleries"][GID]

BAD = [("GET", "index.html", (500, {}, page().encode()), "the page read over https"), ("GET", "index.html", (200, {}, b"old"), "the page read over https"),
       ("GET", "gate.php", (410, {}, b""), "manifest.bin answered 410"),
       ("GET", "gate.php", (200, {}, b"x"), "did not open"), ("POST", "picks.php", (200, {"x-host-scripts": "9.9"}, b""), "picks.php did not refuse"),
       ("POST", "picks.php", (400, {"x-host-scripts": "9.8"}, b""), "picks.php did not refuse"), ("POST", "picks.php", OSError(), r"should \(0\)"),
       ("POST", "orders.php", (200, {"x-host-scripts": "9.9"}, b""), "orders.php did not refuse"),
       ("POST", "orders.php", (400, {}, b""), "orders.php did not refuse"), ("POST", "orders.php", OSError(), r"orders.php.*\(0\)")]

@pytest.mark.parametrize("method, name, got, words", BAD)
def test_each_thing_a_client_does_is_checked(lab, method, name, got, words):
    s = lab
    refit(s)
    s.answers[method, name] = got
    assert re.search(words, R.canary(s.run(), s.rows[0], s.host, BASE, s.at("index.html")))

def test_the_check_opens_a_photo_too_and_a_gallery_without_any_passes(lab):
    s = lab
    refit(s)
    s.host.files[f"{GID}/p1.bin"] = linkfiles.seal_file(bytes(32), "p1.bin", b"photo")
    assert "did not open" in R.canary(s.run(), s.rows[0], s.host, BASE, s.at("index.html"))
    s.host.files[f"{GID}/{hostfiles.name_for(PROOF, 'manifest.bin')}"] = linkfiles.seal_file(KEY, "manifest.bin", b"{}")
    assert R.canary(s.run(), Row(s.rows[0], key=None, ekey=KEY), s.host, BASE, s.at("index.html")) == ""

@pytest.mark.parametrize("answer, ok", [((200, {}, b"x"), False), ((200, {}, b""), True), ((401, {}, b""), True), ((403, {}, b""), True),
                                        ((500, {}, b""), None)])
def test_a_host_that_hands_gallery_files_to_anyone_is_noted(lab, answer, ok):
    s = lab
    refit(s)
    caps = dict(kind="ok", features=[["expiry", "Expiry", True, ""], ["codeword", "Passphrases", False, "why"], ["other", "Other", True, ""]])
    s.kept["gallery_host_caps"] = json.dumps(dict(now=caps))
    s.answers["GET", hostfiles.name_for(PROOF, "manifest.bin")] = answer
    assert R.canary(s.run(), s.rows[0], s.host, BASE, s.at("index.html")) == ""
    now = json.loads(s.kept["gallery_host_caps"])["now"]
    assert now.get("gate") is ok
    assert now["features"] == (caps["features"] if ok is not False else [["expiry", "Expiry", False, hostcheck.GATE_NOTE], *caps["features"][1:]])
    s.kept["gallery_host_caps"] = json.dumps(dict(now=dict(gate=False)))
    R.gate_seen(s.run(), False)
    assert json.loads(s.kept["gallery_host_caps"]) == dict(now=dict(gate=False))
    del s.kept["gallery_host_caps"]
    R.gate_seen(s.run(), True)
    assert "gallery_host_caps" not in s.kept

def test_a_failed_check_puts_the_gallery_back_and_the_third_stops_the_host(lab):
    s, state = lab, {}
    before = dict(s.host.files)
    s.answers["POST", "picks.php"] = (500, {}, b"")
    for n in (1, 2):
        assert waits(s, s.run(state)) == "canary" and state["hosts"]["h1"]["canary_fails"] == n and "failed_fp" not in state["hosts"]["h1"]
        assert s.host.files == before
    assert waits(s, s.run(state)) == "canary" and state["hosts"]["h1"]["failed_fp"] == s.run().fp and ("page_set", 1) not in s.kept
    s.kept[R.STATE_KEY] = json.dumps(dict(state, fp=s.run().fp))
    (line,) = tell(s)
    assert "failed its check on host h1" in line and "picks.php did not refuse a malformed body" in line
    assert R.today_lines(s.G, s.q, str, retry=lambda h: dict(verb="again " + h))[0]["verb"] == "again h1"
    n = len(s.host.puts)
    del s.answers["POST", "picks.php"]
    assert waits(s, s.run(state)) == "canary" and len(s.host.puts) == n
    assert R.check_again(s.x, s.q, "nobody") is False and R.check_again(s.x, s.q, "h1") is True and tell(s) == []
    state = R.load_state(s.q)
    assert refit(s, s.run(state)) == "done" and "canary_fails" not in state["hosts"]["h1"]

def test_going_back_takes_only_the_line_the_new_page_added(lab):
    s = lab
    d = s.G.KEPT_ROOT / GID / "prev"
    assert R.roll_back(s.run(), GID, s.host) is False
    bare = LIMITS.replace(b"proof=1\n", b"")
    s.host.files[f"{GID}/limits.txt"] = bare
    s.answers["POST", "picks.php"] = (500, {}, b"")
    assert waits(s) == "canary" and s.at("limits.txt") == bare and s.at("index.html") == page(new=False).encode() and s.at("gate.php") == b"old gate.php"
    names = [n.split("/", 1)[1] for n, _t, _c in s.host.puts if s.host.files.get(n)]
    assert names[-1] == "limits.txt" and names[-2] == "index.html" and (d / "limits.txt").read_bytes() == bare
    n = len(s.host.puts)
    assert R.roll_back(s.run(), GID, s.host) is True and f"{GID}/limits.txt" not in [p[0] for p in s.host.puts[n:]]
    (d / "limits.txt").write_bytes(LIMITS)
    s.host.files[f"{GID}/limits.txt"] = LIMITS
    R.roll_back(s.run(), GID, s.host)
    assert s.at("limits.txt") == LIMITS

def test_the_way_back_is_the_page_from_before_the_first_try(lab):
    s, run = lab, lab.run()
    R.keep_prev(run, GID, s.host, b"first", {"gate.php": b"1", "picks.php": None}, None)
    R.keep_prev(run, GID, s.host, b"second", {}, b"x")
    d = s.G.KEPT_ROOT / GID / "prev"
    assert (d / "index.html").read_bytes() == b"first" and {p.name for p in d.iterdir()} == {"index.html", "gate.php", ".for"}
    run.fp = "next"
    R.keep_prev(run, GID, s.host, None, {}, b"x")
    assert {p.name for p in d.iterdir()} == {"limits.txt", ".for"}

DAY = 86400

def closed(s, limits, now=NOW, **files):
    s.host.files.update({f"{GID}/limits.txt": limits.encode()} | {f"{GID}/{k}.txt": v.encode() for k, v in files.items()})
    got = R.gate_closed(s.G, s.host, GID, now)
    for k in files:
        s.host.delete(f"{GID}/{k}.txt")
    return got

def test_when_a_gallery_is_closed_to_the_second(lab):
    s = lab
    base = "days=30\nunopened_until=2026-06-17\n"
    end = datetime(2026, 6, 17, 23, 59, 59, tzinfo=timezone.utc).timestamp()
    assert closed(s, base, end) is False and closed(s, base, end + 1) is True
    assert closed(s, base + f"unopened_ts={int(NOW)}\n", NOW) is False and closed(s, base + f"unopened_ts={int(NOW)}\n", NOW + 1) is True
    seen = iso(NOW - 30 * DAY)
    assert closed(s, base, NOW, seen=seen) is False and closed(s, base, NOW + 1, seen=seen) is True
    assert closed(s, base, NOW + 1, seen=seen[:-1]) is True and closed(s, base, NOW, seen=seen[:-1]) is False
    assert closed(s, base, seen="junk") is True and closed(s, base, NOW, seen=" \n") is False
    assert closed(s, base.replace("30", "x"), NOW, seen=iso(NOW)) is False and closed(s, base.replace("30", "x"), NOW + 1, seen=iso(NOW)) is True
    fixed = base + f"until_ts={int(NOW)}\n"
    assert closed(s, fixed, NOW, seen=iso(NOW - 99 * DAY)) is False and closed(s, fixed, NOW + 1) is True
    assert closed(s, base + "until=2026-06-17\n", end) is False and closed(s, base + "until=2026-06-16\n") is True and closed(s, base + "until=junk\n") is True
    assert closed(s, base, done=str(int(NOW) - 1)) is True and closed(s, base, done=str(int(NOW))) is False
    assert closed(s, base, end + 1, done=str(int(end) + 99)) is True and closed(s, base, done="junk") is False
    for bad in ("days=30\n", "unopened_until=2026-12-31\n", ""):
        assert closed(s, bad) is True
    s.host.delete(f"{GID}/limits.txt")
    assert R.gate_closed(s.G, s.host, GID, NOW) is True

def test_the_limits_are_read_as_the_host_reads_them():
    assert R._ini(b'; a=1\n#b=1\n[c=1]\n\nword\n d = "x y" \ne="\nf=a=b\ng=""\nh="z\n') == dict(d="x y", e='"', f="a=b", g="", h='"z')

def test_a_closed_gallery_is_updated_and_the_next_one_checked(lab):
    s, run = lab, lab.run()
    s.host.files[f"{GID}/limits.txt"] = b"days=30\nunopened_until=2026-01-01\nproof=1\n"
    s.answers["POST", "picks.php"] = (500, {}, b"")
    assert refit(s, run) == "done" and "canary_ok_fp" not in run.state["hosts"]["h1"]
    s.put_online(OTHER)
    assert waits(s, run, 1) == "canary"

def test_every_gallery_once_and_the_plugins_are_told(lab):
    s = lab
    s.put_online(OTHER)
    s.put_online("lost")
    s.put_online("adopted-one")
    s.rows[3]["adopted"] = 1
    assert R.run_all(s.ctx, s.G, only_sid=2) == 1 and s.fired == [("host_refit", "h1")] and s.at("gate.php") == b"old gate.php"
    n = len([1 for m, _u, _h, _d in s.http if m == "POST"])
    assert R.run_all(s.ctx, s.G) == 2 and s.at("gate.php", "lost") == b"old gate.php" and s.at("gate.php", "adopted-one") == b"new gate.php"
    assert len([1 for m, _u, _h, _d in s.http if m == "POST"]) == n == 2
    s.G.has_host = lambda: False
    assert R.run_all(s.ctx, s.G) == 0 and len(s.fired) == 2

def test_do_it_now_waits_for_nobody_and_no_address_is_no_error(lab):
    s = lab
    s.rows[0]["draft_at"] = local(datetime.now().timestamp())
    assert R.run_all(s.ctx, s.G, only_sid=1) == 0 and R.run_all(s.ctx, s.G, only_sid=1, force=True) == 1
    del s.kept["gallery_base_url"]
    assert R.run_all(s.ctx, s.G) == 0

def test_a_gallery_that_waits_holds_back_only_the_word_to_the_plugins(lab):
    s = lab
    s.put_online(OTHER)
    s.rows[0]["draft_at"] = local(datetime.now().timestamp())
    assert R.run_all(s.ctx, s.G) == 1 and s.fired == [] and s.at("gate.php", OTHER) == b"new gate.php"
    st = R.load_state(s.q)
    assert st["galleries"][GID] == dict(quiet=True, why="quiet") and "1 gallery waits to be updated while" in tell(s)[0]
    s.kept[R.STATE_KEY] = json.dumps(dict(st, now=[GID, "another"]))
    assert R.run_all(s.ctx, s.G) == 1 and s.fired == [("host_refit", "h1")] and tell(s) == []
    assert R.load_state(s.q)["now"] == ["another"]
    s.kept[R.STATE_KEY] = json.dumps(dict(galleries={"a": dict(quiet=True), "b": dict(quiet=True), "c": {}}))
    assert "2 galleries wait to be updated" in tell(s)[0]

@pytest.mark.parametrize("probe, door, stops", [(dict(kind="unreachable"), True, True), (dict(kind="old"), True, True), (dict(kind="ok"), False, True),
                                                (dict(kind="unreachable", cert="untrusted"), True, True)])
def test_a_host_that_waits_is_not_asked_for_every_gallery(lab, probe, door, stops):
    s = lab
    s.put_online(OTHER)
    s.probe, s.door = probe, door
    assert R.run_all(s.ctx, s.G) == 0 and s.fired == [] and list(R.load_state(s.q)["galleries"]) == [GID]

def test_a_new_release_starts_over_but_keeps_what_is_known_of_the_host(lab):
    s = lab
    s.kept[R.STATE_KEY] = json.dumps(dict(fp="old", since=5, now=[GID], galleries={GID: dict(quiet=True)},
                                          hosts=dict(h1=dict(php="ok", version="8.1", failed_fp="old", canary_fails=3), h2=dict(canary_ok_fp="old"))))
    s.rows.clear()
    assert R.run_all(s.ctx, s.G) == 0
    st = R.load_state(s.q)
    assert st["fp"] == R.fingerprint(s.G) and st["hosts"] == dict(h1=dict(php="ok", version="8.1"), h2={}) and st["galleries"] == {}
    assert st["now"] == [GID] and abs(st["since"] - datetime.now().timestamp()) < 60
    since = st["since"]
    R.run_all(s.ctx, s.G)
    assert R.load_state(s.q)["since"] == since
    for junk in ("{", "[]", ""):
        s.kept[R.STATE_KEY] = junk
        assert R.load_state(s.q) == {}


