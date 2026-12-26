import base64
import io
import secrets
from pathlib import Path

from latens_arca import absoluta, asset

ASSETS = Path(__file__).resolve().parent / "plugins" / "gallery_assets"
ARCA_DELIVERY_EDGE = 3000

ARCA_PART_BYTES = 300 * 1024 * 1024
READER_HERE = "// @READER@\n"
FONTS = ("elegant", "script")

def _G():
    from plugins import gallery
    return gallery

def viewer_css():

    v = (ASSETS / "viewer.html").read_text()
    i, j = v.index("<style>\n") + len("<style>\n"), v.index("</style>")
    return v[i:j]

def _with_reader(name):

    s = (ASSETS / name).read_text()
    block = (asset("passphrase.js") + asset("absoluta-reader.js")).decode("utf-8")
    if s.count(READER_HERE) != 1:
        raise RuntimeError("expected exactly one place for the reader in " + name)
    return s.replace(READER_HERE, block)

def viewer_script():

    return _with_reader("arca.js")

def page_prefix(font=None):

    if font not in (None, "", *FONTS):
        raise ValueError("unknown font")
    face, cls = "", ""
    if font:
        G = _G()
        b64 = base64.b64encode((ASSETS / "fonts" / G.THEME_FONTS[font]).read_bytes()).decode()
        fam = "Gallery Script" if font == "script" else "Gallery Serif"
        face = '@font-face { font-family: "%s"; src: url(data:font/woff2;base64,%s) format("woff2"); }\n' % (fam, b64)
        cls = ' class="f-%s"' % font
    css, js = viewer_css(), viewer_script()
    page = (ASSETS / "arca.html").read_text()
    page = (page.replace("@HTMLCLASS@", cls, 1).replace("@FONTFACE@", face, 1).replace("@VIEWERCSS@", css, 1)
            .replace("@VIEWERJS@", js, 1))
    absoluta.check_script(js)
    return absoluta.check_page(page, absoluta.PHOTOS_TITLE)

def words_setting(value):

    v = str(value or "").strip()
    return int(v) if v in {str(n) for n in absoluta.WORD_CHOICES} else absoluta.WORDS

def _jpeg_size(b):
    from PIL import Image
    if b[:3] != b"\xff\xd8\xff":
        raise ValueError("not a JPEG")
    with Image.open(io.BytesIO(b)) as im:
        if im.format not in ("JPEG", "MPO"):
            raise ValueError("not a JPEG")
        return im.size

EXIF_DROP = (0x8825,
             0xC62F,
             0x02BC,
             0x83BB)
EXIF_DROP_SUB = (0x927C,
                 0xA430,
                 0xA431,
                 0xA435)
EXIF_IFD, GPS_IFD = 0x8769, 0x8825
EXIF_KEEP = frozenset((
    0x010F, 0x0110,
    0x0112,
    0x011A, 0x011B, 0x0128,
    0x0132,
    0x0213,
    0x013B, 0x8298,
    EXIF_IFD))
EXIF_KEEP_SUB = frozenset((
    0x829A, 0x829D, 0x8822, 0x8827, 0x8830, 0x8832,
    0x9000, 0x9003, 0x9004, 0x9010, 0x9011, 0x9012,
    0x9101, 0x9201, 0x9202, 0x9203, 0x9204, 0x9205,
    0x9206, 0x9207, 0x9208, 0x9209, 0x920A,
    0x9290, 0x9291, 0x9292,
    0xA000, 0xA001, 0xA002, 0xA003,
    0xA20E, 0xA20F, 0xA210, 0xA217, 0xA300, 0xA301,
    0xA401, 0xA402, 0xA403, 0xA404, 0xA405, 0xA406,
    0xA407, 0xA408, 0xA409, 0xA40A, 0xA40C,
    0xA432, 0xA433, 0xA434))

_KEEP_APP = {0xE0: (b"JFIF\0",), 0xE2: (b"ICC_PROFILE\0",), 0xEE: (b"Adobe",)}

_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_TABLES = frozenset((0xC4, 0xCC, 0xDB, 0xDD))
_BETWEEN_SCANS = _TABLES | {0xDC}

def _is_metadata(m):
    return 0xE0 <= m <= 0xEF or m == 0xFE

