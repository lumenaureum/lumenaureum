import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import E, day, make_studio, new_session, one, run, sql
from journey_walker import Walker
from test_rc2_round2 import (booked, deposit_line, page_of, pay_deposit, press_on_the_agreement,
                             printed)

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def agreement_id(A, sid):
    return one(A, "SELECT id FROM documents WHERE session_id=? AND kind='agreement'", (sid,))[0]

def clause(c, sid):
    page = c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True)
    return [w_ for w_ in ("minor", "minors") if f"on behalf of the {w_} photographed" in page]

def two_kids(A, sid):
    kids = [sql(A, "INSERT INTO people (household_id, name, role, is_minor) VALUES (1, ?, 'child', 1)", (n_,)).lastrowid
            for n_ in ("Caleb Hollis", "Ada Hollis")]
    sql(A, "UPDATE people SET relation='mother' WHERE id=1 AND COALESCE(relation, '')=''")
    sql(A, "INSERT INTO session_people (session_id, person_id) VALUES (?, ?)", (sid, kids[0]))
    return lambda: sql(A, "INSERT INTO session_people (session_id, person_id) VALUES (?, ?)", (sid, kids[1]))

def test_t9_an_agreement_changed_and_sent_again_says_the_deposit_is_paid_and_names_both_minors(studio):
    A, c = studio
    sid = booked(A, c)
    another = two_kids(A, sid)
    press_on_the_agreement(A, c, sid, "Mark sent")
    pay_deposit(A, sid)
    another()
    assert deposit_line(c, sid) == "due when you sign" and clause(c, sid) == ["minor"]
    sql(A, "UPDATE sessions SET shoot_date=? WHERE id=?", (day(16), sid))
    w = Walker(A, c)
    w.open(f"/session/{sid}/agreement")
    assert "Changed since you sent it" in w.text()
    assert deposit_line(c, sid) == "already paid" and clause(c, sid) == ["minors"]
    going = printed(A, sid)
    w.tap("Mark sent")
    assert printed(A, sid) == going and deposit_line(c, sid) == "already paid" and clause(c, sid) == ["minors"]
    sql(A, "DELETE FROM payments WHERE session_id=?", (sid,))
    assert printed(A, sid) == going

def test_t9_a_plugin_sharing_it_again_reads_and_keeps_the_newer_copy(studio):
    A, c = studio
    sid = booked(A, c)
    another = two_kids(A, sid)
    did = agreement_id(A, sid)
    press_on_the_agreement(A, c, sid, "Mark sent")
    sql(A, "UPDATE documents SET sent=? WHERE id=?", (day(-3), did))
    another()
    was = printed(A, sid)
    pay_deposit(A, sid)
    new = run(A, lambda: A.DOCUMENTS_API.printable(did, again=True))
    assert ", already paid" in new["html"] and "on behalf of the minors photographed" in new["html"]
    assert printed(A, sid) == was
    run(A, lambda: A.DOCUMENTS_API.mark_sent(did, "shared again", again=True))
    assert printed(A, sid) == new["fingerprint"] and deposit_line(c, sid) == "already paid"
    assert one(A, "SELECT sent FROM documents WHERE id=?", (did,))[0] == day(0)

def test_t9_one_from_before_20_or_signed_by_one_of_its_signers_keeps_its_words(studio):
    A, c = studio
    sid = booked(A, c)
    did = agreement_id(A, sid)
    press_on_the_agreement(A, c, sid, "Mark sent")
    pay_deposit(A, sid)
    again = lambda: run(A, lambda: A.DOCUMENTS_API.printable(did, again=True)["html"])
    assert ", already paid" in again()
    sql(A, "INSERT INTO documents (session_id, kind, signer, status, sent, signed) VALUES (?, 'agreement', 'Lee Hollis',"
           " 'signed', ?, ?)", (sid, day(0), day(0)))
    assert ", due when you sign" in again()
    run(A, lambda: A.DOCUMENTS_API.mark_sent(did, "shared again", again=True))
    assert deposit_line(c, sid) == "due when you sign"
    sql(A, "DELETE FROM documents WHERE signer='Lee Hollis'")
    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('sids_before_20', ?)", (str(sid),))
    assert ", due when you sign" in again()
    run(A, lambda: A.DOCUMENTS_API.mark_sent(did, "shared again", again=True))
    assert deposit_line(c, sid) == "due when you sign"

