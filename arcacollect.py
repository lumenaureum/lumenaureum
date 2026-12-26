import base64
import io
import json
import re
import secrets
import time
from collections import namedtuple
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "plugins" / "arca_assets"
SET_OK = re.compile(r"c-[A-Za-z0-9_-]{22}")
EXIT = b"<?php exit; ?>\n"
STATE_MAX = 65536
HOLD_DONE = 3600
HOLD_CLAIMED = 86400
MAX_PARTS = 99

TOKEN_HASH = re.compile(r"[0-9a-f]{96}")

TO_ROW = {"waiting": "waiting", "claimed": "claimed", "done": "collected", "unfinished": "unfinished", "expired": "expired"}
FINAL = ("collected", "unfinished", "expired", "replaced")

HISTORY = {"collected": "Sealed file collected", "unfinished": "Sealed file: collect started, not finished",
           "expired": "Sealed file not collected"}

Uploaded = namedtuple("Uploaded", "set_id link host_paths")
PartStatus = namedtuple("PartStatus", "state claimed_at done_at ended_at")

class NoCollectHere(RuntimeError):
    pass

def new_set_id():

    return "c-" + base64.urlsafe_b64encode(secrets.token_bytes(16)).decode().rstrip("=")

def state_text(parts, until_ts, studio="", contact=""):

    parts = int(parts)
    if not 1 <= parts <= MAX_PARTS:
        raise ValueError("a set has 1 to 99 parts")
    lines = ["v=1", f"parts={parts}", f"until={int(until_ts)}"]
    name = " ".join(str(studio or "").split())[:200]
    if name:
        lines.append("studio=" + base64.urlsafe_b64encode(name.encode()).decode().rstrip("="))
    c = str(contact or "").strip()
    if c and len(c) <= 254 and re.fullmatch(r"[^@\s\"'<>\\]+@[^@\s\"'<>\\]+\.[^@\s\"'<>\\]+", c):
        lines.append("contact=" + c)
    lines += [f"p{n}=waiting" for n in range(1, parts + 1)]
    return EXIT + ("\n".join(lines) + "\n").encode()

def link_of(base_url, set_id):

    return (base_url if base_url.endswith("/") else base_url + "/") + set_id + "/"

def _host(host):
    if host is not None:
        return host
    from plugins import gallery as G
    if G.static_host():
        raise NoCollectHere("Sealed files can't go on cloud storage (S3): connect a web host in Settings, Online galleries.")
    return G.gallery_host()

def upload_set(part_files, until_ts, base_url, studio="", contact="", host=None, progress=lambda done, total: None,
               set_id=None):

    files = [Path(p) for p in part_files]
    if not files or len(files) > MAX_PARTS:
        raise ValueError("a set has 1 to 99 parts")
    for p in files:
        if not p.is_file():
            raise FileNotFoundError(str(p))
    host = _host(host)
    sid = set_id or new_set_id()
    if not SET_OK.fullmatch(sid):
        raise ValueError("not a set folder")
    paths = [f"{sid}/arca-{n}.bin" for n in range(1, len(files) + 1)]
    with host.session() if hasattr(host, "session") else _nothing():
        import hostfiles
        hostfiles.guard_base(host)
        total = len(files) + 3
        progress(0, total)
        host.put_stream(f"{sid}/.htaccess", io.BytesIO((ASSETS / "htaccess").read_bytes()), content_type="text/plain",
                        cache_control="no-store")
        for i, (p, name) in enumerate(zip(files, paths)):
            with open(p, "rb") as f:
                host.put_stream(name, f, content_type="application/octet-stream", cache_control="no-store")
            progress(i + 1, total)
        host.put_stream(f"{sid}/state.php", io.BytesIO(state_text(len(files), until_ts, studio, contact)),
                        content_type="application/x-httpd-php", cache_control="no-store")
        host.put_stream(f"{sid}/collect.php", io.BytesIO((ASSETS / "collect.php").read_bytes()),
                        content_type="application/x-httpd-php", cache_control="no-store")
        progress(total, total)
    return Uploaded(sid, link_of(base_url, sid), paths)

class _nothing:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

