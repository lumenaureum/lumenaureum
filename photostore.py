import hashlib
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_DATA = Path(os.environ.get("CRM_DB", Path(__file__).resolve().parent / "data" / "crm.db")).parent
PHOTOS_ROOT = Path(os.environ.get("CRM_PHOTOS_ROOT", _DATA / "photos"))
ROOT = PHOTOS_ROOT / "sealed"
MAGIC = b"LAP1"
REC = 1 << 20
PIECE = 8 * REC
MAX_FILE = 4 << 30

KINDS = {"raw": "Originals", "export": "Selection"}
ORIGINALS, SELECTION = "raw", "export"

VERSION = "version"
UPLOAD_KINDS = (ORIGINALS, SELECTION, VERSION)
BUCKET_KINDS = {"originals": (ORIGINALS,), "selection": (SELECTION, VERSION)}

MARKS = ("client", "retouch", "retouched")

OTHER_KINDS = {"receipt": "Receipts"}

def _utc_now():

    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

SCHEMA = """CREATE TABLE IF NOT EXISTS photo_files (
  id TEXT PRIMARY KEY, session_id INTEGER REFERENCES sessions(id) ON DELETE CASCADE, kind TEXT NOT NULL,
  name TEXT NOT NULL, size INTEGER NOT NULL, received INTEGER DEFAULT 0, ct_len INTEGER DEFAULT 0, records INTEGER DEFAULT 0,
  fkey TEXT NOT NULL, state TEXT DEFAULT 'partial', created TEXT DEFAULT CURRENT_TIMESTAMP, done_at TEXT, mirrored TEXT);
CREATE INDEX IF NOT EXISTS photo_files_sid ON photo_files(session_id, kind);
CREATE TABLE IF NOT EXISTS photo_deleted (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS photo_orphans (id TEXT PRIMARY KEY, first_seen TEXT NOT NULL);"""
UNIQUE = "CREATE UNIQUE INDEX IF NOT EXISTS photo_files_name ON photo_files(session_id, kind, name)"

def migrate(con):

    con.executescript(SCHEMA)
    for sid, kind, name in con.execute("""SELECT session_id, kind, name FROM photo_files GROUP BY session_id, kind, name
                                          HAVING COUNT(*) > 1""").fetchall():
        rows = con.execute("""SELECT * FROM photo_files WHERE session_id=? AND kind=? AND name=?
                              ORDER BY state='done' DESC, received DESC""", (sid, kind, name)).fetchall()
        for r in rows[1:]:
            delete(con, r)
    con.execute(UNIQUE)
    con.commit()

def ensure_trail(con):

    if "key_trail" not in [r[1] for r in con.execute("PRAGMA table_info(photo_files)")]:
        con.execute("ALTER TABLE photo_files ADD COLUMN key_trail TEXT DEFAULT '[]'")

def trail_tag(fkey, fid):

    import hmac
    return hmac.new(bytes.fromhex(fkey), b"lumen-aureum key trail|" + fid.encode(), hashlib.sha256).hexdigest()

def key_trail(row):
    import json
    try:
        t = json.loads(row["key_trail"] or "[]")
    except (IndexError, KeyError, ValueError, TypeError):
        return []
    return [x for x in t if isinstance(x, str)] if isinstance(t, list) else []

class UploadError(ValueError):
    pass

_DIRECTION = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
NAME_MAX = 200

def clean_name(name):

    name = _DIRECTION.sub("", (name or "").split("/")[-1].split("\\")[-1])
    name = re.sub(r"[\x00-\x1f\x7f/\\]", "_", name).strip().lstrip(".")
    if not name:
        raise UploadError("A file needs a name.")
    if len(name) <= NAME_MAX:
        return name

    stem, ext = os.path.splitext(name)
    if len(ext) > 10 or not ext[1:].isalnum():
        stem, ext = name, ""
    tag = "~" + hashlib.sha256(name.encode("utf-8", "surrogatepass")).hexdigest()[:10]
    return stem[:NAME_MAX - len(tag) - len(ext)].rstrip() + tag + ext

def path_of(fid):
    if not re.fullmatch(r"[0-9a-f]{32}", fid or ""):
        raise UploadError("bad file id")
    return ROOT / fid[:2] / f"{fid}.lap"

