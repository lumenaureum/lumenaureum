import os
import re
import sys

import pytest
from latens_arca import absoluta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client
import helpers_arca as H

WHY_COMMON = ("Your photos are never shown on a website. They travel as one sealed file that only this letter's passphrase can "
              "open, and it opens only on your own computer.",
              "Without the passphrase in this letter, the file can't be opened. "
              "The fingerprint below lets you confirm the file came from us, unchanged.",
              "It takes a few extra minutes. We deliver your photos with Lumen Aureum.")
CHECK_TEXT = ("This fingerprint proves the file is exactly the one we made. If it doesn't match, the file may have been replaced "
              "on the way to you. STOP: do not type your passphrase. Contact us for a replacement.")
WAITS = "Until you collect it, the file waits on our web host, which has no way to open the file."
WHY_COLLECT = "And because the file can be collected only once, you would know if anyone else ever tried."
WHY_DRIVE = "The drive came to you directly, so there was nothing online to intercept."
def assert_fingerprint_words(text):

    import re as _re
    assert "fingerprint" in text
    for bad in ("the code", "long code", "this code", "its code", "file's code", "code below", "code in"):
        assert bad not in text.lower(), bad
    assert all(m_.group(0).lower() == "qr code" for m_ in _re.finditer(r"(?i)(qr )?code", text)), \
        [m_.group(0) for m_ in _re.finditer(r"(?i)(qr )?code", text)]

BANNED = ("escrow", "insurance", "safe copy", "hand over", "handed over", "the words", "arca", "laa", " ".join(("gallery", "host")))

@pytest.fixture
def studio(tmp_path, monkeypatch):
    H.env_vars(tmp_path, monkeypatch)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    return A, c

def page(c, sid):
    r = c.get(f"/session/{sid}/sealed-file", environ_base=H.E)
    assert r.status_code == 200
    return r.get_data(as_text=True)

def test_the_page_offers_the_photos_the_sizes_and_both_routes(studio, tmp_path, monkeypatch):
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 2)
    H.web_host(A, monkeypatch, tmp_path)
    p = page(c, sid)
    for words in ("Make a sealed file", "Every photo in the selection (2)", "Delivery size", "Full size", "Collect link",
                  "Deliver on a USB drive", "photo-1.jpg", 'name="pick"'):
        assert words in p, words
    assert 'value="delivery" checked' in p and 'value="collect" checked' in p
    low = p.lower()
    for bad in BANNED:
        assert bad not in low, bad
    edit = c.get(f"/session/{sid}/edit", environ_base=H.E).get_data(as_text=True)
    assert f"/session/{sid}/sealed-file" in edit

def test_an_ordinary_session_has_no_sealed_file_page_or_letter(studio):
    A, c = studio
    with A.app.test_request_context():
        hid = A.x("INSERT INTO households (name) VALUES ('Plain')")
        sid = A.create_session(hid, "family", stage="shot", shoot_date="2026-06-10")
        A.db().commit()
    assert c.get(f"/session/{sid}/sealed-file", environ_base=H.E).status_code == 302
    assert c.get(f"/letters/{sid}/sealed-file-letter.pdf?set=x", environ_base=H.E).status_code == 404
    assert c.post(f"/session/{sid}/sealed-file/make", data={"route": "drive"}, environ_base=H.E).status_code == 404

def test_a_collect_link_needs_a_web_host_that_passed_the_check(studio, tmp_path, monkeypatch):
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    host = H.web_host(A, monkeypatch, tmp_path, caps={"kind": "ok", "arca": {"ok": False, "https": True,
                                                                              "detail": "it serves the collect page over plain http"}})
    assert "A collect link isn't possible now" in page(c, sid)
    H.make(c, sid, "collect")
    n = H.notice(c)
    assert n.startswith("A collect link isn't possible: The web host failed the check for sealed files: it serves")
    assert "Deliver on a USB drive works with any web host" in n
    assert H.rows(A, sid) == [] and host.writes == []
    monkeypatch.setitem(A.app.config, "gallery_arca", None)
    H.make(c, sid, "drive")
    assert [r["collect_state"] for r in H.rows(A, sid)] == ["drive"]

