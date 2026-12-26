import base64
import hashlib
import html
import io
import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from latens_arca import perennis

pytestmark = pytest.mark.real_clock("the earlier studio it builds has a shoot ten days before today; any day works")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import TEST_PASSWORD, fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}

class Boom(BaseException):
    pass

def _laps(tmp):
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(tmp).rglob("*.lap"))}

class _ShaW:
    def __init__(self):
        self.h = hashlib.sha256()

    def write(self, b):
        self.h.update(b)
        return len(b)

VAULT_BEFORE = {}

def vault_contents(A, store, master_ids):

    import agecrypt as AC
    import photostore
    from vault import keys as K
    master_ids = [AC.parse_identity(m) for m in master_ids]
    con = A.connect()
    try:
        sess = {}
        cols = [r[1] for r in con.execute("PRAGMA table_info(vault_keys)")]
        for sid, pub, w, old_w in con.execute("SELECT session_id, pub, wrapped, " +
                                              ("old_wrapped" if "old_wrapped" in cols else "NULL") + " FROM vault_keys"):
            ids = []
            raw = con.execute("SELECT value FROM settings WHERE key=?", ("pq_sess_next:" + str(sid),)).fetchone()
            for wr in [w] + ([old_w] if old_w else []) + ([json.loads(raw[0])["wrapped"]] if raw and raw[0] else []):
                for mid in master_ids:
                    try:
                        ids.append(AC.parse_identity(K.unwrap(wr, mid).decode()))
                    except Exception:
                        pass
            sess[sid] = ids
        arch = {}
        for sid, name in con.execute("SELECT session_id, name FROM vault_objects WHERE kind='session' AND deleted IS NULL"):
            arch[name] = hashlib.sha256(AC.decrypt((store / name).read_bytes(), sess[sid])).hexdigest()
        pend = con.execute("SELECT value FROM settings WHERE key='pq_vault_pending'").fetchone()
        pend = json.loads(pend[0]) if pend and pend[0] else None
        photos = {}
        for r in con.execute("SELECT * FROM photo_files WHERE state='sealed'"):
            name = photostore.vault_name(r)
            m = json.loads(AC.decrypt((store / (name[:-4] + ".key")).read_bytes(), master_ids))
            for fk in [m["fkey"]] + ([pend["f1"]] if pend and pend["id"] == r["id"] else []):
                h = _ShaW()
                try:
                    perennis.read_file_plain(store / name, r["id"], fk, h, size=r["size"])
                except Exception:
                    continue
                photos[r["id"]] = (fk, h.h.hexdigest())
                break
            else:
                raise AssertionError(f"the vault photo {r['name']} opens with no key")
        return arch, photos, sess
    finally:
        con.close()

def capture_vault(A, store, old_secret):
    VAULT_BEFORE.clear()
    arch, photos, sess = vault_contents(A, store, [old_secret])
    VAULT_BEFORE.update(arch=arch, photos=photos, sess=sess)

def assert_vault_on_new(A, store, new, old):

    import agecrypt as AC
    import pqvault
    if not VAULT_BEFORE:
        return
    arch, photos, sess = vault_contents(A, store, [new])
    assert arch == VAULT_BEFORE["arch"] and {k: v[1] for k, v in photos.items()} == \
        {k: v[1] for k, v in VAULT_BEFORE["photos"].items()}
    con = A.connect()
    try:
        assert all(AC.is_pq_public(p) for (p,) in con.execute("SELECT pub FROM vault_keys")), "a classic session key"
        assert not con.execute("SELECT key FROM settings WHERE key LIKE 'pq_sess_next:%' OR key=?",
                               (pqvault.PV_PENDING,)).fetchall()
        for name, in con.execute("SELECT name FROM vault_objects WHERE kind='session' AND deleted IS NULL"):
            blob = (store / name).read_bytes()
            assert AC.kind_of(blob) == "pq", name
            for ids in VAULT_BEFORE["sess"].values():
                with pytest.raises(AC.AgeError):
                    AC.decrypt(blob, ids)
    finally:
        con.close()
    import photostore
    for fid, (fk, _) in photos.items():
        old_fk = VAULT_BEFORE["photos"][fid][0]
        assert fk != old_fk
        con = A.connect()
        r = con.execute("SELECT * FROM photo_files WHERE id=?", (fid,)).fetchone()
        con.close()
        with pytest.raises(Exception):
            perennis.read_file_plain(store / photostore.vault_name(r), fid, old_fk, io.BytesIO(), size=r["size"])
    assert not [p for p in store.rglob("*") if p.name.endswith(".pq-new")]
    assert not pqvault.work_dir().exists()

def build_old_studio(A, tmp, **kw):

    import agecrypt as AC
    with AC.classic_allowed():
        return _build_old_studio(A, tmp, **kw)

def _build_old_studio(A, tmp, photos=2, sealed=2, archives=2):

    import photostore
    from datetime import date, timedelta
    from vault import backends as B, backup as BK, keys as K, seal as S, web as VW
    shoot = (date.today() - timedelta(days=10)).isoformat()
    con = A.connect()
    try:
        con.execute("INSERT INTO households (name) VALUES ('Lane')")
        for _ in range(3):
            con.execute("INSERT INTO sessions (household_id, type, stage, shoot_date) VALUES (1, 'family', 'shot', ?)",
                        (shoot,))
        con.commit()
        mp = K.master_pub(con)
        bks = VW.store_backends()
        rows = []
        for i in range(sealed):
            r = photostore.start(con, 1, "raw", f"s{i}.NEF", 3000, master_pub=mp)
            photostore.append(con, r, 0, io.BytesIO(bytes([65 + i % 26]) * 3000), 3000)
            rows.append(con.execute("SELECT * FROM photo_files WHERE id=?", (r["id"],)).fetchone())
        if rows:
            photostore.seal_to_vault(con, rows, bks, mp)
        for i in range(photos):
            r = photostore.start(con, 2, "export", f"p{i}.jpg", 2000, master_pub=mp)
            photostore.append(con, r, 0, io.BytesIO(bytes([97 + i % 26]) * 2000), 2000)
        photostore.mirror_pass(con, bks[0])
        for k in range(archives):
            src = Path(tmp) / ("plain3" if k == 0 else f"plain3-{k}")
            src.mkdir(exist_ok=True)
            (src / ("a.txt" if k == 0 else f"a{k}.txt")).write_text("one" if k == 0 else f"one-{k}" * 5000)
            S.seal_session(con, 3, [str(src)], bks)
        K.session_pub(con, 2)
    finally:
        con.close()
    stray = photostore.ROOT / "ab" / ("ab" + "0" * 30 + ".key")
    stray.parent.mkdir(parents=True, exist_ok=True)
    import agecrypt as AC
    stray.write_bytes(AC.encrypt(json.dumps({"v": 1, "id": stray.stem, "fkey": "00" * 32}).encode(), [mp]))
    return BK.sealed_backup(str(VW.PATHS["db"]), None, kind="upgrade")[0]

