# What encryption Lumen Aureum uses

This page lists every kind of cryptography in Lumen Aureum 1.8: what it protects, where it runs, and which library does
it. It is updated with every release. "Post-quantum" means designed to resist attack by future quantum computers. What
we do about quantum computers, what we require, and where you have a choice is in
[security.md](security.md#post-quantum-readiness).

A test (`tests/test_crypto_inventory.py`) reads the code of the app and of Latens Arca and fails the build when the code uses an algorithm this
page does not name. Lumen Aureum has no cryptography of its own making: every row below is a standard algorithm from
one of the libraries listed at the end.

## Kept in your studio

| What | Protected with | Library | Post-quantum |
|---|---|---|---|
| The database | SQLCipher 4: AES-256-CBC with an HMAC-SHA-512 check on every page, under a raw 256-bit key made from the data key (HKDF-SHA-256, salt `lumen-aureum`, info `sqlcipher`) | SQLCipher, on the system's OpenSSL (built in the image) | Yes (symmetric) |
| The data key | 256 random bits; never written in the clear (see the next two rows) | Python `secrets` | Yes (symmetric) |
| The data key, wrapped by your sign-in password | age passphrase mode (scrypt, about one second of work); unwrapping it is the password check | made by pyrage; opened with Python's own scrypt (hashlib), and ChaCha20-Poly1305 and HKDF-SHA-256 from cryptography (age's format) | Yes (symmetric) |
| The data key, wrapped by your master key | age, sealed to the master key: ML-KEM-768 + X25519 hybrid (`mlkem768x25519`) | age v1.4.0, built from its release source, pinned by SHA-256 | Yes |
| The keyring's check value, and the keyed hash of your email in it | HMAC-SHA-256 under subkeys of the data key (HKDF-SHA-256) | cryptography (pyca) | Yes (symmetric) |
| Face photos, storage settings, calendar sign-ins | AES-256-GCM under subkeys of the data key (HKDF-SHA-256), each with its own label | cryptography (pyca) | Yes (symmetric) |
| Your photos | AES-256-GCM in 1 MiB records, one random 256-bit key per photo (Perennis, LAP1: [photo-format.md](photo-format.md)) | Latens Arca, on cryptography (pyca) | Yes (symmetric) |
| Each photo's key record (beside the photo, its copy on the backup location, and in the vault for a photo sealed there) | age, sealed to your master key: ML-KEM-768 + X25519 hybrid | age v1.4.0 | Yes |
| Each session's own key pair (it seals that session's plain-folder archives), and its secret | an ML-KEM-768 + X25519 key pair; the secret sealed to your master key (in the database, and in the key file beside each archive) | age v1.4.0 | Yes. A pair made before 1.8 (X25519) is replaced by the upgrade: its archives are sealed again to the new pair, then the old pair is deleted. Exception: when an archive can't be moved (missing, damaged, or on a location not set up here), the session takes the new pair at once (new seals use it) and keeps the old pair only for that archive, wrapped to the master key like the new one (both move with a new master key, both go with Purge); the session is named on the Today page until the archive is repaired or removed (`python -m vault.cli remove-archive`) and the move finished |
| A photo's key trail (proof that whoever wrote a key record held that photo's key) | HMAC-SHA-256 under the photo's key | Python standard library | Yes (symmetric) |
| The file name of a backup, and of a photo (how a studio knows its own files in a folder another studio used) | random, with a check value: HMAC-SHA-256 keyed with the studio's public master key (no secret in it) | Python standard library | Not applicable (nothing is protected by it) |
| Backups (at home and off-site), plain-folder session archives in the vault | age, sealed to your master key (backups) or the session's key (archives): ML-KEM-768 + X25519 hybrid | age v1.4.0 | Yes |
| Photos sealed into the vault (delivered sessions) | the same AES-256-GCM file as on upload, under its own 256-bit key; that key only in the vault's key record (row above) | cryptography (pyca) | Yes (symmetric). The 1.8 upgrade gives each one a new key, so a key record or database backup from before it opens none of the current copies, with these exceptions, each named in the upgrade's summary: a photo the owner chose to keep on its old key (it didn't check out under a new one), a photo left on the old master key because that key wasn't given ("left"), a missing or damaged one, and a copy on a second vault location the upgrade couldn't bring onto the new key (a copy finished from the checked new copy beside it is not one) |
| Each backup's fingerprint, checked before a restore | SHA-256 of the sealed file | Python standard library | Yes |
| The deletion list (`deletions.json`) | each entry signed with HMAC-SHA-256, under a key kept in the database | Python standard library | Yes (symmetric) |
| Older records and backups from before the 1.8 upgrade | age, X25519: read only once the upgrade has run, never written again | age v1.4.0 (pyrage before 1.8.3; files made by every earlier release are tested to open) | No: read only |

The 1.8 upgrade also replaces the data key: every photo here is encrypted again under a new key, every photo sealed
into the vault gets a new key, every plain-folder session archive is sealed again to a new post-quantum session key,
and every earlier backup is sealed again to the new master key, at home and on the second location (see
[operations.md](operations.md#the-master-key-upgrade-18)).

What stays on the older X25519 kind after the upgrade, and why:
- Copies the app can't reach: a storage provider's saved versions of a file (S3 versioning), snapshots, and copies
  made earlier elsewhere. They keep the old seals until they expire or you delete them.
- Without the old master key at hand: sessions and photos already in the vault, and earlier backups, stay on it until
  you type it (a notice on every page says so).
- Anything the upgrade named as missing, damaged, or sealed to an earlier post-quantum key (a database restored from
  before an upgrade): left exactly as it was, and named in History.

## Signing in

| What | Protected with | Library | Post-quantum |
|---|---|---|---|
| Two-factor codes | TOTP (RFC 6238): HMAC-SHA-1, 6 digits, 30 seconds, the standard authenticator-app format | Python standard library | Not applicable (short-lived codes) |
| Recovery codes | kept only as scrypt hashes | Werkzeug | Yes |
| Confirming a new master key was saved | the key typed back whole, compared by SHA-256; the key itself is never kept | Python standard library | Not applicable |
| The sign-in cookie | a random session ID, signed with HMAC-SHA-1 (Flask's default) under a random key made at each start | Flask (itsdangerous) | Not applicable (ends at every restart) |
| A known browser | a random 32-byte token in an HttpOnly cookie; this machine keeps only its SHA-256 | Python standard library | Not applicable |
| The calendar link | a random 256-bit secret in the address; entry IDs are HMAC-SHA-256 under it | Python standard library | Not applicable |

## Delivered to clients

| What | Protected with | Where it runs | Post-quantum |
|---|---|---|---|
| Online galleries | AES-256-GCM, each file bound to its name. Key: PBKDF2-SHA-256 (600,000 rounds) of the passphrase (five words from 1,054), salted with the link's 256-bit secret and the gallery's ID | your web host keeps only ciphertext; the client's browser decrypts (WebCrypto) | Yes (symmetric) |
| A receipt a plugin's host script may seal to the studio key (Latens Arca's `signata-receipt.php`; the app's own host scripts seal nothing) | Signata: ECDH on P-384 with a one-time key, HKDF-SHA-384, AES-256-GCM, with PHP's own functions (PHP openssl_pkey_new, PHP openssl_pkey_get_public, PHP openssl_pkey_get_details, PHP openssl_pkey_derive, PHP openssl_encrypt, PHP openssl_get_cipher_methods) | the web host (PHP) | No: elliptic-curve |
| The key proof a gallery page sends its web host | the first 32 hex characters of SHA-256 of the link key; the host keeps only SHA-256 of the proof | the browser and the web host (PHP) | Not applicable |
| File names on the web host | SHA-256 of the plain name and the key proof | the app, the browser and the web host (PHP) | Not applicable |
| Proofs of work (after wrong guesses at a gallery; on every inquiry and print order) | SHA-256, 16 to 20 zero bits | the browser and the web host (PHP) | Not applicable |
| The gallery page itself | its script pinned by SHA-256 in its Content-Security-Policy | the client's browser | Not applicable |
| What the gallery page keeps in the browser | AES-256-GCM, entry names HMAC-SHA-256, both keys from the gallery key (HKDF-SHA-256) | the client's browser (WebCrypto) | Yes (symmetric) |
| A picks email from a gallery without PHP | a short fingerprint: HMAC-SHA-256 under a key from the gallery key (HKDF-SHA-256) | the client's browser and the app | Yes (symmetric) |
| A sealed card (SD or USB) | as an online gallery; key from the card code's 128 random bits (HKDF-SHA-256) | the client's browser, offline | Yes (symmetric) |
| Sealed files | AES-256-GCM per photo; key from a passphrase of 10 words (12 or 14 if you choose) with PBKDF2-SHA-512 (600,000 rounds) and a random 256-bit salt per file; each photo checked by SHA-384 | the client's computer, offline (WebCrypto) | Yes (no public-key cryptography at all) |
| A sealed file's fingerprint | SHA-384 of the whole file, printed on the letter, checked with `Get-FileHash` (Windows) or `shasum -a 384` (Mac) | the client's computer | Yes |
| The one-time collect link | a random 256-bit token in a Secure, HttpOnly cookie; the host keeps only its SHA-384; the page's script pinned by SHA-384 | your web host (PHP) | Not applicable (the file itself is encrypted) |

A sealed file's "Save all" builds a plain zip in the client's browser; the CRC-32 in it is the zip format's own error
check, not security.

## Sent back from browsers (sealed messages, LAS2)

The format is Signata, one of Latens Arca's ([sealed-format.md](sealed-format.md)). All use AES-256-GCM; the key comes from HKDF-SHA-384.

| What | Protected with | Post-quantum |
|---|---|---|
| Picks, drafts, a client closing their gallery | the gallery's link key only (HKDF-SHA-384) | Yes (symmetric) |
| Print orders | ECDH P-384 to your studio key, combined with the gallery's link key | The link key adds a symmetric lock: safe while the link stays private |
| Inquiries from your studio page | ECDH P-384 to your studio key | No: interim until browsers offer post-quantum key exchange |
| Plugin packages sealed to your studio | ECDH P-384 to your studio key | No: interim, as above |
| Messages from earlier versions (LAS1: ECDH P-256, HKDF-SHA-256) | read only, never written again; the web host refuses new ones from the 1.8.0 scripts | No |
| Inquiry rate limits on your web host | each sender kept only as HMAC-SHA-256 of its network, under a random key per install | Not applicable |

Your studio key is a P-384 key pair; the app keeps its private half only in the encrypted database (you can write
it out to a file of your own with `python -m vault.cli studio-key`, after the password and the two-factor code; it's
recorded in History). Its key ID is the first 8
bytes of its SHA-384. The older P-256 key is kept only to open LAS1 messages.

## Signing

| What | Signed with | Post-quantum |
|---|---|---|
| Plugin packages | ML-DSA-87 (FIPS 204), the only signature checked; every file listed by size and SHA-256 | Yes (ML-DSA) |
| The plugin list (Browse plugins) | ML-DSA-87 (FIPS 204) over its JSON in one fixed form (sorted keys, no spaces), its own context string; each package by SHA-256 | Yes (ML-DSA) |
| Release images | cosign keyless signatures and GitHub build attestations (Sigstore, ECDSA) | No: Sigstore's to upgrade |
| Release image digests (in the plugin list) | ML-DSA-87 (FIPS 204), the plugin list's signature over each release's index and platform digests (SHA-256); checked outside the app by `tools/verify_image.py` | Yes (ML-DSA) |

## Connections

| What | Protected with | Post-quantum |
|---|---|---|
| Your browser to your studio | TLS 1.3 only. Key exchange: X25519MLKEM768 or SecP384r1MLKEM1024 first, then ECDH P-384; never P-256 or X25519 alone. Certificate: ECDSA P-384, signed with SHA-384; its SHA-256 fingerprint is in the log | Key exchange yes when the browser offers it (current Chrome, Edge and Firefox do; Safari on macOS Monterey does not). Certificate no: browsers do not accept post-quantum certificates yet |
| Your studio to your web host (SFTP) | SSH: `mlkem768x25519-sha256` offered first (the default order of paramiko 5.1.0, the version the image pins; the app doesn't change it), so the key exchange is post-quantum when the server supports it. The app signs in with its own Ed25519 key (or a password). The server's host key is pinned by its SHA-256 fingerprint | Key exchange depends on your web host; sign-in no |
| Your studio to your web host (HTTPS checks) | TLS with the system's normal certificate checks, or a certificate you confirmed once, pinned by SHA-256 of its public key | Depends on your web host |
| Your studio to S3 storage | TLS; every request signed with AWS Signature Version 4 (HMAC-SHA-256), so the secret key never crosses the network | Depends on the provider |
| Your studio to a calendar service | TLS. Google: the service account's RSA key signs each token request (RS256, as Google requires). Microsoft: OAuth sign-in. CalDAV: an app password over HTTPS. Event IDs: HMAC-SHA-256 under a random salt | Depends on the service |
| Your web host to your clients | your web host's own HTTPS | Depends on your web host; everything on it is already encrypted |
| Notices to your phone (ntfy), and any alert sent by email | HTTPS to the notice server (an email goes through your mail provider as ordinary mail). Not end-to-end encrypted: the notice server, the topic's subscribers, and a mail provider can read what a notice says. So a notice is a doorbell: it never carries a client's name, an amount, a link or anything from your photos | No (and not needed: nothing private is in them) |

The TLS group list on your studio's own listener (the first row of this table) is set through OpenSSL directly, since
Python 3.13 can't set one. That relies on a structure offset inside CPython, so at every server start a self-test in a
separate process makes one real handshake with that offset and checks it. If the self-test fails, nothing is read by
offset: the groups stay OpenSSL's defaults, the log says so, and Require post-quantum connections can't be held there
(details in `gunicorn_tls.py`).

Where the app is the client (the web host, S3, calendars), it uses the image's OpenSSL 3.5, which offers
X25519MLKEM768 first and accepts what the other side supports.

## Random numbers

Every key, salt, nonce, token and passphrase comes from the operating system's secure random generator: Python's
`secrets` and `os.urandom` in the app, `crypto.getRandomValues` in browsers, `random_bytes` in PHP, and the age
program's own. Passphrases are drawn word by word with `secrets`, never typed or chosen by anyone.

## Libraries

| Library | Version in 1.8.0 | Used for |
|---|---|---|
| Latens Arca | 1.1.0 (from 2.0) | the sealed formats: photos at rest (Perennis), sealed messages (Signata), gallery files and passphrases (link files), sealed files (Absoluta). It has no cryptography of its own making either: in Python it uses cryptography (pyca) and `hashlib`, in browsers WebCrypto, on the web host PHP's own functions. The test above reads its code too |
| cryptography (pyca) | 50.0.2, with its own built-in OpenSSL 4.0.3 | AES-256-GCM, HKDF, ECDH P-384 and P-256, ECDSA P-384 certificates, ML-DSA-87, Ed25519, RSA (calendar tokens), and ML-KEM inside SSH |
| SQLCipher (the `sqlcipher3` package) | 0.6.5 (SQLCipher 4), built in the image from its source without library loading, on the system's OpenSSL | the database |
| age (the Go program) | v1.4.0, from the release commit, built with the age project's release recipe and Go 1.27.5 (reproducible: Go 1.27.0 gives the official programs byte for byte, and those carry Sigsum transparency-log proofs); checked by SHA-256 at build and before first use | ML-KEM-768 + X25519 keys and files, and the older X25519 ones |
| pyrage | 1.4.0 | making the password wrap (scrypt) only |
| paramiko | 5.1.0 | SFTP (SSH) |
| Python's `ssl`, `hashlib`, `hmac`, `secrets` | Python 3.13, with Debian's OpenSSL 3.5 | TLS, SHA-256/384/512, PBKDF2, HMAC, random numbers |
| Werkzeug | 3.1.9 | recovery code hashes |
| Flask, with itsdangerous | 3.1.3, 2.2.0 | the sign-in cookie's signature |
| Browsers' WebCrypto | the client's browser | everything a gallery page, sealed file or inquiry form does |
| PHP's `hash`, `hash_hmac`, `random_bytes` | the web host's PHP, 7.4 or later | the web host's checks |

Two copies of OpenSSL are in the image, and each is tracked:
- **Debian's** (used by Python's `ssl`, and by SQLCipher, which the image builds from source on it) is updated with every
  image build, and the image scans read it. A test (`tests/test_sqlcipher_openssl.py`, every build) checks that SQLCipher
  uses it and that it is no older than a pinned minimum.
- **cryptography's** is built into the `cryptography` package. It is checked through that package: pip-audit reports
  advisories against `cryptography`, and its makers publish one when their built-in OpenSSL needs a fix. A test (`tests/test_cryptography_openssl.py`, every build) fails if it is older than a pinned minimum.

## Not used

- No MD5.
- SHA-1 only in two places, where it is the standard and no collision resistance is needed: two-factor codes and the
  sign-in cookie's signature.
- RSA only for the key Google issues for its calendar token format.
- No homemade cryptography, and no script library in any page: pages use the browser's own WebCrypto.
- No algorithm choice inside a format: a new algorithm means a new format version.
