import base64
import hashlib
import io
import json
import os
import re
import secrets
import sys
import zipfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_300_plugin_install import E, FILES, NAME, add_file, confirm, notice, studio, use_test_keys
import test_300_plugin_install as T

TERMS = b"PLUGIN LICENSE FOR THE TESTS\nVersion 1.0\n\n1. You may use it in one studio.\n"

def new_license_key():
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    k = MLDSA87PrivateKey.generate()
    raw = k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return k, raw

LKEY, LRAW = new_license_key()

def use_license_key(monkeypatch, *pairs):
    import plugin_license as L
    keys = {L.issuer_id(raw): base64.b64encode(raw).decode() for _k, raw in (pairs or [(LKEY, LRAW)])}
    monkeypatch.setattr(L, "LICENSE_KEYS_MLDSA87", keys)
    return L

def package(name=NAME, version="1.0.0", licensed=True, terms=None, files=None):

    def after(m):
        pass
    import plugin_install as P
    files = dict(FILES if files is None else files)
    if terms is not None:
        files["PLUGIN-LICENSE.txt"] = terms
    entries = [dict(path=p, size=len(b), sha256=hashlib.sha256(b).hexdigest()) for p, b in sorted(files.items())]
    m = dict(format=P.FORMAT, name=name, version=version, min_app="1.0", files=entries)
    if licensed:
        m["license"] = "required"
    if terms is not None:
        m["terms"] = "PLUGIN-LICENSE.txt"
    m = P.sign_manifest(m, T.MLKEY)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(m))
        for p, b in files.items():
            z.writestr(p, b)
    return m, buf.getvalue()

def studio_kid(A):
    import plugin_install as P
    from latens_arca import signata
    con = A.connect()
    try:
        raw = P.public_from_text(P.plugin_key(con))
    finally:
        con.close()
    return signata.kid_of(raw).hex(), raw

def lic(A, kind="paid", limit="-", name=NAME, key=LKEY, studio=None, order="WUW-TEST01", replaces="-"):
    import plugin_license as L
    return L.sign(key, name, studio or studio_kid(A)[0], kind=kind, limit=limit, order=order, replaces=replaces)

def sealed_with(A, data, license=None, seller=None):

    from latens_arca import signata as S
    _kid, raw = studio_kid(A)
    body = dict(v=1, id=secrets.token_hex(16), package=base64.b64encode(data).decode())
    if license is not None:
        body["license"] = license
    if seller:
        body["seller"] = seller
    return S.seal_studio("plugin", raw, json.dumps(body).encode())

@pytest.fixture
def lab(tmp_path, monkeypatch):
    use_test_keys(monkeypatch)
    L = use_license_key(monkeypatch)
    A, c = studio(tmp_path, monkeypatch)
    return A, c, L

def kept(A, name=NAME):
    import plugin_license as L
    con = A.connect()
    try:
        return L.kept(con, name)
    finally:
        con.close()

def added(A, name=NAME):
    import plugin_install as P
    con = A.connect()
    try:
        return name in P.stored(con)
    finally:
        con.close()

def test_a_record_signs_and_checks_out(lab):
    A, _c, L = lab
    r = lic(A)
    assert L.verify(r) == r
    assert set(r) == set(L.FIELDS) and r["issuer"] == L.issuer_id(LRAW) and r["kind"] == "paid"
    assert L.signed_bytes(r).decode().splitlines()[0] == "lumenaureum-license/1"
    assert [ln.split(" ")[0] for ln in L.signed_bytes(r).decode().splitlines()[1:]] == \
        ["id", "plugin", "studio", "kind", "limit", "order", "replaces", "issued", "issuer"]

def test_every_signed_field_is_covered(lab):
    A, _c, L = lab
    r = lic(A)
    for k, v in (("id", "1" * 32), ("plugin", "other_tool"), ("studio", "f" * 16), ("kind", "trial"),
                 ("limit", "5"), ("order", "WUW-OTHER"), ("issued", "2020-01-01"), ("replaces", "2" * 32)):
        assert L.verify(dict(r, **{k: v})) is None, k

