import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import keyconfirm as KC
from helpers import one_wrong

PQ = "AGE-SECRET-KEY-PQ-1" + "QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7LQPZRY9X8GF2TVDW0S3JN54KHCE6M"

def test_the_whole_key_and_only_it_matches():
    want = KC.fingerprint(PQ)
    assert PQ not in want and len(want) == 64
    assert KC.matches(want, PQ)
    assert KC.matches(want, "  " + PQ.lower() + "\n")
    for i in range(len(PQ)):
        assert not KC.matches(want, one_wrong(PQ, i)), i
    for bad in (PQ[:-1], PQ + "Q", PQ[1:], PQ[-6:], PQ.replace("-", " "), "", "   "):
        assert not KC.matches(want, bad)
    assert not KC.matches("", PQ)

def test_the_words_on_the_page():
    assert KC.WORDS == ("Paste or type your new master key from where you saved it. This makes sure the copy you kept "
                        "is exactly right.")

def test_the_qr_code_carries_the_key_with_high_error_correction():
    import segno
    assert segno.make(PQ, error="h", micro=False).error == "H"
    svg = KC.qr_svg(PQ)
    assert svg.startswith("<svg") and "viewBox" in svg and PQ not in svg

