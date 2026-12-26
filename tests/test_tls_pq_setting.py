import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client
import helpers_arca as H

WARNING = ("Browsers without post-quantum connections, such as Safari on older Macs, won't be able to open your studio. "
           "Current Chrome, Edge and Firefox can.")

TIP = ("Connections to your studio are encrypted. Post-quantum encryption also protects them against future quantum "
       "computers. When this is on, browsers that cannot do it are refused. Most current browsers can.")

@pytest.fixture
def studio(tmp_path, monkeypatch):
    H.env_vars(tmp_path, monkeypatch)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    return A, c

def page(c):
    import html
    return html.unescape(c.get("/settings?tab=system", environ_base=H.E).get_data(as_text=True))

def audit(A):
    con = A.connect()
    try:
        return [r[0] for r in con.execute("SELECT action FROM audit ORDER BY id")]
    finally:
        con.close()

def test_off_by_default_with_the_plain_warning(studio):
    A, c = studio
    import gunicorn_tls
    p = page(c)
    assert "Require post-quantum connections" in p and WARNING in p
    assert 'id="f-tls_require_pq" name="tls_require_pq" value="1">' in p

    import re
    head = re.search(r'<div class="sui-switch-head">(.*?)</div>', p, re.S)
    assert head and 'id="f-tls_require_pq"' in head.group(1)
    assert re.search(r'</label><span class="qh"[^>]*>\?<span class="qh-pop" role="tooltip">' + re.escape(TIP) + "</span></span>$",
                     head.group(1))
    assert gunicorn_tls.require_pq() is False and not gunicorn_tls.flag_path().exists()

def test_turning_it_on_and_off(studio, monkeypatch):
    A, c = studio
    import gunicorn_tls
    monkeypatch.setattr(gunicorn_tls, "groups_supported", lambda: True)
    monkeypatch.setattr(gunicorn_tls, "connection_group", lambda environ: "X25519MLKEM768")
    c.post("/settings?tab=system", data={"tlspq_posted": "1", "tls_require_pq": "1", "form_id": "tlspq"},
           environ_base=H.E)
    assert gunicorn_tls.require_pq() is True and gunicorn_tls.flag_path().read_text() == "on\n"
    assert 'id="f-tls_require_pq" name="tls_require_pq" value="1" checked' in page(c)
    assert "Require post-quantum connections turned on" in audit(A)
    c.post("/settings?tab=system", data={"reset_posted": "", "form_id": "other"}, environ_base=H.E)
    assert gunicorn_tls.require_pq() is True
    c.post("/settings?tab=system", data={"tlspq_posted": "1", "form_id": "tlspq"}, environ_base=H.E)
    assert gunicorn_tls.require_pq() is False and not gunicorn_tls.flag_path().exists()
    assert "Require post-quantum connections turned off" in audit(A)

def test_not_turned_on_where_this_openssl_cant_hold_it(studio, monkeypatch):
    A, c = studio
    import gunicorn_tls
    monkeypatch.setattr(gunicorn_tls, "groups_supported", lambda: False)
    c.post("/settings?tab=system", data={"tlspq_posted": "1", "tls_require_pq": "1", "form_id": "tlspq"},
           environ_base=H.E)
    assert gunicorn_tls.require_pq() is False
    assert "couldn't be turned on" in page(c)

