import gc

import flask

from helpers import fresh_modules

def _copies():
    gc.collect()
    return sum(1 for o in gc.get_objects() if isinstance(o, flask.Flask))

def test_an_earlier_copy_of_the_app_is_freed(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_GALLERY_ROOT", str(tmp_path / "galleries"))
    fresh_modules()
    import app
    before = _copies()
    for _ in range(4):
        fresh_modules()
        import app
    assert _copies() <= 2 * before

