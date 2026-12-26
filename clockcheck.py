import os
from datetime import date

JUMP_DAYS = 3

def _get(con, key):
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    except Exception:
        return ""
    return (r[0] if r else "") or ""

def _day(v):
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None

def jumped(last, today):

    was = _day(last)
    return was is not None and not 0 <= (today - was).days <= JUMP_DAYS

def steady(con, today=None):
    return not _get(con, "clock_paused") and not jumped(_get(con, "clock_last"), today or date.today())

def checked(get, put, today):

    last, behind = _day(get("clock_last")), _day(get("clock_behind"))
    if behind and today >= behind and last and (today - last).days > 1:
        put("clock_confirmed", today.isoformat())
        put("clock_behind", "")
    let_go = _day(get("clock_restored"))
    if let_go and last and last >= let_go and (today - let_go).days > 30 and (today - last).days <= 1:
        put("clock_restored", "")
    built = _day(os.environ.get("LUMENAUREUM_BUILT", ""))
    if built and today < built and not (behind and behind >= built):
        put("clock_behind", built.isoformat())

def paused(get, put, today):

    seen = [d for d in map(_day, get("clock_paused").split("|")) if d]
    if seen and today < max(seen) and not get("clock_wrong"):
        put("clock_wrong", "1")

def confirmed(get, put, today):

    was, behind, let_go = get("clock_paused"), _day(get("clock_behind")), _day(get("clock_restored"))
    seen = [d for d in map(_day, was.split("|")) if d]
    after = bool(let_go and seen and seen[0] >= let_go)
    if after:
        put("clock_restored", "")
    if get("clock_wrong") or behind or after or (seen and (today < max(seen) or seen[-1] < seen[0])):
        put("clock_confirmed", today.isoformat())
    if seen and today < seen[0]:
        put("clock_behind", max(filter(None, (seen[0], behind))).isoformat())
    elif behind and today >= behind:
        put("clock_behind", "")
    put("clock_wrong", "")

CARRIED = ("clock_last", "clock_paused", "clock_wrong", "clock_behind", "clock_confirmed", "clock_restored")

def state(con):

    return {k: _get(con, k) for k in CARRIED}

def restored(con, had, today):

    put = lambda k, v: con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))
    then = state(con)
    days = [_day(d) for s in (had, then) for k in ("clock_last", "clock_paused", "clock_behind")
            for d in (s.get(k) or "").split("|")]
    top = max((d for d in days if d), default=None)
    if top and top > today:
        put("clock_behind", top.isoformat())
    if had.get("clock_wrong"):
        put("clock_wrong", "1")
    if had.get("clock_paused") and not then.get("clock_paused"):
        put("clock_paused", had["clock_paused"])
    begin(put, today)
    try:
        con.execute("DELETE FROM photo_orphans")
    except Exception:
        pass

def begin(put, today):

    put("clock_confirmed", today.isoformat())
    put("clock_restored", today.isoformat())

def since(con, day):

    return max(filter(None, (day, _day(_get(con, "clock_confirmed")))))

