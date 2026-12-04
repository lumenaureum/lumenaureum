import hashlib
import io
import json
import os
import secrets
import time

import agecrypt as AC
import datakey

BACKUP_KINDS = ("db", "faces", "manual", "manual-faces", "upgrade", "upgrade-faces", "reset", "reset-faces", "found")
PENDING, CURSOR, COUNT = "pq_rekey_pending", "pq_rekey_cursor", "pq_rekey_count"
NEW_SUFFIX = ".pq-new"

class Stopped(RuntimeError):
    pass

class PhotoProblem(Stopped):

    def __init__(self, msg, photos, stage):
        super().__init__(msg)
        self.photos, self.stage = list(photos), stage

def _at(point):
    import pqupgrade
    pqupgrade._at(point)

def fp(key):

    return hashlib.sha256(b"lumen-aureum data key fingerprint|" + key).hexdigest()

class _Sha:
    def __init__(self, inner=None):
        self.h, self.n, self.inner = hashlib.sha256(), 0, inner

    def write(self, b):
        self.h.update(b)
        self.n += len(b)
        if self.inner is not None:
            self.inner.write(b)
        return len(b)

    def close(self):
        if self.inner is not None:
            self.inner.close()

    def hexdigest(self):
        return self.h.hexdigest()

def _setting(con, k, default=""):
    r = con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
    return r[0] if r and r[0] is not None else default

def _put(con, k, v):
    con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (k, v))

def _eta(progress, started, done, total, what):

    progress["done"], progress["total"] = done, total
    left = ""
    if done and total > done:
        secs = (time.time() - started) / done * (total - done)
        left = (f", about {max(1, round(secs / 60))} minute{'s' if round(secs / 60) > 1 else ''} left" if secs < 5400
                else f", about {secs / 3600:.1f} hours left")
    progress["message"] = f"{what}: {done} of {total}{left}"

def _fsync_dir(d):
    datakey._fsync_dir(d)

def _opens(path, fid, fkey, size):
    import photostore
    try:
        photostore.read_file_plain(path, fid, fkey, _Sha(), size=size)
        return True
    except Exception:
        return False

def settle_pending(con, master_pub=None):

    import photostore
    raw = _setting(con, PENDING)
    if not raw:
        return None
    p = json.loads(raw)
    r = con.execute("SELECT rowid, * FROM photo_files WHERE id=?", (p["id"],)).fetchone()
    out = "none"
    if r is not None and p.get("reset"):
        if r["fkey"] != p["fkey"]:
            _reset_partial(con, r, p["fkey"], cursor=p.get("rowid"))
        out = "reset"
    elif r is not None:
        src = photostore.path_of(r["id"])
        if r["fkey"] != p["fkey"] and src.exists() and _opens(src, r["id"], p["fkey"], r["size"]):
            _record(con, r, p["fkey"], p["ct_len"], p.get("rowid"))
            out = "recorded"
        elif r["fkey"] == p["fkey"]:
            out = "already"
        else:
            out = "old"
        tmp = src.with_name(src.name + ".rekey")
        tmp.unlink(missing_ok=True)
    con.execute("DELETE FROM settings WHERE key=?", (PENDING,))
    con.commit()
    if r is not None and master_pub:
        r2 = con.execute("SELECT * FROM photo_files WHERE id=?", (r["id"],)).fetchone()
        if r2 is not None and r2["fkey"]:
            photostore.write_key(r2, master_pub, photostore.label_of(con, r2))
    return out

def _record(con, r, new_hex, ct_len, rowid):
    import photostore
    trail = json.dumps(photostore.key_trail(r) + [photostore.trail_tag(r["fkey"], r["id"])])
    con.execute("UPDATE photo_files SET fkey=?, ct_len=?, mirrored=NULL, key_trail=? WHERE id=?",
                (new_hex, ct_len, trail, r["id"]))
    con.execute("DELETE FROM settings WHERE key=?", (PENDING,))
    if rowid is not None:
        _put(con, CURSOR, str(rowid))
    _put(con, COUNT, str(int(_setting(con, COUNT, "0") or 0) + 1))
    con.commit()

