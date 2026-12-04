import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clockpin import freeze_clock
from helpers import fresh_modules, signed_in_client

TEMPLATES = os.path.join(ROOT, "templates")
E = {"REMOTE_ADDR": "127.0.0.1"}

def _rows():
    out = []
    for name in sorted(os.listdir(TEMPLATES)):
        if not name.endswith(".html"):
            continue
        text = open(os.path.join(TEMPLATES, name)).read()
        for m in re.finditer(r'<div class="hrow\b', text):
            out.append((name, text[m.start():text.find('<div class="htext"', m.start()) + 20]))
    return out

def test_every_history_row_has_time_icon_text_in_that_order():
    rows = _rows()
    assert {n for n, _ in rows} >= {"client.html", "client_stage.html", "history.html", "auth_security.html"}
    for name, row in rows:
        t, i, x = row.find('class="htime"'), row.find("sym("), row.find('<div class="htext"')
        assert 0 < t < i < x, (name, row[:300])
        assert row[t:i].count("</span>") == 1 and "<div" not in row[t:i], name

def test_the_grid_has_a_column_for_each_cell():
    css = open(os.path.join(ROOT, "static", "style.css")).read()
    cols = re.findall(r"\.hrow \{[^}]*grid-template-columns: ([^;]+);", css)
    assert cols and all(c.split()[1] == "24px" for c in cols)

@pytest.fixture
def studio(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos")):
        monkeypatch.setenv(k, str(tmp_path / v))
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    return A, signed_in_client(A)

def test_a_client_without_sessions_shows_history_rows_with_their_icon(studio):
    A, c = studio
    con = A.connect()
    con.execute("INSERT INTO households (name) VALUES ('The Sample Family')")
    hid = con.execute("SELECT id FROM households WHERE name='The Sample Family'").fetchone()[0]
    con.commit()
    con.close()
    con = A.connect()
    con.execute("INSERT INTO log (household_id, channel, summary, at) VALUES (?, 'call', 'Asked about spring dates', "
                "'2026-06-16 10:00:00')", (hid,))
    con.execute("INSERT INTO audit (at, action, who, household_id) VALUES ('2026-06-16 11:00:00', 'Client details "
                "changed', 'Owner', ?)", (hid,))
    con.commit()
    con.close()
    page = c.get(f"/client/{hid}", environ_base=E).get_data(as_text=True)
    block = page[page.index('id="client-history"'):]
    block = block[:block.index("</div></div>", block.rindex('class="htext"')) + 12]
    rows = re.findall(r'<div class="hrow[^"]*">(.*?)<div class="htext">', block, re.S)
    assert rows, block[:500]
    for r in rows:
        assert '<span class="htime">' in r and '<span class="ms ' in r, r

