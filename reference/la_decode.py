import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import subprocess
import sys
import unicodedata

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

DESCRIPTION = "Reference decoder for the three Latens Arca file formats."
NOT_AUTHENTICITY = "a structural check cannot prove authenticity; only the key can (use verify)"

class FormatError(Exception):

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code

def parse_key_bytes(text, length):

    text = text.strip()
    if re.fullmatch(r"[0-9a-fA-F]+", text) and len(text) == 2 * length:
        return bytes.fromhex(text)
    try:
        raw = base64.urlsafe_b64decode(text.replace("+", "-").replace("/", "_") + "=" * (-len(text) % 4))
    except ValueError:
        raw = b""
    if len(raw) != length:
        raise FormatError("E_KEY", f"expected {length} bytes as hex or base64")
    return raw

def gcm_open(key, nonce, data, aad):

    try:
        return AESGCM(key).decrypt(nonce, data, aad)
    except InvalidTag:
        raise FormatError("E_AUTH", "the tag does not verify (wrong key, or changed data)") from None

def write_out(path, data):
    if path in (None, "-"):
        sys.stdout.buffer.write(data)
    else:
        with open(path, "xb") as f:
            f.write(data)

LAP_MAGIC = b"LAP1"
LAP_RECORD = 1048576
LAP_TAG = 16
LAP_MAX_SIZE = 4 * 1024 ** 3

def lap_records(f):

    if f.read(4) != LAP_MAGIC:
        raise FormatError("E_MAGIC", "not a LAP1 file")
    head, i, total = f.read(4), 0, 0
    if len(head) == 0:
        raise FormatError("E_SHORT", "no records (a file is at least 1 byte)")
    while head:
        if len(head) != 4:
            raise FormatError("E_SHORT", f"record {i}: length field cut short")
        n = int.from_bytes(head, "big")

        if not LAP_TAG < n <= LAP_RECORD + LAP_TAG:
            raise FormatError("E_LENGTH", f"record {i}: length {n} out of range")
        ct = f.read(n)
        if len(ct) != n:
            raise FormatError("E_SHORT", f"record {i}: cut short")
        head = f.read(4)
        if 0 < len(head) < 4:
            raise FormatError("E_SHORT", f"record {i + 1}: length field cut short")

        if head and n != LAP_RECORD + LAP_TAG:
            raise FormatError("E_LENGTH", f"record {i}: a record before the last is not a full 1 MiB")
        total += n - LAP_TAG
        if total > LAP_MAX_SIZE:
            raise FormatError("E_LONG", "more than 4 GiB")
        yield i, ct, not head
        i += 1

def lap_plaintext(f, key, file_id, size=None):

    if not re.fullmatch(r"[0-9a-f]{32}", file_id):
        raise FormatError("E_ID", "the file id is 128 bits in lowercase hex")
    total = 0
    for i, ct, last in lap_records(f):
        nonce = bytes(4) + i.to_bytes(8, "big")
        aad = f"{file_id}:{i}:{'last' if last else 'more'}".encode("ascii")
        pt = gcm_open(key, nonce, ct, aad)
        total += len(pt)
        yield pt
    if size is not None and total != size:
        raise FormatError("E_SIZE", f"plaintext is {total} bytes, the record says {size}")

def lap_key_record(path, identity, age_bin):

    if identity:
        try:
            out = subprocess.run([age_bin, "-d", "-i", identity, path], capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError) as e:
            raise FormatError("E_KEYRECORD", f"age could not open the key record: {e}") from None
    else:
        with open(path, "rb") as f:
            out = f.read()
    rec = json.loads(out)

    return parse_key_bytes(rec["fkey"], 32), rec["id"], rec.get("size")

def lap_check(path, size=None):
    results = []
    with open(path, "rb") as f:
        try:
            records = list((i, len(ct) - LAP_TAG) for i, ct, _ in lap_records(f))
            results.append(("magic LAP1, record lengths, full records before the last", True, f"{len(records)} records"))
            plain = sum(n for _, n in records)
            if size is not None:
                results.append(("plaintext size equals the recorded size", plain == size, f"{plain} bytes"))
        except FormatError as e:
            results.append(("layout", False, str(e)))
    return results

