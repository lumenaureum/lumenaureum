import os
from datetime import datetime, timedelta

import pytest

from test_restore_check_edges import st

def damage(st):

    for i in range(400):
        st.sql("INSERT INTO audit (at, action, who) VALUES ('2026-01-01 10:00:00', ?, 'Owner')", f"line {i} " + "x" * 900)
    good = st.BK.sealed_backup(str(st.A.DB_PATH), None)[0]
    con = st.A.connect()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.close()
    page = os.path.getsize(st.A.DB_PATH) // 4096 - 3
    with open(st.A.DB_PATH, "r+b") as f:
        f.seek(page * 4096 + 100)
        f.write(b"\x00\xff" * 32)
    return good

def files(st):
    return sorted(p.name for p in (st.vault / "db").iterdir())

@pytest.mark.parametrize("kind", ["db", "manual", "upgrade", "reset"])
def test_no_backup_is_made_of_a_damaged_database_and_none_is_removed(st, kind):
    good = damage(st)
    for i in range(40):
        st.sql("INSERT INTO vault_objects (kind, name, backend, size, sha256, created) SELECT 'db', name || ?, backend, size, sha256, created "
               "FROM vault_objects WHERE name=?", str(i), good)
    was, rows = files(st), st.sql("SELECT COUNT(*) FROM vault_objects WHERE deleted IS NULL")
    with pytest.raises(RuntimeError, match="part of your database is damaged"):
        st.BK.sealed_backup(str(st.A.DB_PATH), None, kind=kind)
    assert files(st) == was and st.sql("SELECT COUNT(*) FROM vault_objects WHERE deleted IS NULL") == rows
    assert st.check(good)["then"]["clients"] == 2

def test_the_owner_is_told_and_the_daily_backup_looks_again_the_next_day(st, monkeypatch):
    from vault import web as VW
    A = st.A
    damage(st)
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('setup_complete', '1')")
    tries, real = [], st.BK.sealed_backup
    monkeypatch.setattr(st.BK, "sealed_backup", lambda *a, **k: (tries.append(1), real(*a, **k))[1])
    night = datetime(2026, 6, 17, 2, 45)
    with pytest.raises(st.BK.Damaged):
        VW.run_if_due(A.connect, A.DB_PATH, A.FACES, now=night)
    for m in (1, 2, 60):
        assert VW.run_if_due(A.connect, A.DB_PATH, A.FACES, now=night + timedelta(minutes=m)) is False
    assert len(tries) == 1
    with pytest.raises(st.BK.Damaged):
        VW.run_if_due(A.connect, A.DB_PATH, A.FACES, now=night + timedelta(days=1))
    with A.app.test_request_context():
        said = " ".join(str(a) for a in A._backup_alerts())
        A.x("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')", (A.inboxnotice.KEY_BACKUP_ON,))
        assert A.backup_problem() == "failed"
    assert "part of your database is damaged. Your older backups are kept. Restore the newest one that passes its check." in said

def test_an_update_does_not_run_on_a_damaged_database(st):
    A = st.A
    damage(st)
    con = A.connect()
    with pytest.raises(A.UpgradeBlocked) as e:
        A._upgrade_backup(con)
    con.close()
    with A.app.test_request_context("/"):
        page = A._upgrade_blocked(e.value)
        page = page[0] if isinstance(page, tuple) else page.get_data(as_text=True)
    assert "Part of your database is damaged" in page and "Check that the vault storage" not in page

def rescue(st):
    d = st.vault / "rescue"
    return sorted(p for p in d.iterdir()) if d.is_dir() else []

def nights(st, *days):
    from vault import web as VW
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('setup_complete', '1')")
    for n in days:
        try:
            VW.run_if_due(st.A.connect, st.A.DB_PATH, st.A.FACES, now=datetime(2026, 6, 17, 2, 45) + timedelta(days=n))
        except st.BK.Damaged:
            pass

