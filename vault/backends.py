import contextlib
import errno
import hashlib
import base64
import os
import posixpath
import re
import secrets
import shutil
import time
import weakref

CHUNK = 1024 * 1024

PART = re.compile(r"\.[0-9a-f]{12}\.part")
PART_AGE = 24 * 3600
_WRITING = set()

def _part():
    name = f".{secrets.token_hex(6)}.part"
    _WRITING.add(name)
    return name

class NotStored(OSError):
    pass

def _whole(name, want, got):

    if got != want:
        raise NotStored(f"only {got or 0:,} of {want:,} bytes of {name} were kept there. It is probably out of space.")

class _Hashing:

    def __init__(self, reader):
        self.r, self.h, self.n = reader, hashlib.sha256(), 0

    def read(self, n=-1):
        b = self.r.read(CHUNK if n is None or n < 0 else n)
        self.h.update(b); self.n += len(b)
        return b

def _check(name):
    if not name or name.startswith("/") or ".." in name.split("/") or "\\" in name:
        raise ValueError(f"bad object name: {name!r}")
    return name

def contained(root, path):

    base = os.path.realpath(root)
    real = os.path.realpath(path)
    if real != base and not real.startswith(base.rstrip(os.sep) + os.sep):
        raise ValueError(f"path leaves its root: {path!r}")
    return path

class Backend:
    kind = "base"

    def put_stream(self, name, reader, content_type=None, cache_control=None):

        raise NotImplementedError
    def get_stream(self, name, writer): raise NotImplementedError
    def stat(self, name): raise NotImplementedError
    def list(self, prefix=""): raise NotImplementedError
    def delete(self, name): raise NotImplementedError

    def replace(self, src, dst):

        return False

    def remove_dir(self, prefix):
        pass

    def sweep_parts(self, prefix, older=PART_AGE):

        return 0

    @contextlib.contextmanager
    def session(self):

        yield self

    def delete_verified(self, name):
        self.delete(name)
        if self.stat(name) is not None:
            raise IOError(f"{self.kind}: {name} still present after delete")