def _reset_partial(con, r, new_hex, cursor=None):

    import fcntl
    import locks
    import photostore
    lk = locks.photo(r["id"])
    if not lk.acquire(timeout=600):
        raise Stopped(f"{r['name']} kept being uploaded for ten minutes. Nothing is lost; try again.")
    try:
        now = con.execute("SELECT * FROM photo_files WHERE id=?", (r["id"],)).fetchone()
        if now is None or now["state"] != "partial":
            con.execute("DELETE FROM settings WHERE key=?", (PENDING,))
            con.commit()
            return False
        p = photostore.path_of(r["id"])
        fd = os.open(p, os.O_RDWR) if p.exists() else None
        try:
            if fd is not None:
                deadline = time.time() + 600
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.time() > deadline:
                            raise Stopped(f"{r['name']} kept being uploaded for ten minutes. Nothing is lost; try "
                                          "again.") from None
                        time.sleep(0.2)
                os.ftruncate(fd, 0)
                os.fsync(fd)
            con.execute("UPDATE photo_files SET fkey=?, received=0, ct_len=0, records=0 WHERE id=?", (new_hex, r["id"]))
            con.execute("DELETE FROM settings WHERE key=?", (PENDING,))
            if cursor is not None:
                _put(con, CURSOR, str(cursor))
            con.commit()
        finally:
            if fd is not None:
                os.close(fd)
        return True
    finally:
        lk.release()

def rekey_photos(connect, j, master_pub, progress, mirror=None, ack=False):

    import locks
    import photostore
    con = connect()
    try:
        settle_pending(con, master_pub)
        if "rekey_upto" not in j:
            j["rekey_upto"] = con.execute("SELECT COALESCE(MAX(rowid), 0) FROM photo_files").fetchone()[0]
            _put(con, CURSOR, "0")
            _put(con, COUNT, "0")
            con.commit()
            import pqupgrade
            pqupgrade._write_journal(j)
        upto = j["rekey_upto"]
        cursor = int(_setting(con, CURSOR, "0") or 0)
        for p in photostore.ROOT.glob("*/*.rekey") if photostore.ROOT.is_dir() else []:
            p.unlink(missing_ok=True)
        todo = [r[0] for r in con.execute("""SELECT rowid FROM photo_files WHERE rowid > ? AND rowid <= ?
                                             AND state IN ('done', 'partial') AND fkey != '' ORDER BY rowid""",
                                          (cursor, upto))]
    finally:
        con.close()
    out = dict(rekeyed=0, reset=0, missing=[], unopened=[], unopened_ids=[], bytes=0, skipped=[])
    started, total = time.time(), len(todo)
    if not locks.MIRROR.acquire(timeout=1800):
        raise Stopped("The nightly photo copy kept running for half an hour. Nothing is lost; try again.")
    try:
        _rekey_all(connect, todo, master_pub, out, mirror, progress, started, total, ack)
    finally:
        locks.MIRROR.release()
    con = connect()
    try:
        out["rekeyed"] = int(_setting(con, COUNT, "0") or 0)
    finally:
        con.close()
    return out

def _rekey_all(connect, todo, master_pub, out, mirror, progress, started, total, ack):
    import locks
    for i, rowid in enumerate(todo):
        con = connect()
        try:
            r = con.execute("SELECT rowid, * FROM photo_files WHERE rowid=?", (rowid,)).fetchone()
            sid = r["session_id"] if r is not None else None
        finally:
            con.close()
        lk = locks.session(sid) if sid is not None else None
        if lk is not None and not lk.acquire(timeout=1800):
            raise Stopped("A photo's session was busy for half an hour (a seal or a gallery being made). Nothing is "
                          "lost; try again.")
        try:
            con = connect()
            try:
                _rekey_one(con, rowid, master_pub, out, mirror, ack=ack)
            finally:
                con.close()
        finally:
            if lk is not None:
                lk.release()
        _eta(progress, started, i + 1, total, "Giving every photo a new key")

