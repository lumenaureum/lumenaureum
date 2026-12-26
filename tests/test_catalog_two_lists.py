import base64
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_190 as C190
import catalog_env as K

def dg(s):
    return "sha256:" + hashlib.sha256(s.encode()).hexdigest()

IMAGES = [dict(version="2.0.0", index=dg("i2"), platforms={"linux/amd64": dg("a2"), "linux/arm64": dg("r2")}),
          dict(version="1.9.0", index=dg("i1"), platforms={"linux/amd64": dg("a1"), "linux/arm64": dg("r1")})]
CORE = dict(version="2.0.0", whatsnew="A new version.",
            notes="https://github.com/lumenaureum/lumenaureum/releases/tag/v2.0.0")
FREE = dict(name="alpha", title="Alpha", about="A plugin.", version="1.0.0", min_app="1.8.3", price="free",
            links=["https://lumenaureum.org/plugins/alpha-1.0.0.json"], sha256="0" * 64)

def seller():
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    raw = ec.generate_private_key(ec.SECP384R1()).public_key().public_bytes(Encoding.X962,
                                                                            PublicFormat.UncompressedPoint)
    return dict(id="walkupweb", name="Walk Up Web", host="lumenaureum.org", path="/c/", script="page.php",
                key=base64.urlsafe_b64encode(raw).decode().rstrip("="))

def paid_entry():
    return dict(name="beta", title="Beta", about="A paid plugin.", version="1.0.0", min_app="2.0.0", price="paid",
                seller="walkupweb", buy="https://lumenaureum.org/c/beta/")

def signed(c):
    import plugin_catalog as PC
    return json.dumps(PC.sign(c, K.KEY)).encode()

def base(**parts):
    import plugin_catalog as PC
    return dict(dict(format=PC.FORMAT, list=PC.LIST, serial=5, issued="2026-12-01T00:00:00Z", expires="2027-12-01T00:00:00Z",
                     plugins=[dict(FREE)]), **parts)

def test_the_fixture_is_the_code_190_fetches_its_list_with():
    import plugin_catalog as PC
    text = (C190.FIXTURE / "plugin_catalog.py.txt").read_text()
    assert all(u in text for u in PC.LIST_1_9_URLS)
    assert not any(u in text for u in PC.CATALOG_URLS)
    got = C190.read_as_190(signed(base(core=dict(CORE, version="1.9.0"))), K.PUB)
    assert got["ok"] and got["urls"] == list(PC.LIST_1_9_URLS)

def test_this_version_reads_its_own_list_at_new_addresses_on_the_same_two_hosts():
    import plugin_catalog as PC
    assert PC.CATALOG_URLS == ("https://github.com/lumenaureum/plugins/releases/latest/download/catalog-2.json",
                               "https://lumenaureum.org/plugins/catalog-2.json")
    assert PC.LIST_1_9_URLS == ("https://github.com/lumenaureum/plugins/releases/latest/download/catalog.json",
                                "https://lumenaureum.org/plugins/catalog.json")
    for new, old in zip(PC.CATALOG_URLS, PC.LIST_1_9_URLS):
        assert new.rsplit("/", 1)[0] == old.rsplit("/", 1)[0]

def test_190_reads_a_free_only_list_and_learns_of_the_new_version():
    got = C190.read_as_190(signed(base(core=CORE)), K.PUB)
    assert got["ok"] and got["shown"] == ["alpha"]
    assert got["core"]["latest"] == "2.0.0" and got["core"]["newer"]

@pytest.mark.parametrize("what", ["paid", "images", "both"])
def test_190_refuses_the_whole_list_for_a_paid_entry_or_digests_in_core_while_this_version_reads_it(what,
                                                                                                    monkeypatch):

    import plugin_catalog as PC
    K.use_test_key(monkeypatch)
    parts = {}
    if what in ("paid", "both"):
        parts.update(plugins=[dict(FREE), paid_entry()], sellers=[seller()])
    if what in ("images", "both"):
        parts.update(core=dict(CORE, images=IMAGES))
    raw = signed(base(**parts))
    got = C190.read_as_190(raw, K.PUB)
    assert not got["ok"] and "isn't Lumen Aureum's plugin list" in got["refused"]
    c = PC.parse(raw)
    PC.verify(c)
    if what != "paid":
        assert c["core"]["images"] == IMAGES

def test_digests_inside_core_are_checked_for_shape_by_this_version():
    import updates as U
    assert U.core_ok(dict(CORE, images=IMAGES))
    for bad in ([], [dict(IMAGES[0], extra=1)], [IMAGES[0], IMAGES[0]], [dict(IMAGES[0], index="sha256:x")], "x"):
        assert not U.core_ok(dict(CORE, images=bad))
    assert not U.core_ok(dict(CORE, other=1))

def test_the_2_0_list_counts_its_own_serials():

    import plugin_catalog as PC
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO settings VALUES ('plugin_catalog_serial', '40')")
    assert PC.SERIAL != "plugin_catalog_serial" and PC.seen_serial(con) == 0
    with pytest.MonkeyPatch.context() as mp:
        K.use_test_key(mp)
        assert PC.check(signed(base(serial=1)), con)["serial"] == 1
        con.execute("INSERT INTO settings VALUES (?, '3')", (PC.SERIAL,))
        with pytest.raises(PC.Refused, match="older"):
            PC.check(signed(base(serial=2)), con)

def test_a_large_list_that_was_taken_is_still_there_when_read_back(monkeypatch):

    import plugin_catalog as PC
    K.use_test_key(monkeypatch)
    many = [dict(FREE, name=f"p{i}", whatsnew="é" * 600, adds=["é" * 160] * 8) for i in range(50)]
    raw = json.dumps(PC.sign(base(plugins=many), K.KEY), ensure_ascii=False, separators=(",", ":")).encode()
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    c = PC.check(raw, con)
    PC.save(con, c)
    assert PC.kept(con)[0] == c

