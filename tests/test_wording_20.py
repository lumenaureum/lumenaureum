import html
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from clockpin import CALM, freeze_clock
from helpers import fresh_modules, signed_in_client

E = {"REMOTE_ADDR": "127.0.0.1"}
DAY = "2027-05-15"

@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    fresh_modules()
    freeze_clock(monkeypatch)
    import app as A
    import config as C
    c = signed_in_client(A)
    c.post("/setup/shoot", data={f"preset_{k}": "1" for k in C.PRESETS}, environ_base=E)
    sql(A, "INSERT INTO households (name) VALUES ('Harlow Family')")
    sql(A, "INSERT INTO people (household_id, name, role, email) VALUES (1, 'Ava Harlow', 'adult', 'ava@example.com')")
    return A, c

def sql(A, text, args=()):
    con = A.connect()
    try:
        r = con.execute(text, args).fetchall()
        con.commit()
        return r
    finally:
        con.close()

def inside(A, fn):
    with A.app.test_request_context():
        A.db()
        r = fn()
        A.g.db.commit()
        return r

def session(A, type_="family", stage="booked", day=DAY, price=321.75, **cols):
    sid = inside(A, lambda: A.create_session(1, type_, stage=stage, shoot_date=day))
    if price is not None:
        sql(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'The session', ?, 'item')", (sid, price))
    for k, v in cols.items():
        sql(A, f"UPDATE sessions SET {k}=? WHERE id=?", (v, sid))
    return sid

def page(c, url):
    return html.unescape(c.get(url, environ_base=E, follow_redirects=True).get_data(as_text=True))

def draft(c, url):

    p = page(c, url)
    m = re.search(r'href="mailto:[^"]*body=([^"]+)"', p)
    assert m, url
    body = unquote(m.group(1)).split("\n\n")
    assert body[0].startswith("Hi ") or body[0] == "Hello,", body
    return body[1:-1]

def words_for(A, sid, label, when="", whose="your"):
    return inside(A, lambda: A._your_session(sid, label, when, whose))

def test_every_type_reads_right_in_a_sentence(env):
    A, c = env
    import config as C
    sid = session(A)
    said = {k: words_for(A, sid, C.doc_label(k)) for k in C.SESSION_TYPES}
    assert said == {"portrait": "your portrait session", "senior": "your senior portrait session",
                    "family": "your family session", "wedding": "your wedding", "sports": "your sports portrait session",
                    "newborn": "your newborn session", "engagement": "your engagement session",
                    "headshot": "your headshot session", "pet": "your pet session", "event": "your group event",
                    "realestate": "your real estate shoot", "product": "your product shoot", "food": "your food shoot",
                    "portfolio": "your personal project"}

    assert words_for(A, sid, "Storybook", "May 15, 2027") == "your Storybook session on May 15, 2027"
    assert words_for(A, sid, "NYC elopement session", whose="the") == "the NYC elopement session"
    assert words_for(A, sid, "Holiday Mini Sessions") == "your Holiday Mini Sessions"
    assert words_for(A, sid, "") == "your session"

def test_the_agreement_email(env):
    A, c = env
    sid = session(A)
    assert draft(c, f"/session/{sid}/agreement") == [
        "Here is the agreement for your family session on May 15, 2027. Please read it, sign it, and send it back."]
    sql(A, "UPDATE documents SET status='signed', signed=? WHERE session_id=? AND kind='agreement'", (CALM.isoformat(), sid))
    assert draft(c, f"/session/{sid}/agreement") == ["Here is the agreement for your family session on May 15, 2027."]

def test_the_agreement_email_without_a_date(env):
    A, c = env
    sid = session(A, "wedding", day=None)
    assert draft(c, f"/session/{sid}/agreement") == [
        "Here is the agreement for your wedding. Please read it, sign it, and send it back."]

def quote_of(A, c, sid):
    p = c.post(f"/session/{sid}/quote/send", data={"total": "%.2f" % inside(A, lambda: A.totals(sid)["quoted"])}, environ_base=E)
    return p.headers["Location"]

