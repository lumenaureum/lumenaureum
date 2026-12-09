import os
import sys
import time as _time
from datetime import date, time, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import NEW_YORK, freeze_clock
from test_user_testing_fixes import _app

pytestmark = pytest.mark.nightly

START = date(2026, 10, 14)

@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    _time.tzset()
    freeze_clock(monkeypatch, on=START, at=time(12, 0))
    A, _c = _app(tmp_path, monkeypatch)
    con = A.connect()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('timezone', 'America/New_York')")
    con.commit(); con.close()
    A.apply_settings()
    return A, monkeypatch

def at(mp, day, hh, mm=0):

    freeze_clock(mp, on=day, at=time(hh, mm), tz=NEW_YORK)

class Ctx:

    def __init__(self, A):
        self.A = A

    def __enter__(self):
        self.cm = self.A.app.test_request_context()
        self.cm.__enter__()
        self.A.db()
        return self.A

    def __exit__(self, *exc):
        if not exc[0]:
            self.A.db().commit()
        return self.cm.__exit__(*exc)

def test_new_york_late_evening_is_still_today_though_utc_is_tomorrow(studio):
    A, mp = studio
    at(mp, date(2026, 10, 20), 23, 30)
    with Ctx(A):
        assert A.today() == date(2026, 10, 20)
        assert A.now_local().startswith("2026-10-20 23:30") and A.now_utc().startswith("2026-10-21 03:30")
        sid = A.create_session(1, "family", stage="booked")
        day = A.q("SELECT at FROM stage_log WHERE session_id=?", (sid,), one=True)["at"]
    assert day == "2026-10-20"

def test_just_after_new_york_midnight_is_the_new_day(studio):
    A, mp = studio
    at(mp, date(2026, 10, 21), 0, 30)
    with Ctx(A):
        assert A.today() == date(2026, 10, 21)
        sid = A.create_session(1, "family", stage="booked")
        assert A.q("SELECT at FROM stage_log WHERE session_id=?", (sid,), one=True)["at"] == "2026-10-21"

def _plan(A, shoot):
    sid = A.create_session(1, "family", stage="booked", shoot_date=shoot)
    A.x("UPDATE sessions SET installments=3 WHERE id=?", (sid,))
    A.x("INSERT INTO lines (session_id, label, amount) VALUES (?, 'Session', 900)", (sid,))
    return [r_["due"] for r_ in A.installment_schedule(sid)], A.installment_schedule(sid)[0]["spacing"]

def test_month_end_clamping_by_itself(studio):
    A, _mp = studio
    assert A.months_after(date(2027, 1, 31), 1) == date(2027, 2, 28)
    assert A.months_after(date(2027, 1, 31), 2) == date(2027, 3, 31)
    assert A.months_after(date(2026, 8, 31), 1) == date(2026, 9, 30)
    assert A.months_after(date(2026, 12, 31), 2) == date(2027, 2, 28)
    assert A.months_after(date(2027, 12, 31), 2) == date(2028, 2, 29)
    assert A.months_after(date(2028, 2, 29), 12) == date(2029, 2, 28)

def test_a_plan_booked_on_january_31_pays_on_each_months_last_day(studio):
    A, mp = studio
    at(mp, date(2027, 1, 31), 12)
    with Ctx(A):
        dues, spacing = _plan(A, "2027-11-15")
    assert spacing == "monthly" and dues[:2] == ["2027-02-28", "2027-03-31"]

def test_a_plan_booked_on_january_31_of_a_leap_year_pays_on_february_29(studio):
    A, mp = studio
    at(mp, date(2028, 1, 31), 12)
    with Ctx(A):
        dues, _s = _plan(A, "2028-11-15")
    assert dues[:2] == ["2028-02-29", "2028-03-31"]

def test_a_plan_booked_on_leap_day_keeps_the_29th(studio):
    A, mp = studio
    at(mp, date(2028, 2, 29), 12)
    with Ctx(A):
        dues, _s = _plan(A, "2028-11-15")
    assert dues[:2] == ["2028-03-29", "2028-04-29"]

def test_a_plan_booked_late_on_january_31_in_new_york_is_booked_on_the_31st(studio):
    A, mp = studio
    at(mp, date(2027, 1, 31), 23, 45)
    with Ctx(A):
        dues, _s = _plan(A, "2027-11-15")
    assert dues[0] == "2027-02-28"

LEAPLING = dict(name="Sam", role="adult", relation="", is_minor=0, minor_box=None, birth_date="2008-02-29")

def test_born_on_leap_day_turns_18_on_march_1_in_a_common_year(studio):
    A, mp = studio
    at(mp, date(2026, 2, 28), 12)
    with Ctx(A):
        assert A.minor_on(LEAPLING) is True and A.age_of(LEAPLING) == 17
    at(mp, date(2026, 3, 1), 0, 5)
    with Ctx(A):
        assert A.minor_on(LEAPLING) is False and A.age_of(LEAPLING) == 18

def test_turning_18_is_judged_on_the_shoot_day_not_today(studio):
    A, mp = studio
    at(mp, date(2026, 1, 10), 12)
    with Ctx(A):
        assert A.minor_on(LEAPLING) is True
        assert A.minor_on(LEAPLING, "2026-02-28") is True
        assert A.minor_on(LEAPLING, "2026-03-01") is False
    born_feb_28 = dict(LEAPLING, birth_date="2008-02-28")
    with Ctx(A):
        assert A.minor_on(born_feb_28, "2026-02-28") is False

