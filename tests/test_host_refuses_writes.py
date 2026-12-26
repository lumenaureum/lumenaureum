import io
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_207_160 as T
from clockpin import freeze_clock
from test_207_160 import cfg, paramiko, sftpd
from test_download_gallery import build, env, join, row, session

E = {"REMOTE_ADDR": "127.0.0.1"}
BIG = os.urandom(3 << 20)

def host_that(monkeypatch, write):

    class Handle(T._Handle):
        def write(self, offset, data):
            data = write(offset, data)
            if data is None:
                return paramiko.SFTP_FAILURE
            return super().write(offset, data) if data else paramiko.SFTP_OK
    monkeypatch.setattr(T, "_Handle", Handle)

HOSTS = {
    "full from the first byte": lambda at, b: None,
    "full after 100 KB": lambda at, b: b if at < 100_000 else None,
    "full for a moment": lambda at, b: None if 1_000_000 <= at < 1_040_000 else b,
    "says OK, keeps 128 KB": lambda at, b: b if at < 128 * 1024 else b"",
    "says OK, keeps nothing": lambda at, b: b"",
}

@pytest.mark.parametrize("how", HOSTS)
def test_a_file_the_sftp_host_did_not_keep_is_never_uploaded(sftpd, monkeypatch, how):
    from vault import backends as B
    host_that(monkeypatch, HOSTS[how])
    be = B.from_config(cfg(sftpd))
    with be.session():
        with pytest.raises(OSError, match="out of space"):
            be.put_stream("gal/photo.bin", io.BytesIO(BIG))
        assert be.stat("gal/photo.bin") is None
    assert os.listdir(os.path.join(sftpd["root"], "g", "gal")) == []

def test_a_host_with_room_keeps_every_byte(sftpd):
    from vault import backends as B
    be = B.from_config(cfg(sftpd))
    assert be.put_stream("gal/photo.bin", io.BytesIO(BIG))[0] == len(BIG)
    out = io.BytesIO()
    be.get_stream("gal/photo.bin", out)
    assert out.getvalue() == BIG and be.put_stream("gal/empty", io.BytesIO(b""))[0] == 0

@pytest.mark.parametrize("host", ["hides dot files", "gives no size"])
@pytest.mark.parametrize("keeps", [True, False])
def test_a_host_that_gives_no_size_for_the_piece(sftpd, monkeypatch, host, keeps):

    from vault import backends as B
    if not keeps:
        host_that(monkeypatch, HOSTS["says OK, keeps 128 KB"])
    real = paramiko.SFTPClient.stat

    def stat(self, path):
        a = real(self, path)
        if host == "gives no size":
            a.st_size = None
        elif os.path.basename(path).startswith("."):
            raise FileNotFoundError(2, "No such file")
        return a
    monkeypatch.setattr(paramiko.SFTPClient, "stat", stat)
    be = B.from_config(cfg(sftpd))
    if host == "gives no size" or keeps:
        assert be.put_stream("gal/photo.bin", io.BytesIO(BIG))[0] == len(BIG)
        assert os.listdir(os.path.join(sftpd["root"], "g", "gal")) == ["photo.bin"]
    else:
        with pytest.raises(OSError, match="were kept there"):
            be.put_stream("gal/photo.bin", io.BytesIO(BIG))
        assert os.listdir(os.path.join(sftpd["root"], "g", "gal")) == []

def test_a_folder_and_s3_storage_are_checked_the_same_way(tmp_path, monkeypatch):
    from vault import backends as B
    be = B.LocalBackend.init_root(str(tmp_path / "web"))
    real = os.path.getsize
    monkeypatch.setattr(os.path, "getsize", lambda p: 0 if str(p).endswith(".part") else real(p))
    with pytest.raises(OSError, match="were kept there"):
        be.put_stream("gal/a.bin", io.BytesIO(b"sealed"))
    assert os.listdir(tmp_path / "web" / "gal") == []
    s3 = B.S3Backend("b", "k", "s", endpoint="https://s3.example.com")
    monkeypatch.setattr(s3.s3, "upload", lambda key, r, **kw: r.read())
    for there in (None, 0, 3):
        monkeypatch.setattr(s3.s3, "head", lambda key, there=there: there)
        with pytest.raises(OSError, match="were kept there"):
            s3.put_stream("gal/a.bin", io.BytesIO(b"sealed"))
    monkeypatch.setattr(s3.s3, "head", lambda key: 6)
    assert s3.put_stream("gal/a.bin", io.BytesIO(b"sealed"))[0] == 6

