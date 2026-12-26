import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_upgrade_from_190 as U
from clockpin import freeze_clock
from test_download_gallery import E, build, env, join, row, session

@pytest.fixture(autouse=True)
def calm_day(monkeypatch):
    freeze_clock(monkeypatch)

def sql(A, q, args=()):
    con = A.connect()
    con.execute(q, args)
    con.commit()
    con.close()

def priced(A, method="link", paid=0, **cols):
    sid = session(A, "family", delivery_method=method, **cols)
    sql(A, "INSERT INTO lines (session_id, label, amount, kind) VALUES (?, 'Session', 300, 'custom')", (sid,))
    if paid:
        pay(A, sid, paid)
    return sid

def pay(A, sid, amount):
    sql(A, "INSERT INTO payments (session_id, amount, received, kind) VALUES (?, ?, ?, 'payment')", (sid, amount, A.today().isoformat()))

def upload(c, sid, **data):
    c.post(f"/session/{sid}/gallery/upload", data=data, environ_base=E)
    join("gal-up", sid)

def state(A, sid):
    return row(A, "SELECT upload_state, upload_error, proof FROM galleries WHERE session_id=?", (sid,))

def held(A, sid):
    with A.app.test_request_context():
        A.db()
        return A.deposit_held(sid), A.release_blocked(sid)

def current(A, G, sid):
    return G.online_is_current(row(A, "SELECT gallery_id FROM sessions WHERE id=?", (sid,))[0])

def page(c, sid):
    return c.get(f"/c/1?s={sid}", environ_base=E).get_data(as_text=True)

def test_an_unmarked_gallery_to_pick_from_waits_for_the_deposit_and_no_longer(env):
    A, c, G, tmp, src, host = env
    sid = priced(A)
    build(c, sid, src)
    dep, bal = held(A, sid)
    assert state(A, sid)[2] == 2 and 0 < dep < bal == 300
    assert f"Collect the {A.money(dep)} deposit first: the proofs go online once it is in." in page(c, sid)
    upload(c, sid)
    assert state(A, sid)[0] == "error" and state(A, sid)[1].startswith("deposit")
    pay(A, sid, dep)
    text = page(c, sid)
    assert ">Upload</button>" in text and "Upload before payment</button>" not in text and "deposit first" not in text
    upload(c, sid)
    assert state(A, sid)[0] == "up" and held(A, sid)[1] == 300 - dep

def test_with_no_deposit_set_nothing_holds_it(env):
    A, c, G, tmp, src, host = env
    with A.app.test_request_context():
        A.db()
        A._save_rules(DEPOSIT_AMOUNT=0)
        A.db().commit()
    sid = priced(A)
    build(c, sid, src)
    assert held(A, sid) == (0.0, 300.0)
    upload(c, sid)
    assert state(A, sid)[0] == "up"

def test_the_download_gallery_waits_for_the_balance_over_the_one_to_pick_from(env):
    A, c, G, tmp, src, host = env
    sid = priced(A, paid=250)
    build(c, sid, src)
    upload(c, sid)
    assert state(A, sid)[0] == "up"
    sql(A, "UPDATE sessions SET retouch_picks='Kitchen.jpg: brighten' WHERE id=?", (sid,))
    build(c, sid, src)
    upload(c, sid)
    gid = row(A, "SELECT gallery_id FROM sessions WHERE id=?", (sid,))[0]
    assert G.is_download(gid) and not G.online_download(gid) and "released on payment" in state(A, sid)[1]
    pay(A, sid, 50)
    upload(c, sid)
    assert G.online_download(gid)

