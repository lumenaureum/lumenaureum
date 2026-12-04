import gc
import os
import sys
import time as _time
import types
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

CALM = date(2026, 6, 17)
NOON = time(12, 0)
NEW_YORK = ZoneInfo("America/New_York")

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def _our_namespaces():

    out, seen = [], set()
    cands = [m.__dict__ for m in list(sys.modules.values()) if isinstance(m, types.ModuleType)]
    cands += [o for o in gc.get_objects() if isinstance(o, dict) and "__file__" in o and "__name__" in o]
    for d in cands:
        f = d.get("__file__") or ""
        if id(d) in seen or not isinstance(f, str) or not f.startswith(_REPO + os.sep) or "site-packages" in f \
                or d.get("__name__") == __name__:
            continue
        seen.add(id(d))
        out.append(d)
    return out

_REAL_TIME, _REAL_TIME_NS = _time.time, _time.time_ns

def _pinned(v):
    return (isinstance(v, type) and v.__module__ == __name__ and v.__name__ in ("PinnedDate", "PinnedDatetime")) \
        or getattr(v, "_clockpin_shifted", None) in ("time", "time_ns")

PINNED_THIS_TEST = [False]

def unpin_leftovers():

    if not PINNED_THIS_TEST[0]:
        return
    PINNED_THIS_TEST[0] = False
    for d in _our_namespaces():
        if _pinned(d.get("datetime")):
            d["datetime"] = datetime
        if _pinned(d.get("date")):
            d["date"] = date
        if _pinned(d.get("time")):
            d["time"] = _REAL_TIME
        if _pinned(d.get("time_ns")):
            d["time_ns"] = _REAL_TIME_NS

class _Same(type):

    def __instancecheck__(cls, obj):
        return isinstance(obj, cls.__mro__[1])

    def __subclasscheck__(cls, sub):
        return issubclass(sub, cls.__mro__[1])

def freeze_clock(monkeypatch, on=CALM, at=NOON, tz=NEW_YORK):

    import datetime as _dt
    instant = datetime.combine(on, at, tzinfo=tz)

    class PinnedDatetime(datetime, metaclass=_Same):
        @classmethod
        def now(cls, tz=None):

            return instant.astimezone(tz) if tz else instant.astimezone().replace(tzinfo=None)

        @classmethod
        def utcnow(cls):
            return instant.astimezone(timezone.utc).replace(tzinfo=None)

        @classmethod
        def today(cls):
            return cls.now()

    class PinnedDate(date, metaclass=_Same):
        @classmethod
        def today(cls):
            return instant.astimezone().date()

    offset = instant.timestamp() - _REAL_TIME()

    def shifted_time():
        return _REAL_TIME() + offset

    def shifted_time_ns():
        return _REAL_TIME_NS() + int(offset * 1_000_000_000)
    shifted_time._clockpin_shifted, shifted_time_ns._clockpin_shifted = "time", "time_ns"

    PINNED_THIS_TEST[0] = True
    monkeypatch.setattr(_time, "time", shifted_time)
    monkeypatch.setattr(_time, "time_ns", shifted_time_ns)
    monkeypatch.setattr(_dt, "datetime", PinnedDatetime)
    monkeypatch.setattr(_dt, "date", PinnedDate)
    for d in _our_namespaces():
        if d.get("datetime") is datetime or _pinned(d.get("datetime")):
            monkeypatch.setitem(d, "datetime", PinnedDatetime)
        if d.get("date") is date or _pinned(d.get("date")):
            monkeypatch.setitem(d, "date", PinnedDate)
        if d.get("time") is _REAL_TIME or _pinned(d.get("time")):
            monkeypatch.setitem(d, "time", shifted_time)
        if d.get("time_ns") is _REAL_TIME_NS or _pinned(d.get("time_ns")):
            monkeypatch.setitem(d, "time_ns", shifted_time_ns)
    return instant

