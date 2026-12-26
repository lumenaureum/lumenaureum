import base64
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest
from latens_arca import absoluta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import arca

V = json.loads((Path(ROOT) / "tests" / "vectors" / "arca-v1.json").read_text())

def test_the_vectors_name_this_format():
    assert V["kdf"]["name"] == absoluta.KDF == "pbkdf2-sha512" and V["kdf"]["hash"] == "SHA-512"
    assert V["kdf"]["rounds"] == absoluta.ROUNDS == 600000 and V["kdf"]["length"] == 32
    assert V["fingerprint"]["hash"] == "SHA-384" and V["fingerprint"]["of"] == "the whole file"
    assert V["file"]["head"]["kdf"] == "pbkdf2-sha512" and V["file"]["head"]["rounds"] == 600000
    assert len(V["kdf"]["vectors"]) >= 6 and len(V["fingerprint"]["vectors"]) >= 4

@pytest.mark.parametrize("v", V["kdf"]["vectors"], ids=lambda v: v["passphrase"][:20])
def test_key_vectors(v):
    from plugins import gallery as G
    assert G.norm_codeword(v["passphrase"]) == v["normalized"]
    assert absoluta.key(v["passphrase"], v["salt"], v["id"]).hex() == v["key_hex"]
    raw = hashlib.pbkdf2_hmac("sha512", v["normalized"].encode(), G.key_bytes(v["salt"]) + v["id"].encode(), 600000, 32)
    assert raw.hex() == v["key_hex"]

def test_loosely_typed_passphrases_give_the_same_key():
    keys = {v["key_hex"] for v in V["kdf"]["vectors"][:2]}
    assert len(keys) == 1
    assert len({v["key_hex"] for v in V["kdf"]["vectors"]}) == len(V["kdf"]["vectors"]) - 1

@pytest.mark.parametrize("v", V["fingerprint"]["vectors"], ids=lambda v: v["label"])
def test_fingerprint_vectors(v):
    data = base64.b64decode(v["data_b64"])
    assert hashlib.sha384(data).hexdigest() == v["sha384"]
    assert absoluta.fingerprint(data) == v["sha384"]
    assert absoluta.fp_groups(v["sha384"]) == v["groups"] and len(v["groups"]) == 12
    assert "".join(v["groups"]) == v["sha384"] and absoluta.fp_short(v["sha384"]) == v["short"]
    assert absoluta.fp_groups(v["sha384"].upper()) == v["groups"]

def test_the_abc_vector_is_the_published_one():

    abc = next(v for v in V["fingerprint"]["vectors"] if v["label"] == "abc")
    assert abc["sha384"] == ("cb00753f45a35e8bb5a03d699ac65007272c32ab0eded1631a8b605a43ff5bed"
                             "8086072ba1e7cc2358baeca134c825a7")

def _file():
    return arca.page_prefix() + V["file"]["tail"].encode()

def test_the_vector_file_opens_and_is_static():
    F = V["file"]
    data = _file()
    absoluta.check_static(data, arca.page_prefix())
    man, photos = absoluta.open(data, F["passphrase"])
    assert man == F["manifest"]
    assert photos == [base64.b64decode(b) for b in F["photos_b64"]]
    assert [it["sha"] for it in man["items"]] == [hashlib.sha384(p).hexdigest() for p in photos]
    head = absoluta.parse(data)[0]
    assert head == F["head"]
    assert absoluta.key(F["passphrase"], head["salt"], head["id"]).hex() == F["key_hex"]

def test_the_vector_blocks_are_aes_256_gcm_of_their_plain_bytes():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    F = V["file"]
    aes = AESGCM(bytes.fromhex(F["key_hex"]))
    assert len(bytes.fromhex(F["key_hex"])) == 32
    for b in F["blocks"]:
        nonce = bytes.fromhex(b["nonce_hex"])
        sealed = nonce + aes.encrypt(nonce, base64.b64decode(b["plain_b64"]), ("lumen-aureum-gallery:" + b["name"]).encode())
        assert base64.b64encode(sealed).decode() == b["sealed_b64"]

def test_a_wrong_passphrase_or_the_old_key_opens_nothing():
    from cryptography.exceptions import InvalidTag
    from plugins import gallery as G
    F = V["file"]
    data = _file()
    with pytest.raises(InvalidTag):
        absoluta.open(data, F["passphrase"] + " extra")
    old = G.key_bytes(G.codeword_key(F["head"]["salt"], F["head"]["id"], F["passphrase"]))
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    blk = base64.b64decode(F["blocks"][0]["sealed_b64"])
    with pytest.raises(InvalidTag):
        AESGCM(old).decrypt(blk[:12], blk[12:], b"lumen-aureum-gallery:laa-m")

def test_the_generator_reproduces_the_vectors(tmp_path):

    import subprocess
    out = tmp_path / "v.json"
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "make_arca_vectors.py"), "--out", str(out)], check=True,
                   timeout=300, capture_output=True)
    again = json.loads(out.read_text())
    assert again["kdf"] == V["kdf"] and again["fingerprint"] == V["fingerprint"]
    assert again["file"]["head"] == V["file"]["head"] and again["file"]["key_hex"] == V["file"]["key_hex"]
    assert again["file"]["passphrase"] == V["file"]["passphrase"]