def _aad(fid, index, last):
    return f"{fid}:{index}:{'last' if last else 'more'}".encode()

class DiskFull(UploadError):
    pass

def _write_all(fd, data):

    view = memoryview(data)
    while view:
        try:
            n = os.write(fd, view)
        except OSError as e:
            import errno
            if e.errno in (errno.ENOSPC, errno.EDQUOT):
                raise DiskFull("The photos folder is full. Free some space (or give it more), then drop the file again: "
                               "it carries on from where it stopped.") from e
            raise
        if n <= 0:
            raise DiskFull("The photos folder is full. Free some space, then drop the file again.")
        view = view[n:]

def _rec_len(b4):

    if len(b4) != 4:
        raise ValueError("a sealed photo is cut short")
    n = int.from_bytes(b4, "big")
    if not 16 < n <= REC + 16:
        raise ValueError("a sealed photo has a record of the wrong length")
    return n

def _nonce(index):
    return b"\0\0\0\0" + index.to_bytes(8, "big")

def key_path(fid):
    return path_of(fid).with_suffix(".key")

def write_key(row, master_pub, label="", path=None):

    import agecrypt
    if not master_pub:
        return
    body = key_body(row, label)
    p = Path(path) if path else key_path(row["id"])
    write_key_bytes(p, agecrypt.encrypt(body, [master_pub]))

def key_body(row, label=""):

    import json
    return json.dumps(dict(v=1, id=row["id"], session=row["session_id"], label=label, kind=row["kind"], name=row["name"],
                           size=row["size"], fkey=row["fkey"], trail=key_trail(row))).encode()