def _rekey_one(con, rowid, master_pub, out, mirror, ack=False):
    import photostore
    r = con.execute("SELECT rowid, * FROM photo_files WHERE rowid=?", (rowid,)).fetchone()
    if r is None or r["state"] not in ("done", "partial") or not r["fkey"]:
        _put(con, CURSOR, str(rowid))
        con.commit()
        return
    new_hex = secrets.token_bytes(32).hex()
    label = photostore.label_of(con, r)
    if r["state"] == "partial":
        _put(con, PENDING, json.dumps(dict(id=r["id"], fkey=new_hex, reset=1, rowid=rowid)))
        con.commit()
        if _reset_partial(con, r, new_hex, cursor=rowid):
            r2 = con.execute("SELECT * FROM photo_files WHERE id=?", (r["id"],)).fetchone()
            photostore.write_key(dict(dict(r2), fkey=new_hex), master_pub, label)
            out["reset"] += 1
            return
        r = con.execute("SELECT rowid, * FROM photo_files WHERE rowid=?", (rowid,)).fetchone()
        if r is None or r["state"] != "done" or not r["fkey"]:
            _put(con, CURSOR, str(rowid))
            con.commit()
            return
    src = photostore.path_of(r["id"])
    if not src.exists() and r["mirrored"] and mirror is not None:
        photostore.fetch_back(r, mirror)
    if not src.exists():
        out["missing"].append(r["name"])
        _put(con, CURSOR, str(rowid))
        con.commit()
        return
    before = _Sha()
    try:
        photostore.read_plain(r, before)
    except Exception:
        out["unopened"].append(r["name"])
        out["unopened_ids"].append(r["id"])
        _put(con, CURSOR, str(rowid))
        con.commit()
        return
    tmp = src.with_name(src.name + ".rekey")
    fresh = dict(dict(r), fkey=new_hex)
    got_hex, ct_len = _rekey_to(r, tmp, new_hex)
    after = _Sha()
    try:
        photostore.read_file_plain(tmp, r["id"], got_hex, after, size=r["size"])
    except Exception as e:
        tmp.unlink(missing_ok=True)
        if _skip(con, r, rowid, out, ack):
            return
        raise PhotoProblem(f"{r['name']} didn't open with its new key, so it was left as it was (it still opens with its "
                           "key now) and nothing more was changed. Try again.", [(r["id"], r["name"])], "rekey") from e
    if after.hexdigest() != before.hexdigest() or after.n != r["size"]:
        tmp.unlink(missing_ok=True)
        if _skip(con, r, rowid, out, ack):
            return
        raise PhotoProblem(f"{r['name']} came out different under its new key, so it was left as it was and nothing "
                           "more was changed. Try again.", [(r["id"], r["name"])], "rekey")
    _put(con, PENDING, json.dumps(dict(id=r["id"], fkey=new_hex, ct_len=ct_len, rowid=rowid)))
    con.commit()
    _at("rekey:pending")

    photostore.write_key(dict(fresh, ct_len=ct_len,
                              key_trail=json.dumps(photostore.key_trail(r) + [photostore.trail_tag(r["fkey"], r["id"])])),
                         master_pub, label)
    _at("rekey:keyed")
    os.replace(tmp, src)
    _fsync_dir(src.parent)
    _at("rekey:swapped")
    _record(con, r, new_hex, ct_len, rowid)
    _at("rekey:recorded")
    out["rekeyed"] += 1
    out["bytes"] += r["size"]

def _skip(con, r, rowid, out, ack):

    if not ack:
        return False
    out["skipped"].append(r["name"])
    _put(con, CURSOR, str(rowid))
    con.commit()
    return True

def _rekey_to(r, tmp, new_hex):

    import photostore
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    old, new = AESGCM(bytes.fromhex(r["fkey"])), AESGCM(bytes.fromhex(new_hex))
    n = 0
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with open(photostore.path_of(r["id"]), "rb") as f:
            if f.read(4) != photostore.MAGIC:
                raise Stopped(f"{r['name']} is not a sealed photo file")
            photostore._write_all(fd, photostore.MAGIC)
            n = 4
            for index in range(r["records"]):
                size = photostore._rec_len(f.read(4))
                last = index == r["records"] - 1
                pt = old.decrypt(photostore._nonce(index), f.read(size), photostore._aad(r["id"], index, last))
                ct = new.encrypt(photostore._nonce(index), pt, photostore._aad(r["id"], index, last))
                del pt
                photostore._write_all(fd, len(ct).to_bytes(4, "big") + ct)
                n += 4 + len(ct)
        os.fsync(fd)
    finally:
        os.close(fd)
    return new_hex, n

