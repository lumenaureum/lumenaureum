import base64
import hashlib
import io
import json
import re
import secrets
from pathlib import Path
from typing import NamedTuple

ASSETS = Path(__file__).resolve().parent / "plugins" / "gallery_assets"
FORMAT = 1
KDF = "pbkdf2-sha512"
ARCA_ROUNDS = 600_000
ARCA_DELIVERY_EDGE = 3000

ARCA_PART_BYTES = 300 * 1024 * 1024
ARCA_WORDS = 10
ARCA_WORD_CHOICES = (10, 12, 14)
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src blob:; font-src data:; "
       "base-uri 'none'; form-action 'none'")
CSP_TAG = '<meta http-equiv="Content-Security-Policy" content="%s">' % CSP
FONTS = ("elegant", "script")

NAME_MAX = 255
_NAME_BAD = re.compile("[\x00-\x1f\x7f/\\\\​-‏‪-‮⁦-⁩]")

_PASS_BEGIN, _PASS_END = "// passphrase.js begin\n", "// passphrase.js end\n"
_BLOCK_OPEN = '<script id="%s" type="application/octet-stream">'

def _G():
    from plugins import gallery
    return gallery

class Arca(NamedTuple):

    data: bytes
    fingerprint: str
    id: str
    set_id: str
    part: int
    parts: int
    count: int

    @property
    def short(self):

        return fp_short(self.fingerprint)

def _region(text, begin, end):
    i = text.find(begin)
    j = text.find(end, i + 1)
    if i < 0 or j < 0 or text.count(begin) != 1 or text.count(end) != 1:
        raise RuntimeError("expected exactly one %r block" % begin.strip())
    return text[i:j + len(end)]

def viewer_css():

    v = (ASSETS / "viewer.html").read_text()
    i, j = v.index("<style>\n") + len("<style>\n"), v.index("</style>")
    return v[i:j]

def viewer_script():

    v = (ASSETS / "viewer.html").read_text()
    s = (ASSETS / "arca.js").read_text()
    return s.replace(_region(s, _PASS_BEGIN, _PASS_END), _region(v, _PASS_BEGIN, _PASS_END), 1)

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
    if "\r" in page or re.search(r"</script|<!--", js, re.I):
        raise RuntimeError("the page script must have LF endings and nothing that needs HTML escaping")
    if CSP_TAG not in page or page.count("Content-Security-Policy") != 1 or "connect-src" in page:
        raise RuntimeError("the page's policy is not the sealed file's")
    if '<script id="laa-' in page:
        raise RuntimeError("the page must not contain a block's opening tag")
    return page.encode("utf-8")

