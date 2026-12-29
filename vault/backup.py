import hashlib
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
from datetime import datetime

from . import keys as K, seal as S, unpack, web as W

KEEP = 30
MANUAL_KEEP = 10

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import clockcheck
import datakey
import db as D

import threading
_ONE_AT_A_TIME = threading.Lock()
EXTRAS = []
BUNDLE_FILES = ("crm.db", "keyring.json", "settings.json", "storage.json", "deletions.json", "doc-numbers.json")

def sealed_backup(db_path, faces_dir=None, kind="db", keep=KEEP):

    with _ONE_AT_A_TIME:
        return _sealed_backup(db_path, faces_dir, kind, keep)

class Damaged(RuntimeError):
    pass

DAMAGED = "part of your database is damaged. Your older backups are kept"
RESCUED = ""
NOT_RESCUED = ". A rescue copy of it could not be made either"
RESCUE_DIR = "rescue/"
RESCUE_DAYS = 30
RESCUE_SEEN = "rescue_seen"

def rescue_name(pub):

    return f"{RESCUE_DIR}damaged-database-{K.name_mark(pub)}.age"

def _whole_copy(snap, db_path):

    try:
        D.snapshot(snap, src_path=db_path)
        chk = D.connect(snap)
        try:
            ok = chk.execute("PRAGMA integrity_check(1)").fetchone()[0] == "ok"
        finally:
            chk.close()
    except D.sqlite3.OperationalError:
        raise
    except D.sqlite3.DatabaseError as e:
        raise Damaged(DAMAGED) from e
    if not ok:
        raise Damaged(DAMAGED)

def _rescue(con, snap, db_path, bks, as_file=False):

    pub = K.master_pub(con)
    name = rescue_name(pub)
    new, whole = name[:-4] + "-new.age", False
    try:
        if as_file:
            for end in ("", "-wal"):
                if os.path.exists(db_path + end):
                    shutil.copyfile(db_path + end, snap + end)

        def write(wf):
            with tarfile.open(fileobj=wf, mode="w|") as tf:
                for end in ("", "-wal") if as_file else ("",):
                    if os.path.exists(snap + end):
                        tf.add(snap + end, arcname="crm.db" + end)
                tf.add(str(datakey.KEYRING), arcname="keyring.json")
        S.put_sealed(bks[:1], new, lambda: S._pipe_thread(write), [K.recipient(pub)])
        whole = True
        if not bks[0].replace(new, name):
            size = bks[0].stat(new)
            rd, t, box = S._pipe_thread(lambda wf: bks[0].get_stream(new, wf))
            try:
                bks[0].put_stream(name, rd)
            finally:
                rd.close()
            t.join(timeout=60)
            if "err" in box or bks[0].stat(name) != size:
                raise IOError("the rescue copy did not verify")
            bks[0].delete(new)
        con.execute("DELETE FROM settings WHERE key=?", (RESCUE_SEEN,))
        con.commit()
        return RESCUED
    except Exception:
        import logging
        logging.getLogger(__name__).exception("the rescue copy of the damaged database")
        if not whole:
            try:
                bks[0].delete(new)
            except Exception:
                pass
        return RESCUED if whole else NOT_RESCUED

def _rescue_ages(con, bks, now):

    name = rescue_name(K.master_pub(con))
    names = [n for n in (name, name[:-4] + "-new.age") if bks[0].stat(n) is not None]
    if not names or not clockcheck.steady(con, now.date()):
        return
    r = con.execute("SELECT value FROM settings WHERE key=?", (RESCUE_SEEN,)).fetchone()
    if not r or not r[0]:
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (RESCUE_SEEN, now.date().isoformat()))
    elif (now.date() - clockcheck.since(con, datetime.fromisoformat(r[0]).date())).days > RESCUE_DAYS:
        for n in names:
            bks[0].delete_verified(n)
        con.execute("DELETE FROM settings WHERE key=?", (RESCUE_SEEN,))
    con.commit()

