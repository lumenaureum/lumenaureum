import base64
import json

CURRENT = "studio_key_p384"
OLDER = "site_inquiry_key"
OLD_LIST = "prints_old_keys"

def new_pem():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    return ec.generate_private_key(ec.SECP384R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()

def current_pem(get, add, create=True):

    pem = get(CURRENT) or ""
    if pem or not create:
        return pem
    add(CURRENT, new_pem())
    return get(CURRENT) or ""

def load(pem):
    from cryptography.hazmat.primitives import serialization
    return serialization.load_pem_private_key(pem.encode(), password=None)

def public_raw(pem_or_key):

    from cryptography.hazmat.primitives import serialization
    k = load(pem_or_key) if isinstance(pem_or_key, str) else pem_or_key
    return k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

def public_b64(pem):

    return base64.urlsafe_b64encode(public_raw(pem)).rstrip(b"=").decode("ascii")

def opening_keys(get):

    from latens_arca import signata
    pems = [get(CURRENT) or "", get(OLDER) or ""]
    try:
        old = json.loads(get(OLD_LIST) or "[]")
        pems += [p for p in old if isinstance(p, str)] if isinstance(old, list) else []
    except ValueError:
        pass
    out = {}
    for pem in pems:
        if not pem:
            continue
        try:
            k = load(pem)
            out[signata.kid_of(public_raw(k))] = k
        except Exception:
            continue
    return out

def earlier_pems(get):

    out = []
    if get(OLDER):
        out.append(("the P-256 studio key of 1.3 to 1.7 (opens LAS1 messages)", get(OLDER)))
    try:
        old = json.loads(get(OLD_LIST) or "[]")
    except ValueError:
        old = []
    for pem in (old if isinstance(old, list) else []):
        if isinstance(pem, str) and pem.strip():
            out.append(("an earlier studio key kept after it was replaced", pem))
    return out

def export_text(get, older=False):

    from latens_arca import signata
    if not older:
        pem = get(CURRENT) or ""
        return (pem if pem.endswith("\n") else pem + "\n", 1) if pem else ("", 0)
    keys = earlier_pems(get)
    parts = []
    for i, (label, pem) in enumerate(keys, 1):
        try:
            k = load(pem)
            curve = {"secp256r1": "P-256, LAS1", "secp384r1": "P-384, LAS2"}.get(k.curve.name, k.curve.name)
            kid = signata.kid_of(public_raw(k)).hex()
        except Exception:
            curve, kid = "unreadable here", "unknown"
        parts.append(f"# Lumen Aureum earlier studio key {i} of {len(keys)}: {label}; {curve}; key ID {kid}\n"
                     + pem.strip() + "\n")
    return "\n".join(parts), len(keys)

def db_access(con):

    def get(k):
        r = con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
        return r[0] if r and r[0] else ""

    def add(k, v):
        con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO NOTHING", (k, v))
        con.commit()
    return get, add

