import base64
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import signal
import stat
import sys
import threading
import time
import urllib.parse
import zipfile
from pathlib import Path

PLUGIN_SIGNING_KEY_MLDSA87 = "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"
MLDSA_CONTEXT = b"lumenaureum-plugin"

FORMAT = "lumenaureum-plugin/1"
NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,39}")
VERSION_RE = re.compile(r"\d{1,6}(?:\.\d{1,6}){0,3}")
TITLE_MAX = 60
PART_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")
SHA_RE = re.compile(r"[0-9a-f]{64}")
MAX_MANIFEST = 256 * 1024
MAX_PACKAGE = 16 * 1024 * 1024
MAX_FILES = 400
MAX_FILE = 16 * 1024 * 1024
MAX_TOTAL = 48 * 1024 * 1024
MAX_DEPTH = 8
MAX_LINK = 2000
DEADLINE = 90
MAX_REDIRECTS = 3
LINK_PEER_OK = None
SETTING = "plugin_package_"
USER_AGENT = "LumenAureum-plugins"

NOT_PLUGIN = "That isn't a Lumen Aureum plugin, so nothing was added."
NO_KEY = "Plugins can't be added yet: this version of Lumen Aureum has no key to check them with."
UNSIGNED = "That plugin isn't signed, so it wasn't added. Only plugins signed by Lumen Aureum can be added."
OLD_SIGNATURE = ("That plugin is signed only with Lumen Aureum's older key, which this version no longer accepts, so it "
                 "wasn't added. Ask whoever made it for an updated package.")
BAD_SIG = "That plugin's signature doesn't match Lumen Aureum's key, so it wasn't added."
MISMATCH = "That plugin's files don't match what its signature covers, so it wasn't added."
NOT_SAFE = ("That plugin holds something a plugin never may (a link, or a file outside its own folder), so it wasn't "
            "added.")
TOO_BIG = "That plugin is larger than a plugin can be, so it wasn't added."
WITHDRAWN = ("Lumen Aureum withdrew {name} {version}, so it wasn't added. Add a newer version from Browse plugins, or "
             "from a newer file.")
NOT_LISTED = ("That plugin doesn't match the one on the plugin list, so it wasn't added. Browse plugins again, then add it "
              "from the list.")
WITHDRAWN_FILE = Path(__file__).resolve().with_name("plugin_withdrawn.json")

class Refused(Exception):

    def __init__(self, words, short="", why=""):
        super().__init__(words)
        self.words = words
        self.why = why
        self.short = short or "it didn't pass its checks"

def _vtuple(v):
    return tuple(int(n) for n in v.split("."))

def newer(a, b):

    ta, tb = _vtuple(a), _vtuple(b)
    n = max(len(ta), len(tb))
    return ta + (0,) * (n - len(ta)) > tb + (0,) * (n - len(tb))

def app_version():
    import about
    return about.version()

_VERSION_BASE = re.compile(r"(\d{1,6}(?:\.\d{1,6}){0,3})(?=$|[^\d.])")

def app_too_old(min_app, have=None):

    have = (app_version() if have is None else have or "").strip()
    if have == "dev":
        return False
    m = _VERSION_BASE.match(have)
    return m is None or newer(min_app, m.group(1))

def _path_ok(p, name):

    if not isinstance(p, str) or not p or len(p) > 400:
        return False
    parts = p.split("/")
    if len(parts) > MAX_DEPTH or not all(PART_RE.fullmatch(x) for x in parts):
        return False
    if len(parts) == 1:
        return p != "manifest.json"
    return parts[0] == f"{name}_assets"

