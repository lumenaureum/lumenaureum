import argparse
import base64
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import plugin_catalog as PC
import plugin_install as P
import updates as U

IMAGE = "ghcr.io/lumenaureum/lumenaureum"
DIGEST_RE = U.DIGEST_RE

class Failed(Exception):
    pass

def images_ok(v):

    return U.images_ok(v)

def images(c):

    core = c.get("core")
    return core.get("images") if isinstance(core, dict) else None

def key_fingerprint():

    return hashlib.sha256(base64.b64decode(P.PLUGIN_SIGNING_KEY_MLDSA87)).hexdigest()

def download(url):
    if not url.lower().startswith("https://"):
        raise Failed(f"{url}: only https addresses")
    req = urllib.request.Request(url, headers={"User-Agent": "lumenaureum-verify-image"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            if not r.geturl().lower().startswith("https://"):
                raise Failed(f"{url} sent us to an address that isn't https")
            body = r.read(PC.MAX_CATALOG + 1)
    except OSError as e:
        raise Failed(f"{url}: could not download ({e})") from None
    if len(body) > PC.MAX_CATALOG:
        raise Failed(f"{url}: larger than a plugin list can be")
    return body

def checked(raw, where):

    try:
        c = PC.parse(raw)
        PC.verify(c)
    except PC.Refused as e:
        raise Failed(f"{where}: {e}") from None
    if images(c) is None:
        raise Failed(f"{where}: the list verified, but it names no image digests (the list 1.9.0 reads, and lists "
                     f"signed before 2.0, don't)")
    if not images_ok(images(c)):
        raise Failed(f"{where}: the list verified, but its images part is not in the expected form")
    return c

def load(source=None):

    if source:
        raw = download(source) if "://" in source else Path(source).read_bytes()
        return checked(raw, source), source
    problems = []
    for url in PC.CATALOG_URLS:
        try:
            return checked(download(url), url), url
        except Failed as e:
            problems.append(str(e))
    raise Failed("; ".join(problems))

def split_ref(ref):

    ref = ref.strip()
    name, _, digest = ref.rpartition("@") if "@" in ref else ("", "", ref)
    if not DIGEST_RE.fullmatch(digest):
        raise Failed(f"{ref}: give a digest (sha256: and 64 hex digits), alone or after @")
    tag = ""
    if name:
        last = name.rsplit("/", 1)[-1]
        if ":" in last:
            tag = last.rsplit(":", 1)[1]
            name = name[: -len(tag) - 1]
        if name != IMAGE:
            raise Failed(f"{name}: not {IMAGE}")
    return tag, digest

def find(images, digest):

    for e in images:
        if e["index"] == digest:
            return e["version"], "the multi-arch index"
        for plat, d in sorted(e["platforms"].items()):
            if d == digest:
                return e["version"], plat
    return None

def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="verify_image.py",
        description="Check a Lumen Aureum image digest against the signed plugin list (outside the app).")
    ap.add_argument("ref", nargs="?", help="sha256:<digest>, or ghcr.io/lumenaureum/lumenaureum[:<version>]@sha256:<digest>")
    ap.add_argument("--list", dest="source",
                    help="a downloaded catalog-2.json, or an https address (default: the app's two)")
    a = ap.parse_args(argv)
    try:
        tag, digest = split_ref(a.ref) if a.ref else ("", "")
        c, where = load(a.source)
    except Failed as e:
        print(f"NOT VERIFIED: {e}")
        return 2
    print(f"Signed plugin list from {where}: signature good (key SHA-256 {key_fingerprint()}), "
          f"serial {c['serial']}, issued {c['issued']}.")
    if not a.ref:
        for e in images(c):
            print(f"{e['version']}: {IMAGE}:{e['version']}@{e['index']}")
            for plat, d in sorted(e["platforms"].items()):
                print(f"    {plat}: {d}")
        return 0
    hit = find(images(c), digest)
    if not hit:
        print(f"NOT LISTED: {digest} is not an image this list signs. Do not run it.")
        return 1
    version, what = hit
    if tag and tag not in (version, version.split(".")[0]):
        print(f"MISMATCH: {digest} is {version} ({what}), not {tag}.")
        return 1
    core = c["core"]
    gone = next((w for w in core.get("withdrawn") or [] if w["version"] == version), None)
    if gone:
        print(f"WITHDRAWN: {digest} is Lumen Aureum {version}, {what}, and that version was withdrawn: {gone['why']} "
              f"Do not run it. The newest version is {core['version']}.")
        return 1
    print(f"MATCH: {digest} is Lumen Aureum {version}, {what}.")
    if PC.expired(c):
        print(f"NOTE: this list is out of date (it was good until {c['expires']}). A newer one may withdraw this version: "
              "get the newest list and check again.")
    if version != core["version"]:
        print(f"NOTE: this is not the newest version this list names; that is {core['version']}.")
    index = next(e["index"] for e in images(c) if e["version"] == version)
    print(f"Pin it in compose.yaml as:  image: {IMAGE}:{version}@{index}")
    return 0

if __name__ == "__main__":
    sys.exit(main())

