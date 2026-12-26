import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_bugbash_restore import SETUP, _install, run

MORE = """
import json, tarfile, agecrypt as AC
from helpers import fresh_code
from vault import keys as VK, web as W
import pathlib
def put(name, body=b'x', kind=None, link=''):
    ti = tarfile.TarInfo(name); ti.mode = 0o600
    if kind: ti.type = kind; ti.linkname = link
    else: ti.size = len(body)
    return ti, (None if kind else io.BytesIO(body))
def sealed_tar(members):
    con = A.connect(); pub = VK.master_pub(con); con.close()
    t = io.BytesIO()
    with tarfile.open(fileobj=t, mode='w') as tf:
        for m in members: tf.addfile(*put(*m))
    return AC.encrypt(t.getvalue(), [AC.parse_recipient(pub)])
def stored(name):
    buf = io.BytesIO(); W.store_backends()[0].get_stream(name, buf); return buf.getvalue()
def folder():
    return {str(p.relative_to(D_)): p.read_bytes() for p in sorted(D_.rglob('*')) if p.is_file() and 'crm.db' not in p.name
            and not p.name.startswith('.')}
D_ = A.DB_PATH.parent
def check(**f):
    return c.post('/vault/restore', data=dict(go='check', secret=secret, **f), content_type='multipart/form-data', **ip)
def review():
    return text(c.get('/vault/restore?step=review', **ip))
def restore():
    return c.post('/vault/restore', data={'go': 'restore', 'password': TEST_PASSWORD, 'code': fresh_code(A)}, **ip)
"""

BAD = ["('faces/../storage.json', b'PLANTED')", "('faces/../../out.txt', b'PLANTED')", "('/faces/1.jpg', b'PLANTED')",
       "('storage.json', b'PLANTED')", "('deletions.restored.json', b'PLANTED')", "('faces/./1.jpg', b'PLANTED')",
       "('faces/x.jpg', b'', tarfile.SYMTYPE, '../keyring.json')", "('faces/x.jpg', b'', tarfile.LNKTYPE, 'keyring.json')",
       "('faces', b'PLANTED')", "('faces/2.jpg', b'PLANTED'), ('faces/2.jpg', b'PLANTED')"]

def test_c1_a_face_photos_file_with_any_other_name_is_refused_whole(tmp_path):
    data = _install(tmp_path)
    out = run(SETUP + MORE + """
sql("INSERT INTO households (name) VALUES ('Client A')")
name = BK.sealed_backup(str(A.DB_PATH), None, kind='manual')[0]
real, before = stored(name), folder()
for bad in [%s]:
    evil = sealed_tar([('faces/1.jpg', b'fine')] + list(bad))
    r = check(file=(io.BytesIO(real), 'backup.age'), faces=(io.BytesIO(evil), 'faces.age'))
    print('check', r.status_code, 'not a face photo' in text(r) or "isn't a face photo" in text(r) or "isn&#39;t a face photo" in text(r),
          'nothing left', not R.stage_dir().exists(), 'same', folder() == before)
print('outside', sorted(os.listdir(D_.parent)))
""" % ", ".join(f"[{b}]" for b in BAD), data)
    got = [ln for ln in out.splitlines() if ln.startswith("check")]
    assert len(got) == len(BAD) and set(got) == {"check 400 True nothing left True same True"}, out
    assert "out.txt" not in out and "outside ['data', 'vault']" in out, out

def test_c1_a_planted_neighbor_in_the_backup_folder_never_stops_or_changes_a_restore(tmp_path):

    from pathlib import Path
    data = _install(tmp_path / "a")
    out = run(SETUP + MORE + """
sql("INSERT INTO households (name) VALUES ('Client A')")
name = BK.sealed_backup(str(A.DB_PATH), None, kind='manual')[0]
root = pathlib.Path(W.store_backends()[0].root)
p = root / 'db' / ('ab' * 16 + '.age')
p.write_bytes(sealed_tar([('faces/1.jpg', b'x'), ('faces/../storage.json', b'PLANTED')]))
t = (root / name).stat().st_mtime_ns; os.utime(p, ns=(t, t + 1000))
print('NAME', name); print('SECRET', secret)
""", data)
    name, secret = re.search(r"NAME (\S+)", out).group(1), re.search(r"SECRET (\S+)", out).group(1)
    new = _install(tmp_path / "b")
    vault = tmp_path / "a" / "vault"
    out = run(f"""
import sys, re; sys.path.insert(0, 'tests')
from helpers import HttpsClient
import app as A, netsec, restore as R, datakey
A.app.test_client_class = HttpsClient; c = A.app.test_client()
ip = {{'environ_base': {{'REMOTE_ADDR': '127.0.0.1'}}}}
r = c.post('/setup/restore', data=dict(go='check', secret={secret!r}, folder={str(vault)!r}, source='folder:{name}', claim=netsec.claim_code()), **ip)
t = c.get('/setup/restore?step=review', **ip).get_data(as_text=True)
print('check', r.status_code, 'refused', 'restore-faces-refused' in t, 'stage', sorted(__import__('os').listdir(R.stage_dir())))
print('restore', c.post('/setup/restore', data=dict(go='restore'), **ip).status_code, datakey.exists())
""", new)
    assert "check 302 refused True stage ['crm.db', 'keyring.json', 'storage.json']" in out and "restore 200 True" in out, out
    assert (new / "storage.json").read_bytes()[:4] == b"LAE1" and not (Path(new) / "faces").exists()

