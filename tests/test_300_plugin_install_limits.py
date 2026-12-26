import base64
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import types
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_300_plugin_install import NAME, build, keyed
from test_sealed_plugin_packages import a_studio_key

ASSETS = f"{NAME}_assets"
SHA = "a" * 64

def manifest(**kw):

    m = dict(format="lumenaureum-plugin/1", name=NAME, version="1.0.0", min_app="1.0",
             files=[dict(path=f"{NAME}.py", size=1, sha256=SHA)])
    m.update(kw)
    return m

def raw(m):
    return json.dumps(m).encode()

def refused(P, fn, *a, **kw):
    with pytest.raises(P.Refused) as e:
        fn(*a, **kw)
    return e.value.words

def zipped(entries):

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in entries:
            z.writestr(n, b)
    return buf.getvalue()

def entry(name, mode):
    zi = zipfile.ZipInfo(name)
    zi.external_attr = mode << 16
    return zi

def test_versions_compare_by_number_and_trailing_zeros_play_no_part():
    import plugin_install as P
    assert P.newer("1.10", "1.9") and not P.newer("1.9", "1.10")
    assert not P.newer("1.7", "1.7.0") and not P.newer("1.7.0", "1.7")
    assert P.newer("1.7.1", "1.7") and not P.newer("1.7", "1.7.1")
    assert P.newer("2", "1.99.99.99")

def test_a_path_may_be_400_characters_and_8_folders_deep_and_no_more():
    import plugin_install as P
    at = f"{ASSETS}/{'a' * 100}/{'b' * 100}/{'c' * 100}/{'d' * 78}"
    assert len(at) == 400 and P._path_ok(at, NAME) is True
    assert P._path_ok(at + "d", NAME) is False
    deep = f"{ASSETS}/" + "/".join("abcdefg")
    assert P._path_ok(deep, NAME) is True
    assert P._path_ok(deep + "/h", NAME) is False
    assert P._path_ok(f"{ASSETS}/bad name.txt", NAME) is False
    for bad in (None, 5, b"x.txt", ""):
        assert P._path_ok(bad, NAME) is False

def test_a_manifest_that_is_not_bytes_or_not_an_object_is_not_a_plugin():
    import plugin_install as P
    for bad in (None, "{}", "x" * P.MAX_MANIFEST):
        assert refused(P, P.parse_manifest, bad) == P.NOT_PLUGIN
    for bad in (b"[]", b'"x"', b"5", b"null"):
        assert refused(P, P.parse_manifest, bad) == P.NOT_PLUGIN

def test_a_manifest_may_be_exactly_the_limit_and_one_byte_more_is_too_big():
    import plugin_install as P
    b = raw(manifest())
    at = b + b" " * (P.MAX_MANIFEST - len(b))
    assert len(at) == P.MAX_MANIFEST and P.parse_manifest(at)["name"] == NAME
    assert refused(P, P.parse_manifest, at + b" ") == P.TOO_BIG
    assert refused(P, P.parse_manifest, bytearray(at + b" ")) == P.TOO_BIG

def test_each_of_name_version_and_min_app_must_have_its_shape():
    import plugin_install as P
    for kw in (dict(name="Bad-Name"), dict(name=5), dict(version="1.x"), dict(version=1), dict(min_app="one"),
               dict(min_app=None)):
        assert refused(P, P.parse_manifest, raw(manifest(**kw))) == P.NOT_PLUGIN

def test_400_files_are_allowed_and_401_are_too_many():
    import plugin_install as P
    files = [dict(path=f"{NAME}.py", size=1, sha256=SHA)]
    files += [dict(path=f"{ASSETS}/f{i}.txt", size=1, sha256=SHA) for i in range(P.MAX_FILES - 1)]
    assert len(P.parse_manifest(raw(manifest(files=files)))["files"]) == P.MAX_FILES
    files.append(dict(path=f"{ASSETS}/one_more.txt", size=1, sha256=SHA))
    assert refused(P, P.parse_manifest, raw(manifest(files=files))) == P.TOO_BIG
    for bad in (5, "files", {"a": 1}, [], None):
        assert refused(P, P.parse_manifest, raw(manifest(files=bad))) == P.NOT_PLUGIN

