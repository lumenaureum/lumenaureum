import io
import os
import sys
import time

import pytest
from latens_arca import absoluta

pytestmark = pytest.mark.real_clock("sets carry epoch deadlines that the collect script and the app compare with the real time; no calendar date is read")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client
import helpers_arca as H

class Recording(H.Folder):

    def __init__(self, root):
        super().__init__(root)
        self.deleted = []
        self.refuse_delete = set()
        self.list_down = False
        self.put_fails_on = None

    def delete(self, name):
        if name.rsplit("/", 1)[-1] in self.refuse_delete:
            raise OSError("Connection reset by peer")
        self.deleted.append(name)
        super().delete(name)

    def list(self, prefix=""):
        if self.list_down:
            raise OSError("Connection timed out")
        return super().list(prefix)

    def put_stream(self, name, reader, content_type=None, cache_control=None):
        if self.put_fails_on and name.rsplit("/", 1)[-1] == self.put_fails_on:
            raise OSError("Connection reset by peer")
        return super().put_stream(name, reader, content_type, cache_control)

def _parts(tmp_path, n):
    out = []
    for i in range(1, n + 1):
        p = tmp_path / f"part{i}.html"
        p.write_bytes(os.urandom(3000 + i))
        out.append(p)
    return out

def _claim(host, set_id, part=1):

    import arcacollect as AC
    h = "ab" * 48
    d = host.root / set_id
    (d / f"arca-{part}.bin").rename(d / f"claimed-{part}-{h[:16]}.bin")
    st = (d / "state.php").read_bytes().replace(f"p{part}=waiting".encode(), f"p{part}=claimed:{h}:{int(time.time())}".encode())
    (d / "state.php").write_bytes(st)
    assert AC.parse_state(st)
    return f"claimed-{part}-{h[:16]}.bin"

def test_the_parts_go_first_and_the_htaccess_last_and_the_folder_is_proved_gone(tmp_path):
    import arcacollect as AC
    host = Recording(tmp_path / "host")
    up = AC.upload_set(_parts(tmp_path, 3), time.time() + 86400, "https://www.example.com/g", host=host)
    claimed = _claim(host, up.set_id, 2)
    assert AC.remove_set(up.set_id, host=host, parts=3) is True
    assert not (host.root / up.set_id).exists()
    order = [n.split("/", 1)[1] for n in host.deleted]
    assert order[-1] == ".htaccess" and order[-2] == "collect.php"
    data = [i for i, n in enumerate(order) if n.endswith(".bin")]
    assert claimed in order and max(data) < order.index("state.php")

def test_a_part_that_will_not_delete_keeps_the_htaccess_and_is_not_called_removed(tmp_path):
    import arcacollect as AC
    host = Recording(tmp_path / "host")
    up = AC.upload_set(_parts(tmp_path, 2), time.time() + 86400, "https://www.example.com/g", host=host)
    host.refuse_delete = {"arca-1.bin"}
    assert AC.remove_set(up.set_id, host=host, parts=2) is False
    d = host.root / up.set_id
    assert (d / "arca-1.bin").is_file() and (d / ".htaccess").is_file()
    assert not (d / "arca-2.bin").exists()
    host.refuse_delete = set()
    assert AC.remove_set(up.set_id, host=host, parts=2) is True and not d.exists()

def test_a_listing_that_fails_still_deletes_every_part_but_proves_nothing(tmp_path):
    import arcacollect as AC
    host = Recording(tmp_path / "host")
    up = AC.upload_set(_parts(tmp_path, 3), time.time() + 86400, "https://www.example.com/g", host=host)
    host.list_down = True
    assert AC.remove_set(up.set_id, host=host) is False
    d = host.root / up.set_id
    assert not any(d.glob("arca-*.bin"))
    host.list_down = False
    assert AC.remove_set(up.set_id, host=host) is True and not d.exists()

def test_a_held_set_is_tried_at_each_check_and_its_history_waits_until_it_is_gone(tmp_path):
    import sqlite3
    import arcacollect as AC
    host = Recording(tmp_path / "host")
    up = AC.upload_set(_parts(tmp_path, 1), time.time() + 86400, "https://www.example.com/g", host=host)
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    AC.hold(con, up.set_id, sid=7, parts=1, history="Sealed file replaced by a newer one: taken off the web host")
    host.refuse_delete = {"arca-1.bin"}
    said = []
    audit = lambda text, sid=None: said.append((sid, text))
    for _ in range(AC.STUCK_TRIES):
        assert AC.retry_held(con, audit, host) == 0
    assert not said and list(AC.stuck(con)) == [up.set_id]
    host.refuse_delete = set()
    assert AC.retry_held(con, audit, host) == 1
    assert said == [(7, "Sealed file replaced by a newer one: taken off the web host")]
    assert not AC.held(con) and not (host.root / up.set_id).exists()

    up2 = AC.upload_set(_parts(tmp_path, 1), time.time() + 86400, "https://www.example.com/g", host=host)
    AC.hold(con, up2.set_id, sid=8, parts=1, making=True)
    assert AC.retry_held(con, audit, host, busy=lambda sid: sid == 8) == 0 and (host.root / up2.set_id).is_dir()
    assert not AC.stuck(con, tries=0)
    assert AC.retry_held(con, audit, host, busy=lambda sid: False) == 1 and not (host.root / up2.set_id).exists()
    assert len(said) == 1

@pytest.fixture
def studio(tmp_path, monkeypatch):
    H.env_vars(tmp_path, monkeypatch)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    return A, c

