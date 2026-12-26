import base64
import hashlib
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import agecrypt as AC

@pytest.fixture(autouse=True)
def _no_floor():
    AC.set_floor(lambda: False)
    yield
    AC.set_floor(lambda: False)
    try:
        import datakey
        AC.set_floor(datakey._floor)
    except Exception:
        pass

def test_post_quantum_keys_round_trip():
    s, p = AC.generate_pq()
    assert s.startswith("AGE-SECRET-KEY-PQ-1") and len(s) == 77
    assert p.startswith("age1pq1") and len(p) == 1959
    i = AC.parse_identity(s)
    assert i.public() == p and "AGE-SECRET" not in repr(i) and "AGE-SECRET" not in str(i)
    for data in (b"", b"x", os.urandom(70000)):
        ct = AC.encrypt(data, [p])
        assert AC.kind_of(ct) == "pq" and AC.stanza_types(ct) == ["mlkem768x25519"]
        assert AC.decrypt(ct, [i]) == data

def test_classic_keys_still_read_and_write_before_the_upgrade():
    s, p = AC.generate_classic()
    ct = AC.encrypt(b"old", [p])
    assert AC.kind_of(ct) == "x25519"
    assert AC.decrypt(ct, [s]) == b"old"
    pq, _ = AC.generate_pq()
    assert AC.decrypt(ct, [pq, s]) == b"old"

def test_streams_both_kinds():
    big = os.urandom(5 << 20) + b"tail"
    for s, p in (AC.generate_pq(), AC.generate_classic()):
        out = io.BytesIO()
        AC.encrypt_io(io.BytesIO(big), out, [p])
        back = io.BytesIO()
        AC.decrypt_io(io.BytesIO(out.getvalue()), back, [s])
        assert back.getvalue() == big

def test_one_kind_per_file():
    _, p = AC.generate_pq()
    _, c = AC.generate_classic()
    with pytest.raises(AC.AgeError, match="one kind of key only"):
        AC.encrypt(b"x", [p, c])
    with pytest.raises(AC.AgeError):
        AC.encrypt_io(io.BytesIO(b"x"), io.BytesIO(), [c, p])

def test_the_floor_refuses_classic_writes_only():
    s, p = AC.generate_pq()
    cs, c = AC.generate_classic()
    old = AC.encrypt(b"before", [c])
    AC.set_floor(lambda: True)
    with pytest.raises(AC.ClassicalRefused):
        AC.encrypt(b"x", [c])
    with pytest.raises(AC.ClassicalRefused):
        AC.encrypt_io(io.BytesIO(b"x"), io.BytesIO(), [c])
    assert AC.decrypt(old, [cs]) == b"before"
    assert AC.decrypt(AC.encrypt(b"y", [p]), [s]) == b"y"

def test_wrong_keys_and_damage_fail_loudly():
    s, p = AC.generate_pq()
    other, _ = AC.generate_pq()
    ct = AC.encrypt(b"secret", [p])
    with pytest.raises(AC.DecryptError):
        AC.decrypt(ct, [other])
    cs, _ = AC.generate_classic()
    with pytest.raises(AC.DecryptError, match="other kind"):
        AC.decrypt(ct, [cs])
    bad = bytearray(ct); bad[-5] ^= 1
    with pytest.raises(AC.DecryptError):
        AC.decrypt(bytes(bad), [s])
    with pytest.raises(AC.DecryptError):
        AC.decrypt(b"not age at all", [s])
    with pytest.raises(AC.DecryptError):
        AC.decrypt(ct[:200], [s])

    typo = s[:-1] + ("Q" if s[-1] != "Q" else "P")
    assert typo != s
    for junk in ("", "AGE-SECRET-KEY-PQ-1QQQ", "AGE-SECRET-KEY-PQ-1" + "Q" * 58, "AGE-SECRET-KEY-1" + "Q" * 58, typo):
        with pytest.raises(ValueError):
            AC.parse_identity(junk)
    with pytest.raises(ValueError):
        AC.check_recipient(p[:-3] + ("qqq" if p[-3:] != "qqq" else "ppp"))
    with pytest.raises(ValueError):
        AC.parse_recipient("age1nope")