def sealed_session(tmp_path, monkeypatch, **cols):

    import helpers_arca as H
    from clockpin import freeze_clock
    from helpers import fresh_modules, signed_in_client
    H.env_vars(tmp_path, monkeypatch)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    hid, sid = H.new_arca_session(A, c)
    for k_, v_ in dict(cols, stage="shot", shoot_date=day(-2)).items():
        sql(A, f"UPDATE sessions SET {k_}=? WHERE id=?", (v_, sid))
    run(A, lambda: A.sync_workflow_tasks(sid))
    H.photos(c, sid, 1)
    sql(A, "UPDATE tasks SET done=?, outcome='done' WHERE session_id=? AND title IN ('Back up photos', 'Cull', 'Edit',"
           " 'Send invoice')", (day(-1), sid))
    return A, c, H, hid, sid

def rows_of(A, sid):
    return [(a_["what"], a_.get("verb")) for a_ in run(A, lambda: A.build_actions(sid))]

def stage(A, sid):
    return one(A, "SELECT stage FROM sessions WHERE id=?", (sid,))[0]

@pytest.mark.parametrize("cols", [dict(type="family", delivery_method="link"), dict(type="family", delivery_method="usb"),
                                  dict(type="senior", delivery_method="link"), dict(type="headshot", delivery_method="link")])
def test_t6_mark_delivered_on_a_sealed_drive_delivers_an_ordinary_session(tmp_path, monkeypatch, cols):
    A, c, H, hid, sid = sealed_session(tmp_path, monkeypatch, **cols)
    w = Walker(A, c)
    w.open(page_of(sid, hid))
    assert "Build gallery" not in w.text() and "Choose how to deliver" not in w.text()
    assert ("Get the photos to Arden", "Make a sealed file") in rows_of(A, sid)
    H.make(c, sid, "drive")
    w.open(page_of(sid, hid))
    w.tap("Open the sealed file")
    assert w.url.startswith(f"/session/{sid}/sealed-file")
    assert stage(A, sid) == "shot"
    w.tap("Mark delivered")
    assert stage(A, sid) in ("delivered", "closed")
    assert one(A, "SELECT sd_shipped FROM sessions WHERE id=?", (sid,))[0] == day(0)
    assert not any(what.startswith("Get the") or verb == "Build gallery" for what, verb in rows_of(A, sid))
    w.open(page_of(sid, hid))
    assert "Get the photos to" not in w.text() and "Build gallery" not in w.text()

def test_t6_retouched_photos_asked_for_stay_to_be_sent_and_a_lost_drive_closes_nothing(tmp_path, monkeypatch):
    A, c, H, hid, sid = sealed_session(tmp_path, monkeypatch, type="family", delivery_method="usb", retouch_picks="photo-1")
    w = Walker(A, c)
    H.make(c, sid, "drive")
    w.open(f"/session/{sid}/sealed-file")
    w.tap("Lost or canceled")
    assert stage(A, sid) == "shot" and not one(A, "SELECT sd_shipped FROM sessions WHERE id=?", (sid,))[0]
    assert ("Get the photos to Arden", "Make a sealed file") in rows_of(A, sid)
    H.make(c, sid, "drive")
    w.open(f"/session/{sid}/sealed-file")
    w.tap("Mark delivered")
    assert one(A, "SELECT done FROM tasks WHERE session_id=? AND title='Send retouched photos'", (sid,))[0] is None
    assert any(what == "Retouch 1 photo" for what, _v in rows_of(A, sid)), rows_of(A, sid)
    assert stage(A, sid) != "closed"

def test_t6_undoing_the_handover_asks_again_and_can_be_marked_again(tmp_path, monkeypatch):
    A, c, H, hid, sid = sealed_session(tmp_path, monkeypatch, type="family", delivery_method="link")
    H.make(c, sid, "drive")
    w = Walker(A, c)
    w.open(f"/session/{sid}/sealed-file")
    w.tap("Mark delivered")
    c.post(f"/session/{sid}/deliver/undo", data={}, environ_base=E)
    assert stage(A, sid) == "shot" and ("Get the photos to Arden", "Mark delivered") in rows_of(A, sid)
    w.open(page_of(sid, hid))
    w.tap("Mark delivered")
    assert stage(A, sid) in ("delivered", "closed") and one(A, "SELECT sd_shipped FROM sessions WHERE id=?", (sid,))[0]