def parse_state(raw):

    if not raw or not raw.startswith(EXIT):
        return None
    st = {}
    for line in raw[len(EXIT):].decode("utf-8", "replace").split("\n"):
        k, eq, v = line.partition("=")
        if eq and re.fullmatch(r"v|parts|until|studio|contact|[pr]\d{1,2}", k):
            st[k] = v.rstrip("\r")
    if not (st.get("parts", "").isdigit() and st.get("until", "").isdigit()):
        return None
    n = int(st["parts"])
    if not 1 <= n <= MAX_PARTS:
        return None
    return n, int(st["until"]), {i: st.get(f"p{i}", "waiting") for i in range(1, n + 1)}

def part_status(value, until, now=None):

    now = time.time() if now is None else now
    f = (value or "").split(":")
    num = lambda s_: int(s_) if s_.isdigit() else None
    tok = lambda s_, gone=False: bool(TOKEN_HASH.fullmatch(s_)) or (gone and s_ == "-")
    if f[0] == "claimed" and len(f) == 3 and tok(f[1]) and num(f[2]) is not None:
        c = num(f[2])
        if now > c + HOLD_CLAIMED:
            return PartStatus("unfinished", c, None, c + HOLD_CLAIMED)
        return PartStatus("claimed", c, None, None)
    if f[0] == "done" and len(f) == 4 and tok(f[1], True) and num(f[2]) is not None and num(f[3]) is not None:
        return PartStatus("done", num(f[2]), num(f[3]), None)
    if f[0] == "unfinished" and len(f) == 3 and num(f[1]) is not None:
        return PartStatus("unfinished", num(f[1]), None, num(f[2]))
    if f[0] == "expired" and len(f) == 2:
        return PartStatus("expired", None, None, num(f[1]))
    if now > until:
        return PartStatus("expired", None, None, until)
    return PartStatus("waiting", None, None, None)

def read_status(set_id, host=None, base_url=None, now=None):

    import hostfiles
    if not SET_OK.fullmatch(set_id or ""):
        raise ValueError("not a set folder")
    host = _host(host)
    if base_url:
        poke(base_url, set_id)
    raw = hostfiles.read_capped(host, f"{set_id}/state.php", STATE_MAX)
    got = parse_state(raw)
    if got is None:
        return None
    _n, until, vals = got
    return {i: part_status(v, until, now) for i, v in vals.items()}

def poke(base_url, set_id):

    import hostcheck
    try:
        st, _h, _b = hostcheck.HTTP("GET", link_of(base_url, set_id) + "collect.php?s=1")
        return st == 204
    except Exception:
        return False

CLAIMED = re.compile(r"claimed-([0-9]{1,2})-([0-9a-f]{16})\.bin")

TAIL = ("state.php", "lock.php", "collect.php", ".htaccess")

def _rank(name):
    base = name.rsplit("/", 1)[-1]
    return (TAIL.index(base) + 1) if base in TAIL else 0

def set_names(set_id, parts=None, extra=()):

    n = int(parts) if parts and 1 <= int(parts) <= MAX_PARTS else MAX_PARTS
    names = {f"{set_id}/arca-{i}.bin" for i in range(1, n + 1)} | {f"{set_id}/{t}" for t in TAIL}
    names |= {x for x in extra if isinstance(x, str) and x.startswith(set_id + "/") and "/" not in x[len(set_id) + 1:]}
    return sorted(names, key=lambda x: (_rank(x), x))

def remove_set(set_id, host=None, parts=None, known=(), learned=None):

    import hostfiles
    if not SET_OK.fullmatch(set_id or ""):
        raise ValueError("not a set folder")
    host = _host(host)
    seen = set(known or ())
    try:
        with host.session() if hasattr(host, "session") else _nothing():
            try:
                seen |= {n for n in host.list(set_id + "/") if n.startswith(set_id + "/")}
            except Exception:
                pass
            try:
                got = parse_state(hostfiles.read_capped(host, f"{set_id}/state.php", STATE_MAX))
            except Exception:
                got = None
            if got:
                for i, v in got[2].items():
                    f = (v or "").split(":")
                    if f[0] in ("claimed", "done") and len(f) > 1 and TOKEN_HASH.fullmatch(f[1]):
                        seen.add(f"{set_id}/claimed-{i}-{f[1][:16]}.bin")
            if learned is not None:
                learned |= seen
            names = set_names(set_id, parts, seen)
            guard = f"{set_id}/.htaccess"

            def gone(which):
                if [n for n in host.list(set_id + "/") if n.startswith(set_id + "/") and n != guard]:
                    return False
                return all(host.stat(n) is None for n in which)
            for n in names:
                if n != guard:
                    try:
                        host.delete(n)
                    except Exception:
                        pass

            if not gone([n for n in names if n != guard]):
                return False
            host.delete(guard)
            try:
                host.remove_dir(set_id + "/")
            except Exception:
                pass
            return gone(names)
    except Exception:
        return False

