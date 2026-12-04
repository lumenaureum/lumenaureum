import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from cutswap import POINTS, Dir, run_cut_then_resume
from helpers import TEST_PASSWORD, fresh_modules, signed_in_client
from test_pq_upgrade import VAULT_BEFORE, build_old_studio, capture_vault

try:
    import paramiko
    from test_207_160 import cfg as sftp_cfg, sftpd
except ImportError:
    sftp_cfg = None

@pytest.mark.parametrize("point,what", POINTS)
def test_a_stop_part_way_through_an_overwrite_on_an_sftp_vault_loses_nothing(tmp_path, monkeypatch, request, point,
                                                                               what):
    if sftp_cfg is None:
        pytest.skip("paramiko is not installed")
    sftpd = request.getfixturevalue("sftpd")
    freeze_clock(monkeypatch)
    (tmp_path / "storage.json").write_text(json.dumps({"primary": sftp_cfg(sftpd)}))
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_PHOTOS_ROOT", str(tmp_path / "photos"))
    monkeypatch.setenv("CRM_GALLERY_ROOT", str(tmp_path / "galleries"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    monkeypatch.delenv("CRM_UNLOCK_KEY_FILE", raising=False)
    monkeypatch.delenv("CRM_KEYRING", raising=False)
    fresh_modules()
    import app as A
    import jobs
    import photostore
    import pqupgrade
    from vault import web as VW
    monkeypatch.setattr(photostore, "PHOTOS_ROOT", tmp_path / "photos")
    monkeypatch.setattr(photostore, "ROOT", tmp_path / "photos" / "sealed")
    jobs.JOBS.clear()
    pqupgrade.BLOCKED.clear(); pqupgrade.STATE.clear(); pqupgrade.HOOK[0] = None
    c = signed_in_client(A, classic=True)
    VW.PATHS.update(db=tmp_path / "crm.db", faces=tmp_path / "faces")
    build_old_studio(A, tmp_path)
    store = Path(sftpd["root"]) / "g"
    capture_vault(A, store, c.master_secret)
    try:
        run_cut_then_resume(A, Dir(store), point, what, c.master_secret, lambda: store,
                            lambda new: pqupgrade.run(A.connect, c.master_secret, new, password=TEST_PASSWORD))
    finally:
        VAULT_BEFORE.clear()
        pqupgrade.HOOK[0] = None

