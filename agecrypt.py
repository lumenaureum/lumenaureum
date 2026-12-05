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

def verified_dir(d):

    pins = PINS.get(arch())
    if not pins:
        return False
    try:
        return all(_sha(Path(d) / n) == pins[n] for n in ("age", "age-keygen"))
    except OSError:
        return False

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

class Identity:

    __slots__ = ("kind", "secret", "_pub", "_py")

    def __init__(self, kind, secret, pub=None, py=None):
        self.kind, self.secret, self._pub, self._py = kind, secret, pub, py

    def __repr__(self):
        return f"<age {self.kind} identity>"

    __str__ = __repr__

    def public(self):
        if self._pub is None:
            if self.kind == "pq":
                p = _run(_keygen("-y"), (self.secret + "\n").encode())
                if p.returncode:
                    raise AgeError("That is not a master key.")
                self._pub = p.stdout.decode().strip()
            else:
                self._pub = str(self._py.to_public())
        return self._pub

class Recipient:
    __slots__ = ("kind", "text", "_py")

    def __init__(self, kind, text, py=None):
        self.kind, self.text, self._py = kind, text, py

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
        from pyrage import x25519
        try:
            py = x25519.Identity.from_str(t)
        except Exception as e:
            raise AgeError("That is not an age secret key (it starts AGE-SECRET-KEY-PQ-1 or AGE-SECRET-KEY-1).") from e
        return Identity("x25519", t, py=py)
    raise AgeError("That is not an age secret key (it starts AGE-SECRET-KEY-PQ-1 or AGE-SECRET-KEY-1).")

def parse_recipient(pub):

    if isinstance(pub, Recipient):
        return pub
    t = (pub or "").strip()
    if t.startswith(PQ_PUBLIC):
        if not _PQ_PUBLIC_RE.fullmatch(t):
            raise AgeError("That is not an age public key.")
        return Recipient("pq", t)
    from pyrage import x25519
    try:
        return Recipient("x25519", t, x25519.Recipient.from_str(t))
    except Exception as e:
        raise AgeError("That is not an age public key.") from e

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

    from pyrage import x25519
    i = x25519.Identity.generate()
    return str(i), str(i.to_public())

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
    if kind == "x25519":
        import pyrage
        return pyrage.encrypt(bytes(data), [r._py for r in rs])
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
    if kind == "x25519":
        import pyrage
        try:
            return pyrage.decrypt(bytes(blob), [i._py for i in ids])
        except Exception as e:
            raise DecryptError("Could not decrypt: " + (str(e) or e.__class__.__name__),
                               wrong_key=_no_match(str(e))) from e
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
    if kind == "x25519":
        import pyrage
        return pyrage.encrypt_io(reader, writer, [r._py for r in rs])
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
    if kind == "x25519":
        import pyrage
        try:
            return pyrage.decrypt_io(whole, writer, [i._py for i in ids])
        except Exception as e:
            raise DecryptError("Could not decrypt: " + (str(e) or e.__class__.__name__),
                               wrong_key=_no_match(str(e))) from e
    _stream(_age("-d"), whole, writer, identities=ids)

def passphrase_encrypt(data, password):
    from pyrage import passphrase
    return passphrase.encrypt(bytes(data), password)

def passphrase_decrypt(blob, password):

    from pyrage import passphrase
    return passphrase.decrypt(bytes(blob), password)

