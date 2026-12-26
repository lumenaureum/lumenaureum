import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path(__file__).resolve().parent.parent
VEC = ROOT / "tests" / "vectors"
spec = importlib.util.spec_from_file_location("la_decode", ROOT / "reference" / "la_decode.py")
la = importlib.util.module_from_spec(spec)
spec.loader.exec_module(la)

def vectors(name):
    return json.loads((VEC / name).read_text(encoding="utf-8"))

def raises(code, fn, *args, **kw):
    with pytest.raises(la.FormatError) as e:
        r = fn(*args, **kw)
        if hasattr(r, "__next__"):
            list(r)
    assert e.value.code == code, f"expected {code}, got {e.value}"

LAP = vectors("photo-format.json")

def lap_plain(v):
    if "plaintext_hex" in v:
        return bytes.fromhex(v["plaintext_hex"])
    return bytes(i % 251 for i in range(v["plaintext_len"]))

def lap_file(v):
    if "file_hex" in v:
        return bytes.fromhex(v["file_hex"])

    pt, key, out, n = lap_plain(v), bytes.fromhex(v["key_hex"]), [b"LAP1"], la.LAP_RECORD
    chunks = [pt[i:i + n] for i in range(0, len(pt), n)]
    for i, c in enumerate(chunks):
        flag = "last" if i == len(chunks) - 1 else "more"
        ct = AESGCM(key).encrypt(bytes(4) + i.to_bytes(8, "big"), c, f"{v['file_id']}:{i}:{flag}".encode())
        out += [len(ct).to_bytes(4, "big"), ct]
    return b"".join(out)

def lap_decode(data, v, tmp_path, key=None, file_id=None, size=None):
    p = tmp_path / "photo.lap"
    p.write_bytes(data)
    with open(p, "rb") as f:
        return b"".join(la.lap_plaintext(f, key or bytes.fromhex(v["key_hex"]), file_id or v["file_id"], size))

@pytest.mark.parametrize("v", LAP["vectors"], ids=lambda v: v["name"])
def test_lap_valid(v, tmp_path):
    data = lap_file(v)
    assert len(data) == v["file_len"] and hashlib.sha256(data).hexdigest() == v["file_sha256"]
    pt = lap_decode(data, v, tmp_path, size=v["plaintext_len"])
    assert hashlib.sha256(pt).hexdigest() == v["plaintext_sha256"] and pt == lap_plain(v)
    p = tmp_path / "photo.lap"
    assert all(ok for _, ok, _ in la.lap_check(p, v["plaintext_len"]))

def _lap_records(data):
    out, at = [], 4
    while at < len(data):
        n = int.from_bytes(data[at:at + 4], "big")
        out.append(data[at:at + 4 + n])
        at += 4 + n
    return out

def lap_tampered():
    one, two = (lap_file(v) for v in LAP["vectors"])
    r1, r2 = _lap_records(two)
    one_r = _lap_records(one)[0]
    flip = bytearray(one)
    flip[20] ^= 1
    return [
        ("altered-byte", bytes(flip), 0, "E_AUTH", False),
        ("dropped-last-record", b"LAP1" + r1, 1, "E_AUTH", False),
        ("last-record-repeated", two + r2, 1, "E_LENGTH", True),
        ("first-record-repeated", b"LAP1" + r1 + r1 + r2, 1, "E_AUTH", False),
        ("reordered", b"LAP1" + r2 + r1, 1, "E_LENGTH", True),
        ("record-from-another-file-appended", one + one_r, 0, "E_LENGTH", True),
        ("truncated-mid-record", one[:-1], 0, "E_SHORT", True),
        ("truncated-length-field", one + b"\x00\x00", 0, "E_SHORT", True),
        ("magic", b"LAP2" + one[4:], 0, "E_MAGIC", True),
        ("no-records", b"LAP1", 0, "E_SHORT", True),
        ("length-16", b"LAP1" + (16).to_bytes(4, "big") + bytes(16), 0, "E_LENGTH", True),
        ("length-too-big", b"LAP1" + (la.LAP_RECORD + 17).to_bytes(4, "big") + bytes(64), 0, "E_LENGTH", True),
    ]

@pytest.mark.parametrize("case", lap_tampered(), ids=lambda c: c[0])
def test_lap_invalid(case, tmp_path):
    name, data, idx, code, structural = case
    v = LAP["vectors"][idx]
    raises(code, lap_decode, data, v, tmp_path)
    assert all(ok for _, ok, _ in la.lap_check(tmp_path / "photo.lap")) is not structural