def test_a_view_gallery_built_after_the_picks_never_goes_up_by_itself_before_the_balance(env):

    A, c, G, tmp, src, host = env
    sid = priced(A, method="usb", paid=250)
    build(c, sid, src)
    upload(c, sid)
    assert state(A, sid)[0] == "up" and current(A, G, sid)
    sql(A, "UPDATE sessions SET retouch_picks='Kitchen.jpg: brighten' WHERE id=?", (sid,))
    time.sleep(1.1)
    build(c, sid, src)
    join("gal-up", sid)
    assert state(A, sid)[2] == 3 and not current(A, G, sid)
    text = page(c, sid)
    assert "$50.00 still due. The client keeps seeing the gallery they picked from. Your terms release these photos on payment." in text
    upload(c, sid)
    assert not current(A, G, sid) and state(A, sid)[1].startswith("balance $50.00 due")
    pay(A, sid, 50)
    upload(c, sid)
    assert current(A, G, sid) and state(A, sid)[2] == 0

def test_the_owner_can_still_put_them_up_before_payment(env):
    A, c, G, tmp, src, host = env
    sid = priced(A, method="usb", paid=250)
    build(c, sid, src)
    upload(c, sid)
    sql(A, "UPDATE sessions SET retouch_picks='Kitchen.jpg: brighten' WHERE id=?", (sid,))
    time.sleep(1.1)
    build(c, sid, src)
    upload(c, sid, early="1")
    assert current(A, G, sid) and held(A, sid)[1] == 50

def test_deliver_without_picks_puts_a_built_gallery_back_under_the_balance(env):
    A, c, G, tmp, src, host = env
    sid = priced(A, paid=250)
    build(c, sid, src)
    c.post(f"/session/{sid}/gallery/no-picks", environ_base=E)
    upload(c, sid)
    assert state(A, sid)[0] == "error" and state(A, sid)[1].startswith("balance $50.00 due")

def test_a_type_nobody_picks_for_and_a_gallery_built_before_wait_for_the_balance(env):
    A, c, G, tmp, src, host = env
    sid = priced(A, paid=250)
    build(c, sid, src)
    sql(A, "UPDATE galleries SET proof=0 WHERE session_id=?", (sid,))
    assert "$50.00 still due. Your terms release the gallery on payment." in page(c, sid)
    upload(c, sid)
    assert state(A, sid)[1].startswith("balance $50.00 due")

def test_a_session_from_before_2_keeps_the_balance_hold_when_its_gallery_is_built_again(env):
    A, c, G, tmp, src, host = env
    sid = priced(A, paid=250)
    sql(A, "INSERT OR REPLACE INTO settings (key, value) VALUES ('sids_before_20', ?)", (str(sid),))
    build(c, sid, src)
    assert state(A, sid)[2] == 0
    upload(c, sid)
    assert state(A, sid)[1].startswith("balance $50.00 due")
    new = priced(A, paid=250)
    build(c, new, src)
    assert state(A, new)[2] == 2

def test_moving_to_a_new_web_host_never_takes_the_unpaid_photos_along(env):
    A, c, G, tmp, src, host = env
    sid = priced(A, paid=250)
    build(c, sid, src)
    upload(c, sid)
    sql(A, "UPDATE sessions SET retouch_picks='Kitchen.jpg: brighten' WHERE id=?", (sid,))
    build(c, sid, src)
    from vault import web as VW
    new = tmp / "host2"
    new.mkdir()
    (new / ".vault-root").write_text("")
    cfg = VW.config()
    cfg["gallery_hosts_earlier"] = [cfg["gallery_host"]]
    G.setup_host(cfg, {"type": "local", "path": str(new)})
    VW.write_config(cfg)
    c.post("/galleries/move", environ_base=E)
    for _ in range(200):
        import jobs
        if (jobs.JOBS.get("gallery-move") or {}).get("state") != "running":
            break
        time.sleep(0.05)
    gid = row(A, "SELECT gallery_id FROM sessions WHERE id=?", (sid,))[0]
    assert "until the balance is paid" in jobs.JOBS["gallery-move"]["message"]
    assert not (new / gid / "manifest.bin").exists()

def test_an_older_studios_galleries_keep_their_hold(tmp_path, monkeypatch):
    A, c = U._open_studio(tmp_path, monkeypatch)
    U._sign_in(A, c, time.time() + 30)
    assert {r[0] or 0 for r in U._sql(A, "SELECT proof FROM galleries")} <= {0, 1}

