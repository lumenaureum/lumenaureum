from markupsafe import Markup
import json
import os
import secrets
import threading
import time
from pathlib import Path

from flask import abort, redirect, render_template, request, url_for

import errtext

from . import backends as B, keys as K, seal as S

_DB = Path(os.environ.get("CRM_DB", Path(__file__).resolve().parent.parent / "data" / "crm.db"))

def default_cfg_path(db=None, program=None):

    here = Path(db or _DB).parent / "storage.json"
    old = Path(program or Path(__file__).resolve().parent.parent) / "data" / "storage.json"
    return old if old != here and not here.exists() and old.exists() else here

CFG_PATH = Path(os.environ["CRM_STORAGE_CFG"]) if os.environ.get("CRM_STORAGE_CFG") else default_cfg_path()
DEFAULT_CFG = {"primary": {"type": "local", "path": str(_DB.parent / "vault")}}
PATHS = {}
PENDING = {}
TTL = 600

def config():

    import datakey
    try:
        raw = CFG_PATH.read_bytes()
    except OSError:
        return dict(DEFAULT_CFG)
    if raw.startswith(datakey.FILE_MAGIC):
        return json.loads(datakey.open_bytes(raw, "storage", label="storage"))
    try:
        return json.loads(raw)
    except ValueError:
        return dict(DEFAULT_CFG)

def write_config(cfg):
    import datakey
    datakey.write_sealed(CFG_PATH, json.dumps(cfg, indent=2).encode(), "storage", label="storage")

def store_backends():

    return [B.from_config(config()["primary"])]

def describe(cfg):
    if not cfg:
        return "-"
    t = cfg.get("type")
    return {"local": f"folder {cfg.get('path')}", "sftp": f"SFTP {cfg.get('user')}@{cfg.get('host')}:{cfg.get('root')}",
            "s3": f"S3 bucket {cfg.get('bucket')}{' at ' + cfg['endpoint'] if cfg.get('endpoint') else ''}"
                  + (" (plain http, accepted only on your own network)"
                     if str(cfg.get("endpoint") or "").lower().startswith("http://") else "")}.get(t, t)

def short(cfg):

    return {"local": "Folder", "sftp": "SFTP", "s3": "S3"}.get((cfg or {}).get("type"), "") if cfg else ""

def _setting(con, key, default=""):
    r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r and r[0] else default

def _record_run(connect, now):
    con = connect()
    try:
        con.execute("INSERT INTO settings (key, value) VALUES ('backup_last_run', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (now.isoformat(timespec="seconds"),))
        con.execute("DELETE FROM settings WHERE key IN ('backup_last_error', 'backup_damaged')")
        con.commit()
    finally:
        con.close()

def _record_error(connect, words, damaged=""):

    try:
        con = connect()
        try:
            for k_, v_ in (("backup_last_error", words), ("backup_damaged", damaged)):
                con.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k_, v_))
            con.commit()
        finally:
            con.close()
    except Exception:
        pass

def run_if_due(connect, db_path, faces_dir, now=None):

    from datetime import datetime
    from . import backup as BK
    con = connect()
    try:
        at = _setting(con, "backup_time", "02:40")
        last = _setting(con, "backup_last_run")
        has_key = bool(K.master_pub(con))
        damaged = _setting(con, "backup_damaged")

        set_up = _setting(con, "setup_complete") == "1"
    finally:
        con.close()
    now = now or datetime.now()
    if not has_key or not set_up or now.strftime("%H:%M") < at or now.date().isoformat() in (last[:10], damaged):
        return False
    try:
        BK.sealed_backup(str(db_path), str(faces_dir) if faces_dir.exists() else None)
    except BK.Damaged as e:
        _record_error(connect, errtext.plain(e), damaged=now.date().isoformat())
        raise
    except Exception as e:
        _record_error(connect, errtext.plain(e))
        raise
    _record_run(connect, now)
    return True

def next_backup(at, last, now=None):

    from datetime import datetime, timedelta
    now = now or datetime.now()
    if (last or "")[:10] == now.date().isoformat():
        return f"{now.date() + timedelta(days=1)}T{at}"
    return f"{now.date()}T{at}" if now.strftime("%H:%M") < at else ""

def start_scheduler(app, connect, db_path, faces_dir):

    import threading
    from datetime import datetime
    from . import backup as BK
    PATHS.update(db=Path(db_path), faces=Path(faces_dir))

    def loop():
        import jobs
        time.sleep(90)
        while True:
            jobs.beat("backup", 60, longest=7 * 24 * 3600)
            try:
                run_if_due(connect, db_path, faces_dir)
            except Exception:
                app.logger.exception("scheduled backup failed")
            time.sleep(60)
    threading.Thread(target=loop, name="vault-backup", daemon=True).start()

