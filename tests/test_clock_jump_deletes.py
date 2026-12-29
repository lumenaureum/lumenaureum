import os
import sys
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import CALM, freeze_clock
from journey_env import make_studio, sql

NOW = dict(day=CALM)

@pytest.fixture
def studio(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    NOW["day"] = CALM
    ok(A)
    return A, c

def ok(A):
    with A.app.app_context():
        return A.clock_ok()

def confirm(A):

    with A.app.app_context():
        asked = dict(on=NOW["day"].isoformat(), asked=A.setting("clock_paused"))
    with A.app.test_request_context("/clock/confirm", method="POST", data=asked):
        A.clock_confirm()

def test_a_page_from_before_the_jump_confirms_nothing(studio, monkeypatch):

    from flask import session
    A, _c = studio

    def press(**data):
        with A.app.test_request_context("/clock/confirm", method="POST", data=data):
            A.clock_confirm()
            return session.get("notice", "")

    def paused():
        with A.app.app_context():
            return A.setting("clock_paused")
    go(monkeypatch, -40)
    assert not ok(A)
    old = dict(on=date.today().isoformat(), asked=paused())
    confirm(A)
    go(monkeypatch, 40)
    for data in ({}, old, dict(old, on=date.today().isoformat())):
        assert "the date was not confirmed" in press(**data) and paused() and not ok(A)
    press(on=(date.today() - timedelta(days=1)).isoformat(), asked=paused())
    assert paused()
    press(on=date.today().isoformat(), asked=paused())
    assert not paused() and ok(A)
    assert "Nothing is waiting" in press(on=date.today().isoformat(), asked="")

def go(monkeypatch, days):
    NOW["day"] = CALM + timedelta(days=days)
    freeze_clock(monkeypatch, on=NOW["day"])

def loose_photo(A):

    import photostore
    p = photostore.path_of("a1" * 16)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"sealed")
    con = A.connect()
    photostore.note_ours(con, ["a1" * 16])
    con.commit()
    con.close()
    return p

def test_a_jump_ahead_keeps_the_photos_a_restore_let_go(studio, monkeypatch):
    A, _c = studio
    p = loose_photo(A)
    A.sweep_photo_orphans()
    go(monkeypatch, 40)
    A.sweep_photo_orphans()
    assert p.exists()
    assert not ok(A)
    A.sweep_photo_orphans()
    assert p.exists()
    go(monkeypatch, 1)
    assert not ok(A)
    confirm(A)
    for n in range(4, 34, 3):
        A.sweep_photo_orphans()
        assert p.exists(), n
        go(monkeypatch, n)
        assert ok(A)
    A.sweep_photo_orphans()
    assert not p.exists()

@pytest.mark.parametrize("off, late", [("four days a week", 4), ("five days once a month", 4)])
def test_a_studio_that_is_off_now_and_then_still_gets_its_deletions(studio, monkeypatch, off, late):

    A, _c = studio
    con = A.connect()
    made, gone = {}, {}
    for n in range(365):
        if (n % 7 > 2) if off.startswith("four") else (10 <= n % 30 < 15):
            continue
        go(monkeypatch, n)
        if not ok(A):
            confirm(A)
            assert ok(A)
        day = date.today()
        if n >= 25 * len(made):
            made[len(made)] = n
        for k, m in made.items():
            if k not in gone and A.clockcheck.steady(con) and (day - A.clockcheck.since(con, CALM + timedelta(days=m))).days >= 30:
                gone[k] = n
    con.close()
    due = [k for k, m in made.items() if m + 30 + late < 365]
    assert len(due) > 10 and all(30 <= gone[k] - made[k] <= 30 + late for k in due), (made, gone)

