# The sealed formats

Lumen Aureum is security-focused: everything it keeps or sends is sealed with standard primitives, in one of four
formats, described in these docs so anyone can check them.

## The four formats, in plain words

- **Files kept at rest.** Photos (and later other files) the app keeps at home and in the vault: any size, sealed in
  pieces, each file under its own key. The format knows nothing of what the file is. See `docs/photo-format.md`.
- **Small sealed messages.** What a client's or visitor's browser sends back through your web host (picks, a draft,
  an inquiry, a print order, a client closing their gallery): sealed in the browser before it leaves the device, one purpose each, bound to the link
  it was sent from, size-capped per purpose. The host keeps only files it can't open. From 1.7 the same envelope also
  carries a plugin package sealed to one studio (purpose 05, below). This document.
- **Link files.** What a client's browser downloads from the web host to see a gallery (`manifest.bin`, `offer.bin`,
  the photo files and Download all pieces): no header, random names, sealed under the link key. Described below.
- **Sealed files.** One HTML file a client keeps and opens on their own computer, offline, with a passphrase from a
  mailed letter: the page that opens it and the photos, each sealed exactly as a link file. Described below.

The rule of thumb: kept at home, any size: the first. Small, travels, one purpose: the second. Downloaded by a client
from the web host: a link file. Delivered as one file the client keeps and opens offline: a sealed file. Too big for a
purpose's cap: not a small sealed message.

Their formal names (in these format docs only):

- LAP = Lumen Aureum Perpetuum: files kept at rest, in pieces.
- LAS = Lumen Aureum Sigillum: small sealed messages, one purpose each.
- Link files have no formal name.
- LAA = Lumen Aureum Arca: sealed files, one HTML file a client opens offline.

Not in any of the four: the database (SQLCipher, under the data key), the keyring and each photo's `.key` record
(standard `age`), backups and the deletion list (see `docs/security.md`), and the studio page, which is public by design.

A reference decoder written from these pages alone, for all three sealed formats, is in `reference/la_decode.py` (see `reference/README.md`).

## Links and link IDs

Everything a client or visitor reaches on the web host is a **link**: today a gallery, later a session's or an
event's page. Each link has its own folder on the web host, named by its **link ID**, and its own **link key**: 32 random
bytes that reach the client after the "#" of the link (which browsers never send to any server). A link's ID and key
are made at random for it alone, never derived from a client's, a session's, or anything else's ID or key, and a link ID
is not a session ID.

The part after the "#" is a URL query string: `k=<link key>`, then `&c=1` when the page must ask for a passphrase
(`https://<host>/<link ID>/#k=...&c=1`). The link key is its 32 bytes in base64url without padding (43 characters). The
page reads the parameters with the browser's `URLSearchParams`, decodes `k` as base64url (padding is optional), and
takes it only when it is exactly 32 bytes. For a gallery with a passphrase, the key in the link is the link secret
(the salt of the passphrase key, "Link files" below); the key that opens the files is derived from it and the
passphrase, and is never in the link.

A link ID is 25 characters: its **kind** letter, "-", then 23 characters from `A-Z a-z 0-9 - _` (a fresh 17-byte random
value in base64url). The kinds:

| Kind | Meaning | Purposes it can carry |
|---|---|---|
| `g-` | a gallery | picks, draft, print-order |
| `s-` | a session | reply |
| `e-` | an event (reserved) | none yet |
| `c-` | a client (reserved) | none yet |
| `t-` | a team (reserved) | none yet |

- The kind is part of the ID's bytes wherever the ID is bound (below): it is never stripped, so a message sealed for one
  kind of link can never be taken for another.
- The alphabet has no ".": a link ID never ends like a plugin's own folder on the host (those end ".d").
- No ID made before 1.4 can have this shape: those were Python's `token_urlsafe` output, whose length is never one more
  than a multiple of four, and 25 is. The 1.4 update moved every gallery to a new `g-` link ID; its old folder keeps
  only a page that sends the browser on to the new one (a script that keeps the "#" part, so the link key carries
  across), for the rest of that gallery's life. Since then every ID follows the one rule above.
- An empty ID (a studio inquiry, which comes from the public studio page, not from a link) is bound by its purpose
  alone.

The word "gallery" in a few byte strings of the formats (the associated data of link files, `lumen-aureum-gallery:<file
name>`) is historical: those bytes are part of the cryptography and do not change with the names. So is the settings
key `gallery_host` (in `storage.json` and exported settings files), which names the web host: a stored key, kept as it is.

## Small sealed messages (LAS2; LAS1 read only)

Two versions exist. **LAS2** (from 1.8) is what everything seals: the studio key is P-384 and the key derivation
HKDF-SHA384. **LAS1** (1.4 to 1.7, P-256 and HKDF-SHA256) is read only: nothing seals it any more, the web host's
scripts from 1.8.0 refuse a new one (E_VERSION, below), and envelopes already kept still open. LAS2 is LAS1 with three changes, described under "LAS2" below; everything else in this
section (layout, purposes, item IDs, checking, transport) is the same for both, and is written for LAS1 first because
that is where it was defined.