class LocalBackend(Backend):

    kind = "local"

    MARKER = ".vault-root"

    def __init__(self, root, read_only=False, public=False, marked=True):

        self.root = os.path.abspath(root)
        self.public = public
        if read_only or not marked:
            if not os.path.isdir(self.root):
                raise IOError(f"{self.root} is not a folder")
            return
        if not os.path.isfile(os.path.join(self.root, self.MARKER)):
            raise IOError(f"vault root {self.root} is not initialized (no {self.MARKER}); is the share mounted?")

    @classmethod
    def init_root(cls, root):
        os.makedirs(root, exist_ok=True)
        open(os.path.join(root, cls.MARKER), "a").close()
        return cls(root)

    HOST_ID = re.compile(r"[0-9a-f]{16}(?:[0-9a-f]{16})?")

    @classmethod
    def host_id(cls, root, make=False, new=None):

        mark = os.path.join(os.path.abspath(root), cls.MARKER)
        try:
            with open(mark, "rb") as f:
                got = f.read(200).decode("ascii", "replace").strip()
        except OSError:
            return None
        if cls.HOST_ID.fullmatch(got):
            return got
        if not make or got:
            return None
        new = new if new and cls.HOST_ID.fullmatch(new) else secrets.token_hex(16)
        tmp = os.path.join(os.path.dirname(mark), f".{secrets.token_hex(6)}.part")
        try:
            with open(tmp, "w") as f:
                f.write(new + "\n")
                f.flush(); os.fsync(f.fileno())
            os.replace(tmp, mark)
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
            return None
        return new

    def _p(self, name):
        return contained(self.root, os.path.join(self.root, *_check(name).split("/")))

    def put_stream(self, name, reader, content_type=None, cache_control=None):
        try:
            return self._put_stream(name, reader)
        except OSError as e:
            if e.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
                e.full_folder = self.root
            raise

    @staticmethod
    def _sync(folder):

        try:
            fd = os.open(folder, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            pass

    def _put_stream(self, name, reader):
        dst = self._p(name)
        new, d_ = [], os.path.dirname(dst)
        while not os.path.isdir(d_):
            new.append(d_)
            d_ = os.path.dirname(d_)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        contained(self.root, dst)
        part = _part()
        tmp = os.path.join(os.path.dirname(dst), part)
        hr = _Hashing(reader)
        try:
            with open(tmp, "wb") as f:
                while True:
                    b = hr.read(CHUNK)
                    if not b:
                        break
                    f.write(b)
                f.flush(); os.fsync(f.fileno())
            _whole(name, hr.n, os.path.getsize(tmp))
            if self.public:
                os.chmod(tmp, 0o664)
                d_ = os.path.dirname(dst)
                while d_.startswith(self.root) and d_ != self.root:
                    try:
                        os.chmod(d_, 0o775)
                    except OSError:
                        pass
                    d_ = os.path.dirname(d_)
            os.replace(tmp, dst)
            for d_ in [os.path.dirname(dst)] + [os.path.dirname(n_) for n_ in new]:
                self._sync(d_)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
            _WRITING.discard(part)
        return hr.n, hr.h.hexdigest()

    def get_stream(self, name, writer):
        with open(self._p(name), "rb") as f:
            shutil.copyfileobj(f, writer, CHUNK)

    def stat(self, name):
        try:
            return os.path.getsize(self._p(name))
        except FileNotFoundError:
            return None

    def list(self, prefix=""):

        out = []
        start_rel = prefix.rsplit("/", 1)[0] if "/" in prefix else ""
        start = os.path.join(self.root, *_check(start_rel).split("/")) if start_rel else self.root
        if start_rel and (os.path.islink(start) or os.path.realpath(start) != os.path.join(
                os.path.realpath(self.root), *start_rel.split("/"))):
            return []
        if start_rel and not os.path.isdir(start):
            if os.path.lexists(start) or not os.path.isdir(self.root):
                raise OSError(f"local: {start_rel}/ can't be listed")
            return []

        def failed(e):
            if start_rel or os.path.normpath(getattr(e, "filename", "") or "") == os.path.normpath(start):
                raise e
        for d, _, fs in os.walk(start, onerror=failed):
            for fn in fs:
                if fn.startswith("."):
                    continue
                rel = os.path.relpath(os.path.join(d, fn), self.root).replace(os.sep, "/")
                if rel.startswith(prefix):
                    out.append(rel)
        return sorted(out)

    def delete(self, name):
        try:
            os.remove(self._p(name))
        except FileNotFoundError:
            pass

    def replace(self, src, dst):
        s_, d_ = self._p(src), self._p(dst)
        if os.path.dirname(s_) != os.path.dirname(d_):
            return False
        os.replace(s_, d_)
        self._sync(os.path.dirname(d_))
        return True

    def sweep_parts(self, prefix, older=PART_AGE):
        d, n = self._p(prefix.rstrip("/")), 0
        for fn in (os.listdir(d) if os.path.isdir(d) else []):
            p = os.path.join(d, fn)
            if PART.fullmatch(fn) and fn not in _WRITING and time.time() - os.lstat(p).st_mtime >= older:
                os.remove(p)
                n += 1
        return n

    def remove_dir(self, prefix):
        try:
            os.rmdir(self._p(prefix.rstrip("/")))
        except OSError:
            pass

class SFTPBackend(Backend):

    kind = "sftp"

    def __init__(self, host, user, key_file, root, port=22, known_hosts="~/.ssh/known_hosts", private_key=None, host_key=None,
                 password=None):
        self.host, self.user, self.key_file, self.root, self.port = host, user, os.path.expanduser(key_file or ""), root.rstrip("/"), port
        self.known_hosts = os.path.expanduser(known_hosts)
        self.private_key, self.host_key = private_key, host_key
        self.by_password = password is not None
        self._password = password or ""
        self._held = None
        self._depth = 0
        if self.by_password:
            _LIVE.add(self)

    def __repr__(self):
        return f"<SFTPBackend {self.user}@{self.host}:{self.port}>"

    def forget_password(self):

        self._password = ""
        held, self._held = self._held, None
        if held:
            try:
                held[1].close()
            finally:
                held[0].close()

    @contextlib.contextmanager
    def session(self):

        self._depth += 1
        try:
            yield self
        finally:
            self._depth -= 1
            if not self._depth and self._held:
                cli, sf = self._held
                self._held = None
                try:
                    sf.close()
                finally:
                    cli.close()

    @staticmethod
    def _dropped(e):

        import socket
        try:
            import paramiko
            ssh_err = (paramiko.SSHException,)
        except ImportError:
            ssh_err = ()
        return isinstance(e, (EOFError, ConnectionError, socket.timeout) + ssh_err)

    def _run(self, fn):

        if not self._depth:
            cli, sf = self._open()
            try:
                return fn(sf)
            finally:
                sf.close(); cli.close()
        for attempt in (0, 1):
            if self._held is None or not self._held[0].get_transport() or not self._held[0].get_transport().is_active():
                if self._held:
                    try:
                        self._held[0].close()
                    except Exception:
                        pass
                self._held = self._open()
            try:
                return fn(self._held[1])
            except Exception as e:
                if attempt or not self._dropped(e):
                    raise
                try:
                    self._held[0].close()
                except Exception:
                    pass
                self._held = None

    def _open(self):
        try:
            import paramiko
        except ImportError:
            raise ImportError("SFTP storage needs paramiko: pip install -r requirements-sftp.txt") from None
        cli = paramiko.SSHClient()
        if self.host_key:
            kt, b64 = self.host_key.split()[:2]
            cli.get_host_keys().add(self.host if int(self.port) == 22 else f"[{self.host}]:{self.port}", kt,
                                    paramiko.PKey.from_type_string(kt, base64.b64decode(b64)))
        else:
            cli.load_host_keys(self.known_hosts)
        cli.set_missing_host_key_policy(paramiko.RejectPolicy())
        try:
            if self.by_password:
                if not self._password:
                    raise PasswordMissing("no password for this SFTP server (or the studio locked)")

                cli.connect(self.host, port=self.port, username=self.user, password=self._password, pkey=None,
                            key_filename=None, look_for_keys=False, allow_agent=False, timeout=20)
                return cli, cli.open_sftp()
            pkey = load_private_key(self.private_key) if self.private_key else None
            cli.connect(self.host, port=self.port, username=self.user, pkey=pkey, key_filename=None if pkey else self.key_file,
                        look_for_keys=False, allow_agent=False, timeout=20)
            return cli, cli.open_sftp()
        except BaseException:
            try:
                cli.close()
            except Exception:
                pass
            raise

    def _p(self, name):
        return posixpath.join(self.root, _check(name))

    def _mkdirs(self, sf, d):
        parts, cur = d.split("/"), ""
        for p_ in parts:
            if not p_:
                cur = "/" if not cur else cur
                continue
            cur = posixpath.join(cur, p_) if cur else p_
            try:
                sf.stat(cur)
            except IOError:
                sf.mkdir(cur)

    def _size(self, sf, path):

        try:
            return sf.stat(path).st_size
        except (IOError, OSError) as e:
            if self._dropped(e):
                raise
            return None

    def put_stream(self, name, reader, content_type=None, cache_control=None):
        dst = self._p(name)
        start = None
        try:
            if getattr(reader, "seekable", lambda: hasattr(reader, "seek") and hasattr(reader, "tell"))():
                start = reader.tell()
        except (OSError, ValueError):
            start = None

        def put(sf):
            if start is not None:
                reader.seek(start)
            part = _part()
            tmp = posixpath.join(posixpath.dirname(dst), part)
            hr, writing = _Hashing(reader), True
            try:
                self._mkdirs(sf, posixpath.dirname(dst))
                with sf.open(tmp, "wb") as f:
                    f.set_pipelined(True)
                    while True:
                        b = hr.read(CHUNK)
                        if not b:
                            break
                        f.write(b)

                    sent = getattr(f, "_reqs", ())
                    while sent:
                        sf._read_response(sent.popleft())
                writing = False
                got = self._size(sf, tmp)
                if got is not None:
                    _whole(name, hr.n, got)
                try:
                    sf.posix_rename(tmp, dst)
                except IOError:
                    sf.rename(tmp, dst)
                if got is None:
                    got = self._size(sf, dst)
                    if got is not None and got != hr.n:
                        sf.remove(dst)
                        _whole(name, hr.n, got)
                return hr.n, hr.h.hexdigest()
            except Exception as e:
                if not self._dropped(e):
                    try:
                        sf.remove(tmp)
                    except (IOError, OSError):
                        pass
                if start is None and self._dropped(e):
                    raise IOError(f"sftp: connection dropped while writing {name}") from e
                if writing and isinstance(e, OSError) and not self._dropped(e) and str(e).strip().lower() in ("failure", ""):

                    raise NotStored(f"{name} was refused there. It is probably out of space.") from e
                raise
            finally:
                _WRITING.discard(part)
        return self._run(put)

    def get_stream(self, name, writer):
        def get(sf):
            with sf.open(self._p(name), "rb") as f:
                f.prefetch()
                shutil.copyfileobj(f, writer, CHUNK)
        return self._run(get)

    def stat(self, name):
        def st(sf):
            try:
                return sf.stat(self._p(name)).st_size
            except FileNotFoundError:
                return None
            except IOError as e:
                if getattr(e, "errno", None) == 2:
                    return None
                raise
        return self._run(st)

    def list(self, prefix=""):
        return self._run(lambda sf: self._list(sf, prefix))

    def _list(self, sf, prefix):

        out = []
        import stat as st_
        start_rel = prefix.rsplit("/", 1)[0] if "/" in prefix else ""
        strict = bool(start_rel)

        def walk(d, rel, top):
            try:
                entries = sf.listdir_attr(d)
            except IOError as e:
                if isinstance(e, FileNotFoundError) or getattr(e, "errno", None) == 2:
                    return
                if top or strict:
                    raise
                return
            for e in entries:
                if e.filename.startswith("."):
                    continue
                r = f"{rel}/{e.filename}" if rel else e.filename
                if st_.S_ISDIR(e.st_mode):
                    if r.startswith(prefix) or prefix.startswith(r + "/"):
                        walk(posixpath.join(d, e.filename), r, False)
                elif r.startswith(prefix):
                    out.append(r)
        walk(posixpath.join(self.root, start_rel) if start_rel else self.root, start_rel, True)
        return sorted(out)

    def delete(self, name):
        def rm(sf):
            try:
                sf.remove(self._p(name))
            except FileNotFoundError:
                pass
            except IOError as e:
                if getattr(e, "errno", None) != 2:
                    raise
        return self._run(rm)

    def replace(self, src, dst):

        def mv(sf):
            try:
                sf.posix_rename(self._p(src), self._p(dst))
                return True
            except Exception as e:
                if self._dropped(e):
                    raise
                if self.stat_in(sf, src) is None and self.stat_in(sf, dst) is not None:
                    return True
                return False
        return self._run(mv)

    def stat_in(self, sf, name):
        try:
            return sf.stat(self._p(name)).st_size
        except IOError:
            return None

    def sweep_parts(self, prefix, older=PART_AGE):
        d = self._p(prefix.rstrip("/"))

        def sweep(sf):
            n = 0
            try:
                there = sf.listdir_attr(d)
            except FileNotFoundError:
                return 0
            for e in there:
                if PART.fullmatch(e.filename) and e.filename not in _WRITING and time.time() - (e.st_mtime or 0) >= older:
                    sf.remove(posixpath.join(d, e.filename))
                    n += 1
            return n
        return self._run(sweep)

    def remove_dir(self, prefix):
        def rmd(sf):
            try:
                sf.rmdir(self._p(prefix.rstrip("/")))
            except IOError:
                pass
        return self._run(rmd)

class PasswordMissing(PermissionError):
    pass

_LIVE = weakref.WeakSet()

def forget_passwords():

    for b in list(_LIVE):
        try:
            b.forget_password()
        except Exception:
            pass

def same_account(old, new):

    old, new = old or {}, new or {}
    def port(c):
        try:
            return int(c.get("port") or 22)
        except (TypeError, ValueError):
            return 22
    return (old.get("type") == new.get("type") == "sftp"
            and str(old.get("host") or "").strip().lower() == str(new.get("host") or "").strip().lower() != ""
            and port(old) == port(new) and str(old.get("user") or "") == str(new.get("user") or ""))

def same_pin(old, new):

    old, new = old or {}, new or {}
    return all(str(old.get(k) or "").strip() == str(new.get(k) or "").strip() for k in ("host_key", "known_hosts"))

def carry_secrets(old, new, fields=("secret_key", "password", "private_key")):

    old, out = old or {}, dict(new)
    if old.get("type") != out.get("type"):
        return out
    for k in fields:
        if k in old and (k != "password" or (same_account(old, out) and same_pin(old, out))):
            out[k] = old[k]
    return out

class S3Backend(Backend):

    kind = "s3"

    def __init__(self, bucket, access_key, secret_key, endpoint=None, region=None, prefix="", addressing="auto",
                 pins=None):
        from vault import s3
        self.bucket, self.prefix = bucket, prefix.strip("/")
        self.endpoint = endpoint or ""
        self.s3 = s3.Client(bucket, access_key, secret_key, endpoint=endpoint or None, region=region or None,
                            addressing=addressing or "auto", pins_table=pins)

    def _k(self, name):
        _check(name)
        return f"{self.prefix}/{name}" if self.prefix else name

    def put_stream(self, name, reader, content_type=None, cache_control=None):
        hr = _Hashing(reader)
        self.s3.upload(self._k(name), hr, content_type=content_type, cache_control=cache_control)
        _whole(name, hr.n, self.stat(name))
        return hr.n, hr.h.hexdigest()

    def get_stream(self, name, writer):
        self.s3.download(self._k(name), writer)

    def versioning(self):

        return self.s3.versioning()

    def stat(self, name):
        return self.s3.head(self._k(name))

    def list(self, prefix=""):
        pre = self._k(prefix) if prefix else (self.prefix + "/" if self.prefix else "")
        return sorted(k[len(self.prefix) + 1:] if self.prefix else k for k in self.s3.list(pre))

    def delete(self, name):
        self.s3.delete(self._k(name))

def new_ssh_key():

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    k = ed25519.Ed25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()).decode()
    return priv, public_line(priv)

