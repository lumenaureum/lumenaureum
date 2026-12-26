import base64
import hashlib
import json
import re
import secrets
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

from latens_arca import linkfiles, signata
from latens_arca.passphrase import WORDS as WORD_LIST

ID_RE = re.compile(r"[a-z][a-z0-9_]{0,39}")
HOST_RE = re.compile(r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*")
PATH_RE = re.compile(r"/([A-Za-z0-9._~-]+/){0,8}")
SCRIPT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}\.php")
CONTACT_RE = re.compile(r"[A-Za-z0-9._+-]{1,64}@[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63}){1,4}")
LINK_ID_RE = re.compile(r"[a-z]-[A-Za-z0-9_-]{23}")
LINK_KEY_RE = re.compile(r"[A-Za-z0-9_-]{43}")
GEN_RE = re.compile(r"[1-9][0-9]{0,8}")
PORTS = (None, 443)
HOST_PORT = None
MAX_LINK = 2000
MAX_SELLERS = 20

INFO = b"lumen-aureum seller code v1\x00"
WORDS = 5
SEED_LEN = 64
SEALED_NAME = "manifest.bin"
MAX_PAGE = 2 * 1024 * 1024
DEADLINE = 30
MAX_WORK_BITS = 22
USER_AGENT = "LumenAureum"
TEXT_MAX = 4000
BIDI = "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
NOTES_MAX = 300
MAX_THREAD = 500

EVERY = 30 * 60
REFUSED_WAIT = timedelta(days=1)
FAILED_WAIT = timedelta(hours=2)

LINK = "seller_link_"
STATE = "seller_state_"
PENDING = "seller_pending_"
SELLER_OF = "plugin_seller_"
FILE_RE = re.compile(r"[0-9a-f]{24}\.bin")
MAX_PLUGINS = 100
NOT_ON_PAGE = "That version isn't on the seller's page any more, so nothing was added. Check your Today page again later."
NOT_NAMED = "That file isn't the plugin and version the seller's page names, so it wasn't added."

class NotOpened(Exception):

    def __init__(self, words, refused=False):
        super().__init__(words)
        self.words, self.refused = words, refused

def entry_ok(e):

    import plugin_install as P
    base = {"id", "name", "host", "path", "script", "key"}
    if not isinstance(e, dict) or not base <= set(e) <= base | {"order", "contact"}:
        return False
    if "contact" in e and not (isinstance(e["contact"], str) and CONTACT_RE.fullmatch(e["contact"])):
        return False
    if "order" in e and not (isinstance(e["order"], str) and SCRIPT_RE.fullmatch(e["order"])):
        return False
    ok = (isinstance(e["id"], str) and ID_RE.fullmatch(e["id"]) and isinstance(e["name"], str)
          and 0 < len(e["name"].strip()) <= 80 and all(ch >= " " for ch in e["name"])
          and isinstance(e["host"], str) and HOST_RE.fullmatch(e["host"])
          and isinstance(e["path"], str) and PATH_RE.fullmatch(e["path"])
          and isinstance(e["script"], str) and SCRIPT_RE.fullmatch(e["script"]) and isinstance(e["key"], str))
    if not ok:
        return False
    try:
        _public(P.public_from_text(e["key"]))
    except ValueError:
        return False
    return True

def list_ok(v):
    if not isinstance(v, list) or len(v) > MAX_SELLERS or not all(entry_ok(e) for e in v):
        return False
    return len({e["id"] for e in v}) == len(v)

def entries(catalog):

    return {e["id"]: e for e in (catalog or {}).get("sellers") or []} if catalog else {}

def _public(raw):

    from cryptography.hazmat.primitives.asymmetric import ec
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP384R1(), bytes(raw))
    except (ValueError, TypeError):
        raise ValueError("not a P-384 key") from None

def _host_ascii(h):
    try:
        return h.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return ""

def parse_link(link, entry):

    if not isinstance(link, str) or not entry or not 0 < len(link) <= MAX_LINK:
        return None
    if any(not " " < ch < "\x7f" for ch in link) or "\\" in link:
        return None
    try:
        u = urllib.parse.urlsplit(link)
        port = u.port
    except ValueError:
        return None
    if u.scheme != "https" or u.username is not None or u.password is not None or "@" in u.netloc:
        return None
    if port not in PORTS or u.query or not u.fragment:
        return None
    if not u.hostname or _host_ascii(u.hostname) != entry["host"]:
        return None
    path = u.path or "/"
    if not path.startswith(entry["path"]) or ".." in path.split("/") or "." in path.split("/") or "//" in path:
        return None
    if not path.endswith("/"):
        return None
    parts = u.fragment.split("&")
    got = {}
    for part in parts:
        k, eq, v = part.partition("=")
        if not eq or k in got or k not in ("p", "k", "g"):
            return None
        got[k] = v
    if not (LINK_ID_RE.fullmatch(got.get("p", "")) and LINK_KEY_RE.fullmatch(got.get("k", ""))):
        return None
    if "g" in got and not GEN_RE.fullmatch(got["g"]):
        return None
    if len(base64.urlsafe_b64decode(got["k"] + "=")) != 32:
        return None
    netloc = entry["host"] + (f":{port}" if port not in (None, 443) else "")
    return dict(base=f"https://{netloc}{path}", id=got["p"], key=got["k"], gen=int(got.get("g", "1")))

def seller_for(link, catalog):

    for e in entries(catalog).values():
        p = parse_link(link, e)
        if p:
            return e, p
    return None, None

