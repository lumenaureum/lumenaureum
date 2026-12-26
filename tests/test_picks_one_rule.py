import base64

import pytest

import hostfiles
from helpers import posted_envelope
from test_viewer_browser import BASE, GID, Host, browser, gallery

class Shared(Host):

    def __init__(self, folder, key):
        super().__init__(folder)
        self.key, self.up = key, True
        self.proof = hostfiles.proof_of(base64.urlsafe_b64decode(key + "=" * (-len(key) % 4)))
        self.plain = {}

    def handle(self, route):
        url = route.request.url.split("#")[0]
        name = url[len(BASE):] or "index.html"
        if not self.up and (name.startswith("picks.php") or ".las" in name):
            return route.abort()
        if name.startswith("picks.php"):
            q = dict(x.split("=") for x in name.partition("?")[2].split("&"))
            plain = f"{'draft' if q.get('kind') else 'picks'}-{q['dev']}.las"
            hidden = hostfiles.name_for(self.proof, plain)
            self.plain[hidden] = plain
            self.files[hidden] = posted_envelope(route.request.post_data_buffer)
            return route.fulfill(status=204, body=b"", headers={"X-Host-Scripts": "2.0.0"})
        asked = name.split("=", 1)[1] if name.startswith("gate.php?f=") else name
        if asked.endswith(".las"):
            f = self.files.get(asked) or self.files.get(hostfiles.name_for(self.proof, asked))
            return route.fulfill(status=200 if f else 404, body=f or b"", headers={"content-type": "application/octet-stream"})
        if name.startswith("gate.php?f=manifest"):
            p = next(self.folder / n for n in (asked, hostfiles.name_for(self.proof, "manifest.bin")) if (self.folder / n).is_file())
            return route.fulfill(status=200, body=p.read_bytes(), headers={"content-type": "application/octet-stream",
                                 "X-Saved": "none", "X-Picks": ",".join(sorted(self.files)) or "none"})
        return super().handle(route)

    def sent(self):
        return {self.plain[h]: b for h, b in self.files.items() if self.plain[h].startswith("picks-")}

class Studio:
    def __init__(self, browser, gallery):
        from plugins import gallery as G
        self.G, (folder, self.key) = G, gallery
        self.host, self.browser, self.ctxs = Shared(folder, self.key), browser, []
        G.set_ignored_devices(GID, [])

    def device(self):
        ctx = self.browser.new_context(bypass_csp=True, viewport=dict(width=1280, height=860))
        ctx.route("https://gallery.test/**", self.host.handle)
        ctx.add_init_script(f"localStorage.setItem('picks:/g/{GID}/:welcomed', '1')")
        self.ctxs.append(ctx)
        return ctx

    def has(self):

        got, _n = self.G.merged_picks(self.host.sent(), self.key, GID)
        out = {}
        for r in (got or {}).get("retouch", ()):
            n, _, note = r.partition(": ")
            out.setdefault(n, {})["r"] = note
        for kind, k in (("suggest", "m"), ("veto", "v")):
            for n in (got or {}).get(kind, ()):
                out.setdefault(n, {})[k] = True
        return out

    def close(self):
        for c in self.ctxs:
            c.close()

def opened(ctx):
    p = ctx.new_page()
    p.goto("about:blank")
    p.goto(BASE + "#k=" + ctx_key[0])
    p.wait_for_selector(".cell")
    p.wait_for_load_state("networkidle")
    return p

ctx_key = [""]

def shown(p):
    out = {}
    for i, label in enumerate(p.locator(".cell").evaluate_all("cs => cs.map(c => c.getAttribute('aria-label'))"), 1):
        e = {}
        for part in label.split(", ")[1:]:
            if part.startswith("Retouch"):
                e["r"] = part[9:]
            elif part == "Suggested for portfolio":
                e["m"] = True
            elif part == "Please don't show":
                e["v"] = True
        if e:
            out[f"img{i}.jpg"] = e
    return out

def press(p, i, button, note=None):
    p.locator(".cell").nth(i - 1).click()
    if button:
        p.locator(button).click()
    if p.locator("#ask").is_visible():
        p.locator("#askgo").click()
    if note is not None:
        p.locator("#note").fill(note)
    p.locator("#done").click()

def off(p, i):

    p.locator(".cell").nth(i - 1).locator("[data-k=r]").click()
    p.locator("#askgo").click()

def send(p):
    p.locator("#send").click()
    p.locator("#sent", has_text="Sent. Thank you!").wait_for()
    p.wait_for_load_state("networkidle")

@pytest.fixture
def st(browser, gallery):
    s = Studio(browser, gallery)
    ctx_key[0] = s.key
    yield s
    s.close()

def same(st, *more):

    for ctx in (st.device(),) + more:
        p = opened(ctx)
        assert shown(p) == st.has()
        assert p.locator("#sent").inner_text().startswith("Sent. Thank you!") == bool(st.has())
        p.close()

def test_a_pick_taken_off_stays_off_on_the_third_device(st):
    one = opened(a := st.device())
    press(one, 1, "#pr", "soften")
    press(one, 4, "#pm")
    send(one)
    same(st)
    two = opened(b := st.device())
    off(two, 1)
    send(two)
    assert st.has() == {"img4.jpg": {"m": True}}
    three = opened(st.device())
    assert shown(three) == {"img4.jpg": {"m": True}}
    send(three)
    assert st.has() == {"img4.jpg": {"m": True}}
    same(st, a, b)

