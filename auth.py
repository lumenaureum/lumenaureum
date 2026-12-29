import base64
import contextlib
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import struct
import threading
import time
import gzip
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone

from flask import abort, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from pathlib import Path

import clockcheck
import codestate
import datakey
import restoreswap
import keyconfirm
import db as dbmod
import knownbrowser
import netsec

SCHEMA = """CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
  pw_hash TEXT NOT NULL DEFAULT '', totp_secret TEXT NOT NULL, recovery TEXT NOT NULL DEFAULT '[]', created TEXT,
  failed INTEGER DEFAULT 0, locked_until TEXT);"""
MAX_FAILS, LOCK_MIN = 5, 15
IP_FAILS_PER_HOUR = 20
OPEN = {"static", "about", "login", "login_2fa", "setup_owner", "setup_owner_verify", "setup_owner_key", "unlock_master", "healthz",
        "calendar_feed", "demo_start"}
MIN_PASSWORD = 16
SUGGEST_WORDS = 6

DEMO_OPEN = {"demo_elsewhere", "demo_start"}
SESSIONS = {}
LAST_SEEN = {}
SETUP = {}
SETUP_TTL = 1800
NEWKEY = {}
NEWKEY_TTL = 600
ROTATE_DUE = "rotate_due"

MASTER_PENDING = "master_pending"
MASTER_REPLACED = "master_replaced_on"
MASTER_WAIT = timedelta(hours=48)
MASTER_BANNER_DAYS = 30
MASTER_STALE = timedelta(days=7)
MASTER_TICK_AT = [0.0]
MASTER_LOCK = threading.Lock()

def _newkey_purge():

    now = time.time()
    for t in [t for t, st in list(NEWKEY.items()) if now - st["at"] > NEWKEY_TTL]:
        NEWKEY.pop(t, None)

datakey.ON_LOCK.append(NEWKEY.clear)

def new_totp_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")

