import hashlib
import html
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import legaltext as L
from test_300_plugin_install import E, NAME, add_file, studio
import test_plugin_license as TL

TEXT = """SAMPLE TOOL LICENSE
Version 1.1 - Effective 2026-12-22
Example Company LLC

1. Agreement. This license is between Example Company LLC ("we", "us") and
the person or business that obtained the plugin ("you"). By installing,
copying or using the plugin, you accept <this> license & its terms.

2. What you may not do. You may copy the plugin only as part of your own
backups. You may not:
  (a) copy, share, sell, rent, lend, sublicense or otherwise provide the
      plugin to anyone else; or
  (b) modify the plugin.
Anything else needs our written consent, which we give only in writing and
only for one studio.

10. NO WARRANTY. THE PLUGIN IS PROVIDED "AS IS", WITH ALL FAULTS AND
WITHOUT WARRANTY OF ANY KIND.
"""

def words(t):
    return " ".join(t.split())

def shown(body):

    part = body[body.index('id="terms-text"'):]
    part = part[part.index(">") + 1:part.index("</div>")]
    return words(html.unescape(re.sub(r"<[^>]+>", " ", part)))

def test_the_parts_are_the_sections_and_items_with_no_break_of_the_files():
    r = L.reading(TEXT)
    assert r[0] == dict(kind="lines", lines=["SAMPLE TOOL LICENSE", "Version 1.1 - Effective 2026-12-22",
                                             "Example Company LLC"])
    assert [(p["num"], p["name"]) for p in r if p["kind"] == "p"] == [
        ("1.", "Agreement."), ("2.", "What you may not do."), ("", ""), ("10.", "NO WARRANTY.")]
    (items,) = [p["items"] for p in r if p["kind"] == "list"]
    assert [i["mark"] for i in items] == ["(a)", "(b)"] and items[0]["text"].endswith("provide the plugin to anyone else; or")
    assert L.plain(r) == words(TEXT) and not any("\n" in str(p) for p in r)

@pytest.mark.parametrize("text", [
    "NAME    VERSION\nsample  1.0\n", "A title\n\n        an indented block\n        of its own\n", "a\tb", "", "  \n \n"])
def test_a_text_it_cannot_read_is_left_as_written(text):
    assert L.reading(text) is None

def test_lines_broken_on_purpose_stay_broken_and_a_copyright_line_is_no_list():
    r = L.reading("A long line that sets how wide the text of this file is, about seventy.\n\nExample Company\n1 Main "
                  "Street\nSpringfield\n\n(c) 2026 Example Company\n")
    assert r[1] == dict(kind="lines", lines=["Example Company", "1 Main Street", "Springfield"])
    assert r[2]["kind"] == "p" and r[2]["text"] == "(c) 2026 Example Company"

def test_before_adding_and_after_it_the_license_reads_well_and_the_file_is_what_is_kept(tmp_path, monkeypatch):
    TL.use_test_keys(monkeypatch)
    TL.use_license_key(monkeypatch)
    A, c = studio(tmp_path, monkeypatch)
    raw = TEXT.replace("\n", "\r\n").encode()
    _m, data = TL.package(terms=raw)
    r = add_file(A, c, TL.sealed_with(A, data, TL.lic(A)))
    body = r.get_data(as_text=True)
    assert shown(body) == words(TEXT) and "<pre" not in body and "&lt;this&gt; license &amp; its" in body
    assert "<p><b>1. Agreement.</b> This license is between" in body
    tok = re.search(r'name="token" value="([^"]+)"', body).group(1)
    c.post("/settings/plugins/accept", data=dict(token=tok, accept="1"), environ_base=E)
    con = A.connect()
    try:
        kept = con.execute("SELECT text, sha256 FROM plugin_terms").fetchone()
    finally:
        con.close()
    assert kept[0].encode() == raw and kept[1] == hashlib.sha256(raw).hexdigest()
    page = c.get(f"/settings/plugins/license/{NAME}", environ_base=E).get_data(as_text=True)
    assert shown(page) == words(TEXT) and "original=1" in page
    assert c.get(f"/settings/plugins/license/{NAME}?original=1", environ_base=E).get_data() == raw

def test_another_shape_shows_as_written(tmp_path, monkeypatch):
    TL.use_test_keys(monkeypatch)
    TL.use_license_key(monkeypatch)
    A, c = studio(tmp_path, monkeypatch)
    _m, data = TL.package(terms=b"NAME    VERSION\nsample  1.0 <b>\n")
    body = add_file(A, c, TL.sealed_with(A, data, TL.lic(A))).get_data(as_text=True)
    assert "legal-as-written" in body and "NAME    VERSION\nsample  1.0 &lt;b&gt;" in body

