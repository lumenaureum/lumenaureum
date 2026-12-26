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
            D.snapshot(snap, src_path=db_path)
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
    for name, created in con.execute("""SELECT name, MIN(created) FROM vault_objects
                                        WHERE kind IN ('reset','reset-faces','manual','manual-faces','upgrade','upgrade-faces','found') AND deleted IS NULL
                                        GROUP BY name""").fetchall():
        if old(created):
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

def _sweep_unlisted(con, bks):

    known = {r[0] for r in con.execute("SELECT DISTINCT name FROM vault_objects")}
    now = datetime.now().isoformat(timespec="seconds")
    for b in bks:
        try:
            names = b.list("db/")
        except Exception:
            continue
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

