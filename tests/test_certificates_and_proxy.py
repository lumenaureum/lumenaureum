import ipaddress
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules

def _gate(netsec):
    seen = {}

    def inner(environ, start_response):
        seen.update(environ)
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"ok"]

    return netsec.ProxyGate(inner), seen

def _call(gate, environ):
    status = {}

    def start_response(s, headers):
        status["s"] = s

    body = b"".join(gate(environ, start_response))
    return status["s"], body

@pytest.fixture
def netsec(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "data" / "crm.db"))
    monkeypatch.setenv("CRM_TRUSTED_PROXIES", "10.0.0.5")
    monkeypatch.setenv("CRM_HOSTNAMES", "studio.example.com")
    for v in ("CRM_TLS_CERT", "CRM_TLS_KEY", "CRM_TLS_SAN"):
        monkeypatch.delenv(v, raising=False)
    fresh_modules()
    import netsec as N
    yield N
    fresh_modules()

@pytest.mark.parametrize("fwd", ["not-an-address", "<script>", "1.2.3.4.5"])
def test_trusted_proxy_with_non_ip_forwarded_for_is_refused(netsec, fwd):
    gate, seen = _gate(netsec)
    status, body = _call(gate, {"REMOTE_ADDR": "10.0.0.5", "HTTP_X_FORWARDED_FOR": fwd})
    assert status.startswith("400")
    assert b"not an IP address" in body
    assert not seen

def test_trusted_proxy_with_real_address_passes(netsec):
    gate, seen = _gate(netsec)
    status, _ = _call(gate, {"REMOTE_ADDR": "10.0.0.5", "HTTP_X_FORWARDED_FOR": "192.168.1.7, 10.0.0.5",
                             "HTTP_X_FORWARDED_PROTO": "https", "wsgi.url_scheme": "http"})
    assert status.startswith("200")
    assert seen["REMOTE_ADDR"] == "192.168.1.7"
    assert seen["lumenaureum.peer"] == "10.0.0.5"
    assert seen["wsgi.url_scheme"] == "https"

def _load(path):
    from cryptography import x509
    return x509.load_pem_x509_certificate(path.read_bytes())

def test_certificate_made_once_with_names_and_private_key(netsec, monkeypatch, tmp_path):
    monkeypatch.setenv("CRM_TLS_SAN", "192.168.1.50, nas.local")
    cert, key = netsec.ensure_cert()
    assert cert == tmp_path / "data" / "tls" / "cert.pem" and key == tmp_path / "data" / "tls" / "key.pem"
    assert oct(os.stat(key).st_mode & 0o777) == "0o600"
    from cryptography import x509
    san = _load(cert).extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    dns = set(san.get_values_for_type(x509.DNSName))
    ips = set(san.get_values_for_type(x509.IPAddress))
    assert {"localhost", "studio.example.com", "nas.local"} <= dns
    assert "192.168.1.50" not in dns
    assert {ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("192.168.1.50")} <= ips
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    made = _load(cert)
    assert isinstance(made.public_key(), ec.EllipticCurvePublicKey) and made.public_key().curve.name == "secp384r1"
    assert isinstance(made.signature_hash_algorithm, hashes.SHA384) and netsec._p384(cert)
    fp = netsec.fingerprint()
    assert re.fullmatch(r"([0-9A-F]{2}:){31}[0-9A-F]{2}", fp)
    before = cert.read_bytes()
    assert netsec.ensure_cert() == (cert, key)
    assert cert.read_bytes() == before
    assert netsec.fingerprint(cert) == fp

@pytest.mark.real_clock("makes certificates whose lifetimes the app checks against the real time")
def _write_cert(netsec, cert, key, days_left, curve=None, digest=None):

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    k = ec.generate_private_key(curve or ec.SECP384R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "old")])
    now = datetime.now(timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=700))
         .not_valid_after(now + timedelta(days=days_left)).sign(k, digest or hashes.SHA384()))
    cert.parent.mkdir(parents=True, exist_ok=True)
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))

def test_own_certificate_renews_near_expiry(netsec):
    cert, key = netsec.cert_paths()
    _write_cert(netsec, cert, key, days_left=10)
    old = netsec.fingerprint(cert)
    assert netsec._expiring(cert)
    netsec.ensure_cert()
    assert netsec.fingerprint(cert) != old
    assert not netsec._expiring(cert)