def test_a_file_entry_needs_a_whole_number_size_and_a_hash():
    import plugin_install as P
    for e in (dict(size=-1), dict(size="1"), dict(size=True), dict(size=1.0), dict(sha256="A" * 64),
              dict(sha256="a" * 63), dict(sha256=5)):
        files = [dict(dict(path=f"{NAME}.py", size=1, sha256=SHA), **e)]
        assert refused(P, P.parse_manifest, raw(manifest(files=files))) == P.NOT_PLUGIN
    empty = [dict(path=f"{NAME}.py", size=1, sha256=SHA), dict(path=f"{ASSETS}/empty.txt", size=0, sha256=SHA)]
    assert P.parse_manifest(raw(manifest(files=empty)))["files"][1]["size"] == 0

def test_one_file_may_be_the_limit_and_all_files_together_may_be_theirs():
    import plugin_install as P
    big = [dict(path=f"{NAME}.py", size=P.MAX_FILE, sha256=SHA)]
    assert P.parse_manifest(raw(manifest(files=big)))
    big[0]["size"] = P.MAX_FILE + 1
    assert refused(P, P.parse_manifest, raw(manifest(files=big))) == P.TOO_BIG
    n = P.MAX_TOTAL // P.MAX_FILE
    full = [dict(path=f"{NAME}.py", size=P.MAX_FILE, sha256=SHA)]
    full += [dict(path=f"{ASSETS}/f{i}.bin", size=P.MAX_FILE, sha256=SHA) for i in range(n - 1)]
    full.append(dict(path=f"{ASSETS}/rest.bin", size=P.MAX_TOTAL - n * P.MAX_FILE, sha256=SHA))
    assert sum(e["size"] for e in full) == P.MAX_TOTAL and P.parse_manifest(raw(manifest(files=full)))
    full.append(dict(path=f"{ASSETS}/one.bin", size=1, sha256=SHA))
    assert refused(P, P.parse_manifest, raw(manifest(files=full))) == P.TOO_BIG

def test_the_package_link_and_signature_fields_have_their_lengths_and_must_be_text():
    import plugin_install as P
    ok = dict(package="p" * P.MAX_LINK, signature="s" * 200, signature_mldsa87="m" * 8000)
    got = P.parse_manifest(raw(manifest(**ok)))
    assert got["package"] == ok["package"] and got["signature_mldsa87"] == ok["signature_mldsa87"]
    for k, v in ok.items():
        assert refused(P, P.parse_manifest, raw(manifest(**dict(ok, **{k: v + "x"})))) == P.NOT_PLUGIN
        assert refused(P, P.parse_manifest, raw(manifest(**{k: 5}))) == P.NOT_PLUGIN

def test_a_title_may_be_one_character_or_sixty():
    import plugin_install as P
    for t in ("x", "x" * P.TITLE_MAX):
        assert P.parse_manifest(raw(manifest(title=t)))["title"] == t and P.title_ok(t)
    assert not P.title_ok("x" * (P.TITLE_MAX + 1)) and not P.title_ok("")

def test_a_signature_with_anything_but_base64_in_it_is_refused(keyed):

    P = keyed

    def spoil(m):
        s = m["signature_mldsa87"]
        m["signature_mldsa87"] = s[:40] + "!" + s[40:]
    assert P.verify_package(build()[1])
    assert refused(P, P.verify_package, build(after=spoil)[1]) == P.BAD_SIG

def test_a_file_changed_to_the_same_size_does_not_match():
    import plugin_install as P
    b = b"print('x')\n"
    m = dict(files=[dict(path=f"{NAME}.py", size=len(b), sha256=hashlib.sha256(b).hexdigest())])
    P.check_files(m, {f"{NAME}.py": b})
    assert refused(P, P.check_files, m, {f"{NAME}.py": b"print('y')\n"}) == P.MISMATCH
    assert refused(P, P.check_files, m, {f"{NAME}.py": b + b"\n"}) == P.MISMATCH

