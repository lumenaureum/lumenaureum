import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gallery_expiry import GID, env

def _P(A):

    return A.app.view_functions["build_gallery"].__globals__

def _no_host():
    raise AssertionError("the web host was touched")

def _word(A, G, word, redo=0):

    con = A.connect()
    try:
        key = con.execute("SELECT key FROM galleries WHERE session_id=1").fetchone()[0]
        con.execute("UPDATE sessions SET gallery_codeword=? WHERE id=1", (word,))
        con.execute("UPDATE galleries SET ekey=?, cw_redo=? WHERE session_id=1", (G["codeword_key"](key, GID, word), redo))
        con.commit()
    finally:
        con.close()

@pytest.mark.parametrize("caps", [{}, dict(kind="none"), dict(kind="ok", gate=False), dict(kind="ok", gate=True)])
def test_a_made_passphrase_goes_up_on_any_host_checked_or_not(env, monkeypatch, caps):
    A, c, _G, host = env
    G = _P(A)
    _word(A, G, G["suggest_codeword"]())
    monkeypatch.setitem(G, "host_check_now", lambda: caps)
    G["upload_gallery"](GID, 30, "2099-01-01")
    assert (host / GID / "index.html").is_file()

@pytest.mark.parametrize("word", ["heron maple tide", "amber harbor willow lantern"])
def test_a_passphrase_not_made_here_never_goes_up(env, monkeypatch, word):
    A, c, _G, host = env
    G = _P(A)
    _word(A, G, word)
    monkeypatch.setitem(G, "gallery_host", _no_host)
    with pytest.raises(RuntimeError) as e:
        G["upload_gallery"](GID, 30, "2099-01-01")
    assert str(e.value) == G["NO_WORD"]

@pytest.mark.parametrize("word", ["", "heron maple tide"])
def test_a_flagged_gallery_never_goes_up_until_it_has_a_new_one(env, monkeypatch, word):
    A, c, _G, host = env
    G = _P(A)
    _word(A, G, word, redo=1)
    monkeypatch.setitem(G, "gallery_host", _no_host)
    with pytest.raises(RuntimeError) as e:
        G["upload_gallery"](GID, 30, "2099-01-01")
    assert str(e.value) == G["REDO_WORDS"]

def test_a_build_made_with_another_passphrase_is_refused(env, monkeypatch):
    A, c, _G, host = env
    G = _P(A)
    monkeypatch.setitem(G, "gallery_host", _no_host)
    word = G["suggest_codeword"]()
    _word(A, G, word)
    con = A.connect()
    con.execute("UPDATE sessions SET gallery_codeword=? WHERE id=1", (G["suggest_codeword"](),))
    con.commit()
    con.close()
    with pytest.raises(RuntimeError, match="passphrase changed after the gallery was built"):
        G["upload_gallery"](GID, 30, "2099-01-01")