def test_own_certificate_not_renewed_far_from_expiry(netsec):
    cert, key = netsec.cert_paths()
    _write_cert(netsec, cert, key, days_left=200)
    old = cert.read_bytes()
    netsec.ensure_cert()
    assert cert.read_bytes() == old

def test_unreadable_certificate_counts_as_expiring(netsec, tmp_path):
    bad = tmp_path / "bad.pem"
    bad.write_text("not a certificate")
    assert netsec._expiring(bad)
    assert netsec._expiring(tmp_path / "missing.pem")
    assert netsec.fingerprint(bad) == ""
    assert netsec.fingerprint(tmp_path / "missing.pem") == ""

def test_supplied_certificate_is_never_replaced(netsec, monkeypatch, tmp_path):
    cert, key = tmp_path / "mine" / "cert.pem", tmp_path / "mine" / "key.pem"
    _write_cert(netsec, cert, key, days_left=5)
    monkeypatch.setenv("CRM_TLS_CERT", str(cert))
    monkeypatch.setenv("CRM_TLS_KEY", str(key))
    before = cert.read_bytes()
    assert netsec.ensure_cert() == (cert, key)
    assert cert.read_bytes() == before
    assert not (tmp_path / "data" / "tls").exists()

def test_new_address_in_tls_san_makes_a_new_certificate(netsec, monkeypatch):

    monkeypatch.setenv("CRM_TLS_SAN", "192.168.1.40")
    cert, _ = netsec.ensure_cert()
    first = cert.read_bytes()
    netsec.ensure_cert()
    assert cert.read_bytes() == first
    monkeypatch.setenv("CRM_TLS_SAN", "192.168.1.40,10.0.0.40")
    netsec.ensure_cert()
    assert cert.read_bytes() != first and netsec._covers(cert, ["10.0.0.40", "192.168.1.40"])

@pytest.mark.real_clock("makes certificates whose lifetimes the app checks against the real time")
def test_an_earlier_p256_certificate_is_replaced_once_by_a_p384_one(netsec):

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    cert, key = netsec.cert_paths()
    _write_cert(netsec, cert, key, days_left=600, curve=ec.SECP256R1(), digest=hashes.SHA256())
    old = netsec.fingerprint(cert)
    assert not netsec._expiring(cert) and not netsec._p384(cert)
    netsec.ensure_cert()
    assert netsec.fingerprint(cert) != old and netsec._p384(cert)
    assert _load(cert).public_key().curve.name == "secp384r1"
    from cryptography.hazmat.primitives import serialization
    k = serialization.load_pem_private_key(key.read_bytes(), None)
    assert k.public_key().public_numbers() == _load(cert).public_key().public_numbers()
    assert oct(os.stat(key).st_mode & 0o777) == "0o600"
    now = cert.read_bytes()
    netsec.ensure_cert()
    assert cert.read_bytes() == now

@pytest.mark.real_clock("makes certificates whose lifetimes the app checks against the real time")
def test_a_p384_certificate_signed_with_sha256_is_replaced_too(netsec):
    from cryptography.hazmat.primitives import hashes
    cert, key = netsec.cert_paths()
    _write_cert(netsec, cert, key, days_left=600, digest=hashes.SHA256())
    old = cert.read_bytes()
    netsec.ensure_cert()
    assert cert.read_bytes() != old and netsec._p384(cert)

@pytest.mark.real_clock("makes certificates whose lifetimes the app checks against the real time")
def test_a_supplied_p256_certificate_is_never_replaced(netsec, monkeypatch, tmp_path):

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    cert, key = tmp_path / "mine" / "cert.pem", tmp_path / "mine" / "key.pem"
    _write_cert(netsec, cert, key, days_left=300, curve=ec.SECP256R1(), digest=hashes.SHA256())
    monkeypatch.setenv("CRM_TLS_CERT", str(cert))
    monkeypatch.setenv("CRM_TLS_KEY", str(key))
    before = cert.read_bytes()
    assert netsec.ensure_cert() == (cert, key) and cert.read_bytes() == before

