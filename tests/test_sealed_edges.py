import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from latens_arca import signata as S

G = bytes(range(32))
GID = "g-gal123456789ABCDEFGHIJK"
OTHER = "g-zzz123456789ABCDEFGHIJK"
H = 7 + len(GID)

def err(fn):
    with pytest.raises(S.SealedError) as e:
        fn()
    return e.value.code

def head(mode=1, code=1, nid=25, gid=GID, magic=b"LAS2"):
    return magic + bytes([mode, code, nid]) + gid.encode()

def mode1(c):

    return head() + bytes(12) + c

def test_four_bytes_are_read_for_magic_and_version_before_the_length_matters():
    assert err(lambda: S.check(b"LAS", "picks", GID)) == "E_SHORT"
    assert err(lambda: S.check(b"XXXX", "picks", GID)) == "E_MAGIC"
    assert err(lambda: S.check(b"LAS9", "picks", GID)) == "E_VERSION"
    assert err(lambda: S.check(b"LAS2", "picks", GID)) == "E_SHORT"

def test_seven_bytes_are_read_for_mode_before_the_header_length_matters():
    assert err(lambda: S.check(b"LAS2" + bytes([9, 1]), "picks", GID)) == "E_SHORT"
    assert err(lambda: S.check(b"LAS2" + bytes([9, 1, 25]), "picks", GID)) == "E_MODE"
    assert err(lambda: S.check(b"LAS2" + bytes([1, 9, 25]), "picks", GID)) == "E_PURPOSE"

def test_the_link_id_length_is_fixed_by_the_mode():

    assert err(lambda: S.check(b"LAS2" + bytes([2, 3, 25]), "inquiry")) == "E_SCOPE"
    assert err(lambda: S.check(b"LAS2" + bytes([2, 3, 1]), "inquiry")) == "E_SCOPE"
    assert err(lambda: S.check(b"LAS2" + bytes([1, 1, 24]), "picks", GID)) == "E_SCOPE"
    assert err(lambda: S.check(b"LAS2" + bytes([1, 1, 26]), "picks", GID)) == "E_SCOPE"

    assert err(lambda: S.check(b"LAS2" + bytes([1, 1, 0]) + bytes(40), "picks", "")) == "E_SCOPE"
    assert err(lambda: S.check(b"LAS2" + bytes([3, 4, 0]) + bytes(160), "print-order", "")) == "E_SCOPE"

def test_an_envelope_that_ends_with_its_link_id_is_checked_for_that_id_first():
    exact = head(gid=OTHER)
    assert err(lambda: S.check(exact, "picks", GID)) == "E_SCOPE"
    assert err(lambda: S.check(exact[:-1], "picks", GID)) == "E_SHORT"
    assert err(lambda: S.check(head(), "picks", GID)) == "E_SHORT"

def test_the_text_floor_judges_exactly_64_bytes():
    S.host_check(mode1(b"\x00" * 64), "picks", GID)
    assert err(lambda: S.host_check(mode1(b"A" * 64), "picks", GID)) == "E_TEXT"
    S.host_check(mode1(b"A" * 63), "picks", GID)

def test_the_text_floor_is_more_than_85_percent():
    S.host_check(mode1(b"A" * 85 + b"\x00" * 15), "picks", GID)
    assert err(lambda: S.host_check(mode1(b"A" * 86 + b"\x00" * 14), "picks", GID)) == "E_TEXT"

def test_printable_is_space_to_tilde_and_tab_newline_return():
    for b in (0x20, 0x7E, 0x09, 0x0A, 0x0D):
        assert err(lambda: S.host_check(mode1(bytes([b]) * 100), "picks", GID)) == "E_TEXT", hex(b)
    for b in (0x1F, 0x7F, 0x00, 0x80, 0xFF):
        S.host_check(mode1(bytes([b]) * 100), "picks", GID)

def test_version_of_key_needs_the_uncompressed_point_prefix():
    assert S.version_of_key(b"\x04" + bytes(64)) == 1
    assert S.version_of_key(b"\x04" + bytes(96)) == 2
    for bad in (b"\x02" + bytes(96), b"\x03" + bytes(64), b"\x00" + bytes(96), bytes(97), b""):
        assert err(lambda: S.version_of_key(bad)) == "E_KEY", bad[:1]
    assert err(lambda: S.version_of_key("\x04" + "a" * 96)) == "E_KEY"

def test_a_compressed_studio_key_is_refused():
    k = ec.generate_private_key(ec.SECP384R1())
    short = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)
    assert len(short) == 49
    assert err(lambda: S.seal_studio("inquiry", short, b"hi")) == "E_KEY"
    assert err(lambda: S.seal_studio("inquiry", bytearray(short), b"hi")) == "E_KEY"

def test_a_link_id_that_is_not_a_string_is_refused_as_scope():
    k = ec.generate_private_key(ec.SECP384R1())
    p = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    for gid in (None, GID.encode(), 0, ["g"]):
        assert err(lambda: S.seal_link("picks", gid, G, b"x")) == "E_SCOPE", gid
    assert err(lambda: S.seal_studio("inquiry", p, b"x", gid=None)) == "E_SCOPE"
    assert err(lambda: S.seal_studio("print-order", p, b"x", gid=GID.encode(), link_key=G)) == "E_SCOPE"