def public_line(private_text):
    from cryptography.hazmat.primitives import serialization
    k = serialization.load_ssh_private_key(private_text.encode(), password=None)
    return k.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode() + " lumen-aureum"

def load_private_key(private_text):
    import io as _io
    import paramiko
    return paramiko.Ed25519Key(file_obj=_io.StringIO(private_text))

def fetch_host_key(host, port=22, timeout=15):

    import paramiko
    t = paramiko.Transport((host, int(port)))
    try:
        t.start_client(timeout=timeout)
        k = t.get_remote_server_key()
        return f"{k.get_name()} {k.get_base64()}", host_key_fingerprint(f"{k.get_name()} {k.get_base64()}")
    finally:
        t.close()

def host_key_fingerprint(line):
    import hashlib
    raw = base64.b64decode(line.split()[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")

def _no_demo(what):
    import sys
    d_ = sys.modules.get("demo")
    if d_ is not None:
        d_.refuse(what)

def from_config(cfg):

    t = cfg.get("type")
    if t != "local" or cfg.get("public"):
        _no_demo("a backup or web host connection")
    if t == "local":
        return LocalBackend(cfg["path"], public=bool(cfg.get("public")))
    if t == "sftp":
        by_pw = cfg.get("auth") == "password"
        return SFTPBackend(cfg["host"], cfg["user"], "" if by_pw else cfg.get("key_file", ""), cfg["root"], cfg.get("port", 22),
                           cfg.get("known_hosts", "~/.ssh/known_hosts"), None if by_pw else cfg.get("private_key"),
                           cfg.get("host_key"), password=(cfg.get("password") or "") if by_pw else None)
    if t == "s3":
        return S3Backend(cfg["bucket"], cfg["access_key"], cfg["secret_key"], cfg.get("endpoint"), cfg.get("region"),
                         cfg.get("prefix", ""), cfg.get("addressing") or "auto")
    raise ValueError(f"unknown backend type {t!r}")

