import contextlib
import hashlib
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidTag
from latens_arca import perennis

_DATA = Path(os.environ.get("CRM_DB", Path(__file__).resolve().parent / "data" / "crm.db")).parent
PHOTOS_ROOT = Path(os.environ.get("CRM_PHOTOS_ROOT", _DATA / "photos"))
ROOT = PHOTOS_ROOT / "sealed"
REC = perennis.REC
PIECE = 8 * REC
MAX_FILE = perennis.MAX_FILE

KINDS = {"raw": "Originals", "export": "Selection"}
ORIGINALS, SELECTION = "raw", "export"

VERSION = "version"
UPLOAD_KINDS = (ORIGINALS, SELECTION, VERSION)
BUCKET_KINDS = {"originals": (ORIGINALS,), "selection": (SELECTION, VERSION)}

MARKS = ("client", "retouch", "retouched")

OTHER_KINDS = {"receipt": "Receipts", "signed": "Signed copies"}

PLUGIN_KIND = "plugin:"
_PLUGIN_NAME = re.compile(r"[a-z0-9_]{1,64}")

def plugin_kind(name):

    if not isinstance(name, str) or not _PLUGIN_NAME.fullmatch(name):
        raise UploadError("That isn't a plugin's name.")
    return PLUGIN_KIND + name

def other_label(kind):

    if kind in OTHER_KINDS:
        return OTHER_KINDS[kind]
    if isinstance(kind, str) and kind.startswith(PLUGIN_KIND) and _PLUGIN_NAME.fullmatch(kind[len(PLUGIN_KIND):]):
        return "Plugin files - " + kind[len(PLUGIN_KIND):]
    return ""

def _utc_now():

    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