def parse_manifest(raw):

    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_MANIFEST:
        raise Refused(TOO_BIG if raw and len(raw) > MAX_MANIFEST else NOT_PLUGIN)
    try:
        m = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Refused(NOT_PLUGIN) from None
    if not isinstance(m, dict) or m.get("format") != FORMAT:
        raise Refused(NOT_PLUGIN)
    name, version, min_app = m.get("name"), m.get("version"), m.get("min_app")
    if not (isinstance(name, str) and NAME_RE.fullmatch(name) and isinstance(version, str)
            and VERSION_RE.fullmatch(version) and isinstance(min_app, str) and VERSION_RE.fullmatch(min_app)):
        raise Refused(NOT_PLUGIN)
    files = m.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
        raise Refused(NOT_PLUGIN if not isinstance(files, list) or not files else TOO_BIG)
    out, seen, total = [], set(), 0
    for e in files:
        if not isinstance(e, dict):
            raise Refused(NOT_PLUGIN)
        p, size, sha = e.get("path"), e.get("size"), e.get("sha256")
        if not _path_ok(p, name):
            raise Refused(NOT_SAFE)
        if not (isinstance(size, int) and not isinstance(size, bool) and 0 <= size and isinstance(sha, str)
                and SHA_RE.fullmatch(sha)):
            raise Refused(NOT_PLUGIN)
        if size > MAX_FILE:
            raise Refused(TOO_BIG)
        if p.lower() in seen:
            raise Refused(NOT_SAFE)
        seen.add(p.lower())
        total += size
        out.append(dict(path=p, size=size, sha256=sha))
    if total > MAX_TOTAL:
        raise Refused(TOO_BIG)
    if f"{name}.py" not in {e["path"] for e in out}:
        raise Refused(NOT_PLUGIN)
    sig, pkg, sig_ml = m.get("signature", ""), m.get("package", ""), m.get("signature_mldsa87", "")
    if not isinstance(sig, str) or not isinstance(pkg, str) or not isinstance(sig_ml, str) or len(pkg) > MAX_LINK \
            or len(sig) > 200 or len(sig_ml) > 8000:
        raise Refused(NOT_PLUGIN)
    title = m.get("title")
    if title is not None and not title_ok(title):
        raise Refused(NOT_PLUGIN)
    lic, terms = m.get("license"), m.get("terms")
    if lic is not None and lic != "required":
        raise Refused(NOT_PLUGIN)
    if terms is not None and not (isinstance(terms, str) and terms in {e["path"] for e in out} and not is_code(terms)
                                  and "/" not in terms):
        raise Refused(NOT_PLUGIN)
    clean = dict(format=FORMAT, name=name, version=version, min_app=min_app,
                 files=sorted(out, key=lambda e: e["path"]), signature=sig)
    if title:
        clean["title"] = title
    if lic:
        clean["license"] = lic
    if terms:
        clean["terms"] = terms
    if sig_ml:
        clean["signature_mldsa87"] = sig_ml
    if pkg:
        clean["package"] = pkg
    return clean

def title_ok(title):

    return (isinstance(title, str) and 0 < len(title) <= TITLE_MAX and title.isprintable()
            and title == " ".join(title.split()))

def display_name(m):

    t = (m or {}).get("title")
    return t if title_ok(t) else (m or {}).get("name", "")

def files_digest(files):

    lines = "".join(f"{e['sha256']} {e['size']} {e['path']}\n" for e in sorted(files, key=lambda e: e["path"]))
    return hashlib.sha256(lines.encode("ascii")).hexdigest()

def signed_bytes(m):

    title = f"title {m['title']}\n" if m.get("title") else ""
    lic = f"license {m['license']}\n" if m.get("license") else ""
    terms = f"terms {m['terms']}\n" if m.get("terms") else ""
    return (f"{FORMAT}\nname {m['name']}\nversion {m['version']}\nmin_app {m['min_app']}\n{title}{lic}{terms}"
            f"files {files_digest(m['files'])}\n").encode("utf-8")

def needs_license(m):

    return (m or {}).get("license") == "required"

def _b64(text):
    return base64.b64decode(text, validate=True)

def verify_signature(m):

    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PublicKey
    no_key = Refused(NO_KEY, "this version has no key to check plugins with")
    bad = Refused(BAD_SIG, "its signature doesn't match Lumen Aureum's key")
    try:
        pub_ml = MLDSA87PublicKey.from_public_bytes(_b64(PLUGIN_SIGNING_KEY_MLDSA87)) if PLUGIN_SIGNING_KEY_MLDSA87 else None
    except (ValueError, TypeError):
        pub_ml = None
    if pub_ml is None:
        raise no_key
    if not m.get("signature_mldsa87"):
        if m.get("signature"):
            raise Refused(OLD_SIGNATURE, "it is signed only with the older key: it needs an updated package")
        raise Refused(UNSIGNED, "it isn't signed")
    data = signed_bytes(m)
    try:
        pub_ml.verify(_b64(m["signature_mldsa87"]), data, MLDSA_CONTEXT)
    except (ValueError, TypeError, InvalidSignature):
        raise bad from None

