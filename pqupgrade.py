import base64
import hashlib
import io
import json
import os
import secrets
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path

import agecrypt as AC
import datakey

JOURNAL_NAME = "pq-upgrade.json"
UNDO_NAME = "pq-upgrade-undo"
JOB = "pq-upgrade"
CHECK_JOB = "pq-backup-check"
FRESH_BACKUP_S = 15 * 60
HOOK = [None]

def journal_path():
    return datakey.DATA_DIR / JOURNAL_NAME

def undo_dir():
    return datakey.DATA_DIR / UNDO_NAME

def _at(point):
    if HOOK[0]:
        HOOK[0](point)

SCRATCH = ("crm-pq-check-", "crm-pq-after-")
IN_USE = ".in-use"
SCRATCH_GRACE = 3600

def _scratch(prefix):

    import fcntl
    d = tempfile.mkdtemp(prefix=prefix)
    fd = os.open(os.path.join(d, IN_USE), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return d, fd

def _drop_scratch(d, fd):
    try:
        shutil.rmtree(d, ignore_errors=True)
    finally:
        os.close(fd)

def clear_scratch():

    import fcntl
    import glob
    for pre in SCRATCH:
        for d in glob.glob(os.path.join(tempfile.gettempdir(), pre + "*")):
            try:
                fd = os.open(os.path.join(d, IN_USE), os.O_RDONLY)
            except FileNotFoundError:

                try:
                    if time.time() - os.stat(d).st_mtime >= SCRATCH_GRACE:
                        shutil.rmtree(d, ignore_errors=True)
                except OSError:
                    pass
                continue
            except OSError:
                continue
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.close(fd)
                continue
            try:
                shutil.rmtree(d, ignore_errors=True)
            finally:
                os.close(fd)

class BackupProblem(RuntimeError):
    pass

class VerifyFailed(RuntimeError):
    pass

def journal():
    try:
        return json.loads(journal_path().read_text())
    except (OSError, ValueError):
        return None

def _write_journal(j):
    p = journal_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(j, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)
    datakey._fsync_dir(p.parent)

def needed():

    if not datakey.exists():
        return False
    return not datakey.is_pq() or journal() is not None

def link_wanted(connect):

    if needed():
        return True
    if not datakey.is_pq():
        return False
    con = connect()
    try:
        if int(_setting(con, "pq_left", "0") or 0) or int(_setting(con, "pq_backups_left", "0") or 0):
            return True
        import pqvault
        return bool(pqvault.half_moved(con))
    except Exception:
        return False
    finally:
        con.close()

def under_way():

    return journal_path().exists()

def _setting(con, k, default=""):
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
    except Exception:
        return default
    return r[0] if r and r[0] is not None else default

def _put(con, k, v):
    con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (k, v))

BACKUP_KINDS = ("db", "manual", "upgrade")

def ensure_backup(connect, old=None, now=None, make=None):

    with AC.classic_allowed():
        try:
            return _ensure_backup(connect, old, now, make)
        except BackupProblem:
            if now == -1:
                raise
            return _ensure_backup(connect, old, -1, make)

def _ensure_backup(connect, old=None, now=None, make=None):

    from vault import backup as BK, web as VW
    if now is None:
        now = time.time()
    con = connect()
    try:
        r = con.execute(f"""SELECT name, MIN(created) FROM vault_objects WHERE kind IN ({','.join('?' * len(BACKUP_KINDS))})
                            AND deleted IS NULL GROUP BY name ORDER BY MAX(id) DESC LIMIT 1""", BACKUP_KINDS).fetchone()
    except Exception:
        r = None
    finally:
        con.close()
    name = None
    if r and now != -1:
        try:
            age_s = now - datetime.fromisoformat(r[1][:19]).timestamp()
        except (TypeError, ValueError):
            age_s = None
        if age_s is not None and 0 <= age_s <= FRESH_BACKUP_S:
            name = r[0]
    if name is None:
        try:
            if make is not None:
                name = make()
            else:
                if not VW.PATHS:
                    raise RuntimeError("the app has not said where its data is")
                names = BK.sealed_backup(str(VW.PATHS["db"]), str(VW.PATHS["faces"]) if VW.PATHS["faces"].exists() else None,
                                         kind="manual")
                name = names[0]
        except BackupProblem:
            raise
        except Exception as e:
            import errtext
            raise BackupProblem(f"A backup could not be made ({errtext.plain(e, 160)}).") from e
    con = connect()
    try:
        copies = con.execute("SELECT backend, size, sha256 FROM vault_objects WHERE name=? AND deleted IS NULL",
                             (name,)).fetchall()
    finally:
        con.close()
    try:
        by = {b.kind: b for b in VW.store_backends()}
    except Exception as e:
        import errtext
        raise BackupProblem(f"The backup location can't be opened ({errtext.plain(e, 160)}).") from e
    checked = 0
    for kind, size, sha in copies:
        bk = by.get(kind)
        if bk is None:
            continue
        h = hashlib.sha256()

        class _W:
            def write(self, b):
                h.update(b)
                return len(b)
        try:
            bk.get_stream(name, _W())
        except Exception as e:
            raise BackupProblem(f"The backup made for the upgrade can't be read back from the backup location ({e.__class__.__name__}).") from e
        if not sha or h.hexdigest() != sha:
            raise BackupProblem("The backup made for the upgrade doesn't read back as it was written.")
        checked += 1
    if not checked:
        raise BackupProblem("The backup made for the upgrade isn't on the backup location.")
    if old is not None:
        tmp, held = _scratch(SCRATCH[0])
        try:
            BK.restore(name, old, os.path.join(tmp, "r"), expected_sha=copies[0][2], plain_settings=False)
            Path(tmp, "r", "storage.json").unlink(missing_ok=True)
            _at("backup-check:opened")
        except Exception as e:
            import errtext
            raise BackupProblem(f"The backup made for the upgrade didn't open and check out with your current master "
                                f"key ({errtext.plain(e, 160)}).") from e
        finally:
            _drop_scratch(tmp, held)
    return name

STAGE_WORDS = {"start": "the master key upgrade", "backup": "the backup the upgrade makes",
               "photos": "giving every photo a new key", "vault": "moving the vault to new keys",
               "datakey": "changing the data key", "reseal": "sealing your earlier backups again"}
STAGES = ("backup", "photos", "vault", "datakey", "reseal")

def _file_size(p):
    try:
        return os.path.getsize(p)
    except OSError:
        return 0

def _sizes(connect):

    from vault import web as VW
    db = Path(VW.PATHS.get("db") or datakey.DATA_DIR / "crm.db")
    faces = Path(VW.PATHS.get("faces") or db.parent / "faces")
    out = dict(db=sum(_file_size(str(db) + x) for x in ("", "-wal")), faces=0, photo=0, vault={}, vphoto=0, backup={})
    if faces.is_dir():
        out["faces"] = sum(_file_size(f) for f in faces.iterdir())
    con = connect()
    try:
        try:
            r = con.execute("""SELECT MAX(MAX(COALESCE(ct_len, 0), COALESCE(size, 0))) FROM photo_files
                               WHERE state IN ('done', 'partial')""").fetchone()
            out["photo"] = int(r[0] or 0)
        except Exception:
            pass
        try:
            for where, kind, n in con.execute("""SELECT backend, kind, MAX(size) FROM vault_objects
                                                 WHERE deleted IS NULL GROUP BY backend, kind"""):
                n = int(n or 0)
                if kind in ("session", "photo"):
                    out["vault"][where] = max(out["vault"].get(where, 0), n)
                    if kind == "photo":
                        out["vphoto"] = max(out["vphoto"], n)
                elif kind in BACKUP_KINDS:
                    out["backup"][where] = max(out["backup"].get(where, 0), n)
        except Exception:
            pass
    finally:
        con.close()
    return out