def test_c1_a_real_faces_file_still_comes_back_and_leftovers_in_it_are_left_out(tmp_path):
    data = _install(tmp_path)
    out = run(SETUP + MORE + """
A.FACES.mkdir(exist_ok=True)
import datakey
for n in (1, 12): datakey.write_sealed(A.FACES / f'{n}.jpg', b'face %d' % n, f'face:{n}', label='faces')
(A.FACES / '1.jpg.tmp').write_bytes(b'half'); (A.FACES / '@eaDir').mkdir(); (A.FACES / '@eaDir' / 'index').write_bytes(b'nas')
name, fname = BK.sealed_backup(str(A.DB_PATH), str(A.FACES), kind='manual')
was = {p.name: p.read_bytes() for p in A.FACES.glob('*.jpg')}
print('check', check(source=name).status_code, 'come back' in review())
print('restore', restore().status_code, sorted(os.listdir(A.FACES)), {p.name: p.read_bytes() for p in A.FACES.glob('*.jpg')} == was)
""", data)
    assert "check 302 True" in out and "restore 200 ['1.jpg', '12.jpg'] True" in out, out

@pytest.mark.parametrize("bad", ["{'crm.db-wal': b'x'}", "{'../out.txt': b'x'}", "{'keyring.json/../../out.txt': b'x'}",
                                 "{'deletions.restored.json': b'[]'}"])
def test_c1_a_backup_with_another_name_in_it_is_refused_before_anything_is_written(tmp_path, bad):
    data = _install(tmp_path)
    out = run(SETUP + MORE + f"""
from vault import unpack
name = BK.sealed_backup(str(A.DB_PATH), None, kind='manual')[0]
t = io.BytesIO(AC.decrypt(stored(name), [VK.parse_secret(secret)])); both = []
with tarfile.open(fileobj=t) as tf:
    both = [(m.name, tf.extractfile(m).read()) for m in tf]
evil = sealed_tar(both + list({bad}.items()))
wrote = []
real = unpack.write_new
unpack.write_new = lambda *a: (wrote.append(a[0]), real(*a))
before = folder()
r = check(file=(io.BytesIO(evil), 'b.age'))
print('check', r.status_code, 'wrote', wrote, 'same', folder() == before, sorted(os.listdir(D_.parent)))
""", data)
    assert "check 400 wrote [] same True ['data', 'vault']" in out, out

def test_n3_no_plain_settings_on_disk_while_a_backup_is_made_checked_or_restored(tmp_path):

    data = _install(tmp_path)
    out = run(SETUP + MORE + """
import threading, tempfile
sql("INSERT INTO settings (key, value) VALUES ('business_name', 'Zebrafinch Studio') ON CONFLICT(key) DO UPDATE SET value=excluded.value")
tmp = pathlib.Path(tempfile.mkdtemp(dir=str(D_.parent))); tempfile.tempdir = str(tmp)
seen = set(); real = os.open; import builtins; bopen = builtins.open
def note(p, mode):
    if isinstance(p, (str, os.PathLike)) and os.path.basename(os.fspath(p)) in ('settings.json', 'backup.tar', 'sealed.out', 'faces.out') and mode: seen.add(os.path.basename(os.fspath(p)))
def o(p, flags, *a, **k): note(p, flags & (os.O_WRONLY | os.O_RDWR)); return real(p, flags, *a, **k)
def b(p, mode='r', *a, **k): note(p, 'w' in mode or 'x' in mode); return bopen(p, mode, *a, **k)
os.open = o; builtins.open = b
name = BK.sealed_backup(str(A.DB_PATH), None, kind='manual')[0]
print('backup', sorted(seen)); seen.clear()
print('opened', W.check_backup(A.connect, secret)[0][1], sorted(seen)); seen.clear()
print('check', check(source=name).status_code, sorted(seen), sorted(os.listdir(R.stage_dir())))
dest = str(D_.parent / 'cli'); BK.restore(name, secret, dest)
print('cli still has it', b'Zebrafinch' in bopen(dest + '/settings.json', 'rb').read())
""", data)
    assert "backup []" in out and "opened True []" in out and "check 302 [] ['crm.db', 'keyring.json', 'storage.json']" in out, out
    assert "cli still has it True" in out, out