def test_the_withdrawn_list_reads_only_well_formed_entries(tmp_path, monkeypatch):
    import plugin_install as P
    monkeypatch.setattr(P, "WITHDRAWN_FILE", tmp_path / "missing.json")
    assert P.withdrawn_list() == [] and P.is_withdrawn(NAME, "1.0.0") is False
    f = tmp_path / "plugin_withdrawn.json"
    f.write_text(json.dumps(dict(withdrawn=[
        "junk", 5, dict(name="Bad!", version="1.0"), dict(version="1.0"), dict(name="ok_one", sha256="nothex"),
        dict(name="ok_one", sha256=5), dict(name="ok_one", version="1.x"),
        dict(name="good", version="1.2"), dict(name="good", sha256=SHA)])))
    monkeypatch.setattr(P, "WITHDRAWN_FILE", f)
    assert P.withdrawn_list() == [dict(name="good", version="1.2"), dict(name="good", sha256=SHA)]
    assert P.is_withdrawn("good", "1.2.0") and not P.is_withdrawn("ok_one", "1.0")

def test_a_zip_entry_name_may_be_400_characters_and_never_a_drive_or_a_backslash():
    import plugin_install as P
    n = "a/" * 199 + "bb"
    assert len(n) == 400 and P._zip_name_ok(n) is True and P._zip_name_ok(n + "b") is False
    assert P.read_zip(zipped([(n, b"x")]))[1] == {n: b"x"}
    assert refused(P, P.read_zip, zipped([(n + "b", b"x")])) == P.NOT_SAFE
    for bad in ("a\\b.txt", "c:x.txt", "/abs.txt", "a//b.txt", "./a.txt"):
        assert P._zip_name_ok(bad) is False
        assert refused(P, P.read_zip, zipped([(bad, b"x")])) == P.NOT_SAFE

def test_a_folder_entry_is_skipped_unless_its_name_is_bad():
    import plugin_install as P
    data = zipped([(entry(f"{ASSETS}/", 0o040755), b""), (entry(f"{ASSETS}/a.txt", 0o100644), b"a")])
    assert P.read_zip(data) == (None, {f"{ASSETS}/a.txt": b"a"})
    assert refused(P, P.read_zip, zipped([(entry("../", 0o040755), b"")])) == P.NOT_SAFE

def test_only_plain_files_and_folders_are_read():
    import plugin_install as P
    assert P.read_zip(zipped([(entry("a.txt", 0o100644), b"a")]))[1] == {"a.txt": b"a"}
    assert P.read_zip(zipped([(entry("a.txt", 0o644), b"a")]))[1] == {"a.txt": b"a"}
    for mode in (0o010644, 0o020644, 0o060644, 0o140644, 0o120777):
        assert refused(P, P.read_zip, zipped([(entry("a.txt", mode), b"a")])) == P.NOT_SAFE

def test_the_number_of_entries_and_of_files_stops_at_its_limit(monkeypatch):
    import plugin_install as P
    monkeypatch.setattr(P, "MAX_FILES", 2)
    dirs = [(entry(f"d{i}/", 0o040755), b"") for i in range(3)]
    files = [(f"f{i}.txt", b"x") for i in range(4)]
    assert len(P.read_zip(zipped(files[:3] + dirs[:2]))[1]) == 3
    assert refused(P, P.read_zip, zipped(files[:3] + dirs)) == P.TOO_BIG
    assert refused(P, P.read_zip, zipped(files)) == P.TOO_BIG

def test_a_file_may_be_exactly_the_limit_and_all_files_together_theirs(monkeypatch):
    import plugin_install as P
    monkeypatch.setattr(P, "MAX_FILE", 10)
    monkeypatch.setattr(P, "MAX_TOTAL", 10)
    assert P.read_zip(zipped([("a.txt", b"0123456789")]))[1] == {"a.txt": b"0123456789"}
    assert refused(P, P.read_zip, zipped([("a.txt", b"0123456789x")])) == P.TOO_BIG
    assert P.read_zip(zipped([("a.txt", b"01234"), ("b.txt", b"56789")]))[1]["b.txt"] == b"56789"
    assert refused(P, P.read_zip, zipped([("a.txt", b"01234"), ("b.txt", b"567890")])) == P.TOO_BIG

