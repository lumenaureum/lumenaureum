import os
import secrets

import pytest
from flask.testing import FlaskClient
from latens_arca import absoluta

class HttpsClient(FlaskClient):

    def open(self, *args, **kw):
        if args and not isinstance(args[0], str):
            return super().open(*args, **kw)
        kw.setdefault("base_url", "https://localhost")
        kw["headers"] = _like_a_browser(kw.get("headers"), kw.get("environ_base"), kw.get("environ_overrides"))
        r = super().open(*args, **kw)
        for k_, v_ in r.headers.items():
            try:
                str(v_).encode("latin-1")
            except UnicodeEncodeError:
                raise AssertionError(f"the web server can't send this header: {k_}: {v_!r}") from None
        return r

PROVENANCE = ("Sec-Fetch-Site", "Origin", "Referer")

def _like_a_browser(headers, *environs):

    from werkzeug.datastructures import Headers
    given = list(headers.items() if hasattr(headers, "items") else (headers or []))
    out = Headers([(k, v) for k, v in given if v is not None])
    named = {k.lower() for k, _ in given}
    for env in environs:
        named |= {k[5:].replace("_", "-").lower() for k in (env or {}) if k.startswith("HTTP_")}
    if not named & {h.lower() for h in PROVENANCE}:
        out["Sec-Fetch-Site"] = "same-origin"
    return out

TEST_PASSWORD = "test password 123"
MODULES = ("app", "auth", "config", "setup", "sun", "datakey", "locknotice", "db", "atrest", "rotate", "netsec", "about", "settings_io", "serve", "seed_demo", "demo", "walkthrough", "pqupgrade", "pqdatakey", "pqvault",
           "restore", "restoreswap", "health")

def fresh_modules():

    import sys
    old_app = sys.modules.get("app")
    lock_ = getattr(old_app, "_run_lock", None)
    if lock_ is not None:
        try:
            lock_.close()
        except Exception:
            pass
    for m in [m for m in sys.modules if m in MODULES or m.startswith(("vault", "plugins"))]:
        del sys.modules[m]

    if os.environ.get("LA_TEST_FOLDERS_OFF") == "1":
        os.environ.pop("CRM_PLUGIN_DEV_DIRS", None)
    else:
        os.environ["CRM_PLUGIN_DEV_DIRS"] = os.environ.get("CRM_PLUGIN_DIRS", "")

    ps = sys.modules.get("photostore")

    if ps is not None:
        ps.ON_GONE.clear()
        ps.ON_BAD.clear()

def made_up_addresses_are_clients(monkeypatch):

    import netsec
    gw = netsec.default_gateway()
    if gw is not None:
        old = os.environ.get("CRM_ALLOW", "").strip()
        monkeypatch.setenv("CRM_ALLOW", ",".join(filter(None, (old, f"{gw}/32"))))

def _nothing():
    import contextlib
    return contextlib.nullcontext()

def unlock_new_install(A, password=TEST_PASSWORD, classic=False):

    import datakey
    from vault import keys as K
    if datakey.exists():
        datakey.set_unlocked(datakey.unwrap_password(password))
        A.on_unlock()
        return None
    if classic:
        import agecrypt
        secret, pub = agecrypt.generate_classic()
    else:
        secret, pub = K.generate_master()
    key = secrets.token_bytes(32)
    import agecrypt
    with agecrypt.classic_allowed() if classic else _nothing():

        datakey.create_from(key, datakey.password_wrap(key, password), pub)
    datakey.set_unlocked(key)
    A.on_unlock()
    con = A.connect()
    with agecrypt.classic_allowed() if classic else _nothing():
        K.set_master_pub(con, pub)
    con.close()
    return secret

