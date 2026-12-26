import json
import os
import re
import sys
from datetime import timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from test_client_page_141 import E, _page, _session, env
from test_39_155 import q, run

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):

    freeze_clock(monkeypatch)

def test_a_note_typed_on_a_new_inquiry_is_the_photographers_note(env):
    A, c = env
    r = c.post("/inquiry", data={"household_id": "1", "type": "family", "channel": "email",
                                 "note": "Found me on Instagram. Proposal sent from the old app 12/15."}, environ_base=E)
    assert r.status_code == 302
    sid = q(A, "SELECT id FROM sessions WHERE household_id=1 ORDER BY id DESC LIMIT 1")[0][0]
    page = c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)
    msg = page.split('id="message"', 1)[1].split("</section>", 1)[0] if 'id="message"' in page else ""
    assert "Found me on Instagram" not in msg
    notes = page.split('id="notes"', 1)[1]
    assert "Found me on Instagram. Proposal sent from the old app 12/15." in notes
    rows = q(A, "SELECT channel, summary FROM log WHERE session_id=? ORDER BY id", (sid,))
    assert rows[0][1] == "Inquiry: Family" and rows[-1] == ("note", "Found me on Instagram. Proposal sent from the old app 12/15.")

def test_the_inbox_shows_the_preferred_date_in_the_app_style(env):
    A, c = env
    day = (A.today() + timedelta(days=400)).isoformat()
    run(A, "INSERT INTO studio_inquiry_review (sha256, fields, received) VALUES ('t1', ?, ?)",
        (json.dumps(dict(name="Avery Lindqvist", email="avery@example.org", date=day, type="family")),
         A.today().isoformat() + "T09:00"))
    today_ = c.get("/", environ_base=E).get_data(as_text=True)
    words = A.d(day).strftime("%a %b %-d, %Y")
    assert words in today_ and f">{day}<" not in today_

def test_finding_no_old_gallery_folders_says_nothing():
    src = (ROOT / "plugins" / "gallery.py").read_text()
    call = src[src.index('_jobs.start(app, "gallery-strays"'):].split("\n", 1)[0]
    assert "quiet=True" in call

def test_a_name_ending_in_a_period_takes_no_second_one():
    viewer = (ROOT / "plugins" / "gallery_assets" / "viewer.html").read_text()
    assert 'const ownerEnd = owner.replace(/\\.+$/, "");' in viewer
    assert '" " + ownerEnd + ". All rights reserved."' in viewer
    page = (ROOT / "plugins" / "studio_page.py").read_text()
    assert "{{ owner.rstrip('.') }}. All rights reserved." in page
    blk = viewer[viewer.index("// passphrase.js begin"):viewer.index("// passphrase.js end")]
    assert "ownerEnd" not in blk

def test_the_delivered_files_notice_takes_no_double_period():
    src = (ROOT / "plugins" / "gallery.py").read_text()
    assert "{owner.rstrip('.')}. All rights reserved." in src

def test_setup_counts_its_steps_straight_through():
    owner = (ROOT / "templates" / "auth_setup_owner.html").read_text()
    verify = (ROOT / "templates" / "auth_setup_verify.html").read_text()
    key = (ROOT / "templates" / "auth_setup_key.html").read_text()
    assert "Step 1 of 4: you" in owner and "Step 2 of 4: phone code" in verify and "Step 3 of 4: master key" in key

def test_the_setup_walk_counts_on_from_the_owner_steps():
    page = (ROOT / "templates" / "setup.html").read_text()
    assert "Step {{ loop.index + 3 }} of {{ walk|length + 3 }}" in page
    assert "loop.index + 1 }}</span>" not in page

def test_the_fingerprint_message_says_where_hosts_list_it():
    import setup as S
    m = S.first_contact_message({"host": "files.example.com"})
    assert m.startswith("First connection to files.example.com.")
    assert "help pages about SSH or SFTP" in m and "ask their support for the server's SSH key fingerprint" in m

def test_a_drive_you_plug_in_says_docker_desktop_must_mount_it_first():
    import setup as S
    p = S.PROVIDERS["local.drive"]
    assert p["where"][0].startswith("On a Mac or Windows PC with Docker Desktop")
    assert "mounted into the app's container" in p["where"][0]
    assert p["doc"][1].endswith("docs/where-it-runs.md#folders-outside-the-container")
    doc = (ROOT / "docs" / "where-it-runs.md").read_text()
    assert "\n## Folders outside the container\n" in doc

def test_phone_notices_help_is_plainer_and_the_gallery_help_names_the_credit_line(env):
    A, c = env
    page = c.get("/settings?tab=notifications", environ_base=E).get_data(as_text=True)
    assert "Install ntfy on your phone." in page
    assert "Optional messages to your phone, through ntfy: a free notice service" not in page
    looks = "".join(c.get(u_, environ_base=E).get_data(as_text=True)
                    for u_ in ("/settings?tab=branding",))
    assert "is the Credit line setting, on this page: turn it off there." in looks

def test_skip_on_the_agreement_offers_to_turn_the_step_off(env):
    A, c = env
    _session(A, "booked", days=20)
    run(A, "INSERT INTO documents (session_id, kind, status) VALUES (1, 'agreement', 'needed')")
    c.post("/close", data={"sid": "1", "step": "agreement_signed", "outcome": "na", "back": "/c/1?s=1"},
           environ_base=E)
    page = _page(c)
    hint = page.split('id="agreement-off-hint"', 1)[1].split("</small>", 1)[0]
    assert "Never needed for Family?" in hint and "Turn this step off for the type" in hint
    assert "/settings/type/family#steps" in hint

def test_the_docs_say_which_setups_run_a_business():
    for f in ("getting-started.md", "where-it-runs.md"):
        doc = (ROOT / "docs" / f).read_text()
        assert "a NAS like TrueNAS" in doc and "Docker containers with Docker Compose" in doc
        assert "where-it-runs.md#moving-your-studio-to-another-machine" in doc or "#moving-your-studio-to-another-machine" in doc
    where = (ROOT / "docs" / "where-it-runs.md").read_text()
    assert "\n### Moving your studio to another machine\n" in where and "Restore from a backup" in where

