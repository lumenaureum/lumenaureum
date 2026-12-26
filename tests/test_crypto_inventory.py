import ast
import importlib
import re
from pathlib import Path

import latens_arca

ROOT = Path(__file__).resolve().parent.parent
LIBRARY = Path(latens_arca.__file__).resolve().parent
DOC = ROOT / "docs" / "crypto-inventory.md"
SKIP_TOP = {"tests", "docs", ".git", ".github", "data", "brand", ".venv", "node_modules", ".pytest_cache"}

def shipped(suffixes):
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        if not p.is_file() or p.suffix not in suffixes or "__pycache__" in rel.parts:
            continue
        if rel.parts[0] in SKIP_TOP or (rel.parts[0] == "tools" and rel.name != "fetch_age.py"):
            continue
        yield p
    yield from (p for p in sorted(LIBRARY.rglob("*")) if p.is_file() and p.suffix in suffixes)

PY_RULES = [
    (r"cryptography\.hazmat\.primitives\.ciphers\.aead\.AESGCM", "AES-256-GCM"),
    (r"cryptography\.hazmat\.primitives\.ciphers\.aead\.ChaCha20Poly1305", "ChaCha20-Poly1305"),
    (r"cryptography\.hazmat\.primitives\.kdf\.hkdf\.HKDF(Expand)?", "HKDF"),
    (r"cryptography\.hazmat\.primitives\.kdf\.pbkdf2\.PBKDF2HMAC", "PBKDF2"),
    (r"cryptography\.hazmat\.primitives\.kdf\.scrypt\.Scrypt", "scrypt"),
    (r"cryptography\.hazmat\.primitives\.kdf\.argon2\..*", "Argon2"),
    (r"cryptography\.hazmat\.primitives\.hashes\.SHA256", "SHA-256"),
    (r"cryptography\.hazmat\.primitives\.hashes\.SHA384", "SHA-384"),
    (r"cryptography\.hazmat\.primitives\.hashes\.SHA512", "SHA-512"),
    (r"cryptography\.hazmat\.primitives\.hashes\.SHA1", "SHA-1"),
    (r"cryptography\.hazmat\.primitives\.hashes\.MD5", "MD5"),
    (r"cryptography\.hazmat\.primitives\.hashes", None),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.ec\.SECP256R1", "P-256"),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.ec\.SECP384R1", "P-384"),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.ec\.SECP521R1", "P-521"),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.ec\.ECDH", "ECDH"),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.ec\.ECDSA", "ECDSA"),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.ec\.(EllipticCurve(Public|Private)Key|EllipticCurvePublicNumbers"
     r"|generate_private_key|derive_private_key)", None),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.ec", None),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.ed25519(\..*)?", "Ed25519"),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.x25519(\..*)?", "X25519"),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.mldsa\.MLDSA87.*", "ML-DSA-87"),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.mlkem\.MLKEM768.*", "ML-KEM-768"),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.rsa(\..*)?", "RSA"),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.padding\.PKCS1v15", "RSA"),
    (r"cryptography\.hazmat\.primitives\.asymmetric\.padding", None),
    (r"cryptography\.x509\.CertificateBuilder", "ECDSA"),
    (r"cryptography\.x509(\..*)?", None),
    (r"cryptography\.hazmat\.primitives\.serialization(\..*)?", None),
    (r"cryptography\.hazmat\.primitives\.constant_time(\..*)?", None),
    (r"cryptography\.exceptions(\..*)?", None),
    (r"hashlib\.sha256", "SHA-256"),
    (r"hashlib\.sha384", "SHA-384"),
    (r"hashlib\.sha512", "SHA-512"),
    (r"hashlib\.sha1", "SHA-1"),
    (r"hashlib\.md5", "MD5"),
    (r"hashlib\.sha224", "SHA-224"),
    (r"hashlib\.sha3_\w+", "SHA-3"),
    (r"hashlib\.blake2[bs]", "BLAKE2"),
    (r"hashlib\.scrypt", "scrypt"),
    (r"hashlib\.pbkdf2_hmac", "PBKDF2"),
    (r"hashlib\.pbkdf2_hmac:sha256", "PBKDF2-SHA-256"),
    (r"hashlib\.pbkdf2_hmac:sha512", "PBKDF2-SHA-512"),
    (r"hashlib\.(new|file_digest):sha256", "SHA-256"),
    (r"hashlib\.(new|file_digest):sha384", "SHA-384"),
    (r"hashlib\.(new|file_digest):sha512", "SHA-512"),
    (r"hashlib", None),
    (r"pyrage\.x25519(\..*)?", "X25519"),
    (r"pyrage\.passphrase(\..*)?", "scrypt"),
    (r"pyrage(\.(encrypt|decrypt|encrypt_io|decrypt_io|DecryptError|EncryptError|IdentityError|RecipientError))?",
     None),
    (r"hmac\.(new|digest|HMAC)", "HMAC"),
    (r"hmac(\.compare_digest)?", None),
    (r"werkzeug\.security\.generate_password_hash", "scrypt"),
    (r"werkzeug\.security\.check_password_hash", None),
]
WATCHED = ("cryptography", "hashlib", "hmac", "pyrage", "werkzeug.security")

