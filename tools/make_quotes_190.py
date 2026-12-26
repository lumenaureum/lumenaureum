import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COMMIT = "bd67a3c4"
SOURCE = REPO / "tests" / "fixtures" / "db-1.9.0"
FILES = ("crm.db", "keyring.json", "deletions.json", "doc-numbers.json", "ntfy.json")
DIRS = ("photos", "vault")
E = {"REMOTE_ADDR": "127.0.0.1"}
PASSWORD = "river stone lamp harbor tulip"
DAY = date(2026, 12, 11)
EXPECTED = "quotes-1.9.0.json"

def inner(code, work):

    sys.path[:0] = [code, os.path.join(code, "tests")]
    from _pytest.monkeypatch import MonkeyPatch
    from clockpin import freeze_clock
    freeze_clock(MonkeyPatch(), on=DAY)
    vault = os.path.join(work, "vault")
    Path(work, "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": vault}}))
    from vault import backup as B
    B.sealed_backup = lambda *a, **kw: None
    import flask
    from helpers import HttpsClient, signed_in_client
    flask.Flask.test_client_class = HttpsClient
    import app as A
    from helpers import unlock_new_install
    unlock_new_install(A, password=PASSWORD)
    c = signed_in_client(A)
    c.get("/", environ_base=E)
    got = []
    real = A.html_pdf
    A.html_pdf = lambda html, name: (got.append((html, name)), real(html, name))[1]
    printed = {}
    con = A.connect()
    try:
        vids = [r[0] for r in con.execute("SELECT id FROM quote_versions ORDER BY id").fetchall()]
    finally:
        con.close()
    assert vids, "the fixture has no numbered quote"
    for vid in vids:
        got.clear()
        url = f"/quote/{vid}.pdf"
        r = c.get(url, environ_base=E)
        assert r.status_code == 200, (vid, r.status_code, r.headers.get("Location"))
        printed[url] = dict(html=got[0][0], name=got[0][1])
    A.html_pdf = real
    Path(work, EXPECTED).write_text(json.dumps(printed, indent=1, sort_keys=True) + "\n")

def main(argv):
    if argv[:1] == ["--inner"]:
        return inner(argv[1], argv[2])
    args = dict(zip(argv[::2], argv[1::2]))
    out = Path(args.get("--out", SOURCE))
    code = tempfile.mkdtemp(prefix="lumenaureum-190-")
    os.rmdir(code)
    subprocess.run(["git", "-C", str(REPO), "worktree", "add", "--detach", code, COMMIT], check=True)
    try:
        with tempfile.TemporaryDirectory() as work:
            for name in FILES:
                shutil.copyfile(SOURCE / name, Path(work, name))
            for name in DIRS:
                shutil.copytree(SOURCE / name, Path(work, name))
            env = dict(os.environ, CRM_TESTING="1", CRM_DB=os.path.join(work, "crm.db"),
                       CRM_STORAGE_CFG=os.path.join(work, "storage.json"), CRM_PHOTOS_ROOT=os.path.join(work, "photos"),
                       CRM_GALLERY_ROOT=os.path.join(work, "galleries"))
            env.pop("CRM_KEYRING", None)
            env.pop("CRM_PHOTO_FOLDERS", None)
            subprocess.run([sys.executable, __file__, "--inner", code, work], check=True, env=env, cwd=work)
            out.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(work, EXPECTED), out / EXPECTED)
            print("wrote", out / EXPECTED)
    finally:
        subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force", code], check=False)

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