def write_key_bytes(p, data):

    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()
    try:
        dfd = os.open(p.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass

def label_of(con, row):

    if row["session_id"] is None:
        return OTHER_KINDS.get(row["kind"], "")
    try:
        lab = con.execute("""SELECT h.name, s.type, s.shoot_date FROM sessions s JOIN households h ON h.id=s.household_id
                             WHERE s.id=?""", (row["session_id"],)).fetchone()
    except Exception:
        lab = None
    return " - ".join(str(v) for v in lab if v) if lab else ""

def reseal_keys(con, master_pub, errors=None):

    n = 0
    for r in con.execute("SELECT * FROM photo_files WHERE state='done' AND fkey != ''").fetchall():
        try:
            write_key(r, master_pub, label_of(con, r))
        except Exception:
            if errors is not None:
                errors.append(r["name"])
            continue
        n += 1
    return n

def read_file_plain(path, fid, fkey, out, size=None):

    aes = AESGCM(bytes.fromhex(fkey))
    total = 0
    with open(path, "rb") as f:
        if f.read(4) != MAGIC:
            raise ValueError("not a sealed photo")
        index, nxt = 0, f.read(4)
        if not nxt:
            raise ValueError("a sealed photo with no records")
        while nxt:
            n = _rec_len(nxt)
            ct = f.read(n)
            if len(ct) != n:
                raise ValueError("a sealed photo is cut short")
            nxt = f.read(4)
            if nxt and len(ct) != REC + 16:
                raise ValueError("a sealed photo has a short record before its last")
            pt = aes.decrypt(_nonce(index), ct, _aad(fid, index, not nxt))
            total += len(pt)
            out.write(pt)
            index += 1
    if size is not None and total != int(size):
        raise ValueError("a sealed photo is not the size it was")

def start(con, sid, kind, name, size, create=True, master_pub=None, label="", version_of=None):

    if kind not in UPLOAD_KINDS:
        raise UploadError("Unknown kind of photo.")
    name = clean_name(name)
    if not isinstance(size, int) or not 0 < size <= MAX_FILE:
        raise UploadError("Files from 1 byte to 4 GB.")
    get = lambda: con.execute("SELECT * FROM photo_files WHERE session_id=? AND kind=? AND name=?", (sid, kind, name)).fetchone()
    r = get()
    if r and r["state"] == "sealed" and create:

        con.execute("UPDATE photo_files SET name=? WHERE id=? AND state='sealed'",
                    (_aside_name(con, sid, kind, r["name"]), r["id"]))
        r = None
    if not r and create:
        con.execute("""INSERT INTO photo_files (id, session_id, kind, name, size, fkey, version_of, created)
                       VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(session_id, kind, name) DO NOTHING""",
                    (secrets.token_hex(16), sid, kind, name, size, secrets.token_bytes(32).hex(),
                     version_of if kind == VERSION else None, _utc_now()))
        con.commit()
        r = get()
        if r and r["received"] == 0:
            write_key(r, master_pub, label)
    elif r and create:
        r = restart_if_diverged(con, r, master_pub, label)
    if not r:
        raise Gone("That file was deleted here; drop it again to upload it again.")
    if r["size"] != size:
        raise UploadError(different_words(kind, name))
    return r

SEALED_COPY = " (sealed copy)"

def _aside_name(con, sid, kind, name):

    stem, ext = os.path.splitext(name)
    stem = stem[:NAME_MAX - 30]
    n = 1
    while True:
        cand = f"{stem}{SEALED_COPY if n == 1 else f' (sealed copy {n})'}{ext}"
        if not con.execute("SELECT 1 FROM photo_files WHERE session_id=? AND kind=? AND name=?", (sid, kind, cand)).fetchone():
            return cand
        n += 1

def different_words(kind, name):

    if kind == ORIGINALS:
        return (f"A different {name} is already in Originals. Originals keeps what it has and is only ever added to: rename "
                "the new file to keep it too.")
    if kind == VERSION:
        return (f"A newer version named {name} is already here. Give the new file another name (like "
                f"{os.path.splitext(name)[0]}-2{os.path.splitext(name)[1]}) to add it on top.")
    return f"A different {name} is already here. Delete it first to replace it, or add it as a newer version."

def keep(con, kind, name, data, master_pub=None, label=""):

    import io
    if kind not in OTHER_KINDS:
        raise UploadError("Unknown kind of file.")
    if not data or len(data) > MAX_FILE:
        raise UploadError("Files from 1 byte to 4 GB.")
    fid = secrets.token_hex(16)
    con.execute("INSERT INTO photo_files (id, session_id, kind, name, size, fkey, created) VALUES (?,NULL,?,?,?,?,?)",
                (fid, kind, clean_name(name), len(data), secrets.token_bytes(32).hex(), _utc_now()))
    con.commit()
    row = con.execute("SELECT * FROM photo_files WHERE id=?", (fid,)).fetchone()
    write_key(row, master_pub, label)
    append(con, row, 0, io.BytesIO(data), len(data), master_pub=master_pub, label=label)
    return con.execute("SELECT * FROM photo_files WHERE id=?", (fid,)).fetchone()

class Gone(UploadError):
    pass

def _on_disk(fid):
    try:
        return path_of(fid).stat().st_size
    except FileNotFoundError:
        return 0

def restart_if_diverged(con, row, master_pub=None, label=""):

    if row["state"] != "partial" or _on_disk(row["id"]) == row["ct_len"]:
        return row
    p = path_of(row["id"])
    if p.exists():
        with open(p, "r+b") as f:
            f.truncate(0)
            f.flush(); os.fsync(f.fileno())
    cur = con.execute("""UPDATE photo_files SET fkey=?, received=0, ct_len=0, records=0 WHERE id=? AND state='partial'
                         AND received=?""", (secrets.token_bytes(32).hex(), row["id"], row["received"]))
    con.commit()
    row = con.execute("SELECT * FROM photo_files WHERE id=?", (row["id"],)).fetchone()
    if cur.rowcount == 1 and row:
        write_key(row, master_pub, label)
    return row

def append(con, row, offset, stream, length, master_pub=None, label=""):

    fid, size = row["id"], row["size"]
    if row["state"] == "partial" and _on_disk(fid) != row["ct_len"]:
        restart_if_diverged(con, row, master_pub, label)
        raise UploadError("resume at 0")
    start_at = row["received"]
    if row["state"] != "partial" or offset != start_at:
        raise UploadError(f"resume at {row['received']}")
    if length <= 0 or offset + length > size:
        raise UploadError("That piece doesn't fit the file.")
    p = path_of(fid)
    p.parent.mkdir(parents=True, exist_ok=True)
    aes = AESGCM(bytes.fromhex(row["fkey"]))
    index, received, ct_len = row["records"], row["received"], row["ct_len"]
    fd = os.open(p, os.O_RDWR | (os.O_CREAT if row["ct_len"] == 0 else 0), 0o600)
    import fcntl
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        if os.fstat(fd).st_size != ct_len:
            raise UploadError("resume at -1")

        if ct_len == 0:
            _write_all(fd, MAGIC)
            ct_len = len(MAGIC)
        os.lseek(fd, ct_len, os.SEEK_SET)
        left, buf = length, bytearray()
        try:
            while left > 0 or buf:
                want = min(REC - len(buf), left)
                if want > 0:
                    piece = stream.read(want)
                    if not piece:
                        raise UploadError("The upload stopped part way; it resumes from the last whole piece.")
                    buf += piece
                    left -= len(piece)
                last = received + len(buf) == size
                if len(buf) == REC or last:
                    ct = aes.encrypt(_nonce(index), bytes(buf), _aad(fid, index, last))
                    _write_all(fd, len(ct).to_bytes(4, "big") + ct)
                    ct_len += 4 + len(ct)
                    received += len(buf)
                    index += 1
                    buf = bytearray()
                elif left == 0:
                    break
        finally:
            os.ftruncate(fd, ct_len)
            os.fsync(fd)
            done = received == size
            cur = con.execute("""UPDATE photo_files SET received=?, ct_len=?, records=?, state=?,
                                 done_at=CASE WHEN ? THEN ? END WHERE id=? AND received=? AND state='partial'""",
                              (received, ct_len, index, "done" if done else "partial", done, _utc_now(), fid, start_at))
            con.commit()
            if cur.rowcount != 1:
                raise UploadError("resume at -1")
    finally:
        os.close(fd)
    return received

def read_plain(row, out):

    for b in iter_plain(row):
        out.write(b)

def iter_plain(row):

    aes = AESGCM(bytes.fromhex(row["fkey"]))
    if row["state"] != "done":
        raise UploadError("That file isn't complete yet.")
    total = 0
    with open(path_of(row["id"]), "rb") as f:
        if f.read(4) != MAGIC:
            raise ValueError("not a sealed photo")
        for index in range(row["records"]):
            n = _rec_len(f.read(4))
            if n != REC + 16 and index < row["records"] - 1:
                raise ValueError("a sealed photo has a short record before its last")
            ct = f.read(n)
            if len(ct) != n:
                raise ValueError("a sealed photo is cut short")
            pt = aes.decrypt(_nonce(index), ct, _aad(row["id"], index, index == row["records"] - 1))
            total += len(pt)
            yield pt
    if total != row["size"]:
        raise ValueError("a sealed photo is not the size it was")

def verify(row):

    for _ in iter_plain(row):
        pass

def plain_bytes(row):
    return b"".join(iter_plain(row))

class PlainReader:

    def __init__(self, row):
        self._it, self._buf = iter_plain(row), b""

    def read(self, n=-1):
        while n < 0 or len(self._buf) < n:
            try:
                self._buf += next(self._it)
            except StopIteration:
                break
        if n < 0:
            out, self._buf = self._buf, b""
        else:
            out, self._buf = self._buf[:n], self._buf[n:]
        return out

def files(con, sid, kind=None, done_only=False):
    sql = "SELECT * FROM photo_files WHERE session_id=?" + (" AND kind=?" if kind else "") + (" AND state='done'" if done_only else "")
    return con.execute(sql + " ORDER BY kind, name", (sid, kind) if kind else (sid,)).fetchall()

def delete(con, row, commit=True):

    gone = [row["id"]]
    if row["kind"] in (SELECTION, VERSION) and _has_col(con, "version_of"):
        gone += [r[0] for r in con.execute("SELECT id FROM photo_files WHERE version_of=?", (row["id"],))]
    for fid in gone:
        con.execute("DELETE FROM photo_files WHERE id=?", (fid,))
        con.execute("INSERT OR IGNORE INTO photo_deleted (id) VALUES (?)", (fid,))
    if not commit:
        return gone
    con.commit()
    destroy_files(gone)
    return []

def _has_col(con, col):
    return col in [r[1] for r in con.execute("PRAGMA table_info(photo_files)")]

def _newest_first(r):
    return (r["done_at"] or "", r["created"] or "", r["rowid"] if "rowid" in r.keys() else 0)

def selection(con, sid, states=("done",)):

    marks = ",".join("?" * len(states))
    standalone = f" OR (kind='{VERSION}' AND version_of IS NULL)" if _has_col(con, "version_of") else ""
    items = con.execute(f"SELECT rowid, * FROM photo_files WHERE session_id=? AND (kind=?{standalone}) AND state IN ({marks})",
                        (sid, SELECTION) + tuple(states)).fetchall()
    vers = {}
    if _has_col(con, "version_of"):
        for v in con.execute("SELECT rowid, * FROM photo_files WHERE session_id=? AND kind=? AND state='done'", (sid, VERSION)):
            vers.setdefault(v["version_of"], []).append(v)
    out = []
    for it in items:
        vs = sorted(vers.get(it["id"], []), key=_newest_first, reverse=True)
        out.append(dict(item=it, versions=vs, current=vs[0] if vs else it))
    out.sort(key=lambda e: natural_key(e["item"]["name"]))
    return out

def natural_key(name):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name or "")]