def _b64url(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

def arca_key(passphrase, salt, arca_id, rounds=ARCA_ROUNDS):

    G = _G()
    w = G.norm_codeword(passphrase)
    if not w:
        raise ValueError("a sealed file needs a passphrase")
    return hashlib.pbkdf2_hmac("sha512", w.encode("utf-8"), G.key_bytes(salt) + arca_id.encode("ascii"), rounds, 32)

def new_passphrase(words=ARCA_WORDS):

    if type(words) is not int or words not in ARCA_WORD_CHOICES:
        raise ValueError("a sealed file passphrase has 10, 12 or 14 words")
    return _G().suggest_codeword(picks=words)

def words_setting(value):

    v = str(value or "").strip()
    return int(v) if v in {str(n) for n in ARCA_WORD_CHOICES} else ARCA_WORDS

def fingerprint(data):

    return hashlib.sha384(data).hexdigest()

def fp_groups(hexdigest):

    h = hexdigest.lower()
    if not re.fullmatch(r"[0-9a-f]{96}", h):
        raise ValueError("not a SHA-384 fingerprint")
    return [h[i:i + 8] for i in range(0, 96, 8)]

def fp_short(hexdigest):

    return " ".join(fp_groups(hexdigest)[:2])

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

def name_ok(n):

    return isinstance(n, str) and 0 < len(n) <= NAME_MAX and not _NAME_BAD.search(n) and not n.startswith(".")

def item_name(name, i):

    import os
    n = _NAME_BAD.sub("", str(name).replace("\\", "/").rsplit("/", 1)[-1])
    n = re.sub(r"^[.\s]+", "", n).rstrip()
    if len(n) > 200:
        stem, ext = os.path.splitext(n)
        ext = ext if len(ext) <= 10 else ""
        n = (stem if ext else n)[:200 - len(ext)].rstrip() + ext
    return n if name_ok(n) else "photo-%d.jpg" % (i + 1)

def _block(name, sealed):
    return (_BLOCK_OPEN % name).encode() + base64.b64encode(sealed) + b"</script>\n"

def build_arca(photos, passphrase, part=1, parts=1, set_id=None, title="", font=None):

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    G = _G()
    if not photos:
        raise ValueError("no photos")
    if not all(name_ok(n) for n, _ in photos):
        raise ValueError("a photo name a sealed file can't carry (make it with item_name)")
    if not (isinstance(part, int) and isinstance(parts, int) and 1 <= part <= parts):
        raise ValueError("bad part")
    salt, arca_id = _b64url(secrets.token_bytes(32)), _b64url(secrets.token_bytes(16))
    set_id = set_id or _b64url(secrets.token_bytes(16))
    aes = AESGCM(arca_key(passphrase, salt, arca_id))
    head = dict(laa=FORMAT, part=part, parts=parts, id=arca_id, salt=salt, kdf=KDF, rounds=ARCA_ROUNDS,
                count=len(photos))
    out = [page_prefix(font),
           b'<script id="laa-head" type="application/json">' + json.dumps(head, separators=(",", ":")).encode()
           + b"</script>\n"]
    items, blocks = [], []
    for i, (name, b) in enumerate(photos):
        w, h = _jpeg_size(b)
        items.append(dict(n=str(name), s=len(b), w=w, h=h, sha=hashlib.sha384(b).hexdigest()))
        blocks.append(_block("laa-%d" % i, G.seal(aes, b, "laa-%d" % i)))
    manifest = dict(v=1, part=part, parts=parts, set=set_id, title=str(title or ""), items=items)
    out.append(_block("laa-m", G.seal(aes, json.dumps(manifest, separators=(",", ":")).encode(), "laa-m")))
    out.extend(blocks)
    data = b"".join(out)
    check_static(data, font)
    return Arca(data, fingerprint(data), arca_id, set_id, part, parts, len(photos))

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
    set_id = _b64url(secrets.token_bytes(16))
    return [build_arca([photos[i] for i in g], passphrase, part=k + 1, parts=len(groups), set_id=set_id, title=title,
                       font=font) for k, g in enumerate(groups)]

_HEAD = re.compile(rb'<script id="laa-head" type="application/json">(\{"laa":1,"part":[1-9]\d{0,3},"parts":[1-9]\d{0,3},'
                   rb'"id":"[A-Za-z0-9_-]{22}","salt":"[A-Za-z0-9_-]{43}","kdf":"pbkdf2-sha512","rounds":600000,'
                   rb'"count":[1-9]\d{0,6}\})</script>\n')
_BLOCK = re.compile(rb'<script id="(laa-(?:m|0|[1-9]\d{0,6}))" type="application/octet-stream">([A-Za-z0-9+/]*={0,2})'
                    rb'</script>\n')

def parse_arca(data):

    data = data.replace(b"\r\n", b"\n") if b"\r\n" in data[:4096] else data
    at = data.find(b'<script id="laa-head"')
    if at < 0:
        raise ValueError("no header")
    m = _HEAD.match(data, at)
    if not m:
        raise ValueError("bad header")
    head = json.loads(m.group(1))
    if head["part"] > head["parts"]:
        raise ValueError("bad header")
    pos, blocks = m.end(), {}
    while True:
        b = _BLOCK.match(data, pos)
        if not b:
            break
        name = b.group(1).decode()
        if name in blocks:
            raise ValueError("block twice")
        blocks[name] = base64.b64decode(b.group(2), validate=True)
        if len(blocks[name]) < 12 + 16 + 1:
            raise ValueError("a block too short")
        pos = b.end()
    if pos != len(data):
        raise ValueError("bad ending")
    if list(blocks) != ["laa-m"] + ["laa-%d" % i for i in range(head["count"])]:
        raise ValueError("blocks out of order, missing or extra")
    return head, blocks, at

def check_static(data, font=None):

    head, blocks, at = parse_arca(data)
    if data[:at] != page_prefix(font):
        raise ValueError("the page differs from the fixed one")

def open_arca(data, passphrase):

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    head, blocks, _at = parse_arca(data)
    aes = AESGCM(arca_key(passphrase, head["salt"], head["id"], head["rounds"]))
    op = lambda name: aes.decrypt(blocks[name][:12], blocks[name][12:], ("lumen-aureum-gallery:" + name).encode())
    man = json.loads(op("laa-m"))
    if man.get("v") != 1 or (man.get("part"), man.get("parts"), len(man.get("items", []))) != \
            (head["part"], head["parts"], head["count"]):
        raise ValueError("manifest does not match the header")
    photos = []
    for i, it in enumerate(man["items"]):
        b = op("laa-%d" % i)
        if len(b) != it["s"] or hashlib.sha384(b).hexdigest() != it["sha"]:
            raise ValueError("photo %d does not match the manifest" % i)
        photos.append(b)
    return man, photos