def test_delivery_size_and_full_size(studio, tmp_path, monkeypatch):
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    shots = H.photos(c, sid, 2)
    H.make(c, sid, "drive", size="delivery")
    H.make(c, sid, "drive", size="full")
    new, old = A_sets(A, sid)
    got = {}
    for st in (old, new):
        lf = tmp_path / "sealed" / str(sid) / st
        if (lf / "part-1.html").is_file():
            got[st] = absoluta.open((lf / "part-1.html").read_bytes(), H.word(A, sid))[1]
    assert old not in got
    assert got[new] == [b for _, b in shots]
    lines = [a for a, _n, _w in H.history(A, sid)]
    assert any(a.startswith("Sealed file saved for delivery on a drive (part 1 of 1): fingerprint ") for a in lines)
    assert [n for a, n, _w in H.history(A, sid) if a.startswith("Sealed file saved")] == ["Delivery size", "Full size"]
    assert "Sealed file replaced by a newer one: its copies for the USB drive deleted here" in lines

    folder, parts = _make_direct(A, sid, full=False)
    try:
        ph = absoluta.open(parts[0][1].read_bytes(), H.word(A, sid))[1]
        assert ph != [b for _, b in shots] and all(b[:3] == b"\xff\xd8\xff" for b in ph)
    finally:
        import arca_session
        arca_session.drop_local(folder)

def A_sets(A, sid):
    con = A.connect()
    try:
        return [r[0] for r in con.execute("SELECT set_id FROM arca_files WHERE session_id=? ORDER BY id DESC", (sid,))]
    finally:
        con.close()

def _make_direct(A, sid, full):
    import arca_session
    con = A.connect()
    try:
        ids = [r["id"] for r in arca_session.photo_choices(con, sid)]
        return arca_session.make_parts(con, sid, ids, full)
    finally:
        con.close()

def test_ticked_photos_only_and_a_set_in_parts(studio, tmp_path, monkeypatch):
    import arca
    import arca_session
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 3)
    con = A.connect()
    try:
        ids = [r["id"] for r in arca_session.photo_choices(con, sid)]
        folder, parts = arca_session.make_parts(con, sid, ids, True, ceiling=arca.estimate_bytes([1]) + 2000)
    finally:
        con.close()
    assert [(a.part, a.parts, a.count) for a, _p in parts] == [(1, 3, 1), (2, 3, 1), (3, 3, 1)]
    assert len({a.set_id for a, _p in parts}) == 1 and len({a.fingerprint for a, _p in parts}) == 3
    arca_session.drop_local(folder)
    H.make(c, sid, "drive", which="picked", picks=ids[1:2])
    (row,) = H.rows(A, sid)
    assert row["photo_count"] == 1
    H.make(c, sid, "drive", which="picked")
    assert H.notice(c) == "Choose at least one photo for the sealed file."

def test_the_drive_downloads_need_the_checkbox_and_are_each_their_own_file(studio, tmp_path):
    import arca_session
    A, c = studio
    _hid, sid = H.new_arca_session(A, c, name="Zebulon Quixote")
    H.photos(c, sid, 1)
    H.make(c, sid, "drive")
    (row,) = H.rows(A, sid)
    url = f"/session/{sid}/sealed-file/{row['set_id']}/download"
    p = page(c, sid)
    assert arca_session.DRIVE_CONFIRM in p and 'name="separate" value="1" required' in p
    assert "deleting files is not wiping" in p and "exFAT" in p and "delete the downloaded copies" in p
    assert "no automatic warning" in p and "Mark delivered" in p and "Lost or canceled" in p
    assert ".zip" not in p
    r = c.post(url, data={"part": "1"}, environ_base=H.E)
    assert r.status_code == 302 and "Tick that the passphrase will reach the client separately" in H.notice(c)
    r = c.post(url, data={"part": "1", "separate": "1"}, environ_base=H.E)
    assert r.headers["Content-Type"] == "application/octet-stream"
    assert r.headers["Content-Disposition"] == 'attachment; filename="Sealed photos.html"'
    assert r.get_data()[:15].lower() == b"<!doctype html>"
    r = c.post(url, data={"part": "how", "separate": "1"}, environ_base=H.E)
    assert r.headers["Content-Disposition"] == 'attachment; filename="How to open.txt"'
    how = r.get_data().decode("ascii")
    assert how.encode() == arca_session.HOW_TO_OPEN
    for words in ("Windows or Mac computer", "Save the file to your computer first, then open it", "It may not open on a phone.", "passphrase from the separate letter",
                  "No internet is needed", "save your photos to your computer",
                  "If Safari asks whether to allow downloads, choose Allow.",
                  'Get-FileHash -Algorithm SHA384 "Sealed photos.html" | Format-List', 'shasum -a 384 "Sealed photos.html"',
                  "STOP: do not type your passphrase. Contact us for a replacement."):
        assert words in how, words
    assert how.index("3. Check the file's fingerprint") < how.index("4. Type the passphrase from the separate letter")
    assert "optional" not in how.lower() and "skip" not in how.lower()
    assert max(len(ln) for ln in how.split("\r\n")) <= 120
    assert "fingerprint" in how and "code" not in how.lower()

    for bad in ("Zebulon", "Quixote", "@", "http", "2026", "Lane", "studio name"):
        assert bad not in how
    assert not re.search(r"\d{4}|\d+/\d+", how)
    assert arca_session.part_file_name(2, 3) == "Sealed photos - Part 2 of 3.html"
    assert c.post(url, data={"part": "9", "separate": "1"}, environ_base=H.E).status_code == 404