def sign_manifest(m, mldsa_key):

    m = dict(m)
    m.pop("signature", None)
    m.pop("signature_mldsa87", None)
    data = signed_bytes(m)
    m["signature_mldsa87"] = base64.b64encode(mldsa_key.sign(data, MLDSA_CONTEXT)).decode("ascii")
    mldsa_key.public_key().verify(_b64(m["signature_mldsa87"]), data, MLDSA_CONTEXT)
    return m

def withdrawn_list():

    try:
        raw = json.loads(WITHDRAWN_FILE.read_text())
    except (OSError, ValueError):
        return []
    out = []
    for e in (raw.get("withdrawn") if isinstance(raw, dict) else None) or []:
        if not isinstance(e, dict) or not NAME_RE.fullmatch(str(e.get("name") or "")):
            continue
        v, sha = e.get("version"), e.get("sha256")
        if isinstance(v, str) and VERSION_RE.fullmatch(v):
            out.append(dict(name=e["name"], version=v))
        elif isinstance(sha, str) and SHA_RE.fullmatch(sha):
            out.append(dict(name=e["name"], sha256=sha))
    return out

def is_withdrawn(name, version=None, package=None):

    sha = hashlib.sha256(package).hexdigest() if package is not None else None
    for e in withdrawn_list():
        if e["name"] != name:
            continue
        if "version" in e and version is not None and not newer(e["version"], version) and not newer(version, e["version"]):
            return True
        if "sha256" in e and sha is not None and e["sha256"] == sha:
            return True
    return False

def check_withdrawn(m, package=None):
    if is_withdrawn(m["name"], m["version"], package):
        raise Refused(WITHDRAWN.format(name=m["name"], version=m["version"]),
                      f"Lumen Aureum withdrew version {m['version']}: update it from Browse plugins")

def check_fits(m, taken):

    check_withdrawn(m)
    if m["name"] in taken:
        raise Refused(f"A plugin named {m['name']} is already part of Lumen Aureum, so this one wasn't added.",
                      "its name belongs to another plugin")
    have = app_version()
    if app_too_old(m["min_app"], have):
        raise Refused(f"That plugin needs Lumen Aureum {m['min_app']} or newer, and this studio runs {have}. Update "
                      "first, then add it again.", f"it needs Lumen Aureum {m['min_app']} or newer")

def check_files(m, files):

    want = {e["path"]: e for e in m["files"]}
    if set(files) != set(want):
        raise Refused(MISMATCH, "its files changed since it was added")
    for p, b in files.items():
        if len(b) != want[p]["size"] or hashlib.sha256(b).hexdigest() != want[p]["sha256"]:
            raise Refused(MISMATCH, "its files changed since it was added")

def _zip_name_ok(n):
    if not n or len(n) > 400 or n.startswith("/") or "\\" in n or ":" in n.split("/")[0]:
        return False
    return all(x not in ("", ".", "..") for x in n.split("/"))

def read_zip(data):

    if len(data) > MAX_PACKAGE:
        raise Refused(TOO_BIG)
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError, EOFError):
        raise Refused(NOT_PLUGIN) from None
    if len(infos) > MAX_FILES * 2 + 1:
        raise Refused(TOO_BIG)
    files, total = {}, 0
    for info in infos:
        n = info.filename
        mode = info.external_attr >> 16
        if info.flag_bits & 0x1:
            raise Refused(NOT_PLUGIN)
        if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode))):
            raise Refused(NOT_SAFE)
        if n.endswith("/"):
            if not _zip_name_ok(n[:-1]):
                raise Refused(NOT_SAFE)
            continue
        if not _zip_name_ok(n) or n in files:
            raise Refused(NOT_SAFE)
        if len(files) >= MAX_FILES + 1 or info.file_size > MAX_FILE:
            raise Refused(TOO_BIG)
        try:
            with zf.open(info) as fh:
                b = fh.read(MAX_FILE + 1)
        except (zipfile.BadZipFile, NotImplementedError, ValueError, OSError, EOFError, RuntimeError):
            raise Refused(NOT_PLUGIN) from None
        except Exception:
            raise Refused(NOT_PLUGIN) from None
        total += len(b)
        if len(b) > MAX_FILE or total > MAX_TOTAL:
            raise Refused(TOO_BIG)
        files[n] = b
    return files.pop("manifest.json", None), files