def test_a_package_may_be_exactly_the_limit(monkeypatch):
    import plugin_install as P
    data = zipped([("a.txt", b"a")])
    monkeypatch.setattr(P, "MAX_PACKAGE", len(data))
    assert P.read_zip(data)[1] == {"a.txt": b"a"}
    monkeypatch.setattr(P, "MAX_PACKAGE", len(data) - 1)
    assert refused(P, P.read_zip, data) == P.TOO_BIG

def envelope(pub, **body):
    from latens_arca import signata as S
    return S.seal_studio("plugin", pub, json.dumps(body).encode())

def test_sealing_takes_a_package_up_to_the_limit_and_never_an_empty_one(monkeypatch):
    import plugin_install as P
    _keys, pub = a_studio_key()
    with pytest.raises(ValueError):
        P.seal_package(pub, b"")
    monkeypatch.setattr(P, "MAX_PACKAGE", 100)
    assert P.is_sealed(P.seal_package(pub, b"x" * 100))
    with pytest.raises(ValueError):
        P.seal_package(pub, b"x" * 101)

def test_a_sealed_file_may_be_exactly_the_limit(monkeypatch):
    import plugin_install as P
    keys, pub = a_studio_key()
    data = P.seal_package(pub, b"zip bytes")
    monkeypatch.setattr(P, "max_sealed", lambda: len(data))
    assert P.open_sealed(data, keys) == b"zip bytes"
    monkeypatch.setattr(P, "max_sealed", lambda: len(data) - 1)
    assert refused(P, P.open_sealed, data, keys) == P.TOO_BIG

def test_a_sealed_package_that_is_not_strict_base64_is_not_a_plugin():
    import plugin_install as P
    keys, pub = a_studio_key()
    b64 = base64.b64encode(b"zip bytes here").decode()
    assert P.open_sealed(envelope(pub, v=1, id="0" * 32, package=b64), keys) == b"zip bytes here"
    data = envelope(pub, v=1, id="0" * 32, package=b64[:4] + "!" + b64[4:])
    assert refused(P, P.open_sealed, data, keys) == P.NOT_PLUGIN

def test_a_seller_link_is_kept_from_one_character_to_the_link_limit():
    import plugin_install as P
    keys, pub = a_studio_key()
    pkg = base64.b64encode(b"zip").decode()
    for seller, kept in (("", False), ("x", True), ("x" * P.MAX_LINK, True), ("x" * (P.MAX_LINK + 1), False),
                         (5, False)):
        extra = {}
        P.open_sealed(envelope(pub, v=1, id="0" * 32, package=pkg, seller=seller), keys, extra)
        assert ("seller" in extra) is kept, (seller if isinstance(seller, int) else len(seller))
        if kept:
            assert extra["seller"] == seller

def test_the_studio_key_is_made_only_when_asked_and_the_plugin_key_by_default():
    import plugin_install as P
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    assert P.studio_pem(con) == ""
    assert con.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 0
    k = P.plugin_key(con)
    assert len(k) == 130 and P.public_from_text(k)
    assert P.studio_pem(con).startswith("-----BEGIN") and P.plugin_key(con) == k

@pytest.fixture
def fetched(monkeypatch):

    import calsend
    state = types.SimpleNamespace(answers=[], calls=[])

    def fetch(method, url, headers=None, body=None, lan_http=False, **kw):
        state.calls.append(url)
        if not state.answers:
            return 404, {}, b""
        return state.answers.pop(0)
    monkeypatch.setattr(calsend, "fetch", fetch)
    return state