@pytest.fixture
def old(tmp_path, monkeypatch):
    freeze_clock(monkeypatch)
    store = tmp_path / "store"; store.mkdir(); (store / ".vault-root").write_text("")
    (tmp_path / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(store)}}))
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_PHOTOS_ROOT", str(tmp_path / "photos"))
    monkeypatch.setenv("CRM_GALLERY_ROOT", str(tmp_path / "galleries"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    monkeypatch.delenv("CRM_UNLOCK_KEY_FILE", raising=False)
    monkeypatch.delenv("CRM_KEYRING", raising=False)
    fresh_modules()
    import app as A
    import jobs
    import photostore
    import pqupgrade
    from vault import web as VW
    monkeypatch.setattr(photostore, "PHOTOS_ROOT", tmp_path / "photos")
    monkeypatch.setattr(photostore, "ROOT", tmp_path / "photos" / "sealed")
    jobs.JOBS.clear()
    pqupgrade.BLOCKED.clear(); pqupgrade.STATE.clear(); pqupgrade.HOOK[0] = None
    c = signed_in_client(A, classic=True)
    VW.PATHS.update(db=tmp_path / "crm.db", faces=tmp_path / "faces")
    before = build_old_studio(A, tmp_path)
    capture_vault(A, store, c.master_secret)
    yield A, c, tmp_path, store, c.master_secret, before
    VAULT_BEFORE.clear()
    pqupgrade.HOOK[0] = None

def restart_like():

    import datakey
    import rotate
    if rotate.pending():
        rotate.finish()
    datakey.set_unlocked(datakey.unwrap_password(TEST_PASSWORD), ready=True)

def photo_shas(A):

    import photostore
    con = A.connect()
    try:
        out = {}
        for r in con.execute("SELECT * FROM photo_files WHERE state='done' AND fkey != ''"):
            h = hashlib.sha256()
            for b in photostore.iter_plain(r):
                h.update(b)
            out[r["id"]] = h.hexdigest()
        return out
    finally:
        con.close()

def records(A, store):

    import datakey
    import photostore
    out = [("keyring", base64.b64decode(json.loads(datakey.KEYRING.read_text())["master"]))]
    con = A.connect()
    try:
        out += [(f"session {s}", base64.b64decode(w)) for s, w in con.execute("SELECT session_id, wrapped FROM vault_keys")]
        out += [(f"vault {n}", (store / n).read_bytes()) for (n,) in con.execute(
            "SELECT name FROM vault_objects WHERE deleted IS NULL AND kind IN ('photo-key','session-key')")]
        out += [(f"mirror {r[0]}", (store / photostore.MIRROR / f"{r[0]}.key").read_bytes()) for r in con.execute(
            "SELECT id FROM photo_files WHERE state='done' AND mirrored IS NOT NULL")]
    finally:
        con.close()
    out += [(f"photos {p.name}", p.read_bytes()) for p in sorted(photostore.ROOT.glob("*/*.key"))]
    con = A.connect()
    try:
        out += [(f"backup {n}", (store / n).read_bytes()) for (n,) in con.execute(
            "SELECT DISTINCT name FROM vault_objects WHERE deleted IS NULL AND kind IN ('db','faces','manual',"
            "'manual-faces','upgrade','upgrade-faces','reset','reset-faces','found')") if (store / n).exists()]
    finally:
        con.close()
    return out

def assert_every_photo_opens(A):

    import photostore
    import pqdatakey
    con = A.connect()
    try:
        pend = con.execute("SELECT value FROM settings WHERE key=?", (pqdatakey.PENDING,)).fetchone()
        pend = json.loads(pend[0]) if pend and pend[0] else None
        unknown = []
        for r in con.execute("SELECT * FROM photo_files WHERE state='done' AND fkey != ''"):
            try:
                photostore.read_plain(r, io.BytesIO())
            except Exception:
                unknown.append(r)
    finally:
        con.close()
    assert len(unknown) <= 1, [r["name"] for r in unknown]
    for r in unknown:
        assert pend and pend["id"] == r["id"]
        perennis.read_file_plain(photostore.path_of(r["id"]), r["id"], pend["fkey"], io.BytesIO(), size=r["size"])

def assert_every_record_opens(A, store, idents):
    import agecrypt as AC
    for where, blob in records(A, store):
        AC.decrypt(blob, idents)
    if VAULT_BEFORE:
        arch, photos, _ = vault_contents(A, store, idents)
        assert arch == VAULT_BEFORE["arch"]
        assert {k: v[1] for k, v in photos.items()} == {k: v[1] for k, v in VAULT_BEFORE["photos"].items()}

def assert_all_on_new(A, store, new, old):
    import agecrypt as AC
    import datakey
    import photostore
    recs = records(A, store)
    assert len(recs) >= 8
    for where, blob in recs:
        assert AC.kind_of(blob) == "pq", where
        AC.decrypt(blob, [new])
        with pytest.raises(AC.AgeError):
            AC.decrypt(blob, [old])
    assert datakey.unwrap_master(new) == datakey.dk()
    with pytest.raises(ValueError):
        datakey.unwrap_master(old)
    con = A.connect()
    try:
        for r in con.execute("SELECT * FROM photo_files WHERE fkey != ''"):
            m = json.loads(AC.decrypt(photostore.key_path(r["id"]).read_bytes(), [new]))
            assert m["id"] == r["id"] and m["fkey"] == r["fkey"]
            buf = io.BytesIO()
            photostore.read_plain(r, buf)
            assert len(buf.getvalue()) == r["size"]
    finally:
        con.close()
    import pqupgrade
    assert not pqupgrade.journal_path().exists() and not pqupgrade.undo_dir().exists()
    assert datakey.is_pq() and not pqupgrade.needed()
    assert_vault_on_new(A, store, new, old)

def _text(h):
    return " ".join(re.sub(r"<style.*?</style>|<[^>]+>", " ", h, flags=re.S).split())[:2500]

def page(c):
    return html.unescape(c.get("/security/master-upgrade", environ_base=E).get_data(as_text=True))

def upgrade_via_page(c, old_secret=None):

    data = {"act": "check", "old": old_secret or "", "password": TEST_PASSWORD}
    if old_secret is None:
        data["no_old"] = "1"
    c.post("/security/master-upgrade", data=data, environ_base=E)
    p = page(c)
    m = re.search(r"AGE-SECRET-KEY-PQ-1[0-9A-Z]+", p)
    assert m, p[:3000]
    new = m.group(0)
    c.pq_shown = new
    from helpers import one_wrong
    assert "<svg" in p and "Paste or type your new master key from where you saved it" in p
    r = c.post("/security/master-upgrade", data={"act": "confirm", "confirm_key": one_wrong(new, 30)}, environ_base=E)
    assert "isn't exactly the new key" in html.unescape(r.get_data(as_text=True))
    c.post("/security/master-upgrade", data={"act": "confirm", "confirm_key": "  " + new.lower() + "\n"},
           environ_base=E)
    return new

def test_a_new_studio_starts_post_quantum(tmp_path, monkeypatch):
    freeze_clock(monkeypatch)
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.delenv("CRM_KEYRING", raising=False)
    fresh_modules()
    import app as A
    import datakey
    import pqupgrade
    from vault import keys as K
    c = signed_in_client(A)
    ring = json.loads(datakey.KEYRING.read_text())
    assert ring["master_kind"] == "pq" and ring["master_pub"].startswith("age1pq1")
    assert c.master_secret.startswith("AGE-SECRET-KEY-PQ-1") and len(c.master_secret) == 77
    con = A.connect()
    assert K.master_pub(con) == ring["master_pub"]
    con.close()
    assert not pqupgrade.needed()
    assert c.get("/", environ_base=E).status_code == 200

def test_an_older_studio_must_upgrade_first(old):
    A, c, tmp, store, old_secret, _ = old
    import pqupgrade
    assert pqupgrade.needed()
    r = c.get("/", environ_base=E)
    assert r.status_code == 302 and r.location.endswith("/security/master-upgrade")
    assert c.get("/clients", environ_base=E).location.endswith("/security/master-upgrade")
    assert c.post("/session/1/seal", data={"back": "/"}, environ_base=E).status_code == 409
    p = page(c)
    assert "Upgrading your master key" in p and "Check my backup" in p
    assert not re.search(r">\s*(Later|Not now|Skip|Remind me)", p)
    for banned in ("ML-KEM", "escrow", "insurance", "safe copy", "hand over"):
        assert banned not in p

def test_the_whole_upgrade_moves_every_record_and_no_photo(old):
    A, c, tmp, store, old_secret, before = old
    import agecrypt as AC
    import jobs
    import photostore
    from vault import backup as BK, keys as K, seal as S, web as VW
    import datakey
    import db as D
    laps, shas, old_dk = _laps(tmp), photo_shas(A), datakey.dk()
    con = A.connect()
    old_fkeys = {r[0]: r[1] for r in con.execute("SELECT id, fkey FROM photo_files WHERE fkey != ''")}
    con.close()
    assert all(AC.kind_of(b) == "x25519" for _, b in records(A, store))
    new = upgrade_via_page(c, old_secret)
    assert jobs.JOBS["pq-upgrade"]["state"] == "done", jobs.JOBS["pq-upgrade"]
    assert_all_on_new(A, store, new, old_secret)

    assert datakey.dk() != old_dk
    with pytest.raises(Exception):
        D.connect(str(tmp / "crm.db"), key=old_dk).execute("SELECT COUNT(*) FROM sessions").fetchone()
    assert photo_shas(A) == shas
    con = A.connect()
    for fid, fkey in old_fkeys.items():
        r = con.execute("SELECT fkey, key_trail FROM photo_files WHERE id=?", (fid,)).fetchone()
        assert r[0] != fkey and photostore.trail_tag(fkey, fid) in json.loads(r[1])
    con.close()
    assert set(_laps(tmp)) == set(laps) and all(_laps(tmp)[k] != v for k, v in laps.items() if "/photos/" in k)
    msg = jobs.JOBS["pq-upgrade"]["message"]
    assert "every one checked with the new key" in msg and "a backup sealed to the new key opened" in msg
    assert "The data key is new: 2 photos written again under new keys" in msg and "photos here opened" in msg
    assert "Earlier backups: " in msg and "sealed again to the new master key" in msg
    con = A.connect()
    acts = " ".join(r[0] for r in con.execute("SELECT action FROM audit"))
    con.close()
    assert "Upgraded the master key to the post-quantum kind" in acts and "AGE-SECRET-KEY" not in acts

    con = A.connect()
    try:
        n = photostore.open_sealed(con, 1, new, VW.store_backends()[0], str(tmp / "reprint"))
        assert n == 2 and (tmp / "reprint" / "raw" / "s0.NEF").read_bytes() == b"A" * 3000
        assert (tmp / "reprint" / "raw" / "s1.NEF").read_bytes() == b"B" * 3000
        S.open_session(con, 3, new, VW.store_backends()[0], str(tmp / "plain-out"))
        assert [p.read_text() for p in (tmp / "plain-out").rglob("a.txt")] == ["one"]
        assert [p.read_text() for p in (tmp / "plain-out").rglob("a1.txt")] == ["one-1" * 5000]
    finally:
        con.close()

    d = BK.restore(before, new, str(tmp / "r-before"))
    assert datakey.unwrap_master(new, ring_path=os.path.join(d, "keyring.json")) == old_dk
    with pytest.raises(Exception):
        BK.restore(before, old_secret, str(tmp / "r-before-old"))
    after = BK.sealed_backup(str(VW.PATHS["db"]), None, kind="manual")[0]
    BK.restore(after, new, str(tmp / "r-after"))
    with pytest.raises(Exception):
        BK.restore(after, old_secret, str(tmp / "r-after-old"))

    assert c.get("/", environ_base=E).status_code == 200
    raw = c.get("/security/master-upgrade", environ_base=E).get_data(as_text=True)
    assert "Done." in raw and "the old master key opens nothing kept here" in _text(raw), _text(raw)

def test_new_sessions_get_post_quantum_session_keys(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    from vault import keys as K, seal as S, web as VW
    new = upgrade_via_page(c, old_secret)
    con = A.connect()
    try:
        src = tmp / "plain2"; src.mkdir(); (src / "b.txt").write_text("two")
        con.execute("DELETE FROM vault_keys WHERE session_id=2")
        con.commit()
        name = S.seal_session(con, 2, [str(src)], VW.store_backends())
        assert K.session_pub(con, 2).startswith("age1pq1")
        assert AC.kind_of((store / name).read_bytes()) == "pq"
        S.open_session(con, 2, new, VW.store_backends()[0], str(tmp / "o2"))
    finally:
        con.close()

def test_after_the_upgrade_a_downgrade_is_refused(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import datakey
    import photostore
    from vault import keys as K, seal as S, web as VW
    upgrade_via_page(c, old_secret)
    _, classic = AC.generate_classic()
    ring_before = datakey.KEYRING.read_text()
    with pytest.raises(AC.ClassicalRefused):
        AC.encrypt(b"x", [classic])
    with pytest.raises(AC.ClassicalRefused):
        datakey.replace_master(classic)
    with pytest.raises(AC.ClassicalRefused):
        datakey.new_ring_for(os.urandom(32), TEST_PASSWORD, classic, path=tmp / "other-ring.json")
    con = A.connect()
    try:
        with pytest.raises(AC.ClassicalRefused):
            K.set_master_pub(con, classic)
        with pytest.raises(AC.ClassicalRefused):
            K.replace_lost_master(con, classic)
        pq_pub = K.master_pub(con)
        r = con.execute("SELECT * FROM photo_files WHERE state='done' LIMIT 1").fetchone()
        with pytest.raises(AC.ClassicalRefused):
            photostore.write_key(r, classic)
        con.execute("UPDATE settings SET value=? WHERE key='vault_master_pub'", (classic,))
        con.commit()
        with pytest.raises(AC.ClassicalRefused):
            photostore.write_key(r, K.master_pub(con))
        src = tmp / "plain-x"; src.mkdir(); (src / "c.txt").write_text("x")

        csec, cpub = AC.generate_classic()
        con.execute("UPDATE vault_keys SET pub=?, wrapped=? WHERE session_id=3", (cpub, K.wrap(csec.encode(), pq_pub)))
        con.commit()
        with pytest.raises(AC.ClassicalRefused):
            S.seal_session(con, 3, [str(src)], VW.store_backends())
        with pytest.raises(AC.ClassicalRefused):
            S.seal_file(con, str(src / "c.txt"), VW.store_backends())
    finally:
        con.close()
    assert datakey.KEYRING.read_text() == ring_before

    ring = json.loads(ring_before)
    ring["master_pub"], ring["master_kind"] = classic, None
    ring.pop("master_kind")
    datakey.KEYRING.write_text(json.dumps(ring))
    with pytest.raises(ValueError):
        datakey.unwrap_password(TEST_PASSWORD)

POINTS = ["preflight", "backup-checked", "journal", "switch:keyring", "switch:db", "switch:sessions", "switched",
          "local:0", "local:1", "mirror:0", "mirror:1", "vault:0:before", "vault:0:after", "vault:1:before",
          "vault:1:after", "rewrapped", "verified",

          "rekey:pending", "rekey:keyed", "rekey:swapped", "rekey:recorded", "photos-done",

          "session:new-pair", "archive:uploaded", "archive:verified", "archive:replaced", "archive:keyfile",
          "session:swapped", "vault:sessions-done", "vphoto:uploaded", "vphoto:swapped", "vphoto:keyed",
          "vphoto:recorded", "vault:photos-done", "vault-done",
          "datakey:staged", "datakey:swapped",
          "datakey-done", "backed-up", "reseal:uploaded", "reseal:verified", "reseal:replaced", "resealed",
          "final-checked", "finished"]

def crash_at(point, nth=1):
    import pqupgrade
    seen = [0]

    def hook(p):
        if p == point:
            seen[0] += 1
            if seen[0] == nth:
                raise Boom(point)
    pqupgrade.HOOK[0] = hook

@pytest.mark.parametrize("point", POINTS)
def test_a_crash_at_any_point_loses_nothing_and_carries_on(old, point):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import datakey
    import pqupgrade
    shas = photo_shas(A)
    new, _ = AC.generate_pq()
    crash_at(point)
    with pytest.raises(Boom):
        pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    pqupgrade.HOOK[0] = None
    restart_like()

    assert_every_record_opens(A, store, [AC.parse_identity(old_secret), AC.parse_identity(new)])
    key = datakey.dk()
    assert key in {_try(datakey.unwrap_master, old_secret), _try(datakey.unwrap_master, new)}
    assert_every_photo_opens(A)
    if point != "finished":
        assert pqupgrade.needed()

    if pqupgrade.needed():
        line = pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
        if point not in ("preflight", "backup-checked", "journal", "switch:keyring", "switch:db", "switch:sessions",
                         "switched", "local:0", "local:1", "mirror:0", "mirror:1"):
            assert "4 vault key files" in line, line
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))
    assert photo_shas(A) == shas

def _try(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return None

def test_two_crashes_in_a_row_then_finish(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import pqupgrade
    new, _ = AC.generate_pq()
    shas = photo_shas(A)
    for point in ("mirror:1", "vault:0:after", "verified", "rekey:swapped", "archive:replaced", "vphoto:swapped",
                  "datakey:swapped", "reseal:uploaded"):
        crash_at(point)
        with pytest.raises(Boom):
            pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
        restart_like()
        assert_every_record_opens(A, store, [AC.parse_identity(old_secret), AC.parse_identity(new)])
        assert_every_photo_opens(A)
    pqupgrade.HOOK[0] = None
    pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))
    assert photo_shas(A) == shas

@pytest.mark.parametrize("point", ["vault:1:after", "rekey:swapped", "archive:uploaded", "archive:replaced",
                                   "session:swapped", "vphoto:uploaded", "vphoto:swapped", "vphoto:keyed",
                                   "datakey:staged", "datakey:swapped", "reseal:uploaded", "reseal:replaced"])
def test_a_killed_process_is_carried_on_at_the_next_sign_in(old, point):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import pqupgrade
    shas = photo_shas(A)
    new, _ = AC.generate_pq()
    script = tmp / "child.py"
    script.write_text(f"""
import os, signal, sys
sys.path.insert(0, {ROOT!r}); sys.path.insert(0, {os.path.join(ROOT, 'tests')!r})
os.environ["CRM_TESTING"] = "1"
import app as A, datakey, pqupgrade
from vault import web as VW
from pathlib import Path
datakey.set_unlocked(datakey.unwrap_password({TEST_PASSWORD!r})); A.on_unlock()
VW.PATHS.update(db=Path({str(tmp / 'crm.db')!r}), faces=Path({str(tmp / 'faces')!r}))
def hook(p):
    if p == {point!r}:
        os.kill(os.getpid(), signal.SIGKILL)
pqupgrade.HOOK[0] = hook
pqupgrade.run(A.connect, sys.stdin.readline().strip(), sys.stdin.readline().strip(), password={TEST_PASSWORD!r})
print("NOT KILLED")
""")
    env = dict(os.environ)
    p = subprocess.run([sys.executable, str(script)], input=f"{old_secret}\n{new}\n", capture_output=True, text=True,
                       env=env, timeout=300)
    assert p.returncode == -9, (p.returncode, p.stdout[-500:], p.stderr[-2000:])
    assert pqupgrade.journal() is not None
    if point == "vault:1:after":
        assert pqupgrade.journal()["state"] == "rewrap"
    restart_like()
    assert_every_record_opens(A, store, [AC.parse_identity(old_secret), AC.parse_identity(new)])
    assert_every_photo_opens(A)
    p_ = page(c)
    assert "stopped part way" in p_ and ">Continue</button>" in p_
    assert c.get("/", environ_base=E).location.endswith("/security/master-upgrade")
    c.post("/security/master-upgrade", data={"act": "resume", "new": new, "old": old_secret, "password": TEST_PASSWORD}, environ_base=E)
    import jobs
    assert jobs.JOBS["pq-upgrade"]["state"] == "done", jobs.JOBS["pq-upgrade"]
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))
    assert photo_shas(A) == shas