_AUTO_SECOND = object()

def room_needs(connect, stage, backends=None, second=_AUTO_SECOND, sizes=None, upfront=False):

    import photostore
    if backends is None:
        try:
            from vault import web as VW
            backends = VW.store_backends()
        except Exception:
            backends = []
    if second is _AUTO_SECOND:
        try:
            from vault import sync as SY
            second = SY.second_backend()
        except Exception:
            second = None
    sz = sizes or _sizes(connect)
    whole = sz["db"] + sz["faces"] + (1 << 20)
    data = ("the data folder", str(datakey.DATA_DIR))
    tmp = ("the system's temporary folder", tempfile.gettempdir())
    out = []
    if stage == "backup":
        out.append(tmp + (2 * whole,))
        out += [("the backup location", bk, whole * (2 if upfront else 1)) for bk in backends]
    elif stage == "photos":
        out.append(("the photos folder", str(photostore.ROOT), sz["photo"]))
        mirror = second if second is not None else (backends[0] if backends else None)
        if mirror is not None:
            out.append(("the backup location" if any(mirror is b_ for b_ in backends) else "the second location",
                        mirror, sz["photo"]))
    elif stage == "vault":
        out.append(data + (2 * sz["vphoto"],))
        out += [("the backup location", bk, 2 * sz["vault"].get(bk.kind, 0)) for bk in backends]
        if second is not None and backends:
            out.append(("the second location", second, max(sz["vault"].values() or [0])))
    elif stage == "datakey":
        out.append(data + (sz["db"] + sz["faces"],))
    elif stage == "reseal":
        out += [("the backup location", bk, 2 * sz["backup"].get(bk.kind, 0)) for bk in backends]
        if second is not None and backends:
            out.append(("the second location", second, max(sz["backup"].values() or [0])))
    return out

def check_room(connect, stage, backends=None, second=_AUTO_SECOND):

    import spacecheck
    sz = _sizes(connect)
    if stage != "start":
        return spacecheck.check(STAGE_WORDS[stage], room_needs(connect, stage, backends, second, sz))
    return spacecheck.check(STAGE_WORDS["start"],
                            *[room_needs(connect, s, backends, second, sz, upfront=True) for s in STAGES])

def _ident(x):
    return x if isinstance(x, AC.Identity) or x is None else AC.parse_identity(x)

_AUTO = object()

DATA_KEY_STAGE = [True]

def run(connect, old, new, job=None, backends=None, mirror=_AUTO, make_backup=None, audit=None, password=None,
        ack=False):

    import pqdatakey as DK
    try:
        return _run(connect, old, new, job, backends, mirror, make_backup, audit, password, ack)
    except DK.PhotoProblem as e:
        j = journal()
        if j is not None:
            j["photo_problem"] = dict(stage=e.stage, photos=[list(p) for p in e.photos[:200]],
                                      more=max(0, len(e.photos) - 200))
            _write_journal(j)
        raise