def test_the_quote_email(env):
    A, c = env
    sid = session(A, stage="quoted", day=None)
    first = draft(c, quote_of(A, c, sid))[0]
    assert re.fullmatch(r"Here is your quote for the family session: \$321\.75, with a \$[\d.]+ deposit to hold the date\.", first), first
    dated = session(A, "product", stage="quoted")
    first = draft(c, quote_of(A, c, dated))[0]
    assert first == "Here is your quote for the product shoot on May 15, 2027: $321.75.", first
    free = session(A, "portrait", stage="quoted", price=0)
    first = draft(c, quote_of(A, c, free))[0]
    assert first == "Here is your quote for the portrait session on May 15, 2027: no charge.", first

def test_the_invoice_email(env):
    A, c = env
    sid = session(A)
    c.post(f"/session/{sid}/invoice/issue", data={}, environ_base=E)
    first = draft(c, f"/session/{sid}/invoice")[0]
    assert re.fullmatch(r"Here is invoice INV-\d{4}-0001 for your family session on May 15, 2027: \$321\.75\.", first), first

def test_the_release_email(env):
    A, c = env

    def line(**v):
        return inside(A, lambda: A._release_line(dict(dict(person="Ava Harlow", date_long="December 29, 2026"), **v)))
    assert line() == "Here is the photo release for Ava Harlow's session on December 29, 2026."
    assert line(person="Chris") == "Here is the photo release for Chris' session on December 29, 2026."
    assert line(date_long="") == "Here is the photo release for Ava Harlow's session."
    assert line(event=True, what="Alder School Picture Day") == \
        "Here is the photo release for Ava Harlow at Alder School Picture Day on December 29, 2026."
    assert line(guest=True) == "Here is the photo release for Ava Harlow, for your session on December 29, 2026."
    assert line(property=True, person="418 Pine Street") == \
        "Here is the photo release for 418 Pine Street, for your session on December 29, 2026."
    assert line(person="") == "Here is the photo release for your session on December 29, 2026."

def test_a_group_event_goes_by_its_name(env):
    A, c = env
    sql(A, "INSERT INTO events (name, date) VALUES ('Alder School Picture Day', ?)", (DAY,))
    sid = session(A, "event", event_id=1)
    assert words_for(A, sid, "Alder School Picture Day", "May 15, 2027") == "Alder School Picture Day on May 15, 2027"

def test_the_receipt_and_session_sheet_emails(env):
    A, c = env
    sid = session(A, start_time="16:10", stops="Riverside Park")
    assert draft(c, f"/session/{sid}/details") == [
        "Here is the session sheet for your family session on May 15, 2027. We meet at 4:10 pm at Riverside Park. It takes about 1 hr."]
    bare = session(A, day=None)
    assert draft(c, f"/session/{bare}/details") == [
        "Here is the session sheet for your family session. The time is to be confirmed. The place is to be confirmed. It takes about 1 hr."]
    sql(A, "INSERT INTO payments (session_id, kind, amount, received, method) VALUES (?, 'balance', 321.75, ?, 'cash')", (sid, CALM.isoformat()))
    c.post(f"/session/{sid}/receipt/issue", data={}, environ_base=E)
    first = draft(c, f"/session/{sid}/receipt")[0]
    assert re.fullmatch(r"Here is your receipt R-\d{4}-0001 for your family session on May 15, 2027: \$321\.75, paid in full\. Thank you\.", first), first

def studio_doc(A, c, sid, kind, **extra):
    c.post("/documents/new", data=dict(kind=kind, sid=sid, **extra), environ_base=E)
    return sql(A, "SELECT MAX(id) FROM documents")[0][0]

def test_the_emails_with_the_studios_own_documents(env):
    A, c = env
    c.post("/setup/documents", data={"governing_law": "Oregon"}, environ_base=E)
    sid = session(A)
    ask = " Please read it, sign it, and send it back."
    for_ = "your family session on May 15, 2027"
    assert draft(c, f"/documents/{studio_doc(A, c, sid, 'addendum')}/document") == [
        f"Here is the addendum to the agreement for {for_}. It says what changes.{ask}"]
    assert draft(c, f"/documents/{studio_doc(A, c, sid, 'transfer')}/document") == [
        f"Here is the copyright transfer for {for_}, signed by me. The photos are yours."]
    waiver = studio_doc(A, c, sid, "waiver")
    assert draft(c, f"/documents/{waiver}/document") in ([f"Here is the liability waiver for {for_}.{ask}"],
                                                          [f"Here is the liability waiver.{ask}"])

