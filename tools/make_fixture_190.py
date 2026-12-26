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
SOURCE = REPO / "tests" / "fixtures" / "db-1.8.4"
FILES = ("crm.db", "keyring.json", "deletions.json", "doc-numbers.json", "ntfy.json")
DIRS = ("photos", "vault")
E = {"REMOTE_ADDR": "127.0.0.1"}
PASSWORD = "river stone lamp harbor tulip"
DAY = date(2026, 12, 11)
AGREEMENTS = (28, 16, 20)
RELEASES = (26, 27, 34)
EXPECTED = "documents-1.9.0.json"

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
    import auth
    from helpers import unlock_new_install
    unlock_new_install(A, password=PASSWORD)
    c = signed_in_client(A)
    c.get("/", environ_base=E)
    assert not auth.password_problem(PASSWORD)
    got = []
    real = A.html_pdf
    A.html_pdf = lambda html, name: (got.append(html), real(html, name))[1]
    printed = {}
    for sid in AGREEMENTS:
        got.clear()
        r = c.get(f"/session/{sid}/agreement.pdf", environ_base=E)
        assert r.status_code == 200, (sid, r.status_code, r.headers.get("Location"))
        printed[f"/session/{sid}/agreement.pdf"] = got[0]
    for did in RELEASES:
        got.clear()
        r = c.get(f"/doc/{did}/release.pdf", environ_base=E)
        assert r.status_code == 200, (did, r.status_code, r.headers.get("Location"))
        printed[f"/doc/{did}/release.pdf"] = got[0]
    A.html_pdf = real
    Path(work, EXPECTED).write_text(json.dumps(printed, indent=1, sort_keys=True) + "\n")
    con = A.connect()
    try:
        assert con.execute("SELECT value FROM settings WHERE key='app_version'").fetchone()[0] == "1.9.0"
        assert con.execute("PRAGMA user_version").fetchone()[0] == 13
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()

def main(argv):
    if argv[:1] == ["--inner"]:
        return inner(argv[1], argv[2])
    args = dict(zip(argv[::2], argv[1::2]))
    out = Path(args.get("--out", REPO / "tests" / "fixtures" / "db-1.9.0"))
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
            for name in FILES + (EXPECTED,):
                shutil.copyfile(Path(work, name), out / name)
                print("wrote", out / name)
            for name in DIRS:
                shutil.rmtree(out / name, ignore_errors=True)
                shutil.copytree(Path(work, name), out / name)
                print("wrote", out / name)
    finally:
        subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force", code], check=False)

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

