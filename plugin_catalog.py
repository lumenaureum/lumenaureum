import base64
import json
import time
from datetime import datetime, timedelta, timezone

import plugin_install as P

CATALOG_URLS = ("https://github.com/lumenaureum/plugins/releases/latest/download/catalog-2.json",
                "https://lumenaureum.org/plugins/catalog-2.json")

LIST_1_9_URLS = ("https://github.com/lumenaureum/plugins/releases/latest/download/catalog.json",
                 "https://lumenaureum.org/plugins/catalog.json")
MAX_LINKS = 3
FORMAT = "lumenaureum-catalog/1"
LIST = 2

CONTEXT = b"lumenaureum-catalog"
MAX_CATALOG = 512 * 1024
MAX_ENTRIES = 200
DEADLINE = 30
SERIAL = "plugin_catalog_serial_2"

LAST = "plugin_catalog_last"
ISO_RE = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"
DEFAULT_DAYS = 365
PUBLISHER = "Walk Up Web LLC"
PICTURE_RE = r"[a-z0-9][a-z0-9._-]{0,95}\.(png|jpg|jpeg)"
MAX_ICON = 256 * 1024
MAX_SHOT = 2 * 1024 * 1024
MAX_SHOTS = 4
MAX_ADDS, MAX_REACH = 8, 6
PICTURE_DEADLINE = 20
TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg"}

NOT_LIST = "That isn't Lumen Aureum's plugin list, so nothing changed."
BAD_SIG = "The plugin list's signature doesn't match Lumen Aureum's key, so nothing changed."
OLDER = ("The plugin list is older than one this studio has already seen, so nothing changed. Try again later.")
NO_KEY = "The plugin list can't be checked: this version of Lumen Aureum has no key to check it with."

class Refused(P.Refused):
    pass

def canonical(c):

    body = {k: v for k, v in c.items() if k != "signature_mldsa87"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")

def _iso_ok(v):
    import re
    return isinstance(v, str) and re.fullmatch(ISO_RE, v) is not None

def _when(v):
    return datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)

def _text_ok(v, most):
    return isinstance(v, str) and 0 < len(v.strip()) <= most and all(ch >= " " for ch in v)

def _picture_ok(v, png_only=False):
    import re
    return (isinstance(v, dict) and isinstance(v.get("path"), str) and re.fullmatch(PICTURE_RE, v["path"]) is not None
            and (not png_only or v["path"].endswith(".png")) and isinstance(v.get("sha256"), str)
            and P.SHA_RE.fullmatch(v["sha256"]) is not None)

def _store_ok(e):

    import re
    checks = [("tagline", lambda v: _text_ok(v, 120)), ("category", lambda v: _text_ok(v, 30)),
              ("released", lambda v: isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) is not None),
              ("size", lambda v: isinstance(v, int) and not isinstance(v, bool) and 0 < v <= P.MAX_PACKAGE),
              ("license", lambda v: _text_ok(v, 40)),
              ("source", lambda v: isinstance(v, str) and len(v) <= P.MAX_LINK and v.lower().startswith("https://")),
              ("adds", lambda v: isinstance(v, list) and len(v) <= MAX_ADDS and all(_text_ok(x, 160) for x in v)),
              ("reach", lambda v: isinstance(v, list) and len(v) <= MAX_REACH and all(
                  isinstance(x, dict) and set(x) == {"what", "why"} and _text_ok(x["what"], 60)
                  and _text_ok(x["why"], 240) for x in v)),
              ("whatsnew", lambda v: _text_ok(v, 600)),
              ("icon", lambda v: _picture_ok(v, png_only=True)),
              ("screenshots", lambda v: isinstance(v, list) and len(v) <= MAX_SHOTS and all(_picture_ok(x) for x in v))]
    return all(k not in e or ok(e[k]) for k, ok in checks)

