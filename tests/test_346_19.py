import base64
import hashlib
import io
import json
import re
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import agecrypt as AC

FIX = ROOT / "tests" / "fixtures" / "age-classic"
MAN = json.loads((FIX / "manifest.json").read_text())
RELEASES = sorted(MAN["releases"], key=lambda v: tuple(int(x) for x in v.split(".")))
CHANGELOG = (ROOT / "CHANGELOG.md").read_text()

@pytest.fixture(autouse=True)
def _no_floor():
    AC.set_floor(lambda: False)
    yield
    try:
        import datakey
        AC.set_floor(datakey._floor)
    except Exception:
        AC.set_floor(lambda: False)

def _sha(b):
    return hashlib.sha256(b).hexdigest()

def test_every_release_has_its_classic_files():
    released = set(re.findall(r"^## (\d+\.\d+\.\d+) \(\d{4}-\d{2}-\d{2}\)", CHANGELOG, re.M))
    current = (ROOT / "VERSION").read_text().strip()
    missing = sorted(v for v in released if v != current and v not in MAN["releases"]
                     and tuple(int(x) for x in v.split(".")) <= (1, 8, 2))
    assert not missing and RELEASES[0] == "1.0.0" and "1.8.2" in RELEASES
    for v in RELEASES:
        r = MAN["releases"][v]
        for name, sha in r["files"].items():
            assert _sha((FIX / v / name).read_bytes()) == sha, (v, name)
            assert AC.kind_of((FIX / v / name).read_bytes()) == "x25519", (v, name)

def test_every_release_wrote_classic_files_only_through_these_calls():

    ok = re.compile(r"pyrage\.encrypt(_io)?\(|passphrase\.encrypt\(")
    for v in RELEASES:
        calls = MAN["releases"][v]["pyrage_writes"]
        assert calls and all(ok.search(c) for c in calls), (v, calls)

@pytest.mark.parametrize("version", RELEASES)
def test_a_release_s_session_key_backup_and_archive_open(version, tmp_path):
    r = MAN["releases"][version]
    master = AC.parse_identity(MAN["master_secret"])
    assert master.public() == MAN["master_pub"]

    sess = AC.parse_identity(AC.decrypt((FIX / version / "wrap.age").read_bytes(), [master]).decode())
    assert sess.kind == "x25519" and sess.public() == r["session_pub"]

    from vault import backends, keys, seal
    bk = backends.LocalBackend(str(FIX / version), read_only=True)
    out = tmp_path / "backup.tar"
    seal.open_file("backup.age", MAN["master_secret"], bk, str(out), expected_sha=r["files"]["backup.age"])
    plain = out.read_bytes()
    assert len(plain) == r["backup"]["plain_len"] and _sha(plain) == r["backup"]["plain_sha256"]
    with tarfile.open(out) as tf:
        assert sorted(tf.getnames()) == ["data", "data/crm.db", "data/keyring.json"]

    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    keys.init(con)
    con.execute("INSERT INTO vault_keys (session_id, pub, wrapped) VALUES (7, ?, ?)",
                (r["session_pub"], base64.b64encode((FIX / version / "wrap.age").read_bytes()).decode()))
    con.execute("INSERT INTO vault_objects (session_id, kind, name, backend) VALUES (7, 'session', 'archive.age', 'local')")
    dest = tmp_path / "reprint"
    seal.open_session(con, 7, MAN["master_secret"], bk, str(dest))
    assert (dest / "data" / "crm.db").read_bytes() == bytes((i * 7) % 256 for i in range(3000))

    whole = AC.decrypt((FIX / version / "archive.age").read_bytes(), [sess])
    assert _sha(whole) == r["archive"]["plain_sha256"]

@pytest.mark.parametrize("version", [v for v in RELEASES if "chunk-0.age" in MAN["releases"][v]["files"]])
def test_stream_edges_from_old_releases_open(version):
    master = AC.parse_identity(MAN["master_secret"])
    for size in (0, 131072, 131073):
        blob = (FIX / version / f"chunk-{size}.age").read_bytes()
        want = MAN["releases"][version][f"chunk-{size}"]
        got = AC.decrypt(blob, [master])
        assert len(got) == size == want["plain_len"] and _sha(got) == want["plain_sha256"]
        out = io.BytesIO()
        AC.decrypt_io(io.BytesIO(blob), out, [master])
        assert out.getvalue() == got

def _studio_classic_files():

    out = []
    for d in sorted((ROOT / "tests" / "fixtures").glob("db-*")):
        ring = d / "keyring.json"
        if ring.exists():
            blob = base64.b64decode(json.loads(ring.read_text())["master"])
            if AC.kind_of(blob) == "x25519":
                out.append((f"{d.name}/keyring.json", blob))
        for p in sorted(d.rglob("*.key")):
            blob = p.read_bytes()
            if AC.kind_of(blob) == "x25519":
                out.append((str(p.relative_to(d.parent)), blob))
    return out

