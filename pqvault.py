import base64
import hashlib
import io
import json
import os
import secrets
import shutil
import time

import agecrypt as AC
import datakey

SESS_NEXT = "pq_sess_next:"
PV_PENDING = "pq_vault_pending"
COUNTS = "pq_vault_counts"
NEW_SUFFIX = ".pq-new"
WORK = "pq-upgrade-vault"

def _at(point):
    import pqupgrade
    pqupgrade._at(point)

def work_dir():
    return datakey.DATA_DIR / WORK

def _setting(con, k, default=""):
    r = con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
    return r[0] if r and r[0] is not None else default

def _put(con, k, v):
    con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (k, v))

def pending_identity(con, sid, master_id):

    try:
        raw = _setting(con, SESS_NEXT + str(int(sid)))
        if not raw:
            return None
        from vault import keys as K
        return AC.parse_identity(K.unwrap(json.loads(raw)["wrapped"], master_id).decode())
    except Exception:
        return None

class _Locks:

    def __init__(self, sid):
        import locks
        self.lk = locks.session(sid) if sid is not None else None

    def __enter__(self):
        import pqdatakey
        if self.lk is not None and not self.lk.acquire(timeout=1800):
            raise pqdatakey.Stopped("A session was busy for half an hour (a seal, a purge or a gallery being made). "
                                    "Nothing is lost; try again.")
        return self

    def __exit__(self, *a):
        if self.lk is not None:
            self.lk.release()

class _BackupTurn:
    def __enter__(self):
        import pqdatakey
        from vault import backup as BK
        if not BK._ONE_AT_A_TIME.acquire(timeout=1800):
            raise pqdatakey.Stopped("A backup kept running for half an hour. Nothing is lost; try again.")
        return self

    def __exit__(self, *a):
        from vault import backup as BK
        BK._ONE_AT_A_TIME.release()

def _remote(bk, name):
    import pqupgrade
    return pqupgrade._remote_bytes(bk, name)

def _bump(con, **inc):
    c = json.loads(_setting(con, COUNTS) or "{}")
    for k, v in inc.items():
        c[k] = int(c.get(k) or 0) + v
    _put(con, COUNTS, json.dumps(c))

def _note(con, name, where, size, sha):
    con.execute("UPDATE vault_objects SET size=?, sha256=? WHERE name=? AND backend=? AND deleted IS NULL",
                (size, sha, name, where))
    con.commit()

def run(connect, j, new_id, backends, progress, second=None, ack=False):

    import contextlib
    out = dict(sessions=0, archives=0, photos=0, already=0, left=0, earlier=[], damaged=[], unopened=[], kept=[],
               behind=[], half=[], second="")
    if not backends:
        return out
    if not j.get("vault_started"):
        con = connect()
        try:
            _put(con, COUNTS, "{}")
            con.commit()
        finally:
            con.close()
        j["vault_started"] = 1
        import pqupgrade
        pqupgrade._write_journal(j)
    shutil.rmtree(work_dir(), ignore_errors=True)
    held = contextlib.ExitStack()
    for b_ in backends:
        held.enter_context(b_.session())
    with held:
        import pqdatakey as DK
        with _BackupTurn():
            DK.settle_swaps(connect, {b.kind: b for b in backends})
        _sessions(connect, j, new_id, backends, progress, out)
        _at("vault:sessions-done")
        _photos(connect, j, new_id, backends, progress, out, ack)
        _at("vault:photos-done")
    shutil.rmtree(work_dir(), ignore_errors=True)
    con = connect()
    try:
        c = json.loads(_setting(con, COUNTS) or "{}")
    finally:
        con.close()
    out["behind"] = sorted(set(out["behind"]))
    sids = c.get("sids") or []
    half = c.get("half") or {}
    out["sessions"], out["photos"] = len(sids), int(c.get("photos") or 0)
    out["half"] = sorted(int(k) for k in half)
    out["archives"] = sum(int(v) for v in half.values())
    if sids:
        con = connect()
        try:
            out["archives"] += con.execute(f"""SELECT COUNT(DISTINCT name) FROM vault_objects WHERE kind='session'
                AND deleted IS NULL AND session_id IN ({','.join('?' * len(sids))})""", sids).fetchone()[0]
        finally:
            con.close()
    if second is not None and (out["archives"] or out["photos"]):
        try:
            from vault import sync as SY
            con = connect()
            try:
                with second.session():
                    copied, _ = SY.run(con, backends[0], second, read_back=True)
            finally:
                con.close()
            out["second"] = f"{copied} cop{'ies' if copied != 1 else 'y'} on the second location replaced"
        except Exception as e:
            out["second"] = (f"the second location couldn't be reached ({e.__class__.__name__}); it takes the new "
                             "copies at its next daily copy")
    return out