def page_link_words(link, catalog):

    try:
        u = urllib.parse.urlsplit((link or "").strip())
    except ValueError:
        return ""
    keys = {k for k, _eq, _v in (x.partition("=") for x in u.fragment.split("&"))} if u.fragment else set()
    host = _host_ascii(u.hostname or "")
    name = next((e["name"] for e in entries(catalog).values() if e["host"] == host and not u.query
                 and (u.path or "/").startswith(e["path"])), "")
    if not name and not (u.scheme.lower() == "https" and {"p", "k"} <= keys <= {"p", "k", "g"}):
        return ""
    where = name or (host if HOST_RE.fullmatch(host) else "the seller")
    return (f"That's your page at {where}, not a plugin, so nothing was added. To add the plugin, use the plugin's "
            "own link from your order email (or Copy link on that page).")

def code_words(studio_private, seller_public_raw, link_id, gen=1, words=None):

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    if not LINK_ID_RE.fullmatch(link_id or "") or not isinstance(gen, int) or not GEN_RE.fullmatch(str(gen)):
        raise ValueError("not a link ID or generation")
    if not isinstance(studio_private.curve, ec.SECP384R1):
        raise ValueError("not a P-384 studio key")
    z = studio_private.exchange(ec.ECDH(), _public(seller_public_raw))
    seed = HKDF(algorithm=hashes.SHA384(), length=SEED_LEN, salt=None,
                info=INFO + link_id.encode("ascii") + b"\x00" + str(gen).encode("ascii")).derive(z)
    return pick_words(seed, words or WORD_LIST)

def pick_words(seed, words, n=WORDS):

    limit = 65536 - 65536 % len(words)
    out = []
    for i in range(0, len(seed) - 1, 2):
        v = int.from_bytes(seed[i:i + 2], "big")
        if v < limit:
            out.append(words[v % len(words)])
            if len(out) == n:
                return " ".join(out)
    raise ValueError("the seed ran out")

def page_key(link_key, link_id, words):

    return linkfiles.derive_key(linkfiles.key_bytes(link_key), link_id, words)

def proof_of(key):
    return hashlib.sha256(key).hexdigest()[:32]

def page_address(entry, parsed):

    q = urllib.parse.urlencode({"p": parsed["id"], "f": SEALED_NAME})
    return urllib.parse.urljoin(parsed["base"], entry["script"]) + "?" + q

def work(proof, bits, hour, deadline=None):

    pre = hashlib.sha256(b"lumen-aureum gate work\0" + proof.encode() + b"\0" + str(hour).encode()).digest()
    full, rest = divmod(bits, 8)
    n = 0
    while True:
        nonce = n.to_bytes(8, "big")
        h = hashlib.sha256(pre + nonce).digest()
        if h[:full] == b"\0" * full and (rest == 0 or h[full] >> (8 - rest) == 0):
            return f"{hour}-{nonce.hex()}"
        n += 1
        if deadline and n % 4096 == 0 and time.monotonic() > deadline:
            raise NotOpened("the seller's page is busy")

def fetch(entry, parsed, key, deadline=None):

    import calsend
    import plugin_install as P
    url = page_address(entry, parsed)
    proof = proof_of(key)
    deadline = deadline or time.monotonic() + DEADLINE
    hdrs = {"User-Agent": USER_AGENT, "Accept": "*/*", "X-Proof": proof}
    for _ in range(2):
        try:
            st, hd, body = calsend.fetch("GET", url, headers=hdrs, max_body=MAX_PAGE, deadline=deadline,
                                         too_big="it was larger than a page of messages can be",
                                         peer_ok=P.LINK_PEER_OK or calsend.not_this_machine)
        except calsend.SendError as e:
            raise NotOpened(f"the seller's page couldn't be reached: {e.words}") from None
        except ValueError:
            raise NotOpened("the seller's page address isn't complete") from None
        if st == 200:
            return body
        if st == 429 and "X-Work" not in hdrs:
            m = re.fullmatch(r"(\d{1,2}) (\d{1,12})", (hd.get("x-work") or "").strip())
            if m and int(m.group(1)) <= MAX_WORK_BITS:
                hdrs["X-Work"] = work(proof, int(m.group(1)), int(m.group(2)), deadline)
                continue
        if st in (301, 302, 303, 307, 308):
            raise NotOpened("the seller's page didn't open with this studio's code", refused=True)
        raise NotOpened("the seller's page answered with an error")
    raise NotOpened("the seller's page is busy")

def open_page(key, blob):

    from cryptography.exceptions import InvalidTag
    try:
        data = json.loads(linkfiles.open_file(key, "manifest.bin", blob).decode("utf-8"))
    except (InvalidTag, UnicodeDecodeError, ValueError, RecursionError):
        raise NotOpened("the seller's page couldn't be opened") from None
    if not isinstance(data, dict):
        raise NotOpened("the seller's page couldn't be opened")
    return data

def plugins_of(page):

    import plugin_install as P
    out = {}
    for x in (page.get("plugins") if isinstance(page.get("plugins"), list) else [])[:MAX_PLUGINS]:
        if not isinstance(x, dict):
            continue
        name, title, ver, f = x.get("name"), x.get("title"), x.get("version"), x.get("file")
        if (isinstance(name, str) and P.NAME_RE.fullmatch(name) and isinstance(title, str)
                and 0 < len(title.strip()) <= 80 and all(ch >= " " for ch in title) and isinstance(ver, str)
                and P.VERSION_RE.fullmatch(ver) and isinstance(f, str) and FILE_RE.fullmatch(f)):
            if name not in out or P.newer(ver, out[name]["version"]):
                out[name] = dict(name=name, title=title.strip(), version=ver, file=f, notes=notes_of(x.get("notes")))
                note = x.get("note") if isinstance(x.get("note"), dict) else {}
                said = [notes_of(ln) for ln in (note.get("lines") if isinstance(note.get("lines"), list) else [])[:3]]
                if any(said):
                    out[name]["note"] = [ln for ln in said if ln]
    return [out[n] for n in sorted(out)]

