# The photo store

Lumen Aureum seals things in four formats (`docs/sealed-format.md` lists them): files kept at rest,
small sealed messages, link files, and sealed files. This is the first, **Perennis**
(LAP1): files kept at rest at home and in the vault, any size, sealed in pieces, each file under its own key, the format
blind to what the file is. Latens Arca's `docs/perennis.md` specifies it completely, so that it can be checked, and so
that photos can be recovered without this software. This page says what Lumen Aureum keeps in it, and where.

What it holds today: the photo store's kinds `raw` (Originals: every file from the shoot), `export` (the selection: the
presented photos a gallery is built from) and `version` (a newer version of a selection photo: retouched, re-cropped or
replaced; before 1.7 the kind `final`, retouched finals). Expected later, as new kinds with the format unchanged:
documents worth keeping sealed (agreements, model releases, waivers), print
files kept for remakes, video clips, and files a client sends the studio (which arrive through the web host, then are
kept at home in this format).

Every photo uploaded into Lumen Aureum (RAWs and edited exports) is stored in this format from the first byte that
reaches the server: the photo is encrypted in memory as each piece of the upload arrives, and only ciphertext is ever
written to disk. The same files are mirrored to the backup location and, when a session is sealed, moved into the
vault unchanged.

## Where the files are

Each file is named `<file id>.lap`. At home it is kept as `photos/sealed/<the id's first two characters>/<file id>.lap`
with its key record `<file id>.key` beside it; on the backup location as `photos/<file id>.lap` and
`photos/<file id>.key`; in the vault as `p/<session id>/<file id>.lap`.

An interrupted upload is resumed from the last complete record, but only when the file on disk is exactly as long as
its record in the database says. If it is longer or shorter (a database restored from a backup made part way through
the upload, or a record written but not yet recorded when the app stopped), the upload starts over from the first
byte under a fresh random key: a counter nonce must never encrypt a second, possibly different, record under the same
key. Writing then continues at the recorded end, so a partial file is always a valid prefix of records.

## Where the key lives

- In the app's database, which is itself encrypted (SQLCipher, under the data key).
- Beside the photo, in `<file id>.key`: a small JSON record encrypted with standard `age` to the vault master
  **public** key (its fields are in Latens Arca's `docs/perennis.md`, "Where the key lives"): since 1.8 the post-quantum kind
  (age's `mlkem768x25519` recipient, hybrid ML-KEM-768 + X25519; keys `age1pq1...` / `AGE-SECRET-KEY-PQ-1...`),
  before it X25519. Only the master secret, kept on paper, opens it. The upgrade to the new kind seals these records
  again; the photo files themselves are not rewritten. This is what lets photos be recovered even from a database restored to a point before they were
  uploaded, or with no database at all.

In the record, `session` is the session the photo belongs to (null for a file of no session, like a receipt), `label` says
whose it is (client, session type, shoot date; "Receipts"; `recover-photos` names a folder after it), `kind` is `raw`,
`export`, `version` (`final` before 1.7) or `receipt`, and `trail` holds one tag per key the photo had before a key
rotation (`relink-photos` uses it).

Equipment receipts (the Equipment and packing lists plugin) are stored the same way: kind `receipt`, `session`
null, `label` "Receipts". They are mirrored, given fresh keys on a rotation, sealed again to a new master key and
recovered by `recover-photos` (into a `Receipts` folder) exactly like photos; they are never sealed into the vault.

A data-key rotation gives every photo a fresh key (a finished photo whose file is missing here is fetched back from
its mirror copy first), rewrites its file and its `.key` record, so an old copy of the
database opens none of them.

## Recovering photos without the app

`python -m vault.cli recover-photos <dir>` asks for the master secret, opens each `.key` record with `age`, and
decrypts the photos into a new folder. Any tool that implements this page and `age` can do the same. The standard `age` tool (1.3
or later for post-quantum keys) opens each `.key` record: `age -d -i master-key.txt <id>.key`. The steps without the
app are in [operations.md](operations.md#without-the-app-the-standard-age-tool).

## Client galleries

Gallery files on the web host are link files (Latens Arca's `docs/link-files.md`): each one small and written once, under
one random 256-bit key per gallery and bound to its own name, so a host cannot serve one file in place of another. The
key travels only in the `#` fragment of the gallery link, which browsers never send to any server; the browser decrypts
with WebCrypto.

### Download galleries

A download gallery also carries each photo's full-size file, re-encoded from its pixels (JPEG quality 95), sealed
the same way. The file keeps no metadata from the original. It gets two fields, in EXIF and XMP: Creator, the studio's
name, always; and the copyright notice, only when the photographer keeps the copyright for that type. The client's
name is never written into a file. One exception, off unless the photographer turns it on (Settings, Branding,
Delivered photos): with it on, each JPEG's full-size file is the photographer's own file with its picture data byte for byte (never
re-encoded), its color profile, and its camera details (camera, lens, exposure, date, orientation, Artist, Copyright);
the GPS position, the camera body's, lens's and camera serial numbers, the camera owner name, maker notes, XMP, IPTC,
comments and any extra picture are taken out (the GPS position stays only with **Keep photo location (GPS)**, off by
default). It is the same trim as a sealed file's Full size (`arca.full_size_photo`); a JPEG too odd to trim safely is
delivered the usual way instead. A PNG is still re-encoded. Galleries online from before this trim (own files
delivered byte for byte) are found once, from the gallery's own files at home, and listed on your Today page until
rebuilt. For **Download all**, the app writes stored (uncompressed) zips of the full-size files
at home, with the original file names in UTF-8, split between photos into zips of about 500 MB at most. Each zip is cut
into 8 MiB pieces, and each piece is sealed as its own file under a random name. The encrypted manifest lists each
zip's pieces in order, its size, and its file name. The browser fetches the pieces, decrypts each one, and saves the
pieces in order as one file. No readable zip leaves the app's machine, and the readable copy there is deleted as soon
as its pieces are sealed.

### Galleries with a passphrase

A gallery asks for a passphrase unless the photographer turned that off for its kind of session. It is encrypted,
as above, under the passphrase key (Latens Arca's `docs/link-files.md`, "The passphrase key"), made from the link's secret,
the gallery's ID (for a gallery moved to its link ID in 1.4, the ID it had) and the passphrase. The link carries the
32-byte link secret as before, plus `c=1`, which tells the page to ask for the word; the word is never printed or
sent anywhere. The link alone, or the word alone, opens nothing; with the link, every guess at the word costs the
600,000 rounds. Someone who has the link (a found letter, say) can guess offline, so the app makes every passphrase itself: five
words drawn at random from a list of 1,054 (about 50 bits); nobody types their own. A gallery put online before 1.7
without such a passphrase is flagged and gets a new one (built again under the same link secret and ID). The key proof and the picks use this final key. Which passphrase a gallery has is fixed when it is
first published, so a link already sent always keeps working (a link from before its gallery had one lacks `c=1`, and
the page asks for the passphrase once the link's key alone doesn't open it).
