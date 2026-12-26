import argparse
import base64
import hashlib
import io
import json
import sys
import unicodedata
import re
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

REPO = Path(__file__).resolve().parent.parent
ROUNDS = 600_000
SALT = base64.urlsafe_b64encode(bytes(range(32))).rstrip(b"=").decode()
ID = base64.urlsafe_b64encode(bytes(range(100, 116))).rstrip(b"=").decode()
SET = base64.urlsafe_b64encode(bytes(range(200, 216))).rstrip(b"=").decode()
FILE_WORDS = "aloe bamboo cactus daisy fern grove harbor iris juniper kelp"
WORDS = [
    "aloe bamboo cactus daisy fern grove harbor iris juniper kelp",
    "  Aloe   BAMBOO cactus daisy fern grove harbor iris juniper kelp ",
    "Ünïcode Wörd",
    "ﬁne​print",
]

def norm(w):

    w = unicodedata.normalize("NFKC", w or "")
    w = re.sub("[​-‍⁠﻿­]", "", w)
    w = re.sub(r"[\x00-\x1f\x7f-\x9f\s   -     　]+", " ", w)
    return w.strip().lower()

def b64u(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

def key(word, salt=SALT, id_=ID):
    return hashlib.pbkdf2_hmac("sha512", norm(word).encode(), b64u(salt) + id_.encode("ascii"), ROUNDS, 32)

def groups(hx):
    return [hx[i:i + 8] for i in range(0, len(hx), 8)]

def jpeg(w, h, c):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (w, h), c).save(b, "JPEG", quality=80)
    return b.getvalue()

def core():

    other_salt = base64.urlsafe_b64encode(hashlib.sha256(b"other salt").digest()).rstrip(b"=").decode()
    kdf = [dict(passphrase=w, normalized=norm(w), salt=SALT, id=ID, key_hex=key(w).hex()) for w in WORDS]
    kdf.append(dict(passphrase=WORDS[0], normalized=norm(WORDS[0]), salt=other_salt, id=ID,
                    key_hex=key(WORDS[0], other_salt).hex()))
    kdf.append(dict(passphrase=WORDS[0], normalized=norm(WORDS[0]), salt=SALT, id="A" * 22,
                    key_hex=key(WORDS[0], SALT, "A" * 22).hex()))
    fps = []
    for label, data in (("empty", b""), ("abc", b"abc"), ("pattern", bytes(i % 251 for i in range(5000))),
                        ("page", b"<!DOCTYPE html>\n" * 3)):
        hx = hashlib.sha384(data).hexdigest()
        fps.append(dict(label=label, data_b64=base64.b64encode(data).decode(), sha384=hx, groups=groups(hx),
                        short=" ".join(groups(hx)[:2])))
    photos = [("first photo.jpg", jpeg(16, 12, (200, 40, 40))), ("second été.jpg", jpeg(12, 16, (40, 160, 90)))]
    items = [dict(n=n, s=len(b), w=w, h=h, sha=hashlib.sha384(b).hexdigest())
             for (n, b), (w, h) in zip(photos, ((16, 12), (12, 16)))]
    manifest = json.dumps(dict(v=1, part=1, parts=1, set=SET, title="Vector title", items=items),
                          separators=(",", ":")).encode()
    head = dict(laa=1, part=1, parts=1, id=ID, salt=SALT, kdf="pbkdf2-sha512", rounds=ROUNDS, count=len(photos))
    k = key(FILE_WORDS)
    aes = AESGCM(k)
    blocks = []
    for i, (name, pt) in enumerate([("laa-m", manifest)] + [("laa-%d" % j, b) for j, (_, b) in enumerate(photos)]):
        nonce = bytes([0xa0 + i] * 12)
        sealed = nonce + aes.encrypt(nonce, pt, ("lumen-aureum-gallery:" + name).encode())
        blocks.append(dict(name=name, nonce_hex=nonce.hex(), plain_b64=base64.b64encode(pt).decode(),
                           sealed_b64=base64.b64encode(sealed).decode()))
    tail = ('<script id="laa-head" type="application/json">' + json.dumps(head, separators=(",", ":")) + "</script>\n"
            + "".join('<script id="%s" type="application/octet-stream">%s</script>\n' % (b["name"], b["sealed_b64"])
                      for b in blocks))
    doc = {
        "format": "Lumen Aureum sealed file (LAA) version 1, docs/sealed-format.md",
        "kdf": {"name": "pbkdf2-sha512", "hash": "SHA-512", "rounds": ROUNDS, "length": 32,
                "salt": "the header's salt (32 bytes, base64url) followed by the header's id in ASCII",
                "vectors": kdf},
        "fingerprint": {"hash": "SHA-384", "of": "the whole file", "groups": "12 groups of 8 hex",
                        "short": "the first 2 groups", "vectors": fps},
        "file": {"passphrase": FILE_WORDS, "key_hex": k.hex(), "head": head, "blocks": blocks, "tail": tail,
                 "manifest": json.loads(manifest), "photos_b64": [base64.b64encode(b).decode() for _, b in photos]},
    }
    return doc

