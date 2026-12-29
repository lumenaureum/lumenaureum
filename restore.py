import hmac
import json
import os
import re
import secrets
import shutil
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import agecrypt as AC
import datakey
import db as D
import formats
import restoreswap

TTL = 900
PENDING = {}
_GUARD = threading.Lock()
NAME_OK = re.compile(r"^db/[A-Za-z0-9._-]{1,120}\.age$")
STAMP_OK = re.compile(r"^\d{4}-\d{2}-\d{2}-\d{6}$")
COPIED = ("deletions.json", "doc-numbers.json", "deletions.unverified.json")
FACES_KIND = {"db": "faces", "manual": "manual-faces", "upgrade": "upgrade-faces",
              "reset": "reset-faces"}
KEEP_DAYS = 30
WARN_DAYS = 5
BACKUP_KINDS = ("db", "faces", "manual", "manual-faces", "upgrade", "upgrade-faces", "reset", "reset-faces", "found")

PHOTOS_DUE = [None]
DISK_FULL = [None, None]
AFTER_APPLY = []

class Refused(Exception):
    pass

def data_dir():
    return Path(datakey.KEYRING).parent

def stage_dir():
    return data_dir() / restoreswap.STAGE

def upload_dir():
    return data_dir() / restoreswap.UPLOAD

def aside_root():
    return data_dir() / restoreswap.ASIDE

def _drop_stage():
    for p_ in (stage_dir(), upload_dir()):
        shutil.rmtree(p_, ignore_errors=True)

def forget():

    with _GUARD:
        PENDING.clear()
    _drop_stage()

datakey.ON_LOCK.append(lambda: PENDING.clear())

def take(tok):

    with _GUARD:
        p_ = PENDING.get(tok or "")
        if p_ and time.time() - p_["at"] > TTL:
            PENDING.pop(tok, None)
            p_ = None
            _drop_stage()
    return p_

def folder_backups(folder):

    root = os.path.abspath(folder)
    try:
        with os.scandir(os.path.join(root, "db")) as it:
            names = sorted("db/" + e.name for e in it
                           if not e.name.startswith(".") and NAME_OK.match("db/" + e.name) and e.is_file())
    except (OSError, ValueError):
        return []
    out = []
    for n in names:
        p_ = os.path.join(root, *n.split("/"))
        try:
            st = os.stat(p_)
        except OSError:
            continue
        at = datetime.fromtimestamp(st.st_mtime).astimezone()
        out.append(dict(name=n, created=at.replace(tzinfo=None).isoformat(timespec="seconds"), zone=at.tzname() or "",
                        size=st.st_size, what="In the folder", _ns=st.st_mtime_ns))
    out.sort(key=lambda r: (r["_ns"], r["name"]), reverse=True)
    for r in out:
        del r["_ns"]
    return out

def folder_choices():

    import setup as S_
    out = []
    for p_ in (S_.VAULT_MOUNT, str(data_dir() / "vault")):
        if p_ and os.path.isdir(os.path.join(p_, "db")) and p_ not in out:
            out.append(p_)
    return out

def set_aside_copies():

    root = aside_root()
    if not root.is_dir():
        return []
    out = []
    for d_ in sorted(root.iterdir(), reverse=True):
        if d_.is_dir() and STAMP_OK.match(d_.name) and (d_ / "crm.db").exists() and (d_ / "keyring.json").exists():
            out.append(dict(stamp=d_.name, when=datetime.strptime(d_.name, "%Y-%m-%d-%H%M%S").isoformat(),
                            path=str(d_)))
    return out

def aside_day(stamp):
    return datetime.strptime(stamp, "%Y-%m-%d-%H%M%S").date()

def expiring(today, days=WARN_DAYS, since=lambda day: day):

    root = aside_root()
    if not root.is_dir():
        return []
    out = []
    for d_ in sorted(root.iterdir()):
        if d_.is_dir() and STAMP_OK.match(d_.name):
            gone = since(aside_day(d_.name)) + timedelta(days=KEEP_DAYS)
            if gone - today <= timedelta(days=days):
                out.append(dict(stamp=d_.name, made=aside_day(d_.name), gone=max(gone, today)))
    return out

def holding(released, today, since=lambda day: day):

    root = aside_root()
    left = [d_.name for d_ in root.iterdir() if d_.is_dir() and STAMP_OK.match(d_.name) and d_.name > (released or "")] if root.is_dir() else []
    out = [dict(stamp=s, made=aside_day(s), gone=max(since(aside_day(s)) + timedelta(days=KEEP_DAYS), today)) for s in left]
    return max(out, key=lambda a: (a["gone"], a["stamp"]), default=None)

def expire(today, since=lambda day: day):

    root = aside_root()
    n = 0
    for d_ in (sorted(root.iterdir()) if root.is_dir() else []):
        if d_.is_dir() and STAMP_OK.match(d_.name) and since(aside_day(d_.name)) + timedelta(days=KEEP_DAYS) <= today:
            shutil.rmtree(d_, ignore_errors=True)
            n += not d_.exists()
    return n

def faces_partner(con, name):

    try:
        r = con.execute("SELECT MAX(kind), MAX(id) FROM vault_objects WHERE name=?", (name,)).fetchone()
        if not r or r[0] not in FACES_KIND:
            return None
        nxt = con.execute("SELECT MIN(id) FROM vault_objects WHERE kind=? AND id>?", (r[0], r[1])).fetchone()[0]
        f_ = con.execute("SELECT name FROM vault_objects WHERE kind=? AND id>? AND id<? AND deleted IS NULL "
                         "ORDER BY id LIMIT 1", (FACES_KIND[r[0]], r[1], nxt or 1 << 62)).fetchone()
        if not f_ and r[0] == "reset":
            from vault import web as W
            return W.reset_faces_before_161(con).get(name)
    except Exception:
        return None
    return f_[0] if f_ else None