def _run(connect, old, new, job, backends, mirror, make_backup, audit, password, ack):
    from vault import keys as K, web as VW
    old_id, new_id = _ident(old), _ident(new)
    if new_id is None or new_id.kind != "pq":
        raise ValueError("The new master key is the post-quantum kind (it starts AGE-SECRET-KEY-PQ-1).")
    if old_id is not None and old_id.kind != "x25519":
        raise ValueError("The current master key is the classic kind (it starts AGE-SECRET-KEY-1).")
    new_pub = new_id.public()
    key = datakey.dk()
    clear_scratch()
    j = journal()
    if j is None and datakey.is_pq():

        con = connect()
        try:
            old_pub = _setting(con, "pq_old_pub")
        finally:
            con.close()
        if datakey.master_pub() != new_pub:
            raise ValueError("That isn't this studio's master key.")
        j = dict(v=1, state="rewrap", new_pub=new_pub, old_pub=old_pub, started=datetime.now().isoformat(timespec="seconds"), backup="",
                 followup=True)
        _write_journal(j)
    elif j is None:
        cur = datakey.master_pub()
        if old_id is not None:
            if old_id.public() != cur or not _opens_keyring(old_id, key):
                raise ValueError("That isn't the master key this studio uses now, so nothing was changed.")
            _sessions_open(connect, old_id)
        _at("preflight")
        check_room(connect, "start", backends)
        name = ensure_backup(connect, old_id, make=make_backup)
        _at("backup-checked")
        con = connect()
        try:
            upto = con.execute("SELECT COALESCE(MAX(id), 0) FROM vault_objects").fetchone()[0]
        finally:
            con.close()
        j = dict(v=1, state="switch", new_pub=new_pub, old_pub=cur, backup=name, old_upto=upto,
                 started=datetime.now().isoformat(timespec="seconds"))
        _write_journal(j)
    else:
        if j.get("new_pub") != new_pub:
            raise ValueError("That isn't the new master key from the upgrade under way (the one shown then).")
        if old_id is not None and old_id.public() != j.get("old_pub"):
            raise ValueError("That isn't the master key this studio used before the upgrade.")
    j.pop("photo_problem", None)
    j["no_old"] = old_id is None
    _at("journal")
    progress = job if job is not None else {}
    said = {}
    if j["state"] == "switch":
        _switch(connect, j, old_id, new_id, key)
        j["state"] = "rewrap"
        _write_journal(j)
        _at("switched")
    backends = backends if backends is not None else VW.store_backends()
    if mirror is _AUTO:
        try:
            from vault import sync as SY
            mirror = SY.second_backend() or backends[0]
        except Exception:
            mirror = None
    for _ in range(3):
        if j["state"] == "rewrap":
            said = _rewrap(connect, j, old_id, new_id, backends, mirror, progress)
            j["state"] = "verify"
            j["left"] = said.get("left", 0)
            j["damaged"] = said.get("damaged", [])
            j["earlier"] = said.get("earlier", [])
            j["said"] = {k: v for k, v in said.items() if k not in ("damaged", "earlier")}
            _write_journal(j)
            _at("rewrapped")
        if j["state"] == "verify":
            bad = verify(connect, new_id, backends, mirror, j, progress)
            if bad:
                put_back = _restore_undo(backends, bad)
                j["state"] = "rewrap"
                _write_journal(j)
                if put_back is None:
                    continue
                raise VerifyFailed(f"{len(bad)} key record{'s' if len(bad) != 1 else ''} didn't open with the new key "
                                   f"({', '.join(bad[:3])}{' and more' if len(bad) > 3 else ''}); "
                                   f"{put_back} put back as they were, still opening with your current key. Nothing "
                                   "is lost. Try again.")
            j["state"] = "backup"
            _write_journal(j)
            _at("verified")
        if j["state"] == "backup":
            break
    if j["state"] != "backup":
        raise VerifyFailed("Key records kept changing while they were being checked. Try again.")

    import pqdatakey as DK
    if not j.get("stage2"):
        j["stage2"] = ("photos" if not j.get("followup") else "vault") if DATA_KEY_STAGE[0] else "fresh"
        _write_journal(j)
    name = j.get("fresh_backup") or ""

    if j["stage2"] == "photos":
        check_room(connect, "photos", backends, second=mirror if mirror is not None else None)
        rk = DK.rekey_photos(connect, j, new_pub, progress, mirror=mirror, ack=ack)
        j["rekey"] = {k: (v[:50] if isinstance(v, list) else v) for k, v in rk.items() if k != "unopened_ids"}
        j["unopened_all"] = rk.get("unopened") or []
        j["unopened_ids"] = rk.get("unopened_ids") or []
        if mirror is not None:
            import photostore
            c_ = connect()
            try:
                progress["message"] = "Copying the photos, under their new keys, to the backup location"
                with mirror.session():
                    photostore.mirror_pass(c_, mirror)
                j["rekey"]["mirror"] = "the copies on the backup location replaced"
            except Exception as e:
                j["rekey"]["mirror"] = (f"the copies on the backup location are replaced at the next nightly copy "
                                        f"(it couldn't be reached now: {e.__class__.__name__})")
            finally:
                c_.close()
        j["stage2"] = "vault"
        _write_journal(j)
        _at("photos-done")
    if j["stage2"] == "vault":
        import pqvault
        try:
            from vault import sync as SY
            second_ = SY.second_backend()
        except Exception:
            second_ = None
        check_room(connect, "vault", backends, second=second_ if backends else None)
        vr = pqvault.run(connect, j, new_id, backends, progress, second=second_ if backends else None, ack=ack)
        j["vault_rekey"] = {k: (v[:50] if isinstance(v, list) else v) for k, v in vr.items()}
        j["stage2"] = "datakey" if not j.get("followup") else "fresh"
        _write_journal(j)
        _at("vault-done")
    if j["stage2"] == "datakey":
        check_room(connect, "datakey", backends)
        progress["message"] = "Changing the data key (saving waits a few seconds)"
        j["datakey"] = DK.swap_data_key(connect, j, password)
        j["stage2"] = "fresh"
        _write_journal(j)
        _at("datakey-done")
    if j["stage2"] == "fresh":
        check_room(connect, "backup", backends)
        name = _backup_after(connect, new_id, make_backup)
        j["fresh_backup"] = name
        j["stage2"] = "reseal"
        _write_journal(j)
        _at("backed-up")
    if j["stage2"] == "reseal":
        try:
            from vault import sync as SY
            second = SY.second_backend()
        except Exception:
            second = None
        check_room(connect, "reseal", backends, second=second if backends else None)
        j["resealed"] = DK.reseal_backups(connect, j, old_id, new_id, backends, progress,
                                          second=second if backends else None)
        j["stage2"] = "final"
        _write_journal(j)
        _at("resealed")
    if j["stage2"] == "final":
        n_, bad = DK.open_every_photo(connect, progress, skip=set(j.get("unopened_all") or []))
        if bad and not ack:
            raise DK.PhotoProblem(DK.unreadable_words([b[1] for b in bad]) + ". Everything else is done.", bad, "final")
        j["opened"] = n_ - len(bad)
        j["final_bad"] = [list(b) for b in bad]
        _at("final-checked")
    left = j.get("left", 0)
    rs = j.get("resealed") or {}
    backups_left = rs.get("left", 0) + len(rs.get("failed") or [])
    said = said or j.get("said") or {}
    con = connect()
    try:
        if not _setting(con, "pq_upgraded"):
            _put(con, "pq_upgraded", j.get("started") or datetime.now().isoformat(timespec="seconds"))
            _put(con, "pq_old_upto", str(j.get("old_upto") or 0))
        _put(con, "pq_old_pub", j.get("old_pub") or "")
        vr = j.get("vault_rekey") or {}
        _put(con, "pq_left", str(left + int(vr.get("left") or 0)))
        _put(con, "pq_backups_left", str(backups_left))
        bad_now = [list(b) for b in (j.get("final_bad") or [])]
        bad_now += [[i_, n_] for i_, n_ in zip(j.get("unopened_ids") or [], j.get("unopened_all") or [])]
        if bad_now or j.get("final_bad") is not None:
            _put(con, UNREADABLE, json.dumps(bad_now))
        con.commit()
    finally:
        con.close()
    shutil.rmtree(undo_dir(), ignore_errors=True)
    journal_path().unlink(missing_ok=True)
    datakey._fsync_dir(journal_path().parent)
    _at("finished")
    line = (f"Upgraded the master key to the post-quantum kind: {said.get('local', 0)} photo key"
            f"{'s' if said.get('local', 0) != 1 else ''}, {said.get('vault', 0)} vault key file"
            f"{'s' if said.get('vault', 0) != 1 else ''} and {said.get('sessions', 0)} session key"
            f"{'s' if said.get('sessions', 0) != 1 else ''} moved, every one checked with the new key; a backup sealed "
            "to the new key opened and checked out")
    damaged = j.get("damaged") or []
    if damaged:
        line += (f". {len(damaged)} key file{'s' if len(damaged) != 1 else ''} in the vault could not be opened with "
                 f"the current key before the upgrade (missing or damaged) and {'was' if len(damaged) == 1 else 'were'} "
                 f"left as {'it was' if len(damaged) == 1 else 'they were'}: "
                 + ", ".join(d.split(":", 1)[1] for d in damaged[:5]) + (" and more" if len(damaged) > 5 else ""))
    earlier = j.get("earlier") or []
    if earlier:
        line += (f". {len(earlier)} key file{'s' if len(earlier) != 1 else ''} already on an earlier post-quantum master "
                 f"key (from before a backup was restored) {'was' if len(earlier) == 1 else 'were'} left as "
                 f"{'it was' if len(earlier) == 1 else 'they were'}: keep that key too, it still opens "
                 f"{'it' if len(earlier) == 1 else 'them'}")
    if left:
        line += (f". {left} key file{'s' if left != 1 else ''} in the vault still open{'s' if left == 1 else ''} only "
                 "with the old key: type it on Settings, Security to move them")
    rk = j.get("rekey") or {}
    if rk:
        line += (f". The data key is new: {rk.get('rekeyed', 0)} photo{'s' if rk.get('rekeyed', 0) != 1 else ''} "
                 "written again under new keys (each opened and compared first), the database and keyring under the new "
                 "data key")
        if rk.get("unopened"):
            line += (f"; {len(rk['unopened'])} photo{'s' if len(rk['unopened']) != 1 else ''} didn't open with "
                     f"{'its' if len(rk['unopened']) == 1 else 'their'} key in this database (one restored from before a "
                     f"key change) and {'was' if len(rk['unopened']) == 1 else 'were'} left as they are: run python -m "
                     f"vault.cli relink-photos ({', '.join(rk['unopened'][:3])})")
        if rk.get("mirror"):
            line += f"; {rk['mirror']}"
    if said.get("stale"):
        line += (f". {said['stale']} old photo cop{'ies' if said['stale'] != 1 else 'y'} left on a backup location from "
                 "before your second location was added (never read again, still on the old keys) removed")
        if rk.get("missing"):
            line += (f"; {len(rk['missing'])} photo file{'s' if len(rk['missing']) != 1 else ''} weren't here to change "
                     f"({', '.join(rk['missing'][:3])})")
    if rk.get("skipped"):
        line += (f"; {len(rk['skipped'])} photo{'s' if len(rk['skipped']) != 1 else ''} couldn't be given a new key and "
                 f"kept {'its' if len(rk['skipped']) == 1 else 'their'} old one, as you chose (still opening with it): "
                 + ", ".join(rk["skipped"][:5]) + (" and more" if len(rk["skipped"]) > 5 else ""))
    vr = j.get("vault_rekey") or {}
    if vr:
        line += (f". In the vault: {vr.get('archives', 0)} session archive{'s' if vr.get('archives', 0) != 1 else ''} "
                 f"sealed again to new post-quantum session keys ({vr.get('sessions', 0)} session"
                 f"{'s' if vr.get('sessions', 0) != 1 else ''}, the old session keys discarded) and "
                 f"{vr.get('photos', 0)} sealed photo{'s' if vr.get('photos', 0) != 1 else ''} given new keys, each "
                 "opened and compared before it replaced the old copy")
        for key_, words in (("damaged", "missing or damaged, left as they were"),
                            ("earlier", "on an earlier post-quantum key (keep that key too), left as they were"),
                            ("unopened", "didn't open with their own key, left as they were"),
                            ("kept", "kept on their old key, as you chose"),
                            ("behind", "on one location still on the old key, named (copy it there again from the "
                                       "other location, or remove that copy)")):
            if vr.get(key_):
                line += f"; {len(vr[key_])} {words}: " + ", ".join(d.split(":", 1)[1] for d in vr[key_][:5]) \
                    + (" and more" if len(vr[key_]) > 5 else "")
        if vr.get("left"):
            line += (f"; {vr['left']} still on the old key (it wasn't given): type it on Settings, Security to move "
                     f"{'it' if vr['left'] == 1 else 'them'}")
        if vr.get("half"):
            n_h = len(vr["half"])
            line += (f"; {n_h} session{'s' if n_h != 1 else ''} only partly moved ("
                     + ", ".join(f"session {s_}" for s_ in vr["half"][:5]) + (" and more" if n_h > 5 else "")
                     + f"): {'each' if n_h != 1 else 'it'} now seals to {'its' if n_h == 1 else 'their'} new key and "
                     "keeps the earlier one only for the archives named above. Repair or remove each of those, then "
                     "continue here to finish the move (you'll see a note on your Today page until then)")
        if vr.get("second"):
            line += f"; {vr['second']}"
    if j.get("opened") is not None:
        line += f"; all {j['opened']} photos here opened with their keys" if not j.get("final_bad") else \
            f"; {j['opened']} photos here opened with their keys"
    if j.get("final_bad"):
        fb = [b[1] for b in j["final_bad"]]
        line += (f". You chose to finish although {DK.unreadable_words(fb)}; they are named on every page until they "
                 "open: " + RELINK)
    if rs:
        line += (f". Earlier backups: {rs.get('resealed', 0)} sealed again to the new master key"
                 + (f", {rs['already']} already were" if rs.get("already") else ""))
        if rs.get("left"):
            line += (f"; {rs['left']} still sealed to the old master key (it wasn't given): keep the old key until they "
                     "age out, or type it on Settings, Security to seal them again")
        if rs.get("failed"):
            line += f"; kept as they were, named: {'; '.join(rs['failed'][:3])}"
        if rs.get("second"):
            line += f"; {rs['second']}"
        if rs.get("versioning"):
            line += f". Note: {rs['versioning']}"
    line += ". " + snapshot_words().rstrip(".")
    if audit:
        audit(line + (f" (backup {name})" if name else ""))
    return line + "."

