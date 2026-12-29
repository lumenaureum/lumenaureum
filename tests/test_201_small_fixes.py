import html
import json
import re

import pytest

from test_drop_whole import calm_day, env
from test_photos_never_lost import studio
from test_restore_check_edges import st
from test_settings_io import E, install, upload

PAY = {"payment_link": "https://pay.example/the-studio", "bank_details": "Studio Bank 1111", "pay_details": "Check to the studio",
       "business_email": "studio@example.com"}

def set_(A, **kv):
    con = A.connect()
    for k, v in kv.items():
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (k, v))
    con.commit()
    con.close()

def history(A):
    con = A.connect()
    try:
        return [r[0] for r in con.execute("SELECT action FROM audit ORDER BY id")]
    finally:
        con.close()

def told(c):
    page = c.get("/settings", environ_base=E).get_data(as_text=True)
    return [html.unescape(m) for m in re.findall(r'<div class="err" style="color:var\(--warn\)">(.*?)</div>', page)]

def file(**settings):
    return {"lumen_aureum_settings": 1, "settings": settings}

def test_a_settings_file_names_each_payment_detail_it_changed(tmp_path, monkeypatch):
    A, c = install(tmp_path, "one", monkeypatch)
    set_(A, **PAY)
    upload(c, file(payment_link="https://pay.example/else", bank_details="Other Bank 9999", pay_details="", business_email="else@example.net",
                   quote_term_days="30"))
    said = told(c)
    assert len(said) == 4 and "https://pay.example/else" in said[0] and "else@example.net" in said[3]
    assert "bank details" in said[1] and "9999" not in said[1]
    assert said[2] == "This file removed your payment instructions."
    line = "A settings file changed the payment link, bank details, payment instructions, and business email"
    assert line in history(A)

def test_a_file_that_changes_none_of_them_says_nothing(tmp_path, monkeypatch):
    A, c = install(tmp_path, "one", monkeypatch)
    set_(A, **PAY)
    upload(c, file(quote_term_days="30", **PAY))
    assert told(c) == [] and not [h for h in history(A) if h.startswith("A settings file changed")]

def test_a_link_on_another_site_downloads_no_originals(studio):
    A, c, tmp = studio
    r = c.get("/session/1/originals.zip", environ_base=E, headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"})
    assert r.status_code == 403 and not [h for h in history(A) if h.startswith("Downloaded")]
    assert c.get("/session/1/originals.zip", environ_base=E).status_code == 200

@pytest.mark.parametrize("zero", ["\u0660", "\u06f0", "\u0966"], ids=["Arabic", "Persian", "Hindi"])
def test_a_code_in_the_keyboards_own_digits_is_the_same_code(zero):
    import auth
    secret, at = "JBSWY3DPEHPK3PXP", 1_800_000_000
    code = auth.totp(secret, at)
    typed = "".join(chr(ord(zero) + int(d)) for d in code)
    step = auth.totp_ok(secret, typed, at=at)
    assert step == at // 30 and auth.totp_just_used(secret, typed, step, at=at)
    wrong = "".join(chr(ord(zero) + (int(d) + 1) % 10) for d in code)
    assert auth.totp_ok(secret, wrong, at=at) is None
    assert auth.totp_ok(secret, "\u00b2" * 6, at=at) is None

def test_a_recovery_code_with_another_letter_is_a_wrong_code(tmp_path, monkeypatch):
    A, _c = install(tmp_path, "one", monkeypatch)
    import netsec
    monkeypatch.setitem(netsec.RECOVERY, "code", "ABCD-EF01-2345")
    monkeypatch.setitem(netsec.RECOVERY, "at", __import__("time").time())
    assert netsec.recovery_ok("\u00c0BCD-EF01-2345") is False and netsec.recovery_ok("abcd-ef01-2345") is True
    r = A.app.test_client().post("/unlock/master", data={"code": "\u00c0BCD-EF01-2345", "secret": "x", "password": "p", "password2": "p"},
                                 environ_base=E)
    assert r.status_code == 200

def test_a_file_in_a_backup_folder_has_its_name_on_the_disk_before_anyone_goes_on(tmp_path, monkeypatch):
    import io
    import os
    from vault import backends as B
    bk = B.LocalBackend.init_root(str(tmp_path / "v"))
    real, synced = os.fsync, []
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(os.path.realpath(f"/proc/self/fd/{fd}")), real(fd))[1])
    bk.put_stream("p/12/aa.lap", io.BytesIO(b"x" * 5000))
    root = os.path.realpath(bk.root)
    assert synced[1:] == [root + "/p/12", root + "/p", root]
    synced.clear()
    bk.put_stream("p/12/bb.lap", io.BytesIO(b"y" * 5000))
    assert synced[1:] == [root + "/p/12"]

def test_a_purge_noted_nowhere_on_a_full_disk_is_noted_when_there_is_room(st, monkeypatch):

    import errno
    A = st.A
    real, full = A._write_plain, [True]

    def write(path, text):
        if full[0] and path == A.DELETIONS_JSON:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(path, text)
    monkeypatch.setattr(A, "_write_plain", write)
    hid, created = st.sql("SELECT id, created FROM households WHERE name='Client A'")[0]
    with A.app.test_request_context():
        A._delete_client_records(hid, created, [])
    due = lambda: json.loads(st.sql("SELECT value FROM settings WHERE key='deletions_due'")[0][0])
    assert not st.sql("SELECT 1 FROM households WHERE id=?", hid) and not A.DELETIONS_JSON.exists()
    assert due() == [["client", hid, created]]
    full[0] = False
    with A.app.app_context():
        A.record_due_deletions()
    assert [(e["id"], e["created"]) for e in json.loads(A.DELETIONS_JSON.read_text())] == [(hid, created)] and due() == []
    st.check(st.name)
    st.R.apply(st.tok, A.connect, lambda: None)
    st.dk.set_unlocked(st.dk.unwrap_master(st.secret))
    A._unlocked_once.clear()
    A.on_unlock()
    assert st.sql("SELECT name FROM households") == []

def test_a_rotation_that_fails_part_way_leaves_nothing_behind(studio, monkeypatch):
    import contextlib
    import errno
    import datakey
    import photostore
    import rotate
    from helpers import TEST_PASSWORD
    A, c, tmp = studio
    monkeypatch.setattr(rotate, "app_running", lambda: False)
    monkeypatch.setattr(rotate, "hold_exclusive", contextlib.nullcontext)
    real, n, old = photostore.rekey, [], datakey.dk()

    def full(row, dst, new_key=None):
        n.append(1)
        if len(n) == 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(row, dst, new_key)
    monkeypatch.setattr(photostore, "rekey", full)
    left = photostore.ROOT / "ab" / ("ab" * 16 + ".lap.rot")
    left.parent.mkdir(parents=True, exist_ok=True)
    left.write_bytes(b"x")
    with pytest.raises(OSError, match="No space"):
        rotate.rotate(old, TEST_PASSWORD)
    assert not rotate.pending() and not list(tmp.rglob("*.rot*")) and not list(photostore.ROOT.rglob("*.rot"))
    assert datakey.unwrap_password(TEST_PASSWORD) == old
    monkeypatch.setattr(photostore, "rekey", real)
    rotate.rotate(old, TEST_PASSWORD)
    assert datakey.unwrap_password(TEST_PASSWORD) != old and not list(photostore.ROOT.rglob("*.rot"))

