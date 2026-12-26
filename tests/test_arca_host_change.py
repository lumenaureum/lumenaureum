import errno
import io
import os
import sqlite3
import sys
import time

import pytest

pytestmark = pytest.mark.real_clock("sets carry epoch deadlines that the collect script and the app compare with the real time; no calendar date is read")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client
import helpers_arca as H
from test_arca_host_removal import Recording, _parts
from test_gallery_expiry import env

A_FP, B_FP = "fp-host-a", "fp-host-b"
A_NAME, B_NAME = "a.example.com", "b.example.com"
REMOVED = "Sealed file replaced by a newer one: taken off the web host"

def _settings_db():
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    return con

def test_a_set_held_on_host_a_is_never_called_removed_by_host_b(tmp_path):
    import arcacollect as AC
    a, b = Recording(tmp_path / "a"), Recording(tmp_path / "b")
    up = AC.upload_set(_parts(tmp_path, 1), time.time() + 86400, "https://a.example.com/g", host=a)
    con = _settings_db()
    AC.hold(con, up.set_id, sid=7, parts=1, history=REMOVED, host_fp=A_FP, host_name=A_NAME)
    said = []
    audit = lambda text, sid=None: said.append((sid, text))
    assert AC.retry_held(con, audit, b, host_fp=B_FP) == 0
    ok, v = AC.take_off(con, up.set_id, b, host_fp=B_FP)
    assert not ok and v["elsewhere"] and not b.deleted
    assert not said
    assert sorted(p.name for p in (a.root / up.set_id).iterdir()) == [".htaccess", "arca-1.bin", "collect.php",
                                                                      "state.php"]
    assert list(AC.elsewhere(con, B_FP)) == [up.set_id] and not AC.stuck(con, tries=1)
    assert AC.held(con)[up.set_id]["fp"] == A_FP and AC.held(con)[up.set_id]["n"] == 0

    AC.hold(con, up.set_id, sid=7, host_fp=B_FP, host_name=B_NAME)
    assert AC.held(con)[up.set_id]["fp"] == A_FP and AC.held(con)[up.set_id]["host"] == A_NAME

    assert AC.retry_held(con, audit, a, host_fp=A_FP) == 1
    assert said == [(7, REMOVED)] and not (a.root / up.set_id).exists() and not AC.held(con)

@pytest.fixture
def studio(tmp_path, monkeypatch):
    H.env_vars(tmp_path, monkeypatch)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    return A, c

def _two_hosts(A, monkeypatch, tmp_path):

    a, b = Recording(tmp_path / "webA" / "g"), Recording(tmp_path / "webB" / "g")
    a.fp, a.name, b.fp, b.name = A_FP, A_NAME, B_FP, B_NAME
    cur = {"h": a}
    monkeypatch.setitem(A.app.config, "gallery_arca", dict(
        base_url=lambda: f"https://{cur['h'].name}/g/", host=lambda: cur["h"], caps=lambda: dict(H.OK_CAPS),
        static=lambda: False, has_host=lambda: True, fp=lambda: cur["h"].fp, label=lambda: cur["h"].name))
    return a, b, lambda h: cur.update(h=h)

def _held(A):
    import arcacollect as AC
    con = A.connect()
    try:
        return AC.held(con)
    finally:
        con.close()

def _retry(A, host):
    import arcacollect as AC
    said = []
    con = A.connect()
    try:
        n = AC.retry_held(con, lambda text, sid=None: said.append(text), host, host_fp=host.fp)
        n += AC.end_sets(con, host, host.fp)
    finally:
        con.close()
    return n, said

