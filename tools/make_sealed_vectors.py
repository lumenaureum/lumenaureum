import argparse
import hashlib
import json
import sys
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import sealed as S

GID = "g-gal123456789ABCDEFGHIJK"
OTHER_GID = "g-gal987654321ABCDEFGHIJK"
SESSION_ID = "s-gal123456789ABCDEFGHIJK"
SHARED_PURPOSES = ("picks", "draft", "inquiry", "print-order", "close")
NONCE = bytes.fromhex("a0a1a2a3a4a5a6a7a8a9aaab")
PICKS_PT = b'{"v":1,"at":"2026-11-16T12:00:00.000Z","picks":[]}'
HS = S.header_len(2, S.STUDIO, 0)
V1 = json.loads((REPO / "tests" / "vectors" / "sealed-v1.json").read_text())

N384 = 0xffffffffffffffffffffffffffffffffffffffffffffffffc7634d81f4372ddf581a0db248b0a77aecec196accc52973

def scalar(label):

    d = int.from_bytes(hashlib.sha384(label.encode()).digest(), "big") % (N384 - 1) + 1
    return d.to_bytes(48, "big")

def priv_of(d):
    return ec.derive_private_key(int.from_bytes(d, "big"), ec.SECP384R1())

def pub_of(k):
    return k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

GK = bytes(range(32))
OTHER_GK = hashlib.sha256(b"lumen-aureum sealed v2 test other gallery").digest()
R_D = scalar("lumen-aureum sealed v2 test recipient")
O_D = scalar("lumen-aureum sealed v2 test other recipient")
E_D = scalar("lumen-aureum sealed v2 test ephemeral")
R, O, EPH = priv_of(R_D), priv_of(O_D), priv_of(E_D)
RPK, OPK, EPK = pub_of(R), pub_of(O), pub_of(EPH)
KEYS = dict(link_key_hex=GK.hex(), other_link_key_hex=OTHER_GK.hex(),
            recipient_private_hex=R_D.hex(), recipient_public_hex=RPK.hex(), kid_hex=S.kid_of(RPK).hex(),
            other_recipient_private_hex=O_D.hex(), other_recipient_public_hex=OPK.hex(),
            eph_private_hex=E_D.hex(), eph_public_hex=EPK.hex())
GKS = {"link_key_hex": GK, "other_link_key_hex": OTHER_GK, None: None}
RECIPIENTS = {"recipient": R, "other_recipient": O}

def fixed(nonce=NONCE):
    S._nonce = lambda: nonce
    S._ephemeral = lambda: EPH

def rule_pt(n):
    return bytes(i % 251 for i in range(n))

def seal(purpose, gid, pt, gk="link_key_hex", nonce=NONCE):
    fixed(nonce)
    p = S.PURPOSES[purpose]
    if p.mode == 1:
        return S.seal_link(purpose, gid, GKS[gk], pt)
    if p.mode == 2:
        return S.seal_studio(purpose, RPK, pt)
    return S.seal_studio(purpose, RPK, pt, gid=gid, link_key=GKS[gk])

def answer(fn):
    try:
        fn()
        return ""
    except S.SealedError as e:
        return e.code

def open_with(env, ex):
    p = S.PURPOSES[ex["purpose"]]
    gk = GKS[ex["link_key"]]
    if p.mode == 1:
        return lambda: S.open_link(ex["purpose"], ex["gid"], gk, env)
    priv = RECIPIENTS[ex["recipient"]]
    km = {S.kid_of(pub_of(priv)): priv}
    if p.mode == 2:
        return lambda: S.open_studio(ex["purpose"], km, env)
    return lambda: S.open_studio(ex["purpose"], km, env, gid=ex["gid"], link_key=gk)