def test_three_redirects_are_followed_and_a_fourth_is_not(fetched):
    import plugin_install as P
    hop = [(302, {"location": f"https://example.com/{i}"}, b"") for i in range(1, 4)]
    fetched.answers = hop + [(200, {}, b"body")]
    assert P._get("https://example.com/0", 100, None) == ("https://example.com/3", b"body")
    fetched.answers = hop + [(302, {"location": "https://example.com/4"}, b""), (200, {}, b"body")]
    with pytest.raises(P.Refused, match="too many times"):
        P._get("https://example.com/0", 100, None)

def test_a_location_on_an_answer_that_is_not_a_redirect_is_not_followed(fetched):
    import plugin_install as P
    fetched.answers = [(200, {"location": "https://example.com/elsewhere"}, b"body")]
    assert P._get("https://example.com/0", 100, None) == ("https://example.com/0", b"body")
    assert fetched.calls == ["https://example.com/0"]
    fetched.answers = [(302, {}, b"")]
    with pytest.raises(P.Refused, match="answered with an error"):
        P._get("https://example.com/0", 100, None)

def test_a_redirect_to_an_address_that_cannot_be_read_is_refused(fetched):
    import plugin_install as P
    fetched.answers = [(302, {"location": "https://[bad/x"}, b""), (200, {}, b"body")]
    with pytest.raises(P.Refused, match="isn't https://"):
        P._get("https://example.com/0", 100, None)
    assert len(fetched.calls) == 1

def test_history_keeps_a_link_it_cannot_read_as_just_a_link():
    import plugin_install as P
    for bad in ("https://[bad/x", "https://example.com:99999/x"):
        assert P.link_for_history(bad) == "a link"
    assert P.link_for_history("https://u:p@example.com:8443/m.json?k=1#f") == "https://example.com:8443/m.json"

def test_a_link_must_be_https_and_at_most_the_link_limit(fetched):
    import plugin_install as P
    for bad in ("http://example.com/m.json", "https://[bad/m.json", "ftp://example.com/m.json",
                "https://example.com/" + "a" * (P.MAX_LINK - 19)):
        with pytest.raises(P.Refused, match="must start with https://"):
            P.from_link(bad)
    assert fetched.calls == []
    at = "https://example.com/" + "a" * (P.MAX_LINK - 20)
    assert len(at) == P.MAX_LINK
    with pytest.raises(P.Refused, match="answered with an error"):
        P.from_link(at)
    assert fetched.calls == [at]

def test_a_manifest_naming_a_package_at_an_unreadable_address_is_refused(keyed, fetched):
    P = keyed
    m, _data = build(package="https://[bad/p.zip")
    fetched.answers = [(200, {}, json.dumps(m).encode()), (200, {}, b"package")]
    with pytest.raises(P.Refused, match="package must be at an https:// address"):
        P.from_link("https://example.com/m.json")
    assert fetched.calls == ["https://example.com/m.json"]

def _db(**records):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    for name, (m, data) in records.items():
        con.execute("INSERT INTO settings VALUES (?,?)",
                    (f"plugin_package_{name}", json.dumps(dict(manifest=m, package=base64.b64encode(data).decode()))))
    return con

def test_a_record_with_no_package_or_another_plugins_manifest_is_damaged(keyed):
    P = keyed
    m, data = build()
    good, bad = P.checked(_db(**{NAME: (m, data)}))
    assert [g["name"] for g in good] == [NAME] and bad == []
    damaged = "its record in the studio is damaged: add it again"
    assert P.checked(_db(**{NAME: (m, b"")})) == ([], [(NAME, damaged)])
    assert P.checked(_db(other_tool=(m, data))) == ([], [("other_tool", damaged)])

def test_the_files_folder_is_in_memory_unless_it_refused_a_write(monkeypatch):
    import plugin_install as P
    shm = Path("/dev/shm")
    in_memory = shm.is_dir() and os.access(shm, os.W_OK | os.X_OK)
    monkeypatch.setattr(P, "_NO_SHM", [])
    assert P._files_base() == (shm if in_memory else Path(tempfile.gettempdir()))
    monkeypatch.setattr(P, "_NO_SHM", [True])
    assert P._files_base() == Path(tempfile.gettempdir())