def test_after_a_host_change_a_replaced_set_stays_held_on_its_own_host(studio, tmp_path, monkeypatch):
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    a, b, use = _two_hosts(A, monkeypatch, tmp_path)
    H.make(c, sid, "collect")
    (one,) = H.rows(A, sid)
    folder = one["host_path"].split("/")[0]
    assert (one["host_fp"], one["host_name"]) == (A_FP, A_NAME)
    use(b)
    H.make(c, sid, "collect")
    old, new = H.rows(A, sid)
    assert old["collect_state"] == "replaced" and (new["host_fp"], new["host_name"]) == (B_FP, B_NAME)
    lines = [a_ for a_, _n, _w in H.history(A, sid)]
    assert REMOVED not in lines and not any("taken off" in l_ for l_ in lines)
    assert ("Sealed file replaced by a newer one: it is still on your previous web host a.example.com. Remove it "
            "there, or set that host up again so Lumen Aureum can remove it") in lines
    assert sorted(p.name for p in (a.root / folder).iterdir()) == [".htaccess", "arca-1.bin", "collect.php",
                                                                   "state.php"]
    assert _held(A)[folder]["fp"] == A_FP

    assert _retry(A, b) == (0, []) and (a.root / folder / "collect.php").is_file()
    assert REMOVED not in [a_ for a_, _n, _w in H.history(A, sid)]
    page = c.get(f"/session/{sid}/sealed-file", environ_base=H.E).get_data(as_text=True)
    assert "Still on your previous web host a.example.com" in page

    listing = c.get("/sealed-files/earlier-host", environ_base=H.E).get_data(as_text=True)
    assert folder in listing and "a.example.com" in listing
    c.post(f"/sealed-files/earlier-host/{folder}/removed", data={}, environ_base=H.E)
    assert folder in _held(A)
    c.post(f"/sealed-files/earlier-host/{folder}/removed", data={"removed": "1"}, environ_base=H.E)
    assert folder not in _held(A)
    lines = [a_ for a_, _n, _w in H.history(A, sid)]
    assert ("Sealed file taken off the previous web host a.example.com by hand: confirmed by the owner, not checked "
            "by Lumen Aureum") in lines
    assert REMOVED not in lines

def test_reconnecting_the_earlier_host_lets_the_app_remove_and_prove_it(studio, tmp_path, monkeypatch):
    A, c = studio
    hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    a, b, use = _two_hosts(A, monkeypatch, tmp_path)
    H.make(c, sid, "collect")
    folder = H.rows(A, sid)[0]["host_path"].split("/")[0]
    use(b)
    H.make(c, sid, "collect")

    use(a)
    c.post(f"/sealed-files/earlier-host/{folder}/removed", data={"removed": "1"}, environ_base=H.E)
    assert folder in _held(A)
    assert _retry(A, a) == (1, [REMOVED]) and not (a.root / folder).exists() and folder not in _held(A)

    use(a)
    _hid2, sid2 = H.new_arca_session(A, c, name="Birch")
    H.photos(c, sid2, 1)
    H.make(c, sid2, "collect")
    folder2 = H.rows(A, sid2)[0]["host_path"].split("/")[0]
    use(b)
    c.post(f"/client/{_hid2}/delete", data={"confirm": "PURGE"}, environ_base=H.E)
    assert (a.root / folder2 / "collect.php").is_file() and _held(A)[folder2]["fp"] == A_FP
    assert _retry(A, b) == (0, []) and (a.root / folder2 / "collect.php").is_file()
    use(a)
    assert _retry(A, a)[0] == 1 and not (a.root / folder2).exists()

def test_today_and_setup_say_a_sealed_file_is_on_the_previous_host(env, tmp_path):
    import arcacollect as AC
    import setup
    from vault import web as VW
    A, c, G, host = env
    folder = AC.new_set_id()
    con = A.connect()
    con.execute("""INSERT INTO arca_files (session_id, part, parts, set_id, made_at, fingerprint, host_path)
                   VALUES (1, 1, 1, ?, ?, ?, ?)""", ("s" * 22, "2026-06-17T12:00:00Z", "f" * 96, f"{folder}/arca-1.bin"))
    con.commit()
    con.close()
    (host / folder).mkdir()
    (host / folder / "collect.php").write_text("<?php")
    old = VW.config()["gallery_host"]
    new_dir = tmp_path / "host2"
    new_dir.mkdir()
    (new_dir / ".vault-root").write_text("")
    new = {"type": "local", "path": str(new_dir)}
    words = setup.sealed_left_words(old, new)
    assert words.startswith("1 sealed file is still on your previous web host a folder on this computer (host)")
    assert "can't check or remove them from the new host" in words
    con = A.connect()
    try:
        assert con.execute("SELECT host_fp FROM arca_files").fetchone()[0] == G.fingerprint_of(old)
    finally:
        con.close()
    assert setup.sealed_left_words(old, dict(old)) == ""
    cfg = VW.config()
    G.setup_host(cfg, new)
    VW.write_config(cfg)

    con = A.connect()
    try:
        AC.hold(con, folder, sid=1, parts=1, history=REMOVED, host_fp=G.fingerprint_of(old),
                host_name=G.host_label(old))
        con.execute("UPDATE arca_files SET collect_state='replaced'")
        con.commit()
    finally:
        con.close()
    from test_gallery_expiry import E as E_
    c.post("/gallery/sync", environ_base=E_)
    assert (host / folder / "collect.php").is_file()
    con = A.connect()
    try:
        assert folder in AC.held(con)
        assert not con.execute("SELECT 1 FROM audit WHERE action LIKE '%taken off the web host%'").fetchone()
    finally:
        con.close()
    today = c.get("/", environ_base=E_).get_data(as_text=True)
    assert ("A sealed file is still on your previous web host a folder on this computer (host). Remove it there, or "
            "reconnect that host so the app can remove it") in today