def totp(secret, at=None, step=30, digits=6):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    counter = int((at if at is not None else time.time()) // step)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % 10 ** digits
    return str(code).zfill(digits)

def _code_digits(code):

    return "".join(str(int(ch)) for ch in (code or "") if ch.isdecimal())

def totp_ok(secret, code, at=None, window=1, after=None):

    code = _code_digits(code)
    if len(code) != 6:
        return None
    now = at if at is not None else time.time()
    for d in range(-window, window + 1):
        step = int((now + d * 30) // 30)
        if (after is None or step > after) and hmac.compare_digest(totp(secret, now + d * 30), code):
            return step
    return None

def totp_just_used(secret, code, last, at=None, window=1):

    code = _code_digits(code)
    if not last or len(code) != 6 or not secret:
        return False
    now = at if at is not None else time.time()
    return any(int((now + d * 30) // 30) == last and hmac.compare_digest(totp(secret, now + d * 30), code)
               for d in range(-window, window + 1))

def second_factor_ok(con, code):

    cc = CodeCeiling()
    if not code or cc.wait():
        return False
    ok = _second_factor_cli(con, code)
    if ok:
        cc.ok()
    elif cc.fail():
        send_code_notice(len(cc.fails))
        try:
            con.execute("INSERT INTO audit (at, action, who) VALUES (?,?,?)",
                        (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Security: " + code_notice_text(len(cc.fails)),
                         "Owner"))
            con.commit()
        except Exception:
            pass
    return ok

def _second_factor_cli(con, code):
    cols = dbmod.columns(con, "users")
    u = con.execute("SELECT id, totp_secret, recovery, " + ("totp_last" if "totp_last" in cols else "0") +
                    " FROM users ORDER BY id LIMIT 1").fetchone()
    if not u or not u[1]:
        return False
    step = totp_ok(u[1], code, after=u[3] or 0)
    if step:
        if "totp_last" in cols:
            con.execute("UPDATE users SET totp_last=? WHERE id=?", (step, u[0]))
            con.commit()
        return True
    hashes = json.loads(u[2] or "[]")
    typed = recovery_form(code)
    for i, h in enumerate(hashes):
        if check_password_hash(h, typed):
            hashes.pop(i)
            con.execute("UPDATE users SET recovery=? WHERE id=?", (json.dumps(hashes), u[0]))
            con.commit()
            return True
    return False

def otpauth_uri(secret, email):
    from urllib.parse import quote
    return f"otpauth://totp/{quote('Lumen Aureum:' + email)}?secret={secret}&issuer=Lumen%20Aureum"

def recovery_form(code):

    bare = "".join(c for c in (code or "").lower() if c not in "- ")
    if len(bare) == 12 and all(c in "0123456789abcdef" for c in bare):
        return "-".join(bare[i:i + 4] for i in range(0, 12, 4))
    return (code or "").lower()

def new_recovery_codes(n=10):
    codes = ["-".join(secrets.token_hex(2) for _ in range(3)) for _ in range(n)]
    return codes, [generate_password_hash(c) for c in codes]

def start_session(uid):
    sid = secrets.token_urlsafe(24)
    SESSIONS[sid] = uid
    LAST_SEEN[sid] = time.time()
    return sid

def idle_left(sid, limit, now=None):

    return limit - ((now or time.time()) - LAST_SEEN.get(sid, now or time.time()))

IDLE_QUIET = {"idle_left", "static", "plugin_buy_look"}

def is_activity(req):

    if (req.endpoint or "") in IDLE_QUIET:
        return False
    if req.method == "POST":
        return True
    mode = req.headers.get("Sec-Fetch-Mode")
    if mode:
        return mode == "navigate"
    return not req.headers.get("X-LA-Background")

def end_sessions(uid, keep=None):

    knownbrowser.revoke_all()
    for sid in [s_ for s_, u in SESSIONS.items() if u == uid and s_ != keep]:
        SESSIONS.pop(sid, None)
        LAST_SEEN.pop(sid, None)

def init_schema(connect):
    con = connect()
    try:
        con.executescript(SCHEMA)
        if "totp_last" not in dbmod.columns(con, "users"):
            dbmod.add_column(con, "users", "totp_last", "INTEGER DEFAULT 0")
        con.commit()
    finally:
        con.close()

def _address(ip):

    try:
        addr = ipaddress.ip_address((ip or "").split("%", 1)[0])
    except ValueError:
        return None
    if addr.version == 6 and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr

def sender(ip):

    addr = _address(ip)
    if addr is None:
        return ip or ""
    if addr.version == 4:
        return str(addr)
    return str(ipaddress.ip_network(f"{addr}/64", strict=False))

def exact(ip):

    addr = _address(ip)
    return str(addr) if addr is not None else (ip or "")

class Throttle:

    def __init__(self):
        self.ip = defaultdict(deque)
        self.near = {}
        self.until = {}
        self.log = deque(maxlen=500)
        self.now_checking = defaultdict(int)
        self.guard = threading.RLock()

    MAX_TRACKED = 10000

    def _trim(self, ip):
        q = self.ip.get(ip)
        if q is None:
            return deque()
        while q and time.time() - q[0] > 3600:
            q.popleft()
        if not q:
            self.ip.pop(ip, None)
        return q

    def _sweep(self):
        now = time.time()
        for k in [k for k, t in self.until.items() if t < now]:
            del self.until[k]
        for k in [k for k, q in self.near.items() if not q or now - q[-1] >= LOCK_MIN * 60]:
            del self.near[k]
        while len(self.ip) > self.MAX_TRACKED:
            del self.ip[next(iter(self.ip))]
        while len(self.near) > self.MAX_TRACKED:
            del self.near[next(iter(self.near))]

    def ip_blocked(self, ip, known=False):

        return ((not known and len(self._trim(sender(ip))) >= IP_FAILS_PER_HOUR)
                or time.time() < self.until.get(exact(ip), 0))

    def wait_text(self, ip, known=False):

        now, q = time.time(), self._trim(sender(ip))
        ends = [self.until.get(exact(ip), 0)]
        if not known and len(q) >= IP_FAILS_PER_HOUR:
            ends.append(q[len(q) - IP_FAILS_PER_HOUR] + 3600)
        mins = max(1, -(-int(max(ends) - now) // 60))
        return "in a minute" if mins == 1 else f"in {mins} minutes"

    @contextlib.contextmanager
    def one_try(self, ip, known=False):

        one, many = exact(ip), ("/64", sender(ip))
        with self.guard:
            near = [t for t in self.near.get(one, ()) if time.time() - t < LOCK_MIN * 60]
            said = ("slow" if self.ip_blocked(ip, known) else
                    "busy" if len(near) + self.now_checking[one] >= MAX_FAILS or (not known and len(self._trim(sender(ip)))
                                                              + self.now_checking[many] >= IP_FAILS_PER_HOUR) else "")
            for k in (one, many):
                self.now_checking[k] += not said
        try:
            yield said
        finally:
            with self.guard:
                for k in (one, many):
                    self.now_checking[k] -= not said
                    if not self.now_checking[k]:
                        del self.now_checking[k]

    def fail(self, ip, what="sign-in"):
        with self.guard:
            self._fail(ip, what)

    def _fail(self, ip, what):
        now = time.time()
        self._sweep()
        self.log.append((now, ip, what))
        key = sender(ip)
        q = self._trim(key)
        self.ip[key] = q
        q.append(now)
        one = exact(ip)
        near = deque(t for t in self.near.get(one, ()) if now - t < LOCK_MIN * 60)
        near.append(now)
        self.near[one] = near
        if len(near) >= MAX_FAILS:
            self.until[one] = now + LOCK_MIN * 60

    def ok(self, ip=None):
        if ip:
            with self.guard:
                self.ip.pop(sender(ip), None)
                self.near.pop(exact(ip), None)
                self.until.pop(exact(ip), None)

    def take_report(self):
        items = list(self.log)
        self.log.clear()
        return items

class CodeCeiling:

    @property
    def fails(self):
        with codestate.locked():
            st = codestate.load()
            self._trim(st, time.time())
            return st["fails"]

    @staticmethod
    def _trim(st, now):
        st["fails"] = [t for t in st["fails"] if now - t <= CODE_FORGET]

    def wait(self):

        now = time.time()
        fails = self.fails
        n = len(fails)
        if n < CODE_FREE:
            return 0
        delay = min(CODE_MAX_WAIT, CODE_FIRST_WAIT * 2 ** min(n - CODE_FREE, 32))
        return max(0, int(fails[-1] + delay - now + 0.999))

    def fail(self):

        now = time.time()
        with codestate.locked():
            st = codestate.load()
            self._trim(st, now)
            st["fails"].append(now)
            tell = len(st["fails"]) >= CODE_FREE and now - st["noticed"] >= CODE_NOTICE_EVERY
            if tell:
                st["noticed"] = now
                st["must_change"] = now
            codestate.save(st)
        return tell

    def ok(self):
        with codestate.locked():
            st = codestate.load()
            if st["fails"]:
                st["fails"] = []
                codestate.save(st)

    def must_change(self):

        return bool(codestate.load()["must_change"])

    def changed_password(self):
        with codestate.locked():
            st = codestate.load()
            if st["must_change"]:
                st["must_change"] = 0.0
                codestate.save(st)

CODE_FREE = 10
CODE_FIRST_WAIT = 30
CODE_MAX_WAIT = 15 * 60
CODE_FORGET = 24 * 3600
CODE_NOTICE_EVERY = 3600
CODE_NOTICE_TITLE = "Sign-in codes"

def code_notice_text(n):

    return (f"{n} wrong two-factor codes have been typed for your studio in the last day. A code is only asked for "
            "after the right password, so your password has likely been compromised. Change it now (Settings, "
            "Security); your next sign-in will ask for a new one before anything else.")

def code_wait_words(cc=None):

    w = (cc or CodeCeiling()).wait()
    return f"Too many wrong two-factor codes. Try again {wait_words(w)}." if w else ""

def send_code_notice(n, log=None, background=False):

    text = code_notice_text(n)
    try:
        import locknotice
        cfg = locknotice.read_config()
        if cfg:
            if not background:
                locknotice.send(cfg, text, CODE_NOTICE_TITLE)
                return None
            t_ = threading.Thread(target=locknotice.send, args=(cfg, text, CODE_NOTICE_TITLE), daemon=True)
            t_.start()
            return t_
    except Exception:
        if log:
            log.warning("two-factor notice", exc_info=True)
    return None

def wait_words(seconds):
    mins = -(-int(seconds) // 60)
    return "in a minute" if mins <= 1 else f"in {mins} minutes"

MASTER_CHECK_DAYS, MASTER_FIRST_CHECK_DAYS, MASTER_LATER_DAYS = 90, 7, 7

def _day(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None

def when_text(dt):

    import formats
    return formats.moment(dt)

def _setting(con, k):
    r = con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
    return r[0] if r else None

def studio_time(iso):

    dt = datetime.fromisoformat(iso)
    return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt

def master_pending(con):

    try:
        v = json.loads(_setting(con, MASTER_PENDING) or "null")
        due = studio_time(v["due"])
    except (ValueError, TypeError, KeyError):
        return None
    if not isinstance(v, dict) or not v.get("pub"):
        return None
    return dict(v, due_at=due, when=when_text(due))

def master_banner(con, today):

    p = master_pending(con)
    if p:
        return (f"A new master key takes effect on {p['when']}. If you didn't ask for it, cancel it in Settings, "
                "Security.")
    on = _day(_setting(con, MASTER_REPLACED))
    if on and today - on <= timedelta(days=MASTER_BANNER_DAYS):
        return (f"Master key replaced on {on:%B} {on.day}, {on.year}. If you didn't ask for it, make a new one in "
                "Settings, Security, and rotate the data key.")
    return ""

def master_check_due(con, today):

    if not datakey.exists():
        return False
    get = lambda k: (con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone() or ("",))[0] or ""
    later = _day(get("master_check_later"))
    if later and later > today:
        return False
    last = _day(get("master_checked"))
    if last:
        return last + timedelta(days=MASTER_CHECK_DAYS) <= today
    made = _day(con.execute("SELECT MIN(created) FROM users").fetchone()[0])
    return not made or made + timedelta(days=MASTER_FIRST_CHECK_DAYS) <= today

def master_key_opens(secret):

    try:
        return hmac.compare_digest(datakey.unwrap_master(secret or ""), datakey.dk() or b"")
    except ValueError:
        return False

class Busy(Exception):
    pass

OWNER_WAIT = 20

class Checks:

    def __init__(self, most=1):
        self.most, self.running, self.waiting = most, 0, 0
        self.free = threading.Condition()

    def acquire(self, wait=0):
        with self.free:
            if not wait:
                if self.running + self.waiting >= self.most:
                    return False
            else:
                self.waiting += 1
                try:
                    if not self.free.wait_for(lambda: self.running < self.most, timeout=wait):
                        return False
                finally:
                    self.waiting -= 1
            self.running += 1
            return True

    def release(self):
        with self.free:
            self.running -= 1
            self.free.notify_all()

SCRYPT_SLOTS = Checks(1)

_COMMON = []

def common_passwords():

    if not _COMMON:
        with gzip.open(Path(__file__).resolve().parent / "common_passwords.txt.gz", "rt", encoding="utf-8") as f:
            _COMMON.append(frozenset(ln.rstrip("\n") for ln in f if ln.strip()))
    return _COMMON[0]

def password_problem(pw, email="", studio=""):

    pw = pw or ""
    if len(pw) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters. A few unrelated words make a long password easy to remember."
    low = pw.lower()
    flat = re.sub(r"\s+", "", low)
    core = re.sub(r"^[\W\d_]+|[\W\d_]+$", "", flat)
    common = common_passwords()
    if low in common or flat in common or (core and core in common):
        return "That is one of the most commonly used passwords. Choose something nobody else would."
    if re.fullmatch(r"(.+?)\1+", flat) or len(set(flat)) < 5:
        return "That password repeats itself too much. Choose something less predictable."
    letters = _letters(pw)
    local = re.sub(r"[^a-z0-9]", "", (email or "").split("@")[0].lower())
    if len(local) >= 3 and local in letters:
        return "Don't use your email address in your password."
    if name_in_password(letters, studio):
        return "Don't use your studio's name in your password."
    return None

def _letters(pw):
    return re.sub(r"[^a-z0-9]", "", (pw or "").lower())

def name_in_password(letters, studio):

    name = _letters(studio)
    return bool(letters) and len(name) >= 4 and name in letters

def suggest_password(email="", studio=""):

    from plugins import gallery as G
    while True:
        w = G.suggest_codeword(picks=SUGGEST_WORDS)
        if password_problem(w, email, studio) is None:
            return w

WEAK_SENTENCE = ("Your password no longer meets this studio's rules (at least 16 characters, not a common password, "
                 "not your email or studio name), so please set a new one to continue.")
CODES_SENTENCE = ("Many wrong two-factor codes were typed for your studio after the right password, so your password has "
                  "likely been compromised. Please set a new one to continue.")

def unwrap_password_limited(pw, wait=0):

    if not SCRYPT_SLOTS.acquire(wait):
        raise Busy()
    try:
        return datakey.unwrap_password(pw)
    finally:
        SCRYPT_SLOTS.release()

def register(app, connect, allowed, audit, on_unlock):
    app.secret_key = secrets.token_hex(32)
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=True,
                      PERMANENT_SESSION_LIFETIME=timedelta(days=30))
    th = Throttle()
    app.config["auth_throttle"] = th
    cth = CodeCeiling()
    app.config["code_ceiling"] = cth
    kth = Throttle()
    kth.log = th.log
    app.config["key_throttle"] = kth

    def known():

        return knownbrowser.known(request.cookies.get(knownbrowser.COOKIE))

    def fail(ip, what):

        th.fail(ip, what)
        knownbrowser.failed(request.cookies.get(knownbrowser.COOKIE))

    def has_owner():
        return datakey.exists()

    def sign_in(uid, remember=False, nxt=None):
        master_tick(force=True)
        session.clear()
        session["uid"] = uid
        session["sid"] = start_session(uid)
        session.permanent = bool(remember)
        th.ok(request.remote_addr)
        report = th.take_report()
        said = []
        if report:
            last = report[-1]
            when = when_text(datetime.fromtimestamp(last[0]))
            text = (f"{len(report)} failed attempt{'s' if len(report) != 1 else ''} since the last sign-in "
                    f"(the last: {last[2]} from {last[1]}, {when}).")
            said.append(text)
            try:
                audit("Security: " + text)
            except Exception:
                pass
        try:
            con = connect()
            try:
                banner = master_banner(con, _today())
            finally:
                con.close()
            if banner:
                said.append(banner)
        except Exception:
            app.logger.warning("master key sign-in banner", exc_info=True)
        if said:
            session["notice"] = " ".join(said)
        return redirect(nxt or url_for("home"))

    def _now():
        return (app.config.get("now") or datetime.now)()

    def master_tick(now=None, force=False):

        if not force and time.time() - MASTER_TICK_AT[0] < 20:
            return False
        MASTER_TICK_AT[0] = time.time()
        try:
            return _master_take_effect(now or _now())
        except Exception:
            app.logger.exception("the new master key did not take effect; tried again at the next check")
            return False

    def _master_take_effect(now):
        from vault import keys as K, web as VW
        with MASTER_LOCK:
            con = connect()
            try:
                p = master_pending(con)
                if not p or p["due_at"] > now or not clockcheck.steady(con):
                    return False
                if now - p["due_at"] > MASTER_STALE:

                    con.execute("DELETE FROM settings WHERE key=?", (MASTER_PENDING,))
                    con.commit()
                    stale = True
                else:
                    stale = False
                in_use = K.master_pub(con)
            finally:
                con.close()
            if stale:
                with app.test_request_context():
                    audit(f"The new master key that was to take effect on {p['when']} was not applied: it was found "
                          "over a week late. Ask for a new one again if you still need it.")
                    from flask import g as g_
                    if "db" in g_:
                        g_.db.commit()
                return False
            n = 0
            if in_use != p["pub"]:
                n = VW.replace_lost(connect, p["pub"])
            elif datakey.master_pub() != p["pub"]:
                datakey.replace_master(p["pub"])
            con = connect()
            try:
                day = now.date().isoformat()
                _put(con, MASTER_REPLACED, day)
                _put(con, ROTATE_DUE, day)
                _put(con, "master_checked", day)
                con.execute("DELETE FROM settings WHERE key IN (?, 'master_check_later')", (MASTER_PENDING,))
                con.commit()
            finally:
                con.close()

        knownbrowser.revoke_all()
        for sid in list(SESSIONS):
            SESSIONS.pop(sid, None)
            LAST_SEEN.pop(sid, None)
        with app.test_request_context():
            audit("Replaced a lost master key, asked for on "
                  f"{when_text(studio_time(p['asked']))} (every device signed out)" +
                  (f"; {n} sealed session{'s' if n != 1 else ''} stay closed to the new key" if n else ""))
            _cred_changed()
            from flask import g as g_
            if "db" in g_:
                g_.db.commit()
        VW.after_new_master(app, connect)
        return True

    app.config["master_tick"] = master_tick

    def gate():

        ep = request.endpoint or ""
        if not netsec.host_ok(request.host):
            return "Unknown host name. Add it to CRM_HOSTNAMES if this is how you reach Lumen Aureum.\n", 400
        if netsec.refused_as_gateway(request.remote_addr):
            from markupsafe import escape
            return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, "
                    "initial-scale=1\"><title>Connection refused - Lumen Aureum</title></head><body><h1>Connection refused</h1>"
                    "<p>"
                    "This connection arrived through Docker's port proxy, which hides where it came from, so it "
                    "is refused. Connect from another device on your network, or list this address in CRM_ALLOW if "
                    "you mean to allow it."
                    f"</p><p>The address is {escape(request.remote_addr)}, Docker's own. See <a href=\"https://github.com/lumenaureum/lumenaureum/blob/main/docs/where-it-runs.md"
                    "#reaching-the-app\">docs/where-it-runs.md, Reaching the app</a>.</p></body></html>\n"), 403
        if not allowed(request.remote_addr) and not netsec.health_probe(request):
            abort(403)
        if not netsec.secure_request(request) and ep != "healthz":
            return "Lumen Aureum only answers over HTTPS. Use https:// in the address.\n", 403
        import demo
        if demo.on():
            here_ = demo.this_browser(request)
            if ep in DEMO_OPEN or ep == "static" or ep == "healthz" or ep == "about":
                return None
            if not here_:
                return redirect(url_for("demo_elsewhere"))
            if ep in OPEN or ep.startswith("setup_owner") or ep.startswith("login") or ep == "setup_restore":
                return redirect(url_for("home"))
            if not session.get("uid") or SESSIONS.get(session.get("sid")) != session.get("uid"):
                session.clear()
                session["uid"] = demo.DEMO_UID
                session["sid"] = start_session(demo.DEMO_UID)
            return None
        if ep in OPEN:
            return None
        if not has_owner():
            return redirect(url_for("setup_owner"))
        nxt = request.path if request.method == "GET" else _came_from()
        if not datakey.is_unlocked():
            session.pop("uid", None)
            return redirect(url_for("login", next=nxt))
        if session.get("uid"):
            master_tick()
        uid = session.get("uid")
        if uid and SESSIONS.get(session.get("sid")) != uid:
            session.clear()
            uid = None
        if uid:
            con = connect()
            try:
                if not con.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone():
                    session.clear()
                    uid = None
            finally:
                con.close()
        if not uid:
            return redirect(url_for("login", next=nxt, idle=1 if session.pop("idle_out", None) else None))
        if session.get("pw_change") and ep not in ("security", "logout", "idle_left", "static"):
            return redirect(url_for("security", _anchor="password"))
        sid_ = session.get("sid")
        limit = _idle_limit()
        if limit and idle_left(sid_, limit) <= 0:
            SESSIONS.pop(sid_, None)
            LAST_SEEN.pop(sid_, None)
            session.clear()
            session["idle_out"] = 1
            try:
                audit("Security: signed out after being idle")
            except Exception:
                pass
            if ep == "idle_left":
                return {"left": 0}
            return redirect(url_for("login", next=nxt, idle=1))
        if is_activity(request):
            LAST_SEEN[sid_] = time.time()
        return None

    def _idle_limit():

        fn = app.config.get("idle_seconds")
        try:
            return int(fn()) if callable(fn) else 0
        except Exception:
            return 0

    app.before_request_funcs.setdefault(None, []).insert(0, gate)

    @app.get("/session/idle", endpoint="idle_left")
    def idle_left_view():

        limit = _idle_limit()
        return {"left": int(idle_left(session.get("sid"), limit)) if limit else None, "limit": limit}

    @app.post("/session/stay", endpoint="idle_stay")
    def idle_stay():

        if request.headers.get("X-LA-Inplace") or request.accept_mimetypes.best == "application/json":
            return {"ok": True, "left": _idle_limit()}
        return redirect(request.referrer if request.referrer and request.referrer.startswith(request.host_url) else url_for("home"))

    @app.get("/healthz", endpoint="healthz")
    def healthz():

        import health
        bad = health.failing()
        if bad:
            return {"ok": False, "locked": not datakey.is_unlocked(), "failing": bad}
        return {"ok": True, "locked": not datakey.is_unlocked()}

    def setup_state():
        st = SETUP.get(session.get("setup_tok", ""))
        if st and time.time() - st["at"] > SETUP_TTL:
            SETUP.pop(session.get("setup_tok", ""), None)
            st = None
        return st

    @app.route("/setup/owner", methods=["GET", "POST"], endpoint="setup_owner")
    def setup_owner():
        if has_owner():
            abort(404)
        err = pw_err = None
        if request.method == "POST":
            f = request.form
            name, email, pw = f.get("name", "").strip(), f.get("email", "").strip().lower(), f.get("password", "")
            if th.ip_blocked(request.remote_addr):
                err = "slow"
            elif not hmac.compare_digest(re.sub(r"[^0-9A-Z]", "", f.get("claim", "").upper()),
                                         re.sub(r"[^0-9A-Z]", "", netsec.claim_code())):
                th.fail(request.remote_addr, "claim code")
                err = "claim"
            elif not name or "@" not in email:
                err = "name"
            elif pw != f.get("password2", "") or password_problem(pw, email, _studio_name()):

                err = "password"
                pw_err = password_problem(pw, email, _studio_name()) or "The two passwords don't match."
            else:

                key = secrets.token_bytes(32)
                tok = secrets.token_urlsafe(16)
                for t in [t for t, v in SETUP.items() if time.time() - v["at"] > SETUP_TTL]:
                    SETUP.pop(t, None)
                SETUP[tok] = dict(name=name, email=email, totp=new_totp_secret(), key=key,
                                  pw_wrap=datakey.password_wrap(key, pw), at=time.time())
                session.clear()
                session["setup_tok"] = tok
                return redirect(url_for("setup_owner_verify"))
        keep = {k: request.form.get(k, "")[:200] for k in ("claim", "name", "email")} if request.method == "POST" else {}
        import restore
        return _no_store(app, render_template(
            "auth_setup_owner.html", used_folder=next((f_ for f_ in restore.folder_choices() if restore.folder_backups(f_)), ""), err=err, min_pw=MIN_PASSWORD, blocked=th.ip_blocked(request.remote_addr), keep=keep,
            pw_err=pw_err, suggestion=suggest_password(keep.get("email", "")) if request.args.get("suggest") else "",
            suggest_words=suggest_password(keep.get("email", ""))))

    @app.post("/demo/start", endpoint="demo_start")
    def demo_start():

        import demo
        if has_owner():
            abort(404)
        if demo.on():
            return redirect(url_for("home") if demo.this_browser(request) else url_for("demo_elsewhere"))
        try:
            tok = demo.start()
        except demo.Refused:
            return redirect(url_for("demo_elsewhere"))
        try:
            on_unlock()
            app.config["demo_fill"]()
        except Exception:
            app.logger.exception("the demo did not start")
            try:
                demo.erase()
            except demo.Refused:
                pass
            app.config.get("demo_forget", lambda: None)()
            session.clear()
            return redirect(url_for("setup_owner", demo="failed"))
        session.clear()
        session["uid"] = demo.DEMO_UID
        session["sid"] = start_session(demo.DEMO_UID)
        r = redirect(url_for("home"))
        r.set_cookie(demo.COOKIE, tok, max_age=demo.COOKIE_DAYS * 86400, secure=True, httponly=True, samesite="Strict",
                     path="/")
        return r

    def _demo_gone(r):
        import demo
        app.config.get("demo_forget", lambda: None)()
        session.clear()
        r.delete_cookie(demo.COOKIE, path="/", secure=True, httponly=True, samesite="Strict")
        return r

    @app.post("/demo/real", endpoint="demo_real")
    def demo_real():

        import demo
        if not demo.on():
            return redirect(url_for("home"))
        demo.erase()
        return _demo_gone(redirect(url_for("setup_owner")))

    @app.route("/demo/elsewhere", methods=["GET", "POST"], endpoint="demo_elsewhere")
    def demo_elsewhere():

        import demo
        if not demo.on():
            return redirect(url_for("setup_owner") if not has_owner() else url_for("home"))
        if demo.this_browser(request):
            return redirect(url_for("home"))
        err = None
        if request.method == "POST":
            if th.ip_blocked(request.remote_addr):
                err = "slow"
            elif not hmac.compare_digest(re.sub(r"[^0-9A-Z]", "", request.form.get("claim", "").upper()),
                                         re.sub(r"[^0-9A-Z]", "", netsec.claim_code())):
                th.fail(request.remote_addr, "claim code")
                err = "claim"
            else:
                demo.erase()
                return _demo_gone(redirect(url_for("setup_owner")))
        return _no_store(app, render_template("demo_elsewhere.html", err=err))

    @app.route("/setup/owner/verify", methods=["GET", "POST"], endpoint="setup_owner_verify")
    def setup_owner_verify():
        if has_owner():
            abort(404)
        st = setup_state()
        if not st:
            return redirect(url_for("setup_owner"))
        err = False
        if request.method == "POST":
            if totp_ok(st["totp"], request.form.get("code")):
                st["totp_ok"] = True
                return redirect(url_for("setup_owner_key"))
            err = True
        r = app.make_response(render_template("auth_setup_verify.html", qr=_qr(otpauth_uri(st["totp"], st["email"])),
                                              secret=st["totp"], err=err))
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.route("/setup/owner/key", methods=["GET", "POST"], endpoint="setup_owner_key")
    def setup_owner_key():

        if has_owner():
            if session.get("uid"):
                try:
                    con = connect()
                    try:
                        r = con.execute("SELECT value FROM settings WHERE key='setup_complete'").fetchone()
                    finally:
                        con.close()
                    finished = bool(r) and r[0] == "1"
                except Exception:
                    finished = False
                if not finished:
                    session["notice"] = ("Your account and master key are saved. The recovery codes were shown once; "
                                         "if you didn't keep them, make new ones under Security once setup is done.")
                    return redirect(url_for("home"))
                session["notice"] = ("Setup is finished. The recovery codes were shown once; if you didn't keep them, "
                                     "make new ones under Security.")
                return redirect(url_for("security"))
            abort(404)
        st = setup_state()
        if not st or not st.get("totp_ok"):
            return redirect(url_for("setup_owner"))
        from vault import keys as K
        if "master_pub" not in st:
            secret, st["master_pub"] = K.generate_master()
            st["want"] = keyconfirm.fingerprint(secret)
            st["secret"] = secret
        if request.method == "POST":
            if not keyconfirm.matches(st["want"], keyconfirm.form_value(request.form)):
                return _no_store(app, render_template("auth_setup_key.html", secret=st.get("secret"), err=True,
                                                      qr=keyconfirm.qr_svg(st["secret"])))
            try:
                datakey.create_from(st["key"], st["pw_wrap"], st["master_pub"], owner_email=st["email"])
            except FileExistsError:
                abort(404)
            datakey.set_unlocked(st["key"])
            on_unlock()
            codes, hashes = new_recovery_codes()
            con = connect()
            try:
                K.set_master_pub(con, st["master_pub"])
                con.execute("""INSERT INTO users (name, email, pw_hash, totp_secret, recovery, created) VALUES (?,?,?,?,?,?)""",
                            (st["name"], st["email"], "", st["totp"], json.dumps(hashes), datetime.now().isoformat(timespec="seconds")))
                con.commit()
                uid = con.execute("SELECT id FROM users WHERE email=?", (st["email"],)).fetchone()[0]
            finally:
                con.close()
            SETUP.pop(session.get("setup_tok", ""), None)
            netsec.forget_claim_code()
            sign_in(uid, remember=True)
            audit("Created the owner account and the master key")
            return _no_store(app, render_template("auth_recovery.html", codes=codes))

        return _no_store(app, render_template("auth_setup_key.html", secret=st.get("secret"), err=False,
                                              qr=keyconfirm.qr_svg(st["secret"])))

    @app.route("/login", methods=["GET", "POST"], endpoint="login")
    def login():
        if not has_owner():
            return redirect(url_for("setup_owner"))
        err = None
        if request.method == "POST":
            ip = request.remote_addr
            datakey.drop_pending(session.get("pending_tok"))
            email = request.form.get("email", "").strip().lower()
            pw = request.form.get("password", "")
            known_ = known()
            with th.one_try(ip, known_) as err:
                if not err:
                    try:
                        key = unwrap_password_limited(pw, wait=OWNER_WAIT if known_ else 0)
                    except Busy:
                        key, err = None, "busy"

                    except datakey.TooSlow:
                        key, err = None, "tooslow"
                    except ValueError:
                        key, err = None, "tamper"
                    if key and not _owner_email_ok(key, email):
                        key = None
                    if key:

                        weak_ = password_problem(pw, email) is not None
                        return _to_2fa(datakey.hold_pending(key, dict(email=email, weak=weak_,
                                                                      letters=None if weak_ else _letters(pw))))
                    if not err:
                        fail(ip, "password")
                        err = "bad"
        return render_template("auth_login.html", err=err, next=request.args.get("next", ""), idle=bool(request.args.get("idle")),
                               locked=not datakey.is_unlocked(),
                               auto_removed=not datakey.is_unlocked() and datakey.legacy_auto_notice(),
                               restore_said=restoreswap.SAID.get(restoreswap.LAST["did"], "") if not datakey.is_unlocked() else "")

    def _owner_email():

        try:
            con = connect()
            try:
                r_ = con.execute("SELECT email FROM users ORDER BY id LIMIT 1").fetchone()
            finally:
                con.close()
            return (r_[0] if r_ else "") or ""
        except Exception:
            return ""

    def _owner_email_with(key):

        try:
            con = dbmod.connect(key=key)
            try:
                r_ = con.execute("SELECT email FROM users ORDER BY id LIMIT 1").fetchone()
            finally:
                con.close()
            return (r_[0] if r_ else "") or ""
        except Exception:
            return ""

    def _studio_name(key=None):

        try:
            con = dbmod.connect(key=key) if key else connect()
            try:
                r_ = con.execute("SELECT value FROM settings WHERE key='studio_name'").fetchone()
            finally:
                con.close()
            return (r_[0] if r_ else "") or ""
        except Exception:
            return ""

    def _owner_email_ok(key, email):

        try:
            known = datakey.owner_email_matches(email, key)
        except Exception:
            return False
        if known is not None:
            return known
        try:
            con = dbmod.connect(key=key)
            try:
                return con.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone() is not None
            finally:
                con.close()
        except Exception:
            return True

    def _remember_owner_email(key, email):

        try:
            if not email:
                con = dbmod.connect(key=key)
                try:
                    row = con.execute("SELECT email FROM users ORDER BY id LIMIT 1").fetchone()
                finally:
                    con.close()
                email = row[0] if row else ""
            if email:
                datakey.set_owner_email(email, key, only_if_missing=True)
        except Exception:
            app.logger.exception("adding the owner's email hash to the keyring")

    def _to_2fa(tok):
        nxt, remember = _safe_next(request.form.get("next")), bool(request.form.get("remember"))
        session.clear()
        session["pending_tok"] = tok
        session["next"] = nxt
        session["remember"] = remember
        return redirect(url_for("login_2fa"))

    def _check_code(u, code, set_recovery, last=None, set_last=None):

        step = totp_ok(u[1], code, after=last)
        if step:
            if set_last:
                set_last(step)
            return True
        hashes = json.loads(u[2] or "[]")
        typed = recovery_form(code)
        for i, h in enumerate(hashes):
            if check_password_hash(h, typed):
                hashes.pop(i)
                set_recovery(hashes)
                return True
        return False

    @app.route("/login/2fa", methods=["GET", "POST"], endpoint="login_2fa")
    def login_2fa():
        tok = session.get("pending_tok")
        held = datakey.take_pending(tok)
        if not held:
            session.clear()
            return redirect(url_for("login"))
        if request.method == "POST":

            if not app.config["take_turn"]():
                return app.config["busy_saving"], 503
            held = datakey.take_pending(tok)
            if not held:
                session.clear()
                return redirect(url_for("login"))
        key, ctx = held
        err = False
        if request.method == "POST":
            code = request.form.get("code", "").strip()
            ip = request.remote_addr
            if th.ip_blocked(ip, known()):
                datakey.drop_pending(tok)
                session.clear()
                return redirect(url_for("login"))
            if cth.wait():
                return render_template("auth_2fa.html", err="slow", wait=wait_words(cth.wait()))
            con = dbmod.connect(key=key)
            try:
                cols = dbmod.columns(con, "users")
                u = con.execute("SELECT id, totp_secret, recovery, totp_last FROM users WHERE email=?" if "totp_last" in cols
                                else "SELECT id, totp_secret, recovery, 0 FROM users WHERE email=?", (ctx.get("email", ""),)).fetchone()

                def set_rec(h):
                    con.execute("UPDATE users SET recovery=? WHERE id=?", (json.dumps(h), u[0]))
                    con.commit()

                def set_last(st):
                    if "totp_last" in cols:
                        con.execute("UPDATE users SET totp_last=? WHERE id=?", (st, u[0]))
                        con.commit()
                ok = bool(u) and _check_code(u, code, set_rec, u[3] or 0, set_last)
                used_ = bool(u) and not ok and totp_just_used(u[1], code, u[3] or 0)
            finally:
                con.close()
            if ok:
                cth.ok()
                datakey.drop_pending(tok)
                _remember_owner_email(key, ctx.get("email", ""))
                unlocked_now = not datakey.is_unlocked()
                if unlocked_now:
                    datakey.set_unlocked(key)
                    on_unlock()
                nxt, remember = session.get("next"), session.get("remember")
                weak_ = ctx.get("weak") or name_in_password(ctx.get("letters"), _studio_name())
                ctx.pop("letters", None)
                r = sign_in(u[0], remember, nxt)
                if weak_ or cth.must_change():
                    session["pw_change"] = "code" if cth.must_change() else 1
                    r = redirect(url_for("security", _anchor="password"))
                try:
                    new_ = knownbrowser.issue(request.cookies.get(knownbrowser.COOKIE))
                    if new_:
                        knownbrowser.set_cookie(r, new_)
                except OSError:
                    app.logger.warning("known browser not remembered", exc_info=True)
                try:
                    audit(("Signed in and unlocked the data" if unlocked_now else "Signed in") + f" from {ip}")
                except Exception:
                    pass
                return r
            fail(ip, "two-factor code")
            if cth.fail():
                _code_notice(len(cth.fails))
            err = "used" if used_ else True
        return render_template("auth_2fa.html", err=err)

    def _code_notice(n):

        text = code_notice_text(n)
        t_ = send_code_notice(n, log=app.logger, background=True)
        if t_ is not None:
            app.config["code_notice_thread"] = t_
        if datakey.is_unlocked():
            try:
                audit("Security: " + text)
            except Exception:
                pass

    @app.post("/logout", endpoint="logout")
    def logout():
        datakey.drop_pending(session.get("pending_tok"))
        SESSIONS.pop(session.get("sid"), None)
        LAST_SEEN.pop(session.get("sid"), None)
        session.clear()
        return redirect(url_for("login"))

    @app.route("/unlock/master", methods=["GET", "POST"], endpoint="unlock_master")
    def unlock_master():
        if not datakey.exists():
            return redirect(url_for("login"))
        err = None
        netsec.recovery_code()
        if request.method == "POST":
            f = request.form
            pw = f.get("password", "")

            key = None
            known_ = known()
            with th.one_try(request.remote_addr, known_) as err:
                if err:
                    err = "slow"
                elif not netsec.recovery_ok(f.get("code", "")):
                    fail(request.remote_addr, "recovery code")
                    err = "slow" if th.ip_blocked(request.remote_addr, known_) else "code"

            if not err and not app.config["take_turn"]():
                return app.config["busy_saving"], 503
            if not err and th.ip_blocked(request.remote_addr, known()):
                err = "slow"
            if not err:
                try:
                    key = datakey.unwrap_master(f.get("secret", ""))
                except ValueError as e:
                    fail(request.remote_addr, "master key")
                    err, key = ("slow" if th.ip_blocked(request.remote_addr, known()) else str(e)), None
                if key and pw != f.get("password2", ""):
                    err, key = "password", None
                elif key:

                    err = password_problem(pw, _owner_email() or _owner_email_with(key), _studio_name(key))
                    key = None if err else key
                if key:
                    netsec.forget_recovery_code()
                    datakey.rewrap_password(pw, key)
                    cth.changed_password()
                    datakey.drop_all_pending()
                    for u_ in list(set(SESSIONS.values())):
                        end_sessions(u_)
                    if not datakey.is_unlocked():
                        datakey.set_unlocked(key)
                        on_unlock()
                    con = connect()
                    try:
                        uid = con.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()[0]
                    finally:
                        con.close()
                    _remember_owner_email(key, None)
                    r = sign_in(uid)
                    audit("Unlocked with the master key, set a new password, and signed out every other device")
                    _cred_changed()
                    return r
        return _no_store(app, render_template("auth_master_unlock.html", err=err, min_pw=MIN_PASSWORD,
                                              suggestion=suggest_password() if request.args.get("suggest") else "",
                                              suggest_words=suggest_password()))

    def _put(con, k, v):
        con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))

    def _today():
        return (app.config.get("today") or date.today)()

    @app.route("/security/master-key", methods=["GET", "POST"], endpoint="master_key_check")
    def master_key_check():

        result = None
        if request.method == "POST":
            ip_ = request.remote_addr or ""
            if kth.ip_blocked(ip_):
                result = "slow"
            elif master_key_opens(request.form.get("secret", "")):
                con = connect()
                try:
                    _put(con, "master_checked", _today().isoformat())
                    con.execute("DELETE FROM settings WHERE key='master_check_later'")
                    con.commit()
                finally:
                    con.close()
                audit("Checked the master key")
                result = "ok"
            else:
                kth.fail(ip_, "master key check")
                result = "slow" if kth.ip_blocked(ip_) else "wrong"
        con = connect()
        try:
            last = (con.execute("SELECT value FROM settings WHERE key='master_checked'").fetchone() or ("",))[0]
        finally:
            con.close()
        wait = kth.wait_text(request.remote_addr or "") if result == "slow" else ""
        return _no_store(app, render_template("master_key_check.html", result=result, last=_day(last), wait=wait))

    @app.post("/security/master-key/later", endpoint="master_key_later")
    def master_key_later():
        con = connect()
        try:
            _put(con, "master_check_later", (_today() + timedelta(days=MASTER_LATER_DAYS)).isoformat())
            con.commit()
        finally:
            con.close()
        back_ = request.form.get("back") or ""
        return redirect(back_ if back_ == "/alerts" else url_for("home"))

    def _cred_changed():

        try:
            fn = app.config.get("credential_changed")
            if fn:
                fn()
        except Exception:
            app.logger.warning("sign-in change notice not noted", exc_info=True)

    def _second_factor_ok(uid, code):

        if not code or cth.wait():
            return False
        ok = _second_factor_check(uid, code)
        if ok:
            cth.ok()
        elif cth.fail():
            _code_notice(len(cth.fails))
        return ok

    def _second_factor_check(uid, code):
        con = connect()
        try:
            cols = dbmod.columns(con, "users")
            u = con.execute("SELECT id, totp_secret, recovery, " + (dbmod.ident("totp_last") if "totp_last" in cols
                                                                     else "0") + " FROM users WHERE id=?", (uid,)).fetchone()

            def set_rec(h):
                con.execute("UPDATE users SET recovery=? WHERE id=?", (json.dumps(h), uid))
                con.commit()

            def set_last(st):
                if "totp_last" in cols:
                    con.execute("UPDATE users SET totp_last=? WHERE id=?", (st, uid))
                    con.commit()
            return bool(u) and _check_code(u, code, set_rec, u[3] or 0, set_last)
        finally:
            con.close()

    app.config["second_factor_ok"] = _second_factor_ok

    def _second_factor_just_used(uid, code):

        con = connect()
        try:
            cols = dbmod.columns(con, "users")
            if "totp_last" not in cols:
                return False
            u = con.execute("SELECT totp_secret, totp_last FROM users WHERE id=?", (uid,)).fetchone()
            return bool(u) and totp_just_used(u[0], code, u[1] or 0)
        except Exception:
            return False
        finally:
            con.close()

    app.config["second_factor_just_used"] = _second_factor_just_used
    app.config["second_factor_wait"] = lambda: code_wait_words(cth)

    @app.route("/security/new-master-key", methods=["GET", "POST"], endpoint="new_master_key")
    def new_master_key():

        _newkey_purge()
        tok = session.get("newkey_tok", "")
        st = NEWKEY.get(tok)
        if not st or time.time() - st["at"] > NEWKEY_TTL or st["uid"] != session.get("uid") or st["sid"] != session.get("sid"):
            if st and time.time() - st["at"] > NEWKEY_TTL:
                NEWKEY.pop(tok, None)
            session.pop("newkey_tok", None)
            session["notice"] = "That new master key wasn't confirmed in time, so nothing changed. The old one still works."
            return redirect(url_for("security") + "#master-key")
        if request.method == "POST":
            if not keyconfirm.matches(st["want"], keyconfirm.form_value(request.form)):
                return _no_store(app, render_template("auth_setup_key.html", secret=st["secret"], err=True, replacing=True,
                                                      qr=keyconfirm.qr_svg(st["secret"])))
            from vault import web as VW
            NEWKEY.pop(tok, None)
            session.pop("newkey_tok", None)
            old_ = st.get("old") or ""
            if not old_:

                now_ = _now()
                with MASTER_LOCK:
                    con = connect()
                    try:
                        if master_pending(con):
                            session["notice"] = ("A new master key is already waiting to take effect, so this one was "
                                                 "not kept. Cancel the waiting one first to ask for a different one.")
                            return redirect(url_for("security") + "#master-pending")
                        due_ = now_ + MASTER_WAIT
                        utc_ = now_.astimezone(timezone.utc)
                        _put(con, MASTER_PENDING, json.dumps(dict(
                            pub=st["pub"], asked=utc_.isoformat(timespec="seconds"),
                            due=(utc_ + MASTER_WAIT).isoformat(timespec="seconds"))))
                        con.commit()
                    finally:
                        con.close()
                audit(f"Asked for a new master key in place of a lost one; it takes effect on {when_text(due_)} "
                      "unless canceled")
                session["notice"] = (f"Your new master key takes effect on {when_text(due_)}. Until then the current "
                                     "key keeps working, and any signed-in device can cancel the new one here. When "
                                     "it takes effect, every device is signed out, this one too. Keep the new key "
                                     "safe: it won't be shown again.")
                return redirect(url_for("security") + "#master-pending")

            with MASTER_LOCK:
                try:
                    moved_ = VW.replace_with_old(connect, old_, st["pub"])
                except Exception:
                    app.logger.warning("new master key with the old one refused", exc_info=True)
                    session["notice"] = ("The old master key didn't open every sealed session, so nothing was changed. "
                                         "The old key still works.")
                    return redirect(url_for("security") + "#master-key")
                con = connect()
                try:
                    _put(con, "master_checked", _today().isoformat())

                    had_pending_ = con.execute("DELETE FROM settings WHERE key=?", (MASTER_PENDING,)).rowcount
                    con.execute("DELETE FROM settings WHERE key='master_check_later'")

                    _put(con, ROTATE_DUE, _today().isoformat())
                    con.commit()
                finally:
                    con.close()
            end_sessions(session["uid"], keep=session.get("sid"))
            _cred_changed()
            audit("Replaced the master key, the old one given (every device signed out); "
                  f"{moved_} sealed session key{'s' if moved_ != 1 else ''} moved to the new key" +
                  ("; the new key that was waiting is canceled" if had_pending_ else ""))
            VW.after_new_master(app, connect, old=old_)
            session["notice"] = ("New master key in place: sealed sessions and photos move to it. Your password "
                                 "still works; other devices are signed out. The old key still opens backups made "
                                 "before now, and through them your data today, until you rotate the data key: "
                                 "the steps are below.")
            return redirect(url_for("security") + "#master-key")
        return _no_store(app, render_template("auth_setup_key.html", secret=st["secret"], err=False, replacing=True,
                                              qr=keyconfirm.qr_svg(st["secret"])))

    @app.post("/security/master-key/cancel", endpoint="master_pending_cancel")
    def master_pending_cancel():

        with MASTER_LOCK:
            con = connect()
            try:
                p = master_pending(con)
                if p:
                    con.execute("DELETE FROM settings WHERE key=?", (MASTER_PENDING,))
                    con.commit()
            finally:
                con.close()
        if p:
            audit(f"Canceled the new master key that was to take effect on {p['when']}")
            session["notice"] = "Canceled. The new master key won't take effect; the current one stays in use."
        else:
            session["notice"] = "No new master key is waiting. The current one is in use."
        return redirect(_safe_next(request.form.get("back")) or url_for("security") + "#master-key")

    @app.route("/security", methods=["GET", "POST"], endpoint="security")
    def security():
        _newkey_purge()
        msg = err = None
        codes = None
        fresh_ = False
        if request.method == "POST":
            f = request.form
            cur = f.get("current", "")
            act = f.get("act")
            busy = False
            ip_ = request.remote_addr or ""
            if th.ip_blocked(ip_, known()):
                ok, blocked_ = False, True
            else:
                blocked_ = False
                try:
                    ok = hmac.compare_digest(unwrap_password_limited(cur, wait=OWNER_WAIT) or b"", datakey.dk() or b"")
                except Busy:
                    ok, busy = False, True
                except ValueError:
                    ok = False
                if not ok and not busy:
                    fail(ip_, "current password on Security")
            if not ok:
                err = ("Too many wrong passwords. Try again later." if blocked_ else
                       "Busy checking other sign-ins. Try again in a moment." if busy else
                       "That password isn't right." if cur.strip() else "Your current password, please.")
            elif act == "password":
                pw = f.get("password", "")
                problem_ = password_problem(pw, _owner_email(), _studio_name())
                if pw != f.get("password2", ""):
                    err = "The two new passwords don't match."
                elif problem_:
                    err = problem_
                else:
                    datakey.rewrap_password(pw)
                    session.pop("pw_change", None)
                    cth.changed_password()
                    datakey.drop_all_pending()
                    end_sessions(session["uid"], keep=session.get("sid"))
                    fresh_ = True
                    audit("Changed the password (every device signed out)")
                    _cred_changed()
                    msg = "Password changed. Other devices are signed out."
            elif act == "codes":
                codes, hashes = new_recovery_codes()
                con = connect()
                try:
                    con.execute("UPDATE users SET recovery=? WHERE id=?", (json.dumps(hashes), session["uid"]))
                    con.commit()
                finally:
                    con.close()
                datakey.drop_all_pending()
                end_sessions(session["uid"], keep=session.get("sid"))
                audit("Made new recovery codes (the old ones no longer work; other devices signed out)")
                _cred_changed()
            elif act == "newmaster":

                old_ = f.get("old_master", "").strip()
                old_ok = True
                if old_:
                    try:
                        old_ok = hmac.compare_digest(datakey.unwrap_master(old_) or b"", datakey.dk() or b"")
                    except ValueError:
                        old_ok = False
                con = connect()
                try:
                    waiting_ = master_pending(con)
                finally:
                    con.close()
                if not old_ok:
                    th.fail(ip_, "old master key on Security")
                    err = ("That isn't the master key in use now, so nothing was changed. If it's lost, leave that box "
                           "empty.")
                elif waiting_ and not old_:
                    err = (f"A new master key is already waiting to take effect on {waiting_['when']}, so nothing was "
                           "changed. Cancel it first to ask for a different one.")
                elif code_wait_words(cth):
                    err = code_wait_words(cth) + " Nothing was changed."
                elif not _second_factor_ok(session["uid"], f.get("code", "").strip()):
                    th.fail(ip_, "two-factor code on Security")
                    err = "That two-factor code didn't work. Nothing was changed."
                else:
                    from vault import keys as K
                    secret_, pub_ = K.generate_master()
                    tok_ = secrets.token_urlsafe(16)
                    NEWKEY.clear()
                    NEWKEY[tok_] = dict(secret=secret_, pub=pub_, want=keyconfirm.fingerprint(secret_),
                                        at=time.time(),
                                        uid=session["uid"], sid=session.get("sid"), old=old_)
                    session["newkey_tok"] = tok_
                    return redirect(url_for("new_master_key"))
            elif act == "others":
                datakey.drop_all_pending()
                end_sessions(session["uid"], keep=session.get("sid"))
                fresh_ = True
                audit("Signed out every other device")
                msg = "Every other device is signed out."
        con = connect()
        try:
            left = len(json.loads(con.execute("SELECT recovery FROM users WHERE id=?", (session["uid"],)).fetchone()[0] or "[]"))
            ntfy = dict(con.execute("SELECT key, value FROM settings WHERE key IN ('ntfy_server','ntfy_topic','ntfy_token')").fetchall())
            rotate_due = (con.execute("SELECT value FROM settings WHERE key=?", (ROTATE_DUE,)).fetchone() or [""])[0]
            rotate_why = (con.execute("SELECT value FROM settings WHERE key='rotate_why'").fetchone() or [""])[0]
            pending_ = master_pending(con)
        finally:
            con.close()
        import pqupgrade

        upgrade_link = not session.get("pw_change") and pqupgrade.link_wanted(connect)
        r = _no_store(app, render_template("auth_security.html", msg=msg, err=err, codes=codes, left=left,
                                           rotate_due=rotate_due, rotate_why=rotate_why, upgrade_link=upgrade_link, master_pending=pending_,
                                           ntfy=ntfy if ntfy.get("ntfy_server") and ntfy.get("ntfy_topic") else None,
                                           min_pw=MIN_PASSWORD,
                                           must_change=(CODES_SENTENCE if session.get("pw_change") == "code" else
                                                        WEAK_SENTENCE if session.get("pw_change") else ""),
                                           suggestion=suggest_password(_owner_email(), _studio_name())
                                           if request.args.get("suggest") else "",
                                           suggest_words=suggest_password(_owner_email(), _studio_name())))
        if fresh_:

            try:
                new_ = knownbrowser.issue()
                if new_:
                    knownbrowser.set_cookie(r, new_)
            except OSError:
                app.logger.warning("known browser not remembered", exc_info=True)
        return r

def _no_store(app, html):
    r = app.make_response(html)
    r.headers["Cache-Control"] = "no-store"
    r.headers["Referrer-Policy"] = "same-origin"
    return r

def _came_from():

    from urllib.parse import urlsplit
    ref = request.headers.get("Referer") or ""
    try:
        u = urlsplit(ref)
    except ValueError:
        return None
    if u.scheme not in ("https", "http") or u.netloc.lower() != (request.host or "").lower():
        return None
    return _safe_next(u.path or "/")

def _safe_next(n):

    from urllib.parse import urlsplit
    if not n or not n.startswith("/") or any(ord(c) < 33 or c == "\\" for c in n[:3]) or n.startswith("//"):
        return None
    if any(ord(c) < 32 or ord(c) == 127 for c in n) or "\\" in n:
        return None
    u = urlsplit(n)
    return n if not u.scheme and not u.netloc else None

def _qr(data):
    import segno
    return segno.make(data, error="m").svg_inline(scale=5, border=2, dark="#000", light="#fff", omitsize=True)