def test_a_backup_that_cant_be_made_stops_it_before_anything_changes(old):
    A, c, tmp, store, old_secret, _ = old
    import datakey
    import pqupgrade
    import photostore
    from vault import keys as K
    ring = datakey.KEYRING.read_text()
    os.rename(store, tmp / "store-gone")
    c.post("/security/master-upgrade", data={"act": "check", "old": old_secret, "password": TEST_PASSWORD}, environ_base=E)
    p = page(c)
    import jobs
    assert "can't be upgraded yet" in p and "Nothing has changed" in p and "Try again" in p, (_text(p), jobs.JOBS)
    assert "AGE-SECRET-KEY-PQ-1" not in p
    assert datakey.KEYRING.read_text() == ring and not pqupgrade.under_way() and not datakey.is_pq()

    r = c.get("/", environ_base=E)
    assert r.status_code == 302 and r.location.endswith("/security/master-upgrade")
    import agecrypt as AC
    con = A.connect()
    try:
        with pytest.raises(AC.ClassicalRefused):
            photostore.start(con, 2, "export", "later.jpg", 10, master_pub=K.master_pub(con))
        con.execute("DELETE FROM photo_files WHERE name='later.jpg'"); con.commit()
        acts = " ".join(r_[0] for r_ in con.execute("SELECT action FROM audit"))
    finally:
        con.close()
    assert "The master key upgrade waits" in acts

    os.rename(tmp / "store-gone", store)
    c.post("/security/master-upgrade", data={"act": "retry"}, environ_base=E)
    assert c.get("/", environ_base=E).location.endswith("/security/master-upgrade")
    new = upgrade_via_page(c, old_secret)
    import agecrypt as AC
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))

