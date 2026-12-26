import os
import re

import pytest

import pagemark as P

TEMPLATES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")
PAGE = """<!doctype html><html lang="en"><head><title>Agreement - Avery Sample</title><style>
  /* a note */ .page { color: #111; }
</style></head><body><div class="page"><img class="logo" src="data:image/png;base64,QUJD" alt="">
<h1>Second shooter agreement</h1><table class="facts"><tr><td>Fee</td><td>$1,300.00</td></tr></table>
<p>Avery Sample covers the <b>12 June</b> session.</p><ol start="2"><li>Bring a lens.</li><li>Be there at 9:30.</li></ol>
<p>Pay at <a href="https://pay.example.com/x">this page</a>.</p></div></body></html>"""

@pytest.mark.parametrize("change", [
    lambda h: re.sub(r"/\*.*?\*/", "", h, flags=re.S), lambda h: h + "\n\n", lambda h: h.replace("</div>", "</div>\n   \n"),
    lambda h: h.replace("<style>", "<style>body { margin: 2in }"), lambda h: h.replace('class="page"', 'class="sheet" id="p"'),
    lambda h: h.replace("<h1>", "<!-- the title --><h1>").replace("<tr>", "\n<tr>"), lambda h: h.replace("$1,300.00", "&#36;1,300.00"),
    lambda h: h.replace("<b>", "<strong>").replace("</b>", "</strong>"), lambda h: h.replace("</body>", "<script>var a = 'words';</script></body>")])
def test_how_it_is_written_never_counts(change):
    other = change(PAGE)
    assert other != PAGE and P.says(other) == P.says(PAGE) and not P.moved(P.says(PAGE), P.says(other))

@pytest.mark.parametrize("was, now", [
    ("$1,300.00", "$1,800.00"), ("Avery Sample covers", "Avery Simple covers"), ("12 June", "13 June"), ("9:30.", "9:30"), ("Bring a lens.", ""),
    ("<li>Bring a lens.</li><li>Be there at 9:30.</li>", "<li>Be there at 9:30.</li><li>Bring a lens.</li>"), ("QUJD", "QUJE"),
    ("pay.example.com/x", "pay.example.com/y"), ('start="2"', 'start="3"'), ("covers the", "covers not the"), ("Fee", "FEE"),
    ("$1,300.00", "$1 300.00")])
def test_what_it_says_or_carries_always_counts(was, now):
    other = PAGE.replace(was, now)
    assert other != PAGE and P.says(other) != P.says(PAGE) and P.moved(P.says(PAGE), P.says(other))

def test_a_value_in_another_format_is_never_said_to_have_changed():
    now = P.says(PAGE)
    assert now.startswith(P.FORMAT) and len(now) == len(P.FORMAT) + 64
    for kept in ("", None, "0" * 64, "says2:" + "0" * 64):
        assert not P.moved(kept, now)
    assert P.moved(now, "")

def test_the_value_of_a_page_is_the_same_on_every_python():

    page = PAGE + "<p>Caf\u00e9 &amp; S\u00f6hne&nbsp;&mdash; 5 &lt; 6<br/>&#8364;20 & more<!-- x --></p>"
    assert P.says(page) == "says1:62b0672ae71615a505404a5369c1a60743679b5b8abb971f5489946aceb73317"

def test_what_it_reads_of_a_page():
    assert P.said("<p>One <i>two</i>&nbsp;three</p><img src=' a.png '>") == [("word", "One"), ("word", "two"), ("word", "three"), ("img src", "a.png")]
    assert P.said("") == [] == P.said(None) and P.said("<style>p { content: 'x' }</style><!-- y -->") == []

def test_no_document_template_says_anything_in_a_style_only():

    for name in ("_doc_style.html", "studio_doc.html", "copyright_letter.html", "quote_doc.html", "_quote_accept.html", "agreement.html", "release.html"):
        text = open(os.path.join(TEMPLATES, name), encoding="utf-8").read()
        assert not re.search(r"content:\s*[\"'](?=[^\"']*\w)", text), name

