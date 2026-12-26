import hashlib
import os
import platform
import re
import subprocess
import threading
from pathlib import Path

AGE_VERSION = "v1.4.0"

PINS = {
    "amd64": {"tarball": "63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd",
              "age": "6626cb0c408c915ed7a0142e07a372407b7026acc851ae9850bdfed17f5707af",
              "age-keygen": "bcc001aa922dd062ebc8a83385abac101737e3cab7e7efc316097c374fabb7e3",
              "LICENSE": "afbdb4e07a359499db587ae632815809b1fc1670a92d5449af112ce9a67833a2"},
    "arm64": {"tarball": "2d6f8a8c3eb30f365103993601a71fce71e57eeccf6a4c43c42192f899eab436",
              "age": "e4421cf4609c8a83ed592883e4db33e52749652dd112278acadd86af89cbebec",
              "age-keygen": "d39bd4691bbde42d45650bde691c672ee01fae0462fe719a6ed223441622a523",
              "LICENSE": "afbdb4e07a359499db587ae632815809b1fc1670a92d5449af112ce9a67833a2"},
}
RELEASE_URL = "https://github.com/FiloSottile/age/releases/download/{v}/age-{v}-linux-{arch}.tar.gz"

BUILT_GO = "go1.27.5"
BUILT_PINS = {
    "amd64": {"age": "4824e9f7f50d69d3ee760e2ef5bb9bcfad9ce8bf1f723feae0db6f8cc366ee0f",
              "age-keygen": "84bf561d6137e29893ad0245dc55a7d39c8d03666181afe55d63b1afd200c503"},
    "arm64": {"age": "c183785ca177cc151179663e9b9202bfb30dd8cc15f9cbafd570bdf5643c1de8",
              "age-keygen": "17c55df879c0a386fd111a4f1597dd043090b65a45f4b6d155af9e7ffb3ac6d9"},
}

PQ_SECRET = "AGE-SECRET-KEY-PQ-1"
CLASSIC_SECRET = "AGE-SECRET-KEY-1"
PQ_PUBLIC = "age1pq1"
SECRET_PREFIXES = (PQ_SECRET, CLASSIC_SECRET)
SECRET_MAX = 200
_BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_PQ_SECRET_RE = re.compile(r"AGE-SECRET-KEY-PQ-1[QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L]{40,100}")
_PQ_PUBLIC_RE = re.compile(r"age1pq1[" + _BECH32 + r"]{1500,2500}")
SMALL_TIMEOUT = 60

class AgeError(ValueError):
    pass

class DecryptError(AgeError):

    def __init__(self, msg, wrong_key=False):
        super().__init__(msg)
        self.wrong_key = wrong_key

_NO_MATCH = ("no matching keys", "no identity matched")

def _no_match(text):
    t = (text or "").lower()
    return any(m in t for m in _NO_MATCH)

class ClassicalRefused(AgeError):
    pass

class ToolMissing(RuntimeError):
    pass

_FLOOR = [lambda: False]

def set_floor(fn):

    _FLOOR[0] = fn

_ALLOW = threading.local()

class classic_allowed:

    def __enter__(self):
        _ALLOW.n = getattr(_ALLOW, "n", 0) + 1

    def __exit__(self, *exc):
        _ALLOW.n -= 1

def allowance_active():

    return bool(getattr(_ALLOW, "n", 0))

def classical_refused():
    if getattr(_ALLOW, "n", 0):
        return False
    try:
        return bool(_FLOOR[0]())
    except Exception:
        return False

def arch():
    return {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower())

def cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return Path(base) / "lumenaureum" / f"age-{AGE_VERSION}-{arch()}"

def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for piece in iter(lambda: f.read(1 << 20), b""):
            h.update(piece)
    return h.hexdigest()

def verified_dir(d, *sets):

    want = [t.get(arch()) for t in (sets or (PINS, BUILT_PINS))]
    try:
        got = {n: _sha(Path(d) / n) for n in ("age", "age-keygen")}
    except OSError:
        return False
    return any(p and all(got[n] == p[n] for n in got) for p in want)

_BIN = {}
_BIN_LOCK = threading.Lock()

def bin_dir():

    with _BIN_LOCK:
        if "dir" in _BIN:
            return _BIN["dir"]
        tried = []
        for d in (os.environ.get("LA_AGE_DIR"), "/usr/local/bin", str(cache_dir())):
            if not d:
                continue
            tried.append(d)
            if verified_dir(d):
                _BIN["dir"] = d
                return d
        raise ToolMissing(f"The age program {AGE_VERSION} (pinned) was not found in {', '.join(tried)}. The image "
                          "carries it; elsewhere run tools/fetch_age.py.")