HELD = "arca_removal:"
STUCK_TRIES = 3

def _held_row(con, folder):
    r = con.execute("SELECT value FROM settings WHERE key=?", (HELD + folder,)).fetchone()
    try:
        v = json.loads(r[0]) if r and r[0] else None
    except ValueError:
        v = None
    return v if isinstance(v, dict) else None

def hold(con, folder, sid=None, parts=None, history="", making=None, now=None, host_fp=None, host_name=None):

    if not SET_OK.fullmatch(folder or ""):
        raise ValueError("not a set folder")
    v = _held_row(con, folder) or dict(n=0, names=[], since=int(time.time() if now is None else now))
    v.update(sid=v.get("sid") if sid is None else int(sid),
             making=bool(v.get("making")) if making is None else bool(making))
    if parts:
        v["parts"] = int(parts)
    if history:
        v["history"] = history
    if host_fp and not v.get("fp"):
        v["fp"] = str(host_fp)
    if host_name and not v.get("host"):
        v["host"] = str(host_name)[:200]
    con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (HELD + folder, json.dumps(v)))

def release(con, folder):

    con.execute("DELETE FROM settings WHERE key=?", (HELD + folder,))

def held(con, sid=None):

    try:
        rows = con.execute("SELECT key, value FROM settings WHERE key LIKE ?", (HELD + "%",)).fetchall()
    except Exception:
        return {}
    out = {}
    for k, v in rows:
        folder = k[len(HELD):]
        try:
            d = json.loads(v or "")
        except ValueError:
            continue
        if SET_OK.fullmatch(folder) and isinstance(d, dict) and (sid is None or d.get("sid") == sid):
            out[folder] = d
    return out

def elsewhere_of(v, host_fp):

    return bool(v and v.get("fp") and host_fp and v["fp"] != host_fp)

def take_off(con, folder, host, now=None, host_fp=None):

    v = _held_row(con, folder) or {}
    if elsewhere_of(v, host_fp):
        return False, dict(v, elsewhere=True)
    learned = set()
    ok = remove_set(folder, host, parts=v.get("parts"), known=v.get("names") or (), learned=learned)
    if ok:
        gone = con.execute("DELETE FROM settings WHERE key=?", (HELD + folder,)).rowcount
        mark_gone(con, folder, now)
        con.commit()
        return bool(gone), v
    if v:
        v.update(n=int(v.get("n") or 0) + 1, last=int(time.time() if now is None else now),
                 names=sorted(set(v.get("names") or ()) | learned)[:400])
        con.execute("UPDATE settings SET value=? WHERE key=?", (json.dumps(v), HELD + folder))
        con.commit()
    return False, v

def mark_gone(con, folder, now=None):

    try:
        con.execute("UPDATE arca_files SET host_gone=? WHERE host_gone IS NULL AND substr(host_path, 1, ?)=?",
                    (_iso(int(time.time() if now is None else now)), len(folder) + 1, folder + "/"))
    except Exception:
        pass

def retry_held(con, audit, host, busy=lambda sid: False, now=None, host_fp=None):

    n = 0
    for folder, v in held(con).items():
        if v.get("making") and busy(v.get("sid")):
            continue
        if elsewhere_of(v, host_fp):
            continue
        ok, v = take_off(con, folder, host, now, host_fp)
        if ok:
            n += 1
            if v.get("history"):
                audit(v["history"], sid=v.get("sid"))
    return n

def elsewhere(con, host_fp):

    return {f: v for f, v in held(con).items() if not v.get("making") and elsewhere_of(v, host_fp)}

def confirm_removed(con, folder, host_fp):

    v = _held_row(con, folder)
    if not v or v.get("making") or not elsewhere_of(v, host_fp):
        return None
    con.execute("DELETE FROM settings WHERE key=?", (HELD + folder,))
    mark_gone(con, folder)
    return v

def stamp_unknown(con, host_fp, host_name=""):

    if not host_fp:
        return
    try:
        con.execute("UPDATE arca_files SET host_fp=?, host_name=? WHERE COALESCE(host_fp, '')='' AND "
                    "COALESCE(host_path, '') != ''", (host_fp, host_name or ""))
    except Exception:
        pass
    for folder, v in held(con).items():
        if not v.get("fp"):
            v.update(fp=host_fp, host=v.get("host") or host_name or "")
            con.execute("UPDATE settings SET value=? WHERE key=?", (json.dumps(v), HELD + folder))