def open_every_photo(connect, progress, skip=()):

    import photostore
    con = connect()
    try:
        rows = con.execute("SELECT * FROM photo_files WHERE state='done' AND fkey != ''").fetchall()
    finally:
        con.close()
    bad, started = [], time.time()
    for i, r in enumerate(rows):
        if photostore.path_of(r["id"]).exists() and r["name"] not in skip:
            s = _Sha()
            try:
                photostore.read_plain(r, s)
                if s.n != r["size"]:
                    bad.append((r["id"], r["name"]))
            except Exception:
                bad.append((r["id"], r["name"]))
        _eta(progress, started, i + 1, len(rows), "Opening every photo with its key")
    return len(rows), bad

def unreadable_words(names):
    n = len(names)
    return (f"{n} photo{'s' if n != 1 else ''} didn't open with {'its' if n == 1 else 'their'} key: "
            f"{', '.join(names[:5])}{' and more' if n > 5 else ''}")

def swap_data_key(connect, j, password):

    import jobs
    import locks
    import rotate
    from vault import backup as BK
    if rotate.pending():
        rotate.finish()
    if not password:
        raise ValueError("Your password is needed to finish (the new data key is locked with it).")
    try:
        ring_key = datakey.unwrap_password(password)
    except datakey.TooSlow as e:
        raise ValueError(str(e)) from e
    if not ring_key:
        raise ValueError("That password doesn't open this studio.")
    if ring_key != datakey.dk():
        datakey.set_unlocked(ring_key, ready=True)
    if j.get("dk_new_fp") and fp(ring_key) == j["dk_new_fp"]:
        return "already"
    import pqupgrade
    deadline = time.time() + 600
    while any(k != pqupgrade.JOB and jobs.running(k) for k in list(jobs.JOBS)):
        if time.time() > deadline:
            raise Stopped("Another job kept running for ten minutes; the data key wasn't changed yet. Try again.")
        time.sleep(2)
    if not BK._ONE_AT_A_TIME.acquire(timeout=1800):
        raise Stopped("A backup kept running for half an hour; the data key wasn't changed yet. Try again.")
    try:
        if not locks.WRITES.acquire(timeout=300):
            raise Stopped("The studio kept saving for five minutes; the data key wasn't changed yet. Try again.")
        try:
            old, new = datakey.dk(), secrets.token_bytes(32)
            j["dk_new_fp"] = fp(new)
            pqupgrade._write_journal(j)
            rotate.stage(old, new, password, photos=False)
            _at("datakey:staged")
            rotate.finish()
            _at("datakey:swapped")
            datakey.set_unlocked(new, ready=True)
        finally:
            locks.WRITES.release()
    finally:
        BK._ONE_AT_A_TIME.release()
    check = datakey.unwrap_password(password)
    if check != new:
        raise Stopped("The new keyring didn't open with your password. Nothing is lost: sign in again.")
    con = connect()
    try:
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise Stopped("The database under its new key didn't check out.")
    finally:
        con.close()
    return "done"

class _Enough(Exception):
    pass

def _head(bk, name, n=1 << 16):
    buf = io.BytesIO()

    class _W:
        def write(self, b):
            buf.write(b)
            if buf.tell() >= n:
                raise _Enough()
            return len(b)
    try:
        bk.get_stream(name, _W())
    except _Enough:
        pass
    return buf.getvalue()

def _sha_of(bk, name):
    s = _Sha()
    bk.get_stream(name, s)
    return s.hexdigest(), s.n

def solo(bk):

    if getattr(bk, "kind", "") != "sftp":
        return bk
    import copy
    c = copy.copy(bk)
    c._held, c._depth = None, 0
    return c

def _pipe(fn):
    from vault import seal as S
    return S._pipe_thread(fn)

def _content_sha(bk, name, idents):

    rbk = solo(bk)
    enc, t1, b1 = _pipe(lambda wf: rbk.get_stream(name, wf))
    s = _Sha()
    try:
        AC.decrypt_io(enc, s, idents)
    finally:
        enc.close()
    t1.join(timeout=60)
    if "err" in b1:
        raise b1["err"]
    return s.hexdigest(), s.n

SWAPS = "pq_swaps"

def _swap_entries(connect):
    con = connect()
    try:
        raw = _setting(con, SWAPS)
    finally:
        con.close()
    try:
        d = json.loads(raw) if raw else {}
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}

