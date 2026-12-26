# The sealed formats

Lumen Aureum is security-focused: everything it keeps or sends is sealed with standard primitives, in one of four
formats. The formats are **Latens Arca**, a library of their own, whose documentation specifies each one completely, so
anyone can check them or read a file without this software. This page says what Lumen Aureum uses each one for, and
where it keeps what they make.

| Format | Specified in Latens Arca's | The library's code |
|---|---|---|
| Perennis (LAP) | `docs/perennis.md` | `latens_arca.perennis` |
| Signata (LAS) | `docs/signata.md` | `latens_arca.signata`, `sealed.js` (browser), `sealed.php` (web host) |
| Link files, passphrases | `docs/link-files.md` | `latens_arca.linkfiles`, `latens_arca.passphrase`, `link-file-reader.js`, `passphrase.js` |
| Absoluta (LAA) | `docs/absoluta.md` | `latens_arca.absoluta` |

## The four formats

- **Files kept at rest.** Photos (and later other files) the app keeps at home and in the vault: any size, sealed in
  pieces, each file under its own key. The format knows nothing of what the file is. See `docs/photo-format.md`.
- **Small sealed messages.** What a client's or visitor's browser sends back through your web host (picks, a draft,
  an inquiry, a print order, a client closing their gallery): sealed in the browser before it leaves the device, one purpose each, bound to the link
  it was sent from, size-capped per purpose. The host keeps only files it can't open. From 1.7 the same envelope also
  carries a plugin package sealed to one studio (purpose 05). Below.
- **Link files.** What a client's browser downloads from the web host to see a gallery (`manifest.bin`, `offer.bin`,
  the photo files and Download all pieces): no header, random names, sealed under the link key. Described below.
- **Sealed files.** One HTML file a client keeps and opens on their own computer, offline, with a passphrase from a
  mailed letter: the page that opens it and the photos, each sealed exactly as a link file. From 2.0 the same kind of
  file also carries files to save instead of photos (the studio's client list, the year's details for an accountant,
  everything kept about one client), under a passphrase made for that one export. Described below.

The rule of thumb: kept at home, any size: the first. Small, travels, one purpose: the second. Downloaded by a client
from the web host: a link file. Delivered as one file the client keeps and opens offline: a sealed file. Too big for a
purpose's cap: not a small sealed message.

Their names:

- LAP = Perennis: files kept at rest, in pieces.
- LAS = Signata: small sealed messages, one purpose each.
- Link files have no name of their own.
- LAA = Absoluta: sealed files, one HTML file opened offline (LAA 1: photos; LAA 2: files to save).

Not in any of the four: the database (SQLCipher, under the data key), the keyring and each photo's `.key` record
(standard `age`), backups and the deletion list (see `docs/security.md`), and the studio page, which is public by design.

