import base64
import hashlib
import json
import os
import re
import sys

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, las1_seal_studio, signed_in_client
from test_studio_inquiries import GOOD, put_inquiry
from test_studio_page import E, setting, switch_on, wait

from latens_arca import signata

@pytest.fixture
def studio(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries"), ("CRM_SITE_ROOT", "site")):
        monkeypatch.setenv(k, str(tmp_path / v))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    con = A.connect()
    for k, v in (("photographer_name", "Pat Lens"), ("business_email", "hello@example.com"),
                 ("gallery_base_url", "https://www.example.com/g/")):
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (k, v))
    con.commit()
    con.close()
    web = tmp_path / "web"
    (web / "g").mkdir(parents=True)
    (web / "g" / ".vault-root").write_text("")
    from vault import web as VW
    cfg = VW.config()
    cfg["gallery_host"] = {"type": "local", "path": str(web / "g")}
    VW.write_config(cfg)
    from plugins import studio_page as S
    return A, c, S, web

def _p256_pem():
    k = ec.generate_private_key(ec.SECP256R1())
    pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                          serialization.NoEncryption()).decode()
    raw = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return pem, raw

def _upload(A, c, S):
    switch_on(c)
    c.post("/settings/studio-page/upload", environ_base=E)
    wait(S)
    assert setting(A, "site_state") == "up", setting(A, "site_error")

def test_a_new_studio_publishes_only_its_p384_key(studio):
    A, c, S, web = studio
    _upload(A, c, S)
    pem = setting(A, "studio_key_p384")
    k = serialization.load_pem_private_key(pem.encode(), password=None)
    assert isinstance(k.curve, ec.SECP384R1)
    assert setting(A, "site_inquiry_key") is None
    pub = S.inquiry_public(pem)
    raw = base64.urlsafe_b64decode(pub + "==")
    assert len(pub) == 130 and len(raw) == 97
    contact = (web / "contact" / "index.html").read_text()
    assert f'data-key="{pub}"' in contact
    kid = hashlib.sha384(raw).hexdigest()[:16]
    assert f"$KID = '{kid}';" in (web / "inquiry.php").read_text() and S.kid_hex(pub) == kid
    import plugin_install as P
    con = A.connect()
    try:
        assert P.plugin_key(con) == pub
    finally:
        con.close()
    assert c.get("/settings/studio-page", environ_base=E).get_data(as_text=True).count('id="inq-old"') == 0

def test_an_updated_studio_still_opens_what_was_sealed_to_its_p256_key(studio):

    A, c, S, web = studio
    pem256, raw256 = _p256_pem()
    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES ('site_inquiry_key', ?)", (pem256,))
    con.commit()
    con.close()
    _upload(A, c, S)
    assert setting(A, "site_inquiry_key") == pem256
    contact = (web / "contact" / "index.html").read_text()
    pub = S.inquiry_public(setting(A, "studio_key_p384"))
    assert f'data-key="{pub}"' in contact and base64.urlsafe_b64encode(raw256).rstrip(b"=").decode() not in contact
    body = json.dumps(dict(GOOD, id="cd" * 16, name="Before The Update")).encode()
    old = put_inquiry(web, las1_seal_studio(raw256, 3, body))
    relabeled = las1_seal_studio(raw256, 3, json.dumps(dict(GOOD, id="ef" * 16, name="Relabeled")).encode())
    relabeled = put_inquiry(web, b"LAS2" + relabeled[4:] + bytes(64))
    new = put_inquiry(web, S.seal_inquiry(pub, dict(GOOD, name="After The Update")))
    res = A.app.config["studio_page_collect"]()
    assert res == dict(added=2, dropped=0, bad=1), res
    assert not old.exists() and not new.exists() and not relabeled.exists()
    page = c.get("/", environ_base=E).get_data(as_text=True)
    assert "Before The Update" in page and "After The Update" in page and "Relabeled" not in page