def current_rows(con, sid):

    return [e["current"] for e in selection(con, sid) if e["current"]["state"] == "done"]

def name_stem(name):
    return os.path.splitext(name or "")[0].lower()

def match_item(con, sid, name):

    st = name_stem(name)
    best = None
    for it in con.execute(f"""SELECT * FROM photo_files WHERE session_id=? AND state='done' AND (kind=?
                              OR (kind='{VERSION}' AND version_of IS NULL))""", (sid, SELECTION)):
        lo = name_stem(it["name"])
        if not lo:
            continue
        ok = st == lo or (st.startswith(lo) and (not st[len(lo)].isalnum() or (len(st) == len(lo) + 1 and st[-1].isalpha())))
        if ok and (best is None or len(lo) > len(name_stem(best["name"]))):
            best = it
    if best is None:
        for v in con.execute("SELECT version_of, name FROM photo_files WHERE session_id=? AND kind=?", (sid, VERSION)):
            if name_stem(v["name"]) == st and v["version_of"]:
                best = con.execute("SELECT * FROM photo_files WHERE id=?", (v["version_of"],)).fetchone()
                if best:
                    break
    return best

def marks_of(row):
    try:
        return set((row["marks"] or "").split())
    except (IndexError, KeyError):
        return set()

def set_mark(con, fid, mark, on=True):

    if mark not in MARKS:
        raise ValueError("unknown mark")
    r = con.execute("SELECT marks FROM photo_files WHERE id=?", (fid,)).fetchone()
    if not r:
        return False
    have = set((r[0] or "").split())
    want = (have | {mark}) if on else (have - {mark})
    if want == have:
        return False
    con.execute("UPDATE photo_files SET marks=? WHERE id=?", (" ".join(m for m in MARKS if m in want), fid))
    con.commit()
    return True

