import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cutswap import POINTS, Dir, run_cut_then_resume
from helpers import TEST_PASSWORD
from test_pq_upgrade import old

@pytest.mark.parametrize("point,what", POINTS)
def test_a_stop_part_way_through_an_overwrite_on_a_local_vault_loses_nothing(old, point, what):
    A, c, tmp, store, old_secret, _ = old
    import pqupgrade
    run_cut_then_resume(A, Dir(store), point, what, old_secret, lambda: store,
                        lambda new: pqupgrade.run(A.connect, old_secret, new, password=TEST_PASSWORD))

