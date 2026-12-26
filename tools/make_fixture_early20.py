import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COMMIT = "6c25b964"
SOURCE = REPO / "tests" / "fixtures" / "db-1.9.0"
FILES = ("crm.db", "keyring.json", "deletions.json", "doc-numbers.json", "ntfy.json")
DIRS = ("photos", "vault")
E = {"REMOTE_ADDR": "127.0.0.1"}
PASSWORD = "river stone lamp harbor tulip"
DAY = date(2026, 12, 12)
SIGNED, DRAFT, SENT = 28, 16, 20
EXPECTED = ("documents-early.json", "early.json")

def inner(code, work):
    sys.path[:0] = [code, os.path.join(code, "tests")]
    from _pytest.monkeypatch import MonkeyPatch
    from clockpin import freeze_clock
    freeze_clock(MonkeyPatch(), on=DAY)
    Path(work, "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": os.path.join(work, "vault")}}))
    from vault import backup as B
    B.sealed_backup = lambda *a, **kw: None
    import flask
    from helpers import HttpsClient, signed_in_client, unlock_new_install
    flask.Flask.test_client_class = HttpsClient
    import app as A
    unlock_new_install(A, password=PASSWORD)
    c = signed_in_client(A)
    assert c.get("/", environ_base=E).status_code == 200

    def sql(q, args=()):
        con = A.connect()
        try:
            rows = con.execute(q, args).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    def post(url, **data):
        r = c.post(url, data=data, environ_base=E)
        assert r.status_code in (200, 302), (url, r.status_code)
        return r

    def new(kind, sid=None, **fields):
        r = post("/documents/new", kind=kind, **({"sid": sid} if sid else {}))
        m = re.search(r"/documents/(\d+)", r.headers.get("Location", ""))
        did = int(m[1]) if m else sql("SELECT MAX(id) FROM documents WHERE kind=?", (kind,))[0][0]
        if fields:
            post(f"/documents/{did}/save", **fields)
        return did

    def out(did, sign=True):
        if sign:
            post(f"/documents/{did}/studio-sign", studio_name="Avery Stone")
        post(f"/documents/{did}/sent")
        row = sql("SELECT kind, sent, studio_signed FROM documents WHERE id=?", (did,))[0]
        assert row[1] and bool(row[2]) == sign, (tuple(row), re.findall(r'<p class="[^"]*">[^<]{10,200}', c.get(f"/documents/{did}", environ_base=E).get_data(as_text=True))[:6])
        return did
    ids = {}
    with A.app.test_request_context():
        licensed = [s for (s,) in sql("""SELECT id FROM sessions WHERE event_id IS NULL AND stage NOT IN ('inquiry','quoted','lost')
                                         ORDER BY id""") if A.licensed(s)]
    ids["license"] = out(new("license", licensed[0]))
    vendor = dict(signer_name="Petal Hart", signer_email="petal@example.com", business="Hart Florals", web="1",
                  photos="all the photos from the session")
    ids["vendor"] = out(new("vendor", SIGNED, **vendor))
    ids["vendor_draft"] = new("vendor", SIGNED, **vendor)
    who = dict(signer_name="Ines Calder", signer_email="ines@example.com", role="second shooter", work="Spring weddings, 2027",
               pay="300", pay_per="per session", paid_when="within 14 days", files_days="3")
    ids["associate"] = out(new("associate", **who))
    ids["associate_draft"] = new("associate", **who)
    post("/settings/review/consent")
    ids["consent"] = out(new("consent", SIGNED, website="1", signer_name="Morgan Reed"), sign=False)
    ids["waiver"] = out(new("waiver", SIGNED, terrain="1", signer_name="Morgan Reed"), sign=False)
    ids["addendum"] = out(new("addendum", SIGNED, hours="1", price_change="-25"), sign=False)
    post(f"/session/{SENT}/docs/sent", kind="agreement")
    ids.update(signed_session=SIGNED, draft_session=DRAFT, sent_session=SENT)
    before = sql("SELECT MAX(id) FROM sessions")[0][0]
    hid = sql("SELECT household_id FROM sessions WHERE id=?", (DRAFT,))[0][0]
    post(f"/client/{hid}/new", type=sql("SELECT type FROM sessions WHERE id=?", (DRAFT,))[0][0])
    ids["made_session"] = sql("SELECT MAX(id) FROM sessions")[0][0]
    assert ids["made_session"] > before
    sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('site_state', 'up')")
    sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('business_address', '8 Heron Lane, Norfolk, VA 23510')")
    sql("DELETE FROM settings WHERE key='site_show_address'")
    assert not sql("SELECT 1 FROM settings WHERE key IN ('sids_before_20', 'wording_restored_2_0')")
    got, printed = [], {}
    real = A.html_pdf
    A.html_pdf = lambda html, name: (got.append(html), real(html, name))[1]
    urls = [f"/session/{s}/agreement.pdf" for s in (SIGNED, DRAFT, SENT)]
    urls += [f"/documents/{ids[k]}/document.pdf" for k in ("license", "vendor", "associate", "consent", "waiver", "addendum")]
    for url in urls:
        got.clear()
        r = c.get(url, environ_base=E)
        assert r.status_code == 200, (url, r.status_code)
        printed[url] = got[0]
    Path(work, EXPECTED[0]).write_text(json.dumps(printed, indent=1, sort_keys=True) + "\n")
    Path(work, EXPECTED[1]).write_text(json.dumps(ids, indent=1, sort_keys=True) + "\n")
    assert sql("SELECT value FROM settings WHERE key='app_version'")[0][0] == "1.9.0"
    assert sql("PRAGMA user_version")[0][0] == 14
    con = A.connect()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.close()

def main(argv):
    if argv[:1] == ["--inner"]:
        return inner(argv[1], argv[2])
    args = dict(zip(argv[::2], argv[1::2]))
    out = Path(args.get("--out", REPO / "tests" / "fixtures" / "db-2.0-early"))
    with tempfile.TemporaryDirectory() as code, tempfile.TemporaryDirectory() as work:
        tar = subprocess.run(["git", "-C", str(REPO), "archive", COMMIT], check=True, capture_output=True).stdout
        tarfile.open(fileobj=io.BytesIO(tar)).extractall(code, filter="data")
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
        for name in FILES + EXPECTED:
            shutil.copyfile(Path(work, name), out / name)
            print("wrote", out / name)
        for name in DIRS:
            shutil.rmtree(out / name, ignore_errors=True)
            shutil.copytree(Path(work, name), out / name)
            print("wrote", out / name)

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

