# Third-party licenses

Lumen Aureum is licensed under the GNU Affero General Public License v3.0 or later (see LICENSE). It contains no vendored
third-party code. It uses, without modification, the following; the software is all under licenses compatible with the
AGPL. Versions are those in the published container image; each package's full license text ships with the package.

## Python packages (installed in the container)
| Package | License |
|---|---|
| Flask, Werkzeug, Jinja2, MarkupSafe, itsdangerous, click | BSD-3-Clause |
| blinker | MIT |
| cryptography | Apache-2.0 OR BSD-3-Clause |
| latens-arca (the sealed formats) | AGPL-3.0-or-later |
| cffi | MIT-0 |
| pycparser | BSD-3-Clause |
| pyrage (age encryption) | MIT |
| sqlcipher3 (bundles SQLCipher, BSD-3-Clause; in the image it is built from source and uses the system's OpenSSL libcrypto, Apache-2.0, from Debian) | Zlib |
| pillow | MIT-CMU |
| weasyprint, pydyf, tinycss2, cssselect2, webencodings | BSD-3-Clause |
| tinyhtml5 | MIT |
| pyphen | GPL-2.0+ / LGPL-2.1+ / MPL-1.1 (used under LGPL-2.1+) |
| fonttools, brotli | MIT |
| zopfli | Apache-2.0 |
| segno (QR codes) | BSD-3-Clause |
| gunicorn (web server) | MIT |
| paramiko (SFTP) | LGPL-2.1-or-later |
| bcrypt, PyNaCl | Apache-2.0 |
| invoke | BSD-2-Clause |

## Programs in the container
| Program | License |
|---|---|
| age v1.4.0 (`age`, `age-keygen`; post-quantum master keys), built from the v1.4.0 source at github.com/FiloSottile/age with the project's release recipe and Go 1.27.5, its SHA-256 pinned in `agecrypt.py`; built with Go and the Go modules filippo.io/edwards25519, filippo.io/hpke, filippo.io/nistec, golang.org/x/crypto, golang.org/x/sys, golang.org/x/term (all BSD-3-Clause). License text: `/usr/local/share/doc/age/LICENSE` | BSD-3-Clause |

## System packages in the container (Debian)
Python 3.13 (PSF-2.0), Pango and HarfBuzz (LGPL-2.0+ / MIT), Liberation fonts (OFL-1.1), DejaVu fonts (Bitstream
Vera / public domain), Droid Sans Fallback for Chinese, Japanese and Korean names in PDFs (fonts-droid-fallback,
Google / Android Open Source Project, Apache-2.0), tzdata (public domain).

The image is built on Debian. The source of its packages, including those under the GPL and LGPL, is at
https://sources.debian.org, and of every earlier version at https://snapshot.debian.org.

## Bundled data and fonts
| Item | Source | License |
|---|---|---|
| `zip_latlon.json.gz` (ZIP code to latitude/longitude) | US Census Bureau, 2020 Gazetteer ZCTA file | Public domain (US government work) |
| `static/fonts` Material Symbols | Google | Apache-2.0 |
| `plugins/gallery_assets/fonts/great-vibes.woff2` Great Vibes (subset to Latin) | The Great Vibes Pro Project Authors, via Google Fonts | SIL Open Font License 1.1 (`great-vibes-OFL.txt` beside it) |
| `plugins/gallery_assets/fonts/cormorant-garamond.woff2` Cormorant Garamond (regular weight, subset to Latin) | The Cormorant Project Authors, via Google Fonts | SIL Open Font License 1.1 (`cormorant-garamond-OFL.txt` beside it) |
| `brand/` wordmark (Fraunces, outlined) | Undercase Type | SIL Open Font License 1.1 |
| The word list passphrases are made from (`codeword_words.txt`, inside the Latens Arca package) | Electronic Frontier Foundation, short wordlist 1 (eff.org/dice), with some words removed | CC BY 3.0 US (https://creativecommons.org/licenses/by/3.0/us/) |
| `common_passwords.txt.gz` (passwords refused as too common) | The UK National Cyber Security Centre's list of the 100,000 most used passwords (from Have I Been Pwned), as published in SecLists (`Passwords/Common-Credentials/100k-most-used-passwords-NCSC.txt`, github.com/danielmiessler/SecLists), lowercased and deduplicated | MIT (SecLists, Copyright (c) 2018 Daniel Miessler) |

The Lumen Aureum name and logo are not covered by the software license; see brand/README.md.
