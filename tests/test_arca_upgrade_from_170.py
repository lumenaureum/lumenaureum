import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "db-1.7.0"
FILES = ("crm.db", "keyring.json", "deletions.json", "doc-numbers.json", "ntfy.json")
SCHEMA, NOW = 11, 15
ARCA_COLS = ["id", "session_id", "part", "parts", "set_id", "made_at", "photo_count", "bytes", "fingerprint",
             "host_path", "collect_state", "collected_at", "host_fp", "host_name", "host_gone"]

def _open(tmp_path, monkeypatch):
    for name in FILES:
        shutil.copyfile(FIXTURE / name, tmp_path / name)
    (tmp_path / "storage.json").write_text(json.dumps({"primary": {"type": "local", "path": str(tmp_path / "vault")}}))
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries"), ("CRM_SITE_ROOT", "site")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.delenv("CRM_KEYRING", raising=False)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    from vault import backup as B
    seen = {}

    def backup(path, *a, **kw):

        import db as dbmod
        con = dbmod.connect(path)
        try:
            seen["schema"] = con.execute("PRAGMA user_version").fetchone()[0]
            seen["counts"] = {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for (t,) in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            seen["sessions"] = [tuple(r) for r in con.execute("SELECT * FROM sessions ORDER BY id")]
        finally:
            con.close()
        seen.setdefault("kinds", []).append(kw.get("kind"))
    monkeypatch.setattr(B, "sealed_backup", backup)
    c = signed_in_client(A)
    return A, c, seen

def test_the_fixture_is_a_1_7_0_database():
    head = (FIXTURE / "crm.db").read_bytes()[:16]
    assert head != b"SQLite format 3\x00"
    assert all((FIXTURE / n).is_file() for n in FILES)

def test_the_update_adds_sealed_file_delivery_and_keeps_every_record(tmp_path, monkeypatch):
    A, c, seen = _open(tmp_path, monkeypatch)
    assert A.SCHEMA_VERSION == NOW > SCHEMA
    assert seen["kinds"] == ["upgrade"] and seen["schema"] == SCHEMA
    con = A.connect()
    try:
        assert con.execute("PRAGMA user_version").fetchone()[0] == NOW
        cols = [r[1] for r in con.execute("PRAGMA table_info(sessions)")]
        i_ = cols.index("delivery")
        assert cols[i_:i_ + 3] == ["delivery", "arca_since", "arca_word_ref"]
        assert [r[1] for r in con.execute("PRAGMA table_info(arca_files)")] == ARCA_COLS
        assert con.execute("SELECT COUNT(*) FROM arca_files").fetchone()[0] == 0

        assert con.execute("SELECT COUNT(*) FROM sessions WHERE delivery IS NOT NULL OR arca_since IS NOT NULL "
                           "OR COALESCE(arca_word_ref, '') != ''").fetchone()[0] == 0
        after = [tuple(r)[:i_] for r in con.execute("SELECT * FROM sessions ORDER BY id")]
        for t, n in seen["counts"].items():

            if t not in ("audit", "settings", "log", "photo_orphans"):
                more = t == "fee_schedules"
                assert con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] == n + more, t
    finally:
        con.close()
    assert len(after) == len(seen["sessions"]) > 0
    assert after == seen["sessions"]

def test_the_updated_database_matches_a_fresh_install(tmp_path, monkeypatch):

    import re
    import sqlite3
    import schema_pin
    A, c, seen = _open(tmp_path, monkeypatch)
    want = sqlite3.connect(":memory:")
    want_idx = {}
    for line in schema_pin.pinned_path(NOW).read_text().splitlines():
        if line.startswith("--"):
            continue
        kind, rest = line.split(" ", 1)
        name, sql = rest.split(": ", 1)
        if kind == "table" and name != "sqlite_sequence":
            want.execute(sql)
        elif kind == "index":
            want_idx[name] = sql

    def cols(con):
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name != 'sqlite_sequence'")]
        return {t: {r[1]: (r[2].upper(), r[3], r[4], r[5]) for r in con.execute(f'PRAGMA table_info("{t}")')} for t in names}
    con = A.connect()
    try:
        have = cols(con)
        have_idx = {r[0]: re.sub(r"\s+", " ", r[1]).strip() for r in con.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")}
    finally:
        con.close()
    assert have == cols(want)
    assert have_idx == want_idx

def test_an_older_release_refuses_the_updated_database(tmp_path, monkeypatch):

    import pytest
    A, c, seen = _open(tmp_path, monkeypatch)
    monkeypatch.setattr(A, "SCHEMA_VERSION", SCHEMA)
    with pytest.raises(A.SchemaTooNew):
        A.init_db()