def test_mark_delivered_and_lost_or_canceled(studio, tmp_path):
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    H.make(c, sid, "drive")
    (row,) = H.rows(A, sid)
    lf = tmp_path / "sealed" / str(sid) / row["set_id"]
    assert (lf / "part-1.html").is_file()
    c.post(f"/session/{sid}/sealed-file/{row['set_id']}/mark", data={"what": "delivered", "note": "  handed  in person "},
           environ_base=H.E)
    (row,) = H.rows(A, sid)
    assert row["collect_state"] == "delivered" and row["collected_at"].startswith("2026-06-17")
    assert ("Sealed file on a USB drive: delivered", "handed in person", "Owner") in H.history(A, sid)
    assert not lf.exists()
    assert "Delivered" in page(c, sid)
    H.make(c, sid, "drive")
    rows = H.rows(A, sid)
    assert [r["collect_state"] for r in rows] == ["delivered", "drive"]
    c.post(f"/session/{sid}/sealed-file/{rows[1]['set_id']}/mark", data={"what": "lost"}, environ_base=H.E)
    assert H.rows(A, sid)[1]["collect_state"] == "lost"
    assert ("Sealed file on a USB drive: lost or canceled", "", "Owner") in H.history(A, sid)
    assert "Lost or canceled" in page(c, sid)
    H.make(c, sid, "collect")
    assert [r["collect_state"] for r in H.rows(A, sid)][:2] == ["delivered", "lost"]

def test_a_new_sealed_file_replaces_the_one_waiting_on_the_web_host(studio, tmp_path, monkeypatch):
    A, c = studio
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 2)
    host = H.web_host(A, monkeypatch, tmp_path)
    H.make(c, sid, "collect")
    (first,) = H.rows(A, sid)
    folder = first["host_path"].split("/")[0]
    assert (host.root / folder / "arca-1.bin").is_file()
    H.make(c, sid, "collect")
    old, new = H.rows(A, sid)
    assert old["collect_state"] == "replaced" and new["collect_state"] == "waiting"
    assert not (host.root / folder).exists()
    assert (host.root / new["host_path"]).is_file()
    assert "Sealed file replaced by a newer one: taken off the web host" in [a for a, _n, _w in H.history(A, sid)]