def test_a_type_named_in_the_plural_reads_as_one_session_in_every_draft(env):
    A, c = env
    sid = session(A, "wedding")
    assert inside(A, lambda: A._this_session(sid)) == "your wedding on May 15, 2027"
    said = unquote(inside(A, lambda: A.payment_reminder(A.q("SELECT * FROM sessions WHERE id=?", (sid,), one=True)))["mailto"])
    assert " for your wedding is still open." in said and "weddings session" not in said

def gallery_mail(A, c, tmp_path, opened=None, download=False, **gal):
    host = tmp_path / "host"
    host.mkdir(exist_ok=True)
    import vault.backends as B
    if not (host / B.LocalBackend.MARKER).exists():
        B.LocalBackend.init_root(str(host))
    import vault.web as VW
    VW.write_config({"gallery_host": {"type": "local", "path": str(host)}})
    inside(A, lambda: A._put_setting("gallery_base_url", "https://alder.example.com/g/"))
    sid = session(A, stage="shot", day=(CALM - timedelta(days=9)).isoformat(), gallery_id="galMail0001", first_visit=opened)
    cols = dict(dict(session_id=sid, key="k" * 43, built_at=CALM.isoformat(), n_files=1, upload_state="up",
                     uploaded_at=CALM.isoformat(), limits_until=""), **gal)
    sql(A, f"INSERT INTO galleries ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", tuple(cols.values()))
    href = inside(A, lambda: A.app.config["gallery_link_mail"](A.q("SELECT * FROM sessions WHERE id=?", (sid,), one=True)))
    return unquote(href)

def test_the_gallery_email_before_the_client_opens_it(env, tmp_path):
    A, c = env
    m = gallery_mail(A, c, tmp_path)
    assert "The gallery is open for 30 days after you first open it." in m and "open until" not in m

def test_the_gallery_email_gives_the_last_day_once_opened(env, tmp_path):
    A, c = env
    opened = CALM - timedelta(days=5)
    ends = opened + timedelta(days=30)
    m = gallery_mail(A, c, tmp_path, opened=opened.isoformat())
    assert f"The gallery is open until {ends.strftime('%A, %B')} {ends.day}." in m and "first open it" not in m

def test_the_gallery_email_gives_the_day_you_set(env, tmp_path):
    A, c = env
    ends = CALM + timedelta(days=3)
    m = gallery_mail(A, c, tmp_path, opened=(CALM - timedelta(days=5)).isoformat(), close_on=ends.isoformat())
    assert f"The gallery is open until {ends.strftime('%A, %B')} {ends.day}." in m

def test_the_gallery_email_gives_the_day_you_set_before_the_client_opens_it(env, tmp_path):
    A, c = env
    ends = CALM + timedelta(days=12)
    m = gallery_mail(A, c, tmp_path, close_on=ends.isoformat())
    assert f"The gallery is open until {ends.strftime('%A, %B')} {ends.day}." in m and "first open it" not in m

def test_the_gallery_email_names_no_day_that_has_passed(env, tmp_path):
    A, c = env
    m = gallery_mail(A, c, tmp_path, opened=(CALM - timedelta(days=45)).isoformat())
    assert "open until" not in m and "first open it" not in m and "https://alder.example.com/g/" in m
    assert "\n\n\n" not in m

def done_line(c, sid):
    p = c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)
    m = re.search(r'id="past-steps">.*?ui-past-what">(.*?)</span></li>', p, re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).split()) if m else ""

def test_the_done_line_says_what_happened(env):
    A, c = env
    sid = session(A, stage="quoted")
    sql(A, "UPDATE tasks SET done=?, outcome='done' WHERE session_id=? AND title='Send quote'", (CALM.isoformat(), sid))
    assert done_line(c, sid) == "Done: Quote built, Quote sent"
    assert inside(A, lambda: A.done_says("Client said yes")) == "Quote accepted"

def test_a_step_the_app_closed_reads_skipped(env):
    A, c = env
    inside(A, lambda: A._put_setting("gallery_base_url", "https://alder.example.com/g/"))
    sid = session(A, stage="shot", day=(CALM - timedelta(days=9)).isoformat(), gallery_built=CALM.isoformat(),
                  first_visit=CALM.isoformat(), delivery_method="link")
    inside(A, lambda: A.settle_by_exports(sid))
    line = done_line(c, sid)
    assert "Cull, Edited photos uploaded, " in line and "Gallery built" in line, line
    assert line.endswith("Skipped: QR letter.") and "(" not in line, line

