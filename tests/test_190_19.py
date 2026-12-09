import json

import pytest

import prints_env as PE
from clockpin import freeze_clock
from prints_env import E, GID
from test_print_orders import OID1

@pytest.fixture
def e(tmp_path, monkeypatch):
    freeze_clock(monkeypatch)
    return PE.make(tmp_path, monkeypatch)

def order(e):
    return PE.q(e, "SELECT * FROM print_orders ORDER BY id")[0]

def set_us_rule(e, rule):
    con = e.A.connect()
    got = con.execute("SELECT value FROM settings WHERE key='prints_ship'").fetchone()
    rules = json.loads(got[0]) if got and got[0] else {}
    rules.setdefault("us", {}).update(on=True, rule=rule, handling=150, flat=900)
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('prints_ship', ?)", (json.dumps(rules),))
    con.commit(); con.close()

def money_line(e, oid):
    page = e.c.get(f"/prints/order/{oid}", environ_base=E).data.decode()
    i = page.index("Shipping charged")
    return page[i:page.index("</td>", i)]

def invoiced_at_cost(e):
    set_us_rule(e, "cost")
    PE.send(e, PE.payload(e, OID1))
    PE.collect(e)
    oid = order(e)["id"]
    e.c.post(f"/prints/order/{oid}/shipping", data={"lab_ship": "8.00"}, environ_base=E)
    e.c.post(f"/prints/order/{oid}/invoice", environ_base=E)
    assert order(e)["state"] == "invoiced"
    return oid

def test_before_the_invoice_the_page_shows_todays_rule(e):
    set_us_rule(e, "cost")
    PE.send(e, PE.payload(e, OID1))
    PE.collect(e)
    oid = order(e)["id"]
    assert money_line(e, oid) == "Shipping charged (at cost)"
    set_us_rule(e, "flat")
    assert money_line(e, oid) == "Shipping charged (a flat amount)"

def test_an_invoiced_order_keeps_the_rule_it_was_invoiced_under(e):
    oid = invoiced_at_cost(e)
    assert json.loads(order(e)["invoice_data"])["ship_rule"] == "cost"
    set_us_rule(e, "flat")
    assert money_line(e, oid) == "Shipping charged (at cost)"
    set_us_rule(e, "cost_plus")
    assert money_line(e, oid) == "Shipping charged (at cost)"

def test_an_older_invoice_without_the_rule_reads_its_own_shipping_line_or_shows_none(e):
    oid = invoiced_at_cost(e)
    data = json.loads(order(e)["invoice_data"])
    data.pop("ship_rule")
    con = e.A.connect()
    con.execute("UPDATE print_orders SET invoice_data=? WHERE id=?", (json.dumps(data), oid)); con.commit(); con.close()
    set_us_rule(e, "flat")
    assert money_line(e, oid) == "Shipping charged (at cost)"
    data["ship_label"] = "Shipping"
    con = e.A.connect()
    con.execute("UPDATE print_orders SET invoice_data=? WHERE id=?", (json.dumps(data), oid)); con.commit(); con.close()
    set_us_rule(e, "cost_plus")
    assert money_line(e, oid) == "Shipping charged"

def test_shipping_set_by_hand_is_said_so_on_the_invoiced_order(e):
    set_us_rule(e, "cost")
    PE.send(e, PE.payload(e, OID1))
    PE.collect(e)
    oid = order(e)["id"]
    e.c.post(f"/prints/order/{oid}/shipping", data={"lab_ship": "8.00", "ship": "5.00"}, environ_base=E)
    e.c.post(f"/prints/order/{oid}/invoice", environ_base=E)
    assert order(e)["state"] == "invoiced"
    assert money_line(e, oid) == "Shipping charged (set by hand)"

def test_a_voided_invoice_goes_back_to_todays_rule(e):
    oid = invoiced_at_cost(e)
    set_us_rule(e, "flat")
    e.c.post(f"/prints/order/{oid}/reissue", environ_base=E)
    assert order(e)["invoice_number"] is None
    assert money_line(e, oid) == "Shipping charged (a flat amount)"

