# Checking the image you pulled

Every release from 1.9.0 is named, by its digests, in Lumen Aureum's signed plugin list: the list that Browse
plugins and Check for updates read from 2.0 (`catalog-2.json`). The list is signed with Lumen Aureum's plugin signing key (ML-DSA-87, post-quantum),
which is kept offline and never stored on GitHub or on the image registry. So you can check that an image is the one
that was released, without taking GitHub's or the registry's word for it.

The app never checks its own image. An image that was tampered with could simply say it is fine, so the check runs
on your own machine, outside the container, before you start it.

## What is signed
Its `core` part's `images` names each release, newest first:

- the digest of its multi-arch index (what `ghcr.io/lumenaureum/lumenaureum:<version>` points to, and what Docker
  records when you pull it), and
- the digest of each platform's image (`linux/amd64`, `linux/arm64`).

A new list, with a higher serial number, is signed at every release. Earlier releases stay in it, so an older image
can still be checked.

## The check
You need a copy of the Lumen Aureum source (2.0.0 or later, whichever release you are checking: the tool came with
2.0.0, and 1.9.0's digests are in the list too) and Python 3 with
`cryptography` 50 or newer (`python3 -m pip install "cryptography>=50"`).

1. Find the digest of the image. Before pulling:
   `docker buildx imagetools inspect ghcr.io/lumenaureum/lumenaureum:<version>` (the `Digest:` line).
   After pulling:
   `docker image inspect --format '{{index .RepoDigests 0}}' ghcr.io/lumenaureum/lumenaureum:<version>`
2. From the source folder, run:
   `python3 tools/verify_image.py ghcr.io/lumenaureum/lumenaureum:<version>@sha256:<digest>`

It downloads the list from GitHub, or from lumenaureum.org if GitHub doesn't answer, checks the signature exactly as
the app does, and then looks for the digest:

- `MATCH: ... is Lumen Aureum <version>` means the image is the one that was signed. It also prints the line to pin it
  with.
- `WITHDRAWN` means the image is genuine, but that version was withdrawn for the fault it names. Do not run it.
- `NOTE` after a match says that the list is out of date, or that a newer version is out.
- `NOT LISTED` or `MISMATCH` means the digest is not a release, or belongs to a different version than the tag says.
  Do not run that image.
- `NOT VERIFIED` means no list could be downloaded, or its signature did not check out. Nothing was compared.

With no digest, `python3 tools/verify_image.py` lists every release on the signed list, with its digests. To check
against a list you downloaded yourself (from either address), add `--list catalog-2.json`. The `catalog.json` beside
it is the list 1.9.0 reads, which names no digests.

The tool reads the signing key from the source (`plugin_install.py`). Its SHA-256 fingerprint, printed by the tool at
every check, is:

`22e87ba5caa2473f210cae721f3971bdce2a74f3a8670c287e2874674e1f6eb2`

The same key is in the source of every release since 1.8.0, so a copy of the source you already trust carries it
too.

## Pinning by digest
Once the image checks out, name it by its digest in `compose.yaml` (or `compose-desktop.yaml`), with the version
beside it so you can still read which release it is:

```yaml
    image: ghcr.io/lumenaureum/lumenaureum:<version>@sha256:<digest>
```

Docker then pulls exactly that image, whatever the tag points to later; the registry only delivers it. To update,
check the new release's digest the same way and change the line (see [Upgrading](operations.md#upgrading)).

The other signatures still apply: each image is also signed at build time (Sigstore), with a record of how it was built
and what is inside it. Those are checked against GitHub's release workflow; this check is against Lumen Aureum's own
key. Both are described in [Running it](operations.md#upgrading).