def test_a_backup_that_doesnt_read_back_is_replaced_once_then_stops_it(old):
    A, c, tmp, store, old_secret, before = old
    import datakey
    import pqupgrade
    import time
    (store / before).write_bytes((store / before).read_bytes()[:-10] + b"0123456789")
    con = A.connect()
    con.execute("UPDATE vault_objects SET created=? WHERE name=?",
                (__import__("datetime").datetime.fromtimestamp(time.time()).isoformat(timespec="seconds"), before))
    con.commit()
    con.close()
    got = pqupgrade.ensure_backup(A.connect, None)
    assert got != before
    (store / got).write_bytes(b"x")
    os.chmod(store / "db", 0o500)
    try:
        with pytest.raises(pqupgrade.BackupProblem):
            pqupgrade.ensure_backup(A.connect, None)
    finally:
        os.chmod(store / "db", 0o700)
    assert not datakey.is_pq() and not pqupgrade.under_way()

def test_wrong_keys_change_nothing(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import datakey
    import pqupgrade
    ring = datakey.KEYRING.read_text()
    other_classic, _ = AC.generate_classic()
    other_pq, _ = AC.generate_pq()
    for wrong in (other_classic, other_pq, "AGE-SECRET-KEY-1" + "Q" * 58, "nonsense"):
        r = c.post("/security/master-upgrade", data={"act": "check", "old": wrong, "password": TEST_PASSWORD}, environ_base=E)
        assert "isn't the master key this studio uses now" in html.unescape(r.get_data(as_text=True))
    assert datakey.KEYRING.read_text() == ring and not pqupgrade.STATE
    with pytest.raises(ValueError):
        pqupgrade.run(A.connect, other_classic, other_pq, password=TEST_PASSWORD)
    assert datakey.KEYRING.read_text() == ring and not pqupgrade.under_way()

    new, _ = AC.generate_pq()
    crash_at("switched")
    with pytest.raises(Boom):
        pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    pqupgrade.HOOK[0] = None
    with pytest.raises(ValueError):
        pqupgrade.run(A.connect, old_secret, other_pq, password=TEST_PASSWORD)
    r = c.post("/security/master-upgrade", data={"act": "resume", "new": other_pq, "old": old_secret, "password": TEST_PASSWORD}, environ_base=E)
    assert "isn't the new master key" in html.unescape(r.get_data(as_text=True))
    pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))