def backups(connect, limit=30, reset=False):

    con = connect()
    try:
        old_faces = set(reset_faces_before_161(con).values()) if reset else set()
        kinds = ("db", "manual", "upgrade", "reset" if reset else "upgrade")
        rows = [r for r in con.execute("""SELECT name, MIN(created) created, MAX(size) size, GROUP_CONCAT(DISTINCT backend) at,
                                          MAX(kind) FROM vault_objects WHERE kind IN (?,?,?,?)
                                          AND deleted IS NULL GROUP BY name ORDER BY MAX(id) DESC LIMIT ?""",
                                       (*kinds, limit))
                if r[0] not in old_faces]
        second = {r[0] for r in con.execute("SELECT name FROM vault_secondary")} if con.execute(
            "SELECT 1 FROM sqlite_master WHERE name='vault_secondary'").fetchone() else set()
        was = {}
        try:
            r_ = con.execute("SELECT value FROM settings WHERE key='upgrade_from'").fetchone()
            was = json.loads(r_[0]) if r_ and r_[0] else {}
        except Exception:
            was = {}
    finally:
        con.close()
    return [dict(name=r[0], created=r[1], size=r[2] or 0, at=r[3] or "", second=r[0] in second, kind=r[4] or "db",
                 what=KIND_WORDS.get(r[4] or "db", ""), was=(was.get(r[0], "") if isinstance(was, dict) else ""))
            for r in rows]

def reset_faces_before_161(con):

    from datetime import datetime
    try:
        rows = con.execute("""SELECT name, MIN(id), MIN(created) FROM vault_objects WHERE kind='reset' AND deleted IS NULL
                              GROUP BY name ORDER BY MIN(id)""").fetchall()
        newer = [r[0] for r in con.execute("SELECT MIN(id) FROM vault_objects WHERE kind='reset-faces' GROUP BY name")]
    except Exception:
        return {}
    out, prev = {}, None
    for name, id_, created in rows:
        if prev and not any(i < id_ for i in newer):
            try:
                near = 0 <= (datetime.fromisoformat(created[:19]) - datetime.fromisoformat(prev[2][:19])).total_seconds() <= 120
            except (TypeError, ValueError):
                near = False
            if near:
                out[prev[0]] = name
                prev = None
                continue
        prev = (name, id_, created)
    return out

KIND_WORDS = {"db": "Daily", "manual": "Back up now", "upgrade": "Before the update", "reset": "Before a reset"}
OBJ_WORDS = {"db": "Daily backups kept", "faces": "Daily backups, faces", "manual": "Back up now", "manual-faces": "Back up now, faces",
             "upgrade": "Before an update", "upgrade-faces": "Before an update, faces", "reset": "Before a reset",
             "reset-faces": "Before a reset, faces",
             "found": "Found in the backup folder", "session": "Sessions in the vault",
             "session-lost": "Sessions locked to a lost master key", "session-key": "Keys to the sessions in the vault",
             "photo-key": "Keys to your photos", "session-key-lost": "Session keys locked to a lost master key",
             "photo-key-lost": "Photo keys locked to a lost master key"}

def _when_words(created):

    import formats
    return formats.moment(created)

def check_backup(connect, master_secret):

    import shutil
    import tempfile
    from . import backup as BK, sync as SY
    found = backups(connect, 1)
    if not found:
        return [("", False, "No backup yet.")]
    name = found[0]["name"]
    places = [("Backups", store_backends()[0])]
    second = SY.second_backend()
    if second is not None and found[0]["second"]:
        places.append(("Second location", second))
    out = []
    for where, bk in places:
        tmp = tempfile.mkdtemp(prefix="crm-check-")
        try:
            c_ = connect()
            try:
                exp = BK.recorded_sha(c_, name, getattr(bk, "kind", None)) or BK.recorded_sha(c_, name)
            finally:
                c_.close()
            d = BK.restore(name, master_secret, os.path.join(tmp, "r"), backend=bk, expected_sha=exp, plain_settings=False)
            import datakey
            import db as D
            key = datakey.unwrap_master(master_secret, ring_path=os.path.join(d, "keyring.json"))
            con = D.connect(os.path.join(d, "crm.db"), key=key)
            try:
                n = con.execute("SELECT COUNT(*) FROM households").fetchone()[0]
            finally:
                con.close()
            out.append((where, True, f"Opened the backup from {_when_words(found[0]['created'])}: {n} client"
                                     f"{'' if n == 1 else 's'}, all intact."))
        except Exception as e:
            from . import seal as S_
            import restore as R_
            words = R_.disk_words(e) if not R_._wrong_key(e) else ""
            words = words or (str(e)[:1].upper() + str(e)[1:] + "." if isinstance(e, S_.Mismatch) else
                     "That isn't the master key for this install." if isinstance(e, ValueError) or "decrypt" in str(e).lower()
                     or "key" in type(e).__name__.lower() else f"Couldn't open it: {errtext.plain(e, 120)}.")
            out.append((where, False, words))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return out

