import json
import sys
import urllib.parse
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from latens_arca import signata as S
import sealed_browser_page
import test_sealed_vectors_v2 as T

V1 = json.loads((ROOT / "tests" / "vectors" / "sealed-v1.json").read_text())

def _launch(kind):
    try:
        from playwright import sync_api
        pw = sync_api.sync_playwright().start()
    except Exception as e:
        pytest.skip(f"playwright is not available: {e}")
    try:
        return pw, getattr(pw, kind).launch()
    except Exception as e:
        pw.stop()
        pytest.skip(f"{kind} is not available: {e}")

@pytest.fixture(params=["chromium", "firefox"])
def browser_page(request, tmp_path):
    k = T.priv("recipient")
    f = tmp_path / "las2.html"
    f.write_text(sealed_browser_page.page(bytes.fromhex(T.K["recipient_public_hex"])))
    pw, br = _launch(request.param)
    try:
        pg = br.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(f.as_uri())
        pg.wait_for_function("window.__ready === true")
        assert pg.evaluate("isSecureContext && !!crypto.subtle")
        yield pg, k, errs
    finally:
        br.close()
        pw.stop()

def test_vectors_and_cross_in_the_browser(browser_page):
    pg, _k, errs = browser_page
    job, picks, g = T.cross_job()
    res = pg.evaluate("async ([v2, v1, job]) => ({ v2: await __H.vectors(v2), v1: await __H.vectors(v1), "
                      "cross: await __H.cross(job) })", [T.V, V1, job])
    assert res["v2"]["fail"] == [] and res["v2"]["pass"] > 150, res["v2"]["fail"]
    assert res["v1"]["fail"] == [] and res["v1"]["pass"] > 100, res["v1"]["fail"]
    T.check_cross(res["cross"], picks, g)
    assert not errs, errs

@pytest.mark.real_clock("the form waits 3 real seconds in the browser before it sends (no app clock is read)")
def test_the_real_inquiry_form_seals_las2_the_app_opens(browser_page):
    pg, k, errs = browser_page
    pg.wait_for_selector("#inq", state="visible")
    pg.fill("input[name=name]", "Zoë Ångström")
    pg.fill("input[name=email]", "zoe@example.org")
    pg.fill("textarea[name=message]", "Family photos in May? Café at noon.")
    pg.click("button[type=submit]")
    pg.wait_for_function("document.getElementById('inq-msg').textContent.length > 0", timeout=60000)
    assert pg.text_content("#inq-msg") == "Thanks, it was sent."
    posted = pg.evaluate("window.__posted")
    assert len(posted) == 1 and posted[0]["url"] == "inquiry.php"
    form = urllib.parse.parse_qs(posted[0]["body"])
    env = S.decode(form["d"][0], "inquiry")
    assert env[:5] == b"LAS2\x02" and env[7:15].hex() == T.K["kid_hex"]
    S.host_check(env, "inquiry", "", bytes.fromhex(T.K["kid_hex"]))
    data = json.loads(S.open_studio("inquiry", {bytes.fromhex(T.K["kid_hex"]): k}, env))
    assert data["name"] == "Zoë Ångström" and data["email"] == "zoe@example.org" and data["v"] == 1
    assert not errs, errs

@pytest.mark.real_clock("the form waits 3 real seconds in the browser before it sends (no app clock is read)")
def test_the_form_refuses_an_old_p256_key(tmp_path):

    k = ec.generate_private_key(ec.SECP256R1())
    from cryptography.hazmat.primitives import serialization as se
    raw = k.public_key().public_bytes(se.Encoding.X962, se.PublicFormat.UncompressedPoint)
    f = tmp_path / "old.html"
    f.write_text(sealed_browser_page.page(raw))
    pw, br = _launch("chromium")
    try:
        pg = br.new_page()
        pg.goto(f.as_uri())
        pg.wait_for_function("window.__ready === true")
        pg.fill("input[name=name]", "Ada")
        pg.fill("input[name=email]", "ada@example.org")
        pg.click("button[type=submit]")
        pg.wait_for_function("document.getElementById('inq-msg').textContent.length > 0", timeout=60000)
        assert pg.text_content("#inq-msg") == "It couldn't be sent."
        assert pg.evaluate("window.__posted.length") == 0 and pg.is_visible("#inq-alt")
    finally:
        br.close()
        pw.stop()

