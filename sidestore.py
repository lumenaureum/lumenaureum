import secrets
import threading
import time

TTL = 15 * 60
MAX_BROWSERS = 200
_STORE = {}
_LOCK = threading.Lock()
_KEY = "side_tok"

def _sweep(now):
    for t in [t for t, e in _STORE.items() if now - e["at"] > TTL]:
        _STORE.pop(t, None)
    while len(_STORE) > MAX_BROWSERS:
        _STORE.pop(min(_STORE, key=lambda t: _STORE[t]["at"]), None)

def forget_all():

    with _LOCK:
        _STORE.clear()

def put(name, value):

    from flask import session
    now = time.time()
    with _LOCK:
        tok = session.get(_KEY)
        if not isinstance(tok, str) or tok not in _STORE:
            tok = secrets.token_urlsafe(24)
            session[_KEY] = tok
            _STORE[tok] = {"at": now, "v": {}}
        _STORE[tok]["at"] = now
        _STORE[tok]["v"][name] = value
        _sweep(now)

def take(name, default=None):

    from flask import has_request_context, session
    if not has_request_context():
        return default
    tok = session.get(_KEY)
    if not isinstance(tok, str):
        return default
    with _LOCK:
        e = _STORE.get(tok)
        if not e or time.time() - e["at"] > TTL:
            _STORE.pop(tok, None)
            return default
        return e["v"].pop(name, default)


