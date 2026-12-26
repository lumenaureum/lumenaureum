import hashlib
import re
from html.parser import HTMLParser

FORMAT = "says1:"
_SILENT = {"style", "script", "template", "noscript"}
_CARRIES = {"img": ("src",), "image": ("href", "xlink:href"), "path": ("d",), "source": ("src", "srcset"), "ol": ("start",),
            "li": ("value",), "object": ("data",), "embed": ("src",), "iframe": ("src",)}
_ADDRESS = re.compile(r"(?:https?|mailto|tel|sms):", re.I)

class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.said, self.silent, self.text = [], 0, []

    def _words(self):
        self.said += [("word", w_) for w_ in "".join(self.text).split()]
        self.text = []

    def handle_starttag(self, tag, attrs):
        self._words()
        if tag in _SILENT:
            self.silent += 1
        for k_, v_ in attrs:
            if v_ and (k_ in _CARRIES.get(tag, ()) or (tag == "a" and k_ == "href" and _ADDRESS.match(v_.strip()))):
                self.said.append((f"{tag} {k_}", v_.strip()))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        self._words()
        if tag in _SILENT and self.silent:
            self.silent -= 1

    def handle_data(self, data):
        if not self.silent:
            self.text.append(data)

    def close(self):
        super().close()
        self._words()

def said(html):

    p = _Page()
    p.feed(str(html or ""))
    p.close()
    return p.said

def says(html):

    return FORMAT + hashlib.sha256("\0".join(f"{k_}\1{v_}" for k_, v_ in said(html)).encode("utf-8", "surrogatepass")).hexdigest()

def moved(kept, now):

    return str(kept or "").startswith(FORMAT) and kept != now

