import contextlib
import os
import re
import secrets
import shutil
import stat
import tarfile
import threading

import agecrypt as AC

FACE = re.compile(r"faces/[1-9][0-9]{0,18}\.jpg")

class NotOurs(ValueError):

    def __init__(self, what="file"):
        super().__init__(f"This {what} holds something that doesn't belong in it, so it is not one Lumen Aureum made. "
                         "Nothing in it was used.")

def clean(name):

    return bool(name) and len(name) < 4096 and "\0" not in name and all(
        p not in ("", ".", "..") for p in name.split("/"))

@contextlib.contextmanager
def opened(sealed_path, idents):

    r, w = os.pipe()
    rf, wf = os.fdopen(r, "rb", buffering=1 << 20), os.fdopen(w, "wb", buffering=1 << 20)
    box = {}

    def run():
        try:
            with open(sealed_path, "rb") as src:
                AC.decrypt_io(src, wf, idents)
        except BaseException as e:
            box["err"] = e
        finally:
            with contextlib.suppress(OSError):
                wf.close()
    t = threading.Thread(target=run, daemon=True)
    t.start()
    try:
        try:
            with tarfile.open(fileobj=rf, mode="r|") as tf:
                yield tf
            while rf.read(1 << 20):
                pass
        except tarfile.TarError:
            while rf.read(1 << 20):
                pass
            t.join(timeout=60)
            if "err" in box:
                raise box["err"] from None
            raise ValueError("this is not a Lumen Aureum backup") from None
    finally:
        rf.close()
        t.join(timeout=60)
    if "err" in box:
        raise box["err"]

def write_new(path, src, size):

    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        shutil.copyfileobj(src, f, 1 << 20)
        if f.tell() != size:
            raise ValueError("this is not a Lumen Aureum backup")

def bundle(sealed_path, idents, dest, names, leave=()):

    seen = set()
    with opened(sealed_path, idents) as tf:
        for m in tf:
            if m.name not in names or not m.isfile() or m.name in seen:
                raise ValueError(f"unexpected entry in backup: {m.name}")
            seen.add(m.name)
    if not seen:
        raise ValueError("this is not a Lumen Aureum backup")
    with opened(sealed_path, idents) as tf:
        for m in tf:
            if m.name in names and m.name not in leave:
                write_new(os.path.join(dest, m.name), tf.extractfile(m), m.size)

def faces(sealed_path, idents, dest):

    seen = set()
    with opened(sealed_path, idents) as tf:
        for m in tf:
            if m.name == "crm.db":
                return None
            if not clean(m.name) or m.name.split("/")[0] != "faces" or not (m.isfile() or m.isdir()) or m.name in seen \
                    or m.name == "faces" and not m.isdir():
                raise NotOurs("face photos file")
            seen.add(m.name)
    if not seen:
        return False
    os.mkdir(os.path.join(dest, "faces"), 0o700)
    with opened(sealed_path, idents) as tf:
        for m in tf:
            if m.isfile() and FACE.fullmatch(m.name):
                write_new(os.path.join(dest, *m.name.split("/")), tf.extractfile(m), m.size)
    return True

def _checked(tf, what):

    links = set()
    for m in tf:
        parts = m.name.split("/")
        if not clean(m.name) or not (m.isfile() or m.isdir() or m.issym() or m.islnk()) \
                or any("/".join(parts[:i]) in links for i in range(1, len(parts) + 1)):
            raise NotOurs(what)
        if m.islnk() and (not clean(m.linkname) or any("/".join(m.linkname.split("/")[:i]) in links
                                                       for i in range(1, m.linkname.count("/") + 2))):
            raise NotOurs(what)
        if m.issym():
            links.add(m.name)
        yield m

def _merge(src, dest):

    for e in list(os.scandir(src)):
        to = os.path.join(dest, e.name)
        try:
            there = os.lstat(to)
        except FileNotFoundError:
            os.rename(e.path, to)
            continue
        if e.is_dir(follow_symlinks=False) and stat.S_ISDIR(there.st_mode):
            _merge(e.path, to)
        elif e.is_dir(follow_symlinks=False) or stat.S_ISDIR(there.st_mode):
            raise NotOurs("archive")
        else:
            os.replace(e.path, to)

@contextlib.contextmanager
def tree(stream, dest, what="archive"):

    own = os.path.join(dest, ".opening-" + secrets.token_hex(6))
    os.mkdir(own, 0o700)
    try:
        try:
            with tarfile.open(fileobj=stream, mode="r|") as tf:
                tf.extractall(own, members=_checked(tf, what), filter="data")
        except tarfile.FilterError:
            raise NotOurs(what) from None
        yield own
        _merge(own, dest)
    finally:
        shutil.rmtree(own, ignore_errors=True)