def notes_of(v):

    if not isinstance(v, str):
        return ""
    t = " ".join("".join(ch if ch in "\t\n\r" or (ch >= " " and not "\x7f" <= ch <= "\x9f" and ch not in BIDI)
                         else "" for ch in v[:4 * NOTES_MAX]).split())
    return t if len(t) <= NOTES_MAX else t[:NOTES_MAX - 3].rstrip() + "..."

def thread_of(page):

    out = []
    for m in (page.get("thread") if isinstance(page.get("thread"), list) else [])[:MAX_THREAD]:
        if not isinstance(m, dict) or m.get("who") not in ("you", "us"):
            continue
        at, text = m.get("at"), m.get("text")
        if not (isinstance(at, str) and 0 < len(at) <= 40 and isinstance(text, str) and 0 < len(text) <= TEXT_MAX):
            continue
        h = hashlib.sha256(at.encode() + b"\0" + text.encode()).hexdigest()[:32]
        out.append(dict(who="you" if m["who"] == "you" else "seller", at=at, text=text, h=h))
    return out

def _get(con, key):
    r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else ""

def _put(con, key, value):
    con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value))

def _json(con, key):
    try:
        v = json.loads(_get(con, key) or "{}")
    except ValueError:
        v = {}
    return v if isinstance(v, dict) else {}

def now_iso(now=None):
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")

def keep_link(con, catalog, link, plugin, now=None, vouched=False):

    e, p = seller_for(link, catalog)
    if not e:
        return ""
    old = _json(con, LINK + e["id"])
    if old.get("link") and old["link"] != link and not vouched:
        return ""
    _put(con, LINK + e["id"], json.dumps(dict(link=link, plugin=plugin, added=now_iso(now))))
    if old.get("link") != link:

        st = _json(con, STATE + e["id"])
        st.update(next="", error="")
        _put(con, STATE + e["id"], json.dumps(st))
    return e["id"]

def kept_links(con):

    out = {}
    for k, v in con.execute("SELECT key, value FROM settings WHERE key LIKE 'seller\\_link\\_%' ESCAPE '\\'"):
        try:
            r = json.loads(v)
            if isinstance(r, dict) and isinstance(r.get("link"), str):
                out[k[len(LINK):]] = r
        except ValueError:
            continue
    return out

def state(con, sid):
    st = _json(con, STATE + sid)
    for k, d in (("thread", []), ("seen", []), ("unread", []), ("plugins", [])):
        if not isinstance(st.get(k), list):
            st[k] = d
    return st

def unread(con, catalog):

    names = {i: e["name"] for i, e in entries(catalog).items()}
    out = []
    for sid in sorted(kept_links(con)):
        n = len(state(con, sid)["unread"])
        if n and sid in names:
            out.append(dict(id=sid, name=names[sid], count=n))
    return out

def mark_read(con, sid, only=None):

    st = state(con, sid)
    left = [h for h in st["unread"] if only is not None and h not in only]
    if left != st["unread"]:
        st["unread"] = left
        _put(con, STATE + sid, json.dumps(st))
        return True
    return False

def mark_plugin(con, name, sid):

    _put(con, SELLER_OF + name, sid)

def plugins_from(con, sid):

    import plugin_install as P
    names = [k[len(SELLER_OF):] for k, v in con.execute(
        "SELECT key, value FROM settings WHERE key LIKE 'plugin\\_seller\\_%' ESCAPE '\\'") if v == sid]
    return sorted(n for n in names if con.execute("SELECT 1 FROM settings WHERE key=?", (P.SETTING + n,)).fetchone())

def set_pending(con, name, link, title, now=None, vouched=False):

    _put(con, PENDING + name, json.dumps(dict(link=link, title=title, asked="", added=now_iso(now),
                                              vouched=bool(vouched))))

def pending(con):

    import plugin_install as P
    out = {}
    for k, v in con.execute("SELECT key, value FROM settings WHERE key LIKE 'seller\\_pending\\_%' ESCAPE '\\'").fetchall():
        name = k[len(PENDING):]
        try:
            r = json.loads(v)
        except ValueError:
            continue
        if isinstance(r, dict) and isinstance(r.get("link"), str) and con.execute(
                "SELECT 1 FROM settings WHERE key=?", (P.SETTING + name,)).fetchone():
            out[name] = dict(r, host=link_host(r["link"]))
    return out

def link_host(link):

    from urllib.parse import urlsplit
    try:
        h = (urlsplit(link).hostname or "").rstrip(".")
    except ValueError:
        h = ""
    h = h.lower()
    return h if HOST_RE.fullmatch(h) else "a web address"

def not_now(con):

    n = 0
    for name, r in pending(con).items():
        if not r.get("asked"):
            _put(con, PENDING + name, json.dumps(dict(r, asked="later")))
            n += 1
    return n