def folder_partners(folder, name):

    def at(n):
        try:
            return os.stat(os.path.join(folder, *n.split("/"))).st_mtime_ns
        except OSError:
            return None
    rows = sorted((t, r["name"]) for r in folder_backups(folder) if (t := at(r["name"])) is not None)
    t0 = next((t for t, n in rows if n == name), None)
    if t0 is None:
        return []
    same = [n for t, n in rows if t == t0 and n != name]
    later = [n for t, n in rows if t0 < t <= t0 + 600 * 10**9][:1]
    return same + later

def open_faces(name, secret, backend, stage, sha=None):

    from vault import keys as K, seal as S, unpack
    try:
        with S.fetched(name, backend, str(Path(stage) / "faces.sealed"), sha) as sealed:
            return unpack.faces(sealed, [K.parse_secret(secret)], str(stage))
    except (S.Mismatch, unpack.NotOurs):
        raise
    except Exception as e:
        shutil.rmtree(Path(stage) / "faces", ignore_errors=True)
        if not _wrong_key(e) and disk_trouble(e):
            raise
        return False

def _has(con, table):
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())

def _one(con, sql, table):
    if not _has(con, table):
        return None
    try:
        return con.execute(sql).fetchone()[0]
    except Exception as e:
        if disk_trouble(e):
            raise
        return None

ONLINE = """SELECT g.session_id, s.gallery_id, g.host_fp, g.link_was FROM galleries g JOIN sessions s ON s.id=g.session_id
            WHERE s.gallery_id IS NOT NULL AND s.gallery_id != '' AND (g.upload_state IN ('uploading', 'awaiting')
            OR (g.upload_state='up' AND g.removed_at IS NULL))"""

def online(con):

    if not (_has(con, "galleries") and _has(con, "sessions")):
        return {}
    try:
        rows = con.execute(ONLINE).fetchall()
    except Exception as e:
        if disk_trouble(e):
            raise
        try:
            rows = con.execute("""SELECT g.session_id, s.gallery_id, '' AS host_fp, '' AS link_was FROM galleries g
                                  JOIN sessions s ON s.id=g.session_id WHERE g.upload_state='up' AND s.gallery_id != ''""").fetchall()
        except Exception:
            return {}
    return {r[1]: (r[0], r[2] or "", r[3] or "") for r in rows}

def _file_moment(con, path):

    from zoneinfo import ZoneInfo
    at = datetime.fromtimestamp(os.path.getmtime(path)).astimezone()
    try:
        at = at.astimezone(ZoneInfo(_setting(con, "timezone") or "UTC"))
    except Exception:
        return f"{formats.moment(at.replace(tzinfo=None))} {at.tzname()}"
    return formats.moment(at.replace(tzinfo=None))