def test_a_couple_picking_at_the_same_time_count_once(st):
    tom, lee = opened(t := st.device()), opened(k := st.device())
    press(tom, 1, "#pr", "Tom 2")
    press(lee, 1, "#pr", "Lee 2")
    press(lee, 2, "#pm")
    send(tom)
    send(lee)
    has = st.has()
    assert set(has["img1.jpg"]["r"].split(" / ")) == {"Tom 2", "Lee 2"} and len(has["img1.jpg"]["r"]) == 13 and has["img2.jpg"] == {"m": True}
    same(st, t, k)
    for _ in range(3):
        p = opened(st.device())
        assert "Retouch 1/2" in p.locator("#trayn").inner_text()
        send(p)
        assert st.has() == has
    same(st, t, k)
    p = opened(t)
    press(p, 1, None, "only the sky")
    send(p)
    assert st.has()["img1.jpg"]["r"] == "only the sky"
    same(st, t, k)

def test_both_change_with_both_pages_open_and_nothing_is_lost(st):
    tom, lee = opened(t := st.device()), opened(k := st.device())
    press(tom, 1, "#pm")
    send(tom)
    press(lee, 2, "#pm")
    send(lee)
    press(tom, 3, "#pv")
    send(tom)
    assert set(st.has()) == {"img1.jpg", "img2.jpg", "img3.jpg"}
    same(st, t, k)

def test_a_dont_show_from_one_wins_over_a_suggestion(st):
    tom, lee = opened(st.device()), opened(st.device())
    press(tom, 1, "#pm")
    press(lee, 1, "#pv")
    send(tom)
    send(lee)
    assert st.has() == {"img1.jpg": {"v": True}}
    same(st)

def test_an_old_device_comes_back_after_weeks(st):
    p = opened(old := st.device())
    press(p, 1, "#pr", "old note")
    press(p, 2, "#pm")
    send(p)
    p.close()
    p = opened(st.device())
    off(p, 1)
    send(p)
    p = opened(old)
    assert shown(p) == st.has() == {"img2.jpg": {"m": True}}
    press(p, 3, "#pm")
    send(p)
    assert set(st.has()) == {"img2.jpg", "img3.jpg"}
    same(st, old)

def test_what_a_device_changed_while_the_host_was_away_is_kept(st):
    p = opened(a := st.device())
    press(p, 1, "#pm")
    send(p)
    st.host.up = False
    press(p, 2, "#pm")
    p.wait_for_timeout(1800)
    p.close()
    st.host.up = True
    p = opened(a)
    assert set(shown(p)) == {"img1.jpg", "img2.jpg"} and "Not sent yet" in p.locator("#trayn").inner_text()
    send(p)
    assert set(st.has()) == {"img1.jpg", "img2.jpg"}
    same(st, a)

def test_a_device_the_photographer_ignores(st):
    p = opened(a := st.device())
    press(p, 1, "#pm")
    send(p)
    first = set(st.host.plain.values())
    p = opened(st.device())
    p.locator(".cell").nth(0).locator("[data-k=m]").click()
    p.locator("#askgo").click()
    press(p, 4, "#pm")
    send(p)
    assert st.has() == {"img4.jpg": {"m": True}}
    (other,) = {n[-20:-4] for n in set(st.host.plain.values()) - first}
    st.G.set_ignored_devices(GID, [other])
    assert st.has() == {"img1.jpg": {"m": True}}
    assert [d["device"] == other and d["ignored"] for d in st.G.device_summary(st.host.sent(), st.key, GID)].count(True) == 1
    assert len(st.G.device_summary(st.host.sent(), st.key, GID)) == 2
    for h in [h for h, n in st.host.plain.items() if other in n]:
        del st.host.files[h]
    same(st, a)

def test_many_changes_never_push_out_a_claim_still_needed(st):
    p = opened(st.device())
    press(p, 1, "#pr", "x")
    send(p)
    b = opened(bc := st.device())
    off(b, 1)
    press(b, 2, "#pm")
    send(b)
    c = st.device()
    for i in range(10):
        q = opened(c)
        press(q, 3 if i % 2 == 0 else 4, "#pm")
        send(q)
        q.close()
        b.close()
        b = opened(bc)
        press(b, 3 if i % 2 else 4, "#pv")
        send(b)
    assert "img1.jpg" not in st.has()
    same(st)

def test_the_apps_side_of_the_rule_and_the_note_limit():
    from plugins import gallery as G
    a = [dict(i=0, name="a.jpg", k="a", r=True, note="Tom 2")]
    b = [dict(i=0, name="a.jpg", k="a", r=True, note="Tom 2 / Lee 2")]
    c = [dict(i=0, name="a.jpg", k="a", r=True, note="Tom 2 / Tom 2 / Lee 2 / Lee 2")]
    assert G.merge_lists([a, b, c])[0]["note"] == "Tom 2 / Lee 2"
    assert G.merge_lists([[dict(a[0], note="x" * 200)], [dict(a[0], note="y" * 200)]])[0]["note"] == "x" * 200 + " / " + "y" * 200
    page = (G.ASSETS / "viewer.html").read_text()
    assert f"RP_MAX = {G.RP_MAX};" in page and f"NOTE_MAX = {G.NOTE_MAX};" in page