def connect_pending(con, catalog, now=None):

    done, dropped = [], []
    for name, r in pending(con).items():
        sid = keep_link(con, catalog, r["link"], name, now, vouched=r.get("vouched") is True)
        con.execute("DELETE FROM settings WHERE key=?", (PENDING + name,))
        if sid:
            mark_plugin(con, name, sid)
            done.append((r.get("title") or name, entries(catalog)[sid]["name"]))
        else:
            dropped.append(r.get("title") or name)
    return done, dropped

def after_remove(con, name):

    sid = _get(con, SELLER_OF + name)
    con.execute("DELETE FROM settings WHERE key IN (?, ?)", (SELLER_OF + name, PENDING + name))
    if not sid or plugins_from(con, sid):
        return ""
    con.execute("DELETE FROM settings WHERE key IN (?, ?)", (LINK + sid, STATE + sid))
    return sid

def plugin_note(con, name):

    sid = _get(con, SELLER_OF + name)
    if not sid or sid not in kept_links(con):
        return []
    got = next((x.get("note") for x in state(con, sid)["plugins"] if isinstance(x, dict) and x.get("name") == name), None)
    return [ln for ln in got if isinstance(ln, str)] if isinstance(got, list) else []

def updates(con, catalog):

    import plugin_install as P
    have = {n: ((r.get("manifest") or {}).get("version") or "") for n, r in P.stored(con).items()}
    out = []
    for sid in sorted(kept_links(con)):
        if sid not in entries(catalog):
            continue
        mine = set(plugins_from(con, sid))
        for x in state(con, sid)["plugins"]:
            if not isinstance(x, dict) or x.get("name") not in mine or not have.get(x["name"]):
                continue
            if P.VERSION_RE.fullmatch(have[x["name"]]) and P.newer(x["version"], have[x["name"]]):
                out.append(dict(seller=sid, name=x["name"], title=x["title"], version=x["version"],
                                have=have[x["name"]], notes=notes_of(x.get("notes"))))
    return out

def fetch_update(con, catalog, sid, name, keys, taken=(), extra=None):

    import plugin_install as P
    x = next((u for u in updates(con, catalog) if u["seller"] == sid and u["name"] == name), None)
    e = entries(catalog).get(sid)
    r = kept_links(con).get(sid)
    p = parse_link(r["link"], e) if (x and e and r) else None
    if not p:
        raise P.Refused(NOT_ON_PAGE)
    f = next(y["file"] for y in state(con, sid)["plugins"] if y["name"] == name and y["version"] == x["version"])
    url = urllib.parse.urljoin(p["base"], e["script"]) + "?" + urllib.parse.urlencode({"p": p["id"], "f": f})
    _final, raw = P._get(url, P.max_sealed(), time.monotonic() + P.DEADLINE, what="The update",
                         nothing="Nothing was added.")
    if not P.is_sealed(raw):
        raise P.Refused(NOT_NAMED)
    m, data, files = P.verify_any(raw, keys, taken, extra)
    if m["name"] != name or m["version"] != x["version"]:
        raise P.Refused(NOT_NAMED)
    return m, data, files

def due(st, now=None):
    now = now or datetime.now(timezone.utc)
    nxt = st.get("next") or ""
    try:
        return not nxt or datetime.strptime(nxt, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) <= now
    except ValueError:
        return True

def take(st, thread, added_iso, now=None):

    first = not st.get("checked")
    seen = set(st.get("seen") or [])
    unread_ = list(st.get("unread") or [])
    new = 0
    for m in thread:
        if m["who"] != "seller" or m["h"] in seen:
            continue
        seen.add(m["h"])
        if first and m["at"] < added_iso:
            continue
        unread_.append(m["h"])
        new += 1
    st.update(thread=thread, seen=sorted(seen), unread=[h for h in unread_ if any(m["h"] == h for m in thread)],
              checked=now_iso(now))
    return new

def studio_private(con):

    import studiokey
    pem = studiokey.current_pem(*studiokey.db_access(con), create=False)
    return studiokey.load(pem) if pem else None

def words_for(con, catalog, sid):

    import plugin_install as P
    e = entries(catalog).get(sid)
    r = kept_links(con).get(sid)
    k = studio_private(con)
    if not (e and r and k):
        return None
    p = parse_link(r["link"], e)
    if not p:
        return None
    return e, p, code_words(k, P.public_from_text(e["key"]), p["id"], p["gen"])

def check_one(con_get, con_put, catalog, sid, now=None):

    now = now or datetime.now(timezone.utc)
    con = con_get()
    try:
        st = state(con, sid)
        if not due(st, now):
            return None
        got = words_for(con, catalog, sid)
        added = kept_links(con).get(sid, {}).get("added", "")
    finally:
        con.close()
    if not got:
        return None
    e, p, words = got
    key = page_key(p["key"], p["id"], words)
    try:
        page = open_page(key, fetch(e, p, key))
        thread, listed, lics = thread_of(page), plugins_of(page), licenses_of(page)
        err, wait = "", timedelta(seconds=EVERY - 60)
    except NotOpened as x:
        thread, listed, lics, err, wait = None, None, [], x.words, REFUSED_WAIT if x.refused else FAILED_WAIT
    out = []

    def write(c):
        if not c.execute("SELECT 1 FROM settings WHERE key=?", (LINK + sid,)).fetchone():
            return
        s = state(c, sid)
        if thread is not None:
            out.append(take(s, thread, added, now))
            s["plugins"] = listed
            keep_licenses(c, lics)
        s.update(error=err, next=now_iso(now + wait))
        _put(c, STATE + sid, json.dumps(s))
    con_put(write)
    return out[0] if out else 0