def test_lap_wrong_key_id_or_size(tmp_path):
    v = LAP["vectors"][0]
    data = lap_file(v)
    raises("E_AUTH", lap_decode, data, v, tmp_path, key=bytes(32))
    raises("E_AUTH", lap_decode, data, v, tmp_path, file_id="ffeeddccbbaa99887766554433221100")
    raises("E_ID", lap_decode, data, v, tmp_path, file_id="00112233445566778899AABBCCDDEEFF")
    raises("E_SIZE", lap_decode, data, v, tmp_path, size=v["plaintext_len"] + 1)
    (tmp_path / "s.lap").write_bytes(data)
    assert not all(ok for _, ok, _ in la.lap_check(tmp_path / "s.lap", v["plaintext_len"] + 1))

def test_lap_cli_modes(tmp_path, monkeypatch, capsys):
    v = LAP["vectors"][0]
    (tmp_path / "in").mkdir()
    f = tmp_path / "in" / "x.lap"
    f.write_bytes(lap_file(v))
    rec = tmp_path / "in" / "x.key.json"
    rec.write_text(json.dumps({"v": 1, "id": v["file_id"], "size": v["plaintext_len"], "fkey": v["key_hex"]}))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    assert la.main(["perennis", "verify", str(f), "--key-record", str(rec)]) == 0
    assert la.main(["perennis", "check", str(f)]) == 0
    assert "cannot prove authenticity" in capsys.readouterr().out
    assert list(work.iterdir()) == []
    assert la.main(["perennis", "decode", str(f), "--key", v["key_hex"], "--file-id", v["file_id"],
                    "--out", "p.bin"]) == 0
    assert (work / "p.bin").read_bytes() == lap_plain(v)
    flip = bytearray(f.read_bytes())
    flip[-1] ^= 1
    f.write_bytes(bytes(flip))
    assert la.main(["perennis", "verify", str(f), "--key-record", str(rec)]) == 1
    assert la.main(["perennis", "decode", str(f), "--key-record", str(rec), "--out", "q.bin"]) == 1
    assert not (work / "q.bin").exists()

LAS_FILES = {"sealed-v1.json": "sealed-v1.json", "sealed-v2.json": "sealed-v2.json",
             "sealed-v1-plugin.json": "sealed-v1.json", "sealed-v2-plugin.json": "sealed-v2.json",
             "sealed-v2-reply.json": "sealed-v2.json", "sealed-v2-order.json": "sealed-v2.json"}

def las_cases(kind):
    for name, keys_from in LAS_FILES.items():
        d = vectors(name)
        for v in d.get(kind, []):
            yield pytest.param(v, vectors(keys_from)["keys"], id=f"{name}:{v['name']}")

def las_envelope(v, keys=None):
    if "envelope_hex" in v:
        return bytes.fromhex(v["envelope_hex"])
    if "envelope_rule" in v:
        r = v["envelope_rule"]
        pre = bytes.fromhex(r["prefix_hex"])
        return pre + bytes.fromhex(r["fill_byte"]) * (r["total_len"] - len(pre))

    pt = bytes(i % 251 for i in range(v["plaintext_rule"]["len"]))
    aad, nonce = bytes.fromhex(v["aad_hex"]), bytes.fromhex(v["nonce_hex"])
    env = aad + nonce + AESGCM(bytes.fromhex(v["key_hex"])).encrypt(nonce, pt, aad)
    assert len(env) == v["envelope_len"] and hashlib.sha256(env).hexdigest() == v["envelope_sha256"]
    return env

def las_inputs(v, keys):
    e = v.get("expect", v)
    lk = keys[e["link_key"]] if e.get("link_key") else None
    rk = [la.load_studio_key(keys[e["recipient"] + "_private_hex"])] if e.get("recipient") else []
    kid = bytes.fromhex(e["kid_hex"]) if e.get("kid_hex") else None
    return e["purpose"], e.get("gid") or "", (bytes.fromhex(lk) if lk else None), rk, kid