UNREADABLE = "pq_unreadable"
RELINK = ("if you restored a backup made before a key change, run python -m vault.cli relink-photos with your master "
          "key (Operations in the docs); otherwise delete each one and upload it again")

def _opens_keyring(ident, key):
    try:
        import hmac
        return hmac.compare_digest(datakey.unwrap_master(ident), key)
    except ValueError:
        return False

def _sessions_open(connect, old_id):
    from vault import keys as K
    con = connect()
    try:
        K.init(con)
        for sid, wrapped in con.execute("SELECT session_id, wrapped FROM vault_keys").fetchall():
            if AC.kind_of(base64.b64decode(wrapped)) == "x25519":
                try:
                    K.unwrap(wrapped, old_id)
                except Exception as e:
                    raise ValueError("Your current master key didn't open every sealed session's key, so nothing "
                                     "was changed.") from e
    finally:
        con.close()

def _switch(connect, j, old_id, new_id, key):

    from vault import keys as K
    new_pub = j["new_pub"]
    _at("switch:keyring")
    if datakey.master_pub() != new_pub:
        datakey.replace_master(new_pub, key=key)
    if not _opens_keyring(new_id, key):
        raise VerifyFailed("The keyring didn't open with the new key; stopped.")
    _at("switch:db")
    con = connect()
    try:
        K.init(con)
        if K.master_pub(con) != new_pub:
            K.set_master_pub(con, new_pub)
        _at("switch:sessions")
        _sessions_to(con, old_id, new_id, new_pub)
    finally:
        con.close()

def _sessions_to(con, old_id, new_id, new_pub):

    from vault import keys as K
    out, fresh, left = [], [], 0
    try:
        has = {r[0] for r in con.execute("SELECT DISTINCT session_id FROM vault_objects WHERE kind='session' "
                                         "AND deleted IS NULL")}
    except Exception:
        has = set()
    for sid, pub, wrapped in con.execute("SELECT session_id, pub, wrapped FROM vault_keys").fetchall():
        if not AC.is_pq_public(pub) and sid not in has:
            sec, pub_ = AC.generate_pq()
            w = K.wrap(sec.encode(), new_pub)
            if K.unwrap(w, new_id).decode() != sec:
                raise VerifyFailed("a new session key didn't open with the new key; stopped")
            fresh.append((pub_, w, sid))
            continue
        if AC.kind_of(base64.b64decode(wrapped)) == "pq":
            continue
        if old_id is None:
            left += 1
            continue
        plain = K.unwrap(wrapped, old_id)
        w = K.wrap(plain, new_pub)
        if K.unwrap(w, new_id) != plain:
            raise VerifyFailed("a session key didn't open with the new key; stopped")
        out.append((w, sid))
    if out or fresh:
        try:
            con.executemany("UPDATE vault_keys SET wrapped=? WHERE session_id=?", out)
            con.executemany("UPDATE vault_keys SET pub=?, wrapped=? WHERE session_id=?", fresh)
            con.commit()
        except BaseException:
            con.rollback()
            raise
    return len(out) + len(fresh), left

def _local_rows(con):
    try:

        return con.execute("SELECT * FROM photo_files WHERE fkey != '' AND state NOT IN ('sealed', 'aside')").fetchall()
    except Exception:
        return []