def _sessions(connect, j, new_id, backends, progress, out):
    from vault import keys as K
    by = {b.kind: b for b in backends}
    con = connect()
    try:
        K.init(con)
        rows = con.execute("""SELECT session_id, pub, wrapped, old_pub, old_wrapped FROM vault_keys
                              ORDER BY session_id""").fetchall()
        arch = {}
        for sid, name, where in con.execute("""SELECT session_id, name, backend FROM vault_objects WHERE kind='session'
                                               AND deleted IS NULL ORDER BY id"""):
            arch.setdefault(sid, []).append((name, where))
    finally:
        con.close()

    todo = [r for r in rows if arch.get(r[0]) and (not AC.is_pq_public(r[1]) or r[4])]
    started = time.time()
    for i, (sid, pub, wrapped, old_pub, old_w) in enumerate(todo):
        _eta(progress, started, i, len(todo), "Sealing the vault's session archives to new keys")
        if old_w:
            moving = dict(old_pub=old_pub, old_wrapped=old_w, cur=dict(pub=pub, wrapped=wrapped))
        else:
            moving = dict(old_pub=pub, old_wrapped=wrapped, cur=None)
        if AC.kind_of(base64.b64decode(moving["old_wrapped"])) != "pq":
            out["left"] += len(arch[sid])
            continue
        with _Locks(sid):
            _one_session(connect, sid, moving, arch[sid], new_id, by, out)
    _eta(progress, started, len(todo), len(todo), "Sealing the vault's session archives to new keys")

def _one_session(connect, sid, moving, archives, new_id, by, out):

    from vault import keys as K
    new_pub = new_id.public()
    old_sess = AC.parse_identity(K.unwrap(moving["old_wrapped"], new_id).decode())
    nxt = moving["cur"]
    if nxt is None:
        con = connect()
        try:
            raw = _setting(con, SESS_NEXT + str(sid))
            if raw:
                nxt = json.loads(raw)
            else:
                sec, pub_ = AC.generate_pq()
                nxt = dict(pub=pub_, wrapped=K.wrap(sec.encode(), new_pub))
                if K.unwrap(nxt["wrapped"], new_id).decode() != sec:
                    raise VerifyError("a new session key didn't open with the new master key; stopped")
                del sec
                _put(con, SESS_NEXT + str(sid), json.dumps(nxt))
                con.commit()
                _at("session:new-pair")
        finally:
            con.close()
    new_sess = AC.parse_identity(K.unwrap(nxt["wrapped"], new_id).decode())
    if new_sess.public() != nxt["pub"]:
        raise VerifyError("a session's new key doesn't match its public key; stopped")
    done_all, moved = True, 0
    for name, where in archives:
        bk = by.get(where)
        if bk is None:
            out["left"] += 1
            done_all = False
            continue
        try:
            state = _one_archive(connect, sid, bk, name, old_sess, new_sess, nxt, new_id)
        except _Named as e:
            out[e.bucket].append(f"{where}:{name}")
            done_all = False
            continue
        moved += 1
        if state == "resealed":
            out["archives"] += 1
        else:
            out["already"] += 1
    con = connect()
    try:
        c_ = json.loads(_setting(con, COUNTS) or "{}")
        half = {k: v for k, v in (c_.get("half") or {}).items() if k != str(sid)}
        if done_all:
            con.execute("UPDATE vault_keys SET pub=?, wrapped=?, old_pub=NULL, old_wrapped=NULL WHERE session_id=?",
                        (nxt["pub"], nxt["wrapped"], sid))
            c_["sids"] = sorted(set(c_.get("sids") or []) | {int(sid)})
        else:

            con.execute("UPDATE vault_keys SET pub=?, wrapped=?, old_pub=?, old_wrapped=? WHERE session_id=?",
                        (nxt["pub"], nxt["wrapped"], moving["old_pub"], moving["old_wrapped"], sid))
            half[str(sid)] = moved
        c_["half"] = half
        con.execute("DELETE FROM settings WHERE key=?", (SESS_NEXT + str(sid),))
        _put(con, COUNTS, json.dumps(c_))
        con.commit()
    finally:
        con.close()
    _at("session:swapped" if done_all else "session:half")
    if done_all:
        out["sessions"] += 1