def summary(con):

    def day(v):
        return str(v)[:10] if v else ""
    zone = _one(con, "SELECT value FROM settings WHERE key='timezone'", "settings") or os.environ.get("TZ") or "UTC"

    def utc_day(v):

        from datetime import timezone
        from zoneinfo import ZoneInfo
        try:
            t_ = datetime.strptime(str(v)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            return t_.astimezone(ZoneInfo(zone)).date().isoformat()
        except Exception:
            return day(v)
    return dict(
        clients=_one(con, "SELECT COUNT(*) FROM households WHERE COALESCE(demo, 0)=0", "households"),
        sessions=_one(con, "SELECT COUNT(*) FROM sessions s JOIN households h ON h.id=s.household_id "
                           "WHERE COALESCE(h.demo, 0)=0", "sessions"),
        galleries=len(online(con)),
        payments=_one(con, "SELECT COUNT(*) FROM payments", "payments"),
        newest_client=utc_day(_one(con, "SELECT MAX(created) FROM households WHERE COALESCE(demo, 0)=0", "households")),
        newest_session=day(_one(con, "SELECT MAX(created) FROM sessions", "sessions")),

        last_change=str(_one(con, "SELECT COALESCE((SELECT at FROM audit ORDER BY id DESC LIMIT 1), '')", "audit") or "")[:16],
        photos=_one(con, "SELECT COUNT(*) FROM photo_files WHERE session_id IS NOT NULL", "photo_files"),
        schema=con.execute("PRAGMA user_version").fetchone()[0])

def photo_ids(con):

    if not _has(con, "photo_files"):
        return set()
    return {r[0] for r in con.execute("SELECT id FROM photo_files")}

def kept_photo_ids(con):

    if not _has(con, "deleted_sessions"):
        return set()
    out = set()
    for (data,) in con.execute("SELECT data FROM deleted_sessions").fetchall():
        t_ = (json.loads(data).get("rows") or {}).get("photo_files")
        if t_:
            out |= {r[t_["cols"].index("id")] for r in t_["rows"]}
    return out

def any_set_aside():

    root = aside_root()
    return root.is_dir() and any(d_.is_dir() and STAMP_OK.match(d_.name) for d_ in root.iterdir())

def not_here(con):

    if not _has(con, "photo_files"):
        return 0, 0
    import photostore
    cols = {r[1] for r in con.execute("PRAGMA table_info(photo_files)")}
    rows = con.execute("SELECT id, " + ("mirrored" if "mirrored" in cols else "NULL") + " FROM photo_files "
                       "WHERE session_id IS NOT NULL AND state='done'").fetchall()
    gone = [r for r in rows if not photostore.path_of(r[0]).exists()]
    return len(gone), sum(1 for r in gone if r[1])

def inquiry_ids(con):

    if not _has(con, "studio_inquiries"):
        return set()
    return {r[0] for r in con.execute("SELECT sha256 FROM studio_inquiries")}

def order_ids(con):

    if not _has(con, "print_orders"):
        return set()
    return {r[0] for r in con.execute("SELECT oid FROM print_orders")}

def still_at(con, was, schema):

    if was.split(".")[0] in ("0", "1") and schema > 13:
        return False
    try:
        import json
        v = json.loads(_setting(con, "layout_from") or "{}")
        return (_setting(con, "app_version") or was) == was and not (v.get("from") == was and v.get("to") != was)
    except Exception:
        return True

def a_test_build(con, was, schema):

    if was.split(".")[0] not in ("0", "1") or schema <= 13 or (_setting(con, "app_version") or was) != was:
        return None
    try:
        v = json.loads(_setting(con, "layout_from") or "{}")
        if v and v.get("to") != was:
            return None
        came = list(json.loads(_setting(con, "upgrade_from") or "{}").values())
        return dict(says=was, layout=schema, came=v.get("from") or (came[-1] if came else ""))
    except Exception:
        return dict(says=was, layout=schema, came="")

def updated_to(con):

    try:
        return str(json.loads(_setting(con, "layout_from") or "{}").get("to") or "")
    except Exception:
        return ""

def signing_ids(con):

    return ({tuple(r) for r in con.execute("SELECT document_id, kept FROM signed_copies")} if _has(con, "signed_copies") else set(),
            {r[0] for r in con.execute("SELECT link_id FROM link_owners")} if _has(con, "link_owners") else set())

def other_ids(con):

    if not _has(con, "photo_files"):
        return set()
    return {r[0] for r in con.execute("SELECT id FROM photo_files WHERE session_id IS NULL")}

def _file_sha(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f_:
        while chunk := f_.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()

def upload_partner_sha(connect, db_path):

    from vault import backup as BK
    if connect is None:
        return None
    sha = _file_sha(db_path)
    c_ = connect()
    try:
        r = c_.execute("SELECT name FROM vault_objects WHERE sha256=? AND deleted IS NULL ORDER BY id DESC LIMIT 1",
                       (sha,)).fetchone()
        fname = r and faces_partner(c_, r[0])
        return fname and (BK.recorded_sha(c_, fname, "local") or BK.recorded_sha(c_, fname))
    except Exception:
        return None
    finally:
        c_.close()

def own_upload(connect, db_path):

    sha = _file_sha(db_path)
    c_ = connect()
    try:
        return bool(c_.execute("SELECT 1 FROM vault_objects WHERE sha256=? AND kind != 'found' LIMIT 1", (sha,)).fetchone())
    except Exception:
        return False
    finally:
        c_.close()

def _upgrade_from(connect, name):

    import json
    try:
        c_ = connect()
        try:
            r_ = c_.execute("SELECT value FROM settings WHERE key='upgrade_from'").fetchone()
        finally:
            c_.close()
        was = json.loads(r_[0]) if r_ and r_[0] else {}
        v_ = was.get(name, "") if isinstance(was, dict) else ""
        return v_ if re.fullmatch(r"[0-9][0-9A-Za-z.+-]{0,30}", v_ or "") else ""
    except Exception:
        return ""

def check(source, secret, *, connect=None, schema_now, fresh, folder="", upload=None, stamp="", faces_upload=None):

    from vault import backends as B, backup as BK, seal as S
    forget()
    if not fresh:
        _no_master_waiting(connect)
    stage = stage_dir()
    sha, checked, label, faces, fname, fsha, more = None, False, "", "", None, None, []
    went_back = ""
    try:
        own = source == "aside"
        if source == "aside":
            if not STAMP_OK.match(stamp or "") or not (aside_root() / stamp / "crm.db").exists():
                raise Refused("That copy isn't there any more. Choose another.")
            stage.mkdir(mode=0o700)
            for f_ in ("crm.db", "crm.db-wal", "crm.db-shm", "keyring.json", "storage.json"):
                if (aside_root() / stamp / f_).exists():
                    shutil.copy2(aside_root() / stamp / f_, stage / f_)
            if (aside_root() / stamp / "faces").is_dir():
                shutil.copytree(aside_root() / stamp / "faces", stage / "faces")
                faces = "restored"
            label = "the data set aside on " + formats.moment(stamp[:10])
        else:
            if source == "upload":
                if upload is None or not upload.filename:
                    raise Refused("Choose the backup file first.")
                up = upload_dir() / "db"
                up.mkdir(parents=True, mode=0o700)
                upload.save(str(up / "upload.age"))
                backend, name = B.LocalBackend(str(upload_dir()), read_only=True), "db/upload.age"
                label = "the file " + (os.path.basename(upload.filename)[:80] or "you chose")
                faces = "upload"
                if faces_upload is not None and faces_upload.filename:
                    faces_upload.save(str(up / "faces.age"))
                    fname, faces = "db/faces.age", "upload-chosen"
                    if not fresh:
                        fsha = upload_partner_sha(connect, str(up / "upload.age"))
                own = not fresh and own_upload(connect, str(up / "upload.age"))
            elif source.startswith("folder:"):
                name = source[7:]
                if not NAME_OK.match(name) or not folder or not os.path.isdir(folder):
                    raise Refused("Choose a backup from the list.")
                backend = B.LocalBackend(folder, read_only=True)
                label = "the backup in " + folder
                fname, *more = folder_partners(folder, name) or [None]
            else:
                if fresh or not NAME_OK.match(source or ""):
                    raise Refused("Choose a backup from the list.")
                name = source
                backend = None
                c_ = connect()
                try:
                    sha = BK.recorded_sha(c_, name, "local") or BK.recorded_sha(c_, name)
                    row = c_.execute("SELECT MIN(created) FROM vault_objects WHERE name=?", (name,)).fetchone()
                    fname = faces_partner(c_, name)
                    fsha = fname and (BK.recorded_sha(c_, fname, "local") or BK.recorded_sha(c_, fname))
                finally:
                    c_.close()
                label = "the backup of " + (formats.moment(row[0]) if row and row[0] else name)
                went_back = _upgrade_from(connect, name)
            checked = bool(sha)
            try:
                BK.restore(name, secret, str(stage), backend=backend, expected_sha=sha, plain_settings=False)
            except S.Mismatch:
                raise Refused("This backup is not the one the app made: its fingerprint differs from the one recorded "
                              "when it was made. It was not opened. Choose another backup.")
            except FileNotFoundError:
                raise Refused("That backup file isn't in the backup folder any more. Choose another.")
            except AC.DecryptError as e:
                raise Refused(_key_words() if _wrong_key(e) else disk_words(e) or _damaged_words())
            except ValueError as e:
                if (why := disk_words(e)):
                    raise Refused(why)
                words = str(e)
                if "unexpected entry" in words and "faces" in words:
                    raise Refused("That file holds only face photos (each backup has a second, smaller file for "
                                  "them). Choose the one made at the same time.")
                if "unexpected entry" in words:
                    raise Refused("That backup holds a file this version doesn't know, so it was not restored. If a "
                                  "later version of Lumen Aureum made it, update this one first.")
                if "not a Lumen Aureum backup" in words:
                    raise Refused("That file is not a Lumen Aureum backup.")
                if "integrity" in words:
                    raise Refused("That backup opened, but its database is damaged. Choose another backup.")
                raise Refused(_key_words())
            except Exception as e:

                raise Refused(_key_words() if _wrong_key(e) else disk_words(e) or _damaged_words())
            if fname:
                from vault import unpack, web as W
                try:
                    tried = []
                    for f_ in (fname, *more):
                        tried.append(open_faces(f_, secret, backend or W.store_backends()[0], stage, sha=fsha))
                        if tried[-1] is not False:
                            break
                    if tried[-1]:
                        faces = "restored"
                    elif faces == "upload-chosen":
                        faces = "upload-unopened"
                    else:
                        faces = "unopened" if False in tried else "none"
                except S.Mismatch:
                    if faces == "upload-chosen":
                        raise Refused("The face photos file you chose is not the one the app made with this backup: "
                                      "its fingerprint differs from the one recorded. Nothing was restored. Choose the "
                                      "face photos file made at the same time, or leave it out.")
                    raise Refused("The face photos file made with this backup is not the one the app made: its "
                                  "fingerprint differs from the one recorded. Nothing was restored. Choose another backup.")
                except unpack.NotOurs:
                    if faces == "upload-chosen":
                        raise Refused("The face photos file you chose holds something that isn't a face photo, so it is "
                                      "not one Lumen Aureum made. Nothing was restored. Choose the face photos file made "
                                      "at the same time as the backup, or leave it out.")
                    faces = "refused"
            elif not faces:
                faces = "none"
        try:
            key = datakey.unwrap_master(secret, ring_path=str(stage / "keyring.json"))
        except ValueError as e:
            if (why := disk_words(e)):
                raise Refused(why)
            raise Refused("That master key doesn't open the key inside this backup. Use the master key the studio "
                          "had when the backup was made.")
        from vault import keys as K
        con = D.connect(stage / "crm.db", key=key)
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise Refused("That copy opened, but its database is damaged. Choose another backup.")
            then = summary(con)
            if source.startswith("folder:"):
                label = f"the backup of {_file_moment(con, os.path.join(folder, *name.split('/')))} (in {folder})"
            then_online = online(con)
            then_photos = photo_ids(con)
            then_keys = _photo_keys(con)
            then_inq, then_orders = inquiry_ids(con), order_ids(con)
            then_signed, then_links = signing_ids(con)
            updated_already, updated_by, build = "", "", a_test_build(con, went_back, then["schema"]) if went_back else None
            if build:
                went_back = "the 2.0 test build"
            elif went_back and not still_at(con, went_back, then["schema"]):
                went_back, updated_already, updated_by = "", went_back, updated_to(con)
            missing, missing_mirrored = not_here(con)
            then_master = _quiet(lambda: K.master_pub(con))
            then_waiting = bool(_quiet(lambda: _setting(con, "master_pending")))
            then_due = (_quiet(lambda: PHOTOS_DUE[0](con)) or 0) if PHOTOS_DUE[0] else 0
        finally:
            con.close()
        if then["schema"] > schema_now:
            raise Refused("This backup was made by a newer version of Lumen Aureum. Update the app to that version "
                          "or later first, then restore it.")
        now, now_online, gone_photos, gone_other, older_key, rotate = None, {}, 0, 0, False, False
        other_key, relink = False, 0
        new_inq = new_orders = new_signed = 0
        new_links = False
        if not fresh:
            c_ = connect()
            try:
                now, now_online = summary(c_), online(c_)
                gone = photo_ids(c_) - then_photos
                gone_other = len(gone & other_ids(c_))
                gone_photos = len(gone) - gone_other
                new_inq = len(inquiry_ids(c_) - then_inq)
                new_orders = len(order_ids(c_) - then_orders)
                signed_, links_ = signing_ids(c_)
                new_signed, new_links = len({d_ for d_, _k in signed_ - then_signed}), bool(links_ - then_links)
                now_master = _quiet(lambda: K.master_pub(c_))
                older_key = bool(then_master and now_master and then_master != now_master)
                rotate = bool(_quiet(lambda: _setting(c_, "rotate_due")))

                other_key = not hmac.compare_digest(key, datakey.dk())
                relink = _rekeyed(then_keys, _photo_keys(c_)) if other_key else 0
            finally:
                c_.close()
        tok = secrets.token_urlsafe(16)
        with _GUARD:
            PENDING[tok] = dict(id=secrets.token_hex(8), stage=str(stage), key=key, label=label, checked=checked, then=then, now=now,
                                down=sorted(set(now_online) - set(then_online)) if not fresh else [],
                                marked=sorted(set(then_online) - set(now_online)) if not fresh else [],
                                gone_photos=gone_photos, gone_other=gone_other, at=time.time(), fresh=fresh, faces=faces,
                                older_key=older_key, rotate=rotate, waiting=then_waiting, photos_due=then_due,
                                missing=missing, missing_mirrored=missing_mirrored, new_inq=new_inq,
                                new_orders=new_orders, updated_already=updated_already, updated_by=updated_by, test_build=build,
                                new_signed=new_signed, new_links=new_links,
                                went_back=went_back, other_key=other_key, relink=relink, aside=source == "aside",
                                own=own or checked)
        return tok
    except Refused:
        _drop_stage()
        raise
    except Exception as e:
        why = disk_words(e)
        _drop_stage()
        if why:
            raise Refused(why) from e
        raise
    except BaseException:
        _drop_stage()
        raise
    finally:
        shutil.rmtree(upload_dir(), ignore_errors=True)

def _quiet(fn):
    try:
        return fn()
    except Exception as e:
        if disk_trouble(e):
            raise
        return None

def _photo_keys(con):

    import hashlib
    return {r[0]: hashlib.sha256((r[1] or "").encode()).digest() for r in
            _quiet(lambda: con.execute("SELECT id, fkey FROM photo_files WHERE state='done'").fetchall()) or []}

def _rekeyed(then, now):

    return sum(1 for id_, k in then.items() if id_ in now and now[id_] != k)

def _setting(con, k):
    r = con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
    return r[0] if r else None

def _no_master_waiting(connect):

    import auth
    c_ = connect()
    try:
        p_ = auth.master_pending(c_)
    finally:
        c_.close()
    if p_:
        raise Refused(f"A new master key is waiting to take effect on {p_['when']}. Restore after it takes effect, or "
                      "cancel it first in Settings, Security. Nothing was changed.")

def _wrong_key(e):

    return bool(getattr(e, "wrong_key", False)) or "no matching keys" in str(e).lower()

class NotChecked(str):
    pass

def disk_trouble(e):

    import errno
    seen, x, why = set(), e, ""
    while x is not None and id(x) not in seen:
        seen.add(id(x))
        if isinstance(x, OSError) and not isinstance(x, (BrokenPipeError, FileNotFoundError, FileExistsError)) or str(x) in (
                "disk I/O error", "unable to open database file", "database or disk is full"):
            why = "disk"
            if getattr(x, "errno", None) in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)) or "is full" in str(x) or "No space left" in str(x):
                return "full"
        x = x.__cause__ or x.__context__
    return "full" if DISK_FULL[0] is not None and DISK_FULL[0](e) else why

