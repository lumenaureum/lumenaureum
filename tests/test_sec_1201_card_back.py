import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gallery_expiry import E, env

ROOT = Path(__file__).resolve().parent.parent

def test_the_card_route_never_sends_you_to_another_site(env):
    A, c, G, host = env
    for bad in ["/\\evil.example", "//evil.example", "https://evil.example", "/\t/evil.example"]:
        r = c.post("/session/1/gallery/card", data={"back": bad, "to": "zip"}, environ_base=E)
        loc = r.headers.get("Location", "")
        assert r.status_code == 302 and loc.startswith("/") and loc[1:2] not in ("/", "\\"), (bad, loc)

def test_no_hand_rolled_back_check_forgets_the_backslash():
    bad = []
    for p in ROOT.rglob("*.py"):
        if "tests" in p.parts or ".venv" in p.parts:
            continue
        for n, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
            if re.search(r"""startswith\(["']//["']\)""", line) and "\\\\" not in line:
                bad.append(f"{p.relative_to(ROOT)}:{n}")
    assert not bad, bad

