import hashlib
import os
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

VERSION = "3.5.9"
SHA256 = "603f5602e2eef00d77fbd429d34dcd5822bb301757a1bc9cdb24c670f1eb859a"
URL = f"https://github.com/openssl/openssl/releases/download/openssl-{VERSION}/openssl-{VERSION}.tar.gz"
WRAPPER = "python3-with-openssl-3.5"

def download(tries=3):
    last = None
    for n in range(tries):
        try:
            with urllib.request.urlopen(URL, timeout=120) as r:
                blob = r.read()
            break
        except OSError as e:
            last = e
            time.sleep(2 + 3 * n)
    else:
        raise SystemExit(f"could not download {URL}: {last}")
    got = hashlib.sha256(blob).hexdigest()
    if got != SHA256:
        raise SystemExit(f"REFUSED: {URL} has SHA-256 {got}, pinned {SHA256}")
    return blob

def built(dest):
    try:
        out = subprocess.run([str(dest / "bin" / "openssl"), "version"], capture_output=True, text=True).stdout
    except OSError:
        return False
    return out.startswith(f"OpenSSL {VERSION} ")

def build(dest):
    work = Path(tempfile.mkdtemp(prefix="openssl-"))
    try:
        tgz = work / "openssl.tar.gz"
        tgz.write_bytes(download())
        with tarfile.open(tgz) as tf:
            tf.extractall(work, filter="data")
        src = work / f"openssl-{VERSION}"
        quiet = dict(cwd=src, check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["./Configure", f"--prefix={dest}", "--libdir=lib", f"--openssldir={dest / 'ssl'}", "no-docs",
                        "no-tests", f"-Wl,-rpath,{dest / 'lib'}"], **quiet)
        subprocess.run(["make", f"-j{os.cpu_count() or 2}"], **quiet)
        subprocess.run(["make", "install_sw", "install_ssldirs"], **quiet)
    finally:
        shutil.rmtree(work, ignore_errors=True)

def main(dest, python):
    dest = Path(dest).resolve()
    python = shutil.which(python) or python
    if not built(dest):
        build(dest)
    if not built(dest):
        raise SystemExit(f"REFUSED: {dest / 'bin' / 'openssl'} is not OpenSSL {VERSION} after the build")
    w = dest / "bin" / WRAPPER
    w.write_text(f'#!/bin/sh\nLD_LIBRARY_PATH="{dest / "lib"}${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}" exec "{python}" "$@"\n')
    os.chmod(w, 0o755)
    r = subprocess.run([str(w), "-I", "-c", "import ssl; print(ssl.OPENSSL_VERSION_INFO >= (3, 5), ssl.OPENSSL_VERSION)"],
                       capture_output=True, text=True)
    if not r.stdout.startswith("True "):
        raise SystemExit(f"REFUSED: {w} does not load OpenSSL 3.5: {r.stdout}{r.stderr}")
    print(subprocess.run([str(dest / "bin" / "openssl"), "version"], capture_output=True, text=True).stdout.strip())
    print(f"{WRAPPER}: {r.stdout.split(' ', 1)[1].strip()} (under {python}; this Python: {ssl.OPENSSL_VERSION})")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: python tools/ci_openssl35.py <folder> [<python>]")
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else sys.executable)