def test_still_open_names_the_thing_never_its_result(env):
    A, c = env
    sid = session(A, day=(CALM - timedelta(days=1)).isoformat())
    c.post(f"/session/{sid}/quick", data={"act": "shot"}, environ_base=E)
    last = [r[0] for r in sql(A, "SELECT action FROM audit WHERE session_id=? ORDER BY id", (sid,)) if r[0].startswith("Moved to Shot")][-1]
    assert last.startswith("Moved to Shot. Still open: ") and "Deposit" in last and "Agreement" in last, last
    assert "received" not in last and "signed" not in last and "answered" not in last, last

def test_the_timeline_never_calls_a_skipped_step_done(env):
    A, c = env
    sid = session(A, stage="quoted")
    sql(A, "UPDATE tasks SET done=?, outcome='na' WHERE session_id=? AND title='Send quote'", (CALM.isoformat(), sid))
    p = page(c, f"/c/1?s={sid}")
    assert "Quote sent" not in p

def test_next_backup_is_when_it_will_run(env):
    import vault.web as VW
    now = datetime(2026, 12, 24, 21, 21)
    assert VW.next_backup("02:40", "2026-12-24T02:40:11", now) == "2026-12-25T02:40"
    assert VW.next_backup("23:00", "2026-12-23T23:00:05", now) == "2026-12-24T23:00"
    assert VW.next_backup("02:40", "2026-12-23T02:40:05", now) == ""
    assert VW.next_backup("02:40", "", now) == ""

def test_the_backups_page_says_when_in_the_apps_own_time(env):
    A, c = env
    import vault.keys as K
    con = A.connect()
    K.init(con)
    for where in ("local", "sftp"):
        con.execute("INSERT INTO vault_objects (kind, name, backend, size, created) VALUES ('db', 'db/x.age', ?, 629146, "
                    "'2026-12-24T21:21:00')", (where,))
    con.commit()
    con.close()
    p = page(c, "/vault")
    assert re.search(r"Last backup</td><td>Thu Dec 24[^<]* at 9:21 pm</td>", p)
    assert re.search(r"Daily backups kept</td><td>1 \(0\.6 MB\)</td>", p)
    assert "objects" not in p and "on local" not in p

def test_a_failed_check_for_updates_talks_about_updates(env, monkeypatch):
    A, c = env
    import calsend
    monkeypatch.setattr(calsend, "fetch", lambda *a, **k: (500, {}, b""))
    c.post("/settings/updates/check", environ_base=E)
    p = page(c, "/settings/updates")
    assert "Couldn't check for updates: the server answered with an error. Try again later." in p and "plugin list couldn't" not in p

def test_a_folder_that_cant_be_made_says_so(env, monkeypatch):
    import errno
    import os
    import setup

    def no(*a, **k):
        raise OSError(errno.EROFS, "Read-only file system", a[0])
    monkeypatch.setattr(os, "mkdir", no)
    assert setup.test_backend({"type": "local", "path": "/nowhere"}, init_local=True, web=True) == \
        "Lumen Aureum can't make the folder /nowhere. Check the folder name."

@pytest.mark.parametrize("typed", ["http://example.com", "not a website"])
def test_a_refused_website_gets_one_message(env, typed):
    A, c = env
    r = c.post("/settings?tab=profile", data={"business_website": typed}, environ_base=E)
    p = page(c, r.headers["Location"])
    assert "The website wasn't saved: type the whole address, starting with https://. Everything else was saved." in p
    assert "Nothing was saved" not in p and "isn't a web address" not in p

def test_who_can_reach_this_links_to_the_guide(env):
    A, c = env
    p = page(c, "/setup/network")
    assert "To allow fewer addresses, see the" in p and "CRM_ALLOW_ONLY" not in p
    anchor = re.search(r'href="[^"]*docs/where-it-runs\.md#([\w-]+)"', p).group(1)
    assert anchor in [re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in
                      re.findall(r"^#+ (.*)$", (ROOT / "docs" / "where-it-runs.md").read_text(), re.M)]