def test_without_the_old_key_it_still_upgrades_and_asks_for_it_after(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import datakey
    import jobs
    import pqupgrade
    new = upgrade_via_page(c, None)
    assert jobs.JOBS["pq-upgrade"]["state"] == "done", jobs.JOBS["pq-upgrade"]
    assert datakey.is_pq() and not pqupgrade.needed()
    assert datakey.unwrap_master(new) == datakey.dk()
    kinds = {w.split(" ")[0]: set() for w, _ in records(A, store)}
    for w, b in records(A, store):
        kinds[w.split(" ")[0]].add(AC.kind_of(b))
    assert kinds["keyring"] == {"pq"} and kinds["mirror"] == {"pq"}
    assert kinds["vault"] == {"x25519"}
    con = A.connect()
    try:
        w3 = con.execute("SELECT wrapped FROM vault_keys WHERE session_id=3").fetchone()[0]
        p2 = con.execute("SELECT pub FROM vault_keys WHERE session_id=2").fetchone()[0]
    finally:
        con.close()
    assert AC.kind_of(base64.b64decode(w3)) == "x25519"
    assert AC.is_pq_public(p2)
    r = c.get("/", environ_base=E)
    banner = html.unescape(r.get_data(as_text=True))
    assert r.status_code == 200 and "still open only with your old master key" in banner
    c.post("/security/master-upgrade", data={"act": "resume", "new": new, "old": old_secret, "password": TEST_PASSWORD}, environ_base=E)
    assert jobs.JOBS["pq-upgrade"]["state"] == "done", jobs.JOBS["pq-upgrade"]
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))
    assert "still open only" not in html.unescape(c.get("/", environ_base=E).get_data(as_text=True))

def test_a_damaged_or_missing_vault_record_is_named_not_a_blocker(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import jobs
    con = A.connect()
    names = [r[0] for r in con.execute("SELECT name FROM vault_objects WHERE kind IN ('photo-key','session-key')")]
    con.close()
    (store / names[0]).write_bytes(b"age-encryption.org/v1\n-> X25519 garbage\n--- x\n")
    (store / names[1]).unlink()
    new = upgrade_via_page(c, old_secret)
    j = jobs.JOBS["pq-upgrade"]
    assert j["state"] == "done", j
    assert "could not be opened with the current key before the upgrade" in j["message"]
    assert names[0] in j["message"] and names[1] in j["message"]
    assert (store / names[0]).read_bytes().endswith(b"--- x\n")

def test_a_damaged_local_key_record_is_made_again_from_the_database(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import photostore
    con = A.connect()
    r = con.execute("SELECT * FROM photo_files WHERE state='done' LIMIT 1").fetchone()
    con.close()
    photostore.key_path(r["id"]).write_bytes(b"junk")
    new = upgrade_via_page(c, old_secret)
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))

def _age_files(tmp):

    import agecrypt as AC
    out = {}
    for p in Path(tmp).rglob("*"):
        if p.is_file() and not p.is_symlink():
            head = p.read_bytes()[:1 << 16]
            if head.startswith(b"age-encryption.org/v1"):
                out[str(p)] = (AC.kind_of(head), hashlib.sha256(p.read_bytes()).hexdigest())
    return out

