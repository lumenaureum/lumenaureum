import base64
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time

import pytest
from latens_arca import perennis

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import TEST_PASSWORD, made_up_addresses_are_clients
from test_pq_upgrade import (
    VAULT_BEFORE, Boom, crash_at, old, restart_like, upgrade_via_page)
from test_vault_command_line import RECOVERY, _owner, _password_and_code, _run, install
from test_auth import PW, claim, client, finish_setup, restart

E = {"REMOTE_ADDR": "127.0.0.1"}
OWNER_TOTP = "JBSWY3DPEHPK3PXP"

def _text(h):
    return " ".join(html.unescape(re.sub(r"<style.*?</style>|<[^>]+>", " ", h, flags=re.S)).split())

def _archives(A):
    con = A.connect()
    try:
        return [n for (n,) in con.execute("""SELECT name FROM vault_objects WHERE kind='session' AND session_id=3
                                             AND deleted IS NULL ORDER BY id""")]
    finally:
        con.close()

def _damage_second(A, store):

    names = _archives(A)
    blob = (store / names[1]).read_bytes()
    (store / names[1]).write_bytes(blob[:-40])
    VAULT_BEFORE.clear()
    return names, blob

def _row(A, sid=3):
    con = A.connect()
    try:
        return con.execute("SELECT pub, wrapped, old_pub, old_wrapped FROM vault_keys WHERE session_id=?",
                           (sid,)).fetchone()
    finally:
        con.close()

def _named_key(store, archive, master):

    import agecrypt as AC
    m = json.loads(AC.decrypt((store / (archive + ".key")).read_bytes(), [AC.parse_identity(master)]))
    ident = AC.parse_identity(AC.decrypt(base64.b64decode(m["wrapped"]), [AC.parse_identity(master)]).decode())
    return ident, ident.public()

def _waiting(A):
    con = A.connect()
    try:
        return con.execute("SELECT key FROM settings WHERE key LIKE 'pq_sess_next:%'").fetchall()
    finally:
        con.close()

def test_the_reviewers_scenario_a_partly_moved_session_survives_a_new_master_key(old, tmp_path):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import jobs
    from vault import keys as K, seal as S, web as VW
    names, _blob = _damage_second(A, store)
    new = upgrade_via_page(c, old_secret)
    j = jobs.JOBS["pq-upgrade"]
    assert j["state"] == "done", j
    assert "1 session only partly moved (session 3)" in j["message"], j["message"]
    pub, wrapped, old_pub, old_w = _row(A)
    assert AC.is_pq_public(pub) and old_pub and not AC.is_pq_public(old_pub) and old_w
    assert not _waiting(A)

    moved_id, moved_pub = _named_key(store, names[0], new)
    assert moved_pub == pub and AC.decrypt((store / names[0]).read_bytes(), [moved_id])
    assert _named_key(store, names[1], new)[1] == old_pub

    today = _text(c.get("/", environ_base=E).get_data(as_text=True))
    assert "Sealed session 3" in today and "only partly moved" in today and "remove-archive" in today, today[:3000]

    src = tmp / "late3"; src.mkdir(); (src / "late.txt").write_text("late")
    con = A.connect()
    try:
        late = S.seal_session(con, 3, [str(src)], VW.store_backends())
    finally:
        con.close()
    assert AC.kind_of((store / late).read_bytes()) == "pq" and _named_key(store, late, new)[1] == pub

    sec2, pub2 = K.generate_master()
    VW.replace_with_old(A.connect, new, pub2)
    con = A.connect()
    try:
        moved, left = S.rewrap_key_files(con, new, pub2, VW.store_backends())
    finally:
        con.close()
    assert left == 0 and moved >= 3
    del new
    bk = VW.store_backends()[0]
    for k, name in enumerate([names[0], late]):
        S.open_orphan(name, sec2, bk, str(tmp_path / f"orphan{k}"))
    assert sorted(p.name for p in tmp_path.glob("orphan*/*/*.txt")) == ["a.txt", "late.txt"]
    assert _named_key(store, names[1], sec2)[1] == old_pub
    con = A.connect()
    try:
        ids = K.session_identities(con, 3, sec2)
        assert [i.public() for i in ids] == [pub, old_pub]
        S.destroy_session(con, 3, VW.store_backends())
    finally:
        con.close()
    assert _row(A) is None and not _waiting(A)