A reference decoder written from those specifications alone, for all three sealed formats, is in `reference/la_decode.py` (Latens Arca's, copied here; see `reference/README.md`); it reads LAA 1 and LAA 2.

## Links and link IDs

Everything a client or visitor reaches on the web host is a **link** (Latens Arca's `docs/signata.md`, "Links and link
IDs"): a gallery (`g-`), a session's page (`s-`); events, clients and teams (`e-`, `c-`, `t-`) are reserved. Each has its
own folder on the web host, named by its link ID, and its own link key, which reaches the client after the "#" of the
link (which browsers never send to any server). A link's ID and key are made at random for it alone, never derived from
a client's, a session's, or anything else's ID or key, and a link ID is not a session ID.

- The alphabet has no ".": a link ID never ends like a plugin's own folder on the host (those end ".d").
- No ID made before 1.4 can have this shape: those were Python's `token_urlsafe` output, whose length is never one more
  than a multiple of four, and 25 is. The 1.4 update moved every gallery to a new `g-` link ID; its old folder keeps
  only a page that sends the browser on to the new one (a script that keeps the "#" part, so the link key carries
  across), for the rest of that gallery's life. Since then every ID follows the one rule above.

The word "gallery" in a few byte strings of the formats (the associated data of link files, `lumen-aureum-gallery:<file
name>`) is historical: those bytes are part of the cryptography and do not change with the names. So is the settings
key `gallery_host` (in `storage.json` and exported settings files), which names the web host: a stored key, kept as it is.

## Small sealed messages (LAS2; LAS1 read only)

**LAS2** (from 1.8) is what everything seals: the studio key is P-384 and the key derivation HKDF-SHA384. **LAS1** (1.4
to 1.7, P-256 and HKDF-SHA256) is read only: nothing seals it any more, the web host's scripts from 1.8.0 refuse a new
one, and envelopes already kept still open. The purposes, their codes, kinds of link and size limits are in Latens
Arca's `docs/signata.md`. The gallery page and the inquiry form carry exact copies of its `sealed.js`
(`tools/sync_sealed.py`), and the web host gets its `sealed.php`.

- **Taken in once.** Every payload carries an item ID. The app takes each item in once, by its ID, and an item older
  than the newest it has taken in for the same link and purpose never replaces it. A payload without a valid item ID is
  not read. (Picks and drafts carried over from 1.3 by the 1.4 update had none: the app gave each one made from its own
  bytes when it sealed them again.)
- **Plugin packages** (purpose 05) are padded by the publisher to look like any other file on the host; the app checks
  the package's signature and every file's hash after opening it, as for any plugin (`plugin_install.py`).
- **A client closing their gallery** (purpose 06): `gen` is the gallery's generation, which the gate gives a visitor
  holding the key and which the app changes whenever the gallery goes back online, so a close sent before can never
  close it again.
- **Orders** (purpose 09) are sealed by the app to a seller's public key, named in Lumen Aureum's signed plugin list, for
  an order paid without the studio's plugin key (`sellers.py`, send_order). The body is JSON: `v` (1), `order`, `key` (the
  studio's plugin key).
- **Kept** (on the host, and the copies the app keeps of the client's picks) as the raw bytes, in a file whose name ends
  `.las`: `<link ID>/picks.las`, `<link ID>/draft.las` (and from 1.6 each device's own `picks-<device>.las` and
  `draft-<device>.las`, `<device>` being 16 random hex also sealed in the payload as `d`), `inquiries/<sender>-<content>.las`,
  `<link ID>/orders/<content>.las`.

**The two studio keys.** The app keeps the older P-256 studio key (setting `site_inquiry_key`) beside the P-384 one
(`studio_key_p384`) only to open what was sealed to it. The host checks the key ID of the current key, so after the
studio page is uploaded again, a page cached from before can no longer leave a LAS1 inquiry there.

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

It writes a History entry ("Studio message key exported to a file"; never the file's name), and writes a new file only (never over another), readable by the owner alone, holding the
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

Stored envelopes are never rewritten in place: a later version carries them over as new files beside the old ones,
checks them, and removes the old ones last, as the 1.4 update did for the forms before LAS1.

## Link files

What a client's browser downloads from a link's folder: `manifest.bin` (what the gallery holds), `offer.bin` (print
prices and the studio key for print orders), the photo files and Download all pieces (`<24 hex>.bin`), each a link file
under the link key, bound to its own name. The page itself and its scripts are public code, not sealed. A gallery with
a passphrase uses the passphrase key as its link key; one that moved to its link ID in 1.4 keeps salting with the ID it
had (its page names it, `data-cws`), so its link and passphrase open the same key as before. What a gallery holds is in
[photo-format.md](photo-format.md#client-galleries).

Expected later: documents a client reads from a link, and video files. A gallery delivered without a web host
already uses these same files: the sealed card (`docs/security.md`, "The sealed card") and sealed files (below).

## Sealed files (LAA)

A sealed file is one UTF-8 HTML file that holds both the page that opens it and the photos. The client opens it on a
computer, with no internet, and types the passphrase from the letter the studio mailed; the photos are decrypted on
that computer only. The format, its key, its fingerprint and how a reader checks it are Latens Arca's `docs/absoluta.md`.
The page it carries is Lumen Aureum's: `arca.py` puts it together (`build_arca`, `build_set`) from
`plugins/gallery_assets/arca.html` and `arca.js`, Latens Arca's passphrase and reader blocks and the gallery page's styles. Its
passphrase is always one the app made: 10, 12 or 14 words from the word list (Settings, "Passphrase length").

### Parts

A set too large for one file is split, in order, into parts that each stay under the safe size (`ARCA_PART_BYTES` in
`arca.py`); a photo is never split. Every part is a complete sealed file with its own salt, id, key and fingerprint
(the SHA-384 of that part's file), opened by the same passphrase. Each set after a session's first gets a new passphrase (from 1.8.0), so the letter of
an earlier set never opens a newer one.

### Collecting from the web host

A set sent by collect link waits in its own folder `c-<22 random>/` on the web host: `arca-<n>.bin` per part,
`state.php` (it begins with PHP's exit line, so fetching it shows nothing), `collect.php` (the only way in) and an
`.htaccess` that refuses every other name. Collecting a part renames it to `claimed-<n>-<16 hex>.bin`, the 16 hex being
the start of the SHA-384 of the collector's token.

- **The token's way, and only that way.** The token reaches the collector's browser in a Secure, HttpOnly,
  SameSite=Strict cookie. Only when the browser sent no cookie when collecting (it refuses cookies) does the token go
  in the address instead (`?t=`). The state notes which way each part's token went (`m<n>=cookie` or `m<n>=url`), and a
  part collected the cookie way never accepts a token from the address, with or without the cookie (outside review,
  1.8.0). A part collected before the note keeps accepting `?t=` as it did. The note goes with the token: once the
  part's token is dropped (an hour after it was done, a day after an unfinished download), so is its note.
- **HTTPS, as the server says it.** `collect.php` answers only over HTTPS, and it learns that only from the web
  server's own variables (`HTTPS`, `REQUEST_SCHEME`, `SERVER_PORT` 443). It never reads `X-Forwarded-Proto`,
  `X-Forwarded-SSL`, `CF-Visitor` or `Forwarded`, since a client can send any of them. Behind a proxy or CDN, the
  host must be reached over HTTPS from the proxy too (on Cloudflare, SSL mode Full (strict)); Setup's check for sealed
  files fails otherwise.
- **The lock and the state.** Every change to the state is made under a lock and written whole. If the lock can't be
  taken or the state can't be saved, nothing is collected or changed and the answer is 503 with "try again in a
  minute"; if the state can't be saved while collecting, the part is put back first.
- **"Collected" means sent, not received.** A part counts as collected once the script has sent every byte of it at
  least once. Behind a proxy or CDN that buffers the answer, the script can finish sending while the client's browser
  never got the whole file. The client can resume in the same browser (within a day if it is unfinished,
  within an hour after it is done), which covers a dropped download; after that, make a new sealed file.
- **Taking a set down.** When a set is replaced, its collect link ends, or the client is purged, the app deletes the parts
  and the collected copies first, then the state, the script, and the `.htaccess` last, trying every name a set can
  have even when the host can't be listed. It then lists the folder again and checks each name: only a folder proved
  empty counts as removed, and only then does History say so. A listing that fails is an error, never an empty folder.
  A set not proved gone is kept as waiting for removal and tried again at every regular check; after several failed
  tries, a line on the Today page says so. A set is also held this way from before its first byte goes up, so a make
  that fails partway
  never leaves a folder behind. A set whose collect ended (every part not collected in time, unfinished, or collected
  and past its hour) is taken down at the next regular check, whether or not anyone visited its link.
- **The host a set is on.** Each set records the web host it was put on (its kind, server or bucket, account and
  folder), and removal is tried and proved only against that host. After Setup moves to another web host, a set on the
  earlier one is never read or called removed from the new one: it stays waiting for removal, with the line "A sealed
  file is still on your previous web host" on the Today page, until the photographer removes it there and confirms it
  (History records
  that as the owner's confirmation, not a check by the app) or sets that host up again, when the app removes it and
  proves it. Setup warns when it moves to another host while sets are still on the one being left, and offers
  **Remove sealed files from the current host first**: ticked, every set on the host being left goes through the same
  proven removal above, while that host's settings are still in place and only once the new host has passed its test;
  one that won't come off stays waiting for removal on the earlier host and the warning still counts it. When removal
  from the earlier host can't be confirmed, the warning says to replace the delivery (a new sealed file and its new
  letter) or tell the client not to use the old link.

### The letters

A set sent by collect link is lettered one of two ways, chosen when it is made and kept with the set (you'll see
which in History):
- **The passphrase in a separate letter** (ticked by default; the photographer may untick it). Letter 1 has the link,
  the QR code, every part's fingerprint, "Why your photos come this way" and "Check your file", and says the passphrase
  arrives separately. Letter 2 has the passphrase alone and a short line naming the delivery it belongs to, never the
  link or the QR code, and tells the client not to keep it with the first letter. Mailed on different days, one letter
  taken from the mail opens nothing.
- **One letter** with the link, the QR code, the fingerprints and the passphrase.

A set on a USB drive always has the one letter with the passphrase and no link: the drive itself is the other half.

### Files to save (LAA 2)

From 2.0 a sealed file can hold files to save instead of photos. The app never hands out a bare spreadsheet of studio
data: **Export clients** (Clients), **Details (CSV)** (Finances, for the accountant) and **Export everything about
them** (a client's page, for a client who asks what you keep) each make one sealed file of this kind, holding
`clients.csv`, the year's CSV files, or `client-N.json`. Its page shows nothing it holds: once the passphrase opens
the file, it offers each file with a button, "Save clients.csv", and the browser saves it. It is made by
`arca.build_files`; its page is `plugins/gallery_assets/arca_files.html` and
`arca_files.js`, with the same two blocks and the gallery page's styles.

**Its own passphrase.** Each export has a passphrase of its own, made when the file is made: words from the letters'
word list, each drawn on its own, at the studio's passphrase length (Settings, "Passphrase length": 10 words by
default, 12 or 14, never fewer). It is shown once, on the page after the studio password is typed, and is kept
nowhere: not in the database, not in History, not in the browser's cookie. It is not the studio key and not the master
key, and nothing else opens the file.

**In the clear** the file says nothing about whose it is: no name of a file, the studio or anyone in it, no date and no
title (the name the app saves it under carries a date, and for one client their number, never a name). The file is made,
and waits to be saved, in the app's memory only; the plain files are never written to disk. Once saved from the page, a
file is no longer sealed: the page and the app say so.