def _sealed_backup(db_path, faces_dir, kind, keep):
    con = D.connect(db_path)
    try:
        K.init(con)
        if not K.master_pub(con):
            raise RuntimeError("no master key")
        bks = W.store_backends()
        tmpd = tempfile.mkdtemp(prefix="crm-seal-")
        try:
            snap = os.path.join(tmpd, "crm.db")
            try:
                _whole_copy(snap, db_path)
            except Damaged as e:
                raise Damaged(str(e) + _rescue(con, snap, str(db_path), bks, as_file=e.__cause__ is not None)) from e
            extras = {}
            for fn in EXTRAS:
                extras.update({n_: d_ for n_, d_ in fn() or [] if n_ in BUNDLE_FILES[2:] and d_})

            def write(tf):
                tf.add(snap, arcname="crm.db")
                tf.add(str(datakey.KEYRING), arcname="keyring.json")
                for name_, data_ in extras.items():
                    ti = tarfile.TarInfo(name_)
                    ti.size, ti.mode, ti.mtime = len(data_), 0o600, int(datetime.now().timestamp())
                    tf.addfile(ti, io.BytesIO(data_))
            names = [S.seal_tar(con, write, bks, kind=kind, prefix="db")]
            if faces_dir and os.path.isdir(faces_dir):
                ft = os.path.join(tmpd, "faces.tar")
                with tarfile.open(ft, "w") as tf:
                    S.add_tree(tf, faces_dir, "faces", skip_bad=True)
                names.append(S.seal_file(con, ft, bks, kind={"db": "faces", "manual": "manual-faces", "upgrade": "upgrade-faces", "reset": "reset-faces"}.get(kind, kind), prefix="db"))
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)
        import errtext
        try:
            prune(con, bks, keep)
            _rescue_ages(con, bks, datetime.now())
            stuck = ""
        except Exception as e:
            con.rollback()
            stuck = errtext.plain(e, 200)
        from . import sync as SY
        home = ""
        try:
            SY.run(con, bks[0])
            err = ""
        except SY.NotRemoved as e:
            err, stuck, home = "", stuck or e.old, e.home
        except Exception as e:
            con.rollback()
            err = errtext.named(e, 200)
        for key_, words_ in (("backup_second_error", err), ("backup_prune_error", stuck), ("backup_home_error", home)):
            con.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key_, words_))
        con.commit()
        return names
    finally:
        con.close()

def prune(con, bks, keep=KEEP):

    kept = []

    def drop(name):
        try:
            _drop(con, by, name, now)
        except D.sqlite3.Error:
            raise
        except Exception as e:
            kept.append(e)
    by = {b.kind: b for b in bks}
    now = datetime.now()
    ok = clockcheck.steady(con, now.date())

    def old(day):
        return ok and (now.date() - clockcheck.since(con, datetime.fromisoformat(day[:19]).date())).days > 30
    for kind, n_keep in (("db", keep), ("faces", keep), ("manual", MANUAL_KEEP), ("manual-faces", MANUAL_KEEP),
                         ("upgrade", 3), ("upgrade-faces", 3)):
        names = [r[0] for r in con.execute("""SELECT name FROM vault_objects WHERE kind=? AND deleted IS NULL
                                              GROUP BY name ORDER BY MAX(id) DESC""", (kind,))]
        first = _first_of_update(con, kind)
        for name in names[n_keep:]:
            if name not in first:
                drop(name)
    for (sid_, orphaned) in con.execute("SELECT session_id, orphaned FROM vault_keys WHERE orphaned IS NOT NULL").fetchall():
        if old(orphaned):
            try:
                S.destroy_session(con, sid_, bks)
            except IOError:
                pass
    others = {n for n, _size in not_ours(con)}
    for name, created in con.execute("""SELECT name, MIN(created) FROM vault_objects
                                        WHERE kind IN ('reset','reset-faces','manual','manual-faces','upgrade','upgrade-faces','found') AND deleted IS NULL
                                        GROUP BY name""").fetchall():
        if name not in others and old(created):
            drop(name)
    _sweep_unlisted(con, bks)
    if ok:
        for b in bks:
            _sweep_parts(b)
    con.commit()
    if kept:
        raise kept[0]

def _first_of_update(con, kind):

    if kind not in ("upgrade", "upgrade-faces"):
        return ()
    rows = con.execute("""SELECT name, MIN(id) FROM vault_objects WHERE kind='upgrade' AND deleted IS NULL
                          GROUP BY name ORDER BY MIN(id) DESC""").fetchall()
    try:
        r = con.execute("SELECT value FROM settings WHERE key='upgrade_from'").fetchone()
        was = json.loads(r[0]) if r and r[0] else {}
        was = was if isinstance(was, dict) else {}
    except Exception:
        was = {}
    of, first, after = None, None, None
    for i, (name, id_) in enumerate(rows):
        v = was.get(name)
        if of and v and v != of:
            break
        of, first, after = of or v, (name, id_), rows[i - 1][1] if i else None
    if not first or not of:
        return ()
    if kind == "upgrade":
        return (first[0],)
    r = con.execute("SELECT name FROM vault_objects WHERE kind='upgrade-faces' AND deleted IS NULL AND id > ? AND id < ? "
                    "ORDER BY id LIMIT 1", (first[1], after or 1 << 62)).fetchone()
    return (r[0],) if r else ()

def _sweep_parts(b):
    try:
        b.sweep_parts("db/")
    except Exception:
        import logging
        logging.getLogger(__name__).warning("pieces of an interrupted backup could not be removed", exc_info=True)

def not_ours(con):

    pub = K.master_pub(con)
    return [(r[0], r[1] or 0) for r in con.execute("SELECT name, MAX(size) FROM vault_objects WHERE kind='found' AND deleted IS NULL "
                                                  "GROUP BY name ORDER BY name") if not K.made_here(pub, r[0].split("/")[-1].split(".")[0])]

