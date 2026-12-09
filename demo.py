import hashlib
import hmac
import json
import os
import secrets
import shutil
import threading
import time
from pathlib import Path

import datakey

COOKIE = "la_demo"
COOKIE_DAYS = 7
DEMO_UID = 1
_STATE = {}
_LOCK = threading.Lock()

class Refused(Exception):
    pass

NOT_HERE = "Not in the demo: nothing leaves a demo studio. Set up your studio for real to use this."

def marker():
    return datakey.DATA_DIR / "demo.json"

def on():

    return marker().exists() and not datakey.exists()

def live():

    return on() and bool(_STATE.get("tok")) and datakey.is_unlocked()

def _h(tok):
    return hashlib.sha256(tok.encode()).hexdigest()

def this_browser(req):

    tok = req.cookies.get(COOKIE, "")
    return live() and bool(tok) and hmac.compare_digest(_h(tok), _STATE.get("tok", ""))

def refuse(what=""):

    if on():
        raise Refused(NOT_HERE if not what else f"Not in the demo: {what}. Nothing leaves a demo studio.")

def _roots():

    data = datakey.DATA_DIR
    out = [data]
    for env, dflt in (("CRM_PHOTOS_ROOT", data / "photos"), ("CRM_GALLERY_ROOT", data / "galleries"),
                      ("CRM_SITE_ROOT", data / "site")):
        out.append(Path(os.environ.get(env) or dflt))
    for env in ("CRM_STORAGE_CFG",):
        if os.environ.get(env):
            out.append(Path(os.environ[env]).parent)
    seen, uniq = set(), []
    for p_ in out:
        k_ = os.path.realpath(p_)
        if k_ not in seen:
            seen.add(k_)
            uniq.append(Path(k_))
    return uniq

def _snapshot():
    return {str(p_): (sorted(os.listdir(p_)) if p_.is_dir() else None) for p_ in _roots()}

def start():

    with _LOCK:
        if datakey.exists():
            raise Refused("This studio is set up already.")
        if on():
            raise Refused("A demo is open already.")
        if (datakey.DATA_DIR / "crm.db").exists():
            raise Refused("The data folder holds a database already, so a demo can't start here.")
        datakey.DATA_DIR.mkdir(parents=True, exist_ok=True)
        m_ = dict(made=time.strftime("%Y-%m-%d %H:%M:%S"), before=_snapshot())
        tmp_ = marker().with_suffix(".tmp")
        fd = os.open(tmp_, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f_:
            json.dump(m_, f_)
            f_.flush()
            os.fsync(f_.fileno())
        os.replace(tmp_, marker())
        tok = secrets.token_urlsafe(32)
        _STATE["tok"] = _h(tok)
        datakey.set_unlocked(secrets.token_bytes(32))
        return tok

AFTER_ERASE = []

def _remove(p_):
    try:
        if p_.is_dir() and not p_.is_symlink():
            shutil.rmtree(p_)
        else:
            p_.unlink()
    except FileNotFoundError:
        pass

def erase():

    with _LOCK:
        if datakey.exists():
            raise Refused("This studio has an owner: it is not a demo, and is never erased as one.")
        if not marker().exists():
            return False
        try:
            before = json.loads(marker().read_text()).get("before") or {}
        except (OSError, ValueError):
            before = {}
        _STATE.clear()
        datakey.lock()
        for fn in AFTER_ERASE:
            try:
                fn()
            except Exception:
                pass
        keep = {marker().name, marker().with_suffix(".tmp").name}
        for root in _roots():
            had = before.get(str(root), [] if str(root) == os.path.realpath(datakey.DATA_DIR) else None)
            if had is None:
                if root.exists() and root != Path(os.path.realpath(datakey.DATA_DIR)):
                    _remove(root)
                continue
            if not root.is_dir():
                continue
            for name in os.listdir(root):
                if name not in had and name not in keep:
                    _remove(root / name)
        for db_ in ("crm.db", "crm.db-wal", "crm.db-shm"):
            _remove(datakey.DATA_DIR / db_)
        _remove(marker().with_suffix(".tmp"))
        marker().unlink()
        return True

def erase_leftovers():

    if on() and not live():
        try:
            erase()
        except Refused:
            pass

PALETTES = [
    ((38, 52, 96), (236, 150, 92), (255, 214, 150), (92, 74, 104), (60, 50, 78), (32, 28, 44)),
    ((120, 170, 220), (220, 232, 240), (255, 250, 230), (120, 150, 120), (80, 118, 82), (44, 76, 50)),
    ((20, 24, 48), (110, 60, 110), (250, 190, 200), (70, 46, 80), (46, 32, 58), (24, 18, 34)),
    ((250, 200, 140), (250, 236, 200), (255, 255, 235), (196, 150, 110), (150, 108, 78), (98, 70, 52)),
    ((60, 90, 120), (170, 196, 206), (240, 240, 230), (100, 120, 130), (66, 86, 96), (36, 52, 60)),
    ((90, 40, 60), (240, 120, 70), (255, 200, 120), (120, 60, 60), (80, 40, 44), (40, 22, 26)),
]

def sample_photos(n=8, size=(1200, 800)):

    import io
    import random
    from PIL import Image, ImageDraw
    w, h = size
    out = []
    for i in range(n):
        rnd = random.Random(364 + i)
        top, bot, sun, *hills = PALETTES[i % len(PALETTES)]
        sky = Image.linear_gradient("L").resize((w, h))
        img = Image.composite(Image.new("RGB", (w, h), bot), Image.new("RGB", (w, h), top), sky)
        d = ImageDraw.Draw(img)
        sx, sy, r = rnd.randint(w // 5, 4 * w // 5), rnd.randint(h // 5, h // 2), rnd.randint(h // 14, h // 8)
        d.ellipse((sx - r, sy - r, sx + r, sy + r), fill=sun)
        for k, col in enumerate(hills):
            base = h * (0.55 + 0.13 * k)
            pts, x = [(0, h)], 0
            while x <= w:
                pts.append((x, base + rnd.uniform(-1, 1) * h * (0.10 - 0.025 * k)))
                x += rnd.randint(w // 10, w // 5)
            pts += [(w, base), (w, h)]
            d.polygon(pts, fill=col)
        b = io.BytesIO()
        img.save(b, "JPEG", quality=84)
        out.append((f"DEMO_{i + 1:04d}.jpg", b.getvalue()))
    return out

