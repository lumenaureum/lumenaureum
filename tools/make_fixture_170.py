import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COMMIT = "f58cac7f"
SOURCE = REPO / "tests" / "fixtures" / "db-1.6.7"
FILES = ("crm.db", "keyring.json", "deletions.json", "doc-numbers.json", "ntfy.json")

def inner(code, work):

    sys.path[:0] = [code, os.path.join(code, "tests")]
    Path(work, "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": os.path.join(work, "vault")}}))
    from vault import backup as B
    B.sealed_backup = lambda *a, **kw: None
    import flask
    from helpers import HttpsClient, signed_in_client
    flask.Flask.test_client_class = HttpsClient
    import app as A
    c = signed_in_client(A)
    c.get("/", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    con = A.connect()
    try:
        assert con.execute("PRAGMA user_version").fetchone()[0] == 11
        assert con.execute("SELECT value FROM settings WHERE key='app_version'").fetchone()[0] == "1.7.0"
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()

def main(argv):
    if argv[:1] == ["--inner"]:
        return inner(argv[1], argv[2])
    args = dict(zip(argv[::2], argv[1::2]))
    out = Path(args.get("--out", REPO / "tests" / "fixtures" / "db-1.7.0"))
    code = tempfile.mkdtemp(prefix="lumenaureum-170-")
    os.rmdir(code)
    subprocess.run(["git", "-C", str(REPO), "worktree", "add", "--detach", code, COMMIT], check=True)
    try:
        with tempfile.TemporaryDirectory() as work:
            for name in FILES:
                shutil.copyfile(SOURCE / name, Path(work, name))
            env = dict(os.environ, CRM_TESTING="1", CRM_DB=os.path.join(work, "crm.db"),
                       CRM_STORAGE_CFG=os.path.join(work, "storage.json"), CRM_PHOTOS_ROOT=os.path.join(work, "photos"),
                       CRM_GALLERY_ROOT=os.path.join(work, "galleries"))
            env.pop("CRM_KEYRING", None)
            subprocess.run([sys.executable, __file__, "--inner", code, work], check=True, env=env, cwd=work)
            out.mkdir(parents=True, exist_ok=True)
            for name in FILES:
                shutil.copyfile(Path(work, name), out / name)
                print("wrote", out / name)
    finally:
        subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force", code], check=False)

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

