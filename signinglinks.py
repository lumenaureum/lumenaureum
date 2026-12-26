import contextlib
import io
import re

PLUGIN = "esign"
KEY = "signing_links_seen"
CHECK_JOB, DOWN_JOB = "signing-links", "signing-links-down"
CHECK_DAYS = 1
RETRY_HOURS = 1
SIGNED = re.compile(r"sign-\d{9,11}-([0-9a-f]{32})\.las")
HIDDEN = (".signed", ".htaccess")
PAGE = "index.html"
GONE = b"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<meta name="robots" content="noindex, nofollow">
<title>Link</title>
<style>
:root { color-scheme: light; }
body { margin: 0; background: #f6f3ed; color: #1f1b16; font: 16px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
main { max-width: 720px; margin: 0 auto; padding: 32px 16px 48px; }
</style>
</head>
<body>
<main><p>This link is no longer in use. Ask the studio for a new one.</p></main>
</body>
</html>
"""

def _names(host, link_id):
    return {n_.rsplit("/", 1)[-1] for n_ in host.list(link_id + "/")}

def _waiting(names, done=()):

    return {n_ for n_ in names if (m_ := SIGNED.fullmatch(n_)) and m_.group(1) not in done}

def collected(q):

    if not {"env_sha256", "link_id", "outcome"} <= _columns(q, "esign_seen") or not _links(q):
        return set()
    return {(r_["link_id"], r_["mark"]) for r_ in q("""SELECT link_id, substr(env_sha256, 1, 32) AS mark FROM esign_seen
            WHERE outcome IN ('taken', 'signed') AND link_id NOT IN (SELECT link_id FROM esign_links WHERE record IS NULL)""")}

def look(host, link_id):

    names = _names(host, link_id)
    return sorted(SIGNED.fullmatch(n_).group(1) for n_ in _waiting(names)) if names - {PAGE} else None

def take_down(host, link_id, anyway=False, done=()):

    path = lambda n_: f"{link_id}/{n_}"
    names = _names(host, link_id)
    if not names - {PAGE}:
        return "none"
    if _waiting(names, done) and not anyway:
        return "waiting"
    if "sign.php" in names:
        kept = io.BytesIO()
        host.get_stream(path("sign.php"), kept)
        host.delete(path("sign.php"))
        names = _names(host, link_id)
        if _waiting(names, done) and not anyway:
            host.put_stream(path("sign.php"), io.BytesIO(kept.getvalue()), content_type="text/plain")
            return "waiting"
    host.put_stream(path(PAGE), io.BytesIO(GONE), content_type="text/html; charset=utf-8")
    for n_ in sorted(names - {PAGE}) + [HIDDEN[0]]:
        with contextlib.suppress(Exception):
            host.delete(path(n_))
    left = _names(host, link_id) - {PAGE}
    if left:
        return "waiting" if _waiting(left, done) else "left"
    with contextlib.suppress(Exception):
        host.delete(path(HIDDEN[1]))
    return "left" if _names(host, link_id) - {PAGE} or any(host.stat(path(n_)) is not None for n_ in HIDDEN) else "down"

def signed(q, sid):

    return _links(q) and bool(q("SELECT 1 FROM esign_links WHERE session_id=? AND record IS NOT NULL LIMIT 1", (sid,)))

def key_kept(q, link_id):

    return _links(q) and bool(q("SELECT 1 FROM esign_links WHERE link_id=?", (link_id,)))

def _links(q):

    return {"doc_id", "doc_kind", "record", "session_id", "link_id"} <= _columns(q, "esign_links")

def _columns(q, table):
    return {r_["name"] for r_ in q("SELECT name FROM pragma_table_info(?)", (table,))}

def of_document(q, did):

    return [r_["link_id"] for r_ in q("SELECT link_id FROM esign_links WHERE doc_id=? AND doc_kind != 'agreement'", (did,))] \
        if _links(q) else []

def forget(q, x, dids, links=()):

    if not _links(q):
        return
    for did in dids:
        x("DELETE FROM esign_links WHERE doc_id=? AND doc_kind != 'agreement' AND (session_id IS NULL OR record IS NULL)", (did,))
    for link_id in links:
        x("DELETE FROM esign_links WHERE link_id=? AND doc_kind != 'agreement' AND (session_id IS NULL OR record IS NULL)", (link_id,))
    x("""DELETE FROM esign_links WHERE doc_id IS NOT NULL AND doc_kind != 'agreement' AND record IS NULL
         AND doc_id NOT IN (SELECT id FROM documents)""")

def count(n):
    return f"{n} signing link{'' if n == 1 else 's'}"

def and_words(names):
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]

class State:

    def __init__(self, made, seen, hosts, done=()):
        self.made, self.hosts = made, hosts
        self.at = seen.get("at") or ""
        self.seen = {fp: r_ for fp, r_ in (seen.get("hosts") or {}).items()}
        known = [(fp, i_, w_) for fp in hosts for i_, w_ in (self.seen.get(fp, {}).get("links") or {}).items()]
        self.rows = [dict(id=i_, fp=fp, host=hosts[fp], waiting=self._waits(i_, w_, done), known=w_ is not None, made=made.get(i_) or "",
                          seen="" if self.seen[fp].get("ok") else self.seen[fp].get("at") or "") for fp, i_, w_ in known]

        self.lost = [dict(host=r_.get("label") or "a web host", links=sorted(r_["links"]))
                     for fp, r_ in self.seen.items() if fp not in hosts and r_.get("links")]
        self.tried = bool(seen.get("tried")) and all(fp in self.seen for fp in hosts)

        self.unread = [hosts[fp] for fp in hosts if made and not self.seen.get(fp, {}).get("ok")]
        self.unsure = [hosts[fp] for fp in hosts if made and not self.seen.get(fp, {}).get("ok")
                       and not self.seen.get(fp, {}).get("clear")]
        if made and not hosts and not self.lost:
            self.unsure = ["your web host"]
        self.n = len({r_["id"] for r_ in self.rows})
        self.waiting = len({r_["id"] for r_ in self.rows if r_["waiting"]})

    @staticmethod
    def _waits(link_id, marks, done):

        return marks if isinstance(marks, bool) else any((link_id, m_) not in done for m_ in marks or ())

    def words(self, theirs=False, lost=True):

        at = list(dict.fromkeys(self.unsure + [r_["host"] for r_ in self.rows if r_["host"] in self.unread]
                                + ([l_["host"] for l_ in self.lost] if lost else [])))
        why = (f"{and_words(at)} " + ("couldn't be" if self.tried else "hasn't been" if len(at) == 1 else "haven't been")
               + " checked") if at else ""
        if self.n:
            return (f"{count(self.n)} {'is' if self.n == 1 else 'are'} still online" + (" and may include theirs" if theirs else "")
                    + "." + (f" The number may be different: {why}." if at else ""))
        return f"Signing links may still be online{', theirs included' if theirs else ''}: {why}." if at else ""