def _earlier_pq(kp, new_id):

    try:
        blob = kp.read_bytes()
    except OSError:
        return False
    if AC.kind_of(blob) != "pq":
        return False
    try:
        AC.decrypt(blob, [new_id])
        return False
    except AC.DecryptError:
        return True

def _local_ok(kp, row, new_id):
    try:
        blob = kp.read_bytes()
        if AC.kind_of(blob) != "pq":
            return False
        m = json.loads(AC.decrypt(blob, [new_id]))
        return m.get("id") == row["id"] and m.get("fkey") == row["fkey"]
    except Exception:
        return False

def _stray_keys(con):

    import photostore
    if not photostore.ROOT.is_dir():
        return []
    known = {r["id"] for r in _local_rows(con)}
    try:
        known |= {r[0] for r in con.execute("SELECT id FROM photo_files WHERE state != 'aside'")}

    except Exception:
        pass
    return [p for p in sorted(photostore.ROOT.glob("*/*.key")) if p.stem not in known]

def _undo_name(name):
    return hashlib.sha256(name.encode()).hexdigest()

def _keep_aside(name, blob):
    d = undo_dir()
    d.mkdir(parents=True, exist_ok=True)
    p = d / _undo_name(name)
    if not p.exists():
        import photostore
        photostore.write_key_bytes(p, blob)
        (d / (_undo_name(name) + ".name")).write_text(name)

def _kept_aside(name):

    p = undo_dir() / _undo_name(name)
    try:
        return p.read_bytes()
    except OSError:
        return None

def _rewrap(connect, j, old_id, new_id, backends, mirror, progress):
    import photostore
    from vault import seal as S
    new_pub = j["new_pub"]
    out = dict(local=0, vault=0, sessions=0, left=0, mirror=0, damaged=list(j.get("damaged") or []),
               earlier=list(j.get("earlier") or []))
    held = None
    con = connect()
    try:
        _, left_s = _sessions_to(con, old_id, new_id, new_pub)
        out["sessions"] = sum(1 for (w,) in con.execute("SELECT wrapped FROM vault_keys")
                              if AC.kind_of(base64.b64decode(w)) == "pq")
        out["left"] += left_s
        rows = _local_rows(con)
        strays = _stray_keys(con)
        vrows = con.execute("""SELECT id, session_id, kind, name, backend FROM vault_objects WHERE deleted IS NULL
                               AND kind IN ('photo-key', 'session-key') ORDER BY id""").fetchall() \
            if con.execute("SELECT 1 FROM sqlite_master WHERE name='vault_objects'").fetchone() else []
        progress["total"] = len(rows) + len(strays) + len(vrows)
        progress["done"] = 0

        labels = {r["id"]: photostore.label_of(con, r) for r in rows}

        def one(i, r):
            kp = photostore.key_path(r["id"])
            if _earlier_pq(kp, new_id):

                out["earlier"].append(f"photos:{kp.name}")
                return
            if kp.exists() and r["state"] == "done" and photostore.key_fits(r) is False:

                out["earlier"].append(f"photos:{kp.name}")
                return
            if not _local_ok(kp, r, new_id):
                body = photostore.key_body(r, labels[r["id"]])
                ct = AC.encrypt(body, [new_pub])
                if AC.decrypt(ct, [new_id]) != body:
                    raise VerifyFailed(f"the new key record for {r['name']} didn't open; stopped")
                _at(f"local:{i}")
                photostore.write_key_bytes(kp, ct)
        for _ in _in_parallel(one, list(enumerate(rows))):
            out["local"] += 1
            progress["done"] += 1

        for kp in strays:
            blob = kp.read_bytes()
            if AC.kind_of(blob) == "pq":
                try:
                    AC.decrypt(blob, [new_id])
                except AC.DecryptError:
                    if f"photos:{kp.name}" not in out["earlier"]:
                        out["earlier"].append(f"photos:{kp.name}")
            if AC.kind_of(blob) == "x25519":
                if old_id is None:
                    out["left"] += 1
                else:
                    try:
                        plain = AC.decrypt(blob, [old_id])
                    except AC.AgeError:
                        out["left"] += 1
                        progress["done"] += 1
                        continue
                    ct = AC.encrypt(plain, [new_pub])
                    if AC.decrypt(ct, [new_id]) != plain:
                        raise VerifyFailed("a new key record didn't open; stopped")
                    _keep_aside("photos:" + kp.name, blob)
                    photostore.write_key_bytes(kp, ct)
                    out["local"] += 1
            progress["done"] += 1

        import contextlib
        held = contextlib.ExitStack()
        for b_ in ([mirror] if mirror is not None else []) + list(backends):
            held.enter_context(b_.session())
        held.__enter__()
        if mirror is not None:
            from vault import offsite
            skip = offsite.excluded(con) if offsite.is_offsite(mirror) else set()
            mrows = [r_ for r_ in con.execute(
                "SELECT id, session_id FROM photo_files WHERE state='done' AND mirrored IS NOT NULL").fetchall()
                if r_["session_id"] not in skip]
            for i, r in enumerate(mrows):
                progress["message"] = f"Copying the photos' key records to the backup location: {i + 1} of {len(mrows)}"
                kp = photostore.key_path(r["id"])
                if not kp.exists():
                    continue
                kb = kp.read_bytes()
                name = photostore.MIRROR + f"{r['id']}.key"
                try:
                    if _remote_bytes(mirror, name) == kb:
                        continue
                    _at(f"mirror:{i}")
                    mirror.put_stream(name, io.BytesIO(kb))
                    if _remote_bytes(mirror, name) != kb:
                        raise IOError("did not read back")
                    out["mirror"] += 1
                except Exception:
                    con.execute("UPDATE photo_files SET mirrored=NULL WHERE id=?", (r["id"],))
                    con.commit()

        out["stale"] = sweep_stale_copies(con, mirror, backends)

        by = {b.kind: b for b in backends}
        for i, (oid, sid, kind, name, where) in enumerate(vrows):
            progress["done"] += 1
            progress["message"] = f"Moving the key files in the vault: {i + 1} of {len(vrows)}"
            bk = by.get(where)
            if bk is None:
                out["left"] += 1
                continue
            if f"{where}:{name}" in out["damaged"]:
                continue
            blob = _remote_bytes(bk, name)
            if blob is None:
                out["damaged"].append(f"{where}:{name}")
                continue
            k_ = AC.kind_of(blob)
            if k_ == "pq":
                try:
                    AC.decrypt(blob, [new_id])
                except AC.DecryptError:
                    kept = _kept_aside(f"{where}:{name}")
                    if kept is not None and AC.kind_of(kept) != "pq":

                        bk.put_stream(name, io.BytesIO(kept))
                        if _remote_bytes(bk, name) != kept:
                            raise VerifyFailed(f"{name} couldn't be put back from the copy kept aside; stopped. "
                                               "Nothing is lost: the copy stays in the data folder. Try again.")
                        blob, k_ = kept, AC.kind_of(kept)
                    else:

                        if f"{where}:{name}" not in out["earlier"]:
                            out["earlier"].append(f"{where}:{name}")
                        continue
            if k_ == "pq":
                _vault_record(con, oid, blob)
                out["vault"] += 1
                continue
            if old_id is None:
                out["left"] += 1
                continue
            try:
                plain = AC.decrypt(blob, [old_id])
            except AC.AgeError:
                out["damaged"].append(f"{where}:{name}")
                continue
            if kind == "session-key":

                from vault import keys as K_
                m = json.loads(plain)
                try:
                    m["wrapped"] = K_.matching_wrap(con, sid, m["wrapped"], old_id, new_pub)
                except Exception:
                    out["damaged"].append(f"{where}:{name}")
                    continue
                plain = json.dumps(m).encode()
            ct = AC.encrypt(plain, [new_pub])
            if AC.decrypt(ct, [new_id]) != plain:
                raise VerifyFailed(f"the new copy of {name} didn't open; stopped")
            _keep_aside(where + ":" + name, blob)
            _at(f"vault:{i}:before")
            bk.put_stream(name, io.BytesIO(ct))
            _at(f"vault:{i}:after")
            if _remote_bytes(bk, name) != ct:
                bk.put_stream(name, io.BytesIO(blob))
                raise VerifyFailed(f"the new copy of {name} didn't read back; the old one is back in place")
            _vault_record(con, oid, ct)
            out["vault"] += 1
        _ = S
    finally:
        if held is not None:
            held.close()
        con.close()
    return out

