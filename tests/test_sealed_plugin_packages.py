import hashlib
import io
import ipaddress
import json
import os
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_300_plugin_install import (E, NAME, _serve, add_file, build, confirm, keyed, new_mldsa_key, notice,
                                     recorded, studio)

import sealed as S

ROOT = Path(__file__).resolve().parent.parent
V = json.loads((ROOT / "tests" / "vectors" / "sealed-v1.json").read_text())
K = V["keys"]
PFILE = ROOT / "tests" / "vectors" / "sealed-v1-plugin.json"
PV = json.loads(PFILE.read_text())
PLUGIN_VECTORS_SHA256 = "68c081cc7d2025cca5bc837d30f27b72c2569584fc5c9ae0d84277dfa86a779a"

def priv(name):
    return ec.derive_private_key(int(K[name + "_private_hex"], 16), ec.SECP256R1())

def keymap(name):
    return {S.kid_of(bytes.fromhex(K[name + "_public_hex"])): priv(name)}

def code(fn):
    try:
        fn()
        return ""
    except S.SealedError as e:
        return e.code

def a_studio_key():
    import plugin_install as P
    k = ec.generate_private_key(ec.SECP384R1())
    return {S.kid_of(P._public_raw(k)): k}, P._public_raw(k)

def legacy_las1_seal(public_raw, plaintext):

    import secrets as _s
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    eph = ec.generate_private_key(ec.SECP256R1())
    epk = eph.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    z = eph.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public_raw))
    binding = b"LAS1" + bytes([2, 5, 0])
    head = binding + hashlib.sha256(public_raw).digest()[:8] + epk
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=epk + public_raw, info=S.LABEL + binding).derive(z)
    nonce = _s.token_bytes(12)
    return head + nonce + AESGCM(key).encrypt(nonce, plaintext, head)

def test_plugin_vectors_v1_still_open():

    assert hashlib.sha256(PFILE.read_bytes()).hexdigest() == PLUGIN_VECTORS_SHA256, \
        "sealed-v1-plugin.json changed: it is frozen with the release that ships it"
    p = S.PURPOSES["plugin"]
    assert PV["purposes"] == {"plugin": dict(code=p.code, mode=p.mode, max=p.max_len, kinds=p.kinds)}
    assert p.code not in {q.code for n, q in S.PURPOSES.items() if n != "plugin"}
    (v,) = PV["valid"]
    pt = bytes.fromhex(v["plaintext_hex"])
    env = bytes.fromhex(v["envelope_hex"])
    assert S.open_studio("plugin", keymap("recipient"), env) == pt
    assert code(lambda: S.seal_studio("plugin", bytes.fromhex(K["recipient_public_hex"]), pt)) == "E_KEY"
    for x in PV["invalid"]:
        if "envelope_rule" in x:
            r = x["envelope_rule"]
            pre = bytes.fromhex(r["prefix_hex"])
            e = pre + bytes.fromhex(r["fill_byte"]) * (r["total_len"] - len(pre))
        else:
            e = bytes.fromhex(x["envelope_hex"])
        assert code(lambda: S.check(e, x["purpose"], "")) == x["check"], x["name"]
        assert code(lambda: S.open_studio(x["purpose"], keymap(x["recipient"]), e)) == x["open"], x["name"]

def test_the_browser_and_host_libraries_do_not_carry_the_plugin_purpose():

    js = (ROOT / "plugins" / "sealed_assets" / "sealed.js").read_text()
    php = (ROOT / "plugins" / "sealed_assets" / "sealed.php").read_text()
    assert '"plugin"' not in js and "'plugin'" not in php
    assert list(S.PURPOSES)[:4] == list(V["purposes"])