def _env():
    return {"PATH": bin_dir(), "LANG": "C"}

def _words(stderr):

    lines = [ln.strip() for ln in (stderr or b"").decode("utf-8", "replace").splitlines() if ln.strip()]
    lines = [ln for ln in lines if "report unexpected" not in ln
             and not ln.startswith(("age: warning", "age-keygen: warning"))]

    errs = [ln for ln in lines if ln.startswith(("age: error: ", "age-keygen: error: "))]
    text = (errs or lines or ["the age program failed"])[0]
    for p in ("age: error: ", "age-keygen: error: ", "age: "):
        if text.startswith(p):
            text = text[len(p):]
    return text[:300]

def _identity_fd(identities):

    r, w = os.pipe()
    try:
        os.write(w, "".join(i.secret + "\n" for i in identities).encode())
    finally:
        os.close(w)
    return r

def _run(args, data, identities=(), timeout=SMALL_TIMEOUT):
    fds = ()
    if identities:
        fd = _identity_fd(identities)
        args = args + ["-i", f"/dev/fd/{fd}"]
        fds = (fd,)
    try:
        p = subprocess.run(args, input=data, capture_output=True, env=_env(), pass_fds=fds, timeout=timeout, cwd="/")
    finally:
        for fd in fds:
            os.close(fd)
    return p

def _age(*a):
    return [os.path.join(bin_dir(), "age"), *a]

def _keygen(*a):
    return [os.path.join(bin_dir(), "age-keygen"), *a]

def _bech32_data(text, hrp):

    if text != text.lower() and text != text.upper():
        return None
    t = text.lower()
    pos = t.rfind("1")
    if t[:pos] != hrp or pos < 1 or len(t) - pos < 7:
        return None
    vals = [_BECH32.find(c) for c in t[pos + 1:]]
    if -1 in vals:
        return None
    gen = (0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3)
    chk = 1
    for v in [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp] + vals:
        top, chk = chk >> 25, (chk & 0x1ffffff) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if (top >> i) & 1 else 0
    if chk != 1:
        return None
    acc = bits = 0
    out = bytearray()
    for v in vals[:-6]:
        acc, bits = (acc << 5) | v, bits + 5
        if bits >= 8:
            bits -= 8
            out.append((acc >> bits) & 0xff)
    if bits >= 5 or (acc << (8 - bits)) & 0xff:
        return None
    return bytes(out)

def _classic_secret(text):

    data = _bech32_data(text, "age-secret-key-")
    return text.upper() if data is not None and len(data) == 32 else None

def _classic_public(text):
    data = _bech32_data(text, "age")
    return text.lower() if data is not None and len(data) == 32 else None

class Identity:

    __slots__ = ("kind", "secret", "_pub")

    def __init__(self, kind, secret, pub=None):
        self.kind, self.secret, self._pub = kind, secret, pub

    def __repr__(self):
        return f"<age {self.kind} identity>"

    __str__ = __repr__

    def public(self):

        if self._pub is None:
            p = _run(_keygen("-y"), (self.secret + "\n").encode())
            if p.returncode:
                raise AgeError("That is not a master key.")
            self._pub = p.stdout.decode().strip()
        return self._pub

class Recipient:
    __slots__ = ("kind", "text")

    def __init__(self, kind, text):
        self.kind, self.text = kind, text

    def __repr__(self):
        return f"<age {self.kind} recipient {self.text[:16]}...>"

    def __str__(self):
        return self.text

def is_pq_public(pub):
    return isinstance(pub, str) and pub.strip().startswith(PQ_PUBLIC)

def looks_like_secret(text):
    t = (text or "").strip()
    return t.startswith(SECRET_PREFIXES) and len(t) <= SECRET_MAX

def parse_identity(secret):

    if isinstance(secret, Identity):
        return secret
    t = (secret or "").strip()
    if t.startswith(PQ_SECRET):
        if not _PQ_SECRET_RE.fullmatch(t):
            raise AgeError("That is not an age secret key (it starts AGE-SECRET-KEY-PQ-1 or AGE-SECRET-KEY-1).")
        ident = Identity("pq", t)
        ident.public()
        return ident
    if t.startswith(CLASSIC_SECRET):
        canon = _classic_secret(t)
        if canon is None:
            raise AgeError("That is not an age secret key (it starts AGE-SECRET-KEY-PQ-1 or AGE-SECRET-KEY-1).")
        return Identity("x25519", canon)
    raise AgeError("That is not an age secret key (it starts AGE-SECRET-KEY-PQ-1 or AGE-SECRET-KEY-1).")

