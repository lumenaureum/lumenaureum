import os
import re
import runpy
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client
from clockpin import CALM, freeze_clock

E = {"REMOTE_ADDR": "127.0.0.1"}

def _app(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    fresh_modules()
    import app as A
    import config as C
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    c.post("/setup/shoot", data={f"preset_{k}": "1" for k in C.PRESETS}, environ_base=E)
    runpy.run_path(os.path.join(ROOT, "seed_demo.py"), run_name="seed")
    return A, c

def _sids(A, n):
    con = A.connect()
    try:
        return [r[0] for r in con.execute("SELECT id FROM sessions ORDER BY id LIMIT ?", (n,))]
    finally:
        con.close()

def _issue(A, sid, kind="INV"):
    with A.app.test_request_context():
        A.db()
        n = A.doc_number(sid, kind)
        A.db().commit()
        return n

def _next(A):
    with A.app.test_request_context():
        A.db()
        return A.next_doc_numbers()

def _yr(A):
    return str(CALM.year)

def _post(c, sure=True, **form):

    return c.post("/settings/numbers", data=dict(form, **({"sure": "1"} if sure else {})), environ_base=E)

def _history(A):
    con = A.connect()
    try:
        return [r[0] for r in con.execute("SELECT action FROM audit WHERE route='/settings/numbers' ORDER BY id")]
    finally:
        con.close()

def test_raise_sets_where_both_runs_carry_on_in_the_same_format(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    s1, s2, s3, s4 = _sids(A, 4)
    assert _issue(A, s1) == f"INV-{yr}-0001"
    r = _post(c, next_invoice="1048", next_receipt="1,048")
    assert r.status_code == 302 and r.headers["Location"].endswith("/setup/money?saved=numbers#numbers")
    assert _next(A)["INV"] == (1048, f"INV-{yr}-1048") and _next(A)["R"] == (1048, f"R-{yr}-1048")
    assert _issue(A, s2) == f"INV-{yr}-1048" and _issue(A, s3) == f"INV-{yr}-1049"
    assert _issue(A, s4, "R") == f"R-{yr}-1048"
    assert _issue(A, s1) == f"INV-{yr}-0001"
    assert _history(A) == [f"Set the next invoice number to INV-{yr}-1048 (was INV-{yr}-0002) and the next receipt "
                           f"number to R-{yr}-1048 (was R-{yr}-0001)"]

def test_one_box_only_leaves_the_other_run_as_it_is(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    _post(c, next_invoice="", next_receipt="230")
    assert _next(A)["INV"][0] == 1 and _next(A)["R"][0] == 230
    assert _history(A) == [f"Set the next receipt number to R-{yr}-0230 (was R-{yr}-0001)"]

def test_lower_and_equal_are_refused_with_a_plain_message_and_nothing_saved(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    _post(c, next_invoice="1048")
    r = _post(c, next_invoice="900", next_receipt="500")
    assert r.status_code == 302 and "edit=numbers" in r.headers["Location"]
    assert _next(A)["INV"][0] == 1048 and _next(A)["R"][0] == 1
    page = c.get(r.headers["Location"], environ_base=E).get_data(as_text=True)
    assert "The next invoice number can only go up, so no number is ever used twice. It is 1048 now" in page
    dlg = page.split('id="numbers-dlg"', 1)[1].split("</dialog>", 1)[0]
    assert "open data-ui-dlg-open" in page.split('id="numbers-dlg"', 1)[1][:120]
    assert 'value="900"' in dlg and 'value="500"' in dlg
    r = _post(c, next_invoice="1048")
    page = c.get(r.headers["Location"], environ_base=E).get_data(as_text=True)
    assert "1048 is already the next invoice number. Type a higher one, or leave this blank." in page
    assert _next(A)["INV"][0] == 1048
    assert len(_history(A)) == 1

def test_a_number_already_issued_is_never_offered_again(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    s1, s2 = _sids(A, 2)
    _post(c, next_invoice="40")
    assert _issue(A, s1) == f"INV-{yr}-0040"
    _post(c, next_invoice="40")
    assert _next(A)["INV"][0] == 41
    _post(c, next_invoice="41")
    assert _issue(A, s2) == f"INV-{yr}-0041"

def test_words_and_out_of_range_are_refused(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    for bad, says in (("ten", "Type a whole number, such as 1048."), ("-5", "Type a whole number, such as 1048."),
                      ("12.5", "Type a whole number, such as 1048."), ("0", "Type a whole number, such as 1048."),
                      ("1000000", "more than the highest number allowed (999999)")):
        r = _post(c, next_invoice=bad)
        page = c.get(r.headers["Location"], environ_base=E).get_data(as_text=True)
        assert says in page, bad
    assert _next(A)["INV"][0] == 1 and _history(A) == []

def test_nothing_typed_changes_nothing_and_writes_no_history(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    r = _post(c, next_invoice=" ", next_receipt="")
    assert r.status_code == 302 and r.headers["Location"].endswith("/setup/money#numbers")
    assert _history(A) == []

def test_a_print_order_invoice_shares_the_raised_run(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    s1, = _sids(A, 1)
    _post(c, next_invoice="1048")
    with A.app.test_request_context():
        A.db()
        n = A.doc_number(s1, "PRINT:1", prefix="INV")
        A.db().commit()
    assert n == f"INV-{yr}-1048" and _next(A)["INV"][0] == 1049

def test_the_raise_survives_restoring_an_older_backup(tmp_path, monkeypatch):

    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    _post(c, next_invoice="1048")
    con = A.connect()
    con.execute("DELETE FROM doc_numbers")
    con.commit()
    con.close()
    with A.app.test_request_context():
        A.db()
        A._seed_number_marks()
    assert _next(A)["INV"] == (1048, f"INV-{yr}-1048")

def test_a_raise_waits_for_a_number_being_issued(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    s1, s2 = _sids(A, 2)
    inside, go, real = threading.Event(), threading.Event(), A._save_number_marks

    def slow_save(marks):
        real(marks)
        if threading.current_thread().name == "issuer":
            inside.set()
            go.wait(5)
    monkeypatch.setattr(A, "_save_number_marks", slow_save)
    got = {}
    issuer = threading.Thread(target=lambda: got.update(first=_issue(A, s1)), name="issuer")
    issuer.start()
    assert inside.wait(5)

    def raise_():
        with A.app.test_request_context():
            A.db()
            got["raise"] = A.raise_doc_numbers({"INV": 2})
    raiser = threading.Thread(target=raise_)
    raiser.start()
    time.sleep(0.3)
    assert raiser.is_alive()
    go.set()
    issuer.join(5)
    raiser.join(5)
    assert got["first"] == f"INV-{yr}-0001"
    errs, changes = got["raise"]
    assert "2 is already the next invoice number" in errs["INV"] and changes == []
    assert _issue(A, s2) == f"INV-{yr}-0002"

def test_issuing_and_raising_at_once_never_repeat_a_number(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    sids = _sids(A, 12)
    out, errors = [], []

    def issue(sid):
        try:
            out.append(_issue(A, sid))
        except Exception as e:
            errors.append(repr(e))

    def raise_():
        with A.app.test_request_context():
            A.db()
            A.raise_doc_numbers({"INV": 500})
    threads = [threading.Thread(target=issue, args=(s_,)) for s_ in sids[:6]] + [threading.Thread(target=raise_)] + \
              [threading.Thread(target=issue, args=(s_,)) for s_ in sids[6:]]
    for t_ in threads:
        t_.start()
    for t_ in threads:
        t_.join(10)
    assert not errors and len(out) == 12 and len(set(out)) == 12
    assert all(n_.startswith(f"INV-{yr}-") and len(n_) == len(f"INV-{yr}-0000") for n_ in out)
    nums = sorted(int(n_.rsplit("-", 1)[1]) for n_ in out)
    low, high = [n_ for n_ in nums if n_ < 500], [n_ for n_ in nums if n_ >= 500]
    assert low == list(range(1, len(low) + 1)) and high == list(range(500, 500 + len(high)))
    assert _next(A)["INV"][0] == max(nums) + 1

def test_the_card_shows_the_next_numbers_and_its_edit_dialog(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    _post(c, next_invoice="1048")
    page = c.get("/setup/money?saved=numbers", environ_base=E).get_data(as_text=True)
    card = page.split('id="numbers"', 1)[1].split("</section>", 1)[0]
    assert "Invoice and receipt numbers" in page.split('id="numbers"', 1)[0][-400:] + card
    assert f"INV-{yr}-1048" in card and f"R-{yr}-0001" in card and "Saved." in card
    assert 'id="numbers-dlg"' in card and 'action="/settings/numbers"' in card
    assert 'name="next_invoice"' in card and 'name="next_receipt"' in card
    assert 'id="f-next_invoice"' in card and 'id="f-next_receipt"' in card
    assert "open data-ui-dlg-open" not in page.split('id="numbers-dlg"', 1)[1][:120]

def test_settings_search_finds_it(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    for words in ("invoice number", "next receipt", "numbering"):
        page = c.get(f"/search?q={words}", environ_base=E).get_data(as_text=True)
        hits = page.split('id="setting-hits"', 1)[1]
        assert 'href="/setup/money#f-next_invoice"' in hits or 'href="/setup/money#f-next_receipt"' in hits, words
    page = c.get("/search?q=next receipt number", environ_base=E).get_data(as_text=True)
    assert 'href="/setup/money#f-next_receipt"' in page and "Next receipt number" in page

def test_a_raise_is_asked_once_and_nothing_is_saved_without_yes(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    r = _post(c, sure=False, next_invoice="1048", next_receipt="")
    page = r.get_data(as_text=True)
    assert r.status_code == 200
    assert f"Set the next invoice number to INV-{yr}-1048?" in page and "It can&#39;t be lowered again this year." in page
    assert 'action="/settings/numbers"' in page and 'name="sure" value="1"' in page
    assert 'name="next_invoice" value="1048"' in page and "Set the number</button>" in page
    assert 'href="/setup/money#numbers"' in page and "Cancel, change nothing" in page
    assert _next(A)["INV"][0] == 1 and _history(A) == []
    c.get("/setup/money#numbers", environ_base=E)
    assert _next(A)["INV"][0] == 1 and _history(A) == []
    form = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', page.split('id="confirm"', 1)[1].split("</form>", 1)[0]))
    r = c.post("/settings/numbers", data=form, environ_base=E)
    assert r.status_code == 302 and r.headers["Location"].endswith("saved=numbers#numbers")
    assert _next(A)["INV"] == (1048, f"INV-{yr}-1048") and len(_history(A)) == 1

def test_both_numbers_are_asked_in_one_question(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    page = _post(c, sure=False, next_invoice="1048", next_receipt="230").get_data(as_text=True)
    assert (f"Set the next invoice number to INV-{yr}-1048 and the next receipt number to R-{yr}-0230?" in page
            and "Neither can be lowered again this year." in page and "Set the numbers</button>" in page)
    assert page.count('name="sure"') == 1
    assert _next(A)["INV"][0] == 1 and _next(A)["R"][0] == 1

def test_receipt_alone_is_asked_in_its_own_words(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    page = _post(c, sure=False, next_receipt="1048").get_data(as_text=True)
    assert f"Set the next receipt number to R-{yr}-1048?" in page and "invoice" not in page.split('id="confirm"', 1)[1].split("</h1>", 1)[0]

def test_a_refusal_is_shown_before_any_question(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    _post(c, next_invoice="1048")
    r = _post(c, sure=False, next_invoice="900")
    assert r.status_code == 302 and "edit=numbers" in r.headers["Location"]
    page = c.get(r.headers["Location"], environ_base=E).get_data(as_text=True)
    assert "can only go up" in page and 'name="sure"' not in page

def test_yes_is_checked_again_when_it_is_pressed(tmp_path, monkeypatch):

    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    s1, = _sids(A, 1)
    _post(c, sure=False, next_invoice="5")
    _post(c, next_invoice="5")
    assert _issue(A, s1) == f"INV-{yr}-0005"
    r = _post(c, next_invoice="6")
    page = c.get(r.headers["Location"], environ_base=E).get_data(as_text=True)
    assert "6 is already the next invoice number" in page and _next(A)["INV"][0] == 6

def test_a_raise_survives_losing_the_side_file(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    s1, s2 = _sids(A, 2)
    _post(c, next_invoice="1048", next_receipt="230")
    A.NUMBERS_JSON.unlink()
    assert _next(A)["INV"] == (1048, f"INV-{yr}-1048") and _next(A)["R"][0] == 230
    assert _issue(A, s1) == f"INV-{yr}-1048" and _issue(A, s2, "R") == f"R-{yr}-0230"
    r = _post(c, next_invoice="1000")
    page = c.get(r.headers["Location"], environ_base=E).get_data(as_text=True)
    assert "can only go up" in page and _next(A)["INV"][0] == 1049

def test_an_unreadable_side_file_is_kept_aside_and_the_raise_still_holds(tmp_path, monkeypatch):
    A, c = _app(tmp_path, monkeypatch)
    yr = _yr(A)
    _post(c, next_invoice="1048")
    A.NUMBERS_JSON.write_text("{damaged")
    assert _issue(A, _sids(A, 1)[0]) == f"INV-{yr}-1048"
    aside = A.NUMBERS_JSON.with_name("doc-numbers.unreadable.json")
    assert aside.read_text() == "{damaged"
    import json
    assert json.loads(A.NUMBERS_JSON.read_text())[f"INV-{yr}-"] == 1048

