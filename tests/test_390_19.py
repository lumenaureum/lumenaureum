import html
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_env as K
from helpers import fresh_modules, signed_in_client

pytestmark = pytest.mark.real_clock("the list's issued and expiry dates and the local HTTPS server's certificate are "
                                    "checked against the real clock")
E = K.E

def listing(core=None, serial=1):
    import plugin_catalog as PC
    at = datetime.now(timezone.utc).replace(microsecond=0)
    c = dict(format=PC.FORMAT, list=PC.LIST, serial=serial, issued=K.iso(at), expires=K.iso(at + timedelta(days=365)), plugins=[])
    if core is not None:
        c["core"] = core
    return PC.sign(c, K.KEY)

def studio(tmp_path, monkeypatch):
    for k, v in (("CRM_DB", "crm.db"), ("CRM_STORAGE_CFG", "storage.json"), ("CRM_PHOTOS_ROOT", "photos"),
                 ("CRM_GALLERY_ROOT", "galleries")):
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.delenv("LUMENAUREUM_BUILT", raising=False)
    fresh_modules()
    import app as A
    return A, signed_in_client(A)

@pytest.fixture
def shop(tmp_path, monkeypatch):
    K.use_test_key(monkeypatch)
    s = K.Shop(tmp_path, monkeypatch)
    yield s
    s.close()

def page(c, url="/"):
    return html.unescape(c.get(url, environ_base=E).get_data(as_text=True))

def running():
    import about
    return about.version()

def test_the_core_part_is_checked_for_shape_and_an_old_list_without_it_still_reads():
    import plugin_catalog as PC
    import updates as U
    good = dict(version="1.9.2", whatsnew="Faster galleries.",
                notes="https://github.com/lumenaureum/lumenaureum/releases/tag/v1.9.2",
                withdrawn=[dict(version="1.9.1", why="It could lose a quote's tax.")])
    assert U.core_ok(good) and U.core_ok(dict(version="1.9.2"))
    for bad in (dict(version="soon"), dict(good, notes="https://example.com/x"), dict(good, notes="http://github.com/lumenaureum/x"),
                dict(good, extra=1), dict(good, withdrawn=[dict(version="1.9.1")]), dict(good, whatsnew="a\nb"),
                dict(good, notes='https://github.com/lumenaureum/"x'), "1.9.2"):
        assert not U.core_ok(bad), bad
    old = PC.parse(json.dumps(dict(format=PC.FORMAT, list=PC.LIST, serial=1, issued="2026-01-01T00:00:00Z",
                                   expires="2027-01-01T00:00:00Z", plugins=[], signature_mldsa87="x")).encode())
    assert "core" not in old
    with pytest.raises(PC.Refused):
        PC.parse(json.dumps(dict(format=PC.FORMAT, list=PC.LIST, serial=1, issued="2026-01-01T00:00:00Z", expires="2027-01-01T00:00:00Z",
                                 plugins=[], core=dict(version="x"), signature_mldsa87="x")).encode())

def test_status_newer_withdrawn_and_the_age_line():
    import updates as U
    st = U.status(dict(version="1.9.2", withdrawn=[dict(version="1.9.0", why="Bad.")]), "2026-12-01T00:00:00Z", "1.9.0")
    assert st["newer"] and st["withdrawn_why"] == "Bad."
    assert not U.status(dict(version="1.9.0"), "", "1.9.0")["newer"]
    assert U.status(dict(version="1.10.0"), "", "1.9.2")["newer"]
    assert U.status(None, "", "1.9.0") is None
    built, now = date(2026, 1, 1), datetime(2026, 12, 11, tzinfo=timezone.utc)
    assert U.age_line(built, built + timedelta(days=119), None) == 0
    assert U.age_line(built, built + timedelta(days=120), None) == 4
    cur = U.status(dict(version="1.9.0"), "2026-12-01T00:00:00Z", "1.9.0")
    assert U.age_line(built, date(2026, 12, 11), cur, now) == 0
    assert U.age_line(built, date(2026, 12, 11), dict(cur, checked="2026-09-01T00:00:00Z"), now) == 11
    assert U.built_on("1.8.4", "## 1.8.4 (2026-12-10)\n") == date(2026, 12, 10)

def test_the_weekly_check_is_due_only_when_the_owner_said_yes():
    import updates as U
    now = datetime(2026, 12, 11, tzinfo=timezone.utc)
    assert not U.due("", "", now) and not U.due("0", "", now)
    assert U.due("1", "", now)
    assert not U.due("1", U.tried_value(True, now - timedelta(days=6)), now)
    assert U.due("1", U.tried_value(True, now - timedelta(days=7)), now)
    assert U.due("1", U.tried_value(False, now - timedelta(days=1)), now)

