# Reference decoder

`la_decode.py` is a small, standalone decoder for the three Lumen Aureum file formats. It was written from the
format specifications alone, without reading the app's code, to show that the specifications are complete and to let
anyone recover or check their data without Lumen Aureum. The app does not use it.

| Format | What it is | Specification |
|---|---|---|
| Perpetuum (LAP1) | photos and other files kept at rest, at home and in the vault | `docs/photo-format.md` |
| Sigillum (LAS2; LAS1 read only) | small sealed messages: picks, drafts, inquiries, print orders, plugin packages, close, reply, receipt | `docs/sealed-format.md`, "Small sealed messages" |
| Arca (LAA 1) | one sealed HTML file a client opens offline | `docs/sealed-format.md`, "Sealed files (LAA)" |

It only decrypts and verifies: it never encrypts and never makes a key. It needs Python 3 and the `cryptography`
package, nothing else. A photo's `.key` record is opened with the standard `age` program (1.3.0 or later for
post-quantum master keys); you can instead give the photo key directly with `--key`.

## Three modes

- **decode**: with the key, authenticates everything and writes the plaintext out.
- **verify**: with the key, authenticates everything (every tag, every record or block, every binding, each photo's
  SHA-384) and writes nothing at all.
- **check**: with no key, checks the structure against the specification and prints a PASS or FAIL line per check.
  **A structural check cannot prove authenticity:** anyone can build a well-formed file. Only the key proves a file
  is genuine (verify or decode). For a sealed file, the fingerprint on the letter is the other proof.

Every mode exits 0 on success and 1 on failure, printing the specification's error code (E_AUTH, E_SHORT, ...).

## Examples

```
# Perpetuum: a photo, its key record opened with age and the master key
python3 reference/la_decode.py perpetuum decode <id>.lap --key-record <id>.key --identity master-key.txt --out photo.jpg
python3 reference/la_decode.py perpetuum verify <id>.lap --key <64 hex> --file-id <32 hex> --size <bytes>
python3 reference/la_decode.py perpetuum check  <id>.lap

# Sigillum: a print order (studio key and link key), an inquiry (studio key), picks (link key)
python3 reference/la_decode.py sigillum decode order.las --purpose print-order --link-id g-... \
    --link-key <hex or base64url> --studio-key studio-p384.txt
python3 reference/la_decode.py sigillum decode inquiry.las --purpose inquiry --studio-key studio-p384.txt
python3 reference/la_decode.py sigillum check  picks.las
python3 reference/la_decode.py sigillum verify <the d string> --transport --purpose picks --link-id g-... --link-key ...

# Arca: check the fingerprint against the letter, then open
python3 reference/la_decode.py arca check  "Sealed photos.html" --fingerprint "1a2b3c4d 5e6f..."
python3 reference/la_decode.py arca decode "Sealed photos.html" --passphrase-file pw.txt --fingerprint "..." --out photos
```

With `--fingerprint`, decode and verify stop before the passphrase is used when the file's SHA-384 differs from the
letter's.

Key inputs: a link key or photo key is hex or base64. A studio key file holds the private key as PEM (what
`python -m vault.cli studio-key` writes), or as the raw
private number in hex (96 hex characters for the P-384 key of LAS2, 64 for the older P-256 key of LAS1); give
`--studio-key` twice to hold both. A file of several keys (`studio-key --older` writes every earlier key, each
PEM block labeled) gives every key in it. A photo's key record, when you have already opened it with age, can be given as
the JSON file without `--identity`.

## Tests

`tests/test_reference_decoders.py` runs the decoder against the published test vectors in `tests/vectors/`
(`photo-format.json`, `sealed-v1.json`, `sealed-v2.json`, the two plugin files, `arca-v1.json`) and against tampered
copies, in all three modes; and against the vectors added in 1.8.0 after it was written (`photo-format-extra.json`: a
key record and invalid files; `arca-v1-extra.json`: passphrase normalization, one complete sealed file with its
fingerprint, invalid files). Against those, two of its readings of the specs were wrong and are fixed: the
passphrase normalization took only white space as spaces (the spec now lists the control characters too), and it
took a header written with spaces (the spec now says the header is compact and any other form is refused).
