# Reference decoder

`la_decode.py` is a small, standalone decoder for the three Latens Arca file formats. It was written from the
format specifications alone, to show that the specifications are complete and to let anyone recover or check their
data without the library. It never imports the library.

| Format | What it is | Specification |
|---|---|---|
| Perennis (LAP1) | files kept at rest | `docs/perennis.md` |
| Signata (LAS2; LAS1 read only) | small messages sealed to one recipient | `docs/signata.md` |
| Absoluta (LAA 1, LAA 2) | one sealed HTML file opened offline: photos (1), or files to save (2) | `docs/absoluta.md` |

It only decrypts and verifies: it never encrypts and never makes a key. It needs Python 3 and the `cryptography`
package, nothing else. A Perennis file's `.key` record is opened with the standard `age` program (1.3.0 or later for
post-quantum master keys); you can instead give the file key directly with `--key`.

## Three modes

- **decode**: with the key, authenticates everything and writes the plaintext out.
- **verify**: with the key, authenticates everything (every tag, every record or block, every binding, each item's
  SHA-384) and writes nothing at all.
- **check**: with no key, checks the structure against the specification and prints a PASS or FAIL line per check.
  **A structural check cannot prove authenticity:** anyone can build a well-formed file. Only the key proves a file
  is genuine (verify or decode). For an Absoluta file, the fingerprint given with it is the other proof.

Every mode exits 0 on success and 1 on failure, printing the specification's error code (E_AUTH, E_SHORT, ...).

## Examples

```
# Perennis: a file, its key record opened with age and the master key
python3 reference/la_decode.py perennis decode <id>.lap --key-record <id>.key --identity master-key.txt --out photo.jpg
python3 reference/la_decode.py perennis verify <id>.lap --key <64 hex> --file-id <32 hex> --size <bytes>
python3 reference/la_decode.py perennis check  <id>.lap

# Signata: a print order (recipient key and link key), an inquiry (recipient key), picks (link key)
python3 reference/la_decode.py signata decode order.las --purpose print-order --link-id g-... \
    --link-key <hex or base64url> --studio-key recipient-p384.txt
python3 reference/la_decode.py signata decode inquiry.las --purpose inquiry --studio-key recipient-p384.txt
python3 reference/la_decode.py signata check  picks.las
python3 reference/la_decode.py signata verify <the d string> --transport --purpose picks --link-id g-... --link-key ...

# Absoluta: check the fingerprint against the one given with the file, then open
python3 reference/la_decode.py absoluta check  "Sealed photos.html" --fingerprint "1a2b3c4d 5e6f..."
python3 reference/la_decode.py absoluta decode "Sealed photos.html" --passphrase-file pw.txt --fingerprint "..." --out photos
# Absoluta files to save: the files go to absoluta-files/
python3 reference/la_decode.py absoluta decode "Sealed file.html" --passphrase-file pw.txt
```

Photos and files are saved only inside the output folder, never over another file, under names made safe on every system
(`docs/absoluta.md`, "Saving under a name"). A Perennis decode to a file removes it when any check fails; to standard
output it cannot, so discard the output unless the exit status is 0.

With `--fingerprint`, decode and verify stop before the passphrase is used when the file's SHA-384 differs from the
one given.

Key inputs: a link key or file key is hex or base64. A recipient key file holds the private key as PKCS#8 PEM, or as
the raw private number in hex (96 hex characters for the P-384 key of LAS2, 64 for the P-256 key of LAS1); give
`--studio-key` twice to hold both. A file of several keys, each PEM block labeled, gives every key in it. A Perennis
key record, when you have already opened it with age, can be given as the JSON file without `--identity`.

## Tests

`tests/test_reference_decoder.py` runs the decoder against every published test vector in `tests/vectors/` and against
tampered copies, in all three modes: `photo-format.json` and `photo-format-extra.json` (Perennis, a key record and
invalid files), `sealed-v1.json`, `sealed-v2.json`, `sealed-v2-order.json`, `sealed-v2-reply.json` and the two plugin
files (Signata), `arca-v1.json`, `arca-v1-extra.json` (passphrase normalization, one complete file with its
fingerprint, invalid files) and `arca-v2-files.json` (files to save, one complete file and the files every reader must
refuse, each with the error code this decoder gives).
