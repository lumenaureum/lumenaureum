import builtins
import importlib
import os
import queue
import sys
import threading
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

@pytest.fixture
def g(monkeypatch):
    import plugin_guard as G
    s = G._State()
    monkeypatch.setattr(G, "_S", s)
    monkeypatch.setattr(G, "_TL", threading.local())
    return G, s

def as_file(path):

    ns = {}
    exec(compile("def run(f, *a):\n    return f(*a)\n", str(path), "exec"), ns)
    return ns["run"]

def _gate(G):
    return G._who(sys._getframe())

def _here(G):
    return G._who(sys._getframe())

def test_a_bracketed_address_is_one_only_with_both_brackets(g):
    G, _s = g
    assert G._place("[::1]") == "::1" and G._place("[10.0.0.1]") == "10.0.0.1"
    assert G._place("[::1") is None
    assert G._place("x10.0.0.1]") is None

def test_a_wildcard_covers_a_label_never_the_bare_dot(g):
    G, _s = g
    assert G.under("p12.icloud.com", "icloud.com") is True
    assert G.under(".icloud.com", "icloud.com") is False
    assert G.under("icloud.com", "icloud.com") is False

def test_a_server_address_of_2000_characters_is_the_longest(g):
    G, _s = g
    base = "https://dav.example.com/"
    assert G.server_host(base + "p" * (2000 - len(base))) == "dav.example.com"
    with pytest.raises(ValueError):
        G.server_host(base + "p" * (2001 - len(base)))
    with pytest.raises(ValueError):
        G.server_host("https://dav.example.com/a b")
    with pytest.raises(ValueError):
        G.server_host("")

def test_a_server_address_is_never_a_wildcard(g):
    G, _s = g
    for a in ("*.example.com", "https://*.example.com/dav", "*.example.com:8443"):
        with pytest.raises(ValueError):
            G.server_host(a)
    assert G.server_host("https://dav.example.com:8443/remote.php") == "dav.example.com"

def test_network_is_a_list_of_at_most_20_places(g):
    G, _s = g
    assert G.check_network("api.example.com") == (None, "it is not a list")
    assert G.declaration('NETWORK = "api.example.com"\n')["problem"] == "it is not a list"
    twenty = [f"h{i}.example.com" for i in range(20)]
    assert G.check_network(twenty) == (twenty, "")
    assert G.check_network(twenty + ["h20.example.com"]) == (None, "it lists more than 20 places")

def test_a_ctx_call_is_the_app_only_with_its_own_globals(g, tmp_path):
    G, s = g
    run = as_file(tmp_path / "plug.py")
    s.files = {str(tmp_path / "plug.py"): "plug"}
    s.gates = {_gate.__code__: _gate.__globals__}
    assert run(_gate, G) is None
    forged = types.FunctionType(_gate.__code__, dict(_gate.__globals__))
    assert run(forged, G) == "plug"
    assert run(_here, G) == "plug"
    assert _here(G) is None

def test_a_helper_module_alone_acts_for_itself(g, tmp_path):
    G, s = g
    folder = tmp_path / "plugdir"
    s.files = {str(folder / "plug.py"): "plug"}
    s.dirs = (str(folder) + os.sep,)
    helper = as_file(folder / "helper.py")
    assert helper(_here, G) == "helper.py"
    assert as_file(folder / "plug.py")(helper, _here, G) == "plug"

def test_acting_is_none_while_the_hook_itself_is_busy(g, tmp_path):
    G, s = g
    run = as_file(tmp_path / "plug.py")
    s.files = {str(tmp_path / "plug.py"): "plug"}
    assert run(lambda: G._acting()) == "plug"
    G._TL.busy = True
    assert run(lambda: G._acting()) is None
    G._TL.busy = False
    s.files = {}
    assert run(lambda: G._acting()) is None

def test_refusing_wraps_a_function_for_the_app_and_refuses_it_to_a_plugin(g, tmp_path):
    G, s = g
    run = as_file(tmp_path / "plug.py")
    s.files = {str(tmp_path / "plug.py"): "plug"}

    def f(*a, **k):
        return "ran", a, k
    w = G._refusing("doing the thing", f)
    assert callable(w) and w._la_plugin_guard is True and w.__wrapped__ is f
    assert w(1, b=2) == ("ran", (1,), {"b": 2})
    with pytest.raises(G.Blocked) as e:
        run(w)
    assert "the plugin plug from doing the thing" in str(e.value)