def test_the_regular_check_removes_a_set_whose_collect_ended(env):
    import arcacollect as AC
    from test_gallery_expiry import E as E_
    A, c, _G, host = env
    now = int(time.time())
    h = "c" * 96
    sets = {k: AC.new_set_id() for k in ("expired", "collected_long_ago", "collected_just_now", "waiting")}
    states = {"expired": AC.state_text(1, now - 5),
              "collected_long_ago": AC.state_text(1, now + 9999).replace(
                  b"p1=waiting", f"p1=done:{h}:{now - 9000}:{now - 7200}".encode()),
              "collected_just_now": AC.state_text(1, now + 9999).replace(
                  b"p1=waiting", f"p1=done:{h}:{now - 900}:{now - 600}".encode()),
              "waiting": AC.state_text(1, now + 9999)}
    con = A.connect()
    for k, f in sets.items():
        (host / f).mkdir()
        for n in ("collect.php", ".htaccess"):
            (host / f / n).write_text("x")
        (host / f / "state.php").write_bytes(states[k])
        if k in ("expired", "waiting"):
            (host / f / "arca-1.bin").write_bytes(b"ciphertext")
        con.execute("""INSERT INTO arca_files (session_id, part, parts, set_id, made_at, fingerprint, host_path)
                       VALUES (1, 1, 1, ?, ?, ?, ?)""", (k[:22].ljust(22, "x"), "2026-06-17T12:00:00Z", "f" * 96,
                                                        f"{f}/arca-1.bin"))
    con.commit()
    con.close()
    for _ in range(2):
        c.post("/gallery/sync", environ_base=E_)
        assert not (host / sets["expired"]).exists() and not (host / sets["collected_long_ago"]).exists()
        assert (host / sets["collected_just_now"] / "state.php").is_file()
        assert (host / sets["waiting"] / "arca-1.bin").is_file()
    con = A.connect()
    try:
        gone = {r[0].split("/")[0]: r[1] for r in con.execute("SELECT host_path, host_gone FROM arca_files")}
        assert not AC.held(con)
    finally:
        con.close()
    assert gone[sets["expired"]] and gone[sets["collected_long_ago"]]
    assert not gone[sets["collected_just_now"]] and not gone[sets["waiting"]]

def test_an_ended_set_that_will_not_delete_is_held_and_tried_again(tmp_path):
    import arcacollect as AC
    host = Recording(tmp_path / "host")
    up = AC.upload_set(_parts(tmp_path, 1), time.time() - 5, "https://www.example.com/g", host=host)
    con = _settings_db()
    con.execute("""CREATE TABLE arca_files (id INTEGER PRIMARY KEY, session_id INTEGER, part INTEGER, parts INTEGER,
                   set_id TEXT, made_at TEXT, photo_count INTEGER, bytes INTEGER, fingerprint TEXT, host_path TEXT,
                   collect_state TEXT, collected_at TEXT, host_fp TEXT, host_name TEXT, host_gone TEXT)""")
    con.execute("INSERT INTO arca_files (session_id, part, parts, set_id, host_path, collect_state, host_fp) "
                "VALUES (3, 1, 1, 's', ?, 'expired', ?)", (up.host_paths[0], A_FP))
    host.refuse_delete = {"arca-1.bin"}
    assert AC.end_sets(con, host, A_FP) == 0 and list(AC.held(con)) == [up.set_id]
    assert AC.end_sets(con, host, B_FP) == 0
    host.refuse_delete = set()
    said = []
    assert AC.retry_held(con, lambda text, sid=None: said.append(text), host, host_fp=A_FP) == 1
    assert not said and not (host.root / up.set_id).exists()
    assert con.execute("SELECT host_gone FROM arca_files").fetchone()[0]

