import glob
import os
import re

import pytest

MIN_OPENSSL = (3, 6, 0)
MIN_SYSTEM_OPENSSL = (3, 5, 0)

VERSION = re.compile(r"OpenSSL (\d+)\.(\d+)\.(\d+)[a-z]? +\d{1,2} \w{3} \d{4}")

def _version(text):
    m = VERSION.fullmatch(text.strip())
    assert m, f"not an OpenSSL version string: {text!r}"
    return tuple(int(x) for x in m.groups())

def _embedded():

    import sqlcipher3
    so = glob.glob(os.path.join(os.path.dirname(sqlcipher3.__file__), "_sqlite3*.so"))
    assert so, "the sqlcipher3 extension was not found"
    return {m.group(0).decode() for m in re.finditer(rb"OpenSSL \d+\.\d+\.\d+[a-z]? +\d{1,2} \w{3} \d{4}",
                                                     open(so[0], "rb").read())}

def test_sqlcipher_uses_its_own_openssl_no_older_than_the_minimum():
    import sqlcipher3
    con = sqlcipher3.connect(":memory:")
    try:
        con.execute("PRAGMA key='a test key, nothing is stored'")
        provider = con.execute("PRAGMA cipher_provider").fetchone()[0]
        text = con.execute("PRAGMA cipher_provider_version").fetchone()[0]
    finally:
        con.close()
    assert provider == "openssl"
    got = _version(text)
    if not _embedded():
        import ssl
        assert text == ssl.OPENSSL_VERSION, (text, ssl.OPENSSL_VERSION)
        assert got >= MIN_SYSTEM_OPENSSL, f"the system's OpenSSL is {text}, older than {MIN_SYSTEM_OPENSSL}"
        return
    assert got >= MIN_OPENSSL, (f"SQLCipher's own OpenSSL is {text}, older than {MIN_OPENSSL}: "
                                "check the sqlcipher3 wheel before release")

def test_the_version_is_the_one_built_into_the_extension():

    import sqlcipher3
    import ssl
    found = _embedded()
    if not found:
        pytest.skip("this sqlcipher3 uses the system's OpenSSL (the shipped build): no copy inside it to track")
    con = sqlcipher3.connect(":memory:")
    try:
        con.execute("PRAGMA key='a test key, nothing is stored'")
        text = con.execute("PRAGMA cipher_provider_version").fetchone()[0]
    finally:
        con.close()
    assert text in found, (text, found)
    assert all(_version(t) >= MIN_OPENSSL for t in found)
    assert ssl.OPENSSL_VERSION not in found or text == ssl.OPENSSL_VERSION

def test_the_version_check_itself():
    assert _version("OpenSSL 3.6.0 1 Oct 2025") == (3, 6, 0)
    assert _version("OpenSSL 3.0.13 30 Jan 2024") < MIN_OPENSSL
    with pytest.raises(AssertionError):
        _version("LibreSSL 3.8.2")

