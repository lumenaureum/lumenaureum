import html
import io
import os
import re
import sys
from collections import namedtuple

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import TEST_PASSWORD
from test_pq_upgrade import E, assert_all_on_new, old, page, upgrade_via_page

Usage = namedtuple("Usage", "total used free")
SIZE = re.compile(r"\d+(\.\d)? (bytes|KB|MB|GB|TB)")

def _free(n):
    return lambda path: Usage(10 ** 13, 10 ** 13 - n, n)

def _blocked(c, tmp, store, old_secret):

    import pqupgrade
    os.rename(store, tmp / "store-gone")
    c.post("/security/master-upgrade", data={"act": "check", "old": old_secret, "password": TEST_PASSWORD},
           environ_base=E)
    assert pqupgrade.BLOCKED and not pqupgrade.under_way()

def test_classic_sealing_is_refused_while_the_upgrade_is_not_done(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import datakey
    import pqupgrade
    from vault import keys as K
    assert pqupgrade.needed() and not datakey.is_pq()
    assert AC.classical_refused()
    con = A.connect()
    try:
        mp = K.master_pub(con)
    finally:
        con.close()
    with pytest.raises(AC.ClassicalRefused):
        AC.encrypt(b"x", [mp])
    with AC.classic_allowed():
        assert AC.decrypt(AC.encrypt(b"x", [mp]), [old_secret]) == b"x"

def test_a_blocked_upgrade_refuses_classic_sealing(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import photostore
    from vault import keys as K
    _blocked(c, tmp, store, old_secret)
    assert AC.classical_refused()
    con = A.connect()
    try:
        mp = K.master_pub(con)
        with pytest.raises(AC.ClassicalRefused):
            photostore.start(con, 2, "export", "later.jpg", 10, master_pub=mp)
        con.execute("DELETE FROM photo_files WHERE name='later.jpg'"); con.commit()
        con.execute("DELETE FROM vault_keys WHERE session_id=2"); con.commit()
        with pytest.raises(AC.ClassicalRefused):
            K.session_pub(con, 2)
    finally:
        con.close()

def test_a_blocked_upgrade_leaves_the_owner_the_pages_that_fix_storage(old):
    A, c, tmp, store, old_secret, _ = old
    _blocked(c, tmp, store, old_secret)
    p = page(c)
    assert "can't be upgraded yet" in p and "Try again" in p
    assert c.get("/vault", environ_base=E).status_code == 200
    assert c.get("/setup/storage", environ_base=E).status_code == 200
    for path in ("/", "/settings", "/session/2"):
        r = c.get(path, environ_base=E)
        assert r.status_code == 302 and r.location.endswith("/security/master-upgrade"), (path, r.status_code)
    r = c.post("/logout", environ_base=E)
    assert r.status_code in (302, 303) and "/security/master-upgrade" not in (r.location or "")
    assert c.get("/", environ_base=E).status_code == 302
    assert "/security/master-upgrade" not in (c.get("/", environ_base=E).location or "")

def test_a_blocked_upgrade_answers_a_sealing_upload_in_plain_words(old):
    A, c, tmp, store, old_secret, _ = old
    _blocked(c, tmp, store, old_secret)
    hd = {"X-File-Name": "later.jpg", "Content-Type": "application/octet-stream"}
    r = c.get("/session/2/photos/status?kind=export&size=10", headers=hd, environ_base=E)
    assert r.status_code == 409 and "Finish the master key upgrade first" in r.get_json()["message"]
    r = c.post("/session/2/photos/upload?kind=export&size=10&offset=0", data=b"z" * 10, headers=hd, environ_base=E)
    assert r.status_code == 409 and "Finish the master key upgrade first" in r.get_json()["message"]
    r = c.post("/vault/backup-now", environ_base=E)
    assert r.status_code == 409 and "Finish the master key upgrade first" in html.unescape(r.get_data(as_text=True))
    con = A.connect()
    try:
        assert not con.execute("SELECT 1 FROM photo_files WHERE name='later.jpg'").fetchone()
    finally:
        con.close()
    os.rename(tmp / "store-gone", store)
    c.post("/security/master-upgrade", data={"act": "retry"}, environ_base=E)
    import agecrypt as AC
    new = upgrade_via_page(c, old_secret)
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))

def test_human_sizes():
    import spacecheck
    assert spacecheck.human(2254857830) == "2.1 GB"
    assert spacecheck.human(3 << 20) == "3 MB"
    assert spacecheck.human(512) == "512 bytes"

def test_the_upgrade_refuses_up_front_when_there_is_no_room(old, monkeypatch):
    A, c, tmp, store, old_secret, _ = old
    import datakey
    import jobs
    import pqupgrade
    import spacecheck
    ring = datakey.KEYRING.read_text()
    monkeypatch.setattr(spacecheck, "DISK_USAGE", [_free(1 << 20)])
    r = c.post("/security/master-upgrade", data={"act": "check", "old": old_secret, "password": TEST_PASSWORD},
               environ_base=E)
    p = html.unescape(r.get_data(as_text=True))
    m = re.search(r"There isn't enough free space[^<]*", p)
    assert m, p[:3000]
    words = m.group(0)
    assert SIZE.search(words) and "1 MB is free" in words and re.search(r"\(/[^)]+\)", words)
    assert "AGE-SECRET-KEY-PQ-1" not in p and "pq-backup-check" not in jobs.JOBS
    assert datakey.KEYRING.read_text() == ring and not pqupgrade.under_way()
    new_ = __import__("agecrypt").generate_pq()[0]
    with pytest.raises(spacecheck.NoRoom) as e:
        pqupgrade.run(A.connect, old_secret, new_, password=TEST_PASSWORD)
    assert SIZE.search(str(e.value)) and datakey.KEYRING.read_text() == ring and pqupgrade.journal() is None
    monkeypatch.setattr(spacecheck, "DISK_USAGE", [_free(10 ** 12)])
    import agecrypt as AC
    new = upgrade_via_page(c, old_secret)
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))

