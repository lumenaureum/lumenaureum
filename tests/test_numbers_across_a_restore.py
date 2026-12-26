import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_143_155 import _run, install
from test_restore_check_edges import st

def issued(A, n):
    con = A.connect()
    con.execute("INSERT INTO sessions (id, household_id, type) VALUES (90, 1, 'family')")
    con.execute("INSERT INTO doc_numbers (session_id, kind, number, issued) VALUES (90, 'INV', ?, '2026-12-01')", (f"INV-2026-{n:04d}",))
    con.commit()
    con.close()

def marks(A, path, key):
    con = A.dbmod.connect(path, key=key)
    try:
        return dict(con.execute("SELECT name, n FROM id_marks").fetchall()) if con.execute(
            "SELECT 1 FROM sqlite_master WHERE name='id_marks'").fetchone() else {}
    finally:
        con.close()

@pytest.mark.parametrize("disk", ["free again", "still full"])
def test_a_restore_in_the_app_never_forgets_the_last_number(st, monkeypatch, disk):
    A = st.A
    issued(A, 16)
    assert "INV-2026-" not in A._number_marks()
    if disk == "still full":
        monkeypatch.setattr(A, "_save_number_marks", lambda m: None)
    st.check(st.name)
    key = st.R.PENDING[st.tok]["key"]
    st.R.apply(st.tok, A.connect, lambda: None)
    if disk == "free again":
        assert A._number_marks()["INV-2026-"] == 16
    assert marks(A, st.data / "crm.db", key)["INV-2026-"] == 16

@pytest.mark.parametrize("folder", [False, True])
def test_nor_does_one_on_the_command_line(install, tmp_path, folder):
    A, cli, secret, store, name = install
    import datakey
    datakey.set_unlocked(datakey.unwrap_master(secret))
    issued(A, 16)
    datakey.lock()
    out = tmp_path / "r"
    code, _said = _run(cli, ["restore", name, str(out)] + (["--from", str(store)] if folder else []))
    assert code == 0 and marks(A, out / "crm.db", datakey.unwrap_master(secret, str(out / "keyring.json")))["INV-2026-"] == 16

def test_the_higher_of_both_stays(st):
    A = st.A
    a = A.connect()
    a.execute("INSERT OR REPLACE INTO id_marks (name, n) VALUES ('INV-2026-', 9), ('R-2026-', 4)")
    a.commit()
    other = A.dbmod.connect(st.data / "other.db", key=st.dk.dk())
    other.execute("CREATE TABLE IF NOT EXISTS id_marks (name TEXT PRIMARY KEY, n INTEGER NOT NULL)")
    other.execute("INSERT INTO id_marks (name, n) VALUES ('INV-2026-', 12)")
    st.R.carry_numbers(a, other)
    assert dict(other.execute("SELECT name, n FROM id_marks WHERE name LIKE '%-2026-'").fetchall()) == {"INV-2026-": 12, "R-2026-": 4}
    for con in (a, other):
        con.close()