def licenses_of(page):

    out = []
    for x in (page.get("licenses") if isinstance(page.get("licenses"), list) else [])[:MAX_PLUGINS]:
        r = x.get("record") if isinstance(x, dict) else None
        if isinstance(r, dict):
            out.append(r)
    return out

NOTE = "license_note_"

def keep_licenses(con, records):

    import plugin_license as L
    new = []
    for r in records:
        name = r.get("plugin") if isinstance(r.get("plugin"), str) else ""
        if not name:
            continue
        before = L.best(con, name)
        if L.keep(con, name, r):
            new.append(name)
            after = L.best(con, name)
            if after and after["kind"] != "trial" and (not before or before["kind"] == "trial"):
                _put(con, NOTE + name, "arrived")
    return new

ORDER_NAMES = "seller_order_names"

def keep_order_name(con, extra):

    lic, said = extra.get("license"), extra.get("orders")
    if not (isinstance(lic, dict) and isinstance(lic.get("order"), str) and lic["order"] and isinstance(said, list)
            and said and isinstance(said[0], str) and ORDER_NO_RE.fullmatch(said[0])):
        return
    m = _json(con, ORDER_NAMES)
    m[lic["order"]] = said[0]
    _put(con, ORDER_NAMES, json.dumps(dict(list(m.items())[-50:])))

def order_name(con, order):

    v = _json(con, ORDER_NAMES).get(order)
    return v if isinstance(v, str) and v else order

def notes(con):

    out = {}
    for k, v in con.execute("SELECT key, value FROM settings WHERE key LIKE 'license\\_note\\_%' ESCAPE '\\'"):
        out[k[len(NOTE):]] = v
    return out

PICKUP_INFO = b"lumen-aureum seller pickup v1"
PICKUP_DIR = "pickup/"

WAIT = "seller_wait_"

MAX_WAITS = 20
NOTE_INFO = b"lumen-aureum paid note v1\n"
NOTE_DIR = "notes/"
NOTE_SCRIPT = "note.php"
NUMBER_BYTES = 24

LOOK_FOR = 30 * 60
LOOK_GAP = 10
LOOK_DEADLINE = 8
WAIT_DAYS = 14
ORDER_NO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,59}")

def pickup_id(studio_private, seller_public_raw, plugin=""):

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    if not isinstance(studio_private.curve, ec.SECP384R1):
        raise ValueError("not a P-384 studio key")
    z = studio_private.exchange(ec.ECDH(), _public(seller_public_raw))
    return HKDF(algorithm=hashes.SHA384(), length=16, salt=None,
                info=PICKUP_INFO + (b"\x00" + plugin.encode("ascii") if plugin else b"")).derive(z).hex()

def _origin(entry):
    return f"https://{entry['host']}" + (f":{HOST_PORT}" if HOST_PORT else "")

def pickup_address(entry, pid):
    return f"{_origin(entry)}{entry['path']}{PICKUP_DIR}{pid}.bin"

def _rank(w):
    return 3 if w.get("found") else 2 if w.get("said") == "yes" else 1

def _old_wait(w):

    f = w.get("found") if isinstance(w.get("found"), dict) and isinstance(w["found"].get("name"), str) else None
    plugin, order = w.get("plugin") or "", w.get("order") or ""
    w = dict(w, old=True)
    if f and plugin and f["name"] != plugin:
        rest = {k: v for k, v in w.items() if k not in ("found", "order", "said")}
        return {f["name"]: dict(w, plugin=f["name"]), plugin: dict(rest, said="")}
    what = f["name"] if f else plugin or ("#" + order.upper() if order else "")
    return {what: dict(w, plugin="" if what[0] == "#" else what)} if what else {}

def waits(con):

    out, old = {}, []
    for k, v in con.execute("SELECT key, value FROM settings WHERE key LIKE 'seller\\_wait\\_%' ESCAPE '\\'"):
        try:
            r = json.loads(v)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        sid, _colon, what = k[len(WAIT):].partition(":")
        if what:
            out[sid, what] = r
        else:
            old += [((sid, w), x) for w, x in _old_wait(r).items()]
    for key, r in old:
        if key not in out or _rank(r) > _rank(out[key]):
            out[key] = r
    return out

def waits_at(con, sid):

    return {what: w for (s, what), w in waits(con).items() if s == sid}

def _changing(con, sid):

    ws = waits_at(con, sid)
    if con.execute("SELECT 1 FROM settings WHERE key=?", (WAIT + sid,)).fetchone():
        for what, w in ws.items():
            _keep_wait(con, sid, what, w)
        con.execute("DELETE FROM settings WHERE key=?", (WAIT + sid,))
    return ws

def _keep_wait(con, sid, what, w):
    _put(con, f"{WAIT}{sid}:{what}", json.dumps(w))

def end_wait(con, sid, what):
    _changing(con, sid)
    con.execute("DELETE FROM settings WHERE key=?", (f"{WAIT}{sid}:{what}",))

def what_of(plugin="", order=""):
    return plugin or "#" + order.upper()

def room(con, sid, what, now=None, clear=False):

    ws = waits_at(con, sid)
    if what in ws or len(ws) < MAX_WAITS:
        return True
    over = sorted((k for k, w in ws.items() if not w.get("found") and not looking(w, now)),
                  key=lambda k: (_rank(ws[k]), ws[k].get("until") or ""))
    if len(ws) - len(over) >= MAX_WAITS:
        return False
    for k in over[:len(ws) - MAX_WAITS + 1] if clear else ():
        end_wait(con, sid, k)
    return True