def test_the_secret_never_reaches_a_command_line(monkeypatch):
    s, p = AC.generate_pq()
    seen = []
    real_run, real_popen = subprocess.run, subprocess.Popen

    def run(args, *a, **kw):
        seen.append(" ".join(args))
        return real_run(args, *a, **kw)

    class Popen(real_popen):
        def __init__(self, args, *a, **kw):
            seen.append(" ".join(args))
            super().__init__(args, *a, **kw)
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "Popen", Popen)
    ct = AC.encrypt(b"x", [p])
    AC.decrypt(ct, [s])
    AC.decrypt_io(io.BytesIO(ct), io.BytesIO(), [s])
    AC.parse_identity(s).public()
    assert seen and all(s not in a and "AGE-SECRET" not in a for a in seen)
    assert any("-i /dev/fd/" in a for a in seen)

def test_only_the_pinned_program_is_used(tmp_path):
    d = AC.bin_dir()
    pins = AC.PINS[AC.arch()]
    assert hashlib.sha256(Path(d, "age").read_bytes()).hexdigest() == pins["age"]
    assert hashlib.sha256(Path(d, "age-keygen").read_bytes()).hexdigest() == pins["age-keygen"]
    fake = tmp_path / "fake"; fake.mkdir()
    for n in ("age", "age-keygen"):
        (fake / n).write_text("#!/bin/sh\necho pwned\n"); os.chmod(fake / n, 0o755)
    assert not AC.verified_dir(fake)
    out = subprocess.run([os.path.join(d, "age"), "--version"], capture_output=True, text=True).stdout.strip()
    assert out == AC.AGE_VERSION

def test_the_image_and_ci_fetch_the_pinned_build():
    docker = (ROOT / "Dockerfile").read_text()
    assert "COPY --from=age /opt/age/age /opt/age/age-keygen /usr/local/bin/" in docker
    assert "verified_dir('/usr/local/bin', A.BUILT_PINS)" in docker
    assert "python tools/fetch_age.py" in (ROOT / ".github/workflows/ci.yml").read_text()
    lic = (ROOT / "THIRD_PARTY_LICENSES.md").read_text()
    assert "age " + AC.AGE_VERSION in lic and "BSD-3-Clause" in lic
    for arch in ("amd64", "arm64"):
        assert set(AC.PINS[arch]) == {"tarball", "age", "age-keygen", "LICENSE"}
        assert all(re.fullmatch(r"[0-9a-f]{64}", v) for v in AC.PINS[arch].values())

def test_the_frozen_vector_from_the_official_age_opens():
    v = json.loads((ROOT / "tests/vectors/age-pq.json").read_text())
    ct = base64.b64decode(v["ciphertext_b64"])
    assert hashlib.sha256(ct).hexdigest() == v["ciphertext_sha256"]
    assert AC.kind_of(ct) == "pq"
    assert AC.decrypt(ct, [v["identity"]]) == base64.b64decode(v["plaintext_b64"])
    other, _ = AC.generate_pq()
    with pytest.raises(AC.DecryptError):
        AC.decrypt(ct, [other])

def test_a_file_from_rage_with_extra_stanzas_is_read_by_kind():
    head = (b"age-encryption.org/v1\n-> mlkem768x25519 abc\nxyz\n-> some-grease-type 1 2\nqq\n--- mac\n")
    assert AC.kind_of(head) == "pq"
    assert AC.kind_of(b"age-encryption.org/v1\n-> X25519 a\nb\n-> mlkem768x25519 c\nd\n--- m\n") == "mixed"
    assert AC.kind_of(b"age-encryption.org/v1\n-> scrypt s 18\nb\n--- m\n") == "scrypt"

