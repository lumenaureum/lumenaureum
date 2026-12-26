from datetime import datetime

from . import backends as B, seal as S, web as W

SCHEMA = """CREATE TABLE IF NOT EXISTS vault_secondary (name TEXT PRIMARY KEY, size INTEGER, sha256 TEXT, copied TEXT);"""

class NotRemoved(OSError):

    def __init__(self, old, home):
        super().__init__(old or home)
        self.old, self.home = old, home

def second_backend():
    cfg = W.config().get("secondary")
    return B.from_config(cfg) if cfg else None

def run(con, primary=None, second=None, read_back=False):

    second = second or second_backend()
    if not second:
        return 0, 0
    primary = primary or W.store_backends()[0]
    con.executescript(SCHEMA)
    now = datetime.now().isoformat(timespec="seconds")
    live = con.execute("""SELECT name, MAX(size), MAX(sha256) FROM vault_objects WHERE deleted IS NULL AND backend=?
                          GROUP BY name""", (primary.kind,)).fetchall()
    import errtext
    from . import offsite
    kept_home = offsite.names_of(con, offsite.excluded(con)) if offsite.is_offsite(second) else set()
    live = [r for r in live if r[0] not in kept_home]
    any_live = {r[0] for r in con.execute("SELECT DISTINCT name FROM vault_objects WHERE deleted IS NULL")}
    have = {r[0]: (r[1], r[2]) for r in con.execute("SELECT name, size, sha256 FROM vault_secondary")}
    copied = removed = 0
    kept = {}
    for name, size, sha in live:
        h_have = have.get(name)
        if h_have and h_have[0] == size and (sha is None or h_have[1] == sha) and second.stat(name) == size:
            continue
        rd, t, box = S._pipe_thread(lambda wf, n=name: primary.get_stream(n, wf))
        try:
            s2, h2 = second.put_stream(name, rd)
        finally:
            rd.close()
        t.join(timeout=60)
        bad = "err" in box or s2 != size or (sha is not None and h2 != sha) or second.stat(name) != size
        if not bad and read_back:
            import pqdatakey as DK
            bad = not DK.whole(second, name, size, sha or h2)
        if bad:
            second.delete(name)
            raise IOError(f"second-location copy of {name} did not verify")
        con.execute("INSERT OR REPLACE INTO vault_secondary (name, size, sha256, copied) VALUES (?,?,?,?)", (name, size, sha or h2, now))
        con.commit()
        copied += 1
    live_names = any_live
    for name in [n for n in have if n not in live_names or n in kept_home]:
        try:
            second.delete_verified(name)
        except Exception as e:
            kept.setdefault("home" if name in kept_home else "old", errtext.plain(e, 200))
            continue
        con.execute("DELETE FROM vault_secondary WHERE name=?", (name,))
        con.commit()
        removed += 1
    import clockcheck
    from . import backup as BK
    if clockcheck.steady(con):
        BK._sweep_parts(second)
    if kept:
        raise NotRemoved(kept.get("old", ""), kept.get("home", ""))
    return copied, removed

