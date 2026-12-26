import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_money_audit_130 import E, env, get_zip, household, line, one, pay, post, run, session, tot

THIS = 2026

def summary(A, y=THIS):
    with A.app.test_request_context():
        return A.year_summary(y)

def test_paid_more_than_the_lowered_price_only_the_credit_is_said(env):
    A, c, freeze = env
    freeze("2026-06-17")
    household(A, 1, "Heron family")
    session(A, 1, 1, "booked", "2026-06-20", "family")
    line(c, 1, "Family session", "550.63", taxable=False)
    pay(c, 1, "deposit", "700.00", "2026-06-17")
    assert round(tot(A, 1)["due"], 2) == -149.37
    post(c, "/session/1/invoice/issue")
    html, data = one(A, "SELECT html, data FROM bill_snapshots WHERE session_id=1")
    text = re.sub(r"<[^>]+>", " ", html)
    assert "Credit due to you" in text and text.count("149.37") == 1
    assert "-$" not in text and "Deposit due now" not in text and "Balance after the deposit" not in text and "Deposit invoice" not in text
    d = json.loads(data)
    assert (d["deposit_due"], d["balance"], d["credit"]) == (0, 0, 149.37)
    with A.app.test_request_context():
        assert not A._copy_asks_deposit(A.q("""SELECT b.data, d.number FROM bill_snapshots b JOIN doc_numbers d ON d.number=b.number""",
                                            one=True))

def test_the_year_summary_takes_a_correction_off_the_expenses(env):
    A, c, freeze = env
    freeze("2026-06-17")
    run(A, "INSERT INTO expenses (id, date, label, amount) VALUES (1, '2025-03-01', 'Editing software, year', 239.88)")
    run(A, """INSERT INTO expenses (date, label, amount, corrects) VALUES ('2026-02-08', 'Editing software, year', -10, 1),
              ('2026-02-08', 'Backdrop', 58.20, NULL), ('2026-02-09', 'Cable', 5, NULL), ('2026-02-09', 'cable', -5, 1)""")
    v = summary(A)
    assert v["expenses"] == [("Backdrop", 58.2), ("Editing software, year", -10.0)] and v["exp_total"] == 48.2
    f = get_zip(c, THIS)
    assert f["summary.csv"][-1]["expenses"] == "48.20" == f"{sum(float(r_['amount']) for r_ in f['expenses.csv']):.2f}"

def test_a_late_trip_costs_the_same_in_the_corrections_and_the_mileage(env):
    A, c, freeze = env
    freeze("2026-06-17")
    run(A, """INSERT INTO expenses (date, label, amount, miles, rate, late_from) VALUES
              ('2026-02-08', 'Trip', 0, 37.5, 0.67, '2025-12-20')""")
    with A.app.test_request_context():
        assert A.year_money(THIS)["exp"]["mc"] == 25.13 == -A.year_corrections(str(THIS))[0]["amount"]
    assert get_zip(c, THIS)["mileage.csv"][0]["amount"] == "25.13"

def dollars(v):
    return float(v.replace("$", "").replace(",", ""))

def finances(page):

    out = {}
    for row in re.findall(r"<tr class=\"ui-money-(?:row|total)[^>]*>(.*?)</tr>", page, re.S):
        label, amount = re.match(r"\s*<t[dh][^>]*>(.*?)</t[dh]><td[^>]*>(.*?)</td>", row, re.S).groups()
        name = re.sub(r"<[^>]+>.*", "", label.strip(), flags=re.S).strip()
        if re.fullmatch(r"-?\$[\d,]+\.\d\d", amount.strip()):
            out.setdefault(name, dollars(amount.strip()))
    return out

def print_money(A):

    inv = json.dumps(dict(total=10888, sub=10000, ship_cents=1000, tax_cents=888))
    run(A, f"""INSERT INTO print_orders (id, oid, gid, state, payload, bill_name, invoice_number, invoice_data) VALUES
               (1, 'o1', 'g1', 'closed', '{{}}', 'Heron', 'INV-2026-0101', '{inv}'), (2, 'o2', 'g1', 'closed', '{{}}', 'Teal', 'INV-2026-0102', '{inv}');
           INSERT INTO print_payments (order_id, kind, amount_cents, received) VALUES (1, 'payment', 5000, '2026-02-03'),
               (1, 'payment', 5888, '2026-05-04'), (2, 'payment', 10888, '2026-05-05'), (2, 'refund', 5000, '2026-08-06');
           INSERT INTO print_lab_costs (order_id, day, kind, products, shipping, tax) VALUES (1, '2026-05-06', 'order', 3000, 500, 210);
           INSERT INTO print_books (day, what, amount_cents, sales_cents, ship_cents, tax_cents) VALUES
               ('2026-08-07', 'payment', 2178, 2000, 0, 178), ('2026-08-08', 'lab_cost', 900, NULL, NULL, NULL), ('2026-08-08', 'lab_tax', 60, NULL, NULL, NULL);""")

