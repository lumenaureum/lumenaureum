import contextlib
import hashlib
import io
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hostcheck as HC
import hostfiles as HF

PROOF = "ab" * 16
MANIFEST = "g/" + hashlib.sha256(b"lumen-aureum file name\0manifest.bin\0" + PROOF.encode()).hexdigest()[:24] + ".bin"
PICKS = "g/" + HF.name_for(PROOF, "picks.las")

class Host:
    kind = "sftp"

    def __init__(self, **files):
        self.f, self.log = dict(files), []

    def put_stream(self, name, reader, content_type=None, cache_control=None):
        self.f[name] = reader.read()
        self.log.append(name)
        return len(self.f[name]), content_type

    def get_stream(self, name, w):
        w.write(self.f[name])

    def stat(self, name):
        return len(self.f[name]) if name in self.f else None

    def delete(self, name):
        self.f.pop(name, None)

    def remove_dir(self, name):
        pass

    def list(self, prefix=""):
        return sorted(n for n in self.f if n.startswith(prefix))

    @contextlib.contextmanager
    def session(self):
        yield self

def wrapped(proof=PROOF, **files):
    b = Host(**files)
    return b, HF.HostFiles(b, lambda folder: proof if folder == "g" else None)

def put(h, name, data):
    h.put_stream(name, io.BytesIO(data))

def get(h, name):
    out = io.BytesIO()
    h.get_stream(name, out)
    return out.getvalue()

def test_a_name_on_the_web_host_comes_only_from_the_key():
    assert HF.name_for(PROOF, "manifest.bin") == MANIFEST[2:] and HF.name_for(PROOF, "picks-" + "0" * 16 + ".las").endswith(".las")
    for proof, plain in ((PROOF, "index.html"), (PROOF, "picks-123.las"), (PROOF, None), ("ab", "manifest.bin"), (None, "manifest.bin"),
                         (PROOF.upper(), "manifest.bin"), (PROOF + "0", "manifest.bin")):
        with pytest.raises(ValueError):
            HF.name_for(proof, plain)

def test_the_app_uses_plain_names_and_the_host_never_does():
    b, h = wrapped(**{"g/manifest.bin": b"old", "g/picks.las": b"theirs", "g/limits.txt": b"old"})
    for n in ("g/manifest.bin", "g/picks.las", "g/limits.txt", "g/index.html", "other/manifest.bin", "manifest.bin"):
        put(h, n, b"new")
    assert b.f == {MANIFEST: b"new", PICKS: b"new", "g/limits.php": HF.EXIT + b"new", "g/index.html": b"new", "other/manifest.bin": b"new",
                   "manifest.bin": b"new", "g/picks.las": b"theirs"}
    assert get(h, "g/limits.txt") == b"new" and h.stat("g/limits.txt") == 3 and h.stat("g/manifest.bin") == 3
    assert h.list("g/") == ["g/index.html", "g/limits.txt", "g/manifest.bin", "g/picks.las"]
    assert h.host_name("g/manifest.bin") == MANIFEST and h.host_name("other/manifest.bin") is None
    assert h.plain_copy("g/picks.las") == 6 and h.plain_copy("g/manifest.bin") is None and h.plain_copy("g/index.html") is None
    h.delete_verified("g/picks.las")
    h.delete("g/limits.txt")
    assert sorted(b.f) == sorted([MANIFEST, "g/index.html", "other/manifest.bin", "manifest.bin"])

def test_a_folder_from_before_is_read_by_its_plain_names_and_a_write_says_what_was_stored():
    b, h = wrapped(**{"g/picks.las": b"old", "g/seen.txt": b"2026"})
    assert get(h, "g/picks.las") == b"old" and h.stat("g/picks.las") == 3 and get(h, "g/seen.txt") == b"2026" and h.stat("g/seen.txt") == 4
    assert [h.put_stream("g/" + n, io.BytesIO(b"ab"), content_type="t") for n in ("manifest.bin", "once.txt", "x")] == \
        [(2, "t"), (2 + len(HF.EXIT), "t"), (2, "t")]
    assert (HF.STATE_MAX, HF.SMALL_MAX, HF.PHOTO_MAX) == (65536, 33554432, 536870912)

@pytest.mark.parametrize("before,after", [(0o700, 0o711), (0o701, 0o711), (0o710, 0o711), (0o711, 0o711), (0o755, 0o755)])
def test_a_web_server_at_home_passes_through_and_the_marker_is_the_apps_alone(tmp_path, before, after):
    b, root, other = Host(), tmp_path / "g", tmp_path / "theirs"
    b.kind, b.public, b.root = "local", True, str(root)
    root.mkdir()
    (root / ".vault-root").write_text("")
    os.chmod(root / ".vault-root", 0o644)
    os.chmod(root, before)
    HF.open_base(b)
    assert root.stat().st_mode & 0o777 == after and (root / ".vault-root").stat().st_mode & 0o777 == 0o600
    other.write_text("x")
    os.chmod(other, 0o644)
    (root / ".vault-root").unlink()
    os.symlink(other, root / ".vault-root")
    HF.open_base(b)
    assert other.stat().st_mode & 0o777 == 0o644

