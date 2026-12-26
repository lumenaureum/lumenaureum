from datetime import date

import pytest

from clockpin import freeze_clock

KEYS = ("received", "sales", "shipping", "tax", "refunds", "cost", "lab_tax", "profit")

@pytest.mark.needs_plugin("prints")
def test_the_years_print_sales_and_tax_survive_an_erased_client(tmp_path, monkeypatch):
    import json
    import prints_env as PE
    import test_print_orders as TP
    from prints_env import E
    freeze_clock(monkeypatch)
    e = PE.make(tmp_path, monkeypatch)
    con = e.A.connect()
    for k_, v_ in (("tax_mode", "flat"), ("sales_tax_pct", "7"), ("tax_prints", "1"), ("tax_print_shipping", "1")):
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (k_, v_))
    con.commit()
    con.close()
    oid, total = TP.invoiced(e)
    this = date.today().year
    monkeypatch.setattr(e.A, "books_open_from", lambda: f"{this - 1}-01-01")
    con = e.A.connect()
    con.execute("UPDATE print_orders SET invoice_issued=? WHERE id=?", (f"{this - 1}-12-20", oid))
    con.commit()
    sid = con.execute("SELECT session_id FROM print_orders WHERE id=?", (oid,)).fetchone()[0]
    hid = con.execute("SELECT household_id FROM sessions WHERE id=?", (sid,)).fetchone()[0]
    con.close()
    inv = PE.q(e, "SELECT invoice_data FROM print_orders WHERE id=?", (oid,))[0]["invoice_data"]
    total = json.loads(inv)["total"]
    today = date.today().isoformat()
    for kind, cents, day in (("payment", 1001, f"{this - 1}-12-30"), ("payment", total - 1001, today), ("refund", 333, today)):
        e.c.post(f"/prints/order/{oid}/payment", data={"kind": kind, "amount": f"{cents / 100:.2f}", "received": day},
                 environ_base=E)

    def years():
        with e.A.app.test_request_context():
            return [{k_: e.A.app.config["prints_year"](y_)[k_] for k_ in KEYS} for y_ in (this - 1, this)]
    before = years()
    assert before[0]["received"] == 1001 and before[1]["received"] == total - 1334 and before[1]["refunds"] == 333
    assert before[0]["tax"] > 0 and before[1]["tax"] > 0 and before[1]["shipping"] > 0
    with e.A.app.test_request_context():
        e.A._delete_client_rows(hid, today, [sid])
        e.A.db().commit()
    assert PE.q(e, "SELECT COUNT(*) n FROM print_orders")[0]["n"] == 0
    assert years() == before
    with e.A.app.test_request_context():
        rows = [r for y_ in (this - 1, this) for r in e.A.app.config["prints_year"](y_)["rows"]]
    assert {r["who"] for r in rows} == {"Deleted client"} and all(r["amount"] == r["sales"] + r["ship"] + r["tax"] for r in rows)

@pytest.mark.needs_plugin("prints")
def test_a_line_from_before_2_0_still_counts_and_breaks_nothing(tmp_path, monkeypatch):

    import prints_env as PE
    e = PE.make(tmp_path, monkeypatch)
    con = e.A.connect()
    con.execute("INSERT INTO print_books (day, what, amount_cents) VALUES ('2026-05-02', 'payment', 10700)")
    con.commit()
    con.close()
    with e.A.app.test_request_context():
        y = e.A.app.config["prints_year"](2026)
    assert (y["received"], y["sales"], y["tax"]) == (10700, 0, 0)