def test_a_backup_from_before_the_upgrade_restored_writes_nothing_classic_until_upgraded_again(old):

    A, c, tmp, store, old_secret, before = old
    import agecrypt as AC
    import datakey
    import photostore
    import pqupgrade
    from vault import backup as BK, keys as K, seal as S, web as VW
    outside = (store / before).read_bytes()
    upgrade_via_page(c, old_secret)
    assert datakey.floor_mark().exists()
    (store / "db" / "outside-copy.age").write_bytes(outside)
    with pytest.raises(Exception):
        BK.restore("db/outside-copy.age", c.pq_shown, str(tmp / "r0"))
    d = BK.restore("db/outside-copy.age", old_secret, str(tmp / "r"))
    from vault import web as VW_
    cfg = VW_.config()
    for f in ("crm.db", "keyring.json", "storage.json"):
        if Path(d, f).exists():
            os.replace(Path(d, f), Path(tmp, f))
    for f in ("crm.db-wal", "crm.db-shm"):
        Path(tmp, f).unlink(missing_ok=True)
    restart_like()
    try:
        VW_.config()
    except Exception:
        Path(tmp, "storage.json").unlink()
        VW_.write_config(cfg)
    ring = json.loads(datakey.KEYRING.read_text())
    assert ring.get("master_kind") is None and not ring["master_pub"].startswith("age1pq1")
    assert pqupgrade.needed() and AC.classical_refused()
    files = _age_files(tmp)
    con = A.connect()
    try:
        mp = K.master_pub(con)
        assert not mp.startswith("age1pq1")
        with pytest.raises(AC.ClassicalRefused):
            photostore.start(con, 2, "export", "new.jpg", 10, master_pub=mp)
        con.execute("DELETE FROM photo_files WHERE name='new.jpg'"); con.commit()
        r = con.execute("SELECT * FROM photo_files WHERE state='done' LIMIT 1").fetchone()
        with pytest.raises(AC.ClassicalRefused):
            photostore.write_key(r, mp)
        con.execute("DELETE FROM vault_keys WHERE session_id=2"); con.commit()
        with pytest.raises(AC.ClassicalRefused):
            K.session_pub(con, 2)
        src = tmp / "plain-new"; src.mkdir(); (src / "x.txt").write_text("x")
        with pytest.raises(AC.ClassicalRefused):
            S.seal_session(con, 3, [str(src)], VW.store_backends())
        with pytest.raises(AC.ClassicalRefused):
            datakey.replace_master(AC.generate_classic()[1])
    finally:
        con.close()
    with pytest.raises(AC.ClassicalRefused):
        BK.sealed_backup(str(VW.PATHS["db"]), None, kind="db")
    assert c.get("/", environ_base=E).location.endswith("/security/master-upgrade")
    after = _age_files(tmp)
    assert {p: v for p, v in after.items() if files.get(p) != v} == {}

    new1 = c.pq_shown
    new2 = upgrade_via_page(c, old_secret)
    import jobs
    j = jobs.JOBS["pq-upgrade"]
    assert j["state"] == "done", j
    assert "already on an earlier post-quantum master key" in j["message"] and "keep that key too" in j["message"]

    assert "relink-photos" in j["message"]

    for where, blob in records(A, store):
        assert AC.kind_of(blob) == "pq", where
        AC.decrypt(blob, [AC.parse_identity(new2), AC.parse_identity(new1)])
    assert datakey.unwrap_master(new2) == datakey.dk() and not pqupgrade.needed()
    changed = {p: v for p, v in _age_files(tmp).items() if files.get(p) != v and v[0] != "pq"}
    assert len(changed) <= 1 and all("/db/" in p_ for p_ in changed), changed

def test_the_command_line_restores_both(old, monkeypatch, capsys):
    A, c, tmp, store, old_secret, before = old
    import getpass
    from vault import backup as BK, cli, web as VW
    new = upgrade_via_page(c, old_secret)
    after = BK.sealed_backup(str(VW.PATHS["db"]), None, kind="manual")[0]
    for name, key, out in ((before, new, "cb"), (after, new, "ca")):
        monkeypatch.setattr(getpass, "getpass", lambda prompt="", k=key: k)
        assert cli.main(["restore", name, str(tmp / out), "--from", str(store)]) == 0
        assert (tmp / out / "crm.db").exists()
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": old_secret)
    with pytest.raises(Exception):
        cli.main(["restore", before, str(tmp / "cb-old"), "--from", str(store)])

def test_the_bare_age_program_recovers_the_data_key_and_a_photo(old):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import datakey
    import photostore
    from vault import backup as BK, web as VW
    new = upgrade_via_page(c, old_secret)
    name = BK.sealed_backup(str(VW.PATHS["db"]), None, kind="manual")[0]
    keyfile = tmp / "master-key.txt"
    keyfile.write_text(new + "\n")
    age = os.path.join(AC.bin_dir(), "age")

    def age_d(path_or_bytes):
        if isinstance(path_or_bytes, bytes):
            return subprocess.run([age, "-d", "-i", str(keyfile)], input=path_or_bytes, capture_output=True, check=True).stdout
        return subprocess.run([age, "-d", "-i", str(keyfile), str(path_or_bytes)], capture_output=True, check=True).stdout
    tar = age_d(store / name)
    with tarfile.open(fileobj=io.BytesIO(tar)) as tf:
        ring = json.loads(tf.extractfile("keyring.json").read())
    assert age_d(base64.b64decode(ring["master"])) == datakey.dk()
    con = A.connect()
    r = con.execute("SELECT * FROM photo_files WHERE state='done' LIMIT 1").fetchone()
    con.close()
    m = json.loads(age_d(photostore.key_path(r["id"])))
    out = io.BytesIO()
    perennis.read_file_plain(photostore.path_of(r["id"]), m["id"], m["fkey"], out, size=m["size"])
    assert out.getvalue() == b"a" * 2000 or len(out.getvalue()) == 2000
    sealed = next(p for p in (store / "p").rglob("*.key"))
    m2 = json.loads(age_d(sealed))
    out2 = io.BytesIO()
    perennis.read_file_plain(sealed.with_suffix(".lap"), m2["id"], m2["fkey"], out2, size=m2["size"])
    assert out2.getvalue() in (b"A" * 3000, b"B" * 3000)

def test_a_studio_with_thousands_of_photos(tmp_path, monkeypatch):
    freeze_clock(monkeypatch)
    store = tmp_path / "store"; store.mkdir(); (store / ".vault-root").write_text("")
    (tmp_path / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(store)}}))
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    monkeypatch.delenv("CRM_KEYRING", raising=False)
    fresh_modules()
    import app as A
    import agecrypt as AC
    import photostore
    import pqupgrade
    import time
    from vault import web as VW
    monkeypatch.setattr(photostore, "PHOTOS_ROOT", tmp_path / "photos")
    monkeypatch.setattr(photostore, "ROOT", tmp_path / "photos" / "sealed")
    c = signed_in_client(A, classic=True)
    VW.PATHS.update(db=tmp_path / "crm.db", faces=tmp_path / "faces")
    old_secret = c.master_secret
    build_old_studio(A, tmp_path, photos=3000, sealed=200)
    capture_vault(A, store, old_secret)
    shas = photo_shas(A)
    new, _ = AC.generate_pq()
    crash_at("local:1700")
    with pytest.raises(Boom):
        pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    pqupgrade.HOOK[0] = None
    t = time.time()
    job = {}
    line = pqupgrade.run(A.connect, old_secret, new, job=job, password=TEST_PASSWORD)
    took = time.time() - t
    assert "3000 photos written again under new keys" in line and "all 3000 photos here opened" in line, line
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))
    assert photo_shas(A) == shas
    assert "200 sealed photos given new keys" in line, line
    VAULT_BEFORE.clear()
    print(f"3000 photos + 200 sealed: resumed upgrade took {took:.1f}s")