class _Attr:
    def __init__(self, name, is_dir=False):
        import stat as st_
        self.filename, self.st_mode = name, (st_.S_IFDIR if is_dir else st_.S_IFREG) | 0o644

class _FakeSftp:

    def __init__(self, bad):
        self.bad = bad

    def listdir_attr(self, d):
        if d == self.bad:
            raise PermissionError(errno.EACCES, "Permission denied")
        if d.endswith("/c-gone"):
            raise FileNotFoundError(errno.ENOENT, "No such file")
        if d == "/www":
            return [_Attr("c-" + "A" * 22, True), _Attr("cgi-bin", True), _Attr("index.html")]
        if d == "/www/cgi-bin":
            raise PermissionError(errno.EACCES, "Permission denied")
        return []

    def stat(self, p):
        raise FileNotFoundError(errno.ENOENT, "No such file")

    def remove(self, p):
        raise FileNotFoundError(errno.ENOENT, "No such file")

    def rmdir(self, p):
        pass

    def open(self, p, mode="rb"):
        raise FileNotFoundError(errno.ENOENT, "No such file")

def test_a_failed_sftp_listing_is_an_error_and_proves_no_set_gone(monkeypatch):
    import arcacollect as AC
    from vault.backends import SFTPBackend
    folder = "c-" + "A" * 22
    b = SFTPBackend("sftp.example.com", "studio", "", "/www")
    fake = _FakeSftp(f"/www/{folder}")
    monkeypatch.setattr(b, "_run", lambda fn: fn(fake))
    with pytest.raises(OSError):
        b.list(folder + "/")
    assert b.list("c-gone/") == []
    assert b.list("") == ["index.html"]

    assert AC.remove_set(folder, host=b, parts=1) is False
    fake.bad = None
    assert AC.remove_set(folder, host=b, parts=1) is True

def test_a_local_listing_of_a_folder_it_cannot_read_is_an_error(tmp_path):
    from vault.backends import LocalBackend
    root = tmp_path / "web"
    (root / "c-x").mkdir(parents=True)
    (root / "c-x" / "arca-1.bin").write_bytes(b"x")
    (root / "c-x" / "sub").mkdir()
    (root / "c-x" / "sub" / "y").write_bytes(b"y")
    (root / "other").mkdir()
    (root / "other" / "z").write_bytes(b"z")
    b = LocalBackend(str(root), marked=False)
    assert b.list("c-x/") == ["c-x/arca-1.bin", "c-x/sub/y"] and b.list("missing/") == []
    assert b.list("") == ["c-x/arca-1.bin", "c-x/sub/y", "other/z"]
    if os.geteuid() == 0:
        pytest.skip("root reads every folder")
    (root / "c-x").chmod(0)
    try:
        with pytest.raises(OSError):
            b.list("c-x/")
    finally:
        (root / "c-x").chmod(0o755)

def test_delete_and_purge_refuse_while_a_sealed_file_is_being_made(studio, tmp_path, monkeypatch):
    import arcacollect as AC
    import jobs
    A, c = studio
    hid, sid = H.new_arca_session(A, c)
    host = H.web_host(A, monkeypatch, tmp_path)
    folder = AC.new_set_id()
    con = A.connect()
    try:
        AC.hold(con, folder, sid=sid, parts=1, making=True)
        con.commit()
    finally:
        con.close()
    host.put_stream(f"{folder}/.htaccess", io.BytesIO(b"x"))
    host.put_stream(f"{folder}/arca-1.bin", io.BytesIO(b"ciphertext"))
    monkeypatch.setitem(jobs.JOBS, f"sealed-file:{sid}", dict(state="running", key=f"sealed-file:{sid}"))
    c.post(f"/client/{hid}/delete", data={"confirm": "PURGE"}, environ_base=H.E)
    c.post(f"/session/{sid}/delete", environ_base=H.E)
    with A.app.test_request_context():
        assert A.q("SELECT 1 FROM sessions WHERE id=?", (sid,), one=True)
    assert (host.root / folder / "arca-1.bin").is_file()
    held = _held(A)
    assert held[folder]["making"] is True

    with A.app.app_context(), pytest.raises(RuntimeError, match="A sealed file is being made"):
        A._delete_client(hid, None)
    with A.app.test_request_context():
        A._arca_down(sid)
    assert (host.root / folder / "arca-1.bin").is_file() and _held(A)[folder]["making"] is True