def _swap_mark(connect, kind, name, val):
    con = connect()
    try:
        raw = _setting(con, SWAPS)
        try:
            d = json.loads(raw) if raw else {}
        except ValueError:
            d = {}
        k = f"{kind}\t{name}"
        if val is None:
            d.pop(k, None)
        else:
            d[k] = list(val)
        if d:
            _put(con, SWAPS, json.dumps(d))
        else:
            con.execute("DELETE FROM settings WHERE key=?", (SWAPS,))
        con.commit()
    finally:
        con.close()

def whole(bk, name, size, sha):

    try:
        if bk.stat(name) != size:
            return False
        return _sha_of(bk, name) == (sha, size)
    except Exception:
        return False

def _copy_over(bk, src, dst):
    rbk = solo(bk)
    rd, t, b = _pipe(lambda wf: rbk.get_stream(src, wf))
    try:
        bk.put_stream(dst, rd)
    finally:
        rd.close()
    t.join(timeout=120)
    if "err" in b:
        raise b["err"]

def _replace(bk, src, dst):

    fn = getattr(bk, "replace", None)
    if fn is not None and fn(src, dst):
        return
    _copy_over(bk, src, dst)

def swap_in(connect, bk, name, size, sha, point="swap", keep=False):

    tmp = name + NEW_SUFFIX
    _swap_mark(connect, bk.kind, name, (size, sha, bool(keep)))
    _at(point + ":replacing")
    try:
        _replace(bk, tmp, name)
    except Exception:
        pass
    if not whole(bk, name, size, sha):
        if not (whole(bk, tmp, size, sha) and _retry(bk, tmp, name, size, sha)):
            raise Stopped(f"{name}: the new copy didn't land whole; its checked copy is kept beside it ({tmp}). Try "
                          "again.")
    _at(point + ":replaced")
    if not keep:
        bk.delete(tmp)
    _swap_mark(connect, bk.kind, name, None)

def _retry(bk, tmp, name, size, sha):
    try:
        _copy_over(bk, tmp, name)
    except Exception:
        return False
    return whole(bk, name, size, sha)

def settle_swap(connect, bk, name):

    ent = _swap_entries(connect).get(f"{bk.kind}\t{name}")
    if ent is None:
        return None
    size, sha = int(ent[0]), ent[1]
    keep = bool(ent[2]) if len(ent) > 2 else False
    tmp = name + NEW_SUFFIX
    got = "done"
    if not whole(bk, name, size, sha):
        if bk.stat(tmp) is None or not whole(bk, tmp, size, sha):
            raise Stopped(f"{name} was being replaced by its checked copy when the upgrade stopped, and neither it nor "
                          f"the copy beside it ({tmp}) reads back whole now. Nothing more was changed. Check the "
                          "storage location, then try again.")
        try:
            _replace(bk, tmp, name)
        except Exception:
            pass
        if not whole(bk, name, size, sha) and not _retry(bk, tmp, name, size, sha):
            raise Stopped(f"{name} couldn't be put back from its checked copy beside it ({tmp}); both are kept. Try "
                          "again.")
        got = "restored"
    if not keep:
        try:
            bk.delete(tmp)
        except Exception:
            pass
    _swap_mark(connect, bk.kind, name, None)
    return got

def settle_swaps(connect, by):

    out = {}
    for k in list(_swap_entries(connect)):
        kind, _, name = k.partition("\t")
        if kind in by:
            out[name] = settle_swap(connect, by[kind], name)
    return out

def spare_over(connect, bk, name, idents):

    tmp = name + NEW_SUFFIX
    try:
        _content_sha(bk, name, idents)
        ok = True
    except Exception:
        ok = False
    if ok:
        bk.delete(tmp)
        return True
    try:
        _content_sha(bk, tmp, idents)
    except Exception:
        return False
    sha, n = _sha_of(bk, tmp)
    swap_in(connect, bk, name, n, sha, point="spare")
    return True

def _rewrap_ring(raw, old_id, new_pub):

    import base64
    ring = json.loads(raw)
    key = AC.decrypt(base64.b64decode(ring["master"]), [old_id])
    datakey._check(ring, key)
    out = dict(ring)
    out.update(datakey._master_fields(key, new_pub))
    out["mac"] = datakey._mac(out, key)
    return json.dumps(out, indent=1).encode(), key

