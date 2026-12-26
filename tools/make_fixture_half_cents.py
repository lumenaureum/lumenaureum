import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COMMIT = "bd67a3c4"
FILES = ("crm.db", "keyring.json")
PASSWORD = "river stone lamp harbor tulip"
THEN, DAY = date(2025, 10, 15), date(2026, 12, 11)
TAXES = [dict(key="st", name="Sales tax", rate=8.875, included=False, default=True),
         dict(key="in", name="Tax in the price", rate=20, included=True, default=False)]
SENT, BOOKED, PAID, DRAFT, HALF, INSIDE, PLAN, CANCELED, DISCOUNTED = range(1, 10)
EXPECTED = "figures.json"

def figures(A):

    out = {}
    with A.app.test_request_context():
        rows = lambda sql, *a: [list(r_) for r_ in A.q(sql, a)]
        for sid in range(1, 10):
            t_ = A.totals(sid)
            out[str(sid)] = dict(
                totals={k_: round(t_[k_], 2) for k_ in ("quoted", "paid", "due", "kept", "refund_due", "deposit_req", "deposit_short")},
                lines=rows("SELECT label, amount, kind FROM lines WHERE session_id=? ORDER BY id", sid),
                taxes=[[f_["name"], f_["amount"]] for f_ in A.tax_figures(sid)],
                entries=[[e_["day"], e_["kind"], round(e_["tax"], 2), round(e_["taxable"], 2)] for e_ in A.tax_entries(sid)],
                plan=[[r_["amount"], r_["left"]] for r_ in A.installment_schedule(sid)],
                quotes=rows("SELECT data FROM quote_versions WHERE session_id=? ORDER BY id", sid),
                documents=rows("SELECT number, html FROM bill_snapshots WHERE session_id=? ORDER BY number", sid),
                charges=rows("SELECT at, amount, number, label FROM charges WHERE session_id=? ORDER BY id", sid))
        for y in (2025, 2026):
            ym = A.year_money(y)
            out[f"year {y}"] = dict(total=round(ym["total"], 2), tax=ym["tax_due"], names=[list(n_) for n_ in ym["tax_names"]],
                                    months=[[r_["mo"], round(r_["v"], 2)] for r_ in ym["by_month"]])
        out["files 2025"] = {n_: b_.decode("utf-8-sig") for n_, b_ in A.accounts_files(2025)}
    return json.loads(json.dumps(out))

def inner(code, work):

    sys.path[:0] = [code, os.path.join(code, "tests")]
    from _pytest.monkeypatch import MonkeyPatch
    import flask
    from helpers import HttpsClient, unlock_new_install
    flask.Flask.test_client_class = HttpsClient
    from vault import backup as B
    B.sealed_backup = lambda *a, **kw: None
    from clockpin import freeze_clock
    from test_money_audit_130 import E, household, line, pay, post, run, session
    import app as A
    from helpers import signed_in_client
    mp = MonkeyPatch()
    freeze_clock(mp, on=THEN)
    unlock_new_install(A, password=PASSWORD)
    c = signed_in_client(A)
    run(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('taxes', ?)", (json.dumps(TAXES),))
    run(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('app_tz', 'America/New_York')")
    A.apply_settings()

    def priced(sid, name, stage, shoot, amount, send=True):
        household(A, sid, name)
        session(A, sid, sid, "quoted" if send else "inquiry", shoot, "family")
        run(A, "UPDATE sessions SET created=? WHERE id=?", (A.now_local(), sid))
        line(c, sid, "Family session", amount)
        if sid == DISCOUNTED:
            line(c, sid, "Gift booklets", "50.35", taxable=False)
            with A.app.test_request_context():
                A.db()
                A.x("UPDATE quotes SET discount_pct=7.5 WHERE session_id=?", (sid,))
                A.reapply_discount(sid)
                A.g.db.commit()
        if sid == INSIDE:
            with A.app.test_request_context():
                A.db()
                A.set_session_tax(sid, "st", False)
                A.set_session_tax(sid, "in", True)
                A.reapply_discount(sid)
                A.g.db.commit()
        if send:
            with A.app.test_request_context():
                total = A.totals(sid)["quoted"]
            post(c, f"/session/{sid}/quote/send", total=f"{total:.2f}")
        if sid == PLAN:
            post(c, f"/session/{sid}/installments", n="3", installments="3")

    def stage(sid, to):
        r = c.post(f"/session/{sid}/stage", data=dict(stage=to, back=f"/c/{sid}?s={sid}", **(
            dict(need_reason="1", lost_reason="Canceled") if to == "lost" else {})), environ_base=E)
        assert r.status_code == 302, (sid, to, r.status_code)

    then, day = THEN.isoformat(), DAY.isoformat()
    priced(PAID, "Heron family", "quoted", "2025-10-14", 300)
    pay(c, PAID, "deposit", "100.00", then)
    post(c, f"/session/{PAID}/invoice/issue")
    pay(c, PAID, "balance", "226.62", then)
    post(c, f"/session/{PAID}/receipt/issue")
    priced(HALF, "Mallard family", "quoted", "2026-12-20", "100.57")
    pay(c, HALF, "deposit", "54.75", then)
    priced(CANCELED, "Teal family", "quoted", "2025-11-20", 300)
    pay(c, CANCELED, "deposit", "100.00", then)
    stage(CANCELED, "lost")
    mp.undo()
    mp = MonkeyPatch()
    freeze_clock(mp, on=DAY)
    c = signed_in_client(A)
    priced(SENT, "Plover family", "quoted", "2027-02-20", 300)
    priced(BOOKED, "Egret family", "quoted", "2027-02-21", 300)
    pay(c, BOOKED, "deposit", "100.00", day)
    priced(DRAFT, "Wigeon family", "inquiry", "2027-03-01", 300, send=False)
    priced(INSIDE, "Gannet family", "quoted", "2027-03-02", "100.11")
    pay(c, INSIDE, "deposit", "100.11", day)
    priced(PLAN, "Curlew family", "quoted", "2027-06-02", 300)
    pay(c, PLAN, "deposit", "100.00", day)
    priced(DISCOUNTED, "Grebe family", "quoted", "2027-04-02", "175.00")
    pay(c, DISCOUNTED, "deposit", "222.82", day)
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
    args = dict(zip(argv[::2], argv[1::2]))
    out = Path(args.get("--out", REPO / "tests" / "fixtures" / "half-cents-1.9.0"))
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

