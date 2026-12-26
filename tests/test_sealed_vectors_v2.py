import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from latens_arca import asset

from latens_arca import signata as S
from helpers_tools import need_tool

ROOT = Path(__file__).resolve().parent.parent
VFILE = ROOT / "tests" / "vectors" / "sealed-v2.json"
PFILE = ROOT / "tests" / "vectors" / "sealed-v2-plugin.json"
RFILE = ROOT / "tests" / "vectors" / "sealed-v2-reply.json"
OFILE = ROOT / "tests" / "vectors" / "sealed-v2-order.json"
V = json.loads(VFILE.read_text())
VP = json.loads(PFILE.read_text())
VR = json.loads(RFILE.read_text())
VO = json.loads(OFILE.read_text())
VU = json.loads((ROOT / "tests" / "vectors" / "sealed-v2-upload.json").read_text())
K = V["keys"]

VECTORS_SHA256 = "d6399c7293b361bbb1bce906a57ca548fc1eea3c3d960414b22f74f68683fb95"
PLUGIN_VECTORS_SHA256 = "864c94718dbb3a0d41c44ba2740c55fddf7c9ce2a8bdceac83db17f69d90f875"
REPLY_VECTORS_SHA256 = "6ae19b7c51a38a939d96b5e7c9f22ae9ef35c22823436fb66916180340382673"
ORDER_VECTORS_SHA256 = "87115381602d6f46fda9dd6da7df57cf7713ef6159986b71652da160b9280d79"
GID = "g-Gal_xyz-123ABCDEFGHIJKL"

def priv(name):
    return ec.derive_private_key(int(K[name + "_private_hex"], 16), ec.SECP384R1())

def gk(name):
    return bytes.fromhex(K[name]) if name else None

def fixed(monkeypatch, nonce_hex):
    monkeypatch.setattr(S, "_nonce", lambda: bytes.fromhex(nonce_hex))
    monkeypatch.setattr(S, "_ephemeral", lambda: priv("eph"))

def rule_env(r):
    pre = bytes.fromhex(r["prefix_hex"])
    return pre + bytes.fromhex(r["fill_byte"]) * (r["total_len"] - len(pre))

def code(fn):
    try:
        fn()
        return ""
    except S.SealedError as e:
        return e.code

def seal_v(v):
    p = S.PURPOSES[v["purpose"]]
    pt = bytes(i % 251 for i in range(v["plaintext_rule"]["len"])) if "plaintext_rule" in v else bytes.fromhex(v["plaintext_hex"])
    if p.mode == 1:
        env = S.seal_link(v["purpose"], v["gid"], gk(v["link_key"]), pt)
    elif p.mode == 2:
        env = S.seal_studio(v["purpose"], bytes.fromhex(K[v["recipient"] + "_public_hex"]), pt)
    else:
        env = S.seal_studio(v["purpose"], bytes.fromhex(K[v["recipient"] + "_public_hex"]), pt, gid=v["gid"],
                            link_key=gk(v["link_key"]))
    return env, pt

def open_x(env, x):
    p = S.PURPOSES[x["purpose"]]
    if p.mode == 1:
        return lambda: S.open_link(x["purpose"], x["gid"], gk(x["link_key"]), env)
    k = priv(x["recipient"])
    km = {S.kid_of(bytes.fromhex(K[x["recipient"] + "_public_hex"])): k}
    if p.mode == 2:
        return lambda: S.open_studio(x["purpose"], km, env)
    return lambda: S.open_studio(x["purpose"], km, env, gid=x["gid"], link_key=gk(x["link_key"]))

def test_vectors_files_are_pinned():
    assert hashlib.sha256(VFILE.read_bytes()).hexdigest() == VECTORS_SHA256
    assert hashlib.sha256(PFILE.read_bytes()).hexdigest() == PLUGIN_VECTORS_SHA256
    assert hashlib.sha256(RFILE.read_bytes()).hexdigest() == REPLY_VECTORS_SHA256
    assert hashlib.sha256(OFILE.read_bytes()).hexdigest() == ORDER_VECTORS_SHA256
    assert VR["keys"] == K and VR["label_hex"] == V["label_hex"]
    assert V["format"] == VP["format"] == VR["format"] == "LAS2" and bytes.fromhex(V["label_hex"]) == S.LABEL
    assert len(bytes.fromhex(K["recipient_public_hex"])) == 97 and S.MAGIC == b"LAS2"
    assert K["kid_hex"] == hashlib.sha384(bytes.fromhex(K["recipient_public_hex"])).hexdigest()[:16]