def valid_entry(name, purpose, gid, pt, *, by_rule=False, nonce=NONCE):
    p = S.PURPOSES[purpose]
    env = seal(purpose, gid, pt, nonce=nonce)
    g = gid.encode()
    binding = S.MAGIC + bytes([p.mode, p.code, len(g)]) + g
    salt = b"" if p.mode == 1 else EPK + RPK
    ikm = GK if p.mode == 1 else EPH.exchange(ec.ECDH(), R.public_key()) + (GK if p.mode == 3 else b"")
    head = binding if p.mode == 1 else binding + S.kid_of(RPK) + EPK
    key = S._key(ikm, salt, binding, hashes.SHA384)
    e = dict(name=name, purpose=purpose, gid=gid, link_key="link_key_hex" if p.mode != 2 else None,
             recipient=None if p.mode == 1 else "recipient", eph=None if p.mode == 1 else "eph",
             nonce_hex=nonce.hex(), info_hex=(S.LABEL + binding).hex(), salt_hex=salt.hex(), ikm_hex=ikm.hex(),
             key_hex=key.hex(), aad_hex=head.hex())
    if by_rule:
        assert pt == rule_pt(len(pt)) and len(env) == p.max_len, (name, len(env))
        e.update(plaintext_rule=dict(rule="byte i is i mod 251", len=len(pt)), envelope_len=len(env),
                 envelope_sha256=hashlib.sha256(env).hexdigest())
    else:
        e.update(plaintext_hex=pt.hex(), envelope_hex=env.hex(), envelope_b64u=S.encode(env))
    kid = S.kid_of(RPK) if p.mode != 1 else None
    S.check(env, purpose, gid, kid)
    S.host_check(env, purpose, gid, kid)
    assert open_with(env, dict(purpose=purpose, gid=gid, link_key="link_key_hex", recipient="recipient"))() == pt
    return e, env

def plugin_vectors(out):

    pt = (b'{"v":1,"id":"0123456789abcdef0123456789abcdef","package":"UEsFBgAAAAAAAAAAAAAAAAAAAAAAAA==",'
          b'"pad":"0000000000000000"}')
    e, env = valid_entry("plugin-typical", "plugin", "", pt)
    p = S.PURPOSES["plugin"]
    invalid = []

    def bad(name, env_, purpose, recipient, check, open_, rule=None):
        e_ = dict(name=name, purpose=purpose, recipient=recipient)
        if rule:
            e_["envelope_rule"] = rule
            env_ = bytes.fromhex(rule["prefix_hex"]) + bytes.fromhex(rule["fill_byte"]) * (
                rule["total_len"] - len(rule["prefix_hex"]) // 2)
        else:
            e_["envelope_hex"] = env_.hex()
        got_c = answer(lambda: S.check(env_, purpose, ""))
        got_o = answer(open_with(env_, dict(purpose=purpose, gid="", link_key=None, recipient=recipient)))
        assert (got_c, got_o) == (check, open_), (name, got_c, got_o)
        e_.update(check=check, open=open_)
        invalid.append(e_)
    bad("plugin-other-studio", env, "plugin", "other_recipient", "", "E_KID")
    bad("plugin-last-tag-byte-changed", env[:-1] + bytes([env[-1] ^ 1]), "plugin", "recipient", "", "E_AUTH")
    bad("plugin-first-ciphertext-byte-changed", env[:HS + 12] + bytes([env[HS + 12] ^ 1]) + env[HS + 13:], "plugin",
        "recipient", "",
        "E_AUTH")
    bad("plugin-opened-as-inquiry", env, "inquiry", "recipient", "E_PURPOSE", "E_PURPOSE")
    inq = seal("inquiry", "", b'{"v":1,"name":"Ada"}')
    bad("inquiry-opened-as-plugin", inq, "plugin", "recipient", "E_PURPOSE", "E_PURPOSE")
    bad("plugin-limit-plus-one", None, "plugin", "recipient", "E_LONG", "E_LONG",
        rule=dict(prefix_hex=env[:HS].hex(), fill_byte="00", total_len=p.max_len + 1))
    old = json.loads((REPO / "tests" / "vectors" / "sealed-v1-plugin.json").read_text())["valid"][0]["envelope_hex"]
    bad("plugin-las1-opened-with-the-p384-key", bytes.fromhex(old), "plugin", "recipient", "", "E_KID")
    doc = {
        "format": "LAS2",
        "notes": ("Purpose 05 (plugin) in LAS2, beside sealed-v2.json, whose keys it uses by name. Opened by the app "
                  "alone; the browser and web host libraries refuse the purpose."),
        "purposes": {"plugin": dict(code=p.code, mode=p.mode, max=p.max_len, kinds=p.kinds)},
        "valid": [e],
        "invalid": invalid,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1, ensure_ascii=True) + "\n")
    print(out, hashlib.sha256(out.read_bytes()).hexdigest(), 1, len(invalid))