def test_the_letters(studio, tmp_path, monkeypatch):
    A, c = studio
    monkeypatch.setattr(A, "html_pdf", lambda html, name: html)
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    H.web_host(A, monkeypatch, tmp_path)
    H.make(c, sid, "collect")
    (col,) = H.rows(A, sid)
    w = H.word(A, sid)
    letter = c.get(f"/letters/{sid}/sealed-file-letter.pdf?set={col['set_id']}", environ_base=H.E).get_data(as_text=True)
    link = f"https://www.example.com/g/{col['host_path'].split('/')[0]}/"
    from plugins.letters import word_lines
    assert link in letter and "<svg" in letter and "<br>".join(word_lines(w)) in letter
    import html as _html
    plain = re.sub(r"<[^>]+>", "", _html.unescape(letter))
    for p_, row in ((1, col),):
        assert absoluta.fp_short(row["fingerprint"]) in plain
        assert re.search(r"Sealed photos\.html:\s*" + absoluta.fp_groups(row["fingerprint"])[0], plain)
        assert " ".join(absoluta.fp_groups(row["fingerprint"])[:6]) in plain and " ".join(absoluta.fp_groups(row["fingerprint"])[6:]) in plain
    assert "(starts" not in plain
    for words in ('Get-FileHash -Algorithm SHA384 "Sealed photos.html" | Format-List', 'shasum -a 384 "Sealed photos.html"',
                  "Compare the fingerprint the command prints with the one in this letter", "Check your file",
                  "Open this link on a computer", "Press Collect", "Double-click the file", "Type the passphrase below",
                  "Keep this letter", "If collecting fails", "Windows or Mac computer", "without internet",
                  "If Safari asks whether to allow downloads, choose Allow."):
        assert words in letter, words
    assert len(w.split(" ")) == absoluta.WORDS == 10
    assert plain.index("Press Collect") < plain.index("Check the file's fingerprint, as shown under") \
        < plain.index("Type the passphrase below") < plain.index("Why your photos come this way") < plain.index(CHECK_TEXT)
    said = plain
    for line in word_lines(w):
        said = said.replace(line, "")
    assert "optional" not in said.lower() and "skip" not in said.lower()
    assert "Check your file" in plain and CHECK_TEXT in plain and "<b>STOP:</b> do not type your passphrase." in letter
    assert_fingerprint_words(plain)
    assert WHY_COMMON[0] in plain and WAITS in plain and WHY_COLLECT in plain and WHY_DRIVE not in plain
    H.make(c, sid, "drive")
    col, drv = H.rows(A, sid)
    assert H.word(A, sid) != w
    w = H.word(A, sid)
    assert c.get(f"/letters/{sid}/sealed-file-letter.pdf?set={col['set_id']}", environ_base=H.E).status_code == 404
    letter = c.get(f"/letters/{sid}/sealed-file-letter.pdf?set={drv['set_id']}", environ_base=H.E).get_data(as_text=True)
    plain = re.sub(r"<[^>]+>", "", _html.unescape(letter))
    assert "https://" not in letter and "<svg" not in letter and "<br>".join(word_lines(w)) in letter
    assert " ".join(absoluta.fp_groups(drv["fingerprint"])[:6]) in plain and " ".join(absoluta.fp_groups(drv["fingerprint"])[6:]) in plain
    assert 'Get-FileHash -Algorithm SHA384 "Sealed photos.html" | Format-List' in plain and 'shasum -a 384 "Sealed photos.html"' in plain
    assert "Open the drive on a computer." in letter and "Double-click the file, then type this passphrase" in letter
    assert "(starts" not in plain
    assert plain.index("Open the drive on a computer.") < plain.index("Check the file's fingerprint") \
        < plain.index("Double-click the file, then type this passphrase")
    said = plain
    for line in word_lines(w):
        said = said.replace(line, "")
    assert "optional" not in said.lower() and "skip" not in said.lower()
    assert WHY_COMMON[0] in plain and WHY_COMMON[2] in plain and WHY_DRIVE in plain and WAITS not in plain
    assert "The letter and the file reach you separately, so either one alone is useless to anyone else." in plain and WHY_COLLECT not in plain
    assert "Check your file" in plain and CHECK_TEXT in plain
    assert_fingerprint_words(plain)
    assert "Save your photos to your computer once open" in letter
    assert "If Safari asks whether to allow downloads, choose Allow." in letter
    for bad in BANNED:
        assert bad not in letter.lower(), bad
    r = c.get(f"/letters/{sid}/qr-letter.pdf", environ_base=H.E)
    assert r.status_code == 302

def test_purge_takes_a_set_off_the_web_host(studio, tmp_path, monkeypatch):
    A, c = studio
    hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 1)
    host = H.web_host(A, monkeypatch, tmp_path)
    H.make(c, sid, "collect")
    folder = H.rows(A, sid)[0]["host_path"].split("/")[0]
    assert (host.root / folder).is_dir()
    c.post(f"/client/{hid}/delete", data={"confirm": "PURGE"}, environ_base=H.E)
    assert not (host.root / folder).exists()