def verify_package(data, manifest=None, taken=()):

    raw, files = read_zip(data)
    if manifest is None:
        if raw is None:
            raise Refused(NOT_PLUGIN)
        manifest = parse_manifest(raw)
    verify_signature(manifest)
    check_files(manifest, files)
    check_fits(manifest, taken)
    check_withdrawn(manifest, data)
    return manifest, files

SEALED_PURPOSE = "plugin"
SEALED_ELSEWHERE = ("That plugin file was made for another studio, so it wasn't added. Ask the seller for a copy made "
                    "with this studio's plugin key, shown under Add a plugin.")
SEALED_BAD = "That plugin file is damaged or was changed after it was made, so it wasn't added."

def max_sealed():
    from latens_arca import signata
    return signata.PURPOSES[SEALED_PURPOSE].max_len

def is_sealed(data):

    return bytes(data[:3]) == b"LAS"

def _public_raw(k):
    import studiokey
    return studiokey.public_raw(k)

def studio_pem(con, create=False):

    import studiokey
    return studiokey.current_pem(*studiokey.db_access(con), create=create)

def studio_keys(con):

    import studiokey
    return studiokey.opening_keys(studiokey.db_access(con)[0])

def plugin_key(con, create=True):

    import studiokey
    pem = studio_pem(con, create=create)
    return studiokey.public_b64(pem) if pem else ""

OLD_PLUGIN_KEY = ("That is a studio's plugin key from before Lumen Aureum 1.8, which nothing seals to any more. Copy the "
                  "studio's current plugin key from Settings, Plugins.")