NORM_INPUTS = [
    "aloe\tbamboo\ncactus\r\ndaisy\x0bfern\x0cgrove",
    "aloe\x00bamboo\x01\x1fcactus\x7fdaisy\x85fern\x9fgrove",
    "aloe\u00a0bamboo\u1680cactus\u2000daisy\u2003fern\u200agrove",
    "aloe\u2028bamboo\u2029cactus\u202fdaisy\u205ffern\u3000grove",
    "al\u200boe bam\u200cboo cac\u200dtus dai\u2060sy fe\ufeffrn gro\u00adve",
    "aloe \u200b bamboo",
    "\u3000 \t ALOE  Bamboo \n ",
    "\uff21\uff22\uff23 \ufb01ne x\u00b2 \u212b",
    "\u00c9COLE \u039f\u0394\u039f\u03a3",
    "caf\u0065\u0301 caf\u00e9",
]

def tail_of(head, blocks):
    return ('<script id="laa-head" type="application/json">' + head + "</script>\n"
            + "".join('<script id="%s" type="application/octet-stream">%s</script>\n' % (n, b) for n, b in blocks))

def extra(doc):

    import os
    sys.path.insert(0, str(REPO))
    os.environ.setdefault("CRM_TESTING", "1")
    import arca
    F = doc["file"]
    page = arca.page_prefix().decode("utf-8")
    data = (page + F["tail"]).encode("utf-8")
    fp = hashlib.sha384(data).hexdigest()
    norms = [dict(passphrase=w, normalized=norm(w), salt=SALT, id=ID, key_hex=key(w).hex()) for w in NORM_INPUTS]
    k = bytes.fromhex(F["key_hex"])
    head = json.dumps(F["head"], separators=(",", ":"))
    blocks = [(b["name"], b["sealed_b64"]) for b in F["blocks"]]
    man = F["manifest"]

    def reseal(name, pt, i):
        nonce = bytes([0xb0 + i] * 12)
        return base64.b64encode(nonce + AESGCM(k).encrypt(nonce, pt, ("lumen-aureum-gallery:" + name).encode())).decode()

    def with_manifest(change, i):
        m = json.loads(json.dumps(man))
        change(m)
        return tail_of(head, [("laa-m", reseal("laa-m", json.dumps(m, separators=(",", ":")).encode(), i))]
                       + blocks[1:])

    def alter(b64, at):
        c = "A" if b64[at] != "A" else "B"
        return b64[:at] + c + b64[at + 1:]

    def h(**kw):
        d = json.loads(head)
        d.update(kw)
        return json.dumps(d, separators=(",", ":"))

    m0, p0, p1 = blocks
    swap = [m0, ("laa-0", p1[1]), ("laa-1", p0[1])]
    unpad = p0[1].rstrip("=")
    inv = [
        ("truncated", "the file stops in the middle of the last photo's block", "layout",
         tail_of(head, blocks)[:-40]),
        ("last-block-missing", "the last photo's line is gone (the header counts 2 photos)", "layout",
         tail_of(head, blocks[:2])),
        ("extra-block", "a third photo's line the header does not count", "layout",
         tail_of(head, blocks + [("laa-2", p1[1])])),
        ("lines-reordered", "the two photos' lines swapped, each keeping its name", "layout",
         tail_of(head, [m0, p1, p0])),
        ("blocks-swapped", "the two photos' blocks swapped under each other's name", "tag", tail_of(head, swap)),
        ("altered-tag", "a character in the tag of photo 1's block changed", "tag",
         tail_of(head, [m0, p0, ("laa-1", alter(p1[1], len(p1[1]) - 8))])),
        ("altered-manifest", "a character in the manifest's ciphertext changed", "tag",
         tail_of(head, [("laa-m", alter(m0[1], 30)), p0, p1])),
        ("salt-changed", "the header's salt changed (another key)", "tag",
         tail_of(h(salt=SALT[:-2] + ("Aw" if SALT[-2:] != "Aw" else "Ag")), blocks)),
        ("block-too-short", "photo 1's block holds 20 bytes (a block is at least 12 + 16 + 1)", "layout",
         tail_of(head, [m0, p0, ("laa-1", base64.b64encode(bytes(20)).decode())])),
        ("base64-unpadded", "photo 0's block without its base64 padding", "layout",
         tail_of(head, [m0, ("laa-0", unpad), p1])) if unpad != p0[1] else None,
        ("trailing-byte", "a space after the last line", "layout", tail_of(head, blocks) + " "),
        ("no-final-newline", "the last line has no line ending", "layout", tail_of(head, blocks)[:-1]),
        ("header-spaces", "the header written with spaces after its commas and colons", "layout",
         tail_of(json.dumps(json.loads(head)), blocks)),
        ("header-field-order", "the header's part and parts swapped in order", "layout",
         tail_of(head.replace('"part":1,"parts":1', '"parts":1,"part":1'), blocks)),
        ("header-count", "the header counts 3 photos", "layout", tail_of(h(count=3), blocks)),
        ("header-part-after-parts", "part 2 of 1", "layout", tail_of(h(part=2), blocks)),
        ("header-version-2", "laa 2", "layout", tail_of(h(laa=2), blocks)),
        ("header-kdf", "kdf pbkdf2-sha256", "layout", tail_of(h(kdf="pbkdf2-sha256"), blocks)),
        ("header-rounds", "rounds 100000", "layout", tail_of(h(rounds=100000), blocks)),
        ("header-id-short", "an id of 21 characters", "layout", tail_of(h(id=ID[:21]), blocks)),
        ("header-salt-long", "a salt of 44 characters", "layout", tail_of(h(salt=SALT + "A"), blocks)),
        ("photo-length-differs", "the manifest gives photo 0's length as one byte more (sealed again)", "check",
         with_manifest(lambda m: m["items"][0].update(s=m["items"][0]["s"] + 1), 0)),
        ("photo-sha-differs", "the manifest gives photo 0 another SHA-384 (sealed again)", "check",
         with_manifest(lambda m: m["items"][0].update(sha="0" * 96), 1)),
        ("manifest-count-differs", "the manifest lists one photo, the header two (sealed again)", "check",
         with_manifest(lambda m: m.update(items=m["items"][:1]), 2)),
        ("manifest-part-differs", "the manifest says part 2 of 2, the header part 1 of 1 (sealed again)", "check",
         with_manifest(lambda m: m.update(part=2, parts=2), 3)),
        ("manifest-version-2", "the manifest says v 2 (sealed again)", "check",
         with_manifest(lambda m: m.update(v=2), 4)),
    ]
    return {
        "format": "Lumen Aureum sealed file (LAA) version 1: more vectors beside arca-v1.json (tools/make_arca_vectors.py "
                  "--extra), docs/sealed-format.md",
        "normalization": {"vectors": norms},
        "file": {"passphrase": F["passphrase"], "key_hex": F["key_hex"], "page": page, "tail": F["tail"],
                 "file_len": len(data), "fingerprint": fp, "groups": groups(fp), "short": " ".join(groups(fp)[:2])},
        "invalid": [dict(name=n, why=w, refused=r, tail=t) for n, w, r, t in (x for x in inv if x)],
    }