def signed_in_client(A, setup_done=True, classic=False):
    import datakey
    secret = None
    if not datakey.is_unlocked():
        secret = unlock_new_install(A, classic=classic)
    con = A.connect()
    try:
        con.execute("""INSERT OR IGNORE INTO users (id, name, email, pw_hash, totp_secret) VALUES
                       (1, 'Owner', 'owner@example.com', '', 'JBSWY3DPEHPK3PXP')""")
        if setup_done:
            con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('setup_complete', '1')")

            con.execute("""INSERT OR REPLACE INTO settings (key, value) VALUES ('walk', '{"*": {"walked": "test"}}')""")
        con.commit()
    finally:
        con.close()
    c_pq = None if classic else pq_upgrade_for_tests(A)
    A.app.test_client_class = HttpsClient
    c = A.app.test_client()
    import auth
    with c.session_transaction() as s:
        s["uid"] = 1
        s["sid"] = auth.start_session(1)
    c.master_secret = secret
    if c_pq:
        c.pq_secret = c_pq
    return c

def add_signed_plugin(A, monkeypatch, path, version="1.0.0", on=True):

    import base64
    import hashlib
    import io
    import json
    import zipfile
    from pathlib import Path
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    import plugin_install as P
    path = Path(path)
    name = path.stem
    key = MLDSA87PrivateKey.generate()
    monkeypatch.setattr(P, "PLUGIN_SIGNING_KEY_MLDSA87",
                        base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode())
    files = {path.name: path.read_bytes()}
    assets = path.with_name(f"{name}_assets")
    if assets.is_dir():
        for f in sorted(assets.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                files[f.relative_to(path.parent).as_posix()] = f.read_bytes()
    entries = [dict(path=p_, size=len(b), sha256=hashlib.sha256(b).hexdigest()) for p_, b in sorted(files.items())]
    m = P.sign_manifest(dict(format=P.FORMAT, name=name, version=version, min_app="1.0", files=entries), key)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(m))
        for p_, b in files.items():
            z.writestr(p_, b)
    con = A.connect()
    try:
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                    (P.SETTING + name, P.record(m, buf.getvalue(), "test")))
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')", (f"plugin_on_{name}",))
        con.commit()
    finally:
        con.close()
    unlock, after = len(A.UNLOCK_HOOKS), len(A.AFTER_UNLOCK_HOOKS)
    A._confirm_added()
    assert name in A.ADDED, A.PLUGIN_ERRORS
    A._refresh_gates()
    for fn in A.UNLOCK_HOOKS[unlock:] + A.AFTER_UNLOCK_HOOKS[after:]:
        fn()
    if not on:
        con = A.connect()
        try:
            con.execute("DELETE FROM settings WHERE key=?", (f"plugin_on_{name}",))
            con.commit()
        finally:
            con.close()
    return name

def pq_upgrade_for_tests(A):

    import os
    from pathlib import Path
    import datakey
    import pqupgrade
    import photostore
    if not datakey.exists() or not pqupgrade.needed():
        return None
    from vault import keys as K
    secret, _ = K.generate_master()
    keep = (photostore.ROOT, photostore.PHOTOS_ROOT, pqupgrade.ensure_backup, pqupgrade._backup_after)
    root = Path(os.environ.get("CRM_PHOTOS_ROOT") or datakey.DATA_DIR / "photos")
    photostore.PHOTOS_ROOT, photostore.ROOT = root, root / "sealed"
    pqupgrade.ensure_backup = lambda *a, **kw: ""
    pqupgrade._backup_after = lambda *a, **kw: ""
    pqupgrade.DATA_KEY_STAGE[0] = False
    try:
        pqupgrade.run(A.connect, None, secret, backends=[], mirror=None)
        con = A.connect()
        try:
            con.execute("UPDATE settings SET value='0' WHERE key='pq_left'")
            con.commit()
        finally:
            con.close()
    finally:
        photostore.ROOT, photostore.PHOTOS_ROOT, pqupgrade.ensure_backup, pqupgrade._backup_after = keep
        pqupgrade.DATA_KEY_STAGE[0] = True
    return secret

def fresh_code(A):

    import auth
    con = A.connect()
    try:
        con.execute("UPDATE users SET totp_last=0")
        con.commit()
    except Exception:
        pass
    finally:
        con.close()
    return auth.totp("JBSWY3DPEHPK3PXP")

