import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_client_page_141 import E, _needs, _page, _session, env
from test_walk_15 import _x
from clockpin import freeze_clock

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):

    freeze_clock(monkeypatch)

def _lead(needs):
    return re.findall(r'class="ui-btn ui-btn-primary" href="[^"]*">([^<]+)</a>', needs)

def _starts_on(needs):
    return re.search(r'name="how" value="([^"]+)" checked', needs).group(1)

def test_with_an_email_it_leads_with_email(env):
    A, c = env
    _session(A, "inquiry", days=None, msg="Any weekend dates?")
    needs = _needs(_page(c))
    assert _lead(needs) == ["Reply by email"] and _starts_on(needs) == "email"

def test_a_phoned_in_inquiry_with_no_email_leads_with_a_call(env):
    A, c = env
    _session(A, "inquiry", days=None)
    _x(A, "UPDATE people SET email='', phone='555-201-0100' WHERE household_id=1")
    _x(A, "INSERT INTO log (household_id, session_id, channel, summary, at) VALUES (1, 1, 'call', 'Called about family photos', ?)",
       (A.today().isoformat() + " 09:00:00",))
    needs = _needs(_page(c))
    assert _lead(needs) == ["Call 555-201-0100"] and 'href="tel:5552010100"' in needs
    assert ">Reply by email</a>" in needs and ">Reply by text</a>" in needs
    assert _starts_on(needs) == "call"

def test_written_with_only_a_phone_number_it_leads_with_a_text(env):
    A, c = env
    _session(A, "inquiry", days=None, msg="Text me about dates?")
    _x(A, "UPDATE people SET email='', phone='555-201-0100' WHERE household_id=1")
    needs = _needs(_page(c))
    assert _lead(needs) == ["Reply by text"] and _starts_on(needs) == "text"