def remove_damaged(con, name, backends):

    import hashlib
    from datetime import datetime
    from vault import keys as K
    K.init(con)
    rows = con.execute("""SELECT id, session_id, backend, sha256 FROM vault_objects WHERE name=? AND kind='session'
                          AND deleted IS NULL""", (name,)).fetchall()
    if not rows:
        raise ValueError("There is no sealed session archive of that name on record. Nothing was removed.")
    sid = rows[0][1]
    if not con.execute("SELECT 1 FROM vault_keys WHERE session_id=? AND old_wrapped IS NOT NULL", (sid,)).fetchone():
        raise ValueError("That archive's session isn't partly moved; only an archive the upgrade couldn't move can be "
                         "removed here. Nothing was removed.")
    by = {b.kind: b for b in backends}
    plan = []
    for oid, _, where, sha in rows:
        bk = by.get(where)
        if bk is None:
            raise ValueError(f"Its location ({where}) isn't set up here; set it up again so it can be checked. Nothing "
                             "was removed.")
        if bk.stat(name) is not None:
            h = hashlib.sha256()

            class _W:
                def write(self, b_):
                    h.update(b_)
                    return len(b_)
            bk.get_stream(name, _W())
            if sha and h.hexdigest() == sha:
                raise ValueError(f"{name} on {where} is whole (it matches what was sealed), so it isn't removed: carry "
                                 "on the move on Settings, Security instead. Nothing was removed.")
        plan.append((oid, where, bk))
    now = datetime.now().isoformat(timespec="seconds")
    for oid, where, bk in plan:
        keys_ = con.execute("""SELECT id FROM vault_objects WHERE name=? AND backend=? AND kind='session-key'
                               AND deleted IS NULL""", (name + ".key", where)).fetchall()
        for id_ in [oid] + [k[0] for k in keys_]:
            con.execute("UPDATE vault_objects SET deleted=? WHERE id=?", (now, id_))
        con.commit()
        try:
            for n_ in (name, name + ".key"):
                if bk.stat(n_) is not None:
                    bk.delete_verified(n_)
        except BaseException:
            for id_ in [oid] + [k[0] for k in keys_]:
                con.execute("UPDATE vault_objects SET deleted=NULL WHERE id=?", (id_,))
            con.commit()
            raise
    return sid, ", ".join(sorted({w for _, w, _ in plan}))

def half_moved(con):

    try:
        rows = con.execute("SELECT session_id FROM vault_keys WHERE old_wrapped IS NOT NULL ORDER BY session_id").fetchall()
    except Exception:
        return []
    out = []
    for (sid,) in rows:
        names = [n for (n,) in con.execute("""SELECT DISTINCT name FROM vault_objects WHERE session_id=? AND
                                               kind='session' AND deleted IS NULL ORDER BY id""", (sid,))]
        out.append((sid, names))
    return out

class VerifyError(RuntimeError):
    pass

class _Named(Exception):
    def __init__(self, bucket):
        super().__init__(bucket)
        self.bucket = bucket

def _one_archive(connect, sid, bk, name, old_sess, new_sess, nxt, new_id):

    import pqdatakey as DK
    with _BackupTurn():
        if bk.stat(name) is None:
            raise _Named("damaged")
        head = DK._head(bk, name)
        kind = AC.kind_of(head)
        if kind != "x25519" and bk.stat(name + NEW_SUFFIX) is not None:

            if not DK.spare_over(connect, bk, name, [new_sess]):
                raise _Named("damaged")
            kind = "pq"
        if kind == "pq":

            try:
                sha, n = DK._content_sha(bk, name, [new_sess])
            except AC.AgeError:
                raise _Named("earlier") from None
            got = _sha_of(bk, name)
            con = connect()
            try:
                _note(con, name, bk.kind, got[1], got[0])
            finally:
                con.close()
            _key_beside(connect, sid, bk, name, nxt, new_id)
            return "already"
        if kind != "x25519":
            raise _Named("damaged")
        size, sha = reseal_archive(bk, name, old_sess, new_sess, connect)
        con = connect()
        try:
            _note(con, name, bk.kind, size, sha)
        finally:
            con.close()
        _key_beside(connect, sid, bk, name, nxt, new_id)
        _at("archive:keyfile")
    return "resealed"