@pytest.mark.parametrize("v,keys", las_cases("valid"))
def test_las_valid(v, keys):
    env = las_envelope(v)
    purpose, gid, lk, rk, kid = las_inputs(v, keys)
    pt = la.las_open(env, purpose, gid, lk, rk)
    want = bytes.fromhex(v["plaintext_hex"]) if "plaintext_hex" in v else \
        bytes(i % 251 for i in range(v["plaintext_rule"]["len"]))
    assert pt == want
    if "envelope_b64u" in v:
        assert la.las_from_transport(v["envelope_b64u"], purpose) == env

    assert all(ok for _, ok, _ in la.las_check_report(env, purpose, gid, None))
    assert all(ok for _, ok, _ in la.las_check_report(env, None, None, None))

@pytest.mark.parametrize("v,keys", las_cases("invalid"))
def test_las_invalid(v, keys):
    env = las_envelope(v)
    purpose, gid, lk, rk, kid = las_inputs(v, keys)
    if v.get("check") == "E_VERSION" and env[3:4] in (b"1", b"2"):

        raises("E_VERSION", la.las_check, env, purpose, gid, kid, versions=(b"1",))
        raises("E_AUTH", la.las_open, env, purpose, gid, lk, rk, kid)
        return
    if v.get("check"):
        raises(v["check"], la.las_check, env, purpose, gid, kid)
        assert not all(ok for _, ok, _ in la.las_check_report(env, purpose, gid, kid))
    else:
        la.las_check(env, purpose, gid, kid)
    raises(v["open"], la.las_open, env, purpose, gid, lk, rk, kid)

@pytest.mark.parametrize("t,keys", las_cases("transport"))
def test_las_transport(t, keys):
    d = t["d"] if "d" in t else t["d_rule"]["char"] * t["d_rule"]["len"]
    if t["error"]:
        raises(t["error"], la.las_from_transport, d, t["purpose"])
        return
    raw = la.las_from_transport(d, t["purpose"])
    if "bytes_hex" in t:
        assert raw.hex() == t["bytes_hex"]
    else:
        assert len(raw) == t["bytes_len"] and hashlib.sha256(raw).hexdigest() == t["bytes_sha256"]

def test_las_check_flags_a_point_off_the_curve():
    d = vectors("sealed-v2.json")
    v = next(x for x in d["invalid"] if x["name"] == "epk-not-on-curve")
    res = la.las_check_report(las_envelope(v), "inquiry", "", None)
    assert res[0][1] and not res[1][1]

def test_las_cli_modes(tmp_path, monkeypatch, capsys):
    d = vectors("sealed-v2.json")
    v = next(x for x in d["valid"] if x["name"] == "print-order-typical")
    f, key = tmp_path / "order.las", tmp_path / "studio.key"
    f.write_bytes(bytes.fromhex(v["envelope_hex"]))
    key.write_text(d["keys"]["recipient_private_hex"])
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    args = [str(f), "--purpose", "print-order", "--link-id", v["gid"], "--link-key", d["keys"]["link_key_hex"],
            "--studio-key", str(key)]
    assert la.main(["signata", "check", str(f)]) == 0
    assert la.main(["signata", "verify"] + args) == 0
    assert list(work.iterdir()) == []
    assert la.main(["signata", "decode"] + args + ["--out", "o.json"]) == 0
    assert (work / "o.json").read_bytes() == bytes.fromhex(v["plaintext_hex"])
    assert la.main(["signata", "verify"] + args[:-4] + ["--link-key", d["keys"]["other_link_key_hex"],
                                                         "--studio-key", str(key)]) == 1
    assert la.main(["signata", "check", str(f), "--purpose", "picks"]) == 1
    assert la.main(["signata", "verify", v["envelope_b64u"], "--transport"] + args[1:]) == 0

LAA = vectors("arca-v1.json")
PAGE = ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">\n<meta http-equiv="Content-Security-Policy" '
        f'content="{la.LAA_CSP}">\n<title>Sealed photos</title><style>body{{margin:0}}</style></head><body>'
        '</body><script>/* stand-in page script */</script>\n')

def laa_file(tail=None, page=PAGE):
    return (page + (LAA["file"]["tail"] if tail is None else tail)).encode("utf-8")

def laa_key():
    return bytes.fromhex(LAA["file"]["key_hex"])

@pytest.mark.parametrize("v", LAA["kdf"]["vectors"], ids=lambda v: v["passphrase"][:20])
def test_laa_kdf(v):
    assert la.laa_norm(v["passphrase"]) == v["normalized"]
    assert la.laa_key(v["passphrase"], {"salt": v["salt"], "id": v["id"]}).hex() == v["key_hex"]