def test_one_rescue_copy_is_made_each_night_in_one_place(st, tmp_path):
    from vault import backends as B, web as VW
    good = damage(st)
    was, rows = files(st), st.sql("SELECT * FROM vault_objects")
    nights(st, 0)
    one = rescue(st)
    assert len(one) == 1 and one[0].name.startswith("damaged-database-") and one[0].name.endswith(".age")
    first = one[0].read_bytes()
    st.sql("INSERT INTO households (name) VALUES ('Client C')")
    nights(st, *range(1, 40))
    assert rescue(st) == one and one[0].read_bytes() != first
    assert files(st) == was and st.sql("SELECT * FROM vault_objects") == rows

    names = [b["name"] for b in VW.backups(st.A.connect, reset=True)] + [b["name"] for b in st.R.folder_backups(str(st.vault))]
    assert good in names and not [n for n in names if "rescue" in n or "damaged" in n]
    from test_restore_check_edges import upload
    st.refused("its database is damaged", "upload", upload=upload(one[0]))

    out = tmp_path / "out"
    st.BK.open_rescue(st.secret, str(out), B.LocalBackend(str(st.vault)))
    con = st.A.dbmod.connect(out / "crm.db", key=st.dk.unwrap_master(st.secret, ring_path=str(out / "keyring.json")))
    assert [r[0] for r in con.execute("SELECT name FROM households ORDER BY id")] == ["Client A", "Client B", "Client C"]
    con.close()
    with st.A.app.test_request_context():
        said = " ".join(str(a) for a in st.A._backup_alerts())
    assert "Your older backups are kept. Restore the newest one that passes its check." in said and "rescue" not in said

def test_a_rescue_that_fails_leaves_last_nights(st, monkeypatch):
    damage(st)
    nights(st, 0)
    one, real = rescue(st)[0].read_bytes(), st.BK.S.put_sealed
    monkeypatch.setattr(st.BK.S, "put_sealed", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    with pytest.raises(st.BK.Damaged, match="A rescue copy of it could not be made either"):
        st.BK.sealed_backup(str(st.A.DB_PATH), None)
    assert [p.read_bytes() for p in rescue(st)] == [one]
    monkeypatch.setattr(st.BK.S, "put_sealed", real)

def test_a_place_without_rename_keeps_a_whole_copy_when_the_second_write_stops(st, monkeypatch, tmp_path):
    from vault import backends as B
    damage(st)
    nights(st, 0)
    monkeypatch.setattr(B.LocalBackend, "replace", lambda self, a, b: False)
    nights(st, 1)
    assert len(rescue(st)) == 1
    real = B.LocalBackend.put_stream

    def stops(self, name, src, *a, **k):
        if name.startswith("rescue/") and "-new" not in name:
            (st.vault / name).write_bytes(b"half")
            raise OSError(5, "Input/output error")
        return real(self, name, src, *a, **k)
    monkeypatch.setattr(B.LocalBackend, "put_stream", stops)
    with pytest.raises(st.BK.Damaged, match="older backups are kept$"):
        st.BK.sealed_backup(str(st.A.DB_PATH), None)
    st.BK.open_rescue(st.secret, str(tmp_path / "out"), B.LocalBackend(str(st.vault)))
    assert (tmp_path / "out" / "crm.db").stat().st_size > 50000

def test_a_database_that_can_not_even_be_copied_is_rescued_as_its_file(st, monkeypatch, tmp_path):
    from vault import backends as B
    damage(st)

    def broken(dest, key=None, src_path=None):
        raise st.A.dbmod.sqlite3.DatabaseError("database disk image is malformed")
    monkeypatch.setattr(st.BK.D, "snapshot", broken)
    with pytest.raises(st.BK.Damaged, match="older backups are kept$"):
        st.BK.sealed_backup(str(st.A.DB_PATH), None)
    st.BK.open_rescue(st.secret, str(tmp_path / "out"), B.LocalBackend(str(st.vault)))
    assert (tmp_path / "out" / "crm.db").read_bytes() == open(st.A.DB_PATH, "rb").read()

def test_the_rescue_copy_goes_30_days_after_backups_work_again(st, monkeypatch):
    from clockpin import CALM, freeze_clock
    damage(st)
    nights(st, 0)
    assert len(rescue(st)) == 1
    monkeypatch.setattr(st.BK, "_whole_copy", lambda snap, db: st.BK.D.snapshot(snap, src_path=db))
    for n in range(1, 32):
        freeze_clock(monkeypatch, on=CALM + timedelta(days=n))
        st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('clock_last', ?)", (CALM + timedelta(days=n)).isoformat())
        st.BK.sealed_backup(str(st.A.DB_PATH), None)
        assert len(rescue(st)) == 1, n
    freeze_clock(monkeypatch, on=CALM + timedelta(days=32))
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('clock_last', ?)", (CALM + timedelta(days=32)).isoformat())
    st.BK.sealed_backup(str(st.A.DB_PATH), None)
    assert rescue(st) == []

def test_the_docs_have_the_steps():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert "vault.cli open-rescue" in (root / "docs" / "operations.md").read_text().split("### If a backup reports damage")[1].split("\n### ")[0]