def test_files_and_keys_made_by_age_132_open_under_the_pinned_program():

    v = json.loads((ROOT / "tests/vectors/age-132.json").read_text())
    assert v["version"] == "v1.3.2" and AC.AGE_VERSION != "v1.3.2"
    ident = AC.parse_identity(v["identity"])
    assert ident.public() == v["recipient"]
    small = base64.b64decode(v["small_ciphertext_b64"])
    assert AC.kind_of(small) == "pq"
    assert AC.decrypt(small, [ident]) == base64.b64decode(v["small_plaintext_b64"])
    big = base64.b64decode(v["big_ciphertext_b64"])
    got = AC.decrypt(big, [ident])
    assert len(got) == v["big_len"] and hashlib.sha256(got).hexdigest() == v["big_plaintext_sha256"]
    out = io.BytesIO()
    AC.decrypt_io(io.BytesIO(big), out, [ident])
    assert out.getvalue() == got
    other, _ = AC.generate_pq()
    with pytest.raises(AC.DecryptError) as e:
        AC.decrypt(small, [other])
    assert e.value.wrong_key

    assert AC.decrypt(AC.encrypt(b"new to old key", [v["recipient"]]), [ident]) == b"new to old key"

def test_the_pinned_program_is_the_pinned_version_and_keygen_is_explicit():
    for prog in ("age", "age-keygen"):
        p = subprocess.run([os.path.join(AC.bin_dir(), prog), "--version"], capture_output=True)
        assert p.stdout.decode().strip() == AC.AGE_VERSION
    src = (ROOT / "agecrypt.py").read_text()
    assert '_keygen("-pq=true")' in src and '_keygen("-pq")' not in src
    s, p = AC.generate_pq()
    assert s.startswith(AC.PQ_SECRET) and p.startswith(AC.PQ_PUBLIC)

def test_warnings_on_stderr_are_not_errors_and_never_the_message():
    noisy = (b"age: warning: the encrypted file could be decrypted by a future quantum computer\n"
             b"age-keygen: warning: legacy key\nage: error: no identity matched any of the recipients\n"
             b"age: report unexpected or unhelpful errors at https://filippo.io/age/report\n")
    assert AC._words(noisy) == "no identity matched any of the recipients"
    assert AC._words(b"age: warning: only a warning\n") == "the age program failed"

    s, p = AC.generate_pq()
    assert AC.decrypt(AC.encrypt(b"quiet", [p]), [s]) == b"quiet"

def test_tag_stanzas_in_a_header_do_not_break_reading_it():
    head = b"age-encryption.org/v1\n-> mlkem768x25519 abc\nxyz\n-> tag AAAA bbbb\ncc\n-> tag-pq DDDD eeee\nff\n--- mac\n"
    assert AC.stanza_types(head) == ["mlkem768x25519", "tag", "tag-pq"]
    assert AC.kind_of(head) == "pq"
    assert AC.kind_of(b"age-encryption.org/v1\n-> tag AAAA bbbb\ncc\n--- mac\n") == ""

APP_FILES = [p for p in ROOT.rglob("*.py") if "tests" not in p.parts and ".git" not in p.parts
             and p.name not in ("agecrypt.py",) and "node_modules" not in p.parts]

def test_nothing_else_uses_pyrage_or_an_age_program():

    bad = []
    for p in APP_FILES:
        src = p.read_text(errors="replace")
        code = "\n".join(ln.split("#", 1)[0] for ln in src.splitlines())
        if re.search(r"^\s*(import|from)\s+pyrage\b", code, re.M) or re.search(r"\bpyrage\.", code):
            bad.append(f"{p.relative_to(ROOT)}: pyrage")
        if re.search(r"bin_dir\(\)|age-keygen|/usr/local/bin/age\b|filippo\.io", code) and p.name != "fetch_age.py":
            bad.append(f"{p.relative_to(ROOT)}: runs an age program")
    assert not bad, bad