@pytest.mark.parametrize("v", LAA["fingerprint"]["vectors"], ids=lambda v: v["label"])
def test_laa_fingerprint(v):
    fp = la.laa_fingerprint(base64.b64decode(v["data_b64"]))
    assert fp == v["sha384"] and [fp[i:i + 8] for i in range(0, 96, 8)] == v["groups"]

def test_laa_valid():
    f = LAA["file"]
    _, head, blocks = la.laa_parse(laa_file())
    assert head == f["head"] and la.laa_key(f["passphrase"], head) == laa_key()
    for b, (name, raw) in zip(f["blocks"], blocks):
        assert name == b["name"] and raw == base64.b64decode(b["sealed_b64"])
        assert raw[:12].hex() == b["nonce_hex"]
    out = list(la.laa_open(laa_file(), f["passphrase"]))
    assert out[0] == f["manifest"]
    assert [p for _, p in out[1:]] == [base64.b64decode(x) for x in f["photos_b64"]]
    data = laa_file()
    assert all(ok for _, ok, _ in la.laa_check(data, la.laa_fingerprint(data).upper()))

def _lines():
    return LAA["file"]["tail"].split("\n")[:-1]

def _reseal(manifest):

    lines, nonce = _lines(), bytes(12)
    sealed = nonce + AESGCM(laa_key()).encrypt(nonce, json.dumps(manifest, separators=(",", ":")).encode(),
                                               b"lumen-aureum-gallery:laa-m")
    lines[1] = f'<script id="laa-m" type="application/octet-stream">{base64.b64encode(sealed).decode()}</script>'
    return "\n".join(lines) + "\n"

def laa_tampered():
    L, tail = _lines(), LAA["file"]["tail"]
    swap = list(L)
    swap[2], swap[3] = (L[3].replace("laa-1", "laa-0"), L[2].replace("laa-0", "laa-1"))
    bad_sha = json.loads(json.dumps(LAA["file"]["manifest"]))
    bad_sha["items"][0]["sha"] = "0" * 96
    bad_count = json.loads(json.dumps(LAA["file"]["manifest"]))
    bad_count["items"] = bad_count["items"][:1]
    unpad = L[2].replace("=</script>", "</script>")
    return [
        ("blocks-swapped", "\n".join(swap) + "\n", "E_AUTH", False),
        ("salt-changed", tail.replace('"salt":"AAEC', '"salt":"AAED'), "E_AUTH", False),
        ("photo-sha-differs", _reseal(bad_sha), "E_PHOTO", False),
        ("manifest-count-differs", _reseal(bad_count), "E_MANIFEST", False),
        ("block-byte-changed", tail.replace(L[2][60:64], L[2][60:63] + ("A" if L[2][63] != "A" else "B")),
         "E_AUTH", False),
        ("trailing-byte", tail + " ", "E_FORMAT", True),
        ("trailing-newline", tail + "\n", "E_FORMAT", True),
        ("no-final-newline", tail[:-1], "E_FORMAT", True),
        ("last-photo-missing", "\n".join(L[:-1]) + "\n", "E_FORMAT", True),
        ("extra-block", tail + L[-1].replace("laa-1", "laa-2") + "\n", "E_FORMAT", True),
        ("crlf", tail.replace("\n", "\r\n"), "E_FORMAT", True),
        ("kdf-other", tail.replace("pbkdf2-sha512", "pbkdf2-sha256"), "E_KDF", True),
        ("rounds-other", tail.replace("600000", "100000"), "E_KDF", True),
        ("version-2", tail.replace('{"laa":1', '{"laa":2'), "E_VERSION", True),
        ("field-order", tail.replace('"part":1,"parts":1', '"parts":1,"part":1'), "E_HEADER", True),
        ("count-mismatch", tail.replace('"count":2', '"count":3'), "E_FORMAT", True),
        ("id-short", tail.replace('"id":"ZGVm', '"id":"ZGV'), "E_HEADER", True),
        ("base64-unpadded", tail.replace(L[2], unpad), "E_ENCODING", True) if unpad != L[2] else
        ("base64-bad-char", tail.replace(L[2], L[2].replace("A", "*", 1)), "E_FORMAT", True),
    ]