def test_repairing_the_archive_lets_the_move_finish(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import jobs
    names, blob = _damage_second(A, store)
    new = upgrade_via_page(c, old_secret)
    p_ = _text(c.get("/security/master-upgrade", environ_base=E).get_data(as_text=True))
    assert "Session 3 is only partly moved" in p_ and " Continue " in p_
    (store / names[1]).write_bytes(blob)
    c.post("/security/master-upgrade", data={"act": "resume", "new": new, "password": TEST_PASSWORD}, environ_base=E)
    assert jobs.JOBS["pq-upgrade"]["state"] == "done", jobs.JOBS["pq-upgrade"]
    pub, _w, old_pub, old_w = _row(A)
    assert AC.is_pq_public(pub) and old_pub is None and old_w is None
    for name in names:
        assert AC.kind_of((store / name).read_bytes()) == "pq"
        assert _named_key(store, name, new)[1] == pub
    assert "only partly moved" not in _text(c.get("/", environ_base=E).get_data(as_text=True))

def test_removing_the_damaged_archive_from_the_command_line_lets_the_move_finish(old, monkeypatch):

    A, c, tmp, store, old_secret, _ = old
    import jobs
    from vault import cli
    names, _blob = _damage_second(A, store)
    new = upgrade_via_page(c, old_secret)
    monkeypatch.setattr(cli, "DB", str(tmp / "crm.db"))
    from werkzeug.security import generate_password_hash
    con = A.connect()
    try:
        con.execute("UPDATE users SET recovery=? WHERE id=1",
                    (json.dumps([generate_password_hash(c_) for c_ in RECOVERY]),))
        con.commit()
    finally:
        con.close()
    ask = _password_and_code()
    monkeypatch.setattr(cli.getpass, "getpass", ask)
    with pytest.raises(SystemExit) as e:
        _run(cli, ["remove-archive", names[0]])
    assert "is whole" in str(e.value) and (store / names[0]).exists()
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "000000" if "two-factor" in prompt.lower() else
                        TEST_PASSWORD)
    with pytest.raises(SystemExit):
        _run(cli, ["remove-archive", names[1]])
    assert (store / names[1]).exists()
    monkeypatch.setattr(cli.getpass, "getpass", ask)
    code, out = _run(cli, ["remove-archive", names[1]])
    assert code == 0 and not (store / names[1]).exists() and not (store / (names[1] + ".key")).exists()
    con = A.connect()
    try:
        assert not con.execute("SELECT 1 FROM vault_objects WHERE name IN (?, ?) AND deleted IS NULL",
                               (names[1], names[1] + ".key")).fetchone()
        hist = [a for (a,) in con.execute("SELECT action FROM audit WHERE action LIKE 'Removed a damaged archive%'")]
    finally:
        con.close()
    assert len(hist) == 1 and names[1] not in hist[0]
    c.post("/security/master-upgrade", data={"act": "resume", "new": new, "password": TEST_PASSWORD}, environ_base=E)
    assert jobs.JOBS["pq-upgrade"]["state"] == "done", jobs.JOBS["pq-upgrade"]
    assert _row(A)[3] is None

def _assert_session_opens(A, store, master):

    import agecrypt as AC
    from vault import keys as K
    con = A.connect()
    try:
        ids = K.session_identities(con, 3, master)
    finally:
        con.close()
    import pqvault
    con = A.connect()
    try:
        nxt = pqvault.pending_identity(con, 3, AC.parse_identity(master))
    finally:
        con.close()
    ids += [nxt] if nxt else []
    AC.decrypt((store / _archives(A)[0]).read_bytes(), ids)

@pytest.mark.parametrize("point", ["archive:keyfile", "session:half"])
def test_a_crash_where_a_session_becomes_partly_moved_carries_on(old, point):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import pqupgrade
    _damage_second(A, store)
    new, _ = AC.generate_pq()
    crash_at(point)
    with pytest.raises(Boom):
        pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    pqupgrade.HOOK[0] = None
    restart_like()
    _assert_session_opens(A, store, new)
    line = pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD)
    assert "only partly moved (session 3)" in line, line
    assert _row(A)[2] and not _waiting(A)
    _assert_session_opens(A, store, new)