def _dead_pid():
    p = subprocess.Popen([sys.executable, "-c", ""])
    p.wait()
    return p.pid

def test_a_folder_left_by_a_process_that_is_gone_is_cleared_and_no_other(tmp_path):
    import plugin_install as P
    gone = tmp_path / f"{P.FILES_PREFIX}{_dead_pid()}-abc"
    (gone / NAME).mkdir(parents=True)
    (gone / NAME / "a.txt").write_text("a")
    mine = tmp_path / f"{P.FILES_PREFIX}{os.getpid()}-me"
    live = tmp_path / f"{P.FILES_PREFIX}{os.getppid()}-parent"
    other = tmp_path / f"other-{_dead_pid()}"
    odd = tmp_path / f"{P.FILES_PREFIX}notapid"
    for d in (mine, live, other, odd):
        d.mkdir()
    P._clear_stale(tmp_path)
    assert not gone.exists()
    assert mine.is_dir() and live.is_dir() and other.is_dir() and odd.is_dir()
    P._clear_stale(tmp_path / "missing")

@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root removes a read-only folder anyway")
def test_clearing_a_stale_folder_never_fails_on_what_it_cannot_remove(tmp_path):
    import plugin_install as P
    gone = tmp_path / f"{P.FILES_PREFIX}{_dead_pid()}-abc"
    locked = gone / "locked"
    locked.mkdir(parents=True)
    (locked / "a.txt").write_text("a")
    locked.chmod(0o500)
    try:
        P._clear_stale(tmp_path)
        assert (locked / "a.txt").exists()
    finally:
        locked.chmod(0o700)

def test_only_files_that_are_not_code_and_in_their_place_are_written(tmp_path, monkeypatch):
    import plugin_install as P
    base = tmp_path / "files"
    base.mkdir()
    monkeypatch.setattr(P, "_FILES_DIR", [base])
    files = {f"{NAME}.py": b"code", f"{ASSETS}/helper.py": b"code", f"{ASSETS}/HELPER.PY": b"code",
             f"{ASSETS}/a.txt": b"a", f"{ASSETS}/b.txt": b"b", f"{NAME}_data.json": b"{}", f"{NAME}_more.json": b"[]",
             "other_assets/x.txt": b"x", "manifest.json": b"{}"}
    assert P.unpack_files(NAME, files) == base / NAME / f"{NAME}.py"
    written = sorted(str(p.relative_to(base / NAME)) for p in (base / NAME).rglob("*") if p.is_file())
    assert written == [f"{ASSETS}/a.txt", f"{ASSETS}/b.txt", f"{NAME}_data.json", f"{NAME}_more.json"]
    assert P.is_code("x.py") is True and P.is_code("X.PY") is True and P.is_code("x.txt") is False

def test_when_memory_refuses_a_write_the_files_go_to_the_temp_folder_once(monkeypatch):
    import plugin_install as P
    calls, gone = [], []

    def unpack(name, files):
        calls.append(name)
        if len(calls) == 1:
            raise OSError("no space left")
        return "written"
    monkeypatch.setattr(P, "_unpack", unpack)
    monkeypatch.setattr(P, "_gone", gone.append)
    shm_dir = Path("/dev/shm/lumenaureum-plugin-files-test")
    monkeypatch.setattr(P, "files_dir", lambda: shm_dir)
    monkeypatch.setattr(P, "_NO_SHM", [])
    monkeypatch.setattr(P, "_FILES_DIR", [shm_dir])
    assert P.unpack_files(NAME, {}) == "written"
    assert calls == [NAME, NAME] and gone == [shm_dir / NAME] and P._NO_SHM and P._FILES_DIR == []
    calls.clear()
    with pytest.raises(OSError):
        P.unpack_files(NAME, {})
    calls.clear()
    monkeypatch.setattr(P, "_NO_SHM", [])
    monkeypatch.setattr(P, "files_dir", lambda: Path("/var/tmp/lumenaureum-plugin-files-test"))
    with pytest.raises(OSError):
        P.unpack_files(NAME, {})
    assert calls == [NAME]

