import html as _html
import os
import re
import sys

import pytest
from latens_arca import absoluta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client
import helpers_arca as H
from test_arca_make import BANNED, CHECK_TEXT, WHY_COLLECT, WHY_COMMON, WHY_DRIVE

WHY_APART = ("The letter and the file reach you separately, so either one alone is useless to anyone else. "
             "The fingerprint below lets you confirm the file came from us, unchanged.")

@pytest.fixture
def studio(tmp_path, monkeypatch):
    H.env_vars(tmp_path, monkeypatch)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    monkeypatch.setattr(A, "html_pdf", lambda html, name: html)
    return A, c

def make(c, sid, route, separate):
    data = {"route": route, "size": "delivery", "which": "all"}
    if separate:
        data["separate_letter"] = "1"
    return c.post(f"/session/{sid}/sealed-file/make", data=data, environ_base=H.E)

def letter(c, sid, set_id, n=None):
    r = c.get(f"/letters/{sid}/sealed-file-letter.pdf?set={set_id}" + (f"&letter={n}" if n else ""), environ_base=H.E)
    assert r.status_code == 200
    raw = r.get_data(as_text=True)
    return raw, re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", _html.unescape(raw)))

def history(A, sid):
    return [a for a, _n, _w in H.history(A, sid)]

def test_the_choice_is_offered_ticked_for_a_collect_link(studio, tmp_path, monkeypatch):
    import arca_session
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    H.web_host(A, monkeypatch, tmp_path)
    p = c.get(f"/session/{sid}/sealed-file", environ_base=H.E).get_data(as_text=True)
    assert '<input type="checkbox" name="separate_letter" value="1" checked> Send the passphrase in a separate letter' in p
    assert arca_session.SEPARATE_TRADE in _html.unescape(p)
    assert "\u2014" not in arca_session.SEPARATE_TRADE and "whoever holds that letter holds everything" in arca_session.SEPARATE_TRADE

def test_two_letters_when_ticked(studio, tmp_path, monkeypatch):
    import arca_session
    from plugins.letters import word_lines
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    H.web_host(A, monkeypatch, tmp_path)
    make(c, sid, "collect", True)
    (col,) = H.rows(A, sid)
    w = H.word(A, sid)
    assert arca_session.HISTORY_SEPARATE in history(A, sid) and arca_session.HISTORY_ONE not in history(A, sid)
    p = c.get(f"/session/{sid}/sealed-file", environ_base=H.E).get_data(as_text=True)
    assert "Letter 1: the link and fingerprints" in p and "Letter 2: the passphrase" in p
    assert "Mail the two letters on different days, never in one envelope." in p
    link = f"https://www.example.com/g/{col['host_path'].split('/')[0]}/"

    raw, plain = letter(c, sid, col["set_id"], 1)
    assert link in raw and "<svg" in raw
    assert w not in plain and not any(ln in raw for ln in word_lines(w)) and 'class="word"' not in raw
    assert " ".join(absoluta.fp_groups(col["fingerprint"])[:6]) in plain
    assert "Your passphrase arrives separately, in its own letter." in plain
    assert "Type the passphrase from your other letter." in plain and "Type the passphrase below" not in plain
    assert WHY_COMMON[0].replace("this letter's passphrase", "your passphrase") in plain
    assert WHY_APART in plain and WHY_COMMON[1] not in plain
    assert WHY_COMMON[2] in plain and WHY_COLLECT in plain and CHECK_TEXT in plain
    assert "Why your photos come this way" in plain and "Check your file" in plain and "LETTER 1 OF 2" in plain
    from plugins.letters import SEALED_CLOUD
    assert SEALED_CLOUD in plain

    raw2, plain2 = letter(c, sid, col["set_id"], 2)
    assert "<br>".join(word_lines(w)) in raw2
    assert "https://" not in raw2 and "<svg" not in raw2 and "Sealed photos.html" not in plain2
    assert absoluta.fp_groups(col["fingerprint"])[0] not in plain2
    assert "This is the passphrase for the sealed file of your photos of" in plain2
    assert "The link to collect the file comes in a separate letter." in plain2
    assert "Don't keep this letter with the one that has the link" in plain2 and "LETTER 2 OF 2" in plain2
    assert "Why your photos come this way" not in plain2 and "Check your file" not in plain2
    for text in (plain, plain2):
        for bad in BANNED:
            assert bad not in text.lower(), bad

def test_one_letter_when_unticked(studio, tmp_path, monkeypatch):
    import arca_session
    from plugins.letters import word_lines
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    H.web_host(A, monkeypatch, tmp_path)
    make(c, sid, "collect", False)
    (col,) = H.rows(A, sid)
    w = H.word(A, sid)
    assert arca_session.HISTORY_ONE in history(A, sid) and arca_session.HISTORY_SEPARATE not in history(A, sid)
    p = c.get(f"/session/{sid}/sealed-file", environ_base=H.E).get_data(as_text=True)
    assert "Letter with the link and passphrase" in p and "Letter 2: the passphrase" not in p
    for n in (None, 2):
        raw, plain = letter(c, sid, col["set_id"], n)
        assert "<br>".join(word_lines(w)) in raw and "<svg" in raw and "Type the passphrase below" in plain
        assert all(w_ in plain for w_ in WHY_COMMON) and CHECK_TEXT in plain
        assert "arrives separately" not in plain and "LETTER 1 OF 2" not in plain
        assert "upload them automatically to iCloud Photos, Google Photos or OneDrive, outside our control." in plain

def test_the_drive_route_is_unchanged(studio, tmp_path, monkeypatch):
    import arca_session
    from plugins.letters import word_lines
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    make(c, sid, "drive", True)
    (drv,) = H.rows(A, sid)
    assert not any(a_ in (arca_session.HISTORY_ONE, arca_session.HISTORY_SEPARATE) for a_ in history(A, sid))
    raw, plain = letter(c, sid, drv["set_id"], 2)
    assert "<br>".join(word_lines(H.word(A, sid))) in raw and "Open the drive on a computer." in plain
    assert WHY_DRIVE in plain and all(w_ in plain for w_ in (WHY_COMMON[0], WHY_APART, WHY_COMMON[2])) and "OF 2" not in plain
    assert "upload them automatically to iCloud Photos, Google Photos or OneDrive" in plain

