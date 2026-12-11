import json
import os
import re
from datetime import date, datetime, timedelta, timezone

ASK = "update_check"
TRIED = "update_tried"
WEEK = timedelta(days=7)
RETRY = timedelta(days=1)
AGE_DAYS = 120
QUIET_DAYS = 60
QUESTION = "Check for new versions once a week? This asks GitHub and nothing else."
NOTES_PREFIXES = ("https://github.com/lumenaureum/", "https://lumenaureum.org/")

HOW_TO_URL = "https://github.com/lumenaureum/lumenaureum/blob/main/docs/operations.md#upgrading"

def vtuple(v):

    if not isinstance(v, str) or not re.fullmatch(r"\d{1,6}(?:\.\d{1,6}){0,3}", v):
        return None
    t = tuple(int(x) for x in v.split("."))
    return t + (0,) * (4 - len(t))

def core_ok(v):

    def line(s, most):
        return isinstance(s, str) and 0 < len(s.strip()) <= most and all(ch >= " " for ch in s)
    if not isinstance(v, dict) or set(v) - {"version", "whatsnew", "notes", "withdrawn"}:
        return False
    if vtuple(v.get("version")) is None:
        return False
    if "whatsnew" in v and not line(v["whatsnew"], 200):
        return False
    if "notes" in v and not (isinstance(v["notes"], str) and len(v["notes"]) <= 300
                             and v["notes"].startswith(NOTES_PREFIXES) and line(v["notes"], 300)
                             and not re.search(r"[\s\"'<>\\]", v["notes"])):
        return False
    w = v.get("withdrawn", [])
    return isinstance(w, list) and len(w) <= 100 and all(
        isinstance(x, dict) and set(x) == {"version", "why"} and vtuple(x["version"]) is not None and line(x["why"], 300)
        for x in w)

def built_on(version, changelog_text=None):

    v = os.environ.get("LUMENAUREUM_BUILT", "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v or ""):
        v = ""
        if changelog_text:
            m = re.search(r"^## " + re.escape(version) + r" \((\d{4}-\d{2}-\d{2})\)", changelog_text, re.M)
            v = m.group(1) if m else ""
    try:
        return date.fromisoformat(v) if v else None
    except ValueError:
        return None

def _when(iso):
    try:
        return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None

def status(core, checked, running):

    if not core:
        return None
    mine = vtuple(running)
    latest = core["version"]
    why = next((w["why"] for w in core.get("withdrawn", []) if mine is not None and vtuple(w["version"]) == mine), "")
    return dict(latest=latest, whatsnew=core.get("whatsnew", ""), notes=core.get("notes", ""), checked=checked,
                newer=mine is not None and vtuple(latest) > mine, withdrawn_why=why)

def months_old(built, today):

    if not built:
        return 0
    days = (today - built).days
    return days // 30 if days >= AGE_DAYS else 0

def age_line(built, today, st, now=None):

    n = months_old(built, today)
    if not n:
        return 0
    now = now or datetime.now(timezone.utc)
    if st and not st["newer"]:
        t = _when(st.get("checked"))
        if t and now - t < timedelta(days=QUIET_DAYS):
            return 0
    return n

def due(ask, tried, now=None):

    if ask != "1":
        return False
    now = now or datetime.now(timezone.utc)
    try:
        r = json.loads(tried or "null") or {}
    except ValueError:
        r = {}
    t = _when(r.get("at"))
    if not t or t > now:
        return True
    return now - t >= (WEEK if r.get("ok") else RETRY)

def tried_value(ok, now=None):
    now = now or datetime.now(timezone.utc)
    return json.dumps(dict(at=now.strftime("%Y-%m-%dT%H:%M:%SZ"), ok=bool(ok)))

