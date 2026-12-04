import os
import shutil

DISK_USAGE = [shutil.disk_usage]
DEVICE = [lambda p: os.stat(p).st_dev]
MARGIN = 64 << 20

class NoRoom(RuntimeError):
    pass

def human(n):

    n = int(n)
    for unit, f in (("TB", 1 << 40), ("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= f:
            return f"{n / f:.1f} {unit}".replace(".0 ", " ")
    return f"{n} bytes"

def _existing(path):

    p = os.path.abspath(str(path))
    while not os.path.exists(p):
        up = os.path.dirname(p)
        if up == p:
            break
        p = up
    return p

def local_free(path):
    try:
        return int(DISK_USAGE[0](_existing(path))[2])
    except (OSError, TypeError, ValueError, IndexError):
        return None

def _sftp_statvfs(sf, root):

    from paramiko import sftp as PS
    t, msg = sf._request(PS.CMD_EXTENDED, "statvfs@openssh.com", root or ".")
    if t != PS.CMD_EXTENDED_REPLY:
        return None
    _bsize, frsize, _blocks, _bfree, bavail = (msg.get_int64() for _ in range(5))
    return int(bavail) * int(frsize)

def backend_free(bk):

    kind = getattr(bk, "kind", "")
    if kind == "local" and getattr(bk, "root", None):
        return local_free(bk.root)
    if kind == "sftp" and hasattr(bk, "_run"):
        try:
            return bk._run(lambda sf: _sftp_statvfs(sf, getattr(bk, "root", "") or "."))
        except Exception:
            return None
    return None

def _where_words(words, place):
    if isinstance(place, (str, os.PathLike)):
        return f"{words} ({os.path.abspath(str(place))})"
    kind = getattr(place, "kind", "")
    if kind == "local" and getattr(place, "root", None):
        return f"{words} ({os.path.abspath(place.root)})"
    if kind == "sftp":
        return f"{words} ({getattr(place, 'user', '')}@{getattr(place, 'host', '')}:{getattr(place, 'root', '')})"
    return words

def _group(needs):

    out = {}
    for words, place, n in needs:
        if not n or n <= 0:
            continue
        local = place if isinstance(place, (str, os.PathLike)) else (
            place.root if getattr(place, "kind", "") == "local" and getattr(place, "root", None) else None)
        if local is not None:
            try:
                key = ("disk", DEVICE[0](_existing(local)))
            except OSError:
                continue
            ask = str(local)
        else:
            if getattr(place, "kind", "") != "sftp":
                continue
            key = ("remote", id(place))
            ask = place
        g = out.setdefault(key, [[], ask, 0])
        w = _where_words(words, place)
        if w not in g[0]:
            g[0].append(w)
        g[2] += int(n)
    return out

def check(doing, *stages):

    total = {}
    for needs in stages:
        for key, (words, ask, n) in _group(needs).items():
            if key not in total or n > total[key][2]:
                total[key] = [words, ask, n]
    for words, ask, n in total.values():
        free = local_free(ask) if isinstance(ask, str) else backend_free(ask)
        if free is None:
            continue
        need = n + MARGIN
        if free < need:
            places = " and ".join(words)
            if len(words) > 1:
                places = "the disk holding " + places
            verb = "need" if len(words) > 1 else "needs"
            raise NoRoom(f"There isn't enough free space for {doing}: {places} {verb} {human(need)} free, and "
                         f"{human(free)} is free there. Free some space there (or move it to a larger disk), then try "
                         "again. This step hasn't started; nothing is lost.")