def test_the_format_rules(lab):
    A, _c, L = lab
    assert L.verify(lic(A, kind="trial", limit="5"))
    for bad in [dict(kind="trial", limit="-"), dict(kind="trial", limit="0"), dict(kind="trial", limit="1001"),
                dict(kind="trial", limit="05"), dict(kind="paid", limit="5"), dict(kind="reissue"),
                dict(kind="paid", replaces="3" * 32), dict(kind="gift"), dict(order="lower-case"), dict(order="")]:
        with pytest.raises(ValueError):
            lic(A, **bad)
    assert L.verify(lic(A, kind="reissue", replaces="3" * 32))
    r = lic(A)
    assert L.parse(dict(r, extra="x")) is None and L.parse({k: v for k, v in r.items() if k != "order"}) is None
    assert L.parse(dict(r, limit=5)) is None and L.parse("not a record") is None

def test_an_unknown_issuer_or_no_keys_checks_nothing(lab, monkeypatch):
    A, _c, L = lab
    other, other_raw = new_license_key()
    r = lic(A, key=other)
    assert L.verify(r) is None
    use_license_key(monkeypatch, (LKEY, LRAW), (other, other_raw))
    assert L.verify(r) and L.verify(lic(A))
    monkeypatch.setattr(L, "LICENSE_KEYS_MLDSA87", {})
    assert L.verify(lic(A)) is None
    monkeypatch.setattr(L, "LICENSE_KEYS_MLDSA87", {L.issuer_id(LRAW): base64.b64encode(other_raw).decode()})
    assert L.verify(lic(A)) is None

def test_the_shipped_key_table_is_empty_or_real():

    import plugin_license as L
    assert isinstance(L.LICENSE_KEYS_MLDSA87, dict)
    for kid, b64 in L.LICENSE_KEYS_MLDSA87.items():
        assert L.issuer_id(base64.b64decode(b64)) == kid

def test_best_prefers_paid_and_matches_this_studio(lab):
    A, _c, L = lab
    kid, _raw = studio_kid(A)
    t, p = lic(A, kind="trial", limit="5"), lic(A)
    assert L.for_studio([t, p], NAME, {kid})[0]["kind"] == "paid"
    assert L.for_studio([t], NAME, {kid})[0] == t
    assert L.for_studio([p], NAME, {"0" * 16}) == []
    assert L.for_studio([p], "other_tool", {kid}) == []
    assert L.why_not(p, NAME, {"0" * 16}) == L.ELSEWHERE and L.why_not(dict(p, order="X1"), NAME, {kid}) == L.BAD

def test_an_earlier_studio_key_still_matches(lab):

    A, _c, L = lab
    import studiokey
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from latens_arca import signata
    old = ec.generate_private_key(ec.SECP384R1())
    pem = old.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    con = A.connect()
    try:
        con.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (studiokey.OLD_LIST, json.dumps([pem])))
        con.commit()
        r = lic(A, studio=signata.kid_of(studiokey.public_raw(old)).hex())
        assert L.keep(con, NAME, r) and L.best(con, NAME)["id"] == r["id"]
    finally:
        con.close()

def test_license_and_terms_are_signed_lines(lab):
    import plugin_install as P
    m, _data = package(terms=TERMS)
    b = P.signed_bytes(m).decode()
    assert "\nlicense required\n" in b and "\nterms PLUGIN-LICENSE.txt\n" in b
    P.verify_signature(m)
    for k, v in (("license", None), ("terms", None)):
        changed = {kk: vv for kk, vv in m.items() if kk != k}
        with pytest.raises(P.Refused):
            P.verify_signature(changed)
    plain, _ = package(licensed=False)
    assert "license" not in P.signed_bytes(plain).decode() and not P.needs_license(plain)
    for bad in ({"license": "yes"}, {"terms": "nothing.txt"}, {"terms": f"{NAME}.py"}):
        with pytest.raises(P.Refused):
            P.parse_manifest(json.dumps(dict(m, **bad)).encode())

def test_a_licensed_plugin_adds_with_its_license_and_keeps_it(lab):
    A, c, L = lab
    _m, data = package()
    r = lic(A)
    add_file(A, c, sealed_with(A, data, r))
    assert added(A), notice(c)
    assert [x["id"] for x in kept(A)] == [r["id"]]