def test_purpose_table():
    t = {k: dict(code=p.code, mode=p.mode, max=p.max_len, kinds=p.kinds) for k, p in S.PURPOSES.items()}
    assert t == {**V["purposes"], **VP["purposes"], **VR["purposes"], **VO["purposes"], **VU["purposes"]}
    assert list(t) == list(V["purposes"])[:4] + list(VP["purposes"]) + list(V["purposes"])[4:] + list(VR["purposes"]) \
        + list(VO["purposes"]) + list(VU["purposes"])

@pytest.mark.parametrize("v", V["valid"] + VP["valid"] + VR["valid"] + VO["valid"], ids=lambda v: v["name"])
def test_valid_python(v, monkeypatch):
    fixed(monkeypatch, v["nonce_hex"])
    env, pt = seal_v(v)
    if "envelope_hex" in v:
        assert env.hex() == v["envelope_hex"]
        assert S.encode(env) == v["envelope_b64u"] and S.decode(v["envelope_b64u"], v["purpose"]) == env
    else:
        assert len(env) == v["envelope_len"] == S.PURPOSES[v["purpose"]].max_len
        assert hashlib.sha256(env).hexdigest() == v["envelope_sha256"]
    assert env[:4] == b"LAS2"
    p = S.PURPOSES[v["purpose"]]
    kid = None if p.mode == 1 else bytes.fromhex(K["kid_hex"])
    S.check(env, v["purpose"], v["gid"], kid)
    S.host_check(env, v["purpose"], v["gid"], kid)
    assert open_x(env, dict(purpose=v["purpose"], gid=v["gid"], link_key=v["link_key"], recipient=v["recipient"]))() == pt
    assert S._key(bytes.fromhex(v["ikm_hex"]), bytes.fromhex(v["salt_hex"]),
                  bytes.fromhex(v["info_hex"])[len(S.LABEL):], hashes.SHA384).hex() == v["key_hex"]
    assert env[:len(bytes.fromhex(v["aad_hex"]))].hex() == v["aad_hex"]

@pytest.mark.parametrize("v", V["invalid"] + VR["invalid"], ids=lambda v: v["name"])
def test_invalid_python(v):
    env = rule_env(v["envelope_rule"]) if "envelope_rule" in v else bytes.fromhex(v["envelope_hex"])
    x = v["expect"]
    kid = bytes.fromhex(x["kid_hex"]) if x["kid_hex"] else None
    assert code(lambda: S.check(env, x["purpose"], x["gid"], kid)) == v["check"]
    assert code(lambda: S.host_check(env, x["purpose"], x["gid"], kid)) == v["host"]
    assert code(open_x(env, x)) == v["open"]
    assert v["open"]

@pytest.mark.parametrize("v", VP["invalid"] + VO["invalid"], ids=lambda v: v["name"])
def test_invalid_plugin_python(v):
    env = rule_env(v["envelope_rule"]) if "envelope_rule" in v else bytes.fromhex(v["envelope_hex"])
    assert code(lambda: S.check(env, v["purpose"], "")) == v["check"]
    assert code(open_x(env, dict(purpose=v["purpose"], gid="", link_key=None, recipient=v["recipient"]))) == v["open"]

@pytest.mark.parametrize("t", V["transport"] + VR["transport"], ids=lambda t: t["name"])
def test_transport_python(t):
    d = t["d_rule"]["char"] * t["d_rule"]["len"] if "d_rule" in t else t["d"]
    assert code(lambda: S.decode(d, t["purpose"])) == t["error"]