def test_a_folder_whose_key_cannot_be_read_keeps_its_plain_names():
    def broken(_folder):
        raise RuntimeError("locked")
    for proof in (broken, lambda f: "not a proof", lambda f: None):
        b = Host()
        h = HF.HostFiles(b, proof)
        put(h, "g/manifest.bin", b"x")
        assert list(b.f) == ["g/manifest.bin"] and h.list() == ["g/manifest.bin"] and get(h, "g/manifest.bin") == b"x"

def test_what_the_host_sends_back_is_capped():
    b = Host(**{"a": b"12345"})
    assert HF.read_capped(b, "a", 5) == b"12345" and HF.read_capped(b, "none", 5) is None
    with pytest.raises(HF.TooBig):
        HF.read_capped(b, "a", 4)
    b.stat = lambda n: 1
    assert HF.read_capped(b, "a", 5) == b"12345"
    with pytest.raises(HF.TooBig):
        HF.read_capped(b, "a", 4)

def test_moving_to_the_host_names_and_back():
    files = {"g/manifest.bin": b"m", "g/picks.las": b"p", "g/limits.txt": b"days=1\n", "g/index.html": b"page"}
    b, h = wrapped(**files)
    assert HF.relayout(h, "g", remove=False) == [] and b.f["g/picks.las"] == b"p" == b.f[PICKS]
    b.f["g/picks.las"], b.f[PICKS] = b"p older", b"p newer"
    assert sorted(HF.relayout(h, "g")) == ["limits.txt", "manifest.bin", "picks.las"]
    assert b.f == {MANIFEST: b"m", PICKS: b"p newer", "g/limits.php": HF.EXIT + b"days=1\n", "g/index.html": b"page"}
    b.f[PICKS] = b"p"
    assert sorted(HF.unlayout(h, "g")) == ["limits.txt", "manifest.bin", "picks.las"] and b.f == files
    assert HF.relayout(b, "g") == [] == HF.unlayout(b, "g") and b.f == files

@pytest.mark.parametrize("move,first", [(HF.relayout, "g/picks.las"), (HF.unlayout, PICKS)])
def test_a_write_that_lands_during_the_move_is_never_lost(move, first):
    b, h = wrapped(**{first: b"one"})
    real, reads = b.get_stream, []

    def get_stream(name, w):
        if name == first:
            reads.append(name)
            if len(reads) == 2:
                b.f[first] = b"two"
        real(name, w)
    b.get_stream = get_stream
    assert move(h, "g") == [] and b.f[first] == b"two"

def test_the_galleries_folder_is_kept_from_being_listed():
    both = {"index.html": b"", ".htaccess": HF.BASE_HTACCESS_TEXT}
    b = Host()
    assert HF.guard_base(b) is True and b.f == both
    b = Host(**{"index.html": b"", ".htaccess": b"Options -Indexes\n"})
    assert HF.guard_base(b) is True and b.f == both
    for own in ({"index.html": b"my site"}, {"index.php": b""}, {"index.shtml": b"x"}, {"index.cgi": b"x"}, {"default.htm": b"x", "index.html": b""}):
        b = Host(**own)
        assert HF.guard_base(b) is True and b.f == own and b.log == []
    b = Host(**{".htaccess": b"mine"})
    assert HF.guard_base(b) is True and b.f == {".htaccess": b"mine", "index.html": b""}
    b.kind = "s3"
    assert HF.guard_base(b) is False

BASE = "https://studio.example/g/"

def answering(monkeypatch, fn):

    monkeypatch.setattr(HC, "HTTP", lambda method, url, headers=None, data=None: (lambda r: (r[0], r[2] if len(r) > 2 else {}, r[1]))(
        fn(url[len(BASE):])))

def served(h, but=()):

    def f(path):
        if path.endswith("orders/"):
            return 403, b""
        data = h.f.get(path)
        return (404, b"") if data is None else (403, b"") if any(x in path for x in but) else (200, data)
    return f

@pytest.mark.parametrize("but,holds", [((".bin", ".las", "limits"), True), ((".las", "limits"), False), ((".bin", "limits"), False),
                                       ((".bin", ".las"), False), ((), False)])
def test_the_gate_holds_only_when_every_sealed_file_is_refused(monkeypatch, but, holds):
    h = Host()
    answering(monkeypatch, served(h, but))
    assert HC.gate_holds(h, BASE) is holds and h.f == {}

