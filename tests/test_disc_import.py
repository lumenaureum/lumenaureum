import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_decided_edge_cases import env, one, run
from test_37_155 import _upload, _token, _check, _confirm, _all, E

import client_csv as CC
from formats import phone_look

OTHER_APP = ["Full Name", "First Name", "Last Name", "Project Name", "Partner Name", "Email", "Phone", "Project Date"]

def test_only_the_person_name_column_is_guessed_as_the_name():
    got = dict(zip(OTHER_APP, CC.guess(OTHER_APP)))
    assert got["Full Name"] == "person"
    assert got["First Name"] == got["Last Name"] == ""
    assert got["Project Name"] == got["Partner Name"] == ""
    rows = [["Hannah Whitfield", "Hannah", "Whitfield", "Hannah & Cole Wedding", "Cole Brannon", "h@example.com",
             "8285550101", "10/02/2027"]]
    p = CC.groups(CC.records(OTHER_APP, rows, CC.guess(OTHER_APP)))[0][0]["people"][0]
    assert p["name"] == "Hannah Whitfield"

def test_first_and_last_name_still_combine():
    h = ["First Name", "Last Name", "Project Name", "Email"]
    assert CC.guess(h) == ["person", "person", "", "email"]
    p = CC.groups(CC.records(h, [["Ann", "Lee", "Lee Wedding", "a@example.com"]], CC.guess(h)))[0][0]["people"][0]
    assert p["name"] == "Ann Lee"

def test_the_preview_shows_the_first_rows_unfolded_and_the_household_line(env):
    A, c = env
    page = c.get("/clients/import", environ_base=E).get_data(as_text=True)
    assert "Rows with the same Client name become one client, a household" in page
    tok = _token(_upload(c, b"Name,Email\nAva Stone,ava@example.com\nJo Park,jo@example.com\n"))
    page = _check(A, c, tok)
    first = page.split('id="first-added"')[1].split("</div>\n")[0]
    assert "Ava Stone" in first and "Jo Park" in first
    assert "Rows with the same Client name become one client" in page

def test_labels_and_source_import_onto_the_client(env):
    A, c = env
    raw = (b"First Name,Last Name,Email,Company,Tags,Lead Source\n"
           b"Karen,Whitfield,karen@example.com,Whitfield & Co. Realty,Agent;Repeat,Referral\n"
           b"Sam,Ray,sam@example.com,,\"agent, vip\",Instagram\n")
    tok = _token(_upload(c, raw))
    page = _check(A, c, tok)
    assert '<option value="labels" selected>Labels</option>' in page
    assert '<option value="source" selected>Source</option>' in page
    assert "labels: Agent, Repeat" in page
    r = _confirm(A, c, tok)
    assert r.status_code == 302
    hid = one(A, "SELECT id FROM households WHERE name='Whitfield & Co. Realty'")[0]
    assert one(A, "SELECT source FROM households WHERE id=?", (hid,))[0] == "Referral"
    assert sorted(r_[0] for r_ in _all(A, "SELECT label FROM client_labels WHERE household_id=?", (hid,))) == \
        ["Agent", "Repeat"]
    sam = one(A, "SELECT id FROM households WHERE name='Sam Ray'")[0]

    assert sorted(r_[0] for r_ in _all(A, "SELECT label FROM client_labels WHERE household_id=?", (sam,))) == \
        ["Agent", "vip"]

def test_an_import_with_labels_can_still_be_removed(env):
    A, c = env
    tok = _token(_upload(c, b"Name,Email,Tags\nAva Stone,ava@example.com,Agent\n"))
    _confirm(A, c, tok)
    ava = one(A, "SELECT id FROM households WHERE name='Ava Stone'")[0]
    bid = A.json.loads(one(A, "SELECT value FROM settings WHERE key='client_imports'")[0])[-1]["id"]
    c.post(f"/clients/import/batch/{bid}/remove", environ_base=E)
    assert not one(A, "SELECT 1 FROM households WHERE id=?", (ava,))

def test_a_label_added_since_keeps_the_client(env):
    A, c = env
    tok = _token(_upload(c, b"Name,Email,Tags\nAva Stone,ava@example.com,Agent\n"))
    _confirm(A, c, tok)
    ava = one(A, "SELECT id FROM households WHERE name='Ava Stone'")[0]
    run(A, "INSERT INTO client_labels (household_id, label) VALUES (?, 'Slow to pay')", (ava,))
    bid = A.json.loads(one(A, "SELECT value FROM settings WHERE key='client_imports'")[0])[-1]["id"]
    c.post(f"/clients/import/batch/{bid}/remove", environ_base=E)
    assert one(A, "SELECT 1 FROM households WHERE id=?", (ava,))

def test_update_adds_labels_and_a_missing_source(env):
    A, c = env
    run(A, "UPDATE households SET name='Lane', source='' WHERE id=1;"
           "INSERT INTO people (household_id, name, role, email) VALUES (1, 'Robin Lane', 'parent', 'robin@example.com');")
    tok = _token(_upload(c, b"Name,Email,Tags,Source\nRobin Lane,robin@example.com,Repeat,Referral\n"))
    r = _confirm(A, c, tok, picks={"pick_g2": "update"})
    assert r.status_code == 302
    assert one(A, "SELECT source FROM households WHERE id=1")[0] == "Referral"
    assert [r_[0] for r_ in _all(A, "SELECT label FROM client_labels WHERE household_id=1")] == ["Repeat"]

def test_imported_clients_read_imported_not_new_contact(env):
    A, c = env
    tok = _token(_upload(c, b"Name,Email\nKaren Whitfield,karen@example.com\n"))
    _confirm(A, c, tok)
    page = c.get("/inquiry", environ_base=E).get_data(as_text=True)
    karen = page.split("Karen Whitfield</span>")[1][:80]
    assert "Imported" in karen and "New contact" not in karen
    lane = page.split("Lane</span>")[1][:80]
    assert "New contact" in lane

def test_us_phone_numbers_show_one_way(env):
    for typed in ("(614) 555-0101", "614-555-0101", "6145550101", "+1 614 555 0101", "1.614.555.0101"):
        assert phone_look(typed) == "(614) 555-0101", typed
    for kept in ("+44 20 7946 0958", "555-1234", "614-555-0101 ext 2", "call the office"):
        assert phone_look(kept) == kept
    A, c = env
    tok = _token(_upload(c, b"Name,Phone\nAva Stone,6145550103\nJo Park,+1 614 555 0105\n"))
    _confirm(A, c, tok)
    page = c.get("/clients", environ_base=E).get_data(as_text=True)
    assert "(614) 555-0103" in page and "(614) 555-0105" in page and "6145550103</" not in page