def test_t6_a_collect_link_is_delivered_once_every_part_is_collected(tmp_path, monkeypatch):
    A, c, H, hid, sid = sealed_session(tmp_path, monkeypatch, type="family", delivery_method="link")
    import arcacollect
    H.web_host(A, monkeypatch, tmp_path)
    H.make(c, sid, "collect")
    assert H.rows(A, sid), H.notice(c)
    assert ("Get the photos to Arden", "Open the sealed file") in rows_of(A, sid)
    folder = H.rows(A, sid)[0]["host_path"].split("/")[0]
    done = {}

    def read(folder_, *a_, **k_):
        return done
    monkeypatch.setattr(arcacollect, "read_status", read)
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).timestamp()
    done[1] = arcacollect.PartStatus("done", now, now, None)
    run(A, lambda: A._arca_sync_sets([folder]))
    assert H.rows(A, sid)[0]["collect_state"] == "collected"
    assert stage(A, sid) in ("delivered", "closed")
    assert not any(what.startswith("Get the") for what, _v in rows_of(A, sid))

from test_download_gallery import env as download_env, session as plain_session, upload as put_photo

RESAVED = "Each photo the client downloads is saved again in standard color, with your studio name and copyright notice inside the file."

def says_resaved(w):

    notes = [n for n in w.root.iter() if n.attrs.get("id") == "gal-resaved"]
    return len(notes) == 1 and RESAVED in notes[0].words() and w._visible(notes[0])[0]

def test_t4_use_the_selection_as_it_is_says_the_photos_are_saved_again(download_env):
    A, c, _G, _tmp, src, _host = download_env
    sid = plain_session(A, "family", delivery_method="link", retouch_picks="Kitchen.jpg: brighten")
    w = Walker(A, c)
    w.open(page_of(sid))
    assert not w.offers("Use the selection as it is") and says_resaved(w)
    for p_ in sorted(src.iterdir())[:2]:
        put_photo(c, sid, p_.name, p_.read_bytes(), "export")
    w.open(page_of(sid))
    assert w.offers("Use the selection as it is") and says_resaved(w)

    usb = plain_session(A, "family", delivery_method="usb", retouch_picks="Kitchen.jpg: brighten")
    for p_ in sorted(src.iterdir())[:2]:
        put_photo(c, usb, p_.name, p_.read_bytes(), "export")
    c.post(f"/session/{usb}/gallery/no-picks", data={}, environ_base=E)
    w.open(page_of(usb))
    assert w.offers("Use the selection as it is") and says_resaved(w)

    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('deliver_originals', '1')")
    for s_ in (sid, usb):
        w.open(page_of(s_))
        assert w.offers("Use the selection as it is") and w.by_id("gal-resaved") is None

def test_t4_a_download_gallery_built_from_a_folder_or_from_its_row_says_so_too(download_env):
    A, c, _G, _tmp, src, _host = download_env
    sid = plain_session(A, "realestate", delivery_method="link")
    w = Walker(A, c)
    w.open(page_of(sid))
    assert w.offers("Build download gallery from folder") and says_resaved(w)

    c.post("/setup/shoot", data={"preset_families": "1", "preset_realestate": "1", "preset_personal": "1"}, environ_base=E)
    own = plain_session(A, "portfolio", stage="delivered", delivery_method="link")
    put_photo(c, own, "Kitchen.jpg", (src / "Kitchen.jpg").read_bytes(), "export")
    for url in ("/", f"/session/{own}/edit"):
        w.open(url)
        assert w.offers("Build download gallery") and RESAVED in w.text(), url
    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('deliver_originals', '1')")
    for url in ("/", f"/session/{own}/edit"):
        w.open(url)
        assert w.offers("Build download gallery") and RESAVED not in w.text(), url

from test_studio_page import env as studio_site, switch_on, wait

BEHIND = "Your studio page online was made by an earlier version of Lumen Aureum."

def online_by_an_earlier_version(A, c, S, tmp, monkeypatch, name):

    import shutil
    running = A.app.config["studio_page_do_upload"].__globals__
    with monkeypatch.context() as m:
        if name == "site.js":
            m.setitem(running, "SCRIPT", running["SCRIPT"] + "\n// as it was\n")
        elif name:
            old = tmp / "earlier-assets"
            shutil.copytree(running["ASSETS"], old)
            (old / name).write_text((old / name).read_text() + "\n// as it was\n")
            m.setitem(running, "ASSETS", old)
        c.post("/settings/studio-page/upload", environ_base=E)
        wait(S)

@pytest.mark.parametrize("name", ["inquiry.js", "site.js"])
def test_t7_a_studio_page_with_older_scripts_asks_for_an_upload_until_it_is_done(studio_site, monkeypatch, name):
    A, c, S, tmp, web = studio_site
    switch_on(c)
    online_by_an_earlier_version(A, c, S, tmp, monkeypatch, name)
    was = (web / "assets" / name).read_bytes()
    assert b"as it was" in was
    w = Walker(A, c)
    w.open("/alerts")
    assert BEHIND + " Upload it again to bring it up to date." in w.text()
    link = next(n for n in w.root.iter() if n.tag == "a" and n.attrs.get("href", "").endswith("/settings/studio-page#publish"))
    w.open(link.attrs["href"])
    assert BEHIND + " Press Upload to bring it up to date." in w.by_id("publish").words()
    assert (web / "assets" / name).read_bytes() == was
    w.tap("Upload", within="publish")
    wait(S)
    assert b"as it was" not in (web / "assets" / name).read_bytes()
    for url in ("/alerts", "/settings/studio-page"):
        w.open(url)
        assert BEHIND not in w.text(), url