def test_the_gate_does_not_hold_where_the_orders_folder_is_listed(monkeypatch):
    h = Host()
    ok = served(h, (".bin", ".las", "limits"))
    answering(monkeypatch, lambda p: (200, b"<a>1.las</a>") if p.endswith("orders/") else ok(p))
    assert HC.gate_holds(h, BASE) is False

def test_a_host_that_does_not_answer_says_nothing_about_its_gate(monkeypatch):
    def down(_path):
        raise OSError("no")
    answering(monkeypatch, down)
    assert HC.gate_holds(Host(), BASE) is None and HC.htaccess_honored(Host(), BASE) is None and HC.folder_lists(Host(), BASE) is None
    full = Host()
    full.put_stream = lambda *a, **k: down("")
    assert HC.gate_holds(full, BASE) is None and HC.htaccess_honored(full, BASE) is None and HC.folder_lists(full, BASE) is None

@pytest.mark.parametrize("status,body,holds", [(200, b"sealed", False), (401, b"", True), (403, b"", True)])
def test_a_live_gallery_is_asked_for_its_manifest_by_its_host_name(monkeypatch, status, body, holds):
    key, asked, h = b"k" * 32, [], Host()
    answering(monkeypatch, lambda p: asked.append(p) or (status, body))
    assert HC.gate_holds(h, BASE, ("gid", key)) is holds
    assert asked == ["gid/" + HF.name_for(HF.proof_of(key), "manifest.bin")] and h.log == []

@pytest.mark.parametrize("status,says", [(401, True), (403, True), (200, False), (404, None), (500, None)])
def test_htaccess_is_followed_only_where_it_refuses(monkeypatch, status, says):
    h = Host()
    answering(monkeypatch, lambda p: (status, b"lumen aureum check\n"))
    assert HC.htaccess_honored(h, BASE) is says and h.f == {}

def test_a_listing_is_known_by_the_folder_put_there(monkeypatch):
    h = Host()
    answering(monkeypatch, lambda p: (200, " ".join(h.f).encode()))
    assert HC.folder_lists(h, BASE) is True and h.f == {}
    for a in ((200, b"a page"), (403, b""), (404, b"")):
        answering(monkeypatch, lambda p, a=a: a)
        assert HC.folder_lists(h, BASE) is False

def php(**k):
    return dict(dict(la=1, php="8.3.1", sha256=True, gcm=True, openssl=True, opcache_enable="", ra="203.0.113.9"), **k)

@pytest.mark.parametrize("info,kind,version", [(php(), "ok", "8.3"), (php(php="7.4.0"), "ok", "7.4"), (php(php="7.3.33"), "old", "7.3"),
                                               (php(sha256=False), "old", "8.3"), (php(php=""), "unreachable", ""), (php(la=2), "unreachable", ""),
                                               ([], "unreachable", "")])
def test_what_the_php_probe_makes_of_an_answer(monkeypatch, info, kind, version):
    h = Host()
    answering(monkeypatch, lambda p: (200, json.dumps(info).encode()))
    p = HC.probe(h, BASE)
    assert (p.kind, p["version"]) == (kind, version) and h.f == {}

def test_php_sent_back_as_text_and_other_answers(monkeypatch):
    h = Host()
    answering(monkeypatch, lambda p: (200, h.f[p]))
    assert HC.probe(h, BASE).kind == "none"
    answering(monkeypatch, lambda p: (404, b""))
    assert HC.probe(h, BASE).kind == "unreachable" and "404" in HC.probe(h, BASE)["detail"]
    answering(monkeypatch, lambda p: (301, b"", {"location": "https://www.studio.example/g/" + p}))
    assert HC.probe(h, BASE)["redirect"] == dict(status=301, to="https://www.studio.example/g/", same=True)
    answering(monkeypatch, lambda p: (302, b"", {"location": "https://user@studio.example/g/" + p}))
    assert HC.probe(h, BASE)["redirect"] == dict(status=302, to="", same=False, bad=True)

def test_how_long_a_replaced_script_may_keep_running():
    def w(**k):
        return HC.door_wait(dict(opcache_enable="1", **k))
    assert HC.door_wait({}) == 2 and w(validate_timestamps="0") == 62 and w(revalidate_freq="60") == 62 and w(revalidate_freq="0") == 2
    assert w(revalidate_freq="-5") == 2 and w(revalidate_freq="often") == 4 and w() == 2

def test_a_proxy_is_seen_by_its_headers_or_by_requests_from_the_host_itself():
    assert HC.proxied(php(fwd=["HTTP_VIA", "HTTP_OTHER", 7]), BASE) == "it passed on Via"
    assert HC.proxied(php(ra="127.0.0.1"), BASE) == "every request reaches it from its own machine"
    assert HC.proxied(php(ra="127.0.0.1"), "http://localhost:8080/") == "" == HC.proxied(php(ra="::1"), "http://[::1]/")
    assert HC.proxied(php(), BASE) == "" == HC.proxied(php(ra="?"), BASE)