LAS_PURPOSES = {
    "picks": (1, 1, 262144, "g"), "draft": (2, 1, 262144, "g"), "inquiry": (3, 2, 16384, ""),
    "print-order": (4, 3, 65536, "g"), "plugin": (5, 2, 25165824, ""), "close": (6, 1, 1024, "g"),
    "reply": (7, 3, 16384, "s"), "receipt": (8, 2, 2048, ""), "order": (9, 2, 2048, ""),
}
LAS_LABEL = b"lumen-aureum sealed\x00"
LINK_ID_CHARS = re.compile(rb"[A-Za-z0-9_-]{25}")

LAS_VERSIONS = {b"1": (ec.SECP256R1(), hashes.SHA256(), hashlib.sha256, 65),
                b"2": (ec.SECP384R1(), hashes.SHA384(), hashlib.sha384, 97)}

def las_from_transport(d, purpose):

    cap = LAS_PURPOSES[purpose][2]

    if len(d) > -(-cap * 4 // 3):
        raise FormatError("E_LONG", "the string is longer than the purpose's largest envelope")
    if not d or len(d) % 4 == 1 or not re.fullmatch(r"[A-Za-z0-9_-]+", d):
        raise FormatError("E_ENCODING")
    raw = base64.urlsafe_b64decode(d + "=" * (-len(d) % 4))
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode() != d:
        raise FormatError("E_ENCODING", "not the canonical encoding")
    return raw

def las_check(env, purpose, link_id="", kid=None, versions=(b"1", b"2")):

    if purpose not in LAS_PURPOSES:
        raise FormatError("E_PURPOSE", "unknown purpose")
    code, pmode, cap, kinds = LAS_PURPOSES[purpose]
    if len(env) < 4: raise FormatError("E_SHORT")
    if env[:3] != b"LAS": raise FormatError("E_MAGIC")
    if env[3:4] not in versions: raise FormatError("E_VERSION")
    if len(env) > cap: raise FormatError("E_LONG")
    if len(env) < 7: raise FormatError("E_SHORT")
    mode, pcode, n = env[4], env[5], env[6]
    if mode not in (1, 2, 3): raise FormatError("E_MODE")
    if pcode != code: raise FormatError("E_PURPOSE")
    if mode != pmode: raise FormatError("E_MODE")
    if n != (0 if mode == 2 else 25): raise FormatError("E_SCOPE")
    if len(env) < 7 + n: raise FormatError("E_SHORT")
    lid = env[7:7 + n]
    if n and (not LINK_ID_CHARS.fullmatch(lid) or lid[1:2] != b"-" or lid != link_id.encode()):
        raise FormatError("E_SCOPE")
    if n and chr(lid[0]) not in kinds: raise FormatError("E_KIND")
    curve, _, _, epk_len = LAS_VERSIONS[env[3:4]]
    h = 7 + n + (8 + epk_len if mode != 1 else 0)
    if len(env) < h + 12 + 17: raise FormatError("E_SHORT")
    epk = env[15 + n:h] if mode != 1 else b""
    if mode != 1 and epk[0] != 4: raise FormatError("E_POINT")
    env_kid = env[7 + n:15 + n] if mode != 1 else b""
    if mode != 1 and kid is not None and env_kid != kid: raise FormatError("E_KID")
    return {"version": env[3:4], "mode": mode, "binding": env[:7 + n], "header": env[:h], "kid": env_kid,
            "epk": epk, "nonce": env[h:h + 12], "ct": env[h + 12:], "curve": curve}

def las_kid(public_bytes, version):

    return LAS_VERSIONS[version][2](public_bytes).digest()[:8]

def las_open(env, purpose, link_id="", link_key=None, studio_keys=(), kid=None):

    p = las_check(env, purpose, link_id, kid)
    v, mode = p["version"], p["mode"]
    _, hash_alg, _, _ = LAS_VERSIONS[v]
    info = LAS_LABEL + p["binding"]
    if mode in (1, 3) and link_key is None:
        raise FormatError("E_KEY", "this purpose needs the link key")
    if mode == 1:
        ikm, salt = link_key, None
    else:

        match = [k for k in studio_keys if k.curve.name == p["curve"].name
                 and las_kid(_pub(k), v) == p["kid"]]
        if not match:
            raise FormatError("E_KID", "no studio key for this key ID")
        try:
            epk = ec.EllipticCurvePublicKey.from_encoded_point(p["curve"], p["epk"])
        except ValueError:
            raise FormatError("E_POINT", "epk is not a point on the curve") from None
        z = match[0].exchange(ec.ECDH(), epk)
        ikm = z + (link_key if mode == 3 else b"")
        salt = p["epk"] + _pub(match[0])
    key = HKDF(algorithm=hash_alg, length=32, salt=salt, info=info).derive(ikm)
    return gcm_open(key, p["nonce"], p["ct"], p["header"])

def _pub(private_key):
    return private_key.public_key().public_bytes(serialization.Encoding.X962,
                                                 serialization.PublicFormat.UncompressedPoint)

def load_studio_key(text):

    text = text.strip()
    if text.startswith("-----BEGIN"):
        return serialization.load_pem_private_key(text.encode(), password=None)
    curve = {64: ec.SECP256R1(), 96: ec.SECP384R1()}.get(len(text))
    if curve is None:
        raise FormatError("E_KEY", "a studio key is PEM, or 64 or 96 hex characters")
    return ec.derive_private_key(int(text, 16), curve)

def load_studio_keys(text):

    blocks = re.findall(r"-----BEGIN [A-Z ]+-----.*?-----END [A-Z ]+-----", text, flags=re.S)
    if not blocks:
        return [load_studio_key(text)]
    return [load_studio_key(b) for b in blocks]

def las_check_report(env, purpose, link_id, kid):

    if purpose is None:
        purpose = next((k for k, v in LAS_PURPOSES.items() if len(env) > 5 and v[0] == env[5]), "?")
    if link_id is None:
        link_id = env[7:7 + env[6]].decode("latin-1") if len(env) > 7 and env[4:5] != b"\x02" else ""
    try:
        p = las_check(env, purpose, link_id, kid)
    except FormatError as e:
        return [("structure, steps 1 to 15 of Checking", False, str(e))]
    res = [("structure, steps 1 to 15 of Checking", True,
            f"LAS{p['version'].decode()} purpose {purpose} mode 0{p['mode']} link '{link_id}'")]
    if p["mode"] != 1:
        try:
            ec.EllipticCurvePublicKey.from_encoded_point(p["curve"], p["epk"])
            res.append(("epk is a valid point on " + p["curve"].name, True, ""))
        except ValueError:
            res.append(("epk is a valid point on " + p["curve"].name, False, "E_POINT"))
    return res

LAA_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src blob:; "
           "font-src data:; base-uri 'none'; form-action 'none'")