def drop_not_ours(con, bks):

    by, n, kept = {b.kind: b for b in bks}, 0, None
    for name, _size in not_ours(con):
        try:
            _drop(con, by, name, datetime.now())
            con.commit()
            n += not con.execute("SELECT 1 FROM vault_objects WHERE name=? AND deleted IS NULL", (name,)).fetchone()
        except D.sqlite3.Error:
            raise
        except Exception as e:
            kept = e
    if kept:
        raise kept
    return n

def _sweep_unlisted(con, bks):

    known = {r[0] for r in con.execute("SELECT DISTINCT name FROM vault_objects")}
    now = datetime.now().isoformat(timespec="seconds")
    for b in bks:
        try:
            names = b.list("db/")
        except Exception:
            continue
        for r in con.execute("SELECT id, name FROM vault_objects WHERE kind='found' AND deleted IS NULL AND backend=?", (b.kind,)).fetchall():
            if r[1] not in names:
                con.execute("UPDATE vault_objects SET deleted=? WHERE id=?", (now, r[0]))
        for n in names:
            if n not in known:
                try:
                    size = b.stat(n)
                    h_ = hashlib.sha256()

                    class _W:
                        def write(self, d):
                            h_.update(d)
                            return len(d)
                    b.get_stream(n, _W())
                    sha = h_.hexdigest()
                except Exception:
                    continue
                con.execute("INSERT INTO vault_objects (session_id, kind, name, backend, size, sha256, created) "
                            "VALUES (NULL, 'found', ?, ?, ?, ?, ?)", (n, b.kind, size, sha, now))

def _drop(con, by, name, now):
    rows = con.execute("SELECT id, backend FROM vault_objects WHERE name=? AND deleted IS NULL", (name,)).fetchall()
    if any(b not in by for _, b in rows):
        return
    for oid, backend in rows:
        by[backend].delete_verified(name)
        con.execute("UPDATE vault_objects SET deleted=? WHERE id=?", (now.isoformat(timespec="seconds"), oid))

def open_rescue(master_secret, dest_dir, backend, name=None):

    if os.path.exists(dest_dir):
        raise FileExistsError(dest_dir)
    ident = K.parse_secret(master_secret)
    there = sorted(n for n in backend.list(RESCUE_DIR) if n.endswith(".age") and (not name or n.startswith(name[:-4])))
    name = next((n for n in there if n.endswith("-new.age")), there[0] if there else None)
    if not name:
        raise FileNotFoundError("there is no rescue copy there")
    os.makedirs(dest_dir, mode=0o700)
    try:
        with S.fetched(name, backend, os.path.join(dest_dir, "sealed"), None) as sealed:
            unpack.bundle(sealed, [ident], dest_dir, ("crm.db", "crm.db-wal", "keyring.json"))
    except BaseException:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise
    return dest_dir

def recorded_sha(con, name, backend_kind=None):

    try:
        r = con.execute("SELECT sha256 FROM vault_objects WHERE name=? AND deleted IS NULL AND kind != 'found'" + (" AND backend=?" if backend_kind else "")
                        + " ORDER BY id DESC LIMIT 1", (name, backend_kind) if backend_kind else (name,)).fetchone()
    except Exception:
        return None
    return r[0] if r and r[0] else None

def restore(name, master_secret, dest_dir, backend=None, settings_only=False, expected_sha=None, plain_settings=True):

    if os.path.exists(dest_dir):
        raise FileExistsError(dest_dir)
    bk = backend or W.store_backends()[0]
    os.makedirs(dest_dir, mode=0o700)
    try:
        ident = K.parse_secret(master_secret)
        with S.fetched(name, bk, os.path.join(dest_dir, "sealed"), expected_sha) as sealed:
            unpack.bundle(sealed, [ident], dest_dir, BUNDLE_FILES, leave=() if plain_settings else ("settings.json",))
        key = datakey.unwrap_master(master_secret, ring_path=os.path.join(dest_dir, "keyring.json"))
        con = D.connect(os.path.join(dest_dir, "crm.db"), key=key)
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("the restored database failed its integrity check")
        finally:
            con.close()
        for f_ in ("deletions.json", "doc-numbers.json"):
            src_ = os.path.join(dest_dir, f_)
            if os.path.exists(src_):
                os.replace(src_, os.path.join(dest_dir, f_[:-5] + ".restored.json"))
        if settings_only:
            if not os.path.exists(os.path.join(dest_dir, "settings.json")):
                raise ValueError("this backup has no settings file (it was made before settings were included)")
            for f_ in os.listdir(dest_dir):
                if f_ != "settings.json":
                    os.remove(os.path.join(dest_dir, f_))
        return dest_dir
    except BaseException:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise

