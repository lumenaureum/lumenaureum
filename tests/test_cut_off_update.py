import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_upgrade_from_190 import PASSWORD, _open_studio, _sql
from test_restore_check_edges import st

LAYOUT_190 = 13

class Cut(BaseException):
    pass

@pytest.fixture
def old(tmp_path, monkeypatch):

    A, _c = _open_studio(tmp_path, monkeypatch)
    import about
    import datakey
    from vault import backup as BK
    datakey.set_unlocked(datakey.unwrap_password(PASSWORD))
    (tmp_path / "vault" / ".vault-root").write_text("")
    layouts = {}

    def sealed(db_path, faces=None, kind="db", keep=BK.KEEP):
        at = _sql(A, "PRAGMA user_version")[0][0]
        names = BK._sealed_backup(db_path, faces, kind, keep)
        layouts[names[0]] = at
        return names
    monkeypatch.setattr(BK, "sealed_backup", sealed)
    monkeypatch.setattr(about, "version", lambda: "2.0.0")
    if not _sql(A, "SELECT 1 FROM settings WHERE key='vault_master_pub' AND value != ''"):
        pytest.fail("the fixture has no master key: nothing would be backed up")
    migrate = A._migrate

    def start(cut):
        A._MIGRATED.clear()
        A._UPGRADE_BACKED.clear()

        def then(*a, **kw):
            migrate(*a, **kw)
            if cut:
                raise Cut
        monkeypatch.setattr(A, "_migrate", then)
        if cut:
            with pytest.raises(Cut):
                A.init_db()
        else:
            A.init_db()
            with A.app.test_request_context():
                A._note_update()
                A.db().commit()
    return A, start, layouts, BK

def kept(A):
    return [r[0] for r in _sql(A, "SELECT name FROM vault_objects WHERE kind='upgrade' AND deleted IS NULL GROUP BY name ORDER BY MIN(id)")]

def test_an_update_cut_off_again_and_again_keeps_the_one_real_copy(old):
    A, start, layouts, _BK = old
    for _ in range(5):
        start(cut=True)
    start(cut=False)
    assert list(layouts.values()) == [LAYOUT_190]
    assert kept(A) == list(layouts)
    note = json.loads(_sql(A, "SELECT value FROM settings WHERE key='update_notice'")[0][0])
    assert note["version"] == "2.0.0" and note["backup"] and note["backup_at"] and note["changed"]
    start(cut=False)
    assert len(layouts) == 1

def test_an_update_with_no_numbered_step_still_makes_its_copy(old, monkeypatch):

    A, start, layouts, _BK = old
    import about
    monkeypatch.setattr(about, "version", lambda: "1.9.0")
    start(cut=False)
    layouts.clear()
    monkeypatch.setattr(about, "version", lambda: "2.0.0")
    start(cut=False)
    assert list(layouts.values()) == [A.SCHEMA_VERSION]

def test_the_first_copy_of_an_update_is_never_pushed_out(old):

    A, _start, _layouts, BK = old
    con = A.connect()
    rows = [("older", "1.8.4"), ("first", "1.9.0"), ("second", None), ("third", "1.9.0"), ("fourth", "1.9.0"), ("fifth", "1.9.0"), ("now", None)]
    con.execute("UPDATE vault_objects SET deleted='x' WHERE kind LIKE 'upgrade%'")
    for n, _v in rows:
        for kind, name in (("upgrade", n), ("upgrade-faces", n + "-faces")):
            con.execute("INSERT INTO vault_objects (kind, name, backend, created) VALUES (?, ?, 'local', '2026-12-11T10:00:00')", (kind, f"db/{name}.age"))
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('upgrade_from', ?)", (json.dumps({f"db/{n}.age": v for n, v in rows if v}),))
    con.commit()
    BK.prune(con, BK.W.store_backends())
    con.close()
    assert kept(A) == [f"db/{n}.age" for n in ("first", "fourth", "fifth", "now")]
    faces = [r[0] for r in _sql(A, "SELECT name FROM vault_objects WHERE kind='upgrade-faces' AND deleted IS NULL ORDER BY id")]
    assert faces == [f"db/{n}-faces.age" for n in ("first", "fourth", "fifth", "now")]