def disk_words(e, so="the backup could not be checked. Nothing was changed."):

    why = disk_trouble(e)
    if why == "full":
        return NotChecked(DISK_FULL[1](e, so=so) if DISK_FULL[1] else f"The disk is full, so {so} Free some space there, then try again.")
    if why:
        return NotChecked("The backup could not be read, because the disk or the backup location didn't answer. Nothing was changed. "
                          "Check that it is connected, then try again.")
    return ""

def _damaged_words():
    return ("That file is damaged or isn't a Lumen Aureum backup, so it can't be opened. Choose another backup file. "
            "Nothing was changed.")

def _key_words():
    return ("That master key doesn't open this backup. A backup made before a master key change needs the key the "
            "studio had then.")

def _studio_key_of(cur):

    import plugin_license
    import studiokey
    if not _has(cur, "settings") or not _setting(cur, studiokey.CURRENT):
        return None
    n_ = len(plugin_license.SETTING)
    return ([(studiokey.CURRENT, _setting(cur, studiokey.CURRENT))]
            + [tuple(r) for r in cur.execute("SELECT key, value FROM settings WHERE substr(key, 1, ?)=?", (n_, plugin_license.SETTING))],
            [tuple(r) for r in cur.execute("SELECT plugin, key, at FROM plugin_uses")] if _has(cur, "plugin_uses") else [])