SESSION_LINK = "s-ses123456789ABCDEFGHIJK"
OTHER_SESSION = "s-ses987654321ABCDEFGHIJK"
REPLY_PT = (b'{"v":2,"item":"0123456789abcdef0123456789abcdef","at":"2026-12-10T12:00:00.000Z",'
            b'"name":"Ada Sample"}')
RECEIPT_PT = (b'{"v":1,"for":"' + b"ab" * 32 + b'","from":"192.0.2.10","fwd":"","at":1797000000}')

def reply_vectors(out):

    names = ("reply", "receipt")
    valid, envs = [], {}

    def v(name, *a, **kw):
        e, env = valid_entry(name, *a, **kw)
        valid.append(e)
        envs[name] = env
    v("reply-typical", "reply", SESSION_LINK, REPLY_PT)
    v("reply-utf8", "reply", SESSION_LINK, json.dumps({"v": 2, "name": "Zo\u00eb \u00c5ngstr\u00f6m"},
                                                      ensure_ascii=False).encode())
    v("reply-largest", "reply", SESSION_LINK, rule_pt(16384 - (HS + len(SESSION_LINK)) - 12 - 16), by_rule=True)
    v("receipt-typical", "receipt", "", RECEIPT_PT)
    v("receipt-largest", "receipt", "", rule_pt(2048 - HS - 12 - 16), by_rule=True)
    reply, rec = envs["reply-typical"], envs["receipt-typical"]
    kid = S.kid_of(RPK).hex()
    HR = HS + len(SESSION_LINK)
    invalid = []

    def X(purpose="reply", gid=SESSION_LINK, kid_hex=None, gk="link_key_hex", recipient="recipient"):
        if S.PURPOSES[purpose].mode == 2:
            gk, gid = None, ""
        return dict(purpose=purpose, gid=gid, kid_hex=kid_hex, link_key=gk, recipient=recipient)

    def flip(b, i):
        b = bytearray(b)
        b[i] ^= 1
        return bytes(b)

    def bad(name, env, expect, check, open_, rule=None):
        e = dict(name=name)
        if rule:
            e["envelope_rule"] = rule
            env = bytes.fromhex(rule["prefix_hex"]) + bytes.fromhex(rule["fill_byte"]) * (
                rule["total_len"] - len(rule["prefix_hex"]) // 2)
        else:
            e["envelope_hex"] = env.hex()
        kidb = bytes.fromhex(expect["kid_hex"]) if expect["kid_hex"] else None
        got_c = answer(lambda: S.check(env, expect["purpose"], expect["gid"], kidb))
        got_h = answer(lambda: S.host_check(env, expect["purpose"], expect["gid"], kidb))
        got_o = answer(open_with(env, expect))
        assert (got_c, got_o) == (check, open_), (name, got_c, got_o)
        e.update(expect=expect, check=got_c, host=got_h, open=got_o)
        invalid.append(e)
    bad("reply-for-another-session", reply, X(gid=OTHER_SESSION), "E_SCOPE", "E_SCOPE")
    bad("reply-link-id-rewritten", reply[:7] + OTHER_SESSION.encode() + reply[7 + len(SESSION_LINK):],
        X(gid=OTHER_SESSION), "", "E_AUTH")
    bad("reply-for-a-gallery-link", reply[:7] + GID.encode() + reply[7 + len(GID):], X(gid=GID), "E_KIND", "E_KIND")
    bad("reply-wrong-link-key", reply, X(gk="other_link_key_hex"), "", "E_AUTH")
    bad("reply-other-studio", reply, X(recipient="other_recipient"), "", "E_KID")
    bad("reply-other-kid-expected", reply, X(kid_hex=S.kid_of(OPK).hex(), recipient="other_recipient"), "E_KID", "E_KID")
    bad("reply-last-tag-byte-changed", flip(reply, len(reply) - 1), X(), "", "E_AUTH")
    bad("reply-first-ciphertext-byte-changed", flip(reply, HR + 12), X(), "", "E_AUTH")
    order = seal("print-order", GID, b'{"v":1,"oid":"0123456789abcdef0123456789abcdef"}')
    bad("print-order-checked-as-reply", order, X(gid=GID), "E_PURPOSE", "E_PURPOSE")
    bad("reply-limit-plus-one", None, X(), "E_LONG", "E_LONG",
        rule=dict(prefix_hex=reply[:HR].hex(), fill_byte="00", total_len=S.PURPOSES["reply"].max_len + 1))
    bad("receipt-other-studio", rec, X("receipt", recipient="other_recipient"), "", "E_KID")
    bad("receipt-last-tag-byte-changed", flip(rec, len(rec) - 1), X("receipt"), "", "E_AUTH")
    inq = seal("inquiry", "", b'{"v":1,"name":"Ada"}')
    bad("inquiry-checked-as-receipt", inq, X("receipt"), "E_PURPOSE", "E_PURPOSE")
    bad("receipt-relabeled-as-inquiry", inq[:5] + bytes([S.PURPOSES["receipt"].code]) + inq[6:], X("receipt"), "",
        "E_AUTH")
    bad("receipt-limit-plus-one", None, X("receipt"), "E_LONG", "E_LONG",
        rule=dict(prefix_hex=rec[:HS].hex(), fill_byte="00", total_len=S.PURPOSES["receipt"].max_len + 1))
    transport = []
    for pname in names:
        lim = S.encoded_limit(S.PURPOSES[pname].max_len)
        for tname, n, err in ((f"{pname}-one-character-too-long", lim + 1, "E_LONG"), (f"{pname}-at-the-limit", lim, "")):
            d = "A" * n
            assert answer(lambda: S.decode(d, pname)) == err
            e = dict(name=tname, purpose=pname, d_rule=dict(char="A", len=n), error=err)
            if not err:
                raw = S.decode(d, pname)
                e.update(bytes_len=len(raw), bytes_sha256=hashlib.sha256(raw).hexdigest())
            transport.append(e)
    doc = {
        "format": "LAS2",
        "label_hex": S.LABEL.hex(),
        "notes": ("Purposes 07 (reply: a client's reply on a session link, s-) and 08 (receipt: what a host script "
                  "noted on taking in a reply, sealed by that script) in LAS2, beside sealed-v2.json, whose keys they "
                  "use by name and whose notes apply."),
        "purposes": {k: dict(code=p.code, mode=p.mode, max=p.max_len, kinds=p.kinds) for k, p in S.PURPOSES.items()
                     if k in names},
        "kinds": S.KINDS,
        "link_len": S.LINK_LEN,
        "keys": KEYS,
        "valid": valid,
        "invalid": invalid,
        "transport": transport,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1, ensure_ascii=True) + "\n")
    print(out, hashlib.sha256(out.read_bytes()).hexdigest(), len(valid), len(invalid), len(transport))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--plugin", action="store_true", help="the vectors of purpose 05 (plugin) instead")
    ap.add_argument("--reply", action="store_true", help="the vectors of purposes 07 (reply) and 08 (receipt) instead")
    a = ap.parse_args()
    if a.reply:
        reply_vectors(Path(a.out or REPO / "tests" / "vectors" / "sealed-v2-reply.json"))
        return
    if a.plugin:
        plugin_vectors(Path(a.out or REPO / "tests" / "vectors" / "sealed-v2-plugin.json"))
        return
    out = Path(a.out or REPO / "tests" / "vectors" / "sealed-v2.json")

    valid, envs = [], {}

    def v(name, *a, **kw):
        e, env = valid_entry(name, *a, **kw)
        valid.append(e)
        envs[name] = env

    v("picks-min", "picks", GID, b"{}")
    v("picks-typical", "picks", GID, PICKS_PT)
    v("draft-typical", "draft", GID, PICKS_PT)
    v("picks-id-dash-underscore", "picks", "g--_" + "x" * 17 + "-_Z0", b'{"v":1,"at":"2026-11-16T12:00:00.000Z","picks":[{"i":0}]}')
    v("picks-largest", "picks", GID, rule_pt(262144 - (7 + len(GID)) - 12 - 16), by_rule=True)
    v("inquiry-typical", "inquiry", "", b'{"v":1,"name":"Ada"}')
    v("inquiry-utf8", "inquiry", "", json.dumps({"v": 1, "name": "Zoë Ångström", "message":
                                                  "Café — 日本 \U0001F4F7"}, ensure_ascii=False).encode())
    v("inquiry-largest", "inquiry", "", rule_pt(16384 - HS - 12 - 16), by_rule=True)
    v("print-order-typical", "print-order", GID, b'{"v":1,"oid":"0123456789abcdef0123456789abcdef"}')
    v("print-order-largest", "print-order", GID, rule_pt(65536 - (HS + len(GID)) - 12 - 16), by_rule=True)

    v("close-typical", "close", GID, b'{"v":1,"id":"0123456789abcdef0123456789abcdef","at":"2026-12-02T12:00:00.000Z",'
                                     b'"gen":"0123456789abcdef"}')
    assert len(valid[3]["gid"]) == 25 and all(len(e["gid"]) in (0, 25) for e in valid)

    picks, inq, order, pmin = envs["picks-typical"], envs["inquiry-typical"], envs["print-order-typical"], envs["picks-min"]
    kid = S.kid_of(RPK).hex()

    def X(env=None, purpose="picks", gid=GID, kid_hex=None, gk="link_key_hex", recipient=None):
        if S.PURPOSES[purpose].mode != 1 and recipient is None:
            recipient = "recipient"
        if S.PURPOSES[purpose].mode == 2:
            gk = None
            gid = "" if gid == GID else gid
        return dict(purpose=purpose, gid=gid, kid_hex=kid_hex, link_key=gk, recipient=recipient)

    def change(b, i, val):
        b = bytearray(b)
        b[i] = val
        return bytes(b)

    def flip(b, i, bit=0x01):
        return change(b, i, b[i] ^ bit)

    invalid = []

    def bad(name, env, expect, check, open_, rule=None):
        e = dict(name=name)
        if rule:
            e["envelope_rule"] = rule
            env = bytes.fromhex(rule["prefix_hex"]) + bytes.fromhex(rule["fill_byte"]) * (rule["total_len"] - len(rule["prefix_hex"]) // 2)
        else:
            e["envelope_hex"] = env.hex()
        kidb = bytes.fromhex(expect["kid_hex"]) if expect["kid_hex"] else None
        got_c = answer(lambda: S.check(env, expect["purpose"], expect["gid"], kidb))
        got_h = answer(lambda: S.host_check(env, expect["purpose"], expect["gid"], kidb))
        got_o = answer(open_with(env, expect))
        assert (got_c, got_o) == (check, open_), (name, got_c, got_o)
        assert open_ and (check or open_ in ("E_AUTH", "E_KID", "E_POINT")), name
        e.update(expect=expect, check=got_c, host=got_h, open=got_o)
        invalid.append(e)

    H1 = 7 + len(GID)
    Hm = 7 + len(GID)

    bad("empty", b"", X(), "E_SHORT", "E_SHORT")
    bad("three-bytes", b"LAS", X(), "E_SHORT", "E_SHORT")
    bad("six-bytes", picks[:6], X(), "E_SHORT", "E_SHORT")
    bad("cut-in-gallery-id", picks[:10], X(), "E_SHORT", "E_SHORT")
    bad("cut-in-kid", inq[:10], X(purpose="inquiry", kid_hex=kid), "E_SHORT", "E_SHORT")
    bad("cut-in-epk", inq[:40], X(purpose="inquiry", kid_hex=kid), "E_SHORT", "E_SHORT")
    bad("cut-in-nonce", picks[:H1 + 6], X(), "E_SHORT", "E_SHORT")
    bad("tag-one-byte-short", pmin[:Hm + 12 + 15], X(), "E_SHORT", "E_SHORT")
    bad("no-plaintext-byte", pmin[:Hm + 12 + 16], X(), "E_SHORT", "E_SHORT")

    old_picks = bytes.fromhex("4c414b31") + NONCE + bytes(range(64))
    old_inq = bytes.fromhex("4c415131") + EPK + NONCE + bytes(range(64))
    bad("legacy-picks-envelope", old_picks, X(), "E_MAGIC", "E_MAGIC")
    bad("legacy-inquiry-envelope", old_inq, X(purpose="inquiry"), "E_MAGIC", "E_MAGIC")
    bad("magic-XAS1", b"X" + picks[1:], X(), "E_MAGIC", "E_MAGIC")
    bad("version-LAS3", change(picks, 3, ord("3")), X(), "E_VERSION", "E_VERSION")
    bad("version-LAS0", change(picks, 3, ord("0")), X(), "E_VERSION", "E_VERSION")

    bad("mode-00", change(picks, 4, 0), X(), "E_MODE", "E_MODE")
    bad("mode-04", change(picks, 4, 4), X(), "E_MODE", "E_MODE")
    bad("picks-with-mode-02", change(picks, 4, 2), X(), "E_MODE", "E_MODE")
    bad("inquiry-with-mode-01", change(inq, 4, 1), X(purpose="inquiry"), "E_MODE", "E_MODE")
    bad("print-order-with-mode-02", change(order, 4, 2), X(purpose="print-order"), "E_MODE", "E_MODE")

    bad("purpose-00", change(picks, 5, 0), X(), "E_PURPOSE", "E_PURPOSE")
    bad("purpose-7f", change(picks, 5, 0x7F), X(), "E_PURPOSE", "E_PURPOSE")
    bad("purpose-80", change(picks, 5, 0x80), X(), "E_PURPOSE", "E_PURPOSE")
    bad("picks-checked-as-draft", picks, X(purpose="draft"), "E_PURPOSE", "E_PURPOSE")
    bad("picks-relabeled-as-draft", change(picks, 5, 2), X(purpose="draft"), "", "E_AUTH")

    bad("checked-for-another-gallery", picks, X(gid=OTHER_GID), "E_SCOPE", "E_SCOPE")
    moved = picks[:7] + OTHER_GID.encode() + picks[H1:]
    bad("gallery-id-rewritten", moved, X(gid=OTHER_GID), "", "E_AUTH")
    bad("gallery-id-rewritten-other-key", moved, X(gid=OTHER_GID, gk="other_link_key_hex"), "", "E_AUTH")
    bad("id-length-24", change(picks, 6, 24), X(), "E_SCOPE", "E_SCOPE")
    bad("id-length-26", change(picks, 6, 26), X(), "E_SCOPE", "E_SCOPE")

    old_id = picks[:6] + bytes([12]) + b"gal123456789" + picks[H1:]
    bad("id-before-links", old_id, X(gid="gal123456789"), "E_SCOPE", "E_SCOPE")
    bad("id-without-kind-dash", change(picks, 8, ord("x")), X(gid=GID[0] + "x" + GID[2:]), "E_SCOPE", "E_SCOPE")

    as_session = picks[:7] + SESSION_ID.encode() + picks[H1:]
    bad("picks-for-a-session-link", as_session, X(gid=SESSION_ID), "E_KIND", "E_KIND")
    bad("picks-for-an-unknown-kind", change(picks, 7, ord("x")), X(gid="x" + GID[1:]), "E_KIND", "E_KIND")
    bad("print-order-for-a-session-link", order[:7] + SESSION_ID.encode() + order[H1:],
        X(purpose="print-order", gid=SESSION_ID, kid_hex=kid), "E_KIND", "E_KIND")
    bad("picks-checked-for-a-session-link", picks, X(gid=SESSION_ID), "E_SCOPE", "E_SCOPE")
    bad("id-length-0-in-mode-01", change(picks, 6, 0), X(), "E_SCOPE", "E_SCOPE")
    bad("id-length-12-in-mode-02", change(inq, 6, 12), X(purpose="inquiry"), "E_SCOPE", "E_SCOPE")
    for label, byte in (("space", 0x20), ("slash", 0x2F), ("nul", 0x00), ("high-byte", 0xC3)):
        bad(f"id-with-{label}", change(picks, 10, byte), X(), "E_SCOPE", "E_SCOPE")

    bad("wrong-gallery-key", picks, X(gk="other_link_key_hex"), "", "E_AUTH")
    bad("print-order-wrong-gallery-key", order, X(purpose="print-order", gk="other_link_key_hex"), "", "E_AUTH")
    bad("inquiry-other-recipient-only", inq, X(purpose="inquiry", recipient="other_recipient"), "", "E_KID")

    bad("kid-bit-changed-kid-expected", flip(inq, 7), X(purpose="inquiry", kid_hex=kid), "E_KID", "E_KID")
    bad("kid-bit-changed-no-kid-expected", flip(inq, 7), X(purpose="inquiry"), "", "E_KID")

    bad("epk-compressed-prefix", change(inq, 15, 0x02), X(purpose="inquiry", kid_hex=kid), "E_POINT", "E_POINT")
    bad("epk-not-on-curve", flip(inq, HS - 1), X(purpose="inquiry", kid_hex=kid), "", "E_POINT")
    bad("epk-other-valid-point", inq[:15] + OPK + inq[HS:], X(purpose="inquiry", kid_hex=kid), "", "E_AUTH")
    bad("print-order-epk-other-valid-point", order[:H1 + 8] + OPK + order[H1 + 8 + 97:],
        X(purpose="print-order", kid_hex=kid), "", "E_AUTH")

    bad("nonce-bit-changed", flip(picks, H1), X(), "", "E_AUTH")
    bad("first-ciphertext-byte-changed", flip(picks, H1 + 12), X(), "", "E_AUTH")
    bad("last-tag-byte-changed", flip(picks, len(picks) - 1), X(), "", "E_AUTH")
    bad("one-byte-appended", picks + b"\x00", X(), "", "E_AUTH")
    bad("inquiry-last-tag-byte-changed", flip(inq, len(inq) - 1), X(purpose="inquiry"), "", "E_AUTH")
    bad("print-order-header-gallery-id-changed", order[:7] + OTHER_GID.encode() + order[H1:],
        X(purpose="print-order", gid=OTHER_GID), "", "E_AUTH")

    close = envs["close-typical"]
    bad("close-for-another-gallery", close, X(purpose="close", gid=OTHER_GID), "E_SCOPE", "E_SCOPE")
    bad("close-gallery-id-rewritten", close[:7] + OTHER_GID.encode() + close[H1:], X(purpose="close", gid=OTHER_GID),
        "", "E_AUTH")
    bad("close-wrong-gallery-key", close, X(purpose="close", gk="other_link_key_hex"), "", "E_AUTH")
    bad("close-last-tag-byte-changed", flip(close, len(close) - 1), X(purpose="close"), "", "E_AUTH")
    bad("close-checked-as-picks", close, X(), "E_PURPOSE", "E_PURPOSE")
    bad("picks-checked-as-close", picks, X(purpose="close"), "E_PURPOSE", "E_PURPOSE")
    bad("picks-relabeled-as-close", change(picks, 5, S.PURPOSES["close"].code), X(purpose="close"), "", "E_AUTH")
    bad("close-for-a-session-link", close[:7] + SESSION_ID.encode() + close[H1:], X(purpose="close", gid=SESSION_ID),
        "E_KIND", "E_KIND")

    for pname, env in (("picks", picks), ("draft", envs["draft-typical"]), ("inquiry", inq), ("print-order", order),
                       ("close", close)):
        p = S.PURPOSES[pname]
        head = env[:7 + env[6] + (0 if p.mode == 1 else 8 + 97)]
        bad(f"{pname}-limit-plus-one", None, X(purpose=pname), "E_LONG", "E_LONG",
            rule=dict(prefix_hex=head.hex(), fill_byte="00", total_len=p.max_len + 1))

    v1 = {e["name"]: bytes.fromhex(e["envelope_hex"]) for e in V1["valid"] if "envelope_hex" in e}
    old_inq, old_order, old_picks = v1["inquiry-typical"], v1["print-order-typical"], v1["picks-typical"]
    bad("las1-inquiry-relabeled-las2", change(old_inq, 3, ord("2")), X(purpose="inquiry"), "E_SHORT", "E_SHORT")
    long_inq = old_inq + bytes(64)
    bad("las1-inquiry-relabeled-las2-long", change(long_inq, 3, ord("2")), X(purpose="inquiry"), "", "E_KID")
    bad("las1-inquiry-relabeled-las2-kid-expected", change(long_inq, 3, ord("2")), X(purpose="inquiry", kid_hex=kid),
        "E_KID", "E_KID")
    bad("las1-print-order-relabeled-las2", change(old_order, 3, ord("2")), X(purpose="print-order", gid=GID),
        "", "E_KID")
    bad("las1-inquiry-opened-with-the-p384-key", old_inq, X(purpose="inquiry"), "", "E_KID")
    bad("las1-picks-relabeled-las2", change(old_picks, 3, ord("2")), X(gid=GID), "", "E_AUTH")
    bad("las2-inquiry-relabeled-las1", change(inq, 3, ord("1")), X(purpose="inquiry"), "", "E_KID")
    bad("las2-picks-relabeled-las1", change(picks, 3, ord("1")), X(), "", "E_AUTH")
    bad("ciphertext-200-letters", picks[:H1 + 12] + b"abcdefghijklmnopqrstuvwxyz"[:20] * 10, X(), "", "E_AUTH")
    bad("ciphertext-40-letters", picks[:H1 + 12] + b"ABCDEFGHIJKLMNOPQRST" * 2, X(), "", "E_AUTH")
    assert invalid[-2]["host"] == "E_TEXT" and invalid[-1]["host"] == ""

    assert all(e["host"] == (e["check"] or ("E_VERSION" if e.get("envelope_hex", "")[:8] == "4c415331" else ""))
               for e in invalid if e["name"] != "ciphertext-200-letters")
    assert all(e["envelope_hex"][:8] == "4c415331" for e in invalid if e["name"].startswith("las2-") and "relabeled-las1" in e["name"])

    transport = []

    def t(name, purpose, d=None, error="", d_rule=None):
        e = dict(name=name, purpose=purpose)
        if d_rule:
            e["d_rule"] = d_rule
            d = d_rule["char"] * d_rule["len"]
        else:
            e["d"] = d
        got = answer(lambda: S.decode(d, purpose))
        assert got == error, (name, got)
        e["error"] = got
        if not got and d_rule:
            raw = S.decode(d, purpose)
            e.update(bytes_len=len(raw), bytes_sha256=hashlib.sha256(raw).hexdigest())
        elif not got:
            e["bytes_hex"] = S.decode(d, purpose).hex()
        transport.append(e)

    for i in range(256):
        nonce_t = NONCE[:-1] + bytes([(NONCE[-1] + i) % 256])
        cand = seal("picks", GID, PICKS_PT + b" " * (i % 3), nonce=nonce_t)
        if "_" in S.encode(cand) and len(S.encode(cand)) % 4:
            break
    e_t, env_t = valid_entry("picks-transport", "picks", GID, PICKS_PT + b" " * (i % 3), nonce=nonce_t)
    valid.append(e_t)
    d = S.encode(env_t)
    t("plain", "picks", d)
    t("plain-inquiry", "inquiry", S.encode(inq))
    t("padded", "picks", d + "=" * (-len(d) % 4), "E_ENCODING")
    t("standard-alphabet", "picks", d.replace("-", "+").replace("_", "/"), "E_ENCODING")
    t("with-space", "picks", d[:10] + " " + d[10:], "E_ENCODING")
    t("trailing-newline", "picks", d + "\n", "E_ENCODING")
    t("empty", "picks", "", "E_ENCODING")
    t("length-4k-plus-1", "picks", "AAAAA", "E_ENCODING")
    t("non-canonical-final-character", "picks", "AB", "E_ENCODING")
    t("non-canonical-final-character-3", "picks", "AAB", "E_ENCODING")
    t("canonical-short", "picks", "AA")
    for pname in SHARED_PURPOSES:
        lim = S.encoded_limit(S.PURPOSES[pname].max_len)
        t(f"{pname}-one-character-too-long", pname, error="E_LONG", d_rule=dict(char="A", len=lim + 1))
        t(f"{pname}-at-the-limit", pname, d_rule=dict(char="A", len=lim))

    doc = {
        "format": "LAS2",
        "label_hex": S.LABEL.hex(),
        "notes": ("link_key names an entry of keys; recipient is 'recipient' or 'other_recipient' (keys "
                  "<name>_private_hex / <name>_public_hex); eph 'eph' (keys eph_private_hex / eph_public_hex). In "
                  "invalid, open is a full open with expect: mode 1 purposes with the named gallery key; modes 2 and 3 "
                  "with a key map holding only the named recipient's private key (and, mode 3, the named gallery key). "
                  "envelope_rule: prefix then fill bytes to total_len. plaintext_rule: byte i is i mod 251. d_rule: "
                  "the character repeated len times. Envelopes named las1-* are LAS1 ones from sealed-v1.json (P-256, "
                  "its own keys), relabeled or opened with this file's P-384 keys: the downgrade cases."),
        "purposes": {k: dict(code=p.code, mode=p.mode, max=p.max_len, kinds=p.kinds) for k, p in S.PURPOSES.items()
                     if k in SHARED_PURPOSES},
        "kinds": S.KINDS,
        "link_len": S.LINK_LEN,
        "keys": KEYS,
        "valid": valid,
        "invalid": invalid,
        "transport": transport,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1, ensure_ascii=True) + "\n")
    print(out, hashlib.sha256(out.read_bytes()).hexdigest(), len(valid), len(invalid), len(transport))

if __name__ == "__main__":
    main()

