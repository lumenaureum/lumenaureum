import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_studio_inquiries import GOOD, put_inquiry
from test_studio_page import E, env, setting, switch_on, wait

def test_added_inquiry_is_dated_when_it_arrived(env):
    A, c, S, tmp, web = env
    switch_on(c)
    c.post("/settings/studio-page/upload", environ_base=E)
    wait(S)
    pub = S.inquiry_public(setting(A, "studio_key_p384"))
    put_inquiry(web, S.seal_inquiry(pub, dict(GOOD, message="Family photos in the spring?")))
    assert A.app.config["studio_page_collect"]()["added"] == 1
    con = A.connect()
    rid = con.execute("SELECT id FROM studio_inquiry_review").fetchone()[0]
    con.execute("UPDATE studio_inquiry_review SET received='2026-11-28T11:07:41' WHERE id=?", (rid,))
    con.commit(); con.close()
    c.post("/settings/studio-page/inquiries/review", data={"do": "add", "id": str(rid)}, environ_base=E)
    con = A.connect()
    at = con.execute("SELECT at FROM log WHERE summary LIKE 'Inquiry from your website%' ORDER BY id DESC").fetchone()[0]
    con.close()
    assert at == "2026-11-28 11:07:41"