def test_a_gallery_on_a_full_host_is_not_online_and_says_why(env, monkeypatch):
    A, c, G, tmp, src, host = env
    from vault import backends as VB
    real, full, sent = VB.LocalBackend.put_stream, [True], []

    def put(self, name, reader, *a, **kw):
        if self.public:
            sent.append(name)
        if full[0] and self.public and name.endswith(".bin"):
            raise VB.NotStored("only 0 of 9 bytes were kept there. It is probably out of space.")
        return real(self, name, reader, *a, **kw)
    monkeypatch.setattr(VB.LocalBackend, "put_stream", put)
    sid = session(A, "realestate", delivery_method="link")
    build(c, sid, src)
    join("gal-up", sid)
    if row(A, "SELECT upload_state FROM galleries WHERE session_id=?", (sid,))[0] != "error":
        c.post(f"/session/{sid}/gallery/upload", environ_base=E)
        join("gal-up", sid)
    state, err = row(A, "SELECT upload_state, upload_error FROM galleries WHERE session_id=?", (sid,))
    assert (state, err) == ("error", G.HOST_FULL)
    page = c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)
    assert "probably out of space" in page and "Copy link" not in page
    assert any(n.endswith("/sealed.php") for n in sent) and not any(n.endswith("/index.html") for n in sent)
    assert "A gallery upload failed. Your web host" in c.get("/alerts", environ_base=E).get_data(as_text=True)
    full[0] = False
    c.post(f"/session/{sid}/gallery/upload", environ_base=E)
    join("gal-up", sid)
    assert row(A, "SELECT upload_state, upload_error FROM galleries WHERE session_id=?", (sid,)) [0] == "up"
    assert "A gallery upload failed" not in c.get("/alerts", environ_base=E).get_data(as_text=True)

def test_every_reason_is_said_in_plain_words():
    from plugins import gallery as G
    k = paramiko.Ed25519Key.from_private_key(io.StringIO(T._ed25519_pem()))
    for e, said in ((paramiko.BadHostKeyException("h", k, k), G.HOST_KEY), (paramiko.AuthenticationException("Authentication failed."), G.HOST_SIGN_IN),
                    (paramiko.SSHException("Error reading SSH protocol banner"), G.HOST_ANSWER), (EOFError(), G.HOST_ANSWER),
                    (paramiko.SSHException(""), G.HOST_ANSWER),
                    (UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"), G.HOST_ANSWER)):
        assert G.upload_problem(e) == said and said.startswith("Your web host "), e
    assert G.upload_problem(ConnectionRefusedError(), "h.example").startswith("Couldn't reach your web host (h.example)")
    assert G.upload_problem(RuntimeError("its own words")) == "its own words"
    assert G.upload_problem(OSError()) != ""

@pytest.mark.real_clock("sets a file's age in seconds against the same time.time() the app measures it with")
def leave(folder, name, hours=0):
    p = os.path.join(str(folder), name)
    with open(p, "wb") as f:
        f.write(b"half")
    at = time.time() - hours * 3600
    os.utime(p, (at, at))
    return p

@pytest.mark.parametrize("kind", ["folder", "sftp"])
def test_old_pieces_go_and_nothing_else(sftpd, tmp_path, kind):
    from vault import backends as B
    be = B.LocalBackend.init_root(str(tmp_path / "web")) if kind == "folder" else B.from_config(cfg(sftpd))
    be.put_stream("gal/index.html", io.BytesIO(b"page"))
    d = tmp_path / "web" / "gal" if kind == "folder" else os.path.join(sftpd["root"], "g", "gal")
    old, new, own = leave(d, ".e39932a7b8d8.part", 30), leave(d, ".81c1b202b126.part"), leave(d, ".000000000001.part", 30)
    other = leave(d, ".notes.part", 30)
    B._WRITING.add(".000000000001.part")
    try:
        assert be.sweep_parts("gal/") == 1 and not os.path.exists(old)
        assert os.path.exists(new)
        assert be.sweep_parts("gal/", older=0) == 1 and not os.path.exists(new)
        assert os.path.exists(own) and os.path.exists(other) and be.stat("gal/index.html") == 4
    finally:
        B._WRITING.discard(".000000000001.part")
    assert be.sweep_parts("nowhere/") == 0

def test_a_backup_and_a_take_down_remove_what_an_interrupted_one_left(env, monkeypatch, tmp_path):
    A, c, G, tmp, src, host = env
    freeze_clock(monkeypatch)
    from vault import backends as B, backup as BK
    store = tmp_path / "store"
    bk = B.LocalBackend.init_root(str(store))
    monkeypatch.setattr(BK.W, "store_backends", lambda: [bk])
    BK.sealed_backup(str(A.DB_PATH), None, kind="manual")
    p = leave(store / "db", ".e39932a7b8d8.part", 48)
    BK.sealed_backup(str(A.DB_PATH), None, kind="manual")
    assert not os.path.exists(p) and len(bk.list("db/")) == 2
    gid = "g-" + "A" * 23
    (host / gid).mkdir()
    (host / gid / "index.html").write_text("page")
    leave(host / gid, ".81c1b202b126.part")
    G.remove_from(gid, G.gallery_host())
    assert not (host / gid).exists()

def test_the_app_starts_when_the_disk_is_full(tmp_path, monkeypatch):
    import errno
    import locknotice
    monkeypatch.setattr(locknotice, "state_path", lambda: tmp_path / "lock-state.json")
    monkeypatch.setattr(locknotice.os, "replace", lambda *a: (_ for _ in ()).throw(OSError(errno.ENOSPC, "No space left on device")))
    assert locknotice.started_locked()["locked_since"]
    assert os.listdir(tmp_path) == []