@pytest.mark.parametrize("stage", ["start", "backup", "photos", "vault", "datakey", "reseal"])
def test_each_heavy_stage_checks_its_own_room(old, monkeypatch, stage):
    A, c, tmp, store, old_secret, _ = old
    import pqupgrade
    import spacecheck
    from vault import web as VW
    seen = []

    def du(path):
        seen.append(str(path))
        return Usage(10 ** 13, 0, 1000)
    monkeypatch.setattr(spacecheck, "DISK_USAGE", [du])
    with pytest.raises(spacecheck.NoRoom) as e:
        pqupgrade.check_room(A.connect, stage, VW.store_backends())
    assert SIZE.search(str(e.value)) and "1000 bytes is free" in str(e.value)
    assert str(e.value).count(" needs ") + str(e.value).count(" need ") == 1
    assert seen
    monkeypatch.setattr(spacecheck, "DISK_USAGE", [_free(10 ** 12)])
    pqupgrade.check_room(A.connect, stage, VW.store_backends())

def test_the_place_short_of_room_is_the_one_named(old, monkeypatch):
    A, c, tmp, store, old_secret, _ = old
    import photostore
    import pqupgrade
    import spacecheck
    from vault import web as VW
    monkeypatch.setattr(spacecheck, "DEVICE", [lambda p: str(p)])
    short = str(photostore.ROOT)
    monkeypatch.setattr(spacecheck, "DISK_USAGE", [lambda p: Usage(
        10 ** 13, 0, 1000 if str(p).startswith(short) else 10 ** 12)])
    with pytest.raises(spacecheck.NoRoom) as e:
        pqupgrade.check_room(A.connect, "photos", VW.store_backends())
    assert "photos folder" in str(e.value) and short in str(e.value)
    pqupgrade.check_room(A.connect, "datakey", VW.store_backends())
    st = str(store)
    monkeypatch.setattr(spacecheck, "DISK_USAGE", [lambda p: Usage(
        10 ** 13, 0, 1000 if str(p).startswith(st) else 10 ** 12)])
    with pytest.raises(spacecheck.NoRoom) as e:
        pqupgrade.check_room(A.connect, "reseal", VW.store_backends())
    assert "backup location" in str(e.value) and st in str(e.value)

def test_a_stage_short_of_room_stops_before_it_starts_and_carries_on_later(old, monkeypatch):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import pqupgrade
    import spacecheck
    from test_pq_upgrade import assert_every_photo_opens, assert_every_record_opens, photo_shas
    shas = photo_shas(A)
    new, _ = AC.generate_pq()

    def flip(point):
        if point == "photos-done":
            spacecheck.DISK_USAGE[0] = _free(1 << 20)
    monkeypatch.setattr(spacecheck, "DISK_USAGE", [_free(10 ** 12)])
    pqupgrade.HOOK[0] = flip
    with pytest.raises(spacecheck.NoRoom) as e:
        pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    pqupgrade.HOOK[0] = None
    assert "moving the vault" in str(e.value) and SIZE.search(str(e.value))
    j = pqupgrade.journal()
    assert j is not None and j["stage2"] == "vault" and not j.get("vault_started")
    assert_every_record_opens(A, store, [AC.parse_identity(old_secret), AC.parse_identity(new)])
    assert_every_photo_opens(A)
    spacecheck.DISK_USAGE[0] = _free(10 ** 12)
    pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))
    assert photo_shas(A) == shas

class _Msg:
    def __init__(self, nums):
        self.nums = list(nums)

    def get_int64(self):
        return self.nums.pop(0)

class _FakeSftp:
    def __init__(self, reply):
        self.reply, self.asked = reply, []

    def _request(self, t, *args):
        self.asked.append(args)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply[0], _Msg(self.reply[1].nums)

class _FakeSftpBackend:
    kind = "sftp"
    user, host, root = "studio", "nas.example", "/vault"

    def __init__(self, sf):
        self.sf = sf

    def _run(self, fn):
        return fn(self.sf)

def test_an_sftp_location_says_its_free_space_when_the_server_can():
    import paramiko.sftp as PS
    import spacecheck

    sf = _FakeSftp((PS.CMD_EXTENDED_REPLY, _Msg([4096, 4096, 10 ** 7, 2 * 10 ** 6, 10 ** 6, 0, 0, 0, 0, 0, 255])))
    bk = _FakeSftpBackend(sf)
    assert spacecheck.backend_free(bk) == 10 ** 6 * 4096
    assert sf.asked and sf.asked[0] == ("statvfs@openssh.com", "/vault")
    with pytest.raises(spacecheck.NoRoom) as e:
        spacecheck.check("sealing earlier backups again", [("the backup location", bk, 10 ** 10)])
    assert "studio@nas.example:/vault" in str(e.value) and "3.8 GB is free" in str(e.value)
    spacecheck.check("sealing earlier backups again", [("the backup location", bk, 1000)])
    assert spacecheck.backend_free(_FakeSftpBackend(_FakeSftp(IOError("unsupported")))) is None
    spacecheck.check("x", [("the backup location", _FakeSftpBackend(_FakeSftp(IOError("no"))), 10 ** 15)])

    class S3:
        kind = "s3"
    assert spacecheck.backend_free(S3()) is None
    spacecheck.check("x", [("the backup location", S3(), 10 ** 15)])