WORKERS = 4

def _in_parallel(fn, argsets):

    from concurrent.futures import ThreadPoolExecutor
    ex = ThreadPoolExecutor(WORKERS)
    try:
        futs = [ex.submit(fn, *a) for a in argsets]
        for f in futs:
            yield f.result()
    except BaseException:
        ex.shutdown(wait=True, cancel_futures=True)
        raise
    ex.shutdown(wait=True)

def sweep_stale_copies(con, mirror, backends):

    import photostore
    if mirror is None:
        return 0
    here = photostore.location_mark(mirror)
    n = 0
    for b in backends:
        if photostore.location_mark(b) == here:
            continue
        try:
            names = b.list(photostore.MIRROR)
        except Exception:
            continue
        fids = {nm[len(photostore.MIRROR):].rsplit(".", 1)[0] for nm in names if nm.endswith((".lap", ".key"))}
        loose, wait = photostore.strays(con, sorted(fids))
        others = set(photostore.not_ours(con, loose))
        for fid in sorted(fids):
            r = con.execute("SELECT id, state FROM photo_files WHERE id=?", (fid,)).fetchone()
            if r is None and (wait or fid not in loose or fid in others):
                continue
            try:
                here_ = r is not None and photostore.path_of(fid).exists()
            except photostore.UploadError:
                continue
            if r is not None and r["state"] == "done" and not here_:
                continue
            for ext in (".lap", ".key"):
                try:
                    if b.stat(photostore.MIRROR + fid + ext) is not None:
                        b.delete_verified(photostore.MIRROR + fid + ext)
                except Exception:
                    pass
            n += 1
    return n

def _vault_record(con, oid, blob):
    con.execute("UPDATE vault_objects SET size=?, sha256=? WHERE id=?", (len(blob), hashlib.sha256(blob).hexdigest(), oid))
    con.commit()

def _remote_bytes(bk, name):
    buf = io.BytesIO()
    try:
        if bk.stat(name) is None:
            return None
        bk.get_stream(name, buf)
    except FileNotFoundError:
        return None
    return buf.getvalue()

def verify(connect, new_id, backends, mirror, j, progress=None):

    import contextlib
    with contextlib.ExitStack() as held:
        for b_ in ([mirror] if mirror is not None else []) + list(backends):
            held.enter_context(b_.session())
        return _verify(connect, new_id, backends, mirror, j, progress)

def _verify(connect, new_id, backends, mirror, j, progress=None):
    import photostore
    from vault import keys as K
    bad = []
    key = datakey.dk()
    if not _opens_keyring(new_id, key):
        bad.append("keyring.json")
    con = connect()
    try:
        K.init(con)
        if K.master_pub(con) != j["new_pub"]:
            bad.append("the stored master public key")
        for sid, wrapped, old_w in con.execute("SELECT session_id, wrapped, old_wrapped FROM vault_keys").fetchall():
            if AC.kind_of(base64.b64decode(wrapped)) != "pq":
                if not j.get("no_old"):
                    bad.append(f"session {sid}'s key")
                continue
            try:
                K.unwrap(wrapped, new_id)
                if old_w:
                    K.unwrap(old_w, new_id)
            except Exception:
                bad.append(f"session {sid}'s key")
        earlier_ = set(j.get("earlier") or [])

        def check(r):
            kp = photostore.key_path(r["id"])
            if f"photos:{kp.name}" in earlier_:
                return None
            return f"photos:{kp.name}" if kp.exists() and not _local_ok(kp, r, new_id) else None
        bad += [b for b in _in_parallel(check, [(r,) for r in _local_rows(con)]) if b]
        earlier = set(j.get("earlier") or [])
        for kp in _stray_keys(con):
            blob = kp.read_bytes()
            if AC.kind_of(blob) == "pq" and f"photos:{kp.name}" not in earlier:
                try:
                    AC.decrypt(blob, [new_id])
                except AC.AgeError:
                    bad.append(f"photos:{kp.name}")
        if mirror is not None:
            for r in con.execute("SELECT id FROM photo_files WHERE state='done' AND mirrored IS NOT NULL").fetchall():
                kp = photostore.key_path(r["id"])
                if kp.exists() and _remote_bytes(mirror, photostore.MIRROR + f"{r['id']}.key") != kp.read_bytes():
                    bad.append(f"mirror:{r['id']}.key")
        by = {b.kind: b for b in backends}
        if con.execute("SELECT 1 FROM sqlite_master WHERE name='vault_objects'").fetchone():
            for oid, sid, kind, name, where, sha in con.execute(
                    """SELECT id, session_id, kind, name, backend, sha256 FROM vault_objects WHERE deleted IS NULL
                       AND kind IN ('photo-key', 'session-key')""").fetchall():
                bk = by.get(where)
                if bk is None or f"{where}:{name}" in (j.get("damaged") or []) or f"{where}:{name}" in (j.get("earlier") or []):
                    continue
                blob = _remote_bytes(bk, name)
                if blob is None:
                    bad.append(f"{where}:{name}")
                    continue
                if AC.kind_of(blob) != "pq":
                    if not j.get("no_old"):
                        bad.append(f"{where}:{name}")
                    continue
                try:
                    m = json.loads(AC.decrypt(blob, [new_id]))
                except Exception:
                    bad.append(f"{where}:{name}")
                    continue
                if hashlib.sha256(blob).hexdigest() != sha or (kind == "session-key" and m.get("archive") != name[:-4]) \
                        or (kind == "photo-key" and m.get("id") != name.rsplit("/", 1)[-1][:-4]):
                    bad.append(f"{where}:{name}")
    finally:
        con.close()
    return bad

def _restore_undo(backends, bad):

    import photostore
    d = undo_dir()
    by = {b.kind: b for b in backends}
    n, any_kept = 0, False
    for item in bad:
        where, _, name = item.partition(":")
        key_ = f"{where}:{name}"
        p = d / _undo_name(key_)
        if not p.exists():
            continue
        any_kept = True
        blob = p.read_bytes()
        if where == "photos":
            photostore.write_key_bytes(photostore.ROOT / name[:2] / name, blob)
        elif where in by:
            by[where].put_stream(name, io.BytesIO(blob))
        n += 1
    return n if any_kept else None

