import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "catalog-1.9.0"
FILES = ("plugin_catalog.py", "plugin_install.py", "updates.py")

_READ = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import plugin_install as P
if sys.argv[3]:
    P.PLUGIN_SIGNING_KEY_MLDSA87 = sys.argv[3]
import plugin_catalog as K
import updates as U
raw = open(sys.argv[2], "rb").read()
try:
    c = K.parse(raw)
    K.verify(c)
except P.Refused as e:
    print(json.dumps({"ok": False, "refused": str(e)}))
    sys.exit(0)
print(json.dumps({"ok": True, "serial": c["serial"], "plugins": [e["name"] for e in c["plugins"]],
                  "shown": [e["name"] for e in c["plugins"] if e["price"] == "free"],
                  "core": U.status(c.get("core"), c["issued"], "1.9.0"), "urls": list(K.CATALOG_URLS)}))
"""

def read_as_190(raw, pub=None):

    with tempfile.TemporaryDirectory(prefix="la-catalog-190-") as t:
        for name in FILES:
            shutil.copyfile(FIXTURE / f"{name}.txt", Path(t) / name)
        (Path(t) / "list.json").write_bytes(raw)
        r = subprocess.run([sys.executable, "-I", "-c", _READ, t, str(Path(t) / "list.json"), pub or ""],
                           capture_output=True, text=True, cwd=t, timeout=120)
    if r.returncode:
        raise AssertionError(f"1.9.0's code did not run: {r.stderr[-2000:]}")
    return json.loads(r.stdout)

