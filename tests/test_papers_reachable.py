import html
import re

import pytest

from test_photos_b2 import E, _session, _sql, calm_day, env

STAGES = ("inquiry", "quoted", "booked", "shot", "delivered", "closed", "lost")
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"

@pytest.fixture
def papers(env):
    A, c, tmp = env
    _session(A, "booked", days=5)
    for cols in ("(901, 1, 'agreement', 1, 'signed', '2026-06-01', '2026-06-02')", "(902, 1, 'release', 1, 'signed', '2026-06-01', '2026-06-02')"):
        _sql(A, f"INSERT INTO documents (id, session_id, kind, about_person, status, sent, signed) VALUES {cols}")
    c.post("/documents/new", data=dict(kind="addendum", sid="1"), environ_base=E)
    import io
    for did in (901, 902):
        r = c.post(f"/documents/{did}/paper-copy", data=dict(file=(io.BytesIO(PDF), "scan.pdf"), back="/c/1?s=1"), environ_base=E,
                   content_type="multipart/form-data")
        assert r.status_code == 302
    add = _sql(A, "SELECT id FROM documents WHERE kind='addendum'")[0][0]
    return A, c, {"/session/1/agreement", "/doc/902/release", f"/documents/{add}", "/documents/901/paper-copy", "/documents/902/paper-copy"}

def get(c, url):
    r = c.get(url, environ_base=E, follow_redirects=True)
    return html.unescape(r.get_data(as_text=True)) if r.status_code == 200 and "html" in r.content_type else ""

def links(page):
    return {u.split("#")[0] for u in re.findall(r'href="(/[^"]*)"', page)}

def reached(c, start, depth, only=lambda u: True):
    seen, todo = set(), {start}
    for _ in range(depth + 1):
        found = set()
        for u in todo - seen:
            seen.add(u)
            found |= {v for v in links(get(c, u)) if only(v)}
        todo = found
    return seen | todo

def wanted(want):
    return lambda found: {w for w in want if not any(u == w or u.startswith(w + "?") for u in found)}

@pytest.mark.parametrize("archived", [False, True])
@pytest.mark.parametrize("stage", STAGES)
def test_every_paper_and_scan_is_two_links_from_the_client_page(papers, stage, archived):
    A, c, want = papers
    _sql(A, "UPDATE sessions SET stage=?, archived=?, shoot_date=? WHERE id=1",
         (stage, "2026-06-10" if archived else None, "2026-06-10" if stage in ("shot", "delivered", "closed") else "2026-07-10"))
    lost = wanted(want)
    mine = lambda u: "s=1" in u or "/session/1" in u or "/doc" in u
    assert not lost(reached(c, "/c/1?s=1", 1, mine)), (stage, archived)
    page = get(c, "/c/1?s=1&show=paperwork")
    assert 'id="paperwork"' in page
    assert not lost(links(get(c, "/session/1/edit")))
    if archived:
        assert "/c/1?s=1" in links(get(c, "/client/1")) or "/c/1?s=1" in links(get(c, "/c/1"))

def test_documents_says_where_the_agreements_are(papers):
    A, c, _want = papers
    page = get(c, "/documents")
    assert "None yet." not in page and "Agreements and releases (2) are kept with their session." in page
    _sql(A, "DELETE FROM documents")
    assert "None yet." in get(c, "/documents") and "kept with their session" not in get(c, "/documents")

@pytest.mark.parametrize("term, first", [("Diaz agreement", "Agreement, signed"), ("rosa release", "Release - Rosa Diaz, signed")])
def test_search_finds_a_paper_by_its_client(papers, term, first):
    A, c, _want = papers
    _sql(A, "UPDATE sessions SET stage='closed' WHERE id=1")
    r = c.get("/search", query_string=dict(q=term), environ_base=E)
    page = html.unescape(r.get_data(as_text=True))
    assert (r.status_code == 302 and "show=paperwork" in r.headers["Location"]) or (first in page and "show=paperwork" in page)

def test_the_other_parts_that_leave_the_page_have_a_link_too(papers):
    A, c, _want = papers
    _sql(A, """UPDATE sessions SET stage='closed', shoot_date='2026-06-10', retouch_picks='IMG_1.jpg: warmer', intake='{"looks": "flowers"}',
               stops='The pier' WHERE id=1""")
    _sql(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (1, 'Session', 500, 'fee')")
    found = links(get(c, "/c/1?s=1"))
    for part, anchor in (("paperwork", "paperwork"), ("timeline", "timeline"), ("delivery", "delivery"), ("message", "message"), ("intake", "intake-box"),
                         ("picks", "picks"), ("shoot", "shoot"), ("billing", "billing")):
        url = f"/c/1?s=1&show={part}"
        assert url in found, (part, sorted(u for u in found if "show=" in u))
        assert f'id="{anchor}"' in get(c, url), part
    assert "/session/1/details" in found

