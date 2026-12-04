import hashlib
import io
import os
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agecrypt as AC

NAMES = ("age", "age-keygen", "LICENSE")

def fetch(dest=None, tries=3):
    dest = Path(dest or AC.cache_dir())
    arch = AC.arch()
    pins = AC.PINS.get(arch)
    if not pins:
        raise SystemExit(f"no pinned age build for this machine ({arch})")
    if AC.verified_dir(dest) and (dest / "LICENSE").exists():
        return dest
    url = AC.RELEASE_URL.format(v=AC.AGE_VERSION, arch=arch)
    last = None
    for n in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                blob = r.read()
            break
        except OSError as e:
            last = e
            time.sleep(2 + 3 * n)
    else:
        raise SystemExit(f"could not download {url}: {last}")
    got = hashlib.sha256(blob).hexdigest()
    if got != pins["tarball"]:
        raise SystemExit(f"REFUSED: {url} has SHA-256 {got}, pinned {pins['tarball']}")
    dest.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".age-", dir=dest))
    try:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
            for name in NAMES:
                m = tf.getmember(f"age/{name}")
                if not m.isfile():
                    raise SystemExit(f"REFUSED: age/{name} is not a file in the release")
                data = tf.extractfile(m).read()
                if hashlib.sha256(data).hexdigest() != pins[name]:
                    raise SystemExit(f"REFUSED: age/{name} in the release does not match its pin")
                p = stage / name
                p.write_bytes(data)
                os.chmod(p, 0o755 if name != "LICENSE" else 0o644)
        for name in NAMES:
            os.replace(stage / name, dest / name)
    finally:
        for f in stage.glob("*"):
            f.unlink()
        stage.rmdir()
    if not AC.verified_dir(dest):
        raise SystemExit("REFUSED: the age programs did not check out after writing")
    return dest

if __name__ == "__main__":
    print(fetch(sys.argv[1] if len(sys.argv) > 1 else None))