def _sha_of(bk, name):
    import pqdatakey as DK
    return DK._sha_of(bk, name)

def reseal_archive(bk, name, old_sess, new_sess, connect):

    import pqdatakey as DK
    tmp = name + NEW_SUFFIX
    if bk.stat(tmp) is not None:
        bk.delete(tmp)
    plain = DK._Sha()
    rbk = DK.solo(bk)
    enc, t1, b1 = DK._pipe(lambda wf: rbk.get_stream(name, wf))
    dec, t2, b2 = DK._pipe(lambda wf: AC.decrypt_io(enc, DK._Tee(wf, plain), [old_sess]))
    new, t3, b3 = DK._pipe(lambda wf: AC.encrypt_io(dec, wf, [new_sess.public()]))
    try:
        size, sha = bk.put_stream(tmp, new)
    except BaseException:
        size = sha = None
    finally:
        for f in (new, dec, enc):
            try:
                f.close()
            except Exception:
                pass
    for t in (t1, t2, t3):
        t.join(timeout=120)
    errs = [b["err"] for b in (b1, b2, b3) if "err" in b]
    if errs or sha is None:
        try:
            bk.delete(tmp)
        except Exception:
            pass
        if isinstance(b2.get("err"), AC.AgeError):
            raise _Named("damaged")
        why = errs[0].__class__.__name__ if errs else "it couldn't be written"
        raise DK.Stopped(f"{name} couldn't be sealed again ({why}); it was kept as it was. Try again.")
    _at("archive:uploaded")
    try:
        got, n = DK._content_sha(bk, tmp, [new_sess])
    except Exception:
        got, n = None, -1
    if got != plain.hexdigest() or n != plain.n:
        bk.delete(tmp)
        raise DK.Stopped(f"{name}: the new copy didn't match the original, so the original was kept as it was. Try "
                         "again.")
    _at("archive:verified")
    if not DK.whole(bk, tmp, size, sha):
        bk.delete(tmp)
        raise DK.Stopped(f"{name}: the new copy didn't read back whole, so the original was kept as it was. Try "
                         "again.")
    DK.swap_in(connect, bk, name, size, sha, point="archive")
    return size, sha

def _key_beside(connect, sid, bk, archive, nxt, new_id):

    kname = archive + ".key"
    con = connect()
    try:
        row = con.execute("SELECT 1 FROM vault_objects WHERE name=? AND backend=? AND deleted IS NULL",
                          (kname, bk.kind)).fetchone()
    finally:
        con.close()
    if row is None:
        return
    blob = _remote(bk, kname)
    m = None
    if blob is not None and AC.kind_of(blob) == "pq":
        try:
            m = json.loads(AC.decrypt(blob, [new_id]))
        except Exception:
            m = None
    if m is not None and m.get("wrapped") == nxt["wrapped"]:
        return
    if m is None:
        from datetime import datetime
        m = dict(v=1, archive=archive, session=sid, label=f"session {sid}",
                 made=datetime.now().isoformat(timespec="seconds"))
    m["wrapped"] = nxt["wrapped"]
    body = json.dumps(m).encode()
    ct = AC.encrypt(body, [new_id.public()])
    if AC.decrypt(ct, [new_id]) != body:
        raise VerifyError(f"the new key file for {archive} didn't open; stopped")
    bk.put_stream(kname, io.BytesIO(ct))
    if _remote(bk, kname) != ct:
        raise VerifyError(f"the new key file for {archive} didn't read back; stopped")
    con = connect()
    try:
        _note(con, kname, bk.kind, len(ct), hashlib.sha256(ct).hexdigest())
    finally:
        con.close()