def test_the_password_wrap_opens_as_pyrage_opens_it_and_other_threads_go_on_meanwhile(monkeypatch):

    import threading
    import time
    from pyrage import passphrase as P
    for data, pw in ((os.urandom(32), "a long studio password"), (os.urandom(32), "contraseña ñandú 密码"), (b"", "x")):
        w = AC.passphrase_encrypt(data, pw)
        assert AC._WRAP.fullmatch(w)
        assert AC.passphrase_decrypt(w, pw) == P.decrypt(w, pw) == data
    head = w.index(b"\n---")
    for i in (30, head - 5, head + 10, len(w) - 20, len(w) - 1):
        bad = bytearray(w)
        bad[i] = ord("A") if bad[i] != ord("A") else ord("B")
        for f in (AC.passphrase_decrypt, P.decrypt):
            with pytest.raises(Exception):
                f(bytes(bad), "x")
    with pytest.raises(AC.DecryptError):
        AC.passphrase_decrypt(w, "y")
    ticks, stop = [], threading.Event()

    def tick():
        while not stop.is_set():
            ticks.append(time.monotonic())
            time.sleep(0.005)
    t = threading.Thread(target=tick)
    t.start()
    t0 = time.monotonic()
    AC.passphrase_decrypt(w, "x")
    took = time.monotonic() - t0
    stop.set()
    t.join()
    worst = max(b - a for a, b in zip(ticks, ticks[1:]))
    assert worst < took / 2, (worst, took)

def test_a_wrong_key_is_told_from_a_damaged_file():

    s, p = AC.generate_pq()
    other, _ = AC.generate_pq()
    cs, cp = AC.generate_classic()
    ct, cct = AC.encrypt(b"x" * 500, [p]), AC.encrypt(b"y" * 500, [cp])
    for blob, keys in ((ct, [other]), (ct, [cs]), (cct, [AC.generate_classic()[0]]), (cct, [s])):
        with pytest.raises(AC.DecryptError) as e:
            AC.decrypt(blob, keys)
        assert e.value.wrong_key, str(e.value)
        with pytest.raises(AC.DecryptError) as e2:
            AC.decrypt_io(io.BytesIO(blob), io.BytesIO(), keys)
        assert e2.value.wrong_key
    for blob, keys in ((b"", [s]), (b"just notes", [s]), (ct[:len(ct) // 2], [s]),
                       (ct[:-40] + bytes([ct[-40] ^ 1]) + ct[-39:], [s]), (cct[:-40] + bytes([cct[-40] ^ 1]) + cct[-39:], [cs])):
        with pytest.raises(AC.DecryptError) as e:
            AC.decrypt(blob, keys)
        assert not e.value.wrong_key, str(e.value)

def test_the_one_exception_holds_only_inside_its_block_and_its_own_pipe():

    import threading
    _, cp = AC.generate_classic()
    AC.set_floor(lambda: True)
    sys.path.insert(0, str(ROOT))
    from vault import seal as S
    with AC.classic_allowed():
        AC.encrypt(b"x", [cp])
        rd, t, box = S.encrypt_reader(io.BytesIO(b"payload"), [cp])
        assert rd.read().startswith(b"age-encryption.org/v1") and "err" not in box
        t.join()
        other = {}

        def elsewhere():
            try:
                AC.encrypt(b"x", [cp])
            except AC.ClassicalRefused:
                other["refused"] = True
        th = threading.Thread(target=elsewhere); th.start(); th.join()
        assert other.get("refused")
    with pytest.raises(AC.ClassicalRefused):
        AC.encrypt(b"x", [cp])
    rd, t, box = S.encrypt_reader(io.BytesIO(b"payload"), [cp])
    rd.read(); t.join()
    assert isinstance(box.get("err"), AC.ClassicalRefused)

