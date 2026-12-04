import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client
import helpers_arca as H

def test_the_choices_and_the_default():
    import arca
    assert arca.ARCA_WORDS == 10 and arca.ARCA_WORD_CHOICES == (10, 12, 14)
    assert len(arca.new_passphrase().split(" ")) == 10

@pytest.mark.parametrize("n", [10, 12, 14])
def test_each_length_makes_that_many_listed_words(n):
    import arca
    from plugins import gallery as G
    seen = set()
    for _ in range(10):
        w = arca.new_passphrase(n)
        parts = w.split(" ")
        assert len(parts) == n and all(p in G.CODEWORD_SET for p in parts) and G.norm_codeword(w) == w
        seen.add(w)
    assert len(seen) == 10

@pytest.mark.parametrize("bad", [0, 5, 7, 9, 11, 13, 15, 20, -10, "10", 10.0, True, None])
def test_any_other_length_is_refused_when_making_one(bad):
    import arca
    with pytest.raises(ValueError):
        arca.new_passphrase(bad)

@pytest.mark.parametrize("stored,want", [(None, 10), ("", 10), ("10", 10), ("12", 12), (" 14 ", 14), ("8", 10),
                                         ("9", 10), ("11", 10), ("16", 10), ("ten", 10), ("12; drop", 10)])
def test_a_stored_value_reads_as_a_choice_or_the_default(stored, want):
    import arca
    assert arca.words_setting(stored) == want

@pytest.mark.parametrize("bad", ["8", "9", "11", "20", "ten"])
def test_a_settings_file_with_another_length_is_refused(bad):
    import settings_io
    with pytest.raises(settings_io.ImportProblem):
        settings_io.parse(json.dumps({"lumen_aureum_settings": 1, "settings": {"arca_words": bad}}), {})
    got = settings_io.parse(json.dumps({"lumen_aureum_settings": 1, "settings": {"arca_words": "12"}}), {})
    assert got[0]["arca_words"] == "12"

@pytest.fixture
def studio(tmp_path, monkeypatch):
    H.env_vars(tmp_path, monkeypatch)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    return A, c

def stored(A):
    con = A.connect()
    try:
        r = con.execute("SELECT value FROM settings WHERE key='arca_words'").fetchone()
        return r[0] if r else None
    finally:
        con.close()

def test_the_setting_saves_refuses_and_is_fixed_per_session(studio):
    A, c = studio
    p = c.get("/settings?tab=branding", environ_base=H.E).get_data(as_text=True)
    for w in ("Passphrase length", "10 words (recommended)", "12 words", "14 words", "Longer is stronger"):
        assert w in p, w
    assert 'name="arca_words" value="10" checked' in p
    _h, s10 = H.new_arca_session(A, c, name="Ten")
    assert len(H.word(A, s10).split(" ")) == 10
    c.post("/settings?tab=branding", data={"arca_words_posted": "1", "arca_words": "12", "form_id": "arca-words"},
           environ_base=H.E)
    assert stored(A) == "12"
    assert 'name="arca_words" value="12" checked' in c.get("/settings?tab=branding", environ_base=H.E).get_data(as_text=True)
    _h, s12 = H.new_arca_session(A, c, name="Twelve")
    assert len(H.word(A, s12).split(" ")) == 12
    for bad in ("8", "9", "11", "16", "", "ten"):
        c.post("/settings?tab=branding", data={"arca_words_posted": "1", "arca_words": bad, "form_id": "arca-words"},
               environ_base=H.E)
        assert stored(A) == "12", bad
    c.post("/settings?tab=branding", data={"credit_posted": "1", "credit": "1", "form_id": "credit"}, environ_base=H.E)
    assert stored(A) == "12"
    w10, w12 = H.word(A, s10), H.word(A, s12)
    c.post("/settings?tab=branding", data={"arca_words_posted": "1", "arca_words": "14", "form_id": "arca-words"},
           environ_base=H.E)
    _h, s14 = H.new_arca_session(A, c, name="Fourteen")
    assert len(H.word(A, s14).split(" ")) == 14
    assert (H.word(A, s10), H.word(A, s12)) == (w10, w12)
    with A.app.test_request_context():
        A.x("UPDATE settings SET value='7' WHERE key='arca_words'")
        A.db().commit()
    _h, s7 = H.new_arca_session(A, c, name="Damaged")
    assert len(H.word(A, s7).split(" ")) == 10

def test_a_fourteen_word_letter_and_file(studio, tmp_path, monkeypatch):

    import arca
    from plugins.letters import word_lines
    A, c = studio
    monkeypatch.setattr(A, "html_pdf", lambda html, name: html)
    c.post("/settings?tab=branding", data={"arca_words_posted": "1", "arca_words": "14", "form_id": "arca-words"},
           environ_base=H.E)
    _h, sid = H.new_arca_session(A, c)
    shots = H.photos(c, sid, 1)
    H.make(c, sid, "drive")
    (row,) = H.rows(A, sid)
    w = H.word(A, sid)
    lines = word_lines(w)
    assert [len(x.split(" ")) for x in lines] == [5, 5, 4] and " ".join(lines) == w
    letter = c.get(f"/letters/{sid}/sealed-file-letter.pdf?set={row['set_id']}", environ_base=H.E).get_data(as_text=True)
    assert "<br>".join(lines) in letter
    r = c.post(f"/session/{sid}/sealed-file/{row['set_id']}/download", data={"separate": "1", "part": "1"},
               environ_base=H.E)
    assert arca.open_arca(r.get_data(), w.upper())[1] == [b for _, b in shots]
    assert [len(x.split(" ")) for x in word_lines(" ".join(["w"] * 12))] == [4, 4, 4]
    assert [len(x.split(" ")) for x in word_lines(" ".join(["w"] * 10))] == [5, 5]