@pytest.mark.parametrize("case", laa_tampered(), ids=lambda c: c[0])
def test_laa_invalid(case):
    name, tail, code, structural = case
    data = laa_file(tail)
    if name == "salt-changed":
        raises(code, la.laa_open, data, LAA["file"]["passphrase"])
    else:
        raises(code, la.laa_open, data, key=laa_key())
    assert all(ok for _, ok, _ in la.laa_check(data)) is not structural

def test_laa_wrong_passphrase_and_fingerprint():
    raises("E_AUTH", la.laa_open, laa_file(), LAA["file"]["passphrase"][:-1] + "q")
    res = la.laa_check(laa_file(), "0" * 96)
    assert not res[0][1] and all(ok for _, ok, _ in res[1:])
    page = PAGE.replace("form-action 'none'", "form-action *")
    assert not all(ok for _, ok, _ in la.laa_check(laa_file(page=page)))

def test_laa_cli_modes(tmp_path, monkeypatch, capsys):
    f, pw = tmp_path / "Sealed photos.html", tmp_path / "pw.txt"
    f.write_bytes(laa_file())
    pw.write_text(LAA["file"]["passphrase"] + "\n")
    fp = la.laa_fingerprint(f.read_bytes())
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    spaced = " ".join(fp[i:i + 8] for i in range(0, 96, 8))
    assert la.main(["absoluta", "check", str(f), "--fingerprint", spaced]) == 0
    assert "cannot prove authenticity" in capsys.readouterr().out
    assert la.main(["absoluta", "check", str(f), "--fingerprint", "1" * 96]) == 1
    assert la.main(["absoluta", "verify", str(f), "--passphrase-file", str(pw), "--fingerprint", fp]) == 0
    assert list(work.iterdir()) == []

    assert la.main(["absoluta", "decode", str(f), "--passphrase-file", str(pw), "--fingerprint", "2" * 96]) == 1
    assert list(work.iterdir()) == []
    assert la.main(["absoluta", "decode", str(f), "--passphrase-file", str(pw), "--out", "photos"]) == 0
    got = {p.name: p.read_bytes() for p in (work / "photos").iterdir()}
    assert got == {i["n"]: base64.b64decode(b) for i, b in zip(LAA["file"]["manifest"]["items"],
                                                               LAA["file"]["photos_b64"])}

def test_laa_names_that_break_the_rules_are_refused(tmp_path, monkeypatch):

    man = json.loads(json.dumps(LAA["file"]["manifest"]))
    man["items"][0]["n"], man["items"][1]["n"] = "../evil.jpg", "/etc/evil.jpg"
    f, pw = tmp_path / "x.html", tmp_path / "pw.txt"
    f.write_bytes(laa_file(_reseal(man)))
    pw.write_text(LAA["file"]["passphrase"])
    monkeypatch.chdir(tmp_path)
    assert la.main(["absoluta", "decode", str(f), "--passphrase-file", str(pw), "--out", "out"]) == 1
    assert not (tmp_path / "evil.jpg").exists() and not any((tmp_path / "out").glob("*"))

def test_laa_names_are_made_safe_on_every_system(tmp_path, monkeypatch):

    man = json.loads(json.dumps(LAA["file"]["manifest"]))
    man["items"][0]["n"], man["items"][1]["n"] = "C:evil.jpg", "CON.jpg:ads"
    f, pw = tmp_path / "x.html", tmp_path / "pw.txt"
    f.write_bytes(laa_file(_reseal(man)))
    pw.write_text(LAA["file"]["passphrase"])
    monkeypatch.chdir(tmp_path)
    assert la.main(["absoluta", "decode", str(f), "--passphrase-file", str(pw), "--out", "out"]) == 0
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["Cevil.jpg", "_CON.jpgads.jpg"]
    u = set()
    for n in ("C:evil.csv", "x.csv:ads", "CON.csv", "a*b?.csv", "nul.tar.csv", "COM1.csv", "  .. x .csv"):
        got = la.laa_save_name(n, 0, ".csv", u)
        assert not set(got) & set('\\/:*?"<>|') and got.endswith(".csv") and not got.startswith((".", " "))
        assert got.split(".")[0].upper() not in ("CON", "NUL", "COM1")

LAPX = vectors("photo-format-extra.json")
LAAX = vectors("arca-v1-extra.json")

