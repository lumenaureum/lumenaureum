import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "fixtures" / "age-classic"
PY = sys.executable

RELEASES = [
    ("1.0.0", "a0966c9492"), ("1.0.1", "af70748a36"), ("1.1.0", "a821c8fea2"), ("1.1.1", "9e0e799415"),
    ("1.2.0", "e37c6e6533"), ("1.3.0", "58a774b02a"), ("1.3.1", "40adae6896"), ("1.4.0", "c45ce75f82"),
    ("1.4.1", "879c2b0067"), ("1.5.0", "48507a618f"), ("1.5.1", "64ba584230"), ("1.5.2", "09fc583d94"),
    ("1.5.3", "16ff5cee0e"), ("1.5.4", "3a819a6490"), ("1.6.0", "8fbc440c1b"), ("1.6.1", "7845a69816"),
    ("1.6.2", "d81e0d9ee4"), ("1.6.3", "11be3ea9b3"), ("1.6.4", "4c45eeb5f9"), ("1.6.5", "821b9f4de5"),
    ("1.6.6", "4bf292a159"), ("1.6.7", "cebd625cd2"), ("1.7.0", "f58cac7fed"), ("1.8.0", "1f5f2defcf"),
    ("1.8.1", "056a993d45"), ("1.8.2", "3c5f2fade3"),
]
EDGES = {"1.0.0", "1.7.0", "1.8.2"}

DRIVER = r'''
import hashlib, io, json, os, sqlite3, sys
wt, folder, out, master_pub, edges = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] == "1"
sys.path.insert(0, wt)
os.chdir(wt)
from vault import keys, seal

con = sqlite3.connect(":memory:")
con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
keys.init(con)
keys.set_master_pub(con, master_pub)
spub = keys.session_pub(con, 7)
wrapped = con.execute("SELECT wrapped FROM vault_keys WHERE session_id=7").fetchone()[0]
open(os.path.join(out, "wrap.age"), "wb").write(__import__("base64").b64decode(wrapped))

class Tee:
    def __init__(self, r):
        self.r, self.h, self.n = r, hashlib.sha256(), 0
    def read(self, n=-1):
        b = self.r.read(n)
        self.h.update(b); self.n += len(b)
        return b
    def readinto(self, b):
        d = self.read(len(b)); b[:len(d)] = d; return len(d)

def sealed(reader, pub):
    t = Tee(reader)
    rf, th, box = seal.encrypt_reader(t, [keys.recipient(pub)])
    data = rf.read()
    th.join()
    if box.get("err"):
        raise box["err"]
    return data, t.h.hexdigest(), t.n

res = {"session_pub": spub}
for name, pub in (("backup", master_pub), ("archive", spub)):
    rf, th, box = seal.tar_reader([folder])
    data, sha, n = sealed(rf, pub)
    open(os.path.join(out, name + ".age"), "wb").write(data)
    res[name] = {"plain_sha256": sha, "plain_len": n}
if edges:
    for size in (0, 131072, 131073):
        plain = bytes(i % 251 for i in range(size))
        data, sha, n = sealed(io.BytesIO(plain), master_pub)
        open(os.path.join(out, f"chunk-{size}.age"), "wb").write(data)
        res[f"chunk-{size}"] = {"plain_sha256": sha, "plain_len": n}
print(json.dumps(res))
'''

def git(*a, cwd=ROOT):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout

def payload_folder(base):

    d = Path(base) / "data"
    d.mkdir()
    (d / "crm.db").write_bytes(bytes((i * 7) % 256 for i in range(3000)))
    (d / "keyring.json").write_text('{"v": 1, "note": "test fixture"}\n')
    for p in (d / "crm.db", d / "keyring.json", d):
        os.utime(p, (1767225600, 1767225600))
    return d

def main():
    sys.path.insert(0, str(ROOT))
    import agecrypt
    secret, pub = agecrypt.generate_classic()
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = {"about": (__doc__ or "Classic age files made by every release.").strip().splitlines()[0],
                "master_secret": secret, "master_pub": pub, "releases": {}}
    with tempfile.TemporaryDirectory() as tmp:
        folder = payload_folder(tmp)
        drv = Path(tmp) / "driver.py"
        drv.write_text(DRIVER)
        for version, commit in RELEASES:
            wt = Path(tmp) / f"wt-{version}"
            git("worktree", "add", "--detach", str(wt), commit)
            try:
                assert (wt / "VERSION").read_text().strip() == version, (version, commit)
                calls = sorted({ln.split(":", 2)[2].strip() for ln in git(
                    "grep", "-n", "pyrage" + r"\.encrypt\|passphrase\.encrypt", commit, "--", "*.py", ":!tests",
                    ":!tools").splitlines()})
                out = OUT / version
                out.mkdir(exist_ok=True)
                for old in out.glob("*.age"):
                    old.unlink()
                p = subprocess.run([PY, "-I", str(drv), str(wt), str(folder), str(out), pub,
                                    "1" if version in EDGES else "0"], capture_output=True, text=True)
                if p.returncode:
                    raise SystemExit(f"{version}: {p.stderr[-2000:]}")
                res = json.loads(p.stdout.strip().splitlines()[-1])
                res["commit"] = git("rev-parse", commit).strip()
                res["pyrage_writes"] = calls
                res["files"] = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(out.glob("*.age"))}
                manifest["releases"][version] = res
                print(version, "ok", ", ".join(res["files"]))
            finally:
                git("worktree", "remove", "--force", str(wt))
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")

if __name__ == "__main__":
    main()