@pytest.mark.parametrize("nwords", [10, 14])
@pytest.mark.parametrize("drive", [False, True])
@pytest.mark.parametrize("parts", [1, 3, 6, 12])
def test_the_letter_lays_out_with_nothing_cut_off(drive, parts, nwords):

    import hashlib
    import jinja2
    import weasyprint
    import arca_session
    from plugins import letters
    word = " ".join(["afterglow"] * nwords)
    fps = [hashlib.sha384(b"part %d" % i).hexdigest() for i in range(1, parts + 1)]
    html = jinja2.Template(letters.SEALED_LETTER).render(
        studio="A Rather Long Studio Name Photography", photographer="Bartholomew Longname", draft=False, word=word,
        word_lines=letters.word_lines(word), lines=["The Sample-Household Family", "1234 Long Street Name Apt 5", "Springfield, IL 62701"],
        today="December 2, 2026", greeting="Dear Bartholomew and Christabel,",
        who="Bartholomew, Christabel and the children", when=" on November 30, 2026", drive=drive,
        link="https://www.example-photography-studio.com/g/c-" + "A" * 22 + "/", qr="<svg viewBox='0 0 10 10'></svg>",
        parts=[dict(part=i + 1, parts=parts, fingerprint=f, file=arca_session.part_file_name(i + 1, parts),
                    groups=absoluta.fp_groups(f), short=absoluta.fp_short(f)) for i, f in enumerate(fps)],
        contact="hello@example-photography-studio.com", logo=None, credit="Made with Lumen Aureum")

    doc = weasyprint.HTML(string=html).render(stylesheets=[weasyprint.CSS(string="@page { size: Letter; margin: 0.5in; }")])
    assert len(doc.pages) <= (2 if parts <= 4 else 3)

    def texts(box):
        if getattr(box, "text", None):
            yield box.text
        for child in getattr(box, "children", None) or ():
            yield from texts(child)
    pages = [" ".join(" ".join(texts(p._page_box)).split()) for p in doc.pages]
    text = " ".join(pages)
    assert all(ln in pages[0] for ln in letters.word_lines(word)) and "Made with Lumen Aureum" in pages[0]
    assert doc.write_pdf().startswith(b"%PDF")
    name = arca_session.part_file_name(1, parts)
    for want in ("With thanks", "Bartholomew Longname", "A Rather Long Studio Name Photography", "Check your file",
                 'Get-FileHash -Algorithm SHA384 "%s" | Format-List' % name, 'shasum -a 384 "%s"' % name,
                 "STOP: do not type your passphrase. Contact us for a replacement.", "If Safari asks whether to allow downloads, choose Allow."):
        assert want in text, want
    for f in fps:
        g = absoluta.fp_groups(f)
        assert " ".join(g[:6]) in text and " ".join(g[6:]) in text and absoluta.fp_short(f) in text
    for i in range(1, parts + 1):
        assert f"{arca_session.part_file_name(i, parts)}: {absoluta.fp_groups(fps[i - 1])[0]}" in text
    assert "(starts" not in text
    if not drive:
        assert all(f"{n}. " in pages[0] for n in range(2, 7))
    assert "Why your photos come this way" in text and (WHY_COMMON[1] in text) is not drive
    assert ("so either one alone is useless to anyone else." in text) is drive

TOK = "c" * 96

def _set_state(host, folder, value):

    p_ = host.root / folder / "state.php"
    p_.write_bytes(re.sub(rb"p1=[^\n]*", ("p1=" + value).encode(), p_.read_bytes()))

def _collect_set(A, c, tmp_path, monkeypatch):
    _hid, sid = H.new_arca_session(A, c)
    H.photos(c, sid, 2)
    host = H.web_host(A, monkeypatch, tmp_path)
    H.make(c, sid, "collect")
    (first,) = H.rows(A, sid)
    return sid, host, first["host_path"].split("/")[0]