def _set_on_env_host(A, G, tmp_path):

    import arcacollect as AC
    from vault import web as VW
    cfg = VW.config()["gallery_host"]
    up = AC.upload_set(_parts(tmp_path, 1), time.time() + 86400, "https://www.example.com/g/", host=G.gallery_host())
    con = A.connect()
    con.execute("""INSERT INTO arca_files (session_id, part, parts, set_id, made_at, fingerprint, host_path, host_fp,
                   host_name) VALUES (1, 1, 1, ?, ?, ?, ?, ?, ?)""",
                ("s" * 22, "2026-06-17T12:00:00Z", "f" * 96, up.host_paths[0], G.fingerprint_of(cfg), G.host_label(cfg)))
    con.commit()
    con.close()
    return up.set_id

def _move_host(c, new_dir, first):
    from test_gallery_expiry import E as E_
    data = {"gallery_days": "30", "unopened_days": "365", "gallery_type": "local", "gallery_path": str(new_dir),
            "gallery_base_url": "https://new.example/g/", "gallery_init": "1"}
    if first:
        data["sealed_remove_first"] = "1"
    r = c.post("/setup/galleries", data=data, environ_base=E_)
    assert r.status_code in (302, 303)
    with c.session_transaction() as s_:
        return s_.get("notice", "")

def test_setup_offers_to_remove_sealed_files_from_the_current_host_first(env, tmp_path):
    A, c, G, host = env
    from test_gallery_expiry import E as E_
    page = c.get("/setup/galleries?replace=gallery", environ_base=E_).get_data(as_text=True)
    assert "Remove sealed files from the current host first" not in page
    folder = _set_on_env_host(A, G, tmp_path)
    page = c.get("/setup/galleries?replace=gallery", environ_base=E_).get_data(as_text=True)
    assert 'name="sealed_remove_first"' in page and "Remove sealed files from the current host first" in page
    assert "1 sealed file is on the web host in use now." in page
    new_dir = tmp_path / "host2"
    new_dir.mkdir()
    notice = _move_host(c, new_dir, first=True)
    assert not (host / folder).exists()
    assert "1 sealed file was removed from the previous web host first (see History)." in notice
    assert "still on your previous web host" not in notice
    import arcacollect as AC
    con = A.connect()
    try:
        assert not AC.held(con)
        assert con.execute("SELECT host_gone FROM arca_files").fetchone()[0]
        lines = [r[0] for r in con.execute("SELECT action FROM audit")]
    finally:
        con.close()
    assert ("Sealed file taken off the previous web host a folder on this computer (host) before the switch, as you "
            "chose in Settings, Online galleries") in lines

def test_without_the_tick_the_set_stays_and_the_warning_says_what_to_do(env, tmp_path):
    import setup
    A, c, G, host = env
    folder = _set_on_env_host(A, G, tmp_path)
    new_dir = tmp_path / "host2"
    new_dir.mkdir()
    notice = _move_host(c, new_dir, first=False)
    assert (host / folder / "collect.php").is_file()
    assert "1 sealed file is still on your previous web host" in notice
    assert setup.SEALED_UNCONFIRMED in notice
    assert setup.SEALED_UNCONFIRMED == ("If you can't confirm they are gone from the earlier host, replace the delivery "
                                        "(make a new sealed file and send its new letter) or tell the client not to use "
                                        "the old link.")

def test_a_set_that_will_not_come_off_first_is_still_warned_about(env, tmp_path, monkeypatch):
    import arcacollect as AC
    import setup
    A, c, G, host = env
    folder = _set_on_env_host(A, G, tmp_path)
    monkeypatch.setattr(AC, "remove_set", lambda *a, **k: False)
    new_dir = tmp_path / "host2"
    new_dir.mkdir()
    notice = _move_host(c, new_dir, first=True)
    assert (host / folder / "collect.php").is_file()
    assert "removed from the previous web host first" not in notice
    assert "1 sealed file is still on your previous web host" in notice and setup.SEALED_UNCONFIRMED in notice
    con = A.connect()
    try:
        assert folder in AC.held(con) and AC.held(con)[folder]["fp"] != G.fingerprint_of({"type": "local",
                                                                                            "path": str(new_dir)})
    finally:
        con.close()