def _carry_studio_key(con, had):

    import plugin_license
    import studiokey
    if not had or not _has(con, "settings") or _setting(con, studiokey.CURRENT):
        return False
    counts = _has(con, "plugin_uses")
    for k, v in had[0]:
        if k != studiokey.CURRENT and not counts:
            try:
                v = json.dumps([r for r in json.loads(v) if r.get("kind") != "trial"], sort_keys=True)
            except (ValueError, TypeError, AttributeError):
                continue
        con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO NOTHING", (k, v))
    if counts:
        con.executemany("INSERT INTO plugin_uses (plugin, key, at) VALUES (?,?,?) ON CONFLICT(plugin, key) DO NOTHING", had[1])
    return True

def carry_numbers(cur, con):

    top = {}
    if _has(cur, "id_marks"):
        top = {r[0]: int(r[1]) for r in cur.execute("SELECT name, n FROM id_marks")}
    for (number,) in cur.execute("SELECT number FROM doc_numbers").fetchall() if _has(cur, "doc_numbers") else ():
        run, _, n = (number or "").rpartition("-")
        if run and n.isdigit():
            top[run + "-"] = max(int(n), top.get(run + "-", 0))
    con.execute("CREATE TABLE IF NOT EXISTS id_marks (name TEXT PRIMARY KEY, n INTEGER NOT NULL)")
    for name, n in top.items():
        con.execute("INSERT INTO id_marks (name, n) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET n=MAX(n, excluded.n)", (name, n))

BEFORE_ASIDE = []

WINDOW = {"galleries": ("close_on", "restored_at", "restore_days", "restore_once", "adopt_until", "uploaded_at"), "sessions": ("extension_used",)}

def windows(con, online_):

    out = {}
    for t_, cols in WINDOW.items():
        have = [c for c in cols if c in {r[1] for r in con.execute(f"PRAGMA table_info({t_})")}]
        for gid, (sid, _fp, _was) in online_.items() if have else ():
            r = con.execute(f"SELECT {', '.join(have)} FROM {t_} WHERE {'id' if t_ == 'sessions' else 'session_id'}=?", (sid,)).fetchone()
            if r:
                out.setdefault(gid, {})[t_] = dict(zip(have, tuple(r)))
    return out

