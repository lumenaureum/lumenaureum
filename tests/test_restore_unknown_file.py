import io
import tarfile

from test_restore_check_edges import st, upload

def test_a_backup_with_a_file_this_version_does_not_know_is_not_called_a_wrong_key(st, tmp_path):
    import agecrypt as AC
    from vault import keys as K
    plain = AC.decrypt((st.vault / st.name).read_bytes(), [K.parse_secret(st.secret)])
    out = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(plain)) as old, tarfile.open(fileobj=out, mode="w") as new:
        for m in old:
            new.addfile(m, old.extractfile(m))
        ti = tarfile.TarInfo("later.json")
        ti.size = 2
        new.addfile(ti, io.BytesIO(b"{}"))
    con = st.A.connect()
    (tmp_path / "later.age").write_bytes(AC.encrypt(out.getvalue(), [AC.parse_recipient(K.master_pub(con))]))
    con.close()
    try:
        st.check("upload", upload=upload(tmp_path / "later.age"))
        said = ""
    except st.R.Refused as e:
        said = str(e)
    assert "this version doesn't know" in said and said != st.R._key_words(), said

