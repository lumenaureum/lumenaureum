import threading
import time

from test_studio_documents import _audit, _rows, calm_day, studio
from test_studio_documents_3 import _associate_signed_for_the_studio

def _race(A, did, owner_holds_lock):

    out, order = {}, []

    def owner():
        import locks
        from flask import g
        if owner_holds_lock:
            locks.WRITES.acquire()
        try:
            with A.app.test_request_context(f"/documents/{did}/signed", method="POST"):
                g.tx = True
                out["owner"] = A.sdoc_mark_signed(did, A.SDOC_PAPER)
                time.sleep(0.8)
                A.db().commit()
                order.append("owner")
        finally:
            if owner_holds_lock:
                locks.WRITES.release()

    def plugin():
        time.sleep(0.3)
        with A.app.app_context():
            try:
                out["plugin"] = A.PluginContext("t").documents.mark_signed(did, "Marked by a plugin")["status"]
            except ValueError as e:
                out["plugin"] = str(e)
            A.db().commit()
            order.append("plugin")
    ts = [threading.Thread(target=owner), threading.Thread(target=plugin)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out, order

def test_a_plugin_marking_signed_as_the_owner_does_is_told_it_already_is(studio):
    A, c = studio
    did = _associate_signed_for_the_studio(c)
    out, _order = _race(A, did, owner_holds_lock=False)
    assert out == {"owner": "", "plugin": "It is already marked signed."}
    assert tuple(_rows(A, "SELECT status, signed_source FROM documents WHERE id=?", (did,))[0].values()) == \
        ("signed", "On paper")
    assert len([a for a in _audit(A) if a.startswith("Marked the") and "signed" in a]) == 1

def test_a_plugin_waits_for_a_saving_request_before_it_marks_a_document(studio):
    A, c = studio
    did = _associate_signed_for_the_studio(c)
    out, order = _race(A, did, owner_holds_lock=True)
    assert order == ["owner", "plugin"] and out["plugin"] == "It is already marked signed."
    assert len([a for a in _audit(A) if a.startswith("Marked the") and "signed" in a]) == 1