def _reconcile(p_, connect):

    con = D.connect(Path(p_["stage"]) / "crm.db", key=p_["key"])
    try:
        today = date.today().isoformat()
        import clockcheck
        clock = {}
        if not p_["fresh"]:
            cur = connect()
            try:
                now_online = online(cur)
                now_window = windows(cur, now_online)
                left = cur.execute("SELECT gallery_id, host_fp, added FROM gallery_leftovers").fetchall() \
                    if _has(cur, "gallery_leftovers") else []
                vobj = cur.execute("SELECT kind, name, backend, size, sha256, created, deleted FROM vault_objects "
                                   "WHERE kind IN (%s)" % ",".join("?" * len(BACKUP_KINDS)), BACKUP_KINDS).fetchall() \
                    if _has(cur, "vault_objects") else []

                had_key = _studio_key_of(cur) if p_.get("own") else None
                clock = clockcheck.state(cur)
                carry_numbers(cur, con)
                import photostore
                photostore.note_ours(con, photo_ids(cur) | photostore.noted_ours(cur) | kept_photo_ids(cur))
            finally:
                cur.close()
            _carry_studio_key(con, had_key)
            then_online = online(con)
            con.execute("""CREATE TABLE IF NOT EXISTS gallery_leftovers (
                gallery_id TEXT NOT NULL, host_fp TEXT NOT NULL, added TEXT, PRIMARY KEY (gallery_id, host_fp))""")
            for gid, (sid, fp, was) in now_online.items():
                if gid not in then_online and fp:
                    con.execute("INSERT OR IGNORE INTO gallery_leftovers (gallery_id, host_fp, added) VALUES (?,?,?)",
                                (gid, fp, today))
                    if was and was != gid:
                        con.execute("INSERT OR IGNORE INTO gallery_leftovers (gallery_id, host_fp, added) VALUES (?,?,?)",
                                    (was, fp, today))

            pending = {(r[0], r[1]) for r in left}

            def waiting(gid, fp):
                return any(g_ == gid and (not fp or f_ == fp) for g_, f_ in pending)
            for r in left:
                if r[0] in then_online and then_online[r[0]][1] in ("", r[1]):
                    continue
                con.execute("INSERT OR IGNORE INTO gallery_leftovers (gallery_id, host_fp, added) VALUES (?,?,?)", tuple(r))
            for gid, (sid, fp, was) in then_online.items():
                if gid not in now_online and not waiting(gid, fp):
                    try:
                        con.execute("UPDATE galleries SET removed_at=?, upload_state='removed', close_on=NULL "
                                    "WHERE session_id=?", (today, sid))
                    except Exception:
                        con.execute("UPDATE galleries SET removed_at=?, upload_state='removed' WHERE session_id=?",
                                    (today, sid))

            for gid, was in windows(con, {g_: v for g_, v in then_online.items() if g_ in now_online}).items():
                for t_, cols in was.items():
                    for c_ in cols:
                        if c_ in now_window.get(gid, {}).get(t_, {}):
                            con.execute(f"UPDATE {t_} SET {c_}=? WHERE {'id' if t_ == 'sessions' else 'session_id'}=?",
                                        (now_window[gid][t_][c_], then_online[gid][0]))
            if _has(con, "vault_objects"):
                known = {(r[0], r[1]) for r in con.execute("SELECT name, backend FROM vault_objects")}
                for r in vobj:
                    if (r[1], r[2]) not in known:
                        con.execute("INSERT INTO vault_objects (session_id, kind, name, backend, size, sha256, created, "
                                    "deleted) VALUES (NULL,?,?,?,?,?,?,?)", tuple(r))
        if _has(con, "settings"):

            con.execute("DELETE FROM settings WHERE key='master_pending'")
            clockcheck.restored(con, clock, date.today())

            con.execute("DELETE FROM settings WHERE key='deletions_released'")
            con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('deletions_from', 'wait')")
            if p_.get("rotate") or p_.get("other_key"):
                con.execute("INSERT INTO settings (key, value) VALUES ('rotate_due', ?) ON CONFLICT(key) DO NOTHING",
                            (today,))
            if p_.get("other_key"):
                con.execute("INSERT INTO settings (key, value) VALUES ('rotate_why', 'restore') "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
        if _has(con, "audit"):
            con.execute("INSERT INTO audit (at, action, who) VALUES (?,?,?)",
                        (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                         f"Restored {p_['label']}" + (f"; the data before it is in set-aside/{p_['stamp']} in the data folder"
                                                       if p_.get("stamp") else "")
                         + ("; the face photos came back with it" if p_.get("faces") == "restored" else "")
                         + ("; the new master key that was waiting in the backup was not carried over"
                            if p_.get("waiting") else ""), "Owner"))
        con.commit()
    finally:
        con.close()

def _readme(dest, label):
    (dest / "README.txt").write_text(
        f"Lumen Aureum set this data aside on {formats.moment(datetime.now())}, when it restored {label}.\n\n"
        "It is the whole studio as it was just before: crm.db (the data, encrypted), keyring.json (its key: your\n"
        "password then, or your master key, opens it), storage.json and the face photos. Nothing was deleted.\n\n"
        f"Lumen Aureum removes this folder {KEEP_DAYS} days after it was set aside, and you'll get a reminder a few days before.\n"
        "To keep it longer, copy it somewhere else first.\n\n"
        "To go back to it: Settings, Backups, Restore from a backup, then choose this copy under 'Data set aside at an earlier restore'.\n"
        "Or by hand: stop the app, move these files back into the data folder, start it, sign in.\n")

def _last_line(dest, key, words):

    try:
        c_ = D.connect(dest / "crm.db", key=key)
        try:
            if _has(c_, "audit"):
                c_.execute("INSERT INTO audit (at, action, who) VALUES (?,?,?)",
                           (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), words, "Owner"))
                c_.commit()
            c_.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            c_.close()
    except Exception:
        import logging
        logging.getLogger(__name__).warning("the set-aside data's last History line was not written", exc_info=True)