def _watched(mod):
    return any(mod == w or mod.startswith(w + ".") for w in WATCHED)

def python_names(path):

    tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
    alias, used = {}, set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                target = a.name if a.asname else a.name.split(".")[0]
                alias.setdefault(a.asname or target, set()).add(target)
                if _watched(a.name):
                    used.add(a.name)
        elif isinstance(n, ast.ImportFrom) and n.module:
            for a in n.names:
                alias.setdefault(a.asname or a.name, set()).add(f"{n.module}.{a.name}")
                if _watched(n.module):
                    used.add(f"{n.module}.{a.name}")

    def has(mod, attr):
        try:
            return hasattr(importlib.import_module(mod), attr)
        except ImportError:
            return True

    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in alias:
            mods = alias[n.value.id]
            for mod in mods:
                if _watched(mod) and (len(mods) == 1 or has(mod, n.attr)):
                    used.add(f"{mod}.{n.attr}")
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                and "hashlib" in alias.get(n.func.value.id, ())
                and n.func.attr in ("pbkdf2_hmac", "new", "file_digest")):
            arg = n.args[0] if n.func.attr != "file_digest" else (n.args[1] if len(n.args) > 1 else None)
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                used.add(f"hashlib.{n.func.attr}:{arg.value.lower().replace('-', '')}")
    return used

def classify(name):
    for pat, term in PY_RULES:
        if re.fullmatch(pat, name):
            return term
    raise LookupError(name)

WEBCRYPTO = ("RSASSA-PKCS1-v1_5", "RSA-PSS", "RSA-OAEP", "ECDSA", "ECDH", "Ed25519", "X25519", "Ed448", "X448",
             "AES-CTR", "AES-CBC", "AES-GCM", "AES-KW", "AES-OCB", "ChaCha20-Poly1305", "HMAC", "SHA-1", "SHA-256",
             "SHA-384", "SHA-512", "SHA3-256", "SHA3-384", "SHA3-512", "HKDF", "PBKDF2", "Argon2id", "Argon2i",
             "Argon2d", "P-256", "P-384", "P-521", "ML-KEM-512", "ML-KEM-768", "ML-KEM-1024", "ML-DSA-44",
             "ML-DSA-65", "ML-DSA-87")
WEBCRYPTO_TERM = {"AES-GCM": "AES-256-GCM"}
PHP_HASH = re.compile(r"\b(hash|hash_hmac|hash_hkdf|hash_pbkdf2|hash_init|hash_file)\(\s*['\"]([A-Za-z0-9/-]+)['\"]")
PHP_TERM = {"sha256": "SHA-256", "sha384": "SHA-384", "sha512": "SHA-512", "sha1": "SHA-1", "md5": "MD5",
            "crc32b": "CRC-32"}
PHP_FUNCS = re.compile(r"\b(openssl_\w+|sodium_\w+|password_hash|crypt|mcrypt_\w+)\s*\(")
FIXED = {
    r"\bX25519MLKEM768\b": "X25519MLKEM768",
    r"\bSecP384r1MLKEM1024\b": "SecP384r1MLKEM1024",
    r"\bSecP256r1MLKEM768\b": "SecP256r1MLKEM768",
    r"\bmlkem768x25519\b": "ML-KEM-768",
    r'"X25519"': "X25519",
    r"\bmlkem768x25519-sha256\b": "mlkem768x25519-sha256",
    r"\bAWS4-HMAC-SHA256\b": "Signature Version 4",
    r"\bRS256\b": "RS256",
    r"\b(?:TOTP|totp)\b": "TOTP",
    r"\bcrc32\b": "CRC-32",
}

