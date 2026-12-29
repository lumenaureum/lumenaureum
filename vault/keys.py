import base64
import hashlib
import hmac
import secrets
from datetime import datetime

import agecrypt as AC

SCHEMA = """
CREATE TABLE IF NOT EXISTS vault_keys (session_id INTEGER PRIMARY KEY, pub TEXT NOT NULL, wrapped TEXT NOT NULL, created TEXT,
  orphaned TEXT);
CREATE TABLE IF NOT EXISTS vault_objects (id INTEGER PRIMARY KEY, session_id INTEGER, kind TEXT NOT NULL, name TEXT NOT NULL,
  backend TEXT NOT NULL, size INTEGER, sha256 TEXT, created TEXT, deleted TEXT);
"""

def init(con):
    con.executescript(SCHEMA)
    cols = [r[1] for r in con.execute("PRAGMA table_info(vault_keys)")]
    if "orphaned" not in cols:
        con.execute("ALTER TABLE vault_keys ADD COLUMN orphaned TEXT")
    if "lost_wrapped" not in cols:
        con.execute("ALTER TABLE vault_keys ADD COLUMN lost_wrapped TEXT")
    if "old_pub" not in cols:
        con.execute("ALTER TABLE vault_keys ADD COLUMN old_pub TEXT")
    if "old_wrapped" not in cols:
        con.execute("ALTER TABLE vault_keys ADD COLUMN old_wrapped TEXT")
    con.commit()

def generate_master():

    return AC.generate_pq()

def parse_secret(secret):

    return AC.parse_identity(secret)

def recipient(pub):
    return AC.parse_recipient(pub)

def new_pair_like(master_pub_):

    return AC.generate_pq() if AC.is_pq_public(master_pub_) else AC.generate_classic()

def wrap(data, pub):
    return base64.b64encode(AC.encrypt(data, [pub])).decode()

def unwrap(wrapped, ident):
    return AC.decrypt(base64.b64decode(wrapped), [ident])

def refuse_classic(pub):

    if AC.classical_refused() and not AC.is_pq_public(pub):
        raise AC.ClassicalRefused("Refused: this studio's master key is post-quantum; a classic one can't replace it.")