def _photos(connect, j, new_id, backends, progress, out, ack):
    import photostore
    by = {b.kind: b for b in backends}
    con = connect()
    try:
        settle_pending(con, new_id, by, out)
        rows = con.execute("SELECT rowid, * FROM photo_files WHERE state='sealed' ORDER BY rowid").fetchall()
        places = {}
        for name, kind, where in con.execute("""SELECT name, kind, backend FROM vault_objects WHERE deleted IS NULL
                                                AND kind IN ('photo', 'photo-key', 'photo-key-lost')"""):
            places.setdefault(name, {}).setdefault(kind, set()).add(where)
    finally:
        con.close()
    started = time.time()
    for i, r in enumerate(rows):
        _eta(progress, started, i, len(rows), "Giving every photo in the vault a new key")
        name = photostore.vault_name(r)
        kname = name[:-4] + ".key"
        if "photo-key-lost" in places.get(kname, {}) and "photo-key" not in places.get(kname, {}):
            continue
        wheres = sorted(places.get(name, {}).get("photo", set()))
        if not wheres:
            continue
        if any(w not in by for w in wheres):
            out["left"] += 1
            continue
        with _Locks(r["session_id"]):
            try:
                if _one_photo(connect, r, [by[w] for w in wheres], new_id, out, ack):
                    out["photos"] += 1
                else:
                    out["already"] += 1
            except _Named as e:
                out[e.bucket].append(f"{wheres[0]}:{name}")
    _eta(progress, started, len(rows), len(rows), "Giving every photo in the vault a new key")

def _read_key(bk, kname, new_id):
    blob = _remote(bk, kname)
    if blob is None:
        raise _Named("damaged")
    if AC.kind_of(blob) != "pq":
        raise _Named("left") if AC.kind_of(blob) == "x25519" else _Named("damaged")
    try:
        return json.loads(AC.decrypt(blob, [new_id])), blob
    except AC.AgeError:
        raise _Named("earlier") from None
    except ValueError:
        raise _Named("damaged") from None

def _fetch(bk, name, dst):
    with open(dst, "wb") as f:
        bk.get_stream(name, f)
        f.flush()
        os.fsync(f.fileno())

def _file_sha(p):
    import photostore
    return photostore._file_sha(p)

def _one_photo(connect, r, bks, new_id, out, ack):

    import photostore
    import pqdatakey as DK
    name = photostore.vault_name(r)
    kname = name[:-4] + ".key"
    try:
        m, kblob = _read_key(bks[0], kname, new_id)
    except _Named as e:
        if e.bucket == "left":
            out["left"] += 1
            return False
        raise
    if m.get("id") != r["id"] or int(m.get("size") or -1) != int(r["size"]):
        raise _Named("damaged")
    if m.get("pq_rekeyed"):
        for bk in bks:
            if bk is not bks[0] and not _same_key(bk, kname, m["fkey"], new_id):

                con = connect()
                try:
                    fixed = _finish_location(con, bk, r, name, kname, m["fkey"], new_id)
                finally:
                    con.close()
                if not fixed:
                    out["behind"].append(f"{bk.kind}:{name}")
                    continue
            for n_ in (name + NEW_SUFFIX, kname + NEW_SUFFIX):
                try:
                    if bk.stat(n_) is not None:
                        bk.delete(n_)
                except Exception:
                    pass
        return False
    f0 = m["fkey"]
    wd = work_dir()
    wd.mkdir(parents=True, exist_ok=True)
    os.chmod(wd, 0o700)
    src, dst = wd / (r["id"] + ".was"), wd / (r["id"] + ".new")
    try:
        with _BackupTurn():
            _fetch(bks[0], name, src)
            if src.stat().st_size != r["ct_len"]:
                raise _Named("damaged")
            before = DK._Sha()
            try:
                photostore.read_file_plain(src, r["id"], f0, before, size=r["size"])
            except Exception:
                raise _Named("unopened") from None
            f1 = secrets.token_bytes(32).hex()
            ct_len = _rekey_file(src, dst, r, f0, f1)
            after = DK._Sha()
            try:
                photostore.read_file_plain(dst, r["id"], f1, after, size=r["size"])
                ok = after.hexdigest() == before.hexdigest() and after.n == r["size"]
            except Exception:
                ok = False
            if not ok:
                if ack:
                    out["kept"].append(f"{bks[0].kind}:{name}")
                    return False
                raise DK.PhotoProblem(f"{r['name']} (in the vault) came out different under its new key, so it was "
                                      "left as it was and nothing more was changed. Try again.",
                                      [(r["id"], r["name"])], "vault")
            m2 = dict(m)
            m2["fkey"] = f1
            m2["trail"] = list(m.get("trail") or []) + [photostore.trail_tag(f0, r["id"])]
            m2["pq_rekeyed"] = 1
            body = json.dumps(m2).encode()
            kct = AC.encrypt(body, [new_id.public()])
            if AC.decrypt(kct, [new_id]) != body:
                raise VerifyError(f"the new key record for {r['name']} didn't open; stopped")
            lap_sha = _file_sha(dst)
            con = connect()
            try:

                _put(con, PV_PENDING, json.dumps(dict(id=r["id"], f1=f1, name=name, wheres=[b.kind for b in bks],
                                                      swapped=[])))
                con.commit()
            finally:
                con.close()
            for bk in bks:
                with open(dst, "rb") as f:
                    bk.put_stream(name + NEW_SUFFIX, f)
                if bk.stat(name + NEW_SUFFIX) != ct_len or photostore._remote_sha(bk, name + NEW_SUFFIX) != lap_sha:
                    raise DK.Stopped(f"the new copy of {r['name']} didn't land whole in the vault; the old one is "
                                     "untouched. Try again.")
                bk.put_stream(kname + NEW_SUFFIX, io.BytesIO(kct))
                if _remote(bk, kname + NEW_SUFFIX) != kct:
                    raise DK.Stopped(f"the new key file of {r['name']} didn't land whole in the vault; the old one is "
                                     "untouched. Try again.")
            _at("vphoto:uploaded")
            for k_, bk in enumerate(bks):
                _swap(connect, bk, name, kname, ct_len, lap_sha, kct)
                con = connect()
                try:
                    p_ = json.loads(_setting(con, PV_PENDING) or "{}")
                    p_["swapped"] = sorted(set(p_.get("swapped") or []) | {bk.kind})
                    _put(con, PV_PENDING, json.dumps(p_))
                    con.commit()
                finally:
                    con.close()
                if k_ < len(bks) - 1:
                    _at("vphoto:one-location")
            con = connect()
            try:
                _bump(con, photos=1)
                _record(con, name, kname, bks, ct_len, lap_sha, kct)
            finally:
                con.close()
            _at("vphoto:recorded")
            for bk in bks:
                for n_ in (name + NEW_SUFFIX, kname + NEW_SUFFIX):
                    try:
                        bk.delete(n_)
                    except Exception:
                        pass
            return True
    finally:
        src.unlink(missing_ok=True)
        dst.unlink(missing_ok=True)