def delete_bucket(con, sid, bucket):

    kinds = BUCKET_KINDS[bucket]
    rows = con.execute(f"SELECT * FROM photo_files WHERE session_id=? AND kind IN ({','.join('?' * len(kinds))})",
                       (sid,) + kinds).fetchall()
    gone = []
    for r in rows:
        gone += [f for f in delete(con, r, commit=False) if f not in gone]
    con.commit()
    destroy_files(gone)
    return len(rows)

ON_GONE = []

def _gone(fid):
    for fn in list(ON_GONE):
        try:
            fn(fid)
        except Exception:
            pass

def destroy_files(fids):

    for fid in fids:
        _gone(fid)
        p = path_of(fid)
        try:
            n = p.stat().st_size
            with open(p, "r+b") as f:
                f.write(b"\0" * min(n, 1 << 20))
                f.flush(); os.fsync(f.fileno())
            p.unlink()
        except FileNotFoundError:
            pass
        key_path(fid).unlink(missing_ok=True)

def delete_session(con, sid):
    gone = []
    for r in con.execute("SELECT * FROM photo_files WHERE session_id=?", (sid,)).fetchall():
        gone += delete(con, r, commit=False)
    con.commit()
    destroy_files(gone)

def orphan_age(con, fids, days=30):

    from datetime import date, timedelta
    today_ = date.today()
    con.executemany("INSERT OR IGNORE INTO photo_orphans (id, first_seen) VALUES (?,?)", [(f, today_.isoformat()) for f in fids])
    cutoff = (today_ - timedelta(days=days)).isoformat()
    old = {r[0] for r in con.execute("SELECT id FROM photo_orphans WHERE first_seen <= ?", (cutoff,))}
    con.execute("DELETE FROM photo_orphans WHERE id IN (SELECT id FROM photo_files)")
    con.commit()
    return [f for f in fids if f in old]