def test_today_asks_once_and_the_answer_sticks(tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    import updates as U
    q = U.QUESTION
    assert q == ("Check for new versions once a week? This asks Lumen Aureum's public list (on GitHub, or lumenaureum.org"
                 " if GitHub is down) and nothing else.")
    assert q in page(c)
    c.post("/settings/updates/auto", data=dict(weekly="0", back="/"), environ_base=E)
    assert q not in page(c)
    with A.app.test_request_context():
        assert A.setting("update_check") == "0"
    assert "Turn it on" in page(c, "/settings/updates")
    c.post("/settings/updates/auto", data=dict(weekly="1"), environ_base=E)
    with A.app.test_request_context():
        assert A.setting("update_check") == "1"
    assert "Turn it off" in page(c, "/settings/updates")

def test_check_for_updates_says_a_newer_version_is_out(tmp_path, monkeypatch, shop):
    A, c = studio(tmp_path, monkeypatch)
    notes = "https://github.com/lumenaureum/lumenaureum/releases/tag/v99.0.0"
    shop.publish(listing(dict(version="99.0.0", whatsnew="Many things.", notes=notes)))
    assert "is out" not in page(c)
    assert not shop.requests
    c.post("/settings/updates/check", environ_base=E)
    p = page(c)
    assert f"Lumen Aureum 99.0.0 is out (you have {running()})." in p
    assert f'href="{notes}"' in p and "What changed" in p and "How to update" in p
    import updates as U
    assert f'href="{U.HOW_TO_URL}"' in p and U.HOW_TO_URL.endswith("/docs/operations.md#upgrading")
    s = page(c, "/settings/updates")
    assert "Many things." in s and f'href="{U.HOW_TO_URL}"' in s
    assert "docker compose pull" not in s and "Apps screen" not in s

def test_a_withdrawn_version_gets_a_red_notice_with_why(tmp_path, monkeypatch, shop):
    A, c = studio(tmp_path, monkeypatch)
    shop.publish(listing(dict(version="99.0.0", withdrawn=[dict(version=running(), why="It could lose a quote's tax.")])))
    c.post("/settings/updates/check", environ_base=E)
    p = page(c)
    assert 'id="version-withdrawn"' in p and f"Lumen Aureum {running()} was withdrawn." in p
    assert "It could lose a quote's tax." in p and "ui-needs-line crit" in p
    assert f'href="{__import__("updates").HOW_TO_URL}"' in p.split('id="version-withdrawn"', 1)[1].split("</div></div>", 1)[0]

def test_an_old_version_is_nudged_until_a_check_finds_it_current(tmp_path, monkeypatch, shop):
    A, c = studio(tmp_path, monkeypatch)
    monkeypatch.setenv("LUMENAUREUM_BUILT", (date.today() - timedelta(days=200)).isoformat())
    assert "This version is 6 months old." in page(c)
    shop.publish(listing(dict(version=running())))
    c.post("/settings/updates/check", environ_base=E)
    p = page(c)
    assert "months old" not in p and "is out" not in p
    monkeypatch.setenv("LUMENAUREUM_BUILT", (date.today() - timedelta(days=30)).isoformat())
    monkeypatch.setattr(__import__("updates"), "QUIET_DAYS", 0)
    assert "months old" not in page(c)

def test_the_weekly_check_runs_only_after_a_yes(tmp_path, monkeypatch, shop):
    A, c = studio(tmp_path, monkeypatch)
    shop.publish(listing(dict(version="99.0.0")))
    A.update_tick()
    assert not shop.requests
    c.post("/settings/updates/auto", data=dict(weekly="1"), environ_base=E)
    A.update_tick()
    assert shop.requests
    n = len(shop.requests)
    A.update_tick()
    assert len(shop.requests) == n
    assert "Lumen Aureum 99.0.0 is out" in page(c)

def test_the_demo_refuses_the_check():
    src = (ROOT / "app.py").read_text()
    assert '"/settings/updates/"' in src and "ask_updates=not news_['ask'] and setup_done() and not _demo.on()" in src

def test_release_publishes_the_major_track_and_bakes_the_build_date():
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "docker buildx imagetools create -t $IMAGE:$MAJOR" in ci and 'sort -V | tail -1' in ci
    assert ci.count("--build-arg LUMENAUREUM_BUILT=$(git log -1 --format=%cs)") == 2
    assert "ENV LUMENAUREUM_BUILT=${LUMENAUREUM_BUILT}" in (ROOT / "Dockerfile").read_text()
    for f in ("compose.yaml", "compose-desktop.yaml"):
        assert "ghcr.io/lumenaureum/lumenaureum:" + (ROOT / "VERSION").read_text().strip() in (ROOT / f).read_text()
    ops = " ".join((ROOT / "docs/operations.md").read_text().split())
    assert "An exact version is the careful choice:" in ops
    assert "updating is just `docker compose pull`, then `docker compose up -d`" in ops
    for h in ("### TrueNAS app catalog", "### Docker Desktop on Windows or Mac", "### Docker Compose on a server"):
        assert h in ops
    assert ops.index("## Upgrading") < ops.index("### TrueNAS app catalog") < ops.index("### The master key upgrade")

def test_nothing_guesses_the_kind_of_install():
    for f in ("updates.py", "app.py", "templates/settings_updates.html", "templates/today.html"):
        t = (ROOT / f).read_text()
        assert "LUMENAUREUM_INSTALL" not in t and "install_kind" not in t, f

def test_the_exact_version_tag_is_published_exactly_as_before():

    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    exact = ["docker tag lumenaureum:release $IMAGE:$VERSION-${{ matrix.arch }}",
             "docker push $IMAGE:$VERSION-${{ matrix.arch }}",
             "uses: actions/attest-sbom@c604332985a26aa8cf1bdc465b92731239ec6b9e",
             "uses: actions/attest-build-provenance@4d101475d8b20a2381f78447822ac1eab6504dd8",
             "docker buildx imagetools create -t $IMAGE:$VERSION $IMAGE:$VERSION-amd64 $IMAGE:$VERSION-arm64",
             'cosign sign --yes --recursive "$DIGEST"']
    at = [ci.index(line) for line in exact]
    assert at == sorted(at)
    major = ci.index('- name: Move the major track tag (":1")')
    assert major > at[-1]
    step = ci[major:]
    assert "continue-on-error: true" in step.split("run: |")[0]
    assert "-t $IMAGE:$VERSION" not in step and "docker push" not in step

