import html
import re
from datetime import date, time, timezone

import pytest

import catalog_env as CE
from clockpin import freeze_clock
from helpers import signed_in_client
from test_170_buckets import env, jpeg, send
from test_300_plugin_install import E, studio
from test_sellers import entry

PAGES = ("/settings/plugins", "/settings/plugins?tab=installed")
LINE = "Finish your order"

@pytest.fixture
def lab(tmp_path, monkeypatch):
    freeze_clock(monkeypatch)
    CE.use_test_key(monkeypatch)
    return studio(tmp_path, monkeypatch)

def keep(A, serial, sellers=()):

    import plugin_catalog as K
    from clockpin import CALM, NEW_YORK, NOON
    from datetime import datetime
    free = dict(name="alpha", title="Alpha", about="A plugin.", version="1.0.0", min_app="1.8.3",
                links=["https://lumenaureum.org/plugins/alpha-1.0.0.json"], sha256="0" * 64)
    c = dict(CE.catalog([free], serial=serial, issued=datetime.combine(CALM, NOON, tzinfo=NEW_YORK).astimezone(timezone.utc)))
    c.pop("signature_mldsa87")
    if sellers:
        c["sellers"] = list(sellers)
    con = A.connect()
    try:
        K.save(con, K.sign(c, CE.KEY))
        con.commit()
    finally:
        con.close()

def page(c, url):
    r = c.get(url, environ_base=E)
    assert r.status_code == 200, url
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", r.get_data(as_text=True), flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())

def test_finish_your_order_is_offered_only_while_the_list_names_a_seller(lab):
    A, c = lab
    assert not [u for u in PAGES if LINE in page(c, u)]
    keep(A, 5)
    assert not [u for u in PAGES if LINE in page(c, u)]
    assert all("Add a plugin" in page(c, u) for u in PAGES)
    keep(A, 6, [entry(order="order.php")])
    assert [u for u in PAGES if LINE in page(c, u)] == list(PAGES)
    keep(A, 7)
    assert not [u for u in PAGES if LINE in page(c, u)]

def test_the_finish_page_opened_by_hand_never_goes_in_a_circle(lab):
    A, c = lab
    url = "/settings/plugins/finish?o=txn_01h04vsbhqc62t8hmd4z3b578c"
    p = page(c, url)
    assert "Get the plugin list" in p and "no order to finish" not in p
    keep(A, 5)
    p = page(c, url)
    assert "There is no order to finish: nothing in Lumen Aureum's plugin list is for sale." in p
    assert "Get the plugin list" not in p and "Finish the order" not in p
    raw = c.get(url, environ_base=E).get_data(as_text=True)
    assert re.search(r'<a [^>]*href="/settings/plugins"[^>]*>Back to Plugins</a>', raw)
    keep(A, 6, [entry(order="order.php")])
    p = page(c, url)
    assert "Finish your order from Walk Up Web" in p and "Finish the order" in p

@pytest.fixture
def evening(env, monkeypatch):

    from zoneinfo import ZoneInfo
    A, c, sid, _hid = env
    CE.use_test_key(monkeypatch)
    now = freeze_clock(monkeypatch, on=date(2026, 12, 24), at=time(20, 30))
    assert now.astimezone(timezone.utc).date() == date(2026, 12, 25)
    monkeypatch.setattr(A, "TZ", ZoneInfo("America/New_York"))
    return A, signed_in_client(A), sid

def test_the_last_check_for_updates_is_dated_on_the_studios_clock(evening):
    A, c, _sid = evening
    assert "Last checked" not in page(c, "/settings/updates")
    keep(A, 5)
    p = page(c, "/settings/updates")
    assert "Last checked Thu Dec 24." in p and "2026-12-25" not in p and "Dec 25" not in p

def test_a_newer_version_of_a_photo_is_dated_on_the_studios_clock(evening):
    A, c, sid = evening
    item = send(c, sid, "one.jpg", jpeg(), "export")
    assert item["ok"]
    con = A.connect()
    fid = con.execute("SELECT id FROM photo_files WHERE name='one.jpg'").fetchone()[0]
    con.close()
    assert send(c, sid, "one-new.jpg", jpeg((1, 2, 3)), "version", of=fid)["done"]
    p = page(c, f"/session/{sid}/photo/{fid}")
    assert "added Thu Dec 24" in p and "Dec 25" not in p

def test_the_studios_day_of_a_time_kept_in_utc(evening):
    A, _c, _sid = evening
    assert A.utc_day("2026-12-25T01:30:00Z") == A.utc_day("2026-12-25 01:30:00") == "2026-12-24"
    assert A.utc_day("2026-12-25T05:00:00Z") == "2026-12-25" and A.utc_day("2026-07-02T03:59:59Z") == "2026-07-01"
    assert [A.utc_day(v) for v in ("", None, "soon", "2026-12-25", "0001-01-01T00:00:00Z")] == [""] * 5