The LAS1 test vectors are in `tests/vectors/sealed-v1.json` (frozen; read only), the LAS2 ones in
`tests/vectors/sealed-v2.json` and `tests/vectors/sealed-v2-plugin.json`; each file is passed by the three implementations:
`sealed.py` (the app), `plugins/sealed_assets/sealed.js` (the browser; the gallery page and the inquiry form carry
exact copies) and `plugins/sealed_assets/sealed.php` (the web host, which only checks shape and never holds a key).

### Primitives

Only standard primitives that the app, every current browser (WebCrypto), and the `cryptography` library already
offer: AES-256-GCM (96-bit nonce, 128-bit tag), HKDF-SHA256 (RFC 5869, 32-byte output), ECDH on P-256 with a one-time
key (the shared secret is the 32-byte x-coordinate), SHA-256, and the platform's random number generator. No new
dependency. HPKE (RFC 9180) describes the same idea; it is not used because neither browsers nor PHP offer its P-256
suite today, so it would have to be assembled by hand.

### Layout

All integers are single bytes; there is no padding and nothing after the ciphertext.

```
offset   size   field
0        4      magic "LAS1": the format and its version
4        1      mode: 01 link, 02 studio, 03 studio+link
5        1      purpose code
6        1      N, the length of the link ID: 0 in mode 02, 25 otherwise
7        N      link ID: its kind letter, "-", 23 of A-Z a-z 0-9 - _
--- modes 02 and 03 only ---
7+N      8      kid: the first 8 bytes of SHA-256 of the recipient's public key (65 bytes, uncompressed)
15+N     65     epk: the sender's one-time P-256 public key, uncompressed
--- all modes ---
H        12     nonce (H = 7+N in mode 01, 80+N in modes 02 and 03)
H+12     L+16   AES-256-GCM ciphertext of the plaintext (at least 1 byte), then the tag
```

The **binding** is bytes 0 to 7+N (magic, mode, purpose, N, link ID with its kind); the **header** is everything
before the nonce. Every purpose's plaintext is one UTF-8 JSON object with its own `"v"` field and its own **item ID**.

### Purposes

| Code | Name | Mode | Link kinds | Largest envelope | Item ID | Sealed by | Opened by |
|---|---|---|---|---|---|---|---|
| 01 | picks | link | g | 262144 bytes | `id` | the gallery page | the app, the gallery page |
| 02 | draft | link | g | 262144 bytes | `id` | the gallery page | the app, the gallery page |
| 03 | inquiry | studio | none (no ID) | 16384 bytes | `id` | the studio page's form | the app |
| 04 | print-order | studio+link | g | 65536 bytes | `oid` | the gallery page | the app |
| 05 | plugin | studio | none (no ID) | 25165824 bytes | `id` | a plugin publisher's tool | the app |
| 06 | close | link | g | 1024 bytes | `id` | the gallery page | the app |
| 07 | reply | studio+link | s | 16384 bytes | `item` | a page on a session link | the app |
| 08 | receipt | studio | none (no ID) | 2048 bytes | `for` | a host script | the app |

Purpose 05 (added in 1.7; LAS2 from 1.8, to the P-384 studio key) is a plugin package sealed to one studio's key, so it can be kept on any host without
anyone else reading it. Its plaintext is `{"v":1,"id":"<32 hex>","package":"<base64 of the plugin's zip>","pad":"<zero
or more 0>"}`; `pad` only sets the envelope's size (a publisher pads it to look like any other file on the host) and is
not read. It is opened by the app alone, which then checks the package's signature and every file's hash as for any
plugin (`plugin_install.py`). The browser and web host libraries don't carry it, so they refuse it (E_PURPOSE), and the
host's scripts never store one. Its vectors are in `tests/vectors/sealed-v2-plugin.json` (LAS2) and
`tests/vectors/sealed-v1-plugin.json` (LAS1, read only), beside the frozen `sealed-v1.json` (which keeps the table of 1.4).

Purpose 06 (added in 1.8) is the client closing their own gallery. Its plaintext is `{"v":1,"id":"<32 hex>","at":"<ISO
time>","gen":"<16 hex>"}`: `gen` is the gallery's generation, which the gate gives a visitor holding the key and which
the app changes whenever the gallery goes back online, so a close sent before can never close it again. The gallery
page seals it, the host's `close.php` checks its shape and keeps it, and the app opens it. It exists only as LAS2 (it
came after LAS1 was made read only): its vectors are in `tests/vectors/sealed-v2.json` with the other gallery
purposes, and all three libraries run them.

Purposes 07 and 08 (added in 1.9) are a client's reply on a session link (`s-`) and the host's receipt for it. A reply is
sealed by a page on a session link to the studio key with that link's key mixed in (studio+link, as a print order is on
a gallery link), so only the app opens it and only for that link; its plaintext is `{"v":<n>,"item":"<32 hex>",...}`,
the rest set by what the page asks. A host script checks a reply's shape and keeps it unread. A receipt is what that
host script noted when it took a reply in, sealed by the host script itself to the studio key (studio mode: the host
holds no link key), so it is never kept readable on the host: `{"v":1,"for":"<SHA-256 hex of the reply envelope>",
"from":"<the address the reply came from>","fwd":"<any forwarded-for header, as sent>","at":<the host's time, Unix
seconds>}`. The app pairs a receipt with its reply by `for`; the host could write any receipt it likes, so a receipt says
only what the host reported. Their vectors are in `tests/vectors/sealed-v2-reply.json` (LAS2 only), and all three
libraries run them.