def on_host(con, host_fp):

    out = set()
    try:
        for (hp,) in con.execute("SELECT host_path FROM arca_files WHERE host_fp=? AND host_gone IS NULL AND "
                                 "COALESCE(host_path, '') != ''", (host_fp,)):
            out.add(str(hp).split("/", 1)[0])
    except Exception:
        pass
    out |= {f for f, v in held(con).items() if v.get("fp") == host_fp}
    return sorted(f for f in out if SET_OK.fullmatch(f))

def end_sets(con, host, host_fp=None, now=None, busy=lambda sid: False):

    now = time.time() if now is None else now
    try:
        rows = con.execute("""SELECT session_id, part, parts, host_path, collect_state, collected_at, host_fp
                              FROM arca_files WHERE host_gone IS NULL AND COALESCE(host_path, '') != ''""").fetchall()
    except Exception:
        return 0
    by = {}
    for sid, _part, parts, hp, state, at, fp in rows:
        folder = str(hp).split("/", 1)[0]
        if not SET_OK.fullmatch(folder):
            continue
        d = by.setdefault(folder, dict(sid=sid, parts=parts, ended=True, fp=fp))
        t = _parse_iso(at) if state == "collected" else None
        if state not in FINAL or (state == "collected" and (t is None or now < t + HOLD_DONE + 60)):
            d["ended"] = False
    holds = held(con)
    n = 0
    for folder, d in by.items():
        if not d["ended"] or folder in holds or (host_fp and d["fp"] and d["fp"] != host_fp) or busy(d["sid"]):
            continue
        hold(con, folder, sid=d["sid"], parts=d["parts"], making=False, now=now, host_fp=d["fp"] or host_fp)
        con.commit()
        ok, _v = take_off(con, folder, host, now, host_fp)
        n += bool(ok)
    return n

def stuck(con, tries=STUCK_TRIES):

    return {f: v for f, v in held(con).items() if not v.get("making") and int(v.get("n") or 0) >= tries}

def _iso(t):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None

def sync_rows(con, audit, host=None, base_url=None, now=None, folders=None, seen=None, host_fp=None):

    now = time.time() if now is None else now
    try:
        rows = con.execute("""SELECT id, session_id, part, parts, set_id, host_path, collect_state, collected_at,
                              host_fp, host_gone FROM arca_files""").fetchall()
    except Exception:
        return 0
    by_set = {}
    for r in rows:
        folder = str(r[5] or "").split("/", 1)[0]
        if not SET_OK.fullmatch(folder) or (folders is not None and folder not in folders) or r[9]:
            continue
        if r[8] and host_fp and r[8] != host_fp:
            continue
        state = r[6] or "waiting"
        if state in FINAL:
            if base_url and state != "replaced":
                by_set.setdefault(folder, [])
            continue
        by_set.setdefault(folder, []).append(r)
    changed = 0
    for folder, live in by_set.items():
        try:
            st = read_status(folder, host, base_url, now)
        except Exception:
            if seen is not None:
                seen[folder] = None
            continue
        if st is None:
            continue
        if seen is not None:
            seen[folder] = st
        for r in live:
            ps = st.get(int(r[2] or 1))
            if ps is None:
                continue
            new = TO_ROW[ps.state]
            if new == (r[6] or "waiting"):
                continue
            at = _iso(ps.done_at) if new == "collected" else r[7]
            con.execute("UPDATE arca_files SET collect_state=?, collected_at=? WHERE id=?", (new, at, r[0]))
            changed += 1
            if new in HISTORY:
                part = f" (part {r[2]} of {r[3]})" if (r[3] or 1) > 1 else ""
                audit(HISTORY[new] + part, sid=r[1])
    return changed

def _parse_iso(s):
    from datetime import datetime, timezone
    try:
        return datetime.strptime(str(s), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None

def host_supports_arca(caps=None):

    import hostcheck
    if caps is None:
        try:
            from plugins import gallery as G
            if not G.has_host():
                return False, "Set up a web host first (Settings, Online galleries)."
            if G.static_host():
                return False, hostcheck.ARCA_NO_PHP
            caps = G.host_check_now()
        except Exception:
            caps = {}
    return hostcheck.arca_verdict(caps)