def test_the_hook_is_busy_while_it_reads_a_named_place(g, tmp_path):
    G, s = g
    run = as_file(tmp_path / "plug.py")
    s.files = {str(tmp_path / "plug.py"): "plug"}
    s.allowed = {"plug": ("studio web host",)}
    seen = []
    s.places = lambda place, who: seen.append(getattr(G._TL, "busy", None)) or ["web.example.com"]
    assert run(G._hook, "socket.getaddrinfo", ("web.example.com", 443, 0, 0, 0, 0)) is None
    assert seen == [True] and G._TL.busy is False

def test_the_host_of_each_kind_of_event(g):
    G, _s = g
    assert G._host("socket.getnameinfo", (("1.2.3.4", 80), 0)) == "1.2.3.4"
    assert G._host("socket.getaddrinfo", ("api.example.com", 443, 0, 0, 0, 0)) == "api.example.com"
    assert G._host("socket.getaddrinfo", (None, 80, 0, 0, 0, 0)) is G._NO_HOST
    assert G._host("socket.connect", (object(), None)) is G._NO_HOST
    assert G._host("socket.connect", (object(), ("5.6.7.8", 443))) == "5.6.7.8"
    assert G._host("socket.connect", ()) == ""

def test_addresses_are_cached_and_looked_up_again_only_when_asked(g, monkeypatch):
    G, s = g
    import _socket
    calls = []

    def lookup(name, port):
        calls.append(name)
        if name.startswith("gone."):
            raise OSError("no such host")
        return [(2, 1, 6, "", ("93.184.216.34", 0))]
    monkeypatch.setattr(_socket, "getaddrinfo", lookup)
    assert G._addresses("a.example.test") == {"93.184.216.34"}
    assert G._addresses("a.example.test") == {"93.184.216.34"}
    assert G._addresses("gone.example.test") == frozenset()
    assert G._addresses("gone.example.test") == frozenset()
    assert calls == ["a.example.test", "gone.example.test"]
    s.cache["b.example.test"] = (time.monotonic() + 100, frozenset({"1.1.1.1"}))
    assert G._addresses("b.example.test") == {"1.1.1.1"} and "b.example.test" not in calls
    assert G._addresses("b.example.test", fresh=True) == {"93.184.216.34"} and calls[-1] == "b.example.test"

def test_a_named_place_is_read_once_a_minute_and_nothing_without_the_app(g):
    G, s = g
    assert G._named("studio web host") == set()
    s.allowed = {"plug": ("studio web host",)}
    assert G.allowed("plug", "web.example.com") is False
    calls = []
    s.places = lambda place, who: calls.append((place, who)) or ["Web.Example.com."]
    G.forget_places()
    assert G._named("studio web host") == {"web.example.com"}
    assert G._named("studio web host") == {"web.example.com"}
    assert calls == [("studio web host", "")]

def test_the_wildcard_names_kept_are_the_latest_64(g):
    G, s = g
    for i in range(65):
        G._note_wild("plug", f"h{i}.example.com")
    seen = s.wild["plug"]
    assert len(seen) == 64 and "h0.example.com" not in seen and "h1.example.com" in seen and "h64.example.com" in seen

def test_allowed_for_named_places_and_a_declared_name(g, monkeypatch):
    G, s = g
    import _socket

    def lookup(name, port):
        raise OSError("no network in this test")
    monkeypatch.setattr(_socket, "getaddrinfo", lookup)
    assert G.allowed("nobody", "x.example.com") is False
    s.places = lambda place, who: ["web.example.com"] if place == "studio web host" else []
    s.allowed = {"plug": ("studio web host",), "nets": ("intranet.example.test",)}
    s.cache["web.example.com"] = (time.monotonic() + 300, frozenset({"10.1.2.3"}))
    assert G.allowed("plug", "web.example.com") is True
    assert G.allowed("plug", "10.1.2.3") is True
    assert G.allowed("plug", "10.1.2.4") is False
    s.cache["intranet.example.test"] = (time.monotonic() + 300, frozenset({"10.0.0.5"}))
    assert G.allowed("nets", "intranet.example.test") is False
    assert G.allowed("nets", "intranet.example.test", lookup=True) is True