A purpose has exactly one mode and a fixed set of link kinds. Codes are never reused; 00 and 80 to FF are never valid.
A new purpose, or a purpose for a reserved kind, is an addition to this table and the vectors, not a new version.

### Item IDs

Every payload carries an item ID: 32 lowercase hex characters, 128 random bits from the browser that sealed it (`id`;
print orders have always called theirs `oid`). The web host can hand the app the same item twice, drop one, change
their order, or put an older one back in place of a newer one; it can't make a new one. So the app takes each item in
once, by its ID, and an item older than the newest it has taken in for the same link and purpose never replaces it. A
payload without a valid item ID is not read. (Picks and drafts carried over from 1.3 by the 1.4 update had none: the app
gave each one made from its own bytes when it sealed them again.)

Opening an envelope (`open_link`, `open_studio` in `sealed.py`; `openLink` in `sealed.js`) returns its plaintext
bytes and nothing more: it checks the envelope (the steps below) and the tag, never the payload. Reading the bytes as
one UTF-8 JSON object, its `"v"`, its item ID and its other fields comes after, in the code that takes the item in;
a payload that fails there is not read, and has no error code of this format.

### Keys

```
info  = "lumen-aureum sealed" 00 || binding
AAD   = header
nonce = 12 fresh random bytes for every envelope

mode 01 link:          key = HKDF-SHA256(ikm = K,       salt = empty,      info)
mode 02 studio:        key = HKDF-SHA256(ikm = Z,       salt = epk || rpk, info)
mode 03 studio+link:   key = HKDF-SHA256(ikm = Z || K,  salt = epk || rpk, info)
```

K is the link key (the 32 bytes in the client's link, or the key derived from the link and the passphrase). rpk is the
recipient's public key (the studio's), epk the sender's one-time public key, made for that one envelope and then
discarded; Z is their ECDH shared secret. An empty salt is the RFC 5869 default (32 zero bytes). Mode 03 feeds the
key-agreement secret followed by the link key into HKDF, the "hybrid" input of NIST SP 800-56C rev. 2.