def test_a_crash_while_the_move_finishes_carries_on(old):
    A, c, tmp, store, old_secret, _ = old
    import pqupgrade
    names, blob = _damage_second(A, store)
    new = upgrade_via_page(c, old_secret)
    (store / names[1]).write_bytes(blob)
    for point in ("archive:replaced", "session:swapped"):
        crash_at(point)
        with pytest.raises(Boom):
            pqupgrade.run(A.connect, None, new, password=TEST_PASSWORD)
        pqupgrade.HOOK[0] = None
        restart_like()
        _assert_session_opens(A, store, new)
    pqupgrade.run(A.connect, None, new, password=TEST_PASSWORD)
    assert _row(A)[2] is None and not _waiting(A)

def _child(tmp, point, body):
    script = tmp / "child.py"
    script.write_text(f"""
import os, signal, sys
sys.path.insert(0, {ROOT!r}); sys.path.insert(0, {os.path.join(ROOT, 'tests')!r})
os.environ["CRM_TESTING"] = "1"
import app as A, datakey, pqupgrade, photostore
from vault import backends as B, web as VW
from pathlib import Path
datakey.set_unlocked(datakey.unwrap_password({TEST_PASSWORD!r})); A.on_unlock()
photostore.PHOTOS_ROOT = Path({str(tmp / 'photos')!r}); photostore.ROOT = photostore.PHOTOS_ROOT / "sealed"
VW.PATHS.update(db=Path({str(tmp / 'crm.db')!r}), faces=Path({str(tmp / 'faces')!r}))
seen = [0]
def hook(p):
    if p == {point!r}:
        os.kill(os.getpid(), signal.SIGKILL)
pqupgrade.HOOK[0] = hook
old_, new_ = sys.stdin.readline().strip(), sys.stdin.readline().strip()
{body}
print("NOT KILLED")
""")
    return script

def _kill(tmp, script, old_secret, new):
    p = subprocess.run([sys.executable, str(script)], input=f"{old_secret}\n{new}\n", capture_output=True, text=True,
                       env=dict(os.environ), timeout=300)
    assert p.returncode == -9, (p.returncode, p.stdout[-500:], p.stderr[-2000:])

def test_a_kill_where_a_session_becomes_partly_moved_is_carried_on_at_the_next_sign_in(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import jobs
    _damage_second(A, store)
    new, _ = AC.generate_pq()
    _kill(tmp, _child(tmp, "session:half", "pqupgrade.run(A.connect, old_, new_, password=" + repr(TEST_PASSWORD) + ")"),
          old_secret, new)
    restart_like()
    _assert_session_opens(A, store, new)
    c.post("/security/master-upgrade", data={"act": "resume", "new": new, "old": old_secret, "password": TEST_PASSWORD},
           environ_base=E)
    assert jobs.JOBS["pq-upgrade"]["state"] == "done", jobs.JOBS["pq-upgrade"]
    assert _row(A)[2] and not _waiting(A)
    _assert_session_opens(A, store, new)

def test_a_new_master_key_without_the_old_one_keeps_a_partly_moved_session_closed_and_whole(old):

    A, c, tmp, store, old_secret, _ = old
    from vault import keys as K
    _damage_second(A, store)
    upgrade_via_page(c, old_secret)
    _p, wrapped, _op, old_w = _row(A)
    con = A.connect()
    try:
        K.replace_lost_master(con, K.generate_master()[1])
        lost = con.execute("SELECT lost_wrapped FROM vault_keys WHERE session_id=3").fetchone()[0]
    finally:
        con.close()
    assert wrapped in lost and old_w in lost and _row(A)[2] is None and not _waiting(A)

def _second_vault_location(A, tmp, store):

    from vault import backends as B
    s2 = tmp / "store2"
    shutil.copytree(store, s2)
    con = A.connect()
    try:
        for row in con.execute("""SELECT session_id, kind, name, size, sha256, created FROM vault_objects
                                  WHERE deleted IS NULL AND kind IN ('photo', 'photo-key')""").fetchall():
            con.execute("""INSERT INTO vault_objects (session_id, kind, name, backend, size, sha256, created)
                           VALUES (?,?,?,?,?,?,?)""", (row[0], row[1], row[2], "nas2", row[3], row[4], row[5]))
        con.commit()
    finally:
        con.close()
    b2 = B.LocalBackend(str(s2))
    b2.kind = "nas2"
    return b2, s2

def _photo_on(store, r, master):

    import agecrypt as AC
    import photostore
    name = photostore.vault_name(r)
    m = json.loads(AC.decrypt((store / (name[:-4] + ".key")).read_bytes(), [AC.parse_identity(master)]))
    try:
        perennis.read_file_plain(store / name, r["id"], m["fkey"], io.BytesIO(), size=r["size"])
        return m["fkey"], True
    except Exception:
        return m["fkey"], False

def _sealed_rows(A):
    con = A.connect()
    try:
        return con.execute("SELECT * FROM photo_files WHERE state='sealed' ORDER BY rowid").fetchall()
    finally:
        con.close()

def test_a_kill_between_the_two_locations_swaps_is_finished_on_both(old):
    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    from vault import web as VW
    b2, s2 = _second_vault_location(A, tmp, store)
    before = {r["id"]: _photo_on(store, r, old_secret)[0] for r in _sealed_rows(A)}
    new, _ = AC.generate_pq()
    body = ("b2 = B.LocalBackend(" + repr(str(s2)) + "); b2.kind = 'nas2'\n"
            "pqupgrade.run(A.connect, old_, new_, password=" + repr(TEST_PASSWORD) +
            ", backends=[VW.store_backends()[0], b2])")
    _kill(tmp, _child(tmp, "vphoto:keyed", body), old_secret, new)
    restart_like()
    line = pqupgrade_run(A, old_secret, new, [VW.store_backends()[0], b2])
    assert "on one location still on the old key" not in line, line
    for r in _sealed_rows(A):
        k1, ok1 = _photo_on(store, r, new)
        k2, ok2 = _photo_on(s2, r, new)
        assert ok1 and ok2 and k1 == k2 != before[r["id"]], r["name"]
        for st in (store, s2):
            import photostore
            with pytest.raises(Exception):
                perennis.read_file_plain(st / photostore.vault_name(r), r["id"], before[r["id"]], io.BytesIO(),
                                           size=r["size"])
    assert not list(store.rglob("*.pq-new")) and not list(s2.rglob("*.pq-new"))

def pqupgrade_run(A, old_secret, new, backends):
    import pqupgrade
    return pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD, backends=backends)