def _paid_ok(e, sellers):

    import urllib.parse
    sid, buy = e.get("seller"), e.get("buy")
    s = next((x for x in sellers if isinstance(x, dict) and x.get("id") == sid), None)
    if not (s and isinstance(buy, str) and len(buy) <= P.MAX_LINK and buy.isascii() and buy.isprintable()):
        return False
    try:
        u = urllib.parse.urlsplit(buy)
        port = u.port
    except ValueError:
        return False
    return (u.scheme == "https" and (u.hostname or "") == s["host"] and port is None and not u.username
            and not u.query and not u.fragment and "#" not in buy and "?" not in buy and u.path.startswith("/")
            and "links" not in e and "sha256" not in e and ("price_cents" not in e or price_ok(e["price_cents"])))

MAX_PRICE_CENTS = 100_000_000

def price_ok(v):

    return isinstance(v, int) and not isinstance(v, bool) and 0 < v <= MAX_PRICE_CENTS

def price_words(e):

    v = e.get("price_cents") if isinstance(e, dict) else None
    if not price_ok(v):
        return ""
    d, c = divmod(v, 100)
    return f"${d:,}" + (f".{c:02d}" if c else "")

def buy_address(e, plugin_key):

    import urllib.parse
    return e["buy"] + "?" + urllib.parse.urlencode({"key": plugin_key})

def paid(con, name):

    c, _ = kept(con)
    if not c:
        return None
    return next((e for e in c["plugins"] if e["name"] == name and e["price"] == "paid"), None)

def parse(raw):

    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_CATALOG:
        raise Refused(NOT_LIST)
    try:
        c = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Refused(NOT_LIST) from None
    if not isinstance(c, dict) or c.get("format") != FORMAT or c.get("list") != LIST or c["list"] is True:
        raise Refused(NOT_LIST)
    serial, sig = c.get("serial"), c.get("signature_mldsa87")
    if not (isinstance(serial, int) and not isinstance(serial, bool) and 1 <= serial < 2 ** 53):
        raise Refused(NOT_LIST)
    if not (_iso_ok(c.get("issued")) and _iso_ok(c.get("expires"))) or not isinstance(sig, str) or len(sig) > 8000:
        raise Refused(NOT_LIST)
    if "core" in c:
        import updates
        if not updates.core_ok(c["core"]):
            raise Refused(NOT_LIST)
    if "sellers" in c:
        import sellers
        if not sellers.list_ok(c["sellers"]):
            raise Refused(NOT_LIST)
    items = c.get("plugins")
    if not isinstance(items, list) or len(items) > MAX_ENTRIES:
        raise Refused(NOT_LIST)
    seen = set()
    for e in items:
        if not isinstance(e, dict):
            raise Refused(NOT_LIST)
        name = e.get("name")
        ok = (isinstance(name, str) and P.NAME_RE.fullmatch(name) and _text_ok(e.get("title"), 80)
              and _text_ok(e.get("about"), 400) and isinstance(e.get("version"), str)
              and P.VERSION_RE.fullmatch(e["version"]) and isinstance(e.get("min_app"), str)
              and P.VERSION_RE.fullmatch(e["min_app"]) and isinstance(e.get("price"), str) and _store_ok(e))
        if ok and e["price"] == "paid":
            ok = _paid_ok(e, c.get("sellers") or [])
        elif ok:
            ok = (isinstance(e.get("links"), list) and 1 <= len(e["links"]) <= MAX_LINKS
                  and all(isinstance(u, str) and len(u) <= P.MAX_LINK and u.lower().startswith("https://")
                          for u in e["links"])
                  and isinstance(e.get("sha256"), str) and P.SHA_RE.fullmatch(e["sha256"]))
        if not ok or name in seen:
            raise Refused(NOT_LIST)
        seen.add(name)
    return c

def verify(c):

    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PublicKey
    try:
        pub = MLDSA87PublicKey.from_public_bytes(base64.b64decode(P.PLUGIN_SIGNING_KEY_MLDSA87, validate=True)) \
            if P.PLUGIN_SIGNING_KEY_MLDSA87 else None
    except (ValueError, TypeError):
        pub = None
    if pub is None:
        raise Refused(NO_KEY)
    try:
        pub.verify(base64.b64decode(c["signature_mldsa87"], validate=True), canonical(c), CONTEXT)
    except (ValueError, TypeError, InvalidSignature):
        raise Refused(BAD_SIG) from None