def test_without_a_license_it_is_refused_plainly(lab):
    A, c, L = lab
    _m, data = package()
    add_file(A, c, data)
    assert not added(A) and notice(c) == L.NEEDED
    add_file(A, c, sealed_with(A, data))
    assert not added(A) and notice(c) == L.NEEDED
    add_file(A, c, sealed_with(A, data, lic(A, studio="0" * 16)))
    assert not added(A) and notice(c) == L.ELSEWHERE
    add_file(A, c, sealed_with(A, data, dict(lic(A), order="FORGED")))
    assert not added(A) and notice(c) == L.BAD

def test_a_kept_license_lets_a_plain_copy_add_and_survives_removal(lab):
    A, c, L = lab
    _m, data = package()
    add_file(A, c, sealed_with(A, data, lic(A)))
    assert added(A)
    c.post("/settings/plugins/remove", data=dict(confirm(A), name=NAME), environ_base=E)
    assert not added(A) and kept(A)
    _m2, data2 = package(version="1.1.0")
    add_file(A, c, data2)
    assert added(A), notice(c)

def test_a_plugin_that_needs_none_ignores_a_bad_license_beside_it(lab):
    A, c, L = lab
    _m, data = package(licensed=False)
    add_file(A, c, sealed_with(A, data, {"format": "lumenaureum-license/1", "id": "0" * 32}))
    assert added(A) and kept(A) == []

def test_the_same_version_again_keeps_a_new_license(lab):

    A, c, L = lab
    _m, data = package()
    add_file(A, c, sealed_with(A, data, lic(A, kind="trial", limit="5")))
    paid = lic(A)
    add_file(A, c, sealed_with(A, data, paid))
    assert "license that came with this copy is kept" in notice(c)
    assert paid["id"] in {x["id"] for x in kept(A)}

def test_unlock_runs_it_only_with_a_license(lab):
    A, c, L = lab
    import plugin_install as P
    _m, data = package()
    add_file(A, c, sealed_with(A, data, lic(A)))
    con = A.connect()
    try:
        good, bad = P.checked(con)
        assert [g["name"] for g in good] == [NAME] and good[0]["licensed"] and bad == []
        con.execute("DELETE FROM settings WHERE key=?", (L.SETTING + NAME,))
        con.commit()
        good, bad = P.checked(con)
        assert good == [] and bad == [(NAME, L.SHORT)]
    finally:
        con.close()

def test_a_final_version_without_the_line_needs_none(lab):

    A, c, L = lab
    import plugin_install as P
    _m, data = package(licensed=False)
    add_file(A, c, data)
    con = A.connect()
    try:
        good, _bad = P.checked(con)
        assert [g["name"] for g in good] == [NAME] and not good[0]["licensed"]
    finally:
        con.close()

def _ctx_license(A, c):
    A.LICENSED.add(NAME)
    return A.PluginLicense(NAME)

def test_a_trial_counts_finished_uses_once_each(lab):
    A, c, L = lab
    _m, data = package()
    add_file(A, c, sealed_with(A, data, lic(A, kind="trial", limit="3")))
    with A.app.test_request_context():
        cl = _ctx_license(A, c)
        cl.noun("document", "documents")
        assert cl.state() == dict(kind="trial", limit=3, used=0, left=3, order="WUW-TEST01") and cl.may_start()
        assert cl.count("doc-1") == 2 and cl.count("doc-1") == 2
        assert cl.count("doc-2") == 1 and cl.may_start()
        assert A.license_line(NAME) == "Free trial: 1 of 3 documents left."
        assert cl.count("doc-3") == 0 and not cl.may_start()
        assert cl.count("doc-4") == 0
        assert cl.state()["used"] == 4 and cl.state()["left"] == 0
        assert A.license_line(NAME).startswith("Free trial used: 3 of 3 documents. Anything already sent")
        assert any(i_["text"] == "Your free trial of " + A._added_label(NAME) + " is used up"
                   for i_ in A._license_today())

