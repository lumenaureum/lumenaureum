import contextlib
import fcntl
import json
import os
import secrets
import threading
from pathlib import Path

FILE = "code-ceiling.json"
LOCK_FILE = "code-ceiling.lock"
MAX_KEPT = 500
MAX_BYTES = 64 * 1024
LOCK = threading.RLock()
_HELD = threading.local()

def path():
    import datakey
    return Path(datakey.KEYRING).parent / FILE

@contextlib.contextmanager
def locked():

    with LOCK:
        if getattr(_HELD, "depth", 0):
            _HELD.depth += 1
            try:
                yield
            finally:
                _HELD.depth -= 1
            return
        p = path().with_name(LOCK_FILE)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            _HELD.depth = 1
            try:
                yield
            finally:
                _HELD.depth = 0
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1e12 else None

def load():

    out = {"fails": [], "noticed": 0.0, "must_change": 0.0}
    try:
        p = path()
        if p.stat().st_size > MAX_BYTES:
            return out
        data = json.loads(p.read_text())
    except (OSError, ValueError):
        return out
    if not isinstance(data, dict):
        return out
    fails = data.get("fails")
    if isinstance(fails, list):
        out["fails"] = sorted(n for n in map(_num, fails[-MAX_KEPT:]) if n is not None)
    for k in ("noticed", "must_change"):
        out[k] = _num(data.get(k)) or 0.0
    return out

def save(state):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {"fails": [round(t, 3) for t in state.get("fails", [])][-MAX_KEPT:],
            "noticed": round(state.get("noticed") or 0.0, 3), "must_change": round(state.get("must_change") or 0.0, 3)}
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    try:
        import datakey
        datakey._fsync_dir(p.parent)
    except Exception:
        pass

