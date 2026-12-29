import threading
import time

class _Round(BaseException):
    pass

def one_round(monkeypatch, loop):

    import jobs
    me, n, real, beats = threading.get_ident(), [], time.sleep, dict(jobs.LOOPS)

    def sleep(s):
        if threading.get_ident() != me or s < 15:
            return real(s)
        n.append(s)
        if len(n) > 1:
            raise _Round
    with monkeypatch.context() as m:
        m.setattr(time, "sleep", sleep)
        try:
            loop()
        except _Round:
            return
        finally:
            jobs.LOOPS.clear()
            jobs.LOOPS.update(beats)
    raise AssertionError("the loop ended by itself")

def a_day(monkeypatch, A, night=None):

    one_round(monkeypatch, A._advance_loop)
    with A.app.app_context():
        A.app.config["retention_pass"]()
        A.db().commit()
    one_round(monkeypatch, A._mirror_loop)
    if night:
        from datetime import datetime, time as clock
        from vault import web as VW
        VW.run_if_due(A.connect, A.DB_PATH, A.FACES, now=datetime.combine(night, clock(23, 0)))

