SAY = {"database": "The database did not open at the last check. Restart Lumen Aureum. If the problem "
                   "continues, restore the latest backup.",
       "data folder": "New files can't be saved in the data folder. Check that its disk has room and that the app is "
                      "allowed to write to it.",
       "photos folder": "New files can't be saved in the photos folder. Check that its disk has room and that the app is "
                        "allowed to write to it.",
       "background work stuck": "Background tasks look stuck: no progress for a day. Restart Lumen Aureum."}
import os
import secrets
import threading
import time
from pathlib import Path

import datakey
import db as dbmod
import jobs
import photostore

FRESH = 10
_LOCK = threading.Lock()
_LAST = dict(at=0.0, failing=None)

def writable(folder):

    p_ = Path(folder)
    while not p_.exists():
        if p_.parent == p_:
            return False
        p_ = p_.parent
    if not p_.is_dir():
        return False
    t_ = p_ / f".healthz-{secrets.token_hex(6)}"
    try:
        with open(t_, "xb") as f_:
            f_.write(b"ok")
        return True
    except OSError:
        return False
    finally:
        try:
            t_.unlink()
        except OSError:
            pass

def database_opens(path=None):

    path = Path(path or dbmod.DB_PATH)
    if not datakey.is_unlocked():
        return not path.exists() or (path.is_file() and os.access(path, os.R_OK | os.W_OK))
    if not path.is_file():
        return False
    try:
        con = dbmod.connect(path)
    except Exception:
        return False
    try:
        con.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        return True
    except Exception:
        return False
    finally:
        con.close()

def failing():

    with _LOCK:
        if _LAST["failing"] is not None and time.monotonic() - _LAST["at"] < FRESH:
            return list(_LAST["failing"])
        out = []
        if not database_opens():
            out.append("database")
        if not writable(Path(dbmod.DB_PATH).parent):
            out.append("data folder")
        if not writable(photostore.PHOTOS_ROOT):
            out.append("photos folder")
        if jobs.stuck():
            out.append("background work stuck")
        _LAST.update(at=time.monotonic(), failing=out)
        return list(out)

