import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from journey_env import make_studio

def _s(**kw):
    s = dict(id=1, letter_mailed=0, stage="shot", gallery_built=0, type="family", delivery_method="link")
    s.update(kw)
    return s

def test_the_letter_waits_for_the_gallery(tmp_path, monkeypatch):
    A = make_studio(tmp_path, monkeypatch)[0]
    with A.app.test_request_context():
        g = A.letter_gate(_s())
        assert g["what"] == "Deliver the photos once the gallery is built"
        assert g["wait"] == "After the gallery is built"
        assert A.letter_gate(_s(letter_mailed=1)) is None
        assert A.letter_gate(_s(stage="booked")) is None