def lapx_file(v):
    if "file_hex" in v:
        return bytes.fromhex(v["file_hex"])
    b = v["build"]
    recs = _lap_records(lap_file(next(x for x in LAP["vectors"] if x["name"] == b["from"])))
    data = bytearray(b"LAP1" + b"".join(recs[i] for i in b["records"]))
    if b.get("xor"):
        data[b["xor"][0]] ^= b["xor"][1]
    return bytes(data[:len(data) - b.get("cut", 0)])

@pytest.mark.parametrize("v", LAPX["invalid"], ids=lambda v: v["name"])
def test_lap_extra_invalid(v, tmp_path):
    data = lapx_file(v)
    assert len(data) == v["file_len"] and hashlib.sha256(data).hexdigest() == v["file_sha256"]
    p = tmp_path / "x.lap"
    p.write_bytes(data)
    with pytest.raises(la.FormatError) as e:
        with open(p, "rb") as f:
            b"".join(la.lap_plaintext(f, bytes.fromhex(v["key_hex"]), v["file_id"], v["size"]))
    structural_ok = all(ok for _, ok, _ in la.lap_check(p))
    if v["refused"] == "layout":
        assert e.value.code not in ("E_AUTH", "E_SIZE") and not structural_ok, e.value
    else:
        assert e.value.code == {"tag": "E_AUTH", "size": "E_SIZE"}[v["refused"]] and structural_ok, e.value

def test_lap_extra_key_record(tmp_path, monkeypatch):

    k = LAPX["key_record"]
    v = next(x for x in LAP["vectors"] if x["name"] == k["opens"])
    (tmp_path / "x.lap").write_bytes(lap_file(v))
    (tmp_path / "rec.json").write_text(k["json"])
    key, fid, size = la.lap_key_record(tmp_path / "rec.json", None, "age")
    assert fid + ".key" == k["file"] and size == v["plaintext_len"]
    assert lap_decode(lap_file(v), v, tmp_path, key=key, file_id=fid, size=size) == lap_plain(v)
    import sys
    sys.path.insert(0, str(ROOT))
    try:
        import agecrypt
        age = os.path.join(agecrypt.bin_dir(), "age")
    except Exception:
        return
    (tmp_path / "x.key").write_bytes(base64.b64decode(k["record_b64"]))
    (tmp_path / "master.txt").write_text(k["master_secret"] + "\n")
    monkeypatch.chdir(tmp_path)
    assert la.main(["perennis", "decode", "x.lap", "--key-record", "x.key", "--identity", "master.txt",
                    "--age", age, "--out", "photo.bin"]) == 0
    assert (tmp_path / "photo.bin").read_bytes() == lap_plain(v)

@pytest.mark.parametrize("v", LAAX["normalization"]["vectors"], ids=lambda v: v["normalized"][:20])
def test_laa_extra_normalization(v):
    assert la.laa_norm(v["passphrase"]) == v["normalized"]
    assert la.laa_key(v["passphrase"], {"salt": v["salt"], "id": v["id"]}).hex() == v["key_hex"]

def test_laa_extra_complete_file():
    F = LAAX["file"]
    data = (F["page"] + F["tail"]).encode("utf-8")
    assert len(data) == F["file_len"] and la.laa_fingerprint(data) == F["fingerprint"]
    assert all(ok for _, ok, _ in la.laa_check(data, " ".join(F["groups"])))
    out = list(la.laa_open(data, F["passphrase"]))
    assert out[0] == LAA["file"]["manifest"]
    assert [p for _, p in out[1:]] == [base64.b64decode(x) for x in LAA["file"]["photos_b64"]]

@pytest.mark.parametrize("v", LAAX["invalid"], ids=lambda v: v["name"])
def test_laa_extra_invalid(v):
    F = LAAX["file"]
    data = (F["page"] + v["tail"]).encode("utf-8")
    with pytest.raises(la.FormatError) as e:
        list(la.laa_open(data, F["passphrase"]))
    structural_ok = all(ok for _, ok, _ in la.laa_check(data))
    if v["refused"] == "layout":
        assert e.value.code not in ("E_AUTH", "E_PHOTO", "E_MANIFEST") and not structural_ok, e.value
    elif v["refused"] == "tag":
        assert e.value.code == "E_AUTH" and structural_ok, e.value
    else:
        assert e.value.code in ("E_PHOTO", "E_MANIFEST") and structural_ok, e.value

LAAF = vectors("arca-v2-files.json")

def laaf_file(tail=None):
    F = LAAF["file"]
    return (F["page"] + (F["tail"] if tail is None else tail)).encode("utf-8")