def test_a_refusal_is_counted_with_its_place_and_says_it(g):
    G, s = g
    with pytest.raises(G.Blocked) as e:
        G._refuse("plug", "socket.connect", "evil.example")
    assert "the plugin plug from connecting to evil.example: a plugin" in str(e.value)
    with pytest.raises(G.Blocked):
        G._refuse("plug", "socket.connect", "evil.example")
    b = G.blocks("plug")
    assert b["n"] == 2 and b["host"] == "evil.example" and b["what"] == "connecting to"
    assert s.queue.get_nowait()[:3] == ("plug", "connecting to", "evil.example")
    with pytest.raises(G.Blocked) as e:
        G._refuse("plug", "subprocess.Popen", "somewhere")
    assert "from running a program: a plugin" in str(e.value) and "somewhere" not in str(e.value)
    with pytest.raises(G.Blocked) as e:
        G._refuse("plug", "socket.connect", "")
    assert "from connecting to: a plugin" in str(e.value)

def test_the_line_counts_more_times_in_words(g):
    G, _s = g
    assert G.line("plug", "running a program", "").endswith("from running a program")
    assert G.line("plug", "running a program", "", 1).endswith(" (and 1 more time in the hour before)")
    assert G.line("plug", "running a program", "", 2).endswith(" (and 2 more times in the hour before)")

def test_history_is_one_line_per_place_an_hour(g, monkeypatch):
    G, s = g
    now = [10000.0]
    monkeypatch.setattr(G, "time", types.SimpleNamespace(time=lambda: now[0], monotonic=time.monotonic,
                                                         sleep=lambda x: None))
    written = []
    s.write = written.extend
    assert G.flush() == 0
    item = ("plug", "connecting to", "evil.example", 0)
    s.queue.put(item)
    s.queue.put(("plug", "running a program", "", 0))
    assert G.flush() == 2 and len(written) == 2
    now[0] = 10000.0 + 3599
    s.queue.put(item)
    assert G.flush() == 0 and len(written) == 2
    now[0] = 10000.0 + 3600
    s.queue.put(item)
    assert G.flush() == 1
    assert written[-1].endswith("connecting to evil.example: it did not declare it"
                                " (and 1 more time in the hour before)")

def test_history_that_cannot_be_written_is_kept_for_the_next_flush(g):
    G, s = g

    def locked(lines):
        raise RuntimeError("locked")
    s.write = locked
    s.queue.put(("plug", "running a program", "", 0))
    assert G.flush() == 0 and len(s.held) == 1 and s.logged == {}
    written = []
    s.write = written.extend
    assert G.flush() == 1 and len(written) == 1 and s.held == []

class _Stop(BaseException):
    pass

def test_the_history_thread_flushes_what_comes_in(g, monkeypatch):
    G, s = g
    monkeypatch.setattr(G, "time", types.SimpleNamespace(time=time.time, monotonic=time.monotonic,
                                                         sleep=lambda x: None))
    called = []

    def flush():
        called.append(1)
        raise _Stop()
    monkeypatch.setattr(G, "flush", flush)
    s.queue.put(("plug", "running a program", "", 0))
    with pytest.raises(_Stop):
        G._flush_loop()
    assert called == [1]

def test_the_history_thread_flushes_what_was_held_when_nothing_new_comes(g, monkeypatch):
    G, s = g
    called = []

    def flush():
        called.append(1)
        raise _Stop()

    class Quiet:
        n = 0

        def get(self, timeout=None):
            self.n += 1
            if self.n > 1:
                raise _Stop()
            raise queue.Empty

        def put(self, item):
            pass
    monkeypatch.setattr(G, "flush", flush)
    s.queue = Quiet()
    s.held = [("plug", "running a program", "", 0)]
    with pytest.raises(_Stop):
        G._flush_loop()
    assert called == [1]

def test_reset_empties_the_queue_and_what_was_held(g):
    G, s = g
    s.queue.put(("plug", "running a program", "", 0))
    s.queue.put(("plug", "running a program", "", 1))
    s.held = [("plug", "x", "", 0)]
    G.reset()
    assert s.queue.empty() and s.held == [] and s.logged == {}