def test_settings_asks_for_upload_while_the_form_on_the_host_is_an_earlier_one(studio):
    A, c, S, web = studio
    _upload(A, c, S)
    page = c.get("/settings/studio-page", environ_base=E).get_data(as_text=True)
    assert 'id="inq-old"' not in page

    old = re.sub(r"(?m)^\$KID = '[0-9a-f]{16}';", "$KID = '" + "0" * 16 + "';", (web / "inquiry.php").read_text())
    (web / "inquiry.php").write_text(old)
    con = A.connect()
    con.execute("UPDATE studio_files SET sha256=?, size=? WHERE name='inquiry.php'",
                (hashlib.sha256(old.encode()).hexdigest(), len(old.encode())))
    con.commit()
    con.close()
    page = c.get("/settings/studio-page", environ_base=E).get_data(as_text=True)
    assert 'id="inq-old"' in page and "Press Upload to bring it up to date." in page
    _upload(A, c, S)
    assert 'id="inq-old"' not in c.get("/settings/studio-page", environ_base=E).get_data(as_text=True)

def _put_form(A, web, text):

    (web / "inquiry.php").write_text(text)
    con = A.connect()
    con.execute("UPDATE studio_files SET sha256=?, size=? WHERE name='inquiry.php'",
                (hashlib.sha256(text.encode()).hexdigest(), len(text.encode())))
    con.commit()
    con.close()

def test_a_form_that_differs_only_in_its_script_set_asks_for_nothing(studio):

    A, c, S, web = studio
    _upload(A, c, S)
    now = (web / "inquiry.php").read_text()
    page = lambda: c.get("/settings/studio-page", environ_base=E).get_data(as_text=True)
    for n in ("1.8.0", "1.9.0"):
        old = re.sub(r"X-Host-Scripts: [0-9.]+", "X-Host-Scripts: " + n, now)
        assert old != now
        _put_form(A, web, old)
        assert 'id="inq-old"' not in page(), n
    put_inquiry(web, S.seal_inquiry(S.inquiry_public(setting(A, "studio_key_p384")), GOOD))
    assert A.app.config["studio_page_collect"]() == dict(added=1, dropped=0, bad=0)
    assert (web / "inquiry.php").read_text() == old
    _put_form(A, web, old.replace("$WORK_SHARED = ", "$WORK_SHARED = 1", 1))
    assert "$WORK_SHARED = 1" in (web / "inquiry.php").read_text() and 'id="inq-old"' in page()
    _put_form(A, web, re.sub(r"X-Host-Scripts: [0-9.]+", "X-Host-Scripts: 1.6.7", now))
    assert 'id="inq-old"' in page()

def test_print_offers_and_orders_use_the_p384_key(studio):

    A, c, S, web = studio
    pem256, raw256 = _p256_pem()
    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES ('site_inquiry_key', ?)", (pem256,))
    con.commit()
    con.close()
    import studiokey
    con = A.connect()
    get_, add_ = studiokey.db_access(con)
    pem = studiokey.current_pem(get_, add_)
    keys = studiokey.opening_keys(get_)
    con.close()
    raw = studiokey.public_raw(pem)
    assert len(raw) == 97 and set(keys) == {signata.kid_of(raw), signata.kid_of(raw256)}
    import printorders
    gid = "g-" + "A" * 23
    env = printorders.seal_order(dict(v=1, oid="1" * 32), raw, gid, bytes(32))
    assert env[:4] == b"LAS2" and len(env) in printorders.PAD_SIZES
    assert json.loads(signata.open_studio("print-order", keys, env, gid=gid, link_key=bytes(32)))["oid"] == "1" * 32
    with pytest.raises(signata.SealedError):
        printorders.seal_order(dict(v=1, oid="2" * 32), raw256, gid, bytes(32))
    assert re.fullmatch(r"[0-9a-f]{16}", signata.kid_of(raw).hex())