LAA_HEAD_FIELDS = ["laa", "part", "parts", "id", "salt", "kdf", "rounds", "count"]
LAA_ITEM_FIELDS = ["n", "s", "w", "h", "sha"]
LAA2_HEAD_FIELDS = ["laa", "kind", "id", "salt", "kdf", "rounds", "count"]
LAA2_MANIFEST_FIELDS = ["v", "kind", "title", "items"]
LAA2_ITEM_FIELDS = ["n", "t", "s", "sha"]
LAA2_TYPES = {"text/csv": ".csv", "application/json": ".json"}
LAA_AD = {1: b"lumen-aureum-gallery:", 2: b"lumen-aureum-files:"}
LAA_TITLE = {1: "Sealed photos", 2: "Sealed file"}
LAA_ROUNDS = 600000
B64U = re.compile(r"[A-Za-z0-9_-]+")
LINE = re.compile(r'<script id="(laa-[a-z0-9-]+)" type="application/(json|octet-stream)">([^<]*)</script>')

def laa_fingerprint(data):

    return hashlib.sha384(data).hexdigest()

def laa_norm(passphrase):

    s = unicodedata.normalize("NFKC", passphrase)
    s = re.sub("[\u200b\u200c\u200d\u2060\ufeff\u00ad]", "", s)
    s = re.sub("[\u0000-\u0020\u007f-\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+", " ", s)
    return s.strip(" ").lower()

def laa_key(passphrase, head):

    salt = base64.urlsafe_b64decode(head["salt"] + "=")
    return hashlib.pbkdf2_hmac("sha512", laa_norm(passphrase).encode("utf-8"),
                               salt + head["id"].encode("ascii"), LAA_ROUNDS, 32)

def _b64_strict(s):

    if len(s) % 4 or not re.fullmatch(r"[A-Za-z0-9+/]*={0,2}", s):
        raise FormatError("E_ENCODING", "block is not standard padded base64")
    raw = base64.b64decode(s, validate=True)
    if base64.b64encode(raw).decode() != s:
        raise FormatError("E_ENCODING", "block is not the canonical encoding")
    return raw