What this gives:
- **Bound to its purpose and its link, twice.** The binding (with the link's kind) is in the key derivation and in the
  associated data, so a draft can't be opened as sent picks, one link's picks can't be passed off as another's, and a
  purpose can't be carried by a kind of link it doesn't belong to.
- **No host or address inside.** A link moved to another host keeps working, and the app may copy an envelope between
  hosts byte for byte.
- **Each purpose and link has its own key**, derived from the link key; link files use the link key directly and are
  unchanged.
- **Mode 03**: only the app can open it (it needs the studio's private key), and only someone holding the link could
  have made it; the host, which knows the public key, can't invent one, and someone who later holds the link can't read
  it back.
- In mode 01 the key is fixed per purpose and link and nonces are random; the usual limit of 2^32 messages per key is
  about 200 years of drafts saved every 1.5 seconds.

### Checking

Every implementation checks in the same order and stops at the first failure, so all three give the same answer. The
inputs are the envelope, the purpose expected, the link ID expected ("" for a studio purpose), and optionally the key ID
expected.

| Step | Test | Error |
|---|---|---|
| 1 | shorter than 4 bytes | E_SHORT |
| 2 | bytes 0 to 2 are not "LAS" | E_MAGIC |
| 3 | byte 3 is not "1" or "2" | E_VERSION |
| 4 | longer than the purpose's largest envelope | E_LONG |
| 5 | shorter than 7 bytes | E_SHORT |
| 6 | mode is not 01, 02, or 03 | E_MODE |
| 7 | purpose byte is not the expected purpose's code | E_PURPOSE |
| 8 | mode is not the purpose's mode | E_MODE |
| 9 | N is not 0 (mode 02), or not 25 (modes 01, 03) | E_SCOPE |
| 10 | shorter than 7 + N | E_SHORT |
| 11 | a link ID byte outside the allowed set, no "-" after its kind letter, or another link ID than expected | E_SCOPE |
| 12 | the link's kind is not one the purpose belongs to | E_KIND |
| 13 | shorter than the header, the nonce, and 17 bytes | E_SHORT |
| 14 | modes 02, 03: epk does not start with 04 | E_POINT |
| 15 | modes 02, 03, when a key ID is expected: another key ID | E_KID |

The web host adds two more tests. From the 1.8.0 host scripts it takes only LAS2: a LAS1 envelope that passes the
steps above is refused (E_VERSION). The release's refit puts the 1.8 pages and scripts up together, so no page it
serves seals LAS1 any more; the app still opens the LAS1 messages it already kept. And if the ciphertext is 64 bytes
or longer and more than 85% of its bytes are printable text, it is refused (E_TEXT), so the scripts can't be used to
park readable text. The host checks a message
against its own folder's name, so a message sealed for a link of the wrong kind is refused there too.

Opening (the app, all modes; the browser, mode 01 only) then needs a private key for the key ID (E_KID), a valid point
for epk (E_POINT), and a tag that verifies (E_AUTH). E_AUTH covers a wrong key, a wrong link, a changed header, and
changed ciphertext alike. Sealing refuses an unknown purpose, an ID that isn't a link ID (E_SCOPE), a link of a kind the
purpose doesn't belong to (E_KIND), an empty or oversized plaintext, and a key of the wrong size or shape.

### Transport and storage

- **Sent** as one form field, `d`, in an `application/x-www-form-urlencoded` POST: base64url without padding. Decoding
  first refuses a string longer than the purpose's largest envelope can encode to, ceil(4 x cap / 3) characters
  (E_LONG; 349526 for picks and drafts, 21846 for an inquiry, 87382 for a print order, 33554432 for a plugin, 1366 for
  a close), before anything else; then (E_ENCODING) an empty string, any other character (no `=`, `+`, `/` or white
  space), a length leaving a remainder of 1 when divided by 4, and a string that isn't the exact re-encoding of its
  bytes. All three libraries (`sealed.py` `decode`, `sealed.js`, `sealed.php`) apply the same limit.
- **Kept** (on the host, and the copies the app keeps of the client's picks) as the raw bytes, in a file whose name ends
  `.las`: `<link ID>/picks.las`, `<link ID>/draft.las` (and from 1.6 each device's own `picks-<device>.las` and
  `draft-<device>.las`, `<device>` being 16 random hex also sealed in the payload as `d`), `inquiries/<sender>-<content>.las`,
  `<link ID>/orders/<content>.las`.

### Test vectors

`tests/vectors/sealed-v1.json` holds the link kinds and the purpose table, the shared keys, valid envelopes (with every
intermediate value: info, salt, key input, key, associated data), invalid ones with the answer each step must give
(check, host check, open), and transport strings. It is frozen with the release that ships it: a test pins its
SHA-256, and a later version adds a new file. Its check, host check and open columns are 1.4's, written for a reader
that knew only LAS1. Two of them read differently today. The host check: from 1.8.0 every LAS1 envelope that passes the
shape check is E_VERSION at the host, and the tests read the column that way. And an envelope relabeled `LAS2` there
(check: E_VERSION) is E_VERSION only to a LAS1-only reader: a reader that knows LAS2 passes step 3 and refuses it later,
when the LAS2 key derivation doesn't open it (E_AUTH). `sealed-v2.json` (LAS2) has the same shape, with P-384 keys, and adds the
downgrade cases: LAS1 envelopes (sealed-v1.json's own) relabeled `LAS2` or opened with the P-384 key, and LAS2 ones
relabeled `LAS1`. Python seals every LAS2 vector byte for byte, and so does `sealed.js` in Node and in Chromium,
Firefox and Safari (WebCrypto: three independent implementations of P-384, HKDF-SHA384 and AES-GCM); LAS1 vectors are
now only checked and opened, and sealing to their P-256 key must be refused.

### LAS2: P-384 (from 1.8)

LAS2 differs from LAS1 in exactly these ways, and in nothing else:

| | LAS1 (read only) | LAS2 |
|---|---|---|
| magic (bytes 0 to 3) | `LAS1` | `LAS2` |
| studio key, and the one-time key | P-256 | P-384 |
| epk (modes 02, 03) | 65 bytes, uncompressed | 97 bytes, uncompressed (04, x, y; 48 bytes each) |
| header H (nonce offset), modes 02, 03 | 80 + N | 112 + N |
| ECDH shared secret Z | 32 bytes (x-coordinate) | 48 bytes (x-coordinate) |
| key derivation | HKDF-SHA256 | HKDF-SHA384 (an empty salt, mode 01, is 48 zero bytes) |
| kid | first 8 bytes of SHA-256 of the 65-byte key | first 8 bytes of SHA-384 of the 97-byte key |

The binding includes the magic, so the info and the associated data differ between versions; the label, the modes,
purposes, link IDs, item IDs, size caps, the order of the checks and the error codes are LAS1's. The AES-256-GCM key
is 32 bytes in both. Only standard primitives, all in WebCrypto in every current browser and in `cryptography`.

```
mode 01 link:          key = HKDF-SHA384(ikm = K,       salt = empty,      info)
mode 02 studio:        key = HKDF-SHA384(ikm = Z,       salt = epk || rpk, info)
mode 03 studio+link:   key = HKDF-SHA384(ikm = Z || K,  salt = epk || rpk, info)
```

**Which purposes:** all of them. Inquiries (the one purpose that rests on the studio key alone) are why LAS2 exists;
print orders and plugin packages seal to the same studio key, so they move with it; picks and drafts have no public key
(mode 01, the link key alone), and move to LAS2 so that no code anywhere still seals LAS1 (their only change is
HKDF-SHA384).

**Sealing:** `sealed.py` and `sealed.js` seal LAS2 only. A studio key that is not a 97-byte P-384 point (a P-256 key
from before 1.8) is refused when sealing (E_KEY); there is no LAS1 sealing code left in the app or the pages.

**Opening:** the app opens either version; the gallery page opens mode 01 envelopes of either version (a draft or
picks a client sent before the update). The app keeps the older P-256 studio key (setting `site_inquiry_key`) beside
the P-384 one (`studio_key_p384`) only to open what was sealed to it; a key opens only envelopes of its own version (a
P-256 key filed under a LAS2 envelope's key ID, or the reverse, is E_KID), so a LAS1 envelope relabeled `LAS2` (or the
reverse) never opens: it fails the shape, the key ID, the point or the tag (the las1-* and las2-* cases in
`sealed-v2.json`). The host checks the key ID of the current key, so after the studio page is uploaded again, a page
cached from before can no longer leave a LAS1 inquiry there; and from the 1.8.0 host scripts it refuses every new LAS1
envelope, of any purpose (E_VERSION).

**The studio key, without the app.** The app keeps the studio's private keys in its database (encrypted under the
data key): the P-384 key as a PEM-encoded PKCS#8 private key, unencrypted inside the database (setting
`studio_key_p384`), and the older P-256 key the same way (`site_inquiry_key`). To open sealed messages without the app
(an inquiry, a print order), the owner writes the key out with the command line, which asks for the password (or the
master key) and the two-factor code first:

```
python -m vault.cli studio-key studio-p384.pem            the P-384 key (LAS2)
python -m vault.cli studio-key studio-earlier.pem --older every earlier key: the P-256 key of 1.3 to 1.7 (LAS1)
                                                          and any kept after it, each labeled
```

It writes a History line ("Studio message key exported to a file"; never the file's name), and writes a new file only (never over another), readable by the owner alone, holding the
PEM text (`-----BEGIN PRIVATE KEY-----`). With `--older` the file holds every earlier key, each PEM block after one
comment line naming it, its curve and its key ID (`# Lumen Aureum earlier studio key 1 of 2: ...`); the reference
decoder reads every block of a file given with `--studio-key`, and OpenSSL reads the first. Any tool that reads PKCS#8 PEM (OpenSSL, `cryptography`, the reference decoder) can use it. The
file opens everything sealed to the studio: keep it as safe as the master key and delete it afterwards. With no
install at all, `vault.cli restore` and the master key give a data folder (`crm.db` and `keyring.json`) to run it on,
with `CRM_DB` set to that `crm.db` and the master key given when it asks.

**Not post-quantum.** P-384 is a short-term step away from P-256 (the larger standard curve, for the interim where
post-quantum is not yet possible); a quantum computer breaks it as it breaks P-256. Modes 01 and 03 also rest on the
link key (symmetric, 256 bits), which a quantum computer does not break; mode 02 (inquiries, plugin packages) rests on
the studio key alone. See `docs/security.md`, "Post-quantum readiness".

### Signatures, later

LAS (LAS1 and LAS2) carries no signature. A later purpose that records a signature (a client signing an agreement) must carry, inside
its payload, the SHA-256 of the exact link file that was signed (the agreement as the client's browser downloaded it),
so what was signed can never be argued about afterwards. A real digital signature would be a layer on top, not part of
this format.

### A later version

A new version is a new magic (the next is `LAS3`) and a new vectors file; there is no algorithm choice inside a
version and no negotiation. A reader picks its code path from the magic and refuses what it does not know (E_VERSION). The app, the
host's check, and the pages learn a new version in one release, with the host scripts going up before the page that
seals with it. Stored envelopes are never rewritten in place: they are carried over as new files beside the old ones,
checked, and the old ones removed last, as the 1.4 update did for the forms before this one. What would not fit LAS2
without a new mode or version: anything sealed for more than one recipient at once (a new mode), large uploads (those
go to the web host as files and are kept at home in the at-rest format), post-quantum keys (`LAS3`: a standardized
ML-KEM construction, once every browser LA supports has it in WebCrypto; no homemade combiner, no script library).

## Link files

What a client's browser downloads from a link's folder: `manifest.bin` (what the gallery holds), `offer.bin` (print
prices and the studio key for print orders), the photo files and Download all pieces (`<24 hex>.bin`). Each is a
12-byte nonce, then AES-256-GCM under the link key directly, with `lumen-aureum-gallery:<the file's own name>` as
associated data (the word "gallery" there is historical, see above), so a host can't serve one file in place of
another. The page itself and its scripts are public code, not sealed. A passphrase gallery's link key is
PBKDF2-SHA256(the passphrase, salt = the link's 32-byte secret followed by the gallery's ID, 600000 rounds); a gallery
that moved to its link ID in 1.4 keeps salting with the ID it had (its page names it, `data-cws`), so its link and
passphrase open the same key as before. `tests/vectors/gallery-codeword.json` has the vectors.

Expected later: documents a client reads from a link, and video files. A gallery delivered without a web host
already uses these same files: the sealed card (`docs/security.md`, "The sealed card") and sealed files (below).

## Sealed files (LAA)

A sealed file is one UTF-8 HTML file that holds both the page that opens it and the photos. The client opens it on a
computer, with no internet, and types the passphrase from the letter the studio mailed; the photos are decrypted on
that computer only. It is made by `arca.py` (`build_arca`, `build_set`); the page script is
`plugins/gallery_assets/arca.js` with the passphrase block copied, at build time, from the gallery page
(`viewer.html`, between `// passphrase.js begin` and `// passphrase.js end`), and the page's styles are the gallery
page's own. Nothing in it is new cryptography: every sealed block is a link file, and the key is the gallery's
passphrase key with SHA-512 in place of SHA-256. There is no public-key cryptography in a sealed file; its algorithms
are AES-256, SHA-384 and SHA-512 only, so nothing in it depends on a curve or on anything a quantum computer is
expected to break. `tests/vectors/arca-v1.json` holds the vectors (key, fingerprint, and a complete file's
sealed blocks), checked in Python and in the browser. `tests/vectors/arca-v1-extra.json` (1.8.0, made by
`tools/make_arca_vectors.py --extra`) adds the normalization vectors; ONE complete sealed file, the fixed page of the
release that made it in front of `arca-v1.json`'s own header and blocks, with its length and fingerprint (the app's
writer makes exactly those bytes from the vector's salt, id and nonces); and files a reader must refuse, made from it
(cut short, blocks missing, extra, reordered or swapped, an altered tag, a header in another form or with other
values, a photo's length or SHA-384 or the manifest's counts not matching), each saying whether a reader finds it
from the layout, a tag, or the manifest.

### Layout

The file is exactly, in this order, with LF line endings:

```
<!DOCTYPE html> ... </style> ... <script>PAGE SCRIPT</script>\n         the fixed page: the same bytes in every file
<script id="laa-head" type="application/json">HEADER</script>\n
<script id="laa-m" type="application/octet-stream">BASE64</script>\n    the sealed manifest
<script id="laa-0" type="application/octet-stream">BASE64</script>\n    photo 0
...
<script id="laa-N-1" type="application/octet-stream">BASE64</script>\n  photo N-1
```

The file ends with the last photo's line: nothing follows it, and a reader refuses a file with anything more.

**Where the fixed page ends.** The fixed page is every byte before the first occurrence of `<script id="laa-head"`;
the page never contains that text, nor `<script id="laa-` at all (`arca.page_prefix` refuses to make one that does), so
a reader finds the header line by searching for it. From there every line is exactly one of the lines above, in that
order, each ending in one LF.

**How a reader checks the layout** (`arca.parse_arca`; the reference decoder): the header line matches the header
below exactly; then exactly the blocks `laa-m`, `laa-0` ... `laa-<count - 1>`, in that order, none missing, none
repeated, none extra; each block's text is standard base64 that decodes to at least 29 bytes (a nonce, a tag and one
byte); and the file ends right after the last block's line. A reader may take a copy whose line endings were all
changed to CRLF on the way as the same layout (`arca.parse_arca` does; its fingerprint is then not the letter's).
The page inside the file reads its blocks by their ids from the browser's own parse of the HTML, so it opens such a
copy too; it checks the header's values but not the layout; every block it uses still has to pass its tag, and every photo its
length and SHA-384.

- **The fixed page** carries the policy `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline';
  img-src blob:; font-src data:; base-uri 'none'; form-action 'none'`, as one tag in its `<head>`, exactly
  `<meta http-equiv="Content-Security-Policy" content="POLICY">` with the policy above as POLICY (the only
  Content-Security-Policy in the page). There is no `connect-src`, so the page can't
  fetch or send anything, and nothing else may load. The title is always "Sealed photos". There is no script hash:
  whoever could change the script could change the policy too, and a hash would break a file whose line endings
  changed. The page script contains nothing that needs HTML escaping (no `</script`, no `<!--`). A theme font, when
  used, is inside the page's styles as a `data:` URL. Nothing from the studio or the client is ever outside a sealed
  block: the clear part of the file is this fixed page, numbers, fixed words, base64url and base64.
- **The header** is one JSON object, exactly these fields in this order:
  `{"laa":1,"part":P,"parts":N,"id":"<22 base64url>","salt":"<43 base64url>","kdf":"pbkdf2-sha512","rounds":600000,"count":C}`.
  It is written compact, exactly as shown: no space or line break anywhere, numbers in plain decimal with no leading
  zeros, ASCII only. P and N are 1 to 9999 with P no more than N; C is 1 to 9999999. `laa` is the format version.
  `kdf` and `rounds` name the key derivation (below); a reader refuses any other value, and any other form of the
  header. `id` is 16 random bytes and `salt` 32 random bytes, both fresh for every file (so every file has its own
  key), each written in base64url without padding (`A-Z a-z 0-9 - _`; 22 and 43 characters). `count` is the number of
  photos.
- **Each block** is a link file in standard base64 (with padding, no line breaks): a 12-byte nonce, then AES-256-GCM
  under the file's key, with `lumen-aureum-gallery:<block name>` as associated data (`lumen-aureum-gallery:laa-m`,
  `lumen-aureum-gallery:laa-0`, ...). The block's name is bound to its content, so blocks can't be swapped or
  reordered, and a block from another file doesn't open (another key).
- **The manifest** (`laa-m`) is JSON: `{"v":1,"part":P,"parts":N,"set":"<22 base64url>","title":"...","items":[...]}`,
  each item `{"n":name,"s":bytes,"w":width,"h":height,"sha":"<SHA-384 of the photo's plain bytes, 96 hex>"}`, in the
  order shown, written compact like the header (non-ASCII characters escaped as `\uXXXX`). `set` is the same random
  value in every part of one set. `v` is 1, and `part`, `parts` and the number of items must match the header. Each
  photo block holds the JPEG bytes exactly as the studio made them; a reader checks each one's length against its `s`
  and its SHA-384 against its `sha`, and refuses the photo if either differs (`arca.open_arca` and the page both do).
- **A photo's name** (`n`) is what the client's computer saves it as, never a path: 1 to 255 characters, no `/` or `\`,
  no control character (U+0000 to U+001F, U+007F), no zero-width or text-direction character (U+200B to U+200F,
  U+202A to U+202E, U+2066 to U+2069), and it never starts with a dot (so it is never `.` or `..`). The app's writer
  refuses any other name (`arca.name_ok` in `build_arca`), and the session's maker passes every name through
  `arca.item_name` first, so a name kept in the database from long ago (before upload names were cleaned) still
  gives a safe one. A reader that saves photos must still treat `n` as untrusted text and make it safe for its own
  system: the page drops `\ / : * ? " < > |`, control, zero-width and text-direction characters and leading and
  trailing dots and spaces, keeps 120 characters, ends it in `.jpg` and keeps names apart (`fileName` in `arca.js`).

### Key

```
key = PBKDF2-HMAC-SHA-512(norm(passphrase), salt = the header's salt (32 bytes) || the header's id (ASCII), 600000)
      -> the first 32 bytes
```

`norm` is the gallery's, defined once under "Passphrase normalization" below. This is the passphrase key of a gallery (`codeword_key`), with the file's salt where a
gallery's link secret goes, the file's id where the gallery ID goes, and SHA-512 where a gallery has SHA-256 (a larger hash for a
file kept for years; galleries keep SHA-256 until their own next version). In the
browser it is WebCrypto's PBKDF2 with `hash: "SHA-512"`. Unlike a gallery there is no link secret: whoever has the
file can try passphrases offline, at the cost of 600,000 rounds a try. That is why a sealed file's passphrase is 10
words by default (about 100 bits), 12 or 14 optional (about 120 or 140 bits; Settings, "Passphrase length", never
fewer than 10), from the gallery word list (1,054 words), each drawn on its own, never typed or chosen (`ARCA_WORDS`
and `ARCA_WORD_CHOICES` in `arca.py`). The length is fixed when the session is switched to sealed file delivery. The
passphrase is the file's real key strength; even the default's 100 bits are out of reach of any classical
attacker, and of a quantum one too (Grover's search would still need about 2^50 sequential tries of 600,000 rounds
each). A wrong passphrase fails the manifest's tag; the page says only "That passphrase doesn't open this file".

### Passphrase normalization

One definition, for a gallery's passphrase (`docs/photo-format.md`, "Galleries with a passphrase") and a sealed
file's. It is what the code does: `norm_codeword` in `plugins/gallery.py` (the app, and `arca.arca_key`), and
`normWord` in the gallery page (`viewer.html`, between `// passphrase.js begin` and `// passphrase.js end`; the sealed
file's page carries a copy of that block, made at build time, so the two pages cannot differ). In order:

1. Unicode normalization form NFKC.
2. Remove every U+200B, U+200C, U+200D (zero-width space, non-joiner, joiner), U+2060 (word joiner), U+FEFF (zero-width
   no-break space) and U+00AD (soft hyphen).
3. Replace every run of one or more of these characters with one space (U+0020): U+0000 to U+0020, U+007F to U+00A0,
   U+1680, U+2000 to U+200A, U+2028, U+2029, U+202F, U+205F, U+3000. (These are the control characters and every
   character Python's `str.isspace` or JavaScript's `\s` counts as a space, but U+FEFF, which step 2 removed.)
4. Remove a space at the start and at the end.
5. Lowercase with Unicode's default full lowercase mapping (Python `str.lower`, JavaScript `toLowerCase`).
6. Encode as UTF-8: these are the bytes PBKDF2 takes.

So " ALOE", a no-break space, " bamboo" and a line break give the same key as "aloe bamboo". An empty result counts as no passphrase: the
gallery's code then uses the link's key alone (which opens no gallery that has a passphrase), and a sealed file refuses
it. The normalization vectors in
`tests/vectors/arca-v1-extra.json` exercise every step, and run in Python and in the page's own block.

### Fingerprint

The fingerprint is the SHA-384 of the whole file, every byte exactly as the client receives it, written as 96
lowercase hex characters. It is what the tools already on the client's computer print for the file:

```
Windows (PowerShell, or Terminal):  Get-FileHash -Algorithm SHA384 "Sealed photos.html" | Format-List
Mac (Terminal):                     shasum -a 384 "Sealed photos.html"
```

(Get-FileHash prints capitals; case doesn't matter. `| Format-List` matters: without it PowerShell prints a table
that cuts the hash short with "..." in a window of the usual 120 columns.) The studio computes it over the final bytes when it makes the
file and keeps it (`arca_files.fingerprint`); the letter prints it in full, as 12 groups of 8 characters on two lines,
with the commands above under "Check your file": the fingerprint the command prints must match the letter's exactly; if it doesn't, the
file may have been replaced on the way, and the client is told: STOP, do not type the passphrase, ask for a replacement. The
check is a numbered step before the passphrase; the one-time collect is a second signal.
Its first two groups are the short form that names the file in History and on the letter; the short form is never a
check on its own. The file carries no fingerprint of its own and the page shows none: a forged file could show any
fingerprint at all, so only the letter's copy, checked against the file's bytes by a tool other than the file, counts.
Making a different file with the same SHA-384 is out of reach of any known attack, classical or quantum.

### Parts

A set too large for one file is split, in order, into parts that each stay under the safe size (`ARCA_PART_BYTES` in
`arca.py`); a photo is never split. Every part is a complete sealed file with its own salt, id, key and fingerprint
(the SHA-384 of that part's file),
opened by the same passphrase. Each set after a session's first gets a new passphrase (from 1.8.0), so the letter of
an earlier set never opens a newer one.

### The collect on the web host

A set sent by collect link waits in its own folder `c-<22 random>/` on the web host: `arca-<n>.bin` per part,
`state.php` (it begins with PHP's exit line, so fetching it shows nothing), `collect.php` (the only way in) and an
`.htaccess` that refuses every other name. Collecting a part renames it to `claimed-<n>-<16 hex>.bin`, the 16 hex being
the start of the SHA-384 of the collector's token.

- **The token's way, and only that way.** The token reaches the collector's browser in a Secure, HttpOnly,
  SameSite=Strict cookie. Only when the browser sent no cookie with the collect (it refuses cookies) does the token go
  in the address instead (`?t=`). The state notes which way each part's token went (`m<n>=cookie` or `m<n>=url`), and a
  part collected the cookie way never accepts a token from the address, with or without the cookie (outside review,
  1.8.0). A part collected before the note keeps accepting `?t=` as it did. The note goes with the token: once the
  part's token is dropped (an hour after it was done, a day after an unfinished collect), so is its note.
- **HTTPS, as the server says it.** `collect.php` answers only over HTTPS, and it learns that only from the web
  server's own variables (`HTTPS`, `REQUEST_SCHEME`, `SERVER_PORT` 443). It never reads `X-Forwarded-Proto`,
  `X-Forwarded-SSL`, `CF-Visitor` or `Forwarded`, since a client can send any of them. Behind a proxy or CDN, the
  host must be reached over HTTPS from the proxy too (on Cloudflare, SSL mode Full (strict)); Setup's check for sealed
  files fails otherwise.
- **The lock and the state.** Every change to the state is made under a lock and written whole. If the lock can't be
  taken or the state can't be saved, nothing is collected or changed and the answer is 503 with "try again in a
  minute"; a collect whose state can't be saved puts the part back first.
- **"Collected" means sent, not received.** A part counts as collected once the script has sent every byte of it at
  least once. Behind a proxy or CDN that buffers the answer, the script can finish sending while the client's browser
  never got the whole file. The client can resume in the same browser while the collect lasts (a day for an
  unfinished one, an hour after it is done), which covers a dropped download; after that, make a new sealed file.
- **Taking a set down.** When a set is replaced, its collect ends, or the client is purged, the app deletes the parts
  and the collected copies first, then the state, the script, and the `.htaccess` last, trying every name a set can
  have even when the host can't be listed. It then lists the folder again and checks each name: only a folder proved
  empty counts as removed, and only then does History say so. A listing that fails is an error, never an empty folder.
  A set not proved gone is kept as waiting for removal and tried again at every regular check; after several failed
  tries, Today says so. A set is also held this way from before its first byte goes up, so a make that fails partway
  never leaves a folder behind. A set whose collect ended (every part not collected in time, unfinished, or collected
  and past its hour) is taken down at the next regular check, whether or not anyone visited its link.
- **The host a set is on.** Each set records the web host it was put on (its kind, server or bucket, account and
  folder), and removal is tried and proved only against that host. After Setup moves to another web host, a set on the
  earlier one is never read or called removed from the new one: it stays waiting for removal, and Today says "A sealed
  file is still on your previous web host", until the photographer removes it there and confirms it (History records
  that as the owner's confirmation, not a check by the app) or sets that host up again, when the app removes it and
  proves it. Setup warns when it moves to another host while sets are still on the one being left, and offers
  **Remove sealed files from the current host first**: ticked, every set on the host being left goes through the same
  proven removal above, while that host's settings are still in place and only once the new host has passed its test;
  one that won't come off stays waiting for removal on the earlier host and the warning still counts it. When removal
  from the earlier host can't be confirmed, the warning says to replace the delivery (a new sealed file and its new
  letter) or tell the client not to use the old link.

### The letters

A set sent by collect link is lettered one of two ways, chosen when it is made and kept with the set (History says
which):
- **The passphrase in a separate letter** (ticked by default; the photographer may untick it). Letter 1 has the link,
  the QR code, every part's fingerprint, "Why your photos come this way" and "Check your file", and says the passphrase
  arrives separately. Letter 2 has the passphrase alone and a short line naming the delivery it belongs to, never the
  link or the QR code, and tells the client not to keep it with the first letter. Mailed on different days, one letter
  taken from the mail opens nothing.
- **One letter** with the link, the QR code, the fingerprints and the passphrase.

A set on a USB drive always has the one letter with the passphrase and no link: the drive itself is the other half.

### What a sealed file does not contain

No name of the client, the studio, the session or any photo, no date and no title in the clear; no link or address
of any host; no link secret; no picks, drafts, orders or anything a client could send back (it is opened offline and
sends nothing); no thumbnails (the page makes them, one photo at a time, as they scroll into view); no plain bytes of
any photo outside its sealed block.