FILES_AD = "lumen-aureum-files:"
FILES_SALT = base64.urlsafe_b64encode(bytes(range(32, 64))).rstrip(b"=").decode()
FILES_ID = base64.urlsafe_b64encode(bytes(range(120, 136))).rstrip(b"=").decode()
FILES_WORDS = "lantern maple quiet river stone heron willow cedar meadow brook"
FILES_PLAIN = [
    ("clients.csv", "text/csv",
     "\ufeffClient name,Company,Address,Client notes,Person,Relationship,Email,Phone,Birth date,Minor,Person notes,"
     "Client number\r\nThe Sample Family,,\"12 Elm St, Springfield\",\"Likes mornings\nNo flash\",Ana Sample,parent,"
     "ana@example.com,'+1 555 0100,1985-04-02,no,,1\r\nThe Sample Family,,\"12 Elm St, Springfield\",\"Likes mornings\n"
     "No flash\",Léo Sample,child,,,2016-09-30,yes,Shy at first,1\r\n".encode("utf-8")),
    ("client-1.json", "application/json",
     '{\n "households": [\n  {\n   "id": 1,\n   "name": "The Sample Family"\n  }\n ]\n}'.encode("utf-8")),
]

def files_doc():

    import os
    sys.path.insert(0, str(REPO))
    os.environ.setdefault("CRM_TESTING", "1")
    import arca
    k = key(FILES_WORDS, FILES_SALT, FILES_ID)
    aes = AESGCM(k)
    items = [dict(n=n, t=t, s=len(b), sha=hashlib.sha384(b).hexdigest()) for n, t, b in FILES_PLAIN]
    man = dict(v=2, kind="files", title="Vector files", items=items)
    head = dict(laa=2, kind="files", id=FILES_ID, salt=FILES_SALT, kdf="pbkdf2-sha512", rounds=ROUNDS,
                count=len(FILES_PLAIN))
    head_s = json.dumps(head, separators=(",", ":"))

    def seal(name, pt, nonce, ad=FILES_AD):
        return base64.b64encode(nonce + AESGCM(k).encrypt(nonce, pt, (ad + name).encode())).decode()

    plain = [("laa-m", json.dumps(man, separators=(",", ":")).encode())] + \
            [("laa-%d" % i, b) for i, (_n, _t, b) in enumerate(FILES_PLAIN)]
    blocks = []
    for i, (name, pt) in enumerate(plain):
        nonce = bytes([0xc0 + i] * 12)
        blocks.append(dict(name=name, nonce_hex=nonce.hex(), plain_b64=base64.b64encode(pt).decode(),
                           sealed_b64=seal(name, pt, nonce)))
    pairs = [(b["name"], b["sealed_b64"]) for b in blocks]
    tail = tail_of(head_s, pairs)
    page = arca.files_page().decode("utf-8")
    data = (page + tail).encode("utf-8")
    fp = hashlib.sha384(data).hexdigest()

    def h(drop=(), first=None, **kw):
        d = dict(head)
        d.update(kw)
        for x in drop:
            d.pop(x)
        if first:
            d = dict([(first, d.pop(first))] + list(d.items()))
        return json.dumps(d, separators=(",", ":"))

    def with_manifest(change, i, raw=None):
        m = json.loads(json.dumps(man))
        change(m)
        pt = raw if raw is not None else json.dumps(m, separators=(",", ":")).encode()
        return tail_of(head_s, [("laa-m", seal("laa-m", pt, bytes([0xd0 + i] * 12)))] + pairs[1:])

    def alter(b64, at):
        c = "A" if b64[at] != "A" else "B"
        return b64[:at] + c + b64[at + 1:]

    m0, f0, f1 = pairs
    unpad = f1[1].rstrip("=")
    v1_head = json.dumps(dict(laa=1, part=1, parts=1, id=FILES_ID, salt=FILES_SALT, kdf="pbkdf2-sha512", rounds=ROUNDS,
                              count=2), separators=(",", ":"))
    gallery_ad = [(n, seal(n, pt, bytes([0xe0 + i] * 12), "lumen-aureum-gallery:")) for i, (n, pt) in enumerate(plain)]

    def reorder(m):
        m["items"][0] = dict(n=m["items"][0]["n"], t=m["items"][0]["t"], sha=m["items"][0]["sha"], s=m["items"][0]["s"])

    inv = [
        ("truncated", "the file stops in the middle of the last file's block", "layout", "E_FORMAT", "damaged",
         tail[:-40]),
        ("last-block-missing", "the last file's line is gone (the header counts 2 files)", "layout", "E_FORMAT",
         "damaged", tail_of(head_s, pairs[:2])),
        ("extra-block", "a third file's line the header does not count", "layout", "E_FORMAT", "opens",
         tail_of(head_s, pairs + [("laa-2", f1[1])])),
        ("lines-reordered", "the two files' lines swapped, each keeping its name", "layout", "E_FORMAT", "opens",
         tail_of(head_s, [m0, f1, f0])),
        ("blocks-swapped", "the two files' blocks swapped under each other's name", "tag", "E_AUTH", "damaged",
         tail_of(head_s, [m0, ("laa-0", f1[1]), ("laa-1", f0[1])])),
        ("altered-tag", "a character in the tag of file 1's block changed", "tag", "E_AUTH", "damaged",
         tail_of(head_s, [m0, f0, ("laa-1", alter(f1[1], len(f1[1]) - 8))])),
        ("altered-manifest", "a character in the manifest's ciphertext changed", "tag", "E_AUTH", "passphrase",
         tail_of(head_s, [("laa-m", alter(m0[1], 30)), f0, f1])),
        ("salt-changed", "the header's salt changed (another key)", "tag", "E_AUTH", "passphrase",
         tail_of(h(salt=FILES_SALT[:-2] + ("Aw" if FILES_SALT[-2:] != "Aw" else "Ag")), pairs)),
        ("photo-associated-data", "every block sealed with a photo file's associated data (lumen-aureum-gallery:)",
         "tag", "E_AUTH", "passphrase", tail_of(head_s, gallery_ad)),
        ("block-too-short", "file 1's block holds 20 bytes (a block is at least 12 + 16 + 1)", "layout", "E_SHORT",
         "damaged", tail_of(head_s, [m0, f0, ("laa-1", base64.b64encode(bytes(20)).decode())])),
        ("base64-unpadded", "file 1's block without its base64 padding", "layout", "E_ENCODING", "opens",
         tail_of(head_s, [m0, f0, ("laa-1", unpad)])) if unpad != f1[1] else None,
        ("trailing-byte", "a space after the last line", "layout", "E_FORMAT", "opens", tail + " "),
        ("no-final-newline", "the last line has no line ending", "layout", "E_FORMAT", "opens", tail[:-1]),
        ("header-spaces", "the header written with spaces after its commas and colons", "layout", "E_HEADER", "opens",
         tail_of(json.dumps(head), pairs)),
        ("header-field-order", "the header's kind before its laa", "layout", "E_HEADER", "header",
         tail_of(h(first="kind"), pairs)),
        ("header-photo-form", "a photo file's header (laa 1, part and parts, no kind) with this file's salt and id",
         "layout", "E_AUTH", "header", tail_of(v1_head, pairs)),
        ("header-laa-3", "laa 3", "layout", "E_VERSION", "header", tail_of(h(laa=3), pairs)),
        ("header-laa-1", "laa 1 in this kind's form", "layout", "E_VERSION", "header", tail_of(h(laa=1), pairs)),
        ("header-kind-photos", "kind photos", "layout", "E_VERSION", "header", tail_of(h(kind="photos"), pairs)),
        ("header-kind-missing", "no kind", "layout", "E_HEADER", "header", tail_of(h(drop=("kind",)), pairs)),
        ("header-parts", "part and parts added, as a photo file has them", "layout", "E_HEADER", "header",
         tail_of(head_s.replace('"kind":"files",', '"kind":"files","part":1,"parts":1,'), pairs)),
        ("header-count-3", "the header counts 3 files", "layout", "E_FORMAT", "damaged", tail_of(h(count=3), pairs)),
        ("header-count-1000", "the header counts 1000 files (at most 999)", "layout", "E_HEADER", "header",
         tail_of(h(count=1000), pairs)),
        ("header-kdf", "kdf pbkdf2-sha256", "layout", "E_KDF", "header", tail_of(h(kdf="pbkdf2-sha256"), pairs)),
        ("header-rounds", "rounds 100000", "layout", "E_KDF", "header", tail_of(h(rounds=100000), pairs)),
        ("header-id-short", "an id of 21 characters", "layout", "E_HEADER", "header", tail_of(h(id=FILES_ID[:21]), pairs)),
        ("header-salt-long", "a salt of 44 characters", "layout", "E_HEADER", "header", tail_of(h(salt=FILES_SALT + "A"), pairs)),
        ("manifest-version-1", "the manifest says v 1 (sealed again)", "check", "E_MANIFEST", "damaged",
         with_manifest(lambda m: m.update(v=1), 0)),
        ("manifest-kind-photos", "the manifest says kind photos (sealed again)", "check", "E_MANIFEST", "damaged",
         with_manifest(lambda m: m.update(kind="photos"), 1)),
        ("manifest-count-differs", "the manifest lists one file, the header two (sealed again)", "check", "E_MANIFEST",
         "damaged", with_manifest(lambda m: m.update(items=m["items"][:1]), 2)),
        ("manifest-photo-item", "file 0 listed with a photo's width and height (sealed again)", "check", "E_MANIFEST",
         "damaged", with_manifest(lambda m: m["items"][0].update(w=1, h=1), 3)),
        ("manifest-type-html", "file 0's media type text/html (sealed again)", "check", "E_MANIFEST", "damaged",
         with_manifest(lambda m: m["items"][0].update(t="text/html"), 4)),
        ("manifest-item-order", "file 0's fields in another order (sealed again)", "check", "E_MANIFEST", "damaged",
         with_manifest(reorder, 5)),
        ("manifest-extra-field", "the manifest with a part field (sealed again)", "check", "E_MANIFEST", "damaged",
         with_manifest(lambda m: m.update(part=1), 6)),
        ("manifest-not-json", "the manifest's plain bytes are not JSON (sealed again)", "check", "E_MANIFEST",
         "damaged", with_manifest(lambda m: None, 7, raw=b"not json")),
        ("file-length-differs", "the manifest gives file 0's length as one byte more (sealed again)", "check",
         "E_FILE", "damaged", with_manifest(lambda m: m["items"][0].update(s=m["items"][0]["s"] + 1), 8)),
        ("file-sha-differs", "the manifest gives file 1 another SHA-384 (sealed again)", "check", "E_FILE", "damaged",
         with_manifest(lambda m: m["items"][1].update(sha="0" * 96), 9)),
    ]
    return {
        "format": "Lumen Aureum sealed file (LAA) version 2, kind files: files to save (tools/make_arca_vectors.py "
                  "--files), docs/sealed-format.md",
        "kdf": {"name": "pbkdf2-sha512", "hash": "SHA-512", "rounds": ROUNDS, "length": 32,
                "salt": "the header's salt (32 bytes, base64url) followed by the header's id in ASCII"},
        "associated_data": FILES_AD + "<block name>",
        "file": {"passphrase": FILES_WORDS, "key_hex": k.hex(), "head": head, "blocks": blocks, "tail": tail,
                 "manifest": man, "files_b64": [base64.b64encode(b).decode() for _n, _t, b in FILES_PLAIN],
                 "page": page, "file_len": len(data), "fingerprint": fp, "groups": groups(fp),
                 "short": " ".join(groups(fp)[:2])},
        "invalid": [dict(name=n, why=w, refused=r, code=c, page=p, tail=t) for n, w, r, c, p, t in (x for x in inv if x)],
    }

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None)
    ap.add_argument("--extra", action="store_true", help="write arca-v1-extra.json (arca-v1.json is not touched, only "
                                                         "checked against what this computes)")
    ap.add_argument("--files", action="store_true", help="write arca-v2-files.json (the v1 files are not touched)")
    a = ap.parse_args()
    if a.files:
        out = Path(a.out or REPO / "tests" / "vectors" / "arca-v2-files.json")
        out.write_text(json.dumps(files_doc(), indent=2, ensure_ascii=False) + "\n")
        print(f"wrote {out}", file=sys.stderr)
        return
    doc = core()
    if a.extra:
        frozen = json.loads((REPO / "tests" / "vectors" / "arca-v1.json").read_text())
        if frozen["file"]["tail"] != doc["file"]["tail"] or frozen["kdf"] != doc["kdf"]:
            sys.exit("arca-v1.json differs from what this tool computes now; not writing the extra vectors")
        out, doc = Path(a.out or REPO / "tests" / "vectors" / "arca-v1-extra.json"), extra(frozen)
    else:
        out = Path(a.out or REPO / "tests" / "vectors" / "arca-v1.json")
    out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {out}", file=sys.stderr)

if __name__ == "__main__":
    main()