def _archive(members):
    t = io.BytesIO()
    with tarfile.open(fileobj=t, mode="w") as tf:
        for name, body, *k in members:
            ti = tarfile.TarInfo(name)
            if k:
                ti.type, ti.linkname = k
            else:
                ti.size = len(body)
            tf.addfile(ti, None if k else io.BytesIO(body))
    t.seek(0)
    return t

@pytest.mark.parametrize("bad", [("shoot/../../out", b"x"), ("/shoot/a", b"x"), ("shoot/l", b"", tarfile.SYMTYPE, "/etc"),
                                 ("shoot/l", b"", tarfile.SYMTYPE, "../../up"), ("..", b"x"),
                                 ("shoot/l", b"", tarfile.LNKTYPE, "../x"), ("shoot/dev", b"", tarfile.CHRTYPE, "")])
def test_c1_a_session_archive_with_a_bad_name_leaves_nothing_behind(tmp_path, bad):
    from vault import unpack
    dest = tmp_path / "dest"; dest.mkdir()
    with pytest.raises(unpack.NotOurs, match="Nothing in it was used"):
        with unpack.tree(_archive([("shoot/a.nef", b"raw"), bad]), str(dest)):
            pass
    assert os.listdir(dest) == [] and os.listdir(tmp_path) == ["dest"]

def test_c1_nothing_is_written_through_a_link_an_archive_made(tmp_path):
    from vault import unpack
    dest = tmp_path / "dest"; dest.mkdir()
    with pytest.raises(unpack.NotOurs):
        with unpack.tree(_archive([("shoot/sub", b"", tarfile.SYMTYPE, "."), ("shoot/sub/a", b"x")]), str(dest)):
            pass
    assert os.listdir(dest) == []

def test_c1_two_archives_of_one_session_still_join_and_an_old_inside_link_still_opens(tmp_path):
    from vault import unpack
    dest = tmp_path / "dest"; dest.mkdir()
    for ms in ([("shoot/a.nef", b"1"), ("shoot/b.nef", b"old"), ("shoot/same.nef", b"", tarfile.SYMTYPE, "a.nef")],
               [("shoot/b.nef", b"new"), ("exports/c.jpg", b"3")]):
        with unpack.tree(_archive(ms), str(dest)):
            pass
    got = {str(p.relative_to(dest)): p.read_bytes() for p in dest.rglob("*") if p.is_file()}
    assert got == {"shoot/a.nef": b"1", "shoot/b.nef": b"new", "shoot/same.nef": b"1", "exports/c.jpg": b"3"}