def start_waiting(con, sid, plugin="", order="", now=None, instead=""):

    now = now or datetime.now(timezone.utc)
    what = what_of(plugin, order)
    if instead and what_of(order=instead) != what:
        for k, w in _changing(con, sid).items():
            if (w.get("order") or "").upper() == instead.upper() and not w.get("found"):
                if w.get("plugin"):
                    _keep_wait(con, sid, k, dict(w, order="", said=""))
                else:
                    end_wait(con, sid, k)
    if not room(con, sid, what, now, clear=True):
        return False
    w = _changing(con, sid).get(what) or {}
    if plugin and "had" not in w:
        import plugin_license as L
        w["had"] = [x.get("id") for x in L.kept(con, plugin)]
    w.update(plugin=plugin, since=w.get("since") or now_iso(now), until=now_iso(now + timedelta(days=WAIT_DAYS)),
             next="", error="", stopped="")
    if order:
        w.update(order=order, said="yes")
    _keep_wait(con, sid, what, w)
    return True

def opened(con, sid, plugin, now=None):

    w = _changing(con, sid).get(plugin) or {}
    if w and not w.get("found") and not looking(w, now):
        end_wait(con, sid, plugin)
        w = {}
    if not start_waiting(con, sid, plugin=plugin, now=now):
        return ""
    was, w = w, waits_at(con, sid)[plugin]
    if was.get("said") != "yes":
        w["said"] = ""
        if was:
            w["was"] = was.get("said") or ""
    w["opened"] = (now or datetime.now(timezone.utc)).timestamp()
    if not w.get("number"):
        w["number"] = secrets.token_urlsafe(NUMBER_BYTES)
    _keep_wait(con, sid, plugin, w)
    return w["number"]

def look_open(w, now=None):

    now = now or datetime.now(timezone.utc)
    at = w.get("opened")
    return isinstance(at, (int, float)) and 0 <= now.timestamp() - at <= LOOK_FOR and w.get("said") != "yes" \
        and looking(w, now)

def may_look(con, sid, plugin, now=None):

    now = now or datetime.now(timezone.utc)
    ws = _changing(con, sid)
    if plugin not in ws or not look_open(ws[plugin], now):
        return False
    if any(isinstance(w.get("looked"), (int, float)) and 0 <= now.timestamp() - w["looked"] < LOOK_GAP
           for w in ws.values()):
        return False
    for what, w in ws.items():
        if look_open(w, now):
            _keep_wait(con, sid, what, dict(w, looked=now.timestamp()))
    return True

def unopened(con, sid, plugin):

    w = _changing(con, sid).get(plugin)
    if not w or w.get("said") or w.get("order") or w.get("found"):
        return
    if "was" in w:
        w["said"] = w.pop("was")
        _keep_wait(con, sid, plugin, w)
    else:
        end_wait(con, sid, plugin)

def say(con, sid, what, said):

    w = _changing(con, sid).get(what)
    if w is not None and said in ("", "yes", "no"):
        w["said"] = said
        _keep_wait(con, sid, what, w)

def sold_by(catalog, sid):

    return [x["name"] for x in (catalog or {}).get("plugins") or [] if x.get("price") == "paid" and x.get("seller") == sid]

def order_state(con, catalog, name, now=None):

    e = next((x for x in (catalog or {}).get("plugins") or [] if x.get("name") == name and x.get("price") == "paid"),
             None)
    out = dict(state="", seller=e["seller"] if e else "")
    if not e or out["seller"] not in entries(catalog):
        return out
    ws = waits_at(con, e["seller"])
    w = ws.get(name) or {}
    if w.get("found"):
        return dict(out, state="ready")
    paid = name if w.get("said") == "yes" or (w.get("order") and w.get("said") != "no") else ""
    if sold_by(catalog, e["seller"]) == [name]:
        paid = next((k for k, x in ws.items() if k[0] == "#" and not x.get("found")), paid)
    if paid:
        out.update(state="ordered", what=paid)
    if w:
        out["opened"] = looking(w, now)
        out["look"] = look_open(w, now) and not paid
    return out