def replace_lost(connect, pub):

    import datakey
    con = connect()
    try:
        n = K.replace_lost_master(con, pub)
    finally:
        con.close()
    datakey.replace_master(pub)
    return n

def replace_with_old(connect, old, pub):

    import datakey
    con = connect()
    try:
        K.init(con)
        n = K.replace_master(con, old, pub)
    finally:
        con.close()
    datakey.replace_master(pub)
    return n

def after_new_master(app, connect, old=None):

    import jobs

    def work(job):
        with _NEW_MASTER_TURN:
            return _work(job)

    def _work(job):
        import photostore
        from datetime import datetime
        from . import backup as BK, seal as S, sync as SY
        said = []
        con = connect()
        try:
            new_pub = K.master_pub(con)
            has_photos = con.execute("SELECT 1 FROM sqlite_master WHERE name='photo_files'").fetchone()
            failed = []
            for _ in range(5):
                failed = []
                n = photostore.reseal_keys(con, new_pub, failed) if has_photos else 0
                now_pub = K.master_pub(con)
                if now_pub == new_pub:
                    break
                new_pub = now_pub
            said.append(f"{n} photo key{'s' if n != 1 else ''} sealed to the new master key")
            if failed:
                app.logger.warning("photo keys not sealed to the new master key: %s", failed)
                said.append(f"{len(failed)} could not be ({', '.join(failed[:3])}{' and more' if len(failed) > 3 else ''}"
                            "; each is sealed to the new key when its session is sealed)")
            if has_photos and PATHS:
                try:
                    target = SY.second_backend() or store_backends()[0]
                    up, left = photostore.upload_mirror_keys(con, target)
                    if up or left:
                        said.append(f"{up} copied to the backup location" +
                                    (f" ({left} to copy again with the next photo copy)" if left else ""))
                except Exception:
                    app.logger.warning("photo keys to the backup location", exc_info=True)
                    said.append("the copies on the backup location wait for the next photo copy")
            if old and con.execute("SELECT 1 FROM vault_objects WHERE kind IN ('photo-key', 'session-key') LIMIT 1").fetchone():
                try:
                    moved, left = S.rewrap_key_files(con, old, new_pub, store_backends())
                except Exception:
                    app.logger.warning("vault key files to the new master key", exc_info=True)
                    moved, left = 0, con.execute("""SELECT COUNT(*) FROM vault_objects WHERE deleted IS NULL
                                                    AND kind IN ('photo-key', 'session-key')""").fetchone()[0]
                if moved or left:
                    said.append(f"{moved} key file{'s' if moved != 1 else ''} in the vault moved to the new key" +
                                (f", {left} not (the old key still opens {'it' if left == 1 else 'them'})" if left else ""))
        finally:
            con.close()
        if not PATHS:
            return "; ".join(said) + "."
        try:
            BK.sealed_backup(str(PATHS["db"]), str(PATHS["faces"]) if PATHS["faces"].exists() else None, kind="manual")
        except Exception as e:
            _record_error(connect, errtext.plain(e))
            raise RuntimeError("; ".join(said) + f". The backup with the new master key failed: {errtext.plain(e, 200)}."
                               + ("" if isinstance(e, BK.Damaged) else " Check the backup location.")) from e
        _record_run(connect, datetime.now())
        return "; ".join(said) + "; backed up with the new master key."
    key = "new-master"
    if jobs.running(key):
        key = f"new-master:{time.time_ns()}"
    jobs.start(app, key, "Sealing to the new master key", work)

_NEW_MASTER_TURN = threading.Lock()

def new_master_running():

    import jobs
    import pqupgrade
    if pqupgrade.under_way() or jobs.running(pqupgrade.JOB):
        return True
    return any(jobs.running(k) for k in list(jobs.JOBS) if k == "new-master" or k.startswith("new-master:"))

