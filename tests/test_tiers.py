import os
import re

from conftest import sanity_files

HERE = os.path.dirname(os.path.abspath(__file__))

def test_every_sanity_file_exists():
    missing = sorted(f for f in sanity_files() if not os.path.isfile(os.path.join(HERE, f)))
    assert not missing, f"sanity_files.txt names files that do not exist: {missing}"

def test_every_sanity_entry_is_a_test_file():
    odd = sorted(f for f in sanity_files() if not re.fullmatch(r"test_[\w]+\.py", f))
    assert not odd, f"sanity_files.txt holds entries that are not test files: {odd}"

def test_no_file_is_both_nightly_by_its_own_mark_and_sanity():
    both = []
    for f in sanity_files():
        path = os.path.join(HERE, f)
        if os.path.isfile(path):
            with open(path) as fh:
                if re.search(r"pytestmark\s*=.*mark\.nightly|@pytest\.mark\.nightly", fh.read()):
                    both.append(f)
    assert not both, f"marked nightly in their own code but listed as sanity: {sorted(both)}"

def test_the_sanity_list_is_small():

    total = len([f for f in os.listdir(HERE) if re.fullmatch(r"test_[\w]+\.py", f)])
    assert len(sanity_files()) <= max(40, total // 10), (len(sanity_files()), total)