def test_classic_files_in_every_older_studio_fixture_are_read_by_the_age_program():
    files = _studio_classic_files()
    assert len(files) >= 40 and any(n.startswith("db-1.0.0/") for n, _ in files)
    other, _ = AC.generate_classic()
    for name, blob in files:
        with pytest.raises(AC.DecryptError) as e:
            AC.decrypt(blob, [other])
        assert e.value.wrong_key, (name, str(e.value))

def test_a_damaged_old_backup_is_damage_not_a_wrong_key():
    blob = (FIX / "1.0.0" / "chunk-131073.age").read_bytes()
    master = AC.parse_identity(MAN["master_secret"])
    for bad in (blob[:-10], blob[:len(blob) // 2], blob[:-1] + bytes([blob[-1] ^ 1])):
        with pytest.raises(AC.DecryptError) as e:
            AC.decrypt(bad, [master])
        assert not e.value.wrong_key
        with pytest.raises(AC.DecryptError):
            AC.decrypt_io(io.BytesIO(bad), io.BytesIO(), [master])
    with pytest.raises(AC.DecryptError) as e:
        AC.decrypt(blob, [AC.generate_classic()[0]])
    assert e.value.wrong_key

def test_classic_keys_and_files_never_touch_pyrage(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyrage", None)
    s, p = AC.generate_classic()
    i = AC.parse_identity(s)
    assert i.kind == "x25519" and i.public() == p and AC.parse_recipient(p).kind == "x25519"
    ct = AC.encrypt(b"old kind", [p])
    assert AC.kind_of(ct) == "x25519" and AC.decrypt(ct, [i]) == b"old kind"
    out = io.BytesIO()
    AC.encrypt_io(io.BytesIO(b"x" * 200000), out, [p])
    back = io.BytesIO()
    AC.decrypt_io(io.BytesIO(out.getvalue()), back, [s])
    assert back.getvalue() == b"x" * 200000
    assert AC.decrypt((FIX / "1.4.0" / "wrap.age").read_bytes(), [MAN["master_secret"]]).startswith(b"AGE-SECRET-KEY-1")

def test_pyrage_is_left_with_the_password_wrap_only():
    import ast
    tree = ast.parse((ROOT / "agecrypt.py").read_text())
    uses = [f"from {n.module} import " + ", ".join(a.name for a in n.names) for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "pyrage"]
    uses += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names if a.name.split(".")[0] == "pyrage"]
    assert uses == ["from pyrage import passphrase", "from pyrage import passphrase"], uses
    s = "a password"
    assert AC.passphrase_decrypt(AC.passphrase_encrypt(b"k", s), s) == b"k"

def test_key_text_is_checked_as_pyrage_checked_it():
    from pyrage import x25519
    for _ in range(50):
        i = x25519.Identity.generate()
        assert AC.parse_identity(str(i)).secret == str(i)
        assert AC.parse_recipient(str(i.to_public())).text == str(i.to_public())
    s, p = str(i), str(i.to_public())
    assert AC.parse_identity(s).public() == p
    flip = {"q": "p", "Q": "P"}
    for bad in (s[:-1] + flip.get(s[-1], "Q"), s[:-2], s + "Q", "AGE-SECRET-KEY-1", s[:20] + s[20:].lower()):
        with pytest.raises(AC.AgeError):
            AC.parse_identity(bad)
    for bad in (p[:-1] + ("q" if p[-1] != "q" else "p"), p[:-3], p.upper()[:10] + p[10:], "age1"):
        with pytest.raises(AC.AgeError):
            AC.parse_recipient(bad)
    assert AC.parse_recipient(p.upper()).text == p

def test_classic_files_written_now_still_open_in_pyrage():

    import pyrage
    from pyrage import x25519
    s, p = AC.generate_classic()
    for data in (b"", b"small", bytes(range(256)) * 600):
        assert pyrage.decrypt(AC.encrypt(data, [p]), [x25519.Identity.from_str(s)]) == data

def test_a_classic_secret_reaches_the_age_program_only_through_a_pipe(monkeypatch):
    s, p = AC.generate_classic()
    seen = []
    real_run, real_popen = subprocess.run, subprocess.Popen

    def run(args, *a, **kw):
        seen.append((list(args), dict(kw.get("env") or {})))
        return real_run(args, *a, **kw)

    def popen(args, *a, **kw):
        seen.append((list(args), dict(kw.get("env") or {})))
        return real_popen(args, *a, **kw)
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "Popen", popen)
    ident = AC.parse_identity(s)
    ident.public()
    ct = AC.encrypt(b"x", [p])
    AC.decrypt(ct, [ident])
    AC.decrypt_io(io.BytesIO(ct), io.BytesIO(), [ident])
    assert len(seen) >= 3
    for args, env in seen:
        assert s not in " ".join(args) and s not in json.dumps(env) and "AGE_PASSPHRASE" not in json.dumps(env)