def not_ours(con):

    import photostore
    from . import backup as BK
    b_ = BK.not_ours(con)
    try:
        said = json.loads(_setting(con, photostore.NOT_OURS) or "{}")
    except ValueError:
        said = {}
    if any(fn() for fn in photostore.SET_ASIDE_HERE):
        said = {}
    p_ = [said.get(k_) or [0, 0] for k_ in ("here", "copies")]
    out = dict(backups=(len(b_), sum(s_ for _n, s_ in b_)), photos=(sum(v_[0] for v_ in p_), sum(v_[1] for v_ in p_)))
    out["key"] = f"{out['backups'][0]}-{out['photos'][0]}"
    return out if out["backups"][0] or out["photos"][0] else None

def register(app, connect, audit):
    @app.get("/vault", endpoint="vault_view")
    def vault_view():
        con = connect()
        try:
            K.init(con)
            mp = K.master_pub(con)

            objs = con.execute("""SELECT kind, COUNT(*) n, COALESCE(SUM(size),0) b FROM
                                  (SELECT kind, name, MAX(size) size FROM vault_objects WHERE deleted IS NULL GROUP BY kind, name)
                                  GROUP BY kind""").fetchall()
            last_db = con.execute("SELECT MAX(created) FROM vault_objects WHERE kind IN ('db', 'manual', 'upgrade') AND deleted IS NULL").fetchone()[0]
            others = not_ours(con)
            if others:
                n_, b_ = others["backups"]
                objs = [dict(kind=o_["kind"], n=o_["n"] - (n_ if o_["kind"] == "found" else 0), b=o_["b"] - (b_ if o_["kind"] == "found" else 0))
                        for o_ in objs]
                objs = [o_ for o_ in objs if o_["n"] > 0]
        finally:
            con.close()
        c = config()
        con = connect()
        try:
            btime, blast = _setting(con, "backup_time", "02:40"), _setting(con, "backup_last_run")
            set_up = _setting(con, "setup_complete") == "1"
        finally:
            con.close()
        from flask import session as _s
        import datakey as _dk
        ring_mp = _dk.master_pub()
        con = connect()
        try:
            second_err = _setting(con, "backup_second_error")
        finally:
            con.close()
        return render_template("vault.html", master=mp, master_mismatch=bool(mp and ring_mp and mp != ring_mp),
                               second_err=second_err, objs=objs, others=others,
                               others_folder=(c.get("primary") or {}).get("path", "") if (c.get("primary") or {}).get("type") == "local" else "", last_db=last_db, btime=btime,
                               next_at=next_backup(btime, blast) if mp and set_up else "",
                               backups=backups(connect), obj_words=OBJ_WORDS, result=_s.pop("vault_result", None),
                               primary=describe(c.get("primary")), offsite=describe(c.get("secondary")),
                               primary_short=short(c.get("primary")), offsite_short=short(c.get("secondary")),
                               storage_form=Markup(app.config["setup_embed"]("storage", "/vault#where"))
                               if callable(app.config.get("setup_embed")) else "",
                               gallery=describe(c.get("gallery_host")))

    @app.post("/vault/backup-now", endpoint="vault_backup_now")
    def vault_backup_now():
        from datetime import datetime
        from flask import session as _s
        from . import backup as BK
        if not PATHS:
            abort(503)
        import jobs

        def work(job):
            try:
                BK.sealed_backup(str(PATHS["db"]), str(PATHS["faces"]) if PATHS["faces"].exists() else None, kind="manual")
            except Exception as e:
                _record_error(connect, errtext.plain(e))
                raise RuntimeError(f"Backup failed: {errtext.plain(e, 200)}." +
                                   ("" if isinstance(e, BK.Damaged) else " Check the backup location.")) from e
            _record_run(connect, datetime.now())
            audit("Backed up now")
            return "Backed up."
        jobs.start(app, "backup-now", "Backing up now", work)
        return redirect(url_for("vault_view"))

    @app.post("/vault/not-ours/delete", endpoint="vault_not_ours_delete")
    def vault_not_ours_delete():

        from flask import g, session as _s
        from . import backup as BK, sync as SY
        con = connect()
        try:
            now_ = not_ours(con)
        finally:
            con.close()
        if not now_ or request.form.get("seen") != now_["key"]:
            g.refused = True
            _s["notice"] = "What is listed there has changed, so nothing was deleted. Look at it again."
            return redirect(url_for("vault_view") + "#not-ours")
        import jobs

        def work(job):
            import photostore
            con = connect()
            try:
                with BK._ONE_AT_A_TIME:
                    n_ = BK.drop_not_ours(con, store_backends())
                here, there = photostore.drop_not_ours(con, SY.second_backend() or store_backends()[0])
            finally:
                con.close()
            m_ = here + there
            words = f"{n_} backup file{'' if n_ == 1 else 's'} and {m_} photo file{'' if m_ == 1 else 's'} this studio did not make"
            audit("Deleted " + words)
            return "Deleted " + words + "."
        jobs.start(app, "not-ours", "Deleting files this studio did not make", work)
        return redirect(url_for("vault_view"))
    app.config.setdefault("quiet_endpoints", set()).add("vault_not_ours_delete")

    @app.post("/vault/check", endpoint="vault_check")
    def vault_check():

        from flask import session as _s
        import auth as _auth
        secret = (request.form.get("secret") or "").strip()
        th_ = app.config.get("key_throttle")
        ip_ = request.remote_addr or ""
        if th_ is not None and th_.ip_blocked(ip_):
            _s["vault_result"] = [("", False, f"Too many wrong keys from here. Try again {th_.wait_text(ip_)}.")]
        elif not secret.startswith(("AGE-SECRET-KEY-PQ-1", "AGE-SECRET-KEY-1")) or len(secret) > 200:
            _s["vault_result"] = [("", False, "Paste the whole master key (it starts AGE-SECRET-KEY-PQ-1).")]
        elif not _auth.master_key_opens(secret):
            if th_ is not None:
                th_.fail(ip_, "backup check")
            if th_ is not None and th_.ip_blocked(ip_):
                _s["vault_result"] = [("", False, f"Too many wrong keys from here. Try again {th_.wait_text(ip_)}.")]
            else:
                _s["vault_result"] = [("", False, "That isn't the master key this install uses.")]
        else:
            if th_ is not None:
                th_.ok(ip_)
            import restore as R_
            got_ = check_backup(connect, secret)
            _s["vault_result"] = [(w_, ok_, str(t_)) for w_, ok_, t_ in got_]
            audit("Checked the newest backup: it opens" if all(ok_ for _w, ok_, _t in got_) else
                  "Checked the newest backup: it did not open" if any(not ok_ and not isinstance(t_, R_.NotChecked) for _w, ok_, t_ in got_) else
                  "Checked the newest backup: it could not be read")
        return redirect(url_for("vault_view"))

    @app.post("/vault/schedule", endpoint="vault_schedule")
    def vault_schedule():
        import re as _re
        t = request.form.get("backup_time", "")
        if _re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            con = connect()
            try:
                con.execute("INSERT INTO settings (key, value) VALUES ('backup_time', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (t,))
                con.commit()
            finally:
                con.close()
        return redirect(url_for("vault_view"))

    @app.post("/vault/new", endpoint="vault_new")
    def vault_new():
        con = connect()
        try:
            if K.master_pub(con):
                abort(409)
        finally:
            con.close()
        now = time.time()
        PENDING.clear()
        secret, pub = K.generate_master()
        tok = secrets.token_urlsafe(16)
        PENDING[tok] = dict(secret=secret, pub=pub, at=now)
        return redirect(url_for("vault_ceremony", tok=tok))

    @app.get("/vault/new/<tok>", endpoint="vault_ceremony")
    def vault_ceremony(tok):
        p = PENDING.get(tok)
        if not p or time.time() - p["at"] > TTL:
            PENDING.pop(tok, None)
            return redirect(url_for("vault_view"))

        import keyconfirm
        secret = p.pop("secret", None)
        if secret:
            p["want"] = keyconfirm.fingerprint(secret)
        r = app.make_response(render_template("vault_ceremony.html", secret=secret, pub=p["pub"], tok=tok,
                                              err=request.args.get("err"),
                                              qr=keyconfirm.qr_svg(secret) if secret else None))
        r.headers["Cache-Control"] = "no-store"

        r.headers["Referrer-Policy"] = "same-origin"
        return r

    @app.post("/vault/confirm/<tok>", endpoint="vault_confirm")
    def vault_confirm(tok):
        p = PENDING.get(tok)
        import keyconfirm
        if not p or time.time() - p["at"] > TTL or "want" not in p:
            PENDING.pop(tok, None)
            return redirect(url_for("vault_view"))
        if not keyconfirm.matches(p["want"], keyconfirm.form_value(request.form)):
            return redirect(url_for("vault_ceremony", tok=tok, err=1))
        con = connect()
        try:
            K.init(con)
            K.set_master_pub(con, p["pub"])
        finally:
            con.close()
        PENDING.pop(tok, None)
        audit("Created the vault master key (public half stored; private half kept by the owner)")
        return redirect(url_for("vault_view"))

