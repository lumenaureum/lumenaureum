import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import host_checked
from test_upgrade_from_120 import EXPECTED, _q, upgraded

E = {"REMOTE_ADDR": "127.0.0.1"}

@pytest.mark.parametrize("who", ["lane", "kim", "reyes", "diaz"])
def test_a_1_2_gallery_is_not_moved_until_it_has_a_new_passphrase(upgraded, who):

    A, c, taken, tmp_path = upgraded
    sid = EXPECTED["sessions_by_name"][who]
    gid = _q(A, "SELECT gallery_id FROM sessions WHERE id=?", (sid,))[0][0]
    assert _q(A, "SELECT cw_redo FROM galleries WHERE session_id=?", (sid,))[0][0] == 1
    old_dir = tmp_path / "host"
    before = (old_dir / gid / "index.html").read_text()
    new_dir = tmp_path / "host2"
    new_dir.mkdir()
    (new_dir / ".vault-root").write_text("")
    from vault import web as VW
    cfg = VW.config()
    cfg["gallery_hosts_prev"], cfg["gallery_host"] = [cfg["gallery_host"]], {"type": "local", "path": str(new_dir)}
    VW.write_config(cfg)
    host_checked(A)
    c.post("/galleries/move", environ_base=E)
    import threading
    for t in [t for t in threading.enumerate() if "move" in t.name]:
        t.join(timeout=120)
    assert _q(A, "SELECT gallery_id FROM sessions WHERE id=?", (sid,))[0][0] == gid
    assert not list(new_dir.glob("g-*")) or not (new_dir / gid).exists()
    assert (old_dir / gid / "index.html").read_text() == before
    hist = " ".join(r[0] for r in _q(A, "SELECT action FROM audit"))
    assert "Left on the earlier host until each has a new passphrase" in hist