def sign(c, mldsa_key):

    c = dict(c)
    c.pop("signature_mldsa87", None)
    c["signature_mldsa87"] = base64.b64encode(mldsa_key.sign(canonical(c), CONTEXT)).decode("ascii")
    mldsa_key.public_key().verify(base64.b64decode(c["signature_mldsa87"]), canonical(c), CONTEXT)
    return c

def expired(c, now=None):
    now = now or datetime.now(timezone.utc)
    return _when(c["expires"]) < now

def _setting(con, key):
    r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else ""

def _put(con, key, value):
    con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value))

def seen_serial(con):
    try:
        return int(_setting(con, SERIAL) or 0)
    except ValueError:
        return 0

def check(raw, con):

    c = parse(raw)
    verify(c)
    if c["serial"] < seen_serial(con):
        raise Refused(OLDER)
    return c

def fetch(con, urls=None):

    got, last = None, None
    for url in urls or CATALOG_URLS:
        try:
            _final, raw = P._get(url, MAX_CATALOG, time.monotonic() + DEADLINE, what="The plugin list",
                                 nothing="Nothing changed.")
        except P.Refused as e:
            last = e
            continue
        try:
            return check(raw, con)
        except P.Refused as e:
            got = got or e
    raise got or last or Refused(NOT_LIST)

def save(con, c):

    if c["serial"] < seen_serial(con):
        raise Refused(OLDER)
    _put(con, SERIAL, str(max(c["serial"], seen_serial(con))))
    _put(con, LAST, json.dumps(dict(catalog=c, checked=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))))
    return c

def kept(con):

    try:
        r = json.loads(_setting(con, LAST) or "null")
        c = r["catalog"]

        c = check(json.dumps(c, ensure_ascii=False, separators=(",", ":")).encode(), con)
        return c, r.get("checked", "")
    except (P.Refused, ValueError, KeyError, TypeError):
        return None, ""

def entry(con, name):

    c, _ = kept(con)
    if not c:
        return None
    return next((e for e in c["plugins"] if e["name"] == name and e["price"] == "free"), None)

def default_expiry(issued):
    return (_when(issued) + timedelta(days=DEFAULT_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")

def pictures(c):

    out = {}
    for e in c.get("plugins") or []:
        if e.get("icon"):
            out[e["icon"]["sha256"]] = (e["icon"]["path"], MAX_ICON)
        for x in e.get("screenshots") or []:
            out[x["sha256"]] = (x["path"], MAX_SHOT)
    return out

def _looks_like(data, path):
    ext = path.rsplit(".", 1)[-1]
    return data.startswith(b"\x89PNG\r\n\x1a\n") if ext == "png" else data.startswith(b"\xff\xd8\xff")

def picture(con, sha, folder, urls=None):

    import hashlib
    import os
    from pathlib import Path
    cat, _checked = kept(con)
    if not cat or not isinstance(sha, str) or not P.SHA_RE.fullmatch(sha):
        return None
    got = pictures(cat).get(sha)
    if not got:
        return None
    path, cap = got
    kind = TYPES[path.rsplit(".", 1)[-1]]
    folder = Path(folder)
    have = folder / f"{sha}.{path.rsplit('.', 1)[-1]}"
    try:
        data = have.read_bytes()
        if len(data) <= cap and hashlib.sha256(data).hexdigest() == sha:
            return data, kind
    except OSError:
        pass
    for url in urls or CATALOG_URLS:
        try:
            _final, data = P._get(url.rsplit("/", 1)[0] + "/" + path, cap, time.monotonic() + PICTURE_DEADLINE,
                                  what="The picture", nothing="")
        except P.Refused:
            continue
        if hashlib.sha256(data).hexdigest() != sha or not _looks_like(data, path):
            continue
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = folder / f".{sha}.{os.getpid()}.part"
            tmp.write_bytes(data)
            os.replace(tmp, have)
        except OSError:
            pass
        return data, kind
    return None