def apply(tok, connect, restart, fresh_done=None):

    from vault import backup as BK
    import jobs
    import locks
    p_ = take(tok)
    if not p_:
        raise Refused("That check has expired. Check the backup again.")
    if not p_["fresh"]:
        _no_master_waiting(connect)
    busy = [j_["label"] for j_ in list(jobs.JOBS.values()) if j_.get("state") == "running"]
    if busy:
        raise Refused(f"Wait until this finishes: {busy[0]}. Then restore.")
    if not all((Path(p_["stage"]) / f_).is_file() for f_ in ("crm.db", "keyring.json")):
        raise Refused("That check has expired. Check the backup again.")
    data = data_dir()
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    dest = aside_root() / stamp if not p_["fresh"] else None
    p_["stamp"] = stamp if dest else ""
    if not BK._ONE_AT_A_TIME.acquire(timeout=30):
        raise Refused("A backup is running. Restore again in a minute.")
    try:
        if not locks.WRITES.acquire(timeout=60):
            raise Refused("The app is busy saving. Restore again in a minute.")
        try:
            for fn in BEFORE_ASIDE if not p_["fresh"] else ():
                fn()
            _reconcile(p_, connect)
            here = None
            if not p_["fresh"]:
                here = datakey.dk()
                try:
                    c_ = connect()
                    try:
                        c_.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    finally:
                        c_.close()
                except Exception:
                    pass

            stage = Path(p_["stage"])
            if dest:
                beside = stage / restoreswap.BESIDE
                shutil.rmtree(beside, ignore_errors=True)
                beside.mkdir(mode=0o700)
                for f_ in COPIED:
                    if (data / f_).exists():
                        shutil.copy2(data / f_, beside / f_)
                if (data / "faces").is_dir() and not (stage / "faces").is_dir():
                    shutil.copytree(data / "faces", beside / "faces")
                _readme(beside, p_["label"])
                if not (stage / "storage.json").exists() and (data / "storage.json").exists():
                    shutil.copy2(data / "storage.json", stage / "storage.json")
            datakey.lock()
            try:
                restoreswap.swap(stamp, keep=bool(dest))
            except FileNotFoundError:
                raise Refused("That check has expired. Check the backup again.") from None
            if dest:
                _last_line(dest, here, f"Restored {p_['label']}; this data was set aside in set-aside/{stamp}")
        finally:
            locks.WRITES.release()
    finally:
        BK._ONE_AT_A_TIME.release()
    for fn in AFTER_APPLY:
        try:
            fn(p_["key"], dest)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("after the restore")
    forget()
    if p_["fresh"] and fresh_done:
        fresh_done()
    restart()
    return str(dest) if dest else None

def password_ok(pw):

    import auth
    try:
        k_ = auth.unwrap_password_limited(pw or "", wait=auth.OWNER_WAIT)
    except auth.Busy:
        raise Refused("Busy checking other sign-ins. Try again in a moment. Nothing was changed.") from None
    except ValueError:
        return False
    try:
        return bool(k_) and hmac.compare_digest(k_, datakey.dk())
    except datakey.Locked:
        return False

RESTORE_TEXT = ("This studio was just restored from a backup. If it wasn't you, the data that was there is set aside "
                "in the data folder for 30 days.")

def tell_owner(connect):

    import inboxnotice
    import locknotice
    try:
        con = connect()
        try:
            got = {k: (r[0] if (r := con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()) else "")
                   for k in ("ntfy_server", "ntfy_topic", "ntfy_token")}
        finally:
            con.close()
        to = []
        if got["ntfy_server"] and got["ntfy_topic"]:
            to.append(dict(server=got["ntfy_server"], topic=got["ntfy_topic"], token=got["ntfy_token"]))
        also = inboxnotice.newmaster_also(connect)
        if also and all((also["server"], also["topic"]) != (t["server"], t["topic"]) for t in to):
            to.append(also)
        for cfg in to:
            locknotice.send(cfg, RESTORE_TEXT, title=inboxnotice.NEWMASTER_TITLE)
    except Exception:
        import logging
        logging.getLogger(__name__).warning("the restore notice could not be sent", exc_info=True)

def same_password(tok, pw):

    p_ = take(tok)
    if not p_ or not pw:
        return False
    try:
        return datakey.unwrap_password(pw, Path(p_["stage"]) / "keyring.json") is not None
    except (ValueError, OSError):
        return False