SCHEMA = """CREATE TABLE IF NOT EXISTS photo_files (
  id TEXT PRIMARY KEY, session_id INTEGER REFERENCES sessions(id) ON DELETE CASCADE, kind TEXT NOT NULL,
  name TEXT NOT NULL, size INTEGER NOT NULL, received INTEGER DEFAULT 0, ct_len INTEGER DEFAULT 0, records INTEGER DEFAULT 0,
  fkey TEXT NOT NULL, state TEXT DEFAULT 'partial', created TEXT DEFAULT CURRENT_TIMESTAMP, done_at TEXT, mirrored TEXT,
  content_hash TEXT);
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

def _master(con):
    from vault import keys
    try:
        return keys.master_pub(con)
    except Exception:
        return None

def new_id(con):

    from vault import keys
    return keys.made_name(_master(con))

KEPT = []
SET_ASIDE_HERE = []

def strays(con, fids):

    try:
        kept = {i for fn in KEPT for i in fn(con)}
        kept |= {r[0] for r in con.execute("SELECT id FROM photo_files")}
        kept |= {i for fn in KEPT for i in fn(con)}
        return [f for f in fids if f not in kept], any(fn() for fn in SET_ASIDE_HERE)
    except Exception:
        import logging
        logging.getLogger(__name__).exception("photo files with no record could not be told apart; none is touched")
        return [], True

OURS = "CREATE TABLE IF NOT EXISTS photo_ours (id TEXT PRIMARY KEY)"

def note_ours(con, fids):
    con.execute(OURS)
    con.executemany("INSERT OR IGNORE INTO photo_ours (id) VALUES (?)", [(f,) for f in fids])

def noted_ours(con):
    return {r[0] for r in con.execute("SELECT id FROM photo_ours")} if con.execute(
        "SELECT 1 FROM sqlite_master WHERE name='photo_ours'").fetchone() else set()

def not_ours(con, fids):

    from vault import keys
    pub, noted = _master(con), noted_ours(con)
    return [f for f in fids if f not in noted and not keys.made_here(pub, f)]

NOT_OURS = "photos_not_ours"

def _say_not_ours(con, where, fids, size_of=None):
    import json
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (NOT_OURS,)).fetchone()
        was = json.loads(r[0]) if r and r[0] else {}
        if len(fids) != (was.get(where) or [0])[0]:
            now = dict(was, **{where: [len(fids), sum(size_of(f) or 0 for f in fids)]})
            con.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (NOT_OURS, json.dumps(now)))
            con.commit()
    except Exception as e:
        if "no such table" not in str(e):
            raise

def path_of(fid):
    if not re.fullmatch(r"[0-9a-f]{32}", fid or ""):
        raise UploadError("bad file id")
    return ROOT / fid[:2] / f"{fid}.lap"

class DiskFull(UploadError):
    pass

FULL_AGAIN = ("The photos folder is full. Free some space (or give it more), then drop the file again: it uploads from the "
              "start.")

def _write_all(fd, data):

    view = memoryview(data)
    while view:
        try:
            n = os.write(fd, view)
        except OSError as e:
            import errno
            if e.errno in (errno.ENOSPC, errno.EDQUOT):
                raise DiskFull(FULL_AGAIN) from e
            raise
        if n <= 0:
            raise DiskFull(FULL_AGAIN)
        view = view[n:]

def _room_for(fd, at, n):

    import errno
    try:
        os.posix_fallocate(fd, at, n)
    except OSError as e:
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            raise DiskFull("The photos folder is full. Free some space (or give it more), then drop the file again: "
                           "it continues from where it stopped.") from e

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

    return perennis.key_record(row["id"], row["session_id"], label, row["kind"], row["name"], row["size"], row["fkey"],
                               key_trail(row))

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
        return other_label(row["kind"])
    try:
        lab = con.execute("""SELECT h.name, s.type, s.shoot_date FROM sessions s JOIN households h ON h.id=s.household_id
                             WHERE s.id=?""", (row["session_id"],)).fetchone()
    except Exception:
        lab = None
    return " - ".join(str(v) for v in lab if v) if lab else ""

def reseal_keys(con, master_pub, errors=None):

    n, lost = 0, folder_state(con) == "lost"
    for r in con.execute("SELECT * FROM photo_files WHERE state='done' AND fkey != ''").fetchall():
        try:
            fits = key_fits(r)
            if fits is False or (fits is None and lost):
                raise IOError("not opened")
            write_key(r, master_pub, label_of(con, r))
        except Exception:
            if errors is not None:
                errors.append(r["name"])
            continue
        n += 1
    return n

def start(con, sid, kind, name, size, create=True, master_pub=None, label="", version_of=None):

    if kind not in UPLOAD_KINDS:
        raise UploadError("Unknown kind of photo.")
    name = clean_name(name)
    if not isinstance(size, int) or not 0 < size <= MAX_FILE:
        raise UploadError("Files from 1 byte to 4 GB.")
    need_folder(con)
    get = lambda: con.execute("SELECT * FROM photo_files WHERE session_id=? AND kind=? AND name=?", (sid, kind, name)).fetchone()
    r = get()
    if r and r["state"] == "aside":
        raise UploadError("The app keeps an older file under that name: see Alerts. Give this one another name.")
    if r and r["state"] == "sealed" and create:

        con.execute("UPDATE photo_files SET name=? WHERE id=? AND state='sealed'",
                    (_aside_name(con, sid, kind, r["name"]), r["id"]))
        r = None
    if not r and create:
        con.execute("""INSERT INTO photo_files (id, session_id, kind, name, size, fkey, version_of, created)
                       VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(session_id, kind, name) DO NOTHING""",
                    (new_id(con), sid, kind, name, size, secrets.token_bytes(32).hex(),
                     version_of if kind == VERSION else None, _utc_now()))
        con.commit()
        r = get()
        if r and r["received"] == 0:
            write_key(r, master_pub, label)
    elif r and create:
        r = restart_if_diverged(con, r, master_pub, label)
        if r and r["state"] == "partial" and not r["received"] and not key_path(r["id"]).exists():
            write_key(r, master_pub, label)
    if not r:
        raise Gone("That file was deleted here; drop it again to upload it again.")
    if r["size"] != size:
        raise UploadError(different_words(kind, name))
    return r

SEALED_COPY = " (sealed copy)"
SET_ASIDE = " (set aside)"

def _aside_name(con, sid, kind, name, words=SEALED_COPY):

    stem, ext = os.path.splitext(name)
    stem = stem[:NAME_MAX - 30]
    n = 1
    while True:
        cand = f"{stem}{words if n == 1 else f'{words[:-1]} {n})'}{ext}"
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

DROP_NOTE = "drop:"
DROP_MAX = 20000
_NUMBERED = re.compile(r" \((\d{1,6})\)$")

def _family(name):

    stem, ext = os.path.splitext(name)
    return _NUMBERED.sub("", stem), ext

def _second_name(taken, name):

    stem, ext = os.path.splitext(name)
    stem, n = stem[:NAME_MAX - len(ext) - 10], 2
    while f"{stem} ({n}){ext}" in taken:
        n += 1
    return f"{stem} ({n}){ext}"

def expect(con, sid, kind, files, target=None):

    if kind not in UPLOAD_KINDS:
        raise UploadError("Unknown kind of photo.")
    fams, taken = {}, {}
    for r in con.execute("SELECT * FROM photo_files WHERE session_id=? AND kind=? ORDER BY rowid", (sid, kind)):
        fams.setdefault(_family(r["name"]), []).append(dict(r))
        taken[r["name"]] = r["id"], r["state"]
    out, claimed = [], set()
    for f in files:
        try:
            name, size = clean_name(f.get("name")), f.get("size")
            if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= MAX_FILE:
                raise UploadError("Files from 1 byte to 4 GB.")
            of_ = target(name) if target else None
        except UploadError as e:
            out.append(dict(message=str(e)))
            continue
        note = DROP_NOTE + str(int(f.get("mod") or 0))
        fam = fams.setdefault(_family(name), [])
        like = [r for r in fam if r["size"] == size and r["id"] not in claimed]
        check = [(r["id"], r["received"]) for r in like if r["state"] == "done" or (r["state"] == "partial" and r["received"])]
        mine = next((r for r in like if r["state"] == "partial" and not r["received"]
                     and (((r["note"] or "").split(" ")[0] == note and f.get("mod")) or not (r["note"] or "").startswith(DROP_NOTE))), None)
        beside = ""
        if mine is None:
            if name in taken and taken[name][1] == "sealed":
                aside = _aside_name(con, sid, kind, name)
                con.execute("UPDATE photo_files SET name=? WHERE id=? AND state='sealed'", (aside, taken[name][0]))
                taken[aside] = taken.pop(name)
            use = name
            if name in taken:
                use, beside = _second_name(taken, name), name
            mine = dict(id=new_id(con), name=use, size=size, state="partial", received=0, note=note)
            con.execute("""INSERT INTO photo_files (id, session_id, kind, name, size, fkey, version_of, created, note)
                           VALUES (?,?,?,?,?,?,?,?,?)""",
                        (mine["id"], sid, kind, use, size, secrets.token_bytes(32).hex(), of_ if kind == VERSION else None,
                         _utc_now(), note))
            fam.append(mine)
            taken[use] = mine["id"], "partial"
        claimed.add(mine["id"])
        out.append(dict(id=mine["id"], name=mine["name"], check=check, beside=beside))
    return out

def content_hash(pieces):

    h = hashlib.sha256()
    for b in pieces:
        h.update(hashlib.sha256(b).digest())
    return h.hexdigest()

def own_hash(row, n, sure=False):

    import itertools
    try:
        if row["state"] == "done":
            return content_hash(_records(row)) if n == row["size"] else ""
        if row["state"] != "partial" or not 0 < n <= row["received"] or n % REC:
            return ""
        with open(path_of(row["id"]), "rb") as f:
            got = list(itertools.islice((hashlib.sha256(b).digest() for b in perennis.iter_open(
                f, row["fkey"], row["id"], complete=False)), n // REC))
        return hashlib.sha256(b"".join(got)).hexdigest() if len(got) == n // REC else ""
    except Exception as e:
        if sure and isinstance(e, (OSError, MemoryError)):
            raise
        return ""

def missing(con, sid=None, kinds=UPLOAD_KINDS):

    rows = con.execute("SELECT * FROM photo_files WHERE state='partial' AND session_id IS NOT NULL AND kind IN "
                       f"({','.join('?' * len(kinds))})" + ("" if sid is None else " AND session_id=?"),
                       tuple(kinds) + (() if sid is None else (sid,))).fetchall()
    return sorted(rows, key=lambda r: natural_key(r["name"]))

def keep(con, kind, name, data, master_pub=None, label=""):

    import io
    if not other_label(kind):
        raise UploadError("Unknown kind of file.")
    if not data or len(data) > MAX_FILE:
        raise UploadError("Files from 1 byte to 4 GB.")
    need_folder(con)
    fid = new_id(con)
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
        return _size_here(fid)
    except OSError:
        return 0

def _size_here(fid):

    try:
        return path_of(fid).stat().st_size
    except (FileNotFoundError, NotADirectoryError):
        return 0

NOT_READ = ("The photos folder could not be read, because its disk didn't answer. Nothing was changed. Check that it is connected, "
            "then try again.")

class NotRead(UploadError):
    pass

@contextlib.contextmanager
def _answers():
    try:
        yield
    except OSError as e:
        raise NotRead(NOT_READ) from e

def whole_here(row):

    n = _on_disk(row["id"])
    return n > 0 and (not row["ct_len"] or n == row["ct_len"])

NOWHERE = set()
LOCKED = set()
_AWAY = {}
FILLS = "fills|"

class StartOver(UploadError):
    pass

class Changed(Exception):
    pass

class CopyUnreadable(IOError):
    pass

class Unopened:

    kind = "unopened"

    def __init__(self, cfg=None):
        self.root = str(cfg or "")

    def stat(self, name):
        raise OSError("this backup location can't be opened now")

FOLDER_MARK = ".photos-folder"
FOLDER_SETTING = "photos_folder"
FOLDER_LOST = ("Your photos folder looks empty or not connected, so nothing is uploaded now. Connect it again. "
               "If this is the right folder, say so under Alerts.")

def _folder_mark():
    try:
        v = (PHOTOS_ROOT / FOLDER_MARK).read_text().strip()
    except (OSError, ValueError):
        return ""
    return v if re.fullmatch(r"[0-9a-f]{32}", v) else ""

def _folder_kept(con):
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (FOLDER_SETTING,)).fetchone()
    except Exception:
        return ""
    return (r[0] if r else "") or ""

def folder_state(con):

    mark, kept = _folder_mark(), _folder_kept(con)
    if mark and (mark == kept or not kept):
        return "ok" if kept else "new"
    any_ = False
    for r in con.execute("SELECT id FROM photo_files WHERE state='done' ORDER BY rowid DESC").fetchall():
        any_ = True
        if _on_disk(r[0]):
            return "new"
    return "lost" if any_ else "new"

def settle_folder(con, sure=False, make=True):

    st = folder_state(con)
    if st == "ok" or (st == "lost" and not sure) or not (make or PHOTOS_ROOT.is_dir()):
        return st
    mark = _folder_mark()
    try:
        if not mark:
            mark = secrets.token_hex(16)
            PHOTOS_ROOT.mkdir(parents=True, exist_ok=True)
            tmp = PHOTOS_ROOT / f"{FOLDER_MARK}.{secrets.token_hex(4)}.tmp"
            with open(tmp, "w") as f:
                f.write(mark + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, PHOTOS_ROOT / FOLDER_MARK)
            _sync_dir(PHOTOS_ROOT)
    except OSError:
        return st
    try:
        con.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (FOLDER_SETTING, mark))
        con.commit()
    except Exception as e:
        if "no such table" not in str(e):
            raise
    return "ok"

def need_folder(con):

    if settle_folder(con) == "lost":
        raise UploadError(FOLDER_LOST)

def _sync_dir(p):

    try:
        fd = os.open(p, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)

def _still(con, row):

    r = con.execute("SELECT fkey, state FROM photo_files WHERE id=?", (row["id"],)).fetchone()
    return r is not None and (r[0], r[1]) == (row["fkey"], row["state"])

def bring_back(row, backend, name, con=None):

    import locks
    p = path_of(row["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.fetch")
    try:
        with open(tmp, "wb") as f:
            backend.get_stream(name, f)
            f.flush()
            os.fsync(f.fileno())
        try:
            with open(tmp, "rb") as f:
                for _ in perennis.iter_open(f, row["fkey"], row["id"], size=row["size"], records=row["records"]):
                    pass
        except (perennis.PerennisError, InvalidTag) as e:
            raise CopyUnreadable(f"the copy of {row['name']} on the backup location can't be opened") from e
        with locks.photo(row["id"]):
            if con is not None and not _still(con, row):
                raise Changed()
            os.replace(tmp, p)
        _sync_dir(p.parent)
        kp = key_path(row["id"])
        if not kp.exists():
            with contextlib.suppress(Exception):
                with open(tmp, "wb") as f:
                    backend.get_stream(name[:-4] + ".key", f)
                os.replace(tmp, kp)
    finally:
        tmp.unlink(missing_ok=True)

SHUT = {}

def _shut(backend, row, name, n=None):

    k = (location_mark(backend), row["id"], name, row["fkey"])
    if n is not None:
        SHUT[k] = n
        return True
    return SHUT.get(k)

def look_afresh(fid):

    for k in [k for k in list(SHUT) if k[1] == fid]:
        SHUT.pop(k, None)
    NOWHERE.discard(fid), LOCKED.discard(fid)

def recover(con, row, backends, damaged=False):

    import time
    if not damaged and whole_here(row):
        NOWHERE.discard(row["id"]), LOCKED.discard(row["id"])
        return "here"
    if folder_state(con) == "lost":
        return "unknown"
    if row["id"] in NOWHERE:
        return "nowhere"
    sure, shut = True, False
    for bk in backends:
        at = location_mark(bk)
        if time.time() - _AWAY.get(at, 0) < 60:
            sure = False
            continue
        for name in (MIRROR + f"{row['id']}.lap", vault_name(row)):
            try:
                n = bk.stat(name)
                if n is None:
                    continue
                if n != row["ct_len"] or _shut(bk, row, name) == n:
                    shut = True
                    continue
                bring_back(row, bk, name, con)
                NOWHERE.discard(row["id"]), LOCKED.discard(row["id"])
                note_damaged(con, row, False)
                return "here"
            except CopyUnreadable:
                shut = _shut(bk, row, name, n)
            except Changed:
                return "unknown"
            except Exception:
                _AWAY[at] = time.time()
                sure = False
                break
    if not sure:
        return "unknown"
    (LOCKED if shut else NOWHERE).add(row["id"])
    return "locked" if shut else "nowhere"

def bring_all_back(con, backends):

    NOWHERE.clear(), LOCKED.clear()
    if folder_state(con) == "lost":
        return 0
    back, bad = 0, damaged_ids(con)
    for r in con.execute("SELECT * FROM photo_files WHERE state='done'").fetchall():
        if not whole_here(r) or r["id"] in bad:
            back += recover(con, r, backends, damaged=whole_here(r)) == "here"
    return back

DAMAGED_SETTING = "photos_damaged"

def damaged_ids(con):
    import json
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (DAMAGED_SETTING,)).fetchone()
        d = json.loads(r[0]) if r and r[0] else {}
    except Exception:
        return {}
    return d if isinstance(d, dict) else {}

def note_damaged(con, row, bad=True):
    import json
    d = damaged_ids(con)
    if (row["id"] in d) == bool(bad):
        return
    d.pop(row["id"], None)
    if bad:
        d[row["id"]] = row["session_id"]
    con.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (DAMAGED_SETTING, json.dumps(d) if d else ""))
    con.commit()

def check(con, row, pause=None):

    if not whole_here(row):
        return None

    def pieces():
        for b in _records(row):
            if pause is not None and pause():
                raise InterruptedError
            yield b
    try:
        h = content_hash(pieces())
    except OSError:
        return None
    except Exception:
        import locks
        with locks.photo(row["id"]):
            now = con.execute("SELECT * FROM photo_files WHERE id=?", (row["id"],)).fetchone()
            if now is None or now["state"] != "done":
                return None
            if now["fkey"] == row["fkey"]:
                note_damaged(con, row)
                return False
        return check(con, now, pause)
    if kept_hash(row) != h and "content_hash" in row.keys():
        con.execute("UPDATE photo_files SET content_hash=? WHERE id=? AND state='done' AND fkey=?", (h, row["id"], row["fkey"]))
        con.commit()
    note_damaged(con, row, False)
    return True

def kept_hash(row):

    return (row["content_hash"] if "content_hash" in row.keys() else "") or ""

def hash_some(con, busy, seconds=60):

    import locks
    if not _has_col(con, "content_hash") or folder_state(con) == "lost":
        return 0
    if not locks.MIRROR.acquire(blocking=False):
        return con.execute("SELECT COUNT(*) FROM photo_files WHERE state='done' AND COALESCE(content_hash, '')=''").fetchone()[0]
    try:
        return _hash_some(con, busy, seconds)
    finally:
        locks.MIRROR.release()

def _hash_some(con, busy, seconds):
    import time
    end = time.monotonic() + seconds

    def pause():
        time.sleep(0.005)
        return time.monotonic() > end or busy()
    bad = damaged_ids(con)
    rows = [r for r in con.execute("SELECT * FROM photo_files WHERE state='done' AND COALESCE(content_hash, '')=''").fetchall()
            if r["id"] not in bad and whole_here(r)]
    left = len(rows)
    for r in rows:
        if time.monotonic() > end or busy():
            break
        if check(con, r, pause) is not None:
            left -= 1
    return left

def readable(con, row):

    return check(con, row) is not False

def key_fits(row):

    try:
        with open(path_of(row["id"]), "rb") as f:
            next(perennis.iter_open(f, row["fkey"], row["id"], size=row["size"], records=row["records"]))
        return True
    except StopIteration:
        return True
    except OSError:
        return None
    except Exception:
        return False

def put_back(con, new, old, master_pub=None, label=""):

    if new["state"] != "done" or old["state"] != "done" or (new["size"], new["kind"], new["session_id"]) != (
            old["size"], old["kind"], old["session_id"]) or not kept_hash(old) or own_hash(new, new["size"]) != kept_hash(old):
        return False
    if not whole_here(old) or own_hash(old, old["size"]) != kept_hash(old):
        if not _still(con, old):
            return False
        p = path_of(old["id"])
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.fetch")
        try:
            n, at, done = 0, len(perennis.MAGIC), 0
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                _write_all(fd, perennis.MAGIC)
                for b in _records(new):
                    done += len(b)
                    rec = perennis.seal_record(old["fkey"], old["id"], n, b, done == old["size"])
                    _write_all(fd, rec)
                    n, at = n + 1, at + len(rec)
                os.fsync(fd)
            finally:
                os.close(fd)
            if (n, at) != (old["records"], old["ct_len"]):
                return False
            with open(tmp, "rb") as f:
                if content_hash(perennis.iter_open(f, old["fkey"], old["id"], size=old["size"], records=old["records"])) != kept_hash(old):
                    return False
            os.replace(tmp, p)
            _sync_dir(p.parent)
        finally:
            tmp.unlink(missing_ok=True)

        con.execute("UPDATE photo_files SET mirrored=NULL WHERE id=?", (old["id"],))
        con.commit()
        with contextlib.suppress(OSError):
            write_key(old, master_pub, label)
    NOWHERE.discard(old["id"]), LOCKED.discard(old["id"])
    note_damaged(con, old, False)
    delete(con, new)
    return True

def fills(row):

    m = re.search(re.escape(FILLS) + r"([0-9a-f]{32})", row["note"] or "")
    return m.group(1) if m else ""

def begun(note):

    return note[note.index(FILLS):] if FILLS in (note or "") else ""

def shown_name(con, row):

    r = con.execute("SELECT name FROM photo_files WHERE id=?", (fills(row),)).fetchone() if fills(row) else None
    return r[0] if r else row["name"]

def free_name(con, sid, kind, name):

    return _second_name({r[0] for r in con.execute("SELECT name FROM photo_files WHERE session_id=? AND kind=?", (sid, kind))}, name)

def forget(con, fid):

    r = con.execute("SELECT * FROM photo_files WHERE id=?", (fid,)).fetchone()
    with _answers():
        if r is None or _size_here(fid) == full_len(r["size"])[0]:
            return False
    if not con.execute("DELETE FROM photo_files WHERE id=? AND state='partial'", (fid,)).rowcount:
        return False
    if _has_col(con, "version_of"):
        con.execute("UPDATE photo_files SET version_of=NULL WHERE version_of=?", (fid,))
    con.execute("INSERT OR IGNORE INTO photo_deleted (id) VALUES (?)", (fid,))
    return True

def full_len(size):

    records = -(-size // REC)
    return len(perennis.MAGIC) + records * (4 + perennis.TAG) + size, records

def finished_after_all(con, row):

    ct_len, records = full_len(row["size"])
    if _size_here(row["id"]) != ct_len:
        return None
    full = dict(dict(row), state="done", received=row["size"], ct_len=ct_len, records=records)
    h = own_hash(full, row["size"], sure=True)
    if not h:
        return None
    con.execute("UPDATE photo_files SET state='done', received=size, ct_len=?, records=?, done_at=? WHERE id=? AND state='partial' AND fkey=?",
                (ct_len, records, _utc_now(), row["id"], row["fkey"]))
    if _has_col(con, "content_hash"):
        con.execute("UPDATE photo_files SET content_hash=? WHERE id=?", (h, row["id"]))
    con.commit()
    return con.execute("SELECT * FROM photo_files WHERE id=?", (row["id"],)).fetchone()

ASIDE = "aside|"

def aside_name(row):

    return (row["note"] or "")[len(ASIDE):].split("/")[0] or row["name"]

def set_aside(con, row, again=True):

    ct_len = full_len(row["size"])[0]
    of = "/" + row["version_of"] if "version_of" in row.keys() and row["version_of"] else ""
    n = con.execute("""UPDATE photo_files SET state='aside', name=?, received=0, records=0, ct_len=?, note=?
                       WHERE id=? AND state='partial' AND received=? AND fkey=?""",
                    (_aside_name(con, row["session_id"], row["kind"], row["name"], SET_ASIDE), ct_len, ASIDE + shown_name(con, row) + of,
                     row["id"], row["received"], row["fkey"])).rowcount
    if not n:
        con.commit()
        return None
    new = None
    if again:
        new = new_id(con)
        d = dict(row)
        d.pop("rowid", None)
        d.update(id=new, fkey=secrets.token_bytes(32).hex(), received=0, ct_len=0, records=0, state="partial", done_at=None, mirrored=None)
        con.execute(f"INSERT INTO photo_files ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})", tuple(d.values()))
    if _has_col(con, "version_of"):
        con.execute("UPDATE photo_files SET version_of=? WHERE version_of=?", (new, row["id"]))
        con.execute("UPDATE photo_files SET version_of=NULL WHERE id=?", (row["id"],))
    con.commit()
    return con.execute("SELECT * FROM photo_files WHERE id=?", (new,)).fetchone() if new else None

_NOT_WHOLE = {}

def back_on_record(con, row):

    import agecrypt
    ct_len, records = full_len(row["size"])
    full = dict(dict(row), state="done", received=row["size"], ct_len=ct_len, records=records)
    try:
        st = path_of(row["id"]).stat()
        at, seen = (row["id"], row["fkey"]), (st.st_size, st.st_mtime_ns)
        if st.st_size != ct_len or _NOT_WHOLE.get(at) == seen or not row["fkey"] or not key_fits(full):
            return None
        h = own_hash(full, row["size"], sure=True)
        if not h:
            _NOT_WHOLE[at] = seen
            return None
        pub = _master_now(con, None)
        if pub and (agecrypt.is_pq_public(pub) or not agecrypt.classical_refused()):
            write_key(full, pub, label_of(con, row))
    except OSError:
        return None
    name, of = aside_name(row), (row["note"] or "").partition("/")[2]
    if con.execute("SELECT 1 FROM photo_files WHERE session_id=? AND kind=? AND name=?", (row["session_id"], row["kind"], name)).fetchone():
        name = free_name(con, row["session_id"], row["kind"], name)
    n = con.execute("""UPDATE photo_files SET state='done', name=?, received=size, ct_len=?, records=?, done_at=created, mirrored=NULL, note=''
                       WHERE id=? AND state='aside' AND fkey=?""", (name, ct_len, records, row["id"], row["fkey"])).rowcount
    if n and _has_col(con, "content_hash"):
        con.execute("UPDATE photo_files SET content_hash=? WHERE id=?", (h, row["id"]))
    if n and of and _has_col(con, "version_of"):
        con.execute("UPDATE photo_files SET version_of=(SELECT id FROM photo_files WHERE id=?) WHERE id=?", (of, row["id"]))
    con.commit()
    return con.execute("SELECT * FROM photo_files WHERE id=?", (row["id"],)).fetchone() if n else None

def spare(con, row):

    if row["state"] == "aside":
        return "aside"
    if row["state"] != "partial":
        return ""
    with _answers():
        if _size_here(row["id"]) != full_len(row["size"])[0]:
            return ""
        if finished_after_all(con, row) is not None:
            return "finished"
    set_aside(con, row, again=False)
    return "aside"

def let_aside_go(con, fid):

    n = con.execute("DELETE FROM photo_files WHERE id=? AND state='aside'", (fid,)).rowcount
    con.execute("DELETE FROM photo_orphans WHERE id=?", (fid,))
    return bool(n)

def keep_whole(con, row):

    if row["state"] != "partial" or _size_here(row["id"]) == row["ct_len"]:
        return row
    done = finished_after_all(con, row)
    if done is not None:
        return done
    if _size_here(row["id"]) != full_len(row["size"])[0]:
        return row
    set_aside(con, row)
    return None

def restart_if_diverged(con, row, master_pub=None, label=""):

    if row["state"] != "partial":
        return row
    with _answers():
        here = _size_here(row["id"])
        if here == row["ct_len"]:
            return row
        whole = finished_after_all(con, row)
    if whole is not None:
        return whole
    if here == full_len(row["size"])[0]:
        new = set_aside(con, row)
        if new is not None:
            write_key(new, master_pub, label)
        return new if new is not None else con.execute("SELECT * FROM photo_files WHERE id=?", (row["id"],)).fetchone()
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
    need_folder(con)
    with _answers():
        here = _size_here(fid)
    if row["state"] == "partial" and here != row["ct_len"]:
        restart_if_diverged(con, row, master_pub, label)
        raise StartOver("resume at 0")
    start_at = row["received"]
    if row["state"] != "partial" or offset != start_at:
        raise UploadError(f"resume at {row['received']}")
    if length <= 0 or offset + length > size:
        raise UploadError("That piece doesn't fit the file.")
    p = path_of(fid)
    fresh = not p.exists()
    if not p.parent.is_dir():
        p.parent.mkdir(parents=True, exist_ok=True)
        _sync_dir(p.parent.parent)
    index, received, ct_len = row["records"], row["received"], row["ct_len"]
    fd = os.open(p, os.O_RDWR | (os.O_CREAT if row["ct_len"] == 0 else 0), 0o600)
    import fcntl
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        if os.fstat(fd).st_size != ct_len:
            raise UploadError("resume at -1")

        if ct_len == 0:
            _write_all(fd, perennis.MAGIC)
            ct_len = len(perennis.MAGIC)
        os.lseek(fd, ct_len, os.SEEK_SET)
        left, buf, torn = length, bytearray(), False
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
                    _room_for(fd, ct_len, 4 + len(buf) + perennis.TAG)
                    rec = perennis.seal_record(row["fkey"], fid, index, buf, last)
                    torn = True
                    _write_all(fd, rec)
                    torn = False
                    ct_len += len(rec)
                    received += len(buf)
                    index += 1
                    buf = bytearray()
                elif left == 0:
                    break
        finally:
            os.ftruncate(fd, ct_len)
            os.fsync(fd)
            if fresh:
                _sync_dir(p.parent)
            done, h = received == size, ""
            if done and not torn:
                with _answers():
                    h = own_hash(dict(dict(row), state="done", received=received, ct_len=ct_len, records=index), size, sure=True)
                done, torn = bool(h), not h

            if torn:

                os.ftruncate(fd, 0)
                with contextlib.suppress(OSError):
                    os.fsync(fd)
                cur = con.execute("""UPDATE photo_files SET fkey=?, received=0, ct_len=0, records=0 WHERE id=? AND received=?
                                     AND state='partial'""", (secrets.token_bytes(32).hex(), fid, start_at))
            else:
                cur = con.execute("""UPDATE photo_files SET received=?, ct_len=?, records=?, state=?,
                                     done_at=CASE WHEN ? THEN ? END WHERE id=? AND received=? AND state='partial'""",
                                  (received, ct_len, index, "done" if done else "partial", done, _utc_now(), fid, start_at))
            if h and cur.rowcount == 1 and _has_col(con, "content_hash"):
                con.execute("UPDATE photo_files SET content_hash=? WHERE id=? AND state='done'", (h, fid))
            con.commit()
            new_ = con.execute("SELECT * FROM photo_files WHERE id=?", (fid,)).fetchone() if torn and cur.rowcount == 1 else None
            if new_:
                try:
                    write_key(new_, master_pub, label)
                except OSError:
                    with contextlib.suppress(OSError):
                        key_path(fid).unlink()
            if cur.rowcount != 1:
                raise UploadError("resume at -1")
        if torn:
            raise StartOver("resume at 0")
    finally:
        os.close(fd)
    return received

def read_plain(row, out):

    for b in iter_plain(row):
        out.write(b)

ON_BAD = []

def iter_plain(row):

    try:
        yield from _records(row)
    except (OSError, perennis.PerennisError, InvalidTag):
        for fn in list(ON_BAD):
            with contextlib.suppress(Exception):
                fn(row)
        raise

def _records(row):

    if row["state"] != "done":
        raise UploadError("That file isn't complete yet.")
    with open(path_of(row["id"]), "rb") as f:
        yield from perennis.iter_open(f, row["fkey"], row["id"], size=row["size"], records=row["records"])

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
    import clockcheck
    if not clockcheck.steady(con):
        return []
    today_ = date.today()
    con.executemany("INSERT OR IGNORE INTO photo_orphans (id, first_seen) VALUES (?,?)", [(f, today_.isoformat()) for f in fids])
    cutoff = today_ - timedelta(days=days)
    old = {r[0] for r in con.execute("SELECT id, first_seen FROM photo_orphans")
           if clockcheck.since(con, date.fromisoformat(r[1])) <= cutoff}
    con.execute("DELETE FROM photo_orphans WHERE id IN (SELECT id FROM photo_files)")
    con.commit()
    others = set(not_ours(con, [f for f in fids if f in old]))
    return [f for f in fids if f in old and f not in others]

def forget_orphans(con, fids):
    con.executemany("DELETE FROM photo_orphans WHERE id=?", [(f,) for f in fids])
    con.commit()

def sweep_orphans(con, days=30):
    if not ROOT.is_dir():
        return 0
    files = {p.stem: p for p in ROOT.glob("*/*.lap")}
    loose, wait = strays(con, list(files))
    n = 0
    old = orphan_age(con, loose, days)
    gone = [] if wait else old
    for fid in gone:
        files[fid].unlink(missing_ok=True)
        key_path(fid).unlink(missing_ok=True)
        n += 1
    forget_orphans(con, gone)
    _say_not_ours(con, "here", [] if wait else not_ours(con, [f for f in loose if f not in gone]), _on_disk)
    return n

def drop_not_ours(con, backend):

    import locks
    here, wait = strays(con, [p.stem for p in ROOT.glob("*/*.lap")]) if ROOT.is_dir() else ([], False)
    here = [] if wait else not_ours(con, here)
    destroy_files(here)
    _say_not_ours(con, "here", [])
    with locks.MIRROR:
        there, wait = strays(con, _copies(backend))
        there = [] if wait else not_ours(con, there)
        for fid in there:
            for ext in (".lap", ".key"):
                backend.delete(MIRROR + fid + ext)
    _say_not_ours(con, "copies", [])
    forget_orphans(con, here + there)
    con.commit()
    return len(here), len(there)

def _copies(backend):

    return [f for f in (n_[len(MIRROR):-4] for n_ in backend.list(MIRROR) if n_.endswith(".lap")) if re.fullmatch(r"[0-9a-f]{32}", f)]

def rekey(row, dst, new_key=None):

    new_key = new_key or perennis.new_key().hex()
    return new_key, rekey_file(path_of(row["id"]), dst, row, row["fkey"], new_key)

def rekey_file(src, dst, row, old_key, new_key):

    fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with open(src, "rb") as f:
            n = perennis.rekey(f, lambda b: _write_all(fd, b), row["id"], old_key, new_key, complete=row["state"] == "done",
                               size=row["size"], records=row["records"])
        os.fsync(fd)
    finally:
        os.close(fd)
    return n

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
        verify(r)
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
            perennis.decrypt_to_path(tmp, r["id"], m["fkey"], out, size=r["size"])
        finally:
            tmp.unlink(missing_ok=True)
        n += 1
    return n

MIRROR = "photos/"

def fetch_back(r, backend, con=None):

    name = MIRROR + f"{r['id']}.lap"
    if backend.stat(name) not in (None, r["ct_len"]):
        raise CopyUnreadable(f"the mirror copy of {r['name']} is not the size it should be")
    bring_back(r, backend, name, con)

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
    if folder_state(con) == "lost":
        return copied, fetched, removed
    mark = location_mark(backend)
    rows = con.execute("SELECT * FROM photo_files WHERE state='done'").fetchall()
    from vault import offsite
    if offsite.is_offsite(backend):
        skip = offsite.excluded(con)
        rows = [r for r in rows if r["session_id"] not in skip]
    for r in rows:
        p, name = path_of(r["id"]), MIRROR + f"{r['id']}.lap"
        if not whole_here(r) and (n := backend.stat(name)) is not None:
            try:
                if _shut(backend, r, name) != n:
                    fetch_back(r, backend, con)
                    fetched += 1
            except CopyUnreadable:
                _shut(backend, r, name, n)
                LOCKED.add(r["id"])
            except Changed:
                pass
            continue
        if not whole_here(r):
            continue

        if r["mirrored"] == mark and (not audit or backend.stat(name) == r["ct_len"]):
            continue
        there = backend.stat(name)
        if there == r["ct_len"] and _remote_sha(backend, name) == _file_sha(p) and check(con, r):

            con.execute("UPDATE photo_files SET mirrored=? WHERE id=?", (mark, r["id"]))
            con.commit()
            continue
        opens = check(con, r)
        if opens is False and there is not None:
            try:
                if _shut(backend, r, name) != there:
                    fetch_back(r, backend, con)
                    note_damaged(con, r, False)
                    fetched += 1
            except CopyUnreadable:
                _shut(backend, r, name, there)
                LOCKED.add(r["id"])
            except Changed:
                pass
        if not opens:
            continue
        with open(p, "rb") as f:
            backend.put_stream(name, f)
        look_afresh(r["id"])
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
        loose, wait = strays(con, [f for f in _copies(backend) if f not in keep])
        old = orphan_age(con, loose)
        old = [] if wait else old
        for fid in old:
            for ext in (".lap", ".key"):
                try:
                    backend.delete(MIRROR + fid + ext)
                except Exception:
                    pass
            removed += 1

        forget_orphans(con, [f for f in old if not path_of(f).exists()])
        _say_not_ours(con, "copies", [] if wait else not_ours(con, [f for f in loose if f not in old]), lambda f: backend.stat(MIRROR + f + ".lap"))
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

