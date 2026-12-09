import threading
import time

PLACEHOLDER = "Private note, hidden"
SHOW_SECONDS = 5 * 60

_OPEN = {}
_LOCK = threading.Lock()

def open_for(sign_in, now=None):

    now = now or time.time()
    with _LOCK:
        for k_ in [k_ for k_, t_ in _OPEN.items() if t_ <= now]:
            _OPEN.pop(k_, None)
        if sign_in:
            _OPEN[sign_in] = now + SHOW_SECONDS
        return _OPEN.get(sign_in, 0)

def close_for(sign_in):

    with _LOCK:
        _OPEN.pop(sign_in, None)

def seconds_left(sign_in, now=None):

    if not sign_in:
        return 0
    now = now or time.time()
    with _LOCK:
        until = _OPEN.get(sign_in, 0)
        if until <= now:
            _OPEN.pop(sign_in, None)
            return 0
        return max(1, int(until - now))

def close_all():

    with _LOCK:
        _OPEN.clear()

