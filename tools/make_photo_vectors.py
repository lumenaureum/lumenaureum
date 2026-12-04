import argparse
import base64
import hashlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
os.environ.setdefault("CRM_TESTING", "1")

FROZEN = REPO / "tests" / "vectors" / "photo-format.json"
OTHER_ID = "ffeeddccbbaa99887766554433221100"

class _Con:

    def execute(self, *a):
        return type("R", (), {"rowcount": 1})()

    def commit(self):
        pass

def plaintext(v):
    if "plaintext_hex" in v:
        return bytes.fromhex(v["plaintext_hex"])
    return bytes(i % 251 for i in range(v["plaintext_len"]))

def write(fid, key_hex, pt, rec=None):

    import photostore
    keep = photostore.ROOT, photostore.REC
    with tempfile.TemporaryDirectory() as d:
        photostore.ROOT = Path(d)
        if rec:
            photostore.REC = rec
        try:
            row = dict(id=fid, size=len(pt), received=0, records=0, ct_len=0, state="partial", fkey=key_hex)
            photostore.append(_Con(), row, 0, io.BytesIO(pt), len(pt))
            return photostore.path_of(fid).read_bytes()
        finally:
            photostore.ROOT, photostore.REC = keep

def frames(blob):

    out, at = [], 4
    while at < len(blob):
        n = int.from_bytes(blob[at:at + 4], "big")
        out.append(blob[at:at + 4 + n])
        at += 4 + n
    return out

def recipe(base, records=None, xor=None, cut=0):

    fr = frames(base)
    out = bytearray(b"LAP1" + b"".join(fr[i] for i in (records if records is not None else range(len(fr)))))
    if xor:
        out[xor[0]] ^= xor[1]
    return bytes(out[:len(out) - cut])

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(REPO / "tests" / "vectors" / "photo-format-extra.json"))
    out = Path(ap.parse_args().out)
    import agecrypt as AC
    import photostore
    frozen = json.loads(FROZEN.read_text())
    vec = {v["name"]: v for v in frozen["vectors"]}
    files = {}
    for name, v in vec.items():
        files[name] = write(v["file_id"], v["key_hex"], plaintext(v))
        assert hashlib.sha256(files[name]).hexdigest() == v["file_sha256"], name
    one, two = files["one-record"], files["two-records"]
    v1, v2 = vec["one-record"], vec["two-records"]
    fid, key = v1["file_id"], v1["key_hex"]
    pt1 = plaintext(v1)

    secret, pub = AC.generate_pq()
    row = dict(id=fid, session_id=7, kind="export", name="Vector photo.jpg", size=len(pt1), fkey=key, key_trail="[]")
    body = photostore.key_body(row, "Lane - family - 2026-11-21")
    sealed = AC.encrypt(body, [pub])
    assert AC.decrypt(sealed, [AC.parse_identity(secret)]) == body
    key_record = {
        "file": f"{fid}.key",
        "opens": "one-record",
        "master_secret": secret,
        "record_b64": base64.b64encode(sealed).decode(),
        "json": body.decode("ascii"),
    }

    other = write(OTHER_ID, key, pt1)
    short = write(fid, key, pt1, rec=16)
    r1 = frames(one)[0]
    inv = []

    def add(name, why, how, data, size=None):
        inv.append(dict(name=name, why=why, refused=how, file_id=fid, key_hex=key,
                        size=size if size is not None else len(pt1), plaintext_of="one-record",
                        file_hex=data.hex(), file_len=len(data), file_sha256=hashlib.sha256(data).hexdigest()))

    add("truncated-mid-record", "the last byte is gone: the record is shorter than its length field", "layout",
        one[:-1])
    add("truncated-length-field", "two bytes after the last record: a length field cut short", "layout",
        one + one[4:6])
    add("trailing-record-from-another-file", "a record of another file (same key, another file id) after the last",
        "layout", one + frames(other)[0])
    add("record-from-another-file", "the only record is another file's (same key, another file id)", "tag", other)
    add("altered-tag", "the last byte of the tag changed", "tag", recipe(one, xor=(len(one) - 1, 1)))
    add("altered-ciphertext", "a byte of the ciphertext changed", "tag", recipe(one, xor=(20, 1)))
    add("length-16", "a length field of 16 (a tag and no ciphertext)", "layout",
        b"LAP1" + (16).to_bytes(4, "big") + r1[4:20])
    add("length-too-large", "a length field of 1 MiB + 17", "layout",
        b"LAP1" + (photostore.REC + 17).to_bytes(4, "big") + r1[4:])
    add("length-one-more", "a length field one more than the record that follows", "layout",
        b"LAP1" + (len(r1) - 3).to_bytes(4, "big") + r1[4:])
    add("short-record-before-last", "records of 16 bytes (made by the writer with 16-byte records): every tag "
        "verifies, but a record before the last is not a full 1 MiB", "layout", short, size=len(pt1))
    add("magic", "the magic is LAP2", "layout", b"LAP2" + one[4:])
    add("no-records", "the magic and nothing else", "layout", b"LAP1")
    add("empty", "no bytes at all", "layout", b"")
    add("size-differs", "every record opens, but the key record gives the size as one byte more", "size", one,
        size=len(pt1) + 1)
    n2 = plaintext(v2)
    for name, why, how, kw in (
            ("dropped-last-record", "the last record is gone: record 0 says it is not the last", "tag",
             dict(records=[0])),
            ("reordered", "the two records swapped: the first is not a full record", "layout",
             dict(records=[1, 0])),
            ("last-record-repeated", "the last record twice: a record before the last is not a full record",
             "layout", dict(records=[0, 1, 1])),
            ("first-record-repeated", "the first record twice, then the last: record 1 is record 0 again", "tag",
             dict(records=[0, 0, 1])),
            ("altered-tag-of-first-record", "the last byte of the first record's tag changed", "tag",
             dict(records=[0, 1], xor=(4 + 4 + photostore.REC + 15, 1))),
            ("truncated-at-the-end", "the last 10 bytes are gone", "layout", dict(records=[0, 1], cut=10))):
        data = recipe(two, **kw)
        e = dict(name=name, why=why, refused=how, file_id=fid, key_hex=key, size=len(n2), plaintext_of="two-records",
                 build=dict(**{"from": "two-records"}, **{k: (list(x) if isinstance(x, tuple) else x)
                                                          for k, x in kw.items()}),
                 file_len=len(data), file_sha256=hashlib.sha256(data).hexdigest())
        inv.append(e)

    doc = {
        "format": "LAP1, docs/photo-format.md: more vectors beside photo-format.json (made by tools/make_photo_vectors.py)",
        "record_bytes": photostore.REC,
        "key_record": key_record,
        "invalid": inv,
    }
    out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {out}", file=sys.stderr)

if __name__ == "__main__":
    main()

