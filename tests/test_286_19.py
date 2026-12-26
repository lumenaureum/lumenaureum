import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client
from test_startup_and_health_probe import app_certificate, run_probe, serve_once

E = {"REMOTE_ADDR": "127.0.0.1"}

@pytest.fixture
def studio(tmp_path, monkeypatch):
    for var in ("CRM_TLS", "CRM_TRUSTED_PROXIES", "CRM_PORT"):
        monkeypatch.delenv(var, raising=False)
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("CRM_DB", str(tmp_path / "data" / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_PHOTOS_ROOT", str(tmp_path / "photos"))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    signed_in_client(A)
    import health
    import photostore
    monkeypatch.setattr(photostore, "PHOTOS_ROOT", tmp_path / "photos")
    monkeypatch.setattr(health, "FRESH", 0)
    return A, tmp_path

def ask(A):
    r = A.app.test_client().get("/healthz", environ_base=E)
    return r.status_code, r.get_json(), r.get_data(as_text=True)

def test_an_unlocked_studio_with_everything_right_is_healthy(studio):
    A, _ = studio
    assert ask(A)[:2] == (200, {"ok": True, "locked": False})

def test_a_studio_locked_after_a_restart_is_healthy(studio):
    A, _ = studio
    import datakey
    datakey.lock()
    assert ask(A)[:2] == (200, {"ok": True, "locked": True})

def test_a_new_install_with_no_database_yet_is_healthy(tmp_path, monkeypatch):
    (tmp_path / "fresh").mkdir()
    monkeypatch.setenv("CRM_DB", str(tmp_path / "fresh" / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_PHOTOS_ROOT", str(tmp_path / "photos"))
    fresh_modules()
    import app as A
    import photostore
    monkeypatch.setattr(photostore, "PHOTOS_ROOT", tmp_path / "photos")
    freeze_clock(monkeypatch)
    code, body, _ = ask(A)
    assert code == 200 and body == {"ok": True, "locked": True}

def test_a_photos_folder_that_takes_no_file_stays_200_and_names_only_that(studio):
    A, tmp = studio
    (tmp / "photos").write_text("not a folder")
    code, body, raw = ask(A)
    assert code == 200 and body == {"ok": False, "locked": False, "failing": ["photos folder"]}
    assert str(tmp) not in raw and "Errno" not in raw

def test_the_owner_is_told_on_the_alert_bell_and_not_on_today(studio):
    A, tmp = studio
    from helpers import signed_in_client
    c = signed_in_client(A)
    assert "photos folder" not in c.get("/alerts", environ_base=E).get_data(as_text=True)
    (tmp / "photos").write_text("not a folder")
    bell = c.get("/alerts", environ_base=E).get_data(as_text=True)
    assert "New files can&#39;t be saved in the photos folder" in bell and str(tmp) not in bell
    today = c.get("/", environ_base=E).get_data(as_text=True)
    assert "New files can&#39;t be saved" not in today

def test_a_locked_studio_with_a_broken_folder_says_so_but_still_says_locked(studio):
    A, tmp = studio
    import datakey
    datakey.lock()
    (tmp / "photos").write_text("not a folder")
    assert ask(A)[:2] == (200, {"ok": False, "locked": True, "failing": ["photos folder"]})

def test_a_database_that_will_not_open_is_named_not_a_503(studio, monkeypatch):
    A, _ = studio
    import db as dbmod

    def broken(*a, **kw):
        raise RuntimeError("file is not a database: /secret/path")
    monkeypatch.setattr(dbmod, "connect", broken)
    code, body, raw = ask(A)
    assert code == 200 and body["failing"] == ["database"] and "secret" not in raw

def test_a_locked_studio_is_not_asked_to_open_its_database(studio, monkeypatch):
    A, _ = studio
    import datakey
    import db as dbmod
    datakey.lock()
    monkeypatch.setattr(dbmod, "connect", lambda *a, **kw: pytest.fail("opened while locked"))
    assert ask(A)[0] == 200

def test_writable_follows_a_folder_not_made_yet_to_its_parent(tmp_path):
    import health
    assert health.writable(tmp_path / "not" / "made" / "yet")
    assert not list(tmp_path.iterdir())
    (tmp_path / "f").write_text("x")
    assert not health.writable(tmp_path / "f") and not health.writable(tmp_path / "f" / "below")

def test_a_loop_that_stopped_coming_round_is_stuck_work(studio):
    A, _ = studio
    import jobs
    jobs.beat("gallery check", 600)
    assert ask(A)[0] == 200
    jobs.LOOPS["gallery check"]["at"] = time.time() - 600 - jobs.STUCK_AFTER - 5
    code, body, raw = ask(A)
    assert code == 200 and body["failing"] == ["background work stuck"] and "gallery" not in raw
    jobs.beat("gallery check", 600)
    assert ask(A)[1] == {"ok": True, "locked": False}
    jobs.LOOPS.pop("gallery check", None)

def test_a_long_pass_within_its_allowance_is_not_stuck(studio):
    A, _ = studio
    import jobs
    jobs.beat("backup", 60, longest=7 * 24 * 3600)
    jobs.LOOPS["backup"]["at"] = time.time() - 3 * 24 * 3600
    assert ask(A)[1] == {"ok": True, "locked": False}
    jobs.LOOPS.pop("backup", None)

def test_a_job_with_no_progress_for_a_day_is_stuck_and_one_that_moves_is_not(studio):
    A, _ = studio
    import jobs
    old = time.time() - jobs.STUCK_AFTER - 60
    jobs.JOBS["seal:9"] = dict(key="seal:9", label="Sealing photos", state="running", done=3, total=10, message="",
                               started=old, ended=None, link="", quiet=False)
    try:
        code, body, raw = ask(A)
        assert code == 200 and body["failing"] == ["background work stuck"] and "Sealing" not in raw
        jobs.JOBS["seal:9"]["done"] = 4
        assert ask(A)[1]["ok"] is True
        jobs.JOBS["seal:9"]["state"] = "done"
        assert ask(A)[1]["ok"] is True
    finally:
        jobs.JOBS.pop("seal:9", None)
        jobs._SEEN.pop("seal:9", None)

def test_the_answer_is_reused_for_a_few_seconds(studio, monkeypatch):
    A, _ = studio
    import health
    monkeypatch.setattr(health, "FRESH", 10)
    health._LAST.update(at=0.0, failing=None)
    calls = []
    real = health.database_opens
    monkeypatch.setattr(health, "database_opens", lambda *a: calls.append(1) or real(*a))
    for _ in range(5):
        assert ask(A)[0] == 200
    assert len(calls) == 1

def test_the_container_probe_stays_healthy_with_a_failing_check_over_https(studio, monkeypatch):
    A, tmp = studio
    (tmp / "photos").write_text("not a folder")
    r = A.app.test_client().get("/healthz", environ_base=E)
    assert r.status_code == 200 and json.loads(r.data)["failing"] == ["photos folder"]
    port, seen, stop = serve_once([(r.status_code, r.data)], app_certificate())
    monkeypatch.setenv("CRM_PORT", str(port))
    try:
        assert run_probe() == 0
    finally:
        stop()
    assert seen[0].startswith(b"GET /healthz HTTP/1.1\r\n")

