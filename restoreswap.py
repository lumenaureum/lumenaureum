import contextlib
import fcntl
import json
import os
import re
import shutil
import sys
from pathlib import Path

import datakey

MARK = "restore.pending"
STAGE = "restore-check"
UPLOAD = "restore-upload"
ASIDE = "set-aside"
BESIDE = "aside"
LIVE = ("storage.json", "crm.db-wal", "crm.db-shm", "crm.db", "keyring.json")
SIDE = ("deletions.restored.json", "doc-numbers.restored.json")
FACES = "faces"
IN_ORDER = SIDE + (FACES,) + LIVE
OUT_ORDER = ("keyring.json", "storage.json", "crm.db-wal", "crm.db-shm", "crm.db", FACES)
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}-\d{6}")
STUCK = ("A restore was cut off and can't be finished here: some of its files are missing. Nothing was deleted. The data "
         "from before is in {aside}, and the restored data is in {stage}. Lumen Aureum does not start until the files are "
         "back in place. See Restoring a backup in docs/operations.md.")

class Stuck(RuntimeError):
    pass

def data_dir():
    return Path(datakey.KEYRING).parent

def pending():
    return (data_dir() / MARK).exists()

def _there(p):
    return os.path.lexists(p)

@contextlib.contextmanager
def _alone(data):

    fd = os.open(data, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError:
            pass
        yield
    finally:
        os.close(fd)

def _write_mark(data, m):
    tmp = data / (MARK + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(m, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, data / MARK)
    datakey._fsync_dir(data)

def _read_mark(data):
    try:
        m = json.loads((data / MARK).read_text())
        ok = (isinstance(m, dict) and STAMP.fullmatch(m["stamp"]) and set(m["out"]) <= set(OUT_ORDER)
              and set(m["in"]) <= set(IN_ORDER) and {"crm.db", "keyring.json"} <= set(m["in"]))
    except (OSError, ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise Stuck(STUCK.format(aside=data / ASIDE, stage=data / STAGE))
    return m

def _move(src, dst):
    os.replace(src, dst)
    datakey._fsync_dir(Path(dst).parent)
    datakey._fsync_dir(Path(src).parent)

def _settle(root):

    for top, _dirs, files in os.walk(root):
        for f in files:
            fd = os.open(os.path.join(top, f), os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        datakey._fsync_dir(Path(top))

def swap(stamp, keep):

    data = data_dir()
    stage = data / STAGE
    with _alone(data):
        if not all((stage / f).is_file() for f in ("crm.db", "keyring.json")):
            raise FileNotFoundError(str(stage))
        out = [f for f in OUT_ORDER if _there(data / f) and (f != FACES or _there(stage / FACES))
               and (keep or f == FACES)]
        m = dict(v=1, stamp=stamp, out=out, back=False)
        m["in"] = [f for f in IN_ORDER if _there(stage / f)]
        _settle(stage)
        _write_mark(data, m)
        try:
            _forward(data, m)
        except Exception:
            _back(data, m)
            raise

def _forward(data, m):
    stage, aside = data / STAGE, data / ASIDE / m["stamp"]
    if m["out"] or _there(stage / BESIDE):
        aside.parent.mkdir(mode=0o700, exist_ok=True)
        if _there(stage / BESIDE) and not _there(aside):
            _move(stage / BESIDE, aside)
        aside.mkdir(mode=0o700, exist_ok=True)
    for f in OUT_ORDER:
        if f in m["out"] and not _there(aside / f) and _there(data / f):
            _move(data / f, aside / f)
    for f in IN_ORDER:
        if f in m["in"] and _there(stage / f):
            _move(stage / f, data / f)
    os.unlink(data / MARK)
    datakey._fsync_dir(data)

def _can_finish(data, m):

    stage, aside = data / STAGE, data / ASIDE / m["stamp"]
    return all(_there(stage / f) or (_there(data / f) and (f not in m["out"] or _there(aside / f))) for f in m["in"])

def _back(data, m):

    stage, aside = data / STAGE, data / ASIDE / m["stamp"]
    if not m.get("back"):
        m = dict(m, back=True)
        _write_mark(data, m)
    if any(not _there(aside / f) and not _there(data / f) for f in m["out"]):
        raise Stuck(STUCK.format(aside=aside, stage=stage))
    stage.mkdir(mode=0o700, exist_ok=True)
    for f in reversed(IN_ORDER):
        came_in = f in m["in"] and not _there(stage / f) and _there(data / f)
        if came_in and (f not in m["out"] or _there(aside / f)):
            _move(data / f, stage / f)
    for f in reversed(OUT_ORDER):
        if f in m["out"] and _there(aside / f):
            _move(aside / f, data / f)
    if _there(aside) and not any(_there(aside / f) for f in ("crm.db", "keyring.json")):
        shutil.rmtree(aside, ignore_errors=True)
    os.unlink(data / MARK)
    datakey._fsync_dir(data)

def recover(drop_check=True):

    data = data_dir()
    if not data.is_dir():
        return ""
    did = ""
    if pending():
        with _alone(data):
            if pending():
                m = _read_mark(data)
                if not m.get("back") and _can_finish(data, m):
                    _forward(data, m)
                    datakey.mark_floor()
                    did = "finished"
                else:
                    _back(data, m)
                    did = "undone"
    if drop_check or did:
        with _alone(data):
            if not pending():
                for d in (STAGE, UPLOAD):
                    shutil.rmtree(data / d, ignore_errors=True)
                with contextlib.suppress(OSError):
                    os.unlink(data / (MARK + ".tmp"))
    return did

SAID = {"finished": "A restore that was cut off has been finished. Sign in with the password you had when that backup was "
                    "made.",
        "undone": "A restore was cut off before it could finish, so it was undone. Your data is as it was before the "
                  "restore. Sign in as usual."}
LAST = {"did": ""}

def at_start():

    try:
        did = recover()
    except Stuck as e:
        print(e, file=sys.stderr, flush=True)
        raise SystemExit(str(e)) from None
    if did:
        LAST["did"] = did
        print(SAID[did], flush=True)
    return did

