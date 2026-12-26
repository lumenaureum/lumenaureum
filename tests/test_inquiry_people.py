import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C0
from journey_env import E, make_studio, new_session, one, run, sql
from test_rc1_browser import BASE, _page, browser

@pytest.fixture
def studio(tmp_path, monkeypatch):
    return make_studio(tmp_path, monkeypatch)

def rows(A, query, args=()):
    con = A.connect()
    try:
        return [tuple(r) for r in con.execute(query, args)]
    finally:
        con.close()

def people(A, sid):
    return rows(A, """SELECT p.name, p.relation, p.role, p.is_minor, p.birth_year, p.age_approx, p.grad_year FROM people p
                      JOIN session_people s ON s.person_id=p.id WHERE s.session_id=? ORDER BY p.id""", (sid,))

def inquire(A, c, **kw):
    r = c.post("/inquiry", data={"household_id": "1", "type": "family", "minor_shown": "1", **kw}, environ_base=E)
    assert r.status_code == 302, r.status_code
    return one(A, "SELECT MAX(id) FROM sessions")[0]

def test_every_row_lands_on_the_session_and_every_minor_gets_a_release(studio):
    A, c = studio
    year = run(A, lambda: A.today().year)
    sid = inquire(A, c, subjects="1", subject_name="Ava", subject_relation="daughter", subject_age="7", subject_minor="1",
                  subject_name_2="Ben", subject_relation_2="son", subject_age_2="4",
                  subject_name_3="Grandma Jo", subject_relation_3="grandmother", subject_age_3="70", subject_age_approx_3="1",
                  subject_name_4=" ", subject_age_4="9",
                  subject_name_5="Mia and Noah", subject_minor_5="1")
    assert people(A, sid) == [
        ("Dana Hollis", "", "adult", 0, None, 0, None),
        ("Ava", "daughter", "child", 1, year - 7, 0, None), ("Ben", "son", "child", 1, year - 4, 0, None),
        ("Grandma Jo", "grandmother", one(A, "SELECT role FROM people WHERE name='Grandma Jo'")[0], 0, year - 70, 1, None),
        ("Mia", "", "child", 1, None, 0, None), ("Noah", "", "child", 1, None, 0, None)]
    released = {r[0] for r in rows(A, """SELECT p.name FROM documents d JOIN people p ON p.id=d.about_person
                                         WHERE d.session_id=? AND d.kind='release'""", (sid,))}
    assert {"Ava", "Ben", "Mia", "Noah"} <= released
    page = c.get(f"/session/{sid}/agreement", environ_base=E).get_data(as_text=True)
    for name in ("Ava", "Ben", "Grandma Jo", "Mia", "Noah"):
        assert name in page, name

def test_a_row_naming_someone_on_file_adds_no_copy_and_fills_in_what_they_lack(studio):
    A, c = studio
    year = run(A, lambda: A.today().year)
    sid = inquire(A, c, subjects="1", subject_name="Ava, Ben, and Cole", subject_name_2="Dana Hollis", subject_age_2="38", subject_relation_2="mother")
    assert [p[0] for p in people(A, sid)] == ["Dana Hollis", "Ava", "Ben", "Cole"]
    assert people(A, sid)[0][1:5] == ("mother", "adult", 0, year - 38)

def test_two_rows_are_two_people_even_with_one_name(studio):
    A, c = studio
    year = run(A, lambda: A.today().year)
    sid = inquire(A, c, subject_name="Sam", subject_age="40", subject_name_2="Sam", subject_age_2="6", subject_minor_2="1")
    assert [(p[0], p[2], p[3], p[4]) for p in people(A, sid)] == [("Sam", "adult", 0, year - 40), ("Sam", "child", 1, year - 6)]
    assert one(A, """SELECT COUNT(*) FROM documents d JOIN people p ON p.id=d.about_person WHERE d.session_id=? AND d.kind='release'
                     AND p.is_minor=1""", (sid,))[0] == 1
    again = inquire(A, c, subject_name="Lee", subject_name_2="Lee")
    assert [p[0] for p in people(A, again)] == ["Lee", "Lee"]

@pytest.mark.parametrize("typed", [dict(subject_name="Ava", subject_age="7", subject_minor="1"), dict(subject_name="Ava, 7"),
                                   dict(subject_name="Ben and Ava 7")])
def test_a_child_with_the_name_of_an_adult_on_file_is_someone_new_and_the_page_says_so(studio, typed):
    A, c = studio
    sql(A, "INSERT INTO people (household_id, name, role) VALUES (1, 'Ava Hollis', 'adult')")
    r = c.post("/inquiry", data={"household_id": "1", "type": "family", "minor_shown": "1", **typed}, environ_base=E, follow_redirects=True)
    sid = one(A, "SELECT MAX(id) FROM sessions")[0]
    ava = [p for p in people(A, sid) if p[0] == "Ava"][0]
    assert ava[2:4] == ("child", 1)
    assert one(A, """SELECT 1 FROM documents d JOIN people p ON p.id=d.about_person WHERE d.session_id=? AND d.kind='release'
                     AND p.name='Ava'""", (sid,))
    assert one(A, "SELECT role, is_minor, birth_year FROM people WHERE name='Ava Hollis'")[0:3] == ("adult", 0, None)
    assert "Ava was added as a new person, because the Ava Hollis already on file" in r.get_data(as_text=True)

