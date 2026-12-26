import errno
import hashlib
import io
import json
import os
import re
import sys

import pytest
from latens_arca import absoluta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import TEST_PASSWORD
from test_decided_edge_cases import env, one, run

E = {"REMOTE_ADDR": "127.0.0.1"}

LOOKED_AT = {"fee_key", "tax_key", "lab_words"}
SECRETISH = re.compile(r"key|code|word|secret|token|wrap|pass|proof|pem|priv.*key|seed", re.I)

def _fill(A, hid=2, sid=1):

    con = A.connect()
    from vault import keys as K
    K.init(con)
    con.execute("PRAGMA foreign_keys=OFF")

    con.execute("CREATE TABLE plug_links (id INTEGER PRIMARY KEY, session_id INTEGER, link_key TEXT, file_key TEXT, passphrase TEXT, "
                "title TEXT)")
    con.execute("INSERT INTO households (id, name) VALUES (?, 'The Fill Family')", (hid,))
    con.execute("INSERT INTO sessions (id, household_id, type, stage, gallery_codeword, arca_word_ref) VALUES (?, ?, 'family', "
                "'booked', 'M:sessions.gallery_codeword', 'M:sessions.arca_word_ref')", (sid, hid))
    cols = {}
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        info = con.execute(f"PRAGMA table_info({t})").fetchall()
        names = [c[1] for c in info]
        if t in ("households", "sessions", "documents", "deleted_sessions", "people") or not {"session_id", "household_id"} & set(names):
            continue
        vals = [sid if n == "session_id" else hid if n == "household_id" else f"M:{t}.{n}" if "TEXT" in (ty or "").upper() else 1
                for _i, n, ty, *_ in info]
        con.execute(f"INSERT INTO {t} ({','.join(names)}) VALUES ({','.join('?' * len(names))})", vals)
        cols[t] = names
    con.commit()
    con.close()
    return cols

def _export(A, hid=2):
    with A.app.test_request_context():
        A.db()
        return A.client_export_json(hid).decode()

def test_c5_no_key_code_or_passphrase_of_any_table_is_in_a_clients_export(env):
    A, c = env
    cols = _fill(A)
    assert {"galleries", "gallery_cards", "vault_keys", "plug_links"} <= set(cols)
    out = _export(A)
    for m in ("gallery_cards.code", "vault_keys.wrapped", "vault_keys.lost_wrapped", "vault_keys.old_wrapped", "galleries.key",
              "galleries.ekey", "photo_files.fkey", "plug_links.link_key", "plug_links.file_key", "plug_links.passphrase",
              "sessions.gallery_codeword", "sessions.arca_word_ref"):
        assert "M:" + m not in out, m
    data = json.loads(out)
    assert "vault_keys" not in data and data["plug_links"][0]["title"] == "M:plug_links.title"
    assert data["log"][0]["summary"] == "M:log.summary" and data["gallery_cards"][0]["card_id"]

    odd = {f"{t}.{k}" for t, rows in data.items() for r in rows for k in r if SECRETISH.search(k) and k not in LOOKED_AT}
    assert odd <= {"galleries.proof", "print_galleries.proofs", "sessions.gallery_codeword"}, odd

def test_c5_nor_in_a_recently_deleted_sessions_kept_rows(env):
    A, c = env
    _fill(A)
    with A.app.test_request_context():
        kept = json.dumps(dict(rows=A._session_snapshot(1)), default=str)
    run(A, "INSERT INTO deleted_sessions (session_id, household_id, created, deleted_at, destroy_on, what, data) "
           "VALUES (9, 2, '', '', '', 'x', ?)", (kept,))
    assert "M:gallery_cards.code" in kept
    row = json.loads(_export(A))["deleted_sessions"][0]["data"]
    for m in ("gallery_cards.code", "vault_keys", "wrapped", "M:galleries.key", "plug_links.passphrase", "M:sessions.arca_word_ref"):
        assert m not in row, m
    assert "M:plug_links.title" in row
    run(A, "UPDATE deleted_sessions SET data='{\"rows\": 5, \"k\": \"M:unread\"}'")
    assert "M:unread" not in _export(A)

@pytest.mark.parametrize("url,who", [("/clients/export", "Keep this with the passphrase"),
                                     ("/client/1/export", "Give this to your client with the passphrase"),
                                     ("/money/accounts", "Give this to your accountant with the passphrase")])
