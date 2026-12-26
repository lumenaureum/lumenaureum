import pytest

from test_viewer_browser import Host, gallery, open_page, sync_api

BOXES = ("welcome", "sunset", "ask", "closeask")
CHECK = """([id, last]) => {
  const d = document.getElementById(id), box = d.querySelector('.box'), r = box.getBoundingClientRect(), out = [];
  if (r.top < -0.5 || r.bottom > innerHeight + 0.5 || r.left < -0.5 || r.right > innerWidth + 0.5) out.push(['box', r.top, r.bottom, innerHeight, r.right, innerWidth]);
  if (box.scrollWidth > box.clientWidth + 1) out.push(['sideways', box.scrollWidth, box.clientWidth]);
  const b = [...d.querySelectorAll('button')].filter(x => x.offsetParent);
  if (!b.length) out.push(['no buttons']);
  for (const x of b) { x.scrollIntoView({block: 'nearest'}); const q = x.getBoundingClientRect(), at = document.elementFromPoint(q.left + q.width / 2, q.top + q.height / 2);
    if (q.top < -0.5 || q.bottom > innerHeight + 0.5 || !(at === x || x.contains(at))) out.push([x.id, q.top, q.bottom, innerHeight]); }
  box.scrollTop = 0; const h = d.querySelector('h2, p').getBoundingClientRect(); if (h.top < -0.5) out.push(['its beginning', h.top]);
  return out; }"""

@pytest.fixture(scope="module", params=["chromium", "firefox", "webkit"])
def engine(request):
    try:
        pw = sync_api.sync_playwright().start()
    except Exception as e:
        pytest.skip(f"no browser here: {e}")
    try:
        b = getattr(pw, request.param).launch()
    except Exception as e:
        pw.stop()
        pytest.skip(f"{request.param} is not available: {e}")
    yield b
    b.close()
    pw.stop()

@pytest.mark.parametrize("width, height", [(160, 284), (213, 379), (320, 568), (568, 160)])
def test_every_box_stays_on_the_screen_and_its_buttons_are_reached(gallery, engine, width, height):
    folder, key = gallery
    ctx, p = open_page(engine, Host(folder), key, welcomed=False)
    try:
        p.set_viewport_size(dict(width=width, height=height))
        p.locator("#welcome").wait_for()
        p.wait_for_timeout(100)
        assert p.evaluate(CHECK, ["welcome", None]) == []
        p.locator("#wgo").click()
        assert not p.locator("#welcome").is_visible()
        p.evaluate("""() => { document.getElementById('sswhen').textContent = 'It closes on Friday, January 15, 2027. '.repeat(4);
          document.getElementById('ssask').textContent = 'To ask for more time, write to a-very-long-address-of-a-studio@photographs.example.com. '.repeat(3);
          document.getElementById('asktext').textContent = 'IMG_0001-a-long-file-name-without-any-space-in-it-at-all.JPG has a note. '.repeat(3); }""")
        for id_ in BOXES[1:]:
            p.evaluate("id => { for (const d of ['welcome', 'sunset', 'ask', 'closeask']) document.getElementById(d).hidden = d !== id; }", id_)
            assert p.evaluate(CHECK, [id_, None]) == [], id_
    finally:
        ctx.close()