def sessions_money(A, c):
    household(A, 1, "Plover family")
    session(A, 1, 1, "booked", "2026-06-20", "family")
    line(c, 1, "Family session", 300)
    pay(c, 1, "deposit", "326.63", "2026-05-01")
    pay(c, 1, "refund", "50.00", "2026-06-01")
    run(A, "INSERT INTO expenses (date, label, amount) VALUES ('2026-02-08', 'Backdrop', 58.20)")

def test_print_orders_are_in_every_total(env):

    A, c, freeze = env
    freeze("2026-12-17")
    run(A, "INSERT INTO settings (key, value) VALUES ('taxes', ?)", (json.dumps(
        [dict(key="st", name="Sales tax", rate=8.875, included=False, default=True)]),))
    A.apply_settings()
    sessions_money(A, c)
    alone = get_zip(c, THIS)["summary.csv"]
    assert "print orders (in received)" not in alone[0]
    print_money(A)
    v, f = summary(A), get_zip(c, THIS)
    s, months = f["summary.csv"][-1], f["summary.csv"][:-1]
    received, refunds, tax = 276.63 + 189.54, 50 + 50, float(alone[-1]["sales tax"]) + 8.88 + 8.88 - 4.08 + 1.78
    assert float(s["received"]) == round(received, 2) == v["net"]
    assert float(s["refunds (in received)"]) == -refunds == -v["refunds"]
    assert float(s["sales tax"]) == round(tax, 2) == v["tax"]
    for col in ("received", "refunds (in received)", "sales tax", "net, after sales tax", "print orders (in received)",
                "print order refunds (in refunds)", "print order sales tax (in sales tax)", "print lab cost (taken off net)"):
        assert f"{sum(float(m_[col]) for m_ in months):.2f}" == s[col], col
    assert f"{sum(float(r_['sales tax']) for r_ in f['sales-tax.csv']):.2f}" == s["sales tax"]
    assert f"{sum(float(r_['sales tax collected']) for r_ in f['prints.csv']):.2f}" == s["print order sales tax (in sales tax)"]
    assert f"{sum(float(r_[k_]) for r_ in f['print-lab-costs.csv'] for k_ in list(r_)[-4:]):.2f}" == s["print lab cost (taken off net)"] == "46.70"
    assert f"{float(s['print orders (in received)']) + float(alone[-1]['received']):.2f}" == s["received"]
    page = c.get(f"/money?year={THIS}", environ_base=E).get_data(as_text=True)
    shown = finances(page)
    assert shown["Received"] == round(received, 2) == round(shown["For sessions"] + shown["For print orders"], 2)
    assert (shown["Refunds"], shown["Sales tax to remit"]) == (100.0, -round(tax, 2))
    assert shown["Net, after sales tax"] == float(s["net, after sales tax"])
    by_month = re.findall(r"-?\$[\d,]+\.\d\d", page.split('aria-label="Received by month"')[1].split("</ul>")[0])
    assert round(sum(map(dollars, by_month)), 2) == round(received, 2)
    by_type = re.findall(r"-?\$[\d,]+\.\d\d", page.split('aria-label="Received by session type"')[1].split("</table>")[0])
    assert round(sum(map(dollars, by_type)), 2) == round(received, 2)

def test_print_orders_beside_taxes_by_name(env):
    A, c, freeze = env
    freeze("2026-12-17")
    run(A, "INSERT INTO settings (key, value) VALUES ('taxes', ?)", (json.dumps(
        [dict(key="st", name="State tax", rate=6, included=False, default=True),
         dict(key="ci", name="City tax", rate=2, included=False, default=True)]),))
    A.apply_settings()
    sessions_money(A, c)
    print_money(A)
    s = get_zip(c, THIS)["summary.csv"][-1]
    assert round(float(s["State tax"]) + float(s["City tax"]) + float(s["print order taxes (in taxes)"]), 2) == float(s["taxes"]) == summary(A)["tax"]
    page = c.get(f"/money?year={THIS}", environ_base=E).get_data(as_text=True)
    shown = finances(page)
    assert round(shown["State tax"] + shown["City tax"] + shown["On print invoices"], 2) == shown["Taxes to remit"] == -float(s["taxes"])

