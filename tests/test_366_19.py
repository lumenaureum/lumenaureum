import base64
import io
import json
import os
import sys
import zipfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules
from test_300_plugin_install import (CODE, E, FILES, NAME, add_file, build, keyed, notice, on,
                                     plant_folder, studio, turn_on)

OTHER = "other_tool"
OTHER_CODE = b'''import os

def register(ctx):
    os.environ["LA_OTHER_TOOL_REGISTERED"] = "1"
    ctx.switchable(default=True, label="Other tool", about="Another plugin for the tests.")
'''

def _files_of(m, data):
    import plugin_install as P
    return P.verify_package(data)[1]

def test_a_1_8_2_studio_upgrades_folder_gone_plugins_run_switches_kept(keyed, tmp_path, monkeypatch):
    P = keyed
    A, c = studio(tmp_path, monkeypatch)
    m1, d1 = build()
    m2, d2 = build(name=OTHER, files={f"{OTHER}.py": OTHER_CODE})
    add_file(A, c, d1)
    add_file(A, c, d2)
    turn_on(A)

    plant_folder(tmp_path, json.loads(zipfile.ZipFile(io.BytesIO(d1)).read("manifest.json")), _files_of(m1, d1), on=True)
    plant_folder(tmp_path, json.loads(zipfile.ZipFile(io.BytesIO(d2)).read("manifest.json")), _files_of(m2, d2), on=False)
    (tmp_path / "plugins" / ".new-sample_tool-0a1b").mkdir()
    for k in ("LA_SAMPLE_TOOL_RAN", "LA_SAMPLE_TOOL_REGISTERED", "LA_OTHER_TOOL_REGISTERED"):
        monkeypatch.delenv(k, raising=False)

    fresh_modules()
    import app as A
    assert NAME not in A.LOADED and "LA_SAMPLE_TOOL_RAN" not in os.environ
    assert (tmp_path / "plugins").is_dir()
    from helpers import signed_in_client
    c = signed_in_client(A)
    assert not (tmp_path / "plugins").exists()
    assert NAME in A.LOADED and os.environ.get("LA_SAMPLE_TOOL_REGISTERED") == "1" and on(A)
    assert OTHER in A.ADDED_OFF and OTHER not in A.LOADED and "LA_OTHER_TOOL_REGISTERED" not in os.environ
    assert not A.PLUGIN_ERRORS

    assert c.get("/sample-tool", environ_base=E).get_data() == b"from the assets folder"
    here = Path(A.PLUGINS_LOADED[-1]["folder"])
    assert sorted(p.relative_to(here).as_posix() for p in here.rglob("*")) == \
        [f"{NAME}_assets", f"{NAME}_assets/note.txt", f"{NAME}_data.json"]
    assert oct(here.parent.stat().st_mode & 0o777) == "0o700"
    assert not str(here).startswith(str(tmp_path))
    from test_300_plugin_install import text
    page = text(c.get("/settings/plugins?tab=installed", environ_base=E))
    assert "Version 1.0.0. Off: nothing of it runs until you turn it on." in page

    A, c = studio(tmp_path, monkeypatch)
    assert NAME in A.LOADED and OTHER in A.ADDED_OFF and not A.PLUGIN_ERRORS
    assert not (tmp_path / "plugins").exists()

    r = c.post("/settings/plugins", data={"name": OTHER, "turn": "on"}, environ_base=E)
    assert r.status_code == 302 and not (tmp_path / "plugins").exists()
    A, c = studio(tmp_path, monkeypatch)
    assert OTHER in A.LOADED and os.environ.get("LA_OTHER_TOOL_REGISTERED") == "1"

def test_a_folder_with_something_else_in_it_keeps_that(keyed, tmp_path, monkeypatch):

    A, c = studio(tmp_path, monkeypatch)
    (tmp_path / "plugins" / NAME).mkdir(parents=True)
    (tmp_path / "plugins" / "README.txt").write_text("mine")
    A, c = studio(tmp_path, monkeypatch)
    assert sorted(os.listdir(tmp_path / "plugins")) == ["README.txt"]

def test_no_code_is_written_and_a_dead_process_folder_is_cleared(keyed, tmp_path, monkeypatch):
    P = keyed
    files = dict(FILES, **{f"{NAME}_assets/helper.py": b"x = 1\n", f"{NAME}_assets/app.js": b"var a = 1;"})
    _m, data = build(files=files)
    _m, got = P.verify_package(data)
    base = P._files_base()
    dead = base / f"{P.FILES_PREFIX}999999999-zz"
    dead.mkdir(exist_ok=True)
    monkeypatch.setattr(P, "_FILES_DIR", [])
    try:
        path = P.unpack_files(NAME, got)
        here = path.parent
        assert path.name == f"{NAME}.py" and not path.exists()
        written = sorted(p.relative_to(here).as_posix() for p in here.rglob("*") if p.is_file())
        assert written == [f"{NAME}_assets/app.js", f"{NAME}_assets/note.txt", f"{NAME}_data.json"]
        assert all(oct(p.stat().st_mode & 0o777) == "0o600" for p in here.rglob("*") if p.is_file())
        assert not dead.exists()
        assert P.unpack_files(NAME, got) == path
    finally:
        import shutil
        shutil.rmtree(dead, ignore_errors=True)

def test_a_damaged_record_never_runs_and_says_so(keyed, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    add_file(A, c, build()[1])
    turn_on(A)
    con = A.connect()
    rec = json.loads(con.execute("SELECT value FROM settings WHERE key='plugin_package_sample_tool'").fetchone()[0])
    rec["package"] = base64.b64encode(b"not a zip").decode()
    con.execute("UPDATE settings SET value=? WHERE key='plugin_package_sample_tool'", (json.dumps(rec),))
    con.commit()
    con.close()
    monkeypatch.delenv("LA_SAMPLE_TOOL_RAN", raising=False)
    A, c = studio(tmp_path, monkeypatch)
    assert NAME not in A.LOADED and "LA_SAMPLE_TOOL_RAN" not in os.environ
    assert len(A.PLUGIN_ERRORS) == 1 and A.PLUGIN_ERRORS[0].startswith(f"{NAME} (added): ")

def test_a_full_dev_shm_falls_back_to_the_temp_folder(keyed, monkeypatch):
    P = keyed
    if not (os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK)):
        return
    _m, data = build()
    _m, got = P.verify_package(data)
    monkeypatch.setattr(P, "_FILES_DIR", [])
    monkeypatch.setattr(P, "_NO_SHM", [])
    real = P._unpack

    shm = Path("/dev/shm")

    def full(name, files):
        if P.files_dir().parent == shm:
            raise OSError(28, "No space left on device")
        return real(name, files)
    monkeypatch.setattr(P, "_unpack", full)
    path = P.unpack_files(NAME, got)
    assert P.files_dir().parent != shm and P._NO_SHM and (path.parent / f"{NAME}_assets" / "note.txt").is_file()

