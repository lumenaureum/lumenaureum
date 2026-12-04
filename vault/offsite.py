import json
from datetime import datetime

KEY = "offsite_excluded"
OFFSITE_KINDS = ("sftp", "s3")

TRADE = ("Keeps this session's photos only on your studio's own server: they are never copied to an off-site backup "
         "location (SFTP or S3). Your backups at home still have them. The trade: a fire, a theft or a failed disk at "
         "home could lose these photos for good.")
DB_NOTE = ("The session's details (and the keys to its photos, which open nothing without the photos) are still in "
           "the database backup, like every session's.")
KEPT_HOME = "Kept only on your studio's server, not in this backup."
HISTORY_ON = "Kept this session out of off-site backups"
HISTORY_OFF = "Let this session's photos go to off-site backups again"

def init(con):
    pass

def _read(con):
    try:
        r = con.execute("SELECT value FROM settings WHERE key=?", (KEY,)).fetchone()
        v = json.loads(r[0]) if r and r[0] else {}
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}

def _write(con, v):
    con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (KEY, json.dumps(v, sort_keys=True)))

def excluded(con):
    out = set()
    for k in _read(con):
        try:
            out.add(int(k))
        except (TypeError, ValueError):
            pass
    return out

def is_excluded(con, sid):
    return sid in excluded(con)

def is_offsite(backend):
    return getattr(backend, "kind", "") in OFFSITE_KINDS

def is_offsite_cfg(cfg):
    return (cfg or {}).get("type") in OFFSITE_KINDS

def names_of(con, sids):

    if not sids:
        return set()
    try:
        return {r[0] for r in con.execute(
            f"SELECT DISTINCT name FROM vault_objects WHERE session_id IN ({','.join('?' * len(sids))})", list(sids))}
    except Exception:
        return set()

def set_excluded(con, sid, on, mirror=None, second=None, primary=None):

    v = _read(con)
    if not on:
        v.pop(str(sid), None)
        _write(con, v)
        con.commit()
        return "Its photos go to your off-site backup location again, from the next copy."
    v.setdefault(str(sid), datetime.now().isoformat(timespec="seconds"))
    _write(con, v)
    con.commit()
    return remove_sent(con, sid, mirror, second, primary)

def remove_sent(con, sid, mirror=None, second=None, primary=None):

    import photostore
    removed, left, failed = 0, 0, 0
    if mirror is not None and is_offsite(mirror):
        for (fid,) in con.execute("SELECT id FROM photo_files WHERE session_id=?", (sid,)).fetchall():
            gone_ = True
            for ext in (".lap", ".key"):
                name = photostore.MIRROR + fid + ext
                try:
                    if mirror.stat(name) is not None:
                        mirror.delete_verified(name)
                        removed += ext == ".lap"
                except Exception:
                    gone_ = False
            if gone_:
                con.execute("UPDATE photo_files SET mirrored=NULL WHERE id=?", (fid,))
            else:
                failed += 1
        con.commit()
    names = names_of(con, {sid})
    if second is not None and is_offsite(second):
        try:
            have = {r[0] for r in con.execute("SELECT name FROM vault_secondary")}
        except Exception:
            have = set()
        for name in sorted(names & have):
            try:
                second.delete_verified(name)
                con.execute("DELETE FROM vault_secondary WHERE name=?", (name,))
                removed += not name.endswith(".key")
            except Exception:
                failed += 1
        con.commit()
    if primary is not None and is_offsite(primary):
        left = con.execute("""SELECT COUNT(DISTINCT name) FROM vault_objects WHERE session_id=? AND deleted IS NULL
                              AND kind IN ('photo', 'session')""", (sid,)).fetchone()[0]
    words = [f"{removed} cop{'ies' if removed != 1 else 'y'} removed from off-site backups" if removed else
             "Nothing of it had been copied off-site"]
    if failed:
        words.append(f"{failed} could not be removed now (the location didn't answer); each is removed at the next "
                     "copy pass")
    if left:
        words.append(f"{left} photo{'s' if left != 1 else ''} already sealed into your off-site vault stay"
                     f"{'s' if left == 1 else ''} there: once sealed, that copy is the only one, so it isn't deleted")
    return "; ".join(words) + "."

