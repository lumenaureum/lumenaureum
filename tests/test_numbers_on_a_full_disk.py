import errno
import json
import os
import re
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, sql
from test_disk_full_saves import fail_saves

@pytest.fixture
def studio(tmp_path, monkeypatch):
    A, c = make_studio(tmp_path, monkeypatch)
    sids = []
    for _ in range(3):
        sid = new_session(A, "family", "booked", shoot_date=day(14))
        sql(A, "INSERT INTO lines (session_id, label, amount) VALUES (?, 'Session', 300)", (sid,))
        sids.append(sid)
    return A, c, sids

def mark(A):
    try:
        return max([v for k, v in json.loads(A.NUMBERS_JSON.read_text()).items() if k.startswith("INV-")], default=0)
    except FileNotFoundError:
        return 0

def test_refused_saves_use_no_number(studio, monkeypatch):
    A, c, sids = studio
    A.app._got_first_request = False
    A.app.add_url_rule("/t-issue/<int:sid>", "t_issue", lambda sid: (A.doc_number(sid, "INV"), 200), methods=["POST"])
    assert c.post(f"/t-issue/{sids[0]}", environ_base=E).get_data(as_text=True).endswith("-0001")
    assert mark(A) == 1
    left = fail_saves(monkeypatch, A)
    for _ in range(4):
        left["n"] = 1
        assert c.post(f"/t-issue/{sids[1]}", environ_base=E).status_code == 507
    left["n"] = 0
    assert mark(A) == 1 and c.post(f"/t-issue/{sids[1]}", environ_base=E).get_data(as_text=True).endswith("-0002")
    assert mark(A) == 2
    sql(A, "DELETE FROM doc_numbers")
    assert c.post(f"/t-issue/{sids[2]}", environ_base=E).get_data(as_text=True).endswith("-0003")

def test_two_at_once_never_share_a_number(studio):
    A, c, sids = studio
    got, start = [], threading.Barrier(3)

    def work(sid):
        with A.app.app_context():
            start.wait()
            got.append(A.doc_number(sid, "INV"))
    ts = [threading.Thread(target=work, args=(s,)) for s in sids]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(set(got)) == 3 and mark(A) == 3 and one(A, "SELECT COUNT(DISTINCT number) FROM doc_numbers")[0] == 3

def test_a_refused_write_leaves_no_piece(studio, monkeypatch):
    A, _c, _sids = studio
    real = os.fsync

    def full(fd):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(A.os, "fsync", full)
    A._save_number_marks({"INV-2026-": 7})
    monkeypatch.setattr(A.os, "fsync", real)
    assert not [n for n in os.listdir(A.NUMBERS_JSON.parent) if re.search(r"doc-numbers.*tmp$", n)]

