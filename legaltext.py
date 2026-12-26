import re

NUMBERED = re.compile(r"(\d{1,3}\.)\s+(\S.*)", re.S)
LETTERED = re.compile(r"\s*(\([a-z]{1,4}\))\s+(\S.*)")
NAME = re.compile(r"([^.:;()]{1,60}\.)(?:\s+|$)")
SLACK = 14

def _words(t):
    return " ".join(t.split())

def _kept_breaks(lines, width):

    return any(len(a.rstrip()) + 1 + len(b.split()[0]) <= width - SLACK for a, b in zip(lines, lines[1:]))

def _paragraph(lines, width):

    m = NUMBERED.fullmatch(lines[0])
    head = dict(kind="p", num="", name="", text="")
    if m:
        head["num"], lines = m.group(1), [m.group(2)] + lines[1:]
        n = NAME.match(_words(" ".join(lines[:2])))
        if n and _words(" ".join(lines)) != n.group(1):
            head["name"] = n.group(1)
    body, items, after = [], [], []
    for ln in lines:
        it = LETTERED.fullmatch(ln)
        if it and not after and (items or it.group(1) in ("(a)", "(i)")):
            items.append(dict(mark=it.group(1), text=[it.group(2)]))
        elif ln[:1].isspace():
            if not items or after:
                return None
            items[-1]["text"].append(ln)
        elif items:
            after.append(ln)
        else:
            body.append(ln)
    if not m and not items and len(body) > 1 and _kept_breaks(body, width):
        return [dict(kind="lines", lines=[_words(x) for x in body])]
    text = _words(" ".join(body))
    head["text"] = text[len(head["name"]):].strip() if head["name"] else text
    out = [head] if text or head["num"] else []
    if items:
        out.append(dict(kind="list", items=[dict(mark=i["mark"], text=_words(" ".join(i["text"]))) for i in items]))
    if after:
        out.append(dict(kind="p", num="", name="", text=_words(" ".join(after))))
    return out

def plain(parts):

    out = []
    for p in parts:
        if p["kind"] == "p":
            out += [p["num"], p["name"], p["text"]]
        elif p["kind"] == "lines":
            out += p["lines"]
        else:
            out += [x for i in p["items"] for x in (i["mark"], i["text"])]
    return _words(" ".join(out))

def reading(text):

    if not isinstance(text, str) or not text.strip():
        return None
    lines = [ln.rstrip() for ln in text.splitlines()]
    if any("\t" in ln or re.search(r"\S {3,}\S", ln) for ln in lines):
        return None
    width = max(len(ln) for ln in lines)
    out, para = [], []
    for ln in lines + [""]:
        if ln:
            para.append(ln)
        elif para:
            got = _paragraph(para, width)
            if got is None:
                return None
            out += got
            para = []
    return out if plain(out) == _words(text) else None