def _backup_after(connect, new_id, make_backup):

    from vault import backup as BK, web as VW
    if make_backup is not None:
        name = make_backup()
    elif VW.PATHS:
        name = BK.sealed_backup(str(VW.PATHS["db"]), str(VW.PATHS["faces"]) if VW.PATHS["faces"].exists() else None,
                                kind="manual")[0]
    else:
        return ""
    con = connect()
    try:
        sha = BK.recorded_sha(con, name)
    finally:
        con.close()
    tmp, held = _scratch(SCRATCH[1])
    try:
        BK.restore(name, new_id, os.path.join(tmp, "r"), expected_sha=sha, plain_settings=False)
        Path(tmp, "r", "storage.json").unlink(missing_ok=True)
        _at("backup-after:opened")
    finally:
        _drop_scratch(tmp, held)
    return name

SNAPSHOT_WORDS = ("Once you are satisfied with the upgrade, delete snapshots of your studio's data taken before it, here "
                  "and anywhere they are replicated, so old copies are gone too.")

def fs_type(path):

    try:
        best, kind = "", ""
        real = os.path.realpath(str(path))
        with open("/proc/self/mounts") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mnt = parts[1].replace("\\040", " ")
                if (real == mnt or real.startswith(mnt.rstrip("/") + "/")) and len(mnt) > len(best):
                    best, kind = mnt, parts[2]
        return kind
    except OSError:
        return ""

def snapshot_words(paths=None):

    import photostore
    paths = paths or [datakey.DATA_DIR, photostore.PHOTOS_ROOT]
    if any(fs_type(p) == "zfs" for p in paths):
        return (ZFS_LEAD + ": its snapshots keep the old copies (old key records, photos under their "
                "old keys, old backups) for as long as they exist. " + SNAPSHOT_WORDS)
    return SNAPSHOT_WORDS

ZFS_LEAD = "Your studio's data is on ZFS"

def without_snapshot_words(line):

    line = line or ""
    for lead in (ZFS_LEAD, SNAPSHOT_WORDS.split(",")[0]):
        i = line.find(". " + lead)
        if i >= 0:
            return line[:i] + "."
    return line

def old_key_needed(connect):

    con = connect()
    try:
        if not _setting(con, "pq_upgraded"):
            return 0, ""
        return int(_setting(con, "pq_backups_left", "0") or 0), ""
    except Exception:
        return 0, ""
    finally:
        con.close()

BLOCKED = {}
STATE = {}
STATE_TTL = 1800
OPEN = {"master_upgrade", "logout", "static", "healthz", "jobs_state", "idle_left", "idle_stay"}

FIX_STORAGE = {"vault_view", "setup_conn_test", "setup_test"}
FINISH_FIRST = ("Finish the master key upgrade first (Settings, Security, Upgrading your master key). Until it is done "
                "nothing new is sealed, so uploads, backups and seals wait.")

datakey.ON_LOCK.append(STATE.clear)

def _purge():
    now = time.time()
    for k in [k for k, v in STATE.items() if now - v["at"] > STATE_TTL]:
        STATE.pop(k, None)

_OPENS = {}
OPENS_TTL = 600

def unreadable_now(connect, now=None):

    import photostore
    now = time.time() if now is None else now
    con = connect()
    try:
        raw = _setting(con, UNREADABLE)
        if not raw:
            return []
        out = []
        for fid, name in json.loads(raw):
            r = con.execute("SELECT * FROM photo_files WHERE id=?", (fid,)).fetchone()
            if r is None or r["state"] != "done" or not r["fkey"]:
                continue
            hit = _OPENS.get(fid)
            if hit is None or now - hit[0] > OPENS_TTL or hit[2] != r["fkey"]:
                try:
                    photostore.verify(r)
                    ok = True
                except Exception:
                    ok = False
                hit = _OPENS[fid] = (now, ok, r["fkey"])
            if not hit[1]:
                out.append((fid, name))
        return out
    except Exception:
        return []
    finally:
        con.close()

def unreadable_banner(connect):
    bad = unreadable_now(connect)
    if not bad:
        return None
    import pqdatakey as DK
    return DK.unreadable_words([b[1] for b in bad]) + " (named at the end of the master key upgrade). " + \
        RELINK[:1].upper() + RELINK[1:] + "."

def banner(connect):

    if BLOCKED and needed():
        return ("Your master key can't be upgraded yet: " + BLOCKED["why"] + " Until it is, nothing new is sealed: "
                "uploads, backups and seals wait. Fix the backup location (Settings, Backups), then try again on "
                "Settings, Security, Upgrading your master key.")
    if not datakey.is_pq():
        return None
    ub = unreadable_banner(connect)
    if ub:
        return ub
    try:
        con = connect()
        try:
            left = int(_setting(con, "pq_left", "0") or 0)
        finally:
            con.close()
    except Exception:
        return None
    try:
        con = connect()
        try:
            b_left = int(_setting(con, "pq_backups_left", "0") or 0)
        finally:
            con.close()
    except Exception:
        b_left = 0
    words = []
    if left:
        words.append(f"{left} key file{'s' if left != 1 else ''} in your vault still open{'s' if left == 1 else ''} "
                     "only with your old master key")
    if b_left:
        words.append(f"{b_left} earlier backup{'s are' if b_left != 1 else ' is'} still sealed to your old master key")
    if words:
        text = "; ".join(words)
        return (text[:1].upper() + text[1:] + ". Type the old key on Settings, Security, Upgrading your master key, "
                "to move them to the new one (or keep the old key until those backups age out).")
    return None