def made_name(pub, n=16):

    r = secrets.token_hex(n // 2)
    return r + _name_tag(pub, r) if pub else secrets.token_hex(n)

def _name_tag(pub, r):
    return hmac.new(b"lumen-aureum file name|" + pub.encode(), r.encode(), hashlib.sha256).hexdigest()[:len(r)]

def name_mark(pub):

    return _name_tag(pub, "0" * 12)

def made_here(pub, name):

    r, t = name[:len(name) // 2], name[len(name) // 2:]
    return bool(pub and r and hmac.compare_digest(_name_tag(pub, r).encode(), t.encode()))

def master_pub(con):
    r = con.execute("SELECT value FROM settings WHERE key='vault_master_pub'").fetchone()
    return r[0] if r and r[0] else None

def set_master_pub(con, pub):
    refuse_classic(pub)
    AC.check_recipient(pub)
    con.execute("INSERT INTO settings (key, value) VALUES ('vault_master_pub', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (pub,))
    con.commit()

def session_pub(con, sid):

    r = con.execute("SELECT pub FROM vault_keys WHERE session_id=?", (sid,)).fetchone()
    mp = master_pub(con)
    if r and not AC.is_pq_public(r[0]) and AC.is_pq_public(mp or "") and AC.classical_refused() \
            and not _has_archive(con, sid):

        secret, pub = new_pair_like(mp)
        con.execute("UPDATE vault_keys SET pub=?, wrapped=?, created=? WHERE session_id=?",
                    (pub, wrap(secret.encode(), mp), datetime.now().isoformat(timespec="seconds"), sid))
        con.commit()
        return pub
    if r:
        return r[0]
    if not mp:
        raise RuntimeError("No master key yet: create it in Settings > Vault first")
    secret, pub = new_pair_like(mp)
    wrapped = wrap(secret.encode(), mp)
    con.execute("INSERT INTO vault_keys (session_id, pub, wrapped, created) VALUES (?,?,?,?)",
                (sid, pub, wrapped, datetime.now().isoformat(timespec="seconds")))
    con.commit()
    return pub

def _has_archive(con, sid):
    try:
        return con.execute("""SELECT 1 FROM vault_objects WHERE session_id=? AND kind='session' AND deleted IS NULL
                              LIMIT 1""", (sid,)).fetchone() is not None
    except Exception:
        return False

def session_identity(con, sid, master_secret):

    r = con.execute("SELECT wrapped FROM vault_keys WHERE session_id=?", (sid,)).fetchone()
    if not r:
        raise KeyError("No key for this session: it was never sealed, or it has been shredded")
    ident = master_secret if isinstance(master_secret, AC.Identity) else parse_secret(master_secret)
    return AC.parse_identity(unwrap(r[0], ident).decode())

def session_identities(con, sid, master_secret):

    init(con)
    r = con.execute("SELECT wrapped, old_wrapped FROM vault_keys WHERE session_id=?", (sid,)).fetchone()
    if not r:
        raise KeyError("No key for this session: it was never sealed, or it has been shredded")
    ident = master_secret if isinstance(master_secret, AC.Identity) else parse_secret(master_secret)
    out = [AC.parse_identity(unwrap(r[0], ident).decode())]
    if r[1]:
        try:
            out.append(AC.parse_identity(unwrap(r[1], ident).decode()))
        except Exception:
            pass
    return out

SESS_NEXT = "pq_sess_next:"

def forget_next(con, sids):

    con.executemany("DELETE FROM settings WHERE key=?", [(SESS_NEXT + str(int(s)),) for s in sids])

def shred(con, sid):

    con.execute("DELETE FROM vault_keys WHERE session_id=?", (sid,))
    forget_next(con, [sid])
    con.commit()

def matching_wrap(con, sid, file_wrapped, opener, new_pub):

    init(con)
    sec = unwrap(file_wrapped, opener).decode()
    pub = AC.parse_identity(sec).public()
    r = con.execute("SELECT pub, wrapped, old_pub, old_wrapped FROM vault_keys WHERE session_id=?", (sid,)).fetchone()
    if r and r[0] == pub:
        return r[1]
    if r and r[2] and r[2] == pub:
        return r[3]
    return wrap(sec.encode(), new_pub)

def replace_master(con, old_secret, new_pub):

    import json
    init(con)
    refuse_classic(new_pub)
    old = parse_secret(old_secret)
    rows = con.execute("SELECT session_id, wrapped, old_wrapped FROM vault_keys").fetchall()
    out = []
    for sid, wrapped, old_w in rows:
        plain = unwrap(wrapped, old)

        out.append((wrap(plain, new_pub), wrap(unwrap(old_w, old), new_pub) if old_w else None, sid))
    nxt = []
    for k, v in con.execute("SELECT key, value FROM settings WHERE key LIKE ?", (SESS_NEXT + "%",)).fetchall():
        try:
            m = json.loads(v)
            m["wrapped"] = wrap(unwrap(m["wrapped"], old), new_pub)
            nxt.append((json.dumps(m), k))
        except Exception:
            nxt.append((None, k))
    con.executemany("UPDATE vault_keys SET wrapped=?, old_wrapped=? WHERE session_id=?", out)
    con.executemany("UPDATE settings SET value=? WHERE key=?", [n for n in nxt if n[0] is not None])
    con.executemany("DELETE FROM settings WHERE key=?", [(k,) for v, k in nxt if v is None])
    con.execute("INSERT INTO settings (key, value) VALUES ('vault_master_pub', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (new_pub,))
    con.commit()
    return len(out)

LOST_KINDS = {"session": "session-lost", "session-key": "session-key-lost", "photo-key": "photo-key-lost"}
LOST_TEXT = "Sealed with a master key that was replaced; it can't be opened."

def replace_lost_master(con, new_pub):

    init(con)
    refuse_classic(new_pub)
    AC.check_recipient(new_pub)
    now = datetime.now().isoformat(timespec="seconds")
    lost = {r[0] for r in con.execute("""SELECT DISTINCT session_id FROM vault_objects WHERE kind IN ('session', 'photo-key')
                                         AND deleted IS NULL""")}
    try:
        for sid, wrapped, old_lost, old_w in con.execute(
                "SELECT session_id, wrapped, lost_wrapped, old_wrapped FROM vault_keys").fetchall():
            sec_, pub_ = new_pair_like(new_pub)
            con.execute("""UPDATE vault_keys SET pub=?, wrapped=?, lost_wrapped=?, old_pub=NULL, old_wrapped=NULL,
                           created=? WHERE session_id=?""",
                        (pub_, wrap(sec_.encode(), new_pub),
                         "\n".join(w for w in (old_lost, wrapped, old_w) if w), now, sid))
        con.execute("DELETE FROM settings WHERE key LIKE ?", (SESS_NEXT + "%",))
        for kind, gone in LOST_KINDS.items():
            con.execute("UPDATE vault_objects SET kind=? WHERE kind=?", (gone, kind))
        con.execute("INSERT INTO settings (key, value) VALUES ('vault_master_pub', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (new_pub,))
        con.commit()
    except BaseException:
        con.rollback()
        raise
    return len(lost)

