import sys
from pathlib import Path

from latens_arca import asset

REPO = Path(__file__).resolve().parent.parent
VIEWER, INQUIRY = REPO / "plugins" / "gallery_assets" / "viewer.html", REPO / "plugins" / "studio_assets" / "inquiry.js"
COPIES = ((VIEWER, "sealed.js"), (VIEWER, "passphrase.js"), (VIEWER, "link-file-reader.js"), (INQUIRY, "sealed.js"))

def marks(name):
    return f"// {name} begin\n", f"// {name} end\n"

def block(name):
    src = asset(name).decode("utf-8")
    begin, end = marks(name)
    if not (src.startswith(begin) and src.endswith(end)):
        raise SystemExit(f"{name} must start with its begin line and end with its end line")
    return src

def embedded(text, name):

    begin, end = marks(name)
    i = text.find(begin)
    j = text.find(end, i + 1)
    if i < 0 or j < 0 or text.count(begin) != 1 or text.count(end) != 1:
        return None
    return text[i:j + len(end)]

def synced(text, name):
    have = embedded(text, name)
    if have is None:
        raise SystemExit(f"no single {name} block to replace")
    return text.replace(have, block(name), 1)

def main(argv):
    bad = []
    for p, name in COPIES:
        text = p.read_text()
        if "--check" in argv:
            if embedded(text, name) != block(name):
                bad.append(f"{p.name} ({name})")
        else:
            new = synced(text, name)
            if new != text:
                p.write_text(new)
                print(f"updated {p.name} ({name})")
    if bad:
        print("out of date:", ", ".join(bad))
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