def register(app, connect, audit):
    import jobs
    from flask import redirect, render_template, request, session, url_for

    def audit_line(text):
        with app.test_request_context():
            audit(text)
            from flask import g as g_
            if "db" in g_:
                g_.db.commit()

    def gate():
        if not datakey.is_unlocked() or not session.get("uid"):
            return None
        if session.get("pw_change"):
            return None

        ep = request.endpoint or ""
        if ep in OPEN or ep.startswith("static"):
            return None
        if not needed():
            return None
        con = connect()
        try:
            if _setting(con, "setup_complete") != "1":
                return None
        finally:
            con.close()
        if jobs.running(JOB) or jobs.running(CHECK_JOB):
            return None
        if BLOCKED and not under_way():

            if ep in FIX_STORAGE or (ep == "setup_step" and (request.view_args or {}).get("step") == "storage"):
                return None
        if request.headers.get("X-File-Name"):
            return {"ok": False, "message": FINISH_FIRST}, 409
        if request.method != "GET" or request.headers.get("X-LA-Inplace"):
            return FINISH_FIRST, 409, {"Content-Type": "text/plain; charset=utf-8"}
        return redirect(url_for("master_upgrade"))
    app.before_request_funcs.setdefault(None, []).append(gate)

    @app.errorhandler(AC.ClassicalRefused)
    def _classic_refused(e):

        words = FINISH_FIRST if needed() else str(e)
        if request.headers.get("X-File-Name"):
            return {"ok": False, "message": words}, 409
        return words, 409, {"Content-Type": "text/plain; charset=utf-8"}

    @app.context_processor
    def _pq_banner():
        return dict(pq_banner=lambda: banner(connect))

    def _throttled():
        th_ = app.config.get("key_throttle")
        return th_ is not None and th_.ip_blocked(request.remote_addr or "")

    def _wrong(what):
        th_ = app.config.get("key_throttle")
        if th_ is not None:
            th_.fail(request.remote_addr or "", what)

    def _page(**kw):
        r = app.make_response(render_template("master_upgrade.html", **kw))
        r.headers["Cache-Control"] = "no-store"
        r.headers["Referrer-Policy"] = "same-origin"
        return r

    def _password_ok(pw):

        try:
            got = datakey.unwrap_password(pw) if pw else None
        except ValueError:
            got = None
        import hmac
        return bool(got) and hmac.compare_digest(got, datakey.dk())

    def _start_job(old, new, password=None, ack=False):
        def work(job):
            from vault import web as VW
            with VW._NEW_MASTER_TURN:
                return run(connect, old, new, job=job, audit=audit_line, password=password, ack=ack)
        jobs.start(app, JOB, "Upgrading your master key", work, link=url_for("master_upgrade"))

    @app.route("/security/master-upgrade", methods=["GET", "POST"], endpoint="master_upgrade")
    def master_upgrade():
        _purge()
        sid = session.get("sid") or ""
        st = STATE.get(sid)
        err = None
        j = journal()
        followup = False
        half_ = []
        if not needed() and datakey.is_pq():
            c0 = connect()
            try:
                followup = bool(int(_setting(c0, "pq_left", "0") or 0) or int(_setting(c0, "pq_backups_left", "0") or 0))
                import pqvault
                half_ = pqvault.half_moved(c0)
                followup = followup or bool(half_)
            finally:
                c0.close()
        if request.method == "POST":
            act = request.form.get("act", "")
            if act == "retry":
                BLOCKED.clear()
                return redirect(url_for("master_upgrade"))
            if _throttled():
                err = "Too many wrong keys from here. Try again later."
            elif act == "check" and not j and not followup and not _password_ok(request.form.get("password")):
                _wrong("password for the upgrade")
                err = "That isn't your password. The upgrade needs it: the new data key is locked with it."
            elif act == "check" and not j and not followup:
                pw_ = request.form.get("password")
                old_txt = (request.form.get("old") or "").strip()
                old = None
                if not request.form.get("no_old"):
                    try:
                        old = AC.parse_identity(old_txt)
                        if old.kind != "x25519" or old.public() != datakey.master_pub() \
                                or not _opens_keyring(old, datakey.dk()):
                            raise ValueError
                    except Exception:
                        _wrong("current master key for the upgrade")
                        err = ("That isn't the master key this studio uses now (it starts AGE-SECRET-KEY-1). If you "
                               "don't have it here, choose \"I don't have it here\".")
                        old = False
                if old is not False:
                    import spacecheck
                    try:
                        check_room(connect, "start")
                    except spacecheck.NoRoom as e:
                        err, old = str(e), False
                if old is not False:
                    BLOCKED.clear()

                    def check(job):
                        clear_scratch()
                        try:
                            name = ensure_backup(connect, old)
                        except Exception as e:
                            import errtext
                            why = str(e) if isinstance(e, BackupProblem) else \
                                f"The backup couldn't be checked ({errtext.plain(e, 160)})."
                            BLOCKED["why"] = why
                            audit_line("The master key upgrade waits: " + why)
                            raise BackupProblem(why) from e
                        secret, pub = AC.generate_pq()
                        import keyconfirm
                        STATE[sid] = dict(old=old, secret=secret, pub=pub, want=keyconfirm.fingerprint(secret),
                                          at=time.time(), backup=name, password=pw_)
                        return "Your backup checked out."
                    jobs.start(app, CHECK_JOB, "Checking your backup before the master key upgrade", check,
                               link=url_for("master_upgrade"))
                    return redirect(url_for("master_upgrade"))
            elif act == "confirm" and st:
                import keyconfirm
                if not keyconfirm.matches(st["want"], keyconfirm.form_value(request.form)):
                    err = "That isn't exactly the new key. Check the copy you saved, then paste it again."
                else:
                    STATE.pop(sid, None)
                    _start_job(st["old"], st["secret"], st.get("password"))
                    return redirect(url_for("master_upgrade"))
            elif act == "resume" and (j or followup):
                try:
                    new = AC.parse_identity(request.form.get("new") or "")
                    want = (j or {}).get("new_pub") or datakey.master_pub()
                    if new.kind != "pq" or new.public() != want:
                        raise ValueError
                except Exception:
                    new = None
                    _wrong("new master key for the upgrade")
                    err = "That isn't the new master key (the one shown when the upgrade started)."
                old = None
                if new is not None and (request.form.get("old") or "").strip() and not request.form.get("no_old"):
                    try:
                        old = AC.parse_identity(request.form.get("old"))
                        con = connect()
                        try:
                            was = (j or {}).get("old_pub") or _setting(con, "pq_old_pub")
                        finally:
                            con.close()
                        if old.kind != "x25519" or old.public() != was:
                            raise ValueError
                    except Exception:
                        _wrong("old master key for the upgrade")
                        err, new = "That isn't the master key this studio used before the upgrade.", None
                pw_ = request.form.get("password") or ""
                if new is not None and pw_ and not _password_ok(pw_):
                    _wrong("password for the upgrade")
                    err, new = "That isn't your password.", None
                ack = bool(request.form.get("ack")) and bool((j or {}).get("photo_problem"))
                if new is not None:
                    if ack:
                        pp = (j or {}).get("photo_problem") or {}
                        audit_line("Chose to finish the master key upgrade without "
                                   + ", ".join(p_[1] for p_ in (pp.get("photos") or [])[:10])
                                   + (" and more" if len(pp.get("photos") or []) > 10 or pp.get("more") else "")
                                   + " (they don't check out; named until they do)")
                    _start_job(old, new, pw_ or None, ack=ack)
                    return redirect(url_for("master_upgrade"))
        jb, ck = jobs.JOBS.get(JOB), jobs.JOBS.get(CHECK_JOB)
        con = connect()
        try:
            left = int(_setting(con, "pq_left", "0") or 0)
        finally:
            con.close()
        n_old, newest_old = old_key_needed(connect) if datakey.is_pq() else (0, "")
        import keyconfirm
        st_ = STATE.get(sid)
        return _page(snapshots=snapshot_words(), banner_words=(banner(connect) or "").split(". Type")[0].lower(), st=st_, qr=keyconfirm.qr_svg(st_["secret"]) if st_ else None, err=err, journal=journal(), needed=needed(), blocked=BLOCKED.get("why"),
                     job=jb, check=ck, running=jobs.running(JOB) or jobs.running(CHECK_JOB), followup=followup,
                     half=half_,
                     left=left, n_old=n_old, newest_old=newest_old, relink=RELINK,
                     done_line=without_snapshot_words((jb or {}).get("message")),
                     problem=(journal() or {}).get("photo_problem"))