def parse_recipient(pub):

    if isinstance(pub, Recipient):
        return pub
    t = (pub or "").strip()
    if t.startswith(PQ_PUBLIC):
        if not _PQ_PUBLIC_RE.fullmatch(t):
            raise AgeError("That is not an age public key.")
        return Recipient("pq", t)
    canon = _classic_public(t)
    if canon is None:
        raise AgeError("That is not an age public key.")
    return Recipient("x25519", canon)

def check_recipient(pub):

    r = parse_recipient(pub)
    if r.kind == "pq":
        p = _run(_age("-e", "-r", r.text), b"")
        if p.returncode:
            raise AgeError("That is not an age public key: " + _words(p.stderr))
    return r

def generate_pq():

    p = _run(_keygen("-pq=true"), None)
    if p.returncode:
        raise AgeError("age-keygen failed: " + _words(p.stderr))
    secret = next((ln.strip() for ln in p.stdout.decode().splitlines() if ln.startswith(PQ_SECRET)), "")
    ident = parse_identity(secret)
    pub = ident.public()
    probe = os.urandom(16)
    if decrypt(encrypt(probe, [pub], floor=False), [ident]) != probe:
        raise AgeError("a new key did not open what was sealed to it")
    return secret, pub

def generate_classic():

    p = _run(_keygen("-pq=false"), None)
    if p.returncode:
        raise AgeError("age-keygen failed: " + _words(p.stderr))
    secret = next((ln.strip() for ln in p.stdout.decode().splitlines() if ln.startswith(CLASSIC_SECRET)), "")
    ident = parse_identity(secret)
    return ident.secret, ident.public()

def stanza_types(blob):

    head = bytes(blob[:1 << 16])
    if not head.startswith(b"age-encryption.org/v1\n"):
        return []
    out = []
    for line in head.split(b"\n")[1:]:
        if line.startswith(b"---"):
            break
        if line.startswith(b"-> "):
            out.append(line[3:].split(b" ", 1)[0].decode("ascii", "replace"))
    return out

def kind_of(blob):

    names = {"mlkem768x25519": "pq", "X25519": "x25519", "scrypt": "scrypt"}
    kinds = {names[s] for s in stanza_types(blob) if s in names}
    if not kinds:
        return ""
    return kinds.pop() if len(kinds) == 1 else "mixed"

def _recipients(recipients, floor):
    rs = [parse_recipient(r) for r in recipients]
    if not rs:
        raise AgeError("no recipient")
    kinds = {r.kind for r in rs}
    if len(kinds) > 1:
        raise AgeError("A file is sealed to one kind of key only: never to a post-quantum and a classic key together.")
    if "x25519" in kinds and floor and classical_refused():
        raise ClassicalRefused("Refused: nothing new is sealed to a classic (X25519) key here any more (this studio's "
                               "master key is post-quantum, or its upgrade to one isn't finished).")
    return rs, kinds.pop()

def _identities(identities):
    out = []
    for i in identities:
        out.append(i if isinstance(i, Identity) else parse_identity(i))
    return out