def test_the_one_letter_version_says_whats_true_of_it():
    from plugins import letters
    src = Path(letters.__file__).read_text()
    assert "{% if drive or which == 'link' %}The letter and the file reach you separately" in src
    assert "Without the passphrase in this letter, the file can't be opened." in src

def test_download_pdf_sits_beside_email_it(env):
    A, c = env
    sid = session(A)
    bar = page(c, f"/session/{sid}/agreement").split('<div class="bar">', 1)[1]
    assert bar.index(">Email it</a>") < bar.index(">Download PDF</a>") < bar.index('id="doc-attach"') and bar.count(">Download PDF</a>") == 1
    sql(A, "UPDATE people SET email=''")
    bar = page(c, f"/session/{sid}/agreement").split('<div class="bar">', 1)[1].split("ui-more-pop", 1)
    assert "Save email" in bar[0] and ">Download PDF</a>" not in bar[0] and ">Download PDF</a>" in bar[1]

def test_one_name_per_step_wherever_it_is_named(env):
    A, c = env
    sid = session(A, stage="quoted")
    steps = page(c, f"/c/1?s={sid}")
    assert "Send the quote" in steps and ">Send quote<" not in steps
    typed = page(c, "/settings/type/family")
    for name in ("Get the intake answers", "Send the quote", "Get their answer on the quote", "Mail the QR letter", "Send the session sheet", "Send the invoice"):
        assert f">{name}</span>" in typed, name
    assert 'name="quoted_1_label" value="Send quote"' in typed
    tid = sql(A, "SELECT id FROM tasks WHERE session_id=? AND title='Send quote'", (sid,))[0][0]
    c.post("/close", data={"task": tid, "outcome": "na"}, environ_base=E)
    said = [r[0] for r in sql(A, "SELECT action FROM audit WHERE session_id=? ORDER BY id", (sid,))]
    assert "Skipped 'Send the quote'" in said, said

@pytest.mark.real_clock("a year is left out only in the real current year, as formats.py reads it")
def test_the_moment_has_one_form():
    import formats
    y = date.today().year
    d = date(y, 6, 17)
    assert formats.moment(f"{y}-06-17T21:22:05") == f"{d.strftime('%a')} Jun 17 at 9:22 pm" == formats.moment(f"{y}-06-17 21:22")
    assert formats.moment(datetime(y, 6, 17, 9, 5)) == f"{d.strftime('%a')} Jun 17 at 9:05 am"
    assert formats.moment(f"{y}-06-17") == f"{d.strftime('%a')} Jun 17"
    assert formats.moment("2024-12-24 09:22") == "Tue Dec 24, 2024 at 9:22 am"
    assert formats.moment("") == "" == formats.moment(None) and formats.moment("soon") == "soon"

def test_no_page_shows_a_date_the_computers_way(env, tmp_path):
    import json
    import hostcheck
    A, c = env
    caps = dict(at="2026-06-16 21:22", kind="ok", version="8.2", detail="", htaccess=True, cert="public", gate=True, proxy="", listing=False,
                features=[[k_, l_, True, ""] for k_, l_ in hostcheck.FEATURES])
    host = tmp_path / "host"
    host.mkdir()
    import vault.backends as B
    B.LocalBackend.init_root(str(host))
    import vault.web as VW
    VW.write_config({"primary": {"type": "local", "path": str(host)}, "gallery_host": {"type": "local", "path": str(host)}})
    from plugins import gallery as G
    fp = G.fingerprint_of(VW.config()["gallery_host"])
    for k, v in (("gallery_base_url", "https://alder.example.com/g/"), ("gallery_host_caps", json.dumps(dict(fp=fp, setup=caps, now=caps))),
                 ("site_inq_at", "2026-06-16 21:38"),
                 ("conn_status", json.dumps(dict(gallery=dict(at="2026-06-16 21:22", ok=True, why=""))))):
        inside(A, lambda: A._put_setting(k, v))
    for url in ("/setup/galleries", "/vault", "/vault/restore", "/security", "/settings?tab=system", "/", "/alerts", "/settings/studio-page"):
        r = c.get(url, environ_base=E, follow_redirects=True)
        seen = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style).*?</\1>", "", r.get_data(as_text=True))))
        assert not re.search(r"\b20\d\d-\d\d-\d\d", seen), (url, re.findall(r".{40}\b20\d\d-\d\d-\d\d.{10}", seen)[:3])
        assert not re.search(r"\d:\d\d [AP]M\b", seen), url

