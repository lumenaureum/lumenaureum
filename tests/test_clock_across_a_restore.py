import os
import sys
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import CALM, freeze_clock
from test_restore_check_edges import st

OLD = -300
LOOSE = "c7" * 16

class Restored:

    def __init__(self, st, monkeypatch, source, clock):
        import clockcheck
        import photostore
        self.C, self.P, self.mp = clockcheck, photostore, monkeypatch
        self.go(clock)
        p = st.check(source)
        st.R._reconcile(p, st.A.connect)
        self.con = st.A.dbmod.connect(st.R.stage_dir() / "crm.db", key=p["key"])
        photostore.note_ours(self.con, [LOOSE])

    def go(self, days):
        self.day = CALM + timedelta(days=days)
        freeze_clock(self.mp, on=self.day)

    def get(self, k):
        return self.C._get(self.con, k)

    def put(self, k, v):
        self.con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))

    def ok(self):
        t = self.day
        if self.get("clock_paused"):
            self.C.paused(self.get, self.put, t)
            return False
        if self.C.jumped(self.get("clock_last"), t):
            self.put("clock_paused", f"{self.get('clock_last')}|{t.isoformat()}")
            return False
        self.C.checked(self.get, self.put, t)
        self.put("clock_last", t.isoformat())
        return True

    def confirm(self):
        self.C.confirmed(self.get, self.put, self.day)
        self.put("clock_paused", "")
        self.put("clock_last", self.day.isoformat())

    def gone(self):
        return self.P.orphan_age(self.con, [LOOSE])

@pytest.fixture
def old(st, monkeypatch):

    freeze_clock(monkeypatch, on=CALM + timedelta(days=OLD))
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('clock_last', ?)", date.today().isoformat())
    st.sql("INSERT OR REPLACE INTO photo_orphans (id, first_seen) VALUES (?, ?)", LOOSE, date.today().isoformat())
    name = st.BK.sealed_backup(str(st.A.DB_PATH), None, kind="manual")[0]
    st.sql("DELETE FROM photo_orphans")
    freeze_clock(monkeypatch)
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('clock_last', ?)", date.today().isoformat())
    return st, name

def steps(r, days):

    for n in days:
        r.go(n)
        assert r.ok(), n
        yield n

@pytest.mark.parametrize("noticed", [True, False])
def test_restored_with_the_clock_40_days_behind(old, monkeypatch, noticed):
    st, name = old
    if noticed:
        st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('clock_paused', ?)",
               f"{CALM.isoformat()}|{(CALM - timedelta(days=40)).isoformat()}")
    r = Restored(st, monkeypatch, name, -40)
    aside = st.R.aside_root() / (CALM - timedelta(days=40)).strftime("%Y-%m-%d-120000")
    aside.mkdir(parents=True)
    assert st.R.STAMP_OK.match(aside.name)

    def expired():
        return st.R.expire(date.today(), lambda d: r.C.since(r.con, d))
    assert not r.ok()
    r.confirm()
    assert r.gone() == [] and expired() == 0
    r.go(0)
    assert not r.ok()
    r.confirm()
    assert r.gone() == [] and expired() == 0 and aside.is_dir()
    for n in steps(r, range(1, 30)):
        assert r.gone() == [] and expired() == 0, n
    list(steps(r, [30]))
    assert r.gone() == [LOOSE]
    assert expired() == 1 and not aside.exists()

def test_on_a_new_machine_whose_clock_is_behind(old, monkeypatch):

    st, name = old
    st.sql("DELETE FROM settings WHERE key LIKE 'clock_%'")
    r = Restored(st, monkeypatch, name, -40)
    assert not r.ok()
    r.confirm()
    r.gone()
    list(steps(r, [-39, -38]))
    r.go(0)
    assert not r.ok()
    r.confirm()
    assert r.gone() == []

def test_a_restore_with_the_right_clock_counts_from_the_restore(old, monkeypatch):
    st, name = old
    r = Restored(st, monkeypatch, name, 0)
    assert not r.ok()
    r.confirm()
    assert r.gone() == []
    for n in steps(r, range(1, 30)):
        assert r.gone() == [], n
    list(steps(r, [30]))
    assert r.gone() == [LOOSE]
    list(steps(r, [31]))
    assert not r.get("clock_restored")
    since = r.C.since(r.con, date.today())
    r.go(40)
    assert not r.ok()
    r.confirm()
    assert r.C.since(r.con, CALM) < since

def test_a_reset_with_the_clock_behind(tmp_path, monkeypatch):
    from journey_env import make_studio
    A, _c = make_studio(tmp_path, monkeypatch)
    import clockcheck
    sent = []
    monkeypatch.setattr(A, "sweep_photo_orphans", lambda: sent.append(1))
    monkeypatch.setattr("vault.backup.sealed_backup", lambda *a, **k: ["x"])
    with A.app.app_context():
        A._reset_work({}, False)
    con = A.connect()
    assert sent and clockcheck._get(con, "clock_restored") == date.today().isoformat() == clockcheck._get(con, "clock_confirmed")
    con.close()