def test_the_new_scripts_are_proved_by_both_answers(monkeypatch):
    slept, said = [], dict(picks=(400, "2"), gate=(404, "2"))

    def sleep(seconds):
        slept.append(seconds)
        assert len(slept) < 5, "still asking"
    monkeypatch.setattr(HC, "SLEEP", sleep)

    def http(method, url, headers=None, data=None):
        st, v = said["picks" if "picks.php" in url else "gate"]
        assert (method, data) == (("POST", b"") if "picks.php" in url else ("GET", None)) and (headers is None) == (method == "GET")
        return st, {"x-host-scripts": v}, b""
    monkeypatch.setattr(HC, "HTTP", http)
    assert HC.door_closed(BASE, "g", "2") is True and slept == []
    for k, bad in (("picks", (400, "1")), ("picks", (200, "2")), ("gate", (404, "1")), ("gate", (200, "2"))):
        good, said[k] = said[k], bad
        assert HC.door_closed(BASE, "g", "2", wait=5, limit=4) is False
        said[k] = good
    assert slept == []
    at = [100.0]
    monkeypatch.setattr(HC, "time", type("T", (), dict(monotonic=staticmethod(lambda: at[0]))))
    monkeypatch.setattr(HC, "SLEEP", lambda s: (sleep(s), at.__setitem__(0, at[0] + s)))
    said["gate"] = (404, "1")
    assert HC.door_closed(BASE, "g", "2", wait=2, limit=6) is False and slept == [2, 2, 2]

    def down(*_a, **_k):
        raise OSError("no")
    monkeypatch.setattr(HC, "HTTP", down)
    assert HC.door_closed(BASE, "g", "2") is False is HC.script_answers(BASE, "2")

def test_one_script_answers_as_the_new_ones(monkeypatch):
    for st, v, ok in ((405, "2", True), (405, "1", False), (200, "2", False), (405, "", False)):
        monkeypatch.setattr(HC, "HTTP", lambda method, url, st=st, v=v: (st, {"x-host-scripts": v} if v else {}, b""))
        assert HC.script_answers(BASE + "inquiry.php", "2") is ok

def test_the_gate_check_is_not_misled_by_a_web_servers_own_pages(monkeypatch):

    h = Host()
    ok = served(h, (".bin", ".las", "limits"))
    answering(monkeypatch, lambda p: (200, b"Welcome") if p.endswith(("orders/", "limits.php")) else ok(p))
    assert HC.gate_holds(h, BASE) is True
    answering(monkeypatch, lambda p: (200, b"") if p.startswith("gid/") else ok(p))
    assert HC.gate_holds(h, BASE, ("gid", b"k" * 32)) is True

def test_each_kind_of_answer_to_the_probe(monkeypatch):
    h = Host()
    for body in (b" <?php echo 1;", b"text PHP_VERSION text"):
        answering(monkeypatch, lambda p, body=body: (200, body))
        assert HC.probe(h, BASE).kind == "none"
    answering(monkeypatch, lambda p: (200, json.dumps(php()).encode()))
    assert HC.probe(h, BASE)["full"] == "8.3.1"
    for st, sent_on in ((299, False), (300, True), (399, True), (400, False)):
        answering(monkeypatch, lambda p, st=st: (st, b"", {"location": "https://www.studio.example/g/" + p}))
        assert (HC.probe(h, BASE)["redirect"] is not None) is sent_on, st

@pytest.mark.parametrize("base,to,same", [
    ("http://studio.example/g/", "https://studio.example/g/p.php", True), ("http://studio.example:80/g/", "http://studio.example/g/p.php", True),
    ("https://studio.example/g/", "https://studio.example:443/g/p.php", True), ("https://studio.example/g/", "https://studio.example:8443/g/p.php", False),
    ("https://studio.example/g/", "http://studio.example/g/p.php", False), ("https://studio.example/g/", "https://other.example/g/p.php", False),
    ("https://studio.example/g/", "https://studio.example/h/p.php", False), ("https://studio.example/g/", "https://studio.example/g/p.php", False),
    ("https://studio.example/g/", "https://www.studio.example/g/p.php?a=1", False), ("https://studio.example/g/", "https://www.studio.example/g/p.php#a", False),
    ("https://studio.example/g/", "https://www.studio.example/", False)])
def test_where_a_redirect_leads(base, to, same):
    got = HC.redirect_of(base, "p.php", 301, {"location": to})
    assert got == dict(status=301, to=to[:-5] if same else to, same=same)

