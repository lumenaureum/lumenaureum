from test_studio_documents import _new, _post, _rows, _run, calm_day, studio
from test_studio_documents_3 import _associate_signed_for_the_studio

def test_removing_the_newest_document_never_frees_its_id(studio):
    A, c = studio
    first = _new(c, "associate", person="2")
    _post(c, f"/documents/{first}/save", person="2", signer_name="", signer_email="", work="2027 season", pay="300")
    assert _post(c, f"/documents/{first}/delete").status_code == 302
    assert not _rows(A, "SELECT 1 FROM documents WHERE id=?", (first,))
    second = _new(c, "associate", person="1")
    assert second > first

    _post(c, f"/documents/{first}/save", person="2", signer_name="Pat Lee", signer_email="pat@example.com",
          work="2027 season", pay="900")
    assert "Pat Lee" not in str(_rows(A, "SELECT * FROM documents WHERE id=?", (second,))[0])

    a = _run(A, "INSERT INTO documents (session_id, kind, about_person) VALUES (1, 'release', 1)")
    _run(A, "DELETE FROM documents WHERE id=?", (a,))
    assert _run(A, "INSERT INTO documents (session_id, kind, about_person) VALUES (1, 'release', 1)") > a

def test_a_table_from_before_is_rebuilt_once_keeping_every_row_and_what_points_at_them(studio):
    A, c = studio
    did = _associate_signed_for_the_studio(c)
    _run(A, "INSERT INTO signed_copies (document_id, plugin, label, name, data, kept) VALUES (?,?,?,?,?,?)",
         (did, "signer", "agreement", "signed.zip", b"zip", "2026-12-01"))
    _run(A, "INSERT INTO audit (at, action, route) VALUES ('2026-12-01', 'Removed a document', '/documents/40/delete')")
    con = A.connect()
    try:
        old = con.execute("SELECT sql FROM sqlite_master WHERE name='documents'").fetchone()[0]
        cols = ",".join(r[1] for r in con.execute("PRAGMA table_info(documents)"))
        con.commit()
        con.execute("PRAGMA foreign_keys = OFF")
        con.executescript(f"""BEGIN;
            {old.replace('AUTOINCREMENT', '').replace('CREATE TABLE documents', 'CREATE TABLE documents_old', 1)};
            INSERT INTO documents_old ({cols}) SELECT {cols} FROM documents;
            DROP TABLE documents; ALTER TABLE documents_old RENAME TO documents;
            CREATE INDEX documents_kind ON documents(kind); CREATE INDEX documents_sid ON documents(session_id);
            DELETE FROM sqlite_sequence WHERE name='documents'; COMMIT;""")
        con.execute("PRAGMA foreign_keys = ON")
        assert "AUTOINCREMENT" not in con.execute("SELECT sql FROM sqlite_master WHERE name='documents'").fetchone()[0]
        before = [tuple(r) for r in con.execute("SELECT * FROM documents ORDER BY id")]
        A._documents_ids_never_reused(con)
        assert "AUTOINCREMENT" in con.execute("SELECT sql FROM sqlite_master WHERE name='documents'").fetchone()[0]
        assert [tuple(r) for r in con.execute("SELECT * FROM documents ORDER BY id")] == before
        assert con.execute("SELECT document_id FROM signed_copies").fetchall()[0][0] == did
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE tbl_name='documents'")}
        assert {"documents_kind", "documents_sid"} <= names
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
        n = con.execute("INSERT INTO documents (session_id, kind) VALUES (1, 'agreement')").lastrowid
        assert n > 40
        con.rollback()
        sql_ = con.execute("SELECT sql FROM sqlite_master WHERE name='documents'").fetchone()[0]
        A._documents_ids_never_reused(con)
        assert con.execute("SELECT sql FROM sqlite_master WHERE name='documents'").fetchone()[0] == sql_
    finally:
        con.close()

def test_n8_an_agreement_signed_online_links_its_signed_copy_and_offers_no_paper_upload(studio, monkeypatch):

    import html
    A, c = studio
    did = _run(A, "INSERT INTO documents (session_id, kind, about_person, status, signed) VALUES (1, 'agreement', 1, 'signed', '2026-12-21')")
    page = html.unescape(c.get("/c/1?s=1", environ_base={"REMOTE_ADDR": "127.0.0.1"}).get_data(as_text=True))
    assert "Add the signed copy" in page
    _run(A, "INSERT INTO signed_copies (document_id, plugin, label, name, data, kept) VALUES (?,?,?,?,?,?)",
         (did, "esign", "agreement", "signed.zip", b"zip", "2026-12-21"))
    monkeypatch.setattr(A, "signed_copy_action", lambda doc: [])
    page = html.unescape(c.get("/c/1?s=1", environ_base={"REMOTE_ADDR": "127.0.0.1"}).get_data(as_text=True))
    assert "Add the signed copy" not in page and f"/documents/{did}/signed-copy" in page
    assert "Download the signed agreement and its record" in page