def encrypt(data, recipients, floor=True):

    rs, kind = _recipients(recipients, floor)
    args = _age("-e")
    for r in rs:
        args += ["-r", r.text]
    p = _run(args, bytes(data), timeout=max(SMALL_TIMEOUT, len(data) // (4 << 20)))
    if p.returncode:
        raise AgeError("Could not seal: " + _words(p.stderr))
    return p.stdout

def _pick(blob_head, identities):

    kind = kind_of(blob_head)
    ids = _identities(identities)
    if kind == "pq":
        return "pq", [i for i in ids if i.kind == "pq"]
    if kind == "x25519":
        return "x25519", [i for i in ids if i.kind == "x25519"]
    if kind == "scrypt":
        raise DecryptError("This file is sealed with a password, not a key.")
    if kind == "mixed":
        raise DecryptError("This file is sealed to both kinds of key, which Lumen Aureum never writes; not opened.")
    raise DecryptError("This is not an age file (or it is damaged).")

def decrypt(blob, identities):

    kind, ids = _pick(blob, identities)
    if not ids:
        raise DecryptError("No matching keys: this was sealed to the other kind of master key "
                           f"({'post-quantum' if kind == 'pq' else 'classic'}).", wrong_key=True)
    p = _run(_age("-d"), bytes(blob), identities=ids, timeout=max(SMALL_TIMEOUT, len(blob) // (4 << 20)))
    if p.returncode:
        w = _words(p.stderr)
        raise DecryptError("Could not decrypt: " + w, wrong_key=_no_match(w))
    return p.stdout

class _Prefixed:

    def __init__(self, head, rest):
        self.head, self.rest = head, rest

    def read(self, n=-1):
        if self.head:
            if n is None or n < 0:
                out, self.head = self.head + self.rest.read(), b""
                return out
            out, self.head = self.head[:n], self.head[n:]
            return out
        return self.rest.read(n) if n is not None else self.rest.read()

    def readinto(self, b):
        data = self.read(len(b))
        b[:len(data)] = data
        return len(data)

def _peek_header(reader):

    buf = b""
    while b"\n---" not in buf and len(buf) < (2 << 20):
        piece = reader.read(16384)
        if not piece:
            break
        buf += piece
    return buf, _Prefixed(buf, reader)

def _pump(reader, writer, stop):
    try:
        while not stop.is_set():
            piece = reader.read(1 << 20)
            if not piece:
                break
            writer.write(piece)
    finally:
        try:
            writer.close()
        except OSError:
            pass

def _stream(args, reader, writer, identities=()):

    fds = ()
    if identities:
        fd = _identity_fd(identities)
        args = args + ["-i", f"/dev/fd/{fd}"]
        fds = (fd,)
    try:
        p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_env(),
                             pass_fds=fds, cwd="/")
    finally:
        for fd in fds:
            os.close(fd)
    stop, box, err = threading.Event(), {}, []

    def feed():
        try:
            _pump(reader, p.stdin, stop)
        except BaseException as e:
            box["err"] = e
    t_err = threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True)
    t_in = threading.Thread(target=feed, daemon=True)
    t_err.start()
    t_in.start()
    try:
        while True:
            piece = p.stdout.read(1 << 20)
            if not piece:
                break
            writer.write(piece)
    except BaseException:
        stop.set()
        p.kill()
        raise
    finally:
        p.stdout.close()
        rc = p.wait()
        stop.set()
        t_in.join(timeout=60)
        t_err.join(timeout=60)
    if rc:
        w = _words(err[0] if err else b"")
        raise DecryptError("Could not decrypt: " + w, wrong_key=_no_match(w)) if "-d" in args else \
            AgeError("Could not seal: " + w)
    if "err" in box and not isinstance(box["err"], BrokenPipeError):
        raise box["err"]

def encrypt_io(reader, writer, recipients, floor=True):

    rs, kind = _recipients(recipients, floor)
    args = _age("-e")
    for r in rs:
        args += ["-r", r.text]
    _stream(args, reader, writer)

def decrypt_io(reader, writer, identities):
    head, whole = _peek_header(reader)
    kind, ids = _pick(head, identities)
    if not ids:
        raise DecryptError("No matching keys: this was sealed to the other kind of master key "
                           f"({'post-quantum' if kind == 'pq' else 'classic'}).", wrong_key=True)
    _stream(_age("-d"), whole, writer, identities=ids)

_ONE_SCRYPT = threading.Lock()

def passphrase_encrypt(data, password):
    from pyrage import passphrase
    with _ONE_SCRYPT:
        return passphrase.encrypt(bytes(data), password)

_WRAP = re.compile(rb"(age-encryption\.org/v1\n-> scrypt ([A-Za-z0-9+/]{22}) ([1-9][0-9]?)\n([A-Za-z0-9+/]{43})\n---) "
                   rb"([A-Za-z0-9+/]{43})\n(.{32,65552})", re.S)
WORK_HERE = 20

def passphrase_decrypt(blob, password):

    import base64
    import hmac
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    blob = bytes(blob)
    m = _WRAP.fullmatch(blob)
    if not m or int(m.group(3)) > WORK_HERE:
        from pyrage import passphrase
        with _ONE_SCRYPT:
            return passphrase.decrypt(blob, password)

    def b64(b):
        return base64.b64decode(b + b"=" * (-len(b) % 4), validate=True)
    n = 1 << int(m.group(3))
    salt = b"age-encryption.org/v1/scrypt" + b64(m.group(2))
    with _ONE_SCRYPT:
        wrap = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=8, p=1, maxmem=1024 * n + (1 << 21), dklen=32)
    try:
        file_key = ChaCha20Poly1305(wrap).decrypt(bytes(12), b64(m.group(4)), None)
        mac = HKDF(hashes.SHA256(), 32, salt=None, info=b"header").derive(file_key)
        if not hmac.compare_digest(hmac.digest(mac, m.group(1), "sha256"), b64(m.group(5))):
            raise DecryptError("The password wrap's header was changed.")
        body = m.group(6)
        payload = HKDF(hashes.SHA256(), 32, salt=body[:16], info=b"payload").derive(file_key)
        return ChaCha20Poly1305(payload).decrypt(bytes(11) + b"\x01", body[16:], None)
    except InvalidTag:
        raise DecryptError("Decryption failed: a wrong password, or a damaged wrap.") from None