def _swap(connect, bk, name, kname, ct_len, lap_sha, kct):

    import pqdatakey as DK
    DK.swap_in(connect, bk, name, ct_len, lap_sha, point="vphoto-file", keep=True)
    _at("vphoto:swapped")
    DK.swap_in(connect, bk, kname, len(kct), hashlib.sha256(kct).hexdigest(), point="vphoto-key", keep=True)
    if _remote(bk, kname) != kct:
        raise DK.Stopped(f"{kname}: the new key file didn't land whole; its checked copy is kept beside it. Try again.")
    _at("vphoto:keyed")

def _record(con, name, kname, bks, ct_len, lap_sha, kct, pending=True):
    for bk in bks:
        con.execute("UPDATE vault_objects SET size=?, sha256=? WHERE name=? AND backend=? AND deleted IS NULL",
                    (ct_len, lap_sha, name, bk.kind))
        con.execute("UPDATE vault_objects SET size=?, sha256=? WHERE name=? AND backend=? AND deleted IS NULL",
                    (len(kct), hashlib.sha256(kct).hexdigest(), kname, bk.kind))
    if pending:
        con.execute("DELETE FROM settings WHERE key=?", (PV_PENDING,))
    con.commit()

def _rekey_file(src, dst, r, f0, f1):

    import photostore
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    old, new = AESGCM(bytes.fromhex(f0)), AESGCM(bytes.fromhex(f1))
    n = 0
    fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with open(src, "rb") as f:
            if f.read(4) != photostore.MAGIC:
                raise _Named("damaged")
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
    return n

def _same_key(bk, kname, fkey, new_id):

    blob = _remote(bk, kname)
    if blob is None or AC.kind_of(blob) != "pq":
        return False
    try:
        return json.loads(AC.decrypt(blob, [new_id])).get("fkey") == fkey
    except Exception:
        return False

def _opens_with(bk, pid, name, fkey, size):

    import photostore
    import pqdatakey as DK
    wd = work_dir()
    wd.mkdir(parents=True, exist_ok=True)
    os.chmod(wd, 0o700)
    probe = wd / (pid + ".probe")
    try:
        try:
            _fetch(bk, name, probe)
        except Exception:
            return False, None, None
        try:
            photostore.read_file_plain(probe, pid, fkey, DK._Sha(), size=size)
            ok = True
        except Exception:
            ok = False
        return ok, _file_sha(probe), probe.stat().st_size
    finally:
        probe.unlink(missing_ok=True)

