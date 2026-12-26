import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_client_page_141 import E, env
from test_walk_15 import _booked

BUNDLE = b"PK\x03\x04 a signed copy and its record"

def _keep(A, plugin="signing_tool", **kw):
    with A.app.test_request_context():
        did = A.q("SELECT id FROM documents WHERE session_id=1 AND kind='agreement'", one=True)["id"]
        A.x("UPDATE documents SET status='signed', signed='2026-12-01' WHERE id=?", (did,))
        A.PluginContext(plugin).signed_copies.keep(did, BUNDLE, kw.get("name", "signed-agreement.zip"),
                                                   kw.get("label", "agreement"))
        A.db().commit()
    return did

def test_a_signed_copy_stays_downloadable_while_its_plugin_is_not_running(env):
    A, c = env
    _booked(A)
    did = _keep(A)
    for url in ("/session/1/edit", "/c/1?s=1&show=paperwork"):
        page = c.get(url, environ_base=E, follow_redirects=True).get_data(as_text=True)
        assert "Download the signed agreement and its record" in page, url
        assert f"/documents/{did}/signed-copy" in page, url
    r = c.get(f"/documents/{did}/signed-copy", environ_base=E)
    assert r.status_code == 200 and r.data == BUNDLE
    assert 'filename="signed-agreement.zip"' in r.headers["Content-Disposition"]
    assert "no-store" in r.headers["Cache-Control"]
    assert c.get("/documents/999/signed-copy", environ_base=E).status_code == 404

def test_while_its_plugin_runs_only_the_plugins_own_link_shows(env, monkeypatch):
    A, c = env
    _booked(A)
    did = _keep(A)
    monkeypatch.setattr(A, "PLUGINS_LOADED", A.PLUGINS_LOADED + [dict(name="signing_tool")])
    with A.app.test_request_context():
        doc = A.q("SELECT * FROM documents WHERE id=?", (did,), one=True)
        assert A.signed_copy_action(doc) == []
    monkeypatch.setattr(A, "plugin_on", lambda n: False)
    with A.app.test_request_context():
        assert [a["verb"] for a in A.signed_copy_action(doc)] == ["Download the signed agreement and its record"]

def test_a_signed_copy_is_checked_and_goes_with_its_document(env):
    A, c = env
    _booked(A)
    did = _keep(A)
    with A.app.test_request_context():
        sc = A.PluginContext("signing_tool").signed_copies
        assert sc.has(did) and not A.PluginContext("another").signed_copies.has(did)
        for bad in (dict(document_id=999), dict(data=b""), dict(name="../x.zip"), dict(name="a b.zip"),
                    dict(label="<b>"), dict(data=b"x" * (sc.MAX + 1))):
            args = dict(document_id=did, data=BUNDLE, name="signed.zip", label="agreement")
            args.update(bad)
            with pytest.raises(ValueError):
                sc.keep(**args)
        assert not A.PluginContext("another").signed_copies.forget(did)
        A.x("PRAGMA foreign_keys=ON")
        A.x("DELETE FROM documents WHERE id=?", (did,))
        A.db().commit()
        assert A.q("SELECT 1 FROM signed_copies WHERE document_id=?", (did,), one=True) is None

def test_one_plugin_never_replaces_another_plugins_signed_copy(env):
    A, c = env
    _booked(A)
    did = _keep(A)
    with A.app.test_request_context():
        other = A.PluginContext("another").signed_copies
        with pytest.raises(ValueError, match="Another plugin keeps this document's signed copy"):
            other.keep(did, b"PK\x03\x04 not the signed one", "signed-agreement.zip", "agreement")
        row = A.q("SELECT plugin, data FROM signed_copies WHERE document_id=?", (did,), one=True)
        assert row["plugin"] == "signing_tool" and row["data"] == BUNDLE
        assert A.PluginContext("signing_tool").signed_copies.has(did)

        A.PluginContext("signing_tool").signed_copies.keep(did, BUNDLE + b" again", "signed-agreement.zip", "agreement")
        assert A.q("SELECT data FROM signed_copies WHERE document_id=?", (did,), one=True)["data"] == BUNDLE + b" again"

