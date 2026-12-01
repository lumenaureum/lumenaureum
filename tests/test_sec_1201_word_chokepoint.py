import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gallery_expiry import GID, env

def _no_host():
    raise AssertionError("the web host was touched")

@pytest.mark.parametrize("caps, words", [({}, "hasn't been checked"), (dict(kind="none"), "can't go there"),
                                         (dict(kind="ok", gate=False), "can't go there")])
def test_a_passphrase_gallery_never_goes_where_nothing_checks_it(env, monkeypatch, caps, words):
    A, c, G, host = env
    monkeypatch.setattr(G, "has_codeword", lambda gid: True)
    monkeypatch.setattr(G, "static_host", lambda: False)
    monkeypatch.setattr(G, "host_check_now", lambda: caps)
    monkeypatch.setattr(G, "gallery_host", _no_host)
    with pytest.raises(RuntimeError, match=words):
        G.upload_gallery(GID, 30, "2099-01-01")

def test_a_checked_host_with_a_gate_takes_it(env, monkeypatch):
    A, c, G, host = env
    monkeypatch.setattr(G, "has_codeword", lambda gid: True)
    monkeypatch.setattr(G, "static_host", lambda: False)
    monkeypatch.setattr(G, "host_check_now", lambda: dict(kind="ok", gate=True))
    G.upload_gallery(GID, 30, "2099-01-01")
    assert (host / GID / "index.html").is_file()

def test_without_a_passphrase_nothing_changes(env, monkeypatch):
    A, c, G, host = env
    monkeypatch.setattr(G, "has_codeword", lambda gid: False)
    monkeypatch.setattr(G, "host_check_now", lambda: {})
    G.upload_gallery(GID, 30, "2099-01-01")
    assert (host / GID / "index.html").is_file()