def test_a_location_that_cant_be_finished_is_named_not_counted_as_done(old):

    A, c, tmp, store, old_secret, _ = old
    import agecrypt as AC
    import pqupgrade
    from vault import web as VW
    b2, s2 = _second_vault_location(A, tmp, store)
    new, _ = AC.generate_pq()
    bks = [VW.store_backends()[0], b2]
    crash_at("vphoto:keyed")
    with pytest.raises(Boom):
        pqupgrade_run(A, old_secret, new, bks)
    pqupgrade.HOOK[0] = None
    for p in s2.rglob("*.pq-new"):
        p.unlink()
    restart_like()
    line = pqupgrade_run(A, old_secret, new, bks)
    first = _sealed_rows(A)[0]
    import photostore
    assert "1 on one location still on the old key, named" in line and photostore.vault_name(first) in line, line
    k1, _ = _photo_on(store, first, new)
    k2, ok2 = _photo_on(s2, first, new)
    assert ok2 and k2 != k1

def _pem(hex_, curve):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    k = ec.derive_private_key(int(hex_, 16), curve)
    return k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                           serialization.NoEncryption()).decode()

def _history(A, like):
    con = A.connect()
    try:
        return [a for (a,) in con.execute("SELECT action FROM audit WHERE action LIKE ?", (like,))]
    finally:
        con.close()

def test_the_studio_key_export_asks_for_two_factor_and_writes_history(install, monkeypatch, tmp_path):
    A, cli, datakey, secret, store = install
    import studiokey
    datakey.set_unlocked(datakey.unwrap_password(TEST_PASSWORD))
    con = A.connect()
    _owner(con)
    studiokey.current_pem(*studiokey.db_access(con))
    con.close()
    datakey.lock()
    out_file = tmp_path / "secret-name-studio.pem"
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "123456" if "two-factor" in prompt.lower() else
                        TEST_PASSWORD)
    with pytest.raises(SystemExit):
        _run(cli, ["studio-key", str(out_file)])
    assert not out_file.exists() and not _history(A, "Studio message key%")
    monkeypatch.setattr(cli.getpass, "getpass", _password_and_code())
    code, out = _run(cli, ["studio-key", str(out_file)])
    assert code == 0 and out_file.read_text().startswith("-----BEGIN PRIVATE KEY-----")
    hist = _history(A, "Studio message key%")
    assert len(hist) == 1 and hist[0].startswith("Studio message key exported to a file")
    assert "secret-name" not in hist[0] and str(tmp_path) not in hist[0]