def host_page(A, c, cert):

    import json
    import hostcheck
    import vault.web as VW
    import webtls
    from plugins import gallery as G
    VW.write_config({"gallery_host": {"type": "local", "path": "/srv/galleries"}})
    fp = G.fingerprint_of(VW.config()["gallery_host"])
    ok = cert == "public"
    caps = dict(at="2026-06-16 21:22", kind="ok" if ok else "unreachable", version="8.2" if ok else "", detail="", htaccess=True, gate=True,
                proxy="", listing=False, cert=cert,
                features=[[k_, l_, ok, "" if ok else "its certificate must be checked first"] for k_, l_ in hostcheck.FEATURES])
    kv = {"gallery_base_url": "https://nas.example/g/", "gallery_host_caps": json.dumps(dict(fp=fp, setup=caps, now=caps)),
          "conn_status": json.dumps(dict(gallery=dict(at="2026-06-16 21:22", ok=True, why="")))}
    if not ok:
        kv[webtls.SEEN_KEY + webtls.address("https://nas.example/g/")] = json.dumps(dict(kind=cert, cert=dict(
            fp="AA:BB", sha256="ab" * 32, spki="x", spki_fp="CC", subject="nas", issuer="nas", names=["nas.example"], san=True,
            cn="nas", self_signed=True, name_ok=True, not_before="2026-01-01", not_after="2027-01-24")))
    for k_, v_ in kv.items():
        inside(A, lambda: A._put_setting(k_, v_))
    return page(c, "/setup/galleries")

def test_an_unconfirmed_certificate_comes_first_alone(env):
    A, c = env
    p = host_page(A, c, "untrusted")
    assert ">Trust this certificate</button>" in p and ">Check the certificate</button>" in p
    assert "it works" not in p and 'id="hostcaps"' not in p and ">Test now<" not in p and ">Check again<" not in p
    assert "Valid until: Sun Jan 24, 2027." in p and ">Replace<" in p

def test_a_confirmed_host_says_the_rest_again(env):
    A, c = env
    p = host_page(A, c, "public")
    assert "Tested Tue Jun 16 at 9:22 pm: it works" in p and 'id="hostcaps"' in p and ">Test now<" in p and ">Check again<" in p
    assert "Checked Tue Jun 16 at 9:22 pm." in p

def test_keeping_photos_explains_behind_one_help_and_labels_its_boxes(env):
    A, c = env
    p = page(c, "/settings/keeping")
    assert "for each session type. Both numbers" not in p and "What Originals and Selection are for" not in p
    assert 'role="tooltip">Originals: every file from the shoot' in p
    assert 'data-label="Originals, days after delivery"' in p and 'data-label="Selection, days after delivery"' in p

def fees_posted(A, **changed):

    items = inside(A, lambda: A.current_schedule()["items"])
    data = {"fees_posted": "1", "form_id": "fees-form", "new_label": "", "new_amount": "", "new_unit": "flat", "new_taxable": "1"}
    for i, it in enumerate(items):
        data.update({f"fee_label_{i}": it["label"], f"fee_amt_{i}": "%g" % it["amount"]})
        if it.get("taxable", True):
            data[f"fee_tax_{i}"] = "1"
    return {k: v for k, v in dict(data, **changed).items() if v is not None}

def test_save_fees_makes_a_version_only_for_a_change(env):
    A, c = env
    versions = lambda: sql(A, "SELECT COUNT(*) FROM fee_schedules")[0][0]
    n = versions()
    for _ in range(2):
        c.post("/settings?tab=prices", data=fees_posted(A), environ_base=E)
    assert versions() == n
    c.post("/settings?tab=prices", data=fees_posted(A, fee_amt_0="251"), environ_base=E)
    assert versions() == n + 1 and inside(A, lambda: A.current_schedule()["items"][0]["amount"]) == 251
    c.post("/settings?tab=prices", data=fees_posted(A, fee_tax_0=None), environ_base=E)
    assert versions() == n + 2 and inside(A, lambda: A.current_schedule()["items"][0]["taxable"]) is False
    c.post("/settings?tab=prices", data=fees_posted(A), environ_base=E)
    assert versions() == n + 2

