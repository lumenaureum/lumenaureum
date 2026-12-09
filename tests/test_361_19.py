import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSS = re.sub(r"/\*.*?\*/", "", open(os.path.join(ROOT, "static", "style.css")).read(), flags=re.S)

def _rule(selector):
    m = re.search(r"(?m)^" + re.escape(selector) + r"\s*\{([^}]*)\}", CSS)
    assert m, selector
    return " ".join(m.group(1).split())

def test_match_this_device_swatch_splits_straight_down_the_middle():
    body = _rule(".sui-theme-auto")
    assert "linear-gradient(90deg" in body
    assert "50%" in body

    assert "#12100e" in body and "#f8f3e9" in body

def test_match_this_device_swatch_draws_no_mini_page():
    assert "display: none" in _rule(".sui-theme-auto::after")

def test_dark_and_light_swatches_unchanged():
    assert "#efe8da" in _rule(".sui-theme-light")
    assert "#1b1815" in _rule(".sui-theme-sw::after")

