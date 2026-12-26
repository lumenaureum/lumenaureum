import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one

FORM = {"what": "payment", "kind": "other", "amount": "60", "method": "cash"}
BROWSER = {"Accept": "text/html,application/xhtml+xml", "Sec-Fetch-Site": "same-origin", "Referer": "https://localhost/c/1"}

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def fail_saves(monkeypatch, A, times=1):

    import db
    left = {"n": 0}

    class Full(db._TestConnection):
        def commit(self):
            if left["n"] and self.in_transaction:
                left["n"] -= 1
                db.sqlite3.Connection.rollback(self)
                self.undone = db.sqlite3.OperationalError("database or disk is full")
                raise self.undone
            super().commit()
    monkeypatch.setattr(db, "_TestConnection", Full)
    left["n"] = times
    return left

def paid(A):
    return one(A, "SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM payments")

def booked(A):
    return new_session(A, "family", "booked", shoot_date=day(14))

def test_a_payment_the_disk_had_no_room_for_is_not_called_recorded(studio, monkeypatch):
    A, c = studio
    sid = booked(A)
    left = fail_saves(monkeypatch, A)
    r = c.post(f"/session/{sid}/money", data=dict(FORM, received=day(0)), environ_base=E, headers=BROWSER)
    assert left["n"] == 0
    assert paid(A)[0] == 0
    with c.session_transaction() as s:
        said, refill = s.get("notice") or "", s.get("refill")
    assert "Recorded" not in said and "is full" in said and "nothing was saved" in said
    assert r.status_code == 302 and r.headers["Location"].endswith("/c/1") and refill == f"/session/{sid}/money"
    page = c.get("/c/1", environ_base=E).get_data(as_text=True)
    assert "nothing was saved" in page and f'data-refill="/session/{sid}/money"' in page
    c.post(f"/session/{sid}/money", data=dict(FORM, received=day(0)), environ_base=E, headers=BROWSER)
    assert tuple(paid(A)) == (1, 60.0)

def test_a_script_gets_an_error_and_the_reason(studio, monkeypatch):
    A, c = studio
    sid = booked(A)
    fail_saves(monkeypatch, A)
    r = c.post(f"/session/{sid}/money", data=dict(FORM, received=day(0)), environ_base=E)
    assert r.status_code == 507 and "nothing was saved" in r.get_data(as_text=True) and paid(A)[0] == 0
    with c.session_transaction() as s:
        assert not s.get("notice")

def test_a_write_that_fails_part_way_undoes_the_save_even_when_caught(studio, monkeypatch):

    A, c = studio
    sid = booked(A)
    real, seen = A.audit, []

    def audit(*a, **kw):
        if seen:
            return real(*a, **kw)
        seen.append(1)
        con = A.db()
        n = con.execute("PRAGMA page_count").fetchone()[0]
        con.execute(f"PRAGMA max_page_count = {n}")
        try:
            con.execute("INSERT INTO settings (key, value) VALUES ('big', zeroblob(9000000))")
        finally:
            con.execute("PRAGMA max_page_count = 1000000")
    monkeypatch.setattr(A, "audit", audit)
    r = c.post(f"/session/{sid}/money", data=dict(FORM, received=day(0)), environ_base=E, headers=BROWSER)
    assert seen and r.status_code == 302 and paid(A)[0] == 0
    with c.session_transaction() as s:
        assert "nothing was saved" in s["notice"] and "Recorded" not in s["notice"]

def test_a_connection_remembers_a_change_sqlite_undid(studio):

    A, _c = studio
    con = A.connect()
    put = "INSERT INTO settings (key, value) VALUES (?, ?)"
    con.execute(put, ("first", "1"))
    con.execute(f"PRAGMA max_page_count = {con.execute('PRAGMA page_count').fetchone()[0]}")
    with pytest.raises(A.sqlite3.Error, match="full"):
        con.execute("INSERT INTO settings (key, value) VALUES ('big', zeroblob(9000000))")
    con.execute("PRAGMA max_page_count = 1000000")
    con.execute(put, ("last", "1"))
    with pytest.raises(A.sqlite3.Error, match="full"):
        con.commit()
    con.rollback()
    con.execute(put, ("after", "1"))
    con.commit()
    con.close()
    assert [r_[0] for r_ in A.connect().execute("SELECT key FROM settings WHERE key IN ('first','last','after','big')")] == ["after"]

