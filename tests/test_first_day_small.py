import html
import io
import re

import pytest

from test_old_build import E, env, join, later, row, run, session, upload
from test_download_gallery import _calm_day
from test_photos_b2 import jpeg

def page(c, url):
    r = c.get(url, environ_base=E, follow_redirects=True)
    assert r.status_code == 200, url
    return html.unescape(r.get_data(as_text=True))

def test_an_overpayment_is_voided_where_the_message_says(env):
    A, c, *_ = env
    session(A, "family", stage="booked", shoot_date="2026-07-10")
    run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (1, 'Session', 428.54, 'fee')")
    r = c.post("/session/1/money", data=dict(what="payment", kind="deposit", amount="1500", received="2026-06-17", method="cash", back="/c/1?s=1"),
               environ_base=E, follow_redirects=True)
    p = html.unescape(r.get_data(as_text=True))
    assert "If it was a tip, void this payment, then record the balance and the tip." in p
    assert "Void this $1,500.00 deposit?" in p
    run(A, "UPDATE sessions SET stage='closed' WHERE id=1")
    p = page(c, "/c/1?s=1")
    assert "Void this" not in p and "See every payment, to void one" in p
    p = page(c, "/c/1?s=1&show=billing")
    f = re.search(r'<form method="post" action="(/money/payment/\d+/delete)"[^>]*data-confirm="Void this \$1,500.00 deposit\?', p)
    assert f
    c.post(f.group(1), data=dict(set="void", back="/c/1?s=1"), environ_base=E)
    assert row(A, "SELECT voided FROM payments")[0] and "Void this" not in page(c, "/c/1?s=1&show=billing")

def test_send_the_releases_leads_to_where_each_can_be_opened(env):
    A, c, *_ = env
    session(A, "family", stage="booked", shoot_date="2026-06-25")
    for i, n in ((2, "Milo"), (3, "Junie")):
        run(A, "INSERT INTO people (id, household_id, name, role, is_minor) VALUES (?, 1, ?, 'child', 1)", (i, n))
        run(A, "INSERT INTO session_people (session_id, person_id) VALUES (1, ?)", (i,))
        run(A, "INSERT INTO documents (session_id, kind, about_person, status) VALUES (1, 'release', ?, 'needed')", (i,))
    p = page(c, "/c/1?s=1")
    m = re.search(r'href="([^"]+)"[^>]*>\s*Send the 2 releases', p)
    assert m and "show=paperwork" in m.group(1), re.findall(r"Send the[^<]*", p)
    there = page(c, m.group(1).split("#")[0])
    ids = [r[0] for r in (lambda con: con.execute("SELECT id FROM documents WHERE kind='release'").fetchall())(A.connect())]
    assert len(ids) == 2 and all(f"/doc/{i}/release" in there for i in ids)

def test_after_the_proofs_are_built_the_next_step_puts_them_online_not_the_balance(env):
    A, c, *_ = env
    session(A, "family", delivery_method="link")
    run(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (1, 'Session', 428.54, 'fee')")
    run(A, "INSERT INTO payments (session_id, kind, amount, received, method) VALUES (1, 'deposit', 214.27, '2026-06-01', 'cash')")
    with A.app.test_request_context():
        A.sync_workflow_tasks(1)
        A.db().commit()
    for i in range(1, 4):
        upload(c, 1, f"IMG_{i}.jpg", jpeg((20 * i, 5, 5)), "export")
    c.post("/session/1/gallery/build", data={"from": "uploads"}, environ_base=E)
    join("gallery", 1)
    today = page(c, "/")
    assert "Gallery built, not online yet" in today and "Put the gallery online" in today
    c.post("/session/1/gallery/upload", environ_base=E)
    join("gal-up", 1)
    assert "not online yet" not in page(c, "/")

@pytest.mark.parametrize("sent", [None, "2026-06-12"])
def test_an_unsigned_agreement_comes_before_the_intake_questions_once_the_shoot_is_over(env, sent):
    A, c, *_ = env
    with A.app.test_request_context():
        sid = A.create_session(1, "family", "booked", "", "2026-06-16", subject_ids=[1])
        A.x("UPDATE documents SET status=?, sent=? WHERE kind='agreement'", ("sent" if sent else "needed", sent))
        A.move_on(sid, "shot", "shoot done")
        A.db().commit()
        do = A.session_nexts([dict(A.session_full(sid), household="The Sample Family")])[sid]
    assert do["what"] == "Agreement not signed" and do["late"], do["what"]
    assert "Agreement not signed" in page(c, "/")
    assert "intake questions" not in page(c, "/").split("Sample Family", 1)[1][:3000]

@pytest.mark.parametrize("kind", ["associate", "vendor"])
def test_the_scan_of_a_signed_studio_document_is_kept_with_it(env, kind):
    A, c, *_ = env
    r = c.post("/documents/new", data=dict(kind=kind), environ_base=E)
    did = int(r.headers["Location"].rsplit("/", 1)[1])
    assert "Add the signed copy" not in page(c, f"/documents/{did}")
    run(A, "UPDATE documents SET status='signed', signed='2026-06-16', signed_source='On paper' WHERE id=?", (did,))
    assert "Add the signed copy" in page(c, f"/documents/{did}")
    pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    c.post(f"/documents/{did}/paper-copy", data=dict(file=(io.BytesIO(pdf), "Tess signed.pdf"), back=f"/documents/{did}"), environ_base=E,
           content_type="multipart/form-data")
    p = page(c, f"/documents/{did}")
    assert "Replace the signed copy" in p and f'href="/documents/{did}/paper-copy"' in p
    assert c.get(f"/documents/{did}/paper-copy", environ_base=E).data == pdf