def test_an_unfinished_setup_comes_first_then_the_upgrade(old):
    A, c, tmp, store, old_secret, _ = old
    con = A.connect()
    con.execute("UPDATE settings SET value='0' WHERE key='setup_complete'")
    con.commit()
    con.close()
    r = c.get("/", environ_base=E)
    assert "/setup/" in r.location and "master-upgrade" not in r.location
    r2 = c.get(r.location, environ_base=E)
    assert r2.status_code == 200
    con = A.connect()
    con.execute("UPDATE settings SET value='1' WHERE key='setup_complete'")
    con.commit()
    con.close()
    assert c.get("/", environ_base=E).location.endswith("/security/master-upgrade")

KILL_POINTS = ["backup-check:opened", "vault:1:after", "rekey:swapped", "archive:uploaded", "vphoto:uploaded",
               "vphoto:swapped", "datakey:staged", "backup-after:opened", "reseal:uploaded"]

def _kill_child_at(tmp, point, old_secret, new):
    systmp = tmp / "systmp"; systmp.mkdir(exist_ok=True)
    script = tmp / "child.py"
    script.write_text(f"""
import os, signal, sys
sys.path.insert(0, {ROOT!r}); sys.path.insert(0, {os.path.join(ROOT, 'tests')!r})
os.environ["CRM_TESTING"] = "1"
import app as A, datakey, pqupgrade, photostore
from vault import web as VW
from pathlib import Path
datakey.set_unlocked(datakey.unwrap_password({TEST_PASSWORD!r})); A.on_unlock()
photostore.PHOTOS_ROOT = Path({str(tmp / 'photos')!r}); photostore.ROOT = photostore.PHOTOS_ROOT / "sealed"
VW.PATHS.update(db=Path({str(tmp / 'crm.db')!r}), faces=Path({str(tmp / 'faces')!r}))
def hook(p):
    if p == {point!r}:
        os.kill(os.getpid(), signal.SIGKILL)
pqupgrade.HOOK[0] = hook
pqupgrade.run(A.connect, sys.stdin.readline().strip(), sys.stdin.readline().strip(), password={TEST_PASSWORD!r})
print("NOT KILLED")
""")
    env = dict(os.environ, TMPDIR=str(systmp))
    p = subprocess.run([sys.executable, str(script)], input=f"{old_secret}\n{new}\n", capture_output=True, text=True,
                       env=env, timeout=300)
    assert p.returncode == -9, (p.returncode, p.stdout[-500:], p.stderr[-2000:])
    return systmp

def _key_material(A, secrets_, keys=(), fkeys=()):

    import datakey
    out = [s.encode() for s in secrets_] + [b"AGE-SECRET-KEY", b'"fkey"']
    for dk in set(keys) | {datakey.dk()}:
        out += [dk, dk.hex().encode(), base64.b64encode(dk)]
    con = A.connect()
    try:
        out += [r[0].encode() for r in con.execute("SELECT fkey FROM photo_files WHERE fkey != ''")]
    finally:
        con.close()
    return out + [f.encode() for f in fkeys]

def _plain_hits(root, needles):
    hits = []
    for p in Path(root).rglob("*"):
        if p.is_file() and not p.is_symlink() and p.name != "child.py":
            data = p.read_bytes()
            for n in needles:
                if n in data:
                    hits.append((str(p.relative_to(root)), n[:20]))
    return hits

@pytest.mark.parametrize("point", KILL_POINTS)
def test_a_kill_leaves_no_key_in_the_clear_anywhere(old, point, monkeypatch):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import pqupgrade
    import tempfile
    import datakey
    new, _ = AC.generate_pq()
    old_dk = datakey.dk()
    con = A.connect()
    old_fkeys = [r[0] for r in con.execute("SELECT fkey FROM photo_files WHERE fkey != ''")]
    con.close()
    systmp = _kill_child_at(tmp, point, old_secret, new)
    restart_like()
    needles = _key_material(A, [old_secret, new], keys=[old_dk], fkeys=old_fkeys)
    assert _plain_hits(tmp, needles) == []
    left = [p.name for p in systmp.iterdir() if p.name.startswith(pqupgrade.SCRATCH)]
    if point.endswith(":opened"):
        assert left
    monkeypatch.setattr(tempfile, "tempdir", str(systmp))
    pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    assert not [p.name for p in systmp.iterdir() if p.name.startswith(pqupgrade.SCRATCH)]
    assert _plain_hits(tmp, _key_material(A, [old_secret, new], keys=[old_dk], fkeys=old_fkeys)) == []
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))

def test_a_photo_that_doesnt_check_out_stops_it_and_the_rest_keep_their_keys(old, monkeypatch):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import datakey
    import photostore
    import pqdatakey
    import pqupgrade
    shas, old_dk = photo_shas(A), datakey.dk()
    real = photostore.rekey
    calls = [0]

    def spoiled(r, tmp_, new_hex):
        calls[0] += 1
        out = real(r, tmp_, new_hex)
        if calls[0] == 2:
            b = bytearray(tmp_.read_bytes()); b[-3] ^= 1; tmp_.write_bytes(bytes(b))
        return out
    monkeypatch.setattr(photostore, "rekey", spoiled)
    new, _ = AC.generate_pq()
    with pytest.raises(pqdatakey.Stopped, match="didn't open with its new key|came out different"):
        pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    assert datakey.dk() == old_dk and datakey.unwrap_password(TEST_PASSWORD) == old_dk
    assert_every_photo_opens(A)
    assert photo_shas(A) == shas
    assert not list(Path(tmp, "photos").rglob("*.rekey"))
    monkeypatch.setattr(photostore, "rekey", real)
    pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    assert_all_on_new(A, store, AC.parse_identity(new), AC.parse_identity(old_secret))
    assert photo_shas(A) == shas and datakey.dk() != old_dk

def test_a_backup_that_fails_its_check_is_kept_as_it_was_and_named(old, monkeypatch):
    A, c, tmp, store, old_secret, before = old
    import agecrypt as AC
    import jobs
    import pqdatakey
    outside = (store / before).read_bytes()
    real = pqdatakey._members
    monkeypatch.setattr(pqdatakey, "_members", lambda src, new_id: dict(real(src, new_id), extra="x"))
    new = upgrade_via_page(c, old_secret)
    j = jobs.JOBS["pq-upgrade"]
    assert j["state"] == "done", j
    assert f"kept as they were, named: {before}: the new copy didn't match the original" in j["message"]
    assert (store / before).read_bytes() == outside
    assert not (store / (before + pqdatakey.NEW_SUFFIX)).exists()
    banner = html.unescape(c.get("/", environ_base=E).get_data(as_text=True))
    assert "1 earlier backup is still sealed to your old master key" in banner
    from vault import backup as BK
    BK.restore(before, old_secret, str(tmp / "r-old"))