def test_older_exports_every_earlier_key_and_the_decoder_opens_old_messages(install, monkeypatch, tmp_path):

    A, cli, datakey, secret, store = install
    import importlib.util
    from latens_arca import signata
    import studiokey
    from cryptography.hazmat.primitives.asymmetric import ec
    v1 = json.load(open(os.path.join(ROOT, "tests", "vectors", "sealed-v1.json")))
    v2 = json.load(open(os.path.join(ROOT, "tests", "vectors", "sealed-v2.json")))
    p256 = _pem(v1["keys"]["recipient_private_hex"], ec.SECP256R1())
    p384_old = _pem(v2["keys"]["other_recipient_private_hex"], ec.SECP384R1())
    datakey.set_unlocked(datakey.unwrap_password(TEST_PASSWORD))
    con = A.connect()
    _owner(con)
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (studiokey.OLDER, p256))
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (studiokey.OLD_LIST, json.dumps([p384_old])))
    con.commit()
    con.close()
    datakey.lock()
    monkeypatch.setattr(cli.getpass, "getpass", _password_and_code())
    out_file = tmp_path / "earlier.pem"
    code, out = _run(cli, ["studio-key", str(out_file), "--older"])
    text = out_file.read_text()
    assert code == 0 and text.count("-----BEGIN PRIVATE KEY-----") == 2 and (out_file.stat().st_mode & 0o777) == 0o600
    labels = [ln for ln in text.splitlines() if ln.startswith("# Lumen Aureum earlier studio key")]
    assert len(labels) == 2 and "1 of 2" in labels[0] and "P-256, LAS1" in labels[0] and "P-384, LAS2" in labels[1]
    assert "Studio message keys exported to a file: 2 earlier keys" in _history(A, "Studio message key%")[0]
    spec = importlib.util.spec_from_file_location("la_decode", os.path.join(ROOT, "reference", "la_decode.py"))
    la = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(la)
    vec = next(x for x in v1["valid"] if x["name"] == "inquiry-typical")
    f1 = tmp_path / "old.las"
    f1.write_bytes(bytes.fromhex(vec["envelope_hex"]))
    work = tmp_path / "work"; work.mkdir()
    monkeypatch.chdir(work)
    assert la.main(["signata", "decode", str(f1), "--purpose", "inquiry", "--studio-key", str(out_file),
                    "--out", "o1.json"]) == 0
    assert (work / "o1.json").read_bytes() == bytes.fromhex(vec["plaintext_hex"])
    env = signata.seal_studio("inquiry", studiokey.public_raw(p384_old), b'{"v":1,"id":"' + b"cd" * 16 + b'"}')
    f2 = tmp_path / "kept.las"
    f2.write_bytes(env)
    assert la.main(["signata", "decode", str(f2), "--purpose", "inquiry", "--studio-key", str(out_file),
                    "--out", "o2.json"]) == 0
    assert (work / "o2.json").read_bytes() == b'{"v":1,"id":"' + b"cd" * 16 + b'"}'

def _profile(size_extra=0, tags=None):

    tags = tags if tags is not None else [(b"desc", b"x" * 40)]
    table = 132 + 12 * len(tags)
    data, entries, off = b"", b"", table
    for sig, body in tags:
        entries += sig + off.to_bytes(4, "big") + len(body).to_bytes(4, "big")
        data += body
        off += len(body)
    size = table + len(data) + size_extra
    head = bytearray(128)
    head[0:4] = size.to_bytes(4, "big")
    head[12:16] = b"mntr"; head[16:20] = b"RGB "; head[20:24] = b"XYZ "; head[36:40] = b"acsp"
    return bytes(head) + len(tags).to_bytes(4, "big") + entries + data + b"\0" * size_extra

def _jpeg(icc=None):
    from PIL import Image
    b = io.BytesIO()
    kw = {"icc_profile": icc} if icc is not None else {}
    Image.new("RGB", (64, 48), (200, 30, 40)).save(b, "JPEG", **kw)
    return b.getvalue()