def test_register_adds_one_hook_and_one_history_thread(g, monkeypatch, tmp_path):
    G, _s = g
    s = G._State()
    monkeypatch.setattr(G, "_S", s)
    s.native = True
    hooks, threads = [], []

    class T:
        def __init__(self, target=None, name=None, daemon=None):
            self.target, self.name, self.daemon, self.started = target, name, daemon, False
            threads.append(self)

        def start(self):
            self.started = True
    monkeypatch.setattr(sys, "addaudithook", hooks.append)
    monkeypatch.setattr(G, "threading", types.SimpleNamespace(Thread=T))
    G.register("plug", tmp_path / "plug.py", ["api.example.com"])
    G.register("other", tmp_path / "other.py", [])
    assert hooks == [G._hook]
    assert len(threads) == 1 and threads[0].started and threads[0].daemon is True
    assert threads[0].target is G._flush_loop
    assert s.installed is True and s.flusher is True
    assert G.watching() == {"plug": ("api.example.com",), "other": ()}

def test_a_watched_file_is_its_own_file_by_any_path_or_one_in_its_folder(g, tmp_path):
    G, s = g
    real = tmp_path / "plug.py"
    real.write_text("")
    link = tmp_path / "link.py"
    link.symlink_to(real)
    folder = tmp_path / "plugdir"
    s.files = {os.path.realpath(real): "plug"}
    s.dirs = (os.path.realpath(folder) + os.sep,)
    assert G.watched_file(real) is True
    assert G.watched_file(link) is True
    assert G.watched_file(str(link)) is True
    assert G.watched_file(folder / "helper.py") is True
    assert G.watched_file(tmp_path / "other.py") is False
    assert G.watched_file("") is False and G.watched_file(None) is False

@pytest.fixture
def unwrapped(g, monkeypatch):

    G, s = g
    _cffi_backend = pytest.importorskip("_cffi_backend")
    import cffi.api

    def bare(fn):
        while getattr(fn, "_la_plugin_guard", False):
            fn = fn.__wrapped__
        return fn
    monkeypatch.setattr(builtins, "__import__", G._REAL_IMPORT)
    monkeypatch.setattr(_cffi_backend, "load_library", bare(_cffi_backend.load_library))
    for attr in ("dlopen", "cdef"):
        monkeypatch.setattr(cffi.api.FFI, attr, bare(getattr(cffi.api.FFI, attr)))
    return G, s, _cffi_backend, cffi.api.FFI, {a: getattr(cffi.api.FFI, a) for a in ("dlopen", "cdef")}

def test_import_and_cffi_are_wrapped_once(unwrapped, monkeypatch):
    G, _s, backend, FFI, bare = unwrapped
    s = G._State()
    monkeypatch.setattr(G, "_S", s)
    load = backend.load_library
    G._watch_native()
    assert s.native is True
    assert builtins.__import__ is G._import
    assert backend.load_library._la_plugin_guard is True and backend.load_library.__wrapped__ is load
    for attr in ("dlopen", "cdef"):
        assert getattr(FFI, attr)._la_plugin_guard is True and getattr(FFI, attr).__wrapped__ is bare[attr]
    monkeypatch.setattr(builtins, "__import__", G._REAL_IMPORT)
    G._watch_native()
    assert builtins.__import__ is G._REAL_IMPORT
    monkeypatch.setattr(builtins, "__import__", G._import)
    monkeypatch.setattr(G, "_S", G._State())
    G._watch_native()
    assert builtins.__import__ is G._import
    assert backend.load_library.__wrapped__ is load
    for attr in ("dlopen", "cdef"):
        assert getattr(FFI, attr).__wrapped__ is bare[attr]

def test_a_state_from_before_native_was_watched_wraps_import(unwrapped, monkeypatch):
    G, _s, _backend, _FFI, _bare = unwrapped
    older = G._State()
    del older.native
    monkeypatch.setattr(G, "_S", older)
    G._watch_native()
    assert builtins.__import__ is G._import

def test_a_second_import_keeps_the_state_and_fills_in_what_an_older_one_lacks(monkeypatch):
    import plugin_guard as G0

    class Older:
        pass
    older = Older()
    older.files = {}
    monkeypatch.setattr(sys, "_lumenaureum_plugin_guard", older, raising=False)
    monkeypatch.delitem(sys.modules, "plugin_guard")
    G1 = importlib.import_module("plugin_guard")
    assert G1 is not G0 and G1._S is older and older.wild == {}
    kept = G1._State()
    kept.wild = {"plug": {"h.example.com": None}}
    monkeypatch.setattr(sys, "_lumenaureum_plugin_guard", kept)
    monkeypatch.delitem(sys.modules, "plugin_guard")
    G2 = importlib.import_module("plugin_guard")
    assert G2._S is kept and kept.wild == {"plug": {"h.example.com": None}}

