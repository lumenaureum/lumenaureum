import hashlib
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import agecrypt as AC

DOCKER = (ROOT / "Dockerfile").read_text()

def test_age_is_built_from_its_release_commit_with_the_fixed_go():
    assert re.search(r"^FROM golang:1\.27\.5-trixie@sha256:[0-9a-f]{64} AS age$", DOCKER, re.M)
    assert AC.BUILT_GO == "go1.27.5"
    assert "--branch v1.4.0 https://github.com/FiloSottile/age" in DOCKER and AC.AGE_VERSION == "v1.4.0"
    assert 'test "$(git -C /src rev-parse HEAD)" = 27282b6f4feedd127d810e21e119d1ca61fcbadb' in DOCKER
    assert "CGO_ENABLED=0 GOTOOLCHAIN=local" in DOCKER and "go build -o /opt/age/ -trimpath ./cmd/age ./cmd/age-keygen" in DOCKER
    assert "fetch_age" not in DOCKER

def test_the_base_image_is_the_newer_digest_on_both_counts():
    froms = re.findall(r"^FROM (\S+)", DOCKER, re.M)
    assert froms[-1] == "python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7"
    assert "e48f59cdba69" not in DOCKER
    assert "apt-get upgrade -y" in DOCKER

def test_the_build_stops_unless_the_programs_match_their_pins():
    i = DOCKER.index("COPY --from=age /opt/age/age /opt/age/age-keygen /usr/local/bin/")
    j = DOCKER.index("verified_dir('/usr/local/bin', A.BUILT_PINS)")
    assert j > i and "sys.exit(0 if" in DOCKER[j - 80:j]
    for arch in ("amd64", "arm64"):
        assert set(AC.BUILT_PINS[arch]) == {"age", "age-keygen"}
        assert all(re.fullmatch(r"[0-9a-f]{64}", v) for v in AC.BUILT_PINS[arch].values())
        assert not set(AC.BUILT_PINS[arch].values()) & set(AC.PINS[arch].values())

def _folder(tmp_path, name, age, keygen):
    d = tmp_path / name
    d.mkdir()
    (d / "age").write_bytes(age)
    (d / "age-keygen").write_bytes(keygen)
    return d

def test_the_app_takes_either_whole_pinned_set_and_nothing_else(tmp_path, monkeypatch):
    sha = lambda b: hashlib.sha256(b).hexdigest()
    arch = AC.arch()
    rel_a, rel_k, bld_a, bld_k = b"release age", b"release keygen", b"built age", b"built keygen"
    monkeypatch.setitem(AC.PINS, arch, dict(AC.PINS[arch], age=sha(rel_a), **{"age-keygen": sha(rel_k)}))
    monkeypatch.setitem(AC.BUILT_PINS, arch, {"age": sha(bld_a), "age-keygen": sha(bld_k)})
    release = _folder(tmp_path, "release", rel_a, rel_k)
    built = _folder(tmp_path, "built", bld_a, bld_k)
    mixed = _folder(tmp_path, "mixed", bld_a, rel_k)
    other = _folder(tmp_path, "other", b"#!/bin/sh\necho pwned\n", rel_k)
    assert AC.verified_dir(release) and AC.verified_dir(built)
    assert not AC.verified_dir(mixed) and not AC.verified_dir(other)
    assert not AC.verified_dir(tmp_path / "missing")
    assert AC.verified_dir(built, AC.BUILT_PINS) and not AC.verified_dir(release, AC.BUILT_PINS)
    assert AC.verified_dir(release, AC.PINS) and not AC.verified_dir(built, AC.PINS)

def test_the_scan_exceptions_are_gone():
    trivy = (ROOT / ".trivyignore.yaml").read_text()
    grype = (ROOT / ".grype.yaml").read_text()
    assert re.search(r"^vulnerabilities: \[\]$", trivy, re.M) and "- id:" not in trivy and "expired_at" not in trivy
    assert re.search(r"^ignore: \[\]$", grype, re.M) and "vulnerability:" not in grype

def test_the_docs_say_how_age_is_built():
    sec = (ROOT / "docs/security.md").read_text()
    assert "Go 1.27.5" in sec and "byte for byte" in sec
    assert "Go 1.27.5" in (ROOT / "docs/crypto-inventory.md").read_text()
    assert "Go 1.27.5" in (ROOT / "THIRD_PARTY_LICENSES.md").read_text()