def laa_parse(data):

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise FormatError("E_FORMAT", "not UTF-8") from None
    at = text.find('<script id="laa-head"')
    if at < 0:
        raise FormatError("E_FORMAT", "no header line after the fixed page")
    page, lines = text[:at], text[at:].split("\n")
    if lines[-1] != "":
        raise FormatError("E_FORMAT", "the file does not end with the last photo's line")
    lines = lines[:-1]
    parsed = [LINE.fullmatch(ln) for ln in lines]
    if not parsed or not parsed[0] or parsed[0].group(1, 2) != ("laa-head", "json"):
        raise FormatError("E_FORMAT", "bad header line")
    head = json.loads(parsed[0].group(3), object_pairs_hook=lambda kv: (dict(kv), [k for k, _ in kv]))
    head, order = head

    if json.dumps(head, separators=(",", ":")) != parsed[0].group(3):
        raise FormatError("E_HEADER", "the header is not in its compact form")

    if order == LAA_HEAD_FIELDS:
        ints = [head[k] for k in ("laa", "part", "parts", "rounds", "count")]
        if any(type(x) is not int for x in ints) or head["laa"] != 1:
            raise FormatError("E_VERSION" if head["laa"] != 1 else "E_HEADER", "header values")
    elif order == LAA2_HEAD_FIELDS:
        if head["laa"] != 2 or head["kind"] != "files":
            raise FormatError("E_VERSION", "a version or kind this reader does not know")
        if any(type(head[k]) is not int for k in ("laa", "rounds", "count")):
            raise FormatError("E_HEADER", "header values")
    else:
        raise FormatError("E_HEADER", "header fields differ from the spec")
    if head["kdf"] != "pbkdf2-sha512" or head["rounds"] != LAA_ROUNDS:
        raise FormatError("E_KDF", "unknown key derivation")
    if head["laa"] == 1 and (not (1 <= head["part"] <= head["parts"] <= 9999) or not 1 <= head["count"] <= 9999999):
        raise FormatError("E_HEADER", "part, parts or count out of range")
    if head["laa"] == 2 and not 1 <= head["count"] <= 999:
        raise FormatError("E_HEADER", "count out of range")
    for k, n, size in (("id", 22, 16), ("salt", 43, 32)):
        if not (isinstance(head[k], str) and len(head[k]) == n and B64U.fullmatch(head[k])
                and len(base64.urlsafe_b64decode(head[k] + "==")) == size):
            raise FormatError("E_HEADER", f"{k} is not {n} base64url characters")
    if len(lines) != 2 + head["count"]:
        raise FormatError("E_FORMAT", f"{len(lines) - 1} blocks, the header says {head['count'] + 1}")
    blocks = []
    for k, m in enumerate(parsed[1:]):
        name = "laa-m" if k == 0 else f"laa-{k - 1}"
        if not m or m.group(1, 2) != (name, "octet-stream"):
            raise FormatError("E_FORMAT", f"expected block {name}")
        raw = _b64_strict(m.group(3))
        if len(raw) < 12 + 16 + 1:
            raise FormatError("E_SHORT", f"block {name} too short")
        blocks.append((name, raw))
    return page, head, blocks

def laa_whole(x):

    return type(x) is int and 1 <= x < 1 << 53

LAA_NAME_BAD = re.compile("[\x00-\x1f\x7f/\\\\\u200b-\u200f\u202a-\u202e\u2066-\u2069]")

def laa_name_ok(n):

    return isinstance(n, str) and 1 <= len(n) <= 255 and not LAA_NAME_BAD.search(n) and not n.startswith(".")

def _laa_manifest_json(raw):

    try:
        man = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise FormatError("E_MANIFEST", "the manifest is not JSON in UTF-8") from None
    if not isinstance(man, dict) or json.dumps(man, separators=(",", ":")).encode() != raw:
        raise FormatError("E_MANIFEST", "the manifest is not in its written form")
    return man

