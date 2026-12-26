import html
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gallery_lifecycle_e2e import E, site

def _page(site, sid):
    hid = site.q("SELECT household_id FROM sessions WHERE id=?", (sid,))[0][0]
    return html.unescape(site.c.get(f"/c/{hid}?s={sid}", environ_base=E).get_data(as_text=True))

def _closed_usb_with_proofs(site, picks):
    sid = site.gallery("Lane")
    site.q("UPDATE sessions SET delivery_method='usb', stage='closed', favorites=? WHERE id=?",
           ("img1.jpg" if picks else "", sid))
    assert site.q("SELECT upload_state FROM galleries WHERE session_id=?", (sid,))[0][0] == "up"
    return sid

def _parts(page):
    closed = page.split('id="closed-now"', 1)[1].split('id="more-gallery"', 1)[0]
    menu = page.split('id="more-gallery"', 1)[1].split("</details>", 1)[0]
    assert 'id="gallery"' in page.split('id="closed-now"', 1)[1]
    return closed, menu

def _confirm(part, label):
    form = part.split(">" + label + "<", 1)[0].rsplit("<form", 1)[1]
    m = re.search(r'data-confirm="([^"]+)"', form)
    return m.group(1) if m else None

@pytest.mark.parametrize("picks", [True, False])
def test_closed_usb_session_with_its_proofs_offers_the_download_gallery_by_name(site, picks):
    sid = _closed_usb_with_proofs(site, picks)
    page = _page(site, sid)
    closed, menu = _parts(page)
    assert ">Share a gallery<" not in page and "Share a gallery first" not in page
    assert ">Build the download gallery</button>" in closed
    assert ">Build the download gallery</span>" in menu
    for part in (closed, menu):
        assert _confirm(part, "Build the download gallery") == "Make the next build a download gallery, in place of the proofing gallery?"

def test_with_the_photos_uploaded_the_confirm_says_it_goes_online_in_place_of_the_proofs(site, monkeypatch):
    sid = _closed_usb_with_proofs(site, True)
    from helpers_arca import photos
    photos(site.c, sid, 1)
    closed, menu = _parts(_page(site, sid))
    assert _confirm(menu, "Build the download gallery") == _confirm(closed, "Build the download gallery")
    assert _confirm(closed, "Build the download gallery") == ("Build a download gallery in place of the proofing gallery? "
                                                           "Then press Upload to put it online in place of the proofs.")

def test_choosing_it_makes_the_next_build_the_download_gallery_and_the_offer_goes(site):
    sid = _closed_usb_with_proofs(site, True)
    site.c.post(f"/session/{sid}/gallery/no-picks", environ_base=E)
    acts = [r[0] for r in site.q("SELECT action FROM audit WHERE session_id=?", (sid,))]
    assert any("download gallery" in a.lower() for a in acts), acts
    assert site.q("SELECT stage FROM sessions WHERE id=?", (sid,))[0][0] == "closed"
    closed, menu = _parts(_page(site, sid))
    assert ">Build the download gallery<" not in closed and ">Build the download gallery<" not in menu

