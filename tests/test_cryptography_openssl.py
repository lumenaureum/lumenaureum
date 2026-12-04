import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_sqlcipher_openssl import _version

MIN_OPENSSL = (4, 0, 3)

def _text():
    from cryptography.hazmat.backends.openssl import backend
    return backend.openssl_version_text()

def test_cryptography_uses_its_own_openssl_no_older_than_the_minimum():
    text = _text()
    got = _version(text)
    assert got >= MIN_OPENSSL, (f"cryptography's own OpenSSL is {text}, older than {MIN_OPENSSL}: "
                                "check the cryptography wheel (requirements.lock) before release")

def test_the_version_is_the_one_built_into_the_wheel():

    import cryptography
    import ssl
    so = glob.glob(os.path.join(os.path.dirname(cryptography.__file__), "hazmat", "bindings", "_rust*.so"))
    assert so, "the cryptography extension was not found"
    with open(so[0], "rb") as f:
        found = {m.group(0).decode() for m in re.finditer(rb"OpenSSL \d+\.\d+\.\d+[a-z]? +\d{1,2} \w{3} \d{4}", f.read())}
    text = _text()
    assert text in found, (text, found)
    assert all(_version(t) >= MIN_OPENSSL for t in found)
    assert ssl.OPENSSL_VERSION not in found or text == ssl.OPENSSL_VERSION