def _icc_of(data):
    from PIL import Image
    return Image.open(io.BytesIO(data)).info.get("icc_profile")

def test_a_sound_color_profile_goes_out_bit_for_bit():
    import arca
    from PIL import ImageCms
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    raw = _jpeg(srgb)
    assert arca.full_size_photo(raw) == raw
    big = _profile(tags=[(b"desc", b"d" * 20), (b"A2B0", bytes(range(256)) * 400)])
    raw2 = _jpeg(big)
    assert raw2.count(b"ICC_PROFILE\0") == 2
    out = arca.full_size_photo(raw2)
    assert out == raw2 and _icc_of(out) == big

def test_anything_after_the_declared_profile_size_is_cut_off():
    import arca
    from PIL import ImageCms
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    raw = _jpeg(srgb + b"Jane Q. Photographer, 555-0100, jane@example.com")
    out = arca.full_size_photo(raw)
    assert b"Jane" not in out and _icc_of(out) == srgb
    assert arca._jpeg_split(out)[1] == arca._jpeg_split(raw)[1]

@pytest.mark.parametrize("bad", ["text", "no-acsp", "size-too-big", "tag-out-of-bounds", "too-many-tags"])
def test_a_forged_color_profile_makes_the_photo_go_out_made_again(bad):
    import arca
    good = _profile()
    prof = {"text": b"Taken by Jane Q. Photographer at 12 Elm St " * 4,
            "no-acsp": good[:36] + b"xxxx" + good[40:],
            "size-too-big": (len(good) + 500).to_bytes(4, "big") + good[4:],
            "tag-out-of-bounds": good[:136] + (10 ** 6).to_bytes(4, "big") + good[140:],
            "too-many-tags": good[:128] + (5000).to_bytes(4, "big") + good[132:]}[bad]
    raw = _jpeg(prof)
    with pytest.raises(ValueError):
        arca.full_size_photo(raw)

def test_profile_chunks_out_of_order_or_missing_are_refused():
    import arca
    big = _profile(tags=[(b"A2B0", b"q" * 100000)])
    raw = _jpeg(big)
    at = raw.index(b"ICC_PROFILE\0\x02\x02") - 4
    ln = int.from_bytes(raw[at + 2:at + 4], "big")
    missing = raw[:at] + raw[at + 2 + ln:]
    assert missing.count(b"ICC_PROFILE\0") == 1
    with pytest.raises(ValueError):
        arca.full_size_photo(missing)
    with pytest.raises(ValueError):
        arca._icc_clean([(0, b"ICC_PROFILE\0\x01\x02" + big[:500]), (1, b"ICC_PROFILE\0\x01\x02" + big[500:])])
    assert arca._icc_clean([(1, b"ICC_PROFILE\0\x02\x02" + big[65519:]), (0, b"ICC_PROFILE\0\x01\x02" + big[:65519])]) \
        == [b"ICC_PROFILE\0\x01\x02" + big[:65519], b"ICC_PROFILE\0\x02\x02" + big[65519:]]

def test_the_sealed_file_path_remakes_a_photo_with_a_forged_profile(monkeypatch):

    import arca_session
    import photostore
    raw = _jpeg(b"ICC_PROFILE junk that is not a profile at all, with a name in it: Jane")
    monkeypatch.setattr(photostore, "plain_bytes", lambda row: raw)
    name, out = arca_session._sealed_photo({"name": "x.jpg"}, True)
    assert b"Jane" not in out and out != raw and out[:2] == b"\xff\xd8"

def _attempt(c, code, ip):
    env = {"REMOTE_ADDR": ip}
    c.post("/login", data=dict(email="owner@example.com", password=PW), environ_base=env)
    return c.post("/login/2fa", data=dict(code=code), environ_base=env)

