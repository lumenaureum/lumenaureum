import re

from test_yearclose_160 import E, _book, env, one, post, text

def form(c, url, rid):
    p = c.get(url, environ_base=E).get_data(as_text=True)
    f = p.split(f'action="/money/expense/{rid}/correct"', 1)[1].split("</form>", 1)[0]
    m = re.search(r'name="miles_should_be" value="([^"]*)"', f)
    return re.search(r'name="should_be" value="([^"]*)"', f).group(1), m and m.group(1)

def net(A, rid):
    r = one(A, "SELECT ROUND(SUM(amount), 2), ROUND(SUM(miles), 2) FROM expenses WHERE id=? OR corrects=?", (rid, rid))
    return r[0], r[1]

def test_correct_starts_from_what_stands_and_changes_only_what_was_changed(env):
    A, c, freeze = env
    freeze("2026-12-30")
    _book(A, c)
    post(c, "/session/1/money", what="expense", label="Lodging and drive", miles="121.6", amount="349", date="2026-12-30")
    post(c, "/money/overhead", label="Lens cap", amount="12", date="2026-12-30")
    freeze("2027-02-10")
    assert form(c, "/session/1/edit", 1) == ("349.00", "121.6")

    p = post(c, "/money/expense/1/correct", should_be="349.00", miles_should_be="130", why="long way", back="/session/1/edit")
    assert net(A, 1) == (349.0, 130.0)
    page = text(c.get("/session/1/edit", environ_base=E).get_data(as_text=True))
    assert "Corrected from $349.00, 121.6 mi to $349.00, 130 mi, recorded on" in page, p
    assert form(c, "/session/1/edit", 1) == ("349.00", "130")
    post(c, "/money/expense/1/correct", should_be="300", miles_should_be="", why="receipt")
    assert net(A, 1) == (300.0, 130.0)
    post(c, "/money/expense/1/correct", should_be="", miles_should_be="120", why="odometer")
    assert net(A, 1) == (300.0, 120.0)
    n = one(A, "SELECT COUNT(*) FROM expenses")[0]
    post(c, "/money/expense/1/correct", should_be="300.00", miles_should_be="120", why="nothing changed")
    post(c, "/money/expense/1/correct", should_be="", miles_should_be="", why="nothing typed")
    assert one(A, "SELECT COUNT(*) FROM expenses")[0] == n and net(A, 1) == (300.0, 120.0)
    assert form(c, "/money?year=2026", 2) == ("12.00", None)

def test_correct_on_a_payment_starts_from_what_stands(env):
    A, c, freeze = env
    freeze("2026-12-30")
    _book(A, c)
    post(c, "/session/1/money", what="payment", kind="deposit", amount="108", received="2026-12-30", method="check")
    freeze("2027-02-10")
    p = c.get("/session/1/edit", environ_base=E).get_data(as_text=True)
    assert 'name="should_be" value="108.00"' in p
    post(c, "/money/payment/1/correct", should_be="", why="nothing typed")
    assert one(A, "SELECT COUNT(*) FROM payments")[0] == 1
    post(c, "/money/payment/1/correct", should_be="54", why="half")
    p = c.get("/session/1/edit", environ_base=E).get_data(as_text=True)
    assert "Corrected from $108.00 to $54.00, recorded on" in text(p) and 'name="should_be" value="54.00"' in p

def test_the_rate_a_client_reads_is_the_rate_they_are_billed_at(env):
    A, c, _freeze = env
    C = A.C
    assert [C.rate_words(r) for r in (0.7, 0.725, 0.67, 1, 0.0725, "0.725")] == ["$0.70", "$0.725", "$0.67", "$1.00", "$0.0725", "$0.725"]
    for typed, words in (("0.725", "then $0.725 a mile"), ("0.70", "then $0.70 a mile")):
        con = A.connect()
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('mileage_rate', ?)", (typed,))
        con.commit()
        con.close()
        assert words in " ".join(t for _h, t in C.build_terms("family"))
    with A.app.test_request_context():
        con = A.connect()
        con.execute("UPDATE settings SET value='0.725' WHERE key='mileage_rate'")
        con.commit()
        con.close()
        assert "$0.72 a mile" in " ".join(t for _h, t in C.build_terms("family", old=True))