def test_close_is_las2_in_every_library():

    assert V["purposes"]["close"] == {"code": 6, "mode": 1, "max": 1024, "kinds": "g"}
    assert any(v["purpose"] == "close" for v in V["valid"])
    assert sum(1 for v in V["invalid"] if v["expect"]["purpose"] == "close") >= 8
    v1 = json.loads((ROOT / "tests" / "vectors" / "sealed-v1.json").read_text())
    assert "close" not in v1["purposes"] and not (ROOT / "tests" / "vectors" / "sealed-v1-close.json").exists()

def test_downgrade_cases_are_in_the_file():
    names = {v["name"] for v in V["invalid"]}
    assert {"las1-inquiry-relabeled-las2-long", "las1-print-order-relabeled-las2", "las1-picks-relabeled-las2",
            "las1-inquiry-opened-with-the-p384-key", "las2-inquiry-relabeled-las1"} <= names
    assert all(v["open"] for v in V["invalid"] if v["name"].startswith(("las1-", "las2-")))

def test_no_code_path_seals_p256():

    k256 = ec.generate_private_key(ec.SECP256R1())
    from cryptography.hazmat.primitives import serialization as se
    raw = k256.public_key().public_bytes(se.Encoding.X962, se.PublicFormat.UncompressedPoint)
    for purpose, kw in (("inquiry", {}), ("plugin", {}), ("print-order", dict(gid=GID, link_key=bytes(32)))):
        assert code(lambda: S.seal_studio(purpose, raw, b"x", **kw)) == "E_KEY", purpose
    for purpose in ("picks", "draft", "close"):
        assert S.seal_link(purpose, GID, bytes(32), b"x")[:4] == b"LAS2"
    assert isinstance(S._ephemeral().curve, ec.SECP384R1)
    for f in (S.__file__, "studiokey.py", "plugin_install.py", "printorders.py", "plugins/print_core.py",
              "plugins/studio_page.py", "plugins/gallery.py"):
        src = (ROOT / f).read_text()
        hits = [m.start() for m in re.finditer(r"SECP256R1|P-256\"", src)]
        if f == S.__file__:
            row = src[src.rfind("\n", 0, hits[0]) + 1:hits[0]]
            assert len(hits) == 1 and row.strip().startswith("1: Version(MAGIC1,"), f
            assert S.SEALS == 2 and S.VERSIONS[1].curve is ec.SECP256R1 and S.VERSIONS[S.SEALS].curve is ec.SECP384R1
        else:
            assert not hits, f
    js = asset("sealed.js").decode()
    assert js.count('"P-256"') == 1 and "const SEALS = VERSIONS[2];" in js

def test_p256_studio_key_still_opens_las1_but_not_las2():

    v1 = json.loads((ROOT / "tests" / "vectors" / "sealed-v1.json").read_text())
    k1 = ec.derive_private_key(int(v1["keys"]["recipient_private_hex"], 16), ec.SECP256R1())
    km = {bytes.fromhex(v1["keys"]["kid_hex"]): k1, bytes.fromhex(K["kid_hex"]): priv("recipient")}
    old = {e["name"]: bytes.fromhex(e["envelope_hex"]) for e in v1["valid"] if "envelope_hex" in e}
    assert S.open_studio("inquiry", km, old["inquiry-typical"]) == b'{"v":1,"name":"Ada"}'
    new = S.seal_studio("inquiry", bytes.fromhex(K["recipient_public_hex"]), b'{"v":1}')
    assert S.open_studio("inquiry", km, new) == b'{"v":1}'

    assert code(lambda: S.open_studio("inquiry", {bytes.fromhex(K["kid_hex"]): k1}, new)) == "E_KID"
    assert code(lambda: S.open_studio("inquiry", {bytes.fromhex(v1["keys"]["kid_hex"]): priv("recipient")},
                                      old["inquiry-typical"])) == "E_KID"

def _run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])

def test_vectors_javascript():
    res = _run([need_tool("node"), "tests/sealed_vectors.mjs", str(VFILE)])
    assert res["fail"] == [] and res["pass"] > 150
    assert res["purposes"] == {**V["purposes"], **VR["purposes"], **VU["purposes"]}
    res = _run([need_tool("node"), "tests/sealed_vectors.mjs", str(RFILE)])
    assert res["fail"] == [] and res["pass"] >= 30