def test_the_restore_page_goes_by_the_version_really_inside(old):
    A, start, _layouts, _BK = old
    import restore as R
    con = A.connect()
    assert R.still_at(con, "1.9.0", LAYOUT_190)
    con.close()
    start(cut=True)
    con = A.connect()
    assert not R.still_at(con, "1.9.0", A._schema_version(con))
    con.execute("DELETE FROM settings WHERE key='layout_from'")
    assert not R.still_at(con, "1.9.0", A._schema_version(con))
    con.execute("INSERT INTO settings (key, value) VALUES ('layout_from', ?)", (json.dumps({"from": "1.9.0", "to": "2.0.0"}),))
    con.execute("UPDATE settings SET value='2.0.1' WHERE key='app_version'")
    assert R.still_at(con, "2.0.1", 15) and not R.still_at(con, "2.0.0", 15)
    con.close()

ORDER = ("INSERT INTO print_orders (oid, gid, session_id, state, payload) VALUES (?, 'g', NULL, 'new', '{}')")

def test_the_review_names_the_print_orders_and_a_copy_that_cant_go_back(st):
    from flask import render_template
    A = st.A
    st.sql(ORDER, "order-1")
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('app_version', '1.9.0')")
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('layout_from', ?)", json.dumps({"from": "1.9.0", "to": "2.0.0"}))
    name = st.BK.sealed_backup(str(A.DB_PATH), None, kind="upgrade")[0]
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('upgrade_from', ?)", json.dumps({name: "1.9.0"}))
    st.sql(ORDER, "order-2")
    st.sql(ORDER, "order-3")
    p = st.check(name)
    assert (p["new_orders"], p["went_back"], p["updated_already"]) == (2, "", "1.9.0")
    with A.app.test_request_context("/"):
        page = render_template("restore.html", step="review", err=None, p=p, fresh=False, layout="base.html", need_code=False,
                               unchecked_words="", photos_root="/photos", data_dir="/data")
    assert "2 print orders came in after this backup and are not in it" in page
    assert "take you back to 1.9.0." in page and 'id="restore-went-back"' not in page
    assert "Its data was already changed by 2.0.0, which 1.9.0 can" in page

def test_a_copy_of_a_test_build_that_says_1_9_0_goes_back_to_that_build(st):

    from flask import render_template
    A = st.A
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('app_version', '1.9.0')")
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('upgrade_from', ?)", json.dumps({"db/before.age": "1.8.4"}))
    st.sql("DELETE FROM settings WHERE key='layout_from'")
    name = st.BK.sealed_backup(str(A.DB_PATH), None, kind="upgrade")[0]
    st.sql("INSERT OR REPLACE INTO settings (key, value) VALUES ('upgrade_from', ?)", json.dumps({name: "1.9.0"}))
    p = st.check(name)
    assert (p["went_back"], p["updated_already"]) == ("the 2.0 test build", "")
    assert p["test_build"] == dict(says="1.9.0", layout=A.SCHEMA_VERSION, came="1.8.4")
    with A.app.test_request_context("/"):
        page = render_template("restore.html", step="review", err=None, p=p, fresh=False, layout="base.html", need_code=False,
                               unchecked_words="", photos_root="/photos", data_dir="/data")
    assert "choose an earlier one" not in page and "start the 2.0 test build on this data" in page
    assert "a 2.0 test build that also calls itself 1.9.0" in page and "That build was an update from 1.8.4." in page

def test_today_says_how_a_print_order_gets_its_files_back(st, monkeypatch):
    A = st.A
    st.sql("INSERT INTO sessions (id, household_id, type, stage, gallery_id) VALUES (5, 1, 'family', 'booked', ?)", "g-" + "A" * 23)
    st.sql(ORDER, "order-1")
    st.sql("UPDATE print_orders SET session_id=5, state='needs_files'")
    items = next(f for f in A.hooks.today if f.__name__ == "today_items" and "print_core" in f.__code__.co_filename)
    on = next(c.cell_contents for c in items.__closure__ if getattr(c.cell_contents, "__name__", "") == "prints_on_now")
    ctx = on.__closure__[0].cell_contents
    monkeypatch.setattr(ctx, "plugin_on", lambda n: True)
    with A.app.test_request_context("/"):
        (it,) = items()
    assert "Build the gallery again" in it["text"] and it["link"].endswith("?s=5#gallery")
    folder = A.app.config["gallery_module"].OUT_ROOT / ("g-" + "A" * 23)
    folder.mkdir(parents=True)
    (folder / "manifest.bin").write_bytes(b"m")
    with A.app.test_request_context("/"):
        assert items() == []

