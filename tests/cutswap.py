import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from test_pq_upgrade import Boom

SPARE = ".pq-new"

POINTS = [("reseal:verified", "backup"), ("reseal:replacing", "backup"),
          ("archive:verified", "archive"), ("archive:replacing", "archive"),
          ("vphoto:uploaded", "photo"), ("vphoto-file:replacing", "photo")]

class Dir:

    def __init__(self, root):
        self.root = Path(root)

    def names(self):
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*") if p.is_file()
                      and not p.name.startswith("."))

    def get(self, n):
        return (self.root / n).read_bytes()

    def put(self, n, b):
        (self.root / n).write_bytes(b)

class Bucket:

    def __init__(self, fake, bucket):
        self.objs = fake.objects[bucket]

    def names(self):
        return sorted(self.objs)

    def get(self, n):
        return self.objs[n][0]

    def put(self, n, b):
        self.objs[n] = (b, self.objs.get(n, (b"", {}))[1])

def cut_at(raw, point, what):

    import agecrypt as AC
    import pqupgrade
    hit = []

    def hook(p):
        if p != point or hit:
            return
        spares = [n for n in raw.names() if n.endswith(SPARE) and not n.endswith(".key" + SPARE)]
        assert len(spares) == 1, spares
        new = raw.get(spares[0])
        orig = spares[0][:-len(SPARE)]
        cut = new[:len(new) // 2]
        assert 0 < len(cut) < len(new)
        if what != "photo":
            assert AC.kind_of(cut) == "pq", "the cut copy must still look post-quantum by its first bytes"
        raw.put(orig, cut)
        hit.append(orig)
        raise Boom(p)
    pqupgrade.HOOK[0] = hook
    return hit

def backup_members(A, raw, ident):

    import agecrypt as AC
    import pqdatakey
    con = A.connect()
    try:
        names = sorted({n for (n,) in con.execute(
            f"SELECT name FROM vault_objects WHERE deleted IS NULL AND kind IN "
            f"({','.join('?' * len(pqdatakey.BACKUP_KINDS))})", pqdatakey.BACKUP_KINDS)})
    finally:
        con.close()
    out = {}
    for n in names:
        plain = AC.decrypt(raw.get(n), [ident])
        m = {}
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r") as t:
            for mem in t:
                if mem.isfile() and mem.name != "keyring.json":
                    m[mem.name] = hashlib.sha256(t.extractfile(mem).read()).hexdigest()
        out[n] = m
    return out

def run_cut_then_resume(A, raw, point, what, old_secret, local_view, run):

    import agecrypt as AC
    import pqupgrade
    from test_pq_upgrade import assert_all_on_new, assert_vault_on_new, photo_shas, restart_like
    old_id = AC.parse_identity(old_secret)
    shas = photo_shas(A)
    before = backup_members(A, raw, old_id)
    assert before
    new, _ = AC.generate_pq()
    hit = cut_at(raw, point, what)
    with pytest.raises(Boom):
        run(new)
    pqupgrade.HOOK[0] = None
    assert hit, f"{point} was never reached"
    restart_like()
    line = run(new)
    new_id = AC.parse_identity(new)
    store = local_view()
    assert_all_on_new(A, store, new_id, old_id)
    assert_vault_on_new(A, store, new, old_secret)
    assert photo_shas(A) == shas
    after = backup_members(A, raw, new_id)
    assert {n: after[n] for n in before} == before
    assert not [n for n in raw.names() if n.endswith(SPARE)], "a checked copy was left beside a file"
    con = A.connect()
    try:
        assert not con.execute("SELECT value FROM settings WHERE key='pq_swaps'").fetchone()
    finally:
        con.close()
    assert "kept as they were" not in line, line
    return line

def mirror_to_dir(raw, dest):

    dest = Path(dest)
    for n in raw.names():
        p = dest / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(raw.get(n))
    return dest