def test_laa2_complete_file():
    F = LAAF["file"]
    data = laaf_file()
    assert len(data) == F["file_len"] and la.laa_fingerprint(data) == F["fingerprint"]
    page, head, blocks = la.laa_parse(data)
    assert head == F["head"] and la.laa_key(F["passphrase"], head).hex() == F["key_hex"]
    assert [(n, base64.b64encode(raw).decode()) for n, raw in blocks] == [(b["name"], b["sealed_b64"]) for b in F["blocks"]]
    res = la.laa_check(data, " ".join(F["groups"]))
    assert all(ok for _, ok, _ in res) and ("title is 'Sealed file'", True, "") in res
    out = list(la.laa_open(data, F["passphrase"]))
    assert out[0] == F["manifest"]
    assert [b for _, b in out[1:]] == [base64.b64decode(x) for x in F["files_b64"]]

@pytest.mark.parametrize("v", LAAF["invalid"], ids=lambda v: v["name"])
def test_laa2_invalid(v):

    data = laaf_file(v["tail"])
    with pytest.raises(la.FormatError) as e:
        list(la.laa_open(data, LAAF["file"]["passphrase"]))
    assert e.value.code == v["code"], (v["name"], e.value)
    structural_ok = all(ok for _, ok, _ in la.laa_check(data))
    assert structural_ok is (v["refused"] != "layout"), v["name"]

def test_laa2_cli_decode_saves_the_files(tmp_path, monkeypatch):
    F = LAAF["file"]
    f, pw = tmp_path / "x.html", tmp_path / "pw.txt"
    f.write_bytes(laaf_file())
    pw.write_text(F["passphrase"])
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    assert la.main(["absoluta", "check", str(f), "--fingerprint", F["fingerprint"]]) == 0
    assert la.main(["absoluta", "verify", str(f), "--passphrase-file", str(pw)]) == 0
    assert list(work.iterdir()) == []
    assert la.main(["absoluta", "decode", str(f), "--passphrase-file", str(pw)]) == 0
    got = {p.name: p.read_bytes() for p in (work / "absoluta-files").iterdir()}
    assert got == {it["n"]: base64.b64decode(b) for it, b in zip(F["manifest"]["items"], F["files_b64"])}

def test_laa2_names_that_break_the_rules_are_refused(tmp_path, monkeypatch):

    F = LAAF["file"]
    for bad in ("../evil.csv", "bad\x01name.csv", ".hidden.csv", "\u202evsc.exe.csv", "noending"):
        man = json.loads(json.dumps(F["manifest"]))
        man["items"][0]["n"] = bad
        nonce = bytes(12)
        sealed = nonce + AESGCM(bytes.fromhex(F["key_hex"])).encrypt(
            nonce, json.dumps(man, separators=(",", ":")).encode(), b"lumen-aureum-files:laa-m")
        lines = F["tail"].split("\n")[:-1]
        lines[1] = f'<script id="laa-m" type="application/octet-stream">{base64.b64encode(sealed).decode()}</script>'
        f, pw = tmp_path / "x.html", tmp_path / "pw.txt"
        f.write_bytes(laaf_file("\n".join(lines) + "\n"))
        pw.write_text(F["passphrase"])
        monkeypatch.chdir(tmp_path)
        out = tmp_path / ("out-%d" % len(bad))
        assert la.main(["absoluta", "decode", str(f), "--passphrase-file", str(pw), "--out", str(out)]) == 1, bad
        assert not any(out.glob("*")) and not (tmp_path / "evil.csv").exists()

def test_laa_a_forged_count_sizes_nothing():

    import time
    tail = LAA["file"]["tail"].replace('"count":2}', '"count":9999999}', 1)
    t = time.monotonic()
    raises("E_FORMAT", la.laa_parse, laa_file(tail))
    assert time.monotonic() - t < 1.0

def test_laa2_photo_file_is_still_read_as_photos():

    out = list(la.laa_open(laa_file(), LAA["file"]["passphrase"]))
    assert out[0] == LAA["file"]["manifest"]

def test_the_decoder_imports_nothing_from_the_library():

    import ast
    tree = ast.parse((ROOT / "reference" / "la_decode.py").read_text(encoding="utf-8"))
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert mods <= {"argparse", "base64", "getpass", "hashlib", "json", "os", "re", "subprocess", "sys",
                    "unicodedata", "cryptography"}, mods