def test_c2_a_backup_from_before_a_data_key_change_says_so_and_asks_for_it_again(tmp_path):
    data = _install(tmp_path)
    out = run(SETUP + MORE + """
import photostore, secrets as S_
sql("INSERT INTO households (id, name) VALUES (7, 'Client A')")
sql("INSERT INTO sessions (id, household_id, type, stage) VALUES (7, 7, 'family', 'booked')")
sql("INSERT INTO photo_files (id, session_id, kind, name, size, received, ct_len, records, fkey, state, created) VALUES (?, 7, 'raw', 'a.jpg', 5, 0, 0, 0, ?, 'partial', '')",
    (photostore.perennis.new_file_id(), os.urandom(32).hex()))
con = A.connect(); row = con.execute('SELECT * FROM photo_files').fetchone()
photostore.write_key(row, VK.master_pub(con), 'x'); photostore.append(con, row, 0, io.BytesIO(b'photo'), 5, VK.master_pub(con))
con.commit(); con.close()
name = BK.sealed_backup(str(A.DB_PATH), None, kind='manual')[0]
print('NAME', name); print('SECRET', secret); print('photos', len(sql("SELECT 1 FROM photo_files WHERE state='done'")))
check(source=name); print('same key says nothing', 'restore-other-key' not in c.get('/vault/restore?step=review', **ip).get_data(as_text=True))
""", data)
    assert "same key says nothing True" in out and "photos 1" in out, out
    name, secret = re.search(r"NAME (\S+)", out).group(1), re.search(r"SECRET (\S+)", out).group(1)
    ROT = """
import sys; sys.path.insert(0, 'tests')
from helpers import TEST_PASSWORD
import datakey, rotate
rotate.rotate(datakey.unwrap_password(TEST_PASSWORD), TEST_PASSWORD)
print('key', datakey.unwrap_password(TEST_PASSWORD).hex())
"""
    AGAIN = f"""
import sys, re, os, io; sys.path.insert(0, 'tests')
from helpers import TEST_PASSWORD, signed_in_client, fresh_code
import app as A, datakey, restore as R, photostore
datakey.set_unlocked(datakey.unwrap_password(TEST_PASSWORD)); A.on_unlock()
c = signed_in_client(A); ip = {{'environ_base': {{'REMOTE_ADDR': '127.0.0.1'}}}}
def due():
    con = A.connect(); r = dict(con.execute("SELECT key, value FROM settings WHERE key LIKE 'rotate_%'").fetchall()); con.close(); return r
def opens():
    con = A.connect(); row = con.execute('SELECT * FROM photo_files').fetchone(); con.close(); b = io.BytesIO()
    try: photostore.read_plain(row, b)
    except Exception as e: return type(e).__name__
    return b.getvalue()
def sec(): return c.get('/account/security', **ip).get_data(as_text=True)
"""
    first = run(ROT, data)
    out = run(AGAIN + f"""
print('check', c.post('/vault/restore', data=dict(go='check', source={name!r}, secret={secret!r}), **ip).status_code)
t = c.get('/vault/restore?step=review', **ip).get_data(as_text=True)
print('says', 'restore-other-key' in t, 'data key was changed after this backup' in t, 'restore-relink' in t, '1 uploaded photo got a new key' in ' '.join(t.split()))
print('restore', c.post('/vault/restore', data=dict(go='restore', password=TEST_PASSWORD, code=fresh_code(A)), **ip).status_code)
datakey.set_unlocked(datakey.unwrap_password(TEST_PASSWORD)); A.on_unlock()
print('due', sorted(due()), due().get('rotate_why')); print('opens', opens())
c = signed_in_client(A)
from flask import url_for
with A.app.test_request_context(): u = url_for('security')
t = c.get(u, **ip).get_data(as_text=True)
print('steps', 'rotate-restored' in t, t.find('relink-photos') < t.find('vault.cli rotate') and 'relink-photos' in t)
""", data)
    assert "check 302" in out and "says True True True True" in out and "restore 200" in out, out
    assert "due ['rotate_due', 'rotate_why'] restore" in out and "steps True True" in out, out

    env = dict(os.environ, CRM_TESTING="1", CRM_DB=str(data / "crm.db"), CRM_STORAGE_CFG=str(data / "storage.json"),
               CRM_PHOTOS_ROOT=str(data.parent / "photos"), CRM_GALLERY_ROOT=str(data / "galleries"), CRM_GALLERY_SYNC="0")
    r = subprocess.run([sys.executable, "-c", "import getpass, sys\ngetpass.getpass = lambda *a: %r\nfrom vault import cli\n"
                        "cli.main(['relink-photos'])" % secret], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert "1 photo key(s) restored" in r.stdout, r.stdout + r.stderr
    second = run(ROT, data)
    assert second != first
    out = run(AGAIN + "print('due', due(), 'opens', opens())", data)
    assert "due {} opens b'photo'" in out, out

def test_c3_a_file_found_in_the_backup_folder_is_never_called_one_the_app_made(tmp_path):
    data = _install(tmp_path)
    out = run(SETUP + MORE + """
import shutil, contextlib
sql("INSERT INTO households (name) VALUES ('Client A')")
old = BK.sealed_backup(str(A.DB_PATH), None, kind='manual')[0]
root = W.store_backends()[0].root; planted = 'db/' + 'ab' * 16 + '.age'
shutil.copy(os.path.join(root, old), os.path.join(root, planted))
BK.sealed_backup(str(A.DB_PATH), None, kind='db')
print('record', sql("SELECT kind FROM vault_objects WHERE name=?", (planted,)))
def page(src):
    check(source=src); t = c.get('/vault/restore?step=review', **ip).get_data(as_text=True)
    return 'restore-checked' in t, 'restore-unchecked' in t, 'the file the app made' in t
print('found', page(planted)); print('own', page(old))
from vault import cli
cli.getpass.getpass = lambda *a: secret
for n, d in ((planted, 'x1'), (old, 'x2')):
    b = io.StringIO()
    with contextlib.redirect_stdout(b): cli.main(['restore', n, str(D_.parent / d)])
    print('cli', d, 'Not checked' in b.getvalue())
datakey.mark_ready()                      # the command line ran in this process, and unlocks without it
print('check', check(source=old).status_code); r = restore(); print('restore', r.status_code, text(r)[-400:] if r.status_code != 200 else '')
datakey.set_unlocked(datakey.unwrap_password(TEST_PASSWORD)); A.on_unlock()
c = signed_in_client(A)
print('aside', page('aside:' + R.set_aside_copies()[0]['stamp']), 'restore-from-aside' in c.get('/vault/restore?step=review', **ip).get_data(as_text=True))
""", data)
    assert "record [('found',)]" in out and "found (False, True, False)" in out and "own (True, False, True)" in out, out
    assert "cli x1 True" in out and "cli x2 False" in out and "aside (False, False, False) True" in out, out

KILL = SETUP + MORE + """
import signal, shutil, restoreswap as RS, restore, time
A.FACES.mkdir(exist_ok=True)
FACES_IN = %(faces_in)r
datakey.write_sealed(A.FACES / '1.jpg', b'old face', 'face:1', label='faces')
sql("INSERT INTO households (name) VALUES ('Client A')")
name = BK.sealed_backup(str(A.DB_PATH), str(A.FACES) if FACES_IN else None, kind='manual')[0]
sql("INSERT INTO households (name) VALUES ('Client B')")
datakey.write_sealed(A.FACES / '1.jpg', b'new face', 'face:1', label='faces')
print('check', check(source=name).status_code)
p = next(iter(R.PENDING.values())); tok = next(iter(R.PENDING)); key = datakey.dk()
base = D_.parent / 'base'
con = A.connect(); con.execute('PRAGMA wal_checkpoint(TRUNCATE)'); con.close()
shutil.copytree(D_, base, symlinks=True)
FILES = {restore.__file__, RS.__file__}
def attempt(n, body):
    'body() in a child that is killed (SIGKILL) at the nth line it runs in restore.py or restoreswap.py; True when killed'
    pid = os.fork()
    if pid == 0:
        try:
            seen = [0]
            def tr(fr, ev, arg):
                if fr.f_code.co_filename not in FILES: return None
                if ev == 'line':
                    seen[0] += 1
                    if seen[0] == n: os.kill(os.getpid(), signal.SIGKILL)
                return tr
            sys.settrace(tr)
            body()
        finally:
            sys.settrace(None); os._exit(0)
    _, st = os.waitpid(pid, 0)
    return os.WIFSIGNALED(st)
def reset():
    for e in os.listdir(D_):
        q = D_ / e
        shutil.rmtree(q) if q.is_dir() and not q.is_symlink() else q.unlink()
    for e in os.listdir(base):
        q = base / e
        shutil.copytree(q, D_ / e, symlinks=True) if q.is_dir() else shutil.copy2(q, D_ / e)
KEYS = {}
def opens(ring):
    'the key the password opens this keyring to (about a second: once for each keyring)'
    b = ring.read_bytes()
    if b not in KEYS: KEYS[b] = datakey.unwrap_password(TEST_PASSWORD, ring)
    return KEYS[b]
def studio():
    'which studio is in place: its clients and its face photo, opened with the password'
    k = opens(datakey.KEYRING) if datakey.exists() else None
    if not k: return 'NONE'
    if not A.DB_PATH.exists(): return 'NO DATABASE'
    import db
    con = db.connect(A.DB_PATH, key=k)
    try: who = [r[0] for r in con.execute('SELECT name FROM households ORDER BY id')]; ok = con.execute('PRAGMA integrity_check').fetchone()[0]
    finally: con.close()
    cfg = datakey.open_bytes((D_ / 'storage.json').read_bytes(), 'storage', label='storage', key=k)
    return who, datakey.open_bytes((A.FACES / '1.jpg').read_bytes(), 'face:1', label='faces', key=k), ok, bool(cfg)
OLD = (['Client A', 'Client B'], b'new face', 'ok', True)
NEW = (['Client A'], b'old face' if FACES_IN else b'new face', 'ok', True)
def aside_ok():
    'when restored, the data from before is whole in set-aside'
    import db
    a = sorted((D_ / 'set-aside').iterdir()); assert len(a) == 1, a
    con = db.connect(a[0] / 'crm.db', key=opens(a[0] / 'keyring.json'))
    who = [r[0] for r in con.execute('SELECT name FROM households ORDER BY id')]; con.close()
    return who == OLD[0] and (a[0] / 'faces' / '1.jpg').exists() and (a[0] / 'README.txt').exists() and len(R.set_aside_copies()) == 1
def restore_now():
    R.apply(tok, A.connect, lambda: None)
"""

@pytest.mark.parametrize("faces_in", [True, False])
def test_c4_killed_at_every_line_the_next_start_is_whole(tmp_path, faces_in):

    data = _install(tmp_path)
    out = run(KILL % dict(faces_in=faces_in) + """
def after(tag):
    did = RS.recover(); s = studio(); left = [f for f in os.listdir(D_) if f.startswith('restore')]
    good = (s == NEW and aside_ok() and did in ('finished', '')) or (s == OLD and did in ('', 'undone'))
    if not good or left: print('BAD', tag, did, s, left, sorted(os.listdir(D_)))
    if s == OLD:
        con = A.connect(); n = con.execute("SELECT COUNT(*) FROM audit WHERE action LIKE 'Restored the backup%'").fetchone()[0]; con.close()
        if n: print('BAD history', tag)
    return 'new' if s == NEW else 'old'
n, got = 1, []
while True:
    reset()
    if not attempt(n, restore_now): break
    got.append(after(n)); n += 1
print('steps', n - 1, 'old first, then new', got == sorted(got, reverse=True), got.count('old') > 0, got.count('new') > 0)
# the finishing at the next start, itself killed at every line
def cut():
    'a swap with only its first two renames done'
    reset(); real, k = RS._move, [0]
    def body():
        def mv(a, b):
            k[0] += 1
            if k[0] == 4: os.kill(os.getpid(), signal.SIGKILL)
            real(a, b)
        RS._move = mv; restore_now()
    assert attempt(0, body)
m = 1
while True:
    cut()
    if not attempt(m, RS.recover): break
    if after(('finish', m)) != 'new': print('BAD finish', m)
    m += 1
print('finish steps', m - 1)
# a swap that fails (an error, not a kill) is taken back, and that too is killed at every line
def failing():
    real, k = RS._move, [0]
    def mv(a, b):
        k[0] += 1
        if k[0] == 7: raise OSError('no')
        real(a, b)
    RS._move = mv
    try: restore_now()
    except OSError: pass
reset(); assert not attempt(0, failing); print('taken back', studio() == OLD, os.path.exists(D_ / RS.MARK), os.path.exists(D_ / 'set-aside') and os.listdir(D_ / 'set-aside'))
seen_ = set(); j = 1
while True:
    reset()
    if not attempt(j, failing): break
    seen_.add(after(('back', j))); j += 1
print('back steps', j - 1, sorted(seen_))
""", data)
    assert "BAD" not in out, out
    m = re.search(r"steps (\d+) old first, then new True True True", out)
    assert m and int(m.group(1)) > 100 and int(re.search(r"finish steps (\d+)", out).group(1)) > 20, out
    assert "taken back True False" in out and int(re.search(r"back steps (\d+)", out).group(1)) > 100, out

NEXT = """
import sys, re, os; sys.path.insert(0, 'tests')
from helpers import TEST_PASSWORD, HttpsClient
import app as A, datakey
A.app.test_client_class = HttpsClient; c = A.app.test_client(); ip = {'environ_base': {'REMOTE_ADDR': '127.0.0.1'}}
print('GET /', c.get('/', **ip).headers.get('Location'))
t = c.get('/login', **ip).get_data(as_text=True); print('said', 'restore-said' in t)
import db
con = db.connect(A.DB_PATH, key=datakey.unwrap_password(TEST_PASSWORD)); email, totp = con.execute('SELECT email, totp_secret FROM users').fetchone(); con.execute('UPDATE users SET totp_last=0'); con.commit(); con.close()
r = c.post('/login', data={'email': email, 'password': TEST_PASSWORD}, **ip); print('login', r.status_code, r.headers.get('Location'))
r = c.post(r.headers['Location'], data={'code': __import__('auth').totp(totp)}, **ip); print('2fa', r.status_code, r.headers.get('Location'))
print('home', c.get('/clients', **ip).status_code, 'Client A' in c.get('/clients', **ip).get_data(as_text=True))
print('files', sorted(f for f in os.listdir(A.DB_PATH.parent) if f.startswith('restore')))
"""

@pytest.mark.parametrize("at", [1, 2, 4, 6, 8, 10])
def test_c4_after_a_kill_at_a_rename_the_owner_signs_in(tmp_path, at):

    data = _install(tmp_path)
    run(KILL % dict(faces_in=True) + f"""
def body():
    real, k = os.replace, [0]
    def rep(a, b):
        k[0] += 1
        if k[0] == {at}: os.kill(os.getpid(), signal.SIGKILL)
        return real(a, b)
    os.replace = rep; restore_now()
reset(); assert attempt(0, body)
""", data)
    shutil.rmtree(data.parent / "base")
    out = run(NEXT, data)
    assert "/setup" not in out and "GET / /login" in out and "2fa 302" in out and "home 200 True" in out, out
    assert "files []" in out and ("said True" in out) == (at > 1), out

def test_c4_a_new_installs_restore_killed_part_way_is_finished(tmp_path):
    data = _install(tmp_path / "a")
    out = run(SETUP + """
sql("INSERT INTO households (name) VALUES ('Client A')")
print('NAME', BK.sealed_backup(str(A.DB_PATH), None, kind='manual')[0]); print('SECRET', secret)
""", data)
    name, secret = re.search(r"NAME (\S+)", out).group(1), re.search(r"SECRET (\S+)", out).group(1)
    for at in (2, 4):
        new = _install(tmp_path / f"b{at}")
        env = dict(os.environ, CRM_TESTING="1", CRM_DB=str(new / "crm.db"), CRM_STORAGE_CFG=str(new / "storage.json"),
                   CRM_PHOTOS_ROOT=str(new.parent / "photos"), CRM_GALLERY_ROOT=str(new / "galleries"), CRM_GALLERY_SYNC="0")
        r = subprocess.run([sys.executable, "-c", f"""
import sys, os, signal; sys.path.insert(0, 'tests')
from helpers import HttpsClient
import app as A, netsec
A.app.test_client_class = HttpsClient; c = A.app.test_client(); ip = {{'environ_base': {{'REMOTE_ADDR': '127.0.0.1'}}}}
c.post('/setup/restore', data=dict(go='check', secret={secret!r}, folder={str(tmp_path / 'a' / 'vault')!r}, source='folder:{name}', claim=netsec.claim_code()), **ip)
real, k = os.replace, [0]
def rep(a, b):
    k[0] += 1
    if k[0] == {at}: os.kill(os.getpid(), signal.SIGKILL)
    return real(a, b)
os.replace = rep
c.post('/setup/restore', data=dict(go='restore'), **ip)
"""], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        assert r.returncode == -9, r.stderr[-2000:]
        out = run(NEXT, new)
        assert "GET / /login" in out and "said True" in out and "2fa 302" in out and "home 200 True" in out, out
        assert not (new / "SETUP-CODE.txt").exists()

def test_c4_missing_files_stop_the_start_with_words_and_touch_nothing(tmp_path):
    data = _install(tmp_path)
    run(SETUP + "", data)
    (data / "restore.pending").write_text(json.dumps(dict(v=1, stamp="2026-12-22-101010", out=["keyring.json", "crm.db"],
                                                          back=False, **{"in": ["crm.db", "keyring.json"]})))
    os.rename(data / "crm.db", data / "elsewhere.db")
    env = dict(os.environ, CRM_TESTING="1", CRM_DB=str(data / "crm.db"), CRM_STORAGE_CFG=str(data / "storage.json"))
    r = subprocess.run([sys.executable, "-c", "import app"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 1 and "A restore was cut off and can't be finished here" in r.stderr and "Traceback" not in r.stderr
    assert (data / "keyring.json").exists() and (data / "restore.pending").exists() and (data / "elsewhere.db").exists()

KEYED = """
import json, plugin_license as PL, studiokey as SK
def key():
    c_ = A.connect(); k = SK.db_access(c_)[0](SK.CURRENT); c_.close(); return k
def make_key():
    c_ = A.connect(); SK.current_pem(*SK.db_access(c_)); c_.close()
"""

@pytest.mark.parametrize("how", ["source=name", "file=(io.BytesIO(stored(name)), 'b.age')"], ids=["list", "file"])
def test_s11_a_backup_from_before_the_studio_key_keeps_the_key_and_its_licenses(tmp_path, how):
    out = run(SETUP + MORE + KEYED + """
name = BK.sealed_backup(str(A.DB_PATH), None, kind='manual')[0]
print('none yet', key() == '')
make_key(); was = key()
sql("INSERT INTO settings (key, value) VALUES ('plugin_license_esign', '[{\\"kind\\": \\"paid\\"}]')")
sql("INSERT INTO plugin_uses (plugin, key, at) VALUES ('esign', 'agreement:1', 'x')")
sql("INSERT INTO settings (key, value) VALUES ('later_setting', 'x')")
print('check', check(HOW).status_code)
import datakey, db; dk_ = datakey.dk()
print('restore', restore().status_code)
c_ = db.connect(A.DB_PATH, key=dk_)                     # the studio is locked after a restore: read with its own key
print('same key', SK.db_access(c_)[0](SK.CURRENT) == was != '', 'license', c_.execute("SELECT value FROM settings WHERE key='plugin_license_esign'").fetchone()[0],
      'uses', c_.execute("SELECT COUNT(*) FROM plugin_uses").fetchone()[0],
      'the rest is the backup', c_.execute("SELECT COUNT(*) FROM settings WHERE key='later_setting'").fetchone()[0])
""".replace("HOW", how), _install(tmp_path))
    assert "none yet True" in out and "check 302" in out and "restore 200" in out, out
    assert """same key True license [{"kind": "paid"}] uses 1 the rest is the backup 0""" in out, out

def test_s11_a_file_the_studio_has_no_record_of_gets_no_key(tmp_path):

    out = run(SETUP + MORE + KEYED + """
name = BK.sealed_backup(str(A.DB_PATH), None, kind='manual')[0]
data = stored(name)
make_key()
sql("UPDATE vault_objects SET kind='found'")
print('check', check(file=(io.BytesIO(data), 'b.age')).status_code)
import datakey, db; dk_ = datakey.dk()
print('restore', restore().status_code)
print('no key', SK.db_access(db.connect(A.DB_PATH, key=dk_))[0](SK.CURRENT) == '')
""", _install(tmp_path))
    assert "check 302" in out and "restore 200" in out and "no key True" in out, out

def test_s11_a_key_in_the_backup_is_never_replaced():
    import sqlite3

    import restore as R
    import studiokey as SK

    def db(key, uses=True, lic='[{"kind": "trial"}, {"kind": "paid"}]'):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
        if uses:
            con.execute("CREATE TABLE plugin_uses (plugin TEXT, key TEXT, at TEXT, PRIMARY KEY (plugin, key))")
        if key:
            con.executemany("INSERT INTO settings VALUES (?,?)", [(SK.CURRENT, key), ("plugin_license_esign", lic)])
        return con

    def rows(con):
        return dict(con.execute("SELECT key, value FROM settings").fetchall())
    theirs = db("THEN", lic="[]")
    assert R._carry_studio_key(theirs, R._studio_key_of(db("NOW"))) is False
    assert rows(theirs) == {SK.CURRENT: "THEN", "plugin_license_esign": "[]"}
    assert R._studio_key_of(db("")) is None and R._carry_studio_key(db(""), None) is False
    older = db("", uses=False)
    assert R._carry_studio_key(older, R._studio_key_of(db("NOW"))) is True
    assert rows(older) == {SK.CURRENT: "NOW", "plugin_license_esign": '[{"kind": "paid"}]'}

def test_s12_the_review_counts_what_was_signed_since_and_names_the_links(tmp_path):
    out = run(SETUP + MORE + """
sql("INSERT INTO households (id, name) VALUES (1, 'Client A')")
sql("INSERT INTO sessions (id, household_id, type) VALUES (1, 1, 'family')")
sql("INSERT INTO documents (id, session_id, kind) VALUES (1, 1, 'agreement')")
name = BK.sealed_backup(str(A.DB_PATH), None, kind='manual')[0]
check(source=name); print('quiet', 'restore-new-signed' not in review())
sql("INSERT INTO signed_copies (document_id, plugin, label, name, data, kept) VALUES (1, 'esign', 'x', 'a.zip', x'00', 'now')")
check(source=name); print('signed', '1 document was signed online after this backup.' in review(), 'Signing links' in review())
sql("INSERT INTO link_owners (link_id, plugin, created) VALUES ('a-b', 'esign', 'now')")
check(source=name); print('links', 'Signing links shared after this backup stay online' in review())
""", _install(tmp_path))
    assert "quiet True" in out and "signed True False" in out and "links True" in out, out

