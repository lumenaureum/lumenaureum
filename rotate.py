import json
import os
import secrets
from pathlib import Path

import datakey
import errtext
import db as D
from db import ident as db_ident
from vault import web as VW

MARK = D.DB_PATH.parent / "rotate.pending"
RUNNING = D.DB_PATH.parent / ".running"

def hold_running():

    import fcntl
    RUNNING.parent.mkdir(parents=True, exist_ok=True)
    f = open(RUNNING, "a")
    fcntl.flock(f, fcntl.LOCK_SH)
    return f

def app_running():
    import fcntl
    if not RUNNING.exists():
        return False
    with open(RUNNING, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
    return False
FACES = D.DB_PATH.parent / "faces"
STAGED = ".rot"

def pending():
    return MARK.exists()

def _counts(con):
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return {t: con.execute("SELECT COUNT(*) FROM " + db_ident(t)).fetchone()[0] for t in tables}

def _fetch_missing_photos(old):

    import photostore
    con = D.connect(key=old)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name='photo_files'").fetchone():
            return 0
        rows = [r for r in con.execute("SELECT * FROM photo_files WHERE state='done' AND mirrored IS NOT NULL").fetchall()
                if not photostore.path_of(r["id"]).exists()]
    finally:
        con.close()
    if not rows:
        return 0
    con = D.connect(key=old)
    try:
        if photostore.folder_state(con) == "lost":
            raise RuntimeError("The photos folder looks empty or not connected. Nothing was changed. Connect it, then rotate again.")
    finally:
        con.close()
    failed = []
    try:
        from vault import backends as VB
        raw = VW.CFG_PATH.read_bytes()
        cfg = json.loads(datakey.open_bytes(raw, "storage", label="storage", key=old) if raw.startswith(datakey.FILE_MAGIC) else raw)
        target = VB.from_config(cfg.get("secondary") or cfg["primary"])
    except Exception as e:
        target, failed = None, [f"the backup location can't be opened ({errtext.words(e)})"]
    for r in rows if target else []:
        try:
            photostore.fetch_back(r, target)
        except Exception as e:
            failed.append(f"{r['name']} ({errtext.words(e, 120)})")
    if failed:
        raise RuntimeError(f"{len(rows)} photo(s) are only on the backup location and could not all be fetched back: "
                           + "; ".join(failed[:5]) + ". Nothing was changed. Make the backup location reachable, then "
                           "rotate again.")
    return len(rows)

def stage(old, new, password, photos=True):

    _drop_staged()
    try:
        _stage(old, new, password, photos)
    except BaseException:
        if not pending():
            _drop_staged()
        raise

def _stage(old, new, password, photos):
    if photos:
        _fetch_missing_photos(old)
    db_new = Path(str(D.DB_PATH) + STAGED)
    D.remove_with_sidecars(db_new)
    con = D.connect(key=old)
    try:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        before = _counts(con)
        con.execute("ATTACH DATABASE ? AS rot KEY ?", (str(db_new), D.key_literal(datakey.db_key_hex(new))))
        con.execute("SELECT sqlcipher_export('rot')")
        D.set_user_version(con, "rot", con.execute("PRAGMA user_version").fetchone()[0])
        con.execute("DETACH DATABASE rot")
    finally:
        con.close()
    chk = D.connect(db_new, key=new)
    try:
        if chk.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or _counts(chk) != before:
            raise RuntimeError("the re-encrypted database did not check out; nothing was changed")
        try:
            owner = chk.execute("SELECT email FROM users ORDER BY id LIMIT 1").fetchone()
        except Exception:
            owner = None
        try:
            chk.execute("DELETE FROM settings WHERE key IN ('rotate_due', 'rotate_why')")
            chk.commit()
        except Exception:
            pass
        chk.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        chk.execute("PRAGMA journal_mode = DELETE")
    finally:
        chk.close()
    for f in (FACES.glob("*.jpg") if FACES.is_dir() else []):
        raw = f.read_bytes()
        data = datakey.open_bytes(raw, f"face:{f.stem}", label="faces", key=old) if raw.startswith(datakey.FILE_MAGIC) else raw
        datakey.write_sealed(Path(str(f) + STAGED), data, f"face:{f.stem}", label="faces", key=new)
    for name_, aad_ in (("deletions.enc", "deletions"), ("doc-numbers.enc", "numbers")):
        side = D.DB_PATH.parent / name_
        if side.exists():
            plain = datakey.open_bytes(side.read_bytes(), aad_, label=aad_, key=old)
            datakey.write_sealed(Path(str(side) + STAGED), plain, aad_, label=aad_, key=new)
    if VW.CFG_PATH.exists():
        raw = VW.CFG_PATH.read_bytes()
        plain = datakey.open_bytes(raw, "storage", label="storage", key=old) if raw.startswith(datakey.FILE_MAGIC) else raw
        datakey.write_sealed(Path(str(VW.CFG_PATH) + STAGED), plain, "storage", label="storage", key=new)
    if photos:
        _stage_photos(db_new, new)
    datakey.new_ring_for(new, password, datakey.master_pub(), path=Path(str(datakey.KEYRING) + STAGED),
                         owner_email=owner[0] if owner else None)
    MARK.write_text("1")

def _stage_photos(db_new, new):

    import photostore
    con = D.connect(db_new, key=new)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name='photo_files'").fetchone():
            return
        photostore.ensure_trail(con)
        for r in con.execute("SELECT * FROM photo_files").fetchall():
            src = photostore.path_of(r["id"])
            if not src.exists():
                continue
            r = photostore.keep_whole(con, r)
            if r is None or r["state"] == "aside":
                continue
            if r["state"] == "partial" and src.stat().st_size != r["ct_len"]:

                Path(str(src) + STAGED).write_bytes(b"")
                r = dict(dict(r), fkey=secrets.token_bytes(32).hex())
                con.execute("UPDATE photo_files SET fkey=?, received=0, ct_len=0, records=0 WHERE id=?", (r["fkey"], r["id"]))
                photostore.write_key(r, datakey.master_pub(), photostore.label_of(con, r),
                                     path=Path(str(photostore.key_path(r["id"])) + STAGED))
                continue
            if r["records"] == 0:
                continue
            fkey, ct_len = photostore.rekey(r, Path(str(src) + STAGED))

            trail = json.dumps(photostore.key_trail(r) + [photostore.trail_tag(r["fkey"], r["id"])])
            con.execute("UPDATE photo_files SET fkey=?, ct_len=?, mirrored=NULL, key_trail=? WHERE id=?",
                        (fkey, ct_len, trail, r["id"]))
            kp = photostore.key_path(r["id"])
            if kp.exists():
                photostore.write_key(dict(dict(r), fkey=fkey, key_trail=trail), datakey.master_pub(),
                                     photostore.label_of(con, r), path=Path(str(kp) + STAGED))
        con.commit()
    finally:
        con.close()

def finish():

    db_new = Path(str(D.DB_PATH) + STAGED)
    if db_new.exists():
        D.remove_with_sidecars(D.DB_PATH)
        os.replace(db_new, D.DB_PATH)
    for f in (FACES.glob("*.jpg" + STAGED) if FACES.is_dir() else []):
        os.replace(f, str(f)[:-len(STAGED)])
    import photostore
    for pat in ("*/*.lap" + STAGED, "*/*.key" + STAGED):
        for f in (photostore.ROOT.glob(pat) if photostore.ROOT.is_dir() else []):
            os.replace(f, str(f)[:-len(STAGED)])
    for name_ in ("deletions.enc", "doc-numbers.enc"):
        side_new = Path(str(D.DB_PATH.parent / name_) + STAGED)
        if side_new.exists():
            os.replace(side_new, D.DB_PATH.parent / name_)
    cfg_new = Path(str(VW.CFG_PATH) + STAGED)
    if cfg_new.exists():
        os.replace(cfg_new, VW.CFG_PATH)
    ring_new = Path(str(datakey.KEYRING) + STAGED)
    if ring_new.exists():
        os.replace(ring_new, datakey.KEYRING)
    MARK.unlink(missing_ok=True)

def _drop_staged():

    import photostore
    for f in ([Path(str(D.DB_PATH) + STAGED + s) for s in ("", "-wal", "-shm", "-journal")]
              + [Path(str(D.DB_PATH.parent / n) + STAGED) for n in ("deletions.enc", "doc-numbers.enc")]
              + [Path(str(p) + STAGED) for p in (VW.CFG_PATH, datakey.KEYRING)]
              + (list(FACES.glob("*.jpg" + STAGED)) if FACES.is_dir() else [])
              + ([f for x in ("lap", "key") for f in photostore.ROOT.glob(f"*/*.{x}{STAGED}")] if photostore.ROOT.is_dir() else [])):
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass

class AppRunning(Exception):
    pass

def hold_exclusive():

    import contextlib
    import fcntl

    @contextlib.contextmanager
    def held():
        RUNNING.parent.mkdir(parents=True, exist_ok=True)
        f = open(RUNNING, "a")
        try:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise AppRunning("Lumen Aureum is starting. Stop it first.") from None
            yield
        finally:
            f.close()
    return held()

def rotate(old, password):
    if app_running():
        raise AppRunning("Lumen Aureum is running. Stop it first: rotating under a running app would lose its writes.")
    with hold_exclusive():
        if pending():
            finish()
            return
        new = secrets.token_bytes(32)
        stage(old, new, password)
        finish()
        datakey.lock()

