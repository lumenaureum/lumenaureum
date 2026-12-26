import os
import sys
import time

import pytest

os.environ["CRM_TESTING"] = "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import flask
import latens_arca
from helpers import HttpsClient

flask.Flask.test_client_class = HttpsClient
os.environ["LATENS_ARCA_ASSETS"] = os.path.join(os.path.dirname(latens_arca.__file__), "assets")

def _prime_cryptography_clock():

    import datetime as _d
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    k = ec.generate_private_key(ec.SECP256R1())
    n = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "prime")])
    start = _d.datetime(2000, 1, 1, tzinfo=_d.timezone.utc)
    (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(1)
     .not_valid_before(start).not_valid_after(start + _d.timedelta(days=1)).sign(k, hashes.SHA256()))

_prime_cryptography_clock()

def _age_programs():

    import fcntl
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import agecrypt
    try:
        return agecrypt.bin_dir()
    except agecrypt.ToolMissing:
        pass
    d = agecrypt.cache_dir()
    d.parent.mkdir(parents=True, exist_ok=True)
    with open(str(d) + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        import fetch_age
        fetch_age.fetch(d)
    agecrypt._BIN.clear()
    return agecrypt.bin_dir()

_age_programs()

_TIERS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sanity_files.txt")

def sanity_files():

    with open(_TIERS) as f:
        return {ln.strip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")}

def pytest_collection_modifyitems(config, items):

    listed = sanity_files()
    for item in items:
        if item.get_closest_marker("nightly") is not None:
            continue
        name = os.path.basename(str(item.fspath))
        item.add_marker(pytest.mark.sanity if name in listed else pytest.mark.nightly)

def _plugin_loadable(name):

    return any(os.path.isfile(os.path.join(d.strip(), f"{name}.py"))
               for d in os.environ.get("CRM_PLUGIN_DIRS", "").split(os.pathsep) if d.strip())

def pytest_runtest_setup(item):

    m = item.get_closest_marker("needs_plugin")
    if m is not None and not all(_plugin_loadable(n) for n in m.args):
        pytest.skip(f"needs the {', '.join(m.args)} plugin (runs from the plugins repo's tests)")

@pytest.fixture(autouse=True)
def _no_pinned_clock_outlives_its_test():

    yield
    m = sys.modules.get("clockpin")
    if m is not None:
        m.unpin_leftovers()

@pytest.fixture(autouse=True)
def _environment_restored():

    saved = dict(os.environ)
    yield
    if dict(os.environ) != saved:
        os.environ.clear()
        os.environ.update(saved)
    time.tzset()

@pytest.fixture(autouse=True)
def _no_job_outlives_its_test():

    yield
    m = sys.modules.get("jobs")
    if m is not None:
        with m._LOCK:
            m.JOBS.clear()

@pytest.fixture(autouse=True)
def _no_write_waits_on_its_own_thread():

    getattr(sys.modules.get("db"), "SELF_WAITS", []).clear()
    yield
    m = sys.modules.get("db")
    waits = list(getattr(m, "SELF_WAITS", None) or ())
    if waits:
        m.SELF_WAITS.clear()
        pytest.fail("a write waited on another connection of its own thread (it can never succeed):\n" + waits[0],
                    pytrace=False)