def forget_orphans(con, fids):
    con.executemany("DELETE FROM photo_orphans WHERE id=?", [(f,) for f in fids])
    con.commit()

def sweep_orphans(con, days=30):
    known = {r[0] for r in con.execute("SELECT id FROM photo_files")}
    if not ROOT.is_dir():
        return 0
    loose = {p.stem: p for p in ROOT.glob("*/*.lap") if p.stem not in known}
    n = 0
    gone = orphan_age(con, list(loose), days)
    for fid in gone:
        loose[fid].unlink(missing_ok=True)
        key_path(fid).unlink(missing_ok=True)
        n += 1
    forget_orphans(con, gone)
    return n

def rekey(row, dst):

    old = AESGCM(bytes.fromhex(row["fkey"]))
    new_key = secrets.token_bytes(32)
    new = AESGCM(new_key)
    n = 0
    fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with open(path_of(row["id"]), "rb") as f:
            if f.read(4) != MAGIC:
                raise ValueError("not a sealed photo")
            _write_all(fd, MAGIC)
            n = 4
            for index in range(row["records"]):
                size = _rec_len(f.read(4))
                last = row["state"] == "done" and index == row["records"] - 1
                pt = old.decrypt(_nonce(index), f.read(size), _aad(row["id"], index, last))
                ct = new.encrypt(_nonce(index), pt, _aad(row["id"], index, last))
                del pt
                _write_all(fd, len(ct).to_bytes(4, "big") + ct)
                n += 4 + len(ct)
        os.fsync(fd)
    finally:
        os.close(fd)
    return new_key.hex(), n

VAULT_PREFIX = "p/"

def vault_name(row):
    return f"{VAULT_PREFIX}{row['session_id']}/{row['id']}.lap"

def _file_sha(path):
    h_ = hashlib.sha256()
    with open(path, "rb") as f:
        for piece in iter(lambda: f.read(1 << 20), b""):
            h_.update(piece)
    return h_.hexdigest()

def _remote_sha(backend, name):

    h_ = hashlib.sha256()

    class _W:
        def write(self, b):
            h_.update(b)
            return len(b)
    backend.get_stream(name, _W())
    return h_.hexdigest()

def _master_now(con, given):

    from vault import keys as VK
    try:
        return VK.master_pub(con) or given
    except Exception:
        return given

def seal_to_vault(con, rows, backends, master_pub, label=""):

    import io
    from vault import seal as VS
    n = 0
    for r in rows:
        if r["state"] != "done":
            continue

        pub = _master_now(con, master_pub)
        if r["fkey"] and pub:
            write_key(r, pub, label)
        elif not key_path(r["id"]).exists():
            raise IOError(f"{r['name']} has no key to seal")
        name = vault_name(r)
        with open(path_of(r["id"]), "rb") as f:
            lap = f.read() if r["ct_len"] < (64 << 20) else None
        copies = []
        for bk in backends:
            if lap is not None:
                bk.put_stream(name, io.BytesIO(lap))
            else:
                with open(path_of(r["id"]), "rb") as f:
                    bk.put_stream(name, f)
            with open(key_path(r["id"]), "rb") as f:
                kb = f.read()
            bk.put_stream(name[:-4] + ".key", io.BytesIO(kb))
            copies.append(bk)
        sha = hashlib.sha256(lap).hexdigest() if lap is not None else _file_sha(path_of(r["id"]))
        kb_sha = hashlib.sha256(kb).hexdigest()
        for bk in copies:
            if (bk.stat(name) != r["ct_len"] or bk.stat(name[:-4] + ".key") != len(kb)
                    or _remote_sha(bk, name) != sha or _remote_sha(bk, name[:-4] + ".key") != kb_sha):
                raise IOError(f"the vault copy of {r['name']} did not verify")
        if _master_now(con, master_pub) != pub:
            raise IOError(f"the master key changed while {r['name']} was being sealed")
        VS.record(con, r["session_id"], "photo", name, [(b_, r["ct_len"], sha) for b_ in copies])
        VS.record(con, r["session_id"], "photo-key", name[:-4] + ".key",
                  [(b_, len(kb), hashlib.sha256(kb).hexdigest()) for b_ in copies])
        con.execute("UPDATE photo_files SET state='sealed', fkey='', mirrored=NULL WHERE id=?", (r["id"],))
        con.execute("INSERT OR IGNORE INTO photo_deleted (id) VALUES (?)", (r["id"],))
        con.commit()
        path_of(r["id"]).unlink(missing_ok=True)
        key_path(r["id"]).unlink(missing_ok=True)
        _gone(r["id"])
        n += 1
    return n

