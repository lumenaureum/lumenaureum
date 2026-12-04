import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_studio_page import E, add_own, env, jpeg_with_metadata, setting, switch_on

def test_the_studio_page_asks_as_a_page_publish_and_a_take_down(env):
    A, c, S, tmp, web = env
    switch_on(c)
    add_own(c, jpeg_with_metadata())
    held = []
    A.hooks.guards.setdefault("gallery_upload", []).append(lambda proceed, **kw: held.append((proceed, kw)) or True)
    try:
        c.post("/settings/studio-page/upload", environ_base=E)
        assert held[-1][1]["kind"] == "publish-page" and "Publish the studio page" in held[-1][1]["summary"]
        held[-1][0]()
        assert setting(A, "site_state") == "up", setting(A, "site_error")
        c.post("/settings/studio-page/take-down", environ_base=E)
        assert held[-1][1]["kind"] == "take-down-page" and held[-1][1]["remove"] is True
        assert held[0][1]["action_id"] != held[-1][1]["action_id"]
    finally:
        A.hooks.guards["gallery_upload"].pop()