def test_turning_18_late_on_the_eve_in_new_york_is_not_yet_18(studio):
    A, mp = studio
    born = dict(LEAPLING, birth_date="2008-10-21")
    at(mp, date(2026, 10, 20), 23, 59)
    with Ctx(A):
        assert A.minor_on(born) is True
    at(mp, date(2026, 10, 21), 0, 0)
    with Ctx(A):
        assert A.minor_on(born) is False

def test_invoice_numbers_start_the_new_run_at_new_york_midnight(studio):
    A, mp = studio
    at(mp, date(2026, 12, 31), 20, 0)
    with Ctx(A):
        a_ = A.create_session(1, "family")
        assert A.doc_number(a_, "INV") == "INV-2026-0001"
    at(mp, date(2026, 12, 31), 23, 59)
    with Ctx(A):
        b_ = A.create_session(1, "family")
        assert A.doc_number(b_, "INV") == "INV-2026-0002"
    at(mp, date(2027, 1, 1), 0, 1)
    with Ctx(A):
        c_ = A.create_session(1, "family")
        assert A.doc_number(c_, "INV") == "INV-2027-0001"
        assert A.doc_number(a_, "INV") == "INV-2026-0001"
        assert A.q("SELECT issued FROM doc_numbers WHERE session_id=?", (c_,), one=True)["issued"] == "2027-01-01"

def test_a_start_time_the_clocks_skip_is_noticed():
    import calfeed
    assert calfeed.skipped_time("2027-03-14", "02:30", NEW_YORK) is True
    assert calfeed.skipped_time("2027-03-14", "03:30", NEW_YORK) is False
    assert calfeed.skipped_time("2027-03-13", "02:30", NEW_YORK) is False
    assert calfeed.skipped_time("2027-11-07", "01:30", NEW_YORK) is False

def test_a_shoot_across_a_clock_change_keeps_its_real_length():
    import calfeed
    back = calfeed.entry("s", "Shoot", "2027-11-07", "01:30", 60, NEW_YORK)

    assert (back["end"].astimezone(timezone.utc) - back["start"].astimezone(timezone.utc)) == timedelta(minutes=60)
    assert back["start"].utcoffset() == timedelta(hours=-4) and back["end"].utcoffset() == timedelta(hours=-5)
    assert calfeed._utc(back["start"]) == "20271107T053000Z" and calfeed._utc(back["end"]) == "20271107T063000Z"
    fwd = calfeed.entry("s", "Shoot", "2027-03-14", "01:30", 90, NEW_YORK)
    assert fwd["end"].astimezone(timezone.utc) - fwd["start"].astimezone(timezone.utc) == timedelta(minutes=90)
    assert (fwd["end"].hour, fwd["end"].minute) == (4, 0)

def test_today_holds_through_both_clock_change_nights(studio):
    A, mp = studio
    for day_, hm in ((date(2027, 3, 13), (23, 30)), (date(2027, 3, 14), (23, 30)),
                     (date(2027, 11, 6), (23, 30)), (date(2027, 11, 7), (23, 30)), (date(2027, 3, 14), (3, 1))):
        at(mp, day_, *hm)
        with Ctx(A):
            assert A.today() == day_, (day_, hm)
            assert A.now_local()[:16] == f"{day_.isoformat()} {hm[0]:02d}:{hm[1]:02d}"

def test_the_old_year_stays_open_through_january_and_closes_on_february_1(studio):
    A, mp = studio
    at(mp, date(2026, 12, 31), 23, 59)
    with Ctx(A):
        assert A.books_open_from() == "2026-01-01"
        assert A.closed_year_refusal("2025-12-31") and not A.closed_year_refusal("2026-12-31")
    at(mp, date(2027, 1, 1), 0, 1)
    with Ctx(A):
        assert A.books_open_from() == "2026-01-01"
        assert not A.closed_year_refusal("2026-12-30") and A.closed_year_refusal("2025-12-31")
        assert A.year_closed(2025) and not A.year_closed(2026)
    at(mp, date(2027, 1, 31), 20, 0)
    with Ctx(A):
        assert A.books_open_from() == "2026-01-01"
    at(mp, date(2027, 2, 1), 0, 1)
    with Ctx(A):
        assert A.books_open_from() == "2027-01-01"
        assert "2026 is closed" in A.closed_year_refusal("2026-12-30")
        assert A.closed_year_change_refusal("2026-12-30") and not A.closed_year_change_refusal("2027-01-02")

def test_closing_last_year_by_hand_in_january_closes_it_at_once(studio):
    A, mp = studio
    at(mp, date(2027, 1, 3), 9)
    with Ctx(A):
        A.x("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '2026')", (A.BOOKS_CLOSED_KEY,))
    with Ctx(A):
        assert A.books_open_from() == "2027-01-01" and A.closed_year_refusal("2026-12-31")

def test_new_years_eve_late_in_new_york_is_still_the_old_year(studio):
    A, mp = studio
    at(mp, date(2027, 12, 31), 22, 0)
    with Ctx(A):
        assert A.books_open_from() == "2027-01-01" and not A.closed_year_refusal("2027-12-31")