def _transform(src, dst, old_id, new_pub, seen):

    import tarfile
    with tarfile.open(fileobj=src, mode="r|") as tin, tarfile.open(fileobj=dst, mode="w|") as tout:
        for m in tin:
            if not m.isfile():
                tout.addfile(m)
                continue
            f = tin.extractfile(m)
            if m.name == "keyring.json":
                raw = f.read()
                new_raw, key = _rewrap_ring(raw, old_id, new_pub)
                seen["keyring.json"] = dict(password=json.loads(raw)["password"], key=fp(key))
                ti = tarfile.TarInfo(m.name)
                ti.size, ti.mode, ti.mtime = len(new_raw), m.mode, m.mtime
                tout.addfile(ti, io.BytesIO(new_raw))
                continue
            h = hashlib.sha256()

            class _R:
                def read(self, n=-1):
                    b = f.read(n)
                    h.update(b)
                    return b
            tout.addfile(m, _R())
            seen[m.name] = h.hexdigest()

def _members(src, new_id):

    import base64
    import tarfile
    out = {}
    with tarfile.open(fileobj=src, mode="r|") as tin:
        for m in tin:
            if not m.isfile():
                continue
            data_h = hashlib.sha256()
            f = tin.extractfile(m)
            if m.name == "keyring.json":
                ring = json.loads(f.read())
                key = AC.decrypt(base64.b64decode(ring["master"]), [new_id])
                datakey._check(ring, key)
                out["keyring.json"] = dict(password=ring["password"], key=fp(key), kind=ring.get("master_kind"))
                continue
            for piece in iter(lambda: f.read(1 << 20), b""):
                data_h.update(piece)
            out[m.name] = data_h.hexdigest()
    return out

def reseal_one(bk, name, old_id, new_id, new_pub, connect):

    tmp = name + NEW_SUFFIX
    if bk.stat(tmp) is not None:
        bk.delete(tmp)
    seen = {}
    rbk = solo(bk)
    enc, t1, b1 = _pipe(lambda wf: rbk.get_stream(name, wf))
    dec, t2, b2 = _pipe(lambda wf: AC.decrypt_io(enc, wf, [old_id]))
    tar, t3, b3 = _pipe(lambda wf: _transform(dec, wf, old_id, new_pub, seen))
    new, t4, b4 = _pipe(lambda wf: AC.encrypt_io(tar, wf, [new_pub]))
    try:
        size, sha = bk.put_stream(tmp, new)
    except BaseException:
        size = sha = None
    finally:
        for f in (new, tar, dec, enc):
            try:
                f.close()
            except Exception:
                pass
    for t in (t1, t2, t3, t4):
        t.join(timeout=120)
    errs = [b["err"] for b in (b1, b2, b3, b4) if "err" in b]
    if errs or sha is None:
        try:
            bk.delete(tmp)
        except Exception:
            pass
        why = errs[0].__class__.__name__ if errs else "it couldn't be written"
        raise Stopped(f"{name} couldn't be sealed again ({why}); it was kept as it was")
    _at("reseal:uploaded")
    try:
        enc2, t5, b5 = _pipe(lambda wf: rbk.get_stream(tmp, wf))
        dec2, t6, b6 = _pipe(lambda wf: AC.decrypt_io(enc2, wf, [new_id]))
        try:
            got = _members(dec2, new_id)
        finally:
            dec2.close()
            enc2.close()
        t5.join(timeout=120)
        t6.join(timeout=120)
        ok = not any("err" in b for b in (b5, b6))
    except Exception:
        ok, got = False, {}
    ring_was, ring_now = seen.get("keyring.json"), got.get("keyring.json")
    same = {k: v for k, v in seen.items() if k != "keyring.json"} == {k: v for k, v in got.items() if k != "keyring.json"}
    if not ok or not same or (ring_was and (not ring_now or ring_now["password"] != ring_was["password"]
                                            or ring_now["key"] != ring_was["key"] or ring_now["kind"] != "pq")):
        bk.delete(tmp)
        raise Stopped(f"{name}: the new copy didn't match the original, so the original was kept as it was")
    _at("reseal:verified")
    if not whole(bk, tmp, size, sha):
        bk.delete(tmp)
        raise Stopped(f"{name}: the new copy didn't read back whole, so the original was kept as it was")
    swap_in(connect, bk, name, size, sha, point="reseal")
    return size, sha