def test_c6_the_fingerprint_is_shown_with_the_passphrase(env, url, who):
    A, c = env
    assert c.post(url, data={"current": TEST_PASSWORD}, environ_base=E).status_code == 302
    page = c.get("/export/sealed", environ_base=E).get_data(as_text=True)
    f = c.get("/export/sealed/file", environ_base=E)
    groups = absoluta.fp_groups(hashlib.sha384(f.data).hexdigest())
    m = re.search(r'<b class="mono" id="export-fp">(.*?)</b>', page)
    assert m and m.group(1).replace("<br>", " ").split() == groups and len(groups) == 12
    text = " ".join(re.sub(r"<[^>]+>", " ", page).split()).replace("&#34;", '"')
    name = re.search(r'filename="([^"]+)"', f.headers["Content-Disposition"]).group(1)
    assert who in text and "never with the file" in text or "apart from the file" in text

    assert f'Get-FileHash -Algorithm SHA384 "{name}" | Format-List' in text and f'shasum -a 384 "{name}"' in text
    assert "it must match exactly (capital or small letters don't matter)" in text.replace("&#39;", "'")
    assert "export-fp" not in c.get("/export/sealed", environ_base=E).get_data(as_text=True)

def test_n4_an_exports_passphrase_is_gone_when_the_studio_locks(env):
    A, c = env
    import datakey
    import sidestore
    c.post("/clients/export", data={"current": TEST_PASSWORD}, environ_base=E)
    assert any("sealed_export_word" in e["v"] for e in sidestore._STORE.values())
    datakey.lock()
    assert not sidestore._STORE

def _photo(A, size, kind="raw"):
    import photostore
    con = A.connect()
    fid = photostore.perennis.new_file_id()
    con.execute("INSERT INTO photo_files (id, session_id, kind, name, size, received, ct_len, records, fkey, state, created) "
                "VALUES (?, NULL, ?, 'a.nef', ?, 0, 0, 0, ?, 'partial', '')", (fid, kind, size, os.urandom(32).hex()))
    con.commit()
    return con, fid

def _row(con, fid):
    return con.execute("SELECT * FROM photo_files WHERE id=?", (fid,)).fetchone()

def test_n2_a_record_cut_off_part_way_is_never_sealed_again_under_its_key(env, monkeypatch):
    A, _c = env
    import photostore as P
    body = os.urandom(2 * P.REC)
    con, fid = _photo(A, len(body))
    P.append(con, _row(con, fid), 0, io.BytesIO(body[:P.REC]), P.REC)
    before = _row(con, fid)
    real, sealed = os.write, []

    def full(fd, data):
        if len(data) > P.REC // 2 + 100:
            return real(fd, data[: P.REC // 2])
        raise OSError(errno.ENOSPC, "full")
    monkeypatch.setattr(os, "write", full)
    with pytest.raises(P.DiskFull, match="from the start"):
        P.append(con, before, P.REC, io.BytesIO(body[P.REC:]), P.REC)
    monkeypatch.setattr(os, "write", real)
    after = _row(con, fid)
    assert after["fkey"] != before["fkey"] and (after["received"], after["records"], after["ct_len"]) == (0, 0, 0)
    assert P.path_of(fid).stat().st_size == 0
    P.append(con, after, 0, io.BytesIO(body), len(body))
    assert P.plain_bytes(_row(con, fid)) == body
    con.close()

def test_n2_a_disk_known_full_stops_before_sealing_and_the_upload_carries_on(env, monkeypatch):
    A, _c = env
    import photostore as P
    body = os.urandom(2 * P.REC)
    con, fid = _photo(A, len(body))
    P.append(con, _row(con, fid), 0, io.BytesIO(body[:P.REC]), P.REC)
    before = dict(_row(con, fid))

    def none(*_a):
        raise OSError(errno.ENOSPC, "full")
    monkeypatch.setattr(os, "posix_fallocate", none)
    with pytest.raises(P.DiskFull, match="continues from where it stopped"):
        P.append(con, _row(con, fid), P.REC, io.BytesIO(body[P.REC:]), P.REC)
    monkeypatch.undo()
    assert dict(_row(con, fid)) == before
    P.append(con, _row(con, fid), P.REC, io.BytesIO(body[P.REC:]), P.REC)
    assert P.plain_bytes(_row(con, fid)) == body
    con.close()

def test_n1_a_reprint_that_does_not_open_leaves_no_file(env, tmp_path):
    A, c = env
    import agecrypt as AC
    import photostore as P
    from vault import keys as K
    con, fid = _photo(A, 3 * P.REC)
    P.append(con, _row(con, fid), 0, io.BytesIO(b"x" * (3 * P.REC)), 3 * P.REC)
    con.execute("INSERT INTO sessions (id, household_id, type, stage) VALUES (1, 1, 'family', 'booked')")
    con.execute("UPDATE photo_files SET session_id=1, state='sealed' WHERE id=?", (fid,))
    row = _row(con, fid)
    blob = bytearray(P.path_of(fid).read_bytes())
    blob[-1] ^= 1
    rec = AC.encrypt(P.key_body(row), [AC.parse_recipient(K.master_pub(con))])

    class Store:
        def get_stream(self, name, w):
            w.write(rec if name.endswith(".key") else bytes(blob))
    dest = tmp_path / "reprint"
    with pytest.raises(Exception):
        P.open_sealed(con, 1, c.master_secret, Store(), str(dest))
    assert [p for p in dest.rglob("*") if p.is_file()] == []
    con.close()