def test_a_paid_license_beats_the_trial_and_the_count_stays(lab):
    A, c, L = lab
    _m, data = package()
    add_file(A, c, sealed_with(A, data, lic(A, kind="trial", limit="1")))
    with A.app.test_request_context():
        cl = _ctx_license(A, c)
        cl.count("a")
        assert not cl.may_start()
        con = A.db()
        L.keep(con, NAME, lic(A, order="WUW-PAID01"))
        con.commit()
        assert cl.state()["kind"] == "paid" and cl.may_start()
        assert A.license_line(NAME) == "Licensed to this studio. Order WUW-PAID01."

def test_a_plugin_that_needs_none_may_always_start(lab):
    A, c, L = lab
    with A.app.test_request_context():
        cl = A.PluginLicense("nothing_needed")
        assert cl.state()["kind"] == "not needed" and cl.may_start() and cl.count("x") is None
        assert A.license_line("nothing_needed") == ""

def test_ctx_license_is_part_of_interface_14():
    import app as A
    assert A.PLUGIN_API == "1.4" and isinstance(A.PluginContext.license, property)
    readme = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins",
                               "README.md")).read()
    assert "`ctx.license` (`noun`, `state`, `may_start`, `count`, `buy_link`)" in readme

def test_terms_are_shown_then_accepted_and_recorded(lab):
    A, c, L = lab
    _m, data = package(terms=TERMS)
    r = add_file(A, c, sealed_with(A, data, lic(A)))
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and "Before you add" in page and "PLUGIN LICENSE FOR THE TESTS" in page
    assert "I accept this license" in page and "Accept and add" in page
    assert not added(A)
    tok = re.search(r'name="token" value="([^"]+)"', page).group(1)
    r2 = c.post("/settings/plugins/accept", data=dict(token=tok), environ_base=E)
    assert "Tick I accept this license" in r2.get_data(as_text=True) and not added(A)
    c.post("/settings/plugins/accept", data=dict(token=tok, accept="1"), environ_base=E)
    assert added(A), notice(c)
    con = A.connect()
    try:
        row = con.execute("SELECT plugin, version, title, sha256 FROM plugin_terms").fetchone()
        assert tuple(row) == (NAME, "1.0.0", "PLUGIN LICENSE FOR THE TESTS", hashlib.sha256(TERMS).hexdigest())
        hist = [x[0] for x in con.execute("SELECT action FROM audit ORDER BY id")]
    finally:
        con.close()
    assert any(h.startswith("Accepted the license for") and "PLUGIN LICENSE FOR THE TESTS" in h for h in hist)
    assert c.get(f"/settings/plugins/license/{NAME}?original=1", environ_base=E).get_data() == TERMS
    r3 = c.post("/settings/plugins/accept", data=dict(token=tok, accept="1"), environ_base=E)
    assert notice(c) == A.TERMS_GONE

def test_unchanged_terms_ask_nothing_and_changed_terms_ask_again(lab):
    A, c, L = lab
    _m, data = package(terms=TERMS)
    page = add_file(A, c, sealed_with(A, data, lic(A))).get_data(as_text=True)
    tok = re.search(r'name="token" value="([^"]+)"', page).group(1)
    c.post("/settings/plugins/accept", data=dict(token=tok, accept="1"), environ_base=E)
    _m, data2 = package(version="1.1.0", terms=TERMS)
    r = add_file(A, c, data2)
    assert r.status_code == 302
    _m, data3 = package(version="1.2.0", terms=TERMS + b"2. A new line.\n")
    assert "Before you add" in add_file(A, c, data3).get_data(as_text=True)

def test_a_held_package_goes_after_ten_minutes(lab, monkeypatch):
    A, c, L = lab
    _m, data = package(terms=TERMS)
    page = add_file(A, c, sealed_with(A, data, lic(A))).get_data(as_text=True)
    tok = re.search(r'name="token" value="([^"]+)"', page).group(1)
    A.TERMS_HELD[tok]["at"] -= A.TERMS_MINUTES * 60 + 1
    c.post("/settings/plugins/accept", data=dict(token=tok, accept="1"), environ_base=E)
    assert not added(A) and notice(c) == A.TERMS_GONE