def lost_key(con, key_name):

    kinds = {r[0] for r in con.execute("SELECT kind FROM vault_objects WHERE name=? AND deleted IS NULL", (key_name,))}
    return "photo-key-lost" in kinds and "photo-key" not in kinds

def open_sealed(con, sid, master_secret, backend, dest_dir, only=(), lost=None):

    import io
    import json
    import agecrypt
    from pathlib import Path as _P
    from vault import keys as VK
    ident = VK.parse_secret(master_secret)
    n = 0
    for r in con.execute("SELECT * FROM photo_files WHERE session_id=? AND state='sealed' ORDER BY kind, name", (sid,)).fetchall():
        if only and not any(o.lower() in r["name"].lower() for o in only):
            continue
        name = vault_name(r)
        if lost_key(con, name[:-4] + ".key"):
            if lost is not None:
                lost.append(r["name"])
            continue
        kb = io.BytesIO()
        backend.get_stream(name[:-4] + ".key", kb)
        m = json.loads(agecrypt.decrypt(kb.getvalue(), [ident]))
        if m.get("id") != r["id"] or int(m.get("session") or 0) != int(sid) or int(m.get("size") or -1) != int(r["size"]):
            raise ValueError(f"the key record for {r['name']} belongs to another file")
        out = _P(dest_dir) / r["kind"] / clean_name(r["name"])
        out.parent.mkdir(parents=True, exist_ok=True)
        stem_, k_ = out.stem, 2
        while out.exists():
            out = out.with_name(f"{stem_} ({k_}){out.suffix}")
            k_ += 1
        tmp = out.with_name(out.name + ".lap")
        with open(tmp, "wb") as f:
            backend.get_stream(name, f)
        try:
            with open(out, "wb") as f:
                read_file_plain(tmp, r["id"], m["fkey"], f, size=r["size"])
        finally:
            tmp.unlink(missing_ok=True)
        n += 1
    return n

MIRROR = "photos/"

def fetch_back(r, backend):

    p, name = path_of(r["id"]), MIRROR + f"{r['id']}.lap"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".fetch")
    with open(tmp, "wb") as f:
        backend.get_stream(name, f)
    if tmp.stat().st_size != r["ct_len"]:
        tmp.unlink()
        raise IOError(f"the mirror copy of {r['name']} is not the size it should be")
    os.replace(tmp, p)
    kp = key_path(r["id"])
    if not kp.exists():
        try:
            with open(kp.with_name(kp.name + ".fetch"), "wb") as f:
                backend.get_stream(MIRROR + f"{r['id']}.key", f)
            os.replace(kp.with_name(kp.name + ".fetch"), kp)
        except Exception:
            kp.with_name(kp.name + ".fetch").unlink(missing_ok=True)

def _mark(kind, root="", host="", port="", bucket="", prefix="", endpoint=""):
    where = "|".join(str(v or "") for v in (kind, root, host, port, bucket, prefix, endpoint))
    return kind + ":" + hashlib.sha256(where.encode()).hexdigest()[:16]

def location_mark(backend):

    return _mark(backend.kind, getattr(backend, "root", ""), getattr(backend, "host", ""),
                 getattr(backend, "port", "") if backend.kind == "sftp" else "", getattr(backend, "bucket", ""),
                 getattr(backend, "prefix", ""), getattr(backend, "endpoint", ""))