def test_a_clock_behind_from_the_first_day_never_makes_a_deletion_early(studio, monkeypatch):

    A, _c = studio
    sql(A, "DELETE FROM settings WHERE key LIKE 'clock_%'")
    monkeypatch.setenv("LUMENAUREUM_BUILT", CALM.isoformat())
    go(monkeypatch, -2000)
    assert ok(A)
    p = loose_photo(A)
    A.sweep_photo_orphans()
    go(monkeypatch, 1)
    assert not ok(A)
    confirm(A)
    A.sweep_photo_orphans()
    assert p.exists()

def test_a_clock_put_back_while_deletions_wait(studio, monkeypatch):

    A, _c = studio
    con = A.connect()
    for n in (40, -2000, 45):
        go(monkeypatch, n)
        assert not ok(A)
    confirm(A)
    assert A.clockcheck.since(con, CALM - timedelta(days=2000)) == date.today()
    con.close()

def test_photos_let_go_while_the_clock_was_years_behind(studio, monkeypatch):
    A, _c = studio
    go(monkeypatch, -2000)
    p = loose_photo(A)
    A.sweep_photo_orphans()
    confirm(A)
    A.sweep_photo_orphans()
    go(monkeypatch, 0)
    assert not ok(A)
    confirm(A)
    A.sweep_photo_orphans()
    assert p.exists()

def test_the_copies_on_a_backup_location_wait_too(studio, monkeypatch, tmp_path):
    A, _c = studio
    import photostore
    from vault import backends as B
    bk = B.LocalBackend.init_root(str(tmp_path / "copies"))
    name = photostore.MIRROR + "b2" * 16 + ".lap"
    bk.put_stream(name, open(__file__, "rb"))
    con = A.connect()
    photostore.mirror_pass(con, bk, audit=True)
    go(monkeypatch, 40)
    photostore.mirror_pass(con, bk, audit=True)
    con.close()
    assert bk.stat(name) is not None

def test_backups_and_the_copy_before_a_reset_wait_for_the_date(studio, monkeypatch, tmp_path):
    A, _c = studio
    from vault import backup as BK, backends as B
    bk = B.LocalBackend.init_root(str(tmp_path / "store"))
    monkeypatch.setattr(BK.W, "store_backends", lambda: [bk])
    names = {k: BK.sealed_backup(str(A.DB_PATH), None, kind=k)[0] for k in ("manual", "upgrade", "reset")}
    con = A.connect()
    con.execute("INSERT INTO vault_keys (session_id, pub, wrapped, orphaned) VALUES (77, 'p', 'w', ?)",
                (datetime.now().isoformat(),))
    con.commit()

    def left():
        BK.prune(con, [bk])
        return {k for k, n in names.items() if bk.stat(n) is not None} | {
            "key" for _ in con.execute("SELECT 1 FROM vault_keys WHERE session_id=77")}
    everything = {"manual", "upgrade", "reset", "key"}
    go(monkeypatch, 40)
    assert left() == everything
    assert not ok(A) and left() == everything
    go(monkeypatch, 1)
    confirm(A)
    assert left() == everything
    for n in range(4, 35, 3):
        go(monkeypatch, n)
        assert ok(A)
        got = left()
    assert got == set()
    con.close()

def test_the_data_set_aside_waits_from_the_date_confirmed(studio, monkeypatch, tmp_path):
    A, _c = studio
    import restore
    d_ = restore.aside_root() / f"{date.today():%Y-%m-%d}-101010"
    d_.mkdir(parents=True)
    go(monkeypatch, 40)
    assert not ok(A)
    go(monkeypatch, 5)
    confirm(A)
    con = A.connect()
    since = lambda day: A.clockcheck.since(con, day)
    assert restore.expire(date.today(), since) == 0 and d_.exists()
    assert restore.expire(date.today() + timedelta(days=30), since) == 1 and not d_.exists()
    con.close()

def test_print_addresses_wait_for_the_date(studio, monkeypatch):
    A, _c = studio
    trim = A.app.config["print_trim"]
    asked = []
    monkeypatch.setitem(A.app.config, "clock_ok", lambda: asked.append(1) or False)
    with A.app.app_context():
        trim()
    assert asked