def seal_picks(key, gid, picks, purpose="picks", at="2026-11-14T15:00:00.000Z", v=1, item=None):

    import base64
    import json
    import secrets
    from latens_arca import signata
    body = {"v": v}
    if item != "":
        body["id"] = item or secrets.token_hex(16)
    if at is not None:
        body["at"] = at
    body["picks"] = picks
    k = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
    return signata.seal_link(purpose, gid, k, json.dumps(body).encode())

def link_id(name="x"):

    import hashlib
    import base64
    return "g-" + base64.urlsafe_b64encode(hashlib.sha256(name.encode()).digest()).decode()[:23]

def las_text(gid, purpose="picks", letters=200):

    from latens_arca import signata
    p = signata.PURPOSES[purpose]
    g = gid.encode()
    return b"LAS1" + bytes([p.mode, p.code, len(g)]) + g + b"\x00" * 12 + (b"abcdefghij" * (letters // 10 + 1))[:letters]

def form_d(envelope):

    import base64
    from urllib.parse import urlencode
    return urlencode({"d": base64.urlsafe_b64encode(envelope).decode().rstrip("=")}).encode()

def legacy_picks(key, picks, name="picks.bin", at="2026-11-14T15:00:00.000Z"):

    import base64
    import json
    import secrets as _s
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    k = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
    iv = _s.token_bytes(12)
    body = json.dumps({"v": 1, "at": at, "picks": picks} if at is not None else {"v": 1, "picks": picks}).encode()
    return bytes.fromhex("4c414b31") + iv + AESGCM(k).encrypt(iv, body, ("lumen-aureum-gallery:" + name).encode())

def posted_envelope(buf):

    import base64
    from urllib.parse import parse_qs
    if buf and buf.startswith(b"d="):
        d = parse_qs(buf.decode())["d"][0]
        return base64.urlsafe_b64decode(d + "=" * (-len(d) % 4))
    return buf

LS_READ = """async ([n, k, session]) => {
  const s = k.replace(/-/g, "+").replace(/_/g, "/"), raw = Uint8Array.from(atob(s + "===".slice((s.length + 3) % 4)), c => c.charCodeAt(0));
  const te = new TextEncoder(), C = crypto.subtle;
  const base = await C.importKey("raw", raw, "HKDF", false, ["deriveBits"]);
  const bits = new Uint8Array(await C.deriveBits({ name: "HKDF", hash: "SHA-256", salt: new Uint8Array(0),
    info: te.encode("lumen-aureum local storage") }, base, 512));
  const ak = await C.importKey("raw", bits.slice(0, 32), "AES-GCM", false, ["decrypt"]);
  const nk = await C.importKey("raw", bits.slice(32), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const hn = "la:" + [...new Uint8Array(await C.sign("HMAC", nk, te.encode(n)))].map(b => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
  const v = (session ? sessionStorage : localStorage).getItem(hn);
  if (v === null) return null;
  const b = Uint8Array.from(atob(v), c => c.charCodeAt(0));
  return new TextDecoder().decode(await C.decrypt({ name: "AES-GCM", iv: b.subarray(0, 12), additionalData: te.encode(n) }, ak, b.subarray(12)));
}"""

GALLERY_KEYS = {}

def remember_key(gid, key):
    if gid and key:
        GALLERY_KEYS[gid] = key

def _key_for(folder, key):
    return key or GALLERY_KEYS.get(getattr(folder, "name", ""))

def hosted(folder, plain, key=None):

    import base64
    import re
    from pathlib import Path
    import hostfiles
    folder = Path(folder)
    key = _key_for(folder, key)
    if plain in hostfiles.STATE:
        p = folder / hostfiles.STATE[plain]
        return p if p.exists() else folder / plain
    if plain in hostfiles.GATED:
        if key:
            raw = key if isinstance(key, bytes) else base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
            p = folder / hostfiles.name_for(hostfiles.proof_of(raw), plain)
            if p.exists():
                return p
        if plain.endswith(".las") and folder.is_dir():
            from latens_arca import signata
            code = signata.PURPOSES[plain[:-4]].code
            for p in sorted(folder.iterdir()):
                if re.fullmatch(r"[0-9a-f]{24}\.las", p.name) and p.read_bytes()[5:6] == bytes([code]):
                    return p
    return folder / plain

def host_bytes(folder, plain, key=None):

    import hostfiles
    b = hosted(folder, plain, key).read_bytes()
    return hostfiles.state_bytes(b) if plain in hostfiles.STATE else b

def host_text(folder, plain, key=None):
    return host_bytes(folder, plain, key).decode()

def host_has(folder, plain, key=None):
    return hosted(folder, plain, key).exists()

def host_write(folder, plain, data, key=None):

    import base64
    from pathlib import Path
    import hostfiles
    folder = Path(folder)
    key = _key_for(folder, key)
    data = data.encode() if isinstance(data, str) else data
    if plain in hostfiles.STATE:
        (folder / plain).unlink(missing_ok=True)
        (folder / hostfiles.STATE[plain]).write_bytes(hostfiles.EXIT + data)
    elif plain in hostfiles.GATED and key:
        raw = key if isinstance(key, bytes) else base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
        (folder / hostfiles.name_for(hostfiles.proof_of(raw), plain)).write_bytes(data)
    else:
        (folder / plain).write_bytes(data)

def host_names(folder, key=None):

    from pathlib import Path
    import hostfiles
    folder = Path(folder)
    back = {v: k for k, v in hostfiles.STATE.items()}
    for plain in hostfiles.GATED:
        p = hosted(folder, plain, key)
        if p.exists() and p.name != plain:
            back[p.name] = plain
    return {back.get(p.name, p.name) for p in folder.iterdir() if p.is_file()}

def gallery_key(A, sid=1):

    con = A.connect()
    try:
        r = con.execute("SELECT key, ekey FROM galleries WHERE session_id=?", (sid,)).fetchone()
    finally:
        con.close()
    return r[1] or r[0]

@pytest.mark.real_clock("stamps time.time() for the app to read back as the check's age in seconds; it follows the "
                        "calling test's clock, pinned or not")

def host_checked(A, gate=True):

    import json
    import time
    from plugins.gallery import fingerprint_of
    from vault import web as VW
    ok = dict(kind="ok", gate=gate, htaccess=True, features=[])
    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES ('gallery_host_caps', ?) ON CONFLICT(key) DO UPDATE SET "
                "value=excluded.value", (json.dumps(dict(fp=fingerprint_of(VW.config()["gallery_host"]), setup=ok, now=ok,
                                                         checked=time.time())),))
    con.commit(); con.close()

def prints_after_the_p384_offer(got, want):

    drop = ("offer_sig", "offered_at")
    for t in want:
        if t != "print_galleries":
            assert got[t] == want[t], t
    g, w = got["print_galleries"], want["print_galleries"]
    assert [{k: v for k, v in r.items() if k not in drop} for r in g] == \
        [{k: v for k, v in r.items() if k not in drop} for r in w]
    assert all(a["offer_sig"] != b["offer_sig"] for a, b in zip(g, w) if b.get("offer_sig")), "the offer kept its key"
    assert set(got) == set(want)

def las1_seal_studio(public_raw, purpose_code, plaintext, gid="", link_key=None):

    import hashlib as _h
    import secrets as _s
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    eph = ec.generate_private_key(ec.SECP256R1())
    epk = eph.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    z = eph.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes(public_raw)))
    g = gid.encode()
    binding = b"LAS1" + bytes([3 if gid else 2, purpose_code, len(g)]) + g
    head = binding + _h.sha256(bytes(public_raw)).digest()[:8] + epk
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=epk + bytes(public_raw),
               info=b"lumen-aureum sealed\x00" + binding).derive(z + (bytes(link_key) if gid else b""))
    nonce = _s.token_bytes(12)
    return head + nonce + AESGCM(key).encrypt(nonce, plaintext, head)