def page_names(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    out = set()
    if path.suffix in (".js", ".mjs", ".html"):
        for name in WEBCRYPTO:
            if re.search(r"[\"'`]" + re.escape(name) + r"[\"'`]", text):
                out.add(WEBCRYPTO_TERM.get(name, name))
    if path.suffix == ".php":
        for _, algo in PHP_HASH.findall(text):
            out.add(PHP_TERM.get(algo.lower(), algo.upper()))
        for fn in PHP_FUNCS.findall(text):
            if fn != "random_bytes":
                out.add(f"PHP {fn}")
    for pat, term in FIXED.items():
        if re.search(pat, text):
            out.add(term)
    return out

def _doc():
    return DOC.read_text(encoding="utf-8")

def _name(p):
    return p.relative_to(ROOT if ROOT in p.parents else LIBRARY.parent).as_posix()

def _found():

    found, unknown = {}, []
    for p in shipped({".py"}):
        rel = _name(p)
        for name in python_names(p):
            try:
                term = classify(name)
            except LookupError:
                unknown.append(f"{rel}: {name}")
                continue
            if term:
                found.setdefault(term, []).append(rel)
        for term in page_names(p):
            found.setdefault(term, []).append(rel)
    for p in shipped({".js", ".mjs", ".html", ".php"}):
        for term in page_names(p):
            found.setdefault(term, []).append(_name(p))
    return found, unknown

def test_every_algorithm_the_code_uses_is_in_the_inventory():
    found, unknown = _found()
    assert not unknown, ("names from a cryptography library with no rule in tests/test_crypto_inventory.py (add a "
                         f"rule, and a row to docs/crypto-inventory.md): {unknown}")
    doc = _doc()
    missing = {term: sorted(set(files))[:3] for term, files in found.items() if term not in doc}
    assert not missing, f"used in the code but not named in docs/crypto-inventory.md: {missing}"

def test_the_sweep_sees_the_code():

    found, _ = _found()
    for term in ("AES-256-GCM", "HKDF", "PBKDF2-SHA-256", "PBKDF2-SHA-512", "SHA-384", "P-384", "ECDH", "ML-KEM-768",
                 "ML-DSA-87", "Ed25519", "X25519", "scrypt", "X25519MLKEM768", "SecP384r1MLKEM1024", "TOTP"):
        assert term in found, term

def test_the_rules_catch_a_new_primitive(tmp_path):

    py = tmp_path / "x.py"
    py.write_text("from cryptography.hazmat.primitives.ciphers.aead import AESOCB3 as A\nimport hashlib as h\n"
                  "h.pbkdf2_hmac('sha512', b'', b'', 1)\nh.blake2b(b'')\n")
    names = python_names(py)
    assert "hashlib.pbkdf2_hmac:sha512" in names and classify("hashlib.blake2b") == "BLAKE2"
    try:
        classify("cryptography.hazmat.primitives.ciphers.aead.AESOCB3")
        raise AssertionError("an unknown primitive was classified")
    except LookupError:
        pass
    js = tmp_path / "x.js"
    js.write_text('crypto.subtle.importKey("raw", k, { name: "AES-CBC" }, false, ["encrypt"]);')
    assert page_names(js) == {"AES-CBC"}
    php = tmp_path / "x.php"
    php.write_text("<?php $h = hash('md5', $x); $e = openssl_encrypt($a, 'aes-128-cbc', $k);")
    assert page_names(php) == {"MD5", "PHP openssl_encrypt"}

def _locked(pkg):
    m = re.search(rf"^{re.escape(pkg)}(?:==| @ https://\S+/v)([0-9][^ /\\\n]*)", (ROOT / "requirements.lock").read_text(), re.M)
    assert m, pkg
    return m.group(1)

def test_the_library_versions_are_the_ones_the_image_pins():
    doc = _doc()
    age = re.search(r'^AGE_VERSION = "([^"]+)"', (ROOT / "agecrypt.py").read_text(), re.M).group(1)
    assert age in doc, f"docs/crypto-inventory.md should give age {age} (agecrypt.py)"
    for pkg in ("latens-arca", "cryptography", "sqlcipher3", "pyrage", "paramiko"):
        v = _locked(pkg)
        assert v in doc, f"docs/crypto-inventory.md should give {pkg} {v} (requirements.lock)"