def test_disk_io_error_on_an_empty_disk_is_a_full_disk(studio, monkeypatch):
    A, _c = studio
    e = A.sqlite3.OperationalError("disk I/O error")
    assert not A.disk_full(e)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10 ** 9, 10 ** 9, 0))
    assert A.disk_full(e)

SMALL = r'''
import os, pathlib, sys
sys.path[:0] = [sys.argv[2], sys.argv[2] + "/tests"]
import pytest, _pytest.monkeypatch
import conftest
from journey_env import E, day, make_studio, new_session, one
d = pathlib.Path(sys.argv[1])
A, c = make_studio(d, _pytest.monkeypatch.MonkeyPatch())
sid = new_session(A, "family", "booked", shoot_date=day(14))
form = dict(what="payment", kind="other", amount="60", method="cash", received=day(0))
head = {"Accept": "text/html", "Sec-Fetch-Site": "same-origin", "Referer": "https://localhost/c/1"}
n = lambda: one(A, "SELECT COUNT(*) FROM payments")[0]
keep = A.connect(); keep.execute("SELECT 1 FROM settings").fetchone()
lies = refused = 0
for kb in (64, 56, 48, 40, 32, 24, 16, 8):
    was = n()
    with open(d / "pad", "wb") as f:
        fv = os.statvfs(d)
        f.write(b"x" * max(0, fv.f_bavail * fv.f_frsize - kb * 1024))
    r = c.post(f"/session/{sid}/money", data=form, environ_base=E, headers=head)
    with c.session_transaction() as s:
        said = (s.pop("notice", "") or "") + (r.get_data(as_text=True) if r.status_code >= 400 else "")
    os.remove(d / "pad")
    kept = n() - was
    print("RESULT", kb, "kept" if kept else "lost", r.status_code, said[:90].replace("\n", " "))
    lies += ("Recorded" in said) != bool(kept)
    refused += not kept and "is full" in said
keep.close()
with open(d / "pad", "wb") as f:
    try:
        while True:
            f.write(b"x" * 4096); f.flush()
    except OSError:
        pass
r = c.get("/", environ_base=E)
print("EMPTY", r.status_code, "is full" in r.get_data(as_text=True))
p = __import__("subprocess").run([sys.executable, "-c", "import sys; sys.path[:0] = sys.argv[1:]; import conftest, app; "
    "r = app.app.test_client().get('/login', environ_base={'REMOTE_ADDR': '127.0.0.1'}); print('START', r.status_code)",
    sys.argv[2], sys.argv[2] + "/tests"], capture_output=True, text=True, cwd=sys.argv[2])
print("START" if "START 200" in p.stdout else "NOSTART", p.stdout[-200:], p.stderr[-1500:])
print("LIES", lies, "REFUSED", refused)
'''

def test_payments_on_a_real_small_disk(tmp_path):

    if not shutil.which("unshare") or subprocess.run(
            ["unshare", "-Urm", "setpriv", "--bounding-set=-all", "true"], capture_output=True).returncode:
        pytest.skip("this machine can't mount a small file system without root")
    (tmp_path / "small").mkdir()
    (tmp_path / "s.py").write_text(SMALL)
    p = subprocess.run(["unshare", "-Urm", "sh", "-c", 'mount -t tmpfs -o size=60m none "$1" && '
                        'exec setpriv --bounding-set=-all --inh-caps=-all --no-new-privs "$2" "$3" "$1" "$4"', "sh",
                        str(tmp_path / "small"), sys.executable, str(tmp_path / "s.py"), ROOT],

                       env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), capture_output=True, text=True, timeout=600)
    out = [l_ for l_ in p.stdout.splitlines() if l_.startswith(("RESULT", "LIES", "EMPTY"))]
    assert out and out[-1].startswith("LIES 0 "), "\n".join(out) + p.stderr[-3000:]
    assert int(out[-1].split()[-1]) > 0, "\n".join(out)
    assert "EMPTY 507 True" in out, "\n".join(out)
    assert "START 200" in p.stdout, p.stdout[-3000:]

def test_a_job_that_ran_out_of_room_names_the_disk(studio):
    A, _c = studio
    import jobs

    def work(job):
        raise OSError(28, "No space left on device")
    with A.app.app_context():
        jobs.start(A.app, "t-full", "Making a gallery", work)
    said = jobs.JOBS.pop("t-full")["message"]
    assert "is full, so this wasn't finished." in said and "Errno" not in said and "data folder" in said