def test_the_same_child_a_birthday_later_is_the_same_child(studio):
    A, c = studio
    year = run(A, lambda: A.today().year)
    sql(A, "INSERT INTO people (household_id, name, role, is_minor, birth_year) VALUES (1, 'Ava', 'child', 1, ?)", (year - 6,))
    sid = inquire(A, c, subject_name="Ava", subject_age="7", subject_minor="1")
    assert one(A, "SELECT COUNT(*) FROM people WHERE name='Ava'")[0] == 1 and people(A, sid)[0][4] == year - 6

def test_each_row_has_its_own_grad_year(studio):
    A, c = studio
    c.post("/setup/shoot", data={"preset_seniors": "1"}, environ_base=E)
    sid = inquire(A, c, type="senior", subject_name="Ava", grad_year="2027", subject_name_2="Ben", grad_year_2="2028")
    assert [(p[0], p[6]) for p in people(A, sid)] == [("Ava", 2027), ("Ben", 2028)]

def test_who_is_coming_is_asked_nowhere_and_its_answers_stay(studio):
    A, c = studio
    assert all(C0.WHO_IS_COMING not in qs for qs in A.C.INTAKE.values())
    assert "Who is coming" not in c.get("/inquiry?hid=1&type=family", environ_base=E).get_data(as_text=True)
    sid = new_session(A)
    assert "Who is coming" not in c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    assert "Who is coming" not in json.dumps(run(A, lambda: A.intake_draft(sid)))
    done = lambda: run(A, lambda: A.AUTO["intake_done"][1](dict(s=A.q("SELECT * FROM sessions WHERE id=?", (sid,), one=True),
                                                                intake=json.loads(A.q("SELECT intake FROM sessions WHERE id=?", (sid,), one=True)["intake"]))))
    sql(A, "UPDATE sessions SET intake=? WHERE id=?", (json.dumps({"who": "Four of us", "looks": "casual", "outfits": "2"}), sid))
    assert done()
    assert "Four of us" in c.get(f"/session/{sid}/edit", environ_base=E).get_data(as_text=True)
    c.post(f"/session/{sid}/intake", data={"looks": "formal", "outfits": "2"}, environ_base=E)
    got = json.loads(one(A, "SELECT intake FROM sessions WHERE id=?", (sid,))[0])
    assert got["who"] == "Four of us" and got["looks"] == "formal" and done()

def test_a_list_of_questions_saved_with_it_loses_only_it(studio):
    A, _c = studio
    t = {"kind": "portrait", "questions": [["who", "Who is coming"], ["q1", "Favorite color"]]}
    assert A.C.type_questions(t) == [("q1", "Favorite color")]
    assert A.C.type_questions({"kind": "portrait", "questions": [["who", "Who else is in the photos"]]}) == [("who", "Who else is in the photos")]

@pytest.mark.parametrize("width", [1280, 390])
def test_rows_are_added_by_keyboard_and_come_back_after_a_reload(browser, studio, width):
    A, c = studio
    ctx, p = _page(browser, c, width=width)
    p.goto(BASE + "/inquiry?hid=1&type=family")
    p.fill("[name=subject_name]", "Ava")
    add = p.locator("[data-person-add]")
    add.focus()
    p.keyboard.press("Enter")
    assert p.evaluate("document.activeElement.name") == "subject_name_2"
    p.keyboard.type("Ben")
    p.keyboard.press("Tab")
    p.keyboard.type("son")
    p.keyboard.press("Tab")
    p.keyboard.type("4")
    assert p.is_checked("[name=subject_minor_2]")
    add.click()
    p.keyboard.type("Cole")
    add.click()
    p.locator("[data-person]").nth(2).locator("[data-person-off]").click()
    assert p.locator("[data-person]").count() == 2 and p.evaluate("document.activeElement.hasAttribute('data-person-add')")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.on("dialog", lambda d: d.accept())
    p.reload()
    assert p.input_value("[name=subject_name_2]") == "Ben" and p.input_value("[name=subject_relation_2]") == "son"
    assert p.input_value("[name=subject_age_2]") == "4" and p.input_value("[name=subject_name_3]") == "Cole"
    p.click("text=Create inquiry")
    p.wait_for_load_state()
    sid = one(A, "SELECT MAX(id) FROM sessions")[0]
    assert [(x[0], x[3]) for x in people(A, sid)] == [("Dana Hollis", 0), ("Ava", 0), ("Ben", 1), ("Cole", 0)]
    ctx.close()