def public_from_text(text):

    t = (text or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{87}", t):
        raise ValueError(OLD_PLUGIN_KEY)
    if not re.fullmatch(r"[A-Za-z0-9_-]{130}", t):
        raise ValueError("not a plugin key")
    raw = base64.urlsafe_b64decode(t + "==")
    if len(raw) != 97 or raw[0] != 0x04:
        raise ValueError("not a plugin key")
    return raw

def seal_package(public_raw, package, size=0):

    from latens_arca import signata
    package = bytes(package)
    if not package or len(package) > MAX_PACKAGE:
        raise ValueError("the package is empty or larger than a plugin can be")
    head = json.dumps(dict(v=1, id=secrets.token_hex(16), package=base64.b64encode(package).decode("ascii")),
                      separators=(",", ":"))[:-1] + ',"pad":"'
    tail = '"}'
    over = signata.studio_overhead()
    pad = max(0, min(int(size or 0), max_sealed()) - over - len(head) - len(tail))
    return signata.seal_studio(SEALED_PURPOSE, bytes(public_raw), (head + "0" * pad + tail).encode("ascii"))

def open_sealed(data, keys, extra=None):

    from latens_arca import signata
    if len(data) > max_sealed():
        raise Refused(TOO_BIG)
    try:
        pt = signata.open_studio(SEALED_PURPOSE, keys or {}, bytes(data))
    except signata.SealedError as e:
        if e.code == "E_KID":
            raise Refused(SEALED_ELSEWHERE, "it was sealed for another studio") from None
        if e.code in ("E_VERSION", "E_PURPOSE", "E_MODE", "E_SCOPE"):
            raise Refused(NOT_PLUGIN) from None
        raise Refused(SEALED_BAD, "it was damaged or changed after it was sealed") from None
    try:
        body = json.loads(pt.decode("utf-8"))
        ok = isinstance(body, dict) and body.get("v") == 1 and isinstance(body.get("id"), str) \
            and re.fullmatch(r"[0-9a-f]{32}", body["id"]) and isinstance(body.get("package"), str)
        package = base64.b64decode(body["package"], validate=True) if ok else b""
    except (UnicodeDecodeError, ValueError, RecursionError):
        package = b""
    if not package:
        raise Refused(NOT_PLUGIN)
    seller = body.get("seller")
    if extra is not None and isinstance(seller, str) and 0 < len(seller) <= MAX_LINK:
        extra["seller"] = seller
    lic = body.get("license")
    if extra is not None and isinstance(lic, dict):
        extra["license"] = lic
    orders = body.get("orders")
    if extra is not None and isinstance(orders, list) and 0 < len(orders) <= 4 and \
            all(isinstance(x, str) and 0 < len(x) <= 60 for x in orders):
        extra["orders"] = orders
    return package

def verify_any(data, keys, taken=(), extra=None):

    if is_sealed(data):
        data = open_sealed(data, keys, extra)
    m, files = verify_package(data, taken=taken)
    return m, data, files

def _get(url, cap, deadline, what="The plugin", nothing="Nothing was added."):

    import calsend
    low = nothing[:1].lower() + nothing[1:].rstrip(".")
    for _ in range(MAX_REDIRECTS + 1):
        try:
            st, hd, body = calsend.fetch("GET", url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
                                         max_body=cap, deadline=deadline, too_big="it was larger than a plugin can be",
                                         peer_ok=LINK_PEER_OK or calsend.not_this_machine)
        except calsend.SendError as e:
            raise Refused(f"{what} couldn't be downloaded: {e.words}. {nothing}", why=e.words) from None
        except ValueError:
            raise Refused(f"That {what.split(' ', 1)[-1]} link isn't a complete address. {nothing}") from None
        if st in (301, 302, 303, 307, 308) and hd.get("location"):
            try:
                url = urllib.parse.urljoin(url, hd["location"])
                https = urllib.parse.urlsplit(url).scheme.lower() == "https"
            except ValueError:
                https = False
            if not https:
                raise Refused(f"{what} link sent the studio to an address that isn't https://, so {low}.")
            continue
        if st != 200:
            why = "the server answered with an error"
            raise Refused(f"{what} couldn't be downloaded: {why}. {nothing}", why=why)
        return url, body
    raise Refused(f"{what} link sent the studio on to other addresses too many times, so {low}.")

def link_for_history(url):

    try:
        u = urllib.parse.urlsplit((url or "").strip())
        host = u.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        port = f":{u.port}" if u.port else ""
    except ValueError:
        return "a link"
    return f"{u.scheme.lower()}://{host}{port}{u.path}"[:300] if host else "a link"

def from_link(url, taken=(), keys=None, listed=None, extra=None):

    url = (url or "").strip()
    try:
        https = urllib.parse.urlsplit(url).scheme.lower() == "https"
    except ValueError:
        https = False
    if len(url) > MAX_LINK or not https:
        raise Refused("A plugin link must start with https://. Nothing was added.")
    deadline = time.monotonic() + DEADLINE
    final, raw = _get(url, max(MAX_MANIFEST, max_sealed()), deadline)
    if is_sealed(raw):
        if listed:
            raise Refused(NOT_LISTED)
        return verify_any(raw, keys, taken, extra)
    m = parse_manifest(raw)
    verify_signature(m)
    if listed and (m["name"] != listed["name"] or m["version"] != listed["version"]):
        raise Refused(NOT_LISTED)
    check_fits(m, taken)
    if not m.get("package"):
        raise Refused(NOT_PLUGIN)
    try:
        purl = urllib.parse.urljoin(final, m["package"])
        https = urllib.parse.urlsplit(purl).scheme.lower() == "https"
    except ValueError:
        https = False
    if not https:
        raise Refused("A plugin's package must be at an https:// address, so nothing was added.")
    _final, data = _get(purl, MAX_PACKAGE, deadline)
    if listed and hashlib.sha256(data).hexdigest() != listed["sha256"]:
        raise Refused(NOT_LISTED)
    m, files = verify_package(data, manifest=m, taken=taken)
    return m, data, files

def home():

    import db
    return Path(db.DB_PATH).parent / "plugins"

def record(m, data, source):

    from datetime import datetime
    return json.dumps(dict(manifest=m, package=base64.b64encode(data).decode("ascii"),
                           added=datetime.now().isoformat(timespec="seconds"), source=source))

def stored(con):

    out = {}
    for k, v in con.execute("SELECT key, value FROM settings WHERE key LIKE 'plugin\\_package\\_%' ESCAPE '\\'"):
        name = k[len(SETTING):]
        try:
            r = json.loads(v)
            out[name] = dict(manifest=r["manifest"], package=base64.b64decode(r["package"]), added=r.get("added", ""),
                             source=r.get("source", ""))
        except (ValueError, KeyError, TypeError):
            out[name] = dict(manifest=None, package=b"", added="", source="")
    return out

def switched_on(con, name):

    r = con.execute("SELECT value FROM settings WHERE key=?", (f"plugin_on_{name}",)).fetchone()
    return bool(r) and r[0] == "1"

def checked(con, taken=()):

    good, bad = [], []
    for name, r in sorted(stored(con).items()):
        if not NAME_RE.fullmatch(name or ""):
            continue
        try:
            m = parse_manifest(json.dumps(r["manifest"]).encode())
            if m["name"] != name or not r["package"]:
                raise Refused(MISMATCH, "its record in the studio is damaged: add it again")
            m, files = verify_package(r["package"], manifest=m, taken=taken)
            if needs_license(m):
                import plugin_license as L
                if not L.best(con, name):
                    raise Refused(L.NEEDED, L.SHORT)
        except Refused as e:
            bad.append((name, e.short))
            continue
        except (TypeError, ValueError, RecursionError):
            bad.append((name, "its record in the studio is damaged: add it again"))
            continue
        good.append(dict(name=name, version=m["version"], code=files[f"{name}.py"], files=files,
                         on=switched_on(con, name), title=m.get("title", ""), licensed=needs_license(m)))
    return good, bad

FILES_PREFIX = "lumenaureum-plugin-files-"
_FILES_DIR = []
_NO_SHM = []

def _files_base():
    shm = Path("/dev/shm")
    if not _NO_SHM and shm.is_dir() and os.access(shm, os.W_OK | os.X_OK):
        return shm
    import tempfile
    return Path(tempfile.gettempdir())

def _clear_stale(base):

    try:
        entries = os.listdir(base)
    except OSError:
        return
    for n in entries:
        if not n.startswith(FILES_PREFIX):
            continue
        try:
            pid = int(n[len(FILES_PREFIX):].split("-")[0])
            st_ = os.lstat(base / n)
        except (ValueError, OSError):
            continue
        if st_.st_uid != os.getuid() or not stat.S_ISDIR(st_.st_mode) or pid == os.getpid():
            continue
        try:
            os.kill(pid, 0)
            continue
        except ProcessLookupError:
            pass
        except OSError:
            continue
        shutil.rmtree(base / n, ignore_errors=True)

def files_dir():

    if _FILES_DIR and _FILES_DIR[0].is_dir():
        return _FILES_DIR[0]
    import atexit
    import tempfile
    base = _files_base()
    _clear_stale(base)
    d = Path(tempfile.mkdtemp(prefix=f"{FILES_PREFIX}{os.getpid()}-", dir=base))
    _FILES_DIR[:] = [d]
    atexit.register(shutil.rmtree, d, True)
    return d

def is_code(path):

    return path.lower().endswith(".py")

def unpack_files(name, files):

    try:
        return _unpack(name, files)
    except OSError:
        if _NO_SHM or not str(files_dir()).startswith("/dev/shm/"):
            raise
        _gone(files_dir() / name)
        _NO_SHM.append(True)
        _FILES_DIR[:] = []
        return _unpack(name, files)

def _unpack(name, files):
    folder = files_dir() / name
    _gone(folder)
    folder.mkdir(mode=0o700)
    for rel, b in sorted(files.items()):
        if is_code(rel) or not _path_ok(rel, name):
            continue
        t = folder / rel
        t.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(t, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(b)
    return folder / f"{name}.py"

def _gone(p):

    if p.is_symlink() or p.is_file():
        p.unlink()
    elif p.exists():
        shutil.rmtree(p)

def retire_folder(aside=None):

    root = home()
    if root.is_symlink() or not root.is_dir():
        return False
    if aside is not None:
        os.replace(root, Path(aside) / "plugins")
        return True
    changed = False
    for entry in sorted(os.listdir(root)):
        p_ = root / entry
        if NAME_RE.fullmatch(entry) or entry.startswith((".new-", ".old-")):
            if p_.is_dir() or p_.is_symlink():
                _gone(p_)
                changed = True
    try:
        root.rmdir()
        changed = True
    except OSError:
        pass
    return changed

def after_restore(key, aside=None):

    retire_folder(aside)

def can_restart():

    if "gunicorn" not in sys.modules or os.environ.get("CRM_TESTING"):
        return False
    ppid = os.getppid()
    try:
        cmd = Path(f"/proc/{ppid}/cmdline").read_bytes()
    except OSError:
        return False
    return ppid > 0 and b"gunicorn" in cmd

def restart_soon():

    if not can_restart():
        return False
    ppid = os.getppid()

    def later():
        time.sleep(1.5)
        try:
            os.kill(ppid, signal.SIGHUP)
        except OSError:
            pass
    threading.Thread(target=later, name="plugin-restart", daemon=True).start()
    return True