def looking(w, now=None):

    now = now or datetime.now(timezone.utc)
    if w.get("found"):
        return False
    try:
        until = datetime.strptime(w.get("until") or "", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return now < until

def note_name(number):

    return hashlib.sha256(NOTE_INFO + number.encode("ascii")).hexdigest()[:32]

def get_note(entry, number, deadline=None):

    import calsend
    import plugin_install as P
    try:
        st, _hd, body = calsend.fetch("GET", f"{_origin(entry)}{entry['path']}{NOTE_DIR}{note_name(number)}",
                                      headers={"User-Agent": USER_AGENT, "Accept": "*/*"}, max_body=1024,
                                      deadline=deadline or time.monotonic() + DEADLINE, too_big="it was no note",
                                      peer_ok=P.LINK_PEER_OK or calsend.not_this_machine)
    except (calsend.SendError, ValueError):
        return False
    return st == 200 and not body

def drop_note(entry, number, deadline=None):

    import calsend
    import plugin_install as P
    try:
        calsend.fetch("POST", f"{_origin(entry)}{entry['path']}{NOTE_SCRIPT}", headers={"User-Agent": USER_AGENT,
                      "Accept": "*/*", "Content-Type": "application/x-www-form-urlencoded"},
                      body=urllib.parse.urlencode({"n": number, "done": "1"}).encode("ascii"), max_body=4096,
                      deadline=deadline or time.monotonic() + DEADLINE, too_big="the answer was larger than it should be",
                      peer_ok=P.LINK_PEER_OK or calsend.not_this_machine)
    except (calsend.SendError, ValueError):
        pass

def get_pickup(entry, pid, deadline=None):

    import calsend
    import plugin_install as P
    deadline = deadline or time.monotonic() + DEADLINE
    try:
        st, _hd, body = calsend.fetch("GET", pickup_address(entry, pid), headers={"User-Agent": USER_AGENT,
                                      "Accept": "*/*"}, max_body=P.max_sealed(), deadline=deadline,
                                      too_big="it was larger than a plugin can be",
                                      peer_ok=P.LINK_PEER_OK or calsend.not_this_machine)
    except calsend.SendError as e:
        raise NotOpened(f"the seller's host couldn't be reached: {e.words}") from None
    except ValueError:
        raise NotOpened("the seller's address isn't complete") from None
    if st in (403, 404, 410):
        return None
    if st != 200:
        raise NotOpened("the seller's host answered with an error")
    return body

def open_pickup(raw, keys, taken=()):

    import plugin_install as P
    if not P.is_sealed(raw):
        raise P.Refused(NOT_NAMED)
    extra = {}
    m, data, files = P.verify_any(raw, keys, taken, extra)
    return m, data, files, extra

def _orders_in(extra):

    lic = extra.get("license")
    said = [lic.get("order") if isinstance(lic, dict) else None] + list(extra.get("orders") or [])
    return {x.upper() for x in said if isinstance(x, str) and x}

def answers(con, w, m, extra, have):

    import plugin_install as P
    import plugin_license as L
    name, ver = m["name"], m["version"]
    lic = extra.get("license")
    if not isinstance(lic, dict):
        return ""
    by_number = (w.get("order") or "").upper() in _orders_in(extra)
    if w and w.get("plugin") != name and not by_number:
        return ""
    if not w and lic.get("kind") == "trial":
        return ""
    if not L.for_studio([lic], name, L.kids_of(con)):
        return ""
    if lic.get("id") in (w.get("had") or []):
        return ""
    if not any(x.get("id") == lic.get("id") for x in L.kept(con, name)):
        return "new"
    if not (have.get(name) and P.VERSION_RE.fullmatch(have[name]) and not P.newer(ver, have[name])):

        return "new" if by_number or "had" in w else ""
    best = L.best(con, name)
    return "here" if w and lic.get("kind") != "trial" and best and best["kind"] != "trial" else ""

def _answered(con, sid, m, extra, have):

    ws = waits_at(con, sid)
    got = [k for k, w in ws.items() if not w.get("found") and answers(con, w, m, extra, have)]
    return got or ([""] if m["name"] not in ws and answers(con, {}, m, extra, have) else [])

def _take_pickup(con, catalog, sid, m, extra, have, now):

    import plugin_install as P
    got = _answered(con, sid, m, extra, have)
    if not got:
        return ""
    name, ver = m["name"], m["version"]
    ws = _changing(con, sid)
    keep_licenses(con, [extra["license"]])
    keep_order_name(con, extra)
    for k in got:
        if k and k != name and ws[k].get("plugin"):
            _keep_wait(con, sid, k, dict(ws[k], order="", said=""))
        elif k:
            end_wait(con, sid, k)
    if have.get(name) and P.VERSION_RE.fullmatch(have[name]) and not P.newer(ver, have[name]):
        if extra.get("seller") and seller_for(extra["seller"], catalog)[0]:
            keep_link(con, catalog, extra["seller"], name, now, vouched=True)
            mark_plugin(con, name, sid)
        return "license"
    w = ws.get(name) or dict(since=now_iso(now), until=now_iso(now + timedelta(days=WAIT_DAYS)), said="yes")
    _keep_wait(con, sid, name, dict(w, plugin=name, found=dict(name=name, version=ver, title=P.display_name(m))))
    return "found"

def check_wait(con_get, con_put, catalog, sid, now=None, quick=False):

    import plugin_install as P
    now = now or datetime.now(timezone.utc)
    con = con_get()
    try:
        ws = {k: w for k, w in waits_at(con, sid).items() if looking(w, now)}
        e = entries(catalog).get(sid)
        k_ = studio_private(con)
        keys = P.studio_keys(con)
        have = {n: ((r.get("manifest") or {}).get("version") or "") for n, r in P.stored(con).items()}
    finally:
        con.close()
    if quick:
        ws = {k: w for k, w in ws.items() if look_open(w, now)}
    elif any(due(w, now) for w in ws.values()):
        ws = {k: w for k, w in ws.items() if due(w, now + timedelta(seconds=EVERY))}
    else:
        ws = {}
    if not (ws and e and k_):
        return None
    end = time.monotonic() + LOOK_DEADLINE if quick else None
    names = [k for k in ws if k[0] != "#"]
    if any(k[0] == "#" or w.get("old") for k, w in ws.items()):
        names += [n for n in sold_by(catalog, sid) if n not in names]
    files, err, bad, away = [], "", {}, False
    for name in names + [""]:
        try:
            raw = get_pickup(e, pickup_id(k_, P.public_from_text(e["key"]), name), end)
            if raw is not None:
                m, _data, _files, extra = open_pickup(raw, keys)
                files.append((m, extra))
        except NotOpened as x:
            err, away = x.words, True
            break
        except P.Refused as x:
            bad[name] = x.words
    con = con_get()
    try:
        answered = {k for m, extra in files for k in _answered(con, sid, m, extra, have)}
    finally:
        con.close()
    paid = {k: w["number"] for k, w in ws.items() if w.get("number") and w.get("said") != "yes" and k not in answered
            and not away and get_note(e, w["number"], end)}
    out = []

    def write(c):
        now_there = _changing(c, sid)
        for k in ws:
            w = now_there.get(k)
            if not w:
                continue
            if k in paid and w.get("number") == paid[k]:
                w["said"] = "yes"
                w.pop("number")
            if not quick:
                why = err or bad.get(k) or bad.get("", "")
                w.update(next=now_iso(now + timedelta(seconds=EVERY - 60 if not why else FAILED_WAIT.total_seconds())),
                         error=why, checked=now_iso(now))
            _keep_wait(c, sid, k, w)
        got = [_take_pickup(c, catalog, sid, m, extra, have, now) for m, extra in files]
        out.append("license" if "license" in got else "found" if "found" in got else "none")
    con_put(write)
    for n in paid.values():
        drop_note(e, n, end)
    return out[0] if out else None

def check_waits(con_get, con_put, catalog, now=None):
    con = con_get()
    try:
        sids = sorted({s for s, _what in waits(con) if s in entries(catalog)})
    finally:
        con.close()
    return {s: check_wait(con_get, con_put, catalog, s, now) for s in sids}

def found(con, catalog):

    out = []
    for (sid, _what), w in sorted(waits(con).items()):
        f = w.get("found")
        if sid in entries(catalog) and isinstance(f, dict) and isinstance(f.get("name"), str):
            out.append(dict(seller=sid, name=f["name"], version=f.get("version", ""), title=f.get("title", "")))
    return out

def fetch_pickup(con, catalog, sid, name, keys, taken=(), extra=None):

    import plugin_install as P
    f = (waits_at(con, sid).get(name) or {}).get("found") or {}
    e = entries(catalog).get(sid)
    k = studio_private(con)
    if not (e and k and f.get("name") == name):
        raise P.Refused(NOT_ON_PAGE)
    end, why = time.monotonic() + P.DEADLINE, ""
    for which in (name, ""):
        try:
            raw = get_pickup(e, pickup_id(k, P.public_from_text(e["key"]), which), end)
            if raw is None:
                continue
            m, data, files, got = open_pickup(raw, keys, taken)
        except NotOpened as x:
            raise P.Refused(f"The plugin couldn't be downloaded: {x.words}. Nothing was added.") from None
        except P.Refused as x:
            why = why or x.words
            continue
        if m["name"] == name and m["version"] == f.get("version"):
            if extra is not None:
                extra.update(got)
            return m, data, files
        why = why or NOT_NAMED
    raise P.Refused(why or NOT_ON_PAGE)

def order_came(con, name, extra, picked="", paid=False):

    import plugin_license as L
    ours = isinstance(extra.get("license"), dict) and L.for_studio([extra["license"]], name, L.kids_of(con))
    said = _orders_in(extra) if ours else set()
    for (sid, what), w in waits(con).items():
        if (what == name and (w.get("found") or paid or sid == picked)) or (w.get("order") or "").upper() in said:
            end_wait(con, sid, what)

ORDER_SLOT_INFO = b"lumen-aureum order slot v1\n"
LONG_NUMBER = 20
INVOICE_NO = re.compile(r"[0-9]{1,10}-[0-9]{1,12}")

def long_enough(order):

    return len(order.strip()) >= LONG_NUMBER

def order_slot(order):

    return hashlib.sha256(ORDER_SLOT_INFO + order.strip().upper().encode("ascii")).hexdigest()[:32]

def send_order(entry, order, plugin_key_text, deadline=None):

    import calsend
    import plugin_install as P
    if not entry.get("order") or not ORDER_NO_RE.fullmatch(order or "") or not long_enough(order):
        raise NotOpened("this seller doesn't take orders from Lumen Aureum")
    body = json.dumps(dict(v=1, order=order, key=plugin_key_text), separators=(",", ":")).encode("ascii")
    env = signata.seal_studio("order", P.public_from_text(entry["key"]), body)
    form = urllib.parse.urlencode({"d": base64.urlsafe_b64encode(env).rstrip(b"=").decode("ascii"),
                                   "s": order_slot(order)}).encode("ascii")
    url = f"{_origin(entry)}{entry['path']}{entry['order']}"
    try:
        st, _hd, _body = calsend.fetch("POST", url, headers={"User-Agent": USER_AGENT, "Accept": "*/*",
                                       "Content-Type": "application/x-www-form-urlencoded"}, body=form,
                                       max_body=4096, deadline=deadline or time.monotonic() + DEADLINE,
                                       too_big="the answer was larger than it should be",
                                       peer_ok=P.LINK_PEER_OK or calsend.not_this_machine)
    except calsend.SendError as e:
        raise NotOpened(e.words) from None
    except ValueError:
        raise NotOpened("the seller's address isn't complete") from None
    if st in (429, 507):
        raise NotOpened("the seller's host is taking no more orders for the moment; try again in an hour")
    if st != 200:
        raise NotOpened("the seller's host answered with an error")

def check_all(con_get, con_put, catalog, now=None):

    con = con_get()
    try:
        sids = [s for s in kept_links(con) if s in entries(catalog)]
    finally:
        con.close()
    return {s: check_one(con_get, con_put, catalog, s, now) for s in sids}

