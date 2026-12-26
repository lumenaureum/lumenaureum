import json
import os
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
from make_fixture_half_cents import COMMIT, EXPECTED, FILES, PASSWORD

DAY = date(2026, 12, 11)
TAXES = [dict(key="st", name="Sales tax", rate=8, included=False, default=True)]

def figures(A):

    out = {}
    with A.app.test_request_context():
        rows = lambda sql, *a: [list(r_) for r_ in A.q(sql, a)]
        for s_ in A.q("SELECT id, household_id FROM sessions ORDER BY id"):
            sid = s_["id"]
            t_ = A.totals(sid)
            out[str(sid)] = dict(
                totals={k_: round(t_[k_], 2) for k_ in ("quoted", "paid", "due", "kept", "refund_due", "deposit_req", "deposit_short")},
                lines=rows("SELECT label, amount, kind FROM lines WHERE session_id=? ORDER BY id", sid),
                taxes=[[f_["name"], f_["amount"]] for f_ in A.tax_figures(sid)],
                entries=[[e_["day"], e_["kind"], round(e_["tax"], 2), round(e_["taxable"], 2)] for e_ in A.tax_entries(sid)],
                plan=[[r_["amount"], r_["left"], r_["due"]] for r_ in A.installment_schedule(sid)],
                quotes=rows("SELECT data FROM quote_versions WHERE session_id=? ORDER BY id", sid),
                documents=rows("SELECT number, html FROM bill_snapshots WHERE session_id=? ORDER BY number", sid),
                charges=rows("SELECT at, amount, number, label FROM charges WHERE session_id=? ORDER BY id", sid))
        for h_ in A.q("SELECT id FROM households ORDER BY id"):
            v = A.statement_ctx(h_["id"], "2026-12")
            out[f"statement {h_['id']}"] = dict(opening=round(v["opening"], 2), closing=round(v["closing"], 2),
                                                charged=[round(r_["amount"], 2) for r_ in v["invoices"]],
                                                paid=[round(r_["amount"], 2) for r_ in v["payments"]])
        ym = A.year_money(2026)
        out["year"] = dict(total=round(ym["total"], 2), tax=ym["tax_due"], names=[list(n_) for n_ in ym["tax_names"]])
        out["files"] = {n_: b_.decode("utf-8-sig") for n_, b_ in A.accounts_files(2026)}
    return json.loads(json.dumps(out))

def inner(code, work):

    sys.path[:0] = [code, os.path.join(code, "tests")]
    from _pytest.monkeypatch import MonkeyPatch
    import flask
    from helpers import HttpsClient, signed_in_client, unlock_new_install
    flask.Flask.test_client_class = HttpsClient
    from vault import backup as B
    B.sealed_backup = lambda *a, **kw: None
    from clockpin import freeze_clock
    from test_money_audit_130 import household, line, pay, post, run
    import app as A
    freeze_clock(MonkeyPatch(), on=DAY)
    unlock_new_install(A, password=PASSWORD)
    c = signed_in_client(A)
    run(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('taxes', ?)", (json.dumps(TAXES),))
    run(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('app_tz', 'America/New_York')")
    A.apply_settings()
    for hid, name in enumerate(("Bridge Street School", "Heron family", "Mallard family", "Teal family", "Plover family"), 1):
        household(A, hid, name)
        run(A, "INSERT INTO people (household_id, name, role) VALUES (?, ?, 'adult')", (hid, "Robin " + name.split()[0]))

    def do(fn):
        with A.app.test_request_context():
            A.db()
            got = fn()
            A.g.db.commit()
            return got

    def send(sid):
        post(c, f"/session/{sid}/quote/send", total=f"{do(lambda: A.totals(sid)['quoted']):.2f}")
        vid = do(lambda: A.q("SELECT MAX(id) v FROM quote_versions WHERE session_id=?", (sid,), one=True)["v"])
        post(c, f"/quote/{vid}/sent")
    day, ahead = DAY.isoformat(), "2027-03-06"
    post(c, "/events", name="Spring team day", date=ahead)
    org = do(lambda: (A.x("UPDATE events SET billing='organizer' WHERE id=1"), A._event_payer(1, 1))[1])
    for hid in (2, 3):
        do(lambda: A.create_session(hid, A.C.EVENT_TYPE, "booked", "Spring team day", ahead, event_id=1))
    post(c, "/event/1/organizer-price", amount="40", per="person")
    send(org)
    post(c, f"/session/{org}/quick", act="book", final_shown="1", final="1")
    post(c, f"/session/{org}/invoice/issue", sample_ok="1")
    pay(c, org, "deposit", "43.20", day)
    post(c, "/events", name="Bake sale portraits", date=ahead)
    do(lambda: A.x("UPDATE events SET billing='families', family_price=35, family_tax_in=1 WHERE id=2"))
    fams = [do(lambda: A.create_session(hid, A.C.EVENT_TYPE, "booked", "Bake sale portraits", ahead, event_id=2)) for hid in (2, 3)]
    for sid in fams:
        do(lambda: A._price_family(sid, A.q("SELECT * FROM events WHERE id=2", one=True)))
    pay(c, fams[0], "balance", "35.00", day)
    plan = do(lambda: A.create_session(4, "family", "inquiry", "", "2027-06-05"))
    line(c, plan, "Family session", "400")
    post(c, f"/session/{plan}/installments", n="3")
    send(plan)
    pay(c, plan, "deposit", "100.00", day)
    pay(c, plan, "balance", "110.67", day)
    back = do(lambda: A.create_session(5, "family", "inquiry", "", "2027-02-06"))
    line(c, back, "Family session", "300")
    send(back)
    pay(c, back, "balance", "324.00", day)
    pay(c, back, "refund", "54.00", day)
    Path(work, EXPECTED).write_text(json.dumps(figures(A), indent=1, sort_keys=True) + "\n")
    con = A.connect()
    try:
        assert con.execute("PRAGMA user_version").fetchone()[0] == 13
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()

def main(argv):
    if argv[:1] == ["--inner"]:
        return inner(argv[1], argv[2])
    import shutil
    args = dict(zip(argv[::2], argv[1::2]))
    out = Path(args.get("--out", REPO / "tests" / "fixtures" / "group-1.9.0"))
    with tempfile.TemporaryDirectory() as code, tempfile.TemporaryDirectory() as work:
        tar = subprocess.run(["git", "-C", str(REPO), "archive", COMMIT], check=True, stdout=subprocess.PIPE).stdout
        subprocess.run(["tar", "-x", "-C", code], input=tar, check=True)
        env = dict(os.environ, CRM_TESTING="1", CRM_DB=os.path.join(work, "crm.db"),
                   CRM_STORAGE_CFG=os.path.join(work, "storage.json"), CRM_PHOTOS_ROOT=os.path.join(work, "photos"),
                   CRM_GALLERY_ROOT=os.path.join(work, "galleries"))
        env.pop("CRM_KEYRING", None)
        env.pop("CRM_PHOTO_FOLDERS", None)
        subprocess.run([sys.executable, __file__, "--inner", code, work], check=True, env=env, cwd=work)
        out.mkdir(parents=True, exist_ok=True)
        for name in FILES + (EXPECTED,):
            shutil.copyfile(Path(work, name), out / name)
            print("wrote", out / name)

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