def test_wrong_codes_from_many_addresses_hit_an_account_ceiling_that_the_owner_can_wait_out(client, monkeypatch):
    A, c = client
    made_up_addresses_are_clients(monkeypatch)
    freeze_clock(monkeypatch)
    secret, _, _ = claim(c, A)
    finish_setup(A)
    A, c = restart()
    auth_ = sys.modules["auth"]
    T = [time.time()]
    monkeypatch.setattr(auth_.time, "time", lambda: T[0])
    sent = []
    import locknotice
    monkeypatch.setattr(locknotice, "read_config", lambda: {"server": "https://ntfy.example.com", "topic": "t1"})
    monkeypatch.setattr(locknotice, "_post", lambda url, body, headers: sent.append((url, body.decode(), headers)))

    def joined():
        t_ = A.app.config.get("code_notice_thread")
        if t_ is not None:
            t_.join(10)
        return sent
    for i in range(10):
        r = _attempt(c, "000000", f"10.0.{i}.1")
        assert b"didn't work" in r.data
        T[0] += 1
    assert len(joined()) == 1
    url, body, headers = sent[0]
    assert headers["Title"] == "Sign-in codes" and "10 wrong two-factor codes" in body and "http" not in body
    right = auth_.totp(secret, at=T[0])
    r = _attempt(c, right, "10.1.0.1")
    assert b"Too many wrong codes" in r.data and b"in a minute" in r.data
    assert not sys.modules["datakey"].is_unlocked()
    T[0] += 31
    r = _attempt(c, "000000", "10.1.0.2")
    assert b"didn't work" in r.data
    assert len(joined()) == 1
    T[0] += 59
    assert b"Too many wrong codes" in _attempt(c, "000000", "10.1.0.3").data
    for k in range(9):
        T[0] += 2000
        assert b"didn't work" in _attempt(c, "000000", f"10.2.{k}.1").data
        joined()
    assert len(sent) == 5
    T[0] += 899
    assert b"Too many wrong codes" in _attempt(c, "000000", "10.3.0.1").data
    T[0] += 2
    right = auth_.totp(secret, at=T[0])
    r = _attempt(c, right, "10.3.0.2")
    assert r.status_code == 302 and sys.modules["datakey"].is_unlocked()
    assert not A.app.config["code_ceiling"].fails

def test_the_ceiling_waits_double_and_stop_at_fifteen_minutes(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    from helpers import fresh_modules
    fresh_modules()
    import auth
    T = [1_000_000.0]
    monkeypatch.setattr(auth.time, "time", lambda: T[0])
    cc = auth.CodeCeiling()
    told = [cc.fail() for _ in range(9)]
    assert not any(told) and cc.wait() == 0
    assert cc.fail() is True and cc.wait() == 30
    waits = []
    for _ in range(8):
        T[0] += cc.wait()
        cc.fail()
        waits.append(cc.wait())
    assert waits == [60, 120, 240, 480, 900, 900, 900, 900]
    T[0] += 24 * 3600 + 1
    assert cc.wait() == 0
    cc.fail()
    cc.ok()
    assert cc.wait() == 0 and not cc.fails

def test_a_password_holding_the_studio_name_is_changed_right_after_two_factor(client, monkeypatch):

    A, c = client
    freeze_clock(monkeypatch)
    import auth
    pw = "harlowphoto river stone lamp"
    secret, _, _ = claim(c, A, pw=pw)
    finish_setup(A)
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('studio_name', 'Harlow Photo')")
    con.commit()
    con.close()
    A, c = restart()
    c.post("/login", data=dict(email="owner@example.com", password=pw), environ_base=E)
    r = c.post("/login/2fa", data=dict(code=auth.totp(secret, at=time.time() + 30)), environ_base=E)
    assert "/security" in r.location
    with c.session_transaction() as s:
        assert s.get("pw_change")
    import datakey
    assert not any("letters" in v[2] for v in datakey._state["pending"].values())

def test_a_password_without_the_studio_name_signs_in_as_usual(client, monkeypatch):
    A, c = client
    freeze_clock(monkeypatch)
    import auth
    secret, _, _ = claim(c, A)
    finish_setup(A)
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('studio_name', 'Harlow Photo')")
    con.commit()
    con.close()
    A, c = restart()
    c.post("/login", data=dict(email="owner@example.com", password=PW), environ_base=E)
    r = c.post("/login/2fa", data=dict(code=auth.totp(secret, at=time.time() + 30)), environ_base=E)
    assert "/security" not in r.location
    with c.session_transaction() as s:
        assert not s.get("pw_change")

def test_the_rule_is_the_same_function_everywhere():
    import auth
    assert auth.password_problem("harlowphoto river stone lamp", "", "Harlow Photo") == \
        "Don't use your studio's name in your password."
    assert auth.name_in_password(auth._letters("harlowphoto river stone lamp"), "Harlow Photo")
    assert not auth.name_in_password(auth._letters("river stone lamp harbor"), "Harlow Photo")