def test_vectors_php():
    res = _run([need_tool("php"), "tests/sealed_vectors.php", str(VFILE)])
    assert res["fail"] == [] and res["pass"] > 150
    res = _run([need_tool("php"), "tests/sealed_vectors.php", str(RFILE)])
    assert res["fail"] == [] and res["pass"] >= 60 and res["purposes"] == {**V["purposes"], **VR["purposes"], **VU["purposes"]}

def cross_job():
    g = bytes.fromhex(K["link_key_hex"])
    rpk = bytes.fromhex(K["recipient_public_hex"])
    v1 = json.loads((ROOT / "tests" / "vectors" / "sealed-v1.json").read_text())
    picks = json.dumps({"v": 1, "at": "2026-11-16T12:00:00.000Z", "picks": [{"i": 0, "name": "a.jpg", "r": True,
                                                                              "note": "café"}]}).encode()
    py_env = S.seal_link("draft", GID, g, picks)
    old_draft = next(bytes.fromhex(e["envelope_hex"]) for e in v1["valid"] if e["name"] == "draft-typical")
    job = {"seal": [dict(purpose="picks", gid=GID, link_key_hex=g.hex(), plaintext_hex=picks.hex()),
                    dict(purpose="inquiry", gid="", recipient_public_hex=rpk.hex(), plaintext_hex=b'{"v":1,"name":"Bo"}'.hex()),
                    dict(purpose="print-order", gid=GID, link_key_hex=g.hex(), recipient_public_hex=rpk.hex(),
                         plaintext_hex=b'{"v":1,"oid":"x"}'.hex())],
           "refuse": [dict(purpose="inquiry", gid="", recipient_public_hex=v1["keys"]["recipient_public_hex"],
                           plaintext_hex="7b7d")],
           "open": [dict(purpose="draft", gid=GID, link_key_hex=g.hex(), envelope_hex=py_env.hex()),
                    dict(purpose="picks", gid=GID, link_key_hex=g.hex(), envelope_hex=py_env.hex()),
                    dict(purpose="draft", gid="g-gal123456789ABCDEFGHIJK", link_key_hex=bytes(range(32)).hex(),
                         envelope_hex=old_draft.hex())]}
    return job, picks, g

def check_cross(res, picks, g):
    km = {bytes.fromhex(K["kid_hex"]): priv("recipient")}
    js_picks, js_inq, js_order = (bytes.fromhex(h) for h in res["sealed"])
    assert all(e[:4] == b"LAS2" for e in (js_picks, js_inq, js_order))
    assert S.open_link("picks", GID, g, js_picks) == picks
    assert S.open_studio("inquiry", km, js_inq) == b'{"v":1,"name":"Bo"}'
    assert S.open_studio("print-order", km, js_order, gid=GID, link_key=g) == b'{"v":1,"oid":"x"}'
    assert res["opened"][:2] == [picks.hex(), "E_PURPOSE"]
    assert res["opened"][2] == b'{"v":1,"at":"2026-11-16T12:00:00.000Z","picks":[]}'.hex()
    assert res["refused"] == ["E_KEY"]
    for env in (js_picks, js_inq, js_order):
        S.host_check(env, {1: "picks", 3: "inquiry", 4: "print-order"}[env[5]], "" if env[4] == 2 else GID,
                     None if env[4] == 1 else bytes.fromhex(K["kid_hex"]))

def test_fresh_seals_cross_between_javascript_and_python(tmp_path):
    job, picks, g = cross_job()
    (tmp_path / "job.json").write_text(json.dumps(job))
    res = _run([need_tool("node"), "tests/sealed_vectors.mjs", "cross", str(tmp_path / "job.json")])
    check_cross(res, picks, g)
    again = _run([need_tool("node"), "tests/sealed_vectors.mjs", "cross", str(tmp_path / "job.json")])
    assert again["sealed"][0] != res["sealed"][0] and again["sealed"][1][30:250] != res["sealed"][1][30:250]