def test_earlier_backups_on_every_location_are_sealed_again(old, monkeypatch):

    A, c, tmp, store, old_secret, before = old
    import agecrypt as AC
    import jobs
    from vault import backends as B, sync as SY
    (tmp / "second").mkdir()
    (tmp / "second" / ".vault-root").write_text("")
    second = B.LocalBackend(str(tmp / "second"))
    second.versioning = lambda: "Enabled"
    second.bucket = "studio-backups"
    monkeypatch.setattr(SY, "second_backend", lambda: second)
    con = A.connect()
    SY.run(con, B.LocalBackend(str(store)), second)
    con.close()
    assert AC.kind_of(second_bytes(second, before)) == "x25519"
    new = upgrade_via_page(c, old_secret)
    j = jobs.JOBS["pq-upgrade"]
    assert j["state"] == "done", j
    for where in (store, tmp / "second"):
        blob = (Path(where) / before).read_bytes()
        assert AC.kind_of(blob) == "pq"
        AC.decrypt(blob, [AC.parse_identity(new)])
    assert "on the second location replaced" in j["message"]
    assert "your S3 bucket studio-backups keeps old versions of files (versioning is enabled)" in j["message"]

def second_bytes(bk, name):
    import io as io_
    b = io_.BytesIO()
    bk.get_stream(name, b)
    return b.getvalue()

def test_without_the_old_key_earlier_backups_wait_with_a_reminder(old):
    A, c, tmp, store, old_secret, before = old
    import agecrypt as AC
    import jobs
    new = upgrade_via_page(c, None)
    j = jobs.JOBS["pq-upgrade"]
    assert j["state"] == "done", j
    assert "still sealed to the old master key (it wasn't given)" in j["message"]
    assert AC.kind_of((store / before).read_bytes()) == "x25519"
    banner = html.unescape(c.get("/", environ_base=E).get_data(as_text=True))
    assert "earlier backup is still sealed to your old master key" in banner
    c.post("/security/master-upgrade", data={"act": "resume", "new": new, "old": old_secret}, environ_base=E)
    assert jobs.JOBS["pq-upgrade"]["state"] == "done", jobs.JOBS["pq-upgrade"]
    assert AC.kind_of((store / before).read_bytes()) == "pq"
    assert "still sealed to your old master key" not in html.unescape(c.get("/", environ_base=E).get_data(as_text=True))

def test_a_wrong_password_starts_nothing(old):
    A, c, tmp, store, old_secret, _ = old
    import datakey
    import pqupgrade
    ring = datakey.KEYRING.read_text()
    r = c.post("/security/master-upgrade", data={"act": "check", "old": old_secret, "password": "not it"}, environ_base=E)
    assert "That isn't your password" in html.unescape(r.get_data(as_text=True))
    assert datakey.KEYRING.read_text() == ring and not pqupgrade.STATE and not pqupgrade.under_way()

def test_the_summary_says_to_delete_old_snapshots_and_names_zfs(old, monkeypatch, tmp_path):
    A, c, tmp, store, old_secret, _ = old
    import jobs
    import pqupgrade
    mounts = tmp_path / "mounts"
    mounts.write_text(f"tank/apps/lumenaureum {tmp} zfs rw,xattr 0 0\nproc /proc proc rw 0 0\n")
    real_open = open

    def fake_open(path, *a, **kw):
        return real_open(mounts, *a, **kw) if path == "/proc/self/mounts" else real_open(path, *a, **kw)
    monkeypatch.setattr("builtins.open", fake_open)
    assert pqupgrade.fs_type(tmp / "crm.db") == "zfs"
    upgrade_via_page(c, old_secret)
    msg = jobs.JOBS["pq-upgrade"]["message"]
    assert "Your studio's data is on ZFS" in msg and pqupgrade.SNAPSHOT_WORDS.rstrip(".") in msg
    page = html.unescape(c.get("/security/master-upgrade", environ_base=E).get_data(as_text=True))
    assert page.count(pqupgrade.SNAPSHOT_WORDS.rstrip(".")) == 1
    assert page.count("Your studio's data is on ZFS") == 1
    assert pqupgrade.SNAPSHOT_WORDS.rstrip(".") in msg

def test_the_summary_line_drops_only_its_snapshot_sentence():
    import pqupgrade
    assert pqupgrade.without_snapshot_words("Upgraded; 3 photos. " + pqupgrade.SNAPSHOT_WORDS) == "Upgraded; 3 photos."
    zfs = "Upgraded. Your studio's data is on ZFS: its snapshots keep the old copies. " + pqupgrade.SNAPSHOT_WORDS
    assert pqupgrade.without_snapshot_words(zfs) == "Upgraded."
    assert pqupgrade.without_snapshot_words("Upgraded.") == "Upgraded."

def test_old_photo_copies_left_on_a_location_before_a_second_one_are_removed(old, monkeypatch):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import jobs
    import photostore
    from vault import backends as B, sync as SY
    (tmp / "second").mkdir()
    (tmp / "second" / ".vault-root").write_text("")
    second = B.LocalBackend(str(tmp / "second"))
    monkeypatch.setattr(SY, "second_backend", lambda: second)
    con = A.connect()
    photostore.mirror_pass(con, second)
    ids = [r[0] for r in con.execute("SELECT id FROM photo_files WHERE state='done'")]
    con.close()
    keep = ids[0]
    photostore.path_of(keep).rename(tmp / "kept-aside.lap")
    assert all((store / photostore.MIRROR / f"{f}.key").exists() for f in ids)
    upgrade_via_page(c, old_secret)
    j = jobs.JOBS["pq-upgrade"]
    assert j["state"] == "done", j
    assert f"{len(ids) - 1} old photo cop" in j["message"] and "removed" in j["message"]
    for f in ids:
        left = (store / photostore.MIRROR / f"{f}.key").exists()
        assert left == (f == keep), f
    assert AC.kind_of((store / photostore.MIRROR / f"{keep}.key").read_bytes()) == "x25519"

def test_a_run_never_removes_the_scratch_folder_another_run_is_checking_in(tmp_path, monkeypatch):

    import tempfile
    import pqupgrade
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    busy, held = pqupgrade._scratch(pqupgrade.SCRATCH[0])
    (Path(busy) / "r").mkdir()
    (Path(busy) / "r" / "crm.db").write_bytes(b"x")
    left = Path(tempfile.mkdtemp(prefix=pqupgrade.SCRATCH[1]))
    (left / pqupgrade.IN_USE).write_text("")
    fresh = Path(tempfile.mkdtemp(prefix=pqupgrade.SCRATCH[1]))
    stale = Path(tempfile.mkdtemp(prefix=pqupgrade.SCRATCH[0]))
    os.utime(stale, (1, 1))
    env = dict(os.environ, TMPDIR=str(tmp_path), CRM_TESTING="1")
    out = subprocess.run([sys.executable, "-c", "import pqupgrade; pqupgrade.clear_scratch()"], cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert (Path(busy) / "r" / "crm.db").exists()
    assert not left.exists() and fresh.exists() and not stale.exists()
    pqupgrade.clear_scratch()
    assert (Path(busy) / "r" / "crm.db").exists() and fresh.exists()
    pqupgrade._drop_scratch(busy, held)
    assert not Path(busy).exists()

