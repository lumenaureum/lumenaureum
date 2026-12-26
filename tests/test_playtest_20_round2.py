import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, make_studio, new_session, sql

def test_second_shooter_agreement_only_on_studio_help(tmp_path, monkeypatch):

    A, c = make_studio(tmp_path, monkeypatch)
    page = c.get("/client/1", environ_base=E).get_data(as_text=True)
    assert "Second shooter agreement with Dana Hollis" in page
    new_session(A)
    page = c.get("/client/1", environ_base=E).get_data(as_text=True)
    assert "Second shooter agreement with" not in page
    sql(A, "INSERT INTO people (household_id, name, role, relation) VALUES (1, 'Casey Nguyen', 'adult', 'Studio help')")
    page = c.get("/client/1", environ_base=E).get_data(as_text=True)
    assert "Second shooter agreement with Casey Nguyen" in page and "Second shooter agreement with Dana Hollis" not in page
    assert '<option value="studio help">' in page

def test_a_senior_inquiry_starts_with_someone_new_and_the_terms_own_delivery(tmp_path, monkeypatch):

    A, c = make_studio(tmp_path, monkeypatch)
    c.post("/setup/shoot", data={"preset_families": "1", "preset_seniors": "1"}, environ_base=E)
    with A.app.app_context():
        import config as C
        words = C.delivery_text("senior")
    assert "online gallery" in words
    p = c.get("/inquiry?hid=1&type=senior", environ_base=E).get_data(as_text=True)
    assert '<input type="checkbox" name="deliver_gallery" value="1" checked>Online gallery' in p
    assert 'name="subjects" value="1" checked' not in p and 'name="subjects" value="1" >' in p
    p = c.get("/inquiry?hid=1&type=family", environ_base=E).get_data(as_text=True)
    assert 'name="subjects" value="1" checked' in p

def _standalone_ready(A, c):

    r = c.post("/documents/new", data=dict(kind="associate"), environ_base=E)
    did = int(r.headers["Location"].rsplit("/", 1)[1])
    c.post(f"/documents/{did}/save", data=dict(person="", signer_name="Casey Nguyen", signer_email="casey@example.net",
                                                role="associate photographer", work="Weddings in 2027", pay="425",
                                                pay_per="per day", paid_when="within 10 days", files_days="2", credit=""),
           environ_base=E)
    c.post(f"/documents/{did}/studio-sign", data=dict(studio_name="Avery Lane"), environ_base=E)
    return did

def test_a_document_a_plugin_sent_is_marked_sent_and_its_page_has_check_now(tmp_path, monkeypatch):

    A, c = make_studio(tmp_path, monkeypatch)
    did = _standalone_ready(A, c)
    page = c.get(f"/documents/{did}", environ_base=E).get_data(as_text=True)
    assert "Not sent yet" in page and "then mark it sent" in page and 'id="doc-check"' not in page
    with A.app.app_context():
        doc = A.DOCUMENTS_API.mark_sent(did, "sent by a test plugin")
        assert doc["status"] == "sent" and doc["sent"]
        assert A.DOCUMENTS_API.mark_sent(did, "again")["sent"] == doc["sent"]
    con = A.connect()
    acts = [r_[0] for r_ in con.execute("SELECT action FROM audit ORDER BY id").fetchall()]
    con.close()
    assert acts.count("Marked the associate photographer agreement sent (sent by a test plugin)") == 1
    checked = []
    online = lambda ids: dict(n=1 if did in ids and not checked else 0, at=None)
    check = lambda ids: (checked.append(list(ids)), dict(got=["the agreement came back"], failed=False))[1]
    A.hooks.document_online.append(online)
    A.hooks.document_checks.append(check)
    try:
        page = c.get(f"/documents/{did}", environ_base=E).get_data(as_text=True)
        assert "Not sent yet" not in page and "then mark it sent" not in page
        assert "Waiting for Casey Nguyen to sign it." in page and 'id="doc-check"' in page and "Check now" in page
        r = c.post(f"/documents/{did}/check", environ_base=E, follow_redirects=True)
        assert checked == [[did]] and "The agreement came back." in r.get_data(as_text=True)
    finally:
        A.hooks.document_online.remove(online)
        A.hooks.document_checks.remove(check)
    with A.app.app_context():
        import pytest
        with pytest.raises(ValueError):
            A.DOCUMENTS_API.mark_sent(did, "")