def confirm_data(c, url, key, environ_base=None):

    return {"confirm_key": key}

def one_wrong(key, at=-1):

    i = at % len(key)
    return key[:i] + ("Q" if key[i] != "Q" else "P") + key[i + 1:]

def limits_on_host(folder):

    from pathlib import Path as _P
    for name in ("limits.php", "limits.txt"):
        p = _P(folder) / name
        if p.is_file():
            text = p.read_text()
            if text.startswith("<?php exit; ?>\n"):
                text = text.split("\n", 1)[1]
            return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    return None

def after_the_first_18_check(listing, host):

    out = {}
    for sid, where in listing.items():
        out[sid] = dict(where)
        names = where.get(host)
        if names is not None and "limits.txt" in names:
            out[sid][host] = sorted({"limits.php" if n == "limits.txt" else n for n in names})
    return out

def sealed_export(c, url, data=None, password=TEST_PASSWORD, environ_base=None):

    import html
    import re
    env = environ_base or {"REMOTE_ADDR": "127.0.0.1"}
    r = c.post(url, data=dict(data or {}, current=password), environ_base=env)
    assert r.status_code == 302 and r.headers["Location"].endswith("/export/sealed"), (r.status_code, r.headers.get("Location"))
    page = c.get("/export/sealed", environ_base=env).get_data(as_text=True)
    m = re.search(r'<p id="export-passphrase"><b class="mono pw-words">([^<]+)</b>', page)
    assert m, "the passphrase is not on the page"
    f = c.get("/export/sealed/file", environ_base=env)
    assert f.status_code == 200 and f.mimetype == "application/octet-stream", f.status_code
    man, files = absoluta.open_files(f.data, html.unescape(m.group(1)))
    return {it["n"]: b for it, b in zip(man["items"], files)}

