import pytest
import base64
import hashlib
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone

E = {"REMOTE_ADDR": "127.0.0.1"}
FIRST, SECOND = "/github/catalog.json", "/site/catalog.json"

def new_key():
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    k = MLDSA87PrivateKey.generate()
    return k, base64.b64encode(k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()

KEY, PUB = new_key()

def use_test_key(monkeypatch):

    import plugin_install as P
    monkeypatch.setattr(P, "PLUGIN_SIGNING_KEY_MLDSA87", PUB)
    monkeypatch.setattr(P, "LINK_PEER_OK", lambda a: True)
    return P

def package(name, files, version="1.0.0", min_app="1.0", key=None):

    import plugin_install as P
    entries = [dict(path=p, size=len(b), sha256=hashlib.sha256(b).hexdigest()) for p, b in sorted(files.items())]
    m = P.sign_manifest(dict(format=P.FORMAT, name=name, version=version, min_app=min_app, files=entries), key or KEY)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(m))
        for p, b in files.items():
            z.writestr(p, b)
    return m, buf.getvalue()

def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

@pytest.mark.real_clock("a list issued now unless the test passes issued=: the app checks its expiry against the "
                        "same unpinned clock, which is what the Browse plugins tests exercise")
def catalog(entries, serial=1, issued=None, days=365, key=None):

    import plugin_catalog as K
    at = issued or datetime.now(timezone.utc).replace(microsecond=0)
    c = dict(format=K.FORMAT, list=K.LIST, serial=serial, issued=iso(at), expires=iso(at + timedelta(days=days)),
             plugins=[dict(dict(price="free"), **e) for e in entries])
    return K.sign(c, key or KEY)

class Shop:

    def __init__(self, tmp_path, monkeypatch):
        import calsend
        import plugin_catalog as K
        from fake_calendars import _Server
        self.routes = {}

        def fn(method, path, query, headers, body):
            r = self.routes.get(path)
            if r is None:
                return 404, {}, b"not here"
            return r if isinstance(r, tuple) else (200, {}, r)
        self.srv = _Server(tmp_path, fn)
        self.url = self.srv.url
        monkeypatch.setattr(calsend, "CA_FILE", self.srv.cafile)
        monkeypatch.setattr(K, "CATALOG_URLS", (self.url + FIRST, self.url + SECOND))

    @property
    def requests(self):
        return self.srv.requests

    def offer(self, name, files, version="1.0.0", title=None, about="A plugin for the tests.", min_app="1.0",
              key=None, hosts=("gh", "site")):

        m, data = package(name, files, version, min_app, key)
        links = []
        for h in hosts:
            base = f"/{h}/{name}-{version}"
            self.routes[base + ".zip"] = data
            self.routes[base + ".json"] = json.dumps(dict(m, package=self.url + base + ".zip")).encode()
            links.append(self.url + base + ".json")
        return dict(name=name, title=title or name.replace("_", " ").title(), about=about, version=version,
                    min_app=min_app, links=links, sha256=hashlib.sha256(data).hexdigest())

    def publish(self, c, at=FIRST):
        self.routes[at] = json.dumps(c).encode()

    def close(self):
        self.srv.close()

def browse(c):
    return c.post("/settings/plugins/browse", environ_base=E)

def confirm(A, password=None):

    import auth
    from helpers import TEST_PASSWORD
    con = A.connect()
    try:
        con.execute("UPDATE users SET totp_last=0")
        con.commit()
    finally:
        con.close()
    return dict(current=password or TEST_PASSWORD, code=auth.totp("JBSWY3DPEHPK3PXP"))

def add_listed(A, c, name, password=None):
    return c.post("/settings/plugins/add", data=dict(confirm(A, password), how="catalog", name=name), environ_base=E)

def notice(c):
    with c.session_transaction() as s:
        return s.get("notice") or ""

