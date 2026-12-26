import errno
import html
import os

import pytest

from test_restore_check_edges import st, upload

E = {"REMOTE_ADDR": "127.0.0.1"}
FULL, DEAD = OSError(errno.ENOSPC, "No space left on device"), OSError(errno.EIO, "Input/output error")
SAID = {"full": "is full, so the backup could not be checked. Nothing was changed. Free ",
        "dead": "The backup could not be read, because the disk or the backup location didn't answer. Nothing was changed."}

def breaks(st, monkeypatch, step, err):

    from vault import backends as B, unpack
    real_get, real_new = B.LocalBackend.get_stream, unpack.write_new

    def get(self, name, w):
        if step == "the sealed file" and name == st.name or step == "the sealed face photos" and name == st.faces:
            w.write(b"some")
            raise err
        return real_get(self, name, w)

    def new(path, src, size):
        if step == os.path.basename(path):
            with open(path, "wb") as f:
                f.write(src.read(1))
            raise err
        return real_new(path, src, size)
    monkeypatch.setattr(B.LocalBackend, "get_stream", get)
    monkeypatch.setattr(unpack, "write_new", new)
    if step == "the database's own files":
        real = st.R.D.connect

        def connect(path, *a, **k):
            if "crm.db" in str(path) and str(path) != str(st.A.DB_PATH):
                raise RuntimeError("could not open the copy") from err
            return real(path, *a, **k)
        monkeypatch.setattr(st.R.D, "connect", connect)
    if step == "the folder":
        real_mk = os.makedirs
        monkeypatch.setattr(os, "makedirs", lambda p, *a, **k: (_ for _ in ()).throw(err) if "restor" in str(p) else real_mk(p, *a, **k))

STEPS = ["the folder", "the sealed file", "crm.db", "keyring.json", "the database's own files", "the sealed face photos", "1.jpg"]

@pytest.mark.parametrize("what", ["full", "dead"])
@pytest.mark.parametrize("step", STEPS)
def test_a_disk_that_fails_at_any_step_is_never_a_damaged_backup(st, monkeypatch, step, what):
    with monkeypatch.context() as m:
        breaks(st, m, step, FULL if what == "full" else DEAD)
        st.refused(SAID[what], st.name)
    assert st.check(st.name)["faces"] == "restored"

def test_an_upload_and_an_earlier_copy_say_it_too(st, monkeypatch):
    def save(to):
        raise FULL
    st.refused(SAID["full"], "upload", upload=type("U", (), dict(filename="x.age", save=staticmethod(save)))())
    aside = st.R.aside_root() / "2026-01-02-030405"
    aside.mkdir(parents=True)
    (aside / "crm.db").write_bytes(b"x" * 100)
    monkeypatch.setattr(st.R.shutil, "copy2", lambda *a: (_ for _ in ()).throw(FULL))
    st.refused(SAID["full"], "aside", stamp="2026-01-02-030405")

def test_a_file_that_was_read_and_is_not_good_is_still_damaged(st, tmp_path):
    good = (st.vault / st.name).read_bytes()
    for i, blob in enumerate((good[:len(good) // 2], b"", good[:-600] + bytes([good[-600] ^ 1]) + good[-599:])):
        (tmp_path / f"b{i}.age").write_bytes(blob)
        st.refused("That file is damaged or isn't a Lumen Aureum backup", "upload", upload=upload(tmp_path / f"b{i}.age"))

def page(r):
    return html.unescape(r.get_data(as_text=True))

def test_it_is_not_counted_as_a_wrong_key(st, monkeypatch):
    from helpers import signed_in_client
    c = signed_in_client(st.A)
    fails = []
    th = st.A.app.config["key_throttle"]
    monkeypatch.setattr(th, "fail", lambda *a: fails.append(a))
    breaks(st, monkeypatch, "crm.db", FULL)
    r = c.post("/vault/restore", data={"go": "check", "source": st.name, "secret": st.secret}, environ_base=E)
    assert r.status_code == 400 and SAID["full"] in page(r) and "damaged" not in page(r).split("Nothing was changed")[0][-300:]
    assert fails == []

@pytest.mark.parametrize("what", ["full", "dead"])
@pytest.mark.parametrize("step", ["the sealed file", "crm.db", "keyring.json"])
def test_check_the_newest_backup_opens_says_it_too(st, monkeypatch, step, what):
    from vault import web as W
    with monkeypatch.context() as m:
        breaks(st, m, step, FULL if what == "full" else DEAD)
        (_where, ok, words), = W.check_backup(st.A.connect, st.secret)
        assert not ok and SAID[what] in words and "master key" not in words
        from helpers import signed_in_client
        c = signed_in_client(st.A)
        c.post("/vault/check", data={"secret": st.secret}, environ_base=E)
        assert st.sql("SELECT action FROM audit WHERE action LIKE 'Checked the newest%'") == [("Checked the newest backup: it could not be read",)]
    assert W.check_backup(st.A.connect, st.secret)[0][1]

