import io
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

class _FakeFile:
    def __init__(self, store, path):
        self.store, self.path, self.buf = store, path, io.BytesIO()

    def set_pipelined(self, on):
        pass

    def write(self, b):
        self.buf.write(b)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.store[self.path] = self.buf.getvalue()

class _FakeSFTP:
    def __init__(self):
        self.files = {}

    def open(self, path, mode):
        return _FakeFile(self.files, path)

    def posix_rename(self, a, b):
        self.files[b] = self.files.pop(a)

    def stat(self, path):
        if path not in self.files:
            raise IOError(2, "no")
        from types import SimpleNamespace
        return SimpleNamespace(st_size=len(self.files[path]))

    def mkdir(self, path):
        pass

    def remove(self, path):
        self.files.pop(path, None)

def _backend(sf):
    from vault import backends as B
    b = B.SFTPBackend("host.example.com", "u", "", "/root")
    b._run = lambda fn: fn(sf)
    b._mkdirs = lambda sf_, d: None
    return b

def test_a_pipe_is_sent_whole():
    sf = _FakeSFTP()
    b = _backend(sf)
    r, w = os.pipe()
    rf, wf = os.fdopen(r, "rb"), os.fdopen(w, "wb")
    data = os.urandom(300_000)
    t = threading.Thread(target=lambda: (wf.write(data), wf.close()))
    t.start()
    n, sha = b.put_stream("db/x.age", rf)
    t.join()
    import hashlib
    assert n == len(data) and sha == hashlib.sha256(data).hexdigest() and sf.files["/root/db/x.age"] == data

def test_a_file_is_still_read_from_where_it_started():
    sf = _FakeSFTP()
    b = _backend(sf)
    f = io.BytesIO(b"skip" + b"payload")
    f.seek(4)
    b.put_stream("db/y.age", f)
    assert sf.files["/root/db/y.age"] == b"payload"