def test_gone_removes_a_file_or_a_link_and_never_what_a_link_points_to(tmp_path):
    import plugin_install as P
    f = tmp_path / "f.txt"
    f.write_text("x")
    P._gone(f)
    assert not f.exists()
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_text("keep")
    link = tmp_path / "link"
    link.symlink_to(target, target_is_directory=True)
    P._gone(link)
    assert not link.is_symlink() and (target / "keep.txt").read_text() == "keep"
    P._gone(target)
    assert not target.exists()
    P._gone(tmp_path / "missing")

def test_retiring_the_old_folder_says_whether_anything_went(tmp_path, monkeypatch):
    import plugin_install as P
    root = tmp_path / "plugins"
    monkeypatch.setattr(P, "home", lambda: root)
    assert P.retire_folder() is False
    real = tmp_path / "real"
    (real / NAME).mkdir(parents=True)
    root.symlink_to(real, target_is_directory=True)
    assert P.retire_folder() is False and (real / NAME).is_dir()
    root.unlink()
    root.mkdir()
    assert P.retire_folder() is True and not root.exists()
    root.mkdir()
    (root / "README.txt").write_text("not ours")
    assert P.retire_folder() is False and (root / "README.txt").exists()
    (root / NAME).mkdir()
    assert P.retire_folder() is True and not (root / NAME).exists() and (root / "README.txt").exists()
    aside = tmp_path / "aside"
    aside.mkdir()
    assert P.retire_folder(aside) is True and not root.exists() and (aside / "plugins" / "README.txt").exists()

def _restart_env(monkeypatch, P, ppid, cmd, testing=False):
    monkeypatch.setitem(sys.modules, "gunicorn", types.ModuleType("gunicorn"))
    if testing:
        monkeypatch.setenv("CRM_TESTING", "1")
    else:
        monkeypatch.delenv("CRM_TESTING", raising=False)
    monkeypatch.setattr(P.os, "getppid", lambda: ppid)

    class FakePath:
        def __init__(self, p):
            assert p == f"/proc/{ppid}/cmdline"

        def read_bytes(self):
            if cmd is None:
                raise OSError("gone")
            return cmd
    monkeypatch.setattr(P, "Path", FakePath)

@pytest.mark.parametrize("ppid,cmd,testing,want", [
    (4242, b"gunicorn: master [app]", False, True),
    (1, b"gunicorn: master [app]", False, True),
    (4242, b"gunicorn: master [app]", True, False),
    (4242, b"python3 -m pytest", False, False),
    (0, b"gunicorn: master [app]", False, False),
    (4242, None, False, False),
])
def test_the_studio_restarts_itself_only_under_gunicorns_master(monkeypatch, ppid, cmd, testing, want):
    import plugin_install as P
    _restart_env(monkeypatch, P, ppid, cmd, testing)
    assert P.can_restart() is want

def test_a_restart_is_asked_of_the_master_from_a_thread_that_never_holds_the_process(monkeypatch):
    import plugin_install as P
    monkeypatch.setattr(P, "can_restart", lambda: False)
    assert P.restart_soon() is False
    started, killed = [], []

    class FakeThread:
        def __init__(self, target, name, daemon):
            started.append(dict(target=target, name=name, daemon=daemon))

        def start(self):
            pass
    monkeypatch.setattr(P, "can_restart", lambda: True)
    monkeypatch.setattr(P, "threading", types.SimpleNamespace(Thread=FakeThread))
    monkeypatch.setattr(P, "time", types.SimpleNamespace(sleep=lambda s: None))
    monkeypatch.setattr(P.os, "getppid", lambda: 4242)
    monkeypatch.setattr(P.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    assert P.restart_soon() is True
    assert len(started) == 1 and started[0]["daemon"] is True
    started[0]["target"]()
    assert killed == [(4242, P.signal.SIGHUP)]