def config_mark(cfg):

    t = (cfg or {}).get("type")
    if t == "local":
        return _mark("local", os.path.abspath(cfg.get("path") or ""))
    if t == "sftp":
        return _mark("sftp", (cfg.get("root") or "").rstrip("/"), cfg.get("host"), cfg.get("port", 22))
    if t == "s3":
        return _mark("s3", bucket=cfg.get("bucket"), prefix=(cfg.get("prefix") or "").strip("/"), endpoint=cfg.get("endpoint") or "")
    return None

def mirror_pass(con, backend, audit=False):

    import locks
    with locks.MIRROR:
        return _mirror_pass(con, backend, audit)

def _mirror_pass(con, backend, audit=False):
    copied = fetched = removed = 0
    mark = location_mark(backend)
    rows = con.execute("SELECT * FROM photo_files WHERE state='done'").fetchall()
    from vault import offsite
    if offsite.is_offsite(backend):
        skip = offsite.excluded(con)
        rows = [r for r in rows if r["session_id"] not in skip]
    for r in rows:
        p, name = path_of(r["id"]), MIRROR + f"{r['id']}.lap"
        if not p.exists() and r["mirrored"]:
            fetch_back(r, backend)
            fetched += 1
            continue
        if not p.exists():
            continue

        if r["mirrored"] == mark and (not audit or backend.stat(name) == r["ct_len"]):
            continue
        if r["mirrored"] == backend.kind and backend.stat(name) == r["ct_len"] and _remote_sha(backend, name) == _file_sha(p):

            con.execute("UPDATE photo_files SET mirrored=? WHERE id=?", (mark, r["id"]))
            con.commit()
            continue
        with open(p, "rb") as f:
            backend.put_stream(name, f)
        if key_path(r["id"]).exists():
            with open(key_path(r["id"]), "rb") as f:
                backend.put_stream(MIRROR + f"{r['id']}.key", f)
        if backend.stat(name) != r["ct_len"] or _remote_sha(backend, name) != _file_sha(p):
            backend.delete(name)
            raise IOError(f"the mirror copy of {r['name']} did not verify")
        con.execute("UPDATE photo_files SET mirrored=? WHERE id=?", (mark, r["id"]))
        con.commit()
        copied += 1
    deleted = [r[0] for r in con.execute("SELECT id FROM photo_deleted")]
    for fid in deleted:
        for ext in (".lap", ".key"):
            try:
                if backend.stat(MIRROR + fid + ext) is not None:
                    backend.delete(MIRROR + fid + ext)
                    removed += ext == ".lap"
            except Exception:
                break
        else:
            con.execute("DELETE FROM photo_deleted WHERE id=?", (fid,))
    con.commit()
    if audit:
        keep = {r["id"] for r in rows}
        strays = [n_[len(MIRROR):-4] for n_ in backend.list(MIRROR) if n_.endswith(".lap") and n_[len(MIRROR):-4] not in keep
                  and not con.execute("SELECT 1 FROM photo_files WHERE id=?", (n_[len(MIRROR):-4],)).fetchone()]
        old = orphan_age(con, strays)
        for fid in old:
            for ext in (".lap", ".key"):
                try:
                    backend.delete(MIRROR + fid + ext)
                except Exception:
                    pass
            removed += 1
        forget_orphans(con, old)
    return copied, fetched, removed

def upload_mirror_keys(con, backend):

    copied = left = 0
    from vault import offsite
    skip = offsite.excluded(con) if offsite.is_offsite(backend) else set()
    for r in con.execute("SELECT id, session_id FROM photo_files WHERE state='done' AND mirrored IS NOT NULL").fetchall():
        if r["session_id"] in skip:
            continue
        kp = key_path(r["id"])
        if not kp.exists():
            continue
        try:
            kb = kp.read_bytes()
            with open(kp, "rb") as f:
                backend.put_stream(MIRROR + f"{r['id']}.key", f)
            if backend.stat(MIRROR + f"{r['id']}.key") != len(kb):
                raise IOError("the key copy did not verify")
            copied += 1
        except Exception:
            con.execute("UPDATE photo_files SET mirrored=NULL WHERE id=?", (r["id"],))
            con.commit()
            left += 1
    return copied, left

def fingerprint(row):
    h = hashlib.sha256()
    for b in iter_plain(row):
        h.update(b)
    return h.hexdigest()