def _host(A, monkeypatch, tmp_path):
    host = Recording(tmp_path / "web" / "g")
    monkeypatch.setitem(A.app.config, "gallery_arca", dict(
        base_url=lambda: "https://www.example.com/g/", host=lambda: host, caps=lambda: dict(H.OK_CAPS),
        static=lambda: False, has_host=lambda: True))
    return host

def _held(A, sid=None):
    import arcacollect as AC
    con = A.connect()
    try:
        return AC.held(con, sid)
    finally:
        con.close()

def test_a_replaced_set_that_will_not_come_off_is_held_and_history_waits(studio, tmp_path, monkeypatch):
    import arcacollect as AC
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    host = _host(A, monkeypatch, tmp_path)
    H.make(c, sid, "collect")
    folder = H.rows(A, sid)[0]["host_path"].split("/")[0]
    host.refuse_delete = {"arca-1.bin"}
    H.make(c, sid, "collect")
    old, new = H.rows(A, sid)
    assert old["collect_state"] == "replaced" and new["collect_state"] == "waiting"
    lines = [a for a, _n, _w in H.history(A, sid)]
    assert "Sealed file replaced by a newer one: taken off the web host" not in lines
    assert any(a.startswith("Sealed file replaced by a newer one: it could not be taken off the web host yet") for a in lines)
    assert (host.root / folder / "arca-1.bin").is_file() and (host.root / folder / ".htaccess").is_file()
    assert list(_held(A, sid)) == [folder]
    import jobs
    assert "The sealed file it replaced could not be taken off the web host yet" in jobs.JOBS[f"sealed-file:{sid}"]["message"]
    assert "Still being taken off the web host" in c.get(f"/session/{sid}/sealed-file", environ_base=H.E).get_data(as_text=True)

    host.refuse_delete = set()
    con = A.connect()
    said = []
    try:
        assert AC.retry_held(con, lambda text, sid=None: said.append((text, sid)), host) == 1
    finally:
        con.close()
    assert said == [("Sealed file replaced by a newer one: taken off the web host", sid)]
    assert not (host.root / folder).exists() and not _held(A)

def test_a_make_that_fails_partway_leaves_no_folder_on_the_web_host(studio, tmp_path, monkeypatch):
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    host = _host(A, monkeypatch, tmp_path)
    host.put_fails_on = "collect.php"
    H.make(c, sid, "collect")
    assert H.rows(A, sid) == []
    assert not [p for p in host.root.iterdir() if p.name.startswith("c-")]
    assert not _held(A)

    host.refuse_delete = {"arca-1.bin"}
    H.make(c, sid, "collect")
    (folder,) = [p.name for p in host.root.iterdir() if p.name.startswith("c-")]
    held = _held(A, sid)
    assert list(held) == [folder] and not held[folder]["making"] and int(held[folder]["n"]) == 1

def test_purge_removes_a_set_still_being_put_on_the_web_host(studio, tmp_path, monkeypatch):
    import arcacollect as AC
    A, c = studio
    hid, sid = H.new_arca_session(A, c)
    host = _host(A, monkeypatch, tmp_path)
    folder = AC.new_set_id()
    con = A.connect()
    try:
        AC.hold(con, folder, sid=sid, parts=1, making=True)
        con.commit()
    finally:
        con.close()
    host.put_stream(f"{folder}/.htaccess", io.BytesIO(b"x"))
    host.put_stream(f"{folder}/arca-1.bin", io.BytesIO(b"ciphertext"))
    c.post(f"/client/{hid}/delete", data={"confirm": "PURGE"}, environ_base=H.E)
    assert not (host.root / folder).exists() and not _held(A)

def test_each_new_sealed_file_has_a_new_passphrase_the_old_letter_does_not_open(studio, tmp_path, monkeypatch):
    A, c = studio
    monkeypatch.setattr(A, "html_pdf", lambda html, name: html)
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    host = _host(A, monkeypatch, tmp_path)
    first_word = H.word(A, sid)
    H.make(c, sid, "collect")
    assert H.word(A, sid) == first_word
    (one,) = H.rows(A, sid)
    absoluta.open((host.root / one["host_path"]).read_bytes(), first_word)
    H.make(c, sid, "drive")
    old, new = H.rows(A, sid)
    second_word = H.word(A, sid)
    assert second_word != first_word and len(second_word.split(" ")) == len(first_word.split(" "))
    part = tmp_path / "sealed" / str(sid) / new["set_id"] / "part-1.html"
    data = part.read_bytes()
    absoluta.open(data, second_word)
    with pytest.raises(Exception):
        absoluta.open(data, first_word)
    lines = [a for a, _n, _w in H.history(A, sid)]
    assert ("Sealed file passphrase replaced: the newer sealed file has its own, and an earlier letter's passphrase "
            "does not open it") in lines

    from plugins.letters import word_lines
    assert c.get(f"/letters/{sid}/sealed-file-letter.pdf?set={old['set_id']}", environ_base=H.E).status_code == 404
    letter = c.get(f"/letters/{sid}/sealed-file-letter.pdf?set={new['set_id']}", environ_base=H.E).get_data(as_text=True)
    assert "<br>".join(word_lines(second_word)) in letter and "<br>".join(word_lines(first_word)) not in letter
    page = c.get(f"/session/{sid}/sealed-file", environ_base=H.E).get_data(as_text=True)
    assert "Its letter's passphrase no longer applies" in page and "gets a new passphrase" in page