def _laa2_manifest(raw, head):

    man = _laa_manifest_json(raw)
    if (not isinstance(man, dict) or list(man) != LAA2_MANIFEST_FIELDS or not laa_whole(man["v"]) or man["v"] != 2 or man["kind"] != "files"
            or not isinstance(man["title"], str) or not isinstance(man["items"], list)
            or len(man["items"]) != head["count"]):
        raise FormatError("E_MANIFEST", "manifest does not match the header")
    for it in man["items"]:
        if (not isinstance(it, dict) or list(it) != LAA2_ITEM_FIELDS or it["t"] not in LAA2_TYPES
                or not laa_name_ok(it["n"]) or not it["n"].lower().endswith(LAA2_TYPES[it["t"]])
                or len(it["n"]) <= len(LAA2_TYPES[it["t"]]) or not laa_whole(it["s"])
                or not isinstance(it["sha"], str) or not re.fullmatch(r"[0-9a-f]{96}", it["sha"])):
            raise FormatError("E_MANIFEST", "an item's fields differ from the spec")
    if len({it["n"].lower() for it in man["items"]}) != len(man["items"]):
        raise FormatError("E_MANIFEST", "two names differ only by case")
    return man

def laa_open(data, passphrase=None, key=None):

    _, head, blocks = laa_parse(data)
    key = key or laa_key(passphrase, head)
    ad = LAA_AD[head["laa"]]

    def block(name, raw):
        return gcm_open(key, raw[:12], raw[12:], ad + name.encode())

    if head["laa"] == 2:
        man = _laa2_manifest(block(*blocks[0]), head)
        yield man
        for item, (name, raw) in zip(man["items"], blocks[1:]):
            got = block(name, raw)
            if len(got) != item["s"] or hashlib.sha384(got).hexdigest() != item["sha"]:
                raise FormatError("E_FILE", f"{name}: size or SHA-384 differs from the manifest")
            yield item, got
        return
    man = _laa_manifest_json(block(*blocks[0]))
    if (list(man) != ["v", "part", "parts", "set", "title", "items"]
            or not all(laa_whole(man[k]) for k in ("v", "part", "parts")) or man["v"] != 1
            or man["part"] != head["part"] or man["parts"] != head["parts"]
            or not isinstance(man["set"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{22}", man["set"])
            or not isinstance(man["title"], str) or not isinstance(man["items"], list)
            or len(man["items"]) != head["count"]):
        raise FormatError("E_MANIFEST", "manifest does not match the header")
    if any(not isinstance(it, dict) or list(it) != LAA_ITEM_FIELDS or not laa_name_ok(it["n"])
           or not all(laa_whole(it[k]) for k in ("s", "w", "h"))
           or not isinstance(it["sha"], str) or not re.fullmatch(r"[0-9a-f]{96}", it["sha"]) for it in man["items"]):
        raise FormatError("E_MANIFEST", "an item's fields differ from the spec")
    yield man
    for item, (name, raw) in zip(man["items"], blocks[1:]):
        photo = block(name, raw)
        if len(photo) != item["s"] or hashlib.sha384(photo).hexdigest() != item["sha"]:
            raise FormatError("E_PHOTO", f"{name}: size or SHA-384 differs from the manifest")
        yield item, photo

def laa_check(data, fingerprint=None):
    res = []
    if fingerprint is not None:
        want = re.sub(r"\s", "", fingerprint).lower()
        res.append(("fingerprint (SHA-384 of the whole file) matches the letter", laa_fingerprint(data) == want,
                    laa_fingerprint(data)))
    try:
        page, head, blocks = laa_parse(data)
    except (FormatError, ValueError) as e:
        return res + [("layout, header line and blocks", False, str(e))]
    res.append(("layout, header line and blocks", True, f"part {head['part']} of {head['parts']}, "
                f"{head['count']} photos" if head["laa"] == 1 else f"{head['count']} files to save"))
    res.append(("fixed page starts <!DOCTYPE html>", page.startswith("<!DOCTYPE html>"), ""))
    title = LAA_TITLE[head["laa"]]
    res.append((f"title is '{title}'", f"<title>{title}</title>" in page, ""))

    tag = f'<meta http-equiv="Content-Security-Policy" content="{LAA_CSP}">'
    res.append(("Content-Security-Policy meta tag, exactly the spec's policy", tag in page, ""))

    script_at = page.rfind("<script>")
    markup = page[:script_at] if script_at >= 0 else page
    res.append(("no HTML comment in the page", "<!--" not in page, ""))
    res.append(("one script, ending the page", script_at >= 0 and page.lower().count("<script") == 1
                and page.endswith("</script>\n"), ""))
    start = re.match(r"<!DOCTYPE html>\s*<html(?:\s[^<>]*)?>\s*<head>\s*(?:<meta (?:charset|name)=[^<>]*>\s*)*", markup)
    res.append(("the policy's tag in <head>, only <meta charset> and <meta name> before it, no other http-equiv",
                bool(start) and markup.startswith(tag, start.end()) and markup.lower().count("http-equiv") == 1, ""))
    loads = re.search(r"<(?:link|base|iframe|frame|object|embed|form|portal)\b", markup, re.I)
    urls = [next(g for g in m.groups() if g is not None).strip().lower() for m in re.finditer(
        r"[\s/\"'](?:src|href|action|formaction|srcset|poster|data|background|ping|xlink:href)\s*=\s*"
        r"(?:\"([^\"]*)\"|'([^']*)'|([^\s>]*))", markup, re.I)]
    res.append(("the markup loads nothing and points nowhere",
                not loads and all(u.startswith(("blob:", "data:", "#")) for u in urls), ""))
    return res

def report(results):
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name}{('  (' + detail + ')') if detail else ''}")
    print(f"Note: {NOT_AUTHENTICITY}.")
    return 0 if results and all(ok for _, ok, _ in results) else 1

def read_file(path):
    with open(path, "rb") as f:
        return f.read()

def run_perennis(a):
    size, file_id, key = a.size, a.file_id, None
    if a.mode != "check":
        if a.key_record:
            key, file_id, rec_size = lap_key_record(a.key_record, a.identity, a.age)
            size = rec_size if size is None else size
        elif a.key and a.file_id:
            key = parse_key_bytes(a.key, 32)
        else:
            raise SystemExit("perennis: give --key-record (with --identity), or --key and --file-id")
    if a.mode == "check":
        return report(lap_check(a.file, size))
    to_file = a.mode == "decode" and a.out not in (None, "-")
    out = None if a.mode == "verify" else (open(a.out, "xb") if to_file else sys.stdout.buffer)
    try:
        with open(a.file, "rb") as f:
            for pt in lap_plaintext(f, key, file_id, size):
                if out:
                    out.write(pt)
    except FormatError:
        if to_file:
            out.close()
            os.remove(a.out)
        raise
    if to_file:
        out.close()
    print(f"OK: every record authenticated ({a.mode})", file=sys.stderr)
    return 0

def run_signata(a):
    env = las_from_transport(a.file, a.purpose or "picks") if a.transport else read_file(a.file)
    kid = bytes.fromhex(a.kid) if a.kid else None
    if a.mode == "check":
        return report(las_check_report(env, a.purpose, a.link_id, kid))
    if not a.purpose:
        raise SystemExit("signata: give --purpose")
    keys = [k for p in a.studio_key for k in load_studio_keys(read_file(p).decode())]
    link_key = parse_key_bytes(a.link_key, 32) if a.link_key else None
    pt = las_open(env, a.purpose, a.link_id or "", link_key, keys, kid)
    if a.mode == "decode":
        write_out(a.out, pt)
    print(f"OK: envelope authenticated ({a.mode})", file=sys.stderr)
    return 0

LAA_SAVE_DROP = re.compile("[\\\\/:*?\"<>|\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f"
                           "\u2028-\u202e\u2060-\u2069\ufeff\ud800-\udfff]")
LAA_RESERVED = re.compile(r"(con|prn|aux|nul|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3]|conin\$|conout\$)", re.I)

def laa_save_name(n, i, end, used):

    n = LAA_SAVE_DROP.sub("", n if isinstance(n, str) else "").strip(" .")
    if end == ".jpg" and n.lower().endswith(".jpeg"):
        n, end = n[:-5], n[-5:]
    elif n.lower().endswith(end):
        n = n[:-len(end)]
    n = n.strip(" .")[:120 - len(end) - 8].encode("utf-8")[:200].decode("utf-8", "ignore").rstrip(" .")
    if not n:
        n = ("photo-%d" if end in (".jpg", ".jpeg") else "file-%d") % (i + 1)
    if LAA_RESERVED.fullmatch(n.split(".")[0].strip()):
        n = "_" + n
    out, k = n + end, 1
    while out.lower() in used:
        k += 1
        out = "%s (%d)%s" % (n, k, end)
    used.add(out.lower())
    return out

def run_absoluta(a):
    data = read_file(a.file)
    print(f"fingerprint: {' '.join(re.findall('.{8}', laa_fingerprint(data)))}", file=sys.stderr)
    if a.mode == "check":
        return report(laa_check(data, a.fingerprint))

    if a.fingerprint and laa_fingerprint(data) != re.sub(r"\s", "", a.fingerprint).lower():
        raise FormatError("E_FINGERPRINT", "STOP: the file is not the one the letter names")
    if a.passphrase_file:
        passphrase = read_file(a.passphrase_file).decode("utf-8")
    else:
        passphrase = getpass.getpass("Passphrase: ")
    it = laa_open(data, passphrase)
    man, used = next(it), set()
    files = man.get("kind") == "files"
    out_dir = a.out or ("absoluta-files" if files else "absoluta-photos")
    if a.mode == "decode":
        os.makedirs(out_dir, exist_ok=True)
    for i, (item, got) in enumerate(it):
        if a.mode != "decode":
            continue

        name = laa_save_name(item["n"], i, LAA2_TYPES[item["t"]] if files else ".jpg", used)
        dest = os.path.join(out_dir, name)
        if os.path.dirname(os.path.realpath(dest)) != os.path.realpath(out_dir):
            raise FormatError("E_NAME", "a name that would leave the output folder")
        write_out(dest, got)
    print(f"OK: manifest and {len(man['items'])} {'files' if files else 'photos'} authenticated, every SHA-384 matches "
          f"({a.mode})", file=sys.stderr)
    return 0

def main(argv=None):
    ap = argparse.ArgumentParser(description=DESCRIPTION, epilog=NOT_AUTHENTICITY)
    fmt = ap.add_subparsers(dest="format", required=True)

    p = fmt.add_parser("perennis", help="LAP1, files kept at rest (docs/perennis.md)")
    p.add_argument("mode", choices=["decode", "verify", "check"])
    p.add_argument("file")
    p.add_argument("--key-record", help="<file id>.key; opened with `age -d -i IDENTITY` (or already-opened JSON)")
    p.add_argument("--identity", help="age identity file (the master secret) for --key-record")
    p.add_argument("--age", default=os.environ.get("AGE", "age"), help="the age program (1.3.0 or later)")
    p.add_argument("--key", help="the file's 32-byte key, hex or base64 (instead of --key-record)")
    p.add_argument("--file-id", help="the file's file id, 32 lowercase hex")
    p.add_argument("--size", type=int, help="the recorded file size (checked against the plaintext)")
    p.add_argument("--out", help="output file (default stdout)")
    p.set_defaults(run=run_perennis)

    p = fmt.add_parser("signata", help="LAS2 / LAS1, small sealed messages (docs/signata.md)")
    p.add_argument("mode", choices=["decode", "verify", "check"])
    p.add_argument("file", help="a .las file (raw bytes), or with --transport the `d` string itself")
    p.add_argument("--transport", action="store_true", help="FILE is the base64url form field `d`")
    p.add_argument("--purpose", choices=sorted(LAS_PURPOSES))
    p.add_argument("--link-id", help="the link ID expected (empty for inquiry and plugin)")
    p.add_argument("--link-key", help="the 32-byte link key, hex or base64url (modes 01 and 03)")
    p.add_argument("--studio-key", action="append", default=[], help="file: studio private key (modes 02, 03)")
    p.add_argument("--kid", help="the key ID expected, 16 hex (optional)")
    p.add_argument("--out", help="output file (default stdout)")
    p.set_defaults(run=run_signata)

    p = fmt.add_parser("absoluta", help="LAA, one sealed HTML file opened offline (docs/absoluta.md)")
    p.add_argument("mode", choices=["decode", "verify", "check"])
    p.add_argument("file")
    p.add_argument("--passphrase-file", help="file holding the passphrase (else it is asked for)")
    p.add_argument("--fingerprint", help="the 96 hex printed on the letter (spaces allowed)")
    p.add_argument("--out", default=None, help="folder for the photos or files (decode; default absoluta-photos, or "
                                              "absoluta-files for a file of files to save)")
    p.set_defaults(run=run_absoluta)

    a = ap.parse_args(argv)
    try:
        return a.run(a)
    except (FormatError, ValueError, KeyError, OSError) as e:
        code = e.code if isinstance(e, FormatError) else type(e).__name__
        print(f"FAIL {code}: {e}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())