def test_t7_no_notice_when_nothing_changed_or_no_page_is_online(studio_site, monkeypatch):
    A, c, S, tmp, _web = studio_site
    w = Walker(A, c)

    def behind():
        out = []
        for url in ("/alerts", "/settings/studio-page"):
            w.open(url)
            out.append(BEHIND in w.text())
        assert out[0] == out[1], out
        return out[0]
    assert not behind()
    switch_on(c)
    assert not behind()
    online_by_an_earlier_version(A, c, S, tmp, monkeypatch, None)
    assert not behind()
    w.type_in("site_tagline", "Portraits by the lake")
    w.tap("Save", within="words")
    assert not behind()
    online_by_an_earlier_version(A, c, S, tmp, monkeypatch, "inquiry.js")
    assert behind()
    c.post("/settings/studio-page/take-down", environ_base=E)
    wait(S)
    assert not behind()

def test_t8_check_now_says_it_cannot_be_checked_when_nothing_could_be_read(studio, monkeypatch):
    import time
    import hostfiles
    import jobs
    from test_310_fixes import closed_usb_gallery_online
    A, c = studio
    sid, _w = closed_usb_gallery_online(A, c)
    real, down = hostfiles.read_capped, {"on": True}

    def read_capped(*a, **kw):
        if down["on"]:
            raise OSError("[Errno 111] Connection refused")
        return real(*a, **kw)
    monkeypatch.setattr(hostfiles, "read_capped", read_capped)

    def check_now():
        w = Walker(A, c)
        w.open(page_of(sid))
        w.tap("Check now")
        job = jobs.JOBS[A.client_check_key(1)]
        for _ in range(200):
            if job["state"] != "running":
                break
            time.sleep(0.05)
        w.open(page_of(sid))
        return w.by_id("from-client").words()
    line = check_now()
    assert line.startswith("From the client: can't be checked right now: the web host could not be reached. "
                           "The app tries again at its next regular check."), line
    assert "nothing new" not in line and "just now" not in line

    A.hooks.client_checks.append(lambda sids: dict(got=[], failed=False, read=True))
    line = check_now()
    assert line.startswith("From the client, checked just now: nothing new from the client. The web host could not be "
                           "reached for part of it"), line

    down["on"] = False
    assert check_now().startswith("From the client, checked just now: nothing new from the client.")

def past(w):

    ul = w.by_id("past-steps")
    lines = [n for n in ul.iter() if n.tag == "li"]
    return (" ".join(n.words() for n in lines if "ui-past-skipped" not in n.cls()),
            [n.words() for n in lines if "ui-past-skipped" in n.cls()])

@pytest.mark.parametrize("said_no", [False, True])
def test_t3_a_deposit_skipped_and_then_paid_reads_received(studio, said_no):
    A, c = studio
    sid = booked(A, c)
    w = Walker(A, c)
    w.open(page_of(sid))
    w.tap("Skip", within="row-deposit_paid")
    w.open(page_of(sid))
    assert any("Deposit Skipped" in l_ for l_ in past(w)[1]), past(w)
    if said_no:
        w.tap("The client said no", within="past-steps")
        w.open(page_of(sid))
        assert any("Client didn't want it" in l_ for l_ in past(w)[1])
    pay_deposit(A, sid)
    w.open(page_of(sid))
    done, skipped = past(w)
    assert "Deposit received" in done and not any("Deposit " in l_ for l_ in skipped), (done, skipped)
    sql(A, "DELETE FROM payments WHERE session_id=?", (sid,))
    w.open(page_of(sid))
    assert any("Deposit " in l_ for l_ in past(w)[1])

def test_t3_an_agreement_skipped_and_then_signed_reads_signed(studio):
    A, c = studio
    sid = booked(A, c)
    w = Walker(A, c)
    w.open(page_of(sid))
    w.tap("Skip", within="row-agreement_signed")
    press_on_the_agreement(A, c, sid, "Mark signed")
    w.open(page_of(sid))
    done, skipped = past(w)
    assert "Agreement signed" in done and not any("Agreement " in l_ for l_ in skipped), (done, skipped)