def _finish_location(con, bk, r, name, kname, fkey, new_id):

    kct = _remote(bk, kname + NEW_SUFFIX)
    if kct is None or not _key_holds(kct, fkey, new_id):
        return False
    ok, lap_sha, ct_len = _opens_with(bk, r["id"], name + NEW_SUFFIX, fkey, r["size"] if r is not None else None)
    if not ok:
        return False
    _swap(_held(con), bk, name, kname, ct_len, lap_sha, kct)
    _record(con, name, kname, [bk], ct_len, lap_sha, kct, pending=False)
    return True

def _held(con):

    class _C:
        def __getattr__(self, a):
            return getattr(con, a)

        def close(self):
            pass
    return lambda: _C()

def _key_holds(kct, fkey, new_id):
    try:
        return json.loads(AC.decrypt(kct, [new_id])).get("fkey") == fkey
    except Exception:
        return False

def settle_pending(con, new_id, by, out=None):

    raw = _setting(con, PV_PENDING)
    if not raw:
        return None
    p = json.loads(raw)
    name, kname = p["name"], p["name"][:-4] + ".key"
    r = con.execute("SELECT * FROM photo_files WHERE id=?", (p["id"],)).fetchone()
    wheres = sorted(set(p.get("wheres") or []) | {w for (w,) in con.execute(
        "SELECT backend FROM vault_objects WHERE name=? AND deleted IS NULL", (name,))})
    bks = [by[w] for w in wheres if w in by]
    size = r["size"] if r else None
    state = {}
    for bk in bks:
        ok, lap_sha, ct_len = _opens_with(bk, p["id"], name, p["f1"], size)
        state[bk.kind] = (ok, lap_sha, ct_len)
    found = "swapped" if any(v[0] for v in state.values()) or p.get("swapped") else "old"
    if found == "old":

        for bk in bks:
            rec = con.execute("SELECT size, sha256 FROM vault_objects WHERE name=? AND backend=? AND deleted IS NULL",
                              (name, bk.kind)).fetchone()
            import pqdatakey as DK
            if rec and rec[1] and not DK.whole(bk, name, int(rec[0]), rec[1]) and \
                    _opens_with(bk, p["id"], name + NEW_SUFFIX, p["f1"], size)[0]:
                found = "swapped"
    behind = []
    for bk in bks:
        ok, lap_sha, ct_len = state[bk.kind]
        if not ok:
            if found == "swapped":
                behind.append(bk)
            continue
        kct = _remote(bk, kname + NEW_SUFFIX)
        ok_k = kct is not None and _key_holds(kct, p["f1"], new_id)
        cur = _remote(bk, kname)
        if not ok_k and cur is not None and _key_holds(cur, p["f1"], new_id):
            kct, ok_k = cur, True
        if not ok_k:
            raise VerifyError(f"{name} is under its new key but its new key file is missing; the new key is kept in "
                              "the encrypted settings (pq_vault_pending). Nothing is lost.")
        if cur != kct:
            bk.put_stream(kname, io.BytesIO(kct))
            if _remote(bk, kname) != kct:
                raise VerifyError(f"{kname} didn't read back; try again")
        _record(con, name, kname, [bk], ct_len, lap_sha, kct, pending=False)
    named = []
    for bk in behind:
        if not _finish_location(con, bk, r, name, kname, p["f1"], new_id):
            named.append(f"{bk.kind}:{name}")
    if found == "swapped":
        _bump(con, photos=1)
    if out is not None:
        out["behind"].extend(named)
    left_beside = {n.split(":", 1)[0] for n in named}
    for bk in bks:
        if bk.kind in left_beside:
            continue
        for n_ in (name + NEW_SUFFIX, kname + NEW_SUFFIX):
            try:
                if bk.stat(n_) is not None:
                    bk.delete(n_)
            except Exception:
                pass
    con.execute("DELETE FROM settings WHERE key=?", (PV_PENDING,))
    con.commit()
    return found

def _eta(progress, started, done, total, what):
    import pqdatakey as DK
    DK._eta(progress, started, done, total, what)