def test_a_sealed_package_opens_with_this_studio_key_only(keyed):
    P = keyed
    keys, pub = a_studio_key()
    _m, data = build()
    env = P.seal_package(pub, data)
    assert P.is_sealed(env) and env[:6] == b"LAS2\x02\x05"
    m, pkg, files = P.verify_any(env, keys)
    assert m["name"] == NAME and pkg == data and files[f"{NAME}.py"]
    m, pkg, files = P.verify_any(data, keys)
    assert pkg == data
    other, _pub = a_studio_key()
    with pytest.raises(P.Refused) as e:
        P.verify_any(env, other)
    assert e.value.words == P.SEALED_ELSEWHERE
    with pytest.raises(P.Refused) as e:
        P.verify_any(env, {})
    assert e.value.words == P.SEALED_ELSEWHERE
    for i in (5, 100, len(env) // 2, len(env) - 1):
        bad = env[:i] + bytes([env[i] ^ 0x40]) + env[i + 1:]
        with pytest.raises(P.Refused) as e:
            P.verify_any(bad, keys)
        assert e.value.words in (P.SEALED_BAD, P.NOT_PLUGIN, P.SEALED_ELSEWHERE), i
    with pytest.raises(P.Refused) as e:
        P.verify_any(env[:-20], keys)
    assert e.value.words == P.SEALED_BAD

def test_the_seal_never_stands_in_for_the_signature(keyed):

    P = keyed
    keys, pub = a_studio_key()
    for data, words in ((build(sign=False)[1], P.UNSIGNED), (build(mlkey=new_mldsa_key()[0])[1], P.BAD_SIG),
                        (build(after=lambda m: m.update(version="9.9"))[1], P.BAD_SIG), (b"not a zip", P.NOT_PLUGIN)):
        with pytest.raises(P.Refused) as e:
            P.verify_any(P.seal_package(pub, data), keys)
        assert e.value.words == words

def test_padding_sets_the_size_and_is_never_read(keyed):
    P = keyed
    keys, pub = a_studio_key()
    _m, data = build()
    small = P.seal_package(pub, data)
    big = P.seal_package(pub, data, size=700000)
    assert len(big) == 700000 and len(small) < 700000
    assert P.verify_any(big, keys)[1] == data
    capped = P.seal_package(pub, data, size=10 ** 9)
    assert len(capped) == S.PURPOSES["plugin"].max_len
    with pytest.raises(P.Refused) as e:
        P.verify_any(capped + b"\0", keys)
    assert e.value.words == P.TOO_BIG
    import base64
    k = next(iter(keys.values()))
    body = json.loads(S.open_studio("plugin", keys, small))
    assert set(body) == {"v", "id", "package", "pad"} and len(body["id"]) == 32 and base64.b64decode(body["package"]) == data
    for wrong in (dict(body, v=2), dict(body, id="x"), {k_: v for k_, v in body.items() if k_ != "package"},
                  dict(body, package="not base64!")):
        env = S.seal_studio("plugin", P._public_raw(k), json.dumps(wrong).encode())
        with pytest.raises(P.Refused) as e:
            P.verify_any(env, keys)
        assert e.value.words == P.NOT_PLUGIN

def test_a_plugin_key_is_read_back_exactly():
    import base64
    import plugin_install as P
    _keys, pub = a_studio_key()
    text = base64.urlsafe_b64encode(pub).rstrip(b"=").decode()
    assert P.public_from_text(f"  {text}\n") == pub
    assert len(text) == 130
    for bad in ("", text[:-1], text + "A", text.replace(text[0], "+", 1), "A" * 130):
        with pytest.raises(ValueError):
            P.public_from_text(bad)
    old = ec.generate_private_key(ec.SECP256R1())
    with pytest.raises(ValueError) as e:
        P.public_from_text(base64.urlsafe_b64encode(P._public_raw(old)).rstrip(b"=").decode())
    assert str(e.value) == P.OLD_PLUGIN_KEY
    with pytest.raises(sys.modules["sealed"].SealedError):
        P.seal_package(P._public_raw(old), b"PK")

def test_links_reach_private_network_hosts_never_this_machine():

    import calsend
    ok = calsend.not_this_machine
    for a in ("192.168.1.20", "10.0.0.5", "172.16.3.4", "203.0.113.9", "fd00::1"):
        assert ok(ipaddress.ip_address(a)), a
    for a in ("127.0.0.1", "::1", "169.254.169.254", "169.254.1.1", "fe80::1", "0.0.0.0"):
        assert not ok(ipaddress.ip_address(a)), a

def studio_public(A):
    import plugin_install as P
    con = A.connect()
    try:
        return P.public_from_text(P.plugin_key(con))
    finally:
        con.close()

def test_settings_shows_the_plugin_key_that_opens_what_is_sealed_to_it(keyed, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    r = c.get("/settings/plugins", environ_base=E)
    page = r.get_data(as_text=True)
    import plugin_install as P
    con = A.connect()
    text = P.plugin_key(con, create=False)
    keys = P.studio_keys(con)
    con.close()
    assert text and f'value="{text}"' in page and "plugin key" in page
    f = c.get("/settings/plugins/plugin-key.txt", environ_base=E)
    assert f.status_code == 200 and f.get_data(as_text=True).strip() == text
    assert "attachment" in f.headers["Content-Disposition"]
    _m, data = build()
    assert P.verify_any(P.seal_package(P.public_from_text(text), data), keys)[1] == data
    stranger = A.app.test_client()
    r = stranger.get("/settings/plugins/plugin-key.txt", environ_base=E)
    assert r.status_code == 302 and "/login" in r.headers["Location"]

def test_add_a_sealed_plugin_from_a_file(keyed, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    _m, data = build()
    _k, other = a_studio_key()
    add_file(A, c, keyed.seal_package(other, data))
    assert "sealed for another studio" in notice(c) and recorded(A) == []
    add_file(A, c, keyed.seal_package(studio_public(A), data, size=900000))
    assert "Added sample_tool 1.0.0." in notice(c)
    assert recorded(A) == ["plugin_package_sample_tool"]
    import plugin_install as P
    con = A.connect()
    try:
        assert P.stored(con)["sample_tool"]["package"] == data
    finally:
        con.close()

def test_a_package_sealed_las1_to_the_older_p256_key_still_opens(keyed, tmp_path, monkeypatch):

    import base64
    from cryptography.hazmat.primitives import serialization
    A, c = studio(tmp_path, monkeypatch)
    old = ec.generate_private_key(ec.SECP256R1())
    pem = old.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    con = A.connect()
    con.execute("INSERT INTO settings (key, value) VALUES ('site_inquiry_key', ?)", (pem,))
    con.commit()
    con.close()
    import plugin_install as P
    _m, data = build()
    body = json.dumps(dict(v=1, id="ab" * 16, package=base64.b64encode(data).decode(), pad="000")).encode()
    env = legacy_las1_seal(P._public_raw(old), body)
    assert env[:4] == b"LAS1"
    add_file(A, c, env)
    assert "Added sample_tool 1.0.0." in notice(c)
    assert len(studio_public(A)) == 97

def test_add_a_sealed_plugin_from_a_link_and_a_refused_one_keeps_the_code(keyed, tmp_path, monkeypatch):
    import calsend
    A, c = studio(tmp_path, monkeypatch)
    _m, data = build()
    _k, other = a_studio_key()
    good = keyed.seal_package(studio_public(A), data, size=600000)
    sealed_elsewhere = keyed.seal_package(other, data)
    changed = good[:-1] + bytes([good[-1] ^ 1])
    srv = _serve(tmp_path, {"/g/0123456789abcdef01234567.bin": good, "/g/aaaaaaaaaaaaaaaaaaaaaaaa.bin": sealed_elsewhere,
                            "/g/bbbbbbbbbbbbbbbbbbbbbbbb.bin": changed})
    monkeypatch.setattr(calsend, "CA_FILE", srv.cafile)
    try:
        def add(path, f):
            return c.post("/settings/plugins/add", data=dict(f, how="link", link=srv.url + path), environ_base=E)
        add("/g/aaaaaaaaaaaaaaaaaaaaaaaa.bin", dict(confirm(A), current="wrong password"))
        assert "Your current password, please." in notice(c) and srv.requests == []
        f = confirm(A)
        add("/g/aaaaaaaaaaaaaaaaaaaaaaaa.bin", f)
        assert "sealed for another studio" in notice(c)
        add("/g/bbbbbbbbbbbbbbbbbbbbbbbb.bin", f)
        assert "damaged or was changed after it was sealed" in notice(c)
        assert recorded(A) == [] and not (tmp_path / "plugins").exists()
        add("/g/0123456789abcdef01234567.bin", f)
        assert "Added sample_tool 1.0.0." in notice(c)
        assert recorded(A) == ["plugin_package_sample_tool"]
        con = A.connect()
        assert con.execute("SELECT action FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0] == \
            f"Added the plugin sample_tool 1.0.0, from {srv.url}/g/0123456789abcdef01234567.bin"
        con.close()
        assert [r["path"] for r in srv.requests][-1] == "/g/0123456789abcdef01234567.bin"
        assert all(set(r["headers"]) & {"authorization", "cookie"} == set() for r in srv.requests)
    finally:
        srv.close()

def test_a_plain_signed_package_from_a_link_still_works(keyed, tmp_path, monkeypatch):
    import calsend
    m, data = build(package="sample_tool.zip")
    srv = _serve(tmp_path, {"/p/manifest.json": json.dumps(m).encode(), "/p/sample_tool.zip": data})
    monkeypatch.setattr(calsend, "CA_FILE", srv.cafile)
    try:
        A, c = studio(tmp_path, monkeypatch)
        c.post("/settings/plugins/add", data=dict(confirm(A), how="link", link=srv.url + "/p/manifest.json"),
               environ_base=E)
        assert "Added sample_tool 1.0.0." in notice(c) and recorded(A) == ["plugin_package_sample_tool"]
    finally:
        srv.close()

def test_a_sealed_file_too_large_is_refused_before_it_is_opened(keyed, tmp_path, monkeypatch):
    A, c = studio(tmp_path, monkeypatch)
    import plugin_install as P
    S_ = sys.modules["sealed"]
    monkeypatch.setattr(S_, "PURPOSES", dict(S_.PURPOSES, plugin=S_.PURPOSES["plugin"]._replace(max_len=8000)))
    _m, data = build(sign="ed")
    add_file(A, c, P.seal_package(studio_public(A), data, size=7000) + b"\0" * 2000)
    assert "larger than a plugin can be" in notice(c) and recorded(A) == []
    add_file(A, c, io.BytesIO(b"x" * (P.MAX_PACKAGE + 10)).getvalue())
    assert "larger than a plugin can be" in notice(c) and recorded(A) == []

def test_adding_is_hidden_by_default_and_its_routes_refuse(keyed, tmp_path, monkeypatch):

    monkeypatch.delenv("CRM_PLUGIN_ADD", raising=False)
    A, c = studio(tmp_path, monkeypatch)
    page = c.get("/settings/plugins", environ_base=E).get_data(as_text=True)
    assert "Add from the link" not in page and "Add from the file" not in page and "plugin key" not in page
    assert 'id="add"' not in page and "Added plugins" not in page
    assert 'id="plg-gallery"' in page
    assert c.get("/settings/plugins/plugin-key.txt", environ_base=E).status_code == 404
    _m, data = build()
    add_file(A, c, data)
    assert "isn't turned on for this install" in notice(c) and recorded(A) == []
    assert not (tmp_path / "plugins").exists()

def test_adding_is_shown_with_the_switch(keyed, tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_PLUGIN_ADD", "1")
    A, c = studio(tmp_path, monkeypatch)
    page = c.get("/settings/plugins", environ_base=E).get_data(as_text=True)
    assert "Add from the link" in page and "Add from the file" in page and "plugin key" in page
    assert c.get("/settings/plugins/plugin-key.txt", environ_base=E).status_code == 200

def test_adding_stays_shown_once_a_plugin_was_added(keyed, tmp_path, monkeypatch):

    monkeypatch.setenv("CRM_PLUGIN_ADD", "1")
    A, c = studio(tmp_path, monkeypatch)
    _m, data = build()
    add_file(A, c, data)
    assert recorded(A) == ["plugin_package_sample_tool"]
    monkeypatch.delenv("CRM_PLUGIN_ADD")
    A, c = studio(tmp_path, monkeypatch)
    page = c.get("/settings/plugins", environ_base=E).get_data(as_text=True)
    assert "Added plugins" in page and 'id="added-sample_tool"' in page and "Remove sample_tool" in page
    assert "Add from the link" in page and "plugin key" in page
    add_file(A, c, build(version="1.1.0")[1])
    assert "Updated sample_tool to 1.1.0." in notice(c)