def register(app, connect, audit, *, schema_now, soft_restart, end_sessions):

    from flask import abort, redirect, render_template, request, session, url_for
    import auth
    import netsec

    def restart():

        end_sessions()
        datakey.mark_floor()
        soft_restart()
        import sys
        if "gunicorn" in sys.modules and not os.environ.get("CRM_TESTING"):
            import signal

            def later():
                time.sleep(1.5)
                os.kill(os.getpid(), signal.SIGTERM)
            threading.Thread(target=later, name="restore-restart", daemon=True).start()

    def page(**kw):
        fresh = kw.get("fresh")
        kw.setdefault("layout", "auth_base.html" if fresh else "base.html")
        kw.setdefault("err", None)
        kw.setdefault("need_code", False)
        kw.setdefault("unchecked_words", _unchecked())
        r = app.make_response(render_template("restore.html", **kw))
        r.headers["Cache-Control"] = "no-store"
        r.headers["Referrer-Policy"] = "same-origin"
        return r

    def choose(fresh, err=None, status=200):
        from vault import web as W
        if fresh:
            folder = (request.values.get("folder") or "").strip()[:300]
            folders = folder_choices()
            folder = folder or (folders[0] if folders else "")

            listed = bool(folder) and (folder in folders or session.get("restore_folder") == folder)
            items = folder_backups(folder) if listed else []
            r = page(fresh=True, step="choose", folder=folder, folders=folders, items=items, asides=[], err=err,
                     need_code=bool(folder) and not listed)
        else:
            folder = (request.values.get("folder") or "").strip()[:300]
            items = W.backups(connect, reset=True)
            more = []
            if folder:
                con = connect()
                try:
                    made = {r_[0] for r_ in con.execute("SELECT name FROM vault_objects WHERE kind != 'found'")}
                finally:
                    con.close()
                more = [dict(b_, src="folder:" + b_["name"]) for b_ in folder_backups(folder) if b_["name"] not in made]
            r = page(fresh=False, step="choose", items=more + items, asides=set_aside_copies(), err=err,
                     folder=folder if more else "", folders=[])
        r.status_code = status
        return r

    def claim_ok():
        return hmac.compare_digest(re.sub(r"[^0-9A-Z]", "", request.form.get("claim", "").upper()),
                                   re.sub(r"[^0-9A-Z]", "", netsec.claim_code()))

    def do_list():

        th = app.config.get("auth_throttle")
        ip_ = request.remote_addr or ""
        if th is not None and th.ip_blocked(ip_):
            return choose(True, f"Too many wrong tries from here. Try again {th.wait_text(ip_)}.", 429)
        if not claim_ok():
            if th is not None:
                th.fail(ip_, "claim code")
            return choose(True, "Wrong setup code. A restart makes a new one.", 400)
        session["restore_folder"] = (request.form.get("folder") or "").strip()[:300]
        return choose(True)

    def do_check(fresh):
        th = app.config.get("auth_throttle") if fresh else app.config.get("key_throttle")
        ip_ = request.remote_addr or ""
        if th is not None and th.ip_blocked(ip_):
            return choose(fresh, f"Too many wrong tries from here. Try again {th.wait_text(ip_)}.", 429)
        if fresh and not claim_ok():
            if th is not None:
                th.fail(ip_, "claim code")
            return choose(fresh, "Wrong setup code. A restart makes a new one.", 400)
        secret = (request.form.get("secret") or "").strip()
        if not secret.startswith(("AGE-SECRET-KEY-PQ-1", "AGE-SECRET-KEY-1")) or len(secret) > 200:
            return choose(fresh, "Paste the whole master key (it starts AGE-SECRET-KEY-PQ-1, or AGE-SECRET-KEY-1 for "
                                 "a backup from before the upgrade).", 400)
        src = request.form.get("source") or ""
        stamp = ""
        if src.startswith("aside:") and not fresh:
            src, stamp = "aside", src[6:]
        up = request.files.get("file")
        if up is not None and up.filename:
            src = "upload"
        try:
            tok = check(src, secret, connect=connect, schema_now=schema_now, fresh=fresh,
                        folder=(request.form.get("folder") or "").strip(), upload=up,
                        stamp=stamp, faces_upload=request.files.get("faces"))
        except Refused as e:
            if th is not None and str(e) == _key_words():
                th.fail(ip_, "master key (restore)")
            return choose(fresh, str(e), 400)
        session["restore_tok"] = tok
        if not fresh:

            import auth as auth_
            if th is not None and auth_.master_key_opens(secret):
                th.ok(ip_)
            audit("Checked a backup to restore")
        return redirect(url_for("setup_restore" if fresh else "vault_restore", step="review"))

    def review(fresh, err=None, status=200):
        p_ = take(session.get("restore_tok"))
        if not p_ or p_["fresh"] != fresh:
            return choose(fresh, "That check has expired. Check the backup again." if session.pop("restore_tok", None) else None)
        import photostore
        r = page(fresh=fresh, step="review", p=p_, err=err, data_dir=str(data_dir()), photos_root=str(photostore.PHOTOS_ROOT))
        r.status_code = status
        return r

    def do_apply(fresh):
        tok = session.get("restore_tok")
        p_ = take(tok)
        if not p_ or p_["fresh"] != fresh:
            return choose(fresh, "That check has expired. Check the backup again.", 400)
        sent = request.form.get("check")
        if sent is not None and not hmac.compare_digest(sent, p_["id"]):
            return choose(fresh, "Another backup was checked after this one, so nothing was restored. Check the backup "
                                 "again.", 409)
        pw = request.form.get("password", "")
        same = False
        if not fresh:
            th = app.config.get("auth_throttle")
            ip_ = request.remote_addr or ""
            if th is not None and th.ip_blocked(ip_):
                return review(fresh, f"Too many wrong tries from here. Try again {th.wait_text(ip_)}.", 429)
            try:
                right = password_ok(pw)
            except Refused as e:
                return review(fresh, str(e), 503)
            if not right:
                if th is not None:
                    th.fail(ip_, "password (restore)")
                return review(fresh, "That isn't your password. Nothing was changed.", 400)

            second = app.config.get("second_factor_ok")
            waits_ = (app.config.get("second_factor_wait") or (lambda: ""))()
            if waits_:
                return review(fresh, waits_ + " Nothing was changed.", 429)
            if not second or not second(session.get("uid"), (request.form.get("code") or "").strip()):
                if th is not None:
                    th.fail(ip_, "two-factor code (restore)")
                used_ = app.config.get("second_factor_just_used")
                return review(fresh, "That code was just used. Wait for the next one on your phone. Nothing was changed."
                              if used_ and used_(session.get("uid"), (request.form.get("code") or "").strip())
                              else "That two-factor code didn't work. Nothing was changed.", 400)
            same = same_password(tok, pw)
            tell_owner(connect)
        from flask import g
        if "db" in g:
            g.db.commit()
            g.pop("db").close()
        try:
            where = apply(tok, connect, restart, fresh_done=netsec.forget_claim_code if fresh else None)
        except Refused as e:
            return review(fresh, str(e), 409)
        session.clear()
        return page(fresh=fresh, step="done", where=where, same=same, label=p_["label"], went_back=p_.get("went_back", ""),
                    layout="auth_base.html")

    @app.route("/setup/restore", methods=["GET", "POST"], endpoint="setup_restore")
    def setup_restore():
        if datakey.exists():
            abort(404)
        if request.method == "POST":
            if request.form.get("go") == "restore":
                return do_apply(True)
            if request.form.get("go") == "check":
                return do_check(True)
            if request.form.get("go") == "list":
                return do_list()
        if request.args.get("step") == "review":
            return review(True)
        return choose(True)

    @app.route("/vault/restore", methods=["GET", "POST"], endpoint="vault_restore")
    def vault_restore():
        if request.method == "POST":
            if request.form.get("go") == "restore":
                return do_apply(False)
            if request.form.get("go") == "check":
                return do_check(False)
        if request.args.get("step") == "review":
            return review(False)
        return choose(False)

    auth.OPEN.add("setup_restore")
    app.config.setdefault("quiet_endpoints", set()).add("vault_restore")

def _unchecked():
    from vault import cli
    return cli.UNCHECKED.format(what="backup")

