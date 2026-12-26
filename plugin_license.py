import base64
import hashlib
import json
import re
from datetime import datetime

LICENSE_KEYS_MLDSA87 = {
    "ce8558c69f379066": (
        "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"),
}
CONTEXT = b"lumenaureum-license"
FORMAT = "lumenaureum-license/1"
KINDS = ("paid", "trial", "reissue")
HEX32 = re.compile(r"[0-9a-f]{32}")
HEX16 = re.compile(r"[0-9a-f]{16}")
ORDER_RE = re.compile(r"[A-Z0-9][A-Z0-9-]{0,39}")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
LIMIT_MAX = 1000
FIELDS = ("format", "id", "plugin", "studio", "kind", "limit", "order", "replaces", "issued", "issuer",
          "signature_mldsa87")
SETTING = "plugin_license_"
MAX_KEPT = 20
USES_KEY_MAX = 120

NEEDED = "That plugin needs a license for this studio, and none came with it, so it wasn't added. Buy it from Browse " \
         "plugins, or ask the seller for a copy made with this studio's plugin key."
ELSEWHERE = "That plugin's license is for another studio, so it wasn't added. Ask the seller for a copy made with this " \
            "studio's plugin key."
BAD = "That plugin's license doesn't check out, so it wasn't added."
SHORT = "it needs a license for this studio"

def signed_bytes(r):
    return (f"{FORMAT}\nid {r['id']}\nplugin {r['plugin']}\nstudio {r['studio']}\nkind {r['kind']}\n"
            f"limit {r['limit']}\norder {r['order']}\nreplaces {r['replaces']}\nissued {r['issued']}\n"
            f"issuer {r['issuer']}\n").encode("ascii")

def parse(r):

    import plugin_install as P
    if not isinstance(r, dict) or set(r) != set(FIELDS) or not all(isinstance(r[k], str) for k in FIELDS):
        return None
    ok = (r["format"] == FORMAT and HEX32.fullmatch(r["id"]) and P.NAME_RE.fullmatch(r["plugin"])
          and HEX16.fullmatch(r["studio"]) and r["kind"] in KINDS and ORDER_RE.fullmatch(r["order"])
          and DATE_RE.fullmatch(r["issued"]) and HEX16.fullmatch(r["issuer"]) and len(r["signature_mldsa87"]) <= 8000)
    if not ok:
        return None
    if r["kind"] == "trial":
        if not re.fullmatch(r"[1-9][0-9]{0,3}", r["limit"]) or int(r["limit"]) > LIMIT_MAX:
            return None
    elif r["limit"] != "-":
        return None
    if r["kind"] == "reissue":
        if not HEX32.fullmatch(r["replaces"]):
            return None
    elif r["replaces"] != "-":
        return None
    return dict(r)

def issuer_id(public_raw):

    return hashlib.sha256(bytes(public_raw)).hexdigest()[:16]

def _public(issuer):
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PublicKey
    b64 = LICENSE_KEYS_MLDSA87.get(issuer) if isinstance(LICENSE_KEYS_MLDSA87, dict) else None
    if not b64:
        return None
    try:
        raw = base64.b64decode(b64, validate=True)
        if issuer_id(raw) != issuer:
            return None
        return MLDSA87PublicKey.from_public_bytes(raw)
    except (ValueError, TypeError):
        return None

def verify(r):

    from cryptography.exceptions import InvalidSignature
    r = parse(r)
    if not r:
        return None
    pub = _public(r["issuer"])
    if pub is None:
        return None
    try:
        pub.verify(base64.b64decode(r["signature_mldsa87"], validate=True), signed_bytes(r), CONTEXT)
    except (ValueError, TypeError, InvalidSignature):
        return None
    return r

def sign(key, plugin, studio, kind="paid", limit="-", order="", replaces="-", issued=None, rid=None):

    import secrets
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    r = dict(format=FORMAT, id=rid or secrets.token_hex(16), plugin=plugin, studio=studio, kind=kind, limit=str(limit),
             order=order, replaces=replaces or "-", issued=issued or datetime.now().strftime("%Y-%m-%d"),
             issuer=issuer_id(raw), signature_mldsa87="")
    if not parse(r):
        raise ValueError("that license breaks a rule of the format")
    r["signature_mldsa87"] = base64.b64encode(key.sign(signed_bytes(r), CONTEXT)).decode("ascii")
    key.public_key().verify(base64.b64decode(r["signature_mldsa87"]), signed_bytes(r), CONTEXT)
    return r

def rank(r):

    return (r["kind"] != "trial", int(r["limit"]) if r["kind"] == "trial" else 0, r["issued"], r["id"])

def for_studio(records, plugin, kids):

    out = []
    for x in records or []:
        r = verify(x)
        if r and r["plugin"] == plugin and r["studio"] in kids:
            out.append(r)
    return sorted(out, key=rank, reverse=True)

def why_not(r, plugin, kids):

    v = verify(r)
    if not v or v["plugin"] != plugin:
        return BAD
    if v["studio"] not in kids:
        return ELSEWHERE
    return ""

def kids_of(con):

    import plugin_install as P
    try:
        return {k.hex() for k in P.studio_keys(con)}
    except Exception:
        return set()

def kept(con, plugin):
    r = con.execute("SELECT value FROM settings WHERE key=?", (SETTING + plugin,)).fetchone()
    try:
        v = json.loads(r[0]) if r else []
    except ValueError:
        v = []
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []

def keep(con, plugin, record):

    kids = kids_of(con)
    if not for_studio([record], plugin, kids):
        return False
    have = kept(con, plugin)
    if any(isinstance(x, dict) and x.get("id") == record.get("id") for x in have):
        return False
    good = for_studio(have + [record], plugin, kids)[:MAX_KEPT]
    con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (SETTING + plugin, json.dumps(good, sort_keys=True)))
    return True

def best(con, plugin):

    got = for_studio(kept(con, plugin), plugin, kids_of(con))
    return got[0] if got else None

def used(con, plugin):
    r = con.execute("SELECT count(*) FROM plugin_uses WHERE plugin=?", (plugin,)).fetchone()
    return int(r[0]) if r else 0

def count(con, plugin, key):

    key = str(key)[:USES_KEY_MAX]
    con.execute("INSERT INTO plugin_uses (plugin, key, at) VALUES (?,?,?) ON CONFLICT(plugin, key) DO NOTHING",
                (plugin, key, datetime.now().isoformat(timespec="seconds")))

def state(con, plugin, needs):

    if not needs:
        return dict(kind="not needed", limit=None, used=0, left=None, order="")
    r = best(con, plugin)
    if not r:
        return dict(kind="none", limit=None, used=0, left=0, order="")
    if r["kind"] == "trial":
        n, lim = used(con, plugin), int(r["limit"])
        return dict(kind="trial", limit=lim, used=n, left=max(0, lim - n), order=r["order"])
    return dict(kind="paid", limit=None, used=0, left=None, order=r["order"])

def may_start(st):
    return st["kind"] in ("not needed", "paid") or (st["kind"] == "trial" and st["left"] > 0)