def _jpeg_split(raw, metadata_out=None):

    if raw[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG")
    segs, pos, n = [], 2, len(raw)
    while True:
        while pos < n and raw[pos] == 0xFF and pos + 1 < n and raw[pos + 1] == 0xFF:
            pos += 1
        if pos + 4 > n or raw[pos] != 0xFF:
            raise ValueError("damaged JPEG")
        m = raw[pos + 1]
        if m == 0xDA:
            break
        if not (_is_metadata(m) or m in _SOF or m in _TABLES):
            raise ValueError("damaged or unusual JPEG")
        ln = int.from_bytes(raw[pos + 2:pos + 4], "big")
        if ln < 2 or pos + 2 + ln > n:
            raise ValueError("damaged JPEG")
        segs.append((m, raw[pos + 4:pos + 2 + ln]))
        pos += 2 + ln
    start, p, kept = pos, pos, []
    while True:
        if p + 2 > n or raw[p] != 0xFF:
            raise ValueError("damaged JPEG")
        m = raw[p + 1]
        if m == 0xD9:
            kept.append(raw[start:p + 2])
            return segs, b"".join(kept)
        if m == 0xFF:
            p += 1
            continue
        if m != 0xDA and not _is_metadata(m) and m not in _BETWEEN_SCANS:
            raise ValueError("damaged or unusual JPEG")
        if p + 4 > n:
            raise ValueError("damaged JPEG")
        ln = int.from_bytes(raw[p + 2:p + 4], "big")
        if ln < 2 or p + 2 + ln > n:
            raise ValueError("damaged JPEG")
        if _is_metadata(m):
            if metadata_out is not None:
                metadata_out.append((m, raw[p + 4:p + 2 + ln]))
            kept.append(raw[start:p])
            start = p + 2 + ln
        p += 2 + ln
        if m != 0xDA:
            continue
        while True:
            j = raw.find(b"\xff", p)
            if j < 0 or j + 1 >= n:
                raise ValueError("damaged JPEG")
            nxt = raw[j + 1]
            if nxt == 0x00 or 0xD0 <= nxt <= 0xD7:
                p = j + 2
            elif nxt == 0xFF:
                p = j + 1
            else:
                p = j
                break

ICC_MARK = b"ICC_PROFILE\0"
ICC_CHUNK = 0xFFFF - 2 - len(ICC_MARK) - 2
ICC_MAX_TAGS = 200

def _icc_clean(chunks):

    seq = {}
    count = None
    for _, p in chunks:
        if len(p) < len(ICC_MARK) + 2:
            raise ValueError("damaged color profile")
        n, c = p[len(ICC_MARK)], p[len(ICC_MARK) + 1]
        if c == 0 or n == 0 or n > c or (count is not None and c != count) or n in seq:
            raise ValueError("color profile chunks out of order")
        count = c
        seq[n] = p[len(ICC_MARK) + 2:]
    if count is None or len(seq) != count:
        raise ValueError("color profile chunks missing")
    prof = b"".join(seq[i] for i in range(1, count + 1))
    if len(prof) < 132:
        raise ValueError("color profile too short")
    size = int.from_bytes(prof[0:4], "big")
    if size < 132 or size > len(prof) or prof[36:40] != b"acsp":
        raise ValueError("not a color profile")
    tags = int.from_bytes(prof[128:132], "big")
    if tags > ICC_MAX_TAGS or 132 + 12 * tags > size:
        raise ValueError("color profile tag table out of bounds")
    for k in range(tags):
        e = 132 + 12 * k
        off, ln = int.from_bytes(prof[e + 4:e + 8], "big"), int.from_bytes(prof[e + 8:e + 12], "big")
        if off < 132 + 12 * tags or off + ln > size:
            raise ValueError("color profile tag out of bounds")
    if size == len(prof):
        return [p for _, p in sorted(chunks, key=lambda c_: c_[1][len(ICC_MARK)])]
    prof = prof[:size]
    parts = [prof[i:i + ICC_CHUNK] for i in range(0, size, ICC_CHUNK)]
    return [ICC_MARK + bytes([i + 1, len(parts)]) + part for i, part in enumerate(parts)]

def _exif_clean(payload, keep_gps=False):

    from PIL import Image
    from PIL.ExifTags import IFD
    keep = EXIF_KEEP | ({GPS_IFD} if keep_gps else frozenset())

    def clean(ex):

        sub = ex.get_ifd(EXIF_IFD) if EXIF_IFD in ex else {}
        return (set(ex) <= keep and set(sub) <= EXIF_KEEP_SUB
                and not any(t in ex or t in sub for t in EXIF_DROP + EXIF_DROP_SUB if not (keep_gps and t == GPS_IFD)))
    try:
        ex = Image.Exif()
        ex.load(payload)
        sub = ex.get_ifd(EXIF_IFD) if EXIF_IFD in ex else {}
        if keep_gps and GPS_IFD in ex:
            ex.get_ifd(GPS_IFD)
        for t in [t for t in ex if t not in keep]:
            del ex[t]
        for t in [t for t in sub if t not in EXIF_KEEP_SUB]:
            del sub[t]
        out = ex.tobytes()
        if not out.startswith(b"Exif\0\0") or len(out) + 2 > 0xFFFF:
            return None
        again = Image.Exif()
        again.load(out)
        if not clean(again) or again.get_ifd(IFD.IFD1):
            return None
        return out
    except Exception:
        return None

def full_size_photo(raw, keep_gps=False):

    segs, picture = _jpeg_split(raw)
    out, done = [b"\xff\xd8"], set()
    icc = [(i, p) for i, (m, p) in enumerate(segs) if m == 0xE2 and p.startswith(ICC_MARK)]
    icc_out = _icc_clean(icc) if icc else []
    for m, payload in segs:
        if m == 0xE2 and payload.startswith(ICC_MARK):
            if "icc" in done:
                continue
            done.add("icc")
            out.extend(b"\xff\xe2" + (len(c) + 2).to_bytes(2, "big") + c for c in icc_out)
            continue
        if m == 0xE1 and payload.startswith(b"Exif\0\0"):
            if "exif" in done:
                continue
            done.add("exif")
            payload = _exif_clean(payload, keep_gps)
            if payload is None:
                continue
        elif 0xE0 <= m <= 0xEF:
            if not payload.startswith(_KEEP_APP.get(m, ())):
                continue
            if m == 0xE0:
                if "jfif" in done or not payload.startswith(b"JFIF\0") or len(payload) < 14:
                    continue
                done.add("jfif")
                payload = payload[:12] + b"\0\0"
            elif m == 0xEE:
                if "adobe" in done or len(payload) < 12:
                    continue
                done.add("adobe")
                payload = payload[:12]
        elif m == 0xFE:
            continue
        out.append(b"\xff" + bytes([m]) + (len(payload) + 2).to_bytes(2, "big") + payload)
    out.append(picture)
    data = b"".join(out)
    return raw if data == raw else data

def delivery_photo(raw, full=False, keep_gps=False):

    if full:
        return full_size_photo(raw, keep_gps)
    web = _G().clean_jpeg(io.BytesIO(raw), edge=ARCA_DELIVERY_EDGE)[0]
    return web

def build_arca(photos, passphrase, part=1, parts=1, set_id=None, title="", font=None):

    return absoluta.build([(n, b, *_jpeg_size(b)) for n, b in photos], passphrase, page_prefix(font), part=part,
                          parts=parts, set_id=set_id, title=title)

_PAGE_LEN = {}

def _page_len(font=None):
    if font not in _PAGE_LEN:
        _PAGE_LEN[font] = len(page_prefix(font))
    return _PAGE_LEN[font]

def _block_len(size):
    return 4 * ((size + 28 + 2) // 3) + 70

def estimate_bytes(sizes, names_len=0, font=None):

    manifest = _block_len(len(sizes) * 140 + names_len + 200)
    return _page_len(font) + 200 + manifest + sum(_block_len(s) for s in sizes)

def split_parts(photos, ceiling=None, font=None):

    ceiling = ceiling or ARCA_PART_BYTES
    sizes = [p if isinstance(p, int) else len(p[1]) for p in photos]
    names = [0 if isinstance(p, int) else len(str(p[0]).encode()) for p in photos]
    fixed = _page_len(font) + 200
    parts, cur, body, meta = [], [], 0, 200
    for i, s_ in enumerate(sizes):
        add, addm = _block_len(s_), 140 + names[i]
        if cur and fixed + body + add + _block_len(meta + addm) > ceiling:
            parts.append(cur)
            cur, body, meta = [], 0, 200
        cur.append(i)
        body += add
        meta += addm
    if cur:
        parts.append(cur)
    return parts

def build_set(photos, passphrase, ceiling=None, title="", font=None):

    groups = split_parts(photos, ceiling, font)
    set_id = secrets.token_urlsafe(16)
    return [build_arca([photos[i] for i in g], passphrase, part=k + 1, parts=len(groups), set_id=set_id, title=title,
                       font=font) for k, g in enumerate(groups)]

def files_script():

    return _with_reader("arca_files.js")

def files_page():

    css, js = viewer_css(), files_script()
    page = (ASSETS / "arca_files.html").read_text()
    page = page.replace("@VIEWERCSS@", css, 1).replace("@VIEWERJS@", js, 1)
    if "@VIEWERCSS@" in page or "@VIEWERJS@" in page:
        raise RuntimeError("the page is not the sealed file's")
    absoluta.check_script(js)
    return absoluta.check_page(page, absoluta.FILES_TITLE)

def build_files(files, passphrase, title=""):

    return absoluta.build_files(files, passphrase, files_page(), title=title)