def test_a_new_sealed_file_records_a_collect_the_check_had_not_seen_and_leaves_its_copy(studio, tmp_path, monkeypatch):
    import time
    A, c = studio
    sid, host, folder = _collect_set(A, c, tmp_path, monkeypatch)
    now = int(time.time())
    _set_state(host, folder, f"done:{TOK}:{now - 600}:{now - 60}")
    H.make(c, sid, "collect")
    old, new = H.rows(A, sid)
    assert old["collect_state"] == "collected" and old["collected_at"] and new["collect_state"] == "waiting"
    assert (host.root / folder / "state.php").is_file()
    lines = [a for a, _n, _w in H.history(A, sid)]
    assert ("Sealed file collected", "Lumen Aureum") in [(a, w) for a, _n, w in H.history(A, sid)]
    assert not any(a.startswith("Sealed file replaced") for a in lines), lines
    assert lines.index("Sealed file collected") < max(i for i, a in enumerate(lines) if a.startswith("Sealed file placed"))

def test_a_set_the_client_is_downloading_is_never_replaced(studio, tmp_path, monkeypatch):
    import time
    A, c = studio
    sid, host, folder = _collect_set(A, c, tmp_path, monkeypatch)
    now = int(time.time())
    _set_state(host, folder, f"claimed:{TOK}:{now - 600}")
    before = sorted(p_.name for p_ in (host.root / folder).iterdir())
    H.make(c, sid, "collect")
    note = H.notice(c)
    assert "The client is downloading the sealed file already sent, so it can't be replaced now" in note, note
    assert [r["collect_state"] for r in H.rows(A, sid)] == ["claimed"]
    assert sorted(p_.name for p_ in (host.root / folder).iterdir()) == before
    assert not any(a.startswith("Sealed file replaced") for a, _n, _w in H.history(A, sid))

    _set_state(host, folder, f"claimed:{TOK}:{now - 86400 - 60}")
    H.make(c, sid, "collect")
    old, new = H.rows(A, sid)
    assert old["collect_state"] == "unfinished" and new["collect_state"] == "waiting"
    assert not (host.root / folder).exists()
    assert "Sealed file: collect started, not finished" in [a for a, _n, _w in H.history(A, sid)]

def test_a_web_host_that_cannot_be_checked_never_has_its_set_replaced(studio, tmp_path, monkeypatch):
    import arcacollect
    A, c = studio
    sid, host, folder = _collect_set(A, c, tmp_path, monkeypatch)

    def down(*a, **k):
        raise OSError("the web host did not answer")
    monkeypatch.setattr(arcacollect, "read_status", down)
    H.make(c, sid, "collect")
    assert "can't be reached to check the sealed file already sent" in H.notice(c)
    assert [r["collect_state"] for r in H.rows(A, sid)] == ["waiting"] and (host.root / folder / "arca-1.bin").is_file()

def test_a_collect_that_starts_while_the_new_file_is_made_keeps_its_set(studio, tmp_path, monkeypatch):

    import arcacollect
    import time
    A, c = studio
    sid, host, folder = _collect_set(A, c, tmp_path, monkeypatch)
    real = arcacollect.upload_set

    def upload_while_they_collect(*a, **k):
        _set_state(host, folder, f"claimed:{TOK}:{int(time.time()) - 5}")
        return real(*a, **k)
    monkeypatch.setattr(arcacollect, "upload_set", upload_while_they_collect)
    H.make(c, sid, "collect")
    old, new = H.rows(A, sid)
    assert old["collect_state"] == "claimed" and new["collect_state"] == "waiting"
    assert (host.root / folder / "arca-1.bin").is_file() and (host.root / new["host_path"]).is_file()
    lines = [a for a, _n, _w in H.history(A, sid)]
    assert not any(a.startswith("Sealed file replaced") for a in lines)
    assert any(a.startswith("Sealed file not replaced: the client was downloading it") for a in lines), lines

def test_n19_a_usb_drive_letter_needs_no_address(studio, monkeypatch):

    A, c = studio
    monkeypatch.setattr(A, "html_pdf", lambda html, name: html)
    hid, sid = H.new_arca_session(A, c)
    con = A.connect()
    con.execute("UPDATE households SET address='' WHERE id=?", (hid,))
    con.commit(); con.close()
    H.photos(c, sid, 1)
    H.make(c, sid, "drive")
    (drv,) = H.rows(A, sid)
    letter = c.get(f"/letters/{sid}/sealed-file-letter.pdf?set={drv['set_id']}", environ_base=H.E).get_data(as_text=True)
    assert 'class="abs draft"' not in letter and "No mailing address on file" not in letter

