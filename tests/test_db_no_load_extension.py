import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

def _shipped_driver():

    from sqlcipher3 import dbapi2 as s
    c = s.connect(":memory:")
    try:
        return "OMIT_LOAD_EXTENSION" in {r[0] for r in c.execute("PRAGMA compile_options")}
    finally:
        c.close()

SHIPPED = pytest.mark.skipif(
    not _shipped_driver(),
    reason="this sqlcipher3 is the PyPI wheel (built able to load libraries); the shipped image builds its own without "
           "it (Dockerfile, sqlcipher stage), and CI's image job checks that build on amd64 and arm64")

def _no_load(con):

    assert not hasattr(con, "enable_load_extension") and not hasattr(con, "load_extension")
    assert "OMIT_LOAD_EXTENSION" in {r[0] for r in con.execute("PRAGMA compile_options")}
    for sql in ("SELECT load_extension('/nonexistent/x.so')", "SELECT load_extension('/nonexistent/x.so', 'f')"):
        with pytest.raises(Exception) as e:
            con.execute(sql)
        assert "no such function: load_extension" in str(e.value), e.value

@SHIPPED
def test_the_driver_itself_has_no_library_loading():
    from sqlcipher3 import dbapi2 as s
    c = s.connect(":memory:")
    try:
        _no_load(c)

        for base in type(c).__mro__:
            assert not hasattr(base, "enable_load_extension") and not hasattr(base, "load_extension")
    finally:
        c.close()

NATIVE_TRY = '''from flask import request

NETWORK = []


def register(ctx):
    def go():
        con = ctx.connect()
        out = []
        try:
            for name in ("enable_load_extension", "load_extension"):
                out.append(name + (": there" if hasattr(con, name) else ": none"))
            try:
                con.execute("SELECT load_extension(?)", (request.args["path"],))
                out.append("sql: loaded")
            except Exception as e:                     # noqa: BLE001
                out.append("sql: " + str(e))
        finally:
            con.close()
        return "|".join(out)

    ctx.app.add_url_rule("/tnoload/go", endpoint="tnoload_go", view_func=go)
'''

@SHIPPED
def test_a_plugin_cannot_load_a_library_through_ctx_connect(tmp_path, monkeypatch):
    from helpers import fresh_modules, signed_in_client
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "noload.py").write_text(NATIVE_TRY)
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_PLUGIN_DIRS", str(mine))
    monkeypatch.setenv("CRM_PLUGIN_DEV_DIRS", str(mine))
    fresh_modules()
    import app as A
    c = signed_in_client(A)
    assert "noload" in A.LOADED, A.PLUGIN_ERRORS
    out = c.get("/tnoload/go", query_string={"path": str(tmp_path / "x.so")},
                environ_base={"REMOTE_ADDR": "127.0.0.1"}).get_data(as_text=True)
    assert out == "enable_load_extension: none|load_extension: none|sql: no such function: load_extension", out

    con = A.connect()
    try:
        _no_load(con)
    finally:
        con.close()

def test_the_check_tells_the_wheel_from_the_shipped_driver():

    from sqlcipher3 import dbapi2 as s
    c = s.connect(":memory:")
    try:
        opts = {r[0] for r in c.execute("PRAGMA compile_options")}
        assert _shipped_driver() == ("OMIT_LOAD_EXTENSION" in opts)
        assert _shipped_driver() != hasattr(c, "enable_load_extension")
    finally:
        c.close()

