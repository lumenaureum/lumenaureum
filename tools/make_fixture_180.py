import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COMMIT = "1f5f2def"
SOURCE = REPO / "tests" / "fixtures" / "db-1.7.0"
FILES = ("crm.db", "keyring.json", "deletions.json", "doc-numbers.json", "ntfy.json")
DIRS = ("photos", "vault")
E = {"REMOTE_ADDR": "127.0.0.1"}
LEGACY_PASSWORD = "photo studio 19"

def jpeg(i):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (64 + i, 48), (30 * i % 255, 90, 160)).save(b, "JPEG")
    return b.getvalue()

def inner(code, work):

    sys.path[:0] = [code, os.path.join(code, "tests")]
    vault = os.path.join(work, "vault")
    os.makedirs(vault, exist_ok=True)
    Path(vault, ".vault-root").write_text("")
    Path(work, "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": vault}}))
    from vault import backup as B
    B.sealed_backup = lambda *a, **kw: None
    import flask
    from helpers import HttpsClient, signed_in_client
    flask.Flask.test_client_class = HttpsClient
    import app as A
    c = signed_in_client(A)
    c.get("/", environ_base=E)
    con = A.connect()
    try:
        assert con.execute("SELECT value FROM settings WHERE key='app_version'").fetchone()[0] == "1.8.0"
        hid = con.execute("INSERT INTO households (name) VALUES ('Pine Street Realty')").lastrowid
        sid = con.execute("INSERT INTO sessions (household_id, type, stage, shoot_date, title, sd_shipped) VALUES "
                          "(?, 'realestate', 'delivered', '2026-05-01', '418 Pine Street', ?)",
                          (hid, (date.today() - timedelta(days=30)).isoformat())).lastrowid
        con.commit()
    finally:
        con.close()
    for i in range(1, 4):
        data, name = jpeg(i), f"DSC_{i:04d}.jpg"
        st = c.get(f"/session/{sid}/photos/status?kind=export&size={len(data)}", headers={"X-File-Name": name}, environ_base=E)
        assert st.status_code == 200, st.get_data(as_text=True)
        r = c.post(f"/session/{sid}/photos/upload?kind=export&size={len(data)}&offset=0", data=data,
                   headers={"X-File-Name": name}, environ_base=E)
        assert r.status_code == 200 and r.get_json().get("done"), r.get_data(as_text=True)

    def wait():
        for t in [t for t in threading.enumerate() if t.name == f"gallery-{sid}"]:
            t.join(timeout=90)
        return c.get(f"/session/{sid}/gallery/status", environ_base=E).get_json()
    c.post(f"/session/{sid}/gallery/build", data={"from": "uploads"}, environ_base=E)
    assert wait()["state"] == "done"
    con = A.connect()
    try:
        con.execute("UPDATE sessions SET gallery_codeword='heron maple tide', stage='closed' WHERE id=?", (sid,))
        con.execute("UPDATE galleries SET upload_state='removed', removed_at=?, cw_redo=1 WHERE session_id=?",
                    (date.today().isoformat(), sid))
        con.commit()
    finally:
        con.close()

    c.post(f"/session/{sid}/seal", environ_base=E)
    con = A.connect()
    try:
        states = set()
        for _ in range(200):
            states = {r[0] for r in con.execute("SELECT state FROM photo_files WHERE session_id=?", (sid,))}
            if states == {"sealed"}:
                break
            time.sleep(0.1)
        assert states == {"sealed"}, states
        assert con.execute("SELECT upload_state FROM galleries WHERE session_id=?", (sid,)).fetchone()[0] == "removed"
        assert con.execute("SELECT sealed_at FROM retention WHERE session_id=?", (sid,)).fetchone()[0]
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()
    import auth
    import datakey
    assert auth.password_problem(LEGACY_PASSWORD)
    datakey.rewrap_password(LEGACY_PASSWORD)
    print("session", sid, "household", hid)

def main(argv):
    if argv[:1] == ["--inner"]:
        return inner(argv[1], argv[2])
    args = dict(zip(argv[::2], argv[1::2]))
    out = Path(args.get("--out", REPO / "tests" / "fixtures" / "db-1.8.0"))
    code = tempfile.mkdtemp(prefix="lumenaureum-180-")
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
            env.pop("CRM_PHOTO_FOLDERS", None)
            subprocess.run([sys.executable, __file__, "--inner", code, work], check=True, env=env, cwd=work)
            out.mkdir(parents=True, exist_ok=True)
            for name in FILES:
                shutil.copyfile(Path(work, name), out / name)
                print("wrote", out / name)
            for name in DIRS:
                if Path(work, name).is_dir():
                    shutil.rmtree(out / name, ignore_errors=True)
                    shutil.copytree(Path(work, name), out / name)
                    print("wrote", out / name)
    finally:
        subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force", code], check=False)

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