class _Tee:
    def __init__(self, inner, sha):
        self.inner, self.sha = inner, sha

    def write(self, b):
        self.sha.write(b)
        return self.inner.write(b)

    def close(self):
        self.inner.close()

def reseal_backups(connect, j, old_id, new_id, backends, progress, second=None):

    new_pub = new_id.public()
    by = {b.kind: b for b in backends}
    import contextlib
    held = contextlib.ExitStack()
    for b_ in list(backends) + ([second] if second is not None else []):
        held.enter_context(b_.session())
    with held:
        return _reseal_all(connect, j, old_id, new_id, backends, progress, second, new_pub, by)

def _reseal_all(connect, j, old_id, new_id, backends, progress, second, new_pub, by):
    con = connect()
    try:
        rows = con.execute(f"""SELECT name, backend, MIN(id) FROM vault_objects WHERE deleted IS NULL
                               AND kind IN ({','.join('?' * len(BACKUP_KINDS))}) GROUP BY name, backend
                               ORDER BY MIN(id)""", BACKUP_KINDS).fetchall()
    finally:
        con.close()
    stood_on = j.get("backup") or ""
    rows = [r for r in rows if r[0] != stood_on] + [r for r in rows if r[0] == stood_on]
    out = dict(resealed=0, already=0, left=0, failed=[], second="", versioning="")
    started = time.time()
    for i, (name, where, _) in enumerate(rows):
        _eta(progress, started, i, len(rows), "Sealing your earlier backups to the new master key")
        bk = by.get(where)
        if bk is None:
            out["left"] += 1
            continue
        try:
            settle_swap(connect, bk, name)
            kind = AC.kind_of(_head(bk, name))
            if kind != "x25519" and bk.stat(name + NEW_SUFFIX) is not None:

                if spare_over(connect, bk, name, [new_id]):
                    kind = "pq"
                else:
                    kind = None
            if kind is None:
                out["failed"].append(f"{name} (it doesn't open whole with the new master key, and neither does the "
                                     f"copy beside it, {name + NEW_SUFFIX}; both were kept as they are)")
                continue
        except Stopped as e:
            out["failed"].append(str(e))
            continue
        except Exception as e:
            out["failed"].append(f"{name} (couldn't be read: {e.__class__.__name__})")
            continue
        if kind == "pq":
            sha, n = _sha_of(bk, name)
            _note(connect, name, where, n, sha)
            out["already"] += 1
            continue
        if kind != "x25519" or old_id is None:
            out["left"] += 1
            continue
        try:
            size, sha = reseal_one(bk, name, old_id, new_id, new_pub, connect)
        except Stopped as e:
            out["failed"].append(str(e))
            continue
        _note(connect, name, where, size, sha)
        out["resealed"] += 1
        _at(f"reseal:{i}")
    _eta(progress, started, len(rows), len(rows), "Sealing your earlier backups to the new master key")
    if second is not None:
        try:
            from vault import sync as SY
            con = connect()
            try:
                copied, _ = SY.run(con, backends[0], second, read_back=True)
            finally:
                con.close()
            out["second"] = f"{copied} cop{'ies' if copied != 1 else 'y'} on the second location replaced"
        except Exception as e:
            out["second"] = (f"the second location couldn't be reached ({e.__class__.__name__}); it takes the new "
                             "copies at its next daily copy")
    out["versioning"] = versioning_words(list(backends) + ([second] if second is not None else []))
    return out

def _note(connect, name, where, size, sha):
    con = connect()
    try:
        con.execute("UPDATE vault_objects SET size=?, sha256=? WHERE name=? AND backend=?", (size, sha, name, where))
        con.commit()
    finally:
        con.close()

def versioning_words(backends):

    said = []
    for b in backends:
        fn = getattr(b, "versioning", None)
        if fn is None:
            continue
        try:
            st = fn()
        except Exception:
            st = None
        if st == "Enabled" or st == "Suspended":
            said.append(f"your S3 bucket {getattr(b, 'bucket', '')} keeps old versions of files (versioning is "
                        f"{st.lower()}): the earlier copies of your backups and key files stay in it until its own "
                        "rules remove them")
        elif st is None:
            said.append(f"your S3 bucket {getattr(b, 'bucket', '')} didn't say whether it keeps old versions")
    return "; ".join(said)

