import json
import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "tools")]
from clockpin import freeze_clock
from helpers import fresh_modules
from make_fixture_group_190 import DAY, PASSWORD, figures

E = {"REMOTE_ADDR": "127.0.0.1"}
FIXTURE = ROOT / "tests" / "fixtures" / "group-1.9.0"
WAS = json.loads((FIXTURE / "figures.json").read_text())

@pytest.fixture
def upgraded(tmp_path, monkeypatch):
    for name in ("crm.db", "keyring.json"):
        shutil.copyfile(FIXTURE / name, tmp_path / name)
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.delenv("CRM_KEYRING", raising=False)
    freeze_clock(monkeypatch, on=DAY)
    fresh_modules()
    import app as A
    from vault import backup as B
    monkeypatch.setattr(B, "sealed_backup", lambda *a, **kw: None)
    from helpers import signed_in_client, unlock_new_install
    unlock_new_install(A, password=PASSWORD)
    return A, signed_in_client(A)

def test_the_studio_is_what_its_maker_says():

    t = {k: v["totals"] for k, v in WAS.items() if k.isdigit()}
    assert [(x["quoted"], x["paid"]) for x in t.values()] == [
        (86.4, 43.2), (0, 0), (0, 0), (35, 35), (35, 0), (432, 210.67), (324, 270)]
    assert [p[0] for p in WAS["6"]["plan"]] == [110.66, 110.66, 110.68]

    assert (WAS["year"]["total"], round(WAS["year"]["tax"], 2)) == (558.87, 41.4)

def test_every_payers_money_is_the_same_after_the_update(upgraded):
    A, _c = upgraded
    now = figures(A)
    assert now.keys() == WAS.keys()
    for k in WAS:
        assert now[k] == WAS[k], k

def test_working_on_moves_nothing_of_the_other_payers(upgraded):

    A, c = upgraded
    for sid in (1, 4, 5, 6, 7):
        c.post(f"/session/{sid}/files-go", data={"delivery_method": "sd"}, environ_base=E)
        with A.app.test_request_context():
            A.db()
            A.reapply_discount(sid)
            A.g.db.commit()
    now = figures(A)
    assert {k: v for k, v in now.items() if k != "files"} == {k: v for k, v in WAS.items() if k != "files"}