def accounts_csvs(c, year=None):

    return sealed_export(c, "/money/accounts", {} if year is None else {"year": str(year)})

def before_prints(files):

    head, *rest = files["summary.csv"]
    out = dict(files)
    if "print orders (in received)" in head:
        n = head.index("print orders (in received)")
        cents = lambda v: round(float(v) * 100)
        rows = [head[:n]]
        for r in rest:
            got, back, tax, cost = (cents(v) for v in r[n:])
            old = list(r[:n])
            for i_, less in ((1, got), (2, back), (7, tax), (n - 2, got - tax - cost)):
                old[i_] = f"{(cents(r[i_]) - less) / 100:.2f}"
            rows.append(old)
        out["summary.csv"] = rows
        out["sales-tax.csv"] = [r for r in files["sales-tax.csv"] if r[1] != "Print order"]
    return out

def client_export_data(c, hid, environ_base=None):

    import json
    files = sealed_export(c, f"/client/{hid}/export", environ_base=environ_base)
    assert list(files) == [f"client-{hid}.json"], list(files)
    return json.loads(files[f"client-{hid}.json"])

def as_printed(html):

    import re
    html = re.sub(r"(<style\b[^>]*>)(.*?)(</style>)", lambda m: m.group(1) + re.sub(r"/\*.*?\*/", "", m.group(2), flags=re.S) + m.group(3),
                  html, flags=re.S)
    html = re.sub(r">\s+<", "><", html)
    return "\n".join(l_.rstrip() for l_ in html.split("\n") if l_.strip())

def print_refunds_not_owed(statements):

    import copy
    out, settled = copy.deepcopy(statements), {}
    for key in sorted(out, key=lambda k: (int(k.split()[0]), k.split()[1])):
        hid, st = key.split()[0], out[key]
        st["opening"] = round(st["opening"] - settled.get(hid, 0), 2)
        rows = []
        for day, kind, amount in st["payments"]:
            rows.append([day, kind, amount])
            if kind == "print refund":
                rows.append([day, "credit (refund, not owed)", -amount])
                settled[hid] = round(settled.get(hid, 0) - amount, 2)
        st["payments"] = rows
        st["closing"] = round(st["closing"] - settled.get(hid, 0), 2)
    return out

