import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_162_browser import BASE, _tab, browser, env

MENUS = """
<div id="t">
  <details class="ui-more ui-topic-more" id="m1"><summary>More&hellip;</summary><div class="ui-more-pop"><p id="in1">One</p></div></details>
  <details class="ui-more ui-topic-more" id="m2"><summary>More&hellip;</summary><div class="ui-more-pop"><p>Two</p></div></details>
  <details class="closemenu" id="m3"><summary>&hellip;</summary><div class="cm-pop"><p>Three</p></div></details>
  <details class="fold" id="f1"><summary>A fold</summary><p>Folded text</p></details>
  <p id="away" style="padding:40px">Somewhere else on the page</p>
</div>"""

def _open(p):
    return p.evaluate("[...document.querySelectorAll('#t details[open]')].map(d => d.id)")

def test_menus_close_on_a_click_away_and_only_one_is_open(browser, env):
    A, c = env
    ctx, p = _tab(browser, c)
    try:
        p.goto(BASE + "/")
        p.evaluate("html => document.body.insertAdjacentHTML('afterbegin', html)", MENUS)
        p.click("#f1 > summary")
        p.click("#m1 > summary")
        assert _open(p) == ["m1", "f1"]
        p.click("#in1")
        assert _open(p) == ["m1", "f1"]
        p.click("#away")
        assert _open(p) == ["f1"]
        p.click("#m1 > summary")
        p.click("#m2 > summary")
        assert _open(p) == ["m2", "f1"]
        p.click("#m3 > summary")
        assert _open(p) == ["m3", "f1"]
        p.click("#m3 > summary")
        assert _open(p) == ["f1"]
    finally:
        ctx.close()

