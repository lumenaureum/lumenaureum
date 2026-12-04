import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cutswap import POINTS, Bucket, Dir, mirror_to_dir, run_cut_then_resume
from helpers import TEST_PASSWORD
from test_pq_upgrade import old

@pytest.mark.parametrize("point,what", POINTS)
def test_a_stop_part_way_through_an_overwrite_in_an_s3_vault_loses_nothing(old, point, what, monkeypatch):
    A, c, tmp, store, old_secret, _ = old
    import pqupgrade
    from fake_s3 import ACCESS, SECRET, FakeS3
    from vault import backends as B, web as VW
    f = FakeS3(buckets=("vault",))
    try:
        s3 = B.S3Backend("vault", ACCESS, SECRET, endpoint=f.endpoint, region="us-east-1")
        local = Dir(store)
        for n in local.names():
            s3.put_stream(n, open(store / n, "rb"))
        con = A.connect()
        con.execute("UPDATE vault_objects SET backend='s3' WHERE backend='local'")
        con.commit()
        con.close()
        monkeypatch.setattr(VW, "store_backends", lambda: [s3])
        raw = Bucket(f, "vault")
        views = []

        def local_view():
            views.append(tmp / f"s3-copy-{len(views)}")
            return mirror_to_dir(raw, views[-1])
        run_cut_then_resume(A, raw, point, what, old_secret, local_view,
                            lambda new: pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD))
    finally:
        f.close()

