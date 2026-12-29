import base64
import functools
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple

from flask import abort, jsonify, redirect, request, send_from_directory, url_for
from latens_arca import asset, linkfiles, signata
from latens_arca.linkfiles import key_bytes, new_link_key as new_key
from latens_arca.passphrase import WORD_SET as CODEWORD_SET, new_passphrase, norm as norm_codeword

import errtext
import arca_session as arca_rules

NETWORK = ["studio web host", "previous web hosts"]
ASSETS = Path(__file__).with_name("gallery_assets")

HOST_SCRIPTS_SET = "2.0.0"

def by_photo(what, done, total, photos):

    if not total:
        return what, 0, 0
    pct = min(100, 100 * done // total)
    if not photos:
        return f"{what}: {pct}%", pct, 100
    k = min(photos, done * photos // total)
    if k < 1:
        return f"{what}: {pct}%", pct, 100
    return f"{what}: photo {k} of {photos}", k, photos

def _G():

    import types
    return types.SimpleNamespace(**globals())

def _script_hashes(html):

    import hashlib
    blocks = re.findall(r"<script>(.*?)</script>", html, re.S)
    return "".join(f" 'sha256-{base64.b64encode(hashlib.sha256(b.encode()).digest()).decode()}'" for b in blocks)

_MARK = re.sub(r"<svg ", '<svg aria-hidden="true" focusable="false" ', (Path(__file__).resolve().parent.parent / "static" / "brand" / "mark-small.svg").read_text().strip(), count=1)
CREDIT_HTML = ('<a id="la" href="https://lumenaureum.org" target="_blank" rel="noopener noreferrer">' + _MARK +
               '<span>Gallery by <b>Lumen Aureum</b><small>lumenaureum.org</small></span></a>')
VIEWER_SCRIPT_HASHES = _script_hashes((ASSETS / "viewer.html").read_text())
VIEWER_POLICY = "script-src" + VIEWER_SCRIPT_HASHES + ";"

def current_page(text):

    return _script_hashes(text) == VIEWER_SCRIPT_HASHES and VIEWER_POLICY in text[:2000]
_DATA = Path(os.environ.get("CRM_DB", Path(__file__).resolve().parent.parent / "data" / "crm.db")).parent
OUT_ROOT = Path(os.environ.get("CRM_GALLERY_ROOT", _DATA / "galleries"))
PHOTOS_ROOT = Path(os.environ.get("CRM_PHOTOS_ROOT", _DATA / "photos"))

FOLDERS = os.environ.get("CRM_PHOTO_FOLDERS", "") == "1"
DEFAULT_BASE_URL = ""
STEP_LABEL = "Gallery built"

SEALED_WORDS = ("This gallery's photos are sealed in the vault, so it can't be built from them as they are. Drop the photos "
                "back into the selection on Photos to make them readable again. The sealed copies stay in the vault.")
NO_PICKS_ACTION = "Deliver without picks: the next build is the download gallery"

NO_VERSIONS_YET = ("Add the retouched versions first: drop them on the Retouch row (each takes the place of the photo "
                   "with its name), or use Add a newer version on a photo.")

SHARE_ACTION = "Share a download gallery too: the next build is the download gallery"
WEB_EDGE, THUMB_EDGE = 2048, 480
JPEG_EXT = {".jpg", ".jpeg"}
PHOTO_FORMATS = ("JPEG", "MPO", "PNG")
SKIPPED_WORDS = "not a JPEG or PNG photo this can read"

def photo_head(b):

    return b.startswith(b"\xff\xd8\xff") or b.startswith(b"\x89PNG\r\n\x1a\n")

GID_OK = re.compile(r"^[A-Za-z0-9_-]{6,64}$")

def is_link(gid):

    return isinstance(gid, str) and signata.LINK_ID.fullmatch(gid) is not None and gid[0] == "g"

def _n(k, one, many=None):
    return f"{k} {one if k == 1 else (many or one + 's')}"

def held_summary(what, n_files, n_galleries=0, n_hosts=0, n_folders=0):

    n_files = int(n_files or 0)
    if what == "upload":
        return f"Upload one gallery ({_n(n_files, 'encrypted photo')}) to the web host"
    if what == "update":
        return f"Update one gallery already online ({_n(n_files, 'encrypted photo')}) on the web host"
    if what == "move":
        return f"Move {_n(n_galleries, 'gallery', 'galleries')} ({_n(n_files, 'encrypted photo')}) to the new web host"
    if what == "clear-old":
        return f"Remove the old gallery copies from {_n(n_hosts, 'earlier web host')}"
    if what == "strays":
        return f"Remove {_n(n_folders, 'gallery folder')} this studio doesn't know from the web host"
    raise ValueError(what)

def new_gid():
    return signata.link_id("g")

JOBS = {}
UPDATING = {}
UPLOADING = {}
LOCK = threading.Lock()
PRUNE_GRACE_MIN = 20

def release_memory():

    import gc
    gc.collect()
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass

def _now_iso(plus_min=0):
    from datetime import datetime
    return (datetime.now() + timedelta(minutes=plus_min)).isoformat(timespec="seconds")

UNREAD = {}
LAST_CHECK = {}
UP_AT = {}

def _same_picks(a, b):

    return all(sorted(a.get(k_) or []) == sorted(b.get(k_) or []) for k_ in ("retouch", "suggest", "veto"))

CODEWORD_PICKS = 5

def suggest_codeword(picks=CODEWORD_PICKS):

    return new_passphrase(picks)

def codeword_made(word):

    parts = norm_codeword(word).split(" ")
    return len(parts) == CODEWORD_PICKS and all(p_ in CODEWORD_SET for p_ in parts)

def seal(aes, data, name):

    return linkfiles.seal_file(aes, name, data)

def codeword_key(link_key, gid, word):

    if not norm_codeword(word):
        return link_key
    return linkfiles.passphrase_key(link_key, gid, word, allow_any_passphrase=True)

@functools.lru_cache(maxsize=128)
def codeword_key_cached(link_key, gid, word):

    return codeword_key(link_key, gid, word)

WATERMARKS = ("", "corner", "tiled")

def _font(px):
    from PIL import ImageFont
    for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"):
        try:
            return ImageFont.truetype(f, max(8, int(px)))
        except OSError:
            pass
    return ImageFont.load_default(max(8, int(px)))

def watermark(img, mark):

    from PIL import Image, ImageDraw
    style = (mark or {}).get("style") or ""
    if style not in WATERMARKS or not style:
        return img
    text = ((mark.get("text") or "PROOF").strip() or "PROOF")[:40]
    a = max(5, min(100, int(mark.get("strength") or 20))) / 100
    base = img.convert("RGBA")
    W, H = base.size
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    white = (255, 255, 255, int(255 * a))

    def fit(t, width):
        f = _font(100)
        w_ = d.textlength(t, font=f) or 1
        return _font(100 * width / w_)

    if style == "tiled":
        f = _font(max(W, H) / 22)
        tw = d.textlength(text, font=f)
        tile = Image.new("RGBA", (int(tw * 1.9) + 1, int(f.size * 3.2) + 1), (0, 0, 0, 0))
        ImageDraw.Draw(tile).text((tw * 0.45, f.size), text, font=f, fill=white)
        tile = tile.rotate(30, expand=True, resample=Image.BICUBIC)
        for ty in range(-tile.height, H + tile.height, int(tile.height * 0.7)):
            off = (ty // max(1, int(tile.height * 0.7))) % 2 * tile.width // 2
            for tx in range(-tile.width + off, W + tile.width, tile.width):
                layer.alpha_composite(tile, (max(0, tx), max(0, ty)), (max(0, -tx), max(0, -ty)))
    else:
        m = int(min(W, H) * 0.04)
        logo = mark.get("logo")
        if logo:
            try:
                lg = Image.open(io.BytesIO(logo))
                if lg.width * lg.height > 4 * 600 * 240:
                    raise ValueError("logo too large")
                lg = lg.convert("RGBA")
            except Exception:
                logo = None
        if logo:
            if lg.getchannel("A").getextrema()[0] >= 250:
                logo = None
        if logo:
            lg.thumbnail((int(W * 0.22), int(H * 0.14)), Image.LANCZOS)
            al = lg.getchannel("A").point(lambda v: int(v * a))
            lg = Image.new("RGBA", lg.size, (255, 255, 255, 0))
            lg.putalpha(al)
            layer.alpha_composite(lg, (W - lg.width - m, H - lg.height - m))
        else:
            f = fit(text, W * 0.2)
            box = d.textbbox((0, 0), text, font=f)
            d.text((W - box[2] - m, H - box[3] - m), text, font=f, fill=white)
    return Image.alpha_composite(base, layer).convert("RGB")

def file_meta(creator, rights):

    import unicodedata
    from xml.sax.saxutils import escape
    from PIL import Image
    ascii_ = lambda t: unicodedata.normalize("NFKD", t.replace("\u00a9", "(c)")).encode("ascii", "ignore").decode()
    exif = Image.Exif()
    if creator:
        exif[0x013B] = ascii_(creator)
    if rights:
        exif[0x8298] = ascii_(rights)
    desc = "".join(
        [f'<dc:creator><rdf:Seq><rdf:li>{escape(creator)}</rdf:li></rdf:Seq></dc:creator>' if creator else ""]
        + [f'<dc:rights><rdf:Alt><rdf:li xml:lang="x-default">{escape(rights)}</rdf:li></rdf:Alt></dc:rights>' if rights else ""])
    xmp = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/">'
           '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about=""'
           ' xmlns:dc="http://purl.org/dc/elements/1.1/">' + desc + '</rdf:Description></rdf:RDF></x:xmpmeta>'
           '<?xpacket end="w"?>') if desc else ""
    return exif.tobytes() if (creator or rights) else b"", xmp.encode("utf-8")

def clean_jpeg(path, mark=None, full=False, meta=None, edge=None):

    from PIL import Image, ImageCms, ImageOps
    with Image.open(path) as im:
        if im.format not in PHOTO_FORMATS:
            raise ValueError(SKIPPED_WORDS)
        if im.format == "JPEG" and not full:
            w_, h_ = im.size
            r_ = min(1.0, (edge or WEB_EDGE) / max(w_, h_))
            im.draft("RGB", (max(1, -(-int(w_ * r_ * 1000) // 1000)), max(1, -(-int(h_ * r_ * 1000) // 1000))))
        im.load()
        im = ImageOps.exif_transpose(im)
        icc = im.info.get("icc_profile")
        if im.mode.startswith("I"):
            im = im.convert("I").point(lambda v: v * (1 / 256)).convert("L")
        if "A" in im.getbands() or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            im = Image.alpha_composite(Image.new("RGBA", rgba.size, (255, 255, 255, 255)), rgba).convert("RGB")
        if icc and im.mode in ("RGB", "CMYK"):
            try:
                im = ImageCms.profileToProfile(im, ImageCms.ImageCmsProfile(io.BytesIO(icc)),
                                               ImageCms.createProfile("sRGB"), outputMode="RGB")
            except Exception:
                pass
        im = im.convert("RGB")
        pixels = Image.frombytes("RGB", im.size, im.tobytes())

    def encode(img, edge, quality):
        img = img.copy()
        img.thumbnail((edge, edge), Image.LANCZOS)
        if mark:
            img = watermark(img, mark)
        b = io.BytesIO()
        img.save(b, "JPEG", quality=quality, optimize=True, progressive=True)
        return b.getvalue(), img.size

    web, wsize = encode(pixels, edge or WEB_EDGE, 86)
    thumb, tsize = encode(pixels, THUMB_EDGE, 80)
    if not full:
        return web, wsize, thumb, tsize
    b = io.BytesIO()
    exif_, xmp_ = meta or (b"", b"")
    extra = {**({"exif": exif_} if exif_ else {}), **({"xmp": xmp_} if xmp_ else {})}
    pixels.save(b, "JPEG", quality=95, optimize=True, progressive=True, **extra)
    return web, wsize, thumb, tsize, b.getvalue(), pixels.size

def skipped_list(names, most=20):

    names = [str(n_) for n_ in names]
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")

BUILT_LINES = ("Gallery built: %", "Download gallery built: %")

def built_skipped(data):

    try:
        v_ = (json.loads(data or "{}") or {}).get("left_out", [])
    except (ValueError, AttributeError):
        return []
    return [str(n_) for n_ in v_] if isinstance(v_, list) else []

def natural(p):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]

def _head(p):
    try:
        with open(p, "rb") as f:
            return f.read(8)
    except OSError:
        return b""

def list_jpegs(folder):

    return sorted((p for p in Path(folder).iterdir() if p.is_file() and not p.name.startswith(".")
                   and (p.suffix.lower() in JPEG_EXT | {".png"} or photo_head(_head(p)))), key=natural)

class Built(NamedTuple):

    out_dir: Path
    n: int
    skipped: list

THEME_FONTS = {"elegant": "cormorant-garamond.woff2", "script": "great-vibes.woff2"}
THEME_FONT_FILE = "font.woff2"
THEME_FONT_LIGHT = "font-light.woff2"

OWN_FONT = lambda: (None, None)

ZIP_PART = 8 * 1024 * 1024
ZIP_SPLIT = 500 * 1024 * 1024
DL_MARK = ".download"
WAS_MARK = ".online-was"

FULL_DIR = ".full"

CARD_PAGE = "Open your photos.html"
CARD_DIR = "Sealed photos"
CARD_README = "Read me.txt"
CARD_README_TEXT = ("Your photos are on this card, sealed.\r\n\r\n"
                    "To open them, use a computer (a phone or tablet can't open them from here):\r\n"
                    "1. Open the file \"" + CARD_PAGE + "\" in your web browser.\r\n"
                    "2. Choose the folder named \"" + CARD_DIR + "\" when the page asks.\r\n"
                    "3. Type the code printed in your letter.\r\n\r\n"
                    "Without that code the photos can't be opened.\r\n")
CARD_HOW = "written to a sealed card (SD or USB)"
ZIP_SAVED = "zip saved"
CARD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

def new_card_code():

    n = int.from_bytes(secrets.token_bytes(16), "big")
    body = "".join(CARD_ALPHABET[(n >> (5 * i)) & 31] for i in reversed(range(26)))
    return card_code_show(body + _card_check(body))

def _card_check(body):
    import hashlib
    return CARD_ALPHABET[hashlib.sha256(body.encode()).digest()[0] & 31]

def card_code_norm(text):

    t = re.sub(r"[\s\-_.]+", "", str(text or "")).upper().translate(str.maketrans("OIL", "011"))
    if len(t) != 27 or any(ch not in CARD_ALPHABET for ch in t) or _card_check(t[:26]) != t[26]:
        return None
    return t

def card_code_show(code):
    t = re.sub(r"[\s\-]+", "", code)
    return "-".join(t[i:i + 4] for i in range(0, len(t), 4))

def card_key(code):

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    t = card_code_norm(code)
    if t is None:
        raise ValueError("not a card code")
    n = 0
    for ch in t[:26]:
        n = n * 32 + CARD_ALPHABET.index(ch)
    k = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"", info=b"lumen-aureum card key").derive(n.to_bytes(17, "big")[1:])
    return base64.urlsafe_b64encode(k).rstrip(b"=").decode()

def card_files(folder):

    folder = Path(folder)
    return [(p_.relative_to(folder).as_posix(), p_) for p_ in sorted(folder.rglob("*")) if p_.is_file()]

def card_taken(dest, code):

    box = Path(dest) / CARD_DIR
    if not box.exists():
        return False
    try:
        linkfiles.open_file(key_bytes(card_key(code)), "manifest.bin", (box / "manifest.bin").read_bytes())
        return False
    except Exception:
        return True

def write_card(built, dest):

    dest = Path(dest)
    new_dir, old_dir = dest / (CARD_DIR + ".writing"), dest / (CARD_DIR + ".old")
    shutil.rmtree(new_dir, ignore_errors=True)
    shutil.copytree(Path(built) / CARD_DIR, new_dir)
    shutil.rmtree(old_dir, ignore_errors=True)
    if (dest / CARD_DIR).exists():
        (dest / CARD_DIR).rename(old_dir)
    new_dir.rename(dest / CARD_DIR)
    shutil.rmtree(old_dir, ignore_errors=True)
    for n_ in (CARD_PAGE, CARD_README):
        shutil.copyfile(Path(built) / n_, dest / n_)
    for f_ in (dest / CARD_DIR, dest / CARD_PAGE):
        try:
            fd = os.open(f_, os.O_RDONLY)
            os.fsync(fd)
            os.close(fd)
        except OSError:
            pass

def zip_card(built, out):

    import zipfile
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        for name, p_ in card_files(built):
            z.write(p_, name)
    return out

def zip_names(names):

    out, seen = [], set()
    for i, n in enumerate(names):
        n = re.sub(r"[\x00-\x1f\x7f]", "", str(n).replace("\\", "/").rsplit("/", 1)[-1]).strip() or f"photo-{i + 1:03d}.jpg"
        stem, dot, ext = n.rpartition(".")
        stem, ext = (stem, "." + ext) if dot and stem else (n, "")
        cand, k = n, 2
        while cand.lower() in seen:
            cand, k = f"{stem} ({k}){ext}", k + 1
        seen.add(cand.lower())
        out.append(cand)
    return out

def build(gid, src, key, progress=lambda done, total: None, picks=None, credit="", brand=None, mark=None, download=False,
          cws="", card=False, keep_full=False, originals=False, keep_gps=False):

    import zipfile
    raw_key = key_bytes(key)
    files = [opener for _, opener in src] if isinstance(src, list) else list_jpegs(src)
    names = [n_ for n_, _ in src] if isinstance(src, list) else [p_.name for p_ in files]
    if not files:
        raise ValueError("No JPEG or PNG photos in folder")
    if download:
        mark = None
    keep_full = bool(keep_full) and not download and not card
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    final = OUT_ROOT / gid
    tmp = OUT_ROOT / f".{gid}.building"
    plain_zip = OUT_ROOT / f".{gid}.zip"
    shutil.rmtree(tmp, ignore_errors=True)
    plain_zip.unlink(missing_ok=True)
    tmp.mkdir()
    if card:
        download = True
    box = tmp / CARD_DIR if card else tmp
    box.mkdir(exist_ok=True)
    if keep_full:
        (tmp / FULL_DIR).mkdir()
    used, items = set(), []

    def fresh():
        while True:
            n = secrets.token_hex(12) + ".bin"
            if n not in used:
                used.add(n)
                return n

    meta = None
    if download or keep_full:
        b_ = brand or {}
        owner = (b_.get("studio") or b_.get("photographer") or "").strip()
        year = (re.findall(r"\b(\d{4})$", str(b_.get("date") or "")) or [str(date.today().year)])[0]
        meta = file_meta(owner, f"\u00a9 {year} {owner.rstrip('.')}. All rights reserved." if owner and b_.get("owns") is True
                         else "")
    progress(0, len(files))
    skipped = []
    zips = []
    zf, zsize = None, 0

    def seal_zip():
        nonlocal zf, zsize
        zf.close()
        zf = None
        parts, size = [], plain_zip.stat().st_size
        with open(plain_zip, "rb") as fz:
            while True:
                chunk = fz.read(ZIP_PART)
                if not chunk:
                    break
                n_ = fresh()
                (box / n_).write_bytes(linkfiles.seal_file(raw_key, n_, chunk))
                parts.append(n_)
        plain_zip.unlink()
        zips.append(dict(parts=parts, size=size))
        zsize = 0

    try:
        in_zip = zip_names([n_ if Path(str(n_)).suffix.lower() in JPEG_EXT else Path(str(n_)).stem + ".jpg"
                            for n_ in names])
        stamp = date.today().timetuple()[:3] + (12, 0, 0)
        for i, p in enumerate(files):
            orig = None
            try:
                if originals and download:
                    with (p() if callable(p) else open(p, "rb")) as fh_:
                        orig = fh_.read()
                    orig = orig if orig[:3] == b"\xff\xd8\xff" else None
                    out = clean_jpeg(io.BytesIO(orig) if orig else (p() if callable(p) else p), mark, full=True, meta=meta)
                else:
                    out = clean_jpeg(p() if callable(p) else p, mark, full=download or keep_full, meta=meta)
            except Exception:
                skipped.append(names[i])
                progress(i + 1, len(files))
                continue
            if orig:
                import arca
                try:
                    orig = arca.full_size_photo(orig, keep_gps)
                except ValueError:
                    orig = None
            if orig:
                out = out[:4] + (orig,) + out[5:]
            web, (w, h), thumb, (tw, th) = out[:4]
            f, t = fresh(), fresh()
            (box / f).write_bytes(linkfiles.seal_file(raw_key, f, web))
            (box / t).write_bytes(linkfiles.seal_file(raw_key, t, thumb))
            item = dict(f=f, t=t, w=w, h=h, tw=tw, th=th, n=names[i])
            if download:
                o = fresh()
                (box / o).write_bytes(linkfiles.seal_file(raw_key, o, out[4]))
                item.update(o=o, ow=out[5][0], oh=out[5][1], on=in_zip[i], os=len(out[4]))
                adds = len(out[4]) + 2 * len(in_zip[i].encode()) + 140
                if zf is not None and zsize + adds > ZIP_SPLIT:
                    seal_zip()
                if zf is None:
                    zf = zipfile.ZipFile(plain_zip, "w", zipfile.ZIP_STORED)
                zf.writestr(zipfile.ZipInfo(in_zip[i], stamp), out[4])
                zsize += adds
                item["z"] = len(zips)
            elif keep_full:
                o = fresh()
                (tmp / FULL_DIR / o).write_bytes(linkfiles.seal_file(raw_key, o, out[4]))
                item.update(o=o, ow=out[5][0], oh=out[5][1])
            items.append(item)
            del out
            progress(i + 1, len(files))
        if not items:
            raise ValueError("None of these files is a JPEG or PNG photo this can read: " + ", ".join(skipped[:5]))
        if zf is not None:
            seal_zip()
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    finally:
        if zf is not None:
            zf.close()
        plain_zip.unlink(missing_ok=True)
    brand = dict(brand or {})
    font = THEME_FONTS.get(((brand.get("theme") or {}).get("font")) or "")
    own = OWN_FONT() if ((brand.get("theme") or {}).get("font")) == "own" else (None, None)
    if (brand.get("theme") or {}).get("font") == "own":
        brand["theme"] = dict(brand["theme"], font="own" if own[0] else "classic", light=bool(own[0] and own[1]))
        if own[0]:
            import settings_io
            wr, wl = settings_io.own_font_weights(own[0], own[1])
            brand["theme"].update(wr=wr, **({"wl": wl} if wl else {}))
    manifest = dict(v=1, title=brand.pop("client", "") or "Your photos", items=items, picks=picks or {}, brand=brand)
    if download:
        base = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]+', "", manifest["title"]).strip() or "Photos"
        for j, z in enumerate(zips):
            z["name"] = base + (f"-part-{j + 1}-of-{len(zips)}" if len(zips) > 1 else "") + ".zip"
        manifest.update(dl=1, zips=zips)
    elif keep_full:
        manifest["pr"] = 1
    (box / "manifest.bin").write_bytes(linkfiles.seal_file(raw_key, "manifest.bin", json.dumps(manifest, separators=(",", ":")).encode()))
    if card:
        (tmp / CARD_PAGE).write_text(viewer_page(gid, gate=False, credit=bool(credit), card=True))
        (tmp / CARD_README).write_text(CARD_README_TEXT)
        if font:
            shutil.copyfile(ASSETS / "fonts" / font, box / THEME_FONT_FILE)
        if own[0]:
            (box / THEME_FONT_FILE).write_bytes(own[0])
            if own[1]:
                (box / THEME_FONT_LIGHT).write_bytes(own[1])
        shutil.rmtree(final, ignore_errors=True)
        tmp.rename(final)
        return Built(final, len(items), skipped)
    (tmp / "index.html").write_text(viewer_page(gid, gate=bool((picks or {}).get("post")), credit=bool(credit), cws=cws))
    (tmp / "sealed.php").write_bytes(host_script("sealed.php"))
    shutil.copyfile(ASSETS / "seen.php", tmp / "seen.php")
    shutil.copyfile(ASSETS / "picks.php", tmp / "picks.php")
    shutil.copyfile(ASSETS / "gate.php", tmp / "gate.php")
    shutil.copyfile(ASSETS / "orders.php", tmp / "orders.php")
    shutil.copyfile(ASSETS / "close.php", tmp / "close.php")
    import hashlib

    proof = hashlib.sha256(key_bytes(key)).hexdigest()[:32]
    (tmp / "seen-key.php").write_text("<?php exit; ?>\n" + hashlib.sha256(proof.encode()).hexdigest() + "\n")
    shutil.copyfile(ASSETS / "htaccess", tmp / ".htaccess")
    if font:
        shutil.copyfile(ASSETS / "fonts" / font, tmp / THEME_FONT_FILE)
    if own[0]:
        (tmp / THEME_FONT_FILE).write_bytes(own[0])
        if own[1]:
            (tmp / THEME_FONT_LIGHT).write_bytes(own[1])
    if download:
        (tmp / DL_MARK).write_text("1\n")
    was = online_mode(gid)
    if was is not None:
        (tmp / WAS_MARK).write_text(("download" if was else "proofing") + "\n")
    old = OUT_ROOT / f".{gid}.old"
    shutil.rmtree(old, ignore_errors=True)
    if final.exists():
        final.rename(old)
    tmp.rename(final)
    shutil.rmtree(old, ignore_errors=True)
    return Built(final, len(items), skipped)

def viewer_page(gid, gate, credit, cws="", card=False):

    page = (ASSETS / "viewer.html").read_text().replace("script-src 'sha256-';", VIEWER_POLICY, 1)
    extra = f' data-cws="{cws}"' if cws and cws != gid and GID_OK.match(cws) else ""
    page = page.replace('<html lang="en">', f'<html lang="en" data-gid="{gid}"{extra}>', 1)
    if card:
        page = page.replace('<html lang="en"', '<html lang="en" data-card="1"', 1)
    if gate:
        page = page.replace('<html lang="en"', '<html lang="en" data-gate="1"', 1)
    page = page.replace("<span hidden data-la-logo></span>", LA_LOGO, 1)
    if credit:
        page = page.replace("<span hidden data-credit></span>", CREDIT_HTML)
    return page

def page_cws(text):

    m = re.search(r'data-cws="([A-Za-z0-9_-]{6,64})"', (text or "")[:400])
    return m.group(1) if m else ""

def cw_id(g, gid):

    try:
        was = g["link_was"] if g is not None and "link_was" in g.keys() else ""
    except (KeyError, IndexError, TypeError):
        was = ""
    return was or gid

def redirect_page(to):

    if not is_link(to):
        raise ValueError("bad link id")
    page = (ASSETS / "redirect.html").read_text()
    return page.replace('data-to=""', f'data-to="{to}"', 1).replace(
        "script-src 'sha256-'", "script-src" + _script_hashes(page), 1).encode()

def is_download(gid):

    if not gid or GID_OK.match(gid) is None:
        return False
    if (OUT_ROOT / gid).is_dir():
        return (OUT_ROOT / gid / DL_MARK).is_file()
    return bool(remembered_mode(gid))

def is_print(gid):

    return (bool(gid) and GID_OK.match(gid) is not None and (OUT_ROOT / gid / FULL_DIR).is_dir()
            and not is_download(gid))

def online_print(gid):

    return bool(gid) and GID_OK.match(gid) is not None and online_is_current(gid) and is_print(gid)

def online_mode(gid):

    if not gid or not GID_OK.match(gid):
        return None
    if not (OUT_ROOT / gid).is_dir():
        return remembered_mode(gid)
    if online_is_current(gid):
        return is_download(gid)
    try:
        was = (OUT_ROOT / gid / WAS_MARK).read_text().strip()
    except OSError:
        return None
    return {"download": True, "proofing": False}.get(was)

def online_download(gid):

    return bool(online_mode(gid))

SYNC_MIN = 30
OLD_BUILD = "This gallery was built before {photos} changed. Build it again first."
HELD_WORDS = "Upload on hold"
_HAS_LIMITS = set()

def has_host():
    try:
        gallery_host()
        return True
    except Exception:
        return False

def gallery_host():
    import sys as _sys
    root = str(Path(__file__).resolve().parent.parent)
    if root not in _sys.path:
        _sys.path.insert(0, root)
    from vault import backends as VB, web as VW
    cfg = VW.config().get("gallery_host")
    if not cfg:
        raise RuntimeError("no web host configured")
    return host_files(VB.from_config(dict(cfg, public=True)))

_KNOWN_KEYS = {}

def know_key(folder, key):

    if folder and key:
        _KNOWN_KEYS[folder] = key

def folder_proof(folder):

    import hostfiles
    if not GID_OK.match(folder or ""):
        return None
    k = None
    if _CONNECT is not None:
        con = _CONNECT()
        try:
            r = con.execute("""SELECT g.key, g.ekey FROM galleries g JOIN sessions s ON s.id=g.session_id
                               WHERE s.gallery_id=?""", (folder,)).fetchone()
        finally:
            con.close()
        k = (r[1] or r[0]) if r else None
    k = k or _KNOWN_KEYS.get(folder)
    try:
        return hostfiles.proof_of(key_bytes(k)) if k else None
    except Exception:
        return None

def check_gallery():

    if _CONNECT is None:
        return None
    try:
        fp = host_fingerprint()
        con = _CONNECT()
        try:

            r = con.execute("""SELECT s.gallery_id, g.key, g.ekey FROM galleries g JOIN sessions s ON s.id=g.session_id
                               WHERE g.removed_at IS NULL AND g.upload_state='up' AND (g.host_fp IS NULL OR g.host_fp=?)
                               AND COALESCE(g.adopted_old, 0)=0
                               ORDER BY g.session_id DESC LIMIT 1""", (fp,)).fetchone()
        finally:
            con.close()
        return (r[0], key_bytes(r[2] or r[1])) if r and GID_OK.match(r[0] or "") else None
    except Exception:
        return None

def host_check_now():

    if _DB is None:
        return {}
    app, q, _x = _DB
    try:
        with app.app_context():
            r = q("SELECT value FROM settings WHERE key='gallery_host_caps'", one=True)
        caps = json.loads(r["value"]) if r and r["value"] else {}
        if caps.get("fp") != host_fingerprint():
            return {}
        return caps.get("now") or caps.get("setup") or {}
    except Exception:
        return {}

NO_WORD = ("A gallery goes online only with a passphrase the app made. Press New passphrase on the Gallery block, then "
           "build the gallery again.")
REDO_WORDS = ("This gallery needs a new passphrase before it can change. Galleries now always use one the app makes, and "
              "this one went online without it. It stays online and keeps working as it is meanwhile. Press Give it a "
              "new passphrase on its Gallery block: one click rebuilds and updates it, and drafts the message to the "
              "client.")
WORD_STALE = "the passphrase changed after the gallery was built: press Rebuild, then Upload"

S3_WORDS = ("Cloud storage (S3) no longer hosts galleries. Galleries already there stay online as they are. To put this "
            "one online, connect a web host in Settings, Online galleries: the app then moves your galleries there.")

def static_host():

    try:
        from vault import web as VW
        return (VW.config().get("gallery_host") or {}).get("type") == "s3"
    except Exception:
        return False

def flag_new_words(con):

    cols = [r_[1] for r_ in con.execute("PRAGMA table_info(galleries)")]
    scols = [r_[1] for r_ in con.execute("PRAGMA table_info(sessions)")]
    if "cw_redo" not in cols or "upload_state" not in cols or "gallery_codeword" not in scols:
        return 0
    off_ = " AND COALESCE(g.cw_off, 0) = 0" if "cw_off" in cols else ""
    gone_ = " AND g.removed_at IS NULL" if "removed_at" in cols else ""
    n = 0
    for sid_, word_ in con.execute("""SELECT g.session_id, s.gallery_codeword FROM galleries g JOIN sessions s ON s.id=g.session_id
                                      WHERE COALESCE(g.cw_redo, 0) = 0 AND g.upload_state IN ('up', 'uploading', 'awaiting')"""
                                   + gone_ + off_).fetchall():
        if not codeword_made(word_):
            con.execute("UPDATE galleries SET cw_redo=1 WHERE session_id=?", (sid_,))
            n += 1
    return n

META_SINCE = "2026-11-28"
META_NOTE = "These galleries' photos still carry location and camera serial numbers. Rebuild to remove them."
META_RECHECK, META_SCAN = "gallery_meta_scan", "2"

def photo_carries(data):

    import arca
    from PIL import Image
    meta = jpeg_metadata(data)
    if XMP_NS in meta and (b"GPS" in meta or b"SerialNumber" in meta):
        return True
    try:
        ex = Image.open(io.BytesIO(data)).getexif()
        sub = ex.get_ifd(0x8769)
        if 0x8825 in ex and ex.get_ifd(0x8825):
            return True
        return any(t in ex or t in sub for t in arca.EXIF_DROP + arca.EXIF_DROP_SUB if t != 0x8825)
    except Exception:
        return False

XMP_NS = b"http://ns.adobe.com/xap/1.0/"

def jpeg_metadata(data):

    import arca
    try:
        between = []
        segs, _picture = arca._jpeg_split(data, metadata_out=between)
    except Exception:
        return bytes(data)
    return b"\n".join(p_ for m_, p_ in segs + between if arca._is_metadata(m_))

def build_carries(gid, key):

    if not gid or not GID_OK.match(gid):
        return None
    folder = OUT_ROOT / gid
    try:
        def opened(name):
            return linkfiles.open_file(key_bytes(key), name, (folder / name).read_bytes())
        m = json.loads(opened("manifest.bin"))
        for it in m.get("items", []):
            o = str(it.get("o") or "")
            if re.fullmatch(r"[0-9a-f]{24}\.bin", o) and photo_carries(opened(o)):
                return True
        return False
    except Exception:
        return None

def check_built_metadata(con, deliver_on):

    cols = [r_[1] for r_ in con.execute("PRAGMA table_info(galleries)")]
    scols = [r_[1] for r_ in con.execute("PRAGMA table_info(sessions)")]
    if "meta_checked" not in cols or "delivery" not in scols:
        return 0
    if (con.execute("SELECT value FROM settings WHERE key=?", (META_RECHECK,)).fetchone() or [""])[0] != META_SCAN:

        con.execute("UPDATE galleries SET meta_checked=0, meta_carries=0 WHERE COALESCE(meta_trim, 0) = 0")
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (META_RECHECK, META_SCAN))
    n = 0
    rows = con.execute("""SELECT g.session_id, g.built_at, g.key, g.ekey, s.gallery_id FROM galleries g
                          JOIN sessions s ON s.id=g.session_id WHERE COALESCE(g.meta_trim, 0) = 0
                          AND COALESCE(g.meta_checked, 0) = 0 AND g.built_at IS NOT NULL
                          AND s.delivery IS NULL""").fetchall()
    for sid_, built_, key_, ekey_, gid_ in rows:
        carries = False
        if str(built_)[:10] >= META_SINCE and is_download(gid_):
            got = build_carries(gid_, ekey_ or key_)
            carries = bool(deliver_on) if got is None else got
        con.execute("UPDATE galleries SET meta_carries=?, meta_checked=1 WHERE session_id=?", (1 if carries else 0, sid_))
        n += 1 if carries else 0
    con.commit()
    return n

def off_flag(g):

    try:
        return bool(g and g["cw_off"])
    except (KeyError, IndexError):
        return False

def redo_flag(g):

    try:
        return bool(g and g["cw_redo"])
    except (KeyError, IndexError):
        return False

def arca_problem(gid):

    if _CONNECT is None or not GID_OK.match(gid or ""):
        return ""
    con = _CONNECT()
    try:
        r = con.execute("SELECT 1 FROM sessions s WHERE s.gallery_id=? AND s.delivery IS NOT NULL", (gid,)).fetchone()
    except Exception:
        return ""
    finally:
        con.close()
    return arca_rules.refusal("gallery") if r else ""

def word_problem(gid):

    if _CONNECT is None or not GID_OK.match(gid or ""):
        return ""
    con = _CONNECT()
    try:
        cols = [r_[1] for r_ in con.execute("PRAGMA table_info(galleries)")]
        r = con.execute("SELECT g.key, g.ekey, " + ("g.link_was" if "link_was" in cols else "''") + ", "
                        + ("g.cw_redo" if "cw_redo" in cols else "0") + ", "
                        + ("g.cw_fixed" if "cw_fixed" in cols else "''") + ", "
                        + ("g.cw_off" if "cw_off" in cols else "0") + """, s.gallery_codeword
                           FROM galleries g JOIN sessions s ON s.id=g.session_id WHERE s.gallery_id=?""", (gid,)).fetchone()
    except Exception:
        return ""
    finally:
        con.close()
    if r is None:
        return ""
    key, ekey, was, redo, fixed, off, word = r
    if off and not norm_codeword(word):
        return "" if (ekey or key) == key else WORD_STALE[0].upper() + WORD_STALE[1:] + "."
    if not codeword_made(word):
        if redo:
            return REDO_WORDS
        return NO_WORD if fixed == "word" or (ekey or "") not in ("", key) else ""
    if codeword_key_cached(key, was or gid, word) != (ekey or key):
        return REDO_WORDS if redo else WORD_STALE[0].upper() + WORD_STALE[1:] + "."
    return ""

def host_shared():

    return bool(host_check_now().get("proxy"))

def host_files(backend):

    import hostfiles
    if isinstance(backend, hostfiles.HostFiles):
        return backend
    return hostfiles.HostFiles(backend, folder_proof)

MIME = {".html": "text/html; charset=utf-8", ".php": "application/x-httpd-php", ".bin": "application/octet-stream",
        ".las": "application/octet-stream",
        ".txt": "text/plain", ".key": "text/plain", ".htaccess": "text/plain", ".woff2": "font/woff2"}

SUNSET_DAYS = 7

CLOSE_MAX_DAYS = 365

def sunset_days(days):

    return min(SUNSET_DAYS, max(min(2, max(1, int(days))), -(-int(days) // 4)))

EMAIL_OK = re.compile(r"[^\s\"'<>\\=;&?#%]{1,64}@[^\s\"'<>\\=;&?#%@]+\.[^\s\"'<>\\=;&?#%@]+")
CONTACT = lambda: ""

def contact_email():
    try:
        e = (CONTACT() or "").strip()
    except Exception:
        return ""
    return e if len(e) <= 254 and EMAIL_OK.fullmatch(e) else ""

ONCE_DAYS = 7
ONCE_GRACE_MIN = 60

def built_picks(gid, key):

    if not GID_OK.match(gid or ""):
        return {}
    try:
        m = json.loads(linkfiles.open_file(key_bytes(key), "manifest.bin", (OUT_ROOT / gid / "manifest.bin").read_bytes()))
    except Exception:
        return {}
    return m.get("picks") if isinstance(m.get("picks"), dict) else {}

def zip_pieces(gid, key):

    if not GID_OK.match(gid or ""):
        return []
    try:
        blob = (OUT_ROOT / gid / "manifest.bin").read_bytes()
        m = json.loads(linkfiles.open_file(key_bytes(key), "manifest.bin", blob))
    except Exception:
        return []
    names = [p for z in (m.get("zips") or []) if isinstance(z, dict) for p in (z.get("parts") or [])]
    return [n for n in names if isinstance(n, str) and re.fullmatch(r"[0-9a-f]{24}\.bin", n)]

class AdoptRefused(Exception):

    def __init__(self, why, screen=None):
        super().__init__(why)
        self.screen = screen

ADOPT_PROBE = "la-write-check-"

def adopt_link(link, base):

    from urllib.parse import parse_qs, urlsplit
    link = (link or "").strip()
    if not base or not base.startswith(("https://", "http://")):
        raise AdoptRefused("Galleries have no web address set up yet (Settings, Online galleries).")
    u, b = urlsplit(link), urlsplit(base)
    if u.scheme not in ("https", "http") or not u.netloc:
        raise AdoptRefused("That isn't a gallery link. Paste the whole link the client received.")

    def site(n):
        n = n.lower().split("@")[-1]
        return n[4:] if n.startswith("www.") else n
    bpath = b.path if b.path.endswith("/") else b.path + "/"
    rest = u.path[len(bpath):] if u.path.startswith(bpath) else None
    if site(u.netloc) != site(b.netloc) or rest is None:
        raise AdoptRefused(f"That link isn't on your web host ({base}), so the app can't manage it.")
    gid = rest.split("/", 1)[0]
    if not GID_OK.match(gid) or rest not in (gid, gid + "/", gid + "/index.html"):
        raise AdoptRefused("That link doesn't point at a gallery folder.")
    frag = parse_qs(u.fragment or "")
    if (frag.get("c") or [""])[0] == "1":
        raise AdoptRefused("That gallery asks for a passphrase, so its link alone doesn't open it. It can't be adopted.")
    key = (frag.get("k") or [""])[0]
    try:
        ok = len(key_bytes(key)) == 32 and re.fullmatch(r"[A-Za-z0-9_-]{43}", key)
    except Exception:
        ok = False
    if not ok:
        raise AdoptRefused("That link has no key: paste the whole link, including the part after #.")
    return gid, key

def open_any(key, blob, name):

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    try:
        return linkfiles.open_file(key_bytes(key), name, blob), "1.0"
    except Exception:
        pass
    return AESGCM(key_bytes(key)).decrypt(blob[:12], blob[12:], None), "pre-1.4"

def _raw_get(b, name, cap=None):

    import hostfiles
    return hostfiles.read_capped(b, name, cap or hostfiles.SMALL_MAX)

def adopt_manifest(backend, gid, key):

    import hostfiles
    b = hostfiles.unwrap(backend)
    blob = None
    for name in (hostfiles.name_for(hostfiles.proof_of(key_bytes(key)), "manifest.bin"), "manifest.bin"):
        blob = _raw_get(b, f"{gid}/{name}")
        if blob is not None:
            break
    if blob is None:

        try:
            sealed_ = any(n_.endswith(".bin") for n_ in b.list(f"{gid}/"))
        except Exception:
            sealed_ = False
        if sealed_:
            raise AdoptRefused("The key in that link doesn't open the gallery. Paste the whole link the client received.")
        raise AdoptRefused("That folder on your web host holds no gallery the app can read.")
    try:
        plain, fmt = open_any(key, blob, "manifest.bin")
        m = json.loads(plain)
    except Exception:
        raise AdoptRefused("The key in that link doesn't open the gallery. Paste the whole link the client received.")
    items = m.get("items") if isinstance(m, dict) else None
    good = re.compile(r"[0-9a-f]{24}\.bin")
    if not isinstance(items, list) or not items or not all(
            isinstance(it, dict) and good.fullmatch(str(it.get("f") or "")) and
            all(good.fullmatch(str(it[k_])) for k_ in ("t", "o") if it.get(k_)) for it in items):
        raise AdoptRefused("The gallery opened, but its list of photos isn't one the app can read.")
    return m, fmt

def adopt_write_check(backend, gid):

    import hostfiles
    b = hostfiles.unwrap(backend)
    name = f"{gid}/{ADOPT_PROBE}{secrets.token_hex(8)}.txt"
    body = b"Lumen Aureum checked it can write here. This file is removed straight away.\n"
    try:
        with b.session():
            try:
                b.put_stream(name, io.BytesIO(body), content_type="text/plain", cache_control="no-store")
                ok = _raw_get(b, name) == body
            finally:
                try:
                    if b.stat(name) is not None:
                        b.delete(name)
                except Exception:
                    pass
            gone = b.stat(name) is None
    except Exception as e:
        raise AdoptRefused("The app can't write to that gallery's folder with its own web host login ("
                           + errtext.words(e, 120) + "), so it can't look after it.")
    if not ok:
        raise AdoptRefused("The app wrote to that gallery's folder but couldn't read it back, so it can't look after it.")
    if not gone:
        raise AdoptRefused(f"The app could write to that gallery's folder but couldn't remove its check file "
                           f"({name.split('/', 1)[1]}). Remove it on your web host; the gallery was not adopted.")

def pulled_back(backend, gid, key, manifest):

    import hostfiles
    b = hostfiles.unwrap(backend)
    out, seen = [], set()
    for i, it in enumerate(manifest["items"]):
        nm = str(it.get("on") or it.get("n") or f"photo-{i + 1:02d}.jpg").rsplit("/", 1)[-1]
        nm = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]+', "", nm) or f"photo-{i + 1:02d}.jpg"
        while nm.lower() in seen:
            nm = re.sub(r"(\.[A-Za-z0-9]+)?$", f"-{i + 1}\\1", nm, count=1)
        seen.add(nm.lower())
        src = it.get("o") or it["f"]

        def opener(src=src):
            blob = _raw_get(b, f"{gid}/{src}", hostfiles.PHOTO_MAX)
            if blob is None:
                raise IOError(f"a photo of the gallery is missing on the web host ({src})")
            return io.BytesIO(open_any(key, blob, src)[0])
        out.append((nm, opener))
    return out

ADOPTED_LEFTOVERS = ("seen.key",)

def is_adopted(g):

    try:
        return bool(g is not None and "adopted" in g.keys() and g["adopted"])
    except (AttributeError, TypeError):
        return False

OLD_BUILD_WORDS = "Built by an earlier version, so previewing it here needs a rebuild. Your client's copy online isn't affected."

def adopted_old(g):

    return is_adopted(g) and bool(g["adopted_old"])

def adopted_leftovers(gid):

    import hostfiles
    import logging
    b = hostfiles.unwrap(gallery_host())
    for n in ADOPTED_LEFTOVERS:
        try:
            if b.stat(f"{gid}/{n}") is not None:
                b.delete(f"{gid}/{n}")
        except Exception:
            logging.getLogger(__name__).warning("adopted gallery %s: %s stays on the host", gid, n)

def gate_built(gid):

    try:
        return 'data-gate="1"' in (OUT_ROOT / gid / "index.html").read_text()[:400]
    except OSError:
        return False

def done_at(gid):

    import hostfiles
    raw = hostfiles.read_capped(gallery_host(), f"{gid}/done.txt", hostfiles.STATE_MAX)
    if raw is None:
        return None
    t = raw.decode(errors="replace").strip()
    return int(t) if t.isdigit() else None

SEEN_SKEW_DAYS = 2

def checked_seen_day(stamp, floor=None, today=None):

    from datetime import datetime as _dt
    today = today or date.today()
    try:
        host_day = _dt.fromisoformat(str(stamp).strip().replace("Z", "+00:00")).astimezone().date()
    except (ValueError, TypeError, OverflowError):
        host_day = None
    low = None
    if floor:
        try:
            low = date.fromisoformat(str(floor)[:10])
        except ValueError:
            low = None
    low = min(low, today) if low else None
    if host_day is None:
        return today.isoformat(), today.isoformat(), False
    visit = min(max(host_day, low) if low else host_day, today)
    recent = max(today - timedelta(days=SEEN_SKEW_DAYS), low) if low else today - timedelta(days=SEEN_SKEW_DAYS)
    believed = host_day == visit and host_day >= recent
    return visit.isoformat(), (host_day if believed else today).isoformat(), believed

def checked_done_at(t, floor=None, now=None):

    if not t:
        return None
    now = time.time() if now is None else now
    if t > now + 300:
        return None
    if floor:
        try:
            if t < day_close(date.fromisoformat(str(floor)[:10]) - timedelta(days=1)):
                return None
        except ValueError:
            pass
    return t

def sweep_plain_leftovers():

    import logging
    if any((j or {}).get("state") == "running" for j in list(JOBS.values())):
        return 0
    gone = 0
    for p_ in list(OUT_ROOT.glob(".*.zip")) + list(OUT_ROOT.glob(".*.building")):
        try:
            if p_.is_dir() and not p_.is_symlink():
                shutil.rmtree(p_)
            else:
                p_.unlink()
            gone += 1
        except OSError as e:
            logging.getLogger(__name__).warning("gallery: couldn't remove a leftover build file: %s", e)
    return gone

def day_close(day):

    from datetime import datetime, time as _t
    d = date.fromisoformat(str(day)[:10])
    return int(datetime.combine(d + timedelta(days=1), _t.min).astimezone().timestamp()) - 1

def studio_zone():

    z = os.environ.get("TZ", "")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){0,2}", z):
        return ""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(z).key
    except Exception:
        return ""

def has_word(gid):

    if _CONNECT is None or not GID_OK.match(gid or ""):
        return None
    try:
        con = _CONNECT()
        try:
            r = con.execute("""SELECT g.key, g.ekey FROM galleries g JOIN sessions s ON s.id=g.session_id
                               WHERE s.gallery_id=?""", (gid,)).fetchone()
        finally:
            con.close()
    except Exception:
        return None
    return None if r is None else bool(r[1]) and r[1] != r[0]

GEN_OK = re.compile(r"[0-9a-f]{16}")

def close_gen(gid):

    if _CONNECT is None or not GID_OK.match(gid or ""):
        return ""
    try:
        con = _CONNECT()
        try:
            r = con.execute("""SELECT g.close_gen FROM galleries g JOIN sessions s ON s.id=g.session_id
                               WHERE s.gallery_id=?""", (gid,)).fetchone()
        finally:
            con.close()
    except Exception:
        return ""
    return r[0] if r and r[0] and GEN_OK.fullmatch(r[0]) else ""

def new_gen():
    return secrets.token_hex(8)

def limits_flags(gid):

    w = has_word(gid)
    out = "codeword=0\n" if w is False else "codeword=1\n" if w else ""
    return out + ("shared=1\n" if host_shared() else "")

def put_limits(gid, days, unopened_until, host=None, until=None, once=None, gen=None):

    import io
    if not GID_OK.match(gid):
        raise ValueError("bad gallery id")
    unopened_until = date.fromisoformat(str(unopened_until)[:10]).isoformat()
    body = (f"days={int(days)}\nunopened_until={unopened_until}\nunopened_ts={day_close(unopened_until)}\n"
            f"warn_days={sunset_days(days)}\n")
    if studio_zone():
        body += f'tz="{studio_zone()}"\n'
    if until:
        until = date.fromisoformat(str(until)[:10]).isoformat()
        body += f"until={until}\nuntil_ts={day_close(until)}\n"
    once = [n for n in (once or []) if re.fullmatch(r"[0-9a-f]{24}\.bin", n)]
    if once:
        body += f"once={','.join(once)}\n"
    if contact_email():
        body += f'contact="{contact_email()}"\n'
    host = host or gallery_host()
    try:

        if "async function keyProof" in (OUT_ROOT / gid / "index.html").read_text():
            body += "proof=1\n"
    except OSError:

        if _limits_had_proof(host, gid) or _page_set_known(gid):
            body += "proof=1\n"
    body += limits_flags(gid)
    gen = close_gen(gid) if gen is None else gen
    if gen and GEN_OK.fullmatch(gen):
        body += f"gen={gen}\n"
    body = body.encode()
    host.put_stream(f"{gid}/limits.txt", io.BytesIO(body), content_type="text/plain")

def _limits_had_proof(host, gid):

    import hostfiles
    try:
        raw = hostfiles.read_capped(host, f"{gid}/limits.txt", hostfiles.STATE_MAX)
    except Exception:
        return False
    return bool(raw) and "proof=1" in hostfiles.state_bytes(raw).decode("utf-8", "replace").split()

def _page_set_known(gid):

    if _CONNECT is None or not GID_OK.match(gid or ""):
        return False
    try:
        con = _CONNECT()
        try:
            r = con.execute("""SELECT g.page_set FROM galleries g JOIN sessions s ON s.id=g.session_id
                               WHERE s.gallery_id=?""", (gid,)).fetchone()
        finally:
            con.close()
    except Exception:
        return False
    return bool(r and r[0])

CACHE_FRESH = "no-cache"
CACHE_FOREVER = "public, max-age=31536000, immutable"

def cache_for(name):
    if name in ("index.html", "manifest.bin"):
        return CACHE_FRESH
    if re.fullmatch(r"[0-9a-f]{24}\.bin", name):
        return CACHE_FOREVER
    return CACHE_FRESH

def upload_gallery(gid, days=None, unopened_until=None, progress=lambda done, total: None, until=None, once=None,
                   gen=None):

    if not GID_OK.match(gid):
        raise ValueError("bad gallery id")

    why = arca_problem(gid) or word_problem(gid) or (S3_WORDS if static_host() else "")
    if why:
        raise RuntimeError(why)
    host = gallery_host()
    refresh_page(gid)
    built = [p for p in (OUT_ROOT / gid).iterdir() if p.is_file() and p.name not in (ONLINE_MARK, DL_MARK, WAS_MARK)
             and not p.name.endswith(".tmp")]
    built += [OUT_ROOT / gid / n for n in HOST_SCRIPTS if not (OUT_ROOT / gid / n).is_file()]
    files = sorted(built, key=upload_order)
    scripts = [p for p in files if p.name in HOST_SCRIPTS]
    with host.session():
        import hostfiles
        hostfiles.guard_base(host)
        sweep_parts(gid, host)
        progress(0, len(files))
        for i, p in enumerate(files):
            if days is not None and i == len(scripts):
                put_limits(gid, days, unopened_until, host=host, until=until, once=once, gen=gen)

            if p.name == "index.html":
                put_offer(gid, host)
            with (io.BytesIO(host_script(p.name)) if p.name in HOST_SCRIPTS else open(p, "rb")) as f:
                host.put_stream(f"{gid}/{p.name}", f, content_type=MIME.get(p.suffix or p.name), cache_control=cache_for(p.name))
            progress(i + 1, len(files))
        put_redirect(gid, host)
    return len(files) + (1 if days is not None else 0)

def sweep_parts(gid, host, **kw):

    try:
        host.sweep_parts(f"{gid}/", **kw)
    except Exception:
        import logging
        logging.getLogger(__name__).warning("gallery %s: pieces of an interrupted upload could not be removed", gid,
                                            exc_info=True)

HOST_SCRIPTS = ("sealed.php", "gate.php", "picks.php", "seen.php", "orders.php", "close.php", ".htaccess")

def host_script(name):

    if name not in HOST_SCRIPTS:
        raise KeyError(name)
    return asset(name) if name == "sealed.php" else (ASSETS / name.lstrip(".")).read_bytes()

def refresh_page(gid):

    p = OUT_ROOT / gid / "index.html"
    try:
        text = p.read_text(errors="replace")
    except OSError:
        return False
    credit = 'id="la"' in text
    if current_page(text) and (not credit or CREDIT_HTML in text):
        return False
    new = viewer_page(gid, gate='data-gate="1"' in text[:400], credit=credit, cws=page_cws(text))
    tmp = p.with_name("index.html.tmp")
    tmp.write_text(new)
    os.replace(tmp, p)
    return True

def upload_order(p):

    n = p.name if hasattr(p, "name") else str(p)
    return (n != "sealed.php", n not in HOST_SCRIPTS, n == "index.html", n == "manifest.bin", n)

ONLINE_MARK = ".online"

def mark_online(gid):
    if GID_OK.match(gid) and (OUT_ROOT / gid).is_dir():
        (OUT_ROOT / gid / ONLINE_MARK).write_text(date.today().isoformat() + "\n")
        remember_mode(gid, is_download(gid))

MODES_KEY = "gallery_modes"

def _in_app():

    try:
        from flask import has_app_context
        return _DB is not None and has_app_context()
    except Exception:
        return False

def _modes(con=None):
    try:
        if con is None and _in_app():
            r = _DB[1]("SELECT value FROM settings WHERE key=?", (MODES_KEY,), one=True)
            return json.loads(r["value"]) if r and r["value"] else {}
        own_ = con is None
        if own_:
            if _CONNECT is None:
                return {}
            con = _CONNECT()
        try:
            r = con.execute("SELECT value FROM settings WHERE key=?", (MODES_KEY,)).fetchone()
            return json.loads(r[0]) if r and r[0] else {}
        finally:
            if own_:
                con.close()
    except Exception:
        return {}

def remember_mode(gid, download, con=None):

    if not GID_OK.match(gid or ""):
        return
    sql_ = "INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
    want_ = "download" if download else "proofing"
    try:
        if con is None and _in_app():
            m_ = _modes()
            if m_.get(gid) != want_:
                m_[gid] = want_
                _DB[2](sql_, (MODES_KEY, json.dumps(m_, sort_keys=True)))
            return
        own_ = con is None
        if own_:
            if _CONNECT is None:
                return
            con = _CONNECT()
        try:
            m_ = _modes(con)
            if m_.get(gid) != want_:
                m_[gid] = want_
                con.execute(sql_, (MODES_KEY, json.dumps(m_, sort_keys=True)))
                con.commit()
        finally:
            if own_:
                con.close()
    except Exception:
        import logging
        logging.getLogger(__name__).exception("gallery: keeping the gallery's kind")

def remembered_mode(gid):

    return {"download": True, "proofing": False}.get(_modes().get(gid or ""))

def remember_present_modes(con):

    if not OUT_ROOT.is_dir():
        return
    for r_ in con.execute("SELECT s.gallery_id FROM galleries g JOIN sessions s ON s.id=g.session_id "
                          "WHERE s.gallery_id IS NOT NULL").fetchall():
        gid = r_[0]
        if gid and GID_OK.match(gid) and online_is_current(gid):
            remember_mode(gid, is_download(gid), con)

def online_is_current(gid):

    if GID_OK.match(gid or "") and not (OUT_ROOT / gid).is_dir() and remembered_mode(gid) is not None:
        return True
    return (OUT_ROOT / gid / ONLINE_MARK).is_file()

_SIZES = {}
FP_KIND = "2."
_SEALED_BRAND = {}
_COVERS = {}

def folder_sizes(gid):

    if not GID_OK.match(gid or ""):
        return 0, 0
    d = OUT_ROOT / gid
    try:
        at = d.stat().st_mtime_ns
    except OSError:
        return 0, 0
    hit = _SIZES.get(gid)
    if hit and hit[0] == at:
        return hit[1]
    here = up = 0
    try:
        with os.scandir(d) as it:
            for e in it:
                if not e.is_file(follow_symlinks=False):
                    continue
                n = e.stat(follow_symlinks=False).st_size
                here += n
                if e.name not in (ONLINE_MARK, DL_MARK, WAS_MARK) and not e.name.endswith(".tmp"):
                    up += n
        if (d / FULL_DIR).is_dir():
            with os.scandir(d / FULL_DIR) as it:
                here += sum(e.stat(follow_symlinks=False).st_size for e in it if e.is_file(follow_symlinks=False))
    except OSError:
        return 0, 0
    _SIZES[gid] = (at, (here, up))
    return here, up

def cover_name(gid, key):

    m_ = OUT_ROOT / gid / "manifest.bin"
    at = m_.stat().st_mtime_ns
    hit = _COVERS.get(gid)
    if hit and hit[0] == at:
        return hit[1]
    plain, _ = open_any(key, m_.read_bytes(), "manifest.bin")
    items = (json.loads(plain) or {}).get("items") or []
    name = str((items[0] if items and isinstance(items[0], dict) else {}).get("t") or "")
    name = name if re.fullmatch(r"[0-9a-f]{24}\.bin", name) else ""
    _COVERS[gid] = (at, name)
    return name

HOST_KEEPS = {"limits.txt", "seen.txt", "picks.las", "draft.las", ".htaccess", "once.txt", "done.txt", "closed.txt", "offer.bin",
              "offer-kid.php",
              "picks.bin", "draft.bin"}
PICKS_FILE, DRAFT_FILE = "picks.las", "draft.las"
PURPOSE_OF = {PICKS_FILE: "picks", DRAFT_FILE: "draft"}

DEVICE_FILE = re.compile(r"(picks|draft)-([0-9a-f]{16})\.las")

def purpose_of(name):

    m = DEVICE_FILE.fullmatch(name or "")
    return m.group(1) if m else PURPOSE_OF.get(name)

def device_of(name):

    m = DEVICE_FILE.fullmatch(name or "")
    return m.group(2) if m else ""

def item_link(gid, name):

    d = device_of(name)
    return f"{gid}/{d}" if d else gid

def prune_host(gid):

    import logging
    if not GID_OK.match(gid):
        raise ValueError("bad gallery id")
    host = gallery_host()
    have = {p.name for p in (OUT_ROOT / gid).iterdir() if p.is_file()}
    gone, skipped = 0, []
    with host.session():
        for n in host.list(f"{gid}/"):
            base = n.rsplit("/", 1)[-1]
            if base in have or base in HOST_KEEPS:
                continue
            if re.fullmatch(r"[0-9a-f]{24}\.bin", base) or base in (THEME_FONT_FILE, THEME_FONT_LIGHT):
                try:
                    host.delete(n)
                    gone += 1
                except Exception as e:
                    logging.getLogger(__name__).warning("gallery prune: skipped %s: %s", n, e)
                    skipped.append(base)
    return gone, skipped

def seen_at(gid):

    import hostfiles
    raw = hostfiles.read_capped(gallery_host(), f"{gid}/seen.txt", hostfiles.STATE_MAX)
    return (raw.decode(errors="replace").strip() or None) if raw is not None else None

def picks_blob(gid, name=PICKS_FILE, key=None):

    blob = _read(gallery_host(), f"{gid}/{name}", PICKS_MAX, quiet=True)
    if blob is None:
        return None
    keep_host_copy(gid, name, blob, key)
    return blob

KEPT_ROOT = OUT_ROOT.parent / (OUT_ROOT.name + "-kept")

def keep_host_copy(gid, name, blob, key=None):

    if not (GID_OK.match(gid or "") and purpose_of(name) and blob and len(blob) <= PICKS_MAX):
        return
    try:
        d = KEPT_ROOT / gid
        d.mkdir(parents=True, exist_ok=True)
        p = d / name
        if key is not None and p.is_file():
            had = p.read_bytes()
            if had != blob and newest(key, name, gid, blob, had) is had:
                return
        if not p.is_file() or p.read_bytes() != blob:
            tmp = d / (name + ".tmp")
            tmp.write_bytes(blob)
            os.replace(tmp, p)
    except OSError:
        pass

def newest(key, name, gid, *blobs):

    best, t_best = None, None
    for b in blobs:
        if not b or len(b) > PICKS_MAX:
            continue
        t = sealed_at(b, key, name, gid)
        if t is not None and (t_best is None or t > t_best):
            best, t_best = b, t
    if best is not None:
        return best
    return next((b for b in blobs if b and len(b) <= PICKS_MAX), None)

def kept_copy(gid, name):
    try:
        return (KEPT_ROOT / gid / name).read_bytes() if GID_OK.match(gid or "") else None
    except OSError:
        return None

def kept_device_names(gid):

    try:
        return sorted(p_.name for p_ in (KEPT_ROOT / gid).iterdir() if DEVICE_FILE.fullmatch(p_.name)) \
            if GID_OK.match(gid or "") else []
    except OSError:
        return []

DEVICE_FILES_MAX = 64

def device_files(host, gid, key):

    if not (GID_OK.match(gid or "") and key and hasattr(host, "host_name")):
        return {}
    out = {}
    names = sorted(n for n in host.list(f"{gid}/") if re.fullmatch(r"[0-9a-f]{24}\.las", n.rsplit("/", 1)[-1]))
    if len(names) > DEVICE_FILES_MAX:
        import logging
        logging.getLogger(__name__).warning("gallery %s: %d picks files on the web host, the first %d are read", gid, len(names),
                    DEVICE_FILES_MAX)
    for n in names[:DEVICE_FILES_MAX]:
        blob = _read(host, n, PICKS_MAX, quiet=True)
        if not blob or len(blob) > PICKS_MAX:
            continue
        for purpose in ("picks", "draft"):
            try:
                d = _open_sealed(blob, key, purpose, gid).get("d")
            except Exception:
                continue
            name = f"{purpose}-{d}.las" if isinstance(d, str) else ""
            if DEVICE_FILE.fullmatch(name) and host.host_name(f"{gid}/{name}") == n:
                out[name] = blob
            break
    return out

def device_copies(gid, key, purpose, host=None, found=None):

    if found is None:
        found = device_files(host or gallery_host(), gid, key)
    names = {n_ for n_ in found if purpose_of(n_) == purpose} | {n_ for n_ in kept_device_names(gid) if purpose_of(n_) == purpose}
    out = {}
    for name in sorted(names):
        here = found.get(name)
        if here:
            keep_host_copy(gid, name, here, key)
        best = newest(key, name, gid, here, kept_copy(gid, name))
        if best:
            out[name] = best
    return out

def files_hash(files):

    import hashlib as _h
    if set(files) <= {PICKS_FILE}:
        return _h.sha256(files[PICKS_FILE]).hexdigest() if files else ""
    h = _h.sha256()
    for name in sorted(files):
        h.update(name.encode() + b"\0" + _h.sha256(files[name]).digest())
    return h.hexdigest()

IGNORED_DEVICES = "ignored-devices.json"

def ignored_devices(gid):

    try:
        v = json.loads((KEPT_ROOT / gid / IGNORED_DEVICES).read_text()) if GID_OK.match(gid or "") else []
    except (OSError, ValueError):
        return set()
    return {d for d in v if isinstance(d, str) and re.fullmatch(r"[0-9a-f]{16}", d)} if isinstance(v, list) else set()

def set_ignored_devices(gid, devices):
    if not GID_OK.match(gid or ""):
        raise ValueError("bad gallery id")
    d = KEPT_ROOT / gid
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (IGNORED_DEVICES + ".tmp")
    tmp.write_text(json.dumps(sorted(devices)))
    tmp.replace(d / IGNORED_DEVICES)

RP_MAX = 128
NOTE_MAX = 420

def _sealed_files(files, key, gid, purpose, ignore=True):

    import items
    datas = {}
    skip = ignored_devices(gid)
    for name in sorted(files):
        if ignore and device_of(name) and device_of(name) in skip:
            continue
        try:
            datas[name] = _open_sealed(files[name], key, purpose, gid)
        except Exception:
            continue
    claims = {}
    for name, d in datas.items():
        if device_of(name) and device_of(name) not in skip and isinstance(d.get("rp"), list):
            for v in d["rp"][-RP_MAX:]:
                if isinstance(v, str):
                    claims.setdefault(v, set()).add(device_of(name))
    for name in list(datas):
        if claims.get(items.item_of(datas[name]), set()) - {device_of(name)}:
            del datas[name]
    return datas

def _index(p_):

    try:
        i = int(p_.get("i", 0))
    except (TypeError, ValueError, OverflowError):
        return 0
    return i if 0 <= i < 1_000_000 else 0

def merge_lists(lists):

    by = {}
    for lst in lists:
        for p_ in lst[:PICKS_MAX_ENTRIES]:
            if not isinstance(p_, dict) or not (p_.get("r") or p_.get("m") or p_.get("v")):
                continue
            i = _index(p_)
            name = str(p_.get("name") or "")[:200]
            k = p_.get("k") if isinstance(p_.get("k"), str) and p_.get("k") else name or f"#{i}"
            e = by.setdefault(k[:240], dict(name=name, i=i, r=False, m=False, v=False, notes=[]))
            if p_.get("r"):
                e["r"] = True

                for note in (n_.strip() for n_ in str(p_.get("note") or "").strip()[:NOTE_MAX].split(" / ")):
                    if note and note not in e["notes"]:
                        e["notes"].append(note)
            e["m"] = e["m"] or bool(p_.get("m"))
            e["v"] = e["v"] or bool(p_.get("v"))
    return [dict(name=e["name"], i=e["i"], r=e["r"], note=" / ".join(e["notes"])[:NOTE_MAX], m=e["m"] and not e["v"], v=e["v"])
            for e in sorted(by.values(), key=lambda e_: e_["i"])]

def merged_picks(files, key, gid):

    datas = _sealed_files(files, key, gid, "picks")
    if not datas:
        return None, 0
    return _shape(dict(picks=merge_lists([d["picks"] for d in datas.values()]))), len(datas)

def _said(p_):
    return ", ".join(w for f, w in (("v", "don't show"), ("r", "retouch"), ("m", "suggested")) if p_.get(f))

def device_summary(files, key, gid):

    skip = ignored_devices(gid)
    out = []
    for name, d in sorted(_sealed_files(files, key, gid, "picks", ignore=False).items()):
        lst = [p_ for p_ in (d.get("picks") or [])[:PICKS_MAX_ENTRIES] if isinstance(p_, dict)]
        out.append(dict(device=device_of(name), retouch=sum(1 for p_ in lst if p_.get("r")),
                        suggest=sum(1 for p_ in lst if p_.get("m")), veto=sum(1 for p_ in lst if p_.get("v")),
                        vetoed=[str(p_.get("name") or "")[:200] for p_ in lst if p_.get("v")],
                        at=at_time(d.get("at")), ignored=device_of(name) in skip))
    return sorted(out, key=lambda e: -e["at"])

def disagreements(files, key, gid):

    skip = ignored_devices(gid)
    by = {}
    for name, d in sorted(_sealed_files(files, key, gid, "picks", ignore=False).items()):
        dev = device_of(name)
        for p_ in (d.get("picks") or [])[:PICKS_MAX_ENTRIES]:
            if not isinstance(p_, dict) or not (p_.get("r") or p_.get("m") or p_.get("v")):
                continue
            pname = str(p_.get("name") or "")[:200]
            k = p_.get("k") if isinstance(p_.get("k"), str) and p_.get("k") else pname
            e = by.setdefault(k[:240], dict(name=pname, said=[], no=False, yes=False))
            e["said"].append((dev, _said(p_), dev in skip))
            e["no"] = e["no"] or bool(p_.get("v"))
            e["yes"] = e["yes"] or bool(p_.get("r") or p_.get("m"))
    return [dict(name=e["name"], said=e["said"]) for e in by.values()
            if e["no"] and e["yes"] and len({s_[0] for s_ in e["said"]}) > 1]

DEVICES_BLOCK = """<p class="ui-muted">Anyone with the gallery link can send picks from their own device. If any
device says "don't show", the photo isn't shown. If devices disagree, ask the client which they mean.</p>
{% if dis %}<p><strong>Devices disagree on {{ dis|length }} photo{{ '' if dis|length == 1 else 's' }}:</strong></p>
<ul class="ui-list">{% for e in dis %}<li>{{ e.name }}: {% for dv, words, ign in e.said %}device {{ dv[:8] or 'from an
earlier page' }} said {{ words }}{% if ign %} (ignored){% endif %}{{ '; ' if not loop.last }}{% endfor %}</li>{% endfor %}</ul>{% endif %}
<ul class="ui-list">{% for r in rows %}<li><span{% if r.ignored %} class="ui-muted"{% endif %}>Device {{ r.device[:8] }}:
{{ r.retouch }} to retouch, {{ r.suggest }} suggested, {{ r.veto }} not to show{% if r.day %}, last sent {{ r.day }}{% endif %}
{% if r.ignored %}(ignored){% endif %}</span>{% if r.ignored and r.vetoed %}<br>It said not to show: {{ r.vetoed|join(', ') }}{% endif %}
<form method="post" action="{{ post }}" class="ui-form-row" style="display:inline"><input type="hidden" name="device"
value="{{ r.device }}"><input type="hidden" name="act" value="{{ 'count' if r.ignored else 'ignore' }}"><button
class="ui-btn ui-btn-quiet">{{ 'Count again' if r.ignored else 'Ignore this device' }}</button></form></li>{% endfor %}</ul>"""

def sent_picks(gid, key, host=None):

    host = host or gallery_host()
    out = {n_: b_ for n_, b_ in device_files(host, gid, key).items() if purpose_of(n_) == "picks"}
    legacy = _read(host, f"{gid}/{PICKS_FILE}")
    if legacy and len(legacy) <= PICKS_MAX:
        out[PICKS_FILE] = legacy
    return out

def earlier_host_cfgs(cfg=None):

    if cfg is None:
        from vault import web as VW
        cfg = VW.config()
    cur = cfg.get("gallery_host")
    out = []
    for h in list(cfg.get("gallery_hosts_prev") or []) + [cfg.get("gallery_host_prev")]:
        if not isinstance(h, dict) or not h.get("type"):
            continue
        if cur and host_identity(h) == host_identity(cur):
            continue
        if any(host_identity(h) == host_identity(o) for o in out):
            continue
        out.append(h)
    return out

def _put_earlier(cfg, hosts):
    cfg.pop("gallery_host_prev", None)
    if hosts:
        cfg["gallery_hosts_prev"] = hosts
    else:
        cfg.pop("gallery_hosts_prev", None)

def folder_names(host_cfg, base_url):

    from urllib.parse import urlsplit
    h_ = host_cfg or {}
    where = {"sftp": h_.get("root"), "local": h_.get("path"), "s3": h_.get("prefix")}.get(h_.get("type")) or ""
    out = [s_ for s_ in urlsplit((base_url or "").strip()).path.split("/") if s_][-1:]
    out += [s_ for s_ in str(where).replace("\\", "/").split("/") if s_][-1:]
    return out

def studio_page_clash(host_cfg, base_url, in_use=()):

    from plugins.studio_page import reserved_folder
    keep = {n_.lower() for n_ in in_use}
    for n_ in folder_names(host_cfg, base_url):
        if reserved_folder(n_) and n_.lower() not in keep:
            return (f"The galleries' folder can't be called {n_}/: the studio page uses that name for its own files. "
                    "Choose another name for the folder and its web address, such as g/.")
    return None

WEB_TOP_NAMES = frozenset({"public_html", "www", "htdocs", "html", "httpdocs", "wwwroot", "web", "public", "site",
                           "webroot", "www_root", "web_root"})
SITE_TOP_WORDS = "That is the top of your website. Galleries are safer in a folder of their own, like /g/."
SITE_TOP_HELP = ("Website builders, and redesigns of a website, can delete folders they don't recognize, galleries "
                 "included. Lumen Aureum also publishes your studio page in the folder above your galleries, so "
                 "galleries at the top leave it no room. You can still save it this way.")

def folder_address_mismatch(host_cfg, base_url):

    from urllib.parse import urlsplit
    h_ = host_cfg or {}
    if h_.get("type") != "sftp":
        return None
    base = (base_url or "").strip()
    path = [s_ for s_ in urlsplit(base if "//" in base else "https://" + base).path.split("/") if s_] if base else []
    where = str(h_.get("root") or "").replace("\\", "/").strip().rstrip("/")
    segs = [s_ for s_ in where.split("/") if s_ and s_ != "."]
    if not path or not segs:
        return None
    last = segs[-1].lower()
    if last not in WEB_TOP_NAMES and "." not in last.strip("."):
        return None
    sub = "/".join(path)
    return (f"The folder is the top of your website ({where}), but the web address ends in /{sub}/, so the galleries "
            f"would be written where that address doesn't reach. Set the folder to {where}/{sub} to match.")

def at_site_top(host_cfg, base_url):

    from urllib.parse import urlsplit
    base = (base_url or "").strip()
    if base and not [s_ for s_ in urlsplit(base if "//" in base else "https://" + base).path.split("/") if s_]:
        return True
    h_ = host_cfg or {}
    t = h_.get("type")
    if t not in ("sftp", "local"):
        return False
    where = str(h_.get("root") if t == "sftp" else h_.get("path") or "").replace("\\", "/").strip()
    segs = [s_ for s_ in where.split("/") if s_ and s_ != "."]
    if not segs or segs == ["~"]:
        return t == "sftp" or where.startswith("/")
    last = segs[-1].lower()
    return last in WEB_TOP_NAMES or (t == "sftp" and "." in last.strip("."))

def setup_host(cfg, new):

    was = cfg.get("gallery_host") or cfg.get("gallery_host_off")
    cfg.pop("gallery_host", None)
    hosts = earlier_host_cfgs(cfg)
    if was and host_identity(was) != host_identity(new):
        hosts = [h for h in hosts if host_identity(h) != host_identity(was)] + [was]
    _put_earlier(cfg, [h for h in hosts if host_identity(h) != host_identity(new)])
    cfg["gallery_host"] = new
    cfg.pop("gallery_host_off", None)

def setup_off(cfg):

    if cfg.get("gallery_host"):
        cfg["gallery_host_off"] = cfg.pop("gallery_host")
    _put_earlier(cfg, earlier_host_cfgs(cfg))

def host_cfg_for(fp, cfg=None):

    if not fp:
        return None
    if cfg is None:
        from vault import web as VW
        cfg = VW.config()
    for h in [cfg.get("gallery_host"), cfg.get("gallery_host_off")] + earlier_host_cfgs(cfg):
        if h and fingerprint_of(h) == fp:
            return h
    return None

def host_label(cfg):

    cfg = dict(cfg or {})
    t = cfg.get("type")
    if t == "sftp":
        port = str(cfg.get("port") or 22)
        return str(cfg.get("host") or "an SFTP server").strip() + ("" if port == "22" else f":{port}")
    if t == "s3":
        ep = re.sub(r"^https?://", "", str(cfg.get("endpoint") or "").strip()).rstrip("/")
        return f"the bucket {str(cfg.get('bucket') or '').strip()}" + (f" at {ep}" if ep else "")
    if t == "local":
        return "a folder on this computer (" + (os.path.basename(str(cfg.get("path") or "").rstrip("/")) or "/") + ")"
    return t or "a web host"

UNREACHED_START = "Couldn't reach your web host"

def unreached_words(host):
    return (f"{UNREACHED_START} ({host}), so the gallery isn't online yet. Is your internet down? Press Upload again"
            " once it's back." if host else
            f"{UNREACHED_START}, so the gallery isn't online yet. Is your internet down? Press Upload again once it's back.")

def unreached(e):

    import errno as _errno
    import socket as _socket
    if isinstance(e, (ConnectionError, TimeoutError, _socket.timeout, _socket.gaierror)):
        return True
    if type(e).__name__ in ("NoValidConnectionsError", "ConnectTimeout", "ConnectTimeoutError", "NewConnectionError"):
        return True
    if isinstance(e, OSError) and e.errno in (_errno.ENETUNREACH, _errno.EHOSTUNREACH, _errno.ECONNREFUSED,
                                              _errno.ETIMEDOUT, _errno.EHOSTDOWN, _errno.ENETDOWN):
        return True
    return "Unable to connect to port" in str(e)

HOST_START = "Your web host "
HOST_FULL = HOST_START + ("didn't keep all of the files, so it is probably out of space. Free some space there, then press "
                          "Upload again.")
HOST_KEY = HOST_START + ("answered with a different key than the one you trusted, so nothing was sent. Ask your web host whether "
                         "its key changed. If it did, trust the new one in Settings, Online galleries.")
HOST_SIGN_IN = HOST_START + ("refused the sign-in. Check the user name and the password or key in Settings, Online galleries, "
                             "then press Upload again.")
HOST_ANSWER = HOST_START + ("stopped answering before the upload was finished. Press Upload again in a few minutes. If it "
                            "happens again, ask your web host.")

def upload_problem(e, host=""):

    import errno as _errno
    from vault.backends import NotStored, PasswordMissing
    kind = type(e).__name__
    if unreached(e):
        return unreached_words(host)
    if isinstance(e, NotStored) or (getattr(e, "full_folder", None) and getattr(e, "errno", None) in (
            _errno.ENOSPC, getattr(_errno, "EDQUOT", -1))):
        return HOST_FULL
    if kind == "BadHostKeyException":
        return HOST_KEY
    if kind in ("AuthenticationException", "BadAuthenticationType") or isinstance(e, PasswordMissing):
        return HOST_SIGN_IN
    if kind in ("SSHException", "SFTPError", "IncompatiblePeer") and "known_hosts" not in str(e) \
            or isinstance(e, (EOFError, UnicodeDecodeError)):
        return HOST_ANSWER
    return errtext.scrub(e) or errtext.plain(e)

UNREACHABLE_RETRY = 24 * 3600
UNREACHABLE_KEY = "gallery_unreachable:"
_UNREACHABLE = {}
_DB = None

def _unreach_db(fn):

    if _DB is None:
        return None
    app_, q_, x_ = _DB
    try:
        from flask import has_app_context
        if has_app_context():
            return (fn(q_, x_),)
        with app_.app_context():
            return (fn(q_, x_),)
    except Exception:
        return None

def may_try(fp):
    got = _unreach_db(lambda q_, x_: q_("SELECT value FROM settings WHERE key=?", (UNREACHABLE_KEY + fp,), one=True))
    t = _UNREACHABLE.get(fp)
    if got and got[0]:
        try:
            t = max(t or 0, float(got[0]["value"]))
        except (TypeError, ValueError):
            pass
    return not t or time.time() - t >= UNREACHABLE_RETRY

def _host_failed(fp):
    now = time.time()
    if not _unreach_db(lambda q_, x_: x_(
            "INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (UNREACHABLE_KEY + fp, str(now)))):
        _UNREACHABLE[fp] = now

def _host_reached(fp):
    _UNREACHABLE.pop(fp, None)
    _unreach_db(lambda q_, x_: x_("DELETE FROM settings WHERE key=?", (UNREACHABLE_KEY + fp,)))

def _cert_note(addr, kind, seen):

    import webtls
    key = webtls.SEEN_KEY + addr

    def write(q_, x_):
        if kind:
            rec = dict(kind=kind, cert=seen, at=time.time())
            was = q_("SELECT value FROM settings WHERE key=?", (key,), one=True)
            try:
                was = json.loads(was["value"]) if was else {}
            except (TypeError, ValueError):
                was = {}
            if isinstance(was, dict) and was.get("refused") and was.get("refused") == (seen or {}).get("sha256"):
                rec["refused"] = was["refused"]
            x_("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, json.dumps(rec)))
        elif q_("SELECT 1 FROM settings WHERE key=?", (key,), one=True):
            x_("DELETE FROM settings WHERE key=?", (key,))
    _cert_write(write)

def _cert_renewed(addr, seen):

    import webtls
    _cert_write(lambda q_, x_: x_(
        "INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (webtls.NOW_KEY + addr, json.dumps(dict(seen, at=time.strftime("%Y-%m-%d %H:%M"))))))

def cert_in_use(q_, addr, pin):

    import webtls
    r_ = q_("SELECT value FROM settings WHERE key=?", (webtls.NOW_KEY + addr,), one=True)
    try:
        now_ = json.loads(r_["value"]) if r_ else None
    except (TypeError, ValueError):
        now_ = None
    return now_ if isinstance(now_, dict) and now_.get("spki") == pin.get("spki") else pin

def _cert_write(write):
    try:
        from flask import g, has_request_context
        own = has_request_context() and g.get("tx") and "db" in g and not g.db.in_transaction
    except Exception:
        own = False
    if own and _CONNECT is not None:

        con = _CONNECT()
        try:
            def q_(sql, args=(), one=False):
                rows = con.execute(sql, args).fetchall()
                return (rows[0] if rows else None) if one else rows
            write(q_, lambda sql, args=(): con.execute(sql, args))
            con.commit()
        finally:
            con.close()
        return
    _unreach_db(write)

_CONNECT = None

def cert_seen(q_):

    import webtls
    out = {}
    for r_ in q_("SELECT key, value FROM settings WHERE key LIKE ?", (webtls.SEEN_KEY + "%",)):
        try:
            v_ = json.loads(r_["value"])
        except (TypeError, ValueError):
            continue
        if isinstance(v_, dict) and v_.get("kind") in ("untrusted", "changed"):
            out[r_["key"][len(webtls.SEEN_KEY):]] = v_
    return out

def cert_today(q_, link):

    import webtls
    out, kinds = [], {v_["kind"] for v_ in cert_seen(q_).values()}
    for k_ in ("changed", "untrusted"):
        if k_ in kinds:
            out.append(dict(text=webtls.words(k_), link=link))
    for addr, p_ in sorted(webtls.pins().items()):
        if not isinstance(p_, dict):
            continue
        p_ = cert_in_use(q_, addr, p_)
        if webtls.expired(p_):
            out.append(dict(text=f"The web host's certificate expired on {_long_day(p_.get('not_after'))}. The app still "
                                 "accepts it, since it is the one you confirmed, but clients' browsers may warn about it: "
                                 "renew it on the web server (a new key asks you to confirm it in Settings, Online galleries).", link=link))
    return out

def _long_day(iso):
    from datetime import date as _d
    try:
        d_ = _d.fromisoformat(str(iso))
    except ValueError:
        return str(iso or "")
    return f"{d_.strftime('%B')} {d_.day}, {d_.year}"

def open_host(cfg):
    from vault import backends as VB
    return host_files(VB.from_config(dict(cfg, public=True)))

def retime_limits(gid, host):

    raw = _read(host, f"{gid}/limits.txt")
    if raw is None:
        return False
    lines, changed = raw.decode("utf-8", "replace").split("\n"), False
    dates = dict(l_.split("=", 1) for l_ in lines if "=" in l_)
    for i, l_ in enumerate(lines):
        k = l_.split("=", 1)[0]
        if k == "tz" and studio_zone() and l_ != f'tz="{studio_zone()}"':
            lines[i], changed = f'tz="{studio_zone()}"', True
        day = dates.get({"unopened_ts": "unopened_until", "until_ts": "until"}.get(k, ""))
        if day:
            try:
                want = f"{k}={day_close(day.strip())}"
            except ValueError:
                continue
            if l_ != want:
                lines[i], changed = want, True
    if changed:
        host.put_stream(f"{gid}/limits.txt", io.BytesIO("\n".join(lines).encode()), content_type="text/plain")
    return changed

def _read(host, path, cap=None, quiet=False):

    import hostfiles
    try:
        return hostfiles.read_capped(host, path, cap or hostfiles.SMALL_MAX)
    except hostfiles.TooBig:
        if quiet:
            return None
        raise

def sealed_at(blob, key, name, gid):

    try:
        return at_time(_open_sealed(blob, key, purpose_of(name), gid).get("at"))
    except Exception:
        return None

def at_time(at):

    from datetime import datetime as _dt, timezone as _tz
    at = str(at or "")
    try:
        d = _dt.fromisoformat(at.replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=_tz.utc)).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0.0

def same_folder(old, new, gid):

    probe = f"{gid}/.la-probe-{secrets.token_hex(6)}"
    new.put_stream(probe, io.BytesIO(b"1"), content_type="text/plain")
    try:
        return old.stat(probe) is not None
    finally:
        try:
            new.delete(probe)
        except Exception:
            pass

def refresh_old_page(old, gid):

    try:
        page = _read(old, f"{gid}/index.html")
        if not page:
            return False
        text = page.decode("utf-8", "replace")
        if current_page(text):
            return False
        head = text[:400]
        if 'data-gate="1"' not in head or f'data-gid="{gid}"' not in head:
            return False
        for name in ("gate.php", "seen.php"):
            with open(ASSETS / name, "rb") as f_:
                old.put_stream(f"{gid}/{name}", f_, content_type=MIME[".php"], cache_control=CACHE_FRESH)
        old.put_stream(f"{gid}/index.html", io.BytesIO(viewer_page(gid, gate=True, credit='id="la"' in text,
                                                                    cws=page_cws(text)).encode()),
                       content_type=MIME[".html"], cache_control=CACHE_FRESH)
        return True
    except Exception:
        return False

def hand_over(old, new, gid, key):

    if same_folder(old, new, gid):
        return []
    final_collect(gid, old)
    lim = _read(old, f"{gid}/limits.txt")
    if lim is not None and b"moved=" not in lim:
        for name in ("sealed.php", "picks.php"):
            old.put_stream(f"{gid}/{name}", io.BytesIO(host_script(name)), content_type=MIME[".php"], cache_control=CACHE_FRESH)
        add = b"\nmoved=1\n"
        if b"contact=" not in lim and contact_email():
            add += f'contact="{contact_email()}"\n'.encode()
        old.put_stream(f"{gid}/limits.txt", io.BytesIO(lim.rstrip(b"\n") + add), content_type="text/plain")
        refresh_old_page(old, gid)
    got = []
    try:
        olds = device_files(old, gid, key)
    except Exception:
        olds = {}
    for name in [PICKS_FILE, DRAFT_FILE] + sorted(olds):
        theirs = olds.get(name) or _read(old, f"{gid}/{name}", PICKS_MAX, quiet=True)
        if not theirs or len(theirs) > PICKS_MAX:
            continue
        t_old = sealed_at(theirs, key, name, gid)
        if t_old is None:
            continue
        ours = _read(new, f"{gid}/{name}")
        if ours == theirs:
            continue
        t_new = sealed_at(ours, key, name, gid) if ours else None
        if t_new is None or t_old > t_new:
            new.put_stream(f"{gid}/{name}", io.BytesIO(theirs), content_type="application/octet-stream")
            keep_host_copy(gid, name, theirs, key)
            got.append(name)
    return got

LOCAL_ID_OK = re.compile(r"[0-9a-f]{16}(?:[0-9a-f]{16})?")

def host_identity(cfg):

    import posixpath
    cfg = dict(cfg or {})
    t = cfg.get("type")
    if not t:
        return None
    def _dir(p_):
        p_ = posixpath.normpath(str(p_ or ".").strip() or ".")
        return "/" if p_ == "//" else p_
    if t == "local":
        if LOCAL_ID_OK.fullmatch(str(cfg.get("host_id") or "")):
            return ("local-id", cfg["host_id"])
        p_ = str(cfg.get("path") or "").strip()
        return ("local", os.path.realpath(os.path.expanduser(p_)) if p_ else "")
    if t == "sftp":
        try:
            port = int(cfg.get("port") or 22)
        except (TypeError, ValueError):
            port = 22
        return ("sftp", str(cfg.get("host") or "").strip().lower().rstrip("."), port, str(cfg.get("user") or "").strip(),
                _dir(cfg.get("root")))
    if t == "s3":
        ep = re.sub(r"^https?://", "", str(cfg.get("endpoint") or "").strip().lower()).rstrip("/")
        if not ep or re.fullmatch(r"s3([.-][a-z0-9-]+)?\.amazonaws\.com", ep):
            ep = "aws"
        return ("s3", ep, str(cfg.get("bucket") or "").strip().lower(), str(cfg.get("prefix") or "").strip().strip("/"))
    return (t,) + tuple(sorted((k, json.dumps(v, sort_keys=True)) for k, v in cfg.items()
                               if k not in ("secret_key", "password", "private_key", "known_hosts", "host_key", "user",
                                            "access_key", "key_file", "public")))

def fingerprint_of(cfg):

    import hashlib
    ident = host_identity(cfg)
    if ident and ident[0] == "local-id":
        return ident[1][:16]
    return hashlib.sha256(json.dumps(ident).encode()).hexdigest()[:16] if ident else ""

def legacy_fingerprint_of(cfg):

    import hashlib
    cfg = dict(cfg or {})
    if not cfg:
        return ""
    for k in ("secret_key", "password", "private_key", "known_hosts", "host_key"):
        cfg.pop(k, None)
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:16]

def arca_host_name():

    from vault import web as VW
    return host_label(VW.config().get("gallery_host"))

def host_fingerprint():

    from vault import web as VW
    return fingerprint_of(VW.config().get("gallery_host"))

def _local_paths(cfg):
    p_ = str((cfg or {}).get("path") or "").strip()
    out = [os.path.realpath(os.path.expanduser(p_))] if p_ else []
    return out + [str(w) for w in (cfg or {}).get("was_paths") or [] if isinstance(w, str) and w]

def path_fps(cfg):

    cfg = cfg or {}
    if cfg.get("type") != "local" or (host_identity(cfg) or ("",))[0] != "local-id":
        return []
    fp, out = fingerprint_of(cfg), []
    for p_ in _local_paths(cfg):
        f_ = fingerprint_of({"type": "local", "path": p_})
        if f_ != fp and f_ not in out:
            out.append(f_)
    return out

def _moved_here(old, new, new_id, con):

    from vault import backends as VB
    if not old or old.get("type") != "local" or not old.get("path") or old is new:
        return False
    if old.get("host_id"):
        return old["host_id"] == new_id
    seen = VB.LocalBackend.host_id(old["path"])
    if seen:
        return seen == new_id
    try:
        if os.path.samefile(old["path"], new["path"]):
            return True
    except OSError:
        pass
    if os.path.isfile(os.path.join(old["path"], VB.LocalBackend.MARKER)) or con is None:
        return False
    gids = [r_[0] for r_ in con.execute(
        """SELECT s.gallery_id FROM galleries g JOIN sessions s ON s.id=g.session_id
           WHERE g.host_fp=? AND g.upload_state='up' AND g.removed_at IS NULL""", (fingerprint_of(old),)).fetchall()]
    return bool(gids) and all(GID_OK.match(g_ or "") and os.path.isdir(os.path.join(new["path"], g_)) for g_ in gids)

def name_local_host(cfg, new, con=None):

    from vault import backends as VB
    if (new or {}).get("type") != "local" or not new.get("path"):
        return False
    seen = new.get("host_id") or VB.LocalBackend.host_id(new["path"])
    hosts = [cfg.get("gallery_host"), cfg.get("gallery_host_off")] + earlier_host_cfgs(dict(cfg, gallery_host=None))
    same = [h for h in hosts if _moved_here(h, new, seen, con)]
    hid = seen
    if not hid:
        known = new if any(new is h for h in hosts) else (same[0] if same else None)
        hid = VB.LocalBackend.host_id(new["path"], make=True, new=fingerprint_of(known) if known else None)
    if not hid:
        return False
    changed = new.get("host_id") != hid
    new["host_id"] = hid
    paths = _local_paths(new)
    for h in same:
        if h.get("host_id") != hid:
            h["host_id"], changed = hid, True
        paths += _local_paths(h)
    keep = list(dict.fromkeys(paths))
    if keep != list(new.get("was_paths") or []):
        new["was_paths"], changed = keep, True
    return changed

def copy_of(cfg, new):

    from vault import backends as VB
    hid = (new or {}).get("host_id")
    if (new or {}).get("type") != "local" or not hid:
        return None
    paths = []
    for h in [cfg.get("gallery_host"), cfg.get("gallery_host_off")] + earlier_host_cfgs(dict(cfg, gallery_host=None)) + [new]:
        if h and h.get("type") == "local":
            paths += _local_paths(h)
    here = os.path.realpath(new["path"])
    for p_ in dict.fromkeys(paths):
        if p_ == here or VB.LocalBackend.host_id(p_) != hid:
            continue
        try:
            if os.path.samefile(p_, new["path"]):
                continue
        except OSError:
            continue
        return p_
    return None

def copy_words(path):
    return (f"This folder looks like a copy of your gallery folder at {path}. The app treats them as one web host, so "
            "only the folder you just saved is used; remove the other copy, or pick it here instead.") if path else ""

def restamp_local(con, cfg):

    for h in [cfg.get("gallery_host"), cfg.get("gallery_host_off")] + earlier_host_cfgs(cfg):
        new = fingerprint_of(h) if h else ""
        for old in path_fps(h) if new else []:
            con.execute("UPDATE galleries SET host_fp=? WHERE host_fp=?", (new, old))
            con.execute("UPDATE galleries SET was_fp=? WHERE was_fp=?", (new, old))
            con.execute("UPDATE galleries SET moved_from=? WHERE moved_from=?", (new, old))
            con.execute("UPDATE OR IGNORE gallery_leftovers SET host_fp=? WHERE host_fp=?", (new, old))
            con.execute("DELETE FROM gallery_leftovers WHERE host_fp=?", (old,))
            con.execute("DELETE FROM settings WHERE key=?", (UNREACHABLE_KEY + old,))
    con.execute("UPDATE galleries SET moved_from=NULL WHERE moved_from=host_fp")

def same_place(cur_cfg, old_cfg):

    import io
    import secrets as _s
    from vault import backends as VB
    if host_identity(cur_cfg) == host_identity(old_cfg):
        return True
    cur = VB.from_config(dict(cur_cfg, public=True))
    old = VB.from_config(dict(old_cfg, public=True))
    name = f".la-probe-{_s.token_hex(8)}.txt"
    cur.put_stream(name, io.BytesIO(b"lumen-aureum probe"), content_type="text/plain")
    try:
        return old.stat(name) is not None
    finally:
        try:
            cur.delete(name)
        except Exception:
            pass

FP_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

def picks_fingerprint(lines, key):

    import hmac as _hmac
    import hashlib as _hl
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    text = "\n".join(" ".join(l.split()) for l in lines if l.strip())
    hk = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"lumen-aureum picks fingerprint").derive(key_bytes(key))
    mac = _hmac.new(hk, text.encode(), _hl.sha256).digest()[:10]
    bits = val = 0
    out = ""
    for b in mac:
        val, bits = (val << 8) | b, bits + 8
        while bits >= 5:
            out += FP_ALPHABET[(val >> (bits - 5)) & 31]
            bits -= 5
    return "-".join(out[i:i + 4] for i in range(0, 16, 4))

def read_picks_email(text, key):

    import re as _re
    lines, fp = [], ""
    for raw_ in (text or "").replace("\r", "").split("\n"):
        l = " ".join(raw_.split())
        m = _re.match(r"(?i)^fingerprint:\s*([A-Z2-9-]{16,24})$", l)
        if m:
            fp = m.group(1).upper()
        elif _re.match(r"^(Retouch |Suggested for your portfolio: |Please don't show: )", l):
            lines.append(l)
    if not lines:
        return None, False, "No picks found in that text. Paste the whole email from the client."
    same = bool(fp) and _hmac_eq(fp, picks_fingerprint(lines, key))
    out = dict(retouch=[], suggest=[], veto=[])
    for l in lines:
        if l.startswith("Retouch "):
            out["retouch"].append(l[len("Retouch "):])
        elif l.startswith("Suggested for your portfolio: "):
            out["suggest"].append(l.split(": ", 1)[1])
        else:
            out["veto"].append(l.split(": ", 1)[1])
    return out, same, ("These match what the client picked in the gallery." if same else
                       "Recorded. These differ from what the client picked in the gallery (edited in the email), so ask the"
                       " client which picks are final; a to-do was added.")

def _hmac_eq(a, b):
    import hmac as _hmac
    return _hmac.compare_digest(a.replace("-", ""), b.replace("-", ""))

PICKS_MAX = 262144
PICKS_MAX_ENTRIES = 5000

def _open_sealed(blob, key, purpose, gid):

    import json as _json
    import items
    if not blob or len(blob) > PICKS_MAX:
        raise ValueError("not a picks file")
    data = _json.loads(signata.open_link(purpose, gid, key_bytes(key), bytes(blob)))
    if not isinstance(data, dict) or not isinstance(data.get("picks"), list):
        raise ValueError("not picks")
    if items.item_of(data) is None:
        raise ValueError("no item id")
    return data

def picks_item(blob, key, gid, purpose="picks"):

    import items
    data = _open_sealed(blob, key, purpose, gid)
    return _shape(data), items.item_of(data)

def open_draft(blob, key, gid):

    data = _open_sealed(blob, key, "draft", gid)
    n = sum(1 for p_ in data["picks"][:PICKS_MAX_ENTRIES] if isinstance(p_, dict) and (p_.get("r") or p_.get("m") or p_.get("v")))
    at = str(data.get("at") or "")[:40]
    return _shape(data), n, at if re.fullmatch(r"[0-9T:.+Z-]+", at) else ""

def open_picks(blob, key, gid):

    return _shape(_open_sealed(blob, key, "picks", gid))

CLOSE_STATE_MAX = 4096

def read_closed(raw):

    out = {}
    for line in (raw or b"").decode("ascii", "replace").splitlines()[:8]:
        k, sep, v = line.partition("=")
        if sep and k in ("gen", "at", "d") and k not in out:
            out[k] = v.strip()
    return out

def open_close(d, key, gid, gen):

    import json as _json
    import items
    data = _json.loads(signata.open_link("close", gid, key_bytes(key), signata.decode(d or "", "close")))
    if not isinstance(data, dict) or data.get("v") != 1 or items.item_of(data) is None:
        raise ValueError("not a close request")
    if not (gen and GEN_OK.fullmatch(gen) and isinstance(data.get("gen"), str) and secrets.compare_digest(data["gen"], gen)):
        raise ValueError("another generation")
    return data

def _shape(data):
    out = dict(retouch=[], suggest=[], veto=[])
    for p_ in data["picks"][:PICKS_MAX_ENTRIES]:
        if not isinstance(p_, dict):
            continue
        name = str(p_.get("name") or f"photo {_index(p_) + 1}")[:200]
        if p_.get("r"):
            note = str(p_.get("note") or "").strip()[:NOTE_MAX]
            out["retouch"].append(name + (f": {note}" if note else ""))
        if p_.get("m"):
            out["suggest"].append(name)
        if p_.get("v"):
            out["veto"].append(name)
    return out

BEFORE_DELETE = []

OFFER_PUT = []

SYNC_HOOKS = []

def final_collect(gid, host):

    for fn in BEFORE_DELETE:
        fn(gid, host)

def put_offer(gid, host):
    for fn in OFFER_PUT:
        try:
            fn(gid, host)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("gallery %s: the print offer", gid)

def was_of(gid):

    def f(q_, x_):
        return q_("""SELECT g.link_was, g.was_open FROM galleries g JOIN sessions s ON s.id=g.session_id
                     WHERE s.gallery_id=?""", (gid,), one=True)
    r = _unreach_db(f) if gid else None
    r = r[0] if r else None
    if r and r["link_was"] and r["link_was"] != gid and GID_OK.match(r["link_was"]):
        return r["link_was"], bool(r["was_open"])
    return "", False

def _drop_was(gid, host):

    was, _open = was_of(gid)
    if not was:
        return 0
    names = host.list(f"{was}/")
    if not names and host.stat(f"{was}/index.html") is None and host.stat(f"{was}/.htaccess") is None:
        return 0
    return _delete_folder(was, host)

def put_redirect(gid, host):

    was, still_open = was_of(gid)
    if was and not still_open:
        host.put_stream(f"{was}/index.html", io.BytesIO(redirect_page(gid)), content_type=MIME[".html"],
                        cache_control=CACHE_FRESH)

def delete_gallery(gid, host=None, keep_was=False):

    if not GID_OK.match(gid):
        raise ValueError("bad gallery id")
    host = host or gallery_host()
    with host.session():
        n = _delete_folder(gid, host)
        if not keep_was:
            _drop_was(gid, host)
    return n

def _delete_folder(gid, host):
    with host.session():
        final_collect(gid, host)
        names = host.list(f"{gid}/") + [f"{gid}/.htaccess"]
        for _ in range(3):
            if not any(n.startswith(f"{gid}/orders/") and n.endswith(".las") for n in names):
                break
            final_collect(gid, host)
            names = host.list(f"{gid}/") + [f"{gid}/.htaccess"]
        for n in names:
            host.delete(n)
        if any(host.stat(n) is not None for n in names):
            raise IOError("gallery files still on the host after delete")
        sweep_parts(gid, host, older=0)
        host.remove_dir(f"{gid}/orders/")
        host.remove_dir(f"{gid}/")
    return len(names)

def remove_from(gid, host):

    if not GID_OK.match(gid):
        raise ValueError("bad gallery id")
    with host.session():
        names = host.list(f"{gid}/")
        if not names and host.stat(f"{gid}/.htaccess") is None:
            return _drop_was(gid, host)
        delete_gallery(gid, host=host)
    return len(names)

LA_LOGO = (Path(__file__).resolve().parent / "gallery_assets" / "la-logo.svg").read_text().strip()
DARK_KEEP_DAYS = 365

def dark_page(studio="", email="", closed=False):

    import html as _h
    email = email if email and len(email) <= 254 and EMAIL_OK.fullmatch(email) else ""
    who = f"Your photographer, {_h.escape(studio)}, may still be able to help" if studio else "Your photographer may still be able to help"
    reach = (f"<p>{who}:</p><p><a href=\"mailto:{_h.escape(email)}\">{_h.escape(email)}</a></p>" if email else f"<p>{who}.</p>")
    head = "This gallery has been closed" if closed else "This gallery has gone dark"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{head}</title>
<style>
:root {{ color-scheme: dark; }}
body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #12100e; color: #efe3cc;
  font: 16px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; text-align: center; padding: 24px 16px; box-sizing: border-box; }}
main {{ max-width: 460px; }}
.mark svg {{ display: block; width: min(220px, 60vw); height: auto; margin: 0 auto 28px; }}
h1 {{ font: 400 30px/1.25 "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif; margin: 0 0 12px; }}
p {{ margin: 0 0 6px; color: #a99c86; }} a {{ color: #e9b45c; overflow-wrap: anywhere; }}
</style></head>
<body><main><div class="mark">{LA_LOGO}</div><h1>{head}.</h1>{reach}</main></body></html>
""".encode()

def go_dark(gid, studio="", email="", closed=False):

    n = delete_gallery(gid, keep_was=True)
    return n, put_dark(gid, studio, email, closed=closed)

def put_dark(gid, studio="", email="", host=None, closed=False):

    try:
        (host or gallery_host()).put_stream(f"{gid}/index.html", io.BytesIO(dark_page(studio, email, closed)),
                                            content_type=MIME[".html"], cache_control=CACHE_FRESH)
        return True
    except Exception:
        import logging
        logging.getLogger(__name__).exception("gallery dark page %s", gid)
        return False

def clear_dark(gid):

    if not GID_OK.match(gid):
        raise ValueError("bad gallery id")
    host = gallery_host()
    with host.session():
        final_collect(gid, host)
        for n in host.list(f"{gid}/"):
            host.delete(n)
        host.remove_dir(f"{gid}/orders/")
        host.remove_dir(f"{gid}/")
        _drop_was(gid, host)

class _Stranded(Exception):
    pass

def register(ctx):
    global CONTACT, _DB, _CONNECT
    app, q, x = ctx.app, ctx.q, ctx.x
    _DB = (app, q, x)
    _CONNECT = ctx.connect
    import webtls
    webtls.NOTE = _cert_note
    webtls.RENEWED = _cert_renewed

    def _contact():
        with app.app_context():
            r_ = q("SELECT value FROM settings WHERE key='business_email'", one=True)
            return (r_["value"] if r_ and r_["value"] else "").strip()
    CONTACT = _contact
    from flask import render_template_string
    ctx.migrate("""CREATE TABLE IF NOT EXISTS galleries (
        session_id INTEGER PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
        source_dir TEXT DEFAULT '', built_at TEXT, n_files INTEGER DEFAULT 0, out_dir TEXT DEFAULT '',
        key TEXT NOT NULL);""")

    ctx.migrate("""CREATE TABLE IF NOT EXISTS gallery_cards (
        session_id INTEGER PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
        code TEXT NOT NULL, card_id TEXT NOT NULL, written_at TEXT, n_files INTEGER DEFAULT 0, written_to TEXT DEFAULT '');""")
    ctx.migrate("""CREATE TABLE IF NOT EXISTS gallery_leftovers (
        gallery_id TEXT NOT NULL, host_fp TEXT NOT NULL, added TEXT, PRIMARY KEY (gallery_id, host_fp));""")

    import items
    ctx.migrate(items.TABLE)
    ctx.on_unlock(items.migrate_hook(ctx.connect))
    ctx.on_unlock(sweep_plain_leftovers)

    @ctx.on_unlock
    def _remember_modes():
        con_ = ctx.connect()
        try:
            remember_present_modes(con_)
        except Exception:
            pass
        finally:
            con_.close()
    @ctx.on_unlock
    def _migrate_cols():
        _con = ctx.connect()
        _gcols = [r_[1] for r_ in _con.execute("PRAGMA table_info(galleries)")]
        if "picks_hash" not in _gcols:
            ctx.add_column(_con, "galleries", "picks_hash", "TEXT DEFAULT ''")
        if "limits_days" not in _gcols:
            ctx.add_column(_con, "galleries", "limits_days", "INTEGER")
        if "limits_contact" not in _gcols:
            ctx.add_column(_con, "galleries", "limits_contact", "TEXT")
        if "dark_at" not in _gcols:
            ctx.add_column(_con, "galleries", "dark_at", "TEXT")
        if "restored_at" not in _gcols:
            ctx.add_column(_con, "galleries", "restored_at", "TEXT")
            ctx.add_column(_con, "galleries", "restore_days", "INTEGER")
            ctx.add_column(_con, "galleries", "restore_once", "TEXT")
        stamp_hosts = "host_fp" not in _gcols
        if stamp_hosts:
            ctx.add_column(_con, "galleries", "host_fp", "TEXT")
            ctx.add_column(_con, "galleries", "link_base", "TEXT")
        if "moved_from" not in _gcols:
            ctx.add_column(_con, "galleries", "moved_from", "TEXT")
        if "ekey" not in _gcols:
            ctx.add_column(_con, "galleries", "ekey", "TEXT DEFAULT ''")
        if "sealed_gen" not in _gcols:
            ctx.add_column(_con, "galleries", "sealed_gen", "INTEGER DEFAULT 0")
        if "page_set" not in _gcols:
            ctx.add_column(_con, "galleries", "page_set", "TEXT")
        if "link_was" not in _gcols:
            ctx.add_column(_con, "galleries", "link_was", "TEXT")
            ctx.add_column(_con, "galleries", "was_open", "INTEGER DEFAULT 0")
            ctx.add_column(_con, "galleries", "was_fp", "TEXT")
        if "draft_n" not in _gcols:
            ctx.add_column(_con, "galleries", "draft_n", "INTEGER")
            ctx.add_column(_con, "galleries", "draft_at", "TEXT")
        if "proof" not in _gcols:
            ctx.add_column(_con, "galleries", "proof", "INTEGER DEFAULT 0")
        if "prune_due" not in _gcols:
            ctx.add_column(_con, "galleries", "prune_due", "TEXT")
        if "built_upto" not in _gcols:
            ctx.add_column(_con, "galleries", "built_upto", "TEXT")
        if "adopted" not in _gcols:
            ctx.add_column(_con, "galleries", "adopted", "TEXT")
            ctx.add_column(_con, "galleries", "adopted_old", "INTEGER DEFAULT 0")
            ctx.add_column(_con, "galleries", "adopted_fmt", "TEXT")
        if "adopt_until" not in _gcols:
            ctx.add_column(_con, "galleries", "adopt_until", "TEXT")
        if "photos_home_at" not in _gcols:
            ctx.add_column(_con, "galleries", "photos_home_at", "TEXT")
        if "close_on" not in _gcols:
            ctx.add_column(_con, "galleries", "close_on", "TEXT")
        if "brand_fp" not in _gcols:
            ctx.add_column(_con, "galleries", "brand_fp", "TEXT")
        if "cw_fixed" not in _gcols:
            ctx.add_column(_con, "galleries", "cw_fixed", "TEXT")
            if "uploaded_at" in _gcols:
                _con.execute("UPDATE galleries SET cw_fixed='none' WHERE uploaded_at IS NOT NULL")
        for col_ in ("meta_trim", "meta_carries", "meta_checked"):
            if col_ not in _gcols:
                ctx.add_column(_con, "galleries", col_, "INTEGER DEFAULT 0")

        for col_ in ("close_gen", "limits_gen", "client_closed_at", "limits_until"):
            if col_ not in _gcols:
                ctx.add_column(_con, "galleries", col_, "TEXT")
        for col_ in ("client_closed_days", "client_closed_seen"):
            if col_ not in _gcols:
                ctx.add_column(_con, "galleries", col_, "INTEGER DEFAULT 0")
        for col_ in ("cw_redo", "cw_tell", "cw_off"):
            if col_ not in _gcols:
                ctx.add_column(_con, "galleries", col_, "INTEGER DEFAULT 0")
        gcols = [r[1] for r in _con.execute("PRAGMA table_info(galleries)")]
        for col, decl in (("upload_state", "TEXT DEFAULT ''"), ("uploaded_at", "TEXT"), ("removed_at", "TEXT"), ("upload_error", "TEXT DEFAULT ''")):
            if col not in gcols:
                ctx.add_column(_con, "galleries", col, decl)
        if stamp_hosts:
            try:
                fp_ = host_fingerprint()
            except Exception:
                fp_ = ""
            b_ = _con.execute("SELECT value FROM settings WHERE key='gallery_base_url'").fetchone()
            _con.execute("UPDATE galleries SET host_fp=?, link_base=? WHERE upload_state IN ('up', 'removed')",
                         (fp_ or None, (b_[0] if b_ and b_[0] else None)))
        else:
            try:
                from vault import web as _VW
                _hc = _VW.config()
                for _h in [_hc.get("gallery_host"), _hc.get("gallery_host_off")] + earlier_host_cfgs(_hc):
                    if _h and legacy_fingerprint_of(_h) != fingerprint_of(_h):
                        _con.execute("UPDATE galleries SET host_fp=? WHERE host_fp=?", (fingerprint_of(_h), legacy_fingerprint_of(_h)))
            except Exception:
                pass
        try:
            from vault import web as _VW
            _hc = _VW.config()
            _cur = _hc.get("gallery_host") or _hc.get("gallery_host_off")
            if _cur and not _cur.get("host_id") and name_local_host(_hc, _cur, _con):
                _put_earlier(_hc, [h for h in earlier_host_cfgs(_hc) if host_identity(h) != host_identity(_cur)])
                _VW.write_config(_hc)
            restamp_local(_con, _hc)
        except Exception:
            import logging
            logging.getLogger(__name__).warning("the local web host's id could not be set up", exc_info=True)

        done_ = _con.execute("SELECT value FROM settings WHERE key='gallery_online_marks'").fetchone()
        for r_ in [] if done_ else _con.execute("""SELECT s.gallery_id, g.uploaded_at FROM galleries g JOIN sessions s ON s.id=g.session_id
                                  WHERE g.upload_state='up' AND g.removed_at IS NULL""").fetchall():
            try:
                m_ = OUT_ROOT / (r_[0] or "") / "manifest.bin"
                if r_[0] and GID_OK.match(r_[0]) and m_.is_file() and not online_is_current(r_[0]) and r_[1] and \
                        date.fromtimestamp(m_.stat().st_mtime).isoformat() <= r_[1][:10]:
                    mark_online(r_[0])
            except OSError:
                pass
        _con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('gallery_online_marks', '1')")

        try:
            fp_ = host_fingerprint()
        except Exception:
            fp_ = ""
        for sid_, gid_, at_ in [] if not fp_ else _con.execute(
                """SELECT g.session_id, s.gallery_id, g.host_fp FROM galleries g JOIN sessions s ON s.id=g.session_id
                   WHERE g.upload_state='uploading'""").fetchall():
            if not at_:
                _con.execute("UPDATE galleries SET host_fp=? WHERE session_id=?", (fp_, sid_))
            elif at_ != fp_ and GID_OK.match(gid_ or ""):
                _con.execute("INSERT OR IGNORE INTO gallery_leftovers (gallery_id, host_fp, added) VALUES (?,?,?)",
                             (gid_, fp_, date.today().isoformat()))
        _con.execute("""UPDATE galleries SET upload_state=CASE WHEN uploaded_at IS NOT NULL AND removed_at IS NULL THEN 'up' ELSE 'error' END,
                        upload_error='the upload stopped when the app restarted: press Upload again'
                        WHERE upload_state IN ('uploading', 'awaiting')""")
        flag_new_words(_con)
        _con.commit(); _con.close()

    def legacy_before_delete(gid, host):

        import upgrade_140
        from flask import g as _g, has_app_context
        own = not (has_app_context() and "db" in _g)
        con_ = ctx.connect() if own else _g.db
        try:
            upgrade_140.collect_before_delete(ctx, _G(), gid, host, con_)
        finally:
            if own:
                con_.close()

    def picks_before_delete(gid, host):

        import hashlib as _h
        legacy_before_delete(gid, host)
        con_ = ctx.connect()
        try:
            r_ = con_.execute("""SELECT g.session_id, g.key, g.ekey, g.picks_hash FROM galleries g JOIN sessions s ON
                                 s.id=g.session_id WHERE s.gallery_id=?""", (gid,)).fetchone()
        finally:
            con_.close()
        if not r_:
            return
        key_ = r_[2] or r_[1]
        found_ = device_files(host, gid, key_)
        devs = device_copies(gid, key_, "picks", host, found_)
        device_copies(gid, key_, "draft", host, found_)
        for name in (PICKS_FILE, DRAFT_FILE):
            blob = _read(host, f"{gid}/{name}", PICKS_MAX, quiet=True)
            if not blob or len(blob) > PICKS_MAX:
                continue
            keep_host_copy(gid, name, blob, key_)
            if devs:
                continue
            if name != PICKS_FILE or _h.sha256(blob).hexdigest() == (r_[3] or ""):
                continue
            kept_ = kept_copy(gid, PICKS_FILE)
            if kept_ and kept_ != blob:
                continue
            try:
                pk = open_picks(blob, key_, gid)
            except Exception:
                continue
            con_ = ctx.connect()
            try:
                con_.execute("UPDATE galleries SET picks_hash=? WHERE session_id=?", (_h.sha256(blob).hexdigest(), r_[0]))
                con_.execute("UPDATE sessions SET retouch_picks=?, favorites=?, veto=? WHERE id=?",
                             ("\n".join(pk["retouch"]), ", ".join(pk["suggest"]), ", ".join(pk["veto"]), r_[0]))
                con_.commit()
            finally:
                con_.close()
        if devs:
            legacy_ = kept_copy(gid, PICKS_FILE)
            files_ = dict(devs, **({PICKS_FILE: legacy_} if legacy_ else {}))
            hh = files_hash(files_)
            pk = merged_picks(files_, key_, gid)[0] if hh != (r_[3] or "") else None
            if pk is not None:
                con_ = ctx.connect()
                try:
                    con_.execute("UPDATE galleries SET picks_hash=? WHERE session_id=?", (hh, r_[0]))
                    con_.execute("UPDATE sessions SET retouch_picks=?, favorites=?, veto=? WHERE id=?",
                                 ("\n".join(pk["retouch"]), ", ".join(pk["suggest"]), ", ".join(pk["veto"]), r_[0]))
                    con_.commit()
                finally:
                    con_.close()

    BEFORE_DELETE.append(picks_before_delete)

    def flow_of(s):

        dropped_ = app.config.get("retouch_dropped")
        if callable(dropped_) and dropped_(s["id"]):
            return ctx.C.without_retouch(ctx.C.WORKFLOW_RETOUCH[s["type"]])
        if not ctx.C.OFFER_RETOUCH and ((s["retouch_picks"] if "retouch_picks" in s.keys() else "") or "").strip():
            return ctx.C.WORKFLOW_RETOUCH[s["type"]]
        return ctx.C.WORKFLOW[s["type"]]

    def sends_by_link(sid):

        r_ = q("SELECT type, delivery_method FROM sessions WHERE id=?", (sid,), one=True)
        return bool(r_) and ctx.C.delivery_method(r_["type"], r_["delivery_method"]) == "link"

    def dl_start(sid, sd_shipped, first_visit):

        return sd_shipped if sends_by_link(sid) else first_visit

    app.config["gallery_dl_start"] = dl_start
    def gallery_asked(sid):

        if download_chosen(sid):
            return True
        return bool(q("""SELECT 1 FROM galleries WHERE session_id=? AND (built_at IS NOT NULL OR adopted IS NOT NULL
                         OR COALESCE(upload_state, '') != '') LIMIT 1""", (sid,), one=True))

    app.config["gallery_asked"] = gallery_asked

    def gallery_delivers(sid):

        if download_chosen(sid):
            return True
        g_ = gal(sid)
        s_ = q("SELECT gallery_id FROM sessions WHERE id=?", (sid,), one=True)
        if not g_ or not s_:
            return False
        if is_adopted(g_):
            return True
        return bool((g_["built_at"] or g_["uploaded_at"]) and s_["gallery_id"] and is_download(s_["gallery_id"]))

    app.config["gallery_delivers"] = gallery_delivers

    app.config["share_too"] = lambda sid: None if download_chosen(sid) else ctx.audit(SHARE_ACTION, sid=sid)

    def has_gallery_step(s):

        if arca_session(s):
            return False
        flow = flow_of(s)
        if shares_link(s):
            return True
        if not any(st[0] == "auto" and st[1] == "gallery_built" for steps in flow.values() for st in steps):
            return False
        unasked = app.config.get("gallery_unasked")
        return not (callable(unasked) and "event_id" in s.keys() and unasked(s, flow))

    def card_delivery(s):

        return ctx.C.delivery_method(s["type"], s["delivery_method"] if "delivery_method" in s.keys() else None) == "card"

    def link_delivery(s):
        return ctx.C.delivery_method(s["type"], s["delivery_method"] if "delivery_method" in s.keys() else None) == "link"

    def shares_link(s):

        return link_delivery(s) or download_chosen(s["id"])

    def download_chosen(sid):

        return bool(q("SELECT 1 FROM audit WHERE session_id=? AND action IN (?,?) LIMIT 1",
                      (sid, NO_PICKS_ACTION, SHARE_ACTION), one=True))

    def wants_download(s):

        if not shares_link(s):
            return False
        return not picking_type(s) or picks_in(s) or no_picks_chosen(s["id"])

    def picks_in(s):
        return bool(s["favorites"] or s["retouch_picks"] or s["veto"])

    def no_picks_chosen(sid):

        return bool(q("SELECT 1 FROM audit WHERE session_id=? AND action=? LIMIT 1", (sid, NO_PICKS_ACTION), one=True))

    def picking_type(s):
        flow = flow_of(s)
        return any(st[0] == "auto" and st[1] == "favorites" for steps in flow.values() for st in steps)

    def wants_finals(s):

        return (shares_link(s) or card_delivery(s)) and picking_type(s)

    app.config["gallery_wants_finals"] = wants_finals

    def needs_finals(s):

        return wants_download(s) and picking_type(s) and picks_in(s)

    def build_from_finals(s, n_fin):

        return wants_download(s) and wants_finals(s) and (n_fin > 0 or needs_finals(s))

    def proof_how(s, g):

        if not picking_type(s) or picks_in(s) or wants_download(s) or s["stage"] == "closed" or is_adopted(g):
            return ""
        if g and g["built_at"] and is_download(s["gallery_id"] or ""):
            return ""
        final_ = ("in a download gallery, once their picks are in" if link_delivery(s) else
                  ctx.C.DELIVERY_METHODS[ctx.C.delivery_method(s["type"], s["delivery_method"])][1])
        return ("First the proof gallery goes online, and the client picks their favorites from it. "
                f"After that you deliver the edited photos {final_}.")

    def may_skip_picks(s):

        return picking_type(s) and not picks_in(s) and not wants_download(s) and not is_adopted(gal(s["id"]))

    def may_share(s):

        return (not shares_link(s) and not may_skip_picks(s) and not is_adopted(gal(s["id"]))
                and s["stage"] in ("shot", "delivered", "closed"))

    def share_offer(s):

        if being_deleted(s) or (JOBS.get(s["id"]) or {}).get("state") == "running" or arca_session(s):
            return None
        if may_skip_picks(s) and s["stage"] != "closed":
            return dict(label="Deliver without picks", merge=False, post=url_for("gallery_no_picks", sid=s["id"]),
                        confirm="Make the next build the download gallery, without the client's picks?")
        if may_skip_picks(s) or may_share(s):
            g_ = gal(s["id"])
            if g_ and g_["built_at"] and not is_download(s["gallery_id"] or ""):

                up_ = (g_["upload_state"] or "") == "up"
                if uploaded(s["id"]) or uploaded(s["id"], "final"):
                    ask_ = ("Build a download gallery in place of the proofing gallery?"
                            + (" Then press Upload to put it online in place of the proofs." if up_ and has_host() else ""))
                else:
                    ask_ = "Make the next build a download gallery, in place of the proofing gallery?"
                return dict(label="Build the download gallery", merge=True, confirm=ask_,
                            post=url_for("gallery_no_picks", sid=s["id"]))
            return dict(label="Share a gallery", merge=True, confirm=None, post=url_for("gallery_no_picks", sid=s["id"]))
        return None

    app.jinja_env.globals["gallery_share_offer"] = share_offer

    app.jinja_env.globals["gallery_made"] = lambda sid: bool((gal(sid) or {"built_at": None})["built_at"])

    app.jinja_env.globals["gallery_download_too"] = gallery_download_too = (
        lambda s: not link_delivery(s) and not arca_session(s) and download_chosen(s["id"]))

    def gal(sid):
        return q("SELECT * FROM galleries WHERE session_id=?", (sid,), one=True)

    def arca_session(s):

        return bool(s and "delivery" in s.keys() and s["delivery"])

    def sealed_gen(r):

        try:
            if r["sealed_gen"]:
                return True
        except (IndexError, KeyError):
            return True
        import upgrade_140
        return upgrade_140.finished(q)

    def upgrade_first(sid):

        import upgrade_140
        if is_adopted(gal(sid)):
            r_ = q("SELECT gallery_id FROM sessions WHERE id=?", (sid,), one=True)
            return r_["gallery_id"] if r_ else ""
        upgrade_140.ensure(ctx, _G(), sid)
        r_ = q("SELECT gallery_id FROM sessions WHERE id=?", (sid,), one=True)
        return r_["gallery_id"] if r_ else ""

    def mark_page_set(sid):
        import refit
        x("UPDATE galleries SET page_set=?, sealed_gen=1 WHERE session_id=?", (refit.fingerprint(_G()), sid))

    def ensure(s):

        if arca_session(s):
            raise RuntimeError(arca_rules.refusal("gallery"))
        gid = s["gallery_id"]
        if not gid or not GID_OK.match(gid):
            gid = new_gid()
            x("UPDATE sessions SET gallery_id=? WHERE id=?", (gid, s["id"]))
        if not gal(s["id"]):
            x("INSERT INTO galleries (session_id, key) VALUES (?,?)", (s["id"], new_key()))
        return gid, gal(s["id"])

    def session(sid):
        return q("SELECT * FROM sessions WHERE id=?", (sid,), one=True) or abort(404)

    def being_deleted(s):

        import jobs as _jobs
        if _jobs.running(f"session-delete:{s['id']}") or _jobs.running(f"client-delete:{s['household_id']}"):
            return True
        h_ = q("SELECT demo FROM households WHERE id=?", (s["household_id"],), one=True)
        return bool(h_ and h_["demo"] and _jobs.running("demo-delete"))

    def refuse_deleting(s, back):
        from flask import g as _g
        _g.refused = True
        JOBS[s["id"]] = dict(state="error", done=0, total=0,
                             error="This session is being deleted, so its gallery stays down.")
        return redirect(back)

    def gallery_brand(s):

        h = q("SELECT name FROM households WHERE id=?", (s["household_id"],), one=True)
        when = ""
        early_ = app.jinja_env.globals.get("shot_early")
        shot_ = (early_(s) if callable(early_) else None) or s["shoot_date"]
        if shot_:
            d_ = date.fromisoformat(shot_[:10])
            when = f"{d_:%B} {d_.day}, {d_.year}"
        label = ctx.C.doc_label(s["type"])

        eid = (s["event_id"] if "event_id" in s.keys() else None) or (s["payer_event"] if "payer_event" in s.keys() else None)
        if eid:
            ev = q("SELECT rights, name FROM events WHERE id=?", (eid,), one=True)
            owns = bool(ev) and (ev["rights"] or "families") == "families"
            label = (ev["name"] if ev and ev["name"] else "") or label
        else:
            owns = ctx.licensed(s["id"])
        title = ((s["title"] if "title" in s.keys() else "") or "").strip()

        return dict(client=title or (h["name"] if h else ""), owns=owns, what=label, date=when, **studio_details())

    def studio_details():

        st = {k_: setting_(k_) for k_ in ("logo_png", "studio_name", "business_name", "photographer_name",
                                          "business_email", "business_phone", "business_website")}
        return dict(logo=st["logo_png"],
                    studio=st["studio_name"] or st["business_name"] or st["photographer_name"],
                    photographer=st["photographer_name"], email=st["business_email"], phone=st["business_phone"],
                    site=st["business_website"] if st["business_website"].startswith("https://") else "")

    def gallery_theme():

        import settings_io
        look = settings_io.clean_look(setting_("gallery_font"), setting_("gallery_bg"), "", "", 20)
        font, own = look["gallery_font"], (setting_("brand_font_400"), setting_("brand_font_300"))
        if font == "own" and not own[0]:
            font = "classic"
        return dict(font=font, light=bool(font == "own" and own[1]), colors=settings_io.palette(look["gallery_bg"]),
                    bg=look["gallery_bg"], own=own if font == "own" else ("", ""))

    def brand_fingerprint():

        d_ = studio_details()
        import settings_io
        t_ = gallery_theme()
        dark_logo = setting_("logo_dark_png")
        if settings_io.is_dark(t_["bg"]):
            logo = ("dark", dark_logo) if dark_logo else ("white", d_["logo"]) if d_["logo"] else ("", "")
        else:
            logo = ("", d_["logo"])

        def h(v_):
            return hashlib.sha256(v_.encode()).hexdigest()
        h_ = hashlib.sha256(json.dumps([d_["studio"], d_["photographer"], d_["email"], d_["phone"], d_["site"],
                                        logo[0], h(logo[1]), t_["font"], t_["light"], h(t_["own"][0]), h(t_["own"][1]),
                                        t_["colors"]], sort_keys=True).encode())
        return FP_KIND + h_.hexdigest()[:30]

    def sealed_details_differ(g, gid):

        m_ = OUT_ROOT / gid / "manifest.bin" if GID_OK.match(gid or "") else None
        try:
            at = m_.stat().st_mtime_ns if m_ else None
        except OSError:
            at = None
        if at is None:
            return None
        now_ = brand_fingerprint()
        hit = _SEALED_BRAND.get(gid)
        if hit and hit[0] == (at, now_):
            return hit[1]
        try:
            plain, _ = open_any(g["ekey"] or g["key"], m_.read_bytes(), "manifest.bin")
            sealed = (json.loads(plain) or {}).get("brand") or {}
            if not isinstance(sealed, dict):
                raise ValueError("no brand")
        except Exception:
            _SEALED_BRAND[gid] = ((at, now_), None)
            return None
        import settings_io
        d_ = studio_details()
        logo = settings_io.gallery_logo(setting_("gallery_bg"), d_["logo"], setting_("logo_dark_png"))
        differ = any(str(sealed.get(k_) or "") != (d_[k_] or "") for k_ in ("studio", "photographer", "email", "phone", "site")) \
            or str(sealed.get("logo") or "") != (logo or "") or look_differs(sealed.get("theme"), gid)
        _SEALED_BRAND[gid] = ((at, now_), differ)
        return differ

    def look_differs(sealed, gid):

        if not isinstance(sealed, dict):
            return False
        t_ = gallery_theme()
        if sealed.get("font") and sealed["font"] != t_["font"]:
            return True
        if isinstance(sealed.get("colors"), dict) and \
                {k_: str(v_) for k_, v_ in sealed["colors"].items()} != {k_: str(v_) for k_, v_ in t_["colors"].items()}:
            return True
        if t_["font"] == "own" and sealed.get("font") == "own":
            if bool(sealed.get("light")) != t_["light"]:
                return True
            import base64 as _b64
            for name_, now_ in ((THEME_FONT_FILE, t_["own"][0]), (THEME_FONT_LIGHT, t_["own"][1])):
                try:
                    have_ = (OUT_ROOT / gid / name_).read_bytes()
                    if now_ and have_ != _b64.b64decode(now_):
                        return True
                except (OSError, ValueError):
                    pass
        return False

    def details_changed(s, g, fp_now=None):

        if not (g and g["built_at"]) or adopted_old(g) or (g["upload_state"] or "") == "removed" or g["removed_at"]:
            return False
        gid = s["gallery_id"] or ""
        if GID_OK.match(gid) and is_download(gid) != (wants_download(s) or is_adopted(g)):
            return False
        fp_ = g["brand_fp"] if "brand_fp" in g.keys() else None
        if fp_ and fp_.startswith(FP_KIND):
            return fp_ != (fp_now or brand_fingerprint())
        return bool(sealed_details_differ(g, gid))

    def rebuild_fields(s, g):

        if FOLDERS and g["source_dir"]:
            p_ = in_photos(g["source_dir"])
            try:
                if p_ is not None and p_.is_dir() and list_jpegs(p_):
                    return {"source_dir": g["source_dir"]}
            except OSError:
                pass
        n_fin = len(uploaded(s["id"], "final"))
        if build_from_finals(s, n_fin):
            if n_fin:
                return {"from": "finals"}
            upto_ = g["built_upto"] if "built_upto" in g.keys() else None
            if needs_finals(s) and upto_ and upto_ <= (newest_upload(s["id"], "export", sealed_too=True) or "") \
                    and uploaded(s["id"]):
                return {"from": "uploads", "proofs_ok": "1"}

            return None
        return {"from": "uploads"} if uploaded(s["id"]) else None

    def deliver_originals():

        r_ = q("SELECT value FROM settings WHERE key='deliver_originals'", one=True)
        return bool(r_ and r_["value"] == "1")

    def originals_keep_gps():

        r_ = q("SELECT value FROM settings WHERE key='deliver_originals_gps'", one=True)
        return bool(r_ and r_["value"] == "1")

    def setting_(k):
        r_ = q("SELECT value FROM settings WHERE key=?", (k,), one=True)
        return (r_["value"] if r_ and r_["value"] else "").strip()

    def base_url():
        r = q("SELECT value FROM settings WHERE key='gallery_base_url'", one=True)
        u = (r["value"] if r and r["value"] else DEFAULT_BASE_URL).strip()
        return u if u.endswith("/") else u + "/"

    def gallery_link(session_id):
        s = q("SELECT gallery_id FROM sessions s WHERE id=? AND s.delivery IS NULL", (session_id,), one=True)
        g = gal(session_id)
        if not s or not g or not (g["built_at"] or is_adopted(g)) or not s["gallery_id"]:
            return None
        cw = bool(g["ekey"]) and g["ekey"] != g["key"]
        return f"{base_url()}{s['gallery_id']}/#k={g['key']}" + ("&c=1" if cw else "")

    app.config["gallery_link"] = gallery_link

    def in_photos(path):
        try:
            p = Path(path).expanduser().resolve()
        except (OSError, RuntimeError):
            return None
        root = PHOTOS_ROOT.resolve()
        return p if p == root or root in p.parents else None

    def src_dirs():
        out = []
        for base in (PHOTOS_ROOT / "export",):
            try:
                out += sorted(str(d_) + "/" for d_ in base.iterdir() if d_.is_dir() and not d_.name.startswith("."))
            except OSError:
                pass
        return out[:200]

    def uploaded(sid, kind="export"):

        import photostore
        con = ctx.connect()
        try:
            sel = photostore.selection(con, sid)
        finally:
            con.close()
        rows = [e_["current"] for e_ in sel if e_["current"]["state"] == "done"
                and (kind != "final" or e_["versions"] or "retouched" in photostore.marks_of(e_["item"]))]
        return [(r["name"], (lambda r=r: io.BytesIO(photostore.plain_bytes(r)))) for r in rows]

    def delivery_set(sid):

        return uploaded(sid)

    app.config["gallery_delivery_set"] = delivery_set

    def _kinds(kind):

        return ("export", "version") if kind == "export" else ("version",) if kind == "final" else (kind,)

    def sealed_selection(sid):

        r_ = q("SELECT COUNT(*) n FROM photo_files WHERE session_id=? AND kind IN ('export', 'version') AND state='sealed'",
               (sid,), one=True)
        return r_["n"] if r_ else 0

    def nothing_to_build_notice(sid, plain):

        return SEALED_WORDS if sealed_selection(sid) and not uploaded(sid) else plain

    def newest_upload(sid, kind, sealed_too=False):

        ks = _kinds(kind)
        st_ = "state IN ('done', 'sealed')" if sealed_too else "state='done'"
        r_ = q(f"SELECT MAX(done_at) m FROM photo_files WHERE session_id=? AND kind IN ({','.join('?' * len(ks))}) AND {st_}",
               (sid,) + ks, one=True)
        return r_["m"] if r_ else None

    def retouch_in(sid, gid):

        settle_ = app.config.get("retouch_delivered")
        if is_download(gid) and callable(settle_) and not new_since_build(session(sid), gal(sid), "export"):
            settle_(sid)

    DOWNLOAD_TASK = "Send the client the download link"

    def tell_download(sid, gid):

        s = session(sid)
        if not (is_download(gid) and s and (picks_in(s) or s["first_visit"] or s["letter_mailed"])):
            return
        if not q("SELECT 1 FROM tasks WHERE session_id=? AND title=?", (sid, DOWNLOAD_TASK), one=True):
            x("INSERT INTO tasks (id, session_id, title, due, sort, stage, own) VALUES (?,?,?,?,999,?,1)",
              (ctx.next_id("tasks"), sid, DOWNLOAD_TASK, date.today().isoformat(), s["stage"]))

    def new_since_build(s, g, kind):

        if not (g and g["built_at"]):
            return 0
        upto = g["built_upto"] if "built_upto" in g.keys() else None
        ks = _kinds(kind)
        in_ = f"kind IN ({','.join('?' * len(ks))})"
        if upto:
            r_ = q(f"SELECT COUNT(*) n FROM photo_files WHERE session_id=? AND {in_} AND state='done' AND done_at > ?",
                   (s["id"],) + ks + (upto,), one=True)
        else:
            r_ = q(f"SELECT COUNT(*) n FROM photo_files WHERE session_id=? AND {in_} AND state='done' AND date(done_at, 'localtime') > ?",
                   (s["id"],) + ks + (g["built_at"][:10],), one=True)
        return r_["n"] if r_ else 0

    def dress(brand):

        import settings_io
        look = settings_io.clean_look(*(setting_(k_) for k_ in ("gallery_font", "gallery_bg", "proof_mark",
                                                                 "proof_mark_text", "proof_mark_strength")))
        brand["theme"] = dict(font=look["gallery_font"], colors=settings_io.palette(look["gallery_bg"]))
        global OWN_FONT
        import base64 as _b64
        own_ = tuple(_b64.b64decode(v_) if v_ else None for v_ in (setting_("brand_font_400"), setting_("brand_font_300")))
        OWN_FONT = lambda: own_
        brand["logo"] = settings_io.gallery_logo(look["gallery_bg"], brand.get("logo") or "", setting_("logo_dark_png"))
        return look

    app.config["gallery_build_now"] = lambda sid: start_build(sid, "uploads", "", "1", sync=True)

    @app.post("/session/<int:sid>/gallery/build", endpoint="build_gallery")
    def build_gallery(sid):
        ask_ = ask_first(sid, url_for("build_gallery", sid=sid)) if request.form.get("from") in ("uploads", "finals") or not FOLDERS else None
        if ask_ is not None:
            return ask_
        return start_build(sid, request.form.get("from"), request.form.get("source_dir", "").strip(),
                           request.form.get("proofs_ok"), then_upload=bool(request.form.get("then_upload")) and has_host())

    def ask_first(sid, action):

        s = session(sid)
        if request.form.get("as_is") or being_deleted(s) or not uploaded(sid):
            return None
        asks = app.config["without_them"](sid)
        dropped_ = app.config.get("retouch_dropped")
        if (wants_download(s) or is_adopted(gal(sid))) and not request.form.get("proofs_ok") and uploaded(sid, "final") \
                and not (callable(dropped_) and dropped_(sid)):
            st = app.jinja_env.globals["retouch_state"](s)
            left = [p_["name"] or p_["note"] for p_ in st["picks"] if not p_["done"]]
            if left:
                asks.append((f"{len(left)} of {st['n']} {'photo' if st['n'] == 1 else 'photos'} {'is' if len(left) == 1 else 'are'}n't retouched yet",
                             "Still to retouch: " + ", ".join(left[:10]) + (f" and {len(left) - 10} more" if len(left) > 10 else "")
                             + ". Built now, your client gets " + ("it" if len(left) == 1 else "them") + " as uploaded before."))
        if not asks:
            return None
        return app.config["ask_without"](sid, asks, action, url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery",
                                         "Build it anyway")

    def start_build(sid, frm, source_dir, proofs_ok, adopt=None, sync=False, then_upload=False, undo_word=None):

        s = session(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if being_deleted(s):
            return refuse_deleting(s, back)
        gid, g = ensure(s)
        if adopt is not None:
            src, upto = adopt["src"], adopt.get("upto")
            x("UPDATE galleries SET source_dir='' WHERE session_id=?", (sid,))
        elif frm in ("uploads", "finals") or not FOLDERS:

            up_fin_, up_ = newest_upload(sid, "final"), newest_upload(sid, "export")
            finals = uploaded(sid, "final")
            if needs_finals(s) and not finals and not proofs_ok:

                JOBS[sid] = dict(state="error", done=0, total=0, error=NO_VERSIONS_YET)
                return redirect(back)
            if build_from_finals(s, len(finals)) and finals:
                src = delivery_set(sid)
                upto = max(u_ for u_ in (up_fin_, up_) if u_)
            else:
                src = uploaded(sid)
                upto = up_
            if not src:
                JOBS[sid] = dict(state="error", done=0, total=0,
                                 error=nothing_to_build_notice(sid, "No edited photos uploaded yet: drop them in Photos first."))
                return redirect(back)
            x("UPDATE galleries SET source_dir='' WHERE session_id=?", (sid,))
        else:
            src = in_photos(source_dir)
            if src is None:
                JOBS[sid] = dict(state="error", done=0, total=0, error="Folder must be under " + str(PHOTOS_ROOT))
                return redirect(back)
            x("UPDATE galleries SET source_dir=? WHERE session_id=?", (str(src) + "/", sid))
            upto = None
        word = (s["gallery_codeword"] if "gallery_codeword" in s.keys() else "") or ""
        fixed = g["cw_fixed"] if "cw_fixed" in g.keys() else None
        if redo_flag(g) and not codeword_made(word):

            JOBS[sid] = dict(state="error", done=0, total=0, error=REDO_WORDS)
            return redirect(back)
        if not fixed and not g["built_at"] and not off_flag(g) and not redo_flag(g) and adopt is None \
                and ctx.C.link_alone(s["type"]):

            x("UPDATE sessions SET gallery_codeword='' WHERE id=?", (sid,))
            x("UPDATE galleries SET cw_off=1, cw_redo=0, cw_tell=0 WHERE session_id=?", (sid,))
            ctx.audit(f"The gallery opens with the link alone: the setting for "
                      f"{ctx.C.SESSION_TYPES.get(s['type'], s['type'])}", sid=sid, who="Lumen Aureum")
            word, g = "", gal(sid)
        if not fixed and not codeword_made(word) and not off_flag(g):

            typed_ = bool(norm_codeword(word))
            word = suggest_codeword()
            x("UPDATE sessions SET gallery_codeword=? WHERE id=?", (word, sid))
            if typed_:
                x("UPDATE galleries SET cw_tell=1 WHERE session_id=?", (sid,))
                ctx.audit("The gallery passphrase typed by hand was replaced by one the app made (galleries now always "
                          "use one). The client needs the new passphrase.", sid=sid, who="Lumen Aureum")
        key = codeword_key(g["key"], cw_id(g, gid), word)
        if fixed and not redo_flag(g) and not (off_flag(g) and not norm_codeword(word)) and (
                fixed == "none" or (g["ekey"] or "") not in ("", key)):

            JOBS[sid] = dict(state="error", done=0, total=0,
                             error="This gallery is already online " + ("without a passphrase" if fixed == "none" else "with its passphrase")
                                   + ", so that stays as it is: the link you sent keeps working.")
            return redirect(back)
        with LOCK:
            if JOBS.get(sid, {}).get("state") == "running" or sid in UPDATING:
                return redirect(back)
            JOBS[sid] = dict(state="running", done=0, total=0, error="", label="")

        em = q("SELECT value FROM settings WHERE key='business_email'", one=True)

        from vault import web as VW
        host_type = (VW.config().get("gallery_host") or {}).get("type", "")
        download = wants_download(s) or is_adopted(g)
        picks_cfg = dict(retouch=ctx.C.RETOUCH_PICKS, market=0 if s["portfolio_no"] else ctx.C.MARKETING_PICKS,
                         email=(em["value"] if em else ""), ref=gid,
                         post=host_type in ("sftp", "local"))
        dropped_ = app.config.get("retouch_dropped")
        if download or ((not ctx.C.OFFER_RETOUCH or (callable(dropped_) and dropped_(s["id"]))) and not picking_type(s)):

            picks_cfg = dict(post=picks_cfg["post"])
        off = q("SELECT value FROM settings WHERE key='credit_off'", one=True)
        credit = "" if off and off["value"] == "1" else ctx.C.CREDIT
        originals = deliver_originals() and download and not is_adopted(g)
        keep_gps = originals and originals_keep_gps()
        brand = gallery_brand(s)
        brand_fp = brand_fingerprint()
        if adopt is not None and adopt.get("title") and not ((s["title"] if "title" in s.keys() else "") or "").strip():
            brand["client"] = adopt["title"]
        look = dress(brand)
        keep_ = app.config.get("prints_keep_full")
        keep_full = bool(not download and not is_adopted(g) and callable(keep_) and keep_(s))
        if keep_full:
            picks_cfg = dict(post=picks_cfg["post"])
        mark = None
        if look["proof_mark"] and not download:
            logo_ = setting_("logo_png")
            mark = dict(style=look["proof_mark"], text=look["proof_mark_text"], strength=int(look["proof_mark_strength"]),
                        logo=base64.b64decode(logo_) if look["proof_mark"] == "corner" and logo_ else None)

        def run():
            import locks
            job = JOBS[sid]

            def progress(done, total):
                job["done"], job["total"] = done, total
            lk = locks.session(sid)
            lk.acquire()
            try:
                relink_ = app.config.get("prints_relink")
                with app.app_context():
                    relinked = relink_(sid) if callable(relink_) else None
                out, n, skipped = build(gid, src, key, progress, picks=picks_cfg, credit=credit, brand=brand, mark=mark,
                                        download=download, cws=cw_id(g, gid), keep_full=keep_full, originals=originals,
                                        keep_gps=keep_gps)
                if adopt is not None and skipped:
                    raise RuntimeError("Not every photo could be read (" + ", ".join(skipped[:5]) + "), so the gallery "
                                       "online was left as it is.")
                with app.app_context():
                    gone = not q("SELECT 1 FROM sessions WHERE id=?", (sid,), one=True) or (
                        q("SELECT 1 FROM sqlite_master WHERE name='retention'", one=True)
                        and q("SELECT 1 FROM retention WHERE session_id=? AND purged_at IS NOT NULL", (sid,), one=True))
                    if gone:
                        shutil.rmtree(out, ignore_errors=True)
                        raise RuntimeError("the session's photos were deleted while the gallery was building")
                    x("""UPDATE galleries SET built_at=?, n_files=?, out_dir=?, ekey=?, proof=?, built_upto=?, brand_fp=?,
                         meta_trim=1 WHERE session_id=?""", (date.today().isoformat(), n, str(out) + "/", key,
                                                            what_built(sid, bool(mark), download),
                                                            upto, brand_fp, sid))
                    if relinked:
                        relinked()
                    x("UPDATE sessions SET gallery_built=? WHERE id=?", (date.today().isoformat(), sid))
                    ctx.audit(("Download gallery" if download else "Gallery") + f" built: {n} photos encrypted"
                              + (f"; left out ({SKIPPED_WORDS}): {skipped_list(skipped)}" if skipped else ""),
                              sid=sid, who="Lumen Aureum",
                              data=json.dumps(dict(left_out=skipped)) if skipped else "")
                    ctx.advance(sid)
                    live = q("SELECT 1 FROM galleries WHERE session_id=? AND upload_state='up' AND removed_at IS NULL",
                             (sid,), one=True)
                    waits = final_waits(sid) if live else 0
                if live and online_download(gid) == download and not waits:

                    try:
                        if not ctx.hooks.guard("gallery_upload", lambda: do_update(sid, gid), sid=sid, gallery_id=gid,
                                               n_files=n, update=True, kind="update",
                                               summary=held_summary("update", n)):
                            job.update(done=0, total=0, label="Updating the copy online")
                            do_update(sid, gid, job)
                    except Exception as e_:
                        app.logger.exception("gallery update")
                        with app.app_context():
                            x("UPDATE galleries SET upload_error=? WHERE session_id=?", (errtext.scrub(e_), sid))
                job["state"] = "done"
                if skipped:
                    job["error"] = f"Left out, {SKIPPED_WORDS}: " + skipped_list(skipped)
                if then_upload and not live:
                    with app.app_context():
                        start_upload(sid)
            except Exception as e:
                app.logger.exception("gallery build failed")
                job.update(state="error", error=app.config["disk_full_said"](e, "the gallery was not built.")
                           or str(e) or e.__class__.__name__)
                if undo_word:
                    try:
                        with app.app_context():
                            x("UPDATE sessions SET gallery_codeword=? WHERE id=? AND gallery_codeword=?",
                              (undo_word[0], sid, undo_word[1]))
                    except Exception:
                        app.logger.exception("gallery passphrase put back")
                try:
                    with app.app_context():
                        ctx.audit(f"Gallery build failed: {job['error']}", sid=sid, who="Lumen Aureum")
                except Exception:
                    app.logger.exception("gallery audit failed")
            finally:
                lk.release()
                release_memory()

        if sync:
            run()
        else:
            threading.Thread(target=run, name=f"gallery-{sid}", daemon=True).start()
        return redirect(back)

    def adopt_offer(s):

        if s["stage"] in ("closed", "lost") or not has_host():
            return False
        g_ = gal(s["id"])
        return not (g_ and (g_["built_at"] or is_adopted(g_) or (g_["upload_state"] or "") not in ("", "error")))

    app.jinja_env.globals["gallery_adopt_offer"] = adopt_offer

    def adopt_close(s):

        t_ = date.today()
        return dict(until=(t_ + timedelta(days=gdays(s["id"]))).isoformat(), tomorrow=(t_ + timedelta(days=1)).isoformat())

    app.jinja_env.globals["gallery_adopt_close"] = adopt_close

    def adopt_source(s):

        n_up = len(uploaded(s["id"]))
        if n_up:
            return dict(kind="uploads", n=n_up, words=f"the {n_up} photo{'' if n_up == 1 else 's'} in the selection here")
        return dict(kind="gallery", n=0, words="the photos in the gallery itself, taken back out with its key")

    def _host_cfg():
        from vault import web as VW
        return VW.config().get("gallery_host")

    def adopt_refused(sid, why, back, screen=None):
        from flask import g as _g, session as _fs
        _g.refused = True
        _fs["notice"] = "Not adopted: " + (screen or why)
        _fs["notice_refused"] = True
        ctx.audit("Adopting a gallery refused: " + why, sid=sid)
        return redirect(back)

    @app.post("/session/<int:sid>/gallery/adopt", endpoint="gallery_adopt")
    def gallery_adopt(sid):

        from flask import session as _fs
        s = session(sid)
        back = ctx.safe_back(request.form.get("back")) or url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if being_deleted(s):
            return adopt_refused(sid, "this session is being deleted.", back)
        if not adopt_offer(s):
            return adopt_refused(sid, "this session already has a gallery, or galleries have no web host set up.", back)
        if _running(STRAYS_JOB):
            return adopt_refused(sid, "gallery folders this studio doesn't know are being removed from the web host. "
                                      "Try again once that has finished.", back)
        tomorrow_ = date.today() + timedelta(days=1)
        until_in = (request.form.get("until") or "").strip()
        try:
            until_ = date.fromisoformat(until_in) if until_in else date.today() + timedelta(days=gdays(sid))
        except ValueError:
            return adopt_refused(sid, "the closing day isn't a date.", back)
        if until_ < tomorrow_:
            return adopt_refused(sid, f"the closing day must be {ctx.nice(tomorrow_.isoformat())} or later.", back)
        import upgrade_140
        if not upgrade_140.finished(q):
            return adopt_refused(sid, "the galleries online are still being updated to 1.4. Try again once that has finished.", back)
        try:
            gid, key = adopt_link(request.form.get("link", ""), base_url())
            other = q("""SELECT h.name FROM sessions s JOIN households h ON h.id=s.household_id
                         WHERE s.gallery_id=? OR s.id IN (SELECT session_id FROM galleries WHERE link_was=?)""", (gid, gid), one=True)
            if other:
                raise AdoptRefused("that gallery already belongs to another session.",
                                   screen=f"that gallery already belongs to a session of {other['name']}.")
            if (OUT_ROOT / gid).exists():
                raise AdoptRefused("a gallery with that folder name is already kept here.")
            try:
                host = gallery_host()
                import hostfiles
                b = hostfiles.unwrap(host)
                with b.session():
                    here = b.stat(f"{gid}/index.html") is not None
            except AdoptRefused:
                raise
            except Exception as e:
                raise AdoptRefused("the app can't reach your web host (" + errtext.words(e, 120) + ").")
            if not here:
                raise AdoptRefused(f"there is no gallery folder {gid} on this studio's web host ({host_label(_host_cfg())}), "
                                   "so the app can't look after it.")
            adopt_write_check(host, gid)
            m, fmt = adopt_manifest(host, gid, key)
            first = m["items"][0]
            blob = _raw_get(b, f"{gid}/{first.get('t') or first['f']}", hostfiles.PHOTO_MAX)
            if blob is None:
                raise AdoptRefused("the gallery's first photo is missing on the web host.")
            try:
                open_any(key, blob, first.get("t") or first["f"])
            except Exception:
                raise AdoptRefused("the key opens the gallery's list but not its photos.")
            seen = seen_at(gid)
        except AdoptRefused as e:
            why = str(e)
            return adopt_refused(sid, why[:1].lower() + why[1:], back, screen=e.screen)
        except Exception as e:
            app.logger.exception("adopt a gallery")
            return adopt_refused(sid, "the check could not finish (" + errtext.words(e, 120) + ").", back)
        n = len(m["items"])
        today_ = date.today().isoformat()
        g_ = gal(sid)
        if g_ is None:
            x("INSERT INTO galleries (session_id, key) VALUES (?,?)", (sid, key))
        want_days = gdays(sid) * (2 if s["extension_used"] else 1)

        x("""UPDATE galleries SET key=?, ekey=?, cw_fixed='none', cw_redo=1, built_at=NULL, n_files=?, out_dir='', source_dir='',
             upload_state='up', uploaded_at=?, removed_at=NULL, dark_at=NULL, upload_error='', host_fp=?, link_base=?,
             sealed_gen=0, page_set=NULL, limits_days=?, limits_contact=?, picks_hash='', draft_n=NULL, draft_at=NULL,
             proof=0, built_upto=NULL, adopted=?, adopted_old=1, adopted_fmt=?, adopt_until=? WHERE session_id=?""",
          (key, key, n, today_, host_fingerprint(), base_url(), want_days, contact_email(), today_, fmt,
           until_.isoformat(), sid))
        x("UPDATE sessions SET gallery_id=? WHERE id=?", (gid, sid))
        (OUT_ROOT / gid).mkdir(parents=True, exist_ok=True)
        (OUT_ROOT / gid / DL_MARK).write_text("1\n")
        mark_online(gid)
        title = str(m.get("title") or "").strip()
        ctx.audit(f"Gallery adopted from the web host: {base_url()}{gid}/ ({n} photo{'' if n == 1 else 's'}"
                  + (f", “{title[:80]}”" if title else "") + (", built in the format from before 1.4" if fmt == "pre-1.4"
                                                               else ", made outside this app") + "). Download only, no picks, prints "
                  "off; checked: on this studio's web host, the app writes there with its own login, the link's key "
                  f"opens it. Nothing on the web host was changed. It closes after {ctx.nice(until_.isoformat())}.", sid=sid)
        if seen:

            local, delivered, _ = checked_seen_day(seen)
            x("UPDATE sessions SET first_visit=COALESCE(first_visit, ?), sd_shipped=COALESCE(sd_shipped, ?) WHERE id=?",
              (local, delivered, sid))
            ctx.audit(f"The families first opened the adopted gallery {ctx.nice(local)}",
                      sid=sid, who="Lumen Aureum")
        _fs["notice"] = ("Gallery adopted. Nothing on your web host changed. To rebuild it, press Bring this "
                         "gallery up to date.")
        return redirect(back)

    @app.post("/session/<int:sid>/gallery/bring-up-to-date", endpoint="gallery_bring_up_to_date")
    def gallery_bring_up_to_date(sid):

        from flask import g as _g, session as _fs
        s = session(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        g_ = gal(sid)
        if not (g_ and adopted_old(g_) and g_["upload_state"] == "up" and not g_["removed_at"]):
            _g.refused = True
            _fs["notice"] = "This gallery is already up to date."
            return redirect(back)
        if being_deleted(s):
            return refuse_deleting(s, back)
        gid, key = s["gallery_id"], g_["key"]
        try:
            host = gallery_host()
            m, fmt = adopt_manifest(host, gid, key)
            src_ = adopt_source(s)
            if src_["kind"] == "uploads":
                src, upto = uploaded(sid), newest_upload(sid, "export")
            else:
                import hostfiles
                b = hostfiles.unwrap(host)
                with b.session():
                    gone = [it.get("o") or it["f"] for it in m["items"] if b.stat(f"{gid}/{it.get('o') or it['f']}") is None]
                if gone:
                    raise AdoptRefused(f"{len(gone)} of the gallery's photos are missing on the web host; upload the "
                                       "photos to the selection here and try again.")
                src, upto = pulled_back(host, gid, key, m), None
        except AdoptRefused as e:
            JOBS[sid] = dict(state="error", done=0, total=0, error=str(e))
            ctx.audit("Bringing the adopted gallery up to date stopped before anything changed: " + str(e), sid=sid)
            return redirect(back)
        except Exception as e:
            app.logger.exception("bring an adopted gallery up to date")
            JOBS[sid] = dict(state="error", done=0, total=0, error="The gallery online could not be read: " + errtext.words(e, 160))
            return redirect(back)
        ctx.audit(f"Bringing the adopted gallery up to date (read and checked first, format "
                  f"{'from before 1.4' if fmt == 'pre-1.4' else fmt}): built from {src_['words']}, same link and key", sid=sid)
        return start_build(sid, None, "", None, adopt=dict(src=src, upto=upto, title=str(m.get("title") or "").strip()[:120]))

    def photos_home_source(s, g):

        from vault import backends as B
        gid = s["gallery_id"] or ""
        if not GID_OK.match(gid):
            return None
        tries = []
        if (OUT_ROOT / gid / "manifest.bin").is_file():
            try:
                tries.append(B.LocalBackend(str(OUT_ROOT), marked=False))
            except Exception:
                pass
        if has_host():
            tries.append(gallery_host())
        for b_ in tries:
            for k_ in [k for k in (g["ekey"], g["key"]) if k]:
                try:
                    m_, _ = adopt_manifest(b_, gid, k_)
                    return b_, k_, m_
                except Exception:
                    continue
        return None

    def photos_home_offer(s, g):

        if not (g and is_adopted(g)) or s["stage"] == "lost" or being_deleted(s):
            return False
        return not (g["photos_home_at"] if "photos_home_at" in g.keys() else None)

    def photos_home_run(sid, gid, b_, key, m_):

        job = JOBS[sid]
        added = had = 0
        try:
            items = pulled_back(b_, gid, key, m_)
            job.update(total=len(items))
            store = app.config["store_photo"]
            for i, (nm, opener) in enumerate(items, 1):
                data = opener().getvalue()
                with app.app_context():
                    got = store(sid, "export", nm, data)
                added += got == "added"
                had += got == "had"
                job.update(done=i, label=f"Copying the photos back: {i} of {len(items)}")
            with app.app_context():
                x("UPDATE galleries SET photos_home_at=? WHERE session_id=?", (date.today().isoformat(), sid))
                ctx.audit(f"Copied the adopted gallery's {len(items)} photos back as this session's edited photos"
                          + (f" ({had} were already here)" if had else "")
                          + ": the gallery's full-size copies, taken out with its key", sid=sid, who="Lumen Aureum")
            job.update(state="done")
        except Exception as e:
            app.logger.exception("bring the photos home %s", sid)
            job.update(state="error", error="The photos couldn't all be copied back: " + errtext.words(e, 160)
                       + (f". {added} {'was' if added == 1 else 'were'} copied; try again for the rest." if added else ". Try again."))

    @app.post("/session/<int:sid>/gallery/photos-home", endpoint="gallery_photos_home")
    def gallery_photos_home(sid):

        from flask import g as _g, session as _fs
        s = session(sid)
        g_ = gal(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if not photos_home_offer(s, g_) or (JOBS.get(sid) or {}).get("state") == "running":
            return redirect(back)
        src = photos_home_source(s, g_)
        if not src:
            _g.refused = True
            _fs["notice"] = "The gallery's photos couldn't be read here or on the web host, so nothing was copied."
            return redirect(back)
        JOBS[sid] = dict(state="running", done=0, total=0, error="", label="Copying the photos back")
        if os.environ.get("CRM_TESTING"):
            photos_home_run(sid, s["gallery_id"], *src)
        else:
            threading.Thread(target=photos_home_run, args=(sid, s["gallery_id"], *src), name="photos-home", daemon=True).start()
        return redirect(back)

    app.config.setdefault("quiet_endpoints", set()).update({"gallery_adopt", "gallery_bring_up_to_date", "gallery_photos_home"})

    app.config.setdefault("quiet_endpoints", set()).update({"picks_paste", "gallery_no_picks", "gallery_link_sent",
                                                            "gallery_reopen", "gallery_leave_closed"})
    app.config.setdefault("ep_words", {}).update({
        "galleries_move_go": "Started putting galleries on the new web host",
        "galleries_clear_old": "Started taking the old copies down from the earlier web host",
        "galleries_forget_host": "Forgot an earlier web host, gone for good",
        "gallery_back_online": "Put the gallery back online"})

    @app.post("/session/<int:sid>/gallery/no-picks", endpoint="gallery_no_picks")
    def gallery_no_picks(sid):

        s = session(sid)
        if request.form.get("go") and (may_skip_picks(s) or may_share(s)):
            ask_ = ask_first(sid, url_for("gallery_no_picks", sid=sid))
            if ask_ is not None:
                return ask_
        if may_skip_picks(s):
            ctx.audit(NO_PICKS_ACTION, sid=sid)
        elif may_share(s):
            ctx.audit(SHARE_ACTION, sid=sid)
        else:
            return redirect(url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery")
        if request.form.get("go") and not being_deleted(s) and (uploaded(sid) or uploaded(sid, "final")):

            return start_build(sid, "uploads", "", None, then_upload=has_host())
        return redirect(url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery")
    @app.post("/session/<int:sid>/picks/paste", endpoint="picks_paste")
    def picks_paste(sid):

        from flask import session as _fs
        s = session(sid)
        gr = q("SELECT key, ekey FROM galleries WHERE session_id=?", (sid,), one=True)
        if not gr:
            _fs["notice"] = "This session has no gallery, so there is nothing to check the email against."
            _fs["notice_refused"] = True
            return redirect(ctx.safe_back(request.form.get("back")) or url_for("client_stage", hid=s["household_id"]))
        pk, same, msg = read_picks_email(request.form.get("text", ""), gr["ekey"] or gr["key"])
        _fs["notice"] = ("Picks recorded. " + msg) if same else msg
        if not same:
            _fs["notice_refused"] = "warn"
        if pk is None:
            _fs["notice_refused"] = True
        if pk is not None:
            x("UPDATE sessions SET retouch_picks=?, favorites=?, veto=? WHERE id=?",
              ("\n".join(pk["retouch"]), ", ".join(pk["suggest"]), ", ".join(pk["veto"]), sid))
            ctx.audit("Picks recorded from the client's email" + (", as picked in the gallery" if same else
                      "; they differ from the gallery, so ask which are final"), sid=sid)
            if not same and not q("SELECT 1 FROM tasks WHERE session_id=? AND title=? AND done IS NULL",
                                  (sid, "Ask the client which picks are final"), one=True):
                x("INSERT INTO tasks (id, session_id, title, due, sort, stage, own) VALUES (?,?,?,?,999,?,1)",
                  (ctx.next_id("tasks"), sid, "Ask the client which picks are final", date.today().isoformat(), s["stage"]))
            ctx.advance(sid)
        return redirect(ctx.safe_back(request.form.get("back")) or url_for("session_edit", sid=sid) + "#delivery")

    @app.get("/session/<int:sid>/gallery/status", endpoint="gallery_status")
    def gallery_status(sid):
        j = JOBS.get(sid) or dict(state="idle", done=0, total=0, error="")
        u = UPDATING.get(sid)
        g_ = q("SELECT upload_state, n_files FROM galleries WHERE session_id=?", (sid,), one=True)
        n_ = (g_["n_files"] if g_ else 0) or 0
        if u and j.get("state") != "running":
            w_, d_, t_ = by_photo("Updating the copy online", u["done"], u["total"], n_)
            j = dict(state="running", done=d_, total=t_, error="", label=w_)
        up_ = UPLOADING.get(sid)
        if up_ and g_ and g_["upload_state"] == "uploading":
            w_, d_, t_ = by_photo("Putting the gallery online", up_["done"], up_["total"], n_)
            j = dict(j, up_label=w_ if up_["total"] else "Putting the gallery online", up_done=d_, up_total=t_)
        return jsonify(dict(j, upload=(g_["upload_state"] if g_ else "") or ""))

    def old_build_page(gid):

        from markupsafe import escape
        s_ = q("SELECT * FROM sessions WHERE gallery_id=?", (gid,), one=True)
        form_ = ""
        if s_:
            g_ = q("SELECT * FROM galleries WHERE session_id=?", (s_["id"],), one=True)
            if g_ is not None and not adopted_old(g_):
                src_ = (g_["source_dir"] or "") if "source_dir" in g_.keys() else ""
                fld_ = (f"<input type=hidden name=source_dir value=\"{escape(src_)}\">" if src_ else
                        f"<input type=hidden name=from value=\"{'finals' if build_from_finals(s_, len(uploaded(s_['id'], 'final'))) else 'uploads'}\">")
                form_ = (f"<form method=post action=\"{escape(url_for('build_gallery', sid=s_['id']))}\">{fld_}"
                         "<button style='font:inherit;padding:8px 16px;border-radius:8px'>Rebuild to preview</button></form>")
        return ("<!doctype html><html lang=en><meta charset=utf-8><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>Rebuild to preview</title>"
                "<div style='font:16px system-ui;margin:2em'><p>" + OLD_BUILD_WORDS + "</p>" + form_ + "</div>")

    @app.get("/gallery-preview/<gid>/", endpoint="gallery_preview")
    @app.get("/gallery-preview/<gid>/<path:p>", endpoint="gallery_preview_file")
    def gallery_preview(gid, p="index.html"):
        if not GID_OK.match(gid):
            abort(404)
        if p in ("seen.php", "picks.php"):
            return ("", 204)
        if p == "gate.php":
            p = request.args.get("f", "")
            if not re.fullmatch(r"(?:[0-9a-f]{24}|manifest)\.bin", p):
                abort(404)
        if re.fullmatch(r"[0-9a-f]{24}\.bin", p) and not (OUT_ROOT / gid / p).is_file():
            import hostfiles
            proof = folder_proof(gid)
            p = next((n for n in ("manifest.bin", "offer.bin") if proof and hostfiles.name_for(proof, n) == p), p)
        if p == "index.html":
            built = OUT_ROOT / gid / "index.html"
            if built.is_file() and _script_hashes(built.read_text(errors="replace")) != VIEWER_SCRIPT_HASHES:

                return old_build_page(gid), 200
        r = send_from_directory(OUT_ROOT / gid, p)
        r.headers["Cache-Control"] = "no-store"
        r.headers["Referrer-Policy"] = "no-referrer"
        if p == "index.html":
            r.headers["Content-Security-Policy"] = ctx.csp(VIEWER_SCRIPT_HASHES)
        return r

    def give_up(sid, words=""):

        with app.app_context():
            x("UPDATE galleries SET upload_state='', upload_error=? WHERE session_id=? AND upload_state='awaiting'",
              ((words or "").strip()[:200], sid))

    def do_upload(sid, gid, replace=False, held=False):

        with app.app_context():
            s_ = q("SELECT id, household_id FROM sessions WHERE id=?", (sid,), one=True)
            if not s_ or being_deleted(s_):
                return
            app.config["remember_offered"](sid)
            was = q("SELECT removed_at FROM galleries WHERE session_id=?", (sid,), one=True)
            back_up = bool(was and was["removed_at"])

        con_ = ctx.connect()
        try:
            n_ = con_.execute("""UPDATE galleries SET upload_state='uploading', upload_error='' WHERE session_id=?
                                 AND (NOT ? OR upload_state='awaiting' OR (? AND upload_state='up' AND removed_at IS NULL))""",
                              (sid, 1 if held else 0, 1 if replace else 0)).rowcount
            con_.commit()
        finally:
            con_.close()
        if n_ != 1:
            return
        try:
            fp_up = host_fingerprint()
        except Exception:
            fp_up = ""
        try:
            with app.app_context():
                gid = upgrade_first(sid) or gid

            if replace:
                delete_gallery(gid)
                with app.app_context():
                    x("UPDATE galleries SET draft_n=NULL, draft_at=NULL, prune_due=NULL WHERE session_id=?", (sid,))
            with app.app_context():
                ext = (q("SELECT extension_used FROM sessions WHERE id=?", (sid,), one=True) or {"extension_used": 0})["extension_used"]
                days_ = gdays(sid)
            with app.app_context():
                link_base_now = base_url()
            until_ = once_ = None
            if back_up:
                with app.app_context():
                    rp = q("SELECT restore_days, restore_once FROM galleries WHERE session_id=?", (sid,), one=True)
                once_ = [n for n in ((rp["restore_once"] if rp else "") or "").split(",") if n]
                until_ = (date.today() + timedelta(days=(rp["restore_days"] if rp and rp["restore_days"] else days_ * (2 if ext else 1)))).isoformat()
            else:
                with app.app_context():
                    ra = q("SELECT adopt_until, restored_at FROM galleries WHERE session_id=?", (sid,), one=True)
                until_ = adopted_until(dict(adopt_until=ra["adopt_until"], restored_at=ra["restored_at"],
                                            extension_used=ext), days_) if ra else None
            with app.app_context():
                if back_up:
                    gen_ = new_gen()
                    x("UPDATE galleries SET close_gen=? WHERE session_id=?", (gen_, sid))
                else:
                    gen_ = ensure_gen(sid)
            UPLOADING[sid] = dict(done=0, total=0)

            def progress_(done, total):
                UPLOADING[sid] = dict(done=done, total=total)
            try:
                k = upload_gallery(gid, days_ * (2 if ext else 1),
                                   (date.today() + timedelta(days=ctx.C.GALLERY_UNOPENED_DAYS)).isoformat(), until=until_,
                                   once=once_, progress=progress_, gen=gen_)
            finally:
                UPLOADING.pop(sid, None)
            kept_names_ = [PICKS_FILE, DRAFT_FILE] + kept_device_names(gid)
            if (back_up or (not replace and any(kept_copy(gid, n_) for n_ in kept_names_))) \
                    and not is_download(gid):

                host_ = gallery_host()
                for name in kept_names_:
                    blob = kept_copy(gid, name)
                    if blob:
                        host_.put_stream(f"{gid}/{name}", io.BytesIO(blob), content_type="application/octet-stream")
            con_ = ctx.connect()
            try:
                n_ = con_.execute("""UPDATE galleries SET upload_state='up', uploaded_at=?, removed_at=NULL, dark_at=NULL, limits_contact=?, limits_until='',
                                     limits_gen=close_gen, client_closed_at=NULL, client_closed_seen=0,
                                     host_fp=?, link_base=?,
                                     moved_from=CASE WHEN host_fp IS NOT NULL AND host_fp != ? THEN host_fp ELSE moved_from END,
                                     restored_at=CASE WHEN ? THEN ? ELSE NULL END,
                                     restore_days=CASE WHEN ? THEN restore_days ELSE NULL END,
                                     restore_once=CASE WHEN ? THEN restore_once ELSE NULL END, sealed_gen=1,
                                     cw_fixed=COALESCE(cw_fixed, CASE WHEN ekey != '' AND ekey != key THEN 'word' ELSE 'none' END),
                                     meta_carries=CASE WHEN meta_trim=1 THEN 0 ELSE meta_carries END
                                     WHERE session_id=? AND upload_state='uploading'""", (date.today().isoformat(), contact_email(),
                                                                         host_fingerprint(), link_base_now, host_fingerprint(),
                                                                         1 if back_up else 0, date.today().isoformat(),
                                                                         1 if back_up else 0, 1 if back_up else 0, sid)).rowcount
                con_.commit()
            finally:
                con_.close()
            if n_ == 1:
                UP_AT[sid] = time.time()
            if n_ != 1:
                delete_gallery(gid)
                return
            mark_online(gid)
            with app.app_context():
                mark_page_set(sid)
                redo_done(sid)
                retouch_in(sid, gid)
                if not back_up:
                    tell_download(sid, gid)
                ctx.audit(("Download gallery" if is_download(gid) else "Gallery") + f" uploaded ({k} files)"
                          + (", in place of the one that was online" if replace else "")
                          + ((f", put back online for one download (until {ctx.nice(until_)} if it isn't used)" if once_ else
                              f", put back online until {ctx.nice(until_)}") if back_up else ""), sid=sid, who="Lumen Aureum")
        except Exception as e:
            app.logger.exception("gallery upload")

            con_ = ctx.connect()
            try:
                try:
                    from vault import web as VW
                    host_ = str((VW.config().get("gallery_host") or {}).get("host") or "")
                except Exception:
                    host_ = ""
                words_ = upload_problem(e, errtext.scrub(host_, 80))
                n_ = con_.execute("UPDATE galleries SET upload_state='error', upload_error=? WHERE session_id=? AND upload_state='uploading'",
                                  (words_, sid)).rowcount
                if n_ == 1 and fp_up:

                    at_ = con_.execute("SELECT host_fp FROM galleries WHERE session_id=?", (sid,)).fetchone()[0]
                    if not at_:
                        con_.execute("UPDATE galleries SET host_fp=? WHERE session_id=?", (fp_up, sid))
                    elif at_ != fp_up:
                        con_.execute("INSERT OR IGNORE INTO gallery_leftovers (gallery_id, host_fp, added) VALUES (?,?,?)",
                                     (gid, fp_up, date.today().isoformat()))
                con_.commit()
            finally:
                con_.close()
            if n_ != 1:
                try:
                    remove_from(gid, gallery_host())
                except Exception:
                    app.logger.exception("gallery upload %s: taken down meanwhile, and the host failed", gid)
                    with app.app_context():
                        try:
                            add_leftover(gid, host_fingerprint())
                        except Exception:
                            app.logger.exception("gallery leftover %s", gid)

    def redo_done(sid):

        g_ = gal(sid)
        if off_flag(g_) and g_["cw_fixed"] != "none" and (g_["ekey"] or g_["key"]) == g_["key"]:

            x("UPDATE galleries SET cw_fixed='none' WHERE session_id=?", (sid,))
            window_changed(sid)
            ctx.audit("The gallery is online without a passphrase, at the same link.", sid=sid, who="Lumen Aureum")
            return
        if not redo_flag(g_):
            return
        x("UPDATE galleries SET cw_redo=0, cw_fixed='word', cw_tell=1 WHERE session_id=?", (sid,))
        window_changed(sid)
        ctx.audit("The gallery is online with its new passphrase, at the same link. The client needs the new passphrase.",
                  sid=sid, who="Lumen Aureum")

    def do_update(sid, gid, job=None):

        with LOCK:
            if sid in UPDATING:
                return
            UPDATING[sid] = dict(done=0, total=0)
        try:
            with app.app_context():
                x("UPDATE galleries SET upload_error='' WHERE session_id=?", (sid,))

            n_photos = {}

            def progress(done, total):
                UPDATING[sid].update(done=done, total=total)
                if job is not None:
                    if "n" not in n_photos:
                        with app.app_context():
                            n_photos["n"] = (gal(sid) or {"n_files": 0})["n_files"] or 0
                    w_, d_, t_ = by_photo("Updating the copy online", done, total, n_photos["n"])
                    job.update(done=d_, total=t_, label=w_ + ". The client's link keeps working meanwhile.")
            with app.app_context():
                gid = upgrade_first(sid) or gid
                g_ = gal(sid)
                old_ = bool(g_ and is_adopted(g_) and g_["adopted_old"])
                if old_:
                    r_ = q("SELECT extension_used FROM sessions WHERE id=?", (sid,), one=True)
                    days_ = gdays(sid) * (2 if r_ and r_["extension_used"] else 1)
                    up_ = date.fromisoformat((g_["uploaded_at"] or date.today().isoformat())[:10])
                    a_until = closing_set(g_) or adopted_until(dict(adopt_until=g_["adopt_until"], restored_at=g_["restored_at"],
                                                 extension_used=r_["extension_used"] if r_ else 0), gdays(sid))
            if old_:
                k = upload_gallery(gid, days_, (up_ + timedelta(days=ctx.C.GALLERY_UNOPENED_DAYS)).isoformat(),
                                   progress=progress, until=a_until)
            else:
                k = upload_gallery(gid, progress=progress)
            with app.app_context():
                still = q("SELECT 1 FROM galleries WHERE session_id=? AND upload_state='up' AND removed_at IS NULL", (sid,), one=True)
            if not still:
                delete_gallery(gid)
                return
            mark_online(gid)
            with app.app_context():
                x("UPDATE galleries SET proof=0 WHERE session_id=? AND proof=?", (sid, AFTER_PICKING))
                mark_page_set(sid)
                redo_done(sid)
                retouch_in(sid, gid)
                x("UPDATE galleries SET meta_carries=0 WHERE session_id=? AND meta_trim=1", (sid,))
                if old_:
                    x("UPDATE galleries SET adopted_old=0, limits_days=?, limits_contact=? WHERE session_id=?",
                      (days_, contact_email(), sid))
                once_ = once_rebuilt(sid, gid)
            if old_:
                adopted_leftovers(gid)
            if once_ is not None:

                host_ = gallery_host()
                with app.app_context():
                    window_changed(sid, strict=True)
                if host_.stat(f"{gid}/once.txt") is not None:
                    host_.delete(f"{gid}/once.txt")
            try:
                gone_, bad_ = prune_host(gid)
            except Exception:
                app.logger.exception("gallery prune %s", gid)
                gone_, bad_ = 0, None
            with app.app_context():
                x("UPDATE galleries SET prune_due=? WHERE session_id=?", (_now_iso(PRUNE_GRACE_MIN) if bad_ is None else None, sid))
                ctx.audit(f"Gallery updated on the web ({k} files; {gone_} earlier file{'' if gone_ == 1 else 's'} removed"
                          + (f"; {len(bad_)} could not be removed: {', '.join(bad_[:5])}" if bad_ else "")
                          + ("; the earlier files are removed at the next check" if bad_ is None else "") + ")",
                          sid=sid, who="Lumen Aureum")
                if old_:
                    ctx.audit("Adopted gallery brought up to date: the same link and key, now with this release's page, "
                              "sealed format, credit, Download all, and closing notice", sid=sid, who="Lumen Aureum")
        except Exception as e:
            app.logger.exception("gallery update")
            with app.app_context():
                x("UPDATE galleries SET upload_error=? WHERE session_id=?",
                  (errtext.reach(e) if unreached(e) else upload_problem(e), sid))
        finally:
            with LOCK:
                UPDATING.pop(sid, None)

    @app.post("/session/<int:sid>/gallery/upload", endpoint="upload_gallery_req")
    def upload_gallery_req(sid):
        s = session(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        back = ctx.safe_back(request.form.get("back")) or back
        if being_deleted(s):
            return refuse_deleting(s, back)
        old_ = 0 if request.form.get("as_is") else old_build(s, gal(sid))
        if old_:
            from flask import session as _fs, g as _g
            _g.refused = True
            _fs["notice"] = OLD_BUILD.format(photos=f"{old_} photo" + ("" if old_ == 1 else "s")) + " Nothing was uploaded."
            _fs["notice_refused"] = True
            return redirect(back)
        start_upload(sid, early=bool(request.form.get("early")))
        return redirect(back)

    def old_build(s, g):

        gid = s["gallery_id"] or ""
        if not (g and g["built_at"]) or adopted_old(g) or (g["upload_state"] == "up" and not g["removed_at"] and online_is_current(gid)):
            return 0
        return new_photos(s, g, build_from_finals(s, len(uploaded(s["id"], "final"))))

    def retouched_online(sid):

        s, g = session(sid), gal(sid)
        if not (shares_link(s) and has_host()) or is_adopted(g):
            return None
        gid = s["gallery_id"] or ""
        return bool(g and g["upload_state"] == "up" and not g["removed_at"] and online_download(gid) and online_is_current(gid)
                    and not new_since_build(s, g, "export"))

    app.config["retouched_online"] = retouched_online

    def start_upload(sid, early=False):

        s = session(sid)
        g = gal(sid)
        if being_deleted(s):
            return
        if not g or not g["built_at"] or g["upload_state"] in ("awaiting", "uploading"):
            return
        if static_host():
            x("UPDATE galleries SET upload_error=? WHERE session_id=?", (S3_WORDS, sid))
            if g["upload_state"] not in ("up", "removed"):
                x("UPDATE galleries SET upload_state='error' WHERE session_id=?", (sid,))
            from flask import has_request_context
            if has_request_context():
                from flask import session as _fs
                _fs["notice"] = S3_WORDS
                _fs["notice_refused"] = True
            return
        replace = False
        if g["upload_state"] == "up" and not g["removed_at"]:
            gid = s["gallery_id"]
            if JOBS.get(sid, {}).get("state") == "running" or sid in UPDATING:
                from flask import g as _g
                _g.refused = True
                return
            if gid and not online_is_current(gid) and online_download(gid) != is_download(gid):
                replace = True
        if g["upload_state"] == "up" and not g["removed_at"] and not replace:
            gid = s["gallery_id"]
            if gid and not online_is_current(gid):
                owed_ = final_waits(sid)
                if owed_ and not early:
                    x("UPDATE galleries SET upload_error=? WHERE session_id=?",
                      (f"balance {ctx.money(owed_)} due - these photos are released on payment", sid))
                    return
                why_ = word_problem(gid)
                if why_:
                    x("UPDATE galleries SET upload_error=? WHERE session_id=?", (why_, sid))
                    return
                try:
                    if not ctx.hooks.guard("gallery_upload", lambda: do_update(sid, gid), sid=sid, gallery_id=gid,
                                           n_files=g["n_files"], update=True, kind="update",
                                           summary=held_summary("update", g["n_files"])):
                        threading.Thread(target=do_update, args=(sid, gid), name=f"gal-up-{sid}", daemon=True).start()
                except Exception as e:
                    x("UPDATE galleries SET upload_error=? WHERE session_id=?", ("held upload failed: " + errtext.words(e, 180), sid))
            return

        owed = ctx.deposit_held(sid) if proof_built(sid) else ctx.release_blocked(sid)
        if owed and not early:
            if replace:
                x("UPDATE galleries SET upload_error=? WHERE session_id=?",
                  (f"balance {ctx.money(owed)} due - the download gallery is released on payment", sid))
            else:
                x("UPDATE galleries SET upload_state='error', upload_error=? WHERE session_id=?",
                  (f"deposit {ctx.money(owed)} due - the proofs go online once it is in" if proof_built(sid) else
                   f"balance {ctx.money(owed)} due - the gallery is released on payment", sid))
            return
        gid = s["gallery_id"]
        word = (s["gallery_codeword"] if "gallery_codeword" in s.keys() else "") or ""
        if codeword_key(g["key"], cw_id(g, gid), word) != (g["ekey"] or g["key"]):
            x("UPDATE galleries SET upload_state=?, upload_error=? WHERE session_id=?",
              ("up" if replace else "error", WORD_STALE, sid))
            return
        if not codeword_made(word) and not (off_flag(g) and not norm_codeword(word)):
            x("UPDATE galleries SET upload_state=?, upload_error=? WHERE session_id=?",
              ("up" if replace else "error", REDO_WORDS if redo_flag(g) else NO_WORD, sid))
            return
        try:

            held_ = ctx.hooks.guard("gallery_upload", lambda: do_upload(sid, gid, replace, held=True), sid=sid,
                                    gallery_id=gid, n_files=g["n_files"], give_up=lambda words="": give_up(sid, words),
                                    kind="upload", summary=held_summary("upload", g["n_files"]))
            if held_:
                if not replace:

                    x("UPDATE galleries SET upload_state='awaiting', upload_error=? WHERE session_id=?",
                      (held_.strip()[:200] if isinstance(held_, str) else "", sid))
                return
        except Exception as e:
            x("UPDATE galleries SET upload_state='error', upload_error=? WHERE session_id=?", ("held upload failed: " + errtext.words(e, 180), sid))
            return
        threading.Thread(target=do_upload, args=(sid, gid, replace), name=f"gal-up-{sid}", daemon=True).start()
        return

    def opened_until(r):

        days = gdays(r["sid"]) * (2 if r["extension_used"] else 1)
        first = dl_start(r["sid"], r["sd_shipped"], r["first_visit"]) if online_download(r["gallery_id"]) else r["first_visit"]
        if not first or closing_set(r) or r["restored_at"] or adopted_until(r, days):
            return None
        return (date.fromisoformat(first[:10]) + timedelta(days=days)).isoformat()

    def restored_until(r, days):

        if not r["restored_at"]:
            return None
        n = r["restore_days"] if "restore_days" in r.keys() and r["restore_days"] else days
        return (date.fromisoformat(r["restored_at"][:10]) + timedelta(days=n)).isoformat()

    def restored_once(r):
        return [n for n in ((r["restore_once"] if "restore_once" in r.keys() else "") or "").split(",") if n] if r["restored_at"] else []

    def closing_set(r):

        v = r["close_on"] if "close_on" in r.keys() else None
        return v[:10] if v else None

    def adopted_until(r, usual):

        u = r["adopt_until"] if "adopt_until" in r.keys() else None
        if not u or ("restored_at" in r.keys() and r["restored_at"]):
            return None
        ext = "extension_used" in r.keys() and r["extension_used"]
        return (date.fromisoformat(u[:10]) + timedelta(days=usual if ext else 0)).isoformat()

    def adopted_end(sid):

        import sqlite3
        try:
            r = q("""SELECT g.adopt_until, g.restored_at, g.upload_state, g.removed_at, s.extension_used
                     FROM galleries g JOIN sessions s ON s.id=g.session_id WHERE g.session_id=?""", (sid,), one=True)
        except sqlite3.OperationalError:
            return None
        if not r or r["upload_state"] == "removed" or r["removed_at"]:
            return None
        u = adopted_until(r, gdays(sid))
        return date.fromisoformat(u) if u else None

    app.config["gallery_adopted_end"] = adopted_end

    def close_on_end(sid):

        import sqlite3
        try:
            r = q("SELECT close_on, upload_state, removed_at FROM galleries WHERE session_id=?", (sid,), one=True)
        except sqlite3.OperationalError:
            return None
        if not r or r["upload_state"] == "removed" or r["removed_at"] or not closing_set(r):
            return None
        return date.fromisoformat(closing_set(r))

    app.config["gallery_close_on"] = close_on_end

    @app.post("/session/<int:sid>/gallery/back-online", endpoint="gallery_back_online")
    def gallery_back_online(sid):

        s = session(sid)
        g = gal(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if being_deleted(s):
            return refuse_deleting(s, back)
        gid = s["gallery_id"] or ""
        if not (g and g["upload_state"] == "removed" and g["removed_at"] and GID_OK.match(gid)
                and (OUT_ROOT / gid / "manifest.bin").is_file()):
            return redirect(back)
        word_ = (s["gallery_codeword"] if "gallery_codeword" in s.keys() else "") or ""
        if not codeword_made(word_) and not (off_flag(g) and not norm_codeword(word_)):

            from flask import session as _fs, g as _g
            x("UPDATE galleries SET cw_redo=1 WHERE session_id=?", (sid,))
            _g.refused = True
            _fs["notice"] = REDO_WORDS
            return redirect(back)
        if request.form.get("mode") == "once":
            pieces = zip_pieces(gid, g["ekey"] or g["key"]) if gate_built(gid) else []
            if not pieces:
                return redirect(back)
            x("UPDATE galleries SET restore_days=?, restore_once=?, close_on=NULL WHERE session_id=?", (ONCE_DAYS, ",".join(pieces), sid))
        else:
            try:
                n = int(request.form.get("days") or 0)
            except ValueError:
                n = 0
            if not 1 <= n <= 365:
                return redirect(back)
            x("UPDATE galleries SET restore_days=?, restore_once=NULL, close_on=NULL WHERE session_id=?", (n, sid))
        return upload_gallery_req(sid)

    REOPEN_MIN_DAYS = SUNSET_DAYS

    def client_closed_row(sid):

        g_ = gal(sid)
        if not g_ or "client_closed_at" not in g_.keys() or not g_["client_closed_at"]:
            return None
        if g_["upload_state"] != "removed" or not g_["removed_at"]:
            return None
        return g_

    def reopen_days(g_):
        return max(REOPEN_MIN_DAYS, min(CLOSE_MAX_DAYS, int(g_["client_closed_days"] or 0)))

    @app.post("/session/<int:sid>/gallery/reopen", endpoint="gallery_reopen")
    def gallery_reopen(sid):

        from flask import session as _fs, g as _g
        s = session(sid)
        back = ctx.safe_back(request.form.get("back")) or url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if being_deleted(s):
            return refuse_deleting(s, back)
        g_ = client_closed_row(sid)
        gid = s["gallery_id"] or ""
        if not (g_ and GID_OK.match(gid) and (OUT_ROOT / gid / "manifest.bin").is_file()):
            _g.refused = True
            return redirect(back)
        word_ = (s["gallery_codeword"] if "gallery_codeword" in s.keys() else "") or ""
        if not codeword_made(word_) and not (off_flag(g_) and not norm_codeword(word_)):
            x("UPDATE galleries SET cw_redo=1 WHERE session_id=?", (sid,))
            _g.refused = True
            _fs["notice"] = REDO_WORDS
            return redirect(back)
        n = reopen_days(g_)
        x("""UPDATE galleries SET restore_days=?, restore_once=NULL, close_on=NULL, client_closed_seen=1
             WHERE session_id=?""", (n, sid))
        ctx.audit(f"Reopened the gallery {client_name(s)} closed, for {n} days", sid=sid)
        start_upload(sid)
        return redirect(back)

    @app.post("/session/<int:sid>/gallery/leave-closed", endpoint="gallery_leave_closed")
    def gallery_leave_closed(sid):

        s = session(sid)
        back = ctx.safe_back(request.form.get("back")) or url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if client_closed_row(sid):
            x("UPDATE galleries SET client_closed_seen=1 WHERE session_id=?", (sid,))
            ctx.audit("Left the gallery closed, as the client closed it", sid=sid)
        return redirect(back)

    CLOSED_HELP = ("They closed it from the gallery page, so its link no longer opens for anyone. The photos here are "
                   "kept. Reopen only if they ask: it goes back online for the days it had left.")

    def client_closed_action(s):

        try:
            g_ = client_closed_row(s["id"])
        except Exception:
            return []
        if not g_ or g_["client_closed_seen"] or being_deleted(s):
            return []
        n = reopen_days(g_)
        return [dict(what=f"{client_name(s)} closed their gallery", primary=True, verb="Reopen", own_line=True,
                     post=url_for("gallery_reopen", sid=s["id"]), fields={}, help=CLOSED_HELP,
                     confirm=f"Put this gallery back online for {n} days? Do this only if the client asked: its link "
                             "works again for everyone who has it.",
                     alt=dict(verb="Leave it closed", post=url_for("gallery_leave_closed", sid=s["id"]), fields={}))]

    ctx.hooks.session_actions.append(client_closed_action)

    def client_closed_today():

        out = []
        try:
            rows = q("""SELECT s.*, h.name AS household FROM galleries g JOIN sessions s ON s.id=g.session_id
                        JOIN households h ON h.id=s.household_id WHERE g.client_closed_at IS NOT NULL
                        AND COALESCE(g.client_closed_seen, 0)=0 AND g.upload_state='removed'
                        AND s.stage IN ('closed', 'lost') ORDER BY h.name""")
        except Exception:
            return out
        for s_ in rows:
            if being_deleted(s_):
                continue
            here = url_for("client_stage", hid=s_["household_id"]) + f"?s={s_['id']}#gallery"
            out.append(dict(text=f"{s_['household']} closed their gallery", link=here,
                            who=dict(name=s_["household"], link=here, hid=s_["household_id"]),
                            verb="Reopen", when=date.today().isoformat(), help=CLOSED_HELP))
        return out

    ctx.hooks.today.append(client_closed_today)

    def move_rows():

        fp = host_fingerprint() if has_host() else ""
        if not fp:
            return []
        return q("""SELECT g.*, s.gallery_id, s.first_visit, s.sd_shipped, s.extension_used, s.id AS sid, s.household_id,
                           h.name AS client FROM galleries g JOIN sessions s ON s.id=g.session_id
                    JOIN households h ON h.id=s.household_id
                    WHERE g.host_fp IS NOT NULL AND g.host_fp != ? AND s.delivery IS NULL AND
                          (g.upload_state='up' OR (g.upload_state IN ('removed', 'error') AND g.dark_at IS NOT NULL)
                           OR (g.upload_state='error' AND g.removed_at IS NULL))
                    ORDER BY h.name""", (fp,))

    def new_link_rows():

        if not has_host():
            return []
        return [r for r in q("""SELECT g.*, s.gallery_id, s.id AS sid, s.household_id, h.name AS client
                                FROM galleries g JOIN sessions s ON s.id=g.session_id JOIN households h ON h.id=s.household_id
                                WHERE g.upload_state='up' AND g.removed_at IS NULL AND g.link_base IS NOT NULL
                                AND s.delivery IS NULL ORDER BY h.name""") if r["link_base"] != base_url()]

    def leftover_rows(fp=None):
        return q("SELECT gallery_id, host_fp, added FROM gallery_leftovers" + (" WHERE host_fp=?" if fp else "")
                 + " ORDER BY added, gallery_id", (fp,) if fp else ())

    def add_leftover(gid, fp):
        x("INSERT OR IGNORE INTO gallery_leftovers (gallery_id, host_fp, added) VALUES (?,?,?)",
          (gid, fp, date.today().isoformat()))

    def drop_leftover(gid, fp):
        x("DELETE FROM gallery_leftovers WHERE gallery_id=? AND host_fp=?", (gid, fp))

    def came_down(gid, fp):

        drop_leftover(gid, fp)
        x("UPDATE galleries SET moved_from=NULL WHERE moved_from=? AND session_id IN (SELECT id FROM sessions WHERE gallery_id=?)",
          (fp, gid))

    def was_there(g, fps):

        return [f_ for f_ in dict.fromkeys(fps) if g and f_ and f_ in (g["host_fp"], g["moved_from"])]

    def still_open(g, fps):

        sure = was_there(g, fps)
        names = lambda l_: " and ".join(host_label(c_) for c_ in (host_cfg_for(f_) for f_ in l_) if c_)
        at, maybe = names(sure), names([f_ for f_ in dict.fromkeys(fps) if f_ not in sure])
        said = []
        if at:
            said.append(f"Lumen Aureum could not take it down from the web host {at}: a copy there still opens until it comes down.")
        if maybe:
            said.append(f"Lumen Aureum could not look on the web host {maybe}. If a copy is there, it still opens until it comes down.")
        return " ".join(said + ["You'll find it on the Move galleries page."]) if said else ""

    def left_on(g, gid):

        fps = [r_["host_fp"] for r_ in leftover_rows() if r_["gallery_id"] == gid]
        if g["removed_at"] and g["dark_at"] and g["host_fp"] and has_host() and g["host_fp"] != host_fingerprint():
            fps.append(g["host_fp"])
        return [f_ for f_ in dict.fromkeys(fps) if host_cfg_for(f_)]

    def move_today():
        out = []
        n = len(move_rows())
        if n:
            out.append(dict(text=f"{n} galler{'y is' if n == 1 else 'ies are'} still on your earlier web host. "
                                 f"Put {'it' if n == 1 else 'them'} on the new one", link=url_for("galleries_move")))
        k = len(new_link_rows())
        if k:
            out.append(dict(text=f"The gallery address changed: {k} client{' needs' if k == 1 else 's need'} the new link",
                            link=url_for("galleries_move") + "#links"))

        m = len(leftover_rows())
        if m:
            out.append(dict(text=f"{m} old gallery folder{' still has' if m == 1 else 's still have'}"
                                 " to come down from a web host", link=url_for("galleries_move") + "#earlier"))
        return out

    ctx.hooks.today.append(move_today)

    def s3_today():

        if not static_host():
            return []
        return [dict(text="Cloud storage (S3) no longer hosts galleries. Yours stay online as they are. Connect a web "
                          "host to move them and to put new ones online",
                     link=url_for("setup_step", step="galleries", replace="gallery"))]

    ctx.hooks.today.append(s3_today)

    def possibly_online(fp):

        rows = q("""SELECT s.id AS sid, s.gallery_id, h.name AS client, g.host_fp, g.moved_from, g.upload_state, g.dark_at,
                           g.removed_at, g.uploaded_at, g.link_was, g.was_fp
                    FROM galleries g JOIN sessions s ON s.id=g.session_id JOIN households h ON h.id=s.household_id
                    WHERE (g.host_fp=? AND (g.upload_state IN ('up', 'removed', 'error'))) OR g.moved_from=? ORDER BY h.name""", (fp, fp))
        out, named = [], set()
        for r in rows:
            here, err = r["host_fp"] == fp, r["upload_state"] == "error"
            what = ("not moved yet" if here and r["upload_state"] == "up" else
                    "its dark page" if here and r["dark_at"] else
                    "not moved yet; its last upload failed" if here and err and not r["removed_at"] and r["uploaded_at"] else
                    "its upload failed partway; parts of it may be there" if here and err and not r["removed_at"] else
                    "putting it back online failed partway; parts of it may be there" if here and err else
                    "its copy there could not be removed" if here else "the old copy")
            folder = r["gallery_id"]
            if not here and r["link_was"] and r["link_was"] != folder:

                folder = r["link_was"] if r["was_fp"] != fp else f"{r['link_was']} or {folder}"
                named.add(r["link_was"])
            out.append(dict(sid=r["sid"], text=f"{r['client']} ({what}, folder {folder})"))
            named.add(r["gallery_id"])
        for r in leftover_rows(fp):
            if r["gallery_id"] in named:
                continue
            o = q("""SELECT s.id AS sid, h.name AS client FROM sessions s JOIN households h ON h.id=s.household_id
                     LEFT JOIN galleries g ON g.session_id=s.id WHERE s.gallery_id=? OR g.link_was=?""",
                  (r["gallery_id"], r["gallery_id"]), one=True)
            out.append(dict(sid=o["sid"], text=f"{o['client']} (an old copy, folder {r['gallery_id']})") if o else
                       dict(sid=None, text=f"an old gallery (folder {r['gallery_id']}), from a deleted session or a replaced link"))
        return out

    def earlier_view():

        from vault import web as VW
        cfg = VW.config()
        waiting = move_rows()
        out = []
        for h in earlier_host_cfgs(cfg):
            fp = fingerprint_of(h)
            n_wait = sum(1 for r in waiting if r["host_fp"] == fp)
            out.append(dict(fp=fp, label=host_label(h), waiting=n_wait, things=possibly_online(fp),
                            can_clear=bool(cfg.get("gallery_host")) and not n_wait, unreachable=not may_try(fp),
                            prints=(app.config.get("print_galleries_on") or (lambda fp_: 0))(fp)))
        return out

    MOVE_PAGE = """{% extends "base.html" %}{% from "_macros.html" import help with context %}{% import "_ui.html" as ui with context %}{% block title %}Move galleries - Lumen Aureum{% endblock %}{% block body %}
<h1>Move galleries</h1>
<p class="mute" style="max-width:720px">Your galleries can go up on another host with the same links. If the gallery address
stays the same (your domain, pointed at the new host), every link and QR letter keeps working; a new address means new links.</p>
{% if not on %}<p class="notice" style="max-width:820px">Galleries are turned off in Settings, Online galleries, so nothing is moved or taken
down now. Turn them on again there to continue: with the same host, everything is where it was.</p>{% endif %}
{% if clash %}<p class="notice" style="max-width:820px">Nothing can be moved to the web host set up now. {{ clash }} Change it in Settings, Online galleries, then come back here.</p>{% endif %}
<section class="card" style="max-width:820px;margin-top:14px">
<h3>On the earlier host</h3>
{% if rows %}<ul>{% for r in rows %}<li>{{ r.client }}: {{ 'online' if r.upload_state == 'up' else 'gone dark' if r.removed_at else 'online, but its last upload failed: press Upload on its session' if r.uploaded_at else 'its upload failed partway: press Upload on its session' }}{% if r.upload_state == 'up' and not built(r.gallery_id) %} <span style="color:var(--red)">(no build here: press Rebuild on the session first)</span>{% endif %}</li>{% endfor %}</ul>
{% if not clash %}<form method="post" action="{{ url_for('galleries_move_go') }}" data-confirm="Put {{ rows|length }} galler{{ 'y' if rows|length == 1 else 'ies' }} on the new web host, with their days, picks, and links as they are?"><button class="primary">Put {{ rows|length }} galler{{ 'y' if rows|length == 1 else 'ies' }} on the new host</button></form>{% endif %}
{% elif on %}<p class="mute">Nothing: every gallery is on the web host set up now.</p>{% else %}<p class="mute">Nothing moves while galleries are off.</p>{% endif %}
</section>
{% if on %}<section class="card" id="links" style="max-width:820px;margin-top:14px">
<h3>Clients who need the new link</h3>
{% if links %}<p class="mute">The gallery address is now {{ base }}. These clients have a link at the earlier address.</p>
{% for r in links %}<div class="row" style="gap:8px;flex-wrap:wrap;margin:6px 0"><span class="grow">{{ r.client }}</span>
  <span hidden id="nl-{{ r.sid }}">{{ link(r.sid) }}</span><button type="button" class="quiet" data-copy="#nl-{{ r.sid }}">Copy link</button>
  <a class="go" href="{{ url_for('client_stage', hid=r.household_id) }}?s={{ r.sid }}#gallery">Open {{ r.client }}</a>
  <form method="post" action="{{ url_for('gallery_link_sent', sid=r.sid) }}" class="inline"><button class="quiet">Sent</button></form></div>{% endfor %}
{% else %}<p class="mute">Nobody: every client's link has today's address.</p>{% endif %}
</section>{% endif %}
<div id="cleanup" data-refresh>{#- Remove the folders and Take the old copies down run as background jobs (2026-11-23,
    206): while one runs its card says so and watches it, its buttons wait, and the card is refreshed in place when it is done -#}
{% set strays_ = strays %}{% if strays_ %}{% set one_ = strays_|length == 1 %}<section class="card" id="strays" style="max-width:820px;margin-top:14px">
<h3>Gallery folders not known to this studio ({{ strays_|length }})</h3>
<p class="mute" style="margin:0 0 4px">Found on the web host in use. {{ 'It' if one_ else 'They' }} may be {{ 'a live gallery' if one_ else 'live galleries' }} from another install or an older backup, with clients still using {{ 'its link' if one_ else 'their links' }}:</p><ul style="margin-top:0">{% for n in strays_ %}<li>folder {{ n }}</li>{% endfor %}</ul>
<p style="margin:0 0 8px"><strong>Adopt a gallery already online</strong> on the client's page, under Gallery, More, to keep one as their gallery with the same link. {{ help("Paste the link the client received. The app checks the folder is on your web host and that the link's key opens it; nothing on your web host changes.") }}</p>
{% set live_ = strays_live %}{% set gone_ = strays_|reject('in', live_)|list %}{% set rone_ = gone_|length == 1 %}
{% if live_ %}<p class="mute" style="margin:0 0 8px">{{ 'Folder ' ~ live_[0] ~ ' is' if live_|length == 1 else 'Folders ' ~ live_|join(', ') ~ ' are' }} named like a gallery link from version 1.4 on, so {{ 'it' if live_|length == 1 else 'each' }} may be a live gallery. The app never offers to remove {{ 'it' if live_|length == 1 else 'them' }}: adopt {{ 'it' if live_|length == 1 else 'each one' }} on the client's page with the link the client received. Removing a folder by hand on your web host is your choice.</p>{% endif %}
{% if not strays_removable and gone_ %}<p class="mute" style="margin:0 0 8px">This studio has never put a gallery on this web host, so the app does not offer to remove {{ ('the other folder' if rone_ else 'the other folders') if live_ else ('it' if rone_ else 'them') }}.</p>{% endif %}
{% if removing %}<p class="notice" style="margin:0 0 8px">Removing the folders from the web host now. This card updates when it is done.</p>{{ ui.job_watch(removing) }}
{% else %}<div class="row" style="gap:8px;flex-wrap:wrap">
{% if strays_removable and gone_ %}<form method="post" action="{{ url_for('galleries_strays_remove') }}" class="inline" data-confirm="Remove {{ gone_|length }} gallery folder{{ '' if rone_ else 's' }} from the web host ({{ gone_|join(', ') }})? This studio doesn't know {{ 'it' if rone_ else 'them' }}. If {{ 'it is a live gallery' if rone_ else 'one is a live gallery' }} from another install or an older backup, its clients lose it. Anything a client sent there is collected first.{% if live_ %} Folders named like a gallery link stay.{% endif %}"><button class="quiet">Remove the folder{{ '' if rone_ else 's' }}{% if live_ %} not named like a gallery link{% endif %}</button></form>{% endif %}
<form method="post" action="{{ url_for('galleries_strays_keep') }}" class="inline"><button class="quiet">Keep the folder{{ '' if one_ else 's' }}</button></form>
</div>{% endif %}</section>{% endif %}
{% if earlier %}<section class="card" id="earlier" style="max-width:820px;margin-top:14px"><h3>Earlier web hosts</h3>
{% if clearing %}<p class="notice" style="margin:0 0 8px">Taking the old copies down now. This card updates when it is done.</p>{{ ui.job_watch(clearing) }}{% endif %}
{% for h in earlier %}<div style="margin:10px 0 16px"><h4 style="margin:0 0 4px">{{ h.label }}</h4>
{% if h.things %}<p class="mute" style="margin:0 0 4px">May still be online there:</p><ul style="margin-top:0">{% for i in h.things %}<li>{{ i.text }}</li>{% endfor %}</ul>
{% else %}<p class="mute" style="margin:0 0 4px">Nothing is listed as still on it; its folders for your galleries come down with the old copies.</p>{% endif %}
{% if h.unreachable %}<p class="mute" style="margin:0 0 4px">It couldn't be reached at the last try; the regular check tries it again once a day.</p>{% endif %}
{% if not clearing %}<div class="row" style="gap:8px;flex-wrap:wrap">
{% if h.can_clear %}<form method="post" action="{{ url_for('galleries_clear_old') }}" class="inline" data-confirm="Remove every gallery from {{ h.label }}? The host in use keeps its copies."><input type="hidden" name="host" value="{{ h.fp }}"><button class="quiet">Take the old copies down</button></form>
{% elif on and h.waiting %}<span class="mute">Move its galleries first; then its old copies can come down.</span>{% endif %}
<form method="post" action="{{ url_for('galleries_forget_host') }}" class="inline" data-confirm="Forget {{ h.label }}? Do this only if that host is gone for good: nothing more is taken down from it or read from it, and{% if h.things %} {{ h.things|length }} galler{{ 'y' if h.things|length == 1 else 'ies' }} listed here may stay online there until the host itself is gone. History names them{% else %} nothing is listed as still on it{% endif %}.{% if h.prints %} Orders clients sent to galleries on this host that the app has not collected yet may be lost ({{ h.prints }} galler{{ 'y' if h.prints == 1 else 'ies' }} there had prints on).{% endif %}"><input type="hidden" name="host" value="{{ h.fp }}"><button class="quiet">This host is gone for good: forget it</button></form>
</div>{% endif %}</div>{% endfor %}</section>{% endif %}</div>
{% endblock %}"""

    def move_clash():

        if not has_host():
            return None
        from vault import web as VW
        return studio_page_clash(VW.config().get("gallery_host"), base_url())

    @app.get("/galleries/move", endpoint="galleries_move")
    def galleries_move():
        on = has_host()
        return render_template_string(MOVE_PAGE, rows=move_rows(), links=new_link_rows(), base=base_url() if on else "",
                                      clash=move_clash(), strays=strays()[0], strays_removable=strays_removable(),
                                      strays_live=[n for n in strays()[0] if link_named(n)],
                                      link=gallery_link, earlier=earlier_view(), on=on,
                                      removing=STRAYS_JOB if _running(STRAYS_JOB) else "",
                                      clearing=CLEAR_JOB if _running(CLEAR_JOB) else "",
                                      built=lambda gid: bool(GID_OK.match(gid or "") and (OUT_ROOT / gid / "manifest.bin").is_file()))

    def earlier_backends():

        cache = {}
        fp_now = host_fingerprint()

        def get(fp):
            if fp not in cache:
                cfg_ = host_cfg_for(fp) if fp and fp != fp_now else None
                try:
                    cache[fp] = open_host(cfg_) if cfg_ else None
                except Exception:
                    cache[fp] = False
            return cache[fp]
        return get, cache

    def move_work(job):

        import io as _io
        if not has_host():
            return "Galleries are turned off in Settings, Online galleries, so nothing was moved."
        if static_host():
            return "Nothing was moved. " + S3_WORDS
        clash = move_clash()
        if clash:
            return "Nothing was moved. " + clash
        fp, host = host_fingerprint(), gallery_host()
        rows = move_rows()
        old_for, olds = earlier_backends()
        job["total"] = len(rows)
        moved, dark, missing, failed, no_check, unpaid = 0, 0, [], [], [], []
        for i, r in enumerate(rows):
            gid = r["gallery_id"]
            try:
                if r["upload_state"] == "error" and not r["removed_at"]:
                    failed.append(r["client"])
                elif r["upload_state"] == "removed" or r["removed_at"]:
                    b_ = gallery_brand(session(r["sid"]))

                    remove_from(gid, host)
                    drop_leftover(gid, fp)
                    put_dark(gid, b_["studio"], contact_email(), host=host)
                    x("UPDATE galleries SET host_fp=?, moved_from=? WHERE session_id=?", (fp, r["host_fp"], r["sid"]))
                    dark += 1
                elif not (GID_OK.match(gid or "") and (OUT_ROOT / gid / "manifest.bin").is_file()):
                    missing.append(r["client"])
                elif final_waits(r["sid"]):
                    unpaid.append(r["client"])
                elif redo_flag(r):
                    no_check.append(r["client"])
                else:
                    old = old_for(r["host_fp"])
                    src = gid
                    if not is_link(gid) and not is_adopted(r):

                        import upgrade_140
                        gid = upgrade_140.relink_for_move(ctx, _G(), r["sid"]) or gid
                    days_ = gdays(r["sid"]) * (2 if r["extension_used"] else 1)
                    first = dl_start(r["sid"], r["sd_shipped"], r["first_visit"]) if online_download(gid) else r["first_visit"]
                    up = date.fromisoformat((r["uploaded_at"] or date.today().isoformat())[:10])
                    until = restored_until(r, days_) or adopted_until(r, gdays(r["sid"])) or (
                        (date.fromisoformat(first[:10]) + timedelta(days=days_)).isoformat() if first else None)

                    left_here = b"moved=" in (_read(host, f"{gid}/limits.txt") or b"")
                    if left_here:
                        for name in ("once.txt", "done.txt"):
                            host.delete(f"{gid}/{name}")
                    upload_gallery(gid, days_, (up + timedelta(days=ctx.C.GALLERY_UNOPENED_DAYS)).isoformat(),
                                   until=until, once=restored_once(r))
                    if left_here:
                        try:
                            prune_host(gid)
                        except Exception:
                            app.logger.exception("gallery move: the copy left here %s", gid)
                    key_ = r["ekey"] or r["key"]
                    try:
                        olds_ = device_files(old, src, key_) if old and src == gid else {}
                    except Exception:
                        olds_ = {}
                    for name in [PICKS_FILE, DRAFT_FILE] + sorted(set(kept_device_names(gid)) | set(olds_)):

                        here = _read(host, f"{gid}/{name}", PICKS_MAX, quiet=True)
                        best = newest(key_, name, gid, here, olds_.get(name) or earlier_copy(old, gid, name),
                                      kept_copy(gid, name))
                        if best and best != here:
                            host.put_stream(f"{gid}/{name}", _io.BytesIO(best), content_type="application/octet-stream")
                        if best:
                            keep_host_copy(gid, name, best, key_)

                    got = []
                    if old:
                        try:
                            if restored_once(r):
                                for name in ("once.txt", "done.txt"):
                                    blob = _read(old, f"{src}/{name}")
                                    if blob and len(blob) <= 65536 and host.stat(f"{gid}/{name}") is None:
                                        host.put_stream(f"{gid}/{name}", _io.BytesIO(blob), content_type="text/plain")
                            if src != gid:
                                import upgrade_140
                                upgrade_140.hand_over_old(ctx, _G(), r["sid"], old, host)
                                got = []
                            else:
                                got = hand_over(old, host, gid, r["ekey"] or r["key"])
                            _host_reached(r["host_fp"])
                        except Exception:
                            app.logger.exception("gallery move: the earlier host %s", gid)
                            olds[r["host_fp"]] = False
                    x("UPDATE galleries SET host_fp=?, limits_days=?, limits_contact=?, moved_from=? WHERE session_id=?",
                      (fp, days_, contact_email(), r["host_fp"], r["sid"]))
                    mark_page_set(r["sid"])
                    ctx.audit("Gallery moved to the new web host"
                              + ("; the client's latest picks came over from the earlier host" if got else ""),
                              sid=r["sid"], who="Lumen Aureum")
                    moved += 1
            except Exception as e:
                app.logger.exception("gallery move %s", gid)
                missing.append(f"{r['client']} ({errtext.words(e, 80)})")
            job["done"] = i + 1
        msg = f"Moved {moved} galler{'y' if moved == 1 else 'ies'}" + (f" and {dark} dark page{'' if dark == 1 else 's'}" if dark else "") + "."
        if missing:
            msg += " Not moved: " + ", ".join(missing[:8]) + (" and more" if len(missing) > 8 else "") + \
                   ". Rebuild those on their sessions, then move again."
        if no_check:
            msg += " Left on the earlier host until each has a new passphrase: " + ", ".join(no_check[:8]) + \
                   (" and more" if len(no_check) > 8 else "") + \
                   ". Press Give it a new passphrase on those sessions, then move again."
        if unpaid:
            msg += " Left on the earlier host until the balance is paid (the photos built here are released on payment): " + \
                   ", ".join(unpaid[:8]) + (" and more" if len(unpaid) > 8 else "") + "."
        if failed:
            msg += " Still on the earlier host after a failed upload: " + ", ".join(failed[:8]) + \
                   (" and more" if len(failed) > 8 else "") + ". Press Upload on those sessions."
        ctx.audit(msg, who="Lumen Aureum")
        return msg

    def start_move():
        import jobs as _jobs
        _jobs.start(app, "gallery-move", "Putting galleries on the new web host", move_work, link=url_for("galleries_move"))

    @app.post("/galleries/move", endpoint="galleries_move_go")
    def galleries_move_go():
        rows = move_rows()
        clash = move_clash()
        if rows and clash:
            from flask import g as _g, session as _fs
            _fs["notice"] = "Nothing was moved. " + clash
            _g.refused = True
        elif rows:

            n_ = sum(int(r["n_files"] or 0) for r in rows)
            if not ctx.hooks.guard("gallery_upload", lambda: start_move(), sid=None, gallery_id=None, move=True,
                                   n_galleries=len(rows), n_files=n_, kind="move",
                                   summary=held_summary("move", n_, n_galleries=len(rows))):
                start_move()
        return redirect(url_for("galleries_move"))

    def earlier_copy(old, gid, name):

        if not old:
            return None
        try:
            blob = _read(old, f"{gid}/{name}", PICKS_MAX, quiet=True)
            if not blob or len(blob) > PICKS_MAX:
                return None
            return blob
        except Exception:
            return None

    def take_down_earlier(gid, fp):

        prev = host_cfg_for(fp)
        if not prev or fp == host_fingerprint():
            return 0, "that host is no longer set up here"
        if not may_try(fp):
            return 0, f"{host_label(prev)} couldn't be reached at an earlier try"
        try:
            n = remove_from(gid, open_host(prev))
            _host_reached(fp)
            return n, ""
        except Exception:
            app.logger.exception("gallery %s on the earlier host", gid)
            _host_failed(fp)
            return 0, f"{host_label(prev)} can't be reached"

    def tidy_earlier():

        from vault import web as VW
        cfg = VW.config()
        before = (cfg.get("gallery_hosts_prev"), cfg.get("gallery_host_prev"))
        _put_earlier(cfg, earlier_host_cfgs(cfg))
        if (cfg.get("gallery_hosts_prev"), cfg.get("gallery_host_prev")) != before:
            VW.write_config(cfg)

    def forget_host(fp):

        from vault import web as VW
        cfg = VW.config()
        _put_earlier(cfg, [h for h in earlier_host_cfgs(cfg) if fingerprint_of(h) != fp])
        VW.write_config(cfg)
        x("DELETE FROM gallery_leftovers WHERE host_fp=?", (fp,))
        x("UPDATE galleries SET moved_from=NULL WHERE moved_from=?", (fp,))
        _host_reached(fp)

    def clearable(fp=None):

        if not has_host():
            return []
        waiting = {r["host_fp"] for r in move_rows()}
        return [fingerprint_of(h) for h in earlier_host_cfgs()
                if fingerprint_of(h) not in waiting and (fp is None or fingerprint_of(h) == fp)]

    def clear_old_work(job, fps):
        from vault import web as VW
        msgs = []
        for fp_ in fps:
            cfg = VW.config()
            cur = cfg.get("gallery_host")
            prev = next((h for h in earlier_host_cfgs(cfg) if fingerprint_of(h) == fp_), None)
            if prev is None:
                continue
            if not cur:
                msgs.append("Galleries are turned off in Settings, Online galleries, so nothing was taken down.")
                break
            if fp_ in {r["host_fp"] for r in move_rows()}:
                msgs.append(f"{host_label(prev)} still has galleries to move, so nothing was taken down from it.")
                continue
            label = host_label(prev)
            try:
                same = same_place(cur, prev)
            except Exception:
                app.logger.exception("gallery: the earlier host %s", label)
                _host_failed(fp_)
                msgs.append(f"Couldn't check that {label} is a different place from the host in use, so nothing was "
                            "removed from it. If that host is gone for good, forget it.")
                continue
            if same:
                forget_host(fp_)
                ctx.audit(f"The earlier web host {label} is the one in use now; nothing was taken down from it",
                          who="Lumen Aureum")
                msgs.append(f"{label} and the host in use are the same place, so nothing was removed.")
                continue
            n = 0
            try:
                old = open_host(prev)
                gids = [r["gallery_id"] for r in q("SELECT gallery_id FROM sessions WHERE gallery_id IS NOT NULL AND gallery_id != ''")]

                gids += [r["link_was"] for r in q("SELECT link_was FROM galleries WHERE link_was IS NOT NULL AND link_was != ''")]
                gids = list(dict.fromkeys(g_ for g_ in gids + [r["gallery_id"] for r in leftover_rows(fp_)] if GID_OK.match(g_ or "")))
                job["total"] = job.get("total", 0) + len(gids)
                n, left = 0, []
                with old.session():
                    for gid in gids:
                        names = old.list(f"{gid}/")
                        if names:
                            try:
                                final_collect(gid, old)
                            except Exception:
                                app.logger.exception("gallery: collecting from %s on the earlier host", gid)
                                msgs.append(f"A client's order or picks on {label} could not be collected, so that "
                                            "gallery was left there; try again later.")
                                left.append(gid)
                                add_leftover(gid, fp_)
                                job["done"] = job.get("done", 0) + 1
                                continue
                            names = old.list(f"{gid}/")
                        for name in names + [f"{gid}/.htaccess"]:
                            try:
                                old.delete(name)
                            except Exception:
                                pass
                        if old.stat(f"{gid}/.htaccess") is not None or old.list(f"{gid}/"):
                            left.append(gid)
                            add_leftover(gid, fp_)
                            job["done"] = job.get("done", 0) + 1
                            continue
                        if names:
                            try:
                                old.remove_dir(f"{gid}/orders/")
                                old.remove_dir(f"{gid}/")
                            except Exception:
                                pass
                            n += 1
                        came_down(gid, fp_)
                        job["done"] = job.get("done", 0) + 1
            except Exception:
                app.logger.exception("gallery: the earlier host %s", label)
                _host_failed(fp_)
                msgs.append(f"{label} can't be reached. Nothing was removed from it." if not n else
                            f"Removed {n} galler{'y' if n == 1 else 'ies'} from {label}, then it stopped answering. "
                            "Press Take the old copies down again later.")
                continue
            if left:
                k_ = len(left)
                said_ = (f"{k_} galler{'y is' if k_ == 1 else 'ies are'} still there and still open{'s' if k_ == 1 else ''}: "
                         "the web host did not remove the files. Lumen Aureum tries again at its regular checks")
                if n:
                    said_ = f"Removed {n} galler{'y' if n == 1 else 'ies'} from the earlier web host {label}. " + said_
                else:
                    said_ = f"Nothing was removed from the earlier web host {label}. " + said_
                ctx.audit(said_, who="Lumen Aureum")
                msgs.append(said_ + ". If it stays, remove its folder there yourself.")
                continue
            forget_host(fp_)
            ctx.audit(f"Removed {n} galler{'y' if n == 1 else 'ies'} from the earlier web host {label}", who="Lumen Aureum")
            msgs.append(f"Removed {n} galler{'y' if n == 1 else 'ies'} from {label}.")
        return " ".join(msgs) or "Nothing to take down."

    CLEAR_JOB, STRAYS_JOB = "gallery-clear-old", "gallery-strays-remove"
    app.config.setdefault("today_watch_jobs", set()).update({CLEAR_JOB, STRAYS_JOB})

    def _running(key):
        import jobs as _jobs
        return _jobs.running(key)

    def cleanup_today():

        out = []
        if _running(CLEAR_JOB):
            out.append(dict(text="Taking the old gallery copies down from the earlier web host",
                            link=url_for("galleries_move") + "#earlier"))
        if _running(STRAYS_JOB):
            out.append(dict(text="Removing gallery folders this studio doesn't know from the web host",
                            link=url_for("galleries_move") + "#strays"))
        return out

    ctx.hooks.today.append(cleanup_today)

    def start_clear_old(fps):
        import jobs as _jobs
        _jobs.start(app, CLEAR_JOB, "Removing galleries from the earlier host", lambda job: clear_old_work(job, fps),
                    link=url_for("galleries_move"))

    @app.post("/galleries/clear-old", endpoint="galleries_clear_old")
    def galleries_clear_old():
        tidy_earlier()
        fps = clearable(request.form.get("host") or None)
        if not fps:
            from flask import g as _g
            _g.refused = True
            return redirect(url_for("galleries_move"))

        if not ctx.hooks.guard("gallery_upload", lambda: start_clear_old(fps), sid=None, gallery_id=None, remove=True,
                               earlier_host=True, n_files=0, n_hosts=len(fps), kind="remove-from-host",
                               summary=held_summary("clear-old", 0, n_hosts=len(fps))):
            start_clear_old(fps)
        return redirect(url_for("galleries_move"))

    STRAYS_KEY, STRAYS_DONE = "gallery_strays", "gallery_strays_swept"
    SEALED_NAME = re.compile(r"[0-9a-f]{24}\.bin")

    def owned_folders():

        own = {r["gallery_id"] for r in q("SELECT gallery_id FROM sessions WHERE gallery_id IS NOT NULL AND gallery_id != ''")}
        own |= {r["link_was"] for r in q("SELECT link_was FROM galleries WHERE link_was IS NOT NULL AND link_was != ''")}
        own |= {r["gallery_id"] for r in leftover_rows()}
        return own

    def gallery_page_for(b, folder):

        raw = _raw_get(b, f"{folder}/index.html")
        if raw is None:
            return False
        head = raw[:4096].decode("utf-8", "replace")
        tag = re.search(r"<html\b[^>]*>", head, re.I)
        return bool(tag and re.search(r'\sdata-gid="' + re.escape(folder) + '"', tag.group(0)))

    def find_strays(cfg_):

        from vault import backends as VB
        if not (cfg_ or {}).get("type"):
            return []
        b = VB.from_config(dict(cfg_, public=True))
        files = {}
        for n in b.list(""):
            folder, _, base = n.partition("/")
            if base and "/" not in base:
                files.setdefault(folder, set()).add(base)
        own = owned_folders()
        return sorted(f for f, fs in files.items()
                      if not f.startswith(".") and GID_OK.match(f) and f not in own and (
                          ("index.html" in fs and ("manifest.bin" in fs or any(SEALED_NAME.fullmatch(x) for x in fs))
                           and gallery_page_for(b, f)) or sealed_set_stray(f, fs)))

    def sealed_set_stray(folder, names):

        import arcacollect
        if not arcacollect.SET_OK.fullmatch(folder) or not ({"collect.php", "state.php"} & set(names) or any(
                re.fullmatch(r"(arca|claimed)-.*\.bin", n_) for n_ in names)):
            return False
        try:
            if q("SELECT 1 FROM arca_files WHERE host_path LIKE ? LIMIT 1", (folder + "/%",), one=True):
                return False
            con_ = ctx.connect()
            try:
                return folder not in arcacollect.held(con_)
            finally:
                con_.close()
        except Exception:
            return False

    def link_named(folder):

        return isinstance(folder, str) and signata.LINK_ID.fullmatch(folder) is not None

    def removable_strays(names):

        return [n for n in names if not link_named(n)]

    def managed_here(fp):

        return bool(fp and (
            q("SELECT 1 FROM galleries WHERE host_fp=? OR was_fp=? LIMIT 1", (fp, fp), one=True)
            or q("SELECT 1 FROM gallery_leftovers WHERE host_fp=? LIMIT 1", (fp,), one=True)))

    def _strays_saved():
        r_ = q("SELECT value FROM settings WHERE key=?", (STRAYS_KEY,), one=True)
        try:
            v = json.loads(r_["value"]) if r_ and r_["value"] else {}
        except ValueError:
            v = {}
        return v if isinstance(v, dict) else {}

    def strays():

        v = _strays_saved()
        names = [n for n in v.get("names") or [] if isinstance(n, str) and GID_OK.match(n)]
        if not names or not has_host() or v.get("fp") != host_fingerprint():
            return [], ""
        return names, v["fp"]

    def strays_removable():

        v = _strays_saved()
        return v.get("managed") is True and managed_here(v.get("fp"))

    def put_strays(names, fp, managed=False):
        x("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
          (STRAYS_KEY, json.dumps(dict(names=names, fp=fp, managed=bool(managed))) if names else ""))

    def sweep_work(job):
        from vault import web as VW
        try:
            found = find_strays(VW.config().get("gallery_host"))
        except Exception:
            app.logger.warning("gallery: the web host couldn't be listed for old folders", exc_info=True)
            return "The web host couldn't be reached; it is looked through again later."
        fp = host_fingerprint()
        put_strays(found, fp, managed=managed_here(fp))
        x("INSERT OR IGNORE INTO settings (key, value) VALUES (?, '1')", (STRAYS_DONE,))
        return f"Found {len(found)} gallery folder{'' if len(found) == 1 else 's'} with no record here."

    def sweep_strays():

        if q("SELECT 1 FROM settings WHERE key=?", (STRAYS_DONE,), one=True) or not has_host():
            return
        import jobs as _jobs

        _jobs.start(app, "gallery-strays", "Looking for gallery folders this studio doesn't know", sweep_work, quiet=True)

    def strays_today():
        names, _ = strays()
        n = 0 if _running(STRAYS_JOB) else len(names)
        return [dict(text=f"{n} gallery folder{'s' if n != 1 else ''} on your web host {'are' if n != 1 else 'is'} not "
                          "known to this studio", link=url_for("galleries_move") + "#strays")] if n else []

    ctx.hooks.today.append(strays_today)

    def remove_strays(names):

        from vault import web as VW
        if not strays_removable():
            return "No gallery folder was removed: this studio has never put a gallery on this web host."
        live = [n for n in names if link_named(n)]
        names = removable_strays(names)
        if not names:
            return ("No gallery folder was removed: the app never removes a folder named like a gallery link, since it "
                    "may be a live gallery.")
        try:
            still = set(find_strays(VW.config().get("gallery_host") or {}))
            host = gallery_host()
        except Exception:
            app.logger.warning("gallery: the web host couldn't be listed for old folders", exc_info=True)
            return "The web host couldn't be reached, so no old folder was removed. Try again later."
        gone, kept = [], []
        for n in names:
            if n not in still or n in owned_folders():
                continue
            try:
                import arcacollect
                if arcacollect.SET_OK.fullmatch(n):
                    if not arcacollect.remove_set(n, host=host):
                        raise IOError(f"{n} not proved gone")
                else:
                    delete_gallery(n, host=host, keep_was=True)
                gone.append(n)
            except Exception:
                app.logger.exception("gallery: an old folder %s", n)
                kept.append(n)
        kept_all = kept + [n for n in live if n in still]
        put_strays(kept_all, host_fingerprint() if kept_all else "", managed=True)
        msg = f"Removed {len(gone)} gallery folder{'' if len(gone) == 1 else 's'} this studio didn't know" + (
            f": {', '.join(gone[:12])}" if gone else "") + (f". Could not remove: {', '.join(kept[:12])}" if kept else "") + (
            f". Left there, named like a gallery link so may be live: {', '.join(live[:12])}" if live else "")
        ctx.audit(msg, who="Lumen Aureum")
        return msg

    @app.post("/galleries/strays/remove", endpoint="galleries_strays_remove")
    def galleries_strays_remove():
        names, _ = strays()
        if not removable_strays(names) or not strays_removable():
            from flask import g as _g
            _g.refused = True
            return redirect(url_for("galleries_move"))
        if not ctx.hooks.guard("gallery_upload", lambda: start_remove_strays(names), sid=None, gallery_id=None,
                               remove=True, earlier_host=False, n_files=0, n_folders=len(names),
                               kind="remove-from-host", summary=held_summary("strays", 0, n_folders=len(names))):
            from flask import session as fs_
            j_ = start_remove_strays(names)
            fs_["notice"] = (j_.get("message") if j_["state"] != "running" else
                             "Removing the folders now. This page updates when it is done.")
        return redirect(url_for("galleries_move") + "#strays")

    def start_remove_strays(names):

        import jobs as _jobs
        return _jobs.start(app, STRAYS_JOB, "Removing gallery folders this studio doesn't know",
                           lambda job: remove_strays(names), link=url_for("galleries_move") + "#strays")

    @app.post("/galleries/strays/keep", endpoint="galleries_strays_keep")
    def galleries_strays_keep():
        names, _ = strays()
        if _running(STRAYS_JOB):
            from flask import g as _g
            _g.refused = True
        elif names:
            put_strays([], "")
            ctx.audit(f"Kept {len(names)} gallery folder{'' if len(names) == 1 else 's'} this studio doesn't know on the "
                      "web host: " + ", ".join(names[:12]), who="Lumen Aureum")
        return redirect(url_for("galleries_move"))

    @app.post("/galleries/forget-host", endpoint="galleries_forget_host")
    def galleries_forget_host():

        fp = request.form.get("host", "")
        prev = next((h for h in earlier_host_cfgs() if fingerprint_of(h) == fp), None)
        if prev is None or _running(CLEAR_JOB):
            from flask import g as _g
            _g.refused = True
            return redirect(url_for("galleries_move"))
        from flask import g as _g
        label, items = host_label(prev), possibly_online(fp)
        for i in items:
            if i["sid"]:
                ctx.audit(f"The earlier web host {label} was forgotten as gone for good; this gallery may still be "
                          f"online there: {i['text']}", sid=i["sid"], who="Lumen Aureum")
        gone = [i["text"] for i in items if not i["sid"]]
        forget_host(fp)
        try:
            ctx.hooks.fire("host_gone", fp)
        except Exception:
            app.logger.exception("gallery: host_gone")
        _g.audit_note = (f"{label}; " + (f"{len(items)} galler{'y' if len(items) == 1 else 'ies'} may still be online there"
                                        + (": " + ", ".join(gone) if gone else "") if items else "nothing was listed as still on it"))
        return redirect(url_for("galleries_move"))

    @app.post("/session/<int:sid>/gallery/link-sent", endpoint="gallery_link_sent")
    def gallery_link_sent(sid):
        x("UPDATE galleries SET link_base=? WHERE session_id=?", (base_url(), sid))
        ctx.audit("The new gallery link was sent", sid=sid)
        if request.form.get("mail"):
            s_ = q("SELECT * FROM sessions WHERE id=?", (sid,), one=True)
            draft = link_mail(s_) if s_ else ""
            if draft:
                return redirect(draft)
        return redirect(ctx.safe_back(request.form.get("back")) or url_for("galleries_move") + "#links")

    PICKS_ON = lambda r: True

    def check_moved(sids=None):

        rows = q("""SELECT g.session_id AS sid, g.key, g.ekey, g.moved_from, s.gallery_id FROM galleries g
                    JOIN sessions s ON s.id=g.session_id
                    WHERE g.moved_from IS NOT NULL AND g.upload_state='up' AND g.removed_at IS NULL""")
        if sids is not None:
            rows = [r for r in rows if r["sid"] in set(sids)]
        if not rows or not has_host():
            return
        fp_now = host_fingerprint()
        by = {}
        for r in rows:
            by.setdefault(r["moved_from"], []).append(r)
        new = gallery_host()
        for fp, rs in by.items():
            if fp == fp_now:
                continue
            prev = next((h for h in earlier_host_cfgs() if fingerprint_of(h) == fp), None)
            if prev is None:
                x("UPDATE galleries SET moved_from=NULL WHERE moved_from=?", (fp,))
                continue
            if not may_try(fp):
                continue
            try:
                old = open_host(prev)
                with old.session(), new.session():
                    for r in rs:
                        if not GID_OK.match(r["gallery_id"] or ""):
                            continue
                        if hand_over(old, new, r["gallery_id"], r["ekey"] or r["key"]):
                            ctx.audit("Picks the client sent to the gallery's earlier host came over", sid=r["sid"], who="Lumen Aureum")
                _host_reached(fp)
            except Exception:
                _host_failed(fp)
                app.logger.warning("gallery: the earlier host can't be reached now; tried again in a day")

    def clear_leftovers():

        rows = leftover_rows()
        if not rows:
            return
        fp_now = host_fingerprint()
        by = {}
        for r in rows:
            by.setdefault(r["host_fp"], []).append(r["gallery_id"])
        for fp, gids in by.items():
            cfg_ = host_cfg_for(fp)
            if cfg_ is None:
                x("DELETE FROM gallery_leftovers WHERE host_fp=?", (fp,))
                continue
            if fp != fp_now and not may_try(fp):
                continue
            n = 0
            try:
                h_ = open_host(cfg_)
                with h_.session():
                    for gid in gids:
                        live = q("""SELECT 1 FROM galleries g JOIN sessions s ON s.id=g.session_id
                                    WHERE s.gallery_id=? AND (g.upload_state IN ('uploading', 'awaiting')
                                    OR (g.upload_state='up' AND g.removed_at IS NULL)) AND (? OR g.host_fp=?)""",
                                 (gid, 1 if fp == fp_now else 0, fp), one=True)
                        if not live and GID_OK.match(gid or ""):
                            delete_gallery(gid, host=h_)
                            came_down(gid, fp)
                            own = q("""SELECT s.id AS sid, g.dark_at, g.host_fp, s.gallery_id FROM galleries g
                                       JOIN sessions s ON s.id=g.session_id WHERE s.gallery_id=? OR g.link_was=?""",
                                    (gid, gid), one=True)
                            if own and own["dark_at"] and own["host_fp"] == fp and own["gallery_id"] == gid:
                                b_ = gallery_brand(session(own["sid"]))
                                put_dark(gid, b_["studio"], contact_email(), host=h_)
                            if own:
                                ctx.audit(f"An old copy of the gallery came down from the web host {host_label(cfg_)}",
                                          sid=own["sid"], who="Lumen Aureum")
                            else:
                                n += 1
                        drop_leftover(gid, fp)
                _host_reached(fp)
            except Exception:
                app.logger.warning("gallery: a deleted session's gallery is still on %s; tried again later", host_label(cfg_))
                if fp != fp_now:
                    _host_failed(fp)
            if n:
                ctx.audit(f"Removed {n} galler{'y' if n == 1 else 'ies'} of deleted sessions from the web host "
                          f"{host_label(cfg_)}", who="Lumen Aureum")

    def ensure_gen(sid, have=None):

        if have and GEN_OK.fullmatch(have):
            return have
        r_ = q("SELECT close_gen FROM galleries WHERE session_id=?", (sid,), one=True)
        if r_ and r_["close_gen"] and GEN_OK.fullmatch(r_["close_gen"]):
            return r_["close_gen"]
        g_ = new_gen()
        x("UPDATE galleries SET close_gen=? WHERE session_id=?", (g_, sid))
        return g_

    def client_closed(r, gen_):

        import hostfiles
        gid = r["gallery_id"]
        host = gallery_host()
        try:
            raw = _read(host, f"{gid}/closed.txt", cap=CLOSE_STATE_MAX)
        except hostfiles.TooBig:
            raw = b"too big"
        if raw is None:
            return None
        f_ = read_closed(raw)
        if f_.get("gen") and gen_ and f_["gen"] != gen_:
            app.logger.warning("gallery %s: a close from an earlier generation, removed", gid)
            host.delete(f"{gid}/closed.txt")
            return None
        try:
            data = open_close(f_.get("d"), r["ekey"] or r["key"], gid, gen_)
        except Exception:
            host.delete(f"{gid}/closed.txt")
            ctx.audit("A request to close this gallery reached the web host but did not open with the gallery's key, so "
                      "it was not taken as the client's: the gallery stays online and its link opens again.",
                      sid=r["sid"], who="Lumen Aureum")
            return None
        import items
        items.take(q, x, "close", gid, items.item_of(data))
        at = str(data.get("at") or "")[:40]
        try:
            from datetime import datetime as _dt
            return _dt.fromisoformat(at.replace("Z", "+00:00")).astimezone().isoformat(timespec="minutes")
        except ValueError:
            from datetime import datetime as _dt
            return _dt.now().astimezone().isoformat(timespec="minutes")

    def unreached_rows():
        return q("""SELECT g.session_id AS sid, s.household_id, s.title, s.type, h.name FROM galleries g
                    JOIN sessions s ON s.id=g.session_id JOIN households h ON h.id=s.household_id
                    WHERE g.upload_state='error' AND g.upload_error LIKE ? AND s.archived IS NULL
                    AND s.delivery IS NULL
                    ORDER BY g.session_id""", (UNREACHED_START + "%",))

    def retry_unreached():

        for r_ in unreached_rows():
            try:
                if ctx.deposit_held(r_["sid"]) if proof_built(r_["sid"]) else ctx.release_blocked(r_["sid"]):
                    continue
                if old_build(session(r_["sid"]), gal(r_["sid"])):
                    continue
                start_upload(r_["sid"])
            except Exception:
                app.logger.exception("gallery: upload again %s", r_["sid"])

    def unreached_today():

        out = []
        for r_ in unreached_rows():
            what_ = (r_["title"] or "").strip() or ctx.C.SESSION_TYPES.get(r_["type"], "the session")
            link_ = url_for("client_stage", hid=r_["household_id"]) + f"?s={r_['sid']}#gallery"
            out.append(dict(text=f"Gallery for {what_} isn't online: the upload couldn't reach your web host",
                            link=link_, verb="Upload again",
                            who=dict(name=r_["name"], sub="", link=link_, hid=r_["household_id"])))
        return out

    ctx.hooks.today.append(unreached_today)

    def last_read(sid):

        if sid in UNREAD:
            at = UNREAD[sid]["last"]
        else:
            at = max(LAST_CHECK.get("at") or 0, (LAST_CHECK.get("sid") or {}).get(sid) or 0)
        return 0 if at and UP_AT.get(sid, 0) > at else at

    def unread_words(sid):

        u_ = UNREAD.get(sid)
        return (f"can't be checked right now (since {ctx.nice(u_['since'][:10])} at "
                f"{app.jinja_env.filters['clock'](u_['since'][11:16])})") if u_ else ""

    def sync_once(sids=None):

        began_, looked_ = time.time(), {}
        if sids is None:
            check_moved()
            try:
                clear_leftovers()
            except Exception:
                app.logger.exception("gallery: galleries of deleted sessions")
            retime_all()
        else:
            check_moved(sids)
        if sids is None:
            retry_unreached()
        rows = q("""SELECT g.*, s.gallery_id, s.first_visit, s.sd_shipped, s.extension_used, s.id AS sid FROM galleries g
                    JOIN sessions s ON s.id=g.session_id WHERE g.upload_state='up' AND g.removed_at IS NULL
                    AND s.delivery IS NULL""")
        if sids is not None:
            rows = [r for r in rows if r["sid"] in set(sids)]
        failed = 0
        try:
            fp_now = host_fingerprint()
        except Exception:
            fp_now = ""
        for r in rows:
            if sids is not None:
                looked_[r["sid"]] = time.time()
            gid = r["gallery_id"]
            dl = online_download(gid)
            first = dl_start(r["sid"], r["sd_shipped"], r["first_visit"]) if dl else r["first_visit"]
            stranded = bool(r["host_fp"]) and r["host_fp"] != fp_now
            closed_by_client = None
            try:
                if stranded:
                    raise _Stranded
                gen_ = ensure_gen(r["sid"], r["close_gen"])
                if adopted_old(r):
                    _HAS_LIMITS.add(gid)
                if gid not in _HAS_LIMITS:
                    host = gallery_host()
                    if host.stat(f"{gid}/limits.txt") is None:
                        up = date.fromisoformat((r["uploaded_at"] or date.today().isoformat())[:10])
                        with open(ASSETS / "gate.php", "rb") as f_:
                            host.put_stream(f"{gid}/gate.php", f_, content_type="text/plain")
                        put_limits(gid, gdays(r["sid"]) * (2 if r["extension_used"] else 1),
                                   (up + timedelta(days=ctx.C.GALLERY_UNOPENED_DAYS)).isoformat(), gen=gen_)
                        with open(ASSETS / "htaccess", "rb") as f_:
                            host.put_stream(f"{gid}/.htaccess", f_, content_type="text/plain")
                    _HAS_LIMITS.add(gid)
                want_days = gdays(r["sid"]) * (2 if r["extension_used"] else 1)

                if not adopted_old(r) and ((r["limits_days"] or 0) != want_days or (r["limits_contact"] or "") != contact_email()
                                           or (r["limits_gen"] or "") != gen_):
                    up = date.fromisoformat((r["uploaded_at"] or date.today().isoformat())[:10])
                    put_limits(gid, want_days, (up + timedelta(days=ctx.C.GALLERY_UNOPENED_DAYS)).isoformat(),
                               until=closing_set(r) or restored_until(r, want_days) or adopted_until(r, gdays(r["sid"])) or opened_until(r),
                               once=restored_once(r), gen=gen_)
                    x("UPDATE galleries SET limits_days=?, limits_contact=?, limits_gen=?, limits_until=COALESCE(?, limits_until) WHERE session_id=?",
                      (want_days, contact_email(), gen_, opened_until(r), r["sid"]))
                if not first:
                    st = seen_at(gid)
                    if st:
                        local, delivered, believed = checked_seen_day(
                            st, max(str(r["uploaded_at"] or "")[:10], str(r["restored_at"] or "")[:10]) or None)

                        by_link_ = dl and (sends_by_link(r["sid"]) or is_adopted(r))
                        if not believed and by_link_:
                            ctx.audit(f"The web host gave {errtext.words(st, 40)} as when this gallery was first opened; "
                                      "a day before it went up or days before the app saw it is not believed as a "
                                      f"delivery: delivered recorded as {ctx.nice(delivered)}, when the app saw it",
                                      sid=r["sid"], who="Lumen Aureum")
                        x("UPDATE sessions SET first_visit=? WHERE id=? AND first_visit IS NULL", (local, r["sid"]))
                        if by_link_:
                            x("UPDATE sessions SET sd_shipped=? WHERE id=? AND sd_shipped IS NULL", (delivered, r["sid"]))
                            refused_ = app.config.get("retouch_refused")
                            if not (refused_ and refused_(r["sid"])):
                                x("""UPDATE tasks SET done=?, outcome='done' WHERE session_id=? AND title='Send retouched photos'
                                     AND done IS NULL""", (local, r["sid"]))
                        ctx.audit("Client opened the download gallery: files delivered" if by_link_ else
                                  "Client opened the download gallery" if dl else "Client opened the gallery",
                                  sid=r["sid"], who="Lumen Aureum")
                        ctx.advance(r["sid"])
                        first = local

                opened_ = opened_until(dict(r, **dict(q("SELECT first_visit, sd_shipped FROM sessions WHERE id=?", (r["sid"],), one=True))))
                if not adopted_old(r) and opened_ and r["limits_until"] != opened_:
                    up = date.fromisoformat((r["uploaded_at"] or date.today().isoformat())[:10])
                    put_limits(gid, want_days, (up + timedelta(days=ctx.C.GALLERY_UNOPENED_DAYS)).isoformat(), until=opened_, gen=gen_)
                    x("UPDATE galleries SET limits_until=? WHERE session_id=?", (opened_, r["sid"]))
                if dl:
                    if r["draft_n"] is not None:
                        x("UPDATE galleries SET draft_n=NULL, draft_at=NULL WHERE session_id=?", (r["sid"],))
                elif not sealed_gen(r) or not is_link(gid):

                    import upgrade_140
                    upgrade_140.read_waiting(ctx, _G(), r, gallery_host())
                elif PICKS_ON(r):
                    key_ = r["ekey"] or r["key"]
                    blob = picks_blob(gid, key=key_)
                    kept_ = kept_copy(gid, PICKS_FILE) if blob else None
                    if kept_ and kept_ != blob and newest(key_, PICKS_FILE, gid, blob, kept_) is kept_:

                        try:
                            gallery_host().put_stream(f"{gid}/{PICKS_FILE}", io.BytesIO(kept_), content_type="application/octet-stream")
                            ctx.audit("The web host had older picks than the client's latest; their latest went back up",
                                      sid=r["sid"], who="Lumen Aureum")
                        except Exception:
                            app.logger.exception("gallery %s: the client's latest picks back up", gid)
                        blob = kept_
                    found_ = device_files(gallery_host(), gid, key_)
                    skip_ = ignored_devices(gid)
                    for name_ in [n_ for n_ in found_ if device_of(n_) in skip_]:
                        try:
                            gallery_host().delete(f"{gid}/{name_}")
                            found_.pop(name_, None)
                        except Exception:
                            app.logger.exception("gallery %s: removing an ignored device's file", gid)
                    files_ = dict(device_copies(gid, key_, "picks", found=found_), **({PICKS_FILE: blob} if blob else {}))
                    if files_:
                        hh = files_hash(files_)
                        if hh != (r["picks_hash"] or ""):
                            import items
                            new_ = []
                            for name_, b_ in sorted(files_.items()):
                                try:
                                    item_ = picks_item(b_, key_, gid)[1]
                                except Exception:
                                    continue
                                seen_ = items.state(q, "picks", item_link(gid, name_), item_)
                                if seen_ == "older":
                                    app.logger.warning("gallery %s: older picks on the host; the newer ones stand", gid)
                                elif seen_ == "new":
                                    new_.append((name_, item_))
                            pk, n_files = merged_picks(files_, key_, gid) if new_ else (None, 0)
                            if pk is not None:
                                for name_, item_ in new_:
                                    items.take(q, x, "picks", item_link(gid, name_), item_)
                                ctx.inbox_arrived("picks")
                                x("UPDATE sessions SET retouch_picks=?, favorites=?, veto=? WHERE id=?",
                                  ("\n".join(pk["retouch"]), ", ".join(pk["suggest"]), ", ".join(pk["veto"]), r["sid"]))
                                ctx.audit(f"Picks received from the gallery: {len(pk['retouch'])} to retouch, "
                                          f"{len(pk['suggest'])} suggested for the portfolio, {len(pk['veto'])} not to show"
                                          + (f" (from {n_files} devices, put together)" if n_files > 1 else ""),
                                          sid=r["sid"], who="Lumen Aureum")
                                try:
                                    dis_ = disagreements(files_, key_, gid)
                                except Exception:
                                    dis_ = []
                                if dis_:
                                    ctx.audit(f"Devices disagree on {len(dis_)} photo{'' if len(dis_) == 1 else 's'} "
                                              "(one said don't show, another picked it): "
                                              + ", ".join(e_["name"] for e_ in dis_[:20])
                                              + ". Ask the client which they mean; see Picks by device.",
                                              sid=r["sid"], who="Lumen Aureum")
                                ctx.advance(r["sid"])

                            x("UPDATE galleries SET picks_hash=? WHERE session_id=?", (hh, r["sid"]))
                    draft_status(r, files_, found_)
                if not adopted_old(r) and not static_host():

                    closed_by_client = client_closed(r, gen_)
                if r["was_open"] and (r["was_fp"] or fp_now) == fp_now:

                    import upgrade_140
                    upgrade_140.read_old(ctx, _G(), r, gallery_host())
                UNREAD.pop(r["sid"], None)
            except _Stranded:
                UNREAD.pop(r["sid"], None)
            except Exception:
                failed += 1
                looked_.pop(r["sid"], None)
                UNREAD.setdefault(r["sid"], dict(since=ctx.now_local(), last=last_read(r["sid"])))
                app.logger.exception("gallery sync %s", gid)
            try:
                once_done = None
                if restored_once(r):
                    t_ = checked_done_at(done_at(gid), r["restored_at"])
                    if t_ and t_ <= time.time():
                        once_done = True
                if closing_set(r):
                    gone = date.fromisoformat(closing_set(r))
                elif r["restored_at"]:
                    gone = date.fromisoformat(restored_until(r, gdays(r["sid"]) * (2 if r["extension_used"] else 1)))
                elif adopted_until(r, gdays(r["sid"])):
                    gone = date.fromisoformat(adopted_until(r, gdays(r["sid"])))
                elif first:
                    gone = date.fromisoformat(first[:10]) + timedelta(days=gdays(r["sid"]) * (2 if r["extension_used"] else 1))
                else:
                    gone = date.fromisoformat((r["uploaded_at"] or date.today().isoformat())[:10]) + timedelta(days=ctx.C.GALLERY_UNOPENED_DAYS)

                if closed_by_client or ((once_done or time.time() > day_close(gone))
                                        and app.config["clock_ok"]()):
                    b_ = gallery_brand(session(r["sid"]))
                    by_client = bool(closed_by_client)
                    fp_after, left_behind = fp_now, ""
                    if stranded:

                        dark = False
                        try:
                            remove_from(gid, gallery_host())
                            dark = put_dark(gid, b_["studio"], contact_email(), closed=by_client)
                        except Exception:
                            app.logger.exception("gallery expiry %s: the copy on the host in use", gid)
                            add_leftover(gid, fp_now)
                        n, left_behind = take_down_earlier(gid, r["host_fp"])
                        if left_behind:
                            fp_after = r["host_fp"]
                    else:
                        n, dark = go_dark(gid, b_["studio"], contact_email(), closed=by_client)
                    kept_ = None
                    old_ = r["moved_from"]
                    if old_ and old_ not in (fp_now, r["host_fp"]) and host_cfg_for(old_):
                        add_leftover(gid, old_)
                        if not take_down_earlier(gid, old_)[1]:
                            drop_leftover(gid, old_)
                        else:
                            kept_ = old_
                            ctx.audit("Its last day has passed. " + still_open(r, [old_]), sid=r["sid"], who="Lumen Aureum")
                    x("""UPDATE galleries SET removed_at=?, upload_state='removed', dark_at=?, host_fp=?, moved_from=?, close_on=NULL,
                         client_closed_at=?, client_closed_days=?, client_closed_seen=0 WHERE session_id=?""",
                      (date.today().isoformat(), date.today().isoformat() if dark else None, fp_after or None, kept_,
                       closed_by_client or None, max(0, (gone - date.today()).days) if by_client else 0, r["sid"]))
                    if left_behind:
                        ctx.audit((f"{client_name(session(r['sid']))} closed their gallery from its page "
                                   f"({ctx.nice(closed_by_client[:10])})" if by_client else "Its last day has passed")
                                  + ", but the copy on the earlier web host could not be removed ("
                                  + left_behind + ") and still opens. You'll find it on the Move galleries page. To remove it, press "
                                  "Take the old copies down.",
                                  sid=r["sid"], who="Lumen Aureum")
                        continue
                    if by_client:
                        ctx.audit(f"{client_name(session(r['sid']))} closed their gallery from its page "
                                  f"({ctx.nice(closed_by_client[:10])}). It came off the web ({n} files)"
                                  + ("; its link now says the gallery has been closed" if dark else "")
                                  + ". The photos here are kept: Reopen puts it back online if they ask.",
                                  sid=r["sid"], who="Lumen Aureum")
                        continue
                    extra_over = r["restored_at"] and not closing_set(r) and not once_done
                    ctx.audit((f"Gallery taken down ({n} files): " if extra_over else f"Gallery removed from the web ({n} files), ")
                              + ("closed on the day you set" if closing_set(r) else
                                 "the one-time download was made" if once_done else
                                 "the extra days you gave it have ended" if extra_over else
                                 "its last day is over" if adopted_until(r, gdays(r["sid"])) else
                                 f"{gdays(r['sid'])} day window over" if first else "never opened in a year")
                              + ("; its link now says the gallery has gone dark" if dark else ""),
                              sid=r["sid"], who="Lumen Aureum")
                    continue
            except Exception:
                app.logger.exception("gallery expiry %s", gid)
            try:
                due_ = r["prune_due"] if "prune_due" in r.keys() and not stranded else None
                if due_ and due_ <= _now_iso() and app.config["clock_ok"]():
                    if GID_OK.match(gid or "") and (OUT_ROOT / gid).is_dir() and online_is_current(gid):
                        gone_, bad_ = prune_host(gid)
                        if gone_ or bad_:
                            ctx.audit(f"Removed {gone_} old file{'' if gone_ == 1 else 's'} from the copy online"
                                      + (f"; {len(bad_)} could not be removed: {', '.join(bad_[:5])}" if bad_ else ""),
                                      sid=r["sid"], who="Lumen Aureum")
                    x("UPDATE galleries SET prune_due=NULL WHERE session_id=?", (r["sid"],))
            except Exception:
                app.logger.exception("gallery prune %s", gid)
        if sids is None:
            LAST_CHECK["at"] = began_
        LAST_CHECK.setdefault("sid", {}).update(looked_)
        if sids is not None:
            return failed
        if app.config["clock_ok"]():
            clear_old_dark()
        for fn_ in SYNC_HOOKS + list(ctx.hooks.regular_check):
            try:
                fn_()
            except Exception:
                app.logger.exception("gallery check: %s", getattr(fn_, "__name__", "hook"))
        try:
            host_caps_check()
        except Exception:
            app.logger.exception("web host check")
        try:
            start_upgrade()
        except Exception:
            app.logger.exception("gallery upgrade after the check")

    def tz_mark():

        return f"{day_close('2026-01-15')},{day_close('2026-07-15')}"

    def retime_all():

        mark = tz_mark()
        r_ = q("SELECT value FROM settings WHERE key='gallery_limits_tz'", one=True)
        if r_ and r_["value"] == mark:
            return
        if r_ and has_host():
            fp_now, host_ = host_fingerprint(), gallery_host()
            failed = 0
            for r in q("""SELECT s.gallery_id, g.host_fp FROM galleries g JOIN sessions s ON s.id=g.session_id
                          WHERE g.upload_state='up' AND g.removed_at IS NULL AND COALESCE(g.adopted_old, 0)=0"""):
                if not GID_OK.match(r["gallery_id"] or "") or (r["host_fp"] and r["host_fp"] != fp_now):
                    continue
                try:
                    retime_limits(r["gallery_id"], host_)
                except Exception:
                    app.logger.exception("gallery limits after a time zone change %s", r["gallery_id"])
                    failed += 1
            if failed:
                return
        elif r_:
            return
        x("INSERT INTO settings (key, value) VALUES ('gallery_limits_tz', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
          (mark,))

    def clear_old_dark():

        cut = (date.today() - timedelta(days=DARK_KEEP_DAYS)).isoformat()
        for r in q("""SELECT g.session_id AS sid, s.gallery_id FROM galleries g JOIN sessions s ON s.id=g.session_id
                      WHERE g.upload_state='removed' AND g.dark_at IS NOT NULL AND g.dark_at < ?""", (cut,)):
            try:
                if r["gallery_id"] and GID_OK.match(r["gallery_id"]):
                    clear_dark(r["gallery_id"])
                x("UPDATE galleries SET dark_at=NULL WHERE session_id=?", (r["sid"],))
            except Exception:
                app.logger.exception("gallery dark page %s", r["gallery_id"])

    def draft_status(r, sent, found=None):

        import items
        gid, key_ = r["gallery_id"], r["ekey"] or r["key"]
        if not isinstance(sent, dict):
            sent = {PICKS_FILE: sent} if sent else {}
        drafts = device_copies(gid, key_, "draft", found=found)
        d = picks_blob(gid, DRAFT_FILE, key_)
        if d:
            drafts[DRAFT_FILE] = d
        datas = _sealed_files(drafts, key_, gid, "draft")
        n = at = None
        picking, ats = [], []
        for name, data in datas.items():
            try:
                dp, n_, at_ = open_draft(drafts[name], key_, gid)
                item_ = data["id"]
                if items.state(q, "draft", item_link(gid, name), item_) == "older":
                    return
                items.take(q, x, "draft", item_link(gid, name), item_)
            except Exception:
                continue
            mine = sent.get(f"picks-{device_of(name)}.las" if device_of(name) else PICKS_FILE)
            try:
                same = mine is not None and _same_picks(open_picks(mine, key_, gid), dp)
            except Exception:
                same = False
            if same or (mine is None and not n_):
                continue
            picking.append(data["picks"])
            ats.append(at_)
        if picking:
            n = len(merge_lists(picking))
            at = max((a_ for a_ in ats if a_), key=at_time, default="")
        if at:
            try:
                from datetime import datetime as _dt
                at = _dt.fromisoformat(at.replace("Z", "+00:00")).astimezone().isoformat(timespec="minutes")
            except Exception:
                at = ""
        at = (at or None) if n is not None else None
        if (r["draft_n"], r["draft_at"]) != (n, at):
            x("UPDATE galleries SET draft_n=?, draft_at=? WHERE session_id=?", (n, at, r["sid"]))

    def draft_status_sid(sid):
        r = q("""SELECT g.*, s.gallery_id, s.id AS sid FROM galleries g JOIN sessions s ON s.id=g.session_id
                 WHERE g.session_id=?""", (sid,), one=True)
        if r and GID_OK.match(r["gallery_id"] or "") and not online_download(r["gallery_id"]):
            key_ = r["ekey"] or r["key"]
            draft_status(r, sent_picks(r["gallery_id"], key_))

    app.config["gallery_draft_status_sid"] = draft_status_sid

    def upgrade_and_refit(job=None):

        import refit
        import upgrade_140
        out = upgrade_140.run(ctx, _G(), job)
        if upgrade_140.finished(q):
            done_ = out == "Already done."
            try:
                n = refit.run_all(ctx, _G())
            except Exception:
                app.logger.exception("gallery refit")
                n = None
            if n:
                out = ("" if done_ else out + " ") + f"{n} galler{'y' if n == 1 else 'ies'} given this release's page."
            elif n is None or refit_due():

                out = ("Waiting for your web host to answer. The galleries online keep the pages they have now, "
                       "which work, until it does.")
        guard_once()
        return out

    def guard_due():

        import refit
        r_ = q("SELECT value FROM settings WHERE key='gallery_base_guarded'", one=True)
        return has_host() and not (r_ and r_["value"] == refit.fingerprint(_G()))

    def guard_once():

        import hostfiles
        import refit
        if not guard_due():
            return
        try:
            host = gallery_host()
            with host.session():
                ok = hostfiles.guard_base(host)
        except Exception:
            return
        if ok:
            x("INSERT INTO settings (key, value) VALUES ('gallery_base_guarded',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
              (refit.fingerprint(_G()),))

    app.config["gallery_guard_once"] = guard_once

    app.config["gallery_upgrade_run"] = upgrade_and_refit

    def start_upgrade():
        import jobs as _jobs
        import upgrade_140
        if upgrade_140.finished(q) and not refit_due() and not guard_due():
            return
        quiet_ = ((not upgrade_140.finished(q) and upgrade_140.quiet(ctx, _G()))
                  or (upgrade_140.finished(q) and not refit_due()))
        _jobs.start(app, "upgrade-140", "Updating the galleries online", upgrade_and_refit, quiet=quiet_)

    app.config["gallery_start_upgrade"] = start_upgrade

    def refit_due():
        import refit
        r_ = q("""SELECT 1 FROM galleries WHERE removed_at IS NULL AND upload_state='up' AND sealed_gen=1
                  AND (page_set IS NULL OR page_set != ?) LIMIT 1""", (refit.fingerprint(_G()),), one=True)
        return bool(r_) and has_host()

    @ctx.after_unlock
    def _upgrade_at_unlock():
        with app.app_context():
            try:
                start_upgrade()
            except Exception:
                app.logger.exception("gallery upgrade at unlock")
            try:
                sweep_strays()
            except Exception:
                app.logger.exception("gallery: looking for old folders")

    def host_caps_check():

        import hostcheck
        if not has_host():
            return
        try:
            sweep_strays()
        except Exception:
            app.logger.exception("gallery: looking for old folders")
        r_ = q("SELECT value FROM settings WHERE key='gallery_host_caps'", one=True)
        try:
            caps = json.loads(r_["value"]) if r_ and r_["value"] else {}
        except ValueError:
            caps = {}
        fp_ = host_fingerprint()
        if caps.get("fp") != fp_ or time.time() - float(caps.get("checked") or 0) < 86400 or not caps.get("setup"):
            return
        try:
            caps["now"] = hostcheck.capabilities(gallery_host(), base_url(), check_gallery())
        except Exception as e:
            import errtext
            app.logger.exception("gallery: the daily web host check")
            caps["now"] = hostcheck.not_checked(errtext.words(e))
        caps["checked"] = time.time()
        x("INSERT INTO settings (key, value) VALUES ('gallery_host_caps', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
          (json.dumps(caps),))
        plugin_checks = app.config.get("plugin_host_checks")
        if plugin_checks:
            plugin_checks()

    def upgrade_today():
        import refit
        import upgrade_140
        G_ = _G()
        to_setup = url_for("setup_step", step="galleries") + "#webcert"
        out = [dict(text=t, link=to_setup) if "Check it in Settings, Online galleries" in t else dict(text=t)
               for t in upgrade_140.status_line(q, G_)]
        out += refit.today_lines(G_, q, lambda fp_: host_label(host_cfg_for(fp_)) if host_cfg_for(fp_) else "an earlier web host",
                                 retry=lambda fp_: dict(post=url_for("gallery_refit_retry"), fields={"host": fp_},
                                                        verb="Check again"))
        return out

    ctx.hooks.today.append(upgrade_today)

    def host_alerts():

        import hostcheck
        to_setup = url_for("setup_step", step="galleries") + "#webcert"
        out = [dict(it_, level="fix") for it_ in cert_today(q, to_setup)]
        r_ = q("SELECT value FROM settings WHERE key='gallery_host_caps'", one=True)
        try:
            caps = json.loads(r_["value"]) if r_ and r_["value"] else {}
        except ValueError:
            caps = {}
        if has_host() and caps.get("fp") == host_fingerprint():
            now_ = caps.get("now") or {}
            w_ = hostcheck.worse(caps.get("setup"), now_)
            if w_:
                out.append(dict(text=w_, link=url_for("setup_step", step="galleries"), level="fix"))
            elif now_.get("kind") == "unreachable" and now_.get("redirect") and not out:
                out.append(dict(text="Your web host sent the galleries' address somewhere else at the last daily check. "
                                     "Check it in Settings, Online galleries.",
                                link=url_for("setup_step", step="galleries"), level="fix"))
            elif now_.get("kind") == "unreachable" and not out:
                out.append(dict(text="Your web host could not be reached at the last daily check. Check it in Settings, Online galleries.",
                                link=url_for("setup_step", step="galleries"), level="fix"))
        if not out:
            r_ = q("""SELECT g.upload_error FROM galleries g JOIN sessions s ON s.id=g.session_id
                      WHERE g.upload_state IN ('error', 'up') AND g.upload_error LIKE ? AND s.archived IS NULL
                      AND s.delivery IS NULL AND g.removed_at IS NULL ORDER BY g.session_id DESC LIMIT 1""", (HOST_START + "%",), one=True)
            if r_:
                out.append(dict(text="A gallery upload failed. " + r_["upload_error"],
                                link=url_for("setup_step", step="galleries"), level="fix"))
        return out

    ctx.hooks.alerts.append(host_alerts)
    ctx.hooks.on.setdefault("host_refit", [])

    @app.post("/galleries/refit-retry", endpoint="gallery_refit_retry")
    def gallery_refit_retry():

        import refit
        con_ = ctx.connect()
        try:
            def q_(sql, args=(), one=False):
                rows_ = con_.execute(sql, args).fetchall()
                return (rows_[0] if rows_ else None) if one else rows_
            refit.check_again(lambda sql, args=(): con_.execute(sql, args), q_, (request.form.get("host") or "")[:64])
            con_.commit()
        finally:
            con_.close()
        try:
            start_upgrade()
        except Exception:
            app.logger.exception("gallery refit: check again")
        return redirect(url_for("home"))

    @app.post("/session/<int:sid>/gallery/refit-now", endpoint="gallery_refit_now")
    def gallery_refit_now(sid):

        import refit
        s = session(sid)
        st_ = refit.load_state(q)
        if s["gallery_id"] and s["gallery_id"] not in (st_.get("now") or []):
            st_.setdefault("now", []).append(s["gallery_id"])
            refit.save_state(x, st_)
        try:
            import upgrade_140
            if not upgrade_140.finished(q):
                upgrade_140.ensure(ctx, _G(), sid)
            else:
                refit.run_all(ctx, _G(), only_sid=sid, force=True)
        except Exception as e:
            x("UPDATE galleries SET upload_error=? WHERE session_id=?", (errtext.scrub(e), sid))
        return redirect(url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery")

    def sync_loop():
        import time
        import jobs
        time.sleep(20)
        while True:
            jobs.beat("gallery check", SYNC_MIN * 60)
            if not ctx.unlocked():
                time.sleep(60)
                continue
            try:
                with app.app_context():
                    sync_once()
            except Exception:
                app.logger.exception("gallery sync loop")
            time.sleep(SYNC_MIN * 60)

    if os.environ.get("CRM_GALLERY_SYNC", "1") == "1" and not os.environ.get("CRM_TESTING"):
        threading.Thread(target=sync_loop, name="gallery-sync", daemon=True).start()

    def take_down(sid):

        left = []
        r = q("""SELECT s.gallery_id, g.upload_state, g.removed_at, g.uploaded_at, g.host_fp, g.moved_from, g.dark_at,
                        g.link_was FROM galleries g JOIN sessions s ON s.id=g.session_id WHERE g.session_id=?""", (sid,), one=True)
        if not r or not GID_OK.match(r["gallery_id"] or ""):
            return left
        gid = r["gallery_id"]
        was = r["link_was"] if r["link_was"] and GID_OK.match(r["link_was"]) and r["link_was"] != gid else ""

        def note(fp):
            add_leftover(gid, fp)
            if was:
                add_leftover(was, fp)

        def noted(fp):
            drop_leftover(gid, fp)
            if was:
                drop_leftover(was, fp)

        live = r["upload_state"] in ("uploading", "awaiting") or (r["upload_state"] == "up" and not r["removed_at"])
        if not (live or r["upload_state"] or r["uploaded_at"] or r["host_fp"] or r["moved_from"]):
            return left
        from vault import web as VW
        hc = VW.config()
        fp_now = fingerprint_of(hc.get("gallery_host"))
        off = hc.get("gallery_host_off")
        at = r["host_fp"] or (fingerprint_of(off) if off and not fp_now else fp_now)

        on_cur = bool(fp_now) and (at == fp_now or r["upload_state"] in ("uploading", "awaiting"))
        done_cur = False
        if live:

            x("UPDATE galleries SET removed_at=?, upload_state='removed', close_on=NULL WHERE session_id=?", (date.today().isoformat(), sid))
            from flask import g as _gc, has_app_context as _hac
            if _hac() and "db" in _gc:
                _gc.db.commit()

            if on_cur:
                try:
                    delete_gallery(gid)
                except Exception:
                    x("UPDATE galleries SET removed_at=?, upload_state=? WHERE session_id=?", (r["removed_at"], r["upload_state"], sid))
                    raise
                done_cur = True
        if fp_now and not done_cur:
            note(fp_now)
            try:
                remove_from(gid, gallery_host())
                noted(fp_now)
            except Exception:
                app.logger.exception("gallery %s of a deleted session on the host in use", gid)
                left.append(fp_now)
        places = [fingerprint_of(off)] if off and not fp_now else []
        places += [fingerprint_of(h) for h in earlier_host_cfgs(hc)]
        for fp in dict.fromkeys(p_ for p_ in places if p_ and p_ != fp_now):
            note(fp)
            n_, why = take_down_earlier(gid, fp)
            if why:
                left.append(fp)
            else:
                noted(fp)
        return left

    def gallery_online(sid):

        r = q("""SELECT 1 FROM galleries WHERE session_id=? AND (upload_state IN ('uploading', 'awaiting')
                 OR (upload_state='up' AND removed_at IS NULL))""",
              (sid,), one=True)
        return bool(r)

    app.config["gallery_online"] = gallery_online

    app.config["gallery_take_down"] = take_down

    def reset_online():

        r = q("""SELECT COUNT(*) AS n FROM galleries g JOIN sessions s ON s.id=g.session_id
                 WHERE s.gallery_id IS NOT NULL AND s.gallery_id != '' AND (g.upload_state IN ('uploading', 'awaiting')
                 OR (g.upload_state='up' AND g.removed_at IS NULL))""", one=True)
        return r["n"] if r else 0

    def reset_take_down(job=None):

        rows = q("""SELECT g.session_id AS sid, s.gallery_id, g.host_fp, g.link_was, g.upload_state, g.removed_at
                    FROM galleries g JOIN sessions s ON s.id=g.session_id
                    WHERE s.gallery_id IS NOT NULL AND s.gallery_id != ''""")
        if job is not None:
            job["total"] = len(rows)
        down = noted = 0
        for r in rows:
            live = r["upload_state"] in ("uploading", "awaiting") or (r["upload_state"] == "up" and not r["removed_at"])
            try:
                take_down(r["sid"])
                down += live
            except Exception:
                app.logger.exception("gallery %s at a reset", r["gallery_id"])
                try:
                    fp_ = r["host_fp"] or host_fingerprint()
                except Exception:
                    fp_ = r["host_fp"] or ""
                if fp_ and GID_OK.match(r["gallery_id"] or ""):
                    add_leftover(r["gallery_id"], fp_)
                    if r["link_was"] and GID_OK.match(r["link_was"]):
                        add_leftover(r["link_was"], fp_)
                    noted += 1
            if job is not None:
                job["done"] = job.get("done", 0) + 1
        from flask import g as _gc, has_app_context as _hac
        if _hac() and "db" in _gc:
            _gc.db.commit()
        return down, noted

    app.config["gallery_reset_online"] = reset_online
    app.config["gallery_reset_take_down"] = reset_take_down

    SERVED_KEY = "served_check"
    SERVED_EVERY_MIN = 60

    def served_check(force=False):

        import time as _t
        import hostcheck
        import refit
        if not has_host():
            return
        st = refit.load_state(q, SERVED_KEY)
        now = _t.time()
        if not force and now - float(st.get("last") or 0) < SERVED_EVERY_MIN * 60:
            return
        st["last"] = now
        try:
            fp_now = host_fingerprint()
        except Exception:
            return
        rel = refit.fingerprint(_G())
        rows = q("""SELECT g.*, s.gallery_id, s.id AS sid FROM galleries g JOIN sessions s ON s.id=g.session_id
                    WHERE g.upload_state='up' AND g.removed_at IS NULL AND (g.host_fp IS NULL OR g.host_fp=?)
                    AND g.page_set=?""", (fp_now, rel))
        bad = st.get("bad") if isinstance(st.get("bad"), dict) else {}
        keep = {}
        base = base_url()
        host = None
        for r in rows:
            gid = r["gallery_id"]
            if not GID_OK.match(gid or ""):
                continue
            try:
                local = (OUT_ROOT / gid / "index.html").read_text()
            except OSError:
                continue
            want = refit.page_for(_G(), gid, local)
            code, body = hostcheck.fetch(hostcheck.join(base, f"{gid}/index.html"))
            if code == 0:
                if gid in bad:
                    keep[gid] = bad[gid]
                continue
            what = []
            if code != 200 or body != want:
                what.append("the page as served")
            try:
                host = host or gallery_host()
                with host.session():
                    stored = _read(host, f"{gid}/index.html")
                    if stored is not None and stored != want:
                        what.append("the page on the host")
                    for n_ in sorted(HOST_SCRIPTS):
                        b_ = _read(host, f"{gid}/{n_}")
                        if b_ is not None and b_ != refit.script_bytes(_G(), n_):
                            what.append(n_)
            except Exception:
                app.logger.exception("served-page check %s", gid)
            if what:
                was_ = bad.get(gid) or {}
                keep[gid] = dict(sid=r["sid"], what=what, n=int(was_.get("n") or 0) + 1,
                                 since=was_.get("since") or date.today().isoformat())
                if keep[gid]["n"] == 2:
                    ctx.audit("The gallery page or scripts on the web host are not the ones Lumen Aureum put there ("
                              + ", ".join(what) + ")", sid=r["sid"], who="Lumen Aureum")
        st["bad"] = keep
        refit.save_state(x, st, SERVED_KEY)

    SYNC_HOOKS.append(served_check)

    def arca_check():

        import arcacollect
        if not has_host() or static_host():
            return
        import jobs as jobs_
        import arca_session
        con_ = ctx.connect()
        said = []
        fp_ = host_fingerprint()
        busy_ = lambda sid: sid is not None and jobs_.running(arca_session.job_key(sid))
        try:

            arcacollect.stamp_unknown(con_, fp_, arca_host_name())
            con_.commit()
            if arcacollect.sync_rows(con_, lambda text, sid=None: said.append((text, sid)), gallery_host(), base_url(),
                                     host_fp=fp_):
                con_.commit()

            arcacollect.retry_held(con_, lambda text, sid=None: said.append((text, sid)), gallery_host(),
                                   busy=busy_, host_fp=fp_)

            arcacollect.end_sets(con_, gallery_host(), fp_, busy=busy_)
        finally:
            con_.close()
        for text, sid in said:
            ctx.audit(text, sid=sid, who="Lumen Aureum")
        reached_ = app.config.get("sealed_file_reached")
        for sid in {sid for _text, sid in said if sid is not None}:
            if callable(reached_):
                reached_(sid)

    SYNC_HOOKS.append(arca_check)

    def arca_held_today():

        import arcacollect
        try:
            con_ = ctx.connect()
            try:
                n = len(arcacollect.stuck(con_))
            finally:
                con_.close()
        except Exception:
            return []
        out = []
        if n:
            out.append(dict(text=(f"{n} sealed file{'s' if n != 1 else ''} could not be taken off your web host after "
                                  "several tries. Lumen Aureum keeps trying at every check. Make sure the web host can "
                                  "be reached (Settings, Online galleries)"), link=url_for("galleries_view")))

        try:
            con_ = ctx.connect()
            try:
                away = arcacollect.elsewhere(con_, host_fingerprint() if has_host() else "")
            finally:
                con_.close()
        except Exception:
            away = {}
        by_host = {}
        for v in away.values():
            name = str(v.get("host") or "") or (host_label(host_cfg_for(v.get("fp"))) if host_cfg_for(v.get("fp"))
                                                 else "(no longer set up here)")
            by_host[name] = by_host.get(name, 0) + 1
        for name, k in sorted(by_host.items()):
            out.append(dict(text=(f"A sealed file is still on your previous web host {name}. Remove it there, or "
                                  "reconnect that host so the app can remove it" if k == 1 else
                                  f"{k} sealed files are still on your previous web host {name}. Remove them there, or "
                                  "reconnect that host so the app can remove them"),
                            link=url_for("sealed_file_elsewhere")))
        return out

    ctx.hooks.today.append(arca_held_today)

    app.config["gallery_arca"] = dict(base_url=base_url, host=gallery_host, caps=host_check_now, static=static_host,
                                      has_host=has_host, fp=host_fingerprint, label=arca_host_name)
    app.config["gallery_served_check"] = served_check

    def served_changed(sid=None):

        import refit
        bad = refit.load_state(q, SERVED_KEY).get("bad") or {}
        out = {int(v.get("sid") or 0): v.get("what") or [] for v in bad.values()
               if isinstance(v, dict) and int(v.get("n") or 0) >= 2}
        return out.get(sid) if sid is not None else out

    app.config["gallery_served_changed"] = served_changed

    def served_today():
        out = []
        for sid_, what in served_changed().items():
            r_ = q("SELECT h.name, s.household_id FROM sessions s JOIN households h ON h.id=s.household_id WHERE s.id=?",
                   (sid_,), one=True)
            if not r_:
                continue
            out.append(dict(text=f"The gallery of {r_['name']} on your web host is not what Lumen Aureum put there "
                                 f"({', '.join(what)} changed). Someone with access to your web host may have changed "
                                 "it: take it down now, then check your web host account",
                            link=url_for("client_stage", hid=r_["household_id"]) + f"?s={sid_}#gallery"))
        return out

    ctx.hooks.today.append(served_today)

    def _served_forget(gid):
        import refit
        st = refit.load_state(q, SERVED_KEY)
        if gid in (st.get("bad") or {}):
            st["bad"].pop(gid, None)
            refit.save_state(x, st, SERVED_KEY)

    @app.post("/session/<int:sid>/gallery/closing-day", endpoint="gallery_closing_day")
    def gallery_closing_day(sid):

        from flask import session as _fs, g as _g
        s = session(sid)
        g = gal(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if not (g and g["upload_state"] == "up" and not g["removed_at"]) or restored_once(g):
            return redirect(back)
        if redo_flag(g):
            _g.refused = True
            _fs["notice"] = REDO_WORDS
            return redirect(back)
        try:
            day = date.fromisoformat((request.form.get("day") or "")[:10])
        except ValueError:
            day = None
        if not day or not (date.today() < day <= date.today() + timedelta(days=CLOSE_MAX_DAYS)):
            _g.refused = True
            _fs["notice"] = f"Nothing was changed: pick a day from tomorrow to {ctx.nice((date.today() + timedelta(days=CLOSE_MAX_DAYS)).isoformat())}."
            return redirect(back)
        x("UPDATE galleries SET close_on=? WHERE session_id=?", (day.isoformat(), sid))
        ctx.audit(f"Gallery closing day set to {ctx.nice(day.isoformat())}", sid=sid)
        try:
            window_changed(sid, strict=True)
        except Exception as e:
            app.logger.exception("gallery closing day %s", sid)
            _fs["notice"] = (f"Saved: the gallery closes after {ctx.nice(day.isoformat())}. The web host could not be told "
                             f"yet ({errtext.words(e, 120)}); the app takes the gallery down that day all the same.")
            _fs["notice_refused"] = "warn"
        return redirect(back)

    @app.post("/session/<int:sid>/gallery/close-now", endpoint="gallery_close_now")
    def gallery_close_now(sid):

        from flask import session as _fs, g as _g
        s = session(sid)
        g = gal(sid)
        back = ctx.safe_back(request.form.get("back")) or url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if not (g and g["upload_state"] == "up" and not g["removed_at"]):
            return redirect(back)
        x("UPDATE galleries SET close_on=? WHERE session_id=?", ((date.today() - timedelta(days=1)).isoformat(), sid))
        ctx.audit("Gallery closed early", sid=sid)
        try:
            sync_once([sid])

        except Exception:
            app.logger.exception("gallery close now %s", sid)
        g = gal(sid)
        if not (g and g["upload_state"] == "removed"):
            _g.refused = True
            _fs["notice"] = "The web host could not be reached to close it now. It comes down at the next check."
        else:
            at_ = [g["host_fp"]] if g["host_fp"] and g["host_fp"] != host_fingerprint() else []
            fps_ = at_ + left_on(g, s["gallery_id"])
            still = still_open(g, fps_)
            if still:
                _fs["notice"] = ("The gallery is not closed everywhere yet. " if was_there(g, fps_) else "The gallery is closed. ") + still
                _fs["notice_refused"] = "warn"
        return redirect(back)

    @app.post("/session/<int:sid>/gallery/take-down", endpoint="gallery_take_down_now")
    def gallery_take_down_now(sid):

        from flask import session as _fs
        s = session(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        from flask import g as _g
        try:
            g = gal(sid)
            fps_ = take_down(sid)
            still = still_open(g, fps_)
        except Exception as e:
            _g.refused = True
            _fs["notice"] = f"The web host did not let the gallery come down ({errtext.words(e, 120)}). Try again, or remove it there."
            return redirect(back)
        _served_forget(s["gallery_id"])
        if still:
            _g.audit_note = still
            _fs["notice"] = ("The gallery is not off the web everywhere yet. " if was_there(g, fps_) else
                             "The gallery is off the web host you use now. ") + still
            _fs["notice_refused"] = "warn"
            return redirect(back)
        _fs["notice"] = "The gallery is off the web host. Check your web host account before you put it back online."
        return redirect(back)

    @app.post("/session/<int:sid>/gallery/put-back-page", endpoint="gallery_put_back_page")
    def gallery_put_back_page(sid):

        import refit
        s = session(sid)
        x("UPDATE galleries SET page_set=NULL WHERE session_id=?", (sid,))
        try:
            refit.run_all(ctx, _G(), only_sid=sid, force=True)
        except Exception as e:
            x("UPDATE galleries SET upload_error=? WHERE session_id=?", (errtext.scrub(e), sid))
        _served_forget(s["gallery_id"])
        return redirect(url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery")

    REPLACED_TASK = "Send the client the new gallery link"

    @app.post("/session/<int:sid>/gallery/replace-link", endpoint="gallery_replace_link")
    def gallery_replace_link(sid):

        from flask import g as _g
        s = session(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if being_deleted(s):
            return refuse_deleting(s, back)
        g = gal(sid)
        from flask import session as _fs
        if not g or not g["built_at"]:
            _g.refused = True
            _fs["notice"] = "This gallery has no link yet: its link is made when the gallery is built."
            return redirect(back)
        if JOBS.get(sid, {}).get("state") == "running" or sid in UPDATING or g["upload_state"] in ("uploading", "awaiting"):
            _g.refused = True
            _fs["notice"] = "The gallery is being built or put online. Replace its link once that has finished."
            return redirect(back)

        src_dir = (g["source_dir"] or "").rstrip("/")
        if src_dir and FOLDERS:
            p_ = in_photos(src_dir)
            have = bool(p_ and p_.is_dir() and list_jpegs(p_))
        else:
            have = bool(uploaded(sid, "final") or uploaded(sid))
        if not have:
            _g.refused = True
            _fs["notice"] = ("The photos this gallery was built from are no longer here, so it can't be built again at a "
                             "new link. Its link was not changed.")
            return redirect(back)
        old = s["gallery_id"]
        try:
            fps_ = take_down(sid)
            still, there_ = still_open(g, fps_), bool(was_there(g, fps_))
        except Exception as e:
            app.logger.exception("replace link: taking the old folder down")
            _g.refused = True
            _fs["notice"] = (f"The old link could not be taken down ({errtext.scrub(e, 120) or 'the web host did not answer'}). "
                             "Nothing was changed; try again once the web host answers.")
            return redirect(back)
        import hashlib as _hl

        old_key = g["ekey"] or g["key"]
        carried = {}
        if GID_OK.match(old or ""):
            for name in (PICKS_FILE, DRAFT_FILE):
                blob = kept_copy(old, name)
                if not blob:
                    continue
                try:
                    carried[name] = signata.open_link(PURPOSE_OF[name], old, key_bytes(old_key), blob)
                except Exception:
                    app.logger.warning("replace link: the kept %s does not open; not carried", name)
        new, key = new_gid(), new_key()
        word = (s["gallery_codeword"] if "gallery_codeword" in s.keys() else "") or ""
        if not codeword_made(word):
            typed_ = bool(norm_codeword(word))
            word = suggest_codeword()
            x("UPDATE sessions SET gallery_codeword=? WHERE id=?", (word, sid))
            if typed_:
                x("UPDATE galleries SET cw_tell=1 WHERE session_id=?", (sid,))
        new_ekey = codeword_key(key, new, word)
        picks_hash = ""
        for name, payload in carried.items():
            env = signata.seal_link(PURPOSE_OF[name], new, key_bytes(new_ekey), payload)
            keep_host_copy(new, name, env)
            if name == PICKS_FILE:
                picks_hash = _hl.sha256(env).hexdigest()
        app.config["remember_offered"](sid)
        x("UPDATE sessions SET gallery_id=?, letter_mailed=NULL WHERE id=?", (new, sid))
        x("""UPDATE galleries SET key=?, ekey='', built_at=NULL, out_dir='', upload_state=NULL, upload_error='',
             uploaded_at=NULL, removed_at=NULL, dark_at=NULL, restored_at=NULL, restore_days=NULL, restore_once=NULL,
             host_fp=NULL, link_base=NULL, moved_from=NULL, link_was=NULL, was_open=0, was_fp=NULL, page_set=NULL,
             picks_hash=?, draft_n=NULL, draft_at=NULL, prune_due=NULL, cw_fixed=NULL WHERE session_id=?""",
          (key, picks_hash, sid))
        for t_ in ("print_galleries", "print_orders", "print_order_oids"):
            try:
                x("UPDATE " + __import__("db").ident(t_) + " SET gid=? WHERE gid=?", (new, old))
            except Exception as e:
                if "no such table" not in str(e):
                    raise
        x("UPDATE OR IGNORE sealed_seen SET link=? WHERE link=?", (new, old))
        if GID_OK.match(old or ""):
            shutil.rmtree(OUT_ROOT / old, ignore_errors=True)
            shutil.rmtree(KEPT_ROOT / old, ignore_errors=True)
        if not q("SELECT 1 FROM tasks WHERE session_id=? AND title=? AND done IS NULL", (sid, REPLACED_TASK), one=True):
            x("INSERT INTO tasks (id, session_id, title, due, sort, stage, own) VALUES (?,?,?,?,999,?,1)",
              (ctx.next_id("tasks"), sid, REPLACED_TASK, date.today().isoformat(), s["stage"]))

        letter_ = ctx.C.delivery_method(s["type"], s["delivery_method"]) == "link" or bool(s["letter_mailed"])
        ctx.audit(("Replaced the gallery's link, but the old link is not off the web everywhere. " + still + " The" if there_ else
                   "Replaced the gallery's link: the old link no longer opens anything on the web host in use. " + still + " The" if still else
                   "Replaced the gallery's link: the old link no longer opens anything (what the client sent there was "
                   "collected first, and their picks and draft go to the new link). The") + "  gallery is being built again at its new link; put it online, then send the "
                  "client the new link" + (" with a new QR letter." if letter_ else "."), sid=sid)
        if still:
            _fs["notice_refused"] = "warn"
        _fs["notice"] = (("The old link is not off the web everywhere yet. " + still if there_ else
                           "The old link no longer opens anything on the web host you use now. " + still if still else
                          "The old link no longer opens anything.") + " The gallery is being built at its new link: put it online "
                         "when it's ready, then send the client the new link" + (" (a new QR letter)." if letter_ else " (Email link)."))
        start_build(sid, None if (src_dir and FOLDERS) else "uploads", src_dir, "1")
        return redirect(back)

    app.config.setdefault("quiet_endpoints", set()).add("gallery_replace_link")

    MARKED, FOR_PICKING, AFTER_PICKING = 1, 2, 3

    def what_built(sid, marked, download):

        if marked:
            return MARKED
        s, g_ = session(sid), gal(sid)
        old_ = sid <= int(ctx.setting("sids_before_20") or 0)
        if not old_ and not download and picking_type(s) and not picks_in(s) and not no_picks_chosen(sid):
            return FOR_PICKING
        online = g_ and g_["upload_state"] == "up" and not g_["removed_at"]
        return AFTER_PICKING if online and not download and g_["proof"] else 0

    def proof_built(sid):

        g_ = gal(sid)
        return bool(g_ and g_["built_at"] and "proof" in g_.keys() and (
            g_["proof"] == MARKED or g_["proof"] == FOR_PICKING and not no_picks_chosen(sid)))

    def final_waits(sid):

        g_ = gal(sid)
        gid = (session(sid) or {"gallery_id": ""})["gallery_id"]
        if not g_ or g_["upload_state"] != "up" or g_["removed_at"] or not GID_OK.match(gid or "") or online_is_current(gid):
            return 0
        if g_["proof"] == AFTER_PICKING or (is_download(gid) and not online_download(gid)):
            return ctx.release_blocked(sid)
        return 0

    app.config["gallery_proofs"] = proof_built

    def finished(sid):

        g_, gid = gal(sid), (session(sid) or {"gallery_id": ""})["gallery_id"] or ""
        if not g_ or proof_built(sid) and not online_download(gid):
            return ""
        if g_["upload_state"] in ("up", "removed"):
            proofs_up = (g_["upload_state"] == "up" and GID_OK.match(gid) and not online_is_current(gid) and not online_download(gid)
                         and (g_["proof"] == AFTER_PICKING or is_download(gid)))
            if not proofs_up:
                return "online"
        return "built" if g_["built_at"] else ""
    app.config["gallery_finished"] = finished

    def download_built(sid):

        s_ = q("SELECT gallery_id FROM sessions WHERE id=?", (sid,), one=True)
        g_ = gal(sid)
        return bool(s_ and g_ and g_["built_at"] and is_download(s_["gallery_id"]))

    def download_online(sid):

        s_ = q("SELECT gallery_id FROM sessions WHERE id=?", (sid,), one=True)
        return bool(s_ and online_download(s_["gallery_id"]))

    def restored_end(sid):

        import sqlite3
        try:
            r = q("SELECT restored_at, restore_days, restore_once, upload_state, removed_at FROM galleries WHERE session_id=?",
                  (sid,), one=True)
        except sqlite3.OperationalError:
            return None
        if not (r and r["restored_at"] and r["upload_state"] != "removed" and not r["removed_at"]):
            return None
        return date.fromisoformat(restored_until(r, gdays(sid)))

    app.config["gallery_restored_end"] = restored_end

    def removed_on(sid):

        import sqlite3
        try:
            r = q("SELECT upload_state, removed_at FROM galleries WHERE session_id=?", (sid,), one=True)
        except sqlite3.OperationalError:
            return None
        if not (r and r["removed_at"]):
            return None
        try:
            return date.fromisoformat(str(r["removed_at"])[:10])
        except ValueError:
            return None

    app.config["gallery_removed_on"] = removed_on
    app.config["gallery_download"] = download_built
    app.config["gallery_download_online"] = download_online
    app.config["gallery_brand"] = gallery_brand

    def gdays(sid):
        r_ = q("SELECT type FROM sessions WHERE id=?", (sid,), one=True)
        return ctx.C.gallery_days(r_["type"] if r_ else None)

    def window_changed(sid, strict=False):

        r = q("""SELECT s.id AS sid, s.gallery_id, s.extension_used, s.first_visit, s.sd_shipped, g.uploaded_at, g.restored_at, g.restore_days, g.restore_once,
                        g.adopted, g.adopted_old, g.adopt_until, g.close_on
                 FROM galleries g JOIN sessions s ON s.id=g.session_id
                 WHERE g.session_id=? AND g.upload_state='up' AND g.removed_at IS NULL""", (sid,), one=True)
        if not r or not r["gallery_id"] or adopted_old(r):
            return
        up = date.fromisoformat((r["uploaded_at"] or date.today().isoformat())[:10])
        try:
            put_limits(r["gallery_id"], gdays(sid) * (2 if r["extension_used"] else 1),
                       (up + timedelta(days=ctx.C.GALLERY_UNOPENED_DAYS)).isoformat(),
                       until=closing_set(r) or restored_until(r, gdays(sid) * (2 if r["extension_used"] else 1))
                       or adopted_until(r, gdays(sid)) or opened_until(r),
                       once=restored_once(r))
            x("UPDATE galleries SET limits_until=COALESCE(?, limits_until) WHERE session_id=?", (opened_until(r), sid))
        except Exception:
            if strict:
                raise
            app.logger.exception("gallery limits update")

    def once_rebuilt(sid, gid):

        r = q("SELECT key, ekey, restored_at, restore_once FROM galleries WHERE session_id=?", (sid,), one=True)
        if not r or not restored_once(r):
            return None
        pieces = zip_pieces(gid, r["ekey"] or r["key"])
        x("UPDATE galleries SET restore_once=? WHERE session_id=?", (",".join(pieces) or None, sid))
        return pieces

    ctx.hooks.on["gallery_window_changed"].append(window_changed)

    @app.post("/gallery/sync", endpoint="gallery_sync_now")
    def gallery_sync_now():

        import jobs as _jobs

        def work(job):
            sync_once()
            return "Done: opened dates and picks are up to date."
        _jobs.start(app, "gallery-check", "Checking the galleries", work)
        return redirect(ctx.safe_back(request.form.get("back")) or url_for("home"))

    def online_sids(sids):

        if not sids or not has_host():
            return []
        return [r["session_id"] for r in q(f"""SELECT session_id FROM galleries WHERE upload_state='up' AND removed_at IS NULL
                                              AND session_id IN ({",".join("?" * len(sids))})""", tuple(sids))]

    def client_check(sids):

        sids = online_sids(sids)
        if not sids:
            return {}
        snap = lambda: {r["sid"]: r for r in q(f"""SELECT s.id AS sid, s.gallery_id, s.first_visit, s.sd_shipped, s.retouch_picks,
                                                      g.draft_n, g.upload_state FROM sessions s JOIN galleries g ON g.session_id=s.id
                                                      WHERE s.id IN ({",".join("?" * len(sids))})""", tuple(sids))}
        before = snap()
        failed = sync_once(sids)
        got = []
        for sid, a in snap().items():
            b = before.get(sid)
            if not b:
                continue
            if a["first_visit"] and not b["first_visit"] and (a["sd_shipped"] and not b["sd_shipped"]
                                                              or online_download(a["gallery_id"])):
                got.append("they opened the download gallery")
            elif a["first_visit"] and not b["first_visit"]:
                got.append("they opened the gallery")
            if (a["retouch_picks"] or "") != (b["retouch_picks"] or ""):
                n = len([n_ for n_ in (a["retouch_picks"] or "").splitlines() if n_.strip()])
                got.append(f"their picks came in ({n} to retouch)")
            elif a["draft_n"] is not None and a["draft_n"] != b["draft_n"]:
                got.append(f"they are still picking ({a['draft_n']} marked)")
            if a["upload_state"] == "removed" and b["upload_state"] != "removed":
                got.append("the gallery's last day has passed, so it was taken down")
        return dict(got=got, failed=bool(failed), read=failed < len(sids))

    ctx.hooks.client_checks.append(client_check)

    def client_online(sids):

        on_ = online_sids(sids)
        down_ = [UNREAD[s_]["since"] for s_ in on_ if s_ in UNREAD]
        if down_:
            return dict(n=len(on_), at=max((last_read(s_) for s_ in on_), default=0) or None, unread=min(down_))
        ats = [t_ for t_ in [LAST_CHECK.get("at")] + [(LAST_CHECK.get("sid") or {}).get(s_) for s_ in on_] if t_]
        if ats and any(UP_AT.get(s_, 0) > max(ats) for s_ in on_):
            ats = []
        return dict(n=len(on_), at=max(ats) if on_ and ats else None)

    ctx.hooks.client_online.append(client_online)

    def picks_by_email(s, g):

        gid = s["gallery_id"] or ""
        return bool(g and g["built_at"] and (g["upload_state"] or "") == "up" and not g["removed_at"]
                    and GID_OK.match(gid) and online_is_current(gid) and not is_download(gid)
                    and not gate_built(gid) and not picks_in(s) and s["stage"] != "closed")

    def no_way_to_pick(s, g):

        gid = s["gallery_id"] or ""
        if not (g and g["built_at"] and has_host() and (g["upload_state"] or "") != "removed") or is_adopted(g) or picks_in(s):
            return ""
        p_ = built_picks(gid, g["ekey"] or g["key"])
        if not (p_.get("retouch") or p_.get("market")) or p_.get("email"):
            return ""
        runs = not static_host() and host_check_now().get("kind") == "ok"
        if p_.get("post") and runs:
            return ""
        return "rebuild" if runs or contact_email() else "email"

    def window(s, g):

        gid = s["gallery_id"] or ""
        days = ctx.C.gallery_days(s["type"])
        expires = ext_date = None
        dl_online = online_download(gid)
        opened = dl_start(s["id"], s["sd_shipped"], s["first_visit"]) if dl_online else s["first_visit"]
        restored = bool(g and "restored_at" in g.keys() and g["restored_at"] and (g["upload_state"] or "") != "removed")
        if restored:
            opened = g["restored_at"]
            days = g["restore_days"] or days
        if opened:
            first = date.fromisoformat(opened[:10])

            expires = first + timedelta(days=days * (2 if s["extension_used"] and not restored else 1))
            ext_date = first + timedelta(days=days * 2)
        a_until = None if restored or not g else adopted_until(dict(adopt_until=g["adopt_until"], restored_at=None,
                                                                    extension_used=s["extension_used"]), days)
        if a_until:
            expires = date.fromisoformat(a_until)
            ext_date = date.fromisoformat(g["adopt_until"][:10]) + timedelta(days=days)
        set_ = closing_set(g) if g and (g["upload_state"] or "") == "up" and not g["removed_at"] else None
        if set_:
            expires, ext_date = date.fromisoformat(set_), None
        return dict(days=days, win=days * (2 if s["extension_used"] and not restored else 1), opened=opened,
                    restored=restored, dl_online=dl_online, expires=expires, ext_date=ext_date)

    def new_photos(s, g, use_fin):

        gid = s["gallery_id"] or ""
        if g and g["built_at"] and is_download(gid) != (wants_download(s) or is_adopted(g)):
            return 0
        if use_fin and not (g and is_download(gid)):
            return new_since_build(s, g, "final")
        return new_since_build(s, g, "export")

    def codeword_changed(s, g):

        gid = s["gallery_id"] or ""
        return bool(g and g["built_at"] and not g["cw_fixed"] and codeword_key_cached(
            g["key"], cw_id(g, gid), (s["gallery_codeword"] if "gallery_codeword" in s.keys() else "") or "")
            != (g["ekey"] or g["key"]))

    def held_for(s):

        return ctx.deposit_held(s["id"]) if proof_built(s["id"]) else ctx.release_blocked(s["id"])

    def galleries_shown():

        if not ctx.active():
            return False
        return bool(ctx.C.galleries_on() or q("""SELECT 1 FROM galleries WHERE built_at IS NOT NULL OR adopted IS NOT NULL
                                                  OR COALESCE(upload_state, '') IN ('up', 'removed') LIMIT 1""", one=True))

    add_nav_ = app.config.get("add_nav")
    if add_nav_:
        add_nav_("galleries", "Galleries", "galleries_view", "sessions", galleries_shown)

    def galleries_page_card(s, g, k):

        sid, gid = s["id"], s["gallery_id"] or ""
        us = g["upload_state"] or ""
        job = JOBS.get(sid)
        building = bool(job and job.get("state") == "running")
        w = window(s, g)
        expires, today_ = w["expires"], k["today"]
        host_up = us == "up" and not g["removed_at"]
        old = adopted_old(g)
        built = bool(g["built_at"]) or is_adopted(g)
        dl = is_download(gid) if built else False
        picking = not dl and picking_type(s)
        kind = "Download" if dl else "Proofing" if picking or g["proof"] else "Delivery"
        left, closes, on_host_after = None, "", False
        if building and not host_up:
            phase, words = "Not online yet", job.get("label") or "Building the gallery"
        elif us == "removed" or g["removed_at"]:
            phase, words = "Closed", "Closed " + ctx.nice((g["removed_at"] or "")[:10]) + (
                "" if gid in k["leftovers"] or g["dark_at"] and g["host_fp"] and k["has_host"] and g["host_fp"] != k["fp"] else ", off the web")
        elif host_up and expires:
            left, closes = (expires - today_).days, expires.isoformat()
            if w["restored"] and g["restore_once"]:
                phase, words = "Online", "One download, then off the web · at the latest " + ctx.nice(closes)
            elif left < 0:
                phase, words, on_host_after = "Closed", "Closed " + ctx.nice(closes), True
            elif left <= sunset_days(w["win"]):
                phase = "Closing"
                words = "Closing " + ctx.nice(closes) + " · " + ("today" if left == 0 else f"in {left} day" + ("" if left == 1 else "s"))
            else:
                phase, words = "Online", f"Online until {ctx.nice(closes)} · {left} day{'' if left == 1 else 's'} left"
        elif host_up:
            phase, words = "Online", f"Online · its {w['days']} days start when the client first opens it"
        else:
            phase, words = "Not online yet", "Not online yet"
        if building and host_up:

            words = (job.get("label") or "Rebuilding the gallery") + " · clients see the current copy until the new one replaces it"

        act = []
        if host_up or us == "removed":
            down_ = unread_words(s["id"]) if host_up else ""
            act.append(("Opened " + ctx.nice(w["opened"][:10])) if w["opened"] else
                       down_[:1].upper() + down_[1:] if down_ else
                       "Not opened yet" if last_checked(s["id"]) is not None else "Not checked yet")
            if down_ and w["opened"]:
                act.append(down_)
            if not dl:
                act.append("picks in" if picks_in(s) else f"picking, {g['draft_n']} marked" if g["draft_n"] else "no picks yet")

        needs = []
        if k["served"].get(sid) and host_up and not old:
            needs.append(dict(text="The page your web host serves for this gallery is not the one the app put there",
                              tone="late", act=""))
        if not building and s["stage"] != "closed" and built and not old:
            n_new = new_photos(s, g, build_from_finals(s, len(uploaded(sid, "final"))))
            n_old = old_build(s, g)
            if n_new:
                needs.append(dict(text=OLD_BUILD.format(photos=f"{n_old} photo" + ("" if n_old == 1 else "s")) if n_old else
                                  f"{n_new} new photo" + ("" if n_new == 1 else "s") + " since the gallery was made",
                                  tone="attention", act=""))
        if not building and codeword_changed(s, g):
            needs.append(dict(text="The passphrase changed after this build", tone="attention", act=""))
        rebuild = bool(not building and details_changed(s, g, k["brand_fp"]) and rebuild_fields(s, g))
        if rebuild:
            needs.append(dict(text="Studio details changed since this build", tone="attention", act=""))
        if built and not building and us not in ("up", "removed", "uploading"):
            owed = held_for(s) if k["has_host"] else None
            if us == "awaiting":
                needs.append(dict(text=g["upload_error"] or HELD_WORDS, tone="attention", act=""))
            elif owed and g["proof"]:
                needs.append(dict(text="Held for payment: " + ctx.money(owed) + " deposit to collect", tone="attention", act=""))
            elif owed:
                needs.append(dict(text="Held for payment: " + ctx.money(owed) + " still due", tone="attention", act=""))
            elif us == "error" and not (g["upload_error"] or "").startswith(("balance", "deposit")):
                needs.append(dict(text="Upload failed", tone="late", act=""))
            elif k["has_host"]:
                needs.append(dict(text=(not us and g["upload_error"]) or "Ready to upload", tone="attention", act=""))
        if host_up and not building and GID_OK.match(gid) and not online_is_current(gid) and not old:
            needs.append(dict(text="The copy online is older than this build", tone="attention", act=""))
        if host_up and g["link_base"] and g["link_base"] != k["base"]:
            needs.append(dict(text="The gallery address changed: send the client the new link", tone="attention", act=""))

        here, sent = folder_sizes(gid)
        manifest_here = bool(GID_OK.match(gid) and (OUT_ROOT / gid / "manifest.bin").is_file())
        host_bytes = (sent if host_up and manifest_here and not old and online_is_current(gid) and not g["prune_due"]
                      else None)
        moved_off = bool(us in ("up", "removed") and g["host_fp"] and (us == "up" or g["dark_at"]) and k["has_host"]
                         and g["host_fp"] != k["fp"])
        if on_host_after:
            needs.append(dict(text="Closed, still on your web host", tone="attention", act="close"))
        if moved_off:
            needs.append(dict(text="This gallery is still on your earlier web host", tone="attention", act="move"))
        elif gid in k["leftovers"] and not host_up:
            needs.append(dict(text="Still on an earlier web host", tone="attention", act="earlier"))

        up_why = ("Being built" if building else "Not built yet" if not built else
                  "Already online" if host_up else "Closed" if us == "removed" else
                  "Uploading now" if us == "uploading" else "On hold" if us == "awaiting" else
                  "No web host set up" if not k["has_host"] else "Held for payment" if held_for(s) else "")
        extras = ["Passphrase" if (g["ekey"] and g["ekey"] != g["key"]) else "No passphrase"]
        offer = k["offer"](s) if callable(k["offer"]) else None
        if offer and offer.get("switch") and not (offer.get("proofs") and offer.get("note")):
            extras.append("Prints offered")
        if sid in k["replaced"]:
            extras.append("Link replaced")
        if is_adopted(g):
            extras.append("Adopted from the web host")
        cover = (url_for("gallery_cover", sid=sid) if manifest_here
                 else url_for("photo_thumb_view", fid=k["fids"][sid]) if sid in k["fids"] else "")
        return dict(sid=sid, hid=s["household_id"], gid=gid, client=s["household"] or "", title=(s["title"] or "").strip(),
                    type=s["type"], type_label=ctx.C.SESSION_TYPES.get(s["type"], s["type"]), kind=kind,
                    whose="Personal" if ctx.C.TYPE_KIND[s["type"]] == "personal" else "Client",
                    n=g["n_files"] or 0, made=(g["built_at"] or "")[:10] or (g["adopted"] or "")[:10],
                    adopted_old=old, since=(g["uploaded_at"] or "")[:10] if host_up else "", phase=phase,
                    words=words, left=left, closes=closes, act=act, needs=needs, here=0 if old else here,
                    host=host_bytes, extras=extras, cover=cover, online=host_up and not building, up_why=up_why,
                    rebuild=rebuild)

    @app.get("/galleries", endpoint="galleries_view")
    def galleries_view():

        from flask import render_template
        gals = {r_["session_id"]: r_ for r_ in q("SELECT * FROM galleries")}
        running = {sid_ for sid_, j_ in JOBS.items() if j_.get("state") == "running"}

        def listed(s_):
            g_ = gals[s_["id"]]
            return bool(g_["built_at"] or g_["adopted"] or s_["id"] in running
                        or (g_["upload_state"] or "") in ("up", "removed", "uploading", "awaiting"))
        rows = [s_ for s_ in q("""SELECT s.*, h.name AS household FROM sessions s JOIN households h ON h.id=s.household_id
                                  WHERE s.id IN (SELECT session_id FROM galleries)""") if listed(s_)]
        has_ = has_host()
        try:
            fp_ = host_fingerprint() if has_ else ""
        except Exception:
            fp_ = ""
        fids = {}
        for r_ in q("""SELECT session_id, id, name FROM photo_files WHERE kind IN ('version', 'export') AND state='done'
                       ORDER BY kind='version' DESC, id"""):
            if r_["session_id"] not in fids:
                fids[r_["session_id"]] = r_["id"]
        k = dict(today=date.today(), has_host=has_, fp=fp_, base=base_url(), served=served_changed() or {}, fids=fids,
                 brand_fp=brand_fingerprint(),
                 offer=app.config.get("prints_offer"),
                 leftovers={r_["gallery_id"] for r_ in q("SELECT gallery_id FROM gallery_leftovers")},
                 replaced={r_["session_id"] for r_ in q("SELECT DISTINCT session_id FROM tasks WHERE title=?", (REPLACED_TASK,))})
        cards = [galleries_page_card(s_, gals[s_["id"]], k) for s_ in rows]
        cards.sort(key=lambda c_: (c_["closes"] or "9999", c_["client"].lower()))
        import jobs as _jobs
        return render_template("galleries.html", cards=cards, today_iso=date.today().isoformat(),
                               n_rebuild=sum(1 for c_ in cards if c_["rebuild"]),
                               rebuilding=_jobs.running("gallery-rebuild-details"),
                               here=sum(c_["here"] for c_ in cards), host=sum(c_["host"] or 0 for c_ in cards),
                               n_host=sum(1 for c_ in cards if c_["host"] is not None))

    def stale_details():

        fp_ = brand_fingerprint()
        out = []
        for g_ in q("SELECT * FROM galleries WHERE built_at IS NOT NULL ORDER BY session_id"):
            s_ = q("""SELECT s.*, h.name AS household FROM sessions s JOIN households h ON h.id=s.household_id
                      WHERE s.id=?""", (g_["session_id"],), one=True)
            if not s_ or being_deleted(s_) or JOBS.get(s_["id"], {}).get("state") == "running":
                continue
            f_ = rebuild_fields(s_, g_) if details_changed(s_, g_, fp_) else None
            if f_:
                out.append((s_["id"], f_, (s_["title"] or "").strip() or s_["household"] or ""))
        return out

    def details_today():

        import jobs as _jobs
        if _jobs.running("gallery-rebuild-details"):
            return []
        n = len(stale_details())
        if not n:
            return []
        return [dict(text=f"{n} galler{'y shows' if n == 1 else 'ies show'} old studio details",
                     link=url_for("galleries_view") + "#gal-rebuild")]

    ctx.hooks.today.append(details_today)

    @app.post("/galleries/rebuild-details", endpoint="galleries_rebuild_details")
    def galleries_rebuild_details():

        import jobs as _jobs
        back = url_for("galleries_view")
        todo = stale_details()
        if not todo:
            return redirect(back)

        def work(job):
            job["total"], made, failed = len(todo), 0, []
            cur = {}

            def now_():

                if not cur:
                    return ""
                st_ = JOBS.get(cur["sid"]) or {}
                if st_.get("state") != "running":
                    return cur["who"]
                what_ = st_.get("label") or "Making the gallery"

                n_ = "" if not st_.get("total") or "photo " in what_ or "%" in what_ else f", photo {st_['done']} of {st_['total']}"
                return f"{cur['who']}: {what_[:1].lower()}{what_[1:]}{n_}"
            job["now_fn"] = now_
            for i_, (sid_, f_, who_) in enumerate(todo):
                cur.update(sid=sid_, who=who_ or "A gallery")
                if JOBS.get(sid_, {}).get("state") != "running":
                    JOBS.pop(sid_, None)
                    try:
                        with app.test_request_context():
                            start_build(sid_, f_.get("from"), f_.get("source_dir", ""), f_.get("proofs_ok"), sync=True)
                    except Exception as e_:
                        app.logger.exception("gallery rebuild with the new details %s", sid_)
                        JOBS[sid_] = dict(state="error", done=0, total=0, error=str(e_)[:200])
                st_ = JOBS.get(sid_) or {}
                if st_.get("state") == "done":
                    made += 1
                else:
                    failed.append(who_)
                job["done"] = i_ + 1
            msg = f"Rebuilt {made} galler{'y' if made == 1 else 'ies'} with the new studio details."
            if failed:
                msg += " Not rebuilt: " + ", ".join(failed[:8]) + (" and more" if len(failed) > 8 else "") + \
                       ". Their Gallery blocks say why."
            ctx.audit(msg, who="Lumen Aureum")
            return msg
        _jobs.start(app, "gallery-rebuild-details", "Rebuilding galleries with the new studio details", work, link=back)
        return redirect(back)

    @app.get("/galleries/<int:sid>/cover", endpoint="gallery_cover")
    def gallery_cover(sid):

        r_ = q("SELECT s.gallery_id, g.key, g.ekey FROM galleries g JOIN sessions s ON s.id=g.session_id WHERE g.session_id=?",
               (sid,), one=True)
        gid = (r_["gallery_id"] if r_ else "") or ""
        if not GID_OK.match(gid):
            abort(404)
        key = r_["ekey"] or r_["key"]
        try:
            name = cover_name(gid, key)
            pic = open_any(key, (OUT_ROOT / gid / name).read_bytes(), name)[0] if name else None
        except Exception:
            pic = None
        if not pic:
            abort(404)
        return app.response_class(pic, mimetype="image/jpeg", headers={"Cache-Control": "no-store, private"})

    def last_checked(sid):

        at = last_read(sid)
        return int((time.time() - at) // 60) if at else None

    def block(s):
        if arca_session(s):
            from flask import render_template_string
            return [("Sealed file delivery", render_template_string(
                '{% import "_ui.html" as ui %}{{ ui.fact("Delivery", "Sealed file delivery: no online gallery") }}'
                '<p class="ui-mute">{{ trade }}</p><div class="ui-btnrow">{{ ui.button_link(page, "Make a sealed file", '
                '"primary") }}</div>', trade=arca_rules.TRADE, page=url_for("sealed_file_page", sid=s["id"])))]
        g = gal(s["id"])
        if not is_adopted(g) and s["stage"] in ("shot", "delivered") and not has_gallery_step(s):

            offer = share_offer(s)
            if not offer:
                return []
            from flask import render_template
            return [("Gallery", render_template("_gallery_block.html", s=s, offer_only=True, share=offer))]
        if not is_adopted(g) and (s["stage"] not in ("shot", "delivered", "closed") or not has_gallery_step(s)):
            return []
        gid = s["gallery_id"] or ""
        src = (g["source_dir"] if g and g["source_dir"] else str(PHOTOS_ROOT / "export" / (gid or "")) + "/")
        sp = Path(src)
        try:
            src_n = len(list_jpegs(sp)) if sp.is_dir() else None
        except OSError:
            src_n = None
        job = JOBS.get(s["id"])
        w_ = window(s, g)
        days, expires, ext_date, opened = w_["days"], w_["expires"], w_["ext_date"], w_["opened"]
        restored, dl_online = w_["restored"], w_["dl_online"]
        exp_status = None
        if expires:
            left = (expires - date.today()).days
            exp_status = "red" if left < 0 else "amber" if left <= 1 else None
        preview = None
        if g and g["built_at"]:
            preview = url_for("gallery_preview", gid=gid) + "#k=" + (g["ekey"] or g["key"])

        preview_asks = (url_for("gallery_preview", gid=gid) + "#k=" + g["key"] + "&c=1"
                        if preview and g["ekey"] and g["ekey"] != g["key"] else None)
        pct = round(100 * job["done"] / job["total"]) if job and job.get("total") else 0
        n_fin_ = len(uploaded(s["id"], "final"))
        left_ = []
        if g and g["built_at"]:
            b_ = q("SELECT data FROM audit WHERE session_id=? AND (action LIKE ? OR action LIKE ?) ORDER BY id DESC LIMIT 1",
                   (s["id"],) + BUILT_LINES, one=True)
            left_ = built_skipped(b_["data"]) if b_ else []
        from flask import render_template
        use_fin_ = build_from_finals(s, n_fin_)
        hh_ = q("SELECT name FROM households WHERE id=?", (s["household_id"],), one=True)
        who_ = re.sub(r"(?i)^the\s+|\s+family$", "", (hh_["name"] if hh_ else "") or "").strip() or "The client"
        win_ = w_["win"]
        offer_ = app.config.get("prints_offer")
        no_pick = no_way_to_pick(s, g)
        html = render_template("_gallery_block.html", s=s, g=g, job=job, pct=pct, src=src, src_n=src_n, dirs=src_dirs() if FOLDERS else [],
                                      n_up=len(uploaded(s["id"])), folders=FOLDERS,
                                      built_skipped=left_, built_skipped_list=skipped_list(left_),
                                      skipped_words=SKIPPED_WORDS,
                                      still_open=still_open(g, left_on(g, gid)) if g and g["upload_state"] == "removed" else "",
                                      n_fin=n_fin_, use_fin=use_fin_, who=who_, sunset=sunset_days(win_),
                                      n_dl=len(delivery_set(s["id"])) if use_fin_ and n_fin_ else 0,
                                      n_new=new_photos(s, g, use_fin_), n_old=old_build(s, g), old_build_words=OLD_BUILD,
                                      checked=last_checked(s["id"]), unread=unread_words(s["id"]),
                                      prints=offer_(s) if callable(offer_) else None,
                                      preview=preview, preview_asks=preview_asks, expires=expires, exp_status=exp_status, ext_date=ext_date,
                                      days=days, nice=ctx.nice, money=ctx.money, has_host=has_host(),
                                      can_restore=bool(g and g["upload_state"] == "removed" and has_host() and GID_OK.match(gid)
                                                       and not being_deleted(s)
                                                       and (OUT_ROOT / gid / "manifest.bin").is_file()),
                                      can_once=bool(g and g["upload_state"] == "removed" and gate_built(gid) and not being_deleted(s)
                                                    and zip_pieces(gid, g["ekey"] or g["key"])),
                                      once_on=bool(restored and g["restore_once"]), usual=ctx.C.gallery_days(s["type"]),
                                      once_days=ONCE_DAYS,
                                      moved_off=bool(g and g["upload_state"] in ("up", "removed") and g["host_fp"]
                                                     and (g["upload_state"] == "up" or g["dark_at"]) and has_host()
                                                     and g["host_fp"] != host_fingerprint()),
                                      new_link=bool(g and g["upload_state"] == "up" and g["link_base"] and g["link_base"] != base_url()),
                                      owed=held_for(s), final_owed=final_waits(s["id"]),
                                      proof=proof_built(s["id"]),
                                      rh=ctx.refund_hold_state(s["id"]),
                                      updating=UPDATING.get(s["id"]),
                                      stale_cw=codeword_changed(s, g),

                                      brand_rebuild=rebuild_fields(s, g) if details_changed(s, g) else None,

                                      rebuild_from=rebuild_fields(s, g) if g and g["built_at"] else None,

                                      stale_mark=bool(g and g["built_at"] and g["proof"] != MARKED and s["stage"] != "closed"
                                                      and not is_download(gid) and not wants_download(s) and not adopted_old(g)
                                                      and (setting_("proof_mark") or "") in ("tiled", "corner")),
                                      redo=redo_flag(g), off=off_flag(g), tell=bool(g and "cw_tell" in g.keys() and g["cw_tell"]),
                                      back=url_for("client_stage", hid=s["household_id"]) + f"?s={s['id']}#gallery",
                                      link=gallery_link(s["id"]) if g and g["upload_state"] == "up" else None,
                                      stale=bool(g and gid and g["upload_state"] == "up" and not online_is_current(gid)),
                                      dl=is_download(gid) if g and (g["built_at"] or is_adopted(g)) else False,
                                      dl_next=wants_download(s) or is_adopted(g),
                                      adopted_old=adopted_old(g), adopted_from=adopt_source(s) if adopted_old(g) else None,
                                      dl_online=dl_online, opened=opened,
                                      share=share_offer(s),
                                      dl_chosen=download_chosen(s["id"]),
                                      dl_too=gallery_download_too(s),
                                      mailto=link_mail(s) if g and g["upload_state"] == "up" else "",
                                      served_bad=served_changed(s["id"]) if g and g["upload_state"] == "up" and not adopted_old(g) else None,
                                      refit_wait=refit_waiting(gid),
                                      picks_mail=picks_by_email(s, g) and not no_pick, no_pick=no_pick,
                                      letters_on=[e_ for e_ in ("letter_qr",) if e_ in app.view_functions],
                                      photos_home=photos_home_offer(s, g),
                                      proof_how=proof_how(s, g),
                                      close_min=(date.today() + timedelta(days=1)).isoformat(),
                                      close_max=(date.today() + timedelta(days=CLOSE_MAX_DAYS)).isoformat())
        return [("Gallery", html)]

    def refit_waiting(gid):

        import refit
        try:
            return bool(((refit.load_state(q).get("galleries") or {}).get(gid) or {}).get("quiet"))
        except Exception:
            return False

    def link_mail(s):

        from urllib.parse import quote as qu
        g_ = gal(s["id"])
        if not (g_ and g_["upload_state"] == "up" and not g_["removed_at"]):
            return ""
        link = gallery_link(s["id"])
        if not link:
            return ""
        who = next(iter(ctx.client_people(s["household_id"], s["type"], email=True)), None)
        first = ((who["name"] or "").split() or [""])[0] if who else ""
        both = [p_ for p_ in ctx.couple_of(s["household_id"], s["type"])
                if (p_["email"] or "").strip()]
        if both:
            who = dict(name="", email=",".join(p_["email"].strip() for p_ in both))
            first = " and ".join(((p_["name"] or "").split() or [""])[0] for p_ in both if (p_["name"] or "").strip())
        sign = setting_("photographer_name") or setting_("business_name") or setting_("studio_name")
        dl = online_download(s["gallery_id"])
        title = ((s["title"] if "title" in s.keys() else "") or "").strip()
        picked = not dl and bool(s["favorites"] or s["retouch_picks"] or s["veto"])
        subject = ("Your photos are ready to download" if dl else "Your gallery link" if picked
                   else "Your photos are ready to pick from") + (f": {title}" if title else "")
        days = gdays(s["id"]) * (2 if s["extension_used"] else 1)

        ends = window(s, g_)["expires"]
        if ends and ends >= date.today() and not (closing_set(g_) or g_["restored_at"] or adopted_until(g_, 0)):

            has_ = g_["limits_until"]
            if has_ is None:
                ends, days = None, min(days, g_["limits_days"] or days)
            elif has_:
                ends = min(ends, date.fromisoformat(has_))
        if ends and ends < date.today():
            stays = ""
        elif ends:
            stays = (f"The gallery is open until {ends.strftime('%A, %B %-d')}"
                     + (f", {ends.year}" if (ends - date.today()).days > 300 else "") + "."
                     + (" Please download your photos by then." if dl else ""))
        else:
            stays = (f"The gallery is open for {days} days after you first open it."
                     + (" Please download your photos in that time." if dl else ""))
        lines = [f"Hi {first}," if first else "Hello,",
                 ("Your photos are ready to download:" if dl else
                  "Thank you for your picks. Here is your gallery link again:" if picked else
                  "Your photos are ready. Open your gallery to pick your favorites:") + "\n" + link,
                 (stays + (" When it asks, enter the passphrase I gave you." if "&c=1" in link else "")).strip(),
                 f"Thank you,\n{sign}" if sign else "Thank you"]
        body = "\n\n".join(l_ for l_ in lines if l_)
        from formats import drop_codewords
        words = [w_ for r_ in q("SELECT gallery_codeword, arca_word_ref FROM sessions WHERE household_id=?",
                                (s["household_id"],)) for w_ in (r_["gallery_codeword"], r_["arca_word_ref"])]
        subject, body = drop_codewords(subject, words), drop_codewords(body, words)
        return f"mailto:{qu(who['email'] if who else '', safe='@,')}?subject={qu(subject)}&body={qu(body)}"

    app.config["gallery_link_mail"] = link_mail

    def new_link_row(s):

        g = gal(s["id"])
        if not (g and g["upload_state"] == "up" and not g["removed_at"] and g["link_base"] and g["link_base"] != base_url()):
            return []
        post = url_for("gallery_link_sent", sid=s["id"])
        draft = link_mail(s)
        row = dict(what="The gallery address changed: send the client the new link", primary=True,
                   alt=dict(verb="I sent it another way", post=post, fields={}))
        if draft:
            row.update(verb="Email the new link", mail=draft, post=post, fields={})
        else:
            row.update(verb="I sent the new link", post=post, fields={}, alt=None)
        return [row]

    ctx.hooks.session_actions.append(new_link_row)

    def client_name(s):
        hh_ = q("SELECT name FROM households WHERE id=?", (s["household_id"],), one=True)
        return (hh_["name"] if hh_ else "") or "the client"

    def redo_busy(sid):
        return (JOBS.get(sid) or {}).get("state") == "running" or sid in UPDATING

    @app.get("/session/<int:sid>/gallery/new-passphrase", endpoint="gallery_new_word")
    def gallery_new_word(sid):

        from flask import render_template, session as _fs
        s = session(sid)
        g = gal(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if not redo_flag(g):
            _fs["notice"] = "This gallery has a passphrase the app made already."
            return redirect(back)
        if being_deleted(s):
            return refuse_deleting(s, back)
        old_ = norm_codeword((s["gallery_codeword"] if "gallery_codeword" in s.keys() else "") or "")
        return render_template("gallery_new_word.html", s=s, word=suggest_codeword(), who=client_name(s), back=back,
                               had_word=bool(old_) and (g["ekey"] or "") not in ("", g["key"]), busy=redo_busy(sid),
                               online=bool(g["upload_state"] == "up" and not g["removed_at"]))

    @app.post("/session/<int:sid>/gallery/new-passphrase", endpoint="gallery_new_word_go")
    def gallery_new_word_go(sid):

        from flask import session as _fs, g as _g
        s = session(sid)
        g = gal(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if being_deleted(s):
            return refuse_deleting(s, back)
        word = norm_codeword(request.form.get("word") or "")
        if not redo_flag(g):
            _g.refused = True
            _fs["notice"] = "This gallery has a passphrase the app made already."
            return redirect(back)
        if not codeword_made(word):
            _g.refused = True
            _fs["notice"] = "Nothing was changed: use the passphrase the app made for you on that page."
            return redirect(url_for("gallery_new_word", sid=sid))
        if redo_busy(sid):
            _g.refused = True
            _fs["notice"] = "Nothing was changed: the gallery is being built or updated right now. Try again once that is done."
            return redirect(back)
        fields = None if adopted_old(g) else rebuild_fields(s, g)
        if not adopted_old(g) and not fields:
            _g.refused = True
            _fs["notice"] = "Nothing was changed. " + nothing_to_build_notice(
                sid, "Nothing is left here to build this gallery from. Add its photos to the selection, then give it a new passphrase.")
            return redirect(back)
        old_word = (s["gallery_codeword"] if "gallery_codeword" in s.keys() else "") or ""
        x("UPDATE sessions SET gallery_codeword=? WHERE id=?", (word, sid))
        if adopted_old(g):
            ctx.audit("Gave the gallery a new passphrase (made by the app). It is built again and updated online at the "
                      "same link; the message to the client follows once it is up.", sid=sid)
            return gallery_bring_up_to_date(sid)
        live = bool(g["upload_state"] == "up" and not g["removed_at"])
        before = JOBS.get(sid)
        resp = start_build(sid, fields.get("from"), fields.get("source_dir", ""), fields.get("proofs_ok"),
                           then_upload=live and has_host(), undo_word=(old_word, word))
        job_ = JOBS.get(sid)
        if job_ is not None and job_ is not before and job_.get("state") == "error":

            x("UPDATE sessions SET gallery_codeword=? WHERE id=? AND gallery_codeword=?", (old_word, sid, word))
        else:
            ctx.audit("Gave the gallery a new passphrase (made by the app). It is built again and updated online at the "
                      "same link; the message to the client follows once it is up.", sid=sid)
        return resp

    @app.post("/session/<int:sid>/gallery/remove-passphrase", endpoint="gallery_remove_word")
    def gallery_remove_word(sid):
        from flask import session as _fs, g as _g
        s = session(sid)
        g = gal(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if being_deleted(s):
            return refuse_deleting(s, back)
        note = " ".join((request.form.get("note") or "").split())[:300]
        if not note:
            _g.refused = True
            _fs["notice"] = ("Say why you're removing the passphrase. Nothing was removed. Your reason is kept in "
                             "History.")
            return redirect(back)
        if redo_busy(sid):
            _g.refused = True
            _fs["notice"] = "The gallery is being built or updated right now, so nothing was removed. Try again once that is done."
            return redirect(back)
        fields = rebuild_fields(s, g) if g and g["built_at"] else None
        if g and g["built_at"] and not fields:
            _g.refused = True
            _fs["notice"] = "Nothing was removed. " + nothing_to_build_notice(sid, "Nothing is left here to build this gallery from again.")
            return redirect(back)
        if g is None:
            ensure(s)
        x("UPDATE sessions SET gallery_codeword='' WHERE id=?", (sid,))
        x("UPDATE galleries SET cw_off=1, cw_redo=0, cw_tell=0 WHERE session_id=?", (sid,))
        ctx.audit(f"Removed the gallery passphrase: {note}", sid=sid)
        if not fields:
            _fs["notice"] = "The passphrase is removed. The gallery will open from its link alone."
            return redirect(back)
        g = gal(sid)
        live = bool(g["upload_state"] == "up" and not g["removed_at"])
        return start_build(sid, fields.get("from"), fields.get("source_dir", ""), fields.get("proofs_ok"),
                           then_upload=live and has_host())

    @app.post("/session/<int:sid>/gallery/add-passphrase", endpoint="gallery_add_word")
    def gallery_add_word(sid):

        from flask import session as _fs
        s = session(sid)
        g = gal(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery"
        if being_deleted(s):
            return refuse_deleting(s, back)
        if not off_flag(g):
            return redirect(back)
        if g["cw_fixed"]:
            x("UPDATE galleries SET cw_off=0, cw_redo=1 WHERE session_id=?", (sid,))
            ctx.audit("Adding a passphrase to the gallery again", sid=sid)
            return redirect(url_for("gallery_new_word", sid=sid))
        x("UPDATE sessions SET gallery_codeword=? WHERE id=?", (suggest_codeword(), sid))
        x("UPDATE galleries SET cw_off=0, cw_tell=1 WHERE session_id=?", (sid,))
        ctx.audit("Added a passphrase to the gallery again (made by the app)", sid=sid)
        _fs["notice"] = "Added a passphrase. Build the gallery again so it asks for it, and tell the client."
        return redirect(back)

    def word_mail(s, word):

        from urllib.parse import quote as qu
        who = next(iter(ctx.client_people(s["household_id"], s["type"], email=True)), None)
        first = ((who["name"] or "").split() or [""])[0] if who else ""
        both = [p_ for p_ in ctx.couple_of(s["household_id"], s["type"]) if (p_["email"] or "").strip()]
        if both:
            who = dict(name="", email=",".join(p_["email"].strip() for p_ in both))
            first = " and ".join(((p_["name"] or "").split() or [""])[0] for p_ in both if (p_["name"] or "").strip())
        if not who or not (who["email"] or "").strip():
            return ""
        sign = setting_("photographer_name") or setting_("business_name") or setting_("studio_name")
        title = ((s["title"] if "title" in s.keys() else "") or "").strip()
        body = "\n\n".join([f"Hi {first}," if first else "Hello,",
                             "Your gallery now asks for a passphrase. Open it from the same link as before, and when it "
                             "asks, enter:\n" + word,
                             f"Thank you,\n{sign}" if sign else "Thank you"])
        subject = "Your gallery's passphrase" + (f": {title}" if title else "")
        return f"mailto:{qu(who['email'], safe='@,')}?subject={qu(subject)}&body={qu(body)}"

    TELL_HOW = {"email": "by email", "text": "by text message", "print": "on a printed passphrase card",
                "phone": "by phone or in person", "other": "another way"}

    def link_emailed(sid):

        return bool(q("""SELECT 1 FROM audit WHERE session_id=? AND (action LIKE '%gallery link by email%'
                         OR action LIKE 'The new gallery link was sent%')""", (sid,), one=True))

    def word_text(s, word):

        ppl = ctx.client_people(s["household_id"], s["type"])
        phone_ = next((re.sub(r"[^0-9+]", "", p_["phone"] or "") for p_ in ppl if len(re.sub(r"[^0-9+]", "", p_["phone"] or "")) >= 7), "")
        sign = setting_("photographer_name") or setting_("business_name") or setting_("studio_name")
        body = (f"Your gallery now asks for a passphrase. Open it from the same link as before and enter: {word}"
                + (f" ({sign})" if sign else ""))
        return phone_, body

    def tell_row(s):

        g = gal(s["id"])
        if not (g and "cw_tell" in g.keys() and g["cw_tell"]):
            return []
        return [dict(what="The gallery has a new passphrase: tell the client", primary=True, verb="Tell the client",
                     href=url_for("gallery_tell_word", sid=s["id"]))]

    ctx.hooks.session_actions.append(tell_row)

    @app.get("/session/<int:sid>/gallery/tell-passphrase", endpoint="gallery_tell_word")
    def gallery_tell_word(sid):

        from flask import render_template
        s = session(sid)
        word = (s["gallery_codeword"] or "").strip()
        phone_, sms_body = word_text(s, word)
        from urllib.parse import quote as qu
        return render_template("gallery_tell_word.html", s=s, word=word, who=client_name(s),
                               back=url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery",
                               mail=word_mail(s, word), emailed=link_emailed(sid), sms_body=sms_body,
                               sms=f"sms:{phone_}?&body={qu(sms_body)}" if phone_ else "",
                               pending=bool((gal(sid) or {"cw_tell": 0})["cw_tell"]))

    @app.get("/session/<int:sid>/gallery/passphrase-card", endpoint="gallery_word_card")
    def gallery_word_card(sid):

        from flask import render_template
        s = session(sid)
        return ctx.html_pdf(render_template("gallery_word_card.html", s=s, word=(s["gallery_codeword"] or "").strip(),
                                            studio=setting_("business_name") or setting_("studio_name"),
                                            sign=setting_("photographer_name") or setting_("business_name")),
                            "gallery-passphrase.pdf")

    @app.post("/session/<int:sid>/gallery/passphrase-sent", endpoint="gallery_word_sent")
    def gallery_word_sent(sid):

        s = session(sid)
        how = request.form.get("how") or "other"
        if how not in TELL_HOW:
            how = "other"
        x("UPDATE galleries SET cw_tell=0 WHERE session_id=?", (sid,))
        ctx.audit(f"Told the client the gallery's passphrase {TELL_HOW[how]}", sid=sid)
        word = (s["gallery_codeword"] or "").strip()
        if how == "email" and request.form.get("mail"):
            draft = word_mail(s, word)
            if draft:
                return redirect(draft)
        if how == "print" and request.form.get("card"):
            return gallery_word_card(sid)
        if how == "text" and request.form.get("sms"):
            from urllib.parse import quote as qu
            phone_, body = word_text(s, word)
            if phone_:
                return redirect(f"sms:{phone_}?&body={qu(body)}")
        return redirect(ctx.safe_back(request.form.get("back"))
                        or url_for("client_stage", hid=s["household_id"]) + f"?s={sid}#gallery")

    def redo_today():

        out = []
        try:
            rows = q("""SELECT s.*, h.name AS household FROM galleries g JOIN sessions s ON s.id=g.session_id
                        JOIN households h ON h.id=s.household_id WHERE g.cw_redo=1 ORDER BY h.name""")
        except Exception:
            return out
        for s_ in rows:
            if redo_busy(s_["id"]) or being_deleted(s_):
                continue
            link = url_for("gallery_new_word", sid=s_["id"])
            out.append(dict(text=f"Give {s_['household']}'s gallery a new passphrase", link=link,
                            who=dict(name=s_["household"], link=url_for("client_stage", hid=s_["household_id"], s=s_["id"]),
                                     hid=s_["household_id"]),
                            verb="Give it a new passphrase", when=date.today().isoformat(),
                            help="It went online without a passphrase the app made. It keeps working as it is, but "
                                 "can't be updated, extended or moved until it has one."))
        return out

    ctx.hooks.today.append(redo_today)

    def meta_today():

        out = []
        try:
            rows = q("""SELECT s.*, h.name AS household FROM galleries g JOIN sessions s ON s.id=g.session_id
                        JOIN households h ON h.id=s.household_id WHERE g.meta_carries=1 AND g.upload_state='up'
                        AND g.removed_at IS NULL AND s.delivery IS NULL ORDER BY h.name""")
        except Exception:
            return out
        for s_ in rows:
            if being_deleted(s_):
                continue
            here = url_for("client_stage", hid=s_["household_id"]) + f"?s={s_['id']}#gallery"
            out.append(dict(text=f"Rebuild {s_['household']}'s gallery", link=here,
                            who=dict(name=s_["household"], link=url_for("client_stage", hid=s_["household_id"], s=s_["id"]),
                                     hid=s_["household_id"]),
                            verb="Rebuild", when=date.today().isoformat(), help=META_NOTE))
        return out

    ctx.hooks.today.append(meta_today)

    def check_metadata_now():

        def run_():
            con_ = ctx.connect()
            try:
                r_ = con_.execute("SELECT value FROM settings WHERE key='deliver_originals'").fetchone()
                check_built_metadata(con_, bool(r_ and r_[0] == "1"))
            except Exception:
                app.logger.exception("checking galleries' photo details")
            finally:
                con_.close()
        if os.environ.get("CRM_TESTING"):
            run_()
        else:
            threading.Thread(target=run_, name="gallery-metadata-check", daemon=True).start()

    ctx.on_unlock(check_metadata_now)

    def step_action(label, s):
        here = url_for("client_stage", hid=s["household_id"]) + f"?s={s['id']}#gallery"
        if label == STEP_LABEL and has_gallery_step(s):
            return dict(verb="Build gallery", href=here)
        if label == "Files delivered" and link_delivery(s) and s["stage"] != "closed":

            g = gal(s["id"])
            gid = s["gallery_id"] or ""
            alt = None if ctx.release_blocked(s["id"]) else dict(
                verb="Mark delivered", post=url_for("quick", sid=s["id"]), fields=dict(act="mark", field="sd_shipped"))
            if not wants_download(s):
                return None
            if not (g and g["built_at"] and is_download(gid)):
                return dict(what="Build the download gallery", verb="Build download gallery", href=here, alt=alt)
            if old_build(s, g):
                return dict(what="Build the download gallery again", verb="Build again", href=here, alt=alt)
            if not (g["upload_state"] == "up" and not g["removed_at"] and online_download(gid)):
                return dict(what="Upload the download gallery", verb="Upload", href=here, alt=alt)
            return dict(what="Files delivered when the client opens the download gallery", verb="Check now",
                        post=url_for("client_check_now", hid=s["household_id"]), fields={}, theirs=True, alt=alt,
                        client_check=True)
        return None

    def step_covers(s):

        flow = ctx.C.WORKFLOW.get(s["type"], {})
        keys = {st[1] for steps in flow.values() for st in steps if st[0] == "auto"}
        return "gallery_built" in keys or (link_delivery(s) and "sd_shipped" in keys)

    def gallery_next(s):

        if s["stage"] not in ("shot", "delivered") or not has_gallery_step(s) or being_deleted(s):
            return None
        g = gal(s["id"])
        if adopted_old(g) or (JOBS.get(s["id"]) or {}).get("state") == "running" or s["id"] in UPDATING:
            return None
        here = url_for("client_stage", hid=s["household_id"]) + f"?s={s['id']}#gallery"
        gid = s["gallery_id"] or ""
        dl_next = wants_download(s) or is_adopted(g)
        if not (g and g["built_at"]) or (is_download(gid) != dl_next):
            n_fin = len(uploaded(s["id"], "final"))
            fin = build_from_finals(s, n_fin)
            n = len(uploaded(s["id"])) if (n_fin or not fin) else 0
            if not n:
                return None
            what = f"{n} photo{'' if n == 1 else 's'} in the selection, no gallery yet"
            verb = "Build download gallery" if dl_next else "Build gallery"

            return dict(what=what, verb=verb, post=url_for("build_gallery", sid=s["id"]),
                        fields={"from": "finals" if fin else "uploads"}, reloads=True,
                        detail="Each photo the client downloads is saved again in standard color, with your studio name and "
                               "copyright notice inside the file." if dl_next and not is_adopted(g) and not deliver_originals() else "")
        us = g["upload_state"] or ""
        if g["removed_at"] or us in ("up", "uploading") or not has_host() or held_for(s):
            return None
        if old_build(s, g):
            return dict(what="Photos changed since the gallery was built", verb="Build it again", post=url_for("build_gallery", sid=s["id"]),
                        fields=rebuild_fields(s, g) or {"from": "uploads"}, reloads=True)
        return dict(what=("Download gallery" if is_download(gid) else "Gallery") + " built, not online yet",
                    verb="Put the gallery online", href=here)

    app.config["gallery_next"] = gallery_next

    def holds_open(s):

        if step_covers(s) or s["stage"] != "delivered" or not has_gallery_step(s):
            return False
        g = gal(s["id"])
        if is_adopted(g):
            return False
        if (JOBS.get(s["id"]) or {}).get("state") == "running" or s["id"] in UPDATING:
            return True
        return not (g and g["built_at"]) or gallery_next(s) is not None

    app.config["gallery_holds_open"] = holds_open
    app.config["gallery_for"] = lambda s: is_adopted(gal(s["id"])) or has_gallery_step(s)

    def gallery_waits(s):

        g = gal(s["id"])
        if step_covers(s) and not (g and g["built_at"] and not is_download(s["gallery_id"] or "") and not wants_download(s)
                                   and picking_type(s) and not is_adopted(g)):
            return []
        n_ = gallery_next(s)
        return [dict(n_, primary=True, sym="photo_library", puts_online=bool(g and g["built_at"]))] if n_ else []

    ctx.hooks.session_actions.append(gallery_waits)
    ctx.hooks.stage_blocks.append(block)
    ctx.hooks.step_actions.append(step_action)

    def _kept_picks(gid, key_):
        files_ = device_copies(gid, key_, "picks", found={})
        legacy_ = kept_copy(gid, PICKS_FILE)
        return dict(files_, **({PICKS_FILE: legacy_} if legacy_ else {}))

    def devices_block(s):
        gid = s["gallery_id"] or ""
        g = gal(s["id"])
        if not (g and GID_OK.match(gid) and g["upload_state"] in ("up", "removed")) or online_download(gid):
            return []
        key_ = g["ekey"] or g["key"]
        try:
            rows_ = [r_ for r_ in device_summary(_kept_picks(gid, key_), key_, gid) if r_["device"]]
        except Exception:
            app.logger.exception("gallery %s: picks by device", gid)
            return []
        try:
            dis_ = disagreements(_kept_picks(gid, key_), key_, gid)
        except Exception:
            dis_ = []
        if len(rows_) < 2 and not dis_ and not any(r_["ignored"] for r_ in rows_):
            return []
        from flask import render_template_string
        for r_ in rows_:
            r_["day"] = time.strftime("%Y-%m-%d", time.localtime(r_["at"])) if r_["at"] else ""
        return [("Picks by device", render_template_string(DEVICES_BLOCK, s=s, rows=rows_, dis=dis_,
                                                           post=url_for("gallery_devices", sid=s["id"])))]

    ctx.hooks.stage_blocks.append(devices_block)

    @app.post("/session/<int:sid>/gallery/devices", endpoint="gallery_devices")
    def gallery_devices(sid):

        from flask import g as _g, session as _fs
        s = session(sid)
        back = url_for("client_stage", hid=s["household_id"]) + f"?s={sid}"
        dev = (request.form.get("device") or "").strip()
        g = gal(sid)
        gid = s["gallery_id"] or ""
        if not (g and GID_OK.match(gid) and re.fullmatch(r"[0-9a-f]{16}", dev)):
            _g.refused = True
            return redirect(back)
        key_ = g["ekey"] or g["key"]
        skip = ignored_devices(gid)
        ignore = request.form.get("act") != "count"
        (skip.add if ignore else skip.discard)(dev)
        set_ignored_devices(gid, skip)
        pk, n_ = merged_picks(_kept_picks(gid, key_), key_, gid)
        pk = pk or dict(retouch=[], suggest=[], veto=[])
        x("UPDATE sessions SET retouch_picks=?, favorites=?, veto=? WHERE id=?",
          ("\n".join(pk["retouch"]), ", ".join(pk["suggest"]), ", ".join(pk["veto"]), sid))
        no_ = next((r_["vetoed"] for r_ in device_summary(_kept_picks(gid, key_), key_, gid)
                    if r_["device"] == dev), [])
        ctx.audit((f"Picks from device {dev[:8]} ignored" if ignore else f"Picks from device {dev[:8]} count again")
                  + f": {len(pk['retouch'])} to retouch, {len(pk['suggest'])} suggested for the portfolio, "
                  f"{len(pk['veto'])} not to show"
                  + (f". That device said not to show: {', '.join(no_[:20])}" if ignore and no_ else ""), sid=sid)
        _fs["notice"] = ("That device's picks no longer count; its files leave the web host at the next check."
                         if ignore else "That device's picks count again.")
        return redirect(back)

    def still_picking(s):

        g = gal(s["id"])
        if not (g and g["draft_n"] is not None and g["upload_state"] == "up" and not g["removed_at"]) \
                or online_download(s["gallery_id"]):
            return []
        n = g["draft_n"]
        return [dict(what=f"Client is still picking ({n} photo{'' if n == 1 else 's'} marked)", theirs=True,
                     since=(g["draft_at"] or "")[:10] or None, verb="Check now", post=url_for("client_check_now", hid=s["household_id"]),
                     fields={}, client_check=True)]

    ctx.hooks.session_actions.append(still_picking)

    CARD_ZIPS = OUT_ROOT / ".cards"

    def card_row(sid, make=False):
        r_ = q("SELECT * FROM gallery_cards WHERE session_id=?", (sid,), one=True)
        if r_ is None and make:
            x("INSERT INTO gallery_cards (session_id, code, card_id) VALUES (?,?,?)", (sid, new_card_code(), new_gid()))
            r_ = q("SELECT * FROM gallery_cards WHERE session_id=?", (sid,), one=True)
        return r_

    def card_zip(r_):
        return CARD_ZIPS / f"{r_['card_id']}.zip" if r_ and GID_OK.match(r_["card_id"] or "") else None

    def card_info(s):

        if not card_delivery(s):
            return None
        r_ = card_row(s["id"])
        z_ = card_zip(r_)
        ready = bool(z_ and z_.is_file())
        to_ = (r_["written_to"] or "") if r_ else ""
        return dict(post=url_for("gallery_card", sid=s["id"]), letter=url_for("letter_card", sid=s["id"]),
                    written=(r_["written_at"] or "")[:10] if r_ else "", to="zip" if to_ == ZIP_SAVED else to_,
                    saved=to_ == ZIP_SAVED and not ready,
                    zip=url_for("gallery_card_zip", sid=s["id"]) if ready else "",
                    size=z_.stat().st_size if ready else 0, running=_jobs_running(f"card:{s['id']}"))

    def _jobs_running(key):
        import jobs as _jobs
        return _jobs.running(key)

    app.config["gallery_card"] = card_info
    app.config["gallery_card_code"] = lambda sid: (card_row(sid) or {"code": ""})["code"]

    def card_source(s, proofs_ok=False, source_dir=""):

        finals = uploaded(s["id"], "final")
        if picking_type(s) and picks_in(s) and not finals and not proofs_ok:
            return None, NO_VERSIONS_YET
        src = delivery_set(s["id"]) if finals else uploaded(s["id"])
        if not src and FOLDERS:
            g_ = gal(s["id"])
            p_ = in_photos(source_dir or (g_["source_dir"] if g_ and g_["source_dir"] else ""))
            if p_ is not None and p_ != PHOTOS_ROOT.resolve() and p_.is_dir() and list_jpegs(p_):
                src = p_
        if not src:
            return None, "No edited photos uploaded yet: drop them in Photos first."
        return src, ""

    def card_folder(text):

        t = (text or "").strip()
        if not t:
            return None, "Type the card's folder, or press Save as a zip."
        p_ = Path(t).expanduser()
        if not p_.is_absolute():
            return None, "Type the card's whole folder path, starting at the top (for example /media/card or E:\\)."
        try:
            p_ = p_.resolve()
        except (OSError, RuntimeError):
            return None, "That folder can't be reached from this computer."
        if not p_.is_dir():
            return None, ("That folder isn't on the computer running the app. Is the card in? "
                          "Or press Save as a zip and copy it onto the card.")
        data_ = _DATA.resolve()
        if p_ == data_ or data_ in p_.parents or p_ in data_.parents:
            return None, "That folder holds the app's own data. Choose the card's folder."
        if not os.access(p_, os.W_OK):
            return None, "The app can't write to that folder. Check the card isn't locked."
        return p_, ""

    @app.post("/session/<int:sid>/gallery/card", endpoint="gallery_card")
    def gallery_card(sid):

        from flask import g as _g, session as _fs
        s = session(sid)
        back = ctx.safe_back(request.form.get("back")) or (url_for("client_stage", hid=s["household_id"]) + f"?s={sid}")

        def refuse(why):
            _g.refused = True
            _fs["notice"] = why
            return redirect(back)
        if not card_delivery(s):
            return refuse("This session's photos don't go on a sealed card. Change how they are delivered first.")
        if being_deleted(s):
            return refuse("This session is being deleted.")
        owed = ctx.release_blocked(sid)
        if owed > 0.005:
            return refuse(f"{ctx.money(owed)} is still owed. Your terms release the photos on payment.")
        to = request.form.get("to")
        if to not in ("folder", "zip"):
            abort(400)
        dest = None
        if to == "folder":
            dest, why = card_folder(request.form.get("folder"))
            if dest is None:
                return refuse(why)
            mine = card_row(sid)
            if card_taken(dest, mine["code"] if mine else ""):
                return refuse(f"This card already holds another session's sealed photos. Use another card, or move "
                              f"the \"{CARD_DIR}\" folder off it first.")
        src, why = card_source(s, bool(request.form.get("proofs_ok")), (request.form.get("source_dir") or "").strip())
        if src is None:
            return refuse(why)
        r_ = card_row(sid, make=True)
        code, cid = r_["code"], r_["card_id"]
        off = q("SELECT value FROM settings WHERE key='credit_off'", one=True)
        credit = "" if off and off["value"] == "1" else ctx.C.CREDIT
        originals = deliver_originals()
        keep_gps = originals and originals_keep_gps()
        brand = gallery_brand(s)
        dress(brand)
        record = app.config.get("record_delivery")

        def work(job):
            import locks
            import jobs as _jobs
            def progress(done, total):
                job["done"], job["total"] = done, total
            lk = locks.session(sid)
            lk.acquire()
            built = None
            try:
                built, n, skipped = build(cid, src, card_key(code), progress, picks={}, credit=credit, brand=brand,
                                          card=True, originals=originals, keep_gps=keep_gps)
                if to == "folder":
                    write_card(built, dest)
                    where = str(dest)
                else:
                    CARD_ZIPS.mkdir(parents=True, exist_ok=True)
                    tmp_ = CARD_ZIPS / f".{cid}.zip"
                    zip_card(built, tmp_)
                    tmp_.replace(CARD_ZIPS / f"{cid}.zip")
                    where = "zip"
            finally:
                if built is not None:
                    shutil.rmtree(built, ignore_errors=True)
                lk.release()
                release_memory()
            x("UPDATE gallery_cards SET written_at=?, n_files=?, written_to=? WHERE session_id=?",
              (date.today().isoformat(), n, where, sid))
            note = f"; left out ({SKIPPED_WORDS}): {skipped_list(skipped)}" if skipped else ""
            if to == "folder":
                if callable(record):
                    record(sid, "sd_shipped", CARD_HOW)
                ctx.audit(f"Sealed card written: {n} photos" + note, sid=sid, who="Lumen Aureum")
                ctx.advance(sid)
                return (f"Card written: {n} photos. Print the card letter: its code opens them." +
                        (f" Left out, {SKIPPED_WORDS}: {skipped_list(skipped)}." if skipped else ""))
            ctx.audit(f"Sealed card zip made: {n} photos" + note, sid=sid, who="Lumen Aureum")
            return (f"Card zip ready: {n} photos. Press Save the card zip on the delivery row." +
                    (f" Left out, {SKIPPED_WORDS}: {skipped_list(skipped)}." if skipped else ""))

        import jobs as _jobs
        _jobs.start(app, f"card:{sid}", "Writing the sealed card" if to == "folder" else "Making the card zip", work)
        return redirect(back)

    @app.get("/session/<int:sid>/gallery/card.zip", endpoint="gallery_card_zip")
    def gallery_card_zip(sid):

        from flask import Response
        s = session(sid)
        r_ = card_row(sid)
        z_ = card_zip(r_)
        if not (card_delivery(s) and z_ and z_.is_file()):
            abort(404)
        hold = CARD_ZIPS / f".{r_['card_id']}.sending.zip"
        z_.replace(hold)
        size = hold.stat().st_size

        def stream():
            try:
                with open(hold, "rb") as f_:
                    while chunk := f_.read(1 << 20):
                        yield chunk
            finally:
                hold.unlink(missing_ok=True)
        resp = Response(stream(), mimetype="application/zip", headers={
            "Content-Disposition": 'attachment; filename="Sealed photos card.zip"', "Content-Length": str(size)})
        x("UPDATE gallery_cards SET written_to=? WHERE session_id=?", (ZIP_SAVED, sid))
        ctx.audit("Saved the sealed card zip, to copy onto the card", sid=sid)
        return resp

    app.config.setdefault("writing_gets", set()).add("gallery_card_zip")
    app.config.setdefault("ep_words", {})["gallery_card"] = lambda f: (
        "Started writing the sealed card" if f.get("to") == "folder" else "Started making the sealed card zip")


